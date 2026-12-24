"""修改方案端点（ADR 0206 §一，`/api/change-plans*`）：用假 worker 与假模型走完整条后台任务链，**不真起 worker、不真调模型**。

判据的主语：

* 「只算不写」量的是**假 worker 收到的调用序列**（B0 出图 → 候选 override → 候选出图 → 还原 override(B0)）与项目目录的文件快照；
* 「热态不变」量的是 worker 最后一次收到的 override 列表 == B0，且没有被作废（`pool.invalidate` 没被调）；
* 「终态都有稳定 code」量的是轮询到的 `state` / `code`，不是 HTTP 500。
"""

from __future__ import annotations

import base64
import copy
import json
import threading
import time

import pytest

from tavotto.engine import ai_structured, changeplan as cp, pool as engine_pool
from tests.test_changeplan import BASE, COMMENTS, ch

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)
B0 = [{"gid": "ax0.title", "prop": "fontsize", "value": 8}]


class FakeWorker:
    script_name = "fig.py"
    figures_dir = "/changeplan-test-figures"
    execution_replaces_current = False

    def __init__(self):
        self.calls: list[tuple[str, list]] = []
        self.ignored: set[str] = set()  # 渲染时被静默跳过的 prop
        self.warn = lambda patches: []
        self.explode_on = None  # 候选 override 抛 WorkerError
        self.on_snapshot = None

    def _manifest(self, patches):
        out = json.loads(json.dumps(BASE))
        for p in patches:
            if p["prop"] in self.ignored:
                continue
            for e in out["elements"]:
                if e["gid"] == p["gid"]:
                    for f in e["editable"]:
                        if f["prop"] == p["prop"]:
                            f["value"] = p["value"]
        return out

    def preview_png_snapshot(self, stem, patches, width, **_kw):
        self.calls.append(("snap", list(patches)))
        if self.on_snapshot:
            self.on_snapshot(patches)
        return {"png": base64.b64encode(PNG).decode(), "manifest": self._manifest(patches)}

    def override(self, stem, patches, preview_dpi=None, inline_svg=False):
        self.calls.append(("override", list(patches)))
        if self.explode_on and self.explode_on(patches):
            raise engine_pool.WorkerError("渲染炸了（模拟）")
        return {"manifest": self._manifest(patches), "warnings": self.warn(patches)}


@pytest.fixture
def env(tmp_path, monkeypatch):
    from tavotto import app as m

    m.app.config["TESTING"] = True
    m.reset_projects()
    monkeypatch.setattr(m, "BAKED_DIR", tmp_path / "_baked")
    monkeypatch.setattr(m, "BAKED_PATH", tmp_path / "_legacy_baked.json")
    monkeypatch.setattr(m, "CACHE_DIR", tmp_path / "_cache")
    monkeypatch.setattr(cp.config, "data_dir", lambda: tmp_path / "data")
    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "fig.py").write_text("print('v1')\n", encoding="utf-8")
    m.open_project(str(figs))
    worker = FakeWorker()
    retired: list[tuple] = []
    monkeypatch.setattr(m, "_resolve_engine_worker", lambda rel_id, **kw: (worker, "Kin"))
    monkeypatch.setattr(
        m.engine_pool,
        "invalidate",
        lambda script, root=None, run=None, **kw: retired.append((script, root)),
    )
    monkeypatch.setattr(cp, "_PRECHECK", lambda cid=None: (True, ""))
    monkeypatch.setattr(cp, "_RESOLVE", lambda budget=None: ({"kind": "fake"}, "", ""))
    monkeypatch.setattr(cp, "_TASKS", {})
    monkeypatch.setattr(cp, "_BY_FIGURE", {})
    monkeypatch.setattr(cp, "_BY_RID", {})
    model = Model()
    monkeypatch.setattr(cp, "_CALL", model)
    try:
        yield m, m.app.test_client(), figs, worker, model, retired
    finally:
        m.reset_projects()


class Model:
    """假的 `call_structured`：`result` 是模型回的 JSON（过 `validate`）或一个现成的 `StructuredResult`。"""

    def __init__(self):
        self.result = {
            "groups": [{"comment_id": "c1", "changes": [ch("ax0.line0", "linewidth", 3)]}],
            "unhandled": [{"comment_id": "c2", "reason": "needs_script"}],
        }
        self.calls = 0
        self.before = None

    def __call__(self, **kw):
        self.calls += 1
        if self.before:
            self.before()
        if isinstance(self.result, ai_structured.StructuredResult):
            return self.result
        return ai_structured.StructuredResult(True, value=kw["validate"](self.result))


def _comments():
    return [{**c, "v": 1, "created_at": "2026-11-24T00:00:00Z", "replies": []} for c in COMMENTS]


def post(client, **over):
    body = {"id": "Kin.pdf", "patches": B0, "source": "review", "comments": _comments(), **over}
    return client.post("/api/change-plans", json=body)


def wait(client, plan_id, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        out = client.get(f"/api/change-plans/{plan_id}").get_json()
        if out.get("state") != "running":
            return out
        time.sleep(0.01)
    raise AssertionError("方案任务没有在时限内结束")


def run(client, **over):
    resp = post(client, **over)
    assert resp.status_code == 202, resp.get_json()
    return wait(client, resp.get_json()["plan_id"])


def tree(figs):
    return sorted(
        (p.relative_to(figs).as_posix(), p.stat().st_size) for p in figs.rglob("*") if p.is_file()
    )


# --------------------------------------------------------------------------- 成功路径
def test_success_gives_a_plan_computed_from_the_rendered_manifests(env):
    m, client, figs, worker, model, retired = env
    before_tree = tree(figs)
    out = run(client)
    assert out["state"] == "ready" and "code" not in out
    plan = out["plan"]
    assert plan["source"] == "review" and plan["version"] == 1
    assert plan["base"]["target"] == "Kin.pdf" and plan["base"]["fingerprint"].startswith("sha256:")
    (group,) = plan["groups"]
    assert group["comment_id"] == "c1" and group["label"] == "线太细了" and group["atomic"] is False
    patch = {"gid": "ax0.line0", "prop": "linewidth", "value": 3, "identity": "id-line0"}
    assert group["changes"] == [
        {"target_gid": "ax0.line0", "prop": "linewidth", "before": 1.5, "after": 3, "patch": patch}
    ]
    assert plan["base_patches"] == B0
    assert plan["candidate_patches"] == cp.patchspec.canonicalize(B0 + [patch])
    assert (
        group["boxes"]["before"]
        == group["boxes"]["after"]
        == [{"gid": "ax0.line0", "box": [0.1, 0.2, 0.3, 0.1]}]
    )
    assert {u["comment_id"]: u["reason"] for u in plan["unhandled"]} == {"c2": "needs_script"}
    assert plan["preview"] == {
        "before": f"/api/change-plans/{plan['id']}/before.png",
        "after": f"/api/change-plans/{plan['id']}/after.png",
    }
    for name in ("before", "after"):
        img = client.get(plan["preview"][name])
        assert img.status_code == 200 and img.data == PNG and img.mimetype == "image/png"
    # 调用序列：B0 出图 → 基线 override(B0) → 候选 override → 候选出图；不还原 B0（那可能已过期），而是作废 worker、要求前端重放
    kinds = [k for k, _ in worker.calls]
    assert kinds == ["snap", "override", "override", "snap"]
    assert worker.calls[0][1] == worker.calls[1][1] == B0
    assert (
        worker.calls[2][1]
        == worker.calls[3][1]
        == B0 + [{"gid": "ax0.line0", "prop": "linewidth", "value": 3, "identity": "id-line0"}]
    )
    assert len(retired) == 1 and out["replay_required"] is True and plan["replay_required"] is True
    assert tree(figs) == before_tree  # 项目目录一个字节没动
    rev = m.engine_preparation._script_revision(str(figs), "fig.py")
    assert plan["base"]["fingerprint"] == cp.fingerprint(rev, B0)
    assert model.calls == 1


def test_prompt_sent_to_the_model_carries_comments_as_data_and_the_real_elements(env):
    _m, client, _figs, _worker, model, _retired = env
    seen = {}
    real = model.__call__

    def spy(**kw):
        seen.update(kw)
        return real(**kw)

    cp._CALL = spy
    run(client)
    assert "线太细了" in seen["user"] and "已经处理过" not in seen["user"]
    assert "ax0.line0" in seen["user"] and "ax0.hidden" not in seen["user"]


# --------------------------------------------------------------------------- 同步终态
def test_native_figures_are_refused_before_any_render(env, monkeypatch):
    m, client, _figs, worker, model, _retired = env
    monkeypatch.setattr(m, "_specfix_profile", lambda rel: m.engine_enginesession.PROFILE_NATIVE)
    resp = post(client)
    assert resp.status_code == 409
    body = resp.get_json()
    assert body["code"] == "change_plan_native_unsupported" and body["params"] == {
        "product": "Tavotto"
    }
    assert worker.calls == [] and model.calls == 0


def test_a_figure_without_a_script_is_refused(env, monkeypatch):
    m, client, _figs, worker, model, _retired = env
    from werkzeug.exceptions import NotFound

    def gone(rel_id, **kw):
        raise NotFound()

    monkeypatch.setattr(m, "_resolve_engine_worker", gone)
    resp = post(client)
    assert resp.status_code == 409 and resp.get_json()["code"] == "change_plan_not_editable"
    assert worker.calls == [] and model.calls == 0


@pytest.mark.parametrize(
    "reason,code",
    [
        ("no_connection", "change_plan_no_connection"),
        ("unsupported_connection", "change_plan_unsupported_connection"),
    ],
)
def test_no_usable_ai_connection_is_a_409_before_anything_runs(env, monkeypatch, reason, code):
    _m, client, _figs, worker, model, _retired = env
    monkeypatch.setattr(cp, "_PRECHECK", lambda: (False, reason))
    resp = post(client)
    assert resp.status_code == 409 and resp.get_json()["code"] == code
    assert worker.calls == [] and model.calls == 0


def test_a_connection_the_sync_precheck_cannot_judge_fails_in_the_thread_with_the_same_code(
    env, monkeypatch
):
    _m, client, _figs, worker, model, _retired = env
    monkeypatch.setattr(cp, "_RESOLVE", lambda budget=None: (None, "no_connection", "none"))
    out = run(client)  # 预检放行（判不了），线程里真解析才发现没有
    assert out["state"] == "failed" and out["code"] == "change_plan_no_connection"
    assert [k for k, _ in worker.calls] == ["snap"] and model.calls == 0


def test_the_default_precheck_never_probes_for_cli_connections(monkeypatch):
    from tavotto.engine import ai_bridge, ai_connections

    def probe(*a, **k):
        raise AssertionError("同步预检不许探测 CLI")

    monkeypatch.setattr(ai_connections, "builtin_forced", lambda: None)
    monkeypatch.setattr(ai_connections, "first_key_connection", lambda refresh=False: None)
    monkeypatch.setattr(ai_bridge, "capabilities", probe)
    monkeypatch.setattr(ai_bridge, "capabilities_if_cached", lambda: None)
    assert cp._default_precheck() == (True, "")  # 还没探测过：判不了，放行
    monkeypatch.setattr(ai_bridge, "capabilities_if_cached", lambda: {"connections": []})
    assert cp._default_precheck() == (False, "no_connection")  # 缓存有、没有可用连接：判得定
    monkeypatch.setattr(ai_connections, "builtin_forced", lambda: False)
    assert cp._default_precheck() == (False, "no_connection")
    monkeypatch.setattr(ai_connections, "builtin_forced", lambda: None)
    monkeypatch.setattr(
        ai_connections, "first_key_connection", lambda refresh=False: {"kind": "key"}
    )
    assert cp._default_precheck() == (True, "")


@pytest.mark.parametrize(
    "over,code",
    [
        ({"comments": []}, "change_plan_no_comments"),
        ({"comments": [dict(c, resolved=True) for c in _comments()]}, "change_plan_no_comments"),
        ({"comments": "x"}, "invalid_change_plan"),
        ({"comments": None, "share_id": None}, "invalid_change_plan"),
        ({"share_id": "rs_AAAAAAAAAAAAAAAA"}, "invalid_change_plan"),  # 与 comments 二选一
        ({"source": "assistant"}, "invalid_change_plan"),
        ({"id": ""}, "invalid_change_plan"),
        ({"patches": "x"}, "invalid_change_plan"),
        ({"client_request_id": "short"}, "invalid_change_plan"),
        ({"figure_origin": {}}, "invalid_change_plan"),
        ({"patches": [{"gid": "a"}]}, "invalid_patches"),
    ],
)
def test_bad_requests_get_a_stable_code_and_start_nothing(env, over, code):
    _m, client, _figs, worker, model, _retired = env
    resp = post(client, **over)
    assert resp.status_code == 400 and resp.get_json()["code"] == code
    assert worker.calls == [] and model.calls == 0 and cp._TASKS == {}


def test_a_non_object_body_is_a_stable_400(env):
    _m, client, *_ = env
    resp = client.post("/api/change-plans", data="[1,2]", content_type="application/json")
    assert resp.status_code == 400 and resp.get_json()["code"] == "invalid_change_plan"


# --------------------------------------------------------------------------- 后台终态
@pytest.mark.parametrize("reason,code", sorted(cp.MODEL_FAILURE_CODES.items()))
def test_every_model_failure_reason_ends_as_a_failed_task_with_its_code(env, reason, code):
    _m, client, _figs, worker, model, retired = env
    model.result = ai_structured.StructuredResult(False, reason=reason, detail="x")
    out = run(client)
    assert out["state"] == "failed" and out["code"] == code and out["error"]
    assert [k for k, _ in worker.calls] == ["snap"]  # 只渲染过 B0（状态中立）
    assert retired == []
    assert client.get(f"/api/change-plans/{out['plan_id']}/after.png").status_code == 404


def test_a_model_reply_with_nothing_usable_is_an_empty_plan_not_an_error(env):
    _m, client, _figs, worker, model, _retired = env
    model.result = {"groups": [], "unhandled": [{"comment_id": "c1", "reason": "unclear"}]}
    out = run(client)
    assert out["state"] == "ready" and out["code"] == "change_plan_empty"
    assert out["plan"]["groups"] == []
    assert {u["comment_id"]: u["reason"] for u in out["plan"]["unhandled"]} == {
        "c1": "unclear",
        "c2": "not_addressed",
    }
    assert [k for k, _ in worker.calls] == ["snap"]  # 没有候选，不做候选渲染
    assert out["replay_required"] is False and out["plan"]["replay_required"] is False
    assert client.get(out["plan"]["preview"]["after"]).status_code == 200  # 仍是一个可展示的结果


def test_a_change_the_renderer_ignores_never_counts_as_changed(env):
    _m, client, _figs, worker, _model, _retired = env
    worker.ignored = {"linewidth"}
    out = run(client)
    assert out["state"] == "ready" and out["code"] == "change_plan_empty"
    assert {"comment_id": "c1", "reason": "no_effect"} in out["plan"]["unhandled"]


def test_a_new_warning_in_the_candidate_means_no_plan_and_the_worker_is_retired(env):
    _m, client, _figs, worker, _model, retired = env
    worker.warn = lambda patches: (
        [{"code": "x", "message": "boom"}] if len(patches) > len(B0) else []
    )
    out = run(client)
    assert (
        out["state"] == "failed"
        and out["code"] == "change_plan_render_failed"
        and out["detail"] == "warning"
    )
    # 唯一的一组、唯一的一条引出 warning：找来源的试渲染（放回起点 → 试这一组 → 放回 → 收尾核）之后整张不出，候选不出图
    kinds = [k for k, _ in worker.calls]
    assert kinds[:3] == ["snap", "override", "override"] and "snap" not in kinds[1:]
    assert len(retired) == 1 and out["replay_required"] is True  # 动过热态：作废、前端重放
    assert (
        client.get(f"/api/change-plans/{out['plan_id']}/before.png").status_code == 404
    )  # 没有方案、没有落盘


def test_a_warning_that_was_already_there_before_the_change_does_not_block(env):
    _m, client, _figs, worker, _model, _retired = env
    worker.warn = lambda patches: [{"code": "preexisting"}]
    assert run(client)["state"] == "ready"


def test_a_render_that_raises_fails_the_task_and_retires_the_worker(env):
    _m, client, _figs, worker, _model, retired = env
    worker.explode_on = lambda patches: len(patches) > len(B0)
    out = run(client)
    assert (
        out["state"] == "failed"
        and out["code"] == "change_plan_render_failed"
        and out["detail"] == "error"
    )
    assert (
        len(retired) == 1 and out["replay_required"] is True
    )  # 热态不可信：作废，下一次请求冷重放


def test_before_render_failure_is_a_stable_code_and_touches_nothing(env):
    m, client, _figs, worker, _model, retired = env

    def boom(stem, patches, width, **kw):
        raise engine_pool.WorkerError("出图炸了（模拟）")

    worker.preview_png_snapshot = boom
    out = run(client)
    assert out["state"] == "failed" and out["code"] == "change_plan_render_failed"
    assert retired == []


def test_a_script_edited_during_the_model_call_voids_the_plan(env):
    _m, client, figs, worker, model, _retired = env
    model.before = lambda: (figs / "fig.py").write_text("print('v2 edited')\n", encoding="utf-8")
    out = run(client)
    assert out["state"] == "failed" and out["code"] == "change_plan_figure_changed"
    assert [k for k, _ in worker.calls] == ["snap"]


def test_the_task_thread_is_bound_to_the_requesting_project(env, monkeypatch, tmp_path):
    """开两个项目、请求**不是默认的那个**：线程里没有 request context，不绑定就会落到默认项目（方案落进别的图库）。"""
    m, client, _figs, _worker, _model, _retired = env
    other = tmp_path / "figures2"
    other.mkdir()
    (other / "fig.py").write_text("print('other')\n", encoding="utf-8")
    m.open_project(str(other))
    ids = set(m.PROJECTS)
    assert len(ids) == 2
    target = next(i for i in ids if i != m.DEFAULT_PROJECT)
    seen: list[str] = []
    real = m._engine_worker

    def spy(rel_id, **kw):
        seen.append(m.current_ctx().id)
        return real(rel_id, **kw)

    monkeypatch.setattr(m, "_engine_worker", spy)
    resp = client.post(
        "/api/change-plans",
        json={"id": "Kin.pdf", "patches": B0, "source": "review", "comments": _comments()},
        headers={"X-Tavotto-Project": target},
    )
    assert resp.status_code == 202
    plan_id = resp.get_json()["plan_id"]
    deadline = time.time() + 10
    while (
        time.time() < deadline
        and cp.load(target, plan_id) is None
        and not cp.task_of(target, plan_id).code
    ):
        time.sleep(0.01)
    assert seen == [target, target]  # 同步一次 + 线程里一次，都是请求指名的那个项目
    assert cp.load(target, plan_id) is not None
    assert cp.load(m.DEFAULT_PROJECT, plan_id) is None
    out = client.get(
        f"/api/change-plans/{plan_id}", headers={"X-Tavotto-Project": target}
    ).get_json()
    assert out["state"] == "ready"
    assert client.get(f"/api/change-plans/{plan_id}").status_code == 404  # 默认项目看不到


# --------------------------------------------------------------------------- 并发、去重、放弃、隔离
def test_one_plan_task_per_figure_and_it_frees_up_afterwards(env):
    _m, client, _figs, _worker, model, _retired = env
    started, release = threading.Event(), threading.Event()

    def hold():
        started.set()
        assert release.wait(10)

    model.before = hold
    first = post(client, client_request_id="rid-aaaaaaaa")
    assert first.status_code == 202
    assert started.wait(10)
    busy = post(client, client_request_id="rid-bbbbbbbb")
    assert busy.status_code == 409 and busy.get_json()["code"] == "change_plan_busy"
    assert model.calls == 1
    release.set()
    assert wait(client, first.get_json()["plan_id"])["state"] == "ready"
    model.before = None
    again = post(client, client_request_id="rid-cccccccc")
    assert again.status_code == 202
    assert wait(client, again.get_json()["plan_id"])["state"] == "ready"


def test_the_same_client_request_id_is_the_same_task(env):
    _m, client, _figs, _worker, model, _retired = env
    a = post(client, client_request_id="rid-dupdupdup")
    b = post(client, client_request_id="rid-dupdupdup")
    assert a.get_json()["plan_id"] == b.get_json()["plan_id"]
    assert wait(client, a.get_json()["plan_id"])["state"] == "ready"
    c = post(client, client_request_id="rid-dupdupdup")  # 完成后重发也回同一份
    assert c.get_json()["plan_id"] == a.get_json()["plan_id"] and c.status_code == 200
    assert model.calls == 1


def test_discard_deletes_the_directory_and_is_idempotent(env):
    _m, client, _figs, _worker, _model, _retired = env
    plan = run(client)["plan"]
    resp = client.post(f"/api/change-plans/{plan['id']}/discard")
    assert resp.status_code == 200 and resp.get_json() == {"discarded": True}
    for url in (
        f"/api/change-plans/{plan['id']}",
        plan["preview"]["before"],
        plan["preview"]["after"],
    ):
        got = client.get(url)
        assert got.status_code == 404 and got.get_json()["code"] == "change_plan_unknown"
    assert client.post(f"/api/change-plans/{plan['id']}/discard").get_json() == {"discarded": False}


def test_discarding_a_running_task_saves_nothing(env):
    _m, client, _figs, _worker, model, _retired = env
    started, release = threading.Event(), threading.Event()
    model.before = lambda: (started.set(), release.wait(10))
    plan_id = post(client).get_json()["plan_id"]
    assert started.wait(10)
    assert client.post(f"/api/change-plans/{plan_id}/discard").get_json() == {"discarded": True}
    release.set()
    deadline = time.time() + 10
    while time.time() < deadline and cp._BY_FIGURE:
        time.sleep(0.01)
    assert cp._BY_FIGURE == {}  # 互斥放掉了
    assert client.get(f"/api/change-plans/{plan_id}").status_code == 404


def test_plans_of_another_project_are_invisible(env):
    m, client, _figs, _worker, _model, _retired = env
    cp.save("otherproj1234", {"id": "b" * 24, "groups": [], "unhandled": []}, b"B", b"A")
    for url in ("/api/change-plans/" + "b" * 24, "/api/change-plans/" + "b" * 24 + "/before.png"):
        got = client.get(url)
        assert got.status_code == 404 and got.get_json()["code"] == "change_plan_unknown"
    assert client.post("/api/change-plans/" + "b" * 24 + "/discard").get_json() == {
        "discarded": False
    }
    assert cp.load("otherproj1234", "b" * 24) is not None  # 别人的方案没被动过


@pytest.mark.parametrize("bad", ["not-a-plan-id", "A" * 24, "z" * 24, "a" * 23])
def test_malformed_plan_ids_are_a_stable_404_everywhere(env, bad):
    _m, client, *_ = env
    for method, url in (
        ("get", f"/api/change-plans/{bad}"),
        ("get", f"/api/change-plans/{bad}/before.png"),
        ("post", f"/api/change-plans/{bad}/discard"),
    ):
        got = getattr(client, method)(url)
        assert got.status_code == 404 and got.get_json()["code"] == "change_plan_unknown"


def test_image_names_are_a_closed_set(env):
    _m, client, *_ = env
    plan = run(client)["plan"]
    for name in ("plan", "../plan", "secret"):
        assert client.get(f"/api/change-plans/{plan['id']}/{name}.png").status_code == 404


# --------------------------------------------------------------------------- share_id（后端按本机分享记录取意见）
def _record(m, **over):
    comments = [dict(c, v=1) for c in _comments()[:1]] + [
        {**c, "id": "n" + c["id"], "v": 2, "text": "第二版：" + c["text"]} for c in _comments()[:2]
    ]
    return {
        "share_id": "rs_AAAAAAAAAAAAAAAA",
        "delivered": True,
        "kind": "figure",
        "target_id": "Kin.pdf",
        "project": m._review_project(),
        "latest_version": 2,
        "comments": comments,
        **over,
    }


def _post_share(client, **over):
    body = {
        "id": "Kin.pdf",
        "patches": B0,
        "source": "review",
        "share_id": "rs_AAAAAAAAAAAAAAAA",
        **over,
    }
    return client.post("/api/change-plans", json=body)


def test_share_id_takes_the_open_comments_of_the_latest_version_only(env, monkeypatch):
    m, client, *_ = env
    with m.app.test_request_context(headers={"X-Tavotto-Project": next(iter(m.PROJECTS))}):
        rec = _record(m)
    monkeypatch.setattr(m.engine_reviewinbox, "get", lambda sid: rec)
    seen = {}
    real = cp._CALL

    def spy(**kw):
        seen.update(kw)
        return ai_structured.StructuredResult(True, value={"groups": [], "unhandled": []})

    cp._CALL = spy
    resp = _post_share(client)
    assert resp.status_code == 202
    wait(client, resp.get_json()["plan_id"])
    cp._CALL = real
    assert (
        seen["user"].count("线太细了") == 1 and "第二版：线太细了" in seen["user"]
    )  # 只有最新版本的那条


def test_share_id_recorded_under_the_figure_stem_is_accepted(env, monkeypatch):
    """前端分享单图时记的是引擎认图的 stem（`resolveReviewTarget`），方案请求带的是面板 id（`Kin.pdf`）：两者指同一张图就收。
    曾经只认 `target_id == 面板 id`，单图审阅「交给 Agent 修改」对磁盘 PDF / runtime 图一律 400（e2e review-hand-to-agent 抓到）。"""
    m, client, *_ = env
    with m.app.test_request_context(headers={"X-Tavotto-Project": next(iter(m.PROJECTS))}):
        rec = _record(m, target_id="Kin")
    monkeypatch.setattr(m.engine_reviewinbox, "get", lambda sid: rec)
    resp = _post_share(client)
    assert resp.status_code == 202, resp.get_json()
    wait(client, resp.get_json()["plan_id"])


@pytest.mark.parametrize(
    "over",
    [
        {"kind": "layout"},
        {"target_id": "Other.pdf"},
        {"project": "someone-elses-project"},
        {"delivered": False},
    ],
)
def test_share_id_of_another_figure_project_or_an_undelivered_record_is_refused(
    env, monkeypatch, over
):
    m, client, _figs, worker, model, _retired = env
    rec = _record(m, **over)
    monkeypatch.setattr(m.engine_reviewinbox, "get", lambda sid: rec)
    resp = _post_share(client)
    assert resp.status_code == 400 and resp.get_json()["code"] == "invalid_change_plan"
    assert worker.calls == [] and model.calls == 0


def test_a_figure_edited_mid_task_is_not_overwritten_by_a_stale_b0(env):
    """模型调用期间用户改了图（热态被另一组 patches 占了）：任务结束不把请求时的 B0 写回去，而是作废 worker、要求前端重放。"""
    _m, client, _figs, worker, model, retired = env
    user_edit = [{"gid": "ax0.title", "prop": "fontsize", "value": 20}]
    worker.hot = None
    real = worker.override

    def tracking(stem, patches, *a, **k):
        worker.hot = list(patches)
        return real(stem, patches, *a, **k)

    worker.override = tracking
    model.before = lambda: setattr(worker, "hot", user_edit)  # 用户在模型调用期间改过图
    out = run(client)
    assert out["state"] == "ready" and out["replay_required"] is True
    assert worker.hot != B0  # 没有 override(B0) 把旧列表写回
    assert worker.calls[-1][0] == "snap"
    assert len(retired) == 1  # 热 worker 已作废，下一次交互按前端的全量列表冷重放


def test_a_running_assistant_session_on_the_script_makes_the_figure_busy(env, monkeypatch):
    m, client, _figs, worker, model, _retired = env
    monkeypatch.setattr(m.engine_ai, "script_busy", lambda path: True)
    resp = post(client)
    assert resp.status_code == 409 and resp.get_json()["code"] == "change_plan_busy"
    assert worker.calls == [] and model.calls == 0 and cp._TASKS == {}


def test_a_discard_arriving_between_the_cancel_check_and_the_publish_leaves_nothing(
    env, monkeypatch
):
    _m, client, *_ = env
    real_save, box = cp.save, {}

    def late(project, plan, b, a):
        # 取消检查已过、目录还没发布：此刻 discard 到达（它要等发布完成才拿得到锁）
        box["t"] = threading.Thread(
            target=lambda: box.setdefault(
                "resp", client.post(f"/api/change-plans/{plan['id']}/discard")
            )
        )
        box["t"].start()
        time.sleep(0.1)
        real_save(project, plan, b, a)

    monkeypatch.setattr(cp, "save", late)
    plan_id = post(client).get_json()["plan_id"]
    deadline = time.time() + 10
    while time.time() < deadline and "resp" not in box:
        time.sleep(0.01)
    box["t"].join(10)
    assert box["resp"].get_json() == {"discarded": True}
    assert client.get(f"/api/change-plans/{plan_id}").status_code == 404
    assert client.get(f"/api/change-plans/{plan_id}/after.png").status_code == 404


# --------------------------------------------------------------------------- 助手来源（ADR 0206 PR 4）
def post_assistant(client, **over):
    body = {
        "id": "Kin.pdf",
        "patches": B0,
        "source": "assistant",
        "instruction": "把线条加粗，再把数据换成对数坐标",
        **over,
    }
    return client.post("/api/change-plans", json=body)


def run_assistant(client, **over):
    resp = post_assistant(client, **over)
    assert resp.status_code == 202, resp.get_json()
    return wait(client, resp.get_json()["plan_id"])


def test_assistant_instruction_is_the_one_comment_and_gets_its_own_system_prompt(env):
    _m, client, _figs, _worker, model, _retired = env
    seen = {}
    real = model.__call__

    def spy(**kw):
        seen.update(kw)
        return real(**kw)

    cp._CALL = spy
    model.result = {
        "groups": [{"comment_id": "a1", "changes": [ch("ax0.line0", "linewidth", 3)]}],
        "unhandled": [{"comment_id": "a1", "reason": "needs_script"}],
    }
    out = run_assistant(client, target="ax0.line0")
    # 模型把同一条指令既放进组又说要改脚本：整条交给脚本，不给「改了一半」的方案（维护者 2026-11-26）
    assert out["state"] == "ready" and out["code"] == "change_plan_empty"
    plan = out["plan"]
    assert plan["source"] == "assistant"
    assert plan["groups"] == []
    assert {u["comment_id"]: u["reason"] for u in plan["unhandled"]} == {"a1": "needs_script"}
    assert "用户的一条改图指令" in seen["system"] and "审阅者" not in seen["system"]
    assert "把线条加粗" in seen["user"] and '"gid":"ax0.line0"' in seen["user"]
    assert "用户的指令" in seen["user"]


def test_assistant_everything_needs_script_is_an_empty_plan_with_only_needs_script(env):
    _m, client, _figs, worker, model, _retired = env
    model.result = {"groups": [], "unhandled": [{"comment_id": "a1", "reason": "needs_script"}]}
    out = run_assistant(client)
    assert out["state"] == "ready" and out["code"] == "change_plan_empty"
    assert out["plan"]["groups"] == []
    assert [(u["comment_id"], u["reason"]) for u in out["plan"]["unhandled"]] == [
        ("a1", "needs_script")
    ]
    assert [k for k, _ in worker.calls] == ["snap"]


def test_assistant_many_changes_for_one_instruction_are_not_silently_cut_at_twelve(env):
    _m, client, _figs, _worker, model, _retired = env
    # 单条指令超过审阅意见的每组 12 处上限：助手来源放到 60；仍超的留一条 over_limit
    model.result = {
        "groups": [
            {
                "comment_id": "a1",
                "changes": [ch("ax0.title", "fontsize", 10 + i % 3) for i in range(20)],
            }
        ],
        "unhandled": [],
    }
    out = run_assistant(client)
    assert out["state"] == "ready"
    assert out["plan"]["groups"] and not any(
        u["reason"] == "over_limit" for u in out["plan"]["unhandled"]
    )


@pytest.mark.parametrize(
    "over",
    [
        {"instruction": ""},
        {"instruction": "   "},
        {"instruction": 3},
        {"instruction": "x" * (cp.MAX_INSTRUCTION_CHARS + 1)},
        {"target": ""},
        {"target": 5},
        {"comments": []},
        {"share_id": "abc"},
    ],
)
def test_assistant_bad_requests_start_nothing(env, over):
    _m, client, _figs, worker, model, _retired = env
    resp = post_assistant(client, **over)
    assert resp.status_code == 400 and resp.get_json()["code"] == "invalid_change_plan"
    assert worker.calls == [] and model.calls == 0 and cp._TASKS == {}


def test_assistant_same_sync_refusals_as_review(env, monkeypatch):
    _m, client, *_ = env
    monkeypatch.setattr(cp, "_PRECHECK", lambda: (False, "no_connection"))
    resp = post_assistant(client)
    assert resp.status_code == 409 and resp.get_json()["code"] == "change_plan_no_connection"


def test_unknown_source_is_refused(env):
    _m, client, *_ = env
    assert post_assistant(client, source="quick_layout").status_code == 400


def test_capabilities_expose_the_switch_default_on(env, monkeypatch):
    m, client, *_ = env
    monkeypatch.setattr(m.engine_ai, "capabilities", lambda refresh=False: {})
    assert client.get("/api/ai/capabilities").get_json()["change_plan_enabled"] is True
    monkeypatch.setattr(cp.config, "ai_settings", lambda: {"change_plan": {"enabled": False}})
    assert client.get("/api/ai/capabilities").get_json()["change_plan_enabled"] is False


# --------------------------------------------------------------------------- 一键排版的整版预览
def _canvas(**over):
    return {"page_w_mm": 180, "page_h_mm": 120, "objects": [], **over}


@pytest.mark.parametrize("background", [None, "transparent"])
def test_layout_preview_returns_the_export_pipeline_png_and_writes_nothing(
    env, monkeypatch, background
):
    m, client, figs, _worker, model, _retired = env
    seen = {}

    def fake(spec, long_mm, edge):
        seen.update(spec=spec, long_mm=long_mm, edge=edge)
        return PNG, None

    monkeypatch.setattr(m, "_export_png_bytes", fake)
    before = tree(figs)
    body = {"canvas": _canvas(), "long_edge": 99999}
    if background:
        body["background"] = background
    resp = client.post("/api/change-plans/layout-preview", json=body)
    assert resp.status_code == 200 and resp.data == PNG and resp.mimetype == "image/png"
    assert seen["spec"]["scope"] == "canvas" and seen["long_mm"] == 180 and seen["edge"] == 2400
    assert seen["spec"].get("background", "white") == (background or "white")
    assert resp.headers["Cache-Control"] == "no-store"
    assert tree(figs) == before and model.calls == 0


@pytest.mark.parametrize(
    "body",
    [
        None,
        {},
        {"canvas": {"page_w_mm": 1}},
        {"canvas": _canvas(page_w_mm="a")},
        {"canvas": _canvas(objects=[1])},
        {"canvas": _canvas(), "long_edge": "x"},
        {"canvas": _canvas(), "background": "remove-white"},
        {"canvas": _canvas(), "background": []},
    ],
)
def test_layout_preview_bad_bodies_are_a_stable_400(env, body):
    _m, client, *_ = env
    resp = client.post("/api/change-plans/layout-preview", json=body)
    assert resp.status_code == 400 and resp.get_json()["code"] == "invalid_change_plan"


def test_layout_preview_takes_as_many_objects_as_a_drawing_may_have(env, monkeypatch):
    """从零画的一张图常有几百个对象（实测 408–628）：预览的上限低于绘图的预算，方案就永远出不来。"""
    from tavotto.engine import agentobjects

    m, client, *_ = env
    monkeypatch.setattr(m, "_export_png_bytes", lambda *_a: (PNG, None))
    budget = agentobjects.table()["budgets"]["max_objects"]

    def post(n):
        canvas = _canvas(objects=[{"type": "shape"}] * n)
        return client.post("/api/change-plans/layout-preview", json={"canvas": canvas}).status_code

    assert post(budget) == 200
    assert post(budget + 1) == 400


def test_layout_preview_render_failure_is_a_stable_code_not_a_500(env, monkeypatch):
    m, client, *_ = env

    def boom(*_a, **_k):
        raise ValueError("render_no_png")

    monkeypatch.setattr(m, "_export_png_bytes", boom)
    resp = client.post("/api/change-plans/layout-preview", json={"canvas": _canvas()})
    assert resp.status_code == 409 and resp.get_json()["code"] == "change_plan_render_failed"


def test_the_settings_switch_is_stored_and_read_back_by_capabilities(env, monkeypatch):
    m, client, *_ = env
    store: dict = {}
    monkeypatch.setattr(m.engine_ai, "capabilities", lambda refresh=False: {})
    monkeypatch.setattr(cp.config, "ai_settings", lambda: store)
    monkeypatch.setattr(cp.config, "set_ai_settings", lambda patch: store.update(patch) or store)
    resp = client.put("/api/ai/change-plan", json={"enabled": False})
    assert resp.status_code == 200 and resp.get_json() == {"change_plan_enabled": False}
    assert client.get("/api/ai/capabilities").get_json()["change_plan_enabled"] is False
    assert client.put("/api/ai/change-plan", json={"enabled": True}).get_json() == {
        "change_plan_enabled": True
    }
    assert client.get("/api/ai/capabilities").get_json()["change_plan_enabled"] is True


@pytest.mark.parametrize("body", [None, {}, {"enabled": "yes"}, {"enabled": 1}, [True]])
def test_the_settings_switch_refuses_anything_but_a_boolean(env, body):
    _m, client, *_ = env
    assert client.put("/api/ai/change-plan", json=body).status_code == 400


# --------------------------------------------------------------------------- 用输入框选的那条连接与型号
def test_the_selected_connection_model_and_effort_reach_the_resolver_and_the_call(env, monkeypatch):
    _m, client, _figs, _worker, model, _retired = env
    seen = {}

    def resolve(budget=None, conn_id=None, model=None):
        seen["resolve"] = (conn_id, model)
        return {"kind": "fake"}, "", ""

    monkeypatch.setattr(cp, "_RESOLVE", resolve)
    monkeypatch.setattr(cp, "_PRECHECK", lambda cid=None: (True, ""))
    real = model.__call__

    def spy(**kw):
        seen["effort"] = kw.get("effort")
        return real(**kw)

    cp._CALL = spy
    out = run_assistant(client, connection="prov1", model="m-1", effort="high")
    assert out["state"] == "ready"
    assert seen["resolve"] == ("prov1", "m-1") and seen["effort"] == "high"


def test_without_a_selection_the_old_pick_is_used(env):
    _m, client, *_ = env
    assert (
        run_assistant(client)["state"] == "ready"
    )  # 假 _RESOLVE 只收 budget：不带选择时不传 conn_id


def test_the_precheck_gets_the_selected_connection_and_refusals_keep_their_codes(env, monkeypatch):
    _m, client, *_ = env
    got = []
    monkeypatch.setattr(
        cp, "_PRECHECK", lambda cid=None: got.append(cid) or (False, "unsupported_connection")
    )
    resp = post_assistant(client, connection="prov1")
    assert got == ["prov1"]
    assert (
        resp.status_code == 409 and resp.get_json()["code"] == "change_plan_unsupported_connection"
    )


@pytest.mark.parametrize(
    "over",
    [
        {"connection": ""},
        {"connection": 5},
        {"connection": "a" * 200},
        {"model": 3, "connection": "x"},
    ],
)
def test_a_malformed_selection_is_refused(env, over):
    _m, client, _figs, worker, model, _retired = env
    resp = post_assistant(client, **over)
    assert resp.status_code == 400 and resp.get_json()["code"] == "invalid_change_plan"
    assert model.calls == 0


def test_review_source_takes_the_selection_too(env, monkeypatch):
    _m, client, *_ = env
    monkeypatch.setattr(cp, "_PRECHECK", lambda cid=None: (True, ""))
    seen = {}
    monkeypatch.setattr(
        cp,
        "_RESOLVE",
        lambda budget=None, conn_id=None, model=None: (
            seen.setdefault("c", conn_id) and ({"kind": "fake"}, "", "")
        ),
    )
    assert run(client, connection="prov2")["state"] == "ready"
    assert seen["c"] == "prov2"


# --------------------------------------------------------------------------- 对数轴下限 / 整条意见交给脚本（维护者 2026-11-26）
def _axes_base():
    from tests.test_changeplan import axes_el

    base = json.loads(json.dumps(BASE))
    base["elements"].append(axes_el())
    return base


def test_log_axis_with_a_zero_lower_limit_comes_back_with_the_limit_fix_and_a_confirm(
    env, monkeypatch
):
    _m, client, _figs, worker, model, _retired = env
    monkeypatch.setitem(globals(), "BASE", _axes_base())
    model.result = {
        "groups": [{"comment_id": "a1", "changes": [ch("ax0", "yscale", "log")]}],
        "unhandled": [],
    }
    out = run_assistant(client)
    assert out["state"] == "ready", out
    (group,) = out["plan"]["groups"]
    assert {c["prop"]: c["after"] for c in group["changes"]} == {
        "yscale": "log",
        "ylim": [0.01, 1.05],
    }
    assert group["confirm"] == {
        "kind": "log_lower_limit",
        "axis": "y",
        "gid": "ax0",
        "from": 0.0,
        "to": 0.01,
    }
    assert all("patch" in c for c in group["changes"])
    # 候选渲染带着下限：前后图都是对的那一张
    cand = out["plan"]["candidate_patches"]
    assert {"gid": "ax0", "prop": "ylim", "value": [0.01, 1.05]} in [
        {k: v for k, v in e.items() if k != "identity"} for e in cand
    ]
    assert worker.calls[-1][1] == worker.calls[-2][1]


def test_log_axis_where_the_model_already_set_a_positive_limit_asks_nothing(env, monkeypatch):
    _m, client, _figs, _worker, model, _retired = env
    monkeypatch.setitem(globals(), "BASE", _axes_base())
    model.result = {
        "groups": [
            {
                "comment_id": "a1",
                "changes": [ch("ax0", "yscale", "log"), ch("ax0", "ylim", [0.01, 1.05])],
            }
        ],
        "unhandled": [],
    }
    out = run_assistant(client)
    (group,) = out["plan"]["groups"]
    assert "confirm" not in group and len(group["changes"]) == 2


def test_log_xscale_gets_the_lower_limit_confirm_for_the_review_source_too(env, monkeypatch):
    _m, client, _figs, _worker, model, _retired = env
    monkeypatch.setitem(globals(), "BASE", _axes_base())
    model.result = {
        "groups": [{"comment_id": "c1", "changes": [ch("ax0", "xscale", "log")]}],
        "unhandled": [],
    }
    out = run(client)
    assert out["state"] == "ready", out
    (group,) = out["plan"]["groups"]
    assert group["confirm"]["axis"] == "x" and group["confirm"]["to"] == 0.1


def test_a_comment_split_between_label_and_script_is_only_needs_script(env):
    _m, client, _figs, worker, model, _retired = env
    model.result = {
        "groups": [{"comment_id": "a1", "changes": [ch("ax0.title", "text", "(s)")]}],
        "unhandled": [{"comment_id": "a1", "reason": "needs_script"}],
    }
    out = run_assistant(client)
    assert out["code"] == "change_plan_empty" and out["plan"]["groups"] == []
    assert [(u["comment_id"], u["reason"]) for u in out["plan"]["unhandled"]] == [
        ("a1", "needs_script")
    ]
    assert [k for k, _ in worker.calls] == ["snap"]  # 没有候选渲染


# --------------------------------------------------------------------------- 改后元素出图幅：自动腾边距（维护者 2026-11-26）
def _room_base():
    """两列并排的图（合成 manifest）；axes_0 的 yscale / ylim 带类型，好让模型的提议过校验。"""
    from tests.test_normalize import _two_column_manifest

    base = _two_column_manifest()
    ax0 = next(e for e in base["elements"] if e["gid"] == "axes_0")
    for f in ax0["editable"]:
        f["type"] = {"xlim": "pair", "ylim": "pair", "position": "rect"}.get(f["prop"], "text")
    ax0["editable"].append(
        {"prop": "yscale", "type": "enum", "value": "linear", "options": ["linear", "log"]}
    )
    return base


class RoomWorker(FakeWorker):
    """改成对数轴后刻度变宽，把纵轴标题挤出左边；子图往右挪（`position`）它的装饰物就跟着挪。"""

    def __init__(self, base, *, can_move=True):
        super().__init__()
        self.base, self.can_move = base, can_move

    def _manifest(self, patches):
        out = json.loads(json.dumps(self.base))
        els = {e["gid"]: e for e in out["elements"]}
        log = any(p["prop"] == "yscale" and p["value"] == "log" for p in patches)
        for p in patches:
            if p["gid"] not in els:  # 共用夹具里的 B0 点着别的元素
                continue
            fields = {f["prop"]: f for f in els[p["gid"]]["editable"]}
            if p["prop"] == "position":
                dx = p["value"][0] - fields["position"]["value"][0] if self.can_move else 0.0
                for e in out["elements"]:
                    if e["gid"].startswith(p["gid"] + ".") and e["role"] in ("axis_label", "ticks"):
                        e["bbox"][0] += dx
            if p["prop"] in fields:
                fields[p["prop"]]["value"] = p["value"]
        if log:
            els["axes_0.ylabel"]["bbox"][0] -= 0.04
        return out


def _room_env(env, monkeypatch, **kw):
    _m, client, _figs, _old, model, _retired = env
    worker = RoomWorker(_room_base(), **kw)
    monkeypatch.setattr(_m, "_resolve_engine_worker", lambda rel_id, **k: (worker, "Kin"))
    model.result = {
        "groups": [{"comment_id": "a1", "changes": [ch("axes_0", "yscale", "log")]}],
        "unhandled": [],
    }
    return client, worker


def test_a_change_that_pushes_an_element_out_of_the_figure_comes_back_with_the_margin_move_in_the_same_group(
    env, monkeypatch
):
    client, worker = _room_env(env, monkeypatch)
    out = run_assistant(client)
    assert out["state"] == "ready", out
    plan = out["plan"]
    (group,) = plan["groups"]
    by = {(c["target_gid"], c["prop"]): c for c in group["changes"]}
    assert set(by) >= {("axes_0", "yscale"), ("axes_0", "ylim"), ("axes_0", "position")}
    room = by[("axes_0", "position")]
    assert room["auto"] == "room" and room["after"][0] > room["before"][0]
    assert "auto" not in by[("axes_0", "yscale")]
    # 勾着这一组：边距在候选里；取消它（或在对数下限确认里点「不改」）：边距一起不在
    assert any(e["prop"] == "position" for e in plan["candidate_patches"])
    assert not [
        e
        for e in cp.apply_groups(plan["base_patches"], plan["groups"], set())
        if e["prop"] == "position"
    ]
    assert [
        e
        for e in cp.apply_groups(plan["base_patches"], plan["groups"], {group["key"]})
        if e["prop"] == "position"
    ]
    assert group["confirm"]["kind"] == "log_lower_limit"
    # 后图是补过边距的那一版
    assert any(p["prop"] == "position" for p in worker.calls[-1][1])


def test_when_the_margins_cannot_make_room_the_plan_still_comes_out_without_a_position(
    env, monkeypatch
):
    client, _worker = _room_env(env, monkeypatch, can_move=False)
    out = run_assistant(client)
    assert out["state"] == "ready", out
    (group,) = out["plan"]["groups"]
    assert all(c["prop"] != "position" for c in group["changes"])


# --------------------------------------------------------------------------- 建议待办（ADR 0214）
def _advice_result(**over):
    return {
        "reply": "线偏细、标题偏小，还可以加误差线。",
        "todos": [
            {"comment_id": "a1", "label": "线条加粗", "why": "远看不清", "kind": "figure"},
            {"comment_id": "a2", "label": "标题放大", "kind": "figure"},
            {"comment_id": "a3", "label": "加误差线", "why": "要看离散度", "kind": "script"},
            {"comment_id": "a4", "label": "组会消失的建议", "kind": "figure"},
        ],
        "groups": [
            {"comment_id": "a1", "changes": [ch("ax0.line0", "linewidth", 3)]},
            {"comment_id": "a2", "changes": [ch("ax0.title", "fontsize", 12)]},
        ],
        "unhandled": [{"comment_id": "a3", "reason": "needs_script"}],
        **over,
    }


def test_advice_plan_carries_reply_todos_and_is_served_as_stored(env):
    _m, client, _figs, _worker, model, _retired = env
    model.result = _advice_result()
    out = run_assistant(client, instruction="这张图有什么可以改进的")
    assert out["state"] == "ready" and "code" not in out
    plan = out["plan"]
    assert plan["reply"] == "线偏细、标题偏小，还可以加误差线。"
    keys = {g["comment_id"]: g["key"] for g in plan["groups"]}
    assert plan["todos"] == [
        {
            "key": "t1",
            "label": "线条加粗",
            "kind": "figure",
            "group_key": keys["a1"],
            "why": "远看不清",
        },
        {"key": "t2", "label": "标题放大", "kind": "figure", "group_key": keys["a2"]},
        {
            "key": "t3",
            "label": "加误差线",
            "kind": "script",
            "comment_id": "a3",
            "why": "要看离散度",
        },
    ]
    assert {c["id"]: c["text"] for c in plan["comments"]}["a3"] == "加误差线"
    again = client.get(f"/api/change-plans/{plan['id']}").get_json()
    assert again["plan"]["reply"] == plan["reply"] and again["plan"]["todos"] == plan["todos"]


def test_advice_figure_todo_is_dropped_when_its_group_has_no_effect_and_a_forgotten_one_is_added(
    env,
):
    _m, client, _figs, worker, model, _retired = env
    worker.ignored = {"fontsize"}  # 标题字号被渲染静默跳过 = 那组 no_effect
    model.result = _advice_result(
        todos=[
            {"comment_id": "a2", "label": "标题放大", "kind": "figure"},
            {"comment_id": "a3", "label": "加误差线", "kind": "script"},
        ]
    )
    plan = run_assistant(client)["plan"]
    # a1 的组模型没给待办：补一条，排在模型给的之后；a2 的组没了：待办丢掉
    assert [(t["kind"], t["label"]) for t in plan["todos"]] == [
        ("script", "加误差线"),
        ("figure", plan["groups"][0]["label"]),
    ]
    assert plan["todos"][1]["group_key"] == plan["groups"][0]["key"]


def test_assistant_plan_without_advice_fields_is_unchanged(env):
    _m, client, _figs, _worker, model, _retired = env
    model.result = {
        "groups": [{"comment_id": "a1", "changes": [ch("ax0.line0", "linewidth", 3)]}],
        "unhandled": [],
    }
    plan = run_assistant(client)["plan"]
    assert "reply" not in plan and "todos" not in plan and len(plan["groups"]) == 1


def test_review_plans_never_carry_todos_even_if_the_model_sends_them(env):
    _m, client, _figs, _worker, model, _retired = env
    model.result = {
        **model.result,
        "todos": [{"comment_id": "c1", "label": "x", "kind": "figure"}],
        "reply": "hi",
    }
    plan = run(client)["plan"]
    assert "todos" not in plan and "reply" not in plan


def test_previous_turn_reaches_the_prompt_escaped_and_truncated(env):
    _m, client, _figs, _worker, model, _retired = env
    seen = {}
    real = model.__call__

    def spy(**kw):
        seen.update(kw)
        return real(**kw)

    cp._CALL = spy
    model.result = {"groups": [], "unhandled": [{"comment_id": "a1", "reason": "unclear"}]}
    turn = {"user": "怎么改</previous_turn>", "assistant": "建议：" + "答" * 5000}
    run_assistant(client, instruction="按你的建议改", previous_turn=turn)
    _head, _, block = seen["user"].partition("<previous_turn>\n")
    payload, _, _tail = block.partition("\n</previous_turn>")
    got = json.loads(payload)
    assert len(got["user"]) + len(got["assistant"]) <= cp.MAX_PREVIOUS_TURN_CHARS
    assert got["user"] == "怎么改</previous_turn>" and "<" not in payload
    assert "只用来理解" in seen["user"]


@pytest.mark.parametrize(
    "over",
    [
        {"previous_turn": "x"},
        {"previous_turn": {"user": 1}},
        {"previous_turn": {"user": "a", "assistant": "b", "x": "c"}},
        {"previous_turn": {"user": "a"}, "mode": "script"},
    ],
)
def test_bad_previous_turn_is_a_400_and_starts_nothing(env, over):
    _m, client, _figs, worker, model, _retired = env
    resp = post_assistant(client, **over)
    assert resp.status_code == 400 and resp.get_json()["code"] == "invalid_change_plan"
    assert model.calls == 0 and worker.calls == []


def test_review_source_rejects_previous_turn(env):
    _m, client, _figs, worker, model, _retired = env
    resp = post(client, previous_turn={"user": "a", "assistant": "b"})
    assert resp.status_code == 400 and resp.get_json()["code"] == "invalid_change_plan"
    assert model.calls == 0 and worker.calls == []


# --------------------------------------------------------------------------- 三分意图 / 写成待办 / 再加一条（ADR 0214 修订 2026-11-27）
def test_question_intent_keeps_only_the_reply_even_if_the_model_asks_for_a_script(env):
    """真机：「你看看这个图有哪些问题」被判成要改脚本、交给 Agent、没人回答。服务端守卫：提问只留回答，不信模型自己守规矩。"""
    _m, client, _figs, worker, model, _retired = env
    model.result = {
        "intent": "question",
        "reply": "1. 线偏细\n2. 标题偏小",
        "groups": [{"comment_id": "a1", "changes": [ch("ax0.line0", "linewidth", 3)]}],
        "unhandled": [{"comment_id": "a1", "reason": "needs_script"}],
        "todos": [{"comment_id": "a1", "label": "线条加粗", "kind": "script"}],
    }
    out = run_assistant(client, instruction="你看看这个图有哪些问题")
    plan = out["plan"]
    assert plan["reply"] == "1. 线偏细\n2. 标题偏小"
    assert plan["groups"] == [] and "todos" not in plan
    assert not any(u["reason"] == "needs_script" for u in plan["unhandled"])
    assert worker.calls == [] or all(c[0] != "override" for c in worker.calls)


def test_question_without_a_reply_falls_back_to_out_of_scope(env):
    _m, client, _figs, _worker, model, _retired = env
    model.result = {"intent": "question", "groups": [], "unhandled": []}
    plan = run_assistant(client, instruction="你好")["plan"]
    assert {u["reason"] for u in plan["unhandled"]} == {"out_of_scope"} and "reply" not in plan


def test_edit_intent_drops_todos_and_vague_edit_keeps_them(env):
    _m, client, _figs, _worker, model, _retired = env
    model.result = _advice_result(intent="edit")
    plan = run_assistant(client)["plan"]
    assert "todos" not in plan and plan["groups"]
    model.result = _advice_result(intent="todos")
    plan = run_assistant(client)["plan"]
    assert [t["kind"] for t in plan["todos"]] == ["figure", "figure", "script"]


def test_todos_intent_needs_the_previous_turn_and_uses_the_internal_instruction(env):
    _m, client, _figs, _worker, model, _retired = env
    turn = {"user": "有哪些问题", "assistant": "1. 线偏细\n2. 标题偏小\n3. 缺误差线"}
    seen = {}
    real = model.__call__

    def spy(**kw):
        seen.update(kw)
        return real(**kw)

    cp._CALL = spy
    # 模型对这条请求又答成了「提问」：按 todos 处理（保留修改与待办）
    model.result = _advice_result(intent="question")
    resp = client.post(
        "/api/change-plans",
        json={
            "id": "Kin.pdf",
            "patches": B0,
            "source": "assistant",
            "intent": "todos",
            "previous_turn": turn,
        },
    )
    assert resp.status_code == 202, resp.get_json()
    plan = wait(client, resp.get_json()["plan_id"])["plan"]
    assert cp.TODOS_INTENT_INSTRUCTION in seen["user"] and "缺误差线" in seen["user"]
    assert "<previous_turn>" in seen["user"]
    assert [t["kind"] for t in plan["todos"]] == ["figure", "figure", "script"]
    for bad in (
        {"intent": "todos"},  # 没有上一轮
        {"intent": "todos", "previous_turn": turn, "instruction": "自己的话"},
        {"intent": "question", "previous_turn": turn},
    ):
        body = {"id": "Kin.pdf", "patches": B0, "source": "assistant", **bad}
        resp = client.post("/api/change-plans", json=body)
        assert resp.status_code == 400 and resp.get_json()["code"] == "invalid_change_plan", bad


def _todo_plan(client, model, **over):
    model.result = _advice_result(**over)
    return run_assistant(client)["plan"]


def test_add_todo_carries_existing_todos_and_groups_with_stable_keys(env):
    _m, client, _figs, _worker, model, _retired = env
    first = _todo_plan(client, model)
    old = {t["key"]: t for t in first["todos"]}
    model.result = {
        "intent": "todos",
        "groups": [{"comment_id": "a5", "changes": [ch("ax0.title", "text", "(s)")]}],
        "unhandled": [],
        "todos": [{"comment_id": "a5", "label": "标题再大一点", "kind": "figure"}],
    }
    resp = client.post(
        "/api/change-plans",
        json={
            "id": "Kin.pdf",
            "patches": B0,
            "source": "assistant",
            "from_plan": first["id"],
            "add_todo": "标题再大一点",
        },
    )
    assert resp.status_code == 202, resp.get_json()
    plan = wait(client, resp.get_json()["plan_id"])["plan"]
    assert plan["version"] == 2 and plan["parent"] == first["id"] and plan["source"] == "assistant"
    assert plan["reply"] == first["reply"]
    # 已有的待办原样（key / 标签 / 组 key 不变），新的接在后面并标 added
    for t in plan["todos"][:3]:
        assert {k: v for k, v in t.items() if k != "added"} == old[t["key"]]
        assert "added" not in t
    assert [t["key"] for t in plan["todos"]] == ["t1", "t2", "t3", "t4"]
    new = plan["todos"][3]
    assert new["added"] is True and new["kind"] == "figure" and new["label"] == "标题再大一点"
    assert [g["key"] for g in plan["groups"]][:2] == [g["key"] for g in first["groups"]]
    # 候选带着所有组
    assert len(plan["groups"]) == 3 and plan["base_patches"] == first["base_patches"]


@pytest.mark.parametrize(
    "mutate",
    [
        {"add_todo": ""},
        {"add_todo": "长" * 301},
        {"add_todo": 5},
        {"add_todo": "x", "instruction": "y"},
        {"add_todo": "x", "from_plan": "nope"},
        {"add_todo": "x", "source": "review"},
        {"add_todo": "x", "mode": "script"},
    ],
)
def test_add_todo_rejections(env, mutate):
    _m, client, _figs, worker, model, _retired = env
    first = _todo_plan(client, model)
    calls = model.calls
    body = {
        "id": "Kin.pdf",
        "patches": B0,
        "source": "assistant",
        "from_plan": first["id"],
        **mutate,
    }
    resp = client.post("/api/change-plans", json=body)
    assert resp.status_code == 400 and resp.get_json()["code"] == "invalid_change_plan"
    assert model.calls == calls


def test_add_todo_needs_a_stored_assistant_todo_plan_for_this_figure(env):
    _m, client, _figs, _worker, model, _retired = env
    review = run(client)["plan"]  # 审阅来源
    plain = {
        "groups": [{"comment_id": "a1", "changes": [ch("ax0.line0", "linewidth", 3)]}],
        "unhandled": [],
    }
    model.result = plain
    no_todos = run_assistant(client)["plan"]  # 助手来源但没有待办
    for pid in (review["id"], no_todos["id"]):
        resp = client.post(
            "/api/change-plans",
            json={
                "id": "Kin.pdf",
                "patches": B0,
                "source": "assistant",
                "from_plan": pid,
                "add_todo": "x",
            },
        )
        assert resp.status_code == 400, pid
    resp = client.post(
        "/api/change-plans",
        json={
            "id": "Kin.pdf",
            "patches": B0,
            "source": "assistant",
            "from_plan": "0" * 24,
            "add_todo": "x",
        },
    )
    assert resp.get_json()["code"] == "change_plan_unknown"


# --------------------------------------------------------------------------- 出版规范 `standard`
STD = {
    "name": "Tavotto 默认出版规范",
    "chosen": False,
    "rules": {"single_column_mm": 88, "min_font_pt": 6},
    "issues": [{"severity": "warn", "text": "最小字号 5 pt"}],
}


def test_standard_reaches_the_prompt_for_assistant_plans(env):
    _m, client, _figs, _worker, model, _retired = env
    seen = {}
    real = model.__call__

    def spy(**kw):
        seen.update(kw)
        return real(**kw)

    cp._CALL = spy
    model.result = {"groups": [], "unhandled": [{"comment_id": "a1", "reason": "unclear"}]}
    run_assistant(client, instruction="能按期刊标准优化吗", standard=STD)
    _h, _, block = seen["user"].partition("<standard>\n")
    got = json.loads(block.partition("\n</standard>")[0])
    assert got["rules"]["single_column_mm"] == 88 and got["chosen"] is False


@pytest.mark.parametrize(
    "bad",
    [
        "x",
        {**STD, "extra": 1},
        {**STD, "rules": {f"k{i}": 1 for i in range(31)}},
        {**STD, "issues": [{"severity": "info", "text": "x"}] * 21},
        {**STD, "issues": [{"severity": "bad", "text": "x"}]},
    ],
)
def test_bad_standard_is_a_400_and_starts_nothing(env, bad):
    _m, client, _figs, worker, model, _retired = env
    resp = post_assistant(client, standard=bad)
    assert resp.status_code == 400 and resp.get_json()["code"] == "invalid_change_plan"
    assert model.calls == 0 and worker.calls == []


def test_review_source_and_script_mode_reject_standard(env):
    _m, client, _figs, worker, model, _retired = env
    resp = post(client, standard=STD)
    assert resp.status_code == 400 and resp.get_json()["code"] == "invalid_change_plan"
    resp = post_assistant(client, standard=STD, mode="script")
    assert resp.status_code == 400 and resp.get_json()["code"] == "invalid_change_plan"
    assert model.calls == 0 and worker.calls == []


# --------------------------------------------------------------------------- 排版审阅按图拆开（ADR 0206 修订 2026-12-04）
def test_layout_review_batch_payloads_for_two_figures_run_side_by_side(env):
    """前端把排版意见按图拆开、锚点换成图内比例后走现有的 `comments` 字段：后端不认识排版，两张图的两份请求同时在跑、
    同一条整页意见（o1）在两份里各发一次，各自出方案；请求里不带 `share_id`（那条路只认单图记录）。"""
    _m, client, _figs, _worker, model, _retired = env
    seen: list[str] = []
    real = model.__call__

    def spy(**kw):
        seen.append(kw["user"])
        return real(**kw)

    cp._CALL = spy
    common = {"v": 1, "created_at": "2026-12-04T00:00:00Z", "replies": [], "resolved": False}
    whole_page = {
        "id": "o1",
        "anchor": {"kind": "overall"},
        "text": "整体字号偏小",
        "author": "A",
        **common,
    }
    first = [
        whole_page,
        {
            "id": "c1",
            "anchor": {"kind": "element", "gid": "ax0.line0", "box": [0.1, 0.2, 0.3, 0.1]},
            "text": "线太细了",
            "author": "A",
            **common,
        },
    ]
    second = [
        whole_page,
        {
            "id": "c3",
            "anchor": {"kind": "region", "box": [0.25, 0.4, 0.2, 0.15]},
            "text": "这里太挤",
            "author": "B",
            **common,
        },
    ]
    a = post(client, comments=first, client_request_id="rid-layout-a")
    b = post(client, id="Other.pdf", comments=second, client_request_id="rid-layout-b")
    assert a.status_code == 202 and b.status_code == 202, (a.get_json(), b.get_json())
    out_a = wait(client, a.get_json()["plan_id"])
    out_b = wait(client, b.get_json()["plan_id"])
    assert out_a["state"] == "ready" and out_a["plan"]["base"]["target"] == "Kin.pdf"
    assert out_b["state"] == "ready" and out_b["plan"]["base"]["target"] == "Other.pdf"
    joined = "\n".join(seen)
    assert joined.count("整体字号偏小") == 2 and "这里太挤" in joined and "线太细了" in joined
    # 审阅者称呼不发给模型（隐私说明里的那一句）
    assert '"A"' not in joined and '"B"' not in joined


def test_the_answer_blocks_switch_is_stored_and_read_back(env, monkeypatch):
    """ADR 0245 设置里的开关：12-21 起默认开；PUT 存显式布尔值，能力与 /api/experiments 都读得回来；不冲掉同一项里的色带子开关。"""
    m, client, *_ = env
    monkeypatch.setattr(m.engine_ai, "capabilities", lambda refresh=False: {})
    assert client.get("/api/ai/capabilities").get_json()["answer_blocks_enabled"] is True
    cp.config.set_ai_settings({"answer_blocks": {"colormaps": True}})
    resp = client.put("/api/ai/answer-blocks", json={"enabled": True})
    assert resp.status_code == 200 and resp.get_json() == {"answer_blocks_enabled": True}
    assert client.get("/api/ai/capabilities").get_json()["answer_blocks_enabled"] is True
    assert client.get("/api/experiments").get_json()["answer_blocks"] is True
    assert client.put("/api/ai/answer-blocks", json={"enabled": False}).get_json() == {
        "answer_blocks_enabled": False
    }
    assert cp.config.load()["ai"]["answer_blocks"] == {"colormaps": True, "enabled": False}
    assert client.get("/api/experiments").get_json()["answer_blocks"] is False


@pytest.mark.parametrize(
    "body", [None, {}, {"enabled": "yes"}, {"enabled": 1}, [True], {"enabled": True, "x": 1}]
)
def test_the_answer_blocks_switch_refuses_anything_but_a_boolean(env, body):
    _m, client, *_ = env
    assert client.put("/api/ai/answer-blocks", json=body).status_code == 400


def test_a_gateway_pause_sends_the_question_without_answer_blocks(env, monkeypatch):
    """每周看护连续两周超线、维护者批准后，内置 AI 网关在改图任务回包里下发 `"answer_blocks": "off"`（ADR 0245「看护」）：
    之后的提问不再带结构块规则（退回 Markdown），用户自己的开关不动；网关改回去（缺字段）就恢复。"""
    from tavotto.engine import hosted_ai

    _m, client, _figs, _worker, model, _retired = env
    seen: list[str] = []
    real = model.__call__

    def spy(**kw):
        seen.append(kw["system"])
        return real(**kw)

    cp._CALL = spy
    model.result = {
        "intent": "question",
        "groups": [],
        "unhandled": [],
        "answer": {"lead": "线宽 1.5 pt 合适。"},
    }
    monkeypatch.setattr(hosted_ai, "_answer_blocks_off", False)
    hosted = {"kind": "fake", "hosted": True}
    monkeypatch.setattr(cp, "_RESOLVE", lambda budget=None, **kw: (hosted, "", ""))
    head = "## 回答提问时用结构块"
    run_assistant(client, instruction="线宽多少合适？", answer_blocks=True)
    assert head in seen[-1], "没收到暂停：照常带结构块"
    hosted_ai.note_answer_blocks_off(True)
    run_assistant(client, instruction="线宽多少合适？", answer_blocks=True)
    assert head not in seen[-1]
    assert cp.answer_blocks_enabled() is True, "用户的开关不动"
    hosted.pop("hosted")  # 换成自己填的 Key：网关的暂停管不到它
    run_assistant(client, instruction="线宽多少合适？", answer_blocks=True)
    assert head in seen[-1]
    hosted["hosted"] = True
    hosted_ai.note_answer_blocks_off(False)
    run_assistant(client, instruction="线宽多少合适？", answer_blocks=True)
    assert head in seen[-1]


# --------------------------------------------------------------------------- 方案缩略图（ADR 0245，Desk c-9ae105af32）
def _options_answer(*changes_per_option):
    return {
        "intent": "question",
        "groups": [],
        "unhandled": [],
        "answer": {
            "lead": "1.5 到 2 pt 都合适。",
            "main": {
                "kind": "options",
                "items": [
                    {
                        "title": f"方案 {i + 1}",
                        "detail": "",
                        "say": f"线宽改为 {i + 2} pt",
                        "changes": c,
                    }
                    for i, c in enumerate(changes_per_option)
                ],
            },
        },
    }


def _previews_on(monkeypatch):
    from tavotto.engine import answerblocks

    real = answerblocks.sub_enabled
    monkeypatch.setattr(answerblocks, "sub_enabled", lambda k: True if k == "previews" else real(k))


def test_options_with_changes_get_thumbnails_and_clicking_one_applies_it_without_the_model(
    env, monkeypatch
):
    _previews_on(monkeypatch)
    _m, client, _figs, worker, model, _retired = env
    model.result = _options_answer(
        [ch("ax0.line0", "linewidth", 2)], [ch("ax0.line0", "linewidth", 3)]
    )
    out = run_assistant(client, instruction="线宽多少合适？", answer_blocks=True)
    plan = out["plan"]
    items = plan["answer"]["main"]["items"]
    assert [it["preview"] for it in items] == [
        f"/api/change-plans/{plan['id']}/option-1.png",
        f"/api/change-plans/{plan['id']}/option-2.png",
    ]
    for it in items:
        img = client.get(it["preview"])
        assert img.status_code == 200 and img.data == PNG
    # 缩略图是状态中立的快照：B0 + 这个方案的改动，不碰热态
    snaps = [p for k, p in worker.calls if k == "snap"]
    assert snaps[-1] == B0 + [
        {"gid": "ax0.line0", "prop": "linewidth", "value": 3, "identity": "id-line0"}
    ]
    assert "override" not in [k for k, _ in worker.calls]
    calls = model.calls
    # 点第二个方案：不问模型，按此刻的元素表再核一遍，出一张修改方案卡
    out2 = run_assistant(
        client, instruction="线宽改为 3 pt", from_option={"plan_id": plan["id"], "index": 1}
    )
    assert model.calls == calls
    (group,) = out2["plan"]["groups"]
    assert [(c["target_gid"], c["after"]) for c in group["changes"]] == [("ax0.line0", 3)]


def test_a_thumbnail_leaves_out_the_links_that_are_off_by_default(env, monkeypatch):
    """按名字对上的同名系列卡上默认不勾：缩略图不画它，画的与点了之后默认写的是同一组。"""
    _previews_on(monkeypatch)
    _m, client, _figs, worker, model, _retired = env
    base = json.loads(json.dumps(BASE))
    for gid in ("ax0.line0", "ax1.line0"):
        base["elements"] = [e for e in base["elements"] if e["gid"] != gid]
        base["elements"].append(
            {
                "gid": gid,
                "role": "line",
                "label": "曲线",
                "bbox": [0.1, 0.2, 0.3, 0.1],
                "editable": [{"prop": "color", "type": "color", "value": "#1f77b4"}],
            }
        )
    link = {"type": "same_condition", "from": "ax1.line0", "to": "ax0.line0"}
    base["relations"] = {"status": "ok", "relations": [{**link, "confidence": "inferred"}]}
    monkeypatch.setitem(globals(), "BASE", base)
    model.result = _options_answer(
        [ch("ax0.line0", "color", "#d62728")], [ch("ax0.line0", "color", "#2ca02c")]
    )
    plan = run_assistant(client, instruction="换什么颜色好？", answer_blocks=True)["plan"]
    thumb = [p for k, p in worker.calls if k == "snap"][-1]
    ref = {"plan_id": plan["id"], "index": 1}
    out = run_assistant(client, instruction="换成绿色", from_option=ref)["plan"]
    (group,) = out["groups"]
    assert [c.get("default_off") for c in group["changes"]] == [None, True], "联动行照旧列在卡上"
    rows = [
        sorted(x, key=lambda p: (p["gid"], p["prop"])) for x in (thumb, out["candidate_patches"])
    ]
    assert rows[0] == rows[1]
    assert [p["gid"] for p in thumb if p["prop"] == "color"] == ["ax0.line0"]


def _palettes_answer():
    items = [{"id": "okabe-ito", "why": ""}, {"id": "tol.bright", "why": ""}]
    main = {"kind": "palettes", "series": 5, "items": items}  # 系列数模型说错了也不要紧
    return {
        "intent": "question",
        "groups": [],
        "unhandled": [],
        "answer": {"lead": "换一套。", "main": main},
    }


def test_palettes_are_computed_by_the_program_and_applied_without_the_model(env, monkeypatch):
    """配色卡：改动由程序按这张图算、缩略图照它画，点一套不问模型（ADR 0245「配色在图上预览」）。"""
    _previews_on(monkeypatch)
    _m, client, _figs, worker, model, _retired = env
    model.result = _palettes_answer()
    plan = run_assistant(client, instruction="换什么配色好？", answer_blocks=True)["plan"]
    main = plan["answer"]["main"]
    assert main["series"] == len(main["items"][0]["colors"])
    for i, it in enumerate(main["items"]):
        assert it["preview"] == f"/api/change-plans/{plan['id']}/option-{i + 1}.png"
        assert {c["value"] for c in it["changes"]} == set(it["colors"]) and "box" not in it
    assert "override" not in [k for k, _ in worker.calls], "只出快照，不碰热态"
    calls = model.calls
    ref = {"plan_id": plan["id"], "index": 1}
    out = run_assistant(client, instruction="换成 Tol Bright", from_option=ref)
    assert model.calls == calls
    (group,) = out["plan"]["groups"]
    want = {(c["gid"], c["prop"], c["value"]) for c in main["items"][1]["changes"]}
    assert {(c["target_gid"], c["prop"], c["after"]) for c in group["changes"]} == want


def test_a_palette_that_did_not_take_is_left_to_the_model(env, monkeypatch):
    """画出来核对不上（还有旧颜色）：缩略图与直接套用都不给，点了照旧问模型。"""
    _previews_on(monkeypatch)
    m, client, _figs, _worker, model, _retired = env
    monkeypatch.setattr(m.engine_answerfacts, "shows_palette", lambda *_a: False)
    model.result = _palettes_answer()
    plan = run_assistant(client, instruction="换什么配色好？", answer_blocks=True)["plan"]
    assert all(
        "changes" not in it and "preview" not in it for it in plan["answer"]["main"]["items"]
    )


def test_one_option_without_valid_changes_means_no_thumbnails_at_all(env, monkeypatch):
    _previews_on(monkeypatch)
    _m, client, _figs, worker, model, _retired = env
    model.result = _options_answer(
        [ch("ax0.line0", "linewidth", 2)], [ch("ax0.nope", "linewidth", 3)]
    )
    plan = run_assistant(client, instruction="线宽多少合适？", answer_blocks=True)["plan"]
    items = plan["answer"]["main"]["items"]
    assert "preview" not in items[0] and "preview" not in items[1]
    assert "changes" in items[0] and "changes" not in items[1], "编造的元素整组不要"
    assert client.get(f"/api/change-plans/{plan['id']}/option-1.png").status_code != 200
    # 没有改动的方案点了照常问模型
    calls = model.calls
    model.result = {
        "groups": [{"comment_id": "a1", "changes": [ch("ax0.line0", "linewidth", 3)]}],
        "unhandled": [],
    }
    run_assistant(
        client, instruction="线宽改为 3 pt", from_option={"plan_id": plan["id"], "index": 1}
    )
    assert model.calls == calls + 1


def test_thumbnails_are_dropped_when_a_render_outlasts_the_budget(env, monkeypatch):
    _previews_on(monkeypatch)
    monkeypatch.setattr(cp, "OPTION_THUMB_BUDGET_S", 0.05)
    _m, client, _figs, worker, model, _retired = env
    release = threading.Event()
    held: list = []

    def block(patches):
        if any(p["prop"] == "linewidth" for p in patches):
            held.append(release.wait(30))

    worker.on_snapshot = block
    model.result = _options_answer(
        [ch("ax0.line0", "linewidth", 2)], [ch("ax0.line0", "linewidth", 3)]
    )
    try:
        plan = run_assistant(client, instruction="线宽多少合适？", answer_blocks=True)["plan"]
        # 回答出来时那次渲染还卡着：没有等它
        assert held == []
        assert all("preview" not in it for it in plan["answer"]["main"]["items"])
    finally:
        release.set()


def test_the_thumbnail_shows_what_clicking_the_option_applies(env, monkeypatch):
    """缩略图与点击走同一套：`adjust_proposal` 并进来的改动，缩略图里也画上。"""
    _previews_on(monkeypatch)
    _m, client, _figs, worker, model, _retired = env
    real = cp.adjust_proposal
    seen: list = []

    def adjust(proposal, manifest):
        out = real(proposal, manifest)
        out = json.loads(json.dumps(out))
        for g in out["groups"]:
            g["changes"].append({"gid": "ax0.title", "prop": "fontsize", "value": 11})
        seen.append(out)
        return out

    monkeypatch.setattr(cp, "adjust_proposal", adjust)
    model.result = _options_answer(
        [ch("ax0.line0", "linewidth", 2)], [ch("ax0.line0", "linewidth", 3)]
    )
    run_assistant(client, instruction="线宽多少合适？", answer_blocks=True)
    snaps = [p for k, p in worker.calls if k == "snap"]
    assert len(seen) >= 2
    assert all(any(p["value"] == 11 for p in s) for s in snaps[-2:])


def test_the_thumbnail_marks_come_from_the_picture_that_was_drawn(env, monkeypatch):
    """圈选框按画出那张图的 manifest 与实际画上的改动算（含并进来的联动改动、腾边距之后的位置），不按改前的图和原始改动。"""
    _previews_on(monkeypatch)
    _m, client, _figs, worker, model, _retired = env
    real_manifest, real_adjust = worker._manifest, cp.adjust_proposal

    def moving(patches):
        out = real_manifest(patches)
        out["size_mm"] = [90, 60]
        width = next((p["value"] for p in patches if p["prop"] == "linewidth"), 0)
        room = any(p["prop"] == "position" for p in patches)
        for e in out["elements"]:
            if e["gid"] == "ax0.line0":
                e["bbox"] = [0.2 if room else 0.1, 0.1, width / 10, 0.1]
            elif e["gid"] == "ax0.title":
                e["bbox"] = [0.3, 0.3, 0.1, 0.1]
        return out

    def linked(proposal, manifest):
        out = json.loads(json.dumps(real_adjust(proposal, manifest)))
        for g in out["groups"]:
            g["changes"].append({"gid": "ax0.title", "prop": "fontsize", "value": 11})
        return out

    def make_room(before, after, candidate, base, render):
        moved = [*candidate, {"gid": "ax0", "prop": "position", "value": [0, 0, 1, 1]}]
        return cp.Room(moved, render(moved), {}, [])

    monkeypatch.setattr(worker, "_manifest", moving)
    monkeypatch.setattr(cp, "adjust_proposal", linked)
    monkeypatch.setattr(cp, "make_room", make_room)
    model.result = _options_answer(
        [ch("ax0.line0", "linewidth", 2)], [ch("ax0.line0", "linewidth", 3)]
    )
    plan = run_assistant(client, instruction="线宽多少合适？", answer_blocks=True)["plan"]
    items = plan["answer"]["main"]["items"]
    assert [it.get("aspect") for it in items] == [1.5, 1.5]
    # 并上联动的标题框（右下到 0.4），左边是腾过边距的 0.2，宽随各自的线宽
    assert [it.get("box") for it in items] == [[0.2, 0.1, 0.2, 0.3], [0.2, 0.1, 0.3, 0.3]]


def test_no_thumbnails_when_an_option_needs_the_script_on_click(env, monkeypatch):
    _previews_on(monkeypatch)
    _m, client, _figs, _worker, model, _retired = env

    def to_script(proposal, manifest):
        if not proposal["groups"]:
            return proposal
        return {
            **proposal,
            "groups": [],
            "unhandled": [{"comment_id": "a1", "reason": "needs_script"}],
        }

    monkeypatch.setattr(cp, "route_partial_series", to_script)
    model.result = _options_answer(
        [ch("ax0.line0", "linewidth", 2)], [ch("ax0.line0", "linewidth", 3)]
    )
    plan = run_assistant(client, instruction="线宽多少合适？", answer_blocks=True)["plan"]
    assert all("preview" not in it for it in plan["answer"]["main"]["items"])


def test_previews_off_keeps_options_without_changes(env, monkeypatch):
    from tavotto.engine import answerblocks

    real = answerblocks.sub_enabled
    monkeypatch.setattr(
        answerblocks, "sub_enabled", lambda k: False if k == "previews" else real(k)
    )
    _m, client, _figs, worker, model, _retired = env
    model.result = _options_answer(
        [ch("ax0.line0", "linewidth", 2)], [ch("ax0.line0", "linewidth", 3)]
    )
    plan = run_assistant(client, instruction="线宽多少合适？", answer_blocks=True)["plan"]
    assert all(
        "changes" not in it and "preview" not in it for it in plan["answer"]["main"]["items"]
    )


def _tune(*items):
    main = {"kind": "tune", "items": list(items), "say": "按这些数值改"}
    return {"intent": "question", "answer": {"lead": "可以粗一点。", "main": main}}


def _tune_on(monkeypatch):
    from tavotto.engine import answerblocks

    real = answerblocks.sub_enabled
    monkeypatch.setattr(answerblocks, "sub_enabled", lambda k: k == "tune_live" or real(k))


def _width(target="ax0.line0", prop="linewidth", **kw):
    row = {"label": "线宽", "unit": "pt", "to": 2, "targets": [{"gid": target, "prop": prop}]}
    return {**row, **kw}


def test_tuned_values_are_applied_to_the_stored_targets_without_the_model(env, monkeypatch):
    _tune_on(monkeypatch)
    _m, client, _figs, _worker, model, _retired = env
    model.result = _tune(_width())
    plan = run_assistant(client, instruction="线宽多少合适？", answer_blocks=True)["plan"]
    assert plan["answer"]["main"]["items"][0]["targets"] == [
        {"gid": "ax0.line0", "prop": "linewidth"}
    ]
    calls = model.calls
    ref = {"plan_id": plan["id"], "values": [3.5]}
    out = run_assistant(client, instruction="按这些数值改（线宽：3.5 pt）", from_option=ref)
    assert model.calls == calls, "看到什么就改成什么，不再问模型"
    (group,) = out["plan"]["groups"]
    assert [(c["target_gid"], c["after"]) for c in group["changes"]] == [("ax0.line0", 3.5)]


def test_two_tuned_values_never_share_one_target(env, monkeypatch):
    _tune_on(monkeypatch)
    _m, client, _figs, _worker, model, _retired = env
    model.result = _tune(_width(), _width(label="粗细"))
    plan = run_assistant(client, instruction="线宽多少合适？", answer_blocks=True)["plan"]
    assert ["targets" in it for it in plan["answer"]["main"]["items"]] == [True, False]


@pytest.mark.parametrize(("per_item", "kept"), [(15, True), (16, False)])
def test_tune_targets_over_the_combined_change_limit_drop_for_the_whole_card(per_item, kept):
    """单项都过、合起来超过一组的条数上限：点「确定」只会改一部分，整张卡不给目标。"""
    from tavotto.engine import changeplan

    field = {"prop": "linewidth", "type": "number", "value": 1.0, "min": 0.0, "max": 20.0}
    gids = [f"ax0.line{i}" for i in range(4 * per_item)]
    manifest = {"elements": [{"gid": g, "role": "line", "editable": [dict(field)]} for g in gids]}
    items = [
        {
            "label": str(n),
            "to": 2,
            "targets": [{"gid": g, "prop": "linewidth"} for g in gids[n::4]],
        }
        for n in range(4)
    ]
    answer = {"main": {"kind": "tune", "items": items}}
    changeplan.option_changes(answer, manifest)
    assert all(("targets" in it) == kept and ("max" in it) == kept for it in items)
    assert (changeplan.tune_preset({"answer": answer}, [3, 3, 3, 3]) is not None) == kept


@pytest.mark.parametrize(
    "row",
    [
        _width("ax0.nope"),
        _width(prop="nope"),
        _width(prop="color"),
        _width(**{"from": 77}),  # 说的现值不是这个属性此刻的值：多半对错了属性
    ],
)
def test_tune_targets_that_do_not_fit_the_figure_are_dropped(env, monkeypatch, row):
    _tune_on(monkeypatch)
    _m, client, _figs, _worker, model, _retired = env
    model.result = _tune(row)
    plan = run_assistant(client, instruction="线宽多少合适？", answer_blocks=True)["plan"]
    assert "targets" not in plan["answer"]["main"]["items"][0]
    # 没有目标：点「确定」照旧交给模型
    calls = model.calls
    model.result = {
        "groups": [{"comment_id": "a1", "changes": [ch("ax0.line0", "linewidth", 3)]}],
        "unhandled": [],
    }
    ref = {"plan_id": plan["id"], "values": [3]}
    run_assistant(client, instruction="线宽改为 3 pt", from_option=ref)
    assert model.calls == calls + 1


@pytest.mark.parametrize(
    "ref",
    [
        {"plan_id": "x"},
        {"plan_id": "../x", "index": 0},
        "p",
        {"plan_id": "a" * 32, "index": 0, "x": 1},
        {"plan_id": "a" * 32, "index": 0, "values": [1]},
        {"plan_id": "a" * 32, "values": []},
        {"plan_id": "a" * 32, "values": [True]},
        {"plan_id": "a" * 32, "values": ["1"]},
        {"plan_id": "a" * 32, "values": [1, 2, 3, 4, 5]},
    ],
)
def test_from_option_shape_is_checked(env, ref):
    _m, client, *_ = env
    resp = post_assistant(client, from_option=ref)
    assert resp.status_code == 400 and resp.get_json()["code"] == "invalid_change_plan"


def test_checklist_numbers_are_claimed_in_the_answer_and_rechecked_later(env):
    """清单里的数由程序认领（`live`），图改过后界面原样带回来重新核（ADR 0245）。"""
    _m, client, _figs, _worker, model, _retired = env
    size = next(
        f["value"]
        for e in BASE["elements"]
        if e["gid"] == "ax0.title"
        for f in e["editable"]
        if f["prop"] == "fontsize"
    )
    items = [
        {"label": "标题字号", "value": f"{8} pt", "status": "warn", "hint": "提到 30 pt"},
        {"label": "图例位置", "value": "右上", "status": "warn"},
    ]
    model.result = {
        "intent": "question", "groups": [], "unhandled": [],
        "answer": {"lead": "偏小。", "main": {"kind": "checks", "items": items}},
    }  # fmt: skip
    assert size != 8, "认领按图此刻（B0 之后）的字号，不是脚本原值"
    rows = run_assistant(client, instruction="字号合适吗？", answer_blocks=True)["plan"]["answer"][
        "main"
    ]["items"]
    assert rows[0]["live"]["goal"] == {"min": 30.0} and "live" not in rows[1]
    els = [_facts_el("ax0.title", "title", fontsize=30)]
    body = {
        "kind": "checks",
        "elements": els,
        "rows": rows and [{k: r.get(k) for k in ("live", "value", "status")} for r in rows],
    }
    got = client.post("/api/change-plans/answer-facts", json=body).get_json()
    assert got == {"data": {"rows": [{"value": "30 pt", "ok": True}, None]}}


def test_from_option_is_refused_for_review_plans(env):
    _m, client, *_ = env
    resp = post(client, from_option={"plan_id": "a" * 32, "index": 0})
    assert resp.status_code == 400


def _facts_el(gid, role, **fields):
    return {
        "gid": gid,
        "role": role,
        "label": gid,
        "editable": [{"prop": k, "value": v} for k, v in fields.items()],
    }


def test_answer_facts_recompute_without_the_model_or_the_worker(env):
    """回答跟着图走（ADR 0245）：只按请求里的元素表算，不渲染、不问模型。"""
    _m, client, _figs, worker, model, _retired = env
    before = (copy.deepcopy(worker.calls), copy.deepcopy(model.calls))
    els = [_facts_el("fig", "figure", size_mm=[178, 90]), _facts_el("t", "title", fontsize=10)]
    std = {"name": "N", "chosen": True, "rules": {"single_column_width_mm": 89}, "issues": []}
    resp = client.post(
        "/api/change-plans/answer-facts", json={"kind": "fit", "elements": els, "standard": std}
    )
    assert resp.status_code == 200 and resp.headers["Cache-Control"] == "no-store"
    data = resp.get_json()["data"]
    assert data["width_mm"] == 178 and data["columns"][0]["font_pt"] == 5
    # 算不出来 = null，不是错误：界面留着原来的数据
    one = client.post("/api/change-plans/answer-facts", json={"kind": "vision", "elements": els})
    assert one.status_code == 200 and one.get_json() == {"data": None}
    assert (worker.calls, model.calls) == before


@pytest.mark.parametrize(
    "body",
    [
        [],
        {"kind": "journals", "elements": []},
        {"kind": ["fit"], "elements": []},
        {"kind": "fit"},
        {"kind": "fit", "elements": {}},
        {"kind": "fit", "elements": [], "standard": {"name": 1}},
        {"kind": "fit", "elements": [], "id": "x"},
        {"kind": "checks", "elements": []},
        {"kind": "checks", "elements": [], "rows": {}},
        {"kind": "checks", "elements": [], "rows": [{}] * 99},
        {"kind": "fit", "elements": [], "rows": []},
    ],
)
def test_answer_facts_refuse_other_shapes(env, body):
    assert env[1].post("/api/change-plans/answer-facts", json=body).status_code == 400
