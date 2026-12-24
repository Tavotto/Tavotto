"""Agent 工具目录（ADR 0248 第 0 期）：只登记，不改运行行为。纯标准库。

工具今天散在三处定义：

* 宿主 MCP：`codex-plugin/mcp/tavotto_mcp/server.py::_tools()`（对外名带 `tavotto_` 前缀）；
* 内置 runner 四套任务工具集：`agent_runner/tools.py`（`figure_edit`、`convert_to_editable`）、
  `data_figure_tools.py`（`data_figure_chat`）、`prepare_tools.py`（`data_prepare`）；
* 修复：`fixtools.REGISTRY`（44 个，`fix` 任务；R 修复会话另限 `R_SESSION_TOOLS`），以及 fix-mcp 转换模式的
  `write_conversion_target`（`fix_convert` 任务）。

**目录的条目 = 一个「路线 × 任务」里的一个工具**（宿主合并成组的，一个 `mode` 一条：`key` 用合并前的名字，`wire_name` 是对外名）。同名不同义的（内置 `read_file` 在 `figure_edit` 与 `fix` 里不是一回事，
`ask_user` / `finish` 各任务各一份）按任务拆成不同条目，**不要合并**。对外名：宿主 = `tavotto_<name>`，内置 = `<name>`；
宿主 `tavotto_x` 与内置 `x` 是同一个能力时用 `pair` 互相指认（数据出图的两个，与看表结构 `tavotto_data_layout` ↔ `look_table`）。

`description` / `input_schema` 这一期不复制：真正的定义仍在 `impl` 指的地方，目录只记「它在哪、归哪组、什么档、谁开关」。
`tier` 对 fix 工具与 `fixtools.REGISTRY` 对拍；对别的工具是登记值（运行时尚无档位字段，第 2 期起由目录强制）。

五个集合各管一件事，**互不交叠**（`tests/test_agent_tool_parity.py` 守着）：

* 两条路线都有（`pair`）——无需登记；
* `VIA_MERGED`：宿主侧由合并成组的工具覆盖（`tavotto_fix` 的 `mode=tool` ↔ 内置 fix 任务的工具），多对一所以不用 `pair`；
* `EXCLUDED`：ADR §五明确不对齐的项，带原因；
* `LOOP_NATIVE`：内置循环自己的原语（读写候选文件、跑脚本、`check`、`finish`、`ask_user`……），宿主 Agent 自带等价能力，
  不是缺口；任务级入口的对齐另按期号走（ADR §分期 3 / 7）；
* `KNOWN_GAPS`：当前只在一条路线有、**要补**的工具，带期号；补一项删一行。
"""

from __future__ import annotations

from dataclasses import dataclass

HOST_PREFIX = "tavotto_"
HOST = "host"
BUILTIN = "builtin"

#: 内置路线的任务类型（`TaskToolset.task_type`；`fix` / `fix_convert` 是修复会话与它的转换模式，不走 runner 的 Toolset）
TASKS = (
    "figure_edit",
    "convert_to_editable",
    "data_figure_chat",
    "data_prepare",
    "fix",
    "fix_convert",
)

#: 引擎里现有的开关 / 条件组（`tavotto_mcp/bridge.py` 的 `*_available()`；`r_session` = R 修复会话）。空串 = 无条件。
GATES = frozenset(
    {
        "",
        "journals",
        "fix_to_journal",
        "journal_report",
        "feedback",
        "review_share",
        "review_feedback",
        "layout_annotate",
        "layout_story",
        "layout_arrange",
        "layout_edit",
        "layout_draw",
        "layout_render",
        "layout_export",
        "reference",
        "suggest",
        "run_settings",
        "data_figure",
        "fix_host",
        "versions",
        "project_overview",
        "convert_host",
        "project_journal",
        "data_prepare",
        "palette",
        "r_session",
    }
)

#: ADR 0248 §三 的分组
GROUPS = frozenset(
    {
        "figure",
        "journal",
        "layout",
        "reference",
        "data",
        "prepare",
        "convert",
        "fix",
        "review",
        "suggest",
        "run_settings",
        "versions",
        "project",
        "feedback",
    }
)

TIERS = frozenset({"observe", "run", "tavotto", "listed", "user_env", "outward"})


@dataclass(frozen=True)
class ToolSpec:
    key: str  # 目录内唯一：宿主 `host:<对外名>`，内置 `<task>:<对外名>`
    name: str  # 基名：宿主去掉 `tavotto_` 前缀，内置原名
    wire_name: str  # 模型 / 宿主实际看到的名字（宿主合并过的几条共用一个，见 `mode`）
    route: str  # HOST | BUILTIN
    task: str  # 内置：TASKS 之一；宿主：""
    group: str
    tier: str
    gate: str
    impl: str  # 现有实现位置（说明，不复制 description / schema）
    pair: str = ""  # 另一条路线上同一能力的 key
    note: str = ""
    #: 内置路线：True = 不在任务的默认工具组里，模型经 `more_tools` 按需取（ADR 0248 §三；`agenttools/ondemand.py`）。
    #: 第 13 期逐组补齐。
    on_demand: bool = False
    #: 宿主路线：合并成组的工具里这条能力对应的 `mode`（ADR 0248 §二，第 12 期）；没合并的为空。
    mode: str = ""


#: 合并前的基名 → (对外基名, mode)。与插件的 `tavotto_mcp/merged.GROUPS` 对拍（插件要能配更早的引擎，不能从这里取）。
HOST_MERGED: dict[str, tuple[str, str]] = {
    "layout_annotate_plan": ("layout_annotate", "plan"),
    "layout_annotate_apply": ("layout_annotate", "apply"),
    "layout_annotate_undo": ("layout_annotate", "undo"),
    "layout_edit_plan": ("layout_edit", "plan"),
    "layout_edit_apply": ("layout_edit", "apply"),
    "layout_arrange_plan": ("layout_arrange", "plan"),
    "layout_arrange_apply": ("layout_arrange", "apply"),
    "layout_draw_plan": ("layout_draw", "plan"),
    "layout_draw_apply": ("layout_draw", "apply"),
    "suggest_plan": ("suggest", "plan"),
    "suggest_apply": ("suggest", "apply"),
    "suggest_status": ("suggest", "status"),
    "run_settings_plan": ("run_settings", "plan"),
    "run_settings_apply": ("run_settings", "apply"),
    "run_settings_undo": ("run_settings", "undo"),
    "reference_attach": ("reference", "attach"),
    "reference_outline": ("reference", "outline"),
    "reference_finish": ("reference", "finish"),
    "share_review": ("review_link", "share"),
    "review_feedback": ("review_link", "feedback"),
    "reply_review": ("review_link", "reply"),
    "resolve_review": ("review_link", "resolve"),
    "list_journals": ("journals", "list"),
    "get_journal_facts": ("journals", "facts"),
}


# --------------------------------------------------------------------------- 宿主 MCP（逐名清单与引入期号见 `tests/test_agent_tool_parity.py` 的 `HOST_TOOLS`，这里不写总数）
_SERVER = "codex-plugin/mcp/tavotto_mcp/server.py"


def _h(
    name: str,
    group: str,
    tier: str,
    builder: str,
    gate: str = "",
    pair: str = "",
    note: str = "",
) -> ToolSpec:
    public, mode = HOST_MERGED.get(name, (name, ""))
    return ToolSpec(
        key=f"{HOST}:{HOST_PREFIX}{name}",
        name=name,
        wire_name=HOST_PREFIX + public,
        route=HOST,
        task="",
        group=group,
        tier=tier,
        gate=gate,
        impl=f"{_SERVER}::{builder}",
        pair=pair,
        note=note,
        mode=mode,
    )


_T = "_inner_tools"
_HOST: tuple[ToolSpec, ...] = (
    _h("health", "project", "observe", _T),
    _h("feedback", "project", "outward", "_feedback_tool", "feedback"),
    _h("open_figure", "figure", "observe", _T),
    _h("apply_overrides", "figure", "tavotto", _T),
    _h("normalize_figure", "figure", "tavotto", _T),
    _h("preflight", "figure", "observe", _T),
    _h("export", "figure", "tavotto", _T),
    _h("verify_replay", "figure", "run", _T),
    _h("refresh_project", "project", "observe", _T),
    _h("session_state", "figure", "observe", _T),
    _h("close_session", "figure", "observe", _T),
    _h("guide", "project", "observe", _T),
    # 期刊
    _h("fix_to_journal", "journal", "tavotto", "_fix_to_journal_tool", "fix_to_journal"),
    _h("make_journal_ready", "journal", "tavotto", "_make_journal_ready_tool", "fix_to_journal"),
    _h(
        "list_journals",
        "journal",
        "observe",
        "_add_journal_catalog_tools",
        "journals",
        pair=f"{BUILTIN}:figure_edit:list_journals",
    ),
    _h(
        "get_journal_facts",
        "journal",
        "observe",
        "_add_journal_catalog_tools",
        "journals",
        pair=f"{BUILTIN}:figure_edit:get_journal_facts",
    ),
    _h(
        "report_journal_issue",
        "journal",
        "outward",
        "_report_journal_issue_tool",
        "journal_report",
        pair=f"{BUILTIN}:figure_edit:report_journal_issue",
    ),
    # 审阅
    _h(
        "share_review",
        "review",
        "outward",
        "_share_review_tool",
        "review_share",
        pair=f"{BUILTIN}:figure_edit:share_review",
    ),
    _h(
        "review_feedback",
        "review",
        "outward",
        "_review_feedback_tools",
        "review_feedback",
        pair=f"{BUILTIN}:figure_edit:review_feedback",
    ),
    _h(
        "reply_review",
        "review",
        "outward",
        "_review_feedback_tools",
        "review_feedback",
        pair=f"{BUILTIN}:figure_edit:reply_review",
    ),
    _h(
        "resolve_review",
        "review",
        "outward",
        "_review_feedback_tools",
        "review_feedback",
        pair=f"{BUILTIN}:figure_edit:resolve_review",
    ),
    # 排版
    _h(
        "layout_scene",
        "layout",
        "observe",
        "_layout_annotate_tools",
        "layout_annotate",
        pair=f"{BUILTIN}:figure_edit:layout_scene",
    ),
    _h(
        "layout_annotate_plan",
        "layout",
        "observe",
        "_layout_annotate_tools",
        "layout_annotate",
        pair=f"{BUILTIN}:figure_edit:layout_annotate_plan",
    ),
    _h(
        "layout_annotate_apply",
        "layout",
        "tavotto",
        "_layout_annotate_tools",
        "layout_annotate",
        pair=f"{BUILTIN}:figure_edit:layout_annotate_apply",
    ),
    _h(
        "layout_annotate_undo",
        "layout",
        "tavotto",
        "_layout_annotate_tools",
        "layout_annotate",
        pair=f"{BUILTIN}:figure_edit:layout_annotate_undo",
    ),
    _h(
        "layout_story",
        "layout",
        "observe",
        "_layout_story_tools",
        "layout_story",
        pair=f"{BUILTIN}:figure_edit:layout_story",
    ),
    _h(
        "layout_arrange_plan",
        "layout",
        "observe",
        "_layout_arrange_tools",
        "layout_arrange",
        pair=f"{BUILTIN}:figure_edit:layout_arrange_plan",
    ),
    _h(
        "layout_arrange_apply",
        "layout",
        "tavotto",
        "_layout_arrange_tools",
        "layout_arrange",
        pair=f"{BUILTIN}:figure_edit:layout_arrange_apply",
    ),
    _h(
        "layout_edit_plan",
        "layout",
        "observe",
        "_layout_edit_tools",
        "layout_edit",
        pair=f"{BUILTIN}:figure_edit:layout_edit_plan",
    ),
    _h(
        "layout_edit_apply",
        "layout",
        "tavotto",
        "_layout_edit_tools",
        "layout_edit",
        pair=f"{BUILTIN}:figure_edit:layout_edit_apply",
    ),
    _h(
        "layout_render",
        "layout",
        "observe",
        "_layout_render_tool",
        "layout_render",
        pair=f"{BUILTIN}:figure_edit:layout_render",
    ),
    # 整页预检与导出（ADR 0248 第 1 期）
    _h(
        "layout_preflight",
        "layout",
        "observe",
        "_layout_export_tools",
        "layout_export",
        pair=f"{BUILTIN}:figure_edit:layout_preflight",
    ),
    _h(
        "layout_export",
        "layout",
        "tavotto",
        "_layout_export_tools",
        "layout_export",
        pair=f"{BUILTIN}:figure_edit:layout_export",
    ),
    # 从零画整张机理图（Pro）；内置不给，见 EXCLUDED
    _h("layout_draw_plan", "layout", "observe", "_layout_draw_tools", "layout_draw"),
    _h("layout_draw_apply", "layout", "tavotto", "_layout_draw_tools", "layout_draw"),
    # 参考图复刻
    _h(
        "reference_attach",
        "reference",
        "tavotto",
        "_reference_tools",
        "reference",
        pair=f"{BUILTIN}:figure_edit:reference_attach",
    ),
    _h(
        "reference_outline",
        "reference",
        "observe",
        "_reference_tools",
        "reference",
        pair=f"{BUILTIN}:figure_edit:reference_outline",
    ),
    _h(
        "reference_finish",
        "reference",
        "tavotto",
        "_reference_tools",
        "reference",
        pair=f"{BUILTIN}:figure_edit:reference_finish",
    ),
    # 建议待办
    _h(
        "suggest_plan",
        "suggest",
        "observe",
        "_suggest_tools",
        "suggest",
        pair=f"{BUILTIN}:figure_edit:suggest_plan",
    ),
    _h("suggest_apply", "suggest", "tavotto", "_suggest_tools", "suggest"),
    _h(
        "suggest_status",
        "suggest",
        "observe",
        "_suggest_tools",
        "suggest",
        pair=f"{BUILTIN}:figure_edit:suggest_status",
    ),
    # 运行参数
    _h(
        "run_settings_plan",
        "run_settings",
        "observe",
        "_run_settings_tools",
        "run_settings",
        pair=f"{BUILTIN}:figure_edit:run_settings_plan",
    ),
    _h(
        "run_settings_apply",
        "run_settings",
        "tavotto",
        "_run_settings_tools",
        "run_settings",
        pair=f"{BUILTIN}:figure_edit:run_settings_apply",
    ),
    _h(
        "run_settings_undo",
        "run_settings",
        "tavotto",
        "_run_settings_tools",
        "run_settings",
        pair=f"{BUILTIN}:figure_edit:run_settings_undo",
    ),
    # 数据出图（与内置 data_figure_chat 的 inspect_data / propose_figures 同一能力）
    _h(
        "data_inspect",
        "data",
        "observe",
        "_data_figure_tools",
        "data_figure",
        pair=f"{BUILTIN}:data_figure_chat:inspect_data",
    ),
    _h(
        "data_propose",
        "data",
        "observe",
        "_data_figure_tools",
        "data_figure",
        pair=f"{BUILTIN}:data_figure_chat:propose_figures",
    ),
    _h(
        "data_layout",
        "data",
        "observe",
        "_data_figure_tools",
        "data_figure",
        pair=f"{BUILTIN}:data_prepare:look_table",
    ),  # ADR 0249 第 3 期
    _h("data_commit", "data", "tavotto", "_data_figure_tools", "data_figure"),
    # 修复（第 2 期）：合并成组的一个工具，mode = start | tool | status | finish；tool 模式调到内置 fix 任务的工具（见 VIA_MERGED）
    _h(
        "fix",
        "fix",
        "user_env",
        "_fix_tool",
        "fix_host",
        note="档位 = 本工具能调到的最高档（user_env / listed 两档先预览、再带 confirm 重发才执行）；对应内置 fix 任务的工具见 VIA_MERGED",
    ),
    # 版本时间线（第 4 期）：合并成组的一个工具，mode = save | list | restore；restore 改项目，先预览（echo_digest）、再带 explicit_confirm 才写
    _h(
        "versions",
        "versions",
        "tavotto",
        "_versions_tool",
        "versions",
        note="与桌面 ⌘S 命名版本、版本时间线同一份存储（engine/versiontimeline）；restore 两步确认，先存「恢复前」",
    ),
    # 项目目标期刊（第 6 期）：mode = status | set | adjust_plan | adjust_apply；set 与桌面「选期刊」写同一份画布绑定，写入回撤销副本
    _h(
        "project_journal",
        "journal",
        "tavotto",
        "_project_journal_tool",
        "project_journal",
        note="绑定组装与页宽联动在 engine/projectjournal（与 journalPick 同源）；按期刊调样式在 engine/journaladjust（与 journalStyle 同源，总是新建样式）",
    ),
    # 项目概览（第 9 期）与项目包（第 10 期）：mode = overview | package
    _h(
        "project",
        "project",
        "tavotto",
        "_project_tool",
        "project_overview",
        note="overview 只读（engine/readiness + layoutannotate）；package 与桌面「导出项目包」同一条链（engine/projectpackage），只写本地文件",
    ),
    # 推荐配色（第 5 期）：mode = list | apply；写入走 apply_overrides 同一条链路，项目内可撤销，不另加确认
    _h(
        "palette",
        "figure",
        "tavotto",
        "_palette_tool",
        "palette",
        note="与桌面「推荐配色」同一份目录（engine/palettes）与系列判定（engine/paletteplan，前端同源对）",
    ),
    # 转成可编辑（第 3 期）：mode = start | status | adopt | discard；改写由宿主模型做，content 经 convertwrite.write 进候选
    _h(
        "convert",
        "convert",
        "tavotto",
        "_convert_tool",
        "convert_host",
        note="adopt 先预览、用户同意后带 explicit_confirm 才新建进项目；不接依赖钩子（缺包交 tavotto_fix）；对应内置 convert_script / 转换循环见 VIA_MERGED、LOOP_NATIVE",
    ),
    # 整理数据（第 7 期）：mode = start | status | continue | adopt | discard（ADR 0236 §二）；脚本由宿主模型写，Tavotto 试跑校验
    _h(
        "data_prepare",
        "prepare",
        "tavotto",
        "_data_prepare_tool",
        "data_prepare",
        note="adopt 先预览、用户同意后带 explicit_confirm 才新建；对应内置整理数据循环的原语见 LOOP_NATIVE",
    ),
)


# --------------------------------------------------------------------------- 内置路线
# 注意：本节（含上面的宿主工具）的 `tier` 是登记值，运行时未使用，第 2 期起接入时复核；
# 只有 fix 工具的档与 `fixtools.REGISTRY` 对拍。
_RUNNER = "src/tavotto/engine/agent_runner"


def _b(
    task: str,
    name: str,
    group: str,
    tier: str,
    impl: str,
    gate: str = "",
    pair: str = "",
    note: str = "",
    on_demand: bool = False,
) -> ToolSpec:
    return ToolSpec(
        key=f"{BUILTIN}:{task}:{name}",
        name=name,
        wire_name=name,
        route=BUILTIN,
        task=task,
        group=group,
        tier=tier,
        gate=gate,
        impl=impl,
        pair=pair,
        note=note,
        on_demand=on_demand,
    )


_FE = f"{_RUNNER}/tools.py::FigureEditToolset.tools"
_SG = "src/tavotto/engine/agenttools/suggesttools.py::register_all"
_RS = "src/tavotto/engine/agenttools/runsettingstools.py::register_all"
_CV = f"{_RUNNER}/tools.py::ConvertToEditableToolset.tools"
_DF = f"{_RUNNER}/data_figure_tools.py::DataFigureToolset.tools"
_PR = f"{_RUNNER}/prepare_tools.py::DataPrepareToolset.tools"
_JN = "src/tavotto/engine/agenttools/journaltools.py"
_LY = "src/tavotto/engine/agenttools/layouttools.py"
_RF = "engine/agenttools/referencetools.py"
#: 内置按需取的排版组（与宿主同名工具配对）：名字 → 档
_LAYOUT_ROWS = (
    ("layout_scene", "observe"),
    ("layout_story", "observe"),
    ("layout_annotate_plan", "observe"),
    ("layout_annotate_apply", "tavotto"),
    ("layout_annotate_undo", "tavotto"),
    ("layout_arrange_plan", "observe"),
    ("layout_arrange_apply", "tavotto"),
    ("layout_edit_plan", "observe"),
    ("layout_edit_apply", "tavotto"),
    ("layout_render", "observe"),
    ("layout_preflight", "observe"),
    ("layout_export", "tavotto"),
)

_BUILTIN_RUNNER: tuple[ToolSpec, ...] = (
    # figure_edit（6）
    _b("figure_edit", "read_image", "figure", "observe", _FE),
    _b(
        "figure_edit",
        "read_file",
        "figure",
        "observe",
        _FE,
        note="项目目录内读文本（≤200 KB）；与 fix 的 read_file 不是一回事",
    ),
    _b("figure_edit", "list_dir", "figure", "observe", _FE),
    _b("figure_edit", "edit_file", "figure", "tavotto", _FE),
    _b("figure_edit", "write_file", "figure", "tavotto", _FE),
    _b("figure_edit", "check", "figure", "run", _FE),
    # figure_edit 按需取（第 13 期；`more_tools` 加载，不在默认组里）
    _b(
        "figure_edit",
        "list_journals",
        "journal",
        "observe",
        _JN,
        "journals",
        pair=f"{HOST}:{HOST_PREFIX}list_journals",
        on_demand=True,
    ),
    _b(
        "figure_edit",
        "get_journal_facts",
        "journal",
        "observe",
        _JN,
        "journals",
        pair=f"{HOST}:{HOST_PREFIX}get_journal_facts",
        on_demand=True,
    ),
    *(
        _b(
            "figure_edit",
            name,
            "layout",
            tier,
            _LY,
            pair=f"{HOST}:{HOST_PREFIX}{name}",
            on_demand=True,
        )
        for name, tier in _LAYOUT_ROWS
    ),
    _b(
        "figure_edit",
        "layout_edit_reference",
        "layout",
        "observe",
        _LY,
        on_demand=True,
        note="排版补丁完整词汇的只读取回；宿主侧同一份词汇直接写在 tavotto_layout_edit 的说明里",
    ),
    # 期刊线索与外部审阅（第 13 期 D）：线索只打开填好的反馈窗、由用户提交，故记 tavotto（ADR 0248 §五 修订）
    _b(
        "figure_edit",
        "report_journal_issue",
        "journal",
        "tavotto",
        _JN,
        "journal_report",
        pair=f"{HOST}:{HOST_PREFIX}report_journal_issue",
        on_demand=True,
    ),
    *(
        _b(
            "figure_edit",
            name,
            "review",
            tier,
            "src/tavotto/engine/agenttools/reviewtools.py::register_all",
            gate,
            pair=f"{HOST}:{HOST_PREFIX}{name}",
            on_demand=True,
        )
        for name, tier, gate in (
            ("share_review", "outward", "review_share"),
            ("review_feedback", "observe", "review_feedback"),
            ("reply_review", "outward", "review_feedback"),
            ("resolve_review", "tavotto", "review_feedback"),
        )
    ),
    # 建议两件与运行参数三件（第 13 期 C）；宿主的 suggest_apply 见 EXCLUDED
    *(
        _b(
            "figure_edit",
            name,
            group,
            tier,
            impl,
            pair=f"{HOST}:{HOST_PREFIX}{name}",
            on_demand=True,
        )
        for name, group, tier, impl in (
            ("suggest_plan", "suggest", "observe", _SG),
            ("suggest_status", "suggest", "observe", _SG),
            ("run_settings_plan", "run_settings", "observe", _RS),
            ("run_settings_apply", "run_settings", "tavotto", _RS),
            ("run_settings_undo", "run_settings", "tavotto", _RS),
        )
    ),
    *(
        _b(
            "figure_edit",
            name,
            "reference",
            tier,
            _RF,
            pair=f"{HOST}:{HOST_PREFIX}{name}",
            on_demand=True,
        )
        for name, tier in (
            ("reference_attach", "tavotto"),
            ("reference_outline", "observe"),
            ("reference_finish", "tavotto"),
        )
    ),
    # convert_to_editable（8）
    _b("convert_to_editable", "read_image", "convert", "observe", _CV),
    _b("convert_to_editable", "read_file", "convert", "observe", _CV),
    _b("convert_to_editable", "list_dir", "convert", "observe", _CV),
    _b(
        "convert_to_editable",
        "create_file",
        "convert",
        "tavotto",
        _CV,
        note="唯一可写文件 = --output 的新文件",
    ),
    _b("convert_to_editable", "append_file", "convert", "tavotto", _CV),
    _b("convert_to_editable", "edit_file", "convert", "tavotto", _CV),
    _b("convert_to_editable", "check", "convert", "run", _CV),
    _b(
        "convert_to_editable",
        "finish",
        "convert",
        "observe",
        _CV,
        note="交付候选；与 fix / data_prepare 的 finish 不是一回事",
    ),
    # data_figure_chat（3）
    _b(
        "data_figure_chat",
        "inspect_data",
        "data",
        "observe",
        _DF,
        pair=f"{HOST}:{HOST_PREFIX}data_inspect",
    ),
    _b(
        "data_figure_chat",
        "propose_figures",
        "data",
        "observe",
        _DF,
        pair=f"{HOST}:{HOST_PREFIX}data_propose",
    ),
    _b(
        "data_figure_chat",
        "ask_user",
        "data",
        "observe",
        _DF,
        note="结束这一轮并把问题交给界面；与 fix 的 ask_user 不是一回事",
    ),
    # data_prepare（11）
    _b("data_prepare", "list_dir", "prepare", "observe", _PR),
    _b("data_prepare", "read_file", "prepare", "observe", _PR),
    _b("data_prepare", "sample_file", "prepare", "observe", _PR),
    _b(
        "data_prepare",
        "look_table",
        "data",  # 与宿主 tavotto_data_layout 成对：同一组
        "observe",
        _PR,
        pair=f"{HOST}:{HOST_PREFIX}data_layout",
    ),  # ADR 0249 第 1 期；宿主 tavotto_data_layout 第 3 期
    _b("data_prepare", "create_file", "prepare", "tavotto", _PR),
    _b("data_prepare", "append_file", "prepare", "tavotto", _PR),
    _b("data_prepare", "edit_file", "prepare", "tavotto", _PR),
    _b("data_prepare", "run_python", "prepare", "run", _PR),
    _b("data_prepare", "check", "prepare", "run", _PR),
    _b("data_prepare", "ask_user", "prepare", "observe", _PR),
    _b("data_prepare", "finish", "prepare", "observe", _PR),
    # fix-mcp 转换模式（1）：只有它，没有路径参数
    _b(
        "fix_convert",
        "write_conversion_target",
        "convert",
        "tavotto",
        "src/tavotto/engine/fixmcp.py::CONVERT_TOOL",
        note="服务名 tavotto_convert；写入由 convertwrite.write 代办，目标路径只有 Tavotto 定",
    ),
)


# --------------------------------------------------------------------------- 修复（44，`fixtools.REGISTRY`）
_FIX = "src/tavotto/engine/fixtools/"
#: (名字, 档, 实现文件, 条件组, 备注)；档与 `fixtools.REGISTRY[name].tier` 对拍
_FIX_ROWS: tuple[tuple[str, str, str, str, str], ...] = (
    ("read_run_report", "observe", "observe.py", "", ""),
    ("read_environment_checks", "observe", "observe.py", "", ""),
    (
        "read_file",
        "observe",
        "observe.py",
        "",
        "读用户项目里的文件（readscope 范围内）；与 figure_edit / data_prepare 的 read_file 不是一回事",
    ),
    ("list_dir", "observe", "observe.py", "", ""),
    ("find_files", "observe", "observe.py", "", ""),
    ("grep_files", "observe", "observe.py", "", ""),
    ("inspect_environment", "run", "envprobe.py", "", ""),
    ("run_environment_selftest", "run", "envchecks.py", "", ""),
    ("list_environments", "observe", "envprobe.py", "", ""),
    ("read_logs", "observe", "observe.py", "", ""),
    ("lookup_package", "observe", "availability.py", "", ""),
    ("check_package_availability", "outward", "availability.py", "", ""),
    ("search_fix_references", "outward", "reference.py", "", ""),
    ("read_reference", "outward", "reference.py", "", ""),
    ("try_import", "run", "trial.py", "", ""),
    ("run_snippet", "run", "trial.py", "", ""),
    ("try_run", "run", "trial.py", "", ""),
    ("write_launcher", "tavotto", "change.py", "", ""),
    ("set_run_arguments", "tavotto", "change.py", "", ""),
    ("install_packages", "listed", "installguard.py", "", ""),
    ("switch_execution", "tavotto", "change.py", "", ""),
    ("switch_workdir", "tavotto", "change.py", "", ""),
    ("set_run_environment", "tavotto", "change.py", "", ""),
    ("fix_entry", "tavotto", "change.py", "", ""),
    ("change_python", "tavotto", "change.py", "", ""),
    ("select_environment", "user_env", "change.py", "", ""),
    (
        "convert_script",
        "tavotto",
        "change.py",
        "",
        "修复会话里的转换入口；与「转成可编辑」任务（convert_to_editable）不是一回事",
    ),
    ("rollback", "tavotto", "snapshots.py", "", ""),
    ("verify_candidate_environment", "tavotto", "candidate.py", "", ""),
    ("link_data_file", "tavotto", "link.py", "", ""),
    ("ignore_import_folder", "tavotto", "importpath.py", "", ""),
    ("run_command", "user_env", "command.py", "", ""),
    ("install_system_component", "user_env", "syscomponents.py", "", ""),
    ("ask_user_to_install", "observe", "ask.py", "", ""),
    ("read_r_environment", "observe", "rtools.py", "r_session", "只在 R 修复会话里出现"),
    ("run_r_selftest", "run", "rtools.py", "r_session", "只在 R 修复会话里出现"),
    ("install_r_packages", "user_env", "rtools.py", "r_session", "只在 R 修复会话里出现"),
    ("set_r_runtime", "tavotto", "rtools.py", "r_session", "只在 R 修复会话里出现"),
    ("clear_r_install_lock", "tavotto", "rtools.py", "r_session", "只在 R 修复会话里出现"),
    ("propose_fix", "observe", "ask.py", "", "说方案并请用户同意（助手面板确认卡）"),
    (
        "ask_user",
        "observe",
        "ask.py",
        "",
        "修复会话里的提问；与 figure_edit / data_figure_chat / data_prepare 的 ask_user 不是一回事",
    ),
    ("pick_file", "observe", "ask.py", "", "弹系统文件选择框"),
    ("prepare_diagnostics", "outward", "audit.py", "", ""),
    (
        "finish",
        "observe",
        "ask.py",
        "",
        "结束修复会话；与 convert_to_editable / data_prepare 的 finish 不是一回事",
    ),
)

_BUILTIN_FIX: tuple[ToolSpec, ...] = tuple(
    _b("fix", name, "fix", tier, f"{_FIX}{impl}", gate, note=note)
    for name, tier, impl, gate, note in _FIX_ROWS
)


# --------------------------------------------------------------------------- 汇总
CATALOG: tuple[ToolSpec, ...] = (*_HOST, *_BUILTIN_RUNNER, *_BUILTIN_FIX)
BY_KEY: dict[str, ToolSpec] = {s.key: s for s in CATALOG}


def on_demand_specs(task: str) -> list[ToolSpec]:
    """内置路线里这个任务「按需取」的工具（`more_tools` 能加载的那些）；不在任务的默认工具组里。"""
    return [s for s in CATALOG if s.route == BUILTIN and s.task == task and s.on_demand]


def specs(route: str | None = None, task: str | None = None) -> list[ToolSpec]:
    return [
        s
        for s in CATALOG
        if (route is None or s.route == route) and (task is None or s.task == task)
    ]


# --------------------------------------------------------------------------- 不对齐 / 缺口
#: ADR 0248 §五：明确不对齐的项（key → 原因）。
EXCLUDED: dict[str, str] = {
    "host:tavotto_suggest_apply": "内置不给：应用建议由用户在窗口里的待办卡上点「改这 N 项」完成，不让模型替用户勾选。",
    "host:tavotto_layout_draw_plan": "内置不给：从零画整张图要用用户自己连的模型（Pro），内置 AI 的额度不包含；桌面改图助手连自己的模型时直接回 draw_svg。",
    "host:tavotto_layout_draw_apply": "内置不给：同上一条。",
    "host:tavotto_health": "内置不给：引擎就在本进程里，没有「插件连不上引擎」这回事；说明写进提示词。",
    "host:tavotto_guide": "内置不给：引擎就在本进程里；使用说明写进内置提示词，不再经工具取回。",
    "host:tavotto_refresh_project": "内置不给：界面自己会刷新。",
    "builtin:fix:pick_file": "宿主不给：宿主弹不了 Tavotto 的系统文件选择框，改回 next: ask_user 请用户说路径。",
    "builtin:fix:propose_fix": "宿主不给原名：同一个确认换成宿主自己的问答，宿主侧落成 next: ask_user。",
}

#: 内置循环自己的原语：宿主 Agent 自带等价能力（读写文件、跑脚本、问答、结束），不是缺口。
#: 任务级入口的对齐另按期号走（转成可编辑 = 第 3 期 tavotto_convert；整理数据 = 第 7 期 tavotto_data_prepare）。
_NATIVE_FIGURE_EDIT = "宿主 Agent 自带读写项目文件与跑脚本的能力；改图脚本的校验在宿主侧走 tavotto_refresh_project / tavotto_preflight。"
_NATIVE_CONVERT = "转换循环的候选文件原语：宿主 Agent 自带读写文件；任务级入口由第 3 期 tavotto_convert（start / status / adopt / discard）提供。"
_NATIVE_PREPARE = "整理数据循环的原语：宿主 Agent 自带读写文件与跑脚本；任务级入口由第 7 期 tavotto_data_prepare 提供。"
LOOP_NATIVE: dict[str, str] = {
    **{
        s.key: _NATIVE_FIGURE_EDIT
        for s in _BUILTIN_RUNNER
        if s.task == "figure_edit" and not s.on_demand
    },
    **{s.key: _NATIVE_CONVERT for s in _BUILTIN_RUNNER if s.task == "convert_to_editable"},
    "builtin:figure_edit:layout_edit_reference": "宿主不缺：排版补丁的完整词汇本来就在 tavotto_layout_edit 的工具定义里；内置为省每轮字数改成按需取回。",
    **{s.key: _NATIVE_PREPARE for s in _BUILTIN_RUNNER if s.task == "data_prepare" and not s.pair},
    "builtin:data_figure_chat:ask_user": "对话循环的收尾原语：宿主改用 next: ask_user 把问题交给用户。",
    "builtin:fix:ask_user": "修复会话的提问：宿主落成 next: ask_user（同一个确认，换成宿主自己的问答）。",
    "builtin:fix:finish": "结束修复会话：宿主走第 2 期 tavotto_fix 的 finish 模式，不是独立缺口。",
    "builtin:fix_convert:write_conversion_target": "转换会话的代写通道（fix-mcp 转换模式）：宿主 Agent 直接写文件；任务级入口由第 3 期 tavotto_convert 提供。",
}

_P13 = "13"  # 内置 Agent 补齐其余组

#: 合并成组的对应（ADR 0248 §决定「合并成组工具」）：内置 fix 任务的这些工具，宿主侧由合并工具 `tavotto_fix` 的 `mode=tool`
#: 调到（同一个 `fixtools.REGISTRY`、同一套档位与两步确认）。形状是「多个内置 key → 一个宿主 key」，所以不用 `pair`
#: （`pair` 要求一对一且对称）。键 = 内置 key，值 = 宿主 key。
FIX_MERGED_HOST = f"{HOST}:{HOST_PREFIX}fix"
#: 第 3 期：转成可编辑的宿主工具。内置 fix 任务的 `convert_script`（修复会话里的「重建为可编辑图」入口）在宿主里由它覆盖
#: （宿主修复会话仍不给 `convert_script` 本身——`fixhost.WITHHELD_ROUTES` 指向这个工具）；内置转换任务本身是它在内置路线上的对应，不是缺口。
CONVERT_HOST = f"{HOST}:{HOST_PREFIX}convert"
#: 第 7 期：整理数据的宿主工具。内置整理数据任务本身（`LOOP_NATIVE` 那一组）是它在内置路线上的对应，不是缺口。
PREPARE_HOST = f"{HOST}:{HOST_PREFIX}data_prepare"
#: 宿主修复会话里扣下的工具（`fixtools.base.HOST_WITHHELD`）→ 期号。`pick_file` 在 EXCLUDED，不在这里；
#: `convert_script` 已由 `tavotto_convert` 覆盖（`VIA_MERGED`），不在这里。
_FIX_HOST_WITHHELD: dict[str, str] = {"prepare_diagnostics": "11"}
#: R 修复会话专属工具：宿主会话只起 Python 修复会话（`fixhost.start` 不带 `r_runtime`），tool 模式调不到
_P_FIX_R = "8"  # 与第 8 期「原生 R / ggplot2 在插件里」一起：宿主开 R 修复会话


def _via_merged() -> dict[str, str]:
    out: dict[str, str] = {}
    for s in _BUILTIN_FIX:
        if s.key in EXCLUDED or s.key in LOOP_NATIVE:
            continue
        if s.name in _FIX_HOST_WITHHELD or s.gate == "r_session":
            continue
        out[s.key] = CONVERT_HOST if s.name == "convert_script" else FIX_MERGED_HOST
    return out


VIA_MERGED: dict[str, str] = _via_merged()


# 第 13 期里还没给内置的宿主工具都是「要补、分批做」，没有一项是不给：整页导出与参考图三件下一个分支；
# 运行参数三件与建议待办三件再下一个（维护者 Desk 卡 c-eb1057f3ab）；审阅与报期刊线索（对外档）要等确认卡。
def _gaps() -> dict[str, tuple[str, str]]:
    """key → (期号, 缺在哪条路线)。"""
    out: dict[str, tuple[str, str]] = {}
    for s in _BUILTIN_FIX:
        if s.key in EXCLUDED or s.key in LOOP_NATIVE or s.key in VIA_MERGED:
            continue
        out[s.key] = (_FIX_HOST_WITHHELD.get(s.name, _P_FIX_R), HOST)
    for s in _HOST:
        if s.pair or s.key in EXCLUDED or s.key in (FIX_MERGED_HOST, CONVERT_HOST, PREPARE_HOST):
            continue
        out[s.key] = (_P13, BUILTIN)
    return out


_GAPS = _gaps()
#: 只在一条路线有、要补的工具：key → 期号（ADR 0248 §分期）；每补一项删一行。缺在哪条路线由 `GAP_MISSING_ROUTE` 给出。
KNOWN_GAPS: dict[str, str] = {k: v[0] for k, v in _GAPS.items()}
GAP_MISSING_ROUTE: dict[str, str] = {k: v[1] for k, v in _GAPS.items()}

#: 两条路线都有、但内置这边少一部分能力的：key → (期号, 少了什么)。补上就删一行。
PARTIAL_GAPS: dict[str, tuple[str, str]] = {
    "builtin:figure_edit:run_settings_apply": (
        _P13,
        "环境变量能设置（确认卡）、不能删除：卡上还没有删除变量的写法。",
    ),
}

#: ADR §分期 里还没有对应现有工具的新工具（只给读者对照；不进目录、不参与对拍，但不许与现有名字重名）。
PLANNED_TOOLS: dict[str, tuple[str, ...]] = {}
