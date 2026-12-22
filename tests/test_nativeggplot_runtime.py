"""Native R replay process cleanup and integrity of the shared runtime copy (ADR 0224)."""

import json
import os
import shutil
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from tavotto.engine import nativeggplot_runtime as rr, nativeggplot_source as source
from tavotto.engine.fixtools import winappcontainer

PROFILE = b"# tavotto profile\n"


@pytest.fixture
def installed(tmp_path, monkeypatch):
    """A small R installation with one extra library, and a cache beside it."""
    root, library = tmp_path / "R", tmp_path / "user library"
    files = {
        root / "bin" / "x64" / "Rterm.exe": b"program",
        root / "bin" / "x64" / "R.dll": b"engine",
        root / "etc" / "Rprofile.site": b"site",
        root / "library" / "base" / "DESCRIPTION": b"base",
        root / "library" / "base" / "R" / "Rprofile": b"original profile",
        library / "ggplot2" / "DESCRIPTION": b"4.0.5",
        library / "ggplot2" / "R" / "code.rdb": b"code",
        library / "00LOCK-other" / "partial": b"not a package",
    }
    for path, content in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    (root / "library" / "base" / "empty").mkdir()
    granted = []

    def grant(folder):
        assert list(folder.iterdir()) == [], "access must be inherited, not applied file by file"
        granted.append(folder)

    monkeypatch.setattr(winappcontainer, "grant_runtime", grant)
    monkeypatch.setenv(rr.CACHE_VARIABLE, str(tmp_path / "cache"))
    return rr.Installation(root, root / "bin" / "x64" / "Rterm.exe", (library,))


def link(path, target):
    """A folder redirect that needs no privilege: a junction on Windows, a symbolic link elsewhere."""
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(path))
    else:
        path.symlink_to(target, target_is_directory=True)


def copies():
    return sorted(path.name for path in rr.cache_root().iterdir())


def test_one_copy_is_built_once_and_reused(installed, monkeypatch):
    with rr.shared(installed, PROFILE) as first:
        assert not first.reused and first.shared.parent == rr.cache_root()
        assert first.executable.read_bytes() == b"program"
        profile = first.home / "library" / "base" / "R" / "Rprofile"
        assert profile.read_bytes() == PROFILE + b"\noriginal profile"
        assert (first.home / "library" / "base" / "empty").is_dir()
        (library,) = first.libraries
        assert sorted(path.name for path in library.iterdir()) == ["ggplot2"]
    monkeypatch.setattr(rr, "_copy", lambda *_: pytest.fail("the copy was built again"))
    with rr.shared(installed, PROFILE) as second:
        assert second.reused and second.shared == first.shared
    assert copies() == [first.shared.name]
    # The user's own installation is never changed.
    assert (installed.root / "library/base/R/Rprofile").read_bytes() == b"original profile"


@pytest.mark.parametrize("change", ["updated", "added", "removed", "profile"])
def test_any_change_in_the_installation_means_a_new_copy(installed, change):
    with rr.shared(installed, PROFILE) as before:
        pass
    package = installed.libraries[0] / "ggplot2"
    profile = PROFILE
    if change == "updated":
        code = package / "R" / "code.rdb"
        info = code.stat()
        code.write_bytes(b"CODE")  # the same size
        os.utime(code, ns=(info.st_atime_ns, info.st_mtime_ns + 1_000_000_000))
    elif change == "added":
        (package.parent / "svglite").mkdir()
        (package.parent / "svglite" / "DESCRIPTION").write_bytes(b"2.2.2")
    elif change == "removed":
        (package / "R" / "code.rdb").unlink()
    else:
        profile = PROFILE + b"# newer\n"
    with rr.shared(installed, profile) as after:
        assert not after.reused and after.shared != before.shared
    assert copies() == [after.shared.name], "one copy is kept for each R"


@pytest.mark.parametrize("damage", ["changed", "removed", "added", "added beside", "record"])
def test_a_damaged_copy_is_rebuilt(installed, damage):
    with rr.shared(installed, PROFILE) as copy:
        site = copy.home / "etc" / "Rprofile.site"
    if damage == "changed":
        site.write_bytes(b"other contents")
    elif damage == "removed":
        site.unlink()
    elif damage == "added":
        (copy.home / "etc" / "extra").write_bytes(b"x")
    elif damage == "added beside":
        (copy.shared / "extra").write_bytes(b"x")
    else:
        (copy.shared / "ready.json").write_bytes(b"{")
    with rr.shared(installed, PROFILE) as rebuilt:
        assert not rebuilt.reused
        assert (rebuilt.home / "etc" / "Rprofile.site").read_bytes() == b"site"
        assert not (rebuilt.home / "etc" / "extra").exists()
        assert not (rebuilt.shared / "extra").exists()


def test_a_copy_changed_without_a_trace_is_rebuilt_by_the_next_process(installed, monkeypatch):
    """Same size, same modification time, different bytes."""
    with rr.shared(installed, PROFILE) as copy:
        pass
    program, info = copy.executable, copy.executable.stat()
    os.chmod(program, 0o600)
    program.write_bytes(b"PROGRAM")
    os.utime(program, ns=(info.st_atime_ns, info.st_mtime_ns))
    with rr.shared(installed, PROFILE) as same_process:
        assert same_process.reused, "within one process only sizes and times are compared"
    monkeypatch.setattr(rr, "_VERIFIED", set())  # another Tavotto process
    with rr.shared(installed, PROFILE) as rebuilt:
        assert not rebuilt.reused and rebuilt.executable.read_bytes() == b"program"
    with rr.shared(installed, PROFILE) as again:
        assert again.reused


def test_a_copy_replaced_by_a_link_is_not_followed(installed, tmp_path, monkeypatch):
    with rr.shared(installed, PROFILE) as copy:
        pass
    elsewhere = tmp_path / "elsewhere"
    copy.shared.rename(elsewhere)
    link(copy.shared, elsewhere)
    monkeypatch.setattr(rr, "_VERIFIED", set())
    with rr.shared(installed, PROFILE) as rebuilt:
        assert not rebuilt.reused and not rr._redirect(rebuilt.shared.lstat())
    assert (elsewhere / "ready.json").is_file(), "only the link is removed"


def test_fonts_are_not_written_through_a_link(installed, tmp_path):
    with rr.shared(installed, PROFILE):
        source = tmp_path / "Face.ttf"
        source.write_bytes(b"font")
        fonts, elsewhere = rr.cache_root() / "fonts", tmp_path / "elsewhere"
        elsewhere.mkdir()
        link(fonts, elsewhere)
        with pytest.raises(winappcontainer.Unavailable, match="redirect"):
            rr.shared_font(source, source.stat())
        assert list(elsewhere.iterdir()) == []


def test_an_interrupted_build_leaves_nothing_that_looks_ready(installed, monkeypatch):
    real = rr._copy_file

    def interrupted(entry, destination):
        if entry.source.name == "R.dll":
            raise OSError("disk full")
        return real(entry, destination)

    monkeypatch.setattr(rr, "_copy_file", interrupted)
    with pytest.raises(OSError, match="disk full"), rr.shared(installed, PROFILE):
        pass
    assert copies() == []
    monkeypatch.setattr(rr, "_copy_file", real)
    with rr.shared(installed, PROFILE) as copy:
        assert (copy.executable.parent / "R.dll").read_bytes() == b"engine"


def test_a_package_that_changes_during_the_copy_is_not_published(installed, monkeypatch):
    real = rr._copy

    def racing(*arguments):
        digests = real(*arguments)
        (installed.libraries[0] / "ggplot2" / "new").write_bytes(b"still installing")
        return digests

    monkeypatch.setattr(rr, "_copy", racing)
    with pytest.raises(winappcontainer.Unavailable), rr.shared(installed, PROFILE):
        pass
    assert copies() == []


def test_concurrent_replays_build_one_copy(installed, monkeypatch):
    builds, real, seen = [], rr._copy, []

    def slow(*arguments):
        builds.append(1)
        time.sleep(0.1)
        return real(*arguments)

    def replay():
        with rr.shared(installed, PROFILE) as copy:
            seen.append((copy.shared, copy.executable.is_file()))

    monkeypatch.setattr(rr, "_copy", slow)
    threads = [threading.Thread(target=replay) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert len(builds) == 1 and len(seen) == 4
    assert len(set(seen)) == 1 and seen[0][1]


def test_a_copy_in_use_is_kept_until_it_is_released(installed):
    with rr.shared(installed, PROFILE) as old:
        (installed.libraries[0] / "ggplot2" / "new").write_bytes(b"update")
        with rr.shared(installed, PROFILE) as new:
            assert old.executable.is_file() and new.shared != old.shared
        assert old.executable.is_file()
    with rr.shared(installed, PROFILE):
        assert copies() == [new.shared.name]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows keeps the folder of an open file")
def test_another_process_cannot_remove_a_copy_in_use(installed, monkeypatch):
    with rr.shared(installed, PROFILE) as copy:
        with monkeypatch.context() as elsewhere:
            elsewhere.setattr(rr, "_LEASES", {})  # another process has its own registry
            assert not rr._remove(copy.shared)
        assert copy.executable.is_file()


def test_unused_copies_and_abandoned_work_are_removed(installed, tmp_path):
    with rr.shared(installed, PROFILE) as copy:
        pass
    root, day = rr.cache_root(), 24 * 3600

    def other(name, age, owner="another R"):
        folder = root / name
        folder.mkdir()
        (folder / "ready.json").write_text(json.dumps({"r": owner, "files": []}))
        moment = time.time() - age
        os.utime(folder / "ready.json", (moment, moment))
        os.utime(folder, (moment, moment))

    other("recent", 3 * day)
    other("unused", 31 * day)
    other(".partial-active", 60)
    other(".partial-old", day)
    font = root / "fonts" / "old"
    font.mkdir(parents=True)
    os.utime(font, (time.time() - 31 * day,) * 2)
    with rr.shared(installed, PROFILE):
        pass
    assert copies() == sorted([copy.shared.name, "recent", ".partial-active", "fonts"])
    assert list((root / "fonts").iterdir()) == []


@pytest.mark.parametrize("where", ["runtime", "package"])
def test_links_out_of_the_installation_are_refused(installed, tmp_path, where):
    (tmp_path / "private").mkdir()
    parent = installed.root / "etc" if where == "runtime" else installed.libraries[0] / "ggplot2"
    link(parent / "link", tmp_path / "private")
    with pytest.raises(winappcontainer.Unavailable, match="redirect"):
        with rr.shared(installed, PROFILE):
            pass
    with pytest.raises(winappcontainer.Unavailable, match="redirect"):
        rr.private(installed, tmp_path / "workspace", PROFILE)


def test_a_private_copy_stays_in_its_workspace(installed, tmp_path):
    workspace = tmp_path / "workspace"
    copy = rr.private(installed, workspace, PROFILE)
    assert copy.shared is None and copy.executable.is_relative_to(workspace)
    assert not rr.cache_root().exists()


def test_fonts_are_added_once_and_repaired(installed, tmp_path, monkeypatch):
    with rr.shared(installed, PROFILE) as copy:
        source = tmp_path / "Face.ttf"
        source.write_bytes(b"font")
        target = rr.shared_font(source, source.stat())
        assert target.read_bytes() == b"font" and target.name == "Face.ttf"
        real = shutil.copyfile
        monkeypatch.setattr(rr.shutil, "copyfile", lambda *_: pytest.fail("copied again"))
        assert rr.shared_font(source, source.stat()) == target
        monkeypatch.setattr(rr.shutil, "copyfile", real)
        target.write_bytes(b"damaged")
        assert rr.shared_font(source, source.stat()).read_bytes() == b"font"
        info = target.stat()
        target.write_bytes(b"FONT")  # same size and time: noticed by the next process
        os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns))
        rr._VERIFIED.discard(target)
        assert rr.shared_font(source, source.stat()).read_bytes() == b"font"
    with rr.shared(installed, PROFILE) as again:
        assert again.reused and again.shared == copy.shared, "fonts do not change the R copy"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows access control")
def test_isolated_processes_get_read_access_only(tmp_path):
    import subprocess

    folder = tmp_path / "共享 R"
    folder.mkdir()
    winappcontainer.grant_runtime(folder)
    (folder / "inner").mkdir()
    (folder / "inner" / "file.txt").write_text("x")
    rules = subprocess.run(
        ["icacls", str(folder / "inner" / "file.txt")], capture_output=True, check=True
    ).stdout.decode("mbcs")
    (rule,) = [line.strip() for line in rules.splitlines() if "S-1-15-3-" in line]
    assert rule.endswith("(I)(RX)")


@pytest.mark.parametrize("started", [False, True])
def test_a_replay_falls_back_to_its_own_copy(monkeypatch, started):
    """The edit still works. Only a copy that R cannot run from is given up for this session."""
    failed, shares = threading.Event(), []
    monkeypatch.setattr(source, "_SHARED_RUNTIME_FAILED", failed)
    monkeypatch.setattr(source, "_uses_shared_runtime", lambda: not failed.is_set())

    def replay(*_arguments, share, **_options):
        shares.append(share)
        if share:
            raise source._SharedRuntimeFailed("test", started=started)
        return "replayed"

    monkeypatch.setattr(source, "_replay", replay)
    target = SimpleNamespace(object_name="plot")
    for _ in range(2):
        assert source.replay(None, target, "plot", [], 100) == "replayed"
    assert shares == ([True, False, False] if started else [True, False, True, False])


def test_a_font_retry_still_happens_once_after_the_fallback(monkeypatch):
    calls = []
    monkeypatch.setattr(source, "_SHARED_RUNTIME_FAILED", threading.Event())
    monkeypatch.setattr(source, "_uses_shared_runtime", lambda: True)

    def replay(*_arguments, share, original_for_retry, **_options):
        calls.append((share, original_for_retry))
        if share:
            raise source._SharedRuntimeFailed("test", started=False)
        raise source._RetryWithoutFontFamily(b"original")

    monkeypatch.setattr(source, "_replay", replay)
    with pytest.raises(source._RetryWithoutFontFamily):
        source.replay(None, SimpleNamespace(object_name="plot"), "plot", [], 100)
    assert calls == [(True, None), (False, None), (False, b"original")]


@pytest.mark.parametrize("outcome", ["gone", "alive", "denied", "failed", "timeout"])
def test_r_replay_only_tolerates_a_confirmed_group_exit(tmp_path, outcome):
    import errno
    import subprocess
    from unittest.mock import Mock, call, patch, sentinel

    # Exercise the POSIX cleanup contract without sending signals or requiring R on the host.
    send = Mock()
    denied = PermissionError(errno.EPERM, "group exiting")
    with (
        patch.object(subprocess, "Popen") as start,
        patch.object(source, "os", SimpleNamespace(killpg=send)),
        patch.object(source, "signal", SimpleNamespace(SIGKILL=sentinel.SIGKILL)),
        patch.object(source, "time"),
    ):
        proc = start.return_value.__enter__.return_value
        proc.pid = 4321
        proc.returncode = proc.wait.return_value = int(outcome == "failed")
        send.side_effect = [denied, denied, ProcessLookupError()]
        if outcome == "timeout":
            proc.returncode = None
            proc.wait.side_effect = subprocess.TimeoutExpired("Rscript", 120)
        if outcome == "alive":
            send.side_effect = [denied, None]
        if outcome == "denied":
            send.side_effect = denied

        def replay():
            source._run(["Rscript"], tmp_path, {})

        if outcome == "gone":
            replay()
            assert start.call_args.kwargs["start_new_session"] is True
            assert send.call_args_list == [
                call(proc.pid, sentinel.SIGKILL),
                call(proc.pid, 0),
                call(proc.pid, 0),
            ]
        elif outcome == "failed":
            with pytest.raises(source._SourceProgramFailed):
                replay()
        else:
            with pytest.raises(PermissionError):
                replay()
            assert send.call_count == 1 if outcome == "timeout" else send.call_count > 1
            assert all(item == call(proc.pid, 0) for item in send.call_args_list[1:])
