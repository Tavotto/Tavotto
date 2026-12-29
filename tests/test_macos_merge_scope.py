"""合并组的 macOS 后端减量（`tests/support/macos_post_merge_only.txt`）的看护。

名单里的文件在合并组里不上 macOS，只由合入后全套检查在 macOS 上跑。坏掉的几个方向都不会有用例红，
所以逐条钉：名单混进与系统有关的文件、合入后那套也跟着减、Windows 被一起减、减量悄悄变成漏片。
"""

from __future__ import annotations

import json
import os
import re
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


def test_no_listed_file_touches_the_platform():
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
