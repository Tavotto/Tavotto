"""宿主同组工具合并成一个带 `mode` 的工具（ADR 0248 §二、第 12 期）。

盯四件事：对外只有新名字；新旧两种叫法走到同一个处理函数、同一份入参；旧名字照常执行且回包点名换了名；
合并没有放宽任何东西（两步确认、按名字判的遥测范围、各 `mode` 自己的必填与可收参数）。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "codex-plugin" / "mcp"))

from tavotto_mcp import bridge, merged, nextstep, server, usage  # noqa: E402

PAIRS = [(w, m, old) for w, (_t, _h, modes) in merged.GROUPS.items() for m, old in modes.items()]


@pytest.fixture
def seen(monkeypatch):
    """把合并工具的处理函数全换成记录器：不碰引擎，只看转到了哪、带了什么。"""
    calls: list[tuple[str, dict]] = []

    def recorder(inner):
        def run(args):
            calls.append((inner, dict(args)))
            return {"content": [{"type": "text", "text": "ok"}], "structuredContent": {"ok": True}}

        return run

    for _w, _m, old in PAIRS:
        monkeypatch.setitem(server.HANDLERS, old, recorder(old))
    for gate in ("review_share_available", "review_feedback_available"):
        monkeypatch.setattr(bridge, gate, lambda: True)
    return calls


def _schema(old: str) -> dict:
    return next(t for t in server._inner_tools() if t["name"] == old)["inputSchema"]  # noqa: SLF001


def _args(old: str) -> dict:
    return {k: f"<{k}>" for k in _schema(old).get("required") or ()}


def test_only_the_merged_names_are_listed(seen):
    names = [t["name"] for t in server._tools()]  # noqa: SLF001
    assert len(names) == len(set(names))
    assert set(merged.GROUPS) <= set(names) and not set(merged.OLD_NAMES) & set(names)


@pytest.mark.parametrize(("wire", "mode", "old"), PAIRS)
def test_new_and_old_names_reach_the_same_handler_with_the_same_arguments(seen, wire, mode, old):
    args = _args(old)
    new = server.call_tool(wire, {"mode": mode, **args})
    legacy = server.call_tool(old, dict(args))
    assert seen == [(old, args), (old, args)]  # `mode` 不漏给处理函数
    assert "deprecated_tool_name" not in new["structuredContent"]
    if old in server.EXACT_BUDGET_TOOLS:
        assert "deprecated_tool_name" not in legacy["structuredContent"]
    else:
        assert legacy["structuredContent"]["deprecated_tool_name"] == {
            "old": old,
            "use": wire,
            "mode": mode,
        }


@pytest.mark.parametrize("args", [{}, {"mode": "nope"}, {"mode": 3}, {"mode": None}])
def test_a_missing_or_unknown_mode_runs_nothing_and_lists_the_choices(seen, args):
    res = server.call_tool("tavotto_layout_edit", args)
    body = res["structuredContent"]
    assert res["isError"] is True and body["code"] == "tool_mode_invalid"
    assert body["modes"] == ["plan", "apply"] and not seen


def test_each_mode_keeps_its_own_required_and_accepted_arguments(seen):
    """并集 schema 挡不住这两种：apply 少 `echo_digest`；给 apply 传改过的 `env_set`（静默忽略 = 用户以为生效了）。"""
    res = server.call_tool("tavotto_run_settings", {"mode": "apply", "project_path": "/p"})
    assert res["structuredContent"]["missing"] == ["echo_digest"]
    res = server.call_tool(
        "tavotto_run_settings",
        {"mode": "apply", "project_path": "/p", "echo_digest": "d", "env_set": {"A": "1"}},
    )
    assert res["isError"] is True and res["structuredContent"]["unknown"] == ["env_set"]
    assert res["structuredContent"]["code"] == "tool_mode_arguments" and not seen


def test_the_merged_schema_covers_every_mode_and_requires_only_the_common_part(seen):
    listed = {t["name"]: t["inputSchema"] for t in server._tools()}  # noqa: SLF001
    for wire, (_t, _h, modes) in merged.GROUPS.items():
        schema = listed[wire]
        inner = [_schema(old) for old in modes.values()]
        assert set(schema["properties"]) == {"mode"}.union(*(s["properties"] for s in inner))
        common = set.intersection(*(set(s.get("required") or ()) for s in inner))
        assert set(schema["required"]) == {"mode"} | common
        assert schema["additionalProperties"] is False


def test_modes_behind_a_closed_switch_are_not_offered(monkeypatch):
    monkeypatch.setattr(bridge, "review_share_available", lambda: False)
    monkeypatch.setattr(bridge, "review_feedback_available", lambda: True)
    tool = next(t for t in server._tools() if t["name"] == "tavotto_review_link")  # noqa: SLF001
    assert tool["inputSchema"]["properties"]["mode"]["enum"] == ["feedback", "reply", "resolve"]
    assert "mode=share" not in tool["description"].split("mode=feedback")[0]


def test_merging_does_not_widen_what_is_counted(seen, monkeypatch):
    """用量闭集登记的是合并前的名字（用户同意的范围）：期刊列表照旧计、期刊事实照旧一条都不计。"""
    events: list[dict] = []
    monkeypatch.setattr(bridge, "note_tool_call", events.append)
    srv = server.Server(conn=object())
    srv._call_tool_counted("tavotto_journals", {"mode": "facts", "query": "x"})  # noqa: SLF001
    assert events == []
    srv._call_tool_counted("tavotto_journals", {"mode": "list"})  # noqa: SLF001
    srv._call_tool_counted("tavotto_review_link", {"mode": "nope"})  # noqa: SLF001
    assert [e["tool"] for e in events] == ["tavotto_list_journals", "other"]
    assert not set(merged.GROUPS) & set(usage.TOOLS)


def test_next_steps_are_written_with_the_public_name():
    step = nextstep.tool_step("tavotto_layout_edit_plan", {"layout": "a"}, "w")
    assert step == {
        "tool": "tavotto_layout_edit",
        "args": {"mode": "plan", "layout": "a"},
        "why": "w",
    }
    assert nextstep.tool_step("tavotto_export", {}, "w")["tool"] == "tavotto_export"


def test_no_agent_facing_text_still_teaches_an_old_name(seen):
    """工具说明、参数说明、开场说明里都不许再出现旧名字：下一个次版本它们就没了。"""
    import json

    text = json.dumps(server._tools(), ensure_ascii=False)  # noqa: SLF001
    text += server.Server(conn=object()).dispatch("initialize", {"protocolVersion": "2025-06-18"})[
        "instructions"
    ]
    skill = Path(__file__).resolve().parent.parent / "codex-plugin" / "skills"
    text += "".join(p.read_text(encoding="utf-8") for p in sorted(skill.rglob("*.md")))
    assert not [old for old in merged.OLD_NAMES if old in text]


def test_the_opening_instructions_say_which_tool_sends_a_figure_to_someone():
    """不少宿主先只给模型看工具名字；「发给导师看看」曾因此走了导出（2026-12-24 真模型评测 c08，两遍都错）。"""
    text = server.Server(conn=object()).dispatch("initialize", {"protocolVersion": "2025-06-18"})[
        "instructions"
    ]
    sentence = next(s for s in text.split("。") if "发给导师" in s)
    assert "tavotto_review_link mode=share" in sentence and "用户同意才发" in sentence
