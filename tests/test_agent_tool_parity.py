"""Agent 工具目录对拍（ADR 0248 第 0 期）。

`engine/agenttools/catalog.py` 是三处工具定义（宿主 MCP `_tools()`、内置 runner 四套 Toolset + fix-mcp 转换模式、
`fixtools.REGISTRY`）的登记簿。这里盯三件事：

* 目录与真实产出逐名对拍：任何一处多了或少了即红（新加工具忘了进目录、目录里留着已删的工具）；
* 每个工具要么两条路线都有（`pair`），要么在 `EXCLUDED` / `LOOP_NATIVE` / `KNOWN_GAPS` 之一里；
* 这三个集合互不交叠、不含目录外的名字。

fixture 一律放 tmp_path；HOME / 数据目录 / 配置目录由 conftest 隔离，这里不读本机真实配置。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "codex-plugin" / "mcp"))

from tavotto.engine import fixmcp, fixtools  # noqa: E402
from tavotto.engine.agent_runner import (
    data_figure_tools as dft,  # noqa: E402
    prepare_tools as pt,  # noqa: E402
    tools as rt,  # noqa: E402
)
from tavotto.engine.agenttools import catalog as C  # noqa: E402
from tavotto_mcp import bridge, server  # noqa: E402

# --------------------------------------------------------------------------- 真实产出
#: 目录里的条件组 → `bridge` 里决定它出不出现的开关函数。测试进程里有几个（审阅、报期刊线索）被 conftest 硬关，
#: 所以这里把全部开关显式打开：对拍盯的是「全开时宿主一共有哪些工具」，不随本机 / CI 的环境变。
_HOST_GATE_FUNCS = {
    "journals": "journal_catalog_enabled",
    "fix_to_journal": "fix_to_journal_available",
    "journal_report": "journal_report_available",
    "review_share": "review_share_available",
    "review_feedback": "review_feedback_available",
    "layout_annotate": "layout_annotate_available",
    "layout_story": "layout_story_available",
    "layout_arrange": "layout_arrange_available",
    "layout_edit": "layout_edit_available",
    "layout_render": "layout_render_available",
    "layout_export": "layout_export_available",
    "reference": "reference_available",
    "suggest": "suggest_available",
    "run_settings": "run_settings_available",
    "data_figure": "data_figure_available",
}


def _set_gates(monkeypatch, on: bool, only: str | None = None) -> None:
    for gate, fn in _HOST_GATE_FUNCS.items():
        if only is None or gate == only:
            monkeypatch.setattr(bridge, fn, lambda: on)


def _host_names() -> list[str]:
    return [t["name"] for t in server._tools()]  # noqa: SLF001


def _runner_names(tmp_path: Path) -> dict[str, list[str]]:
    """四套 Toolset 在最小合法输入下的 `tools()` 名字（顺序即产出顺序）。"""
    (tmp_path / "fig.py").write_text("print(1)\n", encoding="utf-8")
    (tmp_path / "raw.csv").write_text("a,b\n1,2\n", encoding="utf-8")

    def env(task: str, **kw) -> rt.RunEnvelope:
        return rt.RunEnvelope(task_type=task, cwd=tmp_path, instruction="x", **kw)

    figure = rt.FigureEditToolset().tools(env("figure_edit", target="fig.py"))
    convert = rt.ConvertToEditableToolset().tools(
        env("convert_to_editable", target="fig.py", output="fig_matplotlib.py")
    )
    data_hooks = dft.DataFigureHooks(
        inspect=lambda folder: dft.HookReply(True, "{}"), propose=lambda args: None
    )
    data = dft.DataFigureToolset().tools(env("data_figure_chat", target="", hooks=data_hooks))
    prepare_hooks = pt.PrepareHooks(
        sources={"raw.csv": pt.Source("raw.csv", str(tmp_path / "raw.csv"), 8)},
        run_script=lambda args: pt.HookReply(True, ""),
        check=lambda: (True, ""),
    )
    prepare = pt.DataPrepareToolset().tools(env("data_prepare", target="", hooks=prepare_hooks))
    return {
        "figure_edit": [t.name for t in figure],
        "convert_to_editable": [t.name for t in convert],
        "data_figure_chat": [t.name for t in data],
        "data_prepare": [t.name for t in prepare],
    }


def _catalog_names(route: str, task: str | None = None) -> list[str]:
    return [s.wire_name for s in C.specs(route, task)]


def _assert_same(label: str, catalog: list[str], actual: list[str]) -> None:
    assert len(catalog) == len(set(catalog)), f"{label}: 目录里有重名 {catalog}"
    assert len(actual) == len(set(actual)), f"{label}: 真实产出里有重名 {actual}"
    missing = sorted(set(actual) - set(catalog))
    extra = sorted(set(catalog) - set(actual))
    assert not missing and not extra, (
        f"{label}: 目录漏登 {missing}；目录里多出（真实产出没有）{extra}"
    )


# --------------------------------------------------------------------------- (a) 逐名对拍
def test_host_mcp_tools_match_the_catalog(monkeypatch):
    _set_gates(monkeypatch, True)
    _assert_same("宿主 MCP", _catalog_names(C.HOST), _host_names())


def test_host_gates_in_the_catalog_are_the_real_switches(monkeypatch):
    """目录里写的条件组必须真是那个开关：全关只剩无条件的工具；单关某一组，该组的工具都消失。"""
    host = C.specs(C.HOST)
    assert {s.gate for s in host} - {""} <= set(_HOST_GATE_FUNCS)
    _set_gates(monkeypatch, False)
    assert set(_host_names()) == {s.wire_name for s in host if not s.gate}
    for gate in sorted({s.gate for s in host} - {""}):
        _set_gates(monkeypatch, True)
        _set_gates(monkeypatch, False, only=gate)
        gone = {s.wire_name for s in host if s.gate == gate}
        assert not gone & set(_host_names()), (
            f"关掉 {gate} 之后这些工具还在: {gone & set(_host_names())}"
        )


@pytest.mark.parametrize(
    "task", ["figure_edit", "convert_to_editable", "data_figure_chat", "data_prepare"]
)
def test_runner_toolsets_match_the_catalog(task, tmp_path):
    _assert_same(f"内置 {task}", _catalog_names(C.BUILTIN, task), _runner_names(tmp_path)[task])


def test_fix_registry_matches_the_catalog_names_and_tiers():
    _assert_same("fixtools.REGISTRY", _catalog_names(C.BUILTIN, "fix"), list(fixtools.REGISTRY))
    for s in C.specs(C.BUILTIN, "fix"):
        assert s.tier == fixtools.REGISTRY[s.name].tier, f"{s.key}: 档与 REGISTRY 不一致"
    # R 修复会话专属工具与条件组 r_session 一致
    r_only = {s.name for s in C.specs(C.BUILTIN, "fix") if s.gate == "r_session"}
    assert r_only == set(fixtools.base.R_ONLY_TOOLS)


def test_fix_convert_mode_tool_matches_the_catalog():
    _assert_same(
        "fix-mcp 转换模式", _catalog_names(C.BUILTIN, "fix_convert"), [fixmcp.CONVERT_TOOL_NAME]
    )


def test_catalog_counts_are_the_documented_ones():
    """ADR 0248 §问题 的清点：宿主 45（第 1 期加整页预检 / 导出）；内置 figure_edit 6 / convert 8 / data_figure 3 / data_prepare 10；修复 44；转换模式 1。"""
    assert len(C.specs(C.HOST)) == 45
    by_task = {t: len(C.specs(C.BUILTIN, t)) for t in C.TASKS}
    assert by_task == {
        "figure_edit": 6,
        "convert_to_editable": 8,
        "data_figure_chat": 3,
        "data_prepare": 10,
        "fix": 44,
        "fix_convert": 1,
    }


# --------------------------------------------------------------------------- 目录自身的形状
def test_catalog_entries_are_well_formed():
    keys = [s.key for s in C.CATALOG]
    assert len(keys) == len(set(keys))
    for s in C.CATALOG:
        assert s.route in (C.HOST, C.BUILTIN), s.key
        assert s.group in C.GROUPS, f"{s.key}: 未知组 {s.group}"
        assert s.tier in C.TIERS, f"{s.key}: 未知档 {s.tier}"
        assert s.gate in C.GATES, f"{s.key}: 未知条件组 {s.gate}"
        assert s.impl, s.key
        if s.route == C.HOST:
            assert s.task == "" and s.wire_name == C.HOST_PREFIX + s.name, s.key
            assert s.key == f"host:{s.wire_name}"
        else:
            assert s.task in C.TASKS and s.wire_name == s.name, s.key
            assert s.key == f"builtin:{s.task}:{s.name}"


def test_pairs_are_symmetric_and_cross_routes():
    for s in C.CATALOG:
        if not s.pair:
            continue
        other = C.BY_KEY[s.pair]  # 指向目录外的 key 直接 KeyError = 红
        assert other.route != s.route, f"{s.key} 与 {s.pair} 在同一条路线"
        assert other.pair == s.key, f"{s.key} ↔ {s.pair} 不对称"
        assert other.group == s.group, f"{s.key} 与 {s.pair} 不同组"


# --------------------------------------------------------------------------- (b) 每个工具要么两条路线都有，要么有说法
def test_every_tool_is_paired_or_accounted_for():
    accounted = set(C.EXCLUDED) | set(C.LOOP_NATIVE) | set(C.KNOWN_GAPS)
    loose = sorted(s.key for s in C.CATALOG if not s.pair and s.key not in accounted)
    assert not loose, (
        "这些工具只在一条路线有，却不在 EXCLUDED / LOOP_NATIVE / KNOWN_GAPS 里（要么补另一条路线并填 pair，要么登记原因）: "
        f"{loose}"
    )


def test_paired_tools_are_not_also_listed_as_gaps():
    both = sorted(s.key for s in C.CATALOG if s.pair and s.key in _all_accounted())
    assert not both, (
        f"已有 pair 的工具不该再留在 EXCLUDED / LOOP_NATIVE / KNOWN_GAPS（补齐就删一行）: {both}"
    )


def _all_accounted() -> set[str]:
    return set(C.EXCLUDED) | set(C.LOOP_NATIVE) | set(C.KNOWN_GAPS)


# --------------------------------------------------------------------------- (c) 三个集合互不交叠、不含目录外的名字
def test_excluded_loop_native_and_gaps_are_disjoint_and_inside_the_catalog():
    sets = {
        "EXCLUDED": set(C.EXCLUDED),
        "LOOP_NATIVE": set(C.LOOP_NATIVE),
        "KNOWN_GAPS": set(C.KNOWN_GAPS),
    }
    names = list(sets)
    for i, a in enumerate(names):
        assert not sets[a] - set(C.BY_KEY), f"{a} 含目录外的名字: {sorted(sets[a] - set(C.BY_KEY))}"
        for b in names[i + 1 :]:
            assert not sets[a] & sets[b], f"{a} 与 {b} 交叠: {sorted(sets[a] & sets[b])}"


def test_excluded_has_exactly_the_four_adr_items_each_with_a_reason():
    """ADR §五：内置不给 health / guide / refresh_project；宿主不给 pick_file、propose_fix 改 ask_user。
    ADR 写「四项」把 health / guide 并作一项，条目上是五个名字。"""
    assert set(C.EXCLUDED) == {
        "host:tavotto_health",
        "host:tavotto_guide",
        "host:tavotto_refresh_project",
        "builtin:fix:pick_file",
        "builtin:fix:propose_fix",
    }
    assert all(len(r) >= 8 for r in C.EXCLUDED.values())


def test_gaps_name_a_phase_and_the_missing_route():
    assert set(C.GAP_MISSING_ROUTE) == set(C.KNOWN_GAPS)
    for key, phase in C.KNOWN_GAPS.items():
        assert phase.isdigit() and 0 <= int(phase) <= 13, f"{key}: 期号 {phase!r}"
        spec = C.BY_KEY[key]
        missing = C.BUILTIN if spec.route == C.HOST else C.HOST
        assert C.GAP_MISSING_ROUTE[key] == missing, key


def test_planned_tools_do_not_collide_with_existing_names():
    existing = {s.wire_name for s in C.CATALOG}
    for phase, names in C.PLANNED_TOOLS.items():
        assert phase.isdigit()
        assert not set(names) & existing, (
            f"第 {phase} 期的新工具已经在目录里了，从 PLANNED_TOOLS 删掉"
        )
