"""后端稳定码 → 界面文案的**全树**对照（1.0 清单 S12，2026-12-12）。

`tests/test_error_codes.py` 守的是一份**列出来的**源文件（`_SOURCE_FILES`）里的码；列表之外的模块
（`engine/` 下几十个、`rendercore/`）里的码，一个都没人对过——于是出现过「后端抛了码、界面没有文案，
`web/src/lib/api.ts` 把后端原文（有时是 Python 异常、英文系统报错）直接当句子给用户」。

判据的主语：`src/tavotto/**/*.py` 里**每一个** AST 字面量码（与 `test_error_codes._declared_codes` 同一把尺子），
它此刻在哪一档：

1. `errors.json` 的 `backend.<code>`，两种语言都有（`test_error_codes` 另外守占位符）；
2. 文案在别的键下（`TEXT_ELSEWHERE`：码 → 键路径，键必须真的存在）；
3. `test_error_codes.NON_UI_CODES`（带逐条理由，原有）；
4. 本文件的 `INTERNAL`：**会被看成「码」但到不了界面**的，按模块 + 一句理由 + 具体码登记。

不在任何一档 = 红：新增一个码而没想过它会不会露给用户，就是这条用例要拦的事。
`INTERNAL` 按条枚举，每个码必须仍在该模块里被声明、且还没有 `backend.*` 文案——否则按过期豁免红
（有了文案就该从这里删掉）。
"""

from __future__ import annotations

import functools
import json

import pytest

from tests.test_error_codes import (
    LOCALES,
    NON_UI_CODES,
    ROOT,
    _declared_codes,
    _errors,
    _source_tree,
)

SRC = ROOT / "src" / "tavotto"

pytestmark = pytest.mark.skipif(
    not (LOCALES / "zh-CN" / "errors.json").is_file(),
    reason="没有 web/（wheel/sdist 里不含前端源码）",
)

#: 文案不在 `backend.<code>` 下、而在别的键下的码 → errors.json 里的键路径（点分）
TEXT_ELSEWHERE: dict[str, str] = {
    "update_check_failed": "update.checkFailed",
    # 依赖修复卡的 409：文案在 `engine.repairError.*`（卡片按 code 取），不在 `backend.*`
    "dependency_impact_changed": "engine.repairError.dependency_impact_changed",
    # Origin 导入拒绝的原因码：单独一句做法，`originRefusalHint` / `backendCodeMsg` 按 reasons 取
    "origin_automatic_bins": "originRefusal.automaticBins",
}

#: 模块（相对 src/tavotto）→ (理由, [码])。理由写**为什么到不了界面**，不写「没人用」。
INTERNAL: dict[str, tuple[str, list[str]]] = {
    "rchart/ranges.py": (
        "误差棒的读取只由尚未接入界面的 R 图表文档执行",
        ["r_interval_style"],
    ),
    "rchart/labels.py": (
        "柱上文字的排版与裁切检查只由试验中的 R 图表文档返回，尚无产品入口",
        ["r_label_clipped", "r_label_layout"],
    ),
    "rchart/layers.py": (
        "R 通用分派器拒绝未登记的几何，图表文档尚无产品入口",
        ["r_geometry_unrecognised"],
    ),
    "chartdoc.py": (
        "统一图表文档（试验）：还没有界面与接口调用它，接产品时再配文案",
        ["chart_text_off_page"],
    ),
    "chartdoc_r.py": (
        "统一图表文档（试验）：还没有界面与接口调用它，接产品时再配文案",
        ["r_font_unavailable"],
    ),
    "mchart/build.py": (
        "统一图表文档（试验）：还没有界面与接口调用它，接产品时再配文案",
        ["chart_font_unavailable", "matlab_background_white"],
    ),
    "chartdoc_matlab.py": (
        "统一图表文档（试验）：还没有界面与接口调用它，接产品时再配文案",
        ["matlab_edge_marks_shown"],
    ),
    "mchart/paint.py": (
        "逐图元核对的差异类别，只进拒绝原因的诊断参数",
        ["page_size", "picture"],
    ),
    "mchart/fit.py": (
        "逐图元核对的差异类别，只进拒绝原因的诊断参数",
        ["text_outside", "text_overlap"],
    ),
    "mchart/layers.py": (
        "逐图元核对的差异类别，只进拒绝原因的诊断参数",
        ["layer_mismatch"],
    ),
    "engine/opju.py": (
        "Origin 导入拒绝的原因码：没有验证过「恢复默认即可打开」，界面走 origin_import_unsupported 通用句，英文原因进「详情」",
        ["origin_plot_settings"],
    ),
    "engine/originchart.py": (
        "Origin 导入拒绝的原因码：没有验证过「恢复默认即可打开」，界面走 origin_import_unsupported 通用句，英文原因进「详情」",
        [
            "origin_image_legend_entry",
            "origin_key_caption",
            "origin_key_layout",
            "origin_key_rotation",
            "origin_key_wrapped_name",
            "origin_scale_title",
        ],
    ),
    "engine/origingroupstyle.py": (
        "Origin 导入拒绝的原因码：没有验证过「恢复默认即可打开」，界面走 origin_import_unsupported 通用句，英文原因进「详情」",
        ["origin_symbol_colour_binding"],
    ),
    "engine/originmatrix.py": (
        "Origin 导入拒绝的原因码：没有验证过「恢复默认即可打开」，界面走 origin_import_unsupported 通用句，英文原因进「详情」",
        ["origin_matrix_settings", "origin_scale_title"],
    ),
    "engine/agent_runner/loop.py": (
        "内置 Agent 的工具调用结果：作为 tool result 回给模型，不经 HTTP 错误体、不进界面",
        ["bad_arguments", "tool_crashed", "unknown_tool"],
    ),
    "engine/agentsend.py": (
        "`tavotto_feedback` 的发送结果字典：只回给 AI 编辑器里的模型（MCP 工具结果），不经 HTTP 错误体、不进应用界面",
        ["bundle_changed"],
    ),
    "engine/agenttools/suggesttools.py": (
        "内置助手建议组的工具结果：回给模型，不经 HTTP 错误体、不进界面",
        ["bad_todos"],
    ),
    "engine/bridge.py": (
        "native bridge 的进程间控制通道（BridgeError）：由 nativesession 折成 `native_*` 稳定码（有文案）后才到界面",
        [
            "bridge_child_exited",
            "bridge_closed",
            "bridge_connect_timeout",
            "bridge_desync",
            "bridge_not_started",
            "bridge_timeout",
        ],
    ),
    "engine/cli.py": (
        "`tavotto` 命令行子命令的 JSON / 终端输出（manifest / migrate / 自检），只有终端里的人读",
        [
            "bad_manifest_action",
            "bad_migrate_action",
            "bundle_dir_renamed",
            "bundled_cli_missing",
            "magplot_data_found",
            "manifest_write_failed",
        ],
    ),
    "engine/fixsession.py": (
        "AI 修复会话的内部事件：approval_timeout 只进执行追踪 Span 的 error_code，loop_nudge 是回给模型的提示",
        ["approval_timeout", "loop_nudge"],
    ),
    "engine/fixtools/executors.py": (
        "AI 修复工具的执行结果：回给模型 / 由修复卡按 outcome 路由，不是 HTTP 错误体",
        ["env_busy", "executor_bad_result"],
    ),
    "engine/fixtools/readscope.py": (
        "AI 读文件工具的拒绝原因：作为 tool result 回给模型",
        ["not_a_file"],
    ),
    "engine/fixverification.py": (
        "修复应用后的验证结论：并进修复报告 outcome，由 `lib/preparationText` 按 outcome.kind 说话",
        [
            "application_not_runnable",
            "application_run_failed",
            "application_run_not_claimed",
            "environment_not_selected",
            "needs_approval",
        ],
    ),
    "engine/siwc_auth.py": (
        '`RefreshError("network")` 由 ai_connections 折成 `ai_siwc_token_unavailable`（有文案）',
        ["network"],
    ),
    "engine/siwc_login.py": (
        "同上：登录失败的闭集原因（`siwc_login_failed` 带 reason，前端按它挑句子）",
        ["network", "server"],
    ),
    "engine/siwc_store.py": ("同上：刷新令牌失败折成 `ai_siwc_token_unavailable`", ["network"]),
    "engine/projscan.py": (
        "项目扫描结果的 `outcome.code`：状态枚举，界面按 outcome.kind 说话（`lib/readinessText`），不显示码",
        ["project_scan_failed", "scan_incomplete"],
    ),
    "engine/prepsession.py": (
        "准备会话的 `outcome.code`：由 `lib/preparationText` 路由到准备卡自己的文案",
        ["attempt_expired", "registration_failed"],
    ),
    "engine/pool.py": (
        "worker 池内部：`no_worker_python` 由 api.ts 的渲染环境卡处理（有专门路径）；`unknown_stem` 多数时候池内重试消化，极少数会以中文原文露出——另案，见待定清单",
        ["no_worker_python", "unknown_stem"],
    ),
    "engine/nativeedit.py": (
        "R 捕获图导出的调用方错误（越界 dpi / 不支持的格式）：前端只提供受支持的格式与范围，到不了界面",
        ["bad_dpi", "bad_format", "preview_failed"],
    ),
    "engine/hostconnect.py": (
        "「接入 AI 编辑器」同步行的 error_code：设置页按行状态 + 详情显示，不走错误体文案",
        ["sync_failed"],
    ),
    "engine/handoff.py": (
        "`tavotto open` 的交接结果（HandoffError / 结果 dict）：终端与 Codex 工具回包读，桌面界面不展示",
        ["bad_launch_mode", "launch_timeout", "sandboxed_launch"],
    ),
    "engine/figsession.py": (
        "图会话的 `svg_error` 子字段：前端不读它（SVG 导出失败由导出管线自己的码说话）",
        ["svg_export_failed", "svg_text_export_failed"],
    ),
    "engine/chartprocess.py": (
        "图表子进程的请求校验（WorkerError 英文消息）：前端发的请求结构固定，只在内部故障时才会以 500 / 503 露出原文——另案，见待定清单",
        ["svg_scaffold_invalid"],
    ),
    "engine/layoutannotate.py": (
        "画布标注 Agent 工具的 errors 列表：回给模型，修改方案卡自己有文案（changePlanModel）",
        ["anchor_unresolvable", "checks_failed", "scene_stale"],
    ),
    "engine/fixhost.py": (
        "宿主修复（tavotto_fix）的工具调用结果：只在 MCP 回包里给宿主模型（不给的工具带 next），桌面界面不经过",
        ["bad_arguments", "tool_unavailable"],
    ),
    "engine/layoutexport.py": (
        "插件整页导出的 refusals 条目码与内部 LayoutExportError：只在 MCP 回包里给宿主模型，桥折成 `layout_export_unfaithful`（带 next），桌面界面不经过",
        ["panel", "unfaithful"],
    ),
    "engine/vectoredit.py": ("矢量编辑 Agent 工具的 errors 列表：回给模型", ["checks_failed"]),
    "engine/vectorplan.py": (
        "矢量方案的拒绝原因：修改方案卡自己有文案（`ai:changePlan.*`，changePlanModel 路由）",
        ["selection_too_large", "too_many_steps"],
    ),
    "engine/drawdetail.py": (
        "方案卡「未改动」清单里的一行，不是错误体：文案在 `ai:changePlan.unhandled.vector.detail_missing_*`（changePlanModel 按码挑）",
        ["detail_missing"],
    ),
    "engine/mechanism.py": (
        "已撤掉的图元清单：只回给还在用旧插件的宿主（catalog_view），不上界面",
        ["retired"],
    ),
    "engine/drawhost.py": (
        "宿主插件「从零画整张机理图」（Pro）的结构化结果，只回给 Agent（`message` 与 `learn_more` 一并给出），桌面不经这里",
        {"pro_required"},
    ),
    "engine/layoutarrangeapply.py": (
        "一键排版应用的 Pro 门：前端转成授权灰态，不展示文案",
        ["pro_required"],
    ),
    "engine/drawingsession.py": (
        "绘图 Agent 的预算用尽：回给模型的 tool result",
        ["drawing_budget_exhausted"],
    ),
    "engine/journalfacts_remote.py": (
        '远程期刊目录的 `RemoteCatalogError("disabled")`：开关关着时调用方静默跳过，不出界面',
        ["disabled"],
    ),
    "engine/browser_imports.py": (
        "浏览器 playground 的 import 扫描结果：语法错误由 playground 自己的诊断面板显示",
        ["syntax_error"],
    ),
    "engine/scanbudget.py": (
        "扫描预算的汇总行 code：由 `workspace:` 的 issue 摘要按条数说话，不显示码",
        ["more_issues"],
    ),
    "engine/quicklayout.py": (
        "一键排版方案的 notes：前端 `quickLayoutActions` 按码挑自己的说明，不是错误体",
        [
            "columns_reduced",
            "equal_aspect",
            "in_figure",
            "label_offset_varied",
            "spec_not_fixed",
        ],
    ),
    "rchart/scripts.py": (
        "R 脚本的选择、图形设备与编码只由试验中的图表文档返回，尚未接入产品界面",
        ["r_figure_choice", "r_figure_index", "r_graphics_device_unsupported", "r_script_encoding"],
    ),
}


@functools.cache
def _all_declared() -> dict[str, frozenset[str]]:
    """模块（相对 src/tavotto）→ 它里面的字面量码。整棵树只扫一次，结果只留码（字符串）。

    **扫完清掉 `_source_tree` 的缓存**：它是 `@cache` 的，按全文缓存 AST；这里过一遍
    src/tavotto 的全部源码，不清的话几百个文件的 AST（app.py 一份就上百万个节点）会在
    同一个 pytest 进程里一直留着，之后每次完整 GC 都要把它们走一遍——同片后面按
    CPU 时间计的 svgimport 预算用例因此超时（#2830 合并组两次红在 backend-fast 第 2 片）。
    """
    out: dict[str, frozenset[str]] = {}
    try:
        for path in sorted(SRC.rglob("*.py")):
            text = path.read_text(encoding="utf-8")
            codes = _declared_codes(text)
            if codes:
                out[path.relative_to(SRC).as_posix()] = frozenset(codes)
    finally:
        _source_tree.cache_clear()
    return out


def _backend_codes(locale: str) -> set[str]:
    return set(_errors(locale).get("backend", {}))


def _has_key(locale: str, dotted: str) -> bool:
    node: object = _errors(locale)
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return False
        node = node[part]
    return isinstance(node, str) and bool(node.strip())


def _internal_by_module() -> dict[str, set[str]]:
    return {mod: set(codes) for mod, (_why, codes) in INTERNAL.items()}


def test_the_scan_is_live():
    """尺子自检：扫得到已知的码、已知的内部码，且比 `_SOURCE_FILES` 那一份宽得多。"""
    declared = _all_declared()
    flat = set().union(*declared.values())
    assert "no_project" in flat and "update_check_failed" in flat
    assert "tool_crashed" in declared["engine/agent_runner/loop.py"]
    assert len(declared) >= 50, f"只扫到 {len(declared)} 个模块——判据坏了"


def test_every_declared_code_is_accounted_for():
    declared = _all_declared()
    internal = _internal_by_module()
    zh, en = _backend_codes("zh-CN"), _backend_codes("en-US")
    unaccounted: dict[str, list[str]] = {}
    for mod, codes in declared.items():
        for code in sorted(codes):
            if code in zh and code in en:
                continue
            if code in TEXT_ELSEWHERE or code in NON_UI_CODES:
                continue
            if code in internal.get(mod, set()):
                continue
            unaccounted.setdefault(mod, []).append(code)
    assert not unaccounted, (
        "这些后端码没有界面文案、也没有登记为「到不了界面」。要么在 errors.json 加 `backend.<code>`"
        "（中英文，并进 test_error_codes.USER_VISIBLE_CODES），要么在 INTERNAL 里写明理由：\n"
        + json.dumps(unaccounted, ensure_ascii=False, indent=1)
    )


@pytest.mark.parametrize("mod", sorted(INTERNAL))
def test_every_internal_entry_is_still_true(mod: str):
    """豁免不许过期：码必须仍在该模块里被声明，且还没有 `backend.*` 文案。"""
    why, codes = INTERNAL[mod]
    assert why.strip(), f"{mod} 的豁免没有理由"
    declared = _all_declared().get(mod, set())
    zh = _backend_codes("zh-CN")
    gone = [c for c in codes if c not in declared]
    assert not gone, f"{mod} 里已经没有这些码了，删掉这条豁免：{gone}"
    texted = [c for c in codes if c in zh]
    assert not texted, f"{mod} 的这些码已经有 backend.* 文案了，不再是「到不了界面」：{texted}"


@pytest.mark.parametrize("locale", ["zh-CN", "en-US"])
def test_text_elsewhere_keys_exist(locale: str):
    missing = [f"{c} → {k}" for c, k in TEXT_ELSEWHERE.items() if not _has_key(locale, k)]
    assert not missing, f"{locale} 的 errors.json 缺这些键：{missing}"
