"""The R runtime that protected Windows replays run from.

Every replay needs its own copy of R and of every installed package: the isolated process cannot read the
user's installation. Copying them each time took minutes on a slow disk (#2775), so one verified copy is
kept under the data directory and reused. The isolated process can only read it (ADR 0224).

The copy is evidence for a source edit, so it is never trusted by age: its key is recomputed from the
user's installation before every replay, and its own files are compared with the list recorded when it was
built. Anything that differs means a new copy. The list holds each file's content hash, taken from the bytes
read out of the user's installation. Each Tavotto process checks every hash before its first use of a copy
and checks sizes and modification times after that, so a replay does not read the whole copy every time.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
import threading
import time
import uuid
from collections.abc import Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from . import config, runtime
from .fixtools import winappcontainer

#: Part of every key. Raise it when the layout of a copy changes.
FORMAT = 2
#: A shared location for one test job, where every case has its own data directory.
CACHE_VARIABLE = "TAVOTTO_R_RUNTIME_CACHE_DIR"
UNUSED_SECONDS = 30 * 24 * 3600
ABANDONED_SECONDS = 6 * 3600
_RECORD = "ready.json"
_COPY_THREADS = 8
_PROFILE = ("r-runtime", "library", "base", "R", "Rprofile")
_BUILD_LOCK = threading.Lock()
_LEASES: dict[Path, int] = {}
_LEASES_LOCK = threading.Lock()
#: Copies and fonts whose content this process has hashed.
_VERIFIED: set[Path] = set()


@dataclass(frozen=True)
class Installation:
    """The selected R and the package libraries it reports."""

    root: Path
    terminal: Path
    libraries: tuple[Path, ...]


@dataclass(frozen=True)
class Entry:
    source: Path
    relative: str
    directory: bool
    size: int
    modified: int


@dataclass(frozen=True)
class Copy:
    """A runtime an isolated process can start. `shared` is None for a copy in its own workspace."""

    home: Path
    executable: Path
    libraries: tuple[Path, ...]
    shared: Path | None = None
    reused: bool = False


def _redirect(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    )


def _walk(source: Path, relative: str) -> Iterator[Entry]:
    info = source.lstat()
    if _redirect(info):
        raise winappcontainer.Unavailable("The R runtime contains an external path redirect.")
    yield Entry(source, relative, True, 0, 0)
    pending = [(source, relative)]
    while pending:
        folder, prefix = pending.pop()
        with os.scandir(folder) as entries:
            for item in entries:
                info = item.stat(follow_symlinks=False)
                if _redirect(info):
                    raise winappcontainer.Unavailable(
                        "The R runtime contains an external path redirect."
                    )
                name = f"{prefix}/{item.name}"
                if stat.S_ISDIR(info.st_mode):
                    yield Entry(Path(item.path), name, True, 0, 0)
                    pending.append((Path(item.path), name))
                else:
                    yield Entry(Path(item.path), name, False, info.st_size, info.st_mtime_ns)


def discover(interpreter: str, environment: dict[str, str]) -> Installation:
    launcher = Path(interpreter).resolve(strict=True)
    bin_dir = launcher.parent
    root = bin_dir.parent if bin_dir.name.lower() == "bin" else bin_dir.parent.parent
    choices = (bin_dir / "Rterm.exe", root / "bin" / "x64" / "Rterm.exe")
    terminal = next((path.resolve() for path in choices if path.is_file()), None)
    if (
        terminal is None
        or not terminal.is_relative_to(root)
        or not (terminal.parent / "R.dll").is_file()
        or not (root / "library" / "base").is_dir()
        or not (root / "etc").is_dir()
    ):
        raise winappcontainer.Unavailable("The selected R installation could not be staged.")

    # Only the already selected R binary and base functions run here. No
    # user source or startup profiles are loaded during library discovery.
    discovery_env = {key: value for key, value in environment.items() if key.upper() != "R_TESTS"}
    discovery_env.update(
        R_DEFAULT_PACKAGES="NULL", R_SCRIPT_DEFAULT_PACKAGES="NULL", R_ENABLE_JIT="0"
    )
    listing = subprocess.run(  # noqa: S603 - the native session attested the selected interpreter
        [
            interpreter,
            "--vanilla",
            "--default-packages=NULL",
            "-e",
            "writeLines(enc2utf8(.libPaths()), useBytes = TRUE)",
        ],
        cwd=bin_dir,
        env=discovery_env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=runtime.CREATE_NO_WINDOW,
        timeout=30,
        check=True,
        encoding="utf-8",
    )
    paths = dict.fromkeys(
        Path(row).resolve() for row in listing.stdout.splitlines() if Path(row).is_absolute()
    )
    return Installation(root, terminal, tuple(path for path in paths if path != root / "library"))


def scan(installation: Installation) -> list[Entry]:
    """Every file a copy needs, with the identity that decides whether a copy is still current."""
    entries = []
    for name in ("bin", "etc", "library", "modules", "share"):
        folder = installation.root / name
        if folder.is_dir():
            entries += _walk(folder, f"r-runtime/{name}")
    for index, library in enumerate(installation.libraries):
        packages = [
            package for package in sorted(library.iterdir()) if (package / "DESCRIPTION").is_file()
        ]
        for package in packages:
            if package.resolve() != package or getattr(package, "is_junction", lambda: False)():
                raise winappcontainer.Unavailable(
                    "The R library contains an external path redirect."
                )
            entries += _walk(package, f"r-library-{index}/{package.name}")
    return entries


def _identity(entries: Iterable[Entry]) -> list[tuple[str, int, int]]:
    return sorted((entry.relative, entry.size, entry.modified) for entry in entries)


def _key(installation: Installation, entries: list[Entry], profile: bytes) -> str:
    digest = hashlib.sha256()
    for part in (
        FORMAT,
        str(installation.root),
        str(installation.terminal),
        [str(library) for library in installation.libraries],
        hashlib.sha256(profile).hexdigest(),
        _identity(entries),
    ):
        digest.update(json.dumps(part, ensure_ascii=True).encode() + b"\n")
    return digest.hexdigest()[:16]


def _digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        while chunk := file.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def _copy_file(entry: Entry, destination: Path) -> tuple[str, str]:
    """Copy one file and hash the bytes that were written."""
    target = destination / entry.relative
    digest = hashlib.sha256()
    with entry.source.open("rb") as source, target.open("xb") as copied:
        while chunk := source.read(1 << 20):
            digest.update(chunk)
            copied.write(chunk)
    shutil.copystat(entry.source, target)
    return entry.relative, digest.hexdigest()


def _copy(entries: list[Entry], destination: Path, profile: bytes) -> dict[str, str]:
    """Copy every entry. Returns the content hash of each copied file."""
    folders = {f"{entry.relative.split('/', 1)[0]}" for entry in entries}
    folders.update(entry.relative for entry in entries if entry.directory)
    for folder in sorted(folders):
        (destination / folder).mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(_COPY_THREADS, thread_name_prefix="r-runtime") as pool:
        files = [entry for entry in entries if not entry.directory]
        # Reading every result surfaces the first copy failure.
        digests = dict(pool.map(lambda entry: _copy_file(entry, destination), files))
    target = destination.joinpath(*_PROFILE)
    original = target.read_bytes()
    os.chmod(target, stat.S_IREAD | stat.S_IWRITE)
    target.write_bytes(profile + b"\n" + original)
    digests["/".join(_PROFILE)] = hashlib.sha256(profile + b"\n" + original).hexdigest()
    return digests


def _opened(installation: Installation, location: Path, entries: list[Entry], **details) -> Copy:
    home = location / "r-runtime"
    names = dict.fromkeys(entry.relative.split("/", 1)[0] for entry in entries)
    return Copy(
        home,
        home / installation.terminal.relative_to(installation.root),
        tuple(location / name for name in names if name != "r-runtime"),
        **details,
    )


def private(installation: Installation, workspace: Path, profile: bytes) -> Copy:
    """A complete copy inside one disposable workspace."""
    entries = scan(installation)
    _copy(entries, workspace, profile)
    return _opened(installation, workspace, entries)


def cache_root() -> Path:
    override = os.environ.get(CACHE_VARIABLE)
    return Path(override) if override else config.data_path("cache", "ggplot-r")


def _contents(location: Path) -> list[Entry]:
    entries = []
    for child in sorted(location.iterdir()):
        if child.name != _RECORD:
            entries += _walk(child, child.name) if child.is_dir() else [None]
    if None in entries:
        raise winappcontainer.Unavailable("The shared R runtime contains an unexpected file.")
    return entries


def _hashes_match(location: Path, rows: list[list]) -> bool:
    files = [(location / relative, digest) for relative, _, _, digest in rows if digest]
    with ThreadPoolExecutor(_COPY_THREADS, thread_name_prefix="r-runtime") as pool:
        return all(pool.map(lambda item: _digest(item[0]) == item[1], files))


def _current(location: Path) -> bool:
    """Is this copy complete and exactly as it was built?"""
    try:
        # A replaced folder would make the copy, and the program in it, come from elsewhere.
        if _redirect(location.lstat()):
            return False
        record = json.loads((location / _RECORD).read_text(encoding="utf-8"))
        rows = record["files"]
        if [tuple(row[:3]) for row in rows] != _identity(_contents(location)):
            return False
        if location not in _VERIFIED:
            if not _hashes_match(location, rows):
                return False
            _VERIFIED.add(location)
        return True
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        return False


def _remove(location: Path) -> bool:
    """Delete a copy unless a replay is using it.

    An open record keeps Windows from renaming its folder, so this also respects another Tavotto process.
    """
    with _LEASES_LOCK:
        if _LEASES.get(location):
            return False
        _VERIFIED.discard(location)
        try:
            if _redirect(location.lstat()):
                # Remove the link itself, never what it points to.
                try:
                    os.unlink(location)
                except OSError:
                    os.rmdir(location)  # a Windows junction
                return True
        except OSError:
            return False
        discarded = location.with_name(f".trash-{uuid.uuid4().hex[:8]}")
        try:
            location.rename(discarded)
        except OSError:
            return False

    def writable(action, path, _error):
        try:
            os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
            action(path)
        except OSError:
            pass

    shutil.rmtree(discarded, onerror=writable)
    return True


def _clean(root: Path, keep: Path, installation: Installation) -> None:
    """Keep one copy of each R. Remove copies unused for a month and interrupted work."""
    now = time.time()
    for location in root.iterdir():
        try:
            if location == keep or not location.is_dir() or location.name == "fonts":
                continue
            if location.name.startswith("."):
                expired = now - location.stat().st_mtime > ABANDONED_SECONDS
            else:
                record = location / _RECORD
                owner = json.loads(record.read_text(encoding="utf-8")).get("r")
                expired = owner == str(installation.root) or (
                    now - record.stat().st_mtime > UNUSED_SECONDS
                )
        except (OSError, ValueError, AttributeError):
            expired = True
        if expired:
            _remove(location)
    fonts = root / "fonts"
    for location in fonts.iterdir() if fonts.is_dir() else ():
        with _ignored():
            if now - location.stat().st_mtime > UNUSED_SECONDS:
                _remove(location)


@contextmanager
def _ignored():
    try:
        yield
    except OSError:
        pass


def _build(
    root: Path, location: Path, installation: Installation, entries: list[Entry], profile: bytes
) -> None:
    partial = root / f".partial-{uuid.uuid4().hex[:8]}"
    partial.mkdir()
    try:
        # Grant access while the folder is empty. Every file then inherits it.
        winappcontainer.grant_runtime(partial)
        digests = _copy(entries, partial, profile)
        if _identity(scan(installation)) != _identity(entries):
            raise winappcontainer.Unavailable("The R installation changed while it was copied.")
        rows = [
            [*identity, None if (partial / identity[0]).is_dir() else digests[identity[0]]]
            for identity in _identity(_contents(partial))
        ]
        record = {"format": FORMAT, "r": str(installation.root), "files": rows}
        (partial / _RECORD).write_text(json.dumps(record), encoding="utf-8")
        try:
            partial.rename(location)
            _VERIFIED.add(location)
        except OSError:
            # Another Tavotto process may have finished the same copy first.
            if not _current(location):
                raise
    finally:
        if partial.exists():
            _remove(partial)


@contextmanager
def shared(installation: Installation, profile: bytes):
    """Lease the current read-only copy, building it when there is none."""
    root = cache_root()
    root.mkdir(parents=True, exist_ok=True)
    root = root.resolve(strict=True)
    entries = scan(installation)
    location = root / _key(installation, entries, profile)
    with _BUILD_LOCK:
        reused = _current(location)
        if not reused:
            if location.exists() and not _remove(location):
                raise winappcontainer.Unavailable("A damaged R runtime copy is still in use.")
            _build(root, location, installation, entries, profile)
        record = (location / _RECORD).open("rb")
        with _LEASES_LOCK:
            _LEASES[location] = _LEASES.get(location, 0) + 1
    try:
        with _ignored():
            os.utime(location / _RECORD)
        with _ignored():
            _clean(root, location, installation)
        yield _opened(installation, location, entries, shared=location, reused=reused)
    finally:
        record.close()
        with _LEASES_LOCK:
            _LEASES[location] -= 1
            if not _LEASES[location]:
                del _LEASES[location]


def shared_font(source: Path, info: os.stat_result) -> Path:
    """Add one font to the read-only area. Fonts come and go without a new R copy."""
    fonts = cache_root().resolve(strict=True) / "fonts"
    if not fonts.is_dir():
        partial = fonts.with_name(f".partial-{uuid.uuid4().hex[:8]}")
        partial.mkdir()
        winappcontainer.grant_runtime(partial)
        try:
            partial.rename(fonts)
        except OSError:
            partial.rmdir()
            if not fonts.is_dir():
                raise
    identity = json.dumps([str(source), info.st_size, info.st_mtime_ns])
    folder = fonts / hashlib.sha256(identity.encode()).hexdigest()[:16]
    target = folder / source.name

    def current() -> bool:
        with _ignored():
            if any(_redirect(path.lstat()) for path in (fonts, folder, target)):
                return False
            copied = target.stat()
            if (copied.st_size, copied.st_mtime_ns) != (info.st_size, info.st_mtime_ns):
                return False
            if target not in _VERIFIED:
                if _digest(target) != _digest(source):
                    return False
                _VERIFIED.add(target)
            return True
        return False

    if not current():
        if _redirect(fonts.lstat()):
            raise winappcontainer.Unavailable("The shared fonts contain an external path redirect.")
        folder.mkdir(exist_ok=True)
        if _redirect(folder.lstat()):
            raise winappcontainer.Unavailable("The shared fonts contain an external path redirect.")
        partial = folder / f".{uuid.uuid4().hex[:8]}"
        shutil.copyfile(source, partial)
        os.utime(partial, ns=(info.st_atime_ns, info.st_mtime_ns))
        try:
            os.replace(partial, target)
        except OSError:
            partial.unlink(missing_ok=True)
        _VERIFIED.discard(target)
        if not current():
            raise winappcontainer.Unavailable("The font could not be prepared for R.")
    with _ignored():
        os.utime(folder)
    return target
