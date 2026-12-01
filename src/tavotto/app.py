#!/usr/bin/env python3
"""
Tavotto — 论文多面板图可视化排版工具

扫描 figures 目录中的 PDF（矢量）与 PNG/JPG 面板，在浏览器画布上自由
拖拽 / 缩放 / 对齐 / 加标注，最终导出出版级 PNG（可选 DPI）和真矢量 PDF。

用法:
    tavotto [--figures 图目录] [--port 5089]      # 装成包后
    ./run.sh [同上]                                # 源码树
"""

from __future__ import annotations

import argparse
import contextlib
import contextvars
import dataclasses
import errno
import functools
import hashlib
import io
import json
import logging
import lzma
import math
import os
import queue
import re
import secrets
import shutil
import socket
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
from contextlib import contextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path
from types import SimpleNamespace

from flask import (
    Flask,
    Response,
    abort,
    g,
    has_request_context,
    jsonify,
    request,
    send_file,
    send_from_directory,
)
from flask.json.provider import DefaultJSONProvider
from werkzeug.exceptions import HTTPException, NotFound
from werkzeug.formparser import FormDataParser

from . import pdfbackend, richtext, tiffprobe
from .engine import (
    ai_attachments as engine_ai_attachments,
    ai_bridge as engine_ai,
    ai_catalog as engine_ai_catalog,
    ai_connections as engine_ai_connections,
    ai_convert as engine_ai_convert,
    ai_data_aichoice as engine_ai_data_aichoice,
    ai_data_figure as engine_ai_data_figure,
    ai_data_gate as engine_ai_data_gate,
    ai_data_overview as engine_ai_data_overview,
    ai_data_prepare as engine_ai_data_prepare,
    ai_data_prepare_session as engine_ai_data_prepare_session,
    ai_data_progress as engine_ai_data_progress,
    ai_data_propose as engine_ai_data_propose,
    ai_data_roles as engine_ai_data_roles,
    ai_data_task as engine_ai_data_task,
    ai_figure_edit as engine_ai_figure_edit,
    ai_history as engine_ai_history,
    ai_oauth as engine_ai_oauth,
    ai_providers as engine_ai_providers,
    ai_tasks as engine_ai_tasks,
    artifactcontext as engine_artifactcontext,
    artifactinspect as engine_artifactinspect,
    assetimport as engine_assetimport,
    atomicio as engine_atomicio,
    bakedbaseline as engine_baked,
    bootstrap as engine_bootstrap,
    brand as engine_brand,
    capabilities as engine_capabilities,
    changeplan as engine_changeplan,
    cli as engine_cli,
    config as engine_config,
    contactinbox as engine_contactinbox,
    contactsend as engine_contactsend,
    convertdeps as engine_convertdeps,
    convertwrite as engine_convertwrite,
    databinding as engine_databinding,
    depplan as engine_depplan,
    deprepair as engine_deprepair,
    desktopproc as engine_desktopproc,
    diagdetail as engine_diagdetail,
    diagexternal as engine_diagexternal,
    diagnostics as engine_diagnostics,
    diagnostics_frontend as engine_diagnostics_frontend,
    diagsend as engine_diagsend,
    discover as engine_discover,
    doclock as engine_doclock,
    documentformat as engine_documentformat,
    documents as engine_documents,
    enginesession as engine_enginesession,
    entryfresh as engine_entryfresh,
    envadvice as engine_envadvice,
    envdiag as engine_envdiag,
    envlease as engine_envlease,
    epsfile as engine_epsfile,
    epsoverlay as engine_epsoverlay,
    execspec as engine_execspec,
    exectrace as engine_exectrace,
    exectrace_diag as engine_exectrace_diag,
    executionfact as engine_executionfact,
    exportjob as engine_exportjob,
    exportreq as engine_exportreq,
    exportroute as engine_exportroute,
    exporttelemetry as engine_exporttelemetry,
    figcapture as engine_figcapture,
    figuregroup as engine_figuregroup,
    fixsession as engine_fixsession,
    folderrepair as engine_folderrepair,
    foreignoutputs as engine_foreignoutputs,
    foreignsource as engine_foreignsource,
    handoff as engine_handoff,
    handoffreceipt as engine_handoffreceipt,
    inputbroker as engine_inputbroker,
    inputcopy as engine_inputcopy,
    inputremap as engine_inputremap,
    inputtranscript as engine_inputtranscript,
    journalfacts_fold as engine_journalfacts_fold,
    journalfacts_remote as engine_journalfacts_remote,
    journalremote as engine_journalremote,
    launchctx as engine_launchctx,
    launcher as engine_launcher,
    layoutannotate as engine_layoutannotate,
    layoutdir as engine_layoutdir,
    layoutsession as engine_layoutsession,
    license as engine_license,
    locate as engine_locate,
    logsafe as engine_logsafe,
    managedenv as engine_managedenv,
    mathtypeset as engine_mathtypeset,
    msixmigrate as engine_msixmigrate,
    nativehandoff as engine_nativehandoff,
    nativeperm as engine_nativeperm,
    nativesession as engine_nativesession,
    notebookscript as engine_notebookscript,
    originalspec as engine_originalspec,
    originrecord as engine_originrecord,
    patchspec as engine_patchspec,
    pathignore as engine_pathignore,
    perfprobe as engine_perfprobe,
    pool as engine_pool,
    preparation as engine_preparation,
    prepsession as engine_prepsession,
    prewarm as engine_prewarm,
    probe as engine_probe,
    profilestore as engine_profilestore,
    proinstall as engine_proinstall,
    project_refresh as engine_refresh,
    project_watch as engine_watch,
    projectcopy as engine_projectcopy,
    projectenv as engine_projectenv,
    projecthistory as engine_projecthistory,
    projectmigrate as engine_projectmigrate,
    projscan as engine_projscan,
    quicklayout as engine_quicklayout,
    rasterhint as engine_rasterhint,
    rasterkind as engine_rasterkind,
    readiness as engine_readiness,
    receipt as engine_receipt,
    registry as engine_registry,
    reinstall_marker as engine_reinstall_marker,
    reviewinbox as engine_reviewinbox,
    reviewshare as engine_reviewshare,
    runcodes as engine_runcodes,
    runconfig as engine_runconfig,
    runtime as engine_runtime,
    runtimeasset as engine_runtimeasset,
    scriptadjust as engine_scriptadjust,
    scriptanswers as engine_scriptanswers,
    scriptargs as engine_scriptargs,
    scriptbackup as engine_scriptbackup,
    scriptedit as engine_scriptedit,
    scriptlock as engine_scriptlock,
    scriptrelink as engine_scriptrelink,
    session_client as engine_session_client,
    shadowscript as engine_shadowscript,
    siwc_login as engine_siwc_login,
    sourcelang as engine_sourcelang,
    specfix as engine_specfix,
    startupphase as engine_startupphase,
    submissioncheck as engine_submissioncheck,
    svgexecution as engine_svgexecution,
    taskdiag as engine_taskdiag,
    telemetry as engine_telemetry,
    texdiag as engine_texdiag,
    tutorial as engine_tutorial,
    updater as engine_updater,
    vectormeasure as engine_vectormeasure,
    vectorplan as engine_vectorplan,
    versionstore as engine_versionstore,
    workdir as engine_workdir,
    writetripwire as engine_writetripwire,
)

PKG_ROOT = Path(__file__).resolve().parent  # 只读：包自带资源（前端构建产物）
DATA_ROOT = engine_config.data_dir()  # 可写：运行时产物（装成包后 site-packages 不可写）

# 素材边界的**唯一出处**在 `engine/project_refresh.py`：列给用户的素材
# （`/api/panels`）与"素材变了没有"（统一刷新的 inventory）必须是同一把尺。
# 这里只是别名，别在本文件里另写一份集合。
EXCLUDE_DIRS = engine_refresh.EXCLUDE_DIRS
PDF_EXT = engine_refresh.PDF_EXT
SVG_EXT = engine_refresh.SVG_EXT
IMG_EXT = engine_refresh.IMG_EXT
TIFF_EXT = engine_refresh.TIFF_EXT
#: 写回重写的产物格式（顺序即写的顺序：PDF 在前，PNG 由它的同一次重放出）
WRITE_BACK_EXT = (".pdf", ".png")

MM_PER_PT = 25.4 / 72.0
RENDER_BUCKETS = [200, 400, 800, 1600, 3200]

app = Flask(__name__, static_folder=None)


class _StrictJSONProvider(DefaultJSONProvider):
    """响应侧的非有限数闸 —— 这道闸的**第三个**边界。

    另外两个：写盘走 `atomicio.dumps_json(allow_nan=False)`，读盘走
    `documents.loads_document()` 的 `parse_constant`。少了这一个，前两个合起来
    仍然漏：`GET /api/versions/<id>/<vid>` 与 `POST /api/package/open` 交给浏览器
    的不是磁盘上那份字节，而是**这里重新序列化出来的响应**，而 Flask 默认
    `allow_nan=True`——实测 `jsonify({"x": float("inf")})` 回的是
    `{"x":Infinity}`，浏览器 `JSON.parse` 当场拒收。

    于是「后端读得动、浏览器读不动」这件事有两条来路：磁盘上写着 `NaN`
    字面量（读侧闸管这条），以及磁盘上是合法的 `1e400`、Python 把它读成
    `inf`、再由这里写回一个非法字面量（这条只有这里管得到）。

    失败方式是 `ValueError` → `_unhandled` → 500 `internal_error`。**这是有意的**：
    发一个响亮的 500，好过发一份接收方解析不了、而它自己不知道为什么的响应。
    """

    def dumps(self, obj, **kwargs):
        kwargs.setdefault("allow_nan", False)
        return super().dumps(obj, **kwargs)


app.json = _StrictJSONProvider(app)

# 会话认证钩子（浏览器与桌面模式共用，见 security.py / ADR 0008）必须在
# 首个请求前注册；测试的 test_client 与 --insecure-no-auth 下全部旁路
from . import (  # noqa: E402 —— 必须在 app 实例创建之后
    desktop as desktop_mode,
    launchhint,
    localserver,
    security,  # 需要 app 实例存在后立即挂钩
)

security.install(app)

# 打开着的项目：id → ProjectCtx。**一个进程可以同时端着多个项目**——
# 不同浏览器标签页各开各的图库（标签页把自己的 pj 带在请求上，见
# `_request_ctx`）。没有任何项目时前端显示 Project Picker。
# 不再内置任何默认路径——项目由 --figures、最近项目或 Picker 决定。
PROJECTS: dict[str, "ProjectCtx"] = {}
_OPENING_PROJECTS: dict[str, tuple["ProjectCtx", threading.Event]] = {}
DEFAULT_PROJECT: str | None = None  # 不带 pj 的请求落到这里
_PROJECT_LOCK = threading.Lock()
_TUTORIAL_LOCK = threading.RLock()
CACHE_DIR = DATA_ROOT / "cache"
EXPORT_DIR = DATA_ROOT / "exports"
LAYOUT_DIR = DATA_ROOT / "layouts"
# 前端构建产物：装成包后随 wheel 落在 tavotto/web/；源码树里还没打包，
# 回退到仓库的 web/dist（pnpm build 的默认输出），否则开发态首页 404。
WEB_DIST = PKG_ROOT / "web"
if not WEB_DIST.is_dir():
    WEB_DIST = PKG_ROOT.parent.parent / "web" / "dist"
# 「更新原图」时烙进文件的 override 基线：**每个项目一份**（文件名 = 项目 id）。
# 曾经是一个全局文件、按 stem 索引——两个图库里都有的 Fig1 会互相覆盖基线，
# 新拖入的面板于是继承了另一个项目的 override（写回时直接把别人的改动烙进图）。
BAKED_DIR = DATA_ROOT / "baked_overrides"
BAKED_PATH = DATA_ROOT / "baked_overrides.json"  # 旧全局文件：只读迁移源，不再写
# 读-改-写与「旧文件迁移」都持它。可重入：append_baked 持锁后还会调 load_baked。
_BAKED_LOCK = threading.RLock()

LOG = logging.getLogger("tavotto")

# ---- 缓存增长治理（三处无限增长点各给上限） --------------------------------
RENDER_CACHE_MAX_BYTES = 500 * 1024 * 1024  # cache/*.png 渲染缓存总预算
BACKUP_KEEP = 20  # 「更新原图」备份保留份数


#: 路径里带助手请求 id 的路由（`/api/ai/requests/<request_id>`、`/api/ai/drafts/pending/<rid>[/accept]`）。
#: werkzeug 的访问日志（`WSGIRequestHandler.log_request`）把原始请求行作为参数交给 `werkzeug` logger，
#: 不经过 Flask 的路由——这里在写入 stderr / app.log 之前把 id 换成占位，「请求 id 不进日志」对访问日志同样成立
_AI_RID_PATH_RE = re.compile(r"(/api/ai/(?:requests|drafts/pending)/)[^/?#\s\"]+")


class _RedactAiRequestIds(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if record.name == "werkzeug" and isinstance(record.args, tuple):
            record.args = tuple(
                _AI_RID_PATH_RE.sub(r"\1<rid>", a) if isinstance(a, str) else a for a in record.args
            )
        return True


def setup_logging() -> None:
    """stderr + cache/app.log（1MB×3 轮转）。重复调用无副作用。"""
    root = logging.getLogger()
    if any(isinstance(h, RotatingFileHandler) for h in root.handlers):
        return
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    stream = logging.StreamHandler()
    stream.setFormatter(fmt)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    file = RotatingFileHandler(
        CACHE_DIR / "app.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    file.setFormatter(fmt)
    # 诊断包的那份（REL-05）：同一批记录，模板原样、参数按类型换形——报错文字、脚本名、
    # 请求的查询串在写入那一刻就不进这个文件（engine/diagnostics.py `ExportLogFormatter`）。
    # cache/app.log 仍是完整的，留给用户自己看。
    export = RotatingFileHandler(
        CACHE_DIR / engine_diagnostics.EXPORT_LOG_NAME,
        maxBytes=1_000_000,
        backupCount=1,
        encoding="utf-8",
    )
    export.setFormatter(engine_diagnostics.ExportLogFormatter(route_of=_route_rule_of))
    redact = _RedactAiRequestIds()
    for h in (stream, file):
        h.addFilter(redact)
    root.setLevel(logging.INFO)
    root.addHandler(stream)
    root.addHandler(file)
    root.addHandler(export)


def _route_rule_of(method: str, path: str) -> str | None:
    """请求路径 → Flask 路由规则的字符串（`/api/native/sessions/<session_id>`），匹配不上 None。
    诊断用的访问日志只写规则，不写请求里的具体值（REL-05-B2）。"""
    try:
        rule, _args = app.url_map.bind("localhost").match(path, method=method, return_rule=True)
    except Exception:  # noqa: BLE001 — 404 / 405 / 重定向都按「不认识」处理
        return None
    return rule.rule


def prune_render_cache(max_bytes: int = RENDER_CACHE_MAX_BYTES) -> int:
    """渲染缓存按 mtime（≈生成时间）从旧到新删至预算内，返回删除数。"""
    try:
        files = sorted(CACHE_DIR.glob("*.png"), key=lambda p: p.stat().st_mtime)
        total = sum(p.stat().st_size for p in files)
    except OSError:
        return 0
    removed = 0
    for p in files:
        if total <= max_bytes:
            break
        try:
            size = p.stat().st_size
            p.unlink()
            total -= size
            removed += 1
        except OSError:
            continue
    if removed:
        LOG.info("渲染缓存清理: 删除 %d 个文件（预算 %dMB）", removed, max_bytes // (1024 * 1024))
    return removed


def prune_backups(root: Path, keep: int = BACKUP_KEEP) -> int:
    """original_backups 只保留最近 keep 个时间戳目录。"""
    if not root.is_dir():
        return 0
    dirs = sorted((p for p in root.iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime)
    for old in dirs[:-keep] if keep else dirs:
        shutil.rmtree(old, ignore_errors=True)
    return max(0, len(dirs) - keep)


def _baked_store() -> engine_baked.BakedBaselineStore:
    """写回基线的存储（实现在 `engine/bakedbaseline.py`）。

    **每次现建**而不是模块级单例：`BAKED_DIR` / `BAKED_PATH` 是测试会 monkeypatch 的
    模块变量（迁移期保留），锁则是模块级那一把——迁移与读-改-写共用同一把锁。
    """
    return engine_baked.BakedBaselineStore(BAKED_DIR, BAKED_PATH, lock=_BAKED_LOCK)


def _baked_path(ctx: "ProjectCtx") -> Path:
    """本项目基线文件的落点（`<BAKED_DIR>/<项目 id>.json`）。"""
    return _baked_store().path_for(ctx.id)


def _stem_known(ctx: "ProjectCtx"):
    """旧全局文件迁移时「哪些 stem 是本项目的」：注册表说了算。"""
    return lambda stem: ctx.registry.for_stem(stem) is not None


def load_baked(ctx: "ProjectCtx | None" = None) -> dict:
    """本项目的 {stem: {"versions": [{"ts", "patches"}...]}}；末位 = 当前基线。

    迁移期的薄包装：不传 ctx 就取默认项目。业务实现不知道「当前项目」，
    见 `engine/bakedbaseline.py`。
    """
    ctx = ctx if ctx is not None else current_ctx()
    return _baked_store().load(ctx.id, stem_known=_stem_known(ctx))


def append_baked(
    stem: str,
    patches: list,
    ctx: "ProjectCtx | None" = None,
    *,
    files: dict | None = None,
) -> None:
    """追加一版基线（`files` = 写回 commit 之后各目标文件的身份）。迁移期薄包装，同上。"""
    ctx = ctx if ctx is not None else current_ctx()
    _baked_store().append(ctx.id, stem, patches, stem_known=_stem_known(ctx), files=files)


# 三个纯判据与 sha1 只有 engine/bakedbaseline.py 一份实现；这里的名字是老调用方
# （scan_panels / 写回 / 测试）用的别名，不是第二份。
_baseline_version = engine_baked.baseline_version
_baseline_patches = engine_baked.baseline_patches
_baked_matches_file = engine_baked.baseline_matches_file


class NoProjectError(Exception):
    """当前没有打开的项目；API 层转成 409，前端据此显示 Project Picker。"""


class ProjectCtx:
    """一个打开着的项目：图库路径 + 它自己的脚本注册表。

    每个标签页可以指向不同的 ctx，所以注册表**不能**再是模块全局的——
    两个图库里同名的 Fig1.pdf 必须各自映射到各自的脚本。
    """

    def __init__(self, path: Path, pid: str, registry: engine_registry.Registry):
        self.path = path
        self.id = pid
        self.registry = registry
        # Last observed Figure receipts also revoke stale fallback if persisting
        # the project-owned generation marker fails (e.g. a read-only volume).
        self.svg_snapshot_receipts: dict[str, str] = {}
        self.svg_snapshot_native_sources: dict[str, tuple] = {}
        self.svg_executions = engine_svgexecution.Ledger()
        self.svg_execution_attempts: dict[str, dict] = {}

    def __repr__(self) -> str:  # 日志用
        return f"<Project {self.id} {self.path}>"


def _project_id(path: Path) -> str:
    """项目短 id：路径的稳定哈希。

    URL 参数（`?pj=`）与 `<img src>` 都要带上它，用完整路径既难看又会把
    用户的目录结构塞进浏览器历史；短 id 还天然对大小写/分隔符差异免疫。
    """
    # 归一化按**卷**判而不是按 os.name（macOS 的 APFS 同样大小写不敏感）：
    # 与 `pool._norm_dir()` 共用 `config.normalize_path_identity`，两边分头
    # 判断的话，一个认为是同一个项目、另一个认为是两个。
    key = engine_config.normalize_path_identity(path)
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


#: 后台工作线程显式绑定的项目。**只在 `bound_project()` 里被设过**。
_BOUND_CTX = threading.local()


@contextmanager
def bound_project(ctx: "ProjectCtx"):
    """把当前线程钉在某个项目上。

    后台线程（导出作业）没有请求上下文，而 `_request_ctx()` 的兜底是**默认
    项目**——同时开着两个项目时，为项目 B 起的导出会去项目 A 的目录里解析
    面板，出来的图是另一个图库的。兜底本身没错（watcher 与启动流程确实该落
    到默认项目），错的是让一个"知道自己在为谁干活"的线程去走兜底。
    """
    previous = getattr(_BOUND_CTX, "ctx", None)
    _BOUND_CTX.ctx = ctx
    try:
        yield ctx
    finally:
        _BOUND_CTX.ctx = previous


def _request_ctx() -> "ProjectCtx | None":
    """本次请求作用于哪个项目：显式绑定 > 显式 pj > 默认项目。

    pj 走查询参数或请求头两条路：`fetch` 统一加请求头，但 `<img src>` 和
    EventSource 加不了头，只能用查询参数——两条都认才不会有一半 API 串项目。
    """
    bound = getattr(_BOUND_CTX, "ctx", None)
    if bound is not None:
        return bound
    # 后台线程（watcher 回调、启动流程）没有请求上下文，落到默认项目
    pid = (
        (request.args.get("pj") or request.headers.get("X-Tavotto-Project") or "").strip()
        if has_request_context()
        else ""
    )
    if pid:
        ctx = PROJECTS.get(pid)
        if ctx is not None:
            return ctx
        # 指名了一个不存在的项目（后端重启 / 项目已关闭）：不能悄悄落到别的
        # 项目上——那会让标签页对着另一个图库继续编辑。
        raise NoProjectError()
    return PROJECTS.get(DEFAULT_PROJECT or "")


def current_ctx() -> ProjectCtx:
    ctx = _request_ctx()
    if ctx is None:
        raise NoProjectError()
    return ctx


def require_project() -> Path:
    return current_ctx().path


def current_registry() -> engine_registry.Registry:
    return current_ctx().registry


def safe_resolve(rel_id: str, *, require_file: bool = True) -> Path:
    """把面板 id（相对路径）解析回 figures 目录内的真实文件，禁止越权访问。

    TIFF 还要过支持范围（`tiffprobe.check`，issue #534）：缩略图、原文件、画布合成、原图导出、
    重渲染全都经这里取文件，所以范围之外的 TIFF 在**两个渲染后端之前**就被拦下，抛
    `tiffprobe.UnsupportedTiff`（HTTP 路上由 `_unsupported_tiff` 转成 422 + code，导出作业里
    由 `_resolve_panel_source` 转成作业的 code）——不交给后端去各出一张不同的错图。

    `require_file=False`：归档出处只核引用与存档，允许磁盘原件已被替换/删除；项目内包含与
    后缀校验照做，TIFF 只在文件确实存在时才探测。
    """
    root = require_project()
    p = (root / rel_id).resolve()
    if not p.is_relative_to(root.resolve()):
        abort(403)
    if require_file and not p.is_file():
        abort(404)
    if p.suffix.lower() not in PDF_EXT | IMG_EXT | SVG_EXT:
        abort(403)
    if p.suffix.lower() in TIFF_EXT and p.is_file():
        tiffprobe.check(p)
    return p


def _reconcile_registered_entry(script: str) -> bool:
    """跑这个脚本之前，登记的入口对照一次当前源码（TVD-CHR5）；过时就换成重判结果并重载注册表。

    **判据与改写只在 `engine/entryfresh`**；这里是 app 层唯一的接线：
    所有「用登记的 entry 去取 worker / 开准备会话」的入口（磁盘面板、runtime 素材、准备目标、AI 修复）都经它。
    判不出 / 写不了 = 当没有变化，维持原行为（运行期由 `script_entry_missing` 说话）。"""
    try:
        ctx = _request_ctx()
    except NoProjectError:
        return False  # 没有当前项目（指名的项目已关闭）：不纠偏，调用方的原行为不变
    if ctx is None:
        return False
    try:
        changed = engine_entryfresh.reconcile(ctx.path, script)
    except Exception:  # noqa: BLE001 —— 运行前的纠偏不许让请求失败
        return False
    if not changed:
        return False
    try:
        refresh_project(ctx, reason="registry", allow_static_merge=False)
    except engine_refresh.RefreshError:
        return False
    return True


def _resolve_runtime_asset(asset_id: str) -> dict | None:
    """`engine_runtimeasset.resolve` 在 app 层的唯一出处：解析到的脚本先过一次入口校验，纠正过就重新解析。"""
    info = engine_runtimeasset.resolve(asset_id, current_registry())
    if info is not None and _reconcile_registered_entry(str(info["script"])):
        info = engine_runtimeasset.resolve(asset_id, current_registry())
    return info


def _disk_panel_rel(rel: str) -> tuple[str, dict | None]:
    """磁盘素材文件（项目相对路径）→ `(stem, 注册表信息)`；注册表认不得它就是 `(文件名 stem, None)`。

    **「磁盘文件 → 图」在 app 层的唯一出处**（#1251）：判据是 `registry.for_artifact`——先看注册表登记的
    「哪个文件是哪张图写的」，查不到再退回文件名 stem。同一脚本里 `panel.png`（甲）与 `panel.pdf`（乙，
    stem 是 `panel-2`）时，打开 `panel.pdf` 得到的是乙。凡是主语为「磁盘上的这个文件」的解析都走这里，
    不再各自 `for_stem(path.stem)`；主语为 stem 的（runtime 素材、worker 返回的 stem）才直接 `for_stem`。
    """
    reg = current_registry()
    info = reg.for_artifact(rel)
    if info is not None and _reconcile_registered_entry(str(info["script"])):
        info = reg.for_artifact(rel)  # 登记的入口刚被纠正过：用重载后的这一条
    # stem 由 `artifact_stem` 给（CLI 的 `handoff.resolve_target` 用同一个函数，交接回执两边的键因此一致）
    return reg.artifact_stem(rel), info


def _export_figure_name(rel: object) -> str:
    """导出报错里给人看的**图名**（T-009）：磁盘文件 id → 注册表里这张图的显示名。

    报错原本只给 `id`（项目相对路径，如 `figures/fig1.pdf`），用户认的是图名。解析走 `artifact_stem` +
    `display_name`，与素材区的名字同一出处；没有项目上下文 / 注册表认不得时退回文件名 stem，空 id 给空串。
    只读注册表，不触发 `_disk_panel_rel` 里的入口纠正（报错路径上不该有副作用）。
    """
    key = str(rel or "").replace("\\", "/")
    if not key:
        return ""
    fallback = Path(key).stem or key
    try:
        reg = current_registry()
        return reg.display_name(reg.artifact_stem(key)) or fallback
    except Exception:  # noqa: BLE001 —— 起名失败不能盖住原来那条导出失败
        return fallback


def _name_export_failure(
    exc: engine_exportreq.ExportRequestError,
) -> engine_exportreq.ExportRequestError:
    """`export_render_failed` 补上 `name`（界面文案按图名说话；`id` 仍留着给前端定位那张图）。"""
    if exc.code == "export_render_failed" and "name" not in exc.params:
        exc.params = {
            **exc.params,
            "name": _export_figure_name(exc.params.get("figure") or exc.params.get("id")),
        }
    return exc


def _disk_panel(path: Path) -> tuple[str, dict | None]:
    """`_disk_panel_rel` 的 Path 版（`path` 是 `safe_resolve` 解出来的真实路径）。"""
    try:
        rel = path.relative_to(require_project().resolve()).as_posix()
    except ValueError:
        rel = path.name
    return _disk_panel_rel(rel)


# ---- 最近的后端请求记录（发送问题反馈的 detail-requests.json，ADR 0118 修订 2026-10-13）----
# 进程内定长环、不写盘。每条只有 方法 / Flask 路由**规则** / 状态码 / 耗时 / 错误码（失败响应 JSON 的 `code`），
# 不含请求体、查询串与实参。**任何异常都吞掉**——记录请求不许影响请求。
_DIAG_REQUEST_SKIP_PREFIX = "/api/diagnostics/send"  # 对话框轮询会把环刷满，且对排障没信息


@app.before_request
def _diag_request_start():
    g._diag_t0 = time.perf_counter()


@app.after_request
def _diag_request_end(resp):
    try:
        rule = request.url_rule.rule if request.url_rule is not None else "<unmatched>"
        if rule.startswith(_DIAG_REQUEST_SKIP_PREFIX):
            return resp
        t0 = getattr(g, "_diag_t0", None)
        ms = int((time.perf_counter() - t0) * 1000) if t0 is not None else None
        code = None
        if (
            resp.status_code >= 400
            and resp.mimetype == "application/json"
            and not resp.is_streamed
            and not resp.direct_passthrough
            and (resp.content_length or 0) <= 65536
        ):
            body = json.loads(resp.get_data())
            code = body.get("code") if isinstance(body, dict) else None
        engine_diagdetail.REQUESTS.record(request.method, rule, resp.status_code, ms, code)
    except Exception:  # noqa: BLE001 — 诊断记录自己出错不许伤到请求
        pass
    return resp


@app.errorhandler(tiffprobe.UnsupportedTiff)
def _unsupported_tiff(exc):
    """范围之外的 TIFF：422 + 稳定 code（`tiffprobe.ERROR_CODES`），文案归前端。"""
    return jsonify({"error": exc.message, "code": exc.code, "params": exc.params}), 422


def _asset_probe(p: Path, kind: str) -> tuple[dict, dict]:
    """素材文件 → `(probe, original_spec)`：「这个文件能不能成为素材、有多大」的判据**只有这一份**。

    `scan_panels` 逐个素材用它；`POST /api/assets/import` 在落盘前用它验证上传的字节（ADR 0176），
    所以「导进来了、素材库里却没有」在结构上不会发生。TIFF 范围另由调用方先过 `tiffprobe.check`。
    """
    if kind == "svg":
        from . import svgasset

        _, probe = svgasset.read(p)
    else:
        probe = pdfbackend.probe_asset(p, kind)
    # 「这张图有多大」只算一次（`engine/originalspec`，ADR 0028）。
    # `native_*_mm` 是那份 spec 的投影而不是第二次计算——改造前位图那一
    # 档在这里现猜一个 ppi（`600 if png else 300`），猜完既不说也没有
    # 别处能对账；现在密度先按文件自己写的物理密度读，读不到才落到同样
    # 那两个数，且 `original_spec.dpi_source` 会说出来它是假定的。
    return probe, engine_originalspec.asset_spec(p, kind, probe)


def _asset_original_spec(path: Path, kind: str) -> dict:
    """精确素材查询与扫描、导入共用同一探针及原始规格。"""
    return _asset_probe(path, kind)[1]


def scan_panels(unsupported: list[dict] | None = None) -> list[dict]:
    """扫描 figures 目录：PDF 是首选（矢量）；无同名 PDF 的图片按位图收录。

    `unsupported` 给了就收「是素材、但用不了」的那些（目前只有支持范围之外的 TIFF，
    `{id, name, folder, code}`）：它们不进返回的面板表（没有尺寸、画不出来），但也**不许
    静默消失**——`/api/panels` 把这张表一起交给前端，素材库如实说出来。
    """
    ctx = current_ctx()
    baked = load_baked(ctx)  # 本项目的写回基线，局部变量（绝不跨项目共享）
    panels = []
    root = ctx.path.resolve()
    # 「哪些文件算素材」的判据在 `engine/project_refresh.iter_assets()`（剪枝、
    # 隐藏文件、同名 PDF 盖过位图都在那儿）——统一刷新的 inventory 用的是同一
    # 个函数。这里只负责 probe 出尺寸并挂上注册表信息。
    assets = engine_refresh.iter_assets(root, reg=current_registry())
    # 「这张图能不能进图内编辑」的事实只有一份（`engine/readiness.py`）：
    # 这里挂的 capability 与 `/api/project/readiness` 是同一次计算的投影，
    # `/api/panels` 不自己再判一遍。
    caps = engine_readiness.capability_map(ctx)
    LOG.info("素材扫描: %s → %d 个素材", root, len(assets))

    for p, kind in assets:
        rel = str(p.relative_to(root))
        folder = str(p.parent.relative_to(root)) or "."
        if p.suffix.lower() in TIFF_EXT:
            try:
                tiffprobe.check(p)
            except tiffprobe.UnsupportedTiff as exc:
                LOG.info("素材扫描: %s 不在 TIFF 支持范围内（%s）", p, exc.code)
                if unsupported is not None:
                    unsupported.append(
                        {"id": rel, "name": p.name, "folder": folder, "code": exc.code}
                    )
                continue
        try:
            mtime = int(p.stat().st_mtime)
        except FileNotFoundError:
            # 枚举之后、stat 之前被删 / 改名（脚本正在重新出图）：跳过这一个，别让整张列表 500；
            # 下一次扫描看到的是新文件
            LOG.info("素材扫描: %s 在扫描途中消失，跳过", p.name)
            continue
        entry = {
            "id": rel,
            "name": p.stem,
            "folder": folder,
            "mtime": mtime,
        }
        try:
            probe, spec = _asset_probe(p, kind)
            entry.update(
                kind=kind,
                native_w_mm=spec["logical_w_mm"],
                native_h_mm=spec["logical_h_mm"],
                original_spec=spec,
            )
            if spec["px_w"] is not None:
                entry.update(px_w=spec["px_w"], px_h=spec["px_h"])
            if kind == "raster":
                # 只读事实：这张位图「看起来」是哪类图（ADR 0227）。判据还没接；
                # 扫描从不同步读像素：算过才带，没算过不带并交后台；矢量 / PDF 不带这个键。
                kind_fact = engine_rasterkind.lookup(p)
                if kind_fact is not None:  # 缺席 = 还没算（已交后台）；不阻塞扫描
                    entry["raster_kind"] = kind_fact
            panel_stem, info = _disk_panel_rel(rel.replace("\\", "/"))
            # 注册表认的「这个文件是哪张图」（#1251）：前端按它匹配交接的 `?open=<stem>`，不再自己猜文件名 stem。
            # 只在与文件名 stem 不同时才发（没有 `artifacts` 映射的项目响应逐字节不变）
            if panel_stem != p.stem:
                entry["stem"] = panel_stem
            if info is not None:  # 可参数化面板：有产出它的 matplotlib 脚本
                entry.update(script=info["script"], cost=info["cost"])
                baseline_v = _baseline_version(panel_stem, baked)
                if baseline_v and baseline_v["patches"]:
                    entry["baked_overrides"] = baseline_v["patches"]
                    # 基线仍烙在文件上吗？文件被外部改写（用户重跑自己的构建
                    # 脚本）后必须报 False——前端 isJustBakedBaseline 据此不再
                    # 按「文件已是那个样子」跳过引擎渲染。基线仍可继承
                    # （baked_overrides 照发）：失效的是「文件长这样」，
                    # 不是用户的那组修改。
                    entry["baked_current"] = _baked_matches_file(baseline_v, p)
            # 增强信息，**不动上面那三个老字段**：旧前端照旧只看 `script`
            # （它的语义仍然是"注册表声明了映射"，一个字没改）；新前端看
            # capability.status 才分得出「脚本还在」与「脚本已经不在了」。
            # 就绪度扫描与本次遍历之间新出现的素材没有 capability——那一项
            # 就不挂，**不编一个**（下一次请求它自然就有了）。
            cap = caps.get(rel)
            if cap is not None:
                entry["capability"] = cap
        except Exception:
            if kind == "svg" and unsupported is not None:
                unsupported.append(
                    {"id": rel, "name": p.name, "folder": folder, "code": "svg_asset_unsupported"}
                )
            # 单个素材坏了不拖垮整个列表，但绝不静默——用户丢面板时
            # app.log 里要能看到是哪个文件、为什么
            LOG.warning("素材扫描跳过 %s（probe 失败）", p, exc_info=True)
            continue
        panels.append(entry)
    # 同一张图的几份文件（ADR 0184 §一）：图键 / 主文件 / 全部格式 / 画它的脚本，唯一出处 `engine/figuregroup`。
    # R / MATLAB 与 Python 一样认作来源（修订）：源码里写死的输出 + 同目录同名脚本，只读、不运行
    dir_cache = engine_foreignsource.DirCache(root)

    def _sibling(rel: str) -> str | None:
        found = engine_foreignsource.sibling_of(root, dir_cache, rel)
        return found["script"] if found else None

    try:
        foreign = engine_foreignoutputs.output_map(root)
    except OSError:
        foreign = {}
    engine_figuregroup.annotate(panels, current_registry(), foreign, _sibling)
    return panels


# ---------------------------------------------------------------------------
# API
#
# **错误响应的语言归前端管**（界面支持中英文，见 docs/i18n.md）。后端不知道、
# 也不该知道用户选了哪门语言——它没有 Accept-Language 之外的线索，而语言偏好
# 存在浏览器/桌面壳这一侧。
#
# 于是约定：**每一个** `{"error": ...}` 响应都带稳定的 `code`（多数还带
# `params`），前端按 code 查自己的文案、把 params 插进去；`error` 字段保留
# 人可读的中文原文，作为 ① 老前端与 curl 调试的回退，② 前端没有对应文案时
# 的兜底。**code 一旦发布就不能改名**——改了等于让所有装着旧前端的用户看到
# 一句英文 key。「请求畸形类」的校验错误也要 code（2026-08-21 起，审计
# P1-02）：tests/test_error_codes.py 逐行扫本文件，没有 code 的 error 响应
# 直接红——诊断材料（traceback / 日志原文）照旧原样附带，不翻译。
# ---------------------------------------------------------------------------
@app.errorhandler(engine_inputremap.RemapChanged)
def _input_remap_changed(exc):
    """在途的工作按旧改指表跑、落地前表已经变了（ADR 0106 §五）：409 + 可重试的 code——不是失败，
    界面重排 / 重跑即可。渲染、导出、写回共用这一处。"""
    return jsonify({"error": str(exc), "code": exc.code, "params": {}, "retryable": True}), 409


@app.errorhandler(engine_runconfig.RunConfigError)
def _run_config_error(exc):
    """运行配置（T03）不能用：给的 argv 不合法 400；本机没有 / 敏感值没保留 / 来自更新版本 409。
    一律显式拒绝，**绝不回落成空参数去跑**（那会拿错的参数画出一张看似正常的图）。"""
    status = 400 if exc.code == engine_runconfig.ERROR_INVALID_ARGV else 409
    return jsonify(exc.to_payload()), status


@app.errorhandler(NoProjectError)
def _no_project(_exc):
    return jsonify({"error": "尚未打开项目", "code": "no_project"}), 409


@app.errorhandler(engine_documents.DocumentError)
def _document_error(exc):
    """文档结构不合法（含「来自更新版本的 Tavotto」「名称已被占用」）。"""
    return jsonify(exc.as_payload()), exc.status


@app.errorhandler(engine_atomicio.AtomicWriteError)
def _atomic_write_error(exc):
    """原子写失败。

    载荷本身有问题（非有限数）是 **400**——重试一百次也是同样的结果，
    前端该提示用户而不是静默重排队；磁盘/权限类是 **500**，那是可重试的。
    两类都保留 code，`tests/test_error_codes.py` 逐行扫这个文件。
    """
    if exc.code == "non_finite_number":
        return jsonify(exc.as_payload()), 400
    LOG.error(
        "原子写失败: %s %s: %s",
        engine_logsafe.known(request.method, engine_logsafe.HTTP_METHODS),
        engine_logsafe.route(request.url_rule),
        exc.message,
    )
    return jsonify(exc.as_payload()), 500


@app.errorhandler(engine_layoutsession.SessionStateUnavailable)
def _session_unavailable_handler(exc):
    """槽位 / 会话状态的跨进程锁等不到（或会话状态读不到可信状态）：503，请求什么都没写。"""
    return _session_unavailable()


@app.errorhandler(engine_refresh.RefreshError)
def _refresh_error(exc):
    """项目刷新失败。**400 而不是 500**：这一族的成因是用户图库里的东西
    （注册表被手改坏了、目录读不动），重试一百次也是同样的结果，用户要看到
    的是"你的注册表怎么了"，不是一句"服务器错误"。内存里的注册表原封不动，
    已打开的项目照常能用（`engine/project_refresh.py` 的失败语义）。"""
    LOG.warning(
        "项目刷新失败: %s %s: %s",
        engine_logsafe.known(request.method, engine_logsafe.HTTP_METHODS),
        engine_logsafe.route(request.url_rule),
        exc.message,
    )
    return jsonify(exc.as_payload()), 400


def _worker_error_payload(exc, stage: str = "", *, figure_snapshot_invalidation=None) -> dict:
    """worker 错误的统一响应体。

    `stage` 非空时一并带上：写回事务的 verify 段挂掉回 409 + `stage: "verify"`，
    与 prepare 段的那几个 409 区分开（QA 2026-09-24 SCI-04-B1）。

    `module` 只在 code == "missing_dependency" 时有值：用户脚本 import 了当前
    渲染环境里没有的包（内置 runtime 只带常用科学栈）。前端据此给「换成你自己
    的环境」这个可执行出口，而不是甩一段 ModuleNotFoundError。
    """
    body = {"error": str(exc), "traceback": exc.traceback_text, "code": exc.code}
    _note_missing_command(exc)
    if figure_snapshot_invalidation is not None:
        body["figure_snapshot_invalidation"] = figure_snapshot_invalidation
    if stage:
        body["stage"] = stage
    if exc.code in (
        *engine_pool.INPUT_ERROR_CODES,
        engine_pool.ARGUMENTS_ERROR_CODE,
        *engine_texdiag.ERROR_CODES,
        engine_pool.IMPORT_FOLDER_UNREADABLE_CODE,
        engine_pool.IMPORT_FOLDER_ABI_CODE,
        engine_pool.IMAGE_FORMAT_MISMATCH_CODE,
        engine_figcapture.EXPORT_RASTER_TOO_LARGE_CODE,
        engine_pool.SCRIPT_SOURCE_MISSING_CODE,
    ):
        # 脚本要输入（ADR 0099：提示原文 + 为什么没人能答，T08）/ 参数解析器退出（T03：个数与类别）：
        # 界面按 code 翻译，字段由错误转换合同 `pool.recovery_params` 统一给出（探测与准备会话同一份）
        body["params"] = engine_pool.recovery_params(exc)
    if exc.code == engine_pool.FILE_OPERATION_BLOCKED_CODE:
        # safe 守卫拦下了脚本的关键文件操作、脚本随后又观察了它（P01a）：只带操作类别与接入依据，没有路径
        body["params"] = engine_pool.file_operation_blocked_params(getattr(exc, "extra", None))
    if getattr(exc, "module", ""):
        body["module"] = exc.module
    if exc.code == engine_pool.ENGINE_FILES_INCOMPLETE_CODE:
        # Tavotto 自己的引擎文件缺了（#961）：不是缺依赖，不带 module / 安装去向 / 一键安装 offer；
        # 缺的模块名是 Tavotto 自家的，可以给诊断与界面看
        body["engine_module"] = getattr(exc, "engine_module", "")
    # 项目环境自动接手失败时的结构化原因（ADR 0018）：找不到 venv / venv 里
    # 也没这个包 / 那个环境没有 matplotlib / Python 版本不支持。前端据此给出
    # 各自不同的恢复引导——四种情况用户要做的事完全不同，混成一句话等于没说。
    detail = getattr(exc, "project_env", None)
    if isinstance(detail, dict) and detail.get("code"):
        body["project_env"] = {
            "code": detail.get("code", ""),
            "module": detail.get("module", ""),
            "venv": _project_relative(detail.get("venv", "")),
            "candidates": [_project_relative(c) for c in (detail.get("candidates") or [])],
            "python_version": (detail.get("health") or {}).get("python_version", ""),
            # 确认模式（ADR 0114）：项目自己的环境体检通过、缺的包也在里面——建议，不是决定。
            # 只给项目相对的目录（采用走候选按钮 / 采用端点），路径与体检原始输出不出后端
            **(
                {
                    "recommended": {
                        "venv": _project_relative(detail.get("venv", "")),
                        "id": (detail.get("recommended") or {}).get("id", ""),
                        "generation": (detail.get("recommended") or {}).get("generation", ""),
                        "script": (detail.get("recommended") or {}).get("script", ""),
                    }
                }
                if detail.get("code") == engine_projectenv.ERROR_CONFIRMATION_REQUIRED
                else {}
            ),
            # 第二层的体检表（ADR 0044）：这台机器上已有的解释器各是什么结论。
            # 路径是项目外的绝对路径——它们本来就不在项目里，而且用户要在
            # 界面上认出「那是我的 /usr/bin/python3」。只带结论字段，不带
            # 体检脚本的原始输出。
            "system": [
                {
                    "python": e.get("python", ""),
                    "source": e.get("source", ""),
                    "ok": bool(e.get("ok")),
                    "code": e.get("code", ""),
                    "support": e.get("support", ""),
                    "python_version": e.get("python_version", ""),
                    "matplotlib_version": e.get("matplotlib_version", ""),
                    "requested_module_ok": e.get("requested_module_ok"),
                }
                for e in (detail.get("system") or [])
            ],
        }
    if exc.code == "missing_dependency" and getattr(exc, "module", ""):
        route = getattr(exc, "install_route", "") or ""
        # 标准库缺了不提「一键装」：pip 装不了标准库，给个安装 offer 就是指一条走不通的路
        repair = (
            None
            if engine_pool.install_offer_blocked(route)
            else _dependency_repair_offer(exc, detail)
        )
        unreadable = (getattr(exc, "extra", None) or {}).get("unreadable_folder") or {}
        folder = unreadable.get("folder")
        if folder and not (repair and repair.get("requirement")):
            # 读不了的是项目外文件夹里的包（ADR 0153 B），可信解析又给不出安装名：不出「换环境」的缺依赖卡，
            # 落到一句话的 import_folder_unreadable（修复令牌随参数带出，与 `recovery_params` 同形）
            body["code"] = engine_pool.IMPORT_FOLDER_UNREADABLE_CODE
            body["params"] = {"folder": folder}
            if unreadable.get("repair_token"):
                body["params"]["repair_token"] = unreadable["repair_token"]
            body.pop("module", None)
            repair = None
            route = ""
        if repair is not None:
            body["dependency_repair"] = repair
            # 能经可信解析映射到 distribution = 可安装；映射不到（ROOT）= 装不了，主文案不能再说「一键装上」
            route = (
                engine_pool.INSTALL_ROUTE_INSTALLABLE
                if repair.get("requirement")
                else engine_pool.INSTALL_ROUTE_UNRESOLVABLE
            )
        if route:
            # 前端按这个字段（稳定枚举）选引导，不按文案判断；没有打开项目时查不了解析，不带（老形状）
            body["install_route"] = route
            if route != engine_pool.INSTALL_ROUTE_INSTALLABLE:
                body["error"] = engine_pool.missing_dependency_message(exc.module, route)
        _note_missing_dependency(exc, detail, repair)
    # 首开要先问用户运行目录（U03，ADR 0057）：结构化的「需要输入」原样带出去——
    # 选项 / 证据 / 怎么回答都在里面，前端据此弹一次确认框，不是错误块。状态码与别的
    # worker 错误一样是 500（三条门禁钉着字面量 `, 500`），语义全在 `code` 上。
    confirmation = getattr(exc, "confirmation", None)
    if isinstance(confirmation, dict):
        body["confirmation"] = confirmation
    # 数据找不到（ADR 0106）：缺的是哪一串、脚本里还有哪些此刻也找不到——前端据此弹「指认数据
    # 位置」的对话框。路径是脚本写的原串（本来就在用户的脚本里），不是机器上别处的路径。
    missing_input = getattr(exc, "missing_input", None)
    if isinstance(missing_input, dict):
        body["missing_input"] = missing_input
    # 沙盒里 glob / listdir / exists 落空、脚本目录里找得到（#1254，ADR 0084 的运行时证据）：与首开确认框同形的
    # 「在脚本目录里运行」引导。只诊断——不是 `confirmation`，没有任何入口会因它停下
    workdir_hint = getattr(exc, "workdir_hint", None)
    if isinstance(workdir_hint, dict):
        body["workdir_hint"] = workdir_hint
    # 跑前的依赖门（U04，ADR 0061 §六）：整份联合计划 + 可选目标原样带出去——前端据此弹一次
    # 授权框（装什么、装到哪、会不会改用户环境），MCP 据此说怎么答。载荷里没有机器路径
    # （`JointPlan` 的身份不含路径，目标里的解释器是项目相对）。
    dependency = getattr(exc, "dependency_preparation", None)
    if isinstance(dependency, dict):
        body["dependency_preparation"] = dependency
    # 显式选择失效（`explicit_python_unusable` / `project_python_unusable`）：说清是哪一条、
    # 为什么——机器路径按项目相对显示。
    explicit = getattr(exc, "explicit", None)
    if isinstance(explicit, dict):
        body["explicit"] = {
            "source": explicit.get("source", ""),
            "reason": explicit.get("reason", ""),
            "trigger": explicit.get("trigger", ""),
            "python": _project_relative(str(explicit.get("python", ""))),
        }
    return body


def _dependency_repair_offer(exc, project_env: dict | None) -> dict | None:
    """「这个缺的包能不能一键装上」——挂在 missing_dependency 的错误响应里。

    **只读判断**（ADR 0019 §UX）：解析 import 名 → distribution、看项目里那个
    `.venv` 是不是「除了这个包之外都健康」、看能不能建受管环境。一个子进程都
    不起，也**绝不**在这里安装任何东西——安装要用户先看到「装什么、装到哪、
    会不会改你的环境」再点一次。

    没有打开项目（CLI 单文件、素材库之外的路径）时回 None：修复的作用域是
    项目，没有项目就没有可信的依赖声明，也没有地方记账。
    """
    try:
        root = str(require_project())
    except NoProjectError:
        return None
    script = getattr(exc, "script_name", "") or ""
    try:
        return engine_deprepair.offer(root, script, exc.module, project_env)
    except (OSError, ValueError) as err:  # 修复建议失败不该盖掉原始错误
        LOG.warning("依赖修复建议生成失败: %s", err)
        return None


def _note_missing_dependency(exc, project_env: dict | None, repair: dict | None) -> None:
    """把这一次缺依赖的现场记进进程内的最近记录，诊断包导出时带上（`deprepair.note_missing_dependency`）。

    记的是**这份响应里已经算好的**结论（体检表、修复 offer），不另起解释器。没有打开项目时不记：
    诊断包只带当前项目的现场，没有项目就没有归属。记录失败不许盖掉原始错误。
    """
    try:
        root = str(require_project())
    except NoProjectError:
        return
    try:
        engine_deprepair.note_missing_dependency(
            root,
            script=getattr(exc, "script_name", "") or "",
            module=exc.module,
            python_source=getattr(exc, "python_source", "") or "",
            project_env=project_env,
            offer=repair,
        )
    except (OSError, ValueError, TypeError) as err:
        LOG.warning("缺依赖现场记录失败: %s", err)


def _note_missing_command(exc) -> None:
    """脚本调外部命令却找不到：把 worker 当场量好的闭集事实记进进程内记录（`deprepair.note_missing_command_of`）。
    没有打开项目 / 没有这份事实不记；记录失败不许盖掉原始错误。"""
    if not isinstance(getattr(exc, "extra", None), dict) or "missing_command" not in exc.extra:
        return
    try:
        root = str(require_project())
    except NoProjectError:
        return
    try:
        engine_deprepair.note_missing_command_of(root, exc)
    except (OSError, ValueError, TypeError) as err:
        LOG.warning("找不到外部命令的现场记录失败: %s", err)


def _note_native_missing_command(project: str, script_error: dict) -> None:
    """native 的桥把同一份事实放在 `script_error` 里（TVD-V7R4）：与 safe 同一条进程内记录，记录失败不许盖掉原始错误。"""
    try:
        engine_deprepair.note_missing_command_of(project, SimpleNamespace(extra=script_error))
    except (OSError, ValueError, TypeError) as err:
        LOG.warning("找不到外部命令的现场记录失败: %s", err)


def _project_relative(path: str) -> str:
    """项目内的路径显示成项目相对（`.venv`），项目外的原样交出。

    界面上「找到了 `/Users/张三/paper/.venv`」远不如「找到了 `.venv`」好读，
    诊断包也不该无谓地带上用户主目录名。
    """
    if not path:
        return ""
    try:
        root = require_project()
    except NoProjectError:  # 没有打开项目时不该影响错误响应
        return str(path)
    # **走 projectenv 那一份**：它刻意不 `resolve()` 解释器本身。
    # `.venv/bin/python` 在 POSIX 上是指向基础解释器的软链接，跟着它走的话
    # 每一个项目 venv 都会被判成「在项目外」，界面上于是显示一条用户主目录
    # 打头的绝对路径，而我们本想显示的是 `.venv`。
    return engine_projectenv.project_relative(root, str(path)) or str(path)


@app.errorhandler(engine_pool.WorkerError)
def _worker_error(exc):
    """worker 类错误统一带上 code。

    多数端点自己 catch 了，但 `_engine_worker()` 这类调用常落在 try 之外——
    没有这个处理器时它们会掉进通用 Exception 处理器，`code` 全丢，前端就分不出
    「缺渲染环境」（该给引导）和「脚本报错」（该给 traceback）。
    """
    LOG.error(
        "worker 错误: %s %s: %s",
        engine_logsafe.known(request.method, engine_logsafe.HTTP_METHODS),
        engine_logsafe.route(request.url_rule),
        exc,
    )
    return jsonify(_worker_error_payload(exc)), 500


@app.errorhandler(engine_runcodes.RunError)
def _run_error(exc):
    """`tavotto run` 家族的结构化失败（ADR 0021 §13）。

    多数端点自己 catch 了，但 `_engine_worker()` → `enginesession.resolve()`
    这条路常落在 try 之外：native 面板的会话结束之后它会抛
    `native_session_offline`，而没有这个处理器时它会掉进通用 Exception，
    `code` 全丢——前端就分不出「会话结束了，重跑那条命令即可」和「后端崩了」。
    """
    return _native_error(exc)


@app.errorhandler(pdfbackend.BackendSelectionError)
def _backend_selection(exc):
    """`TAVOTTO_RENDER_BACKEND` 指着退役的 / 不认识的后端（ADR 0072）：**明确失败**，不悄悄换实现。
    code 是 `pdfbackend.ERROR_CODES` 里的；params 带原始取值让用户知道该删哪个变量。"""
    LOG.error("渲染后端选择失败: %s", exc)
    return jsonify({"error": str(exc), "code": exc.code, "params": {"value": exc.value}}), 500


def _backend_unavailable(exc):
    """渲染后端的运行时依赖 / 批准字体不在（安装闭包不完整：pip 装漏了 extra 时代的包、冻结产物没收字体、
    `TAVOTTO_FONTS_DIR` 指错）：**明确失败**（`backend_unavailable`），绝不换别的库画（06 §1 / ADR 0072）。"""
    LOG.error("渲染后端不可用: %s", exc)
    return jsonify(
        {"error": str(exc), "code": "backend_unavailable", "params": {"reason": str(exc)[:300]}}
    ), 500


@app.errorhandler(Exception)
def _unhandled(exc):
    """未处理异常：记日志并回 JSON（前端各处都按 JSON 解析错误）。
    abort() 的 HTTPException 原样放行，不动 403/404 语义。"""
    if isinstance(exc, HTTPException):
        return exc
    # 渲染后端「此刻不可用」由契约层判（实现各自声明 UNAVAILABLE_ERRORS），HTTP 层不认识实现的异常类
    if pdfbackend.is_backend_unavailable(exc):
        return _backend_unavailable(exc)
    LOG.exception(
        "未处理异常: %s %s",
        engine_logsafe.known(request.method, engine_logsafe.HTTP_METHODS),
        engine_logsafe.route(request.url_rule),
    )
    return jsonify(
        {
            "error": f"{type(exc).__name__}: {exc}",
            "code": "internal_error",
            "params": {"reason": f"{type(exc).__name__}: {exc}"},
        }
    ), 500


@app.get("/")
def index():
    """工作台（Vite 构建产物）。index.html 必须每次验证，
    否则前端部署新 bundle 后旧标签页/启发式缓存会继续跑旧代码。"""
    if not (WEB_DIST / "index.html").is_file():
        # 源码检出直接跑起来时最常见的一步没做——给出确切命令而不是白屏 404
        return (
            f"<h1>{engine_brand.PRODUCT_NAME}: 前端尚未构建</h1>"
            "<p>请先执行：<code>python scripts/build_frontend.py</code>"
            "（需要 node + pnpm），或改用发行版："
            "<code>pipx install tavotto</code>。</p>"
        ), 503
    resp = send_from_directory(WEB_DIST, "index.html")
    resp.headers["Cache-Control"] = "no-cache"
    # 已中毒的资产缓存只有这条路够得着（issue #115 评审）：0.10.x 在注册表
    # 改坏的机器上把 text/plain 的 .js 按 immutable 缓存了一年，bundle 内容
    # 哈希不变时升级后浏览器根本不再发请求，服务端改什么都到不了。"cache"
    # 只清本 origin 的 HTTP 缓存（sessionStorage 的 pj、localStorage 的
    # autosave 兜底都不碰）；127.0.0.1 是 trustworthy origin，无 HTTPS 也生效。
    resp.headers["Clear-Site-Data"] = '"cache"'
    return resp


# 打包资产的 Content-Type 不许由机器级文件关联决定（issue #115）：Windows 上
# mimetypes 读注册表，HKCR\.js 被改成 text/plain 时 send_from_directory 会照猜，
# 而 <script type="module"> 受严格 MIME 检查——WebView2 拒绝执行，整窗白屏。
# 这里只列浏览器做严格校验、猜错即拒载的几类；图片等可嗅探类型照旧交给猜测。
ASSET_MIME = {
    ".js": "text/javascript",
    ".mjs": "text/javascript",
    ".css": "text/css",
    ".svg": "image/svg+xml",
}


@app.get("/assets/<path:name>")
def web_assets(name):
    """vite 输出的 hash 资源，index.html 里是绝对路径 /assets/…"""
    resp = send_from_directory(WEB_DIST / "assets", name)
    forced = ASSET_MIME.get(os.path.splitext(name)[1].lower())
    if forced:
        resp.mimetype = forced
    resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    return resp


#: 这一版前端认得出桌面壳的「远程实例窗口」、会把本机文件类能力让给浏览器回退
#: （ADR 0105）。桌面壳连远程引擎之前问 `/api/version` 要这个标记，没有就拒绝连接。
#: **与 `src-tauri/src/remote.rs` 的 `REMOTE_WINDOW_FEATURE` 严格同源**
#: （`tests/test_desktop_remote.py`）。
DESKTOP_REMOTE_WINDOW_FEATURE = "desktop-remote-window"


@app.get("/api/version")
def api_version():
    """当前前端构建 id：旧标签页据此发现自己过期并提示刷新。

    `features` 是给别的程序问的能力标记：桌面壳连远程实例（`desktop-remote-window`）与新客户端发新字段之前的
    协商（`engine/capabilities.py`，T10：不认识的字段会被旧端点静默忽略，所以先问再发）。公开端点，
    只说「这一版会什么」，不带任何项目或机器信息。"""
    try:
        html = (WEB_DIST / "index.html").read_text(encoding="utf-8")
        m = re.search(r"assets/(index-[\w-]+)\.js", html)
        build = m.group(1) if m else "unknown"
    except OSError:
        build = "dev"
    resp = jsonify(
        {
            "build": build,
            "version": engine_updater.current_version(),
            "features": [DESKTOP_REMOTE_WINDOW_FEATURE, *engine_capabilities.features()],
        }
    )
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/api/experiments")
def api_experiments():
    """实验开关的只读投影（ADR 0139 PR2）：前端据此决定要不要在严格策略被拒后再试来源驱动策略。

    **不放进公开的 `/api/version`**（它只说「这一版会什么」）：开关是用户的设置，要会话认证。
    默认开、只有显式 `false` 关（`artifactcontext.script_backed_enabled`），每次现读配置——用户改 `config.json` 后不必重启。"""
    resp = jsonify(
        {engine_artifactcontext.EXPERIMENT: engine_artifactcontext.script_backed_enabled()}
    )
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/api/panels")
def api_panels():
    unsupported: list[dict] = []
    panels = scan_panels(unsupported)
    root = require_project()
    resp = jsonify(
        {
            "figures_dir": str(root),
            "panels": panels,
            "unsupported": unsupported,
            # 素材区的显示范围（ADR 0184 §三）：只影响显示与计数，清单本身不按它裁
            "view_scope": engine_config.view_scope(str(root)),
        }
    )
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _import_error(code: str, status: int, params: dict | None = None):
    text = engine_assetimport.ERRORS.get(code, code)
    resp = jsonify({"error": text, "code": code, "params": params or {}})
    resp.status_code = status
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _import_write_error(exc: BaseException):
    """落盘失败 → 稳定 code：磁盘满 / 只读或没权限 / 其它（原因只进日志，不进响应）"""
    cause = exc.__cause__ if isinstance(exc, engine_atomicio.AtomicWriteError) else exc
    num = getattr(cause, "errno", None)
    LOG.warning("导入素材落盘失败: %s", type(cause).__name__)
    if num in (errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)):
        return _import_error("asset_import_disk_full", 507)
    if num in (errno.EACCES, errno.EPERM, errno.EROFS):
        return _import_error("asset_import_not_writable", 403)
    return _import_error("asset_import_write_failed", 500)


@app.post("/api/assets/import")
def api_assets_import():
    """把上传的一个文件作为素材放进**当前项目文件夹**（ADR 0176）。

    请求：`POST /api/assets/import?name=<文件名>`，body 是文件的原始字节（`application/octet-stream`）。
    `name` 只取 basename 并清洗，客户端不能指定目录；类型按**内容**判，后缀只是名字。
    响应：`{id, name, file, kind, reused, renamed, bytes}`——`id` 与 `/api/panels` 的素材 id 同一个值，
    `reused`：已有内容相同的文件、没有写第二份；`renamed`：同名异内容、自动改成了 `名 (2).ext`。
    会话认证走全局 guard；写盘只在项目根、不覆盖已有文件、先验证后落盘（`engine/assetimport`）。
    """
    from . import svgasset

    root = require_project().resolve()
    limit = engine_assetimport.MAX_BYTES
    too_large = {"limit_mb": limit // (1024 * 1024)}
    if request.content_length is not None and request.content_length > limit:
        return _import_error("asset_import_too_large", 413, too_large)
    try:
        data = _read_body_capped(limit)
    except Exception:  # noqa: BLE001 — 读流失败不该 500：当作没收到
        return _import_error("asset_import_empty", 400)
    if len(data) > limit:
        return _import_error("asset_import_too_large", 413, too_large)
    if not data:
        return _import_error("asset_import_empty", 400)
    content = engine_assetimport.sniff(data)
    if content is None:
        return _import_error("asset_import_unsupported_type", 415)
    stem, given_ext = engine_assetimport.clean_name(request.args.get("name", ""))
    ext = engine_assetimport.extension_for(content, given_ext)
    kind = "pdf" if content == "pdf" else "svg" if content == "svg" else "raster"
    digest = hashlib.sha256(data).hexdigest()

    def visible(path: Path) -> bool:
        return any(p == path for p, _ in engine_refresh.iter_assets(root, reg=current_registry()))

    with engine_assetimport.LOCK:
        tmp = engine_assetimport.temp_path(root, ext)
        try:
            try:
                engine_assetimport.write_temp(tmp, data)
            except (OSError, engine_atomicio.AtomicWriteError) as exc:
                return _import_write_error(exc)
            # 落盘前先用素材扫描自己的探针验证：扫不出来的文件一个字节都不留在项目里
            try:
                if ext in TIFF_EXT:
                    tiffprobe.check(tmp)
                _asset_probe(tmp, kind)
            except (tiffprobe.UnsupportedTiff, svgasset.UnsupportedSVG) as exc:
                return _import_error(exc.code, 422, getattr(exc, "params", None))
            except Exception:  # noqa: BLE001 — 损坏 / 加密 / 解析不了：同一个 code
                LOG.info("导入素材验证失败（%s）", content, exc_info=True)
                return _import_error("asset_import_unreadable", 422)
            for allow_reuse in (True, False):
                try:
                    plan = engine_assetimport.choose(
                        root, stem, ext, digest, len(data), allow_reuse=allow_reuse
                    )
                except engine_assetimport.ImportRefused as exc:
                    return _import_error(exc.code, exc.status, exc.params)
                if plan.reuse is not None:
                    if visible(plan.reuse):
                        return jsonify(_import_result(plan.reuse, kind, reused=True, renamed=False))
                    continue  # 已有那份被「同 stem 的 PDF」让位藏起来了：改走新名字
                dest = root / plan.name
                try:
                    engine_assetimport.place_exclusive(tmp, dest)
                except FileExistsError:
                    return _import_error("asset_import_name_exhausted", 409)
                except (OSError, engine_atomicio.AtomicWriteError) as exc:
                    return _import_write_error(exc)
                if not visible(dest):
                    engine_assetimport.discard(dest)
                    return _import_error("asset_import_not_visible", 409)
                resp = jsonify(_import_result(dest, kind, reused=False, renamed=dest.stem != stem))
                resp.status_code = 201
                return resp
            return _import_error("asset_import_not_visible", 409)
        finally:
            engine_assetimport.discard(tmp)


def _import_result(path: Path, kind: str, *, reused: bool, renamed: bool) -> dict:
    root = require_project().resolve()
    return {
        "id": str(path.relative_to(root)),
        "name": path.stem,
        "file": path.name,
        "kind": kind,
        "reused": reused,
        "renamed": renamed,
        "bytes": path.stat().st_size,
    }


def _notebook_error(exc: engine_notebookscript.NotebookError):
    text = engine_notebookscript.ERRORS.get(exc.code, exc.code)
    resp = jsonify({"error": text, "code": exc.code, "params": exc.params})
    resp.status_code = exc.status
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _notebook_result(root: Path, placed: engine_notebookscript.Placed, notebook: str):
    """`script` 是项目相对 POSIX 路径（与 `/api/registry` 的脚本键同一种写法）；`status` 见 `notebookscript.Placed`"""
    resp = jsonify(
        {
            "notebook": notebook,
            "script": engine_discover.rel_key(placed.path, root),
            "status": placed.status,
        }
    )
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _notebook_failure(exc: BaseException):
    if isinstance(exc, engine_notebookscript.NotebookError):
        return _notebook_error(exc)
    if isinstance(exc, engine_assetimport.ImportRefused):
        return _import_error(exc.code, exc.status, exc.params)
    return _import_write_error(exc)


@app.post("/api/notebook/extract")
def api_notebook_extract():
    """项目里的 `.ipynb` → 它旁边的同名 `.py`（ADR 0179）。请求 `{"notebook": <项目相对路径>}`。

    路径只经 `projectenv.contained_path` 钉回项目内（`..` / 软链接 / 项目外绝对路径都在那一步现形）；
    只读笔记本、只写它旁边的 `.py`，用户的笔记本与同名脚本一个字节不动。响应 `{notebook, script, status}`。
    会话认证走全局 guard。
    """
    ctx = current_ctx()
    body = request.get_json(silent=True)
    raw = str(body.get("notebook", "") if isinstance(body, dict) else "").strip()
    if not raw:
        return _notebook_error(engine_notebookscript.NotebookError("notebook_not_found", 404))
    real = engine_projectenv.contained_path(ctx.path, raw)
    if real is None:
        return _notebook_error(
            engine_notebookscript.NotebookError("notebook_path_outside_project", 400)
        )
    target = Path(real)
    if target.suffix != engine_notebookscript.SUFFIX or target.is_dir():
        return _notebook_error(
            engine_notebookscript.NotebookError("notebook_unsupported_type", 400)
        )
    if not target.is_file():
        return _notebook_error(engine_notebookscript.NotebookError("notebook_not_found", 404))
    root = Path(os.path.realpath(str(ctx.path)))
    try:
        placed = engine_notebookscript.convert_file(target)
    except (
        engine_notebookscript.NotebookError,
        engine_assetimport.ImportRefused,
        OSError,
        engine_atomicio.AtomicWriteError,
    ) as exc:
        return _notebook_failure(exc)
    return _notebook_result(root, placed, target.relative_to(root).as_posix())


@app.post("/api/notebook/import")
def api_notebook_import():
    """上传的 `.ipynb` 字节 → 当前项目根里的 `.py`（浏览器拿不到路径时用；笔记本本身不存进项目）。

    `POST /api/notebook/import?name=<文件名>`，body 是笔记本原始字节。上限卡在读取本身（`_read_body_capped`）；
    `name` 只取 basename 并清洗，客户端不能指定目录。响应同 `/api/notebook/extract`。
    """
    root = require_project().resolve()
    limit = engine_notebookscript.MAX_BYTES
    too_large = engine_notebookscript.NotebookError(
        "notebook_too_large", 413, {"limit_mb": limit // (1024 * 1024)}
    )
    if request.content_length is not None and request.content_length > limit:
        return _notebook_error(too_large)
    try:
        data = _read_body_capped(limit)
    except Exception:  # noqa: BLE001 — 读流失败不该 500：当作没收到
        return _notebook_error(engine_notebookscript.NotebookError("notebook_empty", 400))
    if len(data) > limit:
        return _notebook_error(too_large)
    name = request.args.get("name", "") or "notebook.ipynb"
    try:
        placed = engine_notebookscript.convert_bytes(root, name, data)
    except (
        engine_notebookscript.NotebookError,
        engine_assetimport.ImportRefused,
        OSError,
        engine_atomicio.AtomicWriteError,
    ) as exc:
        return _notebook_failure(exc)
    return _notebook_result(root, placed, "")


@app.get("/api/panel-stem")
def api_panel_stem():
    """磁盘素材文件 id → 注册表认的「这是哪张图」的 stem（`Registry.artifact_stem`，#1251）。

    给「重建为可编辑图」这类要按 stem 找图的前端动作一个**权威值**：素材清单（`/api/panels`）里没有这个文件
    （比如被同一张图的 PDF 让位隐藏的 PNG，或清单正在刷新）时，前端不许退回文件名 stem 去猜。
    """
    rel_id = request.args.get("id", "")
    path = safe_resolve(rel_id)  # 原安全入口，精确 id 不受清单里同 stem PDF 的让位影响。
    payload = {"id": rel_id, "stem": _disk_panel_rel(rel_id.replace("\\", "/"))[0]}
    if request.args.get("original_spec") == "1":
        from . import svgasset

        kind = engine_refresh.asset_kind(path.name, pdf_twin=False)
        if kind is None:
            abort(403)
        try:
            spec = _asset_original_spec(path, kind)
        except svgasset.UnsupportedSVG as exc:
            return jsonify({"code": exc.code, "error": str(exc), "params": exc.params}), 422
        payload.update(kind=kind, original_spec=spec)
    resp = jsonify(payload)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/api/panel-font-facts")
def api_panel_font_facts():
    """磁盘上的 PDF 素材原件用没用 Type 3 字体、有没有缺字方块（`artifactinspect.original_font_facts`）。

    给画布角标「用脚本重画」一个依据（ADR 0139 修订 2026-11-24 补充）：**只在用户单选一张有脚本、没动过的
    PDF 原件时**由前端来问，不在扫描素材时普查（打开项目不为每张图走一遍内容流）。只读文件、不执行脚本。
    """
    rel_id = request.args.get("id", "")
    path = safe_resolve(rel_id)
    if path.suffix.lower() not in PDF_EXT:
        return jsonify({"code": "not_pdf", "error": "Only PDF originals have font facts."}), 400
    resp = jsonify({"id": rel_id, **engine_artifactinspect.original_font_facts(path)})
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/api/render")
def api_render():
    """把面板渲染为指定像素宽度的 PNG（带磁盘缓存），用于画布显示与缩略图。

    缓存是 `rendercore.preview.PreviewCache`（U08 接入、U10 起唯一一条路，ADR 0067 / 0072）：
    键 = 内容身份 + 后端 build + PDFium 版本 + 字体政策 + 像素参数——**不是 mtime**（mtime 回答的是
    「什么时候被碰过」，不是「里面是什么」）；身份从 PreviewCache 自己抄出来的那份源字节上算，键与
    渲染绑同一份字节；同键并发只渲染一次；临时文件 + `os.replace`、Windows 撞读者句柄退让；零字节
    重建；异常抛出而不是交一张空图。换 build / 换字体集合（U10 切默认就是一次）旧缓存自然不命中，
    只占预算、按 mtime 淘汰，不需要手动清。

    render child 的有界队列满了是**背压**不是故障：回 503 + `Retry-After`，前端按既有的图片重试
    走；别的 child 错误（超时 / 崩溃 / 打不开）回 500 并带稳定 code。
    """
    from .rendercore import facade as rc_facade, preview as rc_preview

    # 开关只有一处（ADR 0067 / 0072）：这里先问一句，让 `TAVOTTO_RENDER_BACKEND=pymupdf` 那类退役 / 写错的取值
    # 在预览路上也当场 `BackendSelectionError`，而不是因为这条路直接走 PreviewCache 就绕过了它
    pdfbackend.selected()
    rel_id = request.args.get("id", "")
    want_w = int(request.args.get("w", 400))
    w = next((b for b in RENDER_BUCKETS if b >= want_w), RENDER_BUCKETS[-1])
    path = safe_resolve(rel_id)
    if path.suffix.lower() in SVG_EXT:
        return _svg_asset_response(path)
    cache = rc_facade.preview_cache(CACHE_DIR, max_bytes=RENDER_CACHE_MAX_BYTES)
    try:
        # hold：交出来的文件一直钉到响应关闭——从 get() 返回到 send_file 打开它之间，别的请求发布新预览触发的
        # prune() 不许把它删掉（Codex #539：否则那次请求 404 / 500）
        cached = cache.get(rel_id, path, w, hold=True)
    except rc_preview.PreviewError as exc:
        if exc.code == "render_queue_full":
            resp = jsonify({"error": str(exc), "code": exc.code})
            resp.status_code = 503
            resp.headers["Retry-After"] = "1"
            return resp
        LOG.error("预览渲染失败 %s: %s", rel_id, exc)
        return jsonify({"error": str(exc), "code": exc.code}), 500
    # no-cache = 每次向服务器验证（304 极快）；内容一变（身份进键）立即失效。
    # 不用长 max-age——「更新原图」后旧 URL 也不能再吃浏览器缓存。
    # 钉着的时候就把文件打开，拿到句柄立刻放钉：之后别人的 prune 删掉路径也不影响这个句柄。不把放钉挂在
    # `call_on_close` 上——生产 WSGI 走 direct passthrough，服务器关的是文件包装、不调 Response.close()，
    # 挂在那里的钉永远放不掉（Codex #539）
    try:
        fh = open(cached, "rb")  # noqa: SIM115 —— 交给 send_file，由它 / WSGI 服务器关
        st = os.fstat(fh.fileno())
    finally:
        cache.release(cached)
    resp = send_file(
        fh,
        mimetype="image/png",
        conditional=True,
        etag=cached.stem,
        last_modified=st.st_mtime,
    )
    resp.headers["Cache-Control"] = "no-cache"
    return resp


def _svg_asset_response(path):
    from . import svgasset

    try:
        data, _ = svgasset.read(path)
    except svgasset.UnsupportedSVG as exc:
        return jsonify({"code": exc.code, "error": str(exc), "params": exc.params}), 422
    resp = app.response_class(data, mimetype="image/svg+xml")
    resp.headers["Content-Security-Policy"] = (
        "sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'"
    )
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.get("/api/file")
def api_file():
    """静态图片直接回传；SVG 先校验同一份字节，禁止活动内容与外部引用。"""
    path = safe_resolve(request.args.get("id", ""))
    if path.suffix.lower() in SVG_EXT:
        return _svg_asset_response(path)
    resp = send_file(path, conditional=True)
    resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.get("/api/svg/chart/inspect")
def api_svg_chart_inspect():
    """计算图表绑定入口的只读盘点（ADR 0182）：同一份字节重新校验 + 稳定节点清单。

    与 `/api/file` 同一条 `safe_resolve` 路径约束、同一个 svgcheck 边界；
    普通 SVG 零执行；自包含计算包仅重放声明式模型，核对可见内容后提供恢复草稿。
    原文件零改动，不执行用户脚本。
    """
    file_id = request.args.get("id", "")
    path = None if "chart_source" in request.args else safe_resolve(file_id)
    if path is not None and path.suffix.lower() not in SVG_EXT:
        return jsonify({"code": "svg_scene_invalid", "error": "not an SVG file"}), 422
    try:
        source_options = {}
        if "chart_source" in request.args:
            try:
                source_options["chart_source"] = json.loads(request.args["chart_source"])
            except ValueError as exc:
                raise engine_exportreq.ExportRequestError(
                    "chart_model_invalid", "invalid chart source reference", {}
                ) from exc
        inventory, restored = _inspect_chart_source(
            file_id, path, axes_guess=True, **source_options
        )
    except engine_exportreq.ExportRequestError as exc:
        status = 409 if exc.code in ("chart_source_changed", "chart_engine_mismatch") else 422
        return jsonify({"code": exc.code, "error": exc.message}), status
    except engine_pool.WorkerError as exc:
        return jsonify({"code": exc.code, "error": str(exc)}), 503
    if restored is not None:
        inventory = {**inventory, "restored_chart": restored}
    return jsonify(inventory)


_CHART_SPAWN_TIMEOUT_S = 90
_CHART_SOURCE_UNSET = object()


def _chart_scaffold_via_worker(
    model: dict,
    frame: dict,
    *,
    render_profile: str | None = None,
    patches: list | None = None,
    legend: list | None = None,
    outline_text: bool = False,
) -> dict:
    """用项目 worker 解释器跑一次脚手架子进程（无脚本、无会话、用完即弃）。

    解释器解析走 `pool.resolve_worker_python` 的既有优先级（项目环境决定论）；
    matplotlib 缺失/坏环境时错误以稳定码上抛，不静默换内置 runtime。
    ``legend``（N4）：绑定合同的 legend 块，非空时透传给 worker——worker 端
    用同一个 validate_legend_spec 再核一遍，不信任父进程。
    """
    import base64

    from .engine import chartprocess

    root = require_project()
    req = {"model": model, "frame": frame, "salt": "tavotto"}
    if render_profile is not None:
        req.update(render_profile=render_profile, patches=patches or [])
    if legend:
        req["legend"] = legend
    if outline_text:
        req["outline_text"] = True
    payload = chartprocess.run_request(root, req, timeout=_CHART_SPAWN_TIMEOUT_S)
    if not payload.get("ok"):
        raise engine_pool.WorkerError(
            payload.get("error", ""), code=payload.get("code") or "svg_scaffold_invalid"
        )
    result = {
        "fragment": base64.b64decode(payload["fragment_b64"]),
        "facts": payload.get("facts", {}),
        "engine": payload.get("engine", {}),
    }
    for key in (
        "manifest",
        "roles",
        "gid_roles",
        "coordinates",
        "svg_members",
        "paint_order_overrides",
        "warnings",
        "unrestored",
    ):
        if key in payload:
            result[key] = payload[key]
    return result


def _chart_engine_identity() -> dict:
    """worker 解释器里的计算环境身份（probe 子进程，零渲染）。"""
    from .engine import chartprocess

    try:
        payload = chartprocess.run_request(
            require_project(), {"probe": True}, timeout=_CHART_SPAWN_TIMEOUT_S
        )
    except engine_pool.WorkerError as exc:
        if exc.code == "svg_scaffold_invalid":
            raise engine_pool.WorkerError(str(exc), code="chart_engine_unavailable") from exc
        raise
    if not payload.get("ok"):
        raise engine_pool.WorkerError(
            payload.get("error", ""), code=payload.get("code") or "chart_engine_unavailable"
        )
    return payload["engine"]


@app.post("/api/svg/chart/bind")
def api_svg_chart_bind():
    """显式建模确认（ADR 0182，SG06/10）：校准证据 + 系列选择 → 模型 + 绑定。

    只做判据与产物，不落盘、不执行用户脚本；自包含包先核对声明式冷重放。
    """

    from .engine import chartbind, chartmodel

    body = request.get_json(silent=True) or {}
    file_id = body.get("file", "")
    if not isinstance(file_id, str) or not file_id:
        return jsonify({"code": "svg_scene_invalid", "error": "file is required"}), 422
    inspected_digest = body.get("scene_digest")
    if not isinstance(inspected_digest, str) or not inspected_digest:
        return jsonify({"code": "chart_model_invalid", "error": "scene_digest is required"}), 422
    path = None if "chart_source" in body else safe_resolve(file_id)
    if path is not None and path.suffix.lower() not in SVG_EXT:
        return jsonify({"code": "svg_scene_invalid", "error": "not an SVG file"}), 422
    try:
        scene, _restored = _inspect_chart_source(
            file_id,
            path,
            **({"chart_source": body["chart_source"]} if "chart_source" in body else {}),
        )
    except engine_exportreq.ExportRequestError as exc:
        status = 409 if exc.code in ("chart_source_changed", "chart_engine_mismatch") else 422
        return jsonify({"code": exc.code, "error": exc.message}), status
    except engine_pool.WorkerError as exc:
        return jsonify({"code": exc.code, "error": str(exc)}), 503
    if inspected_digest != scene["scene_digest"]:
        return jsonify(
            {"code": "chart_source_changed", "error": "chart source changed since inspection"}
        ), 409
    try:
        engine = _chart_engine_identity()
        result = chartbind.build_model_and_binding(
            {
                **{k: v for k, v in body.items() if k not in {"file", "chart_source"}},
                "nodes": scene["nodes"],
            },
            engine_identity=engine,
        )
    except engine_pool.WorkerError as exc:
        return jsonify({"code": exc.code, "error": str(exc)}), 503
    except chartbind.BindError as exc:
        return jsonify({"code": exc.code, "error": exc.detail}), 422
    except chartmodel.ChartModelError as exc:
        # legend 合同等绑定级判据在 chartmodel.validate_binding 里拒绝（闭集/
        # 唯一性/值域）；给 422 的稳定码，不落成 500。
        return jsonify({"code": exc.code, "error": exc.detail}), 422
    return jsonify(result)


@dataclasses.dataclass(frozen=True)
class _ChartSnapshot:
    file_id: str
    path: Path
    source_sha256: str
    source_svg: bytes
    input_svg: bytes
    chart: dict
    scene: dict
    svg: bytes
    facts: dict
    engine: dict
    render_revision: str
    render_profile: str
    overrides: list = dataclasses.field(default_factory=list)
    manifest: dict | None = None
    composition: dict | None = None
    render_frame: dict | None = None


def _read_chart_source(path: Path) -> bytes:
    from .rendercore.svgcheck import SVGBudget

    limit = SVGBudget().max_bytes
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise engine_exportreq.ExportRequestError(
            "svg_resource_limit", "SVG byte budget exceeded", {}
        )
    return data


def _read_chart_input(
    file_id: str,
    path: Path | None = None,
    *,
    chart_source: object = _CHART_SOURCE_UNSET,
    scene_digest: str | None = None,
    source_storage: Path | None = None,
) -> tuple[Path, bytes]:
    """明确附件引用不借原文件补缺；所有消费者读取同一份精确INPUT。"""
    if chart_source is _CHART_SOURCE_UNSET:
        path = path if path is not None else safe_resolve(file_id)
        if path.suffix.lower() not in SVG_EXT:
            raise engine_exportreq.ExportRequestError("svg_scene_invalid", "not an SVG file", {})
        return path, _read_chart_source(path)
    from .engine import documentassets

    try:
        saved = documentassets.load_source(
            # 与 `_freeze_document_sources` 同一根：项目 `tavottofile/`，未打开
            # 项目时数据目录 `layouts/`。附件由这份文档自己的根派生，不借别的项目。
            source_storage if source_storage is not None else project_layout_dir(),
            chart_source,
            source_id=file_id,
            scene_digest=scene_digest,
        )
    except documentassets.DocumentAssetError as exc:
        raise engine_exportreq.ExportRequestError(exc.code, exc.detail, {}) from exc
    return saved.path, saved.input_svg


def _assert_chart_source(path: Path, expected: str) -> None:
    try:
        current = hashlib.sha256(_read_chart_source(path)).hexdigest()
    except (OSError, engine_exportreq.ExportRequestError) as exc:
        raise engine_exportreq.ExportRequestError(
            "chart_source_changed", "chart source became unavailable", {}
        ) from exc
    if current != expected:
        raise engine_exportreq.ExportRequestError(
            "chart_source_changed", "chart source changed", {}
        )


def _inspect_chart_source(
    file_id: str,
    path: Path | None,
    *,
    chart_source: object = _CHART_SOURCE_UNSET,
    axes_guess: bool = False,
) -> tuple[dict, dict | None]:
    """绑定与恢复使用原场景身份；自包含包必须先通过实际重放。"""
    from . import chartbundle, svgaxes, svgscene
    from .engine import chartprofile

    path, source = _read_chart_input(file_id, path, chart_source=chart_source)
    try:
        bundle = chartbundle.extract_chart(source)
        if bundle is None:
            inventory = svgscene.scene_inventory(source)
            # 新图：检视时顺手猜绘图区与两轴刻度给对话框预填（猜不出就不带这个键；绑定那一步不重算）
            guess = svgaxes.guess_axes(source) if axes_guess else None
            return ({**inventory, "axes_guess": guess} if guess else inventory), None
    except (chartbundle.ChartBundleError, svgscene.SceneError) as exc:
        raise engine_exportreq.ExportRequestError(exc.code, exc.detail, {}) from exc
    if bundle.render_profile == chartprofile.LEGACY_PROFILE:
        snapshot = _render_chart_snapshot(
            file_id,
            bundle.chart,
            **({"chart_source": chart_source} if chart_source is not _CHART_SOURCE_UNSET else {}),
        )
    else:
        snapshot = _render_chart_snapshot(
            file_id,
            bundle.chart,
            render_profile=bundle.render_profile,
            overrides=bundle.overrides,
            **({"chart_source": chart_source} if chart_source is not _CHART_SOURCE_UNSET else {}),
        )
    if snapshot.source_sha256 != hashlib.sha256(source).hexdigest():
        raise engine_exportreq.ExportRequestError(
            "chart_source_changed", "chart source changed during inspection", {}
        )
    inventory = snapshot.scene
    if bundle.render_profile != chartprofile.LEGACY_PROFILE:
        inventory = {
            **inventory,
            "restored_render": {
                "render_profile": snapshot.render_profile,
                "overrides": snapshot.overrides,
            },
        }
    return inventory, snapshot.chart


def _render_chart_snapshot(
    file_id: str,
    chart: dict,
    *,
    render_profile: str | None = None,
    overrides: object = (),
    chart_source: object = _CHART_SOURCE_UNSET,
    source_storage: Path | None = None,
    outline_text: bool = False,
) -> _ChartSnapshot:
    """预览/导出唯一计算入口：源字节、模型、绑定、环境与组合属于同一版本。"""
    from . import chartbundle, svgcompose, svgscene
    from .engine import chartmodel, chartprofile
    from .rendercore.svgcheck import parse_svg, strip_matplotlib_doctype

    try:
        profile = chartprofile.validate_profile(
            chartprofile.LEGACY_PROFILE if render_profile is None else render_profile
        )
        edits = chartprofile.validate_overrides(overrides, render_profile=profile)
        if not isinstance(chart, dict) or set(chart) != {"model", "binding"}:
            raise chartprofile.ChartProfileError("chart_model_invalid", "invalid chart field set")
    except chartprofile.ChartProfileError as exc:
        raise engine_exportreq.ExportRequestError(exc.code, exc.detail, {}) from exc
    if chart_source is not _CHART_SOURCE_UNSET:
        try:
            chartmodel.validate_model(chart["model"])
            chartmodel.validate_binding(chart["binding"], chart["model"])
        except chartmodel.ChartModelError as exc:
            raise engine_exportreq.ExportRequestError(exc.code, exc.detail, {}) from exc
    path, original = _read_chart_input(
        file_id,
        chart_source=chart_source,
        scene_digest=chart["model"].get("scene_digest")
        if isinstance(chart["model"], dict)
        else None,
        **({"source_storage": source_storage} if source_storage is not None else {}),
    )
    source_sha = hashlib.sha256(original).hexdigest()
    try:
        bundle = chartbundle.extract_chart(original)
        source = bundle.source_svg if bundle is not None else original
        scene = svgscene.scene_inventory(source)
        chartmodel.validate_model(chart["model"])
        chartmodel.validate_binding(chart["binding"], chart["model"])
        root = parse_svg(strip_matplotlib_doctype(source))
        scene_node_ids = set(svgscene.build_node_index(root))
        view_box = scene["view_box"] or [0.0, 0.0, scene["w_pt"] * 96 / 72, scene["h_pt"] * 96 / 72]
        frame = {
            "view_box": view_box,
            "w_pt": scene["w_pt"],
            "h_pt": scene["h_pt"],
            "preserve": root.get("preserveAspectRatio"),
        }

        def state_identity(state, requested_profile, requested_edits):
            base = chartmodel.panel_identity(
                chartmodel.SOURCE_DECLARATIVE,
                scene["scene_digest"],
                state["model"],
                state["binding"],
            )
            revision = chartprofile.identity(base, requested_profile, requested_edits)
            if chart_source is not _CHART_SOURCE_UNSET:
                revision = chartmodel.digest_of(
                    {"chart_revision": revision, "input_sha256": source_sha}
                )
            return revision

        def replay(state: dict, requested_profile, requested_edits, *, outline_text=False):
            model, binding = state["model"], state["binding"]
            chartmodel.validate_model(model)
            chartmodel.validate_binding(binding, model)
            chartmodel.verify_scene(binding, scene["scene_digest"], scene_node_ids)
            if requested_profile == chartprofile.LEGACY_PROFILE:
                if binding.get("legend"):
                    # legacy 组合器没有真图例能力（不创建 Legend、不放置 legend
                    # role）：带着 legend 合同静默忽略它 = 图例凭空消失的半接，
                    # 不许发生。native 组合的半接由下面的 composed 闸兜住。
                    raise engine_exportreq.ExportRequestError(
                        "chart_render_unsupported",
                        "the legacy render profile cannot honor a legend binding",
                        {},
                    )
                # 保留既有两参调用及历史renderer：v1可见图摘要依赖其精确输出。
                result = _chart_scaffold_via_worker(model, frame)
            else:
                result = _chart_scaffold_via_worker(
                    model,
                    frame,
                    render_profile=requested_profile,
                    patches=requested_edits,
                    outline_text=outline_text,
                    # N4：legend 合同随 binding 走——脚手架据此创建真图例。
                    **({"legend": binding["legend"]} if binding.get("legend") else {}),
                )
            actual = result.get("engine") or {}
            for key in ("matplotlib", "numpy"):
                if model["engine"].get(key) and actual.get(key) != model["engine"][key]:
                    raise engine_exportreq.ExportRequestError(
                        "chart_engine_mismatch", f"engine {key} does not match the model", {}
                    )
            _assert_chart_source(path, source_sha)
            if requested_profile in chartprofile.NATIVE_PROFILES:
                combined = svgcompose.compose_native_scene(
                    source, binding, result, model, outline_text=outline_text
                )
                composition = combined.get("composition") or {}
                if (
                    composition.get("composed") is not True
                    or not isinstance(combined.get("manifest"), dict)
                    or result.get("warnings")
                    or result.get("unrestored")
                    or combined.get("warnings")
                    or combined.get("unrestored")
                ):
                    raise engine_exportreq.ExportRequestError(
                        "chart_render_unsupported",
                        "chart scene has no verified final editable representation",
                        {},
                    )
                svg = combined["svg"]
                result = {**result, "manifest": combined["manifest"], "composition": composition}
            else:
                svg = svgcompose.compose_scene(
                    source, binding, result["fragment"], model, origin=(view_box[0], view_box[1])
                )
            return svg, result

        # 先用包内保存的 SVG 表示验证冷重放；PNG 才用 worker 的字形轮廓。
        if bundle is not None:
            verified_svg, verified_result = replay(
                bundle.chart, bundle.render_profile, bundle.overrides
            )
            chartbundle.verify_replay(bundle, verified_svg)
            if not outline_text and state_identity(chart, profile, edits) == state_identity(
                bundle.chart, bundle.render_profile, bundle.overrides
            ):
                composed, scaffold = verified_svg, verified_result
            else:
                composed, scaffold = replay(chart, profile, edits, outline_text=outline_text)
        else:
            composed, scaffold = replay(chart, profile, edits, outline_text=outline_text)
    except (
        chartbundle.ChartBundleError,
        svgscene.SceneError,
        chartmodel.ChartModelError,
        chartprofile.ChartProfileError,
        svgcompose.ComposeError,
    ) as exc:
        raise engine_exportreq.ExportRequestError(exc.code, exc.detail, {}) from exc
    _assert_chart_source(path, source_sha)
    revision = state_identity(chart, profile, edits)
    return _ChartSnapshot(
        file_id,
        path,
        source_sha,
        source,
        original,
        chart,
        scene,
        composed,
        scaffold["facts"],
        scaffold.get("engine") or {},
        revision,
        profile,
        edits,
        scaffold.get("manifest"),
        scaffold.get("composition"),
        (scaffold.get("manifest") or {}).get("render_frame"),
    )


@app.post("/api/svg/chart/compute")
def api_svg_chart_compute():
    """按模型重算绑定区域（ADR 0182，SG07/10）：场景核对 → 脚手架 → 组合。

    场景字节变了（`chart_source_mismatch`/`chart_node_missing`）一律拒绝；
    引擎身份与模型合同不符报 `chart_engine_mismatch`；原文件零改动。
    """
    from .engine import chartmodel

    body = request.get_json(silent=True) or {}
    file_id = body.get("file", "")
    model, binding = body.get("model"), body.get("binding")
    if (
        not isinstance(file_id, str)
        or not file_id
        or not isinstance(model, dict)
        or not isinstance(binding, dict)
    ):
        return jsonify(
            {"code": "svg_scene_invalid", "error": "file/model/binding are required"}
        ), 422
    try:
        if "previous_chart" in body:
            from .engine import chartprofile

            try:
                edits = chartprofile.validate_overrides(
                    body.get("overrides", ()),
                    render_profile=body.get("render_profile", chartprofile.LEGACY_PROFILE),
                )
                chartprofile.validate_rebound_edit_ownership(
                    body["previous_chart"], {"model": model, "binding": binding}, edits
                )
            except chartprofile.ChartProfileError as exc:
                raise engine_exportreq.ExportRequestError(exc.code, exc.detail, {}) from exc
        snapshot = _render_chart_snapshot(
            file_id,
            {"model": model, "binding": binding},
            render_profile=body.get("render_profile"),
            overrides=body.get("overrides", ()),
            **({"chart_source": body["chart_source"]} if "chart_source" in body else {}),
        )
    except engine_exportreq.ExportRequestError as exc:
        status = 409 if exc.code in ("chart_source_changed", "chart_engine_mismatch") else 422
        return jsonify({"code": exc.code, "error": exc.message}), status
    except engine_pool.WorkerError as exc:
        return jsonify({"code": exc.code, "error": str(exc)}), 503
    return jsonify(
        {
            "svg": snapshot.svg.decode("utf-8"),
            "facts": snapshot.facts,
            "scene_digest": snapshot.scene["scene_digest"],
            "render_revision": snapshot.render_revision,
            "model_digest": chartmodel.digest_of(model),
            "binding_digest": chartmodel.digest_of(binding),
            "engine": snapshot.engine,
            **({"manifest": snapshot.manifest} if snapshot.manifest is not None else {}),
        }
    )


def _api_chart_render_body(body, *, png: bool = False):
    """声明式图表消费现有渲染响应合同，不选择或执行任何用户脚本。"""
    import base64

    from .engine import chartprofile, previewbudget
    from .rendercore.pdfwriter import WriterError
    from .rendercore.renderhost import RenderChildError
    from .rendercore.svgir import SVGIRError

    rel_id = body.get("id")
    if not isinstance(rel_id, str) or not rel_id:
        return jsonify({"code": "chart_model_invalid", "error": "id is required"}), 422
    # A的来源驱动重建与B的显式声明式计算不能在一次请求里互相冒充。
    _refuse_artifact_policy(body.get("source_policy"), body.get("expected_source"))
    if (
        not isinstance(body.get("render_profile", chartprofile.NATIVE_PROFILE), str)
        or body.get("render_profile", chartprofile.NATIVE_PROFILE)
        not in chartprofile.NATIVE_PROFILES
    ):
        return jsonify({"code": "chart_model_unsupported", "error": "native profile required"}), 422
    width = None
    with_manifest = body.get("with_manifest", False)
    if png:
        if not isinstance(with_manifest, bool):
            return jsonify(
                {"code": "invalid_preview_options", "error": "invalid with_manifest"}
            ), 400
        try:
            want_w = int(body.get("w", 800))
        except (TypeError, ValueError):
            return jsonify({"code": "invalid_width", "error": "w must be an integer"}), 400
        width = next((b for b in RENDER_BUCKETS if b >= want_w), RENDER_BUCKETS[-1])
    else:
        raw_dpi = body.get("preview_dpi")
        try:
            preview_dpi = int(raw_dpi) if raw_dpi is not None else None
        except (TypeError, ValueError):
            return jsonify({"code": "invalid_preview_dpi", "error": "invalid preview_dpi"}), 400
        if preview_dpi is not None and preview_dpi <= 0:
            return jsonify({"code": "invalid_preview_dpi", "error": "invalid preview_dpi"}), 400
    started = time.perf_counter()
    try:
        snapshot = _render_chart_snapshot(
            rel_id,
            body.get("chart"),
            render_profile=body.get("render_profile", chartprofile.NATIVE_PROFILE),
            overrides=body.get("patches", []),
            outline_text=png,
            **({"chart_source": body["chart_source"]} if "chart_source" in body else {}),
        )
        if png:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix="chart-preview-", dir=CACHE_DIR) as temp:
                directory = Path(temp)
                canonical, notes = _chart_canonical(snapshot, directory)
                target = directory / "preview.png"
                pdfbackend.render_preview_png(canonical.path, width, target)
                pixels = target.read_bytes()
            _assert_chart_source(snapshot.path, snapshot.source_sha256)
            response = (
                jsonify(
                    png=base64.b64encode(pixels).decode("ascii"),
                    manifest=snapshot.manifest,
                    chart_revision=snapshot.render_revision,
                    **({"warnings": notes} if notes else {}),
                )
                if with_manifest
                else Response(pixels, mimetype="image/png")
            )
        else:
            count = (snapshot.composition or {}).get("svg_elements")
            mode, reason = previewbudget.resolve_mode(
                svg_bytes=len(snapshot.svg),
                plan_demands_raster=(
                    isinstance(count, int) and count > previewbudget.TOTAL_VECTOR_NODE_BUDGET
                ),
            )
            payload = {
                "rev": int(snapshot.render_revision[:12], 16),
                "chart_revision": snapshot.render_revision,
                "manifest": snapshot.manifest,
                "warnings": [],
                "unrestored": 0,
                "preview": previewbudget.metadata(
                    svg_bytes=len(snapshot.svg), mode=mode, reason=reason, estimated_nodes=count
                ),
                "timings": {"total_ms": round((time.perf_counter() - started) * 1000, 3)},
            }
            if body.get("inline_svg") and mode != previewbudget.MODE_RASTER:
                payload["svg"] = snapshot.svg.decode("utf-8")
            _assert_chart_source(snapshot.path, snapshot.source_sha256)
            response = jsonify(payload)
    except engine_exportreq.ExportRequestError as exc:
        status = 409 if exc.code in ("chart_source_changed", "chart_engine_mismatch") else 422
        return jsonify({"code": exc.code, "error": exc.message}), status
    except engine_pool.WorkerError as exc:
        status = 422 if exc.code.startswith("chart_manifest_") else 503
        return jsonify({"code": exc.code, "error": str(exc)}), status
    except (SVGIRError, WriterError, RenderChildError) as exc:
        return jsonify({"code": exc.code, "error": str(exc)}), 422
    response.headers["Cache-Control"] = "no-store"
    return response


def _original_rerender(formats) -> bool:
    """原图范围：所选格式要不要让 `_resolve_panel_source` 有脚本就重渲染（哪怕没有 override）。

    要 EPS 且不要 SVG 时才重画（SVG 走快照那条路）；前端预检 `embedsDiskBitmap` 与它同源。
    """
    return engine_exportroute.original_rerender(formats)


def _resolve_panel_source(
    o: dict,
    dpi: int,
    sink: list | None = None,
    out_dir: Path | None = None,
    *,
    rerender: bool = False,
    artifact_source=None,
) -> Path:
    """面板对象 → 待嵌入的源文件路径。带 override 的 ⚡ 面板先由引擎按全质量
    重渲染成临时 PDF，导出的永远是矢量而不是画布上的预览位图。

    `rerender=True`：**有脚本就重渲染，哪怕没有 override**。同一次作业里还要
    出 EPS 时用它——EPS 只能由 worker 现画（见 `_serialize_figure`），若 PDF/PNG
    仍取磁盘上那份旧产物，两个格式就出自两个时刻的脚本（「一个作业 = 一份
    快照」被破坏，ADR 0031 §3）。没有脚本的图仍取磁盘文件，EPS 那一项自己报
    `eps_needs_script`。

    `sink` 收集 worker 的 warnings（哪些 override 没写进去）。导出**不因此
    中断**——用户要的成图已经出来了，但不能像以前那样把它们直接扔掉：
    「导出的图和画布上不一样」必须有个说法。

    runtime 面板（ADR 0013）**永远由当次权威 worker 渲染**：没有磁盘原件可
    嵌，也**绝不拿 materialized cache 的旧文件冒充最新结果**——worker 起不
    来就让错误如实抛出（先重新运行，而不是拿旧图交差）。

    ### `out_dir`：中间那份 PDF 必须是**这次作业私有**的

    重渲染出来的 PDF 原来落在 `worker.export_dir/<stem>.pdf` —— 一个**按图名
    共享**的路径。worker 调用本身是串行的，但锁在调用返回时就放开了，而调用方
    还要接着去打开/栅格化那个文件：两次导出（两个标签页、两套 override）打同
    一张图时，后一次的 worker 会在前一次读它的过程中把它覆盖掉，于是第一次
    **静默拿到了别人那套 override 的图**（PR #214 第五轮评审）。

    给了 `out_dir`（导出作业自己的临时目录）就写进去，各写各的。**不给就退回
    共享路径**：那是老调用点的行为，一个字节没动。
    """
    rel_id = str(o.get("id", ""))
    overrides = o.get("overrides") or []
    if engine_runtimeasset.is_runtime_id(rel_id):
        # runtime 素材没有磁盘原件，**永远**由 worker 现画
        return _serialize_figure(
            rel_id,
            overrides,
            "pdf",
            dpi,
            sink,
            out_dir,
            **_artifact_kwargs(artifact_source),
        )
    try:
        path = safe_resolve(o["id"])
    except tiffprobe.UnsupportedTiff as exc:
        raise _export_tiff_error(exc) from exc
    except NotFound as exc:
        # 作业里没有 HTTP 响应可回：`abort(404)` 原样冒出去会变成 export_failed + werkzeug 的英文原话，
        # 界面只能给必败的「重试」。图不在了 = 结构化 source_missing + figure，界面据此给「重新找到这张图」
        raise engine_exportreq.ExportRequestError(
            "source_missing", "这张图的源文件现在不可用", {"figure": rel_id}
        ) from exc
    if engine_exportroute.wants_execution(runtime=False, overrides=overrides, rerender=rerender):
        rendered = _serialize_figure(
            rel_id,
            overrides,
            "pdf",
            dpi,
            sink,
            out_dir,
            **_artifact_kwargs(artifact_source),
        )
        if rendered is not None:
            path = rendered
    return path


def _export_tiff_error(exc: tiffprobe.UnsupportedTiff) -> engine_exportreq.ExportRequestError:
    """导出作业里没有 HTTP 响应可回：范围之外的 TIFF 换成作业自己的结构化失败，code 原样带过去。"""
    return engine_exportreq.ExportRequestError(exc.code, exc.message, exc.params)


def _serialize_figure(
    rel_id: str,
    overrides: list,
    fmt: str,
    dpi: int,
    sink: list | None = None,
    out_dir: Path | None = None,
    *,
    artifact_source=None,
    existing_only: bool = False,
    expect_receipt_id: str | None = None,
    source_path_required: bool = True,
    figure_origin=None,
) -> Path | None:
    """让引擎按 `fmt` **直接序列化**一张图（matplotlib `savefig`，worker 侧）。

    这是「谁来渲染」那扇门（`_engine_worker` / `_safe_worker` →
    `enginesession.resolve()`）在导出路上的**唯一**调用点：画布合成与原图导出
    重渲染中间 PDF 走它，EPS（ADR 0046：父进程没有 PostScript 写入器，EPS 只能
    从这里出）也走它。这里曾经是两段各自 `pool.get()` 的复制品，于是同一张
    native 图「预览是 native 的、画布导出是 safe 的」——两张不一样的图。

    磁盘面板在注册表里没有脚本时回 `None`（调用方决定是退回磁盘文件还是报
    `eps_needs_script`）；runtime 素材解析不到由 `_engine_worker` 直接 404。
    `sink` 收 worker 的 warnings（哪些 override 没写进去），前缀是面板 id。
    """
    rendered = _serialize_figure_with_worker(
        rel_id,
        overrides,
        fmt,
        dpi,
        sink,
        out_dir,
        **_artifact_kwargs(artifact_source),
        **({"existing_only": True} if existing_only else {}),
        **({"expect_receipt_id": expect_receipt_id} if expect_receipt_id else {}),
        **({"source_path_required": False} if not source_path_required else {}),
        **({"figure_origin": figure_origin} if figure_origin is not None else {}),
    )
    return rendered[0] if rendered is not None else None


class FigureIdentityChanged(Exception):
    """导出要用的活 Figure 已经不是调用方核过的那一次执行（期间重跑了脚本）：不交出去，不换 Figure 凑数。"""


class _FigureOriginError(engine_pool.WorkerError):
    """A historical input is invalid or has no admitted live execution."""

    def __init__(self, message, *, invalid=False):
        super().__init__(message, code="bad_request" if invalid else "svg_source_unavailable")
        self.http_status = 400 if invalid else 409


@app.errorhandler(_FigureOriginError)
def _figure_origin_error(exc):
    return jsonify(_worker_error_payload(exc)), exc.http_status


def _figure_origin_request(body):
    """Validate the input contract before current-file selection or worker lookup."""
    if "figure_origin" not in body:
        return None
    if not isinstance(body.get("id"), str) or not body["id"]:
        raise _FigureOriginError("A historical Figure source id is required.", invalid=True)
    if any(
        key in body
        for key in (
            "chart",
            "chart_source",
            "source_policy",
            "expected_source",
            "confirmed_reconstruction_sha256",
        )
    ):
        raise _FigureOriginError("Historical and current source selections conflict.", invalid=True)
    from .engine import svgstore

    try:
        return svgstore.validate_origin(body["figure_origin"], source_id=body.get("id"))
    except (ValueError, TypeError, RecursionError) as exc:
        raise _FigureOriginError("Invalid historical Figure input.", invalid=True) from exc


@dataclasses.dataclass(frozen=True)
class _FigureOriginSession:
    """A request-local proof; all selection remains in the original resolver."""

    origin: dict
    ctx: object
    state: dict
    worker: object
    script: str
    entry: str
    stem: str
    receipt: object
    execution_id: str
    snapshot_epoch: int | None
    adopted: bool = False

    def check(self):
        ledger = self.ctx.svg_executions
        with ledger.lock:
            state = ledger.get(self.state["owner"])
            if (
                current_ctx() is not self.ctx
                or state is not self.state
                or state["unknown"]
                or state["worker"] is not self.worker
                or state["execution_id"] != self.execution_id
                or self.receipt.receipt_id not in state["receipts"]
            ):
                raise _FigureOriginError("The historical Figure execution is no longer current.")
        candidate = engine_enginesession.resolve(
            project_root=str(self.ctx.path),
            script=self.script,
            entry=self.entry,
            stem=self.stem,
            execution_profile=self.receipt.profile,
            existing_only=True,
            existing_worker=self.worker,
        )
        if candidate is not self.worker or _svg_worker_ctx(candidate) is not self.ctx:
            raise _FigureOriginError("The historical Figure instance is unavailable.")
        guard = (
            self.worker._figure_lock
            if engine_enginesession.is_native(self.worker)
            else contextlib.nullcontext()
        )
        with guard:
            actual_id = (
                self.worker.execution_id
                if engine_enginesession.is_native(self.worker)
                else self.worker.last_build_execution_id
            )
            if (
                actual_id != self.execution_id
                or (
                    self.snapshot_epoch is not None
                    and self.worker.snapshot_epoch != self.snapshot_epoch
                )
                or _execution_receipt(self.worker, self.script).receipt_id
                != self.receipt.receipt_id
            ):
                raise _FigureOriginError("The historical Figure execution changed.")

    def call(self, method, *args, **kwargs):
        self.check()
        kwargs["expected_execution_id"] = self.execution_id
        if self.snapshot_epoch is not None:
            kwargs["expected_snapshot_epoch"] = self.snapshot_epoch
        try:
            result = getattr(self.worker, method)(self.stem, *args, **kwargs)
        except engine_pool.WorkerError as exc:
            if exc.code == "svg_source_unavailable":
                raise _FigureOriginError(str(exc)) from exc
            raise
        self.check()
        return result


def _document_panel_render_profile(obj: dict) -> str | None:
    """The persisted coordinate contract of a document panel.

    前端把 `chartFrame`（renderProfile + originPt）存进文档面板；导出请求
    用扁平的 `chart_render_profile`。两处都认：显式值优先，缺字段 = 旧文档
    维持 /1（由调用方决定缺省）。
    """
    flat = obj.get("chart_render_profile")
    if flat is not None:
        return str(flat)
    frame = obj.get("chartFrame")
    if isinstance(frame, dict) and frame.get("renderProfile") is not None:
        return str(frame["renderProfile"])
    return None


def _figure_origin_record(rel_id, origin):
    """Shared origin validation and archived-pair load for every origin consumer."""
    from .engine import svgstore

    try:
        origin = svgstore.validate_origin(origin, source_id=rel_id)
    except (ValueError, TypeError, RecursionError) as exc:
        raise _FigureOriginError("Invalid historical Figure input.", invalid=True) from exc
    if not engine_runtimeasset.is_runtime_id(rel_id):
        safe_resolve(rel_id, require_file=False)
    ctx = current_ctx()
    record = svgstore.load_document_snapshot(
        ctx.path,
        origin["snapshot"],
        source_id=rel_id,
        patch_hash=engine_patchspec.patch_hash(origin["patches"]),
        remap_fingerprint=engine_inputremap.fingerprint(ctx.path),
        storage_root=_svg_storage_root(ctx.path),
    )
    if record is None:
        raise _FigureOriginError("The historical Figure input cannot be verified.")
    return origin, ctx, record


def _figure_origin_sessions(origin, ctx, record, rel_id, states, *, adopted=False):
    """Unique live worker sessions owning this exact archived pair, per state."""
    matches = []
    for state in states:
        worker = state["worker"]
        script = state["owner"]["script"]
        if engine_projectenv.contained_path(ctx.path, script) is None:
            continue
        if (
            _svg_worker_ctx(worker) is not ctx
            or _svg_worker_owner(worker, script) != state["owner"]
        ):
            continue
        native = engine_enginesession.is_native(worker)
        guard = worker._figure_lock if native else contextlib.nullcontext()
        with guard:
            rcpt = _execution_receipt(worker, script)
            if (
                rcpt.receipt_id != record["receipt"]["receipt_id"]
                or rcpt.public_identity() != record["receipt"]["receipt_identity"]
                or rcpt.generation != record["receipt"]["generation"]
            ):
                continue
            descriptors = [
                desc
                for desc in rcpt.descriptors
                if desc.get("script") == script
                and desc.get("execution_profile") == rcpt.profile
                and (
                    desc.get("asset_id") == rel_id
                    or desc.get("original_artifact") == rel_id
                    or rel_id in (desc.get("artifacts") or [])
                )
            ]
            identities = {(d.get("stem"), d.get("entry")) for d in descriptors}
            if len(identities) != 1:
                continue
            stem, entry = next(iter(identities))
            if not isinstance(stem, str) or not stem or not isinstance(entry, str) or not entry:
                continue
            matches.append(
                _FigureOriginSession(
                    origin,
                    ctx,
                    state,
                    worker,
                    script,
                    entry,
                    stem,
                    rcpt,
                    state["execution_id"],
                    worker.snapshot_epoch if native else None,
                    adopted,
                )
            )
    return matches


def _admit_figure_origin(rel_id, origin):
    """Exact immutable input P plus the actual live receipt authorize applying Q."""
    origin, ctx, record = _figure_origin_record(rel_id, origin)
    owner = record.get("execution_owner")
    ledger = ctx.svg_executions
    with ledger.lock:
        # Legacy references have no owner field. Only a unique actual receipt
        # and its observed descriptors may establish that missing provenance.
        states = [ledger.get(owner)] if owner is not None else list(ledger.owners.values())
        states = [
            state
            for state in states
            if state is not None
            and not state["unknown"]
            and record["receipt"]["receipt_id"] in state["receipts"]
        ]
    matches = _figure_origin_sessions(origin, ctx, record, rel_id, states)
    if len(matches) != 1:
        raise _FigureOriginError("No unique live execution owns the historical Figure input.")
    selected = matches[0]
    selected.check()
    return selected


def _verify_replayed_figure_pair(frozen, record):
    """The replay must reproduce the archived pair: canonical SVG digest first,
    then the write-back pixel gate. A drifted script never adopts (PR03:
    先重放 P 并核几何/像素/文字；核不上整体拒绝、零正文)."""
    from .rendercore import svgcheck

    companion = frozen.svg
    archived_svg = record.get("svg")
    if companion is not None and archived_svg is not None:
        try:
            fresh_svg = Path(companion.path).read_bytes()
        except OSError:
            fresh_svg = b""
        if fresh_svg and (
            svgcheck.canonical_digest(fresh_svg) == svgcheck.canonical_digest(archived_svg)
        ):
            return
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="figure-origin-verify-", dir=CACHE_DIR) as temporary:
        directory = Path(temporary)
        archived_pdf = directory / "archived.pdf"
        archived_pdf.write_bytes(record["pdf"])
        archived_png = directory / "archived.png"
        pdfbackend.render_preview_png(archived_pdf, REPLAY_PIXEL_WIDTH, archived_png)
        replay_png = directory / "replay.png"
        pdfbackend.render_preview_png(Path(frozen.path), REPLAY_PIXEL_WIDTH, replay_png)
        if archived_png.read_bytes() == replay_png.read_bytes():
            return
        metrics = pdfbackend.compare_png(archived_png, replay_png)
        exceeded = {
            key: metrics.get(key)
            for key, tol in REPLAY_PIXEL_TOL.items()
            if _f(metrics.get(key)) is not None and _f(metrics.get(key)) > tol
        }
        if metrics.get("ok", False) and not exceeded:
            return
        LOG.warning(
            "Figure origin cold replay diverged from its archived pair: %s（阈值 %s）",
            metrics,
            REPLAY_PIXEL_TOL,
        )
        raise _FigureOriginError("The historical Figure input no longer matches its archived pair.")


def _replay_figure_origin(rel_id, origin, record, ctx):
    """Cold start only: re-execute the archived input along the same
    authorization chain as an ordinary runtime render (the user's explicit
    render request), verify the replay reproduces the archived pair, then adopt
    the new receipt for this session. The old receipt is never faked; the
    response echoes the adopted origin so the frontend can re-point its
    persisted input through its own transaction."""
    owner = record.get("execution_owner")
    if owner is None:
        # Legacy references carry no execution identity: nothing to replay.
        raise _FigureOriginError("No unique live execution owns the historical Figure input.")
    sink = []
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="figure-origin-replay-", dir=CACHE_DIR) as temporary:
        # Start AND build the worker first: the export-grade serializer only
        # accepts an existing built session (existing_only refuses cold
        # workers), and building is exactly the ordinary runtime authorization
        # chain executing the user code once.
        # 归档回执自己说它是 safe 还是 native：冷回放必须按那一档解析，
        # 不能对磁盘面板一律走 safe（native 离线时由 resolve 拒绝，不静默降级）。
        profile = record["receipt"].get("profile")
        archived_profile = (
            {"execution_profile": profile}
            if profile
            in (
                engine_enginesession.PROFILE_SAFE,
                engine_enginesession.PROFILE_NATIVE,
            )
            else {}
        )
        replay_worker, _replay_stem = _engine_worker(rel_id, **archived_profile)
        replay_worker.ensure_built()
        frozen = _execution_source(
            {"id": rel_id, "overrides": origin["patches"]},
            engine_exportreq.PPI_DEFAULT,
            sink,
            Path(temporary),
            include_svg=True,
            **archived_profile,
        )
        if frozen is None:
            raise _FigureOriginError("The historical Figure input cannot be replayed.")
        _verify_replayed_figure_pair(frozen, record)
        # Activate the replayed pair so the adopted reference resolves for every
        # later consumer of (source, patch hash); the save returns its ref.
        saved = _save_svg_snapshot(
            frozen,
            project_root=ctx.path,
            execution_owner=owner,
            activate=True,
        )
    if saved is None or not saved.get("snapshot_ref"):
        raise _FigureOriginError("The historical Figure input cannot be verified.")
    adopted = {
        "version": 1,
        "snapshot": saved["snapshot_ref"],
        "patches": origin["patches"],
    }
    ledger = ctx.svg_executions
    with ledger.lock:
        state = ledger.get(owner)
    if state is None or state["unknown"]:
        raise _FigureOriginError("No unique live execution owns the historical Figure input.")
    worker = state["worker"]
    script = state["owner"]["script"]
    if engine_enginesession.is_native(worker):
        execution_id = getattr(worker, "execution_id", None)
    else:
        execution_id = _execution_receipt(worker, script).instance
    if not ledger.admit(owner, worker, execution_id, frozen.receipt["receipt_id"]):
        raise _FigureOriginError("No unique live execution owns the historical Figure input.")
    record_view = {"receipt": frozen.receipt, "execution_owner": owner}
    matches = _figure_origin_sessions(adopted, ctx, record_view, rel_id, [state], adopted=True)
    if len(matches) != 1:
        raise _FigureOriginError("No unique live execution owns the historical Figure input.")
    selected = matches[0]
    selected.check()
    return selected


def _figure_origin_render_session(rel_id, origin, *, artifact_source):
    """Render-endpoint origin admission with the cold-replay adoption path.

    A live unique session admits exactly as everywhere else. A cold process
    (the owner has never executed here) replays the archived input through the
    ordinary render authorization chain and adopts the replayed receipt after
    verification. A ledger state that exists without this receipt is a
    retirement: rejected, no replay, no adoption.
    """
    origin, ctx, record = _figure_origin_record(rel_id, origin)
    owner = record.get("execution_owner")
    ledger = ctx.svg_executions
    with ledger.lock:
        owner_state = ledger.get(owner) if owner is not None else None
        candidates = [owner_state] if owner is not None else list(ledger.owners.values())
        states = [
            state
            for state in candidates
            if state is not None
            and not state["unknown"]
            and record["receipt"]["receipt_id"] in state["receipts"]
        ]
    matches = _figure_origin_sessions(origin, ctx, record, rel_id, states)
    if len(matches) == 1:
        selected = matches[0]
        selected.check()
        return selected
    if owner_state is not None or owner is None:
        # The owner executed here and this pair's receipt is no longer current
        # (or the reference carries no execution identity): a retirement, not a
        # cold start.
        raise _FigureOriginError("No unique live execution owns the historical Figure input.")
    return _replay_figure_origin(rel_id, origin, record, ctx)


class _FigureSerialization(tuple):
    """The existing three-value result plus the receipt frozen around export."""

    def __new__(cls, path, worker, script, receipt):
        result = super().__new__(cls, (path, worker, script))
        result.receipt = receipt
        return result


def _serialize_figure_with_worker(
    rel_id: str,
    overrides: list,
    fmt: str,
    dpi: int,
    sink: list | None = None,
    out_dir: Path | None = None,
    *,
    artifact_source=None,
    include_svg: bool = False,
    snapshot_only: bool = False,
    existing_only: bool = False,
    expect_receipt_id: str | None = None,
    svg_text: bool = False,
    source_path_required: bool = True,
    figure_origin=None,
    execution_profile: str | None = None,
) -> tuple[Path, object, str] | None:
    """`_serialize_figure` 的本体：多回 `(路径, worker-like, 脚本)`——候选后端的执行侧源解析器要拿
    worker 装配回执（`engine/receipt`），旧调用方只取路径。"""
    origin_session = (
        _admit_figure_origin(rel_id, figure_origin) if figure_origin is not None else None
    )
    if origin_session is not None:
        if artifact_source is not None:
            raise _FigureOriginError(
                "Historical and current source selections conflict.", invalid=True
            )
        worker, stem, script = origin_session.worker, origin_session.stem, origin_session.script
    elif include_svg or existing_only:
        worker, stem = _engine_worker(
            rel_id,
            existing_only=True,
            **_artifact_kwargs(artifact_source),
            **({"source_path_required": False} if not source_path_required else {}),
            **({"execution_profile": execution_profile} if execution_profile is not None else {}),
        )
        if worker is None:
            return None
        info = current_registry().for_stem(stem)
        script = str(info["script"]) if info else ""
    elif artifact_source is not None:
        worker, stem = _engine_worker(
            rel_id,
            artifact_source=artifact_source,
            **({"execution_profile": execution_profile} if execution_profile is not None else {}),
        )
        script = str(current_registry().for_stem(stem)["script"])
    elif engine_runtimeasset.is_runtime_id(rel_id):
        worker, stem = _engine_worker(
            rel_id,
            **({"execution_profile": execution_profile} if execution_profile is not None else {}),
        )
        info = _resolve_runtime_asset(rel_id)
        script = str(info["script"]) if info else ""
    else:
        path = safe_resolve(rel_id)
        stem, info = _disk_panel(path)
        if info is None:
            return None
        script = str(info["script"])
        if execution_profile is not None:
            worker, _ = _engine_worker(rel_id, execution_profile=execution_profile)
        else:
            worker = _safe_worker(info["script"], info["entry"], stem)

    def assert_expected_execution() -> None:
        # 调用方（SVG 素材的 EPS）核过的是「某一次执行」的绑定：拿到 worker 之后、导出前后各核一次回执，
        # 期间发生过重跑就不是那张图了（回执含 execution id，同一 worker 的再次 build 也不同）
        if (
            expect_receipt_id is not None
            and _execution_receipt(worker, script).receipt_id != expect_receipt_id
        ):
            raise FigureIdentityChanged(rel_id)

    assert_expected_execution()
    tmp = _panel_render_target(worker, stem, out_dir, fmt)
    svg_path = tmp.with_suffix(".svg") if include_svg else None
    companion_args = (
        {
            "svg_path": str(svg_path),
            "require_built": True,
            "snapshot_only": snapshot_only,
        }
        if svg_path is not None
        else {}
    )
    if (include_svg or existing_only) and artifact_source is not None:
        _assert_artifact_current(artifact_source)
        if not isinstance(getattr(worker, "_validated_artifact_probe", None), dict) or getattr(
            worker, "_validated_artifact_probe", None
        ) != getattr(worker, "last_build_artifact_probe", None):
            raise engine_artifactcontext.ArtifactContextError(
                "capture_incomplete", "Export requires the already admitted Figure snapshot."
            )
    if existing_only:
        companion_args["require_built"] = True
    text_svg = tmp.with_suffix(".text.svg") if (svg_text and svg_path is not None) else None
    if svg_text:
        # 「按原图导出」的 SVG 默认保留文字（ADR 0144）：独立的一路 `svg.fonttype=none`，只写成品，
        # 不碰画布预览与 #1185 等价证人的 path 基准字节。旧 worker（签名里没有这两个字段）整体回退为轮廓。
        if fmt == engine_exportreq.FORMAT_SVG:
            companion_args.update(_supported_export_kwargs(worker, svg_fonttype="none"))
        elif text_svg is not None:
            companion_args.update(_supported_export_kwargs(worker, svg_text_path=str(text_svg)))
    native_receipt = (
        origin_session.receipt
        if origin_session is not None
        else (
            _execution_receipt(worker, script) if engine_enginesession.is_native(worker) else None
        )
    )
    if origin_session is not None:
        resp = origin_session.call("export", overrides, str(tmp), fmt, dpi, **companion_args)
    elif artifact_source is None or include_svg or existing_only:
        resp = worker.export(stem, overrides, str(tmp), fmt, dpi, **companion_args)
    else:
        worker, stem, resp = _engine_attempt(
            rel_id,
            worker,
            stem,
            lambda wk, st: wk.export(st, overrides, str(tmp), fmt, dpi, **companion_args),
            artifact_source=artifact_source,
        )
    assert_expected_execution()
    if (
        native_receipt is not None
        and _execution_receipt(worker, script).receipt_id != native_receipt.receipt_id
    ):
        raise engine_exportreq.ExportRequestError(
            "export_render_failed",
            f"{rel_id}: Figure changed during export",
            {
                "id": rel_id,
                "name": _export_figure_name(rel_id),
                "reason": "Figure changed during export",
            },
        )
    if include_svg or existing_only:
        _assert_artifact_current(artifact_source)
    # 导出途中改了指认（ADR 0106 §五）：这份文件是按旧位置的数据画的——不交出去（409 可重试）
    # （后台导出作业里没有请求上下文：项目根取会话自己的 `figures_dir`）
    if getattr(worker, "figures_dir", None):
        with engine_inputremap.landing(
            worker.figures_dir, getattr(worker, "remap_generation", None)
        ):
            pass
    if svg_path is not None:
        svg_info = resp.get("svg") or {}
        try:
            # Only the same-command acknowledgement establishes a companion.
            if svg_info.get("path") != str(svg_path):
                raise ValueError(
                    (resp.get("svg_error") or {}).get("message", "SVG companion unavailable")
                )
            _normalize_worker_svg(svg_path, svg_info)
        except (ValueError, OSError, engine_exportreq.ExportRequestError) as exc:
            # SVG capability/safety failures are per-format. The canonical PDF
            # already succeeded and remains available to PDF/PNG/TIFF outputs.
            svg_path.unlink(missing_ok=True)
            if sink is not None:
                sink.append(f"{rel_id}: SVG unavailable: {str(exc)[:200]}")
    elif fmt == engine_exportreq.FORMAT_SVG:
        try:
            _normalize_worker_svg(tmp)
        except engine_exportreq.ExportRequestError as exc:
            # 闸只认字节、不认图：这里补上是哪张图（`id` 给前端定位，`name` 给文案）
            exc.params = {"id": rel_id, **exc.params}
            raise _name_export_failure(exc)
        if companion_args.get("svg_fonttype") == "none":
            _extend_text_svg_families(tmp)
    if fmt == engine_exportreq.FORMAT_PDF and tmp.is_file():
        # matplotlib 把 .otf（CFF）字体写进 TrueType 槽：交出去之前换成真 TrueType（摸底 T-003）
        engine_artifactinspect.normalize_worker_pdf(tmp)
    if text_svg is not None:
        info = resp.get("svg_text") or {}
        try:
            if "svg_text_path" not in companion_args or info.get("path") != str(text_svg):
                raise ValueError("no text variant acknowledged")
            _normalize_worker_svg(text_svg, info)
            _extend_text_svg_families(text_svg)
        except (ValueError, OSError, engine_exportreq.ExportRequestError):
            # 成品的文字版是可选的：缺了就用 path 版如实交（text_policy=outlines）
            text_svg.unlink(missing_ok=True)
    if sink is not None:
        for w in resp.get("warnings") or []:
            msg = f"{rel_id}: {w}"
            if msg not in sink:
                sink.append(msg)
    if native_receipt is not None:
        return _FigureSerialization(tmp, worker, script, native_receipt)
    return tmp, worker, script


def _normalize_worker_svg(path: Path, expected: dict | None = None) -> None:
    engine_artifactinspect.normalize_worker_svg(path, expected)


def _supported_export_kwargs(worker, **wanted) -> dict:
    """只把 worker 的 `export` 签名里**有**的新字段带上（加字段协议：旧的 / 假的 worker 回退为轮廓）。"""
    import inspect

    try:
        params = inspect.signature(worker.export).parameters
    except (TypeError, ValueError):
        return {}
    if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return dict(wanted)
    return {k: v for k, v in wanted.items() if k in params}


def _extend_text_svg_families(path: Path) -> None:
    """matplotlib 文字里的批准族名补上回退链（`rendercore/svgfonts` 唯一出处）；用户自己的字体不动。"""
    from .rendercore import svgfonts

    raw = Path(path).read_text(encoding="utf-8")
    extended = svgfonts.extend_matplotlib_families(raw)
    if extended != raw:
        Path(path).write_text(extended, encoding="utf-8", newline="")


def _execution_receipt(worker, script: str):
    """worker-like → 回执：池里的 worker 用它自己的账本（`receipt.from_worker`），native 会话按描述符
    元数据重建（`receipt.from_native_session`）。两半缺一半就是 `partial`，不补不猜。

    U09（ADR 0070）：导出路上的回执与准备接口的回执**同一份账**——`grant` 是这个项目此刻的授权记录
    （`workdir.grant_for`），`binding` 是此刻按会话的 cwd 档算的数据绑定（`databinding.binding_for`）；
    回执把它与会话 build 那一刻观察到的输入对，数据在出图之后被改过的话 `binding_check.matched=False`
    如实写着（热态 Figure 是明确的旧快照，04 §3——普通导出照常，不自动重算）。
    """
    if engine_enginesession.is_native(worker):
        root = str(getattr(worker, "project_root", "") or "")
        grant = engine_workdir.grant_for(root) if root else None
        return engine_receipt.from_native_session(worker, script, grant=grant)
    spec = worker.spec
    resp = {
        "descriptors": list(getattr(worker, "last_build_descriptors", None) or []),
        "runtime": getattr(worker, "last_build_runtime", None),
        **(
            {"execution_id": worker.last_build_execution_id}
            if hasattr(worker, "last_build_execution_id")
            else {}
        ),
    }
    binding = None
    if script:
        try:
            binding = engine_databinding.binding_for(
                Path(spec.project_root) / engine_figcapture.normalize_relative_script(script),
                spec.project_root,
                spec.cwd_mode,
            )
        except (OSError, ValueError):  # 绑定算不出来就不带（回执如实少一段，不猜）
            binding = None
    return engine_receipt.from_worker(
        worker,
        resp,
        control_plane=engine_pool.control_plane_of(worker),
        grant=engine_workdir.grant_for(spec.project_root),
        binding=binding,
    )


def _execution_source(
    obj: dict,
    dpi: int,
    sink: list | None,
    out_dir: Path | None,
    *,
    artifact_source=None,
    include_svg: bool = False,
    snapshot_only: bool = False,
    with_text_svg: bool = False,
    execution_profile: str | None = None,
):
    """候选后端的执行侧源：带 override / runtime 素材的面板 → 当次权威 worker 现画的 PDF +
    **回执**（`origin=execution`，`receipt_id` / `receipt_identity` / `patch_hash` 进 RenderPlan 的
    资源身份）。「谁来渲染」仍只有 `_serialize_figure_with_worker` 这一扇门。

    没有脚本的磁盘面板带着 override 走到这里 = 画不出用户看到的那张图：抛 `source_needs_execution`
    而不是退回磁盘原件（那是「拿旧文件冒充本次执行」，RC-017）。

    `execution_profile` 只由归档出处的冷回放传：重放后的第二次取会话（`include_svg` 那条）
    也必须按回执的档位解析，不能退回磁盘面板默认的 safe。
    """
    from .rendercore import sources as rc_sources

    rel_id = str(obj.get("id", ""))
    overrides = obj.get("overrides") or []
    reference = obj.get("figure_snapshot")
    origin = _figure_origin_request(obj)
    if engine_exportroute.executes_from_snapshot(has_reference=reference is not None):
        saved = _load_svg_snapshot(rel_id, overrides, out_dir, reference=reference)
        if saved is None:
            raise engine_exportreq.ExportRequestError(
                "svg_snapshot_missing",
                f"{rel_id}: the saved Figure snapshot no longer matches this source or edit.",
                {"id": rel_id},
            )
        if origin is not None:
            # 保存的输出版本不是历史输入的授权：出处必须仍有唯一活执行，
            # 且两者指向同一次执行（同一份不可变配对）。
            try:
                _admit_figure_origin(rel_id, origin)
            except engine_pool.WorkerError as exc:
                raise engine_exportreq.ExportRequestError(
                    exc.code, str(exc), {"id": rel_id}
                ) from exc
            if saved.receipt.get("receipt_id") != origin["snapshot"]["receiptId"]:
                raise engine_exportreq.ExportRequestError(
                    "bad_request",
                    "Historical and saved Figure inputs conflict.",
                    {"id": rel_id},
                )
        return saved
    try:
        rendered = _serialize_figure_with_worker(
            rel_id,
            overrides,
            "pdf",
            dpi,
            sink,
            out_dir,
            **_artifact_kwargs(artifact_source),
            **({"include_svg": True, "snapshot_only": snapshot_only} if include_svg else {}),
            **({"svg_text": True} if include_svg and with_text_svg else {}),
            **({"figure_origin": origin} if origin is not None else {}),
            **({"execution_profile": execution_profile} if execution_profile is not None else {}),
        )
    except engine_pool.WorkerError as exc:
        if origin is not None:
            raise engine_exportreq.ExportRequestError(exc.code, str(exc), {"id": rel_id}) from exc
        if (
            origin is None
            and include_svg
            and getattr(exc, "code", None) == "svg_source_unavailable"
        ):
            saved = _load_svg_snapshot(rel_id, overrides, out_dir)
            if saved is not None:
                return saved
        LOG.error("导出失败: %s 重渲染出错: %s", rel_id, exc)
        raise engine_exportreq.ExportRequestError(
            "export_render_failed",
            f"{rel_id} 重渲染失败: {exc}",
            {"id": rel_id, "name": _export_figure_name(rel_id), "reason": str(exc)},
        ) from exc
    if rendered is None and include_svg and origin is None:
        saved = _load_svg_snapshot(rel_id, overrides, out_dir)
        if saved is not None:
            return saved
    if rendered is None and include_svg:
        raise engine_exportreq.ExportRequestError(
            "svg_snapshot_missing",
            f"{rel_id}: no verified SVG snapshot; explicitly run this source before exporting SVG.",
            {"id": rel_id},
        )
    if rendered is None:
        raise rc_sources.SourceError(
            "source_needs_execution",
            f"{rel_id}：带 override 但注册表里没有它的脚本，画不出画布上的那张图",
            {"figure": rel_id},
        )
    path, worker, script = rendered
    rcpt = getattr(rendered, "receipt", None) or _execution_receipt(worker, script)
    art = engine_receipt.source_artifact_for(
        rcpt,
        path,
        source_id=rel_id,
        patch_hash=engine_patchspec.patch_hash(overrides),
    )
    companion = None
    if include_svg and Path(path).with_suffix(".svg").is_file():
        svg_path = Path(path).with_suffix(".svg")
        svg_art = engine_receipt.source_artifact_for(
            rcpt,
            svg_path,
            source_id=rel_id,
            patch_hash=engine_patchspec.patch_hash(overrides),
        )
        companion = rc_sources.FrozenSource(svg_art, svg_path, rcpt.public_facts())
    text_variant = None
    text_path = Path(path).with_suffix(".text.svg")
    if companion is not None and with_text_svg and text_path.is_file():
        # 同一次命令的「保留文字」成品：同回执 / 同 generation / 同 patch_hash（`svg_text_representation` 再核）
        text_art = engine_receipt.source_artifact_for(
            rcpt,
            text_path,
            source_id=rel_id,
            patch_hash=engine_patchspec.patch_hash(overrides),
        )
        text_variant = rc_sources.FrozenSource(text_art, text_path, rcpt.public_facts())
    frozen = rc_sources.FrozenSource(
        artifact=art,
        path=Path(path),
        receipt=rcpt.public_facts(),
        svg=companion,
        svg_text=text_variant,
    )
    if companion is not None:
        try:
            _save_svg_snapshot(
                frozen,
                execution_owner=_svg_worker_owner(worker, script),
                **_svg_input_archive_kwargs(getattr(rcpt, "captured_input_archive", None)),
            )
        except (ValueError, OSError):
            LOG.info("Cannot persist export-grade SVG snapshot", exc_info=True)
    return frozen


def _svg_storage_root(project_root) -> Path:
    """Export-grade project assets follow the existing project store convention."""
    from .engine import svgstore

    root = Path(project_root).resolve()
    store = engine_config.project_store_dir(root)
    target = store / svgstore.STORE_DIRNAME
    if store.is_symlink() or target.is_symlink() or not target.resolve().is_relative_to(root):
        raise ValueError("unsafe project Figure snapshot directory")
    return target


def _svg_input_archive_kwargs(archive):
    """Forward a private checked attachment without changing default call shapes."""
    return {} if archive is None else {"captured_input_archive": archive}


def _save_svg_snapshot(
    frozen,
    *,
    static_sha256=None,
    project_root=None,
    execution_owner=None,
    captured_input_archive=None,
    activate: bool = False,
):
    """Persist a full-quality, verified pair separately from preview caches."""
    from .engine import svgstore
    from .rendercore.sources import read_frozen

    companion = frozen.svg_representation()
    if companion is None:
        return
    root = project_root if project_root is not None else require_project()
    pdf = read_frozen(frozen)
    svg = read_frozen(companion)

    def save():
        return svgstore.save(
            root,
            frozen.artifact.source_id,
            frozen.artifact.patch_hash,
            pdf=pdf,
            svg=svg,
            artifact=frozen.artifact.to_payload(),
            receipt=frozen.receipt,
            static_sha256=static_sha256,
            execution_owner=execution_owner,
            remap_fingerprint=engine_inputremap.fingerprint(root),
            storage_root=_svg_storage_root(root),
            # 缺省调用形状逐字不变（看护：test_svg_input_capture_handoff 的精确 kwargs）
            **({"activate": True} if activate else {}),
            **_svg_input_archive_kwargs(captured_input_archive),
        )

    try:
        return save()
    except svgstore.SnapshotBudgetExceeded:
        # 项目里的导出快照满了：回收没有任何文档 / 版本引用的旧变体再试一次；
        # 引用扫不全就一个都不删，照旧报满（细则「项目配对存储与不可变 archive」）。
        if not _reclaim_svg_snapshots(root, incoming_bytes=len(pdf) + len(svg)):
            raise
        return save()


#: 正在冻结、尚未落盘的文档正文：同一次保存里前一个面板刚写下的引用还不在磁盘上，
#: 回收必须把它算作「被引用」。
_SVG_PENDING_DOCUMENT: contextvars.ContextVar = contextvars.ContextVar(
    "svg_pending_document", default=None
)
_SVG_REFERENCE_SCAN_MAX_FILES = 20000
_SVG_REFERENCE_SCAN_MAX_FILE_BYTES = 128 * 1024 * 1024
_SVG_REFERENCE_SCAN_MAX_BYTES = 512 * 1024 * 1024  # 持全部文档锁扫，远短于 30 s 锁等待
_SVG_REFERENCE_ID = re.compile(rb"(?<![0-9a-f])[0-9a-f]{64}(?![0-9a-f])")


def _svg_reference_corpus(root: Path) -> frozenset[bytes] | None:
    """已存文档里出现过的 64 位十六进制串（快照 ID 的候选）；扫不全返回 None（调用方据此不删）。

    不按键名解析（`figureSnapshot` / `figure_origin` / 版本里的整份文档……），快照 ID 作为独立的
    十六进制串出现就算被引用：宁可多留，不误删。版本时间线里只有**自动检查点**不算引用
    （维护者 2026-11-24 裁决：它们每两分钟一条、最多上百条，算的话长时间编辑大图会再次占满）；
    命名 / 手动 / 时刻节点照算，读不懂的版本按原始字节保守地算。
    """
    from .engine import svgstore

    store = engine_config.project_store_dir(root)
    snapshot_dir = store / svgstore.STORE_DIRNAME
    versions_dirs = {store / "versions", LAYOUT_DIR / engine_documents.VERSIONS_DIRNAME}
    found: set[bytes] = set()
    pending = _SVG_PENDING_DOCUMENT.get()
    if pending is not None:
        found.update(_SVG_REFERENCE_ID.findall(json.dumps(pending).encode("utf-8")))
    budget = {"files": 0, "bytes": 0}

    def admit(size: int) -> bool:
        budget["files"] += 1
        budget["bytes"] += size
        return (
            budget["files"] <= _SVG_REFERENCE_SCAN_MAX_FILES
            and size <= _SVG_REFERENCE_SCAN_MAX_FILE_BYTES
            and budget["bytes"] <= _SVG_REFERENCE_SCAN_MAX_BYTES
        )

    try:
        for base in (store, Path(root) / "canvases", LAYOUT_DIR):
            if not base.is_dir():
                continue
            for directory, dirnames, filenames in os.walk(base, onerror=_raise_walk_error):
                here = Path(directory)
                if here == snapshot_dir or snapshot_dir in here.parents:
                    dirnames[:] = []
                    continue
                if here in versions_dirs:
                    dirnames[:] = []
                    if not _svg_version_references(here, found, admit):
                        return None
                    continue
                for name in filenames:
                    if ".json" not in name:
                        continue
                    path = here / name
                    try:
                        size = path.stat().st_size
                    except FileNotFoundError:
                        continue
                    if not admit(size):
                        return None
                    try:
                        found.update(_SVG_REFERENCE_ID.findall(path.read_bytes()))
                    except FileNotFoundError:
                        continue
    except OSError:
        return None
    return frozenset(found)


def _svg_version_references(versions_dir: Path, found: set, admit) -> bool:
    """版本时间线（旧单文件与 `.vx` 新存储）里非自动检查点的引用；超出扫描预算返回 False。

    读哪边只认 `versionstore.has_store` 的权威判据（迁移被打断时旧文件仍是权威）；判不了、
    索引读不懂、某条信封读不出就把那部分按原始字节保守地算。列目录 / 读文件的 `OSError`
    一律往上抛，由调用方折成「扫不全」（不删）。
    """

    def raw(path: Path) -> bool:
        try:
            data = path.read_bytes()
        except FileNotFoundError:
            return True
        if not admit(len(data)):
            return False
        found.update(_SVG_REFERENCE_ID.findall(data))
        return True

    def envelopes(store_root: Path) -> bool:
        directory = store_root / engine_versionstore.ENVELOPE_DIR
        try:
            names = sorted(os.listdir(directory))  # 列不出（权限 / I/O）照抛，不折成空
        except FileNotFoundError:
            return True
        return all(raw(directory / name) for name in names if name.endswith(".json"))

    def entry(version) -> bool:
        if isinstance(version, dict) and engine_versionstore.kind(version) == "auto":
            return True
        data = json.dumps(version).encode("utf-8")
        if not admit(len(data)):
            return False
        found.update(_SVG_REFERENCE_ID.findall(data))
        return True

    def legacy(path: Path) -> bool:
        try:
            data = engine_documents.loads_document(path.read_bytes())
        except FileNotFoundError:
            return True
        except (engine_documents.DocumentError, ValueError):
            return raw(path)
        versions = data.get("versions") if isinstance(data, dict) else None
        if not isinstance(versions, list):
            return raw(path)
        return all(entry(version) for version in versions)

    suffix = engine_versionstore.STORE_SUFFIX
    names = os.listdir(versions_dir)
    doc_ids = {name[: -len(suffix)] for name in names if name.endswith(suffix)}
    doc_ids |= {name[:-5] for name in names if name.endswith(".json")}
    for doc_id in sorted(doc_ids):
        store_root = engine_versionstore.store_dir(versions_dir, doc_id)
        legacy_path = versions_dir / f"{doc_id}.json"
        try:
            authority = engine_versionstore.has_store(versions_dir, doc_id)
        except engine_versionstore.VersionStoreError:
            authority = None
        if authority is None:
            if not (raw(legacy_path) and envelopes(store_root)):
                return False
            continue
        if not authority:
            # 旧文件是权威；迁移被打断时已复制的信封也保守地算
            if not (legacy(legacy_path) and envelopes(store_root)):
                return False
            continue
        try:
            index = engine_versionstore.list_index(versions_dir, doc_id)
        except (engine_versionstore.VersionStoreError, ValueError):
            index = None
        if index is None:
            if not envelopes(store_root):
                return False
            continue
        for meta in index["entries"]:
            if engine_versionstore.kind(engine_versionstore.public_entry(meta)) == "auto":
                continue
            try:
                version = engine_versionstore.read(versions_dir, doc_id, meta["id"])
            except (engine_versionstore.VersionStoreError, ValueError):
                if not raw(engine_versionstore._meta_path(store_root, meta)):
                    return False
                continue
            if not entry(version):
                return False
    return True


def _raise_walk_error(error: OSError) -> None:
    raise error


#: 回收不出空间后多久内不再扫文档（每次编辑都会保存，满了又回收不动时别每次都扫两遍）
_SVG_RECLAIM_BACKOFF_SECONDS = 300.0
_SVG_RECLAIM_BACKOFF: dict[str, float] = {}
_SVG_RECLAIM_THREADS: dict[str, threading.Thread] = {}
_SVG_RECLAIM_BACKOFF_LOCK = threading.Lock()


def _reclaim_svg_snapshots(root, *, incoming_bytes: int) -> int:
    """满额时回收一次；任何失败都只记日志、返回 0，调用方照旧抛原来的满额错误。

    扫描引用到删除持全部文档锁，与文档 / 版本提交互斥。本线程正持着文档锁（保存时冻结快照）
    就不能在这里等——改由后台线程回收、这次返回 0，下一次保存即可写进去。
    """
    key = str(Path(root).resolve())
    with _SVG_RECLAIM_BACKOFF_LOCK:
        if time.monotonic() < _SVG_RECLAIM_BACKOFF.get(key, 0.0):
            return 0
        if _holds_document_lock():
            running = _SVG_RECLAIM_THREADS.get(key)
            if running is None or not running.is_alive():
                thread = threading.Thread(
                    target=_reclaim_svg_snapshots_now,
                    args=(Path(root), incoming_bytes),
                    name="svg-snapshot-reclaim",
                    daemon=True,
                )
                _SVG_RECLAIM_THREADS[key] = thread
                thread.start()
            return 0
    return _reclaim_svg_snapshots_now(Path(root), incoming_bytes)


def _reclaim_svg_snapshots_now(root: Path, incoming_bytes: int) -> int:
    from .engine import svgstore

    key = str(root.resolve())
    removed = 0
    try:
        with _all_document_locks():
            corpus = _svg_reference_corpus(root)
            if corpus is None:
                LOG.info(
                    "Figure snapshot store is full; reference scan incomplete, nothing reclaimed"
                )
            else:
                removed = svgstore.reclaim(
                    _svg_storage_root(root),
                    referenced=lambda snapshot_id: snapshot_id.encode("ascii") in corpus,
                    incoming_bytes=incoming_bytes,
                )
                LOG.info(
                    "Figure snapshot store was full; reclaimed %d unreferenced variants", removed
                )
    except Exception:
        LOG.info("Figure snapshot store is full; reclaim failed", exc_info=True)
        removed = 0
    if not removed:
        with _SVG_RECLAIM_BACKOFF_LOCK:
            _SVG_RECLAIM_BACKOFF[key] = time.monotonic() + _SVG_RECLAIM_BACKOFF_SECONDS
    return removed


def _wait_svg_reclaim(timeout: float = 60.0) -> None:
    """等后台回收线程结束（测试与进程收尾用）。"""
    with _SVG_RECLAIM_BACKOFF_LOCK:
        threads = list(_SVG_RECLAIM_THREADS.values())
    for thread in threads:
        thread.join(timeout)


def _svg_worker_owner(worker, script=None):
    spec = getattr(worker, "spec", None)
    if engine_enginesession.is_native(worker):
        actual_script = getattr(worker, "execution_script", None)
        if not actual_script or (script is not None and script != actual_script):
            return None
        script = actual_script
        if getattr(worker, "owned", None) is None and getattr(worker, "arg_count", 0):
            return None  # Terminal argv has no verified persistent config identity.
    else:
        script = script or getattr(spec, "target", "")
    return engine_svgexecution.owner(script, getattr(spec, "run_config", None) or None)


def _svg_worker_ctx(worker):
    root = getattr(getattr(worker, "spec", None), "project_root", None) or getattr(
        worker, "project_root", None
    )
    if not root:
        return None
    with _PROJECT_LOCK:
        return PROJECTS.get(_project_id(Path(root)))


def _svg_execution_observed(worker, execution_id):
    """Actual user-code start, including errors/zero outputs and in-flight runs."""
    from .engine import svgstore

    if not getattr(worker, "execution_replaces_current", True):
        return
    ctx, identity = _svg_worker_ctx(worker), _svg_worker_owner(worker)
    if ctx is None or identity is None:
        return
    state = ctx.svg_executions.observe(
        identity, execution_id, engine_pool.execution_started_ns(execution_id), worker
    )
    if state is None:
        return
    # Publish the owner immediately: archive I/O can fail or take time, and must
    # not leave an in-flight old Figure export authorized in either UI or API.
    worker.figure_snapshot_invalidation = ctx.svg_executions.fact(state)
    sse_publish(
        "figure.snapshot_invalidated", {"pj": ctx.id, **worker.figure_snapshot_invalidation}
    )
    try:
        rows = svgstore.source_records_for_owner(
            ctx.path,
            identity["script"],
            identity["run_config"],
            storage_root=_svg_storage_root(ctx.path),
        )
        with ctx.svg_executions.lock:
            if ctx.svg_executions.get(identity) is not state:
                return
            for row in rows:
                if row["receipt_id"] not in state["receipts"]:
                    state["retired_receipts"].add(row["receipt_id"])
            # Owner matching covers runtime and new static refs. Late archive
            # evidence names old receipts, never globally revokes a source name
            # which may already hold this execution's fresh saved reference.
            worker.figure_snapshot_invalidation = ctx.svg_executions.fact(state)
            sse_publish(
                "figure.snapshot_invalidated", {"pj": ctx.id, **worker.figure_snapshot_invalidation}
            )
    except (OSError, ValueError):
        LOG.info("Cannot enumerate retired Figure snapshots", exc_info=True)


engine_pool.register_execution_observer(_svg_execution_observed)


def _svg_execution_result(worker):
    """Reconcile even workers which probe retired after an unsuccessful attempt."""
    if worker is None or not getattr(worker, "execution_replaces_current", True):
        return {}
    if not engine_enginesession.is_native(worker):
        execution_id = engine_pool.refresh_execution(worker)
        ctx, identity = _svg_worker_ctx(worker), _svg_worker_owner(worker)
        if ctx is not None and identity is not None and execution_id:
            state = ctx.svg_executions.get(identity)
            if (
                state is None
                or state["started_ns"] < engine_pool.execution_started_ns(execution_id)
                or (
                    state["execution_id"] == execution_id
                    and not hasattr(worker, "figure_snapshot_invalidation")
                )
            ):
                _svg_execution_observed(worker, execution_id)
    if getattr(worker, "execution_observation_unknown", False):
        ctx, identity = _svg_worker_ctx(worker), _svg_worker_owner(worker)
        if ctx is not None and identity is not None:
            ctx.svg_executions.uncertain(
                identity, worker, getattr(worker, "execution_unknown_started_ns", 0)
            )
    fact = getattr(worker, "figure_snapshot_invalidation", None)
    if fact is not None and fact.get("scope") == "owner":
        ctx, identity = _svg_worker_ctx(worker), _svg_worker_owner(worker)
        state = ctx.svg_executions.get(identity) if ctx is not None else None
        if (
            state is None
            or state["unknown"]
            or state["worker"] is not worker
            or state["execution_id"] != fact["execution_id"]
        ):
            return {}
    return {"figure_snapshot_invalidation": fact} if fact is not None else {}


def _figure_execution_evidence(
    worker, *, source_id, script, patches, resp, dispatch_worker, generation, native_epoch
):
    """本次响应所属执行的正面证据；任何一项不成立就返回 `None`。

    只回答「哪个执行、按哪份**原序** P 画出了这次响应」。不替代完整来源校验，
    也不把 ledger 里别的 receipt 借给这次响应：缺证据就是缺证据，调用方只省略字段。
    """
    if dispatch_worker is not worker:
        return None
    if not isinstance(resp, dict):
        return None
    execution_id = resp.get("execution_id")
    if not engine_executionfact.valid_id(execution_id):
        return None
    if not isinstance(source_id, str) or not source_id:
        return None
    identity = _svg_worker_owner(worker, script)
    ctx = _svg_worker_ctx(worker)
    if identity is None or ctx is None:
        return None
    native = engine_enginesession.is_native(worker)
    if native:
        # 同一屏障代次：continue / 迟到 / 新 barrier 都不能借当前代次签旧响应。
        if (
            native_epoch is None
            or worker.execution_id != execution_id
            or worker.snapshot_epoch != native_epoch
            or worker.state != engine_nativesession.BARRIER
        ):
            return None
    elif (
        generation is None
        or worker.generation != generation
        or getattr(worker, "last_build_execution_id", None) != execution_id
        or getattr(worker, "execution_observation_unknown", False)
    ):
        return None
    receipt = _execution_receipt(worker, script)
    if not receipt.receipt_id or receipt.runtime_rejected:
        return None
    # safe/Workerd 的 instance 就是执行事实；native 是 `session_id:epoch`，两套身份
    # 各按各的原口径比较，不混成一个 eid 公式。
    expected_instance = f"{worker.session_id}:{native_epoch}" if native else execution_id
    if receipt.instance != expected_instance:
        return None
    state = ctx.svg_executions.get(identity)
    if (
        state is None
        or state["unknown"]
        or state["worker"] is not worker
        or state["execution_id"] != execution_id
    ):
        return None
    return {
        "version": 1,
        "sourceId": source_id,
        "receiptId": receipt.receipt_id,
        "executionOwner": {"script": identity["script"], "run_config": identity["run_config"]},
        "patchHash": engine_patchspec.patch_hash(patches),
    }


def _svg_expected_receipt(root, source_id):
    ctx = _request_ctx()
    # Persisted preview metadata can be stale after a failed new capture too.
    # It never positively authorizes an unknown execution after restart.
    if ctx is not None and ctx.path.resolve() == Path(root).resolve():
        native = ctx.svg_snapshot_native_sources.get(source_id)
        if native is not None:
            session, script = native
            # Continue/detach and this read share the native Figure lock. A
            # saved reference cannot race past a successful release of user code.
            with session._figure_lock:
                return _execution_receipt(session, script).receipt_id
        return ctx.svg_snapshot_receipts.get(source_id)
    return None


def _svg_legacy_runtime_owner(root, source_id):
    """Positive old-runtime provenance for revocation only, never cold authority."""
    if not engine_runtimeasset.is_runtime_id(source_id):
        return None
    info = _resolve_runtime_asset(source_id)
    if info is None:
        meta = engine_runtimeasset.load_metadata(root, source_id) or {}
        desc = meta.get("descriptor")
        if not isinstance(desc, dict):
            return None
        try:
            if (
                engine_figcapture.runtime_asset_id(
                    desc.get("script"), desc.get("stem"), desc.get("run_config") or ""
                )
                != source_id
            ):
                return None
        except (TypeError, ValueError):
            return None
        info = desc
    return engine_svgexecution.owner(info.get("script"), info.get("run_config") or None)


def _svg_snapshot_matches_current(
    root, source_id, record, *, explicit=False, static=False, exporting=False
) -> bool:
    if record is None:
        return False
    ctx = _request_ctx()
    archived_owner = record.get("execution_owner")
    identity = archived_owner or _svg_legacy_runtime_owner(root, source_id)
    if identity is not None:
        for worker in engine_pool.refresh_owner_execution(
            root, identity["script"], identity["run_config"]
        ):
            _svg_execution_result(worker)
            if exporting and engine_pool.execution_inflight_unobserved(worker):
                return False  # Temporarily busy, not a fabricated execution fact.
    if ctx is not None and ctx.path.resolve() == Path(root).resolve() and identity is not None:
        accepted = ctx.svg_executions.accepts(identity, record["receipt"].get("receipt_id"))
        if accepted is not None:
            if not accepted:
                return False
            if archived_owner is not None:
                state = ctx.svg_executions.get(identity)
                worker = state["worker"]
                if engine_enginesession.is_native(worker):
                    with worker._figure_lock:
                        return _execution_receipt(worker, identity["script"]).receipt_id == record[
                            "receipt"
                        ].get("receipt_id")
                return True
    expected = _svg_expected_receipt(root, source_id)
    # A project source marker is not evidence of the latest execution: its
    # replacement may have failed. Only a known receipt, an explicit immutable
    # document reference, or independently validated current static bytes is.
    if expected is None:
        return explicit or static
    return expected == record["receipt"].get("receipt_id")


def _load_svg_snapshot(rel_id, overrides, out_dir, *, static_source=None, reference=None):
    from .engine import svgstore

    root = require_project()
    kwargs = dict(
        static_sha256=static_source.artifact.bytes_sha256 if static_source is not None else None,
        remap_fingerprint=engine_inputremap.fingerprint(root),
        storage_root=_svg_storage_root(root),
    )
    if reference is not None:
        record = svgstore.load_document_snapshot(
            root,
            reference,
            source_id=rel_id,
            patch_hash=engine_patchspec.patch_hash(overrides),
            remap_fingerprint=kwargs["remap_fingerprint"],
            storage_root=kwargs["storage_root"],
        )
    else:
        record = svgstore.load(root, rel_id, engine_patchspec.patch_hash(overrides), **kwargs)
    if not _svg_snapshot_matches_current(
        root,
        rel_id,
        record,
        explicit=reference is not None,
        exporting=True,
        static=static_source is not None
        and not overrides
        and not engine_runtimeasset.is_runtime_id(rel_id),
    ):
        return None
    return _svg_snapshot_source(record, out_dir, static_source=static_source, reference=reference)


def _svg_snapshot_source(record, out_dir, *, static_source=None, reference=None):
    """Materialize an already validated pair without granting current eligibility."""
    from .rendercore import sources as rc_sources

    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)
    prefix = "snapshot-" + uuid.uuid4().hex
    pdf, svg = target / f"{prefix}.pdf", target / f"{prefix}.svg"
    pdf.write_bytes(record["pdf"])
    svg.write_bytes(record["svg"])

    def artifact(value):
        return engine_figcapture.SourceArtifact(
            **{k: v for k, v in value.items() if k != "source_artifact_version"}
        )

    companion = rc_sources.FrozenSource(artifact(record["svg_artifact"]), svg, record["receipt"])
    if static_source is not None and reference is None:
        return rc_sources.FrozenSource(
            static_source.artifact,
            static_source.path,
            record["receipt"],
            companion,
            svg_source_sha256=static_source.artifact.bytes_sha256,
        )
    return rc_sources.FrozenSource(
        artifact(record["pdf_artifact"]), pdf, record["receipt"], companion
    )


def _capture_svg_snapshot(worker, desc) -> None:
    try:
        _capture_svg_snapshot_best_effort(worker, desc)
    except Exception:
        LOG.info("Cannot capture export-grade SVG snapshot", exc_info=True)


def _capture_svg_snapshot_best_effort(worker, desc) -> None:
    """After an explicit successful run, freeze export-grade sources while hot.

    This never starts a worker or runs the script; it uses the instance which
    just produced the descriptors. Existing disk artifacts qualify only after
    the same independent admission used for selected-artifact editing.
    """
    from .engine import svgstore
    from .rendercore import sources as rc_sources

    if not getattr(worker, "built", False):
        return
    source_id, stem = desc.get("asset_id"), desc.get("stem")
    if not source_id or not stem:
        return
    root = getattr(worker, "figures_dir", None) or getattr(worker, "project_root", None)
    if root is None:
        return
    rcpt = _execution_receipt(worker, str(desc.get("script", "")))
    captured_input_archive = getattr(rcpt, "captured_input_archive", None)
    original = desc.get("original_artifact")
    identity = _svg_worker_owner(worker, str(desc.get("script", "")))
    ctx = _request_ctx()
    if (
        ctx is not None
        and identity is not None
        and not ctx.svg_executions.admit(
            identity,
            worker,
            (
                getattr(worker, "execution_id", None)
                if engine_enginesession.is_native(worker)
                else rcpt.instance
            ),
            rcpt.receipt_id,
        )
    ):
        return

    if ctx is not None and Path(root).resolve() == ctx.path.resolve():
        for sid in (source_id, original):
            if sid:
                ctx.svg_snapshot_receipts[sid] = rcpt.receipt_id
                if engine_enginesession.is_native(worker):
                    ctx.svg_snapshot_native_sources[sid] = (worker, str(desc.get("script", "")))
                else:
                    ctx.svg_snapshot_native_sources.pop(sid, None)
    saved = svgstore.load(
        root,
        source_id,
        engine_patchspec.patch_hash([]),
        remap_fingerprint=engine_inputremap.fingerprint(root),
        storage_root=_svg_storage_root(root),
    )
    if (
        saved is not None
        and saved["receipt"].get("receipt_id") == rcpt.receipt_id
        and (
            captured_input_archive is None
            or (
                saved.get("captured_input_archive") is not None
                and saved["captured_input_archive"].graph_bytes
                == captured_input_archive.graph_bytes
            )
        )
    ):
        return
    for sid in (source_id, original):
        if sid:
            svgstore.activate(
                root,
                sid,
                rcpt.public_facts(),
                remap_fingerprint=engine_inputremap.fingerprint(root),
                storage_root=_svg_storage_root(root),
            )
    directory = engine_config.data_path("svg-snapshot-staging")
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="capture-", dir=directory) as temporary:
        pdf, svg = Path(temporary) / "figure.pdf", Path(temporary) / "figure.svg"
        try:
            response = worker.export(
                stem,
                [],
                str(pdf),
                "pdf",
                engine_exportreq.PPI_DEFAULT,
                svg_path=str(svg),
                require_built=True,
                snapshot_only=True,
            )
            if (
                _execution_receipt(worker, str(desc.get("script", ""))).receipt_id
                != rcpt.receipt_id
            ):
                return
            info = response.get("svg") or {}
            if info.get("path") != str(svg):
                return
            _normalize_worker_svg(svg, info)
            patch_hash = engine_patchspec.patch_hash([])

            def freeze(sid):
                return rc_sources.FrozenSource(
                    engine_receipt.source_artifact_for(
                        rcpt, pdf, source_id=sid, patch_hash=patch_hash
                    ),
                    pdf,
                    rcpt.public_facts(),
                    rc_sources.FrozenSource(
                        engine_receipt.source_artifact_for(
                            rcpt, svg, source_id=sid, patch_hash=patch_hash
                        ),
                        svg,
                        rcpt.public_facts(),
                    ),
                )

            _save_svg_snapshot(
                freeze(source_id),
                project_root=root,
                execution_owner=identity,
                **_svg_input_archive_kwargs(captured_input_archive),
            )
            original = desc.get("original_artifact")
            if original and str(original).lower().endswith(".pdf"):
                path = safe_resolve(original)
                context = engine_artifactcontext.create_context(path, original)
                engine_artifactcontext.validate_candidate(path, pdf, context)
                _save_svg_snapshot(
                    freeze(original),
                    static_sha256=context["bytes_sha256"],
                    project_root=root,
                    execution_owner=identity,
                    **_svg_input_archive_kwargs(captured_input_archive),
                )
            # #1185 的等价证人必须是**独立** savefig 出的 SVG（脚本自己存下的 `<stem>.svg` 也是这样来的）：
            # PDF/SVG 配对现在出自单次绘制（ADR 0150），文字坐标按 PDF 的度量排，与独立保存有亚点级差，
            # 拿它去比磁盘文件会让绑定无故落空。所以这一处不走 tee，沿用原来的阻断条件（独立导出过不了就不绑）。
            # 有用户回调（response.svg_strict_blocker，二次绘制口径的完整阻断）时一律不绑：状态型回调下磁盘态、
            # 配对态、证人态可以是三个不同的态，证人与磁盘一致并不说明被 freeze 的配对那份也一致。
            if (Path(root) / f"{stem}.svg").is_file() and not response.get("svg_strict_blocker"):
                witness = Path(temporary) / "witness.svg"
                worker.export(
                    stem,
                    [],
                    str(witness),
                    "svg",
                    engine_exportreq.PPI_DEFAULT,
                    require_built=True,
                )
                if (
                    _execution_receipt(worker, str(desc.get("script", ""))).receipt_id
                    == rcpt.receipt_id
                ):
                    _normalize_worker_svg(witness)
                    _bind_svg_asset(
                        freeze,
                        root,
                        stem,
                        witness,
                        identity,
                        **_svg_input_archive_kwargs(captured_input_archive),
                    )
        except Exception:
            # An unsupported SVG or a non-matching static artifact does not
            # invalidate a successful explicit script run. Export reports the gap.
            LOG.info("Export-grade SVG snapshot unavailable for captured Figure", exc_info=True)


def _bind_svg_asset(
    freeze, root, stem, candidate_svg: Path, identity, *, captured_input_archive=None
) -> None:
    """SVG 素材 `<stem>.svg` 与活 Figure 的字节绑定（#1185，PDF 路径 `static_sha256` 的同一机制）。

    只在**内容**证明「活 Figure 此刻的序列化就是这份文件」时才写：候选 SVG（刚由这张活 Figure 导出）与磁盘
    上的 `<stem>.svg` 抹平 matplotlib 每次都变的日期 / 随机 id 后摘要相同（`svgcheck.canonical_digest`）。
    文件名只用来提名候选，不构成证明；不同（脚本改过没重跑、保存参数不同）就不写，导出时 eps 如实失败。
    配对写进现有 `svgstore`（`static_sha256` = 磁盘文件**原始**字节的 sha256），读它的是 `_svg_asset_binding`。
    """
    from .rendercore import svgcheck

    if not engine_figcapture.project_relative_stem(stem):
        return
    path = Path(root) / (stem + ".svg")
    if not path.is_file() or path.is_symlink():
        return
    asset_id = path.relative_to(Path(root)).as_posix()
    raw = path.read_bytes()
    if svgcheck.canonical_digest(raw) != svgcheck.canonical_digest(candidate_svg.read_bytes()):
        return
    _save_svg_snapshot(
        freeze(asset_id),
        static_sha256=hashlib.sha256(raw).hexdigest(),
        project_root=root,
        execution_owner=identity,
        **_svg_input_archive_kwargs(captured_input_archive),
    )


def _freeze_document_svg_sources(document: dict) -> list[str]:
    try:
        return _freeze_document_svg_sources_best_effort(document)
    except Exception:
        LOG.info("Cannot freeze saved document SVG sources", exc_info=True)
        warnings = set()
        for obj in _doc_objects(document):
            if obj.get("type") != "panel" or not obj.get("fileId"):
                continue
            if (
                obj.pop("figureSnapshot", None) is not None
                or obj.get("overrides")
                or engine_runtimeasset.is_runtime_id(obj["fileId"])
            ):
                warnings.add(obj["fileId"])
        return sorted(warnings)


def _document_svg_references(document: dict) -> dict:
    return {
        obj["id"]: obj["figureSnapshot"]
        for obj in _doc_objects(document)
        if obj.get("type") == "panel" and obj.get("id") and obj.get("figureSnapshot")
    }


def _has_chart_state(document: dict) -> bool:
    """这份文档按 schema 4 的语义保存吗？

    **判据是正文的 schema 号，不是正文里碰巧出现的 `chart` / `chartSource`。**
    schema 2 / 3 的 `validate_document` 只查骨架，内容判据会把缺 `fileId` 或只有
    `chartSource` 的坏对象送进图表路径，在那里抛的是 `KeyError` 而不是
    `DocumentError`（自动保存 / 命名保存 / 版本节点 / 找回列表一起 500）。schema 4
    的正文由 `validate_chart_document` 逐对象校验，坏状态在入口就被挡下；schema
    2 / 3 即使夹带图表字段，也仍按旧文档走 SVG 冻结，不在这里改变它的语义。
    """
    return document.get("schema") == engine_documents.SCHEMA_CHART_PROJECT


def _freeze_document_sources(document: dict, *, capture_figures: bool = True) -> list[str]:
    """捕获来源附件只扩展写什么，正文仍由持锁调用方单次原子提交。

    按**正文 schema 号**决定冻结哪一套：schema 4 冻结图表来源，并在这一步把
    `chartSource` 落盘；schema 2 / 3 仍走 SVG 快照冻结，行为不变（正文里夹带的
    图表字段不改变旧文档的语义，也不会把坏状态送进图表路径）。
    """
    if not _has_chart_state(document):
        return _freeze_document_svg_sources(document)
    from .engine import chartmodel, chartprofile, documentassets

    snapshots = []
    try:
        for obj in _doc_objects(document):
            if obj.get("chart") is None:
                continue
            if _request_ctx() is None and "chartSource" in obj:
                # 本机保存已有附件不需要起项目 worker；来源身份仍逐项核验。
                source = documentassets.load_source(
                    project_layout_dir(),
                    obj["chartSource"],
                    source_id=obj["fileId"],
                    scene_digest=obj["chart"]["model"]["scene_digest"],
                )
                from . import svgscene
                from .rendercore.svgcheck import parse_svg, strip_matplotlib_doctype

                root = parse_svg(strip_matplotlib_doctype(source.source_svg))
                chartmodel.verify_scene(
                    obj["chart"]["binding"],
                    obj["chart"]["model"]["scene_digest"],
                    set(svgscene.build_node_index(root)),
                )
                obj.pop("figureSnapshot", None)
                continue
            snapshot = _render_chart_snapshot(
                obj["fileId"],
                obj["chart"],
                # 显式值优先（含 /2，合法性交 validate_profile 判定）；旧文档缺字段维持 /1。
                render_profile=_document_panel_render_profile(obj) or chartprofile.NATIVE_PROFILE,
                overrides=obj.get("overrides", []),
                **({"chart_source": obj["chartSource"]} if "chartSource" in obj else {}),
            )
            # 附件与正文同根：项目里是 `tavottofile/`，未打开项目时是数据目录
            # `layouts/`（合同 issue-1920 §来源附件）。这里**不能**用
            # `current_ctx()`：无项目的保存是合法路径，抛 NoProjectError 会让
            # 「另存为 / 自动保存」直接 409，而合同要求这时附件落到文档同根。
            obj["chartSource"] = documentassets.freeze_source(
                project_layout_dir(),
                obj["fileId"],
                snapshot.input_svg,
                scene_digest=snapshot.scene["scene_digest"],
            )
            obj.pop("figureSnapshot", None)
            snapshots.append(snapshot)
        warnings = _freeze_document_svg_sources(document) if capture_figures else []
        _validate_storage_document(document)
        for snapshot in snapshots:
            _assert_chart_source(snapshot.path, snapshot.source_sha256)
        return warnings
    except documentassets.DocumentAssetError as exc:
        raise engine_documents.DocumentError(exc.code, exc.detail, status=422) from exc
    except chartmodel.ChartModelError as exc:
        raise engine_documents.DocumentError(exc.code, exc.detail, status=422) from exc
    except engine_exportreq.ExportRequestError as exc:
        status = 409 if exc.code in ("chart_source_changed", "chart_engine_mismatch") else 422
        raise engine_documents.DocumentError(exc.code, exc.message, status=status) from exc
    except engine_pool.WorkerError as exc:
        raise engine_documents.DocumentError(exc.code, str(exc), status=503) from exc


def _document_save_extras(document: dict) -> dict:
    """保存 / 版本响应的附加字段：只有 schema 4 带 `chart_sources`。"""
    if document.get("schema") != engine_documents.SCHEMA_CHART_PROJECT:
        return {}
    return {
        "chart_sources": [
            {
                "canvas_index": ci,
                "object_index": oi,
                "canvas_id": canvas.get("id"),
                "panel_id": obj.get("id"),
                "chart_source": obj["chartSource"],
            }
            for ci, canvas in enumerate(document["canvases"])
            for oi, obj in enumerate(canvas.get("objects", []))
            if isinstance(obj, dict) and obj.get("chart") is not None
        ],
    }


def _freeze_document_svg_sources_best_effort(document: dict) -> list[str]:
    """Bind the saved document to immutable export-grade Figure versions.

    A cold, explicit reference may preserve the document's saved version. An
    observed new execution wins over that reference, even if persistence fails;
    the new document then has no reference and reports a warning. Never execute
    user code, borrow an unknown current marker, or compromise document saving.
    """
    from .engine import svgstore

    try:
        root = require_project()
    except NoProjectError:
        return []
    warnings = set()
    directory = engine_config.data_path("svg-snapshot-staging")
    directory.mkdir(parents=True, exist_ok=True)
    pending = _SVG_PENDING_DOCUMENT.set(document)
    with (
        contextlib.ExitStack() as cleanup,
        tempfile.TemporaryDirectory(prefix="save-", dir=directory) as temporary,
    ):
        cleanup.callback(_SVG_PENDING_DOCUMENT.reset, pending)
        for obj in _doc_objects(document):
            if obj.get("type") != "panel" or not obj.get("fileId"):
                continue
            if (
                document.get("schema") == engine_documents.SCHEMA_CHART_PROJECT
                and obj.get("chart") is not None
            ):
                continue
            source_id = obj["fileId"]
            patches = obj.get("overrides") or []
            reference = obj.pop("figureSnapshot", None)
            execution = bool(patches) or engine_runtimeasset.is_runtime_id(source_id)
            try:
                patch_hash = engine_patchspec.patch_hash(patches)
                if reference is not None:
                    saved = svgstore.load_document_snapshot(
                        root,
                        reference,
                        source_id=source_id,
                        patch_hash=patch_hash,
                        remap_fingerprint=engine_inputremap.fingerprint(root),
                        storage_root=_svg_storage_root(root),
                    )
                    if saved is not None and _svg_snapshot_matches_current(
                        root, source_id, saved, explicit=True, static=not execution
                    ):
                        obj["figureSnapshot"] = saved["snapshot_ref"]
                        continue
                if "figureOrigin" in obj:
                    origin = svgstore.validate_origin(obj["figureOrigin"], source_id=source_id)
                    # Cold archives remain saveable without entering an
                    # execution producer or selecting a current-file source.
                    _admit_figure_origin(source_id, origin)
                    frozen = _execution_source(
                        {"id": source_id, "overrides": patches, "figure_origin": origin},
                        engine_exportreq.PPI_DEFAULT,
                        [],
                        Path(temporary),
                        include_svg=True,
                        snapshot_only=True,
                    )
                    saved = svgstore.load(
                        root,
                        source_id,
                        patch_hash,
                        remap_fingerprint=engine_inputremap.fingerprint(root),
                        storage_root=_svg_storage_root(root),
                    )
                    if (
                        saved is not None
                        and saved["receipt"]["receipt_id"] == frozen.receipt["receipt_id"]
                        and _svg_snapshot_matches_current(root, source_id, saved)
                    ):
                        obj["figureSnapshot"] = saved["snapshot_ref"]
                    else:
                        warnings.add(source_id)
                    continue
                static_hash = None
                if not execution:
                    path = safe_resolve(source_id)
                    if path.suffix.lower() != ".pdf":
                        continue
                    static_hash = engine_figcapture.hash_file(path)[0]
                kwargs = dict(
                    static_sha256=static_hash,
                    remap_fingerprint=engine_inputremap.fingerprint(root),
                    storage_root=_svg_storage_root(root),
                )
                saved = None
                if saved is None:
                    saved = svgstore.load(root, source_id, patch_hash, **kwargs)
                    if not _svg_snapshot_matches_current(
                        root, source_id, saved, static=not execution
                    ):
                        saved = None
                if saved is None and execution:
                    guard = obj.get("artifactValidation")
                    context = None
                    if guard is not None:
                        context = _artifact_source(
                            source_id,
                            engine_figcapture.SELECTED_FIGSIZE_POLICY,
                            {
                                "bytes_sha256": guard.get("bytesSha256"),
                                "size_bytes": guard.get("sizeBytes"),
                            },
                            patches,
                        )
                    _execution_source(
                        {"id": source_id, "overrides": patches},
                        engine_exportreq.PPI_DEFAULT,
                        [],
                        Path(temporary),
                        include_svg=True,
                        snapshot_only=True,
                        **_artifact_kwargs(context),
                    )
                    saved = svgstore.load(root, source_id, patch_hash, **kwargs)
                    if not _svg_snapshot_matches_current(root, source_id, saved):
                        saved = None
                if saved is not None and saved.get("snapshot_ref"):
                    obj["figureSnapshot"] = saved["snapshot_ref"]
                elif execution or reference is not None:
                    warnings.add(source_id)
            except Exception:
                if execution or reference is not None:
                    warnings.add(source_id)
                LOG.info(
                    "Saved layout has no export-grade SVG snapshot for a source", exc_info=True
                )
    return sorted(warnings)


def _panel_render_target(worker, stem: str, out_dir: Path | None, fmt: str = "pdf") -> Path:
    """重渲染那份中间文件写到哪。

    **同一次作业里同一张图也可能出现两次**（画布上放了两份、各带一套
    override），所以 `out_dir` 里的名字还要再唯一一层——只按 stem 命名的话，
    同一次合成的第二个实例会盖掉第一个。
    """
    if out_dir is None:
        return worker.export_dir / f"{stem}.{fmt}"
    out_dir.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^\w\-]+", "_", stem) or "panel"
    return out_dir / f"src-{safe}-{uuid.uuid4().hex[:8]}.{fmt}"


# --------------------------- 统一导出管线（ADR 0031）-------------------------
def _original_svg_result(path, artifact, receipt):
    from .engine import artifactcheck

    checked = artifactcheck.check_svg(path, expect_mm=None, font_family=None)
    w_mm, h_mm = checked["size_mm"]
    vector = engine_artifactinspect.svg_vector(path)
    return engine_exportjob.Produced(
        format=engine_exportreq.FORMAT_SVG,
        tmp_path=path,
        width_mm=w_mm,
        height_mm=h_mm,
        vector=vector,
        manifest={
            "plan": {
                # 如实：matplotlib 出的 companion 是 `svg.fonttype='path'`（它同时是 #1185 的等价证人），
                # 这里只按文件里到底有没有 <text> 记，不预设。
                "text_policy": "text" if checked["has_text"] else "outlines",
                # 图里的文字确实被画成了轮廓（QA-WIN-08）：回执据此说一句「不能再当文字编辑」
                "text_outlined": bool(checked["text_outlined"]),
                "vector": vector,
                "page_pt": [w_mm * 72 / 25.4, h_mm * 72 / 25.4],
                "sources": [artifact.to_payload()],
                "receipts": [receipt],
            }
        },
    )


def _export_produce_original_annotated(job, tmp_dir: Path, *, artifact_sources=None) -> list:
    """`scope=original` 且带画布标注（QA-WIN-20）：图 + 标注由**整版导出那条 RenderCore 合成路径**画。

    构造一份「页面 = 原图图幅、面板在 (0,0)、再叠标注」的画布请求，交给 `_export_produce_rendercore`——标注怎么画
    只有那一份实现。坐标由前端换算到原图图幅，图幅之外的部分被页面裁掉。PDF / SVG / PNG / TIFF 直接出自这份合成；
    位图源的 ppi 取「页面像素数 = 源像素网格」，尺寸与不带标注的原图导出一致。
    EPS：RenderCore 没有完整的 PostScript 写入器，由 `_produce_annotated_eps` 把 worker 的原图 EPS 嵌进外层 EPS 再叠同一份标注 IR；
    PostScript 表达不了的标注（alpha<1 等）这一项逐项失败（`eps_annotations_unsupported`），其余格式照常交付，不静默丢标注。
    """
    import dataclasses

    req = job.request
    src = req.original
    # 单图留白（ADR 0161 §3）：页面 = 图幅 + 留白，面板落在 (l, t)；无留白时 pad = 0，与从前逐字节相同
    pad_l, pad_t, _pad_r, _pad_b = src.pad_mm or (0.0, 0.0, 0.0, 0.0)
    panel = {
        "type": "panel",
        "id": src.figure_id,
        "x_mm": pad_l,
        "y_mm": pad_t,
        "w_mm": src.w_mm,
        "h_mm": src.h_mm,
        **({"overrides": src.overrides} if src.overrides else {}),
        # 剪切蒙版裁这张图（ADR 0191）：与画布上被裁的对象同一条路（`plan._clipped`）
        **({"clip": list(src.clip)} if src.clip else {}),
        **({"figure_snapshot": src.figure_snapshot} if src.figure_snapshot is not None else {}),
        **({"figure_origin": src.figure_origin} if src.figure_origin is not None else {}),
        **({"source_policy": src.source_policy} if src.source_policy is not None else {}),
        **({"expected_source": src.expected_source} if src.expected_source is not None else {}),
        **(
            {"confirmed_reconstruction_sha256": src.confirmed_reconstruction_sha256}
            if src.confirmed_reconstruction_sha256 is not None
            else {}
        ),
    }

    def stacked(objs, panel_obj):
        """保留图层次序：前 `objects_below` 个标注在图下面，其余在图上面。"""
        n = src.objects_below
        return [*objs[:n], panel_obj, *objs[n:]]

    wants_eps = engine_exportreq.FORMAT_EPS in req.formats
    formats = tuple(f for f in req.formats if f != engine_exportreq.FORMAT_EPS)
    raster_formats = tuple(f for f in formats if f in engine_exportreq.RASTER_FORMATS)
    vector_formats = tuple(f for f in formats if f not in raster_formats)
    # 同一张图所有格式出自同一个来源（与无标注的原图导出同一个判定）：要 EPS（且不要 SVG）时，有脚本的磁盘图
    # 也由 worker 现画，PDF / PNG / TIFF 与 EPS 的内层就出自同一次运行；没有脚本的图仍取磁盘文件（EPS 自己报 eps_needs_script）
    rerender_ids = frozenset(
        {src.figure_id}
        if src.figure_origin is not None
        or (
            engine_exportroute.original_rerender(req.formats)
            and Path(src.figure_id).suffix.lower() not in SVG_EXT
            and _has_runnable_script(src.figure_id)
        )
        else ()
    )
    produced: list = []
    dir_arg = {"artifact_sources": artifact_sources} if artifact_sources else {}
    if rerender_ids:
        dir_arg["rerender_ids"] = rerender_ids

    def run(fmts, objects, w_mm, h_mm, ppi, sub, target=None):
        # 各自的子目录：两次合成都写 out.pdf，同目录会互相覆盖
        work = tmp_dir / sub
        work.mkdir(parents=True, exist_ok=True)
        canvas = engine_exportreq.CanvasSource(page_w_mm=w_mm, page_h_mm=h_mm, objects=objects)
        canvas_req = dataclasses.replace(
            req,
            scope=engine_exportreq.SCOPE_CANVAS,
            formats=fmts,
            ppi=ppi,
            canvas=canvas,
            original=None,
        )
        extra = {"raster_target": target} if target else {}
        return _export_produce_rendercore(_PageJob(job, canvas_req), work, **dir_arg, **extra)

    w_mm, h_mm = src.page_mm  # 页面尺寸（无留白 = 图幅）
    if vector_formats:
        produced += run(
            vector_formats, stacked(list(src.objects), panel), w_mm, h_mm, req.ppi, "ann_vec"
        )
    if raster_formats:
        ppi = req.ppi
        target = None
        if src.source_kind == "raster" and src.px_w:
            # 密度按**图幅**（面板）算：源的像素网格与图幅一一对应；留白只是在四周多出的页面
            fig_w, fig_h = float(src.w_mm), float(src.h_mm)
            dpi_x = float(src.px_w) * 25.4 / fig_w
            ppi = dpi_x  # 图幅 w_mm 对应 px_w 个像素
            if src.px_h:
                dpi_y = float(src.px_h) * 25.4 / fig_h
                if abs(dpi_y - dpi_x) > 0.005 * dpi_x:
                    # 横纵密度不同：先按逻辑图幅各向同性画对（取两轴中较大的密度，两轴都不小于源像素），
                    # 再整张面积平均缩到恰好 px_w × px_h（带留白时是整个页面的像素数）；元数据写源的 x / y 密度
                    ppi = max(dpi_x, dpi_y)
                    if src.pad_mm:
                        target = (
                            max(1, round(w_mm * dpi_x / 25.4)),
                            max(1, round(h_mm * dpi_y / 25.4)),
                            dpi_x,
                            dpi_y,
                        )
                    else:
                        target = (int(src.px_w), int(src.px_h), dpi_x, dpi_y)
        produced += run(
            raster_formats, stacked(list(src.objects), panel), w_mm, h_mm, ppi, "ann_ras", target
        )
    if wants_eps:
        produced.append(_produce_annotated_eps(job, req, tmp_dir, artifact_sources))
    return produced


def _produce_annotated_eps(job, req, tmp_dir: Path, artifact_sources=None):
    """带标注的 EPS（自写叠加，ADR 0046 补记）：worker 的 matplotlib 照旧出原图 EPS，再由 `engine/epsoverlay`
    把它原样嵌进外层 EPS，叠上 RenderCore 为**同一组标注**编出的 IR（`rendercore/epswriter` 写成 PostScript 运算符）。
    PostScript 没有透明：标注含 alpha<1 / 位图等 PS 表达不了的东西时，这一项逐项失败（`eps_annotations_unsupported`），
    其余格式照常交付，不静默丢标注。`req.eps_opaque`（用户在导出前选了「EPS 按不透明导出」）时，EPS 这一份把常量 alpha 与组不透明度压成 1。"""
    from .rendercore import epswriter, facade as rc_facade, plan as rc_plan

    src = req.original
    fmt = engine_exportreq.FORMAT_EPS
    dpi = req.ppi or engine_exportreq.PPI_DEFAULT
    source_ctx = (artifact_sources or {}).get(src.figure_id)
    if (
        Path(src.figure_id).suffix.lower() in SVG_EXT
        and not src.overrides
        and src.figure_origin is None
    ):
        inner = _produce_svg_asset_eps(job, src, dpi, tmp_dir, artifact_source=source_ctx)
    else:
        inner = _produce_original_eps(
            job,
            src,
            dpi,
            tmp_dir,
            artifact_source=source_ctx,
            **({"existing_only": True} if engine_exportreq.FORMAT_SVG in req.formats else {}),
            **({"figure_origin": src.figure_origin} if src.figure_origin is not None else {}),
        )
    if inner.tmp_path is None or not Path(inner.tmp_path).is_file():
        return inner  # 原图 EPS 本身给不出（没有脚本 / 冷 worker …）：沿用那一档的稳定码
    _prepare_source_fonts()
    provider = rc_facade.provider()

    class _NoPanels:
        def resolve(self, obj):  # 标注里没有面板；到这里说明请求被篡改
            raise engine_exportreq.ExportRequestError("bad_objects", "标注里不能有面板", {})

    n = src.objects_below
    parts = {}
    for key, objs, prefix in (
        ("below", list(src.objects[:n]), "tvu"),
        ("above", list(src.objects[n:]), "tvg"),
    ):
        if not objs:
            parts[key] = ("", None)
            continue
        compiled = rc_plan.compile_page(
            *src.page_mm,
            objs,
            sources=_NoPanels(),
            faces=provider,
            background=None,
            math=engine_mathtypeset.layouts_for(objs, _mathtext_project()),
        )
        for p in compiled.problems:
            msg = f"{p['object_id']}: {p['code']} {''.join(p.get('chars', []))}".rstrip()
            if msg not in job.warnings:
                job.warnings.append(msg)
        try:
            text, _facts = epswriter.overlay_ps(
                # 「EPS 按不透明导出」：只压 EPS 这一份的 IR，其它格式用的页面不受影响
                epswriter.flatten_alpha(compiled.page) if req.eps_opaque else compiled.page,
                provider,
                prefix=prefix,
            )
        except epswriter.UnsupportedCapability as exc:
            return engine_exportjob.Produced(
                format=fmt,
                error_code="eps_annotations_unsupported",
                error_params={
                    "operation": exc.operation,
                    "object_id": exc.params.get("object_id", ""),
                },
            )
        parts[key] = (text, compiled.page)
    page = parts["above"][1] or parts["below"][1]
    page_w_mm, page_h_mm = src.page_mm
    if page is not None:
        page_w_pt, page_h_pt = page.width_pt, page.height_pt
    else:  # 只有留白、没有标注：页面尺寸直接由图幅 + 留白算
        page_w_pt, page_h_pt = page_w_mm * 72.0 / 25.4, page_h_mm * 72.0 / 25.4
    pad_extra = {}
    if src.pad_mm:
        # 内嵌原图 EPS 的落点：左 = l、上 = t（PostScript 原点在左下，所以 y = 页高 − 上 − 图高）
        pad_l, pad_t, _r, _b = src.pad_mm
        pad_extra = {
            "offset_pt": (
                pad_l * 72.0 / 25.4,
                page_h_pt - (pad_t + float(src.h_mm)) * 72.0 / 25.4,
            ),
            "clip_page": True,
        }
    if src.clip:
        # 剪切蒙版裁这张图（ADR 0191）：外 → 内逐条 clip（PostScript 的 clip 本来就取交集）
        clip_text = ""
        for m in src.clip:
            outline = rc_plan.clip_outline(m, page_h_pt)
            clip_text += epswriter.clip_ops(*(outline if outline else (None,)))
        pad_extra["figure_clip"] = clip_text
    out = tmp_dir / "out_annotated.eps"
    out.write_bytes(
        engine_epsoverlay.compose(
            Path(inner.tmp_path).read_bytes(),
            parts["above"][0],
            page_w_pt,
            page_h_pt,
            underlay=parts["below"][0],
            **pad_extra,
        )
    )
    bbox = engine_epsfile.bounding_box_pt(out)
    return engine_exportjob.Produced(
        format=fmt,
        tmp_path=out,
        width_mm=round(bbox[0] * 25.4 / 72.0, 3) if bbox else None,
        height_mm=round(bbox[1] * 25.4 / 72.0, 3) if bbox else None,
        vector=True,
    )


def _chart_canonical(snapshot: _ChartSnapshot, tmp_dir: Path):
    """预览与导出共用同一冻结场景→RenderCore Canonical配对适配。"""
    from .rendercore import facade as rc_facade, sources as rc_sources
    from .rendercore.pdfwriter import write_pdf
    from .rendercore.svgir import svg_to_ir

    provider = rc_facade.provider()
    files = {}
    page, notes = svg_to_ir(
        snapshot.svg,
        *(
            snapshot.render_frame["rect_pt"][2:]
            if snapshot.render_frame is not None
            else (snapshot.scene["w_pt"], snapshot.scene["h_pt"])
        ),
        provider,
        files=files,
        compact_path_instances=True,
    )
    stem = "chart-" + snapshot.render_revision
    pdf_path, svg_path = tmp_dir / (stem + ".pdf"), tmp_dir / (stem + ".svg")
    write_pdf(page, pdf_path, provider, files=files)
    svg_path.write_bytes(snapshot.svg)

    def frozen(path):
        artifact = engine_figcapture.source_artifact_from_file(
            path,
            source_id=snapshot.file_id,
            origin=engine_figcapture.ORIGIN_DECLARATIVE,
            render_revision=snapshot.render_revision,
        )
        return rc_sources.FrozenSource(artifact=artifact, path=path)

    canonical = dataclasses.replace(frozen(pdf_path), svg=frozen(svg_path))
    canonical.svg_representation()
    return canonical, notes


def _export_produce_original(job, tmp_dir: Path, *, artifact_sources=None) -> list:
    """`scope=original`：这张图**按它自己的尺寸**出。

    这里**没有一行**读得到 x/y/w/h、页面尺寸或裁切——不是"记得别用"，是那些
    字段根本不在 `OriginalSource` 里（ADR 0028 §忽略清单）。想套用画布缩放
    得先改契约，而改契约会当场撞上 `tests/test_export_original.py`。

    两种格式共用**同一个源文件**（有 override 的图先由引擎全质量重渲染一次，
    结果被两个格式共享），所以 PDF 与 PNG 同样出自一份快照。
    """
    req = job.request
    src = req.original
    if src.objects or src.pad_mm or src.clip:
        return _export_produce_original_annotated(job, tmp_dir, artifact_sources=artifact_sources)
    if (
        Path(src.figure_id).suffix.lower() in SVG_EXT
        and not src.overrides
        and src.figure_snapshot is None
        and src.figure_origin is None
    ):
        from . import svgasset

        data, probe = svgasset.read(safe_resolve(src.figure_id))
        # 一张图一个基准（#1185 / #1209）：SVG 素材的基准就是这份文件的字节。svg = 这份字节；
        # eps 只有「活 Figure 被证明出自这份字节」才给（`_produce_svg_asset_eps`），否则逐项失败，
        # **绝不**为 eps 重新执行脚本换一个来源。最后由 `enforce_one_basis` 对作业结果再断言一遍。
        source_sha = engine_figcapture.hash_file(safe_resolve(src.figure_id))[0]
        produced = []
        for fmt in req.formats:
            job.check_cancelled()
            if fmt == engine_exportreq.FORMAT_SVG:
                target = tmp_dir / "original.svg"
                target.write_bytes(data)
                produced.append(
                    engine_exportjob.Produced(
                        format=fmt,
                        tmp_path=target,
                        width_mm=probe["w_pt"] * 25.4 / 72,
                        height_mm=probe["h_pt"] * 25.4 / 72,
                        vector=engine_artifactinspect.svg_vector(target),
                        basis=engine_exportjob.Basis(engine_exportjob.BASIS_COPY, source_sha),
                    )
                )
            elif fmt == engine_exportreq.FORMAT_EPS:
                produced.append(
                    _produce_svg_asset_eps(
                        job,
                        src,
                        req.ppi or engine_exportreq.PPI_DEFAULT,
                        tmp_dir,
                        artifact_source=(artifact_sources or {}).get(src.figure_id),
                    )
                )
            else:
                produced.append(
                    engine_exportjob.Produced(
                        format=fmt, error_code="svg_asset_export_unsupported", error_params={}
                    )
                )
        return engine_exportjob.enforce_one_basis(produced, source_sha)
    dpi = req.ppi or engine_exportreq.PPI_DEFAULT
    job.check_cancelled()
    if (
        req.formats == (engine_exportreq.FORMAT_SVG,)
        and src.figure_snapshot is None
        and src.figure_origin is None
        and (
            engine_runtimeasset.is_runtime_id(src.figure_id)
            or src.overrides
            or (artifact_sources or {}).get(src.figure_id) is not None
        )
    ):
        # A single native SVG requires no cross-backend pairing. Stateful custom
        # formatters/artists remain supported on an already live Figure, just as
        # Matplotlib supports them. Never open/rebuild a worker for this path.
        try:
            rendered = _serialize_figure_with_worker(
                src.figure_id,
                src.overrides,
                "svg",
                dpi,
                job.warnings,
                tmp_dir,
                existing_only=True,
                svg_text=True,
                **_artifact_kwargs((artifact_sources or {}).get(src.figure_id)),
            )
        except engine_pool.WorkerError as exc:
            if getattr(exc, "code", None) != "svg_source_unavailable":
                raise
            rendered = None
        if rendered is not None:
            path, worker, script = rendered
            rcpt = getattr(rendered, "receipt", None) or _execution_receipt(worker, script)
            artifact = engine_receipt.source_artifact_for(
                rcpt,
                path,
                source_id=src.figure_id,
                patch_hash=engine_patchspec.patch_hash(src.overrides),
            )
            return [_original_svg_result(path, artifact, rcpt.public_facts())]
    # 要 EPS 时 PDF/PNG/TIFF 也让 worker 现画（`rerender`），四个格式才出自同一次
    # 脚本运行；没有脚本的图退回磁盘文件，EPS 那一项下面自己报 `eps_needs_script`
    svg_source = None
    svg_text_source = None
    wants_svg = engine_exportreq.FORMAT_SVG in req.formats
    wants_snapshot = wants_svg or src.figure_snapshot is not None
    origin = src.figure_origin
    execution_source = (
        engine_exportroute.wants_execution(
            runtime=engine_runtimeasset.is_runtime_id(src.figure_id), overrides=src.overrides
        )
        or origin is not None
    )
    if (wants_snapshot or origin is not None) and execution_source:
        frozen = _execution_source(
            {
                "id": src.figure_id,
                "overrides": src.overrides,
                "figure_snapshot": src.figure_snapshot,
                **({"figure_origin": origin} if origin is not None else {}),
            },
            dpi,
            job.warnings,
            tmp_dir,
            include_svg=True,
            with_text_svg=True,
            **_artifact_kwargs((artifact_sources or {}).get(src.figure_id)),
        )
        source_path = frozen.path
        svg_source = frozen.svg_representation()
        svg_text_source = frozen.svg_text_representation()
    else:
        source_path = _resolve_panel_source(
            {"id": src.figure_id, "overrides": src.overrides},
            dpi,
            job.warnings,
            tmp_dir,
            rerender=_original_rerender(req.formats),
            **(
                {"artifact_source": artifact_sources[src.figure_id]}
                if src.source_policy and artifact_sources
                else {}
            ),
        )
    if not source_path.is_file():
        raise engine_exportreq.ExportRequestError(
            "source_missing", "这张图的源文件现在不可用", {"figure": src.figure_id}
        )
    if (
        wants_snapshot
        and svg_source is None
        and not execution_source
        and source_path.suffix.lower() == ".pdf"
    ):
        from .rendercore import sources as rc_sources

        static = rc_sources.FrozenSource(
            rc_sources.static_artifact(source_path, src.figure_id), source_path
        )
        saved = _load_svg_snapshot(
            src.figure_id, [], tmp_dir, static_source=static, reference=src.figure_snapshot
        )
        if saved is not None:
            # 显式引用 = 保存时那一版：PDF/PNG/TIFF 与 SVG 必须都从它出，不能换成
            # 此刻同名的磁盘文件（`layout-versions-and-documents.md` 的引用一节）。
            source_path = saved.path
            svg_source = saved.svg_representation()
        elif src.figure_snapshot is not None:
            raise engine_exportreq.ExportRequestError(
                "svg_source_unsupported",
                "Saved Figure snapshot no longer matches the static source",
                {"id": src.figure_id},
            )
    # 有明确快照引用时，source_path 是存档那一页；位图格式的回报尺寸也必须来自它，
    # 不能沿用请求里替换文件的 w/h（存档可能经 `_execution_source` 或上面的手工分支加载）。
    page_mm_override = None
    if src.figure_snapshot is not None and source_path.suffix.lower() == ".pdf":
        archived_page = pdfbackend.probe_asset(source_path, "pdf")
        page_mm_override = (
            round(archived_page["w_pt"] * 25.4 / 72.0, 3),
            round(archived_page["h_pt"] * 25.4 / 72.0, 3),
        )
    raster_source = source_path.suffix.lower() != ".pdf"
    page_pt = _original_page_pt(source_path, src) if raster_source else None
    disk_source = _original_disk_source_manifest(src, source_path)
    produced: list = []
    for fmt in req.formats:
        job.check_cancelled()
        tmp = tmp_dir / f"out.{fmt}"
        try:
            if fmt == engine_exportreq.FORMAT_EPS:
                produced.append(
                    _produce_original_eps(
                        job,
                        src,
                        dpi,
                        tmp_dir,
                        artifact_source=(artifact_sources or {}).get(src.figure_id),
                        **({"existing_only": True} if wants_svg else {}),
                        **({"figure_origin": origin} if origin is not None else {}),
                    )
                )
            elif fmt == engine_exportreq.FORMAT_SVG:
                if svg_source is None:
                    produced.append(
                        engine_exportjob.Produced(
                            format=fmt,
                            error_code="svg_source_unsupported",
                            error_params={"id": src.figure_id},
                        )
                    )
                else:
                    from .rendercore.sources import read_frozen

                    # 同一次命令的「保留文字」成品优先（ADR 0144）；没有（已存快照 / 旧 worker / 它写失败）
                    # 就交 path 基准那份，text_policy 由文件里有没有 <text> 如实记。
                    delivered = svg_text_source or svg_source
                    tmp.write_bytes(read_frozen(delivered))
                    produced.append(
                        _original_svg_result(tmp, delivered.artifact, delivered.receipt)
                    )
            elif fmt == engine_exportreq.FORMAT_PDF:
                facts = pdfbackend.original_pdf(source_path, tmp, page_pt)
                produced.append(
                    engine_exportjob.Produced(
                        format=fmt,
                        tmp_path=tmp,
                        width_px=facts["px_w"],
                        height_px=facts["px_h"],
                        width_mm=round(facts["w_pt"] * 25.4 / 72.0, 3),
                        height_mm=round(facts["h_pt"] * 25.4 / 72.0, 3),
                        vector=bool(facts["vector"]),
                        manifest=disk_source,
                    )
                )
            else:
                # 位图源**保持源像素网格**：按导出 ppi 重采样一遍会把
                # 一张 300×200 的图放大成糊图，而用户要的恰恰是"原图"。
                # 透明背景只对"矢量源栅格化"那一档有意义——位图源出来的就是
                # 那张图本身，背景是它自己的（界面上那个开关跟着这条纪律禁用）
                transparent = req.background == engine_exportreq.BACKGROUND_TRANSPARENT
                if fmt == engine_exportreq.FORMAT_TIFF:
                    facts = pdfbackend.original_tiff(
                        source_path,
                        tmp,
                        dpi,
                        transparent=transparent,
                        dpi_meta=_declared_density(source_path) if raster_source else None,
                    )
                else:
                    facts = pdfbackend.original_png(source_path, tmp, dpi, transparent=transparent)
                produced.append(
                    engine_exportjob.Produced(
                        format=fmt,
                        tmp_path=tmp,
                        width_px=facts["px_w"],
                        height_px=facts["px_h"],
                        width_mm=page_mm_override[0] if page_mm_override else src.w_mm,
                        height_mm=page_mm_override[1] if page_mm_override else src.h_mm,
                        vector=False,
                        manifest=disk_source,
                    )
                )
        except (engine_exportreq.ExportRequestError, engine_artifactcontext.ArtifactContextError):
            raise
        except Exception as exc:  # noqa: BLE001
            LOG.warning("原图导出 %s 失败: %s", fmt, exc)
            produced.append(
                engine_exportjob.Produced(
                    format=fmt, error_code="format_failed", error_params={"error": str(exc)[:200]}
                )
            )
    produced = _keep_disk_source_only_if_unchanged(produced, src, source_path, disk_source)
    if disk_source is not None:
        # 这次 PDF 嵌的就是磁盘上那份原件（不是现画）；它是位图、又有脚本 → 自检留意「可以重画成矢量」
        produced = _note_scripted_raster(produced, _scripted_raster_panels(req))
    return produced


def _keep_disk_source_only_if_unchanged(
    produced: list, src, source_path: Path, disk_source
) -> list:
    """转换期间原件被改写，manifest 就不能说产物出自「转换前算过 hash 的那份」：发布前再算一次，不一致就不记来源
    （不编来源，也不让导出因此失败）。"""
    if disk_source is None:
        return produced
    recorded = disk_source["provenance"]["sources"][0]["bytes_sha256"]
    try:
        current = engine_figcapture.hash_file(source_path)[0]
    except OSError:
        current = None
    if current == recorded:
        return produced
    LOG.warning("原图导出期间 %s 被改写，产物 manifest 不记来源", src.figure_id)
    for item in produced:
        if item.manifest is disk_source:
            item.manifest = None
    return produced


def _original_disk_source_manifest(src, source_path: Path) -> dict | None:
    """产物 manifest 里记「这一项实际出自哪份来源」（#1209）：这次嵌入的是磁盘原件时，给出它的 SourceArtifact。

    只在 `source_path` **就是**磁盘上那份原件时才记（由脚本现画的临时 PDF 没有可被独立核对的来源回执，
    不编一个）；经 `manifest["provenance"]` 补丁并入计划半张，不动检查器已有的页面 / 像素 / ppi 事实。
    """
    if engine_runtimeasset.is_runtime_id(src.figure_id):
        return None
    try:
        if source_path.resolve() != safe_resolve(src.figure_id).resolve():
            return None
        from .rendercore import sources as rc_sources

        return {
            "provenance": {
                "sources": [rc_sources.static_artifact(source_path, src.figure_id).to_payload()]
            }
        }
    except Exception:  # noqa: BLE001 —— 记不出来源 = 不记，不让它把一次成功的导出变成失败
        return None


def _original_page_pt(source_path: Path, src) -> tuple[float, float]:
    """位图源装进 PDF 时**那一页有多大**（pt）。

    优先用请求里已经解析好的物理尺寸——它来自 `OriginalOutputSpec`
    （ADR 0028 的四档来源：渲染 manifest → 文档 → 素材清单 → 明确 fallback），
    也正是界面上显示的那个数。**文件与界面必须说同一句话。**

    请求里没有（老客户端 / MCP 那条入口）时才现算，而且只从
    `engine/originalspec` 取：密度的解析全产品只有那一处（pHYs / JFIF / Exif，
    读不到才按扩展名假定 PNG 600 / 其余 300）。**这里绝不写第三个密度常量**
    ——PR #214 的评审抓到的正是那个：`pdfbackend` 里写死的 96 dpi 让一张
    300 dpi 的图被摆进一个大三倍多的页面。
    """
    if src.w_mm and src.h_mm and src.w_mm > 0 and src.h_mm > 0:
        return (pdfbackend.mm2pt(src.w_mm), pdfbackend.mm2pt(src.h_mm))
    probe = pdfbackend.probe_asset(source_path, "raster")
    spec = engine_originalspec.asset_spec(source_path, "raster", probe)
    return (
        pdfbackend.mm2pt(float(spec["logical_w_mm"])),
        pdfbackend.mm2pt(float(spec["logical_h_mm"])),
    )


def _declared_density(source_path: Path) -> float | None:
    """位图源文件**自己声明**的密度（pHYs / JFIF / Exif），供 TIFF 的分辨率标签。

    只认 `dpi_source == "metadata"`：`assumed` 是我们按扩展名猜的（PNG 600 /
    其余 300），猜的数不进用户的文件——写进去之后它就成了"文件说的"，下一个
    读它的人再也分不出来。解析仍然只有 `engine/originalspec` 一处。
    """
    try:
        probe = pdfbackend.probe_asset(source_path, "raster")
        spec = engine_originalspec.asset_spec(source_path, "raster", probe)
    except Exception:  # noqa: BLE001 —— 读不出元数据 = 不知道，不是导出失败
        return None
    if spec.get("dpi_source") != "metadata" or not spec.get("dpi"):
        return None
    return float(spec["dpi"])


def _produce_original_eps(
    job,
    src,
    dpi: int,
    tmp_dir: Path,
    *,
    artifact_source=None,
    existing_only: bool = False,
    expect_receipt_id: str | None = None,
    figure_origin=None,
):
    """`scope=original` 的 EPS：由 worker 的 matplotlib 直接序列化（ADR 0046）。

    父进程没有 PostScript 写入器，所以这一格**只有一条路**：注册表里有这张图的
    脚本（或它是 runtime 素材）。没有就如实报 `eps_needs_script`，别的格式照常
    交付。尺寸事实从 EPS 自己的 `%%BoundingBox` 读（`engine/epsfile`），不拿
    请求里的 mm 数冒充测量值。
    """
    path = _serialize_figure(
        src.figure_id,
        src.overrides,
        "eps",
        dpi,
        job.warnings,
        tmp_dir,
        **_artifact_kwargs(artifact_source),
        **({"existing_only": True} if existing_only else {}),
        **({"expect_receipt_id": expect_receipt_id} if expect_receipt_id else {}),
        **({"figure_origin": figure_origin} if figure_origin is not None else {}),
    )
    if path is None or not path.is_file():
        # `existing_only` 下 `None` 有两种成因：没有脚本，或脚本在但没有活 Figure（冷 worker）。
        # 后者不是「没有脚本」——文案要让用户知道先打开这张图（A3b）
        cold = existing_only and _has_runnable_script(src.figure_id)
        return engine_exportjob.Produced(
            format=engine_exportreq.FORMAT_EPS,
            error_code="eps_needs_live_figure" if cold else "eps_needs_script",
            error_params={"figure": src.figure_id},
        )
    bbox = engine_epsfile.bounding_box_pt(path)
    return engine_exportjob.Produced(
        format=engine_exportreq.FORMAT_EPS,
        tmp_path=path,
        width_mm=round(bbox[0] * 25.4 / 72.0, 3) if bbox else None,
        height_mm=round(bbox[1] * 25.4 / 72.0, 3) if bbox else None,
        vector=True,
    )


def _has_runnable_script(rel_id: str) -> bool:
    """这张图有没有可重新运行的脚本（runtime 素材天生有；磁盘图看注册表按 stem 的映射）。"""
    if engine_runtimeasset.is_runtime_id(rel_id):
        return True
    return _disk_panel_rel(rel_id)[1] is not None


def _svg_asset_binding(src, tmp_dir: Path) -> tuple[str, str] | None:
    """SVG 素材的活 Figure 是否被证明出自这份文件的字节：是则回 `(被绑定的 sha256, 绑定时那次执行的回执 id)`，否则 `None`。

    回执 id 钉的是「哪一次 build 的活 Figure」：之后拿到 worker 要再核它（`expect_receipt_id`），
    期间重跑过就不能把新 Figure 画的 EPS 挂上旧绑定的基准。

    与 PDF 路径同一个先例（`svgstore.load(…, static_sha256=…)`，由 `_load_svg_snapshot` 的
    `static_source` 走）：只认「独立接纳、绑定到**当前精确字节**」的配对；同名脚本、预览、
    任意旧导出都不算。读不到就是没有证明，不是错误。
    """
    from .rendercore import sources as rc_sources

    path = safe_resolve(src.figure_id)
    static = rc_sources.FrozenSource(rc_sources.static_artifact(path, src.figure_id), path)
    saved = _load_svg_snapshot(src.figure_id, [], tmp_dir, static_source=static)
    if saved is None or not saved.svg_source_sha256:
        return None
    receipt_id = (saved.receipt or {}).get("receipt_id")
    return (saved.svg_source_sha256, receipt_id) if receipt_id else None


def _produce_svg_asset_eps(job, src, dpi: int, tmp_dir: Path, *, artifact_source=None):
    """SVG 素材（原图范围、无编辑）的 EPS：只在活 Figure 被证明出自这份文件时才给。

    顺序：没有脚本 → `eps_needs_script`；有脚本但无字节绑定的证明 → `eps_source_unverified`
    （**不碰 worker、不重跑脚本**）；有证明但没有活 Figure → `eps_needs_live_figure`（`existing_only`，
    同样不启动 worker）。给出的 EPS 带 `redraw` 基准，由 `enforce_one_basis` 与 SVG 的基准对质。
    """
    failure = {"figure": src.figure_id}
    if not _has_runnable_script(src.figure_id):
        return engine_exportjob.Produced(
            format=engine_exportreq.FORMAT_EPS, error_code="eps_needs_script", error_params=failure
        )
    bound = _svg_asset_binding(src, tmp_dir)
    if bound is None:
        return engine_exportjob.Produced(
            format=engine_exportreq.FORMAT_EPS,
            error_code="eps_source_unverified",
            error_params=failure,
        )
    bound_sha, bound_receipt_id = bound
    try:
        result = _produce_original_eps(
            job,
            src,
            dpi,
            tmp_dir,
            artifact_source=artifact_source,
            existing_only=True,
            expect_receipt_id=bound_receipt_id,
        )
    except FigureIdentityChanged:
        # 绑定核过之后又重跑了：现在的活 Figure 没被证明出自这份文件，不挂旧基准
        return engine_exportjob.Produced(
            format=engine_exportreq.FORMAT_EPS,
            error_code="eps_source_unverified",
            error_params=failure,
        )
    if result.tmp_path is not None:
        result.basis = engine_exportjob.Basis(engine_exportjob.BASIS_REDRAW, bound_sha)
    return result


def _export_produce_rendercore(
    job, tmp_dir: Path, *, artifact_sources=None, rerender_ids=frozenset(), raster_target=None
) -> list:
    """`scope=canvas` 的 `produce`：RenderPlan → Canonical PDF → child 栅格（U08 候选、U10 起默认，ADR 0067 / 0072）。

    **忠实于画布**——页面尺寸、布局、裁切照搬；多格式出自同一份 Canonical PDF，所以 PDF 与 PNG 不可能
    出自两个不同的语义状态。EPS 由 `job.produce` 报旧路同一个稳定码 `eps_not_for_canvas`（画布合成没有
    PostScript 写入器；把这一页栅格化再裹一层 PS 冒充矢量正是 §8 禁止的事），PDF / PNG / TIFF 照常交付。

    作业生命周期一字不改（仍是 `exportjob.run`）；这里只把三样东西接进去：执行侧源解析器（带
    override / runtime 素材由当次 worker 现画并附回执，磁盘原件不跑脚本）、进程级字体注册表、
    进程级 render child。中间文件全在这次作业自己的 `tmp_dir`（多实例互不串源）。
    """
    from .rendercore import facade as rc_facade, job as rc_job, sources as rc_sources

    dpi = job.request.ppi or engine_exportreq.PPI_DEFAULT

    class _StaticInProject:
        """项目根在**第一个面板**要解析时才问（`require_project()`）：只有文字 / 形状的画布不需要
        项目——与旧路 `safe_resolve` 只在碰面板时才要项目同一语义。"""

        def resolve(self, obj: dict):
            if Path(str(obj.get("id", ""))).suffix.lower() in SVG_EXT:
                safe_resolve(obj["id"])
                raise engine_exportreq.ExportRequestError(
                    "svg_asset_export_unsupported",
                    "Static SVG canvas conversion is not available",
                    {},
                )
            fs = rc_sources.StaticSourceResolver(require_project()).resolve(obj)
            # 这条路不经 `safe_resolve`（它自己做包含检查与存在性），TIFF 的支持范围得在这里补上：
            # 漏掉它，范围之外的 TIFF 在候选后端下会被画成一张错图交付（issue #534）。先让解析器把
            # 路径核进项目根，再读它的头
            if fs.path.suffix.lower() in TIFF_EXT:
                try:
                    tiffprobe.check(fs.path)
                except tiffprobe.UnsupportedTiff as exc:
                    raise _export_tiff_error(exc) from exc
            if (
                engine_exportreq.FORMAT_SVG in job.request.formats
                or obj.get("figure_snapshot") is not None
            ) and fs.artifact.kind == "pdf":
                saved = _load_svg_snapshot(
                    obj["id"], [], tmp_dir, static_source=fs, reference=obj.get("figure_snapshot")
                )
                if saved is not None:
                    return saved
                if obj.get("figure_snapshot") is not None:
                    raise engine_exportreq.ExportRequestError(
                        "svg_source_unsupported",
                        "Saved Figure snapshot no longer matches the static source",
                        {"id": obj["id"]},
                    )
            return fs

    class _Resolver(rc_sources.ExecutionSourceResolver):
        """`rerender_ids`：这几张磁盘图即使没有 override 也由 worker 现画（原图导出要 EPS 时的单一来源，
        与 `_resolve_panel_source(rerender=True)` 同一判定）。"""

        def resolve(self, obj: dict):
            if str(obj.get("id", "")) in rerender_ids:
                fs = self.execute(obj)
                if fs.artifact.origin != engine_figcapture.ORIGIN_EXECUTION:
                    raise rc_sources.SourceError(
                        "source_needs_execution",
                        f"{obj.get('id', '')}：execute 回调交回的不是执行产物",
                        {"figure": str(obj.get("id", ""))},
                    )
                return fs
            return super().resolve(obj)

    resolver = _Resolver(
        static=_StaticInProject(),
        execute=lambda obj: _execution_source(
            obj,
            dpi,
            job.warnings,
            tmp_dir,
            include_svg=engine_exportreq.FORMAT_SVG in job.request.formats,
            # 画布里的 live Figure 面板也要 matplotlib 自己的 <text>（ADR 0144）；旧 worker / 已存快照回退 path 版
            with_text_svg=engine_exportreq.FORMAT_SVG in job.request.formats,
            **(
                {"artifact_source": artifact_sources[obj["id"]]}
                if obj.get("source_policy") and artifact_sources
                else {}
            ),
        ),
    )
    # 标注里的公式先排好（子进程、按内容缓存，ADR 0152 PR 4）：RenderCore 只读结果，不起进程
    canvas = job.request.canvas
    math = (
        engine_mathtypeset.layouts_for(list(canvas.objects), _mathtext_project())
        if canvas is not None
        else {}
    )
    _prepare_source_fonts()
    try:
        produced = rc_job.produce(
            job,
            tmp_dir,
            sources=resolver,
            provider=rc_facade.provider(),
            host=rc_facade.host(),
            math=math,
            **({"raster_target": raster_target} if raster_target else {}),
        )
    except engine_exportreq.ExportRequestError as exc:
        # RenderCore 不认注册表：图名在这里补（`figure` / `id` 是画布面板的文件 id）
        raise _name_export_failure(exc)
    return _note_scripted_raster(produced, _scripted_raster_panels(job.request))


def _export_inspect(job, produced: list) -> list:
    """`exportjob.run` 的 `inspect` 钩子（U08，ADR 0068）：本体在 `engine/artifactinspect.py`（HTTP 与 MCP 共用），
    这里只交两样 app 才知道的东西——选中的后端名与契约层的 `probe_asset`（没 pikepdf 时 PDF 的基本观测经它）。"""
    return engine_artifactinspect.inspect_produced(
        job, produced, backend=pdfbackend.selected(), probe=pdfbackend.probe_asset
    )


class _PageJob:
    """多页 PDF 里「导其中一页」用的作业替身：请求换成这一页的单页请求，其余（取消位 / 警告 / 轨迹）原样委托真作业，
    这样每一页走的就是 `_export_produce_original` 本身，没有第二套单页导出。"""

    def __init__(self, job, request) -> None:
        self._job = job
        self.request = request

    def __getattr__(self, name):
        return getattr(self._job, name)


def _export_produce_merged_pdf(job, tmp_dir: Path, *, artifact_sources=None) -> list:
    """`merge_pdf`（#1370）：每一页先走现有的单页 PDF 导出（`_export_produce_original`，一字不改），
    再由 `pdfbackend.concat_pdf` 按请求给的页序 pikepdf 拼成一个文件，合成**一个** `Produced`。

    * 任何一页失败 = 整个多页 PDF 失败，带那一页自己的错误码（缺一页的多页 PDF 页序就错了，不交付）；
    * 同一张图在页序里出现多次（同一来源、同样的编辑）只导一次，按页序重复放；
    * 字体每页各嵌一份是已知代价（见 `rendercore/facade.concat_pdf`）。
    """
    req = job.request
    pages = req.merge_pdf.pages
    singles: list[Path] = []
    done: dict[str, Path] = {}
    done_products: dict = {}
    first = None
    vectors: list[bool] = []
    page_products: list = []
    for i, src in enumerate(pages):
        job.check_cancelled()
        key = json.dumps(
            [src.figure_id, src.overrides, src.figure_snapshot, src.figure_origin],
            sort_keys=True,
            default=str,
        )
        path = done.get(key)
        if path is None:
            page_dir = tmp_dir / f"page-{i + 1}"
            page_dir.mkdir()
            sub = dataclasses.replace(
                req, formats=(engine_exportreq.FORMAT_PDF,), original=src, merge_pdf=None
            )
            produced = _export_produce_original(
                _PageJob(job, sub), page_dir, artifact_sources=artifact_sources
            )
            one = produced[0]
            if one.error_code is not None or one.tmp_path is None:
                return [
                    engine_exportjob.Produced(
                        format=engine_exportreq.FORMAT_PDF,
                        error_code=one.error_code or "no_output",
                        error_params=one.error_params,
                    )
                ]
            path = one.tmp_path
            done[key] = path
            if first is None:
                first = one
            vectors.append(one.vector)
            done_products[key] = one
        singles.append(path)
        page_products.append(done_products[key])
    job.check_cancelled()
    out = tmp_dir / "merged.pdf"
    try:
        pdfbackend.concat_pdf(singles, out)
    except pdfbackend.PdfConcatError as exc:
        return [
            engine_exportjob.Produced(
                format=engine_exportreq.FORMAT_PDF,
                error_code="format_failed",
                error_params={"error": str(exc)[:200]},
            )
        ]
    return [
        engine_exportjob.Produced(
            format=engine_exportreq.FORMAT_PDF,
            tmp_path=out,
            # 页面尺寸取第一页（检查器按首页核）；各页尺寸以文件为准
            width_px=first.width_px,
            height_px=first.height_px,
            width_mm=first.width_mm,
            height_mm=first.height_mm,
            vector=all(vectors),
            # 检查器只读首页：逐页的单页文件交给 inspect 钩子各检查一遍（见 artifactinspect.inspect_produced）
            parts=page_products,
        )
    ]


def _export_produce(job, tmp_dir: Path, *, artifact_sources=None) -> list:
    for context in (artifact_sources or {}).values():
        _assert_artifact_current(context)
    pdfbackend.selected()  # 退役 / 写错的后端名在这里就报错（BackendSelectionError），不进作业再说
    if job.request.merge_pdf is not None:
        return _export_produce_merged_pdf(job, tmp_dir, artifact_sources=artifact_sources)
    if job.request.scope == engine_exportreq.SCOPE_ORIGINAL:
        produced = (
            _export_produce_original(
                job, tmp_dir, **({"artifact_sources": artifact_sources} if artifact_sources else {})
            )
            if job.request.formats
            else []
        )
        if job.request.include_script:
            job.check_cancelled()
            produced.append(_produce_edited_script(job, tmp_dir))
        return produced
    return _export_produce_rendercore(
        job, tmp_dir, **({"artifact_sources": artifact_sources} if artifact_sources else {})
    )


def _edited_script_worker(figure_id: str) -> tuple:
    """这张图的 `(worker, stem)`；没有脚本回 `(None, stem)`。"""
    if engine_runtimeasset.is_runtime_id(figure_id):
        return _engine_worker(figure_id)
    stem, info = _disk_panel(safe_resolve(figure_id))
    if info is None:
        return None, stem
    return _safe_worker(info["script"], info["entry"], stem), stem


def _shown_index(worker, stem: str) -> int | None:
    """这张图没经过 savefig 时，它是第几张这样的图（0 起）；经过 savefig 的回 None。

    序号与 `figcapture.collect_pyplot_figures` 给 stem 的顺序一致：块在 `plt.show` 时按同一个序号认图。
    """
    pyplot = [
        d.get("stem")
        for d in getattr(worker, "last_build_descriptors", None) or []
        if d.get("capture_source") == engine_figcapture.SOURCE_PYPLOT
    ]
    return pyplot.index(stem) if stem in pyplot else None


def _verify_edited_script(worker, stem: str, target: Path, adjusted, hot: dict, tmp_dir: Path):
    """修改后的脚本 + 没写进去的调整，从零重放一遍，必须等于用户看到的图（ADR 0171）。

    与写回同一把尺：`_compare_manifests`（几何）+ `_replay_pixel_diff`（像素）。脚本字节留在导出的临时目录，
    经影子脚本（ADR 0143 修订）运行，`__file__` 与 cwd 都是原脚本的；隔离模式顺带让重放碰不到原脚本本身。
    回分歧清单（空 = 过了）。
    """
    script_path = Path(worker.figures_dir) / worker.script_name
    roots = engine_writetripwire.isolate_entries(tmp_dir / "isolate", [str(script_path)])
    key = engine_execspec.write_roots_key(roots)
    with engine_shadowscript.shadow(worker.figures_dir, worker.script_name, target, key):
        fresh = engine_pool.one_shot(
            worker.script_name,
            worker.figures_dir,
            worker.entry,
            script_inputs=getattr(worker, "last_build_script_inputs", None) or [],
            pinned=engine_pool.pin_of_worker(worker),
            **({"run": worker.run} if getattr(worker, "run", None) is not None else {}),
            write_roots=roots,
        )
        try:
            resp = fresh.override(stem, adjusted.residual)
            warnings = [
                {"gid": "", "field": "warning", "hot": "", "fresh": str(w)}
                for w in resp.get("warnings") or []
            ]
            man_fresh = json.loads(
                Path(engine_figcapture.usable_preview_path(fresh.out_dir, stem, ".json")).read_text(
                    encoding="utf-8"
                )
            )
            diffs = _compare_manifests(
                _alias_baked_copies(hot, man_fresh, getattr(adjusted, "copies", ())), man_fresh
            )[0]
            if not diffs:
                pixel_diff, state = _replay_pixel_diff(worker, fresh, stem)
                if pixel_diff is not None:
                    diffs.append(pixel_diff)
                elif state != "ok":
                    # 热会话中途重开：像素没有比过。写回能如实报「没比」，这里没有第二次机会，不交付
                    diffs.append({"gid": "", "field": "pixels", "hot": state, "fresh": ""})
            return warnings + diffs
        finally:
            engine_pool.discard(fresh)


def _produce_edited_script(job, tmp_dir: Path):
    """导出里的「修改后的 .py」（ADR 0171）：**只产一份新文件，原脚本一个字节不动**。

    这份产物自己的失败只算它自己的（`Produced.error_code`），图片格式照常交付。
    验证过不了就不交付：一份画出来与界面不一样的脚本比没有更糟。
    """
    Produced = engine_exportjob.Produced
    key = engine_exportjob.SCRIPT_KEY

    def fail(code: str) -> "engine_exportjob.Produced":
        return Produced(format=key, error_code=code)

    src = job.request.original
    patches = list(src.overrides or [])
    try:
        worker, stem = _edited_script_worker(src.figure_id)
    except engine_pool.WorkerError as exc:
        LOG.warning("修改后的脚本：起不了 worker: %s", exc)
        return fail("script_export_run_failed")
    if worker is None:
        return fail("script_export_no_script")
    if engine_enginesession.is_native(worker):
        return fail("script_export_native")
    script_path = Path(worker.figures_dir) / worker.script_name
    if script_path.suffix.lower() != ".py":
        return fail("script_export_not_python")
    # `_edited` 后缀保证不了名字不同：脚本可能本来就叫这个（换回导出版继续改的人），导出目录也可能就是脚本目录。
    # 判据是同一个文件，不是路径字符串（硬链接、不分大小写的卷、符号链接）
    dest = job.export_dir / (job.script_name or "")
    if job.script_name and dest.exists() and os.path.samefile(dest, script_path):
        return fail("script_export_same_file")
    try:
        data = script_path.read_bytes()
        job.check_cancelled()
        # 热态必须正是这组 patches，manifest 才是用户看到的那张图
        worker.override(stem, patches)
        if getattr(worker, "script_sha1", "") != hashlib.sha1(data).hexdigest():
            return fail("script_export_script_changed")
        shown_index = _shown_index(worker, stem)
        if shown_index is not None and not re.search(rb"\bshow\s*\(", data):
            # 既不保存也不显示：脚本在终端里什么都不产出，修改没有生效的时机
            return fail("script_export_no_savefig")
        hot = _hot_manifest(worker, stem, patches)
        if hot is None:
            return fail("script_export_run_failed")
        adjusted = engine_scriptadjust.build(
            data,
            stem,
            patches,
            hot,
            version=engine_updater.current_version(),
            shown_index=shown_index,
        )
        target = tmp_dir / "edited-script.py"
        target.write_bytes(adjusted.data)
        job.check_cancelled()
        if adjusted.written:
            diffs = _verify_edited_script(worker, stem, target, adjusted, hot, tmp_dir)
            if diffs:
                LOG.warning("修改后的脚本没过验证: %s %s", stem, diffs[:REPLAY_DIFF_LIMIT])
                return fail("script_export_diverged")
    except engine_scriptadjust.ScriptAdjustError as exc:
        return fail(exc.code)
    except engine_pool.WorkerError as exc:
        LOG.warning("修改后的脚本：重跑失败: %s", exc)
        return fail("script_export_run_failed")
    except OSError as exc:
        LOG.warning("修改后的脚本：读写失败: %s", exc)
        return fail("script_export_unreadable")
    return Produced(
        format=key,
        tmp_path=target,
        script_report={"written": adjusted.written, "skipped": adjusted.skipped},
    )


def _style_check_report(spec: dict):
    """样式检查报告的生成器（`include_style_check_report` 打开时才被调用）。

    前端把**检查结果那半份**随请求发来（求值发生在前端，ADR 0030），服务端
    在这里补上只有它知道的那半份：Tavotto 版本、导出时间、真正落盘的文件名
    与尺寸、这次的 scope。

    **不写进报告的**：绝对路径、科研数据、图中文字、Agent 信息（§七）。
    """
    payload = spec.get("style_check_report") or spec.get("proof")
    if not isinstance(payload, dict):
        return None

    def make(job, outputs):
        files = [
            {
                "name": o.name,
                "format": o.format,
                "bytes": o.bytes,
                "px": [o.width_px, o.height_px] if o.width_px and o.height_px else None,
                "mm": [o.width_mm, o.height_mm] if o.width_mm and o.height_mm else None,
                "vector": o.vector,
            }
            for o in outputs
            if o.status == engine_exportjob.STATUS_DONE
        ]
        body = {
            **payload,
            "version": 3,
            "scope": job.request.scope,
            "formats": list(job.request.formats),
            "ppi": job.request.ppi,
            "background": job.request.background,
            "files": files,
            "ignored_transforms": (
                list(job.request.original.ignored) if job.request.original else []
            ),
            "exported_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "tavotto_version": engine_updater.current_version(),
        }
        # **只回字节**：文件叫什么由 `exportjob._plan_names()` 决定——报告和图
        # 一样是会被写进最终目录的产物，覆盖策略对它同样成立，名字的规则不能
        # 在这里再写一遍（PR #214 评审）
        return engine_atomicio.dumps_json(body, indent=1)

    return make


def _export_telemetry(job) -> None:
    """**文件真的写完之后**才记，且只记形状不记内容——没有文件名、没有导出
    目录、没有画布名、没有项目信息。埋点在服务端而不是前端，是因为前端记的是
    「用户点了导出」，点了之后还可能失败。`capture()` 自己吞掉一切失败。"""
    if job.status not in (engine_exportjob.STATUS_DONE, engine_exportjob.STATUS_PARTIAL):
        return
    done = {o.format for o in job.outputs if o.status == engine_exportjob.STATUS_DONE}
    panels = 0
    if job.request.canvas is not None:
        panels = sum(
            1
            for o in job.request.canvas.objects
            if o.get("type") == "panel" and not o.get("hidden")
        )
    elif job.request.original is not None:
        panels = 1
    engine_telemetry.capture(
        "export_completed",
        {
            "pdf": engine_exportreq.FORMAT_PDF in done,
            "png": engine_exportreq.FORMAT_PNG in done,
            "with_proof": job.report is not None
            and job.report.status == engine_exportjob.STATUS_DONE,
            "panel_count": min(panels, 1000),
        },
    )


def _export_result_telemetry(job) -> None:
    """导出终态 `export_result`：挂在作业的 `on_terminal` 上，由 `exportjob._emit` 在终局调**一次**。
    同步 / 后台两条路、预运行后失败、取消、`run()` 早退的失败都经同一个 `_emit`；
    请求被拒（`prepare` 抛）与 `overwrite=ask` 撞名（conflict）不到这里。"""
    props = engine_exporttelemetry.properties(job)
    if props is not None:
        engine_telemetry.capture("export_result", props)


def _legacy_export_response(job) -> tuple:
    """旧契约的回执形状（`files[] / export_dir / warnings`）。

    老标签页、CI 脚本与 `codex-plugin` 拿的都是这个形状；新界面读的是
    `job.to_payload()`。**两份不是两套实现**——它们是同一个作业的两种投影。
    """
    payload = job.to_payload()
    files = [
        {"name": o["name"], "url": o["url"]}
        for o in payload["outputs"]
        if o["status"] == engine_exportjob.STATUS_DONE and o["name"]
    ]
    if job.status == engine_exportjob.STATUS_FAILED:
        code = job.error_code or "export_failed"
        status = (
            409
            if code in ("bad_filename", "export_dir_unwritable", "artifact_source_unavailable")
            else 500
        )
        return jsonify(
            {
                "error": job.error_params.get("error") or f"导出失败（{code}）",
                "code": code,
                "params": job.error_params,
                **payload,
            }
        ), status
    return jsonify({**payload, "files": files, "warnings": job.warnings}), 200


def _classify_export_error(exc: BaseException):
    """导出作业里冒出的「渲染后端此刻不可用」→ 稳定码 `backend_unavailable`，不再笼统地记 `export_failed`
    （Codex #539）。判据归契约层（`pdfbackend.is_backend_unavailable`），这里只翻译。"""
    if isinstance(exc, engine_artifactcontext.ArtifactContextError):
        return exc.code, {**exc.params, "retryable": exc.retryable}
    if pdfbackend.is_backend_unavailable(exc):
        return "backend_unavailable", {"reason": str(exc)[:300]}
    if isinstance(exc, engine_inputremap.RemapChanged):
        # 导出途中改了指认（ADR 0106 §五）：与同步渲染的 409 同一个稳定码，界面按「可重试」提示
        return engine_inputremap.ERROR_CHANGED, {}
    return None


def _artifact_object(src) -> dict:
    return {
        "id": src.figure_id,
        "source_policy": src.source_policy,
        "expected_source": src.expected_source,
        "overrides": src.overrides,
        "confirmed_reconstruction_sha256": src.confirmed_reconstruction_sha256,
    }


def _export_artifact_sources(req):
    if req.canvas:
        objects = req.canvas.objects
    elif req.merge_pdf:
        objects = [_artifact_object(p) for p in req.merge_pdf.pages]  # 每一页各有自己的来源上下文
    else:
        objects = [_artifact_object(req.original)]
    contexts = {}
    for obj in objects:
        if obj.get("hidden") or (
            obj.get("source_policy") is None and obj.get("expected_source") is None
        ):
            continue
        rel_id = str(obj.get("id", ""))
        context = _artifact_source(
            rel_id,
            obj.get("source_policy"),
            obj.get("expected_source"),
            obj.get("overrides"),
            obj.get("confirmed_reconstruction_sha256"),
        )
        if rel_id in contexts and contexts[rel_id] != context:
            raise engine_artifactcontext.ArtifactContextError(
                "source_changed", "The selected source changed during export preparation."
            )
        if rel_id in contexts and isinstance(context, _SourceContext):
            # 同一张源的多个实例：确认状态按实例累积，零编辑的后来者不能盖掉带编辑的前者
            context = contexts[rel_id].merged_with(context)
        contexts[rel_id] = context
    return contexts


def _export_commit_guard(root, artifact_sources=None):
    """Carry project/remap and selected byte identities through final publication."""
    start = engine_inputremap.generation(root) if root else None
    sources = [(_artifact_path(key), value) for key, value in (artifact_sources or {}).items()]

    @contextmanager
    def guard():
        with engine_inputremap.landing(root, start) if root else contextlib.nullcontext():
            for path, context in sources:
                engine_artifactcontext.assert_current(path, context)
            yield

    return guard if root or sources else None


def _prepare_export_job(spec: dict):
    """请求 → 作业。请求不合法时回 (None, 响应)。

    后端选择在**进作业之前**问：退役 / 写错的 `TAVOTTO_RENDER_BACKEND` 当场抛 `BackendSelectionError`，由
    Flask 的漏斗回 500 + `backend_retired` / `backend_unknown`——放进作业里的话会被作业的兜底收成
    `export_failed`，用户只看到「导出失败」（Codex #539）。
    """
    pdfbackend.selected()
    out_dir = project_export_dir()
    try:
        job = engine_exportjob.prepare(
            spec, out_dir, project_id=getattr(_request_ctx(), "id", None)
        )
    except engine_exportreq.ExportRequestError as exc:
        return None, (
            jsonify({"error": exc.message, "code": exc.code, "params": exc.params}),
            409 if exc.code == "artifact_source_unavailable" else 400,
        )
    # 上一次进程被 kill 时留下的临时目录：**在这里顺手扫掉**，
    # 不然它们会一直躺在用户的导出目录里，看起来像是我们弄脏的
    engine_exportjob.sweep_stale_tmp_dirs(out_dir)
    # 作业已被受理：此后无论怎么结束都记一条终态（`export_result`）
    job.on_terminal = _export_result_telemetry
    return job, None


@app.post("/api/export")
def api_export():
    """按统一 ExportRequest 出图（同步）。

    `scope=canvas` 走布局合成（PDF 走 show_pdf_page 保持真矢量，PNG 由同一页
    渲染）；`scope=original` 走原图管线（矢量整页搬运，位图保持源像素网格）。

    **旧契约仍然成立**：没有 `filename` 的请求（`stem` + `dpi`，或更老的
    `items[]`+`texts[]`）由 `exportreq.normalize()` 抬成同一个作业，文件名照旧
    带时间戳后缀——老标签页与 CI 脚本一个字节都不用改。
    """
    spec = request.get_json(force=True)
    job, err = _prepare_export_job(spec)
    if job is None:
        return err
    artifact_sources = _export_artifact_sources(job.request)
    t0 = time.time()
    engine_exportjob.run(
        job,
        lambda j, tmp: _export_produce(
            j, tmp, **({"artifact_sources": artifact_sources} if artifact_sources else {})
        ),
        report=_style_check_report(spec),
        inspect=_export_inspect,
        classify_error=_classify_export_error,
        commit_guard=_export_commit_guard(getattr(_request_ctx(), "path", None), artifact_sources),
    )
    LOG.info(
        "导出[%s]: %s（scope=%s, %s, %.0fms，%d 条警告）",
        engine_logsafe.known(job.status, engine_exportjob.STATUSES),
        [o.name for o in job.outputs if o.name],
        engine_logsafe.known(job.request.scope, engine_exportreq.SCOPES),
        engine_logsafe.known_each(job.request.formats, engine_exportreq.ENGINE_FORMATS),
        (time.time() - t0) * 1000,
        len(job.warnings),
    )
    if job.warnings:
        LOG.warning("导出警告: %s", job.warnings)
    _export_telemetry(job)
    return _legacy_export_response(job)


@app.post("/api/export/start")
def api_export_start():
    """开一个后台导出作业，立刻回 `job_id`。

    进度经 SSE `export.progress` 推送；断线之后用 `/api/export/state` 补拉。
    **关掉导出对话框不取消它**——用户要取消得点「取消」（§九）。
    """
    spec = request.get_json(force=True)
    job, err = _prepare_export_job(spec)
    if job is None:
        return err
    artifact_sources = _export_artifact_sources(job.request)
    report = _style_check_report(spec)
    # 项目 id 在**请求上下文里**取好带走：后台线程没有 request context，
    # 到那边再问一次拿到的是"没有项目"
    pj = current_ctx().id

    def publish(payload: dict) -> None:
        sse_publish("export.progress", {**payload, "pj": pj})
        if payload.get("status") in (
            engine_exportjob.STATUS_DONE,
            engine_exportjob.STATUS_PARTIAL,
        ):
            _export_telemetry(job)

    ctx = current_ctx()

    def produce(j, tmp_dir):
        # 后台线程把自己钉在**起这次导出的那个项目**上：不钉的话
        # `_resolve_panel_source` 会落到默认项目，出来的是另一个图库的图
        with bound_project(ctx):
            return _export_produce(
                j, tmp_dir, **({"artifact_sources": artifact_sources} if artifact_sources else {})
            )

    def inspect(j, produced):
        with bound_project(ctx):
            return _export_inspect(j, produced)

    engine_exportjob.run_async(
        job,
        produce,
        publish=publish,
        report=report,
        inspect=inspect,
        classify_error=_classify_export_error,
        commit_guard=_export_commit_guard(ctx.path, artifact_sources),
    )
    return jsonify(job.to_payload())


@app.get("/api/export/state")
def api_export_state():
    """某个作业的当前状态（SSE 断了之后的补拉）。"""
    job_id = request.args.get("job_id", "")
    job = engine_exportjob.get(job_id)
    if job is not None and not _export_job_is_mine(job):
        # 别的项目的作业对本项目就是不存在：回得和真不存在的 id 一模一样（不泄露它存在，也不泄露它的请求与导出目录）
        job = None
    resp = jsonify(job.to_payload() if job is not None else {"job_id": job_id, "status": "unknown"})
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _export_job_is_mine(job) -> bool:
    """作业属于发起请求的这个项目（T04）。没记项目的作业（测试 / 内部探针）不设防，与旧行为一致。"""
    owner = getattr(job, "project_id", None)
    return owner is None or owner == getattr(_request_ctx(), "id", None)


@app.post("/api/export/cancel")
def api_export_cancel():
    """取消一个作业。回的是「有没有这个作业可取消」，**不是「已经取消了」**
    ——真正的清理发生在执行线程回到检查点的那一刻。"""
    body = request.get_json(force=True) or {}
    job_id = str(body.get("job_id") or "")
    job = engine_exportjob.get(job_id)
    ok = engine_exportjob.cancel(job_id) if job is None or _export_job_is_mine(job) else False
    return jsonify({"cancelling": bool(ok)})


def _mathtext_project() -> Path | None:
    """公式排版选解释器时参考的项目（与图同一条 `resolve_worker_python` 决策）；没有就回 None 走全局链条。"""
    try:
        ctx = _request_ctx()
    except Exception:  # noqa: BLE001 —— 作业线程里没有请求上下文 / 指名的项目不在了：退到全局链条
        return None
    return ctx.path if ctx is not None else None


#: `/api/mathtext` 一次最多排几条、每条源码多长（画布一屏的公式远小于此；超了是调用方的错）
MATHTEXT_MAX_ITEMS = 64
MATHTEXT_MAX_SRC = 2000


@app.post("/api/mathtext")
def api_mathtext():
    """标注公式的排版结果（ADR 0152 PR 4）：画布预览与导出读同一份（`engine/mathtypeset.py`，按内容缓存）。

    body `{"items": [{"src": "A e^{-E}", "family": "serif"}]}`（`family` 也可以是 `face:<族名>`：图内文字
    的公式按图上那张脸排）→ `{"ok": true, "results": [...]}`，
    结果是 em 单位、基线 y = 0、y 向上的路径段与盒子，或 `{"ok": false, "error": "…"}`。"""
    body = request.get_json(force=True, silent=True) or {}
    items = body.get("items")
    if not isinstance(items, list) or len(items) > MATHTEXT_MAX_ITEMS:
        return jsonify({"ok": False, "error": "bad_items"}), 400
    pairs: list[tuple[str, str]] = []
    for it in items:
        src = it.get("src") if isinstance(it, dict) else None
        if not isinstance(src, str) or len(src) > MATHTEXT_MAX_SRC:
            return jsonify({"ok": False, "error": "bad_items"}), 400
        fam = it.get("family")
        # `face:<族名>`（图内文字预览）只收名字合法的；写错的是调用方的错，不悄悄退成 serif
        if isinstance(fam, str) and fam.startswith(engine_mathtypeset.FACE_PREFIX):
            if not engine_mathtypeset.face_of(fam):
                return jsonify({"ok": False, "error": "bad_items"}), 400
        pairs.append((src, engine_mathtypeset.request_family(fam)))
    got = engine_mathtypeset.typeset_many(pairs, _mathtext_project())
    return jsonify(
        {"ok": True, "results": [got[engine_mathtypeset.key_of(s_, f)] for s_, f in pairs]}
    )


@app.post("/api/svg/import")
def api_svg_import():
    """外部 SVG → 画布上可编辑的对象（ADR 0189；`rendercore/svgimport.py`）。

    body `{"svg": "<svg …>"}` → `{"ok": true, "objects": [...], "size_mm": [w, h], "unsupported": {code: n}}`；
    `unsupported` 非空时前端把整个 SVG 当图片放进来并说原因。不联网、不读盘、不执行任何东西。"""
    from .rendercore import svgimport

    body = request.get_json(force=True, silent=True) or {}
    svg = body.get("svg")
    if not isinstance(svg, str) or not svg.strip():
        return jsonify({"ok": False, "error": "not_svg"}), 400
    try:
        out = svgimport.import_svg(svg)
    except svgimport.SvgImportError as exc:
        return jsonify({"ok": False, "error": exc.code}), 200
    return jsonify({"ok": True, **out})


#: 复制为 SVG 的输入上限（ADR 0189 §四）：请求字节、对象数、每个对象的裁剪层数、全部路径锚点、每段文字的字数
SVG_COPY_MAX_BYTES = 8 * 1024 * 1024
SVG_COPY_MAX_OBJECTS = 2000
#: IR 的嵌套上限是 16 层（`ir.MAX_DEPTH`）：每层剪切占一层组，对象自己再占一两层
SVG_COPY_MAX_CLIP_DEPTH = 8
SVG_COPY_MAX_NODES = 200_000
SVG_COPY_MAX_TEXT = 20_000


def _svg_copy_too_big(objs: list) -> bool:
    if len(objs) > SVG_COPY_MAX_OBJECTS:
        return True
    nodes = 0
    for o in objs:
        clip = o.get("clip")
        if clip is not None and (not isinstance(clip, list) or len(clip) > SVG_COPY_MAX_CLIP_DEPTH):
            return True
        for path in [o, *(clip or [])]:
            subs = path.get("subpaths") if isinstance(path, dict) else None
            for sp in subs if isinstance(subs, list) else ():
                nodes += len(sp.get("nodes") or ()) if isinstance(sp, dict) else 0
        text = o.get("text")
        if isinstance(text, str) and len(text) > SVG_COPY_MAX_TEXT:
            return True
    return nodes > SVG_COPY_MAX_NODES


@app.post("/api/svg/copy")
def api_svg_copy():
    """复制为 SVG（ADR 0189）：选中的标注 / 形状 / 路径 / 文字按**导出 SVG 的同一个写入器**写成一段 SVG 文本。
    body `{"objects": [<导出载荷，坐标已平移到选区左上为原点>], "w_mm": w, "h_mm": h}` → `{"ok": true, "svg": "…"}`。
    图（面板）不收——它的 SVG 要走导出（源文件、快照、产物验收那一套）。"""
    import tempfile

    from .rendercore import facade as rc_facade, ir as rc_ir, plan as rc_plan, svgwriter

    # 输入是前端的导出载荷，但接口照样当不受信任处理（ADR 0189 §四）：先按字节数挡，再解析 JSON，再数对象 / 锚点 / 文字 / 裁剪层数
    if (request.content_length or 0) > SVG_COPY_MAX_BYTES:
        return jsonify({"ok": False, "error": "too_large"}), 413
    body = request.get_json(force=True, silent=True) or {}
    objs = body.get("objects")
    try:
        w_mm, h_mm = float(body.get("w_mm")), float(body.get("h_mm"))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "bad_size"}), 400
    if (
        not isinstance(objs, list)
        or not objs
        or not all(
            isinstance(o, dict) and o.get("type") in ("text", "arrow", "shape", "path", "pathText")
            for o in objs
        )
        or not (
            math.isfinite(w_mm) and math.isfinite(h_mm) and 0 < w_mm <= 5000 and 0 < h_mm <= 5000
        )
    ):
        return jsonify({"ok": False, "error": "bad_objects"}), 400
    if _svg_copy_too_big(objs):
        return jsonify({"ok": False, "error": "too_large"}), 413
    _prepare_source_fonts()
    provider = rc_facade.provider()
    try:
        compiled = rc_plan.compile_page(
            w_mm,
            h_mm,
            objs,
            sources=None,  # type: ignore[arg-type]
            faces=provider,
            background=None,
            math=engine_mathtypeset.layouts_for(objs, _mathtext_project()),
        )
        with tempfile.TemporaryDirectory(prefix="tavotto-svgcopy-") as tmp:
            out = Path(tmp) / "copy.svg"
            svgwriter.write_svg(compiled.page, out, provider)
            svg = out.read_text(encoding="utf-8")
    except (rc_plan.PlanError, rc_ir.IRError) as exc:
        return jsonify({"ok": False, "error": exc.code}), 200
    return jsonify({"ok": True, "svg": svg})


#: `/api/text/outline` 一次最多转几个文字对象
TEXT_OUTLINE_MAX = 200


@app.post("/api/text/outline")
def api_text_outline():
    """文字转轮廓（ADR 0189；`rendercore/textoutline.py`）：字形取自导出用的同一份字体，转出来的路径与导出
    的字逐点重合。body `{"objects": [<导出载荷形状的文字对象>]}` → `{"ok": true, "results": [{"paths": [...]} | {"error": code}]}`。"""
    from .rendercore import facade as rc_facade, plan as rc_plan, textoutline

    body = request.get_json(force=True, silent=True) or {}
    objs = body.get("objects")
    if (
        not isinstance(objs, list)
        or not objs
        or len(objs) > TEXT_OUTLINE_MAX
        or not all(isinstance(o, dict) and o.get("type") in ("text", "pathText") for o in objs)
    ):
        return jsonify({"ok": False, "error": "bad_objects"}), 400
    if any(len(str(o.get("text") or "")) > SVG_COPY_MAX_TEXT for o in objs):
        return jsonify({"ok": False, "error": "too_large"}), 413
    _prepare_source_fonts()
    provider = rc_facade.provider()
    math = engine_mathtypeset.layouts_for(objs, _mathtext_project())
    results = []
    for o in objs:
        try:
            r: dict = {"paths": textoutline.outline_text(o, faces=provider, math=math)}
            if o.get("type") == "pathText":
                # 路径文字（ADR 0190）：自动离线算出来是多少——属性栏「离线」框用它做占位数
                r["auto_offset_pt"] = round(rc_plan.path_text_auto_offset(o, provider), 4)
                # 开放路径上放不下的字（ADR 0190）：画布在路径末端画红「+」
                r["overflow"] = rc_plan.path_text_overflow(o, provider)
            results.append(r)
        except rc_plan.PlanError as exc:
            results.append({"error": exc.code})
    return jsonify({"ok": True, "results": results})


def _prepare_source_fonts() -> None:
    """让「画布文字用原图字体」（ADR 0164）找得到原图那张脸：把项目解释器 / 内置 runtime 的 matplotlib
    字体目录登记为定位线索。**只算路径、不起进程、不改任何东西**；线索只影响「去哪找」，认脸仍只按 sha256。"""
    from .rendercore import userfonts

    pythons: list[str] = []
    try:
        project = _mathtext_project()
        if project is not None:
            hit = engine_pool.peek_worker_python(project)
            if hit is not None:
                pythons.append(hit[0])
    except Exception:  # noqa: BLE001 —— 项目解释器读不出来只是少一条线索
        pass
    bundled = engine_runtime.bundled_python()
    if bundled:
        pythons.append(bundled)
    dirs: list[Path] = []
    for py in pythons:
        dirs += userfonts.matplotlib_font_dirs(py)
    dirs += userfonts.matplotlib_font_dirs(None)
    # 英文留在内置字体、中文选本机字体时，`source_font` 的正文脸点名的是批准字体（ADR 0169）
    dirs.append(userfonts.approved_font_dir())
    userfonts.default_locator().add_hint_dirs(dirs)


#: `/api/source-fonts/status` 一次最多问几张脸（一页画布的标注远小于此）
SOURCE_FONTS_MAX_ITEMS = 64


@app.post("/api/source-fonts/status")
def api_source_fonts_status():
    """画布文字的 `sourceFont`（ADR 0164）在**这台机器**上能不能用：body `{"fonts": [{"sha256", "face"}]}` →
    `{"ok": true, "results": [{"sha256", "face", "state"}]}`，`state` 是 `ok` 或 `sourcefont.REASONS` 里的一个。

    判据与导出**同一个函数**（`HbFaceProvider.user_face`），所以预览 / 属性页说「能用」的，导出就嵌得进去。
    响应里没有路径，也没有字体文件的任何字节。"""
    from .rendercore import facade as rc_facade, sourcefont

    body = request.get_json(force=True, silent=True) or {}
    items = body.get("fonts")
    if not isinstance(items, list) or len(items) > SOURCE_FONTS_MAX_ITEMS:
        return jsonify({"ok": False, "error": "bad_items"}), 400
    _prepare_source_fonts()
    results = []
    provider = None
    for it in items:
        ref, bad = sourcefont.parse_source_font(
            {**it, "family": it.get("family") or "-"} if isinstance(it, dict) else None
        )
        if ref is None:
            return jsonify({"ok": False, "error": "bad_items"}), 400
        try:
            provider = provider or rc_facade.provider()
            provider.user_face(ref.primary)
            state = "ok"
        except sourcefont.UserFontUnavailable as exc:
            state = exc.reason
        results.append({"sha256": ref.primary.sha256, "face": ref.primary.face, "state": state})
    return jsonify({"ok": True, "results": results})


@app.get("/api/source-fonts/catalog")
def api_source_fonts_catalog():
    """这台机器上画布文字能用的字体（ADR 0169）：`{"ok", "state", "families", "builtin"}`。

    `state` 是 `scanning` 时清单还不全（首次走字体目录在后台，请求不等它），前端过一会儿再问。
    响应里只有名字与身份，没有路径。"""
    from .rendercore import fontcatalog

    _prepare_source_fonts()
    return jsonify({"ok": True, **fontcatalog.default_catalog().snapshot()})


@app.get("/api/source-fonts/<sha256>/<int:face>")
def api_source_fonts_bytes(sha256: str, face: int):
    """预览用：本机上这张脸的字节（单脸 sfnt）。**只来自本机、只按 sha256 取**，不走网络；禁止嵌入的脸
    不供（预览与导出同一条许可线）。会话认证与其它端点同一道全局 guard。"""
    import io

    from .rendercore import facade as rc_facade, sourcefont

    if not sourcefont.HEX64.match(sha256):
        return jsonify({"ok": False, "error": "bad_sha256"}), 400
    _prepare_source_fonts()
    try:
        record = rc_facade.provider().user_face(sourcefont.FaceRef("-", sha256, face)).record
    except sourcefont.UserFontUnavailable as exc:
        return jsonify({"ok": False, "error": exc.reason}), 404
    if record.path.suffix.lower() in (".ttc", ".otc"):
        from fontTools.ttLib import TTFont

        buf = io.BytesIO()
        TTFont(str(record.path), fontNumber=face, lazy=False).save(buf)
        data = buf.getvalue()
    else:
        data = record.path.read_bytes()
    resp = Response(data, mimetype="application/octet-stream")
    resp.headers["Cache-Control"] = "private, max-age=31536000, immutable"  # 内容由 sha256 决定
    resp.headers["ETag"] = f'"{sha256}-{face}"'
    return resp


@app.post("/api/export/validate")
def api_export_validate():
    """这次导出**在真的开始之前**能看出来的问题：重名、目录写不写得了、
    PPI 在这次格式组合下有没有意义。不出任何文件。"""
    spec = request.get_json(force=True)
    out_dir = project_export_dir()
    try:
        req = engine_exportreq.normalize(spec)
    except engine_exportreq.ExportRequestError as exc:
        return jsonify(
            {"ok": False, "error": {"code": exc.code, "params": exc.params, "message": exc.message}}
        ), 200
    # Acknowledge recognized policies and current disk identities, not Figure admission.
    # Reuse export's authority without a worker, including untouched original copies.
    artifact_sources = _export_artifact_sources(req)
    probe = engine_exportjob.ExportJob(id="probe", request=req, export_dir=out_dir)
    return jsonify(
        {
            "ok": True,
            **engine_exportjob.validate(probe),
            **_export_route_field(req),
            **({"artifact_sources": artifact_sources} if artifact_sources else {}),
        }
    )


def _export_route_field(req) -> dict:
    """route 是附加事实：算不出（比如没有打开项目就查注册表）就不给，validate 本身不因此失败；前端读不到按保守口径处理。"""
    try:
        return {"route": _export_route(req)}
    except Exception:  # noqa: BLE001
        LOG.warning("export route 算不出，validate 不带 route", exc_info=True)
        return {}


def _panel_file_kind(rel_id: str) -> str:
    if engine_runtimeasset.is_runtime_id(rel_id):
        return engine_exportroute.KIND_RUNTIME
    suffix = Path(rel_id).suffix.lower()
    if suffix == ".pdf":
        return engine_exportroute.KIND_PDF
    if suffix in SVG_EXT:
        return engine_exportroute.KIND_SVG
    return engine_exportroute.KIND_RASTER


def _export_route(req) -> dict:
    """这次导出每个面板 × 每种格式的来源（`engine/exportroute.py`，只回事实）：只查注册表，不执行、不读文件。"""
    return engine_exportroute.build_route(
        scope=req.scope, formats=req.formats, panels=_export_route_panels(req)
    )


def _scripted_raster_panels(req) -> list[str]:
    """这次导出里**有脚本**、却按磁盘上的位图原件整张嵌进去的面板 id（导出自检「留意：可以重画成矢量」的来源）。

    「整张嵌位图」只问 `exportroute.panel_route` 的 `embeds_disk_bitmap`（与 validate 的 route 同一判据），
    「有脚本」只问注册表；算不出就当没有——留意不编。"""
    try:
        panels = _export_route_panels(req)
    except Exception:  # noqa: BLE001
        LOG.warning("算不出整张嵌位图的有脚本面板，导出自检不报这一条", exc_info=True)
        return []
    out: list[str] = []
    for panel in panels:
        route = engine_exportroute.panel_route(
            scope=req.scope,
            formats=req.formats,
            file_kind=panel["file_kind"],
            overrides=panel.get("overrides"),
            has_script=panel["has_script"],
            has_snapshot=bool(panel.get("has_snapshot")),
        )
        if route["embeds_disk_bitmap"] and panel["has_script"] and panel["id"] not in out:
            out.append(panel["id"])
    return out


def _note_scripted_raster(produced: list, panels: list[str]) -> list:
    """把「哪几张有脚本的图是整张位图」记进 PDF 产物的计划半张（`plan.scripted_raster_panels`），检查器据此报留意。
    只记 PDF：PNG / TIFF 本来就是位图。"""
    if not panels:
        return produced
    for item in produced:
        if item.format != engine_exportreq.FORMAT_PDF or item.tmp_path is None:
            continue
        manifest = dict(item.manifest or {})
        key = "plan" if isinstance(manifest.get("plan"), dict) else "provenance"
        manifest[key] = {**(manifest.get(key) or {}), "scripted_raster_panels": list(panels)}
        item.manifest = manifest
    return produced


def _export_route_panels(req) -> list[dict]:
    """route 的输入：每个（可见）面板 `{id, overrides, has_snapshot, file_kind, has_script}`。"""
    if req.original is not None:
        raw = [
            {
                "id": req.original.figure_id,
                "overrides": req.original.overrides,
                "has_snapshot": req.original.figure_snapshot is not None,
            }
        ]
    else:
        raw = [
            {
                "id": str(o.get("id", "")),
                "overrides": o.get("overrides"),
                "has_snapshot": o.get("figure_snapshot") is not None,
            }
            for o in (req.canvas.objects if req.canvas is not None else [])
            if o.get("type") == "panel" and not o.get("hidden")
        ]
    return [
        {**p, "file_kind": _panel_file_kind(p["id"]), "has_script": _has_runnable_script(p["id"])}
        for p in raw
    ]


@app.get("/exports/<path:name>")
def api_exports(name):
    return send_from_directory(project_export_dir(), name, as_attachment=False)


# ------------------------- 可复现项目包 -------------------------------------
def _doc_objects(doc: dict) -> list[dict]:
    """布局文档里的全部对象：schema 2 单画布 / schema 3、4 跨全部画布。

    唯一出处在 `engine/projecthistory.doc_objects`（项目内时间线的「非空节点」判据用同一把尺子）。"""
    return engine_projecthistory.doc_objects(doc)


_sha1_of = engine_baked.sha1_of


def _package_svg_assets(doc, root, archive) -> int:
    """Bundle only referenced, verified project snapshots; never execute a script."""
    from .engine import svgstore

    count, seen = 0, set()
    with tempfile.TemporaryDirectory(prefix="tavotto-svg-package-") as temporary:
        staging = Path(temporary) / "figure_snapshots"
        for obj in _doc_objects(doc):
            if obj.get("type") != "panel" or not obj.get("fileId"):
                continue
            source_id, patches = obj["fileId"], obj.get("overrides") or []
            reference = obj.get("figureSnapshot")
            static_hash = None
            static = not patches and not engine_runtimeasset.is_runtime_id(source_id)
            if static and reference is None:
                try:
                    static_hash = engine_figcapture.hash_file(safe_resolve(source_id))[0]
                except Exception:
                    continue
            patch_hash = engine_patchspec.patch_hash(patches)
            key = (source_id, patch_hash, static_hash, (reference or {}).get("snapshotId"))
            if key in seen:
                continue
            seen.add(key)
            kwargs = dict(
                static_sha256=static_hash,
                remap_fingerprint=engine_inputremap.fingerprint(root),
                storage_root=_svg_storage_root(root),
            )
            if reference is not None:
                record = svgstore.load_document_snapshot(
                    root,
                    reference,
                    source_id=source_id,
                    patch_hash=patch_hash,
                    remap_fingerprint=engine_inputremap.fingerprint(root),
                    storage_root=_svg_storage_root(root),
                    include_identity=True,
                )
            else:
                record = svgstore.load(root, source_id, patch_hash, **kwargs)
            if not _svg_snapshot_matches_current(
                root,
                source_id,
                record,
                explicit=reference is not None,
                static=static,
            ):
                continue
            svgstore.save(
                root,
                source_id,
                patch_hash,
                pdf=record["pdf"],
                svg=record["svg"],
                artifact=record["pdf_artifact"],
                receipt=record["receipt"],
                execution_owner=record.get("execution_owner"),
                static_sha256=record["snapshot_identity"]["static_sha256"]
                if reference is not None
                else static_hash,
                remap_fingerprint=engine_inputremap.fingerprint(root),
                storage_root=staging,
                activate=True,
                **_svg_input_archive_kwargs(record.get("captured_input_archive")),
            )
            count += 1
        if count:
            relative = _svg_storage_root(root).relative_to(root).as_posix()
            for file in sorted(staging.rglob("*")):
                if file.is_file():
                    archive.write(file, f"assets/{relative}/{file.relative_to(staging).as_posix()}")
    return count


def _chart_source_entries(document: dict) -> list[dict]:
    """schema 4 正文引用的来源附件，按 `bytesSha256` 去重（附带引用本身供打包/安装用）。

    只认 schema 4：schema 2 / 3 里夹带的 `chartSource` 不是来源附件语义，打包时
    不当图表来源处理（也不让它把包打成看起来缺附件）。
    """
    if not _has_chart_state(document):
        return []
    entries: dict[str, dict] = {}
    for obj in _doc_objects(document):
        reference = obj.get("chartSource")
        if not isinstance(reference, dict):
            continue
        digest = reference.get("bytesSha256")
        if not isinstance(digest, str):
            continue
        entry = entries.setdefault(
            digest,
            {
                "sha256": digest,
                "sizeBytes": reference.get("sizeBytes"),
                "sceneDigest": reference.get("sceneDigest"),
                "panels": [],
                "_reference": reference,
                "_references": [],
            },
        )
        panel = obj.get("id")
        entry["_references"].append(reference)
        if isinstance(panel, str) and panel not in entry["panels"]:
            entry["panels"].append(panel)
    return [entries[digest] for digest in sorted(entries)]


@app.post("/api/package")
def api_package():
    """把布局打成可复现项目包（zip）：布局 + 引用素材 + 源脚本 + 清单。

    清单记录每个素材的 sha1，换机器打开时据此发现缺失/内容漂移；
    打包只读 figures 目录，不写入任何源文件。
    """
    root = require_project()
    body = request.get_json(force=True)
    doc = body.get("doc")
    if not isinstance(doc, dict) or doc.get("schema") not in engine_documents.SUPPORTED_SCHEMAS:
        return jsonify({"error": "无效的排版", "code": "invalid_document"}), 400
    # 与保存同一条准入：schema 4 的正文必须带合法的 `chartSource` 引用，否则打出来
    # 的包在接收方重开时第一笔保存就写不回去（缺来源）。schema 2 / 3 仍只查骨架。
    doc = _validate_storage_document(doc)
    default_stem = (
        (doc.get("project") or {}).get("name")
        if doc.get("schema")
        in (engine_documents.SCHEMA_PROJECT, engine_documents.SCHEMA_CHART_PROJECT)
        else doc.get("name")
    )
    stem = re.sub(r"[^\w\-一-鿿]+", "_", body.get("stem") or default_stem or "package")

    panel_ids = sorted(
        {o.get("fileId") for o in _doc_objects(doc) if o.get("type") == "panel" and o.get("fileId")}
    )
    assets, missing_now, scripts, runtime_assets = [], [], {}, []
    for rel_id in panel_ids:
        # runtime 素材（ADR 0013）：包里带**描述符 + 源脚本**，不带 cache
        # 副本——cache 是本机派生物不是原件，接收方跑一次脚本即可重建。
        # 它没有磁盘文件这件事是设计而非缺失，绝不进 missing 清单。
        if engine_runtimeasset.is_runtime_id(rel_id):
            info = _resolve_runtime_asset(rel_id)
            entry = {"id": rel_id, "kind": "runtime"}
            if info is not None:
                entry.update(script=info["script"], stem=info["stem"])
                scripts[info["script"]] = root / info["script"]
            runtime_assets.append(entry)
            continue
        p = (root / rel_id).resolve()
        entry = {"id": rel_id}
        if p.is_relative_to(root.resolve()) and p.is_file():
            entry.update(sha1=_sha1_of(p), mtime=int(p.stat().st_mtime), bytes=p.stat().st_size)
            _stem, info = _disk_panel_rel(rel_id.replace("\\", "/"))
            if info is not None:
                entry["script"] = info["script"]
                scripts[info["script"]] = root / info["script"]
            assets.append(entry)
        else:
            missing_now.append(rel_id)

    # schema 4 的来源附件是正文的一部分：包必须带上精确字节，否则换台机器 /
    # 换个项目打开后第一次保存会因 `chart_source_mismatch` 写不回去。附件按摘要
    # 命名（`chart_sources/<sha256>.svg`），只从**当前项目**的权威目录读；缺了就
    # 在清单里明确报出来，不静默打一个保存不回去的包。
    chart_entries = _chart_source_entries(doc)
    chart_blobs: dict[str, bytes] = {}
    missing_chart_sources: list[str] = []
    if chart_entries:
        from .engine import documentassets

        for entry in chart_entries:
            entry.pop("_reference")
            references = entry.pop("_references")
            try:
                for reference in references:
                    source = documentassets.load_source(project_layout_dir(), reference)
                data = source.input_svg
            except (
                OSError,
                ValueError,
                engine_documents.DocumentError,
                documentassets.DocumentAssetError,
            ):
                missing_chart_sources.append(entry["sha256"])
                continue
            chart_blobs[entry["sha256"]] = data
            entry["file"] = f"chart_sources/{entry['sha256']}.svg"

    manifest = {
        "kind": engine_brand.PACKAGE_KIND,
        "version": 1,
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "figures_dir": str(root),
        "page": doc.get("page"),
        "export_settings": body.get("settings") or {},
        "assets": assets,
        "missing_at_pack_time": missing_now,
        "scripts": sorted(scripts),
        # 旧读取端不认识这个键会原样忽略（package/open 本来就不校验 kind）
        "runtime_assets": runtime_assets,
    }
    if chart_entries:
        manifest["chart_sources"] = chart_entries
        manifest["missing_chart_sources"] = missing_chart_sources

    out_dir = project_export_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    # 包是 .tavotto 单文件扩展（zip 容器）。**写出端只有这一个名字**——改名到
    # Tavotto 时旧扩展降级的做法被否掉了（见 engine/brand.py 的干净断裂说明）。
    # 读取端（api_package_open）不校验 kind、也不看扩展名，只认 zip 里的结构，
    # 所以更早的包实际上仍打得开——那是**不校验的副作用，不是我们许下的承诺**。
    name = f"{stem}_{time.strftime('%m%d_%H%M%S')}{engine_brand.PACKAGE_EXT}"
    out = out_dir / name
    import zipfile  # noqa: PLC0415 — 仅此端点用

    snapshot_warnings = _freeze_document_svg_sources(doc)
    if snapshot_warnings:
        manifest["svg_snapshot_warnings"] = snapshot_warnings
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        try:
            manifest["figure_snapshots"] = _package_svg_assets(doc, root, z)
        except Exception:
            LOG.info("Project package could not include SVG snapshots", exc_info=True)
            manifest["figure_snapshots"] = 0
            manifest["svg_snapshot_warning"] = True
        z.writestr("layout.json", json.dumps(doc, ensure_ascii=False, indent=1))
        z.writestr("package_manifest.json", json.dumps(manifest, ensure_ascii=False, indent=1))
        for entry in assets:
            z.write(root / entry["id"], f"assets/{entry['id']}")
        for rel, path in scripts.items():
            if path.is_file():
                z.write(path, f"scripts/{rel}")
        # 精确 INPUT 字节，内容寻址；读取端按 sha256 核对后再安装。
        for digest, data in sorted(chart_blobs.items()):
            z.writestr(f"chart_sources/{digest}.svg", data)
    LOG.info("项目包: %s（%d 素材, %d 脚本）", name, len(assets), len(scripts))
    return jsonify(
        {
            "name": name,
            "url": f"/exports/{name}",
            "assets": len(assets),
            "missing": missing_now,
            "chart_sources": len(chart_blobs),
            "missing_chart_sources": missing_chart_sources,
        }
    )


@app.post("/api/package/open")
def api_package_open():
    """检视上传的项目包：取出布局，并对照当前图库列出缺失/内容漂移的素材。

    图库素材仍然**只读不安装**（用户自己在重链接对话框里决定）。schema 4 的
    `chartSource` 例外：它是文档正文的一部分，不是图库素材。包里有精确字节时按
    摘要核对后放进当前项目的 `tavottofile/chart_sources/`（内容寻址、不覆盖既有
    字节），否则导入的图表文档第一次保存就会因缺来源写不回去。安装失败只报缺失，
    不影响打开。
    """
    file = request.files.get("package")
    if file is None:
        return jsonify(
            {"error": "缺少上传文件（multipart 字段 package）", "code": "package_file_missing"}
        ), 400
    import io
    import zipfile  # noqa: PLC0415
    import zlib  # noqa: PLC0415

    try:
        z = zipfile.ZipFile(io.BytesIO(file.read()))
        # 包里那份 layout.json 也是一份**文档**，读侧同一道闸：含 NaN 的包
        # 后端读得动，而这个端点把 doc 原样 `jsonify` 回前端——那一步再把
        # `NaN` 写回响应里，浏览器 `JSON.parse` 当场炸。`DocumentError` 是
        # `ValueError`，落进下面的 `package_invalid`（连原因一起回给用户）：
        # 对一个上传上来的包，「不是有效的项目包 + 原因」比「磁盘上那份坏了」
        # 更贴合用户处境。
        doc = engine_documents.loads_document(z.read("layout.json"))
        manifest = json.loads(z.read("package_manifest.json"))
    except (KeyError, ValueError, zipfile.BadZipFile) as exc:
        return jsonify(
            {
                "error": f"不是有效的项目包: {exc}",
                "code": "package_invalid",
                "params": {"reason": str(exc)},
            }
        ), 400
    schema = doc.get("schema")
    if type(schema) is int and schema > engine_documents.SCHEMA_CURRENT:
        # 更新的 Tavotto 打出的包：与排版的 `schema_too_new` 同一结局（界面给「检查更新」），
        # 不说成「不是项目包」——这份包本身没坏，是这个版本读不了（#1921）
        return jsonify(
            {
                "error": f"这个项目包来自更新的 Tavotto（schema {schema}），请升级后再打开",
                "code": "package_schema_too_new",
                "params": {"schema": schema},
            }
        ), 400
    if schema not in engine_documents.SUPPORTED_SCHEMAS:
        return jsonify(
            {
                "error": (
                    "项目包里的布局需要 schema "
                    + " 或 ".join(str(s) for s in engine_documents.SUPPORTED_SCHEMAS)
                ),
                "code": "package_schema_unsupported",
            }
        ), 400

    doc = _validate_storage_document(doc)
    root = require_project()
    missing, drifted = [], []
    for entry in manifest.get("assets", []):
        rel_id = entry.get("id", "")
        # 老包里不会有 runtime 条目；防的是手改包/未来版本混入——runtime
        # 素材没有磁盘文件是设计，不按缺失报
        if engine_runtimeasset.is_runtime_id(rel_id):
            continue
        p = (root / rel_id).resolve()
        if not (p.is_relative_to(root.resolve()) and p.is_file()):
            missing.append(rel_id)
        elif entry.get("sha1") and _sha1_of(p) != entry["sha1"]:
            drifted.append(rel_id)

    missing_chart_sources: list[str] = []
    verified_chart_sources: list[dict] = []
    chart_entries = _chart_source_entries(doc)
    if chart_entries:
        from .engine import documentassets

        for entry in chart_entries:
            digest = entry["sha256"]
            reference = entry.pop("_reference")
            references = entry.pop("_references")
            data = None
            try:
                # 有界读取：包是上传上来的，不能先解压进内存再问大小。
                with z.open(f"chart_sources/{digest}.svg") as stream:
                    data = stream.read(documentassets.MAX_SOURCE_BYTES + 1)
            except (
                KeyError,
                zipfile.BadZipFile,
                zlib.error,
                lzma.LZMAError,
                EOFError,
                OSError,
                RuntimeError,
            ):
                data = None
            if data is not None and len(data) > documentassets.MAX_SOURCE_BYTES:
                data = None
            if data is not None and hashlib.sha256(data).hexdigest() == digest:
                try:
                    for ref in references:
                        documentassets.verify_source_bytes(data, ref)
                    documentassets.freeze_source(
                        project_layout_dir(),
                        reference.get("sourceId"),
                        data,
                        scene_digest=reference.get("sceneDigest"),
                    )
                except (
                    OSError,
                    engine_documents.DocumentError,
                    documentassets.DocumentAssetError,
                ):
                    pass
            # 包里没带 / 带的不对：当前项目里已经有一份内容相同的也算可用
            # （同机重新打开自己打的包、或之前已经安装过）。
            try:
                for ref in references:
                    documentassets.load_source(project_layout_dir(), ref)
                verified_chart_sources.extend(references)
                continue
            except (
                OSError,
                engine_documents.DocumentError,
                documentassets.DocumentAssetError,
            ):
                pass
            missing_chart_sources.append(digest)
    return jsonify(
        {
            "doc": doc,
            "manifest": {
                k: manifest.get(k)
                for k in ("created_at", "figures_dir", "page", "export_settings", "scripts")
            },
            "missing": missing,
            "drifted": drifted,
            # 来源附件装不上时明确报出来：这份文档打开后能看，但下一次保存会失败。
            "missing_chart_sources": missing_chart_sources,
            "verified_chart_sources": verified_chart_sources,
        }
    )


# ------------------------- SSE 事件流 --------------------------------------
_sse_subs: list[queue.Queue] = []


def sse_publish(event: str, data: dict) -> None:
    for q in list(_sse_subs):
        try:
            q.put_nowait((event, data))
        except queue.Full:
            pass


#: 「准备中」的子阶段先后（#479）：只前进不后退，同一阶段只发一次
_PREPARING_STAGE_ORDER = (engine_pool.STAGE_ENVIRONMENT, engine_pool.STAGE_STARTING)


def _preparing_stage_relay(pj: str, rel_id: str):
    """取会话期间把池报的阶段转成带 `stage` 的 `render.preparing`（#479）。

    热路径只会走到「找运行环境」那一步，而且一闪而过；冷启动才会看到「启动 Python」。
    阶段只前进：取会话里解析解释器可能在起子进程之后再碰一次，不能让界面倒回去。
    """
    reached = -1

    def relay(stage: str) -> None:
        nonlocal reached
        if stage not in _PREPARING_STAGE_ORDER:
            return
        rank = _PREPARING_STAGE_ORDER.index(stage)
        if rank <= reached:
            return
        reached = rank
        sse_publish("render.preparing", {"pj": pj, "id": rel_id, "stage": stage})

    return relay


@contextlib.contextmanager
def _relay_build_progress(worker, pj: str, rel_id: str):
    """这条渲染请求在等 build 的期间，把引擎的「日志仍在增长」转成 `render.progress`（#1207）。

    前端看门狗按它续期。**等锁的重试也在这里登记**：build 线程扇出给所有订阅者，
    所以排在同一把 `w.lock` 后面的请求同样收得到，不会因为自己没出声而再超时一次。
    事件只带 pj + id（与 `render.preparing` 同一种关联）——build 是文件级的，没有变体维度。
    """
    progress = getattr(worker, "progress", None)
    if progress is None:  # 测试替身 / 没有进度通道的 worker
        yield
        return
    with progress.listen(lambda: sse_publish("render.progress", {"pj": pj, "id": rel_id})):
        yield


#: 此刻连着的、声明能答脚本 `input()` 的事件流（ADR 0099 §五）：流 id → 它**此刻**在看的项目 id（还没说 = None）。
#: 只有主界面带 `answers=1`；它是同一条 `/api/events` 的查询参数，认证与普通事件流完全相同（ADR 0008），不是新通道。
#: **按项目认**：界面开着 A 时，B 的后台 / MCP 渲染问到 input 必须立即 `script_needs_input`——A 的界面按 `pj`
#: 丢掉 B 的事件，没人会答（Codex #680 P1）。事件流是全进程一条、跨项目切换存活的，所以项目不取连接那一刻的 pj，
#: 由界面在拿到 `stream.hello` 与每次换项目时经 `/api/script_input/listen` 报上来。
_answerer_streams: dict[str, str | None] = {}
_answerer_lock = threading.Lock()


def _has_script_input_answerer(project: str | Path) -> bool:
    """此刻有没有一条能答题的事件流正在看 `project`。"""
    pids = set(_project_ids_at(project))
    with _answerer_lock:
        return any(pid in pids for pid in _answerer_streams.values() if pid)


@app.get("/api/events")
def api_events():
    q: queue.Queue = queue.Queue(maxsize=200)
    _sse_subs.append(q)
    answers = request.args.get("answers") == "1"

    def gen():
        stream_id = uuid.uuid4().hex if answers else ""
        if stream_id:
            with _answerer_lock:
                _answerer_streams[stream_id] = None
        try:
            yield ": connected\n\n"
            if stream_id:
                # 告诉界面这条流叫什么：它据此报「我在看哪个项目」
                hello = json.dumps({"stream_id": stream_id})
                yield f"event: stream.hello\ndata: {hello}\n\n"
            while True:
                try:
                    ev, data = q.get(timeout=15)
                except queue.Empty:
                    yield ": ping\n\n"
                    continue
                yield f"event: {ev}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
        finally:
            _sse_subs.remove(q)
            if stream_id:
                with _answerer_lock:
                    _answerer_streams.pop(stream_id, None)

    return Response(
        gen(),
        mimetype="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


def _project_ids_at(project: str | Path) -> list[str]:
    """这个路径此刻对应哪些已打开的项目 id（按真实路径比）。不拿 `_PROJECT_LOCK`：调用方可能在起 worker 的门里。"""
    try:
        target = Path(project).resolve()
    except OSError:
        target = Path(project)
    return [pid for pid, ctx in dict(PROJECTS).items() if Path(ctx.path).resolve() == target]


def _publish_script_input(event: str, project: str, data: dict) -> None:
    """脚本 `input()` 的三条事件（ADR 0099）：只发给那个项目。项目此刻没打开就不发——空 `pj` 会被每个
    标签页收下（#606 第 2 条）。"""
    for pid in _project_ids_at(project):
        sse_publish(event, {"pj": pid, **data})


engine_inputbroker.set_frontend(_publish_script_input, _has_script_input_answerer)


def _publish_user_environment_adopted(project: str, entry: dict) -> None:
    """跑前的门自动改用了用户自己的环境（ADR 0079）：告诉界面换成了哪个，好给一条可撤销的提示。"""
    try:
        target = Path(project).resolve()
    except OSError:
        target = Path(project)
    # 不拿 `_PROJECT_LOCK`：这里跑在起 worker 的门里，调用链上游可能正持有它。快照一份字典就够
    pids = [pid for pid, ctx in dict(PROJECTS).items() if Path(ctx.path).resolve() == target]
    if not pids:
        # 路径此刻不在 PROJECTS 里（刚关掉）：**不发**。以前以空 `pj` 群发，前端那道按项目挡事件的闸对
        # 「没有 pj」一律放行，每个标签页都会冒出「已改用某环境」（#606 第 2 条）。改用本身已经记在那个
        # 项目的设置里，重开时环境行照实显示；丢掉的只是一条临时提示
        LOG.info("自动改用的通知没有对应的已打开项目，不发: %s", entry.get("id", ""))
        return
    for pid in pids:
        sse_publish(
            "engine.environment_adopted",
            {
                "pj": pid,
                # 不带路径（ADR 0053 §二）：界面只说「改用了哪一类、叫什么、哪个版本」
                "id": entry.get("id", ""),
                "source": entry.get("source", ""),
                "label": entry.get("label", ""),
                "python_version": entry.get("python_version", ""),
            },
        )


engine_deprepair.on_user_environment_adopted(_publish_user_environment_adopted)


# ------------------------- 项目（Project）管理 -------------------------------
# 对象层级见 docs/adr/0001-project-canvas-tab-object.md：Project = 图库路径 +
# 素材根 + 导出/备份位置 + 设置。用户级配置（最近项目等）存 engine_config。
def _panel_files_of_stems(ctx: "ProjectCtx", stems: list[str]) -> list[str] | None:
    """这些 stem（图）在磁盘上的**所有文件 id**（与 `/api/panels` 的 `id` 逐字相同）；算不出返回 None。

    含被同一张图的 PDF 让位隐藏的位图（`include_shadowed`）：排版里留着的 PNG 面板不会因为素材盘点不再列它就收不到
    事件、永远渲染旧脚本的结果。同 stem 的**另一张**图的文件不算（甲的 `panel.png` 不在乙的 files 里）。

    **只发完整的列表**：枚举用 `strict=True`，任何一处读不动（某个子目录暂时不可读）就抛、返回 None（事件不带 `files`，
    前端退回按文件名 stem）。残缺列表被前端当权威，被跳过的子树里的面板就永远不会被标 stale；不做「部分带」。

    `panel.file_changed` 带上它，前端对非 runtime 面板按 fileId 精确匹配，不再拿异步加载的素材清单去推断
    「这个文件是哪张图」（#1251）。判据与素材盘点是同一个出处：`project_refresh.figure_key_of`
    （`Registry.artifact_stem`）——同 stem 两张图时乙的脚本变了，files 是 `panel.pdf`，不含 `panel.png`。
    """
    try:
        root = ctx.path.resolve()
        wanted = set(stems)
        key = engine_refresh.figure_key_of(root, ctx.registry)
        return sorted(
            str(p.relative_to(root))
            for p, _kind in engine_refresh.iter_assets(
                root, strict=True, reg=ctx.registry, include_shadowed=True
            )
            if key(p) in wanted
        )
    except Exception:  # noqa: BLE001 —— 旁路信息：算不出（含某个子目录读不了）就不带，**不带残缺列表**
        LOG.debug("panel.file_changed 的 files 计算失败", exc_info=True)
        return None


def _script_change_handler(ctx: "ProjectCtx", reason: str = "watcher"):
    """watcher 回调必须绑定到具体项目——事件里带上 pj，别的标签页才不会
    因为另一个图库的脚本变动去重渲染自己的面板。

    `reason` 只有两个取值：`watcher`（默认）与 `ai`（`_after_ai_change`）。前端
    据它决定要不要单独弹「脚本已更新」——AI 那条路紧跟着还有一条 `ai.done`
    在说同一件事，两条提示只留一条。
    """

    def _on_change(changed: list[str]) -> None:
        stems = [s for sc in changed for s in ctx.registry.stems_of(sc)]
        payload = {"scripts": changed, "stems": stems, "pj": ctx.id, "reason": reason}
        files = _panel_files_of_stems(ctx, stems)
        if files is not None:  # 算不出就不带：前端退回按文件名 stem（老行为）
            payload["files"] = files
        sse_publish("panel.file_changed", payload)

    return _on_change


def _after_ai_change(ctx: "ProjectCtx", script: str) -> dict:
    """AI 改完脚本之后的**后端确定性路径**（ADR 0041 §2）。

    顺序与 watcher 的 `_dispatch` 逐字相同：作废 worker → 统一刷新 →
    `panel.file_changed`。区别只在「谁先看到这次写入」：

    * 先问 watcher（`engine_watch.absorb`）：这条脚本此刻的签名它消化过没有。
      没消化过（常态——CLI 刚退出，watcher 还在防抖）→ 三件事这里做全，并把
      签名记成已消化，watcher 下一轮不再重复；
    * 已经消化过（CLI 写完文件后又跑了几秒才退出）→ 作废与事件 watcher 已经
      发过，这里**只**再走一次刷新——它按内容比对，无差异一条事件都不发；
    * 项目已经关闭 → 抛 `project_closed`，进 `ai.done.refresh` 的 failed 档。

    **不 probe、不跑脚本**：刷新只读 AST（ADR 0025）；重渲染由前端收到
    `panel.file_changed` 之后按既有纪律决定（正在画布上的面板才重建）。
    """
    if PROJECTS.get(ctx.id) is not ctx:
        raise engine_refresh.RefreshError("project_closed", "项目已关闭，AI 修改后的刷新跳过")
    fresh = engine_watch.absorb(ctx.path, [script])
    first = fresh is None or script in fresh
    if first:
        engine_pool.invalidate(script, str(ctx.path))
    result = refresh_project(ctx, reason="ai", changed_paths=[script])
    if first and (ctx.path / script).exists():
        _script_change_handler(ctx, reason="ai")([script])
    result["panel_event"] = bool(first)
    return result


def _ai_task_hooks(ctx: "ProjectCtx", script: str, entry: str, selection=None) -> dict:
    """TAF 改图（ADR 0138 Phase 3b）提交前后的渲染层事实，注入给 AI 桥；**只在实验开关打开时**被调用。

    * `before`：池里**已经 build 过**的那个 safe 会话（`pool.peek`，不建、不执行）按**无 override** 重放出的 manifest；没有 → None
      （这次会话里没渲染过这张图，桥据此不做改后渲染）；会话 build **实际执行**的源码 sha256 必须等于此刻磁盘脚本；
    * `retire`：写入之后、刷新之前尽力同步退役该脚本的全部旧会话（`invalidate(force=True)`），让 after 少撞上旧会话；
      **不是正确性依据**；
    * `after(expected_sha256)`：提交并统一刷新之后，按磁盘面板的同一扇门（`enginesession.resolve`、safe、同一份运行配置）
      取会话并 build——就是前端收到 `panel.file_changed` 后本来就要做的那次重渲染；前端随后来时会话已 built，不再执行第二次。
      判据是「执行了哪一版源码」：会话自报的 `last_build_source_sha256` 必须等于刚提交字节的 sha256，否则抛
      `StaleSession`（去重回旧会话、watcher 时序、启动采样 A→B→A 都落在这里）。

    两边都按这个脚本此刻登记的全部 stem 读 `<out_dir>/<stem>.json`。

    `selection`：runtime 面板传入它**当初那份**运行配置（`runtimeasset.run_selection`，None = 无参数），校验与画布
    渲染同一份；不传 = 项目此刻的默认配置（磁盘面板）。"""

    def run_selection():
        if selection is not None:
            return selection()
        return engine_runconfig.default_selection(ctx.path, script)

    def manifests(worker) -> dict:
        out = {}
        for stem in ctx.registry.stems_of(script):
            try:
                out[stem] = json.loads(
                    Path(
                        engine_figcapture.usable_preview_path(worker.out_dir, stem, ".json")
                    ).read_text(encoding="utf-8")
                )
            except (OSError, ValueError):
                continue
        return out

    def baseline_manifests(worker) -> dict:
        """改前基准 = 每个 stem 的**无 override** 重放（`override(stem, [])`），不是落盘的那份。

        落盘 manifest 带着用户在界面上叠的 override，改后 build 不带；直接比可编辑字段会把用户 override 过的每个属性都当成
        这次的改动（`figureverify.changes_outside_target`）。已 built 的会话 `override` 只在捕获下来的 Figure 上重放补丁并重
        导出，**不再执行用户脚本**（`worker.py` 的 override 分支 → `figsession.do_render`）；传空补丁 = 把这个会话里叠加的
        override 全部退回脚本原样。会话随后即被 `retire` 退役，所以这次重置不会留给前端一个与真实状态错位的热会话。
        数据指纹不随样式 override 变，`data_unchanged` 不受影响。某个 stem 重放失败 = 该 stem 的值为 None（显式缺基线，调用方记 unknown `no_baseline`），**不能静默丢掉**；全部失败时整体返回 None。"""
        out = {}
        for stem in ctx.registry.stems_of(script):
            try:
                man = worker.override(stem, [])["manifest"]
            except Exception:  # noqa: BLE001 —— 这个 stem 量不了：缺基线，不让提交因旁路失败
                out[stem] = None
                continue
            out[stem] = man if isinstance(man, dict) else None
        return out

    def before():
        worker = engine_pool.peek(script, str(ctx.path), run=run_selection())
        if worker is None or not worker.built:
            return None
        # 桥在持脚本锁核过基线之后、写入之前调这里：此刻磁盘上的脚本就是起跑基线。会话 build 时 worker 自报执行的源码
        # sha256（`last_build_source_sha256`）对不上 = 它是别的版本建出来的（用户刚编辑、watcher 还没作废，或启动采样
        # 与实际执行不一致），它的 manifest 不是「改前」的事实，按没有可用基线处理。
        try:
            disk = hashlib.sha256((ctx.path / script).read_bytes()).hexdigest()
        except OSError:
            return None
        if getattr(worker, "last_build_source_sha256", None) != disk:
            return None
        base = baseline_manifests(worker)
        return base if any(v is not None for v in base.values()) else None

    def retire():
        # 同步、确认式退役该脚本全部会话（`force=True`，确认不了抛 WorkerError）。尽力而为：监视器可能已先做过普通
        # invalidate（异步关闭），force 找不到键也算成功，after 仍可能被 workerd 按 by_hash 去重回尚未关闭的旧会话——
        # 所以正确性不靠它，靠 after 核会话执行的 source_sha256。
        engine_pool.invalidate(script, str(ctx.path), force=True)

    verified_run: dict = {}

    def after(expected_sha256):
        run = run_selection()
        verified_run["config_id"] = run.config_id if run is not None else None
        stems = ctx.registry.stems_of(script)
        worker = engine_enginesession.resolve(
            project_root=str(ctx.path),
            script=script,
            entry=entry,
            stem=stems[0] if stems else "",
            execution_profile=engine_enginesession.PROFILE_SAFE,
            **({"run": run} if run is not None else {}),
        )
        if not worker.built:  # 已 built 的会话不再发请求（多一次无意义）
            worker.ensure_built()
        got = getattr(worker, "last_build_source_sha256", None)
        if got != expected_sha256:
            raise engine_ai_figure_edit.StaleSession(
                f"session executed {got!r}, committed {expected_sha256!r}"
            )
        return manifests(worker)

    def check_before():
        """内置执行器 `check` 的数据指纹基线：已 build 的 safe 会话**落盘**的 manifest，纯读（不重放 override、不退役、不执行）。
        数据指纹不随用户叠的样式 override 变，所以落盘那份可直接当数据基线。会话缺失 / 不是磁盘这一版 → None（这项量不了）。"""
        worker = engine_pool.peek(script, str(ctx.path), run=run_selection())
        if worker is None or not worker.built:
            return None
        try:
            disk = hashlib.sha256((ctx.path / script).read_bytes()).hexdigest()
        except OSError:
            return None
        if getattr(worker, "last_build_source_sha256", None) != disk:
            return None
        return manifests(worker) or None

    return {
        "before": before,
        "retire": retire,
        "after": after,
        # 提交后验证实际用的那一份运行配置引用（`rc_…` 或 None=无参数）：改名要报给前端，只让同配置的运行时面板跟着换身份
        "run_config": lambda: verified_run.get("config_id"),
        # 内置执行器的 `check`（`ai_figure_edit.agent_check`）：候选在用户同一路由下的校验运行 + 数据指纹基线
        "runner": _convert_runner(
            ctx, script, with_manifests=True, entry=entry, selection=selection
        ),
        "dependency_plan": engine_convertdeps.ensure,
        "check_before": check_before,
    }


def project_status(ctx: "ProjectCtx | None") -> dict:
    if ctx is None:
        return {"open": False}
    p = ctx.path
    return {
        "open": True,
        "id": ctx.id,
        "figures_dir": str(p),
        "name": p.name,
        "exists": p.is_dir(),
        "writable": os.access(p, os.W_OK),
        "scripts": len(ctx.registry.all_scripts()),
        "settings": engine_config.project_settings(str(p)),
        "export_dir": str(project_export_dir(ctx)),
        "backup_dir": str(project_backup_dir(ctx)),
        # 本机真实的家目录：界面只在路径确实落在它下面时才把它缩成 `~`（不按 `/Users/x` 的形状猜）
        "home_dir": str(Path.home()),
        # 「另存为」把文档写到哪（审计 T04：另存时只需名字和位置）。
        # 「命名文档存在项目的 tavottofile/ 里」这条规则的出处只有
        # `project_layout_dir()`——界面自己拼一个 `<项目>/tavottofile` 就是把
        # 它抄成了第二份，而旧位置兼容、未打开项目退回数据目录这两条分支
        # 抄不过去。
        "document_dir": str(project_layout_dir(ctx)),
        # 自动保存是否把工作副本写进项目（ADR 0211 第二期；开关 `layoutdir.WRITER_ENABLED`，默认关）：前端据此才带 `project_write`
        "autosave_into_project": engine_layoutdir.writer_enabled(),
        # 教程项目的标记（ADR 0039）：它走的是与普通项目同一条打开路径，
        # 界面上「重新开始教程」「教程角标」只认这一个字段，不自己比路径。
        "tutorial": engine_tutorial.is_tutorial_path(p),
    }


@contextmanager
def _tutorial_operation(path: Path | None = None):
    # 复制 / 重置与读取注册表属于同一代；普通项目不拿这把锁。
    # reset 与 tutorial/open 内部还会调用 open_project，所以必须可重入。
    with (
        _TUTORIAL_LOCK
        if path is None or engine_tutorial.is_tutorial_path(path)
        else contextlib.nullcontext()
    ):
        yield


def open_project(path_str: str, make_default: bool = True) -> dict:
    """打开一个项目（已打开就直接复用），可选把它设为默认项目。

    多项目并存后这里**不再拆别的项目的台**：以前每次切换都
    stop_watcher + shutdown_all + interrupt_all，那会把另一个标签页正在用的
    渲染会话和 AI 任务一起打掉。worker 池自带 LRU 上限，内存不会失控。

    失败（目录不存在 / 注册表损坏）抛 RuntimeError，已打开的项目不受影响。
    """
    path = Path(path_str).expanduser().resolve()
    engine_nativesession.REGISTRY.reopen_project(str(path))  # 关过又打开:桌面拥有的运行可以再启动
    with _tutorial_operation(path):
        return _open_project(path, make_default)


def _open_project(path: Path, make_default: bool) -> dict:
    global DEFAULT_PROJECT
    if not path.is_dir():
        raise RuntimeError(f"目录不存在: {path}")
    pid = _project_id(path)

    with _PROJECT_LOCK:
        existing = PROJECTS.get(pid)
    if existing is not None:
        # 配置落盘失败时前端仍留在旧项目；成功后才发布后端的默认身份。
        engine_config.touch_recent(str(path))
        with _PROJECT_LOCK:
            if PROJECTS.get(pid) is not existing:
                raise RuntimeError("项目已关闭，请重新打开")
            if make_default:
                DEFAULT_PROJECT = pid
        return {**project_status(existing), "drafted": False, "conflicts": [], "reused": True}

    drafted, conflicts = False, []
    try:
        reg = engine_registry.open_registry(path)
    except FileNotFoundError:
        cfg, rep = engine_discover.build_draft(path)
        try:
            if not os.access(path, os.W_OK):
                raise PermissionError(errno.EACCES, "项目文件夹没有写入权限")
            engine_discover.write_config(path, cfg, static_discovery=True)
            reg = engine_registry.open_registry(path)
        except (OSError, engine_atomicio.AtomicWriteError) as exc:
            cause = exc if isinstance(exc, OSError) else exc.__cause__
            if not (isinstance(cause, OSError) and cause.errno in _READ_ONLY_ERRNOS):
                raise
            # 从没打开过、又没有写入权限的文件夹（共享盘 / 只读卷）：照样打开，静态扫描的草稿只留在内存里，
            # 一个字节都不写进去。前端据 `writable=false` 问一次要不要另存一份；另存出来的副本里注册表照常落盘
            reg = engine_registry.Registry()
            reg.load_data(cfg, source="<memory>")
        drafted, conflicts = True, sorted(rep["conflicts"])
    ctx = ProjectCtx(path, pid, reg)
    # 上次挪走项目时本机设置没迁完（ADR 0211 第一期 5 的待办标记）：再迁一次。不抛、幂等，没有标记就什么都不做
    engine_projectmigrate.retry_pending(path)
    # 刷新基线：现在的素材长什么样、注册表是哪一份。没有它，打开项目后的
    # 第一次刷新只能报「什么都没变」——而用户按刷新正是因为他刚在外面加了
    # 一张图（`engine/project_refresh.seed_state`）。
    engine_refresh.seed_state(ctx)
    engine_config.touch_recent(str(path))
    with _PROJECT_LOCK:
        existing = PROJECTS.get(pid)
        if existing is None:
            initializing, ready = _OPENING_PROJECTS.setdefault(pid, (ctx, threading.Event()))
        elif make_default or DEFAULT_PROJECT is None:
            DEFAULT_PROJECT = pid
    if existing is not None:
        return {**project_status(existing), "drafted": False, "conflicts": [], "reused": True}
    if initializing is not ctx:
        # 同一次首开的输家等赢家完成快照；不持全局锁，否则别的项目也会被慢盘挡住。
        ready.wait()
        with _PROJECT_LOCK:
            if PROJECTS.get(pid) is not initializing:
                raise RuntimeError("项目打开失败或已关闭，请重新打开")
            if make_default or DEFAULT_PROJECT is None:
                DEFAULT_PROJECT = pid
        return {**project_status(initializing), "drafted": False, "conflicts": [], "reused": True}
    try:
        try:
            engine_watch.start(ctx, sink=_watch_sink(ctx))
        except BaseException:
            # start 在注册 watcher 之后才起线程；线程启动失败也必须清掉半成品。
            engine_watch.stop(str(ctx.path))
            raise
        with _PROJECT_LOCK:
            PROJECTS[pid] = ctx
            if make_default or DEFAULT_PROJECT is None:
                DEFAULT_PROJECT = pid
            _OPENING_PROJECTS.pop(pid)
            ready.set()
    finally:
        with _PROJECT_LOCK:
            if _OPENING_PROJECTS.get(pid) == (ctx, ready):
                _OPENING_PROJECTS.pop(pid)
                ready.set()  # 失败也唤醒；不许清掉关闭后重新打开的另一代初始化。
    LOG.info(
        "项目已打开: %s（%d 个脚本%s）",
        path,
        len(reg.all_scripts()),
        engine_logsafe.known(
            "，注册表为静态扫描草稿" if drafted else "", ("，注册表为静态扫描草稿", "")
        ),
    )
    return {**project_status(ctx), "drafted": drafted, "conflicts": conflicts, "reused": False}


def close_project(pid: str, wait: bool = False) -> bool:
    """关闭一个项目：停它的 watcher、收它的 worker。别的项目一概不动。

    `wait=True` 用于进程即将退出的场合——关停跑在 daemon 线程里，父进程先走
    的话 worker 子进程会留在用户机器上。**必须在这里等**：等到 close_project
    返回时 worker 已经从池里摘走了，外层再调 shutdown_all(wait=True) 等的是
    一个空池子，等于没等（冒烟脚本的「残留 worker」断言当场抓到过）。
    """
    global DEFAULT_PROJECT
    with _PROJECT_LOCK:
        ctx = PROJECTS.pop(pid, None)
        if ctx is not None and DEFAULT_PROJECT == pid:
            DEFAULT_PROJECT = next(iter(PROJECTS), None)
        if ctx is not None:
            engine_watch.stop(str(ctx.path))
    if ctx is None:
        return False
    # 导入即扫描：取消在跑的扫描并忘掉它的账（只此一件——没有执行 / 安装归它所有）
    engine_projscan.SCANS.drop(pid)
    # 桌面拥有的 native 会话是 sidecar 自己起的进程：关项目 = 真终止（含进程组 / Job），不留孤儿占着环境
    # （终端拥有的不碰，ADR 0021 §8.1）。顺序是契约,且**先于**可能阻塞数秒的 `pool.shutdown_all`:
    # ① 标记项目已关闭（此后 `reserve` / `begin_start` 当场拒绝）→ ② 取消这个项目的准备（执行线程在 spawn 之前也会收工）
    # → ③ 结束已登记的会话与在途启动。关闭之前还没走到登记的准备线程因此再也起不了进程
    engine_nativesession.REGISTRY.mark_project_closed(str(ctx.path))
    engine_preparation.SERVICE.cancel_project(pid)
    engine_nativesession.REGISTRY.close_project(str(ctx.path))
    engine_pool.shutdown_all(str(ctx.path), wait=wait)
    LOG.info("项目已关闭: %s", ctx.path)
    return True


def default_project_path() -> Path | None:
    ctx = PROJECTS.get(DEFAULT_PROJECT or "")
    return ctx.path if ctx else None


def reset_projects(wait: bool = False) -> None:
    """关掉所有项目（进程收尾 / 测试隔离）：watcher 与 worker 一起收。

    `wait=True` 用于进程即将退出的场合——关停线程是 daemon，父进程先走的话
    worker 子进程会留在用户机器上。
    """
    global DEFAULT_PROJECT
    with _PROJECT_LOCK:
        ids = list(PROJECTS)
        DEFAULT_PROJECT = None
    for pid in ids:
        close_project(pid, wait=wait)
    _wait_svg_reclaim()
    with _SVG_RECLAIM_BACKOFF_LOCK:
        _SVG_RECLAIM_BACKOFF.clear()
        _SVG_RECLAIM_THREADS.clear()
    # native 会话：**只放手，不杀**（ADR 0021 §8.1）。用户的脚本是他自己的
    # 进程，关掉 Tavotto 不该把它一起带走——runner 看到控制通道 EOF 会先把
    # Figure 恢复成脚本原样，再放开屏障让脚本跑完。这就是「关掉 App 默认
    # detach and continue」。
    engine_nativesession.REGISTRY.shutdown_all()
    if wait:
        engine_pool.shutdown_all(wait=True)  # 兜底：不属于任何项目的残留
        # 候选后端的 render child 是应用运行时的一部分（ADR 0066）：关应用时一并收掉并 reap；
        # 没起过就是 no-op（纯标准库模块，import 不拉起任何候选包）
        from .rendercore import renderhost as rc_renderhost

        rc_renderhost.shutdown_shared()


def _refresh_sink(ctx: "ProjectCtx") -> engine_refresh.RefreshSink:
    """统一刷新服务的副作用出口：发 SSE。

    引擎侧不知道 SSE 长什么样，也不知道事件里要带哪个 pj——那是 app 层的事。
    注入而不是 import 回来，是为了让 `engine/project_refresh.py` 保持
    "能被 Flask 父进程安全 import 的纯标准库模块"。
    """
    return engine_refresh.RefreshSink(publish=sse_publish)


_PROJECT_ERROR_LOCK = threading.Lock()
_PROJECT_ERROR_SEQ = 0


def _publish_project_error(payload: dict) -> None:
    """`project.error`（失败与 `recovered` 两种）的唯一发布口：给每条一个单调递增的 `seq`，**分配与发布在同一把锁内**——
    watcher 线程与手动刷新线程并发时，事件流里的先后与 seq 的先后一致；前端凭 seq 丢掉比已见过的更旧的，
    恢复提示不会被迟到的旧错误顶回去。"""
    global _PROJECT_ERROR_SEQ
    with _PROJECT_ERROR_LOCK:
        _PROJECT_ERROR_SEQ += 1
        sse_publish("project.error", {**payload, "seq": _PROJECT_ERROR_SEQ})


def _watch_sink(ctx: "ProjectCtx") -> engine_watch.WatchSink:
    """项目 watcher 的三个出口。

    **watcher 只调 `refresh_project()`**，不自己 merge、不自己发
    `registry.changed` / `assets.changed`（ADR 0025 的唯一编排）。它自己发的
    只有两样：已登记脚本内容变了（`panel.file_changed`，那是"重渲染这张图"
    的信号，不是派生数据变化），以及后台刷新失败时的项目级错误。
    """
    return engine_watch.WatchSink(
        refresh=lambda paths: refresh_project(ctx, reason="watcher", changed_paths=paths),
        script_changed=_script_change_handler(ctx),
        error=lambda code, params: _publish_project_error(
            {"pj": ctx.id, "reason": "watcher", "code": code, "params": params}
        ),
    )


#: 上一次统一刷新以失败收场的项目 id（成功时报一次 `recovered` 并移出）
_REFRESH_FAILED: set[str] = set()


def refresh_project(
    ctx: "ProjectCtx",
    *,
    reason: str,
    allow_static_merge: bool = True,
    changed_paths: list[str] | None = None,
    publish: bool = True,
) -> dict:
    """**app 层唯一的刷新入口**（手动刷新 / scan / probe / 手工登记 / 以后的
    watcher / Codex / AI 都走这里）。

    改造前这条链路在本文件里有三份：各自 reload、各自 `start_watcher`、各自
    发一条措辞不同的 `registry.changed`，而"哪些 worker 该作废"根本没人管。
    真正的编排在 `engine/project_refresh.refresh_project_index()`，这里只负责
    把 app 层的两个出口接上去——**别在别处再写第二条**（Prompt 05 的项目
    watcher 也调这个函数，不许自己 merge、自己发事件）。
    """
    try:
        result = engine_refresh.refresh_project_index(
            ctx,
            reason=reason,
            changed_paths=changed_paths,
            allow_static_merge=allow_static_merge,
            publish=publish,
            sink=_refresh_sink(ctx),
        )
    except engine_refresh.RefreshError:
        _REFRESH_FAILED.add(ctx.id)
        raise
    # 「恢复了」只在这一处报：上一次刷新（不论谁触发的）失败过、这一次成功了——哪怕没有语义差异、
    # `registry.changed` 一条都不发。同一个事件名带 `recovered`，前端据此撤掉那条常驻错误；没有新增事件名
    if ctx.id in _REFRESH_FAILED and publish:
        _REFRESH_FAILED.discard(ctx.id)
        _publish_project_error(
            {"pj": ctx.id, "reason": reason, "code": "", "params": {}, "recovered": True}
        )
    # 遥测挂在**成功边界**上，且只在这一处：四条刷新路径（手动 / watcher /
    # Codex / AI）都经过这里。失败抛出去了就没有这一句——失败不是完成。
    _capture_refresh_completed(result)
    return result


def _refresh_changed_bucket(result: dict) -> str:
    """脚本 + 素材变化条数的分桶。桶名是闭集，条数本身不发。"""
    reg, assets = result["registry"], result["assets"]
    n = sum(len(reg[k]) for k in ("added_scripts", "removed_scripts", "changed_scripts")) + sum(
        len(assets[k]) for k in ("added", "removed", "changed")
    )
    if n == 0:
        return "none"
    if n == 1:
        return "one"
    return "few" if n <= 5 else "many"


def _capture_refresh_completed(result: dict) -> None:
    """`project_refresh_completed`：只收四个用户可见的来由（watcher / manual /
    codex / ai），其余（probe / 手工登记 / 打开项目）是别的动作的副产物，不记。

    **这里不再自己比一遍白名单**：`EVENTS` 表里 `source` 的枚举就是那四个值，
    `capture()` 对表外的值当场丢弃——同一条保证写两遍，变异任何一遍都杀不死
    （反证 M6 存活的成因），删掉重复的那份，让表成为唯一权威。
    """
    engine_telemetry.capture(
        "project_refresh_completed",
        {"source": result.get("reason"), "changed_bucket": _refresh_changed_bucket(result)},
    )


def project_store_dir(ctx: "ProjectCtx | None" = None) -> Path | None:
    """项目文件夹内的 `tavottofile/`：与该项目相关的 Tavotto 文件统一收纳处
    ——命名画布布局直接放里面，导出在 `export/`，布局版本历史在 `versions/`。
    用户在自己的项目目录里就能看到、随项目一起备份/同步/迁移。
    未打开项目时返回 None（调用方各自退回数据目录）。"""
    ctx = ctx if ctx is not None else _request_ctx()
    return None if ctx is None else engine_config.project_store_dir(ctx.path)


def project_export_dir(ctx: "ProjectCtx | None" = None) -> Path:
    """项目的导出目录（项目设置可覆盖）。

    规则本身在 `engine/config.project_export_dir()`——**Codex 插件的 MCP server
    也导出成图**，两条入口各写一份的话，用户会在两个地方找同一张图。
    这里只负责把请求上下文翻译成项目路径。"""
    ctx = ctx if ctx is not None else _request_ctx()
    return engine_config.project_export_dir(None if ctx is None else ctx.path, fallback=EXPORT_DIR)


def project_backup_dir(ctx: "ProjectCtx | None" = None) -> Path:
    """「写回原始文件」的备份根目录（项目设置可覆盖）。"""
    default = CACHE_DIR / "original_backups"
    ctx = ctx if ctx is not None else _request_ctx()
    if ctx is None:
        return default
    d = engine_config.project_settings(str(ctx.path)).get("backup_dir")
    return Path(d).expanduser() if d else default


#: `/api/diagnostics` 的探测预算（#512）。两项探测彼此独立、**并行**跑，
#: 于是接口的最坏耗时是两者取大，而不是 30 s + 10 s × Agent 数 × 候选数：
#:   * matplotlib：用 worker 解释器 `import matplotlib` 那个子进程的超时；
#:   * AI CLI：`engine_ai.capabilities()` 整体的等待上限——它内部逐个候选跑
#:     `--version`（各 `ai_agents.VERSION_TIMEOUT_S`）再加就绪检查，总数随机器
#:     上的候选个数变，所以这里在外面给一个总预算；到点就报「探测超时」，
#:     探测线程继续跑完并写进 capabilities 的缓存，下一次打开诊断直接命中。
#: `scripts/smoke_app.py` 的 `DIAGNOSTICS_TIMEOUT_S` 按这两项推出来，
#: 改这里就要过 `tests/test_diagnostics_budget.py` 的对拍。
DIAG_MATPLOTLIB_TIMEOUT_S = 30
DIAG_AI_PROBE_BUDGET_S = 30
DIAG_PROBE_WORST_CASE_S = max(DIAG_MATPLOTLIB_TIMEOUT_S, DIAG_AI_PROBE_BUDGET_S)


class _DiagCapsProbe(threading.Thread):
    """在后台跑一次 `engine_ai.capabilities()`，结论留在线程对象上。"""

    def __init__(self) -> None:
        super().__init__(daemon=True, name="mm-diag-caps")
        # 起跑时的能力代数：设置改过（invalidate / refresh）之后这次探测读的是旧快照，
        # 下一次诊断不许再跟上它
        self.generation = engine_ai.capabilities_generation()
        self.result: dict | None = None
        self.error: BaseException | None = None

    def run(self) -> None:
        try:
            self.result = engine_ai.capabilities()
        except BaseException as exc:  # noqa: BLE001 — 交回请求线程原样抛
            self.error = exc


_DIAG_CAPS_LOCK = threading.Lock()
_DIAG_CAPS_INFLIGHT: list[_DiagCapsProbe] = []


def _diag_capabilities_start() -> _DiagCapsProbe:
    """起（或复用还在跑的那个）AI 能力探测线程。

    上一次诊断超时留下的探测还没跑完时直接跟上它，不再并发起第二份
    ——用户连点「重新诊断」不该在一台慢机器上叠出一串 `--version` 子进程。"""
    with _DIAG_CAPS_LOCK:
        if (
            _DIAG_CAPS_INFLIGHT
            and _DIAG_CAPS_INFLIGHT[0].is_alive()
            and _DIAG_CAPS_INFLIGHT[0].generation == engine_ai.capabilities_generation()
        ):
            return _DIAG_CAPS_INFLIGHT[0]
        job = _DiagCapsProbe()
        _DIAG_CAPS_INFLIGHT[:] = [job]
        job.start()
        return job


@app.get("/api/diagnostics")
def api_diagnostics():
    """首次运行 / 排障诊断：worker Python、matplotlib、AI CLI、项目权限、
    注册表冲突。全部实测，不猜。"""
    import subprocess as sp

    checks: list[dict] = []
    # AI CLI 探测先在后台起跑，与下面的 matplotlib 探测并行（预算见上）。
    # 截止时刻从两项探测**同时起跑**那一刻算：matplotlib 那边用掉的时间要从
    # AI 的等待里扣掉，否则最坏会是两份预算相加而不是两者取大。
    caps_deadline = time.monotonic() + DIAG_AI_PROBE_BUDGET_S
    caps_job = _diag_capabilities_start()

    try:
        py = engine_pool.find_worker_python()
        src = engine_pool.source_of(py)
        bundled = src == engine_pool.SOURCE_BUNDLED
        try:
            # 只读探测：`-B` 不往解释器的安装目录写 .pyc，env 与 worker 起它时同一份判据
            # （`runtime.probe_args` / `probe_env`）
            out = sp.run(
                [
                    py,
                    *engine_runtime.probe_args(bundled=bundled),
                    "-c",
                    "import matplotlib; print(matplotlib.__version__)",
                ],
                capture_output=True,
                text=True,
                # 显式 UTF-8：text=True 默认跟随系统区域编码（cp936），
                # 解释器路径带中文时一解码就炸。creationflags 见
                # engine/runtime.py——GUI 子系统进程不该弹控制台黑框。
                encoding="utf-8",
                errors="replace",
                timeout=DIAG_MATPLOTLIB_TIMEOUT_S,
                stdin=sp.DEVNULL,
                env=engine_runtime.probe_env(py, bundled=bundled),
                creationflags=engine_runtime.CREATE_NO_WINDOW,
            )
            mpl = out.stdout.strip() or None
        except (OSError, sp.TimeoutExpired):
            mpl = None
        checks.append(
            {
                "id": "worker_python",
                "ok": True,
                "label": "渲染引擎 Python",
                "detail": f"{py}（{engine_pool.SOURCE_LABELS.get(src, src)}）",
            }
        )
        checks.append(
            {
                "id": "matplotlib",
                "ok": mpl is not None,
                "label": "matplotlib",
                "detail": mpl or "无法导入（渲染将不可用）",
            }
        )
    except engine_pool.WorkerError as exc:
        checks.append(
            {"id": "worker_python", "ok": False, "label": "渲染引擎 Python", "detail": str(exc)}
        )

    rt = engine_runtime.status()
    # 只在「本该有」或「确实有一套好的」时才报这一项。开发机上放着一份交叉
    # 构建出来的 Windows runtime（在 macOS 上当然跑不起来）不该被算成故障。
    if rt["valid"] or engine_runtime.ships_bundled_runtime():
        info = rt.get("manifest") or {}
        pkgs = info.get("packages") or {}
        checks.append(
            {
                "id": "bundled_runtime",
                "ok": rt["valid"],
                "label": "内置渲染环境",
                "detail": (
                    f"Python {(info.get('python') or {}).get('version')} + {len(pkgs)} 个包"
                    if rt["valid"]
                    else rt.get("error") or "缺失"
                ),
            }
        )

    caps_job.join(max(0.0, caps_deadline - time.monotonic()))
    if caps_job.is_alive():
        checks.append(
            {
                "id": "cli_probe",
                "ok": False,
                "label": "AI CLI",
                "detail": f"探测未在 {DIAG_AI_PROBE_BUDGET_S} 秒内完成（仍在后台进行，稍后重新诊断）",
            }
        )
    elif caps_job.error is not None:
        raise caps_job.error
    else:
        for entry in caps_job.result["agents"]:
            checks.append(
                {
                    "id": f"cli_{entry['id']}",
                    "ok": entry["installed"],
                    "label": f"{entry['display_name']} CLI",
                    "detail": entry["version"] or "未安装（改图助手对应选项不可用）",
                }
            )

    ctx = _request_ctx()
    if ctx is not None:
        root = ctx.path
        checks.append(
            {
                "id": "project_readable",
                "ok": root.is_dir(),
                "label": "项目目录可读",
                "detail": str(root),
            }
        )
        checks.append(
            {
                "id": "project_writable",
                "ok": os.access(root, os.W_OK),
                "label": "项目目录可写（写回原始文件需要）",
                "detail": str(root),
            }
        )
        try:
            _cfg, rep = engine_discover.build_draft(root)
            n = len(rep.get("conflicts") or [])
            checks.append(
                {
                    "id": "registry_conflicts",
                    "ok": n == 0,
                    "label": "注册表 stem 归属",
                    "detail": "无冲突"
                    if n == 0
                    else f"{n} 个 stem 归属冲突: {', '.join(sorted(rep['conflicts']))}",
                }
            )
        except Exception as exc:  # noqa: BLE001 — 诊断本身不能炸
            checks.append(
                {
                    "id": "registry_conflicts",
                    "ok": False,
                    "label": "注册表 stem 归属",
                    "detail": str(exc),
                }
            )
    else:
        checks.append(
            {"id": "project_open", "ok": False, "label": "项目", "detail": "尚未打开项目"}
        )

    resp = jsonify({"checks": checks})
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/api/diagnostics/bundle")
def api_diagnostics_bundle():
    """一键诊断包（zip）。密钥与个人路径已脱敏，见 engine/diagnostics.py。

    剩下那些没法提前覆盖的 bug，来回问十次才能定位一次；有了这个包，
    用户点一下发过来就够了。

    **GET 保持原样**（ADR 0016 §8 的兼容承诺）：出的包 schema 是 2，但
    `contains_frontend_state: false`——它拿不到前端状态，前端状态只活在
    浏览器内存里，得由前端在 POST 里现交上来。
    """
    return _diagnostics_bundle_response()


@app.post("/api/diagnostics/bundle")
def api_diagnostics_bundle_post():
    """带前端状态与交互轨迹的诊断包（ADR 0016）。

    请求体 `{frontend_state, interaction_trace}` 是前端在用户点「导出诊断包」
    那一刻现采的，**只存在于内存里**——Tavotto 不把交互轨迹写磁盘、不自动
    上传，它只在这一刻、因为用户按了那个按钮，才进一个 zip。

    前端已经按字段 allowlist 脱敏过一遍，这里**再校验一遍**
    （`engine/diagnostics_frontend`）。理由与 `/api/telemetry/event` 一致：
    这个端点接受的是请求体，而「结构性防线」的意思就是「就算调用方把整条
    路径塞进来也走不出这一步」。

    **任何形式的坏载荷都不该让用户拿不到诊断包**：超限、畸形 JSON、类型不对
    一律退化成「不带前端那两个文件的包」，并在 manifest 里记 truncated。
    用户是来排障的，不是来看 400 的。
    """
    frontend, dropped = _read_frontend_payload()
    return _diagnostics_bundle_response(frontend=frontend, frontend_dropped=dropped)


@app.get("/api/diagnostics/task")
def api_diagnostics_task():
    """某一次失败尝试的诊断（T04）：`?kind=export|preparation|script_run&ref=<作业/尝试 id>`。

    **只读一份终局时冻结的快照**，不采集、不探测：没有解释器体检、没有安装、没有联网、不重跑脚本，也不拿
    此刻的环境冒充当时的环境（`engine/taskdiag.py`）。不带 `ref` = 本项目这一类里最近一次失败。
    记录按项目认领：别的项目的 id、已被清理的 id、从未有过的 id 都回 404 + `available:false`，其中
    「过期」只有本项目自己记过的才说得出，别的项目的 id 一律读作「没有」。
    """
    ctx = _request_ctx()
    pid = getattr(ctx, "id", None)
    kind = request.args.get("kind") or None
    ref = request.args.get("ref") or None
    if kind is not None and kind not in engine_taskdiag.KINDS:
        return jsonify({"error": "kind 不认识", "code": "bad_request"}), 400
    store = engine_taskdiag.STORE
    reason = engine_taskdiag.REASON_NOT_FOUND
    entry = None
    if pid is not None:
        if ref is None:
            entry = store.latest_failure(pid, kind)
        elif kind is not None:
            found = store.get(pid, kind, ref)
            entry, reason = found.entry, found.reason or reason
    if entry is None:
        resp = jsonify(engine_taskdiag.unavailable(reason, kind=kind))
        resp.status_code = 404
    else:
        resp = jsonify(engine_taskdiag.document(store, entry))
        resp.headers["Content-Disposition"] = (
            f'attachment; filename="tavotto-task-diagnostic-{time.strftime("%Y%m%d-%H%M%S")}.json"'
        )
    resp.headers["Cache-Control"] = "no-store"
    return resp


#: 执行追踪的读取（ADR 0151 PR3）：`?kind=<operation_kind>&ref=<任务引用>` 或 `?id=<trace_id>`。
#: 只读、零执行；按**当前项目**认领——AI 会话按项目根、其余按项目 id 记 scope，两把键都是本项目的。
@app.get("/api/exec-trace")
def api_exec_trace():
    """一次任务的执行追踪快照（Waterfall 的权威数据；SSE 会丢，界面断线后以这里为准）。

    找不到（从没记过 / 已过期 / 别的项目的 / 追踪被关掉）一律 404 + `available:false`，原因只分 `disabled` 与
    `not_found`——猜 id 读不到别的项目的东西，也看不出它存不存在。
    """
    ctx = _request_ctx()
    if not engine_exectrace.enabled():
        resp = jsonify({"available": False, "reason": "disabled"})
        resp.status_code = 404
        resp.headers["Cache-Control"] = "no-store"
        return resp
    kind = request.args.get("kind") or None
    ref = request.args.get("ref") or None
    trace_id = request.args.get("id") or None
    if (kind is not None and kind not in engine_exectrace.OPERATION_KINDS) or not (
        trace_id or (kind and ref)
    ):
        return jsonify({"error": "kind / ref 或 id 不对", "code": "bad_request"}), 400
    scopes = _exec_trace_scopes(ctx)
    snap = None
    if trace_id:
        for scope in scopes:
            snap = engine_exectrace.RECORDER.get(trace_id, scope=scope)
            if snap is not None:
                break
    else:
        snap = engine_exectrace.RECORDER.find(kind, ref, scopes=scopes)
    if snap is None:
        resp = jsonify({"available": False, "reason": "not_found"})
        resp.status_code = 404
    else:
        resp = jsonify({"available": True, "trace": snap})
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _exec_trace_scopes(ctx) -> list[str]:
    """当前项目的两把执行追踪 scope 键（AI 会话按项目根、其余按项目 id）；没有项目上下文 = 空（什么都读不到）。"""
    scopes = []
    if ctx is not None:
        scopes.append(engine_exectrace.scope_for(getattr(ctx, "id", None)))
        root = getattr(ctx, "path", None)
        if root is not None:
            scopes.append(engine_exectrace.scope_for(str(Path(root).resolve())))
    return [s for s in scopes if s]


def _exec_trace_bundle_section(ctx) -> dict | None:
    """诊断包的 `exec-traces.json`：只读、零执行；追踪关闭 / 没有项目 / 读失败都只是「不放这个文件」。"""
    if not engine_exectrace.enabled():
        return None
    try:
        scopes = _exec_trace_scopes(ctx)
        if not scopes:
            return None
        recent = engine_exectrace.RECORDER.recent(
            scopes=scopes, limit=engine_exectrace_diag.BUNDLE_TRACES + 1
        )
        return engine_exectrace_diag.bundle_section(recent)
    except Exception:  # noqa: BLE001 —— 诊断包照出，少这一节
        LOG.debug("执行追踪进诊断包失败", exc_info=True)
        return None


@app.get("/api/exec-trace/diagnostic")
def api_exec_trace_diagnostic():
    """用户主动导出一次任务的执行追踪诊断（下载 JSON，不上传）：独立白名单投影 + 归因摘要 + 不完整说明。

    与 `/api/exec-trace` 同一套认领：`?kind=&ref=` 或 `?id=`，只在当前项目里找，找不到一律 404。"""
    ctx = _request_ctx()
    kind = request.args.get("kind") or None
    ref = request.args.get("ref") or None
    trace_id = request.args.get("id") or None
    if (kind is not None and kind not in engine_exectrace.OPERATION_KINDS) or not (
        trace_id or (kind and ref)
    ):
        return jsonify({"error": "kind / ref 或 id 不对", "code": "bad_request"}), 400
    snap = None
    if engine_exectrace.enabled():
        scopes = _exec_trace_scopes(ctx)
        if trace_id:
            snap = next(
                (
                    found
                    for found in (engine_exectrace.RECORDER.get(trace_id, scope=s) for s in scopes)
                    if found is not None
                ),
                None,
            )
        else:
            snap = engine_exectrace.RECORDER.find(kind, ref, scopes=scopes)
    doc = engine_exectrace_diag.document(snap) if snap is not None else None
    if doc is None:
        resp = jsonify({"available": False, "reason": "not_found"})
        resp.status_code = 404
    else:
        resp = jsonify(doc)
        resp.headers["Content-Disposition"] = (
            f'attachment; filename="tavotto-exec-trace-{time.strftime("%Y%m%d-%H%M%S")}.json"'
        )
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _read_body_capped(limit: int) -> bytes:
    """从请求流**最多读 `limit + 1` 字节**——收请求体的端点共用这一份有界读取。

    **上限卡在读取本身，不卡 `Content-Length`**：chunked transfer encoding 的请求根本
    没有那个头，`request.content_length` 是 None；`get_data()` / `get_json()` 会把任意大
    的 body 先整份缓冲再交出来，出了错的客户端就能把内存吃满。调用方拿到的字节数
    `> limit` 就是「超了」的判据，无论有没有 Content-Length 都成立。

    循环读到够数或 EOF：流的一次 `read(n)` 可以少给（分块到达的 chunked 输入），
    只读一次的话「超了」会被判成「没超」、截断的数据会被当成完整的收下。
    """
    want = limit + 1
    chunks: list[bytes] = []
    got = 0
    while got < want:
        chunk = request.stream.read(want - got)
        if not chunk:
            break
        chunks.append(chunk)
        got += len(chunk)
    return b"".join(chunks)


def _read_frontend_payload(
    limit: int = engine_diagnostics_frontend.MAX_REQUEST_BYTES,
) -> tuple[dict | None, bool]:
    """请求体 → (载荷, 是不是被整份丢掉了)。**不抛异常**。

    **上限卡在读取本身，不卡 `Content-Length`**：chunked transfer encoding 的
    请求根本没有那个头，`request.content_length` 是 None，按 0 处理就等于把
    512 KB 的硬上限让开了——`get_json()` 会把任意大的 body 先缓冲再解析。
    所以这里自己按上限 +1 读流：多出来的那一个字节就是「超了」的判据，
    而且无论有没有 Content-Length 都成立。
    """
    try:
        raw = _read_body_capped(limit)
    except Exception:  # noqa: BLE001 — 读流失败不该 500
        return None, False
    if not raw:
        return None, False
    if len(raw) > limit:
        # 超限时**不解析**：前端环最多 240 条，走到这儿说明载荷不是我们发的，
        # 或者出了别的问题——不该为了它把整个请求的内存吃满
        app.logger.warning("诊断载荷超出上限（>%d 字节），本次只出环境诊断包", limit)
        return None, True
    try:
        body = json.loads(raw.decode("utf-8", errors="replace"))
    except ValueError:  # 畸形 JSON：退化，不是 400
        return None, True
    if not isinstance(body, dict):
        return None, True
    return body, False


@app.get("/api/perf/system")
def api_perf_system():
    """性能探针的机器事实（ADR 0075）：机型 / CPU / 内存 / 电源 / 降频 / Rosetta。

    只回硬件与电源状态，不回主机名、用户名、路径。报告由前端组装、用户自己
    保存；这个端点本身不写盘、不上传。
    """
    resp = jsonify(engine_perfprobe.system_facts())
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.post("/api/perf/report")
def api_perf_report():
    """保存一份性能探针报告（ADR 0075），回 ``{dir, name}`` 供桌面壳在访达里显示。

    桌面壳的 WKWebView 会取消 ``<a download>``，所以报告不能走浏览器下载。
    文件名由后端生成；请求体只校验形状（schema 字面量 + 片段列表 + 大小上限），
    不参与拼路径。不上传、不进遥测。
    """
    # 上限卡在读取本身（chunked 请求没有 Content-Length，见 `_read_body_capped`）：
    # 多读一个字节就是「超了」的判据
    raw = _read_body_capped(engine_perfprobe.MAX_REPORT_BYTES)
    try:
        dest = engine_perfprobe.save_report(raw)
    except engine_perfprobe.ReportRejected as exc:
        return jsonify(
            {
                "error": f"不是性能探针报告（{exc}）",
                "code": "perf_report_rejected",
                "params": {"reason": str(exc)},
            }
        ), 400
    except OSError:
        app.logger.exception("性能报告写入失败")
        return jsonify({"error": "性能报告写入失败", "code": "perf_report_write_failed"}), 500
    return jsonify({"dir": str(dest.parent), "name": dest.name})


@app.get("/api/diagnostics/summary")
def api_diagnostics_summary():
    """给「复制诊断」用的**纯文本**报告（已脱敏）。

    与诊断包同一份 `build_report()`——不是第二份诊断实现，只是换了个交付形态：
    用户在设置里点「复制」，贴进 issue 或群聊。所以它经过与 zip 同一道脱敏
    （密钥 / 个人路径 / 假名标识），界面先把文本摆出来让用户看过再复制。
    """
    status = _diagnostics_project_status()
    report = engine_diagnostics.build_report(project=status, port=request.host.rsplit(":", 1)[-1])
    resp = jsonify({"text": engine_diagnostics.render_text(report), "report": report})
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _diagnostics_project_status() -> dict:
    """诊断报告里的 project 段（诊断包与文本摘要共用这一份）。"""
    ctx = _request_ctx()
    status = project_status(ctx)
    if ctx is not None:
        # 「为什么用了这个 Python」必须能在诊断包里读出来（ADR 0018 §诊断）：
        # 是自动接手还是用户挑的、因为缺哪个包、那个环境的版本是多少。
        # **这里不体检**——事实在切换当时就存下来了。
        st = engine_projectenv.state(str(ctx.path))
        try:
            # **按真正生效的那条判**，不是「记住过就算数」：用户在设置里显式
            # 指了别的解释器时，项目记住的那条并不生效，诊断包写成 project_venv
            # 就是在骗人。这一步与报告里既有的 `find_worker_python()` 同档
            # 开销（都可能探测一次），不额外拖慢什么。
            effective = engine_pool.resolve_worker_python(str(ctx.path), discover=False)[1]
        except engine_pool.WorkerError:
            effective = ""
        status["environment_resolution"] = {
            "source": effective,
            "automatic": st.get("automatic", False),
            "trigger": st.get("trigger", ""),
            "module": st.get("module", ""),
            "python_version": st.get("python_version", ""),
            "matplotlib_version": st.get("matplotlib_version", ""),
            "support": st.get("support", ""),
            # 项目内的解释器只出**项目相对**路径：用户主目录名不该无谓地
            # 进诊断包，而相对路径已经足够定位问题。
            "executable": st.get("python_relative", ""),
        }
        # 受控依赖修复的账（ADR 0019 §诊断）：修过几轮、受管环境里装了什么。
        # **不含** index 地址、pip 配置、绝对路径——那三样是这一族功能里
        # 最容易顺手泄漏凭据的地方。
        status["dependency_repair"] = engine_deprepair.diagnostics_state(str(ctx.path))
        # 最近几次缺依赖的现场（缺哪个包、当时谁在渲染、体检过哪些系统解释器、修复目标可不可用）。
        # 这里交原值，换形与脱敏在 `diagnostics._project_section`（bundle schema 4）。
        status["missing_dependencies"] = engine_deprepair.recent_missing_dependencies(str(ctx.path))
        # 脚本拉起外部命令却找不到可执行文件（bundle schema 15）：交原值，换形与脱敏在 `diagnostics._project_section`
        status["missing_commands"] = engine_deprepair.recent_missing_commands(str(ctx.path))
        status["managed_environment_jobs"] = engine_envdiag.recent(ctx.path)
        # 最近几次脚本运行 / 准备的结果分类（成功 / 失败 / 取消 + 稳定错误码计数）：试运行与准备把失败接在自己里面
        # （200 + `error` / 会话终局），不进 recent_errors，这里补上「失败过、什么类别」（bundle schema 6）。
        status["recent_runs"] = engine_taskdiag.run_summary(engine_taskdiag.STORE, ctx.id)
    return status


def _diagnostics_convert_attempts(
    figures_dir: str | None,
) -> "list[engine_diagdetail.ConvertAttempt]":
    """本项目最近的「生成可编辑版本」任务（附带源码用）：原脚本可能是 R / MATLAB，不在 `taskdiag` 里。
    与 `attempted_scripts` 同一保留期（`taskdiag.RETENTION_S`）。读不到就当没有，不拖垮备包。"""
    if not figures_dir:
        return []
    try:
        rows = engine_ai_convert.recent_attempts(
            str(Path(figures_dir).resolve()), engine_taskdiag.RETENTION_S
        )
    except Exception:  # noqa: BLE001 —— 历史库 / 候选目录读不出来只让这一路少一块
        LOG.warning("诊断包: 读转换任务记录失败", exc_info=True)
        return []
    return [
        engine_diagdetail.ConvertAttempt(r["sid"], r["script"], r["failed"], r["candidate"])
        for r in rows
    ]


def _build_diagnostics_bundle(
    frontend: dict | None = None,
    frontend_dropped: bool = False,
    detail: "engine_diagdetail.DetailRequest | None" = None,
) -> bytes:
    """诊断包字节。导出到本地走 `detail=None`（严格脱敏的老包）；「发送问题反馈」的 prepare 传 `detail`，
    多出扁平的 `detail-…` / `optional-…` 条目（`engine/diagdetail.py`），其余部分共用这一处。"""
    status = _diagnostics_project_status()
    ctx = _request_ctx()
    pid = getattr(ctx, "id", None)
    common = dict(
        project=status,
        port=request.host.rsplit(":", 1)[-1],
        frontend=frontend,
        frontend_dropped=frontend_dropped,
        # 本项目最近几次任务的冻结快照（失败在前）；只读登记表，不采集（T04）
        task_snapshots=engine_taskdiag.bundle_section(engine_taskdiag.STORE, pid) if pid else None,
        # 本项目最近几次任务的执行追踪（失败在前），出门前经独立的白名单投影（ADR 0151 PR4，bundle schema 9）
        exec_traces=_exec_trace_bundle_section(ctx),
    )
    if detail is None:
        return engine_diagnostics.build_bundle(**common)
    src = engine_diagdetail.Sources(
        project=status,
        scripts=ctx.registry.all_scripts() if ctx is not None else [],
        attempted=engine_taskdiag.STORE.attempted_scripts(pid) if pid else [],
        converts=_diagnostics_convert_attempts((status or {}).get("figures_dir")),
        baked=load_baked(ctx) if ctx is not None else None,
        task_section=(
            engine_taskdiag.bundle_section(engine_taskdiag.STORE, pid, limit=24) if pid else None
        ),
        frontend=detail.frontend,
        registry=ctx.registry if ctx is not None else None,
        fix_journey=engine_prepsession.SESSIONS.fix_journeys(pid) if pid else None,
        fix_sessions=engine_fixsession.SESSIONS.diagnostics_for(pid) if pid else None,
        fix_memory=_fix_memory_entries(),
        fix_audit=engine_fixsession.audit_tail(engine_fixsession.SESSIONS.ids_for(pid))
        if pid
        else None,
        # 已收脚本运行时从项目外加载过的本地模块（持久记录，收集时在 diagdetail 里重新校验）
        external_lookup=(
            (
                lambda rel, fd=(status or {}).get("figures_dir"): engine_diagexternal.modules_for(
                    fd, rel
                )
            )
            if (status or {}).get("figures_dir")
            else None
        ),
    )
    items = engine_diagdetail.collect(src, detail.options)
    # report.json 只算一次：超限时 `fit` 会按优先级截断重建几次 ZIP，不该每次都重新探测渲染环境
    report = engine_diagnostics.build_report(status, common["port"])

    def build(kept: list, truncated: list) -> bytes:
        # 声明从**最终保留下来的条目**推导：附件被 `fit` 整类丢掉了，就是没附上（options 为 false，`truncated` 里有它）
        payload = engine_diagnostics.DetailPayload(
            engine_diagdetail.entries(kept), engine_diagdetail.options_of(kept), truncated
        )
        built = engine_diagnostics.build_bundle(**common, detail=payload, report=report)
        # 服务端拒收压缩比 > 200 的条目：改存的增量也要算进 `fit` 的体积里
        return engine_diagdetail.ratio_safe(built)

    data, _kept, _truncated = engine_diagdetail.fit(
        items, build, engine_diagsend.MAX_BYTES - engine_diagdetail.FIT_SLACK
    )
    return data


def _diagnostics_bundle_response(frontend: dict | None = None, frontend_dropped: bool = False):
    data = _build_diagnostics_bundle(frontend, frontend_dropped)
    name = f"tavotto-diagnostics-{time.strftime('%Y%m%d-%H%M%S')}.zip"
    return Response(
        data,
        mimetype="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
        },
    )


# --------------------- 发送问题反馈（诊断包上传，ADR 0118）---------------------
# 全部在会话认证之内（ADR 0008）。逻辑与状态机在 `engine/diagsend.py`；这里只做 HTTP 形状。
# **只有 `.../send` 会引出远程请求**，且要求请求体里 `confirm: true`；备包（prepare）、看包（bundle）、
# 取消、丢弃、查状态都不出网。功能默认关闭：`GET` 能力说明回 `{"enabled": false}`，其余一律 404。


def _diag_send_error(exc: engine_diagsend.SendError):
    resp = jsonify({"error": exc.code, "code": f"diag_{exc.code}"})
    resp.status_code = exc.status
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _diag_send_json(payload: dict, status: int = 200):
    resp = jsonify(payload)
    resp.status_code = status
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _diag_send_scope() -> str:
    """本次请求属于哪个项目（#927）：诊断发送会话按它分键，状态 / 发送 / 取消 / 丢弃都只认本项目的会话。

    项目已关闭（指名的 pj 不再存在）时 `_request_ctx` 抛 `NoProjectError`——discard 仍要能丢掉它名下的会话，
    所以退回到请求里写的原始 pj（仍是该项目自己的键，不会落到别的项目上）。"""
    try:
        ctx = _request_ctx()
    except NoProjectError:
        return (request.args.get("pj") or request.headers.get("X-Tavotto-Project") or "").strip()
    return ctx.id if ctx is not None else ""


@app.get("/api/diagnostics/send")
def api_diagnostics_send_capability():
    """「发送问题反馈」此刻可不可用（本机判断，**不联网**）。关闭时界面不画入口。"""
    return _diag_send_json(engine_diagsend.capability())


@app.post("/api/diagnostics/send/seq")
def api_diagnostics_send_seq():
    """发一个备包序号（引擎单调计数，不依赖墙钟）。本机、不联网；备包请求带着它来排先后。"""
    if not engine_diagsend.enabled():
        return _diag_send_error(engine_diagsend.SendError("send_disabled", 404))
    return _diag_send_json({"seq": engine_diagsend.issue_prepare_seq(_diag_send_scope())})


@app.post("/api/diagnostics/send/prepare")
def api_diagnostics_send_prepare():
    """在本机备好一份诊断包并交出「会发送什么」。**零网络**：用户看过、点了发送之前不会有任何远程请求。

    请求体与 `POST /api/diagnostics/bundle` 相同（前端状态与交互轨迹，坏载荷退化成不带它们的包）。
    包超过上限时不保管、回 `too_large: true`：界面让用户把包导出到本地。"""
    if not engine_diagsend.enabled():
        return _diag_send_error(engine_diagsend.SendError("send_disabled", 404))
    # 前端每次备包带单调的 `seq`：比已收到的更旧的（关了再开 / 切走再回时晚到的）直接 409，不再建包
    try:
        seq = int(request.args["seq"]) if "seq" in request.args else None
    except ValueError:
        seq = None
    try:
        engine_diagsend.begin_prepare(_diag_send_scope(), seq)
    except engine_diagsend.SendError as exc:
        return _diag_send_error(exc)
    frontend, dropped = _read_frontend_payload(engine_diagnostics_frontend.MAX_SEND_REQUEST_BYTES)
    # 勾选项只认字面 true（默认全 false）；`detail` 子对象只按类型 / 长度限界，脱敏在 diagdetail.Scrubber
    detail = engine_diagdetail.DetailRequest(
        # 勾选项走查询串 `?options=source,crash_reports`：载荷超限被整份丢弃（frontend=None）时它仍在，
        # 勾着的框不会悄悄变成没勾；查询串没给才看请求体里的 `detail_options`（老客户端）
        options=engine_diagdetail.parse_options(
            engine_diagdetail.options_from_query(request.args.get("options"))
            if request.args.get("options") is not None
            else (frontend or {}).get("detail_options")
        ),
        frontend=engine_diagnostics_frontend.sanitize_detail((frontend or {}).get("detail")),
    )
    try:
        data = _build_diagnostics_bundle(frontend, dropped, detail)
        return _diag_send_json(engine_diagsend.prepare(data, scope=_diag_send_scope(), seq=seq))
    except engine_diagsend.SendError as exc:
        return _diag_send_error(exc)


@app.get("/api/diagnostics/send/<pid>/bundle")
def api_diagnostics_send_bundle(pid: str):
    """用户要查看 / 保存的**同一份字节**（就是点发送时会上传的那份）。"""
    try:
        data = engine_diagsend.bundle_bytes(pid, scope=_diag_send_scope())
    except engine_diagsend.SendError as exc:
        return _diag_send_error(exc)
    name = f"tavotto-diagnostics-{time.strftime('%Y%m%d-%H%M%S')}.zip"
    return Response(
        data,
        mimetype="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
        },
    )


@app.get("/api/diagnostics/send/<pid>")
def api_diagnostics_send_status(pid: str):
    try:
        return _diag_send_json(engine_diagsend.status(pid, scope=_diag_send_scope()))
    except engine_diagsend.SendError as exc:
        return _diag_send_error(exc)


@app.post("/api/diagnostics/send/<pid>/send")
def api_diagnostics_send_start(pid: str):
    """用户点了「发送」：这是唯一会连接 Tavotto 诊断服务的入口。请求体 `{confirm: true, category, note}`。

    立即回 202 + 状态，真正的 init / 上传 / complete 在后台线程里做；界面轮询状态。重复点击不开第二次。"""
    body = request.get_json(silent=True)
    body = body if isinstance(body, dict) else {}
    try:
        state = engine_diagsend.start(
            pid,
            confirmed=body.get("confirm"),
            category=body.get("category"),
            note=body.get("note"),
            gen=body.get("gen"),
            scope=_diag_send_scope(),
            reply=body.get("reply") is not False,
        )
    except engine_diagsend.SendError as exc:
        return _diag_send_error(exc)
    return _diag_send_json(state, 202)


@app.post("/api/diagnostics/send/<pid>/cancel")
def api_diagnostics_send_cancel(pid: str):
    try:
        return _diag_send_json(engine_diagsend.cancel(pid, scope=_diag_send_scope()))
    except engine_diagsend.SendError as exc:
        return _diag_send_error(exc)


@app.post("/api/diagnostics/send/<pid>/discard")
def api_diagnostics_send_discard(pid: str):
    """对话框关了：释放内存里的包；发送中等于取消。重复调用无害。"""
    return _diag_send_json(engine_diagsend.discard(pid, scope=_diag_send_scope()))


# --------------------- 联系作者（ADR 0145）---------------------
# 全部在会话认证之内（ADR 0008，全局 before_request guard，没有旁路）。逻辑在 `engine/contactsend.py`（发信 / 轮询）与
# `engine/contactinbox.py`（本机收件记录）；这里只做 HTTP 形状。**只有 `POST /api/contact/send` 与 `POST /api/contact/refresh`
# 会引出远程请求**（后台轮询回信另在 `engine_contactsend.start_poller`，且没有任何已发的信时一次网络都不发）；
# 状态 / 列表对象里没有令牌、邮箱、正文。关闭（`TAVOTTO_NO_CONTACT=1`）时能力说明回 `{"enabled": false}`，其余一律 404。
# 遥测这次不加事件（攒齐一次升同意版本）。


def _contact_error(exc: engine_contactsend.ContactError):
    resp = jsonify({"error": exc.code, "code": f"contact_{exc.code}"})
    resp.status_code = exc.status
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _contact_json(payload: dict, status: int = 200):
    resp = jsonify(payload)
    resp.status_code = status
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/api/contact")
def api_contact_capability():
    """「联系作者」此刻可不可用 + 未读回信数（本机判断，**不联网**）。关闭时界面不画入口。"""
    # 期刊线索入口（ADR 0213 §五）：「联系作者」可用，且用户没关期刊联网（TAVOTTO_NO_JOURNAL_SYNC）
    return _contact_json(
        engine_contactsend.capability(journal_tips=not engine_journalremote.disabled())
    )


@app.get("/api/contact/status")
def api_contact_status():
    if not engine_contactsend.enabled():
        return _contact_error(engine_contactsend.ContactError("disabled", 404))
    return _contact_json(engine_contactsend.status())


@app.post("/api/contact/send")
def api_contact_send():
    """用户点了「发送」：multipart，`meta` 是 JSON 字符串（subject / body / reply_email / report_id / locale），
    `file` 是 0..5 个附件。立即回 202 + 状态，真正的 init / 上传 / complete 在后台线程里做；界面轮询状态。"""
    if not engine_contactsend.enabled():
        return _contact_error(engine_contactsend.ContactError("disabled", 404))
    limit = engine_contactsend.MAX_TOTAL_BYTES + 1024 * 1024
    # 没有 Content-Length（分块传输）就不收：否则请求体大小无界地进内存
    if request.content_length is None or request.content_length > limit:
        return _contact_error(engine_contactsend.ContactError("attachments_too_large", 413))
    # 附件只许在内存里（ADR 0145 §秘密不落地）：不碰 `request.files` / `request.form`——Werkzeug 默认的
    # stream_factory 超过 500 KiB 会把附件滚进磁盘 SpooledTemporaryFile。这里自己解析，流工厂恒给 BytesIO。
    # 本端点之前没有任何代码触碰 `request.form / files / values`（含 before_request）。
    try:
        _stream, form, uploads = FormDataParser(
            stream_factory=lambda *_a, **_k: io.BytesIO(),
            max_content_length=limit,
            silent=False,
        ).parse(request.stream, request.mimetype, request.content_length, request.mimetype_params)
    except HTTPException:
        return _contact_error(engine_contactsend.ContactError("attachments_too_large", 413))
    except ValueError:
        return _contact_error(engine_contactsend.ContactError("meta_invalid", 400))
    try:
        meta = json.loads(form.get("meta", ""))
    except ValueError:
        return _contact_error(engine_contactsend.ContactError("meta_invalid", 400))
    files: list[tuple[str, bytes]] = []
    total = 0
    for f in uploads.getlist("file")[: engine_contactsend.MAX_ATTACHMENTS + 1]:
        data = f.read(engine_contactsend.MAX_TOTAL_BYTES + 1)
        total += len(data)
        if total > engine_contactsend.MAX_TOTAL_BYTES:
            return _contact_error(engine_contactsend.ContactError("attachments_too_large", 422))
        files.append((f.filename or "", data))
    try:
        return _contact_json(engine_contactsend.start(meta, files), 202)
    except engine_contactsend.ContactError as exc:
        return _contact_error(exc)


@app.post("/api/contact/cancel")
def api_contact_cancel():
    return _contact_json(engine_contactsend.cancel())


@app.post("/api/contact/dismiss")
def api_contact_dismiss():
    """界面看过结果 / 关了对话框：丢掉已结束会话的展示态。重复调用无害。"""
    return _contact_json(engine_contactsend.dismiss())


@app.get("/api/contact/messages")
def api_contact_messages():
    """「我的来信」：本机记着的已发信件与取回的回信。**不联网**，不含令牌。"""
    if not engine_contactsend.enabled():
        return _contact_error(engine_contactsend.ContactError("disabled", 404))
    return _contact_json(
        {
            "messages": engine_contactinbox.public_messages(),
            "unread": engine_contactinbox.unread_count(),
        }
    )


@app.get("/api/contact/replies/<mid>/<rid>/doc")
def api_contact_reply_doc(mid: str, rid: str):
    """一封带 HTML 的回信的完整文档（CSP + 基础样式 + 附图内联成 data: URI），给界面的沙盒 iframe 当 srcdoc。
    纯本机读盘、不联网；没有 HTML 的回信 / 不存在 = 404（纯文字回信直接用列表里的 body）。"""
    if not engine_contactsend.enabled():
        return _contact_error(engine_contactsend.ContactError("disabled", 404))
    doc = engine_contactinbox.reply_doc(mid, rid)
    if doc is None:
        return _contact_error(engine_contactsend.ContactError("not_found", 404))
    return _contact_json({"doc": doc})


@app.post("/api/contact/refresh")
def api_contact_refresh():
    """用户点了「检查回信」：立刻问一遍服务端（至多每 30 秒一次，没有已发的信时不联网）。"""
    if not engine_contactsend.enabled():
        return _contact_error(engine_contactsend.ContactError("disabled", 404))
    info = engine_contactsend.poll_once()
    return _contact_json({**info, "unread": engine_contactinbox.unread_count()})


@app.post("/api/contact/messages/<mid>/read")
def api_contact_mark_read(mid: str):
    """看过即已读：这封信现有的回信全部标已读。"""
    engine_contactinbox.mark_read(mid)
    return _contact_json({"unread": engine_contactinbox.unread_count()})


@app.delete("/api/contact/messages/<mid>")
def api_contact_forget(mid: str):
    """从本机记录里删掉一封信（只删本机记录；服务端按保留期自行清理）。"""
    engine_contactinbox.forget(mid)
    return _contact_json({"unread": engine_contactinbox.unread_count()})


# --------------------- 高级版授权（ADR 0193）---------------------
# 全部在会话认证之内（ADR 0008，全局 before_request guard，没有旁路；`test_browser_auth` 从 url_map 枚举）。逻辑在
# `engine/license.py`（出站、设备签名、令牌验签 / 落盘）。**只有 `POST /api/license/{activate,refresh,release,checkout}` 会引出远程请求**
# （启动后的后台刷新另在 `engine_license.start_background_refresh`，没有令牌就一次网络都不发）；`GET /api/license/status` 纯本机、
# 不含令牌原文与设备密钥。`TAVOTTO_NO_LICENSE=1`、端点不合规或 `PRODUCTION_LIVE = False` 且没设端点：status 回 `{"enabled": false}`，其余 404。


def _license_json(payload: dict, status: int = 200):
    resp = jsonify(payload)
    resp.status_code = status
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _license_error(exc: engine_license.LicenseError):
    body = {"ok": False, "error": exc.code, "code": f"license_{exc.code}"}
    if exc.code == "disabled":
        body["enabled"] = False
    return _license_json(body, exc.status)


def _license_result(fn, *args, **kwargs):
    try:
        return _license_json(fn(*args, **kwargs))
    except engine_license.LicenseError as exc:
        return _license_error(exc)


@app.get("/api/license/status")
def api_license_status():
    return _license_json(engine_license.status())


@app.post("/api/license/activate")
def api_license_activate():
    return _license_result(engine_license.activate, _review_body().get("code"))


@app.post("/api/license/refresh")
def api_license_refresh():
    return _license_result(engine_license.refresh, force=True)


@app.post("/api/license/release")
def api_license_release():
    return _license_result(engine_license.release)


@app.get("/api/license/account")
def api_license_account():
    """Pro 页的账户详情（类型 / 设备名额）：包一层 infra `/v1/me`，失败静默 `{ok: false}`。入口没开 404。"""
    return _license_result(engine_license.account)


@app.get("/api/license/usage")
def api_license_usage():
    """Pro 页的内置 AI 用量比例：包一层 infra `/v1/ai/usage`，失败静默 `{agent_used: null}`。入口没开 404。"""
    return _license_result(engine_license.ai_usage)


@app.post("/api/license/plate-name")
def api_license_plate_name():
    """创始会员铭牌上的刻字：只写本机 `license/plate.json`，不联网（ADR 0193）。"""
    return _license_result(engine_license.set_plate_name, _review_body().get("name"))


@app.post("/api/license/checkout")
def api_license_checkout():
    body = _review_body()
    return _license_result(
        engine_license.checkout,
        body.get("lookup_key"),
        body.get("locale", "zh"),
        body.get("renew") is True,
    )


# --------------------- 外部审阅（ADR 0187）---------------------
# 全部在会话认证之内（ADR 0008，全局 before_request guard，没有旁路）。逻辑在 `engine/reviewshare.py`（出站 / 轮询）与
# `engine/reviewinbox.py`（本机分享记录）；这里只做 HTTP 形状与出图回调。**只有 `POST /api/review/{share,update,revoke,refresh}`、
# 回复 / 标记已处理与 `GET /api/review/quota` 会引出远程请求**（后台轮询另在 `engine_reviewshare.start_poller`，没有未到期的分享就
# 一次网络都不发）；状态 / 详情对象里没有管理令牌。`TAVOTTO_NO_REVIEW_SHARE=1` 或端点不合规：能力说明回 `{"enabled": false}`，
# 其余一律 404。出图描述 `render` 由前端带来（图：`{"original": <original 段>}`；排版：`{"canvas": {page_w_mm, page_h_mm, objects}}`，
# 与 `POST /api/export` 的同名段一致）——排版文档是前端 schema，引擎无法自己反推。


def _review_error(exc: engine_reviewshare.ReviewError):
    resp = jsonify({"ok": False, "error": exc.code, "code": f"review_{exc.code}"})
    resp.status_code = exc.status
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _review_json(payload: dict, status: int = 200):
    resp = jsonify(payload)
    resp.status_code = status
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _review_off():
    return _review_error(engine_reviewshare.ReviewError("disabled", 404))


def _review_render(target: dict, render: dict, long_edge: int):
    """出图回调（`reviewshare.set_renderer`）：现有导出管线出一张 PNG（长边约 `long_edge` px）+ 元素表。

    只调 `_export_produce`（不经 `exportjob.run`），中间文件全在这次私有的临时目录，**不写项目导出目录**。
    元素表取 worker 的 manifest JSON（`_hot_manifest`）；拿不到（位图 / 矢量素材没有脚本）只有面板外框。"""
    pdfbackend.selected()
    kind = target["kind"]
    if kind == "figure":
        seg = render.get("original")
        if not isinstance(seg, dict):
            raise ValueError("render_original_missing")
        long_mm = max(float(seg.get("w_mm") or 0), float(seg.get("h_mm") or 0))
        spec = {"scope": engine_exportreq.SCOPE_ORIGINAL, "original": seg}
    else:
        seg = render.get("canvas")
        if not isinstance(seg, dict):
            raise ValueError("render_canvas_missing")
        long_mm = max(float(seg.get("page_w_mm") or 0), float(seg.get("page_h_mm") or 0))
        # `object_id`（文档对象的不透明 id）只给元素表用，不进导出请求
        export_seg = {
            **seg,
            "objects": [
                {k: v for k, v in o.items() if k != "object_id"} if isinstance(o, dict) else o
                for o in seg.get("objects") or []
            ],
        }
        spec = {"scope": engine_exportreq.SCOPE_CANVAS, "canvas": export_seg}
    data, job = _export_png_bytes(spec, long_mm, long_edge)
    elements, size_mm = _review_elements(kind, job.request, seg)
    return engine_reviewshare.Rendered(data, elements, size_mm)


def _export_png_bytes(spec: dict, long_mm: float, long_edge: int):
    """导出管线出一张 PNG（长边约 `long_edge` px），**不写项目导出目录**：中间文件全在私有临时目录。→ `(PNG 字节, job)`。
    外部审阅的出图回调与修改方案的整版预览（`/api/change-plans/layout-preview`）共用这一处。"""
    ppi = round(long_edge / (long_mm / 25.4)) if long_mm > 0 else round(long_edge / 12)
    spec.update(
        {
            "formats": [engine_exportreq.FORMAT_PNG],
            "filename": "review",
            "ppi": max(engine_exportreq.PPI_MIN, min(engine_exportreq.PPI_MAX, ppi)),
            "overwrite": engine_exportreq.OVERWRITE_REPLACE,
        }
    )
    tmp = Path(tempfile.mkdtemp(prefix="render-", dir=_review_tmp_root()))
    try:
        job = engine_exportjob.prepare(spec, tmp / "out")
        artifact_sources = _export_artifact_sources(job.request)
        produced = _export_produce(
            job, tmp, **({"artifact_sources": artifact_sources} if artifact_sources else {})
        )
        png = next(
            (
                p
                for p in produced
                if p.format == engine_exportreq.FORMAT_PNG and p.tmp_path and not p.error_code
            ),
            None,
        )
        if png is None:
            raise ValueError("render_no_png")
        return Path(png.tmp_path).read_bytes(), job
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _review_tmp_root() -> Path:
    root = engine_config.data_path("review", "tmp")
    root.mkdir(parents=True, exist_ok=True)
    return root


def _review_manifest(figure_id: str, overrides: list):
    """一张图的 manifest JSON = 用户画布上看到的那份（热会话按这组 overrides 的当前状态）。热态不是这组 patches 时
    先让 worker 按它们重放一次（与画布同一组、幂等），再取；没有脚本 / 仍拿不到回 None（日志只记个数），从不抛。"""
    patches = list(overrides or [])
    try:
        worker, stem = _edited_script_worker(figure_id)
        if worker is None:
            LOG.info("外部审阅: 元素表为空（没有脚本）")
            return None
        man = _hot_manifest(worker, stem, patches)
        if man is None:
            worker.override(stem, patches)
            man = _hot_manifest(worker, stem, patches)
        if man is None:
            LOG.info("外部审阅: 元素表为空（热会话没有这组 overrides）")
        return man
    except Exception as exc:  # noqa: BLE001 — 元素表是锦上添花，拿不到只是少了「点选元素」
        LOG.info("外部审阅: 元素表不可用 类型=%s", type(exc).__name__)
        return None


def _review_elements(kind: str, req, seg: dict) -> tuple[list, list | None]:
    """(元素表, 图幅 mm)；图幅给审阅页按 mm 算点选容差（与画布同一口径），拿不到 None。"""
    if kind == "figure":
        man = _review_manifest(req.original.figure_id, req.original.overrides)
        return engine_reviewshare.manifest_elements(man), engine_reviewshare.manifest_size_mm(man)
    # 前端原样的对象（带 `object_id`）与规范化后的请求对象一一对齐；面板键（`panel_keys`）是不透明的：
    # 导出请求里对象的 `id` 是图的项目内路径，不许进元素表
    src = [o for o in (seg.get("objects") or []) if isinstance(o, dict)]
    objects = req.canvas.objects if req.canvas else []
    manifests = {}
    for i, key in list(engine_reviewshare.panel_keys(src).items())[:60]:
        obj = objects[i]
        if not obj.get("hidden") and isinstance(obj.get("id"), str):
            manifests[key] = _review_manifest(obj["id"], obj.get("overrides") or [])
    els = engine_reviewshare.layout_elements(
        seg.get("page_w_mm"), seg.get("page_h_mm"), src, manifests
    )
    return els, engine_reviewshare.manifest_size_mm(
        {"size_mm": [seg.get("page_w_mm"), seg.get("page_h_mm")]}
    )


engine_reviewshare.set_renderer(_review_render)


def _review_scope():
    """后台出图线程的项目绑定：有项目就钉在**发起请求的那个项目**上（线程里没有 request context，不钉会落到默认项目）；
    没开项目（排版可以不属于任何项目）就不绑。"""
    ctx = _request_ctx()
    return (lambda: bound_project(ctx)) if ctx is not None else contextlib.nullcontext


def _review_project() -> str:
    """分享记录按发起时所在的项目分开（图 id 在不同项目里会重名）；没开项目 = 空串。"""
    ctx = _request_ctx()
    return str(getattr(ctx, "id", "") or "") if ctx is not None else ""


def _review_body() -> dict:
    body = request.get_json(silent=True)
    return body if isinstance(body, dict) else {}


@app.get("/api/review/capability")
def api_review_capability():
    return _review_json(engine_reviewshare.capability())


@app.get("/api/review/quota")
def api_review_quota():
    return _review_json(engine_reviewshare.quota(request.args.get("share_id", "")))


@app.get("/api/review/for")
def api_review_for():
    if not engine_reviewshare.enabled():
        return _review_json({"share": None})
    rec = engine_reviewinbox.for_target(
        request.args.get("kind", ""), request.args.get("id", ""), _review_project()
    )
    return _review_json({"share": engine_reviewinbox.summary(rec) if rec else None})


@app.get("/api/review/shares")
def api_review_list():
    if not engine_reviewshare.enabled():
        return _review_off()
    return _review_json(
        {"shares": [engine_reviewinbox.summary(r) for r in engine_reviewinbox.listed()]}
    )


@app.post("/api/review/share")
def api_review_share():
    try:
        return _review_json(
            engine_reviewshare.start_share(
                _review_body(), scope=_review_scope(), project=_review_project()
            )
        )
    except engine_reviewshare.ReviewError as exc:
        return _review_error(exc)


@app.post("/api/review/changed")
def api_review_changed():
    body = _review_body()
    return _review_result(
        lambda: engine_reviewshare.changed(
            body.get("share_id"), body.get("render"), project=_review_project()
        )
    )


@app.post("/api/review/update")
def api_review_update():
    try:
        return _review_json(
            engine_reviewshare.start_update(
                _review_body(), scope=_review_scope(), project=_review_project()
            )
        )
    except engine_reviewshare.ReviewError as exc:
        return _review_error(exc)


@app.get("/api/review/status")
def api_review_status():
    if not engine_reviewshare.enabled():
        return _review_off()
    return _review_json(engine_reviewshare.status())


@app.post("/api/review/dismiss")
def api_review_dismiss():
    return _review_json(engine_reviewshare.dismiss())


def _review_result(fn, *args):
    if not engine_reviewshare.enabled():
        return _review_off()
    try:
        return _review_json(fn(*args))
    except engine_reviewshare.ReviewError as exc:
        return _review_error(exc)


@app.post("/api/review/revoke")
def api_review_revoke():
    return _review_result(engine_reviewshare.revoke, str(_review_body().get("share_id") or ""))


@app.delete("/api/review/shares/<share_id>")
def api_review_forget(share_id: str):
    outcome = engine_reviewinbox.forget(share_id)
    if outcome == "ok":
        return _review_json({"ok": True})
    status = 404 if outcome == "missing" else 409
    return _review_json({"ok": False, "error": outcome, "code": f"review_{outcome}"}, status)


@app.get("/api/review/shares/<share_id>")
def api_review_detail(share_id: str):
    rec = engine_reviewinbox.get(share_id)
    if rec is None or not rec["delivered"]:
        return _review_error(engine_reviewshare.ReviewError("not_found", 404))
    return _review_json(engine_reviewinbox.detail(rec))


@app.post("/api/review/refresh")
def api_review_refresh():
    if not engine_reviewshare.enabled():
        return _review_off()
    sid = _review_body().get("share_id")
    info = engine_reviewshare.poll_once(force=True, share_id=sid if isinstance(sid, str) else None)
    return _review_json(
        {"ok": bool(info.get("ok")), "unread": engine_reviewinbox.unread_summary()["total"]}
    )


@app.post("/api/review/shares/<share_id>/comments/<cid>/reply")
def api_review_reply(share_id: str, cid: str):
    return _review_result(engine_reviewshare.reply, share_id, cid, _review_body().get("text"))


@app.post("/api/review/shares/<share_id>/comments/<cid>/resolve")
def api_review_resolve(share_id: str, cid: str):
    return _review_result(engine_reviewshare.resolve, share_id, cid, _review_body().get("resolved"))


@app.post("/api/review/shares/<share_id>/read")
def api_review_read(share_id: str):
    if not engine_reviewinbox.mark_read(share_id):
        return _review_error(engine_reviewshare.ReviewError("not_found", 404))
    return _review_json({"ok": True, "unread": engine_reviewinbox.unread_summary()["total"]})


@app.get("/api/review/shares/<share_id>/versions/<int:v>/snapshot.png")
def api_review_snapshot(share_id: str, v: int):
    snap = engine_reviewinbox.snapshot_file(share_id, v)
    if snap is None:
        return _review_error(engine_reviewshare.ReviewError("not_found", 404))
    resp = send_file(snap, mimetype="image/png", conditional=True)
    resp.headers["Cache-Control"] = "private, no-cache"
    return resp


@app.get("/api/review/unread")
def api_review_unread():
    if not engine_reviewshare.enabled():
        return _review_json({"total": 0, "latest": None})
    return _review_json(engine_reviewinbox.unread_summary())


@app.get("/api/project")
def api_project():
    """本标签页当前指向的项目（?pj= 决定；不带就是默认项目）。"""
    resp = jsonify(project_status(_request_ctx()))
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.post("/api/shutdown")
def api_shutdown():
    """受控退出（仅当环境变量 TAVOTTO_ALLOW_SHUTDOWN 打开时可用）。

    存在的理由只有一个：端到端冒烟要验证**干净退出**——关掉窗口之后
    worker 子进程必须一起收掉，不能在用户机器上留一堆僵尸 python.exe。
    默认关闭，免得本地应用平白多一个「任何网页都能把它关掉」的入口。
    """
    if not os.environ.get("TAVOTTO_ALLOW_SHUTDOWN"):
        abort(404)
    LOG.info("收到关闭请求，正在收尾")
    reset_projects(wait=True)  # 停 watcher + 关 worker（等它们真的收完）
    engine_ai.interrupt_all()  # AI 任务终止，快照保留
    engine_ai.stop_logins()  # 后台官方登录进程（及其回调监听）随应用一起收掉

    def _bye():
        time.sleep(0.3)  # 先把响应送出去
        os._exit(0)

    threading.Thread(target=_bye, daemon=True, name="mm-shutdown").start()
    return jsonify({"ok": True})


@app.get("/api/projects")
def api_projects_open_list():
    """进程里打开着的全部项目——快速切换菜单据此标出「已打开」。"""
    with _PROJECT_LOCK:
        items = [project_status(c) for c in PROJECTS.values()]
    resp = jsonify({"projects": items, "default": DEFAULT_PROJECT})
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _project_list_entries(stored: list[dict], current: "ProjectCtx | None") -> list[dict]:
    """最近 / 收藏两份列表的同一种条目：配置里记的 + 此刻的状态（在不在、开没开）。

    `current` 由调用方先解析好传进来：写配置的端点必须在**改动之前**就知道 pj
    有没有失效，否则会出现「配置已经改了、响应却是 409」。
    """
    # 快照在项目锁里取：别的标签页同时开 / 关项目会改 PROJECTS，不持锁的遍历会抛
    # 「dictionary changed size during iteration」——而收藏端点走到这里时配置已经写了，
    # 500 会让界面按失败保留旧列表（Codex #550；同文件另两处遍历本来就持锁）
    with _PROJECT_LOCK:
        open_paths = {str(c.path): c.id for c in PROJECTS.values()}
    entries = []
    for e in stored:
        p = Path(e["path"])
        entries.append(
            {
                **e,
                "exists": p.is_dir(),
                "id": open_paths.get(str(p)),
                "opened": str(p) in open_paths,
                "current": current is not None and p == current.path,
                # 教程副本进最近列表但带标记（T-104）：列表只显示「教程」，
                # 不把数据目录里的路径当成用户自己的项目路径来展示。
                "tutorial": engine_tutorial.is_tutorial_path(p),
            }
        )
    return entries


@app.get("/api/projects/recent")
def api_projects_recent():
    current = _request_ctx()
    resp = jsonify(
        {
            "recent": _project_list_entries(engine_config.recent_projects(), current),
            "pinned": _project_list_entries(engine_config.pinned_projects(), current),
        }
    )
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.post("/api/projects/pinned")
def api_projects_pinned():
    """对收藏列表做一个操作（add / remove / move），回新列表；只改配置，不碰磁盘内容。

    按路径认对象、在后端对照最新的那份执行（`config.edit_pinned`）：多个标签页、
    排着队的多次操作互相不会盖掉。
    """
    body = request.get_json(force=True, silent=True)
    body = body if isinstance(body, dict) else {}
    op, path = body.get("op"), body.get("path")
    delta, to_path = body.get("delta"), body.get("to_path")
    ok = op in engine_config.PINNED_OPS and isinstance(path, str) and path.strip()
    if ok and op == "move":
        # 两种挪法恰好给一种：相对位移（非零整数，bool 不算）或目标路径
        by_delta = type(delta) is int and delta != 0 and to_path is None
        by_target = delta is None and isinstance(to_path, str) and to_path.strip()
        ok = by_delta or by_target
    elif ok:
        ok = delta is None and to_path is None
    if not ok:
        return jsonify({"error": "收藏操作的参数不合法", "code": "bad_request", "params": {}}), 400
    # 先解析请求的项目（失效的 pj 在这里就 409），**再**写配置：反过来的话配置已经
    # 改了、响应却说失败，界面按失败保留旧列表，重开后又冒出来（Codex #550 P2）
    current = _request_ctx()
    try:
        stored = engine_config.edit_pinned(op, path, delta=delta, to_path=to_path)
    except engine_config.PinnedFullError:
        return jsonify(
            {
                "error": f"收藏最多 {engine_config.PINNED_KEEP} 个",
                "code": "pinned_full",
                "params": {"max": engine_config.PINNED_KEEP},
            }
        ), 409
    return jsonify({"pinned": _project_list_entries(stored, current)})


def _unsafe_new_project_part(p: Path, leaf: str) -> str | None:
    """`create=true` 时，这条路径新建出来的那一级安不安全。安全回 None。

    **判据的主语**：客户端发来的是「用户选的上级目录」+「用户输入的名字」
    拼成的**整条路径**，后端看不见那两半分别是什么——所以这里守的不是前端
    `lib/projectName.ts` 那条规则的镜像（那条判的是叶子名），而是**越界**
    这一件事本身：路径里只要出现 `.` / `..` 分量，
    `mkdir(parents=True, exist_ok=True)` 就会把它们解析掉，项目落到对话框上
    写着的目录之外，甚至把一个已经存在的上级目录当成新项目初始化。

    末位分量的合法性复用 `exportreq.check_filename`——「一个路径分量合不合法」
    在本仓库只有那一份权威（按最严的平台写，且与 `web/src/lib/exportName.ts`
    由 `tests/golden/filename_vectors.json` 钉在一起）。

    **`leaf` 必须是没被 `str.strip()` 动过的那个末位分量**，两个参数因此分开传。
    端点开头对整条路径做的 `raw.strip()` 是 Python 的内建函数，它认的空白字符集
    与 JavaScript 的 `trim()` **不一样**（`\x1c`–`\x1f` 只有 Python 认，
    `\ufeff` 只有 JS 认）。拿 strip 过的末位分量去判，两侧的口径就分家了：
    实测 `parent/figs\x1c` 在前端是 `control_char`（拒），在后端却被 strip 成
    `figs` 建了出来。判据要判的是用户真的输进来的那个串，所以谁的内建函数都
    不许先碰它——`check_filename` 自己带着一份写死的空白集合，正是为这件事。

    回的是**出问题的那一段**，直接进 `params.name` 给用户看。
    """
    for part in p.parts:
        if part in (".", ".."):
            return part
    return leaf if engine_exportreq.check_filename(leaf) else None


@app.post("/api/projects/open")
def api_projects_open():
    """打开（或 create=true 时先创建）一个项目目录。

    已经打开的项目直接复用，不会打断其它标签页；`default=false` 表示
    「只给本标签页用」，不改动新标签页的默认落点。
    """
    body = request.get_json(force=True)
    typed = str(body.get("path") or "")
    raw = typed.strip()
    if not raw:
        return jsonify({"error": "缺少项目路径", "code": "missing_path"}), 400
    p = Path(raw).expanduser()
    if body.get("create"):
        # 末位分量取自**没被 strip 过**的原串：`.strip()` 是 Python 的内建函数，
        # 它与前端的 `trim()` 认的空白集合不一样，先 strip 再判等于两侧换了尺子
        bad = _unsafe_new_project_part(p, Path(typed).name)
        if bad is not None:
            return jsonify(
                {
                    "error": f"项目名不是一个合法的目录名: {bad}",
                    "code": "unsafe_project_name",
                    "params": {"name": bad},
                }
            ), 400
        try:
            with _tutorial_operation(p):
                p.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return jsonify(
                {
                    "error": f"无法创建目录: {exc}",
                    "code": "mkdir_failed",
                    "params": {"reason": str(exc)},
                }
            ), 400
    try:
        status = open_project(str(p), make_default=body.get("default", True))
        _apply_entry_scope(status, body)
        return jsonify(status)
    except (RuntimeError, OSError) as exc:
        return jsonify(
            {"error": str(exc), "code": "open_project_failed", "params": {"reason": str(exc)}}
        ), 400


#: 进入方式（ADR 0184 §三）：`script` = 带着一个脚本进来（只看脚本的图）；`folder` = 明确打开整个文件夹。
#: 缺省（最近 / 收藏重开、旧前端）= 沿用上次记的范围。
_ENTRY_KINDS = ("script", "folder")
_SCOPE_SCRIPT_MAX = 512


def _scope_script_name(raw) -> str | None:
    """范围里的脚本名：项目相对路径（`/` 分隔），首尾无空白、不越出项目、不超长；不合格 = None（不进范围）。"""
    if not isinstance(raw, str) or not raw or raw != raw.strip() or len(raw) > _SCOPE_SCRIPT_MAX:
        return None
    rel = raw.replace("\\", "/")
    parts = rel.split("/")
    if rel.startswith("/") or ":" in parts[0] or any(x in ("", ".", "..") for x in parts):
        return None
    return rel


def _apply_entry_scope(status: dict, body: dict) -> None:
    """打开成功之后按进入方式改视图范围，并把改后的设置放回响应（`settings.view_scope`）。只是显示范围，失败不拖垮打开。"""
    entry = body.get("entry")
    if entry not in _ENTRY_KINDS or not status.get("open"):
        return
    path = status["figures_dir"]
    try:
        if entry == "folder":
            engine_config.set_view_scope(path, mode="folder")
        else:
            script = _scope_script_name(body.get("script"))
            if script is None:
                return
            engine_config.set_view_scope(path, mode="scripts", add_script=script)
        status["settings"] = engine_config.project_settings(path)
    except OSError:
        LOG.warning("视图范围没能记下（不影响打开项目）", exc_info=True)


@app.post("/api/project/view_scope")
def api_project_view_scope():
    """运行了一个脚本：范围是「只看脚本的图」时把它加进去（ADR 0184 §三）；整个文件夹时不改。回此刻的范围。"""
    body = request.get_json(force=True, silent=True)
    body = body if isinstance(body, dict) else {}
    script = _scope_script_name(body.get("add_script"))
    if script is None:
        return jsonify({"error": "脚本名不合法", "code": "invalid_script_name"}), 400
    root = require_project()
    return jsonify({"view_scope": engine_config.add_view_scope_script(str(root), script)})


@app.post("/api/projects/close")
def api_projects_close():
    """关闭一个打开着的项目（收 watcher 与 worker）；不动磁盘内容。"""
    body = request.get_json(force=True)
    return jsonify({"ok": close_project(str(body.get("id") or ""))})


@app.post("/api/projects/remove")
def api_projects_remove():
    """从最近列表移除；绝不删除磁盘内容。"""
    body = request.get_json(force=True)
    return jsonify({"ok": engine_config.remove_recent(str(body.get("path") or ""))})


# ------------------------- 离线教程项目（ADR 0039） ---------------------------
# 三个端点都不执行脚本、不 probe：复制文件 + `open_project()`（只读注册表）。
# 认证与别的端点一样走 security 钩子；客户端**不能**指定目的地——副本永远在
# `engine/tutorial.tutorial_destination()`。


def _tutorial_error(exc: engine_tutorial.TutorialError):
    status = 409 if exc.code in ("tutorial_locked", "tutorial_layouts_changed") else 500
    if exc.code in (
        "tutorial_reset_incomplete",
        "tutorial_layouts_changed",
    ):  # 固定文案，没有占位符，不带 reason
        return jsonify({"error": exc.message, "code": exc.code}), status
    return jsonify(
        {"error": exc.message, "code": exc.code, "params": {"reason": exc.message}}
    ), status


def _tutorial_ctx() -> "ProjectCtx | None":
    """进程里打开着的那个教程项目（教程一次只有一份副本在用）。"""
    with _PROJECT_LOCK:
        for ctx in PROJECTS.values():
            if engine_tutorial.is_tutorial_path(ctx.path):
                return ctx
    return None


@app.get("/api/tutorial")
def api_tutorial():
    """教程资源可不可用、副本在不在。**不回包内路径**。"""
    problems = engine_tutorial.validate_tutorial_resources()
    body: dict = {"available": not problems, "problems": problems}
    if not problems:
        meta = engine_tutorial.tutorial_metadata()
        ctx = _tutorial_ctx()
        body.update(
            tutorial_version=meta["tutorial_version"],
            metadata=meta,
            copy=engine_tutorial.copy_status(meta),
            project={"open": ctx is not None, "id": ctx.id if ctx else None},
        )
    resp = jsonify(body)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.post("/api/tutorial/open")
@_tutorial_operation()
def api_tutorial_open():
    """确保可写副本（缺文件就补）→ 走普通 `open_project()` → 回状态 + 元数据。"""
    body = request.get_json(silent=True) or {}
    try:
        tp = engine_tutorial.ensure_tutorial_copy()
    except engine_tutorial.TutorialError as exc:
        return _tutorial_error(exc)
    # 这次建的是一份全新的副本（第一次打开，或包内教程资源升级换了目录）：
    # 教程画布的自动保存槽位是按 document_id 定死的，它描述的是**上一份副本**
    # 里的排版——页面尺寸、面板摆放都可能已经不是这份资源的了（2026-09-13 把
    # 教程图幅从 80 mm 改到 65 mm 时抓到：旧槽位把面板按 1.19 倍摆回来，线宽
    # 检查全红）。副本目录都换了，进度本来就随目录走；槽位一并清掉，与重置同一处
    # 副本发布前已持久化清理意图；即使进程在发布与这里之间退出，下一次 ensure
    # 回 created=False 也会凭标记重试。只有清理成功才移除，避免旧槽位盖回新教程。
    cleanup_pending = engine_tutorial.cleanup_pending_path()
    try:
        if tp.created or cleanup_pending.exists():
            cleared = _clear_tutorial_local_state(
                _project_id(tp.path), tp.metadata, tp.path, strict=True
            )
            cleanup_pending.unlink()
        else:
            cleared = []
    except (OSError, engine_atomicio.AtomicWriteError):
        return _tutorial_error(
            engine_tutorial.TutorialError("tutorial_reset_incomplete", "旧教程排版没清掉")
        )
    except engine_tutorial.TutorialError as exc:
        return _tutorial_error(exc)
    try:
        status = open_project(str(tp.path), make_default=bool(body.get("default", True)))
    except engine_tutorial.TutorialError as exc:
        return _tutorial_error(exc)
    except (RuntimeError, OSError) as exc:
        return jsonify(
            {"error": str(exc), "code": "open_project_failed", "params": {"reason": str(exc)}}
        ), 400
    return jsonify(
        {
            "project": status,
            "tutorial": tp.metadata,
            "reset": False,
            "created": tp.created,
            "repaired": tp.repaired,
            "cleared": cleared,
        }
    )


#: 教程清槽位拿不到会话锁时的有界重试（次数 / 间隔秒）
_TUTORIAL_CLEAR_ATTEMPTS = 3
_TUTORIAL_CLEAR_PAUSE_S = 0.3


def _clear_tutorial_local_state(
    pid: str, meta: dict, project_path: Path | None = None, *, strict: bool = False
) -> list[str]:
    """重置时清掉数据目录里**只属于教程**的两样东西；别的项目一个字节不碰。

    * 教程画布的自动保存槽位（`document_id` 是元数据里定死的）；
    * 教程项目的写回基线 `baked_overrides/<项目 id>.json`——副本换成了原始 PDF，
      旧基线描述的是已经不存在的写回结果。
    项目内的 `tavottofile/`（画布、导出、版本历史）随目录整个换掉。
    全局 recent 不动（路径没变），遥测同意与 onboarding 状态不属于这里。
    另外（#715 PR-B，给了 `project_path` 时）：数据目录会话状态里教程项目的「上次开着的排版」
    与教程画布槽位的归属（`engine/layoutsession.py`）；不进返回的 `cleared`（那是文件名清单）。

    **槽位只在跨进程会话锁里删**（`delete_slot`）：绕过它删，另一个进程已通过 `slot_check` 的 `set_last`
    会发布一个指向已删文件的 durable last。拿不到锁就有界重试；仍不行**不删槽位**——`strict`（重置）
    抛 `TutorialError("tutorial_reset_incomplete")`（新副本已就位、旧排版没清掉，文案见 errors.json）让调用方如实报失败。
    """
    removed: list[str] = []
    slot = _autosave_path(str(meta["document_id"]))

    # 会话状态（#715 PR-B）：教程项目「上次开着的排版」与教程画布槽位的归属一并清掉——
    # 槽位删了，指向它的记录留着的话下次打开教程会报一份不存在的「找不到上次排版」。
    # 锁顺序：槽位的文档锁 → 会话锁（与自动保存 / DELETE / 清理同序，见 `_document_lock`）：
    # 记录与槽位在同一把文档锁里一起消失，并发的自动保存不会在两者之间把归属记回来
    def _unlink_slot() -> bool:
        try:
            slot.unlink()
        except FileNotFoundError:
            return True
        except OSError as exc:
            LOG.warning("重置教程：清不掉 %s（%s）", slot, exc)
            return False
        removed.append(slot.name)
        return True

    failure: OSError | None = None
    try:
        with _document_lock(slot):
            for attempt in range(_TUTORIAL_CLEAR_ATTEMPTS):
                try:
                    if not engine_layoutsession.delete_slot(slot.stem, _unlink_slot):
                        raise OSError("教程旧排版槽位未能删除")
                    if project_path is not None:
                        engine_layoutsession.forget_project(
                            engine_layoutsession.project_key(project_path),
                            [str(meta["document_id"])],
                        )
                    failure = None
                    break
                except OSError as exc:  # 会话锁拿不到：文件没动，稍后再试
                    failure = exc
                    if attempt + 1 < _TUTORIAL_CLEAR_ATTEMPTS:
                        time.sleep(_TUTORIAL_CLEAR_PAUSE_S)
    except engine_layoutsession.SessionStateUnavailable as exc:
        failure = exc  # 槽位的文档锁等不到：和会话锁等不到同一档，槽位没动
    if failure is not None:
        LOG.warning("重置教程：会话状态被占用，教程旧排版没清掉（%s）", failure)
        if strict:
            raise engine_tutorial.TutorialError(
                "tutorial_reset_incomplete",
                "旧教程排版没清掉：本机会话状态被另一个进程占用",
            )
    target = _baked_store().path_for(pid)
    try:
        target.unlink()
    except FileNotFoundError:
        pass
    except OSError as exc:
        LOG.warning("重置教程：清不掉 %s（%s）", target, exc)
    else:
        removed.append(target.name)
    return removed


@app.post("/api/tutorial/reset")
@_tutorial_operation()
def api_tutorial_reset():
    """重新开始教程：关掉打开着的教程项目 → 原子换成干净副本 → 重新打开。"""
    body = request.get_json(silent=True) or {}
    # 确认框里列给用户看的另存排版清单；带了就在教程锁内重核（不一致 → 409 tutorial_layouts_changed）。
    # 没带的是老前端（它没有清单确认这一步）：照旧重置，拒绝只会让它永远重置不了
    expected = body.get("expected_layouts")
    if expected is not None and not (
        isinstance(expected, list) and all(isinstance(n, str) for n in expected)
    ):
        return jsonify(
            {"error": "expected_layouts 必须是字符串数组", "code": "bad_request", "params": {}}
        ), 400
    try:
        meta = engine_tutorial.tutorial_metadata()
    except engine_tutorial.TutorialError as exc:
        return _tutorial_error(exc)
    ctx = _tutorial_ctx()
    was_default = ctx is not None and ctx.id == DEFAULT_PROJECT
    if ctx is not None:
        # `wait=True`：worker 子进程必须真的退出并释放文件，Windows 上
        # 否则下一步 rename 会撞上占用。
        close_project(ctx.id, wait=True)
    try:
        tp = engine_tutorial.ensure_tutorial_copy(reset=True, expected_layouts=expected)
    except engine_tutorial.TutorialError as exc:
        # 副本换不掉时旧副本仍在（tutorial 模块保证），把项目重新打开还给用户
        if ctx is not None and ctx.path.is_dir():
            try:
                open_project(str(ctx.path), make_default=was_default)
            except (RuntimeError, OSError):
                pass
        return _tutorial_error(exc)
    pid = _project_id(tp.path)
    try:
        try:
            cleared = _clear_tutorial_local_state(pid, meta, tp.path, strict=True)
            # 先前的首次打开若留了清理意图，本次重置已清掉同一个固定 ID 槽位。
            engine_tutorial.cleanup_pending_path().unlink(missing_ok=True)
        except OSError as os_exc:
            # 目录已换、项目还关着：任何漏出来的 I/O 错误都按「没清完」走恢复分支
            raise engine_tutorial.TutorialError(
                "tutorial_reset_incomplete", "旧教程排版没清掉"
            ) from os_exc
    except engine_tutorial.TutorialError as exc:
        # 副本已换成干净的，但旧排版槽位没清掉：如实报失败（前端按 code 显示 tutorial_reset_incomplete 的那句话，用户可以
        # 再点一次重置），把新副本重新打开还给用户；绝不在会话锁之外硬删槽位
        with contextlib.suppress(RuntimeError, OSError):
            open_project(str(tp.path), make_default=was_default or ctx is None)
        return _tutorial_error(exc)
    try:
        status = open_project(
            str(tp.path), make_default=bool(body.get("default", was_default or ctx is None))
        )
    except (RuntimeError, OSError) as exc:
        return jsonify(
            {"error": str(exc), "code": "open_project_failed", "params": {"reason": str(exc)}}
        ), 400
    return jsonify({"project": status, "tutorial": tp.metadata, "reset": True, "cleared": cleared})


@app.post("/api/project/refresh")
def api_project_refresh():
    """显式刷新当前项目的派生事实：registry 合并重载 + 素材快照 + 结构化 diff。

    **不执行任何用户脚本**（共享规则 §4）：静态 merge 只读 AST，素材 inventory
    只 `stat()`。要跑脚本请走显式的 `/api/registry/probe`。

    请求体只有一个 `reason`，且只认闭集里的值（未知归成 `manual`）——它进
    日志、进事件、以后还会进遥测维度，透传客户端字符串等于让外面往我们的
    指标里写自由文本。**项目由现有的 pj 认证决定**（`current_ctx()`），
    不接受客户端传路径。
    """
    body = request.get_json(force=True, silent=True) or {}
    ctx = current_ctx()
    return jsonify(refresh_project(ctx, reason=str(body.get("reason") or "")))


@app.get("/api/project/readiness")
def api_project_readiness():
    """当前项目每个素材的**接入状态**：能不能进图内编辑、卡在哪一步。

    只组合已有事实（注册表 + 静态 AST 报告 + 文件存在性 + 目录可写性），
    **不执行任何用户脚本、不 probe、不写盘、不发事件**（`engine/readiness.py`
    的边界）。项目由现有的 pj 认证决定（`current_ctx()`），未打开项目沿用
    `no_project`。

    注册表被手改坏、目录读不动这类情况**不是 500**：素材照常全部列出，
    状态降到 `layout_only` + `source_scan_unavailable`，项目级 `issues` 说
    发生了什么。丢掉所有素材才是真的帮倒忙——用户至少还能排版和导出。
    """
    ctx = current_ctx()
    resp = jsonify({**engine_readiness.compute(ctx), "generated_at": time.time()})
    # 就绪度按 fingerprint 判"变了没有"，别再让 HTTP 缓存插一脚
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _drive_roots() -> list[dict]:
    """Windows 的盘符根。

    以前浏览器从 home 起步、只能往下钻，`C:\\` 的 parent 又是它自己——
    等于**永远走不到 D 盘**。把盘符做成一层虚拟根目录就通了。
    """
    if os.name != "nt":
        return [{"name": "/", "path": "/"}]
    roots = []
    for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        d = f"{letter}:\\"
        try:
            if os.path.isdir(d):
                roots.append({"name": f"{letter}:", "path": d})
        except OSError:
            continue
    return roots


#: 常用起点：(稳定 id, 老前端回退用的显示名, 主目录下的文件夹名)。界面按 `id` 翻译
#: （`web/src/components/DirBrowser.tsx` 的 `shortcutLabel`，闭集 `ShortcutId` 严格同源，
#: `tests/test_ui_terminology.py` 对拍）；`name` 只给还不认识 `id` 的老前端。
#: 「文稿」是 macOS 访达里 Documents 的中文名——界面名词里没有「文档」（ADR 0001 2026-09-26 修订）。
BROWSE_SHORTCUTS = (
    ("desktop", "桌面", "Desktop"),
    ("documents", "文稿", "Documents"),
    ("downloads", "下载", "Downloads"),
)


def _browse_shortcuts() -> list[dict]:
    """常用起点。桌面/文稿/下载只在真实存在时给出（非英文系统上未必叫这个名字）。"""
    home = Path.home()
    out = [{"id": "home", "name": "主目录", "path": str(home)}]
    for sid, label, folder in BROWSE_SHORTCUTS:
        p = home / folder
        if p.is_dir():
            out.append({"id": sid, "name": label, "path": str(p)})
    return out


@app.get("/api/projects/browse")
def api_projects_browse():
    """服务器端目录列举（本地单用户应用的目录选择器；只列目录）。

    `path=@roots` 列驱动器/根，让 Windows 能横跨盘符；路径可由用户直接输入，
    所以不存在时要给出**最近的存在祖先**，别让人对着一句报错干瞪眼。
    """
    raw = (request.args.get("path") or "").strip()
    roots = _drive_roots()
    if raw in ("@roots", "@drives"):
        return jsonify(
            {
                "path": "@roots",
                "parent": None,
                "is_roots": True,
                "dirs": roots,
                "roots": roots,
                "shortcuts": _browse_shortcuts(),
            }
        )
    if not raw:
        raw = str(Path.home())
    try:
        p = Path(raw).expanduser()
        p = p.resolve() if p.exists() else Path(os.path.abspath(str(p)))
    except (OSError, ValueError):
        return jsonify({"error": "路径无效", "code": "invalid_path"}), 400
    if not p.is_dir():
        # 找一个还存在的祖先，前端可以一键跳过去继续找
        near = p
        while near != near.parent and not near.is_dir():
            near = near.parent
        return jsonify(
            {
                "error": f"目录不存在: {p}",
                "code": "dir_missing",
                "params": {"path": str(p)},
                "nearest": str(near) if near.is_dir() else None,
            }
        ), 400
    dirs = []
    try:
        for child in sorted(p.iterdir(), key=lambda c: c.name.lower()):
            if child.name.startswith("."):
                continue
            try:
                if not child.is_dir():
                    continue
            except OSError:  # 断开的网络驱动器 / 权限受限的符号链接
                continue
            dirs.append({"name": child.name, "path": str(child)})
    except PermissionError:
        return jsonify(
            {"error": f"无权限读取: {p}", "code": "permission_denied", "params": {"path": str(p)}}
        ), 403
    except OSError as exc:
        return jsonify(
            {"error": f"无法读取: {exc}", "code": "read_failed", "params": {"reason": str(exc)}}
        ), 400
    # 盘符根的上一级是「此电脑」那一层虚拟根，不是它自己
    parent = str(p.parent) if p != p.parent else ("@roots" if os.name == "nt" else None)
    body = {
        "path": str(p),
        "parent": parent,
        "is_roots": False,
        "dirs": dirs,
        "roots": roots,
        "shortcuts": _browse_shortcuts(),
        "writable": os.access(p, os.W_OK),
    }
    # 浏览器拖入 R / MATLAB 脚本拿不到路径：选完文件夹要先核「这里确有这个文件」再提议（只认叶子名）
    leaf = request.args.get("has_file")
    if leaf is not None:
        ok_leaf = (
            bool(leaf)
            and leaf == leaf.strip()
            and leaf not in (".", "..")
            and not any(c in leaf for c in "/\\\0")
        )
        try:
            body["has_file"] = bool(ok_leaf and (p / leaf).is_file())
        except OSError:
            body["has_file"] = False
    return jsonify(body)


# ------------------------- 脚本注册表 ---------------------------------------
# 「面板上没有 ⚡」几乎总是注册表的问题，而以前它只能靠手改 JSON 解决。
# 这三个端点把整条链路搬到界面上：看现状 → 重扫 → 跑一遍认领。
@app.get("/api/registry")
def api_registry():
    """当前注册表 + 静态扫描报告（谁已登记、谁在存图却没登记、有无冲突）。"""
    ctx = current_ctx()
    reg = ctx.registry.entries()
    try:
        rep = engine_discover.discover(ctx.path)
    except OSError as exc:
        return jsonify(
            {"error": f"扫描失败: {exc}", "code": "scan_failed", "params": {"reason": str(exc)}}
        ), 400
    registered_stems = {s for c in reg.values() for s in c["stems"]}
    candidates = []
    for script, info in sorted(rep["scripts"].items()):
        fresh = [s for s in info["stems"] if s not in registered_stems]
        # 已登记且没有新产物就不再列为「未登记」——包括那些静态解不出文件名的
        # 脚本（它们已经靠试运行登记过了，再列一遍只会自相矛盾）。需要重新
        # 探测时从「已登记」那一栏走。
        if script in reg and not fresh:
            continue
        candidates.append(
            {"script": script, **info, "new_stems": fresh, "registered": script in reg}
        )
    inventory = engine_probe.script_inventory(ctx.path, registered=set(reg))
    # 「已关联」与导入即扫描同一判据（`probe.linked_scripts`）：只在注册表里、一张能编辑的图都没有的不算（T13b）
    linked = engine_probe.linked_scripts(
        ctx.path, {script: list(c["stems"]) for script, c in reg.items()}
    )
    for item in inventory:
        item["linked"] = item["script"] in linked
    if engine_ai_data_gate.enabled():
        # 实验开关后面才加（关着时响应逐字不变）：v2 从数据生成的脚本带 `generated_from: {data, sheet}`（只给认出来源的条目加）
        engine_ai_data_overview.annotate_generated_from(ctx.path, inventory)
    return jsonify(
        {
            "source": ctx.registry.source(),
            "scripts": reg,
            "candidates": candidates,
            "conflicts": rep["conflicts"],
            # 项目内**全部**合理 .py（含 show-only 与基础设施脚本，
            # 各带稳定 reason code）：普通脚本不因静态分析解不出
            # 产物就从产品里消失，任意一条都可试运行。
            "all_scripts": inventory,
            # 加字段（老前端忽略）：项目内认得出语言的 R / MATLAB 脚本（ADR 0143 修订「项目内入口」）。
            # 独立于 `all_scripts`：它们不能“打开并运行”，不进运行环境探测 / 依赖准备 / 可运行脚本判据。
            "foreign_scripts": engine_foreignsource.inventory(Path(ctx.path)),
            # 加字段（老前端忽略）：项目内还没转成脚本的 Jupyter 笔记本（ADR 0179）。同样独立于 `all_scripts`：
            # 它们不是脚本，要先抽成同名 `.py`（`POST /api/notebook/extract`）才进脚本库的运行分组
            "notebook_scripts": engine_notebookscript.inventory(Path(ctx.path)),
        }
    )


@app.post("/api/registry/scan")
def api_registry_scan():
    """重跑静态扫描并合并进 tavotto_registry.json（现有条目永远优先）。

    内核就是统一刷新服务（`reason="registry"`）：这个端点只负责把结果翻译回
    它一直以来的那三个字段。**旧响应逐字保留**——RegistryDialog 读的是
    `changes.added_scripts.length`，换个形状等于让存量前端当场坏掉；新的
    结构化 diff 挂在 `refresh` 里另给。
    """
    ctx = current_ctx()
    result = refresh_project(ctx, reason="registry")
    return jsonify(
        {
            "changes": result["merge"],
            "conflicts": result["registry"]["conflicts"] or {},
            "scripts": ctx.registry.entries(),
            "refresh": result,
        }
    )


# 在跑的试运行：同一 (项目, 脚本) 同时只允许一个（素材库与 RegistryDialog
# 双入口并发点同一脚本时后端兜底）。value 是取消 Event——cancel 端点置位并
# 硬杀 worker，probe 循环据此把失败归类为 execution_cancelled 且不再试下一个
# entry。key 用 ctx.id（项目身份），与 SSE 的 pj 同一口径。
_PROBES: dict[tuple[str, str], threading.Event] = {}
#: 在跑的试运行各自的运行配置（T03；`_PROBES` 同一把锁）：取消要杀的是**这份配置**的会话，不是同脚本别的参数的
_PROBE_RUNS: dict[tuple[str, str], object] = {}
#: 在跑的试运行最近一次取到的会话与所有权 `(worker, owned)`（T09b；`_PROBES` 同一把锁）：取消按 owner 只关
#: 这次试运行自己建的那条——渲染路 / 准备会话此刻在同一个池键上的会话一根手指不碰（ADR 0116 §三）
_PROBE_OWNERS: dict[tuple[str, str], tuple[object, bool | None]] = {}
_PROBES_LOCK = threading.Lock()


def _resolve_project_script(ctx: "ProjectCtx", raw: str):
    """用户给的脚本路径 → 项目相对 POSIX 路径；不行就回现成的拒绝响应。回 `(script, None)` 或 `(None, 响应)`。

    `/api/registry/probe` 与准备会话的 `script` 目标共用这一份：这两个入口都会真的执行代码，越权必须挡死。
    三种拒绝各有稳定 code（前端按码换文案）；判据一律在 **realpath 之后**——`..` 回溯、symlink/junction
    指到项目外、项目外绝对路径都在 resolve 那一步现出原形，逐条模式匹配防不完。
    """
    # 只允许跑项目目录内的 .py
    if not raw:
        return None, (
            jsonify(
                {
                    "error": f"脚本不存在: {raw}",
                    "code": "script_not_found",
                    "params": {"script": raw},
                }
            ),
            404,
        )
    root = ctx.path.resolve()
    resolved = engine_projectenv.contained_path(root, raw)
    if resolved is None:
        return None, (
            jsonify(
                {
                    "error": f"脚本路径在项目目录之外: {raw}",
                    "code": "script_path_outside_project",
                    "params": {"script": raw},
                }
            ),
            400,
        )
    # Filesystem sinks use only the common sanitizer's returned path; duplicating
    # containment checks here also obscures the barrier from CodeQL.
    target = Path(resolved)
    if target.suffix.lower() != ".py" or target.is_dir():
        return None, (
            jsonify(
                {
                    "error": f"不是可试运行的 .py 脚本: {raw}",
                    "code": "unsupported_script_type",
                    "params": {"script": raw},
                }
            ),
            400,
        )
    if not target.is_file():
        return None, (
            jsonify(
                {
                    "error": f"脚本不存在: {raw}",
                    "code": "script_not_found",
                    "params": {"script": raw},
                }
            ),
            404,
        )
    # 注册表键 = 项目相对路径（POSIX）——与清单 / 静态起草同一种写法
    return target.relative_to(root).as_posix(), None


def _register_probed_execution(ctx, script, result, worker, execution_id, *, cost="medium"):
    # Only the registry publication is serialized with refresh. User execution
    # and figure capture remain outside this lock.
    with engine_refresh.publishing_execution(ctx, worker, execution_id) as on_registered:
        return engine_probe.register_probed(
            ctx.path, script, result, cost=cost, on_registered=on_registered
        )


@app.post("/api/registry/probe")
def api_registry_probe():
    """试运行一个脚本，按**真实产出**的文件名登记 stem。

    静态解不出文件名的脚本（stem 来自数据目录 / 命令行）只有这条路。
    脚本跑得起来 = 能参数化，不用再让用户手改 JSON 猜自己该写什么。
    同步阻塞：冷启动秒级到分钟级；取消走 POST /api/registry/probe/cancel
    （置取消标志 + 硬杀该脚本的 worker 会话，本请求随即以
    execution_cancelled 返回）。SSE `probe.started` 在执行真正开始前发出
    （前端状态机的 starting_runtime → running 边界）。
    """
    ctx = current_ctx()
    body = request.get_json(force=True)
    script, rejected = _resolve_project_script(ctx, str(body.get("script") or "").strip())
    if rejected is not None:
        return rejected
    # T03：用户给的精确 argv（字符串数组，空 = 不带参数）。校验 + 登记一次做完；坏的当场 400，不截断不"修"
    if "run_config" in body:
        # 答案管理重跑的是那一条答案的配置，不是此刻参数编辑器里的草稿。null 显式选无参数。
        ref = body["run_config"]
        if (
            "argv" in body
            or "argv_sensitive" in body
            or (ref is not None and not isinstance(ref, str))
        ):
            return jsonify(
                {"error": "run_config 不能与 argv 混用且必须是引用或 null", "code": "bad_request"}
            ), 400
        run = engine_runconfig.selection(ctx.path, ref, script=script) if ref is not None else None
    else:
        run = engine_runconfig.selection_for(
            ctx.path, script, body.get("argv"), sensitive=bool(body.get("argv_sensitive"))
        )
    key = (ctx.id, script)
    cancel_ev = threading.Event()
    with _PROBES_LOCK:
        if key in _PROBES:
            return jsonify(
                {
                    "error": f"该脚本已有一次试运行在进行中: {script}",
                    "code": "probe_in_progress",
                    "params": {"script": script},
                }
            ), 409
        _PROBES[key] = cancel_ev
        _PROBE_RUNS[key] = run
    attempt_id = f"run-{uuid.uuid4().hex}"
    started = time.monotonic()

    acquired_workers = []

    def note_owner(worker, owned):
        acquired_workers.append(worker)
        with _PROBES_LOCK:
            if _PROBES.get(key) is cancel_ev:
                _PROBE_OWNERS[key] = (worker, owned)

    result = {"registered": False, "stems": []}
    failure_response = None
    try:
        sse_publish("probe.started", {"pj": ctx.id, "script": script})
        result = engine_probe.probe_and_register(
            ctx.path,
            script,
            cost=str(body.get("cost") or "medium"),
            should_cancel=cancel_ev.is_set,
            on_acquired=note_owner,
            register_result=lambda result, worker, execution: _register_probed_execution(
                ctx,
                script,
                result,
                worker,
                execution,
                cost=str(body.get("cost") or "medium"),
            ),
            **({"run": run} if run is not None else {}),
        )
        if result.get("registered"):
            # 每张捕获图当场物化进 runtime cache（复制热 worker 已写好的预览
            # SVG + 描述符——不触发第二次执行）。重开文档时的首帧占位靠它。
            # **在刷新之前**：刷新会发 `registry.changed`，前端收到就去取 runtime
            # 清单与预览，那时 cache 里得已经有东西。
            # 刚分开登记的图（ADR 0162）：这次执行里还叫原名，不物化（第一次打开时按登记图名重跑）
            if not result.get("stem_aliases_added"):
                _materialize_runtime(
                    script,
                    result.get("entry") or "",
                    result.get("descriptors") or [],
                    remap_generation=result.get("remap_generation"),
                    run=run,
                )
            # 磁盘面板重跑该用哪份配置：这次明确运行用的（无参数 = 清掉旧的）
            # 同一事务里清掉该脚本旧的启动记录（这条旧路径没有回执，不产生新记录）：否则 A 先经准备会话成功、
            # B 再经这里成功，旧记录 A 会冒充「最近成功」
            engine_runconfig.commit_success(
                ctx.path,
                script,
                None,
                default_config_id=run.config_id if run is not None else None,
                update_default=True,
            )
            # probe 已经把结果写进注册表了（`probe.probe_and_register` → `discover.register`），
            # 这里只要重装 + 发事件：再跑一遍静态扫描既慢，又会把刚刚按**真实产出**
            # 裁决好的归属重新掀一遍。
            refresh_project(ctx, reason="probe", allow_static_merge=False)
    except Exception as exc:  # noqa: BLE001 — 保留原异常响应，同时给终局补上诊断引用
        # 复用 Flask 已登记的处理器，保留 RefreshError 的 400 等既有契约；
        # 快照只取稳定错误码，异常文字仍留在原错误响应，不进入可分享的投影。
        failure_response = app.make_response(app.handle_user_exception(exc))
        failure_body = failure_response.get_json(silent=True)
        failure_code = failure_body.get("code") if isinstance(failure_body, dict) else None
        result = {
            **result,
            "error": {"code": failure_code or "internal_error"},
        }
    finally:
        for acquired_worker in acquired_workers:
            result.update(_svg_execution_result(acquired_worker))
        with _PROBES_LOCK:
            _PROBES.pop(key, None)
            _PROBE_RUNS.pop(key, None)
            _PROBE_OWNERS.pop(key, None)
    # 这次运行里每一问的去向（T08）：只给任务诊断的白名单投影，不进响应体（响应形状不变）
    input_facts = result.pop(engine_probe.INPUT_FACTS_KEY, None)
    # 失败（和成功）那一次的现场冻结成一份小快照（T04）：界面凭 `diagnostic.ref` 一键取回，之后的重试是新的 attempt
    engine_taskdiag.STORE.record(
        ctx.id,
        engine_taskdiag.KIND_SCRIPT_RUN,
        attempt_id,
        engine_probe.diagnostic_projection(
            result,
            attempt_id=attempt_id,
            argv_count=len(run.argv) if run is not None else 0,
            run_config=run.config_id if run is not None else None,
            elapsed_ms=round((time.monotonic() - started) * 1000),
            input_facts=input_facts,
        ),
        outcome=engine_probe.outcome_of(result),
        failed=engine_probe.outcome_of(result) == engine_probe.OUTCOME_ERROR,
        subject={("script", script)},
    )
    diagnostic = {"kind": engine_taskdiag.KIND_SCRIPT_RUN, "ref": attempt_id}
    if failure_response is not None:
        failure_body = failure_response.get_json(silent=True)
        if isinstance(failure_body, dict):
            failure_response.set_data(
                app.json.dumps(
                    {
                        **failure_body,
                        **{k: v for k, v in result.items() if k == "figure_snapshot_invalidation"},
                        "diagnostic": diagnostic,
                    }
                )
            )
        else:
            # HTTPException / 自定义处理器的非对象响应保持原样，引用由响应头取回。
            failure_response.headers["X-Tavotto-Diagnostic-Ref"] = attempt_id
        return failure_response
    return jsonify({**result, "diagnostic": diagnostic})


@app.post("/api/registry/probe/cancel")
def api_registry_probe_cancel():
    """取消一个在跑的试运行：置取消标志并**当场硬杀这次试运行自己建的** worker 会话。

    「取消」必须真正终止工作（Session 5 反证 #3）：只置标志的话，阻塞在
    build 里的慢脚本会一直跑到超时。`pool.force_cancel` 直接 kill 子进程，
    阻塞中的 probe 请求随即拿到 EOF → execution_cancelled。幂等：没有在跑
    的返回 `{cancelling: false}`——「取消」与「跑完」天然赛跑，输了不是错误
    （跑完的照常登记，probe_and_register 的注释写明了这条语义）。

    **按 owner**（T09b，ADR 0116 §三）：杀的是这次试运行取到的那一条（`expected_worker`），不是此刻池键上的随便哪条——
    试运行换入口之间渲染路可能已在同一个键上起了自己的会话。那条是别人的（`owned is False`：试运行取到的是渲染路正在用的
    同键会话）就不碰，只置标志；还没取到会话时同样只置标志，取到那一刻由 `probe` 按同一规则处理。顺序：**先置标志、再读
    所有权**——与 probe 那一侧「先记所有权、再看标志」配成对，两边至少有一边看得见对方。
    """
    ctx = current_ctx()
    body = request.get_json(force=True)
    script = str(body.get("script") or "").strip()
    key = (ctx.id, script)
    # 取消标志与运行配置必须在**同一把锁**里一起取：分两次加锁的话，带参数的试运行恰好在两次之间收尾
    # （finally 把两张表都删了），run 会被读成 None，force_cancel 就打到同脚本无参数的 worker 上，
    # 误杀别的面板的活会话。条目已经不在了 = 输了赛跑，按「没有在跑的」返回，什么也不杀。
    with _PROBES_LOCK:
        ev = _PROBES.get(key)
        run = _PROBE_RUNS.get(key)
    if ev is None:
        return jsonify({"cancelling": False})
    ev.set()  # 先置标志再杀：probe 醒来时答案已经在了
    with _PROBES_LOCK:
        owner = _PROBE_OWNERS.get(key) if _PROBES.get(key) is ev else None
    if owner is not None and owner[1] is not False:
        worker = owner[0]
        if not engine_pool.force_cancel(
            script,
            str(ctx.path),
            expected_worker=worker,
            **({"run": run} if run is not None else {}),
        ):
            worker.force_kill()  # 已经不在池里（被换掉 / 摘掉）却仍是这次在等的那条：只杀它，不碰替换者
    return jsonify({"cancelling": True})


# ------------------------- 脚本 input() 的作答与答案管理（ADR 0099） -----------
def _script_input_pending_of(ctx: "ProjectCtx", pending_id: str):
    """这一问是不是**本项目**的。别的项目的 id 一律当作不存在（404），不跨项目作答。"""
    p = engine_inputbroker.get_pending(pending_id)
    if p is None:
        return None
    try:
        same = Path(p.project_root).resolve() == ctx.path.resolve()
    except OSError:
        same = False
    return p if same else None


def _script_input_gone():
    return jsonify({"error": "这一问已经不在等待作答了", "code": "script_input_not_pending"}), 404


@app.post("/api/script_input/listen")
def api_script_input_listen():
    """能答题的事件流报「我此刻在看这个项目」（项目取请求的 pj，与其它端点同一个出处）。流不存在 → 404。"""
    ctx = current_ctx()
    stream_id = str((request.get_json(force=True) or {}).get("stream_id") or "")
    with _answerer_lock:
        if stream_id not in _answerer_streams:
            return jsonify({"error": "事件流已经断开", "code": "script_input_stream_gone"}), 404
        _answerer_streams[stream_id] = ctx.id
    return jsonify({"ok": True})


@app.post("/api/script_input/answer")
def api_script_input_answer():
    """界面作答：`{id, answer}`，或 `{id, eof: true}`（「结束输入」）。答案按项目记住（getpass 的除外）。"""
    ctx = current_ctx()
    body = request.get_json(force=True) or {}
    pending_id = str(body.get("id") or "")
    if _script_input_pending_of(ctx, pending_id) is None:
        return _script_input_gone()
    eof = bool(body.get("eof"))
    answer = body.get("answer")
    if not eof and not isinstance(answer, str):
        return jsonify({"error": "answer 必须是字符串", "code": "bad_request"}), 400
    try:
        done = engine_inputbroker.answer(pending_id, None if eof else answer, eof=eof)
    except ValueError as exc:
        return jsonify({"error": str(exc), "code": "script_input_invalid"}), 400
    if done is None:
        return _script_input_gone()
    return jsonify({"ok": True})


@app.post("/api/script_input/stop")
def api_script_input_stop():
    """「停止脚本」：不再等这一问，并当场硬杀这条会话（与试运行的取消同一条路：`pool.force_cancel`）。"""
    ctx = current_ctx()
    body = request.get_json(force=True) or {}
    p = _script_input_pending_of(ctx, str(body.get("id") or ""))
    if p is None:
        return _script_input_gone()
    engine_inputbroker.discard(p.id, "stopped")
    # 正在试运行的话先置取消标志：那条请求随即以 execution_cancelled 落地（与试运行的取消同一语义）
    with _PROBES_LOCK:
        ev = _PROBES.get((ctx.id, p.script))
    if ev is not None:
        ev.set()
    engine_pool.force_cancel_input(p.directory, str(ctx.path))
    return jsonify({"ok": True})


def _script_answers_payload(ctx: "ProjectCtx") -> dict:
    root = ctx.path
    try:
        location = engine_scriptanswers.answers_path(root).resolve().relative_to(root.resolve())
        where = location.as_posix()
    except (OSError, ValueError):
        where = ""
    pending = [
        p.event_payload()
        for p in engine_inputbroker.pending()
        if _script_input_pending_of(ctx, p.id) is not None
    ]
    return {"scripts": engine_scriptanswers.load(root), "location": where, "pending": pending}


@app.get("/api/script_input/answers")
def api_script_input_answers():
    """这个项目记住的全部答案 + 此刻还在等作答的问（界面重连后据此把对话框接回来）。"""
    return jsonify(_script_answers_payload(current_ctx()))


def _after_script_answers_changed(ctx: "ProjectCtx", script: str) -> None:
    """答案变了必须重跑（ADR 0099 §七）：作废热会话 + `panel.file_changed`（reason=script_input）。
    执行转录的作废不在这里——它必须**先于**答案提交（见 `api_script_input_answers_update`）。"""
    engine_pool.invalidate(script, str(ctx.path))
    _script_change_handler(ctx, "script_input")([script])


@app.post("/api/script_input/answers")
def api_script_input_answers_update():
    """答案管理：index + run_config（缺省 / null = 无参数）只改 / 删一条；
    仅 `{script, forget: true}` 明确删除整个脚本的答案。"""
    ctx = current_ctx()
    body = request.get_json(force=True) or {}
    script = str(body.get("script") or "")
    index = body.get("index")
    ref = body.get("run_config")
    if "forget" in body and not isinstance(body["forget"], bool):
        return jsonify({"error": "forget 必须是布尔值", "code": "bad_request"}), 400
    if "index" in body and (not isinstance(index, int) or isinstance(index, bool)):
        return jsonify({"error": "index 必须是整数", "code": "bad_request"}), 400
    if ref is not None and (not isinstance(ref, str) or not ref):
        return jsonify({"error": "run_config 必须是非空引用或 null", "code": "bad_request"}), 400
    if "run_config" in body and index is None:
        return jsonify({"error": "指定 run_config 时需要 index", "code": "bad_request"}), 400
    if not script or script not in engine_scriptanswers.load(ctx.path):
        return jsonify({"error": "这个脚本没有记住的答案", "code": "script_input_not_found"}), 404
    answer = body.get("answer")
    if not body.get("forget") and (index is None or not isinstance(answer, str)):
        return jsonify({"error": "需要 index 与 answer", "code": "bad_request"}), 400
    # 改 / 删答案是「明确要用新答案重算」（T08）：旧转录必须**先**失效、再提交答案——转录写不动（Windows 上
    # 读者 / 杀软挡住 os.replace）就整个操作失败、答案原样不动；反过来会留下「项目是新答案、转录还是旧答案」，
    # 冷重放静默用旧值。先失效的代价只是冷重放回到「项目答案 + 上下文匹配」，永远不会套错。
    try:
        engine_inputtranscript.forget(ctx.path, script, run_config=ref, all_configs=index is None)
    except OSError as exc:
        return jsonify(
            {
                "error": f"无法作废这个脚本的旧执行记录，答案没有改动：{exc}",
                "code": "script_input_transcript_failed",
            }
        ), 500
    changed = False
    invalid: str | None = None
    try:
        if body.get("forget"):
            changed = engine_scriptanswers.forget(ctx.path, script, index, run_config=ref)
        else:
            try:
                changed = engine_scriptanswers.update(
                    ctx.path, script, index, answer, run_config=ref
                )
            except ValueError as exc:
                invalid = str(exc)
    finally:
        # 转录已先作废：答案提交抛错也要作废热池并发事件，热 worker 不能还握着旧答案跑出的会话
        _after_script_answers_changed(ctx, script)
    if invalid is not None:
        return jsonify({"error": invalid, "code": "script_input_invalid"}), 400
    if not changed:
        return jsonify({"error": "没有这一条答案", "code": "script_input_not_found"}), 404
    return jsonify(_script_answers_payload(ctx))


# ------------------------- Runtime Figure 素材（ADR 0013） -------------------
@app.get("/api/runtime/assets")
def api_runtime_assets():
    """素材库「图」区的 RuntimeFigureAsset 清单（**只读，绝不执行脚本**）。

    清单语义在 `runtimeasset.list_assets`（唯一实现）：注册表里磁盘无原件
    的 (script, stem) 各成一条；有原件的是 FileAsset，归 /api/panels。
    """
    ctx = current_ctx()
    return jsonify(
        {
            "assets": engine_runtimeasset.list_assets(
                ctx.path, ctx.registry, worker_python=engine_pool.find_worker_python
            )
        }
    )


@app.post("/api/runtime/status")
def api_runtime_status():
    """一个 runtime 素材的 stale 状态与 cache 可用性。

    请求体：`{id, source?}`。`source` 是文档里持久化的描述块（{script, stem,
    …}），注册表条目已被删除时用它兜底——但 fail closed：重算出的 asset id
    必须与请求的一致，对不上按未知处理（绝不把 override 套到猜出来的脚本）。
    **这个端点只读磁盘与注册表，绝不执行脚本**（lazy 生命周期的看护点）。
    """
    ctx = current_ctx()
    body = request.get_json(force=True)
    rel_id = str(body.get("id") or "")
    if not engine_runtimeasset.is_runtime_id(rel_id):
        return jsonify(
            {
                "error": f"不是 runtime 素材 id: {rel_id}",
                "code": "runtime_asset_unknown",
                "params": {"id": rel_id},
            }
        ), 400
    source = body.get("source") if isinstance(body.get("source"), dict) else None
    status = engine_runtimeasset.stale_status(
        ctx.path, rel_id, ctx.registry, source=source, worker_python=engine_pool.find_worker_python
    )
    if status["status"] is None:
        return _runtime_asset_unknown(rel_id)
    # **上一次这张图是怎么产生的**（ADR 0021 §9）。界面靠它在重开文档时就说得出
    # 「这张图来自一条 native 会话」——而不是等用户点进图内编辑、撞上一条 409
    # 才知道。判据与渲染路由同一个出处（`enginesession.profile_of`），不另立
    # 一份：两份判据迟早会在某个边角上分叉，而分叉的那一侧会显示成"能编辑"。
    return jsonify(
        {
            "id": rel_id,
            "execution_profile": engine_enginesession.profile_of(ctx.path, rel_id),
            **status,
        }
    )


@app.get("/api/runtime/preview")
def api_runtime_preview():
    """materialized cache 里的预览 SVG（重开文档的首帧占位）。

    cache 是可删除可重建的派生物：404 只表示「还没物化 / 已被清理」，
    前端据此显示占位并等 lazy build——不是错误路径，别当错误弹出来。
    """
    ctx = current_ctx()
    rel_id = request.args.get("id", "")
    if not engine_runtimeasset.is_runtime_id(rel_id):
        return jsonify(
            {
                "error": f"不是 runtime 素材 id: {rel_id}",
                "code": "runtime_asset_unknown",
                "params": {"id": rel_id},
            }
        ), 400
    path = engine_runtimeasset.preview_path(ctx.path, rel_id)
    if path is None:
        return jsonify(
            {
                "error": "该运行时素材尚未物化预览（重新运行后生成）",
                "code": "runtime_cache_missing",
                "params": {"id": rel_id},
            }
        ), 404
    resp = send_file(path, mimetype="image/svg+xml")
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.post("/api/runtime/preview")
def api_runtime_preview_for_state():
    """**这个文档状态**的预览 SVG（重开文档的首帧占位 / 导出预览的退路）。

    请求体 `{id, patches}`，`patches` 是面板此刻的 overrides。GET 版给的是「最近一次渲染」，
    不是任何特定状态的预览——前端撤销回一个它自己已有的变体时不会再发渲染请求，「最近一次」
    就停在撤销前（QA-WIN-21）。这里按 patches 的内容哈希取变体：

    * 命中 → 200，`X-Tavotto-Preview-Exact: 1`，就是这个状态画出来的那份；
    * 没命中但有「最近一次」→ 200，`X-Tavotto-Preview-Exact: 0`：**画面不是这个状态**，
      调用方必须标「近似预览」，不得当成当前状态的图（变体被淘汰、旧 cache 配有 overrides 的状态
      都落这里；判据全在 `runtimeasset.preview_for_state`）；
    * cache 不存在 → 404 `runtime_cache_missing`，与 GET 同一语义。

    只读，绝不执行脚本。
    """
    ctx = current_ctx()
    body = request.get_json(force=True, silent=True) or {}
    rel_id = str(body.get("id") or "")
    if not engine_runtimeasset.is_runtime_id(rel_id):
        return jsonify(
            {
                "error": f"不是 runtime 素材 id: {rel_id}",
                "code": "runtime_asset_unknown",
                "params": {"id": rel_id},
            }
        ), 400
    patches = body.get("patches", [])
    if not isinstance(patches, list):
        return jsonify({"error": "patches 必须是数组", "code": "invalid_patches"}), 400
    digest = _variant_hash(patches)
    if digest is None:
        return jsonify({"error": "patches 不合法", "code": "invalid_patches"}), 400
    path, exact = engine_runtimeasset.preview_for_state(ctx.path, rel_id, digest)
    if path is None:
        return jsonify(
            {
                "error": "该运行时素材尚未物化预览（重新运行后生成）",
                "code": "runtime_cache_missing",
                "params": {"id": rel_id},
            }
        ), 404
    resp = send_file(path, mimetype="image/svg+xml")
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Tavotto-Preview-Exact"] = "1" if exact else "0"
    return resp


@app.post("/api/runtime/remove")
def api_runtime_remove():
    """素材库「从素材中移除」：脚本已不在磁盘上的 runtime 素材，摘掉它的登记与物化 cache。

    请求体：`{id, used_ids}`；`used_ids` 是调用方当前画布 / 排版里全部面板的 fileId（文档状态在前端，
    后端自己看不见）。只动 `tavotto_registry.json`（经 `discover.unregister_stem` 的原子写）与
    `data_dir()` 下的 cache，**绝不删除或改动用户的任何文件**。拒绝：
    404 `runtime_asset_unknown`（不是 / 解析不到）、409 `runtime_asset_source_present`（脚本还在，
    这不是孤儿）、409 `runtime_asset_in_use`（画布在用这张图，含它的运行配置变体）。
    """
    ctx = current_ctx()
    body = request.get_json(force=True)
    rel_id = str(body.get("id") or "")
    if not engine_runtimeasset.is_runtime_id(rel_id):
        return jsonify(
            {
                "error": f"不是 runtime 素材 id: {rel_id}",
                "code": "runtime_asset_unknown",
                "params": {"id": rel_id},
            }
        ), 400
    status = engine_runtimeasset.stale_status(
        ctx.path, rel_id, ctx.registry, worker_python=engine_pool.find_worker_python
    )
    if status["status"] is None or not status["registered"]:
        return _runtime_asset_unknown(rel_id)
    if status["status"] != engine_runtimeasset.STALE_MISSING_SOURCE:
        resp = jsonify(
            {
                "error": f"脚本还在磁盘上，不能从素材中移除: {rel_id}",
                "code": "runtime_asset_source_present",
                "params": {},
            }
        )
        resp.status_code = 409
        return resp
    script, stem = status["script"], status["stem"]
    # 与 /api/layouts 同一来源：tavottofile/、旧项目 canvases/、数据目录 layouts/ 以后加了新位置也自动纳入
    layout_dirs = _layout_read_dirs()
    if engine_runtimeasset.uses_stem(
        body.get("used_ids"), ctx.registry, script, stem
    ) or engine_runtimeasset.saved_layouts_use_stem(layout_dirs, ctx.registry, script, stem):
        resp = jsonify(
            {
                "error": f"画布中正在使用这张图，不能移除: {rel_id}",
                "code": "runtime_asset_in_use",
                "params": {},
            }
        )
        resp.status_code = 409
        return resp
    try:
        # 先删 cache 再摘登记会让"登记还在、cache 没了"的中间态被别人看到；反过来中间态是
        # "登记没了、cache 残留"，cache 本来就是可删的派生物（prune_cache 会收），所以先摘登记。
        engine_discover.unregister_stem(ctx.path, script, stem)
    except (OSError, RuntimeError) as exc:
        return jsonify(
            {"error": str(exc), "code": "registry_update_failed", "params": {"reason": str(exc)}}
        ), 400
    engine_runtimeasset.drop_stem_caches(ctx.path, script, stem)
    refresh_project(ctx, reason="registry", allow_static_merge=False)
    return jsonify({"removed": True, "id": rel_id})


#: 「接回挪走的脚本」候选清单最多列多少个项目脚本（手选用）；内容比对也只看这么多个
RELINK_MAX_SCRIPTS = 2000


@app.get("/api/registry/relink-candidates")
def api_registry_relink_candidates():
    """注册表指着的脚本不在了（ADR 0211 第一期 6）：项目里哪一份可以接回去。

    `?script=<注册表里那个脚本键>`。回 `{script, missing, fingerprint, matches, scripts}`：

    * `missing`：这个脚本确实登记着、文件确实不在。不是这种情况其余字段都空（界面不给接回的出口）；
    * `fingerprint`：登记里有没有内容指纹（`sha256`）。老登记没有；
    * `matches`：项目里**字节完全相同**的脚本（与指纹逐字比，不按文件名或修改时间猜，ADR 0027 §5）。恰好一个时
      界面给「接到 …」一键接回，多个 / 没有就交给用户选；
    * `scripts`：项目里全部 .py（手选「其他脚本」用，项目相对路径）。

    只读：不写注册表、不跑脚本。接回本身走现有的试运行登记——跑成了才改登记（`/api/registry/probe`）。"""
    ctx = current_ctx()
    # 上一次接回停在两步之间（关了页面）：按注册表此刻的事实收尾，不留带过去又没用上的参数
    engine_scriptrelink.settle_stale(ctx.path, abort=False)
    asked = str(request.args.get("script") or "").replace("\\", "/").strip()
    empty = {"script": asked, "missing": False, "fingerprint": False, "matches": [], "scripts": []}
    script = _registered_script_key(ctx, asked)
    if script is None:
        return jsonify(empty)
    root = Path(ctx.path)
    if engine_registry.script_fingerprint(root, script) is not None or (root / script).exists():
        return jsonify(empty)
    fingerprint = ctx.registry.fingerprint_of(script)
    try:
        paths = engine_discover.iter_all_scripts(root)[:RELINK_MAX_SCRIPTS]
    except OSError:
        paths = []
    scripts = sorted(
        {engine_discover.rel_key(p, root) for p in paths} - {script},
        key=lambda rel: (rel.count("/"), rel),
    )
    matches = (
        [rel for rel in scripts if engine_registry.script_fingerprint(root, rel) == fingerprint]
        if fingerprint
        else []
    )
    resp = jsonify(
        {
            "script": script,
            "missing": True,
            "fingerprint": bool(fingerprint),
            "matches": matches,
            "scripts": scripts,
        }
    )
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _registered_script_key(ctx, asked: str) -> str | None:
    """请求里点名的脚本 → 注册表里**那一个键本身**（不是请求里的字符串）；没登记 → None。

    之后拼路径只用注册表自己的键：请求值只拿来比对，不进路径表达式。"""
    if not asked:
        return None
    return next((key for key in ctx.registry.all_scripts() if key == asked), None)


def _relink_pair(ctx) -> tuple[str, str] | tuple[None, object]:
    """`{from, to}` → (注册表里那个已经不在的脚本, 项目里要接上的那份)；不成立回 (None, 拒绝响应)。"""
    body = request.get_json(silent=True) or {}
    old = _registered_script_key(ctx, str(body.get("from") or "").replace("\\", "/").strip())
    if old is None or (Path(ctx.path) / old).exists():
        return None, (jsonify({"error": "不是一个挪走了的登记脚本", "code": "bad_request"}), 400)
    new, rejected = _resolve_project_script(ctx, str(body.get("to") or "").strip())
    if rejected is not None:
        return None, rejected
    return old, new


@app.post("/api/registry/relink/prepare")
def api_registry_relink_prepare():
    """接回挪走的脚本之前（ADR 0211 第一期 6）：把旧脚本键下的运行配置 / 答案 / 输入转录复制到新脚本键下（待办），
    验证试跑用它们。回 `{run_config: 新的默认配置引用 | null, carried}`；只有接回成功（`finish`）才算数。
    运行许可 / 解释器信任不带。带不过去（读不出 / 新键下已有状态）就回 `run_config: null`，照常无参数试跑。"""
    ctx = current_ctx()
    old, new = _relink_pair(ctx)
    if old is None:
        return new
    try:
        out = engine_scriptrelink.prepare(ctx.path, old, new)
    except (OSError, ValueError, engine_runconfig.RunConfigError):
        LOG.warning("接回脚本：带参数失败，照常无参数试跑", exc_info=True)
        out = {"run_config": None, "carried": False}
    return jsonify(out)


@app.post("/api/registry/relink/finish")
def api_registry_relink_finish():
    """接回的终局（ADR 0211 第一期 6）：`ok` 且新脚本确实认领了图 → 带过来的状态留下；否则原样撤销，新键下不留残留。"""
    ctx = current_ctx()
    old, new = _relink_pair(ctx)
    if old is None:
        return new
    body = request.get_json(silent=True) or {}
    try:
        result = engine_scriptrelink.finish(ctx.path, old, new, ok=body.get("ok") is True)
    except (OSError, ValueError, engine_runconfig.RunConfigError):
        LOG.warning("接回脚本：收尾失败（下次接回时再收）", exc_info=True)
        return _session_unavailable()
    return jsonify({"ok": True, "result": result})


@app.put("/api/registry")
def api_registry_write():
    """手工裁决：直接写一条脚本的 stem 归属（冲突仲裁、改 entry/cost）。"""
    ctx = current_ctx()
    body = request.get_json(force=True)
    script = str(body.get("script") or "").strip()
    if not script:
        return jsonify({"error": "缺少脚本名", "code": "script_name_missing"}), 400
    entry = str(body.get("entry") or "main")
    if not engine_registry.valid_entry(entry):
        return jsonify(
            {"error": f"entry 非法: {entry}", "code": "invalid_entry", "params": {"entry": entry}}
        ), 400
    stems = [str(s).strip() for s in (body.get("stems") or []) if str(s).strip()]
    # `append`：把这几个 stem **并进**这个脚本已有的归属，而不是整条换掉。
    # 「把这一张图接到这个脚本上」必须走它——一个脚本产出多张图是常态，
    # 整条替换会让同一个脚本的其它图当场失去编辑入口，而用户只点了一张。
    append = bool(body.get("append"))
    try:
        engine_discover.register(
            ctx.path,
            script,
            stems,
            entry=entry,
            # **空串不是 "medium"**：`register` 拿空串时保留磁盘上原来那个值。
            # 在这里补一个默认，等于每次改归属都把用户设过的 light/heavy
            # 悄悄改回 medium（而请求里根本没提 cost 这件事）。
            cost=str(body.get("cost") or ""),
            notes=str(body.get("notes") or ""),
            append=append,
        )
    except (OSError, RuntimeError) as exc:
        return jsonify(
            {"error": str(exc), "code": "registry_update_failed", "params": {"reason": str(exc)}}
        ), 400
    # 手工裁决就是权威，写完只要重装 + 发事件；再跑一遍静态扫描会把用户刚
    # 裁决完的归属重新掀一遍（那正是他点这个按钮要解决的事）。
    refresh_project(ctx, reason="registry", allow_static_merge=False)
    return jsonify({"scripts": ctx.registry.entries()})


@app.patch("/api/project/settings")
def api_project_settings():
    """项目设置：导出目录 / 备份目录 / 写回权限。空字符串 = 恢复默认。"""
    root = require_project()
    body = request.get_json(force=True)
    patch: dict = {}
    for key in ("export_dir", "backup_dir"):
        if key in body:
            val = str(body[key] or "").strip()
            if val:
                d = Path(val).expanduser()
                try:
                    d.mkdir(parents=True, exist_ok=True)
                except OSError as exc:
                    return jsonify(
                        {
                            "error": f"{key} 不可用: {exc}",
                            "code": "settings_dir_unusable",
                            "params": {"key": key, "reason": str(exc)},
                        }
                    ), 400
                patch[key] = str(d)
            else:
                patch[key] = None
    if "allow_write_back" in body:
        patch["allow_write_back"] = bool(body["allow_write_back"])
    if "readonly_save_as_declined" in body:
        # 「没有写入权限的项目要不要另存一份」用户选了继续只读：按项目路径记住，之后打开不再问。
        # 置 false = 清除这条记忆（下次打开重新问）；存的是用户的选择，不是文件夹此刻的权限
        patch["readonly_save_as_declined"] = True if body["readonly_save_as_declined"] else None
    merged = engine_config.set_project_settings(str(root), patch)
    return jsonify(
        {
            "settings": merged,
            **{
                "export_dir": str(project_export_dir()),
                "backup_dir": str(project_backup_dir()),
            },
        }
    )


@app.post("/api/project/save-as")
def api_project_save_as():
    """把当前项目文件夹另存为一份副本（`engine/projectcopy`），返回副本路径；打开副本是前端的事。

    只在 Tavotto 对项目文件夹没有写入权限时才有意义，但端点本身不设这道门：用户随时可以
    把一个项目复制到自己的文件夹。体量护栏在 `projectcopy.MAX_BYTES / MAX_FILES`。
    """
    root = require_project()
    body = request.get_json(force=True)
    parent = str(body.get("parent") or "").strip()
    if not parent:
        return jsonify({"error": "缺少目标文件夹", "code": "missing_path"}), 400
    try:
        result = engine_projectcopy.copy_project(root, Path(parent))
    except engine_projectcopy.CopyError as exc:
        status = 413 if exc.code == engine_projectcopy.CODE_TOO_LARGE else 400
        return jsonify({"error": str(exc), "code": exc.code, "params": exc.params}), status
    return jsonify(
        {
            "path": str(result.path),
            "files": result.files,
            "bytes": result.bytes,
            "skipped": result.skipped,
            "skipped_paths": list(result.skipped_paths),
        }
    )


# ------------------------- 参数化渲染引擎 ----------------------------------
def _runtime_asset_unknown(rel_id: str):
    """runtime fileId 在注册表里解析不到时的统一 404 响应体。"""
    resp = jsonify(
        {
            "error": f"运行时素材未登记（脚本注册表里找不到它）: {rel_id}",
            "code": "runtime_asset_unknown",
            "params": {"id": rel_id},
        }
    )
    resp.status_code = 404
    return resp


# --------------------- Tavotto Run · Beta（native 会话）----------------------
# ADR 0021。进程关系是**倒过来**的：用户的 Python 是 `tavotto run` CLI 的子进程，
# sidecar 只是通过一条认证 relay 连上去。这里全部是**控制面**，一个字节的
# Figure 都不经过（Figure 永远留在用户那个进程里）。
#
# 前端能提交的只有 `native_id`——host / port / token / interpreter / 完整命令
# 一律来自那份 0600 的 descriptor 文件，不来自请求体（ADR 0021 §4.1）。

#: 稳定码 → HTTP 状态。**不把所有失败都 400**：调用方靠状态码分诊
#: "没有这个东西"（404）与"有，但现在不能"（409）。
_NATIVE_STATUS = {
    engine_runcodes.NATIVE_HANDOFF_INVALID: 404,
    engine_runcodes.NATIVE_SESSION_UNKNOWN: 404,
    engine_runcodes.NATIVE_HANDOFF_EXPIRED: 409,
    engine_runcodes.NATIVE_HANDOFF_CONSUMED: 409,
    engine_runcodes.NATIVE_ATTACH_CANCELLED: 409,
    engine_runcodes.NATIVE_SESSION_CONFLICT: 409,
    engine_runcodes.NATIVE_ASSET_CONFLICT: 409,
    engine_runcodes.NATIVE_SESSION_NOT_AT_BARRIER: 409,
    engine_runcodes.NATIVE_SESSION_OFFLINE: 409,
    engine_runcodes.NATIVE_FIGURE_INCONSISTENT: 409,
    engine_runcodes.NATIVE_INPUT_NOT_PENDING: 409,
    engine_runcodes.NATIVE_INPUT_INVALID: 400,
    engine_runcodes.NATIVE_PROCESS_NOT_OWNED: 409,
    engine_runcodes.NATIVE_SESSION_ENDED: 409,
    engine_runcodes.NATIVE_SESSION_DISCONNECTED: 409,
    engine_runcodes.NATIVE_AUTH_FAILED: 403,
    engine_runcodes.NATIVE_ATTACH_FAILED: 502,
    engine_runcodes.NATIVE_RELAY_FAILED: 502,
}


def _native_error(exc: "engine_runcodes.RunError"):
    resp = jsonify(exc.payload())
    resp.status_code = _NATIVE_STATUS.get(exc.code, 400)
    return resp


def _svg_native_execution_update(session):
    execution_id = getattr(session, "execution_id", None)
    script = getattr(session, "execution_script", "")
    if not execution_id or not script:
        return
    ctx = _svg_worker_ctx(session)
    if ctx is None:
        return
    identity = _svg_worker_owner(session, script)
    if identity is not None:
        if engine_nativesession.REGISTRY.script_route_conflict(
            session.project_root, script, exclude_session_id=session.session_id
        ):
            return  # A concurrent terminal cannot take another accepted route.
        state = ctx.svg_executions.get(identity)
        if state is None or state["execution_id"] != execution_id:
            _svg_execution_observed(session, execution_id)
            state = ctx.svg_executions.get(identity)
        if state is None or state["worker"] is not session:
            return
        with ctx.svg_executions.lock:
            for sid, (holder, _) in list(ctx.svg_snapshot_native_sources.items()):
                if holder is session:
                    old = ctx.svg_snapshot_receipts.get(sid)
                    if old and old != _execution_receipt(session, script).receipt_id:
                        state["retired_receipts"].add(old)
        fact = ctx.svg_executions.fact(state)
    else:
        previous = getattr(session, "figure_snapshot_invalidation", None) or {}
        # A source name may be rebound before this event reaches the browser.
        # Unknown configurations can revoke only their exact accepted receipts.
        receipts = set(previous.get("receipt_ids") or [])
        for sid, (holder, _) in list(ctx.svg_snapshot_native_sources.items()):
            if holder is session:
                old = ctx.svg_snapshot_receipts.get(sid)
                if old and old != _execution_receipt(session, script).receipt_id:
                    receipts.add(old)
        fact = {
            "scope": "sources",
            "script": script,
            "run_config": None,
            "execution_id": execution_id,
            "source_ids": [],
            "receipt_ids": sorted(receipts),
        }
    if getattr(session, "figure_snapshot_invalidation", None) != fact:
        session.figure_snapshot_invalidation = fact
        sse_publish("figure.snapshot_invalidated", {"pj": ctx.id, **fact})
    if getattr(session, "launch_id", None):
        ctx.svg_execution_attempts[session.launch_id] = {"figure_snapshot_invalidation": fact}


def _native_session_event(session, entry: dict) -> None:
    """会话状态变了 → SSE。**在 reader 线程里跑**，所以只 put 一条消息。

    带上 `pj`（项目短 id）与 `sequence`：另一个项目的标签页要能把不属于自己
    的事件丢掉，而迟到的事件要能按序号判出"这条比我手里的旧"（前端代际
    纪律，与 `panel.file_changed` 同一条）。
    """
    try:
        _svg_native_execution_update(session)
    except Exception:
        LOG.info("Cannot publish native Figure execution evidence", exc_info=True)
    try:
        pj = _project_id(Path(session.project_root))
    except (OSError, ValueError):
        # 项目目录已经不在了、算不出 pj：**不发**（#606 同形清扫）。空 `pj` 会越过前端按项目挡事件的闸，
        # 落到每个标签页的 nativeSessionStore 上——到了屏障，每个标签页都会替这条会话发一次 build。
        # 会话的真实状态照样在 `GET /api/native/sessions`，界面重连 / 重开时 `refresh()` 对账
        LOG.info("native 会话事件算不出所属项目，不发: %s", getattr(session, "session_id", ""))
        return
    sse_publish(
        "native.session",
        {"pj": pj, "session": session.public_state(), "event": entry},
    )


engine_nativesession.REGISTRY.on_change = _native_session_event


@app.get("/api/native/pending/<native_id>")
def api_native_pending(native_id: str):
    """待确认的一条 native 交接。**返回的 metadata 里没有 token、没有端口。**"""
    try:
        meta = engine_nativehandoff.sanitized(native_id)
    except engine_runcodes.RunError as exc:
        return _native_error(exc)
    meta["remembered"] = engine_nativeperm.is_remembered(
        meta.get("project_root", ""), meta.get("permission_key", "")
    )
    return jsonify({"ok": True, "pending": meta})


@app.post("/api/native/pending/<native_id>/approve")
def api_native_approve(native_id: str):
    """用户点了"运行并连接"。

    **这一步之后 CLI 才会 spawn 用户的 Python**（ADR 0021 §7）：attach 成功
    是 CLI 那边"可以开跑了"的信号。所以确认之前一行用户代码都没跑。

    请求体里只认 `remember`（布尔）。interpreter / target / host / port 一律
    从 descriptor 文件读——界面确认的是哪条 invocation，执行端就只能执行那条。
    """
    body = request.get_json(silent=True) or {}
    try:
        # **peek 不是 consume**：凭据要留到 attach 真的成功为止（ADR 0021 §4
        # 的"attach 之后删除"）。反过来（先 consume 再 attach）会把一次
        # **可恢复**的失败变成不可逆的——环境正在装依赖、relay 瞬时连不上
        # 都是等一会儿再点一次就好的事，而那时凭据已经是墓碑，界面没得重试
        # （issue #190）。
        descriptor = engine_nativehandoff.peek(native_id)
    except engine_runcodes.RunError as exc:
        return _native_error(exc)
    meta = descriptor.get("metadata") or {}
    try:
        session = engine_nativesession.REGISTRY.attach(descriptor)
    except engine_runcodes.RunError as exc:
        # **凭据留着**（还是 pending）：失败原因回给界面，界面把这一项留在
        # 队列里让用户再点一次（`nativeSessionStore.approve` 的 catch），而
        # CLI 那边继续等——等的是一次**可能成功**的重试。用户不想等了就点
        # 取消，那条路会把 descriptor 墓碑成 cancelled，CLI 当场收摊。
        return _native_error(exc)
    except engine_pool.EnvironmentBusy as exc:
        resp = jsonify({"ok": False, "code": exc.code, "error": str(exc)})
        resp.status_code = 409
        return resp
    # attach 成了才烧掉凭据——**一次性是对成功的 attach 说的**。
    # 它**不抛**（见 `mark_consumed` 的 docstring）：走到这里会话已经活着，
    # 把一次墓碑写失败翻译成 500 就是把成功报成失败。
    if not engine_nativehandoff.mark_consumed(native_id):
        LOG.warning("native 交接凭据没能墓碑化（%s）——会话已连上，凭据交给 TTL 清理", native_id)
    if body.get("remember") is True:
        engine_nativeperm.remember(
            meta.get("project_root", ""),
            meta.get("permission_key", ""),
            interpreter=meta.get("interpreter", ""),
        )
    # Approval is cross-project: the pending queue survives a workspace switch.
    # Attribute a fast runner's execution fact to the attached session, never
    # the request's current/default project. Failure to identify it is not a
    # failed attach and grants the frontend no document-invalidation authority.
    try:
        pj = _project_id(Path(session.project_root))
    except (OSError, ValueError):
        pj = None
    return jsonify({"ok": True, "pj": pj, "session": session.public_state()})


@app.post("/api/native/pending/<native_id>/cancel")
def api_native_cancel(native_id: str):
    """用户点了"取消"。CLI 正盯着这份 descriptor，会当场收摊并退出 3。"""
    try:
        engine_nativehandoff.cancel(native_id)
    except engine_runcodes.RunError as exc:
        return _native_error(exc)
    return jsonify({"ok": True, "cancelled": True})


@app.get("/api/native/sessions")
def api_native_sessions():
    project = request.args.get("project_root", "")
    sessions = engine_nativesession.REGISTRY.list(project)
    return jsonify({"ok": True, "sessions": [s.public_state() for s in sessions]})


@app.get("/api/native/sessions/<session_id>")
def api_native_session(session_id: str):
    try:
        session = engine_nativesession.REGISTRY.get(session_id)
    except engine_runcodes.RunError as exc:
        return _native_error(exc)
    return jsonify({"ok": True, "session": session.public_state()})


@app.post("/api/native/sessions/<session_id>/build")
def api_native_session_build(session_id: str):
    """在屏障处 build 一次：拿到 stems / descriptors，并绑定 live route。

    **由界面显式调**，不在收到 barrier 事件时自动发：那条事件是在 reader
    线程里收到的，而 build 的响应要由**同一个** reader 读回来——在那里发请求
    就是自己等自己（ADR 0021 §5.2）。
    """
    try:
        session = engine_nativesession.REGISTRY.get(session_id)
        resp = session.ensure_built()
    except engine_runcodes.RunError as exc:
        return _native_error(exc)
    except engine_pool.WorkerError as exc:
        # **必须带状态码**：`_worker_error_payload()` 回的是裸 dict，Flask 会把它
        # 序列化成 **HTTP 200**——而调用方（前端 `jsonFetch`）按状态码判成败，
        # 于是一次 bridge 失败会被当成成功，然后去读一个不存在的 `session`。
        # 用户看到的是**第二个**错误，真正的原因被盖掉了。这个文件里每一处
        # `_worker_error_payload` 都必须带 `, 500`——native 这两处曾经漏过
        # （issue #191），现在由 `test_native_api.py` 逐个端点钉着。
        return jsonify(_worker_error_payload(exc)), 500
    _note_native_inputs(session)
    rejected = engine_nativesession.REGISTRY.bind_assets(session)
    if not rejected:
        _svg_native_execution_update(session)
    # 发布决定只有这一处,且全有或全无:任一张图的路由被另一条活会话占着,这一轮 build 的图一张都不物化、不回给前端、
    # 不绑路由——否则预览是这次运行的、编辑 / 导出却仍落在旧会话上（静默错图,ADR 0021 §9.2），而准备 runner 对同一结果
    # 判的是整体失败。准备 runner 的 native 分支问的是同一个 `bind_assets`
    if not rejected:
        _materialize_native(session)
    out = {
        "ok": True,
        "session": session.public_state(),
        "stems": {} if rejected else (resp.get("stems") or {}),
        "descriptors": [] if rejected else list(session.descriptors),
    }
    if rejected:
        # **如实说**：这些 stem 已经被另一条还活着的会话占着（用户在两个终端
        # 跑了同一个脚本）。静默抢过来的表现是他在界面上看到的图突然换成了
        # 另一次运行的，而界面什么都没说（ADR 0021 §9.2）。
        out["conflicts"] = {"code": engine_runcodes.NATIVE_ASSET_CONFLICT, "stems": rejected}
    return jsonify(out)


def _native_action(session_id: str, action: str):
    try:
        session = engine_nativesession.REGISTRY.get(session_id)
        result = getattr(session, action)()
    except engine_runcodes.RunError as exc:
        return _native_error(exc)
    except engine_pool.WorkerError as exc:
        # **必须带状态码**：`_worker_error_payload()` 回的是裸 dict，Flask 会把它
        # 序列化成 **HTTP 200**——而调用方（前端 `jsonFetch`）按状态码判成败，
        # 于是一次 bridge 失败会被当成成功，然后去读一个不存在的 `session`。
        # 用户看到的是**第二个**错误，真正的原因被盖掉了。这个文件里每一处
        # `_worker_error_payload` 都必须带 `, 500`——native 这两处曾经漏过
        # （issue #191），现在由 `test_native_api.py` 逐个端点钉着。
        return jsonify(_worker_error_payload(exc)), 500
    return jsonify({"ok": True, "result": result, "session": session.public_state()})


@app.post("/api/native/sessions/<session_id>/continue")
def api_native_continue(session_id: str):
    """继续运行脚本。**runner 会先把 Figure 恢复成脚本原样**（ADR 0021 §8）。"""
    return _native_action(session_id, "resume")


@app.post("/api/native/sessions/<session_id>/input")
def api_native_session_input(session_id: str):
    """回答桌面拥有的脚本此刻停在的那一次提问（`input` / `readline` / `read` / `getpass`，P07，ADR 0126）。

    `{request_id, text}` 或 `{request_id, eof: true}`：脚本在**同一个进程里续跑**（不重跑、对象还在）。先到先得——
    别的窗口先答了 / 提问已过 / 终端拥有的会话，一律 409 `native_input_not_pending`。口令的值不进日志、不进响应。
    """
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get("request_id"), str):
        return jsonify(
            {"ok": False, "code": "bad_request", "error": "需要 request_id", "params": {}}
        ), 400
    eof = body.get("eof") is True
    text = body.get("text")
    if not eof and not isinstance(text, str):
        return jsonify(
            {"ok": False, "code": "bad_request", "error": "需要 text 或 eof", "params": {}}
        ), 400
    try:
        session = engine_nativesession.REGISTRY.get(session_id)
        result = session.answer_input(body["request_id"], text=None if eof else text, eof=eof)
    except engine_runcodes.RunError as exc:
        return _native_error(exc)
    return jsonify({"ok": True, "result": result, "session": session.public_state()})


@app.post("/api/native/sessions/<session_id>/cancel")
def api_native_session_cancel(session_id: str):
    """结束**桌面拥有的**脚本进程（运行中、停在提问上、停在屏障上都行）。终端拥有的 409 `native_process_not_owned`。

    这是真终止（进程组 / Job），确认退出后才放环境租约；`confirmed: false` = 到期还没确认（租约继续持有）。
    """
    try:
        session = engine_nativesession.REGISTRY.get(session_id)
        # 这条会话属于某个准备计划（`launch_id` 就是计划号）：先让计划进入「取消」，进程随后被结束时执行线程按取消收场，
        # 而不是把「被取消」记成失败
        if session.launch_id:
            engine_preparation.SERVICE.cancel_plan(session.launch_id)
        result = session.cancel_owned()
    except engine_runcodes.RunError as exc:
        return _native_error(exc)
    return jsonify(
        {
            "ok": True,
            "confirmed": bool(getattr(result, "confirmed", False)),
            "session": session.public_state(),
        }
    )


@app.post("/api/native/sessions/<session_id>/detach")
def api_native_detach(session_id: str):
    """放手：脚本继续正常跑完，Tavotto 不再控制它。**不杀进程。**"""
    return _native_action(session_id, "detach")


@app.post("/api/native/sessions/<session_id>/terminate")
def api_native_terminate(session_id: str):
    """结束用户脚本——**明确的危险操作**，退出码固定 5，不伪装成 continue。

    只在屏障处可用。脚本正在跑的时候没有人读控制通道，而那时真正该做的是
    用户在自己的终端里按 Ctrl+C：那个进程是他的，信号也是他的。
    """
    return _native_action(session_id, "terminate")


@app.get("/api/native/permissions")
def api_native_permissions():
    root = request.args.get("project_root", "") or str(require_project())
    return jsonify({"ok": True, "permissions": engine_nativeperm.listing(root)})


@app.delete("/api/native/permissions")
def api_native_forget_permission():
    body = request.get_json(silent=True) or {}
    root = body.get("project_root") or str(require_project())
    removed = engine_nativeperm.forget(root, body.get("permission_key", "") or "")
    return jsonify({"ok": True, "removed": removed})


def _note_native_inputs(session) -> None:
    """桌面拥有的运行跑完之后的 build 带着输入观察：补齐这次运行的 native 成功记录的 helper / 数据依据（#1047）。

    成功收口若在 `show()` 屏障上，那时脚本还没跑完、记录先记成「没观察过」；脚本跑完、界面在结束屏障上再 build 一次，
    这里按计划号（`launch_id`）补上。终端拥有的会话不观察；补不上（观察不全、记录已被别的成功换掉）就保持不沿用。"""
    if session.owned is None or not session.launch_id:
        return
    inputs = session.observed_inputs
    if inputs is None:
        return
    try:
        engine_launchctx.observe_native_basis(session.project_root, session.launch_id, inputs)
    except Exception:  # noqa: BLE001 — 补依据是尽力而为：失败只是下次不沿用，不影响这次 build
        LOG.info("native 记录补依据失败: %s", session.session_id, exc_info=True)


def _variant_hash(patches) -> str | None:
    """预览变体的寻址键：patches 的内容哈希；`None`（说不清是哪个状态）或脏数据 → None（不记变体）。"""
    if patches is None:
        return None
    try:
        return engine_patchspec.patch_hash(patches)
    except (TypeError, ValueError):
        return None


def _materialize_native(session, skip=()) -> None:
    """把 native 会话这一轮的预览物化进 runtime cache（**last known preview**）。

    它不是 live Figure，也不是原始产物：会话结束之后这份 cache 仍然看得见，
    但对象级编辑与权威导出一律不可用（ADR 0021 §9.4）。cache 里有东西
    **不等于** live session 还在——那条判据只有 `route_for()` 说了算。
    """
    root = session.project_root
    for desc in session.descriptors or []:
        if not isinstance(desc, dict):
            continue
        stem = desc.get("stem")
        if not stem or stem in skip:
            continue
        _capture_svg_snapshot(session, desc)
        engine_runtimeasset.materialize(
            root,
            desc,
            session.svg_path(stem),
            patch_hash=_variant_hash([]),
            fresh_execution=True,
        )


def _materialize_runtime(
    script: str,
    entry: str,
    descriptors: list,
    *,
    remap_generation: int | None,
    run=None,
    pinned=None,
    patches_by_stem: dict | None = None,
    origin_session=None,
) -> None:
    """把一次成功 build 捕获的每张图物化进 runtime cache（失败只记日志）。

    `patches_by_stem`：这次物化的 SVG 是按哪组 overrides 画的（stem → patches）。**None = 一次 build，
    每张图都是脚本原样（空 patches）**；给了字典（渲染端点：只有被渲染的那张图带着 patches）就只给
    字典里的 stem 记「这个状态的预览」变体，别的 stem 的 SVG 属于哪个状态说不清，不记（QA-WIN-21：
    预览缓存按状态内容寻址，读端才能分辨「这个状态的预览」与「最近一次」）。

    SVG 从热 worker 的 out 目录拿——build 阶段本来就写好了，这里只是复制，
    **绝不触发第二次执行**（probe 的 execution-count 纪律，Session 3 约束）。

    `remap_generation` 是产出这批图的那次 build 按哪一代改指表跑的（ADR 0106 §五）：物化在改指表的锁里、
    代次对得上才落地——否则 metadata 会把**新**表的指纹记在按旧数据画的预览上，被当成新鲜。
    """
    if not script or not entry:
        return
    root = require_project()
    # 取会话在锁外：取不到现成的会起一条新的、跑脚本——持锁执行脚本会把改指堵在一次 build 后面
    # `run`（T03）：产出这批图的那份运行配置——取的必须是同一条热会话，否则会为别的参数另起一次执行
    try:
        if origin_session is not None:
            origin_session.check()
            worker = origin_session.worker
        elif pinned is not None:
            # 准备的一次运行：只物化**跑出这批图的那条热会话**。项目记录在运行之后被换了，也不为物化另起一条会话、
            # 在别的解释器里把脚本再跑一遍（Codex #820 r4234067402）
            worker = engine_pool.peek(script, root, run=run)
            if worker is None or not pinned.matches_worker(worker):
                return
        else:
            worker = _safe_worker(script, entry, run=run)
    except engine_pool.WorkerError:
        return
    try:
        with engine_inputremap.landing(
            root, remap_generation, getattr(worker, "remap_generation", None)
        ):
            for desc in descriptors or []:
                if not isinstance(desc, dict):
                    continue
                stem = desc.get("stem")
                if not stem:
                    continue
                # The capture helper is generation-aware: even an edit's first
                # build freezes the base once; subsequent gestures never recapture.
                if origin_session is None:
                    _capture_svg_snapshot(worker, desc)
                state = [] if patches_by_stem is None else patches_by_stem.get(stem)
                engine_runtimeasset.materialize(
                    root,
                    desc,
                    worker.svg_path(stem),
                    patch_hash=_variant_hash(state),
                    # 没有 patches_by_stem = 一次 build（显式运行 / 准备）：新的执行，旧变体作废
                    fresh_execution=patches_by_stem is None,
                )
            if origin_session is not None:
                origin_session.check()
    except engine_inputremap.RemapChanged as exc:
        LOG.info("runtime 物化作废（%s）: %s", exc, script)


def _switched_to_project_env(worker, exc) -> bool:
    """内置环境缺依赖时替**这个项目**切到它自己的 `.venv`；切成了回 True。

    切成之后**调用方必须重新取一次 worker**：旧会话是内置解释器起的，
    `pool.get()` 会因为「渲染解释器已变」把它换掉（ADR 0018 的 worker 身份
    纪律）。切不成时把结构化原因挂回异常，`_worker_error_payload` 会带给前端。

    「值不值得为这个错误换环境」的判据只有一份
    （`pool.should_try_project_env`）——这里绝不再写一遍 `exc.code == …`。
    """
    if not engine_pool.should_try_project_env(exc):
        return False
    try:
        root = str(require_project())
    except NoProjectError:
        return False
    outcome = engine_pool.try_project_env(root, worker.script_name, getattr(exc, "module", ""))
    if outcome.get("ok") and outcome.get("adopted") == engine_pool.SOURCE_SYSTEM:
        # 无提示采用这台机器上的解释器（ADR 0107 §三「不发 SSE、不弹通知」）：不挂 toast——那条说的是
        # 「已改用项目的环境」，拿来说一个项目外的解释器既违背无提示、又说错了来源。可追溯在项目记录里。
        return True
    if outcome.get("ok"):
        # 记在**请求作用域**里：渲染端点据此在响应里带一句「已自动使用这个
        # 项目的 Python 环境」，前端给一条轻量 toast。用户不该被一个阻断式
        # 对话框拦住去读一段他没要求的技术说明——但也不能完全看不见。
        g.environment_switched = {
            "source": engine_pool.SOURCE_PROJECT_VENV,
            "python": _project_relative(outcome.get("python", "")),
            "module": outcome.get("module", ""),
        }
        return True
    exc.project_env = outcome
    return False


def _artifact_kwargs(context):
    # Keep legacy caller/protocol envelopes exactly unchanged when the opt-in is absent.
    return {"artifact_source": context} if context is not None else {}


class _SourceContext(dict):
    """`_artifact_source` 的返回值：就是那份控制面上下文（字典相等、JSON 形状、池键都不变），
    多带两个**不进池键、不发给 worker** 的请求事实——这次请求有没有真实编辑、带的确认摘要。
    来源驱动策略（ADR 0139 §五）在准入处用它们核对确认绑定。"""

    #: 每个**带真实编辑的实例**自己带的确认摘要（同一张源在画布上出现多次时按实例累积，不被后来者覆盖）
    edit_confirmations: tuple = ()

    @property
    def has_edits(self) -> bool:
        return bool(self.edit_confirmations)

    def merged_with(self, other):
        merged = _SourceContext(self)
        merged.edit_confirmations = (*self.edit_confirmations, *other.edit_confirmations)
        return merged


_CONFIRMATION = re.compile(r"[0-9a-f]{64}")
_CONFIRMATION_REASONS = ("confirmation_required", "reconstruction_changed")


def _real_edits(patches) -> bool:
    """patches 里有没有「结构性 FRAME 以外」的编辑——与前端 `originalArtifactOverrides` 同源（零编辑 = 原像素）。"""
    if not patches:
        return False
    return any(
        (p["gid"], p["prop"]) != ("figure", "frame") for p in engine_patchspec.canonicalize(patches)
    )


def _policy_disabled(policy):
    if (
        policy == engine_figcapture.SCRIPT_BACKED_POLICY
        and not engine_artifactcontext.script_backed_enabled()
    ):
        raise engine_artifactcontext.ArtifactContextError(
            "policy_disabled", "Source-backed adoption is disabled.", retryable=False
        )


def _artifact_source(rel_id: str, policy, expected=None, patches=(), confirmed=None):
    _policy_disabled(policy)
    expected = engine_artifactcontext.artifact_request(policy, expected, patches)
    if policy is None:
        return None
    if engine_runtimeasset.is_runtime_id(rel_id):
        raise engine_artifactcontext.ArtifactContextError(
            "unsupported_render_state", "Selected artifacts require a safe disk source."
        )
    path = _artifact_path(rel_id)
    if policy in engine_figcapture.FIGSIZE_FRAME_POLICIES and _baseline_patches(
        _disk_panel(path)[0], load_baked()
    ):
        raise engine_artifactcontext.ArtifactContextError(
            "not_untouched", "This source has a saved edit baseline."
        )
    scripted = policy == engine_figcapture.SCRIPT_BACKED_POLICY
    edits = _real_edits(patches) if scripted else False
    if edits and not (isinstance(confirmed, str) and _CONFIRMATION.fullmatch(confirmed)):
        # 没有用户确认过的那份重画，就不许在它上面做真实编辑（准入处再核与本次重画是否一致）
        raise engine_artifactcontext.ArtifactContextError(
            "confirmation_required",
            "Edits on a source-backed figure need the confirmed reconstruction.",
            retryable=False,
        )
    source_id = path.relative_to(require_project().resolve()).as_posix()
    context = engine_artifactcontext.create_context(path, source_id)
    if expected is not None and any(context[k] != v for k, v in expected.items()):
        raise engine_artifactcontext.ArtifactContextError(
            "source_changed", "The selected source changed; reopen it.", retryable=False
        )
    result = _SourceContext(
        engine_figcapture.selected_artifact_context({**context, "render_policy": policy})
    )
    if scripted and edits:
        result.edit_confirmations = (confirmed,)
    return result


def _is_unverified_png_render(rel_id, policy) -> bool:
    """无 source_policy 的渲染落在一张 PNG 源图上：产物未与已存字节核对（只标记，不拒绝）。"""
    return (
        policy is None
        and isinstance(rel_id, str)
        and rel_id.lower().endswith(".png")
        and not engine_runtimeasset.is_runtime_id(rel_id)
    )


def _artifact_path(rel_id):
    try:
        return safe_resolve(rel_id)
    except HTTPException as exc:
        if exc.code != 404:
            raise
        raise engine_artifactcontext.ArtifactContextError(
            "source_unreadable", "The selected source is unavailable."
        ) from exc


def _refuse_artifact_policy(policy, expected=None, *, reason="unsupported_render_state"):
    _policy_disabled(policy)
    engine_artifactcontext.artifact_request(policy, expected)
    if policy is not None:
        raise engine_artifactcontext.ArtifactContextError(
            reason,
            "This operation does not support the selected source policy; no edit was applied.",
        )


def _under_adoption_gate(view):
    """写回类端点（update_source / history/restore）：「闸检查 → 写回提交」整段持 `ADOPTION_GATE`，
    与来源驱动准入的 `record_adoption` 串行化，两者不会交错。"""

    @functools.wraps(view)
    def wrapper(*args, **kwargs):
        with engine_artifactcontext.ADOPTION_GATE:
            return view(*args, **kwargs)

    return wrapper


def _refuse_adopted_source(*rel_ids, reason="unsupported_render_state"):
    """服务端写回闸（ADR 0139 §五.3）：这些面板的磁盘原件此刻的字节若已被来源驱动策略采用过，
    写回类 / 历史类入口一律拒绝——**不看请求带没带 policy**（前端被绕过、旧标签页、MCP 都挡得住）。
    原件字节变了（hash 不同）记录不再命中，由该入口原有的校验接手。"""
    if not engine_artifactcontext.adoption_store_exists():
        return  # 从没采用过任何东西：与没有这道闸时逐字节相同的行为、错误顺序
    try:
        project = require_project()
    except Exception:  # noqa: BLE001 —— 没有项目：交给入口原有的校验 / 错误码
        return
    for rel_id in rel_ids:
        if not isinstance(rel_id, str) or engine_runtimeasset.is_runtime_id(rel_id):
            continue
        try:
            path = safe_resolve(rel_id)
        except Exception:  # noqa: BLE001 —— 不存在 / 越界 / 范围外格式：交给入口自己的 404 / 403 / 专用错误
            continue
        if engine_artifactcontext.is_adopted(project, path):
            raise engine_artifactcontext.ArtifactContextError(
                reason,
                "This source is adopted from its script; the original file is never rewritten.",
                retryable=False,
            )


def _assert_artifact_current(context):
    if context is not None:
        engine_artifactcontext.assert_current(_artifact_path(context["source_id"]), context)


@app.errorhandler(engine_artifactcontext.ArtifactContextError)
def _artifact_error(exc):
    return jsonify(error=str(exc), code=exc.code, params=exc.params, retryable=exc.retryable), 409


def _admit_artifact(worker, stem, context):
    if context is None:
        return
    if engine_enginesession.is_native(worker):
        raise engine_artifactcontext.ArtifactContextError(
            "unsupported_render_state", "Selected artifacts require a safe disk source."
        )
    # Selected workers own this lock; legacy calls returned above and need no new member.
    with worker.artifact_admission_lock:
        _assert_artifact_current(context)
        if not worker.built:
            worker._validated_artifact_probe = None
            worker._artifact_admission = None
            worker.ensure_built()
        probe = getattr(worker, "last_build_artifact_probe", None)
        if (
            not isinstance(probe, dict)
            or probe.get("context") != context
            or probe.get("stem") != stem
        ):
            raise engine_artifactcontext.ArtifactContextError(
                "capture_incomplete", "Source probe unavailable."
            )
        try:
            candidate = Path(probe["initialized"]).resolve()
            if (
                not candidate.is_relative_to(Path(worker.out_dir).resolve())
                or not candidate.is_file()
            ):
                raise ValueError("uncontained candidate")
            if type(probe["occurrence"]) is not int or probe["occurrence"] < 1:
                raise ValueError("invalid occurrence")
        except (KeyError, TypeError, ValueError, OSError) as exc:
            raise engine_artifactcontext.ArtifactContextError(
                "capture_incomplete", "Source probe unavailable."
            ) from exc
        scripted = context["render_policy"] == engine_figcapture.SCRIPT_BACKED_POLICY
        if getattr(worker, "_validated_artifact_probe", None) != probe:
            if scripted:
                worker._artifact_admission = engine_artifactcontext.admit_reconstruction(
                    _artifact_path(context["source_id"]), candidate, context
                )
            else:
                engine_artifactcontext.validate_candidate(
                    _artifact_path(context["source_id"]), candidate, context
                )
            worker._validated_artifact_probe = json.loads(json.dumps(probe))
        if scripted:
            _admit_script_backed(worker, context)


def _admit_script_backed(worker, context):
    """来源驱动策略在准入成功之后的两件事：记服务端写回闸，核确认绑定。"""
    verdict = getattr(worker, "_artifact_admission", None)
    if not isinstance(verdict, dict) or not verdict.get("reconstruction_sha256"):
        raise engine_artifactcontext.ArtifactContextError(
            "capture_incomplete", "Source admission unavailable."
        )
    # 先记再放行：写不进去就整个采用失败（fail closed），不会出现「编辑了但没有写回闸」。
    # 记录与写回事务共用 ADOPTION_GATE：写回持锁期间准入等它结束，并在新字节上重核身份（变了 → source_changed，
    # 不记）；准入先记，写回的闸检查就看得到。绝不会出现「已记录采用 + 原件被覆盖」。
    project = require_project()
    if not engine_artifactcontext.is_recorded(project, context):
        with engine_artifactcontext.ADOPTION_GATE:
            _assert_artifact_current(context)
            engine_artifactcontext.record_adoption(project, context)
    # 不是 `_SourceContext`（别处造出来的上下文）一律当作带编辑且没确认：宁拒不放。
    edits = getattr(context, "has_edits", True)
    if edits:
        confirmations = getattr(context, "edit_confirmations", ())
        if not confirmations:
            raise engine_artifactcontext.ArtifactContextError(
                "confirmation_required",
                "Edits on a source-backed figure need the confirmed reconstruction.",
                retryable=False,
            )
        # 每个带编辑的实例都要对得上本次重画；任何一个过期，整个请求 / 导出拒绝
        if any(c != verdict["reconstruction_sha256"] for c in confirmations):
            raise engine_artifactcontext.ArtifactContextError(
                "reconstruction_changed",
                "The reconstruction differs from the one that was confirmed; review it again.",
                retryable=False,
            )


def _source_backed_result(worker, context):
    """响应里的准入结论（只有来源驱动策略才有）：状态、重画摘要、差异度量。"""
    if context is None or context["render_policy"] != engine_figcapture.SCRIPT_BACKED_POLICY:
        return None
    verdict = getattr(worker, "_artifact_admission", None)
    if not isinstance(verdict, dict):
        return None
    out = {
        "status": verdict["status"],
        "reconstruction_sha256": verdict["reconstruction_sha256"],
        "metrics": verdict["metrics"],
    }
    # 来源记录（ADR 0139 PR3 第一片）：**只读展示**。不进上面的任何判定，不触发换解释器，不放宽校验；
    # 查不到 / 读不了 = 字段缺省。「这次重画」的版本取自 worker 本次构建自报的 runtime（同一份回执事实）。
    if (origin := _origin_display(worker, context)) is not None:
        out["origin"] = origin
    return out


def _origin_display(worker, context):
    try:
        recorded = engine_originrecord.lookup(context["bytes_sha256"], require_project())
    except Exception:  # noqa: BLE001 - 展示线索，任何问题都当没有
        return None
    if recorded is None:
        return None
    rt = getattr(worker, "last_build_runtime", None)
    packages = rt.get("packages") if isinstance(rt, dict) else None
    redraw = {
        "python_version": rt.get("python_version") if isinstance(rt, dict) else None,
        "matplotlib_version": packages.get("matplotlib") if isinstance(packages, dict) else None,
    }
    return {
        **recorded,
        "redraw": {k: v for k, v in redraw.items() if isinstance(v, str) and v},
    }


# Worker codes produced by a script/build attempt, rather than admission,
# queue or process-start failures. Unknown codes stay unobserved.
_OBSERVED_RENDER_ERRORS = frozenset(
    {
        "missing_dependency",
        "script_error",
        "missing_input",
        "script_exited",
        "script_entry_missing",
        "script_needs_arguments",
        "script_needs_input",
        "script_input_timeout",
        "output_folder_read_only",
        "interpreter_cache_denied",
        "safe_file_operation_blocked",
    }
)


def _engine_attempt(
    rel_id: str,
    worker,
    stem: str,
    action,
    *,
    safe_only: bool = False,
    artifact_source=None,
    progress_pj: str | None = None,
    observe_worker=None,
):
    """Run on the admitted source; a dependency retry carries the identical context.

    `progress_pj` 给了（画布渲染，#1207）就在**整次尝试**——admission + action——外登记
    build 进度监听：带 artifact_source 的冷渲染，build 恰恰发生在 `_admit_artifact` 里。
    换环境重试拿到的新 worker 在下一轮循环里重新登记。其它调用方没有 SSE 关联键，不传。
    """

    def observe(wk):
        if observe_worker is not None:
            try:
                observe_worker(wk)
            except Exception as exc:  # noqa: BLE001 - diagnostics must never change rendering
                LOG.warning("环境诊断记录失败: %s", type(exc).__name__)

    for attempt in range(2):
        try:
            # 整次尝试里握着会话：LRU 淘汰不收它（build → override 两条请求之间也不是「闲置」）
            with (
                engine_pool.hold(worker),
                (
                    _relay_build_progress(worker, progress_pj, rel_id)
                    if progress_pj is not None
                    else contextlib.nullcontext()
                ),
            ):
                _admit_artifact(worker, stem, artifact_source)
                result = action(worker, stem)
            _assert_artifact_current(artifact_source)
            observe(worker)
            execution = _svg_execution_result(worker)
            if isinstance(result, dict):
                result.update(execution)
            return worker, stem, result
        except (engine_pool.WorkerError, engine_artifactcontext.ArtifactContextError) as exc:
            # These worker outcomes identify an attempted script/build, even
            # when a cold build failed before override returned. A stale
            # artifact or a superseded queue entry does not establish that.
            if (
                observe_worker is not None
                and isinstance(exc, engine_pool.WorkerError)
                and exc.code in _OBSERVED_RENDER_ERRORS
            ):
                observe(worker)
            fact = _svg_execution_result(worker)
            if isinstance(exc, engine_pool.WorkerError):
                exc.extra.update(fact)
            # Supersession removes only a queued request; this admitted worker
            # may still be serving another variant of the same selected source.
            if artifact_source is not None and not (
                (isinstance(exc, engine_pool.WorkerError) and exc.code == "queue_superseded")
                # 确认绑定不符是请求的问题，不是 worker 的问题：worker 与它的准入结论都还好好的
                or (
                    isinstance(exc, engine_artifactcontext.ArtifactContextError)
                    and exc.reason in _CONFIRMATION_REASONS
                )
            ):
                engine_pool.force_cancel(
                    worker.script_name,
                    str(require_project()),
                    artifact_source=artifact_source,
                    expected_worker=worker,
                )
            if isinstance(exc, engine_artifactcontext.ArtifactContextError):
                raise
            if artifact_source is not None and exc.code == "artifact_source_unavailable":
                reason = exc.extra.get("reason", "unsupported_render_state")
                raise engine_artifactcontext.ArtifactContextError(
                    reason,
                    "The selected source cannot be reproduced; no edit was applied.",
                    owner=(
                        {
                            "file_id": rel_id,
                            "bytes_sha256": artifact_source["bytes_sha256"],
                            "size_bytes": artifact_source["size_bytes"],
                        }
                        if reason == "background_visibility_required"
                        else None
                    ),
                ) from exc
            # **只有 LRU 淘汰**：池在我们取到会话之后、请求发出之前为腾位置把它收掉了（`extra["evicted"]`，
            # 一个字节都没写出去，什么都没执行过）：重新取会话再来一次是安全的，也只来这一次。
            # 用户取消 / 超时 / 失效重建不带这个键、不在此重试（否则会把用户刚停掉的脚本又跑起来）
            evicted = isinstance(exc, engine_pool.WorkerError) and bool(exc.extra.get("evicted"))
            if attempt or not (evicted or _switched_to_project_env(worker, exc)):
                raise
        worker, stem = _engine_worker(
            rel_id,
            safe_only=safe_only,
            **_artifact_kwargs(artifact_source),
        )


_DISK_RUN = object()


def _disk_panel_run(script: str):
    """磁盘面板（用户脚本自己写出来的 `fig.pdf`）重跑该用的运行配置：脚本最近一次**明确运行**用的那份
    （`runconfig.set_default`），没有 = 不带参数（旧行为）。`runtime:` 素材不走这里——它们的配置冻结在资产 id 里。"""
    return engine_runconfig.default_selection(require_project(), script)


def _safe_worker(script: str, entry: str, stem: str = "", *, artifact_source=None, run=_DISK_RUN):
    """**磁盘面板永远是 safe**——它有自己的原始产物，那是 safe worker 产出的
    世界（写回、画布合成、两图同步走的都是这条）。

    仍然经 `enginesession.resolve()` 而不是直接 `pool.get()`：不是为了在这里
    产生分支，而是为了让"谁来渲染"这个判断在整份 `app.py` 里**只有一扇门**。
    绕过去的那几处正是"共享判据修了一处、第二个消费点还是老样子"的形状，
    仓库里同形状的缺陷出现过三次。
    """
    if run is _DISK_RUN:
        run = _disk_panel_run(script)
    return engine_enginesession.resolve(
        project_root=str(require_project()),
        script=script,
        entry=entry,
        stem=stem,
        execution_profile=engine_enginesession.PROFILE_SAFE,
        **({"run": run} if run is not None else {}),
        **_artifact_kwargs(artifact_source),
    )


class NativeWorkerRefused(Exception):
    """`safe_only` 的解析拿到了 native 会话：调用方在碰它之前就被拦下。"""


def _engine_worker(
    rel_id: str,
    *,
    safe_only: bool = False,
    artifact_source=None,
    existing_only: bool = False,
    source_path_required: bool = True,
    execution_profile: str | None = None,
):
    """面板 id → (worker-like, stem)；非脚本面板 404。

    `safe_only=True`：只要 safe worker——解析出来的是 native 会话就抛
    `NativeWorkerRefused`，调用方一个请求都发不到那张 live 图上。给「native 图不支持」
    的事务用（`/api/engine/specfix`，ADR 0080）：事务要好几秒，途中另一个 `tavotto run`
    会话可能把描述符换成 native，任何一处重新解析都得过这道闸（Codex #549 第十二轮；
    `tests/test_specfix_real.py` 的 AST 守卫钉着事务里的每个解析点都带它）。

    runtime 素材（`runtime:` 前缀，ADR 0013）不经 safe_resolve——它没有磁盘
    原件。解析走注册表正向重算（`runtimeasset.resolve`，不反解 id），解析
    不到回 404 + 稳定 code。冷启动的 build 由后续的 override/export 惰性
    触发（与磁盘面板同一 lazy 语义），这里不主动 build。

    **"谁来渲染"的判据只有一处**：`enginesession.resolve()`（ADR 0021 §5）。
    这里绝不写 `if 有 native 会话 … else pool.get(…)`——那个形状会在下一个
    端点上被漏掉一次，表现是"预览是 native 的、导出是 safe 的"。

    `execution_profile` 只给**归档出处的冷回放**用：按回执记载的档位解析，而不是
    磁盘面板固定的 safe。native 没有活会话时 `resolve` 直接报离线，不回退 safe。
    """
    worker, stem = _resolve_engine_worker(
        rel_id,
        **_artifact_kwargs(artifact_source),
        **({"existing_only": True} if existing_only else {}),
        **({"source_path_required": False} if not source_path_required else {}),
        **({"execution_profile": execution_profile} if execution_profile is not None else {}),
    )
    if safe_only and engine_enginesession.is_native(worker):
        raise NativeWorkerRefused(rel_id)
    return worker, stem


def _resolve_engine_worker(
    rel_id: str,
    *,
    artifact_source=None,
    existing_only: bool = False,
    source_path_required: bool = True,
    execution_profile: str | None = None,
):
    """`_engine_worker` 的本体（「谁来渲染」按档案解析，不设闸）。

    `execution_profile` 缺省时维持原判据（runtime 看描述符、磁盘恒 safe）；显式给出
    时只用于冷回放按归档回执的档位解析。磁盘面板的 native 档不是「照常渲染」，
    没有活会话就由 `resolve` 报 `native_session_offline`，绝不静默换成 safe。
    """
    _assert_artifact_current(artifact_source)
    if not source_path_required and (not existing_only or artifact_source is not None):
        raise ValueError("Only an existing historical Figure may omit its disk original")
    root = str(require_project())
    if artifact_source is not None and engine_runtimeasset.is_runtime_id(rel_id):
        _refuse_artifact_policy(artifact_source["render_policy"])
    if engine_runtimeasset.is_runtime_id(rel_id):
        info = _resolve_runtime_asset(rel_id)
        if info is None:
            abort(_runtime_asset_unknown(rel_id))
        # T03：这张图当初的运行配置（资产 id 里冻结的引用）——不是项目此刻的任何配置。本机没有就显式拒绝
        run = engine_runtimeasset.run_selection(root, info)
        return (
            engine_enginesession.resolve(
                project_root=root,
                script=info["script"],
                entry=info["entry"],
                stem=info["stem"],
                execution_profile=execution_profile
                or engine_enginesession.profile_of(root, rel_id),
                **({"existing_only": True} if existing_only else {}),
                **({"run": run} if run is not None else {}),
            ),
            info["stem"],
        )
    path = safe_resolve(rel_id, **({"require_file": False} if not source_path_required else {}))
    disk_stem, info = _disk_panel(path)
    if info is None:
        if artifact_source is not None:
            raise engine_artifactcontext.ArtifactContextError(
                "destination_unresolved", "Source script unavailable."
            )
        if not source_path_required:
            return None, disk_stem
        abort(404)
    # 磁盘面板默认 safe：它有自己的原始产物，那是 safe worker 产出的世界。
    # 归档出处的冷回放例外——按回执自己的档位解析（native 离线就拒绝）。
    disk_run = _disk_panel_run(info["script"])
    return (
        engine_enginesession.resolve(
            project_root=root,
            script=info["script"],
            entry=info["entry"],
            stem=disk_stem,
            execution_profile=execution_profile or engine_enginesession.PROFILE_SAFE,
            **({"existing_only": True} if existing_only else {}),
            **({"run": disk_run} if disk_run is not None else {}),
            **_artifact_kwargs(artifact_source),
        ),
        disk_stem,
    )


def _note_handoff_render(stem: str, *, code: str | None = None, **facts) -> None:
    """把这次渲染的结论记进进程内结论表（ADR 0131 第六节），供 `GET /api/handoff/render-status` 查询。

    只读取这次本来就要做的渲染的结果，不触发任何执行；没有交接在查时也记（几个标量，零 IO）。
    **任何失败都不许影响渲染响应。**
    """
    try:
        project = current_ctx().path  # 取不到项目也在保护范围内：结论表是旁路
        if code is None:
            engine_handoffreceipt.record_ok(project, stem, **facts)
        else:
            engine_handoffreceipt.record_failed(project, stem, code)
    except Exception:  # noqa: BLE001 —— 结论表是旁路，不许拖累渲染
        LOG.debug("交接渲染结论记录失败", exc_info=True)


def _note_handoff_failure(stem: str, exc: BaseException) -> None:
    """渲染路上的失败里，哪些是这次渲染的终局（ADR 0131 §六）：worker 的 `WorkerError`，以及选中原件
    核对不上的 `ArtifactContextError`（409）。可重试的不记——前端重排后的那次渲染才是结论，抢记一个失败会把它挡住。
    """
    if isinstance(exc, engine_pool.WorkerError) or (
        isinstance(exc, engine_artifactcontext.ArtifactContextError) and not exc.retryable
    ):
        _note_handoff_render(stem, code=exc.code)


def _handoff_target_stem(rel_id: str) -> str:
    """面板 id → 结论表匹配用的 stem，判据与 `_resolve_engine_worker` 一致（runtime 素材查注册表，磁盘面板经 `Registry.artifact_stem`，CLI 的 `handoff.resolve_target` 同一个函数）。"""
    try:
        if engine_runtimeasset.is_runtime_id(rel_id):
            info = _resolve_runtime_asset(rel_id)
            return info["stem"] if info else ""
    except Exception:  # noqa: BLE001 —— 结论表是旁路
        return ""
    try:
        return _disk_panel_rel(rel_id)[0]
    except Exception:  # noqa: BLE001 —— 同上：读注册表失败不许盖掉真正的渲染错误，退回文件名 stem（与改动前一致）
        return Path(rel_id).stem


@app.get(security.HANDOFF_STATUS_PATH)
def api_handoff_render_status():
    """`tavotto open` 查「`since` 之后某项目某 stem 的第一份渲染结论」（ADR 0131 第六节）。

    认证由 guard 管：cookie / 完整 secret / 只对本端点有效的 scoped 只读 token。响应不回显路径、不含 traceback。
    """
    project = request.args.get("project", "")
    stem = request.args.get("stem", "")
    try:
        since = float(request.args.get("since", ""))
    except ValueError:
        since = float("nan")
    if not project or not stem or not math.isfinite(since):
        return jsonify({"error": "参数无效", "code": "bad_handoff_query"}), 400
    return jsonify(engine_handoffreceipt.query(project, stem, since))


@app.post("/api/handoff/display-ack")
def api_handoff_display_ack():
    """重复交接命中已显示面板时，前端回一条「这张图当前的渲染状态」（ADR 0131 第六节修订 2026-10-18）。

    只有会话 cookie / 完整 secret 能写（guard 的 scoped 只读 token 只认 GET render-status）；
    结论按**当前时间**记进 `LEDGER`，键与形状同 `_note_handoff_render`，`verified` 仍由 `summarize` 判。
    """
    ack = engine_handoffreceipt.parse_ack(request.get_json(silent=True))
    stem = _handoff_target_stem(ack["id"]) if ack else ""
    if ack is None or not stem:
        return jsonify({"error": "参数无效", "code": "bad_handoff_ack"}), 400
    try:
        registry_match = bool(current_registry().for_stem(stem))
    except Exception:  # noqa: BLE001 —— 结论表是旁路，查不到注册表按不匹配（verified=false）
        registry_match = False
    engine_handoffreceipt.record_ack(current_ctx().path, stem, ack, registry_match=registry_match)
    return jsonify({"ok": True})


@app.post("/api/engine/prewarm")
def api_engine_prewarm():
    """项目打开后为一张图**提前取渲染会话**（ADR 0160）：只起会话，不 build、不出图、不写盘、不发事件。

    与 `/api/engine/render` 开头同一扇门（`_engine_worker`），所以「谁来渲染」的判据仍只有
    `enginesession.resolve()`；native 档的 runtime 图不预热（native 会话不进池）。
    判定同步做（只读、不起进程），取会话在后台线程里；任何失败静默。恒 200，body 说明结果。
    """
    body = request.get_json(silent=True) or {}
    rel_id = body.get("id", "")
    if not isinstance(rel_id, str) or not rel_id:
        return jsonify({"status": "skipped", "reason": "no_id"})
    ctx = current_ctx()
    try:
        # 项目的解释器还没定下来时不预热：取会话会先走「换不换解释器」的决定（体检候选、记住 / 采用项目环境），
        # 那是写用户配置的动作，不该发生在用户什么都没点的时候。已定的项目取会话只复用这个决定。
        if engine_pool.peek_project_resolution(str(ctx.path)) is None:
            return jsonify({"status": "skipped", "reason": "environment_undecided"})
        if engine_runtimeasset.is_runtime_id(rel_id):
            info = _resolve_runtime_asset(rel_id)
            if info is None:
                return jsonify({"status": "skipped", "reason": "unknown"})
            if (
                engine_enginesession.profile_of(str(ctx.path), rel_id)
                != engine_enginesession.PROFILE_SAFE
            ):
                return jsonify({"status": "skipped", "reason": "native"})
            script = info["script"]
        else:
            panel = _disk_panel(safe_resolve(rel_id))[1]
            if panel is None:
                return jsonify({"status": "skipped", "reason": "not_script"})
            script = panel["script"]
        # 环境决定必须是纯空操作（只读判据）：真决定会体检候选、跑项目自带的解释器、写项目记录。
        # 池里 `PURPOSE_PREWARM` 在跑 deciders 之前还有一道同判据的硬挡，这里只是让响应早点说明
        if not engine_pool.environment_decision_is_noop(str(ctx.path), script):
            return jsonify({"status": "skipped", "reason": "environment_needs_decision"})
    except Exception:  # noqa: BLE001 —— 预热是旁路，解析不了就不预热
        return jsonify({"status": "skipped", "reason": "unresolvable"})

    def work():
        with bound_project(ctx), engine_pool.acquire_purpose(engine_pool.PURPOSE_PREWARM):
            _engine_worker(rel_id)  # 只取会话：build 仍由第一次真渲染惰性触发

    status = engine_prewarm.PREWARM.request(
        (str(ctx.path), rel_id),
        work,
        alive=engine_pool.alive_count(),
        # 上限唯一出处 `max_alive()`（ADR 0159，按内存自适应）；它不能在持 `_lock` 时调——这里在锁外
        cap=engine_pool.max_alive() - 1,
    )
    return jsonify({"status": status})


@app.post("/api/engine/render")
def api_engine_render():
    """应用全量 override 列表并重渲染，返回新 manifest 与版本号。

    首次调用会触发脚本 build（fig9 数秒；heavy 脚本 Phase 1 处理异步化）。

    可选 `preview_dpi`：本次预览 SVG 里**嵌入位图**的分辨率（缺省是 worker 的
    `--preview-dpi`）。纯矢量图上它毫无影响（实测 72→300 耗时与体积完全相同），
    含 imshow 的面板上 200→100 能把这条 render 的 canvas_draw 砍掉近一半、
    SVG 体积降到四分之一。前端只在**含图像元素的面板**的连续调整期间发它
    （松手即回默认 dpi），见 docs/perf-baseline.md 与 web 侧 useEngineSync。

    可选 `inline_svg`：响应里一并带上本次的预览 SVG 文本。前端一律发它——
    `/api/engine/svg` 是第二跳 GET，读的是磁盘上那一份，另一个变体/标签页的
    渲染插进来就会与本次 manifest 错配（元素框对不上图）。端点保留兼容，
    但新代码不要再用两跳。

    响应恒带 `preview`（ADR 0022）：这一版该用哪种预览表示法。**要了
    `inline_svg` 却没有 `svg`** 不是错误——`preview.mode == "raster"` 时
    worker 按硬闸决定不把那份 SVG 读进内存，manifest / warnings / timings /
    rev 一样不少。老 worker 不返回它时字段整个不出现。

    可选 `include_figure_execution`（严格布尔）：请求在成功响应里附带**本次**执行的
    正证 `figure_execution`。它只增加证据，不改渲染命令、冷 build、依赖重试与错误
    语义；任何一项事实不成立时只省略该字段，绝不把原本成功的渲染改成 409。
    """
    body = request.get_json(force=True)
    include_figure_execution = body.get("include_figure_execution", False)
    if not isinstance(include_figure_execution, bool):
        return jsonify(
            {
                "error": f"include_figure_execution 必须是布尔值: {include_figure_execution!r}",
                "code": "invalid_include_figure_execution",
                "params": {"value": repr(include_figure_execution)},
            }
        ), 400
    # 可选 `purpose`（闭集）：`foreground`（缺省 = 老前端）/ `neighbour`（跨图对齐的顺手补渲染，ADR 0159）。
    # neighbour 不刷新池的 LRU 时间；需要冷启动而池已满时不做（409 + `background_render_deferred`，前端保留旧画面）。
    purpose = body.get("purpose", engine_pool.PURPOSE_FOREGROUND)
    if purpose not in engine_pool.PURPOSES:
        return jsonify(
            {
                "error": f"purpose 必须是 {' / '.join(engine_pool.PURPOSES)}: {purpose!r}",
                "code": "invalid_purpose",
                "params": {"value": repr(purpose)},
            }
        ), 400
    with engine_pool.acquire_purpose(purpose):
        return _api_engine_render_body(body, include_figure_execution=include_figure_execution)


def _api_engine_render_body(body, *, include_figure_execution=False):
    origin = _figure_origin_request(body)
    if "chart" in body:
        # 声明式图表按 model/data 计算，没有用户代码执行可签；不加正证字段。
        return _api_chart_render_body(body)
    if "chart_source" in body:
        return jsonify({"code": "chart_model_invalid", "error": "chart source requires chart"}), 422
    rel_id = body.get("id", "")
    try:
        artifact_source = (
            None
            if origin is not None
            else _artifact_source(
                rel_id,
                body.get("source_policy"),
                body.get("expected_source"),
                body.get("patches"),
                body.get("confirmed_reconstruction_sha256"),
            )
        )
    except engine_artifactcontext.ArtifactContextError as exc:
        # 原件在进渲染之前就核对不上（期望字节过期、读不了、已有编辑基线）：同样是这次渲染的终局
        _note_handoff_failure(_handoff_target_stem(rel_id), exc)
        raise
    inline_svg = bool(body.get("inline_svg"))
    # 参数校验先做完再进渲染：混在下面那个 try 里的话，worker 响应的
    # JSONDecodeError（也是 ValueError）会被当成「preview_dpi 写错了」
    raw_dpi = body.get("preview_dpi")
    try:
        # `is not None` 而不是真值判断：显式发了 0 是写错了，不是「没给」
        preview_dpi = int(raw_dpi) if raw_dpi is not None else None
    except (TypeError, ValueError):
        return jsonify(
            {
                "error": f"preview_dpi 必须是整数: {raw_dpi!r}",
                "code": "invalid_preview_dpi",
                "params": {"value": repr(raw_dpi)},
            }
        ), 400
    if preview_dpi is not None and preview_dpi <= 0:
        return jsonify(
            {
                "error": f"preview_dpi 必须为正: {preview_dpi}",
                "code": "invalid_preview_dpi",
                "params": {"value": str(preview_dpi)},
            }
        ), 400
    t0 = time.time()
    t_get = time.perf_counter()
    # 取会话会起解释器 / 准备环境，必须在这段静默等待之前给界面进度。
    # 此时还不知道 worker.built，不把「准备中」谎报成冷启动。
    pj = current_ctx().id
    # 后台补渲染可能被暂缓（不起会话）：没有人在等它，不报「准备中」，免得暂缓时还要补一个终局事件
    foreground = engine_pool.current_purpose() == engine_pool.PURPOSE_FOREGROUND
    if foreground:
        sse_publish("render.preparing", {"pj": pj, "id": rel_id})
    acquire_mark = engine_pool.acquire_mark()
    try:
        # 前台取会话期间后台预热让路（不开新的；已在飞的在池锁上与这一路合并成同一条会话）
        with (
            engine_prewarm.PREWARM.foreground(),
            engine_pool.stage_observer(_preparing_stage_relay(pj, rel_id))
            if foreground
            else contextlib.nullcontext(),
        ):
            # 渲染端点独有冷重放：活会话照常准入；冷进程沿 runtime 渲染同一授权链
            # 重放归档输入并核验后采用新 receipt（PR03）。specfix/PNG/导出等其余
            # origin 消费者维持严格准入，由采用后的活 receipt 自然恢复。
            origin_session = (
                _figure_origin_render_session(rel_id, origin, artifact_source=artifact_source)
                if origin is not None
                else None
            )
            if origin_session is not None:
                worker, stem = origin_session.worker, origin_session.stem
            else:
                worker, stem = _engine_worker(rel_id, **_artifact_kwargs(artifact_source))
        # 取会话的时间不在 worker 的 timings/build 里，单独保留原有计时。
        get_ms = round((time.perf_counter() - t_get) * 1000, 3)
        # `worker_get_ms` 的分段（池 acquire 里量的；没经过池的原生会话为空）
        acquire_segments = engine_pool.acquire_timings(acquire_mark, worker)
        info = (
            {"script": origin_session.script, "entry": origin_session.entry}
            if origin_session is not None
            else current_registry().for_stem(stem) or {}
        )
        cold = not worker.built
    except Exception as exc:
        if isinstance(exc, engine_pool.WorkerError) and exc.code == engine_pool.BACKGROUND_DEFERRED:
            # 不是失败：没有 render.* 事件、不进交接结论，前端保留旧画面
            return jsonify(
                {"error": str(exc), "code": engine_pool.BACKGROUND_DEFERRED, "deferred": True}
            ), 409
        # worker 启动 / 环境解析失败（WorkerError、原件核对不上）也是「那一次渲染」的失败结论：
        # 不记结论 CLI 会白等到 timeout（ADR 0131 §六）。此时 stem 还没拿到，按
        # `_resolve_engine_worker` 同一判据反推（旁路，任何失败都不影响原异常）。
        _note_handoff_failure(_handoff_target_stem(rel_id), exc)
        # 准备态同样须有终局；原异常留给原有 Flask handler，HTTP/code 不变。
        sse_publish("render.failed", {"pj": pj, "id": rel_id, "error": str(exc)})
        raise
    # 进度与终局事件都得带 pj：前端 renderStore 按 fileId 索引且不分项目，不带的话
    # 另一个标签页里同名的面板（到处都是的 Fig1.pdf）会跟着显示「正在构建…」
    sse_publish(
        "render.started", {"pj": pj, "id": rel_id, "cost": info.get("cost", ""), "cold": cold}
    )
    try:
        # 冷启动的第一次 build 就发生在这里（lazy 语义：打开面板不预跑脚本）。
        # 内置环境缺依赖时自动改用项目自己的 .venv 重试一次（ADR 0018）。
        def observe_render_worker(wk):
            engine_envdiag.record_render(
                current_ctx().path,
                getattr(wk, "python_source", ""),
                getattr(wk, "python_generation", ""),
            )

        # 正证必须绑到**这一次实际分派**：依赖重试换了 worker 时，旧代次的事实
        # 不能拿来签新响应。分派前冻结，响应后逐项复核。
        dispatch_facts = {}

        def freeze_dispatch(wk):
            native = engine_enginesession.is_native(wk)
            dispatch_facts.update(
                worker=wk,
                generation=getattr(wk, "generation", None),
                native_epoch=getattr(wk, "snapshot_epoch", None) if native else None,
            )
            return {"include_figure_execution": True} if include_figure_execution and native else {}

        if origin_session is not None:
            resp = origin_session.call(
                "override",
                body.get("patches", []),
                preview_dpi,
                inline_svg=inline_svg,
                **freeze_dispatch(origin_session.worker),
            )
        else:

            def render_override(wk, st):
                extra = freeze_dispatch(wk)
                return wk.override(
                    st, body.get("patches", []), preview_dpi, inline_svg=inline_svg, **extra
                )

            worker, stem, resp = _engine_attempt(
                rel_id,
                worker,
                stem,
                render_override,
                artifact_source=artifact_source,
                progress_pj=pj,
                observe_worker=observe_render_worker,
            )
    except engine_pool.WorkerError as exc:
        if exc.code == engine_pool.BACKGROUND_DEFERRED:
            # 被淘汰后的那次重取撞上「池已满」：这次补渲染作罢。render.started 已发过，补一个中性终局收掉「构建中」
            sse_publish("render.done", {"pj": pj, "id": rel_id})
            return jsonify(
                {"error": str(exc), "code": engine_pool.BACKGROUND_DEFERRED, "deferred": True}
            ), 409
        if exc.code == "queue_superseded":
            # 拖动 / 连续调参时排队里的旧请求被同一张图的新请求顶掉是常态，不是故障：记 ERROR 会刷满
            # 诊断包的报错清单、把真报错挤出去（反馈包 TVD-MDBH 一分钟 38 条）。响应与事件照旧。
            LOG.info("引擎渲染被同图新请求顶替: %s", stem)
        else:
            LOG.error("引擎渲染失败: %s: %s", stem, exc)
        _note_handoff_render(stem, code=exc.code)
        # 按新改指表 build 过、只是图名变了（stems 由数据决定，`unknown_stem`）：注册表按这次 build 的真实
        # 产出重新登记，新图在素材库里出现（ADR 0106 §五）
        # 一张都没出（`unknown_stem` 被换成 `no_figures_captured*`）同样是按新表跑出的权威结果：旧 stems 要摘掉
        # ——这个判据在换码**之后**：这里看到的已是换过的码（Codex 评 #716 P2）
        if exc.code in _RESYNC_RENDER_CODES:
            _resync_registration(current_ctx(), worker)
        sse_publish("render.failed", {"pj": pj, "id": rel_id, "error": str(exc)})
        evidence = _svg_execution_result(worker)
        fact = exc.extra.get(
            "figure_snapshot_invalidation", evidence.get("figure_snapshot_invalidation")
        )
        return jsonify(_worker_error_payload(exc, figure_snapshot_invalidation=fact)), getattr(
            exc, "http_status", 500
        )
    except engine_artifactcontext.ArtifactContextError as exc:
        _note_handoff_failure(stem, exc)
        sse_publish("render.failed", {"pj": pj, "id": rel_id, "error": str(exc)})
        raise
    except Exception as exc:
        # 事件契约是「render.started 之后必有 done 或 failed」，与异常类型无关：
        # 前端文件级 building 表只由这两个事件清（#478）。重试路上的
        # `_engine_worker` 会 abort(404)、没被翻成 WorkerError 的 OSError 也会
        # 落到这里——照样补发 failed，响应仍交给 Flask 原样处理（404 还是 404）。
        LOG.exception("引擎渲染异常: %s", stem)
        sse_publish("render.failed", {"pj": pj, "id": rel_id, "error": str(exc)})
        raise
    # 阶段计时：worker 的 script_build/patch_apply/manifest/canvas_draw +
    # 控制面的 queue_wait/total。日志里一行结构化（可 grep 可喂脚本），响应里
    # 原样交给前端——「慢」这件事必须能指到具体某一段上，不能靠猜。
    timings = {**(resp.get("timings") or {}), **acquire_segments, "worker_get_ms": get_ms}
    # 服务端在这次请求上花的总时间（取会话起、到组装响应前）。前端拿「请求往返 − 它」
    # 就是传输 + JSON 解析——没有它，松手到落定的那 0.5 秒分不清是后端慢还是搬运慢
    # （2026-09-23 一份 M2 Pro 报告里 commit→权威 500ms，而 worker 各段加起来说不清）
    timings["server_ms"] = round((time.perf_counter() - t_get) * 1000, 3)
    LOG.info(
        "引擎渲染: %s %.0fms%s timings=%s",
        stem,
        (time.time() - t0) * 1000,
        engine_logsafe.known("（冷启动）" if cold else "", ("（冷启动）", "")),
        json.dumps(timings, sort_keys=True),
    )
    # 渲染途中改了指认（ADR 0106 §五）：这张图是按旧位置的数据画的——不交给界面（409 可重试，
    # 前端当 stale 重排）。核对与物化同在改指表的锁里。按**会话自己**的项目根与代次核对（与写回 /
    # 导出同一写法）：native 会话不改指、没有代次，不拦；不去读请求上下文里的项目
    try:
        if getattr(worker, "figures_dir", None):
            with engine_inputremap.landing(
                worker.figures_dir, getattr(worker, "remap_generation", None)
            ):
                pass
    except engine_inputremap.RemapChanged as exc:
        sse_publish("render.failed", {"pj": pj, "id": rel_id, "error": str(exc)})
        raise
    sse_publish("render.done", {"pj": pj, "id": rel_id, "rev": worker.rev})
    _note_handoff_render(
        stem,
        registry_match=bool(info),
        manifest_elements=len((resp.get("manifest") or {}).get("elements") or []),
    )
    if origin_session is None:
        _resync_registration(current_ctx(), worker)
    if engine_runtimeasset.is_runtime_id(rel_id):
        # 重开文档时的首帧占位从这里来：刷新 materialized cache 的预览与
        # metadata（描述符取自本会话 build 响应，只复制文件、不二次执行）。
        _materialize_runtime(
            info.get("script", ""),
            info.get("entry", ""),
            worker.last_build_descriptors,
            remap_generation=getattr(worker, "remap_generation", None),
            run=getattr(worker, "run", None),
            # 这张 SVG 是按请求里的 patches 画的：按它的内容记一份变体（读端按状态取，不取「最近一次」）
            patches_by_stem={stem: body.get("patches", [])},
            **({"origin_session": origin_session} if origin_session is not None else {}),
        )
    out = {
        "rev": worker.rev,
        "manifest": resp["manifest"],
        "warnings": resp.get("warnings", []),
        "timings": timings,
        **_svg_execution_result(worker),
    }
    if include_figure_execution:
        evidence = _figure_execution_evidence(
            worker,
            source_id=rel_id,
            script=origin_session.script if origin_session is not None else info.get("script", ""),
            patches=body.get("patches", []),
            resp=resp,
            dispatch_worker=dispatch_facts.get("worker"),
            generation=dispatch_facts.get("generation"),
            native_epoch=dispatch_facts.get("native_epoch"),
        )
        # 缺正证只省略字段：普通成功不因证据不足改判。
        if evidence is not None:
            out["figure_execution"] = evidence
    if origin_session is not None:
        origin_session.check()
        out["figure_origin"] = origin_session.origin
        if origin_session.adopted:
            out["figure_origin_adopted"] = True
    # build 成功、但沙盒里 glob 回空而脚本目录里有文件（图可能是空的，#1254）：同形的引导随成功响应走，
    # 出图结果与状态码不变；没有就不加这个字段
    hint = engine_pool.workdir_hint_of_build(worker)
    if hint is not None:
        out["workdir_hint"] = hint
    # 脚本写已有文件被系统拒绝（别的程序占着 / 只读），这一笔改写进了本次运行的覆盖层：图照常出，界面一枚胶囊说清楚
    # 这次没写进去（项目相对路径，只给本机界面；没有就不加这个字段）
    locked = engine_pool.locked_writes_of_build(worker)
    if locked:
        out["locked_writes"] = locked
    # 没要就不加这个字段（响应形状对老调用方一字不变）
    if inline_svg and "svg" in resp:
        out["svg"] = resp["svg"]
    # 这一版预览该用什么画法（ADR 0022）。**要了 inline_svg 却没拿到 svg**
    # 的正常形态就在这里：`preview.mode == "raster"` 表示 worker 按硬闸决定
    # 不读那份 SVG（不是渲染失败），前端据此走位图编辑预览。
    # 老 worker 不返回 `preview` 时这个字段整个不出现，前端维持既有行为。
    if "preview" in resp:
        out["preview"] = resp["preview"]
    # 这张图还欠着几条还原（`overrides.apply` 的 `unrestored`，Codex #549 第八轮）：
    # 前端据此把 native 面板标成「与文档不一致」。老 worker 不给时字段整个不出现
    if "unrestored" in resp:
        out["unrestored"] = resp["unrestored"]
    if artifact_source is not None:
        out["artifact_source"] = artifact_source
        if (backed := _source_backed_result(worker, artifact_source)) is not None:
            out["source_backed"] = backed
    elif _is_unverified_png_render(rel_id, body.get("source_policy")):
        # 受守 PNG 源（selected-artifact）是显式选择，省略 policy 的旧请求语义不变（docs/rules/backend/
        # figure-capture-and-execution.md「选择具体产物的受限源图上下文」），所以不拒绝；但这次渲染重跑了脚本、
        # 产物没与已存 PNG 字节核对——机器可读地标出，调用方不得把它当作已验证（#1145）。
        out["source_unverified"] = {"reason": "source_policy_missing", "kind": "png"}
    switched = g.pop("environment_switched", None)
    if switched:
        # 同上：加字段不改老形状。只在**真的发生了自动切换**的那一次响应里出现。
        out["environment_switched"] = switched
    return jsonify(out)


@app.post("/api/engine/specfix")
def api_engine_specfix():
    """按出版规范修一张图（桌面「问题」面板的修复，ADR 0080 / 0051）。

    请求：`{id, patches, scale, profile, only?}`——`patches` 是这张图**此刻**的全量
    override 列表（B0），`scale` 是它在页面上的缩放比（摆放宽度 / 原生宽度），
    `profile` 是这份文档生效的那份规范全文（快照 + 期刊覆盖合并后的，与前端预检
    用的是同一份），`only` 是逐条修复时点名的 `[{rule, gid}]`；不给 = 全部处理
    （建议档不在内）。

    流程：B0 渲染 → `specfix.plan()` → 候选渲染 → `specfix.verdict()`
    →（新增 / 加重了裁切或文字压进别的子图时）外边距局部修复，最多
    `normalize.MAX_REPAIR_ROUNDS` 轮 → 通过则回 `ok: true` 与**最终的全量列表**，
    由前端一次 commit 写进文档（一条历史、⌘Z 一次撤回）；不通过则 worker 回到
    B0、回 `ok: false` 与理由，**文档一个字不改**。请求的字体这台机器上没有时，
    字体那几条单独退出（`font_unavailable`），其余照常修。

    这个端点**只算不写**：不碰文档、不落盘、不写回源文件；worker 的热态在事务
    结束时要么是 B0，要么正是回给前端的那份列表（前端 commit 后照常重渲染一次），
    要么**不可信**（`replay_required: true`）：只有「每一次渲染都干净」的事务才算
    回滚成功——任何一次渲染带 warning 或抛异常，热态就不是它声称的那一份，worker 一律
    作废（`worker_retired: true`，下一次请求重新起、按全量列表重放，Codex #549 第七轮 P1）。

    **native 图（`tavotto run` 的 live Figure）不做**：在任何一次渲染之前回 409
    `specfix_native_unsupported`。那是用户自己的进程（ADR 0021），不能作废重起，而事务
    的回滚干净与否只有作废这一条兜底——native 的完整保证另在叠栈 PR 里做（ADR 0080）。
    """
    body = request.get_json(force=True) or {}
    origin = _figure_origin_request(body)
    if origin is None:
        _refuse_artifact_policy(body.get("source_policy"), body.get("expected_source"))
        _refuse_adopted_source(body.get("id", ""))
    rel_id = body.get("id", "")
    base = body.get("patches")
    if not isinstance(base, list):
        return jsonify({"error": "patches 必须是列表", "code": "invalid_patches"}), 400
    raw_scale = body.get("scale")
    try:
        scale = float(raw_scale)
    except (TypeError, ValueError):
        scale = float("nan")
    if not (scale > 0 and scale != float("inf")):
        return jsonify(
            {
                "error": f"scale 必须为正数: {raw_scale!r}",
                "code": "invalid_scale",
                "params": {"value": repr(raw_scale)},
            }
        ), 400
    profile = body.get("profile")
    if not isinstance(profile, dict) or not isinstance(profile.get("severity"), dict):
        return jsonify({"error": "profile 必须是一份完整的规范", "code": "invalid_profile"}), 400
    only = body.get("only")
    if only is not None and not (
        isinstance(only, list) and all(isinstance(o, dict) and o.get("rule") for o in only)
    ):
        return jsonify({"error": "only 必须是 [{rule, gid}] 列表", "code": "invalid_only"}), 400

    # native 图一次渲染都不做、那张 live 图一个字节都不碰：前端对 native 图本来就不给修复
    # 按钮，这里是后端自己的那道闸（界面之外的调用方、界面判据漏掉的那一刻）。**先按存下的
    # 档案判，再去解析会话**（Codex #549 r4106101158）：会话已结束的 native 图解析会抛
    # `native_session_offline`，前端就分不出「不支持」与「出错了」
    origin_session = _admit_figure_origin(rel_id, origin) if origin is not None else None
    if (
        engine_enginesession.is_native(origin_session.worker)
        if origin_session is not None
        else _specfix_profile(rel_id) == engine_enginesession.PROFILE_NATIVE
    ):
        return _specfix_native_unsupported()
    # 事务里**每一处**解析 worker 都只要 safe（入口这里 + 下面依赖重试里的那一处）
    try:
        worker, stem = (
            (origin_session.worker, origin_session.stem)
            if origin_session is not None
            else _engine_worker(rel_id, safe_only=True)
        )
    except NativeWorkerRefused:
        return _specfix_native_unsupported()
    # `clean`：这次事务里的每一次渲染都没有 warning、没有抛——只有这样，事务结束时
    # 的热态才是它声称的那一份（B0 或回给前端的列表）。判据收在这一个闭包里，而不是
    # 逐个回滚点各查各的：回滚点有好几处，漏一处就是一个永久被污染的 worker
    state = {"worker": worker, "stem": stem, "clean": True}

    def render(patches: list) -> dict:
        # 事务要渲染好几次、要好几秒：这期间另一个 `tavotto run` 会话可能到了屏障、把这张图
        # 的描述符换成 native（Codex #549 r4106101147）。每次渲染之前再问一次，变了就中止——
        # 不再渲染、不提交，safe worker 作废，那张 live 图不碰
        if origin_session is None:
            _require_route_unchanged(rel_id)
        try:
            if origin_session is not None:
                wk, st = origin_session.worker, origin_session.stem
                resp = origin_session.call("override", patches, None)
            else:
                wk, st, resp = _engine_attempt(
                    rel_id,
                    state["worker"],
                    state["stem"],
                    lambda w, s: w.override(s, patches, None),
                    safe_only=True,
                )
        except BaseException:
            state["clean"] = False
            raise
        state["worker"], state["stem"] = wk, st
        if resp.get("warnings"):
            state["clean"] = False
        return resp

    try:
        out = _specfix_transaction(render, base, scale, profile, only)
        # 提交之前最后问一次：最后一次渲染之后变的，同样不把列表交给前端去写
        if origin_session is not None:
            origin_session.check()
        else:
            _require_route_unchanged(rel_id)
    except (_SpecfixRouteChanged, NativeWorkerRefused):
        # 档案变了（渲染前 / 提交前的检查），或依赖重试重新解析拿到了 native 会话：
        # 中止、不提交，作废的是事务一直在用的那个 safe worker，native 那张图没碰过
        LOG.warning("按规范修图途中这张图改由 native 会话渲染，中止: %s", rel_id)
        _retire_hot_worker(state["worker"])
        return _specfix_native_unsupported()
    except engine_pool.WorkerError as exc:
        LOG.error("按规范修图失败: %s: %s", stem, exc)
        # 渲染半路死了（含回滚那一次）：热态未知，作废，下一次请求重新起、按全量列表重放
        _retire_hot_worker(state["worker"])
        return jsonify(_worker_error_payload(exc)), getattr(exc, "http_status", 500)
    except BaseException:
        # 事务本体自己出错时 worker 可能正停在候选上：同样不可信
        _retire_hot_worker(state["worker"])
        raise
    # 不干净：worker 作废（下一次请求重新起），前端按此刻的全量列表重放一次
    # （`replay_required`；`apply()` 把还原失败的键留在账上，重放时也会重试）
    out["worker_retired"] = not state["clean"] and _retire_hot_worker(state["worker"])
    out["replay_required"] = not state["clean"]
    if origin_session is not None:
        out["figure_origin"] = origin_session.origin
    return jsonify(out)


@app.post("/api/pro/quick-layout/plan")
def api_pro_quick_layout_plan():
    """一键排版（ADR 0199，高级功能 `quick-layout`）。**只算不写**，照 `/api/engine/specfix`：

    请求：`{panels: [{key, id, patches, box}], fixed: [{key, box}], page: {w, h, margin}, target, gap_mm, profile, label_pt, fix_spec, columns?, canvas: keep|fit, ratios?: {cols, rows}}`。成功时另回 `grid`（行列、每张图的格子、比例），前端画分隔线用。
    只有一张可排的图时做图内排版（`engine_quicklayout.plan_figure`，ADR 0199 §十二）：回的形状相同，另带 `mode: "figure"`、`grid: null`。
    `patches` 是每张图此刻的全量 override 列表（B0），`box` 是画布上的摆放（mm）。
    成功回 `{ok: true, panels: [{key, patches, box}], labels: [{key, x, y}], notes}`，由前端一次 commit；
    失败回 `{ok: false, code}`，每张图的 worker 回到 B0（或作废），**文档一个字不改**。
    权益判断在 `engine/quicklayout.py`（本路由不判，`test_license_callsites` 看护）。
    """
    body = request.get_json(force=True) or {}
    raw_panels = body.get("panels")
    if not isinstance(raw_panels, list):
        return jsonify({"error": "panels 必须是列表", "code": "invalid_panels"}), 400
    profile = body.get("profile")
    if not isinstance(profile, dict) or not isinstance(profile.get("severity"), dict):
        return jsonify({"error": "profile 必须是一份完整的规范", "code": "invalid_profile"}), 400
    page = body.get("page") if isinstance(body.get("page"), dict) else {}
    try:
        page = {k: float(page[k]) for k in ("w", "h")} | {"margin": float(page.get("margin") or 0)}
        label_pt = float(body.get("label_pt") or 8.0)
        gap_mm = float(body.get("gap_mm") if body.get("gap_mm") is not None else 3.0)
    except (KeyError, TypeError, ValueError):
        return jsonify({"error": "page / label_pt / gap_mm 不合规", "code": "invalid_options"}), 400
    if not engine_quicklayout.licensed():
        return jsonify({"ok": False, "code": "not_licensed"})

    states: list[dict] = []
    panels: list = []
    fixed = [
        {"key": str(f.get("key") or ""), "box": [float(v) for v in f.get("box")]}
        for f in body.get("fixed") or []
        if isinstance(f, dict) and isinstance(f.get("box"), list) and len(f["box"]) == 4
    ]
    seen: set[str] = set()
    for raw in raw_panels:
        if not isinstance(raw, dict) or not isinstance(raw.get("patches"), list):
            return jsonify({"error": "panel 形状不对", "code": "invalid_panels"}), 400
        rel_id, box = str(raw.get("id") or ""), raw.get("box")
        if not (isinstance(box, list) and len(box) == 4):
            return jsonify({"error": "box 形状不对", "code": "invalid_panels"}), 400
        # 同一张图摆了两次、native 图：只当固定盒子参与排位（ADR 0199 §一 / §二）
        if rel_id in seen or _specfix_profile(rel_id) == engine_enginesession.PROFILE_NATIVE:
            fixed.append({"key": str(raw.get("key") or ""), "box": [float(v) for v in box]})
            continue
        try:
            worker, stem = _engine_worker(rel_id, safe_only=True)
        except NativeWorkerRefused:
            fixed.append({"key": str(raw.get("key") or ""), "box": [float(v) for v in box]})
            continue
        seen.add(rel_id)
        state = {
            "id": rel_id,
            "worker": worker,
            "stem": stem,
            "clean": True,
            "base": list(raw["patches"]),
        }

        def render(patches: list, state=state) -> dict:
            _require_route_unchanged(state["id"])
            try:
                wk, st, resp = _engine_attempt(
                    state["id"],
                    state["worker"],
                    state["stem"],
                    lambda w, s: w.override(s, patches, None),
                    safe_only=True,
                )
            except BaseException:
                state["clean"] = False
                raise
            state["worker"], state["stem"] = wk, st
            if resp.get("warnings"):
                state["clean"] = False
            return resp

        states.append(state)
        panels.append(
            engine_quicklayout.Panel(
                key=str(raw.get("key") or ""),
                rel_id=rel_id,
                base=list(raw["patches"]),
                box=[float(v) for v in box],
                render=render,
            )
        )

    def rollback() -> bool:
        retired = False
        for st in states:
            if st["clean"]:
                try:
                    st_render = next(p.render for p in panels if p.rel_id == st["id"])
                    st_render(st["base"])
                except BaseException:  # noqa: BLE001 — 回不到 B0 就作废
                    st["clean"] = False
            if not st["clean"]:
                retired = _retire_hot_worker(st["worker"]) or retired
        return retired

    ql_ctx = _request_ctx()  # 并行渲染线程没有 request context，要钉在发起请求的项目上
    try:
        if len(panels) == 1:
            # 作用范围里只有一张可排的图：同一个按钮做「图内排版」（ADR 0199 §十二）。
            # 它有没有 ≥ 2 个主坐标轴要先渲出 B0 才知道（前端此刻不一定有精确 manifest），不够就回 too_few
            out = engine_quicklayout.plan_figure(
                panels[0],
                fixed=fixed,
                outer_gap_mm=gap_mm,
                page=page,
                target=str(body.get("target") or "double"),
                profile=profile,
                label_pt=label_pt,
                fix_spec=body.get("fix_spec") is not False,
                canvas=str(body.get("canvas") or "fit"),
            )
        else:
            out = engine_quicklayout.plan(
                panels,
                fixed,
                page=page,
                target=str(body.get("target") or "double"),
                gap_mm=gap_mm,
                profile=profile,
                label_pt=label_pt,
                fix_spec=body.get("fix_spec") is not False,
                columns=int(body["columns"])
                if isinstance(body.get("columns"), int)
                and not isinstance(body.get("columns"), bool)
                else None,
                canvas=str(body.get("canvas") or "fit"),
                ratios=body.get("ratios") if isinstance(body.get("ratios"), dict) else None,
                bind=(lambda: bound_project(ql_ctx)) if ql_ctx is not None else None,
            )
        for st in states:
            _require_route_unchanged(st["id"])
    except engine_quicklayout.QuickLayoutError as exc:
        LOG.info("一键排版没有排好: %s", exc)
        retired = rollback()
        return jsonify({"ok": False, "code": exc.code, "replay_required": retired})
    except (_SpecfixRouteChanged, NativeWorkerRefused, engine_pool.WorkerError) as exc:
        LOG.warning("一键排版途中渲染失败: %s", exc)
        retired = rollback()
        return jsonify({"ok": False, "code": "render_failed", "replay_required": retired})
    except BaseException:
        rollback()
        raise
    retired = False
    for st in states:
        if not st["clean"]:
            retired = _retire_hot_worker(st["worker"]) or retired
    out["replay_required"] = retired
    return jsonify(out)


@app.post("/api/pro/submission-check/plan")
def api_pro_submission_check_plan():
    """投稿核对（ADR 0216，高级功能 `submission-pack`）。**只算不写**，照一键排版：

    请求：`{journal_id, profile, accept?: [稳定 id], canvases: [{key, page: {w, h}, canvas_texts?, canvas_labels_known?,
    only_figure?, panels: [{key, id, patches, box}]}]}`。`only_figure` = 画布上除了这张图没有别的对象（改图宽的前提）。`patches` 是每张图此刻的全量 override 列表（B0），`box` 是画布上的摆放（mm）。
    成功回 `{ok: true, canvases: [{key, page, figures: [{key, patches, box}]}], requirements: [...], skipped: [...]}`，由前端
    一次 commit；失败回 `{ok: false, code}`，每张图的 worker 回到 B0（或作废），**文档一个字不改**。
    准备不了的画布（native 图、渲染出错）放进 `skipped`，其余照常（ADR 0216 §五）。
    权益判断在 `engine/submissioncheck.py`（本路由不判，`test_license_callsites` 看护）。
    """
    body = request.get_json(force=True) or {}
    raw_canvases = body.get("canvases")
    journal_id = body.get("journal_id")
    profile = body.get("profile")
    if not isinstance(raw_canvases, list) or not isinstance(journal_id, str) or not journal_id:
        return jsonify({"error": "canvases / journal_id 不合规", "code": "invalid_request"}), 400
    if not isinstance(profile, dict) or not isinstance(profile.get("severity"), dict):
        return jsonify({"error": "profile 必须是一份完整的规范", "code": "invalid_profile"}), 400
    accept = [a for a in body.get("accept") or [] if isinstance(a, str)]
    if not engine_submissioncheck.licensed():
        return jsonify({"ok": False, "code": "not_licensed"})

    states: list[dict] = []
    canvases: list = []
    skipped: list[dict] = []
    # 同一张图摆在几块画布上（或同一块画布上摆了几次）：共用一个 worker，每次渲染都带这一处自己的全量覆盖，
    # 顺序渲染互不影响；每一处是各自的 Figure（各自的覆盖、摆放、量值），结果分别落回各自的面板
    by_id: dict[str, dict] = {}

    def make_render(state: dict):
        def render(patches: list) -> dict:
            _require_route_unchanged(state["id"])
            try:
                wk, st, resp = _engine_attempt(
                    state["id"],
                    state["worker"],
                    state["stem"],
                    lambda w, s: w.override(s, patches, None),
                    safe_only=True,
                )
            except BaseException:
                state["clean"] = False
                raise
            state["worker"], state["stem"] = wk, st
            if resp.get("warnings"):
                state["clean"] = False
            return resp

        return render

    for raw in raw_canvases:
        if not isinstance(raw, dict) or not isinstance(raw.get("panels"), list):
            return jsonify({"error": "canvas 形状不对", "code": "invalid_request"}), 400
        key = str(raw.get("key") or "")
        try:
            page = {k: float((raw.get("page") or {})[k]) for k in ("w", "h")}
        except (KeyError, TypeError, ValueError):
            return jsonify({"error": "page 不合规", "code": "invalid_request"}), 400
        figures: list = []
        reason = None
        for p in raw["panels"]:
            box = p.get("box") if isinstance(p, dict) else None
            if not (isinstance(p, dict) and isinstance(p.get("patches"), list)):
                return jsonify({"error": "panel 形状不对", "code": "invalid_request"}), 400
            if not (isinstance(box, list) and len(box) == 4):
                return jsonify({"error": "box 形状不对", "code": "invalid_request"}), 400
            rel_id = str(p.get("id") or "")
            state = by_id.get(rel_id)
            if state is None:
                # native 图：这块画布这次先不带（ADR 0216 §五）
                if _specfix_profile(rel_id) == engine_enginesession.PROFILE_NATIVE:
                    reason = "native"
                    break
                try:
                    worker, stem = _engine_worker(rel_id, safe_only=True)
                except NativeWorkerRefused:
                    reason = "native"
                    break
                state = {
                    "id": rel_id,
                    "worker": worker,
                    "stem": stem,
                    "clean": True,
                    "base": list(p["patches"]),
                }
                by_id[rel_id] = state
                states.append(state)
            figures.append(
                engine_submissioncheck.Figure(
                    key=str(p.get("key") or ""),
                    rel_id=rel_id,
                    base=list(p["patches"]),
                    box=[float(v) for v in box],
                    render=make_render(state),
                )
            )
            state.setdefault(
                "figure", figures[-1]
            )  # 回滚按第一处的覆盖渲染（前端随后按各处此刻的覆盖重放）
        if reason is not None or not figures:
            skipped.append({"key": key, "reason": reason or "empty"})
            continue
        canvases.append(
            engine_submissioncheck.Canvas(
                key=key,
                page=page,
                figures=figures,
                canvas_texts=raw.get("canvas_texts") or [],
                canvas_labels_known=raw.get("canvas_labels_known") is not False,
                only_figure=raw.get("only_figure") is True,
            )
        )

    def rollback() -> bool:
        retired = False
        for st in states:
            if st["clean"]:
                try:
                    st["figure"].render(st["base"])
                except BaseException:  # noqa: BLE001 — 回不到 B0 就作废
                    st["clean"] = False
            if not st["clean"]:
                retired = _retire_hot_worker(st["worker"]) or retired
        return retired

    from .engine import journals as engine_journals

    cached = engine_journalfacts_remote.cached_bundle(journal_id)
    try:
        out = engine_submissioncheck.run(
            canvases,
            journal_id=journal_id,
            profile=profile,
            accept=accept,
            catalog=engine_submissioncheck.effective_catalog(),
            bundle=cached[1] if cached is not None else None,
        )
        for st in states:
            _require_route_unchanged(st["id"])
    except engine_submissioncheck.SubmissionCheckError as exc:
        LOG.info("投稿核对没有算成: %s", exc)
        retired = rollback()
        return jsonify({"ok": False, "code": exc.code, "replay_required": retired})
    except (_SpecfixRouteChanged, NativeWorkerRefused, engine_pool.WorkerError) as exc:
        LOG.warning("投稿核对途中渲染失败: %s", exc)
        retired = rollback()
        return jsonify({"ok": False, "code": "render_failed", "replay_required": retired})
    except engine_journals.JournalCatalogError:
        rollback()
        return jsonify({"ok": False, "code": "journal_unknown"})
    except BaseException:
        rollback()
        raise
    retired = False
    for st in states:
        if not st["clean"]:
            retired = _retire_hot_worker(st["worker"]) or retired
    out["skipped"] = skipped + list(out.get("skipped") or [])
    out["replay_required"] = retired
    return jsonify(out)


class _SpecfixRouteChanged(Exception):
    """修复事务途中，这张图「由谁渲染」变了（safe → native）。"""


def _specfix_profile(rel_id: str) -> str:
    """这张图此刻记在描述符里的那一档（`enginesession.profile_of`，与渲染路由同一个出处）。
    磁盘面板永远是 safe（`_engine_worker` 同一条规矩）。"""
    if not engine_runtimeasset.is_runtime_id(rel_id):
        return engine_enginesession.PROFILE_SAFE
    return engine_enginesession.profile_of(str(require_project()), rel_id)


def _require_route_unchanged(rel_id: str) -> None:
    """事务只在 safe 图上开始（native 在入口就拒了），所以「没变」= 此刻仍是 safe。"""
    if _specfix_profile(rel_id) != engine_enginesession.PROFILE_SAFE:
        raise _SpecfixRouteChanged(rel_id)


def _specfix_native_unsupported():
    return jsonify(
        {
            "error": "native 图暂不支持自动修复",
            "code": "specfix_native_unsupported",
            "params": {"product": engine_brand.PRODUCT_NAME},
        }
    ), 409


def _retire_hot_worker(worker) -> bool:
    """作废一条热态不可信的会话；回「真的作废了没有」。

    用的是「重新构建」与脚本变更**同一个原语**（`pool.invalidate`）：只让会话过期、
    不在这里起 worker，下一次请求按全量列表冷重放。native 会话是用户自己终端里的进程
    （ADR 0021），与 `/api/engine/invalidate` 一样不杀，回 False——specfix 端点在渲染之前
    就挡掉了 native，这一支只是兜底。
    """
    if engine_enginesession.is_native(worker):
        LOG.warning("按规范修图后热态不可信，但 native 会话不作废: %s", worker)
        return False
    # 热态不可信的只是这一条会话（它冻结的那份运行配置）；同脚本别的 argv 变体的会话不动
    if getattr(worker, "artifact_source", None) is None:
        engine_pool.invalidate(
            worker.script_name, worker.figures_dir, getattr(worker, "run", None), only_run=True
        )
    else:  # 选定产物的会话键里带产物身份，按脚本整体作废（旧行为）
        engine_pool.invalidate(worker.script_name, worker.figures_dir)
    LOG.warning("按规范修图后热态不可信，作废会话: %s", worker.script_name)
    return True


#: 事务本体在 `engine/specfix.transaction()`（ADR 0180：MCP 与桌面同一份）；
#: 这个名字留给端点与 `tests/test_specfix_real.py`。
_specfix_transaction = engine_specfix.transaction


# --- 修改方案（ADR 0206 §一，PR 1：后端契约与引擎；默认没有前端入口）------------------------------
# 长任务 = 后台线程 + 轮询（与 `ai_data_roles` 的 job / `understanding/<id>` 同一形状）：POST 立刻回 202 + 方案 id，
# 前端轮询 GET；终态（`ready` / `failed`）都是 200 + 稳定 code，不抛 500。只算不写：不碰文档、不落盘到用户目录、不写回源文件。
_CHANGE_PLAN_STATUS = {
    "invalid_change_plan": 400,
    "change_plan_no_comments": 400,
    "change_plan_unknown": 404,
    "change_plan_script_apply_failed": 500,
    "change_plan_script_data_unconfirmed": 400,
}
#: 方案里两张图的宽度（`RENDER_BUCKETS` 里的一档）
_CHANGE_PLAN_WIDTH = engine_changeplan.SNAPSHOT_WIDTH


def _change_plan_params(code: str) -> dict:
    """文案占位符的参数（只有 native 那条要产品名，与 `specfix_native_unsupported` 同一口径）。"""
    if code == "change_plan_native_unsupported":
        return {"params": {"product": engine_brand.PRODUCT_NAME}}
    return {}


def _change_plan_error(code: str, status: int | None = None):
    body = {
        "error": engine_changeplan.MESSAGES.get(code, code),
        "code": code,
        **_change_plan_params(code),
    }
    return jsonify(body), status or _CHANGE_PLAN_STATUS.get(code, 409)


def _change_plan_comments(body: dict, rel_id: str) -> list[dict] | None:
    """请求里的意见 → 清洗过的未处理意见列表；形状不对 None。`comments`（客户端给）与 `share_id`（后端按本机分享记录取最新版本）二选一。
    `share_id` 的记录必须就是**这个项目里这张图**的分享（别的图 / 别的项目 / 排版的意见不发给模型）。"""
    raw, share_id = body.get("comments"), body.get("share_id")
    if (raw is None) == (share_id is None):
        return None
    if share_id is not None:
        if not isinstance(share_id, str) or engine_reviewinbox.SHARE_ID.match(share_id) is None:
            return None
        rec = engine_reviewinbox.get(share_id)
        if (
            rec is None
            or not rec["delivered"]
            or rec["kind"] != "figure"
            or rec["target_id"] != rel_id
            or rec["project"] != _review_project()
        ):
            return None
        cleaned = [c for c in rec["comments"] if c["v"] == rec["latest_version"]]
    else:
        if not isinstance(raw, list) or len(raw) > 200:
            return None
        cleaned = [c for c in map(engine_reviewinbox.clean_comment, raw) if c is not None]
    return engine_changeplan.open_comments(cleaned)


@app.post("/api/change-plans")
def api_change_plans_create():
    """按审阅意见生成一份修改方案（**只算不写**）。请求：`{id, patches, source: "review", comments | share_id, client_request_id?}`；`source: "assistant"` 改带 `instruction`（改图助手里用户的原话）与可选的 `target`（选中元素 gid）——
    `patches` 是这张图此刻的全量 override 列表（B0）。同步只做能立刻判的事：请求形状、native（409 `change_plan_native_unsupported`）、
    没有脚本的图（409 `change_plan_not_editable`）、没连 AI（409 `change_plan_no_connection` 等）、同一张图已有方案任务（409 `change_plan_busy`）；
    其余交给后台线程，回 202 `{plan_id, state: "running"}`，用 `GET /api/change-plans/<plan_id>` 轮询。同一 `client_request_id` 回同一个任务。"""
    body = request.get_json(force=True, silent=True)
    if not isinstance(body, dict):
        return _change_plan_error("invalid_change_plan")
    rel_id, base = body.get("id"), body.get("patches")
    rid = body.get("client_request_id")
    source = body.get("source")
    if (
        not isinstance(rel_id, str)
        or not rel_id
        or not isinstance(base, list)
        or source not in engine_changeplan.SOURCES
        or (
            rid is not None
            and not (isinstance(rid, str) and engine_changeplan.REQUEST_ID.match(rid))
        )
        or any(k in body for k in ("figure_origin", "chart", "chart_source"))
    ):
        return _change_plan_error("invalid_change_plan")
    if engine_patchspec.canonicalize_with_diagnostics(base)[1]:
        return jsonify({"error": "patches 含无效条目", "code": "invalid_patches"}), 400
    script_mode = body.get("mode") == "script"
    previous_turn = None
    plan_intent = None
    add_prev, add_start = None, None
    plan_standard = None
    if source == "assistant" and not script_mode:
        # 出版规范 + 预检结论（只给助手来源的图内方案；形状不对 / 超限 = 400）
        try:
            plan_standard = engine_changeplan.clean_standard(body.get("standard"))
        except ValueError:
            return _change_plan_error("invalid_change_plan")
    # 上一轮对话（ADR 0214 §二）、意图、再加一条都只给助手来源的图内方案用；审阅来源 / 脚本方案带它们一律拒绝
    if any(k in body for k in ("previous_turn", "intent", "add_todo", "standard")) and (
        source != "assistant" or script_mode
    ):
        return _change_plan_error("invalid_change_plan")
    if source == "assistant" and "add_todo" in body:
        # 待办卡上「再加一条」（ADR 0214 §三）：来源方案 id + 这一句话；除此之外不带任何东西
        if any(
            k in body
            for k in (
                "comments",
                "share_id",
                "comment_ids",
                "instruction",
                "intent",
                "previous_turn",
            )
        ):
            return _change_plan_error("invalid_change_plan")
        from_plan = body.get("from_plan")
        if not isinstance(from_plan, str) or engine_changeplan.PLAN_ID.match(from_plan) is None:
            return _change_plan_error("invalid_change_plan")
        add_prev = engine_changeplan.load(current_ctx().id, from_plan)
        if add_prev is None:
            return _change_plan_error("change_plan_unknown")
        added = engine_changeplan.add_todo_rows(add_prev, body.get("add_todo"), rel_id)
        if added is None:
            return _change_plan_error("invalid_change_plan")
        comments, add_start = added
    elif source == "assistant":
        # 助手的一条指令 = 唯一一条「意见」；不带审阅意见 / 分享记录 / 来源方案
        if any(k in body for k in ("comments", "share_id", "from_plan", "comment_ids")):
            return _change_plan_error("invalid_change_plan")
        try:
            previous_turn = engine_changeplan.clean_previous_turn(body.get("previous_turn"))
        except ValueError:
            return _change_plan_error("invalid_change_plan")
        instruction = body.get("instruction")
        if "intent" in body:
            # 「把这些建议写成待办」（意图 todos）：必须带上一轮、不带用户的话（用内部固定的那句）
            if body["intent"] != "todos" or previous_turn is None or "instruction" in body:
                return _change_plan_error("invalid_change_plan")
            plan_intent = "todos"
            instruction = engine_changeplan.TODOS_INTENT_INSTRUCTION
        comments = engine_changeplan.assistant_comments(instruction, body.get("target"))
    elif script_mode:
        # 审阅方案卡上用户点「改脚本做剩下的」（ADR 0206 修订 2026-11-26）：只认「来源方案 id + 意见 id」，
        # 意见原文取自后端存档的那份方案，请求里再带任何意见文字 / 指令 / 分享记录一律拒绝
        if any(k in body for k in ("comments", "share_id", "instruction", "target")):
            return _change_plan_error("invalid_change_plan")
        from_plan = body.get("from_plan")
        if not isinstance(from_plan, str) or engine_changeplan.PLAN_ID.match(from_plan) is None:
            return _change_plan_error("invalid_change_plan")
        prev = engine_changeplan.load(current_ctx().id, from_plan)
        if prev is None:
            return _change_plan_error("change_plan_unknown")
        rows = engine_changeplan.review_script_rows(prev, body.get("comment_ids"), rel_id)
        comments = (
            engine_changeplan.review_script_comments(
                rows,
                engine_changeplan.figure_todo_labels(prev)
                if prev.get("source") == "assistant"
                else None,
            )
            if rows
            else None
        )
    else:
        if any(k in body for k in ("from_plan", "comment_ids")):
            return _change_plan_error("invalid_change_plan")
        comments = _change_plan_comments(body, rel_id)
    if comments is None:
        return _change_plan_error("invalid_change_plan")
    if not comments:
        return _change_plan_error("change_plan_no_comments")
    _refuse_artifact_policy(body.get("source_policy"), body.get("expected_source"))
    _refuse_adopted_source(rel_id)
    # native 图一次渲染都不做（同 specfix：用户自己的进程不能作废重起）；没有脚本的图（位图 / 无脚本面板）也在这里挡
    if _specfix_profile(rel_id) == engine_enginesession.PROFILE_NATIVE:
        return _change_plan_error("change_plan_native_unsupported")
    try:
        worker, _stem = _engine_worker(rel_id, safe_only=True)
    except NativeWorkerRefused:
        return _change_plan_error("change_plan_native_unsupported")
    except NotFound:
        return _change_plan_error("change_plan_not_editable")
    # 该脚本正有改图助手会话在跑：让路（与改写脚本同一个判据 `ai_bridge.script_busy`）
    script_name = getattr(worker, "script_name", None)
    if script_name and engine_ai.script_busy(require_project() / script_name):
        return _change_plan_error("change_plan_busy")
    selection = engine_changeplan.clean_selection(body)
    if selection is None:
        return _change_plan_error("invalid_change_plan")
    if script_mode and "connection" not in selection:
        # 脚本修改要明确的连接（决定 Agent 走哪条路由）；审阅来源只接用户点按钮那条路（上面核过来源方案与意见 id），不自动续走
        return _change_plan_error("invalid_change_plan")
    # 连接预检图内方案与脚本方案同一个：连接用不了（没连上 / 不支持）两条都走不通，回同一组稳定码，前端据此直接落回旧路径
    failure = engine_changeplan.connection_failure(selection)
    if failure is not None:
        return _change_plan_error(failure)
    ctx = current_ctx()
    try:
        task, created = engine_changeplan.begin(ctx.id, rel_id, rid)
    except engine_changeplan.PlanFailure as exc:
        return _change_plan_error(exc.code)
    if created:
        threading.Thread(
            target=_change_plan_script_thread if script_mode else _change_plan_thread,
            args=(
                (ctx, task, rel_id, list(base), comments, selection, body.get("target"), source)
                if script_mode
                else (
                    ctx,
                    task,
                    rel_id,
                    list(base),
                    comments,
                    source,
                    add_prev,
                    selection,
                    previous_turn,
                    plan_intent,
                    add_start,
                    plan_standard,
                )
            ),
            name=f"change-plan-{task.id[:8]}",
            daemon=True,
        ).start()
    # 新建的任务一律回 running（线程可能在这行之前就跑完了，终态留给轮询）；去重命中的回它此刻的状态
    state = "running" if created else task.state
    resp = jsonify({"plan_id": task.id, "state": state, "phase": task.phase})
    resp.status_code = 202 if state == "running" else 200
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.post("/api/change-plans/<plan_id>/revise")
def api_change_plans_revise(plan_id: str):
    """批注重改（高级版 `change-plan-rerun`，ADR 0206 §五）：在上一版的「修改后」上写批注，产出**同一张卡的下一版**。
    请求：`{notes: [{id, anchor: {kind: element, gid, box} | {kind: region, box} | {kind: overall}, text}], client_request_id?}`。
    未授权回 `{ok: false, code: "not_licensed"}`（与一键排版同口径；权益判断在 `engine/changeplan.py`，`test_license_callsites` 看护）。
    版本存储：每一版是**自己的方案**（新 `plan_id`、自己的 `before.png` / `after.png` / `plan.json`），带 `version`（上一版 + 1）与 `parent`（上一版 id）；
    base 仍是原 B0（`base_patches` 与基线指纹沿用），应用与基线核对不变。其余（同步预检、202 轮询、互斥、去重、热态作废与 `replay_required`）与创建方案相同。

    **脚本方案**（`kind: "script"`，ADR 0206 修订 2026-11-28）也能重改：必须带 `connection`（同创建脚本方案）；改脚本 Agent 在候选里**以上一版候选为起点**
    接着改（同一套预检、越界兜底、出图、diff），批注进 `<notes>` 数据块（元素锚翻成上一版「修改后」元素表里的名字）；基线仍是原始脚本 B0。
    磁盘上的脚本必须还是 B0 或正是上一版候选（已应用），否则同步回 409 `change_plan_figure_changed`，什么都不跑。"""
    body = request.get_json(force=True, silent=True)
    if not isinstance(body, dict):
        return _change_plan_error("invalid_change_plan")
    rid = body.get("client_request_id")
    notes = engine_changeplan.clean_notes(body.get("notes"))
    if (
        engine_changeplan.PLAN_ID.match(plan_id) is None
        or notes is None
        or (
            rid is not None
            and not (isinstance(rid, str) and engine_changeplan.REQUEST_ID.match(rid))
        )
    ):
        return _change_plan_error("invalid_change_plan")
    if not engine_changeplan.licensed():
        return jsonify({"ok": False, "code": "not_licensed"})
    ctx = current_ctx()
    prev = engine_changeplan.load(ctx.id, plan_id)
    if prev is None:
        return _change_plan_error("change_plan_unknown")
    if prev["version"] >= engine_changeplan.MAX_VERSIONS:
        return _change_plan_error("invalid_change_plan")
    rel_id, base = prev["base"]["target"], prev["base_patches"]
    _refuse_artifact_policy(body.get("source_policy"), body.get("expected_source"))
    _refuse_adopted_source(rel_id)
    if _specfix_profile(rel_id) == engine_enginesession.PROFILE_NATIVE:
        return _change_plan_error("change_plan_native_unsupported")
    try:
        worker, _stem = _engine_worker(rel_id, safe_only=True)
    except NativeWorkerRefused:
        return _change_plan_error("change_plan_native_unsupported")
    except NotFound:
        return _change_plan_error("change_plan_not_editable")
    script_name = getattr(worker, "script_name", None)
    if script_name and engine_ai.script_busy(require_project() / script_name):
        return _change_plan_error("change_plan_busy")
    selection = engine_changeplan.clean_selection(body)
    if selection is None:
        return _change_plan_error("invalid_change_plan")
    try:
        # 出版规范 + 预检结论（与新建助手方案同一份校验 / 上限；没带 = None，照旧）
        plan_standard = engine_changeplan.clean_standard(body.get("standard"))
    except ValueError:
        return _change_plan_error("invalid_change_plan")
    script_plan = prev.get("kind") == "script"
    if script_plan:
        # 改脚本要明确的连接（决定 Agent 走哪条路由），与创建脚本方案同一条
        if "connection" not in selection:
            return _change_plan_error("invalid_change_plan")
        try:
            _script_revise_start(ctx, prev)
        except engine_changeplan.PlanFailure as exc:
            return _change_plan_error(exc.code)
    failure = engine_changeplan.connection_failure(selection)
    if failure is not None:
        return _change_plan_error(failure)
    try:
        task, created = engine_changeplan.begin(ctx.id, rel_id, rid)
    except engine_changeplan.PlanFailure as exc:
        return _change_plan_error(exc.code)
    if created and script_plan:
        comments = engine_changeplan.script_revise_comments(
            prev, notes, engine_changeplan.manifest_of(ctx.id, plan_id), plan_standard
        )
        threading.Thread(
            target=_change_plan_script_thread,
            args=(
                ctx,
                task,
                rel_id,
                list(base),
                comments,
                selection,
                None,
                prev.get("source") or "assistant",
                prev,
            ),
            name=f"change-plan-{task.id[:8]}",
            daemon=True,
        ).start()
    elif created:
        threading.Thread(
            target=_change_plan_thread,
            args=(
                ctx,
                task,
                rel_id,
                list(base),
                notes,
                "review",
                prev,
                selection,
                None,
                None,
                None,
                plan_standard,
            ),
            name=f"change-plan-{task.id[:8]}",
            daemon=True,
        ).start()
    state = "running" if created else task.state
    resp = jsonify({"plan_id": task.id, "state": state, "phase": task.phase})
    resp.status_code = 202 if state == "running" else 200
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _change_plan_thread(
    ctx,
    task,
    rel_id,
    base,
    comments,
    source="review",
    prev=None,
    selection=None,
    previous_turn=None,
    intent=None,
    add_start=None,
    standard=None,
) -> None:
    """后台线程：钉在发起请求的项目上；任何结局都落成终态并放掉这张图的互斥。"""
    code, detail = "", ""
    try:
        with bound_project(ctx):
            plan, before_png, after_png = _change_plan_compute(
                task,
                rel_id,
                base,
                comments,
                source,
                prev,
                selection,
                previous_turn,
                intent,
                add_start,
                standard,
            )
            engine_changeplan.publish(task, ctx.id, plan, before_png, after_png)
    except engine_changeplan.PlanFailure as exc:
        code, detail = exc.code, exc.detail
        LOG.info("修改方案没有生成: %s %s", exc.code, exc.detail)
    except BaseException:  # noqa: BLE001 - 线程里不许丢结局：落成 change_plan_failed
        code = "change_plan_failed"
        LOG.exception("修改方案任务异常")
    finally:
        engine_changeplan.finish(task, code=code, detail=detail)
        if task.cancelled:
            engine_changeplan.forget_task(task)


def _change_plan_script_thread(
    ctx, task, rel_id, base, comments, selection, target, origin="assistant", prev=None
) -> None:
    """脚本修改的后台线程（ADR 0206 PR 6；`prev` 给了 = 批注重改）：钉在发起请求的项目上；任何结局都落成终态并放掉这张图的互斥。"""
    code, detail, params = "", "", {}
    try:
        with bound_project(ctx):
            plan, before_png, after_png, new_bytes, after_man = _change_plan_script_compute(
                ctx, task, rel_id, base, comments, selection, target, origin, prev
            )
            engine_changeplan.publish(
                task, ctx.id, plan, before_png, after_png, new_bytes, after_man
            )
    except engine_changeplan.PlanFailure as exc:
        code, detail, params = exc.code, exc.detail, exc.params
    except BaseException:  # noqa: BLE001 - 线程里不许丢结局
        code = "change_plan_failed"
        LOG.exception("修改方案（脚本）任务异常")
    finally:
        engine_changeplan.finish(task, code=code, detail=detail, params=params)
        if task.cancelled:
            engine_changeplan.forget_task(task)


_PLAN_SCRIPT_DEADLINE_S = 25 * 60


def _script_revise_start(ctx, prev: dict) -> tuple[bytes, bytes, bool]:
    """脚本方案批注重改的起点（ADR 0206 修订 2026-11-28）→ `(B0 字节, 上一版候选字节, 上一版此刻是否已应用)`。

    磁盘上的脚本只认两种状态：还是原始脚本 B0（上一版没应用，sha = 脚本组的 `base_sha256`），或正是上一版候选（上一版已应用，
    sha = `applied.after_sha256`；B0 从应用时那份备份取并核 sha）。别的（之后又改过脚本）→ `change_plan_figure_changed`，什么都不跑。
    候选字节被动过 / 方案不是脚本方案 → `change_plan_unknown`。"""
    ec = engine_changeplan
    group = ec.script_group(prev)
    if group is None:
        raise ec.PlanFailure("change_plan_unknown")
    info = group["script"]
    start = ec.script_new_bytes(ctx.id, prev["id"])
    if start is None or ec.sha256_bytes(start) != info["new_sha256"]:
        raise ec.PlanFailure("change_plan_unknown")
    try:
        disk = engine_scriptbackup.resolve(ctx.path, info["rel"]).read_bytes()
    except (OSError, engine_scriptbackup.ScriptEditError):
        raise ec.PlanFailure("change_plan_figure_changed") from None
    now = ec.sha256_bytes(disk)
    if now == info["base_sha256"]:
        return disk, start, False
    applied = prev.get("applied") if isinstance(prev.get("applied"), dict) else None
    if applied and now == info["new_sha256"] and applied.get("after_sha256") == now:
        try:
            _meta, original = engine_scriptbackup.load(_script_store(ctx), applied.get("backup"))
        except engine_scriptbackup.ScriptEditError:
            raise ec.PlanFailure("change_plan_figure_changed") from None
        if ec.sha256_bytes(original) == info["base_sha256"]:
            return original, start, True
    raise ec.PlanFailure("change_plan_figure_changed")


def _change_plan_script_compute(
    ctx, task, rel_id, base, comments, selection, target, origin="assistant", prev=None
):
    """脚本修改：渲染 B0 → Agent 在候选里改（`plan_only`，不写用户脚本）→ 越界核对 → 候选字节用 B0 渲染出「改后」→ 数据指纹 → 方案。
    → `(plan, before_png, after_png, 候选字节, 改后 manifest)`；失败抛 `PlanFailure`，**用户脚本一个字节不动**（越界被还原的除外，如实报告）。

    `prev` 给了 = 脚本方案的批注重改（ADR 0206 修订 2026-11-28）：候选以**上一版候选**为起点（`plan_start`）；基线仍是原始脚本 B0
    （diff、`base`、应用都相对 B0；「修改前」图沿用上一版那张）；出的是同一张卡的下一版（`version` + 1、`parent`）。"""
    ec = engine_changeplan
    try:
        worker, stem = _engine_worker(rel_id, safe_only=True)
    except NativeWorkerRefused:
        raise ec.PlanFailure("change_plan_native_unsupported") from None
    except NotFound:
        raise ec.PlanFailure("change_plan_not_editable") from None
    script = getattr(worker, "script_name", None)
    if not script:
        raise ec.PlanFailure("change_plan_not_editable")
    root = require_project()
    script_path = root / script
    prev_group = ec.script_group(prev) if prev is not None else None
    b0_bytes = start_bytes = None
    on_applied = False
    if prev is not None:
        if prev_group is None or prev_group["script"]["rel"] != script:
            raise ec.PlanFailure("change_plan_figure_changed")
        b0_bytes, start_bytes, on_applied = _script_revise_start(ctx, prev)
    instruction = comments[0]["text"] if comments else ""
    agent, model, endpoint_id, refused = _apply_connection(
        selection, "codex", selection.get("model"), None
    )
    if refused is not None:
        raise ec.PlanFailure("change_plan_script_unsupported", "connection")
    try:
        rev0 = engine_preparation._script_revision(str(root), script) or ""
        task.phase = "render_before"
        if prev is not None:
            # 「修改前」= 原图 B0：沿用上一版那张（上一版已应用时磁盘上不是 B0，重渲染出来的不是原图）
            before_path = ec.image_path(ctx.id, prev["id"], "before")
            try:
                before_png = before_path.read_bytes() if before_path is not None else b""
            except OSError:
                before_png = b""
            if not before_png:
                raise ec.PlanFailure("change_plan_unknown")
        else:
            before_png, _man = _change_plan_snapshot(
                _engine_attempt(
                    rel_id,
                    worker,
                    stem,
                    lambda w, s: w.preview_png_snapshot(s, base, _CHANGE_PLAN_WIDTH),
                    safe_only=True,
                )[2]
            )
    except (NativeWorkerRefused, _SpecfixRouteChanged):
        raise ec.PlanFailure("change_plan_native_unsupported") from None
    except engine_pool.WorkerError:
        raise ec.PlanFailure("change_plan_render_failed", "before") from None
    task.phase = "agent"
    # 图的真实入口：与改脚本路线（`/api/ai/run`）同一套解析（`render()` 入口 / 没有 `main()` 的 `__main__` 脚本不能写死 main）
    entry = "main"
    try:
        if engine_runtimeasset.is_runtime_id(rel_id):
            info = _resolve_runtime_asset(rel_id)
        else:
            info = _disk_panel(safe_resolve(rel_id))[1]
        entry = str((info or {}).get("entry") or "main")
    except (NotFound, OSError):
        pass
    hooks = _ai_task_hooks(ctx, script, entry)
    context = {"stem": stem, "gid": target, "scope": "element" if target else "figure"}
    try:
        sid = engine_ai.run(
            agent,
            script,
            instruction,
            str(root),
            context=context,
            on_event=None,
            model=model,
            effort=selection.get("effort") or None,
            endpoint_id=endpoint_id,
            on_changed=None,
            task_hooks=hooks,
            plan_only=True,
            **({"plan_start": start_bytes} if start_bytes is not None else {}),
        )
    except engine_ai.AgentError as exc:
        LOG.warning("脚本修改方案没能起 Agent: %s", exc.code)
        raise ec.PlanFailure("change_plan_script_agent_failed", exc.code) from None
    deadline = time.monotonic() + _PLAN_SCRIPT_DEADLINE_S
    outcome = None
    cancel_sent = False
    while outcome is None:
        outcome = engine_ai.plan_outcome(sid, str(root))
        if outcome is not None:
            break
        if (task.cancelled or time.monotonic() > deadline) and not cancel_sent:
            engine_ai.cancel(sid, str(root))
            cancel_sent = True
        if time.monotonic() > deadline + 120:
            raise ec.PlanFailure("change_plan_script_agent_failed", "timeout")
        time.sleep(0.4)
    over = outcome["overreach"] or {}
    if over.get("touched"):
        params: dict = {
            "files": list(over.get("files") or [])[:5],
            "total": int(over.get("total") or 0),
            "target_changed": bool(over.get("target_changed")),
        }
        if over.get("target_changed"):
            # 目标脚本在运行期间变了（分不清是用户保存还是 Agent 直接改）：**不自动还原**；此刻的字节与起跑快照各备份两处，
            # 用户点了「恢复到开始前的版本」才按快照还原（`restore-script`，核此刻摘要）
            try:
                store = _script_store(ctx)
                current = over.get("current_bytes")
                snap_rec = engine_scriptbackup.backup_only(
                    store, script, over["snapshot_bytes"], kind="change_plan_snapshot"
                )
                if isinstance(current, bytes):
                    engine_scriptbackup.backup_only(
                        store, script, current, kind="change_plan_conflict"
                    )
                    params["current_sha256"] = engine_scriptbackup.sha256(current)
                params["backup"] = snap_rec["id"]
                params["script"] = script
            except engine_scriptbackup.ScriptEditError as exc:
                LOG.warning("脚本方案冲突备份失败: %s", exc.code)
                params["backup_failed"] = True
        raise ec.PlanFailure("change_plan_script_overreach", "overreach", params)
    if task.cancelled:
        raise ec.PlanFailure("change_plan_script_agent_failed", "cancelled")
    # 换行风格归一到原脚本的（Windows 上文本模式写回会把整份换成 CRLF / LF）：diff、渲染、应用写入的都是归一后的字节
    new_bytes = outcome["new_bytes"]
    if new_bytes:
        new_bytes = ec.match_newlines(b0_bytes or outcome["base_bytes"], new_bytes)
    if outcome["status"] != "done" or outcome["outcome"] not in ("completed", "partial"):
        precheck = outcome.get("error") == "precommit_not_verified"
        raise ec.PlanFailure(
            "change_plan_script_check_failed" if precheck else "change_plan_script_agent_failed",
            str(outcome.get("error") or ""),
        )
    if (
        not new_bytes
        or new_bytes == outcome["base_bytes"]
        # 批注重改：相对起点（上一版候选）没改、或整份改回了原图，都算没改
        or (prev is not None and new_bytes in (start_bytes, b0_bytes))
    ):
        # Agent 没改脚本但回了话：话带回卡上显示（ADR 0214 §一 兜底），不只说「Agent 没有改动脚本」
        said = ec._clip_text(outcome.get("reply") or "", ec.MAX_AGENT_REPLY_CHARS)
        raise ec.PlanFailure(
            "change_plan_script_no_change", "", {"agent_reply": said} if said else None
        )
    if len(new_bytes) > ec.SCRIPT_MAX_BYTES:
        raise ec.PlanFailure("change_plan_too_large")
    task.phase = "render_after"
    after_png, data_confirm, after_man = _change_plan_script_render(
        ctx, task, script, script_path, root, stem, base, new_bytes, hooks, entry
    )
    if on_applied:
        # 上一版已应用：数据指纹的基线是上一版（不是 B0），上一版相对 B0 改过的数据要带过来，应用前照样问
        data_confirm = ec.merge_data_confirm(prev_group.get("confirm"), data_confirm)
    try:
        if (engine_preparation._script_revision(str(root), script) or "") != rev0:
            raise ec.PlanFailure("change_plan_figure_changed")
    except OSError:
        raise ec.PlanFailure("change_plan_figure_changed") from None
    plan = ec.build_script_plan(
        plan_id=task.id,
        target=rel_id,
        base_fingerprint=prev["base"]["fingerprint"] if prev else ec.fingerprint(rev0, base),
        comments=comments,
        script_rel=script,
        base_bytes=b0_bytes if prev is not None else outcome["base_bytes"],
        new_bytes=new_bytes,
        base_patches=base,
        source=origin,
        confirm=data_confirm,
        **(
            {"version": int(prev.get("version") or 1) + 1, "parent": prev["id"]}
            if prev is not None
            else {}
        ),
    )
    return plan, before_png, after_png, new_bytes, after_man


def _change_plan_script_render(
    ctx, task, script, script_path, root, stem, base, new_bytes, hooks, entry="main"
):
    """候选字节在影子脚本里按用户同一路由跑一遍，并在那个 worker 上套 B0 出「改后」图。→ `(改后 PNG, 数据确认 | None, 改后 manifest)`。
    改后 manifest 与改后 PNG 是同一次渲染（`preview_png_snapshot`）：存进方案目录，批注点选用它（ADR 0206 修订 2026-11-28）。
    数据指纹变了不再失败（ADR 0206 修订 2026-11-27「先问一句再出卡」）：返回脚本组的 `confirm`，卡片先问、应用端点要显式确认；
    改前有的图改后整张不再产出 = 坏了、不是改数据，仍失败 `change_plan_script_figure_missing`。"""
    ec = engine_changeplan
    cand = None
    try:
        cand = engine_ai_figure_edit.create_candidate("plan-" + task.id, script_path, root, script)
        cand.new_bytes = new_bytes
        runner = _convert_runner(
            ctx,
            script,
            with_manifests=True,
            entry=entry,
            snapshot=(base, _CHANGE_PLAN_WIDTH, stem),
        )
        res = engine_ai_convert.run_validation(cand, runner)
        status = res.get("status")
        if status != "ok":
            code = str(res.get("code") or "")
            if engine_ai_figure_edit.tripped_write_roots(code, res.get("cause")):
                raise ec.PlanFailure("change_plan_script_no_preview", code)
            raise ec.PlanFailure("change_plan_script_check_failed", code or str(status))
        try:
            after_png, after_man = _change_plan_snapshot(res["snapshot"])
        except KeyError:
            raise ec.PlanFailure("change_plan_script_no_preview", "snapshot") from None
        baseline = engine_ai_figure_edit._call_hook(hooks.get("check_before"))
        after = engine_ai_figure_edit._with_original_names(res.get("manifests"), cand)
        data_confirm = None
        if baseline and isinstance(after, dict) and after:
            findings, missing = ec.script_data_findings(after, baseline)
            if missing:
                raise ec.PlanFailure("change_plan_script_figure_missing")
            data_confirm = ec.data_confirm(findings)
        return after_png, data_confirm, after_man
    finally:
        if cand is not None:
            engine_ai_figure_edit.remove_candidate(cand.dir)


def _change_plan_script_target(ctx, plan_id: str):
    """应用 / 撤销共用：取方案、核它是脚本方案且字节没被动 → `(plan, group.script, new_bytes, 被拒的响应 | None)`。"""
    if engine_changeplan.PLAN_ID.match(plan_id) is None:
        return None, None, None, _change_plan_error("change_plan_unknown")
    plan = engine_changeplan.load(ctx.id, plan_id)
    group = next((g for g in (plan or {}).get("groups") or [] if g.get("kind") == "script"), None)
    if plan is None or plan.get("kind") != "script" or group is None:
        return None, None, None, _change_plan_error("change_plan_unknown")
    new_bytes = engine_changeplan.script_new_bytes(ctx.id, plan_id)
    info = group["script"]
    if new_bytes is None or engine_changeplan.sha256_bytes(new_bytes) != info["new_sha256"]:
        return None, None, None, _change_plan_error("change_plan_unknown")
    return plan, info, new_bytes, None


@app.post("/api/change-plans/<plan_id>/apply-script")
def api_change_plans_apply_script(plan_id: str):
    """应用一份脚本修改方案（只在 Tavotto 窗口里，会话 cookie 把关）：锁内核「脚本还是生成方案时那一版」→ 两处备份 → 原子替换。
    脚本被改过 → 409 `change_plan_figure_changed`（一个字节不动）；成功回 `{ok, applied: {backup, after_sha256}}`，同一份方案重复应用幂等。"""
    ctx = current_ctx()
    try:
        _script_edit_binding()
    except engine_scriptbackup.ScriptEditError as exc:
        return _script_edit_error(exc)
    plan, info, new_bytes, refused = _change_plan_script_target(ctx, plan_id)
    if refused is not None:
        return refused
    if plan.get("applied"):
        return jsonify({"ok": True, "applied": plan["applied"], "unchanged": True})
    # 数据变了的脚本方案：服务端强制显式确认（不只靠前端拦；审阅来源的脚本卡同样要问）
    group = next(g for g in plan["groups"] if g.get("kind") == "script")
    if isinstance(group.get("confirm"), dict):
        body = request.get_json(force=True, silent=True)
        if not isinstance(body, dict) or body.get("confirm_data_change") is not True:
            return _change_plan_error("change_plan_script_data_unconfirmed")
    script = info["rel"]
    try:
        store = _script_store(ctx)
        path = engine_scriptbackup.resolve(ctx.path, script)
        with engine_scriptlock.script_guard(path):
            _require_script_idle(path, script)
            record = engine_scriptbackup.replace(
                store,
                script,
                new_bytes,
                kind="change_plan",
                expect_before=info["base_sha256"],
                meta={"plan_id": plan_id},
            )
    except engine_scriptbackup.ScriptEditError as exc:
        if exc.code in (
            engine_scriptbackup.ERROR_SCRIPT_CHANGED,
            engine_scriptbackup.ERROR_SCRIPT_BUSY,
        ):
            return _change_plan_error("change_plan_figure_changed")
        LOG.warning("脚本修改方案应用失败: %s", exc.code)
        return _change_plan_error("change_plan_script_apply_failed")
    applied = {"backup": record.get("id"), "after_sha256": info["new_sha256"]}
    engine_changeplan.mark_applied(ctx.id, plan_id, applied)
    _after_script_edit(ctx, script)
    return jsonify({"ok": True, "applied": applied})


@app.post("/api/change-plans/<plan_id>/undo-script")
def api_change_plans_undo_script(plan_id: str):
    """撤销一份已应用的脚本修改（卡片上的「撤销」；⌘Z 不撤脚本）：锁内核脚本仍是应用之后那一版，按备份还原（还原本身也备份一份）。
    之后又被改过 → 409 `change_plan_script_undo_conflict`，脚本不动。"""
    ctx = current_ctx()
    try:
        _script_edit_binding()
    except engine_scriptbackup.ScriptEditError as exc:
        return _script_edit_error(exc)
    plan, info, _new, refused = _change_plan_script_target(ctx, plan_id)
    if refused is not None:
        return refused
    applied = plan.get("applied")
    if not applied:
        return _change_plan_error("change_plan_script_not_applied")
    script = info["rel"]
    try:
        store = _script_store(ctx)
        meta, original = engine_scriptbackup.load(store, applied.get("backup"))
        path = engine_scriptbackup.resolve(ctx.path, script)
        with engine_scriptlock.script_guard(path):
            _require_script_idle(path, script)
            now = engine_scriptbackup.sha256(path.read_bytes())
            if now != applied.get("after_sha256"):
                return _change_plan_error("change_plan_script_undo_conflict")
            engine_scriptbackup.replace(
                store,
                script,
                original,
                kind="change_plan_undo",
                expect_before=now,
                meta={"restores": meta.get("id"), "plan_id": plan_id},
            )
    except engine_scriptbackup.ScriptEditError as exc:
        if exc.code == engine_scriptbackup.ERROR_SCRIPT_CHANGED:
            return _change_plan_error("change_plan_script_undo_conflict")
        LOG.warning("脚本修改方案撤销失败: %s", exc.code)
        return _change_plan_error("change_plan_script_apply_failed")
    engine_changeplan.mark_applied(ctx.id, plan_id, None)
    _after_script_edit(ctx, script)
    return jsonify({"ok": True})


@app.post("/api/change-plans/restore-script")
def api_change_plans_restore_script():
    """脚本方案生成期间脚本被改过（冲突）之后，卡片上的「恢复到开始前的版本」：`{backup, script, expect_sha256}`。
    只认 `change_plan_snapshot` 那种备份、且备份里记的脚本就是请求的脚本；锁内核「脚本此刻还是冲突时看到的那一版」（`expect_sha256`），
    之后又变了就拒（409 `change_plan_script_restore_conflict`）；还原前先把此刻的版本再备份一份（`replace` 自带）。"""
    ctx = current_ctx()
    try:
        _script_edit_binding()
    except engine_scriptbackup.ScriptEditError as exc:
        return _script_edit_error(exc)
    body = request.get_json(force=True, silent=True)
    if not isinstance(body, dict):
        return _change_plan_error("invalid_change_plan")
    script, expect = body.get("script"), body.get("expect_sha256")
    if not isinstance(script, str) or not script or not isinstance(expect, str):
        return _change_plan_error("invalid_change_plan")
    try:
        store = _script_store(ctx)
        meta, original = engine_scriptbackup.load(store, body.get("backup"))
        if meta.get("kind") != "change_plan_snapshot" or meta.get("script") != script.replace(
            "\\", "/"
        ):
            return _change_plan_error("change_plan_unknown")
        path = engine_scriptbackup.resolve(ctx.path, script)
        with engine_scriptlock.script_guard(path):
            _require_script_idle(path, script)
            engine_scriptbackup.replace(
                store,
                script,
                original,
                kind="change_plan_restore",
                expect_before=expect,
                meta={"restores": meta.get("id")},
            )
    except engine_scriptbackup.ScriptEditError as exc:
        if exc.code in (
            engine_scriptbackup.ERROR_SCRIPT_CHANGED,
            engine_scriptbackup.ERROR_SCRIPT_BUSY,
        ):
            return _change_plan_error("change_plan_script_restore_conflict")
        if exc.code == engine_scriptbackup.ERROR_BACKUP_UNKNOWN:
            return _change_plan_error("change_plan_unknown")
        return _change_plan_error("change_plan_script_apply_failed")
    _after_script_edit(ctx, script)
    return jsonify({"ok": True})


def _change_plan_snapshot(resp) -> tuple[bytes, dict]:
    return engine_changeplan.snapshot_of(resp)


def _change_plan_compute(
    task,
    rel_id: str,
    base: list,
    comments: list[dict],
    source: str = "review",
    prev: dict | None = None,
    selection: dict | None = None,
    previous_turn: dict | None = None,
    intent: str | None = None,
    add_start: int | None = None,
    standard: dict | None = None,
):
    """渲染 B0 → 问模型 → 候选渲染 → 现算有效改动 → 方案。→ `(plan, before_png, after_png)`；失败抛 `PlanFailure`。

    B0 / 候选的图与 manifest 都走**状态中立**的 `preview_png_snapshot`（应用 → 出图 → 还原）。它不回 warnings，所以另走 specfix 式的
    `override`（带 warnings）两次：`override(B0)` 取基线 warning → `override(候选)`。候选比基线**多出来**的 warning = 不出方案。
    **只要对热 worker 做过 `override`，任务结束（成功或失败）一律 `_retire_hot_worker`、不还原**：B0 是请求时的列表，模型调用期间用户可能已经改过图，
    写回它会让画布与热态分叉；作废后下一次交互由前端按自己手里的全量列表冷重放。此时 `task.replay_required` / `plan["replay_required"]` 为真（与 specfix 同名同义）。
    候选不存在（没有一条能落成改动）时没有 `override`，热态一个字没动。

    `prev` 给了 = 批注重改（ADR 0206 §五）：`comments` 是用户的批注，`base` 是上一版的 `base_patches`（仍是原 B0）；
    起点 = 上一版的 `candidate_patches`，模型看**上一版之后**的元素表（状态中立的 `snapshot`，不碰热态）+ 上一版改动摘要，
    候选 = 上一版候选 ⊕ 批注的改动；卡上的改动仍相对 B0 现算（上一版没被批注改掉的组原样带上），批注出的组标 `origin: "note"`。"""
    ec = engine_changeplan
    adding = (
        add_start is not None and prev is not None
    )  # 待办卡上「再加一条」：沿用续改的骨架，新条目并进同一张卡
    try:
        worker, stem = _engine_worker(rel_id, safe_only=True)
    except NativeWorkerRefused:
        raise ec.PlanFailure("change_plan_native_unsupported") from None
    except NotFound:
        raise ec.PlanFailure("change_plan_not_editable") from None
    state = {"worker": worker, "stem": stem}
    root = str(require_project())

    def revision() -> str:
        return ec.script_revision(root, getattr(state["worker"], "script_name", None))

    def call(action):
        _require_route_unchanged(rel_id)
        wk, st, resp = _engine_attempt(
            rel_id, state["worker"], state["stem"], action, safe_only=True
        )
        state["worker"], state["stem"] = wk, st
        return resp

    def snapshot(patches: list):
        return _change_plan_snapshot(
            call(lambda w, s: w.preview_png_snapshot(s, patches, _CHANGE_PLAN_WIDTH))
        )

    def override(patches: list) -> dict:
        return call(lambda w, s: w.override(s, patches, None))

    touched = False  # 对热 worker 做过 override
    try:
        rev0 = revision()
        if prev is not None and ec.fingerprint(rev0, base) != prev["base"]["fingerprint"]:
            raise ec.PlanFailure("change_plan_figure_changed")
        task.phase = "render_before"
        before_png, before_man = snapshot(base)
        if prev is None:
            start, start_png, start_man, previous = base, before_png, before_man, None
        else:
            start = prev["candidate_patches"]
            start_png, start_man = snapshot(start)
            previous = None if adding else ec.previous_summary(prev)
        task.phase = "model"
        # 续改用审阅那份提示（它带续改说明）；助手来源的首版用助手提示
        proposal = ec.ask_model(
            comments,
            start_man,
            source if adding else ("review" if prev is not None else source),
            previous,
            selection,
            previous_turn if prev is None else None,
            "todos" if adding else intent,
            add_start if adding else None,
            standard,
        )
        # 建议待办（ADR 0214）：回答与待办意图不经下面的候选 / 有效改动流水线（它们只重建组与未处理），单独留着给 `build_plan`；
        # 每条建议自己的意见 id（`a2`..）在意见里补一条原文，组标签与存档的意见都靠它
        reply, todos = proposal.get("reply"), proposal.get("todos")
        if todos:
            comments = ec.with_todo_comments(comments, todos)
        if revision() != rev0:
            raise ec.PlanFailure("change_plan_figure_changed")
        # 改成对数轴而下限 ≤ 0：候选里一并把下限改成正数（卡片再问用户要不要），免得出一张坍掉的图
        proposal = ec.require_log_lower_limits(proposal, start_man)
        cand, proposal = ec.candidate_patches(start, proposal, start_man)
        # 上一版没被批注改掉的组带进来，再与批注的组一起相对 B0 现算（`realize` 里合并：批注的改动因 warning 被拿掉时，被它顶掉的上一版那条要回来）
        carry = (lambda p: ec.carried_groups(prev, p)) if prev is not None else None

        def on_render() -> None:
            nonlocal touched
            task.phase = "render_after"
            touched = True

        groups, unhandled, after_png = ec.realize(
            proposal,
            cand,
            base=base,
            start=start,
            before_png=before_png,
            start_png=start_png,
            before_man=before_man,
            start_man=start_man,
            override=override,
            snapshot=snapshot,
            revised=prev is not None,
            on_render=on_render,
            carry=carry,
        )
        if revision() != rev0:
            raise ec.PlanFailure("change_plan_figure_changed")
        _require_route_unchanged(rel_id)
    except (_SpecfixRouteChanged, NativeWorkerRefused):
        raise ec.PlanFailure("change_plan_native_unsupported") from None
    except engine_pool.WorkerError as exc:
        LOG.warning("修改方案渲染失败: %s: %s", stem, exc)
        raise ec.PlanFailure("change_plan_render_failed", "error") from None
    finally:
        if touched:
            task.replay_required = True
            _retire_hot_worker(state["worker"])
    if prev is None:
        plan = ec.build_plan(
            plan_id=task.id,
            target=rel_id,
            base_fingerprint=ec.fingerprint(rev0, base),
            comments=comments,
            groups=groups,
            unhandled=unhandled,
            base_patches=base,
            source=source,
            reply=reply,
            todos=todos,
        )
    elif adding:
        # 再加一条：已有的待办 / 组原样带着（key 不变），新条目从下一个编号起、标「新加」；回答沿用上一版的
        old_raw, old_keys = ec.prev_todos_raw(prev)
        new_ids = {c["id"] for c in comments}
        live = {g["comment_id"] for g in groups}
        unhandled = [u for u in unhandled if u["comment_id"] in new_ids] + [
            u
            for u in prev["unhandled"]
            if u["comment_id"] not in live and u["comment_id"] not in new_ids
        ]
        plan = ec.build_plan(
            plan_id=task.id,
            target=rel_id,
            base_fingerprint=prev["base"]["fingerprint"],
            comments=[*(prev.get("comments") or []), *comments],
            groups=groups,
            unhandled=unhandled,
            base_patches=base,
            version=prev["version"] + 1,
            source=prev["source"],
            parent=prev["id"],
            reply=prev.get("reply"),
            todos=[*old_raw, *(todos or [])],
            todo_keys=old_keys,
        )
    else:
        # 上一版没被批注改掉的审阅意见（组与未处理）带着走；组的标签取上一版的（批注组取批注文字）
        carried = {
            g["comment_id"]: {"id": g["comment_id"], "text": g.get("label", "")}
            for g in prev["groups"]
        }
        note_ids = {c["id"] for c in comments}
        live = {g["comment_id"] for g in groups}
        unhandled = [u for u in unhandled if u["comment_id"] in note_ids] + [
            u
            for u in prev["unhandled"]
            if u["comment_id"] not in live and u["comment_id"] not in note_ids
        ]
        plan = ec.build_plan(
            plan_id=task.id,
            target=rel_id,
            base_fingerprint=prev["base"]["fingerprint"],
            comments=[*(carried[k] for k in carried if k in live), *comments],
            groups=groups,
            unhandled=unhandled,
            base_patches=base,
            version=prev["version"] + 1,
            source=prev["source"],
            parent=prev["id"],
            note_ids=note_ids,
        )
    if prev is not None and not adding:
        # 续改的版本：上一版存着的审阅意见原文带着走（再加这一版用户自己写的批注），「改脚本做剩下的」仍按存档取
        plan["comments"] = [
            *(prev.get("comments") or []),
            *engine_changeplan.stored_comments(comments),
        ]
    plan["replay_required"] = task.replay_required
    return plan, before_png, after_png


def _change_plan_view(ctx, plan_id: str):
    project = ctx.id
    if engine_changeplan.PLAN_ID.match(plan_id) is None:
        return _change_plan_error("change_plan_unknown")
    task = engine_changeplan.task_of(project, plan_id)
    if task is not None and task.state == "running":
        return jsonify({"plan_id": plan_id, "state": "running", "phase": task.phase})
    if task is not None and task.state == "failed":
        return jsonify(
            {
                "plan_id": plan_id,
                "state": "failed",
                "code": task.code,
                "error": engine_changeplan.MESSAGES.get(task.code, task.code),
                "detail": task.detail,
                "replay_required": task.replay_required,
                **_change_plan_params(task.code),
                **(
                    {
                        "params": {
                            **(_change_plan_params(task.code).get("params") or {}),
                            **task.params,
                        }
                    }
                    if task.params
                    else {}
                ),
            }
        )
    plan = engine_changeplan.load(project, plan_id)
    if plan is None:
        return _change_plan_error("change_plan_unknown")
    out = {
        "plan_id": plan_id,
        "state": "ready",
        "replay_required": plan.get("replay_required") is True,
        "plan": {
            **plan,
            "preview": {
                **{
                    name: f"/api/change-plans/{plan_id}/{name}.png"
                    for name in engine_changeplan.IMAGE_NAMES
                },
                # 脚本方案「修改后」那张图自己的元素表（批注点选用）；没存（图内方案 / 旧方案）就不给这一项
                **(
                    {"manifest": f"/api/change-plans/{plan_id}/manifest"}
                    if plan.get("kind") == "script"
                    and (
                        engine_changeplan.plan_dir(project, plan_id)
                        / engine_changeplan.MANIFEST_FILE
                    ).is_file()
                    else {}
                ),
            },
        },
    }
    if not plan["groups"]:
        out["code"] = "change_plan_empty"
        out["error"] = engine_changeplan.MESSAGES["change_plan_empty"]
    return jsonify(out)


@app.get("/api/change-plans/<plan_id>")
def api_change_plans_get(plan_id: str):
    """轮询一份方案：`running`（带阶段）/ `failed`（稳定 code）/ `ready`（方案 + 两张图的地址；没有一条能落成修改时另带 `code: change_plan_empty`）。"""
    resp = _change_plan_view(current_ctx(), plan_id)
    if isinstance(resp, tuple):
        return resp
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/api/change-plans/<plan_id>/<which>.png")
def api_change_plans_image(plan_id: str, which: str):
    path = (
        engine_changeplan.image_path(current_ctx().id, plan_id, which)
        if engine_changeplan.PLAN_ID.match(plan_id)
        else None
    )
    if path is None:
        return _change_plan_error("change_plan_unknown")
    resp = send_file(path, mimetype="image/png")
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/api/change-plans/<plan_id>/manifest")
def api_change_plans_manifest(plan_id: str):
    """脚本方案「修改后」那张图自己的元素表（只读；与 `after.png` 同一次渲染，批注点选用，ADR 0206 修订 2026-11-28）。
    图内方案 / 没存的旧方案 → 404 `change_plan_unknown`（前端点选就不出，框选 / 整体批注照旧）。"""
    man = (
        engine_changeplan.manifest_of(current_ctx().id, plan_id)
        if engine_changeplan.PLAN_ID.match(plan_id)
        else None
    )
    if man is None:
        return _change_plan_error("change_plan_unknown")
    resp = jsonify({"plan_id": plan_id, "manifest": man})
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.post("/api/change-plans/<plan_id>/discard")
def api_change_plans_discard(plan_id: str):
    """放弃一份方案（幂等）：删它的目录；还在生成的任务标成作废，生成完不落盘。"""
    if engine_changeplan.PLAN_ID.match(plan_id) is None:
        return _change_plan_error("change_plan_unknown")
    return jsonify({"discarded": engine_changeplan.discard(current_ctx().id, plan_id)})


@app.get("/api/change-plans")
def api_change_plans_list():
    """窗口里的待办卡（ADR 0217 §五）：这个项目里绑定会话的 Agent 出的、没过期、没落定的建议方案（最小字段，卡片内容再按 id 读）。
    只有 `?agent=1` 一种列法；与别的 `/api/*` 一样在会话认证之内（没有旁路）。"""
    if request.args.get("agent") != "1":
        return _change_plan_error("invalid_change_plan")
    resp = jsonify({"plans": engine_changeplan.list_agent_plans(current_ctx().id)})
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.post("/api/change-plans/<plan_id>/agent-applied")
def api_change_plans_agent_applied(plan_id: str):
    """用户在窗口里按下 Agent 建议卡的「改这 N 项」之后：记下勾了哪几项（`{keys}`，方案里待办的 key；图内的已由窗口自己写进文档，
    脚本的交回 Agent）。记在 `agent_applied`（不占脚本方案的 `applied`）；先落定的赢——插件那边已经应用过 → 409 `change_plan_agent_settled`。"""
    ctx = current_ctx()
    body = request.get_json(force=True, silent=True)
    keys = body.get("keys") if isinstance(body, dict) else None
    plan = (
        engine_changeplan.load(ctx.id, plan_id)
        if engine_changeplan.PLAN_ID.match(plan_id)
        else None
    )
    agent = plan.get("agent") if plan else None
    if not plan or not isinstance(agent, dict) or not agent.get("panel"):
        return _change_plan_error("change_plan_unknown")
    known = {t.get("key") for t in plan.get("todos") or [] if isinstance(t, dict)}
    if (
        not isinstance(keys, list)
        or not keys
        or not all(isinstance(k, str) and k in known for k in keys)
    ):
        return _change_plan_error("invalid_change_plan")
    record = {"by": "desktop", "keys": list(dict.fromkeys(keys)), "at": time.time()}
    if not engine_changeplan.settle_agent_plan(ctx.id, plan_id, "agent_applied", record):
        return _change_plan_error("change_plan_agent_settled")
    return jsonify({"ok": True, "agent_applied": record})


@app.post("/api/change-plans/layout-preview")
def api_change_plans_layout_preview():
    """一键排版方案卡的整版预览（ADR 0206 §一 `source: quick_layout`，前端算好方案、后端只出图）：`{canvas: {page_w_mm, page_h_mm, objects}, long_edge?}`
    → 一张 PNG。走导出管线（与外部审阅出排版图同一处 `_export_png_bytes`），**不写项目导出目录、不登记、不提交**；
    前端把「修改前」「修改后」两份画布各发一次。失败回稳定码 `change_plan_render_failed`，图一个字没动。"""
    body = request.get_json(force=True, silent=True)
    seg = body.get("canvas") if isinstance(body, dict) else None
    objs = seg.get("objects") if isinstance(seg, dict) else None
    if (
        not isinstance(objs, list)
        or len(objs) > 400
        or not all(isinstance(o, dict) for o in objs)
        or not all(
            isinstance(seg.get(k), (int, float)) and not isinstance(seg.get(k), bool)
            for k in ("page_w_mm", "page_h_mm")
        )
    ):
        return _change_plan_error("invalid_change_plan")
    edge = body.get("long_edge", 1600)
    if not isinstance(edge, int) or isinstance(edge, bool):
        return _change_plan_error("invalid_change_plan")
    edge = max(400, min(2400, edge))
    long_mm = max(float(seg["page_w_mm"]), float(seg["page_h_mm"]))
    spec = {"scope": engine_exportreq.SCOPE_CANVAS, "canvas": dict(seg)}
    pdfbackend.selected()
    try:
        data, _job = _export_png_bytes(spec, long_mm, edge)
    except Exception:  # noqa: BLE001 - 预览出不来只是没有对比图：稳定码，不是 500
        LOG.warning("整版预览渲染失败", exc_info=True)
        return _change_plan_error("change_plan_render_failed")
    resp = Response(data, mimetype="image/png")
    resp.headers["Cache-Control"] = "no-store"
    return resp


# ---- 改图助手改画布矢量对象（ADR 0212 第 6a 期，**只算不写、不读盘**）------------------------------------
# 后端读不到桌面内存里的文档：前端把画布（文档形态）连同补丁 / 指令发来，这里只算方案回去；写回是前端自己的一次提交。
# 与 `/api/change-plans` 一样在全局会话认证之内（没有旁路）。逻辑在 `engine/vectorplan.py` / `engine/vectoredit.py`。
_VECTOR_EDIT_FIGURE = "__vector_edit__"


#: 删不掉的量子图导出目录（Windows 上 PDF 被别的进程占着）：留给下一次量的开头再试，不吞
_VECTOR_MEASURE_LEFTOVERS: set[Path] = set()
_VECTOR_MEASURE_LEFTOVERS_LOCK = threading.Lock()


def _vector_measure_discard(path: Path) -> bool:
    """删一个一次性导出目录：先短重试（文件锁常常很快放开），仍删不掉就**记日志并登记留给下一次**，不用 `ignore_errors`（`src/tavotto/AGENTS.md`）。→ 是否删掉了。"""
    for attempt in range(3):
        try:
            shutil.rmtree(path)
            return True
        except FileNotFoundError:
            return True
        except OSError:
            if attempt < 2:
                time.sleep(0.15)
    LOG.warning("量子图的导出目录没删掉，留给下一次清理：%s", path.name, exc_info=True)
    with _VECTOR_MEASURE_LEFTOVERS_LOCK:
        _VECTOR_MEASURE_LEFTOVERS.add(path)
    return False


def _vector_measure_sweep() -> None:
    with _VECTOR_MEASURE_LEFTOVERS_LOCK:
        left = list(_VECTOR_MEASURE_LEFTOVERS)
    for path in left:
        try:
            shutil.rmtree(path)
        except FileNotFoundError:
            pass
        except OSError:
            LOG.warning("量子图的导出目录仍没删掉：%s", path.name)
            continue
        with _VECTOR_MEASURE_LEFTOVERS_LOCK:
            _VECTOR_MEASURE_LEFTOVERS.discard(path)


class _VectorFresh:
    """一次方案里量子图用的**一次性 worker**（`pool.one_shot`：不进池、目录独立、用完即毁）。

    **为什么不用池里的热会话**（用户画布正在用它）：热会话吃的是哪份输入我们不知道（数据文件变了它不会过期），要保证量到新数据就得让它过期重建——
    `pool.invalidate` 会把在飞的画布渲染杀掉（「渲染进程退出了：SIGKILL」，实测）。一次性 worker 每次是新进程、读此刻的数据，
    不碰池、不碰画布的会话，也就不用猜热会话的状态。写回前的干净重放（`_write_back`）是同一个先例。
    一次方案里同一个脚本复用一条（量出提示前 / 干跑 / 出方案共用）；项目文件指纹变了（模型答题期间数据变了）就换一条新的。`close()` 全部收掉。"""

    def __init__(self) -> None:
        self._held: dict[str, tuple[str | None, object, str]] = {}
        self._lock = threading.Lock()
        self._closed = False

    def worker_for(self, fid: str, digest: str | None):
        stem, info = _disk_panel_rel(fid)
        script, entry = (info or {}).get("script"), (info or {}).get("entry")
        if not script or not entry:
            raise engine_layoutannotate.PanelUnavailable("no_script")
        root = str(require_project())
        with self._lock:
            if self._closed:
                raise engine_layoutannotate.PanelUnavailable("measure_failed")
            held = self._held.get(script)
            if held is not None and held[0] == digest:
                return held[1], stem
            if held is not None:
                engine_pool.discard(held[1])  # 数据变了：旧的那条吃的是旧数据
                self._held.pop(script, None)
            peek = engine_pool.peek(
                script, root, run=_disk_panel_run(script)
            )  # 只读：借热会话答过的 input()
            run = _disk_panel_run(script)
            worker = engine_pool.one_shot(
                script,
                root,
                entry,
                script_inputs=getattr(peek, "last_build_script_inputs", None) or [],
                **({"run": run} if run is not None else {}),
            )
            self._held[script] = (digest, worker, stem)
            return worker, stem

    def close(self) -> None:
        with self._lock:
            self._closed = True
            held, self._held = list(self._held.values()), {}
        for _digest, worker, _stem in held:
            engine_pool.discard(worker)  # 绝不抛


_MEASURE_LOCAL = threading.local()


def _vector_measure_precheck(panel: dict) -> tuple[str, list]:
    """量得了这张子图吗（只看快照里的标记，不碰引擎）→ `(fileId, 覆盖项)`；量不了抛 `PanelUnavailable(码)`。

    **缓存键之前就要判**（`_vector_measure_key` 先调它）：冻结图 / runtime 素材与同一个 `fileId` 的活图缓存键相同，
    先查缓存会让冻结图命中活图的量、冒充量过。"""
    la = engine_layoutannotate
    if panel.get("figureSnapshot") is not None or panel.get("figureOrigin") is not None:
        raise la.PanelUnavailable("composed_from_snapshot")
    if panel.get("source") is not None or panel.get("fileKind") == "runtime":
        raise la.PanelUnavailable("runtime_panel")
    fid = panel.get("fileId")
    if not isinstance(fid, str) or not fid:
        raise la.PanelUnavailable("memory_snapshot")  # 快照里没有量的输入（旧前端）：只有外框
    overrides = panel.get("overrides") or []
    if not isinstance(overrides, list) or not all(isinstance(o, dict) for o in overrides):
        raise la.PanelUnavailable("bad_overrides")
    return fid, overrides


def _vector_measure_panel(panel: dict, requests: list) -> dict:
    """量一张子图（ADR 0208 第 ③ 期 3b）：用**一次性 worker**把这张图**带着快照里的覆盖项**现导出一次，回 `draw_manifest` + 数据点位置。

    与插件 `bridge._layout_measure` 同一个判定与同一个返回形状：冻结快照 / 运行时素材 / 没有脚本的图量不了（只给外框）；
    输入只有子图的 `fileId` 与 `overrides`——位置、缩放、裁剪只在坐标换算时用，与量无关。磁盘面板永远是 safe（native 会话是用户终端里的活进程，与它无关）。
    导出写进私有临时目录、用完即删，不碰项目导出目录。要在 `bound_project` 之下调（后台线程没有请求上下文），
    并且在 `_vector_measure_for` 的 `raw` 里调（那里把本次方案的一次性 worker 持有者放进线程局部）。"""
    la = engine_layoutannotate
    fid, overrides = _vector_measure_precheck(panel)
    fresh = getattr(_MEASURE_LOCAL, "fresh", None)
    if fresh is None:
        raise la.PanelUnavailable("measure_failed")
    try:
        worker, stem = fresh.worker_for(fid, getattr(_MEASURE_LOCAL, "digest", None))
    except (NotFound, HTTPException):
        raise la.PanelUnavailable("no_script") from None
    except engine_pool.WorkerError:
        raise la.PanelUnavailable("export_failed") from None
    _vector_measure_sweep()  # 上一次没删掉的导出目录先再试一次
    tmp = Path(tempfile.mkdtemp(prefix="vector-measure-", dir=_review_tmp_root()))
    try:
        resp = worker.export(
            stem, overrides, str(tmp / "m.pdf"), "pdf", 600, data_points=list(requests)
        )
    except engine_pool.WorkerError:
        raise la.PanelUnavailable("export_failed") from None
    finally:
        _vector_measure_discard(tmp)
    return {
        "draw_manifest": resp.get("draw_manifest"),
        "data_points": resp.get("data_points") or [],
    }


def _vector_project_digest(root: str) -> str | None:
    """项目文件的有界指纹（`ai_figure_edit.project_fingerprint`：大小 + mtime + 小文件内容哈希；`tavottofile/` 与 Python 环境目录不计）的摘要。

    **为什么要它**：缓存键里只有脚本修订时，脚本没变、数据文件变了，旧的量会一直命中（最长 30 分钟），锚点指向旧峰。
    项目里没有「这张图读了哪些文件」的清单（`inputs_read` 只在转换沙盒里有，声明的输入只覆盖用户声明过的），所以用整个项目的指纹——
    宁可多重量，不可量错。超出文件数上限 / 读不了 = `None`：这次不缓存。"""
    try:
        fp = engine_ai_figure_edit.project_fingerprint(Path(root))
    except OSError:
        return None
    if fp.get("status") != "ok":
        return None
    return hashlib.sha256(
        json.dumps(fp["files"], sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")
    ).hexdigest()[:24]


def _vector_measure_script(panel: dict) -> str | None:
    fid = panel.get("fileId")
    if not isinstance(fid, str) or not fid:
        return None
    _stem, info = _disk_panel_rel(fid)
    script = (info or {}).get("script")
    return script if isinstance(script, str) and script else None


def _vector_measure_key(root: str, panel: dict, requests: list, inputs: str | None) -> str | None:
    """量的缓存键：项目、子图文件、覆盖项哈希、脚本修订、项目文件指纹、数据点请求。任何一样变了旧条目自然失效；取不到修订 / 指纹 = 不缓存。"""
    _vector_measure_precheck(panel)  # 量不了的（冻结 / runtime / 没有量的输入）不许命中别人的缓存
    script = _vector_measure_script(panel)
    if not script or inputs is None:
        return None
    rev = engine_preparation._script_revision(root, script)  # noqa: SLF001
    if not rev:
        return None
    return json.dumps(
        [
            root,
            panel["fileId"],
            engine_vectormeasure.overrides_digest(panel.get("overrides") or []),
            rev,
            inputs,
            engine_vectormeasure.overrides_digest(requests),
        ]
    )


def _vector_measure_for(ctx):
    """一次方案用的 `measure`：桌面量法（一次性 worker）+ 进程内缓存 + 每图 20 s / 总共 60 s 的时限（超了退外框，码 `measure_timeout` / `measure_budget`）。

    量用**一次性 worker**（`_VectorFresh`），不碰池里画布在用的热会话：数据文件变了热会话不会过期，让它过期要 `pool.invalidate`，
    而那会杀掉在飞的画布渲染。项目文件指纹每一轮量（出提示前 / 干跑 / 出方案，`vectormeasure.new_pass`）重新取，不跨模型调用沿用：
    指纹变了就换一条新的一次性 worker（读此刻的数据）。用完 `vectormeasure.close(measure)` 收掉。
    代价：每个方案第一次对每张图要冷跑一次脚本（缓存命中不跑）；脚本很重（超过每图时限）就退外框。"""
    root = str(ctx.path)
    memo: list[str | None] = []
    fresh = _VectorFresh()
    lock = threading.Lock()

    def inputs() -> str | None:
        with lock:
            if not memo:
                memo.append(_vector_project_digest(root))
            return memo[0]

    def new_pass() -> None:
        with lock:
            memo.clear()

    def raw(panel: dict, requests: list) -> dict:
        with bound_project(ctx):  # 临时线程没有请求上下文
            _MEASURE_LOCAL.fresh, _MEASURE_LOCAL.digest = fresh, inputs()
            try:
                return _vector_measure_panel(panel, requests)
            finally:
                _MEASURE_LOCAL.fresh = _MEASURE_LOCAL.digest = None

    def key_of(panel: dict, requests: list) -> str | None:
        with bound_project(ctx):
            return _vector_measure_key(root, panel, requests, inputs())

    measure = engine_vectormeasure.bounded(raw, key_of=key_of)
    measure.new_pass = new_pass  # type: ignore[attr-defined]
    pool_close = measure.close  # type: ignore[attr-defined]

    def close() -> None:
        try:
            fresh.close()
        finally:
            pool_close()  # `bounded` 的量线程池也要收，不能只收一次性 worker

    measure.close = close  # type: ignore[attr-defined]
    return measure


def _has_measurable_panel(canvas: dict) -> bool:
    return any(
        isinstance(o, dict) and o.get("type") == "panel" and isinstance(o.get("fileId"), str)
        for o in canvas.get("objects") or []
    )


@app.post("/api/vector-edit/plan")
def api_vector_edit_plan():
    """出矢量编辑方案（**不写盘**）。两种请求：

    * `{canvas, ops, instruction_text?, confirmed?}`：照补丁直接算（`vectoredit.apply_ops` + 只核被动到的对象）→ 200
      `{ok, errors, objects, deleted, order, echo, changes, checks, echo_digest, …}`；补丁不合格 `ok: false` + `errors: [{code, index?, field?}]`
      （码见 `vectoredit.ERROR_CODES`，整批没动）。内核不可用 = `kernel_unavailable`，其余操作照常。
    * `{canvas, instruction, selection?, connection?, model?, effort?, client_request_id?}`：先问模型出补丁再算 → 202 `{plan_id, state: "running"}`，
      用 `GET /api/vector-edit/plan/<plan_id>` 轮询（模型连接与 `/api/change-plans` 助手出卡同一条路）。`selection` 是选中的对象 id 列表；`locale`（可缺省）是界面语言，模型写的 `unhandled.reason` 跟着它走。"""
    body = request.get_json(force=True, silent=True)
    if not isinstance(body, dict):
        return _change_plan_error("invalid_change_plan")
    try:
        canvas = engine_vectorplan.check_canvas(body.get("canvas"))
        if ("ops" in body) == ("instruction" in body):
            raise engine_vectorplan.PlanInputError("mode")
        if "ops" in body:
            ops = engine_vectorplan.check_ops(body.get("ops"))
            context = engine_vectorplan.plan_context(
                body.get("instruction_text"), body.get("confirmed")
            )
            # 子图带着量的输入（`fileId` / `overrides`）才量；量不了的退外框、码在 `unmeasured` 里
            measure = _vector_measure_for(current_ctx()) if _has_measurable_panel(canvas) else None
            try:
                out = engine_vectorplan.plan(canvas, ops, context=context, measure=measure)
            finally:
                engine_vectormeasure.close(measure)  # 一次性 worker 收掉
            resp = jsonify(out)
            resp.headers["Cache-Control"] = "no-store"
            return resp
        comments = engine_changeplan.assistant_comments(body.get("instruction"), None)
        if comments is None:
            raise engine_vectorplan.PlanInputError("instruction")
        selected = engine_vectorplan.check_selection(body.get("selection"), canvas)
    except engine_vectorplan.PlanInputError:
        return _change_plan_error("invalid_change_plan")
    rid = body.get("client_request_id")
    if rid is not None and not (isinstance(rid, str) and engine_changeplan.REQUEST_ID.match(rid)):
        return _change_plan_error("invalid_change_plan")
    selection = engine_changeplan.clean_selection(body)
    if selection is None:
        return _change_plan_error("invalid_change_plan")
    failure = engine_changeplan.connection_failure(selection)
    if failure is not None:
        return _change_plan_error(failure)
    ctx = current_ctx()
    try:
        task, created = engine_changeplan.begin(ctx.id, _VECTOR_EDIT_FIGURE, rid)
    except engine_changeplan.PlanFailure as exc:
        return _change_plan_error(exc.code)
    if created:
        task.phase = "measure" if _has_measurable_panel(canvas) else "model"
        threading.Thread(
            target=_vector_edit_thread,
            args=(ctx, task, canvas, comments[0]["text"], selected, selection, body.get("locale")),
            name=f"vector-edit-{task.id[:8]}",
            daemon=True,
        ).start()
    state = "running" if created else task.state
    resp = jsonify({"plan_id": task.id, "state": state, "phase": task.phase})
    resp.status_code = 202 if state == "running" else 200
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _vector_edit_thread(ctx, task, canvas, instruction, selected, selection, locale=None) -> None:
    """后台线程：量子图 → 问模型 → 算方案 → 放进内存；任何结局都落成终态并放掉互斥。

    钉在发起请求的项目上（`bound_project`，与 `_change_plan_thread` 同一个做法）：量子图要取桌面引擎会话，后台线程没有请求上下文。"""
    code, detail = "", ""
    measure = None
    try:
        with bound_project(ctx):
            measure = _vector_measure_for(ctx) if _has_measurable_panel(canvas) else None
            measured = engine_vectorplan.measure_scene(canvas, measure) if measure else None
            task.phase = "model"
            proposal = engine_changeplan.ask_vector_edits(
                instruction, canvas, selected, selection, locale, measure=measure, measured=measured
            )
            task.phase = "plan"
            ops, unhandled = proposal["ops"], proposal["unhandled"]
            unmeasured = proposal.get("unmeasured") or {}
            if ops:
                engine_vectormeasure.new_pass(
                    measure
                )  # 干跑之后到出方案之间数据也可能变：重新取这一刻的输入状态
                result = engine_vectorplan.plan(
                    canvas,
                    ops,
                    context=engine_vectorplan.plan_context(instruction, None),
                    measure=measure,
                )
                # 量与出方案之间图被改过（脚本重跑、子图覆盖项变了 → 新的 manifest）：方案作废，不落一份对不上的
                seen = measured["fingerprint"] if measured else None
                if seen and result.get("scene_fingerprint") not in (None, seen):
                    raise engine_changeplan.PlanFailure("change_plan_figure_changed")
            else:
                result = {
                    "ok": True,
                    "errors": [],
                    "objects": [],
                    "deleted": [],
                    "echo": [],
                    "changes": [],
                }
            result = {**result, "ops": ops, "unhandled": unhandled, "unmeasured": unmeasured}
            if not task.cancelled:
                engine_vectorplan.keep_result(ctx.id, task.id, result)
    except engine_changeplan.PlanFailure as exc:
        code, detail = exc.code, exc.detail
        LOG.info("矢量编辑方案没有生成: %s %s", exc.code, exc.detail)
    except BaseException:  # noqa: BLE001 - 线程里不许丢结局
        code = "change_plan_failed"
        LOG.exception("矢量编辑方案任务异常")
    finally:
        engine_vectormeasure.close(measure)  # 一次性 worker 收掉（不碰画布的热会话）
        engine_changeplan.finish(task, code=code, detail=detail)
        if task.cancelled:
            engine_changeplan.forget_task(task)


@app.get("/api/vector-edit/plan/<plan_id>")
def api_vector_edit_plan_get(plan_id: str):
    """轮询指令模式的方案：`running`（带阶段）/ `failed`（稳定 code）/ `ready`（方案 + 模型给的 `ops` 与 `unhandled`）。"""
    project = current_ctx().id
    if engine_changeplan.PLAN_ID.match(plan_id) is None:
        return _change_plan_error("change_plan_unknown")
    task = engine_changeplan.task_of(project, plan_id)
    if task is not None and task.state == "running":
        out: dict = {"plan_id": plan_id, "state": "running", "phase": task.phase}
    elif task is not None and task.state == "failed":
        out = {
            "plan_id": plan_id,
            "state": "failed",
            "code": task.code,
            "error": engine_changeplan.MESSAGES.get(task.code, task.code),
            "detail": task.detail,
        }
    else:
        result = engine_vectorplan.load_result(project, plan_id)
        if result is None:
            return _change_plan_error("change_plan_unknown")
        out = {"plan_id": plan_id, "state": "ready", "plan": result}
    resp = jsonify(out)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.post("/api/engine/invalidate")
def api_engine_invalidate():
    """作废这张图的热会话；下一次 render 从头跑脚本（QuickEdit 的「重新构建」）。

    用的是项目刷新那条路**同一个原语**（`pool.invalidate`，脚本文件变了就是
    这么作废的），只是触发者换成用户的一次明确点击。它**只让会话过期**：源脚本
    一个字不动、不写回原始文件、不清 override（override 住在前端文档里，随下一次
    render 原样重放）、**不在这里起 worker**——冷 build 仍由随后的 render 惰性
    触发（与打开面板同一 lazy 语义，脚本只在用户要图的那一刻跑）。

    native 会话是用户自己终端里的进程（ADR 0021），**不杀**：回
    `invalidated: false` + `reason`，前端照常重新渲染当前变体，但要如实说
    「没有重跑脚本」——一个静默的 200 会让用户以为数据文件的改动已经生效。
    """
    body = request.get_json(force=True) or {}
    _refuse_artifact_policy(body.get("source_policy"), body.get("expected_source"))
    _refuse_adopted_source(body.get("id", ""))
    rel_id = body.get("id", "")
    root = str(require_project())
    if engine_runtimeasset.is_runtime_id(rel_id):
        info = _resolve_runtime_asset(rel_id)
        if info is None:
            abort(_runtime_asset_unknown(rel_id))
        if engine_enginesession.profile_of(root, rel_id) == engine_enginesession.PROFILE_NATIVE:
            return jsonify({"invalidated": False, "reason": "native_session"})
        script = info["script"]
        # T03：重新构建的是**这张图的那份配置**，同脚本别的参数的热会话不动
        run = engine_runtimeasset.run_selection(root, info)
    else:
        path = safe_resolve(rel_id)
        info = _disk_panel(path)[1]
        if info is None:
            abort(404)
        script = info["script"]
        # 磁盘面板重跑用的就是脚本最近一次明确运行的那份配置（与 `_resolve_engine_worker` 同一判据）
        run = _disk_panel_run(script)
    # `only_run=True`：只作废**这一份**配置的会话（无参数变体 = run=None 那条），不是同脚本全部变体
    engine_pool.invalidate(script, root, run, only_run=True)
    LOG.info("引擎会话作废（用户重新构建）: %s", script)
    return jsonify({"invalidated": True})


def _figure_preview_source(body, directory, *, png=False):
    """Read one explicit archived pair; never resolve a worker or an original file."""
    from .engine import svgstore

    allowed = {"id", "patches", "figure_snapshot"}
    if png:
        allowed |= {"w", "with_manifest"}
    if (
        not isinstance(body, dict)
        or not {"id", "patches", "figure_snapshot"} <= body.keys()
        or not body.keys() <= allowed
        or (png and body.get("with_manifest", False) is not False)
    ):
        raise engine_documents.DocumentError(
            "invalid_preview_options", "归档预览不提供可编辑清单或重建来源", 400
        )
    rel_id, patches = body["id"], body["patches"]
    if not isinstance(rel_id, str) or not rel_id or not isinstance(patches, list):
        raise engine_documents.DocumentError(
            "invalid_preview_options", "归档预览需要明确来源和有序编辑列表", 400
        )
    _canonical, dropped = engine_patchspec.canonicalize_with_diagnostics(patches)
    if dropped:
        raise engine_documents.DocumentError(
            "invalid_preview_options", "归档预览的编辑列表含无效条目", 400
        )
    if not engine_runtimeasset.is_runtime_id(rel_id):
        safe_resolve(rel_id, require_file=False)
    try:
        reference = svgstore.validate_reference(body["figure_snapshot"])
        root = require_project()
        record = svgstore.load_document_snapshot(
            root,
            reference,
            source_id=rel_id,
            patch_hash=engine_patchspec.patch_hash(patches),
            remap_fingerprint=engine_inputremap.fingerprint(root),
            storage_root=_svg_storage_root(root),
        )
        if record is None:
            raise ValueError("Archived Figure pair is unavailable")
        source = _svg_snapshot_source(record, directory)
        facts = pdfbackend.probe_asset(source.path, "pdf", include_pages=True)
        if facts["pages"] != 1:
            raise ValueError("Archived Figure must be a single PDF page")
        return source, reference, [facts["w_pt"] * MM_PER_PT, facts["h_pt"] * MM_PER_PT]
    except (OSError, ValueError) as exc:
        raise engine_documents.DocumentError(
            "figure_snapshot_unavailable", "保存的 Figure 配对不可核验", 422
        ) from exc


@app.post("/api/figure-preview")
def api_figure_snapshot_preview():
    """Display exact archived artwork without claiming an editable manifest."""
    body = request.get_json(force=True)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="figure-preview-", dir=CACHE_DIR) as temporary:
        source, reference, size_mm = _figure_preview_source(body, Path(temporary))
        representation = source.svg_representation()
        svg = representation.path.read_text(encoding="utf-8")
    response = jsonify(
        preview_source="figure_snapshot", figure_snapshot=reference, svg=svg, size_mm=size_mm
    )
    response.headers["Cache-Control"] = "no-store"
    return response


def _figure_snapshot_png_preview(body):
    try:
        want_w = int(body.get("w", 800))
    except (TypeError, ValueError):
        return jsonify(
            {
                "error": f"w 必须是整数: {body.get('w')!r}",
                "code": "invalid_width",
                "params": {"value": repr(body.get("w"))},
            }
        ), 400
    width = next((value for value in RENDER_BUCKETS if value >= want_w), RENDER_BUCKETS[-1])
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="figure-preview-", dir=CACHE_DIR) as temporary:
        directory = Path(temporary)
        source, reference, _size_mm = _figure_preview_source(body, directory, png=True)
        path = directory / "preview.png"
        pdfbackend.render_preview_png(source.path, width, path)
        png_bytes = path.read_bytes()
    response = Response(png_bytes, mimetype="image/png")
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Tavotto-Figure-Snapshot"] = json.dumps(
        reference, ensure_ascii=True, sort_keys=True, separators=(",", ":")
    )
    return response


@app.post("/api/engine/preview_png")
def api_engine_preview_png():
    """**按给定 patches** 出高清位图（bucket 宽度），不依赖热会话当前是哪个变体。

    与 `/api/engine/png` 的区别就是这一条：那个端点从 live figure 直接 savefig，
    而 live 状态永远只是「最后渲染的那个变体」。画布上放两个同文件不同 override
    的面板时，后渲染的那个会把像素喂给前一个——用户看到的是「一个面板显示了
    另一个面板的图」。这里走 worker 的 `preview_png`（应用 patches → 出图 →
    还原，状态中立），每个变体各拿各的。

    落盘文件名带 patches 哈希前 12 位：同一 stem 的多个变体、多个标签页并发
    取图时不会互相覆盖对方的临时文件。哈希前缀（`sha256:`）**必须去掉**——
    冒号在 Windows 上不是合法文件名字符。
    """
    body = request.get_json(force=True)
    origin = _figure_origin_request(body)
    if origin is not None:
        return _figure_origin_png_preview(body, origin)
    if "figure_snapshot" in body:
        return _figure_snapshot_png_preview(body)
    if "chart" in body:
        return _api_chart_render_body(body, png=True)
    if "chart_source" in body:
        return jsonify({"code": "chart_model_invalid", "error": "chart source requires chart"}), 422
    if body.get("source_policy") is not None and body.get("with_manifest") is not True:
        _refuse_artifact_policy(body.get("source_policy"), body.get("expected_source"))
    if body.get("source_policy") is None:
        # 没声明策略的预览不是来源驱动的重画：命中服务端采用记录就拒（它会绕过确认绑定）
        _refuse_adopted_source(body.get("id", ""))
    rel_id = body.get("id", "")
    artifact_source = _artifact_source(
        rel_id,
        body.get("source_policy"),
        body.get("expected_source"),
        body.get("patches"),
        body.get("confirmed_reconstruction_sha256"),
    )
    worker, stem = _engine_worker(rel_id, **_artifact_kwargs(artifact_source))
    patches = body.get("patches", [])
    if not isinstance(patches, list):
        return jsonify({"error": "patches 必须是数组", "code": "invalid_patches"}), 400
    try:
        want_w = int(body.get("w", 800))
    except (TypeError, ValueError):
        return jsonify(
            {
                "error": f"w 必须是整数: {body.get('w')!r}",
                "code": "invalid_width",
                "params": {"value": repr(body.get("w"))},
            }
        ), 400
    w = next((b for b in RENDER_BUCKETS if b >= want_w), RENDER_BUCKETS[-1])
    with_manifest = body.get("with_manifest", False)
    if not isinstance(with_manifest, bool):
        return jsonify(
            {"error": "with_manifest 必须是布尔值", "code": "invalid_preview_options"}
        ), 400
    if with_manifest:
        try:
            worker, _, snapshot = _engine_attempt(
                body.get("id", ""),
                worker,
                stem,
                lambda wk, st: wk.preview_png_snapshot(st, patches, w),
                artifact_source=artifact_source,
            )
        except engine_pool.WorkerError as exc:
            return jsonify(_worker_error_payload(exc)), 500
        backed = _source_backed_result(worker, artifact_source)
        resp = jsonify(
            png=snapshot["png"],
            manifest=snapshot["manifest"],
            **({"artifact_source": artifact_source} if artifact_source is not None else {}),
            **({"source_backed": backed} if backed is not None else {}),
        )
        resp.headers["Cache-Control"] = "no-store"
        return resp
    tag = "v" + engine_patchspec.patch_hash(patches).split(":")[-1][:12]
    try:
        worker, stem, path = _engine_attempt(
            body.get("id", ""),
            worker,
            stem,
            lambda wk, st: wk.preview_png(st, patches, w, tag=tag),
            artifact_source=artifact_source,
        )
    except engine_pool.WorkerError as exc:
        return jsonify(_worker_error_payload(exc)), 500
    resp = send_file(path, mimetype="image/png")
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _figure_origin_png_preview(body, origin):
    patches = body.get("patches", [])
    if not isinstance(patches, list):
        return jsonify({"error": "patches 必须是数组", "code": "invalid_patches"}), 400
    try:
        width = int(body.get("w", 800))
    except (TypeError, ValueError) as exc:
        raise _FigureOriginError("Invalid PNG width.", invalid=True) from exc
    width = next((b for b in RENDER_BUCKETS if b >= width), RENDER_BUCKETS[-1])
    with_manifest = body.get("with_manifest", False)
    if not isinstance(with_manifest, bool):
        raise _FigureOriginError("Invalid PNG preview options.", invalid=True)
    admitted = _admit_figure_origin(body["id"], origin)
    if with_manifest:
        snapshot = admitted.call("preview_png_snapshot", patches, width)
        response = jsonify(
            png=snapshot["png"], manifest=snapshot["manifest"], figure_origin=admitted.origin
        )
    else:
        # The request owns this temporary name. Read its accepted bytes before
        # releasing them to Flask, then remove only that one cache product.
        tag = "origin" + uuid.uuid4().hex
        path = admitted.call("preview_png", patches, width, tag=tag)
        try:
            pixels = Path(path).read_bytes()
            admitted.check()
        finally:
            Path(path).unlink(missing_ok=True)
        response = send_file(io.BytesIO(pixels), mimetype="image/png")
        response.headers[f"X-{engine_brand.PRODUCT_NAME}-Figure-Origin"] = json.dumps(
            admitted.origin, ensure_ascii=True, separators=(",", ":")
        )
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/api/engine/png")
def api_engine_png():
    """当前 override 状态下的高清位图（bucket 宽度）——含 imshow 的面板显示不糊。

    **状态相关**：从 live figure 直接出图，拿到的永远是最后渲染的那个变体。
    同文件多变体的场景请改用 `/api/engine/preview_png`（前端已全部改过去），
    这个端点只为兼容保留。
    """
    _refuse_artifact_policy(request.args.get("source_policy"), request.args.get("expected_source"))
    _refuse_adopted_source(request.args.get("id", ""))
    worker, stem = _engine_worker(request.args.get("id", ""))
    want_w = int(request.args.get("w", 800))
    w = next((b for b in RENDER_BUCKETS if b >= want_w), RENDER_BUCKETS[-1])
    try:
        worker, stem, path = _engine_attempt(
            request.args.get("id", ""), worker, stem, lambda wk, st: wk.render_png(st, w)
        )
    except engine_pool.WorkerError as exc:
        return jsonify(_worker_error_payload(exc)), 500
    resp = send_file(path, mimetype="image/png")
    resp.headers["Cache-Control"] = "no-store"  # rev 参数负责客户端缓存节流
    return resp


@app.post("/api/engine/update_source")
@_under_adoption_gate
def api_engine_update_source():
    """把当前图内修改**写回原始单图文件**（figures 目录里的 stem.pdf / stem.png）。

    原文件先备份到 cache/original_backups/<时间戳>/；替换为原子操作。
    只覆盖图片文件，脚本不动——脚本与文件从此不再一一对应，但 override
    仍是文档里的真相（工具内渲染始终走脚本 + overrides）。
    """
    body = request.get_json(force=True)
    origin = _figure_origin_request(body)
    if origin is None:
        _refuse_artifact_policy(
            body.get("source_policy"), body.get("expected_source"), reason="writeback_not_supported"
        )
        _refuse_adopted_source(body.get("id", ""), reason="writeback_not_supported")
    if err := _write_back_forbidden():
        return err
    rel_id = body.get("id", "")
    patches = body.get("patches", [])
    # 可选：随写回把画布标注烙进原图（坐标已由前端换算成该图自身的 mm）
    annotations = [
        a
        for a in (body.get("annotations") or [])
        if isinstance(a, dict) and a.get("type") in engine_exportreq.ORIGINAL_OBJECT_TYPES
    ]
    if engine_runtimeasset.is_runtime_id(rel_id):
        # runtime 素材没有可写回的原件——后端**硬拒绝**，不是藏按钮
        # （ADR 0013 §7；code 与 runtimeasset.writeback_rejection 对拍看护）。
        # savefig 来源且磁盘上确有产物的那些，写回走它的 FileAsset 身份，
        # 那条路的事务防线一条不少。
        return jsonify(
            {
                "error": "运行时素材没有原始图文件，无法写回"
                "（磁盘上有同名产物时请从素材库的那一份写回）",
                "code": "runtime_asset_has_no_original_artifact",
                "params": {"id": rel_id},
            }
        ), 400
    src = safe_resolve(rel_id)
    if annotations and not src.with_suffix(".pdf").exists():
        return jsonify(
            {
                "error": "该素材只有位图、没有矢量 PDF，暂不支持把标注写回原图",
                "code": "annotations_need_pdf",
            }
        ), 400
    # 打开的是 `panel.pdf` 而它是同脚本里另一张图（`panel-2`）写的：编辑、基线都归那张图，写回只写它自己的文件
    admitted = _admit_figure_origin(rel_id, origin) if origin is not None else None
    stem, info = (admitted.stem, None) if admitted is not None else _disk_panel(src)
    if info is None and admitted is None:
        return jsonify(
            {"error": "该面板不可参数化（没有对应脚本）", "code": "not_parameterizable"}
        ), 404
    if fmt_err := _write_back_format_error(src):
        # 起 worker 之前就拒（判据与 `_write_source_files` 里那道是同一个函数）
        return _write_back_error_response(fmt_err)
    worker = (
        admitted.worker
        if admitted is not None
        else _safe_worker(info["script"], info["entry"], stem)
    )
    try:
        result = _write_source_files(
            src,
            patches,
            worker,
            annotations=annotations,
            expected_mtime=body.get("expected_mtime"),
            stem=stem,
            **({"figure_origin_session": admitted} if admitted is not None else {}),
        )
    except (
        SourceChangedError,
        ScriptChangedError,
        ReplayDivergenceError,
        WriteBackVerifyError,
        WriteBackFutureError,
        WriteBackPersistError,
        FileLockedError,
        WriteBackFormatError,
        engine_pool.WorkerError,
    ) as exc:
        return _write_back_error_response(exc)
    # 把这组修改追加为该图的版本历史，末位即当前基线：
    # 新拖入的同名面板自动继承，双击进编辑态能接着改。
    # 带上 commit 后的文件身份——外部重写产物后基线要能被判失效
    append_baked(stem, patches, files=result["file_identity"])
    return jsonify(
        _write_back_response(
            result,
            baked=bool(patches),
            **({"figure_origin": admitted.origin} if admitted is not None else {}),
        )
    )


def _write_back_forbidden():
    """项目被设为只读时拒绝一切「写回原始文件」类操作；返回错误响应或 None。"""
    st = engine_config.project_settings(str(require_project()))
    if st.get("allow_write_back") is False:
        return jsonify(
            {
                "error": "该项目已设为只读：不允许写回原始文件（可在项目设置中恢复可写）",
                "code": "write_back_disabled",
            }
        ), 403
    return None


class WriteBackFormatError(RuntimeError):
    """画布上这张素材不是写回会重写的格式（JPEG / TIFF）：写回与版本恢复都一个字节写不进它。"""

    def __init__(self, fmt: str) -> None:
        super().__init__(f"写回只支持 PDF / PNG 素材，这张是 {fmt}")
        self.format = fmt


class WriteBackForeignFileError(WriteBackFormatError):
    """要写的文件不是这张图自己 savefig 出来的（同一 stem 下另一张图写的，`panel.png` 甲 / `panel.pdf` 乙）。
    拿甲去覆盖乙的产物是丢用户数据——拒绝，原件零改动。是 `WriteBackFormatError` 的子类，沿用它的全部
    捕获点；响应在 `_write_back_error_response` 里先于父类判。"""

    def __init__(self, name: str) -> None:
        RuntimeError.__init__(self, f"{name} 不是这张图自己保存的文件，写回不会覆盖它")
        self.format = ""
        self.name = name


class WriteBackMultipagePdfError(WriteBackForeignFileError):
    """要写的文件是这次运行里脚本用 `PdfPages` 写的 PDF（多页 PDF 不是任何一张图的 savefig 原件，#1370）。
    写回只会把**一张图**刻进去：覆盖它等于丢掉其余各页。对所有 stem 一视同仁地拒绝（包括认领了它某一页的那些
    stem），原件零改动；是 `WriteBackForeignFileError` 的子类，响应在 `_write_back_error_response` 里先于父类判。"""

    def __init__(self, name: str) -> None:
        super().__init__(name)
        RuntimeError.__init__(self, f"{name} 是脚本用 PdfPages 写的 PDF，写回不会覆盖它；请用导出")


def _pdf_pages_paths(worker, root: Path) -> set[str]:
    """这次运行里脚本用 `PdfPages` 写的那些文件在项目里的位置（绝对路径，已 normcase）。来源是 build 响应的 `pdf_pages`
    摘要（`figcapture.PdfPagesLedger.summary`）。`scope` 为 `project` 与 `execution` 的相对路径都认：safe 档默认把脚本
    放在沙盒目录里跑，PdfPages 写进的是沙盒（`execution`），但用户自己在终端里跑同一份脚本，写出的就是项目里**同一个
    相对路径**——那份文件才是写回会碰到的东西（找原件也是按项目目录里的名字找，`find_original_artifact`）。
    `unresolved`（根外路径 / 没有后缀的目的地）不外发路径，也就没有可核对的位置。

    不看页数：只写了 1 页的 `PdfPages` 同样不是任何图的 savefig 原件，覆盖它抹掉的是脚本的整份输出，一并拒绝。
    """
    out = set()
    for item in getattr(worker, "last_build_pdf_pages", None) or []:
        if not isinstance(item, dict) or item.get("scope") not in ("project", "execution"):
            continue
        if not item.get("path"):
            continue
        out.add(os.path.normcase(os.path.abspath(root / str(item["path"]))))
    return out


def _refuse_pdf_pages_source(worker, src: Path) -> None:
    """热会话的 build 已经知道 `src` 是 `PdfPages` 写的就在这里拒绝——不必先起一次性 worker 把脚本全量重跑一遍
    （重放后的 `_own_write_back_targets` 是同一条规则的第二道，覆盖热会话没有这份摘要的情形）。"""
    root = Path(getattr(worker, "figures_dir", None) or src.parent)
    if os.path.normcase(os.path.abspath(src)) in _pdf_pages_paths(worker, root):
        raise WriteBackMultipagePdfError(src.name)


def _own_write_back_targets(
    worker, stem: str, src: Path, targets: list[Path], *, need_pdf: bool = False
) -> list[Path]:
    """写回目标里去掉**另一张捕获图**的原件（它在这次运行里写的文件，热会话的 build 描述符）。

    主语是「别的图写的」，不是「这张图没存过的格式」：磁盘上与它同名、但这次运行里没有任何图写过的文件
    （手工导出 / 旧版本脚本留下的）照旧是写回目标。`src` 本身是别的图的原件 → `WriteBackForeignFileError`。"""
    root = Path(getattr(worker, "figures_dir", None) or src.parent)
    foreign = set()
    for d in getattr(worker, "last_build_descriptors", None) or []:
        art = d.get("original_artifact")
        if d.get("stem") != stem and art:
            foreign.add(os.path.normcase(os.path.abspath(root / art)))

    pdf_pages = _pdf_pages_paths(worker, root)

    def is_foreign(p: Path) -> bool:
        return os.path.normcase(os.path.abspath(p)) in foreign

    def is_pdf_pages(p: Path) -> bool:
        return os.path.normcase(os.path.abspath(p)) in pdf_pages

    if is_pdf_pages(src):
        # 先于「别的图的原件」判：这条要引导去导出，不是「换个图」
        raise WriteBackMultipagePdfError(src.name)
    if is_foreign(src):
        raise WriteBackForeignFileError(src.name)
    kept = [p for p in targets if not is_foreign(p) and not is_pdf_pages(p)]
    if need_pdf and not any(p.suffix.lower() == ".pdf" for p in kept):
        # 带画布标注的写回要先画在 PDF 上、PNG 再由它栅格化：同名 PDF 被上面的守卫去掉了，就没有可画的载体。
        # 不能只写 PNG 并丢掉标注——前端写回成功后会把这些标注对象从画布摘掉，等于静默丢用户的编辑；
        # 受控 409（原件零改动、还没建任何临时文件），文案同样指向被去掉的那份 PDF
        dropped = next((p for p in targets if p.suffix.lower() == ".pdf"), None)
        if dropped is not None:
            raise (
                WriteBackMultipagePdfError(dropped.name)
                if is_pdf_pages(dropped)
                else WriteBackForeignFileError(dropped.name)
            )
    return kept


def _write_back_format_error(src: Path) -> WriteBackFormatError | None:
    """写回的目标是 `src` 同名的 .pdf / .png（`WRITE_BACK_EXT`）。`src` 自己不在其中时，画布上这张
    一个字节都不会变——以前会报成功、记下基线（JPEG 一直如此；#534 让 TIFF 也走到这里）。
    **唯一判据**：update_source / history/restore 的早检与 `_write_source_files` 里的扼流点都问它。"""
    if src.suffix.lower() in WRITE_BACK_EXT:
        return None
    return WriteBackFormatError(src.suffix.lstrip(".").upper())


class FileLockedError(RuntimeError):
    """目标文件被别的程序占用，替换不了（Windows 上的独占锁）。

    第 2 个目标撞锁时**先把已经换掉的从备份恢复回去**：一张图的 PDF 与 PNG
    分岔（矢量是新的、位图还是旧的）比整件事失败糟糕得多——用户在画布上看到
    的是位图，投出去的是矢量。恢复成功 = 原文件一个字节都没变；恢复也失败
    （备份也被锁）才退回「部分完成」的如实报告。
    """

    def __init__(
        self,
        name: str,
        detail: str,
        updated: list[str],
        rolled_back: list[str] | None = None,
        rollback_failed: list[str] | None = None,
        kept_external: list[str] | None = None,
    ):
        self.rolled_back = list(rolled_back or [])
        self.rollback_failed = list(rollback_failed or [])
        #: 替换之后又被外部改过、因此没有回滚的目标（保留的是外部版本）
        self.kept_external = list(kept_external or [])
        tail = ""
        if self.rolled_back and not self.rollback_failed:
            tail = f"（已回滚 {'、'.join(self.rolled_back)}，原文件未变）"
        elif self.rollback_failed:
            tail = f"（{'、'.join(self.rollback_failed)} 回滚失败，仍是新内容）"
        if self.kept_external:
            tail += f"（{'、'.join(self.kept_external)} 在替换之后又被外部修改，已保留外部版本、未回滚）"
        super().__init__(f"{name} 正被其它程序占用，无法覆盖：{detail}{tail}")
        self.name = name
        #: 仍处于「已被换掉」状态的文件（回滚成功后为空）
        self.updated = updated


class SourceChangedError(RuntimeError):
    """写回目标在用户按下确认之后被外部改过（mtime 与前端手里的对不上）。

    典型场景：AI 桥改了脚本重出、另一个标签页刚写回过同一张图、用户自己在
    别的工具里存了一次。这时候按旧状态覆盖 = 悄悄吃掉别人的改动。
    """

    def __init__(self, name: str, expected: int, actual: int):
        super().__init__(f"{name} 已被外部修改")
        self.name = name
        #: 本次已替换、但替换之后又被外部改过因而没有回滚的目标（保留外部版本）
        self.kept_external: list[str] = []
        self.expected = expected
        self.actual = actual


class ScriptChangedError(RuntimeError):
    """生成这张图的脚本，在当前会话 spawn 之后被改过。

    热会话里跑的还是旧代码，mtime watcher 有 2 秒轮询窗口——那个窗口里写回，
    落盘的是旧脚本的产物，而下一次渲染就会变成新脚本的样子，两者再也对不上。
    """

    def __init__(self, script: str, expected: str, actual: str):
        super().__init__(f"脚本 {script} 已改动")
        self.script = script
        self.expected = expected
        self.actual = actual


class ReplayDivergenceError(RuntimeError):
    """热会话的 manifest 与「全新 worker 全量重放」的对不上。

    这是 FigS3 那一类问题（热态所见 ≠ 重开后重放）的最后一道防线：写回把热态
    的样子刻进用户原件，而重开项目后引擎会按 patches 全量重放——两者不一致，
    用户下次打开就会看到一张与文件里不同的图，且无从判断哪一份才是对的。
    """

    def __init__(self, diffs: list[dict]):
        head = "；".join(f"{d['gid'] or 'figure'}.{d['field']}" for d in diffs[:3])
        more = f"（另有 {len(diffs) - 3} 处）" if len(diffs) > 3 else ""
        super().__init__(f"{head}{more}")
        self.diffs = diffs


class WriteBackFutureError(RuntimeError):
    """写回前自检：这组 patches 里有**更新的 Tavotto 写下、这一版认不出**的修改（`future_props`）。

    这一版不应用它们（项目照样打开，见 `overrides.known_props`），所以画布上看不到、重放出来的图里也没有——
    写回的话原文件里就少了这些修改，而项目文件里它们还在，换回新版本再看又是另一张图。不静默丢、也不报成
    「重放时出现了警告」：说清楚是新版本的修改、请更新后再写回。原文件零改动。
    """

    def __init__(self, props: list[str]):
        super().__init__(", ".join(props))
        self.props = props


class WriteBackVerifyError(RuntimeError):
    """写回前自检不通过：worker 报了 warning，这组 patches 没有全部落到图上。

    warning 的来源是 `overrides.apply`——「元素不存在（脚本可能已改动）」、
    「属性不支持」、「应用失败 / 还原失败」。写回是**覆盖用户原始文件**的一步，
    这时候半对的图比报错糟糕得多：用户看到的画布是带这条修改的，写进 PDF 的
    却不是，而原文件已经被换掉了，事后根本对不出来。所以一条 warning 就阻断。
    """

    def __init__(self, warnings: list[str]):
        head = "；".join(warnings[:3])
        more = f"（另有 {len(warnings) - 3} 条）" if len(warnings) > 3 else ""
        super().__init__(f"{head}{more}")
        self.warnings = warnings


class WriteBackPersistError(RuntimeError):
    """commit 的落盘准备（拷备份 + fsync 备份与 staging）或原件核验没过，一个目标都还没替换。

    与 `FileLockedError` 分成两类是刻意的（issue #252）：这一类发生在任何
    `replace` **之前**，不存在回滚，原文件一字未动；「replace 之后目录项落盘
    失败」则根本不走异常，只记日志——文件已换，再报失败只会让人误以为没写进去。
    prepare 时读不到原件、或读取前后元信息变化时也没有可核验的基准：不跳过，
    同样落进这一类。
    """

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _write_back_warning_error(exc: "WriteBackVerifyError") -> str:
    return (
        f"写回前自检未通过，原文件未做任何修改：{exc}。"
        "这些元素/属性没能应用到图上——通常是脚本改过了（元素的 gid 变了或"
        "已删除）。请重新渲染确认当前效果，或撤销对应的修改后再写回。"
    )


# ---- 写回事务：prepare → verify → commit ------------------------------------
#: 干净重放与热态 manifest 的几何容差（figure 分数坐标，bbox/anchor 逐项）。
#: 0.5% 是「同一张图两次独立渲染的浮点噪声」与「真的挪位了」之间的分界：
#: 文字错位那类事故的偏移量是百分之几到几十，噪声在 1e-6 量级。
REPLAY_GEOM_TOL = 0.005
#: 画布尺寸容差（mm）。size_mm 由 figsize 直接算出，两次重放该逐位相同。
REPLAY_SIZE_TOL = 0.01
#: 落盘后页面尺寸自检的容差（mm）——这一档只看「有没有整体错档」。
POST_CHECK_SIZE_TOL = 0.5
#: 分歧清单最多回多少条（够定位问题，又不至于把响应撑成一页 JSON）。
REPLAY_DIFF_LIMIT = 20
#: 几何分歧最多记几行日志：409 让用户「报告给开发者」，诊断包里得看得出是哪个元素分岔。
REPLAY_DIFF_LOG_LIMIT = 5
#: 几何分歧的字段闭集（`_compare_manifests` 只产出这几种），日志里明文放行。
REPLAY_DIFF_FIELDS = ("size_mm", "bbox", "anchor", "missing_in_replay", "missing_in_hot")
#: 像素门探针的目标像素宽（热态与重放各出一张，逐 RGBA 通道比差异）。
#: 3×2 英寸的图在这一档约 66 万像素——线型 / 字形级的差异足够显影，
#: 两张探针图合计也只要几十毫秒，相对整个写回（重跑一遍脚本）可以忽略。
REPLAY_PIXEL_WIDTH = 1000
#: 像素门阈值（三指标任一越界即分歧，语义见 scripts/ci/pixelcompare.py）。
#: 通过态的基线是**逐字节相同**——热态与重放出自同一台机器、同一个解释器、
#: 同一版 matplotlib，同一 dpi 的两次 savefig 本就该逐位一致（不变式套件
#: 每天在拿字节相等断言 preview_png）。这里的余量只为万一的解码 / 抗锯齿
#: 抖动兜底，并刻意远低于最小的真实信号（虚线化一条曲线 ≈ 0.2% 变化像素，
#: 改色 / 改透明度更大）。比 CompatBench 的跨版本保真阈值（0.004 / 1.2 /
#: 140）严一个量级是有意的：那边比的是两个 matplotlib 世界，这边比的是
#: 同一个世界里的同一张图。
REPLAY_PIXEL_TOL = {
    "changed_pixel_ratio": 0.001,
    "mean_abs_diff": 0.5,
    "max_abs_diff": 64,
}


def _f(value) -> float | None:
    """manifest 里的数值统一成 float。

    manifest 是经 JSON 落盘的，worker 的 `default=` 兜底可能把 numpy 标量写成
    字符串（`float()` 失败时它回 `str(o)`）——不统一化的话「0.5」与 0.5 会被
    判成分歧，把一条真防线变成天天误报的噪音。
    """
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _vec(value, n: int) -> list[float] | None:
    if not isinstance(value, (list, tuple)) or len(value) != n:
        return None
    out = [_f(v) for v in value]
    return None if any(v is None for v in out) else out  # type: ignore[return-value]


def _manifest_hash(man: dict) -> str:
    """manifest 的内容指纹（canonical JSON 的 sha256，带算法前缀）。

    与 `patchspec.canonical_json` 同一口径（sort_keys + 紧凑分隔符 +
    ensure_ascii=False），这样「哪一版 patches」与「重放出的哪一份 manifest」
    是两个能对上的、可复现的值。
    """
    text = json.dumps(man, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _compare_manifests(hot: dict, fresh: dict) -> tuple[list[dict], int]:
    """热态 manifest vs 干净重放 manifest → (分歧清单, 逐项比过的元素数)。

    比 gid 集合、每个元素的 bbox/anchor、以及 figure 的 size_mm。只比几何：
    **位置**是热会话增量应用与全量重放最容易分岔的地方（FigS3 事故就是这条）。
    颜色 / 线型 / 字体样式 / 透明度这类几何不变的纯属性差异这把尺子量不到
    （PR #49 的 bar_series.facecolor 就逃过它了）——那一层归
    `_replay_pixel_diff` 的像素门（issue #81），两道一起才是完整的 verify。
    """
    diffs: list[dict] = []
    hot_size, fresh_size = _vec(hot.get("size_mm"), 2), _vec(fresh.get("size_mm"), 2)
    if hot_size is None or fresh_size is None:
        if hot.get("size_mm") != fresh.get("size_mm"):
            diffs.append(
                {
                    "gid": "",
                    "field": "size_mm",
                    "hot": hot.get("size_mm"),
                    "fresh": fresh.get("size_mm"),
                }
            )
    elif any(abs(a - b) > REPLAY_SIZE_TOL for a, b in zip(hot_size, fresh_size)):
        diffs.append({"gid": "", "field": "size_mm", "hot": hot_size, "fresh": fresh_size})

    hot_els = {el.get("gid"): el for el in hot.get("elements", []) if el.get("gid")}
    fresh_els = {el.get("gid"): el for el in fresh.get("elements", []) if el.get("gid")}
    for gid in sorted(set(hot_els) - set(fresh_els)):
        diffs.append({"gid": gid, "field": "missing_in_replay", "hot": "存在", "fresh": None})
    for gid in sorted(set(fresh_els) - set(hot_els)):
        diffs.append({"gid": gid, "field": "missing_in_hot", "hot": None, "fresh": "存在"})

    common = sorted(set(hot_els) & set(fresh_els))
    for gid in common:
        for field, n in (("bbox", 4), ("anchor", 2)):
            a, b = hot_els[gid].get(field), fresh_els[gid].get(field)
            if a is None and b is None:
                continue
            va, vb = _vec(a, n), _vec(b, n)
            if va is None or vb is None:
                if a != b:
                    diffs.append({"gid": gid, "field": field, "hot": a, "fresh": b})
            elif any(abs(x - y) > REPLAY_GEOM_TOL for x, y in zip(va, vb)):
                diffs.append({"gid": gid, "field": field, "hot": va, "fresh": vb})
    return diffs, len(common)


def _log_replay_divergence(stem: str, diffs: list[dict]) -> None:
    """几何分歧逐条进日志（前 `REPLAY_DIFF_LOG_LIMIT` 条）：元素 gid、字段、两边的数值。

    像素门发现分歧时本来就打 WARNING；几何这道以前只把 `diffs` 放进 409 响应体，
    服务端一个字不记，用户照提示发来的诊断包里查不到是哪个元素分岔（反馈包 WY3Y）。
    gid 是结构名、数值是 figure 分数坐标，不含文件内容与文字。
    """
    # 位置 / 尺寸分歧排在元素增减之前：挪位通常是根因，刻度文字多一个少一个往往是它的连带
    geom = sorted(
        (d for d in diffs if d.get("field") in REPLAY_DIFF_FIELDS),
        key=lambda d: REPLAY_DIFF_FIELDS.index(d["field"]),
    )
    for i, d in enumerate(geom[:REPLAY_DIFF_LOG_LIMIT], 1):
        LOG.warning(
            "写回几何门发现分歧 %d/%d: %s %s %s 热态=%s 重放=%s",
            i,
            len(geom),
            stem,
            d.get("gid") or "<figure>",
            engine_logsafe.known(d.get("field"), REPLAY_DIFF_FIELDS),
            d.get("hot"),
            d.get("fresh"),
        )


_BAKED_COPY_SLOT = re.compile(r"^(?:(axes_\d+)\.texts_(\d+)|(fig)\.artists_(\d+))$")


def _alias_baked_copies(hot: dict, fresh: dict, copies) -> dict:
    """写进新脚本的图内副本（ADR 0207）在热态里叫 `axes_N.copy_xxxxxxxx`，到了新脚本里就是一段普通的
    `ax.text`（子图的 `axes_N.texts_K`、整图的 `fig.artists_J`），gid 对不上不是它们画得不一样。

    这里只做一件事：把热态 manifest 里这几个副本的 gid 换成新脚本里它们该有的序号名，**逐项比 bbox / anchor
    照旧**。对应关系按宿主分组、按创建次序：新脚本里热态没有的序号名，次序上第几个就是第几个副本。
    数目对不上（副本在新脚本里没被登记、或多出别的）就留着不换，那一项自然成为分歧——宁可不交付。
    """
    if not copies:
        return hot
    hot_gids = {el.get("gid") for el in hot.get("elements", [])}
    slots: dict[str, list[tuple[int, str]]] = {}
    for el in fresh.get("elements", []):
        gid = el.get("gid") or ""
        m = _BAKED_COPY_SLOT.match(gid)
        if m is None or gid in hot_gids:
            continue
        host, k = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
        slots.setdefault(host, []).append((int(k), gid))
    rename: dict[str, str] = {}
    used: dict[str, int] = {}
    for gid in copies:
        host = gid.split(".", 1)[0]
        ordered = sorted(slots.get(host, []))
        k = used.get(host, 0)
        if k < len(ordered):
            rename[gid] = ordered[k][1]
            used[host] = k + 1
    if not rename:
        return hot
    return {
        **hot,
        "elements": [
            {**el, "gid": rename[el["gid"]]} if el.get("gid") in rename else el
            for el in hot.get("elements", [])
        ],
    }


def _replay_pixel_diff(worker, fresh, stem: str) -> dict | None:
    """写回像素门：热态当前的样子 vs 干净重放，逐像素比对（issue #81）。

    `_compare_manifests` 只量几何——颜色 / 线型 / 字体样式 / 透明度 / hatch /
    marker 这类**几何不变的纯属性差异**它一项都量不到，而它们同样会把「用户
    看到的」与「写进原件的」变成两张图（PR #49 的 facecolor 恢复顺序 bug 报了
    0 处分歧）。像素是这些属性最终兑现的地方，也是唯一不用逐属性枚举、连
    manifest 没暴露的属性都逃不掉的一把尺。

    两侧都用协议既有的 `render_png`（画热会话 / 重放会话**当前**的 live
    figure，不重新 apply）：热侧渲染的正是「用户此刻所见」，重放侧在
    `fresh.override(stem, patches)` 之后就是「重开项目后重放出来的」。同一台
    机器、同一个解释器、同一版 matplotlib、同一 dpi——通过态本就该逐字节
    相同，字节相同直接放行；不同才解码按 `REPLAY_PIXEL_TOL` 三指标裁决，
    底噪与容差只为解码 / 抗锯齿抖动兜底，不给真实属性差异留活口。

    只在 `_hot_manifest` 判定「热态最后应用的正是这组 patches」之后调用——
    与 manifest 比对同一条前提：热态压根不是这组 patches 时（历史恢复、跨面板
    同步），比出来的差异全是假的，那时如实回 `fresh_only`，不装比过。
    探针渲染失败一律**让异常冒出去**（写回失败、原件零改动）：查不了 ≠ 查过，
    静默降级会把这道门慢慢变成空转的门禁。

    返回 (分歧项 | None, 状态)：状态回填进 `verification["pixels"]`——
    `"ok"` = 比过且一致；`"hot_rebuilt"` = 热会话在探针中途被 workerd 透明
    重开（`unknown_session` → `_open()` → 重试），它此刻画的是脚本原样、
    不再是「用户所见」的热态基准，本次像素比对**作废但如实报告**。误报一次
    分歧，用户学到的就是「这个提示可以无视」。
    """
    hot_png = Path(worker.render_png(stem, REPLAY_PIXEL_WIDTH))
    if not getattr(worker, "built", True):
        # 透明重开把 built 置回了 False（且不重放 patches）：探针画的是原样
        LOG.warning("写回像素门：热会话在探针中途被重开，本次像素比对作废: %s", stem)
        return None, "hot_rebuilt"
    fresh_png = Path(fresh.render_png(stem, REPLAY_PIXEL_WIDTH))
    if hot_png.read_bytes() == fresh_png.read_bytes():
        return None, "ok"
    metrics = pdfbackend.compare_png(hot_png, fresh_png)
    exceeded = {
        k: metrics.get(k)
        for k, tol in REPLAY_PIXEL_TOL.items()
        if _f(metrics.get(k)) is not None and _f(metrics.get(k)) > tol
    }
    if metrics.get("ok", False) and not exceeded:
        return None, "ok"  # 抖动在底噪 / 容差之内：不算分歧
    LOG.warning("写回像素门发现分歧: %s %s（阈值 %s）", stem, metrics, REPLAY_PIXEL_TOL)
    return (
        {
            "gid": "",
            "field": "pixels",
            "hot": "热态渲染",
            "fresh": "全量重放",
            "metrics": metrics,
            "exceeded": exceeded,
            "tolerance": dict(REPLAY_PIXEL_TOL),
        },
        "diverged",
    )


def _write_back_prepare(src: Path, worker, expected_mtime) -> None:
    """写回前置校验：目标文件没被外部改过、脚本没在会话背后换过。

    `expected_mtime` 比对的是**请求点名的那个素材**（`src`）：它是前端 assetStore
    里唯一有 mtime 的那一份；同 stem 的另一载体（PDF↔PNG）客户端并不持有它的
    mtime，服务端也就无从判定「用户看到的是哪一版」，硬拿同一个数去比只会必然
    误报。缺省（旧前端）跳过整条检查。
    """
    if expected_mtime is not None:
        try:
            actual = int(src.stat().st_mtime)
        except OSError:
            actual = 0
        if actual != int(expected_mtime):
            raise SourceChangedError(src.name, int(expected_mtime), actual)

    figures_dir = getattr(worker, "figures_dir", "")
    script_name = getattr(worker, "script_name", "")
    spawned = getattr(worker, "script_sha1", "")
    if not (figures_dir and script_name and spawned):
        return  # 会话没记指纹（读不到脚本）：没有可比的基准，不臆断
    now = engine_pool.script_sha1(figures_dir, script_name)
    if now and now != spawned:
        raise ScriptChangedError(script_name, spawned, now)


def _source_fingerprint(paths) -> dict[Path, tuple[int, int, str] | None]:
    """目标文件的纳秒 mtime、长度及内容身份；读取前后元信息变化时不可核验。"""
    out = {}
    for p in paths:
        try:
            before = p.stat()
            digest = _sha1_of(p)
            after = p.stat()
            stamp = (before.st_mtime_ns, before.st_size)
            out[p] = (*stamp, digest) if stamp == (after.st_mtime_ns, after.st_size) else None
        except OSError:
            out[p] = None
    return out


def _assert_sources_unchanged(base: dict, paths) -> None:
    """备份前和每次替换前复核尚未替换的原件，保护验证、备份及两次替换间的外改。"""
    paths = list(paths)
    current = _source_fingerprint(paths)
    for p in paths:
        want = base.get(p)
        if want is None:
            raise WriteBackPersistError(f"无法核验写回原件: {p.name}")
        now = current[p]
        if now != want:
            raise SourceChangedError(
                p.name, int(want[0] // 1_000_000_000), int((now or (0, 0))[0] // 1_000_000_000)
            )


def _hot_manifest(worker, stem: str, patches: list) -> dict | None:
    """热会话当前的 manifest；拿不到（或热态压根不是这组 patches）回 None。

    只有热会话最后应用的正是**这一组** patches 时，两份 manifest 才可比。
    历史版本恢复、跨面板同步这类入口写回的是会话里没应用过的 patches，那时候
    比出来的差异全是假的——报一次假的 `replay_divergence`，用户学到的是
    「这个提示可以无视」，真出事那天它就不再是防线了。
    """
    want = engine_patchspec.patch_hash(patches)
    # 按 **stem** 问，不是按 worker 问：一个脚本可以登记多个 stem，它们共用
    # 同一条会话（见 `pool.stem_patch_hash` 的说明）。
    if engine_pool.stem_patch_hash(worker, stem) != want:
        return None
    path = Path(engine_figcapture.usable_preview_path(worker.out_dir, stem, ".json"))
    if not path.exists():
        try:
            worker.override(stem, patches)  # 同一组 patches，幂等
        except engine_pool.WorkerError:
            return None
        # 重渲染可能刚把失效 stem 修好（清掉标记）：路径要重取，否则读的还是失效哨兵、热重放校验被跳过
        path = Path(engine_figcapture.usable_preview_path(worker.out_dir, stem, ".json"))
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _rollback(
    done: list[Path],
    backup_dir: Path,
    published: dict[Path, tuple[int, int, str] | None] | None = None,
) -> tuple[list[str], list[str], list[str]]:
    """把已经替换掉的目标从本次备份恢复回去，返回 (成功, 失败, 外部改过未回滚) 三份文件名。

    恢复前先核目标仍是**我们发布的那一版**（`published` 里记的 `(mtime_ns, size, sha1)`，
    与 `_source_fingerprint` 同一判据）：替换之后又被外部改过的目标，备份是更早的原件，
    盖上去就吞掉外部那份新改动——保留外部版本、不回滚、如实报告（Codex #1697 P1）。
    """
    rolled, failed, kept = [], [], []
    for target in done:
        if published is not None and target in published:
            if _source_fingerprint([target])[target] != published[target]:
                LOG.warning("写回回滚跳过: %s 在替换之后被外部修改，保留外部版本", target.name)
                kept.append(target.name)
                continue
        try:
            shutil.copy2(backup_dir / target.name, target)
            rolled.append(target.name)
        except OSError:
            LOG.error("写回回滚失败: %s（备份在 %s）", target.name, backup_dir, exc_info=True)
            failed.append(target.name)
    return rolled, failed, kept


def _discard_updating(tmps: list[tuple[Path, Path]]) -> None:
    """写回失败后清掉全部 `.updating`：**尽力而为**。

    清不掉（Windows 上被短暂锁住）只记日志——第二个 OSError 不许盖掉触发清理的
    那个原错，否则承诺的 409 变成 500（Codex #595 P2）。三个失败出口共用这一处。
    """
    for _t, leftover in tmps:
        try:
            leftover.unlink(missing_ok=True)
        except OSError:
            LOG.warning("写回失败后清理临时文件失败: %s", leftover, exc_info=True)


def _write_back_source_versions(targets: list[Path]) -> dict:
    """与提交及回滚共用一份文件身份判据。"""
    return _source_fingerprint(targets)


def _check_write_back_sources(tmps: list[tuple[Path, Path]], versions: dict) -> None:
    _assert_sources_unchanged(versions, [target for target, _tmp in tmps])


def _new_backup_dir(root: Path) -> Path:
    """本次写回**独占**的备份目录：`<月日_时分秒>`，同一秒已被占用就接 `-2`、`-3`…

    按秒命名的目录在同一 stem 一秒内写回两次时会被共用：第二次的备份覆盖第一次的
    （第一次写回前的原件就此丢失），第二次备份失败时的清理还会删掉第一次的备份
    （Codex #595 P2）。`exist_ok=False` 让「建出来」本身就是占有，不存在先查后建的窗口。
    """
    root.mkdir(parents=True, exist_ok=True)
    base = time.strftime("%m%d_%H%M%S")
    n = 1
    while True:
        cand = root / (base if n == 1 else f"{base}-{n}")
        try:
            cand.mkdir()
            return cand
        except FileExistsError:
            n += 1


def _backup_targets(tmps: list[tuple[Path, Path]], backup_root: Path, stem: str) -> Path:
    """commit 的第一轮：把**全部**目标备份进本次独占的备份目录并落盘，一个原件都还没被替换。

    回这个目录（回滚与响应用它）。落盘（ADR 0023 §3.1，issue #252）：`os.replace`
    只保证「要么旧要么新」，不保证新内容已离开页缓存，所以**碰任何目标之前**先把
    备份与 staging 都 fsync 掉，新建的各级目录的名字也要在各自父目录里落盘——否则
    掉电后原图已是新内容、备份目录却整个不见了。

    任何一步失败（建目录 / 磁盘满 / 权限 / fsync）：删掉这次写下的备份（含半截的
    那份）、本次目录一并删掉、清掉所有 `.updating`，抛 `WriteBackPersistError`——
    此刻原件零改动，走写回事务统一的 409。
    """
    written: list[Path] = []
    backup_dir: Path | None = None
    try:
        # 这次新建出来的各级目录（最深的在前）；本次的备份目录必然是新建的
        created_dirs = [p for p in (backup_root, *backup_root.parents) if not p.exists()]
        backup_dir = _new_backup_dir(backup_root)
        created_dirs.insert(0, backup_dir)
        for target, tmp in tmps:
            backup = backup_dir / target.name
            written.append(backup)  # 先登记再拷：拷到一半抛了，半截文件也要删得掉
            # 先拷内容、趁备份还可写时 fsync，最后才抄权限与时间戳：原图若是
            # 0444（目录可写时照样能被 replace），copy2 会把只读位带到备份上，
            # 之后再以可写方式打开它 fsync 就是 PermissionError。
            shutil.copyfile(target, backup)
            engine_atomicio.fsync_file(backup)
            shutil.copystat(target, backup)
            engine_atomicio.fsync_file(tmp)
        engine_atomicio.fsync_dir(backup_dir)
        for created in created_dirs:
            engine_atomicio.fsync_dir(created.parent)
    except OSError as exc:
        # 清理全部尽力而为、逐个吞错：文件系统正在报 EIO / EROFS 时 unlink 也可能
        # 失败，不许它盖掉结构化的 409。
        for dest in written:
            try:
                dest.unlink(missing_ok=True)
            except OSError:
                LOG.warning("写回失败后清理备份失败: %s", dest, exc_info=True)
        if backup_dir is not None:
            try:
                backup_dir.rmdir()  # 目录是本次独占的；删不掉就是还有东西，留着
            except OSError:
                pass
        _discard_updating(tmps)  # 不给图库留下半成品
        LOG.error("写回落盘失败（替换之前，原文件未动）: %s: %s", stem, exc)
        raise WriteBackPersistError(str(exc)) from exc
    return backup_dir


def _write_source_files(
    src: Path,
    patches: list,
    worker,
    annotations: list | None = None,
    expected_mtime=None,
    stem: str | None = None,
    *,
    figure_origin_session=None,
) -> dict:
    """写回事务：prepare → verify → commit，任一环不过就保持原文件零改动。

    **staging 的 PDF/PNG 由一个全新的一次性 worker 产出，不用热会话。**
    热会话是增量的：build 之后经历过任意多次 override 与还原，它「现在的样子」
    未必等于「按这组 patches 从零重放一次的样子」（FigS3 事故就是这个差）。
    写回是把某一版刻进用户原件，那就必须刻**可复现的那一版**——重开项目后引擎
    重放出来的，正是干净重放这一版。代价是每次写回都要重跑一遍脚本（heavy 的
    分钟级），这是正确性优先的自觉取舍，不许为省时间跳过。同一次写回只 build
    一次：override + PDF + PNG 全共用这一个 worker。

    annotations 非空时（写回携带画布标注，坐标为该图自身的 mm），先在导出的
    PDF 上矢量绘制标注，PNG 再由注好的 PDF 重新栅格化——两种载体逐像素同源。

    替换失败要当成一等公民处理：Windows 上文件被 Acrobat / 看图工具打开时
    是**独占锁**，`replace` 直接抛 PermissionError。不接住的话用户会拿到一个
    500 加一串 traceback，图库里还留下一个 `.Fig1.pdf.updating` 垃圾文件，
    下次再看见它完全不知道是什么。

    **staging 阶段（导出 + 标注 + 自检）任何异常都要清干净临时文件**：
    以前只有「文件被占用」那一条路径清理，PDF 导出成功而 PNG 导出抛
    WorkerError 时，`.Fig1.pdf.updating` 就永久留在图库里了。
    """
    # `stem` 是被写回的那张图（`_disk_panel` 解出来的）；缺省 = 文件名 stem（老调用方 / 注册表不认得时）
    stem = stem or src.stem
    if figure_origin_session is not None:
        figure_origin_session.check()
        if figure_origin_session.worker is not worker or figure_origin_session.stem != stem:
            raise _FigureOriginError("The writeback Figure differs from its historical input.")
        if engine_enginesession.is_native(worker):
            raise _FigureOriginError(
                "The native Figure requires native replay verification for writeback."
            )
    if fmt_err := _write_back_format_error(src):
        # 唯一的扼流点：调用方忘了早检，也绝不「零个目标、报成功、记基线」
        raise fmt_err
    _write_back_prepare(src, worker, expected_mtime)
    _refuse_pdf_pages_source(worker, src)

    targets = [p for p in (src.with_suffix(ext) for ext in WRITE_BACK_EXT) if p.exists()]
    source_versions = _write_back_source_versions(targets)
    man_hot = _hot_manifest(worker, stem, patches)

    # ---- verify：全新 worker 全量重放，staging 也从它出 ----------------------
    # 脚本 `input()` 的答案：严格重放热态 build 时实际用到的那一组（ADR 0099 §五），从不问人
    fresh = engine_pool.one_shot(
        worker.script_name,
        worker.figures_dir,
        worker.entry,
        script_inputs=getattr(worker, "last_build_script_inputs", None) or [],
        # 解释器也钉热会话自己的：同项目另一个脚本可能已把共享的项目记录换成别的（#820 r4221133372）
        pinned=engine_pool.pin_of_worker(worker),
        # T03：重放跑的是**热会话自己冻结的那份运行配置**（argv），与热态一致才谈得上"重放 == 热态"；
        # 不读项目此刻的默认配置——之后用户换了参数也不能让这次验证拿另一组参数去比
        **({"run": worker.run} if getattr(worker, "run", None) is not None else {}),
        # 重放对写回目标（项目里的原件）的写换到一次性 worker 自己目录里的暂存副本：脚本经文件对象
        # `savefig(handle)` / open("wb") / os.replace 写回这些 PNG 时原件逐字节不动，prepare 时的指纹基线
        # 因此始终有效，重放窗口里的外部改动不会被吞（QA-WIN-51）
        isolate_writes=[str(t) for t in targets],
    )
    tmps: list[tuple[Path, Path]] = []
    warnings: list[str] = []
    future_props: list[str] = []  # 更新的 Tavotto 写下、这一版认不出的修改（WriteBackFutureError）
    try:
        resp = fresh.override(stem, patches)
        # 同一 stem 下别的图写的文件不是写回目标：按这次全量重放（一次性 worker 刚 build）的描述符收窄，
        # 在任何临时文件产生之前
        targets = _own_write_back_targets(fresh, stem, src, targets, need_pdf=bool(annotations))
        for w in resp.get("warnings") or []:
            if w not in warnings:
                warnings.append(str(w))
        man_fresh = json.loads(
            Path(engine_figcapture.usable_preview_path(fresh.out_dir, stem, ".json")).read_text(
                encoding="utf-8"
            )
        )
        pixel_state = None
        if man_hot is None:
            diffs, compared = [], 0
        else:
            diffs, compared = _compare_manifests(man_hot, man_fresh)
            if not diffs:
                # 几何这把尺子过了，再过像素门：颜色 / 线型 / 字体 / 透明度
                # 这类几何不变的纯属性分歧只有像素量得到（issue #81）
                pixel_diff, pixel_state = _replay_pixel_diff(worker, fresh, stem)
                if pixel_diff is not None:
                    diffs.append(pixel_diff)

        for target in targets:
            tmp = target.with_name(f".{target.name}.updating")
            tmps.append((target, tmp))  # 先登记再导出：中途抛了也要清得掉
            eresp = fresh.export(stem, patches, str(tmp), fmt=target.suffix.lstrip("."), dpi=600)
            for w in eresp.get("warnings") or []:
                if w not in warnings:  # PDF/PNG 两次导出报的是同一批
                    warnings.append(str(w))
            for f in eresp.get("future_props") or []:
                if f not in future_props:
                    future_props.append(str(f))
        if annotations:
            pdf_tmp = next((t for tg, t in tmps if tg.suffix == ".pdf"), None)
            png_tmp = next((t for tg, t in tmps if tg.suffix == ".png"), None)
            assert pdf_tmp is not None  # 端点已拦过「只有 PNG」的素材
            # 标注里的公式与导出同一份排版结果（ADR 0152 PR 4）
            pdfbackend.annotate_asset(
                pdf_tmp,
                png_tmp,
                annotations,
                dpi=600,
                math=engine_mathtypeset.layouts_for(annotations, _mathtext_project()),
            )
        if warnings:
            raise WriteBackVerifyError(warnings)
        if future_props:
            raise WriteBackFutureError(future_props)
        if diffs:
            _log_replay_divergence(stem, diffs)
            raise ReplayDivergenceError(diffs[:REPLAY_DIFF_LIMIT])
        # 与导出同一道生产者边界：matplotlib 把 CFF 字体（.otf、苹方 / 冬青黑体 / 思源这类 CJK 字体集）
        # 写进 TrueType 槽，刻进原件前换成真 TrueType（摸底 T-003）——不换的话用户自己的原图在 MuPDF
        # 一类阅读器里画错字、文字层读不回，检查器也报 `font_program_mismatch`。放在 verify 全过之后：
        # 409 的分支不碰 staging；标注已画进 PDF，这里只换字体程序，PNG 不受影响
        for target, tmp in tmps:
            if target.suffix.lower() == ".pdf":
                engine_artifactinspect.normalize_worker_pdf(tmp)
    except BaseException:
        _discard_updating(tmps)
        raise
    finally:
        engine_pool.discard(fresh)

    # ---- commit：先把全部备份做完并落盘 → 再逐个原子替换（中途失败则回滚） ----
    # 备份与替换**分成两轮**（QA 2026-09-24 SCI-05-B1）：以前是「备份一个、换一个」，
    # 第二个目标备份时磁盘满，PDF 已经换成新的、PNG 还是旧的，异常从 try 外面
    # 冒出去成了 500，`.updating` 留在图库里。备份与 staging 在任何一个原件被动之前
    # 全部拷完并 fsync（ADR 0023 §3.1，issue #252），失败时原件一个都还没碰过。
    # 热态与重放必须是同一代改指表画的、且落地前表没变（ADR 0106 §五）：否则两边读的不是同一份数据，
    # 像素门过了也不说明什么——不写（409 可重试），staging 清掉。核对之后**一直持项目锁到最后一个
    # replace 完成**：改指等这次提交落完才能换代，核对与提交之间没有空隙（Codex 评 #716 P1）
    remap_guard = (
        engine_inputremap.landing(
            worker.figures_dir,
            getattr(worker, "remap_generation", None),
            getattr(fresh, "remap_generation", None),
        )
        if getattr(worker, "figures_dir", None)
        else contextlib.nullcontext()
    )
    updated: list[str] = []
    done: list[Path] = []
    published: dict[
        Path, tuple[int, int, str] | None
    ] = {}  # 各目标发布的那一版的身份（暂存文件替换前）
    try:
        with remap_guard:
            if figure_origin_session is not None:
                figure_origin_session.check()
            # 重放可能分钟级：备份之前先确认要被覆盖的仍是用户看到的那一版（零改动 409）
            try:
                _check_write_back_sources(tmps, source_versions)
            except (SourceChangedError, WriteBackPersistError):
                _discard_updating(tmps)
                raise
            backup_dir = _backup_targets(tmps, project_backup_dir(), stem)
            for i, (target, tmp) in enumerate(tmps):
                # 备份之后、每次替换之前再核尚未替换的目标：备份必须就是将被覆盖的那一版；
                # 已替换的目标按事务规矩从备份回滚
                try:
                    _check_write_back_sources(tmps[i:], source_versions)
                except (SourceChangedError, WriteBackPersistError) as exc:
                    _discard_updating(tmps)
                    if not done:
                        shutil.rmtree(
                            backup_dir, ignore_errors=True
                        )  # 本次独占，且可能含新版的半截拷贝
                        raise
                    rolled, failed, kept = _rollback(done, backup_dir, published)
                    if failed:
                        raise FileLockedError(
                            getattr(exc, "name", target.name),
                            str(exc),
                            failed + kept,
                            rolled,
                            failed,
                            kept,
                        ) from exc
                    exc.kept_external = kept
                    raise
                # 发布身份取自 replace **之前**的暂存文件：rename 保留 mtime / size，而 replace 之后再 stat
                # 目标，中间若有外部写入，记下的就是外部那一版，回滚核对会放行、拿备份盖掉它（Codex #1697 P1）
                staged = _source_fingerprint([tmp])[tmp]
                try:
                    tmp.replace(target)
                except OSError as exc:
                    _discard_updating(tmps)  # 不给图库留下半成品
                    LOG.warning("写回原图失败（文件被占用？）: %s: %s", target.name, exc)
                    rolled, failed, kept = _rollback(done, backup_dir, published)
                    raise FileLockedError(
                        target.name, str(exc), failed + kept, rolled, failed, kept
                    ) from exc
                done.append(target)
                published[target] = staged
                updated.append(target.name)
    except (
        engine_inputremap.RemapChanged,
        _FigureOriginError,
        SourceChangedError,
        WriteBackPersistError,
    ):
        _discard_updating(tmps)
        raise
    # 目录项落盘放在整个替换循环**之后**、且只尽力而为：此刻各 replace 都已
    # 成功，新内容对任何读者已可见。失败只记 ERROR、不回滚——若塞进上面的
    # `except OSError`，就会回滚别的目标、独独留下刚换好的这一个，还对用户
    # 报「已回滚」（issue #252 讲的半应用陷阱）。
    for parent in dict.fromkeys(t.parent for t in done):
        try:
            engine_atomicio.fsync_dir(parent)
        except OSError:
            LOG.error("写回后目录项落盘失败（文件已替换，备份在 %s）: %s", backup_dir, parent)
    prune_backups(backup_dir.parent)
    LOG.info(
        "更新原图: %s → %s（备份 %s，标注 %d 条）",
        stem,
        updated,
        backup_dir.name,
        len(annotations or []),
    )

    verification = {
        "replay": "ok" if man_hot is not None else "fresh_only",
        "elements": compared,
    }
    if man_hot is None:
        # 没比 ≠ 没验：staging 本来就出自干净重放，只是没有可对照的热态基准
        verification["reason"] = "hot_state_differs"
    elif pixel_state is not None:
        # 能走到这儿 = 几何与像素两道门都过了（任一分歧早已抛出）；
        # "hot_rebuilt" = 像素门没比成（热会话中途被重开），如实报告
        verification["pixels"] = pixel_state
    # commit 之后各目标的身份，随基线一起入账（`_baked_matches_file` 的依据）。
    # sha1 与响应里的 `source_sha1` 是同一次计算，绝不各算一份。
    source_sha1 = {t.name: _sha1_of(t) for t in done}
    file_identity = {}
    for t in done:
        st = t.stat()
        file_identity[t.name] = {
            "sha1": source_sha1[t.name],
            "mtime_ns": st.st_mtime_ns,
            "size": st.st_size,
        }
    return {
        "updated": updated,
        "backup_dir": backup_dir,
        "patch_hash": engine_patchspec.patch_hash(patches),
        "source_sha1": source_sha1,
        "file_identity": file_identity,
        "manifest_hash": _manifest_hash(man_fresh),
        "verification": verification,
        "post_check": _post_check_size(done, man_fresh),
    }


def _post_check_size(done: list[Path], man_fresh: dict) -> str:
    """落盘后自检：写回的 PDF 页面尺寸对不对得上重放 manifest 的 size_mm。

    对不上**不回滚**——文件已经换掉了，再动一次只会让状态更难解释；备份还在，
    如实报告（响应 + ERROR 日志）就是这里能给的最有用的东西。
    """
    pdf = next((t for t in done if t.suffix.lower() == ".pdf"), None)
    want = _vec(man_fresh.get("size_mm"), 2)
    if pdf is None or want is None:
        return ""
    try:
        info = pdfbackend.probe_asset(pdf, "pdf")
        got = [info["w_pt"] * 25.4 / 72.0, info["h_pt"] * 25.4 / 72.0]
    except Exception:  # noqa: BLE001 — 自检读不动不算失败
        LOG.warning("写回后尺寸自检读不出 PDF: %s", pdf, exc_info=True)
        return ""
    if any(abs(a - b) > POST_CHECK_SIZE_TOL for a, b in zip(got, want)):
        LOG.error(
            "写回后尺寸自检不符: %s 实际 %.2f×%.2fmm，manifest %.2f×%.2fmm",
            pdf.name,
            got[0],
            got[1],
            want[0],
            want[1],
        )
        return "size_mismatch"
    return ""


def _write_back_response(result: dict, **extra) -> dict:
    """写回成功响应（update_source 与 history/restore 同构）。"""
    body = {
        "updated": result["updated"],
        "backup_dir": str(result["backup_dir"]),
        # warnings 恒为空（有一条就走 409），但字段必须在：前端据此确认
        # 「这次写回确实是全量应用的」，而不是靠「没报错」推断
        "warnings": [],
        "patch_hash": result["patch_hash"],
        "source_sha1": result["source_sha1"],
        "manifest_hash": result["manifest_hash"],
        "verification": result["verification"],
        **extra,
    }
    if result.get("post_check"):
        body["post_check"] = result["post_check"]
    return body


def _write_back_error_response(exc):
    """写回事务任一环失败（prepare / verify / commit）→ 409 + 专属 code；格式不是写回目标 → 400；不认识的回 None。"""
    if isinstance(exc, SourceChangedError):
        body = {
            "error": f"{exc.name} 已被外部修改（本工具之外），写回已取消，"
            "原文件未做任何改动。请刷新素材面板后重新确认再写回。",
            "code": "source_changed",
            "file": exc.name,
            "expected": exc.expected,
            "actual": exc.actual,
        }
        if exc.kept_external:
            body["error"] = (
                f"{exc.name} 已被外部修改（本工具之外），写回已取消。"
                f"{'、'.join(exc.kept_external)} 在本次替换之后也被外部修改过，"
                "已保留外部那一版、没有用备份覆盖。请刷新素材面板后重新确认再写回。"
            )
            body["kept_external"] = exc.kept_external
        return jsonify(body), 409
    if isinstance(exc, ScriptChangedError):
        return jsonify(
            {
                "error": f"生成这张图的脚本 {exc.script} 在本次会话开始后被改动过，"
                "当前渲染的仍是旧代码，写回已取消（原文件未做任何改动）。"
                "请重新渲染该面板确认效果后再写回。",
                "code": "script_changed",
                "script": exc.script,
            }
        ), 409
    if isinstance(exc, ReplayDivergenceError):
        return jsonify(
            {
                "error": "热编辑状态与全新重放不一致，写回已阻断，原文件未做任何改动。"
                f"分歧：{exc}。这属于引擎级问题，请把此信息报告给开发者。",
                "code": "replay_divergence",
                "diffs": exc.diffs,
            }
        ), 409
    if isinstance(exc, WriteBackFutureError):
        return jsonify(
            {
                "error": "这张图里有用更新版本做的修改，这一版写不回去，原文件没动。",
                "code": "write_back_future_props",
                "props": exc.props,
            }
        ), 409
    if isinstance(exc, WriteBackVerifyError):
        return jsonify(
            {
                "error": _write_back_warning_error(exc),
                "code": "write_back_warnings",
                "warnings": exc.warnings,
            }
        ), 409
    if isinstance(exc, WriteBackPersistError):
        return jsonify(
            {
                "error": f"写回前的准备失败：{exc.reason}。"
                "写回已取消，原文件未做任何改动。请检查文件是否可读、磁盘空间与目录权限后重试。",
                "code": "write_back_persist_failed",
                "params": {"reason": exc.reason},
            }
        ), 409
    if isinstance(exc, FileLockedError):
        # 可操作的错误：告诉用户是哪个文件、该去关掉谁；回滚结果一并报出来，
        # 免得用户以为「什么都没发生」或者反过来以为「已经写进去了」
        body = {
            "error": f"{exc}。请关闭正在打开它的程序（PDF 阅读器 / 看图工具）后重试。",
            "code": "file_locked",
            "file": exc.name,
            "updated": exc.updated,
            "rolled_back": exc.rolled_back,
            "rollback_failed": exc.rollback_failed,
        }
        if exc.kept_external:
            body["kept_external"] = exc.kept_external
        return jsonify(body), 409
    if isinstance(exc, WriteBackMultipagePdfError):
        return jsonify(
            {
                "error": str(exc),
                "code": "write_back_multipage_pdf",
                "params": {"file": exc.name},
            }
        ), 409
    if isinstance(exc, WriteBackForeignFileError):
        return jsonify(
            {
                "error": str(exc),
                "code": "write_back_foreign_file",
                "params": {"file": exc.name},
            }
        ), 409
    if isinstance(exc, WriteBackFormatError):
        return jsonify(
            {
                "error": str(exc),
                "code": "write_back_format_unsupported",
                "params": {"format": exc.format},
            }
        ), 400
    if isinstance(exc, engine_pool.WorkerError):
        # verify 段的一次性 worker 崩了 / 超时 / 缺依赖（SCI-04-B1）。commit 段
        # 不调 worker，所以走到这里原件必然零改动——按事务不变式回 409。
        # worker 自己的 code / traceback / module 原样带上：前端按 code 出文案，
        # `missing_dependency` 的恢复引导不能因为状态码变了就丢；`stage` 标明
        # 这是写回事务的 verify 段挂了，与 prepare 段那几个 409 区分开。
        return jsonify(_worker_error_payload(exc, stage="verify")), 409
    return None


# ---- 组图 ↔ 子图 override 同步 ----------------------------------------------
_SYNC_SKIP = {"position", "size_mm", "size_frac"}  # 版面几何不跨图搬
_SYNC_POINT = {"pos_frac", "loc_frac"}  # 点位经 axes 框换算后可搬
#: 图内副本（ADR 0207）的 gid：`axes_N.copy_xxxxxxxx` / `fig.copy_xxxxxxxx`（副本不跨图同步）
_SYNC_COPY_GID = re.compile(r"^(?:axes_\d+|fig)\.copy_[a-z0-9]{8}$")
#: `skipped[].skip_reason` 的稳定原因码：副本不跨图同步（版面几何类的没有原因码）
SYNC_SKIP_COPY = "copy_not_synced"


def _manifest_of(worker, stem: str) -> dict:
    if not worker.built:
        worker.ensure_built()
    return json.loads(
        Path(engine_figcapture.usable_preview_path(worker.out_dir, stem, ".json")).read_text(
            encoding="utf-8"
        )
    )


def _axes_info(man: dict) -> list[dict]:
    """按序号排列的 axes 概要：bbox + 文字签名 + 子元素数（用于组↔子对位）。"""
    info: dict[int, dict] = {}
    for el in man["elements"]:
        m = re.match(r"axes_(\d+)$", el["gid"])
        if m:
            info[int(m.group(1))] = {"bbox": el.get("bbox"), "texts": set(), "n": 0}
    for el in man["elements"]:
        m = re.match(r"axes_(\d+)\.", el["gid"])
        if not m or _SYNC_COPY_GID.match(el["gid"]):
            continue  # 图内副本不参与对位：它不跨图同步，也不该让这张图的元素数 / 文字签名变了样
        i = int(m.group(1))
        ax = info.setdefault(i, {"bbox": None, "texts": set(), "n": 0})
        ax["n"] += 1
        for f in el.get("editable", []):
            if f["prop"] == "text" and f.get("value"):
                ax["texts"].add(str(f["value"]))
    return [info[i] for i in sorted(info)]


def _best_offset(big: list, small: list) -> int:
    def score(a, b):
        return len(a["texts"] & b["texts"]) * 10 - abs(a["n"] - b["n"])

    best, best_s = 0, None
    for o in range(len(big) - len(small) + 1):
        s = sum(score(big[o + j], small[j]) for j in range(len(small)))
        if best_s is None or s > best_s:
            best, best_s = o, s
    return best


def _remap_point(pt, src_bbox, dst_bbox):
    """figure 分数点位：先转源 axes 相对坐标，再落到目标 axes 框。
    目标图边距不同可能越界——钳制进画布并标记，用户可再手动微调。"""
    sx, sy, sw, sh = src_bbox
    dx, dy, dw, dh = dst_bbox
    rx = (float(pt[0]) - sx) / sw if sw else 0.5
    ry = (float(pt[1]) - sy) / sh if sh else 0.5
    x, y = dx + rx * dw, dy + ry * dh
    clamped = not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0)
    return [min(max(x, 0.02), 0.98), min(max(y, 0.02), 0.98)], clamped


@app.post("/api/engine/sync_overrides")
def api_engine_sync_overrides():
    """把一张图的 overrides 映射到同脚本的另一张图（组图 ↔ 子图）。

    返回 mapped（gid 已换、点位已按 axes 框换算）+ skipped（版面几何）
    + unmatched（目标图没有对应元素）。不落任何状态，由前端决定怎么用。
    """
    body = request.get_json(force=True)
    selections = []
    for key, source in (("source_figure_origin", "from_id"), ("target_figure_origin", "to_id")):
        selections.append(
            _figure_origin_request({**body, "id": body.get(source), "figure_origin": body[key]})
            if key in body
            else None
        )
    source_origin, target_origin = selections
    patches = body.get("patches", [])
    if not isinstance(patches, list):
        return jsonify({"error": "patches 必须是列表", "code": "invalid_patches"}), 400
    if source_origin is None and target_origin is None:
        _refuse_artifact_policy(body.get("source_policy"), body.get("expected_source"))
        _refuse_adopted_source(body.get("from_id", ""), body.get("to_id", ""))
    admitted = []
    for source, origin in (("from_id", source_origin), ("to_id", target_origin)):
        if origin is not None:
            selection = _admit_figure_origin(body[source], origin)
            admitted.append(selection)
        else:
            _refuse_adopted_source(body.get(source, ""))
            admitted.append(None)
    src_path = safe_resolve(body.get("from_id", "")) if source_origin is None else None
    dst_path = safe_resolve(body.get("to_id", "")) if target_origin is None else None
    stem_s, info_s = (
        (admitted[0].stem, {"script": admitted[0].script, "entry": admitted[0].entry})
        if admitted[0] is not None
        else _disk_panel(src_path)
    )
    stem_d, info_d = (
        (admitted[1].stem, {"script": admitted[1].script, "entry": admitted[1].entry})
        if admitted[1] is not None
        else _disk_panel(dst_path)
    )
    if info_s is None or info_d is None or info_s["script"] != info_d["script"]:
        return jsonify(
            {"error": "两张图不属于同一个脚本，无法同步", "code": "sync_different_scripts"}
        ), 400
    try:
        if admitted[0] is None and admitted[1] is None:
            worker = _safe_worker(info_s["script"], info_s["entry"], stem_s)
            man_s = _manifest_of(worker, stem_s)
            man_d = _manifest_of(worker, stem_d)
        else:
            manifests = []
            for selection, stem, info, edits in (
                (admitted[0], stem_s, info_s, patches),
                (
                    admitted[1],
                    stem_d,
                    info_d,
                    body.get("target_patches", target_origin["patches"] if target_origin else []),
                ),
            ):
                if selection is not None:
                    if not isinstance(edits, list):
                        raise _FigureOriginError("Invalid target patches.", invalid=True)
                    manifests.append(selection.call("preview_png_snapshot", edits, 200)["manifest"])
                else:
                    worker = _safe_worker(info["script"], info["entry"], stem)
                    manifests.append(_manifest_of(worker, stem))
            man_s, man_d = manifests
            for selection in admitted:
                if selection is not None:
                    selection.check()
    except engine_pool.WorkerError as exc:
        return jsonify(_worker_error_payload(exc)), getattr(exc, "http_status", 500)

    ax_s, ax_d = _axes_info(man_s), _axes_info(man_d)
    if len(ax_s) >= len(ax_d):  # 组 → 子：源 axes 区间 [o, o+K) → 目标 0..K
        off = _best_offset(ax_s, ax_d)
        conv = lambda i: i - off if off <= i < off + len(ax_d) else None  # noqa: E731
        bbox_of = lambda i: (ax_s[i]["bbox"], ax_d[i - off]["bbox"])  # noqa: E731
    else:  # 子 → 组
        off = _best_offset(ax_d, ax_s)
        conv = lambda i: i + off if i < len(ax_s) else None  # noqa: E731
        bbox_of = lambda i: (ax_s[i]["bbox"], ax_d[i + off]["bbox"])  # noqa: E731

    dst_gids = {el["gid"] for el in man_d["elements"]}
    mapped, skipped, unmatched = [], [], []
    for p in patches:
        gid, prop = str(p["gid"]), str(p["prop"])
        if prop in _SYNC_SKIP:
            skipped.append(p)
            continue
        if prop == "copy_of" or _SYNC_COPY_GID.match(gid):
            # 图内副本（ADR 0207）及它 gid 上的全部修改：同步按位置映射，源在目标图上未必存在，不跨图同步
            skipped.append({**p, "skip_reason": SYNC_SKIP_COPY})
            continue
        # 不用 `(\..+)?$` 这类回溯正则（CodeQL py/polynomial-redos #50）：只匹配前缀数字，余下部分按字符串判
        m = re.match(r"axes_(\d+)", gid)
        rest = gid[m.end() :] if m else ""
        if not m or (rest and (len(rest) < 2 or rest[0] != ".")):
            skipped.append(p)  # figure / fig.texts 级不映射
            continue
        i = int(m.group(1))
        ni = conv(i)
        if ni is None:
            unmatched.append(p)
            continue
        ngid = f"axes_{ni}{rest}"
        if ngid not in dst_gids:
            unmatched.append(p)
            continue
        # 目标身份（ADR 0083）不跟过去：这里是**有意**按位置把编辑映射到另一张图的
        # 另一个对象上，带着源图对象的身份只会在目标图上被判成「对象已找不到」
        np_ = {k: v for k, v in p.items() if k != "identity"}
        np_["gid"] = ngid
        if prop in _SYNC_POINT:
            src_bb, dst_bb = bbox_of(i)
            if src_bb and dst_bb:
                np_["value"], was_clamped = _remap_point(p["value"], src_bb, dst_bb)
                if was_clamped:
                    np_["clamped"] = True  # 越界钳回画布，提示用户可能需微调
        mapped.append(np_)
    return jsonify(
        {
            "mapped": mapped,
            "skipped": skipped,
            "unmatched": unmatched,
            **({"source_figure_origin": source_origin} if source_origin is not None else {}),
            **({"target_figure_origin": target_origin} if target_origin is not None else {}),
        }
    )


@app.get("/api/engine/history")
def api_engine_history():
    """某张图的「更新原图」版本足迹（末位 = 当前基线）。"""
    _refuse_artifact_policy(request.args.get("source_policy"), request.args.get("expected_source"))
    _refuse_adopted_source(request.args.get("id", ""))
    worker, stem = _engine_worker(request.args.get("id", ""))
    versions = load_baked().get(stem, {}).get("versions") or []
    return jsonify(
        {
            "versions": [
                {"n": i, "ts": v.get("ts", ""), "count": len(v["patches"]), "patches": v["patches"]}
                for i, v in enumerate(versions)
            ]
        }
    )


@app.post("/api/engine/history")
def api_engine_origin_history():
    body = request.get_json(force=True)
    origin = _figure_origin_request(body)
    if origin is None:
        raise _FigureOriginError("A historical Figure input is required.", invalid=True)
    admitted = _admit_figure_origin(body["id"], origin)
    versions = load_baked().get(admitted.stem, {}).get("versions") or []
    admitted.check()
    return jsonify(
        versions=[
            {"n": i, "ts": v.get("ts", ""), "count": len(v["patches"]), "patches": v["patches"]}
            for i, v in enumerate(versions)
        ],
        figure_origin=origin,
    )


@app.get("/api/engine/history/preview")
def api_engine_history_preview():
    """历史版本缩略图：临时应用该版本 patches 渲染，不影响当前编辑状态。
    n=-1 表示脚本原始状态。"""
    _refuse_artifact_policy(request.args.get("source_policy"), request.args.get("expected_source"))
    _refuse_adopted_source(request.args.get("id", ""))
    worker, stem = _engine_worker(request.args.get("id", ""))
    n = int(request.args.get("n", -1))
    w = int(request.args.get("w", 400))
    versions = load_baked().get(stem, {}).get("versions") or []
    patches = [] if n < 0 or n >= len(versions) else versions[n]["patches"]
    try:
        path = worker.preview_png(stem, patches, w, tag=f"hist{n}")
    except engine_pool.WorkerError as exc:
        return jsonify(_worker_error_payload(exc)), 500
    resp = send_file(path, mimetype="image/png")
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.post("/api/engine/history/restore")
@_under_adoption_gate
def api_engine_history_restore():
    """一键恢复到某个历史版本：重放该版本的 patches 重出文件，
    并把它追加为最新版本（历史不回卷、只前进）。n=-1 恢复脚本原始。"""
    body = request.get_json(force=True)
    origin = _figure_origin_request(body)
    if origin is None:
        _refuse_artifact_policy(
            body.get("source_policy"), body.get("expected_source"), reason="writeback_not_supported"
        )
        _refuse_adopted_source(body.get("id", ""), reason="writeback_not_supported")
    if err := _write_back_forbidden():
        return err
    if engine_runtimeasset.is_runtime_id(str(body.get("id", ""))):
        # 版本恢复写的是磁盘原件——runtime 素材没有原件，同一条硬拒绝
        return jsonify(
            {
                "error": "运行时素材没有原始图文件，无法恢复写回",
                "code": "runtime_asset_has_no_original_artifact",
                "params": {"id": body.get("id", "")},
            }
        ), 400
    src = safe_resolve(body.get("id", ""))
    if fmt_err := _write_back_format_error(src):
        # 历史版本可能来自这张图还是 PDF / PNG 的时候；现在它是 JPEG / TIFF，恢复同样一个字节
        # 都写不进去——起 worker 之前拒，与 update_source 同一个 code（Codex #561）
        return _write_back_error_response(fmt_err)
    admitted = _admit_figure_origin(body["id"], origin) if origin is not None else None
    worker, stem = (
        (admitted.worker, admitted.stem)
        if admitted is not None
        else _engine_worker(body.get("id", ""))
    )
    n = int(body.get("n", -1))
    versions = load_baked().get(stem, {}).get("versions") or []
    patches = [] if n < 0 or n >= len(versions) else versions[n]["patches"]
    try:
        result = _write_source_files(
            src,
            patches,
            worker,
            expected_mtime=body.get("expected_mtime"),
            stem=stem,
            **({"figure_origin_session": admitted} if admitted is not None else {}),
        )
    except (
        SourceChangedError,
        ScriptChangedError,
        ReplayDivergenceError,
        WriteBackVerifyError,
        WriteBackFutureError,
        WriteBackPersistError,
        FileLockedError,
        WriteBackFormatError,
        engine_pool.WorkerError,
    ) as exc:
        return _write_back_error_response(exc)
    append_baked(stem, patches, files=result["file_identity"])
    return jsonify(
        _write_back_response(
            result,
            patches=patches,
            **({"figure_origin": admitted.origin} if admitted is not None else {}),
        )
    )


@app.get("/api/engine/svg")
def api_engine_svg():
    """当前 override 状态下的预览 SVG（元素带 gid）。"""
    _refuse_artifact_policy(request.args.get("source_policy"), request.args.get("expected_source"))
    _refuse_adopted_source(request.args.get("id", ""))
    rel_id = request.args.get("id", "")
    worker, stem = _engine_worker(rel_id)
    try:
        if not worker.built:
            worker, stem, _ = _engine_attempt(
                rel_id, worker, stem, lambda wk, st: wk.ensure_built()
            )
    except engine_pool.WorkerError as exc:
        return jsonify(_worker_error_payload(exc)), 500
    svg = worker.svg_path(stem)
    try:
        # 解出路径后立刻打开：句柄把这一代钉住，响应发多久都不会被发布后的清理抽掉文件（Codex #978）
        handle = open(svg, "rb")
    except OSError:
        abort(404)
    resp = send_file(handle, mimetype="image/svg+xml")
    resp.headers["Cache-Control"] = "no-store"
    return resp


# ------------------------- 编码 Agent 桥 -----------------------------------
#
# 端点一律按 **agent id** 收敛（`/api/ai/agents/<agent_id>/…`）：id 必须命中
# `engine/ai_agents.py` 的注册表，否则当场 400。加第三个 Agent 不需要新增
# 任何一条路由分支。全部端点照旧走 ADR 0008 的会话认证，没有旁路。
def _agent_error(exc: "engine_ai.AgentError"):
    """AgentError → 稳定 code 的 JSON。未知 id 是「请求畸形」，其余是状态冲突。"""
    status = (
        400
        if exc.code
        in (
            "ai_agent_unknown",
            "ai_agent_install_unsupported",
            "ai_agent_login_unsupported",
        )
        else 409
    )
    return jsonify({"error": str(exc), "code": exc.code, "params": exc.params}), status


@app.get("/api/ai/capabilities")
def api_ai_capabilities():
    """实测本机每个已注册编码 Agent（安装/版本/就绪/模型/推理强度）+ 第三方接口。"""
    refresh = request.args.get("refresh") in ("1", "true", "yes")
    # `taf_enabled`（TAF 实验开关）只在这一层并入：`engine_ai.capabilities` 的缓存内容不含它，开关随时可翻
    resp = jsonify(
        {
            **engine_ai.capabilities(refresh=refresh),
            "taf_enabled": engine_ai_figure_edit.enabled(),
            # 「从数据到图」v2 自己的开关（`ai.data_figure.enabled`，缺省跟随 `taf_enabled`；见 engine/ai_data_gate.py）
            "data_figure_enabled": engine_ai_data_gate.enabled(),
            # 「改图助手先出修改方案卡」的开关（ADR 0206 §一；默认开，`ai.change_plan.enabled = false` 才关）
            "change_plan_enabled": engine_changeplan.enabled(),
            # 「使用你的 AI 来修复」的 AI 环境修复任务能不能真的跑（ADR 0148 / 0149）：有内置执行器能直接用的 API 连接，
            # 或有可用的 Codex / Claude Code（经 MCP 修复模式，D3）时为 true；都没有则按钮照常出现，点击走「这个问题 AI 暂时还不会修」降级
            "ai_fix_available": engine_fixsession.available(),
            # 「转换时允许 AI 不受沙盒限制」：**只在 Windows 给这一键**（值 = 用户存的开关）；别的平台没有这一键 → 设置里不出现该行
            **(
                {"convert_unsandboxed_windows": engine_config.convert_unsandboxed_windows()}
                if _IS_WINDOWS
                else {}
            ),
        }
    )
    resp.headers["Cache-Control"] = "no-store"
    return resp


#: 「转换时允许 AI 不受沙盒限制」只在 Windows 存在；做成模块常量，测试不必改全局 `os.name`
_IS_WINDOWS = os.name == "nt"


def _fix_memory_entries() -> list[dict]:
    """诊断包用：本机记住的做法（读不了就空，不拖垮打包）。"""
    try:
        from .engine import fixmemory

        return fixmemory.entries()
    except Exception:  # noqa: BLE001
        return []


def _fix_memory_body():
    from .engine import fixmemory

    resp = jsonify({"enabled": fixmemory.enabled(), "entries": fixmemory.entries()})
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/api/ai/fix-memory")
def api_ai_fix_memory():
    """设置 → 改图助手 →「记住修好的做法」：本机记下的修法（ADR 0197 第 3 层·在线）。只读本机文件，不出网。"""
    return _fix_memory_body()


@app.put("/api/ai/fix-memory")
def api_ai_fix_memory_toggle():
    from .engine import fixmemory

    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get("enabled"), bool):
        abort(400)
    fixmemory.set_enabled(body["enabled"])
    return _fix_memory_body()


@app.delete("/api/ai/fix-memory")
def api_ai_fix_memory_clear():
    from .engine import fixmemory

    fixmemory.clear()
    return _fix_memory_body()


@app.delete("/api/ai/fix-memory/<entry_id>")
def api_ai_fix_memory_delete(entry_id: str):
    from .engine import fixmemory

    if not re.fullmatch(r"[0-9a-f]{12}", entry_id or ""):
        abort(400)
    fixmemory.delete(entry_id)
    return _fix_memory_body()


@app.put("/api/ai/convert-unsandboxed")
def api_ai_convert_unsandboxed():
    """Windows 设置里的开关「转换时允许 AI 不受沙盒限制」（默认关）。非 Windows 不接受：该设置在那里永远不生效，也不该被写出来。"""
    if not _IS_WINDOWS:
        return jsonify(
            {
                "error": "convert_unsandboxed_windows_only",
                "code": "convert_unsandboxed_windows_only",
            }
        ), 400
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get("enabled"), bool):
        abort(400)
    value = engine_config.set_convert_unsandboxed_windows(body["enabled"])
    resp = jsonify({"convert_unsandboxed_windows": value})
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.put("/api/ai/change-plan")
def api_ai_change_plan_switch():
    """设置里的开关「改图前先给我看修改方案」（`ai.change_plan.enabled`，默认开；ADR 0206）：关了 = 改图助手与一键排版回到旧行为。"""
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get("enabled"), bool):
        abort(400)
    value = engine_changeplan.set_enabled(body["enabled"])
    resp = jsonify({"change_plan_enabled": value})
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _fix_error(exc: "engine_fixsession.FixError"):
    return jsonify({"error": exc.code, "code": exc.code}), exc.status


def _fix_session_env(sess) -> dict:
    """修复会话上下文里能从准备会话拿到的环境事实：当前解释器所在的前缀（可能在主目录外，读取范围要带上它）；
    `change_python` 用缺省执行器（`executors._default_python_changer`，带会话取消信号）。"""
    out: dict = {}
    # The public environment payload deliberately omits absolute paths.
    py = getattr(sess.plan, "interpreter", None)
    if isinstance(py, str) and py:
        prefix = engine_convertdeps._prefix_of(py)
        if prefix.is_dir():
            out["env_prefixes"] = [prefix]
        # 当前在用的环境（含内置 runtime）要让 `list_environments` 列得出来，否则 AI 只能在外部 Python 里选，
        # 而应用验证只认会话选中的那一个（TVD-QMJV）
        source = (getattr(sess.plan, "environment", None) or {}).get("source")
        bundled = source == "bundled"
        out["current_environment"] = {
            "python": py,
            "source": source if isinstance(source, str) else "",
            "label": "Tavotto built-in Python" if bundled else prefix.name,
        }
    return out


def _fix_remap_notifier(ctx: "ProjectCtx"):
    """修复会话（工作线程，没有请求上下文）改了 / 回滚了数据改指表之后做的事：与 `POST /api/engine/input-remap` 同一串
    ——收掉这个项目的会话、取消在跑的试运行、经项目事件流告诉开着它的窗口（ADR 0106 §五）。"""

    def notify(state: dict, reason: str) -> None:
        root = str(ctx.path)
        with bound_project(ctx):
            _stop_remap_dependent_work(root)
            _publish_remap_changed(root, reason, state["generation"])

    return notify


def _fix_application_verification(ctx: "ProjectCtx", box: dict, *, desktop: bool) -> dict:
    """Bind repair verification to the same preparation session and run action API.

    These callbacks run off the request thread. The original desktop identity is
    captured by the endpoint; a model cannot manufacture it or select another
    project/session. Recheck is read-only, never an automatic run-intent advance.
    """
    from .engine import fixverification

    # `box["sess"]` 是这次修复验证所用的准备会话；`set_run_arguments` 会把它换成带新参数的那一条（T03 运行配置）

    def current():
        if PROJECTS.get(ctx.id) is not ctx:
            raise engine_prepsession.SessionError(
                "fix_project_closed", "The project was closed or reopened", 409
            )
        found = engine_prepsession.SESSIONS.session(box["sess"].session_id, ctx.id)
        if found is not box["sess"]:
            raise engine_prepsession.SessionError(
                "fix_session_changed", "Repair session changed", 409
            )
        return found

    def check():
        with bound_project(ctx):
            current()
            checked, _ = engine_prepsession.SESSIONS.check(
                project_id=ctx.id,
                project_root=str(ctx.path),
                target=box["sess"].target,
                force=True,
            )
            if checked is not box["sess"]:
                raise engine_prepsession.SessionError(
                    "fix_session_changed", "Repair session changed", 409
                )
            return _session_report(ctx, box["sess"])

    def claim(action_id, revision):
        with bound_project(ctx):
            current()
            _, claimed, kind = engine_prepsession.SESSIONS.act(
                box["sess"].session_id,
                ctx.id,
                action_id,
                revision,
                launch=lambda plan, on_done: _launch_session_attempt(ctx, plan, on_done),
                finalize=lambda plan, result: _finalize_script_attempt(ctx, plan, result),
                desktop_initiated=desktop,
            )
            return claimed and kind == engine_prepsession.ACTION_RUN

    def owned(action_id):
        current()
        if not box["sess"].attempts or box["sess"].attempts[-1].action_id != action_id:
            raise engine_prepsession.SessionError(
                "fix_run_superseded", "Another run replaced this repair's run", 409
            )

    def read(action_id):
        with bound_project(ctx), box["sess"].lock:
            owned(action_id)
            return _session_report(ctx, box["sess"])

    def stop(action_id):
        with bound_project(ctx), box["sess"].lock:
            owned(action_id)
            report = _session_report(ctx, box["sess"])
            action = next(
                (a for a in report["actions"] if a["kind"] == engine_prepsession.ACTION_CANCEL),
                None,
            )
            if action is not None:
                engine_prepsession.SESSIONS.act(
                    box["sess"].session_id,
                    ctx.id,
                    action["id"],
                    report["config_revision"],
                    launch=lambda plan, on_done: _launch_session_attempt(ctx, plan, on_done),
                    finalize=lambda plan, result: _finalize_script_attempt(ctx, plan, result),
                    desktop_initiated=desktop,
                )

    def run(python, timeout, cancel, approve):
        with bound_project(ctx):
            try:
                return fixverification.run_preparation(
                    python=python,
                    timeout=timeout,
                    cancel=cancel,
                    approve=approve,
                    check=check,
                    selected_python=lambda: box["sess"].plan.interpreter,
                    claim=claim,
                    read=read,
                    stop=stop,
                )
            except engine_prepsession.SessionError as exc:
                return {"code": exc.code}

    def cwd_changed():
        with bound_project(ctx):
            engine_pool.shutdown_all(str(ctx.path))

    def registry_changed(_script):
        # `fix_entry` 已把登记的入口写进注册表：重载 + 作废旧入口的 worker（唯一刷新入口）
        with bound_project(ctx):
            try:
                refresh_project(ctx, reason="registry", allow_static_merge=False)
            except engine_refresh.RefreshError:
                pass

    def run_arguments_changed(tokens):
        # 同一个脚本目标，换成带这组参数的运行配置（空 = 不带参数）；拿（或建）那条准备会话，之后的验证都在它上面
        with bound_project(ctx):
            old = current()
            if old.target.get("run") is not None and old.target["run"].sensitive:
                # 双保险：工具层已拒绝；这里绝不把敏感配置换成一份非敏感的（会把留下的秘密写进磁盘）
                raise engine_prepsession.SessionError(
                    "run_arguments_sensitive",
                    "Sensitive run arguments are not changed by repair",
                    409,
                )
            script = old.target.get("script")
            run = engine_runconfig.selection_for(ctx.path, script, list(tokens) or None)
            target = {k: v for k, v in old.target.items() if k != "run"}
            if run is not None:
                target["run"] = run
            new, _ = engine_prepsession.SESSIONS.check(
                project_id=ctx.id, project_root=str(ctx.path), target=target, force=True
            )
            box["sess"] = new

    return {
        "application_runner": run,
        "on_run_arguments_changed": run_arguments_changed,
        # 敏感参数（用户标的）：值不交给修复会话（不进上下文、快照），AI 也不许改
        "run_arguments": tuple(box["sess"].target["run"].argv)
        if box["sess"].target.get("run") is not None and not box["sess"].target["run"].sensitive
        else None,
        "run_arguments_sensitive": bool(
            box["sess"].target.get("run") is not None and box["sess"].target["run"].sensitive
        ),
        "application_check": check,
        "on_workdir_changed": cwd_changed,
        # 「跳过这个文件夹」的名单变了（`ignore_import_folder` / 回滚）：同样要收掉这个项目的会话（ADR 0154）
        "on_ignored_paths_changed": cwd_changed,
        # 项目的运行环境变量变了（`set_run_environment` / 回滚）：环境是 spawn 时叠的，同样要收掉这个项目的会话（ADR 0221 修订 §九-2）
        "on_run_environment_changed": cwd_changed,
        "on_registry_changed": registry_changed,
    }


@app.post("/api/ai/fix")
def api_ai_fix():
    """「使用你的 AI 来修复」（智能修复主线，ADR 0148 / 0149）。body：`{session_id, script, locale?}`（准备会话 id、脚本项目相对路径、
    界面语言——AI 写给用户的那几句话用它，认不出就不指定）。

    起一个修复会话（`engine/fixsession`）：`200 {ok: true, fix_id}`；有 API 连接走内置循环，否则有可用的 Codex / Claude Code
    就起那个 CLI（经 MCP 修复模式回调本会话，D3）；两者都没有 ->
    `200 {ok: false, reason: "ai_fix_unavailable"}`（前端落成「这个问题 AI 暂时还不会修」）；已有别的修复在跑 ->
    `{ok: false, reason: "ai_fix_busy"}`。会话认证照常（ADR 0008），畸形请求体 400。"""
    body = request.get_json(silent=True)
    if (
        not isinstance(body, dict)
        or not isinstance(body.get("session_id"), str)
        or not isinstance(body.get("script"), str)
    ):
        abort(400)
    conn = engine_fixsession.connection()
    cli_agent = engine_fixsession.cli_agent() if conn is None else None
    if conn is None and cli_agent is None:
        return jsonify({"ok": False, "reason": "ai_fix_unavailable"})
    ctx = current_ctx()
    try:
        sess = engine_prepsession.SESSIONS.session(body["session_id"], ctx.id)
    except engine_prepsession.SessionError as exc:
        return _session_error(exc)
    # 脚本只认准备会话里记的那一个：请求里的 script 必须与之一致；解析后的真实路径还要在项目内
    # （绝对路径、`..`、符号链接逃逸都拒——try_run 会复制并执行它）
    target = getattr(sess, "target", None) or {}
    script = target.get("script") if target.get("kind") == "script" else None
    if not isinstance(script, str) or not script or body["script"] != script:
        return _fix_error(engine_fixsession.FixError("fix_script_mismatch", 400))
    root_real = os.path.realpath(ctx.path)
    cand = os.path.realpath(os.path.join(ctx.path, script))
    if os.path.isabs(script) or os.path.commonpath([root_real, cand]) != root_real:
        return _fix_error(engine_fixsession.FixError("fix_script_outside_project", 400))
    script_path = Path(cand) if os.path.isfile(cand) else None
    fix_box = {"sess": sess}
    if conn is not None:
        model, redactor = engine_fixsession.build_model(conn)
        cli = None
    else:
        # CLI 连接（D3）：MCP 子进程回调的是本进程这个端口（回环；会话认证的 Host 校验只认 127.0.0.1:<port>）
        model, redactor = None, engine_fixsession.NO_REDACTION
        cli = engine_fixsession.cli_launcher(
            cli_agent,
            callback_url=f"http://127.0.0.1:{request.environ.get('SERVER_PORT') or '5089'}",
            project_root=ctx.path,
        )
    try:
        fx = engine_fixsession.SESSIONS.start(
            scope=ctx.id,
            prep_session_id=body["session_id"],
            script=script,
            project_root=ctx.path,
            model=model,
            cli=cli,
            endpoint=(conn["provider_id"], conn["model"], conn["base_url"])
            if conn is not None
            else None,
            report=lambda: _session_report(ctx, fix_box["sess"]),
            redactor=redactor,
            audit=engine_fixsession.AuditLog(),
            script_path=script_path,
            locale=body.get("locale"),
            ctx_kwargs={
                **_fix_session_env(sess),
                **_fix_application_verification(ctx, fix_box, desktop=_desktop_initiated()),
                "on_input_remap_changed": _fix_remap_notifier(ctx),
            },
        )
    except engine_fixsession.FixError as exc:
        if exc.code == "fix_busy":
            return jsonify({"ok": False, "reason": "ai_fix_busy"})
        return _fix_error(exc)
    return jsonify({"ok": True, "fix_id": fx.id})


@app.get("/api/ai/fix/<fix_id>")
def api_ai_fix_state(fix_id):
    """修复会话此刻的样子：`{fix_id, state: running|waiting|finished, card, outcome, summary, reason, steps, seq}`。
    SSE `ai.fix` 只是「重读」提示（不带内容），状态以这里为准。"""
    try:
        resp = jsonify(engine_fixsession.SESSIONS.get(fix_id, current_ctx().id))
    except engine_fixsession.FixError as exc:
        return _fix_error(exc)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.post("/api/ai/fix/<fix_id>/answer")
def api_ai_fix_answer(fix_id):
    """回答当前卡片：`{card_id, answer, text?}`。`answer` 按卡种类校验（approve: yes|no；choice: 选项 id|other|skip；
    pick: skip 或所选路径；send: sent|no）；卡片已过期 409，畸形回答 400。"""
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        abort(400)
    try:
        out = engine_fixsession.SESSIONS.answer(
            fix_id, current_ctx().id, body.get("card_id"), body.get("answer"), body.get("text")
        )
    except engine_fixsession.FixError as exc:
        return _fix_error(exc)
    return jsonify(out)


@app.post("/api/ai/fix/<fix_id>/cancel")
def api_ai_fix_cancel(fix_id):
    try:
        out = engine_fixsession.SESSIONS.cancel(fix_id, current_ctx().id)
    except engine_fixsession.FixError as exc:
        return _fix_error(exc)
    return jsonify(out)


# ---- MCP 修复模式的回调（D3，ADR 0149）：Codex / Claude Code 拉起的 `tavotto fix-mcp` 子进程打回来的两个端点 ----
# 认证：scoped token（`X-Tavotto-Fix-Token`，只对这两个路径、只对对应的修复会话有效，会话结束 / 取消即失效），见 security.py。
# 工具在本进程里 `run_tool`，卡片 / 快照 / 审计与内置循环是同一份；这里不做第二套档位或同意。
@app.get("/api/ai/fix/<fix_id>/tools")
def api_ai_fix_tools(fix_id):
    token = request.headers.get(security.FIX_TOKEN_HEADER)
    try:
        return jsonify({"tools": engine_fixsession.SESSIONS.tool_list(fix_id, token)})
    except engine_fixsession.FixError as exc:
        return _fix_error(exc)


@app.post("/api/ai/fix/<fix_id>/tool")
def api_ai_fix_tool(fix_id):
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get("name"), str):
        abort(400)
    token = request.headers.get(security.FIX_TOKEN_HEADER)
    try:
        out = engine_fixsession.SESSIONS.call_tool(
            fix_id, token, body["name"], body.get("arguments", {})
        )
    except engine_fixsession.FixError as exc:
        return _fix_error(exc)
    resp = jsonify(out)
    resp.headers["Cache-Control"] = "no-store"
    return resp


# ---- 转换会话的「代写目标文件」回调（TVD-BCZ0 方案 A，`engine/convertwrite.py`）----
# Codex 拉起的 `tavotto fix-mcp --convert-id` 子进程打回来的一个端点。认证：scoped token（`X-Tavotto-Convert-Token`，
# 只对该转换会话的这个路径有效，会话结束即失效），见 security.py。路径不由请求给：写的永远是该会话候选里 Tavotto 决定的那一个目标文件。
@app.post("/api/ai/convert/<sid>/target")
def api_ai_convert_target(sid):
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        abort(400)
    try:
        out = engine_convertwrite.write(
            sid, request.headers.get(security.CONVERT_TOKEN_HEADER), body.get("content")
        )
    except engine_convertwrite.Forbidden:
        return jsonify({"error": "convert_tool_forbidden", "code": "convert_tool_forbidden"}), 403
    resp = jsonify(out)
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _publish_fix_hint(scope: str, fix_id: str) -> None:
    sse_publish("ai.fix", {"pj": scope, "fix_id": fix_id})


engine_fixsession.SESSIONS.notifier = _publish_fix_hint


@app.patch("/api/ai/agents/<agent_id>")
def api_ai_agent_settings(agent_id):
    """通用 Agent 设置：`enabled` 与 `path_override`（两个字段都可选）。

    `path_override` 为空 = 显式恢复自动检测；非空值要过与自动探测同一套
    验证，验不过就报错、**不覆盖用户原来有效的设置**。
    """
    # 畸形请求体按「一个字段都没给」处理：返回当前能力，不新造一个通用错误码
    body = request.get_json(force=True, silent=True)
    body = body if isinstance(body, dict) else {}
    try:
        caps = engine_ai.capabilities()
        if "path_override" in body:
            value = body["path_override"]
            caps = engine_ai.set_agent_path_override(
                agent_id, None if value is None else str(value)
            )
        if "enabled" in body:
            caps = engine_ai.set_agent_enabled(agent_id, bool(body["enabled"]))
    except engine_ai.AgentError as exc:
        return _agent_error(exc)
    return jsonify(caps)


@app.post("/api/ai/agents/<agent_id>/install")
def api_ai_agent_install(agent_id):
    """一键 `npm install -g <适配器写死的包名>`（后台线程）。

    包名**只从注册表取**，请求体里没有、也不接受任何包名字段。
    """
    try:
        return jsonify(engine_ai.start_install(agent_id))
    except engine_ai.AgentError as exc:
        return _agent_error(exc)


@app.post("/api/ai/agents/<agent_id>/update")
def api_ai_agent_update(agent_id):
    """「更新 Codex」：CLI 比它的模型清单旧时，改用本机更新的那份或应用内装一份（`ai_bridge.start_cli_update`）。

    请求体里不接受任何路径或包名：做什么由后端按 capabilities 的 `cli_update` 同一份判据现算。
    """
    try:
        return jsonify(engine_ai.start_cli_update(agent_id))
    except engine_ai.AgentError as exc:
        return _agent_error(exc)


@app.get("/api/ai/agents/<agent_id>/install")
def api_ai_agent_install_status(agent_id):
    try:
        engine_ai.require_agent(agent_id)
    except engine_ai.AgentError as exc:
        return _agent_error(exc)
    resp = jsonify(engine_ai.install_status(agent_id))
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.post("/api/ai/agents/<agent_id>/login")
def api_ai_agent_login(agent_id):
    """启动该 Agent 的**官方登录命令**（codex 后台 / claude 在系统终端里）。

    命令只来自适配器写死的 `login_spec()`，请求体里没有、也不接受任何命令字段；
    Tavotto 不读、不存任何登录凭据，完成与否仍只看就绪检查。
    """
    try:
        return jsonify(engine_ai.start_login(agent_id))
    except engine_ai.AgentError as exc:
        return _agent_error(exc)


@app.get("/api/ai/agents/<agent_id>/login")
def api_ai_agent_login_status(agent_id):
    try:
        resp = jsonify(engine_ai.login_status(agent_id))
    except engine_ai.AgentError as exc:
        return _agent_error(exc)
    resp.headers["Cache-Control"] = "no-store"
    return resp


# ------------------------- 渲染环境（缺 matplotlib 时的自助安装）--------------
@app.get("/api/engine/environment")
def api_engine_environment():
    """渲染环境现状；ok=False 且 can_install=True 时前端给「自动安装」按钮。

    `?probe=1` 会**真去 import** 一遍内置科学栈并报各自版本（最长几十秒）。
    平时不做：普通刷新不该为了贴个版本号卡住界面；排障与冒烟才用得上。
    """
    st = engine_bootstrap.status()
    probe = request.args.get("probe")
    if probe:
        # `?probe=1` 用 manifest 里声明的那批；`?probe=numpy,scipy` 指定要问哪些
        # （用户自己的环境没有 manifest，只能由调用方点名）
        names = (
            [n.strip() for n in probe.split(",") if n.strip()]
            if probe not in ("1", "true", "yes")
            else None
        )
        py = st.get("python")
        try:
            st["imports"] = (
                engine_runtime.probe_packages(
                    py, names, bundled=bool(st.get("bundled")), env_for=engine_launcher.activate_env
                )
                if py
                else {}
            )
        except engine_runtime.ActivationUnavailable as exc:  # 含 `launcher.LauncherUnavailable`
            # Conda 激活取环境失败：瞬时，不是“包都 import 不到”——不给 `imports`，给稳定码
            st["imports_error"] = {"code": exc.code, "detail": str(exc)[:400]}
    st["project"] = _project_environment_state()
    resp = jsonify(st)
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _project_environment_state() -> dict:
    """当前项目的渲染环境（ADR 0018）——**不做任何体检**。

    界面刷新不该为了贴个版本号去起一个 Python（体检最长 60s）。这里只把
    已经记住的决策原样交出去；真要现场核实走 `?probe=1` 那条路。

    `source` 用 `pool` 的那套字符串（`project_venv` / `bundled` / …），
    前端据此显示「项目 .venv · Python 3.12」而不是含糊的一句「Python」——
    同一条路径，「内置」和「你自己的 conda」在排障时含义天差地别。
    """
    try:
        root = str(require_project())
    except NoProjectError:
        return {"open": False}
    state = engine_projectenv.state(root)
    try:
        # **只读线索，不起解释器**（T05，ADR 0114 §三）：项目记住的解释器只 stat（路径在不在、环境代变没变），
        # 不 `import matplotlib` 复检——打开项目就调的状态读取不该为它背一次子进程。能不能用是真正解析 / 明确
        # 核验（`?probe=1` / 检查动作）的事。用户挑的那条不在 / 被重建 → 如实带出 code，不降级。
        got = engine_pool.peek_project_resolution(root)
        python, source = got if got is not None else engine_pool.select_worker_python()
        resolution_error = None
    except engine_pool.WorkerError as exc:
        python, source = "", ""
        resolution_error = {"code": exc.code, "message": str(exc)}
        explicit = getattr(exc, "explicit", None)
        if isinstance(explicit, dict):
            resolution_error["explicit"] = {
                k: v for k, v in explicit.items() if k in ("source", "reason", "trigger")
            }
    out = {
        "open": True,
        "source": source,
        "resolution_error": resolution_error,
        "source_label": engine_pool.SOURCE_LABELS.get(source, source),
        "python": _project_relative(python) or python,
        "automatic": state.get("automatic", False),
        "trigger": state.get("trigger", ""),
        "module": state.get("module", ""),
        # 授权来源（confirmed / legacy_auto / none）与环境建议（纯读线索，每个候选 `unchecked` 直到被明确检查）
        "consent": state.get("consent", "none"),
        "recommendation": engine_envadvice.recommend(root),
        "can_use_project_venv": [_project_relative(v) for v in engine_projectenv.discover(root)],
        # Tavotto 替这个项目建过的隔离环境（ADR 0019）。**不做任何体检**，
        # 只把 `environment.json` 里记的事实交出去：界面据此显示「Tavotto
        # 环境 · 装了什么」与「重建」入口。
        "managed": engine_managedenv.state(root),
        # safe worker 的工作目录模式（ADR 0047）：沙盒（默认）/ 脚本目录
        "workdir": engine_workdir.state(root),
        # 数据找不到时用户指认过的只读改指表（ADR 0106）：设置里列出、可删
        "input_remap": engine_inputremap.state(root),
    }
    return out


@app.patch("/api/engine/workdir")
def api_engine_workdir_set():
    """设定**当前项目**的 safe worker 工作目录模式（ADR 0047）。

    `mode` 只认 `sandbox` / `project`。改了就把这个项目的会话全部关掉：
    cwd 是 spawn 时定下的，活着的会话还端着旧目录。**不是 native**：进程仍
    是 Tavotto 自己起的 safe worker，守卫与 savefig 捕获一字不动；变的只有
    「脚本用相对路径写的中间文件落在哪」——确认文案在前端，机制在这里，
    两边逐条一致。
    """
    root = str(require_project())
    body = request.get_json(force=True) or {}
    mode = str(body.get("mode") or "").strip()
    if mode not in engine_workdir.MODES:
        return jsonify(
            {
                "error": f"不认识的工作目录模式: {mode!r}",
                "code": engine_workdir.ERROR_MODE_INVALID,
                "params": {"mode": mode},
            }
        ), 400
    before = engine_workdir.mode_for(root)
    state = engine_workdir.set_mode(root, mode)
    if state["mode"] != before:
        engine_pool.shutdown_all(root)
        LOG.info(
            "项目工作目录模式: %s → %s（%s）",
            engine_logsafe.known(before, engine_workdir.MODES),
            engine_logsafe.known(state["mode"], engine_workdir.MODES),
            root,
        )
    return jsonify({"ok": True, "workdir": state, "project": _project_environment_state()})


#: 修复接口的 HTTP 状态：用户的选择类结局（取消 / 没拿到提权）与进行中是 409，令牌失效 410，被拒的目标 403，非 Windows 400
_FOLDER_REPAIR_STATUS = {
    engine_folderrepair.ERROR_UNSUPPORTED: 400,
    engine_folderrepair.ERROR_TOKEN_INVALID: 410,
    engine_folderrepair.ERROR_TARGET_REJECTED: 403,
    engine_folderrepair.ERROR_NOT_CONFIRMED: 403,
    engine_folderrepair.ERROR_IN_PROGRESS: 409,
    engine_folderrepair.ERROR_CANCELLED: 409,
    engine_folderrepair.ERROR_NOT_ELEVATED: 409,
    engine_folderrepair.ERROR_FAILED: 500,
    engine_folderrepair.ERROR_HAS_LINKS: 409,
    engine_folderrepair.ERROR_TOO_LARGE: 409,
}


@app.post("/api/engine/folder-repair")
def api_engine_folder_repair():
    """「修复权限」（ADR 0153 修订 2026-10-30）：只收失败卡上的不透明令牌，不收路径。

    要「用户在页面上点了」（`_page_authenticated`，fail closed：MCP / CLI 的本机凭据头不算）；令牌绑定项目与目录、
    一次性、会过期；路径在动手前由 `folderrepair.validate_target` 再验一遍；提权一次、只改这一个目录。
    成功 `{ok: true, repaired}`，调用方随后重跑脚本；失败的 code 与文案见 `folderrepair.ERROR_CODES`。"""
    root = str(require_project())
    body = request.get_json(silent=True) or {}
    token = body.get("token") if isinstance(body, dict) else None
    try:
        if not _page_authenticated():
            raise engine_folderrepair.RepairError(engine_folderrepair.ERROR_NOT_CONFIRMED)
        result = engine_folderrepair.run_repair(token, root)
    except engine_folderrepair.RepairError as exc:
        # 日志只有闭集的原因码，没有路径与令牌
        LOG.info(
            "修复权限未完成: %s %s",
            engine_logsafe.known(exc.code, engine_folderrepair.ERROR_CODES),
            engine_logsafe.known(exc.reason, engine_folderrepair.REASONS),
        )
        return jsonify(
            {"error": f"修复权限未完成: {exc.code}", "code": exc.code, "params": {}}
        ), _FOLDER_REPAIR_STATUS.get(exc.code, 500)
    return jsonify({"ok": True, **result})


#: 「跳过这个文件夹」接口的 HTTP 状态：令牌失效 410，被拒的目标 403
_PATH_IGNORE_STATUS = {
    engine_pathignore.ERROR_TOKEN_INVALID: 410,
    engine_pathignore.ERROR_REJECTED: 403,
}


@app.post("/api/engine/path-ignore")
def api_engine_path_ignore():
    """「跳过这个文件夹」（ADR 0154）：只收失败卡上的不透明令牌，不收路径。

    要「用户在页面上点了」（`_page_authenticated`，fail closed：MCP / CLI 的本机凭据头不算）；令牌绑项目、
    一次性、会过期。成功 `{ok: true, path_ignore: {paths}}`，调用方随后重跑脚本。"""
    root = str(require_project())
    body = request.get_json(silent=True) or {}
    token = body.get("token") if isinstance(body, dict) else None
    try:
        if not _page_authenticated():
            raise engine_pathignore.IgnoreError(engine_pathignore.ERROR_REJECTED)
        path = engine_pathignore.path_of_token(token, root)
        state = engine_pathignore.remember(
            root, path, on_changed=lambda: engine_pool.shutdown_all(root)
        )
        engine_pathignore.consume_token(token)
    except engine_pathignore.IgnoreError as exc:
        return jsonify(
            {"error": f"跳过文件夹未完成: {exc.code}", "code": exc.code, "params": {}}
        ), _PATH_IGNORE_STATUS.get(exc.code, 500)
    return jsonify({"ok": True, "path_ignore": state})


def _input_remap_error(exc):
    return jsonify({"error": str(exc), "code": exc.code, "params": dict(exc.params)}), 400


@app.get("/api/engine/input-remap")
def api_engine_input_remap_get():
    """当前项目的只读改指表（ADR 0106）。"""
    root = str(require_project())
    return jsonify({"ok": True, "input_remap": engine_inputremap.state(root)})


@app.route("/api/engine/input-declarations", methods=["GET", "POST", "DELETE"])
def api_engine_input_declarations():
    """Select explicitly approved inputs; this endpoint never executes a script."""
    from .engine import declaredinputs

    ctx = current_ctx()
    try:
        if request.method == "GET":
            state = declaredinputs.state(
                ctx.path,
                **(
                    {"include_selection_revisions": True}
                    if request.args.get("include_selection_revisions") == "1"
                    else {}
                ),
            )
        else:
            body = request.get_json(silent=True)
            required = {"script", "cwd_mode", "expected_revision"}
            optional = {"run_config"} | (
                {"files", "remaps", "expected_remap_generation"}
                if request.method == "POST"
                else set()
            )
            if (
                not isinstance(body, dict)
                or not required <= set(body)
                or set(body) - required - optional
                or (request.method == "POST" and "files" not in body)
                or not isinstance(body["script"], str)
            ):
                raise declaredinputs.DeclaredInputsError("Invalid input declaration request")
            script = body["script"]
            if request.method == "POST":
                script, rejected = _resolve_project_script(ctx, script)
                if rejected is not None:
                    return rejected
            common = {
                "script": script,
                "cwd_mode": body["cwd_mode"],
                "run_config": body.get("run_config"),
                "expected_revision": body["expected_revision"],
            }
            if request.method == "POST":
                state = declaredinputs.declare(
                    ctx.path,
                    files=body["files"],
                    remaps=body.get("remaps", []),
                    **common,
                    **(
                        {"expected_remap_generation": body["expected_remap_generation"]}
                        if "expected_remap_generation" in body
                        else {}
                    ),
                )
            else:
                state = declaredinputs.remove(ctx.path, **common)
        payload = {"ok": True, "input_declarations": state}
        if request.method == "GET" and "project_file" in request.args:
            payload["project_file"] = declaredinputs.resolve_project_file(
                ctx.path, request.args["project_file"]
            )
        return jsonify(payload)
    except declaredinputs.DeclaredInputsConflict:
        return jsonify(
            {
                "error": "输入声明已更新，请重新读取后再保存",
                "code": "input_declaration_conflict",
                "params": {},
            }
        ), 409
    except declaredinputs.DeclaredInputsUnavailable:
        return jsonify(
            {
                "error": "暂时无法读取或保存输入声明",
                "code": "input_declaration_unavailable",
                "params": {},
            }
        ), 503
    except declaredinputs.DeclaredInputsError:
        return jsonify(
            {"error": "输入声明或批准资源不可用", "code": "input_declaration_invalid", "params": {}}
        ), 400
    except OSError:
        return jsonify(
            {
                "error": "暂时无法读取或保存输入声明",
                "code": "input_declaration_unavailable",
                "params": {},
            }
        ), 503


@app.get("/api/engine/script-arguments")
def api_engine_script_arguments():
    """脚本参数的静态 schema（T07，`engine/scriptargs.py`）：只读源码，不执行、不 import、不调 `--help`。

    给「运行参数」编辑器的表单视图用；它是建议，token 列表仍是权威。脚本路径与试运行同一道越权检查。"""
    ctx = current_ctx()
    script, rejected = _resolve_project_script(ctx, str(request.args.get("script") or "").strip())
    if rejected is not None:
        return rejected
    # 负数 token 的文法随 worker 的 Python 版本变（3.14 起更宽）：带上项目记住的版本（只读、不体检；没有就不带，
    # 前端取较窄的旧规则）
    version = str(engine_projectenv.state(str(ctx.path)).get("python_version") or "") or None
    schema = {**engine_scriptargs.analyze_file(ctx.path / script), "python_version": version}
    return jsonify({"ok": True, "script": script, "arguments": schema})


#: 渲染失败里「会话按此刻的表 build 完了、只是图名对不上 / 一张没有」的码：据此重新登记
_RESYNC_RENDER_CODES = (
    "unknown_stem",
    engine_pool.NO_FIGURES_CODE,
    engine_pool.NO_FIGURES_SILENT_CODE,
)


def _resync_registration(ctx, worker) -> bool:
    """试运行登记的 stems 是在另一张改指表下得出的（ADR 0106 §五，`inputremap.registration_stale`）：按这个
    会话**刚刚按新表 build 出来**的真实产出重新登记——不多跑一次脚本。改之前图名是 `group_A`、按新数据只有
    `group_B` 的话，旧名留在注册表里，自动重渲染就一直 `unknown_stem`（Codex 评 #716 P1）。

    一张没出也是权威结果（build 跑完、描述符是空表）：摘掉这个脚本的全部旧 stems，素材库不再挂着必然
    `no_figures_captured` 的条目（Codex 评 #716 P2）；没 build / build 失败的不算。落地在改指表的锁里核对
    这个会话的代次；不是按此刻的表 build 的不动。回有没有改。"""
    if getattr(worker, "artifact_source", None) is not None:
        return False  # A selected source is a subset, not whole-script discovery.
    script = getattr(worker, "script_name", "") or ""
    root = getattr(worker, "figures_dir", None)
    registry = getattr(ctx, "registry", None)
    # 只对账**已登记**的脚本：没登记过的不在这里替它登记（那是试运行 / 发现的事）
    if not script or not root or registry is None or script not in registry.all_scripts():
        return False
    # 带运行配置的会话只是这个脚本的**另一份配置**：对账与登记都按这一份来（与 `probe.register_probed`
    # 同一判据），不许把同脚本别的 argv 变体登记的图名换掉、也不许把它们一并标成已对账（Codex 评 #812 P2）
    run = getattr(worker, "run", None)
    variant = str(getattr(run, "config_id", "") or "") if run is not None else ""
    if not engine_inputremap.registration_stale(root, script, variant):
        return False
    stems = sorted(
        {
            str(d["stem"])
            for d in (getattr(worker, "last_build_descriptors", None) or [])
            if isinstance(d, dict) and d.get("stem")
        }
    )
    if not stems and not (
        getattr(worker, "built", False)
        and not getattr(worker, "build_failed", False)
        and isinstance(getattr(worker, "last_build_descriptors", None), list)
    ):
        # 一张没有、但也不是一次跑完的 build（没 build / build 失败）：说明不了什么，不动
        return False
    try:
        with engine_inputremap.landing(root, getattr(worker, "remap_generation", None)):
            # cost 给空串：`register` 保留磁盘上原来那个值
            engine_discover.register(
                root,
                script,
                stems,
                entry=worker.entry,
                cost="",
                append=bool(variant),
                artifacts=engine_probe.descriptor_artifacts(
                    getattr(worker, "last_build_descriptors", None)
                ),
            )
            engine_inputremap.record_registration(root, script, variant)
    except engine_inputremap.RemapChanged:
        return False
    LOG.info("改指表变了，按这次 build 的产出重新登记: %s → %s", script, stems)
    refresh_project(ctx, reason="probe", allow_static_merge=False)
    return True


def _publish_remap_changed(root: str, reason: str, generation: int) -> None:
    """改指表换代了：经项目事件流告诉**所有**开着这个项目的窗口，带上这次的代次——它们据此作废按旧表画的
    渲染 / 素材判定 / 试运行结果（ADR 0106 §五，Codex 评 #716 P1）。发起的窗口收到接口响应时已按同一代作废过，
    前端按代次去重。"""
    sse_publish(
        "input_remap_changed",
        {
            "pj": current_ctx().id,
            "generation": generation,
            "reason": reason,
        },
    )


def _stop_remap_dependent_work(root: str) -> None:
    """改指表刚换代：收掉这个项目的会话，并**取消**在跑的试运行（置标志 + 硬杀）。取消只是尽早停——
    正确性由代次保证：没停下来的那次落地前核对代次，对不上就丢弃（ADR 0106 §五）。"""
    engine_pool.shutdown_all(root)
    pid = current_ctx().id
    with _PROBES_LOCK:
        running = [(script, ev) for (p, script), ev in _PROBES.items() if p == pid]
    for script, ev in running:
        ev.set()
        engine_pool.force_cancel(script, root)


@app.post("/api/engine/input-remap")
def api_engine_input_remap_add():
    """用户指认了数据位置（ADR 0106）：推一条规则、按项目记住、关掉这个项目的会话。

    `{requested, chosen, chosen_kind: "file" | "dir" | "auto"}`：`requested` 是脚本写的那一串（弹窗载荷
    原样带回），`chosen` 是用户在选择器里指认的本机绝对路径。规则只影响**只读**打开，且只在原路径
    打不开时才查——数据回到原处，规则自动不起作用。会话要重起：改指表是 spawn 时交给 worker 的。
    """
    root = str(require_project())
    body = request.get_json(force=True) or {}
    try:
        # 校验、`auto` 的文件 / 文件夹判定、推规则、落盘都在 `inputremap.link`：AI 修复的 `link_data_file` 与这里同一处
        rule, state = engine_inputremap.link(
            root, body.get("requested"), body.get("chosen"), body.get("chosen_kind")
        )
    except engine_inputremap.RemapError as exc:
        return _input_remap_error(exc)
    _stop_remap_dependent_work(root)
    _publish_remap_changed(root, "added", state["generation"])
    LOG.info("数据改指: 新增一条 %s 规则（%s）", rule["kind"], root)
    return jsonify({"ok": True, "rule": rule, "input_remap": state})


@app.delete("/api/engine/input-remap")
def api_engine_input_remap_delete():
    """删一条改指规则（ADR 0106）：删了就回到「找不到就报错」。"""
    root = str(require_project())
    body = request.get_json(force=True) or {}
    kind = str(body.get("kind") or "")
    src = body.get("from")
    if not isinstance(src, str):
        src = ""
    try:
        state = engine_inputremap.remove_rule(root, kind, src)
    except engine_inputremap.RemapError as exc:
        return _input_remap_error(exc)
    _stop_remap_dependent_work(root)
    _publish_remap_changed(root, "removed", state["generation"])
    return jsonify({"ok": True, "input_remap": state})


@app.post("/api/engine/input-copy")
def api_engine_input_copy():
    """用户点了「复制过去再运行」/「授权后复制」（ADR 0173）：把他指认过的那份数据复制到脚本要读的原路径。

    `{token, elevate?}`。`token` 是提议载荷里 `copy.token`：服务端观察到 native 读取落空那一刻存下的不透明令牌，
    请求里**没有任何路径**——读取路径与脚本都取自服务端自己存的那一份，源取自改指表。端点只认窗口里的会话
    （与确认改写脚本同一道门，`_script_edit_binding`）。结果 `{state}`：`done` / `exists` 前端直接重跑；
    `denied` / `macos_protected` / `auth_failed` 就是卡片的 c2 / c3 / c4。不抛：每种结果都有终态。
    """
    ctx = current_ctx()
    body = request.get_json(force=True) or {}
    try:
        _script_edit_binding()
    except engine_scriptbackup.ScriptEditError as exc:
        return _script_edit_error(exc)
    result = engine_inputcopy.run(
        str(ctx.path), body.get("token"), elevate=body.get("elevate") is True
    )
    LOG.info("数据复制: %s（%s）", result.get("state"), result.get("reason") or "-")
    return jsonify({"ok": True, **result})


@app.post("/api/engine/input-copy/privacy-settings")
def api_engine_input_copy_privacy_settings():
    """c3 的主按钮：打开 macOS「完全磁盘访问」面板（固定地址，不收参数）。只认窗口里的会话。"""
    try:
        _script_edit_binding()
    except engine_scriptbackup.ScriptEditError as exc:
        return _script_edit_error(exc)
    return jsonify({"ok": True, "opened": engine_inputcopy.open_full_disk_access()})


@app.delete("/api/engine/input-copy")
def api_engine_input_copy_undo():
    """撤销一次复制（ADR 0173）：只删「还是当时复制的那份」。"""
    ctx = current_ctx()
    body = request.get_json(force=True) or {}
    target = body.get("target")
    try:
        _script_edit_binding()
    except engine_scriptbackup.ScriptEditError as exc:
        return _script_edit_error(exc)
    if not isinstance(target, str):
        return _input_remap_error(
            engine_inputremap.RemapError(engine_inputremap.ERROR_REQUESTED_INVALID, "需要 target")
        )
    return jsonify({"ok": True, **engine_inputcopy.undo(str(ctx.path), target)})


@app.get("/api/engine/input-copy")
def api_engine_input_copy_records():
    """本机的复制记录（设置里将来列出来、可撤销）。"""
    return jsonify({"ok": True, "records": engine_inputcopy.records(str(current_ctx().path))})


# --------------------- 经确认改写脚本里的数据路径（ADR 0110）---------------------
# 改指表救不回的那几档（exists / glob / C++ 读取器）：用户指认数据位置 → 预览逐行 diff → 勾选确认 →
# 两处备份后原子替换。**只有浏览器 / 桌面界面能提交**：令牌绑定会话 cookie，只凭本机进程凭据
# （MCP / CLI 走的那条）的请求拿不到、也用不了（ADR 0094 §七.4 同一条）。


def _script_edit_error(exc):
    status = 403 if exc.code == engine_scriptedit.ERROR_NEEDS_UI else 409
    return jsonify({"error": str(exc), "code": exc.code, "params": dict(exc.params)}), status


def _script_edit_binding() -> str:
    """确认令牌绑定的会话：浏览器 / 桌面的会话 cookie。没开会话认证（test_client / 显式关掉）时为空串。"""
    state = app.config.get(security.STATE_KEY)
    if state is None:
        return ""
    cookie = request.cookies.get(security.COOKIE_NAME) or ""
    if not state.valid_cookie(cookie):
        raise engine_scriptbackup.ScriptEditError(
            engine_scriptedit.ERROR_NEEDS_UI, "改写脚本只能在 Tavotto 窗口里确认"
        )
    return cookie


def _script_store(ctx: "ProjectCtx") -> engine_scriptbackup.Store:
    return engine_scriptbackup.Store(
        root=ctx.path,
        project_dir=project_layout_dir(ctx) / engine_scriptbackup.PROJECT_DIRNAME,
        mirror_dir=engine_config.data_dir() / "script_backups" / ctx.id,
    )


def _script_edit_target(root: Path, script) -> Path:
    if not isinstance(script, str) or not script or engine_runtimeasset.is_runtime_id(script):
        raise engine_scriptbackup.ScriptEditError(
            engine_scriptbackup.ERROR_SCRIPT_NOT_FOUND, "项目里没有这个脚本", script=str(script)
        )
    path = engine_scriptbackup.resolve(root, script)
    _require_script_idle(path, script)
    return path


def _require_script_idle(path: Path, script: str) -> None:
    """有进行中的编码 Agent 会话就不改（ADR 0110 §五）。锁外判一次只是快照（预览用它早点说）；
    提交 / 复原要在 `engine_scriptlock.script_guard(path)` 里再判，并在同一段锁里做完「校验和 + 替换」。"""
    if engine_ai.script_busy(path):
        raise engine_scriptbackup.ScriptEditError(
            engine_scriptbackup.ERROR_SCRIPT_BUSY, "编码 Agent 正在改这份脚本", script=script
        )


def _input_path_plan(root: Path, script: str, path: Path, entry, chosen, chosen_kind):
    """预览与提交共用：推规则 → 挑常量 → 新字节（两次调用输入相同，结果逐字节相同）。"""
    if not isinstance(entry, str) or not isinstance(chosen, str):
        raise engine_inputremap.RemapError(
            engine_inputremap.ERROR_REQUESTED_INVALID, "需要 entry 与 chosen"
        )
    chosen = engine_inputremap.chosen_path(chosen)
    if chosen_kind == "auto":
        chosen_kind = "dir" if os.path.isdir(chosen) else "file"
    if chosen_kind not in ("file", "dir"):
        raise engine_inputremap.RemapError(
            engine_inputremap.ERROR_REQUESTED_INVALID, "chosen_kind 只能是 file / dir / auto"
        )
    statics = engine_inputremap.static_missing(script, root)
    # 只接受文件夹的探路（`listdir` / `iterdir` / `is_dir`……）指认成了文件：改写之后重跑就是
    # NotADirectoryError。界面只给「选择文件夹」，这里是第二道——不信请求体（Codex 评 #730 P2）
    wanted = next((o.get("probe_kind") for o in statics if o["path"] == entry), None)
    if wanted == engine_inputremap.PROBE_DIR and chosen_kind != "dir":
        raise engine_inputremap.RemapError(
            engine_inputremap.ERROR_CHOSEN_INVALID, f"这里要的是文件夹：{chosen}", path=chosen
        )
    rule = engine_inputremap.derive_location(entry, chosen, chosen_is_dir=chosen_kind == "dir")
    # 探路要的是文件 / 文件夹：看的是**改写之后这一条落到哪里**，不只看用户点的是什么。只接受文件的探路
    # （`isfile`……）选了一个同名文件夹，推出的前缀规则会把常量改成那个文件夹，`isfile()` 照样 False、同一个框
    # 再弹（Codex 评 #730 P2）；反过来同理。判据是改写后的目标本身
    if wanted in (engine_inputremap.PROBE_FILE, engine_inputremap.PROBE_DIR):
        target = engine_figcapture.remap_target([rule], entry, whole=True)
        target = (
            engine_projectenv.contained_path(rule["to"], target) if target is not None else None
        )
        ok = target is not None and (
            os.path.isfile(target)
            if wanted == engine_inputremap.PROBE_FILE
            else os.path.isdir(target)
        )
        if not ok:
            raise engine_inputremap.RemapError(
                engine_inputremap.ERROR_CHOSEN_INVALID,
                f"这里要的是{'文件' if wanted == engine_inputremap.PROBE_FILE else '文件夹'}：{chosen}",
                path=chosen,
            )
    missing = [entry] + [o["path"] for o in statics]
    plan = engine_scriptedit.plan(
        path.read_bytes(), rule=rule, missing=missing, script_dir=path.parent, root=root
    )
    return rule, plan, chosen_kind


@app.post("/api/script-edit/input-path/preview")
def api_script_edit_input_path_preview():
    """ADR 0110 §六：生成改写预览（逐行 diff、改了 / 没改哪些、备份位置、git 状态）与一次性令牌。

    `{script, entry, chosen, chosen_kind: "file" | "dir" | "auto"}`：`entry` 是对话框里那条缺失路径（脚本
    写的原串），`chosen` 是用户指认的本机位置。脚本一个字节都不改。
    """
    ctx = current_ctx()
    root = ctx.path
    body = request.get_json(force=True) or {}
    script = body.get("script")
    try:
        binding = _script_edit_binding()
        path = _script_edit_target(root, script)
        rule, plan, kind = _input_path_plan(
            root, script, path, body.get("entry"), body.get("chosen"), body.get("chosen_kind")
        )
    except engine_inputremap.RemapError as exc:
        return _input_remap_error(exc)
    except engine_scriptbackup.ScriptEditError as exc:
        return _script_edit_error(exc)
    token = engine_scriptedit.TOKENS.issue(
        binding=binding,
        project=ctx.id,
        script=script,
        entry=body.get("entry"),
        chosen=body.get("chosen"),
        chosen_kind=kind,
        before=plan.before_sha,
        after=plan.after_sha,
    )
    store = _script_store(ctx)
    slug = engine_scriptbackup.slug_of(script)
    return jsonify(
        {
            "ok": True,
            "token": token,
            "script": script,
            "script_abs": str(path),
            "rule": rule,
            **plan.public(),
            "backups": {
                "project": str(store.project_dir / slug),
                "mirror": str(store.mirror_dir / slug),
            },
            "git": engine_scriptbackup.git_state(path),
            "checksums": engine_scriptbackup.checksum_manifests(path),
        }
    )


def _after_script_edit(ctx: "ProjectCtx", script: str) -> None:
    """改写 / 复原之后：会话作废（脚本变了）、统一刷新、`panel.file_changed`——与 AI 改完同一顺序。"""
    fresh = engine_watch.absorb(ctx.path, [script])
    first = fresh is None or script in fresh
    engine_pool.shutdown_all(str(ctx.path))
    refresh_project(ctx, reason="external", changed_paths=[script])
    if first and (ctx.path / script).exists():
        _script_change_handler(ctx)([script])


@app.post("/api/script-edit/commit")
def api_script_edit_commit():
    """ADR 0110 §六：核销令牌 → 重算一遍（与预览逐字节相同才写）→ 两处备份 → 原子替换。"""
    ctx = current_ctx()
    root = ctx.path
    body = request.get_json(force=True) or {}
    try:
        item = engine_scriptedit.TOKENS.redeem(body.get("token"), binding=_script_edit_binding())
        if item.get("project") != ctx.id:
            raise engine_scriptbackup.ScriptEditError(
                engine_scriptedit.ERROR_TOKEN_INVALID, "确认已失效，请重新预览"
            )
        script = item["script"]
        path = _script_edit_target(root, script)
        # 「没有 Agent 在改」到「校验和 + 替换」落地整段持脚本锁：Agent 的登记段也拿同一把
        with engine_scriptlock.script_guard(path):
            _require_script_idle(path, script)
            if engine_scriptbackup.sha256(path.read_bytes()) != item["before"]:
                raise engine_scriptbackup.ScriptEditError(
                    engine_scriptbackup.ERROR_SCRIPT_CHANGED,
                    "预览之后脚本被改过了，请重新预览",
                    script=script,
                )
            _rule, plan, _kind = _input_path_plan(
                root, script, path, item["entry"], item["chosen"], item["chosen_kind"]
            )
            if plan.after_sha != item["after"]:
                raise engine_scriptbackup.ScriptEditError(
                    engine_scriptedit.ERROR_PREVIEW_STALE, "预览之后数据的位置变了，请重新预览"
                )
            record = engine_scriptbackup.replace(
                _script_store(ctx),
                script,
                plan.new_bytes,
                kind=engine_scriptedit.KIND,
                expect_before=item["before"],
                meta={
                    "edits": plan.edits,
                    "encoding": plan.encoding,
                    "entry": item["entry"],
                    "git": engine_scriptbackup.git_state(path),
                },
            )
    except engine_inputremap.RemapError as exc:
        return _input_remap_error(exc)
    except engine_scriptbackup.ScriptEditError as exc:
        return _script_edit_error(exc)
    LOG.info("改写脚本里的数据路径: %s 处（%s）", len(plan.edits), script)
    _after_script_edit(ctx, script)
    return jsonify(
        {"ok": True, "script": script, "backup": record, "durable": record.get("durable", True)}
    )


@app.get("/api/script-backups")
def api_script_backups():
    """某脚本改写前留下的备份（新的在前），每条带 `state`：磁盘此刻是改后 / 改前 / 之后又被改过。"""
    ctx = current_ctx()
    script = request.args.get("script") or None  # 不带就列整个项目的（设置里那一栏）
    entries = engine_scriptbackup.history(
        _script_store(ctx), script, undoable=engine_scriptedit.undoable
    )
    # `script_abs` 是本机路径：给本机界面看的（与预览里的完整路径同一类），不出本机
    return jsonify({"ok": True, "script": script, "backups": entries})


@app.post("/api/script-backups/restore")
def api_script_backups_restore():
    """ADR 0110 §七：复原。`{backup_id, mode: "full" | "undo_edits", expected_sha256}`。

    `expected_sha256` 是界面列出这份备份时磁盘上脚本的哈希（`history` 的 `current_sha256`）——锁里再核一次，
    对不上 `script_restore_stale`（409）：界面按过期的状态给的按钮不许落地。

    磁盘此刻就是改后那份 → 整份换回原字节；之后又被改过 → `undo_edits` 逐处换回那几串（其余修改保留），
    `full` 整份恢复。两种都先把此刻的版本备份一份，绝不静默覆盖。
    """
    ctx = current_ctx()
    root = ctx.path
    body = request.get_json(force=True) or {}
    mode = str(body.get("mode") or "full")
    try:
        _script_edit_binding()
        store = _script_store(ctx)
        meta, original = engine_scriptbackup.load(store, body.get("backup_id"))
        script = meta.get("script") or ""
        path = _script_edit_target(root, script)
        with engine_scriptlock.script_guard(path):  # 与提交同一段事务纪律
            _require_script_idle(path, script)
            current = path.read_bytes()
            now = engine_scriptbackup.sha256(current)
            # 界面按哪一版给的按钮（列表里的 `current_sha256`）：磁盘之后又被编辑器 / AI 改过的话，
            # 「恢复原脚本」这种整份覆盖会冲掉那些改动——锁里核对，对不上就拒，界面刷新后重选
            # （Codex 评 #730 P1）。不带就是没看过：同样拒
            if body.get("expected_sha256") != now:
                raise engine_scriptbackup.ScriptEditError(
                    engine_scriptedit.ERROR_RESTORE_STALE,
                    "脚本在这之后又被改过，请刷新后重新选择复原方式",
                    script=script,
                )
            if now == (meta.get("before") or {}).get("sha256"):
                return jsonify({"ok": True, "script": script, "unchanged": True})
            if now == (meta.get("after") or {}).get("sha256") or mode == "full":
                new = original
            elif mode == "undo_edits":
                new = engine_scriptedit.undo_edits_of(current, meta)
            else:
                raise engine_scriptbackup.ScriptEditError(
                    engine_scriptedit.ERROR_RESTORE_CONFLICT, "mode 只能是 full / undo_edits"
                )
            record = engine_scriptbackup.replace(
                store,
                script,
                new,
                kind="restore",
                expect_before=now,
                meta={"restores": meta.get("id"), "mode": mode},
            )
    except engine_scriptbackup.ScriptEditError as exc:
        return _script_edit_error(exc)
    LOG.info("复原脚本: %s（%s）", script, mode)
    _after_script_edit(ctx, script)
    return jsonify(
        {"ok": True, "script": script, "backup": record, "durable": record.get("durable", True)}
    )


# --------------------- 异步准备（统一实施包 U01，ADR 0053）---------------------
# 三个端点、一个登记表（`engine/preparation.SERVICE`）。全部在会话认证之内
# （ADR 0008 的 guard 是全局 before_request，这里没有也不许有旁路）；项目绑定
# 走 `bound_project(ctx)`，计划按 `project_id` 认领——两个项目里的同名脚本
# 拿到的是两份互不可见的状态（FO-008）。


def _preparation_target(rel_id: str) -> dict:
    """面板 id → 这次准备要跑的东西（脚本 / 入口 / stem / 静态原件），**不起 worker**。

    磁盘面板：注册表里有脚本就是「可运行」，没有就是纯静态素材（FO-010：静态源
    可用时不被科学准备阻断）。runtime 素材：注册表正向重算（不反解 id），解析
    不到 404 + 稳定 code。
    """
    if engine_runtimeasset.is_runtime_id(rel_id):
        info = _resolve_runtime_asset(rel_id)
        if info is None:
            abort(_runtime_asset_unknown(rel_id))
        run = engine_runtimeasset.run_selection(require_project(), info)
        return {
            "stem": info["stem"],
            "script": info["script"],
            "entry": info["entry"],
            "original_artifact": None,
            "original_path": None,
            **({"run": run} if run is not None else {}),
        }
    path = safe_resolve(rel_id)  # 已判：在项目根之内、是文件、扩展名在闭集里
    disk_stem, info = _disk_panel(path)
    info = info or {}
    disk_run = _disk_panel_run(info["script"]) if info.get("script") else None
    return {
        **({"run": disk_run} if disk_run is not None else {}),
        "stem": disk_stem,
        "script": info.get("script"),
        "entry": info.get("entry"),
        "original_artifact": rel_id.replace("\\", "/"),
        # 读字节算 hash 用的是 safe_resolve 校验过的那一个路径，不再拿原串重拼
        "original_path": str(path),
    }


def _plan_pin(pl):
    """这份计划自己的解释器（路径 + 来源 + 环境代）作为不可变决定；计划没有解释器回 None。取会话 / 物化都只认它，
    不对共享的项目记录重新决定（Codex #820 r4234067402）。"""
    if not getattr(pl, "interpreter", ""):
        return None
    env = getattr(pl, "environment", None) or {}
    return engine_pool.EnvironmentDecision(
        python=pl.interpreter,
        source=str(env.get("source") or ""),
        generation=str(env.get("generation") or ""),
        launch_context=str(getattr(pl, "environment_state", "") or ""),
        # 叠加环境（ROOT）随计划一起钉：起会话只认钉下的决定，漏了它 worker 就在同一条解释器里裸起
        env_overlay=getattr(pl, "environment_overlay", None) or None,
    )


def _preparation_runner(pl, before_retry=None):
    """「真的把 runtime 起起来」只有一份实现：`pool.build_owned`（`pool.build` + 所有权，带一次项目环境
    自动 fallback）。这里不另写 get + ensure_built。

    取到会话那一刻把所有权报给 `PreparationService.note_owner`（T09）：明确取消据此当场只关本计划新建的会话，
    共享会话的等待者只停自己的等待。"""
    acquired = []

    def acquire(worker, created):
        acquired.append(worker)
        engine_preparation.SERVICE.note_owner(pl.plan_id, worker, created)

    from .engine import declaredinputs as engine_declaredinputs

    try:
        return engine_pool.build_owned(
            pl.script,
            pl.project_root,
            pl.entry,
            before_retry=before_retry,
            on_acquired=acquire,
            # T03：计划冻结的运行配置；没有配置时调用形状与以前一致
            **({"run": pl.run} if getattr(pl, "run", None) is not None else {}),
            # 这份计划自己的解释器（路径 + 来源 + 环境代）：取会话只认它，不再对共享的项目记录重新决定
            **({"pinned": _plan_pin(pl)} if _plan_pin(pl) is not None else {}),
            # 计划冻结的精确声明选择：取到会话快失败一次，build 载荷构造处同一次读里权威核对
            # （Codex #1925 P2），检查与出门之间没有第二次读
            **(
                {"input_declaration_state": pl.input_declaration_state}
                if getattr(pl, "input_declaration_state", None) is not None
                else {}
            ),
        )
    except engine_declaredinputs.DeclaredInputsConflict as exc:
        # 载荷构造处的核对（Codex #1925 P2）：计划冻结的选择已不是存储此刻的选择——
        # 与 native 分支同一折算，计划冲突，刷新救得回来
        raise engine_pool.WorkerError(
            "输入声明已变化，请刷新准备计划", code="preparation_plan_stale"
        ) from exc
    finally:
        for worker in acquired:
            fact = _svg_execution_result(worker)
            ctx = _svg_worker_ctx(worker)
            if ctx is not None and fact:
                ctx.svg_execution_attempts[pl.plan_id] = fact
                while len(ctx.svg_execution_attempts) > 256:
                    ctx.svg_execution_attempts.pop(next(iter(ctx.svg_execution_attempts)))


def _native_preparation_runner(pl, before_retry=None):
    """桌面拥有的 native 这一支的「真的把 runtime 起起来」（P07，ADR 0126）：与 `_preparation_runner` 同一个
    调用约定 `(worker, build 响应, 是否新建)`，`NativeSession` 就是 Worker-like 的那个 worker。

    顺序：结束同一脚本上一次还活着的桌面运行（重新运行 = 旧的活图让位）→ `desktopproc.start`（取租约、spawn、
    握手）→ 把所有权报给 `PreparationService`（取消据此真终止）→ 等脚本跑到屏障或结束（等的过程中脚本的
    `input()` 由界面经 `/api/native/sessions/<id>/input` 作答，这里不看）→ build 一次 → 绑活图路由。
    不重试、不换环境（`before_retry` 不用）：原环境的缺包 / 激活问题是上层准备的输入，适配器不猜包。
    """
    from .engine import declaredinputs

    spec = getattr(pl, "native_spec", None)
    if spec is None:
        raise engine_pool.WorkerError(
            "这份计划没有桌面拥有的启动身份", code=engine_runcodes.DESKTOP_RUN_LAUNCH_INVALID
        )
    # 「跳过这个文件夹」的名单取起进程的这一刻的（ADR 0154）：失败卡上点了按钮之后沿用同一份计划重跑，计划里冻结的那份可能是旧的
    spec = dataclasses.replace(spec, ignored_paths=engine_pathignore.paths_for(pl.project_root))
    # 重新运行：同一脚本更早的准备、在途启动、已登记的活图都让位（它们占着 live route 与环境租约）。
    # 顺序与关项目一致:先计划、再会话 / 票据
    engine_preparation.SERVICE.cancel_project(pl.project_id, script=pl.script, keep=pl.plan_id)
    engine_nativesession.REGISTRY.cancel_project(
        pl.project_root, script=spec.target, older_than=pl.launch_order
    )
    try:
        session = engine_desktopproc.start(
            engine_desktopproc.OwnedLaunch(
                spec,
                launch_id=pl.plan_id,
                project_epoch=pl.project_epoch,
                launch_order=pl.launch_order,
                cancelled=lambda: engine_preparation.SERVICE.launch_blocked(pl.plan_id),
                **(
                    {
                        "input_declaration_state": pl.input_declaration_state,
                        "input_remap_generation": pl.input_remap_generation,
                    }
                    if getattr(pl, "input_declaration_state", None) is not None
                    else {}
                ),
            )
        )
    except declaredinputs.DeclaredInputsConflict as exc:
        raise engine_pool.WorkerError(
            "输入声明已变化，请刷新准备计划", code="preparation_plan_stale"
        ) from exc
    except engine_runcodes.RunError as exc:
        raise engine_pool.WorkerError(str(exc), code=exc.code) from exc
    engine_preparation.SERVICE.note_owner(pl.plan_id, session, True)
    state = session.state
    while (
        state not in engine_nativesession.TERMINAL_STATES and state != engine_nativesession.BARRIER
    ):
        state = session.wait_for_state((engine_nativesession.BARRIER,), 3600.0)
    if state != engine_nativesession.BARRIER:
        raise _native_missing_input_offer(_native_run_error(session), session, pl)
    if session.script_error:
        # 脚本自己炸了：不吞（AC-21）。让进程把退出走完（它在 script_end 屏障上），再按真实异常收场
        error = dict(session.script_error)
        _end_native_session(session)
        # 脚本加进 sys.path 的项目外目录读不了（ADR 0153）：桥带来的结构化事实 → 稳定码，与 safe 同一个出口
        try:
            native_project = str(require_project())
        except NoProjectError:
            native_project = ""
        _note_native_missing_command(native_project, error)
        foreign = engine_pool.foreign_abi_error(
            str(error.get("message") or "脚本运行出错"),
            str(error.get("traceback") or ""),
            error,
            project=native_project,
        )
        if foreign is not None:
            raise foreign
        unreadable = engine_pool.unreadable_folder_error(
            str(error.get("message") or "脚本运行出错"),
            str(error.get("traceback") or ""),
            error,
            project=native_project,
            python=getattr(session, "interpreter", ""),
        )
        if unreadable is not None:
            raise unreadable
        image_mismatch = engine_pool.image_format_error(
            str(error.get("message") or "脚本运行出错"),
            str(error.get("traceback") or ""),
            error,
        )
        if image_mismatch is not None:
            raise image_mismatch
        failure = engine_pool.WorkerError(
            str(error.get("message") or "脚本运行出错"),
            traceback_text=str(error.get("traceback") or ""),
            code=engine_pool.SCRIPT_ERROR_CODE,
        )
        category = getattr(session, "exception_category", None)
        if category:
            failure.extra["exception_category"] = category
        raise _native_missing_input_offer(failure, session, pl)
    try:
        resp = session.ensure_built()
    except engine_runcodes.RunError as exc:
        # 取消 / 断线恰好发生在 build 期间：会话已不可用。变成 `WorkerError`，让执行线程按 `entry.cancel` 认取消
        _end_native_session(session)
        raise engine_pool.WorkerError(str(exc), code=exc.code) from exc
    except engine_pool.WorkerError:
        _end_native_session(session)
        raise
    if not resp.get("stems"):
        # 脚本停在屏障上却没有任何可编辑的图:准备以「没有图」收场,但进程还活在屏障上占着环境租约、也不在池里,
        # 没有谁会替它清理——这里收掉
        _end_native_session(session)
        return session, resp, True
    rejected = engine_nativesession.REGISTRY.bind_assets(session)
    if not rejected:
        _svg_native_execution_update(session)
        session.publish_built()  # 界面手里这条桌面会话的 descriptors 还是空的（屏障事件在 build 之前）
    if rejected:
        # 这些图的活路由还被另一条活会话占着(例如用户终端里的 `tavotto run`):继续完成会让预览换成这次运行的、
        # 编辑 / 导出却仍落在旧会话上——静默错图。不发布被拒的描述符,结束这次运行,如实报冲突(ADR 0021 §9.2)
        _end_native_session(session)
        raise engine_pool.WorkerError(
            str(engine_runcodes.RunError(engine_runcodes.NATIVE_ASSET_CONFLICT)),
            code=engine_runcodes.NATIVE_ASSET_CONFLICT,
        )
    return session, resp, True


def _end_native_session(session) -> None:
    """让一条停在屏障上的桌面会话结束：先放行（脚本跑完、恢复原样），放不了就真终止。"""
    try:
        session.resume()
        if session.owned is not None and session.owned.wait(15):
            return
    except Exception:  # noqa: BLE001 — 收尾路径：放行失败就走终止
        pass
    with contextlib.suppress(Exception):
        session.cancel_owned()


def _native_run_error(session):
    """会话没到屏障就结束了：把真实原因变成 `WorkerError`（取消由调用方按 `entry.cancel` 认，这里只说事实）。"""
    err = session.terminal_error or {}
    if session.cancelled:
        return engine_pool.WorkerError("运行已取消", code="cancelled")
    if err:
        return engine_pool.WorkerError(
            str(err.get("detail") or "运行没有正常结束"),
            code=str(err.get("code") or engine_runcodes.BRIDGE_CHILD_EXITED),
        )
    tail = ""
    owned = session.owned
    if owned is not None:
        tail = owned.stderr.text()
    failure = engine_pool.WorkerError(
        f"脚本退出（退出码 {session.exit_code}），没有留下可编辑的图",
        traceback_text=tail,
        code=engine_pool.SCRIPT_ERROR_CODE if session.exit_code else "no_figure_captured",
    )
    if failure.code == engine_pool.SCRIPT_ERROR_CODE:
        # 脚本在建第一张图之前就读图失败（没到屏障）：图片内容与扩展名不符的事实随 exit 带来，与屏障出口同一个稳定码
        getter = getattr(session, "image_format_mismatch", None)
        fact = getter() if callable(getter) else None
        mismatch = engine_pool.image_format_error(
            str(failure), tail, {"image_format_mismatch": fact} if fact else None
        )
        if mismatch is not None:
            return mismatch
    category = getattr(session, "exception_category", None)
    if failure.code == engine_pool.SCRIPT_ERROR_CODE and category:
        failure.extra["exception_category"] = category
    return failure


def _native_missing_input_offer(failure, session, plan):
    """Offer the existing reviewed rewrite only for a proven native read failure.

    It is not a safe-worker link: native reads the original path. Unmatched or
    relative paths, sensitive runs, writes and unobserved readers remain unknown.
    """
    take = getattr(session, "take_missing_read", None)
    fact = take() if callable(take) else None
    if (
        failure.code != engine_pool.SCRIPT_ERROR_CODE
        or getattr(session, "exception_category", None) != "file_not_found"
        or not isinstance(fact, dict)
        or not plan.script
        or not plan.script_revision
        or (plan.run is not None and plan.run.sensitive)
    ):
        return failure
    name, cwd = fact.get("requested"), fact.get("cwd")
    parsed = engine_figcapture.remap_parts(name) if isinstance(name, str) else None
    if parsed is None or not parsed[0] or not isinstance(cwd, str):
        return failure
    try:
        if (
            engine_preparation._script_revision(plan.project_root, plan.script)
            != plan.script_revision
        ):
            return failure
        # Existing safe-only links must not hide a missing native input. Source
        # literals are only nominations; script-edit still validates the diff.
        matched = engine_inputremap.native_miss(
            plan.script, plan.project_root, {"filename": name, "cwd": cwd}, rules=[]
        )
        if (
            engine_preparation._script_revision(plan.project_root, plan.script)
            != plan.script_revision
        ):
            return failure
        # A path-shaped output literal is not a candidate for an input edit,
        # even when it prefixes the same observed filename.
        reads = engine_inputremap.static_missing(
            plan.script, plan.project_root, [], reads_only=True
        )
        if matched is not None and any(row.get("path") == matched["literal"] for row in reads):
            offer = engine_inputremap.payload_for(
                plan.script, plan.project_root, matched, via=engine_inputremap.VIA_NATIVE
            )
            if (
                engine_preparation._script_revision(plan.project_root, plan.script)
                == plan.script_revision
            ):
                # ADR 0173：这条路径已有用户确认过的数据身份时，多给一个「复制过去再运行」的提议
                copy = engine_inputcopy.offer(
                    plan.project_root, offer.get("requested") or "", plan.script
                )
                if copy is not None:
                    offer["copy"] = copy
                failure.missing_input = offer
    except Exception:  # noqa: BLE001 — recovery observation never replaces the original failure
        pass  # Missing recovery evidence must never replace the original error.
    return failure


def _launch_preparation(ctx: "ProjectCtx", plan, on_done=None) -> None:
    """把一份已登记的计划交给执行线程（旧的 `/api/engine/preparation` 与准备会话共用这一处）。"""
    engine_preparation.SERVICE.start(
        plan.plan_id,
        # 同一份计划、同一个执行线程与状态机：只有「怎么把 runtime 起起来」按计划选定的执行语义换（P07，ADR 0126）
        runner=(
            _native_preparation_runner
            if plan.execution == engine_execspec.PROFILE_NATIVE
            else _preparation_runner
        ),
        bind=lambda: bound_project(ctx),
        on_done=on_done,
    )


def _desktop_initiated() -> bool:
    """这个请求是不是**桌面用户主动发起**的（ADR 0127 D1 的授权边界）。服务端可验证，不信请求体里任何自报字段：

    * 进程是 `--desktop-sidecar`（`TAVOTTO_DESKTOP_MODE` 只由 `SidecarServer` 设置）；
    * 没有磁盘本机凭据（`api_secret is None`——桌面模式不存在能被 MCP / Agent / 脚本拿走的凭据）；
    * 请求带着由启动 nonce 兑换的会话 cookie（只有 Tauri 壳里的窗口兑换得到）。

    没有会话状态（测试 / `--insecure-no-auth`）、浏览器模式、带本机凭据头的 API 客户端一律 False（fail closed）。"""
    if not app.config.get("TAVOTTO_DESKTOP_MODE"):
        return False
    state = app.config.get(security.STATE_KEY)
    if state is None or state.api_secret:
        return False
    return state.valid_cookie(request.cookies.get(security.COOKIE_NAME))


def _page_authenticated() -> bool:
    """这个请求是不是**用户在页面上发出的**（ADR 0127 修订 2026-10-30：浏览器模式失败卡「允许并运行」的授权来源）。
    服务端可验证，不信请求体里任何自报字段：

    * 有会话状态（测试 / `--insecure-no-auth` 没有 → False，fail closed）；
    * 请求带着由启动 nonce 兑换的**会话 cookie**（HttpOnly，页面脚本与本机凭据客户端都读不到它的值）；
    * 请求**不带**本机凭据头（`engine_session_client.AUTH_HEADER`）——MCP / CLI / Agent / AI 修复工具链用的就是它，
      浏览器页面从不发。两样都带的请求按「非页面」处理。

    威胁模型见 ADR 0127 修订 2026-10-30：能读本机凭据文件的同用户进程可以经 relaunch 换到 cookie，它本来就有同用户权限；
    这道闸防的是模型给的参数 / MCP / AI 工具链，不是同用户本地进程。"""
    state = app.config.get(security.STATE_KEY)
    if state is None:
        return False
    if request.headers.get(engine_session_client.AUTH_HEADER):
        return False
    return state.valid_cookie(request.cookies.get(security.COOKIE_NAME))


def _launch_session_attempt(ctx: "ProjectCtx", plan, on_done=None) -> None:
    """会话 `run` 认领出来的尝试交给执行线程。safe 尝试开始前，同一脚本上一次桌面 native 会话 / 计划票据先让位
    （P2）：回退成功后 native 进程停在屏障上占着环境租约，用户重跑 safe 不让位就会一直 `environment_in_use_by_native_session`。
    复用 #1022 重跑入口的同两个机制（`cancel_project(script=, keep=)` 与 `REGISTRY.cancel_project(script=, older_than=)`）；
    native 尝试由 `_native_preparation_runner` 自己做同样的事。旧的素材准备端点不走这里（面板展示不该结束正在编辑的活图）。"""
    found = engine_preparation.SERVICE.get(plan.plan_id, plan.project_id)
    order = found[0].launch_order if found is not None else None
    if plan.execution != engine_execspec.PROFILE_NATIVE and plan.script and order is not None:
        # 与 `_native_preparation_runner` 同一套让位语义：只结束登记序号**比自己小**的（`older_than=`）。被更新的重跑取代的
        # 旧动作因此结束不了新一次（可能已回退到 native）的会话 / 票据（Codex #1028 r4268029512）
        engine_preparation.SERVICE.cancel_project(
            plan.project_id, script=plan.script, keep=plan.plan_id
        )
        engine_nativesession.REGISTRY.cancel_project(
            plan.project_root, script=plan.script, older_than=order
        )
    _launch_preparation(ctx, plan, on_done)


def _preparation_payload(plan, result) -> dict:
    ctx = PROJECTS.get(plan.project_id)
    return {
        "plan": plan.to_payload(),
        "result": result.to_payload(),
        **(ctx.svg_execution_attempts.get(plan.plan_id, {}) if ctx is not None else {}),
    }


def _preparation_not_found(plan_id: str):
    resp = jsonify(
        {
            "error": f"没有这个准备任务（或它属于别的项目）: {plan_id}",
            "code": "preparation_not_found",
            "params": {"id": plan_id},
        }
    )
    resp.status_code = 404
    return resp


@app.post("/api/engine/preparation")
def api_engine_preparation_start():
    """为一张图起一份准备计划，并（有脚本时）在后台把它的 runtime 起起来。

    回 202 + `{plan, result}`：`plan` 是「打算怎么跑」（环境证据 / 依赖意图 /
    LaunchContext / grant / 预算），`result` 是「到目前为止发生了什么」。没有
    脚本的图直接落 `static_source_available`，一个子进程都不起。
    """
    body = request.get_json(force=True) or {}
    rel_id = str(body.get("id") or "")
    if not rel_id:
        return jsonify({"error": "缺少面板 id", "code": "bad_request", "params": {}}), 400
    ctx = current_ctx()
    target = _preparation_target(rel_id)
    plan = engine_preparation.plan_for(
        project_id=ctx.id,
        project_root=str(ctx.path),
        asset_id=rel_id,
        stem=target["stem"],
        script=target["script"],
        entry=target["entry"],
        original_artifact=target["original_artifact"],
        original_path=target["original_path"],
        **({"run": target["run"]} if target.get("run") is not None else {}),
    )
    result = engine_preparation.SERVICE.register(plan)
    if plan.script is not None:
        _launch_preparation(ctx, plan)
    resp = jsonify(_preparation_payload(plan, result))
    resp.status_code = 202
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/api/engine/preparation/<plan_id>")
def api_engine_preparation_state(plan_id: str):
    found = engine_preparation.SERVICE.get(plan_id, current_ctx().id)
    if found is None:
        return _preparation_not_found(plan_id)
    resp = jsonify(_preparation_payload(*found))
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.post("/api/engine/preparation/<plan_id>/cancel")
def api_engine_preparation_cancel(plan_id: str):
    """请求取消。回「接受了没有」——真正的收尾发生在执行线程到达接受时刻那一刻。"""
    ctx = current_ctx()
    outcome = engine_preparation.SERVICE.cancel(plan_id, ctx.id)
    if not outcome["accepted"] and outcome["reason"] == "not_found":
        return _preparation_not_found(plan_id)
    plan, result = engine_preparation.SERVICE.get(plan_id, ctx.id)
    return jsonify({"cancelling": outcome["accepted"], **_preparation_payload(plan, result)})


# ------------------ 准备会话（T01）：script-first 的共同准备 / 执行合同 ------------------
# 三个端点、一个登记表（`engine/prepsession.SESSIONS`），全部在会话认证之内（没有旁路）。会话按
# `ctx.id` 认领——别的项目的会话 id 就是不存在（404）。检查不执行任何用户代码；执行只在认领后端
# 生成的 `run` 动作之后发生，且仍走 `PreparationService` → `pool.build_owned`。


def _session_error(exc: engine_prepsession.SessionError):
    resp = jsonify({"error": str(exc), "code": exc.code, "params": exc.params})
    resp.status_code = exc.status
    return resp


def _last_success_selection(ctx: "ProjectCtx", script: str):
    """`reuse_last_success` 的消费端：上次成功的运行配置此刻全部依据仍成立才回 `RunSelection`；否则 None（= 无参数）。"""
    root = str(ctx.path)
    try:
        python, source = engine_pool.resolve_worker_python(root, script=script)
    except engine_pool.WorkerError:
        return None
    cid = engine_launchctx.reusable_run_config(root, script, python=python, python_source=source)
    if cid is None:
        return None
    try:
        return engine_runconfig.selection(root, cid, script=script)
    except engine_runconfig.RunConfigError:
        return None


def _session_target(ctx: "ProjectCtx", body: dict):
    """请求体 → 会话目标（`script` 目标或已知素材）；不行回现成的拒绝响应。回 `(target, None)` 或 `(None, 响应)`。"""
    has_script, has_id = "script" in body, "id" in body
    if has_id and body.get("argv") not in (None, []):
        # 已知素材的运行配置冻结在它的资产 id 里；请求体里另给一份 argv 是歧义，不猜
        return None, (
            jsonify(
                {
                    "error": "argv 只能跟 script 目标一起给；已知素材沿用它当初的运行配置",
                    "code": "bad_request",
                    "params": {"fields": ["argv", "id"]},
                }
            ),
            400,
        )
    if has_script == has_id:
        return None, (
            jsonify(
                {
                    "error": "需要且只需要 script 或 id 之一",
                    "code": "bad_request",
                    "params": {"fields": ["script", "id"]},
                }
            ),
            400,
        )
    if has_id:
        rel_id = str(body.get("id") or "")
        if not rel_id:
            return None, (
                jsonify({"error": "缺少面板 id", "code": "bad_request", "params": {}}),
                400,
            )
        found = _preparation_target(rel_id)
        return {**found, "kind": engine_preparation.TARGET_ASSET, "asset_id": rel_id}, None
    script, rejected = _resolve_project_script(ctx, str(body.get("script") or "").strip())
    if rejected is not None:
        return None, rejected
    execution = body.get("execution")
    if execution not in (None, engine_execspec.PROFILE_SAFE, engine_execspec.PROFILE_NATIVE):
        return None, (
            jsonify(
                {
                    "error": "execution 只能是 safe 或 native",
                    "code": "bad_request",
                    "params": {"fields": ["execution"]},
                }
            ),
            400,
        )
    entry = body.get("entry")
    if entry is None:
        _reconcile_registered_entry(script)
        registered = current_registry().entries().get(script) or {}
        entry = registered.get("entry") or engine_probe.entry_candidates(ctx.path, script)[0]
    elif not isinstance(entry, str) or not engine_registry.valid_entry(entry):
        return None, (
            jsonify(
                {
                    "error": f"entry 非法: {entry}",
                    "code": engine_probe.ERROR_INVALID_ENTRY,
                    "params": {"entry": str(entry)},
                }
            ),
            400,
        )
    # T03：精确 argv。只接受字符串数组——不接受一整串 shell 命令（那要猜 token 边界）；坏的抛 `InvalidArgv`
    # （app 级 errorhandler 回 400 + `invalid_argv`），不截断不"修好"
    reuse = body.get("reuse_last_success")
    if reuse is not None and not isinstance(reuse, bool):
        return None, (
            jsonify(
                {
                    "error": "reuse_last_success 只能是布尔值",
                    "code": "bad_request",
                    "params": {"fields": ["reuse_last_success"]},
                }
            ),
            400,
        )
    # #982：沿用上次成功的运行配置——只在请求明确要求、且没有给 argv 时；依据（解释器 / 环境 / 脚本 / helper / 数据）不全成立就当没有
    run = (
        _last_success_selection(ctx, script) if reuse and body.get("argv") is None else None
    ) or engine_runconfig.selection_for(
        ctx.path, script, body.get("argv"), sensitive=bool(body.get("argv_sensitive"))
    )
    return {
        "kind": engine_preparation.TARGET_SCRIPT,
        "script": script,
        "entry": entry,
        "stem": "",
        "asset_id": "",
        "original_artifact": None,
        "original_path": None,
        **({"run": run} if run is not None else {}),
        # P07：桌面拥有的 native（保留真文件语义、输入由界面作答）。显式 safe / native 原样带进目标（V2 PR2：显式 safe 不许被运行前路由覆盖）；
        # 请求省略 = 让路由挑，显式写成 `auto` 带进目标（引擎层省略仍是 safe，与 main 相同）
        "execution": execution if execution is not None else engine_preparation.EXECUTION_AUTO,
    }, None


def _session_runtime_input(ctx: "ProjectCtx", sess) -> dict | None:
    """这个会话的脚本（同一份运行配置）此刻在等的那一问的公开投影；没有 = None。回答本身走既有的
    `/api/script_input/*`，同一问只有一个 id：准备面板与原对话框答的是同一个请求（T08）。"""
    script = sess.plan.script
    if not script:
        return None
    run = getattr(sess.plan, "run", None)
    config_id = run.config_id if run is not None else None
    for p in engine_inputbroker.pending():
        if (
            p.script == script
            and p.run_config == config_id
            and _script_input_pending_of(ctx, p.id) is not None
        ):
            return p.public()
    return None


def _preparation_execution_result(ctx: "ProjectCtx", sess) -> dict:
    """Current-run execution evidence survives a later attempt failing before user code.

    The retry ledger groups attempts by explicit run; registration or a failed
    launch is not execution. Only the current source owner's accepted identity
    may be replayed, using attempt order rather than callback arrival order.
    """
    if sess.project_id != ctx.id:
        return {}
    with sess.lock, ctx.svg_executions.lock:
        run = sess.target.get("run")
        identity = engine_svgexecution.owner(
            sess.target.get("script"), getattr(run, "config_id", None)
        )
        state = ctx.svg_executions.get(identity)
        if state is None or state["unknown"]:
            return {}
        for attempt in reversed(sess.ledger.current()):
            fact = ctx.svg_execution_attempts.get(attempt.attempt_id, {}).get(
                "figure_snapshot_invalidation"
            )
            if (
                isinstance(fact, dict)
                and fact.get("scope") == "owner"
                and fact.get("script") == identity["script"]
                and fact.get("run_config") == identity["run_config"]
                and fact.get("execution_id") == state["execution_id"]
            ):
                return {"figure_snapshot_invalidation": ctx.svg_executions.fact(state)}
        return {}


def _session_report(ctx: "ProjectCtx", sess, *, include_input_declaration: bool = False) -> dict:
    waiting = _session_runtime_input(ctx, sess)
    # Keep the report and its run-scoped evidence on the same explicit run.
    with sess.lock:
        payload = engine_prepsession.SESSIONS.report(
            sess,
            awaiting_input=waiting is not None,
            runtime_input=waiting,
            # 「允许并运行」的一次性 token 只交给页面 cookie 认证的读者（本机凭据头 / MCP / 无请求上下文一律拿不到）
            expose_confirm=has_request_context() and _page_authenticated(),
            **({"include_input_declaration": True} if include_input_declaration else {}),
        )
        payload.update(_preparation_execution_result(ctx, sess))
        return payload


def _finalize_script_attempt(ctx: "ProjectCtx", plan, result) -> dict:
    """脚本目标执行成功之后：把真实产出的图名登记进注册表、物化 runtime cache、刷新项目——与
    `/api/registry/probe` 成功之后是同一串（`probe.register_probed` 是登记的唯一实现）。在执行线程上、
    项目绑定里调；只回公开字段。"""
    captured = result.captured or {}
    stems = list(captured.get("stems") or [])
    if not stems:
        return {"registered": False, "code": "no_figures_captured"}
    descriptors = list(captured.get("descriptors") or [])
    publication_worker = None
    instance = getattr(getattr(result, "receipt", None), "instance", None)
    if getattr(plan, "execution", None) != engine_execspec.PROFILE_NATIVE:
        run = getattr(plan, "run", None)
        candidate = engine_pool.peek(
            plan.script, ctx.path, **({"run": run} if run is not None else {})
        )
        if instance and instance == getattr(candidate, "last_build_execution_id", None):
            publication_worker = candidate
    registered = _register_probed_execution(
        ctx,
        plan.script,
        {
            "script": plan.script,
            "entry": plan.entry,
            "stems": stems,
            "descriptors": descriptors,
            "remap_generation": captured.get("remap_generation"),
            # 逐图隔离：预览捕获失败的图随结果带到登记（不摘它此前的登记）
            **(
                {"failed_figures": captured["failed_figures"]}
                if captured.get("failed_figures")
                else {}
            ),
            # T03：带配置的执行并进注册表，不换掉（见 `probe.register_probed`）
            **(
                {"run_config": plan.run.config_id} if getattr(plan, "run", None) is not None else {}
            ),
        },
        publication_worker,
        instance,
    )
    if not registered.get("registered"):
        if getattr(plan, "execution", None) == engine_execspec.PROFILE_NATIVE:
            # 登记被拒(多脚本同名 stem 等):准备以失败收场,但桌面拥有的进程还停在屏障上占着租约与路由——收掉
            for sess in engine_nativesession.REGISTRY.list(str(ctx.path)):
                if sess.launch_id == plan.plan_id and sess.owned is not None:
                    _end_native_session(sess)
        return {
            "registered": False,
            "code": (registered.get("error") or {}).get("code") or "registration_failed",
        }
    # 物化在刷新之前：刷新会发 `registry.changed`，前端收到就去取 runtime 清单与预览
    run = getattr(plan, "run", None)
    native = None
    if registered.get("stem_aliases_added"):
        # 这次刚分开登记的图（ADR 0162）：这次执行里的图还叫原名，物化出来就是登记表里没有的身份。不物化、
        # 不沿用这条活会话（池按别名表判它过期），用户第一次打开时按登记图名重跑
        if getattr(plan, "execution", None) == engine_execspec.PROFILE_NATIVE:
            for sess in engine_nativesession.REGISTRY.list(str(ctx.path)):
                if sess.launch_id == plan.plan_id and sess.owned is not None:
                    _end_native_session(sess)
    elif getattr(plan, "execution", None) == engine_execspec.PROFILE_NATIVE:
        # 桌面拥有的 native：预览从那条活会话的产物目录来（不是 safe 池里的热 worker）；活图路由已在 runner 里绑好
        native = next(
            (
                sess
                for sess in engine_nativesession.REGISTRY.list(str(ctx.path))
                if sess.launch_id == plan.plan_id
            ),
            None,
        )
        if native is not None:
            _materialize_native(native)
    else:
        _materialize_runtime(
            plan.script,
            plan.entry,
            descriptors,
            remap_generation=captured.get("remap_generation"),
            run=run,
            pinned=_plan_pin(plan),
        )
    # 磁盘面板默认配置与 P09 的可验证启动上下文在同一个登记事务里一起落地（失败走不到这里，部分结果见下；
    # 依据不全则清掉旧记录，见 `runconfig.commit_success`）。记录的消费端（再次打开时沿用）见 #982
    # 有图失败（partial）不是一次完整的成功：启动上下文记录按“依据不全”处理（清掉旧记录、不写新记录），默认配置照常更新
    engine_launchctx.record_success(
        ctx.path,
        plan.script,
        engine_launchctx.basis_of(
            result,
            plan,
            bool(captured.get("failed_figures")),
            # 脚本已跑完（收口在结束屏障上）才有；停在 `show()` 屏障上时由之后的 build 补（#1047，`_note_native_inputs`）
            native_inputs=native.observed_inputs if native is not None else None,
        ),
        run=run,
        update_default=True,
    )
    refresh_project(ctx, reason="probe", allow_static_merge=False)
    # 无参数运行整条替换掉的旧图名（T09b）：报告里如实说，界面给「用原参数再运行」的可恢复提示
    unlinked = list(registered.get("unlinked_stems") or [])
    added = registered.get("stem_aliases_added") or {}
    failed = [
        {"stem": added.get(f.get("stem"), f.get("stem")), "code": f.get("code")}
        for f in (captured.get("failed_figures") or ())
        if isinstance(f, dict)
    ]
    return {
        "registered": True,
        **({"unlinked_stems": unlinked} if unlinked else {}),
        # 部分成功：哪些图预览没捕获出来（只给稳定码，原因文字留在 build 响应 / 编辑请求的错误里）
        **({"partial": True, "failed_figures": failed} if failed else {}),
    }


def _publish_preparation_session(payload: dict) -> None:
    ctx = PROJECTS.get(payload["project_id"])
    sess = engine_prepsession.SESSIONS.get(payload["session_id"], payload["project_id"])
    if ctx is not None and sess is not None:
        # This remains a re-read hint: do not build a report or advance its sequence.
        with sess.lock:
            if payload.get("config_revision") == sess.config_revision:
                payload = {**payload, **_preparation_execution_result(ctx, sess)}
    sse_publish("preparation.session", {"pj": payload["project_id"], **payload})


engine_prepsession.SESSIONS.notifier = _publish_preparation_session


def _ai_connected() -> bool:
    """本机有没有可用的 AI（智能修复路由用；与设置页 / 助手选择器同一判据 `agents[*].usable`，读 `capabilities` 的缓存结论）。"""
    return any(a.get("usable") for a in engine_ai.capabilities().get("agents") or ())


engine_prepsession.SESSIONS.ai_connected = _ai_connected
# 失败卡「撤销刚才的 AI 修改」（TVD-H1M5）：脚本此刻是不是改图助手刚改出来、还能原样撤销的那一版
engine_prepsession.SESSIONS.ai_edit_lookup = engine_ai.revertible_edit


def _dependency_event_sink(ctx: "ProjectCtx", extra=None):
    """依赖作业的进度出口（旧的 `/dependencies/prepare`、`/dependency/install` 与准备会话共用）：转发 SSE
    `engine.dependency`；到终局把现场冻结成任务诊断快照（T06，按项目 id 认领）；会话想听进度时 `extra` 也收一份。"""

    def sink(snapshot: dict) -> None:
        sse_publish("engine.dependency", snapshot)
        if snapshot.get("state") in (
            engine_deprepair.STATE_DONE,
            engine_deprepair.STATE_FAILED,
            engine_deprepair.STATE_CANCELLED,
        ):
            engine_deprepair.record_task_diagnostic(ctx.id, snapshot)
        if extra is not None:
            extra(snapshot)

    return sink


def _session_dependency_starter(ctx: "ProjectCtx"):
    """准备会话的 `prepare_dependencies` 动作怎么起依赖作业：一律走 `deprepair.start_confirmed`（按已确认的影响
    摘要现算计划 → 比摘要 → 认领 → 起线程），不另写安装逻辑。"""

    def start(*, project_root, script, digest, target_kind, module, scope_policy, on_event) -> dict:
        return engine_deprepair.start_confirmed(
            project_root,
            script,
            digest,
            target_kind=target_kind,
            module=module,
            scope_policy=scope_policy,
            on_event=_dependency_event_sink(ctx, on_event),
        )

    return start


@app.post("/api/engine/preparation-sessions")
def api_engine_preparation_session_create():
    """为一个目标（`{script, entry?}` 一份只有脚本的目标，或 `{id}` 一张已知素材）创建 / 复用检查会话。

    **检查不执行任何用户代码**：回 201（新建）或 200（同一目标复用）+ 会话报告（phase / checks /
    requirements / 后端生成的 actions）。要运行，认领报告里的 `run` 动作。
    """
    ctx = current_ctx()
    body = request.get_json(force=True) or {}
    target, rejected = _session_target(ctx, body)
    if rejected is not None:
        return rejected
    if target.get("execution") == engine_execspec.PROFILE_NATIVE and not _desktop_initiated():
        # 显式 native 与路由 native 同一道来源闸门（ADR 0127 D1）：越早拒越干净；认领时 `_claim_run` 再核一次（纵深）
        return _session_error(
            engine_prepsession.SessionError(
                engine_prepsession.ERROR_NATIVE_REQUIRES_DESKTOP,
                "native 执行只能由桌面窗口发起",
                403,
            )
        )
    try:
        sess, created = engine_prepsession.SESSIONS.check(
            project_id=ctx.id, project_root=str(ctx.path), target=target
        )
    except engine_prepsession.SessionError as exc:
        return _session_error(exc)
    resp = jsonify(_session_report(ctx, sess))
    resp.status_code = 201 if created else 200
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/api/engine/preparation-sessions/<session_id>")
def api_engine_preparation_session_state(session_id: str):
    """读会话报告（断线 / 刷新后的补拉；**不会**重新执行任何东西）。"""
    ctx = current_ctx()
    try:
        sess = engine_prepsession.SESSIONS.session(session_id, ctx.id)
    except engine_prepsession.SessionError as exc:
        return _session_error(exc)
    resp = jsonify(
        _session_report(
            ctx,
            sess,
            **(
                {"include_input_declaration": True}
                if request.args.get("include_input_declaration") == "1"
                else {}
            ),
        )
    )
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.post("/api/engine/preparation-sessions/<session_id>/actions")
def api_engine_preparation_session_action(session_id: str):
    """认领一个后端生成的动作：`{action_id, expected_config_revision}`——只认这两个字段。

    `run` 首次认领回 202 + `claimed: true`；重复认领（重复点击 / 另一个标签页）回 200 + `claimed: false`
    和当初那次尝试，没有新副作用。`cancel` 只退役本会话拥有的工作；`recheck` 重新做一次只读检查。
    """
    ctx = current_ctx()
    body = request.get_json(force=True) or {}
    extra = sorted(
        set(body)
        - {
            "action_id",
            "expected_config_revision",
            "impact_digest",
            "transfer_from",
            "confirm_token",
        }
    )
    revision = body.get("expected_config_revision")
    echoed = body.get("impact_digest")
    transfer_from = body.get("transfer_from")
    confirm_token = body.get("confirm_token")
    if (
        extra
        or not isinstance(body.get("action_id"), str)
        or (revision is not None and (not isinstance(revision, int) or isinstance(revision, bool)))
        or (echoed is not None and not isinstance(echoed, str))
        or (transfer_from is not None and not isinstance(transfer_from, str))
        or (confirm_token is not None and not isinstance(confirm_token, str))
    ):
        return jsonify(
            {
                "error": "只接受 action_id（字符串）、expected_config_revision（整数）、impact_digest（字符串）与 transfer_from（字符串，仅「打开并运行」）",
                "code": "bad_request",
                "params": {"unexpected": extra},
            }
        ), 400
    try:
        sess, claimed, kind = engine_prepsession.SESSIONS.act(
            session_id,
            ctx.id,
            body["action_id"],
            revision,
            launch=lambda plan, on_done: _launch_session_attempt(ctx, plan, on_done),
            finalize=lambda plan, result: _finalize_script_attempt(ctx, plan, result),
            desktop_initiated=_desktop_initiated(),
            impact_digest=echoed,
            prepare=_session_dependency_starter(ctx),
            transfer_from=transfer_from,
            # 只认页面（会话 cookie）；请求体里没有任何「我是用户」字段可言——token 只是绑定那次失败尝试的一次性标识
            page_confirmed=_page_authenticated(),
            confirm_token=confirm_token,
        )
    except engine_prepsession.SessionError as exc:
        return _session_error(exc)
    report = _session_report(ctx, sess)
    resp = jsonify({"claimed": claimed, "report": report})
    # 202 = 这次请求起了一次新的执行；其余（重复认领 / 取消 / 重新检查）都是 200
    resp.status_code = (
        202
        if claimed
        and kind
        in (
            engine_prepsession.ACTION_RUN,
            engine_prepsession.ACTION_PREPARE,
            engine_prepsession.ACTION_ARM,
            engine_prepsession.ACTION_CONFIRM_NATIVE,
        )
        else 200
    )
    resp.headers["Cache-Control"] = "no-store"
    return resp


_SCAN_BODY_KEYS = frozenset({"force", "reason"})
_SCAN_REASONS = ("claim", "restore", "manual", "refresh")


def _scan_json(snapshot: dict, status: int = 200):
    resp = jsonify(snapshot)
    resp.status_code = status
    # 扫描快照靠 `evidence_revision` / `observation_seq` 判"变了没有"，别再让 HTTP 缓存插一脚
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.post("/api/project/scan")
def api_project_scan_start():
    """开始（或复用）当前项目的**导入即扫描**：有界、只读、零执行（`engine/projscan.py`）。

    项目认领完成 / 启动恢复时由前端调一次；同一项目已有一次在跑就返回它（单飞），刚完成不久的报告被
    重复认领直接复用（A→B→A、两个标签页）。回 202（起了新的一轮）或 200（复用）+ 快照；
    `{"force": true}` 是用户点「重新检查」。**不执行任何用户代码、不起解释器 / 登录 shell、不写用户项目。**
    """
    ctx = current_ctx()
    body = request.get_json(silent=True) or {}
    force = body.get("force", False)
    reason = body.get("reason", "claim")
    extra = sorted(set(body) - _SCAN_BODY_KEYS)
    if extra or not isinstance(force, bool) or reason not in _SCAN_REASONS:
        return jsonify(
            {
                "error": "只接受 force（布尔）与 reason（claim / restore / manual / refresh）",
                "code": "bad_request",
                "params": {"unexpected": extra},
            }
        ), 400
    before = engine_projscan.SCANS.get(ctx.id)
    snap = engine_projscan.SCANS.ensure(
        ctx.id, ctx.path, reason=reason, force=force, publish=sse_publish
    )
    started = before is None or before["scan_id"] != snap["scan_id"]
    return _scan_json(snap, 202 if started else 200)


@app.get("/api/project/scan")
def api_project_scan_state():
    """读当前项目的扫描快照（断线 / 刷新后的补拉；**不会**开始扫描）。"""
    ctx = current_ctx()
    snap = engine_projscan.SCANS.get(ctx.id)
    if snap is None:
        return jsonify(
            {
                "error": "这个项目还没有开始扫描",
                "code": "project_scan_not_started",
                "params": {"reason": "unknown_or_restarted"},
            }
        ), 404
    return _scan_json(snap)


@app.post("/api/project/scan/cancel")
def api_project_scan_cancel():
    """取消**扫描**（只此一件事）：不碰执行、安装与任何 worker。已经终局就原样返回。"""
    ctx = current_ctx()
    snap = engine_projscan.SCANS.cancel(ctx.id)
    if snap is None:
        return jsonify(
            {
                "error": "这个项目还没有开始扫描",
                "code": "project_scan_not_started",
                "params": {"reason": "unknown_or_restarted"},
            }
        ), 404
    return _scan_json(snap)


@app.post("/api/engine/environment/install")
def api_engine_environment_install():
    """在 Tavotto 自己的数据目录里建一个 venv 并装 matplotlib。

    绝不动用户已有的环境——那是他做研究用的。进度经 SSE `engine.bootstrap` 推送。
    """
    st = engine_bootstrap.status()
    if st["ok"]:
        return jsonify({"ok": True, **st})
    if st.get("runtime", {}).get("expected"):
        # 桌面版自带渲染环境，缺了就是安装文件不完整——现场联网建 venv 只会
        # 把一个包装问题伪装成用户的环境问题
        return jsonify({"error": engine_runtime.repair_hint(), "code": st.get("code")}), 400
    if not st.get("can_install"):
        return jsonify(
            {
                "error": "这台机器上没找到可用的 Python，请先安装 Python 3.10 以上再重试。",
                "code": "python_missing",
            }
        ), 400
    engine_bootstrap.install_async(lambda p: sse_publish("engine.bootstrap", p))
    return jsonify({"started": True, **engine_bootstrap.progress()})


@app.post("/api/engine/environment/check")
def api_engine_environment_check():
    """明确的环境检查（T05，ADR 0114 §三）：对**被点名范围**里的候选运行健康探测——这是起候选解释器的唯一入口。

    体：`{candidates?: [id…], scope?: "project"|"machine"|"all", include_login_shell?: bool, script?: str,
    modules?: [str…], coverage?: bool}`。不点名候选时按 `scope`（默认只查项目自己的线索）。
    `modules` / `coverage`（Import Origin PR3）：顺带量「这个脚本要的 import 这个候选装齐了没有」——`coverage: true` 由后端
    从 `script` 静态算出要量哪些（不接受调用方给路径，只认合形状的顶级名）；**这会真 import 那些包 = 执行它们的
    `__init__`**，回应里的 `executed` 如实写明，不宣称无副作用。有预算（候选数、总时限）、可取消
    （`DELETE` 同一路径）、同一项目同一时刻只有一次。**检查 ≠ 采用**：这里不写项目设置，回更新后的建议；
    采用是另一个动作（`PATCH /api/engine/environment`，`candidate` + `expected_generation`）。
    """
    body = request.get_json(silent=True) or {}
    root = str(require_project())
    ids = body.get("candidates")
    if ids is not None and (
        not isinstance(ids, list)
        or len(ids) > engine_projscan.MAX_ENV_CANDIDATES
        or not all(isinstance(i, str) for i in ids)
    ):
        return jsonify({"error": "candidates 必须是候选 id 的列表", "code": "bad_request"}), 400
    scope = str(body.get("scope") or engine_envadvice.SCOPE_PROJECT)
    if scope not in engine_envadvice.CHECK_SCOPES:
        return jsonify({"error": "scope 不认识", "code": "bad_request"}), 400
    script = str(body.get("script") or "").strip() or None
    modules = body.get("modules")
    if modules is not None and (
        not isinstance(modules, list)
        or len(modules) > engine_envadvice.MAX_COVERAGE_MODULES
        or not all(isinstance(m, str) for m in modules)
    ):
        return jsonify({"error": "modules 必须是 import 名的列表", "code": "bad_request"}), 400
    if modules is None and body.get("coverage"):
        if script is None:
            return jsonify({"error": "coverage 需要 script", "code": "bad_request"}), 400
        modules = engine_envadvice.script_modules(root, script)
    try:
        out = engine_envadvice.check(
            root,
            script,
            ids=ids,
            scope=scope,
            include_login_shell=bool(body.get("include_login_shell")),
            modules=modules,
        )
    except engine_envadvice.CheckBusy:
        return jsonify(
            {"error": "这个项目的环境检查正在进行", "code": "environment_check_running"}
        ), 409
    resp = jsonify(out)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.delete("/api/engine/environment/check")
def api_engine_environment_check_cancel():
    """取消这个项目正在进行的环境检查（在候选之间生效；已经起的那一个跑完它自己的超时）。"""
    root = str(require_project())
    return jsonify({"cancelled": engine_envadvice.cancel_check(root)})


@app.patch("/api/engine/environment")
def api_engine_environment_set():
    """手动指定渲染解释器；path 为空 = 清除，回到自动探测。

    `scope="project"` 时改的是**当前项目**那一条（ADR 0018）：项目自己的
    `.venv`、或用户为这个项目挑的别的环境。绝不写全局设置——A 项目挑的环境
    变成 B 项目的渲染环境是本轮明确要避免的事。
    """
    body = request.get_json(force=True)
    raw = str(body.get("python") or "").strip()
    if str(body.get("scope") or "global") == "project":
        return _set_project_environment(
            raw,
            module=str(body.get("module") or "").strip(),
            user_environment=str(body.get("user_environment") or "").strip(),
            script=str(body.get("script") or "").strip(),
            candidate=str(body.get("candidate") or "").strip(),
            expected_generation=str(body.get("expected_generation") or "").strip(),
        )
    if raw:
        # 绝对化但**不 resolve**：`.venv/bin/python` 是指向基解释器的软链接，落到真身
        # 就丢了 venv；相对路径不绝对化则 `is_file()` 按 Flask 的 cwd 判得过、体检在空的
        # scratch 目录里 spawn 就 ENOENT（评审 #443 第十四轮）。存下去的也是这个绝对形态。
        p = Path(os.path.abspath(Path(raw).expanduser()))
        if not p.is_file():
            return jsonify(
                {
                    "error": f"找不到该文件: {p}",
                    "code": "interpreter_not_found",
                    "params": {"path": str(p)},
                }
            ), 400
        # **全局路径与项目路径同一份体检**（`probe_environment`：Python 版本区间 +
        # matplotlib + worker 自己的启动导入链）。以前这里只问一句
        # `import matplotlib`——于是 Conda 里 Pillow 的 DLL 坏了、或 Python 3.9
        # 的环境都能被存下来，第一次渲染 worker 起到一半就死，用户看到的是一句
        # 「渲染进程崩溃」而不是「这个环境不能用，因为……」（issue #435 那一族）。
        # 「选了但用不了」比「没选」更难查：体检不过一律 400 + 稳定 code，绝不先存。
        health = engine_projectenv.probe_environment(str(p))
        if not health.get("ok"):
            # 与项目路径同一份体检、不同一套 code：那边的文案说的是「项目环境」，
            # 用户在设置页里挑的是**全局**解释器，说成项目环境就指错了地方。
            # 四种结论四条出路：版本不支持（换解释器）/ 没 matplotlib（装包）/
            # worker 起不来（修环境，`detail` 是断掉的那一句）/ 起不来（路径、架构、权限）。
            code = health.get("code", "")
            if code == engine_projectenv.ERROR_UNSUPPORTED_PYTHON:
                version = health.get("python_version", "")
                return jsonify(
                    {
                        "error": f"{p} 的 Python {version} 不在 Tavotto 当前支持的范围内",
                        "code": "interpreter_unsupported_python",
                        "params": {"path": str(p), "python_version": version},
                    }
                ), 400
            if code == engine_projectenv.ERROR_NO_MATPLOTLIB:
                return jsonify(
                    {
                        "error": f"{p} 里 import 不到 matplotlib",
                        "code": "interpreter_no_matplotlib",
                        "params": {"path": str(p)},
                    }
                ), 400
            if code == engine_projectenv.ERROR_CACHE_DENIED:
                # 起得来，但在 Tavotto 的数据目录里建不了目录（TVD-B6MR）：存下它 = 之后每次运行都在用户代码之前失败
                return jsonify(
                    {
                        "error": f"{p} 起出来的进程没法在 Tavotto 的缓存里新建文件夹",
                        "code": engine_projectenv.ERROR_CACHE_DENIED,
                        "params": {"path": str(p)},
                    }
                ), 400
            if code == engine_projectenv.ERROR_WORKER_IMPORT:
                detail = str(health.get("error") or "")[:400]
                return jsonify(
                    {
                        "error": f"{p} 里能导入 matplotlib，但 Tavotto 的渲染代码在它里面起不来：{detail}",
                        "code": "interpreter_worker_import_failed",
                        "params": {"path": str(p), "detail": detail},
                    }
                ), 400
            detail = str(health.get("detail") or health.get("error") or "")[:400]
            return jsonify(
                {
                    "error": f"{p} 起不来：{detail}",
                    "code": "interpreter_unusable",
                    "params": {"path": str(p), "detail": detail},
                }
            ), 400
        target: str | None = str(p)
    else:
        target = None
    # 与依赖安装互斥（Codex 评审 #469 P1）：安装在租约里复查「全局解释器有没有
    # 被钉上」，这里的改动必须要么发生在租约之前（复查看得见）、要么被拒——
    # 否则 pip 照样不可逆地写进一个渲染不会再用的环境。
    try:
        engine_envlease.unless_mutating(lambda: engine_config.set_worker_python(target))
    except engine_envlease.EnvironmentBusy as exc:
        return jsonify({"error": str(exc), "code": exc.code}), 409
    engine_pool.reset_worker_python()
    # 与 GET 同一形状（带 `project`）：前端拿这份整体替换 `env`，少了项目那半边
    # 就会把受管环境 / 工作目录那几行藏到下一次无关刷新（Codex 评审 #469 P2）
    st = engine_bootstrap.status()
    st["project"] = _project_environment_state()
    return jsonify(st)


def _set_project_environment(
    raw: str,
    *,
    module: str = "",
    user_environment: str = "",
    script: str = "",
    candidate: str = "",
    expected_generation: str = "",
):
    """设定/清除**当前项目**的渲染解释器。

    路径为空 = 回到默认链条（内置 runtime 优先）。给了路径就先真体检一遍：
    「选了但用不了」比「没选」更难查——用户以为设好了，实际每次打开都在报
    另一个错。体检不过一律 400 + 稳定 code，绝不先存下来再说。

    `user_environment` 是依赖弹窗里点的「改用这个环境」（ADR 0079）：载荷只带 id，这里用本机自己的
    发现结果换回路径，换不回来报 `user_environment_gone`；换回来之后按此刻的计划重新量一次装没装齐
    （`deprepair.recheck_user_environment`，与弹窗列出时同一个判据），缺就 `user_environment_incomplete`，
    不健康与手填路径同一组 code。

    `module` 是用户从依赖修复面板采用系统解释器时带过来的「缺的那个包」
    （ADR 0044）：体检连它一起验——面板列出候选与用户点下去之间那个环境可能
    已经变了，那时要报 `project_env_module_missing` 而不是先记下来再让下一次
    渲染去撞；记录也带上它，诊断包才答得出「为什么这个项目用了系统 Python」。
    名字不合形状的一律当没给（`valid_module_name` 是唯一判据）。

    `candidate` + `expected_generation`（T05，ADR 0114）是**环境建议**上点的「使用」：候选 id 来自
    `recommendation.candidates[].id`，路径由后端自己的枚举换回（不接受调用方给）；`expected_generation` 是用户
    看到建议那一刻的环境代，**必填**（缺 → 400 `environment_generation_required`）；对不上（环境在这期间被重建）→ 409
    `environment_changed`，不采用另一个环境——体检之后、写入之前紧贴着再比一次（体检期间被重建同样 409、不落盘）。
    这是用户的明确动作：记 `automatic=False`；全局显式解释器压着时不假装能采用（`environment_locked`）。
    """
    root = str(require_project())
    if module and not engine_projectenv.valid_module_name(module):
        module = ""
    if candidate and not user_environment:
        # 环境建议上的「使用」：判据与写入只在 `envadvice.adopt_candidate`（MCP 的 `adopt_environment=` 同一个，T10）
        try:
            health = engine_envadvice.adopt_candidate(
                root,
                script or None,
                candidate,
                expected_generation=expected_generation,
                module=module,
            )
        except engine_envlease.EnvironmentBusy as exc:
            return _environment_busy(exc)
        except engine_envadvice.AdoptionRefused as exc:
            return _adoption_refused(exc)
        return jsonify({"ok": True, "health": health, "project": _project_environment_state()})
    if raw or user_environment:
        pinned = engine_pool.explicit_worker_python()
        if pinned:
            # 全局显式选择压过一切项目级决定（`resolve_worker_python` 第 1、2 档）：这里写下去的记录永远不会被用到，
            # 让用户以为采用了。说清楚是谁锁的——解开它才是出路（环境变量 / 设置）
            return jsonify(
                {
                    "error": "全局指定的解释器正在生效，项目级的选择不会被使用；请先解除全局指定",
                    "code": "environment_locked",
                }
            ), 409
    health: dict | None = None
    if user_environment:
        # 依赖弹窗里点的「改用这个环境」（ADR 0079）：界面只拿得到 id，路径由后端自己的发现结果换回。
        # 这里只换路径；按此刻的计划**重新**量一次装没装齐（弹窗开着期间环境变了，或交回的是界面上本就不可选的
        # 那种；Codex #522 P2）是体检，必须在下面 `envlease.inspecting` 租约**里**做——在租约外量，量到的可能是
        # 别的项目正在原地安装的半成品，量完到提交之间环境还会再变（Codex #919 r4237134569）
        raw = engine_deprepair.user_environment_python(root, script, user_environment) or ""
        if not raw:
            return jsonify(
                {
                    "error": "这个 Python 环境已经找不到了，请重新检查",
                    "code": "user_environment_gone",
                }
            ), 400
    if not raw:
        # 清掉 = 用户明确选回默认链条（U03，FO-013）：记成一条决定，而不是「忘了」——
        # 忘了的话下一次首开又会把项目 venv 发现出来、盖掉这次的选择。
        try:
            engine_deprepair.unless_installing(
                root, lambda: engine_projectenv.remember_default(root)
            )
        except engine_envlease.EnvironmentBusy as exc:
            return _environment_busy(exc)
        engine_pool.reset_unreadable_installs(root)
        engine_pool.reset_worker_python()
        engine_pool.shutdown_all(root)
        return jsonify({"ok": True, "project": _project_environment_state()})
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        # 前端交回来的是项目相对路径（`.venv/bin/python`）——它才是能跟着
        # 项目走的那种形态。**但相对不等于安全**：`../../../etc/x` 也是相对
        # 路径，拼完就逃出项目了，而这条路径下游是要被当解释器 spawn 的。
        # 所以拼完必须钉回项目内（realpath 之后按前缀判，软链接一并落地）。
        contained = engine_projectenv.contained_file(root, candidate)
        if contained is None:
            return jsonify(
                {
                    "error": f"这条相对路径落在项目之外: {raw}",
                    "code": "script_path_outside_project",
                    "params": {"script": raw},
                }
            ), 400
        candidate = Path(contained)
    if not candidate.is_file():
        return jsonify(
            {
                "error": f"找不到该文件: {candidate}",
                "code": "interpreter_not_found",
                "params": {"path": str(candidate)},
            }
        ), 400
    # 采用与依赖安装互斥（T06）：安装结束会把结果记成项目的环境，与这里的写入交错，后写的静默盖掉先写的。
    # 目标环境本身正被改动（别的项目的原地安装）时它的体检也是瞬时的：体检 + 提交整段占住目标环境
    # （`envlease.inspecting`），与 `envadvice.adopt_candidate` 同一条（Codex 评 #915 补审 P2）
    try:
        with engine_envlease.inspecting(str(candidate)):
            if user_environment:
                try:
                    entry = engine_deprepair.recheck_user_environment(
                        root, script, user_environment
                    )
                except engine_pool.WorkerError as exc:
                    return jsonify({"error": str(exc), "code": exc.code}), 409
                if entry is None or engine_envlease.env_key_of(
                    entry["python"]
                ) != engine_envlease.env_key_of(str(candidate)):
                    return jsonify(
                        {
                            "error": "这个 Python 环境已经找不到了，请重新检查",
                            "code": "user_environment_gone",
                        }
                    ), 400
                if entry["ok"] and not entry["satisfies"]:
                    packages = ", ".join(entry["missing"])
                    return jsonify(
                        {
                            "error": f"这个 Python 环境里还缺 {packages}，请重新检查",
                            "code": "user_environment_incomplete",
                            "params": {"packages": packages},
                        }
                    ), 400
                health = entry
            if health is None:
                health = engine_projectenv.probe_environment(str(candidate), module or None)
            if not health.get("ok"):
                return jsonify(
                    {
                        "error": _project_env_message(health),
                        "code": health.get("code", ""),
                        "params": {
                            "path": _project_relative(str(candidate)),
                            "python_version": health.get("python_version", ""),
                        },
                    }
                ), 400
            saved = engine_deprepair.unless_installing(
                root,
                lambda: engine_projectenv.remember(
                    root,
                    str(candidate),
                    automatic=False,
                    trigger=(
                        engine_deprepair.TRIGGER_USER_ENVIRONMENT
                        if user_environment
                        else "missing_dependency"
                        if module
                        else "user_selected"
                    ),
                    module=module,
                    health=health,
                ),
            )
    except engine_envlease.EnvironmentBusy as exc:
        return _environment_busy(exc)
    if not saved:
        # 项目设置写不进去（只读 / 满）：解析器没变，不重置池、不报成功（Codex #818 r4220889695）
        return jsonify(
            {
                "error": "没能把这个环境保存到项目设置里（设置文件只读或磁盘已满），本次没有采用",
                "code": engine_envadvice.ERROR_SAVE_FAILED,
            }
        ), 500
    engine_pool.reset_worker_python()
    engine_pool.shutdown_all(root)
    return jsonify({"ok": True, "health": health, "project": _project_environment_state()})


def _environment_busy(exc: "engine_envlease.EnvironmentBusy"):
    """环境正被依赖安装占着：采用 / 选回默认被拒（409，稳定 code），让用户等安装结束。"""
    return jsonify({"error": str(exc), "code": exc.code}), 409


def _adoption_refused(exc: "engine_envadvice.AdoptionRefused"):
    """`envadvice.adopt_candidate` 没采用 → 与手填路径同一组 code 与形状（体检不过给项目相对路径与版本）。"""
    if exc.health is not None:
        return jsonify(
            {
                "error": _project_env_message(exc.health),
                "code": exc.code,
                "params": {
                    "path": _project_relative(exc.python),
                    "python_version": exc.health.get("python_version", ""),
                },
            }
        ), exc.status
    body = {"error": str(exc), "code": exc.code}
    if exc.python:
        body["params"] = {"path": _project_relative(exc.python)}
    return jsonify(body), exc.status


def _project_env_message(health: dict) -> str:
    """体检失败的中文回退文案（前端有自己的 i18n，这里是后端兜底）。"""
    code = health.get("code", "")
    if code == engine_projectenv.ERROR_UNSUPPORTED_PYTHON:
        return f"这个环境的 Python {health.get('python_version', '')} 不在 Tavotto 当前支持的范围内"
    if code == engine_projectenv.ERROR_NO_MATPLOTLIB:
        return "这个环境里 import 不到 matplotlib，它不是一个可用的绘图环境"
    if code == engine_projectenv.ERROR_MODULE_MISSING:
        return f"这个环境里也没有 {health.get('requested_module', '')}"
    if code == engine_projectenv.ERROR_WORKER_IMPORT:
        return (
            "这个环境里能导入 matplotlib，但 Tavotto 的渲染代码在它里面起不来："
            f"{health.get('error', '')}"
        )
    if code == engine_projectenv.ERROR_CACHE_DENIED:
        return "这个环境的 Python 没法在 Tavotto 的缓存里新建文件夹，Tavotto 用不了它"
    return f"这个 Python 起不来：{health.get('detail', '')}"


# ------------------------- 受控依赖修复（ADR 0019）--------------------------
#
# 三个端点，职责刻意分开：
#
#   POST /api/engine/dependency/plan     「装什么、装到哪」定下来，发一个短期
#                                        计划 id。**这一步不装任何东西。**
#   POST /api/engine/dependency/install   执行**那个计划**。请求体里只有
#                                        plan_id——装什么不由这次请求说了算
#                                        （防 TOCTOU）。
#   POST /api/engine/dependency/cancel    取消。
#
# 「没有确认就不许改用户环境」是**后端的**能力边界，不是「按钮理论上不会调
# 这个接口」：没有计划 id 一律 `dependency_install_not_allowed`。
def _repair_error(exc: "engine_deprepair.RepairError", status: int = 400):
    body = {"error": str(exc), "code": exc.code}
    health = (exc.extra or {}).get("health")
    if isinstance(health, dict):
        body["params"] = {"python_version": health.get("python_version", "")}
    pinned = (exc.extra or {}).get("pinned")
    if isinstance(pinned, dict):
        # 全局显式解释器压住了项目级决策（#465）：与 `offer()` 同一形状，界面据此
        # 给「恢复自动检测」或「清掉环境变量后重启」
        body["pinned"] = pinned
    impact = (exc.extra or {}).get("impact")
    if isinstance(impact, dict):
        # 影响摘要对不上（T06）：把此刻的实际影响交回去，界面让用户对着它重新确认
        body["impact"] = impact
        body["impact_digest"] = (exc.extra or {}).get("impact_digest", "")
    joint = (exc.extra or {}).get("joint")
    if isinstance(joint, dict):
        # 联合计划不可执行（blocked / 什么都不缺）：把计划原样交回去，界面按 blocked 的
        # 理由说用户能做什么（U04）
        body["joint"] = joint
    return jsonify(body), status


@app.post("/api/engine/dependency/plan")
def api_dependency_plan():
    """为「缺 X」形成一个安装计划（不安装）。

    `target` = `project_venv`（改用户环境，需要用户在界面上明确确认）或
    `tavotto_managed`（Tavotto 自己的隔离环境，改的是我们的东西）。
    `distribution` 只在解析不出来时由用户给，仍要过严格语法校验。
    """
    root = str(require_project())
    body = request.get_json(force=True)
    module = str(body.get("module") or "").strip()
    script = str(body.get("script") or "").strip()
    target = str(body.get("target") or "").strip()
    # 空 module / 不合形状的 module 一律交给 `create_plan`：「什么样的模块名
    # 能拿去 import」只有 `projectenv.valid_module_name` 一份判据，端点这里
    # 再写一遍迟早与它分叉。
    try:
        plan = engine_deprepair.create_plan(
            root,
            script,
            module,
            target_kind=target,
            user_distribution=str(body.get("distribution") or "").strip(),
        )
    except engine_deprepair.RepairError as exc:
        return _repair_error(exc)
    return jsonify({"plan": plan.to_payload()})


@app.post("/api/engine/dependency/install")
def api_dependency_install():
    """执行一个已经形成的计划。进度经 SSE `engine.dependency` 推送。

    **请求体里是 plan_id + impact_digest**：解释器、包名、版本、目标环境全部来自计划本身；摘要是用户
    看到的那一份影响的回显（必填，对不上就不执行）。
    用户看到的是「把 lmfit 装进 项目 .venv」，点下去执行的就必须是那一件事。
    """
    require_project()
    body = request.get_json(force=True)
    plan_id = str(body.get("plan_id") or "")
    plan = engine_deprepair.get_plan(plan_id)
    if plan is None:
        return jsonify(
            {
                "error": "没有这个修复计划（或已过期），请重新开始。",
                "code": engine_deprepair.ERROR_NOT_ALLOWED,
            }
        ), 409
    if plan.project != str(require_project()):
        # 计划绑定项目：A 项目的计划不能拿到 B 项目来执行
        return jsonify(
            {"error": "这个修复计划不属于当前项目。", "code": engine_deprepair.ERROR_NOT_ALLOWED}
        ), 409
    # `impact_digest`（必填，ADR 0115 / Codex r4217992305）：与联合准备同一道门。只带 plan_id 不行——点之前次要依赖的
    # 约束可能变了（beta<2 → beta>=2），计划 id 照样有效，包名也没变，用户却没看过新的约束。缺 → 400，
    # 对不上 → 409 `dependency_impact_changed`（认领之前、零副作用）
    echoed = body.get("impact_digest")
    if not isinstance(echoed, str) or not echoed:
        return jsonify(
            {
                "error": "执行安装需要带上你确认时看到的影响摘要，请重新查看再确认。",
                "code": engine_deprepair.ERROR_IMPACT_REQUIRED,
            }
        ), 400
    # 同一份计划只认领一次：另一个标签页先点了，这里得到的是在途的进度（`started: false`），不起第二个 pip
    try:
        started = engine_deprepair.install_async(
            plan_id, _dependency_event_sink(current_ctx()), confirmed_impact=echoed
        )
    except engine_deprepair.RepairError as exc:
        return _repair_error(exc, 409)
    return jsonify({"started": started, **engine_deprepair.progress(plan_id)})


@app.post("/api/engine/dependency/cancel")
def api_dependency_cancel():
    """取消安装。**不承诺完整 rollback**（用户环境上做不到，见 ADR 0019）。"""
    require_project()
    body = request.get_json(force=True)
    ok = engine_deprepair.cancel(str(body.get("plan_id") or ""))
    return jsonify({"cancelling": bool(ok)})


@app.get("/api/engine/dependency/state")
def api_dependency_state():
    """某个计划的当前进度（SSE 断了之后的补拉）。"""
    resp = jsonify(engine_deprepair.progress(request.args.get("plan_id", "")))
    resp.headers["Cache-Control"] = "no-store"
    return resp


# ------------------- 联合依赖准备（统一实施包 U04，ADR 0061）---------------------
#
# 「一次准备多个依赖」的公共入口。与单包修复同一条纪律（计划 → 只发 plan_id 执行）、同一个
# 进度通道（SSE `engine.dependency` / `GET /api/engine/dependency/state`）、同一把锁。
#
#   GET   /api/engine/dependencies?script=…   只读：联合计划 + 可选目标 + 轮次（不装）
#   POST  /api/engine/dependencies/plan        绑定一份计划（不装）；blocked / 没缺的 → 409 + joint
#   POST  /api/engine/dependencies/prepare     执行那个计划（请求体 plan_id + impact_digest，后者必填）
#   POST  /api/engine/dependencies/cancel      取消；过了提交点回 accepted=false, reason=committed
#   POST  /api/engine/dependencies/skip        「不准备，直接跑」：这个脚本的跑前门从此放行
#   PATCH /api/engine/dependencies             选组（项目设置 `dependency_groups`）
class _ScriptRejected(Exception):
    """`script` 参数不合格：`code` 与试运行端点同一闭集（`script_not_found` /
    `script_path_outside_project` / `unsupported_script_type`），HTTP 状态随 code。"""

    def __init__(self, code: str, status: int, raw: str):
        super().__init__(code)
        self.code, self.status, self.raw = code, status, raw

    def response(self):
        text = {
            "script_not_found": "脚本不存在",
            "script_path_outside_project": "脚本路径在项目目录之外",
            "unsupported_script_type": "不是 .py 脚本",
        }[self.code]
        return jsonify(
            {"error": f"{text}: {self.raw}", "code": self.code, "params": {"script": self.raw}}
        ), self.status


def _project_script(raw: str) -> str:
    """`script` 参数 → 项目相对 POSIX 路径。

    用户给的串只经 `projectenv.contained_path` 钉回项目内（先 realpath 再按前缀判——`..` 回溯、
    软链接 / junction 指到项目外、项目外绝对路径都在那一步现形；项目内的绝对路径照旧允许），
    之后交给文件系统的**只有它回的那一个路径**——「判过了」与「用的是判过的那一个」是两件事
    （CodeQL #470 三条 py/path-injection 的处置：不再拿原串重拼）。
    """
    ctx = current_ctx()
    raw = str(raw or "").strip()
    if not raw:
        raise _ScriptRejected("script_not_found", 404, raw)
    real = engine_projectenv.contained_path(ctx.path, raw)
    if real is None:
        raise _ScriptRejected("script_path_outside_project", 400, raw)
    target = Path(real)
    if target.suffix.lower() != ".py" or target.is_dir():
        raise _ScriptRejected("unsupported_script_type", 400, raw)
    if not target.is_file():
        raise _ScriptRejected("script_not_found", 404, raw)
    return target.relative_to(os.path.realpath(str(ctx.path))).as_posix()


@app.get("/api/engine/dependencies")
def api_dependencies_state():
    root = str(require_project())
    try:
        script = _project_script(request.args.get("script", ""))
    except _ScriptRejected as exc:
        return exc.response()
    offer = engine_deprepair.preparation_offer(root, script)
    resp = jsonify(
        {
            "offer": offer,
            "groups": engine_depplan.selected_groups_setting(root),
            "rounds_remaining": engine_deprepair.rounds_remaining(root, script),
        }
    )
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.post("/api/engine/dependencies/plan")
def api_dependencies_plan():
    root = str(require_project())
    body = request.get_json(force=True) or {}
    try:
        script = _project_script(body.get("script", ""))
    except _ScriptRejected as exc:
        return exc.response()
    target = str(body.get("target") or "").strip()
    # `user_specified`（Import Origin PR5b）：{import 名: "包名[版本约束]"}——用户在确认界面接受（可改）预填后提交的、
    # 未经可信来源核实的需求。形状在这里只判「是不是字符串到字符串的小字典」，包名语法与资格（是不是来源未定的表外名）归 `create_joint_plan`
    user_specified = body.get("user_specified")
    if user_specified is not None and not (
        isinstance(user_specified, dict)
        and len(user_specified) <= 64
        and all(isinstance(k, str) and isinstance(v, str) for k, v in user_specified.items())
    ):
        return jsonify(
            {
                "error": "user_specified 需要是 {import 名: 包名} 的对象",
                "code": engine_deprepair.ERROR_REQUIREMENT_INVALID,
            }
        ), 400
    try:
        plan = engine_deprepair.create_joint_plan(
            root, script, target_kind=target, user_specified=user_specified
        )
    except engine_deprepair.RepairError as exc:
        return _repair_error(exc, 409 if exc.code == engine_deprepair.ERROR_PLAN_BLOCKED else 400)
    return jsonify({"plan": plan.to_payload()})


@app.post("/api/engine/dependencies/prepare")
def api_dependencies_prepare():
    root = str(require_project())
    body = request.get_json(force=True) or {}
    plan_id = str(body.get("plan_id") or "")
    plan = engine_deprepair.get_joint_plan(plan_id)
    if plan is None:
        return jsonify(
            {
                "error": "没有这个准备计划（或已过期），请重新开始。",
                "code": engine_deprepair.ERROR_NOT_ALLOWED,
            }
        ), 409
    if plan.project != root:
        return jsonify(
            {"error": "这个准备计划不属于当前项目。", "code": engine_deprepair.ERROR_NOT_ALLOWED}
        ), 409
    # 认领与取消句柄都在 `prepare_async` 里、起线程**之前**：202 一回去用户就能取消，哪怕线程还在
    # 重算事实、还没拿锁；第一次完成前重复提交不起第二个线程，只把在途的进度交回去（Codex #470 P1）
    # `impact_digest`（必填，T06 / ADR 0115）：调用方回显**它给用户看的**那份影响摘要，且必须与计划此刻的实际
    # 影响一致。只带 plan_id 不行——弹框开着的期间环境代 / 约束 / 私有 Python 需求都可能变，而包名不变的计划
    # 会照样通过前端的名字比对，执行用户没看过的影响（Codex r4217232854）。缺 → 400，对不上 → 409
    echoed = body.get("impact_digest")
    if not isinstance(echoed, str) or not echoed:
        return jsonify(
            {
                "error": "执行安装需要带上你确认时看到的影响摘要，请重新查看再确认。",
                "code": engine_deprepair.ERROR_IMPACT_REQUIRED,
            }
        ), 400
    try:
        started = engine_deprepair.prepare_async(
            plan_id,
            _dependency_event_sink(current_ctx()),
            confirmed_impact=echoed,
        )
    except engine_deprepair.RepairError as exc:
        return _repair_error(exc, 409)
    return jsonify({"started": started, **engine_deprepair.progress(plan_id)})


@app.post("/api/engine/dependencies/cancel")
def api_dependencies_cancel():
    """取消一份**当前项目**的联合准备。`plan_id` 随 SSE 广播给每个订阅者，所以这里与 prepare 同一道
    判据：计划还在（执行中）而不属于当前项目 → 409，不替别的项目取消（Codex #470 P2）。"""
    root = str(require_project())
    body = request.get_json(force=True) or {}
    plan_id = str(body.get("plan_id") or "")
    plan = engine_deprepair.get_joint_plan(plan_id)
    if plan is not None and plan.project != root:
        return jsonify(
            {"error": "这个准备计划不属于当前项目。", "code": engine_deprepair.ERROR_NOT_ALLOWED}
        ), 409
    outcome = engine_deprepair.cancel_status(plan_id)
    return jsonify({"cancelling": outcome["accepted"], **outcome})


@app.post("/api/engine/dependencies/skip")
def api_dependencies_skip():
    """用户明确说「不准备，直接跑」：这个脚本的跑前门从此放行（进程内；一次成功的准备会清掉）。
    脚本缺包时以 `missing_dependency` + 同一份联合 offer 收场——运行后那条路，轮次有上限。"""
    root = str(require_project())
    body = request.get_json(force=True) or {}
    try:
        script = _project_script(body.get("script", ""))
    except _ScriptRejected as exc:
        return exc.response()
    engine_deprepair.skip_preparation(root, script)
    return jsonify({"ok": True, "script": script, "skipped": True})


@app.patch("/api/engine/dependencies")
def api_dependencies_groups():
    """选组：项目设置 `dependency_groups`（组 id 见 `depresolve.declared_intents` 的 `group`）。
    改了就清掉这个项目的「问过了」记录——用户改了选择，下一次准备该按新集合再问。"""
    root = str(require_project())
    body = request.get_json(force=True) or {}
    groups = body.get("groups")
    if not isinstance(groups, list) or not all(isinstance(g, str) for g in groups):
        return jsonify(
            {"error": "groups 必须是字符串数组", "code": "bad_request", "params": {}}
        ), 400
    engine_config.set_project_settings(root, {engine_depplan.SETTINGS_KEY: sorted(set(groups))})
    engine_deprepair.reset_state(root)
    return jsonify({"ok": True, "groups": engine_depplan.selected_groups_setting(root)})


@app.post("/api/engine/environment/managed/rebuild")
def api_managed_environment_rebuild():
    """删掉并重建当前项目的 Tavotto 受管环境。

    这是受管环境相对「改用户 `.venv`」的**唯一优势**：坏了可以整个扔掉重来。
    重建会按 `environment.json` 里记的把我们装过的包装回去——但**不声称
    lockfile 级复现**：某个版本从 index 上消失时如实报错。
    """
    root = str(require_project())
    # **端点自己不删任何东西**（Codex 评审 P1）：拆旧与重建必须在同一把环境
    # 锁之内。以前是这里先查一下 `is_mutating()`、再在锁外把 venv 删掉、
    # 然后异步去重建——那个窗口里一个已经形成的 plan 可以开始往这个解释器
    # 里 pip install，而它的 venv 正在被删；而且两边拿的还是不同的 key
    # （install 用解释器路径，重建当时用合成 key），根本不互斥。
    body = request.get_json(silent=True) or {}
    seen_bytes = body.get("private_python_download_bytes")
    seen = (
        str(body.get("private_python_id") or ""),
        str(body.get("private_python_origin") or ""),
        seen_bytes if isinstance(seen_bytes, int) and not isinstance(seen_bytes, bool) else None,
    )
    try:
        # 授权绑在用户看到的来源与下载量上（ADR 0111 §一）：对不上在这里拒，零请求、占 id 之前、状态一个字节不动
        engine_deprepair.resolve_rebuild_offer(*seen)
    except engine_deprepair.RepairError as exc:
        return jsonify({"error": str(exc), "code": exc.code}), 409
    try:
        # 进度 id 每次重建一个、由前端在发请求之前生成（#606 第 3 / 5 条）；没给就用旧的固定 id（老前端）。
        # **先校验并占用 id，再清项目状态**（#634 评审 P1）：被拒的请求一个字节的状态都不动
        progress_id = engine_deprepair.claim_rebuild_progress_id(str(body.get("progress_id") or ""))
    except engine_deprepair.RepairError as exc:
        status = 409 if exc.code == engine_pool.ENVIRONMENT_MUTATING else 400
        return jsonify({"error": str(exc), "code": exc.code}), status
    engine_deprepair.reset_state(root)
    engine_deprepair.start_rebuild(
        root, lambda p: sse_publish("engine.dependency", p), progress_id, *seen
    )
    return jsonify({"started": True, "progress_id": progress_id})


# ------------------------- 包管理（ADR 0038）---------------------------------
#
# 设置 → 包管理。目标环境**只有**这个项目的 Tavotto 受管环境；用户的 `.venv`
# 与内置 runtime 不在这条面上（前者是他的研究环境，后者是「重装就能修」的
# 前提）。四个端点与受控依赖修复同一条纪律：先形成作业（不改任何东西），
# 再按 job_id 执行——请求体里除了 job_id 什么都不读。
@app.get("/api/engine/packages")
def api_packages_list():
    """内置 / 用户装的两份清单 + 环境状态 + 能不能操作。**不装任何东西**。"""
    try:
        root: str | None = str(require_project())
    except NoProjectError:
        root = None
    resp = jsonify(engine_deprepair.list_managed_packages(root))
    resp.headers["Cache-Control"] = "no-store"
    return resp


#: 查找失败的四个码 -> HTTP 状态。**每一个都要与「下一步做什么」对得上**：
#: 404 = 换个名字；503 = 检查网络 / 镜像源；504 = 重试；502 = 索引源答的话
#: 我们没读懂。语法不合法走 400（请求畸形，与 plan 那一条同一个码）。
_LOOKUP_STATUS = {
    engine_deprepair.ERROR_LOOKUP_NOT_FOUND: 404,
    engine_deprepair.ERROR_LOOKUP_OFFLINE: 503,
    engine_deprepair.ERROR_LOOKUP_TIMEOUT: 504,
    engine_deprepair.ERROR_LOOKUP_FAILED: 502,
    engine_deprepair.ERROR_REQUIREMENT_INVALID: 400,
}


@app.get("/api/engine/packages/lookup")
def api_packages_lookup():
    """按名字问一次索引源：`?name=lmfit` -> `{name, versions, latest, installed, source}`。

    **只读**：不装任何东西、不碰受管环境的磁盘、不改任何账。会出网（走的是
    用户自己的 pip 索引配置，可能是镜像源），因此它**只在用户明确点查找时被
    调用**——界面上没有任何自动触发的路径。

    响应里没有地址、没有项目路径、没有解释器路径：只有包名、版本表，以及
    「配没配自定义源」这一个布尔（`source`，三档）。
    """
    root = str(require_project())
    try:
        payload = engine_deprepair.lookup_package(root, request.args.get("name", ""))
    except engine_deprepair.RepairError as exc:
        return _repair_error(exc, _LOOKUP_STATUS.get(exc.code, 502))
    resp = jsonify(payload)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.post("/api/engine/packages/plan")
def api_packages_plan():
    """形成一个包操作作业：`{op: install|update|uninstall, spec}` → `{job}`。

    包名 / 需求串在 `create_package_job` 里过白名单语法；卸载时把「谁依赖它」
    一起交回去，界面据此二次确认。**这一步不改任何东西。**
    """
    root = str(require_project())
    body = request.get_json(force=True)
    try:
        job = engine_deprepair.create_package_job(
            root, str(body.get("op") or "").strip(), str(body.get("spec") or "").strip()
        )
    except engine_deprepair.RepairError as exc:
        return _repair_error(exc)
    return jsonify({"job": job.to_payload()})


@app.post("/api/engine/packages/run")
def api_packages_run():
    """执行一个已形成的作业。**请求体里只有 job_id。** 进度经 SSE `engine.package`。"""
    root = str(require_project())
    body = request.get_json(force=True)
    job = engine_deprepair.get_package_job(str(body.get("job_id") or ""))
    if job is None or job.project != root:
        # 作业绑定项目：A 项目的作业不能拿到 B 项目来执行；过期的一并拒绝
        return jsonify(
            {
                "error": "没有这个作业（或已过期），请重新开始。",
                "code": engine_deprepair.ERROR_NOT_ALLOWED,
            }
        ), 409

    def _on_event(p: dict) -> None:
        sse_publish("engine.package", p)
        _capture_package_action(job.op, p)

    engine_deprepair.run_package_job_async(job.job_id, _on_event)
    return jsonify({"started": True, **engine_deprepair.progress(job.job_id)})


#: 作业 op → 遥测 action；终态 → 遥测 outcome。**没有包名**（可能泄露私有依赖）。
_PACKAGE_ACTION = {
    engine_deprepair.OP_INSTALL: "install",
    engine_deprepair.OP_UPDATE: "update",
    engine_deprepair.OP_UNINSTALL: "remove",
}
_PACKAGE_OUTCOME = {
    engine_deprepair.STATE_DONE: "ok",
    engine_deprepair.STATE_FAILED: "failed",
    engine_deprepair.STATE_CANCELLED: "cancelled",
}


def _capture_package_action(op: str, progress: dict) -> None:
    """`package_action`：作业到终态才记一条；中间态一条都不记。"""
    outcome = _PACKAGE_OUTCOME.get(str(progress.get("state") or ""))
    action = _PACKAGE_ACTION.get(op)
    if outcome is None or action is None:
        return
    engine_telemetry.capture("package_action", {"action": action, "outcome": outcome})


def _foreign_package_job(root: str, job_id: str) -> bool:
    """这个作业属于**别的**项目吗？

    作业绑项目（`create_package_job(project, …)`），而进度 `job_id` 经 SSE 全进程广播：
    B 项目的标签页拿得到 A 的 `job_id`。`/run` 一直核 `job.project == root`；取消与补拉
    以前只核「请求方有个项目」——B 能取消 A 的安装、读 A 的日志（评审 #228 两条 P2，
    按跨项目事件污染处置）。过期 / 不存在的作业不算别人的：取消回 False、补拉回 idle。
    """
    job = engine_deprepair.get_package_job(job_id)
    return job is not None and job.project != root


def _not_your_job():
    return jsonify(
        {"error": "这个作业属于另一个项目。", "code": engine_deprepair.ERROR_NOT_ALLOWED}
    ), 409


@app.post("/api/engine/packages/cancel")
def api_packages_cancel():
    """取消。**不承诺回滚**：装 / 卸到一半的受管环境会被标成未完成，下次重建。"""
    root = str(require_project())
    body = request.get_json(force=True)
    job_id = str(body.get("job_id") or "")
    if _foreign_package_job(root, job_id):
        return _not_your_job()
    return jsonify({"cancelling": bool(engine_deprepair.cancel(job_id))})


@app.get("/api/engine/packages/job")
def api_packages_job():
    """某个作业的当前进度（SSE 断了之后的补拉）。只给自己项目的作业。"""
    root = str(require_project())
    job_id = request.args.get("job_id", "")
    if _foreign_package_job(root, job_id):
        return _not_your_job()
    resp = jsonify(engine_deprepair.progress(job_id))
    resp.headers["Cache-Control"] = "no-store"
    return resp


# ------------------------- 检查更新 -----------------------------------------
def _updater_disabled_in_desktop():
    """桌面模式下 Python updater 整个停用（升级归 Tauri 层，避免两套升级机制）。
    回禁用响应或 None（浏览器 / CLI 模式照旧）。"""
    if app.config.get("TAVOTTO_DESKTOP_MODE"):
        # 带上 Releases 地址：界面据此显示「去下载新安装包」，
        # 而不是留一个永远没有结果的「立即检查」死按钮
        return jsonify(
            {
                "desktop": True,
                "auto_check": False,
                # 唯一桌面还认的更新偏好：查到新版是否后台下载（壳侧下载，见 update-channel.md）
                "auto_download": engine_updater.settings()["auto_download"],
                "update_available": False,
                "current": engine_updater.current_version(),
                "repo_url": engine_brand.REPO_URL,
                "releases_url": engine_brand.RELEASES_URL,
            }
        )
    return None


@app.get("/api/update/check")
def api_update_check():
    """?force=1 = 用户手动点「立即检查」，无视 24h 节流与自动检查开关。"""
    if resp := _updater_disabled_in_desktop():
        return resp
    force = request.args.get("force") in ("1", "true", "yes")
    return jsonify(engine_updater.check(force=force))


@app.patch("/api/update/settings")
def api_update_settings():
    body = request.get_json(force=True)
    patch = {}
    if "auto_download" in body:
        patch["auto_download"] = bool(body["auto_download"])
    if app.config.get("TAVOTTO_DESKTOP_MODE"):
        # 桌面：Python updater 停用，只有 auto_download 这一个偏好还落在这里；auto_check 不收
        return jsonify(engine_updater.set_settings(patch))
    if "auto_check" in body:
        patch["auto_check"] = bool(body["auto_check"])
    return jsonify(engine_updater.set_settings(patch))


@app.post("/api/update/apply")
def api_update_apply():
    """执行升级。成功后进程仍跑着旧代码，restart_required 由界面提示重启。"""
    if app.config.get("TAVOTTO_DESKTOP_MODE"):
        return jsonify(
            {
                "error": "桌面版内不支持 pip 自升级，请更新桌面应用",
                "code": "desktop_updater_disabled",
            }
        ), 409
    result = engine_updater.apply_upgrade()
    LOG.info(
        "升级 %s: %s",
        engine_logsafe.known("成功" if result["ok"] else "失败", ("成功", "失败")),
        result["command"],
    )
    return jsonify(result), (200 if result["ok"] else 500)


# ------------------------- 远程期刊目录（ADR 0155 §10） -----------------------
# 拉取 / 验签 / 缓存都在 engine/journalremote.py；这里只是三个薄端点，前端经它们拿「验过签的目录」。
@app.post("/api/journal-catalog/sync")
def api_journal_catalog_sync():
    """同步索引（整份、服务端不计数）。回 `{fetch, code, rev, catalog, loaded}`；永不 5xx、不弹错。"""
    body = request.get_json(silent=True) or {}
    have = body.get("have")
    return jsonify(
        engine_journalremote.sync(
            have=have if isinstance(have, int) and not isinstance(have, bool) else 0,
            force=body.get("force") is True,
            ui_locale=body.get("locale") if isinstance(body.get("locale"), str) else None,
        )
    )


@app.post("/api/journal-catalog/journal")
def api_journal_catalog_journal():
    """选中某本刊时才下载它的标准（服务端按设备令牌对该刊的首次读取计数）。回 `{state, code, retry_after_s, bundle}`。"""
    body = request.get_json(silent=True) or {}
    loc = body.get("locale")
    return jsonify(
        engine_journalremote.ensure_journal(
            body.get("id"), ui_locale=loc if isinstance(loc, str) else None
        )
    )


@app.get("/api/journal-catalog/assets/<path:file>")
def api_journal_catalog_asset(file: str):
    """出处卡的高亮短图。`file` 必须是 `snapshots/<sha256>.webp`（内容寻址）；本地没有就带令牌拉一次。"""
    data = engine_journalremote.snapshot_bytes(file)
    if data is None:
        return jsonify({"error": "snapshot unavailable", "code": "snapshot_unavailable"}), 404
    digest = file[len("snapshots/") : -len(".webp")]
    resp = send_file(io.BytesIO(data), mimetype="image/webp", max_age=31536000, etag=digest)
    resp.headers["Cache-Control"] = "private, max-age=31536000, immutable"
    return resp


# v2 source facts are separate from publication profiles and never feed preflight.
def _journal_facts_payload(payload: dict) -> dict:
    return {**payload, "semantic_review": "not_authenticated", "catalog_completeness": "unknown"}


def _journal_facts_page_fits(payload: dict) -> bool:
    # Use Flask's actual configured serializer, including the fields added to
    # every successful HTTP response and its trailing newline.
    response = jsonify(_journal_facts_payload(payload))
    return len(response.get_data()) <= engine_journalfacts_remote.MAX_PAGE_BYTES


def _journal_facts_response(payload: dict, status: int = 200):
    response = jsonify(payload)
    response.status_code = status
    response.headers["Cache-Control"] = "no-store"
    # Flask's actual JSON encoding may differ from the engine's compact encoding.
    if status == 200 and len(response.get_data()) > engine_journalfacts_remote.MAX_PAGE_BYTES:
        return _journal_facts_response(
            {
                "code": "result_too_large",
                "error": "期刊事实结果过大，请减小 limit 并从同一 offset 重试；单条超限时无法读取。",
            },
            413,
        )
    return response


def _journal_facts_error(exc: engine_journalfacts_remote.FactsError):
    statuses = {
        "bad_request": 400,
        "unknown_journal": 404,
        "unknown_snapshot": 404,
        "catalog_changed": 409,
        "result_too_large": 413,
        "quota_hour": 429,
        "quota_day": 429,
        "ip_day": 429,
        "ip_tokens": 429,
    }
    status = statuses.get(exc.code, 503)
    body = {"code": exc.code, "error": "期刊事实不可用；请检查错误状态后重试。"}
    for name in (
        "sync_state",
        "sync_code",
        "retry_after_s",
        "expected_catalog_rev",
        "current_catalog_rev",
    ):
        value = getattr(exc, name, None)
        if value is not None:
            body[name] = value
    return _journal_facts_response(body, status)


def _journal_facts_request(kind: str):
    from .engine import journals as engine_journals

    # Same master switch as the MCP tool and the settings viewer (ADR 0155 section 9).
    if not engine_journals.agents_enabled():
        return _journal_facts_response(
            {"code": "journal_catalog_disabled", "error": "期刊标准库入口尚未开放"}, 403
        )
    body = request.get_json(silent=True)
    common = {"offset", "limit", "locale", "expected_catalog_rev"}
    extra = {"query"} if kind == "search" else {"journal_id", "inspection"}
    if not isinstance(body, dict) or set(body) - common - extra:
        return _journal_facts_error(engine_journalfacts_remote.FactsError("bad_request"))
    offset = body.get("offset", 0)
    limit = body.get("limit", 20)
    revision = body.get("expected_catalog_rev")
    locale = body.get("locale")
    if (
        type(offset) is not int
        or offset < 0
        or type(limit) is not int
        or not 1 <= limit <= 20
        or (revision is not None and (type(revision) is not int or not 1 <= revision <= 9999999999))
        or (offset > 0 and revision is None)
        or (locale is not None and (not isinstance(locale, str) or len(locale) > 64))
    ):
        return _journal_facts_error(engine_journalfacts_remote.FactsError("bad_request"))
    try:
        options = {
            "offset": offset,
            "limit": limit,
            "ui_locale": locale,
            "expected_catalog_rev": revision,
        }
        if kind == "search":
            result = engine_journalfacts_remote.search(
                body.get("query", ""), response_fits=_journal_facts_page_fits, **options
            )
        else:
            selection = body.get("inspection")
            if "inspection" in body:
                engine_journalfacts_remote.inspect_facts_page({"facts": []}, selection)

            def page_fits(page):
                if "inspection" in body:
                    page = engine_journalfacts_remote.inspect_facts_page(page, selection)
                return _journal_facts_page_fits(page)

            result = engine_journalfacts_remote.get_facts(
                body.get("journal_id"), response_fits=page_fits, **options
            )
            if "inspection" in body:
                result = engine_journalfacts_remote.inspect_facts_page(result, selection)
        return _journal_facts_response(_journal_facts_payload(result))
    except engine_journalfacts_remote.FactsError as exc:
        return _journal_facts_error(exc)


@app.post("/api/journal-facts/search")
def api_journal_facts_search():
    return _journal_facts_request("search")


@app.post("/api/journal-facts/journal")
def api_journal_facts_journal():
    return _journal_facts_request("journal")


@app.post("/api/journal-facts/index")
def api_journal_facts_index():
    """选刊列表用：已签名 v2 index 的全部刊（名称 / 出版社 / ISSN / 别名）。只读公开 index，不拉任何刊包、不占额度（ADR 0155 §14）。"""
    from .engine import journals as engine_journals

    if not engine_journals.agents_enabled():
        return _journal_facts_response(
            {"code": "journal_catalog_disabled", "error": "期刊标准库入口尚未开放"}, 403
        )
    body = request.get_json(silent=True)
    if body is None:
        body = {}
    if not isinstance(body, dict) or set(body) - {"locale"}:
        return _journal_facts_error(engine_journalfacts_remote.FactsError("bad_request"))
    locale = body.get("locale")
    if locale is not None and (not isinstance(locale, str) or len(locale) > 64):
        return _journal_facts_error(engine_journalfacts_remote.FactsError("bad_request"))
    try:
        return _journal_facts_response(engine_journalfacts_remote.listing(ui_locale=locale))
    except engine_journalfacts_remote.FactsError as exc:
        return _journal_facts_error(exc)


@app.post("/api/journal-facts/preflight")
def api_journal_facts_preflight():
    """v2 事实折成预检能用的 v1 同形规则 + 「需要你确认」清单（ADR 0155 §14）。不改任何项目，只读。"""
    from .engine import journals as engine_journals

    if not engine_journals.agents_enabled():
        return _journal_facts_response(
            {"code": "journal_catalog_disabled", "error": "期刊标准库入口尚未开放"}, 403
        )
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or set(body) - {"journal_id", "locale"}:
        return _journal_facts_error(engine_journalfacts_remote.FactsError("bad_request"))
    locale = body.get("locale")
    if locale is not None and (not isinstance(locale, str) or len(locale) > 64):
        return _journal_facts_error(engine_journalfacts_remote.FactsError("bad_request"))
    try:
        result = engine_journalfacts_remote.get_journal(body.get("journal_id"), ui_locale=locale)
    except engine_journalfacts_remote.FactsError as exc:
        return _journal_facts_error(exc)
    folded = engine_journalfacts_fold.fold(result["bundle"])
    # 署名（ADR 0213 三期）：只留这一刊刊包里真实存在的事实；取不到 / 验不过 = 空，不影响其余
    fact_ids = {f["id"] for f in result["bundle"].get("facts", [])}
    thanks = {
        fid: name
        for fid, name in engine_journalfacts_remote.thanks_for(
            body["journal_id"], ui_locale=locale
        ).items()
        if fid in fact_ids
    }
    return _journal_facts_response(
        {"catalog_rev": result["catalog_rev"], **folded, "thanks": thanks}
    )


@app.get("/api/journal-facts/snapshot")
def api_journal_facts_snapshot():
    """已验签的原文截图（v2 事实的 `snapshot.file`，内容寻址 webp）。同一个总开关；只回该刊事实引用过的图。"""
    from .engine import journals as engine_journals

    if not engine_journals.agents_enabled():
        return _journal_facts_response(
            {"code": "journal_catalog_disabled", "error": "期刊标准库入口尚未开放"}, 403
        )
    jid = request.args.get("journal_id")
    file = request.args.get("file")
    locale = request.args.get("locale")
    if (
        not isinstance(jid, str)
        or not isinstance(file, str)
        or (locale is not None and len(locale) > 64)
    ):
        return _journal_facts_error(engine_journalfacts_remote.FactsError("bad_request"))
    try:
        engine_journalfacts_remote.snapshot(jid, file, ui_locale=locale)
    except engine_journalfacts_remote.FactsError as exc:
        return _journal_facts_error(exc)
    digest = file[len("snapshots/") : -len(".webp")]
    # `file` 已被 `snapshot()` 按 `snapshots/<sha256>.webp` 全匹配并核过哈希；这里仍经 `send_from_directory`
    # （safe_join）取，让「只能落在缓存目录里」由一处公共原语保证，而不是靠上游校验。
    resp = send_from_directory(
        engine_journalfacts_remote.cache_dir(),
        file,
        mimetype="image/webp",
        max_age=31536000,
        etag=digest,
    )
    resp.headers["Cache-Control"] = "private, max-age=31536000, immutable"
    return resp


# ------------------------- 卸载后重装 → 新手态（Windows，ADR 0136 修订） -----
# 只读 + 一次性消费：GET 只回布尔（记号内容、路径都不出去），前端处理完才 POST ack 删除记号。
@app.get("/api/onboarding/reinstall")
def api_onboarding_reinstall():
    return jsonify({"reinstalled": engine_reinstall_marker.is_reinstall()})


@app.post("/api/onboarding/reinstall/ack")
def api_onboarding_reinstall_ack():
    return jsonify({"consumed": engine_reinstall_marker.consume()})


# ------------------------- 匿名用量统计 -------------------------------------
# 与 /api/update/* 同构的一小组端点。**刻意不回 install_id**：界面只需要知道
# 「现在发不发」，把假名标识交给前端只会让它出现在截图、localStorage 与前端
# 日志里，而界面拿它没有任何用处（engine/telemetry.public_settings 是唯一出口）。
@app.get("/api/telemetry/settings")
def api_telemetry_settings():
    return jsonify(engine_telemetry.public_settings())


@app.patch("/api/telemetry/settings")
def api_telemetry_settings_patch():
    body = request.get_json(force=True)
    consent = body.get("consent")
    if consent not in ("unset", "enabled", "disabled"):
        return jsonify(
            {"error": "consent 必须是 unset / enabled / disabled", "code": "invalid_consent"}
        ), 400
    # source 只影响 telemetry_enabled 的那一条属性，取值受白名单约束
    source = body.get("source") if body.get("source") in ("first_run", "settings") else "settings"
    engine_telemetry.set_consent(consent, source=source)
    return jsonify(engine_telemetry.public_settings())


@app.post("/api/telemetry/event")
def api_telemetry_event():
    """前端语义事件的入口（服务端推断不出来的那几个：进图内编辑、一次编辑
    落进历史、新建画布、预检完成、桌面版更新装完）。

    校验用的是**和后端调用同一份白名单**（engine/telemetry.validate）：
    这个端点在桌面模式下同样被 sidecar 的认证挡着，但即便如此也不该有一条
    「前端说什么就发什么」的通路——白名单是结构性的防线，不是礼貌性的检查。
    """
    body = request.get_json(force=True)
    event = body.get("event")
    props = body.get("properties") or {}
    if not isinstance(event, str) or not isinstance(props, dict):
        return jsonify(
            {
                "error": "event 必须是字符串、properties 必须是对象",
                "code": "invalid_telemetry_event",
            }
        ), 400
    try:
        engine_telemetry.validate(event, props)
    except Exception:  # noqa: BLE001 — 白名单外一律拒绝
        # 不回显收到了什么：那正是不该被记录、也不该被回声出去的东西。
        # 这个 code **不是**用户可见的失败（前端的 captureTelemetry 把一切吞掉，
        # 界面上永远看不到它），所以按 API 段首的约定它没有、也不需要 i18n 文案；
        # 它的用处是让开发者和用例分清「被白名单拒了」与「请求本身畸形」。
        return jsonify({"error": "事件或属性不在白名单内", "code": "telemetry_rejected"}), 400
    accepted = engine_telemetry.capture(event, props)
    return jsonify({"accepted": accepted})


@app.put("/api/ai/endpoints")
def api_ai_endpoint_save():
    """新增/更新一个第三方接口。api_key 留空 = 保留原值（界面不回显密钥）。"""
    body = request.get_json(force=True)
    if not str(body.get("label") or body.get("id") or "").strip():
        return jsonify({"error": "缺少名称", "code": "name_missing"}), 400
    before = engine_ai_providers.list_providers()
    prev = next((p for p in before if p.get("id") == str(body.get("id") or "")), None)
    if (
        prev is not None
        and not str(body.get("api_key") or "").strip()
        and body.get("base_url") is not None
        and engine_ai_catalog.origin_of(str(body.get("base_url") or ""))
        != engine_ai_catalog.origin_of(str(prev.get("base_url") or ""))
    ):
        # Key 留空 = 沿用已存的 Key：换了来源就不许沿用（否则存完的探测 / 之后每次任务都把旧 Key 发给新主机；
        # 与 POST /api/ai/connections、型号清单同一条 key_origin_mismatch 规矩，Codex #1965 P1）
        return _connection_error(engine_ai_connections._invalid("key_origin_mismatch"))
    try:
        after = engine_ai_providers.save(body)
    except (ValueError, OSError) as exc:
        return jsonify(
            {"error": str(exc), "code": "endpoint_save_failed", "params": {"reason": str(exc)}}
        ), 400
    # 自填地址：存完补一次对话协议探测（与 POST /api/ai/connections 同一套）；失败照样已保存
    engine_ai_connections.probe_after_endpoint_save(
        before, after, key_sent=bool(str(body.get("api_key") or "").strip())
    )
    engine_ai.invalidate_capabilities()
    return jsonify(engine_ai.capabilities(refresh=True))


@app.delete("/api/ai/endpoints/<pid>")
def api_ai_endpoint_delete(pid):
    engine_ai_providers.delete(pid)
    return jsonify(engine_ai.capabilities(refresh=True))


@app.post("/api/ai/endpoints/<pid>/migrate")
def api_ai_endpoint_migrate(pid):
    """已存的旧 codex(chat) 接口一步迁移：DeepSeek 原地改 Responses，百炼等改由 Claude Code 接入。"""
    try:
        engine_ai_providers.migrate(pid)
    except (ValueError, OSError) as exc:
        return jsonify(
            {"error": str(exc), "code": "endpoint_invalid", "params": {"reason": str(exc)}}
        ), 400
    return jsonify(engine_ai.capabilities(refresh=True))


@app.post("/api/ai/endpoints/models")
def api_ai_endpoint_models():
    """「从服务商获取」型号：对一条接口 `GET {base_url}/v1/models`（5 s 超时，成功结果缓存一天）。

    只在用户点按钮时调用，设置页渲染不碰网络。`id` 指向已存接口时缺的 `base_url` / `api_key`
    用已存值补；永远 200：拿不到就 `source: "none"` + 原因码，界面退回预设 / 手填的型号。"""
    body = request.get_json(force=True, silent=True) or {}
    if not isinstance(body, dict):
        body = {}
    out = engine_ai_providers.live_models(
        str(body.get("id") or "") or None,
        str(body.get("base_url") or "") or None,
        str(body.get("api_key") or "") or None,
        refresh=bool(body.get("refresh")),
    )
    resp = jsonify(out)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.post("/api/ai/oauth/<provider>/start")
def api_ai_oauth_start(provider):
    """账号登录（设备码 OAuth，ADR 0146）：发起设备授权，返回 user_code 与授权网址。没有自有 client_id 的厂商 400。"""
    body = request.get_json(silent=True) or {}
    region = body.get("region") if isinstance(body.get("region"), str) else None
    try:
        return jsonify(engine_ai_oauth.start(provider, region))
    except engine_ai_oauth.OAuthError as exc:
        if exc.code == "oauth_unavailable":
            return jsonify({"error": "该厂商暂不支持账号登录", "code": "oauth_unavailable"}), 400
        return jsonify({"error": "无法发起账号登录", "code": "oauth_start_failed"}), 502


@app.get("/api/ai/oauth/flows/<flow_id>")
def api_ai_oauth_flow(flow_id):
    flow = engine_ai_oauth.status(flow_id)
    if flow is None:
        return jsonify({"error": "登录流程不存在", "code": "oauth_flow_not_found"}), 404
    resp = jsonify(flow)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.post("/api/ai/oauth/flows/<flow_id>/cancel")
def api_ai_oauth_cancel(flow_id):
    flow = engine_ai_oauth.cancel(flow_id)
    if flow is None:
        return jsonify({"error": "登录流程不存在", "code": "oauth_flow_not_found"}), 404
    return jsonify(flow)


# ------------------------- Sign in with ChatGPT（ADR 0209；开关 `TAVOTTO_EXPERIMENTAL_SIWC` 关时一律 404） -------------------------
#: 登录失败原因码 → 稳定错误码（文案在前端 errors.json）
def _siwc_error(exc: "engine_siwc_login.LoginError"):
    if exc.code == "disabled":
        return jsonify({"error": "Sign in with ChatGPT 未开启", "code": "siwc_disabled"}), 404
    if exc.code == "port_unavailable":
        return jsonify({"error": "本机回调端口起不来", "code": "siwc_port_unavailable"}), 503
    return jsonify(
        {"error": "ChatGPT 登录失败", "code": "siwc_login_failed", "params": {"reason": exc.code}}
    ), 502


def _siwc_start(new_account: bool):
    try:
        flow = engine_siwc_login.start(new_account=new_account)
    except engine_siwc_login.LoginError as exc:
        return _siwc_error(exc)
    resp = jsonify({"ok": True, "flow_id": flow["flow_id"], "flow": flow})
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.post("/api/ai/siwc/login")
def api_ai_siwc_login():
    """发起 ChatGPT 登录：返回 `flow`（带 `authorize_url`，前端用系统浏览器打开）；进度轮询 `GET /api/ai/siwc/flows/<id>`。
    body 可选 `{new_account: true}` = 换一个账号（首次注册），缺省 = 再次登录上次的账号。回调由一次性本机监听器接收（不是 Flask 路由）。"""
    body = request.get_json(silent=True)
    return _siwc_start(bool(isinstance(body, dict) and body.get("new_account") is True))


@app.get("/api/ai/siwc/flows/<flow_id>")
def api_ai_siwc_flow(flow_id):
    flow = engine_siwc_login.status(flow_id)
    if flow is None:
        return jsonify({"error": "登录流程不存在", "code": "oauth_flow_not_found"}), 404
    if flow["state"] in ("signed_in", "plan_disabled"):
        engine_ai.invalidate_capabilities()
    resp = jsonify(flow)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.post("/api/ai/siwc/flows/<flow_id>/cancel")
def api_ai_siwc_cancel(flow_id):
    flow = engine_siwc_login.cancel(flow_id)
    if flow is None:
        return jsonify({"error": "登录流程不存在", "code": "oauth_flow_not_found"}), 404
    return jsonify(flow)


@app.post("/api/ai/siwc/codex-fallback")
def api_ai_siwc_codex_fallback():
    """ChatGPT 登录失败的选择题里点了「改用 Codex 登录」：记下来，之后列出 Codex 登录与 `sub:codex` 连接（登录本身仍走
    `POST /api/ai/agents/codex/login`）。只写一个布尔设置，不碰任何凭据。"""
    engine_ai_connections.set_codex_fallback()
    engine_ai.invalidate_capabilities()
    return jsonify({"ok": True})


@app.post("/api/ai/siwc/models/refresh")
def api_ai_siwc_models_refresh():
    """用当前账号重取一次型号清单（联网）。"""
    try:
        engine_siwc_login.refresh_models()
    except engine_siwc_login.LoginError as exc:
        return _siwc_error(exc)
    engine_ai.invalidate_capabilities()
    return jsonify(engine_ai.capabilities(refresh=True))


# ------------------------- 「连接 AI」（接口约定 2026-10-24；视图见 engine/ai_connections.py） -------------------------
def _connection_error(exc: "engine_ai_connections.ConnectionRefused"):
    return jsonify({"error": exc.code, "code": exc.code, "params": exc.params}), exc.status


def _apply_connection(body: dict, agent: str, model: str | None, endpoint_id):
    """改图 / 转换请求里的新字段 `connection`（AiConnection.id）：直接解析到那条 provider 与路由（订阅 → CLI；Key / 账号登录 →
    CLI + 注入或内置），不看 `ai.active_provider`；旧的 `agent` / `endpoint` 字段在没带它时照旧。放在去重**之后**（可变判断）。
    → `(agent, model, endpoint_id, 被拒时的响应 | None)`。"""
    if body.get("connection") is None:
        return agent, model, endpoint_id, None
    cid = body["connection"]
    if not isinstance(cid, str):
        abort(400)
    try:
        agent, picked = engine_ai.resolve_connection(cid)
    except engine_ai_connections.ConnectionRefused as exc:
        LOG.warning("AI 任务被拒: 连接解析失败 (%s)", exc.code)
        return agent, model, endpoint_id, _connection_error(exc)
    endpoint_id = picked["id"] if picked else ""  # "" = 明确用官方登录态（不是「没指定」）
    if picked is not None and not model:
        model = str(picked.get("default_model") or "").strip() or None
    return agent, model, endpoint_id, None


def _connection_view(cid: str, fetch_error: str | None = None) -> dict:
    """一条 Key 连接的当前视图（重新读能力表）；试取型号清单失败的那次原因码叠在 `ready` 上变成 `error`（对话探测已通过时，只有 Key 被拒才算）。"""
    engine_ai.invalidate_capabilities()
    conn = next(c for c in engine_ai.capabilities(refresh=True)["connections"] if c["id"] == cid)
    return engine_ai_connections.overlay_fetch_error(conn, fetch_error)


@app.post("/api/ai/connections")
def api_ai_connection_add():
    """连一个 Key 类 AI。body：`{vendor, api_key, base_url?, model?, models?, label?, wire?, id?}`（`models` = 额外型号列表，≤50 项；`custom` 必须有 `base_url`；`wire` 可选：
    缺省 / `auto` = 保存时探测对话协议，`anthropic` | `openai-responses` | `openai-chat` 也会探测，没通过就换探测到能通的；带已存在的 `id` = 换这条的 Key / 型号）。
    保存前试取一次型号清单、保存后探测一次对话协议（一条很短的测试请求），都失败也保存，但返回的连接 `state="error"` 并带原因码 `error`
    （探测全不通 = `endpoint_unusable` + `error_reason`）。返回 `{ok, connection, probe}`；**密钥不回传**。"""
    body = request.get_json(silent=True)
    try:
        cid, fetch_error, probe = engine_ai_connections.add_connection(body)
    except engine_ai_connections.ConnectionRefused as exc:
        return _connection_error(exc)
    except (ValueError, OSError) as exc:
        return jsonify(
            {"error": str(exc), "code": "endpoint_save_failed", "params": {"reason": str(exc)}}
        ), 400
    resp = jsonify({"ok": True, "connection": _connection_view(cid, fetch_error), "probe": probe})
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.post("/api/ai/connections/<cid>/check")
def api_ai_connection_check(cid):
    """重新检查一条 Key 连接：再探测一次对话协议（会联网，≤ 30 s），更新记录。返回 `{ok, connection, probe}`；
    订阅 / 账号登录类或不存在 → 404 `connection_not_found`。"""
    try:
        probe = engine_ai_connections.check_connection(cid)
    except engine_ai_connections.ConnectionRefused as exc:
        return _connection_error(exc)
    except (ValueError, OSError) as exc:
        return jsonify(
            {"error": str(exc), "code": "endpoint_save_failed", "params": {"reason": str(exc)}}
        ), 400
    resp = jsonify({"ok": True, "connection": _connection_view(cid), "probe": probe})
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.delete("/api/ai/connections/<cid>")
def api_ai_connection_delete(cid):
    """断开一条 Key / 账号登录类连接（订阅类不可删，只能在对应的命令行里退出）。"""
    try:
        extra = engine_ai_connections.delete_connection(cid) or {}
    except engine_ai_connections.ConnectionRefused as exc:
        return _connection_error(exc)
    engine_ai.invalidate_capabilities()
    return jsonify({"ok": True, **extra})


@app.post("/api/ai/connections/<cid>/login")
def api_ai_connection_login(cid):
    """订阅类 → 该 CLI 的官方登录命令（沿用 `start_login`，进度轮询 `GET /api/ai/agents/<agent>/login`）；
    账号登录类 → 设备码流程（沿用 `engine/ai_oauth.py`，返回 `flow_id`，进度轮询 `GET /api/ai/oauth/flows/<flow_id>`）。"""
    try:
        kind, target = engine_ai_connections.login_target(cid)
    except engine_ai_connections.ConnectionRefused as exc:
        return _connection_error(exc)
    if kind == "cli":
        try:
            return jsonify({"ok": True, **engine_ai.start_login(target)})
        except engine_ai.AgentError as exc:
            return _agent_error(exc)
    if kind == "siwc":
        return _siwc_start(False)
    body = request.get_json(silent=True)
    region = body.get("region") if isinstance(body, dict) else None
    try:
        flow = engine_ai_oauth.start(target, region if isinstance(region, str) else None)
    except engine_ai_oauth.OAuthError as exc:
        if exc.code == "oauth_unavailable":
            return jsonify({"error": "该厂商暂不支持账号登录", "code": "oauth_unavailable"}), 400
        return jsonify({"error": "无法发起账号登录", "code": "oauth_start_failed"}), 502
    return jsonify({"ok": True, "flow_id": flow["flow_id"], "flow": flow})


@app.post("/api/ai/endpoints/<pid>/logout")
def api_ai_endpoint_logout(pid):
    """退出账号登录：只删这条记录里的令牌（记录与模型设置保留）。"""
    try:
        engine_ai_oauth.logout(pid)
    except (ValueError, OSError) as exc:
        return jsonify(
            {"error": str(exc), "code": "endpoint_invalid", "params": {"reason": str(exc)}}
        ), 400
    return jsonify(engine_ai.capabilities(refresh=True))


@app.post("/api/ai/endpoints/active")
def api_ai_endpoint_active():
    """选中某个 agent 当前使用的接口；id 为空字符串 = 回到 CLI 自带登录态。"""
    body = request.get_json(force=True)
    try:
        engine_ai_providers.set_active(str(body.get("agent") or ""), body.get("id") or None)
    except ValueError as exc:
        return jsonify(
            {"error": str(exc), "code": "endpoint_invalid", "params": {"reason": str(exc)}}
        ), 400
    return jsonify(engine_ai.capabilities(refresh=True))


_CLIENT_REQUEST_ID = re.compile(r"[A-Za-z0-9_-]{8,64}")


def _valid_client_request_id(value) -> bool:
    return isinstance(value, str) and _CLIENT_REQUEST_ID.fullmatch(value) is not None


@app.post("/api/ai/run")
def api_ai_run():
    """启动 codex / claude 对某脚本面板的深度修改。

    **明确拒绝**（任何 4xx / 5xx 响应或 abort）时，后端自己把这个 rid 的待确认行删掉——账本行的删除只发生在后端事务里，
    客户端不单方面 DELETE（它的 DELETE 可能失败，旧行之后被还原成「未确认」，而新 rid 已经执行过）。"""
    body = request.get_json(silent=True) or {}
    rid = body.get("client_request_id") if isinstance(body, dict) else None
    engine_ai.reset_spawn_mark()
    try:
        resp = app.make_response(_ai_run_impl())
    except HTTPException as exc:
        if engine_ai.spawn_started():
            return _post_spawn_unresolved(exc)
        if not _drop_rejected_pending(rid):
            return _unresolved_response()
        raise
    except Exception as exc:
        # spawn **之前**的非 HTTP 异常（例如 record_start 抛 OperationalError）：全局处理器会把它转成 500，前端当成明确拒绝、
        # 换新 rid 重发——旧 rid 的账本行必须在这里由后端删掉。删除本身也失败了（SQLite 锁住 / 磁盘满）就**不能**再回
        # 「明确拒绝」：账本行还在，换新 rid 之后它会被还原、同一条指令执行两次——回 503 `ai_request_unresolved`（不确定）
        if engine_ai.spawn_started():
            return _post_spawn_unresolved(exc)
        if not _drop_rejected_pending(rid):
            return _unresolved_response()
        raise
    if resp.status_code >= 400:
        if engine_ai.spawn_started():
            return _post_spawn_unresolved(None, status=resp.status_code)
        if not _drop_rejected_pending(rid):
            return _unresolved_response()
    return resp


def _post_spawn_unresolved(exc, status=None):
    """进程已经起来之后的任何失败（HTTPException / 任意异常 / ≥400 响应）：那条指令可能正在改脚本，**不是**明确拒绝——
    前端对除 `ai_request_unresolved` 之外的带码 5xx 一律当明确拒绝、换新 rid 重发，同一条修改就执行两次。
    一律回 503 `ai_request_unresolved`（前端保持同一个 rid、按「未知」对账），账本行绝不删。只记日志（不含提示词 / 脚本内容）。"""
    # 日志里**没有** rid（docs/rules/backend/ai-agent-bridge.md：请求 id 不进日志 / 诊断输出）也没有异常消息（消息里可能带 rid、
    # 路径或提示词）：只留异常类型名与调用栈帧（文件:行:函数），足够定位
    if exc is not None:
        frames = "".join(traceback.format_list(traceback.extract_tb(exc.__traceback__)))
        LOG.error("AI 任务已启动但随后出错: %s\n%s", type(exc).__name__, frames)
    else:
        LOG.error("AI 任务已启动但响应为 %s", status)
    return _unresolved_response()


def _unresolved_response():
    return jsonify(
        {"error": "这条请求的状态暂时无法确认", "code": "ai_request_unresolved", "params": {}}
    ), 503


def _drop_rejected_pending(rid) -> bool:
    """删掉被明确拒绝的 rid 的待确认行。回 `True` = 删干净了（或本来就没有 / 没带 rid）；`False` = 删失败了，
    账本行可能还在——调用方不能再把这次拒绝说成「明确拒绝」。"""
    if not isinstance(rid, str) or not _valid_client_request_id(rid):
        return True
    try:
        engine_ai_history.drop_rejected_pending(str(require_project().resolve()), rid)
        return True
    except Exception:  # noqa: BLE001
        LOG.warning("清除被拒绝请求的待确认行失败", exc_info=True)
        return False


def _ai_run_impl():
    body = request.get_json(force=True)
    agent = body.get("agent", "codex")
    prompt = (body.get("prompt") or "").strip()
    if not prompt:
        abort(400)
    # 前端点发送时生成的请求 id：同 (项目, id) 再 POST 返回既有会话、不再 spawn。
    # 老前端不带 → None，行为不变。格式不对一律 400，不静默当作「没带」（那会让去重悄悄失效）。
    request_id = body.get("client_request_id")
    if request_id is not None and not _valid_client_request_id(request_id):
        abort(400)
    if request_id:
        # **先去重、后解析面板 / 注册表**：这两样是可变目标。原请求登记之后输出文件或注册表映射变了，同 id 的重发若先走
        # 校验就会 404——前端把 404 当「明确拒绝」、删掉账本后换新 id 重发，同一条修改执行两次
        known = engine_ai.find_request(str(require_project().resolve()), request_id)
        if known is not None and known["status"] == engine_ai.REQUEST_SUPERSEDED:
            # 这个 rid 已被新指令取代（`supersedes` 的墓碑预留）：明确拒绝，不 spawn，也不是「重复」
            return _agent_error(engine_ai.AgentError("ai_request_superseded"))
        if known is not None:
            LOG.info("AI 任务请求重复，返回既有会话（session %s）", known["session"])
            return jsonify(
                {"session": known["session"], "script": known.get("script") or "", "deduped": True}
            )
    panel_id = body.get("id", "")
    if engine_runtimeasset.is_runtime_id(panel_id):
        # runtime 面板（「运行脚本」捕获的图，ADR 0013）：fileId 是不透明的 asset id，不是磁盘路径——
        # 按注册表正向重算出 (script, stem)，之后与磁盘面板同一条路
        info = _resolve_runtime_asset(panel_id)
        if info is None:
            return _runtime_asset_unknown(panel_id)
        disk_stem = info["stem"]
        # 这张图当初的运行配置（与 `_resolve_engine_worker` 画它用的同一份），不是项目此刻的默认配置；
        # 本机没有就抛 RunConfigError → 409，不回落成别的参数
        run = engine_runtimeasset.run_selection(str(require_project()), info)
        selection = lambda: run  # noqa: E731
    else:
        selection = None
        try:
            path = safe_resolve(panel_id)
        except NotFound:
            # 画布上这张图的文件不在项目里了（移走 / 改名 / 删掉）：带码回，前端出「刷新项目」，不是一句光秃秃的 HTTP 404
            return jsonify(
                {"error": "这张图的文件找不到了", "code": "ai_panel_file_missing", "params": {}}
            ), 404
        disk_stem, info = _disk_panel(path)
    if info is None:
        return jsonify(
            {"error": "该面板不可参数化（没有对应脚本）", "code": "not_parameterizable"}
        ), 404
    context = {
        "stem": disk_stem,
        "gid": body.get("gid"),
        "label": body.get("label"),
        "overrides": body.get("overrides"),
        "scope": body.get("scope"),
        "target": body.get("target"),
        "canvas": body.get("canvas"),
        # 项目按期刊检查时前端给的期刊要求摘要；形状由 `ai_prompt_pack.journal_context` 把关，不对就整段不写
        "journal": body.get("journal"),
    }
    ctx = current_ctx()
    agent, model, endpoint_id, refused = _apply_connection(
        body, agent, body.get("model") or None, body.get("endpoint")
    )
    if refused is not None:
        return refused
    try:
        sid = engine_ai.run(
            agent,
            info["script"],
            prompt,
            str(ctx.path),
            context=context,
            # 事件带上发起它的项目：SSE 是全进程一条流，切到 B 的标签页不许接 A 的任务的话（#589）
            # 带上请求 id：前端按它认领早于 HTTP 响应到达的事件
            on_event=lambda event, data: sse_publish(
                event,
                {**data, "pj": ctx.id, **({"client_request_id": request_id} if request_id else {})},
            ),
            client_request_id=request_id,
            model=model,
            effort=body.get("effort") or None,
            endpoint_id=endpoint_id,
            # 文件变了就接统一刷新（reason=ai），在 ai.done 之前做完（ADR 0041）
            on_changed=lambda script: _after_ai_change(ctx, script),
            task_hooks=_ai_task_hooks(ctx, info["script"], info["entry"], selection),
            # 用户附的参考图（ADR 0175）：只是暂存 id，图片本身早已经由 `/api/ai/attachments` 上传；不附图时恒为空
            attachments=engine_ai_attachments.valid_ids(body.get("attachments")),
        )
    except engine_ai.DuplicateRequest as dup:
        # 同一条请求已经登记过：返回既有会话，不 spawn、不重复记遥测
        LOG.info("AI 任务请求重复，返回既有会话（session %s）", dup.sid)
        return jsonify({"session": dup.sid, "script": info["script"], "deduped": True})
    except engine_ai.AgentError as exc:
        # 未知 / 未安装 / 被用户在 Tavotto 里关掉——前端本该已经过滤掉，
        # 但这个端点可以被直接调，判据只有一份、在后端
        LOG.warning("AI 任务被拒: %s (%s)", agent, exc.code)
        return _agent_error(exc)
    except RuntimeError as exc:
        LOG.error("AI 任务启动失败: %s %s: %s", agent, info["script"], exc)
        return jsonify(
            {"error": str(exc), "code": "ai_start_failed", "params": {"reason": str(exc)}}
        ), 500
    LOG.info("AI 任务启动: %s %s（session %s）", agent, info["script"], sid)
    # **只在会话真的起来之后**记一条，且只记用了哪个 agent。
    # 提示词、脚本、stem、gid、label、target、画布名、会话 id ——一个都不发；
    # agent 走枚举白名单，用户自定义的名字落成 "other" 而不是原样透出。
    # **白名单取自遥测自己的 EVENTS 表**，不是注册表：注册表一加第三个
    # Agent，「在注册表里」就恒真，那个 id 会被原样透出，而 capture() 只收
    # 表里那几个值——结果是那个 Agent 的调用被静默丢弃，「加个适配器就完事」
    # 当场破功。取表里的枚举，不认识的一律落成 "other"。
    allowed = engine_telemetry.EVENTS["ai_assistant_invoked"]["agent"]["values"]
    engine_telemetry.capture(
        "ai_assistant_invoked", {"agent": agent if agent in allowed else "other"}
    )
    return jsonify({"session": sid, "script": info["script"]})


@app.post("/api/ai/attachments")
def api_ai_attachment_stage():
    """暂存一个用户附的文件（ADR 0175，请求体就是文件字节，`?name=` 是原文件名）：→ `{id, kind, mime, bytes, width, height, name}`。
    图片前端先缩到 ≤ 4 MiB 再传；这里按魔数再核一遍，过大 = 413 带稳定码。过会话认证，同其它 `/api/ai/*`。"""
    raw = request.get_data(cache=False, as_text=False) or b""
    if len(raw) > engine_ai_attachments.MAX_FILE_BYTES:
        return jsonify({"error": "文件过大", "code": "attachment_too_large", "params": {}}), 413
    try:
        return jsonify(engine_ai_attachments.stage(raw, request.args.get("name", "")))
    except engine_ai_attachments.AttachmentError as exc:
        # 每个 code 字面量写出、带中文原文回退（test_error_codes 逐个核对两种语言都有文案）
        if exc.code == "attachment_too_large":
            return jsonify({"error": "文件过大", "code": "attachment_too_large", "params": {}}), 413
        if exc.code == "attachment_empty":
            return jsonify({"error": "文件是空的", "code": "attachment_empty", "params": {}}), 400
        return jsonify({"error": "这个文件附不上", "code": "attachment_invalid", "params": {}}), 400


@app.delete("/api/ai/attachments/<rid>")
def api_ai_attachment_discard(rid):
    """用户把附的图去掉：删暂存。幂等（已经没了也回 ok）。"""
    engine_ai_attachments.discard(rid)
    return jsonify({"ok": True})


# --- 「生成可编辑版本」（ADR 0143）：位图库画的图 → 改图助手另写一份 Matplotlib 版**新**脚本，原脚本不动 -------
_CONVERT_PROMPT = "生成可编辑的 Matplotlib 版本（{library}）"
_CONVERT_SOURCE_LABELS = {"r": "R", "matlab": "MATLAB"}


def _convert_error(exc: "engine_ai_convert.ConvertError"):
    return jsonify({"error": exc.code, "code": exc.code, "params": {}}), exc.status


def _convert_runner(
    ctx: "ProjectCtx",
    source_script: str,
    *,
    with_manifests: bool = False,
    entry: str | None = None,
    selection=None,
    snapshot: tuple[list, int, str] | None = None,
):
    """校验运行（注入 `ai_convert`）：走现有 probe 路径，**用户同一解释器 / 同一路由**；返回前退役它起的 worker。

    `selection` 同 `_ai_task_hooks`：给了就用它（runtime 面板当初那份运行配置），不给按项目默认配置。"""

    def current_run():
        if selection is not None:
            return selection()
        try:
            return engine_runconfig.default_selection(ctx.path, source_script)
        except Exception:  # noqa: BLE001 —— 配置读不出来就按不带参数跑
            return None

    def runner(
        figures_dir: str,
        rel: str,
        write_roots: tuple[str, ...] | None = None,
        *,
        with_images: bool = False,
    ) -> dict:
        # `write_roots`：写入根绊线（ADR 0141 / 0143）——候选只许写候选目录（与 worker 基础设施目录），写项目文件在事件发生时失败
        roots_kw = {"write_roots": tuple(write_roots)} if write_roots else {}
        run = current_run()
        run_kw = {"run": run} if run is not None else {}
        # Validate the primary entry used by discovery/reopening. Generic probing
        # may try a helper after main fails; a helper's figure cannot certify the
        # complete converted script or hide its original execution error.
        entries = (
            [entry]
            if entry
            else engine_probe.entry_candidates(
                figures_dir,
                rel,
                # 影子脚本（ADR 0143 修订）：候选字节在候选目录、项目里没有这个文件
                source=engine_shadowscript.lookup(
                    figures_dir, rel, engine_execspec.write_roots_key(write_roots)
                )
                if write_roots
                else None,
            )[:1]
        )
        result = engine_probe.probe(figures_dir, rel, entries=entries, **run_kw, **roots_kw)
        try:
            if result.get("error"):
                err = result["error"]
                cause = (err.get("params") or {}).get("worker_code")
                module = (err.get("params") or {}).get("module")
                return {
                    "error": {
                        "code": err.get("code"),
                        "message": err.get("message"),
                        **({"cause": cause} if cause else {}),
                        # 缺依赖点名的模块（结构化字段）：转换的依赖决定据此并入计划，不解析文案
                        **({"module": module} if isinstance(module, str) and module else {}),
                        **(
                            {"write_violation": err["params"]["write_violation"]}
                            if isinstance((err.get("params") or {}).get("write_violation"), dict)
                            else {}
                        ),
                    }
                }
            stems = list(result.get("stems") or [])
            # An edit retains its source-owned outputs; a conversion owns new ones.
            owner = source_script if with_manifests else rel
            conflicts = engine_probe._live_stem_conflicts(figures_dir, owner, stems)
            if conflicts:
                return {
                    "error": {
                        "code": engine_probe.ERROR_STEM_CONFLICT,
                        "message": "Converted outputs still belong to another script; choose independent output names.",
                    }
                }
            descs = result.get("descriptors") or []
            size = descs[0].get("size_mm") if descs and isinstance(descs[0], dict) else None
            svg = None
            images = []
            worker = engine_pool.peek(rel, figures_dir, **run_kw, **roots_kw) if stems else None
            if worker is not None:
                try:
                    p = Path(
                        engine_figcapture.usable_preview_path(worker.out_dir, stems[0], ".svg")
                    )
                    if p.is_file() and p.stat().st_size <= engine_ai_convert.PREVIEW_MAX_BYTES:
                        svg = p.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    svg = None
            if worker is not None and with_images:
                from .engine.agent_runner import media

                total = 0
                for index, stem in enumerate(stems[: media.MAX_CHECK_IMAGES]):
                    try:
                        p = Path(worker.render_png(stem, 1000))
                        if (
                            not p.is_file()
                            or p.is_symlink()
                            or p.stat().st_size > media.MAX_IMAGE_BYTES
                        ):
                            continue
                        with p.open("rb") as handle:
                            raw = handle.read(media.MAX_IMAGE_BYTES + 1)
                        if total + len(raw) > media.MAX_CHECK_BYTES:
                            break
                        img = media.from_bytes(raw, f"Captured figure {index + 1}: {stem}")
                        if img is not None:
                            images.append(img.as_dict())
                            total += len(raw)
                    except Exception:  # noqa: BLE001 - failed live rendering cannot pass a visual check
                        return {
                            "error": {
                                "code": "preview_render_failed",
                                "message": f"Captured figure {index + 1} could not be rendered as an image.",
                            }
                        }
            out = {
                "stems": stems,
                "size_mm": size,
                "svg": svg,
                "images": images,
                "partial": result.get("partial", False),
                "failed_figures": result.get("failed_figures") or [],
                "dropped_figures": result.get("dropped_figures", 0),
                # Only the conversion runner consumes these project-relative
                # attempts; an older worker or absent ledger stays unknown.
                "redirected_write_attempts": getattr(
                    worker, "last_build_redirected_write_attempts", None
                ),
                "sandbox_files": getattr(worker, "last_build_sandbox_files", None),
                "inputs_read": getattr(worker, "last_build_inputs_read", None),
            }
            if with_manifests and worker is not None:
                out["source_sha256"] = getattr(worker, "last_build_source_sha256", None)
                mans = {}
                for stem in stems:
                    try:
                        mans[stem] = json.loads(
                            Path(
                                engine_figcapture.usable_preview_path(worker.out_dir, stem, ".json")
                            ).read_text(encoding="utf-8")
                        )
                    except (OSError, ValueError):
                        continue
                out["manifests"] = mans
            if snapshot is not None and worker is not None and stems:
                # 修改方案（ADR 0206 PR 6）：在这个候选的 worker 上先套用户的 override（B0）再出图，与「改前」同口径同宽度；
                # 出不来就整条校验算失败（卡上不能缺「改后」的图）
                patches, width, want = snapshot
                try:
                    out["snapshot"] = worker.preview_png_snapshot(
                        want if want in stems else stems[0], patches, width
                    )
                except Exception:  # noqa: BLE001
                    return {
                        "error": {
                            "code": "preview_render_failed",
                            "message": "The candidate could not be rendered with the current overrides.",
                        }
                    }
            return out
        finally:
            try:
                engine_pool.invalidate(
                    rel, figures_dir, run or None, only_run=True, force=True, **roots_kw
                )
            except Exception:  # noqa: BLE001 —— 退役失败不改变校验结论；池会按 LRU 淘汰
                LOG.warning("转换校验后的 worker 退役失败", exc_info=True)

    def force_cancel(
        figures_dir: str, rel: str, write_roots: tuple[str, ...] | None = None
    ) -> bool:
        """运行中取消：同键（同一份 run / write_roots）硬杀在跑的探测 worker，`runner` 里阻塞的 probe 随即读到 EOF 返回。"""
        run = current_run()
        run_kw = {"run": run} if run is not None else {}
        roots_kw = {"write_roots": tuple(write_roots)} if write_roots else {}
        return engine_pool.force_cancel(rel, figures_dir, **run_kw, **roots_kw)

    runner.force_cancel = force_cancel  # type: ignore[attr-defined]
    runner.requires_source_identity = with_manifests  # type: ignore[attr-defined]

    def with_images(figures_dir, rel, write_roots):
        return runner(figures_dir, rel, write_roots, with_images=True)

    with_images.force_cancel = force_cancel
    runner.with_images = with_images

    def runtime_hint():
        # Planning evidence only: do not launch Python, adopt an environment or
        # confuse the CLI's ambient `python` with the project's validation worker.
        selected = engine_pool.peek_worker_python(ctx.path)
        return (
            {"python": selected[0], "source": selected[1], "verified": False}
            if selected is not None
            else {"status": "not_selected", "verified": False}
        )

    runner.runtime_hint = runtime_hint
    return runner


@app.post("/api/ai/convert")
def api_ai_convert():
    """启动「生成可编辑版本」。body：`{script, library?, source_language?, path?, agent?, client_request_id?, model?, effort?, endpoint?}`。

    `source_language` 缺省 `python`：`script` 是项目内的 `.py`、`library` 必填且取 `rasterhint.LIBRARIES`。`r` / `matlab`
    （ADR 0143 修订）：`script` 是 `.R` / `.r` / `.m` 纯文本脚本、`library` 必须缺省，后端用 `sourcelang.detect` 复核文件内容与声明
    一致（对不上 400 `convert_source_language_mismatch`，不猜）；Tavotto 不运行 R / MATLAB。`path` 是原输出图的项目相对路径
    （D 的 `no_figure_hint.path`，或 R / MATLAB 脚本旁已有的原图，可缺）。原脚本此后一个字节也不会被这个会话改写；Agent 只写候选工作区里的一个新文件。"""
    if not engine_ai_convert.enabled():
        return jsonify({"error": "convert_disabled", "code": "convert_disabled", "params": {}}), 404
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        abort(400)
    ctx = current_ctx()
    script = body.get("script")
    library = body.get("library")
    language = body.get("source_language", engine_sourcelang.PYTHON)
    agent = body.get("agent") or "codex"
    request_id = body.get("client_request_id")
    foreign = language in engine_sourcelang.FOREIGN
    if (
        not isinstance(script, str)
        or language not in engine_sourcelang.LANGUAGES
        # python：`.py` + 必有位图库；r / matlab：库必须缺省（它们没有“位图库出的图”这回事），后缀由下面的内容复核定
        or (
            not foreign
            and (not script.endswith(".py") or library not in engine_rasterhint.LIBRARIES)
        )
        or (foreign and library is not None)
        or not isinstance(agent, str)
        or (request_id is not None and not _valid_client_request_id(request_id))
    ):
        abort(400)
    real = engine_projectenv.contained_path(ctx.path, script)
    if real is None or not Path(real).is_file():
        return jsonify(
            {"error": "script_not_found", "code": "script_not_found", "params": {"script": script}}
        ), 404
    if foreign and engine_sourcelang.detect_file(real) != language:
        return jsonify(
            {
                "error": "convert_source_language_mismatch",
                "code": "convert_source_language_mismatch",
                "params": {"script": script},
            }
        ), 400
    rel = Path(os.path.relpath(real, os.path.realpath(ctx.path))).as_posix()
    original = body.get("path")
    try:
        reference_files = engine_ai_convert.convertcontext.selected_paths(
            Path(ctx.path), body.get("reference_files")
        )
    except ValueError:
        return jsonify(
            {
                "error": "convert_reference_invalid",
                "code": "convert_reference_invalid",
                "params": {},
            }
        ), 400
    original_rel = None
    if isinstance(original, str) and original:
        got = engine_projectenv.contained_path(ctx.path, original)
        if got is not None and Path(got).is_file():
            original_rel = Path(os.path.relpath(got, os.path.realpath(ctx.path))).as_posix()
    if foreign and original_rel is None and not original:
        # R / MATLAB 不被运行：请求没指认原图时，用脚本旁同名的位图（`fig.R` → `fig.png`）当对照
        near = engine_ai_convert.sibling_original(Path(real))
        got = engine_projectenv.contained_path(ctx.path, str(near)) if near is not None else None
        if got is not None and Path(got).is_file():
            original_rel = Path(os.path.relpath(got, os.path.realpath(ctx.path))).as_posix()
    agent, model, endpoint_id, refused = _apply_connection(
        body, agent, body.get("model") or None, body.get("endpoint")
    )
    if refused is not None:
        return refused
    engine_convertwrite.note_port(request.environ.get("SERVER_PORT"))
    try:
        sid = engine_ai.run(
            agent,
            rel,
            _CONVERT_PROMPT.format(
                library=_CONVERT_SOURCE_LABELS[language] if foreign else library
            ),
            str(ctx.path),
            on_event=lambda event, data: sse_publish(
                event,
                {**data, "pj": ctx.id, **({"client_request_id": request_id} if request_id else {})},
            ),
            client_request_id=request_id,
            model=model,
            effort=body.get("effort") or None,
            endpoint_id=endpoint_id,
            task_hooks={
                "runner": _convert_runner(ctx, rel),
                # Every source can introduce Python dependencies. Reuse the same
                # environment/consent policy and resumable candidate for all of them.
                "deps": engine_convertdeps.ensure,
            },
            convert={
                "library": library,
                "source_language": language,
                "original_rel": original_rel,
                **({"reference_files": reference_files} if reference_files else {}),
            },
        )
    except engine_ai.DuplicateRequest as dup:
        return jsonify({"session": dup.sid, "script": rel, "deduped": True})
    except engine_ai_convert.ConvertError as exc:
        # 候选工作区建不出来（如 Windows 路径过长）：稳定码，前端按码出一句话卡片
        LOG.warning("转换任务没能开始: %s %s (%s)", agent, rel, exc.code)
        return _convert_error(exc)
    except engine_ai.AgentError as exc:
        LOG.warning("转换任务被拒: %s (%s)", agent, exc.code)
        return _agent_error(exc)
    except RuntimeError as exc:
        LOG.error("转换任务启动失败: %s %s: %s", agent, rel, exc)
        return jsonify(
            {"error": str(exc), "code": "ai_start_failed", "params": {"reason": str(exc)}}
        ), 500
    return jsonify({"session": sid, "script": rel})


@app.get("/api/ai/convert/<sid>")
def api_ai_convert_status(sid):
    """待采用候选的对照数据（版式、尺寸、是否有新版预览）；会话还没留存候选时 409 `convert_not_ready`。"""
    try:
        resp = jsonify(engine_ai_convert.status(sid, str(require_project().resolve())))
    except engine_ai_convert.ConvertError as exc:
        return _convert_error(exc)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/api/ai/convert/<sid>/preview.svg")
def api_ai_convert_preview(sid):
    """新版的 SVG 预览（校验运行时捕获的）。只给 `<img>` 用：沙盒 CSP + nosniff，脚本在这里跑不起来。"""
    try:
        data = engine_ai_convert.preview_svg(sid, str(require_project().resolve()))
    except engine_ai_convert.ConvertError as exc:
        return _convert_error(exc)
    resp = Response(data, mimetype="image/svg+xml")
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Content-Security-Policy"] = (
        "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:"
    )
    return resp


@app.post("/api/ai/convert/<sid>/adopt")
def api_ai_convert_adopt(sid):
    """采用新版本：后端把候选脚本**新建**进项目（原脚本同目录，重名加序号，永不覆盖），随后统一刷新。"""
    ctx = current_ctx()
    try:
        body = request.get_json(silent=True)
        specified = body.get("specified_outputs") if isinstance(body, dict) else None
        made = engine_ai_convert.adopt(sid, str(ctx.path.resolve()), specified)
    except engine_ai_convert.ConvertError as exc:
        return _convert_error(exc)
    refresh = engine_ai.refresh_outcome(
        lambda script: _after_ai_change(ctx, script), made["script"], True
    )
    return jsonify({**made, "refresh": refresh})


@app.post("/api/ai/convert/<sid>/discard")
def api_ai_convert_discard(sid):
    """放弃候选 / 关闭依赖卡片。有正在进行的“装依赖 + 续跑”作业时，把取消传到它（安装停手，作业自己删候选）。"""
    try:
        return jsonify(engine_ai_convert.discard(sid, str(require_project().resolve())))
    except engine_ai_convert.ConvertError as exc:
        return _convert_error(exc)


@app.post("/api/ai/convert/<sid>/dependencies")
def api_ai_convert_dependencies(sid):
    """用户在依赖卡片上点了主按钮：body `{action: "install", impact_digest}`；或换了环境后 `{action: "replan"}`（按此刻的项目解释器重新判定同一个候选）。`impact_digest` 是**前端回显它看到的**卡片摘要
    （服务端不自回显，ADR 0143 修订）。后端起一个作业：装（现有 deprepair 入口，可取消）→ 接着校验**同一个候选**（装依赖不重跑 Agent；校验暴露的可修正失败由原会话 Agent 修正一次）
    → 对照 / 留存待采用；前端轮询 `GET /api/ai/convert/<sid>` 看 `state`。「不装」= 前端直接 `discard`。"""
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        abort(400)
    action = body.get("action")
    if action == "replan":
        # 用户换了环境：按此刻的项目解释器重新判定同一个候选（不带点击摘要，不重跑 Agent）
        resume_kwargs = {"ensure": engine_convertdeps.ensure}
    elif (
        action == "install" and isinstance(body.get("impact_digest"), str) and body["impact_digest"]
    ):
        resume_kwargs = {
            "resolve": engine_convertdeps.resolve,
            "confirmed_impact": body["impact_digest"],
        }
    else:
        abort(400)
    ctx = current_ctx()
    project = str(ctx.path.resolve())
    try:
        cdir, meta, cancel = engine_ai_convert.prepare_resume(sid, project)
    except engine_ai_convert.ConvertError as exc:
        return _convert_error(exc)
    try:
        threading.Thread(
            target=engine_ai_convert.run_resume,
            args=(sid, project, cdir, meta, cancel),
            kwargs={
                "runner": _convert_runner(ctx, str(meta["script_rel"])),
                # 装好依赖后才暴露出的可修正失败：让原会话的 Agent 修正一次（ADR 0143 修订）
                "correct": engine_ai.correct_convert,
                **resume_kwargs,
            },
            name="convert-resume",
            daemon=True,
        ).start()
    except RuntimeError:
        engine_ai_convert.cancel_registration(sid)
        raise
    return jsonify({"session": sid, "state": engine_ai_convert.STATE_RESUMING}), 202


@app.post("/api/ai/convert/<sid>/realign")
def api_ai_convert_realign(sid):
    """「让 AI 再对一次」：候选写出的表格 / 日志与项目里的旧结果「不同」时，让原会话的 Agent 在同一个候选上有界地修正一次
    （提示只有文件名与差异坐标，不含数据），修完重新比。失败一律还原成修正前的候选。前端轮询 `GET /api/ai/convert/<sid>`
    看 `realigning` 与新的 `comparison`。"""
    ctx = current_ctx()
    project = str(ctx.path.resolve())
    try:
        cdir, meta, cancel, note = engine_ai_convert.prepare_realign(sid, project)
    except engine_ai_convert.ConvertError as exc:
        return _convert_error(exc)
    try:
        threading.Thread(
            target=engine_ai_convert.run_realign,
            args=(sid, project, cdir, meta, cancel, note),
            kwargs={
                "runner": _convert_runner(ctx, str(meta["script_rel"])),
                "correct": engine_ai.correct_convert,
            },
            name="convert-realign",
            daemon=True,
        ).start()
    except RuntimeError:
        engine_ai_convert.cancel_registration(sid)
        raise
    return jsonify({"session": sid, "state": "ready", "realigning": True}), 202


@app.get("/api/ai/convert/auto-install-envs")
def api_ai_convert_auto_install_envs():
    """设置页：已允许自动装包的环境（只有种类 + 名字 + 键，没有路径）。"""
    return jsonify({"envs": engine_convertdeps.consented_envs()})


@app.post("/api/ai/convert/auto-install-envs/revoke")
def api_ai_convert_auto_install_revoke():
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get("key"), str) or not body["key"]:
        abort(400)
    engine_convertdeps.revoke(body["key"])
    return jsonify({"envs": engine_convertdeps.consented_envs()})


@app.get("/api/ai/requests/<request_id>")
def api_ai_request(request_id):
    """按前端的请求 id 问「这条有没有被后端接受」：`{session, status, changed, script}` 或 404。

    只读，按**当前项目**隔离（别的项目用同一个 id 也查不到）。前端在「已发出、未收到确认」时
    靠它判断要不要重发——所以 404 是一个明确的结论（`ai_request_not_found`：后端没登记过），
    不是「查不到就当没发过」的兜底。"""
    if not _valid_client_request_id(request_id):
        abort(400)
    found = engine_ai.find_request(str(require_project().resolve()), request_id)
    if found is None:
        return jsonify({"error": "后端没有登记过这个请求", "code": "ai_request_not_found"}), 404
    resp = jsonify(found)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.post("/api/ai/data-figure")
def api_ai_data_figure():
    """TAF 数据出图（ADR 0138 Phase 5b，**实验开关后面**）：项目内的 CSV → 确定性映射 → 模板脚本**新建**进项目并登记 →
    safe 渲染验证数据指纹。不调模型、不执行模型写的代码；同步返回任务结局（数据有上限，渲染就是随后画布本来要做的那一次）。

    请求 `{data: 项目相对路径, instruction, client_request_id?}`；回 `{task, script?, stem?, summary, preview?}`。
    `needs_input`（列名推不出含义 / x 列混了数与文字）什么都不写，`preview` 是中性的默认映射；数据问题回 400 + 稳定码。
    指令与数据内容不进日志、不发遥测。"""
    if not engine_ai_figure_edit.enabled():
        return jsonify({"error": "实验功能未开启", "code": "taf_disabled"}), 404
    ctx = current_ctx()
    body = request.get_json(force=True) or {}
    data_rel = str(body.get("data") or "").strip()
    instruction = str(body.get("instruction") or "").strip()
    rid = body.get("client_request_id")
    if not data_rel or not instruction:
        return jsonify({"error": "缺少数据文件或指令", "code": "data_figure_input_missing"}), 400
    if rid is not None and not _valid_client_request_id(rid):
        abort(400)
    if rid:
        # **先去重、后解析数据**（同 `/api/ai/run`）：数据文件是可变目标。首次请求已提交脚本、响应丢了，用户随后改名 /
        # 删掉 CSV，再点「查询结果」的同 id 重发若先走 `prepare` 就是确定的 400——前端会把「未确认」翻成「失败」并放开
        # 重发，原脚本却已经写进项目。已登记的 rid 一律直接回既有任务的结局
        known = engine_ai.find_request(str(ctx.path.resolve()), rid)
        if known is not None and known["status"] == engine_ai.REQUEST_SUPERSEDED:
            return _agent_error(engine_ai.AgentError("ai_request_superseded"))
        if known is not None:
            sid = known["session"]
            found = engine_ai_tasks.load(sid) or {"task_id": sid, "outcome": None, "final": None}
            out = {"task": {**found, "deduped": True}, "summary": None}
            recorded = _deduped_data_script(ctx.path, found.get("task_id"))
            if recorded is not None:
                out.update(script=recorded[0], stem=recorded[1])
            return jsonify(out)
    try:
        prepared = engine_ai_data_task.prepare(ctx.path, data_rel, instruction)
        env = engine_ai_data_task.envelope_for(
            project_key=str(ctx.path.resolve()), prepared=prepared, instruction=instruction, rid=rid
        )
    except engine_ai_data_figure.DataSourceError as exc:
        return jsonify({"error": str(exc), "code": exc.code}), 400
    engine_ai_data_task.ensure_registered()
    script_rel = prepared.placement.script_rel
    executor = engine_ai_data_task.TemplateExecutor(
        ctx.path,
        refresh=lambda script: engine_ai.refresh_outcome(
            lambda s: _after_ai_change(ctx, s), script, True
        ),
        render=lambda sha: _ai_task_hooks(ctx, script_rel, "main")["after"](sha),
    )
    res = engine_ai_tasks.run_task(env, executor)
    cand = executor.candidate
    out = {"task": res, "summary": prepared.summary.to_dict()}
    if res.get("deduped"):
        # 去重 = 这条请求早已执行：本次 `prepare` 算出的落点会因为文件已存在而变成 `_2`，不能用。脚本以**首次执行时
        # 写进契约的那个**为准（历史库里的 envelope），文件此刻还在才报（没提交成功的任务没有文件）
        recorded = _deduped_data_script(ctx.path, res.get("task_id"))
        if recorded is not None:
            out.update(script=recorded[0], stem=recorded[1])
    elif cand is not None and cand.committed:
        out.update(script=script_rel, stem=prepared.placement.stem)
    if isinstance(prepared.plan, engine_ai_data_figure.NeedsInput) and prepared.plan.preview:
        out["preview"] = prepared.plan.preview.to_dict()
    return jsonify(out)


def _deduped_data_script(root: Path, task_id) -> tuple[str, str] | None:
    """去重响应里补上首次执行写下的脚本（项目相对路径, 文件主干）；没有 / 文件已不在 → None。"""
    if not isinstance(task_id, str) or not task_id:
        return None
    row = engine_ai_history.get(task_id)
    try:
        rel = row["envelope"]["output_contract"]["allowed_writes"][0]
    except (TypeError, KeyError, IndexError):
        return None
    if not isinstance(rel, str) or not rel:
        return None
    full = root / rel
    try:
        if (
            full.is_symlink()
            or not full.is_file()
            or not full.resolve().is_relative_to(root.resolve())
        ):
            return None
    except OSError:
        return None
    return rel, full.stem


_DATA_FILES_MAX = 500
#: 列表接口最多看多少个目录项（大项目里一次点击不至于无界遍历；超了就 truncated，不假装列全了）
_DATA_FILES_SCAN_MAX = 50_000
#: 最多给多少个 XLSX 读工作表清单（每个要开一次 zip；超出的不带清单）
_DATA_FILES_SHEETS_MAX = 100
#: `formats=all` 时最多逐个读多少个文本文件给「状态与摘要」，以及这些文件合计最多读多少字节（超出的 `table` 是 null，不是「读不了」）
_DATA_FILES_TABLE_MAX = 100
_DATA_FILES_TABLE_BYTES = 64 * 1024 * 1024
#: `formats=all` 时最多给多少个 XLSX 逐表数行列、这些工作簿合计最多多少字节；超出的工作簿只带表名（行列数是 null = 没读）
_DATA_FILES_SHEET_COUNT_MAX = 30
_DATA_FILES_SHEET_COUNT_BYTES = 32 * 1024 * 1024


@app.get("/api/ai/data-files")
def api_ai_data_files():
    """TAF 数据出图的数据文件列表（**实验开关后面**，只读）：**默认只列 `.csv`**（v1 表单走 `/api/ai/data-figure`，只认 CSV）；
    带 `?formats=all` 才列 `.csv` / `.tsv` / `.tab` / `.txt` / `.dat` / `.asc` / `.xvg` / `.xlsx`（v2 出备选用），后缀大小写不敏感。

    walk 剪枝与隐藏目录规则同 `discover.PRUNE_DIRS`；不跟随链接；最多 500 个，按项目相对 POSIX 路径排序；最多看
    `_DATA_FILES_SCAN_MAX` 个目录项，超了停下并标 `truncated`。`formats=all` 时 XLSX 带 `sheets: [{name, hidden, rows, columns, status, code}]`（读不了 / 超过
    `_DATA_FILES_SHEETS_MAX` 个之后整个是 null）；`rows` / `columns` 是该表的数据行数与列数（口径同 `propose` 读到的表），`status` 是
    `ok` / `unreadable`（`code` 稳定码，此时行列数 null）；超过预算（`_DATA_FILES_SHEET_COUNT_MAX` 个工作簿 / `_DATA_FILES_SHEET_COUNT_BYTES`
    字节 / 每个工作簿 `adf.SHEET_COUNT_MAX` 张表）的四项是 null = 没读（不是读不了）。单张表的详情走 `GET /api/ai/data-overview`。

    `formats=all` 时每个文本文件（非 XLSX）另带 `table`（默认只列 CSV 的响应没有这个字段）：
    `{status: "ok" | "unsure" | "unreadable", code, delimiter, header_row, columns, rows, preview}`——`ok` 认得准；`unsure` 能读出成列
    数据但哪一行是每列的名字拿不准（`header_row` 是猜的物理行号，`preview` 是文件前若干行原文 `[{line, text}]`，行数与每行长度有上界，
    前端让用户点一行，再把 `{路径: 行号}` 放进 `/api/ai/data-figure/propose` 的 `header_rows`）；`unreadable` 读不了（`code` 是稳定错误码）。
    只有 `unsure` 带 `preview`。最多读 `_DATA_FILES_TABLE_MAX` 个文件、合计 `_DATA_FILES_TABLE_BYTES` 字节，超出的 `table` 是 null。"""
    if not engine_ai_data_gate.enabled():
        return jsonify({"error": "实验功能未开启", "code": "taf_disabled"}), 404
    root = require_project()
    # walk 规则（剪枝 / 隐藏 / 不跟随链接 / 扫描预算）与数据文件夹摘要共用 `discover.walk_files` 那一份
    every = request.args.get("formats") == "all"
    found, truncated = engine_discover.walk_files(
        root,
        engine_ai_data_figure.TABLE_SUFFIXES if every else engine_ai_data_figure.CSV_SUFFIXES,
        scan_max=_DATA_FILES_SCAN_MAX,
    )
    found = sorted(f for f in found if not Path(f[0]).name.startswith("~$"))
    if len(found) > _DATA_FILES_MAX:
        found, truncated = found[:_DATA_FILES_MAX], True
    files = []
    sheets_read = 0
    tables_read = 0
    table_bytes = 0
    counted_books = 0
    counted_bytes = 0
    for rel, size in found:
        row = {"path": rel, "size": size}
        if every and not rel.lower().endswith(engine_ai_data_figure.XLSX_SUFFIXES):
            if (
                tables_read < _DATA_FILES_TABLE_MAX
                and table_bytes + size <= _DATA_FILES_TABLE_BYTES
            ):
                tables_read += 1
                table_bytes += size
                try:
                    row["table"] = engine_ai_data_figure.read_text_table(
                        root / rel, keep_rows=False
                    ).to_dict()
                except Exception:  # noqa: BLE001 —— 单个文件的任何意外只是这一个读不了，不拖垮列表
                    row["table"] = {"status": "unreadable", "code": "data_unreadable"}
            else:
                row["table"] = None
        if rel.lower().endswith(engine_ai_data_figure.XLSX_SUFFIXES):
            if sheets_read < _DATA_FILES_SHEETS_MAX:
                sheets_read += 1
                counted = (
                    counted_books < _DATA_FILES_SHEET_COUNT_MAX
                    and counted_bytes + size <= _DATA_FILES_SHEET_COUNT_BYTES
                )
                if counted:
                    counted_books += 1
                    counted_bytes += size
                row["sheets"] = engine_ai_data_figure.xlsx_sheets(root / rel, counts=counted)
            else:
                row["sheets"] = None
        files.append(row)
    # `understanding_available`：「读懂数据」此刻有没有可用连接（只读事实、不联网；前端据此决定要不要出「连接 AI」胶囊，连接状态变化后随清单重取）
    understanding = engine_ai_data_roles.understanding_state()
    resp = jsonify(
        {
            "files": files,
            "truncated": truncated,
            # 语义 = 此刻会用 AI（用户关了 / 指定的用不了 / 没有连接都是 False）；完整状态与可选清单在 `understanding`
            "understanding_available": understanding["state"] == "on",
            "understanding": understanding,
        }
    )
    resp.headers["Cache-Control"] = "no-store"
    return resp


_UNDERSTANDING_KEYS = frozenset({"mode", "connection"})


@app.get("/api/ai/data-understanding")
def api_ai_data_understanding_get():
    """「读懂数据」用哪个 AI（**实验开关后面**、会话认证、只读）：回 `{understanding: {state, mode, connection, options}}`，见
    `ai_data_roles.understanding_state`。只读本地配置与能力缓存——不联网、不刷新令牌、不探测，前端可以随连接状态变化反复调。"""
    if not engine_ai_data_gate.enabled():
        return jsonify({"error": "实验功能未开启", "code": "taf_disabled"}), 404
    resp = jsonify({"understanding": engine_ai_data_roles.understanding_state()})
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.post("/api/ai/data-understanding")
def api_ai_data_understanding_set():
    """设置「读懂数据」用哪个 AI（**实验开关后面**、会话认证）。body 只认 `{mode: "auto" | "off" | "connection", connection?: <连接 id>}`：
    多余的键 / 类型不对 / `auto`、`off` 带了 `connection` = 400 `propose_input_invalid`；`connection` 的 id 不在**此刻**的可选清单里 = 400
    `understanding_connection_unavailable`（什么都不写）。应用级设置（不是按项目）。回 `{understanding}`，不回显任何密钥 / 地址。"""
    if not engine_ai_data_gate.enabled():
        return jsonify({"error": "实验功能未开启", "code": "taf_disabled"}), 404
    body = request.get_json(force=True, silent=True)
    mode = body.get("mode") if isinstance(body, dict) else None
    cid = body.get("connection") if isinstance(body, dict) else None
    if (
        not isinstance(body, dict)
        or set(body) - _UNDERSTANDING_KEYS
        or mode not in engine_ai_data_aichoice.MODES
        or (mode == "connection") != isinstance(cid, str)
        or (mode == "connection" and not 0 < len(cid) <= 200)
    ):
        return jsonify({"error": "请求不合格", "code": "propose_input_invalid"}), 400
    state = engine_ai_data_roles.apply_choice(mode, cid)
    if state is None:
        return (
            jsonify(
                {
                    "error": "该模型无法连接，请换一个尝试",
                    "code": "understanding_connection_unavailable",
                }
            ),
            400,
        )
    resp = jsonify({"understanding": state})
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/api/ai/data-overview")
def api_ai_data_overview():
    """数据概览（**实验开关后面**，只读）：一个数据文件（文本表或 XLSX 的一张表）的状态、行列数、每列名字与类型、前 20 行原文、
    表头行之前被跳过的说明行。query：`path`（项目相对路径，必填）、`sheet`（XLSX 的工作表名，缺省第一张可见表）、`header_row`
    （「每列名字」所在的物理行号，与 propose 的 `header_rows` 同一口径；点了某一行后用它立刻看到按那一行重读的结果）。

    读表就是 propose 读表的那一份（预览看到的就是之后出图读到的那张表）。读不了不是 HTTP 错误：200 + `status: "unreadable"` + 稳定 `code`；
    路径出界 / 文件不在 / 工作表不存在 / 参数不对才是 400 + 稳定码。路径经 `normalize_rel` + `contained_path` + 与遍历结果逐字比对才打开。
    返回里的文字（列名、单元格、说明行）是不可信输入，有长度 / 条数上界、控制字符已换成空格。用户文件只读不改；不发遥测。"""
    if not engine_ai_data_gate.enabled():
        return jsonify({"error": "实验功能未开启", "code": "taf_disabled"}), 404
    ctx = current_ctx()
    raw_row = request.args.get("header_row")
    if raw_row is not None:
        raw_row = int(raw_row) if re.fullmatch(r"[0-9]{1,9}", raw_row) else raw_row
    rid = _progress_rid(request.args.get("request_id"))
    try:
        with engine_ai_data_progress.track(str(ctx.path.resolve()), rid, "overview"):
            out = engine_ai_data_overview.overview(
                ctx.path,
                request.args.get("path"),
                sheet=request.args.get("sheet"),
                header_row=raw_row,
            )
    except engine_ai_data_progress.Cancelled:
        return _cancelled_response()
    except engine_ai_data_propose.ProposeError as exc:
        return _propose_error(exc)
    except engine_ai_data_figure.DataSourceError as exc:
        return jsonify({"error": str(exc), "code": exc.code}), 400
    resp = jsonify(out)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/api/ai/data-figure/data-digest")
def api_ai_data_figure_data_digest():
    """一份数据文件原始字节的 sha256（**实验开关后面**、会话认证、只读）：query `table`（项目相对路径）。回 `{sha256: 十六进制 | null}`，
    null = 文件不在 / 不是普通文件 / 路径出界 / 太大 / 读不了（不是错误）。给图的来历核对「数据变没变」（与 propose 响应的 `data_sha256` 同一口径）。"""
    if not engine_ai_data_gate.enabled():
        return jsonify({"error": "实验功能未开启", "code": "taf_disabled"}), 404
    ctx = current_ctx()
    resp = jsonify(
        {"sha256": engine_ai_data_propose.data_digest(ctx.path, request.args.get("table"))}
    )
    resp.headers["Cache-Control"] = "no-store"
    return resp


# --- 数据出图 v2（ADR 0178）：出备选 → 缩略图 → 选中落盘。全部在实验开关后面、过会话认证 guard ---------------------
_PROPOSE_STATUS = {
    "propose_session_expired": 404,
    "propose_candidate_unknown": 404,
    "propose_data_changed": 409,
    "propose_input_invalid": 400,
    "propose_cells_invalid": 400,
    "propose_cells_need_rule": 409,
    "propose_thumbnail_failed": 422,
    "propose_cancelled": 409,
}


def _progress_rid(raw):
    """进度跟踪用的请求号（可选）：没给 = 不跟踪；给了但格式不对 = 400。"""
    if raw is None:
        return None
    if not isinstance(raw, str) or engine_ai_data_progress.RID.fullmatch(raw) is None:
        abort(400)
    return raw


def _cancelled_response():
    return jsonify({"error": "已取消", "code": "propose_cancelled"}), 409


@app.get("/api/ai/data-progress/<rid>")
def api_ai_data_progress(rid):
    """大表长请求的真实进度（实验开关后面、会话认证、按项目隔离）。`rid` = 发起请求时带的请求号（概览 / 缩略图的 query `request_id`，
    出备选 / 提交的 body `client_request_id`）。回 `{state, kind, phase, phase_done, phase_total, pass, passes, fraction, indeterminate,
    cancellable, elapsed_s}`；`state` 是 `none`（没有这个请求 / 小表请求 / 别的项目）/ `running` / `done` / `cancelled` / `failed`；
    `fraction` 是 0–1 单调不减的总进度（`indeterminate` 为真时为 null：缩略图与提交的 worker 阶段没有字节进度）。只有数字与阶段名。"""
    if not engine_ai_data_gate.enabled():
        return jsonify({"error": "实验功能未开启", "code": "taf_disabled"}), 404
    ctx = current_ctx()
    if engine_ai_data_progress.RID.fullmatch(rid) is None:
        abort(400)
    resp = jsonify(engine_ai_data_progress.snapshot(str(ctx.path.resolve()), rid))
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.post("/api/ai/data-progress/<rid>/cancel")
def api_ai_data_progress_cancel(rid):
    """取消一个进行中的读表类请求（概览 / 出备选）：后端在读表循环的下一个检查点停下，原请求回 409 `propose_cancelled`，候选目录 / 大表副本 /
    半截缓存都不留。**幂等**：重复取消、取消已完成 / 不认识 / 别的项目的请求都是 200（`cancelled` 为真 = 这次真的标记了一个进行中的请求）。
    缩略图与提交不可取消（`cancellable: false`）。取消与完成赛跑时以原请求的响应为准。"""
    if not engine_ai_data_gate.enabled():
        return jsonify({"error": "实验功能未开启", "code": "taf_disabled"}), 404
    ctx = current_ctx()
    if engine_ai_data_progress.RID.fullmatch(rid) is None:
        abort(400)
    return jsonify(engine_ai_data_progress.cancel(str(ctx.path.resolve()), rid))


def _propose_error(exc: "engine_ai_data_propose.ProposeError"):
    body = {"error": str(exc), "code": exc.code}
    if exc.params:
        body["params"] = exc.params
    return jsonify(body), _PROPOSE_STATUS.get(exc.code, 400)


@app.post("/api/ai/data-figure/propose")
def api_ai_data_figure_propose():
    """出备选（不调模型）。body：`{folder?, table?, sheet?, tables?, hint?, answers?, header_rows?, client_request_id?, render?}`
    （`tables` = `[{path, sheet?}]`：2 到 8 份列名相同的数据合画、每份文件是一组，与 `table` 互斥；列名不一致 400 `tables_columns_differ`，
    份数超限 400 `tables_limit_exceeded`；响应另有 `sources` 与 `group_column`，见 `ai_data_propose.propose`）
    （`render: "lazy"` = 文字先到、不问问题、缩略图在取图时画，见 `ai_data_propose.propose`）（`folder` 项目相对、缺省项目根；
    `header_rows` = `{表的路径（相对 folder，同 `table`）: 每列名字所在的物理行号}`，按文件指定，生成的脚本读表用同一个行号）。

    回三选一：`{kind: "ask", question_code, options, unsure}`（决定科学含义的事只能用户定；选项里的 `answer` 原样并进下一次的
    `answers`）/ `{kind: "candidates", session, items: [{id, title_code, why_code, values, recommended, coverage, thumbnail_url}],
    dropped}` / `{kind: "nothing", reasons, dropped}`。**用户文件夹里不写任何东西**（候选在 `data_dir()/cache/`）；数据问题 400 + 稳定码。
    提示与回答里的文字不进日志、不发遥测。"""
    if not engine_ai_data_gate.enabled():
        return jsonify({"error": "实验功能未开启", "code": "taf_disabled"}), 404
    ctx = current_ctx()
    body = request.get_json(force=True, silent=True)
    if not isinstance(body, dict):
        abort(400)
    rid = body.get("client_request_id")
    if rid is not None and not _valid_client_request_id(rid):
        abort(400)
    try:
        with engine_ai_data_progress.track(str(ctx.path.resolve()), rid, "propose"):
            out = engine_ai_data_propose.propose(
                ctx.path,
                project=str(ctx.path.resolve()),
                folder=body.get("folder"),
                table=body.get("table"),
                sheet=body.get("sheet"),
                hint=body.get("hint"),
                answers=body.get("answers"),
                header_rows=body.get("header_rows"),
                client_request_id=rid,
                render=body.get("render"),
                tables=body.get("tables"),
                spec=body.get("spec"),
                font_range=body.get("font_range"),
                understand=body.get("understand"),
            )
    except engine_ai_data_progress.Cancelled:
        return _cancelled_response()
    except engine_ai_data_propose.ProposeError as exc:
        return _propose_error(exc)
    except engine_ai_data_figure.DataSourceError as exc:
        return jsonify({"error": str(exc), "code": exc.code}), 400
    resp = jsonify(out)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/api/ai/data-figure/understanding/<understanding_id>")
def api_ai_data_figure_understanding(understanding_id):
    """第 1 步「读懂数据」的轮询：`propose(render="lazy")` 响应里的 `understanding.id`。回 `{id, state: "pending" | "ready" | "failed" | "off"}`；
    `ready` 带 `answers`（可原样并进下一次 propose 的 `answers`）、`header_rows`、`roles`（每列的角色标注）、`dropped`（因不合格被丢弃的字段个数）；
    `failed` 带闭集 `reason`（前端什么也不用做）；不存在 / 过期 / 别的项目的 = `off`（不是错误）。只读：不起任务、不联网。"""
    if not engine_ai_data_gate.enabled():
        return jsonify({"error": "实验功能未开启", "code": "taf_disabled"}), 404
    ctx = current_ctx()
    view = engine_ai_data_roles.get(str(ctx.path.resolve()), understanding_id)
    resp = jsonify(view if view is not None else {"id": understanding_id, "state": "off"})
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/api/ai/data-figure/thumbnail/<session>/<item>")
def api_ai_data_figure_thumbnail(session, item):
    """候选缩略图（只读缓存里我们自己写的那份 PNG；懒渲染的备选在这里画并等它画完，画不出 → 422 `propose_thumbnail_failed`，
    `params.reason` 是 `DROP_REASONS` 里的码）。`session` / `item` 是服务端登记的不透明 id，路径不由请求拼出来。"""
    if not engine_ai_data_gate.enabled():
        return jsonify({"error": "实验功能未开启", "code": "taf_disabled"}), 404
    ctx = current_ctx()
    rid = _progress_rid(request.args.get("request_id"))
    try:
        with engine_ai_data_progress.track(str(ctx.path.resolve()), rid, "thumbnail"):
            path = engine_ai_data_propose.ensure_thumbnail(str(ctx.path.resolve()), session, item)
    except engine_ai_data_propose.ProposeError as exc:
        return _propose_error(exc)
    resp = send_file(path, mimetype="image/png", conditional=False)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.post("/api/ai/data-figure/discard")
def api_ai_data_figure_discard():
    """放弃一个候选会话（删候选目录）。幂等：会话已不在也回 200。body：`{session}`。"""
    if not engine_ai_data_gate.enabled():
        return jsonify({"error": "实验功能未开启", "code": "taf_disabled"}), 404
    ctx = current_ctx()
    body = request.get_json(force=True, silent=True)
    if not isinstance(body, dict) or not isinstance(body.get("session"), str):
        abort(400)
    engine_ai_data_propose.discard(str(ctx.path.resolve()), body["session"])
    return jsonify({"ok": True})


# ---- 让 AI 整理数据（ADR 0215 接线第 1 期：会话层与接口；没有界面入口）--------------------------------------------
# 两个开关都开才可用：总开关（现在读 `engine_ai_figure_edit.enabled()`；#2422 合入后与 `/api/ai/data-*` 一起改成 `engine_ai_data_gate.enabled()`）
# 与本功能自己的子开关 `ai.data_figure.prepare`（只认显式 True、默认关）——模型写的代码能不能执行有独立的闸。
# 所有错误都是稳定码 `{error: <码>, code: <码>}`；用户的话 / 文件名 / 路径 / 列名不进日志与遥测。
def _data_prepare_gate():
    if not engine_ai_figure_edit.enabled():
        return jsonify({"error": "实验功能未开启", "code": "taf_disabled"}), 404
    if not engine_ai_data_prepare_session.prepare_enabled():
        return _data_prepare_error(
            engine_ai_data_prepare_session.SessionError("prepare_disabled", 404)
        )
    return None


def _data_prepare_error(exc):
    return jsonify({"error": exc.code, "code": exc.code}), exc.status


def _data_prepare_reply(payload: dict):
    resp = jsonify(payload)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.post("/api/ai/data-prepare/start")
def api_ai_data_prepare_start():
    """起一次「让 AI 整理这份数据」。body：`{data: 项目相对路径, instruction?: 用户的话（≤ 2000 字，缺省用默认那句）, client_request_id?}`。
    回会话的当前样子（`state` 通常是 `running`，之后轮询 `GET /api/ai/data-prepare/<sid>`）。同一 `client_request_id` 重发回既有会话。
    没有可用的 AI 连接 = 409 `prepare_no_connection`；数据文件不在项目内 / 不是发现遍历列得出的普通文件 / 凭据形状 = 400 `prepare_source_invalid`。"""
    gate = _data_prepare_gate()
    if gate is not None:
        return gate
    ctx = current_ctx()
    body = request.get_json(force=True, silent=True)
    if not isinstance(body, dict):
        abort(400)
    try:
        job = engine_ai_data_prepare_session.SESSIONS.start(
            scope=ctx.id,
            project_root=ctx.path,
            data_rel=body.get("data"),
            instruction=body.get("instruction"),
            client_request_id=body.get("client_request_id"),
        )
    except (
        engine_ai_data_prepare_session.SessionError,
        engine_ai_data_prepare.PrepareError,
    ) as exc:
        return _data_prepare_error(exc)
    return _data_prepare_reply(engine_ai_data_prepare_session.SESSIONS.public(job))


@app.get("/api/ai/data-prepare/<sid>")
def api_ai_data_prepare_state(sid):
    """轮询：`{sid, state: running|ready|failed|cancelled|adopted, round, phase, reason, last_round, has_result, budget, result?}`。
    只有闭集码与整数（不含文件内容、列名、路径、用户的话、脚本输出）；别的项目 / 不存在的会话一律 404 `prepare_not_found`。"""
    gate = _data_prepare_gate()
    if gate is not None:
        return gate
    try:
        out = engine_ai_data_prepare_session.SESSIONS.get(sid, current_ctx().id)
    except (
        engine_ai_data_prepare_session.SessionError,
        engine_ai_data_prepare.PrepareError,
    ) as exc:
        return _data_prepare_error(exc)
    return _data_prepare_reply(out)


@app.post("/api/ai/data-prepare/<sid>/cancel")
def api_ai_data_prepare_cancel(sid):
    gate = _data_prepare_gate()
    if gate is not None:
        return gate
    try:
        out = engine_ai_data_prepare_session.SESSIONS.cancel(sid, current_ctx().id)
    except (
        engine_ai_data_prepare_session.SessionError,
        engine_ai_data_prepare.PrepareError,
    ) as exc:
        return _data_prepare_error(exc)
    return _data_prepare_reply(out)


@app.post("/api/ai/data-prepare/<sid>/continue")
def api_ai_data_prepare_continue(sid):
    """「接着说」：body `{instruction, client_request_id?}`。只有 `ready` 的会话能接着说；上限按整个任务累计、不重置，不够 = 409 `prepare_budget_exhausted`。"""
    gate = _data_prepare_gate()
    if gate is not None:
        return gate
    body = request.get_json(force=True, silent=True)
    if not isinstance(body, dict) or not isinstance(body.get("instruction"), str):
        abort(400)
    ctx = current_ctx()
    try:
        job = engine_ai_data_prepare_session.SESSIONS.continue_(
            sid, ctx.id, body["instruction"], body.get("client_request_id")
        )
    except (
        engine_ai_data_prepare_session.SessionError,
        engine_ai_data_prepare.PrepareError,
    ) as exc:
        return _data_prepare_error(exc)
    return _data_prepare_reply(engine_ai_data_prepare_session.SESSIONS.public(job))


@app.post("/api/ai/data-prepare/<sid>/adopt")
def api_ai_data_prepare_adopt(sid):
    """采用：把准备脚本与整理好的表**新建**进 `<数据文件夹>/tavotto_figures/`（已存在就失败、永不覆盖）。回 `{script, table}`（项目相对路径）与会话样子。
    本期只采用「准备脚本 + 表」；与出图提交的原子合并在下一个 PR。"""
    gate = _data_prepare_gate()
    if gate is not None:
        return gate
    ctx = current_ctx()
    try:
        out = engine_ai_data_prepare_session.SESSIONS.adopt(sid, ctx.id, ctx.path)
    except (
        engine_ai_data_prepare_session.SessionError,
        engine_ai_data_prepare.PrepareError,
    ) as exc:
        return _data_prepare_error(exc)
    return _data_prepare_reply(out)


@app.post("/api/ai/data-prepare/<sid>/discard")
def api_ai_data_prepare_discard(sid):
    gate = _data_prepare_gate()
    if gate is not None:
        return gate
    try:
        out = engine_ai_data_prepare_session.SESSIONS.discard(sid, current_ctx().id)
    except (
        engine_ai_data_prepare_session.SessionError,
        engine_ai_data_prepare.PrepareError,
    ) as exc:
        return _data_prepare_error(exc)
    return _data_prepare_reply(out)


@app.post("/api/ai/data-figure/commit")
def api_ai_data_figure_commit():
    """选中一个备选，只**新建**脚本落盘：`{session, id, client_request_id?}`——只回传 id，配方在服务端的候选会话里。

    新建 `<数据文件夹>/tavotto_figures/<stem>.py`（与同目录内容寻址的公共模块，不存在才建、字节相同复用、字节不同什么都不写）→ 登记 →
    统一刷新 → safe 渲染 → 数据指纹核对。回 `{task, script?, stem?, module?, data_check, reason_code?, can_delete_script?}`：
    `data_check` 是 `verified` / `unverifiable`（这张图没有任何一层能核，不写成 verified）/ `mismatch`（画出来的数据与文件对不上，
    可删这份新脚本）/ `unknown`。会话过期 404、数据在出备选后变了 409（前端据此重新出备选）。候选会话留到 TTL（可再提交同一批里的别的备选），`discard` 放弃。"""
    if not engine_ai_data_gate.enabled():
        return jsonify({"error": "实验功能未开启", "code": "taf_disabled"}), 404
    ctx = current_ctx()
    body = request.get_json(force=True, silent=True)
    if not isinstance(body, dict):
        abort(400)
    session_id, item_id = body.get("session"), body.get("id")
    rid = body.get("client_request_id")
    if not isinstance(session_id, str) or not isinstance(item_id, str):
        abort(400)
    if rid is not None and not _valid_client_request_id(rid):
        abort(400)
    project = str(ctx.path.resolve())
    if rid and not _claim_commit_rid(project, rid):
        # 同一请求号的首次提交还在进行中（可能还在 `prepare_v2` 里、任务尚未登记）：不取会话、不另起一份，回「任务未完成」，客户端保留请求号继续查
        return jsonify(
            {"task": {"task_id": None, "outcome": None, "final": False, "deduped": True}}
        )
    try:
        with engine_ai_data_progress.track(project, rid, "commit"):
            return _data_figure_commit(ctx, project, session_id, item_id, rid)
    finally:
        if rid:
            _release_commit_rid(project, rid)


#: 数据出图提交的「请求号已受理」在途表（进程内）：`(项目, 请求号)`。**占位发生在任何可能耗时的步骤之前**（取会话、`ensure_thumbnail`、`prepare_v2`、
#: `run_task`），所以客户端在 prepare 期间断线后用同一请求号重试，查得到「已受理、未完成」，不会掉进「会话已放弃 → `propose_session_expired` →
#: 客户端以为什么都没写、换号重画」而与原 handler 随后写出的脚本重复。`finally` 里一定清（成功登记 / 失败 / 抛异常都清），所以不会有「永远在途」；
#: 进程重启占位随之消失——此时原 handler 线程也没了、不会再写，同一请求号重来是一次全新的提交（任务若已登记，`find_request` 查得到，照旧去重）。
_COMMIT_INFLIGHT: set[tuple[str, str]] = set()
_COMMIT_INFLIGHT_LOCK = threading.Lock()


def _claim_commit_rid(project: str, rid: str) -> bool:
    with _COMMIT_INFLIGHT_LOCK:
        if (project, rid) in _COMMIT_INFLIGHT:
            return False
        _COMMIT_INFLIGHT.add((project, rid))
        return True


def _release_commit_rid(project: str, rid: str) -> None:
    with _COMMIT_INFLIGHT_LOCK:
        _COMMIT_INFLIGHT.discard((project, rid))


def _data_figure_commit(ctx, project: str, session_id: str, item_id: str, rid):
    if rid:
        # 先去重、后取会话（同 v1）：首次请求已提交、响应丢了（或会话已过期 / 被放弃），同 id 重发只回既有任务的结局，不再取会话
        known = engine_ai.find_request(str(ctx.path.resolve()), rid)
        if known is not None and known["status"] == engine_ai.REQUEST_SUPERSEDED:
            return _agent_error(engine_ai.AgentError("ai_request_superseded"))
        if known is not None:
            sid = known["session"]
            found = engine_ai_tasks.load(sid) or {"task_id": sid, "outcome": None, "final": None}
            out = {"task": {**found, "deduped": True}}
            recorded = _deduped_data_script(ctx.path, found.get("task_id"))
            if recorded is not None:
                out.update(script=recorded[0], stem=recorded[1])
            return jsonify(out)
    try:
        sess, item = engine_ai_data_propose.get_item(project, session_id, item_id)
        if item.state == "pending":
            # 懒渲染里还没画的备选：提交前先同步走一遍取图同一条路径（`ensure_thumbnail`：同一个渲染 + 指纹核对、同一把单项锁与并发上限），
            # 不能绕过它——否则指纹对不上的备选会先落盘（脚本 + 注册表条目）、随后缩略图才 422
            try:
                engine_ai_data_propose.ensure_thumbnail(project, session_id, item_id)
            except engine_ai_data_propose.ProposeError as exc:
                if exc.code != "propose_thumbnail_failed":
                    raise
        if (
            item.state == "failed"
        ):  # 懒渲染里画不出来 / 数据对不上的备选：与旧模式「不进列表」同一保证，不许提交（此时什么都没写）
            raise engine_ai_data_propose.ProposeError("propose_candidate_unknown")
        sel = engine_ai_data_task.Selection(
            folder_rel=sess.folder_rel,
            table=sess.table,
            sheet=sess.sheet,
            data_sha256=sess.data_sha256,
            confirmed=sess.confirmed,
            recipe=item.recipe,
            title_code=item.code,
            header_line=sess.header_line,
            merge=sess.merge,
            style=sess.style,
        )
        prepared = engine_ai_data_task.prepare_v2(ctx.path, sel)
        env = engine_ai_data_task.envelope_for_v2(project_key=project, prepared=prepared, rid=rid)
    except engine_ai_data_propose.ProposeError as exc:
        return _propose_error(exc)
    except engine_ai_data_figure.DataSourceError as exc:
        return jsonify({"error": str(exc), "code": exc.code}), 400
    except engine_ai_tasks.TaskError as exc:
        return jsonify({"error": str(exc), "code": "data_figure_recipe_invalid"}), 409
    engine_ai_data_task.ensure_registered_v2()
    pl = prepared.placement
    executor = engine_ai_data_task.TemplateExecutorV2(
        ctx.path,
        sel,
        refresh=lambda script: engine_ai.refresh_outcome(
            lambda s: _after_ai_change(ctx, s), script, True
        ),
        render=lambda sha: _ai_task_hooks(ctx, pl.script_rel, "main")["after"](sha),
    )
    if prepared.values.large is not None:
        engine_ai_data_progress.enter(
            "render"
        )  # 落盘后 worker 里读原件 + 缩减 + 画图 + 核对：没有字节进度；提交不可取消
    res = engine_ai_tasks.run_task(env, executor)
    cand = executor.candidate
    out = {"task": res}
    committed = bool(cand is not None and cand.committed)
    if res.get("deduped"):
        recorded = _deduped_data_script(ctx.path, res.get("task_id"))
        if recorded is not None:
            out.update(script=recorded[0], stem=recorded[1])
    elif committed:
        out.update(script=pl.script_rel, stem=pl.stem, module=pl.module_rel)
        verdict = engine_ai_data_task.data_verdict(engine_ai_history.get(res.get("task_id")))
        out["data_check"] = verdict
        out["can_delete_script"] = verdict == "mismatch"
        # 候选会话留到 TTL：用户可以接着把同一批里的另一个备选也出成图
        out["cells"] = prepared.cell_stats  # 处理规则实际作用的计数（与图下方说明同一份）
        if prepared.values.large is not None:  # 大表：画出的是缩减后的点（小表的响应没有这一项）
            out["reduced"] = engine_ai_data_propose.reduced_of(
                prepared.values, prepared.selection.recipe
            )
        out["unplotted"] = {
            "count": engine_ai_data_propose.unplotted_total(prepared.not_plotted),
            "rows": prepared.not_plotted[:50],
            "code": engine_ai_data_propose.UNPLOTTED_CODE if prepared.not_plotted else None,
        }
        fits = engine_ai_data_propose.tpl.fit_report(prepared.values, prepared.selection.recipe)
        if fits:  # 有拟合线才有这一项（与候选卡上的 `fits` 同一个来源）
            out["fits"] = fits
    else:
        unmet = ((res.get("verification") or {}).get("unmet")) or []
        if unmet:
            out["reason_code"] = unmet[0].get("reason_code")
    return jsonify(out)


# --- 助手草稿与待确认账本（ADR 0132）：存后端（data_dir 的 ai_history 库），不存浏览器 -----------------
# 主语是 (当前项目, fileId[, rid])；全部过会话认证（ADR 0008）与 `require_project` 隔离。
# 文本是用户的指令原文：**不写日志、不发遥测、不进诊断包**——这些端点的 LOG 里只有项目无关的计数，没有文本。
def _draft_file_id(value) -> str:
    if not isinstance(value, str) or not value or len(value) > 1024 or "\x00" in value:
        abort(400)
    return value


def _draft_too_large(exc: "engine_ai_history.DraftTooLarge"):
    body = {
        "error": "指令过长，没有保存",
        "code": "ai_draft_too_large",
        "params": {"limit_kb": exc.limit // 1024},
    }
    if exc.stamp is not None:
        # 超限写入在服务端留了墓碑（旧稿也清了）：带回那一行的戳，客户端靠它抬高下限、退出「基线未知」
        body["stamp"] = exc.stamp
    return jsonify(body), 413


@app.get("/api/ai/drafts")
def api_ai_draft_get():
    project = str(require_project().resolve())
    resp = jsonify(engine_ai_history.get_draft(project, _draft_file_id(request.args.get("file"))))
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.put("/api/ai/drafts")
def api_ai_draft_put():
    """全文覆盖（最后写入为准）；空文本 = 删；超过 20 KB → 413 `ai_draft_too_large`。"""
    body = request.get_json(force=True) or {}
    text = body.get("text")
    if not isinstance(text, str):
        abort(400)
    # 写入戳（单调；跨标签页可比）：旧戳的写入被拒（200 + stale），不覆盖。老前端不带 = 视为最新
    stamp = body.get("stamp")
    if stamp is not None and (isinstance(stamp, bool) or not isinstance(stamp, int) or stamp < 0):
        abort(400)
    project = str(require_project().resolve())
    try:
        return jsonify(
            engine_ai_history.put_draft(
                project, _draft_file_id(body.get("file")), text, stamp=stamp
            )
        )
    except engine_ai_history.DraftTooLarge as exc:
        return _draft_too_large(exc)


@app.delete("/api/ai/drafts")
def api_ai_draft_delete():
    """条件删除：只有库里的文本仍等于 `if_text` 才删（不删另一个标签页的新稿）。"""
    body = request.get_json(force=True) or {}
    if_text = body.get("if_text")
    if not isinstance(if_text, str):
        abort(400)
    project = str(require_project().resolve())
    return jsonify(
        {
            "deleted": engine_ai_history.delete_draft_if(
                project, _draft_file_id(body.get("file")), if_text
            )
        }
    )


@app.get("/api/ai/drafts/pending")
def api_ai_pending_list():
    """本项目全部未落定的提交（跨面板，带 `script`）：发起它的面板已不在 / 换图时前端也要找得回来、查得了。"""
    project = str(require_project().resolve())
    resp = jsonify({"pendings": engine_ai_history.list_pendings(project)})
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.put("/api/ai/drafts/pending/<rid>")
def api_ai_pending_put(rid):
    if not _valid_client_request_id(rid):
        abort(400)
    body = request.get_json(force=True) or {}
    text, sent = body.get("text"), body.get("sent")
    script = body.get("script")
    draft_stamp = body.get("draft_stamp")
    if draft_stamp is not None and (
        isinstance(draft_stamp, bool) or not isinstance(draft_stamp, int) or draft_stamp < 0
    ):
        abort(400)
    supersedes = body.get("supersedes")
    if supersedes is not None and (
        not isinstance(supersedes, list)
        or len(supersedes) > 16
        or not all(isinstance(x, str) and _valid_client_request_id(x) for x in supersedes)
    ):
        abort(400)
    if not isinstance(text, str) or not isinstance(sent, dict):
        abort(400)
    if script is not None and (
        not isinstance(script, str) or len(script) > 1024 or "\x00" in script
    ):
        abort(400)
    project = str(require_project().resolve())
    try:
        engine_ai_history.put_pending(
            project,
            _draft_file_id(body.get("file")),
            rid,
            text,
            sent,
            script=script,
            draft_stamp=draft_stamp,
            supersedes=supersedes,
        )
    except engine_ai_history.DraftTooLarge as exc:
        return _draft_too_large(exc)
    except engine_ai_history.PendingLimit as exc:
        return jsonify(
            {
                "error": "还有已发出的指令没确认",
                "code": "ai_pending_limit",
                "params": {"count": exc.count},
            }
        ), 409
    except engine_ai_history.SupersedeConflict:
        # 要取代的旧 rid 其实已经被后端登记（旧请求到达了）：不能再当成「没收到」取代它
        return jsonify(
            {"error": "上一次的修改其实已经开始了", "code": "ai_supersede_conflict", "params": {}}
        ), 409
    except engine_ai_history.PendingUnresolved as exc:
        # 同面板 / 同脚本上还有没落定的提交：不写、不发。回它们本身（与 GET 列表同形），客户端照着还原、逐条查询之后才能发新的
        return jsonify(
            {
                "error": "这份脚本还有一条已发出的指令没确认",
                "code": "ai_pending_unresolved",
                "params": {},
                "rids": exc.rids,
                "pendings": exc.pendings,
            }
        ), 409
    return jsonify({"ok": True})


@app.delete("/api/ai/drafts/pending/<rid>")
def api_ai_pending_clear(rid):
    if not _valid_client_request_id(rid):
        abort(400)
    project = str(require_project().resolve())
    return jsonify(
        {
            "cleared": engine_ai_history.clear_pending(
                project, _draft_file_id(request.args.get("file")), rid
            )
        }
    )


@app.post("/api/ai/drafts/pending/<rid>/accept")
def api_ai_pending_accept(rid):
    if not _valid_client_request_id(rid):
        abort(400)
    body = request.get_json(force=True) or {}
    project = str(require_project().resolve())
    return jsonify(engine_ai_history.accept_pending(project, _draft_file_id(body.get("file")), rid))


#: `GET /api/ai/history?status=running` 一次返回全部运行中会话的硬上限（防失控；实际不会触及）
RUNNING_HISTORY_HARD_LIMIT = 2000


@app.get("/api/ai/history")
def api_ai_history():
    """当前项目的 AI 会话历史：分页 / 搜索 / 状态筛选 / 只看固定。"""
    project = str(require_project().resolve())
    status = request.args.get("status", "")
    query = request.args.get("q", "")
    pinned_only = request.args.get("pinned") == "1"
    if status == "open" and not query and not pinned_only:
        # 运行中的会话天然有上限（一个脚本同时只有一个，项目里的脚本有限）：**一次返回全部，不分页**——翻页期间集合会变，
        # offset 翻页会漏掉仍在运行的会话。只设一个很高的硬上限防失控，超过时带 `truncated: true`（实际不会发生）
        # 属主已死的僵尸行先收尾，别让它永远留在 open 清单里
        engine_ai_history.reap_dead_owners(project)
        data = engine_ai_history.list_sessions(
            project, status=status, limit=RUNNING_HISTORY_HARD_LIMIT, offset=0
        )
        data["truncated"] = data["total"] > len(data["sessions"])
        if data["truncated"]:
            LOG.warning(
                "运行中的 AI 会话 %s 条，超过硬上限 %s，已截断",
                data["total"],
                RUNNING_HISTORY_HARD_LIMIT,
            )
        resp = jsonify(data)
        resp.headers["Cache-Control"] = "no-store"
        return resp
    data = engine_ai_history.list_sessions(
        project,
        query=query,
        status=status,
        pinned_only=pinned_only,
        limit=min(int(request.args.get("limit", 20)), 100),
        offset=max(int(request.args.get("offset", 0)), 0),
    )
    resp = jsonify(data)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/api/ai/history/legacy")
def api_ai_history_legacy():
    """之前装在 MSIX 包私有区时的历史里，这个项目还有几条没带过来（#2282 补救 B；任务历史底部那一行）。

    只读、有上限；非 Windows / 没有旧库 / 数不出来都回 0——那一行就不出现。
    """
    project = str(require_project().resolve())
    resp = jsonify({"missing": engine_ai_history.legacy_missing_count(project)})
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.post("/api/ai/history/legacy/restore")
def api_ai_history_legacy_restore():
    """用户点「找回」：把旧库里**这个项目**真实库没有的会话补回来（删掉过的也会回来，界面先确认过；别的项目不动）。回闭集 `outcome` 与剩几条。"""
    project = str(require_project().resolve())
    outcome = engine_ai_history.restore_legacy(project)
    return jsonify({"outcome": outcome, "missing": engine_ai_history.legacy_missing_count(project)})


@app.delete("/api/ai/history/<sid>")
def api_ai_history_delete(sid):
    return jsonify({"ok": engine_ai_history.delete(sid)})


@app.post("/api/ai/history/<sid>/pin")
def api_ai_history_pin(sid):
    body = request.get_json(force=True)
    return jsonify({"ok": engine_ai_history.set_pinned(sid, bool(body.get("pinned")))})


@app.get("/api/ai/sessions/changes")
def api_ai_session_changes():
    """当前项目里版本号 > `since` 的会话（#1115）：断线 / 切项目 / 刷新的间隙里结束的任务，客户端凭水位对账补回。
    不带 `since` = 只要此刻的水位（`sessions: []`），客户端用它做起点。事实以这里为准，`ai.*` 事件只是"该来拉一次"的提示。
    认证与项目隔离同其它 `/api/ai/*`（别的项目的行不返回）。"""
    project = str(require_project().resolve())
    raw = request.args.get("since")
    if raw is None or raw == "":
        data = {"head": engine_ai_history.head_rev(), "more": False, "sessions": []}
    else:
        try:
            since = int(raw)
        except ValueError:
            abort(400)
        if since < 0:
            abort(400)
        data = engine_ai.changes(project, since)
    resp = jsonify(data)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/api/ai/sessions/<sid>")
def api_ai_session(sid):
    sess = engine_ai.get(sid)
    if sess is None:
        abort(404)
    return jsonify(sess)


@app.post("/api/ai/sessions/<sid>/revert")
def api_ai_revert(sid):
    try:
        return jsonify(engine_ai.revert(sid))
    except engine_ai.AgentError as exc:
        # 快照落地后指到项目外——稳定 code 走 `_agent_error`（两份 errors.json
        # 早就有这条文案）。**必须排在 RuntimeError 之前**：AgentError 是它的
        # 子类，反过来写的话这条 code 会被压成一句中文 reason。
        return _agent_error(exc)
    except RuntimeError as exc:
        return jsonify(
            {"error": str(exc), "code": "ai_revert_failed", "params": {"reason": str(exc)}}
        ), 400


@app.post("/api/ai/sessions/<sid>/dependencies")
def api_ai_edit_dependencies(sid):
    """Resume a held edit after explicit dependency authorization."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        abort(400)
    action = body.get("action")
    if action == "install" and isinstance(body.get("impact_digest"), str) and body["impact_digest"]:
        resolver = engine_convertdeps.resolve
        impact = body["impact_digest"]
    elif action == "replan":

        def resolver(project, rel, *, confirmed_impact, cancel, **kwargs):
            return engine_convertdeps.ensure(project, rel, cancel, **kwargs)

        impact = ""
    else:
        abort(400)
    ctx = current_ctx()
    try:
        resumed = engine_ai.resume_figure_edit(
            sid,
            str(ctx.path),
            impact,
            resolve=resolver,
            on_changed=lambda script: _after_ai_change(ctx, script),
            on_event=lambda event, data: sse_publish(event, {**data, "pj": ctx.id}),
        )
    except engine_ai.AgentError as exc:
        return _agent_error(exc)
    except engine_ai_history.ScriptBusy as exc:
        return _agent_error(engine_ai.AgentError("ai_script_busy", {"script": exc.script}))
    return jsonify({"session": resumed}), 202


@app.post("/api/ai/sessions/<sid>/dependencies/discard")
def api_ai_edit_dependencies_discard(sid):
    try:
        engine_ai.discard_held_figure_edit(sid, str(require_project()))
    except engine_ai.AgentError as exc:
        return _agent_error(exc)
    return jsonify({"ok": True})


@app.post("/api/ai/sessions/<sid>/cancel")
def api_ai_cancel(sid):
    """中止一个 AI 会话。会话认证（ADR 0008）之外还按**请求者的项目**隔离：不属于当前项目的会话一律当不存在（含别的服务进程里的）。
    回 `{ok, mode?, reason?}`——`ok` 的含义不变（取消请求被接受）；新增 `mode`：`local` = 已在本进程终止，`owner` = 已转交
    持有它的另一个服务进程执行（≤ 数秒，终态以会话详情的 `final` 为准）。`ok:false` 带 `reason`（#1113）。"""
    project = str(require_project().resolve())
    return jsonify(engine_ai.cancel_detailed(sid, project))


# ------------------------- 布局的保存 / 读取 -------------------------------
def _validate_storage_document(raw, *, require_sources: bool = True) -> dict:
    """文档准入的唯一判据（schema 分派在 `documents.validate_document` 里）。"""
    return engine_documents.validate_document(raw, require_sources=require_sources)


def _named_layout_dir(ctx=None, *, create: bool = False) -> Path:
    return engine_documentformat.named_dir(project_layout_dir(ctx), create=create)


def _autosave_directory(*, create: bool = False) -> Path:
    """自动保存槽位目录。目录只由 `documentformat` 派生（每级过守卫）；根取
    `AUTOSAVE_DIR` 的上级，测试与诊断改写这个常量时仍落在同一处。"""
    return engine_documentformat.autosave_dir(Path(AUTOSAVE_DIR).parent, create=create)


def project_layout_dir(ctx: "ProjectCtx | None" = None) -> Path:
    """命名画布文件的目录：项目内 `tavottofile/`（项目文件的统一收纳处）。

    成品画布要跟图库一起被找到 / 备份 / 同步，藏在应用数据目录里对用户
    等于不存在。未打开项目时退回数据目录 layouts/（纯文字/形状排版不依赖
    项目）；旧位置（项目 `canvases/`、数据目录 layouts/）只读兼容
    （api_layouts 合并列出，保存后以 tavottofile/ 里的为准）。"""
    ctx = ctx if ctx is not None else _request_ctx()
    store = project_store_dir(ctx)
    return LAYOUT_DIR if store is None else store


def _layout_read_dirs() -> list[Path]:
    """读画布的查找顺序：tavottofile/ → 旧项目 canvases/ → 数据目录 layouts/。

    schema 3 与 schema 4 是同一个列表：没有第二套目录、没有按 schema 分的子目录。"""
    ctx = _request_ctx()
    dirs = [project_layout_dir(ctx)]
    if ctx is not None:
        dirs.append(ctx.path / "canvases")
    dirs.append(LAYOUT_DIR)
    return dirs


def layout_path(name: str, base: Path | None = None) -> Path:
    name = re.sub(r"[^\w\-一-鿿]+", "_", name)
    if not name:
        abort(400)
    # 净化之后仍可能撞上收纳目录里 Tavotto 自己的文件名——那条路既能读出
    # 样式表，也能用一份画布把它盖掉。
    engine_documents.require_user_document_stem(name)
    return (base if base is not None else LAYOUT_DIR) / f"{name}.json"


def _contained_layout_path(path: Path, root: Path) -> Path | None:
    real = engine_projectenv.contained_path(root, path.absolute())
    if real is None:
        return None
    resolved = Path(real)
    # 确认持的是规范文件名的锁；链接目标也必须落在这条锁带上。
    return resolved if _lock_stripe(resolved) == _lock_stripe(path) else None


def _layout_read_source(name: str) -> tuple[Path, Path] | None:
    """回排版的实际路径与来源目录，来源目录决定图表附件的存储归属。"""
    ctx = _request_ctx()
    main_dir = project_layout_dir(ctx) if ctx is not None else None
    for directory in _layout_read_dirs():
        # 每个来源都是项目根或数据根的直接子目录，根不能跟着来源的链接走。
        if main_dir is not None and directory == main_dir:
            # 主位置可能是目录形态（ADR 0211 第二期）：当前正文在 `<名>.tavotto/layout.json`，占位不是排版
            located = _locate_project_layout(name, directory)
            if located is not None and located.read_path is not None:
                path = _contained_read_path(located, directory.parent)
                if path is not None and path.exists():
                    return path, directory
            continue
        path = _contained_layout_path(layout_path(name, directory), directory.parent)
        if path is not None and path.exists() and not engine_layoutdir.is_placeholder(path):
            return path, directory
    return None


def _contained_read_path(located: "engine_layoutdir.Located", root: Path) -> Path | None:
    """当前正文的实际文件，要求落在项目 / 数据根里。旧形态（`<名>.json`）沿用原来的判据，目录形态的 `layout.json` 只看越界。"""
    path = located.read_path
    if path is None:
        return None
    if path == located.logical:
        return _contained_layout_path(path, root)
    real = engine_projectenv.contained_path(root, path.absolute())
    return None if real is None else Path(real)


def _locate_project_layout(name: str, directory: Path) -> "engine_layoutdir.Located | None":
    """主位置（项目 `tavottofile/`）里这个名字的当前正文在哪（只读）。读不了（越界链接 / 撞名）回 None。"""
    stem = layout_path(name, directory).stem
    located = engine_layoutdir.locate(directory, stem)
    if located.problem not in (None, engine_layoutdir.PROBLEM_TOO_NEW):  # 太新的只读照读
        return None
    return located


@app.get("/api/layouts")
def api_layouts():
    # 主位置 = 项目 tavottofile/；旧位置只读兼容，重名以主位置为准。
    # 收纳目录里还躺着 Tavotto 自己的文件（`_styles.json`），它们不是用户
    # 文档——不剔掉的话「打开画布」列表里会多出一条叫 `_styles` 的东西，
    # 点开是一份读不成画布的样式表。
    seen: dict[str, float] = {}
    ctx = _request_ctx()
    main_dir = project_layout_dir(ctx) if ctx is not None else None
    for directory in _layout_read_dirs():
        root = directory.parent
        real = engine_projectenv.contained_path(root, directory.absolute())
        if real is None or not Path(real).is_dir():
            continue
        if main_dir is not None and directory == main_dir:
            # 主位置：目录形态的排版按 `<名>.tavotto/` 列，占位不算排版（ADR 0211 第二期）
            for located in engine_layoutdir.list_layouts(Path(real)):
                if located.stem in seen:
                    continue
                path = _contained_read_path(located, root)
                if path is None:
                    continue
                try:
                    seen[located.stem] = path.stat().st_mtime
                except OSError:
                    continue
            continue
        for candidate in Path(real).glob("*.json"):
            if not engine_documents.is_user_document_stem(candidate.stem):
                continue
            if candidate.stem in seen:
                continue
            path = _contained_layout_path(candidate, root)
            if path is None or engine_layoutdir.is_placeholder(path):
                continue
            # 断链或 glob 后消失的条目不占名字，同名的合法后备文件仍可用。
            try:
                seen[candidate.stem] = path.stat().st_mtime
            except OSError:
                continue
    names = sorted(seen, key=lambda n: seen[n], reverse=True)
    # `modified`（加字段，老前端不认也无妨）：每份文档的修改时间（epoch 秒），
    # 「打开」列表在名字旁写「几分钟前」——只是展示，排序仍以 `layouts` 的顺序为准
    return jsonify({"layouts": names, "modified": {n: seen[n] for n in names}})


def _verify_document_chart_sources(document: dict, storage_root: Path) -> None:
    if not _has_chart_state(document):
        return
    from .engine import documentassets

    try:
        for obj in _doc_objects(document):
            if obj.get("chart") is not None:
                documentassets.load_source(
                    storage_root,
                    obj["chartSource"],
                    source_id=obj["fileId"],
                    scene_digest=obj["chart"]["model"]["scene_digest"],
                )
    except documentassets.DocumentAssetError as exc:
        raise engine_documents.DocumentError(exc.code, exc.detail, status=422) from exc


def _autosave_source_store(path: Path, revision: str) -> Path:
    state, _status = engine_layoutsession.read_readonly()
    owners = state["owners"]
    if path.stem not in owners or engine_layoutsession.owner_is_stale(state, path.stem, revision):
        return project_layout_dir()
    owner = owners[path.stem]
    return LAYOUT_DIR if owner is None else engine_config.project_store_dir(Path(owner))


def serve_document(path: Path, *, autosave: bool = False, source_storage: Path | None = None):
    """把一份文档原样交出去，并附上**它这一份**的内容修订号。

    自动保存与命名画布文件走同一份实现，因为三条纪律对两者一字不差：

    * **读一次，发这一份，也 hash 这一份。** `send_file(p)` 再单独
      `content_revision(p)` 读第二遍的话，两次读之间文件被改过时 header 描述
      的是**另一份内容**——前端拿这个 header 当后续写入的基线，外部修改检测
      于是会放行一次真正的覆盖。
    * **不把文件句柄交出去。** `send_file` 的响应是 direct passthrough，句柄
      要等响应被消费完才关；Windows 上 `os.replace` 撞见一个还开着的目标就是
      `[WinError 5] Access is denied`——用户读过一次之后，下一次保存写不进去
      （POSIX 上换掉一个开着的文件完全合法，所以这条只在别人电脑上现形）。
    * **非有限数在读侧也挡**（ADR 0023 §3.2 的另一侧）：外部工具写进来的
      `NaN` / `Infinity` 后端读得动、浏览器 `JSON.parse` 读不动。原样发出去
      的后果是前端表现为「这份文档打不开」而磁盘上看起来好端端的；发一个带
      `code` 的 400 才说得清是哪个文件、坏在哪里。解析结果丢弃——这里只要
      判据，交出去的仍然是磁盘上那一份字节。
    """
    data = path.read_bytes()
    document = engine_documents.loads_document(data)
    if autosave:
        source_storage = _autosave_source_store(path, engine_atomicio.revision_of(data))
    # schema 4 的正文在读侧也过一遍来源身份判据；schema 2 / 3 的读路径不变
    # （旧文档只查骨架，读侧不加逐字段门）。
    if (
        isinstance(document, dict)
        and document.get("schema") == engine_documents.SCHEMA_CHART_PROJECT
    ):
        _validate_storage_document(document)
        _verify_document_chart_sources(
            document, source_storage if source_storage is not None else project_layout_dir()
        )
    resp = app.response_class(data, mimetype="application/json")
    resp.headers["Cache-Control"] = "no-store"
    # 内容 hash 放 header 而不是塞进 body——body 就是文档本身，多一个字段会
    # 跟着一路进 localStorage 兜底副本和版本快照。
    resp.headers["X-Tavotto-Revision"] = engine_atomicio.revision_of(data)
    return resp


@app.get("/api/layouts/<name>")
def api_layout_get(name):
    source = _layout_read_source(name)
    if source is None:
        abort(404)
    path, directory = source
    ctx = _request_ctx()
    source_storage = LAYOUT_DIR if directory == LAYOUT_DIR else project_layout_dir(ctx)
    resp = serve_document(path, source_storage=source_storage)
    if ctx is not None:
        # ⌘S 会把这份写到哪（ADR 0096）：永远是当前项目 `tavottofile/` 下的那个名字，
        # 哪怕这次是从旧位置读出来的（保存后以 tavottofile/ 为准）。收纳规则只有
        # `project_layout_dir()` 一份，前端不自己拼。百分号编码：header 只能是 latin-1。
        target = layout_path(name, _named_layout_dir(ctx)).relative_to(ctx.path)
        resp.headers["X-Tavotto-Layout-File"] = urllib.parse.quote(target.as_posix())
    return resp


@app.get("/api/layouts/<name>/agent-additions")
def api_layout_agent_additions(name):
    """「把 Agent 的改动并进来」（ADR 0208 §五、ADR 0212 第 5 期）：桌面拿着基线 `base_revision`、磁盘上已是别的修订号时，
    这中间是不是**只有** Agent 写过、写了什么（判据与对象差在 `engine/layoutannotate.agent_additions`，全部来自撤销留存）。

    只读、只认当前项目 `tavottofile/` 里的那份；不是就回 `{"available": false}`，桌面照旧走覆盖 / 另存。"""
    ctx = _request_ctx()
    base = request.args.get("base_revision") or ""
    if ctx is None or not base:
        return jsonify({"available": False})
    stem = layout_path(name, project_layout_dir(ctx)).stem
    try:
        got = engine_layoutannotate.agent_additions(ctx.path, stem, base)
    except engine_layoutannotate.LayoutError:
        got = None
    if got is None:
        return jsonify({"available": False})
    return jsonify({"available": True, **got})


@app.post("/api/layouts/<name>")
def api_layout_save(name):
    """用户点名的那次保存：「另存为」，以及 ⌘S 写回项目里绑定的那份排版（ADR 0096）。

    2026-08-29 之前这里是 `write_text` 直接盖：写到一半失败（磁盘满、断电、
    进程被杀）留下的是一个**截断的文件**，而它已经把上一份好文件顶掉了——
    产品里最显眼的一次保存，恰恰是唯一一处不原子的写入。

    **载荷与自动保存走同一份判据**（`documents.validate_document`，ADR 0023
    §5a 的条件——R-18 修好之后——已满足）：不是文档的东西、来自更新版本的
    schema，都在落盘之前挡下。以前这条路一个字段都不查，「来自更新的 Tavotto」
    的文档能原样写进 `tavottofile/`，随后每一次打开都被拒。非有限数照旧由
    `atomicio` 挡（那种文档写出去谁都读不回来）。
    """
    body = _validate_storage_document(request.get_json(force=True), require_sources=False)
    working_doc_id = request.args.get("working_doc_id")
    binding_intent = request.args.get("binding_intent")
    has_binding = working_doc_id is not None or binding_intent is not None
    if has_binding:
        if not engine_layoutsession.valid_doc_id(working_doc_id):
            return _bad_project_file_request()
        try:
            binding_intent = _project_file_query_sequence(binding_intent)
        except ValueError:
            return _bad_project_file_request()
    # `target=project`：⌘S 写回**项目里**那份排版文件（ADR 0096）。它不许退回数据
    # 目录——没打开项目时 `project_layout_dir()` 会静默落到 `layouts/`，用户以为存进
    # 了项目，换台电脑才发现项目文件夹里什么都没有。于是这一档先要项目（409 no_project）。
    ctx = current_ctx() if request.args.get("target") == "project" else _request_ctx()
    if ctx is not None:
        path = _project_layout_target(name, ctx)
        if path is None:
            return jsonify(
                {
                    "error": "排版文件只能保存在当前项目的 tavottofile/ 里",
                    "code": "layout_outside_project",
                }
            ), 400
    else:
        path = layout_path(name, _named_layout_dir(ctx))
    if has_binding and ctx is None:
        return _bad_project_file_request()
    # 外部修改检测走**自动保存那一份**判据（`_revision_conflict` / `REVISION_ABSENT` /
    # `_external_change`，都定义在下面的自动保存那一段）。另写一份判据是这条
    # issue 的反面：同一个问题在产品里有两个答案，而「另存为」那个答案是
    # 「没有答案」——改造前这条路只有 validate + 原子写，两个窗口对同名画布
    # 各存一次，后写的整份盖掉先写的，**而两边都收到 200**。
    base_revision = request.args.get("base_revision")
    # 判据与写入之间不能有缝：中间放开一瞬，两个窗口就能双双判「没冲突」
    # 然后一前一后落盘。锁按落盘路径取，与自动保存共用同一条锁带——同一个
    # 文件被两条路同时写时，它们必须互斥。
    with _document_lock(path):
        pending = None
        if has_binding:
            try:
                pending = engine_layoutsession.pending_project_file(
                    engine_layoutsession.project_key(ctx.path),
                    working_doc_id,
                    binding_intent,
                    name=path.stem,
                    file=path.relative_to(ctx.path).as_posix(),
                )
            except ValueError:
                return _bad_project_file_request()
            except OSError:
                return _session_unavailable()
        # 项目里的排版可能是目录形态（ADR 0211 第二期）：锁与身份是逻辑路径 `<名>.json`，
        # 「当前正文」与它的修订号以 `engine_layoutdir` 为准（占位不是正文）
        located = engine_layoutdir.locate(path.parent, path.stem) if ctx is not None else None
        if base_revision:
            try:
                current = (
                    located.current_revision()
                    if located is not None
                    else engine_atomicio.existing_revision(path)
                )
            except OSError:
                return _revision_unreadable()
            if _revision_conflict(base_revision, current):
                return _external_change(current, located.read_path if located is not None else path)
        _named_layout_dir(ctx, create=True)
        snapshot_warnings = _freeze_document_sources(body)
        try:
            if ctx is not None:
                revision = engine_layoutdir.write(
                    path.parent,
                    path.stem,
                    body,
                    doc_id=working_doc_id if has_binding else None,
                )
            else:
                engine_atomicio.write_json(path, body, indent=1)
        except engine_layoutdir.LayoutDirError as exc:
            return _layout_dir_refused(exc.code)
        except engine_atomicio.AtomicWriteError as exc:
            if ctx is not None and _is_read_only_failure(exc):
                return _layout_read_only()
            raise
        # **在锁里读**：放到锁外读的话，交回去的可能是另一个窗口刚写下的那份
        # 内容的 hash，于是下一次写会带着一个「不是我写的」基线过来。
        if ctx is None:
            revision = engine_atomicio.content_revision(path)
        project_file = None
        if has_binding:
            project_file = pending
            if pending["state"] == "pending" and revision is None:
                project_file = {"state": "unavailable"}
            elif pending["state"] == "pending":
                try:
                    project_file = engine_layoutsession.commit_project_file(
                        engine_layoutsession.project_key(ctx.path),
                        working_doc_id,
                        pending["ticket"],
                        revision=revision,
                    )
                except OSError:
                    # 正文已经落盘；不能把关联失败报成正文失败并诱导覆盖重试。
                    project_file = {"state": "unavailable"}
    out = {
        "ok": True,
        "revision": revision,
        "name": path.stem,
        "figure_snapshots": _document_svg_references(body),
        **_document_save_extras(body),
    }
    if snapshot_warnings:
        out["svg_snapshot_warnings"] = snapshot_warnings
    if has_binding:
        out["project_file"] = project_file
    if ctx is not None:
        # 「已保存到项目：tavottofile/<名>.json」——相对项目根、正斜杠。名字经过
        # `layout_path` 的净化，用户输入的和落盘的可能不是同一个字符串，界面要说后者。
        out["file"] = path.relative_to(ctx.path).as_posix()
    return jsonify(out)


#: 「这个卷 / 目录不让写」的 errno：只读卷（EROFS）与没有写权限（EACCES / EPERM）。
#: 用户的下一步都一样——换个位置或改权限，重试不会变好，所以不报成可重试的 500。
_READ_ONLY_ERRNOS = frozenset({errno.EROFS, errno.EACCES, errno.EPERM})


def _is_read_only_failure(exc: "engine_atomicio.AtomicWriteError") -> bool:
    cause = exc.__cause__
    return isinstance(cause, OSError) and cause.errno in _READ_ONLY_ERRNOS


def _layout_dir_refused(code: str):
    """目录形态的守卫不过（链接 / 撞名 / 容器太新）：一个字节没写。"""
    if code == engine_layoutdir.PROBLEM_SYMLINK:
        return jsonify(
            {
                "error": "排版文件只能保存在当前项目的 tavottofile/ 里",
                "code": "layout_outside_project",
            }
        ), 400
    messages = {
        engine_layoutdir.PROBLEM_COLLISION: "项目里已有一份只差大小写的同名排版，这次没有写入",
        engine_layoutdir.PROBLEM_TOO_NEW: "这份排版来自更新的 Tavotto，请先检查更新，这次没有写入",
    }
    return jsonify({"error": messages.get(code, code), "code": code}), 409


def _layout_read_only():
    return jsonify({"error": "项目文件夹是只读的，排版没有写进去", "code": "layout_read_only"}), 403


def _revision_unreadable():
    """目标文件在，但读不出来（没有读权限 / 被别的程序独占）：核对不了它是不是我上次那份，
    就不写——`_revision_conflict` 会把读不出当成「被删了」放行，那等于闭着眼整份覆盖。"""
    return jsonify(
        {
            "error": "磁盘上的这份文件读不出来，无法确认它的内容，这次没有写入",
            "code": "revision_unreadable",
        }
    ), 409


def _project_layout_target(name: str, ctx: "ProjectCtx") -> Path | None:
    """项目里一份排版文件的落盘路径，**只能**落在这个项目的 `tavottofile/` 下。

    名字这一维由 `layout_path` 的净化管住（`/`、`..` 都会变成 `_`）；剩下两条逃逸
    路径都是符号链接，净化看不见：

    * `tavottofile/` 本身是一条指向项目外的链接——原子写跟着它把文件写到别处；
    * `tavottofile/<名>.json` 是一条链接——`os.replace` 会把链接换成普通文件，
      用户在项目里摆好的链接被静默拆掉，而链接指着的那份（可能在项目外）停在旧版本。

    两种都拒（`None` → 调用方回 400 `layout_outside_project`），不替用户挑一个解释。
    """
    base = _named_layout_dir(ctx)
    path = layout_path(name, base)
    if not base.resolve().is_relative_to(ctx.path.resolve()) or path.is_symlink():
        return None
    # 目录形态（ADR 0211 第二期）：`<名>.tavotto/` 与里面的 `layout.json` / 清单同样不许是链接
    if engine_layoutdir.locate(base, path.stem).problem == engine_layoutdir.PROBLEM_SYMLINK:
        return None
    return path


# ------------------------- 文档自动保存（磁盘） ------------------------------
# 文档主体的可靠落盘：localStorage 只留轻量索引与崩溃兜底副本。
# 原子写（tmp + replace），按前端 documentId 一档。
AUTOSAVE_DIR = LAYOUT_DIR / engine_documents.AUTOSAVE_DIRNAME


def _autosave_path(doc_id: str) -> Path:
    doc_id = re.sub(r"[^\w\-]+", "_", doc_id)
    if not doc_id:
        abort(400)
    return _autosave_directory() / f"{doc_id}.json"


#: 文档落盘的「读修订号 → 判冲突 → 写」必须是一个原子段。
#:
#: 判据本身是对的（`_revision_conflict` 两条边都钉住了），但**判完到写完之间
#: 没有互斥**，于是它只在请求串行时成立：两个标签页同时保存同一份文档时，
#: 双方都能在对方落盘之前读到旧的修订号、双方都判「没冲突」，后写的那个把先写
#: 的整份盖掉——**而两边都收到 200**。这正是 `absent` 哨兵要挡的那个场景
#: （两个标签页同时新建同一份文档），只是被交错执行绕了过去。
#:
#: 用**固定条数的锁带**而不是「doc_id → 锁」的表：锁表要自己治理生命周期
#: （什么时候能删掉一把锁没有可靠信号，而它会随打开过的文档数一直长），
#: 锁带的内存是常数。不同文档偶尔共用一把锁只是多串行一点点，正确性不受影响。
# 锁带与判据的唯一出处在 `engine/doclock.py`（ADR 0208 第 2 期：插件的排版写入口与这里共用同一把跨进程锁）
_DOCUMENT_LOCKS = engine_doclock.LOCKS
_DOCUMENT_LOCKS_HELD = engine_doclock.HELD


#: 等槽位文档锁的上限（秒；要大于持锁方最长的合理停顿——有用例会让持锁方停 10 s）。超时抛 `SessionStateUnavailable` → 503 `session_unavailable`，正文一个字节没写
DOCUMENT_LOCK_TIMEOUT_S = 30.0


def _DocumentLock(stripe: int) -> engine_doclock.DocumentLock:  # noqa: N802 — 保留旧名：调用方与用例都按它取锁
    """一个条带的「线程锁 + 跨进程文件锁」（实现在 `engine/doclock.py`）；等锁上限读本模块的 `DOCUMENT_LOCK_TIMEOUT_S`。"""
    return engine_doclock.DocumentLock(stripe, DOCUMENT_LOCK_TIMEOUT_S)


def _holds_document_lock() -> bool:
    """本线程此刻是否持着任一文档锁条带（锁不可重入：持着时不许再去拿全部条带）。"""
    return getattr(_DOCUMENT_LOCKS_HELD, "depth", 0) > 0


@contextlib.contextmanager
def _all_document_locks():
    """按条带升序拿下**全部**文档锁（跨进程）：期间没有任何文档 / 版本 / 自动保存能提交。

    只给导出快照回收用（扫描引用到删除必须是一个原子段）。顺序全局固定为升序，
    与「每个写者只持一个条带」的规则一起保证不死锁；调用方自己不得持有任何条带。
    """
    if _holds_document_lock():
        raise RuntimeError("all document locks requested while holding one")
    with contextlib.ExitStack() as stack:
        for stripe in range(len(_DOCUMENT_LOCKS)):
            stack.enter_context(_DocumentLock(stripe))
        yield


_lock_stripe = engine_doclock.lock_stripe


def _document_lock(path: Path) -> engine_doclock.DocumentLock:
    """按**落盘路径**取锁，不按 doc_id / 画布名：`_autosave_path` 与
    `layout_path` 都会把非法字符归一成 `_`，于是两个不同的名字可能指向同一个
    文件——按名字分锁的话，那两个请求以为自己各写各的。

    自动保存、命名画布文件（「另存为」）、槽位清理三条路共用这一条锁带：同一个
    文件被两条路同时动时它们必须互斥。**锁不可重入**——持锁期间不要再去锁
    另一个路径（槽位清理因此放在写入的锁段之外）。

    **锁是跨进程的**（`state/doclocks/<条带>.lock` 上的文件锁 + 进程内线程锁）：两个 Tavotto 进程共用
    一个数据目录时，「判冲突 → 写正文 → 读 revision → 提交归属」同样是一个原子段，否则 F 的归属会
    记在 G 的正文 revision 上。条带下标用 `zlib.crc32(NFC+casefold 后的文件名)`：**不能用 `hash()`**（每个进程盐不同），
    也不能用整条路径字符串（符号链接别名 / 大小写不同的写法会让两个进程选到不同的锁；锁文件在数据目录 realpath 下）。
    不同文档偶尔共用一个条带只是多串行一点点。Windows 的 `msvcrt` 那条腿
    只有 CI 验证。拿不到（30 s）抛 `SessionStateUnavailable`，由 `_session_unavailable_handler` 回 503。

    **与会话状态锁（`engine/layoutsession._LOCK`）的顺序全局固定：文档锁 → 会话锁**。
    自动保存（写正文 + `commit_slot`）、DELETE、清理（`remove_slot_unless_protected`）、
    `PUT /api/layout-session/last`（验槽位 + `set_last`）、教程重置都按这个顺序；
    会话锁内不读任何正文、不调需要文档锁的函数。反过来（持会话锁再取文档锁）会和上面任何一条路死锁。
    """
    return _DocumentLock(_lock_stripe(path))


@app.get("/api/autosave/<doc_id>")
def api_autosave_get(doc_id):
    p = _autosave_path(doc_id)
    if not p.is_file():
        abort(404)
    # 读失败（权限、坏扇区）**照旧往上抛成 500**，不折成 404：「读不动」不是
    # 「没有」——报成 404 的话前端会当成这份自动保存不存在，下一次写就以
    # `absent` 为基线，把一份确实存在、只是此刻读不出来的文件整份盖掉。
    # 交出去的三条纪律（读一次就发这一份 / 不把文件句柄交出去 / 读侧的非有限数
    # 闸）见 `serve_document`——命名画布文件那条路一字不差，所以只有一份实现。
    return serve_document(p, autosave=True)


def _autosave_newer_than(p: Path, base) -> int | None:
    """磁盘上这一份是否比调用方的基线更新？是则返回它的 updatedAt。

    乐观并发：`base` 是前端标签页最后一次成功落盘时的 updatedAt。磁盘上比它
    更新 = 另一个标签页在这中间存过一份，此时整份覆盖就是静默丢数据。
    没带基线（首次写、旧前端）一律放行；磁盘无文件、读不出来或没有 updatedAt
    也放行——自动保存是用户数据的最后一道，不能因为一个坏掉的旧槽位卡死。
    比较的是文档里的 updatedAt 而不是文件 mtime：同机多标签页共享同一个时钟。
    """
    if base is None:
        return None
    try:
        mine = int(base)
    except (TypeError, ValueError):
        return None
    # 解析走 `documents.loads_document`（读侧唯一入口）。**这一处的非有限数
    # 仍然只当「读不出来」处理**：`DocumentError` 是 `ValueError` 的子类，被
    # 下面这个 except 吞掉，于是这次写照常放行。那是有意的——这条兜底判据的
    # 既定纪律就是「自动保存是用户数据的最后一道，不能因为一个坏掉的旧槽位
    # 卡死」，而放行的结果恰恰是用一份好内容换掉那个坏文件。坏在哪里由
    # `GET /api/autosave/<id>` 说（那条路 400 + `non_finite_on_disk`）。
    try:
        theirs = engine_documents.loads_document(p.read_bytes()).get("updatedAt")
    except (OSError, ValueError, AttributeError):
        return None
    if isinstance(theirs, (int, float)) and not isinstance(theirs, bool) and theirs > mine:
        return int(theirs)
    return None


def document_summary(path: Path) -> dict | None:
    """磁盘上这一份的结构化摘要 —— 冲突时回答「那边现在是什么」。

    **不做文本 diff**（Prompt 03 §七 明说不需要）：用户在冲突面板上要判断的是
    「磁盘上那份是不是我想要的」，对象数、画布数、schema、两个时间就够了。
    逐行 diff 对一份布局 JSON 也没有意义——里面全是坐标。

    两个时间是**两个维度**，都给：`updatedAt` 是文档自报的编辑时刻（外部工具
    改完可能一动不动），`mtime` 是文件系统记的最后写入时刻（`touch` 一下就变）。
    只报一个，另一类外部修改就在摘要里隐形。

    读不出来（文件不在 / 不是 JSON / 不是对象）返回 `None`：那是「磁盘上没有
    可比较的东西」，不是「摘要里各项为 0」——后者会让前端把一个空壳画成
    「对方把文档清空了」。
    """
    # 同样走读侧唯一入口。含 NaN 的那份在这里归到「不是 JSON」那一档
    # （`DocumentError` 是 `ValueError` 的子类，被这个 except 收走）——摘要的
    # 契约就是"读不出来 → None"，而它的两个调用方都不能抛：一个是 409 冲突
    # 响应的一部分（抛出去会把 409 变成 400，用户看到的是另一件事），一个是
    # `/api/autosave/<id>/summary`（None → 404）。**原因由 GET 那条路负责说清**。
    try:
        raw = engine_documents.loads_document(path.read_bytes())
        mtime = int(path.stat().st_mtime * 1000)
    except (OSError, ValueError):
        return None
    if not isinstance(raw, dict):
        return None
    canvases = raw.get("canvases")
    return {
        "schema": raw.get("schema"),
        "canvases": len(canvases) if isinstance(canvases, list) else 1,
        "objects": len(_doc_objects(raw)),
        "updatedAt": raw.get("updatedAt"),
        "mtime": mtime,
        "name": (raw.get("project") or {}).get("name")
        if isinstance(raw.get("project"), dict)
        else None,
        "revision": engine_atomicio.content_revision(path),
    }


def _external_change(current: str | None, path: Path | None):
    """「磁盘上那份不是我以为的那份」的 409 —— **自动保存与另存为共用这一份**。

    两条路给前端的形状必须逐字相同：前端的出口只有一套（重新加载 / 明确覆盖 /
    另存为），而「明确覆盖」拿的正是这里回的 `revision` 当下一次的基线
    （ADR 0024 §3c：**不是清空基线**——清空等于用户按一次覆盖就把这份文档的
    外部修改检测永久关掉了）。
    """
    return jsonify(
        {
            "error": "磁盘上的这份排版已被 Tavotto 之外的改动覆盖过",
            "code": "external_change",
            "revision": current,
            "summary": document_summary(path) if path is not None else None,
        }
    ), 409


#: `base_revision` 的哨兵与判据：唯一出处 `engine/doclock.py`（两侧故意不对称，说明在那里）
REVISION_ABSENT = engine_doclock.REVISION_ABSENT
_revision_conflict = engine_doclock.revision_conflict


@app.put("/api/autosave/<doc_id>")
def api_autosave_put(doc_id):
    body = _validate_storage_document(request.get_json(force=True), require_sources=False)
    has_project_file_edit = "project_file_edit" in request.args
    has_project_file_recovery = "project_file_recovery" in request.args
    project_file_edit = None
    project_file_recovery = None
    if has_project_file_recovery and not has_project_file_edit:
        return _bad_project_file_request()
    if has_project_file_edit:
        if not engine_layoutsession.valid_doc_id(doc_id):
            return _bad_project_file_request()
        try:
            project_file_edit = json.loads(request.args["project_file_edit"])
            if has_project_file_recovery:
                project_file_recovery = json.loads(request.args["project_file_recovery"])
        except (ValueError, RecursionError):
            return _bad_project_file_request()
    p = _autosave_path(doc_id)
    # 外部修改检测（R-08）：`base_revision` 是调用方最后一次**读到或写成功**的
    # 那一份的内容 hash。磁盘上现在的 hash 与它不同 = 这中间有人动过这个文件，
    # 而那个人不一定是另一个 Tavotto 标签页——脚本、同步盘、编辑器都算。
    #
    # 它**强于** `base`（updatedAt 比较）：外部工具改完文档往往一个字节的
    # updatedAt 都不动，甚至写回一个更小的值，那种改动 `base` 一律放行。
    # 所以带了 `base_revision` 就以它为准，`base` 只服务不发修订号的旧前端。
    base_revision = request.args.get("base_revision")
    # 判据与写入之间不能有缝：中间放开一瞬，两个标签页就能双双判「没冲突」
    # 然后一前一后落盘，后写的把先写的整份盖掉。锁按落盘路径取（见
    # `_document_lock`），不同文档互不阻塞。
    with _document_lock(p):
        # 新教程副本已发布而旧固定 ID 槽位尚未清掉时，reset 的错误回包可能让
        # 前端继续编辑。此时拒绝向该槽位写新进度：否则下次 /tutorial/open 会把
        # 它当旧槽位删除。清理与这次检查持同一把文档锁，跨进程也不会插入。
        if engine_tutorial.cleanup_pending_path().exists():
            try:
                tutorial_doc_id = engine_tutorial.tutorial_metadata()["document_id"]
            except engine_tutorial.TutorialError:
                tutorial_doc_id = doc_id  # 清理意图在、资源读不到时关门
            if doc_id == tutorial_doc_id:
                return _tutorial_error(
                    engine_tutorial.TutorialError("tutorial_reset_incomplete", "旧教程排版没清掉")
                )
        current = None
        if base_revision or has_project_file_edit:
            try:
                current = engine_atomicio.existing_revision(p)
            except OSError:
                return _revision_unreadable()
        if has_project_file_edit:
            try:
                engine_layoutsession.validate_project_file_edit(
                    project_file_edit,
                    current,
                    **({"recovery": project_file_recovery} if has_project_file_recovery else {}),
                )
            except ValueError:
                return _bad_project_file_request()
        if base_revision:
            if _revision_conflict(base_revision, current):
                return _external_change(current, p)
        else:
            theirs = _autosave_newer_than(p, request.args.get("base"))
            if theirs is not None:
                return jsonify(
                    {
                        "error": "这份排版已在其他窗口保存了更新的版本",
                        "code": "stale_write",
                        "theirs": theirs,
                    }
                ), 409
        project_file_owner = None
        if has_project_file_edit:
            try:
                project_file_owner = _layout_session_owner()
                if has_project_file_recovery and not isinstance(project_file_owner, str):
                    return _bad_project_file_request()
                if isinstance(project_file_owner, str):
                    prepared = engine_layoutsession.prepare_project_file_edit(
                        doc_id,
                        project_file_owner,
                        project_file_edit,
                        actual_base_revision=current,
                        **(
                            {"recovery": project_file_recovery} if has_project_file_recovery else {}
                        ),
                    )
                    if prepared["state"] != "accepted":
                        return jsonify(
                            {
                                "error": "这份排版的编辑基线需要重新核对，本次没有写入",
                                "code": "stale_write",
                                "project_file": prepared,
                            }
                        ), 409
            except ValueError:
                return _bad_project_file_request()
            except OSError:
                return _session_unavailable()
        _autosave_directory(create=True)
        snapshot_warnings = _freeze_document_sources(body)
        engine_atomicio.write_json(p, body)
        # revision = 落盘后的内容 hash。外部修改检测拿它当下一次写入的基线：
        # 「我上次写的就是这一份」比「文件的 mtime 是多少」结实得多。
        # **在锁里读**：放到锁外读的话，返回给 A 的可能是 B 刚写下的那份内容的
        # hash，于是 A 的下一次写会带着一个「不是我写的」基线过来。
        revision = engine_atomicio.content_revision(p)
        # 槽位归属 + 晋升 pending 的 last 与正文在**同一把文档锁**里提交（文档恢复可靠性 R6）：
        # 以前归属在锁外记，F/G 两个项目同 docId 交错保存时，旧请求的归属回调能晚于新正文落地、把归属
        # 改回旧项目。锁顺序全局固定：文档锁 → 会话锁。
        # 元数据失败**不让这次保存失败**（内容已经落盘了，revision 如实回），但要让客户端知道：
        # `metadata: "failed"`。注意这不是跨文件崩溃事务——进程死在两个文件之间时靠
        # `owner_revisions` 与槽位 revision 对不上来识别（该归属按「待核对」处理）。
        project_file = {}
        metadata = _commit_autosave_metadata(
            p.stem,
            revision,
            **(
                {
                    "project_file_edit": project_file_edit,
                    "actual_base_revision": current,
                    "project_file": project_file,
                    "owner": project_file_owner,
                    **(
                        {"project_file_recovery": project_file_recovery}
                        if has_project_file_recovery
                        else {}
                    ),
                }
                if has_project_file_edit
                else {}
            ),
        )
    # 槽位（本机崩溃缓冲）已经落盘：项目里的工作副本在它**之后**写，写不成它也还在。
    # 放在槽位锁**外**：文档锁不可重入，两个路径的条带可能相同。
    project_layout = _autosave_into_project(doc_id, body, request.args.get("project_write"))
    # 清理放在锁**外**：`_document_lock` 不可重入，而清理要去锁别的路径。
    _prune_autosave_slots(p)
    return jsonify(
        {
            "ok": True,
            "figure_snapshots": _document_svg_references(body),
            "saved_at": int(time.time() * 1000),
            "revision": revision,
            "metadata": metadata,
            **({"project_layout": project_layout} if project_layout is not None else {}),
            **({"project_file": project_file} if has_project_file_edit else {}),
            **_document_save_extras(body),
            **({"svg_snapshot_warnings": snapshot_warnings} if snapshot_warnings else {}),
        }
    )


def _same_layout_content(a: dict, b: dict) -> bool:
    """两份排版除了编辑时刻 `updatedAt` 之外逐字段相同（经 JSON 往返：与落盘的表示一致）。"""
    strip = lambda d: {k: v for k, v in d.items() if k != "updatedAt"}  # noqa: E731
    try:
        return json.loads(json.dumps(strip(a), sort_keys=True)) == json.loads(
            json.dumps(strip(b), sort_keys=True)
        )
    except (TypeError, ValueError):
        return False


def _autosave_into_project(doc_id: str, body: dict, raw_spec: str | None) -> dict | None:
    """自动保存把工作副本写进项目的 `tavottofile/<名>.tavotto/layout.json`（ADR 0211 第二期 PR 2；写入端开关后面）。

    **只有前端明说要写（`project_write`）、开关开着、开着项目、归属是这个项目、文档有内容时才写**；其余回 `None`
    （响应里没有 `project_layout`，与改造前逐字相同）。回 `{state, ...}`，`state` 取值：

    * `saved`（`name` / `file` / `revision`）：写成了；
    * `external_change`（`revision` / `summary`）：磁盘上那份不是我上次写的那份——**不覆盖**，前端走现有冲突裁决；
    * `read_only`：这个文件夹确实写不进去（前端一行灰字，修改存在本机）；
    * `busy`：瞬时失败（Windows 上杀毒软件 / 另一个进程占着，已退避重试）——**不是只读**，下次自动保存再写；
    * `skipped`：没内容（空白排版不建目录）/ 归属对不上；`refused`：守卫不过（链接 / 撞名 / 容器太新）；`failed`：其它写失败。
    """
    if raw_spec is None or not engine_layoutdir.writer_enabled():
        return None
    try:
        spec = json.loads(raw_spec)
    except (ValueError, RecursionError):
        return None
    if not isinstance(spec, dict):
        return None
    ctx = _request_ctx()
    if ctx is None or _layout_session_owner() != engine_layoutsession.project_key(ctx.path):
        return {"state": "skipped"}
    # 第一期的「空白排版不留东西」只管**新建**工作副本：已有的工作副本必须收到空文档的更新（删光最后一个对象也是用户的编辑），
    # 否则项目里的 layout.json 停在删除之前，换电脑 / 挪走重开会把删掉的对象找回来。是不是新建要等定位到目录才知道（下面锁里）
    empty = not engine_projecthistory.doc_objects(body)
    store = project_layout_dir(ctx)
    if not os.access(ctx.path, os.W_OK):
        return {"state": "read_only"}
    name, base = spec.get("name"), spec.get("base")
    if name is not None and not isinstance(name, str):
        return {"state": "refused"}
    if base is not None and not isinstance(base, str):
        return {"state": "refused"}
    try:
        if isinstance(name, str) and name:
            stem = layout_path(name, store).stem
        else:
            found = engine_layoutdir.find_by_doc_id(store, doc_id)
            project = body.get("project")
            stem = (
                found.stem
                if found is not None
                else engine_layoutdir.suggest_name(
                    store, project.get("name") if isinstance(project, dict) else None
                )
            )
    except (OSError, engine_documents.DocumentError):
        return {"state": "failed"}
    target = _project_layout_target(stem, ctx)
    if target is None:
        return {"state": "refused"}
    try:
        with _document_lock(target):
            located = engine_layoutdir.locate(store, stem)
            current = located.current_revision()
            if current is None and empty:
                return {"state": "skipped"}  # 新建：没内容不建目录
            if current is not None:
                known = base
                if known is None and located.manifest and located.manifest.get("doc_id") == doc_id:
                    # 本机绑定丢了（挪走 / 清了站点数据）但这份目录记着是这个 docId：清单里的修订号是提示，
                    # 对得上才算「这份还是我上次写的」
                    known = located.manifest.get("layout_revision")
                if known is None or _revision_conflict(known, current):
                    return {
                        "state": "external_change",
                        "name": stem,
                        "revision": current,
                        "summary": document_summary(located.read_path),
                    }
            if current is not None and located.read_path is not None:
                # 内容没变（只有编辑时刻 `updatedAt` 在动：手动保存 / 离开页面 / 切文档的冲刷都会重发同一份）：不重写——
                # 同步盘与 git 不该为没有变化的排版看到文件在动；修订号也就不被无谓地推进（否则刚读到修订号的另一处会撞上假冲突）
                try:
                    on_disk = engine_documents.loads_document(located.read_path.read_bytes())
                except (OSError, ValueError):
                    on_disk = None
                if isinstance(on_disk, dict) and _same_layout_content(on_disk, body):
                    return {
                        "state": "saved",
                        "name": stem,
                        "file": target.relative_to(ctx.path).as_posix(),
                        "revision": current,
                    }
            _named_layout_dir(ctx, create=True)
            revision = engine_layoutdir.write_retrying(store, stem, body, doc_id=doc_id)
    except engine_layoutsession.SessionStateUnavailable:
        return {"state": "busy"}
    except engine_layoutdir.LayoutDirError:
        return {"state": "refused"}
    except (
        OSError
    ) as exc:  # `AtomicWriteError` 与暂存目录 `mkdir` 直接抛的 PermissionError 一并分档
        kind = engine_layoutdir.classify_write_failure(exc)
        return {"state": {"read_only": "read_only", "transient": "busy"}.get(kind, "failed")}
    return {
        "state": "saved",
        "name": stem,
        "file": target.relative_to(ctx.path).as_posix(),
        "revision": revision,
    }


_OWNER_UNKNOWN = object()
_PROJECT_FILE_UNSET = object()


def _layout_session_owner():
    """这次请求的槽位属于哪个项目：项目键 / `None`（没开项目）/ `_OWNER_UNKNOWN`。

    与 `_request_ctx()` 同一套认法，只差一处：**指名了一个已经不在的项目时不抛**。自动保存
    从来不因 pj 失效而拒写（那份内容是用户的工作），归属在这时是「不知道」，不记。
    """
    try:
        ctx = _request_ctx()
    except NoProjectError:
        return _OWNER_UNKNOWN
    return engine_layoutsession.project_key(ctx.path) if ctx is not None else None


def _commit_autosave_metadata(
    doc_id: str,
    revision: str | None,
    *,
    project_file_edit: object = _PROJECT_FILE_UNSET,
    project_file_recovery: object = _PROJECT_FILE_UNSET,
    actual_base_revision: object = _PROJECT_FILE_UNSET,
    project_file: dict | None = None,
    owner: object = _PROJECT_FILE_UNSET,
) -> str:
    """正文刚写成功、**仍持着槽位的文档锁**时提交恢复元数据：归属、归属对应的 revision、pending 的晋升。

    回 `"ok"` / `"failed"`（会话状态写不进去 / 读不到可信状态；正文已落盘，下一次保存会补记）/
    `"owner_unknown"`（pj 已失效，归属不知道，按保数据合同照写正文、什么都不记）。
    """
    if owner is _PROJECT_FILE_UNSET:
        owner = _layout_session_owner()
    if project_file is not None:
        project_file.update(state="unavailable")
    if owner is _OWNER_UNKNOWN:
        return "owner_unknown"
    if revision is None:
        return "failed"
    try:
        result = engine_layoutsession.commit_slot(
            doc_id,
            owner,
            revision,
            **(
                {
                    "project_file_edit": project_file_edit,
                    "actual_base_revision": actual_base_revision,
                    **(
                        {"project_file_recovery": project_file_recovery}
                        if project_file_recovery is not _PROJECT_FILE_UNSET
                        else {}
                    ),
                }
                if project_file_edit is not _PROJECT_FILE_UNSET
                else {}
            ),
        )
    except OSError as exc:
        LOG.warning("自动保存槽位的恢复元数据记不下（%s）", exc)
        return "failed"
    if project_file is not None:
        project_file.update(result.get("project_file", {}))
        if project_file["state"] not in {"accepted", "skipped"}:
            return "failed"
    return "ok"


#: 自动保存槽位的磁盘上限。
#:
#: **2026-09-29 起（#715 PR-B）这是唯一的清理路径**：前端不再按本机 `tavotto.docIndex` 发
#: DELETE（换了 origin 的前端索引是空的，按它删会删错；而它挤掉的槽位本来也只是「本机列表里
#: 放不下了」，不是「用户不要了」）。参与清理的只有 `engine/layoutsession.py` 里**记着归属**的
#: 槽位，且各项目「上次开着的」那一份永不删；没有归属的旧槽位在找回入口（PR-C）上线前不动。
#:
#: 下面是 PR-B 之前的原文（历史）：主清理在前端：`documentStore.flushAutosave` 每次落盘都会把被 `tavotto.docIndex`
#: （`MAX_SLOTS = 12`）挤出去的文档的磁盘槽位一并 `DELETE` 掉。但那条路只在
#: 「同一个浏览器 profile 的索引还在」时有效——清过站点数据、换个浏览器、换台
#: 机器共用同一个数据目录、或者那次 DELETE 恰好失败（前端 `.catch(() => {})`），
#: 槽位就成了没有人再认领的孤儿，而这个目录**没有任何一条路会回收它们**：
#: 删除路径只有 `DELETE /api/autosave/<id>` 与教程重置两条。于是磁盘随「打开过
#: 多少份文档」线性增长，永不回落。
#:
#: 上限**刻意远高于前端的 12**：前端还认领着的槽位绝不能被这道兜底删掉，
#: 它只该够到那些已经没人认领的。按 mtime 从旧到新删——槽位每次自动保存都会
#: 被写一次，所以 mtime 就是「这份文档最后一次被编辑」。
AUTOSAVE_KEEP_SLOTS = 64
AUTOSAVE_KEEP_BYTES = 64 * 1024 * 1024
#: 字节上限**不许**把槽位数压到这个数以下。
#:
#: 自动保存槽位不是缓存，它是没另存过的文档的**主副本**（写盘成功之后前端就把
#: localStorage 里那份删掉了）。而字节上限是按大小算的：一份 10 MB 的文档下
#: 64 MB 只够 6 个槽，**比前端索引里还认领着的 12 个还少**——用户在菜单里点开
#: 「最近文档」，后端 404，工作没了。
#:
#: 所以两条上限的地位不一样：条数上限是这道兜底的主判据，字节上限只在**它之外**
#: 起作用。一个会删掉用户唯一一份副本的上限，比一个不设上限的目录坏得多。
#: 24 = 前端 `MAX_SLOTS` 的两倍，给多浏览器 profile 留余量。
AUTOSAVE_MIN_SLOTS = 24


def _prune_autosave_slots(keep: Path) -> list[str]:
    """把自动保存目录裁回上限，返回删掉的文件名。

    `keep` 是**这次刚写的那一份**，无论如何都不动它：它是用户此刻正在编辑的
    内容，而这个函数的整个存在理由是回收没人认领的旧槽位。

    删之前在**该文件自己的锁**里重新 stat 一次：扫描到删除之间有人写过它，
    说明它已经不是"最旧的那几个"了，跳过。少了这一步，一次并发保存可以被这
    条清理路径当场删掉，而那次保存已经回了 200。

    顺带回收被杀在 `os.replace` 之前的进程留下的 `<doc>.json.<pid>.<n>.tmp`
    （QA 2026-09-24 SCI-05-B2）：它们不以 `.json` 结尾，下面的条数 / 字节上限
    永远数不到，以前没有任何一条路会删它们。判据（年龄 + pid 已死）在
    `atomicio.reap_orphan_tmps`——tmp 的命名也出自那里。
    """
    directory = _autosave_directory()
    orphans = engine_atomicio.reap_orphan_tmps(directory)
    if orphans:
        LOG.info("自动保存目录清理：删掉 %d 个中断写入留下的临时文件", len(orphans))
    try:
        rows = []
        for entry in os.scandir(directory):
            if not entry.name.endswith(".json") or not entry.is_file():
                continue
            st = entry.stat()
            rows.append((st.st_mtime_ns, st.st_size, Path(entry.path)))
    except OSError:
        # 目录还不存在 / 读不动：没什么可裁的，也绝不能因此让这次保存失败。
        return []
    # 归属（#715 PR-B）：只有**记着归属**的槽位参与这道兜底。没有归属的旧槽位是 PR-B 之前
    # 留下的（多半正是 #715 里换了 origin 之后界面上找不回来的那些），在找回入口（PR-C）
    # 上线之前一个都不删——删了就再也找不回来了。各项目「上次开着的」那一份同样不删。
    try:
        owned = engine_layoutsession.owners()
        protected = engine_layoutsession.protected_doc_ids()
        engine_layoutsession.drop_owners_not_in(
            {path.stem for _m, _s, path in rows},
            lambda doc_id: (directory / f"{doc_id}.json").is_file(),
        )
    except OSError:
        return []
    rows = [r for r in rows if r[2].stem in owned and r[2].stem not in protected]
    rows.sort(key=lambda r: r[0], reverse=True)  # 新的在前
    total = 0
    victims: list[tuple[int, Path]] = []
    for i, (mtime_ns, size, path) in enumerate(rows):
        total += size
        over_bytes = total > AUTOSAVE_KEEP_BYTES and i >= AUTOSAVE_MIN_SLOTS
        if (i >= AUTOSAVE_KEEP_SLOTS or over_bytes) and path != keep:
            victims.append((mtime_ns, path))
    removed: list[str] = []
    for mtime_ns, path in victims:

        def _unlink(path: Path = path, mtime_ns: int = mtime_ns) -> bool:
            try:
                if path.stat().st_mtime_ns != mtime_ns:
                    return False
                path.unlink()
            except OSError:
                return False
            return True

        # 上面的 `protected` 只是快照：删之前在会话状态锁里重判一次（并发的「记成上次开着的」
        # 插不进判与删之间），删了当场忘掉它的归属——见 `remove_slot_unless_protected`
        try:
            with _document_lock(path):
                gone = engine_layoutsession.remove_slot_unless_protected(path.stem, _unlink)
        except OSError:  # 锁等不到：这次不清它，下次保存再清；绝不让已成功的保存回 5xx
            continue
        if gone:
            removed.append(path.name)
    if removed:
        LOG.info("自动保存槽位清理：删掉 %d 份无人认领的旧槽位", len(removed))
    return removed


@app.get("/api/autosave/<doc_id>/summary")
def api_autosave_summary(doc_id):
    """磁盘上那一份的结构化摘要（冲突面板用）。文件不在就是 404。"""
    summary = document_summary(_autosave_path(doc_id))
    if summary is None:
        abort(404)
    return jsonify(summary)


@app.delete("/api/autosave/<doc_id>")
def api_autosave_delete(doc_id):
    p = _autosave_path(doc_id)

    # 锁顺序：文档锁 → 会话锁。删文件与忘记录在同一把文档锁里，并发的自动保存不会在两者之间
    # 把归属记在一个已经删掉的槽位上；unlink 本身在**跨进程会话锁**里（`delete_slot`），和别的进程
    # 的 `set_last` 发布串行
    def _unlink() -> bool:
        if p.is_file():
            try:
                p.unlink()
            except OSError:
                pass
        return not p.exists()

    try:
        with _document_lock(p):
            engine_layoutsession.delete_slot(p.stem, _unlink)
    except OSError:
        return _session_unavailable()
    return jsonify({"ok": True})


# ------------------------- 会话状态（#715 PR-B） -----------------------------
# 「这个项目上次开着哪份排版」以数据目录为准（`engine/layoutsession.py`），前端 localStorage
# 只当缓存：桌面版换了端口 = 换了 origin = 一份空的 localStorage。两个端点都在 ADR 0008 的
# 认证之下（不进 `security._PUBLIC_PATHS`）；项目按 `_request_ctx()` 认，没开项目是单独一组。
# 回给前端的只有 doc_id / 名字 / 时间，不带项目路径。


def _slot_revision(doc_id: str) -> str | None:
    """槽位正文**此刻**的 revision（锁外读，只用来核对归属新鲜度）；槽位不在 / 读不出回 `None`。"""
    if not engine_layoutsession.valid_doc_id(doc_id):
        return None
    # 按目录列表匹配文件名，不拿请求里的 doc_id 拼路径（与 `_layout_owner_evidence` 同一做法）
    slot = _file_named(_autosave_directory(), doc_id)
    return engine_atomicio.content_revision(slot) if slot is not None else None


def _slot_recoverable(path: Path) -> tuple[bool, str | None]:
    """槽位 `path` 此刻是不是一份**能恢复**的正文：文件在、读得出、过 `loads_document` + `validate_document`。

    回 `(可恢复, 读到的那份字节的 revision)`。`set_last` 的 `slot_ok` 就是它：last 只指向可恢复的槽位。
    """
    try:
        raw = path.read_bytes()
    except OSError:
        return False, None
    revision = engine_atomicio.revision_of(raw)
    try:
        document = _validate_storage_document(engine_documents.loads_document(raw))
        if _has_chart_state(document):
            _verify_document_chart_sources(document, _autosave_source_store(path, revision))
    except (ValueError, RecursionError):
        return False, revision
    return True, revision


def _slot_signature(path: Path) -> tuple[int, int] | None:
    """槽位文件的 `(mtime_ns, size, sha1)`；不在 / 读不出回 None。只 stat，会话锁里也能用。"""
    try:
        st = path.stat()
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


def _session_unavailable():
    return jsonify(
        {
            "error": "会话状态此刻读不到或写不进去，上次打开的排版没有记下",
            "code": "session_unavailable",
        }
    ), 503


def _bad_project_file_request():
    return jsonify({"error": "项目文件关联参数不合法", "code": "bad_request"}), 400


def _project_file_query_sequence(value: object) -> int:
    """查询/路径中的整数只负责解码；范围由会话叶子的同一判据核验。"""
    if not isinstance(value, str) or re.fullmatch(r"[1-9][0-9]*", value) is None:
        raise ValueError("invalid binding intent")
    return int(value)


@app.get("/api/layout-session/project-file/<doc_id>")
def api_layout_project_file_get(doc_id):
    if not engine_layoutsession.valid_doc_id(doc_id):
        return _bad_project_file_request()
    ctx = current_ctx()
    key = engine_layoutsession.project_key(ctx.path)
    try:
        slot = _autosave_path(doc_id)
        with _document_lock(slot):
            view = engine_layoutsession.read_project_file(
                key, doc_id, actual_autosave_revision=engine_atomicio.existing_revision(slot)
            )
    except OSError:
        view = {"version": 1, "status": "unavailable"}
    response = jsonify(view)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.post("/api/layout-session/project-file/<doc_id>/reserve")
def api_layout_project_file_reserve(doc_id):
    body = request.get_json(silent=True)
    if (
        not engine_layoutsession.valid_doc_id(doc_id)
        or not isinstance(body, dict)
        or set(body) != {"name", "autosave_revision", "axis", "expected_binding_sequence"}
        or not isinstance(body["name"], str)
        or not body["name"]
    ):
        return _bad_project_file_request()
    ctx = current_ctx()
    target = _project_layout_target(body["name"], ctx)
    if target is None:
        return _bad_project_file_request()
    try:
        slot = _autosave_path(doc_id)
        with _document_lock(slot):
            result = engine_layoutsession.reserve_project_file(
                engine_layoutsession.project_key(ctx.path),
                doc_id,
                name=target.stem,
                file=target.relative_to(ctx.path).as_posix(),
                autosave_revision=body["autosave_revision"],
                axis=body["axis"],
                expected_binding_sequence=body["expected_binding_sequence"],
                actual_autosave_revision=engine_atomicio.existing_revision(slot),
            )
    except ValueError:
        return _bad_project_file_request()
    except OSError:
        return _session_unavailable()
    return jsonify(result)


@app.post("/api/layout-session/project-file/<doc_id>/confirm")
def api_layout_project_file_confirm(doc_id):
    body = request.get_json(silent=True)
    if (
        not engine_layoutsession.valid_doc_id(doc_id)
        or not isinstance(body, dict)
        or set(body) != {"name", "intent_sequence", "revision"}
        or not isinstance(body["name"], str)
        or not body["name"]
        or not isinstance(body["revision"], str)
    ):
        return _bad_project_file_request()
    ctx = current_ctx()
    key = engine_layoutsession.project_key(ctx.path)
    target = _project_layout_target(body["name"], ctx)
    if target is None:
        return _bad_project_file_request()
    try:
        engine_layoutsession.validate_project_file_edit(
            {"axis": None, "base_axis": None, "base_revision": body["revision"]}, None
        )
        # 不同时取AS和named两个非重入条带锁。票据由reserve持AS锁捕获，
        # 锁内按 GET 的顺序重新解析来源，只接受本锁带覆盖的文件。
        # commit 在会话锁内再次核完整票据/CAS，票据中的保存目标保持规范位置。
        with _document_lock(target):
            pending = engine_layoutsession.pending_project_file(
                key,
                doc_id,
                body["intent_sequence"],
                name=target.stem,
                file=target.relative_to(ctx.path).as_posix(),
            )
            if pending["state"] != "pending":
                return jsonify(pending)
            try:
                source = _layout_read_source(body["name"])
                path = source[0] if source is not None else None
                current = engine_atomicio.existing_revision(path) if path is not None else None
            except OSError:
                return _revision_unreadable()
            if current != body["revision"]:
                return _external_change(current, path)
            result = engine_layoutsession.commit_project_file(
                key, doc_id, pending["ticket"], revision=current
            )
    except ValueError:
        return _bad_project_file_request()
    except OSError:
        return _session_unavailable()
    return jsonify(result)


@app.delete("/api/layout-session/project-file/<doc_id>/intent/<sequence>")
def api_layout_project_file_cancel(doc_id, sequence):
    if not engine_layoutsession.valid_doc_id(doc_id):
        return _bad_project_file_request()
    ctx = current_ctx()
    try:
        result = engine_layoutsession.cancel_project_file_intent(
            engine_layoutsession.project_key(ctx.path),
            doc_id,
            _project_file_query_sequence(sequence),
        )
    except ValueError:
        return _bad_project_file_request()
    except OSError:
        return _session_unavailable()
    return jsonify(result)


@app.get("/api/layout-session")
def api_layout_session_get():
    """`{last, prev, pending, index}`：`last` 只指向可恢复的槽位（durable）、`prev` 是上一份 durable、
    `pending` 是还没有有效正文的最新打开意图；`index` 是会话状态的读取结果
    （`ok` / `missing` / `degraded` / `recovered`）。三个指针回之前都按 owner 冲突过滤。
    显式 `include_open_intent=1` 才加跨格式共同快照，默认响应保持旧四键。"""
    ctx = _request_ctx()
    key = engine_layoutsession.project_key(ctx.path) if ctx is not None else None
    include_open_intent = request.args.get("include_open_intent") == "1"
    try:
        view = engine_layoutsession.view_for(
            key,
            _slot_revision,
            lambda doc_id: _document_lock(_autosave_path(doc_id)),
            **({"include_open_intent": True} if include_open_intent else {}),
        )
    except OSError:  # 连会话锁都拿不到：当「读不到可信状态」说，不假装首次空
        view = {"last": None, "prev": None, "pending": None, "index": "degraded"}
        if include_open_intent:
            view["open_intent"] = {
                "version": engine_layoutsession.OPEN_INTENTS_VERSION,
                "status": "unavailable",
            }
    resp = jsonify(view)
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.put("/api/layout-session/last")
def api_layout_session_put_last():
    """记「这个项目想打开这份排版」。槽位已有可恢复的正文 → durable `last`；还没有 → 只记 `pending`，
    durable `last` 不动（旧前端「先 PUT last、再首次自动保存」的顺序由此不留悬空 last，首次保存成功时
    `commit_slot` 把 pending 晋升）。回 `{ok, last, state: "durable"|"pending", pending?}`。
    显式 `repair:true` 是后台补推：不分新打开意图；已被取代/无可信顺序分别回
    `superseded` / `unconfirmed`，正文保存不因此成为失败。"""
    body = request.get_json(silent=True)
    doc_id = body.get("doc_id") if isinstance(body, dict) else None
    name = body.get("name", "") if isinstance(body, dict) else None
    repair = body.get("repair", False) if isinstance(body, dict) else False
    if not engine_layoutsession.valid_doc_id(doc_id) or not isinstance(name, str):
        return jsonify({"error": "doc_id / name 不合法", "code": "bad_request"}), 400
    if type(repair) is not bool:
        return jsonify({"error": "repair 必须是布尔值", "code": "bad_request"}), 400
    ctx = _request_ctx()
    key = engine_layoutsession.project_key(ctx.path) if ctx is not None else None
    slot = _autosave_path(doc_id)
    try:
        # 验槽位与记 last 在槽位的文档锁里（锁顺序：文档锁 → 会话锁）：验完到记完之间清理删不掉它
        with _document_lock(slot):
            # 碰文件系统的路径一律取自目录列表（`_file_named`），不拿请求里的 doc_id 拼（CodeQL
            # py/path-injection）；`slot` 只当锁的键用
            found = _file_named(_autosave_directory(), doc_id)
            before = _slot_signature(found) if found is not None else None
            slot_ok, revision = _slot_recoverable(found) if found is not None else (False, None)
            sig = _slot_signature(found) if found is not None else None
            slot_ok = slot_ok and sig is not None and sig == before
            # 文档锁只在本进程内；别的进程（共用数据目录）可能在验证之后、发布之前删掉槽位。
            # 发布时在跨进程会话锁里再 stat 一眼（删除同样在会话锁里），变了就只记 pending
            result = engine_layoutsession.set_last(
                key,
                doc_id,
                name,
                slot_ok=slot_ok,
                current_revision=revision,
                slot_check=(lambda: _slot_signature(found) == sig)
                if slot_ok and found is not None
                else None,
                **({"repair": True} if repair else {}),
            )
    except engine_layoutsession.ForeignLayoutError:
        # 这份排版的槽位记在别的项目名下（#715 验收 P1）：不记成这个项目「上次开着的」。
        # 前端认这个 code，作废本机缓存里的这一条、不重推（`lib/projectDocs.LAYOUT_FOREIGN_CODE`）
        return jsonify(
            {
                "error": "这份排版属于另一个项目，不能记成这个项目上次打开的排版",
                "code": "layout_foreign",
            }
        ), 409
    except OSError:
        return _session_unavailable()
    return jsonify({"ok": True, **result})


def _file_named(directory: Path, doc_id: str) -> Path | None:
    """`directory` 里名为 `<doc_id>.json` 的文件（按目录列表匹配）；没有 / 目录不在回 None。"""
    try:
        return next(
            (
                p
                for p in directory.iterdir()
                if p.suffix == ".json" and p.stem == doc_id and p.is_file()
            ),
            None,
        )
    except OSError:
        return None


def _dir_named(directory: Path, name: str) -> bool:
    """`directory` 里有没有名为 `name` 的子目录（按目录列表匹配，不拿请求值拼路径）。"""
    try:
        return any(p.name == name and p.is_dir() for p in directory.iterdir())
    except OSError:
        return False


def _runtime_ref(file_id: str) -> tuple[str, str]:
    """`runtime:<相对脚本>#<图名>` → (脚本, 图名)。绝对路径只留最后一段——候选列表不回本机路径。"""
    script, _sep, figure = file_id[len("runtime:") :].partition("#")
    return _relative_name(script), figure


def _relative_name(name: str) -> str:
    norm = name.replace("\\", "/")
    if norm.startswith("/") or re.match(r"^[A-Za-z]:", norm) or ".." in norm.split("/"):
        return norm.rstrip("/").rsplit("/", 1)[-1]
    return norm


def _project_owner_evidence(doc_id: str, ctx, doc: dict | None) -> tuple[str, str | None]:
    """owners 没有（可信的）记录时的两条旁证：当前项目的时间线、槽位里面板引用的素材。`doc` 是槽位正文
    （调用方读好的；`None` = 读不到，不看素材那一条）。"""
    if ctx is None:
        return "unknown", None
    # 按**目录里已有的文件名**去找，不拿请求里的 doc_id 拼路径（它虽然已过 `valid_doc_id`，
    # 只读端点也不给路径注入留口子）
    store = project_store_dir(ctx)
    if store is not None:
        versions = engine_documentformat.versions_dir(store, VERSIONS_DIR)
        if _file_named(versions, doc_id) is not None or _dir_named(
            versions, f"{doc_id}{engine_versionstore.STORE_SUFFIX}"
        ):
            return "this", "versions"
    if doc is None:
        return "unknown", None
    root = Path(ctx.path).resolve()
    panels = [o for o in _doc_objects(doc) if o.get("type") == "panel"]
    # 只有 schema 4 有图表面板语义；schema 2 / 3 里夹带的 `chartSource` 仍按
    # 普通面板的素材引用处理（旧文档只查骨架，不能在这里解引用一个不存在的
    # `chart`——那是 KeyError / 500，不是归属判断）。
    chart_document = doc.get("schema") == engine_documents.SCHEMA_CHART_PROJECT
    chart_panels = [o for o in panels if chart_document and "chartSource" in o]
    if chart_panels:
        from .engine import documentassets

        try:
            for panel in chart_panels:
                documentassets.load_source(
                    project_layout_dir(ctx),
                    panel["chartSource"],
                    source_id=panel["fileId"],
                    scene_digest=panel["chart"]["model"]["scene_digest"],
                )
        except (documentassets.DocumentAssetError, engine_documents.DocumentError, OSError):
            return "unknown", None
    files = [
        o.get("fileId")
        for o in panels
        if not (chart_document and "chartSource" in o)
        and isinstance(o.get("fileId"), str)
        and not o["fileId"].startswith("runtime:")
    ]
    if not files and not chart_panels:
        return "unknown", None
    for rel in files:
        p = (root / rel).resolve()
        if not p.is_relative_to(root) or not p.is_file():
            return "unknown", None
    return "this", "assets"


def _layout_owner_evidence(doc_id: str, ctx) -> tuple[str, str | None, bool, str | None]:
    """`_layout_owner_evidence_locked` 在槽位的文档锁里跑：会话状态（owners / owner_revisions）与槽位正文
    出自同一个一致的快照——别的项目的保存（正文 + 归属提交都在这把锁里）不能插在「读状态」与「读正文」之间，
    否则会拿新正文去对旧的、还没有它归属的状态，把别人的槽位报成 this。锁顺序：文档锁 → （会话状态只读，
    不拿会话锁）。锁等不到回 unknown，绝不猜。"""
    try:
        with _document_lock(_autosave_path(doc_id)):
            return _layout_owner_evidence_locked(doc_id, ctx)
    except engine_layoutsession.SessionStateUnavailable:
        return "unknown", None, False, None


def _layout_owner_evidence_locked(doc_id: str, ctx) -> tuple[str, str | None, bool, str | None]:
    """槽位 `doc_id` 与当前项目的关系：(`this` / `other` / `unknown`, 证据, 是否已核对, revision)。

    `revision` = 这次判断所依据的那份槽位正文的 revision（槽位不在 / 读不出为 `None`）。前端取正文时
    比对它：判断之后别的项目可能又保存了这个槽位，那份新内容没被这次判断认过。

    只给**前端本机索引不知道归属**的那一档用（升级前、T04 之前的 docIndex 条目没有 projectId；
    #715 验收 P1 之后这类排版要正面证据才恢复）。证据按可信度依次看：

    1. `owners`（#719 起每次自动保存按 pj 记）：有记录就是定论，别的项目的一律 `other`；
       **但**记录里的 `owner_revisions` 与槽位正文此刻的 revision 对不上（进程死在「正文已落盘、
       元数据未提交」之间）= 待核对：整条按 `unknown` 回，不当 this 也不当 other、不再往下翻旁证
       （有人记过归属，旁证不能替它翻案）。`verified` = owners 证据且 revision 一致，或旧记录
       （没有 `owner_revisions`，按现状信任——兼容边界）；
    2. 当前项目的 `tavottofile/versions/<doc_id>.json`（ADR 0101 起时间线节点按项目写）；
    3. 槽位里的面板引用的素材**全部**在当前项目里、且至少有一个（升级前的槽位没有任何归属记录，
       只剩内容本身：它放的就是这个项目的图）。runtime 面板（`runtime:` 前缀）不计。

    都没有就是 `unknown`——前端据此不恢复。
    """
    key = engine_layoutsession.project_key(ctx.path) if ctx is not None else None
    state, status = engine_layoutsession.read_readonly()
    # 槽位只读一遍：新鲜度判断、素材旁证、交回去的 revision 都来自同一份字节
    slot = _file_named(_autosave_directory(), doc_id)
    doc = None
    revision = None
    if slot is not None:
        try:
            raw = slot.read_bytes()
        except OSError:
            raw = None
        if raw is not None:
            revision = engine_atomicio.revision_of(raw)
            try:
                loaded = engine_documents.loads_document(raw)
                # 只有 schema 4 的槽位需要来源身份判据；旧文档照旧只查骨架
                if isinstance(loaded, dict) and (
                    loaded.get("schema") == engine_documents.SCHEMA_CHART_PROJECT
                ):
                    doc = _validate_storage_document(loaded)
                else:
                    doc = loaded if isinstance(loaded, dict) else None
            except (ValueError, RecursionError):
                doc = None
    if status == engine_layoutsession.STATUS_DEGRADED:
        # 会话状态读不到可信的内容：空的 owners 不是「没人认领」。不推断任何归属（也不翻 versions / assets 旁证——
        # 那会把别的项目的槽位报成 this）
        return "unknown", None, False, revision
    verdict, verified = engine_layoutsession.owner_status_in(state, doc_id, key, revision)
    if verdict == "unverified":
        return "unknown", None, False, revision
    if verdict is not None:
        return verdict, "owners", verified, revision
    owner, evidence = _project_owner_evidence(doc_id, ctx, doc)
    return owner, evidence, False, revision


@app.get("/api/layout-session/owner")
def api_layout_session_owner():
    """前端不知道归属的那份排版，后端有没有证据说它属于当前项目（#715 验收 P1 / #773）。
    回 `{owner, evidence, verified}`，`evidence` ∈ `owners|versions|assets|null`。"""
    doc_id = request.args.get("doc_id")
    if not engine_layoutsession.valid_doc_id(doc_id):
        return jsonify({"error": "doc_id 不合法", "code": "bad_request"}), 400
    owner, evidence, verified, revision = _layout_owner_evidence(doc_id, _request_ctx())
    resp = jsonify(
        {"owner": owner, "evidence": evidence, "verified": verified, "revision": revision}
    )
    resp.headers["Cache-Control"] = "no-store"
    return resp


# ---- 候选发现（文档恢复可靠性 P03）：索引丢了 / last 指不到时，从真实槽位里把能找回的列出来 ----
CANDIDATE_DEFAULT_LIMIT = 50
CANDIDATE_MAX_LIMIT = 100
#: 单个槽位超过它就不读（记 `too_large`）
CANDIDATE_MAX_BYTES = 32 * 1024 * 1024
#: 一页读的正文字节预算：`limit` 个大文件不会把一页拖成几个 GB（至少读一个，剩下的留给下一页）
CANDIDATE_PAGE_BYTES = 256 * 1024 * 1024
#: 目录里最多认这么多条目（防御：槽位目录被塞进海量文件）
CANDIDATE_MAX_ENTRIES = 20000
CANDIDATE_LIST_CAP = 5


def _candidate_entries() -> tuple[list[tuple[int, str, int, Path]], bool]:
    """`AUTOSAVE_DIR` 里的槽位文件 `(mtime_ns, 文件名, 字节数, 目录列表给出的路径)`，新→旧。

    只认 docId 形状的 `*.json` 普通文件，**不跟随符号链接**；不接受任何调用方给的路径。
    回 `(行, truncated)`：目录里的条目超过 `CANDIDATE_MAX_ENTRIES` 时只看了前面一部分（扫描顺序是
    目录原序，不是 mtime），`truncated=True`——调用方不能把这当成「列完了」。"""
    rows: list[tuple[int, str, int, Path]] = []
    truncated = False
    try:
        with os.scandir(_autosave_directory()) as it:
            for n, entry in enumerate(it):
                if n >= CANDIDATE_MAX_ENTRIES:
                    truncated = True
                    break
                name = entry.name
                if not name.endswith(".json") or not engine_layoutsession.valid_doc_id(name[:-5]):
                    continue
                try:
                    if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
                        continue
                    st = entry.stat(follow_symlinks=False)
                except OSError:
                    # 瞬时的 stat 失败不能让候选消失：留一行 size=-1，`_candidate_item` 把它报成 invalid
                    rows.append((0, name, -1, Path(entry.path)))
                    continue
                rows.append((st.st_mtime_ns, name, st.st_size, Path(entry.path)))
    except FileNotFoundError:
        return [], False  # 槽位目录还不存在 = 没有任何槽位
    # 其余 OSError（权限、网络盘）**往上抛**：目录在、只是列不出来，不是「没有」——折成空页的话
    # 前端会把项目当成空的、直接开一份空白排版
    rows.sort(key=lambda r: (-r[0], r[1]))
    return rows, truncated


def _listing_fingerprint(rows: list[tuple[int, str, int, Path]]) -> str:
    """目录列表（名字 + mtime + 大小）的指纹。游标带着第一页的指纹，后面的页重算：对不上 = 翻页期间有槽位被保存
    / 新建 / 删除，按 mtime 排的顺序已经变了，某一行可能从没翻到的位置跳到游标前面被漏掉。"""
    h = hashlib.sha1()
    for mtime_ns, name, size, _path in rows:
        h.update(f"{name}\0{mtime_ns}\0{size}\n".encode())
    return h.hexdigest()[:16]


def _encode_cursor(row: tuple[int, str, int, Path], fingerprint: str) -> str:
    import base64

    raw = json.dumps([row[0], row[1], fingerprint]).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_cursor(text: str) -> tuple[int, str, str] | None:
    import base64

    try:
        data = json.loads(base64.urlsafe_b64decode(text + "=" * (-len(text) % 4)))
    except (ValueError, TypeError):
        return None
    if (
        isinstance(data, list)
        and len(data) == 3
        and isinstance(data[0], int)
        and not isinstance(data[0], bool)
        and isinstance(data[1], str)
        and isinstance(data[2], str)
    ):
        return data[0], data[1], data[2]
    return None


def _candidate_item(row: tuple[int, str, int, Path], ctx, key, scope: str):
    """一个槽位的候选摘要；不属于这次 `scope` 的回 `None`。**只读**，任何一步出错只让自己 `invalid`。

    每个条目在**它自己的槽位文档锁**里读：会话状态（归属）与正文出自同一个一致的快照，别的项目的保存
    不能插在两次读之间（与 `/owner` 同一条规则）。页级快照做不到这一点——它在这个条目被别人改写之前读的。
    锁等不到抛 `SessionStateUnavailable`，整页回 503 `candidates_unavailable`，不猜。"""
    with _document_lock(row[3]):
        return _candidate_item_locked(row, ctx, key, scope)


def _candidate_item_locked(row: tuple[int, str, int, Path], ctx, key, scope: str):
    state, session_status = engine_layoutsession.read_readonly()
    degraded = session_status == engine_layoutsession.STATUS_DEGRADED
    mtime_ns, name, size, path = row  # path 来自目录列表，不是请求字符串
    doc_id = name[:-5]
    status = "ok"
    raw_bytes = None
    revision = None
    doc: dict | None = None
    loaded = None
    schema = None
    if size < 0:
        status = "invalid"  # 列目录时 stat 不了：不读，如实报 invalid
    elif size > CANDIDATE_MAX_BYTES:
        status = "too_large"
    else:
        try:
            raw_bytes = path.read_bytes()
        except OSError:
            status = "invalid"
    if raw_bytes is not None:
        revision = engine_atomicio.revision_of(raw_bytes)
        try:
            loaded = engine_documents.loads_document(raw_bytes)
        except (ValueError, RecursionError):
            loaded = None
        if not isinstance(loaded, dict):
            status = "invalid"
        else:
            schema = loaded.get("schema")
            try:
                doc = _validate_storage_document(loaded)
                if _has_chart_state(doc):
                    _verify_document_chart_sources(doc, _autosave_source_store(path, revision))
            except engine_documents.DocumentError as exc:
                status = (
                    "too_new"
                    if exc.code == "schema_too_new"
                    else "chart_source_mismatch"
                    if exc.code == "chart_source_mismatch"
                    else "invalid"
                )
            except (ValueError, RecursionError):
                status = "invalid"
    verdict, _verified = engine_layoutsession.owner_status_in(state, doc_id, key, revision)
    if degraded:
        # 会话状态读不到可信的内容：不推断归属，所有行都进 scope=unknown（与 `/owner` 同一条规则）
        owner, evidence = "unknown", None
    elif verdict == "other":
        return None, degraded
    elif verdict == "this":
        owner, evidence = "this", "owners"
    elif verdict == "unverified":
        owner, evidence = "unknown", None
    else:
        owner, evidence = _project_owner_evidence(doc_id, ctx, doc)
        if owner != "this":
            owner = "unknown"
    if (scope == "project") != (owner == "this"):
        return None, degraded
    item: dict = {
        "doc_id": doc_id,
        "name": "",
        "updatedAt": None,
        "mtime": mtime_ns // 1_000_000,
        "revision": revision,
        "schema": schema if isinstance(schema, int) and not isinstance(schema, bool) else None,
        "status": status,
        "canvases": None,
        "objects": None,
        "owner": owner,
        "evidence": evidence,
        "runtime": [],
        "panels": [],
    }
    if status in ("ok", "too_new") and isinstance(loaded, dict):
        proj = loaded.get("project")
        if isinstance(proj, dict) and isinstance(proj.get("name"), str):
            item["name"] = proj["name"][: engine_layoutsession.MAX_NAME_CHARS]
        upd = loaded.get("updatedAt")
        if isinstance(upd, (int, float)) and not isinstance(upd, bool) and upd == upd:
            item["updatedAt"] = int(upd) if abs(upd) < 1e15 else None
    if status == "ok" and doc is not None:
        try:
            canvases = doc.get("canvases")
            objects = _doc_objects(doc)
            item["canvases"] = len(canvases) if isinstance(canvases, list) else 1
            item["objects"] = len(objects)
            for o in objects:
                fid = o.get("fileId")
                if o.get("type") != "panel" or not isinstance(fid, str):
                    continue
                if fid.startswith("runtime:"):
                    if len(item["runtime"]) < CANDIDATE_LIST_CAP:
                        script, figure = _runtime_ref(fid)
                        item["runtime"].append({"script": script, "figure": figure})
                elif len(item["panels"]) < CANDIDATE_LIST_CAP:
                    item["panels"].append(_relative_name(fid))
            sketch = _version_sketch({"doc": doc, "canvasId": doc.get("activeCanvasId")}, 40, 0)
        except (TypeError, AttributeError, ValueError, RecursionError):
            item["status"] = "invalid"
            item["canvases"] = item["objects"] = None
            item["runtime"], item["panels"] = [], []
        else:
            if sketch is not None:
                item["sketch"] = sketch
    return item, degraded


@app.get("/api/layout-session/candidates")
def api_layout_session_candidates():
    """只读发现：从 `AUTOSAVE_DIR` 的真实槽位里列出能找回的排版（不要求先知道 docId）。

    `scope=project`：只列这个项目**明确归属**的（owners 可信记录 / 时间线 / 素材全在项目里）；
    `scope=unknown`：只列归属不知道（或待核对）的——runtime 文档在这里（`/owner` 刻意不为 runtime
    面板作证）。别的项目的（owner=other）两个 scope 都不出现。
    按 mtime 新→旧分页，每页最多读 `limit`（≤100）个文件、字节有预算；一个坏文件只让自己
    `status: "invalid"`。不写任何东西、不回路径。"""
    scope = request.args.get("scope", "project")
    if scope not in ("project", "unknown"):
        return jsonify({"error": "scope 不合法", "code": "bad_request"}), 400
    try:
        limit = int(request.args.get("limit", CANDIDATE_DEFAULT_LIMIT))
    except ValueError:
        return jsonify({"error": "limit 不合法", "code": "bad_request"}), 400
    limit = max(1, min(limit, CANDIDATE_MAX_LIMIT))
    cursor = request.args.get("cursor")
    after = None
    if cursor:
        after = _decode_cursor(cursor)
        if after is None:
            return jsonify({"error": "cursor 不合法", "code": "bad_request"}), 400
    ctx = _request_ctx()
    key = engine_layoutsession.project_key(ctx.path) if ctx is not None else None
    try:
        _state, index = (
            engine_layoutsession.read_readonly()
        )  # 只取页级 index；归属按条目在各自的锁里读
    except OSError:
        index = "degraded"
    try:
        rows, truncated = _candidate_entries()
    except OSError:
        return jsonify({"error": "本机排版目录此刻读不出来", "code": "candidates_unavailable"}), 503
    fingerprint = after[2] if after is not None else _listing_fingerprint(rows)
    if after is not None:
        if _listing_fingerprint(rows) != after[2]:
            # 翻页期间目录变了：不保证没漏行，调用方按「不完整」处理（仍返回这一页）
            truncated = True
        rows = [r for r in rows if (-r[0], r[1]) > (-after[0], after[1])]
    items: list[dict] = []
    consumed = 0
    budget = 0
    for row in rows[:limit]:
        if consumed and budget + min(row[2], CANDIDATE_MAX_BYTES) > CANDIDATE_PAGE_BYTES:
            break
        budget += min(row[2], CANDIDATE_MAX_BYTES)
        consumed += 1
        try:
            item, row_degraded = _candidate_item(row, ctx, key, scope)
        except OSError:
            return jsonify({"error": "本机排版此刻读不出来", "code": "candidates_unavailable"}), 503
        if row_degraded:
            index = "degraded"  # 页级快照之后变坏也不能把空项目页报成完整的成功
        if item is not None:
            items.append(item)
    next_cursor = (
        _encode_cursor(rows[consumed - 1], fingerprint)
        if consumed < len(rows) and consumed
        else None
    )
    resp = jsonify(
        {"items": items, "next_cursor": next_cursor, "index": index, "truncated": truncated}
    )
    resp.headers["Cache-Control"] = "no-store"
    return resp


# ---- 项目自己的时间线作为恢复证据（ADR 0211 第一期 1–4） ----
# 项目文件夹挪走 / 复制 / 换电脑 / 换 origin 之后，按绝对路径作键的会话状态与前端索引都认不出它，
# 随文件夹走的只有 `<项目>/tavottofile/versions/<docId>.vx/`。这里把其中有内容的列出来，并说清这一份
# 该怎么用（`mode`）。判据只在后端：前端看不到项目路径，判不了旧路径还在不在。
#
#   mode = "slot"  本机槽位就是这份排版（归属是本项目 / 没有记录 / 记着的旧项目路径已不在 = 挪走了）
#                  → 用槽位那份（它含节点之间的修改）；挪走 / 没有记录时先 `claim` 把归属改到本项目
#   mode = "node"  没有本机槽位，归属不冲突 → 用最近一个非空节点恢复成同一个 docId 的工作副本
#   mode = "copy"  旧项目路径还在（= 复制）/ 归属待核对 / 会话状态读不全 / 槽位坏了
#                  → 用节点恢复成一份**新 docId** 的排版，不动旧项目的槽位与归属
#
# 只读端点不写任何东西；`claim` 在槽位文档锁里重判一遍再写（不信客户端自报）。都在 ADR 0008 认证之下。


def _history_source_store(slot: Path, revision: str, state: dict, ctx) -> Path:
    """判槽位能不能恢复时，图表附件到哪个存储根里去核。

    平常与 `_autosave_source_store` 相同（按槽位归属记的项目）。**挪走**的那一档例外：归属里记的旧项目路径
    确定已不在，而附件（`tavottofile/` 里）已经跟着文件夹到了当前项目——还去旧路径找，会把一份有效的自动保存
    判成读不出、退成从更旧的节点另开一份，节点之后的修改（含后来新加的整张图表）就丢了（Codex #2235 P1）。
    旧路径还在（复制）/ 没有归属记录时不改口径。"""
    recorded = state["owners"].get(slot.stem)
    if (
        ctx is not None
        and slot.stem in state["owners"]
        and engine_projecthistory.owner_path_gone(recorded)
    ):
        return project_layout_dir(ctx)
    return _autosave_source_store(slot, revision)


def _history_slot(doc_id: str, state: dict, ctx) -> tuple[dict | None, str | None, bool]:
    """槽位 `doc_id` 此刻的 `(可恢复的正文, revision, 槽位文件在不在)`。只读一遍字节，调用方持槽位文档锁。

    「可恢复」与 `_slot_recoverable` 同一判据（`loads_document` + `validate_document` + 图表来源）；
    图表附件的存储根见 `_history_source_store`（挪走时按当前项目核）。`state` 是调用方在同一把锁里读的会话状态。"""
    slot = _file_named(_autosave_directory(), doc_id)
    if slot is None:
        return None, None, False
    try:
        raw = slot.read_bytes()
    except OSError:
        return None, None, True
    revision = engine_atomicio.revision_of(raw)
    try:
        loaded = engine_documents.loads_document(raw)
        document = _validate_storage_document(loaded)
        if _has_chart_state(document):
            _verify_document_chart_sources(
                document, _history_source_store(slot, revision, state, ctx)
            )
    except (ValueError, RecursionError):
        return None, revision, True
    return (loaded if isinstance(loaded, dict) else None), revision, True


def _history_verdict(doc_id: str, key, state: dict, status: str, slot_doc, slot_rev, slot_exists):
    """`(mode, owner)`：这份项目内时间线该怎么用。见上面的表；owner ∈ this|none|moved|other|unknown。"""
    if status == engine_layoutsession.STATUS_DEGRADED:
        return "copy", "unknown"  # 归属表读不全：空的 owners 不是「没人认领」，不认领、不复用 docId
    verdict, _verified = engine_layoutsession.owner_status_in(state, doc_id, key, slot_rev)
    if verdict == "unverified":
        return "copy", "unknown"
    if verdict == "other":
        recorded = state["owners"].get(doc_id)
        if not engine_projecthistory.owner_path_gone(recorded):
            return "copy", "other"  # 旧路径还在 = 复制：旧项目的排版与归属一个字节不动
        owner = "moved"
    elif verdict == "this":
        owner = "this"
    else:
        owner = "none"
    if slot_doc is not None:
        return "slot", owner
    if slot_exists:
        return "copy", owner  # 槽位在但读不出：不拿节点覆盖它，另开一份
    if owner == "moved":
        # owners 还记着旧路径而槽位已不在：沿用 docId 的话第一次 `PUT last` 会按旧归属 409（`owner_conflict`），
        # 认领又只认有槽位的那一档——另开一份，最省事也不碰旧记录
        return "copy", owner
    return "node", owner


def _history_item(doc_id: str, versions_dir: Path, key, ctx) -> dict | None:
    """一份项目内时间线的候选摘要；没有非空节点回 `None`。在槽位文档锁里读归属与槽位（与 `/owner` 同一条规则）。"""
    node = engine_projecthistory.latest_content_node(versions_dir, doc_id)
    work = _working_copy(project_layout_dir(ctx), doc_id) if ctx is not None else None
    if node is None and work is None:
        return None  # 空时间线 / 只有空节点（旧版每次加载留下的空 `open`）：不进候选
    if work is not None and node is not None and work["ts"] < node["ts"]:
        work = None  # 节点反而更新（项目里那份还没来得及写）：照旧按节点
    if work is not None:
        # 工作副本是最新的：节点字段按它填，`vid` 为空（前端按 `work` 装）；删光对象之后的空副本同样以它为准
        node = None
    if node is None:
        # 只有项目里的工作副本（还没有时间线节点）：节点字段按工作副本填，`vid` 为空（前端按 `work` 装）
        wdoc = work["doc"]
        node = {
            "vid": "",
            "ts": work["ts"],
            "canvasId": None,
            "canvasName": None,
            "schema": wdoc.get("schema") if isinstance(wdoc.get("schema"), int) else None,
            "canvases": len(wdoc.get("canvases") or []),
            "objects": len(engine_projecthistory.doc_objects(wdoc)),
            "doc": wdoc,
        }
    with _document_lock(_autosave_path(doc_id)):
        state, status = engine_layoutsession.read_readonly()
        slot_doc, slot_rev, slot_exists = _history_slot(doc_id, state, ctx)
        mode, owner = _history_verdict(doc_id, key, state, status, slot_doc, slot_rev, slot_exists)
    # 回出去的取值只能出自闭集（前端与假后端逐字镜像它）
    assert mode in engine_projecthistory.HISTORY_MODES
    assert owner in engine_projecthistory.HISTORY_OWNERS
    name = ""
    node_newer = False
    if slot_doc is not None:
        proj = slot_doc.get("project")
        if isinstance(proj, dict) and isinstance(proj.get("name"), str):
            name = proj["name"]
        if mode == "slot" and not engine_projecthistory.same_canvas_content(slot_doc, node):
            # 「比节点新」只比两边自己记下的时刻：槽位正文的 updatedAt（写它的那台机器的钟）与节点的 ts
            # （写它的后端的钟）。同一台机器上是同一个钟；内容相同时直接算槽位不旧（节点就是从它拍的）
            upd = slot_doc.get("updatedAt")
            node_newer = (
                node["schema"] == 2
                and isinstance(upd, (int, float))
                and not isinstance(upd, bool)
                and node["ts"] > upd
            )
    if not name:
        doc = node["doc"]
        proj = doc.get("project") if isinstance(doc, dict) else None
        if isinstance(proj, dict) and isinstance(proj.get("name"), str):
            name = proj["name"]
        elif node["canvasName"]:
            name = node["canvasName"]
        elif isinstance(doc, dict) and isinstance(doc.get("name"), str):
            name = doc["name"]
    return {
        "doc_id": doc_id,
        "name": name[: engine_layoutsession.MAX_NAME_CHARS],
        "vid": node["vid"],
        "ts": node["ts"],
        "canvasId": node["canvasId"],
        "schema": node["schema"],
        "canvases": node["canvases"],
        "objects": node["objects"],
        "mode": mode,
        "owner": owner,
        "revision": slot_rev if mode == "slot" else None,
        "node_newer": node_newer,
        # 项目里这份排版的工作副本（目录形态，清单记着这个 docId；ADR 0211 第二期）：它比最近的时间线节点新，
        # 没有本机槽位（挪走 / 换电脑）时前端按它装。只回名字与修订号，不回路径
        **(
            {"work": {"name": work["name"], "revision": work["revision"], "ts": work["ts"]}}
            if work
            else {}
        ),
    }


def _working_copy(store: Path, doc_id: str) -> dict | None:
    """项目里清单记着 `doc_id` 的工作副本：`{name, revision, ts, doc}`；没有 / 唯一性不成立 / 读不出回 None（**内容为空也返回**：那是用户删光之后的最新状态）。只读。"""
    try:
        located = engine_layoutdir.find_by_doc_id(store, doc_id)
        if located is None or located.read_path is None:
            return None
        raw = located.read_path.read_bytes()
        doc = engine_documents.loads_document(raw)
        ts = int(located.read_path.stat().st_mtime * 1000)
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict):
        return None
    # 空的也算：它就是用户删光之后的最新状态（比任何时间线节点都新），不能退回删除之前的节点
    return {
        "name": located.stem,
        "revision": engine_atomicio.revision_of(raw),
        "ts": ts,
        "doc": doc,
    }


def _working_doc_ids(store: Path) -> list[str]:
    """项目里各目录形态排版的清单 docId（`valid_doc_id` 过滤）。只读。"""
    out: list[str] = []
    try:
        names = [e.name for e in os.scandir(store)]
    except OSError:
        return out
    for n in names:
        if not n.endswith(engine_layoutdir.DIR_SUFFIX):
            continue
        try:
            loc = engine_layoutdir.locate(
                store, n[: -len(engine_layoutdir.DIR_SUFFIX)], names=names
            )
        except engine_layoutdir.LayoutDirError:
            continue
        doc_id = loc.manifest.get("doc_id") if loc.manifest else None
        if loc.read_path is not None and engine_layoutsession.valid_doc_id(doc_id):
            out.append(doc_id)
    return out


@app.get("/api/layout-session/project-history")
def api_layout_session_project_history():
    """只读：当前项目 `tavottofile/versions/*.vx` 里有内容的排版（ADR 0211 第一期）。

    回 `{items, index, truncated}`；没开项目回空列表。`truncated` = 没列全（目录条目太多 / 有内容的超过上限）。每项见 `_history_item`。不写任何东西、不回路径。
    一份时间线读不出只赔它自己。"""
    ctx = _request_ctx()
    store = project_store_dir(ctx)
    if ctx is None or store is None:
        resp = jsonify({"items": [], "index": "ok"})
        resp.headers["Cache-Control"] = "no-store"
        return resp
    key = engine_layoutsession.project_key(ctx.path)
    versions = engine_documentformat.versions_dir(store, VERSIONS_DIR)
    try:
        names, truncated = engine_projecthistory.store_names(versions)
    except OSError:
        return jsonify(
            {"error": "项目里的排版历史此刻读不出来", "code": "candidates_unavailable"}
        ), 503
    _state, index = engine_layoutsession.read_readonly()
    items: list[dict] = []
    names = sorted({*names, *_working_doc_ids(project_layout_dir(ctx))})
    for doc_id in names:
        if len(items) >= engine_projecthistory.MAX_STORES:
            truncated = True  # 有内容的太多：不保证列全，前端据此不自动采用
            break
        try:
            item = _history_item(doc_id, versions, key, ctx)
        except engine_layoutsession.SessionStateUnavailable:
            return jsonify({"error": "本机排版此刻读不出来", "code": "candidates_unavailable"}), 503
        if item is not None:
            items.append(item)
    items.sort(key=lambda i: (-int(i["ts"] or 0), i["doc_id"]))
    resp = jsonify({"items": items, "index": index, "truncated": truncated})
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.post("/api/layout-session/project-history/claim")
def api_layout_session_project_history_claim():
    """把槽位 `doc_id` 的归属改到当前项目（挪走的项目 / 没有归属记录的旧槽位）。

    在槽位文档锁里**重判一遍**：仍是 `mode == "slot"`、owner 是 moved / none（this 回 ok 不写）、
    槽位 revision 等于请求带来的那个（客户端看到的就是这一份）才写 owners + owner_revisions。
    否则 409 `claim_refused`，一个字节不动。旧项目路径还在（复制）永远拒。"""
    body = request.get_json(silent=True)
    doc_id = body.get("doc_id") if isinstance(body, dict) else None
    revision = body.get("revision") if isinstance(body, dict) else None
    if not engine_layoutsession.valid_doc_id(doc_id) or not isinstance(revision, str):
        return jsonify({"error": "doc_id / revision 不合法", "code": "bad_request"}), 400
    ctx = _request_ctx()
    store = project_store_dir(ctx)
    if ctx is None or store is None:
        return jsonify({"error": "没有打开项目", "code": "claim_refused"}), 409
    key = engine_layoutsession.project_key(ctx.path)
    versions = engine_documentformat.versions_dir(store, VERSIONS_DIR)
    refused = jsonify({"error": "这份排版此刻不能认领到当前项目", "code": "claim_refused"}), 409
    try:
        names, _truncated = engine_projecthistory.store_names(versions)
    except OSError:
        return _session_unavailable()
    has_work = _working_copy(project_layout_dir(ctx), doc_id) is not None
    if doc_id not in names and not has_work:
        return refused
    if engine_projecthistory.latest_content_node(versions, doc_id) is None and not has_work:
        return refused
    try:
        with _document_lock(_autosave_path(doc_id)):
            state, status = engine_layoutsession.read_readonly()
            slot_doc, slot_rev, slot_exists = _history_slot(doc_id, state, ctx)
            mode, owner = _history_verdict(
                doc_id, key, state, status, slot_doc, slot_rev, slot_exists
            )
            if mode != "slot" or slot_rev != revision:
                return refused
            recorded = state["owners"].get(doc_id)
            if owner != "this":
                engine_layoutsession.record_owner(doc_id, key, slot_rev)
    except OSError:
        return _session_unavailable()
    if owner == "moved" and isinstance(recorded, str):
        # 确认是挪走（旧路径确定不在）：按路径作键的本机设置随认领迁到新路径（ADR 0211 第一期 5）。
        # 锁外做、不抛：迁移失败只记日志并留待办，下次打开项目重试，认领本身照样成功
        moved = engine_projectmigrate.claim_moved(recorded, ctx.path)
        if moved["input_remap"]:
            # 改指表变了：与用户指认同一套收尾——收掉按旧表起的会话 / 试运行，广播新代次（ADR 0106 §五）
            root = str(ctx.path)
            _stop_remap_dependent_work(root)
            _publish_remap_changed(root, "added", engine_inputremap.state(root)["generation"])
    return jsonify({"ok": True, "revision": revision, "owner": "this"})


@app.post("/api/layout-session/project-history/copied")
def api_layout_session_project_history_copied():
    """项目被复制、复制品从项目内节点另开一份排版之后调（ADR 0211 第一期 5，维护者 2026-11-26 拍板）：
    把复制源（槽位归属里记的、**仍然存在**的旧项目路径）的改指表拷一份到当前项目。

    在槽位文档锁里重判一遍：仍是 `mode == "copy"` 且 owner 是 `other`（旧路径还在）才拷；别的情况（待核对、会话状态读不全、
    槽位坏）不知道复制源是谁，什么都不做。只拷改指表；复制源一个字节不动；幂等。回 `{ok, copied: 新加条数}`。"""
    body = request.get_json(silent=True)
    doc_id = body.get("doc_id") if isinstance(body, dict) else None
    if not engine_layoutsession.valid_doc_id(doc_id):
        return jsonify({"error": "doc_id 不合法", "code": "bad_request"}), 400
    ctx = _request_ctx()
    store = project_store_dir(ctx)
    if ctx is None or store is None:
        return jsonify({"ok": True, "copied": 0})
    key = engine_layoutsession.project_key(ctx.path)
    try:
        with _document_lock(_autosave_path(doc_id)):
            state, status = engine_layoutsession.read_readonly()
            slot_doc, slot_rev, slot_exists = _history_slot(doc_id, state, ctx)
            mode, owner = _history_verdict(
                doc_id, key, state, status, slot_doc, slot_rev, slot_exists
            )
            recorded = state["owners"].get(doc_id)
    except OSError:
        return _session_unavailable()
    if mode != "copy" or owner != "other" or not isinstance(recorded, str):
        return jsonify({"ok": True, "copied": 0})
    copied = engine_projectmigrate.copy_remap(recorded, ctx.path)
    if copied:
        root = str(ctx.path)
        _stop_remap_dependent_work(root)
        _publish_remap_changed(root, "added", engine_inputremap.state(root)["generation"])
    return jsonify({"ok": True, "copied": copied})


@app.get("/api/preferences/export-defaults")
def api_export_defaults_get():
    """导出默认值（按用户一份，数据目录）。没存过是 `{"defaults": null}`，不是 404。"""
    resp = jsonify({"defaults": engine_layoutsession.read_export_defaults()})
    resp.headers["Cache-Control"] = "no-store"
    return resp


@app.put("/api/preferences/export-defaults")
def api_export_defaults_put():
    try:
        value = engine_layoutsession.write_export_defaults(request.get_json(silent=True))
    except ValueError:
        return jsonify({"error": "导出默认值不合法", "code": "bad_request"}), 400
    return jsonify({"ok": True, "defaults": value})


# ------------------------- 布局版本时间线 -----------------------------------
# 与「写回原始文件」的版本历史（baked_overrides/<项目>.json，作用于单张图的源文件）
# 是两件事：这里保存的是**整份布局文档**的快照，按前端 documentId 分文件存放，
# 恢复只改前端文档内容，绝不触碰 figures 里的任何文件。
VERSIONS_DIR = (
    LAYOUT_DIR / engine_documents.VERSIONS_DIRNAME
)  # 旧位置：只读兼容（新写入进项目 tavottofile/versions/）


def _versions_lock(doc_id: str) -> "_DocumentLock":
    """版本时间线「读 → 改 → 整写」的互斥：复用**跨进程**的槽位文档锁（`_document_lock`），不新造锁。

    原来是进程内的 `threading.Lock()`：两个后端进程共用一个数据目录（受支持场景，槽位文档锁已是跨进程的）时，
    双方各自读到旧列表、各自追加、后写的整份盖掉先写的，两边都收到 200，检查点静默丢失。

    **锁名用独立的 `<doc_id>.versions`，不用 `<doc_id>.json`**：`_lock_stripe` 只看文件名，用 `.json` 会与同一文档的
    自动保存共用一个条带，版本追加（要读写几十 MB）持锁期间自动保存就被堵住。条带数只有 64，不同名字偶尔仍会撞一个
    条带，只是多串行一点点。**锁不可重入**：持锁期间不取任何别的文档锁 / 会话锁（时间线这几个端点内部没有）。
    拿不到（30 s）抛 `SessionStateUnavailable` → 503 `session_unavailable`，此时一个字节没写。
    """
    return _document_lock(_versions_path(doc_id).with_suffix(".versions"))


#: 未命名的普通自动检查点保留数。间隔从 5 分钟调到 2 分钟（ADR 0101）之后，
#: 40 条只盖得住约 80 分钟的连续编辑，所以提到 60（约 2 小时）；大排版照旧先被
#: 下面的字节上限咬住。
VERSION_KEEP_AUTO = engine_versionstore.KEEP_AUTO  # 唯一出处在 versionstore（ADR 0140 §六）
#: 单排版**未命名**节点的总数上限（先裁自动、再裁关键时刻、再裁手动）。
#: 命名节点不计入、不参与裁剪（ADR 0101）——它们只受 `_named_budget_refusal` 管。
VERSION_KEEP_TOTAL = engine_versionstore.KEEP_TOTAL
#: 单文档版本时间线的**字节上限**（见 `_save_versions`）。
#:
#: 条数上限单独用不住体积：条目里存的是整份文档，于是文件大小 = 条数 × 文档
#: 大小，而「读 → 追加 → 裁 → 整写」的代价跟着文件大小走。实测（2026-09-03，
#: `scripts/bench_document.py`）1.16 MB 的文档塞满 120 条 = 约 140 MB / 单次
#: 追加 547 ms。加了这条上限之后，**追加与读取的代价都只跟这个数有关，与
#: 文档大小无关**。
#:
#: 24 MB 是这样定的：常见文档（230 KB / 1 000 对象）下它一次都咬不到条数上限
#: 之前的那 40 条自动检查点（24 MB ÷ 230 KB ≈ 104 条），而 1.16 MB 的大文档
#: 被裁到约 20 条、单次追加落到 100 ms 量级——issue #221 的 P1 阈值是
#: 「1 000 对象的追加超过 250 ms」。
VERSION_KEEP_BYTES = engine_versionstore.KEEP_BYTES


_version_seq = 0
#: 本进程的区分段（6 位十六进制随机数，定长）：两个后端进程共用数据目录时，毫秒时间戳 + 进程内序号会撞 id，
#: 撞了之后缩略图 / 重命名 / 删除按 id 找节点会认错人。定长所以 `(区分段, 序号)` 拼起来不会有歧义。
_VERSION_PROC_TAG = secrets.token_hex(3)


def _new_version_id() -> str:
    """毫秒时间戳 + 进程区分段 + 进程内序号：同毫秒内连续创建（复制紧跟保存）、两个进程同毫秒创建都不碰撞。

    形状仍是 `_VERSION_ID_RE`（`v<hex>-<hex>`）。调用方在版本锁内还要对已有 id 核一遍（`_fresh_version_id`）。
    """
    global _version_seq
    _version_seq += 1
    return f"v{int(time.time() * 1000):x}-{_VERSION_PROC_TAG}{_version_seq:x}"


def _fresh_version_id(existing: list[dict]) -> str:
    """锁内取一个不与现有节点重名的 id（理论上很少撞；撞了就重取，绝不覆盖别人的节点）。"""
    taken = {v.get("id") for v in existing}
    while True:
        vid = _new_version_id()
        if vid not in taken:
            return vid


def _versions_path(doc_id: str) -> Path:
    doc_id = re.sub(r"[^\w\-]+", "_", doc_id)
    if not doc_id:
        abort(400)
    base = _versions_directory()
    return base / f"{doc_id}.json"


def _versions_directory(*, create: bool = False) -> Path:
    return engine_documentformat.versions_dir(project_store_dir(), VERSIONS_DIR, create=create)


def _versions_source_path(doc_id: str) -> Path | None:
    """时间线**此刻实际会读哪个文件**；两个候选都不在就是 `None`。

    旧单文件的读（`_LegacyTimeline`）与迁移（`_timeline_for_write`）共用这一份，
    **不许各写一份**：两处对「读的是哪个文件」答得不一样的话，迁走的就不是用户看到的那份。
    """
    p = _versions_path(doc_id)
    if p.is_file():
        return p
    # 升级前的历史在数据目录 layouts/_versions/：项目里还没有这份文档的
    # 版本文件时继续可见；一旦保存过新版本，就以项目里的为准
    legacy = VERSIONS_DIR / p.name
    return legacy if legacy.is_file() else None


# 旧单文件的读写器 `_load_versions` / `_save_versions`：D2 起**产品代码不再调用**——读走
# `versionstore.read_legacy_versions`（与迁移同一套校验），写一律走新存储。留作迁移对拍的参照与
# 测试造旧文件、模拟「回滚后的旧程序」用（ADR 0140 §四）；D3 清理。


def _load_versions(doc_id: str) -> list[dict]:
    p = _versions_source_path(doc_id)
    if p is None:
        return []
    try:
        raw = p.read_bytes()
    except OSError:
        return []
    try:
        data = engine_documents.loads_document(raw)
    except engine_documents.DocumentError:
        # **非有限数一路抛上去，不折成「没有版本」。** `DocumentError` 是
        # `ValueError` 的子类，跟着下面那个 except 走的话这道闸就是空的——
        # 而这里静默返回 `[]` 不只是少显示几条：`api_versions_create` 会在
        # 这个空列表上追加一条，`_save_versions` 整份写回，**用户全部的检查点
        # 当场没了**。判据落在被 except 吞掉的路径上就等于没有判据。
        raise
    except ValueError:
        return []
    return data.get("versions", []) if isinstance(data, dict) else []


def _version_policy(metas: list[dict], keep_id: str | None = None) -> list[dict]:
    """现行「两条条数上限 + 字节上限」策略：**唯一实现是 `versionstore.legacy_policy`**，
    旧单文件（`_save_versions`）与新存储（`_StoreTimeline`）共用。上限按调用时刻的
    `VERSION_KEEP_*` 传入——它们仍是可被测试改写的旋钮。"""
    return engine_versionstore.legacy_policy(
        metas,
        keep_id,
        keep_auto=VERSION_KEEP_AUTO,
        keep_total=VERSION_KEEP_TOTAL,
        keep_bytes=VERSION_KEEP_BYTES,
    )


def _sacrifice_order(versions: list[dict], keep: dict | None = None) -> list[int]:
    """再腾一条地方的话，**先牺牲谁** —— 时间线上所有裁剪路径的唯一优先级
    （实现与全部说明见 `versionstore.sacrifice_order`；`keep` 是这次调用要交回的那一条）。"""
    return engine_versionstore.sacrifice_order(versions, None if keep is None else keep.get("id"))


def _save_versions(doc_id: str, versions: list[dict], keep: dict | None = None) -> None:
    """整份写回版本时间线（旧单文件格式）：裁剪全部交给 `_version_policy`，这里只负责字节。

    **每一次写入都过裁剪**，不由调用方记得去裁：改节点类别的路（取消命名把命名节点变回
    未命名、「保留此检查点」的 `auto` 开关）和新增节点一样会让某一档的条数越过上限，
    Codex #679 抓到的就是取消命名没裁。`keep` 是这次调用要交回给调用方的那一条
    （见 `versionstore.sacrifice_order`）。

    条数上限（`VERSION_KEEP_TOTAL`）管不住体积：每条版本条目里塞的是**整份文档**，
    1.16 MB 的文档塞满 120 条就是约 140 MB 一个文件，而每一次追加都要把它
    「读 → 追加 → 裁 → 整写」一遍（实测单次 547 ms）。所以再加一条以**字节**为单位的上限，
    两条谁先咬到算谁的（同一个策略函数里依次跑）。

    **每条只序列化一次。** 量大小与写文件用的是同一批字节：分两次序列化的话，
    这次要削掉的开销会原样以另一种形式回来（对没超预算的小文档甚至是净亏）。
    拼出来的字节与 `dumps_json({"versions": kept})` **逐字节相同**（`json` 在
    `indent=None` 下的分隔符就是 `", "` / `": "`），看护在
    `tests/test_versions.py::test_the_assembled_file_is_byte_identical_to_dumping_the_kept_list`。

    **至少留一条**：单条就超预算时仍然留下最新那条，否则
    `api_versions_create` 会交回一个磁盘上根本不存在的版本。
    裁完仍超上限，只可能是命名节点本身占满了预算：**命名节点一条都不删**（ADR 0101），
    文件照写；再命名新的节点由 `_named_budget_refusal` 拒绝，界面从列表的 `budget`
    读到超限并请用户自己删。
    """
    head, sep, tail = b'{"versions": [', b", ", b"]}"
    blobs = [engine_atomicio.dumps_json(v) for v in versions]
    # 策略吃「条目 + 它在旧文件里占的字节」；浅拷贝只为挂上簿记字段，正文不复制
    metas = [{**v, "_legacy_bytes": len(b)} for v, b in zip(versions, blobs, strict=True)]
    kept = _version_policy(metas, None if keep is None else keep.get("id"))
    kept_ids = {id(x) for x in kept}
    chunks = [b for x, b in zip(metas, blobs, strict=True) if id(x) in kept_ids]
    engine_atomicio.write_bytes(_versions_path(doc_id), head + sep.join(chunks) + tail)
    _sweep_version_thumbs(doc_id, {x.get("id") for x in kept})


#: 关键时刻的闭集（ADR 0101）。不认识的值 400，不静默当成普通自动节点——
#: 那样一个拼错的 moment 会在时间线上没有标记、还跟普通自动节点一起先被裁。
VERSION_MOMENTS = engine_versionstore.MOMENTS

#: 内容没变就不记的关键时刻（用户 2026-10-31 裁定）：打开 / 关闭 / 恢复前只说明「这时候长这样」，
#: 与上一条相同时上一条就是它，不记也丢不了任何能恢复的东西。导出 / 保存 / 写回照记：
#: 「投稿前导出过的那一版」这类标记即使内容没变也是用户要找的东西（ADR 0101）。
_MOMENTS_SKIPPED_WHEN_UNCHANGED = frozenset({"open", "close", "before_restore"})

#: 后端给未命名节点起的名字（`api_versions_create` 的 `strftime`）。只在读**旧**
#: 条目时用：`named` 字段出现之前，手动存的那一版名字要么是用户敲的、要么是这个
#: 时间串——用户敲过名字的旧节点认作命名节点，升级不让它们变得可以被裁。
_DEFAULT_VERSION_NAME = engine_versionstore.DEFAULT_NAME


#: 判据与裁剪策略的唯一出处是 `engine/versionstore.py`（旧单文件与新存储共用）。
_is_named = engine_versionstore.is_named
#: named / moment / auto / manual —— 类型标记与裁剪档位的唯一出处。
_version_kind = engine_versionstore.kind


def _versions_budget(versions: list[dict], file_size: int | None = None) -> dict:
    """这份时间线里**命名节点**占了多少字节——超限提示与拒绝再命名的事实来源。

    量的是 `_save_versions` 会写出的同一种字节（逐条 `dumps_json`），不另估。

    `file_size` 是列表端点的捷径：整个文件都没超上限，命名节点就不可能超，
    不必把它们再序列化一遍（实测 24 MB、百来个命名节点时这一遍约 150 ms，
    而列表每打开一次抽屉就调一次）。此时 `namedBytes` 缺席——「没量」不冒充「0」。
    """
    if file_size is not None and file_size <= VERSION_KEEP_BYTES:
        return {"limit": VERSION_KEEP_BYTES, "namedOver": False}
    return _budget_dict(sum(len(engine_atomicio.dumps_json(v)) for v in versions if _is_named(v)))


def _budget_dict(named_bytes: int) -> dict:
    return {
        "namedBytes": named_bytes,
        "limit": VERSION_KEEP_BYTES,
        "namedOver": named_bytes > VERSION_KEEP_BYTES,
    }


#: 节点名字的长度上限（字符）。与前端 `VERSION_NAME_MAX`（`web/src/lib/api.ts`）严格同源，
#: 看护在 `tests/test_layout_timeline.py`。没有上限的话，命名节点之间反复改名能把受保护的
#: 字节一直撑大（Codex #679）；上限之内的增长由 `_named_budget_refusal` 管。
VERSION_NAME_MAX = 100


def _version_name_refusal(name: str):
    """名字超长回 400（写之前判、磁盘零改动）；放行回 `None`。"""
    if len(name) <= VERSION_NAME_MAX:
        return None
    return jsonify(
        {
            "error": f"节点名字最长 {VERSION_NAME_MAX} 个字",
            "code": "version_name_too_long",
            "params": {"max": VERSION_NAME_MAX},
        }
    ), 400


def _named_budget_refusal(named_bytes: int):
    """假如这次操作成功，命名节点（共 `named_bytes` 字节）会不会超出字节上限；超了回 409，放行回 `None`。

    只在操作会**新增**命名节点时调用（命名 / 存为命名 / 复制一个命名节点）；删名字、
    删节点永远放行——那正是用户腾地方的出口。拒绝发生在写之前：磁盘零改动。
    """
    budget = _budget_dict(named_bytes)
    if not budget["namedOver"]:
        return None
    return jsonify(
        {
            "error": "命名节点已经占满了这份排版的时间线空间，这次没有命名——"
            "先删掉几个用不到的命名节点。",
            "code": "named_budget_exceeded",
            "params": {
                "used": f"{budget['namedBytes'] / 1048576:.1f}",
                "limit": f"{budget['limit'] / 1048576:.0f}",
            },
            "budget": budget,
        }
    ), 409


# ---- 节点缩略图（ADR 0101）：一个节点一张小图，单独存，随节点一起裁剪 ----
#: 单张缩略图的上限。前端合成的是 ~200 px 宽的小图（几 KB 到几十 KB）；这里只挡误传。
VERSION_THUMB_MAX_BYTES = 256 * 1024
#: 允许的格式 → 扩展名。WKWebView 编不出 webp 时前端退回 png。
_VERSION_THUMB_TYPES = {"image/webp": "webp", "image/png": "png"}
_VERSION_ID_RE = engine_versionstore.VERSION_ID_RE


def _version_thumbs_dir(doc_id: str) -> Path:
    """`<versions>/thumbs/<排版 id>/`：按排版分目录，清理时只扫这一份的。"""
    p = _versions_path(doc_id)
    return p.parent / "thumbs" / p.stem


def _version_thumb_path(doc_id: str, vid: object) -> Path | None:
    """这个节点**此刻磁盘上**的缩略图；没有就 `None`。

    有没有缩略图是**文件在不在**，不记进时间线 JSON：记进去的话每挂一张图都要把
    整份时间线（大排版十几 MB）再整写一遍，自动节点的写入代价就翻了一倍
    （实测见 ADR 0101）。

    两种格式都看，**同时都在时取较新的那张**（按 mtime；PUT 先写新的、再删另一种，删不掉
    时两张会同时在，Codex #679）——写入顺序保证新图更新，于是新图胜出，不会一张删不掉的
    旧格式图把刚换上的顶回去。
    """
    if not isinstance(vid, str) or not _VERSION_ID_RE.match(vid):
        return None
    d = _version_thumbs_dir(doc_id)
    found: list[tuple[int, Path]] = []
    for ext in _VERSION_THUMB_TYPES.values():
        p = d / f"{vid}.{ext}"
        try:
            if p.is_file():
                found.append((p.stat().st_mtime_ns, p))
        except OSError:
            continue
    if not found:
        return None
    return max(found, key=lambda t: t[0])[1]


#: 缩略图拍的是页面的哪一块（mm）。整页的图没有这个文件；只拍内容区域的图旁边放一份
#: `<vid>.box`（JSON `{x, y, w, h}`）。与图同目录、同 stem，`_sweep_version_thumbs` 一并清。
_VERSION_THUMB_BOX_EXT = "box"
#: 裁切框坐标的合理上限（mm）：页面再大也到不了这里，只挡误传
_VERSION_THUMB_BOX_LIMIT = 100_000.0


def _parse_thumb_box(raw: object) -> dict | None:
    """`x,y,w,h`（mm，有限数、宽高为正）→ dict；不合法 → None。"""
    if not isinstance(raw, str):
        return None
    parts = raw.split(",")
    if len(parts) != 4:
        return None
    try:
        x, y, w, h = (float(p) for p in parts)
    except ValueError:
        return None
    vals = (x, y, w, h)
    if not all(math.isfinite(v) and abs(v) <= _VERSION_THUMB_BOX_LIMIT for v in vals):
        return None
    if w <= 0 or h <= 0:
        return None
    return {"x": x, "y": y, "w": w, "h": h}


def _version_thumb_box(doc_id: str, vid: str) -> dict | None:
    """这张缩略图拍的那一块；没有（整页图、旧节点）或读不出来 = None（照整页处理）。"""
    p = _version_thumbs_dir(doc_id) / f"{vid}.{_VERSION_THUMB_BOX_EXT}"
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return _parse_thumb_box(",".join(str(data.get(k)) for k in ("x", "y", "w", "h")))


def _sweep_version_thumbs(doc_id: str, kept_ids: set) -> None:
    """删掉**不属于任何留下来的节点**的缩略图（裁剪 / 删除之后）。

    按目录扫而不是按「这次删了谁」：进程在写完 JSON、删图之前被杀留下的孤儿图，
    下一次任何写入都会顺手清掉。失败只记日志——缩略图是附属物，删不掉不能让这次
    保存报错（JSON 已经原子写完了）。只认 `_VERSION_ID_RE` 的名字，别的文件不碰。

    **连目录都列不出来也一样**（Codex #679）：`_save_versions` 在时间线 JSON 原子
    提交**之后**才调这里，此时抛出去就是「操作已经成功、接口却回 500」，而前端一重试
    就多建一个节点。瞬时的文件系统错误 / 没有读权限只记日志，下一次写入再扫。
    """
    d = _version_thumbs_dir(doc_id)
    try:
        if not d.is_dir():
            return
        entries = list(d.iterdir())
    except OSError as exc:
        LOG.warning("版本缩略图目录列不出来（下次再清）: %s: %s", d, exc)
        return
    for f in entries:
        if f.stem in kept_ids or not _VERSION_ID_RE.match(f.stem):
            continue
        try:
            f.unlink()
        except OSError as exc:
            LOG.warning("版本缩略图删不掉（下次再试）: %s: %s", f, exc)


#: 一条版本的 `figures` 最多列几张图（传输侧封顶，与「画几个」无关）
VERSION_FIGURES_MAX = 64


def _version_figures(v: dict) -> list[str]:
    """这一版拍的那张画布上有哪些图（面板的 `fileId`，去重、保持文档顺序）。

    **读时派生，不落盘**（ADR 0101 2026-10-24 修订）：版本里本来就存着整份文档，
    `fileId` 就是「哪张图」的唯一身份（`findFigurePanel` 同一把尺子；runtime 图是
    `runtime:<script>#<stem>`），所以旧节点也有，存储格式一个字节不变。隐藏的图也算在场
    （单图编辑 / 多图排版的模式判据同样把隐藏图计入）。画布取不出来 → 空列表（不知道）。
    """
    doc = v.get("doc")
    if not isinstance(doc, dict):
        return []
    if doc.get("schema") in (
        engine_documents.SCHEMA_PROJECT,
        engine_documents.SCHEMA_CHART_PROJECT,
    ):
        canvases = [c for c in doc.get("canvases", []) if isinstance(c, dict)]
        wanted = v.get("canvasId") or doc.get("activeCanvasId")
        source = next(
            (c for c in canvases if c.get("id") == wanted), canvases[0] if canvases else {}
        )
    else:
        source = doc
    objects = source.get("objects")
    out: list[str] = []
    for o in objects if isinstance(objects, list) else []:
        if not isinstance(o, dict) or o.get("type") != "panel":
            continue
        fid = o.get("fileId")
        if isinstance(fid, str) and fid and fid not in out:
            out.append(fid)
            if len(out) >= VERSION_FIGURES_MAX:
                break
    return out


def _version_meta(v: dict) -> dict:
    doc = v.get("doc") or {}
    meta = {
        "id": v["id"],
        "name": v.get("name", ""),
        "ts": v.get("ts", 0),
        "auto": bool(v.get("auto")),
        # 时间线的类型标记（ADR 0101）：named / moment / auto / manual，判据只在
        # `_version_kind`；前端不再从 auto + name 自己猜。
        "kind": _version_kind(v),
        "named": _is_named(v),
        "description": v.get("description", ""),
        "objects": len(_doc_objects(doc)),
        "page": doc.get("page"),
    }
    if v.get("moment") in VERSION_MOMENTS:
        meta["moment"] = v["moment"]
    # 节点正文的 schema：2 = 单画布检查点；3 / 4 = 整份项目节点（版本链按它分派
    # 「只盖当前画布」还是「换整份项目」）。**可读的正文一律发这个键**：schema 号不是
    # 整数时按正文骨架补 2（`objects`）或 3（`canvases`），否则前端的入口确认会
    # 把整份项目节点当成单画布节点问错后果。真正读不出来的节点（`doc` 为空 /
    # `_damaged`）不发这个键——它恢复时会在取正文那一步明确失败，不会写到磁盘。
    schema = doc.get("schema") if isinstance(doc, dict) else None
    if type(schema) is int:
        meta["schema"] = schema
    elif isinstance(doc.get("canvases"), list):
        meta["schema"] = engine_documents.SCHEMA_PROJECT
    elif isinstance(doc.get("objects"), list):
        meta["schema"] = engine_documents.SCHEMA_FIGURE
    if v.get("_damaged"):  # 新存储里这一版的信封读不出来：只赔掉这一条（其余照常）
        meta["damaged"] = True
    # 检查点存的是**某一张画布**的内容，却按 documentId（= 整个项目）归档。
    # 不记下是哪一张，恢复时就只能往「当前激活的那张」上盖——在画布 B 上产生
    # 的检查点会把 B 的内容和名字盖到 A 头上（R-03）。
    # 旧检查点没有这两个字段：**不填默认值**。`canvasId` 缺席的含义是
    # 「不知道它来自哪张画布」，填一个 "" 或当前画布 id 都是在替它编一个身份。
    if v.get("canvasId"):
        meta["canvasId"] = v["canvasId"]
    if v.get("canvasName"):
        meta["canvasName"] = v["canvasName"]
    # 这一版画布上有哪些图（读时派生）：时间线按「当前这张图」分开靠它。没有图就不带这个键
    figures = _version_figures(v)
    if figures:
        meta["figures"] = figures
    return meta


#: 一条版本草图最多带几个对象 / 一段文字最多带几个字，**上限而不是取值**。
#:
#: 取值由调用方随请求给（`?sketch=` / `?sketchText=`）——「一张缩略图画几个
#: 对象」是**缩略图组件自己的事**，把这个数字在 Python 里再写一遍就是同一条
#: 规则的第二份权威，而两份权威只会在有人改了其中一份的那天才被发现。
#: 这里的两个常量是**传输侧的封顶**：挡住 `?sketch=99999` 把 120 条版本的
#: 全部对象一次发出去，与「画几个」无关。
VERSION_SKETCH_MAX_OBJECTS = 200
VERSION_SKETCH_MAX_TEXT = 200
#: 自由路径（ADR 0185）在草图里最多带多少个锚点；超了只带外框（缩略图退回画矩形）
VERSION_SKETCH_MAX_PATH_NODES = 64


def _sketch_subpaths(raw: object) -> list | None:
    """自由路径的草图：只留锚点与手柄（比例坐标，四位小数），坏的锚点整个丢；锚点总数超过
    `VERSION_SKETCH_MAX_PATH_NODES` 时整个不带（`None`）——缩略图回答「哪一版」，付不起一条几千个锚点的路径。"""
    if not isinstance(raw, list):
        return None

    def pair(v: object) -> list[float] | None:
        if (
            isinstance(v, list)
            and len(v) == 2
            and all(isinstance(c, (int, float)) and not isinstance(c, bool) for c in v)
            and all(math.isfinite(c) for c in v)
        ):
            return [round(float(v[0]), 4), round(float(v[1]), 4)]
        return None

    out: list = []
    count = 0
    for sp in raw:
        if not isinstance(sp, dict) or not isinstance(sp.get("nodes"), list):
            continue
        nodes = []
        for n in sp["nodes"]:
            p = pair(n.get("p")) if isinstance(n, dict) else None
            if p is None:
                continue
            count += 1
            if count > VERSION_SKETCH_MAX_PATH_NODES:
                return None
            node: dict = {"p": p}
            for k in ("in", "out"):
                q = pair(n.get(k))
                if q is not None:
                    node[k] = q
            nodes.append(node)
        out.append({"closed": sp.get("closed") is True, "nodes": nodes})
    return out


def _sketch_num(value: object) -> float:
    """草图里的一个坐标。**坏值折成 0，绝不让整份列表 500。**

    `validate_document` 只查骨架（那是故意的：逐字段较真会把用户真实的编辑挡在
    保存之外），所以磁盘上的对象可以缺 x/y/w/h、也可以是字符串。一条画不出来
    的对象不该让用户**整条时间线**都打不开。
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    if value != value or value in (float("inf"), float("-inf")):  # NaN / ±inf
        return 0.0
    return round(float(value), 2)


def _sketch_canvas(doc: dict, canvas_id: object) -> tuple[dict, list] | None:
    """草图取自**哪一张画布**的页面与对象；取不出来时 `None`。

    缩略图画的是**一张**页面，所以主语必须收窄到一张画布——schema 2 的文档
    自己就是一张，schema 3 按检查点记下的画布身份找（找不到就退回它自己记的
    激活画布，再退回第一张）。跨全部画布把对象堆在一个页面上画出来的东西不
    对应任何一张真实的版，那比不画更坏。

    页面尺寸取不出来就整条 `None`：**「不知道」是独立一档**，替它编一个
    A4 出来的话，用户看到的是一张比例假的缩略图，而没有任何东西会提醒他。

    schema 3 上这里给得出页面而 `_version_meta` 的 `page` 仍是 `None`
    （它读的是文档根上的 `page`，项目文档没有那个键）。这不是两个答案打架：
    一边是「这张画布的图幅是 200×120」，另一边是「不知道」，而摘要那句话
    宁可少说也不能猜。真要补，得连 `objects`（现在数的是**全部画布**）一起
    换主语——两个字段一个按单张画布、一个按整个项目才是真的量错了对象。
    """
    if doc.get("schema") in (
        engine_documents.SCHEMA_PROJECT,
        engine_documents.SCHEMA_CHART_PROJECT,
    ):
        canvases = [c for c in doc.get("canvases", []) if isinstance(c, dict)]
        if not canvases:
            return None
        wanted = canvas_id or doc.get("activeCanvasId")
        source = next((c for c in canvases if c.get("id") == wanted), canvases[0])
    else:
        source = doc
    page = source.get("page")
    if not isinstance(page, dict):
        return None
    w, h = _sketch_num(page.get("w")), _sketch_num(page.get("h"))
    if w <= 0 or h <= 0:
        return None
    objects = source.get("objects")
    return {"w": w, "h": h}, objects if isinstance(objects, list) else []


def _version_sketch(v: dict, max_objects: int, max_text: int) -> dict | None:
    """一条版本的**草图**：够画一张缩略图的最小事实集合，不含 overrides / 脚本。

    这是版本列表能带上缩略图而**不退化成「打开面板就拉全部版本正文」**的原因
    ——列表端点为了数对象数本来就已经把整份文件（含每条的整份文档）解析过
    一遍了（`_load_versions`），草图是那份内存数据的投影，既不多读一次盘也不
    多解析一遍。按可见行去拉 120 份正文才是新增成本。

    字段名与前端缩略图组件（`web/src/components/CanvasThumb.tsx` 的
    `ThumbObject`）**逐字相同**：草图对象直接就是那个组件吃的形状，中间没有
    第二套词汇要维护。

    隐藏对象在这里就滤掉（组件也滤一遍，两处同一判据），**先滤后截**——反过来
    的话前 40 个全是隐藏对象的那一版会得到一张空缩略图。
    """
    doc = v.get("doc")
    if not isinstance(doc, dict):
        return None
    resolved = _sketch_canvas(doc, v.get("canvasId"))
    if resolved is None:
        return None
    page, raw_objects = resolved
    objects: list[dict] = []
    for o in raw_objects:
        if len(objects) >= max_objects:
            break
        if not isinstance(o, dict) or o.get("hidden"):
            continue
        kind = o.get("type")
        if not isinstance(kind, str):
            continue
        item: dict = {
            "type": kind,
            "x": _sketch_num(o.get("x")),
            "y": _sketch_num(o.get("y")),
            "w": _sketch_num(o.get("w")),
            "h": _sketch_num(o.get("h")),
        }
        if kind == "panel":
            # 面板挂的是素材库同一条预览链路，所以只要素材身份；**overrides 一条
            # 都不带**——那是整份正文里最大的一块，而缩略图本来就画不出图内修改。
            if isinstance(o.get("fileId"), str):
                item["fileId"] = o["fileId"]
            if isinstance(o.get("fileKind"), str):
                item["fileKind"] = o["fileKind"]
        elif kind == "text" and max_text > 0 and isinstance(o.get("text"), str):
            # LaTeX 写法先读成显示的字再截（ADR 0152）：先截后读会切掉右花括号，`\textit{…` 原样露出来；
            # 读法与前端小缩略图的 `glanceText` 同一份（`richtext` 同源对，公式读成近似 Unicode），
            # 草图里因此只放读好的字、不带写法
            text = o["text"]
            if o.get("textFormat") == "latex":
                text = richtext.glance_text(text, "latex")
            item["text"] = text[:max_text]
        elif kind == "shape" and isinstance(o.get("shape"), str):
            item["shape"] = o["shape"]
        elif kind in ("path", "pathText"):
            # 路径文字（ADR 0190）在草图里只画它那条路径（与前端小缩略图同一画法）
            subpaths = _sketch_subpaths(o.get("subpaths"))
            if subpaths is not None:
                item["subpaths"] = subpaths
        objects.append(item)
    return {"page": page, "objects": objects}


def _sketch_limits() -> tuple[int, int]:
    """本次请求要多大的草图。`sketch` 缺席 / 非正数 = **不带草图**（默认不带）。"""

    def _arg(name: str, cap: int) -> int:
        try:
            n = int(request.args.get(name, 0))
        except (TypeError, ValueError):
            return 0
        return max(0, min(n, cap))

    return _arg("sketch", VERSION_SKETCH_MAX_OBJECTS), _arg("sketchText", VERSION_SKETCH_MAX_TEXT)


# ---- 时间线后端：旧单文件 / 新存储（ADR 0140）----
# 端点只和 `_Timeline` 打交道，不关心历史躺在 `<doc_id>.json` 还是 `<doc_id>.vx/`。
# **读**：新存储是权威（`has_store`），否则读旧文件，读不写盘。**写**（D2）：版本锁内
# `_timeline_for_write` 先把旧文件迁进新存储（旧文件冻结不改），之后一律写新存储；
# 迁移中断下次写入重跑到一致；旧文件读不出来（#264）开一份空历史、旧文件原样保留，
# 不再 409 卡死。裁剪两边共用 `_version_policy`。


@app.errorhandler(engine_versionstore.IndexUnreadable)
@app.errorhandler(engine_versionstore.EnvelopeCorrupt)
def _versionstore_unreadable(exc):
    """索引读不出来 / 来自更新的格式 / 单个信封与索引对不上：拒绝，磁盘零改动。

    复用 `versions_unreadable`（不新造错误码）：对用户是同一句话——这份历史现在读不出来，
    原件还在。只赔掉那一个版本的信封坏（`read_all`）不走这里，列表照常，坏的那条带 `damaged`。"""
    LOG.warning("版本时间线（新存储）读不出来: %s", type(exc).__name__)
    return jsonify(
        {
            "error": "这份排版的版本历史读不出来，这次的检查点没有写入——"
            "磁盘上那份历史一个字节都没动，仍在原处。",
            "code": "versions_unreadable",
        }
    ), 409


class _Timeline:
    """一份文档的版本时间线（端点用的统一接口；写方法只在版本锁内调用）。"""

    def __init__(self, doc_id: str):
        path = _versions_path(doc_id)
        self.doc_id = doc_id
        self.vdir = path.parent
        self.sid = path.stem  # 清洗过的文档名：旧文件 `<sid>.json`、新存储 `<sid>.vx/`


class _LegacyTimeline(_Timeline):
    """尚未迁移的旧单文件：**只读**（读与迁移用同一套校验，迁移前后看到的历史一致）。"""

    store = False

    def __init__(self, doc_id: str):
        super().__init__(doc_id)
        self.source = _versions_source_path(doc_id)
        self.versions: list[dict] = []
        self.unreadable: dict | None = None
        if self.source is not None:
            try:
                self.versions = engine_versionstore.read_legacy_versions(self.source)
            except engine_versionstore.LegacyUnreadable:
                # 旧文件在而读不出来（#264）：列表是空的，但告诉调用方「旧历史还在、可恢复」
                self.unreadable = _legacy_unreadable_mark(self.source)

    def entries(self) -> list[dict]:
        return self.versions

    def full_list(self) -> list[dict]:
        return self.versions

    def get(self, vid: str) -> dict | None:
        return next((v for v in self.versions if v["id"] == vid), None)

    def legacy_unreadable(self) -> dict | None:
        return self.unreadable

    def budget(self) -> dict:
        try:
            size = self.source.stat().st_size if self.source is not None else 0
        except OSError:
            size = None
        return _versions_budget(self.versions, size)


def _legacy_unreadable_mark(src: Path) -> dict:
    """列表响应里「旧历史读不出来但还在」的标记：只有文件名与大小，**不暴露绝对路径**。"""
    try:
        size = src.stat().st_size
    except OSError:
        size = None
    return {"name": src.name, "size": size}


class _StoreTimeline(_Timeline):
    """新存储 `<sid>.vx/`：每版一个信封 + 小索引；追加只写一个信封 + 索引。"""

    store = True

    def __init__(self, doc_id: str):
        super().__init__(doc_id)
        self._idx: dict | None = None  # 带正文的读（`full_list`）顺手留下的索引
        idx = engine_versionstore.list_index(self.vdir, self.sid)
        if idx is None:  # `has_store` 与这里之间被别人清掉：当作空历史
            idx = {"entries": []}
        self.idx = idx

    def entries(self) -> list[dict]:
        return [engine_versionstore.public_entry(m) for m in self.idx["entries"]]

    def full_list(self) -> list[dict]:
        got = engine_versionstore.read_all(self.vdir, self.sid)
        if got is None:
            return []
        self.idx, versions = got
        return versions

    def get(self, vid: str) -> dict | None:
        return engine_versionstore.read(self.vdir, self.sid, vid)

    def last(self) -> dict | None:
        if not self.idx["entries"]:
            return None
        try:
            return self.get(self.idx["entries"][-1]["id"])
        except engine_versionstore.EnvelopeCorrupt:
            return None  # 最近一版读不出来：不拿它去重，照常建新的

    def legacy_unreadable(self) -> dict | None:
        """索引里记着「迁移时旧文件读不出来」→ 给列表一个可恢复的标记（只有文件名与大小）。"""
        mark = self.idx.get("legacy_unreadable")
        if not isinstance(mark, dict):
            return None
        return {"name": mark.get("name"), "size": mark.get("size")}

    def budget(self) -> dict:
        metas = self.idx["entries"]
        if engine_versionstore.legacy_file_size(metas) <= VERSION_KEEP_BYTES:
            return {"limit": VERSION_KEEP_BYTES, "namedOver": False}
        return _budget_dict(sum(m["_legacy_bytes"] for m in metas if _is_named(m)))

    def _meta(self, vid: str) -> dict | None:
        return next((m for m in self.idx["entries"] if m.get("id") == vid), None)

    def entry_bytes(self, vid: str, changes: dict | None = None) -> int:
        meta = self._meta(vid)
        if not changes:
            return meta["_legacy_bytes"]
        new_entry = {**engine_versionstore.public_entry(meta), **changes}
        return engine_versionstore.legacy_size_with_entry(meta, new_entry)

    def named_bytes(self, *, replace: tuple[str, dict] | None = None, extra: dict | None = None):
        total = 0
        for meta in self.idx["entries"]:
            if replace is not None and meta.get("id") == replace[0]:
                entry = {**engine_versionstore.public_entry(meta), **replace[1]}
                size = engine_versionstore.legacy_size_with_entry(meta, entry)
            else:
                entry, size = meta, meta["_legacy_bytes"]
            if _is_named(entry):
                total += size
        if extra is not None and _is_named(extra):
            total += len(engine_atomicio.dumps_json(extra))
        return total

    def _settle(self, committed: dict) -> None:
        """写完之后（写已经持久化）：用写操作交回的索引刷新，缩略图只留还在时间线上的节点。

        **不再读盘**：这一步在提交之后，额外读取失败（瞬时 I/O 错误）不能让请求报错——
        写已经落了，客户端一重试就多一个检查点。缩略图清理本身也只记日志。"""
        if "entries" in committed:
            self.idx = committed
        try:
            _sweep_version_thumbs(self.doc_id, {m.get("id") for m in self.idx["entries"]})
        except Exception:  # noqa: BLE001 —— 提交之后的收尾，失败只记日志
            LOG.warning("版本缩略图收尾失败（下次写入再清）", exc_info=True)

    def append(self, ver: dict) -> None:
        committed: dict = {}
        engine_versionstore.append(
            self.vdir,
            self.sid,
            ver,
            now=int(time.time()),
            policy=_version_policy,
            out_index=committed,
        )
        self._settle(committed)

    def update(self, vid: str, changes: dict) -> dict | None:
        before = self.get(vid)  # 提交之前取正文：改名不动正文，提交之后不必再读盘
        if before is None:
            return None
        committed: dict = {}
        entry = engine_versionstore.update(
            self.vdir,
            self.sid,
            vid,
            changes,
            now=int(time.time()),
            policy=_version_policy,
            out_index=committed,
        )
        if entry is None:
            return None
        self._settle(committed)
        return {**entry, "doc": before["doc"]}

    def delete(self, vid: str) -> bool:
        now = int(time.time())
        committed: dict = {}
        if not engine_versionstore.delete(self.vdir, self.sid, vid, now=now, out_index=committed):
            return False
        # 旧实现每次写入都过一遍策略；删除之后也过（最新一条换人、护着的一条变了）。
        # 删除已经提交：这一步失败只记日志，下一次写入会再过一遍策略
        try:
            engine_versionstore.prune(
                self.vdir, self.sid, _version_policy, now=now, out_index=committed
            )
        except (OSError, engine_versionstore.VersionStoreError, engine_atomicio.AtomicWriteError):
            LOG.warning("删除之后的策略收尾失败（下次写入再过）", exc_info=True)
        self._settle(committed)
        return True


def _open_timeline(doc_id: str) -> _Timeline:
    """读：新存储在 → 它是权威；否则旧单文件（含升级前 `layouts/_versions/` 里的那份）。不写盘。"""
    path = _versions_path(doc_id)
    if engine_versionstore.has_store(path.parent, path.stem):
        return _StoreTimeline(doc_id)
    return _LegacyTimeline(doc_id)


def _timeline_for_write(doc_id: str) -> _StoreTimeline:
    """写：**版本锁内**调用。旧文件迁进新存储（冻结，从不改）后返回新存储。

    * 没有新存储：整份迁移（崩在中途下次写入重跑，读侧在索引提交前一直以旧文件为权威）；
    * 已迁移而旧文件被回滚后的旧程序追加过：把迁移点之后新增的条目按 id 去重导入；
    * 旧文件读不出来（#264）：开一份空历史，旧文件原样留着，索引记着 `legacy_unreadable`。
      已有新存储时旧文件再坏也不动新存储。"""
    path = _versions_path(doc_id)
    src = _versions_source_path(doc_id)
    if src is not None:
        now = int(time.time())
        try:
            engine_versionstore.migrate_legacy(
                path.parent, path.stem, src, now=now, policy=_version_policy
            )
        except engine_versionstore.LegacyUnreadable:
            engine_versionstore.init_empty(path.parent, path.stem, now=now, legacy_path=src)
    return _StoreTimeline(doc_id)


@app.get("/api/versions/<doc_id>")
def api_versions_list(doc_id):
    max_objects, max_text = _sketch_limits()
    out = []
    tl = _open_timeline(doc_id)
    prev = None
    for v in tl.full_list():
        meta = _version_meta(v)
        # 照今天的规则本不会记下的那条（2026-10-31 之前记下的打开 / 关闭 / 恢复前重复条）：
        # 标出来让时间线不显示，数据原样留着、不删
        if (
            prev is not None
            and _skippable_when_unchanged(v)
            and _same_as(prev, v)
            and _covers(prev, v)
        ):
            meta["unchanged"] = True
        prev = v
        thumb = _version_thumb_path(doc_id, v.get("id"))
        if thumb is not None:
            meta["thumb"] = thumb.suffix[1:]
            box = _version_thumb_box(doc_id, v.get("id"))
            if box is not None:
                meta["thumbBox"] = box
        if max_objects > 0:
            sketch = _version_sketch(v, max_objects, max_text)
            # 画不出来就**不带这个键**，不发一份空草图：空草图与「这一版真的
            # 什么都没有」是两件事，前者该显示占位、后者该显示一张空白页。
            if sketch is not None:
                meta["sketch"] = sketch
        out.append(meta)
    body = {"versions": out, "budget": tl.budget()}
    if tl.legacy_unreadable() is not None:
        body["legacy_unreadable"] = tl.legacy_unreadable()
    return jsonify(body)


@app.post("/api/versions/<doc_id>/rebuild")
def api_versions_rebuild(doc_id):
    """显式修复：从信封文件重建这份文档的版本索引（ADR 0140 §八）。

    给「同步工具留下了冲突副本 / 索引与信封对不上」用。版本锁内执行，与追加 / 改名 / 删除串行；
    只读信封、写新索引，**不删任何文件**——旧索引的原字节先留成 `index.corrupt-<sha>.json`。
    副作用要让用户知道：已被删除 / 裁掉但信封还在的版本会复活（`added`），信封已经没了的条目会消失（`dropped`）。
    没有新存储（还在旧单文件上）→ 404；索引读不动 / 来自更新的格式 → 409 `versions_unreadable`，零改动。"""
    path = _versions_path(doc_id)
    with _versions_lock(doc_id):
        if not engine_versionstore.has_store(path.parent, path.stem):
            abort(404)
        # 先过一遍读侧：读不动 / 未来格式在这里抛 IndexUnreadable，绝不被重建降级覆盖
        before = engine_versionstore.list_index(path.parent, path.stem) or {"entries": []}
        idx = engine_versionstore.rebuild_index(
            path.parent, path.stem, now=int(time.time()), write=True
        )
    old_ids = [e["id"] for e in before["entries"]]
    new_ids = [e["id"] for e in idx["entries"]]
    return jsonify(
        {
            "ok": True,
            "count": len(new_ids),
            "added": [i for i in new_ids if i not in old_ids],
            "dropped": [i for i in old_ids if i not in new_ids],
        }
    )


@app.get("/api/versions/<doc_id>/<vid>")
def api_versions_get(doc_id, vid):
    v = _open_timeline(doc_id).get(vid)
    if v is None:
        abort(404)
    return jsonify(v)


#: 空白排版（`_doc_objects` 为空）上不写的关键时刻（ADR 0211 第一期 4）；与前端 `useVersionCheckpoints` 的同一判据
_MOMENTS_SKIPPED_WHEN_BLANK = frozenset({"open", "close"})


@app.post("/api/versions/<doc_id>")
def api_versions_create(doc_id):
    body = request.get_json(force=True)
    doc = _validate_storage_document(body.get("doc"), require_sources=False)
    given = str(body.get("name") or "").strip()
    # 命名节点（ADR 0101）= 调用方明确说 `named` 且真给了名字。只给名字不说
    # named 的（「恢复前 10:32」这类程序起的名字）不算：名字是谁起的才是判据。
    named = bool(body.get("named")) and bool(given)
    refusal = _version_name_refusal(given)
    if refusal is not None:
        return refusal
    moment = body.get("moment")
    if moment is not None and moment not in VERSION_MOMENTS:
        return jsonify(
            {
                "error": f"未知的关键时刻: {moment}",
                "code": "version_moment_invalid",
                "params": {"moment": str(moment)[:40]},
            }
        ), 400
    if moment in _MOMENTS_SKIPPED_WHEN_BLANK and not _doc_objects(doc):
        # 空白排版的「打开」「离开」不是值得留下的事（ADR 0211 第一期 4）：以前每次加载新路径、离开项目都在用户项目里
        # 留一个只有空节点的 `.vx` 目录。不建目录、不写任何东西；前端那一侧同样不发（纵深）。「恢复前」等别的时刻照旧
        return jsonify({"skipped": True, **_document_save_extras(doc)})
    ver = {
        "id": "",  # 在版本锁内取（`_fresh_version_id`）：要对着锁内读到的现有节点核重名
        "name": given or time.strftime("%m-%d %H:%M"),
        "ts": int(time.time() * 1000),
        "auto": bool(body.get("auto")),
        "named": named,
        "description": str(body.get("description") or ""),
        "doc": doc,
    }
    if moment is not None:
        ver["moment"] = moment
    # 画布身份（R-03）：只在调用方真的给了的时候记；给了空串等于没给。
    if body.get("canvasId"):
        ver["canvasId"] = str(body["canvasId"])
    if body.get("canvasName"):
        ver["canvasName"] = str(body["canvasName"])
    with _versions_lock(doc_id):
        # schema 4 的版本节点在这一步冻结来源附件（chartSource 必须随节点落盘）；
        # schema 2 / 3 的节点不碰附件层。
        if doc.get("schema") == engine_documents.SCHEMA_CHART_PROJECT:
            _versions_directory(create=True)
            _freeze_document_sources(doc)
        tl = _timeline_for_write(doc_id)
        ver["id"] = _fresh_version_id(tl.entries())
        # 自动检查点与打开 / 关闭 / 恢复前若与最近一版内容相同则跳过（刷新 / 空转 / 反复开关
        # 不该刷版本）。导出 / 保存 / 写回**不跳过**：「导出成功」那一刻内容没变也是一件发生过的事，
        # 它的标记正是用户要找的东西（ADR 0101；判据与列表的 `unchanged` 同一个 `_same_as`）。
        last = tl.last() if _skippable_when_unchanged(ver) else None
        if last is not None and _same_as(last, ver) and _covers(last, ver):
            return jsonify(
                {"skipped": True, "version": _version_meta(last), **_document_save_extras(doc)}
            )
        if named:
            refusal = _named_budget_refusal(tl.named_bytes(extra=ver))
            if refusal is not None:
                return refusal
        tl.append(ver)
    return jsonify({"version": _version_meta(ver), **_document_save_extras(doc)})


def _skippable_when_unchanged(v: dict) -> bool:
    """这一条与上一条内容相同时可以不记：普通自动检查点，或打开 / 关闭 / 恢复前。命名的永远记。"""
    if not v.get("auto") or _is_named(v):
        return False
    moment = v.get("moment")
    return moment is None or moment in _MOMENTS_SKIPPED_WHEN_UNCHANGED


def _covers(prev: dict, v: dict) -> bool:
    """内容相同的上一条能不能顶替这一条。打开 / 关闭 / 恢复前是关键时刻：在「命名」视图里
    看得见、容量不够时比普通自动检查点后牺牲。上一条只是普通自动检查点时顶替不了——
    「恢复前」就会只剩一条最先被清掉、命名视图里也找不到的自动节点，回不去恢复前。"""
    if v.get("moment") is None:
        return True
    return _version_kind(prev) in ("named", "moment")


def _same_as(prev: dict, v: dict) -> bool:
    """同一张画布、同一份内容。画布身份也参与判据：两张画布内容恰好相同（复制一张画布之后
    很常见）时，只比 doc 会把**另一张画布**的检查点判成重复而跳过，于是那张画布在时间线上
    一个检查点都没有。"""
    if prev.get("_damaged") or v.get("_damaged") or prev.get("doc") is None:
        return False  # 读不出内容的一条不拿来比：不知道就不算相同
    return prev.get("canvasId") == v.get("canvasId") and json.dumps(
        prev.get("doc"), sort_keys=True
    ) == json.dumps(v.get("doc"), sort_keys=True)


@app.patch("/api/versions/<doc_id>/<vid>")
def api_versions_rename(doc_id, vid):
    body = request.get_json(force=True)
    with _versions_lock(doc_id):
        tl = _timeline_for_write(doc_id)
        v = next((e for e in tl.entries() if e["id"] == vid), None)
        if v is None:
            abort(404)
        was_named = _is_named(v)
        # 这一条原来占了多少**受保护**字节：命名节点之间改名 / 改说明也会让它变大
        protected_before = tl.entry_bytes(vid) if was_named else 0
        changes: dict = {}
        if "name" in body:
            # 起名 / 改名 = 命名节点（ADR 0101）。空名字不改名
            name = str(body["name"]).strip()
            refusal = _version_name_refusal(name)
            if refusal is not None:
                return refusal
            if name:
                changes["name"] = name
                changes["named"] = True
        if body.get("named") is False:
            # 删掉名字：变回普通节点，名字回到它自己时刻的时间串（不是
            # 「现在」——那会让一个旧节点看起来像刚拍的）
            changes["named"] = False
            changes["name"] = time.strftime("%m-%d %H:%M", time.localtime(v.get("ts", 0) / 1000))
        if "description" in body:
            changes["description"] = str(body["description"])
        if "auto" in body:  # 「保留此检查点」= 转正为手动版本
            changes["auto"] = bool(body["auto"])
        # **任何让受保护字节变多的改动**都过预算（Codex #679）：新起名、命名节点之间
        # 改成更长的名字、加长说明都算；变少或不变（删名字、改短）永远放行。拒绝发生在
        # 写之前，改动还没落盘，磁盘零改动
        if _is_named({**v, **changes}) and tl.entry_bytes(vid, changes) > protected_before:
            refusal = _named_budget_refusal(tl.named_bytes(replace=(vid, changes)))
            if refusal is not None:
                return refusal
        updated = tl.update(vid, changes)
        if updated is None:
            abort(404)
        return jsonify({"version": _version_meta(updated)})


@app.post("/api/versions/<doc_id>/<vid>/duplicate")
def api_versions_duplicate(doc_id, vid):
    with _versions_lock(doc_id):
        tl = _timeline_for_write(doc_id)
        v = tl.get(vid)
        if v is None:
            abort(404)
        copy = {
            **v,
            "id": _fresh_version_id(tl.entries()),
            # 副本的名字同样守长度上限（反复复制不能把名字越拼越长）
            "name": f"{v.get('name', '')[: VERSION_NAME_MAX - 3]} 副本",
            "ts": int(time.time() * 1000),
            "auto": False,
            "named": _is_named(v),
        }
        copy.pop("moment", None)  # 副本不是那个时刻本身（缩略图按 id 存，副本也没有）
        if copy["named"]:
            refusal = _named_budget_refusal(tl.named_bytes(extra=copy))
            if refusal is not None:
                return refusal
        tl.append(copy)
        return jsonify({"version": _version_meta(copy)})


@app.delete("/api/versions/<doc_id>/<vid>")
def api_versions_delete(doc_id, vid):
    with _versions_lock(doc_id):
        if not _timeline_for_write(doc_id).delete(vid):
            abort(404)
    return jsonify({"ok": True})


@app.put("/api/versions/<doc_id>/<vid>/thumb")
def api_versions_thumb_put(doc_id, vid):
    """给一个节点挂缩略图（ADR 0101）。只写图文件（atomicio），时间线 JSON 不动。

    节点必须还在（拍图与裁剪赛跑时它可能已经被裁掉了：404，图不落盘）——判据与
    写图在同一把锁里，裁剪不会在两者之间把节点拿走、留下一张孤儿图。
    """
    ext = _VERSION_THUMB_TYPES.get((request.mimetype or "").lower())
    if ext is None:
        return jsonify({"error": "缩略图只收 webp / png", "code": "version_thumb_invalid"}), 400
    # 上限卡在读取本身（Codex #679）：`get_data()` 先把整个 body 读进内存才轮到这里判大小，
    # chunked 请求没有 Content-Length，出错的客户端可以把内存吃满
    data = _read_body_capped(VERSION_THUMB_MAX_BYTES)
    if not data or len(data) > VERSION_THUMB_MAX_BYTES:
        return jsonify({"error": "缩略图为空或太大", "code": "version_thumb_invalid"}), 400
    if not _VERSION_ID_RE.match(vid):
        abort(404)
    # 只拍了页面的一块时带 `?box=x,y,w,h`（mm）；不带 = 整页
    raw_box = request.args.get("box")
    box = _parse_thumb_box(raw_box) if raw_box is not None else None
    if raw_box is not None and box is None:
        return jsonify({"error": "缩略图的裁切框不合法", "code": "version_thumb_invalid"}), 400
    with _versions_lock(doc_id):
        ids = {v.get("id") for v in _open_timeline(doc_id).entries()}
        if vid not in ids:
            abort(404)
        # 顺手清孤儿（已经读出节点清单了，扫一遍目录不另花什么）
        _sweep_version_thumbs(doc_id, ids)
        d = _version_thumbs_dir(doc_id)
        # **先原子写新图、落地之后再删另一种格式的旧图**（Codex #679）：新图写失败时旧图
        # 还在，接口报失败也就是真话（什么都没换）；先删后写的话，写失败时旧图已经没了。
        # 写成之后删旧图是尽力清理：删不掉只记日志、不算失败——两张同时在时
        # `_version_thumb_path` 取较新的那张，刚写上的新图胜出。
        engine_atomicio.write_bytes(d / f"{vid}.{ext}", data)
        # 裁切框紧跟着图：图与框必须说的是同一张。框写不上 / 旧框删不掉时把刚写的图也撤掉——
        # 宁可这一版没有缩略图（退回草图），也不让一张局部图按整页摆、或整页图按旧框裁
        box_path = d / f"{vid}.{_VERSION_THUMB_BOX_EXT}"
        try:
            if box is not None:
                engine_atomicio.write_bytes(box_path, json.dumps(box).encode("utf-8"))
            else:
                box_path.unlink(missing_ok=True)
        except OSError as exc:
            LOG.warning("版本缩略图的裁切框写不上，撤掉这张图: %s: %s", d, exc)
            try:
                (d / f"{vid}.{ext}").unlink()
            except OSError:
                pass
            return jsonify({"error": "缩略图写不上", "code": "version_thumb_write_failed"}), 500
        for other in _VERSION_THUMB_TYPES.values():
            if other != ext:
                try:
                    (d / f"{vid}.{other}").unlink()
                except FileNotFoundError:
                    pass
                except OSError as exc:
                    LOG.warning("旧格式的版本缩略图删不掉（新图已写上，它胜出）: %s: %s", d, exc)
    return jsonify({"ok": True, "thumb": ext})


@app.get("/api/versions/<doc_id>/<vid>/thumb")
def api_versions_thumb_get(doc_id, vid):
    path = _version_thumb_path(doc_id, vid)
    if path is None:
        abort(404)
    try:
        data = path.read_bytes()
    except OSError:
        abort(404)
    # 读一次、发这一份：`send_file` 留下的句柄在 Windows 上会挡住下一次
    # `os.replace` / 删除（与 GET /api/layouts 同一条教训）
    resp = Response(data, mimetype=f"image/{path.suffix[1:]}")
    # 同一个 vid 的图可能被重拍（换格式），不做长缓存
    resp.headers["Cache-Control"] = "no-cache"
    return resp


# ------------------------- Style / Spec profile ------------------------------
# 全局样式与出版规范的清单。**磁盘细节一律在 engine/profilestore.py**（用户
# 数据目录、原子写、乐观并发、损坏回退），这里只做 HTTP 形状与错误码映射。
#
# 旧位置 `LAYOUT_DIR/_styles.json` 在第一次访问时一次性迁进 store 并腾空
# （幂等；原件先整份备份进 `profiles/backup/`）。**不留两份权威**——一边改
# 样式另一边不知道时，下次读哪份全看读取顺序。


def _profiles_error(exc: engine_profilestore.ProfileStoreError):
    body = {"error": str(exc), "code": exc.code}
    if isinstance(exc, engine_profilestore.RevisionConflict):
        body["current"] = exc.current
    return jsonify(body), exc.status


@app.get("/api/profiles/<kind>")
def api_profiles_list(kind):
    try:
        engine_profilestore.migrate_legacy_styles()
        return jsonify({"profiles": engine_profilestore.list_profiles(kind)})
    except engine_profilestore.ProfileStoreError as exc:
        return _profiles_error(exc)


@app.post("/api/profiles/<kind>")
def api_profiles_create(kind):
    body = request.get_json(force=True, silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "请求体必须是对象", "code": "profile_bad_payload"}), 400
    name = body.get("display_name")
    if not isinstance(name, str) or not name.strip():
        return jsonify({"error": "配置需要一个名称", "code": "name_missing"}), 400
    try:
        engine_profilestore.migrate_legacy_styles()
        rec = engine_profilestore.create_profile(
            kind,
            body.get("data") or {},
            name,
            derived_from=str(body.get("derived_from") or ""),
        )
        return jsonify({"profile": rec})
    except engine_profilestore.ProfileStoreError as exc:
        return _profiles_error(exc)


@app.post("/api/profiles/<kind>/<pid>/duplicate")
def api_profiles_duplicate(kind, pid):
    body = request.get_json(force=True, silent=True) or {}
    name = body.get("display_name") if isinstance(body, dict) else None
    try:
        engine_profilestore.migrate_legacy_styles()
        rec = engine_profilestore.duplicate_profile(
            kind, pid, name if isinstance(name, str) and name.strip() else None
        )
        return jsonify({"profile": rec})
    except engine_profilestore.ProfileStoreError as exc:
        return _profiles_error(exc)


@app.patch("/api/profiles/<kind>/<pid>")
def api_profiles_update(kind, pid):
    body = request.get_json(force=True, silent=True)
    if not isinstance(body, dict):
        return jsonify({"error": "请求体必须是对象", "code": "profile_bad_payload"}), 400
    rev = body.get("expected_revision")
    if not isinstance(rev, int):
        # **界面必须带**：不带等于放弃「别人改过我就该知道」这条保证，
        # 而放弃它的表现是「我改的东西不见了」，没有任何报错。
        return jsonify({"error": "缺少 expected_revision", "code": "profile_revision_missing"}), 400
    patch = {k: body[k] for k in ("display_name", "data") if k in body}
    try:
        rec = engine_profilestore.update_profile(kind, pid, patch, rev)
        return jsonify({"profile": rec})
    except engine_profilestore.ProfileStoreError as exc:
        return _profiles_error(exc)


@app.delete("/api/profiles/<kind>/<pid>")
def api_profiles_delete(kind, pid):
    try:
        engine_profilestore.delete_profile(kind, pid)
        return jsonify({"ok": True})
    except engine_profilestore.ProfileStoreError as exc:
        return _profiles_error(exc)


@app.post("/api/profiles/<kind>/<pid>/reset")
def api_profiles_reset(kind, pid):
    try:
        return jsonify({"profile": engine_profilestore.reset_profile(kind, pid)})
    except engine_profilestore.ProfileStoreError as exc:
        return _profiles_error(exc)


@app.get("/api/profiles/<kind>/<pid>/export")
def api_profiles_export(kind, pid):
    try:
        engine_profilestore.migrate_legacy_styles()
        return jsonify(engine_profilestore.export_profile(kind, pid))
    except engine_profilestore.ProfileStoreError as exc:
        return _profiles_error(exc)


@app.post("/api/profiles/<kind>/import")
def api_profiles_import(kind):
    """导入**建成一条新的**用户配置，绝不覆盖既有的——所以不存在「导入把我的
    改动冲掉了」。载荷严格校验，只取白名单字段，不执行其中任何东西。"""
    raw = request.get_data(cache=False, as_text=False) or b""
    if len(raw) > engine_profilestore.MAX_IMPORT_BYTES:
        return jsonify({"error": "导入文件过大", "code": "profile_too_large"}), 413
    try:
        engine_profilestore.migrate_legacy_styles()
        rec = engine_profilestore.import_profile(raw, kind=kind)
        return jsonify({"profile": rec})
    except engine_profilestore.ProfileStoreError as exc:
        return _profiles_error(exc)


def port_is_free(port: int) -> bool:
    """此刻这个端口有没有人占着。socket 选项与真正 listen 的那个 socket **同一口径**（QA STATE-08-B1），
    平台策略只在 `localserver.bind_options`：POSIX 带 `SO_REUSEADDR`（上一个实例留下的 TIME_WAIT 不算占用），
    Windows 不带（带了会把别人正 listen 的端口判成空闲）。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        localserver.apply_bind_options(s, exclusive=False)
        try:
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def tavotto_is_serving(port: int) -> bool:
    """占着这个端口的是不是另一个 Tavotto（而不是别的程序）。"""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/version", timeout=1.5) as resp:
            return "build" in json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError, TimeoutError):
        return False


#: TCP 端口号的上限。**不是风格常量**：`bind()` 收到 65535 以上的号抛的是
#: `OverflowError` 而不是 `OSError`，而 `port_is_free()` 只 catch 后者。
MAX_PORT = 65535


def resolve_port(preferred: int, tries: int = 20) -> int | None:
    """要用的端口；None = 该端口上已经有一个 Tavotto 在跑，不必再起。

    被别的程序占用时顺延找下一个空闲端口——双击启动的应用不能因为端口冲突就
    一声不响地退出（窗口化打包下用户连 traceback 都看不到）。

    **顺延绝不越过 `MAX_PORT`。** 越过去的表现恰恰是这个函数自己承诺不许发生
    的那件事：`bind(65536)` 抛的是 `OverflowError`，而 `port_is_free()` 只
    catch `OSError`——于是 `preferred` 落在范围顶端 `tries` 个之内、且那几个
    都被占着时，这里**当场崩掉**。默认参数下窗口是 65516–65535；调用方把
    `tries` 调大，窗口就跟着变大。

    扫不动了就退回 `preferred`（与"全占满了"同一条出口）：交给 `app.run`
    报一个说得清的错，而不是从一个探测函数里抛 OverflowError。
    """
    if port_is_free(preferred):
        return preferred
    if tavotto_is_serving(preferred):
        return None
    for p in range(preferred + 1, min(preferred + 1 + tries, MAX_PORT + 1)):
        if port_is_free(p):
            return p
    return preferred  # 全占满了：交给 app.run 报错，至少日志里有据可查


#: `claim_port` 探了又占不到时重新判定几次。占不到只有一种成因：探完到 bind 之间那几微秒被别人抢了
#: ——多半就是同时启动的另一个 Tavotto，重新判定会认出它、走复用。
CLAIM_ATTEMPTS = 3


def claim_port(preferred: int, tries: int = 20) -> tuple[int, socket.socket | None] | None:
    """判定端口复用并**当场占住**要用的端口（#650）：None = 该端口上已经有一个 Tavotto；否则
    `(端口, 已 bind + listen 的 socket)`，交给 `localserver.serve_browser(listener=…)`。

    判定仍是 `resolve_port`（探测 + 认 Tavotto + 顺延）；紧接着 `localserver.claim` 真的 bind。占不到
    （探完到 bind 之间被抢）就重新判定——bind 本身才是裁判，探测只是挑候选。重试用完仍占不到，回
    `(端口, None)`：交给 serve_browser 自己 bind 报错，与从前「全占满了」同一条出口。
    """
    port = preferred
    for _ in range(CLAIM_ATTEMPTS):
        port = resolve_port(preferred, tries)
        if port is None:
            return None
        try:
            return port, localserver.claim("127.0.0.1", port)
        except OSError:
            LOG.info("端口 %d 探测后被占，重新判定", port)
    return port, None


def main():
    # 启动信息里有中文。Windows 上 stdout 一旦不是真控制台（被重定向到文件、
    # 由启动器接管管道）就退回系统区域编码，print 会 UnicodeEncodeError 直接
    # 打死进程——用户看到的是「启动即崩」，却查不出原因。
    # 实现收在 engine/cli.py（纯标准库，三个入口共用同一份）。
    engine_cli.use_utf8_streams()

    # 子命令（`tavotto open` / `tavotto doctor`）：外部程序（Codex 插件、安装器、
    # 编辑器、别的 Agent、用户自己）的入口。**必须在 argparse 之前拦**——主入口
    # 是纯 flag 形态（`tavotto --figures …`），改成 subparsers 会把既有命令行
    # 整个换掉。分派本身在 engine/cli.py（纯标准库），打包出来的 tavotto-cli
    # 走的是同一份，不必为一次交接付整个 Flask 的冷启动。
    rc = engine_cli.dispatch(sys.argv[1:])
    if rc is not None:
        sys.exit(rc)

    ap = argparse.ArgumentParser(
        description=__doc__,
        # 子命令在上面就分派掉了，argparse 看不见它——不在这儿写一句，
        # `tavotto --help` 里就查无此命令
        epilog="另有子命令（详见各自的 --help）:\n"
        "  tavotto open <图|脚本|目录>  把一张刚画好的图交给 Tavotto 打开\n"
        "  tavotto doctor               检查本机安装并维护交接用的安装清单",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--figures", default=None, help="面板图所在目录（缺省恢复最近打开的项目）")
    ap.add_argument("--port", type=int, default=5089)
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument(
        "--open-stem",
        default=None,
        help="启动后在界面里定位这个面板（stem）；由 `tavotto open` 传入",
    )
    ap.add_argument(
        "--open-pick",
        default=None,
        help="启动后打开这个脚本的 Figure 选择器（多图交接）；由 `tavotto open` 传入",
    )
    ap.add_argument(
        "--desktop-sidecar",
        action="store_true",
        help="作为 Tavotto 桌面应用的后端运行：127.0.0.1（优先壳建议的端口）+ "
        "桌面认证 + 父进程跟随退出（由桌面壳启动，不建议手动使用）",
    )
    ap.add_argument(
        "--insecure-no-auth",
        action="store_true",
        help="禁用本地会话认证（任何本机页面/进程都能调用全部 API）。"
        "仅供开发调试（vite dev proxy / 手工 curl），生产环境不要用",
    )
    args = ap.parse_args()
    if args.desktop_sidecar:
        engine_startupphase.mark("imports_done")
    # 壳的 hello（stdin 首行）要在恢复项目之前看一眼：超时后「重新启动」带 safe_start，这一次不恢复上次项目
    # （TVD-DT76）。读到的字典原样交给 desktop_mode.run，首行只读这一次。
    hello = desktop_mode.read_hello() if args.desktop_sidecar else None
    safe_start = desktop_mode.parse_safe_start((hello or {}).get(desktop_mode.SAFE_START_FIELD))

    setup_logging()
    # 把 MSIX 宿主（Codex 桌面版等）私有区里的旧数据补回真实目录（#1574 善后，一次性、无界面、永不抛）。
    # 必须早于任何读配置 / 恢复上次项目的动作；大目录（受管环境 / CLI）不在这里搬，用到时才搬。
    engine_msixmigrate.run_once()
    # 安装清单刷成「这套 Tavotto 现在在这儿」。安装器只写得了装的那一刻，
    # 而用户会把 .app 拖到别处、会用免安装形态、macOS 压根没有安装后钩子——
    # 每次启动刷一遍，外部程序（Codex 插件）查到的就永远是最后真跑起来过的
    # 那一套。**失败一律不打扰用户**：清单只是快路径，已知安装位置那条腿还在。
    if engine_locate.refresh_manifest() is None:
        LOG.debug("安装清单未能刷新（不影响使用）")

    # 落地地址的形状（含 `?open=<stem>`）只有 handoff.browser_url 一个出处：
    # 前端 lib/openRequest.ts 认的就是它，两边别各写一份。
    def landing(p: int) -> str:
        return engine_handoff.browser_url(
            p, engine_handoff.Target("", args.open_stem, args.open_pick)
        )

    insecure = args.insecure_no_auth or os.environ.get("TAVOTTO_INSECURE_NO_AUTH") == "1"

    # **先问端口上是不是已经有一个 Tavotto，再做任何启动副作用**（#641）。复用路径只是把人指过去：
    # 这个进程不提供服务，下面那些——清缓存线程、把 AI 会话标成中断、装载并预热 PDF 后端（起 render
    # child、后台线程里 import pikepdf / HarfBuzz）、开项目起 watcher——在这里做全是白做，而且有害：
    # 把 AI 会话标成中断改的是**在跑那个实例**正进行中的会话；预热线程是 daemon，本进程打印完就退，
    # 解释器收尾时它还在 import 原生扩展，Linux 上直接 SIGSEGV / abort（py3.10 CI 抓到，-11）。
    # 桌面 sidecar 不走端口复用（端口由壳分配），照旧在下面起服务前预热。
    #
    # 要起服务就**当场占住端口**（#650）：下面的启动要花几秒，只探不占的话两个同时启动的实例会挑中同一个
    # 空闲端口，后 bind 的那个启动完才 EADDRINUSE 退出，而不是认出对面是 Tavotto、走复用。占住之后，别的
    # 实例这几秒里看到的是「有人 listen」，复用探测连得上、等这边起服务就答。
    port = None
    listener = None
    if not args.desktop_sidecar:
        claimed = claim_port(args.port)
        if claimed is not None:
            port, listener = claimed
        else:
            # 端口上已经有一个 Tavotto 在跑：把浏览器指过去就够了，别再起一个。
            # 双击应用图标的用户没有终端可看，这里必须自己把事办圆。
            # 复用是一次**安全的 token 交接**：凭本机凭据文件向在跑的实例换一枚
            # 一次性 nonce（session_client.relaunch_nonce）；对面是老版本或
            # --insecure-no-auth 的实例时换不到，裸地址也照样能用。
            url = landing(args.port)
            nonce = engine_session_client.relaunch_nonce(args.port)
            if nonce:
                url += "#dnonce=" + nonce
            if args.no_browser or not launchhint.can_open_browser():
                # 没有浏览器可开（服务器上经 SSH 转发用）：换到的 nonce 只能靠这里
                # 交给人，与首次启动打印带 nonce 的地址同一口径。不打印就等于白换。
                # 没有图形会话时 webbrowser 会退到 lynx / w3m 占满终端，所以与 --no-browser 同一条路。
                print(f"* Tavotto 已在 {landing(args.port)} 运行")
                if not launchhint.can_open_browser():
                    print(
                        f"* 在你自己的电脑上转发端口：{launchhint.ssh_forward_command(args.port)}"
                    )
                    print(launchhint.ssh_host_hint(args.port))
                print(f"* 打开 {url}")
                return
            print(f"* Tavotto 已在 {landing(args.port)} 运行，打开现有窗口")
            webbrowser.open(url)
            return

    if args.desktop_sidecar:
        engine_startupphase.mark("housekeeping")
    threading.Thread(
        target=prune_render_cache, daemon=True, name="mm-cache-prune"
    ).start()  # 启动清一次历史存量
    # 引擎会话缓存同理：get() 里的触发点只在新建会话时走，长开不新建的实例靠这次
    threading.Thread(
        target=engine_pool.prune_engine_cache, daemon=True, name="mm-engine-cache-prune"
    ).start()
    # Conda 激活捕获的结果文件含完整环境变量（可能有许可证串 / 令牌）：清上个进程崩溃留下的，并登记退出清理
    engine_launcher.startup()
    # runtime 素材的 materialized cache（可删除可重建的派生物）同一治理
    threading.Thread(
        target=engine_runtimeasset.prune_cache, daemon=True, name="mm-runtime-cache-prune"
    ).start()
    # 上个进程留下的 running AI 会话一律标为已中断（绝不显示为空/unknown）
    n = engine_ai_history.mark_interrupted_running()
    if n:
        LOG.info("上次运行遗留的 %d 个 AI 会话已标记为中断", n)
    engine_ai_history.purge(keep_days=180)
    engine_ai_history.purge_requests()
    engine_ai_history.purge_drafts()
    try:  # 转换候选目录：失败后留给诊断包的（6 小时）与超龄的
        engine_ai_convert.prune_expired()
    except Exception:  # noqa: BLE001 —— 清扫失败不挡启动
        LOG.warning("清理转换候选目录失败", exc_info=True)
    try:  # 数据整理候选目录（ADR 0215）：只清超龄的（两个 Tavotto 进程可能共用数据目录，别的进程的新候选不动）
        engine_ai_data_prepare.prune_expired()
    except Exception:  # noqa: BLE001 —— 清扫失败不挡启动
        LOG.warning("清理数据整理候选目录失败", exc_info=True)
    # 执行追踪（ADR 0151）：属主已不在的运行中记录收成 interrupted、过期的清掉；永不抛、不挡启动
    engine_exectrace.recover_on_startup()
    # 选中的 PDF 后端在起服务前装载好（契约层是惰性装载的）：第一次 probe 不再多付一次
    # import 的延迟；选了装不上的后端在这里就报出来，不静默回退（ADR 0067 / 0072）
    if args.desktop_sidecar:
        engine_startupphase.mark("pdf_backend")
    LOG.info("PDF 后端: %s", engine_logsafe.known(pdfbackend.warm(), pdfbackend.BACKENDS))
    if not args.desktop_sidecar:
        # 桌面模式的升级由 Tauri 层负责，Python updater 连后台检查都不跑
        engine_updater.check_in_background()  # 默认每天一次；设置里可关，关了不联网
    engine_contactsend.start_poller()  # 联系作者的回信：启动时 + 每 6 小时；没有已发的信就一次网络都不发
    engine_proinstall.register()  # 高级版闭源组件（ADR 0198）：授权激活 / 刷新成功后与每日后台刷新各查一次更新（后台线程）
    engine_license.start_background_refresh()  # 高级版授权：启动后一次 + 每天一次；没有令牌就一次网络都不发
    engine_reviewshare.start_poller()  # 外部审阅的意见：启动时 + 每 30 分钟；没有未到期的分享就一次网络都不发

    # --figures 最高优先；否则恢复最近项目；都没有（或无效）→ 界面里的
    # Project Picker 接手，进程不再直接退出。
    where = "窗口" if args.desktop_sidecar else "浏览器"
    if args.desktop_sidecar:
        engine_startupphase.mark("project_open")
    # 安全启动（上次握手超时后的「重新启动」）：不恢复上次项目，直接进项目选择页；`--figures` 显式参数照常
    candidate = args.figures or (None if safe_start else engine_config.last_project())
    if candidate:
        try:
            st = open_project(candidate)
            print(f"* 项目: {st['figures_dir']}（{st['scripts']} 个脚本）")
            if st.get("drafted"):
                print("* 未找到注册表，已静态扫描生成草稿（cost 默认 medium，请按需修正）")
            if st.get("conflicts"):
                print(
                    f"  ⚠ {len(st['conflicts'])} 个 stem 归属冲突未分配，"
                    f"请在注册表中手工裁决: {', '.join(st['conflicts'])}"
                )
        except (RuntimeError, OSError) as exc:
            print(f"* 无法打开项目 {candidate}: {exc}")
            print(f"* 请在{where}中选择或新建项目")
        except Exception:  # noqa: BLE001 —— 打开上次项目的任何失败都不挡启动
            # 注册表 / 状态文件坏了会引出 RuntimeError / OSError 以外的异常（ValueError、KeyError、
            # UnicodeDecodeError、AtomicWriteError……）：冒出去就是进程在握手前退出、救援页「重新启动」
            # 永远同一个结果（TVD-MHQJ）。照样起服务，界面里的项目选择页接手。
            LOG.error("启动时打开项目失败，改由项目选择页接手", exc_info=True)
            print(f"* 请在{where}中选择或新建项目")
    else:
        print(f"* 尚未选择项目：请在{where}中新建或打开一个项目")

    if args.desktop_sidecar:
        # 一次**真实的应用会话**开始了。放在这里而不是 import 时：
        # `tavotto --help` / `tavotto doctor` / 打包脚本 / 单测都会 import
        # 到 app 模块，把它们算进 DAU 会让这个数字从第一天起就是假的。
        # 没同意时这一行什么都不做；用户在本次会话里同意之后由
        # telemetry.set_consent 补发（同一次会话只发一条）。
        engine_telemetry.note_app_started("desktop")
        try:
            sys.exit(desktop_mode.run(app, hello=hello))
        finally:
            from .rendercore import renderhost as rc_renderhost

            rc_renderhost.shutdown_shared_for_exit()

    url = landing(port)
    if insecure:
        print(
            "* ⚠ 已禁用本地会话认证（--insecure-no-auth）：任何本机页面/进程"
            "都能调用全部 API，仅供开发调试"
        )
    else:
        # 浏览器模式与桌面模式共用同一道会话边界（security.py / ADR 0008）：
        # 一次性 nonce 走落地 URL 的 fragment（不进 HTTP 请求行与访问日志），
        # 本机 CLI/脚本凭 0600 凭据文件的 X-Tavotto-Auth 头直连。
        state, nonce = security.new_browser_state(port)
        app.config[security.STATE_KEY] = state
        url += "#dnonce=" + nonce
        import atexit

        atexit.register(engine_session_client.remove_secret, port)
    if port != args.port:
        print(f"* 端口 {args.port} 被占用，改用 {port}")
    # 没有图形会话（经 SSH / 纯终端）时不开：webbrowser 会退到 lynx / w3m，占满终端还跑不了 JS
    open_browser = not args.no_browser and launchhint.can_open_browser()
    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    # 同上：真的要开始服务了才算一次会话。**上面「已有实例在跑，把浏览器
    # 指过去就完事」那条分支刻意不记**——那个进程没有提供任何服务。
    engine_telemetry.note_app_started("browser")
    # 不用 `app.run`：werkzeug 的 server 在 bind 与 listen 之间反查主机名，
    # 反向 DNS 无回音的机器上首开卡 30–60 s，此间端口已 bind 未 listen（macOS
    # 上连接是 timed out 而不是 refused），就绪探测全部干等。缺陷、证据与逐项
    # 对照见 localserver.py。
    try:
        # 登录地址在服务已 listen 之后作为最后一块打印（launchhint 模块注释）：它之前的输出都可能把它埋掉
        localserver.serve_browser(
            app,
            "127.0.0.1",
            port,
            listener=listener,
            announce=lambda: print(
                launchhint.ready_banner(url, port, opened=open_browser), flush=True
            ),
        )
    finally:
        if not insecure:
            engine_session_client.remove_secret(port)


if __name__ == "__main__":
    main()
