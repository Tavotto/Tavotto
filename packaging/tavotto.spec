# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置：macOS .app / Windows .exe。

三件事容易踩，都在下面处理了：

1. **worker 侧的三个模块必须是磁盘上的真 .py 文件**。渲染 worker 是**另一个
   真解释器**起的子进程（用户的论文脚本要动态 import 各种东西，冻结成第二个
   黑盒立刻就 import 不进去），所以 `engine/worker.py` 以及**它平铺 import 的
   那一整条传递闭包**（`manifest.py` / `overrides.py` / `patchspec.py` /
   `pathgeom.py` / `figcapture.py`）得能被外部解释器按路径读到——只编进
   PyInstaller 归档是不够的。
   漏一个的表现是「装完的桌面版一渲染就 ModuleNotFoundError」，而源码模式
   一切正常（tests/test_runtime_build.py::test_spec_ships_every_module_the_worker_imports
   看护，它自己也是按传递闭包算的：只看 worker.py 一层的话，`manifest.py`
   新引进来的模块会一路绿灯到用户手里）。

2. **Flask 主进程里不打包 matplotlib**。科学栈跑在 worker 子进程里，主进程
   有它没用，白白多出一两百 MB，还会把「主程序 / 渲染环境分离」这条边界废掉。
   主进程自己的渲染闭包是 RenderCore（pikepdf / fontTools / uharfbuzz / Pillow +
   PDFium render child；U10 起 PyMuPDF 退役，ADR 0072）：PDFium 与 qpdf 的共享库要
   显式收（下面 `collect_dynamic_libs` / `collect_all`），批准字体随 `resources/` datas
   整棵进包（构建前先 `scripts/fetch_fonts.py`，缺了在这里就失败）。

3. **两个桌面平台都把内置渲染 runtime 一起带上**（`runtime/`，由
   `scripts/build_worker_runtime.py` 生成）。这样没装过 Python 的用户装完就能
   渲染，首次渲染也不联网。runtime 落在 `_internal/runtime`，
   `engine/runtime.py` 按 `sys._MEIPASS` 解析；macOS 上这一整坨再被 Tauri 收进
   `Tavotto.app/Contents/Resources/sidecar/Tavotto/`，`_MEIPASS` 照样指得准。

   runtime **原样**进包，不经 Analysis：它的内部引用（各 .so → 自带 `.dylibs/`）本来
   就是自洽的，且构建时已冒烟过。交给 `Analysis(datas=...)` 是不够的——PyInstaller 6
   会按内容把 datas 里的 Mach-O / PE 改判成 BINARY，做依赖分析、改写成指回 `_internal/`
   的 `@rpath`，再把 openblas / gfortran / tcl 等复制一份到 `_internal/` 顶层
   （v0.18.0 macOS arm64 多出 ≈ 48 MB，runtime 自带的原件没人加载）；Windows 上同一机制
   让 runtime 的 OpenSSL DLL 压掉了打包 Python 自己那份（#1051）。所以两个平台都在
   Analysis **之后**以 `Tree(..., prefix="runtime")`（typecode=DATA）加入，按给定 typecode
   原样复制；`build_desktop.py` 打包后用 `build_worker_runtime.diff_collected_runtime()`
   逐字节核对发出去的 runtime 就是冒烟过的那一份。可执行位保留（COLLECT 对带 X 位的
   DATA 照样 chmod 755）；Tree 会把符号链接拍平，但别名已在构建时剪掉（`prune_aliases`），
   Tauri 打包也本来就拍平。发行链随后用 Developer ID 全部重签——最终说了算的是那一次。

4. **除了 GUI 的 Tavotto，还出一个 console 版 `tavotto-cli`**。两个 exe 出自
   同一个 Analysis、共用同一份 `_internal/`（只多一个 ~1.5 MB 的 bootloader），
   代码也是同一份 `packaging/entry.py`——差别只有 Windows 的子系统。
   为什么非要多这一个：`console=False` 的 exe 在没有真终端时 `sys.stdout`
   是 None，entry.py 会把输出改道到 app.log，外部程序 `capture_output` 拿到
   的是**空 stdout**，不是那行 JSON。于是「只装了桌面版」的用户那里，Codex
   插件永远发现不了 Tavotto。落点与发现规则见 `engine/locate.py`
   （tests/test_install_locate.py + test_runtime_build.py 看护）。

5. **Rust supervisor `tavotto-workerd` 必须进包**（两个平台都要）。它作为
   binaries 落在 `_internal/`，也就是冻结后的 `sys._MEIPASS`——
   `engine/workerd_client.find_workerd()` 的第一条查找路径。这里**缺了就直接
   失败**，不像 runtime 那样可选：回退到 Python 渲染池是**静默**的，做出来的
   包功能一样不缺、只是慢，装到用户机器上也不会有任何报错，等于永远没人发现。

用法（在仓库根目录）：
    python scripts/build_frontend.py
    cargo build --release --manifest-path workerd/Cargo.toml
    python scripts/build_worker_runtime.py      # Windows / macOS 桌面版都需要
    pyinstaller packaging/tavotto.spec --noconfirm

（`python scripts/build_desktop.py` 会按顺序把上面这些都做掉。）
"""
import os
import sys
from pathlib import Path

# Windows 上 stdout 被重定向成管道时会退回系统区域编码（cp1252/cp936），
# 下面带中文的 print 会 UnicodeEncodeError 打死整个 PyInstaller 构建。
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(SPECPATH).resolve().parent
PKG = ROOT / "src" / "tavotto"

if not (PKG / "web" / "index.html").is_file():
    raise SystemExit(
        "缺少前端构建产物 src/tavotto/web/——先跑 python scripts/build_frontend.py")

# **批准字体必须在**（统一实施包 U10，ADR 0060 / 0072）：RenderCore 是默认后端，字体不进 git，
# 由 scripts/fetch_fonts.py 按 allowlist 的 sha256 取到 resources/fonts/，再随下面那条 `resources/`
# datas 整棵进包。漏了这一步的表现是「装完的桌面版一导出就 fonts_dir_missing」，而源码树上一切
# 正常——与前端产物同一种坏法，同一种拦法：在这里就失败，不留到用户机器上。判据与
# `fetch_fonts.py --check` 同源（逐张脸算 sha256），不是数文件。
sys.path.insert(0, str(ROOT / "scripts"))
from fetch_fonts import check as check_fonts  # noqa: E402

_font_problems = check_fonts(PKG / "resources" / "fonts")
if _font_problems:
    raise SystemExit(
        "批准字体不齐（先跑 python scripts/fetch_fonts.py）:\n  " + "\n  ".join(_font_problems))

datas = [
    # 前端构建产物：app.py 按 PKG_ROOT/"web" 找，冻结后 PKG_ROOT 落在 _MEIPASS/tavotto
    (str(PKG / "web"), "tavotto/web"),
    # **包内数据文件 PyInstaller 不会自己收**：Analysis 只把 .py 编进 PYZ，
    # `importlib.resources.files("tavotto")` 在冻结产物里落在 _MEIPASS/tavotto，
    # 数据得显式放到同一处。漏一条的表现是源码树 / wheel 里一切正常、桌面版
    # 第一次用到时报「文件不存在」。
    #   profiles/   出版规范（预检两侧共读的唯一权威，engine/profiles.py）
    #   resources/  离线教程项目（engine/tutorial.py，ADR 0039）
    #   pdfbackend/canvas_coverage.json  画布字形覆盖表（glyphplan.coverage_table_path，
    #               preflight 的文字检查读它；wheel/sdist 随包自然收录，冻结产物要显式列）
    (str(PKG / "profiles"), "tavotto/profiles"),
    (str(PKG / "resources"), "tavotto/resources"),
    (str(PKG / "pdfbackend" / "canvas_coverage.json"), "tavotto/pdfbackend"),
    #   engine/autoinstall_dists.txt  「生成可编辑版本」自动安装名单（engine/convertdeps.py 读它；
    #               缺了桌面版里 R / MATLAB 转写的新脚本缺包时没有名单可对照，只会一律出卡片）
    (str(PKG / "engine" / "autoinstall_dists.txt"), "tavotto/engine"),
    #   engine/ai_catalog.json  改图助手厂商目录（ai_providers.PRESETS 的唯一数据源，import 时就读；
    #               缺了桌面版一启动就 CatalogError）
    (str(PKG / "engine" / "ai_catalog.json"), "tavotto/engine"),
    #   rendercore/fonts_allowlist.json  批准字体 allowlist（fonts.load_allowlist 读它：字体注册表按它的 sha256 收脸，
    #               ADR 0060）。U10 切默认后冻结产物第一次真导出就是在这里 ENOENT 的——源码树 / wheel 里它自然在
    (str(PKG / "rendercore" / "fonts_allowlist.json"), "tavotto/rendercore"),
]
# 执行侧子进程要用的源码（见文件头说明 1）。两条入口：
#   safe worker      —— worker.py 及它平铺 import 的传递闭包；
#   native bridge    —— bridge_runner.py（用户自己的 Python 按绝对路径起它）
#                       + bridgeboot.py（私有命名空间装载器）；
#   公式排版         —— mathtext_child.py（内置 runtime 按绝对路径起它，ADR 0152 PR 4）。
# 两份清单由 tests/test_runtime_build.py 从**源码的 import 闭包**反推校验，
# 不靠人记得回来改这一行。
for name in ("worker.py", "executionfact.py", "longpath.py", "inputdeclaration.py", "manifest.py", "manifest_fields.py", "overrides.py", "patchspec.py",
             "pathgeom.py", "axestraversal.py", "spinemodel.py", "tickmodel.py", "colorbarmodel.py", "colorscale.py", "legendmodel.py", "glyphbox.py", "figrelations.py", "seriesrole.py", "mixedtext.py",
             "figcapture.py", "teedraw.py", "figsession.py", "wireproto.py", "scriptinput.py", "runtime.py", "writetripwire.py", "deferredsave.py", "writejournal.py", "texdiag.py", "cmddiag.py",
             "facemetadata.py", "previewbudget.py", "preview_complexity.py", "preview_hybrid.py",
             # chart 子进程（`worker.py` 的 chart 任务 `from tavotto.engine import chartwire, svgchart`）：
             # 内置 runtime 用真解释器按路径读这批 .py 源文件，**不进 PYZ**，所以 hiddenimports 对它无效。
             # 漏一个的表现是 chart worker 一起来就死、`POST /api/svg/chart/bind` 回 503，而源码模式完全正常。
             "chartwire.py", "svgchart.py", "chartmanifest.py", "chartmodel.py",
             "chartfields.py", "chartprofile.py", "chartframe.py",
             "boxstats.py", "chartarrows.py", "chartbars.py", "chartbubbles.py", "chartcalendar.py",
             "chartcells.py", "chartchords.py", "chartconnections.py", "chartcontours.py",
             "chartdensity.py", "chartdepth.py", "chartgradient.py", "chartlegend.py", "chartlinks.py",
             "chartlogticks.py", "chartlooks.py", "chartmarkerorder.py", "chartmeanmarkers.py",
             "chartnamedticks.py", "chartpage.py", "chartpathclip.py", "chartperspective.py",
             "chartplanetext.py", "chartpolar.py", "chartregions.py", "chartrotated.py",
             "chartsectors.py", "chartspatial.py", "chartspatialmarkers.py", "chartstacks.py",
             "chartsurface.py", "chartternary.py", "chartvectors.py", "chartvolumes.py",
             "chartvolumesymbol.py",
             # 带上下标的图注由 chartmanifest 延后调用原生文字解析器。
             "origintext.py", "opju.py", "origincolumns.py", "origincategories.py",
             "originstrings.py", "originpack.py",
             "bridge_runner.py", "bridgeboot.py", "mathtext_child.py"):
    datas.append((str(PKG / "engine" / name), "tavotto/engine"))

# chart 子进程还要 `tavotto` 这个**真包**（不是命名空间包）以及它跨包 import 的那几张合同。
# `svgchart` 里 `from tavotto import __version__` / `from tavotto.svgcoord import ...`，
# `chartwire` 里 `from tavotto.rendercore.epscontainer import ...` → `epscontainer` 又要
# `..engine.brand` 与 `.svgcheck`。缺包骨架时 `_internal/tavotto` 是命名空间包
# （`__file__ is None`，所以报错里写着 `(unknown location)`），`worker.py` 按
# `(_root/"tavotto"/"__init__.py").is_file()` 找根的那套探测也就永远不成立——两处必须一起修。
# 目的地按源路径推导，不手写第二份映射。
for chart_source in (
    "__init__.py",
    "svgasset.py",
    "svgcoord.py",
    "svgscene.py",
    "richtext.py",
    "engine/__init__.py",
    "engine/brand.py",
    "engine/buildchannel.py",
    "rendercore/__init__.py",
    "rendercore/epscontainer.py",
    "rendercore/svgcheck.py",
    "rendercore/svgfonts.py",
):
    datas.append((str(PKG / chart_source), (Path("tavotto") / Path(chart_source).parent).as_posix()))

# 内置渲染 runtime（见文件头说明 3）。
# TAVOTTO_RUNTIME_SRC 可指到别处；TAVOTTO_REQUIRE_RUNTIME=1 时缺了就直接失败——
# 发行流水线必须打开它，否则「忘了构建 runtime」会安静地产出一个装完不能渲染的
# 安装包，而这种包只有到了用户手里才会暴露。
# 「这份 runtime 配不配得上这次构建」的判据只有一份，在构建脚本里
# （build_desktop.py 复用同一个函数）。分头各写一遍的话，迟早一边放行
# 另一边拦住，而放行的那一边才是发出去的。来源目录同理（打包后逐字节核对的也是它）。
from build_worker_runtime import (  # noqa: E402
    BuildError,
    check_runtime_dir,
    engine_bytecode,
    interpreter,
    runtime_source_dir,
    runtime_toc_problems,
)

RUNTIME = runtime_source_dir(ROOT)
_require = os.environ.get("TAVOTTO_REQUIRE_RUNTIME") in ("1", "true", "yes")
_MANIFEST = RUNTIME / "runtime-manifest.json"

_RUNTIME_AFTER_ANALYSIS = None
if _MANIFEST.is_file():
    try:
        _info = check_runtime_dir(_MANIFEST, require_smoke=_require)
    except BuildError as exc:
        raise SystemExit(f"[tavotto.spec] {exc}")
    # 两个平台都在 Analysis **之后**以 DATA 加入（见下面 `_RUNTIME_AFTER_ANALYSIS` 与文件头说明 3）。放进 `datas`
    # 的话 PyInstaller 会把里面的 PE / Mach-O 重新归类为二进制并做依赖分析：Windows 上 runtime 自带的
    # `libcrypto-3.dll` / `libssl-3.dll` 落到 `_internal/` 顶层、先到先得压掉打包 Python 自己那一份，`_ssl.pyd`
    # 导入失败（#1051）；macOS 上每个扩展模块被改写成指回 `_internal/` 的 @rpath，openblas 等再复制一份到顶层。
    # runtime 是独立进程用的，原样复制即可。
    _RUNTIME_AFTER_ANALYSIS = RUNTIME
    print(f"[tavotto.spec] 内置 runtime: {RUNTIME} "
          f"（{_info['platform']['os']}/{_info['platform']['arch']}，"
          f"Python {_info['python']['version']}，冒烟 {_info['build']['smoke']}）")
elif _require:
    raise SystemExit(
        f"TAVOTTO_REQUIRE_RUNTIME=1 但 {RUNTIME} 里没有可用的内置 runtime——"
        "先跑 python scripts/build_worker_runtime.py")
else:
    print(f"[tavotto.spec] 未附带内置 runtime（{RUNTIME} 不存在）——"
          "渲染将回退到用户自己的 Python")

# 私有 Python 归档（ADR 0111）：没有合格 Python 的机器上一键修复缺包时，受管环境的基础解释器从这份
# pbs install_only 归档解出来（engine/privatepython.py；sha256 与锁一致才用，否则退回按锁 URL 下载）。
# 由 scripts/stage_private_python.py 备进 build/private-python-bundle/（build_desktop.py 在 PyInstaller
# 之前调它），这里按同一把尺（check_bundle：只有本目标那一份、sha256 / 大小与锁一致）收进
# `_internal/private-python/`，engine/runtime.private_python_bundle_dirs() 在那里找。它是一份**归档**，
# 不是解开的解释器：不进 .app 的签名范围之外的任何地方，解包落在用户数据目录。
# TAVOTTO_REQUIRE_PRIVATE_PYTHON=1（发行流水线打开）时缺了就直接失败。
from stage_private_python import BuildError as _PPBuildError, check_bundle  # noqa: E402

_require_pp = os.environ.get("TAVOTTO_REQUIRE_PRIVATE_PYTHON") in ("1", "true", "yes")
try:
    _pp_archive = check_bundle()
except _PPBuildError as exc:
    raise SystemExit(f"[tavotto.spec] {exc}")
if _pp_archive is not None:
    datas.append((str(_pp_archive), "private-python"))
    print(f"[tavotto.spec] 私有 Python 归档: {_pp_archive.name}（{_pp_archive.stat().st_size} 字节）")
elif _require_pp:
    raise SystemExit(
        "TAVOTTO_REQUIRE_PRIVATE_PYTHON=1 但没有备好的私有 Python 归档——"
        "先跑 python scripts/stage_private_python.py")
else:
    print("[tavotto.spec] 未附带私有 Python 归档——无 Python 的机器上一键修复会按锁 URL 下载")

# Rust supervisor（见文件头说明 5）。约定位置就是 cargo 自己的产出目录——
# `workerd_client._dev_tree_candidates()` 认的也是它，别再造第二个落点。
# 走 binaries 而不是 datas：PyInstaller 只对 binaries 保留可执行位。
WORKERD_NAME = "tavotto-workerd.exe" if sys.platform == "win32" else "tavotto-workerd"
WORKERD = Path(os.environ.get("TAVOTTO_WORKERD_BIN")
               or (ROOT / "workerd" / "target" / "release" / WORKERD_NAME))
if not WORKERD.is_file():
    raise SystemExit(
        f"缺少 Rust supervisor 二进制: {WORKERD}\n"
        "  先跑 cargo build --release --manifest-path workerd/Cargo.toml\n"
        "  （或者直接用 python scripts/build_desktop.py，它会一并构建）\n"
        "  桌面产物必须自带 workerd：缺了它渲染会静默回退到 Python 池，"
        "功能全在、只是慢，没有任何报错。")
binaries = [(str(WORKERD), ".")]
print(f"[tavotto.spec] Rust supervisor: {WORKERD}")

# PDF 后端契约层 `pdfbackend/__init__.py` 按 `TAVOTTO_RENDER_BACKEND` 用 importlib **按名字**装载
# 实现模块（U08，ADR 0067）——静态分析看不见这条边，冻结产物里就没有那个模块，表现是 `probe_asset`
# 一调就 ModuleNotFoundError、「示例项目里一个面板都没扫到」，而源码模式一切正常（2026-09-22 #476 的
# macOS / Windows 三条冒烟腿）。清单从契约层自己的 `_IMPL_MODULES` 取，**不在这里抄第二份**：U10 删旧
# 后端 / 换默认时它自动跟着变（今天只剩 rendercore/facade）；
# tests/test_runtime_build.py::test_spec_ships_every_backend_the_contract_layer_can_select 看护。
sys.path.insert(0, str(ROOT / "src"))
from tavotto import pdfbackend as _pdfbackend  # noqa: E402

BACKEND_IMPLS = sorted(_pdfbackend._IMPL_MODULES.values())

# **运行时要读自己源码的模块连 `.py` 一起收**（1.0 beta 实测）：数据出图生成的公共模块是几个引擎模块里函数的
# 源码原文（`ai_data_template._runtime_source` 用 `inspect.getsource`）。PyInstaller 默认只把字节码编进 PYZ，
# 冻结产物里 getsource 报 `OSError: could not get source code`，「从数据到图」打开任何表都失败，而源码树 / wheel /
# CI 后端测试里 `.py` 都在，永远测不出来。`pyz+py` = 字节码照旧进 PYZ，`.py` 原文另放到 `_internal/tavotto/...`，
# getsource 读到的与源码树逐字节相同（公共模块按内容寻址，文件名不变）。名单是 `RUNTIME_SOURCE_MODULES`，
# 照字面读（不 import 那个模块，免得把它的依赖拉进构建进程）；`tests/test_frozen_runtime_source.py` 看护；
# 产物上 `scripts/smoke_app.py` 真调一次 `/api/ai/data-figure/propose` 并取一张缩略图。
import ast  # noqa: E402

_tpl_assign = next(
    node for node in ast.parse((PKG / "engine" / "ai_data_template.py").read_text(encoding="utf-8")).body
    if isinstance(node, ast.Assign)
    and any(isinstance(t, ast.Name) and t.id == "RUNTIME_SOURCE_MODULES" for t in node.targets)
)
RUNTIME_SOURCE_MODULES = tuple(ast.literal_eval(_tpl_assign.value))
if not RUNTIME_SOURCE_MODULES:
    raise SystemExit("ai_data_template.RUNTIME_SOURCE_MODULES 是空的——数据出图的公共模块在冻结产物里会拿不到源码")
print(f"[tavotto.spec] 连 .py 原文一起收的模块（运行时读源码）: {', '.join(RUNTIME_SOURCE_MODULES)}")
print(f"[tavotto.spec] 后端实现模块（hiddenimports）: {', '.join(BACKEND_IMPLS)}")

# RenderCore 的原生闭包（U10，ADR 0072）：PDFium 的共享库住在 pypdfium2_raw 的包目录里（不是
# Python 扩展，PyInstaller 的依赖分析看不见它），pikepdf 的 qpdf 库同理——两者都要显式收。
# 少了前者的表现是 render child 起来就 `render_child_died`（找不到 libpdfium），少了后者是
# 导出时 ImportError。配方与 scripts/dev/u07_freeze_child.py 的 --collect-binaries / --collect-all
# 同一份（那份在四个平台上验过 child 自起、真渲染）。
from PyInstaller.utils.hooks import collect_all, collect_dynamic_libs  # noqa: E402

binaries += collect_dynamic_libs("pypdfium2_raw")
_pk_datas, _pk_binaries, _pk_hidden = collect_all("pikepdf")
datas += _pk_datas
binaries += _pk_binaries
_pdfium_libs = [b for b in binaries if "pdfium" in os.path.basename(b[0]).lower()]
if not _pdfium_libs:
    raise SystemExit(
        "pypdfium2_raw 里没找到 PDFium 共享库——打包环境里没装 pypdfium2？"
        "（pip install -r requirements.txt）")
print(f"[tavotto.spec] PDFium: {[os.path.basename(b[0]) for b in _pdfium_libs]}；"
      f"pikepdf 收进 {len(_pk_binaries)} 个二进制")

# 出站 HTTPS 的平台原生证书校验（engine/tlstrust.py）：truststore 在 tlstrust 里**延后** import，静态分析
# 看不见这条边——漏了的表现是冻结产物里 tlstrust 退回 OpenSSL 默认信任库（日志一条 WARNING），干净 Windows
# 上缺 ISRG Root X1 时私有 Python 下载以 `private_python_tls` 失败，而源码模式一切正常（2026-09-28 实测的
# 就是这个形状）。整包子模块点名收进（`_windows` / `_macos` / `_openssl` 按平台条件 import）；打包环境里
# 没装它就在这里失败，不留到用户机器上。
from PyInstaller.utils.hooks import collect_submodules, copy_metadata  # noqa: E402

TRUSTSTORE_MODULES = collect_submodules("truststore")
if "truststore" not in TRUSTSTORE_MODULES:
    raise SystemExit(
        "打包环境里没有 truststore（pip install -r requirements.txt）——冻结产物会退回 OpenSSL 默认信任库，"
        "干净 Windows 上私有 Python 下载会因缺根证书失败")
print(f"[tavotto.spec] truststore 子模块: {', '.join(TRUSTSTORE_MODULES)}")

# 远程期刊目录索引的 Ed25519 验签（engine/journalremote.py，用户 2026-11-05 拍板用成熟库、不手写加密；PyNaCl 1.6.2，
# 不用 cryptography：Intel Mac 轮子与告警，见 pyproject）：同样在函数里**延后** import；PyNaCl 是 cffi 绑定 libsodium 的
# 原生轮子（`nacl._sodium` 扩展），静态分析看不到函数内的 import。这里把 `nacl` 整包子模块（含 `nacl.bindings`、
# `nacl.signing`、`nacl.exceptions`）与 `nacl._sodium` 扩展点名收进，打包环境里没装它就在这里失败——漏了的表现是冻结产物里
# 验签一律失败、远程目录永远退回内置种子，而源码模式一切正常。
# `_sodium` 是 CFFI 扩展，它从原生代码动态导入顶层 `_cffi_backend`，
# collect_submodules("nacl") 不会收这个包外依赖。缺了它同样让 VerifyKey 导入失败。
import _cffi_backend  # noqa: E402, F401 — 构建环境缺依赖时立即失败

NACL_MODULES = [
    "_cffi_backend",
    "nacl",
    "nacl._sodium",
    *collect_submodules("nacl"),
]
NACL_MODULES = sorted(set(NACL_MODULES))
if not {"nacl.signing", "nacl.bindings", "nacl.exceptions"} <= set(NACL_MODULES):
    raise SystemExit(
        "打包环境里没有 pynacl（pip install -r requirements.txt）——冻结产物的远程期刊目录验签会一律失败，"
        "期刊目录永远停在内置种子"
    )
print(f"[tavotto.spec] nacl 子模块: {len(NACL_MODULES)} 个")

# Sign in with ChatGPT 的 ID 令牌 RS256 验签（engine/siwc_login.py，ADR 0209，pycryptodomex）：同样在函数里**延后** import，
# 静态分析看不到。`Cryptodome` 的算法实现是包内的 `_raw_*` 原生库（按路径用 ctypes / cffi 加载），`collect_all` 把子模块、原生库、数据文件一起收进；
# 漏了的表现是冻结产物里「Continue with ChatGPT」一律登录失败（verify_unavailable），源码模式一切正常。
_cd_datas, _cd_binaries, _cd_hidden = collect_all("Cryptodome")
datas += _cd_datas
binaries += _cd_binaries
CRYPTODOME_MODULES = sorted(set(_cd_hidden) | set(collect_submodules("Cryptodome")))
if not {"Cryptodome.Signature.pkcs1_15", "Cryptodome.PublicKey.RSA", "Cryptodome.Hash.SHA256"} <= set(CRYPTODOME_MODULES):
    raise SystemExit(
        "打包环境里没有 pycryptodomex（pip install -r requirements.txt）——冻结产物的 ChatGPT 登录会一律验签失败"
    )
print(f"[tavotto.spec] Cryptodome 子模块: {len(CRYPTODOME_MODULES)} 个")
# Agent 改画布矢量对象的几何内核（engine/vecops.py，ADR 0212 第 3 期，维护者 2026-11-25 拍板）：wasmtime 在函数里**延后** import；
# 它的 Python 包靠 ctypes 按 `Path(__file__).parent / "<平台>-<架构>" / "_libwasmtime.*"` 加载自带的原生库（macOS `.dylib`、
# Linux `.so`、Windows `_wasmtime.dll`，各约 20 MB），那不是 Python 扩展，静态分析既看不到函数内的 import、也不会收这个库。
# `collect_dynamic_libs` 按相对包目录的路径把它收进 `wasmtime/<平台>-<架构>/`（与 `_ffi.py` 的相对路径一致）；整包子模块点名收进 hiddenimports。
# 漏了的表现：冻结产物里内核不可用（`kernel_unavailable`），而源码模式一切正常。打包环境里没装就在这里失败。
# 内核的字节 vecops.wasm 不用在这里另收：前端构建把它放进 `src/tavotto/web/assets/vecops-*.wasm`，随上面 `PKG / "web"` 那条 datas 进包。
WASMTIME_MODULES = collect_submodules("wasmtime")
_wasmtime_libs = collect_dynamic_libs("wasmtime")
if "wasmtime" not in WASMTIME_MODULES or not _wasmtime_libs:
    raise SystemExit(
        "打包环境里没有 wasmtime 或没找到它的原生库（pip install -r requirements.txt）——冻结产物的矢量几何内核会不可用"
    )
binaries += _wasmtime_libs
# 许可证原文（Apache-2.0 WITH LLVM-exception）随原生库一起进安装包：dist-info 里的 `licenses/LICENSE`
datas += copy_metadata("wasmtime")
print(f"[tavotto.spec] wasmtime: {len(WASMTIME_MODULES)} 个子模块，原生库 {[os.path.basename(b[0]) for b in _wasmtime_libs]}")

# 「接入 AI 编辑器」（用户 2026-10-27）：`tavotto-cli mcp` 在进程内跑插件那一份 MCP 服务端（engine/mcpserve.py），
# 宿主配置写这条命令，只装桌面版的用户不必再装 Python。服务端包在 `codex-plugin/mcp/tavotto_mcp/`（不在 src/ 下，
# wheel 也不带它）；mcpserve 只在运行时按名字 import 它，静态分析看不见这条边——整包子模块点名收进 PYZ，
# 没收到就在这里失败。tests/test_desktop_mcp_serve.py 看护。
sys.path.insert(0, str(ROOT / "codex-plugin" / "mcp"))
MCP_SERVER_MODULES = collect_submodules("tavotto_mcp")
if "tavotto_mcp.server" not in MCP_SERVER_MODULES:
    raise SystemExit("codex-plugin/mcp/tavotto_mcp 没被收进来——`tavotto-cli mcp` 会报 mcp_server_not_bundled")
print(f"[tavotto.spec] MCP 服务端子模块: {', '.join(MCP_SERVER_MODULES)}")


# 插件桥按名字取的「可选引擎模块」（`tavotto_mcp/bridge.py` 的 `OPTIONAL_ENGINE_MODULES`，经 `importlib.import_module`）：
# 静态分析看不见这条边，没有别处静态 import 的就不会进 PYZ——1.0.0 演练包里 `vectoredit` 就是这么漏的，桌面版
# 「接入 AI 编辑器」里 Agent 改已有矢量对象整组用不了（#2247）。名单**从桥里那张表读**（AST，不 import 桥），不在这里抄第二份。
def _optional_engine_modules() -> list[str]:
    import ast as _ast

    tree = _ast.parse((ROOT / "codex-plugin" / "mcp" / "tavotto_mcp" / "bridge.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, _ast.Assign) and any(
            getattr(t, "id", None) == "OPTIONAL_ENGINE_MODULES" for t in node.targets
        ):
            return [f"tavotto.engine.{e.value}" for e in node.value.elts]
    raise SystemExit("tavotto_mcp/bridge.py 里找不到 OPTIONAL_ENGINE_MODULES——可选引擎模块会漏进不了冻结包")


OPTIONAL_ENGINE_HIDDEN = _optional_engine_modules()
print(f"[tavotto.spec] 可选引擎模块（hiddenimports）: {', '.join(OPTIONAL_ENGINE_HIDDEN)}")

# 画布（MCP App UI，`codex-plugin/mcp/widget/canvas.html`）：服务端按 `tavotto_mcp/widget.py` 的默认路径
# `<tavotto_mcp 的上一级>/widget/canvas.html` 找它，冻结后那一级就是 _MEIPASS，所以落点是 `widget/`。它是构建物、
# **不进版本库**（ADR 0043：进库会让每个改 web/src 的 PR 都带一份、并行 PR 必撞），这里只收打包前现建的那一份，
# 而且必须与本次源码一致——缺了或过期就拒绝打包（与字体同一种拦法；先跑 python scripts/build_mcp_widget.py）。
# 漏了的表现是桌面版 `tavotto-cli mcp` 体检报「canvas widget file is missing」（Windows Lab，v0.19.0）。
from build_mcp_widget import OUT as MCP_WIDGET  # noqa: E402
from build_mcp_widget import current_fingerprint, source_fingerprint  # noqa: E402

if not MCP_WIDGET.is_file() or current_fingerprint(MCP_WIDGET) != source_fingerprint():
    raise SystemExit(
        f"画布产物缺失或与源码不一致：{MCP_WIDGET}（先跑 python scripts/build_mcp_widget.py）")
datas.append((str(MCP_WIDGET), "widget"))

# 技能（`codex-plugin/skills/tavotto-figure`）：`tavotto hosts connect` 把它复制进各 AI 编辑器的技能目录
# （engine/hostskills.py，冻结后从 _MEIPASS/skills/tavotto-figure 读），MCP 工具 tavotto_guide 也读它。整棵收进
# `skills/tavotto-figure`；缺了就拒绝打包（与字体、画布同一种拦法）——漏了的表现是接入后宿主没有技能、guide 报
# guide_unavailable。
SKILL_SRC = ROOT / "codex-plugin" / "skills" / "tavotto-figure"
if not (SKILL_SRC / "SKILL.md").is_file():
    raise SystemExit(f"技能目录缺失：{SKILL_SRC / 'SKILL.md'}")
for _skill_file in sorted(p for p in SKILL_SRC.rglob("*") if p.is_file() and "__pycache__" not in p.parts):
    datas.append((str(_skill_file), str(Path("skills") / "tavotto-figure" / _skill_file.parent.relative_to(SKILL_SRC))))

# **构建种类标记**（`engine/buildchannel.py`）：生成顶层模块 `_tavotto_build_channel` 编进 PYZ（不是 `_internal/` 下的散文件——
# Windows 按用户安装时那里用户可写）。缺省 = release；只有 CI 的 e2e 产物经 `TAVOTTO_BUILD_CHANNEL=acceptance` 声明验收种类，
# 正式发行链（`scripts/build_desktop.py`）拒绝它。冻结产物里标记缺失仍按发行处理（fail closed）。
from build_channel import prepare as _prepare_build_channel  # noqa: E402

BUILD_CHANNEL_DIR, BUILD_CHANNEL = _prepare_build_channel(ROOT / "build")
print(f"[tavotto.spec] 构建种类标记: {BUILD_CHANNEL}")

# 产品通道（ADR 0234）：应用名与标识按它派生。sidecar 的可执行文件名跟着应用名（src-tauri/src/sidecar.rs 同源），
# 目录名 dist/Tavotto 两版相同
from build_channel import resolve_product_channel as _resolve_product_channel  # noqa: E402

from tavotto.engine import brand as _brand  # noqa: E402

PRODUCT_CHANNEL = _resolve_product_channel()
APP_NAME = _brand.display_name(PRODUCT_CHANNEL)

a = Analysis(
    [str(ROOT / "packaging" / "entry.py")],
    pathex=[str(ROOT / "src"), str(ROOT / "codex-plugin" / "mcp"), str(BUILD_CHANNEL_DIR)],
    binaries=binaries,
    datas=datas,
    hiddenimports=[
        # Flask 的这几个依赖是运行时按名字取的，静态分析看不见
        "jinja2", "markupsafe", "itsdangerous", "click", "werkzeug",
        # `tavotto-cli skill-script`（engine/hostskills.run_script_cli）在进程内 runpy 跑技能脚本，脚本只用这几个标准库
        "runpy", "platform", "urllib.request", "urllib.error",
        # render child 在冻结产物里由同一个 exe 以 `--render-child` 自起（packaging/entry.py 分派），
        # child_main 里才 import pypdfium2——入口没有静态 import 它，点名收进 PYZ
        "tavotto.rendercore.renderchild", "tavotto.rendercore.renderhost", "pypdfium2",
        # 契约层按名字装载的后端实现（见上；清单取自 _IMPL_MODULES，不手写）
        *BACKEND_IMPLS,
        *_pk_hidden,
        # 平台原生证书校验（见上；tlstrust 延后 import）
        *TRUSTSTORE_MODULES,
        # 远程期刊目录索引验签（见上；journalremote 延后 import）
        *NACL_MODULES,
        # ChatGPT 登录的 ID 令牌验签（见上；siwc_login 延后 import）
        *CRYPTODOME_MODULES,
        # 矢量几何内核（见上；engine/vecops 延后 import）
        *WASMTIME_MODULES,
        # v2 期刊事实客户端经 MCP 可选 import 动态加载，冻结分析看不到。
        "tavotto.engine.journalfacts_remote", "tavotto.engine.journalfacts_contract",
        # `tavotto-cli mcp` 的服务端（见上；mcpserve 运行时才 import）
        *MCP_SERVER_MODULES,
        # 插件桥按名字取的可选引擎模块（见上；名单取自 bridge.OPTIONAL_ENGINE_MODULES）
        *OPTIONAL_ENGINE_HIDDEN,
        # 计算图表的子进程适配层（ADR 0182）：`app.py` 只在函数体里
        # `from .engine import chartprocess`（顶层没有任何 chart import），PyInstaller 的
        # 静态分析在这里断链，冻结产物里就缺 `chartprocess` 及其顶层 import 的 `chartwire`
        # ——表现是 `/api/svg/chart/*` 一调就 `cannot import name 'chartwire'`，源码模式正常。
        # 点名收 `chartprocess`，`chartwire` 随它的模块级 import 一起进。
        "tavotto.engine.chartprocess", "tavotto.engine.chartwire",
        "tavotto.engine.chartprofile",
        # 构建种类标记（见上；生成模块，没有任何静态 import 指向它）
        "_tavotto_build_channel",
    ],
    hookspath=[],
    # 第一个执行（自定义钩子先于 PyInstaller 自带的）：Windows 上未处理的异常不弹英文报错框，写日志后直接退出（TVD-MHQJ）
    runtime_hooks=[str(ROOT / "packaging" / "rthooks" / "pyi_rth_tavotto_no_crash_dialog.py")],
    # 科学栈刻意排除（见文件头说明 2）：主进程不需要，打包机上装了也不要进包。
    # 内置 runtime 里的那一套在 Analysis 之后以 DATA 加入，与这里互不影响。**PIL 不在这张表上**（U10 起）：
    # Pillow 是 RenderCore 的直接依赖（rasterio 解码位图素材、pikepdf 的硬依赖，ADR 0066），
    # 排除它的表现是导出位图面板时 ImportError——源码树上永远复现不了。
    excludes=["matplotlib", "numpy", "scipy", "pandas", "tkinter",
              "pytest", "setuptools", "pip", "pymupdf", "fitz"],
    noarchive=False,
    # 运行时读自己源码的模块：字节码进 PYZ，`.py` 原文也收（见上 RUNTIME_SOURCE_MODULES）
    module_collection_mode={name: "pyz+py" for name in RUNTIME_SOURCE_MODULES},
)
if _RUNTIME_AFTER_ANALYSIS is not None:
    # 编译实际随包的引擎源码，缓存只在本次构建的 workpath 里生成，不进入 runtime。
    a.datas += engine_bytecode(
        interpreter(_RUNTIME_AFTER_ANALYSIS, _info), Path(workpath) / "engine-cache", a.datas,
    )
    a.datas += Tree(str(_RUNTIME_AFTER_ANALYSIS), prefix="runtime")  # noqa: F821 — spec 作用域里的 PyInstaller 内置

# 构建期闸门：来源在 runtime 下的 TOC 条目只许以 DATA 原样落进 runtime/——被依赖分析复制到 `_internal/`
# 顶层的副本、被改判成 BINARY（会被改写）的条目都在这里拦下（文件头说明 3）。打包后
# build_desktop.py / CI 再用 diff_collected_runtime() 逐字节核对 runtime/ 这棵树本身。
_runtime_toc_bad = runtime_toc_problems([*a.binaries, *a.datas], RUNTIME)
if _runtime_toc_bad:
    raise SystemExit(
        f"[tavotto.spec] 内置 runtime 没有原样进包（{len(_runtime_toc_bad)} 处），例如：\n  "
        + "\n  ".join(_runtime_toc_bad[:10])
    )

# 构建期闸门（#1051）：顶层的 libcrypto / libssl 必须与 `_ssl.pyd` 同源，否则宁可这里就失败，
# 不要打出一个一启动就 `DLL load failed while importing _ssl` 的包（只在 Windows 上存在这种同名 DLL 竞争）。
if sys.platform == "win32":
    from frozen_ssl_gate import assert_ssl_dlls_consistent  # noqa: E402

    assert_ssl_dlls_consistent([*a.binaries, *a.datas])

pyz = PYZ(a.pure)

ICON = str(ROOT / "assets" / "icon" / ("beta" if PRODUCT_CHANNEL == _brand.CHANNEL_BETA else "") /
           ("icon.icns" if sys.platform == "darwin" else "icon.ico"))

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,                      # UPX 压缩会让 Windows Defender 误报
    console=False,                  # 双击不弹黑窗；日志走数据目录里的 app.log
    icon=ICON,
)

# console 版命令行（见文件头说明 4）。名字**必须**与
# engine/locate.CLI_NAME 一致：安装清单和已知安装位置两条发现链找的都是它。
cli = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="tavotto-cli",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,                   # 这一行就是它存在的全部理由
    icon=ICON,
)

coll = COLLECT(
    exe,
    cli,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="Tavotto",
)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name=f"{APP_NAME}.app",
        icon=ICON,
        bundle_identifier=_brand.desktop_bundle_id(PRODUCT_CHANNEL),
        info_plist={
            "CFBundleName": APP_NAME,
            "CFBundleDisplayName": APP_NAME,
            "CFBundleShortVersionString": __import__(
                "runpy").run_path(str(PKG / "__init__.py"))["__version__"],
            "CFBundleVersion": __import__(
                "runpy").run_path(str(PKG / "__init__.py"))["__version__"],
            "NSHighResolutionCapable": True,
            # 纯本地工具，不需要任何隐私权限；显式声明避免系统弹无谓的授权框
            "LSApplicationCategoryType": "public.app-category.productivity",
        },
    )
