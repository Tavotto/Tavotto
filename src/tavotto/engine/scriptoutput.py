"""识别按当前脚本文件名存图的 savefig（ADR 0171）。只解析，不求值。

影子重放保留原 __file__，用户运行时文件名却是另一个。只有能证明目标图名跟着脚本名走，
才把调整和裁切框一起登记到运行时的名字。仅仅「原图和脚本同名」不是证据。
"""

from __future__ import annotations

import ast
from collections import Counter
from dataclasses import dataclass
from pathlib import Path


@dataclass
class _Bindings:
    imports: dict[str, str]
    assignments: dict[str, ast.expr]
    scopes: dict[ast.AST, ast.AST]
    builtin_str: bool

    def qualified(self, func: ast.expr) -> str | None:
        """只认静态导入的类或函数，不尝试解析对象上的同名方法。"""
        attrs = []
        while isinstance(func, ast.Attribute):
            attrs.append(func.attr)
            func = func.value
        if not isinstance(func, ast.Name) or func.id not in self.imports:
            return None
        return ".".join([self.imports[func.id], *reversed(attrs)])

    def resolve(self, expr):
        """只跟随单次赋值，不展开函数或属性。行号严格递减，环也不会无限展开。"""
        while isinstance(expr, ast.Name):
            value = self.assignments.get(expr.id)
            if value is None or value.end_lineno is None or value.end_lineno >= expr.lineno:
                break
            # 另一函数或类里的同名局部量并不是这个变量。
            owner = self.scopes[value]
            if not isinstance(owner, ast.Module) and owner is not self.scopes[expr]:
                break
            expr = value
        return expr


def _bindings(tree: ast.Module) -> _Bindings | None:
    """模块级 pathlib / os.path 导入名。其他作用域的同名定义也当成可能遮蔽。"""
    imports: dict[str, str] = {}
    top = set(tree.body)
    shadowed: set[str] = set()
    writes: Counter[str] = Counter()
    values: dict[str, ast.expr] = {}
    scopes: dict[ast.AST, ast.AST] = {}
    pending: list[tuple[ast.AST, ast.AST]] = [(tree, tree)]
    while pending:
        node, scope = pending.pop()
        if isinstance(node, ast.expr):
            scopes[node] = scope
        if isinstance(node, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda):
            scope = node
        pending.extend((child, scope) for child in ast.iter_child_nodes(node))
        if isinstance(node, ast.Import | ast.ImportFrom):
            for item in node.names:
                name = item.asname or item.name.split(".")[0]
                if isinstance(node, ast.Import):
                    path = item.name if item.asname else name
                else:
                    path = None if node.level else f"{node.module}.{item.name}"
                if node not in top or path is None or path.split(".")[0] not in ("pathlib", "os"):
                    shadowed.add(name)
                elif imports.setdefault(name, path) != path:
                    shadowed.add(name)
        elif isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
            writes[node.id] += 1
        elif isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
            if isinstance(target, ast.Name):
                values[target.id] = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value:
            values[node.target.id] = node.value
        elif isinstance(node, ast.arg):
            shadowed.add(node.arg)
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            shadowed.add(node.name)
        elif isinstance(node, ast.ExceptHandler | ast.MatchAs | ast.MatchStar) and node.name:
            shadowed.add(node.name)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            shadowed.add(node.rest)
    reserved = shadowed | set(imports)
    if "__file__" in reserved or "*" in reserved or "__file__" in writes:
        return None
    aliases = {key: val for key, val in values.items() if writes[key] == 1 and key not in reserved}
    hidden = shadowed | set(writes)
    known = {key: value for key, value in imports.items() if key not in hidden}
    if not known:
        return None
    return _Bindings(known, aliases, scopes, "str" not in reserved and "str" not in writes)


def _source_path(expr, names):
    """Path(__file__)，允许先 resolve / absolute。"""
    expr = names.resolve(expr)
    while (
        isinstance(expr, ast.Call)
        and not expr.keywords
        and not expr.args
        and isinstance(expr.func, ast.Attribute)
        and expr.func.attr in ("resolve", "absolute")
    ):
        expr = names.resolve(expr.func.value)
    return (
        isinstance(expr, ast.Call)
        and not expr.keywords
        and len(expr.args) == 1
        and isinstance(expr.args[0], ast.Name)
        and expr.args[0].id == "__file__"
        and names.qualified(expr.func) == "pathlib.Path"
    )


def _split_stem(expr, names):
    """os.path.splitext(os.path.basename(__file__))[0] 或带目录的同名路径。"""
    if not (
        isinstance(expr, ast.Subscript)
        and isinstance(expr.slice, ast.Constant)
        and type(expr.slice.value) is int
        and expr.slice.value == 0
    ):
        return False
    split = names.resolve(expr.value)
    if not (
        isinstance(split, ast.Call)
        and names.qualified(split.func) == "os.path.splitext"
        and len(split.args) == 1
        and not split.keywords
    ):
        return False
    arg = names.resolve(split.args[0])
    while (
        isinstance(arg, ast.Call)
        and not arg.keywords
        and len(arg.args) == 1
        and names.qualified(arg.func) in ("os.path.basename", "os.path.abspath")
    ):
        arg = names.resolve(arg.args[0])
    return isinstance(arg, ast.Name) and arg.id == "__file__"


def _extension(expr):
    # 「.result.pdf」会在 stem 上额外加一段，不属于同名存图。
    return (
        isinstance(expr, ast.Constant)
        and isinstance(expr.value, str)
        and expr.value.startswith(".")
        and expr.value[1:].isalnum()
    )


def _filename(expr, names):
    """去掉明确不改文件名的 str(...)、Path(__file__).parent / ...。"""
    expr = names.resolve(expr)
    if (
        names.builtin_str
        and isinstance(expr, ast.Call)
        and isinstance(expr.func, ast.Name)
        and expr.func.id == "str"
        and not expr.keywords
        and len(expr.args) == 1
    ):
        expr = names.resolve(expr.args[0])
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Div):
        folder = names.resolve(expr.left)
        if (
            isinstance(folder, ast.Attribute)
            and folder.attr == "parent"
            and _source_path(folder.value, names)
        ):
            return names.resolve(expr.right)
    return expr


def _follows_file(expr, names):
    if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute):
        return (
            expr.func.attr == "with_suffix"
            and not expr.keywords
            and len(expr.args) == 1
            and _extension(names.resolve(expr.args[0]))
            and _source_path(expr.func.value, names)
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
    name = names.resolve(name)
    if not _extension(names.resolve(ext)):
        return False
    return _split_stem(name, names) or (
        isinstance(name, ast.Attribute) and name.attr == "stem" and _source_path(name.value, names)
    )


def other_outputs(text: str, stem: str) -> tuple[str, ...] | None:
    """同名存图时回其余固定图名（运行时避免抢占），没有把握时回 None，保持原有按图名匹配。"""
    if "__file__" not in text:
        return None
    try:
        tree = ast.parse(text)
    except (ValueError, SyntaxError):
        return None  # 脚本可读性由插块那一步统一判
    names = _bindings(tree)
    if names is None:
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
        arg = _filename(arg, names)
        if _follows_file(arg, names):
            follows = True
        elif isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            fixed.add(Path(arg.value).stem)
        else:
            return None
    return tuple(sorted(fixed)) if follows and stem not in fixed else None
