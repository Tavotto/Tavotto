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
选择器里的 CSS 括号不会漏报，字符串 / 注释里提到 `.first()` 不会误报。

第二层（错题本 M-10，2026-12 补，**只观察、不判红**，开关 `ENFORCE_HELPERS`）：看护第一层拦不到的
「帮手函数里取首个」。Codex 在看护合入后仍以「Assert singleton / uniqueness」打回 9 个 PR（#2636 #2639
#2693 #2729 #2732 #2875 #2877 #2888 #2903），形状几乎都是自写的 `const q = (sel) => host.querySelector(sel)`：

* 帮手：测试 / e2e / 测试辅助模块里自写的、内部用 `querySelector`（单数）取首个、而帮手体内没有唯一性
  证据的函数（`requireOne()` / `expectOne()`、`.length` 比较、`toHaveLength` / `toHaveCount`）；
* 局部变量：先取全集（`querySelectorAll` / `getAll…` / `.all()` / 返回全集的自写帮手），经变量或解构再取
  `[0]` / `.at(0)`，且声明到使用之间没有 `.length` / `expect(变量)` / `requireOne`。

两层的局限（词法而非 AST：pytest 任务没有 web/node_modules，TypeScript 编译器不可得）：帮手靠
`const X = (…) =>` / `function X(` 的形状找，表达式体的结尾靠分号 / 缩进换行启发式；变量按「最近的同名声明」
配对，不跟踪别名与跨文件；帮手体内只要出现 `.length` 就当有唯一性证据（可能漏报）；`find(…)` 取首个
命中、行内（不在帮手里的）`querySelector(…)!` 取首个、中文文案的 `getByRole` / `getByText` 都**不判**，
后两类只计入观察报告（测文案本身时中文文案是合理的）。
新增违规现在只输出观察报告；转阻断（`ENFORCE_HELPERS = True`）属判据变更，需维护者批准。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import warnings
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
            # 测试辅助模块（web/src/test/ 下的夹具 / 帮手等）：第一层的范围也覆盖，写法在 _HELPER_MODULE
            or (f.endswith((".ts", ".tsx")) and _HELPER_MODULE.search(f))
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


# ══════════════════════════════════════════════════════════════════════════════
# 第二层（M-10）：帮手函数 / 局部变量里的「第一个匹配」。只观察，不判红。
# ══════════════════════════════════════════════════════════════════════════════

#: 转阻断需维护者批准（判据变更）。False = 新增违规只输出观察报告，测试不失败；
#: True = 与第一层同样按文件棘轮判红。不要擅自改成 True。
ENFORCE_HELPERS = False

HELPER_BASELINE = ROOT / "tests" / "first_match_helper_baseline.json"

#: 帮手 / 局部变量里「有唯一性证据」的标识符：公共工具（web/src/test/requireOne.ts、
#: web/e2e/expectOne.ts）与计数断言。
_UNIQUE_IDS = {"requireOne", "expectOne", "queryAtMostOne", "toHaveLength", "toHaveCount"}
#: 这些标记之后换行仍属同一条表达式。
_CONT_PREV = set(".?:,([{=+-*/|&<")
_CONT_NEXT = set(".?:)]}|&+-*/")
_CJK = re.compile(r"[一-鿿]")
#: 测试辅助模块：e2e 全部，加 web/src 下名字像帮手 / 夹具的非 spec 文件（不含生产的 utils.ts）。
_HELPER_MODULE = re.compile(
    r"(?:^web/src/test/|/__tests__/|/test-utils?/)"
    r"|\.fixtures?\.tsx?$"
    r"|(?:test|spec|e2e)-?(?:helpers?|utils?|kit)\.tsx?$",
    re.IGNORECASE,
)
_Viol = tuple[str, int]  # (种类, 行号)；种类：helper / var / setfn


def _tok_is(toks: list[_Tok], k: int, text: str) -> bool:
    return 0 <= k < len(toks) and toks[k][0] == "punct" and toks[k][1] == text


def _skip_angle(toks: list[_Tok], k: int) -> int:
    """toks[k] 是 `<`：返回配平的 `>` 之后的下标（泛型参数里的 `=` 不当赋值）。"""
    d = 0
    while k < len(toks):
        if _tok_is(toks, k, "<"):
            d += 1
        elif _tok_is(toks, k, ">") and not _tok_is(toks, k - 1, "="):
            d -= 1
            if d == 0:
                return k + 1
        k += 1
    return k


def _match_brace(toks: list[_Tok], k: int) -> int:
    d = 0
    for m in range(k, len(toks)):
        if toks[m][0] == "punct":
            if toks[m][1] == "{":
                d += 1
            elif toks[m][1] == "}":
                d -= 1
                if d == 0:
                    return m
    return len(toks) - 1


def _expr_end(toks: list[_Tok], k: int) -> int:
    """从 k 起一条表达式的结束下标（不含）：深度 0 的 `;` / `,`、外层收尾括号、或下一行起了新语句。"""
    d = 0
    m = k
    while m < len(toks):
        kind, text, ln = toks[m]
        if kind == "punct":
            if text in "([{":
                d += 1
            elif text in ")]}":
                d -= 1
                if d < 0:
                    return m
            elif d == 0 and text in ";,":
                return m
        if (
            d == 0
            and m > k
            and ln > toks[m - 1][2]
            and not (toks[m - 1][0] == "punct" and toks[m - 1][1] in _CONT_PREV)
            and not (toks[m][0] == "punct" and toks[m][1] in _CONT_NEXT)
            and not (toks[m - 1][0] == "id" and toks[m - 1][1] in ("await", "typeof", "as"))
        ):
            return m
        m += 1
    return m


def _assign_eq(toks: list[_Tok], k: int) -> int:
    """从声明名之后找赋值号 `=`（跳过类型标注里的 `=>` 与括号内的内容）；找不到返回 -1。"""
    d = 0
    for m in range(k, min(len(toks), k + 120)):
        kind, text, _ = toks[m]
        if (
            kind == "id"
            and d == 0
            and text in ("const", "let", "var", "function", "import", "export")
        ):
            return -1  # 没有初始化的声明（`let host: HTMLDivElement`）：下一条语句不是它的赋值
        if kind != "punct":
            continue
        if text in "([{":
            d += 1
        elif text in ")]}":
            d -= 1
        elif text == ";" and d == 0:
            return -1
        elif text == "=" and d == 0 and not _tok_is(toks, m + 1, ">"):
            return m
    return -1


def _functions(toks: list[_Tok]) -> list[tuple[str, int, int, int]]:
    """自写的具名函数：(名字, 定义行, 体起, 体止)；体 = toks[起:止]。"""
    out: list[tuple[str, int, int, int]] = []
    for k, (kind, text, ln) in enumerate(toks):
        if kind != "id":
            continue
        if text in ("const", "let", "var") and k + 1 < len(toks) and toks[k + 1][0] == "id":
            name = toks[k + 1][1]
            eq = _assign_eq(toks, k + 2)
            if eq < 0:
                continue
            i = eq + 1
            if i < len(toks) and toks[i][1] == "async":
                i += 1
            if i < len(toks) and toks[i][1] == "function":
                i += 1
                if i < len(toks) and toks[i][0] == "id":
                    i += 1
            elif (
                i + 2 < len(toks)
                and toks[i][0] == "id"
                and _tok_is(toks, i + 1, "=")
                and _tok_is(toks, i + 2, ">")
            ):
                i += 1  # 单参数无括号：sel => …
                body = i + 2
                end = (
                    _expr_end(toks, body)
                    if not _tok_is(toks, body, "{")
                    else _match_brace(toks, body) + 1
                )
                out.append((name, ln, body, end))
                continue
            if _tok_is(toks, i, "<"):
                i = _skip_angle(toks, i)
            if not _tok_is(toks, i, "("):
                continue
            close = _match_paren(toks, i)
            if close < 0:
                continue
            j = close + 1
            lim = min(len(toks), j + 60)
            while (
                j < lim
                and not (_tok_is(toks, j, "=") and _tok_is(toks, j + 1, ">"))
                and not _tok_is(toks, j, "{")
                and not _tok_is(toks, j, ";")
            ):
                j += 1
            if _tok_is(toks, j, "=") and _tok_is(toks, j + 1, ">"):
                body = j + 2
                end = (
                    _match_brace(toks, body) + 1
                    if _tok_is(toks, body, "{")
                    else _expr_end(toks, body)
                )
                out.append((name, ln, body, end))
            elif (
                _tok_is(toks, j, "{")
                and toks[eq + 1 : eq + 3]
                and any(t[1] == "function" for t in toks[eq + 1 : eq + 3])
            ):
                out.append((name, ln, j, _match_brace(toks, j) + 1))
        elif text == "function" and k + 1 < len(toks) and toks[k + 1][0] == "id":
            name = toks[k + 1][1]
            i = k + 2
            if _tok_is(toks, i, "<"):
                i = _skip_angle(toks, i)
            if not _tok_is(toks, i, "("):
                continue
            close = _match_paren(toks, i)
            j = close + 1
            lim = min(len(toks), j + 60)
            while 0 < close and j < lim and not _tok_is(toks, j, "{") and not _tok_is(toks, j, ";"):
                j += 1
            if close > 0 and _tok_is(toks, j, "{"):
                out.append((name, ln, j, _match_brace(toks, j) + 1))
    return out


def _method_call(toks: list[_Tok], k: int, name: str) -> bool:
    """toks[k] 是 `.name(` 或 `.name<…>(`。"""
    return (
        toks[k][0] == "id"
        and toks[k][1] == name
        and _tok_is(toks, k - 1, ".")
        and (_tok_is(toks, k + 1, "(") or _tok_is(toks, k + 1, "<"))
    )


def _is_all_producer(toks: list[_Tok], k: int) -> bool:
    """toks[k] 起是一次「返回全集」的查询：querySelectorAll / getAll… / findAll… / `.all()`。"""
    if toks[k][0] != "id":
        return False
    if _ALL_QUERY.match(toks[k][1]):
        return _tok_is(toks, k + 1, "(") or _tok_is(toks, k + 1, "<")
    return (
        toks[k][1] == "all"
        and _tok_is(toks, k - 1, ".")
        and _tok_is(toks, k + 1, "(")
        and _tok_is(toks, k + 2, ")")
    )


def _has_unique_evidence(toks: list[_Tok], lo: int, hi: int) -> bool:
    for m in range(lo, hi):
        kind, text, _ = toks[m]
        if kind == "id" and text in _UNIQUE_IDS:
            return True
        if kind == "id" and text == "length" and _tok_is(toks, m - 1, "."):
            return True
    return False


def _exempt(comments: dict[int, str], *lines: int) -> bool:
    return any(EXEMPT.search(comments.get(ln, "")) for ln in lines)


def _index_zero_at(toks: list[_Tok], k: int) -> bool:
    """toks[k] 之后紧跟 `[0]` 或 `.at(0)`。"""
    if _tok_is(toks, k + 1, "[") and k + 3 < len(toks):
        return toks[k + 2][:2] == ("num", "0") and _tok_is(toks, k + 3, "]")
    return (
        k + 5 < len(toks)
        and _tok_is(toks, k + 1, ".")
        and toks[k + 2][1] == "at"
        and _tok_is(toks, k + 3, "(")
        and toks[k + 4][:2] == ("num", "0")
    )


def find_helper_violations(src: str) -> list[_Viol]:
    """帮手 / 局部变量里不被豁免的「第一个匹配」：[(种类, 行号)]。种类见 `_Viol`。"""
    toks, comments = _tokenize(src)
    out: set[_Viol] = set()

    # 1) 帮手：体内用 querySelector（单数）取首个，且没有唯一性证据
    set_helpers: set[str] = set()
    for name, dline, lo, hi in _functions(toks):
        if _has_unique_evidence(toks, lo, hi):
            continue
        qs = [m for m in range(lo, hi) if _method_call(toks, m, "querySelector")]
        if qs:
            if not _exempt(comments, dline - 1, dline, toks[qs[0]][2] - 1, toks[qs[0]][2]):
                out.add(("helper", dline))
            continue
        # 返回全集的自写帮手：调用方再取 [0] 就是第一个匹配
        has_all = any(_is_all_producer(toks, m) for m in range(lo, hi))
        if has_all and not any(
            _tok_is(toks, m, "[") and toks[m + 1][:2] == ("num", "0") for m in range(lo, hi - 1)
        ):
            set_helpers.add(name)

    # 2) 先取全集，经局部变量（或解构）再取第一个
    def produces(a: int, b: int) -> bool:
        return any(
            _is_all_producer(toks, m)
            or (toks[m][0] == "id" and toks[m][1] in set_helpers and _tok_is(toks, m + 1, "("))
            for m in range(a, b)
        )

    decls: dict[str, list[tuple[int, int]]] = {}  # 变量名 -> [(声明下标, 初始化表达式结束下标)]
    for k, (kind, text, ln) in enumerate(toks):
        if kind != "id" or text not in ("const", "let", "var"):
            continue
        eq = _assign_eq(toks, k + 1)
        if eq < 0:
            continue
        end = _expr_end(toks, eq + 1)
        if toks[k + 1][0] == "id":
            if produces(eq + 1, end):
                decls.setdefault(toks[k + 1][1], []).append((k, end))
        elif (
            _tok_is(toks, k + 1, "[")
            and k + 3 < len(toks)
            and toks[k + 2][0] == "id"
            and (_tok_is(toks, k + 3, ",") or _tok_is(toks, k + 3, "]"))
        ):
            # const [first] = <全集 / 全集变量>：解构取头一个
            rhs_name = toks[eq + 1][1] if eq + 1 < len(toks) and end == eq + 2 else None
            via_var = rhs_name in decls
            if (produces(eq + 1, end) or via_var) and not _has_unique_evidence(toks, eq + 1, end):
                if not _exempt(comments, ln - 1, ln) and not (
                    via_var and _has_unique_evidence(toks, decls[rhs_name][-1][1], k)
                ):
                    out.add(("var", ln))
    for k, (kind, text, ln) in enumerate(toks):
        if (
            kind != "id"
            or text not in decls
            or _tok_is(toks, k - 1, ".")
            or not _index_zero_at(toks, k)
        ):
            continue
        prior = [d for d in decls[text] if d[1] <= k]
        if not prior:
            continue
        end = max(prior)[1]
        guarded = _has_unique_evidence(toks, end, k) or any(
            toks[m][1] == text and toks[m - 1][1] == "(" and toks[m - 2][1] == "expect"
            for m in range(end + 2, k)
        )
        if not guarded and not _exempt(comments, ln - 1, ln):
            out.add(("var", ln))

    # 3) 自写全集帮手的调用结果直接取第一个：NAME(…)[0]
    for k, (kind, text, ln) in enumerate(toks):
        if (
            kind == "id"
            and text in set_helpers
            and _tok_is(toks, k + 1, "(")
            and not _tok_is(toks, k - 1, ".")
        ):
            close = _match_paren(toks, k + 1)
            if close > 0 and _index_zero_at(toks, close) and not _exempt(comments, ln - 1, ln):
                out.add(("setfn", ln))
    return sorted(out, key=lambda v: (v[1], v[0]))


def cjk_text_queries(src: str) -> int:
    """观察用：按中文文案取元素的 getBy/findBy/queryBy（Role/Text/Label/…）处数。不判红——测文案本身时合理。"""
    toks, _ = _tokenize(src)
    n = 0
    for k, (kind, text, _) in enumerate(toks):
        if kind == "id" and re.match(
            r"^(?:get|find|query)(?:All)?By(?:Role|Text|LabelText|PlaceholderText|Title|AltText)$",
            text,
        ):
            if _tok_is(toks, k + 1, "("):
                close = _match_paren(toks, k + 1)
                if close > 0 and any(
                    _CJK.search(t[1]) for t in toks[k + 2 : close] if t[0] in ("str", "regex")
                ):
                    n += 1
    return n


def _helper_violations_by_file() -> dict[str, list[_Viol]]:
    found: dict[str, list[_Viol]] = {}
    for f in _scanned_files():
        v = find_helper_violations((ROOT / f).read_text(encoding="utf-8"))
        if v:
            found[f] = v
    return found


def _helper_baseline() -> dict[str, int]:
    return json.loads(HELPER_BASELINE.read_text(encoding="utf-8"))["files"]


def _write_helper_baseline() -> (
    None
):  # pragma: no cover - 手动工具：`python tests/test_first_match_selector_guard.py`
    files = {f: len(v) for f, v in sorted(_helper_violations_by_file().items())}
    doc = {
        "_comment": [
            "tests/test_first_match_selector_guard.py 第二层（错题本 M-10）读它：每个测试 / e2e / 测试辅助模块文件里，"
            "「帮手函数或局部变量里取第一个匹配」的现存处数（种类：helper / var / setfn，见该测试文件头）。",
            "观察档（ENFORCE_HELPERS = False）：超出这里只输出观察报告，不判红；转阻断需维护者批准。是旧债，不是许可：新代码用 requireOne() / expectOne()（web/src/test/requireOne.ts、web/e2e/expectOne.ts）。",
            "重新生成：.venv/bin/python tests/test_first_match_selector_guard.py",
        ],
        "files": files,
    }
    HELPER_BASELINE.write_text(
        json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )


def helper_observation_report() -> tuple[dict[str, tuple[int, int]], str]:
    """(超出登记的文件 -> (现有, 登记), 观察报告文本)。"""
    base = _helper_baseline()
    cur = _helper_violations_by_file()
    over = {f: (len(v), base.get(f, 0)) for f, v in cur.items() if len(v) > base.get(f, 0)}
    kinds: dict[str, int] = {}
    for v in cur.values():
        for kind, _ in v:
            kinds[kind] = kinds.get(kind, 0) + 1
    cjk = sum(cjk_text_queries((ROOT / f).read_text(encoding="utf-8")) for f in _scanned_files())
    lines = [
        f"第二层（M-10，观察档）：全树 {sum(len(v) for v in cur.values())} 处 / {len(cur)} 个文件"
        f"（{', '.join(f'{k} {n}' for k, n in sorted(kinds.items()))}）；超出登记的文件 {len(over)} 个。",
        f"另：按中文文案取元素 {cjk} 处（只计数，不判）。",
    ]
    lines += [f"  {f}: 现有 {n}，登记 {b}" for f, (n, b) in sorted(over.items())]
    return over, "\n".join(lines)


def test_helper_layer_sees_the_debt():
    """扫描器真能认出旧债：登记表不是空的，全树至少有几百处（避免规则空转）。"""
    base = _helper_baseline()
    assert sum(base.values()) > 300
    assert any(f.startswith("web/e2e/") or f.endswith(".test.tsx") for f in base)


def test_helper_first_match_observation():
    """新增「帮手 / 变量里取第一个」：观察档只输出报告；ENFORCE_HELPERS = True 才判红（需维护者批准）。"""
    over, report = helper_observation_report()
    # 观察报告进 CI 汇总页（维护者 2026-12-17）：每个 PR 都能看到新增几处，不必翻 pytest 输出
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write("\n### M-10 取第一个匹配（观察档）\n\n```text\n" + report + "\n```\n")
    if over:
        msg = (
            "测试 / e2e 新增了自写帮手或局部变量里「取第一个匹配」的写法（M-10：多渲染一份时断言照样绿）。"
            "改用 requireOne() / queryAtMostOne()（web/src/test/requireOne.ts）或 expectOne()（web/e2e/expectOne.ts），"
            "确有理由写 `first-ok: <理由>`。\n" + report
        )
        if ENFORCE_HELPERS:
            pytest.fail(msg)
        warnings.warn(msg, stacklevel=1)
        print(msg)


def test_helper_layer_is_observe_only_until_approved():
    """开关常量的状态本身是一条约定：转阻断是判据变更，要维护者批准后在专门的 PR 里改。"""
    assert ENFORCE_HELPERS is False


# ── 变异反证：每个合成样例都要被认出；合规写法要放过 ─────────────────────────────

#: 9 个漏网 PR 的问题形状（取自 Codex 点名的真实帮手，缩到最小）。(id, 源码, 期望处数)
_PR_SHAPES = [
    (
        "#2636 q = host.querySelector",
        "const q = (sel: string) => host.querySelector<HTMLElement>(sel)\n"
        "it('x', () => { expect(q('[data-story-route]')!.dataset.capsule).toBe('1') })",
        1,
    ),
    (
        "#2639 修复前 q = document.querySelector",
        "const q = (sel: string): HTMLElement | null => document.querySelector<HTMLElement>(sel)",
        1,
    ),
    (
        "#2693 q + qa（只 q 取首个）",
        "const q = (sel: string) => host.querySelector<HTMLElement>(sel)\n"
        "const qa = (sel: string) => Array.from(host.querySelectorAll<HTMLElement>(sel))\n"
        "it('x', () => { expect(q('[data-ai-user]')!.textContent).toBe('a'); expect(qa('li')).toHaveLength(2) })",
        1,
    ),
    (
        "#2729 confirm() / input() 带 !",
        "const confirm = () => document.querySelector<HTMLButtonElement>('[data-dir-browser-confirm]')!\n"
        "const input = () => document.querySelector<HTMLInputElement>('[data-dir-browser-path]')!",
        2,
    ),
    (
        "#2732 openCredits 帮手里点第一个",
        "const openCredits = async () => {\n"
        "  const btn = host.querySelector<HTMLButtonElement>('[data-about-credits] button')!\n"
        "  await act(async () => btn.click())\n"
        "}",
        1,
    ),
    (
        "#2875 bar() 取首个",
        "const bar = () => document.querySelector<HTMLElement>('[data-context-bar]')",
        1,
    ),
    (
        "#2875 变体：帮手先取全集再返回第 0 个（局部变量）",
        "const bar = () => {\n  const all = document.querySelectorAll<HTMLElement>('[data-context-bar]')\n  return all[0] ?? null\n}",
        1,
    ),
    (
        "#2877 q 带 ?? 回退",
        "const q = <T extends Element = HTMLElement>(sel: string) =>\n"
        "  container.querySelector<T>(sel) ?? document.body.querySelector<T>(sel)",
        1,
    ),
    (
        "#2903 q / menu / pick",
        "const q = <T extends Element = HTMLElement>(sel: string) => host.querySelector<T>(sel)\n"
        "const menu = () => document.body.querySelector<HTMLElement>('[data-popover]')\n"
        "const pick = async (model: string) => {\n"
        '  const item = document.body.querySelector<HTMLElement>(`[data-ai-model-item="${model}"]`)!\n'
        "  await act(async () => item.click())\n"
        "}",
        3,
    ),
    (
        "(b) 帮手返回全集，调用方取 [0]",
        "const qa = (sel: string) => Array.from(host.querySelectorAll<HTMLElement>(sel))\n"
        "it('x', () => { qa('[data-a]')[0].click() })",
        1,
    ),
    (
        "(b) 全集经局部变量再 [0]",
        "it('x', () => {\n  const rows = host.querySelectorAll('[data-row]')\n  rows[0].click()\n})",
        1,
    ),
    (
        "(b) 全集经解构取头一个",
        "it('x', () => {\n  const rows = [...host.querySelectorAll('[data-row]')]\n  const [first] = rows\n})",
        1,
    ),
    (
        "(b) Playwright .all() 之后 [0]",
        "const items = await page.locator('[data-row]').all()\nawait items[0].click()",
        1,
    ),
]

#: 合规写法：必须放过（不许误报）。
_COMPLIANT = [
    (
        "#2639 修复后：先断言最多一个",
        "const q = (sel: string): HTMLElement | null => {\n"
        "  const all = document.querySelectorAll<HTMLElement>(sel)\n"
        "  if (all.length > 1) throw new Error('x')\n  return all[0] ?? null\n}",
    ),
    ("用公共 requireOne", "const q = (sel: string) => requireOne<HTMLElement>(host, sel)"),
    ("用公共 queryAtMostOne", "const menu = () => queryAtMostOne(document.body, '[data-popover]')"),
    (
        "Playwright expectOne 帮手",
        "const bar = async (page: Page) => (await expectOne(page.locator('[data-bar]'))).click()",
    ),
    (
        "帮手体内 toHaveLength(1)",
        "const q = (sel: string) => {\n  const all = host.querySelectorAll(sel)\n  expect(all).toHaveLength(1)\n  return all[0]\n}",
    ),
    (
        "先断言个数再 [0]",
        "const rows = host.querySelectorAll('[data-row]')\nexpect(rows.length).toBe(1)\nrows[0].click()",
    ),
    (
        "expect(变量) 之后 [0]",
        "const rows = [...host.querySelectorAll('[data-row]')]\nexpect(rows).toHaveLength(3)\nexpect(rows[0].textContent).toBe('a')",
    ),
    (
        "带理由的豁免（帮手）",
        "// first-ok: 页面里确有两份，取头一份是被测语义\nconst q = (s: string) => host.querySelector(s)",
    ),
    (
        "带理由的豁免（变量）",
        "const rows = host.querySelectorAll('li')\nrows[0].click() // first-ok: 同名三份，取头一份",
    ),
    (
        "注释 / 字符串里提到 querySelector",
        "// const q = (s) => host.querySelector(s)\nconst msg = 'const q = () => document.querySelector(x)'",
    ),
    (
        "没有取首个：只取全集再逐个断言",
        "const qa = (sel: string) => Array.from(host.querySelectorAll(sel))\nqa('li').forEach((e) => e.click())",
    ),
    (
        "getBy 系取元素（多于一个会自己抛）",
        "const btn = () => screen.getByRole('button', { name: '保存' })",
    ),
    (
        "普通数组 [0]（不是 DOM 全集）",
        "const calls = fetchMock.mock.calls\nexpect(calls[0][0]).toBe('/a')",
    ),
]

#: 已知漏网：形状在 9 个 PR 里出现过，词法层认不出（见检测矩阵）。登记在此，使将来补强时这里会提醒更新矩阵。
_KNOWN_GAPS = [
    (
        "#2888 / #2732 行内：测试体里直接 querySelector(…)! 再点",
        "it('x', async () => {\n  const link = document.querySelector<HTMLButtonElement>('[data-color-palette-link]')\n"
        "  expect(link).not.toBeNull()\n  await act(async () => link!.click())\n})",
    ),
]


@pytest.mark.parametrize(("label", "text", "expected"), _PR_SHAPES, ids=[c[0] for c in _PR_SHAPES])
def test_helper_detector_flags_the_nine_pr_shapes(label: str, text: str, expected: int):
    assert len(find_helper_violations(text)) == expected, label


@pytest.mark.parametrize(("label", "text"), _COMPLIANT, ids=[c[0] for c in _COMPLIANT])
def test_helper_detector_lets_compliant_code_pass(label: str, text: str):
    assert find_helper_violations(text) == [], label


@pytest.mark.parametrize(("label", "text"), _KNOWN_GAPS, ids=[c[0] for c in _KNOWN_GAPS])
def test_helper_detector_known_gaps_are_recorded(label: str, text: str):
    """词法层认不出的写法：改了检测器让它认得了，就同步矩阵与这一条（把期望改成 1）。"""
    assert find_helper_violations(text) == [], label


def test_cjk_text_queries_are_counted_not_flagged():
    src = "screen.getByRole('button', { name: '保存' }); screen.getByText(/导出/); screen.getByTestId('x')"
    assert cjk_text_queries(src) == 2
    assert find_helper_violations(src) == []


def test_requireone_helpers_exist_and_are_recognised():
    """公共工具在位，且看护认得它们的名字（改名要同步 _UNIQUE_IDS）。"""
    one = (ROOT / "web/src/test/requireOne.ts").read_text(encoding="utf-8")
    e2e = (ROOT / "web/e2e/expectOne.ts").read_text(encoding="utf-8")
    assert "export function requireOne" in one and "export function queryAtMostOne" in one
    assert "export async function expectOne" in e2e
    # 工具自己不被看护点名
    assert find_helper_violations(one) == []
    assert find_helper_violations(e2e) == []
    assert {"requireOne", "queryAtMostOne", "expectOne"} <= _UNIQUE_IDS


if __name__ == "__main__":  # pragma: no cover
    _write_helper_baseline()
