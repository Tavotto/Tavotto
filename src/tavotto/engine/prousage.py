"""不走 `/api/pro/…/plan` 的三项 Pro 功能的 `pro_feature_result` 出口（CONSENT_VERSION 9）：批注重改、机理图、外部审阅加量。

一键排版与投稿核对是同步路由，由 `app._pro_recorded` 在视图边界记；这三项的终点在后台线程或 MCP 进程里，没有响应可读，各自在**唯一的终点**调 `note`：

* `change_plan_revise`：`changeplan.finish`（任务落定）经 `Task.on_finish` 回调；只有批注重改路由登记这个回调（「继续完成」不是付费功能，不登记）。
  被替代的一代不记，由接手的那一代记；放弃（`cancelled`）不记。
* `mechanism_diagram`：含付费条目（`glyph` / `graph`）的方案算成——桌面在矢量编辑线程落定时，MCP 与内置改图助手的排版工具在 `vectoredit.commit` 写盘之后。**只记成功**：
  没算成的那次说不清用户要的是不是机理图。图元撤掉（2026-12-22）后这两种条目一律拒收；2026-12-24 起同一个词记
  「从零画整张图」：桌面含 `draw_svg` 的方案算成（`app`），宿主插件写入成功（`drawhost.commit`）。
* `review_share`：**带着 Pro 加量凭证**新建审阅链接的会话落定（`reviewshare._run`）。没带凭证 = 免费额度，不记；更新已有链接、取消不记。

没同意 / 同意的是旧版本 / 硬开关 / 引导舞台副本：什么都不算、不发。不抛、不阻塞；词表与属性在 `protelemetry`。
"""

from __future__ import annotations

import logging
import time
from typing import Callable

from . import onboardingstage, protelemetry, telemetry

LOG = logging.getLogger(__name__)


def note(feature: str, *, ok: bool, figures: int = 0, seconds: float = 0.0, project="") -> None:
    """一次运行落定：发一条。`project` = 项目目录（认引导副本用；没有项目给空串）。"""
    try:
        if not telemetry.enabled():
            return
        if project and onboardingstage.is_stage_path(str(project)):
            return
        telemetry.capture(
            protelemetry.EVENT,
            protelemetry.properties(
                feature=feature,
                outcome="done" if ok else "failed",
                reason="none" if ok else "other",
                figures=figures,
                seconds=seconds,
            ),
        )
    except Exception:  # noqa: BLE001 - 统计绝不影响功能本身
        LOG.debug("pro_feature_result (%s) failed", feature, exc_info=True)


def task_recorder(feature: str, project) -> Callable[[object], None]:
    """给 `changeplan.Task.on_finish` 用的回调：任务落定时按它的 `code` 记一条，耗时从登记这一刻算起。"""
    t0 = time.monotonic()

    def record(task) -> None:
        note(
            feature,
            ok=not getattr(task, "code", ""),
            figures=1,
            seconds=time.monotonic() - t0,
            project=project,
        )

    return record


def has_paid_mechanism(ops: object, kinds: tuple[str, ...]) -> bool:
    """这批操作里有没有 `add` 付费的机理图条目。只读 `op` / `items[].kind`，不碰内容。"""
    for op in ops if isinstance(ops, list) else []:
        items = op.get("items") if isinstance(op, dict) and op.get("op") == "add" else None
        for it in items if isinstance(items, list) else []:
            if isinstance(it, dict) and it.get("kind") in kinds:
                return True
    return False
