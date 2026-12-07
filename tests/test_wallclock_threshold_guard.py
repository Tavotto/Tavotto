"""看护：墙钟阈值断言要带实测数字（错题本 L-090，细则 docs/rules/frontend/verification.md「定时阈值」）。

`assert time.monotonic() - t0 < 5`、`expect(Date.now() - t0).toBeLessThan(2000)` 这类「耗时小于某个常数」的
断言量的是 runner 的抖动，不是代码：合并组一次调度停顿就把无关 PR 踢出队列（升级后 11-06 至 12-02 又出现
八次）。能不用墙钟就不用（数工作量、拨假时钟、按 CPU 时间计）；确实要用，上限旁边必须有一句
`wallclock-ok: 实测 … ；上限 = … ；反证 …`，写明实测数字（带数字才算）和放宽依据。

做法是棘轮：现存的断言在 `tests/wallclock_threshold_baseline.json` 按「文件 + 规范化断言文本」登记（行号变了不影响，
**改动断言的文本 = 新违例**，要加标注——放宽阈值本来就该附证据）；新增的没标注就红。登记表里已不存在的条目
也红，删掉它。

识别按语法解析：Python 用 `ast` 看 `assert` 里的比较（多行写法也认），标注按 tokenize 取到的注释、落在断言起止行
（含上一行）内判；TS/JS 先剥掉注释和字符串再配对括号找 `expect(…).toBeLessThan(`（多行链式也认，注释里的不算）。

识别范围（只看「耗时」变量或 `monotonic()/perf_counter()/time.time() - x` 与数字常量的上界比较）：
`tests/**/*.py` 的 `assert`，以及 vitest / e2e 里 `expect(Date.now() - t0 / elapsed / duration / took).toBeLessThan…`。
`monotonic() < deadline` 这类轮询截止线不是阈值断言，不拦。
"""

from __future__ import annotations

import ast
import bisect
import io
import json
import re
import subprocess
import tokenize
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BASELINE = ROOT / "tests" / "wallclock_threshold_baseline.json"

_PY_NAME = re.compile(r"(?:elapsed|took|duration|wall|latency|dt|[a-z_]*_s|[a-z_]*_ms|[a-z_]*_sec)")
_PY_CLOCKS = {"monotonic", "perf_counter", "time", "monotonic_ns", "perf_counter_ns"}
#: 标注必须带数字：写明实测值，而不是「够宽了」。
EXEMPT = re.compile(r"wallclock-ok:.*\d")
_TS_TIME = re.compile(r"Date\.now\(\)|performance\.now\(\)|elapsed|duration|took")
# `.resolves` / `.rejects` 修饰链也认（`await expect(p).resolves.toBeLessThan(100)`）；`.not` 是下限，不算。
_TS_LESS = re.compile(r"(?:\s*\.\s*(?:resolves|rejects))?\s*\.\s*toBeLessThan(?:OrEqual)?\s*\(")
_TS_REGEX_PREV = set("(,=:[!&|?{};+-*%<>~^")


def _tracked() -> list[str]:
    return subprocess.run(
        ["git", "ls-files", "tests", "web"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
        encoding="utf-8",
    ).stdout.split()


def _norm(text: str) -> str:
    """规范化断言文本：折叠空白、括号内侧不留空格，多行与单行写法同一个键。"""
    text = " ".join(text.split())
    return re.sub(r"\s+\)", ")", re.sub(r"\(\s+", "(", text))


def _is_clock_call(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    f = node.func
    return (isinstance(f, ast.Name) and f.id in _PY_CLOCKS) or (
        isinstance(f, ast.Attribute) and f.attr in _PY_CLOCKS
    )


def _walk_skip_abs(node: ast.AST):
    """ast.walk，但不进 `abs(…)`：`abs(a_ms - b_ms) <= 0.01` 是账目对平的容差，不是墙钟上限。"""
    todo = [node]
    while todo:
        n = todo.pop()
        yield n
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "abs":
            continue
        todo.extend(ast.iter_child_nodes(n))


def _py_is_elapsed(expr: ast.AST) -> bool:
    """表达式里有「耗时变量」或「时钟调用 - x」。"""
    for n in _walk_skip_abs(expr):
        if isinstance(n, ast.Name) and _PY_NAME.fullmatch(n.id):
            return True
        if isinstance(n, ast.Attribute) and _PY_NAME.fullmatch(n.attr):
            return True
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and _PY_NAME.fullmatch(n.value):
            return True  # rec["duration_s"] 这类按键取耗时
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Sub) and _is_clock_call(n.left):
            return True
    return False


def _is_number(node: ast.AST) -> bool:
    """数字常量，或全由数字常量组成的算式（`6.0 + 1.5`）。"""
    if isinstance(node, ast.BinOp):
        return _is_number(node.left) and _is_number(node.right)
    if isinstance(node, ast.UnaryOp):
        return _is_number(node.operand)
    return (
        isinstance(node, ast.Constant)
        and isinstance(node.value, (int, float))
        and not isinstance(node.value, bool)
    )


def _py_has_threshold(test: ast.AST) -> bool:
    for cmp_ in ast.walk(test):
        if not isinstance(cmp_, ast.Compare):
            continue
        operands = [cmp_.left, *cmp_.comparators]
        for op, lhs, rhs in zip(cmp_.ops, operands, operands[1:], strict=False):
            if isinstance(op, (ast.Lt, ast.LtE)) and _py_is_elapsed(lhs) and _is_number(rhs):
                return True
            if isinstance(op, (ast.Gt, ast.GtE)) and _is_number(lhs) and _py_is_elapsed(rhs):
                return True
    return False


def _py_violations(source: str) -> list[str]:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    comments: list[tuple[int, str]] = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(source).readline):
            if tok.type == tokenize.COMMENT:
                comments.append((tok.start[0], tok.string))
    except (tokenize.TokenError, IndentationError):
        pass
    out: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assert) or not _py_has_threshold(node.test):
            continue
        lo, hi = node.lineno - 1, node.end_lineno or node.lineno
        if any(lo <= ln <= hi and EXEMPT.search(c) for ln, c in comments):
            continue
        out.append(_norm(ast.get_source_segment(source, node) or ""))
    return out


def _lex_ts(src: str) -> tuple[str, str, list[tuple[int, int]]]:
    """极简词法：返回（去注释但留字符串、去注释且字符串内容清空并拉平成一行、注释区间）。

    两个文本都和原文等长，字符偏移可以直接换回行号。"""
    n = len(src)
    keep = list(src)
    flat = list(src)
    comments: list[tuple[int, int]] = []

    def blank(buf: list[str], a: int, b: int) -> None:
        for k in range(a, min(b, n)):
            buf[k] = " "

    i, last = 0, ""
    while i < n:
        c = src[i]
        if src.startswith("//", i):
            j = src.find("\n", i)
            j = n if j < 0 else j
            comments.append((i, j))
            blank(keep, i, j)
            blank(flat, i, j)
            i = j
            continue
        if src.startswith("/*", i):
            j = src.find("*/", i + 2)
            j = n if j < 0 else j + 2
            comments.append((i, j))
            blank(keep, i, j)
            blank(flat, i, j)
            i = j
            continue
        if c in "\"'`":
            j = i + 1
            while j < n and src[j] != c:
                if src[j] == "\\":
                    j += 1
                elif c != "`" and src[j] == "\n":
                    break
                j += 1
            blank(flat, i + 1, j)
            i, last = j + 1, '"'
            continue
        if c == "/" and (last == "" or last in _TS_REGEX_PREV):
            j, in_cls = i + 1, False
            while j < n and src[j] != "\n":
                ch = src[j]
                if ch == "\\":
                    j += 1
                elif ch == "[":
                    in_cls = True
                elif ch == "]":
                    in_cls = False
                elif ch == "/" and not in_cls:
                    break
                j += 1
            blank(flat, i + 1, j)
            i, last = j + 1, ")"
            continue
        if not c.isspace():
            last = c
        i += 1
    return "".join(keep), "".join(flat).replace("\n", " "), comments


def _match_paren(text: str, open_idx: int) -> int:
    depth = 0
    for k in range(open_idx, len(text)):
        if text[k] == "(":
            depth += 1
        elif text[k] == ")":
            depth -= 1
            if depth == 0:
                return k
    return -1


def _ts_violations(source: str) -> list[str]:
    keep, flat, comments = _lex_ts(source)
    starts = [m.end() for m in re.finditer("\n", source)]

    def line_of(off: int) -> int:
        return bisect.bisect_right(starts, off)

    out: list[str] = []
    for m in re.finditer(r"\bexpect\s*\(", flat):
        close = _match_paren(flat, m.end() - 1)
        if close < 0 or not _TS_TIME.search(flat[m.end() : close]):
            continue
        less = _TS_LESS.match(flat, close + 1)
        if not less:
            continue
        end = _match_paren(flat, less.end() - 1)
        if end < 0:
            continue
        lo, hi = line_of(m.start()) - 1, line_of(end)
        if any(
            lo <= line_of(a) and line_of(max(a, b - 1)) <= hi and EXEMPT.search(source[a:b])
            for a, b in comments
        ):
            continue
        out.append(_norm(keep[m.start() : end + 1]))
    return out


def violations_in(rel: str, source: str) -> list[str]:
    """一份文件里没有标注的墙钟阈值断言（返回规范化后的断言文本，多行断言折成一行）。"""
    if rel.endswith(".py") and rel.startswith("tests/"):
        return _py_violations(source)
    if re.search(r"\.(test|spec)\.tsx?$", rel) or rel.startswith("web/e2e/"):
        return _ts_violations(source)
    return []


def _current() -> Counter[tuple[str, str]]:
    found: Counter[tuple[str, str]] = Counter()
    for rel in _tracked():
        if rel == "tests/test_wallclock_threshold_guard.py":
            continue
        if not (rel.endswith((".py", ".ts", ".tsx"))):
            continue
        text = (ROOT / rel).read_text(encoding="utf-8", errors="ignore")
        for v in violations_in(rel, text):
            found[(rel, v)] += 1
    return found


def _baseline() -> Counter[tuple[str, str]]:
    data = json.loads(BASELINE.read_text(encoding="utf-8"))["entries"]
    return Counter({(e["file"], e["line"]): e.get("count", 1) for e in data})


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
        ("tests/test_x.py", "assert time.monotonic() - t0 < 5", 1),
        ("tests/test_x.py", "assert elapsed < 0.5, elapsed", 1),
        ("tests/test_x.py", "assert res.ok and time.perf_counter() - started <= 1.0", 1),
        ("tests/test_x.py", "assert time.monotonic() < deadline", 0),
        ("tests/test_x.py", "assert width < 200", 0),
        (
            "tests/test_x.py",
            "assert time.monotonic() - t0 < 5  # wallclock-ok: 实测 0.31 s，上限 16 倍",
            0,
        ),
        ("tests/test_x.py", "# wallclock-ok: 实测 0.31 s\nassert elapsed < 5", 0),
        ("tests/test_x.py", "assert elapsed < 5  # wallclock-ok: 够宽了", 1),
        # 多行 assert：旧的逐行正则漏报
        ("tests/test_x.py", "def f():\n    assert (\n        time.monotonic() - t0 < 5\n    )", 1),
        (
            "tests/test_x.py",
            "def f():\n    assert (\n        time.monotonic() - t0 < 5  # wallclock-ok: 实测 0.3 s\n    )",
            0,
        ),
        (
            "tests/test_x.py",
            "def f():\n    # wallclock-ok: 实测 0.3 s\n    assert (\n        elapsed\n        < 5\n    )",
            0,
        ),
        ("tests/test_x.py", "def f():\n    assert 0 < elapsed < 5", 1),
        ("tests/test_x.py", "def f():\n    s = 'assert elapsed < 5'  # assert elapsed < 5", 0),
        ("web/src/a.test.ts", "expect(Date.now() - t0).toBeLessThan(2000)", 1),
        ("web/src/a.test.ts", "expect(elapsed).toBeLessThanOrEqual(100)", 1),
        ("web/src/a.test.ts", "expect(rows.length).toBeLessThan(10)", 0),
        ("web/src/a.test.ts", "await expect(elapsed).resolves.toBeLessThan(100)", 1),
        ("web/src/a.test.ts", "await expect(elapsed)\n  .resolves\n  .toBeLessThanOrEqual(100)", 1),
        ("web/src/a.test.ts", "expect(elapsed).not.toBeLessThan(100)", 0),
        ("web/e2e/a.spec.ts", "expect(Date.now() - t0, 'msg').toBeLessThan(150_000)", 1),
        # 多行链式：旧正则漏报
        ("web/src/a.test.ts", "expect(Date.now() - t0)\n  .toBeLessThan(2000)", 1),
        (
            "web/src/a.test.ts",
            "expect(\n  performance.now() - t0,\n).toBeLessThanOrEqual(\n  50,\n)",
            1,
        ),
        (
            "web/src/a.test.ts",
            "expect(Date.now() - t0)\n  .toBeLessThan(2000) // wallclock-ok: 实测 12 ms",
            0,
        ),
        (
            "web/src/a.test.ts",
            "// wallclock-ok: 实测 12 ms\nexpect(Date.now() - t0)\n  .toBeLessThan(2000)",
            0,
        ),
        # 注释 / 字符串里的不算：旧正则误报
        ("web/src/a.test.ts", "// expect(Date.now() - t0).toBeLessThan(2000)", 0),
        ("web/src/a.test.ts", "/* expect(Date.now() - t0)\n .toBeLessThan(2000) */", 0),
        ("web/src/a.test.ts", "const s = 'expect(Date.now() - t0).toBeLessThan(2000)'", 0),
        ("web/src/a.test.ts", "const r = /['\"]/; expect(Date.now() - t0).toBeLessThan(5)", 1),
        ("docs/x.md", "assert elapsed < 5", 0),
    ],
)
def test_detector_mutation(rel: str, text: str, expected: int):
    """变异反证：故意写违例，检测器要报；干净写法与带实测数字的标注要放过。检测器有效性只靠这里的固定夹具。"""
    assert len(violations_in(rel, text)) == expected


def test_multiline_key_equals_single_line_key():
    one = violations_in("tests/test_x.py", "def f():\n    assert time.monotonic() - t0 < 5")
    multi = violations_in(
        "tests/test_x.py", "def f():\n    assert (\n        time.monotonic() - t0 < 5\n    )"
    )
    assert len(one) == len(multi) == 1
