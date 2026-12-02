"""「从数据到图」v2 自己的开关 `ai.data_figure.enabled`（engine/ai_data_gate.py）。

判据的主语：量的是**每个接口 / 函数在给定配置下的实际响应**（404 + `taf_disabled` 或不是），不是读开关的函数有没有被调用。
1.0 起的语义：`ai.data_figure.enabled` 是显式布尔值时以它为准，键不存在或不是布尔值时缺省为开；
旧开关 `ai.taf.enabled` 不再影响 `enabled()`，它只管旧表单（`POST /api/ai/data-figure`）与 `ai_bridge._taf_enabled`（默认关）。
"""

from __future__ import annotations

import json

import pytest

from tavotto.engine import (
    ai_bridge,
    ai_data_gate,
    ai_data_propose as P,
    ai_data_task,
    ai_figure_edit,
    ai_history,
    ai_tasks,
    config,
    pool,
    project_watch,
)
from tests.test_ai_data_propose import (
    PNG,
    commit,
    needs_worker,
    propose,
    put,
    simple_rows,
)


def _settings(taf=None, data_figure=None):
    """`taf` / `data_figure`：None = 不写这个键；其它值原样写进 `enabled`（含非布尔）。"""
    out = {}
    if taf is not None:
        out["taf"] = {"enabled": taf}
    if data_figure is not None:
        out["data_figure"] = {"enabled": data_figure}
    return out


@pytest.fixture
def flags(monkeypatch):
    state = {"ai": {}}
    monkeypatch.setattr(config, "ai_settings", lambda: state["ai"])
    return state


@pytest.mark.parametrize(
    ("ai", "expected"),
    [
        (_settings(), True),  # 缺省：开
        (_settings(taf=True), True),  # 缺省 + 旧开：旧开关不影响
        (_settings(taf=False), True),  # 缺省 + 旧关：旧开关不影响
        (_settings(taf=True, data_figure=True), True),
        (_settings(taf=False, data_figure=True), True),  # 显式 True + 旧关
        (_settings(taf=True, data_figure=False), False),  # 显式 False + 旧开：以新开关为准
        (_settings(taf=False, data_figure=False), False),
        (_settings(data_figure=True), True),
        (_settings(data_figure=False), False),
        # 非布尔当缺省（缺省为开），与旧开关取值无关
        (_settings(taf=True, data_figure="true"), True),
        (_settings(taf=False, data_figure="true"), True),
        (_settings(taf=True, data_figure="false"), True),
        (_settings(taf=False, data_figure=1), True),
        (_settings(taf=True, data_figure=0), True),
        ({"taf": {"enabled": True}, "data_figure": "x"}, True),
        ({"data_figure": {}}, True),
        ({"data_figure": {"enabled": None}}, True),
        ({"taf": {"enabled": "true"}}, True),
    ],
)
def test_enabled_truth_table(flags, ai, expected):
    flags["ai"] = ai
    assert ai_data_gate.enabled() is expected


def test_default_is_the_single_place_the_missing_key_falls_back_to(flags, monkeypatch):
    flags["ai"] = {}
    assert ai_data_gate.default() is True
    monkeypatch.setattr(ai_data_gate, "default", lambda: False)
    assert ai_data_gate.enabled() is False  # 缺省只从 default() 来
    flags["ai"] = _settings(data_figure=True)
    assert ai_data_gate.enabled() is True  # 显式值不受 default() 影响
    monkeypatch.setattr(ai_data_gate, "default", lambda: True)
    flags["ai"] = _settings(data_figure=False)
    assert ai_data_gate.enabled() is False


@pytest.fixture
def project(tmp_path, monkeypatch, flags):
    from tavotto import app as m

    m.app.config["TESTING"] = True
    m.reset_projects()
    monkeypatch.setattr(m, "BAKED_DIR", tmp_path / "_baked")
    monkeypatch.setattr(m, "BAKED_PATH", tmp_path / "_legacy_baked.json")
    monkeypatch.setattr(m, "CACHE_DIR", tmp_path / "_cache")
    monkeypatch.setattr(m, "EXPORT_DIR", tmp_path / "exports")
    monkeypatch.setattr(ai_figure_edit, "CANDIDATE_DIR", tmp_path / "cand")
    monkeypatch.setattr(P, "CANDIDATE_ROOT", tmp_path / "propose")
    monkeypatch.setattr(ai_history, "DB_PATH", tmp_path / "hist.sqlite3")
    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "tavotto_registry.json").write_text(
        json.dumps({"version": 1, "scripts": {}}), encoding="utf-8"
    )
    m.open_project(str(figs))
    try:
        yield m, m.app.test_client(), figs, flags
    finally:
        P.reset_for_tests()
        m.reset_projects()
        pool.shutdown_all(figures_dir=str(figs), wait=True)
        project_watch.stop()
        ai_tasks.unregister(ai_data_task.V2_TASK_TYPE)


V2_ENDPOINTS = [
    ("get", "/api/ai/data-files"),
    ("get", "/api/ai/data-understanding"),
    ("post", "/api/ai/data-understanding"),
    ("get", "/api/ai/data-overview?path=data/g.csv"),
    ("get", "/api/ai/data-figure/data-digest?path=data/g.csv"),
    ("get", "/api/ai/data-progress/abc"),
    ("post", "/api/ai/data-progress/abc/cancel"),
    ("post", "/api/ai/data-figure/propose"),
    ("get", "/api/ai/data-figure/understanding/abc"),
    ("get", "/api/ai/data-figure/thumbnail/" + "0" * 24 + "/" + "0" * 12),
    ("post", "/api/ai/data-figure/discard"),
    ("post", "/api/ai/data-figure/commit"),
]


def _call(client, method, url):
    return getattr(client, method)(url, json={}) if method == "post" else client.get(url)


@pytest.mark.parametrize(("method", "url"), V2_ENDPOINTS)
def test_new_off_old_on_every_v2_endpoint_is_404_taf_disabled(project, method, url):
    _, client, figs, flags = project
    flags["ai"] = _settings(taf=True, data_figure=False)
    r = _call(client, method, url)
    assert r.status_code == 404 and r.get_json()["code"] == "taf_disabled"


@pytest.mark.parametrize(("method", "url"), V2_ENDPOINTS)
def test_new_on_old_off_no_v2_endpoint_is_blocked_by_the_old_switch(project, method, url):
    _, client, figs, flags = project
    flags["ai"] = _settings(taf=False, data_figure=True)
    r = _call(client, method, url)
    assert (r.get_json(silent=True) or {}).get("code") != "taf_disabled", url


def test_there_are_twelve_v2_endpoints():
    assert len(V2_ENDPOINTS) == 12


def test_new_off_old_on_leaves_the_old_form_endpoint_unblocked(project):
    _, client, figs, flags = project
    flags["ai"] = _settings(taf=True, data_figure=False)
    assert ai_bridge._taf_enabled() is True
    r = client.post("/api/ai/data-figure", json={})
    assert (r.get_json() or {}).get("code") != "taf_disabled"


def test_new_on_old_off_old_form_and_bridge_stay_off(project):
    _, client, figs, flags = project
    flags["ai"] = _settings(taf=False, data_figure=True)
    r = client.post("/api/ai/data-figure", json={"data": "data/g.csv"})
    assert r.status_code == 404 and r.get_json()["code"] == "taf_disabled"
    assert ai_bridge._taf_enabled() is False
    # 新开关开着：v2 接口不被开关拦
    r2 = client.get("/api/ai/data-files")
    assert r2.status_code == 200


def test_capabilities_reports_both_fields_independently(project):
    _, client, figs, flags = project
    for taf, df, want_taf, want_df in [
        (True, False, True, False),  # 旧开新显式关
        (False, True, False, True),  # 旧关新显式开
        (True, None, True, True),  # 旧开新缺省（开）
        (None, None, False, True),  # 都不写：旧关新开
        (False, None, False, True),  # 旧显式关、新缺省
        (True, True, True, True),
        (False, False, False, False),
    ]:
        flags["ai"] = _settings(taf=taf, data_figure=df)
        caps = client.get("/api/ai/capabilities").get_json()
        assert caps["taf_enabled"] is want_taf
        assert caps["data_figure_enabled"] is want_df


def test_script_inventory_generated_from_follows_the_new_switch(project, monkeypatch):
    m, client, figs, flags = project
    calls = []
    monkeypatch.setattr(
        m.engine_ai_data_overview, "annotate_generated_from", lambda *a, **k: calls.append(1)
    )
    for ai, expect in [
        (_settings(taf=True, data_figure=False), 0),
        (_settings(taf=False, data_figure=True), 1),
    ]:
        flags["ai"] = ai
        calls.clear()
        assert client.get("/api/registry").status_code == 200
        assert len(calls) == expect


@needs_worker
def test_new_on_old_off_v2_propose_thumbnail_commit_works(project):
    _, client, figs, flags = project
    flags["ai"] = _settings(taf=False, data_figure=True)
    put(figs, "data/g.csv", simple_rows())
    r = propose(client)
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    first = body["items"][0]
    t = client.get(first["thumbnail_url"])
    assert t.status_code == 200 and t.data.startswith(PNG)
    c = commit(client, body["session"], first["id"])
    assert c.status_code == 200, c.get_json()
    assert c.get_json()["task"]["outcome"] == "completed"
    # 旧表单与候选副本仍然关着
    r = client.post("/api/ai/data-figure", json={"data": "data/g.csv"})
    assert r.status_code == 404 and r.get_json()["code"] == "taf_disabled"
    assert ai_bridge._taf_enabled() is False
