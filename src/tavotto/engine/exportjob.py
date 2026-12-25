"""导出作业 —— 一次导出的生命周期只有这一份实现。

`exportreq` 回答「要什么」，这个模块回答「怎么把它变成磁盘上的文件」：

```text
prepare(spec)     → ExportJob（请求已规范化、已校验，还没碰磁盘）
validate(job)     → 这次导出会撞上什么（重名、目录写不了、格式/PPI 不搭）
run(job, produce) → 真的出文件：临时目录 → 逐格式产出 → 原子放到最终位置
cancel(job_id)    → 取消并清干净临时文件
progress(job_id)  → 断线之后补拉当前状态
```

### 三条不肯让步的性质

**1. 原子。** 渲染后端把字节写进 `<export_dir>/.tavotto-export-<job>/` 里的
临时文件，全部产出完成之后才 `os.replace` 到最终名字上。导出中途断电/被杀/
磁盘满，导出目录里**不会出现半个 PDF**——用户点开的每一个文件都是完整的。
临时目录与最终目录同一个文件系统，所以 replace 是原子的。

**2. 部分失败可见。** 一次请求要 PDF+PNG，PNG 挂了，PDF 照常交付，
`status` 是 `partial` 而不是 `done`，`outputs[]` 里那一项带自己的
`error.code`。**不许把部分成功报成全部成功**，也不许因为一项失败就把另一项
已经渲染好的成果扔掉。

**3. 取消不留垃圾。** `cancel()` 置事件位；`produce` 在每个对象、每个格式之间
问一次。取消时整个临时目录被删掉，最终目录一个字节没动过。

### 快照

`document_revision` 是**客户端在导出开始那一刻**取的文档修订号，原样存进作业、
原样回给客户端。服务端不去猜文档变没变——它看不见前端的编辑；客户端拿回执里
的这个值与当前值一比，就能说出「导出期间这份文档又被改过」。多格式共享同一个
作业 = 共享同一份对象快照，所以 PDF 与 PNG 必然出自同一个语义状态。
"""

from __future__ import annotations

import contextlib
import json
import logging
import shutil
import threading
import time
import urllib.parse
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, ContextManager

from . import atomicio, brand, exectrace, exportreq, projectroot, taskdiag, trace as tracemod
from .exportreq import ExportRequest, ExportRequestError

#: 未分类异常的回溯写进 app.log；诊断包那份经 `ExportLogFormatter` 只留类型与帧行，原文不出门
LOG = logging.getLogger(__name__)

#: 作业状态。`partial` 是独立一档 —— 把它并进 `done` 或 `failed` 都会说谎。
STATUS_PENDING = "pending"
STATUS_RUNNING = "running"
STATUS_DONE = "done"
STATUS_PARTIAL = "partial"
STATUS_FAILED = "failed"
STATUS_CANCELLED = "cancelled"
STATUS_CONFLICT = "conflict"
#: 全部状态（闭集；诊断日志按它放行明文，`engine/logsafe.known`）。
STATUSES = (
    STATUS_PENDING,
    STATUS_RUNNING,
    STATUS_DONE,
    STATUS_PARTIAL,
    STATUS_FAILED,
    STATUS_CANCELLED,
    STATUS_CONFLICT,
)

#: 本模块会发出的**全部**错误码（同 `exportreq.ERROR_CODES` 的理由：
#: `job.error_code` 是赋值不是字面量响应，正则扫不到）。
#: `app.py` 的导出路径另外会发 `export_render_failed` 与 `source_missing`。
ERROR_CODES = (
    "export_dir_unwritable",
    # 导出目录在项目里、而项目文件夹已被改名 / 挪走（B4）：不替用户把它建回来
    "project_folder_missing",
    "tmp_dir_failed",
    "export_failed",
    "format_failed",
    # 修改后的 .py 的逐项失败（ADR 0171；由 app.py 填进 `Produced.error_code`）
    "script_export_diverged",
    "script_export_native",
    "script_export_r_source_unavailable",
    "script_export_no_savefig",
    "script_export_no_script",
    "script_export_not_python",
    "script_export_run_failed",
    "script_export_same_file",
    "script_export_script_changed",
    "script_export_unreadable",
    # 逐项失败里「这条路给不出 EPS」的两档（ADR 0046；由 app.py 的 produce 填进
    # `Produced.error_code`，与 `format_failed` 同一条漏斗 `_legacy_export_response`）
    "eps_not_for_canvas",
    "eps_needs_script",
    # 一次作业里一张图的所有格式出自同一个基准（#1185 / #1209）：有脚本但活 Figure 没被证明出自这份
    # 文件 → `eps_source_unverified`；有脚本、有证明但现在没有活 Figure（冷 worker）→ `eps_needs_live_figure`；
    # 作业汇总处发现基准身份对不上 → `export_basis_mismatch`。都是逐项失败，其余格式照常交付
    "eps_source_unverified",
    "eps_needs_live_figure",
    "eps_background_unsupported",
    # 带画布标注的原图导出要 EPS：标注含 PostScript 表达不了的东西（alpha<1 等）时只这一项失败
    "eps_annotations_unsupported",
    "export_basis_mismatch",
    "svg_source_unsupported",
    # 脚本现画的图没有同一次运行产出的 SVG 表示（脚本里有自定义绘制 / 刻度回调等，worker 不给配对）：只这一项失败
    "svg_figure_unavailable",
    # 执行来源（有脚本 / 改过 overrides 或运行时素材）缺与当前执行匹配的导出级 SVG 快照：先重新运行脚本；
    # 与「来源本身没有 SVG 表示」的 `svg_source_unsupported` 分开，后者不该让人去重跑脚本
    "svg_snapshot_missing",
    "no_output",
    "publish_failed",
    "report_failed",
    "report_write_failed",
    "report_missing_payload",
    # 有限产物验证（U08，ADR 0068）：封口的 staging 文件在**提交点之前**重新打开检查，必需项失败
    # （严格规范下 unknown 也算）就不发布这一项——不合格的文件不出现在用户的导出目录里（RC-073）
    "artifact_rejected",
    # 渲染后端此刻不可用（依赖包 / 批准字体不在）：由调用方的 `classify_error` 认出来（ADR 0072）
    "backend_unavailable",
    # 作业开始之后改了数据指认（ADR 0106 §五）：提交守卫里再核一次代次对不上，一个文件都不发布；可重试
    "input_remap_changed",
)

#: 作业保留多久（秒）。界面拿 job_id 补拉状态要在这个窗口内。
_TTL_S = 15 * 60

#: 临时目录前缀。以点开头 = 大多数文件管理器默认不显示，也不会被用户当成成果。
TMP_PREFIX = ".tavotto-export-"


@dataclass
class Output:
    """一个格式的产出。**成功与失败是同一个结构**——失败项也要出现在清单里。"""

    format: str
    name: str | None = None
    url: str | None = None
    bytes: int | None = None
    width_px: int | None = None
    height_px: int | None = None
    width_mm: float | None = None
    height_mm: float | None = None
    #: 这一份是不是真矢量。**不许对 PNG 报 True**（共享规则 §8）
    vector: bool = False
    status: str = STATUS_DONE
    error_code: str | None = None
    error_params: dict = field(default_factory=dict)
    #: `replace` 策略下真的盖掉了一个已有文件
    replaced: bool = False
    #: ArtifactManifest 的投影（`rendercore.inspector.summary`）：verdict + 每项四值判据 + 说明。
    #: 失败项也带（拒绝的理由就在里面）；没检查过是 None。
    manifest: dict | None = None
    #: 修改后的脚本（ADR 0171）写进去了什么、哪些没写进去；别的产物没有这个键。
    script_report: dict | None = None
    #: 生产路径自己说的「透明背景实际怎么处理」：`BG_FIGURE_TRANSPARENT` / `BG_PAGE_TRANSPARENT` /
    #: `BG_AS_SOURCE`；没说 = None（按原样）。
    background: str | None = None
    #: 打开成品量出来的色彩模式（`cmyk` / `rgb`，ADR 0256）；只有要求转 CMYK 的作业量，其余没有这个键
    color_space: str | None = None

    def to_payload(self) -> dict:
        extra = {"script_report": self.script_report} if self.script_report is not None else {}
        if self.color_space is not None:
            extra["color_space"] = self.color_space
        if self.background is not None:
            extra["background"] = self.background
        return {
            **extra,
            "format": self.format,
            "name": self.name,
            "url": self.url,
            "bytes": self.bytes,
            "dimensions": {
                "px": [self.width_px, self.height_px] if self.width_px and self.height_px else None,
                "mm": [self.width_mm, self.height_mm] if self.width_mm and self.height_mm else None,
            },
            "vector": self.vector,
            "status": self.status,
            "replaced": self.replaced,
            "error": (
                {"code": self.error_code, "params": self.error_params} if self.error_code else None
            ),
            "manifest": self.manifest,
        }


#: `Produced.background` / `Output.background` 的取值：页面底被去掉（图内脚本自己的底色保留）/ 请求被忽略、保持来源原样。
BG_PAGE_TRANSPARENT, BG_AS_SOURCE = "page_transparent", "as_source"
#: 位图「透明那一遍」里至少一张有脚本的图由脚本连 figure / axes 底色一起去掉了（QA 1207 P1-5）；
#: 没能去掉的图各自有一条警告，仍只去了页面底。
BG_FIGURE_TRANSPARENT = "figure_transparent"

#: 一项产物相对「基准」的做法：原件字节拷贝 / 同一基准转换 / 由活 Figure 重画。
BASIS_COPY, BASIS_CONVERT, BASIS_REDRAW = "copy", "convert", "redraw"


@dataclass(frozen=True)
class Basis:
    """一项产物出自哪个基准：做法 + 基准的字节身份（磁盘原件的 sha256）。

    重画（`redraw`）的身份只能是**已被证明绑定到那份字节**的 hash；没有证明就不该有这个值
    （生产路径应当直接逐项失败），`None` 在断言里一律不等于任何基准。
    """

    how: str
    source_sha256: str | None


def enforce_one_basis(produced: list[Produced], reference_sha256: str) -> list[Produced]:
    """作业级断言（#1185 / #1209）：同一张图的所有已声明基准的格式必须出自同一个基准。

    不是在每个格式的生产路径里各加一个 if，而是在作业汇总处对**结果**核一遍：声明了基准、
    却与 `reference_sha256` 不同（含 `None`）的那一项改成逐项失败 `export_basis_mismatch`，
    其余格式照常交付。没声明基准的项不受约束（尚未接入的路径行为不变）。
    """
    checked: list[Produced] = []
    for item in produced:
        if (
            item.tmp_path is not None
            and item.error_code is None
            and item.basis is not None
            and item.basis.source_sha256 != reference_sha256
        ):
            item = Produced(
                format=item.format,
                error_code="export_basis_mismatch",
                error_params={"format": item.format},
            )
        checked.append(item)
    return checked


@dataclass
class Produced:
    """`produce()` 交回来的一件东西：一个临时文件，或者一次失败。"""

    format: str
    tmp_path: Path | None = None
    width_px: int | None = None
    height_px: int | None = None
    width_mm: float | None = None
    height_mm: float | None = None
    vector: bool = False
    error_code: str | None = None
    error_params: dict = field(default_factory=dict)
    #: 生产者交出的**计划**半张（页面 pt / 像素 / ppi / 是否矢量 / 期望文字行 / 源与回执引用）与检查器补上的
    #: 观测 / 判据 / 政策——`run()` 里 `inspect` 钩子读写它；发布时投影进 `Output.manifest`。
    manifest: dict | None = None
    #: 这一项出自哪个基准（`Basis`）；只有声明了的才受 `enforce_one_basis` 的断言约束。
    basis: Basis | None = None
    #: 多页 PDF（#1370）：每一页各自的单页产物（带尺寸与临时文件）。检查器只读首页，所以 `inspect` 钩子逐页检查它们；
    #: 不发布，只是检查的输入。单页导出恒为 `None`。
    parts: list["Produced"] | None = None
    #: 见 `Output.script_report`。
    script_report: dict | None = None
    #: 见 `Output.background`：生产者如实声明，不由请求推断。
    background: str | None = None
    #: 见 `Output.color_space`
    color_space: str | None = None
    #: 原样复制 / 转码的照片只认冻结源自己声明的两轴密度，供成品检查使用。
    source_dpi: tuple[float, float] | None = None


class Cancelled(Exception):
    """`produce()` 发现取消位被置上时抛它。不是错误，是用户的决定。"""


@dataclass
class ExportJob:
    id: str
    request: ExportRequest
    export_dir: Path
    status: str = STATUS_PENDING
    outputs: list[Output] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    #: `warnings` 里**渲染计划 problems** 那几条的结构化形态（`code` / `object_id` / `chars` …，加 `message` = 对应的警告原句）。
    #: 界面按 `code` 取正式文案；`warnings` 原句保留给 CLI / MCP / 日志，也是老前端的回退。
    warning_items: list[dict] = field(default_factory=list)
    error_code: str | None = None
    error_params: dict = field(default_factory=dict)
    #: 结构化错误可不可重试。`False` 的典型是"格式不支持"，重试一百次也一样
    error_recoverable: bool = True
    started_at: float = 0.0
    finished_at: float = 0.0
    created_at: float = field(default_factory=time.time)
    phase: str = "queued"
    step: int = 0
    total: int = 1
    #: 成品转成 CMYK 再发布（ADR 0256）。只有投稿核对的导出端点置真；不在 `ExportRequest` 里——
    #: 普通导出的请求、计划身份与产物与从前逐字节相同。
    cmyk: bool = False
    _cancel: threading.Event = field(default_factory=threading.Event, repr=False)
    _tmp_dir: Path | None = field(default=None, repr=False)
    # 计算面板实际使用的来源字节，发布前用同一指纹复核。
    # 计算图来源依赖：键是 file_id 或 (file_id, chart_source 摘要)，值是 (来源路径, sha256)；发布前逐条复核
    _chart_source_dependencies: dict[object, tuple[Path, str]] = field(
        default_factory=dict, repr=False
    )
    #: 已经开始往最终目录落盘。**过了这个点取消不再被接受**——第一个
    #: `os.replace` 之后就没有"一个字节没动过"可言了。
    #: 读写它一律持 `_commit_lock`（见下）。
    _committed: bool = field(default=False, repr=False)
    #: 把「置提交点」与「接受取消」串起来的锁。
    #:
    #: 只用一个布尔挡不住：`cancel()` 读到 `False` 之后、`_cancel.set()` 之前，
    #: 执行线程完全可能跑完最后一次检查并把 `_committed` 置上——于是
    #: `cancel()` 回了 `True` 而作业照常报 `done`，正是提交点想消掉的那个行为
    #: （PR #214 第三轮评审）。两边在同一把锁里做「检查 + 改状态」才没有缝。
    _commit_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    #: 冲突时告诉界面是哪几个名字撞了（`overwrite=ask`）
    conflicts: list[str] = field(default_factory=list)
    #: 这次修改后的 .py 落到哪个文件名（ADR 0171）：`produce` 用它确认不会盖掉原脚本。
    script_name: str | None = None
    #: Trusted source type, set by the project resolver before planning or reserving names.
    script_suffix: str | None = None
    validation_summary: dict = field(default_factory=dict)
    report: Output | None = None
    #: 阶段轨迹（U09，ADR 0071）：prepare → source / compile / compose / raster（生产者按自己的步子记）→
    #: inspect → publish → report；坏在哪一步就停在哪一步。有界、不记内容，随 `to_payload()` 走。
    trace: tracemod.Trace = field(default_factory=tracemod.Trace, repr=False)
    #: 这些图（面板 id）有脚本时由 worker 现画、不取磁盘上的旧产物（哪怕没有 override）。外部审阅用：用户在「图文件与脚本当前输出
    #: 不一致」的选择卡上选了「按脚本当前输出」，那张图的画面要与同一时刻的 manifest 元素表出自同一份脚本。私有，不进 `to_payload()`。
    rerender_sources: frozenset = field(default_factory=frozenset, repr=False)
    #: 发起这次导出的项目（T04）。任务绑定诊断与 `/api/export/state` 按它认领：别的项目拿 job_id 读不到。
    #: 私有，不进 `to_payload()`。`None` = 没有项目上下文的调用方（测试 / 内部探针）。
    project_id: str | None = field(default=None, repr=False)
    #: 执行追踪（ADR 0151，只观察；不进 `to_payload()`）：建作业时开，终局时映射阶段轨迹并冻结
    exec_trace: object = field(default_factory=exectrace.NullTrace, repr=False)
    #: 终局快照只写一次（`_emit` 在每个终局都会走到，这里去重）。
    _diag_recorded: bool = field(default=False, repr=False)
    #: 终局回调（导出终态遥测 `export_result`）。由**接受了这次导出的路由**在 `prepare` 之后挂上；
    #: 没挂的调用方（测试 / MCP 桥）一个字节都不发。`_emit` 在作业走到终局时调它**最多一次**
    #: （`_terminal_notified` 去重）：内部的重复 `_emit`、SSE 补拉、`/state` 轮询都不会再触发。
    on_terminal: Callable[["ExportJob"], None] | None = field(default=None, repr=False)
    _terminal_notified: bool = field(default=False, repr=False)

    # -- 取消 ---------------------------------------------------------------
    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def check_cancelled(self) -> None:
        if self._cancel.is_set():
            raise Cancelled()

    def to_payload(self) -> dict:
        outputs = [o.to_payload() for o in self.outputs]
        if self.report is not None:
            outputs.append(self.report.to_payload())
        return {
            "job_id": self.id,
            "status": self.status,
            "request": self.request.to_payload(),
            "outputs": outputs,
            "warnings": list(self.warnings),
            "warning_items": [dict(i) for i in self.warning_items],
            "validation_summary": dict(self.validation_summary),
            "conflicts": list(self.conflicts),
            "export_dir": str(self.export_dir),
            "document_revision": self.request.document_revision,
            "progress": {"phase": self.phase, "step": self.step, "total": self.total},
            "trace": self.trace.to_payload(),
            "timing": {
                "started_at": self.started_at or None,
                "finished_at": self.finished_at or None,
                "elapsed_ms": (
                    round((self.finished_at - self.started_at) * 1000)
                    if self.started_at and self.finished_at
                    else None
                ),
            },
            "error": (
                {
                    "code": self.error_code,
                    "params": self.error_params,
                    "recoverable": self.error_recoverable,
                }
                if self.error_code
                else None
            ),
        }


# ------------------------------ 作业登记表 -----------------------------------

_JOBS: dict[str, ExportJob] = {}
_LOCK = threading.Lock()


#: 已经走完的状态。TTL 只清这些——**还在跑的作业不许被清**。
_TERMINAL_STATUSES = frozenset(
    {STATUS_DONE, STATUS_PARTIAL, STATUS_FAILED, STATUS_CANCELLED, STATUS_CONFLICT}
)


def _sweep() -> None:
    """过期作业清出去。**顺便清掉它可能留下的临时目录**——进程被 kill 时
    `run()` 的 finally 跑不到，那些目录会一直躺在用户的导出目录里。

    **只清进过终局的**。第一版按 `max(created_at, finished_at)` 判，而在跑的
    作业 `finished_at` 是 0——一次跑超过 15 分钟的导出会在下一次 `prepare()`
    时被当成过期：临时目录被删、作业从表里消失，于是发起它的客户端拿到
    `unknown`，而它的生产者还在往一个已经不存在的目录里写（PR #214 复审）。
    """
    now = time.time()
    for jid, job in list(_JOBS.items()):
        if job.status not in _TERMINAL_STATUSES:
            continue
        if now - max(job.created_at, job.finished_at) > _TTL_S:
            _drop_tmp(job)
            _JOBS.pop(jid, None)


def get(job_id: str) -> ExportJob | None:
    with _LOCK:
        return _JOBS.get(job_id)


def progress(job_id: str) -> dict:
    job = get(job_id)
    if job is None:
        return {"job_id": job_id, "status": "unknown"}
    return job.to_payload()


def cancel(job_id: str) -> bool:
    """请求取消。回「有没有这个作业可取消」——**不是「已经取消了」**：
    真正的清理发生在执行线程回到检查点的那一刻。

    **落盘一开始就没得取消了。** 第一个 `os.replace` 之后，上一版文件的内容
    已经不在了，"最终目录一个字节没动过"这句承诺兑现不了；而回一个
    `cancelling: true` 然后让作业照常报 `done`，是**说了一句做不到的话**
    （PR #214 复审）。所以有一个明确的提交点：`_committed` 置上之后
    `cancel()` 如实回 `False`。
    """
    job = get(job_id)
    if job is None or job.status in _TERMINAL_STATUSES:
        return False
    # 「还没提交」与「置上取消位」必须**原子**地一起发生
    with job._commit_lock:
        if job._committed:
            return False
        job._cancel.set()
        return True


def sweep_stale_tmp_dirs(export_dir: Path) -> int:
    """删掉导出目录里遗留的临时目录（上一次进程被 kill 留下的）。回删掉几个。

    只删**本模块的前缀**，且只删目录：用户自己在导出目录里放的东西一个不碰。
    """
    removed = 0
    try:
        entries = list(Path(export_dir).iterdir())
    except OSError:
        return 0
    live = set()
    with _LOCK:
        live = {str(j._tmp_dir) for j in _JOBS.values() if j._tmp_dir}
    for p in entries:
        if p.is_dir() and p.name.startswith(TMP_PREFIX) and str(p) not in live:
            shutil.rmtree(p, ignore_errors=True)
            removed += 1
    return removed


# -------------------------------- 生命周期 -----------------------------------


def prepare(
    spec: dict,
    export_dir: Path,
    *,
    allowed_formats: tuple[str, ...] = exportreq.FORMATS,
    project_id: str | None = None,
) -> ExportJob:
    """规范化 + 登记。**不碰磁盘、不出文件**。

    校验失败抛 `ExportRequestError`——请求不合法这件事必须在建作业之前说清楚，
    否则界面会拿到一个 job_id 然后立刻收到它失败了，用户看到的是"导出坏了"
    而不是"这个文件名不能用"。

    `allowed_formats` 原样交给 `exportreq.normalize()`：画布合成认两种，引擎
    直接序列化那条路多认一个 svg（见 `exportreq.ENGINE_FORMATS`）。
    """
    request = exportreq.normalize(spec, allowed_formats=allowed_formats)
    with _LOCK:
        _sweep()
        job = ExportJob(
            id=uuid.uuid4().hex[:16],
            request=request,
            export_dir=Path(export_dir),
            project_id=project_id,
        )
        if project_id:
            job.exec_trace = exectrace.begin(
                "export", task_ref=job.id, scope=exectrace.scope_for(project_id)
            )
        _JOBS[job.id] = job
    return job


def validate(job: ExportJob) -> dict:
    """这次导出**在真的开始之前**能看出来的问题。

    只回事实，不做决定：撞了哪几个名字、目录写不写得了、PPI 在这次格式组合下
    有没有意义。"错误要不要拦住导出"是 Spec 的规则说了算（ADR 0029/0030），
    不在这里现判。
    """
    req = job.request
    existing = [
        exportreq.output_name(req.filename, f)
        for f in req.formats
        if (job.export_dir / exportreq.output_name(req.filename, f)).exists()
    ]
    if req.include_script:
        script_name = f"{req.filename}{job.script_suffix or SCRIPT_SUFFIX}"
        if (job.export_dir / script_name).exists():
            existing.append(script_name)
    writable = True
    try:
        projectroot.mkdirs(job.export_dir)
        probe = job.export_dir / f"{TMP_PREFIX}probe"
        probe.write_bytes(b"")
        probe.unlink()
    except OSError:
        writable = False
    return {
        "conflicts": [] if req.legacy_naming else existing,
        "writable": writable,
        "ppi_applies": req.has_raster,
        "names": {f: exportreq.output_name(req.filename, f) for f in req.formats},
    }


def _drop_tmp(job: ExportJob) -> None:
    if job._tmp_dir is not None:
        shutil.rmtree(job._tmp_dir, ignore_errors=True)
        job._tmp_dir = None


#: 样式检查报告在命名与覆盖策略里的「格式」名。它不是一个输出格式，但**它
#: 是一个会被写到最终目录里的文件**——不把它当成计划中的产物，`ask` 会静默
#: 盖掉上一次的报告，`rename` 会给图编号却仍然覆盖报告（PR #214 评审）。
REPORT_KEY = "report"
REPORT_SUFFIX = "_style-check.json"
#: 修改后的脚本（ADR 0171）在 `outputs[]` 里的 `format`。不进 `exportreq.FORMATS`：它不是图片格式，
#: 不走分辨率 / 产物检查 / 文件名同源对。后缀只是让名字通常不同，真正挡住覆盖原脚本的是
#: `app._produce_edited_script` 的同一文件判据。
SCRIPT_KEY = "script"
SCRIPT_SUFFIX = "_edited.py"
R_SCRIPT_SUFFIX = "_edited.R"
#: 附属产物：名字不是 `<基名>.<格式>` 的那几样。
_SIDE_SUFFIX = {REPORT_KEY: REPORT_SUFFIX, SCRIPT_KEY: SCRIPT_SUFFIX}
LEGACY_REPORT_SUFFIX = "_proof.json"

#: 已经被某个在跑的作业**预定**的最终路径 → 作业 id。
#:
#: 只查磁盘不够：两个标签页同时导出同一个新文件名时，两边都能通过存在性检查
#: （那一刻磁盘上确实没有），渲染半分钟之后**后完成的那个静默盖掉先完成的**
#: ——而两边的用户都看到了"导出成功"。预留表把这个窗口关上：名字在决定的
#: 那一刻就被占住，第二个作业当场报 conflict（PR #214 评审）。
#:
#: 它只保**本进程**。别的进程/别的程序在渲染途中创建同名文件，我们仍然会
#: 覆盖它——那超出我们能许诺的范围，所以不假装能挡。
_RESERVED: dict[str, str] = {}


def _export_url(name: str) -> str:
    """产出的下载链接。**文件名要按 URL 路径段转义。**

    `check_filename()` 放行的名字里有一批对 URL 有特殊含义：`Fig#1` 拼出来的
    `/exports/Fig#1.pdf` 会被当成"路径 `/exports/Fig` + 锚点 `1.pdf`"，
    `Fig%20` 则会被解码成另一个路径——链接指向的不是刚写出去的那个文件
    （PR #214 第六轮评审）。

    `safe=""` 连 `/` 一起转义：名字里本来就不该有分隔符（`check_filename()`
    挡着），真出现时也不许它变成一层目录。
    """
    return "/exports/" + urllib.parse.quote(name, safe="")


def _plan_names(job: ExportJob) -> dict[str, str]:
    """这次作业会写出哪几个最终文件名。**覆盖策略只在这里落地。**

    在**渲染之前**一次决定完（含样式检查报告），理由有两个：先问再动手，
    别渲染半分钟再告诉用户"这个名字已经有了"；以及名字一旦决定就能立刻
    预留，把并发窗口关掉。
    """
    req = job.request
    side_suffix = (
        {**_SIDE_SUFFIX, SCRIPT_KEY: job.script_suffix} if job.script_suffix else _SIDE_SUFFIX
    )
    keys = (
        list(req.formats)
        + ([SCRIPT_KEY] if req.include_script else [])
        + ([REPORT_KEY] if req.include_report else [])
    )
    if req.legacy_naming:
        # 旧契约：`<stem>_<MMDD_HHMMSS>.<ext>`。时间戳让它天生撞不了车，
        # 所以老标签页与 CI 脚本从来不需要覆盖策略，行为一个字节不变。
        ts = time.strftime("%m%d_%H%M%S")
        base = f"{req.filename}_{ts}"
        # **判据落在真正要创建的那个名字上。** 新契约在 `normalize()` 里查过
        # `filename`，旧契约查不了：`legacy_stem()` 只把非法字符折成下划线，
        # 它管不了长度，而这里还要再接 12 个字符的时间戳——一个 115 字的
        # stem 到这一步变成 127 字，超过 `FILENAME_MAX`，而拷到 Windows 上
        # 这个文件根本创建不出来。查 `req.filename` 而不查 `base`，就是在量
        # 另一个东西（同一条纪律：判据的主语得是磁盘上那个名字）。
        bad = exportreq.check_filename(base)
        if bad is not None:
            raise exportreq.ExportRequestError(
                "bad_filename", f"文件名不合法（{bad}）", {"reason": bad}
            )
        return {
            k: (f"{base}{LEGACY_REPORT_SUFFIX}" if k == REPORT_KEY else f"{base}.{k}") for k in keys
        }

    batch: set[str] = set()

    def taken(name: str) -> bool:
        if name in batch:
            return True
        if str(job.export_dir / name) in _RESERVED:
            return True
        return (job.export_dir / name).exists()

    def plain(key: str) -> str:
        if key in side_suffix:
            return f"{req.filename}{side_suffix[key]}"
        return exportreq.output_name(req.filename, key)

    names: dict[str, str] = {}
    for key in keys:
        if req.overwrite == exportreq.OVERWRITE_RENAME:
            name = (
                _dedupe_side(req.filename, side_suffix[key], taken)
                if key in side_suffix
                else exportreq.dedupe_name(req.filename, key, taken)
            )
        else:
            name = plain(key)
        batch.add(name)
        names[key] = name
    return names


def _dedupe_side(base: str, suffix: str, taken) -> str:
    """附属产物（报告、修改后的脚本）的去重名。编号规则与 `exportreq.dedupe_name()` 逐字相同
    （`Fig 1 (2)_style-check.json`），只是后缀不是一个格式扩展名。"""
    first = f"{base}{suffix}"
    if not taken(first):
        return first
    n = 2
    while n <= 9999:
        candidate = f"{base} ({n}){suffix}"
        if not taken(candidate):
            return candidate
        n += 1
    raise exportreq.ExportRequestError("name_exhausted", "无法为报告找到可用的编号", {})


def _plan_and_claim(job: ExportJob, *, check: bool) -> tuple[dict[str, str], list[str], list[str]]:
    """**一次持锁**完成「取名」「撞没撞上」「占住」三件事。

    回 `(名字表, 撞上的名字, 已占住的键)`。

    三件事必须在同一把锁里，少一件都留着一个窗口：

    * 取名与预留分开 —— 两个 `rename` 作业会**各自选中同一个 `Fig.pdf`**
      （两边取名时它都还空着），先占住的那个赢，后一个被报成 `conflict`，
      而它请求的明明是"另存一份"（PR #214 第六轮评审）；
    * 检查与预留分开 —— A 查完发现没撞、还没占住，B 也查完发现没撞，
      两个作业都往下走了（第一轮评审）。

    `check=False`（`replace` / `rename` / 旧契约）时不报撞名，但**照样预留**：
    预留在这两条路上防的是另一件事——两个 `replace` 同时指向同一个路径，
    后完成的那个会盖掉先完成的，而两边的用户都看到了"导出成功"。
    """
    collisions: list[str] = []
    mine: list[str] = []
    with _LOCK:
        names = _plan_names(job)
        for name in names.values():
            path = job.export_dir / name
            reserved_by = _RESERVED.get(str(path))
            taken_by_other = reserved_by is not None and reserved_by != job.id
            if taken_by_other or (check and path.exists()):
                collisions.append(name)
        if collisions:
            return names, collisions, []
        for name in names.values():
            key = str(job.export_dir / name)
            _RESERVED[key] = job.id
            mine.append(key)
    return names, [], mine


def _release(keys: list[str], job_id: str) -> None:
    with _LOCK:
        for key in keys:
            if _RESERVED.get(key) == job_id:
                _RESERVED.pop(key, None)


def run(
    job: ExportJob,
    produce: Callable[[ExportJob, Path], list[Produced]],
    *,
    publish: Callable[[dict], None] | None = None,
    report: Callable[[ExportJob, list[Output]], bytes | None] | None = None,
    inspect: Callable[[ExportJob, list[Produced]], list[Produced]] | None = None,
    classify_error: Callable[[BaseException], tuple[str, dict] | None] | None = None,
    commit_guard: Callable[[], ContextManager] | None = None,
) -> dict:
    """执行一个作业。同步；`run_async` 是它的线程包装。

    `produce(job, tmp_dir)` 由调用方给（合成与渲染的知识留在 `app.py`，这个
    模块不认识 RenderCore、也不认识 worker）。它必须：把每个格式写进 `tmp_dir`
    里的一个文件，返回 `Produced` 列表；在每个可中断的点上调
    `job.check_cancelled()`。

    `report(job, outputs)` 生成样式检查报告的字节（可选）。**报告失败不牵连
    成图**——那是 §七 明写的：报告生成失败不应默认让图文件全部失败，但必须
    清楚说明部分失败。

    `inspect(job, produced)`（U08，ADR 0068）在 `produce` 之后、**提交点之前**跑：重新打开每个封口的临时
    文件量事实、按政策裁决，把不合格的 `Produced` 换成 `artifact_rejected`（带 manifest），合格的附上
    manifest。它拿到的是临时文件，发布只是 `os.replace`——发布后的字节就是它核过的字节。

    `classify_error(exc)`：作业里冒出的未分类异常先问它，回 `(code, params)` 就用那个稳定码代替
    `export_failed`（比如渲染后端此刻不可用 → `backend_unavailable`，Codex #539）；回 None 照旧。
    这个模块不认识渲染后端，判据由调用方给。

    `commit_guard()`：提交点之前进入、**一直持到最后一个文件发布完**的上下文（ADR 0106 §五：持改指表的
    项目锁、核对作业开始时的代次）。进入时抛出的异常照常走 `classify_error`，一个文件都不发布。
    这个模块不认识改指表，守卫由调用方给。
    """
    req = job.request
    job.status = STATUS_RUNNING
    job.started_at = time.time()
    job.total = len(req.formats) + (1 if req.include_report else 0) + int(req.include_script)
    job.step = 0
    job.phase = "preparing"
    job.trace.mark("prepare", formats=len(req.formats))
    _emit(job, publish)

    try:
        projectroot.mkdirs(job.export_dir)
    except projectroot.ProjectFolderMissing:
        return _fail(job, "project_folder_missing", {}, publish, recoverable=True)
    except OSError as exc:
        return _fail(job, "export_dir_unwritable", {"error": str(exc)}, publish, recoverable=True)

    # 名字**在渲染之前**一次决定完（含样式检查报告），并在**同一把锁里**预留。
    # `ask` 撞名就什么都不做地回来——先问再动手，别渲染半分钟再告诉用户
    # "这个名字已经有了"。
    try:
        names, conflicts, reserved = _plan_and_claim(
            job, check=req.overwrite == exportreq.OVERWRITE_ASK and not req.legacy_naming
        )
    except exportreq.ExportRequestError as exc:
        return _fail(job, exc.code, exc.params, publish, recoverable=True)
    job.script_name = names.get(SCRIPT_KEY)
    if conflicts:
        job.conflicts = conflicts
        job.finished_at = time.time()
        job.phase = STATUS_CONFLICT
        job.status = STATUS_CONFLICT  # 终局 status 最后写（理由见下面 finally 前的注释）
        _emit(job, publish)
        return job.to_payload()

    tmp_dir = job.export_dir / f"{TMP_PREFIX}{job.id}"
    # **先登记再创建。** 反过来的话，`mkdir()` 成功与赋值之间那一瞬里，
    # 另一次导出的 `sweep_stale_tmp_dirs()` 会在磁盘上看见这个目录、在存活集合
    # 里找不到它，于是把它当成上一次进程留下的垃圾删掉——而本作业正要往里写
    # （PR #214 第六轮评审）。创建失败再摘掉。
    job._tmp_dir = tmp_dir
    try:
        projectroot.check(tmp_dir)
        tmp_dir.mkdir(parents=True, exist_ok=False)
    except OSError as exc:
        job._tmp_dir = None
        _release(reserved, job.id)
        return _fail(job, "tmp_dir_failed", {"error": str(exc)}, publish, recoverable=True)

    # 终局 status **先算进局部变量、最后才写到作业上**。`/api/export/state` 在另一
    # 线程里读 `to_payload()`，它看到的是一份快照：`status` 已经是 `done` 而
    # `finished_at` 还是 0，`elapsed_ms` 就是 None——原来 status 在 `try` 末尾写、
    # `finished_at` 在 `finally` 里删完临时目录、放掉预留之后才写，Windows 上删
    # 目录慢到 20ms 的轮询都踩得中（issue #381）。判据的主语是**读者看到的快照**，
    # 不是写者的顺序：终局字段（`finished_at` / `phase` / `error_*`）必须在终局
    # `status` 之前可见。`to_payload()` 的三元本来就对，只要写者顺序对读者就一致。
    # 初值是此刻的 `running`：只有 BaseException 逃出 try 时才会原样写回，与改动前一样。
    terminal = job.status
    guard = contextlib.ExitStack()
    try:
        job.phase = "rendering"
        # 渲染从「拿源」开始（旧路解析面板原件 / 现画，候选路冻结源）；候选路自己再记 compile / compose / raster
        job.trace.mark("source")
        _emit(job, publish)
        produced = produce(job, tmp_dir)
        job.check_cancelled()
        if inspect is not None:
            job.phase = "inspecting"
            job.trace.mark("inspect")
            _emit(job, publish)
            produced = inspect(job, produced)
            job.check_cancelled()
            rejected = [p.format for p in produced if p.error_code == "artifact_rejected"]
            if rejected:
                job.trace.fail("inspect", "artifact_rejected", formats=",".join(rejected))

        if commit_guard is not None:
            guard.enter_context(commit_guard())
        # 落盘之前**最后一次**问取消，并在**同一把锁里**置提交点：
        # 分开做的话，两者之间那一瞬进来的 `cancel()` 会拿到一个 True，
        # 而作业已经越过检查点、照常跑完
        with job._commit_lock:
            job.check_cancelled()
            job._committed = True
        job.phase = "writing"
        job.trace.mark("publish")
        _emit(job, publish)
        outputs: list[Output] = []
        for p in produced:
            if p.error_code is not None or p.tmp_path is None:
                outputs.append(
                    Output(
                        format=p.format,
                        status=STATUS_FAILED,
                        error_code=p.error_code or "no_output",
                        error_params=p.error_params,
                        manifest=p.manifest,
                    )
                )
                continue
            name = names[p.format]
            dest = job.export_dir / name
            replaced = dest.exists()
            try:
                size = p.tmp_path.stat().st_size
                atomicio.publish_file(p.tmp_path, dest)
            except (OSError, atomicio.AtomicWriteError) as exc:
                code = getattr(exc, "code", "publish_failed")
                outputs.append(
                    Output(
                        format=p.format,
                        status=STATUS_FAILED,
                        error_code=code,
                        error_params={"error": str(exc)},
                    )
                )
                continue
            outputs.append(
                Output(
                    format=p.format,
                    name=name,
                    url=_export_url(name),
                    bytes=size,
                    width_px=p.width_px,
                    height_px=p.height_px,
                    width_mm=p.width_mm,
                    height_mm=p.height_mm,
                    vector=p.vector,
                    status=STATUS_DONE,
                    replaced=replaced,
                    manifest=p.manifest,
                    script_report=p.script_report,
                    background=p.background,
                    color_space=p.color_space,
                )
            )
            job.step += 1
            _emit(job, publish)

        job.outputs = outputs
        guard.close()
        # 图的失败在进报告那一步**之前**记：不然轨迹的当前步已是 `report`，图没落盘会被记成
        # 报告坏了（Codex #1103 P2）。生产者早先记过的不盖掉（`failed_phase` 只认第一次）
        failed_outputs = [o for o in outputs if o.status != STATUS_DONE]
        if failed_outputs and job.trace.failed_phase is None:
            job.trace.fail(_last_phase(job), failed_outputs[0].error_code or "partial")

        if req.include_report:
            job.phase = "report"
            job.trace.mark("report")
            _emit(job, publish)
            if report is None:
                # 请求要了报告，却没有可写的内容（客户端漏发 / 载荷不合形状）。
                # **静默跳过是最坏的处置**：作业报 `done`、产出清单里没有报告、
                # 进度还差一格永远补不上——请求方以为拿到了留档
                # （PR #214 第四轮评审）
                job.report = Output(
                    format=REPORT_KEY,
                    status=STATUS_FAILED,
                    error_code="report_missing_payload",
                    error_params={},
                )
            else:
                job.report = _write_report(job, outputs, report, tmp_dir, names[REPORT_KEY])
            job.step += 1

        ok = [o for o in outputs if o.status == STATUS_DONE]
        if ok and (job.report is None or job.report.status != STATUS_DONE):
            _drop_stale_report(job, names)
        if not ok:
            terminal = STATUS_FAILED
            job.error_code = outputs[0].error_code if outputs else "no_output"
            job.error_params = outputs[0].error_params if outputs else {}
            if job.trace.failed_phase is None:  # 生产者已经记过坏在哪一步的，不再补一条
                job.trace.fail(_last_phase(job), job.error_code)
        elif len(ok) < len(outputs) or (
            job.report is not None and job.report.status != STATUS_DONE
        ):
            terminal = STATUS_PARTIAL
            failed = [o for o in outputs if o.status != STATUS_DONE]
            if failed and job.trace.failed_phase is None:
                job.trace.fail(_last_phase(job), failed[0].error_code or "partial")
            elif job.trace.failed_phase is None and job.report is not None:
                # 图全好、只有报告坏了（写不出 / 没有载荷）：坏在哪一步也要说——不然轨迹末尾是
                # `report ok`、`failed_phase=null`，而作业明明是 partial（Codex #498 P2）
                job.trace.fail("report", job.report.error_code or "report_failed")
        else:
            terminal = STATUS_DONE
    except Cancelled:
        terminal = STATUS_CANCELLED
        job.outputs = []
        job.report = None
        job.trace.cancel(_last_phase(job))
    except ExportRequestError as exc:
        terminal = STATUS_FAILED
        job.error_code = exc.code
        job.error_params = exc.params
        job.trace.fail(_last_phase(job), exc.code)
    except Exception as exc:  # noqa: BLE001 —— 作业失败不能把 HTTP 线程带走
        terminal = STATUS_FAILED
        classified = None
        if classify_error is not None:
            try:
                classified = classify_error(exc)
            except Exception:  # noqa: BLE001 —— 分类器自己出错不许盖住原来的失败
                classified = None
        code, params = classified or ("export_failed", {"error": str(exc)[:400]})
        if classified is None:
            # 兜底码不说原因：原文只在作业载荷里、任务诊断又只留 code，不记一笔就没有任何地方能定因
            # （一份反馈包：原图导出连失败三次，包里只剩 `export_failed`）
            LOG.warning("导出作业未分类失败（%s 阶段）", _last_phase(job), exc_info=exc)
        job.error_code = code
        job.error_params = params
        job.trace.fail(_last_phase(job), code)
    finally:
        guard.close()
        _drop_tmp(job)
        _release(reserved, job.id)
        # 顺序是判据的一部分：`finished_at` → `phase` → `status`，最后才广播
        job.finished_at = time.time()
        job.phase = terminal
        job.status = terminal
        _emit(job, publish)
    return job.to_payload()


def _last_phase(job: ExportJob) -> str:
    """轨迹上最后记的那一步（坏在哪一步）；一步都没记时是 `prepare`。"""
    return job.trace.current_phase or "prepare"


def _drop_stale_report(job: ExportJob, names: dict[str, str]) -> None:
    """覆盖导出了同名的图、而本次没有写出同名报告：删掉上一次留下的那份（QA-WIN-19）。

    旧报告记的是旧图的字节数和时间，紧挨着新图会被当成本次的检查证明。
    **只动三种都成立的文件**：本次 `replace` 覆盖（`rename` 的新名不属于旧图，旧图也没动；
    旧契约带时间戳，撞不了车）、名字恰是 `<filename>_style-check.json`、内容 `kind` 是
    `tavotto-proof`。读不出来、kind 不对的一律不碰——那不是我们写的。
    """
    req = job.request
    if req.legacy_naming or req.overwrite != exportreq.OVERWRITE_REPLACE:
        return
    path = job.export_dir / f"{req.filename}{REPORT_SUFFIX}"
    with _LOCK:
        if str(path) in _RESERVED:  # 另一个在跑的作业正要写它
            return
        try:
            if not path.is_file():
                return
            with path.open("rb") as fh:
                head = json.loads(fh.read(1 << 20).decode("utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(head, dict) or head.get("kind") != brand.PROOF_KIND:
            return
        try:
            path.unlink()
        except OSError:
            pass


def _write_report(
    job: ExportJob,
    outputs: list[Output],
    report: Callable[[ExportJob, list[Output]], bytes | None],
    tmp_dir: Path,
    planned_name: str,
) -> Output | None:
    """样式检查报告。**它自己的失败只算它自己的**。

    名字由 `_plan_names()` 给——报告是一个会被写到最终目录里的文件，
    覆盖策略对它同样成立。自己在这里拼名字的话，`ask` 会静默盖掉上一次的
    报告，`rename` 会给图编号却仍然覆盖报告（PR #214 评审）。
    """
    try:
        data = report(job, outputs)
    except Exception as exc:  # noqa: BLE001
        return Output(
            format=REPORT_KEY,
            status=STATUS_FAILED,
            error_code="report_failed",
            error_params={"error": str(exc)[:200]},
        )
    if data is None:
        return None
    name = planned_name
    tmp = tmp_dir / "report.json"
    try:
        tmp.write_bytes(data)
        atomicio.publish_file(tmp, job.export_dir / name)
    except (OSError, atomicio.AtomicWriteError) as exc:
        return Output(
            format=REPORT_KEY,
            status=STATUS_FAILED,
            error_code=getattr(exc, "code", "report_write_failed"),
            error_params={"error": str(exc)[:200]},
        )
    return Output(
        format=REPORT_KEY,
        name=name,
        url=_export_url(name),
        bytes=len(data),
        status=STATUS_DONE,
    )


def _fail(
    job: ExportJob,
    code: str,
    params: dict,
    publish: Callable[[dict], None] | None,
    *,
    recoverable: bool,
) -> dict:
    # 同 run() 的 finally：错误与时间先落、终局 status 最后写，读者看不到半份
    job.error_code = code
    job.error_params = params
    job.error_recoverable = recoverable
    job.trace.fail(_last_phase(job), code)
    job.finished_at = time.time()
    job.phase = STATUS_FAILED
    job.status = STATUS_FAILED
    _emit(job, publish)
    return job.to_payload()


def _emit(job: ExportJob, publish: Callable[[dict], None] | None) -> None:
    if job.status in _TERMINAL_STATUSES:
        _record_terminal(job)
        _notify_terminal(job)
    if publish is None:
        return
    try:
        publish(job.to_payload())
    except Exception:  # noqa: BLE001 —— 推送失败不影响导出本身
        pass


def _notify_terminal(job: ExportJob) -> None:
    """终局回调，每个作业最多一次；回调的失败不许影响导出本身。"""
    if job._terminal_notified or job.on_terminal is None:
        return
    job._terminal_notified = True
    try:
        job.on_terminal(job)
    except Exception:  # noqa: BLE001 —— 遥测不是导出的一部分
        pass


exectrace.register_vocabulary(
    "outcome", (STATUS_DONE, STATUS_PARTIAL, STATUS_FAILED, STATUS_CANCELLED, STATUS_CONFLICT)
)
#: 导出终局 → 根 Trace。`partial` = 有一部分产物没出来，记失败（第一处失败仍由阶段轨迹点名）
_EXPORT_TRACE_END = {
    STATUS_DONE: "ok",
    STATUS_PARTIAL: "failed",
    STATUS_FAILED: "failed",
    STATUS_CANCELLED: "cancelled",
    STATUS_CONFLICT: "ok",  # 撞名等用户裁决：不是失败，结局记在 outcome 上
}


def _trace_terminal(job: ExportJob) -> None:
    try:
        xt = job.exec_trace
        status = _EXPORT_TRACE_END.get(job.status, "unknown")
        code = None
        if status == "failed":
            code = job.error_code or ("partial" if job.status == STATUS_PARTIAL else job.status)
        exectrace.observe_stage_trace(xt, job.trace.to_payload(), legacy_t0=job.trace._t0)
        xt.finish(status, error_code=code, attributes={"outcome": job.status})
    except Exception:  # noqa: BLE001 —— 观察不是导出的一部分
        pass


def _record_terminal(job: ExportJob) -> None:
    """终局那一刻冻结一份诊断快照（T04）。每个终局路径都经 `_emit`，终局字段先于 `status` 已写完。
    记录失败不许影响导出本身。"""
    if job._diag_recorded or not job.project_id:
        return
    job._diag_recorded = True
    _trace_terminal(job)
    try:
        subject = {("doc", job.request.document_id)} if job.request.document_id else set()
        if job.request.original and job.request.original.figure_id:
            subject.add(("fig", job.request.original.figure_id))
        taskdiag.STORE.record(
            job.project_id,
            taskdiag.KIND_EXPORT,
            job.id,
            diagnostic_projection(job),
            outcome=job.status,
            failed=job.status in (STATUS_FAILED, STATUS_PARTIAL),
            subject=subject,
        )
    except Exception:  # noqa: BLE001 —— 诊断登记不是导出的一部分
        pass


def diagnostic_projection(job: ExportJob) -> dict:
    """失败那一次的**白名单**投影（T04）。逐字段挑，不读 `to_payload()`：

    不进来的：文件名、导出目录、`error.params` / `Output.error_params`（里面有异常文字）、警告文字、冲突的名字、
    manifest 的文字与字体名、`figure_id` / `document_id`（只用来在登记表里私下连重试关系）。"""
    req = job.request
    outputs = []
    for o in [*job.outputs, *([job.report] if job.report is not None else [])]:
        outputs.append(
            {
                "format": taskdiag.closed(
                    o.format, (*exportreq.ENGINE_FORMATS, SCRIPT_KEY, REPORT_KEY)
                ),
                "status": taskdiag.closed(o.status, STATUSES),
                "error_code": taskdiag.code(o.error_code),
                "vector": taskdiag.flag(o.vector),
                "replaced": taskdiag.flag(o.replaced),
                "bytes": taskdiag.count(o.bytes),
                "px": [taskdiag.count(o.width_px), taskdiag.count(o.height_px)]
                if o.width_px and o.height_px
                else None,
                "mm": [taskdiag.number(o.width_mm), taskdiag.number(o.height_mm)]
                if o.width_mm and o.height_mm
                else None,
                "inspection_verdict": taskdiag.code((o.manifest or {}).get("verdict"))
                if isinstance(o.manifest, dict)
                else None,
            }
        )
    elapsed = (
        round((job.finished_at - job.started_at) * 1000)
        if job.started_at and job.finished_at
        else None
    )
    return taskdiag.clean(
        {
            "snapshot_version": taskdiag.SNAPSHOT_VERSION,
            "kind": taskdiag.KIND_EXPORT,
            "attempt_id": taskdiag.ident(job.id),
            "outcome": taskdiag.closed(job.status, STATUSES),
            "target": {"category": taskdiag.closed(req.scope, exportreq.SCOPES)},
            "request": {
                "scope": taskdiag.closed(req.scope, exportreq.SCOPES),
                "formats": [
                    f
                    for f in (taskdiag.closed(x, exportreq.ENGINE_FORMATS) for x in req.formats)
                    if f
                ],
                "ppi": taskdiag.count(req.ppi),
                "background": taskdiag.closed(req.background, exportreq.BACKGROUNDS),
                "overwrite": taskdiag.closed(req.overwrite, exportreq.OVERWRITE_POLICIES),
                "validation_policy": taskdiag.closed(
                    req.validation_policy, exportreq.VALIDATION_POLICIES
                ),
                "include_report": taskdiag.flag(req.include_report),
                "legacy_naming": taskdiag.flag(req.legacy_naming),
                "acknowledged_count": len(req.acknowledged),
                "inspection_mode": taskdiag.closed(
                    req.inspection.mode, exportreq.INSPECTION_POLICIES
                ),
                # 不带 `document_revision`：它是整份画布载荷的无密钥 FNV，短标题 / 标识符能被离线猜出来比对
                # （Codex 评 #910 补审 P2）；重试关系靠登记表里私下连的 document_id，不需要它出门
            },
            "stages": taskdiag.stages(job.trace.to_payload(), tracemod.PHASES),
            "progress": {
                "phase": taskdiag.ident(job.phase),
                "step": taskdiag.count(job.step),
                "total": taskdiag.count(job.total),
            },
            "outputs": outputs,
            "warnings_count": len(job.warnings),
            "conflicts_count": len(job.conflicts),
            "error": (
                {
                    "code": taskdiag.code(job.error_code),
                    "recoverable": taskdiag.flag(job.error_recoverable),
                }
                if job.error_code
                else None
            ),
            "cancel_requested": job.cancelled,
            "timing": {
                "started_at": taskdiag.number(job.started_at or None),
                "finished_at": taskdiag.number(job.finished_at or None),
                "elapsed_ms": elapsed,
            },
        }
    )


def run_async(
    job: ExportJob,
    produce: Callable[[ExportJob, Path], list[Produced]],
    *,
    publish: Callable[[dict], None] | None = None,
    report: Callable[[ExportJob, list[Output]], bytes | None] | None = None,
    inspect: Callable[[ExportJob, list[Produced]], list[Produced]] | None = None,
    classify_error: Callable[[BaseException], tuple[str, dict] | None] | None = None,
    commit_guard: Callable[[], ContextManager] | None = None,
) -> None:
    """在后台线程里跑。**关掉对话框不取消它**——那是 §九 明写的行为。"""
    t = threading.Thread(
        target=run,
        args=(job, produce),
        kwargs={
            "publish": publish,
            "report": report,
            "inspect": inspect,
            "classify_error": classify_error,
            "commit_guard": commit_guard,
        },
        name=f"export-{job.id}",
        daemon=True,
    )
    t.start()


def reset_for_tests() -> None:
    with _LOCK:
        _JOBS.clear()


def snapshot() -> dict[str, Any]:
    """诊断用：现在有几个作业、各是什么状态。"""
    with _LOCK:
        return {
            "count": len(_JOBS),
            "by_status": {
                s: sum(1 for j in _JOBS.values() if j.status == s)
                for s in {j.status for j in _JOBS.values()}
            },
        }
