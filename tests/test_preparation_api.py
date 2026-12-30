"""异步准备接口（统一实施包 U01，ADR 0053）的状态机与项目绑定——**假 pool**。

这里不起任何 worker：`pool.build` / `pool.peek` / `pool.force_cancel` 全部换成可控的
替身，验的是 `engine/preparation.py` 与三个端点自己的行为——四种可报告的状态
（现有 runtime 正在运行 / 错误 / 取消 / 静态源可用）、取消的接受时刻与边界
（D11 / FO-009）、两个项目的同名脚本互不可见（FO-008）、会话认证不被绕过
（`test_browser_auth.py` 从 url_map 枚举，自动覆盖这三条路由）。
真 worker 穿过这条接口的用例在 `test_foundation_harness.py`。
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path

import pymupdf
import pytest

from tavotto import app as m
from tavotto.engine import execspec, pool as engine_pool, preparation, userenvs

SCRIPT = "import matplotlib.pyplot as plt\nfig, ax = plt.subplots()\nax.plot([1, 2])\nfig.savefig('fig.pdf')\n"
REGISTRY = '{"version": 1, "scripts": {"fig.py": {"entry": "__main__", "cost": "light", "notes": "", "stems": ["fig"]}}}'


def _project(tmp_path: Path, name: str) -> Path:
    root = tmp_path / name
    root.mkdir()
    (root / "fig.py").write_text(SCRIPT, encoding="utf-8")
    (root / "tavotto_registry.json").write_text(REGISTRY, encoding="utf-8")
    doc = pymupdf.open()
    doc.new_page(width=200, height=100)
    doc.save(root / "fig.pdf")
    doc.close()
    doc = pymupdf.open()
    doc.new_page(width=200, height=100)
    doc.save(root / "static_only.pdf")  # 注册表里没有它的脚本：纯静态素材
    doc.close()
    return root


class _FakeWorker:
    def __init__(self, root: Path, generation: int = 1, built: bool = True):
        self.spec = execspec.safe_spec(
            "fig.py", str(root), "__main__", interpreter="/envs/fake/bin/python", sandbox="/box"
        )
        self.generation = generation
        self.built = built
        self.script_sha1 = "deadbeef"
        self.python_source = "system"
        self.python = "/envs/fake/bin/python"
        #: 控制面自己起的那个子进程（回执核自报的 pid 用，ADR 0070）
        self.child_pid = FAKE_PID


#: 替身 worker 的 pid：build 响应里自报的必须是它，否则回执拒收（ADR 0070）
FAKE_PID = 4242


def _build_resp(prefix="/envs/fake"):
    return {
        "stems": {"fig": {"size_mm": [50, 25], "source": "savefig"}},
        "descriptors": [{"stem": "fig", "script": "fig.py"}],
        "runtime": {
            "runtime_report_version": 1,
            "report_origin": "build",
            "pid": FAKE_PID,
            "python_version": "3.13.0",
            "python_implementation": "CPython",
            "executable": f"{prefix}/bin/python",
            "prefix": prefix,
            "base_prefix": "/opt/py",
            "platform": "darwin",
            "machine": "arm64",
            "cwd": "/box",
            "argv0": "fig.py",
            "packages": {"matplotlib": "3.10.8"},
        },
    }


@pytest.fixture
def fake_pool(monkeypatch):
    """可控的 pool 替身：`build` 阻塞在一个事件上，`peek` / `force_cancel` 记账。"""
    box = {
        "peek": None,
        "build_calls": 0,
        "force_cancel": [],
        "gate": threading.Event(),
        "build_entered": threading.Event(),
        "error": None,
        "worker_factory": None,
    }
    box["gate"].set()  # 默认不阻塞

    def build_owned(script, root, entry, **kw):
        """替身按 pool 的合同回 `(worker, resp, created)`：所有权由这里**原子**给出，
        默认「第一次调用创建、之后复用」——与真 pool 的 `get()` 同形。

        `announce`（T09）：像真 pool 一样在执行之前把 `(worker, created)` 报给 `on_acquired`；被
        `force_cancel(expected_worker=…)` 关掉时，卡在 build 里的这一次以 WorkerError 回来（真 worker 被杀即如此）。"""
        box["build_calls"] += 1
        ordinal = box["build_calls"]  # 进门那一刻的序号：所有权在「建会话那一下」就定了
        factory = box["worker_factory"] or (lambda: _FakeWorker(Path(root)))
        created = ordinal == 1 if box["created"] is None else box["created"]
        worker = factory()
        if box["announce"] and kw.get("on_acquired") is not None:
            kw["on_acquired"](worker, created)
        box["build_entered"].set()
        box["gate"].wait(timeout=30)
        if box["killed"].is_set():
            raise engine_pool.WorkerError("worker 被关掉", code="worker_crashed")
        if box["error"] is not None:
            raise box["error"]
        make_resp = box["build_resp"] or _build_resp
        return worker, make_resp(), created

    def force_cancel(script, root, **kw):
        box["force_cancel"].append((script, root))
        if kw.get("expected_worker") is not None:
            box["killed"].set()
            box["gate"].set()  # 被杀的 build 当场返回
        return True  # 真 pool：池里找到并关掉了（回 False = 已离池，调用方自己硬杀）

    box["created"] = None
    box["build_resp"] = None
    box["announce"] = False
    box["killed"] = threading.Event()
    monkeypatch.setattr(engine_pool, "build_owned", build_owned)
    monkeypatch.setattr(engine_pool, "same_python", lambda a, b: True)
    monkeypatch.setattr(
        engine_pool,
        "resolve_worker_python",
        lambda root=None, **kw: ("/envs/fake/bin/python", "system"),
    )
    monkeypatch.setattr(engine_pool, "peek", lambda script, root: box["peek"])
    monkeypatch.setattr(engine_pool, "force_cancel", force_cancel)
    monkeypatch.setattr(engine_pool, "control_plane_of", lambda w: "python_pool")
    # 环境检测会顺手问一次登录 shell（上限 8 s）。这里考的是准备接口，不起这台机器上真的 shell：
    # 它一卡住，`_wait` 的 10 s 就只剩不到 2 s（2026-12-30 合入后检查偶发红）
    monkeypatch.setattr(userenvs, "_ask_login_shell", lambda shell: [])
    return box


@pytest.fixture
def client(tmp_path, monkeypatch):
    m.app.config["TESTING"] = True
    m.reset_projects()
    monkeypatch.setattr(m, "BAKED_DIR", tmp_path / "_baked")
    monkeypatch.setattr(m, "BAKED_PATH", tmp_path / "_legacy_baked.json")
    monkeypatch.setattr(m, "CACHE_DIR", tmp_path / "_cache")
    preparation.SERVICE.reset_for_tests()
    yield m.app.test_client()
    m.reset_projects()
    preparation.SERVICE.reset_for_tests()


def _wait(client, plan_id: str, pj: str | None = None, timeout: float = 10.0) -> dict:
    deadline = time.time() + timeout
    while True:
        args = {"pj": pj} if pj else {}
        body = client.get(f"/api/engine/preparation/{plan_id}", query_string=args).get_json()
        if body["result"]["status"] in preparation.TERMINAL:
            return body
        assert time.time() < deadline, body
        time.sleep(0.02)


def _open(client, root: Path) -> str:
    resp = client.post("/api/projects/open", json={"path": str(root)})
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()["id"]


# ---------------------------------------------------------------- 四种状态


def test_static_only_asset_reports_static_source_and_runs_nothing(client, tmp_path, fake_pool):
    root = _project(tmp_path, "p")
    _open(client, root)
    resp = client.post("/api/engine/preparation", json={"id": "static_only.pdf"})
    assert resp.status_code == 202, resp.get_json()
    body = resp.get_json()
    assert body["result"]["status"] == preparation.STATUS_STATIC
    assert body["plan"]["script"] is None and body["plan"]["launch_context"] is None
    static = body["plan"]["static_source"]
    assert static["origin"] == "static" and static["kind"] == "pdf"
    assert static["size_bytes"] == (root / "static_only.pdf").stat().st_size
    assert fake_pool["build_calls"] == 0  # 一个子进程都不起（FO-010）


def test_a_script_asset_runs_to_ready_with_a_complete_receipt(client, tmp_path, fake_pool):
    root = _project(tmp_path, "p")
    _open(client, root)
    resp = client.post("/api/engine/preparation", json={"id": "fig.pdf"})
    assert resp.status_code == 202
    plan = resp.get_json()["plan"]
    assert plan["launch_context"]["cwd_origin"] == "sandbox"
    assert plan["static_source"]["source_id"] == "fig.pdf"
    assert plan["python_requirement"] == {"declared": False}
    body = _wait(client, plan["plan_id"])
    result = body["result"]
    assert result["status"] == preparation.STATUS_READY
    assert result["existing_runtime"] is None and result["created_runtime"] is True
    receipt = result["receipt"]
    assert receipt["completeness"] == "complete"
    assert receipt["generation"] == 1
    assert receipt["source_revision"] == "deadbeef"
    assert receipt["runtime"]["packages"] == {"matplotlib": "3.10.8"}
    # 默认投影不带机器路径
    assert "prefix" not in receipt["runtime"] and "executable" not in receipt["runtime"]
    assert fake_pool["build_calls"] == 1


def test_an_existing_built_runtime_is_reported_and_not_rebuilt(client, tmp_path, fake_pool):
    """已经 build 过的会话：回执从它记下的 build 响应装配，**runner 一次都不调**
    （Codex #451 P1：二开不许再碰用户脚本，哪怕 worker 侧本来就是幂等的）。"""
    root = _project(tmp_path, "p")
    _open(client, root)
    existing = _FakeWorker(root, generation=3, built=True)
    existing.last_build_descriptors = [{"stem": "fig", "script": "fig.py"}]
    existing.last_build_runtime = _build_resp()["runtime"]
    fake_pool["peek"] = existing
    resp = client.post("/api/engine/preparation", json={"id": "fig.pdf"})
    body = _wait(client, resp.get_json()["plan"]["plan_id"])
    assert body["result"]["status"] == preparation.STATUS_READY
    assert body["result"]["existing_runtime"] == {
        "generation": 3,
        "built": True,
        "control_plane": "python_pool",
    }
    assert body["result"]["created_runtime"] is False
    assert body["result"]["receipt"]["generation"] == 3
    assert body["result"]["receipt"]["completeness"] == "complete"
    assert fake_pool["build_calls"] == 0


def test_an_existing_built_session_on_another_interpreter_is_not_reused(
    client, tmp_path, fake_pool, monkeypatch
):
    """池里那条会话是旧解释器起的（用户刚换了环境）：它不是「现有 runtime」，
    要走 runner（`pool.get()` 会按「渲染解释器已变」重建）。"""
    root = _project(tmp_path, "p")
    _open(client, root)
    existing = _FakeWorker(root, generation=3, built=True)
    fake_pool["peek"] = existing
    monkeypatch.setattr(engine_pool, "same_python", lambda a, b: False)
    resp = client.post("/api/engine/preparation", json={"id": "fig.pdf"})
    body = _wait(client, resp.get_json()["plan"]["plan_id"])
    assert body["result"]["status"] == preparation.STATUS_READY
    assert fake_pool["build_calls"] == 1
    assert body["result"]["created_runtime"] is True


def test_a_worker_error_is_reported_with_its_code_and_module(client, tmp_path, fake_pool):
    root = _project(tmp_path, "p")
    _open(client, root)
    err = engine_pool.WorkerError("缺包", code="missing_dependency", module="lmfit")
    err.project_env = {"ok": False, "reason": "no_venv", "python": "/abs/elsewhere/python"}
    fake_pool["error"] = err
    resp = client.post("/api/engine/preparation", json={"id": "fig.pdf"})
    body = _wait(client, resp.get_json()["plan"]["plan_id"])
    assert body["result"]["status"] == preparation.STATUS_ERROR
    assert body["result"]["error"] == {
        "code": "missing_dependency",
        "message": "缺包",
        "module": "lmfit",
        "project_env": {"ok": False, "reason": "no_venv"},  # 带路径的键不进公开投影
    }
    assert body["result"]["receipt"] is None


def _resp_capturing(*stems: str):
    def make():
        resp = _build_resp()
        resp["stems"] = {s: {"size_mm": [50, 25], "source": "savefig"} for s in stems}
        resp["descriptors"] = [{"stem": s, "script": "fig.py"} for s in stems]
        return resp

    return make


@pytest.mark.parametrize(
    "stems,log_tail,code",
    [
        # 一张图都没捕获、脚本自己说了为什么（沙盒里先 exists 再读的形状）
        ((), "数据文件不存在：points.csv\n", "no_figures_captured"),
        # 一张都没有、一个字都没打印
        ((), "", "no_figures_captured_silent"),
        # 捕获到了别的图，唯独没有这张面板
        (("other",), "", "unknown_stem"),
    ],
)
def test_a_build_that_did_not_capture_the_panel_is_not_ready(
    client, tmp_path, fake_pool, stems, log_tail, code
):
    """QA 2026-09-24 PATH-B1：脚本跑完了、请求的面板没被捕获，准备接口曾给 `ready`（`error=None`、
    `descriptors=[]`），只有渲染入口报 `no_figures_captured`。`ready` 是「这张面板可以编辑」的证据：
    给 `error` + **渲染入口会给的那个 code**（`pool.missing_stem_error` 与渲染同一条换码路）。回执留着。"""
    root = _project(tmp_path, "p")
    _open(client, root)

    def factory():
        w = _FakeWorker(root)
        w.script_name = "fig.py"
        w._log_tail = lambda n=30: log_tail
        return w

    fake_pool["worker_factory"] = factory
    fake_pool["build_resp"] = _resp_capturing(*stems)
    resp = client.post("/api/engine/preparation", json={"id": "fig.pdf"})
    body = _wait(client, resp.get_json()["plan"]["plan_id"])
    result = body["result"]
    assert result["status"] == preparation.STATUS_ERROR, result
    assert result["error"]["code"] == code
    assert set(result["error"]) == {"code", "message"}
    assert result["receipt"] is not None and result["receipt"]["completeness"] == "complete"
    assert result["trace"]["failed_phase"] == "execute"


def test_a_build_that_captured_the_panel_among_others_is_ready(client, tmp_path, fake_pool):
    root = _project(tmp_path, "p")
    _open(client, root)
    fake_pool["build_resp"] = _resp_capturing("other", "fig")
    resp = client.post("/api/engine/preparation", json={"id": "fig.pdf"})
    body = _wait(client, resp.get_json()["plan"]["plan_id"])
    assert body["result"]["status"] == preparation.STATUS_READY, body["result"]
    assert body["result"]["error"] is None


def test_a_reused_runtime_without_the_panel_is_not_ready(client, tmp_path, fake_pool):
    """复用那条路同一个判据：已 build 的会话里没有这张面板，不因为「复用」就给 `ready`。"""
    root = _project(tmp_path, "p")
    _open(client, root)
    existing = _FakeWorker(root, generation=2, built=True)
    existing.last_build_descriptors = []
    existing.last_build_runtime = _build_resp()["runtime"]
    fake_pool["peek"] = existing
    resp = client.post("/api/engine/preparation", json={"id": "fig.pdf"})
    body = _wait(client, resp.get_json()["plan"]["plan_id"])
    assert body["result"]["status"] == preparation.STATUS_ERROR
    assert body["result"]["error"]["code"] == "no_figures_captured_silent"
    assert fake_pool["build_calls"] == 0


# ---------------------------------------------------------------- 取消


def test_cancel_during_build_kills_only_a_session_this_plan_created(client, tmp_path, fake_pool):
    root = _project(tmp_path, "p")
    _open(client, root)
    fake_pool["gate"].clear()  # build 卡住
    resp = client.post("/api/engine/preparation", json={"id": "fig.pdf"})
    plan_id = resp.get_json()["plan"]["plan_id"]
    assert fake_pool["build_entered"].wait(5), "cancel must happen after pool ownership is assigned"
    assert fake_pool["build_calls"] == 1
    deadline = time.time() + 5
    while (
        client.get(f"/api/engine/preparation/{plan_id}").get_json()["result"]["status"] != "running"
    ):
        assert time.time() < deadline
        time.sleep(0.02)
    cancelled = client.post(f"/api/engine/preparation/{plan_id}/cancel").get_json()
    assert cancelled["cancelling"] is True
    assert cancelled["result"]["cancel_requested_at"] is not None
    assert cancelled["result"]["status"] == "running"  # 接受 ≠ 已取消
    fake_pool["gate"].set()
    body = _wait(client, plan_id)
    assert body["result"]["status"] == preparation.STATUS_CANCELLED
    assert body["result"]["created_runtime"] is True
    assert fake_pool["force_cancel"] == [("fig.py", str(root))]
    assert "外部副作用不撤销" in body["result"]["note"]
    # 已经终局：再取消不接受
    assert (
        client.post(f"/api/engine/preparation/{plan_id}/cancel").get_json()["cancelling"] is False
    )


def test_cancel_never_touches_a_session_that_belongs_to_someone_else(client, tmp_path, fake_pool):
    root = _project(tmp_path, "p")
    _open(client, root)
    existing = _FakeWorker(root, generation=7, built=False)  # 别人正在冷启动
    fake_pool["peek"] = existing
    fake_pool["worker_factory"] = lambda: existing
    fake_pool["created"] = False  # pool 说：这条会话不是你建的
    fake_pool["gate"].clear()
    resp = client.post("/api/engine/preparation", json={"id": "fig.pdf"})
    plan_id = resp.get_json()["plan"]["plan_id"]
    assert fake_pool["build_entered"].wait(5), "cancel must happen after pool ownership is assigned"
    assert fake_pool["build_calls"] == 1
    assert client.post(f"/api/engine/preparation/{plan_id}/cancel").get_json()["cancelling"] is True
    fake_pool["gate"].set()
    body = _wait(client, plan_id)
    assert body["result"]["status"] == preparation.STATUS_CANCELLED
    assert body["result"]["created_runtime"] is False
    assert fake_pool["force_cancel"] == []  # FO-009：别的消费者的会话一根手指不碰
    assert "别的消费者" in body["result"]["note"]


def test_ownership_comes_from_the_pool_not_from_a_pre_build_snapshot(client, tmp_path, fake_pool):
    """Codex #451 P1：两份准备同时起步、都在 peek 时看到「没有会话」，只有 pool 里真正
    建了会话的那一份是主人；另一份取消时**不许**杀掉共用的会话。"""
    root = _project(tmp_path, "p")
    _open(client, root)
    fake_pool["gate"].clear()  # 两份都卡在 build 里，peek 对两者都回 None
    a = client.post("/api/engine/preparation", json={"id": "fig.pdf"}).get_json()["plan"]["plan_id"]
    b = client.post("/api/engine/preparation", json={"id": "fig.pdf"}).get_json()["plan"]["plan_id"]
    deadline = time.time() + 5
    while fake_pool["build_calls"] < 2:
        assert time.time() < deadline
        time.sleep(0.02)
    assert client.post(f"/api/engine/preparation/{b}/cancel").get_json()["cancelling"] is True
    fake_pool["gate"].set()
    ra, rb = _wait(client, a)["result"], _wait(client, b)["result"]
    owners = [r["created_runtime"] for r in (ra, rb)]
    assert owners.count(True) == 1, owners  # 主人恰好一个，由 pool 的 created 决定
    assert rb["status"] == preparation.STATUS_CANCELLED
    # 第二份不是主人（pool 只把 created 给第一次调用）→ 共用会话一根手指不碰
    assert rb["created_runtime"] is False
    assert fake_pool["force_cancel"] == []


def test_cancel_before_the_thread_touches_the_pool_runs_no_user_code(tmp_path, fake_pool):
    """直接在 service 层验：登记后立刻取消，runner 一次都不被调。"""
    svc = preparation.PreparationService()
    root = _project(tmp_path, "p")
    plan = preparation.plan_for(
        project_id="pj",
        project_root=str(root),
        asset_id="fig.pdf",
        stem="fig",
        script="fig.py",
        entry="__main__",
        original_artifact="fig.pdf",
    )
    svc.register(plan)
    assert svc.cancel(plan.plan_id, "pj") == {"accepted": True, "reason": ""}
    _, result = svc.get(plan.plan_id, "pj")
    assert result.status == preparation.STATUS_CANCELLED
    calls = []
    svc.start(plan.plan_id, runner=lambda pl, **_kw: calls.append(pl))  # 已终局：不起线程
    assert svc.wait(plan.plan_id, 1.0) and calls == []


def test_a_retry_that_would_run_under_a_changed_grant_is_stale_and_does_not_run_again(
    tmp_path, fake_pool, monkeypatch
):
    """Codex #713 P1：计划按沙盒记下授权；第一次执行报缺包、自动采用了用户自己的 Python（ADR 0107 §二：
    默认随之改成脚本目录）。第二次执行之前（`before_retry`）授权已与计划不同——不重跑、计划作废，
    回执不会拿旧计划的「没授权」去描述一次在项目目录里的执行。"""
    from tavotto.engine import workdir

    svc = preparation.PreparationService()
    root = _project(tmp_path, "p")
    plan = preparation.plan_for(
        project_id="pj",
        project_root=str(root),
        asset_id="fig.pdf",
        stem="fig",
        script="fig.py",
        entry="__main__",
        original_artifact="fig.pdf",
    )
    svc.register(plan)
    ran = []

    def runner(pl, before_retry=None):
        ran.append("first")  # 按计划的 cwd 跑过一次、报了缺包；自动接手换成了用户自己的 Python
        changed = {**pl.grant, "implied_by": workdir.IMPLIED_BY_USER_INTERPRETER}
        monkeypatch.setattr(workdir, "grant_for", lambda r: changed)
        before_retry()
        ran.append("second")
        raise AssertionError("授权变了还在新目录里重跑")

    svc.start(plan.plan_id, runner=runner)
    assert svc.wait(plan.plan_id, 30)
    _, result = svc.get(plan.plan_id, "pj")
    assert ran == ["first"]
    assert result.status == preparation.STATUS_ERROR
    assert result.error["code"] == preparation.ERROR_PLAN_STALE
    assert result.error["reason"] == preparation.STALE_GRANT
    assert result.error["executed"] is True
    assert result.receipt is None


def test_a_retry_under_a_different_interpreter_is_stale_even_when_the_grant_did_not_change(
    tmp_path, fake_pool, monkeypatch
):
    """Codex #713 P1 第二轮：授权没变（用户早就定过工作目录）、但缺包后自动接手换了解释器——第二次执行会在
    计划没写过的解释器里跑，回执却挂在这份不可变计划上。与起会话之前同一份判据：`environment_changed`。"""
    svc = preparation.PreparationService()
    root = _project(tmp_path, "p")
    plan = preparation.plan_for(
        project_id="pj",
        project_root=str(root),
        asset_id="fig.pdf",
        stem="fig",
        script="fig.py",
        entry="__main__",
        original_artifact="fig.pdf",
    )
    assert plan.interpreter, "前提：计划记下了解释器"
    svc.register(plan)
    ran = []

    def runner(pl, before_retry=None):
        ran.append("first")
        monkeypatch.setattr(engine_pool, "same_python", lambda a, b: a == b)
        monkeypatch.setattr(
            engine_pool, "resolve_worker_python", lambda *a, **k: ("/elsewhere/python3", "system")
        )
        before_retry()
        ran.append("second")
        raise AssertionError("解释器变了还在重跑")

    svc.start(plan.plan_id, runner=runner)
    assert svc.wait(plan.plan_id, 30)
    _, result = svc.get(plan.plan_id, "pj")
    assert ran == ["first"]
    assert result.error["code"] == preparation.ERROR_PLAN_STALE
    assert result.error["reason"] == preparation.STALE_ENVIRONMENT
    assert result.error["executed"] is True
    assert result.receipt is None


def _plan_requiring_input(monkeypatch):
    """替身：就地重算出的计划多了一条 `required_input`（目标解释器上另一个静态依赖缺，要先授权依赖准备）。"""
    import dataclasses

    from tavotto.engine import deprepair

    real = preparation.plan_for
    needed = {"code": deprepair.ERROR_PREPARATION_REQUIRED, "message": "x"}

    def fake(**kw):
        return dataclasses.replace(real(**kw), required_input=dict(needed))

    monkeypatch.setattr(preparation, "plan_for", fake)
    return needed


def test_a_retry_whose_absorbed_replan_needs_input_ends_needs_input_and_does_not_run_again(
    tmp_path, fake_pool, monkeypatch
):
    """Codex #1294 P2：缺包后自动接手了用户自己的 Python，吸收派生授权后的重算计划要用户先答一件事
    （依赖准备）——第二次执行不能跑（用户代码与副作用不能在「需要输入」的计划下发生），结局是 needs_input。"""
    from tavotto.engine import workdir

    svc = preparation.PreparationService()
    root = _project(tmp_path, "p")
    plan = preparation.plan_for(
        project_id="pj",
        project_root=str(root),
        asset_id="fig.pdf",
        stem="fig",
        script="fig.py",
        entry="__main__",
        original_artifact="fig.pdf",
    )
    svc.register(plan)
    ran = []

    def runner(pl, before_retry=None):
        ran.append("first")
        monkeypatch.setattr(workdir, "_user_interpreter_probe", lambda r: True)
        needed = _plan_requiring_input(monkeypatch)
        runner.needed = needed
        before_retry()
        ran.append("second")
        raise AssertionError("重算计划要用户先答，还在重跑")

    svc.start(plan.plan_id, runner=runner)
    assert svc.wait(plan.plan_id, 30)
    entry_plan, result = svc.get(plan.plan_id, "pj")
    assert ran == ["first"]
    assert result.status == preparation.STATUS_NEEDS_INPUT, result.error
    assert result.required_input == runner.needed
    assert result.receipt is None and result.error is None


def test_auto_adoption_whose_absorbed_replan_needs_input_does_not_run(
    client, tmp_path, fake_pool, monkeypatch
):
    """同一判据的另一处消费者：起会话之前吸收（`_replan_in_place`）得到的计划要用户先答 → needs_input，一次都不 build。"""
    root = _project(tmp_path, "p")
    _open(client, root)
    hold = threading.Event()
    monkeypatch.setattr(engine_pool, "peek", lambda script, root, **k: hold.wait(30) and None)
    resp = client.post("/api/engine/preparation", json={"id": "fig.pdf"})
    plan = resp.get_json()["plan"]
    _adopt_during_run(monkeypatch, root)
    needed = _plan_requiring_input(monkeypatch)
    hold.set()
    body = _wait(client, plan["plan_id"])
    assert body["result"]["status"] == preparation.STATUS_NEEDS_INPUT, body["result"]
    assert body["result"]["required_input"]["code"] == needed["code"]
    assert fake_pool["build_calls"] == 0


# ---------------------------------------------------------------- 项目绑定（FO-008）


def test_plans_are_invisible_from_another_project_even_for_the_same_script(
    client, tmp_path, fake_pool
):
    a, b = _project(tmp_path, "a"), _project(tmp_path, "b")
    pj_a = _open(client, a)
    pj_b = _open(client, b)
    ra = client.post("/api/engine/preparation", json={"id": "fig.pdf"}, query_string={"pj": pj_a})
    rb = client.post("/api/engine/preparation", json={"id": "fig.pdf"}, query_string={"pj": pj_b})
    pa, pb = ra.get_json()["plan"], rb.get_json()["plan"]
    assert pa["project_id"] == pj_a and pb["project_id"] == pj_b and pa["plan_id"] != pb["plan_id"]
    # 拿 A 的 plan 到 B 项目下查：404 + 稳定 code，绝不返回 A 的状态
    wrong = client.get(f"/api/engine/preparation/{pa['plan_id']}", query_string={"pj": pj_b})
    assert wrong.status_code == 404
    assert wrong.get_json()["code"] == "preparation_not_found"
    assert wrong.get_json()["params"] == {"id": pa["plan_id"]}
    cancel = client.post(
        f"/api/engine/preparation/{pa['plan_id']}/cancel", query_string={"pj": pj_b}
    )
    assert cancel.status_code == 404
    # 各自的回执 id 不同（项目根进私有键）
    fa = _wait(client, pa["plan_id"], pj_a)["result"]["receipt"]
    fb = _wait(client, pb["plan_id"], pj_b)["result"]["receipt"]
    assert fa["receipt_id"] != fb["receipt_id"]
    assert fa["public_identity"] == fb["public_identity"]  # 意图相同


def test_unknown_plan_and_missing_id_are_structured_errors(client, tmp_path, fake_pool):
    _open(client, _project(tmp_path, "p"))
    assert client.get("/api/engine/preparation/prep-nope").status_code == 404
    bad = client.post("/api/engine/preparation", json={})
    assert bad.status_code == 400 and bad.get_json()["code"] == "bad_request"
    assert client.post("/api/engine/preparation", json={"id": "missing.pdf"}).status_code == 404


_PATH_NEEDLES = ("data_dir", "home", "sys.prefix", "sys.base_prefix", "interpreter")


def _machine_paths(root: Path) -> dict[str, str]:
    """本机会泄露的那几个绝对路径（都要在公开投影里找不到）。"""
    from tavotto.engine import config as engine_config

    return {
        "data_dir": str(engine_config.data_dir()),
        "home": str(Path.home()),
        "sys.prefix": sys.prefix,
        "sys.base_prefix": sys.base_prefix,
        "interpreter": engine_pool.resolve_worker_python(str(root))[0],
    }


def test_the_public_projection_carries_no_machine_paths(client, tmp_path, fake_pool, monkeypatch):
    """Codex（#455 转办，P2）：`plan.environment.python` 对 bundled / system 解释器是绝对路径，
    经 HTTP / MCP 投影就把安装目录 / 用户目录暴露出去，与 ADR 0053「公开身份不含机器路径」
    矛盾。公开投影里只留公开身份（来源标签 + 项目相对路径 + 版本），绝对路径只在私有键。
    错误分支的 `project_env` 也一样（那里会带体检到的解释器路径）。"""
    root = _project(tmp_path, "p")
    _open(client, root)
    # 解释器决策指向项目外的一个绝对路径（system 档的形状）
    outside = tmp_path / "elsewhere" / "envs" / "sci" / "bin" / "python"
    monkeypatch.setattr(
        engine_pool, "resolve_worker_python", lambda r=None, **kw: (str(outside), "system")
    )
    needles = {**_machine_paths(root), "interpreter": str(outside), "tmp": str(tmp_path)}
    # ready 分支
    body = client.post("/api/engine/preparation", json={"id": "fig.pdf"}).get_json()
    body = _wait(client, body["plan"]["plan_id"])
    text = json.dumps(body, ensure_ascii=False)
    for label, needle in needles.items():
        assert needle not in text, f"公开投影里带了机器路径 {label}: {needle}"
    assert body["plan"]["environment"]["source"] == "system"
    assert body["plan"]["environment"]["python"] is None  # 项目外：不给路径
    # 错误分支：project_env 里带体检到的绝对路径
    err = engine_pool.WorkerError("缺包", code="missing_dependency", module="lmfit")
    err.project_env = {
        "ok": False,
        "code": "no_venv",
        "module": "lmfit",
        "python": str(outside),
        "candidates": [str(outside)],
    }
    fake_pool["error"] = err
    body = client.post("/api/engine/preparation", json={"id": "fig.pdf"}).get_json()
    body = _wait(client, body["plan"]["plan_id"])
    text = json.dumps(body, ensure_ascii=False)
    assert body["result"]["status"] == preparation.STATUS_ERROR
    assert str(outside) not in text and str(tmp_path) not in text
    assert body["result"]["error"]["project_env"] == {
        "ok": False,
        "code": "no_venv",
        "module": "lmfit",
    }


def test_a_project_venv_interpreter_is_shown_project_relative(
    client, tmp_path, fake_pool, monkeypatch
):
    root = _project(tmp_path, "p")
    _open(client, root)
    inside = root / ".venv" / "bin" / "python"
    monkeypatch.setattr(
        engine_pool, "resolve_worker_python", lambda r=None, **kw: (str(inside), "project_venv")
    )
    plan = client.post("/api/engine/preparation", json={"id": "fig.pdf"}).get_json()["plan"]
    assert plan["environment"]["python"] == ".venv/bin/python"
    assert str(root) not in json.dumps(plan, ensure_ascii=False)


def test_the_plan_reads_the_grant_the_product_recorded(client, tmp_path, fake_pool):
    root = _project(tmp_path, "p")
    _open(client, root)
    assert client.patch("/api/engine/workdir", json={"mode": "project"}).status_code == 200
    plan = client.post("/api/engine/preparation", json={"id": "fig.pdf"}).get_json()["plan"]
    assert plan["grant"]["cwd_write"]["granted"] is True
    assert plan["launch_context"]["cwd_origin"] == "script.parent"
    assert plan["launch_context"]["write_mode"] == "project_dir"


# ---------------------------------------------------------------- U03：需要输入 / 过期计划


def _split_project(tmp_path: Path, name: str) -> Path:
    """`scripts/fig.py` 读 `data/x.csv`（只有项目根找得到）+ 注册表——FO02 的形状。"""
    root = tmp_path / name
    (root / "scripts").mkdir(parents=True)
    (root / "data").mkdir()
    (root / "data" / "x.csv").write_text("x\n1\n", encoding="utf-8")
    (root / "scripts" / "fig.py").write_text(
        "import matplotlib.pyplot as plt\nopen('data/x.csv').read()\nfig, ax = plt.subplots()\n"
        "ax.plot([1, 2])\nfig.savefig('fig.pdf')\n",
        encoding="utf-8",
    )
    (root / "tavotto_registry.json").write_text(
        '{"version": 1, "scripts": {"scripts/fig.py": {"entry": "__main__", "cost": "light", '
        '"notes": "", "stems": ["fig"]}}}',
        encoding="utf-8",
    )
    doc = pymupdf.open()
    doc.new_page(width=200, height=100)
    doc.save(root / "fig.pdf")
    doc.close()
    return root


def test_an_undecided_project_with_root_only_data_needs_input_and_runs_nothing(
    client, tmp_path, fake_pool
):
    """FO02 的合同：没决定过 cwd、数据只在项目根找得到 → `needs_input`（推荐项目根），
    不起线程、不碰 pool；计划里证据与「怎么回答」都在。"""
    from tavotto.engine import workdir

    root = _split_project(tmp_path, "p")
    _open(client, root)
    resp = client.post("/api/engine/preparation", json={"id": "fig.pdf"})
    assert resp.status_code == 202, resp.get_json()
    body = resp.get_json()
    assert body["result"]["status"] == preparation.STATUS_NEEDS_INPUT
    need = body["result"]["required_input"]
    assert need == body["plan"]["required_input"]
    assert need["code"] == workdir.ERROR_CONFIRMATION_REQUIRED
    assert need["reason"] == workdir.REASON_PROJECT_ROOT_EVIDENCE
    assert need["recommended"] == workdir.MODE_PROJECT_ROOT
    assert [o["mode"] for o in need["options"]] == ["project_root", "project", "sandbox"]
    assert need["options"][0]["found"] == ["data/x.csv"]
    assert need["answer"]["http"] == "PATCH /api/engine/workdir"
    assert body["plan"]["workdir_decision"]["decided"] is False
    assert body["plan"]["workdir_decision"]["evidence"]["verdict"] == "project_root"
    assert fake_pool["build_calls"] == 0
    assert body["result"]["finished_at"] is not None
    # 终局：取消也无事可做
    cancelled = client.post(f"/api/engine/preparation/{body['plan']['plan_id']}/cancel").get_json()
    assert cancelled["cancelling"] is False
    # 用户答了（与界面同一条路）→ 下一份计划直接走
    patched = client.patch("/api/engine/workdir", json={"mode": "project_root"}).get_json()
    assert patched["workdir"]["mode"] == "project_root" and patched["workdir"]["decided"] is True
    resp = client.post("/api/engine/preparation", json={"id": "fig.pdf"})
    plan = resp.get_json()["plan"]
    assert plan["required_input"] is None
    assert plan["launch_context"]["cwd_origin"] == "project.root"
    assert (
        plan["grant"]["cwd_write"]["granted"] is True
        and plan["grant"]["cwd_write"]["mode"] == "project_root"
    )
    assert _wait(client, plan["plan_id"])["result"]["status"] == preparation.STATUS_READY
    assert fake_pool["build_calls"] == 1


def test_a_decision_for_sandbox_is_remembered_and_never_asked_again(client, tmp_path, fake_pool):
    """用户在确认框里选「继续沙盒」：也是决定——之后不再问；撤销授权 ≠ 回到没决定。"""
    root = _split_project(tmp_path, "p")
    _open(client, root)
    client.patch("/api/engine/workdir", json={"mode": "sandbox"})
    resp = client.post("/api/engine/preparation", json={"id": "fig.pdf"})
    body = resp.get_json()
    assert body["result"]["status"] != preparation.STATUS_NEEDS_INPUT
    assert body["plan"]["workdir_decision"] == {
        "mode": "sandbox",
        "decided": True,
        "needs_confirmation": False,
        "evidence": None,
        "confirmation": None,
    }
    assert body["plan"]["grant"]["decided"] is True
    assert body["plan"]["grant"]["cwd_write"]["granted"] is False


def test_a_plan_whose_grant_changed_before_execution_is_stale_and_runs_nothing(
    client, tmp_path, fake_pool, monkeypatch
):
    """过期授权（FO-007）：计划记的 grant 与起会话那一刻的项目设置不一致——撤销了 / 换了
    模式——一行脚本都不跑，报 `preparation_plan_stale`。

    执行线程在看授权**之前**先 `pool.peek()`；把替身的 peek 卡在门上，就能把「计划之后、
    起会话之前」这个窗口摆出来。
    """
    root = _split_project(tmp_path, "p")
    _open(client, root)
    client.patch("/api/engine/workdir", json={"mode": "project_root"})
    hold = threading.Event()
    monkeypatch.setattr(engine_pool, "peek", lambda script, root: hold.wait(30) and None)
    resp = client.post("/api/engine/preparation", json={"id": "fig.pdf"})
    plan = resp.get_json()["plan"]
    assert plan["grant"]["cwd_write"]["granted"] is True
    # 计划之后用户撤销了授权
    client.patch("/api/engine/workdir", json={"mode": "sandbox"})
    hold.set()  # 线程继续：先看授权，判过期就收工，runner 一次都不调
    body = _wait(client, plan["plan_id"])
    assert body["result"]["status"] == preparation.STATUS_ERROR
    assert body["result"]["error"]["code"] == preparation.ERROR_PLAN_STALE
    assert body["result"]["receipt"] is None
    assert fake_pool["build_calls"] == 0


def test_a_confirmation_raised_by_the_runner_lands_as_needs_input(client, tmp_path, fake_pool):
    """计划时不用问、起会话时要问（决定在中间被清掉）：runner 抛的 `workdir_confirmation_required`
    落成同一个 `needs_input` 终局，不是错误。"""
    from tavotto.engine import workdir

    root = _project(tmp_path, "p")
    _open(client, root)
    err = engine_pool.WorkerError("要先选目录", code=workdir.ERROR_CONFIRMATION_REQUIRED)
    err.confirmation = {
        "kind": "workdir",
        "code": workdir.ERROR_CONFIRMATION_REQUIRED,
        "options": [],
    }
    fake_pool["error"] = err
    resp = client.post("/api/engine/preparation", json={"id": "fig.pdf"})
    body = _wait(client, resp.get_json()["plan"]["plan_id"])
    assert body["result"]["status"] == preparation.STATUS_NEEDS_INPUT
    assert body["result"]["required_input"]["kind"] == "workdir"
    assert body["result"]["error"] is None


def test_the_first_open_projection_branches_carry_no_machine_paths(
    client, tmp_path, fake_pool, monkeypatch
):
    """U03 加进投影的三支——`needs_input`（确认载荷 + 静态证据）、显式失效（`error.explicit`）、
    首开发现 / 作废（`environment.discovery / invalidated`）——与 U01 的合同一样：项目外的路径
    一律 None，安装目录 / 用户目录 / 临时目录 / 解释器路径一个都不进 HTTP 投影（ADR 0053 §二）。"""
    outside = tmp_path / "elsewhere" / "envs" / "sci" / "bin" / "python"
    # ① needs_input：数据只在项目根找得到 → 计划带静态证据、结果带确认载荷
    root = _split_project(tmp_path, "p")
    _open(client, root)
    needles = {**_machine_paths(root), "outside": str(outside), "tmp": str(tmp_path)}
    body = client.post("/api/engine/preparation", json={"id": "fig.pdf"}).get_json()
    assert body["result"]["status"] == preparation.STATUS_NEEDS_INPUT
    assert body["plan"]["workdir_decision"]["evidence"]["verdict"] == "project_root"
    assert body["result"]["required_input"]["options"]
    text = json.dumps(body, ensure_ascii=False)
    for label, needle in needles.items():
        assert needle not in text, f"needs_input 投影里带了机器路径 {label}: {needle}"
    # ② 显式失效：用户指的解释器在项目外 → explicit.python 是 None，不是那条绝对路径
    root = _project(tmp_path, "q")
    _open(client, root)

    def unusable(root=None, **kw):
        exc = engine_pool.WorkerError("用不了", code=engine_pool.EXPLICIT_UNUSABLE_CODE)
        exc.explicit = {"source": "configured", "python": str(outside), "reason": "missing"}
        raise exc

    monkeypatch.setattr(engine_pool, "resolve_worker_python", unusable)
    body = client.post("/api/engine/preparation", json={"id": "fig.pdf"}).get_json()
    assert body["plan"]["environment"]["error"]["explicit"]["reason"] == "missing"
    assert body["plan"]["environment"]["error"]["explicit"]["python"] is None
    text = json.dumps(body, ensure_ascii=False)
    for label, needle in needles.items():
        assert needle not in text, f"显式失效投影里带了机器路径 {label}: {needle}"
    # ③ 首开发现 / 作废：候选与被拒的 venv、作废的解释器都在项目外（system 档 / 被删的 venv）
    monkeypatch.setattr(
        engine_pool, "resolve_worker_python", lambda r=None, **kw: (str(outside), "system")
    )
    monkeypatch.setattr(
        engine_pool,
        "first_open_outcome",
        lambda r: {
            "ok": False,
            "code": "no_matplotlib",
            "candidates": [str(outside.parent.parent)],
            "rejected": [{"venv": str(outside.parent.parent), "code": "no_matplotlib"}],
        },
    )
    monkeypatch.setattr(
        engine_pool,
        "consume_invalidated",
        lambda r: {"python": str(outside), "reason": "missing", "trigger": "first_open"},
    )
    body = client.post("/api/engine/preparation", json={"id": "fig.pdf"}).get_json()
    env = body["plan"]["environment"]
    assert env["discovery"]["candidates"] == [None]
    assert env["discovery"]["rejected"][0]["venv"] is None
    assert env["invalidated"]["python"] is None and env["invalidated"]["reason"] == "missing"
    text = json.dumps(body, ensure_ascii=False)
    for label, needle in needles.items():
        assert needle not in text, f"发现 / 作废投影里带了机器路径 {label}: {needle}"


def test_a_failed_explicit_environment_is_an_error_with_the_explicit_reason(
    client, tmp_path, fake_pool, monkeypatch
):
    """显式选择失效（FO15 / FO16）：计划的 `environment.error.explicit` 与结果的 error 都说清
    是哪一条、为什么；不静默换环境。"""
    root = _project(tmp_path, "p")
    _open(client, root)

    def unusable(root=None, **kw):
        exc = engine_pool.WorkerError("用不了", code=engine_pool.EXPLICIT_UNUSABLE_CODE)
        exc.explicit = {"source": "configured", "python": "/gone/python", "reason": "missing"}
        raise exc

    monkeypatch.setattr(engine_pool, "resolve_worker_python", unusable)
    fake_pool["error"] = unusable.__wrapped__ if hasattr(unusable, "__wrapped__") else None
    try:
        unusable()
    except engine_pool.WorkerError as exc:
        fake_pool["error"] = exc
    resp = client.post("/api/engine/preparation", json={"id": "fig.pdf"})
    plan = resp.get_json()["plan"]
    assert plan["environment"]["python"] is None  # 公开投影：没有解释器就是 None
    assert plan["environment"]["error"]["code"] == engine_pool.EXPLICIT_UNUSABLE_CODE
    assert plan["environment"]["error"]["explicit"]["source"] == "configured"
    assert plan["environment"]["error"]["explicit"]["reason"] == "missing"
    assert plan["launch_context"] is None  # 没有解释器就没有启动上下文，不编一个
    body = _wait(client, plan["plan_id"])
    assert body["result"]["status"] == preparation.STATUS_ERROR
    assert body["result"]["error"]["code"] == engine_pool.EXPLICIT_UNUSABLE_CODE


def test_the_dependency_door_projection_carries_no_machine_paths(
    client, tmp_path, fake_pool, monkeypatch
):
    """U04 加进投影的那一支——`needs_input` 的 `dependency_preparation_required`（联合计划 + 可选
    目标 + 轮次）——同一份合同、同一套针：数据目录 / 用户目录 / 解释器 / 临时目录一个都不进 HTTP
    投影（ADR 0053 §二；计划的公开身份不含路径是 ADR 0061 §三）。目标是受管环境（项目里没有
    venv）与项目 venv 两种各量一次——后者的 `targets[].venv / python` 只能是项目相对路径。"""
    from tavotto.engine import deprepair

    deprepair.reset_state()
    root = _project(tmp_path, "d")
    (root / "fig.py").write_text("import tavotto_test_nowhere\n" + SCRIPT, encoding="utf-8")
    (root / "requirements.txt").write_text("tavotto-test-nowhere==1.0\n", encoding="utf-8")
    _open(client, root)
    # 这组用例的解释器是隔离出来的假路径（conftest），目标事实由替身给：这里量的是投影的形状
    monkeypatch.setattr(
        deprepair.depplan, "_probe_facts", lambda python, *, use_cache, base_only: _facts_of(python)
    )
    needles = {**_machine_paths(root), "tmp": str(tmp_path)}
    body = client.post("/api/engine/preparation", json={"id": "fig.pdf"}).get_json()
    assert body["result"]["status"] == preparation.STATUS_NEEDS_INPUT, body["result"]
    door = body["result"]["required_input"]
    assert door["code"] == deprepair.ERROR_PREPARATION_REQUIRED
    assert door["plan"]["status"] == "ready"
    assert door["plan"]["requirements"] == ["tavotto-test-nowhere==1.0"]
    assert [t["kind"] for t in door["targets"]] == [deprepair.TARGET_MANAGED]
    assert body["plan"]["dependency_preparation"]["plan"]["identity"] == door["plan"]["identity"]
    text = json.dumps(body, ensure_ascii=False)
    for label, needle in needles.items():
        assert needle not in text, f"依赖门投影里带了机器路径 {label}: {needle}"
    # 项目 venv 目标：`targets[].venv / python` 是项目相对的 **POSIX** 路径（不是绝对路径，也不随 OS
    # 换分隔符——投影给前端显示、也进计划的身份，跨平台要长一个样）。两种布局各量一次：POSIX 的
    # `.venv/bin/python` 与 Windows 的 `.venv/Scripts/python.exe`；解释器由替身给，不要求真的存在。
    outside = tmp_path / "elsewhere" / "envs" / "sci" / "bin" / "python"
    for layout in (("bin", "python"), ("Scripts", "python.exe")):
        venv_python = root / ".venv" / layout[0] / layout[1]
        monkeypatch.setattr(
            deprepair,
            "joint_target_for",
            lambda p, s, vp=venv_python: (deprepair.TARGET_PROJECT_VENV, str(vp), "project_venv"),
        )
        deprepair.reset_state(root)
        body = client.post("/api/engine/preparation", json={"id": "fig.pdf"}).get_json()
        door = body["result"]["required_input"]
        assert door["target_kind"] == deprepair.TARGET_PROJECT_VENV
        venv_target = next(t for t in door["targets"] if t["kind"] == deprepair.TARGET_PROJECT_VENV)
        assert venv_target["venv"] == ".venv"
        assert venv_target["python"] == f".venv/{layout[0]}/{layout[1]}", venv_target
        assert "\\" not in json.dumps(venv_target)
        text = json.dumps(body, ensure_ascii=False)
        needles_here = {**needles, "outside": str(outside), "venv": str(venv_python)}
        for label, needle in needles_here.items():
            assert needle not in text, f"依赖门投影里带了机器路径 {label}: {needle}"


def _facts_of(python: str):
    from tavotto.engine import depplan, importscan

    return depplan.TargetFacts(
        python=python,
        marker_env={"python_version": "3.12", "sys_platform": sys.platform},
        stdlib=importscan.HOST_STDLIB,
        installed={"matplotlib": "3.10.0", "numpy": "2.2.0"},
        prefix=str(Path(python).parent.parent),
    )


# ---------------------------------------------------------------------------
# U09（ADR 0071 / FO30）：预检之后输入或环境变了 → 旧计划作废，理由点名；回执不冒充
# ---------------------------------------------------------------------------
def test_the_plan_records_the_data_binding_it_was_made_against(client, tmp_path, fake_pool):
    """计划里有 `binding`：按此刻的 cwd 档，脚本会读到的文件 → sha256，外加修订摘要。没有路径。"""
    root = _split_project(tmp_path, "p")
    _open(client, root)
    client.patch("/api/engine/workdir", json={"mode": "project_root"})
    resp = client.post("/api/engine/preparation", json={"id": "fig.pdf"})
    plan = resp.get_json()["plan"]
    binding = plan["binding"]
    assert binding["mode"] == "project_root" and binding["base"] == "project.root"
    assert list(binding["expected"]) == ["data/x.csv"]
    assert binding["revision"].startswith("sha256:")
    assert str(root) not in json.dumps(binding)


def test_data_changed_after_the_plan_makes_it_stale_before_any_script_runs(
    client, tmp_path, fake_pool, monkeypatch
):
    """FO30（拆出来的第一条合同）：prepare 与 execute 之间数据被改（**同大小同 mtime 也算**——判的是内容
    hash）→ 起会话之前发现，`preparation_plan_stale` / `data_binding_changed` 点名那个文件，runner 一次不调、
    回执为 None；用户的编辑不在计划里，一个字不丢。"""
    root = _split_project(tmp_path, "p")
    _open(client, root)
    client.patch("/api/engine/workdir", json={"mode": "project_root"})
    hold = threading.Event()
    monkeypatch.setattr(engine_pool, "peek", lambda script, root: hold.wait(30) and None)
    resp = client.post("/api/engine/preparation", json={"id": "fig.pdf"})
    plan = resp.get_json()["plan"]
    data = root / "data" / "x.csv"
    before = data.stat()
    data.write_text("x\n2\n", encoding="utf-8")  # 同样 4 字节
    os.utime(data, ns=(before.st_atime_ns, before.st_mtime_ns))  # mtime 也放回去：只有内容变了
    assert data.stat().st_size == before.st_size and data.stat().st_mtime_ns == before.st_mtime_ns
    hold.set()
    body = _wait(client, plan["plan_id"])
    result = body["result"]
    assert result["status"] == preparation.STATUS_ERROR
    assert result["error"]["code"] == preparation.ERROR_PLAN_STALE
    assert result["error"]["reason"] == preparation.STALE_DATA_BINDING
    assert result["error"]["changed"] == ["data/x.csv"]
    assert result["error"]["executed"] is False
    assert result["receipt"] is None and fake_pool["build_calls"] == 0
    assert result["trace"]["failed_phase"] == "check"
    assert result["trace"]["failed_code"] == preparation.ERROR_PLAN_STALE
    # 重新准备：新计划记下新内容，照常跑
    resp2 = client.post("/api/engine/preparation", json={"id": "fig.pdf"})
    plan2 = resp2.get_json()["plan"]
    assert plan2["binding"]["revision"] != plan["binding"]["revision"]
    body2 = _wait(client, plan2["plan_id"])
    assert body2["result"]["status"] == preparation.STATUS_READY
    assert body2["result"]["trace"]["failed_phase"] is None
    assert [e["phase"] for e in body2["result"]["trace"]["events"]] == [
        "plan",
        "check",
        "spawn",
        "execute",
        "receipt",
    ]


def test_the_interpreter_decision_changing_after_the_plan_makes_it_stale(
    client, tmp_path, fake_pool, monkeypatch
):
    """FO30 的环境那一半：计划之后项目选中的解释器变了（用户换了 / 删了 venv）→ 作废，不按旧计划跑、
    也不拿新环境冒充旧计划。"""
    root = _project(tmp_path, "p")
    _open(client, root)
    hold = threading.Event()
    monkeypatch.setattr(engine_pool, "peek", lambda script, root: hold.wait(30) and None)
    resp = client.post("/api/engine/preparation", json={"id": "fig.pdf"})
    plan = resp.get_json()["plan"]
    monkeypatch.setattr(
        engine_pool,
        "resolve_worker_python",
        lambda root=None, **kw: ("/envs/other/bin/python", "system"),
    )
    monkeypatch.setattr(engine_pool, "same_python", lambda a, b: a == b)
    hold.set()
    body = _wait(client, plan["plan_id"])
    result = body["result"]
    assert result["status"] == preparation.STATUS_ERROR
    assert result["error"]["reason"] == preparation.STALE_ENVIRONMENT
    assert "/envs/other" not in json.dumps(result)  # 公开投影不带路径
    assert fake_pool["build_calls"] == 0


def test_data_changed_between_spawn_and_read_is_caught_by_the_observed_inputs(
    client, tmp_path, fake_pool
):
    """FO30 的第二道：起会话之前数据还是预检那份，脚本读到的却是另一份（在 spawn 与读取之间被改）——
    回执如实记着观察到的 sha256，与计划的绑定对不上 → 作废（`executed=True`：脚本跑过一次）。
    不把旧计划的回执冒充实际执行。"""
    root = _split_project(tmp_path, "p")
    _open(client, root)
    client.patch("/api/engine/workdir", json={"mode": "project_root"})

    def build_resp_with_other_data():
        resp = _build_resp()
        resp["runtime"]["inputs"] = {
            "observation": "partial",
            "channels": ["python_open"],
            "unobserved": ["native_io"],
            "truncated": False,
            "files": [{"path": "data/x.csv", "size": 4, "sha256": "ff" * 32}],
            "local_modules": [],
        }
        return resp

    fake_pool["build_resp"] = build_resp_with_other_data
    resp = client.post("/api/engine/preparation", json={"id": "fig.pdf"})
    body = _wait(client, resp.get_json()["plan"]["plan_id"])
    result = body["result"]
    assert result["status"] == preparation.STATUS_ERROR
    assert result["error"]["reason"] == preparation.STALE_DATA_BINDING
    assert result["error"]["executed"] is True
    assert result["error"]["changed"] == ["data/x.csv"]
    assert result["receipt"]["binding_check"]["matched"] is False
    assert result["trace"]["failed_phase"] == "receipt"


def test_reusing_a_hot_session_after_the_data_changed_is_ready_but_says_it_is_a_snapshot(
    client, tmp_path, fake_pool
):
    """04 §3：热态 Figure 代表它跑那一刻的数据。数据后来变了、再准备时复用那条已 build 的会话——不是错误，
    `ready` + 回执 `binding_check.matched=False` + note 点明「旧快照」；不自动重跑、不清编辑。"""
    root = _split_project(tmp_path, "p")
    _open(client, root)
    client.patch("/api/engine/workdir", json={"mode": "project_root"})
    existing = _FakeWorker(root, generation=2, built=True)
    existing.last_build_descriptors = [{"stem": "fig", "script": "scripts/fig.py"}]
    rt = _build_resp()["runtime"]
    rt["inputs"] = {
        "observation": "partial",
        "channels": ["python_open"],
        "unobserved": ["native_io"],
        "truncated": False,
        "files": [{"path": "data/x.csv", "size": 4, "sha256": "ee" * 32}],  # 它当时读到的
        "local_modules": [],
    }
    existing.last_build_runtime = rt
    fake_pool["peek"] = existing
    resp = client.post("/api/engine/preparation", json={"id": "fig.pdf"})
    body = _wait(client, resp.get_json()["plan"]["plan_id"])
    result = body["result"]
    assert result["status"] == preparation.STATUS_READY
    assert result["existing_runtime"]["generation"] == 2 and result["created_runtime"] is False
    assert result["receipt"]["binding_check"]["matched"] is False
    assert "旧快照" in result["note"]
    assert fake_pool["build_calls"] == 0


def test_auto_adopting_a_user_environment_does_not_stale_the_first_preparation(
    client, tmp_path, fake_pool, monkeypatch
):
    """ADR 0079 的自动改用走真的 `/api/engine/preparation`（Codex #522 P1）：缺包、有装齐的用户环境 →
    计划里换成它。换的那一下必须在计划拍快照（解释器 / LaunchContext / 环境事实）**之前**——以前藏在
    `gate()` 里、排在快照之后，执行前 `_stale_reason` 拿旧快照比新决策，第一次请求必以
    `preparation_plan_stale` / `environment_changed` 收场，用户得无端重试一次。

    解释器解析换成「项目记住了谁就是谁」：`remember()` 改变解析结果这件事照真的来；计划替身按此刻解析到的
    解释器回（还是旧的就缺包 + 候选表，换过了就什么都不缺）；门、决定、快照、过期检查都是真的。"""
    from tavotto.engine import deprepair, projectenv, userenvs

    # ADR 0114：静默采用收进兼容开关；本用例测的是这条路径上「决定先于快照」的顺序（Codex #522 P1）
    monkeypatch.setenv("TAVOTTO_ENV_ADOPTION", "auto")
    deprepair.reset_state()
    root = _project(tmp_path, "p")
    _open(client, root)
    before = "/envs/fake/bin/python"
    lab = tmp_path / "lab" / "bin" / "python"
    lab.parent.mkdir(parents=True)
    lab.write_text("#!/bin/sh\n", encoding="utf-8")

    def resolve(root=None, **kw):
        record = projectenv.remembered_record(root) if root else None
        if record and record.get("path"):
            return record["path"], "project"
        return before, "bundled"

    monkeypatch.setattr(engine_pool, "resolve_worker_python", resolve)
    monkeypatch.setattr(engine_pool, "same_python", lambda a, b: a == b)
    monkeypatch.setattr(engine_pool, "explicit_worker_python", lambda: None)
    monkeypatch.setattr(engine_pool.config, "worker_python", lambda: "")
    adopted = []
    monkeypatch.setattr(deprepair, "_adoption_listeners", [lambda p, e: adopted.append(e["id"])])
    entry = {
        "python": str(lab),
        "source": userenvs.SOURCE_CONDA,
        "label": "lab",
        "ok": True,
        "code": "",
        "support": "verified",
        "python_version": "3.12.1",
        "matplotlib_version": "3.10.0",
        "missing": [],
        "satisfies": True,
    }

    def door(p, s, *, include_inactive_targets=False):
        missing = resolve(str(p))[0] == before
        plan = {
            "status": "ready" if missing else "nothing_needed",
            "missing": [{"import_name": "openpyxl", "distribution": "openpyxl"}] if missing else [],
        }
        envs = [entry] if missing else []
        offer = {
            "code": deprepair.ERROR_PREPARATION_REQUIRED,
            "script": s,
            "plan": plan,
            "target_kind": deprepair.TARGET_MANAGED,
            "targets": [],
            "rounds_remaining": 3,
            "skipped": False,
            "clean_machine": False,
            "private_python": None,
            "user_environments": [userenvs.public(e) for e in envs],
        }
        return offer, envs

    monkeypatch.setattr(deprepair, "_preparation_offer", door)
    # 自动采用在租约内对选中的候选现量一次（#980 r4254586851）；`lab` 是假解释器，替身说「此刻仍满足」
    monkeypatch.setattr(userenvs, "evaluate", lambda cands, needed, unknown, **kw: [dict(entry)])
    resp = client.post("/api/engine/preparation", json={"id": "fig.pdf"})
    assert resp.status_code == 202, resp.get_json()
    plan = resp.get_json()["plan"]
    assert adopted == [userenvs.env_id(str(lab))], "改用发生了（尺子是活的）"
    assert plan["required_input"] is None, "改用之后什么都不缺，不再问"
    assert plan["environment"]["source"] == "project"
    body = _wait(client, plan["plan_id"])
    result = body["result"]
    assert result["error"] is None, result["error"]
    assert result["status"] == preparation.STATUS_READY
    assert fake_pool["build_calls"] == 1
    assert str(lab) not in json.dumps(body), "公开投影不带用户环境的路径"


# ---- 自动采用用户自己的 Python 带来的派生授权：就地吸收（ADR 0107 §二修订，2026-10-22 用户裁决）----


def _grant(decided=False, implied=None, mode=None, at=None):
    return {
        "cwd_write": {"granted": mode is not None, "granted_at": at, "mode": mode},
        "decided": decided,
        "implied_by": implied,
    }


def test_implied_grant_absorbable_only_for_undecided_to_user_interpreter_default(
    tmp_path, monkeypatch
):
    from tavotto.engine import workdir

    root = _project(tmp_path, "p")
    monkeypatch.setattr(workdir, "_user_interpreter_probe", lambda r: True)
    undecided = _grant()
    derived = _grant(implied="user_interpreter", mode="project")
    assert workdir.grant_for(str(root)) == derived
    assert preparation.implied_grant_absorbable(str(root), undecided, derived)
    # 反例：用户显式授权过 / 计划时已派生 / 计划时决定过沙盒 → 不是「从未表态」，不吸收
    for old in (
        _grant(decided=True, mode="project", at=1.0),
        _grant(decided=True),
        _grant(implied="user_interpreter", mode="project"),
    ):
        assert not preparation.implied_grant_absorbable(str(root), old, derived)
    # 反例：新授权不是派生默认（比如项目根、或带了点头时刻）→ 不吸收
    for new in (
        _grant(decided=True, mode="project_root", at=2.0),
        _grant(implied="user_interpreter", mode="project_root"),
        _grant(mode="project", at=3.0),
        undecided,
    ):
        assert not preparation.implied_grant_absorbable(str(root), undecided, new)
    # 反例：这期间有人设了工作目录 → 即使 new 恰好长得像派生，也不吸收
    workdir.set_mode(str(root), "sandbox")
    assert not preparation.implied_grant_absorbable(str(root), undecided, derived)


def test_implied_grant_absorbable_for_the_runtime_evidence_default_too(tmp_path, monkeypatch):
    """ADR 0047 修订：沙盒里那一次的运行时证据派生出的脚本目录默认，与用户自己的 Python 同一种吸收。"""
    from tavotto.engine import workdir

    root = _project(tmp_path, "p")
    monkeypatch.setattr(workdir, "_user_interpreter_probe", lambda r: False)
    undecided = _grant()
    assert workdir.adopt_runtime_evidence(str(root), {"source": "runtime"})
    derived = _grant(implied="runtime_evidence", mode="project")
    assert workdir.grant_for(str(root)) == derived
    assert preparation.implied_grant_absorbable(str(root), undecided, derived)
    # 理由对不上此刻的世界（说是用户 Python、实际是运行时证据）→ 不吸收
    assert not preparation.implied_grant_absorbable(
        str(root), undecided, _grant(implied="user_interpreter", mode="project")
    )
    workdir.set_mode(str(root), "sandbox")
    assert not preparation.implied_grant_absorbable(str(root), undecided, derived)


def _adopt_during_run(monkeypatch, root, *, explicit: str | None = None):
    """替身：执行线程里的「检测并采用」把项目切成用户自己的 Python（探针变真）；`explicit` 给了就是
    『采用的同时用户（别的会话）也设了这一档』——授权变化不再只是派生默认。"""
    from tavotto.engine import deprepair, workdir

    state = {"adopted": False}

    def decide(project_root, script, **_k):
        if not state["adopted"]:
            state["adopted"] = True
            monkeypatch.setattr(workdir, "_user_interpreter_probe", lambda r: True)
            if explicit is not None:
                workdir.set_mode(str(root), explicit)
            return engine_pool.EnvironmentDecision(adopted={"path": "x"})
        return engine_pool.EnvironmentDecision(adopted=None)

    monkeypatch.setattr(deprepair, "decide_environment_pinned", decide)
    return state


def test_auto_adoption_absorbs_the_implied_grant_and_runs_on(
    client, tmp_path, fake_pool, monkeypatch
):
    root = _project(tmp_path, "p")
    _open(client, root)
    hold = threading.Event()
    monkeypatch.setattr(engine_pool, "peek", lambda script, root, **k: hold.wait(30) and None)
    resp = client.post("/api/engine/preparation", json={"id": "fig.pdf"})
    plan = resp.get_json()["plan"]
    assert plan["grant"]["cwd_write"]["granted"] is False and plan["grant"]["implied_by"] is None
    state = _adopt_during_run(monkeypatch, root)
    hold.set()
    body = _wait(client, plan["plan_id"])
    assert state["adopted"]
    assert body["result"]["status"] == preparation.STATUS_READY, body["result"]
    assert fake_pool["build_calls"] == 1
    # 计划里的授权被更新为派生授权（与手动点同一个环境得到的一字不差），不是用户点头的授权
    grant = body["plan"]["grant"]
    assert grant == _grant(implied="user_interpreter", mode="project")
    assert grant["cwd_write"]["granted_at"] is None
    # 审计：trace 的 check 阶段记着这次吸收
    facts = [
        e.get("facts", {})
        for e in body["result"]["trace"]["events"]
        if e["phase"] == "check" and "grant_absorbed" in e.get("facts", {})
    ]
    assert facts == [{"grant_absorbed": "user_interpreter", "grant_mode": "project"}]


def test_auto_adoption_does_not_absorb_a_grant_the_user_also_set(
    client, tmp_path, fake_pool, monkeypatch
):
    """负对照：采用的同时用户设了授权（别的会话 / 改了设置）→ 授权变化不再只是派生默认，照旧 grant_changed。"""
    root = _project(tmp_path, "p")
    _open(client, root)
    hold = threading.Event()
    monkeypatch.setattr(engine_pool, "peek", lambda script, root, **k: hold.wait(30) and None)
    resp = client.post("/api/engine/preparation", json={"id": "fig.pdf"})
    plan = resp.get_json()["plan"]
    _adopt_during_run(monkeypatch, root, explicit="project_root")
    hold.set()
    body = _wait(client, plan["plan_id"])
    assert body["result"]["status"] == preparation.STATUS_ERROR
    assert body["result"]["error"]["reason"] == preparation.STALE_GRANT
    assert fake_pool["build_calls"] == 0
