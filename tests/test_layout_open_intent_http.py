"""旧第六层打开顺序用例的单一存储版本：以真实 HTTP 回执验证，不重建格式命名空间。"""

from copy import deepcopy

import pytest

from tavotto.engine import layoutsession
from test_layout_recovery_backend import PD, _pj, _project, client as _client, data_dir as _data_dir

client = _client
data_dir = _data_dir


@pytest.fixture
def env(client, tmp_path):
    project = _project(client, tmp_path, "打开顺序")
    return client, _pj(project["id"])


def _open(env, doc_id, *, repair=False):
    client, headers = env
    response = client.put(
        "/api/layout-session/last",
        headers=headers,
        json={"doc_id": doc_id, "name": doc_id, "repair": repair},
    )
    assert response.status_code == 200, response.get_json()
    return response.get_json()


def _save(env, doc_id, schema=3):
    client, headers = env
    body = deepcopy(PD)
    body["schema"] = schema
    response = client.put(
        f"/api/autosave/{doc_id}?base_revision=absent", headers=headers, json=body
    )
    assert response.status_code == 200, response.get_json()
    return response.get_json()


def _view(env):
    client, headers = env
    response = client.get("/api/layout-session?include_open_intent=1", headers=headers)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    return response.get_json()["open_intent"]


def test_read_is_side_effect_free_and_explicit_opens_ignore_clock_rollback(env, monkeypatch):
    assert _view(env)["status"] == "untracked"
    assert not layoutsession.state_path().exists()
    _save(env, "d_three")
    _save(env, "d_four", 4)
    monkeypatch.setattr(layoutsession, "_now_ms", lambda: 10000)
    _open(env, "d_three")
    first = _view(env)
    monkeypatch.setattr(layoutsession, "_now_ms", lambda: 500)
    _open(env, "d_four")
    second = _view(env)
    assert second["sequence"] == first["sequence"] + 1
    assert second["latest"] == {"doc_id": "d_four", "pointer": "last"}
    _open(env, "d_four")
    assert _view(env)["sequence"] == second["sequence"] + 1


def test_late_body_and_repair_do_not_replace_a_later_explicit_open(env):
    assert _open(env, "d_late")["state"] == "pending"
    _save(env, "d_current", 4)
    _open(env, "d_current")
    prior = _view(env)
    _save(env, "d_late")
    assert _view(env)["latest"] == prior["latest"]
    assert _view(env)["sequence"] == prior["sequence"]
    assert _open(env, "d_late", repair=True)["state"] == "superseded"


def test_pending_reopen_is_new_intent_but_metadata_repair_keeps_sequence(env, monkeypatch):
    _open(env, "d_pending")
    _save(env, "d_other")
    _open(env, "d_other")
    first = _view(env)
    _open(env, "d_pending")
    second = _view(env)
    assert second["sequence"] == first["sequence"] + 1

    def fail(*args, **kwargs):
        raise layoutsession.SessionStateUnavailable("injected metadata failure")

    with monkeypatch.context() as patch:
        patch.setattr(layoutsession, "commit_slot", fail)
        assert _save(env, "d_pending", 4)["metadata"] == "failed"
    client, headers = env
    before = client.get("/api/autosave/d_pending", headers=headers).data
    assert _open(env, "d_pending", repair=True)["state"] == "durable"
    assert client.get("/api/autosave/d_pending", headers=headers).data == before
    assert _view(env)["sequence"] == second["sequence"]
    assert _view(env)["latest"] == {"doc_id": "d_pending", "pointer": "last"}
