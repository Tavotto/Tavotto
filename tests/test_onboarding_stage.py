"""新手引导舞台的示例副本（`engine/onboardingstage.py` + `/api/onboarding-stage/open|close`）。

判据的主语：

* 「只认五个模板名」量的是**请求里的名字** → 状态码与数据目录里有没有多出东西；
* 「副本永不成为默认项目、不进最近列表」量的是**后端进程的** `DEFAULT_PROJECT` 与配置里的最近列表（不是前端的显示）；
* 「中途被杀」量的是**数据目录里的副本目录与派生物**在下一次打开 / 启动清扫之后还在不在，以及属主还活着时不动；
* 「几个窗口各用各的副本」量的是**后端登记表与数据目录**：打开不关别人的、关只关点名的、到上限回收最久没动的、闲置太久的被清。
"""

from __future__ import annotations

import json
import os
import shutil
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


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    """数据目录按用例隔离；app 里 import 时算好的常量一并指过来（同 `tests/test_tutorial.py`）。

    Windows：pytest 的 tmp_path（`…\\Temp\\pytest-of-<用户>\\pytest-N\\<用例名>0\\`）本身就有一百多字符，副本里最深的图快照
    再加一百五十多字符就过了 260 字符上限（没开长路径的机器）——那是测试目录太深，不是产品的数据目录。这里换到
    %TEMP% 下一个短目录，长度与真实的 `%LOCALAPPDATA%\\Tavotto` 同一量级；路径超限本身由 `test_a_too_long_path_*` 用例覆盖。"""
    short = None
    if os.name == "nt":
        import tempfile

        # resolve：GitHub 的 Windows runner 上 %TEMP% 是 8.3 短名（C:\\Users\\RUNNER~1\\…），后端打开项目时按真实路径
        # 算项目 id，测试这边不先展开就对不上
        short = Path(tempfile.mkdtemp(prefix="tvs")).resolve()
        d = short / "data"
    else:
        d = tmp_path / "data"
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(d))
    monkeypatch.setattr(m, "AUTOSAVE_DIR", d / "layouts" / "_autosave")
    monkeypatch.setattr(m, "BAKED_DIR", d / "baked_overrides")
    yield d
    if short is not None:
        shutil.rmtree(short, ignore_errors=True)


@pytest.fixture(autouse=True)
def warm_ups(monkeypatch):
    """开副本时的后台热身（落环境决定 + 预热）默认只记下、不跑：真跑会体检解释器、起 worker。
    热身本身由下面「预热」那一节的用例按需同步调用 `m._stage_warm_up` 来量。"""
    calls: list[tuple] = []
    monkeypatch.setattr(
        m, "_start_stage_warm_up", lambda ctx, name, token: calls.append((ctx, name, token))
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


def _copy_dir(resp) -> Path:
    """这一份副本的项目目录（`<data>/onb/<短 id>/kinetics`）。"""
    return Path(resp.get_json()["project"]["figures_dir"])


def _close(client, *tokens):
    return client.post("/api/onboarding-stage/close", json={"copies": list(tokens)})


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
    assert not (data_dir / st.STAGE_DIRNAME).exists()
    assert m.PROJECTS == {}


@pytest.mark.parametrize("name", st.TEMPLATES)
def test_open_copies_the_template_to_its_own_slot_and_opens_it(client, data_dir, name):
    resp = _open(client, name)
    assert resp.status_code == 200, resp.get_json()
    body = resp.get_json()
    token = body["copy"]
    # 短 id 由后端生成：8 位十六进制
    assert isinstance(token, str) and len(token) == 8 and int(token, 16) >= 0
    copy = data_dir / st.STAGE_DIRNAME / token / "kinetics"
    assert (copy / "tavotto_registry.json").is_file()
    assert Path(body["project"]["figures_dir"]).resolve() == copy.resolve()
    assert body["project"]["id"] == m._project_id(copy)
    assert st.copy_path(name, token) == copy
    # 包内模板一个字节不改
    assert (st.resource_root() / name / "tavotto_registry.json").is_file()


def test_each_open_gets_its_own_copy_and_leaves_the_others_open(client, data_dir):
    """几个引导窗口 / 标签页各用各的副本：后开的不关掉先开的（同模板也是两份）。"""
    a = _open(client, "line_band")
    b = _open(client, "line_band")
    c = _open(client, "script")
    pids = {_stage_pid(r) for r in (a, b, c)}
    assert len(pids) == 3 and pids <= set(m.PROJECTS)
    assert len({r.get_json()["copy"] for r in (a, b, c)}) == 3
    assert len(list((data_dir / st.STAGE_DIRNAME).iterdir())) == 3


def test_copy_path_only_takes_a_backend_shaped_token():
    for bad in ["", "../x", "0123abcd/../../etc", "ABCDEF01", "0123abc", "0123abcde"]:
        with pytest.raises(ValueError):
            st.copy_path("line_band", bad)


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
    resp = _open(client)
    m.close_project(_stage_pid(resp))
    m.open_project(str(_copy_dir(resp)))
    assert m.DEFAULT_PROJECT is None
    assert engine_config.load().get("recent_projects", []) == []


# --------------------------------------------------------------------------- 关闭与派生物
def test_close_closes_the_copy_removes_it_and_purges_its_derived_data(client, data_dir):
    resp = _open(client)
    pid = _stage_pid(resp)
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

    out = _close(client, resp.get_json()["copy"])
    assert out.status_code == 200 and out.get_json() == {"closed": 1}
    assert pid not in m.PROJECTS
    assert list((data_dir / st.STAGE_DIRNAME).iterdir()) == []
    assert not (cp.root() / pid).exists()
    assert not backups.exists()
    assert not baked.exists()
    assert other.is_dir()


def test_close_only_closes_the_named_copy_and_is_idempotent(client, data_dir):
    a = _open(client, "line_band")
    b = _open(client, "script")
    assert _close(client, a.get_json()["copy"]).get_json() == {"closed": 1}
    assert _stage_pid(a) not in m.PROJECTS and _stage_pid(b) in m.PROJECTS
    assert _copy_dir(b).is_dir() and not _copy_dir(a).exists()
    # 再关一次同一份：已关，静默算成功
    assert _close(client, a.get_json()["copy"]).get_json() == {"closed": 0}


@pytest.mark.parametrize(
    "body",
    [
        None,
        b"",
        {"copies": ["../../etc", "0123abcd", 3, None]},
        {"copies": "line_band"},
        {"copy": "x"},
        [],
    ],
)
def test_close_with_unknown_or_malformed_copies_touches_nothing(client, data_dir, body):
    """请求里的字符串只用来查登记表：查不到的（含路径形状的）静默算成功，从不拼路径、不碰任何目录。"""
    resp = _open(client)
    if body is None or isinstance(body, bytes):
        out = client.post(
            "/api/onboarding-stage/close", data=body or b"", content_type="text/plain"
        )
    else:
        out = client.post("/api/onboarding-stage/close", json=body)
    assert out.status_code == 200 and out.get_json() == {"closed": 0}
    assert _stage_pid(resp) in m.PROJECTS and _copy_dir(resp).is_dir()


def test_beacon_with_a_json_blob_closes_the_named_copy(client):
    resp = _open(client)
    data = json.dumps({"copies": [resp.get_json()["copy"]]}).encode()
    out = client.post("/api/onboarding-stage/close", data=data, content_type="application/json")
    assert out.get_json() == {"closed": 1}


def test_close_leaves_the_user_project_alone(client, tmp_path):
    mine = _user_project(tmp_path)
    m.open_project(str(mine))
    resp = _open(client)
    _close(client, resp.get_json()["copy"])
    assert [c.path.resolve() for c in m.PROJECTS.values()] == [mine.resolve()]
    assert (mine / "fig.py").read_text(encoding="utf-8") == "print('mine')\n"


# --------------------------------------------------------------------------- 并发与中途被杀
def test_concurrent_opens_each_get_an_intact_copy_within_the_cap(client, data_dir):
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
    assert len(stage) == len(m._STAGE_COPIES) == m._STAGE_MAX_COPIES
    slots = [p for p in (data_dir / st.STAGE_DIRNAME).iterdir()]
    assert len(slots) == m._STAGE_MAX_COPIES and not any(p.name.startswith(".") for p in slots)
    assert all((p / "kinetics" / "tavotto_registry.json").is_file() for p in slots)


def test_over_the_cap_the_least_recently_used_copy_is_reclaimed(client, data_dir):
    opened = [_open(client, "line_band") for _ in range(m._STAGE_MAX_COPIES)]
    # 第二份最近有过请求（不是最久没动的那份）
    client.get(f"/api/project?pj={_stage_pid(opened[0])}")
    fifth = _open(client, "script")
    assert fifth.status_code == 200
    assert len(m._STAGE_COPIES) == m._STAGE_MAX_COPIES
    gone = opened[1]
    assert _stage_pid(gone) not in m.PROJECTS and not _copy_dir(gone).exists()
    assert _stage_pid(opened[0]) in m.PROJECTS
    # 被回收的那一页之后的请求：409 no_project（前端据此立即静默退回离线）
    out = client.post(f"/api/engine/render?pj={_stage_pid(gone)}", json={"id": "x"})
    assert out.status_code == 409 and out.get_json()["code"] == "no_project"


def test_a_copy_idle_for_too_long_is_cleaned_on_the_next_open(client, data_dir, monkeypatch):
    first = _open(client, "line_band")
    token = first.get_json()["copy"]
    m._STAGE_COPIES[token]["used"] -= m._STAGE_IDLE_S + 1
    _open(client, "script")
    assert token not in m._STAGE_COPIES
    assert _stage_pid(first) not in m.PROJECTS and not _copy_dir(first).exists()


def _leftover(
    data_dir: Path, name: str, pid: int, at: float | None = None, *, legacy: bool = False
) -> Path:
    """别的进程留下的一份副本：现行布局 `onb/<短 id>/`；`legacy=True` 时是第 5 层之前的 `onboarding_stage/<模板>-<短 id>/`。"""
    slot = (
        data_dir / st.LEGACY_STAGE_DIRNAME / f"{name}-0123abcd"
        if legacy
        else data_dir / st.STAGE_DIRNAME / "0123abcd"
    )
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
    assert list((data_dir / st.STAGE_DIRNAME).iterdir()) == []
    assert m.PROJECTS == {}


def test_a_too_long_data_dir_is_refused_before_copying_and_logged(tmp_path, monkeypatch, caplog):
    """数据目录故意很深（Windows 没开长路径时一条路径最多 259 字符）：开副本前按真实的副本根目录量最深那条，超了回
    `stage_path_too_long`，什么都不建（不留半截目录、不打开项目），日志写明长度。前端对任何非 200 都静默退回离线快照。"""
    deep = tmp_path.joinpath(*(["d" * 30] * 4), "data")  # 比 tmp_path 再深 125 字符
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(deep))
    monkeypatch.setattr(m, "AUTOSAVE_DIR", deep / "layouts" / "_autosave")
    monkeypatch.setattr(m, "BAKED_DIR", deep / "baked_overrides")
    # 本机若不是「Windows 且没开长路径」，按那种机器的上限量；上限取成「这个数据目录下必超、短目录下不超」
    limit = len(str(deep)) + 100
    monkeypatch.setattr(st, "_path_limit", lambda: limit)
    m.app.config["TESTING"] = True
    m.reset_projects()
    copied: list[str] = []
    monkeypatch.setattr(st.shutil, "copytree", lambda *a, **k: copied.append("x"))
    try:
        with caplog.at_level("WARNING"):
            resp = _open(m.app.test_client())
    finally:
        projects_after, copies_after = dict(m.PROJECTS), dict(m._STAGE_COPIES)
        m.reset_projects()
    assert resp.status_code == 500 and resp.get_json() == {
        "code": "stage_path_too_long",
        "error": "stage_path_too_long",
    }
    assert copied == []
    root = deep / st.STAGE_DIRNAME
    assert not root.exists() or list(root.iterdir()) == []
    assert projects_after == {} and copies_after == {}
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "stage_path_too_long" in logged and f"> {limit}" in logged


def test_the_temp_dir_is_at_most_one_char_longer_than_the_final_copy_dir():
    """临时目录名 `.<随机>` 只比最终的 `<短 id>` 多一个点；新旧两种临时名都认（旧数据目录里崩溃留下的照样清）。"""
    assert len(".0123abcd") == len("0123abcd") + 1
    assert st._TMP_NAME.match(".0123abcd") and st._TMP_NAME.match(".line_band-0123abcd.tmp")
    assert not st._TMP_NAME.match("0123abcd") and not st._TMP_NAME.match(".0123abcd.json")


def test_the_path_limit_only_applies_on_windows_without_long_paths(monkeypatch):
    if os.name != "nt":
        assert st._path_limit() is None


def test_leftovers_under_the_legacy_root_name_are_still_swept(client, data_dir):
    """第 5 层之前的副本根目录 `onboarding_stage/<模板>-<短 id>/`：属主已死的残留，启动清扫照样删；新副本不往旧名里建。"""
    slot = _leftover(data_dir, "line_band", _dead_pid(), legacy=True)
    assert st.copy_paths_on_disk() == [slot / "kinetics"]
    assert st.is_stage_path(slot / "kinetics")
    m._sweep_onboarding_stage()
    assert not slot.exists()
    assert _open(client).status_code == 200
    legacy = data_dir / st.LEGACY_STAGE_DIRNAME
    assert not legacy.exists() or list(legacy.iterdir()) == []


def test_a_failed_copy_logs_the_real_cause_but_does_not_return_it(
    client, data_dir, monkeypatch, caplog
):
    """复制失败的真正原因（异常类型、Windows 错误码、最长目标路径长度）进服务端日志；回包只有 code。"""

    def boom(src, dst, *a, **k):
        raise FileNotFoundError(2, "simulated", str(dst))

    monkeypatch.setattr(st.shutil, "copytree", boom)
    with caplog.at_level("WARNING"):
        resp = _open(client)
    assert resp.status_code == 500 and resp.get_json() == {
        "code": "stage_copy_failed",
        "error": "stage_copy_failed",
    }
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "stage_copy_failed" in logged and "FileNotFoundError" in logged
    assert "winerror=" in logged and "longest_target=" in logged


# --------------------------------------------------------------------------- 逃生口
def test_escape_hatch_makes_open_unavailable_but_close_still_works(client, data_dir, monkeypatch):
    assert _open(client).status_code == 200  # 逃生口打开之前就有的一份副本
    monkeypatch.setenv(st.DISABLE_ENV, "1")

    resp = _open(client, "script")
    assert resp.status_code == 503 and resp.get_json()["code"] == "stage_disabled"
    # 不可用的请求什么都没动：原来那份副本还在、没有新建
    assert [p.name for p in (data_dir / st.STAGE_DIRNAME).iterdir()] == list(m._STAGE_COPIES)

    resp = _close(client, *list(m._STAGE_COPIES))
    assert resp.status_code == 200 and resp.get_json() == {"closed": 1}
    assert list((data_dir / st.STAGE_DIRNAME).iterdir()) == []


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
    copy = _copy_dir(resp)
    before = _config_without(copy)
    [(ctx, name, token)] = warm_ups
    assert name == "script" and Path(ctx.path) == copy
    m._stage_warm_up(ctx, name, token)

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
    resp = _open(client)
    assert resp.status_code == 200
    before = engine_config.load()
    [(ctx, name, token)] = warm_ups
    m._stage_warm_up(ctx, name, token)
    assert engine_projectenv.remembered_record(_copy_dir(resp)) is None
    assert engine_config.load() == before


def test_warm_up_failures_never_reach_open(client, monkeypatch):
    def boom(ctx, name, token):
        raise RuntimeError("warm-up exploded")

    monkeypatch.setattr(m, "_start_stage_warm_up", boom)
    assert _open(client).status_code == 200


def test_a_failing_prewarm_is_swallowed(client, warm_ups, warm_env, monkeypatch):
    def boom(ctx, rel_id):
        raise RuntimeError("prewarm exploded")

    monkeypatch.setattr(m, "_prewarm_figure", boom)
    assert _open(client).status_code == 200
    [(ctx, name, token)] = warm_ups
    m._stage_warm_up(ctx, name, token)  # 不抛


def test_escape_hatch_never_warms_up(client, warm_ups, warm_env, monkeypatch):
    resp = _open(client)
    assert resp.status_code == 200
    [(ctx, name, token)] = warm_ups
    monkeypatch.setenv(st.DISABLE_ENV, "1")
    assert _open(client, "script").status_code == 503
    assert len(warm_ups) == 1  # 不可用的 open 不起热身
    m._stage_warm_up(ctx, name, token)  # 逃生口在热身开始前打开：什么都不做
    assert warm_env == []
    assert engine_projectenv.remembered_record(_copy_dir(resp)) is None


def test_a_warm_up_that_outlives_its_copy_does_nothing(client, warm_ups, warm_env):
    resp = _open(client)
    assert resp.status_code == 200
    [(ctx, name, token)] = warm_ups
    assert _close(client, token).status_code == 200
    m._stage_warm_up(ctx, name, token)  # 副本已关：不在登记表里了
    assert warm_env == []
    assert str(_copy_dir(resp)) not in engine_config.load()["projects"]


def test_closing_one_copy_does_not_stop_another_copys_warm_up(client, warm_ups, warm_env):
    a = _open(client, "line_band")
    b = _open(client, "script")
    (_, _, ta), (ctx_b, name_b, tb) = warm_ups
    assert _close(client, ta).get_json() == {"closed": 1}
    m._stage_warm_up(ctx_b, name_b, tb)
    assert warm_env == [(str(_copy_dir(b)), st.PREWARM_FIGURE["script"])]
    assert _stage_pid(a) not in m.PROJECTS


def test_close_drops_the_copys_settings_and_lets_the_next_copy_prewarm_again(
    client, warm_ups, warm_env
):
    resp = _open(client)
    assert resp.status_code == 200
    copy = _copy_dir(resp)
    [(ctx, name, token)] = warm_ups
    m._stage_warm_up(ctx, name, token)
    assert str(Path(copy)) in engine_config.load()["projects"]
    engine_prewarm.PREWARM._attempted.add((str(copy), st.PREWARM_FIGURE["line_band"]))

    assert _close(client, token).status_code == 200
    assert str(Path(copy)) not in engine_config.load()["projects"]
    assert engine_projectenv.remembered_record(copy) is None
    assert engine_prewarm.PREWARM._attempted == set()


def test_close_while_the_copy_is_prewarming_still_collects_its_worker(
    client, warm_ups, monkeypatch
):
    """预热正在取会话时关副本：等它收尾；等不到就在它结束之后再收这个路径的 worker（不留孤儿进程）。"""
    resp = _open(client)
    assert resp.status_code == 200
    copy = str(_copy_dir(resp))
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

    assert _close(client, resp.get_json()["copy"]).get_json() == {"closed": 1}
    release.set()
    for _ in range(100):
        if shut.count(copy) >= 2:  # close_project 收一次 + 预热结束后收尾线程再收一次
            break
        time.sleep(0.05)
    assert shut.count(copy) >= 2
    assert engine_prewarm.PREWARM.in_flight() is None


def test_startup_sweep_drops_settings_a_killed_process_left_for_its_copy(client, tmp_path):
    copy = st.copy_path("script", "0123abcd")
    copy.mkdir(parents=True)
    engine_config.set_project_settings(str(copy), {"python_env": {"automatic": False}})
    mine = _user_project(tmp_path)
    engine_config.set_project_settings(str(mine), {"python_env": {"automatic": True}})
    m._sweep_onboarding_stage()
    projects = engine_config.load()["projects"]
    assert str(Path(copy)) not in projects
    assert projects[str(Path(mine))] == {"python_env": {"automatic": True}}


def _copy_in_progress(data_dir: Path, owner: int | None, age: float = 0.0) -> Path:
    """另一个进程正在复制的临时目录：属主已写（或还没写）、项目只复制了一半。"""
    tmp = data_dir / st.STAGE_DIRNAME / ".0123abcd"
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
