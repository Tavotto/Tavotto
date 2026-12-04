# ruff: noqa: F811, F401 - `api` / `_adapter_registration_is_cleaned` 是从别的测试文件导入的 fixture
"""子开关 `ai.data_figure.prepare`（「让 AI 整理数据」）自 2026-12-04 起默认打开（ADR 0215 同日修订）。

判据的主语：HTTP 响应的状态码与稳定码、能力接口里的布尔字段——不是开关函数有没有被调用。
* 什么都不配：不回 `prepare_disabled`（走到「没有连接」）；有内置循环能用的连接时 `data_prepare_available` 为 true；
* 显式 `false`：回 404 `prepare_disabled`，`data_prepare_available` 为 false 且不探测连接；
* 非布尔值（"false"、0、None……）：与总开关 `ai.data_figure.enabled` 同一口径——**不算显式，取缺省（开）**；
* 总开关显式关着：整理仍不可用（两道闸的关系不变）；
* 连接条件不满足（没有连接 / 只有订阅连接）：`data_prepare_available` 仍为 false——连接判定一个字没放松。
"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_gate, ai_data_prepare_session as ps, config
from test_ai_data_prepare_api import (  # noqa: F401 - fixture
    _adapter_registration_is_cleaned,
    api,
    post,
)

START = "/api/ai/data-prepare/start"
BODY = {"data": "data/run1.log"}


@pytest.fixture
def cfg(api, monkeypatch):
    m, client, _figs, _state = api
    box = {"ai": {}}
    monkeypatch.setattr(config, "ai_settings", lambda: box["ai"])
    monkeypatch.setattr(m.engine_ai, "capabilities", lambda refresh=False: {"agents": []})
    return client, box


def _caps(client) -> dict:
    return client.get("/api/ai/capabilities").get_json()


def test_nothing_configured_prepare_is_on_and_reaches_the_connection_step(cfg):
    client, box = cfg
    assert box["ai"] == {}
    r = post(client, START, BODY)
    assert r.status_code == 409 and r.get_json()["code"] == "prepare_no_connection"
    assert ps.prepare_enabled() is True


def test_nothing_configured_with_a_key_connection_is_available(cfg, monkeypatch):
    client, box = cfg
    monkeypatch.setattr(ps, "pick_connection", lambda: {"kind": "key"})
    assert _caps(client)["data_prepare_available"] is True


def test_explicit_false_is_prepare_disabled_and_not_available_and_not_probed(cfg, monkeypatch):
    client, box = cfg
    probed = []
    monkeypatch.setattr(ps, "pick_connection", lambda: probed.append(1) or {"kind": "key"})
    box["ai"] = {"data_figure": {"prepare": False}}
    r = post(client, START, BODY)
    assert r.status_code == 404 and r.get_json()["code"] == "prepare_disabled"
    assert _caps(client)["data_prepare_available"] is False
    assert probed == []


@pytest.mark.parametrize("value", ["false", "False", 0, None, [], {}], ids=repr)
def test_non_boolean_values_are_not_explicit_and_take_the_default(cfg, value):
    """与 `ai_data_gate.enabled()` 同一口径：只有真正的布尔值算显式；其余一律取缺省（开）。"""
    client, box = cfg
    box["ai"] = {"data_figure": {"prepare": value}}
    assert ps.prepare_enabled() is True
    r = post(client, START, BODY)
    assert r.status_code == 409 and r.get_json()["code"] == "prepare_no_connection"
    # 总开关同样：非布尔值取缺省
    box["ai"] = {"data_figure": {"enabled": value}}
    assert ai_data_gate.enabled() is True


def test_explicit_true_is_still_on(cfg):
    client, box = cfg
    box["ai"] = {"data_figure": {"prepare": True}}
    assert ps.prepare_enabled() is True


def test_the_data_figure_block_not_being_a_dict_takes_the_default(cfg):
    client, box = cfg
    box["ai"] = {"data_figure": "off"}
    assert ps.prepare_enabled() is True


def test_master_switch_off_keeps_prepare_unavailable(cfg, monkeypatch):
    client, box = cfg
    monkeypatch.setattr(ps, "pick_connection", lambda: {"kind": "key"})
    box["ai"] = {"data_figure": {"enabled": False}}  # 子开关缺省 = 开，但总开关关着
    r = post(client, START, BODY)
    assert r.status_code == 404 and r.get_json()["code"] == "taf_disabled"
    assert _caps(client)["data_prepare_available"] is False
    box["ai"] = {"data_figure": {"enabled": False, "prepare": True}}
    assert _caps(client)["data_prepare_available"] is False


def test_connection_conditions_are_unchanged_when_the_switch_is_on(cfg, monkeypatch):
    client, box = cfg
    monkeypatch.setattr(
        ps, "pick_connection", lambda: None
    )  # 没有内置循环能用的连接（含只有订阅连接）
    assert _caps(client)["data_prepare_available"] is False
    monkeypatch.setattr(ps, "pick_connection", lambda: {"kind": "key"})
    assert _caps(client)["data_prepare_available"] is True
