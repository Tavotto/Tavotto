"""合并组的 macOS 后端减量（`tests/support/macos_post_merge_only.txt`）的看护。

名单里的文件在合并组里不上 macOS，只由合入后全套检查在 macOS 上跑。坏掉的几个方向都不会有用例红，
所以逐条钉：名单混进与系统有关的文件、合入后那套也跟着减、Windows 被一起减、减量悄悄变成漏片。
准入条件真正由 `support/system_use.py` 在每次跑的时候核；这里读源码的那条只是便宜的第一道，单靠它不够（#3748）。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from support import shard

ROOT = Path(__file__).resolve().parents[1]
LIST = ROOT / "tests" / "support" / "macos_post_merge_only.txt"
CI = ROOT / ".github" / "workflows" / "ci.yml"
SUITE = ROOT / ".github" / "workflows" / "post-merge-suite.yml"
needs_workflows = pytest.mark.skipif(not CI.is_file(), reason="sdist 不带 .github")

#: 源码里出现任何一个就留在合并组。宁可多留：误留只是慢一点，误移要等合入后才发现。
SYSTEM_HINT = re.compile(
    r"darwin|macos|sys\.platform|platform\.system|os\.name\b|osascript|codesign|launchd|\.app\b|Library/"
    r"|windows|win32|posix"
    r"|\bsubprocess\b|\bsignal\b|os\.kill|\bpty\b|\bfcntl\b|multiprocessing|symlink|chmod|inode|st_ino"
    r"|casefold|unicodedata|sandbox|killpg|socket|Popen",
    re.IGNORECASE,
)


def test_no_listed_file_mentions_the_platform():
    """文件后来加了与系统有关的用例，这里会红：把它从名单里删掉，不要改正则。"""
    listed = shard.load_deferred(LIST, ROOT)
    touching = {
        f: m.group(0)
        for f in listed
        if (m := SYSTEM_HINT.search((ROOT / f).read_text(encoding="utf-8")))
    }
    assert not touching, f"这些文件涉及平台 / 进程 / 文件系统 / 网络，要留在合并组：{touching}"


@pytest.mark.parametrize(
    "text",
    [
        "tests/test_b.py\ntests/test_a.py\n",
        "tests/test_a.py\ntests/test_a.py\n",
        "tests/test_gone.py\n",
        "tests/conftest.py\n",
        "../tests/test_a.py\n",
        "tests\\test_a.py\n",
    ],
    ids=["unsorted", "duplicate", "missing", "not-a-test", "outside", "backslash"],
)
def test_a_bad_list_is_rejected(tmp_path, text):
    (tmp_path / "tests").mkdir()
    for name in ("test_a.py", "test_b.py", "conftest.py"):
        (tmp_path / "tests" / name).write_text("", encoding="utf-8")
    bad = tmp_path / "list.txt"
    bad.write_text(text, encoding="utf-8")
    with pytest.raises(shard.ShardError):
        shard.load_deferred(bad, tmp_path)


def test_an_empty_list_defers_nothing(tmp_path):
    empty = tmp_path / "list.txt"
    empty.write_text("# 只有注释\n\n", encoding="utf-8")
    assert shard.load_deferred(empty, tmp_path) == ()


@needs_workflows
def test_only_the_merge_group_macos_leg_defers_files():
    ci = CI.read_text(encoding="utf-8")
    option = f"--defer-files={LIST.relative_to(ROOT).as_posix()}"
    line = f"          ${{{{ matrix.os == 'macos-latest' && '{option}' || '' }}}}\n"
    code = "\n".join(ln for ln in ci.splitlines() if not ln.lstrip().startswith("#"))
    assert code.count("--defer-files") == 1 and line in ci
    start = ci.index("\n  backend-platforms:\n")
    assert start < ci.index(line) < ci.index("\n  compat-smoke:\n")


@needs_workflows
def test_the_post_merge_suite_runs_every_file_on_macos():
    others = [p for p in CI.parent.glob("*.yml") if p != CI]
    assert SUITE in others
    for path in others:
        assert "--defer-files" not in path.read_text(encoding="utf-8"), path.name
    mac = SUITE.read_text(encoding="utf-8").split("\n  backend-platforms-macos:\n", 1)[1]
    mac = mac.split("\n  compat-smoke:\n", 1)[0]
    shards = [int(x) for x in re.search(r"        shard: \[(.+)\]", mac).group(1).split(",")]
    count = int(re.search(r"--shard=.*matrix\.os == 'macos-latest' && (\d+) \|\|", mac).group(1))
    assert shards == list(range(1, count + 1))


def _collect(*args: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST_")}
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-p", "no:cacheprovider", *args],
        cwd=ROOT,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=240,
    )


FILES = ("tests/test_pytest_shard.py", "tests/test_hang_watchdog.py", "tests/test_ci_baseline.py")


def _nodeids(out: str) -> set[str]:
    return {ln.strip() for ln in out.splitlines() if ln.startswith("tests/") and "::" in ln}


def test_deferring_drops_exactly_the_listed_files_and_shards_cover_the_rest(tmp_path):
    names = tmp_path / "list.txt"
    names.write_text("tests/test_hang_watchdog.py\n", encoding="utf-8")
    everything = _nodeids(_collect(*FILES).stdout)
    assert len({n.split("::")[0] for n in everything}) == len(FILES)
    got: list[set[str]] = []
    for k in (1, 2):
        manifest = tmp_path / f"m{k}.json"
        run = _collect(
            *FILES, f"--shard={k}/2", f"--defer-files={names}", f"--shard-manifest={manifest}"
        )
        assert run.returncode == 0, run.stdout + run.stderr
        got.append(_nodeids(run.stdout))
        doc = json.loads(manifest.read_text(encoding="utf-8"))
        assert doc["deferred_files"] == ["tests/test_hang_watchdog.py"]
        assert doc["deferred_nodeids_total"] == len(everything) - doc["nodeids_total"] > 0
    assert not got[0] & got[1]
    kept = {n for n in everything if not n.startswith("tests/test_hang_watchdog.py::")}
    assert got[0] | got[1] == kept


def test_defer_files_without_a_shard_is_a_usage_error():
    run = _collect(FILES[0], f"--defer-files={LIST}")
    assert run.returncode == 4 and "--defer-files" in run.stderr


def test_a_list_naming_a_missing_file_stops_the_run(tmp_path):
    names = tmp_path / "list.txt"
    names.write_text("tests/test_not_here_any_more.py\n", encoding="utf-8")
    run = _collect(FILES[0], FILES[1], "--shard=1/2", f"--defer-files={names}")
    assert run.returncode == 4 and "test_not_here_any_more" in run.stderr


# ---------------------------------------------------------------- 现场核对（support/system_use.py）


def _run_listed(
    tmp_path: Path, body: str, *, listed: bool = True
) -> subprocess.CompletedProcess[str]:
    """临时仓库：真的 conftest 与 support，名单里只有一个文件，跑它。"""
    tests = tmp_path / "tests"
    tests.mkdir()
    shutil.copytree(
        ROOT / "tests" / "support", tests / "support", ignore=shutil.ignore_patterns("__pycache__")
    )
    for name in ("conftest.py", "import_architecture_baseline.json"):
        shutil.copy2(ROOT / "tests" / name, tests / name)
    (tmp_path / "src").symlink_to(ROOT / "src")
    shutil.copy2(ROOT / "pytest.ini", tmp_path / "pytest.ini")
    (tests / "test_probe.py").write_text(body, encoding="utf-8")
    names = "tests/test_probe.py\n" if listed else ""
    (tests / "support" / "macos_post_merge_only.txt").write_text(names, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST_")}
    env.update(PYTHONIOENCODING="utf-8", PYTHONPATH=str(ROOT / "src"))
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "tests/test_probe.py"],
        cwd=tmp_path,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=240,
    )


SPAWN = "import subprocess, sys\nsubprocess.run([sys.executable, '-c', ''], check=True)\n"
IN_TEST = "def test_a():\n" + "".join(f"    {ln}\n" for ln in SPAWN.splitlines())
IN_MODULE_FIXTURE = (
    "import pytest\n@pytest.fixture(scope='module')\ndef thing():\n"
    + "".join(f"    {ln}\n" for ln in SPAWN.splitlines())
    + "def test_a(thing):\n    pass\n"
)
IN_TEARDOWN = (
    "import pytest\n@pytest.fixture\ndef thing():\n    yield\n"
    + "".join(f"    {ln}\n" for ln in SPAWN.splitlines())
    + "def test_a(thing):\n    pass\n"
)
AT_IMPORT = SPAWN + "def test_a():\n    pass\n"
IN_THREAD = (
    "import threading, socket\ndef go():\n    s = socket.socket(); s.bind(('127.0.0.1', 0)); s.close()\n"
    "def test_a():\n    t = threading.Thread(target=go); t.start(); t.join()\n"
)
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="Windows 照跑全部，不核")


@posix_only
@pytest.mark.parametrize(
    ("body", "event"),
    [
        (IN_TEST, "subprocess.Popen"),
        (IN_MODULE_FIXTURE, "subprocess.Popen"),
        (IN_TEARDOWN, "subprocess.Popen"),
        (AT_IMPORT, "subprocess.Popen"),
        (IN_THREAD, "socket.bind"),
    ],
    ids=["test", "module-fixture", "teardown", "import", "thread"],
)
def test_a_listed_file_that_uses_the_system_goes_red(tmp_path, body, event):
    run = _run_listed(tmp_path, body)
    assert run.returncode != 0 and event in run.stdout, run.stdout + run.stderr
    assert "把这一行从名单里删掉" in run.stdout


@posix_only
def test_the_same_file_is_left_alone_when_it_is_not_listed(tmp_path):
    run = _run_listed(tmp_path, IN_TEST, listed=False)
    assert run.returncode == 0, run.stdout + run.stderr


def _from_file(path: str, code: str) -> str:
    """测试体：让 `code` 看起来是从仓库的 `path` 里执行的。"""
    return f"def test_a():\n    exec(compile({code!r}, {str(ROOT / path)!r}, 'exec'), {{}})\n"


#: 与 `sysmem._macos()` 同样的调用形状：读内存的那一层自己起进程
PROBE = f"exec(compile({SPAWN!r}, {str(ROOT / 'src/tavotto/engine/sysmem.py')!r}, 'exec'), {{}})\n"


@posix_only
@pytest.mark.parametrize("code", [SPAWN, PROBE], ids=["worker", "memory-probe"])
def test_what_the_render_pool_starts_is_allowed(tmp_path, code):
    run = _run_listed(tmp_path, _from_file("src/tavotto/engine/pool.py", code))
    assert run.returncode == 0, run.stdout + run.stderr


@posix_only
@pytest.mark.parametrize("code", [SPAWN, PROBE], ids=["process", "memory-probe"])
def test_the_same_from_other_product_code_goes_red(tmp_path, code):
    run = _run_listed(tmp_path, _from_file("src/tavotto/engine/saveflow.py", code))
    assert run.returncode != 0 and "src/tavotto/engine/saveflow.py" in run.stdout, run.stdout


@pytest.mark.parametrize(
    "path",
    [
        # 夹具 `bridge_session`（tests/bridge/conftest.py）起真实的本机服务
        "tests/bridge/test_bridge_per_figure_isolation.py",
        # 夹具 `real_venv`（tests/support/venvfixture.py）起进程建真的虚拟环境
        "tests/test_configured_interpreter_target.py",
    ],
)
def test_files_that_reach_the_system_through_a_fixture_stay(path):
    """#3748 的 P1：它们自己的源码里没有任何系统字眼，只看文字会放进名单。"""
    assert not SYSTEM_HINT.search((ROOT / path).read_text(encoding="utf-8"))
    assert path not in shard.load_deferred(LIST, ROOT)
