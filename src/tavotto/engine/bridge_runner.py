#!/usr/bin/env python3
"""Tavotto native bridge runner —— **交给用户自己那个 Python 去执行的那份代码**。

    <用户的 python>  /绝对路径/bridge_runner.py  <bridge 参数> -- <用户的参数>

用户环境里**不需要也不允许**安装 Tavotto（ADR 0020 §3）：科研项目的
`.venv` 里往往只有 matplotlib / numpy / pandas / 项目自己的包，要求
`pip install tavotto` 既是门槛也是污染。所以这份文件靠绝对路径被调用，
自己把需要的引擎模块装进一个**私有包命名空间**（见 `bridgeboot`）。

它与 safe worker（`worker.py`）的分工：

| | safe worker | native bridge runner |
|---|---|---|
| 解释器 | Tavotto 挑 | **用户 invocation 里那一个** |
| cwd | 沙盒 | **用户的 cwd 原样**（继承，不动） |
| argv | `[脚本自身]` | **用户的原样** |
| savefig | 吞掉 | **透传**（照常写文件）+ 捕获 |
| 写/删守卫 | 有 | **无**（脚本拥有用户的全部权限） |
| stdout | 重定向到 stderr | **原样是用户的**（协议走独立 socket） |
| 控制通道 | stdin/stdout 行协议 | 127.0.0.1 loopback + token |
| 协议信封 | worker v1 | **同一个 worker v1**（`wireproto`） |
| Figure 编辑语义 | `figsession` | **同一个 `figsession`** |

Tavotto adds hooks, not privileges：本 runner 不给用户脚本任何它自己敲
`python figure.py` 时没有的权限——不开网络、不放宽文件系统、不改 env、
不代它起子进程。

## 线程模型

**控制循环跑在主线程上，全程只有主线程。** 用户脚本在主线程里创建 Figure，
override / canvas.draw / savefig 也必须在主线程执行（matplotlib 不是线程
安全的）。后台线程读 socket 再回主线程投递是可行的设计，但"没有后台线程"
是更强的保证：不存在的线程不会在某次重构后开始动 Figure。
`figsession.LiveFigureSession` 另有一条线程身份断言兜底。

代价是：脚本正在跑的时候没人读 socket，父进程的请求会等到下一个屏障。
这是**诚实的**——那时候本来就还没有 Figure 可编辑。

## 屏障（barrier）

    plt.show()  →  收 Gcf  →  进屏障（服务控制循环）  →  收到 continue  →  返回 → 脚本继续
    脚本结束    →  收 Gcf  →  进屏障  →  收到 shutdown/continue  →  进程退出

屏障是**用户主线程**停在那里服务请求的一段时间，不是另一个线程。
"""

from __future__ import annotations

import argparse
import builtins
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import socket
import sys
import threading
import traceback
import types

_HERE = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------------------
# 第一件事：把 CPython 自动塞进来的「脚本自己的目录」摘掉。
# 留着它 = engine 目录常驻用户的 sys.path[0] = 用户项目里的 manifest.py /
# overrides.py / config.py 被我们顶掉。理由与看护见 bridgeboot 模块头。
# ---------------------------------------------------------------------------
_ENGINE_DIR_WAS_ON_PATH = False
if sys.path and os.path.abspath(sys.path[0]) == _HERE:
    del sys.path[0]
    _ENGINE_DIR_WAS_ON_PATH = True

# bridgeboot 自己也得装进来，而且**不能**靠 sys.path（那正是它要防的事）。
# 按文件路径直接加载，模块名带 `tavotto_bridge_` 前缀——用户项目里不可能有
# 同名模块，而它会留在 sys.modules 里（钩子对象活在这条闭包上）。
_boot_spec = importlib.util.spec_from_file_location(
    "tavotto_bridge_boot", os.path.join(_HERE, "bridgeboot.py")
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

#: 与 safe worker 同一个装配点（ADR 0153）：用户脚本往 `sys.path` 里塞了当前账户读不了的项目外目录时，
#: 换下一个位置继续找。native 的契约本来是「与 `python fig.py` 一致」，这是有意偏离，只在读不了时生效；
#: 不写 stderr（那是用户的终端），记录随回执的 `runtime.import_skips` 回去。
bridgeboot.install_unreadable_import_skipper()
#: 项目的运行环境里的 DLL 目录（ADR 0221 修订 §九-2）：与 safe worker 同一个装配点，在用户脚本之前
bridgeboot.install_run_dll_directories()
_PATH_BASELINE = list(sys.path)

#: 第一阶段只装纯标准库（捕获策略 + patch 规范化 + 执行事实）。**绝不在这里装
#: manifest / overrides**——它们在模块层 import matplotlib 与 numpy，而
#: `import matplotlib` 会当场读 cwd 下的 matplotlibrc、钉死 rcParams，
#: 用户脚本自己那句 `matplotlib.use(...)` 的语义就不一样了。
_PHASE1 = ("figcapture", "patchspec", "executionfact", "longpath", "inputdeclaration", "cmddiag")
#: 第二阶段（屏障那一刻才装）：要 matplotlib/numpy 的那几个，而那时用户早就
#: import 过了；外加只被它们平铺 import 到的纯标准库模块。
#:
#: **平铺 import 进来的那一层也要列在这里。** `bridgeboot._TOPLEVEL_TO_RESTORE`
#: 只保证「顶层名字还得回去」，保证不了「该进私有包的都进了」——漏掉的那个
#: 会以真·顶层模块的身份装在用户进程里，`__name__` 不带包前缀、私有包里也取
#: 不到它，第二个消费者还会再装一份（`load_engine_modules` 注释里警告的「两份
#: figcapture」同款）。
_PHASE2 = (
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
    "figrelations",
    "seriesrole",
    "manifest",
    "previewbudget",
    "preview_complexity",
    "preview_hybrid",
    "teedraw",
    "figsession",
    "wireproto",
)

_PKG = bridgeboot.load_engine_modules(_HERE, _PHASE1)
figcapture = _PKG.figcapture

#: 捕获表（第一阶段就要用，那时还没有 LiveFigureSession——它要 matplotlib）。
_CAPTURE: dict = {}
_CAPTURE_SOURCE: dict = {}
#: stem -> 认领它的 savefig 调用（`figcapture.record_savefig_call` 记账），同步进会话
_CAPTURE_SAVEFIG: dict = {}
#: stem -> 与 `_CAPTURE_SAVEFIG[stem]` 逐项对齐的 `bbox_extra_artists` 对象（算图幅用，ADR 0098）
_CAPTURE_EXTRAS: dict = {}
#: stem -> {files: 目标文件键 -> 最近写它的 Figure 弱引用, log: 影子日志}（`figcapture.note_savefig_writer`，同一路径最后写入者胜）
_CAPTURE_WRITERS: dict = {}
#: 已被会话接走（屏障处同步过）的 stem：之后不再换图，规则同 `states` / `failures`
_CAPTURE_LOCKED: set = set()
_SAVEFIG_OBSERVATIONS = figcapture.SavefigObservations()
#: 「先写临时文件再改名」的 savefig（#1124）：认领它的 stem -> 待确认的提升
#: `{"tmp": 绝对路径, "final": 绝对路径, "stem": 最终 stem, "digest": 写完那一刻的内容摘要,
#: "tmp_id": 临时文件写完那一刻的 (st_dev, st_ino)}`——最终文件必须还是这同一个 inode 才算它成了产物
_TEMP_SAVES: dict = {}
#: 已确认提升的 stem：旧 stem（`final.png`）-> 新 stem（`final`）。同一张图之后再按临时文件 + 改名保存
#: 一次（多个 `show()` 之间反复原子保存），`savefig_stem` 又算出旧 stem，要并回已提升的捕获而不是新开一个
_PROMOTED: dict = {}
#: pyplot 兜底因上限丢掉的张数
_DROPPED = 0
#: 写进 `PdfPages` 的 Figure 账（`figcapture.PdfPagesLedger`，与 safe worker 同一个类）。一个 runner 进程只跑一个脚本
_PDF_PAGES = figcapture.PdfPagesLedger()
#: 引擎自己写盘（预览 / 导出）时暂停捕获——否则 export 到任意路径会被
#: 当成用户脚本的一次 savefig，凭空多出一个 stem。
_CAPTURING = True
_REAL_SAVEFIG = None
_REAL_SHOW = None
#: 桌面拥有的运行的输入观察（`figcapture.InputObserver`，`--observe-inputs`；#1047）：与 safe worker 同一个观察器、同一份
#: 报告形状，脚本结束那一刻定格（`BridgeRun.freeze_inputs`）。钩子要在引擎自己读文件时暂停它，所以放模块级
_INPUTS = None
#: `_digests_of` 里「这条 path 没了」的哨兵（与 sha256 = None 区分）
_GONE = object()


# ---------------------------------------------------------------------------
# 钩子
# ---------------------------------------------------------------------------
def _engine_reads():
    """引擎自己读文件的那一段（savefig 簿记算产物摘要、屏障里出预览 / 导出）：输入观察不记账——那不是脚本的输入，
    记进去的话脚本自己写出的产物会冒充「数据依据」。没装观察器时什么都不做。"""
    return _INPUTS.paused() if _INPUTS is not None else contextlib.nullcontext()


@contextlib.contextmanager
def _no_capture():
    """引擎自己出图的那一段：透传照旧，但不记进捕获表。"""
    global _CAPTURING
    prev = _CAPTURING
    _CAPTURING = False
    try:
        yield
    finally:
        _CAPTURING = prev


def _install_savefig_hook(mfigure) -> None:
    """记录 + **透传**（native 的 `passthrough_savefig=True`）。

    与 safe worker 相反：那边吞掉写盘（沙盒纪律），这边照常写。
    `tavotto run` 的承诺是「与你自己在终端里跑这条命令完全等同」，
    而用户的命令本来就会产出那些 PDF/PNG。
    """
    global _REAL_SAVEFIG
    if _REAL_SAVEFIG is not None:
        return
    _REAL_SAVEFIG = mfigure.Figure.savefig
    figcapture.install_colorbar_capture(mfigure)
    from matplotlib import axes as maxes

    figcapture.install_aspect_capture(maxes)
    from matplotlib import legend as mlegend

    figcapture.install_legend_capture(mlegend)
    # 与 safe worker 同一处兜底（#1872）：macOS 系统 Helvetica 小字号带 hinting 载字形失败时只对那一次按无 hinting
    # 重试。native 截图同样走 Agg（预览 / 活图），缺了它 safe→native 回退后照样起不来。
    from matplotlib.backends import backend_agg

    figcapture.install_agg_unhinted_glyph_fallback(backend_agg)
    _SAVEFIG_OBSERVATIONS.metadata = figcapture.savefig_metadata_reader(mfigure)

    def _patched_savefig(self, fname, *args, **kwargs):
        observation = None
        stem = None
        call = None
        if _CAPTURING:
            with _engine_reads():
                stem = figcapture.savefig_stem(fname)
                stem = _resolve_promoted(stem, self)
                call = figcapture.savefig_call(fname, kwargs)
                observation = _SAVEFIG_OBSERVATIONS.record(
                    self,
                    fname,
                    stem,
                    call,
                    explicit_format=kwargs.get("format") is not None,
                    backend=kwargs.get("backend"),
                )
            if stem and stem not in _CAPTURE:
                _CAPTURE[stem] = self
                _CAPTURE_SOURCE[stem] = figcapture.SOURCE_SAVEFIG
            elif stem and _CAPTURE.get(stem) is self:
                # 先在 `show()` 屏障处按 pyplot 兜底捕获、继续之后脚本又把**同一张图**按这个
                # stem 存了盘：它从此是显式存过盘的图（来源升级为 savefig，调用照记）。只在
                # native 发生——safe worker 与浏览器的 pyplot 兜底在脚本跑完之后才收
                _CAPTURE_SOURCE[stem] = figcapture.SOURCE_SAVEFIG
        try:
            result = _REAL_SAVEFIG(self, fname, *args, **kwargs)
        except BaseException:
            with _engine_reads():
                _SAVEFIG_OBSERVATIONS.complete(observation, "failed")
            raise
        with _engine_reads():
            _savefig_bookkeeping(self, fname, kwargs, stem, call, observation)
        return result

    def _savefig_bookkeeping(self, fname, kwargs, stem, call, observation) -> None:
        _SAVEFIG_OBSERVATIONS.complete(observation, "saved")
        if _CAPTURING:
            figcapture.snapshot_font_rc(
                self
            )  # 第一次成功存盘那一刻的 font.<通用族>（#2396，同图幅口径）
        # 写入者 / 调用记账只在这次真写盘成功之后：失败的保存磁盘上没动，不能让它顶掉别人
        if _CAPTURING and stem:
            # 簿记尽力而为：失败只是不记账，不改变用户 savefig 的结果（同 #1126 r4305538684）
            try:
                figcapture.note_savefig_writer(
                    _CAPTURE_WRITERS,
                    _CAPTURE,
                    _CAPTURE_SOURCE,
                    _CAPTURE_SAVEFIG,
                    _CAPTURE_EXTRAS,
                    stem,
                    self,
                    figcapture.savefig_target_key(fname, kwargs, getattr(self, "canvas", None)),
                    call,
                    kwargs.get("bbox_extra_artists"),
                    locked=stem in _CAPTURE_LOCKED,
                )
                figcapture.mark_saved(self)
            except Exception:  # noqa: BLE001
                pass
        if _CAPTURING and figcapture.is_pdf_pages(fname):
            # 写进 PdfPages 的一页（真写成功之后才记）；尽力而为，失败不改变用户 savefig 的结果
            try:
                _PDF_PAGES.note(fname, self)
            except Exception:  # noqa: BLE001
                pass
        if _CAPTURING:
            # 簿记尽力而为，失败只是不提升，不改变用户 savefig 的结果（Codex #1126 r4305538684）
            try:
                _note_temp_save(self, fname, stem)
            except Exception:
                pass

    mfigure.Figure.savefig = _patched_savefig


def _digest(path: str) -> str | None:
    # 分块读（`figcapture.hash_file`）：未压缩 TIFF 之类的大产物不整份进内存（Codex #1126 r4295028879）
    try:
        return figcapture.hash_file(path)[0]
    except OSError:
        return None


def _file_identity(path: str):
    """文件身份 `(st_dev, st_ino)`；读不到或文件系统给不出 inode（`st_ino == 0`）记 None。"""
    try:
        st = os.stat(path)
    except OSError:
        return None
    if not st.st_ino:
        return None
    return (st.st_dev, st.st_ino)


def _resolve_promoted(stem, fig):
    """旧 stem 已被提升、且提升后的捕获就是这张图：并回新 stem（别的图存同名临时文件不走别名）。"""
    new = _PROMOTED.get(stem) if stem else None
    if new is not None and _CAPTURE.get(new) is fig:
        return new
    return stem


def _note_temp_save(fig, fname, stem=None) -> None:
    """`savefig("final.png.tmp")` 真的写完了：记下它认领的 stem、写完那一刻的内容摘要与临时文件的 inode 身份，等脚本结束时
    确认它成了 `final.png` 才把 stem 改成 `final`（`_promote_temp_saves`）。

    `stem` 是调用方解析过别名的 stem；已经是提升后的 stem（`final`）就不再登记。"""
    target = figcapture.temp_save_target(fname)
    if target is None:
        return
    if stem is None:
        stem = _resolve_promoted(figcapture.savefig_stem(fname), fig)
    if not stem or stem in _PROMOTED.values():
        return
    if _CAPTURE.get(stem) is not fig:
        return
    tmp = os.path.abspath(os.fsdecode(fname))
    final = os.path.join(os.path.dirname(tmp), target[0])
    _TEMP_SAVES[stem] = {
        "tmp": tmp,
        "final": final,
        "stem": target[1],
        "digest": _digest(tmp),
        "tmp_id": _file_identity(tmp),
    }


def _promote_temp_saves(published=()) -> None:
    """脚本结束：确认过的「临时文件 → 产物」提升把 stem 从 `final.png` 改成 `final`（#1124）。

    确认的判据是「临时文件这个文件本身成了最终文件」：临时文件已不在、最终文件存在且与 savefig 时的临时文件
    是同一个 `(dev, ino)`（只有 rename / replace / 同盘 move / 硬链接做得到），并且内容仍是这次写的字节
    （改名后又被原地改写会改摘要）。`os.replace` / `os.rename` / `Path.replace` / 同盘 `shutil.move` /
    硬链接后删除都满足；跳过改名而磁盘上躺着旧 `final.png`（Codex #1126 P1）、改名后被别的内容覆盖、
    旧文件被 `os.utime` 改了时间再删临时文件（Codex #1126 r4305517904）、复制后删除（复制产生的是另一份
    文件）、跨盘 move 都不满足。确认不了因果就保守地保留临时 stem：原件按 `final.png` 找不到，只是不能
    写回，不会关联错文件。不在用户进程里替换 `os.replace` 之类去「观察改名」：那改的是用户代码的运行环境。

    另外两条：最终 stem 没被别的图占用；已经在屏障上交给界面的 stem（`published`）不改——界面与会话已按
    旧名索引了它。改名保持捕获顺序。"""
    for old, t in list(_TEMP_SAVES.items()):
        new = t["stem"]
        if os.path.exists(t["tmp"]) or not os.path.isfile(t["final"]):
            continue
        if t["digest"] is None or _digest(t["final"]) != t["digest"]:
            continue
        if t["tmp_id"] is None or _file_identity(t["final"]) != t["tmp_id"]:
            continue
        if old not in _CAPTURE or new in _CAPTURE or old in published:
            continue
        _PROMOTED[old] = new
        for table in (
            _CAPTURE,
            _CAPTURE_SOURCE,
            _CAPTURE_SAVEFIG,
            _CAPTURE_EXTRAS,
            _CAPTURE_WRITERS,
        ):
            if old in table:
                items = [(new if k == old else k, v) for k, v in table.items()]
                table.clear()
                table.update(items)


def _install_show_hook(plt, barrier) -> None:
    """`plt.show()` = 「我画完了，看看吧」——native bridge 的天然入口。

    语义（ADR 0020 §5，与 matplotlib 自己的约定对齐）：

    * `show()` / `show(block=True)` —— 收 Gcf，**进屏障**：用户在 Tavotto 里
      编辑，点「继续」之后 show() 返回、脚本接着往下跑。这与交互式后端的
      行为同构（窗口关掉之前 show() 不返回）。
    * `show(block=False)` —— 收 Gcf，**立刻返回**。脚本明确说了不要阻塞，
      我们就不阻塞；图仍然进捕获表，脚本结束时的屏障里还在。
    * 重复 `show()` —— 每次都收一遍 Gcf（新图进表），已捕获的按 Figure 身份
      去重（`collect_pyplot_figures`），不会同一张图两个 stem。

    **不把 show 永久换成 no-op**：那会让「先 show 再接着算」的脚本行为改变，
    也会让 `block=False` 与 `block=True` 变得不可区分。
    """
    global _REAL_SHOW
    if _REAL_SHOW is not None:
        return
    _REAL_SHOW = plt.show

    def _patched_show(*args, **kwargs):
        block = kwargs.get("block")
        if block is None and args:
            block = args[0]  # 老写法 plt.show(False)
        collect_pyplot(plt)
        if block is False:
            return None
        barrier("show")
        return None

    plt.show = _patched_show


def collect_pyplot(plt) -> None:
    """把还活在 Gcf 里、没被 savefig 认领的 Figure 补进捕获表。

    策略（stem 怎么编、怎么去重、上限多少）**是 figcapture 那一份**——
    safe worker 与浏览器 playground 用的是同一个函数。在这里另写一份的
    表现是：同一个脚本在 safe 与 native 两条入口里产出不同的 stem，而
    前端按 stem 索引一切。
    """
    global _DROPPED
    # show 屏障也是「交给用户看」的时刻：写了文件却没认领的图先补进来（与脚本结束处同一个函数，已认领的跳过）
    figcapture.adopt_displaced_writers(
        _CAPTURE_WRITERS, _CAPTURE, _CAPTURE_SOURCE, _CAPTURE_SAVEFIG, _CAPTURE_EXTRAS
    )
    figcapture.note_modified_after_save(_CAPTURE, _CAPTURE_SOURCE)
    adopt_pdf_pages()
    stems, dropped = figcapture.collect_pyplot_figures(_CAPTURE, _SCRIPT_STEM[0], plt)
    for stem in stems:
        _CAPTURE_SOURCE[stem] = figcapture.SOURCE_PYPLOT
    _apply_stem_aliases()
    if dropped:
        _DROPPED += dropped
        print(
            f"[tavotto] 脚本留下的 pyplot Figure 超过 "
            f"{figcapture.MAX_PYPLOT_FALLBACK} 张上限，未捕获 {dropped} 张"
            f"（显式 savefig 的不受此限）",
            file=sys.stderr,
        )


def adopt_pdf_pages() -> None:
    """写进 `PdfPages` 的图补进捕获表（与 safe worker 同一个函数、同一个位置：先于 pyplot 兜底）。
    不依赖脚本有没有 import pyplot（纯 OO 脚本也能用 PdfPages），所以脚本结束处在 pyplot 判断之外也调一次；重复调用无害。"""
    figcapture.adopt_pdf_pages(_CAPTURE, _CAPTURE_SOURCE, _PDF_PAGES, _SCRIPT_STEM[0])


#: 兜底 stem 的基名（`<脚本名>`、`<脚本名>-2`…）。列表包一层是因为钩子闭包
#: 在解析目标之前就装好了。
_SCRIPT_STEM = ["figure"]
#: 图名别名表（`--stem-aliases`，ADR 0162）：收图之后把原图名换成登记图名；空 = 没有
_STEM_ALIASES: dict = {}


def _apply_stem_aliases() -> None:
    """每个收图时刻（show 屏障、脚本结束）之后、图进编辑会话之前：与 safe worker 同一个函数。"""
    figcapture.apply_stem_aliases(
        _STEM_ALIASES, _CAPTURE, _CAPTURE_SOURCE, _CAPTURE_SAVEFIG, _CAPTURE_EXTRAS
    )


# ---------------------------------------------------------------------------
# 用户上下文（与真实 python 对拍，见 tests/bridge/test_bridge_invocation.py）
# ---------------------------------------------------------------------------
def run_script(
    target: str, argv: list, on_start=None, source: str | None = None, *, on_source=None
) -> None:
    """等价于 `python <target> <argv…>`。

    **不用 `runpy.run_path`**：它把 `__file__` 设成传进去的原串、把
    `__package__` 设成 `""`，而真实 `python file.py` 给的是**绝对**
    `__file__` 与 `__package__ is None`。这两个差异不是学术问题——
    `if __package__ is None:` 是相对 import 兜底的常见写法，
    `os.path.dirname(__file__)` 更是到处都是。所以这里按 CPython 自己的
    做法组装 `__main__`：绝对 `__file__`、`__package__=None`、`__spec__=None`、
    `sys.path[0]` = 脚本所在目录（绝对）。

    对拍口径：`tests/bridge/test_bridge_invocation.py` 拿同一个解释器、
    同一份 fixture 跑 `python probe.py` 与 bridge 两次，逐字段比。
    """
    abspath = os.path.abspath(target)
    sys.argv = [target, *argv]
    sys.path.insert(0, os.path.dirname(abspath))
    # `source`（ADR 0194 启动脚本）：字节来自它，身份（`__file__` / 编译文件名 / argv[0]）仍是 target
    with io.open_code(os.path.abspath(source) if source else abspath) as f:
        code_bytes = f.read()
    if on_source is not None:
        on_source(abspath, code_bytes)
    # `dont_inherit=True` **是必须的**：本文件自己有 `from __future__ import
    # annotations`，而 `compile()` 默认会把**调用处生效的** future 语句一并
    # 传给被编译的代码。于是用户脚本会在不知情的情况下拿到 PEP 563 语义——
    #
    #     x: NoSuchType = 5       # 直跑 python：NameError
    #                             # bridge（dont_inherit=False）：静默通过
    #
    # 这正是 native 最不能出的那类错：脚本在 Tavotto 里的行为与他自己敲
    # `python fig.py` 不一样，而且是**朝着"更宽松"的方向**静默不一样。
    # 脚本自己写的 `from __future__ import ...` 不受影响（它在源码里）。
    code = compile(code_bytes, abspath, "exec", dont_inherit=True)
    main_mod = types.ModuleType("__main__")
    main_mod.__file__ = abspath
    main_mod.__builtins__ = builtins
    main_mod.__package__ = None
    main_mod.__spec__ = None
    main_mod.__loader__ = None
    main_mod.__cached__ = None
    main_mod.__doc__ = None
    if source:
        # 启动脚本（ADR 0194）：与 safe worker 同一个 `run_original()`，跑用户原件
        main_mod.run_original = bridgeboot.make_run_original(abspath)
    sys.modules["__main__"] = main_mod
    if on_start is not None:
        on_start(abspath)
    exec(code, main_mod.__dict__)


def run_script_entry(target: str, argv: list, entry: str, on_start=None, *, on_source=None) -> None:
    """库式模块的函数入口（ADR 0127 修订 2026-11-18，TVD-YB4Q）：整份模块执行完再调零参函数 `entry`。

    只在 `discover.native_entry_of` 判 `call` 时由父进程经 `--entry` 要：脚本没有 `if __name__` 守卫、顶层代码也不画图，
    `python fig.py` 跑完什么都不会发生，而 safe worker 调的正是 `getattr(module, entry)()`。装载口径与 safe worker 的
    函数入口一致：模块名是文件名主干（`__name__ != "__main__"`）、登记进 `sys.modules`、绝对 `__file__`、
    `sys.path[0]` = 脚本目录；argv 与 `run_script` 相同。编译同样 `dont_inherit=True`（理由见 `run_script`）。
    """
    abspath = os.path.abspath(target)
    sys.argv = [target, *argv]
    sys.path.insert(0, os.path.dirname(abspath))
    with io.open_code(abspath) as f:
        source = f.read()
    if on_source is not None:
        # Declared-input capture binds the bytes this entry actually compiles.
        on_source(abspath, source)
    code = compile(source, abspath, "exec", dont_inherit=True)
    name = os.path.splitext(os.path.basename(abspath))[0]
    mod = types.ModuleType(name)
    mod.__file__ = abspath
    mod.__builtins__ = builtins
    mod.__package__ = ""
    mod.__spec__ = None
    mod.__loader__ = None
    mod.__cached__ = None
    mod.__doc__ = None
    sys.modules[name] = mod
    if on_start is not None:
        on_start(abspath)
    exec(code, mod.__dict__)
    fn = mod.__dict__.get(entry)
    if not callable(fn):
        # 父进程按静态判据才会要这个入口；运行期又没有了（脚本在判定之后被改写）：如实失败，不静默「没有图」
        raise RuntimeError(f"脚本里没有入口函数 {entry}（脚本可能被改写过）")
    fn()


def resolve_module_origin(target: str) -> str:
    """`python -m <target>` 真正会执行的那个文件（runpy 的解析口径）。

    **必须在 `run_module` 之前算好。** `runpy.run_module(alter_sys=True)` 用
    `_TempModule` 把用户的模块**临时**装成 `sys.modules["__main__"]`，返回时
    恢复原样——也就是把 runner 自己装回去。跑完再去读
    `sys.modules["__main__"].__file__`，拿到的是 `bridge_runner.py`。

    后果不是"日志里名字难看"：描述符的 `script` 与 asset id 都由它派生，
    于是用户的图会被挂到 `runtime:bridge_runner.py#Fig1` 这个不存在的脚本上，
    保存重开之后 override 全成孤儿。只 `savefig` 不 `show` 的 module 目标
    （很常见）走的正是这条——它只有脚本结束那一次屏障，那时早已恢复过了。

    `pkg` → `pkg.__main__` 的处理与 runpy 同款。解析失败一律回空串，让
    `run_module` 去报它本来该报的错，不在这里抢着报一个我们编的。
    """
    import importlib.util  # noqa: PLC0415 — 与 runpy 同属 module 目标才付的成本

    try:
        spec = importlib.util.find_spec(target)
        if spec is not None and spec.submodule_search_locations is not None:
            spec = importlib.util.find_spec(f"{target}.__main__")
    except (ImportError, AttributeError, TypeError, ValueError):
        return ""
    return getattr(spec, "origin", "") or ""


def run_module(
    target: str,
    argv: list,
    on_origin=None,
    on_start=None,
    path_root: str | None = None,
    *,
    on_source=None,
) -> None:
    """等价于 `python -m <target> <argv…>`。

    `runpy.run_module(..., run_name="__main__", alter_sys=True)` 在
    `__name__` / `__package__` / `__spec__` / `__file__` / `sys.argv[0]`
    五项上与真实 `python -m` 开箱一致（对拍用例是版本无关的：同一个解释器
    跑两遍再比）。唯一要自己补的是 `sys.path[0]`：真实 `-m` 把**当前工作
    目录**（绝对）放在最前，而 runpy 不动 sys.path——不补的话
    `python -m paper.figure` 在 bridge 里连 `paper` 都 import 不到。

    `on_origin` 在**开跑之前**收到目标模块的源文件路径（见
    `resolve_module_origin`）。

    `path_root`（ADR 0196，桌面拥有的 native 把包里的脚本按模块运行）：`sys.path[0]` 用它——包根的上一级，
    而不是 cwd（桌面的 cwd 是脚本目录或项目根，那里 import 不到 `plots`）；没给 = 与真实 `-m` 一样放 cwd。
    """
    import runpy  # noqa: PLC0415 — 只有 module 目标才需要付这份 import

    sys.argv = [target, *argv]  # run_module(alter_sys=True) 会把 argv[0] 换成模块文件
    sys.path.insert(0, path_root or os.getcwd())
    if path_root is not None:
        # 包里的脚本按模块运行（ADR 0196）：入口的代码一律**从当前源码编译**，不用 `.pyc`（Codex #2055 P1）——
        # 同一秒内等长改写会让旧 `.pyc` 时间戳仍然有效，`run_module` 照用它就静默跑出改写前的图。safe 侧同样从源码编译
        _, spec, _cached = runpy._get_module_details(target)  # noqa: SLF001
        origin = spec.origin or ""
        with io.open_code(origin) as fh:
            code_bytes = fh.read()
        if on_source is not None:
            # Only the target module's own source read binds the capture; the
            # parent-package imports _get_module_details may have triggered are
            # not target execution.
            on_source(origin, code_bytes)
        code = compile(code_bytes, origin, "exec", dont_inherit=True)
        if on_origin is not None:
            on_origin(origin)
        if on_start is not None:
            on_start(origin)
        runpy._run_module_code(code, None, "__main__", spec)  # noqa: SLF001
        return
    if on_start is not None:
        # These are run_module(alter_sys=True)'s own two operations, split at
        # the compiled-code boundary. A missing/invalid target must not report
        # target execution. Resolving it may already import parent packages:
        # those side effects are NOT evidence that this target's code ran.
        _, spec, code = runpy._get_module_details(target)  # noqa: SLF001
        if on_origin is not None:
            on_origin(spec.origin or "")
        on_start(spec.origin or "")
        runpy._run_module_code(code, None, "__main__", spec)  # noqa: SLF001
        return
    if on_origin is not None:
        on_origin(resolve_module_origin(target))
    runpy.run_module(target, run_name="__main__", alter_sys=True)


# ---------------------------------------------------------------------------
# 控制通道（loopback + token）
# ---------------------------------------------------------------------------
#: 父进程用这个环境变量把一次性 token 交给子进程。
#: **不走命令行**：argv 在同机上对别的用户可见（`ps`），环境在 macOS/Linux
#: 上默认只有属主读得到。这是 bridge 唯一注入的变量，进程一起来就摘掉，
#: 用户脚本看不到它（见 `_take_token`）。
TOKEN_ENV = "TAVOTTO_BRIDGE_TOKEN"

#: 握手帧与带外事件的键。v1 的**请求/响应信封零改动**——这两个键只出现在
#: 会话级的帧上，调用方按键名区分（`wireproto` 的响应永远带 `protocol_version`）。
HELLO_KEY = "bridge_hello"
EVENT_KEY = "bridge_event"

#: 用户在 UI 里点"终止脚本"时本进程的退出码（ADR 0021 §10.2）。
#: **与 `runcodes.EXIT_TERMINATED` 严格同源**——这份文件被用户的解释器按路径
#: 执行，import 不到 `tavotto.*`，所以只能各写一份、由用例逐字节对拍
#: （`tests/native/test_run_codes.py::test_the_runner_and_the_cli_agree_on_the_terminate_code`）。
TERMINATE_EXIT = 5
#: 图与文档不一致、不许放行（与 `runcodes.NATIVE_FIGURE_INCONSISTENT` 同一个串；runner 在用户
#: 的解释器里跑、import 不到 `tavotto.engine`，由 `test_native_inconsistent.py` 钉两侧相等）
INCONSISTENT_CODE = "native_figure_inconsistent"


def _take_token() -> str:
    """取走 token 并**从 os.environ 里摘掉**。

    用户脚本不该看见它：它是 Tavotto 与自己子进程之间的凭据，留在环境里
    等于交给脚本以及脚本起的每一个子进程。
    """
    return os.environ.pop(TOKEN_ENV, "")


class Control:
    """与父进程的一条控制连接。**只在主线程上使用。**

    **握手之后，对端 reset 与对端 EOF 是同一件事：父进程走了**（#240）。
    父进程关掉连接之后我们只要再写一个字节，对端内核就回 RST；紧接着的
    `recv` 看到的是 EOF 还是 `ECONNRESET`，只取决于 RST 与这次 `recv`
    谁先到——纯时序，不是两种情形。典型的一次：用户按 Ctrl+C，CLI 撤掉
    relay（`runcli._wait_for_child_process`），脚本收尾后进"脚本结束"屏障，
    先发 `barrier` 事件再读——读到 EOF 就放开屏障、透传脚本的退出码；
    读到 reset 就是一串 Tavotto 的 traceback 和退出码 1，还替用户改了 Ctrl+C
    的含义。所以两者**在这一个类里归成同一个结论**：`readline()` 返回 `""`，
    之后的发送一律不做。
    """

    #: 握手之后在这条连接上出现就意味着"父进程走了"的错误。`ConnectionError`
    #: 恰好是 reset / 对端已关（`EPIPE`）/ abort / refused 四个——**不放宽到
    #: `OSError`**：别的 OSError（坏 fd、编码层之外的故障）不是"对端走了"，
    #: 吞掉它等于把我们自己的缺陷也归成断线。
    PARENT_GONE = (ConnectionError,)

    def __init__(self, host: str, port: int, token: str):
        self.sock = socket.create_connection((host, port), timeout=30.0)
        self.sock.settimeout(None)  # 屏障里要一直等（用户在编辑，没有超时可言）
        # 通道**两侧都钉 UTF-8**（父进程那侧同样 `makefile(encoding="utf-8")`）：
        # Windows 的默认 stdio 编码跟系统区域走（常是 cp936/cp1252），而响应里
        # ensure_ascii=False——中文标签、µ、⁻¹ 一出现就 UnicodeEncodeError。
        #
        # **刻意不 reconfigure 用户的 sys.stdout/stderr**（safe worker 那边会，
        # 因为协议就跑在它的 stdout 上）。这里协议在独立 socket 上，而用户的
        # stdio 是他程序的一部分——替他改编码就不是"与你自己敲那条命令等同"了。
        self.rfile = self.sock.makefile("r", encoding="utf-8", newline="\n")
        #: 父进程已经走了（EOF 或 reset）。握手期间不设它：那时一行用户代码
        #: 还没跑，连不上就该大声失败（CLI 那边报 `bridge_child_exited`）。
        self.gone = False
        hello = {HELLO_KEY: 1, "token": token, "pid": os.getpid(), "protocol_version": 1}
        self.sock.sendall((json.dumps(hello, ensure_ascii=False) + "\n").encode("utf-8"))
        line = self.rfile.readline()
        if not line:
            raise ConnectionError("父进程在握手时就关掉了连接")
        resp = json.loads(line)
        if not resp.get("ok"):
            raise ConnectionError(f"握手被拒绝: {resp.get('code') or resp}")
        self.input_declaration = None
        if "input_declaration" in resp:
            try:
                self.input_declaration = _PKG.inputdeclaration.validate_candidate(
                    resp["input_declaration"]
                )
            except (ValueError, TypeError):
                pass  # Optional evidence never changes ordinary native execution.

    def _send(self, obj: dict) -> None:
        self._sendline(json.dumps(obj, ensure_ascii=False))

    def _sendline(self, line: str) -> None:
        if self.gone:
            return
        try:
            self.sock.sendall((line + "\n").encode("utf-8"))
        except self.PARENT_GONE:
            self.gone = True

    def event(self, name: str, **fields) -> None:
        self._send({EVENT_KEY: name, **fields})

    def respond(self, obj: dict) -> None:
        # `allow_nan=False`：NaN / Infinity 不是 JSON（RFC 8259）。Python 的
        # json 两头都照收，而 Rust 侧（serde_json）会拒收整帧并重启会话——
        # 同一份响应两条控制面两个结果，症状还指向「协议错乱」。与 worker.py
        # 的底线同一条。
        try:
            line = json.dumps(obj, ensure_ascii=False, default=_json_default, allow_nan=False)
        except ValueError as exc:
            line = json.dumps(
                {
                    "ok": False,
                    "code": "non_finite_response",
                    "error": f"响应里有非有限数值，无法编成合法 JSON: {exc}",
                    "request_id": obj.get("request_id"),
                },
                ensure_ascii=False,
            )
        self._sendline(line)

    def readline(self) -> str:
        """下一行；父进程走了（EOF **或** reset）一律是 `""`。"""
        if self.gone:
            return ""
        try:
            line = self.rfile.readline()
        except self.PARENT_GONE:
            line = ""
        if not line:
            self.gone = True
        return line

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self.rfile.close()
        with contextlib.suppress(OSError):
            self.sock.close()


def _json_default(o):
    try:
        return float(o)
    except (TypeError, ValueError):
        return str(o)


# ---------------------------------------------------------------------------
# 桌面拥有的进程里的输入桥（P07，ADR 0126）
# ---------------------------------------------------------------------------
#: 与 `nativesession.INPUT_REQUEST_EVENT` / `INPUT_REPLY_KEY` 严格同源（改一处必须改两处）。
INPUT_REQUEST_EVENT = "input_request"
INPUT_REPLY_KEY = "input_reply"
#: 提示词随提问交给桌面的上限（字符）；更长的截断，不影响脚本自己拿到的任何东西
_PROMPT_LIMIT = 1000


class InputBridge:
    """脚本的 `input / sys.stdin.readline|read / getpass` → 控制通道上的一问一答。

    只在桌面拥有的进程里装（`--input-bridge`）：终端拥有的 native 继续用真 stdin。**阻塞读就在
    提问的这个（主）线程上**，不起后台线程；答复回来这一行 `input()` 就返回，**同一个进程、同一批
    对象、同一个调用栈**往下走。口令（`getpass`）的答复只经这条通道、只存在于本函数的局部变量里，
    不写盘、不打日志。
    """

    def __init__(self, run: "BridgeRun"):
        self.run = run
        self.count = 0
        #: `sys.stdin.read*` / `readline` 的未消费缓冲（一次回答可能含多行）
        self.buffer = ""
        self.eof = False

    def take_buffered_line(self) -> str | None:
        """`input()` 先吃缓冲：缓冲里有完整一行就取走；流已到尽头而缓冲里还有没换行的尾巴，也当一行取走。
        什么都没有（或还差半行、流没到尽头）返回 None，由调用方发起提问。"""
        if "\n" in self.buffer:
            head, _nl, rest = self.buffer.partition("\n")
            self.buffer = rest
            return head.rstrip("\r")
        if self.buffer and self.eof:
            tail, self.buffer = self.buffer, ""
            return tail.rstrip("\r")
        return None

    def ask(self, kind: str, prompt: str = "") -> str | None:
        """发一次提问并等答复。返回答复文本；`None` = EOF（用户选了「没有输入」/ 通道已断）。"""
        # stdin 家族（input / readline / read）共用一个「流已到尽头」：EOF 之后与关闭的 stdin 一样不再提问。
        # getpass 在真终端上读的是 /dev/tty 而不是 stdin，所以不受它影响，也不让它变成「到尽头」
        sticky = kind != "getpass"
        if sticky and self.eof:
            return None
        control = self.run.control
        if control is None or control.gone:
            if sticky:
                self.eof = True
            return None
        self.count += 1
        request_id = f"in-{os.getpid()}-{self.count}"
        control.event(
            INPUT_REQUEST_EVENT,
            request_id=request_id,
            kind=kind,
            prompt=str(prompt)[:_PROMPT_LIMIT],
            ordinal=self.count,
        )
        while True:
            line = control.readline()
            if not line:  # 父进程走了：与关闭的 stdin 同一个结论
                self.run.control = None
                if sticky:
                    self.eof = True
                return None
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            reply = msg.get(INPUT_REPLY_KEY) if isinstance(msg, dict) else None
            if not isinstance(reply, dict) or reply.get("request_id") != request_id:
                continue  # 不是给这次提问的（桌面不会这样发；忽略，不猜）
            text = reply.get("text")
            if reply.get("eof") or not isinstance(text, str):
                if sticky:
                    self.eof = True
                return None
            return text


class _BridgeStdin(io.TextIOBase):
    """替掉 `sys.stdin`：读操作变成提问。语义对齐真文件：`readline` 含换行、EOF 回空串。"""

    def __init__(self, bridge: InputBridge):
        super().__init__()
        self._bridge = bridge

    @property
    def encoding(self):  # noqa: D102
        return "utf-8"

    def readable(self):  # noqa: D102
        return True

    def isatty(self):  # noqa: D102
        return False

    def fileno(self):  # noqa: D102
        raise io.UnsupportedOperation("fileno")

    def _fill(self, kind: str) -> bool:
        """问一次，把答复放进缓冲。返回 False = EOF。"""
        b = self._bridge
        text = b.ask(kind)
        if text is None:
            return False
        if kind == "readline" and not text.endswith("\n"):
            text += "\n"
        b.buffer += text
        if kind == "read":
            b.eof = True  # 「读到 EOF」的一次回答就是全部内容
        return True

    def readline(self, size=-1):  # noqa: D102
        b = self._bridge
        if size is not None and size == 0:
            return ""  # 与真文件一致：0 长度读不消费、不阻塞——也就不是一次提问
        while "\n" not in b.buffer and (size is None or size < 0 or len(b.buffer) < size):
            if not self._fill("readline"):
                break
        head, nl, rest = b.buffer.partition("\n")
        line = head + nl
        if size is not None and 0 <= size < len(line):
            line, rest = line[:size], line[size:] + rest
        b.buffer = rest
        return line

    def read(self, size=-1):  # noqa: D102
        b = self._bridge
        if size is None or size < 0:
            while self._fill("read"):
                pass
            out, b.buffer = b.buffer, ""
            return out
        while len(b.buffer) < size:
            if not self._fill("read"):
                break
        out, b.buffer = b.buffer[:size], b.buffer[size:]
        return out

    def readlines(self, hint=-1):  # noqa: D102
        # 与 IOBase.readlines 一致：hint <= 0 / None 读到 EOF；否则累计长度「超过」hint 才停（CPython iobase.c：length > hint）
        out = []
        total = 0
        while True:
            line = self.readline()
            if not line:
                return out
            out.append(line)
            total += len(line)
            if hint is not None and hint > 0 and total > hint:
                return out


def _install_input_bridge(run: "BridgeRun") -> None:
    """装 `input` / `sys.stdin` / `getpass`。在用户脚本之前、控制通道握手之后。"""
    import getpass  # noqa: PLC0415 — 纯标准库；只有开了输入桥才要

    bridge = InputBridge(run)

    def _input(prompt=""):
        text = "" if prompt is None else str(prompt)
        if text:
            # 与 CPython 的 `input` 一致：非终端 stdin 时提示写到 stdout 并 flush
            with contextlib.suppress(Exception):
                sys.stdout.write(text)
                sys.stdout.flush()
        # 先消费有界读剩在缓冲里的数据（与真 stdin 一致：缓冲里已有的行不再问）
        buffered = bridge.take_buffered_line()
        if buffered is not None:
            return buffered
        answer = bridge.ask("input", text)
        if answer is None:
            raise EOFError("EOF when reading a line")
        return answer.split("\n", 1)[0].rstrip("\r")

    def _getpass(prompt="Password: ", stream=None):
        answer = bridge.ask("getpass", "" if prompt is None else str(prompt))
        if answer is None:
            raise EOFError("EOF when reading a line")
        return answer.split("\n", 1)[0].rstrip("\r")

    _input.__name__ = "input"
    _getpass.__name__ = "getpass"
    builtins.input = _input
    getpass.getpass = _getpass
    sys.stdin = _BridgeStdin(bridge)


# ---------------------------------------------------------------------------
# 会话
# ---------------------------------------------------------------------------
class BridgeRun:
    """一次 native bridge 运行的全部可变状态。"""

    def __init__(self, args):
        global _SAVEFIG_OBSERVATIONS
        _SAVEFIG_OBSERVATIONS = figcapture.SavefigObservations(
            project_root=args.project_root or None, execution_root=os.getcwd()
        )
        self.args = args
        self.control: Control | None = None
        self.session = None  # figsession.LiveFigureSession（第二阶段才有）
        self.handler = None  # wireproto.V1Handler
        self.script_error: dict | None = None
        self.missing_read: dict | None = None
        self.released = False
        #: 这一次屏障的 `release_barrier()` 已经在 continue 里干净地做完了（`barrier()` 的
        #: `finally` 不再做第二遍：第二遍会把已经恢复成原样的 Figure 快照成空列表存下来）。
        self._barrier_released = False
        self._pkg2_loaded = False
        #: 上一次屏障离开时保存下来的 Tavotto override（stem → 全量 patch 列表）。
        #: **它不在 Figure 上**——离开屏障之前 Figure 已经被恢复成脚本原样了
        #: （ADR 0021 §8）。下一个屏障按稳定 gid 重放。
        self.saved_patches: dict = {}
        #: 上一次重放里没找到落点的那些（孤儿）。如实报给上层，**绝不落到
        #: "最像的对象"上**。
        self.rebase_warnings: dict = {}
        #: 已经进过至少一个屏障。第一个屏障没有可 rebase 的东西——states 就是
        #: 那一刻建的。
        self._had_barrier = False
        #: 上一个屏障离开时**已经存在**的 stem。这一轮新出现的图不需要 rebase
        #: （`instrument_all()` 刚给它们采过 baseline），重复一遍只是多一次
        #: savefig。
        self._known_stems: set = set()
        #: 用户在 UI 里明确点了"终止脚本"。**退出码要确定**（ADR 0021 §10.2），
        #: 所以除了抛 SystemExit 还要记一笔：用户脚本完全可能把它吞掉
        #: （`except BaseException:` / `except SystemExit:` / 一个 `finally`
        #: 里再 return），那时"终止"就变成了一次静默的普通退出。
        self.terminated = False
        self.execution_id: str | None = None
        self.execution_script: str | None = None
        #: 脚本结束那一刻定格的输入观察（`figcapture.InputObserver.report()`，#1047）；没观察 / 脚本还没跑完 = None。
        #: `show()` 屏障上脚本还没跑完，之后还可能再读——那时的观察不是这次运行的全部输入，不报
        self.inputs_report: dict | None = None
        #: 项目相对路径 → 进 `show()` 屏障那一刻的 sha256（先见者赢）。脚本停在屏障上时用户可能改了 helper / 数据，
        #: 进程执行的是旧内容；`freeze_inputs` 拿它跟最终定格的摘要比对，不一致就不报观察（Codex #1180 P2）
        self._input_digests: dict[str, str | None] = {}
        self._input_capture = None
        self._capture_source_sha256: str | None = None
        self._captured_inputs: dict | None = None
        self._captured_input_archive: dict | None = None
        #: 观察器卸掉时留下的：脚本读了原文件、没读副本的那些（ADR 0255）
        self._bypassed_copies: frozenset[str] = frozenset()

    def begin_input_capture(self) -> None:
        """Freeze the one approved lineage before the script's actual source read."""
        if self.control is None or self.args.target_kind != "script":
            return
        if self.args.user_argv and not self.args.run_config:
            return  # Terminal argument values have no verified portable configuration owner.
        candidate = self.control.input_declaration
        if candidate is None or candidate["scope"]["cwd_mode"] not in (
            "project",
            "project_root",
        ):
            return
        with _engine_reads():
            self._input_capture = _PKG.inputdeclaration.begin(
                candidate,
                # scope identity stays the original script; the byte identity is
                # what this process actually reads and compiles (ADR 0194: the
                # AI-repair launcher's bytes, original script's identity).
                script=self.args.rel_target,
                script_path=(
                    os.path.abspath(self.args.script_source)
                    if self.args.script_source
                    else self.args.source_path
                ),
                cwd_mode=candidate["scope"]["cwd_mode"],
                run_config=self.args.run_config or None,
                remap_rules=(),
                actual_cwd=os.getcwd(),
                project_root=self.args.project_root or os.getcwd(),
            )

    def capture_source(self, origin: str, source: bytes) -> None:
        """Remember the bytes passed to compile, without rereading the script path."""
        if self._input_capture is not None:
            self._capture_source_sha256 = hashlib.sha256(source).hexdigest()

    def _freeze_input_capture(self) -> None:
        self._captured_inputs = None
        self._captured_input_archive = None
        if self._input_capture is None:
            return
        if self._capture_source_sha256 is None:
            # Pre-target barrier (Codex #1925 P2): a parent package imported by
            # runpy._get_module_details may show a Figure before the target
            # module's source is ever read. finish() would fail without
            # sticking — no bound bytes yet — and discarding the still-healthy
            # pending capture here would leave the real target boundary without
            # evidence. Keep it armed: this barrier stays a plain control-plane
            # release, and the target's own read boundary captures as designed.
            return
        try:
            # Raw runner callers historically let the first preview create this
            # owned output directory. Capture now precedes that preview.
            os.makedirs(self.args.out_dir, exist_ok=True)
        except OSError:
            self._input_capture = None
            return  # Optional evidence cannot prevent ordinary Figure editing.
        fact = self._input_capture.finish(
            self._capture_source_sha256,
            archive_root=os.path.join(self.args.out_dir, _PKG.inputdeclaration.ARCHIVE_DIRNAME),
            not_read=self._bypassed_copies if _INPUTS is None else _INPUTS.bypassed_copies,
        )
        fact = _PKG.inputdeclaration.validate_fact(fact, execution_id=self.execution_id)
        if fact is None or fact["declaration"]["scope"]["script"] != self.execution_script:
            self._input_capture = None
            return
        self._captured_inputs = fact
        self._captured_input_archive = _PKG.inputdeclaration.validate_archive_descriptor(
            self._input_capture.archive_descriptor(), fact=fact
        )

    def _resume_input_capture(self) -> None:
        self._captured_inputs = None
        self._captured_input_archive = None
        if self._input_capture is not None and not self._input_capture.resume(
            self.execution_id, self._capture_source_sha256
        ):
            self._input_capture = None

    def execution_started(self, origin: str) -> None:
        """Report the compiled target's actual exec boundary once, without argv.

        External/loader-only module origins have no canonical project owner;
        retain the execution fact but do not invent a basename-based identity.
        """
        if self.execution_id is not None:
            return
        self.execution_id = _PKG.executionfact.new_id()
        script = None
        if origin and os.path.isabs(origin):
            root = os.path.abspath(self.args.project_root or os.getcwd())
            source = os.path.abspath(origin)
            try:
                if (
                    os.path.commonpath((root, source)) == root
                    and os.path.commonpath((os.path.realpath(root), os.path.realpath(source)))
                    == os.path.realpath(root)
                    and source != root
                ):
                    # Keep the same project-relative alias as descriptors and
                    # ExecutionSpec; realpath is a containment check, not a new
                    # script identity which would differ across safe/native.
                    script = os.path.relpath(source, root).replace("\\", "/")
            except ValueError:  # Different Windows volumes have no project-relative identity.
                pass
        self.execution_script = script
        if self._input_capture is not None:
            self._input_capture.entered(self.execution_id)
        if self.control is not None:
            self.control.event("execution_started", execution_id=self.execution_id, script=script)

    # ---- 第二阶段装载 ----
    def _ensure_engine(self):
        """屏障那一刻才装 matplotlib 相关的引擎模块。

        到这里 matplotlib 必然已经被用户代码 import 过（否则不会有 Figure），
        所以这次 import 不会改变任何 backend 决策。
        """
        if self._pkg2_loaded:
            return
        bridgeboot.load_engine_modules(_HERE, _PHASE2)
        self._pkg2_loaded = True

    def _sync_captures(self) -> None:
        """把模块级捕获表里**还没进会话**的图补进去。

        钩子（savefig / show 兜底）写的是模块级的 `_CAPTURE`——它们是类属性
        级的 monkeypatch，拿不到 BridgeRun 实例。会话是在**第一个屏障**那一刻
        才建的，此后脚本继续跑、继续产图，那些图只会落进 `_CAPTURE`。

        不同步的后果：脚本 `show()` → 编辑 → 继续 → 再画一张 → 再 `show()`，
        第二个屏障里**看不到第二张图**（stems / build 响应 / 可编辑会话里都
        没有它），而脚本明明画出来了。用户会数图。

        `add_figure` 对已有 stem 返回 False 不覆盖，所以这里是幂等的；
        `instrument_all()` 也只给还没有 FigState 的图建状态——已经在编辑的
        那些带着用户的 override，重建等于把编辑丢掉。
        """
        for stem, fig in _CAPTURE.items():
            if not self.session.add_figure(stem, fig, _CAPTURE_SOURCE[stem]):
                # 已在会话里的图：来源只会从 pyplot 升级到 savefig（见钩子），同步过去
                self.session.capture_source[stem] = _CAPTURE_SOURCE[stem]
        # 调用记录整份覆盖：屏障之后脚本还可能再存同一个 stem，模块级表是全貌
        for stem, calls in _CAPTURE_SAVEFIG.items():
            self.session.savefig_calls[stem] = None if calls is None else list(calls)
            self.session.savefig_extras[stem] = list(_CAPTURE_EXTRAS.get(stem, []))
        _CAPTURE_LOCKED.update(_CAPTURE)

    def _ensure_session(self):
        self._ensure_engine()
        # 进屏障、把 stem 交给界面之前先提升一遍：改名之后紧接着 `plt.show()` 的脚本，界面拿到的就是 `final`
        # 而不是之后再也改不动的 `final.png`（#1124，Codex #1126 r4295028867）
        _promote_temp_saves(self.session.capture if self.session is not None else ())
        if self.session is not None:
            self._sync_captures()
            self.session.instrument_all()
            return self.session
        figsession = _PKG.figsession
        wireproto = _PKG.wireproto

        run = self

        class _NativeSession(figsession.LiveFigureSession):
            def real_output(self):
                return _no_capture()

        class _NativeHandler(wireproto.V1Handler):
            """native 的信封处理：**只多两个命令**，其余逐字复用 v1。

            `continue` —— 放开屏障（ADR 0020）。
            `terminate` —— 用户在 UI 里明确点了"终止脚本"（ADR 0021 §10.2）。
            它**不伪装成 continue**：退出码是确定的 `TERMINATE_EXIT`，
            桌面据此把会话记成"被终止"而不是"正常结束"。
            """

            _EXTRA = frozenset({"continue", "terminate"})

            def commands(self):
                return wireproto.V1_COMMANDS | self._EXTRA

            def build_result(self, timings: dict) -> dict:
                return run.build_result()

            def require_existing_execution(self, expected) -> None:
                if not _PKG.executionfact.valid_id(expected):
                    raise wireproto.ProtocolError(
                        "bad_request", "expected_execution_id must be an execution fact."
                    )
                if (
                    run.execution_id != expected
                    or run.control is None
                    or run.released
                    or run._barrier_released
                    or run.terminated
                    or run.session is not self.session
                ):
                    raise wireproto.ProtocolError(
                        "svg_source_unavailable", "The native Figure barrier no longer matches."
                    )

            def require_existing_figure(self, stem) -> None:
                # Native captures are established before entering this main-thread
                # control loop. They do not have a safe-worker build flag.
                if stem not in self.session.states:
                    raise wireproto.ProtocolError(
                        "svg_source_unavailable", "The captured native Figure is unavailable."
                    )

            def handle_v1(self, req: dict) -> dict:
                result = super().handle_v1(req)
                if req.get("cmd") in {"render_existing", "export_existing", "preview_png_existing"}:
                    # Read the actual run fact, never echo the requested identity.
                    return {**result, "execution_id": run.execution_id}
                if (
                    isinstance(req.get("payload"), dict)
                    and req["payload"].get("include_figure_execution") is True
                    and _PKG.executionfact.valid_id(run.execution_id)
                ):
                    # Opt-in positive proof for the normal render this child actually
                    # performed. No run fact (e.g. before target compilation) omits the
                    # field; the normal result is unchanged either way.
                    return {**result, "execution_id": run.execution_id}
                return result

            def handle_extra(self, cmd, req, payload):
                if cmd == "continue":
                    # **先恢复、恢复干净了才放行**（ADR 0021 §8.1，Codex #549 第九轮）：
                    # 还原不回去的图会让脚本看到 Tavotto 半改的 Figure。那就不放，
                    # 把编辑态重放回去、停在屏障上，让界面说清楚（只剩 terminate / 重跑）
                    owed = run.release_barrier("continue")
                    if owed:
                        run.resume_editing()
                        raise wireproto.ProtocolError(
                            INCONSISTENT_CODE,
                            "有图的改动还原不回去，不能放行：" + ", ".join(owed),
                            extra={"stems": owed},
                        )
                    run._barrier_released = True
                    run.released = True
                    if run.execution_id is None:
                        # A module's parent-package import may show a Figure
                        # before target compilation. Its release is not proof
                        # that the requested target has begun executing.
                        return {"released": True}
                    # This response is itself trusted evidence of release.
                    # Detach can close the controller before the later event
                    # arrives, so both channels carry the SAME execution fact.
                    run.execution_id = _PKG.executionfact.new_id()
                    run._resume_input_capture()
                    return {
                        "released": True,
                        "execution_id": run.execution_id,
                        "script": run.execution_script,
                    }
                if cmd == "terminate":
                    run.terminated = True
                    run.released = True
                    # 与 `shutdown` 同一条出路（`wireproto` 把 SystemExit 原样
                    # 抛出去），只是带一个确定的退出码。
                    raise SystemExit(TERMINATE_EXIT)
                raise wireproto.ProtocolError("unknown_cmd", f"未知指令: {cmd}")

        self.session = _NativeSession(self.args.out_dir, self.args.preview_dpi)
        # 保存观察账本在 runner 里是模块级的（钩子拿不到实例）；会话要靠它按 Figure 身份认领「这次运行
        # 成功 save 的原产物」（P08a 只读降级），所以把同一份挂过去
        self.session.savefig_observations = _SAVEFIG_OBSERVATIONS
        self._sync_captures()
        self.session.instrument_all()
        self.handler = _NativeHandler(self.session)
        return self.session

    # ---- build 响应 ----
    def build_result(self) -> dict:
        self._ensure_session()
        _resolve_module_source(self.args)
        out = self.session.stems_summary(_DROPPED, _PDF_PAGES.summary(_SAVEFIG_OBSERVATIONS))
        out["savefig_observations"] = _SAVEFIG_OBSERVATIONS.report()
        # 逐图的实际完成事实（P08a）：活图 / 失败图 / 只读原件各自声明，不由一个总成功数代替
        facts = self.session.figure_facts(_SAVEFIG_OBSERVATIONS)
        out["figure_facts"] = facts
        out["capture_summary"] = {
            "live": sum(1 for f in facts if f["state"] == "live"),
            "failed": sum(1 for f in facts if f["state"] == "failed"),
        }
        out["descriptors"] = self.session.descriptors(
            script=self.args.rel_target,
            entry=self.args.entry,
            execution_profile=figcapture.PROFILE_NATIVE,
            source_fingerprint=self.fingerprint(),
            # native 不谈「原始产物」：passthrough savefig 写到哪由用户脚本
            # 决定，那不是 Tavotto 管的图库。写回原件在 native v1 一律不提供。
            project_root=None,
            run_config=self.args.run_config,
        )
        # 与 safe worker 同一份自报（ADR 0053）：native 的 prefix / cwd 正是
        # 「用户自己的解释器、用户自己的 cwd」这两条承诺的可核对证据。
        out["runtime"] = _PKG.figsession.runtime_report(
            import_skips=bridgeboot.skip_events(), gui_backends=bridgeboot.gui_backend_events()
        )
        if self.inputs_report is not None:
            # 桌面拥有的运行在脚本结束后的屏障上才有（#1047）：父进程据此给 native 成功记录补上 helper / 数据依据。
            # 不放进 `runtime`：那一段进回执身份，同一会话前后两次 build 不该因为「跑没跑完」换身份
            out["observed_inputs"] = self.inputs_report
        if self.script_error:
            out["script_error"] = self.script_error
        return out

    def fingerprint(self) -> str:
        try:
            with io.open_code(self.args.source_path) as f:
                script_bytes = f.read()
        except OSError:
            script_bytes = b""
        matplotlib = sys.modules.get("matplotlib")
        return figcapture.source_fingerprint(
            script_bytes,
            script=self.args.rel_target,
            entry=self.args.entry,
            profile=figcapture.PROFILE_NATIVE,
            target_kind=self.args.target_kind,
            argv=tuple(self.args.user_argv),
            passthrough_savefig=True,
            matplotlib_version=getattr(matplotlib, "__version__", ""),
        )

    # ---- 屏障基准：restore before continue, rebase at next barrier ----
    def rebase(self) -> None:
        """把用户代码此后产生的新状态当作**新 baseline**，再重放保存的 patches。

        为什么必须重新 `instrument`：脚本在两个屏障之间可以往同一张 Figure 上
        再画一条线、换掉 locator、删掉一个 artist。`state.elements` / `index`
        是上一个屏障那一刻的快照，不重建的话新画的东西在 manifest 里根本
        不存在，而界面按 gid 索引一切。

        为什么重放要在 `instrument` 之后：`overrides.apply` 会在第一次碰到
        某个 `(gid, prop)` 时**采样**它的原值。离开上一个屏障时 `apply([])`
        已经把 `originals` 清空了，所以这里采到的是**脚本此刻的值**——这正是
        "新 baseline" 的定义。反过来（先重放再 instrument）采到的会是上一次
        的旧值，撤销时就回到了一个脚本从来没有过的状态。

        找不到落点的 patch 变成**孤儿警告**照实报出去。`overrides.apply` 自己
        就报「元素不存在（脚本可能已改动）」，这里只是把它收集起来——
        **绝不去找"最像的对象"**：猜错的表现是用户的字号改到了另一条曲线上，
        而两边都没有任何提示。
        """
        if not self._had_barrier or self.session is None:
            return  # 第一个屏障：states 就是这一刻建的，没有可 rebase 的
        manifest = _PKG.manifest
        overrides = _PKG.overrides
        self.rebase_warnings = {}
        # 每个屏障重新判一次 rcParams 的回退尾巴：脚本在两个屏障之间可能开了 usetex（撤回尾巴）
        # 或关了它（补回）。幂等，只动我们自己追加的那一份
        overrides.ensure_rcparams_fallback(list(self.session.capture.values()))
        # 分段排（`mixedtext`）离开上一个屏障时撤了，这里补回；`instrument_all()` 有新图时也会补，幂等
        _PKG.mixedtext.arm()
        for stem, state in list(self.session.states.items()):
            if stem not in self._known_stems:
                # 这一轮**新出现**的图：`instrument_all()` 刚给它建过状态、
                # 出过预览，baseline 就是此刻。再来一遍纯属重复渲染。
                continue
            try:
                # 图幅（ADR 0098）在重放之前定：此刻 Figure 是脚本原样（离开上一个屏障时已还原）。
                # 上一个屏障按 pyplot 兜底捕获、之后才被按同一个 stem 存盘的图，第一次有了调用——
                # `instrument_all()` 只管新图，不在这里补的话它在 native 里永远按 figsize、切边。
                # 已有图幅 / 没有调用的图 `establish_frame` 当场返回
                figcapture.pin_generic_font_families(
                    state.fig
                )  # #2396：先于图幅（量 tight 框要真渲染），同 instrument_all
                state.source_format = self.session.establish_frame(stem, state.fig)
                # 字体回退尾巴（ADR 0045）：屏障之间脚本可能往这张图加了默认族的文字；有 TeX
                # 文字的图不补 rcParams，只有逐 Text 这一步兜得住它们。幂等
                overrides.ensure_figure_fallback(state.fig)
                manifest.instrument(state)
                patches = self.saved_patches.get(stem) or []
                warnings = overrides.apply(state, patches) if patches else []
                if warnings:
                    self.rebase_warnings[stem] = list(warnings)
                staged = self.session._stage_preview(stem)  # noqa: SLF001 — 渲染段；发布段在 try 之外
            except Exception as exc:  # noqa: BLE001 — 脚本在两个屏障之间把这张图改坏了：只隔离这一张
                # 异常逃出去会打断用户脚本（在 `show()` 里抛），再在 script_end 重复一次。和新捕获同一套逐图隔离
                self.rebase_warnings.pop(stem, None)
                self.session.isolate_live_failure(stem, exc)  # 存储类错误在里头原样上抛
                continue
            # 发布段（账本 / 产物目录）出错是会话级的，不隔离，照新捕获路径的口径上抛
            self.session._publish_staged(stem, staged)  # noqa: SLF001

    def release_barrier(self, reason: str) -> list:
        """**任何**离开屏障的路径都要经过这里（ADR 0021 §8.1）。

            continue / detach / 桌面断开 / App 崩了 / relay EOF / shutdown

        做两件事，顺序不能换：保存当前的 Tavotto patch 列表，然后把 Figure
        恢复成**本次屏障的 script baseline**（`overrides.apply(state, [])` 的
        全量列表语义天然就是"回到原样"）。

        为什么这条对**故障路径**尤其重要：不做的话，App 一崩，用户的脚本反而
        带着 Tavotto 的 override 继续跑完——故障路径上的语义比正常路径更宽松，
        而这正是最难被发现的一类不一致（谁会去测"崩溃之后脚本看到了什么"）。

        回**没能恢复成原样的 stem**（`overrides.apply` 的 `FigState.unrestored` 不空，或
        恢复本身抛了）。非空 = 这次**不许放行**：continue 拒绝并回到编辑态，控制通道断了
        的故障路径不回到用户代码（`barrier()`）——Codex #549 第九轮。
        """
        if self.session is None:
            return []
        overrides = _PKG.overrides
        owed: list = []
        # 失败图（P08a）：它的预览没出来，但 Figure 可能已经被 instrument 动过——同样要核对恢复，
        # 恢复不了就和健康图一样不许放行
        owed.extend(self.session.failed_restore_owed())
        for stem, state in self.session.states.items():
            snapshot = self.session.snapshot(stem)
            if snapshot:
                self.saved_patches[stem] = snapshot
            else:
                self.saved_patches.pop(stem, None)
            try:
                overrides.apply(state, [])
            except Exception as exc:  # noqa: BLE001 — 一张图还原不了不该拖垮脚本
                print(
                    f"[tavotto] 恢复 {stem} 的脚本原样时出错（{reason}）: {exc}",
                    file=sys.stderr,
                )
                owed.append(stem)
                continue
            if state.unrestored:
                owed.append(stem)
        # 在 rebase 里被隔离的已知图：保留"已知"身份和已存的 patch——脚本修好后下个屏障它回来时要按已知图
        # 重放这些编辑，而不是当新图丢掉（Codex #978）
        self._known_stems = set(self.session.states) | {
            s for s in self._known_stems if s in self.session.failures
        }
        self._had_barrier = True
        # 脚本接着跑：失败过的图下一个屏障再试一次（可能已被脚本改好）
        self.session.allow_retry_failed()
        if not owed:
            # 字体回退尾巴（ADR 0045）也是我们注入的状态：放行前撤回，脚本接着跑时 rcParams 是它自己
            # 的值；下一个屏障 `rebase()` 按当时有没有 TeX 文字重新判定。没放行成（owed）就留着
            overrides.restore_rcparams_fallback()
            # 公式与中文混排的分段排同理：只在屏障内生效，脚本接着 savefig 存的是它自己会得到的样子
            _PKG.mixedtext.disarm()
        return owed

    def resume_editing(self) -> None:
        """放行被拒之后回到编辑态：把刚存下的列表重放回去（与 `rebase()` 的重放同一个 apply）。"""
        overrides = _PKG.overrides
        # 放行被拒前 `release_barrier` 可能已撤回尾巴：回到编辑态补回（有 TeX 文字则照旧不补）
        overrides.ensure_rcparams_fallback(list(self.session.capture.values()))
        _PKG.mixedtext.arm()  # 放行被拒前已撤下：回到编辑态补回（见 `release_barrier`）
        for stem, state in self.session.states.items():
            try:
                overrides.apply(state, self.saved_patches.get(stem) or [])
            except Exception as exc:  # noqa: BLE001 — 重放失败照实说，屏障照旧停着
                print(f"[tavotto] 回到编辑态时重放 {stem} 出错: {exc}", file=sys.stderr)

    # ---- 屏障 ----
    @staticmethod
    def _digests_of(report: dict) -> dict[str, str | None]:
        return {
            e["path"]: e.get("sha256")
            for key in ("files", "local_modules")
            for e in report.get(key) or []
            if isinstance(e, dict) and "path" in e
        }

    def _snapshot_inputs(self) -> None:
        """进屏障前记一份依据摘要（只记还没记过的 path：先见者赢，记的是用户代码最早可能用到的那份）。"""
        observer = _INPUTS
        if observer is None:
            return
        try:
            with observer.paused():
                report = observer.report(
                    local_modules=figcapture.observed_local_modules(
                        self.args.project_root, sys.modules, exclude_dir=_HERE
                    )
                )
            for path, sha in self._digests_of(report).items():
                self._input_digests.setdefault(path, sha)
        except Exception:  # noqa: BLE001 — 观察器绝不影响脚本
            pass

    def freeze_inputs(self) -> None:
        """脚本跑完：输入观察定格（与 safe worker 在 build 那一刻定格同一口径：观察到的数据文件 + `sys.modules` 里
        项目内的本地模块，各带 sha256），然后卸掉观察器——之后再没有用户代码要看，引擎自己的读不该记账。

        屏障期间依据变了就不报观察（Codex #1180 P2）：脚本停在 `show()` 屏障上时用户改了 helper / 数据，进程执行的
        是旧内容，这里哈希到的却是新字节——把从没执行过的内容记成依据，下次重开会误判沿用 native。
        所以进屏障时记过的每条摘要，最终那份里缺了或不同 → `inputs_report = None`，记录保持不沿用。"""
        global _INPUTS
        observer = _INPUTS
        if observer is None:
            return
        try:
            with observer.paused():
                self.inputs_report = observer.report(
                    local_modules=figcapture.observed_local_modules(
                        self.args.project_root, sys.modules, exclude_dir=_HERE
                    )
                )
            final = self._digests_of(self.inputs_report)
            if any(final.get(path, _GONE) != sha for path, sha in self._input_digests.items()):
                self.inputs_report = None
        except Exception:  # noqa: BLE001 — 观察器绝不影响脚本：算不出就是「没观察」
            self.inputs_report = None
        finally:
            self._bypassed_copies = observer.bypassed_copies
            observer.uninstall()
            _INPUTS = None

    def barrier(self, reason: str) -> None:
        """屏障期间不跑用户代码：引擎自己的读（预览 / 导出）不进输入观察。"""
        with _engine_reads():
            self._freeze_input_capture()
        if reason != "script_end":  # script_end 在 freeze 之后，观察器已卸
            self._snapshot_inputs()
        with _engine_reads():
            self._barrier(reason)

    def _barrier(self, reason: str) -> None:
        """在**拥有 Figure 的这个线程**上服务控制循环，直到 continue/shutdown。

        没有控制通道时（`--report` 形态、对拍夹具）立刻返回——那时本来就
        没人要编辑。

        进屏障先 `rebase()`（新 baseline + 重放），离开屏障必经
        `release_barrier()`（保存 + 恢复原样）。**后者在 `finally` 里**：
        `return`（父进程走了）与 `raise`（shutdown / terminate）都要经过它。
        """
        if self.control is None:
            return
        self._ensure_session()
        self.rebase()
        wireproto = _PKG.wireproto
        self.released = False
        self._barrier_released = False
        self.control.event(
            "barrier",
            reason=reason,
            stems=list(self.session.states),
            failed_stems=list(self.session.failures) or None,
            # 逐图事实随每个 barrier 一起带过去：桌面侧不必为了拿它再发一次 build，
            # 也就不会在第二个 barrier 之后还拿着第一个 barrier 的旧事实
            figure_facts=self.session.figure_facts(_SAVEFIG_OBSERVATIONS),
            script_error=self.script_error,
            rebase_warnings=self.rebase_warnings or None,
            **(
                {
                    "execution_id": self.execution_id,
                    "script": self.execution_script,
                    "captured_inputs": self._captured_inputs,
                }
                if self._captured_inputs is not None
                else {}
            ),
            **(
                {"captured_input_archive": self._captured_input_archive}
                if self._captured_inputs is not None and self._captured_input_archive is not None
                else {}
            ),
            **({"missing_read": self.missing_read} if self.missing_read else {}),
            # 脚本跑完之后的屏障（`script_end`）才有：观察已在 `freeze_inputs` 定格。桌面端据此补齐 native 成功记录的
            # helper / 数据依据，不必等界面再发一次 build（桌面拥有的会话界面不 build，#1047 / ADR 0239 D2）
            **({"observed_inputs": self.inputs_report} if self.inputs_report is not None else {}),
        )
        try:
            while not self.released:
                line = self.control.readline()
                if not line:  # 父进程走了：不能把用户的脚本永远挂在这儿
                    self.control = None
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    req = json.loads(line)
                except ValueError as exc:
                    self.control.respond(
                        wireproto.v1_error(
                            {}, wireproto.ProtocolError("bad_request", f"JSON 解析失败: {exc}")
                        )
                    )
                    continue
                try:
                    resp = wireproto.respond(self.handler, req)
                except SystemExit:
                    self.control.event(
                        "shutdown", reason="terminate" if self.terminated else "client"
                    )
                    self.control.close()
                    self.control = None
                    raise
                self.control.respond(resp)
        finally:
            owed = [] if self._barrier_released else self.release_barrier(reason)
        if owed:
            # 故障路径（控制通道断了）上还原不回去：**不回到用户代码**。挂在这儿等一个
            # 永远不来的桌面同样不行，于是按「终止」退出——故障路径不能比正常路径更宽松
            # （ADR 0021 §8.1）。shutdown / terminate 走的是上面的 SystemExit，到不了这里
            print(
                "[tavotto] 有图的改动还原不回去，脚本不能带着它继续运行，已终止: "
                + ", ".join(owed),
                file=sys.stderr,
            )
            raise SystemExit(TERMINATE_EXIT)
        if self.control is None:
            return
        # Reuse the fact already returned by successful continue. A failed
        # continue stays inside the barrier and never reaches this boundary.
        self.control.event(
            "released",
            reason=reason,
            **(
                {"execution_id": self.execution_id, "script": self.execution_script}
                if self.execution_id is not None
                else {}
            ),
        )


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------
def _parse_args(argv: list):
    ap = argparse.ArgumentParser(prog="tavotto-bridge-runner", allow_abbrev=False)
    ap.add_argument("--target-kind", choices=("script", "module"), required=True)
    ap.add_argument("--target", required=True)
    # ADR 0196：包里的脚本按模块运行（`python -m 包.模块`）。身份参数仍是脚本（`--target-kind script --target <脚本>`：
    # 描述符 / 资产 id / 指纹从一开始就与按脚本运行相同），这里只换执行那一步；终端的 `tavotto run` 永远不带
    ap.add_argument("--as-module", default=None)
    ap.add_argument("--out-dir", default="")
    ap.add_argument("--preview-dpi", type=int, default=200)
    ap.add_argument("--control-host", default="127.0.0.1")
    ap.add_argument("--control-port", type=int, default=0)
    ap.add_argument("--report", default="")
    ap.add_argument("--project-root", default="")
    ap.add_argument("--copied-from", default="")  # 在项目副本里跑时，原项目的位置（ADR 0255）
    ap.add_argument(
        "--run-config", default=""
    )  # 桌面拥有的启动：运行配置的不透明引用（与 safe 同名同义）
    # 桌面拥有的启动：脚本的 input / stdin 读取 / getpass 变成控制通道上的提问（P07）；终端拥有的不带
    ap.add_argument("--input-bridge", action="store_true")
    # 桌面拥有的启动：观察脚本读了哪些项目内文件、import 了哪些本地模块（与 safe 同口径，#1047）；终端拥有的不带
    ap.add_argument("--observe-inputs", action="store_true")
    # ADR 0154：用户选择「跳过这个文件夹」的目录（JSON 数组，绝对路径）；没有决定时不出现
    ap.add_argument("--ignore-paths", default=None)
    # ADR 0162：图名别名表（JSON `[[原图名, 登记图名], …]`）；没有别名时不出现
    ap.add_argument("--stem-aliases", default=None)
    # ADR 0127 修订 2026-11-18：库式模块的函数入口（只有脚本目标、桌面拥有的启动才会带）；没有时整份模块照原样跑
    ap.add_argument("--entry", default=None)
    # ADR 0194：AI 修复写的启动脚本（字节来源）；身份仍是 --target。没有时整份按 target 原样跑
    ap.add_argument("--script-source", default=None)
    if "--" in argv:
        cut = argv.index("--")
        mine, user_argv = argv[:cut], argv[cut + 1 :]
    else:
        mine, user_argv = argv, []
    args = ap.parse_args(mine)
    args.user_argv = user_argv
    args.module_path_root = None
    if args.as_module:
        if args.target_kind == "script":
            args.module_path_root = bridgeboot.package_path_root(args.target, args.as_module)
        if args.module_path_root is None:
            args.as_module = (
                None  # 模块名与脚本路径对不上：不猜，照旧按脚本运行（失败的样子与以前一字不差）
            )
    return args


def _derive_target_facts(args) -> None:
    """把 target 化成 stem / 相对路径 / 源文件路径（descriptor 与 fingerprint 用）。

    module 目标的源文件要等 import 之后才知道，这里先给一个保守值，
    `main()` 在跑完之后按 `sys.modules['__main__'].__file__` 修正。
    """
    if args.target_kind == "script":
        abspath = os.path.abspath(args.target)
        args.source_path = abspath
        stem = os.path.splitext(os.path.basename(abspath))[0]
    else:
        args.source_path = ""
        stem = args.target.rpartition(".")[2] or args.target
    _SCRIPT_STEM[0] = stem
    args.call_entry = args.entry if args.target_kind == "script" else None
    # 描述符 / 指纹里的 entry：与 safe 调同一个函数入口时就写那个函数名（同一张图同一份身份口径）
    args.entry = args.call_entry or "__main__"
    root = args.project_root or os.getcwd()
    try:
        rel = os.path.relpath(args.source_path or os.path.join(root, stem + ".py"), root)
    except ValueError:  # Windows 跨盘符
        rel = os.path.basename(args.source_path) or (stem + ".py")
    if rel.startswith(".."):
        # 目标在项目根之外：描述符要求项目相对路径，退回文件名（asset id 的
        # 稳定性由「id 存在哪个项目的文档里」那一维兜着）。
        rel = os.path.basename(args.source_path) or (stem + ".py")
    args.rel_target = rel.replace("\\", "/")


def _own_roots(args) -> tuple[str, ...]:
    """与 worker 的 `_own_roots` 同一口径：在项目副本里跑时连同原来的那两处（ADR 0255）。"""
    root, script_dir = args.project_root or os.getcwd(), os.path.dirname(args.source_path or "")
    return figcapture.own_roots(root, script_dir, args.copied_from or None)


def _unreadable_folder_extra(exc: BaseException, args) -> dict:
    """脚本失败是不是「它加进 `sys.path` 的项目外目录读不了」（ADR 0153）：是则 `{"unreadable_folder": {"folder": 名}}`。
    判据在 `bridgeboot.unreadable_folder_fact`（与 safe worker 同一份）；任何意外都当没有，绝不盖掉原来的脚本错误。"""
    try:
        import sysconfig

        roots = _own_roots(args)
        interp = [
            sys.prefix,
            sys.base_prefix,
            sys.exec_prefix,
            *(
                sysconfig.get_paths().get(k, "")
                for k in ("stdlib", "platstdlib", "purelib", "platlib")
            ),
        ]
        fact, private = bridgeboot.unreadable_folder_facts(
            exc, _PATH_BASELINE, roots, [p for p in interp if p]
        )
    except Exception:  # noqa: BLE001
        return {}
    return {"unreadable_folder": fact, "unreadable_folder_private": private} if fact else {}


def _missing_command_extra(exc: BaseException, args) -> dict:
    """脚本拉起外部命令却找不到可执行文件：`{"missing_command": {...}}`（与 safe worker 同一份 `cmddiag.collect`，TVD-V7R4）。
    带参数运行时命令名可能由 argv 变形而来，口径同 worker 的敏感运行；任何意外都当没有，绝不盖掉原来的脚本错误。"""
    try:
        return _PKG.cmddiag.collect(exc, sensitive=bool(args.user_argv))
    except Exception:  # noqa: BLE001
        return {}


def _foreign_abi_extra(exc: BaseException, args) -> dict:
    """脚本失败是不是「它加进 `sys.path` 的私有目录里的编译扩展是为别的 Python 小版本编的」（ADR 0154）。
    判据在 `bridgeboot.foreign_abi_facts`（与 safe worker 同一份）；任何意外都当没有，绝不盖掉原来的脚本错误。"""
    try:
        import sysconfig

        roots = _own_roots(args)
        interp = [
            sys.prefix,
            sys.base_prefix,
            sys.exec_prefix,
            *(
                sysconfig.get_paths().get(k, "")
                for k in ("stdlib", "platstdlib", "purelib", "platlib")
            ),
        ]
        fact, private = bridgeboot.foreign_abi_facts(
            exc,
            [p for p in interp if p],
            roots,
            [r for r in (args.project_root, args.copied_from) if r],
        )
    except Exception:  # noqa: BLE001
        return {}
    return {"foreign_abi_folder": fact, "foreign_abi_folder_private": private} if fact else {}


def _os_policy_extra(exc: BaseException, args) -> dict:
    """脚本失败是不是「Windows 的系统安全策略拒绝装载一个编译扩展」（TVD-4H2M）：是则 `{"os_policy_block": {...}}`。
    判据在 `bridgeboot.os_policy_block_facts`（与 safe worker 同一份）。带参数运行时模块名可能由 argv 变形而来，
    这里没有 worker 那份「入口脚本静态 import」的归因，所以带参数就一律不带模块名（只多不少地收）；任何意外都当没有。"""
    try:
        fact = bridgeboot.os_policy_block_facts(
            exc, (lambda _name: False) if args.user_argv else None
        )
    except Exception:  # noqa: BLE001
        return {}
    return {"os_policy_block": fact} if fact else {}


def _image_format_extra(exc: BaseException, args) -> dict:
    """脚本失败是不是「图片内容与扩展名不符」（JPEG 存成 `.png`，TVD-3MWS）。判据在 `bridgeboot.image_format_facts`
    （与 safe worker 同一份）；带参数运行时文件名可能由 argv 变形而来，口径同 worker 的敏感运行；任何意外都当没有。"""
    try:
        roots = _own_roots(args)
        fact = bridgeboot.image_format_facts(exc, roots, list(args.user_argv or ()))
    except Exception:  # noqa: BLE001
        return {}
    return {"image_format_mismatch": fact} if fact else {}


def _parse_ignore_paths(raw) -> list:
    """`--ignore-paths` 的 JSON 数组；没给 / 坏了就当没有。"""
    if not raw:
        return []
    try:
        paths = json.loads(raw)
    except ValueError:
        return []
    return [p for p in paths if isinstance(p, str) and p] if isinstance(paths, list) else []


def main(argv: list | None = None) -> int:
    global _INPUTS
    args = _parse_args(list(sys.argv[1:] if argv is None else argv))
    try:
        _STEM_ALIASES.update(figcapture.parse_stem_aliases(args.stem_aliases))
    except ValueError as exc:
        print(f"[tavotto] {exc}", file=sys.stderr)
        return 2
    # 用户在失败卡上选了「跳过这个文件夹」的目录（ADR 0154）：与 safe worker 同一个装配点，在用户代码之前
    bridgeboot.install_ignored_import_paths(_parse_ignore_paths(args.ignore_paths))
    if not args.out_dir:
        # **不往用户 home 里放一个 dotdir**。产物目录归 Tavotto 管
        # （父进程按 `config.data_dir()` 算好经 `--out-dir` 传进来），
        # 而 runner 跑在用户环境里、import 不到 `tavotto.engine.config`
        # ——猜一个 `~/.tavotto-*` 就是在用户地盘上留垃圾。没给就用临时目录：
        # 会话结束由系统回收，谁都不欠。
        import tempfile  # noqa: PLC0415 — 只有「没给 out-dir」这条支线要

        args.out_dir = tempfile.mkdtemp(prefix="tavotto-bridge-")
    _derive_target_facts(args)
    run = BridgeRun(args)

    # 脚本写死 GUI 后端时不切换（ADR 0195）：与 safe worker 同一个装配点；这里只登记回调，等用户 import 到的那一刻才装，
    # 自己不 import matplotlib（`matplotlib.use` 在 `matplotlib` 载入完成时包，pyplot 的 `switch_backend` 在 pyplot 载入时包）
    gui_backends = bridgeboot.install_gui_backend_neutralizer()
    callbacks = {
        "matplotlib": gui_backends.patch_matplotlib,
        "matplotlib.figure": _install_savefig_hook,
        "matplotlib.pyplot": lambda plt: (
            gui_backends.patch_pyplot(plt),
            _install_show_hook(plt, run.barrier),
        ),
    }
    if args.observe_inputs and args.project_root:
        # 输入观察装在用户代码之前；numpy 那条通道等用户 import numpy 时补（观察器自己不 import 任何东西）
        _INPUTS = figcapture.InputObserver(
            args.project_root,
            observe_failed_reads=True,
            copied_from=args.copied_from or None,
        )
        _INPUTS.install()
        callbacks["numpy.lib._datasource"] = _INPUTS.observe_numpy_datasource
    # 钩子：**自己不 import matplotlib**，只在用户 import 到的那一刻挂上去。
    hook = bridgeboot.PostImportHook(callbacks)
    hook.install()

    token = _take_token()
    if args.control_port:
        run.control = Control(args.control_host, args.control_port, token)
        if args.input_bridge:
            _install_input_bridge(run)

    exit_code = 0
    try:
        if args.as_module:
            # Package script run as a module (ADR 0196): same declared-input
            # capture, bound at the target module's own source read.
            run.begin_input_capture()
            run_module(
                args.as_module,
                args.user_argv,
                on_start=run.execution_started,
                path_root=args.module_path_root,
                on_source=run.capture_source if run._input_capture is not None else None,
            )
        elif args.target_kind == "script" and args.call_entry:
            # Registered function entry (ADR 0127): same capture boundary at
            # the module's actual source read.
            run.begin_input_capture()
            run_script_entry(
                args.target,
                args.user_argv,
                args.call_entry,
                on_start=run.execution_started,
                on_source=run.capture_source if run._input_capture is not None else None,
            )
        elif args.target_kind == "script":
            run.begin_input_capture()
            run_script(
                args.target,
                args.user_argv,
                on_start=run.execution_started,
                on_source=run.capture_source if run._input_capture is not None else None,
                source=args.script_source,
            )
        else:
            run_module(
                args.target,
                args.user_argv,
                on_origin=_set_module_source(args),
                on_start=run.execution_started,
                path_root=args.module_path_root,
            )
    except SystemExit as exc:  # 用户脚本自己 sys.exit(...)：图仍然算数
        exit_code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
    except BaseException as exc:  # noqa: BLE001 — 脚本炸了也要把已有的图交出去
        exit_code = 1
        if _INPUTS is not None:
            run.missing_read = _INPUTS.uncaught_missing_read(exc)
        run.script_error = {
            "code": "script_error",
            "message": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc(),
            "exception_category": _PKG.executionfact.exception_category(exc),
            # 跳过之后仍失败、而失败是脚本加进 sys.path 的项目外目录读不了（ADR 0153）：只带目录名
            **_unreadable_folder_extra(exc, args),
            **_foreign_abi_extra(exc, args),
            **_os_policy_extra(exc, args),
            **_image_format_extra(exc, args),
            **_missing_command_extra(exc, args),
        }
        traceback.print_exc()
    finally:
        hook.uninstall()
    run.freeze_inputs()

    if run.terminated:
        # **确定的退出码**，不管用户脚本对 SystemExit 做了什么。
        # `except BaseException:` / `except SystemExit:` / `finally: return`
        # 都能把上面那个 5 吃掉，而"我点了终止"与"脚本自己正常退出了"必须
        # 在退出码上分得开（ADR 0021 §10.2）。
        exit_code = TERMINATE_EXIT

    _resolve_module_source(args)

    _promote_temp_saves(run.session.capture if run.session is not None else ())

    # 写了文件却因 stem 被别的图持有而没认领的图：与 safe worker 同一时机（脚本跑完、pyplot 兜底之前）、
    # 同一个函数；不依赖脚本有没有 import pyplot（纯 OO 脚本同样会写同一 stem）
    figcapture.adopt_displaced_writers(
        _CAPTURE_WRITERS, _CAPTURE, _CAPTURE_SOURCE, _CAPTURE_SAVEFIG, _CAPTURE_EXTRAS
    )
    figcapture.note_modified_after_save(_CAPTURE, _CAPTURE_SOURCE)
    adopt_pdf_pages()
    plt = sys.modules.get("matplotlib.pyplot")
    if plt is not None:
        collect_pyplot(plt)
    else:
        _apply_stem_aliases()  # 纯 OO 脚本没有 pyplot 兜底这一步，别名照样要换

    if run.control is not None and _CAPTURE:
        try:
            run.barrier("script_end")
        except SystemExit as exc:
            # 最后一道屏障上的 terminate 与 `show` 屏障同一规则：退出码是确定的
            # `TERMINATE_EXIT`。上面那次判据在屏障**之前**，赶不上这一次，所以在
            # 这里补（P01b / EX10）。`shutdown`（client）不是终止，码维持脚本自己的。
            if run.terminated or exc.code == TERMINATE_EXIT:
                exit_code = TERMINATE_EXIT

    # 报告在最终码定下之后写：它的 `exit_code` 与进程真实退出码是同一个数
    if args.report:
        _write_report(run, args, exit_code)

    if run.control is not None:
        # 与 `tavotto run` 的 status-file 同一判据：按预览发布账本数，不按捕获到的 Figure 数——
        # 预览没发布成的图不算「完成」，桌面卡片与终端不得一个说 2、一个说 1（P01b，EX12，Codex #958）
        figures = len(figcapture.published_preview_stems(args.out_dir)) if args.out_dir else 0
        category = (run.script_error or {}).get("exception_category")
        run.control.event(
            "exit",
            code=exit_code,
            figures=figures,
            **({"exception_category": category} if category else {}),
            **({"missing_read": run.missing_read} if run.missing_read else {}),
            # 没到 script_end 屏障就退出（脚本在建第一张图之前就读图失败）：这条事实只能随 exit 带走（#1966 Codex P2）
            **(
                {"image_format_mismatch": run.script_error["image_format_mismatch"]}
                if run.script_error and run.script_error.get("image_format_mismatch")
                else {}
            ),
            # 系统安全策略拦下了编译扩展（TVD-4H2M）：多半是脚本开头的 import，同样到不了屏障，只能随 exit 带走
            **(
                {"os_policy_block": run.script_error["os_policy_block"]}
                if run.script_error and run.script_error.get("os_policy_block")
                else {}
            ),
        )
        run.control.close()
    return exit_code


def _set_module_source(args):
    """给 `run_module` 的回调：把开跑前解析出来的源文件记进 args。"""

    def _record(origin: str) -> None:
        if origin:
            args.source_path = origin
            _resolve_module_source(args)

    return _record


def _resolve_module_source(args) -> None:
    """把 module 目标的相对路径算出来（描述符的 `script` / asset id 用它）。

    正常路径上 `args.source_path` 已经由 `run_module` 的 `on_origin` 回调在
    **开跑之前**填好了（见 `resolve_module_origin`）。这里的 `__main__` 兜底
    只在解析失败时才用得上，而且**显式排除 runner 自己**：runpy 跑完会把
    runner 装回 `sys.modules["__main__"]`，读到的就是 `bridge_runner.py`，
    那会把用户的图挂到一个不存在的脚本上。
    """
    if args.target_kind != "module":
        return
    if not args.source_path:
        cand = getattr(sys.modules.get("__main__"), "__file__", "") or ""
        if cand and os.path.abspath(cand) != os.path.abspath(__file__):
            args.source_path = cand
    if not args.source_path:
        return
    root = args.project_root or os.getcwd()
    try:
        rel = os.path.relpath(args.source_path, root)
    except ValueError:
        rel = os.path.basename(args.source_path)
    if rel.startswith(".."):
        rel = os.path.basename(args.source_path)
    args.rel_target = rel.replace("\\", "/")


def _write_report(run, args, exit_code: int) -> None:
    """机器可读的运行小结（对拍夹具与 spike CLI 用；不是产品契约）。

    捕获到图时**顺带把引擎跑一遍**（instrument + 首帧预览）：报告里的
    `stems` / `owner_thread` 因此是真跑出来的事实，而不是一份"看起来该有"
    的清单。没有图时一行 matplotlib 相关的代码都不碰。
    """
    stems: list = []
    owner_thread = None
    if _CAPTURE:
        session = run._ensure_session()  # noqa: SLF001 — runner 自己的会话
        stems = list(session.states)
        owner_thread = session.owner_thread
    payload = {
        "stems": stems,
        "owner_thread": owner_thread,
        "main_thread": threading.get_ident(),
        # 产物**实际**落在哪。判「有没有往用户 home 里写东西」要问的是这个，
        # 而不是「home 里多了什么」——后者的主语是整台机器，不是本 runner。
        "out_dir": os.path.abspath(args.out_dir),
        "exit_code": exit_code,
        "target_kind": args.target_kind,
        "target": args.target,
        "rel_target": args.rel_target,
        "figures": [{"stem": s, "capture_source": _CAPTURE_SOURCE[s]} for s in _CAPTURE],
        "dropped_figures": _DROPPED,
        "pdf_pages": _PDF_PAGES.summary(_SAVEFIG_OBSERVATIONS),
        "savefig_observations": _SAVEFIG_OBSERVATIONS.report(),
        "script_error": run.script_error,
        "engine_dir_was_on_sys_path": _ENGINE_DIR_WAS_ON_PATH,
        "engine_dir_on_sys_path_now": _HERE in [os.path.abspath(p) for p in sys.path],
        # 顶层同名模块**可以存在**——用户项目里就有一份 manifest.py，他
        # `import manifest` 拿到它天经地义。判据不是"名字在不在"，而是
        # **那个名字下的文件是不是我们的**。
        "toplevel_engine_module_files": {
            n: getattr(sys.modules[n], "__file__", "") or ""
            for n in bridgeboot.ENGINE_SIBLINGS
            if n in sys.modules
        },
        "matplotlib_backend": _backend_name(),
        # 脚本想用、被中和成非交互后端的 GUI 后端名（ADR 0195；与回执 `runtime.gui_backends_neutralized` 同一份，只有名字）
        "gui_backends_neutralized": bridgeboot.gui_backend_events(),
        "tavotto_importable": _tavotto_importable(),
        # `--observe-inputs` 时脚本结束那一刻定格的输入观察（与 build 响应的 `observed_inputs` 同一份，#1047）
        "observed_inputs": run.inputs_report,
    }
    with open(args.report, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1, sort_keys=True)


def _backend_name() -> str:
    mpl = sys.modules.get("matplotlib")
    if mpl is None:
        return ""
    try:
        return str(mpl.get_backend())
    except Exception:  # noqa: BLE001
        return ""


def _tavotto_importable() -> bool:
    """用户环境里到底有没有装 Tavotto——**报告里如实记一笔**。

    ADR 0020 §3 的承诺是「不要求用户环境安装 Tavotto」。这个字段让
    E2E 用例能证明它：跑得通，且这里是 False。
    """
    try:
        import importlib.util as _u  # noqa: PLC0415

        return _u.find_spec("tavotto") is not None
    except Exception:  # noqa: BLE001
        return False


if __name__ == "__main__":
    sys.exit(main())
