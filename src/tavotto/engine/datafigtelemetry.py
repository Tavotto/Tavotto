"""「从数据到图」结果的一条匿名统计 `data_figure_result`（ADR 0231 三期，CONSENT_VERSION 6）：词表与属性，**不发送**。

只经 `telemetry.capture`（同意三档 + 同意书版本 + 白名单校验都在那边；发送在 `datafigsettle`）。本模块不 import `telemetry`
（`telemetry.py` 从这里取闭集词表拼 `EVENTS["data_figure_result"]`，反过来会成环），也不 import `ai_data_prepare_session`
（它经 `fixsession` 引到 `telemetry`）：整理会话的原因码在这里逐条写出，`tests/test_datafigtelemetry.py` 与源常量对拍。

出去的只有闭集枚举、布尔与有界整数（白名单没有 dict / list）：
* `outcome`：A 采用提交的结局 `drawn` / `mismatch` / `not_drawn`、B 整理会话 `prepare_failed` / `prepare_cancelled`、C 这张表画不出 `nothing`；
* `data_check`：数据核对结论（`ai_data_task.data_verdict`；B 与没落盘的 = `none`）；
* `reason`：失败码，闭集 = 内部各处稳定码（`REASONS`），闭集外一律 `other`；
* `source` / `file_kind` / `size_bucket` / `rows_bucket` / `cols_bucket`：数据从哪来、文件类型类别与分档（词表直接用 `datafigfeedback` 的，**不是**后缀原文）；
* `family` / `mark`：配方的图类与主图元；
* `candidates` / `chosen_rank` / `merged` / `large` / `rounds`：备选个数、所选序号、是否合画 / 大表、整理会话用了几轮。

**绝不包含**：文件名、路径、工作表名、列名、单元格内容、用户的话、AI 的话、脚本、报错原文、会话 id、提示词、模型名、哈希。
属性值只从上面的闭集里取，取不到就落 `other` / `none`——`properties` 的入参里即使混进文字，也没有一条路走得到输出。
"""

from __future__ import annotations

from . import ai_data_recipe as recipe, datafigfeedback as feedback

OUTCOMES = ("drawn", "mismatch", "not_drawn", "prepare_failed", "prepare_cancelled", "nothing")
DATA_CHECKS = ("verified", "unverifiable", "mismatch", "unknown", "none")
SOURCES = ("direct", "prepared")

#: 图类 / 图元：与配方词表同源（`ai_data_recipe.FAMILIES` / `MARKS`），外加 `none`（B 取不到配方）与 `other`（词表外）
FAMILIES = tuple(recipe.FAMILIES)
MARKS = tuple(recipe.MARKS)
FAMILY_VALUES = (*FAMILIES, "none", "other")
MARK_VALUES = (*MARKS, "none", "other")

#: 文件类型与分档：直接用 `datafigfeedback` 的闭集（它们本来就是「不带后缀原文」的类别 / 分档）
FILE_KINDS = feedback.FILE_KINDS
SIZE_BUCKETS = feedback.SIZE_BUCKETS
ROWS_BUCKETS = feedback.ROWS_BUCKETS
COLS_BUCKETS = feedback.COLS_BUCKETS

#: 整理会话失败 / 取消的原因码（`ai_data_prepare_session.REASONS`；那边 import 了 `fixsession` → `telemetry`，这里只能逐条写出，测试对拍）
PREPARE_REASONS = (
    "auth",
    "budget",
    "cancelled",
    "check_not_passed",
    "internal",
    "max_turns",
    "network",
    "quota",
    "refused",
    "timeout",
    "tool_error_loop",
)

#: 失败原因码闭集（`none` = 没有失败；`other` = 闭集外）。来源（`tests/test_datafigtelemetry.py` 逐一核对，加新码不更新这里当场红）：
#: `ai_tasks.UNMET_REASON_CODES`、`ai_data_*` / `ai_tasks` / `figureverify` 里 `TaskError` / `PrepareError` / `reason_code=` / `_check` / `_render`
#: 的字面量稳定码、整理会话 `REASONS`、`ai_data_recipe.NOTHING_REASONS`。
REASONS = (
    "none",
    "other",
    "agent_write_denied",
    "all_candidates_rejected",
    "auth",
    "budget",
    "budget_exhausted",
    "cancelled",
    "candidate_changed_since_validation",
    "candidate_over_budget",
    "candidate_validation_failed",
    "changes_outside_target",
    "check_not_passed",
    "common_module_conflict",
    "convert_context_changed",
    "data_changed",
    "data_folder_not_writable",
    "data_mismatch",
    "dependency_decision",
    "dependency_install_failed",
    "dependency_installed_late",
    "disk_full",
    "failed",
    "figures_dir_unusable",
    "group_units_differ",
    "internal",
    "interval_source_conflict",
    "label_swapped",
    "mapping_changed",
    "matrix_unsupported",
    "max_turns",
    "missing_dependency",
    "needs_input",
    "network",
    "new_layout_issues",
    "no_baseline",
    "no_change",
    "no_data_elements",
    "no_matplotlib_figure",
    "no_matplotlib_import",
    "no_new_failure",
    "no_numeric_column",
    "no_renderable_family",
    "no_usable_table",
    "not_correctable",
    "not_measured",
    "not_observable",
    "not_registered",
    "not_run",
    "not_staged",
    "other_file_changed",
    "placement_changed",
    "prepare_candidate_changed",
    "prepare_exists",
    "prepare_names_exhausted",
    "prepare_not_checked",
    "prepare_not_found",
    "prepare_output_changed",
    "prepare_source_invalid",
    "prepare_target_exists",
    "project_files_changed",
    "project_over_budget",
    "quota",
    "rank_too_many_labels",
    "raster_drawing",
    "recipe_invalid",
    "refused",
    "register_failed",
    "render_budget",
    "render_failed",
    "render_not_wired",
    "rows_not_plotted",
    "run_failed",
    "series_missing",
    "size_uneven",
    "family_uneven",
    "session_not_retired",
    "stale_session",
    "stem_not_rendered",
    "stem_taken",
    "stems_changed",
    "stems_not_static",
    "subject_removed",
    "subject_renumbered",
    "syntax_error",
    "table_not_found",
    "target_changed_in_project",
    "target_exists",
    "target_missing",
    "timeout",
    "too_few_points",
    "tool_error_loop",
    "transient_resource_path",
    "uneven_after_correction",
    "unknown",
    "value_column_mixed",
    "verifier_error",
    "whole_figure_target",
    "x_not_categorical",
    "x_not_usable",
    "x_serial_like",
)

#: 取值上限（`properties` 与 `telemetry.EVENTS` 共用）
CANDIDATES_MAX = 50
RANK_MAX = 50
ROUNDS_MAX = 20


#: 只在本机界面上区分的原因码 → 上报时用的、代理契约里已有的码（加新码要先发版线上代理）
WIRE_ALIASES = {"interval_source_conflict": "all_candidates_rejected"}


def _pick(value, allowed: tuple[str, ...], fallback: str) -> str:
    return value if isinstance(value, str) and value in allowed else fallback


def _clamp(n, maximum: int) -> int:
    if isinstance(n, bool) or not isinstance(n, int):
        return 0
    return max(0, min(n, maximum))


def kinds_of(recipe_obj) -> tuple[str, str]:
    """配方 → (图类, 主图元)。主图元取第一个 `role == "main"` 的层，没有就取第 0 层；取不到 `none`。词表外的值由 `properties` 折成 `other`。"""
    if recipe_obj is None:
        return "none", "none"
    family = getattr(recipe_obj, "family", None)
    layers = list(getattr(recipe_obj, "layers", None) or ())
    main = next((ly for ly in layers if getattr(ly, "role", None) == "main"), None)
    if main is None and layers:
        main = layers[0]
    return (family if isinstance(family, str) else "none"), (
        getattr(main, "mark", None) if main is not None else "none"
    ) or "none"


def properties(
    *,
    outcome: str,
    data_check: str = "none",
    reason: str = "none",
    source: str = "direct",
    shape: dict | None = None,
    family: str = "none",
    mark: str = "none",
    candidates: int = 0,
    chosen_rank: int = 0,
    merged: bool = False,
    large: bool = False,
    rounds: int = 0,
) -> dict:
    """事件属性。入参里的每个值都先对着闭集过一遍（词表外 → `other` / `none` / 0），所以不论调用方传进什么，出去的只有枚举、布尔与有界整数。
    `shape` 是 `datafigfeedback.shape_of(...)` 的结果：**只读其中四个分档键**，列名等别的字段读都不读。"""
    shape = shape if isinstance(shape, dict) else {}
    return {
        "outcome": _pick(outcome, OUTCOMES, "not_drawn"),
        "data_check": _pick(data_check, DATA_CHECKS, "none"),
        "reason": _pick(WIRE_ALIASES.get(str(reason), reason), REASONS, "other")
        if reason
        else "none",
        "source": _pick(source, SOURCES, "direct"),
        "file_kind": _pick(shape.get("file_kind"), FILE_KINDS, "none"),
        "size_bucket": _pick(shape.get("size_bucket"), SIZE_BUCKETS, "none"),
        "rows_bucket": _pick(shape.get("rows_bucket"), ROWS_BUCKETS, "none"),
        "cols_bucket": _pick(shape.get("cols_bucket"), COLS_BUCKETS, "none"),
        "family": _pick(family, FAMILY_VALUES, "other") if family else "none",
        "mark": _pick(mark, MARK_VALUES, "other") if mark else "none",
        "candidates": _clamp(candidates, CANDIDATES_MAX),
        "chosen_rank": _clamp(chosen_rank, RANK_MAX),
        "merged": merged is True,
        "large": large is True,
        "rounds": _clamp(rounds, ROUNDS_MAX),
    }
