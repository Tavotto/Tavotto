"""引擎发出的每个 Origin 提示代码，界面提示表里都要有一行；缺了用户就什么也看不到。"""

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# 收集提示代码的几个变量名
NAMES = {"diagnostics", "omissions", "notes"}
# 只是解析途中的记号，离开读取前一定换成 calendar_ticks 或删掉
INTERNAL = {"calendar_ticks_"}


def _strings(node):
    """直接写出的代码：字面量、由字面量拼的列表或集合、二选一表达式。"""
    if isinstance(node, ast.Constant):
        return {node.value} if isinstance(node.value, str) else set()
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return set().union(*map(_strings, node.elts))
    if isinstance(node, ast.IfExp):
        return _strings(node.body) | _strings(node.orelse)
    if isinstance(node, ast.BinOp):
        return _strings(node.left) | _strings(node.right)
    return set()


def _emitted():
    codes = set()
    for path in (ROOT / "src/tavotto/engine").glob("origin*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call):
                f = node.func
                if isinstance(f, ast.Attribute) and f.attr == "note_unread":
                    codes |= _strings(node.args[0])
                elif (
                    isinstance(f, ast.Attribute)
                    and f.attr in {"append", "add", "extend", "insert", "update"}
                    and isinstance(f.value, ast.Name)
                    and f.value.id in NAMES
                ):
                    for arg in node.args:
                        codes |= _strings(arg)
            elif isinstance(node, ast.Assign):
                if any(isinstance(t, ast.Name) and t.id in NAMES - {"notes"} for t in node.targets):
                    codes |= _strings(node.value)
    return codes - INTERNAL


def test_every_origin_notice_code_has_a_message():
    source = (ROOT / "web/src/lib/canvasFileIntake.ts").read_text(encoding="utf-8")
    table = source.split("const originNotices = [", 1)[1].split("] as const", 1)[0]
    listed = set(re.findall(r"\['(\w+)',", table))
    emitted = _emitted()
    # 扫描本身失灵时不能放过
    assert {"symbol_appearance", "plot_order", "reference_lines_unread"} <= emitted
    assert {"drawing_overlay", "native_range_controls"} <= emitted
    assert not emitted - listed
