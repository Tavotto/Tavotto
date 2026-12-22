"""「改脚本来做」也先出方案卡的路由信号与超长请求（ADR 0243 §七 28–29，第一期第 11 项）。

* 接力是否打开只看网关最近一次给改图任务（`figure_edit`）的 `request_budget_micro`（`hosted_ai.relay_open`）；
  `GET /api/change-plans/relay` 再核本次选的连接是内置 AI：自填 Key / 订阅连接、解析不了、预算 0 / 缺字段 / 没记到过一律 false（今天的直写行为）；
* 脚本方案收的一句话上限放宽到 `MAX_SCRIPT_INSTRUCTION_CHARS`，应用前用户脚本一个字节不动、应用后可撤销；图内方案的 2000 字上限不变。
"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_connections, hosted_ai
from tests.test_ai_figure_edit import SCRIPT
from tests.test_changeplan_endpoints import env as plan_env  # noqa: F401
from tests.test_changeplan_script import NEW, _make, _script_post, sc  # noqa: F401


class _Impl:
    def __init__(self, budget, blocks_off=False):
        self.budget = budget
        self.blocks_off = blocks_off

    def open_task(self, kind):
        return hosted_ai.TaskGrant(
            task_id="t",
            task_token="tok",
            ceiling_micro=1,
            limits=hosted_ai.TaskLimits(max_turns=1, max_total_tokens=1, max_output_tokens=1),
            remaining=None,
            base_url="http://x",
            request_budget_micro=self.budget,
            answer_blocks_off=self.blocks_off,
        )


@pytest.fixture
def budget(monkeypatch):
    monkeypatch.setattr(hosted_ai, "_last_request_budget", 0)
    monkeypatch.setattr(hosted_ai, "_impl", None)

    def open_(kind, value):
        monkeypatch.setattr(hosted_ai, "_impl", _Impl(value))
        hosted_ai.open_task(kind)

    return open_


def test_relay_signal_follows_only_the_latest_figure_edit_grant(budget, monkeypatch):
    assert hosted_ai.relay_open() is False, "没记到过 = 关"
    budget("figure_edit", 1_000_000)
    assert hosted_ai.relay_open() is True
    budget("fix", 0)  # 别的任务类型不冲掉它
    budget("data_roles", 0)
    assert hosted_ai.relay_open() is True
    budget("figure_edit", 0)  # 服务器改成关
    assert hosted_ai.relay_open() is False
    budget("figure_edit", 1_000_000)
    monkeypatch.setattr(hosted_ai, "_impl", None)
    with pytest.raises(hosted_ai.HostedError):  # 开任务失败不改记录
        hosted_ai.open_task("figure_edit")
    assert hosted_ai.relay_open() is True


@pytest.mark.parametrize("value", [0, None, -5, True, "9", 1.5])
def test_relay_signal_ignores_missing_or_malformed_budgets(budget, value):
    budget("figure_edit", 1_000_000)
    budget("figure_edit", value)
    assert hosted_ai.relay_open() is False


def _relay_get(client, cid="tavotto-agent"):
    q = f"?connection={cid}" if cid is not None else ""
    resp = client.get(f"/api/change-plans/relay{q}")
    assert resp.status_code == 200 and resp.headers["Cache-Control"] == "no-store"
    return resp.get_json()["open"]


def test_relay_endpoint_needs_the_builtin_connection_and_an_open_budget(sc, monkeypatch, budget):  # noqa: F811
    m, client, _figs, _state = sc
    hosted_rec = {"id": hosted_ai.PROVIDER_ID, "hosted": True}
    picks = {
        "tavotto-agent": ("builtin", hosted_rec),
        "mine": ("builtin", {"id": "my-key"}),
        "sub": ("codex", None),
    }

    def resolve(cid):
        if cid not in picks:
            raise ai_connections.ConnectionRefused("connection_not_found", {}, 404)
        return picks[cid]

    monkeypatch.setattr(m.engine_ai, "resolve_connection", resolve)
    assert _relay_get(client) is False, "没记到过预算 = 今天的行为"
    budget("figure_edit", 1_000_000)
    assert _relay_get(client) is True
    assert _relay_get(client, "mine") is False, "自填 Key 没有服务器预算：保持直写"
    assert _relay_get(client, "sub") is False, "订阅连接同理"
    assert _relay_get(client, "gone") is False
    assert _relay_get(client, None) is False, "没带连接就不判开"
    budget("figure_edit", 0)
    assert _relay_get(client) is False, "服务器关了接力：回到直写"


def test_script_plan_takes_a_long_request_and_writes_nothing_until_applied(sc):  # noqa: F811
    m, client, figs, state = sc
    long = "把标题改成 new。" + "说明。" * 1000  # 约 3000 字：超过图内方案的 2000 上限
    assert 2000 < len(long) <= 8000
    out = _make(client, instruction=long)
    assert out["state"] == "ready"
    assert len(state["runs"][0][2]) == len(long) and state["runs"][0][3]["plan_only"] is True
    assert (figs / "fig.py").read_text() == SCRIPT, "点应用之前磁盘零改动"
    plan_id = out["plan"]["id"]
    assert client.post(f"/api/change-plans/{plan_id}/apply-script").status_code == 200
    assert (figs / "fig.py").read_text() == NEW
    assert client.post(f"/api/change-plans/{plan_id}/undo-script").status_code == 200
    assert (figs / "fig.py").read_text() == SCRIPT, "撤销恢复原字节"


def test_the_instruction_caps_stay_where_they_were_outside_the_script_plan(sc):  # noqa: F811
    _m, client, _figs, _state = sc
    assert _script_post(client, instruction="长" * 8001).status_code == 400
    assert _script_post(client, instruction="长" * 8000).status_code == 202
    resp = client.post(
        "/api/change-plans",
        json={
            "id": "Kin.pdf",
            "patches": [],
            "source": "assistant",
            "instruction": "长" * 2001,
            "connection": "conn1",
        },
    )
    assert resp.status_code == 400, "图内方案仍是 2000 字"


def test_answer_blocks_pause_follows_only_the_latest_figure_edit_grant(monkeypatch):
    """ADR 0245「看护」：同接力信号，只认最近一次成功开的改图任务；别的任务类型、开任务失败都不改它。"""
    monkeypatch.setattr(hosted_ai, "_answer_blocks_off", False)
    monkeypatch.setattr(hosted_ai, "_impl", None)

    def open_(kind, off):
        monkeypatch.setattr(hosted_ai, "_impl", _Impl(0, off))
        hosted_ai.open_task(kind)

    assert hosted_ai.answer_blocks_paused() is False, "没记到过 = 不暂停"
    open_("figure_edit", True)
    assert hosted_ai.answer_blocks_paused() is True
    open_("fix", False)
    open_("data_prepare", False)
    assert hosted_ai.answer_blocks_paused() is True
    monkeypatch.setattr(hosted_ai, "_impl", None)
    with pytest.raises(hosted_ai.HostedError):
        hosted_ai.open_task("figure_edit")
    assert hosted_ai.answer_blocks_paused() is True
    open_("figure_edit", False)
    assert hosted_ai.answer_blocks_paused() is False
