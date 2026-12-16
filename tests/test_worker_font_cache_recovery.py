"""A valid but incomplete Matplotlib font cache must not block the built-in default font."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

import pytest

from tavotto.engine import pool, runtime

try:
    WORKER_PY = pool.find_worker_python()
except pool.WorkerError:
    WORKER_PY = None

pytestmark = pytest.mark.skipif(WORKER_PY is None, reason="Matplotlib worker unavailable")


@pytest.mark.parametrize("stale_default", [False, True], ids=["missing", "stale-path"])
def test_incomplete_font_cache_recovers_in_worker_without_modifying_the_cache(
    tmp_path, monkeypatch, stale_default
):
    """The files exist, but the cached default faces are absent or point nowhere."""
    project = tmp_path / "project"
    project.mkdir()
    cache = tmp_path / "font-cache"
    cache.mkdir()
    seed_cache = tmp_path / "seed-cache"
    seed_cache.mkdir()
    # Create the actual worker interpreter's own cache format, without importing
    # Matplotlib into the Flask/pytest interpreter or touching the user's cache.
    seed = """\
import copy, dataclasses, sys
from pathlib import Path
import matplotlib as mpl
from matplotlib import font_manager as fm
assert (Path(mpl.get_data_path()) / 'fonts' / 'ttf' / 'DejaVuSans-Bold.ttf').is_file()
manager = copy.copy(fm.fontManager)
default_face = copy.copy(next(e for e in manager.ttflist if e.name == manager.defaultFamily['ttf']))
manager.ttflist = [e for e in manager.ttflist if e.name.startswith('STIX')][:9]
assert len(manager.ttflist) == 9
assert not any(e.name == manager.defaultFamily['ttf'] for e in manager.ttflist)
if sys.argv[2] == 'True':
    manager.ttflist.append(dataclasses.replace(default_face, fname=str(Path(sys.argv[1]) / 'missing-default.ttf')))
manager.afmlist = []
fm.json_dump(manager, Path(sys.argv[1]) / ('fontlist-v' + str(fm.FontManager.__version__) + '.json'))
"""
    seed_env = {**os.environ, "MPLCONFIGDIR": str(seed_cache), "PYTHONIOENCODING": "utf-8"}
    subprocess.run(
        [WORKER_PY, "-c", seed, str(cache), str(stale_default)],
        env=seed_env,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
    )
    cache_files = {p.name: p.read_bytes() for p in cache.iterdir()}
    healthy_cache_files = {p.name: p.read_bytes() for p in seed_cache.iterdir()}
    assert len(cache_files) == 1
    (project / "plot.py").write_text(
        "from pathlib import Path\n"
        "from matplotlib import font_manager as fm\n"
        "import matplotlib.pyplot as plt\n"
        "assert any(e.name.startswith('STIX') for e in fm.fontManager.ttflist)\n"
        "p = fm.findfont(fm.FontProperties(family=['DejaVu Sans'], weight='bold'), "
        "fallback_to_default=False, rebuild_if_missing=False)\n"
        "assert Path(str(p)).name == 'DejaVuSans-Bold.ttf', p\n"
        "plt.plot([1, 2]); plt.title('test', fontweight='bold')\n"
        "plt.savefig('figure.png')\n",
        encoding="utf-8",
    )

    def render_with(mpl_cache):
        monkeypatch.setenv("MPLCONFIGDIR", str(mpl_cache))
        worker = pool.one_shot("plot.py", str(project), "__main__")
        try:
            result = worker.ensure_built()
            assert "figure" in result["stems"]
            return worker.render_png("figure", 640).read_bytes()
        finally:
            pool.discard(worker)

    healthy = render_with(seed_cache)
    repaired = render_with(cache)
    assert repaired == healthy
    assert {p.name: p.read_bytes() for p in cache.iterdir()} == cache_files
    assert {p.name: p.read_bytes() for p in seed_cache.iterdir()} == healthy_cache_files


def test_healthy_registry_is_not_rescanned_and_failed_recovery_is_not_claimed(tmp_path):
    """A healthy cache is left alone; a rescan without a usable default changes nothing."""
    cache = tmp_path / "font-cache"
    cache.mkdir()
    check = """\
from types import SimpleNamespace
from matplotlib import font_manager as fm
from tavotto.engine import worker

manager = fm.fontManager
calls = []
def empty_rescan():
    calls.append(True)
    return SimpleNamespace(ttflist=[], afmlist=[])
fm.FontManager = empty_rescan
assert worker._repair_incomplete_font_registry() is False
assert calls == []

default = manager.defaultFamily['ttf'].casefold()
manager.ttflist[:] = [e for e in manager.ttflist if e.name.casefold() != default]
ttf, afm = list(manager.ttflist), list(manager.afmlist)
# Matplotlib's own data dir unusable too: only then the full rescan runs, and it finds nothing
worker._bundled_ttf_entries = lambda _fm: []
assert worker._repair_incomplete_font_registry() is False
assert calls == [True]
assert manager.ttflist == ttf and manager.afmlist == afm
assert fm.fontManager is manager
"""
    env = {**os.environ, "MPLCONFIGDIR": str(cache), "PYTHONIOENCODING": "utf-8"}
    subprocess.run(
        [WORKER_PY, "-c", check],
        env=env,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
    )


def test_missing_default_is_restored_from_matplotlibs_own_fonts_without_a_system_rescan(tmp_path):
    """The repair must not enumerate every system font on each build.

    A full `FontManager()` walks all system fonts (macOS: `system_profiler`, ~20 s measured on a
    machine whose cache had lost DejaVu Sans). The user's cache is deliberately not rewritten, so
    every new worker paid it again on every build. The default family ships inside Matplotlib,
    so it is restored from there and the system rescan is not reached.
    """
    cache = tmp_path / "font-cache"
    cache.mkdir()
    check = """\
from pathlib import Path
import matplotlib as mpl
from matplotlib import font_manager as fm
from tavotto.engine import worker

manager = fm.fontManager
def no_rescan():
    raise AssertionError("full system font rescan")
fm.FontManager = no_rescan
default = manager.defaultFamily['ttf'].casefold()
others = [e for e in manager.ttflist if e.name.casefold() != default]
manager.ttflist[:] = others
assert worker._repair_incomplete_font_registry() is True
assert fm.fontManager is manager
# existing entries keep their order and come first; only Matplotlib's own faces are added
assert manager.ttflist[: len(others)] == others
data = Path(mpl.get_data_path()).resolve()
added = manager.ttflist[len(others):]
assert added and all(data in Path(e.fname).resolve().parents for e in added)
p = fm.findfont(fm.FontProperties(family=['DejaVu Sans'], weight='bold'),
                fallback_to_default=False, rebuild_if_missing=False)
assert Path(str(p)).name == 'DejaVuSans-Bold.ttf', p
# already usable now: a second call is a no-op
assert worker._repair_incomplete_font_registry() is False
"""
    env = {**os.environ, "MPLCONFIGDIR": str(cache), "PYTHONIOENCODING": "utf-8"}
    subprocess.run(
        [WORKER_PY, "-c", check],
        env=env,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
    )


@pytest.mark.skipif(sys.platform != "darwin", reason="Core Text is macOS only")
def test_first_worker_and_chart_imports_preserve_real_system_faces_without_a_report(tmp_path):
    """Compare each worker's full font inventory to this host's own cold Matplotlib."""
    import json
    from pathlib import Path

    code = """\
import hashlib, json, subprocess, sys
from pathlib import Path

real = subprocess.check_output
seen = []

def record(*a, **kw):
    if a and a[0] == ["system_profiler", "-xml", "SPFontsDataType"]:
        seen.append(True)
    return real(*a, **kw)

subprocess.check_output = record
arm = sys.argv[1]
if arm == "chart":
    sys.argv[1:] = ["--task", "chart"]
elif arm == "script":
    sys.argv[1:] = ["--script", "/test.py", "--figures-dir", "/test", "--entry", "main"]
if arm != "native":
    from tavotto.engine import worker
    assert worker._FIXED_CHART_TASK == (arm == "chart")
    assert subprocess.check_output is record
from matplotlib import font_manager as fm
entries = sorted(
    (str(e.fname), str(getattr(e, "index", None)), e.name, str(e.style), str(e.weight),
     str(e.variant), str(e.stretch)) for e in fm.fontManager.ttflist
)
assert entries and any(str(Path(p).resolve()).startswith("/System/Library/Fonts/") for p, *_ in entries)
import matplotlib as mpl
observed = 0
if arm != "native":
    catalog = worker._PKG.facemetadata
    assert fm.ttfFontProperty.__name__ == "ttfFontProperty"
    assert "facemetadata" not in sys.modules
    for key, earlier in catalog.imported.items():
        fresh = worker._PKG.overrides.open_font_face(key[0], key[-1])
        assert earlier == catalog.measure(fresh)
        observed += 1
print(json.dumps({"reports": len(seen), "observed": observed,
                  "has_probe": hasattr(fm, "_get_macos_fonts"),
                  "version": mpl.__version__, "faces": len(entries),
                  "digest": hashlib.sha256(json.dumps(entries).encode()).hexdigest()}))
"""

    def measure(arm):
        env = {**os.environ, "MPLCONFIGDIR": str(tmp_path / arm), "PYTHONIOENCODING": "utf-8"}
        env.pop("MPL_IGNORE_SYSTEM_FONTS", None)
        # No extra fc-list (as in a Finder launch). Keep the session's genuine profiler
        # output cache on the reference arm. Production must resolve Apple's executable.
        profiler = shutil.which("system_profiler")
        assert profiler
        env["PATH"] = "/usr/bin:/usr/sbin:/bin:/sbin"
        if arm == "native":
            env["PATH"] = os.path.dirname(profiler) + os.pathsep + env["PATH"]
        args = ["-B"] if arm == "native" else runtime.worker_args(bundled=arm == "worker")
        return json.loads(
            subprocess.check_output([WORKER_PY, *args, "-c", code, arm], env=env, timeout=180)
        )

    native, worker, chart, script = map(measure, ("native", "worker", "chart", "script"))
    # Older user installations (including our minimum 3.8) already use just the
    # system directories. Never claim a speedup there. In the shipped versions
    # require positive evidence of the original query before testing its removal.
    lock = Path(__file__).resolve().parents[1] / "packaging" / "runtime-lock.json"
    targets = json.loads(lock.read_text(encoding="utf-8"))["targets"]
    shipped = {v["packages"]["matplotlib"] for k, v in targets.items() if k.startswith("macos-")}
    assert shipped
    expected = native["version"] in shipped or native["has_probe"]
    assert native.pop("reports") == int(expected)
    assert worker.pop("reports") == 0
    assert chart.pop("reports") == 0
    assert script.pop("reports") == 0
    assert native.pop("observed") == 0
    assert chart.pop("observed") == 0
    assert script.pop("observed") == 0
    observed = worker.pop("observed")
    if native["version"] in shipped:
        assert observed > 0
    assert native == worker == chart == script


def test_imported_font_measurements_are_bound_to_file_face_and_thread(tmp_path):
    """A TTC's other face, an unrelated call or later replacement cannot inherit old coverage."""
    check = """\
import sys, threading
from pathlib import Path
from types import ModuleType, SimpleNamespace
from tavotto.engine import worker

catalog = worker._PKG.facemetadata
manifest = worker._PKG.manifest
assert "facemetadata" not in sys.modules
catalog.imported.clear()
path = Path(sys.argv[1]).resolve() / "family.ttc"
path.write_bytes(b"old")
other = path.with_name("other.ttc")
other.write_bytes(b"other")
fm = ModuleType("matplotlib.font_manager")
exec('''
def ttfFontProperty(font):
    return font.entry
class FontManager:
    def addfont(self, font):
        return ttfFontProperty(font)
''', fm.__dict__)
original = fm.ttfFontProperty
manager = fm.FontManager()
def face(p, i):
    item = SimpleNamespace(fname=str(p), index=i)
    return SimpleNamespace(entry=item, fname=str(p), face_index=i, get_sfnt=lambda: {},
        get_charmap=lambda: {65: 1}, get_char_index=lambda cp: int(i == 1 and cp == 0x4E2D))
latin, other_face = face(path, 0), face(path, 1)
class Stop(Exception):
    pass
try:
    with catalog._observe_system_faces(fm, [str(path)]):
        assert fm.ttfFontProperty(latin) is latin.entry
        thread = threading.Thread(target=manager.addfont, args=(latin,))
        thread.start()
        thread.join(10)
        assert not thread.is_alive()
        unrelated = face(other, 0)
        assert manager.addfont(unrelated) is unrelated.entry
        def denied():
            raise OSError("transient")
        for operation in ("get_sfnt", "get_charmap"):
            broken = face(path, 0)
            setattr(broken, operation, denied)
            assert manager.addfont(broken) is broken.entry
        assert not catalog.imported
        assert manager.addfont(latin) is latin.entry
        assert manager.addfont(other_face) is other_face.entry
        assert len(catalog.imported) == 2
        path.write_bytes(b"replacement")
        assert manager.addfont(latin) is latin.entry
        assert len(catalog.imported) == 2
        raise Stop
except Stop:
    pass
assert fm.ttfFontProperty is original
keys = sorted(catalog.imported)
assert len(keys)==2
assert manifest._face_metadata(keys[0]) == (True, {})
assert manifest._face_metadata(keys[1]) == (False, {})
assert not catalog.imported
new = catalog.font_file_key(path, 0)
assert new != keys[0] and manifest._face_metadata(new) == (False, {})
"""
    subprocess.run(
        [WORKER_PY, *runtime.worker_args(bundled=True), "-c", check, str(tmp_path)],
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        timeout=180,
        check=True,
        text=True,
        encoding="utf-8",
    )


@pytest.mark.skipif(sys.platform != "darwin", reason="Core Text is macOS only")
def test_bundled_inventory_uses_native_font_discovery_only_for_the_bundled_interpreter(
    tmp_path, monkeypatch
):
    """Same real import, two empty caches. Observe only the OS inventory request, not fc-list."""
    import json

    probe = """\
import subprocess, sys
original = subprocess.check_output
def observed(*args, **kwargs):
    if args and args[0] == ["system_profiler", "-xml", "SPFontsDataType"]:
        print("native-inventory", file=sys.stderr)
        return b'<?xml version="1.0"?><plist version="1.0"><array><dict><key>_items</key><array/></dict></array></plist>'
    return original(*args, **kwargs)
subprocess.check_output = observed
"""
    check = """\nassert subprocess.check_output is observed
print('query-supported', hasattr(sys.modules["matplotlib.font_manager"], "_get_macos_fonts"), file=sys.stderr)
"""
    monkeypatch.setenv("PATH", "/usr/bin:/usr/sbin:/bin:/sbin")
    monkeypatch.delenv("MPL_IGNORE_SYSTEM_FONTS", raising=False)
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "app"))
    monkeypatch.setenv("MPLCONFIGDIR", str(tmp_path / "user"))
    run = subprocess.run
    results = []

    def track(command, **kwargs):
        assert command[0] == WORKER_PY and command[-2] == "-c" and "-B" in command
        proc = run([*command[:-1], probe + command[-1] + check], **kwargs)
        assert proc.returncode == 0, proc.stderr
        results.append((proc.stderr.splitlines(), json.loads(proc.stdout)))
        return proc

    monkeypatch.setattr(subprocess, "run", track)
    for bundled in [False, True]:
        found = runtime.probe_packages(
            WORKER_PY, ["matplotlib.font_manager", "tavotto_no_such_pkg"], bundled=bundled
        )
        assert found["matplotlib.font_manager"] and found["tavotto_no_such_pkg"] is None
    (native, a), (shipped, b) = results
    assert a == b
    assert native.count("native-inventory") == int("query-supported True" in native)
    assert "native-inventory" not in shipped


@pytest.mark.skipif(sys.platform != "darwin", reason="Core Text is macOS only")
@pytest.mark.parametrize("bundled", [False, True])
def test_missing_package_health_check_uses_the_worker_font_query(tmp_path, monkeypatch, bundled):
    """A real worker import with an empty font cache still reports the missing dependency."""
    from tavotto.engine import projectenv

    monkeypatch.setenv("PATH", "/usr/bin:/usr/sbin:/bin:/sbin")
    monkeypatch.delenv("MPL_IGNORE_SYSTEM_FONTS", raising=False)
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("MPLCONFIGDIR", str(tmp_path / "external"))
    before = """\
import subprocess, sys
original = subprocess.check_output
def observe(*args, **kwargs):
    if args and args[0] == ["system_profiler", "-xml", "SPFontsDataType"]:
        print("full-font-report", file=sys.stderr)
        return b'<?xml version="1.0"?><plist version="1.0"><array><dict><key>_items</key><array/></dict></array></plist>'
    return original(*args, **kwargs)
subprocess.check_output = observe
"""
    after = """
assert subprocess.check_output is observe
assert sys.modules["matplotlib.font_manager"].fontManager.ttflist
print("checked-fonts", file=sys.stderr)
"""
    run = subprocess.run
    seen = []

    def track(command, **kwargs):
        assert command[0] == WORKER_PY and "-B" in command
        i = command.index("-c") + 1
        args = list(command)
        args[i] = before + args[i] + after
        proc = run(args, **kwargs)
        assert proc.returncode == 0, proc.stderr
        seen.extend(proc.stderr.splitlines())
        return proc

    monkeypatch.setattr(subprocess, "run", track)
    info = projectenv.probe_environment(WORKER_PY, "tavotto_no_such_pkg", bundled=bundled)
    assert info["code"] == projectenv.ERROR_MODULE_MISSING
    assert not info["ok"] and not info["requested_module_ok"]
    assert "checked-fonts" in seen
    assert "full-font-report" not in seen


def test_native_font_probe_is_scoped_and_uses_original_query_on_failure(tmp_path):
    """Only the importing thread's real font_manager query is eligible. Always undo on failure."""
    check = """\
import plistlib, shutil, subprocess, sys, threading
from types import ModuleType
from tavotto.engine import worker
fm = ModuleType("matplotlib.font_manager")
sys.modules[fm.__name__] = fm
exec('''
import subprocess
def _get_macos_fonts(*args, **kwargs):
    return subprocess.check_output(*args, **kwargs)
def other(*args):
    return subprocess.check_output(*args)
''', vars(fm))

cmd = ["system_profiler", "-xml", "SPFontsDataType"]
def original(*args, **kwargs):
    return b"original"

subprocess.check_output = original
shutil.which = lambda name: "/usr/sbin/system_profiler"
sys.platform = "darwin"
worker._PKG.facemetadata._coretext_font_paths = lambda: ["/test/字体.ttc"]
# Neither an ordinary import nor the script option or bytecode guard alone opts in.
with worker._macos_font_probe():
    assert subprocess.check_output is original
script = ["--script", "/test.py", "--figures-dir", "/test", "--entry", "main"]
sys.argv[1:] = script
with worker._macos_font_probe():
    assert subprocess.check_output is original
sys.argv[1:] = []
sys._xoptions[worker._STARTUP_BYTECODE_XOPTION] = True
with worker._macos_font_probe():
    assert subprocess.check_output is original
sys.argv[1:] = script
with worker._macos_font_probe():
    assert plistlib.loads(fm._get_macos_fonts(cmd)) == [{"_items": [{"path": "/test/字体.ttc"}]}]
    shutil.which = lambda name: "/custom/system_profiler"
    assert fm._get_macos_fonts(cmd) == b"original"
    shutil.which = lambda name: "/usr/sbin/system_profiler"
assert subprocess.check_output is original
sys.argv[1:] = []
worker._FIXED_CHART_TASK = True
with worker._macos_font_probe():
    assert plistlib.loads(fm._get_macos_fonts(cmd)) == [{"_items": [{"path": "/test/字体.ttc"}]}]
    shutil.which = lambda name: "/custom/system_profiler"
    assert fm._get_macos_fonts(cmd) == b"original"
    shutil.which = lambda name: "/usr/sbin/system_profiler"
assert subprocess.check_output is original
worker._FIXED_CHART_TASK = False
del sys._xoptions[worker._STARTUP_BYTECODE_XOPTION]
sys._xoptions[worker._CORETEXT_XOPTION] = True
class ImportFailed(Exception):
    pass
try:
    with worker._macos_font_probe():
        assert fm.other(cmd) == subprocess.check_output(cmd) == b"original"
        assert fm._get_macos_fonts(cmd, timeout=3) == b"original"
        assert fm._get_macos_fonts(["fc-list", "--help"]) == b"original"
        assert fm._get_macos_fonts(cmd + ["-detailLevel", "mini"]) == b"original"
        values = []
        thread = threading.Thread(target=lambda: values.append(fm._get_macos_fonts(cmd)))
        thread.start()
        thread.join(10)
        assert values == [b"original"]
        assert plistlib.loads(fm._get_macos_fonts(cmd)) == [{"_items": [{"path": "/test/字体.ttc"}]}]
        shutil.which = lambda name: "/custom/system_profiler"
        assert fm._get_macos_fonts(cmd) == b"original"
        shutil.which = lambda name: "/usr/sbin/system_profiler"
        original_frame = sys._getframe
        def denied(*args):
            raise PermissionError("no frame access")
        sys._getframe = denied
        try:
            assert fm._get_macos_fonts(cmd) == b"original"
        finally:
            sys._getframe = original_frame
        worker._PKG.facemetadata._coretext_font_paths = lambda: None
        assert fm._get_macos_fonts(cmd) == b"original"
        def broken():
            raise OSError("Core Text unavailable")
        worker._PKG.facemetadata._coretext_font_paths = broken
        assert fm._get_macos_fonts(cmd) == b"original"
        raise ImportFailed()
except ImportFailed:
    assert subprocess.check_output is original
else:
    raise AssertionError("swallowed import failure")
"""
    # Use a child to isolate Matplotlib, sys.modules and sys.platform from the test process.
    subprocess.run(
        [WORKER_PY, "-c", check],
        env={**os.environ, "MPLCONFIGDIR": str(tmp_path / "mpl"), "PYTHONIOENCODING": "utf-8"},
        timeout=180,
        check=True,
    )
