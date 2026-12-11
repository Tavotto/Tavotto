"""高级功能运行结果的一条匿名统计 `pro_feature_result`（CONSENT_VERSION 6）：词表、属性与路由装饰器。

出处只有一个：`/api/pro/` 下「算方案」那几条路由的**视图边界**（`recorded` 装饰器）——一次运行走到终点（成功，或带稳定码失败）发一条。
装饰器只读响应里的 `ok` 与 `code` 两个字段，不碰 `error` / `refs` / 方案内容；不在 return 语句上逐个埋点，
所以路由以后多出新的出口（如 #2771 在面板循环里加的那条 `render_failed`）也自动覆盖，且与改这些 return 的 PR 没有文本冲突。

**不算一次运行、不记**：没授权（`not_licensed`，路由门或引擎抛的都一样）、请求形状被 4xx 拒绝（还没开始跑）、`HTTPException`。
没同意 / 同意的是旧版本 / 硬开关 / 引导舞台副本：**连属性都不算**（先问 `telemetry.enabled()`）；记录出任何错一律吞掉，响应原样返回，不阻塞。

出去的只有闭集枚举、布尔与有界整数（白名单没有 dict / list）：
* `feature`：`quick_layout_multi` / `quick_layout_figure`（一键排版：多图 / 单张图内）/ `submission_check`（投稿核对）；
* `outcome`：`done` / `failed`；`reason`：已有失败码的闭集，闭集外一律 `other`，**绝不是原文**；
* `figures`：这次涉及的图数（有界）；`elapsed_bucket`：耗时分档；
* `unmet_*`：只在一键排版 `not_converged` 时，哪几类指标没达标（布尔）。

**绝不包含**：文件名、路径、图内文字、数据、会话 / 面板 id、报错原文、包名。
本模块**不在顶层 import `telemetry`**（`telemetry.py` 从这里取词表拼 `EVENTS`，反过来会成环）：发送时才惰性 import。
"""

from __future__ import annotations

import functools
import logging
import time

LOG = logging.getLogger(__name__)

EVENT = "pro_feature_result"

FEATURES = ("quick_layout_multi", "quick_layout_figure", "submission_check")
OUTCOMES = ("done", "failed")

#: 失败原因码闭集（`none` = 没有失败；`other` = 闭集外）。来源（`tests/test_protelemetry.py` 用 AST 对着源码逐一核对）：
#: `QuickLayoutError` / `SubmissionCheckError` 的稳定码、求解器回的 `page_too_small` / `figure_obstacle`、路由自己回的 `render_failed` / `journal_unknown`。
#: `not_licensed` **不在**其中：没授权不是一次运行。
REASONS = (
    "none",
    "other",
    "figure_obstacle",
    "invalid_plan",
    "journal_unknown",
    "not_converged",
    "page_too_small",
    "pro_outdated",
    "render_failed",
    "too_few",
    "unavailable",
)
NOT_A_RUN = "not_licensed"

#: 一键排版 `not_converged` 时没达标的指标类（引擎 `metric` 字面量折成这七类；折法见 `METRIC_FOLD`）
METRIC_CLASSES = ("edge", "page_edge", "gap", "overlap", "label_overlap", "align", "scale")
METRIC_FOLD = {
    "edge": "edge",
    "page_edge": "page_edge",
    "gap": "gap",
    "overlap": "overlap",
    "label_overlap": "label_overlap",
    "scale": "scale",
    "align_left": "align",
    "align_top": "align",
    "align_bottom": "align",
}
#: 引擎里确有、但不在上面七类里的指标（图内排版的专有项）：只点亮 `unmet_other`，不单列
METRIC_OTHER = ("width", "obstacle", "inset_edge", "inset_overlap", "label_offset")
UNMET_PROPS = tuple(f"unmet_{c}" for c in (*METRIC_CLASSES, "other"))

ELAPSED_BUCKETS = ("lt_1s", "1_5s", "5_30s", "30_120s", "gt_120s")
FIGURES_MAX = 100


def elapsed_bucket(seconds: float) -> str:
    if not isinstance(seconds, (int, float)) or isinstance(seconds, bool) or seconds < 1:
        return "lt_1s"
    if seconds < 5:
        return "1_5s"
    if seconds < 30:
        return "5_30s"
    if seconds < 120:
        return "30_120s"
    return "gt_120s"


def _pick(value, allowed: tuple[str, ...], fallback: str) -> str:
    return value if isinstance(value, str) and value in allowed else fallback


def _clamp(n, maximum: int) -> int:
    if isinstance(n, bool) or not isinstance(n, int):
        return 0
    return max(0, min(n, maximum))


def unmet_flags(code: str, text) -> dict[str, bool]:
    """`not_converged` 的异常文字（`"not_converged: edge,gap"`）→ 各类指标是否没达标。

    异常文字当**不可信**处理：只在码是 `not_converged` 时才读；按逗号拆开后逐项对着闭表（`METRIC_FOLD` / `METRIC_OTHER`）查，
    查不到的项丢掉，出去的只有布尔。"""
    flags = {p: False for p in UNMET_PROPS}
    if code != "not_converged" or not isinstance(text, str):
        return flags
    detail = text.partition(": ")[2]
    for token in detail.split(","):
        token = token.strip()
        if token in METRIC_FOLD:
            flags[f"unmet_{METRIC_FOLD[token]}"] = True
        elif token in METRIC_OTHER:
            flags["unmet_other"] = True
    return flags


def properties(
    *,
    feature: str,
    outcome: str,
    reason: str = "none",
    figures: int = 0,
    seconds: float = 0.0,
    error_text=None,
) -> dict:
    """事件属性。入参里的每个值都先对着闭集过一遍（词表外 → `other` / 0 / False），所以不论调用方传进什么，出去的只有枚举、布尔与有界整数。"""
    outcome = _pick(outcome, OUTCOMES, "failed")
    code = _pick(reason, REASONS, "other") if outcome == "failed" else "none"
    if code == "none" and outcome == "failed":
        code = "other"
    return {
        "feature": _pick(feature, FEATURES, "quick_layout_multi"),
        "outcome": outcome,
        "reason": code,
        "figures": _clamp(figures, FIGURES_MAX),
        "elapsed_bucket": elapsed_bucket(seconds),
        **unmet_flags(code, error_text),
    }


# --------------------------------------------------------------------------- 路由装饰器
class _Run:
    """一次运行的内存记录（只活在这次请求里，不出内存）。"""

    __slots__ = ("kind", "t0", "feature", "figures", "error_text")

    def __init__(self, kind: str) -> None:
        self.kind = kind
        self.t0 = time.monotonic()
        self.feature: str | None = None
        self.figures: int | None = None
        self.error_text: str | None = None


def _current() -> "_Run | None":
    try:
        from flask import g, has_request_context

        return getattr(g, "pro_run", None) if has_request_context() else None
    except Exception:  # noqa: BLE001
        return None


def note(*, feature: str, figures: int) -> None:
    """路由在知道「实际走哪条路 / 排几张图」之后补记一次（如一键排版：有的图是 native 只当固定盒子，不算排的图）。不抛。"""
    try:
        run = _current()
        if run is not None:
            run.feature, run.figures = feature, figures
    except Exception:  # noqa: BLE001
        pass


def note_error(exc: BaseException) -> None:
    """路由抓到引擎的方案异常时交一下它的文字，只供 `unmet_flags` 对着闭表读（`not_converged` 的指标清单）。不抛。"""
    try:
        run = _current()
        if run is not None:
            run.error_text = str(exc)
    except Exception:  # noqa: BLE001
        pass


def _shape_from_request(kind: str) -> tuple[str, int]:
    """路由没补记时，从请求体估 (feature, figures)：一键排版 1 张 = 图内、否则多图；投稿核对 = 各画布的面板数之和。"""
    from flask import request

    body = request.get_json(force=True, silent=True)
    body = body if isinstance(body, dict) else {}
    if kind == "submission_check":
        total = 0
        for c in body.get("canvases") if isinstance(body.get("canvases"), list) else []:
            panels = c.get("panels") if isinstance(c, dict) else None
            total += len(panels) if isinstance(panels, list) else 0
        return "submission_check", total
    panels = body.get("panels") if isinstance(body.get("panels"), list) else []
    return ("quick_layout_figure" if len(panels) == 1 else "quick_layout_multi"), len(panels)


def _verdict(rv) -> tuple[str, str] | None:
    """视图返回值 → (outcome, reason)；不算一次运行 = None。只读 `ok` / `code`。"""
    resp, status = (rv[0], rv[1]) if isinstance(rv, tuple) and len(rv) >= 2 else (rv, None)
    if isinstance(status, int) and status >= 400:
        return None
    code = getattr(resp, "status_code", 200)
    if isinstance(code, int) and code >= 400:
        return None
    get_json = getattr(resp, "get_json", None)
    data = get_json(silent=True) if callable(get_json) else None
    if not isinstance(data, dict):
        return None
    if data.get("ok") is True:
        return "done", "none"
    if data.get("ok") is False:
        reason = data.get("code")
        if reason == NOT_A_RUN:
            return None
        return "failed", reason if isinstance(reason, str) else "other"
    return None


def _emit(run: "_Run | None", outcome: str, reason: str, project_of) -> None:
    from . import onboardingstage, telemetry

    if run is None or not telemetry.enabled():  # 没同意连属性都不算
        return
    try:
        project = project_of() if project_of is not None else None
    except Exception:  # noqa: BLE001 - 认不出是哪个项目：宁可不记
        return
    if project is not None and onboardingstage.is_stage_path(str(project)):
        return
    feature, figures = run.feature, run.figures
    if feature is None or figures is None:
        feature, figures = _shape_from_request(run.kind)
    telemetry.capture(
        EVENT,
        properties(
            feature=feature,
            outcome=outcome,
            reason=reason,
            figures=figures,
            seconds=time.monotonic() - run.t0,
            error_text=run.error_text,
        ),
    )


def recorded(kind: str, project_of=None):
    """装饰 `/api/pro/…/plan` 视图：返回后按响应记一条结果；抛出（非 HTTPException）记 `failed` / `other` 后原样再抛。
    `kind` = `quick_layout` / `submission_check`；`project_of` 给出此刻的项目路径（用来排除引导舞台副本）。"""

    def decorate(view):
        @functools.wraps(view)
        def wrapper(*args, **kwargs):
            run = None
            try:
                from flask import g

                run = _Run(kind)
                g.pro_run = run
            except Exception:  # noqa: BLE001
                run = None
            try:
                rv = view(*args, **kwargs)
            except Exception as exc:
                try:
                    from werkzeug.exceptions import HTTPException

                    if not isinstance(exc, HTTPException):
                        _emit(run, "failed", "other", project_of)
                except Exception:  # noqa: BLE001
                    LOG.debug("pro_feature_result (exception) failed", exc_info=True)
                raise
            try:
                verdict = _verdict(rv) if run is not None else None
                if verdict is not None:
                    _emit(run, verdict[0], verdict[1], project_of)
            except Exception:  # noqa: BLE001 - 统计绝不影响运行的结果
                LOG.debug("pro_feature_result failed", exc_info=True)
            return rv

        return wrapper

    return decorate
