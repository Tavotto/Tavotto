# ruff: noqa: F811, F401 - `api` / `_adapter_registration_is_cleaned` 是从别的测试文件导入的 fixture
"""1.0 起「从数据到图」默认打开（维护者 2026-11-30 拍板）：什么都不配时的实际响应。

判据的主语：HTTP 响应的状态码与稳定码、能力接口里的布尔字段、连接有没有被探测——不是开关函数有没有被调用。
* 什么都不配：v2 只读接口放行；v1 表单（`POST /api/ai/data-figure`）与 `ai_bridge._taf_enabled()` 仍是关的；
* 显式 `ai.data_figure.enabled=false`：v2 接口回 404 `taf_disabled`；
* 「让 AI 整理数据」的总闸读的是 `ai.data_figure.enabled` 而不是旧开关 `ai.taf.enabled`（issue #2443），
  且仍另需子开关 `ai.data_figure.prepare`（2026-12-04 起缺省为开，显式 false 才关；默认值见 test_ai_data_prepare_default_on.py）。
"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_bridge, ai_data_prepare_session as ps, config
from test_ai_data_prepare_api import (  # noqa: F401 - fixture
    _adapter_registration_is_cleaned,
    api,
    post,
)

START = "/api/ai/data-prepare/start"
BODY = {"data": "data/run1.log"}


@pytest.fixture
def cfg(api, monkeypatch):
    """`api` 夹具里的设置换成可由用例直接写的字典（默认空 = 什么都不配）；能力接口里不起真探测。"""
    m, client, figs, _state = api
    box = {"ai": {}}
    monkeypatch.setattr(config, "ai_settings", lambda: box["ai"])
    monkeypatch.setattr(m.engine_ai, "capabilities", lambda refresh=False: {"agents": []})
    return client, box


def _caps(client) -> dict:
    return client.get("/api/ai/capabilities").get_json()


# --------------------------------------------------------------------------- 1. 什么都不配
def test_nothing_configured_v2_is_reachable_and_v1_stays_off(cfg):
    client, box = cfg
    assert box["ai"] == {}
    r = client.get("/api/ai/data-files?formats=all")
    assert r.status_code == 200
    r = client.post("/api/ai/data-figure", json={"data": "data/run1.log"})
    assert r.status_code == 404 and r.get_json()["code"] == "taf_disabled"
    assert ai_bridge._taf_enabled() is False
    caps = _caps(client)
    assert caps["data_figure_enabled"] is True and caps["taf_enabled"] is False


# --------------------------------------------------------------------------- 2. 显式关
def test_explicit_false_closes_the_v2_endpoints(cfg):
    client, box = cfg
    box["ai"] = {"data_figure": {"enabled": False}}
    r = client.get("/api/ai/data-files?formats=all")
    assert r.status_code == 404 and r.get_json()["code"] == "taf_disabled"
    assert _caps(client)["data_figure_enabled"] is False


# --------------------------------------------------------------------------- 3. issue #2443
@pytest.mark.parametrize("df", [{}, {"enabled": True}], ids=["enabled-missing", "enabled-true"])
def test_prepare_gate_follows_data_figure_enabled_not_the_old_switch(cfg, df):
    client, box = cfg
    box["ai"] = {"data_figure": {**df, "prepare": True}}  # 旧开关 taf.enabled 没开
    assert ai_bridge._taf_enabled() is False
    r = post(client, START, BODY)
    # 闸放行：没有可用连接时走到「没有连接」这一步（稳定码），而不是被总闸 / 子闸拦下
    assert r.status_code == 409 and r.get_json()["code"] == "prepare_no_connection"


def test_prepare_available_is_true_with_a_connection_and_without_the_old_switch(cfg, monkeypatch):
    client, box = cfg
    box["ai"] = {"data_figure": {"prepare": True}}
    monkeypatch.setattr(ps, "pick_connection", lambda: {"kind": "key"})
    caps = _caps(client)
    assert caps["data_prepare_available"] is True and caps["taf_enabled"] is False


def test_prepare_sub_switch_explicit_false_is_prepare_disabled(cfg):
    client, box = cfg
    box["ai"] = {"data_figure": {"enabled": True, "prepare": False}}
    r = post(client, START, BODY)
    assert r.status_code == 404 and r.get_json()["code"] == "prepare_disabled"
    box["ai"] = {"data_figure": {"prepare": False}}
    r = post(client, START, BODY)
    assert r.status_code == 404 and r.get_json()["code"] == "prepare_disabled"


def test_prepare_with_data_figure_explicitly_off_is_taf_disabled(cfg):
    client, box = cfg
    box["ai"] = {"data_figure": {"enabled": False, "prepare": True}}
    r = post(client, START, BODY)
    assert r.status_code == 404 and r.get_json()["code"] == "taf_disabled"
    assert _caps(client)["data_prepare_available"] is False


# --------------------------------------------------------------------------- 4. 子开关显式关着时不探测连接
def test_explicit_false_prepare_is_unavailable_and_the_connection_is_not_probed(cfg, monkeypatch):
    client, box = cfg
    probed = []
    monkeypatch.setattr(ps, "pick_connection", lambda: probed.append(1) or {"kind": "key"})
    box["ai"] = {"data_figure": {"prepare": False}}
    assert _caps(client)["data_prepare_available"] is False
    assert probed == []
