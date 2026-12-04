# ruff: noqa: F811, F401 - fixture 与帮助函数从相邻测试文件导入
"""整理失败 / 被取消后，数据页发送窗口里的「与 AI 的对话和整理脚本」（ADR 0231 二期后续二）。

判据的主语：**整份发送包的字节**。失败 / 取消的整理会话从没登记过来源身份，所以这条路只认 `{prepared: 会话号}`，
只给对话（没有脚本就只带对话），**绝不出数据文件**；会话必须在本项目 scope、状态必须是 failed / cancelled，其余一律「没有」，不区分原因。
全部用假模型，不调用任何外部模型。
"""

from __future__ import annotations

import json

import pytest

from tavotto.engine import (
    ai_data_prepare_figure as pf,
    ai_data_prepare_session as ps,
    ai_data_propose as propose,
    config,
    datafigattach as A,
)
from test_ai_data_prepare import call, turn
from test_ai_data_prepare_api import (  # noqa: F401 - fixture
    _adapter_registration_is_cleaned,
    api,
    post,
    use_model,
)
from test_ai_data_prepare_figure import GOOD, propose as propose_prepared, ready as prepare_ready
from test_ai_data_prepare_session import Counting, Hook
from test_data_figure_feedback_attach import (  # noqa: F401 - fixture
    WORDS,
    _find,
    _prepare,
    on,
)

LOG = "optional-prepare-log.zip"


def _fail(client, monkeypatch, instruction=WORDS):
    """假模型一直在列目录、用满轮数 → 整理失败（`failed` / `max_turns`）。"""
    use_model(monkeypatch, Counting([turn(call("list_dir"))] * 60))
    monkeypatch.setattr(
        ps,
        "LIMITS",
        ps.LIMITS.__class__(max_turns=3, max_total_tokens=10**6, max_seconds=600),
    )
    out = post(
        client, "/api/ai/data-prepare/start", {"data": "data/run1.log", "instruction": instruction}
    ).get_json()
    assert out["state"] == "failed", out
    return out["sid"]


def _cancel(client, monkeypatch):
    """第一轮进行中用户取消 → `cancelled`。"""

    def on_request(n):
        if n == 2:
            job = next(iter(ps.SESSIONS._by_id.values()))
            ps.SESSIONS.cancel(job.sid, job.scope)

    use_model(
        monkeypatch,
        Hook([turn(call("list_dir")), turn(call("list_dir")), turn(call("list_dir"))], on_request),
    )
    out = post(client, "/api/ai/data-prepare/start", {"data": "data/run1.log"}).get_json()
    assert out["state"] == "cancelled", out
    return out["sid"]


def _resolve(figs, scope, ctx, *, keep_bytes):
    """与 `app.py` 备包处同一组注入。"""
    return A.resolve(
        str(figs.resolve()),
        figs,
        scope,
        propose.attach_context_sig(ctx),
        keep_bytes=keep_bytes,
        read_file=pf.read_regular_nofollow,
        prepare_probe=pf.attach_prepare_source,
        failed_sid=propose.attach_failed_prepare_sid(ctx),
        failed_probe=pf.attach_failed_prepare_source,
    )


def _ctx(sid):
    return {"folder": "data", "prepared": sid}


def _offered(client, sid, options=("prepare_log", "data_files")):
    out, flat = _prepare(client, _ctx(sid), list(options))
    return out, flat


def test_a_failed_session_offers_and_attaches_the_conversation_only(on, monkeypatch):
    _m, client, _figs, _s = on
    sid = _fail(client, monkeypatch)
    out, flat = _offered(client, sid)
    assert out["attach"] == {"data_files": "none", "prepare_log": True}
    assert out["options"] == {**out["options"], "prepare_log": True, "data_files": False}
    assert "optional-data.zip" not in flat
    talk = json.loads(flat[f"{LOG}!conversation.json"])
    assert talk["items"] and any(i.get("text") == WORDS for i in talk["items"])
    # 失败的会话没有脚本（或取不到）时只带对话，不报错
    assert f"{LOG}!prepare-script.txt" not in flat  # 这一轮没写出脚本
    # 勾选才附：没勾 = 只有「可选」，没有容器
    out2, flat2 = _prepare(client, _ctx(sid), [])
    assert out2["attach"]["prepare_log"] is True and LOG not in flat2


def test_a_cancelled_session_offers_the_conversation(on, monkeypatch):
    _m, client, _figs, _s = on
    sid = _cancel(client, monkeypatch)
    out, flat = _offered(client, sid)
    assert out["attach"] == {"data_files": "none", "prepare_log": True}
    assert f"{LOG}!conversation.json" in flat and "optional-data.zip" not in flat


def test_a_dropped_or_expired_session_offers_nothing(on, monkeypatch):
    _m, client, _figs, _s = on
    sid = _fail(client, monkeypatch)
    assert _offered(client, sid)[0]["attach"]["prepare_log"] is True
    ps.SESSIONS.reset_for_tests()
    out, flat = _offered(client, sid)
    assert out["attach"] == {"data_files": "none", "prepare_log": False}
    assert LOG not in flat


def test_another_projects_session_offers_nothing(on, monkeypatch, tmp_path):
    _m, client, figs, _s = on
    sid = _fail(client, monkeypatch)
    A_scope = next(iter(ps.SESSIONS._by_id.values())).scope
    ctx = _ctx(sid)
    assert _resolve(figs, A_scope, ctx, keep_bytes=False).prepare_log
    other = _resolve(figs, "some-other-project-id", ctx, keep_bytes=True)
    assert other.prepare_log is False and other.load_prepare is None and other.files == []
    assert other.data_files == A.STATUS_NONE


def test_the_switch_off_offers_nothing(on, monkeypatch):
    _m, client, _figs, _s = on
    sid = _fail(client, monkeypatch)
    monkeypatch.setattr(
        config, "ai_settings", lambda: {"data_figure": {"enabled": True, "feedback": False}}
    )
    out, flat = _offered(client, sid)
    assert out["attach"] == {"data_files": "none", "prepare_log": False} and LOG not in flat


@pytest.mark.parametrize(
    "ctx",
    [
        {"prepared": "x" * 129},  # 过长
        {"prepared": "../../etc/passwd"},  # 形状不对
        {"prepared": ""},
        {"prepared": 7},
        {"prepared": "aaaaaaaaaaaa", "table": "t.csv"},  # 不止一种读法
        {"prepared": "aaaaaaaaaaaa", "extra": 1},  # 多余的键
    ],
)
def test_malformed_or_unknown_ids_offer_nothing_and_never_error(on, monkeypatch, ctx):
    _m, client, _figs, _s = on
    _fail(client, monkeypatch)
    out, flat = _prepare(client, ctx, ["prepare_log", "data_files"])
    assert out["attach"] == {"data_files": "none", "prepare_log": False} and LOG not in flat


def test_a_live_or_ready_session_without_registration_is_not_widened(on, monkeypatch):
    """成功态仍只走原有登记路径：没出过备选（没登记）的 ready 会话，这条新路不放行。"""
    _m, client, _figs, _s = on
    sid = prepare_ready(client, monkeypatch)
    out, flat = _offered(client, sid)
    assert out["attach"] == {"data_files": "none", "prepare_log": False} and LOG not in flat
    # 出过备选（登记了）= 原有路径，照旧可选
    assert propose_prepared(client, sid).status_code == 200
    assert _offered(client, sid)[0]["attach"]["prepare_log"] is True


def test_the_default_section_stays_clean_and_nothing_names_paths(on, monkeypatch):
    _m, client, figs, _s = on
    sid = _fail(client, monkeypatch)
    _out, flat = _offered(client, sid)
    default = flat["detail-data-figure.json"].decode()
    assert WORDS not in default and sid not in default
    # 对话只在可选容器里；别处一个字都没有
    assert [n for n in _find(flat, WORDS)] == [f"{LOG}!conversation.json"]
    assert _find(flat, str(figs)) == []
