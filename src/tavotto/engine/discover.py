"""静态扫描图库目录，起草 stem↔script 注册表（tavotto_registry.json 的数据来源）。

三件事：
  1. AST 识别入口：优先 main / render，其次任何「无必填参数且能走到存图调用」的
     顶层函数，最后是只有 `if __name__ == "__main__"` 的内联脚本
  2. 抽象求值 save()/savefig() 的路径参数——不再只认字符串字面量：
     模块级常量、f-string、`Path(...) / "x"`、`.with_suffix()` / `.with_name()` /
     `.joinpath()`、`os.path.join()`、`str.format()`、`%`、`+` 拼接、
     `Path(__file__)` 自命名，以及**跨函数传播**（`save_panel(fig, "Fig1")` →
     包装函数里的 `OUT / f"{stem}.pdf"`）与常量 for 循环展开都能还原。
     实在解不出的段落变成 `*`，再与磁盘上的产物比对还原成具体 stem。
  3. 同一 stem 被多个脚本认领 → 冲突显式报告，**绝不自动裁决**
     （裁决手写进 tavotto_registry.json；--write 合并时现有条目永远优先）

静态求不出来的（stem 来自命令行参数、数据文件、目录遍历……）列入
`dynamic_names` 报告，交给「试运行探测」（engine/probe.py）按真实产出登记——
绝不猜，也绝不静默跳过。cost 无法静态判断，草稿一律 "medium"。

用法：
    python -m tavotto.engine.discover <figures_dir>            # 只打印报告
    python -m tavotto.engine.discover <figures_dir> --write    # 生成/合并 tavotto_registry.json

纯标准库，Flask 父进程可安全 import。
"""

from __future__ import annotations

import argparse
import ast
import fnmatch
import functools
import hashlib
import io
import json
import os
import platform
import re
import stat
import subprocess
import sys
import threading
import time
import tokenize
from collections.abc import Callable
from pathlib import Path, PurePosixPath

from . import atomicio, figcapture, inputremap, projectenv, registry, runconfig, runtime, scanbudget

#: 「什么算一份图产物」的唯一出处在 `figcapture.ARTIFACT_EXTS`（捕获描述符
#: 判原件、handoff 找产物、这里的静态扫描必须是同一张表）；旧名保留作镜像。
OUT_EXTS = figcapture.ARTIFACT_EXTS
# 样式模块及其副本（"paper_style 2.py"）、私有助手、测试与打包脚本。
# 这两张表只把脚本挡在**自动静态起草**之外（打开项目时的注册表草稿不该混进
# 测试与工具脚本）；「列给用户挑」的清单（probe.script_inventory）仍然列出
# 它们，只是标注 reason=infrastructure——用户主动试运行任何项目内 .py 都是
# 允许的，判据见 is_infrastructure_name()。
#: `tavotto_plot_`：数据出图 v2 的内容寻址公共模块（`ai_data_template.runtime_module`，ADR 0178）——被同目录生成的脚本
#: import，自己不是一张图
SKIP_PREFIXES = ("paper_style", "_", "test_", "conftest", "setup", "tavotto_plot_")
SKIP_SUFFIXES = ("_test.py",)
# 存图调用名。paper_style.save(fig, stem) 这类图库方言与 matplotlib 原生
# savefig 一起认；参数位置不假设，所有实参都试着求值。
SAVE_FUNCS = {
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
# 存图调用里可能承载文件名的关键字实参
SAVE_KWARGS = (
    "fname",
    "filename",
    "file",
    "path",
    "out",
    "outfile",
    "output",
    "stem",
    "name",
    "basename",
    "target",
)
# 试运行探测认「能到达绘图」的调用名——比 SAVE_FUNCS 宽：创建 Figure 的工厂
# 与常见 pyplot 顶层绘图函数都算（`plt.plot()` 经 gca 隐式建图）。宽一点没
# 关系：候选是拿去**真跑**验证的，误报的代价是多试一个 entry，漏报的代价是
# 整个 show-only 脚本探测不出图。这张表只喂 probe 的 entry 候选，
# **不参与**静态起草（起草口径仍然只认 SAVE_FUNCS）。
PLOT_FUNCS = SAVE_FUNCS | {
    "figure",
    "subplots",
    "subplot",
    "subplot_mosaic",
    "add_subplot",
    "add_axes",
    "show",
    "plot",
    "scatter",
    "imshow",
    "hist",
    "hist2d",
    "bar",
    "barh",
    "pcolormesh",
    "pcolor",
    "contour",
    "contourf",
    "errorbar",
    "boxplot",
    "violinplot",
    "stem",
    "step",
    "fill_between",
    "hexbin",
    "pie",
    "loglog",
    "semilogx",
    "semilogy",
    "matshow",
    "specgram",
    "quiver",
    "streamplot",
    "tricontourf",
    "eventplot",
}
# 试运行的自定义 entry 候选上限：每试一个 entry 都要冷启动一次 worker，
# 一个模块里十几个零参绘图函数时全试一遍是分钟级的代价。
MAX_PROBE_CUSTOM_ENTRIES = 4

# 扫描时整棵剪掉的目录（噪音 + 性能：图库旁边常年躺着工具产物与虚拟环境）
PRUNE_DIRS = {
    "__pycache__",
    "node_modules",
    ".venv",
    "venv",
    "env",
    ".git",
    "build",
    "dist",
    "site-packages",
    ".ipynb_checkpoints",
    ".rendered",
    ".mypy_cache",
    ".pytest_cache",
    ".tox",
    ".eggs",
    "tavottofile",
}  # 项目内的 Tavotto 数据收纳目录，里面没有图表脚本
MAX_DEPTH = 4  # 图库目录层级：panels/、subfigs/ 这种一两层，给到四层
MAX_CALL_DEPTH = 6  # 跨函数传播的递归上限（防互递归与深调用链爆栈）


def walk_files(
    root: str | Path,
    suffixes: tuple[str, ...],
    *,
    scan_max: int,
    others: list[tuple[str, int]] | None = None,
    skip_suffixes: tuple[str, ...] = (),
) -> tuple[list[tuple[str, int]], bool]:
    """项目内某类后缀的普通文件清单：`([(root 相对 POSIX 路径, 字节数)], truncated)`，**不排序**（调用方按需排）。

    数据文件列表（`/api/ai/data-files`）与数据文件夹摘要（`ai_data_figure.profile_folder`）共用这一份规则：隐藏目录与
    `PRUNE_DIRS` 整棵剪掉；不跟随链接（链接目录不进、链接文件不列）；隐藏文件与非普通文件（FIFO / 设备）不列；后缀按
    小写比（`suffixes` 须是小写、带点）。手写栈 + scandir 逐项迭代，每看一项计一次数，超过 `scan_max` 立刻停下并
    `truncated=True`（`os.walk` 会先把整个目录枚举完才让我们数）；已收集的保留。

    `others`（给了才生效）：**后缀不在 `suffixes` 里**、也不在 `skip_suffixes`（小写、带点，闭集）里的普通文件（同样的隐藏 / 链接 / 非普通文件
    规则，另排除 Excel 锁文件 `~$*`）以 `(相对 POSIX 路径, 字节数)` 追加到这个列表，**只列不读**——「按内容认数据文件」（`ai_data_figure.walk_data_files`）
    的候选。不给时本函数与此前逐字相同。"""
    base = Path(root)
    found: list[tuple[str, int]] = []
    seen = 0
    truncated = False
    stack = [str(base)]
    while stack and not truncated:
        cur = stack.pop()
        try:
            it = os.scandir(cur)
        except OSError:
            continue
        with it:
            for entry in it:
                seen += 1
                if seen > scan_max:
                    truncated = True
                    break
                name = entry.name
                try:
                    if entry.is_symlink():
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        if not name.startswith(".") and name not in PRUNE_DIRS:
                            stack.append(entry.path)
                        continue
                    if name.startswith("."):
                        continue
                    lower = name.lower()
                    known = lower.endswith(suffixes)
                    if not known and (
                        others is None or lower.endswith(skip_suffixes) or name.startswith("~$")
                    ):
                        continue
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    size = entry.stat(follow_symlinks=False).st_size
                except OSError:
                    continue
                rel = Path(entry.path).relative_to(base).as_posix()
                if known:
                    found.append((rel, size))
                else:
                    others.append((rel, size))
    return found, truncated


UNKNOWN = "*"

# --------------------------------------------------------------------------
# 读不动 / 解析不了的分类（统一实施包 U03，ADR 0057；FO-016 / FO-017 / FO12）。
#
# 以前 `analyze_script()` 对 IO 错误、解码错误、语法错误与「真的不是绘图脚本」一律回
# None，`script_inventory` 只能再猜一次（`probe_entry_candidates` 也回 None 才叫
# unparseable）；而「宿主 AST 不认识的合法语法」（应用是 3.13、项目 venv 是 3.14 的
# t-string）被当成语法错误，脚本从草稿里消失。现在三件事分开：
#
# * 读源码走 `read_source()`：按 PEP 263 的 coding 声明 / BOM 解码（`tokenize.detect_encoding`
#   是 CPython 自己用的那份判据），解不出的是 `decode_error`，读不到的是 `io_error`；
# * 解析走 `parse_source()`：宿主 `ast.parse` 失败是 `syntax_error`，带行号与宿主版本；
# * 宿主判语法错误而**项目的解释器**是另一个版本时，同一份分析在目标解释器里再跑一遍
#   （`analyze_in_interpreter`：`python -I -c …` 装载本文件做**静态**分析，不 import
#   用户脚本、不执行）；它解析得了就按它的结果算（`parser == "target"`），解析不了才是
#   确认的语法错误。目标解释器由调用方给（`pool.resolve_worker_python` 的决策），本模块
#   不挑解释器。
# --------------------------------------------------------------------------
PROBLEM_IO = "io_error"
PROBLEM_DECODE = "decode_error"
PROBLEM_SYNTAX = "syntax_error"
PROBLEMS = (PROBLEM_IO, PROBLEM_DECODE, PROBLEM_SYNTAX)

PARSER_HOST = "host"
PARSER_TARGET = "target"

#: 目标解释器里跑分析的超时（秒）：冷启动一个解释器 + 解析一个文件，几秒足够；
#: 超时按「目标解析器不可用」处理（问题仍是宿主报的那个语法错误，`parser_error` 记原因）。
TARGET_PARSE_TIMEOUT_S = 30.0
#: 目标解释器静态分析子进程的解释器参数（`analyze_in_interpreter` 与看护用例共用）。
#: `-B`：这个一次性进程执行的是安装目录里的引擎源码（`from tavotto.engine import discover`），
#: 字节码不许写回那里（macOS 上会破坏 .app 的代码签名，QA REL-01-B1）；它不跑用户代码，
#: 关掉整个进程的字节码写入没有代价。
TARGET_PARSE_ARGS: tuple[str, ...] = ("-I", "-B")

#: 目标解析结果缓存：(目标解释器, 脚本路径, 项目根, 文件内容 sha1) → 结果。刷新会反复扫
#: 同一批文件，每次都起一个解释器是分钟级的代价；文件内容 / 位置变了键就变。
_target_cache: dict[tuple[str, str], dict] = {}
_target_lock = threading.Lock()


def host_parser_version() -> str:
    return platform.python_version()


def read_source(path: Path) -> tuple[str | None, dict | None]:
    """读源码 → `(文本, None)` 或 `(None, problem)`。按 PEP 263 声明 / BOM 解码。"""
    try:
        data = path.read_bytes()
    except OSError as exc:
        return None, {"kind": PROBLEM_IO, "detail": str(exc)[:200]}
    try:
        encoding, _ = tokenize.detect_encoding(io.BytesIO(data).readline)
    except SyntaxError as exc:  # coding 声明本身不合法 / 与 BOM 冲突
        return None, {"kind": PROBLEM_DECODE, "detail": str(exc)[:200], "encoding": None}
    try:
        text = data.decode(encoding)
    except (UnicodeDecodeError, LookupError) as exc:
        return None, {"kind": PROBLEM_DECODE, "detail": str(exc)[:200], "encoding": encoding}
    return text, None


def parse_source(text: str) -> tuple[ast.Module | None, dict | None]:
    """宿主 `ast.parse` → `(tree, None)` 或 `(None, problem)`（带行号与宿主版本）。"""
    try:
        return ast.parse(text), None
    except SyntaxError as exc:
        return None, {
            "kind": PROBLEM_SYNTAX,
            "detail": (exc.msg or "")[:200],
            "lineno": exc.lineno,
            "parser": PARSER_HOST,
            "parser_version": host_parser_version(),
        }
    except ValueError as exc:  # 源码里有 null 字节之类
        return None, {
            "kind": PROBLEM_SYNTAX,
            "detail": str(exc)[:200],
            "lineno": None,
            "parser": PARSER_HOST,
            "parser_version": host_parser_version(),
        }


def _same_interpreter(a: str | None, b: str) -> bool:
    if not a:
        return False
    try:
        return os.path.realpath(a) == os.path.realpath(b)
    except (OSError, ValueError):
        return a == b


#: 在目标解释器里跑的引导代码：把 engine 目录以 `tavotto.engine` 的名字装成命名空间包
#: （相对 import 才解析得到 `atomicio` / `figcapture` / `registry`），再调用本模块的
#: `inspect_script`——**同一份 stem / entry 算法**，不是第二个解析器。`-I` 隔离：不读
#: 用户 site、不读 cwd。绝不 import 用户脚本。
_TARGET_SRC = r"""
import json, sys, types
engine_dir, script, root = sys.argv[1], sys.argv[2], sys.argv[3]
pkg = types.ModuleType("tavotto"); pkg.__path__ = []
eng = types.ModuleType("tavotto.engine"); eng.__path__ = [engine_dir]
sys.modules["tavotto"] = pkg; sys.modules["tavotto.engine"] = eng
from tavotto.engine import discover
out = discover.inspect_script(discover.Path(script), discover.Path(root), target_python=None)
out["parser_version"] = discover.host_parser_version()
sys.stdout.write(json.dumps(out, ensure_ascii=False))
"""


def analyze_in_interpreter(python: str, path: Path, figures_dir: Path) -> dict:
    """在**目标解释器**里跑一遍同一份静态分析（只解析，不执行用户脚本）。

    回 `inspect_script()` 同形的结构（`info` / `problem`），外加 `parser_version`；
    目标解析器自己起不来 / 超时 / 输出不合形状时回 `{"error": …}`——那不是脚本的问题，
    调用方保留宿主的判断并把 `parser_error` 记进 problem。
    """
    # 读的是钉在项目根之内的那一条 realpath（`..` / 指到项目外的软链接在这里现出原形），
    # 不拿调用方的原串重拼——判过与用判过的那一个是两件事（CodeQL #146）。
    real = projectenv.contained_path(figures_dir, path)
    if real is None:
        return {"error": "脚本不在项目目录之内"}
    path = Path(real)
    try:
        digest = hashlib.sha1(path.read_bytes()).hexdigest()
    except OSError as exc:
        return {"error": f"read: {exc}"[:200]}
    # 键里除了解释器与文件内容，还得有**路径与项目根**：`_Analyzer` 拿 `path.name` 还原
    # `Path(__file__)` 自命名的输出，`_resolve` 拿 `figures_dir` 下的产物对 `*`——两个内容
    # 相同的 `alpha.py` / `beta.py` 只按内容缓存会让后者报出前者的 stem（Codex #454 P2）。
    key = (
        os.path.normcase(os.path.abspath(python)),
        os.path.normcase(os.path.abspath(str(path))),
        os.path.normcase(os.path.abspath(str(figures_dir))),
        digest,
    )
    with _target_lock:
        cached = _target_cache.get(key)
    if cached is not None:
        return cached
    engine_dir = str(Path(__file__).resolve().parent)
    try:
        proc = subprocess.run(
            [
                python,
                *TARGET_PARSE_ARGS,
                "-c",
                _TARGET_SRC,
                engine_dir,
                str(path),
                str(figures_dir),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=TARGET_PARSE_TIMEOUT_S,
            stdin=subprocess.DEVNULL,
            # GUI 拥有的隐藏子进程（与 `projectenv.probe_environment` 同一类）
            creationflags=runtime.CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"error": f"spawn: {exc}"[:200]}
    if proc.returncode != 0:
        return {"error": (proc.stderr or "").strip()[-300:] or f"exit {proc.returncode}"}
    try:
        out = json.loads(proc.stdout.strip() or "{}")
    except ValueError:
        return {"error": "目标解析器的输出不是 JSON"}
    if not isinstance(out, dict) or "info" not in out or "problem" not in out:
        return {"error": "目标解析器的输出不合形状"}
    with _target_lock:
        _target_cache[key] = out
    return out


def reset_target_cache() -> None:
    with _target_lock:
        _target_cache.clear()


# --------------------------------------------------------------------------
# 路径字符串的小工具：抽象求值的结果统一是「以 / 分隔、可能含 * 的路径串」，
# 真正关心的只有最后一段（basename）——目录求不出来完全无所谓。
# --------------------------------------------------------------------------
def _norm(s: str) -> str:
    return s.replace("\\", "/")


def _join(left: str, right: str) -> str:
    """路径拼接。右侧绝对则整体替换（与 pathlib 的 `/` 语义一致）。"""
    right = _norm(right)
    if right.startswith("/") or (len(right) > 1 and right[1] == ":"):
        return right
    left = _norm(left).rstrip("/")
    return f"{left}/{right}" if left else right


def _basename(s: str) -> str:
    return _norm(s).rsplit("/", 1)[-1]


def _parent(s: str) -> str:
    s = _norm(s).rstrip("/")
    return s.rsplit("/", 1)[0] if "/" in s else ""


def _strip_ext(s: str) -> str:
    """只剥图片/PDF 扩展名——stem 之外的点（Fig1.v2）必须原样留着。"""
    low = s.lower()
    for ext in OUT_EXTS:
        if low.endswith(ext):
            return s[: -len(ext)]
    return s


def _split_suffix(s: str) -> tuple[str, str]:
    """pathlib 语义的 (无后缀部分, 后缀)——with_suffix/.stem 用，剥任意后缀。"""
    leaf = _basename(s)
    dot = leaf.rfind(".")
    if dot <= 0:
        return s, ""
    return s[: len(s) - (len(leaf) - dot)], leaf[dot:]


def _squeeze(s: str) -> str:
    """连续通配符压成一个，避免 `Fig_**_a` 这种匹配不上磁盘产物的模式。"""
    while "**" in s:
        s = s.replace("**", "*")
    return s


def _const_str(node: ast.expr) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _const_seq(node: ast.expr) -> list[str] | None:
    """字面量字符串序列（for 循环常量展开用）。"""
    if not isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return None
    out = []
    for el in node.elts:
        s = _const_str(el)
        if s is None:
            return None
        out.append(s)
    return out


def _func_name(node: ast.expr) -> str:
    """调用目标的「最后一段」名字：a.b.save → save；save → save。"""
    if isinstance(node, ast.Attribute):
        return node.attr
    return getattr(node, "id", "") or ""


# --------------------------------------------------------------------------
# 抽象求值器
# --------------------------------------------------------------------------
class _Analyzer:
    """单个脚本的抽象求值：从入口出发走语句，遇到存图调用就抽文件名模式。

    环境 env 是 {名字: 路径串}；解不出的名字直接不在环境里（区别于「解得出
    但内容未知」——后者是 `*`）。这个区分很重要：`save(fig, some_object)` 里
    的 `some_object` 不是路径，不该产出一个 `*` 模式去污染报告。
    """

    def __init__(self, tree: ast.Module, script_name: str):
        self.tree = tree
        self.script_name = script_name
        self.funcs: dict[str, ast.FunctionDef] = {
            n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        self.patterns: set[str] = set()
        self.sites: set[tuple[int, int]] = set()  # 走到过的存图调用位置
        self.module_env: dict[str, str] = {}
        self.seqs: dict[str, list[str]] = {}
        # 三元表达式另一分支的收集器：只在存图实参求值期间是个列表（_save_arg
        # 开、用完即关），其余时刻是 None——value() 在别的语境里也会被调用
        # （每条赋值、每次实参绑定），那些语境下的另一分支不是产物。
        self._alt_sink: list[str] | None = None

    # ---------------- 表达式 ----------------
    def value(self, node: ast.expr, env: dict[str, str]) -> str | None:
        if isinstance(node, ast.Constant):
            return node.value if isinstance(node.value, str) else None
        if isinstance(node, ast.Name):
            return env.get(node.id)
        if isinstance(node, ast.JoinedStr):
            parts = []
            for v in node.values:
                if isinstance(v, ast.Constant):
                    parts.append(str(v.value))
                elif isinstance(v, ast.FormattedValue):
                    inner = self.value(v.value, env)
                    # 带格式说明（:0.2f / :03d）的插值即使拿到值也未必等于
                    # 最终文本，一律降级成通配符
                    parts.append(inner if inner is not None and not v.format_spec else UNKNOWN)
                else:
                    parts.append(UNKNOWN)
            return _squeeze("".join(parts))
        if isinstance(node, ast.BinOp):
            return self._binop(node, env)
        if isinstance(node, ast.Attribute):
            return self._attribute(node, env)
        if isinstance(node, ast.Call):
            return self._call_value(node, env)
        if isinstance(node, ast.IfExp):
            # 两个分支都可能发生：能求出的那个先用。另一分支**只在存图实参的
            # 求值里**才算产物（经 _alt_sink 交给 _save_arg 登记）——这里曾经
            # 无条件 _record_pattern(b)，而 value() 被每条赋值语句调用，于是
            # 任何与存图无关的三元字符串（numpy 的 dtype = "<f4" if … else
            # "<f8"、label、格式串）都会把 else 分支污染进注册表（issue #88）。
            a = self.value(node.body, env)
            b = self.value(node.orelse, env)
            if self._alt_sink is not None and a is not None and b is not None and a != b:
                self._alt_sink.append(b)
            return a if a is not None else b
        return None

    def _binop(self, node: ast.BinOp, env: dict[str, str]) -> str | None:
        if isinstance(node.op, ast.Div):
            # Path 除法：右侧必须解得出，左侧（目录）解不出无所谓
            right = self.value(node.right, env)
            if right is None:
                return None
            left = self.value(node.left, env)
            return _join(left or "", right)
        if isinstance(node.op, ast.Add):
            left, right = self.value(node.left, env), self.value(node.right, env)
            if left is None or right is None:
                return None
            return _squeeze(left + right)
        if isinstance(node.op, ast.Mod):
            # "Fig_%s.pdf" % name —— 求得出的操作数按序代入，其余变通配符
            left = self.value(node.left, env)
            if left is None:
                return None
            operands = node.right.elts if isinstance(node.right, ast.Tuple) else [node.right]
            vals = [self.value(o, env) for o in operands]
            it = iter(vals)

            def _sub(m: re.Match[str]) -> str:
                if m.group(0) == "%%":
                    return "%"
                val = next(it, None)
                # %s 之外的转换（%d/%.2f）即使拿到值也未必等于最终文本
                return val if val is not None and m.group(0).endswith("s") else UNKNOWN

            return _squeeze(re.sub(r"%%|%[-+ #0]*[\d.*]*[hlL]?[a-zA-Z]", _sub, left))
        return None

    def _attribute(self, node: ast.Attribute, env: dict[str, str]) -> str | None:
        if node.attr in ("parent", "stem", "name", "resolve", "absolute"):
            base = self.value(node.value, env)
            if base is None:
                return None
            if node.attr == "parent":
                return _parent(base)
            if node.attr == "stem":
                return _split_suffix(_basename(base))[0]
            if node.attr == "name":
                return _basename(base)
            return base
        return None

    def _call_value(self, node: ast.Call, env: dict[str, str]) -> str | None:
        name = _func_name(node.func)
        args = node.args

        if name in ("Path", "PurePath", "PosixPath", "WindowsPath"):
            vals = [self.value(a, env) for a in args]
            if not vals or vals[0] is None:
                return None
            out = vals[0]
            for v in vals[1:]:
                if v is None:
                    return None
                out = _join(out, v)
            return out
        if name in (
            "str",
            "fspath",
            "abspath",
            "realpath",
            "normpath",
            "expanduser",
            "resolve",
            "absolute",
        ):
            return self.value(args[0], env) if args else None
        if name == "join":  # os.path.join(a, b, ...)
            vals = [self.value(a, env) for a in args]
            if not vals or any(v is None for v in vals):
                return None
            out = vals[0]
            for v in vals[1:]:
                out = _join(out, v)  # type: ignore[arg-type]
            return out
        if name == "joinpath":
            base = (
                self.value(node.func.value, env) if isinstance(node.func, ast.Attribute) else None
            )
            vals = [self.value(a, env) for a in args]
            if any(v is None for v in vals):
                return None
            out = base or ""
            for v in vals:
                out = _join(out, v)  # type: ignore[arg-type]
            return out
        if name in ("with_suffix", "with_name", "with_stem"):
            if not isinstance(node.func, ast.Attribute) or not args:
                return None
            base = self.value(node.func.value, env)
            arg = self.value(args[0], env)
            if base is None or arg is None:
                return None
            if name == "with_suffix":
                return _split_suffix(base)[0] + arg
            if name == "with_name":
                return _join(_parent(base), arg)
            return _join(_parent(base), arg + _split_suffix(base)[1])
        if name == "format":
            if not isinstance(node.func, ast.Attribute):
                return None
            base = self.value(node.func.value, env)
            if base is None:
                return None
            return self._apply_format(base, node, env)
        if name == "replace":
            if not isinstance(node.func, ast.Attribute) or len(args) < 2:
                return None
            base = self.value(node.func.value, env)
            old, new = self.value(args[0], env), self.value(args[1], env)
            if base is None or old is None or new is None:
                return None
            return _squeeze(base.replace(old, new))
        return None

    def _apply_format(self, tpl: str, node: ast.Call, env: dict[str, str]) -> str:
        """ "Fig_{}.pdf".format(x) —— 求得出的实参代入，求不出的变通配符。"""
        pos = [self.value(a, env) for a in node.args]
        kw = {k.arg: self.value(k.value, env) for k in node.keywords if k.arg}
        out, i, buf = [], 0, ""
        depth = 0
        for ch in tpl:
            if ch == "{":
                depth += 1
                if depth == 1:
                    buf = ""
                    continue
            if ch == "}" and depth:
                depth -= 1
                if depth == 0:
                    key = buf.split("!")[0].split(":")[0].strip()
                    if key.isdigit():
                        val = pos[int(key)] if int(key) < len(pos) else None
                    elif key:
                        val = kw.get(key)
                    else:
                        val = pos[i] if i < len(pos) else None
                        i += 1
                    out.append(val if val is not None and ":" not in buf else UNKNOWN)
                    continue
            if depth:
                buf += ch
            else:
                out.append(ch)
        return _squeeze("".join(out))

    # ---------------- 语句 ----------------
    def _record_pattern(self, raw: str | None) -> None:
        if raw is None:
            return
        s = _strip_ext(_basename(raw)).strip()
        if not s or s.startswith(UNKNOWN):  # 开头即变量：无从定位
            return
        self.patterns.add(_squeeze(s))

    def _save_call(self, node: ast.Call, env: dict[str, str]) -> None:
        self.sites.add((node.lineno, node.col_offset))
        for arg in node.args:
            self._record_pattern(self._save_arg(arg, env))
        for kw in node.keywords:
            if kw.arg in SAVE_KWARGS:
                self._record_pattern(self._save_arg(kw.value, env))

    def _save_arg(self, node: ast.expr, env: dict[str, str]) -> str | None:
        """存图实参的求值：`savefig("a.pdf" if final else "b.pdf")` 两个分支
        都是真实产物，else 分支也一并登记。收集范围只有这一个语境——先赋给
        变量再传进来的三元只登记取值分支（另一分支交给试运行探测），换来的
        是赋值语句里的三元字符串绝不污染注册表。"""
        prev, self._alt_sink = self._alt_sink, []
        try:
            val = self.value(node, env)
            for alt in self._alt_sink:
                self._record_pattern(alt)
        finally:
            self._alt_sink = prev
        return val

    def _visit_call(
        self, node: ast.Call, env: dict[str, str], depth: int, stack: tuple[str, ...]
    ) -> None:
        name = _func_name(node.func)
        if name in SAVE_FUNCS:
            self._save_call(node, env)
            return
        # 用户自己的包装函数：把实参绑到形参上走进去（save_panel(fig, "Fig1")）
        fn = self.funcs.get(name) if isinstance(node.func, ast.Name) else None
        if fn is None or depth >= MAX_CALL_DEPTH or name in stack:
            return
        self.walk(fn.body, self._bind(fn, node, env), depth + 1, stack + (name,))

    def _bind(self, fn: ast.FunctionDef, call: ast.Call, env: dict[str, str]) -> dict[str, str]:
        """实参 → 形参环境（模块常量打底；解不出的形参就是「不在环境里」）。"""
        inner = dict(self.module_env)
        params = [a.arg for a in fn.args.args]
        for i, arg in enumerate(call.args):
            if i < len(params):
                val = self.value(arg, env)
                if val is not None:
                    inner[params[i]] = val
        for kw in call.keywords:
            if kw.arg:
                val = self.value(kw.value, env)
                if val is not None:
                    inner[kw.arg] = val
        # 有默认值的形参：调用方没传就用默认值
        defaults = fn.args.defaults
        for param, default in zip(params[len(params) - len(defaults) :], defaults):
            if param not in inner:
                val = self.value(default, env)
                if val is not None:
                    inner[param] = val
        return inner

    def walk(
        self,
        stmts: list[ast.stmt],
        env: dict[str, str],
        depth: int = 0,
        stack: tuple[str, ...] = (),
    ) -> None:
        """按语句结构走：复合语句显式下钻，简单语句整棵扫 Call。"""
        for st in stmts:
            if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue  # 定义不等于执行，被调用时才走
            if isinstance(st, ast.Assign):
                self._assign(st, env)
                self._scan_exprs([st.value], env, depth, stack)
                continue
            if isinstance(st, ast.AnnAssign) and st.value is not None:
                if isinstance(st.target, ast.Name):
                    val = self.value(st.value, env)
                    if val is not None:
                        env[st.target.id] = val
                self._scan_exprs([st.value], env, depth, stack)
                continue
            if isinstance(st, ast.For):
                self._for(st, env, depth, stack)
                continue
            if isinstance(st, (ast.If, ast.While)):
                self._scan_exprs([st.test], env, depth, stack)
                self.walk(st.body, dict(env), depth, stack)
                self.walk(st.orelse, dict(env), depth, stack)
                continue
            if isinstance(st, (ast.With, ast.AsyncWith)):
                self._scan_exprs([i.context_expr for i in st.items], env, depth, stack)
                self.walk(st.body, env, depth, stack)
                continue
            if isinstance(st, ast.Try):
                for block in (st.body, st.orelse, st.finalbody):
                    self.walk(block, dict(env), depth, stack)
                for handler in st.handlers:
                    self.walk(handler.body, dict(env), depth, stack)
                continue
            self._scan_exprs([st], env, depth, stack)

    def _assign(self, st: ast.Assign, env: dict[str, str]) -> None:
        val = self.value(st.value, env)
        seq = _const_seq(st.value)
        for target in st.targets:
            if not isinstance(target, ast.Name):
                continue
            if seq is not None:
                self.seqs[target.id] = seq
            if val is not None:
                env[target.id] = val
            else:
                env.pop(target.id, None)  # 重新赋成未知值，旧绑定必须失效

    def _for(self, st: ast.For, env: dict[str, str], depth: int, stack: tuple[str, ...]) -> None:
        """常量序列的 for 循环展开：`for k in ("a","b")` 每个取值各走一遍。"""
        self._scan_exprs([st.iter], env, depth, stack)
        seq = _const_seq(st.iter)
        if seq is None and isinstance(st.iter, ast.Name):
            seq = self.seqs.get(st.iter.id)
        if seq is not None and isinstance(st.target, ast.Name) and len(seq) <= 32:
            for item in seq:
                inner = dict(env)
                inner[st.target.id] = item
                self.walk(st.body, inner, depth, stack)
        else:
            inner = dict(env)
            for name in _target_names(st.target):
                inner.pop(name, None)  # 循环变量取值未知
            self.walk(st.body, inner, depth, stack)
        self.walk(st.orelse, dict(env), depth, stack)

    def _scan_exprs(
        self, nodes: list[ast.AST], env: dict[str, str], depth: int, stack: tuple[str, ...]
    ) -> None:
        for node in nodes:
            for sub in ast.walk(node):
                if isinstance(sub, ast.Call):
                    self._visit_call(sub, env, depth, stack)

    # ---------------- 入口 ----------------
    def run(self, entry: str) -> None:
        self.module_env = {"__file__": self.script_name}
        # 模块级常量（OUT = Path(__file__).parent / "panels" 这类）
        self.walk(
            [s for s in self.tree.body if isinstance(s, (ast.Assign, ast.AnnAssign))],
            self.module_env,
        )
        if entry == "__main__":
            self.walk(self.tree.body, dict(self.module_env))
        else:
            fn = self.funcs.get(entry)
            if fn is not None:
                self.walk(fn.body, dict(self.module_env), 1, (entry,))
        if not self.sites:
            # 入口走不到存图（脚本在 import 期出图、或入口判断失手）：
            # 全模块兜底扫一遍，宁可宽松也不要交白卷
            self.walk(self.tree.body, dict(self.module_env))
            for fn in self.funcs.values():
                self.walk(fn.body, dict(self.module_env), 1, (fn.name,))


def _target_names(node: ast.expr) -> list[str]:
    if isinstance(node, ast.Name):
        return [node.id]
    if isinstance(node, (ast.Tuple, ast.List)):
        return [n for el in node.elts for n in _target_names(el)]
    return []


# --------------------------------------------------------------------------
# 入口方言识别
# --------------------------------------------------------------------------
def _reaches_calls(
    fn: ast.FunctionDef,
    funcs: dict[str, ast.FunctionDef],
    call_names: set[str],
    seen: frozenset[str] = frozenset(),
) -> bool:
    """函数体（含它调用的本模块函数）里是否存在 `call_names` 里的调用。"""
    if fn.name in seen or len(seen) > MAX_CALL_DEPTH:
        return False
    seen = seen | {fn.name}
    for node in ast.walk(fn):
        if not isinstance(node, ast.Call):
            continue
        name = _func_name(node.func)
        if name in call_names:
            return True
        sub = funcs.get(name)
        if sub is not None and _reaches_calls(sub, funcs, call_names, seen):
            return True
    return False


def _reaches_save(fn: ast.FunctionDef, funcs: dict[str, ast.FunctionDef]) -> bool:
    """函数体（含它调用的本模块函数）里是否存在存图调用。

    静态起草的口径（`_entry_of` 第三档）只认它——PLOT_FUNCS 那张宽表只属于
    试运行候选，别把两个判据混起来。
    """
    return _reaches_calls(fn, funcs, SAVE_FUNCS)


def _has_inline_main(tree: ast.Module) -> bool:
    for node in tree.body:
        if (
            isinstance(node, ast.If)
            and isinstance(node.test, ast.Compare)
            and isinstance(node.test.left, ast.Name)
            and node.test.left.id == "__name__"
        ):
            return True
    return False


def _is_main_guard(node: ast.stmt) -> bool:
    """顶层的 `if __name__ == "__main__":`（两边可对调）。别的 `__name__` 比较不算——判不出就不改入口。"""
    if not isinstance(node, ast.If) or not isinstance(node.test, ast.Compare):
        return False
    test = node.test
    if len(test.ops) != 1 or not isinstance(test.ops[0], ast.Eq):
        return False
    sides = (test.left, test.comparators[0])

    def is_name(n: ast.expr) -> bool:
        return isinstance(n, ast.Name) and n.id == "__name__"

    def is_main(n: ast.expr) -> bool:
        return isinstance(n, ast.Constant) and n.value == "__main__"

    return (is_name(sides[0]) and is_main(sides[1])) or (is_main(sides[0]) and is_name(sides[1]))


def _is_bare_call(node: ast.expr, name: str) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == name
        and not node.args
        and not node.keywords
    )


#: 守卫里与「调入口函数」等价的收尾：`plt.show()` 在 Tavotto 里被拦截，不改图
_GUARD_NEUTRAL_CALLS = frozenset({"show"})
#: `sys.exit(main())` / `exit(main())` / `raise SystemExit(main())`：退出码不影响出图
_GUARD_EXIT_CALLS = frozenset({"exit", "SystemExit"})


def _guard_stmt_kind(stmt: ast.stmt, entry: str) -> str | None:
    """守卫里一条语句：`"entry"`（调入口）/ `"neutral"`（不改图）/ None（别的事）。"""
    if isinstance(stmt, ast.Pass):
        return "neutral"
    value = stmt.exc if isinstance(stmt, ast.Raise) and stmt.cause is None else None
    if isinstance(stmt, ast.Expr):
        value = stmt.value
    if value is None or not isinstance(value, ast.Call):
        return None
    if _is_bare_call(value, entry):
        return "entry"
    if _func_name(value.func) in _GUARD_NEUTRAL_CALLS and not value.args and not value.keywords:
        return "neutral" if isinstance(stmt, ast.Expr) else None
    if (
        _func_name(value.func) in _GUARD_EXIT_CALLS
        and len(value.args) == 1
        and not value.keywords
        and _is_bare_call(value.args[0], entry)
    ):
        return "entry"
    return None


def guard_does_more_than(tree: ast.Module, entry: str) -> bool:
    """`if __name__ == "__main__":` 守卫里除了零参调用 `entry()` 还做了别的事？（cl-b941e8b82f）

    worker 用函数入口时是 `getattr(module, entry)()`，模块不以 `__main__` 名义执行，**守卫整段不跑**：
    守卫里 `main()` 之前的 `plt.style.use` / `rcParams` / 随机种子 / 全局赋值全丢，图静默按默认样式出。
    这时只有按 `__main__` 跑（Python 原生语义）才与 `python script.py` 一致。守卫只调一次 `entry()`
    （或 `sys.exit(entry())` / `raise SystemExit(entry())` / `plt.show()` / `pass`）时两种跑法结果相同，
    返回 False，入口保持函数名。没有守卫、或守卫写法认不出，也返回 False（判不出就不改）。
    静态起草（`_entry_of`）、试运行候选（`entry_candidates_of`）与登记入口的对照（`entryfresh.is_stale`）
    共用这一个判据。"""
    for node in tree.body:
        if not _is_main_guard(node):
            continue
        kinds = [_guard_stmt_kind(s, entry) for s in node.body]  # type: ignore[attr-defined]
        if node.orelse or None in kinds or kinds.count("entry") > 1:  # type: ignore[attr-defined]
            return True
    return False


def guard_calls(tree: ast.Module, entry: str) -> bool:
    """守卫里有没有调到 `entry`（任何写法、任何位置）——登记的入口被守卫包着，才谈得上「守卫多做了事」。"""
    for node in tree.body:
        if not _is_main_guard(node):
            continue
        for sub in ast.walk(node):
            if (
                isinstance(sub, ast.Call)
                and isinstance(sub.func, ast.Name)
                and sub.func.id == entry
            ):
                return True
    return False


def _callable_without_args(fn: ast.FunctionDef) -> bool:
    """能否零参调用（worker 就是 `getattr(module, entry)()` 直接调的）。"""
    a = fn.args
    positional = len(a.posonlyargs) + len(a.args) - len(a.defaults)
    kwonly_required = sum(1 for d in a.kw_defaults if d is None)
    return positional <= 0 and kwonly_required == 0


# 常见入口名先来，其余按定义顺序（越靠后越可能是「总装」函数）。
# `_entry_of` 第三档与 `probe_entry_candidates` 的自定义候选共用这一张表。
_ENTRY_RANK = {
    "plot": 0,
    "build": 1,
    "make": 2,
    "draw": 3,
    "run": 4,
    "figure": 5,
    "generate": 6,
    "all": 7,
}


def _entry_of(tree: ast.Module) -> str | None:
    """入口优先级：main > render > 其它无参且能走到存图的顶层函数 > __main__。

    第三档是为「按自己习惯命名入口」的图库准备的（plot() / build() /
    make_figures()）——worker 用 getattr(module, entry)() 调用，函数名本来就
    不必是 main。找不到任何函数时才退回内联脚本。

    选中的函数入口如果被 `if __name__ == "__main__":` 守卫包着、守卫里还做了别的事
    （`guard_does_more_than`），改按 `__main__` 跑：函数入口会跳过整段守卫。
    """
    picked = _function_entry_of(tree)
    if picked is not None and guard_does_more_than(tree, picked):
        return registry.INLINE_ENTRY
    if picked is not None:
        return picked
    return registry.INLINE_ENTRY if _has_inline_main(tree) else None


def _function_entry_of(tree: ast.Module) -> str | None:
    """`_entry_of` 的函数档（main > render > 其它无参且能走到存图的顶层函数），不看守卫。"""
    funcs = {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    for preferred in ("main", "render"):
        if preferred in funcs:
            return preferred
    candidates = [
        n for name, n in funcs.items() if _callable_without_args(n) and _reaches_save(n, funcs)
    ]
    if candidates:
        candidates.sort(key=lambda n: (_ENTRY_RANK.get(n.name, 99), n.lineno))
        return candidates[0].name
    return None


def _toplevel_reaches_plot(tree: ast.Module, funcs: dict[str, ast.FunctionDef]) -> bool:
    """模块**顶层**代码（不含函数/类定义体）是否够得着绘图调用。

    `runpy.run_path` 语义下「顶层直接执行」值不值得一试就看这个：裸写的
    show-only 脚本（`plt.plot(...); plt.show()`）在这里是 True，只有一堆
    def 的库模块是 False——对后者试 `__main__` 只会「跑通但没有 Figure」，
    白付一次 worker 冷启动。"""
    for st in tree.body:
        if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        for node in ast.walk(st):
            if not isinstance(node, ast.Call):
                continue
            name = _func_name(node.func)
            if name in PLOT_FUNCS:
                return True
            sub = funcs.get(name)
            if sub is not None and _reaches_calls(sub, funcs, PLOT_FUNCS):
                return True
    return False


def probe_entry_candidates(path: Path) -> list[str] | None:
    """试运行探测的**静态** entry 候选（不要求脚本有存图调用）。

    静态起草（`_entry_of`）只认走得到存图调用的入口——show-only 脚本因此
    在草稿里隐形，这是刻意的（起草进的是注册表）。但试运行是用户主动点的，
    候选宽一点只是多试几次，所以这里按 PLOT_FUNCS 的宽口径推断，顺序：

        main / render（零参可调才算——worker 是 `getattr(module, entry)()`
        直接调的，必填参数版本调了必炸，试它纯属浪费一次冷启动；本 Session
        刻意不做「自动构造必填参数」）
        → `__main__`（有 `if __name__` 守卫，或顶层代码够得着绘图时）
        → 自定义零参绘图函数（按 _ENTRY_RANK + 定义顺序，上限
          MAX_PROBE_CUSTOM_ENTRIES）
        → `__main__` 兜底（import 期出图这类非常规写法，保证至少一个候选）

    排第一的函数入口被一个多做了事的 `__main__` 守卫包着（`guard_does_more_than`）时，`__main__` 挪到最前。

    解析不了（语法错误 / 读不动）返回 None——调用方据此分类 unparseable，
    并退回盲试列表（运行期会给出真正的报错）。
    """
    text, problem = read_source(path)
    tree = parse_source(text)[0] if problem is None else None
    if tree is None:
        return None
    return entry_candidates_of(tree)


def entry_candidates_of(tree: ast.Module) -> list[str]:
    """`probe_entry_candidates()` 的树版本——目标解释器解析出来的树也走同一份算法。"""
    funcs = {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    out: list[str] = []
    for preferred in ("main", "render"):
        fn = funcs.get(preferred)
        if fn is not None and _callable_without_args(fn):
            out.append(preferred)
    if _has_inline_main(tree) or _toplevel_reaches_plot(tree, funcs):
        out.append("__main__")
    custom = [
        n
        for name, n in funcs.items()
        if name not in out and _callable_without_args(n) and _reaches_calls(n, funcs, PLOT_FUNCS)
    ]
    custom.sort(key=lambda n: (_ENTRY_RANK.get(n.name, 99), n.lineno))
    out.extend(n.name for n in custom[:MAX_PROBE_CUSTOM_ENTRIES])
    if "__main__" not in out:
        out.append("__main__")
    # 排在 `__main__` 前面的第一个函数入口会跳过守卫；守卫里多做了事就让 `__main__` 先试（与 `_entry_of` 同一判据）
    first = out[0]
    if first != "__main__" and guard_does_more_than(tree, first):
        out.remove("__main__")
        out.insert(0, "__main__")
    return out


#: `native_entry_of` 的三种答案：整份模块照 `python fig.py` 跑 / 跑完模块再调入口函数 / 原样运行够不到这个入口
NATIVE_RUN_MODULE = "module"
NATIVE_CALL_ENTRY = "call"
NATIVE_ENTRY_UNREACHABLE = "unreachable"


def native_entry_of(path: Path, entry: str | None) -> tuple[str, str | None]:
    """native（真实 Python）要怎样才跑得到登记的入口 `entry`（ADR 0127 修订 2026-11-18，TVD-YB4Q）。

    主语：**native 这一次进程**执行完会不会调用到 safe 当时调的那个入口。回 `(档, 要调的函数名或 None)`：

    * `module`：入口是 `__main__`、没有入口，或脚本有 `if __name__` 守卫 / 顶层代码自己就画图——整份模块照
      `python fig.py` 跑（原行为；守卫怎么调由用户的代码决定）；解析不了也是这一档（判不出就不改）。
    * `call`：入口是函数，脚本没有守卫、顶层代码也不画图（库式模块：只定义了 `geography()` / `cooling()`）——
      整份跑完什么都不会发生，跑完模块再调这个零参函数，与 safe worker `getattr(module, entry)()` 同一个语义。
    * `unreachable`：入口是函数，但当前源码里已没有这个零参顶层函数——native 跑完必然没有图，不该白跑一次。
    """
    if not entry or entry == registry.INLINE_ENTRY:
        return NATIVE_RUN_MODULE, None
    text, problem = read_source(path)
    tree = parse_source(text)[0] if problem is None else None
    if tree is None:
        return NATIVE_RUN_MODULE, None
    funcs = {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    if _has_inline_main(tree) or _toplevel_reaches_plot(tree, funcs):
        return NATIVE_RUN_MODULE, None
    if _toplevel_mentions(tree, entry):
        # 顶层代码提到了这个名字（`from helpers import main; main()`、`plot(load())`、`fire.Fire(plot)`）：
        # 整份跑可能就会调到它，静态判不出——原样跑整份模块，既不另调（免得跑两遍）也不拒绝
        return NATIVE_RUN_MODULE, None
    fn = funcs.get(entry)
    if isinstance(fn, ast.FunctionDef) and _callable_without_args(fn):
        return NATIVE_CALL_ENTRY, entry
    return NATIVE_ENTRY_UNREACHABLE, None


def _toplevel_mentions(tree: ast.Module, name: str) -> bool:
    """模块顶层代码（不含函数 / 类的函数体）里有没有提到 `name`：读取它、import 绑定它、赋值给它都算。"""
    for st in tree.body:
        if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef)):
            nodes = [*st.decorator_list, *st.args.defaults, *st.args.kw_defaults]
        elif isinstance(st, ast.ClassDef):
            nodes = [*st.decorator_list, *st.bases, *st.keywords]
        else:
            nodes = [st]
        for top in nodes:
            if top is None:
                continue
            for node in ast.walk(top):
                if isinstance(node, ast.Name) and node.id == name:
                    return True
                if isinstance(node, ast.alias) and (node.asname or node.name.split(".")[0]) == name:
                    return True
    return False


#: 「让 AI 整理数据」采用后落在 `<数据文件夹>/tavotto_figures/` 里的准备脚本（`ai_data_prepare._free_names`：`<stem>_prepare.py` / `<stem>_prepare_<n>.py`，
#: ADR 0215）。它是**模型写的代码**、不是图：只在用户明确运行时才执行，所以静态起草（`iter_scripts`）一律不收、清单里标 infrastructure。
#: 只认 `tavotto_figures/` 之下——用户自己别处叫 `*_prepare.py` 的画图脚本不受影响。目录名 ↔ `ai_data_task.FIGURES_DIR`
_PREPARE_DIR = "tavotto_figures"
_PREPARE_NAME = re.compile(r"[A-Za-z0-9_-]+_prepare(?:_[0-9]+)?\.py")


def is_prepare_script(path: Path) -> bool:
    return path.parent.name == _PREPARE_DIR and _PREPARE_NAME.fullmatch(path.name) is not None


def is_infrastructure_name(name: str) -> bool:
    """按文件名判「基础设施脚本」（测试/工具/样式模块）——SKIP 两张表的
    唯一消费口。静态起草直接跳过它们；脚本清单列出但标注 infrastructure。"""
    return name.startswith(SKIP_PREFIXES) or name.endswith(SKIP_SUFFIXES)


# --------------------------------------------------------------------------
# 扫描
# --------------------------------------------------------------------------
def _children(d: Path, budget: scanbudget.Budget | None) -> list[Path]:
    """目录的直接子项（排好序）。带预算时逐项 scandir 并当场记账；Path.iterdir 在一些受支持的
    Python 版本里先 listdir 整个目录，事后截断仍会无界读取。只给已经读进预算的子项排序，时间与
    取消也在读取期间检查。不带预算与改造前逐字相同。"""
    if budget is None:
        return sorted(d.iterdir())
    if budget.stop_reason() is not None:
        return []
    out: list[Path] = []
    with os.scandir(d) as entries:
        for entry in entries:
            if not budget.charge_entry():
                break
            out.append(d / entry.name)
    return sorted(out)


def _iter_py(
    figures_dir: Path,
    *,
    include_infrastructure: bool,
    strict: bool = False,
    budget: scanbudget.Budget | None = None,
    suffixes: tuple[str, ...] = (".py",),
) -> list[Path]:
    """图库里的 .py（`suffixes` 另给时是别的后缀，见 `iter_foreign_scripts`）：递归但剪枝（隐藏目录、虚拟环境、缓存一律不下探）。

    只扫顶层曾经是个隐性假设——把面板脚本放 panels/ 子目录的图库（论文的
    supporting_information 就是）会被整目录漏掉。

    walk 规则（PRUNE_DIRS / MAX_DEPTH / 隐藏项跳过）只有这一个实现，
    静态起草与「列给用户挑」的清单是它的两个视图——差别只在要不要把
    基础设施脚本（`is_infrastructure_name`）也列进来。

    `strict=True` 时**中途读不动就抛**，不返回半张表。给 watcher 用
    （`project_watch.take_snapshot`）：一张少了半棵子树的清单在 diff 里与
    「用户把这些文件删了」长得一模一样，照它行事会把一批 worker 作废、发一
    串假的 `assets.changed`。列给用户挑的那两个视图仍然宽容——网盘上一个读
    不动的子目录不该让整份脚本清单从界面上消失。

    `budget`（T02 导入即扫描）：给了就**有界且留痕**——目录项数 / 脚本数 / 时间 / 取消；符号链接目录
    **不跟进**（防环与越界，记 `symlinked_dir`）；读不动的目录、超限、层级太深都进账本而不是静默少给。
    不给则与改造前逐字相同（符号链接目录照旧会被下探，既有行为，不在这里改）。
    """
    out: list[Path] = []
    root = Path(figures_dir)

    def rel(p: Path) -> str:
        return rel_key(p, root)

    def walk(d: Path, depth: int) -> None:
        try:
            if budget is not None and d != root and scanbudget.is_redirect(d.lstat()):
                budget.note(scanbudget.ISSUE_SYMLINK_DIR, path=rel(d))
                return
            children = _children(d, budget)
        except OSError:
            if strict:
                raise
            if budget is not None:
                budget.note(scanbudget.ISSUE_UNREADABLE_DIR, path=rel(d) if d != root else ".")
            return
        for child in children:
            # Children are already charged, but classification/stat can also be slow.
            if budget is not None and budget.stop_reason() is not None:
                return
            if child.name.startswith("."):
                continue
            if budget is None:
                is_dir = child.is_dir()
            else:
                try:
                    metadata = child.lstat()
                except OSError:
                    if strict:
                        raise
                    budget.note(scanbudget.ISSUE_UNREADABLE_FILE, scope="entry", path=rel(child))
                    continue
                if scanbudget.is_redirect(metadata):
                    budget.note(scanbudget.ISSUE_SYMLINK_DIR, scope="entry", path=rel(child))
                    continue
                is_dir = stat.S_ISDIR(metadata.st_mode)
            if is_dir:
                if child.name in PRUNE_DIRS:
                    continue
                if depth < MAX_DEPTH:
                    walk(child, depth + 1)
                elif budget is not None:
                    # 设计内的静默剪枝：只记 note，「一个脚本都没找到」时才升级成 partial（projscan）
                    budget.note(
                        scanbudget.ISSUE_DEPTH, severity=scanbudget.SEVERITY_NOTE, path=rel(child)
                    )
                continue
            if child.suffix not in suffixes:
                continue
            if not include_infrastructure and (
                is_infrastructure_name(child.name) or is_prepare_script(child)
            ):
                continue
            if budget is not None:
                if len(out) >= budget.limits.max_scripts:
                    budget.note(scanbudget.ISSUE_SCRIPTS, scope="walk")
                    continue
                budget.scripts = len(out) + 1
            out.append(child)

    walk(root, 0)
    return out


def iter_scripts(figures_dir: Path) -> list[Path]:
    """自动静态起草的候选脚本（不含基础设施脚本）——起草口径的唯一出处。"""
    return _iter_py(Path(figures_dir), include_infrastructure=False)


#: 「生成可编辑版本」认的 R / MATLAB 后缀（区分大小写；与 `sourcelang.extension_hint` 同一份）
FOREIGN_SUFFIXES = (".R", ".r", ".m")


def iter_foreign_scripts(
    figures_dir: Path, *, budget: scanbudget.Budget | None = None
) -> list[Path]:
    """项目内 `.R` / `.r` / `.m` 文件（语言还没判：内容复核归 `sourcelang.detect`）。

    walk 规则就是 `_iter_py` 那一个实现（PRUNE_DIRS / MAX_DEPTH / 隐藏项），只是后缀换了；
    这些文件**不是** `iter_scripts` / `iter_all_scripts` 的成员——不进静态起草、注册表、运行环境探测。"""
    return _iter_py(
        Path(figures_dir), include_infrastructure=True, budget=budget, suffixes=FOREIGN_SUFFIXES
    )


#: Jupyter 笔记本后缀（区分大小写；↔ `notebookscript.SUFFIX`）
NOTEBOOK_SUFFIXES = (".ipynb",)


def iter_notebooks(figures_dir: Path) -> list[Path]:
    """项目内 `.ipynb`（ADR 0179）：walk 规则仍是 `_iter_py` 那一个实现（隐藏目录——含 `.ipynb_checkpoints`——、
    虚拟环境、缓存都不下探）。它们**不是** `iter_scripts` / `iter_all_scripts` 的成员，不进静态起草 / 注册表 / 探测。"""
    return _iter_py(Path(figures_dir), include_infrastructure=True, suffixes=NOTEBOOK_SUFFIXES)


def iter_all_scripts(
    figures_dir: Path, *, strict: bool = False, budget: scanbudget.Budget | None = None
) -> list[Path]:
    """项目内**全部**合理 .py（含基础设施脚本；被 prune 的目录仍然不列）。

    供「列给用户挑」的清单（probe.script_inventory）用：普通 .py 不该因为
    静态分析解不出产物就从产品里消失。

    `strict=True`：遍历中途读不动就抛 `OSError`（见 `_iter_py`）。
    `budget`：有界扫描用的预算 + 账本（见 `_iter_py`）。"""
    return _iter_py(Path(figures_dir), include_infrastructure=True, strict=strict, budget=budget)


def rel_key(path: Path, root: Path) -> str:
    """注册表里的脚本键：图库相对路径，统一 POSIX 分隔符（跨平台一致）。

    「项目相对路径怎么写」的唯一出处——脚本清单（probe.script_inventory）
    与注册表键必须是同一种写法，否则同一个脚本两处两个名字。
    """
    try:
        return PurePosixPath(path.relative_to(root).as_posix()).as_posix()
    except ValueError:
        return path.name


_rel_key = rel_key  # 旧名（模块内与既有调用方）


# Scoped seam: counting this output listing must not include unrelated watcher/script walks.
_output_scandir = os.scandir


@functools.lru_cache(maxsize=256)
def _output_matcher(pattern: str, windows: bool):
    """Use pathlib glob's basename semantics, including Windows Unicode IGNORECASE.

    `fnmatch.fnmatch` and older `PureWindowsPath.match` lowercase names instead; that loses matches
    such as dotless-i which pathlib's Windows glob selector accepts even on Python 3.10.
    """
    return re.compile(fnmatch.translate(pattern), re.IGNORECASE if windows else 0).fullmatch


class _OutputIndex:
    """One bounded, no-follow output listing shared by host-parsed scripts in a discovery report.

    A partial listing cannot establish all output claims: wildcard patterns stay unresolved while
    literal output names remain usable. The budget covers directory entries, time and cancellation;
    existing script pruning keeps virtual environments and tool output out of the search.
    Target-parser subprocesses use their own bounded listing rather than sharing process memory.
    """

    def __init__(self, root: Path, budget: scanbudget.Budget | None = None):
        self.root = root
        self._budget = budget
        self._windows = os.name == "nt"
        self.names: set[str] | None = None
        self.reason: str | None = None
        self._claims: list[tuple[dict, frozenset[str]]] = []

    @property
    def budget(self) -> scanbudget.Budget:
        # Lazy output work has its own deadline. Script enumeration / earlier AST work must not
        # consume it; a caller's explicit budget, however, keeps its original deadline and cancel.
        if self._budget is None:
            self._budget = scanbudget.Budget()
        return self._budget

    def track(self, info: dict, patterns: set[str]) -> None:
        if any("*" in pat for pat in patterns):
            self._claims.append((info, frozenset(patterns)))

    def finalize(self) -> None:
        # A later script can exhaust the shared matching deadline after an earlier one succeeded.
        # Finalize the whole report before conflict detection: retaining just the earlier owner's
        # wildcard claim would silently resolve a genuine conflict in its favor.
        if self.reason is None:
            return
        for info, patterns in self._claims:
            literals = sorted(pat for pat in patterns if "*" not in pat)
            wildcard = sorted(pat for pat in patterns if "*" in pat)
            info.update(
                stems=literals,
                unresolved=wildcard,
                unresolved_reasons=dict.fromkeys(wildcard, self.reason),
                dynamic_names=not literals,
            )

    def load(self) -> None:
        if self.names is not None:
            return
        self.names = set()
        pending = [(self.root, 0)]
        extensions = tuple(_output_matcher("*" + ext, self._windows) for ext in OUT_EXTS)
        while pending:
            if reason := self.budget.stop_reason():
                self.reason = reason
                return
            directory, depth = pending.pop()
            try:
                # Recheck before opening: a queued directory may have become a link.
                if directory != self.root and scanbudget.is_redirect(directory.lstat()):
                    continue
                with _output_scandir(directory) as entries:
                    for entry in entries:
                        if reason := self.budget.stop_reason():
                            self.reason = reason
                            return
                        if not self.budget.charge_entry():
                            self.reason = self.budget.stopped
                            return
                        if entry.name.startswith("."):
                            continue
                        metadata = entry.stat(follow_symlinks=False)
                        if scanbudget.is_redirect(metadata):
                            continue  # Neither follow project-external targets nor link cycles.
                        if stat.S_ISDIR(metadata.st_mode):
                            if entry.name in PRUNE_DIRS:
                                continue
                            if depth < self.budget.limits.max_asset_depth:
                                pending.append((Path(entry.path), depth + 1))
                            else:
                                self.reason = scanbudget.ISSUE_DEPTH
                        elif stat.S_ISREG(metadata.st_mode) and any(
                            matches(entry.name) for matches in extensions
                        ):
                            self.names.add(entry.name)
            except OSError:
                self.reason = scanbudget.ISSUE_UNREADABLE_DIR


def _resolve(
    patterns: set[str],
    figures_dir: Path,
    *,
    glob_disk: bool = True,
    output_index: _OutputIndex | None = None,
) -> tuple[set[str], list[str], dict[str, str]]:
    """Resolve output patterns with one bounded listing, retaining incomplete patterns and reasons.

    `glob_disk=False`: wildcard output names stay unresolved without touching disk (T02).
    A shared `output_index` lets `discover()` list each project directory at most once, regardless
    of the number of scripts, wildcard patterns or supported output extensions.
    """
    stems = {pat for pat in patterns if "*" not in pat}
    unresolved: list[str] = []
    reasons: dict[str, str] = {}
    wildcard = sorted(pat for pat in patterns if "*" in pat)
    if not wildcard:
        return stems, unresolved, reasons
    if not glob_disk:
        return stems, wildcard, reasons
    index = output_index or _OutputIndex(figures_dir)
    index.load()
    found_patterns: dict[str, set[str]] = {}
    for pat in wildcard:
        if index.reason:
            break
        found: set[str] = set()
        # Matching a large cached listing also observes time/cancellation without charging the
        # directory entries twice. Check even when the cached listing is empty.
        if reason := index.budget.stop_reason():
            index.reason = reason
            break
        matchers = tuple(_output_matcher(pat + ext, index._windows) for ext in OUT_EXTS)
        for i, name in enumerate(index.names or ()):
            if i % 64 == 0 and (reason := index.budget.stop_reason()):
                index.reason = reason
                break
            if any(matches(name) for matches in matchers):
                found.add(Path(name).stem)
        found_patterns[pat] = found
    if index.reason:
        return stems, wildcard, dict.fromkeys(wildcard, index.reason)
    for pat, found in found_patterns.items():
        if found:
            stems |= found
        else:
            unresolved.append(pat)
    return stems, unresolved, reasons


def analyze_script(
    path: Path, figures_dir: Path, *, target_python: str | None = None
) -> dict | None:
    """单个脚本 → 报告条目；不是绘图脚本（无入口 / 不存图）**或读不动 / 解析不了**返回 None。

    老接口（None 分不清两种情况）保留给只关心「有没有产图」的调用方；要分类的走
    `inspect_script()`。
    """
    return inspect_script(path, figures_dir, target_python=target_python)["info"]


def inspect_script(
    path: Path,
    figures_dir: Path,
    *,
    target_python: str | None = None,
    glob_disk: bool = True,
    output_index: _OutputIndex | None = None,
) -> dict:
    """单个脚本 → `{"info": 报告条目 | None, "problem": 问题 | None, "parser": …, "entry_candidates": …}`。

    * `info` 是 `analyze_script()` 的条目；不是绘图脚本时 None——那时 `problem` 也是 None
      （**确认非绘图**，与「解析不了」分开）；
    * `problem` 是 `PROBLEMS` 之一（io_error / decode_error / syntax_error）；
    * `parser` 是谁解析的：宿主、目标解释器（宿主判语法错误而目标解析得了）、或 None（没解析成）；
    * `entry_candidates` 是试运行的静态 entry 候选（解析得了才有，否则 None）。

    宿主 `ast.parse` 判语法错误、且给了**另一个**解释器时，在那个解释器里再跑一遍同一份
    分析（`analyze_in_interpreter`）：它解析得了就按它的结果算，脚本不从列表里消失（FO12）；
    它也解析不了才是确认的语法错误（problem 里同时记两边的版本）。

    读的永远是钉在 `figures_dir` 之内的 realpath：`..` 回溯、指到项目外的软链接都算
    `io_error`（脚本不在项目目录之内），不替调用方读项目外的文件（CodeQL #145）。

    `target_python` 不给（缺省）就**不会起任何解释器**：宿主判语法错误就是 `syntax_error`，
    `parser` 为 None（未核验，不是「确认不是脚本」）。导入即扫描（T02）永远走这一档。
    `glob_disk=False`：通配输出名不上磁盘比对（见 `_resolve`）。
    """
    real = projectenv.contained_path(figures_dir, path)
    if real is None:
        problem = {"kind": PROBLEM_IO, "detail": "脚本不在项目目录之内"}
        return {"info": None, "problem": problem, "parser": None, "entry_candidates": None}
    path = Path(real)
    text, problem = read_source(path)
    if problem is not None:
        return {"info": None, "problem": problem, "parser": None, "entry_candidates": None}
    tree, problem = parse_source(text or "")
    if tree is None:
        if target_python and not _same_interpreter(sys.executable, target_python):
            remote = analyze_in_interpreter(target_python, path, figures_dir)
            if "error" in remote:
                problem["parser_error"] = remote["error"]
            elif remote.get("problem") is None:
                # 目标解释器认这份语法：按它的分析算，脚本照常在库存里
                return {
                    "info": remote.get("info"),
                    "problem": None,
                    "parser": PARSER_TARGET,
                    "parser_version": remote.get("parser_version", ""),
                    "entry_candidates": remote.get("entry_candidates"),
                }
            else:
                problem["target"] = {
                    "parser_version": remote.get("parser_version", ""),
                    "detail": (remote.get("problem") or {}).get("detail", ""),
                    "lineno": (remote.get("problem") or {}).get("lineno"),
                }
        return {"info": None, "problem": problem, "parser": None, "entry_candidates": None}
    return {
        "info": _analyze_tree(
            tree, path, figures_dir, glob_disk=glob_disk, output_index=output_index
        ),
        "problem": None,
        "parser": PARSER_HOST,
        "entry_candidates": entry_candidates_of(tree),
    }


def _analyze_tree(
    tree: ast.Module,
    path: Path,
    figures_dir: Path,
    *,
    glob_disk: bool = True,
    output_index: _OutputIndex | None = None,
) -> dict | None:
    """解析好的树 → 报告条目；不是绘图脚本（无入口 / 不存图）返回 None。"""
    entry = _entry_of(tree)
    if entry is None:
        # 顶层直写、既没有函数也没有 `if __name__` 守卫——AI 生成的
        # matplotlib 脚本最常见的形态之一：
        #
        #     import matplotlib.pyplot as plt
        #     fig, ax = plt.subplots(); ax.bar(...); fig.savefig("x.pdf")
        #
        # 以前这里直接判「不是绘图脚本」，于是整个脚本对 Tavotto 隐形，
        # 而它跑起来与 `python figure.py` 一模一样。**先按内联脚本试**，
        # 底下那道 `if not an.sites` 仍然会把真正不产图的模块挡掉
        # （工具/样式模块照旧返回 None），所以这里放宽不会引入误报。
        entry = registry.INLINE_ENTRY
    an = _Analyzer(tree, path.name)
    an.run(entry)
    if not an.sites:
        return None  # 压根不产图（纯数据/工具模块）
    stems, unresolved, reasons = _resolve(
        an.patterns, figures_dir, glob_disk=glob_disk, output_index=output_index
    )
    info = {
        "entry": entry,
        "stems": sorted(stems),
        "unresolved": unresolved,
        **({"unresolved_reasons": reasons} if reasons else {}),
        # 在存图却一个 stem 都定位不到：文件名完全来自运行期数据。
        # 这种脚本进不了草稿，必须报出来（可用「试运行探测」登记）。
        "dynamic_names": not stems,
        "save_calls": len(an.sites),
    }
    if glob_disk and output_index is not None:
        output_index.track(info, an.patterns)
    return info


def claims_of(scripts: dict[str, dict]) -> dict[str, list[str]]:
    """报告的 scripts 表 → stem 被谁声称产出（脚本按报告顺序，未排序）。

    「谁认领了这个 stem」的**唯一**判据。`discover()` 拿它算冲突（长度 > 1），
    就绪度（`engine/readiness.py`）拿它算某张图的候选脚本——两处各写一遍
    循环的话，迟早出现「冲突面板说有两个候选、就绪度说只有一个」这种
    自相矛盾，而两句话都出自后端。
    """
    out: dict[str, list[str]] = {}
    for script, info in scripts.items():
        for s in info["stems"]:
            out.setdefault(s, []).append(script)
    return out


def discover(figures_dir: str | Path, *, target_python: str | None = None) -> dict:
    """扫描图库（含子目录）里的候选脚本，返回原始报告。

    `problems` 是读不动 / 解析不了的脚本（`rel → problem`），与「确认不是绘图脚本」
    分开——后者既不在 `scripts` 也不在 `problems`。`target_python` 给了就把宿主判
    语法错误的交给它再解析一遍（见 `inspect_script`）。
    """
    figures_dir = Path(figures_dir)
    scripts: dict[str, dict] = {}
    problems: dict[str, dict] = {}
    output_index = _OutputIndex(figures_dir)
    for p in iter_scripts(figures_dir):
        seen = inspect_script(
            p, figures_dir, target_python=target_python, output_index=output_index
        )
        rel = _rel_key(p, figures_dir)
        if seen["info"] is not None:
            scripts[rel] = seen["info"]
            if seen.get("parser") == PARSER_TARGET:
                scripts[rel]["parser"] = PARSER_TARGET
        elif seen["problem"] is not None:
            problems[rel] = seen["problem"]
    output_index.finalize()
    conflicts = {s: sorted(cs) for s, cs in claims_of(scripts).items() if len(cs) > 1}
    return {"scripts": scripts, "conflicts": conflicts, "problems": problems}


def build_draft(figures_dir: str | Path, *, target_python: str | None = None) -> tuple[dict, dict]:
    """报告 → 注册表草稿。冲突 stem 不分配给任何脚本，留给人工裁决。"""
    rep = discover(figures_dir, target_python=target_python)
    cfg: dict[str, dict] = {}
    for script, info in sorted(rep["scripts"].items()):
        stems = [s for s in info["stems"] if s not in rep["conflicts"]]
        if stems:
            cfg[script] = {"entry": info["entry"], "cost": "medium", "notes": "", "stems": stems}
            fingerprint = registry.script_fingerprint(figures_dir, script)
            if fingerprint:
                # 登记那一刻的内容指纹（ADR 0211 第一期 6）：脚本挪走后在项目里找字节相同的那一份
                cfg[script][registry.FINGERPRINT_KEY] = fingerprint
    return {"version": 1, "scripts": cfg}, rep


def write_config(
    figures_dir: str | Path,
    cfg: dict,
    *,
    static_discovery: bool = False,
    create_only: bool = False,
    on_written: Callable[[str], None] | None = None,
) -> Path:
    """注册表落盘 —— 走 `engine/atomicio`（ADR 0023 的唯一写入实现）。

    直写会在进程被杀的那一刻把 `tavotto_registry.json` 截断成非法 JSON——桌面壳
    强退、OOM、断电，Windows 上杀毒软件写入期间短暂锁定也够。下次打开同一
    项目时 `registry.load()` 抛「注册表不是合法 JSON」，而**注册表随图库走**，
    坏掉的是用户目录里的文件，重装应用也修不回来。
    这是 tavotto_registry.json 唯一的写入函数，三条路径（首次打开起草、
    统一刷新的静态合并、手工裁决登记）都经过它。

    2026-08-29 之前这里是本仓库九处手写 `tmp + replace` 中的一处：临时文件名
    每次不同（并发写不会互相搬走对方），但**没有 fsync**——`os.replace` 只保证
    「要么旧要么新」，不保证新内容已经离开页缓存，掉电时 replace 出来的是一个
    空文件。`atomicio.write_bytes()` 把六步序列（同目录临时文件 → flush →
    fsync 文件 → replace → fsync 目录 → 失败清理）收成一份，顺带让写失败带上
    结构化 `code`，不再是一个裸 OSError。

    首次起草用 `create_only`。在项目锁内认新、旧两个名字，发布时再由文件系统
    保证不能覆盖先到的同名文件。输掉竞争抛 FileExistsError，不登记任何静态来源。
    `on_written` 只在原子写成功后接收本次字节的修订号，不把随后外部替换的文件
    误认成本次写入。返回值仍是路径。
    """
    path = registry.registry_path(figures_dir)
    with inputremap.project_mutex(figures_dir):
        if create_only:
            existing = registry.existing_registry_path(figures_dir)
            if existing is not None:
                raise FileExistsError(str(existing))
        discovered = {}
        if static_discovery:
            try:
                previous = {} if create_only else registry.open_registry(figures_dir).entries()
            except FileNotFoundError:
                previous = {}
            except (OSError, ValueError, RuntimeError):
                previous = None  # Unknown prior ownership is not new static evidence.
            if previous is not None:
                registered = {stem for entry in previous.values() for stem in entry["stems"]}
                discovered = {
                    script: set(entry["stems"]) - registered
                    for script, entry in cfg["scripts"].items()
                }
        if create_only:
            data = atomicio.dumps_json(cfg, indent=1)
            atomicio.write_bytes_if_absent(path, data)
            revision = atomicio.revision_of(data)
        else:
            revision = atomicio.write_json(path, cfg, indent=1)
        # The project registry carries entry/cost/notes/stems plus the optional artifacts,
        # stem_aliases and sha256 content fingerprint (ADR 0211). Only successfully published
        # new discoveries become local evidence; merely building a draft stays read-only.
        if discovered:
            runconfig.record_discovered(figures_dir, discovered)
        if on_written is not None:
            on_written(revision)
    return path


def merge(figures_dir: str | Path, *, target_python: str | None = None) -> tuple[dict, dict, dict]:
    """草稿并入现有注册表：现有条目原样保留，只追加新脚本与未登记的 stem。

    返回 (合并后的配置, 原始报告, 变更摘要)。
    """
    draft, rep = build_draft(figures_dir, target_python=target_python)
    # 读旧名那份也算数（write_config 仍只写新名，合并结果因此自然完成搬迁）。
    path = registry.existing_registry_path(figures_dir)
    if path is None:
        changes = {"added_scripts": sorted(draft["scripts"]), "added_stems": {}}
        return draft, rep, changes

    merged = json.loads(path.read_text(encoding="utf-8"))
    # **先按 registry 的那把尺校验，再动手合并。**
    # 这里以前直接 `scripts.values()`：`{"scripts": "x"}` 这种结构合法但类型
    # 错的注册表（用户手写/误改就够）会抛 AttributeError——既不是 ValueError
    # 也不是 OSError，穿透 handoff 的 try/except、cli() 的 HandoffError 捕获与
    # 所有外层，`tavotto open --json` 于是吐一段 traceback 而不是那行契约里的
    # JSON，调用方的分诊逻辑当场失灵。
    # 复用 `Registry.load_data` 而不是另写一份校验：两份迟早分叉，而分叉的
    # 表现是「open 说没问题、打开项目却报注册表非法」。用**新实例**校验，
    # 不碰模块级默认实例的状态。
    if not isinstance(merged, dict):
        raise ValueError(f"{path}: 注册表顶层必须是对象")
    try:
        registry.Registry().load_data(merged, source=str(path))
    except RuntimeError as exc:  # 结构/类型不对
        raise ValueError(str(exc)) from exc
    scripts = merged.setdefault("scripts", {})
    registered = {s for c in scripts.values() for s in c.get("stems", [])}
    added_scripts: list[str] = []
    added_stems: dict[str, list[str]] = {}
    for script, cfg_s in draft["scripts"].items():
        fresh = [s for s in cfg_s["stems"] if s not in registered]
        if not fresh:
            continue
        registered.update(fresh)
        if script in scripts:
            scripts[script]["stems"] = list(scripts[script].get("stems", [])) + fresh
            added_stems[script] = fresh
        else:
            scripts[script] = {**cfg_s, "stems": fresh}
            added_scripts.append(script)
    return merged, rep, {"added_scripts": added_scripts, "added_stems": added_stems}


#: Windows 上「目标正被别的句柄打开」的三种错误码：5 拒绝访问 / 32 共享冲突 / 33 锁冲突。
_SHARING_WINERRORS = (5, 32, 33)
REGISTER_ATTEMPTS = 12


def _registry_was_held(exc: atomicio.AtomicWriteError, figures_dir: str | Path) -> bool:
    """这次登记是不是只因为注册表那一刻被别的句柄开着才没落盘（replace 之前，旧文件原样）。"""
    return (
        exc.code == "replace_failed"
        and Path(exc.path) == registry.registry_path(figures_dir)
        and isinstance(exc.__cause__, PermissionError)
        and getattr(exc.__cause__, "winerror", None) in _SHARING_WINERRORS
    )


def register(
    figures_dir: str | Path,
    script: str,
    stems: list[str],
    entry: str = "main",
    cost: str = "medium",
    notes: str = "",
    *,
    append: bool = False,
    artifacts: dict[str, str] | None = None,
    stem_aliases: dict[str, str] | None = None,
    on_written: Callable[[str], None] | None = None,
) -> dict:
    """把一个脚本的 stem 归属写进注册表（试运行探测确认后调用）。

    `stem_aliases`（ADR 0162）：这次新定下的 `{原图名: 登记图名}`，并进这个脚本已有的别名表。已有的别名
    **粘住**——只要登记图名还在本次的 stems 里就保留（下一次运行按别名表直接产出登记图名，探测结果里再也
    看不到原图名，不保留的话图名会在第二次运行时退回原名、撞上原来那份脚本）。

    `artifacts`（#1251）：这次执行里「磁盘文件（项目相对路径）→ 写它的那张图的 stem」。给了就并进
    （`append`）或替换（默认）这个脚本的 `artifacts` 字段；**不给 = 沿用磁盘上已有的**（手工裁决 /
    AI 新建脚本这类没有执行证据的写入不许把已知映射抹掉），只按本次 stems 修剪掉指向已不属于它的图的条目。

    同名脚本整条替换（探测结果是权威的），其它脚本里被本次认领走的 stem
    一并摘掉——否则 registry.load 会因重复 stem 直接报错。

    `append=True` 时**并进去而不是换掉**：本次的 stem 与磁盘上那条已有的
    合并。给「把这一张图接到这个脚本上」用——一个脚本产出多张图是常态，
    整条替换会让同一个脚本的其它图当场失去编辑入口。并集在**这里**算而不是
    让调用方先读一遍再传全集：调用方手里那份可能是旧的，而这里读的就是马上
    要写回去的那份文件。

    整段读改写在**项目锁**里（`inputremap.project_mutex`，ADR 0106 §五）：两个脚本同时重新登记时，后写的一方
    不许整值覆盖掉先写的那份（Codex 评 #716 P1）。调用方已持锁（登记落地在 `landing()` 里）时可重入。
    `on_written` 在锁内、原子写成功后收到本次字节的修订号；返回值仍是配置。

    Windows 上杀毒扫描、另一个 Tavotto 进程或本进程的免锁读取正开着注册表时，`os.replace` 会短暂被拒：脚本已经跑成功，
    图却登记不上。有界重试（合计约 1 秒），重试的是**整段读-改-写**，不是只重放那次 replace——每次都重读注册表再并入，
    中间别的进程写进去的登记不会被盖掉（ADR 0140 §九 不许共享层盲目重试的原因正在这里）。仍失败就原样抛出。
    """
    delay = 0.005
    for attempt in range(1, REGISTER_ATTEMPTS + 1):
        try:
            with inputremap.project_mutex(figures_dir):
                return _register_locked(
                    figures_dir,
                    script,
                    stems,
                    entry,
                    cost,
                    notes,
                    append=append,
                    artifacts=artifacts,
                    stem_aliases=stem_aliases,
                    on_written=on_written,
                )
        except atomicio.AtomicWriteError as exc:
            if attempt == REGISTER_ATTEMPTS or not _registry_was_held(exc, figures_dir):
                raise
        time.sleep(delay)
        delay = min(delay * 1.6, 0.15)
    raise AssertionError("unreachable")


def unregister_stem(
    figures_dir: str | Path,
    script: str,
    stem: str,
    *,
    on_written: Callable[[str], None] | None = None,
) -> bool:
    """从注册表摘掉 (script, stem) 这一张图的登记；该脚本没有别的 stem 了就连脚本条目一起摘。

    只动 `tavotto_registry.json`（经 `write_config` 的原子写），绝不碰用户的任何文件。
    读—改—写整段在项目锁里，和 `register` 同一把锁；其余 stem、entry / cost / notes 原样保留。
    本来就没有这一条 → 什么都不写，返回 False。
    """
    with inputremap.project_mutex(figures_dir):
        path = registry.existing_registry_path(figures_dir)
        try:
            cfg = json.loads(path.read_text(encoding="utf-8")) if path else {}
        except (OSError, ValueError):
            return False
        scripts = cfg.get("scripts") if isinstance(cfg, dict) else None
        prev = scripts.get(script) if isinstance(scripts, dict) else None
        if not isinstance(prev, dict) or stem not in (prev.get("stems") or []):
            return False
        remaining = [s for s in prev["stems"] if s != stem]
        _register_locked(
            figures_dir,
            script,
            remaining,
            prev.get("entry", "main"),
            prev.get("cost", ""),
            prev.get("notes", ""),
            append=False,
            on_written=on_written,
        )
        return True


def registered_stems(figures_dir: str | Path, script: str) -> list[str]:
    """Current registered stems; unreadable/missing entries retain the old empty-list contract."""
    return list(registered_stem_origins(figures_dir, script) or {})


def registered_stem_origins(figures_dir: str | Path, script: str) -> dict[str, str] | None:
    """Registry ownership plus local discovery evidence; unknown origins fail open.

    Missing registry/entry means no previous stems; unreadable provenance is None (fail open).
    Callers pairing this snapshot with registration hold the project mutex.
    """
    path = registry.existing_registry_path(figures_dir)
    if path is None:
        return {}
    try:
        cfg = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    scripts = cfg.get("scripts") if isinstance(cfg, dict) else None
    if not isinstance(scripts, dict):
        return None
    entry = scripts.get(script)
    if entry is None:
        return {}
    if not isinstance(entry, dict):
        return None
    stems = entry.get("stems") or []
    if not isinstance(stems, list) or not all(isinstance(stem, str) for stem in stems):
        return None
    static = runconfig.discovered_stems(figures_dir, script)
    return {stem: "static" if stem in static else "unknown" for stem in stems}


def _register_locked(
    figures_dir,
    script,
    stems,
    entry,
    cost,
    notes,
    *,
    append: bool,
    artifacts: dict[str, str] | None = None,
    stem_aliases: dict[str, str] | None = None,
    on_written: Callable[[str], None] | None = None,
) -> dict:
    # 读失败不代表空项目：此时写回会抹掉其它脚本的归属和用户的手工裁决。
    found = registry.read_document(figures_dir)
    cfg = found[1] if found is not None else {"version": 1, "scripts": {}}
    scripts = cfg["scripts"]
    prev_entry = scripts.get(script) if isinstance(scripts.get(script), dict) else {}
    claimed = set(stems)
    if append:
        claimed |= {str(x) for x in (prev_entry or {}).get("stems", [])}
    claimed_list = sorted(claimed)
    prev_arts = registry.clean_artifacts((prev_entry or {}).get("artifacts"), claimed_list)
    if artifacts is None:
        new_arts = prev_arts  # 没有执行证据：沿用已知映射（已按本次 stems 修剪）
    else:
        fresh_arts = registry.clean_artifacts(artifacts, claimed_list)
        replaced = set(fresh_arts.values())
        # 并进去时，旧条目里「同一张图换了文件」的那条让位于新的
        new_arts = (
            {a: s for a, s in prev_arts.items() if s not in replaced and a not in fresh_arts}
            if append
            else {}
        )
        new_arts.update(fresh_arts)
    for name, entry_cfg in list(scripts.items()):
        if name == script or not isinstance(entry_cfg, dict):
            continue
        kept = [s for s in entry_cfg.get("stems", []) if s not in claimed]
        if len(kept) != len(entry_cfg.get("stems", [])):
            entry_cfg["stems"] = kept
        if "stem_aliases" in entry_cfg:
            # 被本脚本认领走的登记图名，别处指向它的别名跟着摘掉
            other_aliases = registry.clean_stem_aliases(entry_cfg["stem_aliases"], kept)
            if other_aliases:
                entry_cfg["stem_aliases"] = other_aliases
            else:
                entry_cfg.pop("stem_aliases")
        if "artifacts" in entry_cfg:
            # 被本脚本认领走的图 / 文件，别处的映射跟着摘掉（一个文件只属于一个脚本）
            other = registry.clean_artifacts(entry_cfg["artifacts"], kept)
            other = {a: s for a, s in other.items() if a not in new_arts}
            if other:
                entry_cfg["artifacts"] = other
            else:
                entry_cfg.pop("artifacts")
    aliases = registry.clean_stem_aliases(
        {**((prev_entry or {}).get("stem_aliases") or {}), **(stem_aliases or {})}, claimed_list
    )
    if claimed:
        prev = prev_entry or {}
        # 内容指纹（ADR 0211 第一期 6）：这次登记时脚本的字节；脚本此刻读不到（只是摘一张图的登记，脚本已经不在）
        # 就沿用旧指纹——挪走之后正要靠它在项目里认出那一份
        fingerprint = registry.script_fingerprint(figures_dir, script)
        if fingerprint is None and registry.valid_fingerprint(prev.get(registry.FINGERPRINT_KEY)):
            fingerprint = prev[registry.FINGERPRINT_KEY]
        scripts[script] = {
            "entry": entry,
            "cost": cost or prev.get("cost", "medium"),
            "notes": notes or prev.get("notes", ""),
            "stems": claimed_list,
            **({"artifacts": dict(sorted(new_arts.items()))} if new_arts else {}),
            **({"stem_aliases": aliases} if aliases else {}),
            **({registry.FINGERPRINT_KEY: fingerprint} if fingerprint else {}),
        }
    else:
        scripts.pop(script, None)
    if on_written is None:
        write_config(figures_dir, cfg)
    else:
        write_config(figures_dir, cfg, on_written=on_written)
    return cfg


def _print_report(rep: dict) -> None:
    for script, info in sorted(rep["scripts"].items()):
        print(f"  {script}  [{info['entry']}]  {len(info['stems'])} stems")
        for pat in info["unresolved"]:
            reason = info.get("unresolved_reasons", {}).get(pat)
            suffix = f" ({reason})" if reason else ""
            print(f"    ? 无法与磁盘产物对上: {pat}{suffix}")
        if info.get("dynamic_names"):
            print(
                f"    ! {info['save_calls']} 处 save/savefig 的文件名来自运行期数据，"
                "静态定位不到 stem —— 用「试运行探测」按真实产出登记"
                "（tavotto 设置 → 脚本注册表，或手工写 tavotto_registry.json）"
            )
    if rep["conflicts"]:
        print("  ⚠ 归属冲突（未分配，请在 tavotto_registry.json 手工裁决）:")
        for stem, cs in sorted(rep["conflicts"].items()):
            print(f"    {stem}: {' vs '.join(cs)}")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("figures_dir")
    ap.add_argument(
        "--write", action="store_true", help="生成/合并 tavotto_registry.json（现有条目优先）"
    )
    args = ap.parse_args(argv)
    if not Path(args.figures_dir).is_dir():
        raise SystemExit(f"目录不存在: {args.figures_dir}")

    if args.write:
        cfg, rep, changes = merge(args.figures_dir)
        path = write_config(args.figures_dir, cfg, static_discovery=True)
        print(f"已写入 {path}")
        _print_report(rep)
        if changes["added_scripts"]:
            print(f"  + 新脚本: {', '.join(changes['added_scripts'])}")
        for script, stems in changes["added_stems"].items():
            print(f"  + {script} 新增 stems: {', '.join(stems)}")
        if not changes["added_scripts"] and not changes["added_stems"]:
            print("  （无新增，现有注册表未改动）")
    else:
        draft, rep = build_draft(args.figures_dir)
        _print_report(rep)
        n = sum(len(c["stems"]) for c in draft["scripts"].values())
        print(
            f"  草稿共 {len(draft['scripts'])} 个脚本 / {n} 个 stem"
            f"（--write 落盘；cost 默认 medium 请按需修正）"
        )


if __name__ == "__main__":
    main()
