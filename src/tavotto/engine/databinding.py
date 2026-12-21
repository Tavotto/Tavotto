"""数据上下文证据：脚本用相对路径读的数据，在哪个 cwd 下才找得到（统一实施包 U03，ADR 0057）。

safe worker 默认把 cwd 切到会话沙盒，只读的 `open` 回退到**脚本目录**（`figcapture`）。
这条回退救得回 `open("data.csv")`（脚本同目录），救不回 `paper/scripts/figure.py` 读
`data/x.csv` 而数据在 `paper/data/`——用户在终端里是站在 `paper/` 敲
`python scripts/figure.py` 的（FO02）。以前这种脚本在 Tavotto 里一张图都画不出来，界面
报「脚本跑完没出图」再给一个「改为在脚本目录里运行」的入口——而脚本目录也不对。

本模块只回答一个**静态**问题：脚本源码里那些像相对文件路径的字面量，在「脚本目录」
与「项目根」两个候选 cwd 下各自能找到哪些。它**不执行脚本、不猜、不搜索同名文件**
（FO08：未知绝对路径不靠同名搜索猜）：

* 找不到的字面量就是找不到（`missing`），不去别的目录里翻同名文件；
* 两个候选目录里都找得到、而且**内容不同**（同名干扰，FO07）→ `ambiguous`，
  由用户选，机器不裁决；
* 一个字面量都没有 / 一个都找不到 → `none` / `unknown`：这里说不出话，按默认走，
  真跑出来的失败仍然看得见（`no_figures_captured` 那条既有路径）。

判据刻意窄：打开类字面量只认字符串常量（f-string / `%` / `.format` 是动态的，一律不算；探路目标另可折模块常量，见 `_fold_str`），打开类字面量
只认带**数据类扩展名**或带目录分隔符的相对路径，存图调用（`discover.SAVE_FUNCS`）的
实参归输出不归输入。glob 模式 / `listdir` / `exists` 这类**探路调用**另成一类证据
（`probe_literals`，ADR 0084）：沙盒的只读回退救不回它们，只在脚本目录找得到时结论是
`script_parent`——首开要问。窄的代价是「少问一次」——那时走默认，与今天一样；宽的代价是
「多问一次」——用户每个项目多点一下。两边都不会把错的数据画出来。

纯标准库（只 import 同包的 `projectenv` 取「在不在项目里」那一个判据、`scriptanswers` 取记住的答案摘要）；Flask 父进程 import 链上（被 `workdir` / `preparation` 用）。
"""

from __future__ import annotations

import ast
import contextlib
import fnmatch
import hashlib
import itertools
import json
import os
from collections.abc import Iterator
from pathlib import Path, PurePosixPath, PureWindowsPath

from . import projectenv, scriptanswers, shadowscript

#: 「像数据文件」的扩展名（小写、不带点）。表外的名字只有带目录分隔符时才算候选：
#: `os.path` / `matplotlib.pyplot` 这类模块名带点但不带分隔符，不该被当成文件。
DATA_SUFFIXES = frozenset(
    {
        "csv",
        "tsv",
        "txt",
        "dat",
        "data",
        "json",
        "jsonl",
        "npy",
        "npz",
        "h5",
        "hdf",
        "hdf5",
        "mat",
        "xlsx",
        "xls",
        "parquet",
        "feather",
        "pkl",
        "pickle",
        "yaml",
        "yml",
        "toml",
        "ini",
        "cfg",
        "nc",
        "tif",
        "tiff",
        "png",
        "jpg",
        "jpeg",
        "gif",
        "bmp",
        "pdf",
        "svg",
        "xyz",
        "lammpstrj",
        "dump",
        "log",
        "out",
        "mtx",
        "fits",
        "db",
        "sqlite",
        "sqlite3",
        "xml",
        "nii",
        "gz",
        "zip",
    }
)

#: 存图调用名——它们的实参是**输出**，不是要找的数据。唯一出处在 `discover.SAVE_FUNCS`；
#: 本模块被 `workdir` import（`workdir` 又被 `pool` import），而 `discover` import
#: `registry` / `atomicio`……为了不把整条静态扫描链拖进 pool 的 import 图，这里镜像一份，
#: `tests/test_databinding.py` 钉住两侧相等。
SAVE_FUNCS = frozenset(
    {
        "save",
        "savefig",
        "imsave",
        "write_image",
        "save_fig",
        "savefigure",
        "save_figure",
        "savefig_pdf",
        "export_fig",
    }
)

CANDIDATE_SCRIPT_PARENT = "script.parent"
CANDIDATE_PROJECT_ROOT = "project.root"

#: 结论（闭集）。`default_ok` = 沙盒默认（回退到脚本目录）就能找到；`project_root` =
#: 只有项目根找得到；`ambiguous` = 两处都有且内容不同；`unknown` = 有候选字面量但一处都
#: 找不到；`none` = 脚本里没有像相对数据路径的字面量。`script_parent`（ADR 0084）= 脚本用
#: `glob` / `listdir` / `exists` 这类**探路调用**找数据、只有脚本目录下找得到——沙盒的只读回退
#: 救不回它们，要在脚本目录里运行。
VERDICT_DEFAULT_OK = "default_ok"
VERDICT_SCRIPT_PARENT = "script_parent"
VERDICT_PROJECT_ROOT = "project_root"
VERDICT_AMBIGUOUS = "ambiguous"
#: 探路目标（`glob`）在脚本目录与项目根下**都**找得到、但两处命中的文件集合不同（名字或内容不同）：
#: 默认用脚本目录、不问（ADR 0084 修订 2026-12-21，与 ADR 0107 §二同口径）。不在 `workdir._REASON_OF_VERDICT` 里 = 不问。
VERDICT_SCRIPT_PARENT_PREFERRED = "script_parent_preferred"
VERDICT_UNKNOWN = "unknown"
VERDICT_NONE = "none"
VERDICTS = (
    VERDICT_DEFAULT_OK,
    VERDICT_SCRIPT_PARENT,
    VERDICT_PROJECT_ROOT,
    VERDICT_AMBIGUOUS,
    VERDICT_SCRIPT_PARENT_PREFERRED,
    VERDICT_UNKNOWN,
    VERDICT_NONE,
)

#: 只看这么多个字面量：脚本里几百个字符串常量的话，逐个 stat 也是几十毫秒，够了；
#: 而且超过这个数的脚本多半是在拼路径而不是在写路径。
MAX_LITERALS = 64


def _func_name(node: ast.expr) -> str:
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Name):
        return node.id
    return ""


def looks_like_relative_data_path(text: str) -> bool:
    """字符串常量像不像「相对数据文件路径」——判据的全部在这里，别处不许再判一遍。"""
    if not text or len(text) > 240 or text != text.strip():
        return False
    if text.startswith("-") or "://" in text or "\n" in text:
        return False
    if any(ch in text for ch in "{}%*?<>|\"'"):
        return False  # 格式化模板 / glob 模式 / 非法文件名字符：动态或根本不是路径
    # 绝对路径：明确指名的位置，不在本模块的问题里。判据的主语是「脚本作者写的字面量」，
    # 它可能是在另一个 OS 上写的：`/abs/x.csv` 在 Windows 宿主上 `os.path.isabs` 说不是
    # 绝对（3.13 起单斜杠不算），但它在作者的 POSIX 机器上就是；所以 POSIX / Windows
    # 两套规则任一判绝对就算绝对（盘符相对的 `C:x.csv` 也一并出局）。
    if PurePosixPath(text).is_absolute() or PureWindowsPath(text).is_absolute():
        return False
    if len(text) > 1 and text[1] == ":":
        return False
    norm = text.replace("\\", "/")
    if norm.startswith("~"):
        return False
    parts = [p for p in norm.split("/") if p not in ("", ".")]
    if not parts or parts[-1] == "..":
        return False  # 空 / 只是「上一级」：不是文件
    last = parts[-1]
    if "." in last and not last.startswith("."):
        suffix = last.rsplit(".", 1)[1].lower()
        if suffix in DATA_SUFFIXES:
            return True
    # 没有数据类扩展名：只有带目录分隔符的才算（`data/run1`）——裸单词太多是 key / 标签
    return "/" in norm and not norm.endswith("/")


def relative_path_literals(source: str) -> dict[str, list[str]]:
    """源码 → `{"reads": [...], "outputs": [...]}`（去重、按出现顺序）。

    解析不了（语法错误）回两个空表：这里不是解析器，说不出话就不说。
    """
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return {"reads": [], "outputs": []}
    outputs: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _func_name(node.func) in SAVE_FUNCS:
            for arg in list(node.args) + [kw.value for kw in node.keywords]:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    if looks_like_relative_data_path(arg.value) and arg.value not in outputs:
                        outputs.append(arg.value)
    reads: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            text = node.value
            if text in outputs or text in reads:
                continue
            if looks_like_relative_data_path(text):
                reads.append(text)
            if len(reads) >= MAX_LITERALS:
                break
    return {"reads": reads, "outputs": outputs}


# ---------------------------------------------------------------- 探路调用（2026-09-26）
#
# 上面那张字面量表回答的是「脚本要**打开**哪些文件」——沙盒的只读回退（`figcapture` 的四个
# 打开入口）救得回它们。另一类调用它救不回：脚本**自己先看一眼**数据在不在、有哪些，
# `glob("run-*.traj")` / `os.listdir()` / `os.path.exists("1/x")` / `Path("d").iterdir()`，
# 以及把路径交给 C++ 的读取器（ovito 的 `import_file`）。它们在沙盒 cwd 下看到的是空沙盒：
# 脚本把「数据不存在」当真，打印一句「未在当前目录下找到」就退出，一张图都不画（用户实报，
# 2026-09-26：`glob.glob('run-*-*[Ll]ongrun.traj')`）。回退**不扩**到这些调用
# （ADR 0047 §不做的事：救不回 C++ 读取器，只会让脚本「以为」数据在）——这里只把它们认成
# **证据**：沙盒默认不够用，首开要问一次运行目录（ADR 0084）。纪律与字面量表相同：只认字符串
# 常量、不执行、不搜同名、项目外不看。

#: 第一个位置实参是一条路径、问的是「它在不在 / 是什么」（或交给不经 Python `open` 的读取器）。
#: `import_file` 是 ovito（ADR 0047 背景里的九个脚本与这次实报都是它）；别的库的同名函数若经
#: Python `open` 读，代价是首开多问一次，不会画错数据。
PATH_PROBE_FUNCS = frozenset(
    {
        "exists",
        "lexists",
        "isfile",
        "isdir",
        "getsize",
        "getmtime",
        "stat",
        "lstat",
        "import_file",
    }
)
#: 列目录：不带实参 = 列 cwd。
DIR_PROBE_FUNCS = frozenset({"listdir", "scandir", "walk"})
#: 模块级 glob：第一个实参是模式。
GLOB_FUNCS = frozenset({"glob", "iglob"})
#: `Path(<常量>)` 上的方法：前一组问这条路径本身（`iterdir` 列它），后一组以它为目录做 glob。
PATH_METHOD_PROBES = frozenset({"exists", "is_file", "is_dir", "stat", "lstat", "iterdir"})
PATH_METHOD_GLOBS = frozenset({"glob", "rglob"})
_PATH_CTORS = frozenset({"Path", "PurePath", "PosixPath", "WindowsPath"})
_GLOB_CHARS = "*?["

#: 一次 `evidence()` 展开全部 glob 模式（两个候选、所有探路目标合计）最多**看**这么多个目录条目
#: （不是匹配数）：够回答「有没有」（找到一个项目内的匹配就停），又不至于让没有匹配的 `**` 在大目录
#: 树里把首开的同步判断（Flask 父进程里）拖上几秒——按单个模式计的话 64 个模式 × 2 个候选就又是
#: 几十万条。用完还没答案就是「判不出」（`unjudged`），不说话：`unjudged` 只列在候选的
#: `probes` 里，**不驱动任何结论**（`_with_probes` 只看 `found`），也就不会让首开去问。
MAX_GLOB_SCAN = 5000


def _relative_probe_target(text: str) -> bool:
    """字符串常量能不能当「相对 cwd 的探路目标」（路径或 glob 模式）。

    与 `looks_like_relative_data_path` 不同：这里**已经知道**它是 `exists` / `glob` / `listdir`
    的实参，所以不要求数据类扩展名（`exists("1")`、`listdir("runs")` 都算），glob 通配符也放行；
    仍然排除绝对路径、`~`、URL、格式化模板（`{}` / `%`）——动态的说不出话。
    """
    if not text or len(text) > 240 or text != text.strip():
        return False
    if "://" in text or "\n" in text or text.startswith("-"):
        return False
    if any(ch in text for ch in "{}%<>|\"'"):
        return False
    if PurePosixPath(text).is_absolute() or PureWindowsPath(text).is_absolute():
        return False
    if len(text) > 1 and text[1] == ":":
        return False
    return not text.replace("\\", "/").startswith("~")


def _const_str(node: ast.expr | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


#: 折叠表达式时一个动态片段（f-string 里的 `{tag}`）的占位符（NUL 不会出现在源码字面量里）；`probe_literals` 把它
#: 换成 glob 的 `*`，且只在**文件名那一段**里放行——目录部分有动态片段（`f"{root}/*.csv"`）匹配面太宽，不说话。
_WILD = "\x00"


def _module_str_consts(tree: ast.Module) -> dict[str, ast.expr]:
    """模块顶层 `NAME = <表达式>`（或带注解）里「整棵树里只被绑定过这一次」的名字 → 右值表达式。

    探路调用的实参常写成 `glob.glob(data_dir + "x_*.txt")`、`os.listdir(DATA)`——模块顶层的常量路径前缀是
    脚本里最常见的写法。只收**唯一**绑定的名字（赋值、参数、`for` / `with` / `global` / `import` 任何一种
    绑定都计数），所以同名的局部变量 / 重新赋值 / `global` 改写都让它出局：折叠不替变量做流分析，
    说不准就不折叠（不折叠 = 与以前一样不说话）。"""
    counts: dict[str, int] = {}
    for node in ast.walk(tree):
        names = _bound_names(node)
        if isinstance(node, ast.Import):
            names = [(a.asname or a.name.split(".")[0]) for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [(a.asname or a.name) for a in node.names]
        for name in names:
            counts[name] = counts.get(name, 0) + 1
    out: dict[str, ast.expr] = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
            target, value = stmt.targets[0], stmt.value
        elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
            target, value = stmt.target, stmt.value
        else:
            continue
        if isinstance(target, ast.Name) and counts.get(target.id) == 1:
            out[target.id] = value
    return out


def _fold_str(
    node: ast.expr | None,
    consts: dict[str, ast.expr],
    *,
    wild_ok: bool = False,
    _depth: int = 0,
) -> tuple[str, bool] | None:
    """把「由字符串常量拼出来」的表达式折成 `(文本, 含通配替身)`；折不出（有任何动态成分）回 None。

    认得：字符串常量、模块顶层唯一绑定的常量名（`_module_str_consts`）、`a + b`、`os.path.join(a, b, …)`、
    f-string。f-string 里的 `{expr}` 先试着折成常量；折不出时，`wild_ok`（只有 glob 模式放行）把它换成
    占位符 `_WILD`（调用方换成 `*`）——模式 `./data/times_{tag}_d*.txt` 变成 `./data/times_*_d*.txt`，用来问「脚本目录 / 项目根下有没有
    匹配的文件」：多匹配了顶多多问一次，匹配不到仍然不说话。不放行（路径 / 列目录）时动态片段 = 折不出。
    带转换符 / 格式说明符的 `{x!r}` / `{x:>5}` 一律折不出（改写了文本）。"""
    if _depth > 8 or node is None:
        return None
    if isinstance(node, ast.Constant):
        return (node.value, False) if isinstance(node.value, str) else None
    if isinstance(node, ast.Name):
        return _fold_str(consts.get(node.id), consts, wild_ok=wild_ok, _depth=_depth + 1)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _fold_str(node.left, consts, wild_ok=wild_ok, _depth=_depth + 1)
        right = _fold_str(node.right, consts, wild_ok=wild_ok, _depth=_depth + 1)
        if left is None or right is None:
            return None
        return left[0] + right[0], left[1] or right[1]
    if isinstance(node, ast.JoinedStr):
        text, wild = "", False
        for part in node.values:
            if isinstance(part, ast.Constant) and isinstance(part.value, str):
                text += part.value
            elif (
                isinstance(part, ast.FormattedValue)
                and part.conversion == -1
                and not part.format_spec
            ):
                inner = _fold_str(part.value, consts, wild_ok=wild_ok, _depth=_depth + 1)
                if inner is not None:
                    text, wild = text + inner[0], wild or inner[1]
                elif wild_ok:
                    text, wild = text + _WILD, True
                else:
                    return None
            else:
                return None
        return text, wild
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "join"
        and isinstance(node.func.value, ast.Attribute)
        and node.func.value.attr == "path"
        and isinstance(node.func.value.value, ast.Name)
        and node.func.value.value.id == "os"
        and node.args
        and not node.keywords
    ):
        pieces = [_fold_str(a, consts, wild_ok=wild_ok, _depth=_depth + 1) for a in node.args]
        if any(p is None for p in pieces):
            return None
        out = ""
        for text, _w in pieces:  # type: ignore[misc]
            if PurePosixPath(text).is_absolute() or PureWindowsPath(text).is_absolute():
                out = text  # os.path.join：后一段是绝对路径就丢掉前面的（之后 _relative_probe_target 会拒掉绝对的）
            elif out and not out.endswith(("/", "\\")):
                out += "/" + text
            else:
                out += text
        return out, any(p[1] for p in pieces)  # type: ignore[index]
    return None


class _Aliases:
    """脚本里 import 进来的别名（整棵 AST 里的 `import` / `from … import`，不分作用域）：

    * `glob_modules`：指 glob 模块的名字（`import glob as g` → `g`）；
    * `glob_funcs`：指 `glob.glob` / `glob.iglob` 的名字 → 原名（`from glob import glob as gg`）；
    * `path_ctors`：指 pathlib 路径类的名字（`from pathlib import Path as P` → `P`）。

    原名本身始终认得（`glob.glob`、裸 `glob(...)`、`Path(...)`，与以前一样不要求 import）——
    别名只**加**名字，写死原名的话 `import glob as g; g.glob('*.csv')` 这类合法写法认不出，
    首开不问、脚本在空沙盒里跑（Codex 评 #673 P2）。

    不做作用域解析，所以另记 `rebound`：这些名字在树里**任何地方**还被别的方式绑定过（参数、
    赋值、`for` / `with` / `except … as`、推导式、walrus、`del`、`global` / `nonlocal`、`def` /
    `class`、`match` 捕获、别的模块的 import、非 glob / pathlib 的 `import *`）。用到它们的调用
    说不清是模块 glob 还是 `Path.glob`（`def find(g): g.glob('*.csv')`）——仍记成探路目标，
    匹配语义取两者的并集（`**` 递归、含隐藏名），宁可多问一次，不让它判成「没有」而不问
    （Codex 评 #699 P2）。
    """

    def __init__(self, tree: ast.AST) -> None:
        self.glob_modules = {"glob"}
        self.glob_funcs = {name: name for name in GLOB_FUNCS}
        self.path_ctors = set(_PATH_CTORS)
        bound: set[str] = set()
        star = False
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "glob":
                        self.glob_modules.add(alias.asname or "glob")
                    else:
                        bound.add(alias.asname or alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    ours = node.level == 0 and node.module in ("glob", "pathlib")
                    if alias.name == "*":
                        star = star or not ours  # 原名已经认得；别的模块的 * 什么都可能绑
                    elif ours and node.module == "glob" and alias.name in GLOB_FUNCS:
                        self.glob_funcs[alias.asname or alias.name] = alias.name
                    elif ours and node.module == "pathlib" and alias.name in _PATH_CTORS:
                        self.path_ctors.add(alias.asname or alias.name)
                    else:
                        bound.add(alias.asname or alias.name)
            else:
                bound.update(_bound_names(node))
        names = self.glob_modules | set(self.glob_funcs) | self.path_ctors
        self.rebound = names if star else names & bound

    def glob_call_rebound(self, func: ast.expr) -> bool:
        """`glob_call` 认出来的这个调用用到的名字是不是在别处还被重新绑定过。"""
        owner = func.value if isinstance(func, ast.Attribute) else func
        return isinstance(owner, ast.Name) and owner.id in self.rebound

    def glob_call(self, func: ast.expr) -> str | None:
        """`glob.glob(...)` / `g.iglob(...)` / `gg(...)` → `glob` / `iglob`；别的回 None——不是随便
        哪个对象的 `.glob()`（`Path(__file__).parent.glob` 起算点是绝对的，变量上的起算点说不出话）。"""
        if isinstance(func, ast.Name):
            return self.glob_funcs.get(func.id)
        if (
            isinstance(func, ast.Attribute)
            and func.attr in GLOB_FUNCS
            and isinstance(func.value, ast.Name)
            and func.value.id in self.glob_modules
        ):
            return func.attr
        return None


def _bound_names(node: ast.AST) -> list[str]:
    """这个节点**本身**绑定的名字（import 另算）：`_Aliases` 判重新绑定用。"""
    if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
        return [node.id]
    if isinstance(node, ast.arg):
        return [node.arg]
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return [node.name]
    if isinstance(node, (ast.Global, ast.Nonlocal)):
        return list(node.names)
    if isinstance(node, ast.ExceptHandler) and node.name:
        return [node.name]
    if isinstance(node, (ast.MatchAs, ast.MatchStar)) and node.name:
        return [node.name]
    if isinstance(node, ast.MatchMapping) and node.rest:
        return [node.rest]
    return []


def _path_receiver(
    node: ast.expr, aliases: _Aliases, consts: dict[str, ast.expr] | None = None
) -> str | None:
    """`Path("d")` / `Path()` / `Path.cwd()` / `pathlib.Path("d")` → 相对 cwd 的目录（`.` 是 cwd 本身）；
    别的接收者（`Path(__file__).parent`、变量）回 None——那是绝对的，或说不出话。"""
    if not isinstance(node, ast.Call):
        return None
    func = node.func
    if isinstance(func, ast.Attribute) and func.attr == "cwd":
        owner = func.value
        if _func_name(owner) in aliases.path_ctors and not node.args and not node.keywords:
            return "."
        return None
    if _func_name(func) not in aliases.path_ctors or node.keywords:
        return None
    if not node.args:
        return "."
    if len(node.args) != 1:
        return None
    folded = _fold_str(node.args[0], consts or {})
    text = folded[0] if folded else None
    if text is None or not _relative_probe_target(text) or any(ch in text for ch in _GLOB_CHARS):
        return None
    return text


#: glob 模块认得的关键字（3.10–3.13）：`root_dir` 拼进目标、两个开关进匹配语义；`dir_fd` 等不认。
_GLOB_KWARGS = frozenset({"pathname", "root_dir", "recursive", "include_hidden"})
#: 列目录调用认得的关键字：只有「列哪」的那一个；`topdown` / `onerror` / `followlinks` 不改「列哪」。
_DIR_KWARGS = {
    "listdir": frozenset({"path"}),
    "scandir": frozenset({"path"}),
    "walk": frozenset({"top", "topdown", "onerror", "followlinks"}),
}


def _join_probe(base: str, tail: str) -> str:
    base = base.replace("\\", "/").rstrip("/")
    return tail if base in ("", ".") else f"{base}/{tail}"


def probe_literals(source: str) -> list[dict]:
    """源码 → 探路目标 `[{"kind": "path" | "dir" | "glob", "target": <相对 cwd 的串>}]`（去重、按出现顺序）。

    `path` 问一条路径在不在；`dir` 列一个目录（`listdir()` 不带实参 → `.`）；`glob` 是一个模式
    （`Path("d").glob("*.x")` 拼成 `d/*.x`，`rglob` 拼成 `d/**/*.x`）。解析不了回空表。
    """
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []
    out: list[dict] = []
    aliases = _Aliases(tree)
    consts = _module_str_consts(tree)

    def fold(node: ast.expr | None, *, wild_ok: bool = False) -> str | None:
        folded = _fold_str(node, consts, wild_ok=wild_ok)
        if folded is None:
            return None
        text = folded[0]
        if _WILD in text:
            # 动态片段只许落在最后一段（文件名）里，替成 `*`；目录部分动态 = 说不出话
            if _WILD in text.replace("\\", "/").rpartition("/")[0]:
                return None
            text = text.replace(_WILD, "*")
        return text

    def add(kind: str, target: str, **flags: bool) -> None:
        item = {"kind": kind, "target": target, **flags}
        if item not in out and len(out) < MAX_LITERALS:
            out.append(item)

    def kw(node: ast.Call, *names: str) -> ast.expr | None:
        return next((k.value for k in node.keywords if k.arg in names), None)

    def only_kw(node: ast.Call, allowed: frozenset[str]) -> bool:
        # 认不出的关键字实参（`dir_fd=`、`case_sensitive=`、`**opts`）会改变真正看的是哪条路径 /
        # 怎么匹配：说不出话就不判，而不是拿另一条路径去判（Codex 评 #673 P2）
        return all(k.arg in allowed for k in node.keywords)

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = _func_name(node.func)
        first = node.args[0] if node.args else None
        receiver = (
            _path_receiver(node.func.value, aliases, consts)
            if isinstance(node.func, ast.Attribute)
            else None
        )
        if receiver is not None and name in PATH_METHOD_PROBES and not node.args:
            if not node.keywords:
                add("dir" if name == "iterdir" else "path", receiver)
        elif receiver is not None and name in PATH_METHOD_GLOBS:
            pattern = fold(first if first is not None else kw(node, "pattern"), wild_ok=True)
            if (
                pattern is not None
                and _relative_probe_target(pattern)
                and only_kw(node, frozenset({"pattern"}))
            ):
                tail = f"**/{pattern}" if name == "rglob" else pattern
                # pathlib 的 `**` 总是递归；隐藏文件照样匹配（与 glob 模块不同）
                add("glob", _join_probe(receiver, tail), recursive=True, hidden=True)
        elif aliases.glob_call(node.func) is not None:
            if not only_kw(node, _GLOB_KWARGS):
                continue
            pattern = fold(first if first is not None else kw(node, "pathname"), wild_ok=True)
            if pattern is None or not _relative_probe_target(pattern):
                continue
            # `root_dir=` 换了起算点：常量相对的拼进目标；动态的 / 绝对的说不出话，不判
            root_dir = kw(node, "root_dir")
            if root_dir is not None:
                base = fold(root_dir)
                if (
                    base is None
                    or not _relative_probe_target(base)
                    or any(ch in base for ch in _GLOB_CHARS)
                ):
                    continue
                pattern = _join_probe(base, pattern)
            flags: dict[str, bool] | None = {}
            if aliases.glob_call_rebound(node.func):
                # 说不清是模块 glob 还是 `Path.glob`：取两者的并集，宁可多问一次
                flags = {"recursive": True, "include_hidden": True}
            else:
                for key in ("recursive", "include_hidden"):
                    value = kw(node, key)
                    if value is None:
                        flags[key] = False
                    elif isinstance(value, ast.Constant) and isinstance(value.value, bool):
                        flags[key] = value.value
                    else:
                        flags = None  # 动态的开关：匹配语义说不出，不判
                        break
            if flags is not None:
                add(
                    "glob",
                    pattern,
                    recursive=flags["recursive"],
                    hidden=flags["include_hidden"],
                )
        elif name in DIR_PROBE_FUNCS:
            if not only_kw(node, _DIR_KWARGS[name]):
                continue
            arg = first if first is not None else kw(node, "path", "top")
            if arg is None:
                add("dir", ".")
            else:
                target = fold(arg)
                if target is not None and _relative_probe_target(target):
                    add("dir", target)
        elif name in PATH_PROBE_FUNCS:
            if name != "import_file" and not only_kw(node, frozenset({"path"})):
                continue
            target = fold(first if first is not None or name == "import_file" else kw(node, "path"))
            if (
                target is not None
                and _relative_probe_target(target)
                and not any(ch in target for ch in _GLOB_CHARS)
            ):
                add("path", target)
    return out


#: `listdir()` / `listdir(".")` / `Path().iterdir()`：列 cwd 本身。
_LIST_CWD = {"kind": "dir", "target": "."}


def _probe_hit(base: Path, probe: dict, root: Path, budget: list[int]) -> str:
    """一个探路目标在 `base` 下：`found` / `missing` / `outside` / `unjudged`。

    `outside` = 目标（glob 的话是第一个通配段之前的那段目录）落到项目根之外：**不列、不 stat**——
    准备阶段只看用户交给 Tavotto 的那棵树（与 `_lookup` 同一条纪律）。glob 由 `_glob_hit` 自己走：
    进任何目录之前先判它在不在项目里（通配段匹配到一条指向项目外的软链接时不进去列），看过的
    条目数有上限，用完了是 `unjudged`（判不出就不说话）。
    """
    target = probe["target"].replace("\\", "/")
    if probe["kind"] != "glob":
        cand = base / target
        if not projectenv.within(root, cand):
            return "outside"
        try:
            ok = cand.is_dir() if probe["kind"] == "dir" else cand.exists()
        except OSError:
            ok = False
        return "found" if ok else "missing"
    return _glob_hit(
        base,
        target,
        root,
        recursive=bool(probe.get("recursive", True)),
        hidden=bool(probe.get("hidden", False)),
        budget=budget,
    )


class _ScanBudgetExhausted(Exception):
    pass


#: `_glob_hit` 列目录走的入口。测试替换**它**来数「这次 `evidence()` 看了多少条」——替换
#: `os.scandir` 的话换掉的是全进程的，同进程里别的线程（watcher 的 `os.walk`）也被数进来、
#: 还会拿到测试的替身。
_scandir = os.scandir


class _Listing:
    """一个真实目录的列表，按需往下列：`seen` 是已经看过（扣过预算）的条目；`pull()` 再取一条，
    列完 / 出错回 None 并关掉 scandir。命中后没列完的由 `_glob_hit` 统一 `close()`。"""

    def __init__(self) -> None:
        self.seen: list[os.DirEntry] = []
        self.pending: Path | None = None
        self.done = False
        self._stack: contextlib.ExitStack | None = None
        self._it: Iterator[os.DirEntry] | None = None

    def pull(self) -> os.DirEntry | None:
        try:
            if self._it is None:
                self._stack = contextlib.ExitStack()
                self._it = iter(self._stack.enter_context(_scandir(self.pending)))
            entry = next(self._it)
        except (StopIteration, OSError):
            self.close()
            return None
        self.seen.append(entry)
        return entry

    def close(self) -> None:
        self.done = True
        if self._stack is not None:
            self._stack.close()
            self._stack = None


def _is_magic(segment: str) -> bool:
    return any(ch in segment for ch in _GLOB_CHARS)


#: 比较两处 glob 命中的文件集合（ADR 0084 修订 2026-12-21）时最多收这么多条；超过就不比、维持歧义
MAX_TIE_FILES = 64


def _glob_hit(
    base: Path,
    target: str,
    root: Path,
    *,
    recursive: bool,
    hidden: bool,
    budget: list[int],
    collect: list[str] | None = None,
) -> str:
    """有没有至少一个**项目内**的条目匹配 `target`（相对 `base`）——按 glob 模块的匹配语义
    （`fnmatch`；非递归时 `**` 等同 `*`；不以 `.` 开头的段不匹配隐藏名，除非 `hidden`），
    但遍历是自己的：

    * 每进一个目录之前按 realpath 判它在不在项目里（`projectenv.within`）——stdlib `glob` 会先把
      软链接指向的项目外目录列完才吐出匹配，事后过滤已经晚了（Codex 评 #673 P1）；
    * 按**看过的目录条目**扣预算（`budget`，调用方整次 `evidence()` 共用一份），不按匹配数：
      没有匹配的 `**` 也走不远；
    * 同一个真实目录只进一次（`**` 碰到软链接环不会打转）。

    `collect` 给了列表：不在第一个命中处停，把**全部**命中的项目内条目（相对 `base`、正斜杠）收进去，
    超过 `MAX_TIE_FILES` 条记 `unjudged`——只给「两处各命中什么」的比较用（ADR 0084 修订）。
    """
    directory_only = target.endswith("/")
    parts = [p for p in target.split("/") if p not in ("", ".")]
    if not parts:
        return "found" if projectenv.within(root, base) and base.is_dir() else "missing"
    fixed = list(itertools.takewhile(lambda p: not _is_magic(p), parts))
    start = base.joinpath(*fixed) if fixed else base
    if not projectenv.within(root, start):
        return "outside"
    rest = parts[len(fixed) :]
    if not rest:
        try:
            return "found" if (start.is_dir() if directory_only else start.exists()) else "missing"
        except OSError:
            return "missing"
    listings: dict[str, _Listing] = {}
    expanded: set[tuple[str, int]] = set()

    def entries(directory: Path) -> Iterator[os.DirEntry]:
        # 边列边吐：调用方匹配到一个就停，没看的条目不扣预算——大目录里命中在前时不至于先把
        # 几千个条目列完再抛「判不出」（Codex 评 #673 P2）。每个真实目录只列一次（预算只扣一次），
        # 不同的段、嵌套的遍历共用同一份（已看过的从缓存吐，没看过的接着往下列）
        try:
            real = os.path.realpath(directory)
        except (OSError, ValueError):
            return
        listing = listings.get(real)
        if listing is None:
            listing = listings[real] = _Listing()
            if projectenv.within(root, directory):
                listing.pending = directory
            else:
                listing.done = True
        i = 0
        while True:
            if i < len(listing.seen):
                yield listing.seen[i]
                i += 1
                continue
            if listing.done:
                return
            # 先判再取：预算是整次 `evidence()` 合用的，用完之后别的模式连一个目录都不再打开
            if budget[0] <= 0:
                raise _ScanBudgetExhausted
            entry = listing.pull()
            if entry is None:
                return
            budget[0] -= 1

    def is_dir(entry: os.DirEntry) -> bool:
        try:
            return entry.is_dir()
        except OSError:
            return False

    def visible(name: str, segment: str) -> bool:
        return hidden or not name.startswith(".") or segment.startswith(".")

    def hit(path: Path) -> bool:
        """一个命中：平时就是「找到了」，收集模式记下来继续找"""
        if collect is None:
            return True
        try:
            collect.append(path.relative_to(base).as_posix())
        except ValueError:
            collect.append(path.as_posix())
        if len(collect) > MAX_TIE_FILES:
            raise _ScanBudgetExhausted
        return False

    def walk(directory: Path, i: int) -> bool:
        segment = rest[i]
        last = i == len(rest) - 1
        if not _is_magic(segment):
            nxt = directory / segment
            if not projectenv.within(root, nxt):
                return False
            try:
                if last:
                    return hit(nxt) if (nxt.is_dir() if directory_only else nxt.exists()) else False
                return nxt.is_dir() and walk(nxt, i + 1)
            except OSError:
                return False
        if segment == "**" and recursive:
            # 零层：`**` 什么都不吃，直接看下一段；末尾的 `**` 也匹配当前目录（即使为空）。
            if last:
                return projectenv.within(root, directory) and directory.is_dir() and hit(directory)
            # 同一个真实目录在同一段上只展开一次：软链接环不会打转
            key = (os.path.realpath(directory), i)
            if key in expanded:
                return False
            expanded.add(key)
            if walk(directory, i + 1):
                return True
            for entry in entries(directory):
                if is_dir(entry) and visible(entry.name, "") and walk(Path(entry.path), i):
                    return True
            return False
        pattern = "*" if segment == "**" else segment
        for entry in entries(directory):
            if not visible(entry.name, pattern) or not fnmatch.fnmatch(entry.name, pattern):
                continue
            path = Path(entry.path)
            if not projectenv.within(root, path):
                continue  # 匹配到的软链接指向项目外：不算，也不进去列
            if last:
                if (not directory_only or is_dir(entry)) and hit(path):
                    return True
                continue
            if is_dir(entry) and walk(path, i + 1):
                return True
        return False

    try:
        found = walk(start, 0)
        return "found" if found or collect else "missing"
    except _ScanBudgetExhausted:
        return "unjudged"
    finally:
        for listing in listings.values():
            listing.close()


def _sha1_of(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def _lookup(base: Path, literal: str, root: Path) -> dict | None:
    """字面量在 `base` 下是不是一个**文件**；是就回 `{path, sha1, size}`；候选落在项目根
    之外（`../../secret.csv`、或项目里一条指向别处的软链接）回 `{"outside": True}`——
    **不 stat、不读、不 hash**：准备阶段只许碰用户交给 Tavotto 的那棵目录树，项目外的
    文件连「存不存在」都不替脚本去看（Codex 评 #459 P1）。"""
    cand = base / literal.replace("\\", "/")
    if not projectenv.within(root, cand):
        return {"outside": True}
    try:
        if not cand.is_file():
            return None
        st = cand.stat()
        return {"path": str(cand), "sha1": _sha1_of(cand), "size": int(st.st_size)}
    except OSError:
        return None


def evidence(script_path: str | os.PathLike, project_root: str | os.PathLike) -> dict:
    """脚本 + 项目根 → 证据结构（可 JSON 化，机器路径只有 `found[*].path`）。

    形状：

        {
          "reads": [...], "outputs": [...],
          "candidates": {
            "script.parent": {"found": {literal: {sha1, size}}, "missing": [...],
                              "outside": [...]},   # 落到项目根之外的字面量：没看、不算找到
            "project.root":  {...}
          },                         # 每个候选另有 "probes": {"found", "missing", "outside"}（探路目标）
          "probes": [target, ...],   # 探路调用的目标（glob 模式 / 列的目录 / 问的路径）
          "same_dir": bool,          # 脚本就在项目根：两个候选是同一个目录
          "verdict": VERDICTS 之一,
          "conflicts": [literal, ...] # 两处都有且内容不同的字面量
        }

    探路目标（`probe_literals`）只在「脚本目录 / 项目根」里**找得到**时说话：只有脚本目录找得到
    → `script_parent`（沙盒的只读回退救不回它们）；只有项目根 → `project_root`；两处都有 →
    `ambiguous`。与打开类字面量的结论指向不同的目录时也是 `ambiguous`——机器不挑。一处都找不到
    时它不说话，结论与没有探路调用时逐字相同；预算用完判不出（`unjudged`）同样不说话——不会因此问。
    """
    root = Path(project_root)
    # 脚本本身也钉在项目根之内再读（realpath；`..` / 指到项目外的软链接都出局）：
    # 在外面就当没有字面量——这里不替调用方读项目外的任何文件（CodeQL #143 / #144）。
    real = projectenv.contained_path(root, script_path)
    if real is None:
        return {
            "reads": [],
            "outputs": [],
            "candidates": {},
            "probes": [],
            "same_dir": False,
            "verdict": VERDICT_NONE,
            "conflicts": [],
        }
    script = Path(real)
    try:
        # 影子脚本（ADR 0143 修订）：校验运行的候选字节在候选目录、项目里没有这个文件；位置（script.parent）仍是项目里的
        source = (
            Path(shadowscript.lookup_active(root, real) or script)
            .read_bytes()
            .decode("utf-8", errors="replace")
        )
    except OSError:
        source = ""
    lits = relative_path_literals(source)
    probes = probe_literals(source)
    parent = script.parent
    try:
        same_dir = parent.resolve(strict=False) == root.resolve(strict=False)
    except OSError:
        same_dir = str(parent) == str(root)
    candidates: dict[str, dict] = {}
    scan_budget = [MAX_GLOB_SCAN]
    for name, base in ((CANDIDATE_SCRIPT_PARENT, parent), (CANDIDATE_PROJECT_ROOT, root)):
        found: dict[str, dict] = {}
        missing: list[str] = []
        outside: list[str] = []
        for lit in lits["reads"]:
            hit = _lookup(base, lit, root)
            if hit is None:
                missing.append(lit)
            elif hit.get("outside"):
                outside.append(lit)
            else:
                found[lit] = {"sha1": hit["sha1"], "size": hit["size"]}
        hits: dict[str, list[str]] = {"found": [], "missing": [], "outside": [], "unjudged": []}
        for probe in probes:
            if probe == _LIST_CWD:
                # 列 cwd 本身不指名任何东西：它只说明「cwd 里有什么要紧」，在哪个候选下都「存在」。
                # 位置按产品的默认假设算——脚本目录（与只读回退、终端里 `python fig.py` 同一个
                # 假设）；记在项目根那档的话，任何不在根上的脚本只要 `listdir()` 一下就成了歧义
                if name == CANDIDATE_SCRIPT_PARENT:
                    hits["found"].append(probe["target"])
                continue
            hits[_probe_hit(base, probe, root, scan_budget)].append(probe["target"])
        candidates[name] = {
            "found": found,
            "missing": missing,
            "outside": outside,
            "probes": hits,
        }
    in_parent = candidates[CANDIDATE_SCRIPT_PARENT]["found"]
    in_root = candidates[CANDIDATE_PROJECT_ROOT]["found"]
    conflicts = sorted(
        lit
        for lit in in_parent
        if lit in in_root and in_parent[lit]["sha1"] != in_root[lit]["sha1"]
    )
    if not lits["reads"]:
        verdict = VERDICT_NONE
    elif same_dir:
        verdict = VERDICT_DEFAULT_OK if in_parent else VERDICT_UNKNOWN
    elif conflicts:
        verdict = VERDICT_AMBIGUOUS
    elif in_parent:
        # 脚本目录找得到的那些，沙盒默认（只读回退）就够；项目根**另有**脚本目录里没有
        # 的文件时两边各有一半——那也是歧义，机器不挑
        only_root = [lit for lit in in_root if lit not in in_parent]
        verdict = VERDICT_AMBIGUOUS if only_root else VERDICT_DEFAULT_OK
    elif in_root:
        verdict = VERDICT_PROJECT_ROOT
    else:
        verdict = VERDICT_UNKNOWN
    pre_probe = verdict
    verdict = _with_probes(
        verdict,
        same_dir=same_dir,
        in_parent=bool(candidates[CANDIDATE_SCRIPT_PARENT]["probes"]["found"]),
        in_root=bool(candidates[CANDIDATE_PROJECT_ROOT]["probes"]["found"]),
    )
    if (
        verdict == VERDICT_AMBIGUOUS
        and not same_dir
        and not conflicts
        and pre_probe in (VERDICT_NONE, VERDICT_UNKNOWN, VERDICT_DEFAULT_OK)
        and _probe_sets_differ(probes, candidates, parent, root, scan_budget)
    ):
        verdict = VERDICT_SCRIPT_PARENT_PREFERRED
    return {
        "reads": list(lits["reads"]),
        "outputs": list(lits["outputs"]),
        "candidates": candidates,
        "probes": [p["target"] for p in probes],
        "same_dir": same_dir,
        "verdict": verdict,
        "conflicts": conflicts,
    }


def _glob_matches(
    base: Path, probe: dict, root: Path, budget: list[int]
) -> dict[str, tuple] | None:
    """一个 glob 探路目标在 `base` 下命中的全部项目内条目 `{相对路径: (大小, sha1) | None}`；判不出 / 太多回 None。"""
    found: list[str] = []
    verdict = _glob_hit(
        base,
        probe["target"].replace("\\", "/"),
        root,
        recursive=bool(probe.get("recursive", True)),
        hidden=bool(probe.get("hidden", False)),
        budget=budget,
        collect=found,
    )
    if verdict != "found":
        return None
    out: dict[str, tuple | None] = {}
    for rel in found:
        path = base / rel
        try:
            if path.is_file():
                out[rel] = (int(path.stat().st_size), _sha1_of(path))
            else:
                out[rel] = None  # 目录：只比名字
        except OSError:
            return None
    return out


def _probe_sets_differ(
    probes: list[dict], candidates: dict, parent: Path, root: Path, budget: list[int]
) -> bool:
    """两处**都**找得到的探路目标：是不是全是 glob、且每个 glob 在两处命中的文件集合（名字 + 内容）都不同。

    只有这样「两处各是各的数据」才说得清、默认脚本目录才站得住（ADR 0084 修订）。有一个目标两处命中同一份文件、
    或是 `exists` / `listdir` 这类不是 glob 的目标、或集合判不出（预算 / 过多）——都回 False，维持歧义（机器不挑）。
    """
    in_parent = set(candidates[CANDIDATE_SCRIPT_PARENT]["probes"]["found"])
    in_root = set(candidates[CANDIDATE_PROJECT_ROOT]["probes"]["found"])
    # 有目标**只在项目根**找得到（例如 `x-*.csv` 两处都有、`cal-*.csv` 只在项目根）：选脚本目录会让那个目标落空，
    # 不能替用户挑——维持歧义（#3175 评审）
    if in_root - in_parent:
        return False
    both = [
        p for p in probes if p != _LIST_CWD and p["target"] in in_parent and p["target"] in in_root
    ]
    if not both or any(p["kind"] != "glob" for p in both):
        return False
    for probe in both:
        a = _glob_matches(parent, probe, root, budget)
        b = _glob_matches(root, probe, root, budget)
        if a is None or b is None or a == b:
            return False
    return True


def _with_probes(verdict: str, *, same_dir: bool, in_parent: bool, in_root: bool) -> str:
    """打开类字面量的结论 + 探路目标找得到的位置 → 最终结论（规则见 `evidence` 的 docstring）。"""
    if same_dir:
        in_root = False  # 同一个目录：「脚本目录」那一档就是它
    if not in_parent and not in_root:
        return verdict
    if in_parent and in_root:
        return VERDICT_AMBIGUOUS
    wanted = VERDICT_SCRIPT_PARENT if in_parent else VERDICT_PROJECT_ROOT
    # 打开类字面量没说话（none / unknown），或说的与探路指向同一个目录（脚本目录的字面量沙盒
    # 回退够用、在脚本目录里跑同样够用）→ 听探路的；指向另一个目录 → 歧义
    agrees = {VERDICT_NONE, VERDICT_UNKNOWN, wanted}
    if wanted == VERDICT_SCRIPT_PARENT:
        agrees.add(VERDICT_DEFAULT_OK)
    return wanted if verdict in agrees else VERDICT_AMBIGUOUS


# ---------------------------------------------------------------- 数据绑定修订（U09，ADR 0070）

BINDING_VERSION = 1


def _sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def binding_for(script_path: str | os.PathLike, project_root: str | os.PathLike, mode: str) -> dict:
    """预检那一刻的**数据绑定**：按已决定 / 默认的 cwd 档，脚本里那些相对路径字面量各自会读到哪一份文件，
    内容是什么（sha256）。回执把它与执行时观察到的输入逐条对（`receipt.ExecutionReceipt.binding_check`），
    准备接口在起会话之前再算一次——不同就是「预检之后数据变了」，旧计划作废（FO30）。

    `mode` 是 `execspec.CWD_MODES` 之一：`sandbox` / `project` 的相对读落在**脚本目录**（沙盒默认的只读回退
    也是回到那里），`project_root` 落在项目根。`expected` 的键是**相对项目根**的 POSIX 路径（与观察器记的
    同一坐标），值是 sha256；找不到 / 项目外的字面量不进 `expected`（列在 `missing` / `outside`，如实）。
    `revision` = 上面这些的规范化摘要（换一个字节就换一个修订）。**只读、不猜、不搜索**（与 `evidence()` 同一
    条纪律）。
    """
    root = Path(project_root)
    real = projectenv.contained_path(root, script_path)
    empty = {
        "binding_version": BINDING_VERSION,
        "mode": mode,
        "base": None,
        "expected": {},
        "missing": [],
        "outside": [],
        "revision": "",
    }
    if real is None:
        return {**empty, "revision": _binding_revision(empty)}
    script = Path(real)
    try:
        source = script.read_bytes().decode("utf-8", errors="replace")
    except OSError:
        source = ""
    lits = relative_path_literals(source)
    base_name = CANDIDATE_PROJECT_ROOT if mode == "project_root" else CANDIDATE_SCRIPT_PARENT
    base = root if base_name == CANDIDATE_PROJECT_ROOT else script.parent
    expected: dict[str, str] = {}
    missing: list[str] = []
    outside: list[str] = []
    try:
        real_root = root.resolve(strict=False)
    except OSError:
        real_root = root
    for lit in lits["reads"]:
        hit = _lookup(base, lit, root)
        if hit is None:
            missing.append(lit)
            continue
        if hit.get("outside"):
            outside.append(lit)
            continue
        cand = Path(hit["path"])
        try:
            rel = PurePosixPath(cand.resolve(strict=False).relative_to(real_root).as_posix())
            expected[str(rel)] = _sha256_of(cand)
        except (OSError, ValueError):
            missing.append(lit)
    out = {
        "binding_version": BINDING_VERSION,
        "mode": mode,
        "base": base_name,
        "expected": dict(sorted(expected.items())),
        "missing": sorted(missing),
        "outside": sorted(outside),
    }
    # 脚本 `input()` 记住的答案（ADR 0099 §七）：答案也是这次运行的输入——换一个答案就换一份数据。
    # **只在有答案时加这个键**：没有答案的脚本修订一个字节不变。
    try:
        rel_script = script.resolve(strict=False).relative_to(real_root).as_posix()
    except (OSError, ValueError):
        rel_script = ""
    answers = scriptanswers.digest(root, rel_script) if rel_script else ""
    if answers:
        out["script_inputs"] = answers
    out["revision"] = _binding_revision(out)
    return out


def _binding_revision(binding: dict) -> str:
    payload = {
        "binding_version": binding.get("binding_version"),
        "mode": binding.get("mode"),
        "base": binding.get("base"),
        "expected": sorted((binding.get("expected") or {}).items()),
        "missing": sorted(binding.get("missing") or []),
        "outside": sorted(binding.get("outside") or []),
    }
    if binding.get("script_inputs"):
        payload["script_inputs"] = binding["script_inputs"]
    canon = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(canon.encode("utf-8")).hexdigest()
