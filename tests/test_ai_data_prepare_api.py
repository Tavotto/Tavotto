"""`/api/ai/data-prepare/*`（ADR 0215 接线第 1 期）：真 app（会话认证照常，test_client 的旁路）+ 假模型 + 真的受限子进程跑准备脚本。

判据的主语：**HTTP 响应体与磁盘上的字节**。两个开关都开才可用；没连 AI 回稳定码不是 500；别的项目拿不到本项目的会话；
响应里没有文件内容 / 列名 / 路径 / 用户的话。真模型的接缝被 autouse 夹具换成「一调就失败」。
"""

from __future__ import annotations

import json
import sys

import pytest

from tavotto.engine import (
    ai_data_prepare as dp,
    ai_data_prepare_session as ps,
    ai_history,
    ai_tasks,
    config,
    pool,
    project_watch,
)
from test_ai_data_prepare import NOTE, RAW, call, turn
from test_ai_data_prepare_session import Counting, finish_turns

MARK = "ZQXAPIMARK"


@pytest.fixture(autouse=True)
def _adapter_registration_is_cleaned():
    """`ensure_registered` 往进程里登记 `data_prepare` 适配器：每个用例收场都撤掉，免得污染别的测试文件。"""
    yield
    ai_tasks.unregister(dp.TASK_TYPE)


@pytest.fixture
def api(tmp_path, monkeypatch):
    from tavotto import app as m

    cfg, data = tmp_path / "cfg", tmp_path / "data"
    cfg.mkdir()
    data.mkdir()
    monkeypatch.setenv("TAVOTTO_CONFIG_DIR", str(cfg))
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(data))
    m.app.config["TESTING"] = True
    m.reset_projects()
    monkeypatch.setattr(m, "BAKED_DIR", tmp_path / "_baked")
    monkeypatch.setattr(m, "BAKED_PATH", tmp_path / "_legacy_baked.json")
    monkeypatch.setattr(m, "CACHE_DIR", tmp_path / "_cache")
    monkeypatch.setattr(m, "EXPORT_DIR", tmp_path / "exports")
    monkeypatch.setattr(ai_history, "DB_PATH", tmp_path / "hist.sqlite3")
    monkeypatch.setattr(dp, "PREPARE_DIR", tmp_path / "cache" / "ai_prepare")
    monkeypatch.setitem(dp._PROBE_CACHE, sys.executable, NOTE)
    state = {"taf": True, "prepare": True}

    def settings():
        # `state["taf"]` 是历史键名：现在它控制「从数据到图」的总开关 `ai.data_figure.enabled`（1.0 起缺省为开，
        # 「关」必须是显式 False）；旧开关 `ai.taf.enabled` 不开，证明整理的闸不再依赖它（issue #2443）。
        # 子开关 `state["prepare"]`：2026-12-04 起缺省为开，「关」必须是显式 False
        return {"data_figure": {"enabled": bool(state["taf"]), "prepare": bool(state["prepare"])}}

    monkeypatch.setattr(config, "ai_settings", settings)
    monkeypatch.setattr(ps, "make_model", lambda: (_ for _ in ()).throw(AssertionError("no model")))
    monkeypatch.setattr(ps, "pick_connection", lambda: None)
    monkeypatch.setattr(ps, "default_python", lambda _root: sys.executable)
    ps.SESSIONS.reset_for_tests()
    ps.SESSIONS.background = False  # 同步跑：请求返回时一轮已经收场（不靠 sleep / 轮询）
    figs = tmp_path / "figures"
    (figs / "data").mkdir(parents=True)
    (figs / "tavotto_registry.json").write_text(
        json.dumps({"version": 1, "scripts": {}}), encoding="utf-8"
    )
    (figs / "data" / "run1.log").write_text(RAW, encoding="utf-8", newline="")
    m.open_project(str(figs))
    # 停掉后台监视：这些用例逐字节比较图库前后，监视一旦撞上「新建又撤回」的窗口就会改写注册表（#2764）
    project_watch.stop(str(figs))
    try:
        yield m, m.app.test_client(), figs, state
    finally:
        ps.SESSIONS.reset_for_tests()
        ps.SESSIONS.background = True
        m.reset_projects()
        pool.shutdown_all(figures_dir=str(figs), wait=True)
        project_watch.stop()
        ai_tasks.unregister(dp.TASK_TYPE)


def use_model(monkeypatch, model):
    """让「有一个可用连接」成立，并把这一轮要用的假模型交给会话（接缝：`pick_connection` / `make_model`）。"""
    monkeypatch.setattr(ps, "pick_connection", lambda: {"fake": True})
    box = {"model": model}
    monkeypatch.setattr(ps, "make_model", lambda: (box["model"], ps.NO_REDACTION))
    return box


def post(client, path, body=None, **kw):
    return client.post(path, json=body if body is not None else {}, **kw)


# --------------------------------------------------------------------------- 开关
def test_both_switches_are_required_and_the_codes_are_stable(api, monkeypatch):
    _m, client, _figs, state = api
    use_model(monkeypatch, Counting(finish_turns()))
    body = {"data": "data/run1.log"}
    state["prepare"] = False  # 只有总开关
    r = post(client, "/api/ai/data-prepare/start", body)
    assert r.status_code == 404 and r.get_json() == {
        "error": "prepare_disabled",
        "code": "prepare_disabled",
    }
    state["taf"], state["prepare"] = False, True  # 只有子开关
    r = post(client, "/api/ai/data-prepare/start", body)
    assert r.status_code == 404 and r.get_json()["code"] == "taf_disabled"
    state["taf"] = False
    state["prepare"] = False
    for method, path in (
        ("post", "/api/ai/data-prepare/start"),
        ("get", "/api/ai/data-prepare/aaaaaaaaaaaa"),
        ("post", "/api/ai/data-prepare/aaaaaaaaaaaa/cancel"),
        ("post", "/api/ai/data-prepare/aaaaaaaaaaaa/continue"),
        ("post", "/api/ai/data-prepare/aaaaaaaaaaaa/adopt"),
        ("post", "/api/ai/data-prepare/aaaaaaaaaaaa/discard"),
    ):
        r = getattr(client, method)(path, json={"instruction": "x", "data": "x"})
        assert r.status_code == 404 and r.get_json()["code"] == "taf_disabled", path
    state["taf"] = state["prepare"] = True
    assert post(client, "/api/ai/data-prepare/start", body).status_code == 200


def test_without_a_connection_start_returns_a_stable_code_not_a_500(api):
    _m, client, figs, _state = api
    r = post(client, "/api/ai/data-prepare/start", {"data": "data/run1.log"})
    assert r.status_code == 409 and r.get_json()["code"] == "prepare_no_connection"
    assert not (figs / "data" / "tavotto_figures").exists()


def test_a_malformed_body_is_a_400(api, monkeypatch):
    _m, client, _figs, _state = api
    use_model(monkeypatch, Counting(finish_turns()))
    r = client.post("/api/ai/data-prepare/start", data="[1,2]", content_type="application/json")
    assert r.status_code == 400
    r = post(client, "/api/ai/data-prepare/start", {"data": "data/run1.log", "instruction": 5})
    assert r.status_code == 400 and r.get_json()["code"] == "prepare_input_invalid"
    r = post(client, "/api/ai/data-prepare/start", {"data": "../x"})
    assert r.status_code == 400 and r.get_json()["code"] == "prepare_source_invalid"


# --------------------------------------------------------------------------- 整条流水
def test_start_poll_continue_adopt_over_http(api, monkeypatch):
    _m, client, figs, _state = api
    box = use_model(monkeypatch, Counting(finish_turns()))
    before = {p: p.read_bytes() for p in figs.rglob("*") if p.is_file()}
    r = post(
        client,
        "/api/ai/data-prepare/start",
        {"data": "data/run1.log", "instruction": MARK, "client_request_id": "req-api-0001"},
    )
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    started = r.get_json()
    sid = started["sid"]
    assert started["state"] == "ready" and started["result"]["rows_out"] == 30
    # 同一请求号重发回既有会话，不再起一轮
    again = post(
        client,
        "/api/ai/data-prepare/start",
        {"data": "data/run1.log", "client_request_id": "req-api-0001"},
    ).get_json()
    assert again["sid"] == sid
    polled = client.get(f"/api/ai/data-prepare/{sid}").get_json()
    assert polled == started
    blob = json.dumps(polled)
    for needle in (MARK, "run1", "time_s", "temp_c", "data/"):
        assert needle not in blob
    assert {p: p.read_bytes() for p in figs.rglob("*") if p.is_file()} == before

    # 接着说
    box["model"] = Counting(
        [
            turn(call("read_file", path="prepare.py")),
            turn(call("edit_file", old='"time_s"', new='"t_s"')),
            turn(call("finish", summary="renamed")),
        ]
    )
    r = post(client, f"/api/ai/data-prepare/{sid}/continue", {"instruction": MARK + " 2"})
    assert r.status_code == 200 and r.get_json()["round"] == 2 and r.get_json()["state"] == "ready"
    assert r.get_json()["last_round"] == {"ok": True, "reason": ""}
    r = post(client, f"/api/ai/data-prepare/{sid}/continue", {})
    assert r.status_code == 400  # 没有 instruction

    # 采用
    r = post(client, f"/api/ai/data-prepare/{sid}/adopt")
    assert r.status_code == 200
    out = r.get_json()
    assert out["state"] == "adopted"
    assert (figs / out["script"]).is_file() and (figs / out["table"]).read_text().count("t_s") >= 1
    r = post(client, f"/api/ai/data-prepare/{sid}/adopt")
    assert r.status_code == 409 and r.get_json()["code"] == "prepare_not_ready"
    r = post(client, f"/api/ai/data-prepare/{sid}/continue", {"instruction": "x"})
    assert r.status_code == 409 and r.get_json()["code"] == "prepare_not_ready"


def test_cancel_and_discard_over_http(api, monkeypatch):
    _m, client, figs, _state = api
    use_model(monkeypatch, Counting(finish_turns()))
    sid = post(client, "/api/ai/data-prepare/start", {"data": "data/run1.log"}).get_json()["sid"]
    assert post(client, f"/api/ai/data-prepare/{sid}/cancel").get_json()["state"] == "ready"
    assert post(client, f"/api/ai/data-prepare/{sid}/discard").get_json() == {"discarded": True}
    assert client.get(f"/api/ai/data-prepare/{sid}").status_code == 404
    assert not list(dp.PREPARE_DIR.iterdir())
    assert not (figs / "data" / "tavotto_figures").exists()


def test_a_failed_session_reports_a_closed_reason_and_leaves_nothing(api, monkeypatch):
    _m, client, figs, _state = api
    use_model(monkeypatch, Counting([turn(call("list_dir"))] * 60))
    monkeypatch.setattr(
        ps,
        "LIMITS",
        ps.LIMITS.__class__(max_turns=3, max_total_tokens=10**6, max_seconds=600),
    )
    out = post(client, "/api/ai/data-prepare/start", {"data": "data/run1.log"}).get_json()
    assert out["state"] == "failed" and out["reason"] == "max_turns" and "result" not in out
    assert not list(dp.PREPARE_DIR.iterdir())
    assert not (figs / "data" / "tavotto_figures").exists()


# --------------------------------------------------------------------------- 项目隔离
def test_another_project_cannot_see_touch_or_adopt_a_session(api, monkeypatch, tmp_path):
    m, client, figs, _state = api
    use_model(monkeypatch, Counting(finish_turns()))
    pj_a = client.post("/api/projects/open", json={"path": str(figs)}).get_json()["id"]
    mine = {"query_string": {"pj": pj_a}}
    sid = post(client, "/api/ai/data-prepare/start", {"data": "data/run1.log"}, **mine).get_json()[
        "sid"
    ]
    other = tmp_path / "other"
    other.mkdir()
    (other / "tavotto_registry.json").write_text(
        json.dumps({"version": 1, "scripts": {}}), encoding="utf-8"
    )
    pj = client.post("/api/projects/open", json={"path": str(other)}).get_json()["id"]
    q = {"query_string": {"pj": pj}}
    assert client.get(f"/api/ai/data-prepare/{sid}", **q).status_code == 404
    for tail, body in (
        ("cancel", {}),
        ("discard", {}),
        ("adopt", {}),
        ("continue", {"instruction": "x"}),
    ):
        r = post(client, f"/api/ai/data-prepare/{sid}/{tail}", body, **q)
        assert r.status_code == 404 and r.get_json()["code"] == "prepare_not_found", tail
    # 本项目的会话没被动
    assert client.get(f"/api/ai/data-prepare/{sid}", **mine).get_json()["state"] == "ready"
    # 别的项目也不能用自己的路径起会话去读本项目的文件
    r = post(client, "/api/ai/data-prepare/start", {"data": "data/run1.log"}, **q)
    assert r.status_code == 400 and r.get_json()["code"] == "prepare_source_invalid"


@pytest.mark.parametrize("sid", ["ZZZZZZZZZZZZ", "abc", "0" * 13, "0" * 12])
def test_a_malformed_or_unknown_session_id_is_a_404(api, sid):
    _m, client, _figs, _state = api
    r = client.get(f"/api/ai/data-prepare/{sid}")
    assert r.status_code == 404 and r.get_json()["code"] == "prepare_not_found"
    assert client.get("/api/ai/data-prepare/..%2Fetc").status_code == 404


# --------------------------------------------------------------------------- 界面语言（ADR 0215 修订 2026-12-11）
def test_the_start_and_continue_endpoints_pass_the_locale_through(api, monkeypatch):
    class Peek(Counting):
        def __init__(self, turns):
            super().__init__(turns)
            self.first = ""

        def complete(self, *, history, **kw):
            self.first = self.first or history[0].text
            return super().complete(history=history, **kw)

    _m, client, _figs, _state = api
    one = Peek(finish_turns())
    box = use_model(monkeypatch, one)
    r = post(client, "/api/ai/data-prepare/start", {"data": "data/run1.log", "locale": "zh-CN"})
    assert r.status_code == 200
    assert "Interface language: Simplified Chinese (zh)." in one.first
    two = Peek(finish_turns())
    box["model"] = two
    sid = r.get_json()["sid"]
    r = post(
        client, f"/api/ai/data-prepare/{sid}/continue", {"instruction": "more", "locale": "en-US"}
    )
    assert r.status_code == 200
    assert "Interface language: English (en)." in two.first
