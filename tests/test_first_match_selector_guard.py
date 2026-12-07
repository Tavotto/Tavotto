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

检测按 TS / JS 词法扫描（跳过注释、字符串、模板、正则字面量，括号配平，调用可跨多行），不逐行正则：
选择器里的 CSS 括号不会漏报，字符串 / 注释里提到 `.first()` 不会误报。帮手函数里 `querySelector` 取首个
（#2521、#2581 的形状）这里拦不到，仍靠评审。
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / "tests" / "first_match_selector_baseline.json"

#: 豁免注释：必须带一句理由。
EXEMPT = re.compile(r"first-ok:\s*\S")

#: 这些关键字后面出现的 `/` 是正则字面量的开头，不是除号。
_REGEX_AFTER_KEYWORDS = {
    "return",
    "typeof",
    "case",
    "in",
    "of",
    "delete",
    "void",
    "throw",
    "new",
    "else",
}
#: 返回「全部匹配」的查询函数名（其后紧跟 [0] / .at(0) 就是第一个匹配）。
_ALL_QUERY = re.compile(r"^(?:getAll\w*|findAll\w*|querySelectorAll)$")

_Tok = tuple[str, str, int]  # (类型, 文本, 行号)；类型：id / num / punct / str / regex


def _tokenize(src: str) -> tuple[list[_Tok], dict[int, str]]:
    """轻量 TS / JS 词法扫描：返回代码 token 与「行号 → 注释文本」。

    注释与字符串 / 模板 / 正则字面量各自吞成一个整体（字符串里的括号、`.first()` 都不会被当成代码），
    模板字符串里的 `${…}` 递归按代码处理。不求完整解析，只求「代码」与「文字」分得开。
    """
    toks: list[_Tok] = []
    comments: dict[int, str] = {}
    n = len(src)
    i = 0
    line = 1
    depth = 0  # 代码里 { } 的嵌套深度
    tmpl: list[int] = []  # 每个进行中的 `${` 对应的外层深度

    def scan_template(j: int, ln: int) -> tuple[int, int]:
        """从模板字符串内容起点 j 扫到收尾反引号或 `${`；返回 (新位置, 新行号)。"""
        while j < n:
            c = src[j]
            if c == "\\":
                if j + 1 < n and src[j + 1] == "\n":
                    ln += 1
                j += 2
                continue
            if c == "\n":
                ln += 1
            if c == "`":
                return j + 1, ln
            if c == "$" and src.startswith("${", j):
                tmpl.append(depth)
                return j + 2, ln
            j += 1
        return j, ln

    def regex_allowed() -> bool:
        if not toks:
            return True
        kind, text, _ = toks[-1]
        if kind in ("num", "str", "regex"):
            return False
        if kind == "id":
            return text in _REGEX_AFTER_KEYWORDS
        return text not in (")", "]", "}", "<")  # `<` 后的 `/` 是 JSX 闭合标签

    while i < n:
        c = src[i]
        if c == "\n":
            line += 1
            i += 1
        elif c in " \t\r":
            i += 1
        elif src.startswith("//", i):
            j = src.find("\n", i)
            j = n if j < 0 else j
            comments[line] = comments.get(line, "") + src[i:j]
            i = j
        elif src.startswith("/*", i):
            j = src.find("*/", i + 2)
            j = n if j < 0 else j + 2
            text = src[i:j]
            for k, part in enumerate(text.split("\n")):
                comments[line + k] = comments.get(line + k, "") + part
            line += text.count("\n")
            i = j
        elif c in "'\"":
            j = i + 1
            while j < n and src[j] != c and src[j] != "\n":
                j += 2 if src[j] == "\\" else 1
            toks.append(("str", src[i : j + 1], line))
            i = j + 1
        elif c == "`":
            i, line = scan_template(i + 1, line)
            toks.append(("str", "`", line))
        elif c == "/" and regex_allowed():
            j = i + 1
            in_class = False
            while j < n and src[j] != "\n":
                if src[j] == "\\":
                    j += 2
                    continue
                if src[j] == "[":
                    in_class = True
                elif src[j] == "]":
                    in_class = False
                elif src[j] == "/" and not in_class:
                    break
                j += 1
            if (
                j < n and src[j] == "/"
            ):  # 同一行里收不了尾就不是正则（如 JSX 的 `</Tag>`），按符号走
                toks.append(("regex", src[i : j + 1], line))
                i = j + 1
            else:
                toks.append(("punct", c, line))
                i += 1
        elif c.isalpha() or c in "_$":
            j = i + 1
            while j < n and (src[j].isalnum() or src[j] in "_$"):
                j += 1
            toks.append(("id", src[i:j], line))
            i = j
        elif c.isdigit():
            j = i + 1
            while j < n and (src[j].isalnum() or src[j] in "._"):
                j += 1
            toks.append(("num", src[i:j], line))
            i = j
        else:
            if c == "{":
                depth += 1
            elif c == "}":
                if tmpl and depth == tmpl[-1]:
                    tmpl.pop()
                    i, line = scan_template(i + 1, line)
                    continue
                depth -= 1
            toks.append(("punct", c, line))
            i += 1
    return toks, comments


def _is(toks: list[_Tok], k: int, text: str) -> bool:
    return 0 <= k < len(toks) and toks[k][0] != "str" and toks[k][1] == text


def _match_paren(toks: list[_Tok], k: int) -> int:
    """toks[k] 是 `(`，返回配平的 `)` 的下标；配不上返回 -1。字符串内的括号已是整体，不计。"""
    d = 0
    for m in range(k, len(toks)):
        if toks[m][0] == "punct":
            if toks[m][1] == "(":
                d += 1
            elif toks[m][1] == ")":
                d -= 1
                if d == 0:
                    return m
    return -1


def _first_match_lines(toks: list[_Tok]) -> list[tuple[int, int]]:
    """每处「第一个匹配」的 (起始行, 结束行)，只在代码 token 上找。"""
    hits: list[tuple[int, int]] = []
    for k, (kind, text, ln) in enumerate(toks):
        if kind != "id":
            continue
        # .first()  /  .nth(0)
        if k > 0 and _is(toks, k - 1, ".") and _is(toks, k + 1, "("):
            if text == "first" and _is(toks, k + 2, ")"):
                hits.append((ln, toks[k + 2][2]))
                continue
            if (
                text == "nth"
                and k + 3 < len(toks)
                and toks[k + 2][:2] == ("num", "0")
                and _is(toks, k + 3, ")")
            ):
                hits.append((ln, toks[k + 3][2]))
                continue
        # getAll…(…)[0] / findAll…(…)[0] / querySelectorAll(…)[0]，及 .at(0)；泛型 getAll<Xxx>( 也算
        if _ALL_QUERY.match(text):
            p = k + 1
            if _is(toks, p, "<"):
                d = 0
                while p < len(toks):
                    if toks[p][0] == "punct" and toks[p][1] == "<":
                        d += 1
                    elif toks[p][0] == "punct" and toks[p][1] == ">":
                        d -= 1
                        if d == 0:
                            break
                    p += 1
                p += 1
            if not _is(toks, p, "("):
                continue
            close = _match_paren(toks, p)
            if close < 0:
                continue
            q = close + 1
            if (
                _is(toks, q, "[")
                and q + 2 < len(toks)
                and toks[q + 1][:2] == ("num", "0")
                and _is(toks, q + 2, "]")
            ):
                hits.append((ln, toks[q + 2][2]))
            elif (
                _is(toks, q, ".")
                and _is(toks, q + 1, "at")
                and _is(toks, q + 2, "(")
                and q + 4 < len(toks)
                and toks[q + 3][:2] == ("num", "0")
                and _is(toks, q + 4, ")")
            ):
                hits.append((ln, toks[q + 4][2]))
    return hits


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


def count_first_matches(src: str) -> int:
    """一份源码里不被豁免的「第一个匹配」处数（注释与字符串里的不数；调用可跨多行）。"""
    toks, comments = _tokenize(src)
    n = 0
    for start, end in _first_match_lines(toks):
        if any(EXEMPT.search(comments.get(ln, "")) for ln in (start - 1, start, end)):
            continue
        n += 1
    return n


def _current() -> dict[str, int]:
    found: dict[str, int] = {}
    for f in _scanned_files():
        n = count_first_matches((ROOT / f).read_text(encoding="utf-8"))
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
        ("const a = root.querySelectorAll('button:not([disabled])')[0]", 1),
        ("const a = screen.getAllByRole('button', { name: /a)/ })[0]", 1),
        ("const a = screen.getAllByRole(\n  'button'\n)[0]", 1),
        ("const a = screen.getAllByRole('button').at(0)", 1),
        ("const a = await screen.findAllByText<HTMLElement>('x')[0]", 1),
        ("await x\n  .first(\n  )\n  .click()", 1),
        ("const a = screen.getAllByText(String(n))[0]", 1),
        ("const a = screen.getAllByRole('button', { name: re(x) })[0]", 1),
        ("const a = screen.getAllByText(f(x)).length > 0 ? 1 : x[0]", 0),
        ("await expect(p).toHaveText('.first()')", 0),
        ('await expect(p).toHaveText("x.nth(0)")', 0),
        ("const a = 'getAllByRole(x)[0]'", 0),
        ("await x.click() /* .first() */", 0),
        ("await x.click() // 之前用 .first() 取", 0),
        ("const m = `a ${'.first()'} .first() b`", 0),
        ("const m = `${x.first()}`", 1),
        ("const m = `a ${`b ${y}`} c`; await z.first().click()", 1),
        ("const a = screen.getAllByRole('button')[1]", 0),
        ("const a = screen.getAllByRole('button')[0].x", 1),
    ],
)
def test_detector_mutation(text: str, expected: int):
    """变异反证：故意写违例，检测器要报；干净写法与带理由的豁免要放过。"""
    assert count_first_matches(text) == expected
