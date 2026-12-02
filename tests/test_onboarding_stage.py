"""新手引导舞台的示例副本（`engine/onboardingstage.py` + `/api/onboarding-stage/open|close|suggest`）。

判据的主语：

* 「只认五个模板名」量的是**请求里的名字** → 状态码与数据目录里有没有多出东西；
* 「副本永不成为默认项目、不进最近列表」量的是**后端进程的** `DEFAULT_PROJECT` 与配置里的最近列表（不是前端的显示）；
* 「非副本 pj 一律 403」量的是请求**认领的项目**（`pj` 请求头 / 不带 pj 时的默认项目）；
* 「全程不经模型」量的是方案流水线里**模型入口被调用的次数**（`changeplan.ask_model` / `_CALL` 打桩成一调用就抛）；
* 「中途被杀」量的是**数据目录里的副本目录与派生物**在下一次打开 / 启动清扫之后还在不在，以及属主还活着时不动。
"""

from __future__ import annotations

import base64
import json
import os
import threading
import time
from pathlib import Path

import pytest

from tavotto import app as m
from tavotto.engine import (
    changeplan as cp,
    config as engine_config,
    onboardingstage as st,
    project_watch as engine_watch,
)

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    """数据目录按用例隔离；app 里 import 时算好的常量一并指过来（同 `tests/test_tutorial.py`）。"""
    d = tmp_path / "data"
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(d))
    monkeypatch.setattr(m, "AUTOSAVE_DIR", d / "layouts" / "_autosave")
    monkeypatch.setattr(m, "BAKED_DIR", d / "baked_overrides")
    return d


@pytest.fixture
def client(data_dir):
    m.app.config["TESTING"] = True
    m.reset_projects()
    yield m.app.test_client()
    m.reset_projects()
    engine_watch.stop()


def _user_project(tmp_path: Path) -> Path:
    figs = tmp_path / "mine"
    figs.mkdir()
    (figs / "fig.py").write_text("print('mine')\n", encoding="utf-8")
    return figs


def _open(client, template="line_band"):
    return client.post("/api/onboarding-stage/open", json={"template": template})


def _stage_pid(resp) -> str:
    return resp.get_json()["project"]["id"]


# --------------------------------------------------------------------------- 模板与打开
def test_every_template_in_the_closed_set_ships_with_the_package():
    root = st.resource_root()
    for name in st.TEMPLATES:
        assert (root / name / "tavotto_registry.json").is_file(), name
        assert (root / name / "kinetics.csv").is_file(), name


@pytest.mark.parametrize(
    "name", ["", "nope", "../tutorial_project", "line_band/../script", None, 3, ["line_band"]]
)
def test_only_the_five_template_names_are_accepted(client, data_dir, name):
    resp = client.post("/api/onboarding-stage/open", json={"template": name})
    assert resp.status_code == 400
    assert resp.get_json()["code"] == "stage_template_unknown"
    assert not (data_dir / "onboarding_stage").exists()
    assert m.PROJECTS == {}


@pytest.mark.parametrize("name", st.TEMPLATES)
def test_open_copies_the_template_to_a_fixed_place_and_opens_it(client, data_dir, name):
    resp = _open(client, name)
    assert resp.status_code == 200, resp.get_json()
    project = resp.get_json()["project"]
    copy = data_dir / "onboarding_stage" / name / "kinetics"
    assert (copy / "tavotto_registry.json").is_file()
    assert Path(project["figures_dir"]).resolve() == copy.resolve()
    # 固定位置 = 固定项目 id
    assert project["id"] == m._project_id(copy)
    # 包内模板一个字节不改
    assert (st.resource_root() / name / "tavotto_registry.json").is_file()


def test_open_again_discards_the_previous_copy(client, data_dir):
    first = _stage_pid(_open(client, "line_band"))
    (data_dir / "onboarding_stage" / "line_band" / "kinetics" / "scratch.txt").write_text("x")
    second = _stage_pid(_open(client, "script"))
    assert first not in m.PROJECTS
    assert list(m.PROJECTS) == [second]
    assert sorted(p.name for p in (data_dir / "onboarding_stage").iterdir()) == ["script"]


# --------------------------------------------------------------------------- 默认项目与最近列表
def test_copy_never_becomes_the_default_project_for_a_new_user(client):
    _open(client)
    assert m.DEFAULT_PROJECT is None
    # 不带 pj 的请求（含下次打开应用）落不到副本上
    assert client.get("/api/project").get_json().get("open") is False
    assert engine_config.load().get("recent_projects", []) == []


def test_existing_user_project_stays_default_and_recent_is_untouched(client, tmp_path):
    mine = _user_project(tmp_path)
    m.open_project(str(mine))
    before_default = m.DEFAULT_PROJECT
    before_recent = engine_config.load().get("recent_projects")
    _open(client)
    assert m.DEFAULT_PROJECT == before_default
    assert engine_config.load().get("recent_projects") == before_recent
    # 用户关掉自己的项目：接任的默认项目也不能是副本
    m.close_project(before_default)
    assert m.DEFAULT_PROJECT is None


def test_opening_the_copy_path_through_the_normal_entry_is_still_ephemeral(client, data_dir):
    pid = _stage_pid(_open(client))
    m.close_project(pid)
    m.open_project(str(data_dir / "onboarding_stage" / "line_band" / "kinetics"))
    assert m.DEFAULT_PROJECT is None
    assert engine_config.load().get("recent_projects", []) == []


# --------------------------------------------------------------------------- 关闭与派生物
def test_close_closes_the_copy_removes_it_and_purges_its_derived_data(client, data_dir):
    pid = _stage_pid(_open(client))
    plans = cp.root() / pid / "deadbeefdeadbeefdeadbeef"
    plans.mkdir(parents=True)
    backups = data_dir / "script_backups" / pid
    backups.mkdir(parents=True)
    baked = m.BAKED_DIR / f"{pid}.json"
    baked.parent.mkdir(parents=True, exist_ok=True)
    baked.write_text("{}")
    # 别的项目名下的同类派生物不碰
    other = cp.root() / "0123456789ab"
    other.mkdir(parents=True)

    resp = client.post("/api/onboarding-stage/close")
    assert resp.status_code == 200 and resp.get_json() == {"closed": 1}
    assert pid not in m.PROJECTS
    assert list((data_dir / "onboarding_stage").iterdir()) == []
    assert not (cp.root() / pid).exists()
    assert not backups.exists()
    assert not baked.exists()
    assert other.is_dir()


def test_close_accepts_an_empty_beacon_body_and_is_idempotent(client):
    _open(client)
    assert (
        client.post("/api/onboarding-stage/close", data=b"", content_type="text/plain").status_code
        == 200
    )
    resp = client.post("/api/onboarding-stage/close", data=b"", content_type="text/plain")
    assert resp.status_code == 200 and resp.get_json() == {"closed": 0}


def test_close_leaves_the_user_project_alone(client, tmp_path):
    mine = _user_project(tmp_path)
    m.open_project(str(mine))
    _open(client)
    client.post("/api/onboarding-stage/close")
    assert [c.path.resolve() for c in m.PROJECTS.values()] == [mine.resolve()]
    assert (mine / "fig.py").read_text(encoding="utf-8") == "print('mine')\n"


# --------------------------------------------------------------------------- 并发与中途被杀
def test_concurrent_opens_end_with_exactly_one_intact_copy(client, data_dir):
    results: list[int] = []

    def go(name):
        with m.app.test_client() as c:
            results.append(_open(c, name).status_code)

    threads = [threading.Thread(target=go, args=(n,)) for n in st.TEMPLATES]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert results == [200] * len(st.TEMPLATES)
    stage = [c for c in m.PROJECTS.values() if st.is_stage_path(c.path)]
    assert len(stage) == 1
    slots = [p for p in (data_dir / "onboarding_stage").iterdir()]
    assert len(slots) == 1 and not slots[0].name.startswith(".")
    assert (slots[0] / "kinetics" / "tavotto_registry.json").is_file()


def _leftover(data_dir: Path, name: str, pid: int, at: float | None = None) -> Path:
    slot = data_dir / "onboarding_stage" / name
    (slot / "kinetics").mkdir(parents=True)
    (slot / "kinetics" / "tavotto_registry.json").write_text("{}")
    (slot / st.OWNER_FILE).write_text(json.dumps({"pid": pid, "at": at or time.time()}))
    return slot


def _dead_pid() -> int:
    pid = 2**22 + 12345
    while st.pid_alive(pid) is not False:
        pid += 1
    return pid


def test_startup_sweep_removes_a_copy_left_by_a_killed_process(client, data_dir):
    slot = _leftover(data_dir, "script", _dead_pid())
    pid = m._project_id(slot / "kinetics")
    (cp.root() / pid / "deadbeefdeadbeefdeadbeef").mkdir(parents=True)
    m._sweep_onboarding_stage()
    assert not slot.exists()
    assert not (cp.root() / pid).exists()


def test_a_copy_owned_by_another_live_process_is_left_alone(client, data_dir):
    other = os.getppid()  # 活着、且不是本进程
    slot = _leftover(data_dir, "script", other)
    pid = m._project_id(slot / "kinetics")
    (cp.root() / pid / "deadbeefdeadbeefdeadbeef").mkdir(parents=True)

    resp = _open(client, "line_band")
    assert resp.status_code == 409 and resp.get_json()["code"] == "stage_busy"
    m._sweep_onboarding_stage()
    assert (slot / "kinetics" / "tavotto_registry.json").is_file()
    assert (cp.root() / pid).is_dir()  # 别的进程正在用的方案不清


def test_a_stale_owner_record_counts_as_no_owner(client, data_dir):
    slot = _leftover(data_dir, "script", os.getppid(), at=time.time() - st.OWNER_MAX_AGE_S - 60)
    resp = _open(client, "line_band")
    assert resp.status_code == 200
    assert not slot.exists()


def test_a_failed_copy_leaves_no_half_copy(client, data_dir, monkeypatch):
    def boom(src, dst, *a, **k):
        Path(dst).mkdir(parents=True)
        (Path(dst) / "half.txt").write_text("x")
        raise OSError("disk full (simulated)")

    monkeypatch.setattr(st.shutil, "copytree", boom)
    resp = _open(client)
    assert resp.status_code == 500 and resp.get_json()["code"] == "stage_copy_failed"
    assert list((data_dir / "onboarding_stage").iterdir()) == []
    assert m.PROJECTS == {}


# --------------------------------------------------------------------------- 示例建议（不经模型）
def _el(gid, role, fields):
    return {
        "gid": gid,
        "role": role,
        "label": gid,
        "bbox": [0.1, 0.2, 0.3, 0.1],
        "editable": fields,
    }


def _weight(value):
    return {"prop": "weight", "type": "enum", "value": value, "options": ["normal", "bold"]}


def _manifest(weight="bold"):
    return {
        "elements": [
            _el(
                "axes_0.xlabel",
                "xlabel",
                [{"prop": "text", "type": "text", "value": "time (min)"}, _weight(weight)],
            ),
            _el(
                "axes_0.ylabel",
                "ylabel",
                [{"prop": "text", "type": "text", "value": "Conversion (–)"}, _weight(weight)],
            ),
        ]
    }


class FakeWorker:
    """只会出图（状态中立的快照）和 override 的假 worker：manifest 跟着 patches 变。"""

    script_name = "tavotto_figures/kinetics_figure.py"
    figures_dir = "/stage-test"
    execution_replaces_current = False

    def __init__(self, weight="bold"):
        self.weight = weight
        self.calls: list[tuple[str, list]] = []

    def _man(self, patches):
        man = _manifest(self.weight)
        for p in patches:
            for e in man["elements"]:
                if e["gid"] == p["gid"]:
                    for f in e["editable"]:
                        if f["prop"] == p["prop"]:
                            f["value"] = p["value"]
        return man

    def preview_png_snapshot(self, stem, patches, width, **_kw):
        self.calls.append(("snap", list(patches)))
        return {"png": base64.b64encode(PNG).decode(), "manifest": self._man(patches)}

    def override(self, stem, patches, preview_dpi=None, inline_svg=False):
        self.calls.append(("override", list(patches)))
        return {"manifest": self._man(patches), "warnings": []}


@pytest.fixture
def stage(client, monkeypatch):
    """开好副本；渲染换成假 worker；方案任务表按用例隔离；**模型入口一碰就炸**。"""
    pid = _stage_pid(_open(client))
    worker = FakeWorker()
    monkeypatch.setattr(
        m, "_resolve_engine_worker", lambda rel_id, **kw: (worker, "kinetics_figure")
    )
    monkeypatch.setattr(m.engine_pool, "invalidate", lambda *a, **k: None)
    monkeypatch.setattr(cp, "_TASKS", {})
    monkeypatch.setattr(cp, "_BY_FIGURE", {})
    monkeypatch.setattr(cp, "_BY_RID", {})
    model_calls: list[str] = []

    def no_model(*a, **k):
        model_calls.append("called")
        raise AssertionError("示例建议不许经模型")

    monkeypatch.setattr(cp, "ask_model", no_model)
    monkeypatch.setattr(cp, "_CALL", no_model)
    monkeypatch.setattr(cp, "_PRECHECK", no_model)
    monkeypatch.setattr(cp, "_RESOLVE", no_model)
    return pid, worker, model_calls


def _suggest(client, pid, **over):
    body = {"id": "tavotto_figures/kinetics_figure.pdf", "patches": [], **over}
    return client.post(
        "/api/onboarding-stage/suggest", json=body, headers={"X-Tavotto-Project": pid}
    )


def _wait(client, pid, plan_id, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        out = client.get(
            f"/api/change-plans/{plan_id}", headers={"X-Tavotto-Project": pid}
        ).get_json()
        if out.get("state") != "running":
            return out
        time.sleep(0.01)
    raise AssertionError("示例方案没有在时限内结束")


def test_suggest_builds_the_example_plan_without_any_model_call(client, stage):
    pid, worker, model_calls = stage
    resp = _suggest(client, pid)
    assert resp.status_code == 202, resp.get_json()
    out = _wait(client, pid, resp.get_json()["plan_id"])
    assert out["state"] == "ready", out
    plan = out["plan"]
    assert model_calls == []
    assert plan["source"] == "assistant"
    assert [t["label"] for t in plan["todos"]] == ["示例：坐标轴标题改为常规字重"]
    changes = sorted(
        (c["target_gid"], c["prop"], c["after"]) for g in plan["groups"] for c in g["changes"]
    )
    assert changes == [
        ("axes_0.xlabel", "weight", "normal"),
        ("axes_0.ylabel", "weight", "normal"),
    ]
    # 与改图助手同一条流水线：对热 worker 做过 override 就作废会话、不还原，方案标「需要重放」（前端按全量列表冷重放）
    assert any(c[0] == "override" for c in worker.calls)
    assert plan["replay_required"] is True


def test_suggest_picks_the_next_example_when_the_first_no_longer_holds():
    man = _manifest(weight="normal")
    man["elements"].append(
        _el(
            "axes_0.xticks",
            "xticks",
            [
                {
                    "prop": "direction",
                    "type": "enum",
                    "value": "in",
                    "options": ["in", "out", "inout"],
                }
            ],
        )
    )
    assert st.pick_example(man)["label"] == "示例：刻度线改为朝外"
    assert st.pick_example(_manifest("bold"))["changes"] == [
        {"gid": "axes_0.xlabel", "prop": "weight", "value": "normal"},
        {"gid": "axes_0.ylabel", "prop": "weight", "value": "normal"},
    ]


def test_suggest_refuses_a_project_that_is_not_the_copy(client, stage, tmp_path):
    mine = _user_project(tmp_path)
    user_pid = m.open_project(str(mine))["id"]
    resp = _suggest(client, user_pid)
    assert resp.status_code == 403 and resp.get_json()["code"] == "stage_not_copy"
    # 不带 pj：落到默认项目（用户的）上，同样拒绝
    resp = client.post("/api/onboarding-stage/suggest", json={"id": "x.pdf", "patches": []})
    assert resp.status_code == 403 and resp.get_json()["code"] == "stage_not_copy"


def test_suggest_refuses_when_no_copy_is_open(client):
    resp = client.post("/api/onboarding-stage/suggest", json={"id": "x.pdf", "patches": []})
    assert resp.status_code == 403 and resp.get_json()["code"] == "stage_not_copy"


@pytest.mark.parametrize(
    "body",
    [
        {"id": "", "patches": []},
        {"id": "a.pdf", "patches": "nope"},
        {"id": "a.pdf", "patches": [], "client_request_id": "bad id!"},
    ],
)
def test_suggest_rejects_malformed_requests(client, stage, body):
    pid = stage[0]
    resp = client.post(
        "/api/onboarding-stage/suggest", json=body, headers={"X-Tavotto-Project": pid}
    )
    assert resp.status_code == 400


# --------------------------------------------------------------------------- 逃生口
def test_escape_hatch_makes_open_and_suggest_unavailable_but_close_still_works(
    client, data_dir, monkeypatch
):
    pid = _stage_pid(_open(client))  # 逃生口打开之前就有的一份副本
    monkeypatch.setenv(st.DISABLE_ENV, "1")

    resp = _open(client, "script")
    assert resp.status_code == 503 and resp.get_json()["code"] == "stage_disabled"
    resp = client.post(
        "/api/onboarding-stage/suggest",
        json={"id": "x.pdf", "patches": []},
        headers={"X-Tavotto-Project": pid},
    )
    assert resp.status_code == 503 and resp.get_json()["code"] == "stage_disabled"
    # 不可用的请求什么都没动：原来那份副本还在、没有新建
    assert sorted(p.name for p in (data_dir / "onboarding_stage").iterdir()) == ["line_band"]

    resp = client.post("/api/onboarding-stage/close")
    assert resp.status_code == 200 and resp.get_json() == {"closed": 1}
    assert list((data_dir / "onboarding_stage").iterdir()) == []


@pytest.mark.parametrize("value", ["", "0", "true", "yes"])
def test_escape_hatch_only_recognises_exactly_1(client, monkeypatch, value):
    monkeypatch.setenv(st.DISABLE_ENV, value)
    assert _open(client).status_code == 200
