# ruff: noqa: F811, F401 - `api` / `_adapter_registration_is_cleaned` 是从别的测试文件导入的 fixture
"""「让 AI 整理数据」给界面的三处只读能力（ADR 0215 接线第 3 期·后端）。

* 能力接口的 `data_prepare_available`：两道开关都开 **且** 此刻有整理能用的连接才 true，只有布尔；
* `GET /api/ai/data-prepare/<sid>/script`：采用前 / 后只读看准备脚本原文（不跟随链接、核 sha256）；
* `GET /api/ai/data-prepare?data=…`：找回本项目里这份数据仍在内存里的会话。

判据的主语：HTTP 响应体、磁盘上的字节、日志 / 遥测载荷。全程假模型（`Event` 同步，不靠 sleep），绝不调真模型。
"""

from __future__ import annotations

import builtins
import hashlib
import json
import logging
import os
import sys
import threading
from pathlib import Path

import pytest

from support import linkkit
from tavotto.engine import (
    ai_data_prepare as dp,
    ai_data_prepare_figure as pf,
    ai_data_prepare_session as ps,
    ai_history,
    ai_tasks,
    telemetry,
)
from test_ai_data_prepare import GOOD, RAW, call, turn
from test_ai_data_prepare_api import (  # noqa: F401 - fixture
    _adapter_registration_is_cleaned,
    api,
    post,
    use_model,
)
from test_ai_data_prepare_session import Counting, Hook, finish_turns

MARK = "ZQXSCRIPTMARK"
MARKED = f"# {MARK}\n" + GOOD
WAIT_S = 60  # 只是「等不到就失败」的上界，不是断言耗时


def start(client, monkeypatch, data="data/run1.log", code=GOOD, **kw) -> str:
    use_model(monkeypatch, Counting(finish_turns(code)))
    out = post(client, "/api/ai/data-prepare/start", {"data": data}, **kw).get_json()
    return out["sid"]


def cand_script(sid: str) -> Path:
    job = ps.SESSIONS._by_id[sid]
    return dp.PREPARE_DIR / job.cand.sid / dp.SCRIPT_NAME


def get_script(client, sid, **kw):
    return client.get(f"/api/ai/data-prepare/{sid}/script", **kw)


def find(client, data="data/run1.log", pj=None):
    qs = {"data": data, **({"pj": pj} if pj else {})}
    return client.get("/api/ai/data-prepare", query_string=qs)


def caps(client) -> dict:
    return client.get("/api/ai/capabilities").get_json()


# --------------------------------------------------------------------------- 1. data_prepare_available
@pytest.fixture
def caps_api(api, monkeypatch):
    m, client, figs, state = api
    monkeypatch.setattr(m.engine_ai, "capabilities", lambda refresh=False: {"agents": []})
    return m, client, figs, state


@pytest.mark.parametrize("taf", [False, True])
@pytest.mark.parametrize("prepare", [False, True])
@pytest.mark.parametrize("has_conn", [False, True])
def test_available_needs_both_switches_and_a_usable_connection(
    caps_api, monkeypatch, taf, prepare, has_conn
):
    _m, client, _figs, state = caps_api
    state["taf"], state["prepare"] = taf, prepare
    monkeypatch.setattr(ps, "pick_connection", lambda: {"kind": "key"} if has_conn else None)
    assert caps(client)["data_prepare_available"] is (taf and prepare and has_conn)


def test_available_follows_the_real_connection_resolution(caps_api, monkeypatch):
    _m, client, _figs, _state = caps_api
    box = {"conn": {"kind": "cli", "agent": "codex", "model": "m", "conn_id": "x"}}
    # `api` 夹具把 `pick_connection` 换成了「没有」：这里换回真实的判据（`resolve_connection(refresh=False)`），只替掉它下面的挑法
    monkeypatch.setattr(ps, "pick_connection", lambda: ps.resolve_connection(refresh=False))
    monkeypatch.setattr(ps.choice_mod, "resolve", lambda auto: box["conn"])
    assert (
        caps(client)["data_prepare_available"] is True
    )  # 用户指定的订阅连接（Codex）算（ADR 0215 修订 2026-12-07 第二节）
    box["conn"] = {"kind": "cli", "agent": "no-such-agent", "model": "m", "conn_id": "x"}
    assert caps(client)["data_prepare_available"] is False  # 适配器不支持整理的命令：不可用
    box["conn"] = {"wire": "chat", "api_key": "k", "model": "m", "auth": "key"}
    assert caps(client)["data_prepare_available"] is True
    box["conn"] = None
    assert caps(client)["data_prepare_available"] is False


def test_a_probe_that_raises_means_unavailable(caps_api, monkeypatch):
    _m, client, _figs, _state = caps_api

    def boom():
        raise RuntimeError("probe failed")

    monkeypatch.setattr(ps, "pick_connection", boom)
    r = client.get("/api/ai/capabilities")
    assert r.status_code == 200 and r.get_json()["data_prepare_available"] is False
    monkeypatch.setattr(ps, "pick_connection", lambda: {"kind": "key"})
    monkeypatch.setattr(ps, "prepare_enabled", boom)
    assert caps(client)["data_prepare_available"] is False


def test_the_connection_is_not_probed_while_a_switch_is_off(caps_api, monkeypatch):
    _m, client, _figs, state = caps_api
    calls = []
    monkeypatch.setattr(ps, "pick_connection", lambda: calls.append(1) or {"kind": "key"})
    state["prepare"] = False
    assert caps(client)["data_prepare_available"] is False
    state["prepare"], state["taf"] = True, False
    assert caps(client)["data_prepare_available"] is False
    assert calls == []  # 开关关着时不碰连接（也就不碰本地配置里的连接记录）
    state["taf"] = True
    assert caps(client)["data_prepare_available"] is True and calls == [1]


def test_the_field_is_a_bare_boolean_and_carries_no_connection_info(caps_api, monkeypatch):
    _m, client, _figs, _state = caps_api
    conn = {
        "kind": "key",
        "provider_id": "ZQXPROVIDER",
        "api_key": "ZQXKEYMARK",
        "base_url": "https://ZQXHOST.example/v1",
        "model": "ZQXMODEL",
    }
    monkeypatch.setattr(ps, "pick_connection", lambda: conn)
    body = caps(client)
    assert body["data_prepare_available"] is True
    blob = json.dumps(body)
    for needle in ("ZQXPROVIDER", "ZQXKEYMARK", "ZQXHOST", "ZQXMODEL"):
        assert needle not in blob


def test_the_capability_and_the_gate_share_one_master_switch(caps_api, monkeypatch):
    m, client, _figs, _state = caps_api
    monkeypatch.setattr(ps, "pick_connection", lambda: {"kind": "key"})
    monkeypatch.setattr(m, "_data_prepare_master_enabled", lambda: False)
    assert caps(client)["data_prepare_available"] is False
    r = client.get("/api/ai/data-prepare/aaaaaaaaaaaa")
    assert r.status_code == 404 and r.get_json()["code"] == "taf_disabled"


# --------------------------------------------------------------------------- 2. 采用前只读看脚本
def test_a_ready_session_returns_the_candidate_script_byte_for_byte(api, monkeypatch):
    _m, client, figs, _state = api
    sid = start(client, monkeypatch, code=MARKED)
    before = {p: p.read_bytes() for p in figs.rglob("*") if p.is_file()}
    raw = cand_script(sid).read_bytes()
    r = get_script(client, sid)
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    body = r.get_json()
    assert set(body) == {"script", "sha256", "bytes"}
    assert body["script"].encode("utf-8") == raw and MARK in body["script"]
    assert body["sha256"] == hashlib.sha256(raw).hexdigest() and body["bytes"] == len(raw)
    assert {p: p.read_bytes() for p in figs.rglob("*") if p.is_file()} == before  # 项目里零写入
    assert client.get(f"/api/ai/data-prepare/{sid}").get_json()["state"] == "ready"  # 不改会话


def test_the_script_is_readable_after_adoption_from_the_project_copy(api, monkeypatch):
    _m, client, figs, _state = api
    sid = start(client, monkeypatch, code=MARKED)
    cand_raw = cand_script(sid).read_bytes()
    out = post(client, f"/api/ai/data-prepare/{sid}/adopt").get_json()
    assert out["state"] == "adopted"
    r = get_script(client, sid)
    assert r.status_code == 200
    body = r.get_json()
    assert body["script"].encode("utf-8") == (figs / out["script"]).read_bytes() == cand_raw
    assert body["sha256"] == hashlib.sha256(cand_raw).hexdigest() and body["bytes"] == len(cand_raw)


def test_running_failed_cancelled_unknown_and_other_projects_use_the_existing_codes(
    api, monkeypatch, tmp_path
):
    _m, client, figs, _state = api
    # running：模型卡在第二次请求里
    entered, release = threading.Event(), threading.Event()

    class Hold(Counting):
        def complete(self, **kw):
            if self.requests == 1:
                entered.set()
                release.wait(WAIT_S)
            return super().complete(**kw)

    ps.SESSIONS.background = True
    use_model(monkeypatch, Hold(finish_turns()))
    out = post(client, "/api/ai/data-prepare/start", {"data": "data/run1.log"}).get_json()
    sid = out["sid"]
    try:
        assert entered.wait(WAIT_S)
        r = get_script(client, sid)
        assert r.status_code == 409 and r.get_json()["code"] == "prepare_not_ready"
    finally:
        release.set()
        ps.SESSIONS._by_id[sid].thread.join(WAIT_S)
    assert get_script(client, sid).status_code == 200  # 跑完 = ready
    ps.SESSIONS.background = False

    # failed
    monkeypatch.setattr(
        ps, "LIMITS", ps.LIMITS.__class__(max_turns=3, max_total_tokens=10**6, max_seconds=600)
    )
    (figs / "data" / "run2.log").write_text(RAW, encoding="utf-8", newline="")
    use_model(monkeypatch, Counting([turn(call("list_dir"))] * 60))
    failed = post(client, "/api/ai/data-prepare/start", {"data": "data/run2.log"}).get_json()
    assert failed["state"] == "failed"
    r = get_script(client, failed["sid"])
    assert r.status_code == 409 and r.get_json()["code"] == "prepare_not_ready"
    # cancelled
    (figs / "data" / "run3.log").write_text(RAW, encoding="utf-8", newline="")

    def cancel_second(n):
        if n == 2:
            job = ps.SESSIONS._by_id[next(reversed(ps.SESSIONS._by_id))]
            ps.SESSIONS.cancel(job.sid, job.scope)

    use_model(monkeypatch, Hook(finish_turns(), cancel_second))
    cancelled = post(client, "/api/ai/data-prepare/start", {"data": "data/run3.log"}).get_json()
    assert cancelled["state"] == "cancelled"
    r = get_script(client, cancelled["sid"])
    assert r.status_code == 409 and r.get_json()["code"] == "prepare_not_ready"
    # 不存在 / 畸形
    for bad in ("aaaaaaaaaaaa", "abc", "ZZZZZZZZZZZZ"):
        r = get_script(client, bad)
        assert r.status_code == 404 and r.get_json()["code"] == "prepare_not_found"


def test_another_project_gets_not_found_and_the_switches_are_checked(api, monkeypatch, tmp_path):
    _m, client, figs, state = api
    mine = client.post("/api/projects/open", json={"path": str(figs)}).get_json()["id"]
    sid = start(client, monkeypatch, query_string={"pj": mine})
    other = tmp_path / "other"
    other.mkdir()
    (other / "tavotto_registry.json").write_text(
        json.dumps({"version": 1, "scripts": {}}), encoding="utf-8"
    )
    pj = client.post("/api/projects/open", json={"path": str(other)}).get_json()["id"]
    r = get_script(client, sid, query_string={"pj": pj})
    assert r.status_code == 404 and r.get_json()["code"] == "prepare_not_found"
    assert MARK not in r.get_data(as_text=True)
    assert get_script(client, sid, query_string={"pj": mine}).status_code == 200
    state["prepare"] = False
    r = get_script(client, sid, query_string={"pj": mine})
    assert r.status_code == 404 and r.get_json()["code"] == "prepare_disabled"
    state["taf"], state["prepare"] = False, True
    r = get_script(client, sid, query_string={"pj": mine})
    assert r.status_code == 404 and r.get_json()["code"] == "taf_disabled"


@pytest.mark.parametrize("how", ["edited", "symlink", "deleted", "non_utf8", "too_large"])
def test_a_candidate_script_that_changed_is_refused(api, monkeypatch, tmp_path, how):
    _m, client, _figs, _s = api
    sid = start(client, monkeypatch, code=MARKED)
    path = cand_script(sid)
    good = path.read_bytes()
    path.chmod(0o644)
    if how == "edited":
        path.write_bytes(good + b"\n# tampered\n")
    elif how == "symlink":
        copy = tmp_path / "same.py"
        copy.write_bytes(good)  # 字节一模一样，但是链接：不认
        path.unlink()
        linkkit.symlink_or_skip(copy, path)
    elif how == "deleted":
        path.unlink()
    elif how == "non_utf8":
        bad = b"\xff\xfe# not utf-8\n"
        path.write_bytes(bad)
        meta_p = path.parent / dp.META_NAME
        meta = json.loads(meta_p.read_text(encoding="utf-8"))
        meta["script_sha256"] = hashlib.sha256(bad).hexdigest()  # 哈希对得上，只剩编码不对
        meta_p.write_bytes(json.dumps(meta).encode("utf-8"))
        ps.SESSIONS._by_id[sid].cand.checked["script_sha256"] = meta["script_sha256"]
    else:
        big = b"#" * (pf.SCRIPT_MAX_BYTES + 1)
        path.write_bytes(big)
        meta_p = path.parent / dp.META_NAME
        meta = json.loads(meta_p.read_text(encoding="utf-8"))
        meta["script_sha256"] = hashlib.sha256(big).hexdigest()
        meta_p.write_bytes(json.dumps(meta).encode("utf-8"))
        ps.SESSIONS._by_id[sid].cand.checked["script_sha256"] = meta["script_sha256"]
    r = get_script(client, sid)
    assert r.status_code == 409 and r.get_json()["code"] == "prepare_candidate_changed"
    assert MARK not in r.get_data(as_text=True)


@pytest.mark.parametrize("how", ["edited", "symlink", "deleted", "non_utf8", "too_large"])
def test_an_adopted_script_that_changed_is_refused(api, monkeypatch, tmp_path, how):
    _m, client, figs, _s = api
    sid = start(client, monkeypatch, code=MARKED)
    out = post(client, f"/api/ai/data-prepare/{sid}/adopt").get_json()
    path = figs / out["script"]
    good = path.read_bytes()
    assert get_script(client, sid).status_code == 200
    if how == "edited":
        path.write_bytes(good + b"\n# tampered\n")
    elif how == "symlink":
        copy = tmp_path / "same.py"
        copy.write_bytes(good)
        path.unlink()
        linkkit.symlink_or_skip(copy, path)
    elif how == "deleted":
        path.unlink()
    elif how == "non_utf8":
        bad = b"\xff\xfe# not utf-8\n"
        path.write_bytes(bad)
        ps.SESSIONS._by_id[sid].adopted_table["meta"]["script_sha256"] = hashlib.sha256(
            bad
        ).hexdigest()
    else:
        big = b"#" * (pf.SCRIPT_MAX_BYTES + 1)
        path.write_bytes(big)
        ps.SESSIONS._by_id[sid].adopted_table["meta"]["script_sha256"] = hashlib.sha256(
            big
        ).hexdigest()
    r = get_script(client, sid)
    assert r.status_code == 409 and r.get_json()["code"] == "data_changed"
    assert MARK not in r.get_data(as_text=True)


def test_an_adopted_script_under_a_linked_folder_is_refused(api, monkeypatch, tmp_path):
    _m, client, figs, _s = api
    sid = start(client, monkeypatch, code=MARKED)
    post(client, f"/api/ai/data-prepare/{sid}/adopt")
    folder = figs / "data" / "tavotto_figures"
    moved = tmp_path / "moved_figures"
    folder.rename(moved)
    linkkit.symlink_or_skip(moved, folder, is_dir=True)
    r = get_script(client, sid)
    assert r.status_code == 409 and r.get_json()["code"] == "data_changed"


def test_reading_the_script_never_logs_or_reports_its_text(api, monkeypatch, caplog):
    _m, client, figs, _s = api
    sid = start(client, monkeypatch, code=MARKED)
    sent = []
    monkeypatch.setattr(telemetry, "capture", lambda *a, **k: sent.append((a, k)) or True)
    db_before = Path(ai_history.DB_PATH).read_bytes() if Path(ai_history.DB_PATH).exists() else b""
    caplog.clear()
    caplog.set_level(logging.DEBUG)
    r = get_script(client, sid)
    assert r.status_code == 200 and MARK in r.get_json()["script"]
    post(client, f"/api/ai/data-prepare/{sid}/adopt")
    assert get_script(client, sid).status_code == 200
    assert MARK not in caplog.text and MARK not in json.dumps(sent, default=str)
    assert sent == []
    db_after = Path(ai_history.DB_PATH).read_bytes() if Path(ai_history.DB_PATH).exists() else b""
    assert MARK.encode() not in db_after.replace(db_before, b"")


# --------------------------------------------------------------------------- 3. 找回本项目里还活着的会话
def test_no_session_means_null_not_404(api):
    _m, client, _figs, _state = api
    r = find(client)
    assert r.status_code == 200 and r.get_json() == {"session": None}
    assert r.headers["Cache-Control"] == "no-store"
    for bad in ("", "../x", "/abs", "a\x00b"):
        assert find(client, bad).get_json() == {"session": None}
    assert client.get("/api/ai/data-prepare").get_json() == {"session": None}  # 没带 data


def test_a_running_session_can_be_found_and_its_phase_moves(api, monkeypatch):
    _m, client, _figs, _state = api
    gates = {n: (threading.Event(), threading.Event()) for n in (2, 3)}

    class Stepper(Counting):
        def complete(self, **kw):
            n = self.requests + 1
            if n in gates:
                gates[n][0].set()
                gates[n][1].wait(WAIT_S)
            return super().complete(**kw)

    ps.SESSIONS.background = True
    use_model(
        monkeypatch,
        Stepper(
            [turn(call("list_dir"))]
            + [turn(call("create_file", content=GOOD)), turn(call("finish", summary="done"))]
        ),
    )
    started = post(client, "/api/ai/data-prepare/start", {"data": "data/run1.log"}).get_json()
    sid = started["sid"]
    try:
        assert gates[2][0].wait(WAIT_S)
        first = find(client).get_json()["session"]
        assert first["sid"] == sid and first["state"] == "running" and first["phase"] == "reading"
        gates[2][1].set()
        assert gates[3][0].wait(WAIT_S)
        second = find(client).get_json()["session"]
        assert second["sid"] == sid and second["state"] == "running"
        assert second["phase"] == "writing"  # 刷新页面后接回时，看到的是此刻的阶段
        # 与轮询是同一个形状
        assert second == client.get(f"/api/ai/data-prepare/{sid}").get_json()
    finally:
        for _enter, rel in gates.values():
            rel.set()
        ps.SESSIONS._by_id[sid].thread.join(WAIT_S)
    done = find(client).get_json()["session"]
    assert done["sid"] == sid and done["state"] == "ready" and done["result"]["rows_out"] == 30


def test_ready_and_adopted_sessions_are_found_failed_ones_are_not(api, monkeypatch):
    _m, client, figs, _state = api
    sid = start(client, monkeypatch)
    got = find(client).get_json()["session"]
    assert got["sid"] == sid and got["state"] == "ready"
    post(client, f"/api/ai/data-prepare/{sid}/adopt")
    got = find(client).get_json()["session"]
    assert got["sid"] == sid and got["state"] == "adopted"
    # 失败的不算「可接回」
    monkeypatch.setattr(
        ps, "LIMITS", ps.LIMITS.__class__(max_turns=3, max_total_tokens=10**6, max_seconds=600)
    )
    (figs / "data" / "run2.log").write_text(RAW, encoding="utf-8", newline="")
    use_model(monkeypatch, Counting([turn(call("list_dir"))] * 60))
    out = post(client, "/api/ai/data-prepare/start", {"data": "data/run2.log"}).get_json()
    assert out["state"] == "failed"
    assert find(client, "data/run2.log").get_json() == {"session": None}


def test_the_newest_live_session_wins_and_another_data_file_is_not_mixed_in(api, monkeypatch):
    _m, client, figs, _state = api
    (figs / "data" / "run2.log").write_text(RAW, encoding="utf-8", newline="")
    first = start(client, monkeypatch)
    second = start(client, monkeypatch, data="data/run2.log")
    assert first != second
    assert find(client, "data/run1.log").get_json()["session"]["sid"] == first
    assert find(client, "data/run2.log").get_json()["session"]["sid"] == second
    # 同一份数据再整理一次：找回最新的那个
    third = start(client, monkeypatch)
    assert third not in (first, second)
    assert find(client, "data/run1.log").get_json()["session"]["sid"] == third
    # 反斜杠写法与标签同义（和起会话时同一套规整），别的文件仍不串
    assert find(client, "data\\run2.log").get_json()["session"]["sid"] == second
    assert find(client, "data/run3.log").get_json() == {"session": None}


def test_another_project_cannot_find_the_session_and_the_lookup_touches_nothing(
    api, monkeypatch, tmp_path
):
    _m, client, figs, _state = api
    mine = client.post("/api/projects/open", json={"path": str(figs)}).get_json()["id"]
    sid = start(client, monkeypatch, query_string={"pj": mine})
    other = tmp_path / "other"
    (other / "data").mkdir(parents=True)
    (other / "tavotto_registry.json").write_text(
        json.dumps({"version": 1, "scripts": {}}), encoding="utf-8"
    )
    (other / "data" / "run1.log").write_text(RAW, encoding="utf-8", newline="")
    pj = client.post("/api/projects/open", json={"path": str(other)}).get_json()["id"]
    assert find(client, pj=pj).get_json() == {"session": None}
    before = {p: p.read_bytes() for p in figs.rglob("*") if p.is_file()}
    assert find(client, pj=mine).get_json()["session"]["sid"] == sid
    assert {p: p.read_bytes() for p in figs.rglob("*") if p.is_file()} == before
    # `data` 不拿来碰文件系统：不存在的文件、越界写法都只是「没有」
    assert find(client, "data/nonexistent.log", pj=mine).get_json() == {"session": None}
    assert find(client, "../outside.log", pj=mine).get_json() == {"session": None}


def test_after_the_table_is_reset_nothing_is_found_and_the_switches_are_checked(api, monkeypatch):
    _m, client, _figs, state = api
    sid = start(client, monkeypatch)
    assert find(client).get_json()["session"]["sid"] == sid
    state["prepare"] = False
    r = find(client)
    assert r.status_code == 404 and r.get_json()["code"] == "prepare_disabled"
    state["prepare"], state["taf"] = True, False
    r = find(client)
    assert r.status_code == 404 and r.get_json()["code"] == "taf_disabled"
    state["taf"] = True
    ps.SESSIONS.reset_for_tests()  # 进程重启：会话表在内存里，不持久化
    assert find(client).get_json() == {"session": None}
    ps.SESSIONS.background = False


# --------------------------------------------------------------------------- Codex 定向评审三条的修法
def test_script_and_meta_json_replaced_together_are_refused(api, monkeypatch):
    """期望哈希取自会话内存里已核的候选：脚本与磁盘 `meta.json` 里的哈希被一起改成彼此一致，也不放行。"""
    _m, client, _figs, _s = api
    sid = start(client, monkeypatch, code=MARKED)
    path = cand_script(sid)
    verified = ps.SESSIONS._by_id[sid].cand.checked["script_sha256"]
    new = b"# replaced after the session verified the candidate\nprint('x')\n"
    path.chmod(0o644)
    path.write_bytes(new)
    meta_p = path.parent / dp.META_NAME
    meta = json.loads(meta_p.read_text(encoding="utf-8"))
    meta["script_sha256"] = hashlib.sha256(new).hexdigest()
    meta_p.write_bytes(json.dumps(meta).encode("utf-8"))
    assert ps.SESSIONS._by_id[sid].cand.checked["script_sha256"] == verified  # 会话内存里的没变
    r = get_script(client, sid)
    assert r.status_code == 409 and r.get_json()["code"] == "prepare_candidate_changed"
    assert "replaced after" not in r.get_data(as_text=True)


def _swap_dir_for_link(cdir: Path) -> None:
    """把候选目录改名、原位置换成指向它的链接。Windows 上用**目录联接**（junction）：不需要特权，产品的退路也把它当链接认
    （`IO_REPARSE_TAG_MOUNT_POINT`）——这样没有建符号链接特权的 Windows 账户上这几格也真的在跑，而不是被跳过。"""
    moved = cdir.with_name(cdir.name + "_moved")
    cdir.rename(moved)
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(moved), str(cdir))
    else:
        linkkit.symlink_or_skip(moved, cdir, is_dir=True)


@pytest.mark.parametrize("fallback", [False, True], ids=["dir_fd", "no_dir_fd"])
def test_an_unchanged_candidate_reads_the_same_with_and_without_dir_fd(api, monkeypatch, fallback):
    _m, client, _figs, _s = api
    sid = start(client, monkeypatch, code=MARKED)
    if fallback:
        monkeypatch.setattr(os, "supports_dir_fd", set())  # 没有 `dir_fd` 的平台（Windows）走的退路
    r = get_script(client, sid)
    assert r.status_code == 200
    assert r.get_json()["script"].encode("utf-8") == cand_script(sid).read_bytes()


@pytest.mark.parametrize(
    "when",
    ["after_check", "before_dir_open", "fallback_after_check", "fallback_during_read"],
)
def test_a_candidate_dir_swapped_for_a_link_after_the_check_is_refused(api, monkeypatch, when):
    if when == "before_dir_open" and not (
        os.open in os.supports_dir_fd and os.stat in os.supports_dir_fd
    ):
        pytest.skip(
            "这个平台没有 dir_fd（Windows）：目录句柄那条路径不存在，适用的是 after_check 与两格 fallback"
        )
    _m, client, _figs, _s = api
    sid = start(client, monkeypatch, code=MARKED)
    cdir = cand_script(sid).parent
    if when.startswith("fallback"):
        monkeypatch.setattr(os, "supports_dir_fd", set())
    real_dir = dp.candidate_script_dir
    real_read = pf._read_regular_nofollow
    real_open = os.open
    done = []

    def once():
        if not done:
            done.append(1)
            _swap_dir_for_link(cdir)

    if when in ("after_check", "fallback_after_check"):  # `islink` 检查之后、读取之前

        def swap_after_check(*a, **k):
            out = real_dir(*a, **k)
            once()
            return out

        monkeypatch.setattr(dp, "candidate_script_dir", swap_after_check)
    elif when == "before_dir_open":  # 对目录 `lstat` 之后、打开目录之前

        def swap_before_open(path, *a, **k):
            if os.fspath(path) == str(cdir):
                once()
            return real_open(path, *a, **k)

        monkeypatch.setattr(os, "open", swap_before_open)
        # 判据是 `os.open in os.supports_dir_fd`：换了函数对象之后要让它仍算「支持」，否则会悄悄走退路
        monkeypatch.setattr(os, "supports_dir_fd", {*os.supports_dir_fd, swap_before_open})
    else:  # 没有 dir_fd：文件读了一半的路径上被换（读后再核目录发现）

        def swap_then_read(*a, **k):
            once()
            return real_read(*a, **k)

        monkeypatch.setattr(pf, "_read_regular_nofollow", swap_then_read)
    r = get_script(client, sid)
    assert done, "卡点没有触发"
    assert r.status_code == 409 and r.get_json()["code"] == "prepare_candidate_changed"
    assert MARK not in r.get_data(as_text=True)


def test_find_live_does_no_sweep_and_touches_no_file_system(api, monkeypatch):
    _m, client, _figs, _s = api
    sid = start(client, monkeypatch)
    job = ps.SESSIONS._by_id[sid]

    def forbidden(*_a, **_k):
        raise AssertionError("find_live 不许碰文件系统 / 清扫")

    with monkeypatch.context() as mp:
        mp.setattr(ps.PrepareSessions, "_sweep_locked", forbidden)
        mp.setattr(dp, "candidate_table", forbidden)
        for name in ("stat", "lstat", "scandir", "listdir", "open", "readlink", "access"):
            mp.setattr(os, name, forbidden)
        mp.setattr(builtins, "open", forbidden)
        for name in ("exists", "is_dir", "is_file", "stat", "read_bytes", "read_text", "iterdir"):
            mp.setattr(Path, name, forbidden)
        found = ps.SESSIONS.find_live(job.scope, "data/run1.log")
        assert found is not None and found["sid"] == sid
        assert ps.SESSIONS.find_live(job.scope, "data/nothing.log") is None
        assert ps.SESSIONS.find_live("another-project", "data/run1.log") is None
        assert ps.SESSIONS.find_live(job.scope, "../x") is None


def test_find_live_from_another_project_neither_reads_nor_cleans_a_stale_candidate(
    api, monkeypatch
):
    _m, client, _figs, _s = api
    sid = start(client, monkeypatch)
    job = ps.SESSIONS._by_id[sid]
    cdir = cand_script(sid).parent
    job.ready_at = 0.0  # 早已过了保留时间：`_sweep_locked` 会把它连候选目录一起清掉
    assert ps.SESSIONS.find_live("another-project", "data/run1.log") is None
    assert ps.SESSIONS.find_live("another-project", "data/never.log") is None
    assert cdir.is_dir() and sid in ps.SESSIONS._by_id  # 别的项目的会话与候选目录原样还在
    # 本项目查到的可能是候选已失效的 ready 会话（不清扫的后果）：随后的 get / script 各自核、各自报码
    assert ps.SESSIONS.find_live(job.scope, "data/run1.log")["sid"] == sid
    r = get_script(client, sid)
    assert r.status_code in (404, 409) and r.get_json()["code"].startswith("prepare_")
