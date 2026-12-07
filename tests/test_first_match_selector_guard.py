"""看护：测试 / e2e 取元素不许用「第一个匹配」（错题本 L-078，细则 docs/rules/frontend/verification.md）。

`.first()`、`.nth(0)`、`getAllBy…()[0]`、`querySelectorAll(…)[0]` 都把「多出一个」藏起来：页面多渲染一份、
别人加了一个同 role / 同名元素，断言照样绿，或者悄悄换了主语把无关 PR 踢出合并队列。升级后同一错法
在 2026-12-02 至 12-05 又出现四次（#2469、#2521、#2581、#2411），所以改成机械拦。

做法是棘轮，不是一刀切：

* 旧债登记在 `tests/first_match_selector_baseline.json`（每个文件允许的「第一个匹配」处数）。**文件的处数
  超过登记值 = 红**；新文件登记值为 0。清掉一处就把对应数字调小（调小不强制，但别往大调）。
* 确有理由的一处（比如先断言了 `toHaveCount(1)` 再取、或明知多份而要取头一份）在同一行或上一行写
  `first-ok: <理由>` 注释，不计入。理由必须是一句话，不能留空。
* 取元素请用登记过的稳定 `data-*` 锚点；唯一的控件断言恰好一个；按名取用 `exact: true`。

只看单行写法：跨行的 `.querySelectorAll(…)\\n[0]` 与帮手函数里 `querySelector` 取首个（#2521、#2581 的
形状）这里拦不到，仍靠评审。
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / "tests" / "first_match_selector_baseline.json"

#: 一处「第一个匹配」的写法。
FIRST_MATCH = re.compile(
    r"\.first\(\)"
    r"|\.nth\(\s*0\s*\)"
    r"|\bgetAll\w+\([^)]*\)\s*\[\s*0\s*\]"
    r"|\bquerySelectorAll\([^)]*\)\s*\[\s*0\s*\]"
)
#: 豁免注释：必须带一句理由。
EXEMPT = re.compile(r"first-ok:\s*\S")


def _scanned_files() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "web/e2e", "web/src"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
        encoding="utf-8",
    ).stdout.split("\n")
    return [
        f
        for f in out
        if f
        and (
            (f.startswith("web/e2e/") and f.endswith((".ts", ".tsx")))
            or re.search(r"\.(test|spec)\.tsx?$", f)
        )
    ]


def count_first_matches(lines: list[str]) -> int:
    """一份文件里不被豁免的「第一个匹配」处数（整行注释不数）。"""
    n = 0
    for i, line in enumerate(lines):
        code = line.strip()
        if code.startswith(("//", "*", "/*")):
            continue
        if not FIRST_MATCH.search(line):
            continue
        if EXEMPT.search(line) or (i > 0 and EXEMPT.search(lines[i - 1])):
            continue
        n += 1
    return n


def _current() -> dict[str, int]:
    found: dict[str, int] = {}
    for f in _scanned_files():
        n = count_first_matches((ROOT / f).read_text(encoding="utf-8").splitlines())
        if n:
            found[f] = n
    return found


def _baseline() -> dict[str, int]:
    return json.loads(BASELINE.read_text(encoding="utf-8"))["files"]


def test_the_guard_sees_the_specs():
    files = _scanned_files()
    assert sum(f.startswith("web/e2e/") for f in files) > 100
    assert sum(f.endswith(".test.tsx") or f.endswith(".test.ts") for f in files) > 100
    assert sum(_baseline().values()) > 100  # 登记表不是空的：扫描器确实认得旧债


def test_no_new_first_match_selectors():
    base = _baseline()
    over = {f: (n, base.get(f, 0)) for f, n in _current().items() if n > base.get(f, 0)}
    assert not over, (
        "测试 / e2e 新增了「第一个匹配」的取元素写法（.first() / .nth(0) / getAll…()[0]），"
        "多出一个同类元素时断言照样绿（错题本 L-078）。改用稳定的 data-* 锚点，唯一的控件断言恰好一个；"
        "确有理由就在同一行或上一行写 `first-ok: <理由>`。超出处（文件: 现有, 登记）：\n"
        + "\n".join(f"  {f}: {n}, {b}" for f, (n, b) in sorted(over.items()))
    )


def test_baseline_has_no_dead_entries():
    cur = _current()
    dead = sorted(f for f in _baseline() if f not in cur)
    assert not dead, (
        "这些文件已经没有「第一个匹配」了，从 first_match_selector_baseline.json 删掉：\n"
        + "\n".join(dead)
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("await page.getByRole('button').first().click()", 1),
        ("await page.locator('.a').nth(0).click()", 1),
        ("const a = screen.getAllByRole('button')[0]", 1),
        ("const a = root.querySelectorAll('li')[0]", 1),
        ("await page.getByTestId('x').click()", 0),
        ("await page.locator('.a').nth(1).click()", 0),
        ("// 不要 .first()", 0),
        ("await x.first().click() // first-ok: 先断言了 toHaveCount(3)", 0),
        ("// first-ok: 同名三份，取头一份是被测语义\nawait x.first().click()", 0),
        ("await x.first().click() // first-ok:", 1),
    ],
)
def test_detector_mutation(text: str, expected: int):
    """变异反证：故意写违例，检测器要报；干净写法与带理由的豁免要放过。"""
    assert count_first_matches(text.split("\n")) == expected
