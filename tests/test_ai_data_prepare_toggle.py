# ruff: noqa: F811, F401 - `project` / `two_keys` / `real_settings` 等是从别的测试文件导入的 fixture
"""AI 菜单里「让 AI 整理数据」那一项的后端：读写子开关 `ai.data_figure.prepare`（ADR 0215 2026-12-04 修订「应用内开关」）。

判据的主语：落盘的配置值（显式布尔）、HTTP 响应的状态码与稳定码、能力接口里的 `data_prepare_available`——不是函数有没有被调用。
* `GET /api/ai/data-understanding` 与 `/api/ai/data-files` 的 `understanding.prepare` = 子开关此刻的值（缺省开）；
* `POST {prepare: false}` 落成布尔 `false`、`{prepare: true}` 落成布尔 `true`（不删键），立即生效：`start` 回 `prepare_disabled` / 不再回，能力位随之翻；
* 只写这一个键：`data_figure` 里别的键（`feedback` 等）与「读懂数据」的选择不动，反之亦然；
* 总开关 `ai.data_figure.enabled` 显式 `false` 时整个接口 404 `taf_disabled`，什么都不写；
* 不是纯 `{prepare: <布尔>}` 的 body = 400 `propose_input_invalid`，什么都不写；写盘失败 = 5xx 且配置与开关值都不变。
"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_prepare_session as ps, config
from tests.test_ai_data_propose import put  # noqa: F401
from tests.test_ai_data_roles import isolate, project  # noqa: F401
from tests.test_ai_data_understanding_choice import (  # noqa: F401
    no_cached_capabilities,
    real_settings,
    two_keys,
    with_sub,
)

URL = "/api/ai/data-understanding"
START = "/api/ai/data-prepare/start"


def stored() -> object:
    """磁盘上 `ai.data_figure.prepare` 的原始值（没有 = 缺键）。"""
    block = config.load()["ai"].get("data_figure")
    return block.get("prepare", "<absent>") if isinstance(block, dict) else "<absent>"


def got(client) -> dict:
    return client.get(URL).get_json()["understanding"]


@pytest.fixture
def conn(project, real_settings, two_keys, monkeypatch):
    """有可用的 Key 连接、能力接口不去探测本机命令行。"""
    m, client, figs, state = project
    monkeypatch.setattr(m.engine_ai, "capabilities", lambda refresh=False: {"agents": []})
    monkeypatch.setattr(ps, "pick_connection", lambda: {"kind": "key"})
    return client, state


def caps(client) -> bool:
    return client.get("/api/ai/capabilities").get_json()["data_prepare_available"]


def test_default_is_on_and_reported(conn):
    client, _state = conn
    assert stored() == "<absent>"
    assert got(client)["prepare"] is True
    assert caps(client) is True


def test_off_writes_explicit_false_and_takes_effect_at_once(conn):
    client, _state = conn
    r = client.post(URL, json={"prepare": False})
    assert r.status_code == 200 and r.get_json()["understanding"]["prepare"] is False
    assert stored() is False  # 布尔 false，不是字符串、不是 null、不是缺键
    assert got(client)["prepare"] is False
    assert caps(client) is False
    s = client.post(START, json={"data": "data/run1.log"})
    assert s.status_code == 404 and s.get_json()["code"] == "prepare_disabled"


def test_on_again_writes_explicit_true_and_restores(conn):
    client, _state = conn
    client.post(URL, json={"prepare": False})
    r = client.post(URL, json={"prepare": True})
    assert r.status_code == 200 and r.get_json()["understanding"]["prepare"] is True
    assert stored() is True
    assert ps.prepare_enabled() is True
    assert caps(client) is True
    s = client.post(START, json={"data": "data/run1.log"})
    assert s.get_json().get("code") != "prepare_disabled"


def test_get_and_data_files_agree(conn):
    client, state = conn
    client.post(URL, json={"prepare": False})
    assert got(client)["prepare"] is False
    files = client.get("/api/ai/data-files?formats=all").get_json()
    assert files["understanding"]["prepare"] is False
    client.post(URL, json={"prepare": True})
    assert (
        client.get("/api/ai/data-files?formats=all").get_json()["understanding"]["prepare"] is True
    )


def test_only_the_prepare_key_changes_both_ways(conn):
    client, _state = conn
    cfg = config.load()
    cfg["ai"]["data_figure"] = {"feedback": True, "enabled": True}
    config.save(cfg)
    client.post(URL, json={"mode": "connection", "connection": "b"})
    before = got(client)
    client.post(URL, json={"prepare": False})
    block = config.load()["ai"]["data_figure"]
    assert block == {"feedback": True, "enabled": True, "prepare": False}
    after = got(client)
    assert {k: v for k, v in after.items() if k != "prepare"} == {
        k: v for k, v in before.items() if k != "prepare"
    }
    # 反过来：换「读懂数据」用的 AI 不动子开关
    client.post(URL, json={"mode": "off"})
    assert stored() is False
    client.post(URL, json={"prepare": True})
    client.post(URL, json={"mode": "auto"})
    assert stored() is True and got(client)["prepare"] is True


@pytest.mark.parametrize("junk", ["garbage", 3, None, ["x"]], ids=repr)
def test_malformed_existing_block_is_rebuilt(conn, junk):
    """配置里 `data_figure` 不是对象：写入时按空对象重建（不抛、不丢别的 `ai` 键）。直接走落盘函数——夹具的设置覆盖层本身读不了畸形块。"""
    cfg = config.load()
    cfg["ai"]["data_figure"] = junk
    cfg["ai"]["keep_me"] = 1
    config.save(cfg)
    config.set_data_figure_prepare(False)
    ai = config.load()["ai"]
    assert ai["data_figure"] == {"prepare": False} and ai["keep_me"] == 1


def test_master_switch_off_hides_the_endpoint_and_writes_nothing(conn):
    client, state = conn
    state["taf"] = False  # `real_settings` 里它控制 `ai.data_figure.enabled`
    r = client.post(URL, json={"prepare": False})
    assert r.status_code == 404 and r.get_json()["code"] == "taf_disabled"
    assert stored() == "<absent>"
    assert client.get(URL).status_code == 404


@pytest.mark.parametrize(
    "body",
    [
        {"prepare": "false"},
        {"prepare": 0},
        {"prepare": 1},
        {"prepare": None},
        {"prepare": []},
        {"prepare": False, "mode": "off"},
        {"prepare": True, "connection": "a"},
        {"prepare": False, "api_key": "sk-evil"},
    ],
    ids=repr,
)
def test_non_boolean_or_mixed_bodies_are_rejected_and_write_nothing(conn, body):
    client, _state = conn
    r = client.post(URL, json=body)
    assert r.status_code == 400 and r.get_json()["code"] == "propose_input_invalid"
    assert "sk-evil" not in r.get_data(as_text=True)
    assert stored() == "<absent>" and ps.prepare_enabled() is True


def test_a_failed_write_changes_nothing(conn, monkeypatch):
    client, _state = conn

    def boom(_cfg):
        raise OSError("disk full")

    monkeypatch.setattr(config, "save", boom)
    r = client.post(URL, json={"prepare": False})
    assert r.status_code >= 500
    monkeypatch.undo()
    assert stored() == "<absent>"
    assert ps.prepare_enabled() is True


def test_turning_off_does_not_touch_a_running_job_registry_or_the_choice(conn):
    """关掉整理不动「读懂数据」的选择与它的任务登记（那是另一条路）。"""
    client, _state = conn
    before = got(client)
    client.post(URL, json={"prepare": False})
    after = got(client)
    for k in ("state", "mode", "connection", "options"):
        assert after[k] == before[k]


def _spy_cancel(monkeypatch, *, boom=False):
    seen = []

    def fake(scope):
        seen.append(scope)
        if boom:
            raise RuntimeError("cancel failed")
        return 0

    monkeypatch.setattr(ps.SESSIONS, "cancel_scope", fake)
    return seen


def test_off_cancels_running_sessions_of_every_project_and_on_does_not(conn, monkeypatch):
    client, _state = conn
    seen = _spy_cancel(monkeypatch)
    client.post(URL, json={"prepare": True})
    assert seen == []
    client.post(URL, json={"prepare": False})
    assert seen == [None]  # 应用级开关：所有项目


def test_a_failing_cancel_does_not_fail_the_write_and_is_logged(conn, monkeypatch, caplog):
    client, _state = conn
    _spy_cancel(monkeypatch, boom=True)
    with caplog.at_level("WARNING", logger="tavotto"):
        r = client.post(URL, json={"prepare": False})
    assert r.status_code == 200 and r.get_json()["understanding"]["prepare"] is False
    assert stored() is False
    assert any("取消在跑的整理失败" in rec.getMessage() for rec in caplog.records)


def test_a_failed_write_does_not_cancel_anything(conn, monkeypatch):
    client, _state = conn
    seen = _spy_cancel(monkeypatch)
    monkeypatch.setattr(config, "save", lambda _c: (_ for _ in ()).throw(OSError("disk full")))
    r = client.post(URL, json={"prepare": False})
    assert r.status_code >= 500 and seen == []


def test_understanding_reports_whether_prepare_has_a_usable_connection(conn, monkeypatch):
    """`prepare_connection` = `pick_connection()` 有没有（Key / 账号登录 / 内置 AI / 用户指定的订阅 CLI；没有 = false）；GET / `/api/ai/data-files` / POST 同值。
    界面据它决定整理输入框出不出现，不在前端另写一套规则（内置 AI 不在「读懂数据」的可选清单里，只看清单会误判）。"""
    client, _state = conn
    assert got(client)["prepare_connection"] is True
    assert got(client)["prepare_connection_kind"] == "key", "自己的 Key / 账号登录"
    monkeypatch.setattr(
        ps, "pick_connection", lambda: {"hosted": True, "provider_id": "tavotto-agent"}
    )
    assert got(client)["prepare_connection_kind"] == "hosted", "内置 AI：界面据此换隐私说明那一句"
    monkeypatch.setattr(
        ps,
        "pick_connection",
        lambda: {"kind": "cli", "agent": "codex", "model": "m", "conn_id": "sub:codex"},
    )
    assert got(client)["prepare_connection"] is True
    assert got(client)["prepare_connection_kind"] == "cli", "订阅登录：界面据此换隐私说明那一句"
    monkeypatch.setattr(ps, "pick_connection", lambda: None)
    assert got(client)["prepare_connection_kind"] is None
    assert got(client)["prepare_connection"] is False
    assert (
        client.get("/api/ai/data-files?formats=all").get_json()["understanding"][
            "prepare_connection"
        ]
        is False
    )
    assert (
        client.post(URL, json={"prepare": True}).get_json()["understanding"]["prepare_connection"]
        is False
    )

    def boom():
        raise RuntimeError("probe failed")

    monkeypatch.setattr(ps, "pick_connection", boom)
    assert got(client)["prepare_connection"] is False, "探测异常 = 不可用，不让读取失败"
