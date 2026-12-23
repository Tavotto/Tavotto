"""逐调用请求预算的底层管道（ADR 0243 §五 16–19，第一期第 4 项）：网关下发的 `request_budget_micro`、执行器的花费上限、父进程的传递与结局字段。

判据的主语：执行器循环**发请求前**是否停手（`done.reason/detail` 与模型实际被调用的次数）、命令行里有没有 `--max-spend-micro`、
`plan_outcome` 带出的字段。没有调用方传上限时一切与从前一致（既有的预算 / 账本用例即证据）。
"""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from tavotto.engine import ai_agents, ai_bridge, hosted_ai, hosted_gateway
from tavotto.engine.agent_runner import loop, runner_cli, tools
from tavotto.engine.agent_runner.wires import RunnerFailure, ToolCall, Turn, Usage
from tests.test_changeplan_script import EDIT, _plan_run, bridge  # noqa: F401


# --------------------------------------------------------------------------- 网关下发
class _Resp:
    def __init__(self, obj):
        self.body = json.dumps(obj).encode()


_GRANT = {
    "task_id": "t",
    "task_token": "tvk_task_" + "a" * 40,
    "ceiling_micro": 5,
    "limits": {"max_turns": 24, "max_total_tokens": 200_000, "max_output_tokens": 8192},
}


@pytest.mark.parametrize(
    ("extra", "want"),
    [
        ({}, 0),  # 旧网关没有这个字段：不报错、不设
        ({"request_budget_micro": 0}, 0),
        ({"request_budget_micro": 120_000}, 120_000),
        ({"request_budget_micro": -1}, 0),
        ({"request_budget_micro": True}, 0),  # 布尔不是整数
        ({"request_budget_micro": 1.5}, 0),
        ({"request_budget_micro": "9"}, 0),
        ({"request_budget_micro": None}, 0),
    ],
)
def test_grant_request_budget_is_a_non_negative_int_or_zero(extra, want):
    grant = hosted_gateway._parse_grant(_Resp({**_GRANT, **extra}), "http://x")
    assert grant.request_budget_micro == want


@pytest.mark.parametrize(
    ("extra", "want"),
    [
        ({}, False),  # 旧网关 / 没配：不暂停
        ({"answer_blocks": "off"}, True),
        ({"answer_blocks": "on"}, False),
        ({"answer_blocks": True}, False),  # 只认字面的 "off"
        ({"answer_blocks": "OFF"}, False),
        ({"answer_blocks": None}, False),
    ],
)
def test_grant_answer_blocks_pause_is_only_the_literal_off(extra, want):
    """ADR 0245「看护」：网关下发的结构块暂停。"""
    grant = hosted_gateway._parse_grant(_Resp({**_GRANT, **extra}), "http://x")
    assert grant.answer_blocks_off is want


# --------------------------------------------------------------------------- 执行器循环
class ChargedModel:
    """每轮回一个读文件的工具调用，结算值按 `charged` 依次给（None = 网关没回结算头）；记录被调用的次数。"""

    def __init__(self, charged, *, end_after=None):
        self.charged = list(charged)
        self.calls = 0
        self.end_after = end_after

    def complete(self, **_kw):
        i = self.calls
        self.calls += 1
        charged = self.charged[i] if i < len(self.charged) else self.charged[-1]
        usage = Usage(input_tokens=10, output_tokens=5, charged_micro=charged)
        if self.end_after is not None and self.calls >= self.end_after:
            return Turn(text="done", usage=usage, stop="end")
        call = ToolCall(f"c{i}", "read_file", {"path": "fig.py"})
        return Turn(tool_calls=[call], usage=usage, stop="tool_use")


@pytest.fixture
def work(tmp_path) -> Path:
    d = tmp_path / "cand"
    d.mkdir()
    (d / "fig.py").write_text("import matplotlib\n", encoding="utf-8")
    return d


def _run(work, model, **limits):
    events: list[dict] = []
    env = tools.RunEnvelope(
        task_type="figure_edit",
        cwd=work,
        target="fig.py",
        instruction="x",
        limits=tools.Limits(**limits),
    )
    res = loop.run(model, tools.TOOLSETS["figure_edit"], env, events.append, None)
    return res, events


def test_under_the_cap_the_loop_keeps_going_and_finishes(work):
    model = ChargedModel([100], end_after=3)
    res, _ = _run(work, model, max_spend_micro=1000)
    assert res.ok and model.calls == 3
    assert res.ledger.charged_micro == 300 and not res.ledger.charged_unknown


def test_reaching_the_cap_stops_before_the_next_request(work):
    model = ChargedModel([400])
    res, events = _run(work, model, max_spend_micro=1000)
    # 400 → 800 → 1200（已超）：第三轮的结算让累计越线，**第四轮**请求不再发出
    assert (res.ok, res.reason, res.detail) == (False, "budget", "spend")
    assert model.calls == 3
    assert events[-1]["type"] == "done" and events[-1]["detail"] == "spend"


def test_exactly_reaching_the_cap_counts_as_reached(work):
    model = ChargedModel([500])
    res, _ = _run(work, model, max_spend_micro=1000)
    assert (res.reason, res.detail) == ("budget", "spend") and model.calls == 2


def test_a_zero_cap_never_sends_a_request(work):
    model = ChargedModel([1])
    res, _ = _run(work, model, max_spend_micro=0)
    assert (res.reason, res.detail) == ("budget", "spend") and model.calls == 0


def test_a_missing_settlement_header_stops_as_unsettled(work):
    model = ChargedModel([100, None])
    res, _ = _run(work, model, max_spend_micro=10_000)
    assert (res.reason, res.detail) == ("budget", "unsettled") and model.calls == 2
    assert res.ledger.charged_unknown


def test_without_a_cap_nothing_changes_even_with_unknown_or_huge_charges(work):
    model = ChargedModel([None], end_after=4)
    res, _ = _run(work, model)  # 不设上限
    assert res.ok and model.calls == 4

    model = ChargedModel([10**12], end_after=4)
    res, _ = _run(work, model)
    assert res.ok and model.calls == 4


def test_a_refused_2xx_turn_still_counts_its_settlement(work):
    """2xx 但终止于拒答：请求照样结算，`exc.usage` 带着结算头（`HttpModel` 在解析失败时补上）。"""

    class Refusing:
        def complete(self, **_kw):
            raise RunnerFailure("refused", "x", usage=Usage(1, 1, charged_micro=777))

    res, events = _run(work, Refusing(), max_spend_micro=10_000)
    assert res.ledger.charged_micro == 777
    assert [e.get("charged_micro") for e in events if e["type"] == "usage"] == [777]


def test_task_budget_exhausted_402_ends_as_a_budget_without_touching_the_spend_ledger(work):
    class Gateway402:
        def complete(self, **_kw):
            raise loop.classify_status(402, b'{"error":{"code":"task_budget_exhausted"}}')

    res, _ = _run(work, Gateway402(), max_spend_micro=10_000)
    assert (res.reason, res.detail) == ("budget", "tokens")
    assert res.ledger.charged_micro == 0 and not res.ledger.charged_unknown


# --------------------------------------------------------------------------- 命令行与父进程
def test_the_runner_cli_takes_max_spend_micro():
    base = ["--cwd", ".", "--target", "f.py", "--wire", "anthropic"]
    assert runner_cli._parser().parse_args(base).max_spend_micro is None
    ns = runner_cli._parser().parse_args([*base, "--max-spend-micro", "4200"])
    assert ns.max_spend_micro == 4200


def _argv(max_spend):
    spec = ai_bridge.require_agent(ai_agents.BUILTIN_ID).build_command(
        ai_agents.RunContext(
            argv=[], prompt="p", cwd="/c", target="f.py", max_spend_micro=max_spend
        )
    )
    return spec.argv


def test_the_builtin_command_carries_the_cap_only_when_given():
    assert "--max-spend-micro" not in _argv(None)
    argv = _argv(0)
    assert argv[argv.index("--max-spend-micro") + 1] == "0"
    argv = _argv(5000)
    assert argv[argv.index("--max-spend-micro") + 1] == "5000"


HOSTED = {"id": hosted_ai.PROVIDER_ID, "hosted": True}
MINE = {"id": "mine", "api_key": "k", "base_url": "https://x.example/v1"}


@pytest.mark.parametrize(
    ("hooks", "endpoint", "want"),
    [
        ({"spend_cap_micro": 900}, HOSTED, 900),
        ({"spend_cap_micro": 0}, HOSTED, 0),
        ({"spend_cap_micro": 900}, MINE, None),  # 别的连接：不虚构人民币
        ({"spend_cap_micro": 900}, None, None),
        ({}, HOSTED, None),
        (None, HOSTED, None),
        ({"spend_cap_micro": -1}, HOSTED, None),
        ({"spend_cap_micro": True}, HOSTED, None),
        ({"spend_cap_micro": 1.5}, HOSTED, None),
        ({"spend_cap_micro": "9"}, HOSTED, None),
    ],
)
def test_the_parent_passes_a_cap_only_for_the_builtin_ai_connection(hooks, endpoint, want):
    assert ai_bridge._spend_cap(hooks, endpoint) == want


def test_the_parent_ledger_sums_charges_and_flags_a_missing_one():
    sess = {"spend": {"micro": 0, "unknown": False, "request_budget_micro": None}}

    def ev(**kw):
        return json.dumps({"type": "usage", "turn": 1, **kw})

    ai_bridge._note_spend(sess, ev(charged_micro=100), HOSTED)
    ai_bridge._note_spend(sess, ev(charged_micro=23, ok=False), HOSTED)
    ai_bridge._note_spend(sess, json.dumps({"type": "text", "text": "usage"}), HOSTED)
    assert sess["spend"] == {"micro": 123, "unknown": False, "request_budget_micro": None}
    ai_bridge._note_spend(sess, ev(), HOSTED)
    assert sess["spend"]["unknown"] is True and sess["spend"]["micro"] == 123
    other = {"spend": {"micro": 0, "unknown": False}}
    ai_bridge._note_spend(other, ev(), MINE)  # 非内置 AI 连接：不记
    assert other["spend"] == {"micro": 0, "unknown": False}


# --------------------------------------------------------------------------- plan_outcome
def test_plan_outcome_carries_the_spend_fields(bridge):  # noqa: F811
    sid, out = _plan_run(bridge, EDIT)
    assert out["spent_micro"] == 0 and out["spent_unknown"] is False
    assert out["request_budget_micro"] is None  # 没有 lease
    sess = ai_bridge.SESSIONS[sid]
    sess["spend"].update(micro=4321, unknown=True, request_budget_micro=90_000)
    out = ai_bridge.plan_outcome(sid, str(bridge["figs"]))
    assert (out["spent_micro"], out["spent_unknown"], out["request_budget_micro"]) == (
        4321,
        True,
        90_000,
    )
    assert threading.active_count() >= 1
