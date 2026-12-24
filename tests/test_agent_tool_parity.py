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
from tavotto_mcp import bridge, merged, server  # noqa: E402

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
    "layout_draw": "layout_draw_available",
    "layout_render": "layout_render_available",
    "layout_export": "layout_export_available",
    "reference": "reference_available",
    "suggest": "suggest_available",
    "run_settings": "run_settings_available",
    "data_figure": "data_figure_available",
    "fix_host": "fix_host_available",
    "versions": "versions_available",
    "project_journal": "project_journal_available",
    "project_overview": "project_overview_available",
    "palette": "palette_available",
    "convert_host": "convert_host_available",
    "feedback": "feedback_available",
    "data_prepare": "data_prepare_available",
}


#: 全部宿主工具，一行一个、按字母序；行尾是引入它的 ADR 0248 期号（没写的是第 0 期清点时已有）。
#: 不写总数：总数是所有新工具 PR 都要改的同一行，合入一个其余全冲突，而且一增一减查不出来。
HOST_TOOLS = (
    "tavotto_apply_overrides",
    "tavotto_close_session",
    "tavotto_convert",  # 第 3 期
    "tavotto_data_commit",
    "tavotto_data_inspect",
    "tavotto_data_layout",  # ADR 0249 第 3 期
    "tavotto_data_prepare",  # 第 7 期
    "tavotto_data_propose",
    "tavotto_export",
    "tavotto_feedback",  # 第 11 期
    "tavotto_fix",  # 第 2 期
    "tavotto_fix_to_journal",
    "tavotto_guide",
    "tavotto_health",
    "tavotto_journals",  # 第 12 期合并
    "tavotto_layout_annotate",  # 第 12 期合并
    "tavotto_layout_arrange",  # 第 12 期合并
    "tavotto_layout_draw",  # 第 12 期合并
    "tavotto_layout_edit",  # 第 12 期合并
    "tavotto_layout_export",  # 第 1 期
    "tavotto_layout_preflight",  # 第 1 期
    "tavotto_layout_render",
    "tavotto_layout_scene",
    "tavotto_layout_story",
    "tavotto_make_journal_ready",
    "tavotto_normalize_figure",
    "tavotto_open_figure",
    "tavotto_palette",  # 第 5 期
    "tavotto_preflight",
    "tavotto_project",  # 第 9 期
    "tavotto_project_journal",  # 第 6 期
    "tavotto_reference",  # 第 12 期合并
    "tavotto_refresh_project",
    "tavotto_report_journal_issue",
    "tavotto_review_link",  # 第 12 期合并
    "tavotto_run_settings",  # 第 12 期合并
    "tavotto_session_state",
    "tavotto_suggest",  # 第 12 期合并
    "tavotto_verify_replay",
    "tavotto_versions",  # 第 4 期
)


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
    # 默认工具组：「按需取」的条目不在任务一开始发给模型的清单里（`tests/test_agent_ondemand.py` 盯它们）
    # 宿主合并成组的工具一个 `mode` 一条、共用对外名：按对外名去重（重名由 `test_host_merge_table_...` 盯）
    names = [s.wire_name for s in C.specs(route, task) if not s.on_demand]
    return list(dict.fromkeys(names)) if route == C.HOST else names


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
        # 按合并前的名字比：同一个工具的几个 mode 可以由不同的开关管（审阅的 share 与其余三个）
        gone = {f"{C.HOST_PREFIX}{s.name}" for s in host if s.gate == gate}
        left = gone & {t["name"] for t in server._inner_tools()}  # noqa: SLF001
        assert not left, f"关掉 {gate} 之后这些还在: {left}"
        listed = {(t["name"], m) for t in server._tools() for m in _modes(t)}  # noqa: SLF001
        assert not {(s.wire_name, s.mode) for s in host if s.gate == gate} & listed


def _modes(tool: dict) -> list[str]:
    """合并工具的 `mode` 取值；没合并的工具（含自带 `mode` 的第 2–11 期工具）按空串算。"""
    if tool["name"] not in merged.GROUPS:
        return [""]
    return tool["inputSchema"]["properties"]["mode"]["enum"]


def test_host_merge_table_in_the_catalog_matches_the_plugin(monkeypatch):
    """目录与插件各有一份合并表（插件要能配更早的引擎，不能从目录取）：两份逐条相等，且全开时每个 mode 都列得出来。"""
    plugin = {
        old.removeprefix(C.HOST_PREFIX): (wire.removeprefix(C.HOST_PREFIX), mode)
        for old, (wire, mode) in merged.OLD_NAMES.items()
    }
    assert plugin == C.HOST_MERGED
    _set_gates(monkeypatch, True)
    listed = {t["name"]: t for t in server._tools()}  # noqa: SLF001
    for wire, (_title, _head, modes) in merged.GROUPS.items():
        assert _modes(listed[wire]) == list(modes)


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


def test_catalog_inventory_is_the_documented_one():
    """宿主工具逐名写死；内置各任务只记个数（逐名对拍见上面的 `_assert_same`）。加工具 = 按字母序插一行。"""
    assert list(HOST_TOOLS) == sorted(set(HOST_TOOLS)), "HOST_TOOLS 要按字母序、不重名"
    _assert_same("宿主清单", list(HOST_TOOLS), _catalog_names(C.HOST))
    by_task = {t: len(C.specs(C.BUILTIN, t)) for t in C.TASKS}
    assert by_task == {
        "figure_edit": 34,
        "convert_to_editable": 8,
        "data_figure_chat": 3,
        "data_prepare": 11,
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
            public, mode = C.HOST_MERGED.get(s.name, (s.name, ""))
            assert s.task == "" and s.wire_name == C.HOST_PREFIX + public and s.mode == mode, s.key
            assert s.key == f"host:{C.HOST_PREFIX}{s.name}"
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
    accounted = _all_accounted() | {C.FIX_MERGED_HOST, C.CONVERT_HOST, C.PREPARE_HOST}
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
    return set(C.EXCLUDED) | set(C.LOOP_NATIVE) | set(C.KNOWN_GAPS) | set(C.VIA_MERGED)


# --------------------------------------------------------------------------- (c) 三个集合互不交叠、不含目录外的名字
def test_excluded_loop_native_and_gaps_are_disjoint_and_inside_the_catalog():
    sets = {
        "EXCLUDED": set(C.EXCLUDED),
        "LOOP_NATIVE": set(C.LOOP_NATIVE),
        "KNOWN_GAPS": set(C.KNOWN_GAPS),
        "VIA_MERGED": set(C.VIA_MERGED),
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
        # 第 13 期 C：应用建议由用户点卡完成
        "host:tavotto_suggest_apply",
        # 从零画整张机理图（Pro）：用用户自己连的模型，内置 AI 的额度不包含（ADR 0223 修订 2026-12-24）
        "host:tavotto_layout_draw_plan",
        "host:tavotto_layout_draw_apply",
    }
    assert all(len(r) >= 8 for r in C.EXCLUDED.values())


def test_partial_gaps_point_at_paired_tools():
    """两条路线都有、但内置少一部分能力的另记（`KNOWN_GAPS` 只收整个工具缺一边的）。"""
    for key, (phase, what) in C.PARTIAL_GAPS.items():
        assert C.BY_KEY[key].pair and phase.isdigit() and len(what) >= 8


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


# --------------------------------------------------------------------------- 合并成组：tavotto_fix 的 tool 模式 ↔ 内置 fix 工具（第 2 期）
def _host_session_tool_names(tmp_path, monkeypatch) -> set[str]:
    """真起一个宿主修复会话，取 `tavotto_fix` 的 tool 模式实际能调到（索引里列出且 `describe` 给得出说明）的工具名。"""
    from tavotto.engine import fixhost

    home = tmp_path / "home"
    proj = home / "proj"
    proj.mkdir(parents=True)
    cfg, data = tmp_path / "cfg", tmp_path / "data"
    cfg.mkdir()
    data.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("TAVOTTO_CONFIG_DIR", str(cfg))
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(data))
    (cfg / "config.json").write_bytes(b'{"ai": {"providers": []}}')
    (proj / "fig.py").write_text("import matplotlib\n", encoding="utf-8")
    fixhost.reset_for_tests()
    try:
        fix_id = fixhost.start(project_root=proj, script="fig.py", project_id="p1")["fix_id"]
        from tavotto.engine import fixsession

        s = fixsession.SESSIONS.session(fix_id, "p1")
        indexed = {r["name"] for r in fixhost.tool_index(s)}
        described = {d["name"] for d in fixhost.describe(s, sorted(fixtools.REGISTRY))}
        assert indexed == described, "索引与 describe 给出的工具名不一致"
        return indexed
    finally:
        fixhost.reset_for_tests()


def test_merged_fix_tool_mode_really_reaches_the_catalogued_tools(tmp_path, monkeypatch):
    """目录说「由 tavotto_fix 覆盖」的内置 fix 工具，宿主会话里必须真调得到；没覆盖的（扣下的、R 专属）必须真调不到。"""
    reachable = _host_session_tool_names(tmp_path, monkeypatch)
    covered = {C.BY_KEY[k].name for k in C.VIA_MERGED if C.VIA_MERGED[k] == C.FIX_MERGED_HOST}
    assert covered <= reachable, (
        f"目录登记为已覆盖、宿主会话却调不到: {sorted(covered - reachable)}"
    )
    fix_names = {s.name for s in C.specs(C.BUILTIN, "fix")}
    not_covered = {C.BY_KEY[k].name for k in C.KNOWN_GAPS if C.BY_KEY[k].task == "fix"}
    assert not not_covered & reachable, (
        f"目录说是缺口、宿主会话却调得到: {sorted(not_covered & reachable)}"
    )
    # 其余（EXCLUDED / LOOP_NATIVE）里能调到的只能是 propose_fix / ask_user / finish 这类走 next: ask_user / finish 模式的原语
    # `convert_script` 在宿主里由 `tavotto_convert` 覆盖（第 3 期）：修复会话里仍不给它本身（指向 tavotto_convert）
    rest = fix_names - covered - not_covered
    assert rest == {"pick_file", "propose_fix", "ask_user", "finish", "convert_script"}
    assert "pick_file" not in reachable and "convert_script" not in reachable


def test_merged_fix_mapping_points_at_the_host_tools():
    # 33 个走 tavotto_fix 的 tool 模式；convert_script（第 3 期）由 tavotto_convert 覆盖
    assert set(C.VIA_MERGED.values()) == {C.FIX_MERGED_HOST, C.CONVERT_HOST}
    assert C.FIX_MERGED_HOST in C.BY_KEY and C.CONVERT_HOST in C.BY_KEY
    assert all(C.BY_KEY[k].task == "fix" for k in C.VIA_MERGED)
    assert {C.BY_KEY[k].name for k, v in C.VIA_MERGED.items() if v == C.CONVERT_HOST} == {
        "convert_script"
    }
    # 补齐的数：44 个 fix 工具 = 已覆盖 + EXCLUDED 的 pick_file / propose_fix + LOOP_NATIVE 的 ask_user / finish + 缺口
    gaps = {k for k in C.KNOWN_GAPS if C.BY_KEY[k].task == "fix"}
    assert len(C.VIA_MERGED) == 34
    assert {C.BY_KEY[k].name: C.KNOWN_GAPS[k] for k in gaps} == {
        "prepare_diagnostics": "11",
        **{n: "8" for n in sorted(fixtools.base.R_ONLY_TOOLS)},
    }


def test_the_merged_host_tool_has_a_real_gate_and_the_top_tier():
    spec = C.BY_KEY[C.FIX_MERGED_HOST]
    assert spec.gate == "fix_host" and spec.group == "fix"
    # 档位 = 本工具能调到的需要两步确认的最高档：被它覆盖的工具里确有 user_env 档
    assert spec.tier == "user_env"
    assert any(C.BY_KEY[k].tier == "user_env" for k in C.VIA_MERGED)


def test_the_convert_host_tool_has_a_real_gate():
    spec = C.BY_KEY[C.CONVERT_HOST]
    assert spec.gate == "convert_host" and spec.group == "convert" and spec.tier == "tavotto"
    # 第 3 期的新工具名已从 PLANNED_TOOLS 移走（落地一个删一行）
    assert "3" not in C.PLANNED_TOOLS


def test_the_data_prepare_host_tool_has_a_real_gate():
    spec = C.BY_KEY[C.PREPARE_HOST]
    assert spec.gate == "data_prepare" and spec.group == "prepare" and spec.tier == "tavotto"
    assert "7" not in C.PLANNED_TOOLS  # 落地一个删一行
