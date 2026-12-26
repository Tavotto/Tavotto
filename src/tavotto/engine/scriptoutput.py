"""识别按当前脚本文件名存图的 savefig（ADR 0171）。只解析，不求值。

影子重放保留原 __file__，用户运行时文件名却是另一个。只有能证明目标图名跟着脚本名走，
才把调整和裁切框一起登记到运行时的名字。仅仅「原图和脚本同名」不是证据。
"""

from __future__ import annotations

import ast
from pathlib import Path


def _bindings(tree: ast.Module) -> tuple[set[str], set[str]]:
    """模块级 pathlib 导入名。即便其他作用域的同名定义也保守地当成可能遮蔽。"""
    classes: set[str] = set()
    modules: set[str] = set()
    shadowed: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import | ast.ImportFrom):
            for item in node.names:
                name = item.asname or item.name.split(".")[0]
                if node in tree.body and isinstance(node, ast.Import) and item.name == "pathlib":
                    modules.add(name)
                elif (
                    node in tree.body
                    and isinstance(node, ast.ImportFrom)
                    and not node.level
                    and node.module == "pathlib"
                    and item.name == "Path"
                ):
                    classes.add(name)
                else:
                    shadowed.add(name)
        elif isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
            shadowed.add(node.id)
        elif isinstance(node, ast.arg):
            shadowed.add(node.arg)
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            shadowed.add(node.name)
        elif isinstance(node, ast.ExceptHandler | ast.MatchAs | ast.MatchStar) and node.name:
            shadowed.add(node.name)
    if "__file__" in shadowed or "*" in shadowed or "__file__" in classes | modules:
        return set(), set()
    return classes - shadowed - modules, modules - shadowed - classes


def _source_path(expr, classes, modules):
    """Path(__file__)，允许先 resolve / absolute。"""
    if not isinstance(expr, ast.Call) or expr.keywords:
        return False
    func = expr.func
    if not expr.args and isinstance(func, ast.Attribute) and func.attr in ("resolve", "absolute"):
        return _source_path(func.value, classes, modules)
    if (
        len(expr.args) != 1
        or not isinstance(expr.args[0], ast.Name)
        or expr.args[0].id != "__file__"
    ):
        return False
    if isinstance(func, ast.Name):
        return func.id in classes
    return (
        isinstance(func, ast.Attribute)
        and func.attr == "Path"
        and isinstance(func.value, ast.Name)
        and func.value.id in modules
    )


def _extension(expr):
    # 「.result.pdf」会在 stem 上额外加一段，不属于同名存图。
    return (
        isinstance(expr, ast.Constant)
        and isinstance(expr.value, str)
        and expr.value.startswith(".")
        and expr.value[1:].isalnum()
    )


def _follows_file(expr, classes, modules):
    if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute):
        return (
            expr.func.attr == "with_suffix"
            and not expr.keywords
            and len(expr.args) == 1
            and _extension(expr.args[0])
            and _source_path(expr.func.value, classes, modules)
        )
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Add):
        name, ext = expr.left, expr.right
    elif isinstance(expr, ast.JoinedStr) and len(expr.values) == 2:
        field, ext = expr.values
        if not isinstance(field, ast.FormattedValue) or field.conversion != -1 or field.format_spec:
            return False
        name = field.value
    else:
        return False
    return (
        isinstance(name, ast.Attribute)
        and name.attr == "stem"
        and _extension(ext)
        and _source_path(name.value, classes, modules)
    )


def other_outputs(text: str, stem: str) -> tuple[str, ...] | None:
    """同名存图时回其余固定图名（运行时避免抢占），没有把握时回 None，保持原有按图名匹配。"""
    if "__file__" not in text:
        return None
    try:
        tree = ast.parse(text)
    except (ValueError, SyntaxError):
        return None  # 脚本可读性由插块那一步统一判
    classes, modules = _bindings(tree)
    if not (classes or modules):
        return None
    follows = False
    fixed = set()
    for call in ast.walk(tree):
        if not isinstance(call, ast.Call):
            continue
        if not (
            (isinstance(call.func, ast.Attribute) and call.func.attr == "savefig")
            or (isinstance(call.func, ast.Name) and call.func.id == "savefig")
        ):
            continue
        arg = (
            call.args[0]
            if call.args
            else next((k.value for k in call.keywords if k.arg == "fname"), None)
        )
        if _follows_file(arg, classes, modules):
            follows = True
        elif isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            fixed.add(Path(arg.value).stem)
        else:
            return None
    return tuple(sorted(fixed)) if follows and stem not in fixed else None
