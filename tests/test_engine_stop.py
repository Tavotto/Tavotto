"""`POST /api/engine/stop`：画布角标「停止」的后端半边。

与 `/api/engine/invalidate` 同一原语（`pool.invalidate`）、同一条目标解析，但 `force=True`：当场硬杀工作进程；
并作废此前发起、还在准备阶段的渲染请求（取到会话后 409 `render_stopped`，不起跑脚本）。
"""

import time

import pymupdf
import pytest

from tavotto import app as m
from tavotto.engine import (
    enginesession as engine_enginesession,
    execspec,
    project_watch as engine_watch,
    runtimeasset as engine_runtimeasset,
)


@pytest.fixture
def client(monkeypatch):
    m.app.config["TESTING"] = True
    m.reset_projects()
    m._STOP_MARKS.clear()
    yield m.app.test_client()
    m.reset_projects()
    engine_watch.stop()
    m._STOP_MARKS.clear()


def _open(client, tmp_path):
    figs = tmp_path / "stopfigs"
    figs.mkdir()
    doc = pymupdf.open()
    doc.new_page(width=100, height=50)
    doc.save(figs / "p1.pdf")
    doc.close()
    (figs / "x.py").write_text("while True: print()\n", encoding="utf-8")
    client.post("/api/projects/open", json={"path": str(figs)})
    return figs


def _registered(monkeypatch):
    monkeypatch.setattr(
        m.engine_registry.Registry,
        "for_stem",
        lambda self, s: {"script": "x.py", "entry": "main", "cost": "light"},
    )


class _FakeSession:
    """池里的假会话：只记「被硬杀过」。`force_kill()` 与真会话一样绕过请求锁、立即生效。"""

    def __init__(self):
        self.killed = False
        self.graceful = False

    def force_kill(self):
        self.killed = True

    def shutdown(self):
        self.graceful = True


def _seed(figs, script, runs):
    seeded = {}
    with m.engine_pool._lock:
        for name in runs:
            run = None if name is None else execspec.RunSelection(name, ("--k", name))
            key = m.engine_pool._worker_key(str(figs), script, None, run)
            seeded[name] = (key, _FakeSession())
            m.engine_pool._workers[key] = seeded[name][1]
    return seeded


def _seed_artifact(figs, script, run=None):
    """带「所选产物身份」段的池键：来源图 / 已采用图幅那类面板渲染时用的就是它。"""
    from tavotto.engine import figcapture

    src = {
        "render_policy": figcapture.SELECTED_ARTIFACT_POLICY,
        "source_id": "p1.pdf",
        "kind": "pdf",
        "bytes_sha256": "a" * 64,
        "size_bytes": 10,
    }
    key = m.engine_pool._worker_key(str(figs), script, src, run)
    sess = _FakeSession()
    with m.engine_pool._lock:
        m.engine_pool._workers[key] = sess
    return key, sess


def _drop(seeded):
    with m.engine_pool._lock:
        for key, _ in seeded.values():
            m.engine_pool._workers.pop(key, None)


def test_stop_hard_kills_only_this_configurations_session(client, tmp_path, monkeypatch):
    figs = _open(client, tmp_path)
    _registered(monkeypatch)
    seeded = _seed(figs, "x.py", [None, "rc_a"])
    monkeypatch.setattr(m.engine_pool, "get", lambda *a, **k: pytest.fail("停止不该起 worker"))
    try:
        res = client.post("/api/engine/stop", json={"id": "p1.pdf"})
        assert res.status_code == 200 and res.get_json() == {"stopped": True}
        # 当场、同步：不等优雅关停（死循环占着请求锁时它永远走不到 kill）
        assert seeded[None][1].killed and not seeded[None][1].graceful
        assert seeded[None][0] not in m.engine_pool._workers
        # 同脚本别的参数配置的热会话不动
        assert not seeded["rc_a"][1].killed and seeded["rc_a"][0] in m.engine_pool._workers
    finally:
        _drop(seeded)


def test_stop_is_idempotent_without_a_session(client, tmp_path, monkeypatch):
    """「停止」与「跑完」赛跑：没有会话可杀不是错误，仍 200。"""
    _open(client, tmp_path)
    _registered(monkeypatch)
    assert client.post("/api/engine/stop", json={"id": "p1.pdf"}).get_json() == {"stopped": True}
    assert client.post("/api/engine/stop", json={"id": "p1.pdf"}).get_json() == {"stopped": True}


def test_stop_leaves_script_and_original_untouched(client, tmp_path, monkeypatch):
    figs = _open(client, tmp_path)
    _registered(monkeypatch)
    before = (figs / "x.py").read_bytes(), (figs / "p1.pdf").read_bytes()
    client.post("/api/engine/stop", json={"id": "p1.pdf"})
    assert ((figs / "x.py").read_bytes(), (figs / "p1.pdf").read_bytes()) == before


def test_unregistered_or_missing_panel_is_404_and_kills_nothing(client, tmp_path, monkeypatch):
    figs = _open(client, tmp_path)
    monkeypatch.setattr(m.engine_registry.Registry, "for_stem", lambda self, s: None)
    seeded = _seed(figs, "x.py", [None])
    try:
        assert client.post("/api/engine/stop", json={"id": "p1.pdf"}).status_code == 404
        assert client.post("/api/engine/stop", json={"id": "nope.pdf"}).status_code == 404
        assert not seeded[None][1].killed
    finally:
        _drop(seeded)


def test_missing_id_is_400(client, tmp_path):
    _open(client, tmp_path)
    assert client.post("/api/engine/stop", json={}).status_code == 400


def test_native_session_is_not_killed(client, tmp_path, monkeypatch):
    """native 会话是用户自己终端里的进程（ADR 0021）：不杀，如实说。"""
    figs = _open(client, tmp_path)
    monkeypatch.setattr(engine_runtimeasset, "is_runtime_id", lambda rel_id: True)
    monkeypatch.setattr(
        engine_runtimeasset,
        "resolve",
        lambda rel_id, reg: {"script": "x.py", "entry": "main", "stem": "fig"},
    )
    monkeypatch.setattr(
        engine_enginesession,
        "profile_of",
        lambda root, asset_id, **kw: engine_enginesession.PROFILE_NATIVE,
    )
    seeded = _seed(figs, "x.py", [None])
    try:
        res = client.post("/api/engine/stop", json={"id": "runtime:whatever"})
        assert res.get_json() == {"stopped": False, "reason": "native_session"}
        assert not seeded[None][1].killed
    finally:
        _drop(seeded)


def test_unconfirmed_close_is_reported_not_raised(client, tmp_path, monkeypatch):
    _open(client, tmp_path)
    _registered(monkeypatch)

    def refuse(*a, **kw):
        raise m.engine_pool.WorkerError("无法确认旧渲染会话已关闭，请重试", code="session_dead")

    monkeypatch.setattr(m.engine_pool, "invalidate", refuse)
    res = client.post("/api/engine/stop", json={"id": "p1.pdf"})
    assert res.status_code == 200
    assert res.get_json() == {"stopped": False, "reason": "session_dead"}


def test_render_started_before_stop_is_refused_after_acquiring_its_session(
    client, tmp_path, monkeypatch
):
    """停止落在「准备阶段」（取会话期间，池里还没有会话可杀）：这次请求取到会话后认账，不起跑脚本。"""
    _open(client, tmp_path)
    _registered(monkeypatch)
    ran: list[str] = []

    class _Worker:
        script_name = "x.py"
        built = False
        rev = 0

        def override(self, *a, **kw):
            ran.append("override")
            return {"manifest": {"elements": []}}

    def acquiring(rel_id, **kw):
        time.sleep(0.01)  # 取会话要花时间；用户就在这段时间里点了「停止」
        m._note_build_stopped(m.current_ctx().id, "x.py")
        return _Worker(), "p1"

    monkeypatch.setattr(m, "_engine_worker", acquiring)
    res = client.post(
        "/api/engine/render", json={"id": "p1.pdf", "patches": [], "inline_svg": True}
    )
    assert res.status_code == 409
    assert res.get_json()["code"] == "render_stopped"
    assert ran == []


def test_render_started_after_stop_is_not_refused(client, tmp_path, monkeypatch):
    """「重新运行」是停止之后才发起的新请求：不被旧的停止标记误伤。"""
    _open(client, tmp_path)
    _registered(monkeypatch)
    m._note_build_stopped(m.current_ctx().id, "x.py")
    time.sleep(0.01)
    ran: list[str] = []

    class _Worker:
        script_name = "x.py"
        built = False
        rev = 1
        figures_dir = None

        def override(self, *a, **kw):
            ran.append("override")
            return {"manifest": {"elements": []}, "svg": "<svg/>"}

        def alive(self):
            return True

    monkeypatch.setattr(m, "_engine_worker", lambda rel_id, **kw: (_Worker(), "p1"))
    monkeypatch.setattr(
        m, "_engine_attempt", lambda rel_id, w, stem, action, **kw: (w, stem, action(w, stem))
    )
    res = client.post("/api/engine/render", json={"id": "p1.pdf", "patches": []})
    assert res.get_json().get("code") != "render_stopped"
    assert ran == ["override"]


# ---- 真工作进程：脚本死循环，点「停止」后 2 秒内进程退出 ------------------------------------------------
try:
    _WORKER_PY = m.engine_pool.find_worker_python()
except m.engine_pool.WorkerError:
    _WORKER_PY = None


@pytest.mark.skipif(
    _WORKER_PY is None, reason="找不到装有 matplotlib 的解释器（TAVOTTO_WORKER_PYTHON）"
)
def test_stop_ends_a_real_busy_loop_worker_within_two_seconds(client, tmp_path, monkeypatch):
    """验收：脚本 `while True: print()`，渲染卡在 build 里；POST /api/engine/stop 之后工作进程 2 秒内退出，
    卡着的那次渲染请求随之返回（不是等超时），之后「重新运行」不被旧的停止标记误伤。"""
    import threading

    figs = _open(client, tmp_path)
    (figs / "x.py").write_text(
        "import matplotlib\nmatplotlib.use('Agg')\nwhile True:\n    print()\n", encoding="utf-8"
    )
    _registered(monkeypatch)

    box: dict = {}

    def render():
        box["res"] = client.post(
            "/api/engine/render", json={"id": "p1.pdf", "patches": [], "inline_svg": True}
        )

    t = threading.Thread(target=render, daemon=True)
    t.start()
    proc = None
    deadline = time.monotonic() + 60
    try:
        while time.monotonic() < deadline and proc is None:
            with m.engine_pool._lock:
                for key, w in m.engine_pool._workers.items():
                    if key[1] == "x.py" and getattr(w, "proc", None) is not None:
                        proc = w.proc
            time.sleep(0.05)
        assert proc is not None, "渲染没有起出工作进程"
        time.sleep(0.5)  # 让脚本真的进入死循环
        assert proc.poll() is None and t.is_alive()

        t0 = time.monotonic()
        res = client.post("/api/engine/stop", json={"id": "p1.pdf"})
        assert res.get_json() == {"stopped": True}
        while proc.poll() is None and time.monotonic() - t0 < 2.0:
            time.sleep(0.02)
        assert proc.poll() is not None, "停止后 2 秒内工作进程没有退出"
        t.join(timeout=10)
        assert not t.is_alive(), "停止之后渲染请求仍卡着"
        assert box["res"].status_code >= 400
    finally:
        if proc is not None and proc.poll() is None:
            proc.kill()
        m.engine_pool.shutdown_all(str(figs), wait=True)


def test_stop_also_kills_the_artifact_source_session_of_the_same_run(client, tmp_path, monkeypatch):
    """Codex #2827 P2-1：来源图 / 已采用图幅的面板渲染带 `artifact_source`，池键多一段产物身份；
    停止必须连它一起杀，否则界面说「已停止」、脚本还在跑。别的运行配置的同类会话不动。"""
    figs = _open(client, tmp_path)
    _registered(monkeypatch)
    key, sess = _seed_artifact(figs, "x.py")
    other_key, other = _seed_artifact(figs, "x.py", execspec.RunSelection("rc_a", ("--k", "rc_a")))
    try:
        assert client.post("/api/engine/stop", json={"id": "p1.pdf"}).get_json() == {
            "stopped": True
        }
        assert sess.killed and key not in m.engine_pool._workers
        assert not other.killed and other_key in m.engine_pool._workers
    finally:
        with m.engine_pool._lock:
            m.engine_pool._workers.pop(key, None)
            m.engine_pool._workers.pop(other_key, None)


def test_stop_mark_is_per_run_configuration(client, tmp_path, monkeypatch):
    """Codex #2827 P2-3：停 A 配置不能让同脚本 B 配置准备阶段的渲染拿到 409。"""
    _open(client, tmp_path)
    pj = m.current_ctx().id
    run_a = execspec.RunSelection("rc_a", ("--k", "a"))
    run_b = execspec.RunSelection("rc_b", ("--k", "b"))
    started = time.monotonic() - 1
    m._note_build_stopped(pj, "x.py", run_a)
    assert m._stopped_since(pj, "x.py", run_a, started)
    assert not m._stopped_since(pj, "x.py", run_b, started)
    assert not m._stopped_since(pj, "x.py", None, started)
    m._note_build_stopped(pj, "x.py", None)
    assert m._stopped_since(pj, "x.py", None, started)


@pytest.mark.parametrize("same_run, refused", [(True, True), (False, False)])
def test_render_refusal_follows_the_stopped_run_configuration(
    client, tmp_path, monkeypatch, same_run, refused
):
    """渲染端点端到端：停了 A 配置，只有取到 A 配置会话的在途渲染被拒；B 配置的照常。"""
    _open(client, tmp_path)
    _registered(monkeypatch)
    run_a = execspec.RunSelection("rc_a", ("--k", "a"))
    run_b = execspec.RunSelection("rc_b", ("--k", "b"))
    ran: list[str] = []

    class _Worker:
        script_name = "x.py"
        built = False
        rev = 1
        figures_dir = None
        run = run_a if same_run else run_b

        def override(self, *a, **kw):
            ran.append("override")
            return {"manifest": {"elements": []}, "svg": "<svg/>"}

        def alive(self):
            return True

    def acquiring(rel_id, **kw):
        time.sleep(0.01)
        m._note_build_stopped(m.current_ctx().id, "x.py", run_a)
        return _Worker(), "p1"

    monkeypatch.setattr(m, "_engine_worker", acquiring)
    monkeypatch.setattr(
        m, "_engine_attempt", lambda rel_id, w, stem, action, **kw: (w, stem, action(w, stem))
    )
    res = client.post("/api/engine/render", json={"id": "p1.pdf", "patches": []})
    assert (res.get_json().get("code") == "render_stopped") is refused
    assert ran == ([] if refused else ["override"])
