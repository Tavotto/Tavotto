"""脚本会不会走到项目的上一级（ADR 0255 第四期）。

副本里只有项目自己的内容：`Path(__file__).parent.parent / "data"` 在副本里指向副本外面的空文件夹，读不到数据，写出的文件也不在用户那里。
备副本之前先看脚本与它导入的本地模块，会走出去的这次就不用副本。宁可多判：判错只是照不用副本的方式跑。
看不出来的由两处兜底：`replicaputback` 把写到副本外面的搬到真正的那一级；因缺文件、缺模块失败的，`avoid_next` 让下一次不用副本。

只读源码、不运行；看不懂的一律当不知道，绝不抛。纯标准库。
"""

from __future__ import annotations

import ast
import hashlib
import os
import re
import threading
from pathlib import Path

from . import importscan

MAX_ROUNDS = 4
_SPLIT = re.compile(r"[/\\]")
#: 位置不变的调用：`Path(x)`、`os.path.abspath(x)`、`x.resolve()`……
_SAME = frozenset(
    {
        "Path",
        "PurePath",
        "str",
        "fspath",
        "abspath",
        "realpath",
        "normpath",
        "resolve",
        "absolute",
        "expanduser",
        "as_posix",
    }
)
_CWD = frozenset({"cwd", "getcwd"})


class _Leaves(Exception):
    """确定会走出去。"""


def _walk_down(depth: int, text: str) -> int:
    """从项目根往下第 `depth` 层出发，走完 `text`；中途到了项目外就抛。"""
    for part in _SPLIT.split(text):
        if part == "..":
            depth -= 1
            if depth < 0:
                raise _Leaves
        elif part not in ("", "."):
            depth += 1
    return depth


def _climbs(text) -> bool:
    return isinstance(text, str) and "\n" not in text and ".." in _SPLIT.split(text)


class _File:
    """一个源文件里各个名字指向项目根下第几层。`known` 由所有文件共用：`from config import ROOT` 也认得出。"""

    def __init__(self, tree: ast.AST, depth: int, cwd: int, known: dict[str, int]):
        self.nodes = list(ast.walk(tree))
        self.depth, self.cwd, self.known = depth, cwd, known

    def level(self, node) -> int | None:
        found = self._level(node)
        if found is not None and found < 0:
            raise _Leaves
        return found

    def _level(self, node) -> int | None:
        if isinstance(node, ast.Name):
            return self.depth + 1 if node.id == "__file__" else self.known.get(node.id)
        if isinstance(node, ast.Attribute):
            if node.attr == "pardir":
                return None if self.cwd > 0 else -1
            inner = self.level(node.value)
            if node.attr == "parent" and inner is not None:
                return inner - 1
            return self.known.get(node.attr)
        if isinstance(node, ast.Subscript):
            return self._subscript(node)
        if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Div, ast.Add)):
            return self._join(self.level(node.left), [node.right])
        if isinstance(node, ast.Call):
            return self._call(node)
        if isinstance(node, ast.Constant) and node.value in (".", ""):
            return self.cwd
        return None

    def _subscript(self, node: ast.Subscript) -> int | None:
        of = node.value
        if isinstance(of, ast.Attribute) and of.attr == "parents":
            inner = self.level(of.value)
            if inner is None:
                return None
            index = node.slice
            if isinstance(index, ast.Constant) and isinstance(index.value, int):
                return inner - index.value - 1 if index.value >= 0 else -1
            return -1
        if isinstance(of, ast.Attribute) and of.attr == "argv":
            index = node.slice
            if isinstance(index, ast.Constant) and index.value == 0:
                return self.depth + 1
        return None

    def _join(self, base: int | None, parts) -> int | None:
        if base is None:
            return None
        for part in parts:
            if isinstance(part, ast.Constant) and isinstance(part.value, str):
                base = _walk_down(base, part.value)
            else:
                base += 1  # 不知道是什么，至少往下一层
        return base

    def _call(self, node: ast.Call) -> int | None:
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        if name in _CWD:
            return self.cwd
        if name == "dirname" and node.args:
            inner = self.level(node.args[0])
            return None if inner is None else inner - 1
        if name in ("join", "joinpath"):
            first, rest = (
                (func.value, node.args) if name == "joinpath" else (node.args[:1], node.args[1:])
            )
            if isinstance(first, list):
                if not first:
                    return None
                first = first[0]
            return self._join(self.level(first), rest)
        if name in _SAME:
            if node.args:
                return self._join(self.level(node.args[0]), node.args[1:])
            if name in ("Path", "PurePath"):
                return self.cwd
            if isinstance(func, ast.Attribute):
                return self.level(func.value)
        return None

    def learn(self) -> bool:
        """记下赋值；有没有新知道的。同一个名字赋过几次的，按最靠外的算。"""
        fresh = False
        for node in self.nodes:
            if isinstance(node, ast.Assign):
                targets, value = node.targets, node.value
            elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)):
                targets, value = [node.target], node.value
            else:
                continue
            if value is None or (level := self.level(value)) is None:
                continue
            for target in targets:
                name = getattr(target, "id", None) or getattr(target, "attr", None)
                if name and level < self.known.get(name, level + 1):
                    self.known[name] = level
                    fresh = True
        return fresh

    def check(self) -> None:
        subscripted = {id(n.value) for n in self.nodes if isinstance(n, ast.Subscript)}
        for node in self.nodes:
            if isinstance(node, ast.Constant) and _climbs(node.value):
                if not os.path.isabs(node.value):
                    _walk_down(self.cwd, node.value)
            elif isinstance(node, ast.Attribute) and node.attr == "parents":
                if id(node) not in subscripted and self.level(node.value) is not None:
                    raise _Leaves  # 逐级往上找
            elif isinstance(node, (ast.Attribute, ast.Subscript, ast.BinOp, ast.Call)):
                self.level(node)


def _sources(project: Path, script: str) -> dict[str, bytes]:
    """脚本与它导入的本地模块。"""
    names = dict.fromkeys(
        [Path(script).as_posix(), *importscan.scan(project, script, no_follow=True).files]
    )
    out = {}
    for name in names:
        try:
            out[name] = (project / name).read_bytes()
        except OSError:
            continue
    return out


def leaves_project(project: str | os.PathLike, script: str) -> bool:
    """脚本（或它导入的本地模块）会不会走到项目的上一级。"""
    try:
        root = Path(project)
        cwd = len(Path(script).parts) - 1
        known: dict[str, int] = {}
        files = []
        for name, raw in _sources(root, script).items():
            if b".." not in raw and not re.search(rb"parent|dirname|pardir", raw):
                if b"__file__" not in raw and b"cwd" not in raw:
                    continue
            try:
                tree = ast.parse(raw)
            except (SyntaxError, ValueError):
                continue
            files.append(_File(tree, len(Path(name).parts) - 1, cwd, known))
        try:
            for _ in range(MAX_ROUNDS):
                if not any([f.learn() for f in files]):
                    break
            for file in files:
                file.check()
        except _Leaves:
            return True
    except (OSError, ValueError, RecursionError):
        return False
    return False


# ---------------------------------------------------------------- 看不出来、跑了才知道的

_lock = threading.Lock()
#: 在副本里因缺文件、缺模块失败过的 `{(项目, 脚本): 源码摘要}`
_avoid: dict[tuple[str, str], str] = {}
#: 可能是副本里够不着上一级造成的失败
MISSING_CODES = frozenset({"missing_input", "missing_dependency"})


def _key(project, script: str) -> tuple[str, str]:
    return os.path.normcase(os.path.realpath(project)), Path(script).as_posix()


def _digest(project, script: str) -> str:
    out = hashlib.sha256()
    for name, raw in sorted(_sources(Path(project), script).items()):
        out.update(name.encode("utf-8", "surrogatepass") + b"\0" + raw + b"\0")
    return out.hexdigest()


def avoid_next(project, script: str) -> None:
    """同一份源码下一次运行不用副本。"""
    try:
        digest = _digest(project, script)
    except (OSError, ValueError, RecursionError):
        return
    with _lock:
        _avoid[_key(project, script)] = digest


def avoided(project, script: str) -> bool:
    key = _key(project, script)
    with _lock:
        then = _avoid.get(key)
    if then is None:
        return False
    try:
        if _digest(project, script) == then:
            return True
    except (OSError, ValueError, RecursionError):
        pass
    forget(project, script)
    return False


def forget(project, script: str) -> None:
    with _lock:
        _avoid.pop(_key(project, script), None)


def rules_out_copy(project, script: str) -> bool:
    """这次运行不该用副本。"""
    return avoided(project, script) or leaves_project(project, script)
