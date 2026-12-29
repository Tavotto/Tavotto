#!/usr/bin/env python3
"""渲染 worker 子进程（系统 python3，需 matplotlib 科学栈）。

跑一个 fig 脚本一次，把产出的 Figure 常驻内存（live-figure 会话），
之后通过 stdin/stdout 的 JSON 行协议接受指令。**两套信封并存**：

* **协议 v1**（带 `protocol_version` 字段，`pool.py` 走这条）：

      {"protocol_version":1,"request_id":"r-…","worker_generation":3,
       "render_revision":17,"cmd":"render","stem":"Fig1",
       "canonical_patch_hash":"sha256:…","payload":{"patches":[…]}}

  命令：ping / build / render / render_png / preview_png / export /
  cancel / shutdown。generation、revision、hash **worker 只回显不理解**
  （校验归 supervisor）。build / render / export 的成功响应带 `timings`
  （毫秒，见 `_TIMED_COMMANDS`）。完整契约见
  `docs/adr/0003-worker-protocol-v1.md`。

* **legacy**（无 `protocol_version`）：老的扁平信封，行为一字不改——
  手工 `echo '{"cmd":"build"}' | python worker.py …` 调试时用的就是它。

      {"cmd":"build"}                                → 导入脚本、跑入口、捕获全部 Figure
      {"cmd":"override","stem":s,"patches":[...]}    → 应用全量 override，重导出预览 SVG
      {"cmd":"export","stem":s,"patches":[...],
       "path":p,"format":"pdf","dpi":600}            → 全质量导出（供画布合成）
      {"cmd":"ping"} / {"cmd":"shutdown"}

安全措施：
  * cwd 切到沙盒目录——fig6/fig7 等脚本的相对路径写出/glob 删除不会碰真实 figures 目录
  * 拦截 Figure.savefig 与 paper_style.save（import 脚本前安装）——build 期间不写任何图文件
  * 脚本的 stdout 重定向到 stderr，保证协议通道干净
  * 引擎的兄弟模块装进**私有包** `tavotto_bridge_runtime.*`（与 native bridge 同一份
    `bridgeboot`），顶层 `manifest` / `overrides` / `figcapture` … 这些名字**还给用户**——
    用户项目里同名的模块 import 到的是他自己那份（issue #447 / FO19）
"""

from __future__ import annotations

import argparse
import ast
import base64
import builtins
import contextlib
import copy
import dis
import errno
import faulthandler
import glob
import hashlib
import importlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import sysconfig  # 模块层：项目目录进 sys.path 之前就拿住标准库这一份（见 `_INTERPRETER_PACKAGE_DIRS`）
import threading
import time
import traceback
from pathlib import Path
from types import FunctionType, ModuleType

HERE = Path(__file__).resolve().parent

# ---------------------------------------------------------------------------
# 引擎模块的装载形态（issue #447 / 统一实施包 FO19，ADR 0057）。
#
# 之前这里是 `sys.path.insert(0, HERE)` 加平铺 `import figcapture / figsession /
# wireproto`，而且 engine 目录**永远留在** `sys.path[0]`、那些模块以顶层名字**永远坐在**
# `sys.modules` 里。用户项目里恰好有 `manifest.py` / `overrides.py` / `config.py`
# 时，脚本的 `import manifest` 拿到的是 Tavotto 的那份（import 系统先查
# `sys.modules`，根本不会走 sys.path）——脚本在终端里好好的，进 Tavotto 就
# AttributeError，而报错指向完全错误的方向。native bridge 早就为此做了私有包装载
# （`bridgeboot`）；safe worker 现在走**同一份**实现：
#
# 1. 把 CPython 自动塞进来的「脚本自己的目录」（= engine 目录）从 `sys.path[0]` 摘掉；
# 2. 按文件路径装 `bridgeboot`（不能靠 sys.path——那正是它要防的事）；
# 3. `load_engine_modules()` 把整条平铺 import 闭包装进 `tavotto_bridge_runtime.*`，
#    装完 `sys.path` 逐字还原、顶层名字还给用户（原本没有就删掉）。
#
# 「装什么」的清单是 `_ENGINE_MODULES`；它必须等于 worker 侧平铺 import 的整条传递闭包
# （`tests/test_runtime_build.py` 从它反推 PyInstaller spec 的 datas，
# `tests/test_import_architecture.py` 把它登记成 worker.py 的边）。漏一个的后果与
# bridge 那边一样：那个模块以真·顶层名字留在用户进程里，或者第二个消费者再装一份。
# ---------------------------------------------------------------------------
if sys.path and os.path.realpath(sys.path[0]) == os.path.realpath(str(HERE)):
    del sys.path[0]

# A fixed task never imports a project script. Its own package must also work
# in user interpreters where Tavotto is not installed (or another version is).
_FIXED_CHART_TASK = "--task" in sys.argv and sys.argv[
    sys.argv.index("--task") + 1 : sys.argv.index("--task") + 2
] == ["chart"]
if _FIXED_CHART_TASK:
    # `svgchart` / `chartwire` 用的是绝对包 import（`from tavotto.engine import …`），
    # 往 `sys.path` 上放的必须是**包含 `tavotto/` 的那一层**。两种布局今天恰好一样深
    # （源码 `<src>/tavotto/engine/` 与冻结 `_internal/tavotto/engine/` 都是三级），
    # 所以 `HERE.parent.parent` 现在两边都对；但不写死它是这条链上最省事的保障——
    # 只认「下面真有 `tavotto/__init__.py`」的那一层，布局再变也不会静默指错。
    # 包骨架本身必须进 datas（packaging/tavotto.spec 的 chart_source 那段），否则这里
    # 一个候选都不成立、`import tavotto` 落成命名空间包。
    _FIXED_CHART_ROOT = HERE.parent.parent
    for _candidate in (HERE.parent.parent, HERE.parent.parent.parent):
        if (_candidate / "tavotto" / "__init__.py").is_file():
            _FIXED_CHART_ROOT = _candidate
            break
    sys.path.insert(0, str(_FIXED_CHART_ROOT))


def _inside(path: str, roots: tuple[str, ...]) -> bool:
    return any(path == r or path.startswith(r.rstrip(os.sep) + os.sep) for r in roots)


def _norm_path(p) -> str:
    return os.path.normcase(os.path.realpath(os.fspath(p)))


#: 当前解释器的包目录（stdlib / purelib / platlib）。**模块加载时就算好**：`sysconfig.get_paths()` 第一次调用
#: 会惰性 import `_sysconfigdata_*`，放到 build 里项目目录已进 `sys.path` 之后再算，项目里同名的文件会被当成它
#: import——在删除守卫与 savefig 拦截装好之前执行用户代码（Codex #717）。
_INTERPRETER_PACKAGE_DIRS = tuple(
    _norm_path(p)
    for p in {sysconfig.get_paths().get(k) for k in ("stdlib", "platstdlib", "purelib", "platlib")}
    if p
)


def _put_project_on_path(script_dir, project_root) -> list[str]:
    """把用户脚本的导入路径摆成 `python 脚本.py` 的样子，再外加项目根：脚本所在目录 `insert(0)`；项目根
    （图库根）`append` 到**末尾**（site-packages 之后）。脚本就在项目根里时只有 `sys.path[0]` 这一项，不重复追加。
    返回此刻新加的条目（按 `sys.path` 先后），给测试和静态模型对账。"""
    added: list[str] = []
    sys.path.insert(0, str(script_dir))
    added.append(str(script_dir))
    if Path(script_dir) != Path(project_root):
        sys.path.append(str(project_root))
        added.append(str(project_root))
    return added


def _suppress_project_bytecode(roots) -> None:
    """用户**项目目录里**的源码不写字节码：脚本自己（entry 不是 `__main__` 时按模块 import）与
    它 import 的项目内模块，都不在项目里留 `__pycache__/*.pyc`。

    2026-09-28 Windows 实测：系统 Python 3.12 渲染 `fig_data.py`（entry=main）之后，项目目录里多了
    `__pycache__/fig_data.cpython-312.pyc`——`python fig_data.py` 跑主脚本从不写它。Tavotto 只是
    替用户看图，项目目录里不该因此多出任何东西。

    **只挡项目目录，不是整个进程**（所以不是全程 `-B` / `sys.dont_write_bytecode`）：
    worker 起在用户的解释器上时，脚本运行期间才 import 的 numpy / scipy 子模块照常缓存——
    没预编译的环境（uv 建的 venv 默认不编）关掉它，每次冷启动都要从源码重编
    （`test_only_the_bundled_runtime_gets_b_flag`）。判据落在 `SourceFileLoader.set_data`
    （它在 `SourceFileLoader` 里只被写字节码的那一步调用）：要写的 `.pyc` 落在项目根之下就不写；
    但落在**当前解释器的包目录**（`sysconfig` 的 stdlib / purelib / platlib）之下的照写——项目根里放着
    `.venv` 是常态，那是用户的环境，不是项目源码。只认包目录、不认整个解释器前缀：前缀包住项目
    （项目在 Conda 环境目录里、`/usr/local` 下）或前缀就是项目根（`python -m venv .`）时，项目源码照样是
    项目源码（Codex #717 两轮）。内置 runtime 本来就带 `-B`（`runtime.child_args`），这一段对它是 no-op。

    **装的时刻**：非内置解释器上由 `_startup_bytecode_guard()` 在本模块最前面装（#736：解释器启动、
    site 初始化阶段 import 的项目代码——PYTHONPATH 上的 `sitecustomize.py`、`.pth` import 的项目模块——
    早于 `build()`），`build()` 再按同样的根装一次（幂等：包的是同一个原始 `set_data`）。
    """
    from importlib.machinery import SourceFileLoader  # noqa: PLC0415

    project = tuple(_norm_path(r) for r in roots if r)
    # 只豁免解释器的**包目录**（项目里的 `.venv/lib/.../site-packages`，模块加载时算好）；前缀本身不算——
    # 它可能包住项目，也可能就是项目根
    envs = _INTERPRETER_PACKAGE_DIRS
    real_set_data = getattr(SourceFileLoader.set_data, "_tavotto_real", SourceFileLoader.set_data)

    def set_data(self, path, data, *args, **kwargs):
        try:
            target = _norm_path(path)
        except (OSError, TypeError, ValueError):
            target = ""
        if target and _inside(target, project) and not _inside(target, envs):
            return None
        return real_set_data(self, path, data, *args, **kwargs)

    set_data._tavotto_real = real_set_data
    SourceFileLoader.set_data = set_data


#: 非内置解释器起 safe worker 时带的 `-X` 标记（`runtime.WORKER_BYTECODE_XOPTION` 的镜像，
#: `tests/test_install_dir_bytecode_free.py` 对拍）：「启动期的 `-B` 是 Tavotto 为了挡住启动期 import 的
#: 项目代码加的，守卫装好就放开」。内置 runtime 不带它，`-B` 一直有效（安装目录一个字节都不写）。
_STARTUP_BYTECODE_XOPTION = "tavotto_project_bytecode"


def _argv_roots(argv: list[str]) -> tuple[str, ...]:
    """从命令行取项目根与脚本目录（`main()` 的 `--figures-dir` / `--script`，形状由
    `execspec.worker_argv` 独家产出）。与 `build()` 装守卫用的 `(figures_dir, script.parent)` 是同一对。"""
    roots = []
    for flag in ("--figures-dir", "--script"):
        try:
            value = argv[argv.index(flag) + 1]
        except (ValueError, IndexError):
            continue
        path = os.path.abspath(value)
        roots.append(os.path.dirname(path) if flag == "--script" else path)
    return tuple(roots)


def _startup_bytecode_guard() -> None:
    """#736：项目字节码守卫在**解释器启动之前**就要生效。

    `build()` 里才装守卫的话，PYTHONPATH 本来就含项目目录、项目里又有 `sitecustomize.py`（或
    site-packages 里某个 `.pth` import 了项目模块）时，这些代码在 site 初始化阶段就被 import、写下
    `__pycache__`。所以非内置解释器以 `-B` 起（`runtime.worker_args`，带本标记）：启动期整个进程
    不写字节码；走到这里（worker.py 的第一段）先按命令行上的项目根装守卫，再把字节码写入**还给
    用户**——他自己设了 `PYTHONDONTWRITEBYTECODE`（且解释器认环境变量）就保持不写，否则照常写：
    之后 import 的 numpy / matplotlib / 项目外模块照常缓存（`-B` 一路开着的话，没预编译的环境每次
    冷启动都要重编科学栈）。代价只在启动期：site 初始化时 import 的 site-packages 模块不写缓存
    （每次在内存里编一遍，都是很小的模块）。没有标记（内置 runtime、手工调试）什么都不做。"""
    if _STARTUP_BYTECODE_XOPTION not in getattr(sys, "_xoptions", {}):
        return
    _suppress_project_bytecode(_argv_roots(sys.argv[1:]))
    sys.dont_write_bytecode = bool(
        os.environ.get("PYTHONDONTWRITEBYTECODE") and not sys.flags.ignore_environment
    )


_startup_bytecode_guard()
if _FIXED_CHART_TASK:
    _suppress_project_bytecode((str(_FIXED_CHART_ROOT),))


#: 叠加的 ROOT 的 DLL 目录（`rootenv.DLL_DIR_ENV` 的镜像，`tests/test_root_env_overlay.py` 对拍；worker 是平铺 import、
#: 不能 import `rootenv`）。
_ROOT_DLL_DIR_ENV = "TAVOTTO_ROOT_DLL_DIR"
_ROOT_CPPYY_DIR_ENV = "TAVOTTO_ROOT_CPPYY_DIR"


#: `os.add_dll_directory` 返回的句柄：模块级持有到进程结束（丢掉它，目录登记可能随对象收尾而撤销）
_dll_dir_handles = []


def _startup_dll_directory() -> None:
    """Windows：Python >= 3.8 不按 `PATH` 找扩展模块（`.pyd`）依赖的 DLL。叠加了 ROOT 时（`rootenv.apply_overlay` 设了
    私有变量），在用户脚本 import `ROOT`（`libcppyy.pyd` -> `libCPyCppyy.dll` 等一百多个 dll）之前把它的 `bin` 目录登记成
    DLL 搜索目录——没有它报 `ImportError: DLL load failed while importing libcppyy`（2026-10-21 Win11 真机）。
    同时往 `sys.meta_path` **末尾**装一个只认顶层名 `libcppyy` 的 finder（`cppyy` 包在 Windows 上 `import libcppyy`；
    `bin\\cppyy` 里有 `types.py` 等同名标准库文件，所以不能进 `PYTHONPATH` / `sys.path`）。只用 3.8 起就有的 `os.add_dll_directory`（py3.10 兼容）；没设 / 不是 Windows / 目录不在就什么都不做。"""
    path = os.environ.get(_ROOT_DLL_DIR_ENV)
    add = getattr(os, "add_dll_directory", None)
    if not path or add is None or os.name != "nt" or not os.path.isdir(path):
        return
    try:
        _dll_dir_handles.append(add(path))
    except (OSError, ValueError):
        pass
    cppyy = os.environ.get(_ROOT_CPPYY_DIR_ENV)
    if not cppyy:
        return
    try:
        names = sorted(
            n for n in os.listdir(cppyy) if n.startswith("libcppyy") and n.endswith(".pyd")
        )
    except OSError:
        return
    if not names:
        return
    pyd = os.path.join(cppyy, "libcppyy.pyd" if "libcppyy.pyd" in names else names[0])

    class _LibcppyyFinder:
        # 只认顶层名 `libcppyy`，其余一律 None；挂在 `sys.meta_path` 末尾（标准库和用户模块先赢）
        @staticmethod
        def find_spec(name, path=None, target=None):
            if name != "libcppyy":
                return None
            from importlib.machinery import ExtensionFileLoader  # noqa: PLC0415
            from importlib.util import spec_from_file_location  # noqa: PLC0415

            return spec_from_file_location(name, pyd, loader=ExtensionFileLoader(name, pyd))

    sys.meta_path.append(_LibcppyyFinder)


_startup_dll_directory()

_boot_spec = importlib.util.spec_from_file_location(
    "tavotto_bridge_boot", os.path.join(str(HERE), "bridgeboot.py")
)
bridgeboot = importlib.util.module_from_spec(_boot_spec)
sys.modules["tavotto_bridge_boot"] = bridgeboot
# 按文件装载同样会把 `__pycache__/bridgeboot.*.pyc` 写进安装目录（QA REL-01-B1）：
# 只在这一下关掉字节码写入，之后还原——理由见 `bridgeboot.load_engine_modules`。
_dont_write_bytecode = sys.dont_write_bytecode
sys.dont_write_bytecode = True
try:
    _boot_spec.loader.exec_module(bridgeboot)
finally:
    sys.dont_write_bytecode = _dont_write_bytecode


def _log_import_skip(event: dict) -> None:
    """跳过「找到了但读不了」的 import 位置时在 worker.log 留一行结构化记录（ADR 0153）；路径由诊断包统一脱敏。"""
    print(f"[import-skip] {json.dumps(event, ensure_ascii=False)}", file=sys.stderr)


def _log_import_ignore(event: dict) -> None:
    """用户忽略的目录挡掉了一次顶层导入时在 worker.log 留一行结构化记录（ADR 0154）；路径由诊断包统一脱敏。"""
    print(f"[import-ignore] {json.dumps(event, ensure_ascii=False)}", file=sys.stderr)


def _log_gui_backend(event: dict) -> None:
    """脚本想用 GUI 后端、被中和成非交互后端时在 worker.log 留一行结构化记录（ADR 0195）；只有后端名。"""
    print(f"[gui-backend] {json.dumps(event, ensure_ascii=False)}", file=sys.stderr)


#: 与 native bridge 同一个装配点（`bridgeboot.install_unreadable_import_skipper`）：用户脚本往 `sys.path` 里塞了
#: 当前账户读不了的项目外目录时，换下一个位置继续找，而不是让整次 import 挂在 `PermissionError` 上。
bridgeboot.install_unreadable_import_skipper(_log_import_skip)
#: 项目的运行环境里的 DLL 目录（ADR 0221 修订 §九-2）：与 native bridge 同一个装配点，在用户脚本之前
bridgeboot.install_run_dll_directories()

# 空缓存时 Matplotlib 在模块装载期间调用 _get_macos_fonts，再用自己的目录、fc-list、
# FreeType、选脸及缓存逻辑。macOS safe worker 只需要字体路径。
# runtime.worker_args 的启动标记不进入环境变量，不传给用户脚本起的进程。
_CORETEXT_XOPTION = "tavotto_coretext"


_WAIT_ARGV = "--wait-argv"


def _waiting_for_startup_argv() -> bool:
    return sys.argv[1:] == [_WAIT_ARGV]


def _macos_font_probe():
    bundled = _CORETEXT_XOPTION in sys._xoptions
    # 体检通过文件路径加载整条 worker 导入链（projectenv._PROBE_SRC），同样要经过
    # font_manager。仅覆盖这个专用模块实例和 safe 脚本入口，普通 import 不改查询。
    health_check = __name__ == "tavotto_probe_worker"
    script = _STARTUP_BYTECODE_XOPTION in sys._xoptions and sys.argv[1:2] == ["--script"]
    if sys.platform != "darwin" or not (bundled or _FIXED_CHART_TASK or script or health_check):
        return contextlib.nullcontext()
    # 非内置解释器只取可用字体路径，不采集字体菜单信息。
    catalog = bridgeboot.load_engine_modules(str(HERE), ("facemetadata",)).facemetadata
    return catalog.macos_font_probe(observe_faces=bundled)


# 新拷贝的 macOS 包首次加载扩展库耗时较长。让空白进程先加载绘图库必需的
# Pillow，和同时进行的环境体检（先加载 NumPy）错开。普通 worker 保持原顺序。
if (
    sys.platform == "darwin"
    and sys.dont_write_bytecode
    and _CORETEXT_XOPTION in sys._xoptions
    and _waiting_for_startup_argv()
):
    importlib.import_module("PIL.Image")

import matplotlib  # noqa: E402 —— safe 档由 Tavotto 挑解释器，backend 在装引擎之前钉死

matplotlib.use("Agg")
# 脚本写死 GUI 后端（`matplotlib.use("TkAgg")` / `rcParams["backend"]`…）时不切换、记一笔（ADR 0195）：与 native bridge 同一个装配点。
# 必须在可信方法面基线冻结（`figcapture.freeze_trusted_surface`）之前装，包装才算基线的一部分、不被判成脚本 patch 了 matplotlib
GUI_BACKENDS = bridgeboot.install_gui_backend_neutralizer(_log_gui_backend)
GUI_BACKENDS.patch_matplotlib(matplotlib)
with _macos_font_probe():
    import matplotlib.backends.backend_agg as backend_agg
import matplotlib.axes as maxes  # noqa: E402
import matplotlib.figure as mfigure  # noqa: E402
import matplotlib.legend as mlegend  # noqa: E402
from matplotlib.colors import is_color_like  # noqa: E402


def _repair_incomplete_font_registry() -> bool:
    """Recover an incomplete Matplotlib font registry without rewriting its cache.

    Matplotlib rebuilds a cache when a selected font file is missing, but not
    when its default family has no entry at all. Re-scan with Matplotlib's own
    FontManager, preserve existing entries and references to the manager, and
    add the newly discovered faces only when the default is actually usable.
    """
    from matplotlib import font_manager

    manager = font_manager.fontManager
    try:
        default = str(manager.defaultFamily["ttf"]).casefold()

        def usable(entries):
            return any(
                str(entry.name).casefold() == default and os.path.isfile(entry.fname)
                for entry in entries
            )

        if usable(manager.ttflist):
            return False
        # Fast path: the default family ships inside Matplotlib itself
        # (mpl-data/fonts/ttf). Read only those files first. A full
        # FontManager() also enumerates every system font (on macOS through
        # `system_profiler`, ~20 s), and since the user's cache is never
        # rewritten, every new worker would pay that again on each build.
        fresh_ttf = _bundled_ttf_entries(font_manager)
        fresh_afm = []
        if not usable(fresh_ttf):
            fresh = font_manager.FontManager()
            if not usable(fresh.ttflist):
                return False
            fresh_ttf, fresh_afm = fresh.ttflist, fresh.afmlist

        def key(entry):
            return tuple(
                str(getattr(entry, attr, ""))
                for attr in (
                    "fname",
                    "index",
                    "name",
                    "style",
                    "variant",
                    "weight",
                    "stretch",
                    "size",
                )
            )

        def merged(old, discovered):
            # An obsolete entry for the default face would win the matching
            # tie and make Matplotlib rebuild/write its cache anyway.
            keep = [
                entry
                for entry in old
                if str(entry.name).casefold() != default or os.path.isfile(entry.fname)
            ]
            known = {key(entry) for entry in keep}
            return keep + [entry for entry in discovered if key(entry) not in known]

        clear_cached = manager._findfont_cached.cache_clear
        ttf = merged(manager.ttflist, fresh_ttf)
        afm = merged(manager.afmlist, fresh_afm)
        manager.ttflist[:] = ttf
        manager.afmlist[:] = afm
        clear_cached()
        return True
    except Exception as exc:  # noqa: BLE001 — retain original failure if a rescan is unavailable
        print(
            f"[fonts] Matplotlib font registry recovery unavailable: {type(exc).__name__}",
            file=sys.stderr,
        )
        return False


def _bundled_ttf_entries(font_manager) -> list:
    """FontEntry list for the TrueType faces shipped in Matplotlib's own data dir.

    Unreadable files are skipped, as Matplotlib's own scan does; an empty list
    sends the caller to the full system rescan.
    """
    ttf_dir = os.path.join(matplotlib.get_data_path(), "fonts", "ttf")
    out = []
    for path in sorted(font_manager.findSystemFonts(fontpaths=[ttf_dir], fontext="ttf")):
        try:
            out.append(font_manager.ttfFontProperty(font_manager.get_font(path)))
        except Exception:  # noqa: BLE001 — same tolerance as FontManager's own scan
            continue
    return out


#: 完整的平铺 import 闭包。首次扫描可能已经在这个私有包中装了纯标准库的
#: facemetadata；load_engine_modules 会复用它，不会装两份。
_ENGINE_MODULES = (
    "executionfact",
    "longpath",
    "inputdeclaration",
    "figcapture",
    "patchspec",
    "pathgeom",
    "axestraversal",
    "spinemodel",
    "tickmodel",
    "colorscale",
    "colorbarmodel",
    "legendmodel",
    "manifest_fields",
    "facemetadata",
    "mixedtext",
    "glyphbox",
    "overrides",
    "seriesrole",
    "manifest",
    "previewbudget",
    "preview_complexity",
    "preview_hybrid",
    "teedraw",
    "figsession",
    "wireproto",
    "scriptinput",
    "runtime",
    "writetripwire",
    "deferredsave",
    "writejournal",
    "texdiag",
    "cmddiag",
)
_PKG = bridgeboot.load_engine_modules(str(HERE), _ENGINE_MODULES)

# Figure 捕获策略（savefig stem 怎么取、跑完之后还活着的 pyplot Figure 怎么
# 补进来、相对路径只读回退）与浏览器 playground **共用同一份实现**。抄一份
# 进来的话，同一个脚本会在两个入口里产出不同的 stem——前端按 stem 索引一切。
figcapture = _PKG.figcapture

# Figure 到手之后的编辑语义（instrument / manifest / override / 渲染 / 导出 /
# 快照还原）与**信封语义**都不是 safe worker 私有的：native bridge（ADR 0020）
# 在用户自己的进程里跑用户的脚本，捕获到 Figure 之后走的必须是同一份实现。
# 抄一份过去就是第二份 manifest builder + 第二套协议语义——总纲原则 1 明令
# 禁止，而分叉的表现是同一张图在两条入口里 gid 不一样（数据级错位）。
figsession = _PKG.figsession
wireproto = _PKG.wireproto
# 脚本里的 input() / sys.stdin / getpass 桥接（ADR 0099）：每一问经会话缓存目录里的文件会合交给父进程
scriptinput = _PKG.scriptinput
# Windows 平台判断与 CREATE_NO_WINDOW 的唯一出处（只依赖标准库，装进私有包不拖闭包）
runtime = _PKG.runtime
executionfact = _PKG.executionfact
inputdeclaration = _PKG.inputdeclaration
# 写入根绊线（#898，ADR 0141）：只有命令行给了 `--write-roots`（MCP 来源）才装；纯标准库，不拖闭包
writetripwire = _PKG.writetripwire

#: 本 worker 的常驻会话。`_patched_savefig` 是模块级函数（要顶掉
#: `Figure.savefig` 这个类属性），拿不到 Worker 实例，只能走模块级引用。
SESSION: "SafeSession | None" = None

_intercept = True
_REAL_SAVEFIG = mfigure.Figure.savefig
#: 本次 build 里 `plt.show()` 时开着的 Figure 账（见 `figcapture.ShownFigures`）。show 钩子是模块级的
#: （装在 pyplot 模块上，拿不到 Worker 实例）；**每次 build 开始时重新建一本**（`_install_show_capture`）——
#: build 失败的会话会被复用、重跑脚本，上一次留下的已关闭 Figure 不许带进这一次。
_SHOWN = figcapture.ShownFigures()
#: 本次 build 里写进 `PdfPages` 的 Figure 账（`figcapture.PdfPagesLedger`）。同 `_SHOWN`：模块级、每次 build 重建。
_PDF_PAGES = figcapture.PdfPagesLedger()
_SAVEFIG_METADATA = figcapture.savefig_metadata_reader(mfigure)
#: 正在用户的 `paper_style.save(fig, stem)` 里：其间的 savefig 一律记到这个 stem 名下
#: （`save` 里存成 `f"{stem}_final.pdf"` 的图库，按文件名取 stem 会让已有 override 挂空）
_SAVE_AS: "str | None" = None
#: 守卫拦下的关键文件操作的账本（P01a）。同样要被模块级的 `_patched_savefig` 够到，所以走模块级引用；
#: build 开始时换成新的一本，脚本跑完 `stop()`。
BLOCKED_OPS: "figcapture.BlockedFileOps | None" = None
#: 本次 build 跑的脚本源文件（`_reads_saved_files` 看它有没有读回写法）
SCRIPT_SOURCE: str | None = None

#: 协议常量的唯一出处在 `wireproto`；这里 re-export 是为了「手工 echo 一条
#: 请求进来调试」时不必知道模块拆分（`worker.PROTOCOL_VERSION` 是老口径）。
PROTOCOL_VERSION = wireproto.PROTOCOL_VERSION
V1_COMMANDS = wireproto.V1_COMMANDS
ProtocolError = wireproto.ProtocolError


def _elapsed_ms(start: float, end: float) -> float:
    return round((end - start) * 1000, 3)


def _source_stamp(path: Path) -> tuple[int, int, int, str] | None:
    """`(mtime_ns, size, inode, sha256)`；读不了回 None。"""
    try:
        st = os.stat(path)
        digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size, st.st_ino, digest)


@contextlib.contextmanager
def _capture_entry_sha(script: Path, captured: list[str]):
    """import 期间让入口脚本由 loader **只从源码编译**并记下所编译字节的 sha256（不读任何 .pyc）。

    临时包 `SourceFileLoader.get_code`（try/finally 恢复；沿用 `_tavotto_real` 约定避免叠包）。其他模块走原函数；
    `get_code` 之外的 import 流程（spec、`__file__`、`__cached__`、执行）不变——`source_to_code` 与
    `get_data` 都是 `SourceFileLoader` 自己的方法。
    """
    from importlib.machinery import SourceFileLoader  # noqa: PLC0415

    target = _norm_path(script)
    original = SourceFileLoader.get_code
    real_get_code = getattr(original, "_tavotto_real", original)

    def get_code(self, fullname):
        try:
            hit = _norm_path(self.path) == target
        except (OSError, TypeError, ValueError):
            hit = False
        if not hit:
            return real_get_code(self, fullname)
        data = self.get_data(self.path)
        captured.append(hashlib.sha256(data).hexdigest())
        return self.source_to_code(data, self.path)

    get_code._tavotto_real = real_get_code
    SourceFileLoader.get_code = get_code
    try:
        yield
    finally:
        SourceFileLoader.get_code = original


@contextlib.contextmanager
def _redirect_open_code(display: Path, source: Path):
    """`runpy.run_path(display)` 读代码时把 `display` 换成 `source` 的字节（`--script-source`，影子脚本）。

    `runpy`（CPython 3.10–3.15 同形）只经 `io.open_code` 读 .py 源码并以 `display` 为文件名编译，所以脚本里的
    `__file__` / traceback 文件名 / `sys.argv[0]` 都是 `display`，而字节来自 `source`。只改这一个路径、
    其余 `open_code`（import 系统自己走 `_io.open_code`，不经这里）一概原样；缺了这次命中，`run_path` 会以
    FileNotFoundError 大声失败，不会静默跑错文件。"""
    real = io.open_code
    target = _norm_path(display)

    def open_code(path):
        try:
            hit = _norm_path(path) == target
        except (OSError, TypeError, ValueError):
            hit = False
        return real(os.fspath(source)) if hit else real(path)

    io.open_code = open_code
    try:
        yield
    finally:
        io.open_code = real


def _import_shadow_entry(display: Path, source: Path, stem: str):
    """`importlib.import_module(stem)` 的影子版：模块名 / `__file__` / `__spec__.origin` 是 `display`，字节读自 `source`。
    `get_code` 仍是 `SourceFileLoader` 的（`_capture_entry_sha` 照常包它），只换 `get_data` 的落点、并让 `path_stats`
    失败（`display` 不存在 → 不读 / 不写 .pyc，永远从源码编译）。"""
    from importlib.machinery import SourceFileLoader  # noqa: PLC0415

    display_key = _norm_path(display)

    class _ShadowLoader(SourceFileLoader):
        def get_data(self, path):
            if _norm_path(path) == display_key:
                path = os.fspath(source)
            return super().get_data(path)

        def path_stats(self, path):
            raise OSError("shadow script has no stat")

    loader = _ShadowLoader(stem, os.fspath(display))
    spec = importlib.util.spec_from_file_location(stem, os.fspath(display), loader=loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules[stem] = module
    try:
        loader.exec_module(module)
    except BaseException:
        sys.modules.pop(stem, None)
        raise
    return module


_SPAWN_BOOTSTRAP = """\
# Tavotto 影子脚本的 spawn 引导（自动生成，勿改）。同一个文件两种用法：
# 1) 子进程：multiprocessing 按 init_main_from_path 以 __mp_main__ 重跑本文件——让子进程读到与父进程同一份候选字节，
#    且 __file__ / sys.argv[0] 仍是项目里的显示路径；
# 2) 父进程：worker 按路径加载本文件后调 install()，包住 get_preparation_data（只改子进程 main 的路径，不碰任何对象）。
# 引擎模块（src/tavotto/engine）自己不 import multiprocessing（ADR 0014 §6 / 0020 §8：Figure 不出进程）；
# 这份生成的文件才碰它，且全文没有 pickle / Figure / 任何写。
import importlib
import importlib.abc
import importlib.machinery
import importlib.util
import io
import os
import runpy
import sys

_CFG = __CFG__
_DISPLAY = _CFG["display"]
_SOURCE = _CFG["source"]


def _norm(p):
    return os.path.normcase(os.path.realpath(os.fspath(p)))


_KEY = _norm(_DISPLAY)


def install():
    import multiprocessing.spawn as mp_spawn

    patched = []
    boot_path = _CFG["boot"]

    def wrap(mod):
        orig = getattr(mod, "get_preparation_data", None)
        if orig is None:
            return

        def get_preparation_data(*args, **kwargs):
            data = orig(*args, **kwargs)
            main_path = data.get("init_main_from_path")
            ours = main_path is not None and _norm(main_path) == _KEY
            if ours or _CFG["mode"] != "main":
                data.pop("init_main_from_name", None)
                data["init_main_from_path"] = boot_path
            return data

        mod.get_preparation_data = get_preparation_data
        patched.append((mod, orig))

    wrap(mp_spawn)
    if _CFG["loky"]:
        for name in ("joblib.externals.loky.backend.spawn", "loky.backend.spawn"):
            try:
                wrap(importlib.import_module(name))
            except Exception:
                continue

    def restore():
        while patched:
            mod, orig = patched.pop()
            mod.get_preparation_data = orig

    return restore


if __name__ == "__mp_main__" and _CFG["mode"] == "main":
    _real = io.open_code

    def _open_code(path):
        try:
            hit = _norm(path) == _KEY
        except (OSError, TypeError, ValueError):
            hit = False
        return _real(_SOURCE) if hit else _real(path)

    io.open_code = _open_code
    try:
        _inner = runpy.run_path(_DISPLAY, run_name="__mp_main__")
    finally:
        io.open_code = _real
    globals().update(_inner)
elif __name__ == "__mp_main__":

    class _ShadowLoader(importlib.machinery.SourceFileLoader):
        def get_data(self, path):
            if _norm(path) == _KEY:
                path = _SOURCE
            return super().get_data(path)

        def path_stats(self, path):
            raise OSError("shadow script has no stat")

    class _Finder(importlib.abc.MetaPathFinder):
        def find_spec(self, name, path=None, target=None):
            if name != _CFG["stem"]:
                return None
            return importlib.util.spec_from_file_location(
                name, _DISPLAY, loader=_ShadowLoader(name, _DISPLAY)
            )

    sys.meta_path.insert(0, _Finder())
"""


def _install_spawn_shadow(display: Path, source: Path, entry_is_main: bool, boot_dir: Path):
    """影子脚本 + 子进程启动方式 spawn / forkserver（Windows、macOS 默认）：子进程按 `__main__.__file__`
    重新执行显示路径，而显示路径上没有文件（转换）或是旧字节（改图），也继承不了父进程临时替换的 `io.open_code`。

    做法：在**沙盒里**（不碰用户项目，也不往候选目录加文件）写一份自动生成的引导文件 `_SPAWN_BOOTSTRAP`，按路径加载后
    调它的 `install()`：包一层 `get_preparation_data`（`ProcessPoolExecutor` 同走它；候选 import 了 joblib 时再包 loky 的同名函数），
    把子进程的 main 指向这份引导文件。**本模块不 import 那个多进程库**——碰它的只有生成的文件（引擎里 Figure 不出进程的门禁，
    ADR 0014 §6 / 0020 §8）。子进程里引导文件装同样的 `open_code` 重定向后以 `__mp_main__` 跑显示路径——`__file__` /
    `sys.argv[0]` 仍是显示路径、cwd 沿用父进程（原脚本目录），`dirname(__file__)` 读数据与父进程一致；入口不是 `__main__`
    （import 入口模块）时，改装一个只认入口模块名的 meta_path 查找器，让子进程 unpickle 时 import 到的也是候选字节。
    返回还原函数；写不出 / 加载不了引导文件（沙盒不可写）就什么都不包——退回到旧行为，不影响父进程。"""
    boot = boot_dir / "_tavotto_shadow_spawn_main.py"
    try:
        loky = bool(_static_import_roots(source) & {"joblib", "loky"})
    except Exception:  # noqa: BLE001 — 静态扫描失败只是少包一层
        loky = False
    cfg = {
        "display": str(display),
        "source": str(source),
        "mode": "main" if entry_is_main else "entry",
        "stem": display.stem,
        "boot": os.fspath(boot),
        "loky": loky,
    }
    try:
        boot.write_text(_SPAWN_BOOTSTRAP.replace("__CFG__", repr(cfg)), encoding="utf-8")
        spec = importlib.util.spec_from_file_location("_tavotto_shadow_spawn_parent", boot)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.install()
    except Exception:  # noqa: BLE001 — 引导装不上就退回旧行为
        return lambda: None


class SafeSession(figsession.LiveFigureSession):
    """safe 档的 LiveFigureSession：引擎自己写盘时摘掉 savefig 拦截。

    build 期间脚本一个图文件都不写（沙盒纪律），但引擎自己的预览 SVG /
    PNG / 导出必须写得出去——`_real_output()` 就是那个窗口。native bridge
    的 savefig 本来就是透传，它用基类那个什么都不做的上下文。
    """

    # The script finished and the Agg canvas is private to this worker.
    _discard_layout_pixels = True

    def real_output(self):
        return _real_output()


def _reset_pdf_pages() -> None:
    """每次 build 开始时重建 PdfPages 账（build 失败的会话会被复用重跑，上一次的页不许带进这一次）。"""
    global _PDF_PAGES
    _PDF_PAGES = figcapture.PdfPagesLedger()


_SHOW_FINDER = None


def _install_show_capture() -> None:
    """脚本里的 `plt.show()` 先把此刻开着的 Figure 记账，再照原样调原来的 show。

    pyplot 不一定已经 import（纯 OO 脚本永远不会；这里 import 一次要白付几十毫秒），所以 pyplot
    尚未载入时挂一个一次性的 import 钩子，等脚本自己 import 它的那一刻才包 `show`——
    `from matplotlib.pyplot import show` 也在包完之后才绑定。不替换成 no-op：行为（含非交互后端的
    警告）与以前一字不差，只多一笔账。
    """
    import importlib.abc  # noqa: PLC0415

    global _SHOWN, _SHOW_FINDER
    _SHOWN = figcapture.ShownFigures()

    def wrap(plt) -> None:
        GUI_BACKENDS.patch_pyplot(
            plt
        )  # 与 show 同一个时刻：pyplot 一载入就挡住 GUI 后端（ADR 0195）
        real_show = plt.show
        if getattr(real_show, "_tavotto_show_capture", False):
            return

        def _show_with_capture(*args, **kwargs):
            # 钩子每次都读模块全局 `_SHOWN`（当前这本账），不抓闭包里的旧对象
            _SHOWN.note(plt, SESSION.capture if SESSION is not None else None)
            return real_show(*args, **kwargs)

        _show_with_capture._tavotto_show_capture = True
        plt.show = _show_with_capture

    existing = sys.modules.get("matplotlib.pyplot")
    if existing is not None:
        wrap(existing)
        return

    class _Finder(importlib.abc.MetaPathFinder):
        def find_spec(self, name, path, target=None):
            if name != "matplotlib.pyplot":
                return None
            sys.meta_path.remove(self)
            spec = importlib.util.find_spec(name)
            loader = getattr(spec, "loader", None)
            if loader is None or not hasattr(loader, "exec_module"):
                return spec
            real_exec = loader.exec_module

            def exec_module(module):
                real_exec(module)
                wrap(module)

            loader.exec_module = exec_module
            return spec

    if _SHOW_FINDER is None or not any(f is _SHOW_FINDER for f in sys.meta_path):
        _SHOW_FINDER = _Finder()
        sys.meta_path.insert(0, _SHOW_FINDER)


def _patched_savefig(self, fname, *args, **kwargs):
    with _PKG.deferredsave.quiet():
        return _intercepted_savefig(self, fname, args, kwargs)


def _intercepted_savefig(self, fname, args, kwargs):
    """通用兜底：raw fig.savefig 的脚本也被捕获；同 stem 的 pdf/png 只记一次。

    写进文件对象（BytesIO 等）的不拦：那不是一份图产物，脚本接着要读它
    （`figcapture.savefig_targets_path`）。但在 `paper_style.save(fig, stem)` 里时照样**记账**
    到那个 stem 名下——图库的 save 先存进缓冲区再转 TIFF 时，这就是它唯一的一次 savefig，
    漏记会让 `bbox_inches="tight"` 这类参数看不见、图幅与它生成的 TIFF 对不上（#739 Codex P2）。
    """
    if not _intercept:
        return _REAL_SAVEFIG(self, fname, *args, **kwargs)
    figcapture.snapshot_font_rc(
        self
    )  # 存盘这一刻的 font.<通用族>（#2396）；之后在 instrument 前钉进 Text
    to_path = figcapture.savefig_targets_path(fname)
    in_replica = to_path and _saves_into_replica(self, fname, kwargs)
    if to_path and not in_replica:
        _note_unsaved(self, fname, kwargs)
    stem = _SAVE_AS or figcapture.savefig_stem(fname)  # 不是路径时 savefig_stem 是空串
    if SESSION is not None:
        call = figcapture.savefig_call(fname, kwargs) if stem else None
        observation = SESSION.savefig_observations.record(
            self,
            fname,
            stem,
            call,
            explicit_format=kwargs.get("format") is not None,
            backend=kwargs.get("backend"),
        )
        SESSION.savefig_observations.complete(observation, "intercepted")
        SESSION.note_artifact(observation, stem, self, kwargs.get("bbox_extra_artists"))
    if stem and SESSION is not None:
        SESSION.buffer_saves.claim(self)  # 有 stem 了：让出缓冲区账里的名额
        SESSION.add_figure(stem, self, figcapture.SOURCE_SAVEFIG)
        SESSION.note_savefig(
            stem,
            self,
            call,
            kwargs.get("bbox_extra_artists"),
            target=figcapture.savefig_target_key(fname, kwargs, getattr(self, "canvas", None)),
            verify=figcapture.savefig_verifier(_REAL_SAVEFIG, self, fname, args, kwargs),
            observation=observation,
        )
    # 放在最后：上面记的是脚本存盘那一刻的图，真渲染一遍会推进自动布局
    if in_replica:
        if _defer_save(self, fname, args, kwargs):
            return None
        try:
            return _save_for_real(self, fname, args, kwargs)
        except Exception as exc:  # noqa: BLE001
            # 真存才会遇到的错（文件夹不存在、新版 matplotlib 删掉的参数、不支持的格式）：先照样抛，脚本接得住就能换个存法。
            # 整次运行因此失败的，父进程换一份干净的副本重跑（`pool._build_in_copy`），那一遍只登记不抛，与不用副本时一样出图；
            # 脚本若回头读这个文件，照旧由账本判定
            global _SAVE_RAISED
            if not _QUIET_SAVES:
                _SAVE_RAISED = True
                raise
            print(f"[replica] savefig 没有存成: {type(exc).__name__}: {exc}", file=sys.stderr)
            _note_unsaved(self, fname, kwargs)
            return None
    if to_path:
        _save_into_overlay(self, fname, args, kwargs)
    if not to_path:
        if SESSION is not None:
            SESSION.passthrough_figures.add(id(self))
        result = _REAL_SAVEFIG(self, fname, *args, **kwargs)
        # 真写成功之后才记账（失败的保存没有这一页，也不该留住一张从没成功存过的图）
        if SESSION is not None and not stem and not figcapture.is_pdf_pages(fname):
            # 写进文件对象、没有 stem 可认领的一次（PdfPages 有自己的账；`paper_style.save` 里的有 stem，上面已记）：
            # 记图和这次的参数，脚本关掉它也补得回来
            SESSION.buffer_saves.note(
                self,
                figcapture.savefig_call(fname, kwargs),
                kwargs.get("bbox_extra_artists"),
            )
        # 写进 PdfPages 的一页：真写成功之后才记（失败的保存没有这一页）
        if figcapture.is_pdf_pages(fname):
            _PDF_PAGES.note(fname, self)
        return result
    return None


def _note_unsaved(fig, fname, kwargs) -> None:
    """这次存图没有落盘：脚本若随后读这个路径（`Image.open('stage.png')`），读到的不是它刚存的（P01a，EX02）。"""
    if BLOCKED_OPS is None:
        return
    try:
        from matplotlib.backend_bases import FigureCanvasBase  # noqa: PLC0415

        supported = {str(k).lower() for k in FigureCanvasBase.filetypes}
    except Exception:  # noqa: BLE001
        supported = None
    BLOCKED_OPS.blocked_savefig(
        figcapture.savefig_effective_names(fname, kwargs, getattr(fig, "canvas", None)),
        kwargs.get("format"),
        supported,
    )


#: 在项目副本里跑时副本的根（ADR 0255）；None = 直接在项目上跑
_REPLICA_ROOT: str | None = None
#: 这一遍有没有把存图的错误抛给过脚本；这一遍是不是「只登记不抛」的重跑
_SAVE_RAISED = False
_QUIET_SAVES = False


def _set_replica_root(root) -> None:
    global _REPLICA_ROOT
    _REPLICA_ROOT = os.path.realpath(root) if root else None
    _PKG.deferredsave.begin(_REPLICA_ROOT)
    _PKG.writejournal.begin(_REPLICA_ROOT, _REPLICA_ROOT and figcapture.copy_holder(_REPLICA_ROOT))


def _saves_into_replica(fig, fname, kwargs) -> bool:
    """这次 savefig 的落点是不是都在项目副本里（那里照实写，不拦）。"""
    if _REPLICA_ROOT is None:
        return False
    names = figcapture.savefig_effective_names(fname, kwargs, getattr(fig, "canvas", None))
    return bool(names) and all(
        Path(os.path.realpath(os.fsdecode(n))).is_relative_to(_REPLICA_ROOT) for n in names
    )


def _defer_save(fig, fname, args, kwargs) -> bool:
    """这次存图能不能推迟到有人要看那个文件时再画（`deferredsave`）。只推迟确定会成功、且留住了此刻快照的。"""
    ledger = getattr(SESSION, "_save_moments", None)
    held = ledger.held(fig) if ledger is not None else None
    if held is None or args or not isinstance(fname, (str, os.PathLike)):
        return False
    if not all(k in _SAFE_KWARGS and _SAFE_KWARGS[k](v) for k, v in kwargs.items()):
        return False  # 参数写错的存不成：当场就要登记
    if matplotlib.rcParams["text.usetex"]:
        return False  # 要跑外部 LaTeX，成不成说不准
    if _user_sources_mention_lxml():
        return False
    mark, size, restore = held
    target = os.path.abspath(os.fsdecode(fname))
    ext = str(kwargs.get("format") or os.path.splitext(target)[1].lstrip(".")).lower()
    if ext not in _DEFERRABLE or not _writable(target):
        return False
    if not _PKG.deferredsave.allows(target, size) or _runs_user_code(fig):
        return False  # 要当场存的不试画：画两遍，用户的回调也会跑两遍
    if not _draws(fig, kwargs):
        return False  # 画不出来：当场存一遍，存不成就登记
    params = dict(dict.items(matplotlib.rcParams))

    def render() -> None:
        restored, reason = restore()
        if restored is None:
            raise RuntimeError(reason)
        with matplotlib.rc_context():
            dict.update(matplotlib.rcParams, params)
            with _PKG.writejournal.not_landing():
                _REAL_SAVEFIG(restored, target, **kwargs)

    return _PKG.deferredsave.defer(render, target, mark, size)


def _writable(target: str) -> bool:
    folder = os.path.dirname(target)
    if not os.path.isdir(folder) or not os.access(folder, os.W_OK):
        return False
    if not os.path.lexists(target):
        return True
    return os.path.isfile(target) and os.access(target, os.W_OK)


def _runs_user_code(fig) -> bool:
    """画这张图时会不会跑到 matplotlib 之外的代码（画图回调、自定义图元 / 刻度函数）：它们可能改图、记次数，只能画一遍。"""
    own = getattr(fig, figcapture._DRAW_HOOK, None)  # noqa: SLF001
    if any(cid != own for cid in fig.canvas.callbacks.callbacks.get("draw_event", ())):
        return True

    def foreign(obj) -> bool:
        return type(obj).__module__.partition(".")[0] not in ("matplotlib", "mpl_toolkits")

    stack = [fig]
    while stack:
        art = stack.pop()
        if foreign(art) or art.get_agg_filter() or any(map(foreign, art.get_path_effects() or ())):
            return True
        if isinstance(art, matplotlib.axis.Axis):  # 不展开刻度：取一次就会把它们造出来
            parts = [
                getattr(t, k) for t in (art.major, art.minor) for k in ("formatter", "locator")
            ]
            if any(foreign(p) or isinstance(p, matplotlib.ticker.FuncFormatter) for p in parts):
                return True
            stack.append(art.label)
            continue
        stack.extend(art.get_children())
    return False


#: 超过它就不敢说一定存得成（matplotlib 与各图片格式自己的上限都在它之上）
_MAX_DEFERRED_PIXELS = 1 << 15


def _draws(fig, kwargs) -> bool:
    """不出像素地画一遍，看这张图画不画得出来（数学式写错、自定义刻度或图元抛错，只有画了才知道）。实测约为真存一次的一成。"""
    dirty = getattr(fig, figcapture.DIRTY_SINCE_SAVE, None)
    try:
        with _PKG.pathgeom.keep_layout(fig, _PKG.axestraversal.ordered_axes(fig)[0]):
            fig.draw_without_rendering()
            size = fig.get_size_inches()
            if kwargs.get("bbox_inches") == "tight" or matplotlib.rcParams["savefig.bbox"]:
                box = fig.get_tightbbox()
                size = (box.width + 2, box.height + 2)
        dpi = kwargs.get("dpi") or matplotlib.rcParams["savefig.dpi"]
        dpi = fig.dpi if dpi == "figure" else float(dpi)
        return all(0 < side * dpi < _MAX_DEFERRED_PIXELS for side in size)
    except Exception:  # noqa: BLE001 —— 交给当场存，那里照原样抛给脚本
        return False
    finally:
        if dirty is False:
            setattr(fig, figcapture.DIRTY_SINCE_SAVE, False)


_LXML_MENTIONS: dict[str, bool] = {}


def _user_sources_mention_lxml() -> bool:
    """脚本、或已载入的用户本地模块的源码里提到 `lxml`：它可能在函数里才 import，模块表看不出来。"""
    files = {getattr(m, "__dict__", {}).get("__file__") for m in list(sys.modules.values())}
    files.add(SCRIPT_SOURCE)
    for file in files:
        if not isinstance(file, str):
            continue
        if file not in _LXML_MENTIONS:
            hit = False
            if file == SCRIPT_SOURCE or figcapture.is_user_source(file):
                try:
                    hit = b"lxml" in Path(file).read_bytes()
                except OSError:
                    hit = True
            _LXML_MENTIONS[file] = hit
        if _LXML_MENTIONS[file]:
            return True
    return False


def _positive(v) -> bool:
    return type(v) in (int, float) and 0 < v < 1e5


def _colour(v) -> bool:
    return v is None or (isinstance(v, str) and (v == "auto" or is_color_like(v)))


#: 推迟得起的参数，以及它的值怎样才算一定合法
_SAFE_KWARGS = {
    "dpi": lambda v: v is None or v == "figure" or _positive(v),
    "format": lambda v: v is None or isinstance(v, str),
    "bbox_inches": lambda v: v is None or v == "tight",
    "pad_inches": lambda v: v is None or v == 0 or _positive(v),
    "transparent": lambda v: v is None or type(v) is bool,
    "facecolor": _colour,
    "edgecolor": _colour,
}

#: 推迟得起的格式：matplotlib 自己就能写成；别的（pgf 要 LaTeX）可能当场失败，脚本要看得见
_DEFERRABLE = frozenset({"png", "pdf", "svg", "svgz", "eps", "ps", "jpg", "jpeg", "tif", "tiff"})


def _save_for_real(fig, fname, args, kwargs):
    """照原样存盘；失败照原样抛给调用方。渲染自己的置脏不算「脚本存后又改」（`mark_saved`）。

    自动布局在存盘时算出的位置存完即还原：编辑基础与不用副本时一样是没画过的图，否则导出会多排一遍（实测偏 0.1 mm）。"""
    _PKG.deferredsave.flush(force=True)  # 先补齐前面推迟的：可能是同一个文件
    dirty = getattr(fig, figcapture.DIRTY_SINCE_SAVE, None)
    try:
        with (
            _PKG.pathgeom.keep_layout(fig, _PKG.axestraversal.ordered_axes(fig)[0]),
            _PKG.writejournal.not_landing(),
            _PKG.deferredsave.saving(),
        ):
            return _REAL_SAVEFIG(fig, fname, *args, **kwargs)
    finally:
        if dirty is False:
            setattr(fig, figcapture.DIRTY_SINCE_SAVE, False)


def _save_into_overlay(fig, fname, args, kwargs) -> None:
    """脚本会读回自己存的文件时，把这次被拦截的 savefig 在暂存覆盖层里真写一份（ADR 0239 D1 第 1 条）。

    只在 `_reads_saved_files` 认出读回写法时才写：多渲染一遍要付真实的存盘时间，绝大多数脚本从不回头读。没认出 / 写失败都不改变
    任何事——账本照旧记着这次拦截，读回仍判 `safe_file_operation_blocked`、由 ADR 0127 的回退兜底。永不抛。"""
    if not writetripwire.overlay_active():
        return
    try:
        names = figcapture.savefig_effective_names(fname, kwargs, getattr(fig, "canvas", None))
        if len(names) != 1 or not _reads_saved_files(os.fsdecode(names[0])):
            return
        with writetripwire.saving_figure(names[0]) as part:
            if part is None:
                return
            # 渲染自己会把图置脏；原生 savefig 里这些都发生在「存盘那一刻」之前，不是脚本存后又改（`mark_saved`）
            dirty = getattr(fig, figcapture.DIRTY_SINCE_SAVE, None)
            try:
                _REAL_SAVEFIG(fig, part, *args, **kwargs)
            finally:
                if dirty is False:
                    setattr(fig, figcapture.DIRTY_SINCE_SAVE, False)
        if SESSION is not None:
            # 真渲染过：自动布局已按脚本这次存盘走过一遍，与 savefig 进缓冲区同一档（见 `pathgeom.stabilize_captured_layouts`）
            SESSION.passthrough_figures.add(id(fig))
    except Exception as exc:  # noqa: BLE001 —— 副本写不出来 = 与以前一样由账本判定
        print(f"[overlay] savefig 副本没有写成: {type(exc).__name__}", file=sys.stderr)


def _distrust_saved_copies(ledger, *, failed: bool) -> None:
    """脚本用过存图的副本、但保证不了别的读者也看到它（`writetripwire.saved_copies_unreliable`）→ 按读回被拦的图处理。"""
    if writetripwire.overlay_active() and writetripwire.saved_copies_unreliable(failed=failed):
        ledger.observe_saved()


#: 源文件 → 它有哪几类读回写法（`figcapture.saved_file_readers`）；每次 build 开始清空
_SAVED_READERS: dict[str, frozenset] = {}
_TEXT_FIGURE_EXTS = (".svg", ".eps", ".ps", ".pgf")


def _reset_saved_readers(script_source) -> None:
    """每次 build 开始：换成这次的脚本源，丢掉上一次扫过的结论（失败重试之间用户可能改了脚本或绘图库）。"""
    global SCRIPT_SOURCE
    SCRIPT_SOURCE = str(script_source)
    _SAVED_READERS.clear()
    _LXML_MENTIONS.clear()


def _reads_saved_files(target: str) -> bool:
    """脚本、或此刻已载入的用户本地模块里，有没有会读回 `target` 这类文件的写法。

    存图与后处理常常不在脚本正文，而在它 import 的公共绘图库里，所以看已载入的模块而不只看脚本；标准库、site-packages 与引擎自己不看。"""
    need = "text" if target.lower().endswith(_TEXT_FIGURE_EXTS) else "binary"
    # 直接读 `__dict__`：对惰性模块 `getattr` 会触发它真正的 import
    files = {getattr(m, "__dict__", {}).get("__file__") for m in list(sys.modules.values())}
    files.add(SCRIPT_SOURCE)
    for file in files:
        if not isinstance(file, str):
            continue
        kinds = _SAVED_READERS.get(file)
        if kinds is None:
            kinds = frozenset()
            if file == SCRIPT_SOURCE or figcapture.is_user_source(file):
                try:
                    kinds = frozenset(figcapture.saved_file_readers(Path(file).read_bytes()))
                except OSError:
                    pass
            _SAVED_READERS[file] = kinds
        if need in kinds:
            return True
    return False


def _wrap_paper_style_save(native_save):
    """`paper_style.save(fig, stem, ...)` 捷径（ADR 0098 §四，同时是 ADR 0094 §五.4 的前置修正）。

    以前整个换成一个只登记 stem 的 lambda：用户那份 `save` 从没执行，里面那句
    `savefig(bbox_inches="tight", ...)` 的参数看不见，经 `Figure.savefig` 的钩子也永远不触发。
    现在**照常调用用户那份 `save`**：先按 `stem` 认领（它里面一句 savefig 都没有也照样捕获，
    与以前一样），其间的每一次 savefig 被拦截、不落盘、记到这个 `stem` 名下。`save` 里的
    `plt.close(fig)`、建输出目录（沙盒里）、改样式照常发生——与 `python fig.py` 一致。
    `save` 不是可调用对象的图库照旧只登记（脚本在终端里调用它本来就会报错）。
    """
    if not callable(native_save):

        def _register_only(fig, stem, outdir="figures"):
            return SESSION.add_figure(stem, fig, figcapture.SOURCE_SAVEFIG)

        return _register_only

    def save(fig, stem, *args, **kwargs):
        global _SAVE_AS
        SESSION.add_figure(stem, fig, figcapture.SOURCE_SAVEFIG)
        prev, _SAVE_AS = _SAVE_AS, stem
        try:
            return native_save(fig, stem, *args, **kwargs)
        finally:
            _SAVE_AS = prev

    return save


#: 命令行参数解析库：`SystemExit` 从这些模块的帧里抛出来 = 脚本要参数而 Tavotto 没给。
#: 判帧的**模块来历**（`f_globals["__name__"]` 的顶级包名），不判文件路径——用户把脚本
#: 放在叫 `click/` 或 `fire/` 的目录里，路径分量就会撒谎（评审 #443）；也不判异常文本——
#: argparse 的 usage 是打到 stderr 的，异常对象里只有一个退出码 2。
_CLI_PARSER_MODULES = frozenset(
    {"argparse", "optparse", "getopt", "click", "typer", "docopt", "fire"}
)

#: 脚本以非零 `sys.exit` 结束时的两个稳定 code（ADR 0003 §5 加 code 不升版）。
#: 两者对用户是两件事：前者是「脚本要参数，Tavotto 不带参数运行」——出路是给默认值
#: 或 `tavotto run`；后者是「脚本自己 exit 了」——出路是去掉那句 exit。
SCRIPT_NEEDS_ARGUMENTS = "script_needs_arguments"
#: 脚本要输入而没有人能答（ADR 0099 §五）/ 有一问等到超时、脚本没接住 EOF（§三）。
SCRIPT_NEEDS_INPUT = "script_needs_input"
SCRIPT_INPUT_TIMEOUT = "script_input_timeout"
#: 脚本要读的文件不存在，且说得出是哪个（ADR 0106）：界面据此请用户指认，不是笼统的 script_error。
MISSING_INPUT = "missing_input"
SCRIPT_EXITED = "script_exited"
#: 登记的入口函数在脚本里已经不存在（脚本被改写、注册表里的 `entry` 没跟上），且入口没有在运行前被纠正过
#: （`engine/entryfresh` 才是纠正的唯一出处）。与脚本自己的 `AttributeError` 分开：这不是脚本的错。
SCRIPT_ENTRY_MISSING = "script_entry_missing"
#: 脚本文件本身不在了（被移动 / 删除，例如在一个只装了文档包的新目录里显式运行）。
#: 不能落成 `missing_dependency`：那会让界面让用户去「安装名为 plot 的包」。
SCRIPT_SOURCE_MISSING = "script_source_missing"
#: safe 档的守卫拦下了脚本的关键文件操作（删除 / 改名 / 写入真实图库，或被拦截不落盘的 savefig），
#: 脚本随后又观察了受影响的路径（P01a，ADR 0003）。结果可能与直接 Python 不同：不是完整成功。
FILE_OPERATION_BLOCKED = "safe_file_operation_blocked"
#: MCP 来源的 safe 运行里，脚本想写授权根之外（写入根绊线，#898）。**绊线不是沙盒**，盲区见 `writetripwire`。
#: 不属于 `execpolicy.BLOCKED_CODES`：它不会触发「换 native 重跑」的回退（native 没有绊线，换过去等于放行）。
WRITE_OUTSIDE_ROOTS = writetripwire.CODE
#: 脚本想写的文件夹没有写入权限（只读项目 / 只读卷），脚本因此没能写出它的输出文件。与父进程
#: `pool.OUTPUT_FOLDER_READ_ONLY_CODE` 同值（本模块不 import 兄弟模块）。
OUTPUT_FOLDER_READ_ONLY = "output_folder_read_only"
#: 这个解释器在 Tavotto 自己的会话缓存（本会话的 `out_dir` / `sandbox` / 输入会合目录）里建不了目录：一行用户代码
#: 都还没跑，不是脚本的问题，也不是项目文件夹的权限（TVD-B6MR：用别处带来的 Python 建的 venv，能读不能在
#: `%LOCALAPPDATA%` 里新建）。与父进程 `pool.INTERPRETER_CACHE_DENIED_CODE` 同值；出口是换回 Tavotto 自带的 Python。
INTERPRETER_CACHE_DENIED = "interpreter_cache_denied"
_WRITE_DENIED_ERRNOS = frozenset({errno.EROFS, errno.EACCES, errno.EPERM})


def _prepare_cache_dir(make) -> None:
    """build 开头、用户代码之前在本会话缓存里建目录；被系统拒绝（`PermissionError`）就报 `interpreter_cache_denied`。

    主语是「这个 worker 进程、用户代码之前、Tavotto 自己的缓存目录」：此刻失败与脚本无关，归 `script_error` 会把人引去改脚本。
    只认 `PermissionError`（Windows 的 WinError 5 / POSIX 的 EACCES、EPERM）；盘满之类别的 `OSError` 原样上抛。"""
    try:
        make()
    except PermissionError as exc:
        raise ProtocolError(
            INTERPRETER_CACHE_DENIED,
            f"这个 Python 没法在 Tavotto 的缓存里新建文件夹，脚本还没开始运行: {exc}",
            retryable=False,
            traceback_text=traceback.format_exc(),
        ) from exc


#: 脚本 build 期间**带写意图**的文件系统操作所碰的路径（原样字符串，与 `OSError.filename` 同一个写法）。
#: `OSError` 不带“是读还是写”：另一个账户 0700 目录里的输入 CSV，`open(..., "r")` 也是 EACCES，且
#: `lexists` 看不见它（目录进不去）。所以写意图在**失败现场**由审计钩子记下，分类时只认记过的路径。
#: 与 `writetripwire` 无关（那是 MCP 的越界绊线，另一个模块、另一套判据），这里只记、不拦。
#: 值是**事件发生那一刻**解成的绝对路径（`os.path.abspath`，用当时的 cwd）：脚本 `chdir` 进只读目录写、
#: 异常展开时又 `chdir` 回来，分类时再按现在的 cwd 解相对路径就指到了别处。
_WRITE_ATTEMPTS: dict[str, str] = {}
_WRITE_ATTEMPTS_CAP = 512
_write_recording = False
_write_hook_installed = False
_WRITE_OPEN_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
#: 非 `open` 的变更事件 → 带路径的参数下标
_WRITE_MUTATION_EVENTS = {
    "os.mkdir": (0,),
    "os.rename": (0, 1),
    "os.remove": (0,),
    "os.rmdir": (0,),
    "os.truncate": (0,),
    "os.symlink": (1,),
    "os.link": (0, 1),
    "shutil.copyfile": (1,),
    "shutil.move": (0, 1),
    "shutil.rmtree": (0,),
}


def _note_write_path(value) -> None:
    if isinstance(value, bytes):
        try:
            value = os.fsdecode(value)
        except (UnicodeError, ValueError):
            return
    elif isinstance(value, os.PathLike):
        try:
            value = os.fspath(value)
        except TypeError:
            return
        if isinstance(value, bytes):
            return
    if not isinstance(value, str) or not value:
        return
    try:
        absolute = os.path.abspath(value)
    except (OSError, ValueError):
        return
    if len(_WRITE_ATTEMPTS) >= _WRITE_ATTEMPTS_CAP:
        _WRITE_ATTEMPTS.pop(next(iter(_WRITE_ATTEMPTS)), None)
    _WRITE_ATTEMPTS[value] = absolute


def _write_attempt_hook(event, args):
    if not _write_recording:
        return
    try:
        if event == "open":
            path, mode, flags = args[0], args[1], args[2]
            write = (isinstance(mode, str) and any(c in mode for c in "wax+")) or (
                isinstance(flags, int) and bool(flags & _WRITE_OPEN_FLAGS)
            )
            if write:
                _note_write_path(path)
        elif event in _WRITE_MUTATION_EVENTS:
            for i in _WRITE_MUTATION_EVENTS[event]:
                if i < len(args):
                    _note_write_path(args[i])
    except Exception:  # noqa: BLE001 — 审计钩子里的任何异常都不许影响脚本
        return


def _record_write_attempts(on: bool) -> None:
    """脚本 build 的括号：`True` 清空旧记录并开始记，`False` 停止（记录留到分类用）。钩子装上摘不掉（PEP 578），关着时零开销。"""
    global _write_recording, _write_hook_installed
    if on:
        _WRITE_ATTEMPTS.clear()
        if not _write_hook_installed:
            sys.addaudithook(_write_attempt_hook)
            _write_hook_installed = True
    _write_recording = on


def _write_denied_by_folder(
    exc: BaseException, write_attempts: "dict[str, str] | frozenset[str]" = frozenset()
) -> bool:
    """异常链里有没有一次「文件夹不让写」：`OSError`（EROFS / EACCES / EPERM）带文件名，
    且**接收这个文件的文件夹**此刻确实没有写入权限。

    判据的主语是**文件夹**，不是异常类型：`PermissionError` 也是「读不了某个文件」的脸（那是
    `import_folder_unreadable` / 用户自己的权限问题，换环境没用也不是只读项目）。所以：

    * `EROFS` 本身就是只读卷，直接算；
    * `EACCES` / `EPERM` 先要有**写意图**：这个文件名在 `write_attempts`（失败现场由审计钩子记下的带写意图的
      操作）里；没有就不声称是输出失败（读不了另一个账户目录里的输入文件也是 EACCES）。然后要求父文件夹对当前账户
      `W_OK` 为假，**并且**目标若已存在则必须是可读的——存在却读不了 = 读失败；
    * 没有文件名（C 扩展里丢了）判不了，不算。
    """
    seen = 0
    cur: BaseException | None = exc
    while cur is not None and seen < 16:
        if isinstance(cur, OSError) and cur.errno in _WRITE_DENIED_ERRNOS:
            # `os.replace(可写临时文件, 只读目录/x)`：filename 是源、filename2 才是被拒的目标——两个都要看
            for raw in (cur.filename, getattr(cur, "filename2", None)):
                name = raw
                if isinstance(name, bytes):
                    try:
                        name = os.fsdecode(name)
                    except (UnicodeError, ValueError):
                        name = None
                if not (isinstance(name, str) and name):
                    continue
                if cur.errno == errno.EROFS:
                    return True
                if name not in write_attempts:
                    continue
                # 用记录写意图那一刻解出的绝对路径，不在分类时再按（可能已恢复的）cwd 解
                recorded = write_attempts[name] if isinstance(write_attempts, dict) else name
                path = Path(recorded)
                parent = path.parent if str(path.parent) else Path(".")
                try:
                    exists = os.path.lexists(path)
                    readable = (not exists) or os.access(path, os.R_OK)
                    if readable and not os.access(parent, os.W_OK | os.X_OK):
                        return True
                except OSError:
                    pass
        cur = cur.__cause__ or cur.__context__
        seen += 1
    return False


#: 载荷里的「该走哪条执行路径」：保留文件语义（native bridge / `tavotto run`）。字符串是桌面侧
#: 接入依据；`adapter_available` 只说「这个 build 失败之后，桌面界面是否已经会自动换那条路径重跑」——
#: 终端里的 `tavotto run` 一直可用，但自动回退没接通之前这个值保持 false（不承诺没接通的东西）。
REQUIRED_EXECUTION_FILE_SEMANTICS = "preserve_file_semantics"


def _raised_by_cli_parser(exc: BaseException) -> bool:
    """`SystemExit` 是不是参数解析库**自己**抛的——只看抛出点（最内层）那一帧。

    看整条栈会把「控制流经过了 click」当成「click 退出的」：一个无参数的 click 命令，
    用户回调里 `sys.exit(7)`，栈里也有好几层 `click.core`（评审 #443）。argparse 的
    `parser.error()` → `self.exit(2)` → `sys.exit` 最内层在 `argparse`；click 的用法错误
    在 `click.core.main` 里 `sys.exit(e.exit_code)`，同样在最内层。
    """
    tb = exc.__traceback__
    if tb is None:
        return False
    while tb.tb_next is not None:
        tb = tb.tb_next
    module = str(tb.tb_frame.f_globals.get("__name__") or "")
    return module.split(".")[0] in _CLI_PARSER_MODULES


def _argparse_failure_kind(exc: BaseException) -> str | None:
    """argparse 自己报的错是哪一类——**只在有实际解析证据时才分**，否则 None（普通 `sys.exit(2)` 不猜）。

    证据 = 栈上真有 `argparse.ArgumentParser.error` 那一帧，且它的 `message` 局部变量是 argparse 自己的
    固定句式。不读 stderr、不重跑解析器、不调 `--help`。argparse 被翻译成别的语言时句式对不上 → None。
    返回值只是类别（`missing_required` / `invalid_value` / `unknown`），不含参数值。"""
    tb = exc.__traceback__
    while tb is not None:
        frame = tb.tb_frame
        if (
            frame.f_code.co_name == "error"
            and str(frame.f_globals.get("__name__") or "") == "argparse"
        ):
            message = frame.f_locals.get("message")
            if isinstance(message, str):
                if message.startswith("the following arguments are required"):
                    return "missing_required"
                if message.startswith("unrecognized arguments"):
                    return "unknown"
                if "invalid choice" in message or " invalid " in message or "expected " in message:
                    return "invalid_value"
            return None
        tb = tb.tb_next
    return None


def _script_parser_error_message(exc: BaseException) -> str | None:
    """这次 `SystemExit` 若是**用户代码**直接调的 `ArgumentParser.error(message)`，回那个 message；否则 None。

    主语是调 `error` 的那一帧：argparse 解析时自己报错（缺必填、未知参数、取值不对）是 `argparse` 模块里的
    `parse_known_args` 一族在调，不算；脚本 `parse_args()` 之后自己查数据、`parser.error("找不到 …")` 才算。
    只看栈帧与局部变量，不看文字句式（argparse 被翻译也一样判），不读 stderr。"""
    tb = exc.__traceback__
    caller = None
    while tb is not None:
        frame = tb.tb_frame
        if (
            frame.f_code.co_name == "error"
            and str(frame.f_globals.get("__name__") or "") == "argparse"
        ):
            if caller is None or str(caller.f_globals.get("__name__") or "") == "argparse":
                return None
            message = frame.f_locals.get("message")
            return message if isinstance(message, str) else None
        caller = frame
        tb = tb.tb_next
    return None


def _script_exit_error(
    exc: SystemExit, *, argv_count: int = 0, argv_check: bool = False
) -> ProtocolError:
    """用户脚本以非零 `sys.exit` 结束 → 结构化错误（进程不退出）。

    `SystemExit` 不是 `Exception`：不接住的话它会穿过 `ensure_built`，落到主循环
    那条给协议 `shutdown` 用的 `except SystemExit: break` 上——worker 悄无声息地
    退出，上层只看得到管道 EOF，报成「渲染进程崩溃」，而 worker.log 里最后两行
    其实是 argparse 的 `usage: …`（#435 一族里最常见的形状）。
    """
    # message 会进 app.log、再随诊断包出门：`sys.exit("patient-123 …")` 的载荷是用户的
    # 文字，不进 message（评审 #443 第十三轮）；它原样在 traceback 区的 `SystemExit: …`
    # 那一行，用户自己看得到。message 里只写 CPython 真正用的退出状态。
    status = _exit_status(exc.code)
    call = f"sys.exit({exc.code})" if isinstance(exc.code, int) else "sys.exit(<一段文字>)"
    # `argv_check`：脚本自己数 `sys.argv`、不够就退出（TVD-VB36，判据 `figcapture.exit_controlled_by_argv`）——
    # 与解析库退出同一个答案：界面据此给「运行参数」。没有解析库，就没有 `parse_kind`
    if _raised_by_cli_parser(exc) or argv_check:
        extra = {"exit_code": status}
        kind = _argparse_failure_kind(exc)
        if kind is not None:
            extra["parse_kind"] = kind
        if argv_count:
            # T03：用户给了精确 token，脚本自己的解析器仍然拒绝——这是"你给的参数不对"，不是"没给参数"。
            # 码不变（旧客户端照旧当"需要参数"处理），message / extra 如实说；参数值不进 message。
            extra["argv_count"] = argv_count
            return ProtocolError(
                SCRIPT_NEEDS_ARGUMENTS,
                f"脚本自己的参数解析器拒绝了 Tavotto 传给它的 {argv_count} 个参数，解析以 {call} 结束。"
                "检查参数是否与脚本要求一致（Tavotto 按你给的 token 原样传入，没有改动）。",
                retryable=False,
                traceback_text=traceback.format_exc(),
                extra=extra,
            )
        return ProtocolError(
            SCRIPT_NEEDS_ARGUMENTS,
            f"脚本要求命令行参数，而 Tavotto 运行脚本时不带任何参数（sys.argv 只有脚本"
            f"自己），参数解析于是以 {call} 结束。给这些参数写默认值，"
            "或用 `tavotto run -- python 脚本.py 参数…` 让 Tavotto 跟着你自己的命令跑。",
            retryable=False,
            traceback_text=traceback.format_exc(),
            extra=extra,
        )
    return ProtocolError(
        SCRIPT_EXITED,
        f"脚本调用了 {call} 提前结束。Tavotto 要的是脚本跑完后留在内存里的 "
        "Figure——去掉那句 exit，或改成只在出错时 exit。",
        retryable=False,
        traceback_text=traceback.format_exc(),
        extra={"exit_code": status},
    )


def _script_frame_lines(exc: BaseException, script) -> list[int]:
    """异常回溯里属于用户脚本文件的每一帧的行号，由外到内；读不到是空列表。"""
    try:
        want = os.path.normcase(os.path.realpath(str(script)))
        lines: list[int] = []
        tb = exc.__traceback__
        while tb is not None:
            name = tb.tb_frame.f_code.co_filename
            if os.path.normcase(os.path.realpath(name)) == want:
                lines.append(tb.tb_lineno)
            tb = tb.tb_next
        return lines
    except (OSError, ValueError):
        return []


def _script_frame_line(exc: BaseException, script) -> int | None:
    """异常回溯里**最内层**属于用户脚本文件的那一帧的行号（退出在脚本哪一行）；找不到是 None。"""
    lines = _script_frame_lines(exc, script)
    return lines[-1] if lines else None


#: 出错位置的代码片段：行号前后各取几行、每行最多几个字符、最多读多少字节（脚本里内嵌几十 MB 数据表也是常见写法，
#: 不能为了摘五行把整份脚本读进内存）。
_SITE_RADIUS = 2
_SITE_LINE_CHARS = 200
_SITE_READ_BYTES = 4_000_000
_SITE_EXCEPTION = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")


def _script_site_line(exc: BaseException, script) -> int | None:
    """出错行号：用户脚本文件里最内层那一帧；`SyntaxError` / `IndentationError` 没有脚本帧（解析阶段就出错），
    行号在异常自己的 `lineno`，且只在 `filename` 就是这份脚本时才认。找不到是 None。"""
    line = _script_frame_line(exc, script)
    if line:
        return line
    if isinstance(exc, SyntaxError) and isinstance(exc.lineno, int) and exc.lineno > 0:
        try:
            name = exc.filename
            same = bool(name) and os.path.normcase(os.path.realpath(str(name))) == os.path.normcase(
                os.path.realpath(str(script))
            )
        except (OSError, ValueError):
            same = False
        return exc.lineno if same else None
    return None


def _script_site_excerpt(script, line: int) -> list[dict]:
    """脚本第 `line` 行前后各 `_SITE_RADIUS` 行：`[{"n": 行号, "text": 文字}]`。有界读取（字节与每行字符都封顶），
    读不到 / 行号落在读取范围之外是空列表，从不抛。"""
    first = max(1, line - _SITE_RADIUS)
    last = line + _SITE_RADIUS
    out: list[dict] = []
    try:
        with open(script, "rb") as fh:
            consumed = 0
            for n in range(1, last + 1):
                raw = fh.readline(_SITE_READ_BYTES - consumed + 1)
                consumed += len(raw)
                if not raw or consumed > _SITE_READ_BYTES:
                    break
                if n < first:
                    continue
                text = raw.decode("utf-8", errors="replace").rstrip("\r\n").rstrip()
                if len(text) > _SITE_LINE_CHARS:
                    text = text[:_SITE_LINE_CHARS] + "…"
                out.append({"n": n, "text": text})
    except (OSError, ValueError):
        return []
    return out if out and out[-1]["n"] >= line >= out[0]["n"] else []


def _script_site_fact(exc: BaseException, script, *, sensitive: bool) -> dict:
    """脚本出错现场：`{"script_site": {"exception": 类型名, "line": 行号, "excerpt": [{n, text}]}}`，认不出的键不带。

    只给本机界面（`pool.recovery_params` → 失败卡与「复制修复说明」）。`excerpt` 是**用户源码**，所以敏感运行
    （argv 含口令）一律不带；它也不进遥测、诊断包（白名单逐字段挑，不读 `error.params`）。任何意外都当没有，
    绝不盖掉原来的脚本错误。"""
    try:
        site: dict = {}
        name = type(exc).__name__
        if _SITE_EXCEPTION.fullmatch(name):
            site["exception"] = name
        line = _script_site_line(exc, script)
        if line:
            site["line"] = line
            if not sensitive:
                excerpt = _script_site_excerpt(script, line)
                if excerpt:
                    site["excerpt"] = excerpt
        return {"script_site": site} if site else {}
    except Exception:  # noqa: BLE001
        return {}


def _script_error_message(exc: BaseException, script) -> str:
    """用户脚本抛异常的一句话：`脚本执行失败: <类型>: <文字>（第 N 行）`。

    只丢类型会让两个入口的第一行都读不出是哪一种错；行号是用户脚本文件里最内层那一帧的
    （找不到就不写，不拿库里的行号冒充）。前缀不变——下游只认前缀之后是「用户自己的字」。
    """
    detail = str(exc)
    text = f"脚本执行失败: {type(exc).__name__}" + (f": {detail}" if detail else "")
    line = _script_frame_line(exc, script)
    return f"{text}（第 {line} 行）" if line else text


def _argv_failure_site(exc: BaseException, script, supplied: list[str], expected_argv: list[str]):
    """The failing instruction of the entry script, while this run's argv is untouched.

    Returns ``(frame, instructions, pos)`` or None. Shared by the argv classifiers
    below: argv must still be the very list the worker installed, with the same
    contents; the innermost frame must be the entry script, stopped exactly at the
    failing instruction (a finally block that ran since would move it), and no
    unwound script frame may have executed after the failure either.
    """
    if type(sys.argv) is not list or sys.argv is not expected_argv:
        return None
    if not all(type(value) is str for value in sys.argv):
        return None
    if sys.argv != [str(script), *supplied]:
        return None
    tb = exc.__traceback__
    if tb is None:
        return None
    wanted = os.path.normcase(os.path.realpath(str(script)))
    reached_script = False
    while tb.tb_next is not None:
        # A finally block can change argv and restore it after the failing
        # instruction, even in a helper called by the script. Reject any
        # unwound frame after entering the script if it has since executed.
        reached_script |= (
            os.path.normcase(os.path.realpath(tb.tb_frame.f_code.co_filename)) == wanted
        )
        if reached_script and tb.tb_frame.f_lasti != tb.tb_lasti:
            return None
        tb = tb.tb_next
    frame = tb.tb_frame
    if (
        os.path.normcase(os.path.realpath(frame.f_code.co_filename)) != wanted
        or frame.f_lasti != tb.tb_lasti
    ):
        return None
    instructions = list(dis.get_instructions(frame.f_code))
    pos = next((i for i, op in enumerate(instructions) if op.offset == tb.tb_lasti), -1)
    if pos < 1:
        return None
    return frame, instructions, pos


def _loads_run_argv(frame, instructions, base: int, pos: int) -> bool:
    """`instructions[base]` pushes this run's argv list and nothing jumps into `base..pos`.

    Two shapes: `sys.argv` (`LOAD_ATTR argv` on a load bound to the `sys` module) and
    an imported alias (`from sys import argv as args`: a load bound to the argv list).
    Another branch may jump straight to the attribute or a later instruction with a
    different object already on the stack, so any jump target there is ambiguous.
    """

    def binding(load):
        name = load.argval
        if not isinstance(name, str):
            return None
        if load.opname in (
            "LOAD_NAME",
            "LOAD_FAST",
            "LOAD_FAST_CHECK",
            "LOAD_FAST_BORROW",
            "LOAD_DEREF",
        ):
            if name in frame.f_locals:
                return frame.f_locals[name]
            if load.opname != "LOAD_NAME":
                return None
        if load.opname in ("LOAD_NAME", "LOAD_GLOBAL"):
            return frame.f_globals.get(name)
        return None

    load = instructions[base]
    if load.opname == "LOAD_ATTR" and load.argval == "argv" and base >= 1:
        if any(op.is_jump_target for op in instructions[base : pos + 1]):
            return False
        return binding(instructions[base - 1]) is sys
    # For an imported argv alias, the base load must likewise be executed;
    # a jump to a later instruction makes the operand ambiguous.
    if any(op.is_jump_target for op in instructions[base + 1 : pos + 1]):
        return False
    return binding(load) is sys.argv


def _is_const_load(op) -> bool:
    return op.opname in ("LOAD_CONST", "LOAD_SMALL_INT")


def _direct_argv_index_error(
    exc: BaseException, script, supplied: list[str], expected_argv: list[str]
) -> bool:
    """Prove the failing subscription is a direct read of this run's argv list.

    Inspect the actual failing instruction, not a matching source line: another
    list or a second subscript on the same line can raise the same IndexError.
    Unknown bytecode, changed argv, dynamic indices and helper frames stay
    ordinary script errors. Nothing evaluates the user's source or arguments.
    """
    try:
        if type(exc) is not IndexError:
            return False
        site = _argv_failure_site(exc, script, supplied, expected_argv)
        if site is None:
            return False
        frame, instructions, pos = site
        if pos < 2:
            return False
        op = instructions[pos]
        if op.opname != "BINARY_SUBSCR" and not (op.opname == "BINARY_OP" and op.argrepr == "[]"):
            return False
        index_op = instructions[pos - 1]
        if not _is_const_load(index_op) or type(index_op.argval) is not int:
            return False
        index = index_op.argval
        if -len(sys.argv) <= index < len(sys.argv):
            return False
        return _loads_run_argv(frame, instructions, pos - 2, pos)
    except Exception:  # noqa: BLE001 — failure to classify must preserve the original error
        return False


def _argv_unpack_operand(instructions, pos: int):
    """Where `UNPACK_SEQUENCE` at `pos` got its operand: `(base, slice | None)` or None.

    Only `sys.argv` itself or one constant two-bound slice of it (`sys.argv[1:4]`,
    `[1:]`, `[-2:]`) — the bytecode shapes of CPython 3.10/3.11 (`BUILD_SLICE` +
    `BINARY_SUBSCR`), 3.12/3.13 (`BINARY_SLICE`) and 3.14 (folded constant slice +
    `BINARY_OP []`). `base` is the index of the instruction that pushes the list.
    """
    prev = instructions[pos - 1]

    def bound(op):
        return _is_const_load(op) and (op.argval is None or type(op.argval) is int)

    # 3.14: LOAD_CONST slice(a, b, None); BINARY_OP []
    if prev.opname == "BINARY_OP" and prev.argrepr == "[]" and pos >= 3:
        const = instructions[pos - 2]
        if _is_const_load(const) and type(const.argval) is slice:
            s = const.argval
            if s.step is None and all(v is None or type(v) is int for v in (s.start, s.stop)):
                return pos - 3, s
            return None
    # 3.12 / 3.13: LOAD_CONST a; LOAD_CONST b; BINARY_SLICE
    if prev.opname == "BINARY_SLICE" and pos >= 4:
        lo, hi = instructions[pos - 3], instructions[pos - 2]
        if bound(lo) and bound(hi):
            return pos - 4, slice(lo.argval, hi.argval)
        return None
    # 3.10 / 3.11: LOAD_CONST a; LOAD_CONST b; BUILD_SLICE 2; BINARY_SUBSCR
    if (
        prev.opname == "BINARY_SUBSCR" or (prev.opname == "BINARY_OP" and prev.argrepr == "[]")
    ) and pos >= 5:
        build = instructions[pos - 2]
        lo, hi = instructions[pos - 4], instructions[pos - 3]
        if build.opname == "BUILD_SLICE" and build.argval == 2 and bound(lo) and bound(hi):
            return pos - 5, slice(lo.argval, hi.argval)
        return None
    if prev.opname in ("BINARY_OP", "BINARY_SLICE", "BINARY_SUBSCR"):
        return None
    # `script, a, b = sys.argv`
    return pos - 1, None


def _direct_argv_unpack_error(
    exc: BaseException, script, supplied: list[str], expected_argv: list[str]
) -> bool:
    """Prove the failing unpack took too few values straight from this run's argv.

    `data, work, out = sys.argv[1:4]` without arguments raises ValueError, not
    IndexError. Same evidence rules as `_direct_argv_index_error`: the actual
    failing `UNPACK_SEQUENCE` of the entry script, its operand `sys.argv` (or one
    constant slice of it) loaded on a straight path, argv untouched. "Too few" is
    recomputed from argv and the unpack count, never parsed from the message, and
    it only counts when more arguments can fix it (a slice whose bounds can never
    hold that many values, or too many values, stays an ordinary script error).
    """
    try:
        if type(exc) is not ValueError:
            return False
        site = _argv_failure_site(exc, script, supplied, expected_argv)
        if site is None:
            return False
        frame, instructions, pos = site
        op = instructions[pos]
        if op.opname != "UNPACK_SEQUENCE" or type(op.arg) is not int:
            return False
        count = op.arg
        operand = _argv_unpack_operand(instructions, pos)
        if operand is None:
            return False
        base, window = operand
        if base < 0:
            return False
        if window is None:
            got = len(sys.argv)
        else:
            got = len(sys.argv[window])
            # Would some longer argv give exactly `count` values? The length is not
            # monotonic (`[-2:2]` grows, then shrinks), but each bound only changes
            # behaviour where argv length equals its magnitude, so between those
            # breakpoints the length is monotone and moves by at most one per added
            # argument: every value between the lengths at two consecutive points is
            # reached. Past the last breakpoint it is monotone for good: constant,
            # growing by one per argument, or shrinking to zero within `max(bounds)`
            # more — so one far point `max(bounds) + count + 1` beyond settles it.
            bounds = [abs(v) for v in (window.start, window.stop) if v is not None]
            first = len(sys.argv) + 1
            last = max([first, *bounds]) + max(bounds, default=0) + count + 1
            points = sorted({first, last, *(b for b in bounds if first <= b <= last)})
            sizes = [len(range(*window.indices(n))) for n in points]
            if not any(min(a, b) <= count <= max(a, b) for a, b in zip(sizes, sizes[1:] or sizes)):
                return False
        if got >= count:
            return False
        return _loads_run_argv(frame, instructions, base, pos)
    except Exception:  # noqa: BLE001 — failure to classify must preserve the original error
        return False


def _blocked_operations_error(
    ops: list[dict],
    *,
    cause: BaseException | None = None,
    fidelity: dict | None = None,
) -> ProtocolError:
    """守卫拦下的关键操作 + 脚本随后的观察 → 结构化错误。message 与载荷只有操作类别，没有路径
    （message 会进 app.log 与诊断包）。不自动换环境重跑、不改脚本、不原地放行。
    `fidelity` 是账本的 `summary()`（闭集枚举 + 计数）：失败的 build 没有回执，诊断从这里取证。"""
    names = ", ".join(o["op"] for o in ops)
    return ProtocolError(
        FILE_OPERATION_BLOCKED,
        f"脚本做了 Tavotto 安全模式不会真正执行的文件操作（{names}），随后又读取了受影响的路径，"
        "得到的结果可能与直接用 Python 运行不同，所以这次不算成功。"
        "Tavotto 没有改你的脚本，也没有换环境重跑；这类脚本需要按真实文件运行——"
        "终端里的 `tavotto run -- python 脚本.py` 就是这样跑的。",
        retryable=False,
        traceback_text=traceback.format_exc() if cause is not None else "",
        extra={
            "operations": ops,
            "required_execution": REQUIRED_EXECUTION_FILE_SEMANTICS,
            "adapter_available": False,
            **({"fidelity": fidelity} if fidelity is not None else {}),
        },
    )


def _write_outside_roots_error(found: list[dict]) -> ProtocolError:
    """写入根绊线的终局：稳定码 + 相对化的路径（项目根为基，不暴露无关的绝对路径）。

    message 会进 app.log 与诊断包：只有第一条越界的相对展示，没有授权根列表；脚本源码与路径外的内容一个字都不带。"""
    first = found[0]
    return ProtocolError(
        WRITE_OUTSIDE_ROOTS,
        f"脚本想写已授权工作区之外的位置（{first['path']}），所以这次没有运行完。"
        "经 MCP 运行的脚本只能写到工作区内——改成写到项目内，或请用户在 Tavotto 窗口里自己运行。",
        retryable=False,
        traceback_text=traceback.format_exc() if sys.exc_info()[0] is not None else "",
        extra={
            "path": first["path"],
            "event": first["event"],
            "attempts": [dict(v) for v in found],
        },
    )


#: 重放到口令那一问而没人能答（`inputbroker.REASON_MASKED_INPUT_REQUIRED`；本模块不 import 兄弟模块，按值比）
_REASON_MASKED_INPUT_REQUIRED = "secret_required"


def _needs_input_error(exc) -> ProtocolError:
    """脚本要输入而没有人能答 → 结构化错误（ADR 0099 §五）。提示原文进 message：CLI / MCP 读的就是这一句。"""
    what = exc.prompt.strip() or "（读取标准输入）"
    if exc.reason == _REASON_MASKED_INPUT_REQUIRED:
        message = (
            f"脚本需要重新输入口令：{what}。Tavotto 不保存口令，请在 Tavotto 界面里运行并重新输入。"
        )
    else:
        message = f"脚本需要输入：{what}，请在 Tavotto 界面里运行一次这个脚本并作答。"
    return ProtocolError(
        SCRIPT_NEEDS_INPUT,
        message,
        retryable=False,
        traceback_text=traceback.format_exc(),
        # `input_kind`：读取方式（getpass = 口令）。MCP 桥据此给 `input.secret`，首问的 getpass 也不例外
        extra={"prompt": exc.prompt, "reason": exc.reason, "input_kind": exc.kind},
    )


def _exit_status(code) -> int:
    """`SystemExit.code` → 进程真正会用的退出状态（CPython `handle_system_exit` 的规则）：
    None → 0，整数原样，其它载荷打印到 stderr 后以 1 退出。"""
    if code is None:
        return 0
    if isinstance(code, int):
        return code
    return 1


@contextlib.contextmanager
def _real_output():
    global _intercept
    _intercept = False
    try:
        yield
    finally:
        _intercept = True


_MODULE_NAME_RE = re.compile(
    r"[A-Za-z_][A-Za-z0-9_]{0,99}"
)  # 顶层包名；带点的是已装包的子模块，不算缺依赖
#: 读入口脚本源码做静态 import 归因的上限；超过即视为不可归因（只带分类、不带模块名）。
_STATIC_IMPORT_SCAN_LIMIT = 1_000_000


def _static_import_roots(script: Path) -> frozenset[str]:
    """入口脚本源码里静态 `import x` / `from x import …` 的顶层包名；读不了 / 太大 / 解析失败回空集。

    只读、不执行。绝对导入才算（`from . import y` 的 level > 0 不是第三方包）。"""
    try:
        with open(script, "rb") as fh:
            raw = fh.read(_STATIC_IMPORT_SCAN_LIMIT + 1)
        if len(raw) > _STATIC_IMPORT_SCAN_LIMIT:
            return frozenset()
        tree = ast.parse(raw.decode("utf-8", errors="replace"))
    except (OSError, SyntaxError, ValueError, RecursionError, MemoryError):
        return frozenset()
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(a.name.split(".", 1)[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            roots.add(node.module.split(".", 1)[0])
    return frozenset(roots)


_PRIVATE_OUTPUT_NOTICE = "[sensitive run: script output omitted]\n"


# A separate interpreter is essential: native extensions can write while holding
# the worker's GIL, which would deadlock a Python-thread drainer on a full pipe.
# No user bytes/keys are in this program or its command line. It owns no secrets.
_PRIVATE_OUTPUT_DRAINER = r"""
import os, sys, threading, time
parent = int(sys.argv[1])
done = threading.Event()
if os.name == "nt":
    import ctypes
    kernel = ctypes.windll.kernel32
    kernel.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
    kernel.OpenProcess.restype = ctypes.c_void_p
    kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    kernel.WaitForSingleObject.restype = ctypes.c_ulong
    handle = kernel.OpenProcess(0x100000, False, parent)
    def alive():
        return bool(handle) and kernel.WaitForSingleObject(handle, 0) == 258
else:
    def alive():
        return os.getppid() == parent

def drain():
    last = -float("inf")
    try:
        while os.read(0, 8192):
            now = time.monotonic()
            if now - last >= 0.25:
                os.write(1, b"[sensitive run: script output omitted]\n")
                last = now
    except OSError:
        pass
    finally:
        done.set()

threading.Thread(target=drain, daemon=True).start()
while not done.wait(0.25):
    if not alive():
        os._exit(0)
"""


def _stop_output_drainer(proc) -> None:
    if proc is None:
        return
    if proc.poll() is None:
        proc.terminate()
    try:
        proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=2)


def _sync_win32_std_handles(*pairs: tuple[int, int]) -> None:
    """Point Win32 standard handles at the CRT fds just ``dup2``'d (no-op off Windows).

    CRT descriptors and Win32 standard handles are separate; ``Popen`` (stdout=None)
    and native libraries inherit/use the latter directly.
    """
    if os.name != "nt":
        return
    import ctypes  # noqa: PLC0415
    import msvcrt  # noqa: PLC0415

    set_handle = ctypes.windll.kernel32.SetStdHandle
    set_handle.argtypes = [ctypes.c_ulong, ctypes.c_void_p]
    set_handle.restype = ctypes.c_int
    for kind, fd in pairs:
        if not set_handle(kind, msvcrt.get_osfhandle(fd)):
            raise OSError("Cannot redirect a standard handle")


def _detach_public_stdout() -> None:
    """公开的 fd 1 / Win32 标准输出改指 stderr（worker.log）；协议此前已 dup 到私有不可继承 fd。

    TVD-5J0Y：`sys.stdout` 在 build 期间只是 Python 层被 `redirect_stdout` 换掉，OS 层的 fd 1 仍是
    协议管道——脚本 `subprocess.run(...)`（不 capture）起的子进程、C 扩展直接写 fd 1，内容都落进
    协议管道，父进程读到一行非 JSON → protocol_mismatch。敏感运行早已这样处理（见
    `_suppress_sensitive_output`），普通运行同一条纪律，只是去向是 worker.log 而不是丢弃管道。
    """
    sys.stdout.flush()
    os.dup2(2, 1)
    _sync_win32_std_handles((-11, 1))


def _suppress_sensitive_output():
    """Discard fd 1/2 in bounded chunks, preserving content-free output activity.

    Protection lasts through deferred draws, native writes and inherited child
    output. The helper checks parent liveness even if a user subprocess keeps a
    pipe writer open; normal worker shutdown also explicitly terminates/reaps it.
    """
    sys.stdout.flush()
    sys.stderr.flush()
    proc = subprocess.Popen(
        [sys.executable, "-I", "-S", "-u", "-c", _PRIVATE_OUTPUT_DRAINER, str(os.getpid())],
        stdin=subprocess.PIPE,
        stdout=sys.stderr,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        creationflags=runtime.CREATE_NO_WINDOW,
    )
    try:
        os.dup2(proc.stdin.fileno(), 1)
        os.dup2(proc.stdin.fileno(), 2)
        _sync_win32_std_handles((-11, 1), (-12, 2))
    except BaseException:
        _stop_output_drainer(proc)
        raise
    finally:
        proc.stdin.close()
    return proc


def _installed_file_hooks():
    """Keep only the worker's own installed file wrappers, never an unguarded original.

    A failed script may replace a public function. The next attempt must enter
    through the same guarded surface, including Path.unlink and the input readers.
    """
    owners = (builtins, io, os, os.path, glob, Path, shutil)
    datasource = getattr(sys.modules.get("numpy.lib._datasource"), "DataSource", None)
    if datasource is not None:
        owners += (datasource,)
    sources = (globals(), vars(figcapture), vars(writetripwire))
    return tuple(
        (owner, name, fn)
        for owner in owners
        for name, fn in vars(owner).items()
        if isinstance(fn, FunctionType) and any(fn.__globals__ is source for source in sources)
    )


class Worker(wireproto.V1Handler):
    """safe 档执行侧：**怎么把用户脚本跑起来**（沙盒 / 守卫 / argv / 拦截）。

    Figure 到手之后的一切交给 `SafeSession`（`figsession`），信封分派交给
    `wireproto.V1Handler`——两者都与 native bridge 共用同一份实现。
    """

    def __init__(self, args):
        self.task_kind = getattr(args, "task", None)
        self.script = Path(args.script).resolve() if args.script else None
        #: 影子脚本（`--script-source`）：用户项目里**没有**这个文件（校验运行不往用户项目写任何东西），
        #: 字节来自这个路径，而 `__file__` / traceback / `sys.argv[0]` 仍是 `self.script`（项目里它将来所在的位置）。
        #: 没给 = 就是 `self.script`（旧行为逐字节不变）。
        source = getattr(args, "script_source", None)
        self.script_source = Path(source).resolve() if source else self.script
        self.figures_dir = Path(args.figures_dir).resolve()
        guard_root = getattr(args, "guard_root", None)
        #: 守卫不许碰的项目：在副本里跑（ADR 0255）时是原项目，否则就是 `figures_dir`
        self.guard_root = Path(guard_root).resolve() if guard_root else self.figures_dir
        self.out_dir = Path(args.out_dir).resolve()
        self.sandbox = Path(args.sandbox).resolve()
        #: 脚本的工作目录（ADR 0047）：默认就是沙盒；`--cwd` 给了就是脚本
        #: 自己所在的目录。写入边界的**参照**始终是沙盒 / 图库目录，守卫不变。
        self.workdir = Path(args.cwd).resolve() if getattr(args, "cwd", None) else None
        self.entry = args.entry
        #: 按模块运行这份脚本的模块名（`--as-module`，ADR 0196）；build 开头核对后才真正生效（`_package_module`）。
        self.as_module = getattr(args, "as_module", None) or None
        self.preview_dpi = args.preview_dpi
        self.built = False
        self.execution_id: str | None = None
        self._execution_watch: str | None = None
        self._requested_input_declaration = None
        self._input_capture = None
        self._captured_inputs = None
        self._captured_build = None
        self._captured_input_archive = None
        #: 本进程 build 时实际读到并执行的脚本字节的 sha256（读失败 None）；build 前 None。
        self._source_sha256: str | None = None
        #: pyplot 兜底因上限丢掉的张数（0 = 一张没丢）。build 响应带出去。
        self.dropped_figures = 0
        #: 写进 PdfPages 而被认领的图的摘要（`figcapture.PdfPagesLedger.summary`），build 响应带出去
        self.pdf_pages: list[dict] = []
        #: 每张捕获 Figure 的结构化描述（figcapture.CapturedFigureDescriptor
        #: 的 payload，捕获顺序）。**build 那一刻算好钉死**：fingerprint 里的
        #: 脚本内容哈希必须是「实际被执行的那份」，之后脚本再被改，本会话
        #: 跑的还是旧代码（watcher 会作废会话，这里不追新）。
        self._descriptor_cache: list[dict] = []
        #: 回执的 `inputs`（U09）：build 那一刻定格的输入观察（`figcapture.InputObserver.report()`）。
        self._replay_inputs: dict | None = None
        self._input_observer: figcapture.InputObserver | None = None
        self._inputs_report: dict | None = None
        #: 脚本这次运行里从项目外加载过的本地模块（绝对路径；诊断包「脚本源码」用）
        self._external_modules: list[str] = []
        #: 本次 build 的问答通道（ADR 0099）：build 开始时建，响应的 `script_inputs` 从它取。
        self._input_channel: "scriptinput.Channel | None" = None
        #: 数据改指（ADR 0106）：用户指认过的只读改指表（`--input-remap`，父进程按项目给），
        #: 与本次 build 里落空的只读打开——`missing_input` 靠它说出缺的是哪个。
        self.input_remap = _parse_remap(getattr(args, "input_remap", None))
        #: 写入根绊线的授权根（`--write-roots`，MCP 来源才有；#898）。None = 不装（GUI / CLI 旧行为）。
        self.write_roots = _parse_write_roots(getattr(args, "write_roots", None))
        #: 图名别名表（`--stem-aliases`，ADR 0162；父进程按注册表给）：收图之后把原图名换成登记图名
        try:
            self.stem_aliases = figcapture.parse_stem_aliases(getattr(args, "stem_aliases", None))
        except ValueError as exc:
            raise SystemExit(str(exc)) from None
        #: 用户在失败卡上选了「跳过这个文件夹」的目录（`--ignore-paths`，ADR 0154；父进程按项目给）：
        #: 顶层导入不再去那里找。与 native bridge 同一个装配点；没有名单什么都不装。
        bridgeboot.install_ignored_import_paths(
            _parse_ignore_paths(getattr(args, "ignore_paths", None)), _log_import_ignore
        )
        #: Only the opaque reference is on the command line. Values arrive over
        #: the private request pipe before the first execution, then stay frozen.
        self.script_argv: list[str] = []
        self.run_config = str(getattr(args, "run_config", "") or "")
        self.sensitive_argv = False
        self._input_key = ""
        self._private_output = None
        self._run_loaded = False
        self._input_misses = figcapture.InputMisses()
        self._probe_misses = figcapture.ProbeMisses()
        #: 守卫拦下的关键文件操作账本（P01a）：每轮清空，模块级 `BLOCKED_OPS` 指向同一本。
        self._blocked_ops: "figcapture.BlockedFileOps | None" = None
        self._file_hooks = None
        #: build 载荷带 `selftest_probe: true`（只有修复会话的环境自检探针会发，ADR 0221 §五）才为真：
        #: 之后成功与失败的回复都带账本的位置类别与摘要。不带就一字不变。
        self._selftest_probe = False
        self._module_baseline = frozenset()
        self._initial_path = None
        self._initial_rc = None
        self._script_import = None
        self._paper_save = object()
        super().__init__(self._new_session())

    def _new_session(self):
        global SESSION
        session = SafeSession(self.out_dir, self.preview_dpi)
        session.frame_project_root = str(self.figures_dir)
        session.savefig_observations = figcapture.SavefigObservations(
            project_root=self.figures_dir, execution_root=self.sandbox, metadata=_SAVEFIG_METADATA
        )
        SESSION = session
        return session

    def _forget_failed_imports(self) -> None:
        if not self._module_baseline:
            return
        # 失败脚本可能从本地帮手模块导入了图和数据。只撤销本轮导入的项目源码：
        # 进程启动时就有的模块、引擎模块、环境包和扩展库不能随重试重新初始化。
        added = {
            name: module
            for name, module in sys.modules.copy().items()
            if name not in self._module_baseline
            and isinstance(name, str)
            and type(module) is ModuleType
            and isinstance(file := vars(module).get("__file__"), str)
            and file.endswith((".py", ".pyw"))
        }
        if not added:
            return
        files = figcapture.local_module_files(str(self.figures_dir), added, exclude_dir=str(HERE))
        for name, _ in files:
            module = added[name]
            if sys.modules.get(name) is not module:
                continue
            parent_name, _, child = name.rpartition(".")
            parent = sys.modules.get(parent_name)
            if type(parent) is ModuleType and vars(parent).get(child) is module:
                del vars(parent)[child]
            del sys.modules[name]

    def _begin_script_attempt(self) -> bool:
        """Only an unbuilt safe worker gets here. Keep the protocol identity across retries.

        The previous script may have saved figures or left pyplot windows open before
        failing. None of those are inputs to capture, descriptors or export on a retry.
        The request's artifact identity was checked before entering build().
        """
        retry = self._initial_path is not None
        if not retry:
            self._initial_path = list(sys.path)
            self._initial_rc = dict(matplotlib.rcParams.copy())
            self._initial_rc.pop("backend", None)  # 与 matplotlib.rc_context 一样保留 Agg
            return False

        for owner, name, fn in self._file_hooks or ():
            if vars(owner).get(name) is not fn:
                setattr(owner, name, fn)
        if self._script_import is not None:
            builtins.__import__ = self._script_import
        self._forget_failed_imports()
        sys.path[:] = self._initial_path
        # 回到本进程启动时的配置（包括用户的 matplotlibrc），不能改用库默认值。
        dict.update(matplotlib.rcParams, self._initial_rc)
        previous = self.session
        previous.release_save_moments()
        self.session = self._new_session()
        self.session.artifact_source = previous.artifact_source
        self.dropped_figures = 0
        self.pdf_pages = []
        self._descriptor_cache = []
        self._inputs_report = None
        self._external_modules = []
        self._source_sha256 = None
        return True

    def configure_run(self, payload: dict) -> None:
        watch = payload.get("execution_watch")
        if watch is not None:
            if not executionfact.valid_watch(watch):
                raise ProtocolError("bad_request", "Invalid execution observation identity")
            self._execution_watch = watch
        run = payload.get("run")
        if run is None:
            if self.run_config and not self._run_loaded:
                raise ProtocolError("bad_request", "Run configuration payload is required")
            return
        if (
            not isinstance(run, dict)
            or not self.run_config
            or run.get("config_id") != self.run_config
            or not isinstance(run.get("argv"), list)
            or not run["argv"]
            or not all(isinstance(a, str) and "\x00" not in a for a in run["argv"])
            or not isinstance(run.get("sensitive"), bool)
        ):
            raise ProtocolError("bad_request", "Invalid run configuration payload")
        input_key = run.get("input_key", "")
        if run["sensitive"] and (
            not isinstance(input_key, str)
            or len(input_key) != 64
            or any(c not in "0123456789abcdef" for c in input_key)
        ):
            raise ProtocolError("bad_request", "Private input identity key is required")
        if self._run_loaded:
            if (
                run["argv"] != self.script_argv
                or run["sensitive"] != self.sensitive_argv
                or input_key != self._input_key
            ):
                raise ProtocolError("bad_request", "Run configuration cannot change in a worker")
            return
        if run["sensitive"]:
            self._private_output = _suppress_sensitive_output()
        self.script_argv = list(run["argv"])
        self.sensitive_argv = run["sensitive"]
        self._input_key = input_key
        self._run_loaded = True

    def diagnostic_response(self, resp: dict) -> dict:
        """Exceptions can quote/escape/transform argv; omit their free-form text.

        Keep structural parse evidence for UI recovery. Ordinary diagnostics and
        successful figure data are unchanged; this is not a sandbox for explicit
        writes performed by the user's own script.
        """
        if not self.sensitive_argv:
            return resp
        if resp.get("ok"):
            # Setters/custom artists can turn a caught exception into warnings
            # on a successful render/export. Preserve failure cardinality for
            # writeback verification, but never forward their free-form text.
            if resp.get("warnings"):
                return {
                    **resp,
                    "warnings": [_PRIVATE_OUTPUT_NOTICE.strip() for _ in resp["warnings"]],
                }
            return resp
        err = resp.get("error")
        if isinstance(err, dict):
            safe = {
                k: err[k]
                for k in (
                    "code",
                    "retryable",
                    "argv_count",
                    "parse_kind",
                    "missing_module",
                    "missing_dependency",
                    "missing_command",
                    "image_format_mismatch",
                    # 系统安全策略拦下了编译扩展（TVD-4H2M）：错误号 + 闭集 + 已按敏感纪律清洗过的模块名，不含路径与文案
                    "os_policy_block",
                    "execution_id",
                )
                if k in err
            }
            tex = self._sensitive_tex_fact(err)
            if tex:
                safe["tex"] = tex
            safe.update(
                message="Sensitive run failed; script diagnostics were omitted.",
                traceback=_PRIVATE_OUTPUT_NOTICE.strip(),
            )
            return {**resp, "error": safe}
        return {
            **resp,
            "error": "Sensitive run failed; script diagnostics were omitted.",
            "traceback": _PRIVATE_OUTPUT_NOTICE.strip(),
        }

    def handle_v1(self, req: dict) -> dict:
        payload = req.get("payload")
        self._requested_input_declaration = (
            copy.deepcopy(payload.get("input_declaration")) if isinstance(payload, dict) else None
        )
        try:
            result = super().handle_v1(req)
        except ProtocolError as exc:
            if not self.task_kind:
                exc.extra["execution_id"] = self.execution_id
            raise
        except Exception as exc:  # noqa: BLE001 — same fallback as wireproto.respond
            raise ProtocolError(
                "internal",
                str(exc) or exc.__class__.__name__,
                retryable=True,
                traceback_text=traceback.format_exc(),
                extra={"execution_id": self.execution_id},
            ) from exc
        if self.task_kind:
            return result
        captured = (
            {
                "captured_inputs": copy.deepcopy(self._captured_inputs),
                "captured_build": copy.deepcopy(self._captured_build),
            }
            if self._captured_inputs is not None
            else {}
        )
        if captured and self._captured_input_archive is not None:
            captured["captured_input_archive"] = copy.deepcopy(self._captured_input_archive)
        return {**result, "execution_id": self.execution_id, **captured}

    def require_existing_execution(self, expected) -> None:
        if not executionfact.valid_id(expected):
            raise ProtocolError("bad_request", "expected_execution_id must be an execution fact.")
        if expected != self.execution_id:
            raise ProtocolError(
                "svg_source_unavailable", "The existing execution no longer matches."
            )

    def select_artifact(self, context):
        try:
            selected = figcapture.selected_artifact_context(context)
        except ValueError as exc:
            raise ProtocolError(
                "artifact_source_unavailable", str(exc), extra={"reason": "destination_unresolved"}
            ) from exc
        if self.built and selected != self.session.artifact_source:
            raise ProtocolError(
                "artifact_source_unavailable",
                "Artifact context cannot change inside a built worker.",
                extra={"reason": "source_changed"},
            )
        self.session.artifact_source = selected

    # ---------------- build ----------------
    def _execution_entered(self) -> None:
        self.execution_id = executionfact.new_id()
        if self._input_capture is not None:
            self._input_capture.entered(self.execution_id)
        executionfact.write(self.out_dir, self._execution_watch, self.execution_id)

    def _overlay_wanted(self) -> bool:
        """本次运行要不要装暂存覆盖层：常规运行（无授权根）与 MCP 授权根运行都装；校验运行的改道层 / 写回的隔离重放
        各自有自己的写改道，不叠加。运维开关 `TAVOTTO_SAFE_OVERLAY=0`（同 `TAVOTTO_EXECUTION_FALLBACK` 的写法）整个关掉覆盖层，
        回到守卫「跳过 + 记账」的老行为（现场出问题时的退路，也是守卫 / 账本老用例的前提）。"""
        if not writetripwire.overlay_enabled():
            return False
        if self.write_roots is None:
            return True
        try:
            _, isolation = writetripwire.split_isolation(self.write_roots)
            _, redirect = writetripwire.split_roots(self.write_roots)
        except ValueError:
            return False
        return isolation is None and redirect is None

    def _install_write_tripwire(self) -> None:
        """装写入根绊线（#898）：白名单 = 命令行给的授权根 + 引擎自己的会话目录 + 基础设施目录。

        会话沙盒与会话缓存目录（`out/` 的上一级：out / sandbox / export / worker.log）是引擎自己的；
        matplotlib 的缓存 / 配置目录要在 matplotlib 已 import 之后才知道。其余基础设施目录（临时目录、平台缓存、
        seaborn / sklearn 数据目录）见 `writetripwire.infrastructure_roots`，每一项都带理由。"""
        try:
            rest, isolation = writetripwire.split_isolation(self.write_roots)
        except ValueError as exc:
            raise SystemExit(f"--write-roots: {exc}") from exc
        if isolation is not None:
            # 写回校验的隔离重放：只把写回目标的写换到暂存副本，不装授权根绊线（其它写原样）；不能与授权根混用
            if rest:
                raise SystemExit("--write-roots: 隔离重放条目不能与授权根 / 改道条目混用")
            writetripwire.install_isolation(
                isolation[0], isolation[1], display_base=str(self.figures_dir)
            )
            return
        extra = [self.sandbox, self.out_dir.parent]
        if self.guard_root != self.figures_dir:
            extra.append(self.figures_dir)  # 本次运行独占的项目副本（ADR 0255）
        for getter in ("get_cachedir", "get_configdir"):
            try:
                extra.append(getattr(matplotlib, getter)())
            except Exception:  # noqa: BLE001 — 取不到就少一项白名单，不让绊线的装配挡住渲染
                pass
        # 改道模式（ADR 0143 修订 2026-10-30）：`--write-roots` 里成对的 redirect-* 条目 = 项目内的写换到候选的改道区
        try:
            roots, redirect = writetripwire.split_roots(self.write_roots)
        except ValueError as exc:
            raise SystemExit(f"--write-roots: {exc}") from exc
        writetripwire.install(
            [*roots, *writetripwire.infrastructure_roots(extra=extra)],
            display_base=str(self.figures_dir),
            redirect=redirect,
        )

    def _prepare_sandbox(self):
        _prepare_cache_dir(lambda: self.out_dir.mkdir(parents=True, exist_ok=True))
        _prepare_cache_dir(lambda: self.sandbox.mkdir(parents=True, exist_ok=True))
        os.chdir(self.workdir or self.sandbox)

    def _install_file_guards(self):
        global BLOCKED_OPS
        # 删除守卫：fig6 用绝对路径删“过期输出”（ROOT/figures/...），沙盒 cwd
        # 挡不住，这里直接拒绝任何指向真实图库目录的删除（渲染用不到删除）
        real_figs = self.guard_root
        real_unlink = Path.unlink

        # 守卫拦下的关键操作记一本账（P01a）：守卫本身一字不动，账只多回答一件事——
        # 脚本随后有没有去观察被拦下的路径。open / os.stat 的观察包装在输入观察器与读回退之后安装（最外层）。
        ledger = figcapture.BlockedFileOps()
        BLOCKED_OPS = self._blocked_ops = ledger
        # 账本的观察钩子之后才装：这里先留一份原始 lexists，守卫自己判「目标在不在」时不被当成脚本的观察
        real_lexists = os.path.lexists

        def _real_path(p) -> Path:
            # 守卫判「真身在不在真实图库」用 `os.path.realpath`，不用 `Path.resolve()`：3.12 的非 strict
            # `resolve()` 末尾还会 `self.stat()` 一次（3.13 去掉了），那一下经过账本的 `os.stat` 观察包装，
            # 被记成「脚本回读了刚被拦下的路径」——项目模式里删一个过期输出、再删一次同一个文件，
            # 3.12 上整次 build 判 `safe_file_operation_blocked`（发行档 lab 第一次在 3.12 上跑出来）。
            return Path(os.path.realpath(os.fspath(p)))

        def _guarded_unlink(p, missing_ok=False):
            if missing_ok and not real_lexists(p):
                # `unlink(missing_ok=True)` 且目标不在：直跑要么删掉它、要么 no-op，随后 exists() 两边都是 False——
                # 没有可分叉的东西，不记账（Codex #952）。不带 missing_ok 的不在此列：沙盒档里「项目里没有」
                # 不等于「直跑时没有」（文件可能按相对路径写进了沙盒），那里仍按被拦记账。
                return None
            try:
                if _real_path(p).is_relative_to(real_figs):
                    print(f"[guard] 跳过删除真实图库文件: {p}", file=sys.stderr)
                    ledger.blocked("Path.unlink", ledger.KIND_DELETE, p)
                    return None
            except OSError:
                pass
            try:
                return real_unlink(p, missing_ok=missing_ok)
            except FileNotFoundError as exc:
                ledger.note_failed_call(
                    exc, ledger.VIA_MOVE_FAILED
                )  # 删 savefig 目标落空：直接运行不会
                raise

        Path.unlink = _guarded_unlink

        # 同一条守卫扩到 os / shutil 的删除与改名（`os.remove` / `os.unlink` /
        # `os.rmdir` / `os.rename` / `os.replace` / `shutil.rmtree` /
        # `shutil.move`）：`Path.unlink` 只是其中一个入口，脚本写
        # `os.remove("stale.png")` 一样是删真实图库里的文件——沙盒 cwd 下相对
        # 路径落在沙盒里无害，绝对路径与「在脚本目录里运行」（ADR 0047）时的
        # 相对路径就直接指向项目。判据一条：**真身落在真实图库里就跳过**。
        # 带 `dir_fd` 的调用（rmtree 内部）不判——顶层 rmtree 已经拦过了。
        # 覆盖：脚本用 open('w') / np.save / C++ 写入器**改写**已有文件不拦，
        # 那是它自己的输出（文案如实说「已有同名文件会被脚本改写」）。
        def _inside_real(path) -> bool:
            try:
                return _real_path(path).is_relative_to(real_figs)
            except (OSError, TypeError, ValueError):
                return False

        copy = self.figures_dir if self.figures_dir != real_figs else None

        def _leaves_the_copy(src, dst) -> bool:
            """从项目副本里往外搬：不用副本时源在项目里、整个动作被拦，这里不能反而盖掉外面的文件。"""
            try:
                return _real_path(src).is_relative_to(copy) and not _real_path(dst).is_relative_to(
                    copy
                )
            except (OSError, TypeError, ValueError):
                return False

        def _guard_delete(name, real_fn, op, kind):
            # 改名 / 移动影响源与目的两条路径（目的地读到的是旧内容或没有），删除只影响自己
            moves = kind == ledger.KIND_RENAME
            src_key = "src" if moves else "path"

            def guarded(*a, **kw):
                # 按签名取参：源与目的各自可能是位置参数也可能是关键字（`dst=`、`src=` / `path=`）
                path = a[0] if a else kw.get(src_key)
                target = (a[1] if len(a) > 1 else kw.get("dst")) if moves and copy else None
                leaves = path is not None and target is not None and _leaves_the_copy(path, target)
                if path is not None and "dir_fd" not in kw and (leaves or _inside_real(path)):
                    print(f"[guard] 跳过 {name} 真实图库文件: {path}", file=sys.stderr)
                    dst = a[1] if len(a) > 1 else kw.get("dst")
                    affected = ()
                    if moves and dst is not None:
                        if op == "shutil.move":
                            # shutil.move 进已存在目录：受影响的是 dst/basename(src)，不是整个目录
                            dst = ledger.move_destination(path, dst)
                        affected = (dst,)
                    ledger.blocked(op, kind, path, *affected, dests=affected)
                    return None
                try:
                    return real_fn(*a, **kw)
                except FileNotFoundError as exc:
                    # 真实执行的改名 / 删除落空；源是被拦截的 savefig 目标时，直接运行不会落空。
                    # 带 `*dir_fd` 的路径相对那个 fd，不是 cwd：解析不了，不归因（保留原分类）
                    if ledger.uses_dir_fd(kw):
                        ledger.tag_unresolvable(exc)
                    else:
                        ledger.note_failed_call(exc, ledger.VIA_MOVE_FAILED)
                    raise

            return guarded

        os.remove = _guard_delete("删除", os.remove, "os.remove", ledger.KIND_DELETE)
        os.unlink = _guard_delete("删除", os.unlink, "os.unlink", ledger.KIND_DELETE)
        os.rmdir = _guard_delete("删除目录", os.rmdir, "os.rmdir", ledger.KIND_DELETE_DIR)
        os.rename = _guard_delete("改名", os.rename, "os.rename", ledger.KIND_RENAME)
        os.replace = _guard_delete("改名", os.replace, "os.replace", ledger.KIND_RENAME)
        shutil.rmtree = _guard_delete(
            "删除目录树", shutil.rmtree, "shutil.rmtree", ledger.KIND_DELETE_DIR
        )
        shutil.move = _guard_delete("移动", shutil.move, "shutil.move", ledger.KIND_RENAME)

        # 写入守卫：脚本的 write_caption 等用绝对路径 write_text 写真实图库
        # （fig9 的 *_caption.txt），沙盒 cwd 拦不住；导出走 savefig 不受影响
        real_write_text = Path.write_text

        def _guarded_write_text(p, *a, **kw):
            try:
                if _real_path(p).is_relative_to(real_figs):
                    print(f"[guard] 跳过写入真实图库文件: {p}", file=sys.stderr)
                    ledger.blocked("Path.write_text", ledger.KIND_WRITE, p)
                    return 0
            except OSError:
                pass
            with _PKG.writejournal.not_landing():  # 副本里照写，但今天不进项目
                return real_write_text(p, *a, **kw)

        Path.write_text = _guarded_write_text

        return ledger

    def commands(self):
        if self.task_kind == "chart":
            return frozenset({"ping", "cancel", "shutdown", "chart"})
        return super().commands()

    def unbuilt_commands(self):
        return frozenset({"chart"}) if self.task_kind == "chart" else frozenset()

    def handle_extra(self, cmd, req, payload):
        if cmd != "chart" or self.task_kind != "chart":
            return super().handle_extra(cmd, req, payload)
        from tavotto.engine import chartwire, svgchart

        try:
            chartwire.check_json(payload, chartwire.MAX_REQUEST_BYTES)
            if self._blocked_ops is None:
                self._prepare_sandbox()
                self._install_file_guards()
            return svgchart.execute_request(payload)
        except Exception as exc:
            raise ProtocolError(
                getattr(exc, "code", "svg_scaffold_invalid"), str(exc), extra={"chart_error": True}
            ) from exc

    def _package_module(self) -> tuple[str | None, str | None]:
        """`--as-module`（ADR 0196）在子进程这一侧的最后一道核对：`(模块名, sys.path[0])`；不按模块运行 = `(None, None)`。

        父进程的判据（`pkgentry.resolve`）已经定了「该按模块跑」，这里只验**执行前提仍然成立**，不成立就照旧 `run_path`
        （脚本失败的样子与以前一字不差，绝不猜）：模块名必须与脚本路径逐段对上（`bridgeboot.package_path_root`，`sys.path[0]`
        因此与 `co_filename` 同源）、不是影子脚本、顶层包名没有被别的模块占在 `sys.modules` 里（否则 `run_module` 会 import
        到别人的包）。**不 import 任何用户代码**：`sys.modules` 只读。"""
        name = self.as_module
        if not name or self.script is None or self.script_source != self.script:
            return None, None
        root = bridgeboot.package_path_root(str(self.script), name)
        if root is None:
            print(
                f"[package-run] 模块名 {name} 与脚本路径对不上，照旧按脚本路径运行", file=sys.stderr
            )
            return None, None
        top = name.split(".")[0]
        held = sys.modules.get(top)
        if held is not None:
            want = _norm_path(os.path.join(root, top))
            places = [_norm_path(p) for p in list(getattr(held, "__path__", None) or ())]
            if want not in places:
                print(
                    f"[package-run] 顶层包 {top} 已被别处的模块占用，照旧按脚本路径运行",
                    file=sys.stderr,
                )
                return None, None
        return name, root

    def build(self, timings: dict | None = None) -> dict:
        """跑一次用户脚本，把产出的 Figure 全部收进内存。

        `script_build_ms` 覆盖准备、执行、捕获、初次预览与输入记录。
        仅 `script_exec_ms`（项目 import + entry）从应用首开计时中扣除。
        """
        if self.task_kind is not None:
            raise ProtocolError("unknown_cmd", "Fixed tasks cannot build user scripts")
        t_build = time.perf_counter()
        if self.built:
            return self._stems_summary()
        retry = self._begin_script_attempt()
        global _SAVE_RAISED, _QUIET_SAVES
        _SAVE_RAISED = _QUIET_SAVES = False
        if retry and self.guard_root != self.figures_dir:
            # 副本已被上一次失败的运行改动过（ADR 0255）：排在它后面的请求也不许在这份上重跑，除非父进程刚把它恢复原样
            try:
                Path(
                    figcapture.copy_holder(self.figures_dir), figcapture.COPY_RESTORED_FILE
                ).unlink()
            except OSError:
                raise ProtocolError(
                    "session_dead", "The project copy was already used; start a new run"
                ) from None
            _QUIET_SAVES = True
        self._captured_inputs = None
        self._captured_build = None
        self._captured_input_archive = None
        self._input_capture = None
        # Font enumeration can be slow on some systems. Do it under the build
        # watchdog, after the worker handshake but before any user code runs.
        if _repair_incomplete_font_registry():
            print(
                "[fonts] Recovered an incomplete Matplotlib font registry for this worker.",
                file=sys.stderr,
            )
        # 快照账绑「这一次脚本执行」：同 worker 重试（instrument / 发布阶段临时失败）也从一份新账开始
        self.session.begin_save_moments()
        self.configure_run({})
        self._prepare_sandbox()
        candidate = self._requested_input_declaration
        if candidate is not None:
            scope = candidate.get("scope") if isinstance(candidate, dict) else None
            mode = scope.get("cwd_mode") if isinstance(scope, dict) else None
            try:
                script_id = self.script.relative_to(self.figures_dir).as_posix()
            except ValueError:
                script_id = self.script.as_posix()
            paused = (
                self._input_observer.paused()
                if self._input_observer is not None
                else contextlib.nullcontext()
            )
            with paused:
                self._input_capture = inputdeclaration.begin(
                    candidate,
                    script=script_id,
                    script_path=str(self.script_source),
                    cwd_mode=mode,
                    run_config=self.run_config or None,
                    remap_rules=self.input_remap,
                    actual_cwd=str(self.workdir or self.sandbox),
                    project_root=str(self.figures_dir),
                    # 副本里没有沙盒目录这一档：批准过「沙盒」的，实际在脚本目录里跑（ADR 0255）
                    sandbox=str(
                        self.script.parent if self.guard_root != self.figures_dir else self.sandbox
                    ),
                )
        # 与 `python 脚本.py` 同一个顺序：脚本自己所在目录在 `sys.path[0]`（面板脚本放 panels/ 子目录时，
        # 只加图库根会让 import_module(stem) 直接 ModuleNotFoundError）；项目根（图库根）**追加到末尾**，排在
        # site-packages 之后——脚本 import 项目根下的 paper_style / 数据模块照样找得到，但项目根里恰好有同名
        # 文件夹（比如整份库源码 `celerite/`，里面缺构建时才生成的文件）不会再盖住环境里装好的那个发行包。
        # 静态侧同一个模型：`importscan._search_roots`（project_root 排在标准库 / site 之后）与
        # `importshadow.detect(late_roots=…)`；改这里要一起改（tests/test_syspath_order.py 锁住三者一致）。
        # 按模块运行（ADR 0196）时 `sys.path[0]` 是包根的上一级（与 `python -m` 一致），脚本目录不上 path；其余不变
        package_module, package_root = self._package_module()
        _put_project_on_path(package_root or self.script.parent, self.figures_dir)
        #: 脚本运行前的 `sys.path`：之后新加进来的项目外目录读不了时，失败卡点名它（`_unreadable_folder_fact`）
        self._path_baseline = list(sys.path)
        # 项目目录里的源码（脚本本身按模块 import 时、它 import 的本地模块）不写 .pyc——
        # 必须在第一次 import 用户代码（paper_style / 脚本）之前装好。
        _suppress_project_bytecode((self.figures_dir, self.script.parent))

        # 脚本源码给改指当证据：落在 cwd 里的绝对路径是不是相对路径规范化来的（证不出就保留绝对身份）
        try:
            script_source = self.script_source.read_text(encoding="utf-8", errors="replace")
        except OSError:
            script_source = ""
        # 失败后同一进程允许用户再次运行。入口只装一次：旧改指层若先接住了读，
        # 新观察器会漏掉实际输入；嵌套的 lstat 还会为彼此的 realpath 再查一遍改指表。
        if self._file_hooks is None:
            ledger = self._install_file_guards()

            # 相对路径**只读**回退：cwd 在沙盒里，而 `pd.read_csv("data.csv")` 这类
            # 写法在 `python figure.py` 下是天经地义的。只读、只在沙盒里确实没有
            # 这个文件时、且换算后仍落在图库内才生效——写/删/改一个字节都不经过
            # 它，沙盒作为**写入**边界完全没有松动（语义与理由见 figcapture）。
            # 输入观察（U09，ADR 0070）：脚本经 Python `open` / numpy `DataSource.open` 只读打开的项目内文件记进回执（数据身份）。
            # **先于**只读回退装——回退换出来的那条路径经它记下，正是脚本实际读到的那份。装了就不卸：
            # 卸会把叠在外层的回退一起摘掉；观察器只记不改，留着也只是多几条项目外的忽略。
            self._input_observer = figcapture.InputObserver(
                str(self.figures_dir),
                copied_from=str(self.guard_root) if self.guard_root != self.figures_dir else None,
            )
            self._input_observer.install()
            # 数据改指（ADR 0106）装在观察器**外**、只读回退**内**：回退先找脚本目录，找不到才轮到
            # 用户指认的改指表；改道来的读经观察器记下。没有规则也装——落空的读要记账。
            self._input_misses = figcapture.InputMisses()
            # 沙盒 cwd 下落空的相对探路调用（#1254）：只记不改，build 失败 / 没出图时随错误带给父进程判
            # 「脚本目录里找得到」。cwd 已经是脚本目录 / 项目根时不装——那时没有沙盒盲区可言。
            self._probe_misses = figcapture.ProbeMisses()
            figcapture.install_input_remap(
                self.input_remap,
                self._input_misses,
                str(self.workdir or self.sandbox),
                script_source=script_source,
                # 沙盒 cwd 下的相对探路落空走 `_probe_misses`（出口是「在脚本目录里运行」），不当缺数据
                record_relative_probes=self.workdir is not None,
            )
            if self.workdir is None:
                figcapture.install_probe_observer(self._probe_misses, str(self.sandbox))
                ledger.read_redirect = figcapture.install_relative_read_fallback(
                    str(self.script.parent), str(self.figures_dir)
                ).resolve
            # cwd 已经是脚本目录时不装回退：相对路径本来就指向项目，回退只会在
            # 「沙盒里有同名文件」这种不可能的前提上多一层看不见的改道。
            # 账本的 open / stat 观察装在**最外层**（回退之外）：看到的必须是脚本交出的那条路径。
            # 装在回退之下，沙盒里 `savefig("stage.png")` 记下的 `<沙盒>/stage.png` 永远等不到
            # 被回退改指成 `<项目>/stage.png` 的读，旧图就被静默读走了（#952 Codex P1）。
        else:
            ledger = self._blocked_ops
            self._input_observer.reset_for_build()
            self._input_misses.reset_for_build(script_source)
            self._probe_misses.items = []

        overlay_root = self.out_dir.parent / "overlay"
        # 每次运行一个新目录：上一次还被脚本句柄占着、没删掉的暂存文件不会被这一次读到（Windows，#1824 Codex P2）
        overlay_dir = overlay_root / f"run-{os.getpid()}-{time.monotonic_ns()}"
        use_overlay = self._overlay_wanted()
        if use_overlay:
            # 清掉之前留下的（句柄已关的那些）：在账本装上之前做，引擎自己的清理不进账
            writetripwire.discard_overlay(str(overlay_root))
        if self._file_hooks is None:
            ledger.install()
            # The overlay's directory creation can fail before the script ever runs.
            self._file_hooks = _installed_file_hooks()
        else:
            ledger.reset_for_build()
        if self.write_roots is not None:
            self._install_write_tripwire()
        # 暂存覆盖层（#1813）：装在账本与绊线之后（最外层）——先把脚本对项目内文件的写 / 改名 / 删除与读回换进本次运行的
        # 暂存区，账本看到的才不是项目里那条路径。覆盖层接不了的操作仍落到上面的守卫（跳过并记账）。
        if use_overlay:

            def _overlay_handled(op, kind, paths, dests):
                print(f"[overlay] 暂存层接住 {op}: {paths[0] if paths else ''}", file=sys.stderr)
                ledger.blocked(op, kind, *paths, dests=dests, overlay=True)

            writetripwire.install_overlay(
                str(self.guard_root),
                str(overlay_dir),
                on_handled=_overlay_handled,
                # 脚本自己写打开存过的图、内容已落到项目里：与 `open('w')` 成功后一样清掉账本的嫌疑
                on_landed=lambda path: ledger.opened(path, "w"),
                suspended=lambda: ledger._busy,
            )
            ledger.quiet_if = writetripwire.in_internal
        self._file_hooks = _installed_file_hooks()

        # 拦截必须发生在 import 脚本之前（多数脚本 from paper_style import save）
        _set_replica_root(self.figures_dir if self.guard_root != self.figures_dir else None)
        mfigure.Figure.savefig = _patched_savefig
        _reset_saved_readers(self.script_source)
        figcapture.install_colorbar_capture(mfigure)
        figcapture.install_aspect_capture(maxes)
        figcapture.install_legend_capture(mlegend)
        # 数据本身的含义（ADR 0219 §九）：只观察画图调用收到的变量名、与 pandas 读进来的列的摘要；每次 build 重置摘要账
        figcapture.install_data_meaning_capture()
        figcapture.install_pandas_read_capture()
        figcapture.reset_data_meaning()
        figcapture.install_agg_unhinted_glyph_fallback(backend_agg)
        _install_show_capture()
        _reset_pdf_pages()
        # 复用的 worker 重跑：上一轮的缓冲区账不带进这一轮
        # 与 show 账共用一本「没留强引用」的账：一张图两边都超出只数一次
        self.session.buffer_saves = figcapture.BufferSaves(book=_SHOWN.book)

        # 脚本看到的 argv 必须是它自己的，不是 worker 的。不换的话
        # `sys.argv[1:]` 拿到的是 --script/--out-dir/--entry 这串内部参数，
        # 按参数命名输出的脚本会存出一堆叫 "--entry" 的图（试运行探测时
        # 当场撞见过）。真跑 `python fig.py` 时 argv 就只有脚本自己。
        # **排在 paper_style 之前**：那份私有模块也是用户代码，import 期间就可能
        # 解析参数（评审 #443）。
        # T03：用户给了精确 token 时跟在脚本后面，一个不改（空串 / 空格 / 中文 / `--` 原样）。仍排在
        # paper_style 与 `runpy` 之前——导入期 `parse_args()` 的脚本在第一行用户代码之前就看得到。
        run_argv = [str(self.script), *self.script_argv]
        sys.argv = run_argv

        # 脚本 import 了却从未用到、又没装的包不挡图（ADR 0061 §二 2026-09-24 修订）：判据与
        # 父进程的联合计划同一份（`figcapture.unused_imports`）——计划没要求装它，这里就得让
        # 那一行 import 过得去。读不了 / 解析不了就不装：脚本随后会以它自己的错误结束。
        # 这份字节只给 ast.parse 用；`source_sha256` 另走执行前后括号（见下面 `pre` / `post`）。
        try:
            import ast  # noqa: PLC0415

            source_bytes = self.script_source.read_bytes()
            unused = figcapture.unused_imports(ast.parse(source_bytes))
        except (OSError, SyntaxError, ValueError):
            unused = frozenset()
        self._module_baseline = frozenset(sys.modules)
        self._script_import = builtins.__import__
        figcapture.install_unused_import_placeholders(str(self.script), unused)

        # 脚本里的 input() / sys.stdin / getpass（ADR 0099）：sys.stdin 此刻是协议管道，不换的话脚本会
        # 阻塞在它上面、甚至把父进程的下一条命令当答案读走。会合目录在本会话的 out_dir 里（Tavotto 自己的
        # 缓存，不是用户目录）；stdout 经 `StdoutTail` 转进 worker.log，同时留最近一段给界面看编号清单。
        try:
            rel_script = self.script.relative_to(self.figures_dir).as_posix()
        except ValueError:
            rel_script = self.script.name
        stdout_tail = scriptinput.StdoutTail(sys.stderr)
        channel = scriptinput.Channel(
            self.out_dir / scriptinput.DIRNAME,
            rel_script,
            tail=stdout_tail,
            private_key=self._input_key,
        )
        _prepare_cache_dir(channel.reset)
        self._input_channel = channel
        scriptinput.install(channel)

        # 公式与中文混排的分段排包装（`mixedtext`）此刻只装不武装：武装要等脚本跑完、采 baseline 时（figsession）。
        # 必须在下面冻结之前装——晚装的包装不是 matplotlib 自己的函数，同一 worker 重试时会被判成脚本 patch 了
        # matplotlib（`matplotlib_patched`），存盘那一刻的还原就丢了
        _PKG.mixedtext.install()
        # 可信方法面指纹：用户代码（含 paper_style）跑之前、Tavotto 自己的 patch 都装完之后拍一次（进程内只拍一次）
        figcapture.freeze_trusted_surface()
        capture_threads = set(threading.enumerate())
        # `source_sha256`（TAF 改图验证的判据：这次 build 执行的是哪一版源码）。两条路径各自成立的理由不同：
        # - entry != "__main__"（`import_module`）：由**实际加载源码的 loader 报摘要**。`_capture_entry_sha` 在这次
        #   import 期间临时包 `SourceFileLoader.get_code`：入口脚本一律 `get_data` 读源码字节、记 sha256、
        #   `source_to_code` 编译——完全不读 `__pycache__`（外部运行遗留的 timestamp / unchecked-hash .pyc 过期也
        #   不会被执行），所以「报的摘要」与「编译执行的字节」是同一份，判据是定义上的，不靠前后戳。
        # - entry == "__main__"（`runpy.run_path`）：CPython runpy（3.10–3.14 同形）`_get_code_from_file` 对 .py 文件
        #   只做 `read_code(f)`（仅当文件本身以 .pyc magic 开头才当字节码）、否则 `compile(f.read(), ...)`，
        #   从不查 `__pycache__`，读的就是源码本身。故沿用执行前后括号：读源码那一刻必落在 pre 与 post 之间，
        #   两端 (mtime_ns, size, inode, sha) 完全相同 ⇒ 期间没被写过（刻意 utime 回拨属对抗性，不设防）；不同 → None。
        #   `_source_stamp` 只给这条路径用。
        run_path = (
            self.entry == "__main__" and package_module is None
        )  # `runpy.run_path`：执行前后括号
        pre = _source_stamp(self.script_source) if run_path else None
        entry_shas: list[str] = []
        # `SystemExit` 不是 `Exception`：脚本末尾的 `sys.exit(main())` / `exit()` /
        # `quit()` 会一路穿过 `ensure_built` 的 `except Exception`，落到主循环
        # 那条给协议 `shutdown` 用的 `except SystemExit: break` 上——worker 悄无
        # 声息地退出，stdout EOF，supervisor 只能报「渲染进程崩溃」，worker.log
        # 里连一行 traceback 都没有。与 `python fig.py` 的语义对齐：退出码 0 /
        # None 就是脚本正常结束（已经画好的图照常捕获），非零才是它自己报的失败。
        # paper_style 的 import 也在这道保护里：它是用户代码，import 期间一样能 exit。
        restore_spawn = (
            _install_spawn_shadow(
                self.script, self.script_source, self.entry == "__main__", self.sandbox
            )
            if self.script_source != self.script
            else (lambda: None)
        )
        with (
            contextlib.redirect_stdout(stdout_tail),
            executionfact.on_user_entry(self.script, self._execution_entered),
        ):
            _record_write_attempts(True)
            if self.write_roots is not None:
                writetripwire.arm(True)
            if use_overlay:
                writetripwire.arm_overlay(True)
            try:
                # 只关这个专用 Agg 进程上次失败留下的图。清理同样受删除守卫 / 写入绊线约束。
                helpers = sys.modules.get("matplotlib._pylab_helpers") if retry else None
                if helpers is not None:
                    helpers.Gcf.destroy_all()
                if not self.script_source.is_file():
                    raise ProtocolError(
                        SCRIPT_SOURCE_MISSING,
                        f"脚本文件不存在: {self.script.name}（可能被移动或删除）",
                        extra={"script": self.script.name, "missing_source": True},
                    )
                t_script = time.perf_counter()
                # 重放判依赖看全了没有：从脚本开始执行起审计（引擎装守卫时自己的探测不算）
                self._input_observer.audit()
                # paper_style 是某些图库的私有方言，不是引擎的依赖：没有就跳过，
                # 靠 _patched_savefig 这条通用兜底捕获。曾经这里是无保护的 import，
                # 任何不带 paper_style.py 的图库都会以 ModuleNotFoundError 开局。
                try:
                    import paper_style  # noqa: PLC0415
                except ImportError:
                    pass
                else:
                    if paper_style.save is not self._paper_save:
                        self._paper_save = paper_style.save = _wrap_paper_style_save(
                            paper_style.save
                        )
                if package_module is not None:
                    import runpy  # noqa: PLC0415 — 包里的脚本（相对导入）按模块运行

                    # 等价于 `python -m 包.模块`（`__name__ == "__main__"`、`__package__` 正确、`sys.path[0]` 是包根的上一级）。
                    # 与 `run_path` 不同，`run_module` 走 loader 会读旧的 `.pyc`：入口脚本一律经 `_capture_entry_sha`
                    # 只从源码编译并记摘要（与函数入口同一个办法），父包 `__init__` 与帮手模块照常走 import 系统
                    with _capture_entry_sha(self.script, entry_shas):
                        runpy.run_module(package_module, run_name="__main__", alter_sys=True)
                elif self.entry == "__main__":
                    import runpy  # noqa: PLC0415 — 内联脚本（fig4c / fig_models）

                    if self.script_source != self.script:
                        # 执行另一份字节（启动脚本 / 影子脚本）：注入 `run_original()`，启动脚本用它跑用户原件（ADR 0194）
                        with _redirect_open_code(self.script, self.script_source):
                            runpy.run_path(
                                str(self.script),
                                run_name="__main__",
                                init_globals={
                                    "run_original": bridgeboot.make_run_original(str(self.script))
                                },
                            )
                    else:
                        runpy.run_path(str(self.script), run_name="__main__")
                else:
                    with _capture_entry_sha(self.script, entry_shas):
                        # 文件名带点号（`4-51.名称.py` / `fig.v2.py`，TVD-6ZMX）：`import_module` 会把点号当包分隔符
                        # 先找 `4-51` 包 → ModuleNotFoundError，而 `python 脚本.py` 跑得好好的。按文件路径装，模块名仍是
                        # stem（`__name__` 与无点号的入口脚本同一口径）；影子 loader 在 source == display 时就是原件。
                        shadow = self.script_source != self.script or "." in self.script.stem
                        if shadow:
                            module = _import_shadow_entry(
                                self.script, self.script_source, self.script.stem
                            )
                        else:
                            module = importlib.import_module(self.script.stem)
                    entry_fn = getattr(module, self.entry, None)
                    if entry_fn is None:
                        if not shadow:
                            # import 已完成，只缺登记的名字。再次查找要保留模块缓存，
                            # 不能重复执行顶层代码。真正调用入口后失败仍须丢弃半成品。
                            self._module_baseline = frozenset()
                        raise ProtocolError(
                            SCRIPT_ENTRY_MISSING,
                            f"脚本里没有登记的入口函数 {self.entry}（脚本可能被改写过），Tavotto 没有运行它。",
                            retryable=False,
                            extra={"entry": self.entry},
                        )
                    entry_fn()
            except SystemExit as exc:
                if exc.code not in (None, 0):
                    if not _raised_by_cli_parser(exc):
                        _distrust_saved_copies(ledger, failed=True)
                    # 被拦下的操作之后观察到不同的世界而退出：原因是守卫，不是脚本自己想退（P01a）
                    # `savefig(p); if not exists(p): sys.exit(1)`：退出分支在直接运行里走不到——也是守卫造成的
                    if ledger.material() or (
                        not _raised_by_cli_parser(exc)
                        and ledger.explain_exit(
                            controlled=figcapture.exit_controlled_by_probe(
                                script_source, _script_frame_line(exc, self.script)
                            )
                        )
                    ):
                        raise _blocked_operations_error(
                            ledger.material(), cause=exc, fidelity=ledger.summary()
                        ) from exc
                    # 脚本先探路、答没有，再自己 `parser.error("找不到 …xlsx …")` 退出：缺的是数据，不是参数
                    # （ADR 0106 修订 2026-11-14）。参数都有默认值，引去「运行参数」是死胡同
                    parser_message = _script_parser_error_message(exc)
                    missing = (
                        figcapture.parser_error_missing_input(parser_message, self._input_misses)
                        if parser_message is not None
                        else None
                    )
                    if missing is not None:
                        raise ProtocolError(
                            MISSING_INPUT,
                            f"脚本要读取的文件不存在: {missing['requested']}（脚本自己的参数解析器报错退出）",
                            retryable=False,
                            traceback_text=traceback.format_exc(),
                            extra={"missing_input": missing},
                        ) from exc
                    exit_error = _script_exit_error(
                        exc,
                        argv_count=len(self.script_argv),
                        argv_check=not _raised_by_cli_parser(exc)
                        and figcapture.exit_controlled_by_argv(
                            script_source, _script_frame_lines(exc, self.script)
                        ),
                    )
                    exit_error.extra.update(self._probe_miss_facts())
                    raise exit_error from exc
            except scriptinput.ScriptNeedsInput as exc:
                raise _needs_input_error(exc) from None
            except Exception as exc:
                # 脚本在被拦下的操作之后读不到东西而崩了（`FileNotFoundError`…）：根因是守卫，
                # 不是「数据找不到」（那会请用户去指认一个其实被我们拦下的路径）
                # `savefig(p)` 之后 `os.replace(p, q)` / `getsize(p)` / `Path(p).stat()` / `os.open(p)` 落空同理：
                # 这个 FileNotFoundError 是守卫不落盘造成的，不是脚本错误，更不是该请用户指认的"缺数据"
                if not isinstance(exc, ImportError):  # 缺包走它自己的修复路，与存图无关
                    _distrust_saved_copies(ledger, failed=True)
                if ledger.explains(exc) or ledger.material():
                    raise _blocked_operations_error(
                        ledger.material(), cause=exc, fidelity=ledger.summary()
                    ) from exc
                indexed = _direct_argv_index_error(exc, self.script, self.script_argv, run_argv)
                if indexed or _direct_argv_unpack_error(
                    exc, self.script, self.script_argv, run_argv
                ):
                    count = len(self.script_argv)
                    what = "发生下标越界" if indexed else "按个数拆分，数量不够"
                    message = (
                        f"脚本读取命令行参数时{what}；Tavotto 已按原样传入 {count} 个参数。"
                        "请检查是否还缺少脚本需要的参数。"
                        if count
                        else f"脚本读取命令行参数时{what}；这次运行没有提供参数。请在运行参数中填写脚本需要的值。"
                    )
                    raise ProtocolError(
                        SCRIPT_NEEDS_ARGUMENTS,
                        message,
                        retryable=False,
                        traceback_text=traceback.format_exc(),
                        extra={"argv_count": count} if count else {},
                    ) from exc
                raise
            else:
                _distrust_saved_copies(ledger, failed=False)
            finally:
                t_capture = time.perf_counter()
                _PKG.deferredsave.finish()  # 最先收：下面引擎自己也会碰项目路径，那不算有人要看图
                _PKG.writejournal.stop()  # 在补画之后：补画的也要记成「只是图」
                # 诊断包「脚本源码」要的：脚本自己加进 sys.path 的项目外目录里、实际加载过的本地模块（成功与失败都记）
                self._external_modules = self._observe_external_modules(sys.exc_info()[1])
                # 脚本跑完了：之后再有谁读 stdin 一律 EOF，绝不再发问（也绝不再碰协议管道）
                channel.closed = True
                _record_write_attempts(False)
                ledger.stop()
                restore_spawn()
                # 无论正常结束 / SystemExit / 异常都在这里收括号（finally 不改变原有异常传播）
                if run_path:
                    post = _source_stamp(self.script_source)
                    self._source_sha256 = pre[3] if pre is not None and pre == post else None
                else:
                    # 恰好一次加载才可信；零次（入口模块此前已在 sys.modules，如被 paper_style 提前 import）或多次 → None
                    self._source_sha256 = entry_shas[0] if len(entry_shas) == 1 else None
                if use_overlay:
                    # 覆盖层只活在脚本运行期间：之后引擎自己的读写看到的是真实的项目；暂存区丢弃
                    writetripwire.arm_overlay(False)
                    writetripwire.discard_overlay(
                        str(overlay_root)
                    )  # 尽力而为、永不抛：句柄还开着就留到下次开跑前
                if self.write_roots is not None:
                    writetripwire.arm(False)
                    # 脚本 `except PermissionError` 吞掉、或以别的错误收场，事实都在：越界的写**尝试**发生过，
                    # 这次不算成功（取代原本的异常，原异常留在 `__context__`；traceback 指向越界的那一行）
                    if writetripwire.violations():
                        raise _write_outside_roots_error(writetripwire.violations())
        # 脚本跑到了末尾，但被守卫拦下的关键操作之后它观察过受影响的路径（用户 `except Exception`
        # 吞掉什么都不影响这条带外事实）：结果可能与直接 Python 不同，不记成完整成功（P01a，AC-02）
        if ledger.material():
            raise _blocked_operations_error(ledger.material(), fidelity=ledger.summary())

        # pyplot 兜底：从不 savefig 的脚本（`plt.plot(...); plt.show()` 这种
        # AI 最常写的形态）也要能用。**与浏览器 playground 同一份策略**——
        # 抄一份进来的话同一个脚本会在两个入口产出不同的 stem。
        #
        # 只在脚本真的 import 过 pyplot 时才问它：没 import 过就不可能有 pyplot
        # figure，而在这里 import 一次要白付几十毫秒（还会给纯 OO API 的脚本
        # 凭空建一个 figure 管理器）。
        # 写了文件却因 stem 被别的图持有而没认领的图（`panel.png` 甲 / `panel.pdf` 乙）：先于 pyplot 兜底补进来，
        # 三条入口同一个函数、同一个顺序
        figcapture.adopt_displaced_writers(
            self.session.savefig_writers,
            self.session.capture,
            self.session.capture_source,
            self.session.savefig_calls,
            self.session.savefig_extras,
            self.session.savefig_file_stem,
        )
        # 存盘后又被脚本改过的图（ADR 0139 §八）：脚本刚跑完、Tavotto 还没碰任何一张图，此刻判
        figcapture.note_modified_after_save(self.session.capture, self.session.capture_source)
        # 写进 PdfPages 的图（逐页关图的脚本跑完时一张都不剩）：先于 pyplot 兜底认领，来源 pyplot（不是原件）
        figcapture.adopt_pdf_pages(
            self.session.capture, self.session.capture_source, _PDF_PAGES, self.script.stem
        )
        self.pdf_pages = _PDF_PAGES.summary(self.session.savefig_observations)
        _plt = sys.modules.get("matplotlib.pyplot")
        # 只用 `Figure()` 的脚本从不 import pyplot，但存进缓冲区的图照样要补
        if _plt is not None or self.session.buffer_saves:
            fallback, dropped = figcapture.collect_pyplot_figures(
                self.session.capture,
                self.script.stem,
                _plt,
                shown=_SHOWN,
                buffers=self.session.buffer_saves,
                savefig_calls=self.session.savefig_calls,
                savefig_extras=self.session.savefig_extras,
            )
            for stem in fallback:
                self.session.capture_source[stem] = figcapture.SOURCE_PYPLOT
            if dropped:
                # 丢了就说，绝不静默：用户会数图。
                print(
                    f"[capture] 脚本留下的 pyplot Figure 超过 "
                    f"{figcapture.MAX_PYPLOT_FALLBACK} 张上限，"
                    f"未捕获 {dropped} 张（显式 savefig 的不受此限）",
                    file=sys.stderr,
                )
                self.dropped_figures = dropped
        # 同名不同脚本、分开登记过的图（ADR 0162）：名字定下来之后、进编辑会话之前换成登记图名，三条入口同一个函数
        renames: dict = {}
        figcapture.apply_stem_aliases(
            self.stem_aliases,
            self.session.capture,
            self.session.capture_source,
            self.session.savefig_calls,
            self.session.savefig_extras,
            self.session.savefig_file_stem,
            renames=renames,
        )
        self.session.rename_stems(renames)

        # 存盘后又被改过的图：能还原保存那一刻的 Figure 就用它当编辑基础（ADR 0139 §九）
        self.session.adopt_save_moments()
        try:
            if (
                self.session.artifact_source is not None
                and set(threading.enumerate()) - capture_threads
            ):
                raise figsession.ArtifactSourceUnavailable("unsupported_render_state")
            self.session.prepare_artifact()
            t_instrument = time.perf_counter()
            with _PKG.manifest.initial_font_scores():
                self.session.instrument_all(suppressed_savefig=True, raise_if_none_live=True)
            self.session.finish_artifact()
        except figsession.ArtifactSourceUnavailable as exc:
            raise ProtocolError(
                "artifact_source_unavailable", str(exc), extra={"reason": exc.reason}
            ) from exc
        t_record = time.perf_counter()
        self._descriptor_cache = self._build_descriptors()
        # 回执的 `inputs` 在**这一刻**定格：脚本已经跑完，之后进程里再读什么（导出时的字体缓存）都不是它的输入
        self._replay_inputs = self._input_observer.replay_inputs()
        self._inputs_report = self._input_observer.report(
            rewritten=_PKG.writejournal.touched,
            local_modules=figcapture.observed_local_modules(
                str(self.figures_dir), sys.modules, exclude_dir=str(Path(__file__).resolve().parent)
            ),
        )
        if self._input_capture is not None:
            with self._input_observer.paused():
                captured = self._input_capture.finish(
                    self._source_sha256,
                    archive_root=self.out_dir / inputdeclaration.ARCHIVE_DIRNAME,
                    not_read=self._input_observer.bypassed_copies,
                )
            if captured is not None:
                self._captured_input_archive = self._input_capture.archive_descriptor()
                build = self.build_result({})
                self._captured_inputs = captured
                self._captured_build = {
                    "execution_id": self.execution_id,
                    **{
                        key: copy.deepcopy(build[key])
                        for key in (
                            "runtime",
                            "descriptors",
                            "source_sha256",
                            "pdf_pages",
                            "probe_misses",
                            "artifact_probe",
                            "script_inputs",
                        )
                        if key in build
                    },
                }
        self.built = True
        if timings is not None:
            t_end = time.perf_counter()
            timings["build_prepare_ms"] = _elapsed_ms(t_build, t_script)
            timings["script_exec_ms"] = _elapsed_ms(t_script, t_capture)
            timings["build_capture_ms"] = _elapsed_ms(t_capture, t_instrument)
            timings["build_instrument_ms"] = _elapsed_ms(t_instrument, t_record)
            timings["build_record_ms"] = _elapsed_ms(t_record, t_end)
            timings["script_build_ms"] = _elapsed_ms(t_build, t_end)
        return self._stems_summary()

    def _build_descriptors(self) -> list[dict]:
        """每张捕获 Figure 的统一描述——**语义全在 figcapture，这里只是装配**。

        与浏览器 playground 的 load 响应共用同一份工厂（对拍用例在
        `test_compat_capture_parity.py`）。原始产物只对 savefig 来源的 stem
        查（pyplot 捕获的图从没存过盘，磁盘上碰巧同名的文件不是它的原件，
        工厂对「pyplot + 产物」直接抛）。
        """
        try:
            rel = self.script.relative_to(self.figures_dir).as_posix()
        except ValueError:  # 脚本不在图库下（防御，不该发生）
            rel = self.script.name
        try:
            script_bytes = self.script_source.read_bytes()
        except OSError:
            script_bytes = b""
        fingerprint = figcapture.source_fingerprint(
            script_bytes,
            script=rel,
            entry=self.entry,
            profile=figcapture.PROFILE_SAFE,
            target_kind="script",
            argv=(),
            passthrough_savefig=False,
            matplotlib_version=matplotlib.__version__,
        )
        return self.session.descriptors(
            script=rel,
            entry=self.entry,
            execution_profile=figcapture.PROFILE_SAFE,
            source_fingerprint=fingerprint,
            project_root=str(self.figures_dir),
            run_config=self.run_config,
        )

    def _stems_summary(self) -> dict:
        # `source` / `source_sha256` 是加字段，不升协议版本（ADR 0003 §1：两侧容忍未知字段）。
        # `source_sha256` 是**本进程当初执行的版本**：去重回旧会话时二次 build 拿到的也是它，不是磁盘现状。
        result = {
            **self.session.stems_summary(self.dropped_figures, self.pdf_pages),
            "source_sha256": self._source_sha256,
        }
        # 写已有文件被系统拒绝（别的程序占着 / 只读）而改写进覆盖层的项目相对路径：图照常出，界面一枚胶囊说清楚
        # 这次没写进去。加字段，没有时一个字节都不多（ADR 0003 §1）
        if writetripwire.overlay_active():
            locked = writetripwire.locked_writes()
            if locked:
                result["locked_writes"] = locked
        # The tripwire ledger records attempts before opening a path; it does
        # not prove that a file was successfully written or still exists.
        if self.write_roots and any(
            str(root).startswith(writetripwire.REDIRECT_PROJECT_PREFIX) for root in self.write_roots
        ):
            result["redirected_write_attempts"] = writetripwire.redirected()
            result["sandbox_files"] = self._sandbox_files()
            result["inputs_read"] = self._inputs_read()
        return result

    def _inputs_read(self) -> dict | None:
        """Project-relative inputs the script opened read-only, with mtimes (conversion validation only).

        Lets the parent tell whether an old output in the project is newer than everything the candidate
        read. None = no observer report; `truncated` / partial observation is the parent's `inputs_unknown`."""
        report = self._inputs_report
        if not isinstance(report, dict):
            return None
        files = []
        for entry in report.get("files") or []:
            rel = entry.get("path") if isinstance(entry, dict) else None
            if not isinstance(rel, str):
                continue
            try:
                mtime = os.stat(os.path.join(str(self.figures_dir), rel)).st_mtime_ns
            except OSError:
                return None
            files.append({"path": rel, "mtime_ns": mtime})
        return {"files": files, "truncated": bool(report.get("truncated"))}

    def _keep_sandbox_outputs(self, names: list[str]) -> None:
        """Copy the (bounded) sandbox outputs under the redirect area so the parent can compare their
        content before the sandbox is discarded. Best effort: anything not copied stays name-only."""
        try:
            if not getattr(self, "write_roots", None):
                return
            _roots, redirect = writetripwire.split_roots(self.write_roots)
            if redirect is None:
                return
            dest_root = Path(redirect[1]) / SANDBOX_KEEP_DIRNAME
            total = 0
            for rel in names:
                src = Path(self.sandbox) / rel
                size = src.stat().st_size
                if size > _MAX_KEPT_FILE_BYTES or total + size > _MAX_KEPT_TOTAL_BYTES:
                    continue
                total += size
                dest = dest_root / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dest)
        except (OSError, ValueError):
            return

    def _sandbox_files(self) -> dict:
        """Relative names of the files still in the session sandbox right now (conversion validation only).

        Names only, capped; internal files are filtered. A relative write in sandbox cwd lands here and
        the sandbox is discarded after validation, so this is the only place it can be seen."""
        names: list[str] = []
        truncated = False
        try:
            for dirpath, dirs, files in os.walk(self.sandbox):
                dirs[:] = sorted(d for d in dirs if d not in _SANDBOX_INTERNAL)
                for name in sorted(files):
                    if (
                        name in _SANDBOX_INTERNAL
                        or name.startswith("_tavotto_")
                        or name.endswith(".pyc")
                    ):
                        continue
                    if len(names) >= _MAX_SANDBOX_FILES:
                        truncated = True
                        break
                    rel = os.path.relpath(os.path.join(dirpath, name), self.sandbox)
                    names.append(rel.replace(os.sep, "/"))
                if truncated:
                    break
        except OSError:
            return {"names": [], "truncated": True}
        self._keep_sandbox_outputs(names)
        return {"names": names, "truncated": truncated}

    def _render(
        self, stem: str, timings: dict | None = None, preview_dpi: int | None = None
    ) -> dict:
        """导出预览 SVG + 重建 manifest（语义在 `figsession`，这里只是老名字）。"""
        return self.session.render(stem, timings, preview_dpi)

    # ---------------- legacy 信封（无 protocol_version） ----------------
    def handle(self, req: dict) -> dict:
        """老的扁平协议。**响应形状一字不改**——手工调试与旧调用方靠它。"""
        self._requested_input_declaration = None
        cmd = req.get("cmd")
        if cmd == "ping":
            return {"ok": True}
        if cmd == "shutdown":
            raise SystemExit(0)
        if cmd == "svg_scaffold":
            # 会话无关：不 import 用户脚本、不建 Figure 会话（ADR 0182 的脚手架）
            from . import svgchart

            try:
                result = svgchart.scaffold_fragment(
                    req.get("model", {}),
                    req.get("frame", {}),
                    salt=str(req.get("salt", "tavotto")),
                )
            except (ValueError, KeyError) as exc:
                code = getattr(exc, "code", None)
                return {"ok": False, "code": code or "svg_scaffold_invalid", "error": str(exc)}
            return {
                "ok": True,
                "fragment_b64": base64.b64encode(result["fragment"]).decode("ascii"),
                "facts": result["facts"],
            }
        if req.get("artifact_source") is not None or self.session.artifact_source is not None:
            return {
                "ok": False,
                "code": "artifact_source_unavailable",
                "error": "Selected artifacts require protocol v1.",
                "reason": "unsupported_render_state",
            }
        if cmd == "build":
            # legacy 形状一字不变（test_legacy_envelope_keeps_the_old_response_shape）：`source_sha256` 只给 v1 信封
            return {
                "ok": True,
                **{
                    k: v
                    for k, v in self.build().items()
                    if k
                    not in {
                        "source_sha256",
                        "redirected_write_attempts",
                        "sandbox_files",
                        "inputs_read",
                        "locked_writes",
                    }
                },
            }
        if cmd == "export" and req.get("saved_background_from") is not None:
            return {
                "ok": False,
                "code": "bad_request",
                "error": "Saved backgrounds require protocol v1.",
            }
        if cmd == "export" and (req.get("require_built") or req.get("snapshot_only")):
            if not self.built or req.get("stem") not in self.session.states:
                return {
                    "ok": False,
                    "code": "svg_source_unavailable",
                    "error": "An already built Figure session is required for SVG capture.",
                }
        if not self.built:
            self.build()

        stem = req.get("stem", "")
        states = self.session.states
        failure = self.session.failures.get(stem)
        if stem not in states and failure is not None:
            return {
                "ok": False,
                "code": failure["code"],
                "error": f"stem {stem} 的预览没能捕获: {failure['message']}",
                "known": sorted(states),
            }
        if stem not in states:
            return {
                "ok": False,
                "error": f"stem 不存在: {stem}",
                "known": sorted(states),
                **self._probe_miss_facts(),
            }

        if cmd == "override":
            return {"ok": True, **self.session.do_render(stem, req.get("patches", []))}
        if cmd == "preview_png":
            return {
                "ok": True,
                **self.session.do_preview_png(
                    stem,
                    req.get("patches", []),
                    int(req.get("width", 400)),
                    str(req.get("tag", "p")),
                    req.get("with_manifest", False),
                ),
            }
        if cmd == "render_png":
            return {"ok": True, **self.session.do_render_png(stem, int(req.get("width", 800)))}
        if cmd == "export":
            return {
                "ok": True,
                **self.session.do_export(
                    stem,
                    req.get("patches", []),
                    req["path"],
                    req.get("format", "pdf"),
                    int(req.get("dpi", 600)),
                    **({"svg_path": req["svg_path"]} if req.get("svg_path") is not None else {}),
                    **({"snapshot_only": True} if req.get("snapshot_only") else {}),
                    **({"svg_fonttype": req["svg_fonttype"]} if req.get("svg_fonttype") else {}),
                    **(
                        {"svg_text_path": req["svg_text_path"]}
                        if req.get("svg_text_path") is not None
                        else {}
                    ),
                    **({"transparent": True} if req.get("transparent") is True else {}),
                ),
            }

        return {"ok": False, "error": f"未知指令: {cmd}"}

    # ---------------- 协议 v1 ----------------
    def ensure_built(self, timings: dict | None = None) -> None:
        """`_ensure_built`，失败时另带一条事实：这一遍有没有把存图的错误抛给过脚本（父进程据此决定重跑）。"""
        try:
            self._ensure_built(timings)
        except ProtocolError as exc:
            if _SAVE_RAISED:
                exc.extra[figcapture.SAVE_RAISED_IN_COPY] = True
            raise

    def _ensure_built(self, timings: dict | None = None) -> None:
        """按需 build；用户脚本炸了报 script_error（重试没有意义）。

        `timings` 一路传下去：冷启动的 render 里 `script_build_ms` 才是那几十秒
        的去向，不带上的话响应里只剩几毫秒的 apply/draw，读数与用户的体感完全
        对不上。

        build 里除了跑脚本还有 mkdir / 预览 SVG 落盘，理论上也会因磁盘问题
        失败——这里**一律归到 script_error**：绝大多数是脚本自己的问题，
        而把两者分开需要猜 traceback 的来源，猜错比归错更难排查。
        真正的原因永远在 `error.traceback` 里原样带着。
        （`missing_dependency` 由父进程按 traceback 正则单独识别，先于 code。）
        """
        if self.built:
            return
        self.configure_run({})
        try:
            self.build(timings)
        except ProtocolError:
            # build 自己已经分好类的（脚本要命令行参数 / 脚本主动 exit）原样上抛
            raise
        except Exception as exc:  # noqa: BLE001 — 转成结构化错误，进程不退出
            fatal = wireproto.fatal_error_of(exc)
            if fatal is not None:
                raise fatal from exc  # 预览产物对读方不可信：不归 script_error
            timed_out = [
                r
                for r in (self._input_channel.record if self._input_channel else [])
                if r.get("timed_out")
            ]
            if timed_out:
                # 有一问等到超时、按 EOF 交给了脚本，脚本没接住（ADR 0099 §三）：说「没人回答」，
                # 不说笼统的「脚本执行失败」——用户的下一步是去作答，不是去改脚本
                minutes = round(scriptinput.wait_timeout() / 60, 1)
                raise ProtocolError(
                    SCRIPT_INPUT_TIMEOUT,
                    f"脚本在等输入，等了 {minutes:g} 分钟没有回答，按输入结束（EOF）处理后脚本失败了："
                    f"{exc}",
                    retryable=False,
                    traceback_text=traceback.format_exc(),
                    # 读取方式随错误带出：等到超时的若是 getpass，界面要按口令说明（Codex #973）
                    extra={
                        "prompt": timed_out[-1].get("prompt", ""),
                        "minutes": minutes,
                        "input_kind": timed_out[-1].get("kind", ""),
                    },
                ) from exc
            missing = figcapture.missing_input_of(exc, self._input_misses)
            if missing is not None:
                # 脚本要读的文件不存在、而且对得上是哪一次只读打开落空的（ADR 0106 §一）：
                # 用户的下一步是指认数据在哪，不是去读 traceback
                raise ProtocolError(
                    MISSING_INPUT,
                    # 原始异常原样接在后面：只拿到 message 的入口（准备接口）也看得到真正的报错
                    f"脚本要读取的文件不存在: {missing['requested']}（{type(exc).__name__}: {exc}）",
                    retryable=False,
                    traceback_text=traceback.format_exc(),
                    extra={"missing_input": missing},
                ) from exc
            if _write_denied_by_folder(exc, _WRITE_ATTEMPTS):
                # 脚本想写的文件夹没有写入权限（只读项目）：用户的下一步是另存一份到自己的文件夹，
                # 不是读 traceback，更不是换环境 / 让 AI 改脚本。traceback 仍随错误带出，供诊断
                raise ProtocolError(
                    OUTPUT_FOLDER_READ_ONLY,
                    f"脚本想写的文件夹没有写入权限，因此某些输出文件未生成: {type(exc).__name__}",
                    retryable=False,
                    traceback_text=traceback.format_exc(),
                ) from exc
            # 不是一次落空的只读打开、但异常链里确实有「文件不存在」（C++ 读取器）：码仍是
            # script_error，只多带一份事实；对不对得上脚本里哪串常量由父进程判（ADR 0110 §一）
            enoent = figcapture.enoent_fact(exc)
            facts: dict = {"enoent": enoent} if enoent else {}
            facts.update(self._probe_miss_facts())
            # 缺依赖的结构化事实：敏感运行会丢掉自由文本（父进程本来从消息 / traceback 里认出缺哪个包），
            # 在丢之前先把「顶层模块名」这一个安全事实带上，依赖修复 / 环境交接才不会丢
            facts.update(self._missing_module_fact(exc))
            facts.update(self._unreadable_folder_fact(exc))
            facts.update(self._foreign_abi_fact(exc))
            facts.update(self._os_policy_fact(exc))
            facts.update(self._image_format_fact(exc))
            facts.update(self._missing_command_fact(exc))
            facts.update(_script_site_fact(exc, self.script, sensitive=bool(self.sensitive_argv)))
            raise ProtocolError(
                "script_error",
                _script_error_message(exc, self.script),
                retryable=False,
                traceback_text=traceback.format_exc(),
                extra=facts or None,
            ) from exc

    def _observe_external_modules(self, exc: BaseException | None) -> list[str]:
        """这次脚本运行里加载过的、位于项目外的本地 `.py` 模块（`figcapture.observed_external_modules`）。
        失败时再并上异常链 traceback 帧里的文件：导入到一半抛错的模块会被解释器从 `sys.modules` 摘掉。
        只读、任何意外都当没有，绝不盖掉脚本原来的结果或错误。"""
        try:
            frames: list[str] = []
            seen = 0
            cur = exc
            while cur is not None and seen < 8:
                tb = cur.__traceback__
                while tb is not None and len(frames) < 200:
                    frames.append(tb.tb_frame.f_code.co_filename)
                    tb = tb.tb_next
                cur = cur.__cause__ or cur.__context__
                seen += 1
            return figcapture.observed_external_modules(
                str(self.figures_dir),
                sys.modules,
                getattr(self, "_path_baseline", ()),
                (str(Path(__file__).resolve().parent), str(self.guard_root)),
                extra_files=frames,
            )
        except Exception:  # noqa: BLE001
            return []

    def configure_selftest_probe(self, payload: dict) -> None:
        """协议层钩子：build 载荷里的 `selftest_probe`（布尔）。别的值一律当没给。"""
        self._selftest_probe = payload.get("selftest_probe") is True

    def selftest_probe_facts(self) -> dict:
        """协议层钩子：探针开关打开时，回复（成功与失败都）带账本的**位置类别**与摘要；没开就 `{}`。

        `selftest_zones` = `BlockedFileOps.zones`（`[{op, kind, zone, count}]`，路径不出进程）；
        `selftest_fidelity` = 账本 `summary()`（闭集枚举 + 计数）。位置的根：输出目录、会话沙盒、项目（图库根）、系统临时目录。"""
        ledger = self._blocked_ops
        if not self._selftest_probe or ledger is None:
            return {}
        import tempfile

        roots = [
            ("out", self.out_dir),
            ("sandbox", self.sandbox),
            ("project", self.figures_dir),
            ("temp", tempfile.gettempdir()),
        ]
        return {"selftest_zones": ledger.zones(roots), "selftest_fidelity": ledger.summary()}

    def external_module_facts(self) -> dict:
        """协议层（`wireproto`）的钩子：build 失败的错误也带上同一份事实（成功路径在 `build_result`）。
        没有就回 `{}`——响应形状与没装这层观察时逐字节相同（加字段，不升协议版本）。"""
        if (
            self.sensitive_argv
        ):  # 与失败路径（`diagnostic_response` 白名单剥掉它）同一口径：敏感运行一律不带
            return {}
        mods = getattr(self, "_external_modules", None)
        return {"external_modules": list(mods)} if mods else {}

    def _probe_miss_facts(self) -> dict:
        """沙盒 cwd 下落空的探路调用（#1254）→ 错误 / 响应里的 `probe_misses`；一条都没有回 `{}`
        （响应形状与没装这层观察时逐字节相同）。是不是「脚本目录里找得到」由父进程判。"""
        items = getattr(self, "_probe_misses", None)
        return {"probe_misses": list(items.items)} if items is not None and items.items else {}

    def probe_miss_facts(self) -> dict:
        """协议层（`wireproto`）的钩子：`unknown_stem` 之类「没出图」的错误也带上同一份事实。"""
        return self._probe_miss_facts()

    def _own_roots(self) -> tuple[str, ...]:
        """项目根与脚本目录；在项目副本里跑时连同原来的那两处——脚本可能写死了原项目的路径（ADR 0255）。"""
        return figcapture.own_roots(self.figures_dir, self.script.parent, self.guard_root)

    def _unreadable_folder_fact(self, exc: BaseException) -> dict:
        """跳过之后仍失败、而失败是「脚本加进 `sys.path` 的项目外目录读不了」：`{"unreadable_folder": {"folder": 目录名}}`。
        判据与目录名清洗在 `bridgeboot.unreadable_folder_facts`（native 同一份）；公开事实只给目录名，不带路径；
        完整路径只在私有键 `unreadable_folder_private`（给父进程登记修复令牌，敏感运行的白名单不放行它）。"""
        fact, private = bridgeboot.unreadable_folder_facts(
            exc,
            getattr(self, "_path_baseline", ()),
            self._own_roots(),
            (sys.prefix, sys.base_prefix, sys.exec_prefix, *_INTERPRETER_PACKAGE_DIRS),
        )
        return {"unreadable_folder": fact, "unreadable_folder_private": private} if fact else {}

    def _foreign_abi_fact(self, exc: BaseException) -> dict:
        """失败是「脚本加进 `sys.path` 的私有目录里的编译扩展是为别的 Python 小版本编的」：`{"foreign_abi_folder": {...}}`。
        判据在 `bridgeboot.foreign_abi_facts`（native 同一份）；完整路径只在私有键 `foreign_abi_folder_private`
        （给父进程登记「跳过这个文件夹」的令牌，敏感运行的白名单不放行它）。任何意外都当没有。"""
        try:
            fact, private = bridgeboot.foreign_abi_facts(
                exc,
                (sys.prefix, sys.base_prefix, sys.exec_prefix, *_INTERPRETER_PACKAGE_DIRS),
                self._own_roots(),
                (str(self.figures_dir), str(self.guard_root)),
            )
        except Exception:  # noqa: BLE001 — 绝不盖掉原来的脚本错误
            return {}
        return {"foreign_abi_folder": fact, "foreign_abi_folder_private": private} if fact else {}

    def _os_policy_fact(self, exc: BaseException) -> dict:
        """失败是「Windows 的系统安全策略拒绝装载一个编译扩展」（智能应用控制 / WDAC / AppLocker，TVD-4H2M）：
        `{"os_policy_block": {"winerror", "policy", "module"?}}`。判据在 `bridgeboot.os_policy_block_facts`（native 同一份）；
        不带路径与系统文案。敏感运行里模块名的带出纪律与 `_missing_module_fact` 完全一致（`_module_attributable_to_script`）。"""
        try:
            fact = bridgeboot.os_policy_block_facts(
                exc, None if not self.sensitive_argv else self._module_attributable_to_script
            )
        except Exception:  # noqa: BLE001 — 绝不盖掉原来的脚本错误
            return {}
        return {"os_policy_block": fact} if fact else {}

    def _image_format_fact(self, exc: BaseException) -> dict:
        """失败是「图片内容与扩展名不符」（JPEG 存成 `.png`，TVD-3MWS）：`{"image_format_mismatch": {...}}`。
        判据在 `bridgeboot.image_format_facts`（native 同一份）；只认项目根 / 脚本目录之内的文件；敏感运行里与 argv token
        有关的文件名不带。只读文件前 16 字节，任何意外都当没有，绝不盖掉原来的脚本错误。"""
        try:
            fact = bridgeboot.image_format_facts(
                exc,
                self._own_roots(),
                self.script_argv if self.sensitive_argv else (),
                # 只有沙盒 cwd 才有只读回退可镜像；「在脚本目录里运行」时相对路径本来就指向项目
                sandbox_dir=str(self.sandbox) if self.workdir is None else None,
                script_dir=str(self.script.parent),
            )
        except Exception:  # noqa: BLE001
            return {}
        return {"image_format_mismatch": fact} if fact else {}

    def _missing_command_fact(self, exc: BaseException) -> dict:
        """脚本拉起外部命令却找不到可执行文件：`{"missing_command": {...}}`（`cmddiag.collect`，用本 worker 的 env）。
        敏感运行里命令名不在公开白名单就置空；只读检查，任何意外都当没有，绝不盖掉原来的脚本错误。"""
        try:
            return _PKG.cmddiag.collect(exc, sensitive=bool(self.sensitive_argv))
        except Exception:  # noqa: BLE001
            return {}

    def _missing_module_fact(self, exc: BaseException) -> dict:
        """缺依赖的结构化事实：`{"missing_dependency": True, "missing_module": 顶层包名?}`；不是缺依赖回 `{}`。

        只取解释器自己填的 `ModuleNotFoundError.name`，不解析消息文本（文本里可能引了 argv）。带点的名字
        （已装包的子模块）不算缺依赖，与父进程 `pool.missing_module` 同一判据。

        **敏感运行里模块名只在能独立归因到脚本时才带出**：名字可以由敏感 argv 变形而来
        （`importlib.import_module(sys.argv[1] + ".sub")`、`--plugin=pkg` → name == "pkg"），整串比较
        认不出。所以敏感运行只有两种情况带名字：入口脚本源码里有静态 `import x` / `from x import …`
        且 x 就是这个顶层包（`_static_import_roots`），并且名字与任一敏感 token 无关（casefold 子串，
        任一方向）。否则只带分类标志 `missing_dependency`，父进程走通用缺依赖提示、不带模块名。"""
        seen = 0
        cur: BaseException | None = exc
        while cur is not None and seen < 16:
            if isinstance(cur, ModuleNotFoundError):
                name = getattr(cur, "name", None)
                if not (isinstance(name, str) and _MODULE_NAME_RE.fullmatch(name)):
                    return {}
                facts: dict = {"missing_dependency": True}
                if not self.sensitive_argv or self._module_attributable_to_script(name):
                    facts["missing_module"] = name
                return facts
            cur = cur.__cause__ or cur.__context__
            seen += 1
        return {}

    def _sensitive_tex_fact(self, err: dict) -> dict:
        """敏感运行丢掉自由文本**之前**，先把 TeX 工具链失败的结构化事实（`texdiag`）留下来——否则父进程
        只剩一句占位，缺 latex / 缺宏包又退回成笼统的脚本错误。只带闭集与白名单清洗过的值：`line`（LaTeX
        的 `! …` 一行，可能引到图内文字）一律不带；文件名与任一敏感 token 有关（casefold 子串，任一方向，
        与缺依赖模块名同一判据）也不带。build / render / export 的失败都经这里，与阶段无关。"""
        fact = _PKG.texdiag.classify(f"{err.get('message') or ''}\n{err.get('traceback') or ''}")
        if fact is None:
            return {}
        out = fact.as_fact()
        out.pop("line", None)
        name = str(out.get("file") or "").casefold()
        if name and any(
            (t := str(token).casefold()) and (t in name or name in t) for token in self.script_argv
        ):
            out.pop("file", None)
        return out

    def _module_attributable_to_script(self, name: str) -> bool:
        folded = name.casefold()
        for token in self.script_argv:
            t = str(token).casefold()
            if t and (t in folded or folded in t):
                return False
        return name in _static_import_roots(self.script_source)

    def _fidelity_summary(self) -> dict | None:
        """本轮账本的 `fidelity` 段（闭集枚举 + 计数）；有弱信号时在 worker.log 留一行供诊断。"""
        ledger = self._blocked_ops
        if ledger is None:
            return None
        summary = ledger.summary()
        if summary["level"] != figcapture.BlockedFileOps.LEVEL_NONE_OBSERVED:
            print(f"[fidelity] {json.dumps(summary, ensure_ascii=False)}", file=sys.stderr)
        return summary

    def _script_targets(self) -> dict:
        """每张 savefig 图的存盘目的地（`SavefigObservations.script_targets`，ADR 0171）。"""
        found = {}
        for stem, fig in self.session.capture.items():
            targets = self.session.savefig_observations.script_targets(
                fig, self.script.parent, self.workdir or self.sandbox, self.figures_dir
            )
            if targets is not None:
                found[stem] = targets
        return found

    def build_result(self, timings: dict) -> dict:
        """v1 build 响应的 body（分派逻辑在 `wireproto.V1Handler`）。

        `descriptors` 与 `runtime`（执行侧自报的解释器 / prefix / 关键包版本 /
        实际 cwd，ADR 0053）都是加字段，不升协议版本（ADR 0003 §1）；**只在 v1
        出现**，legacy 信封的形状一字不改（与 `timings` 同一条纪律）。`runtime`
        在 build 之后现量：cwd 那一项要的是脚本**真正**跑在哪个目录里。
        """
        return {
            **self._stems_summary(),
            "descriptors": self._descriptor_cache,
            "replay_inputs": self._replay_inputs,
            "savefig_observations": self.session.savefig_observations.report(),
            "script_targets": self._script_targets(),
            **(
                {"artifact_probe": self.session.artifact_probe}
                if self.session.artifact_source is not None
                else {}
            ),
            "runtime": figsession.runtime_report(
                inputs=self._inputs_report,
                fidelity=self._fidelity_summary(),
                import_skips=bridgeboot.skip_events(),
                gui_backends=bridgeboot.gui_backend_events(),
            ),
            # 沙盒里落空的相对探路调用（#1254）：只在有记录时才有这个字段，响应形状不变
            **self._probe_miss_facts(),
            # 脚本自己加进 sys.path 的项目外目录里加载过的本地模块（诊断包「脚本源码」用）：同样只在有时才有
            **self.external_module_facts(),
            **self.selftest_probe_facts(),
            # 本次 build 实际用到的每一问（ADR 0099 §二）：写回的一次性重放按它严格重放；T08 起带上下文摘要，
            # 口令那一问只有 `secret: true`、没有答案（记账里本来就没有）
            "script_inputs": [
                {
                    **{k: r.get(k) for k in ("index", "kind", "prompt", "context", "answer")},
                    **({"prompt_id": r["prompt_id"]} if "prompt_id" in r else {}),
                    **({"secret": True} if r.get("secret") else {}),
                }
                for r in (self._input_channel.record if self._input_channel else [])
            ],
        }


def _json_default(o):
    try:
        return float(o)
    except (TypeError, ValueError):
        return str(o)


_MAX_SANDBOX_FILES = 200
SANDBOX_KEEP_DIRNAME = ".tavotto-sandbox"
_MAX_KEPT_FILE_BYTES = 8 * 1024 * 1024
_MAX_KEPT_TOTAL_BYTES = 64 * 1024 * 1024
_SANDBOX_INTERNAL = frozenset({"__pycache__"})


def _parse_write_roots(raw) -> list[str] | None:
    """`--write-roots` 的 JSON 数组；没给 = None（不装绊线）。给了却坏了**不**当成没给：
    绊线是安全边界，参数坏了宁可让这条会话起不来（`SystemExit`），也不静默退回不设防。"""
    if raw is None:
        return None
    try:
        roots = json.loads(raw)
    except ValueError:
        roots = None
    if not isinstance(roots, list) or not all(isinstance(r, str) and r for r in roots):
        raise SystemExit("--write-roots 必须是非空字符串的 JSON 数组")
    return roots


def _parse_ignore_paths(raw) -> list[str]:
    """`--ignore-paths` 的 JSON 数组；没给 / 坏了就当没有（只是不忽略任何目录，旧行为）。"""
    if not raw:
        return []
    try:
        paths = json.loads(raw)
    except ValueError:
        return []
    return [p for p in paths if isinstance(p, str) and p] if isinstance(paths, list) else []


def _parse_remap(raw) -> list[dict]:
    """`--input-remap` 的 JSON → 校验过的规则；坏了就当没有（渲染照跑，只是不改道）。"""
    if not raw:
        return []
    try:
        return figcapture.clean_remap_rules(json.loads(raw))
    except ValueError:
        return []


def _startup_picker_metadata() -> dict:
    """Only the isolated, blank Windows interpreter can overlap this work with startup."""
    if (
        sys.platform != "win32"
        or not sys.flags.isolated
        or not sys.dont_write_bytecode
        or not _waiting_for_startup_argv()
    ):
        return {}
    try:
        from matplotlib import font_manager

        return _PKG.facemetadata.windows_picker_metadata(
            font_manager.fontManager.ttflist,
            _PKG.overrides.open_font_face,
            _PKG.overrides.FONT_FILE_SUFFIXES,
        )
    except Exception:
        # This is an optional cache. Directory or API failures leave normal lookup intact.
        return {}


def _adopt_picker_metadata(worker: Worker, measured: dict) -> None:
    """Keep project reads, explicit remaps and constrained sessions on the ordinary path."""
    if not measured or worker.input_remap or worker.write_roots is not None:
        return
    for key, value in measured.items():
        if not Path(key[0]).is_relative_to(worker.figures_dir):
            _PKG.facemetadata.imported[key] = value


def _accept_startup_argv() -> None:
    """Only the packaged worker waits for its argv. Read one private line
    before starting the ordinary v1 handshake. Never consume a worker frame.
    """
    if not _waiting_for_startup_argv():
        return
    if not sys.dont_write_bytecode:
        raise SystemExit(2)
    raw = sys.stdin.buffer.readline(1_048_577)
    if not raw.endswith(b"\n") or len(raw) > 1_048_576:
        raise SystemExit(2)
    try:
        header = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        raise SystemExit(2) from None
    if not isinstance(header, dict):
        raise SystemExit(2)
    argv, log = header.get("argv"), header.get("log_path")
    if (
        not isinstance(argv, list)
        or argv[:1] != ["--script"]
        or any(not isinstance(a, str) or "\0" in a for a in argv)
        or "--task" in argv
        or not isinstance(log, str)
        or "\0" in log
        or not os.path.isabs(log)
    ):
        raise SystemExit(2)
    # The initial process had only workerd's startup log. Switch before any
    # project action and before enabling the crash handler, like a direct spawn.
    sys.stderr.flush()
    try:
        fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    except OSError:
        fd = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(fd, sys.stderr.fileno())
    finally:
        os.close(fd)
    sys.argv[1:] = argv
    if getattr(sys, "orig_argv", [])[-1:] == [_WAIT_ARGV]:
        sys.orig_argv[-1:] = argv


def main() -> None:
    ap = argparse.ArgumentParser()
    target = ap.add_mutually_exclusive_group(required=True)
    target.add_argument("--script")
    target.add_argument("--task", choices=["chart"])
    # 影子脚本：字节读自这里、`__file__` 仍是 --script（校验运行不往用户项目写文件；没给 = 旧行为）
    ap.add_argument("--script-source", default=None)
    ap.add_argument("--figures-dir", required=True)
    # ADR 0255：在项目副本里跑时给出原项目——`--figures-dir` 是副本，守卫与覆盖层只护原项目，副本里的读写照实执行
    ap.add_argument("--guard-root", default=None)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--sandbox", required=True)
    # ADR 0047：给了就把 cwd 切到这里（脚本目录）而不是沙盒；沙盒仍是写入边界的参照
    ap.add_argument("--cwd", default=None)
    # ADR 0106：用户指认过的只读改指表（JSON 数组）；没有规则时不出现
    ap.add_argument("--input-remap", default=None)
    # Only the opaque identity is public; exact argv arrives over the request pipe.
    ap.add_argument("--run-config", default="")
    # #898：写入根绊线的授权根（JSON 数组）；只有 MCP 来源的运行才出现，没有它 = 不装（旧 argv 逐字节不变）
    ap.add_argument("--write-roots", default=None)
    # ADR 0154：用户选择「跳过这个文件夹」的目录（JSON 数组，绝对路径）；没有决定时不出现
    ap.add_argument("--ignore-paths", default=None)
    # ADR 0162：图名别名表（JSON `[[原图名, 登记图名], …]`）；没有别名时不出现
    ap.add_argument("--stem-aliases", default=None)
    ap.add_argument("--entry", default="main")
    # ADR 0196：包里的脚本用相对导入时按模块运行（`python -m 包.模块`）；只在判据成立时出现，没有它 = 照旧 `run_path`
    ap.add_argument("--as-module", default=None)
    ap.add_argument("--preview-dpi", type=int, default=200)

    # 协议管道钉死 UTF-8。Windows 的默认 stdio 编码跟着系统区域走（常是
    # cp1252/cp936），而回应里 ensure_ascii=False——中文标签、µ、⁻¹ 这类字符
    # 一出现就 UnicodeEncodeError 把 worker 整个打死，表现为「worker 无响应」。
    # errors="replace" 是最后一道保险：宁可某个字符显示成 ? 也不能让会话崩掉。
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    picker_metadata = _startup_picker_metadata()
    _accept_startup_argv()

    # 硬崩溃（access violation / segfault / abort：DLL 冲突、C 扩展里的越界）不经过
    # Python 的异常机制，进程当场消失，worker.log 里一个字都没有——父进程只看得到
    # 管道 EOF，报出来的是一句「渲染进程崩溃」，用户与我们都无从下手（issue #435
    # 的诊断包里正是 24 条这样的空记录）。faulthandler 让 CPython 在那一刻把
    # Python 栈写进 stderr（就是 worker.log）：崩在哪个 import、哪句 draw 一眼可见。
    # 装在 stderr 重配之后：它记的是**此刻**的 fd。3.14 起默认还会附一段 C 栈
    # （二三十行 `Binary file …`），把最有用的 Python 帧顶出日志尾巴——关掉它，
    # 各版本给出同一形状；老版本没有这个形参就按老样子开。
    try:
        faulthandler.enable(file=sys.stderr, all_threads=True, c_stack=False)
    except TypeError:
        faulthandler.enable(file=sys.stderr, all_threads=True)

    worker = Worker(ap.parse_args())
    _adopt_picker_metadata(worker, picker_metadata)
    del picker_metadata

    # 协议管道的引用在这里定死：build 期间 `sys.stdin` 会被换成给脚本用的桥接对象（ADR 0099），
    # 协议循环读的永远是这一个
    protocol_in = sys.stdin
    # A private stream survives sensitive-session redirection of the public fd 1.
    # It is non-inheritable, so user subprocesses only inherit the discard pipe.
    protocol_fd = os.dup(sys.stdout.fileno())
    os.set_inheritable(protocol_fd, False)
    protocol_out = os.fdopen(protocol_fd, "w", encoding="utf-8", errors="replace")
    _detach_public_stdout()
    try:
        for line in protocol_in:
            line = line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except ValueError as exc:
                # 连信封都解析不出来，无从判断对方说的是哪套协议：按 v1 的错误
                # 形状回（request_id 只能是 null），至少 code 是可读的。
                resp = wireproto.v1_error({}, ProtocolError("bad_request", f"JSON 解析失败: {exc}"))
                resp = worker.diagnostic_response(resp)
                protocol_out.write(json.dumps(resp, ensure_ascii=False) + "\n")
                protocol_out.flush()
                continue
            try:
                resp = wireproto.respond(worker, req, legacy=worker.handle)
            except SystemExit:
                break
            except Exception as exc:  # noqa: BLE001 — 结构化返回，进程不退出
                resp = {"ok": False, "error": str(exc), "traceback": traceback.format_exc()}
            resp = worker.diagnostic_response(resp)
            # `allow_nan=False`：**NaN / Infinity 不是 JSON**（RFC 8259），
            # 而 Python 的 `json.dumps` 默认会把它们当字面量写出去、`json.loads`
            # 也照收——于是 Python 渲染池一路绿灯，而 workerd（Rust serde_json）
            # 严格拒收整帧、报「往协议管道里写了非 JSON 的内容」并重启会话。
            # 同一份响应，两条控制面两个结果，而症状指向的是「协议错乱」，
            # 与真实原因（某个包围盒是 inf）毫不相干。
            #
            # 几何那一层已经有总闸（`manifest._finite_geometry`），这里是**底线**：
            # 将来别处再漏一个非有限值时，它变成一条**结构化错误**（两条控制面
            # 表现一致、说得出是哪个字段），而不是一条只在其中一条上炸的坏帧。
            try:
                line = json.dumps(resp, ensure_ascii=False, default=_json_default, allow_nan=False)
            except ValueError as exc:
                line = json.dumps(
                    {
                        "ok": False,
                        "code": "non_finite_response",
                        "error": f"响应里有非有限数值，无法编成合法 JSON: {exc}",
                        "request_id": (req or {}).get("request_id")
                        if isinstance(req, dict)
                        else None,
                    },
                    ensure_ascii=False,
                )
            protocol_out.write(line + "\n")
            protocol_out.flush()
    finally:
        _stop_output_drainer(worker._private_output)
        protocol_out.close()


if __name__ == "__main__":
    main()
