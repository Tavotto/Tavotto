"""`GET /api/handoff/open-projects`：宿主给了空文件夹时，MCP 进程问桌面「此刻打开着哪些项目」（ADR 0009 §1c）。

主语：**桌面 sidecar 的认证面与响应内容**，在每个请求那一刻。scoped 只读交接状态 token 与 render-status 是同一枚，
**只认 GET 这两个路径**；响应只有 `projects`（绝对路径）与 `default`，教程副本 / 数据目录之下 / 已不是目录的不列。
"""

from __future__ import annotations

import shutil

import pytest

from tavotto import app as m, security
from tavotto.engine import session_client

PORT = 5622
PATH = session_client.OPEN_PROJECTS_PATH


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    yield


@pytest.fixture
def guarded():
    state = security.SessionState("boot-nonce")
    state.port = PORT
    m.app.config[security.STATE_KEY] = state
    yield state
    m.app.config.pop(security.STATE_KEY, None)


@pytest.fixture
def opened(tmp_path):
    """两个真项目 + 它们在 PROJECTS 里；用例结束还原。"""
    # PROJECTS / DEFAULT_PROJECT 是进程级全局：同一进程里先跑的用例若没清掉自己开的项目，会漏进列表
    # （CI 分片 9 上 `…/figs` 的来源）。先清空，用例结束整体还原。
    saved = (dict(m.PROJECTS), m.DEFAULT_PROJECT)
    m.PROJECTS.clear()
    m.DEFAULT_PROJECT = None
    client = m.app.test_client()
    made = []
    for name in ("alpha", "beta"):
        d = tmp_path / name
        d.mkdir()
        body = client.post(
            "/api/projects/open", json={"path": str(d), "default": name == "alpha"}
        ).get_json()
        made.append((d.resolve(), body["id"]))
    yield made
    m.PROJECTS.clear()
    m.PROJECTS.update(saved[0])
    m.DEFAULT_PROJECT = saved[1]


def _get(*, token=None, path=PATH, base=f"http://127.0.0.1:{PORT}", headers=None):
    h = dict(headers or {})
    if token is not None:
        h[session_client.AUTH_HEADER] = token
    return m.app.test_client().get(path, headers=h, base_url=base)


def test_endpoint_rejects_missing_and_wrong_credentials(guarded):
    assert _get().status_code == 401
    assert _get(token="wrong").status_code == 401
    assert _get(token="").status_code == 401


def test_the_scoped_token_works_on_get_only(guarded):
    assert _get(token=guarded.status_token).status_code == 200
    r = m.app.test_client().post(
        PATH,
        headers={session_client.AUTH_HEADER: guarded.status_token},
        base_url=f"http://127.0.0.1:{PORT}",
    )
    assert r.status_code == 401


def test_the_scoped_token_is_still_rejected_on_other_paths(guarded):
    for path in (
        "/api/projects",
        "/api/projects/recent",
        "/api/handoff/open-projects-x",
        "/api/session/ping",
    ):
        assert _get(token=guarded.status_token, path=path).status_code == 401, path


def test_the_full_secret_also_works_in_browser_mode(guarded):
    guarded.api_secret = "full-secret"
    assert _get(token="full-secret").status_code == 200


def test_host_and_origin_are_enforced(guarded):
    tok = guarded.status_token
    assert _get(token=tok, base="http://localhost:%d" % PORT).status_code == 403
    assert _get(token=tok, headers={"Origin": "http://evil.example"}).status_code == 403


def test_it_lists_exactly_the_open_projects_and_nothing_else(opened, guarded):
    body = _get(token=guarded.status_token).get_json()
    assert set(body) == {"projects", "default"}
    paths = {str(p) for p, _ in opened}
    assert set(body["projects"]) == paths
    assert body["default"] == str(opened[0][0])


def test_tutorial_data_dir_and_vanished_projects_are_not_listed(
    opened, guarded, tmp_path, monkeypatch
):
    gone = opened[1][0]
    shutil.rmtree(gone)  # 已不是目录
    inside_data = tmp_path / "data" / "scratch"
    inside_data.mkdir(parents=True)
    pid = m._project_id(inside_data.resolve())
    ctx = m.PROJECTS[opened[0][1]]
    clone = type(ctx).__new__(type(ctx))
    clone.__dict__.update(ctx.__dict__)
    clone.path, clone.id = inside_data.resolve(), pid
    m.PROJECTS[pid] = clone
    try:
        body = _get(token=guarded.status_token).get_json()
    finally:
        m.PROJECTS.pop(pid, None)
    assert body["projects"] == [str(opened[0][0])]


def test_a_tutorial_copy_is_not_listed(opened, guarded, monkeypatch):
    monkeypatch.setattr(
        m.engine_tutorial, "is_tutorial_path", lambda p: str(p) == str(opened[1][0])
    )
    assert _get(token=guarded.status_token).get_json()["projects"] == [str(opened[0][0])]


def test_no_project_open_is_an_empty_list_not_an_error(guarded, monkeypatch):
    monkeypatch.setattr(m, "PROJECTS", {})
    monkeypatch.setattr(m, "DEFAULT_PROJECT", None)
    assert _get(token=guarded.status_token).get_json() == {"projects": [], "default": None}
