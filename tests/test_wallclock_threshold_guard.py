"""看护：墙钟阈值断言要带实测数字（错题本 L-090，细则 docs/rules/frontend/verification.md「定时阈值」）。

`assert time.monotonic() - t0 < 5`、`expect(Date.now() - t0).toBeLessThan(2000)` 这类「耗时小于某个常数」的
断言量的是 runner 的抖动，不是代码：合并组一次调度停顿就把无关 PR 踢出队列（升级后 11-06 至 12-02 又出现
八次）。能不用墙钟就不用（数工作量、拨假时钟、按 CPU 时间计）；确实要用，上限旁边必须有一句
`wallclock-ok: 实测 … ；上限 = … ；反证 …`，写明实测数字（带数字才算）和放宽依据。

做法是棘轮：现存的断言在 `tests/wallclock_threshold_baseline.json` 按「文件 + 行文本」登记（行号变了不影响，
**改动那一行的文本 = 新违例**，要加标注——放宽阈值本来就该附证据）；新增的没标注就红。登记表里已不存在的条目
也红，删掉它。

识别范围（只看「耗时」变量或 `monotonic()/perf_counter()/time.time() - x` 与数字常量的上界比较）：
`tests/**/*.py` 的 `assert`，以及 vitest / e2e 里 `expect(Date.now() - t0 / elapsed / duration / took).toBeLessThan…`。
`monotonic() < deadline` 这类轮询截止线不是阈值断言，不拦。
"""

from __future__ import annotations

import json
import re
import subprocess
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / "tests" / "wallclock_threshold_baseline.json"

_PY_NAMES = r"(?:elapsed|took|duration|wall|latency|dt|[a-z_]*_s|[a-z_]*_ms|[a-z_]*_sec)"
PY_ASSERT = re.compile(
    rf"^\s*assert\b.*\b{_PY_NAMES}\b[^<>=]*<=?\s*[\d.]+"
    r"|^\s*assert\b.*(?:monotonic|perf_counter|time\.time)\(\)\s*-\s*\w+\s*<=?\s*[\d.]+"
)
TS_EXPECT = re.compile(
    r"expect\(([^;]*?(?:Date\.now\(\)|performance\.now\(\)|elapsed|duration|took)[^;]*?)\)"
    r".*?\.toBeLessThan(?:OrEqual)?\("
)
#: 标注必须带数字：写明实测值，而不是「够宽了」。
EXEMPT = re.compile(r"wallclock-ok:.*\d")


def _tracked() -> list[str]:
    return subprocess.run(
        ["git", "ls-files", "tests", "web"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
        encoding="utf-8",
    ).stdout.split()


def violations_in(rel: str, lines: list[str]) -> list[str]:
    """一份文件里没有标注的墙钟阈值断言（返回去掉首尾空白的行文本）。"""
    if rel.endswith(".py") and rel.startswith("tests/"):
        rx = PY_ASSERT
    elif re.search(r"\.(test|spec)\.tsx?$", rel) or rel.startswith("web/e2e/"):
        rx = TS_EXPECT
    else:
        return []
    out: list[str] = []
    for i, line in enumerate(lines):
        if not rx.search(line):
            continue
        if EXEMPT.search(line) or (i > 0 and EXEMPT.search(lines[i - 1])):
            continue
        out.append(line.strip())
    return out


def _current() -> Counter[tuple[str, str]]:
    found: Counter[tuple[str, str]] = Counter()
    for rel in _tracked():
        if rel == "tests/test_wallclock_threshold_guard.py":
            continue
        if not (rel.endswith((".py", ".ts", ".tsx"))):
            continue
        text = (ROOT / rel).read_text(encoding="utf-8", errors="ignore").splitlines()
        for v in violations_in(rel, text):
            found[(rel, v)] += 1
    return found


def _baseline() -> Counter[tuple[str, str]]:
    data = json.loads(BASELINE.read_text(encoding="utf-8"))["entries"]
    return Counter({(e["file"], e["line"]): e.get("count", 1) for e in data})


def test_the_guard_sees_the_known_debt():
    assert sum(_baseline().values()) > 80
    assert sum(_current().values()) > 80


def test_no_new_unannotated_wallclock_threshold():
    new = _current() - _baseline()
    assert not new, (
        "新增了没有标注的墙钟阈值断言（耗时 < 常数）：合并组一次调度停顿就会把无关 PR 踢出队列（错题本 L-090）。"
        "优先改成数工作量 / 拨假时钟 / 按 CPU 时间；确实要用墙钟，在同一行或上一行写 "
        "`wallclock-ok: 实测 … ；上限 = … ；反证 …`（要带实测数字）。\n"
        + "\n".join(f"  {f}: {line}" for (f, line), _ in sorted(new.items()))
    )


def test_baseline_has_no_stale_entries():
    stale = _baseline() - _current()
    assert not stale, (
        "登记表里这些断言已不存在（改了、标注了或删了），从 wallclock_threshold_baseline.json 删掉：\n"
        + "\n".join(f"  {f}: {line}" for (f, line), _ in sorted(stale.items()))
    )


@pytest.mark.parametrize(
    ("rel", "text", "expected"),
    [
        ("tests/test_x.py", "    assert time.monotonic() - t0 < 5", 1),
        ("tests/test_x.py", "    assert elapsed < 0.5, elapsed", 1),
        ("tests/test_x.py", "    assert res.ok and time.perf_counter() - started <= 1.0", 1),
        ("tests/test_x.py", "    assert time.monotonic() < deadline", 0),
        ("tests/test_x.py", "    assert width < 200", 0),
        (
            "tests/test_x.py",
            "    assert time.monotonic() - t0 < 5  # wallclock-ok: 实测 0.31 s，上限 16 倍",
            0,
        ),
        ("tests/test_x.py", "    # wallclock-ok: 实测 0.31 s\n    assert elapsed < 5", 0),
        ("tests/test_x.py", "    assert elapsed < 5  # wallclock-ok: 够宽了", 1),
        ("web/src/a.test.ts", "expect(Date.now() - t0).toBeLessThan(2000)", 1),
        ("web/src/a.test.ts", "expect(elapsed).toBeLessThanOrEqual(100)", 1),
        ("web/src/a.test.ts", "expect(rows.length).toBeLessThan(10)", 0),
        ("web/e2e/a.spec.ts", "expect(Date.now() - t0, 'msg').toBeLessThan(150_000)", 1),
        ("docs/x.md", "assert elapsed < 5", 0),
    ],
)
def test_detector_mutation(rel: str, text: str, expected: int):
    """变异反证：故意写违例，检测器要报；干净写法与带实测数字的标注要放过。"""
    assert len(violations_in(rel, text.split("\n"))) == expected
