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
    pool as engine_pool,
    prewarm as engine_prewarm,
    project_watch as engine_watch,
    projectenv as engine_projectenv,
    runtime as engine_runtime,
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


@pytest.fixture(autouse=True)
def warm_ups(monkeypatch):
    """开副本时的后台热身（落环境决定 + 预热）默认只记下、不跑：真跑会体检解释器、起 worker。
    热身本身由下面「预热」那一节的用例按需同步调用 `m._stage_warm_up` 来量。"""
    calls: list[tuple] = []
    monkeypatch.setattr(
        m, "_start_stage_warm_up", lambda ctx, name: calls.append((ctx, name, m._STAGE_GEN[0]))
    )
    engine_prewarm.PREWARM.reset()
    yield calls
    engine_prewarm.PREWARM.reset()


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


def test_suggest_follows_the_stage_locale_for_the_plan_and_the_examples(client, stage):
    """请求带 `locale: en-US`：方案的待办标题（内容数据）是英文那一套；回包里的 `examples` 只给 id 与同一份标题（前端按标题对回 id）。"""
    pid, _worker, model_calls = stage
    resp = _suggest(client, pid, locale="en-US")
    assert resp.status_code == 202, resp.get_json()
    examples = resp.get_json()["examples"]
    assert examples == [
        {"id": "weight", "label": "Example: set axis titles to regular weight"},
        {"id": "ticks", "label": "Example: point tick marks outward"},
        {"id": "legend", "label": "Example: match legend text size to tick labels"},
    ]
    out = _wait(client, pid, resp.get_json()["plan_id"])
    assert out["state"] == "ready", out
    labels = [t["label"] for t in out["plan"]["todos"]]
    assert labels == ["Example: set axis titles to regular weight"]
    assert labels[0] in {e["label"] for e in examples}
    assert model_calls == []


@pytest.mark.parametrize("locale", [None, "zh-CN", "fr-FR", 3, ""])
def test_suggest_falls_back_to_chinese_for_missing_or_unknown_locales(client, stage, locale):
    pid, _worker, _calls = stage
    over = {} if locale is None else {"locale": locale}
    resp = _suggest(client, pid, **over)
    assert resp.status_code == 202, resp.get_json()
    assert resp.get_json()["examples"][0] == {
        "id": "weight",
        "label": "示例：坐标轴标题改为常规字重",
    }
    out = _wait(client, pid, resp.get_json()["plan_id"])
    assert [t["label"] for t in out["plan"]["todos"]] == ["示例：坐标轴标题改为常规字重"]


def test_examples_have_stable_ids_and_both_locales_with_the_same_fields():
    """id 是前端 i18n 词条的键（`onboarding.story.assistant.example.<id>.*`），发布后不改名；界面文字（简称）不在后端。"""
    assert [ex["id"] for ex in st.EXAMPLES] == ["weight", "ticks", "legend"]
    for ex in st.EXAMPLES:
        assert set(ex["text"]) == set(st.LOCALES)
        for lang in st.LOCALES:
            assert set(ex["text"][lang]) == {"label", "why"}
            assert all(isinstance(v, str) and v.strip() for v in ex["text"][lang].values())
    assert [e["id"] for e in st.example_ids("en-US")] == ["weight", "ticks", "legend"]
    assert st.example_ids("de-DE") == st.example_ids()
    assert st.example_ids()[1] == {"id": "ticks", "label": "示例：刻度线改为朝外"}


def test_stage_fixture_example_table_matches_the_examples():
    """前端离线快照换文字用的对照表（`gen_onboarding_stage_fixture.py --examples` 生成）与 EXAMPLES 同步：改了示例文字要重生成。"""
    path = Path(__file__).resolve().parent.parent / "web/src/onboardingStage/fixtures/examples.json"
    table = json.loads(path.read_text(encoding="utf-8"))
    assert table == [
        {
            "id": ex["id"],
            "text": {
                lang: {k: ex["text"][lang][k] for k in ("label", "why")} for lang in st.LOCALES
            },
        }
        for ex in st.EXAMPLES
    ]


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
    en = st.pick_example(man, "en-US")
    assert (en["label"], en["why"]) == (
        "Example: point tick marks outward",
        "Outward ticks stay clear of the data, so points near the axes are easier to see.",
    )
    assert en["changes"] == st.pick_example(man)["changes"]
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


# --------------------------------------------------------------------------- 预热（副本自己的环境决定 + 服务端预热）
def _config_without(path) -> dict:
    """整份配置，去掉某一个项目路径名下的那条（副本自己的）。"""
    cfg = json.loads(json.dumps(engine_config.load()))
    cfg["projects"].pop(str(Path(path)), None)
    return cfg


@pytest.fixture
def warm_env(monkeypatch):
    """内置 runtime 指向本进程的解释器；预热登记只记下参数，不真起会话。"""
    import sys

    monkeypatch.setattr(engine_runtime, "bundled_python", lambda: sys.executable)
    prewarms: list[tuple] = []

    def fake_prewarm(ctx, rel_id):
        prewarms.append((str(ctx.path), rel_id))
        return {"status": "started"}

    monkeypatch.setattr(m, "_prewarm_figure", fake_prewarm)
    return prewarms


@pytest.mark.parametrize("name", st.TEMPLATES)
def test_prewarm_figure_of_every_template_is_a_script_in_that_template(name):
    script = st.PREWARM_FIGURE[name].removeprefix("runtime:").split("#", 1)[0]
    assert (st.template_dir(name) / script).is_file()


def test_open_settles_only_the_copys_own_environment_and_prewarms_its_figure(
    client, tmp_path, warm_ups, warm_env
):
    import sys

    mine = _user_project(tmp_path)
    assert client.post("/api/projects/open", json={"path": str(mine)}).status_code == 200
    engine_projectenv.remember(mine, sys.executable, automatic=True, trigger="first_open")
    before_mine = json.loads(json.dumps(engine_config.project_settings(str(mine))))

    resp = _open(client, "script")
    assert resp.status_code == 200
    copy = st.copy_path("script")
    before = _config_without(copy)
    [(ctx, name, gen)] = warm_ups
    assert name == "script" and Path(ctx.path) == copy
    m._stage_warm_up(ctx, name, gen)

    record = engine_projectenv.remembered_record(copy)
    assert record is not None and record["path"] == sys.executable
    assert record["automatic"] is False and record["trigger"] == st.ENV_TRIGGER
    # 全局设置与用户项目的环境决定逐字不变：配置里除了副本那一条，一个字节都没动
    assert _config_without(copy) == before
    assert engine_config.project_settings(str(mine)) == before_mine
    assert warm_env == [(str(copy), st.PREWARM_FIGURE["script"])]


def test_a_global_explicit_interpreter_wins_and_the_copy_gets_no_record(
    client, warm_ups, warm_env, monkeypatch
):
    monkeypatch.setattr(engine_pool, "machine_chosen_interpreter", lambda path: False)
    assert _open(client).status_code == 200
    before = engine_config.load()
    [(ctx, name, gen)] = warm_ups
    m._stage_warm_up(ctx, name, gen)
    assert engine_projectenv.remembered_record(st.copy_path("line_band")) is None
    assert engine_config.load() == before


def test_warm_up_failures_never_reach_open(client, monkeypatch):
    def boom(ctx, name):
        raise RuntimeError("warm-up exploded")

    monkeypatch.setattr(m, "_start_stage_warm_up", boom)
    assert _open(client).status_code == 200


def test_a_failing_prewarm_is_swallowed(client, warm_ups, warm_env, monkeypatch):
    def boom(ctx, rel_id):
        raise RuntimeError("prewarm exploded")

    monkeypatch.setattr(m, "_prewarm_figure", boom)
    assert _open(client).status_code == 200
    [(ctx, name, gen)] = warm_ups
    m._stage_warm_up(ctx, name, gen)  # 不抛


def test_escape_hatch_never_warms_up(client, warm_ups, warm_env, monkeypatch):
    assert _open(client).status_code == 200
    [(ctx, name, gen)] = warm_ups
    monkeypatch.setenv(st.DISABLE_ENV, "1")
    assert _open(client, "script").status_code == 503
    assert len(warm_ups) == 1  # 不可用的 open 不起热身
    m._stage_warm_up(ctx, name, gen)  # 逃生口在热身开始前打开：什么都不做
    assert warm_env == []
    assert engine_projectenv.remembered_record(st.copy_path("line_band")) is None


def test_a_warm_up_that_outlives_its_copy_does_nothing(client, warm_ups, warm_env):
    assert _open(client).status_code == 200
    [(ctx, name, gen)] = warm_ups
    assert client.post("/api/onboarding-stage/close").status_code == 200
    m._stage_warm_up(ctx, name, gen)  # 副本已关：代变了
    assert warm_env == []
    assert str(Path(st.copy_path("line_band"))) not in engine_config.load()["projects"]


def test_close_drops_the_copys_settings_and_lets_the_next_copy_prewarm_again(
    client, warm_ups, warm_env
):
    assert _open(client).status_code == 200
    copy = st.copy_path("line_band")
    [(ctx, name, gen)] = warm_ups
    m._stage_warm_up(ctx, name, gen)
    assert str(Path(copy)) in engine_config.load()["projects"]
    engine_prewarm.PREWARM._attempted.add((str(copy), st.PREWARM_FIGURE["line_band"]))

    assert client.post("/api/onboarding-stage/close").status_code == 200
    assert str(Path(copy)) not in engine_config.load()["projects"]
    assert engine_projectenv.remembered_record(copy) is None
    assert engine_prewarm.PREWARM._attempted == set()


def test_close_while_the_copy_is_prewarming_still_collects_its_worker(
    client, warm_ups, monkeypatch
):
    """预热正在取会话时关副本：等它收尾；等不到就在它结束之后再收这个路径的 worker（不留孤儿进程）。"""
    assert _open(client).status_code == 200
    copy = str(st.copy_path("line_band"))
    release = threading.Event()
    started = threading.Event()

    def slow_work():
        started.set()
        release.wait(10)

    assert engine_prewarm.PREWARM.request((copy, "fig"), slow_work, alive=0, cap=4) == "started"
    assert started.wait(5)
    shut: list[str] = []
    real_shutdown = engine_pool.shutdown_all
    monkeypatch.setattr(
        engine_pool,
        "shutdown_all",
        lambda path, wait=False: shut.append(str(path)) or real_shutdown(path, wait=wait),
    )
    monkeypatch.setattr(m, "_STAGE_PREWARM_JOIN_S", 0.05)

    assert client.post("/api/onboarding-stage/close").get_json() == {"closed": 1}
    release.set()
    for _ in range(100):
        if shut.count(copy) >= 2:  # close_project 收一次 + 预热结束后收尾线程再收一次
            break
        time.sleep(0.05)
    assert shut.count(copy) >= 2
    assert engine_prewarm.PREWARM.in_flight() is None


def test_startup_sweep_drops_settings_a_killed_process_left_for_its_copy(client, tmp_path):
    copy = st.copy_path("script")
    engine_config.set_project_settings(str(copy), {"python_env": {"automatic": False}})
    mine = _user_project(tmp_path)
    engine_config.set_project_settings(str(mine), {"python_env": {"automatic": True}})
    m._sweep_onboarding_stage()
    projects = engine_config.load()["projects"]
    assert str(Path(copy)) not in projects
    assert projects[str(Path(mine))] == {"python_env": {"automatic": True}}


def test_close_while_the_example_plan_is_running_cancels_it_and_reopen_can_suggest_again(
    client, stage
):
    """示例方案还在算时关副本、再开同一模板（项目 id 相同）：新的示例方案立刻能出（不回 change_plan_busy）；
    旧任务的线程晚到的发布不把已删掉的方案目录建回来。"""
    pid, worker, _ = stage
    release, entered = threading.Event(), threading.Event()
    real_snap = worker.preview_png_snapshot
    first = [True]

    def slow_snap(*a, **k):
        if first[0]:
            first[0] = False
            entered.set()
            assert release.wait(10)
        return real_snap(*a, **k)

    worker.preview_png_snapshot = slow_snap
    old = _suggest(client, pid)
    assert old.status_code == 202, old.get_json()
    old_id = old.get_json()["plan_id"]
    assert entered.wait(5)

    assert client.post("/api/onboarding-stage/close").get_json() == {"closed": 1}
    assert _stage_pid(_open(client)) == pid  # 固定路径 → 同一个项目 id
    new = _suggest(client, pid)
    assert new.status_code == 202, new.get_json()
    assert new.get_json()["plan_id"] != old_id

    release.set()
    assert _wait(client, pid, new.get_json()["plan_id"])["state"] == "ready"
    # 旧任务线程跑完（发布被作废标记挡下）：它的方案目录不出现，查询也查不到它
    end = time.time() + 5
    while time.time() < end and any(
        t.is_alive() for t in threading.enumerate() if "change" in t.name.lower()
    ):
        time.sleep(0.05)
    time.sleep(0.2)
    assert not cp.plan_dir(pid, old_id).exists()
    assert cp.task_of(pid, old_id) is None


def _copy_in_progress(data_dir: Path, owner: int | None, age: float = 0.0) -> Path:
    """另一个进程正在复制的临时目录：属主已写（或还没写）、项目只复制了一半。"""
    tmp = data_dir / "onboarding_stage" / ".line_band-0123abcd.tmp"
    (tmp / "kinetics").mkdir(parents=True)
    (tmp / "kinetics" / "kinetics.csv").write_text("t,x\n")
    if owner is not None:
        (tmp / st.OWNER_FILE).write_text(json.dumps({"pid": owner, "at": time.time()}))
    if age:
        old = time.time() - age
        os.utime(tmp, (old, old))
    return tmp


def test_prepare_copy_writes_the_owner_before_copying(client, data_dir, monkeypatch):
    seen: list[bool] = []
    real = st.shutil.copytree

    def spy(src, dst, *a, **k):
        seen.append((Path(dst).parent / st.OWNER_FILE).is_file())
        return real(src, dst, *a, **k)

    monkeypatch.setattr(st.shutil, "copytree", spy)
    assert _open(client).status_code == 200
    assert seen[0] is True  # 第一次（顶层）调用时属主已在；之后是 copytree 对子目录的递归


def test_a_copy_in_progress_by_another_live_process_is_left_alone(client, data_dir):
    tmp = _copy_in_progress(data_dir, os.getppid())
    resp = _open(client, "script")
    assert resp.status_code == 409 and resp.get_json()["code"] == "stage_busy"
    m._sweep_onboarding_stage()
    assert client.post("/api/onboarding-stage/close").status_code == 200
    assert (tmp / "kinetics" / "kinetics.csv").is_file()


def test_a_copy_in_progress_whose_owner_died_is_cleaned(client, data_dir):
    tmp = _copy_in_progress(data_dir, _dead_pid())
    assert _open(client, "script").status_code == 200
    assert not tmp.exists()


def test_an_ownerless_temp_dir_is_left_alone_only_while_young(client, data_dir):
    tmp = _copy_in_progress(data_dir, None)  # 别的进程刚建目录、还没写属主的那一瞬
    assert _open(client, "script").get_json()["code"] == "stage_busy"
    assert tmp.exists()
    old = time.time() - st.TMP_GRACE_S - 5  # 崩溃留下的无主临时目录
    os.utime(tmp, (old, old))
    assert _open(client, "script").status_code == 200
    assert not tmp.exists()


def test_suggest_also_returns_the_ids_of_the_examples(client, stage):
    pid, _, _ = stage
    resp = _suggest(client, pid)
    assert resp.status_code == 202
    body = resp.get_json()
    assert body["examples"] == [
        {"id": ex["id"], "label": ex["text"]["zh-CN"]["label"]} for ex in st.EXAMPLES
    ]
    out = _wait(client, pid, body["plan_id"])
    # 前端按方案的标题对回示例 id
    label = out["plan"]["todos"][0]["label"]
    assert label in {e["label"] for e in body["examples"]}
