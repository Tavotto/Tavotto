"""T09b：旧试运行路径的两条收尾——**假 pool**（不起 worker）。

* **`/api/registry/probe/cancel` 按 owner 只退役本任务**（ADR 0116 §三，与准备会话的取消同一条规则）：杀的是这次试运行
  自己取到、自己建的那条会话（`expected_worker`）；池键上此刻是别人的会话（渲染路在试运行换入口之间起的同键会话）时
  一根手指不碰；取到的是别人正在用的同键会话（`owned is False`）时只停自己的等待意图，不杀；取消比「取到会话」早到时只立
  标志，取到那一刻按同一规则处理。开关关闭时素材库 / 接入中心仍走这条路，所以修在这里而不是随旧路径退役。
* **无参数运行整条替换注册表 stems 的可恢复提示**（T03 已知缺口）：登记时把这次替换掉的旧图名（`unlinked_stems`）如实
  带回——试运行响应与准备会话报告同一口径；带运行配置的执行是并入，不替换任何东西。不改注册表文件格式。
"""

# ruff: noqa: F811 — 夹具（client / fake_pool / sessions）从兄弟文件导入复用，参数名与导入名相同
from __future__ import annotations

import json
import random
import sys
import threading
import time
from pathlib import Path

import pytest

from tavotto import app as m
from tavotto.engine import pool as engine_pool, probe as engine_probe
from test_preparation_api import _FakeWorker, _open, _project, client, fake_pool  # noqa: F401
from test_preparation_session import _act, _action, _create, _get, sessions  # noqa: F401


def _registry(root: Path) -> dict:
    return json.loads((root / "tavotto_registry.json").read_text(encoding="utf-8"))


def _write_registry(root: Path, stems: list[str]) -> None:
    (root / "tavotto_registry.json").write_text(
        json.dumps(
            {
                "version": 1,
                "scripts": {"fig.py": {"entry": "__main__", "cost": "light", "stems": stems}},
            }
        ),
        encoding="utf-8",
    )


def _captured_before(root: Path, stem: str, tmp_path: Path, run_config: str = "") -> None:
    """让 `stem` 有「此前真被某次执行捕获过」的证据：与 `app._materialize_runtime` 同一个函数物化进 runtime cache。"""
    from tavotto.engine import figcapture, runtimeasset

    svg = tmp_path / f"{stem}.svg"
    svg.write_text("<svg xmlns='http://www.w3.org/2000/svg'/>", encoding="utf-8")
    asset_id = figcapture.runtime_asset_id("fig.py", stem, run_config)
    assert runtimeasset.materialize(
        root, {"asset_id": asset_id, "script": "fig.py", "stem": stem}, svg
    )


# ===================================================================== 一、替换掉的旧图名
def test_a_bare_run_reports_the_stems_it_replaced(tmp_path):
    root = _project(tmp_path, "p")
    # `fig_scaled` 只在带 `--scale` 时才产出（T03 那条缺口的形状），而且此前真的被捕获过
    _write_registry(root, ["fig", "fig_scaled"])
    _captured_before(root, "fig_scaled", tmp_path)
    got = engine_probe.register_probed(
        root,
        "fig.py",
        {"script": "fig.py", "entry": "__main__", "stems": ["fig"], "descriptors": []},
    )
    assert got["registered"] is True
    assert got["unlinked_stems"] == ["fig_scaled"]
    assert _registry(root)["scripts"]["fig.py"]["stems"] == ["fig"]  # 行为不变：仍是整条替换


def test_a_registered_name_that_was_never_captured_is_not_reported(tmp_path):
    """T11：打开项目时的静态扫描会把字面量 savefig 的图名先登记上；条件分支里那张从没产出过。第一次无参数运行替换掉它时
    不能说「此前带其他参数生成的……已不再关联」——它从来没有生成过（真 worker 复现见
    `test_foundation_script_first_run.py::test_a_bare_run_on_a_hot_session_still_says_which_figures_it_unlinked`）。"""
    root = _project(tmp_path, "p")
    _write_registry(root, ["fig", "fig_scaled"])
    got = engine_probe.register_probed(
        root,
        "fig.py",
        {"script": "fig.py", "entry": "__main__", "stems": ["fig"], "descriptors": []},
    )
    assert got["registered"] is True and "unlinked_stems" not in got
    assert _registry(root)["scripts"]["fig.py"]["stems"] == ["fig"]  # 替换语义不变


def _corrupt_run_configs(root: Path, *, newer: bool = False) -> None:
    """让这个项目的运行配置登记文件读不出（截断）或来自新版本——`configs_of` 会抛 RunConfigError。"""
    from tavotto.engine import runconfig

    path = runconfig.store_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"version": 999, "configs": {}, "defaults": {}})
        if newer
        else '{"version": 1, "conf',
        encoding="utf-8",
    )


@pytest.mark.parametrize("newer", [False, True])
def test_unreadable_run_configs_do_not_fail_registration_after_the_registry_moved(tmp_path, newer):
    """r4220769153：无参数运行替换旧图名时，运行配置文件坏了 / 来自新版本——证据判断不得炸在注册表已改写之后。
    读不出配置时素材清单整个报 run_config_unreadable，所以连无参数那份 cache 也不算证据（r4232390785）：
    登记照常完成，且不声称「已不再关联」（读不出就什么都不说，宁可少说）。"""
    root = _project(tmp_path, "p")
    _write_registry(root, ["fig", "fig_old", "fig_never"])
    _captured_before(root, "fig_old", tmp_path)
    _corrupt_run_configs(root, newer=newer)
    got = engine_probe.register_probed(
        root,
        "fig.py",
        {"script": "fig.py", "entry": "__main__", "stems": ["fig"], "descriptors": []},
    )
    assert got["registered"] is True and "error" not in got
    assert "unlinked_stems" not in got
    assert _registry(root)["scripts"]["fig.py"]["stems"] == ["fig"]


def test_a_failing_evidence_check_leaves_the_registry_bytes_untouched(tmp_path, monkeypatch):
    """r4220769153：证据在注册表提交之前算完——它无论怎么失败，注册表文件字节都不变。"""
    root = _project(tmp_path, "p")
    _write_registry(root, ["fig", "fig_old"])
    before = (root / "tavotto_registry.json").read_bytes()

    def boom(*_a, **_k):
        raise RuntimeError("evidence failed")

    monkeypatch.setattr(engine_probe, "captured_stems", boom)
    with pytest.raises(RuntimeError):
        engine_probe.register_probed(
            root,
            "fig.py",
            {"script": "fig.py", "entry": "__main__", "stems": ["fig"], "descriptors": []},
        )
    assert (root / "tavotto_registry.json").read_bytes() == before


def test_a_run_with_a_configuration_merges_and_replaces_nothing(tmp_path):
    root = _project(tmp_path, "p")
    _write_registry(root, ["fig", "fig_scaled"])
    got = engine_probe.register_probed(
        root,
        "fig.py",
        {
            "script": "fig.py",
            "entry": "__main__",
            "stems": ["fig_other"],
            "descriptors": [],
            "run_config": "rc-1",
        },
    )
    assert got["registered"] is True
    assert "unlinked_stems" not in got
    assert _registry(root)["scripts"]["fig.py"]["stems"] == ["fig", "fig_other", "fig_scaled"]


def test_a_bare_run_that_reproduces_every_stem_reports_nothing(tmp_path):
    root = _project(tmp_path, "p")
    _write_registry(root, ["fig"])
    got = engine_probe.register_probed(
        root,
        "fig.py",
        {"script": "fig.py", "entry": "__main__", "stems": ["fig"], "descriptors": []},
    )
    assert got["registered"] is True and "unlinked_stems" not in got


def test_the_session_report_names_the_stems_a_bare_run_replaced(
    client, tmp_path, fake_pool, sessions
):
    root = _project(tmp_path, "p")
    _open(client, root)
    _write_registry(root, ["fig", "fig_scaled"])
    _captured_before(root, "fig_scaled", tmp_path)
    report = _create(client, {"script": "fig.py"}).get_json()
    assert report["unlinked_stems"] == []
    sid = report["session_id"]
    assert _act(client, sid, _action(report, "run")["id"], 1).status_code == 202
    deadline = time.time() + 10
    while (final := _get(client, sid).get_json())["phase"] == "running":
        assert time.time() < deadline, final
        time.sleep(0.02)
    assert final["phase"] == "completed", final
    assert final["unlinked_stems"] == ["fig_scaled"]
    assert _registry(root)["scripts"]["fig.py"]["stems"] == ["fig"]


# ===================================================================== 二、试运行的取消按 owner
class _Worker:
    def __init__(self, name: str):
        self.name = name
        self.killed = threading.Event()

    def force_kill(self) -> None:
        self.killed.set()


@pytest.fixture
def probe_pool(monkeypatch):
    """可控的试运行池：`build` 取到会话之后先过 `before_build`（与真 pool 同一时刻），再卡在闸门上。

    `owned` = `pool.acquired_here` 的回答；`pool_worker` = 取消那一刻池键上的会话（`force_cancel(expected_worker=…)`
    只有与它相同才杀）。"""
    box = {
        "owned": True,
        "mine": _Worker("probe"),
        "pool_worker": None,
        "force_cancel": [],
        "taking": threading.Event(),  # 清掉 = 卡在「取会话之前」
        "at_take": threading.Event(),  # build 已进入、正站在「取会话」门口（早于它的取消不会有会话可关）
        "gate": threading.Event(),  # 清掉 = 卡在 build 里
        "entered": threading.Event(),  # 取到会话、过了 before_build、正卡在 build 里
    }
    box["pool_worker"] = box["mine"]
    box["taking"].set()

    def build(script, root, entry, *, before_build=None, **kw):
        box["at_take"].set()
        box["taking"].wait(timeout=30)
        worker = box["mine"]
        if before_build is not None:
            before_build(worker)
        box["entered"].set()
        box["gate"].wait(timeout=30)
        if worker.killed.is_set():
            raise engine_pool.WorkerError("worker 被关掉", code="worker_crashed")
        return worker, {
            "stems": {"fig": {"size_mm": [50, 25], "source": "savefig"}},
            "descriptors": [{"stem": "fig", "script": "fig.py"}],
        }

    def force_cancel(script, root, *, expected_worker=None, **kw):
        box["force_cancel"].append(expected_worker)
        if expected_worker is not None and expected_worker is not box["pool_worker"]:
            return False
        target = box["pool_worker"]
        if target is not None:
            target.killed.set()
        box["gate"].set()
        return True

    monkeypatch.setattr(engine_pool, "build", build)
    # raising=False：修前的代码上没有这个函数——用例照样跑到行为断言上（修前红是行为红，不是缺属性）
    monkeypatch.setattr(engine_pool, "acquired_here", lambda worker: box["owned"], raising=False)
    monkeypatch.setattr(engine_pool, "force_cancel", force_cancel)
    monkeypatch.setattr(engine_pool, "invalidate", lambda *a, **kw: None)
    monkeypatch.setattr(m, "_materialize_runtime", lambda *a, **kw: None)
    return box


def _start_probe(client) -> tuple[threading.Thread, dict]:
    done: dict = {}

    def go():
        resp = client.post("/api/registry/probe", json={"script": "fig.py"})
        done["status"] = resp.status_code
        done["json"] = resp.get_json()

    th = threading.Thread(target=go, daemon=True)
    th.start()
    return th, done


def _wait_entered(box: dict, timeout: float = 5.0) -> None:
    """等到试运行已经取到会话、正卡在 build 里（「运行中」那条路，不是「取到会话之前」）。"""
    assert box["entered"].wait(timeout), "试运行一直没有取到会话"


def _wait_at_take(box: dict, pj: str, timeout: float = 5.0) -> None:
    """等到试运行已登记、且 build 正站在「取会话」门口。

    只等 `_PROBES` 登记不够：取消若赶在探测线程走到 entry 循环首句 `cancelled()` 之前，探测直接返回取消、
    根本没取过会话——没有会话可关，`force_cancel` 为空是对的（高负载下偶发红的根因）。"""
    deadline = time.time() + timeout
    while (pj, "fig.py") not in m._PROBES:
        assert time.time() < deadline
        time.sleep(0.01)
    assert box["at_take"].wait(timeout), "试运行一直没有走到取会话"


def _cancel(client) -> dict:
    resp = client.post("/api/registry/probe/cancel", json={"script": "fig.py"})
    assert resp.status_code == 200
    return resp.get_json()


def test_cancelling_a_probe_kills_only_the_session_it_created(client, tmp_path, probe_pool):
    root = _project(tmp_path, "p")
    pj = _open(client, root)
    probe_pool["gate"].clear()
    th, done = _start_probe(client)
    _wait_entered(probe_pool)
    assert m._PROBE_OWNERS[(pj, "fig.py")] == (probe_pool["mine"], True)
    assert _cancel(client)["cancelling"] is True
    th.join(timeout=5)  # 闸门要 30 s 才自己放开：5 s 内返回只能是取消当场杀的
    assert not th.is_alive()
    assert done["json"]["error"]["code"] == "execution_cancelled"
    assert probe_pool["force_cancel"] == [
        probe_pool["mine"]
    ]  # 按 expected_worker，不是池键上的随便哪条


def test_cancelling_never_kills_a_replacement_someone_else_put_under_the_same_key(
    client, tmp_path, probe_pool
):
    """试运行换入口之间渲染路在同一个池键上起了自己的会话：取消只杀试运行自己那条（已经离开池），替换者不碰。"""
    root = _project(tmp_path, "p")
    _open(client, root)
    probe_pool["gate"].clear()
    th, done = _start_probe(client)
    _wait_entered(probe_pool)
    render = _Worker("render")
    probe_pool["pool_worker"] = render  # 池键上此刻是渲染路的会话
    assert _cancel(client)["cancelling"] is True
    assert probe_pool["mine"].killed.is_set()  # 自己那条直接杀
    probe_pool["gate"].set()  # 被杀的 build 返回
    th.join(timeout=5)
    assert not th.is_alive()
    assert done["json"]["error"]["code"] == "execution_cancelled"
    assert not render.killed.is_set(), "取消杀掉了渲染路的会话"


def test_a_probe_waiting_on_someone_elses_session_does_not_kill_it(client, tmp_path, probe_pool):
    root = _project(tmp_path, "p")
    _open(client, root)
    probe_pool["owned"] = False  # 取到的是渲染路正在用的同键会话
    probe_pool["gate"].clear()
    th, done = _start_probe(client)
    _wait_entered(probe_pool)
    assert _cancel(client)["cancelling"] is True
    assert probe_pool["force_cancel"] == []
    assert not probe_pool["mine"].killed.is_set(), "取消杀掉了别人的会话"
    probe_pool["gate"].set()  # 别人的 build 自己跑完
    th.join(timeout=5)
    assert not th.is_alive() and done["status"] == 200
    # 共享 build 跑完之后本次试运行也不能当成功返回：取消了就是取消，不登记、不替换注册表 stem
    assert done["json"]["error"]["code"] == "execution_cancelled"
    assert not done["json"].get("registered"), "被取消的试运行仍登记了 stem"


def test_a_cancel_before_the_session_is_taken_spares_a_shared_session(client, tmp_path, probe_pool):
    root = _project(tmp_path, "p")
    pj = _open(client, root)
    probe_pool["owned"] = False
    probe_pool["taking"].clear()  # 还在取会话（解析解释器 / 等池锁）
    th, done = _start_probe(client)
    _wait_at_take(probe_pool, pj)
    assert _cancel(client)["cancelling"] is True
    assert probe_pool["force_cancel"] == []  # 还没取到会话：只立标志
    probe_pool["taking"].set()
    th.join(timeout=5)
    assert not th.is_alive()
    assert done["json"]["error"]["code"] == "execution_cancelled"
    assert probe_pool["force_cancel"] == [] and not probe_pool["mine"].killed.is_set()


def test_a_cancel_before_the_session_is_taken_closes_a_session_it_creates(
    client, tmp_path, probe_pool
):
    root = _project(tmp_path, "p")
    pj = _open(client, root)
    probe_pool["taking"].clear()
    th, done = _start_probe(client)
    _wait_at_take(probe_pool, pj)
    assert _cancel(client)["cancelling"] is True
    probe_pool["taking"].set()
    th.join(timeout=5)
    assert not th.is_alive()
    assert done["json"]["error"]["code"] == "execution_cancelled"
    assert probe_pool["force_cancel"] == [probe_pool["mine"]]


def test_a_cancel_before_the_probe_reaches_the_entry_loop_never_takes_a_session(
    client, tmp_path, probe_pool, monkeypatch
):
    """取消赶在探测线程走到 entry 循环之前：直接返回取消，没取过会话，也就没有 `force_cancel`（确定性复现原先的偶发红）。"""
    root = _project(tmp_path, "p")
    pj = _open(client, root)
    parked, release = threading.Event(), threading.Event()

    def parked_candidates(*a, **kw):
        parked.set()
        release.wait(timeout=30)
        return ["fig.py"]

    monkeypatch.setattr(engine_probe, "entry_candidates", parked_candidates)
    th, done = _start_probe(client)
    assert parked.wait(5)
    assert (pj, "fig.py") in m._PROBES
    assert _cancel(client)["cancelling"] is True
    release.set()
    th.join(timeout=5)
    assert not th.is_alive()
    assert done["json"]["error"]["code"] == "execution_cancelled"
    assert not probe_pool["at_take"].is_set()
    assert probe_pool["force_cancel"] == [] and not probe_pool["mine"].killed.is_set()


def test_acquired_here_answers_only_for_this_threads_last_acquisition(monkeypatch, tmp_path):
    """`pool.acquired_here` 只回答「本线程最近一次 acquire 取到的就是它」：别的会话 / 别的线程一律说不清（None）。"""
    a, b = object(), object()
    engine_pool._last_acquired.result = (a, True)
    assert engine_pool.acquired_here(a) is True
    assert engine_pool.acquired_here(b) is None
    seen: list = []
    th = threading.Thread(target=lambda: seen.append(engine_pool.acquired_here(a)))
    th.start()
    th.join()
    assert seen == [None]
    engine_pool._last_acquired.result = (a, False)
    assert engine_pool.acquired_here(a) is False
    del engine_pool._last_acquired.result


def test_acquire_records_whether_this_call_created_the_session(monkeypatch, tmp_path):
    """真 `acquire()` 把 `(worker, created)` 记进本线程：第一次新建 → True，第二次复用同一条 → False。"""

    class _W:
        entry = "main"
        python = "/envs/p/bin/python"
        last_used = 0.0
        build_failed = False

        def alive(self):
            return True

    monkeypatch.setattr(engine_pool, "_workers", {})
    monkeypatch.setattr(engine_pool, "ENVIRONMENT_DECIDERS", [])
    monkeypatch.setattr(
        engine_pool, "resolve_worker_python", lambda *a, **k: ("/envs/p/bin/python", "system")
    )
    monkeypatch.setattr(engine_pool, "_new_worker", lambda *a, **k: _W())
    monkeypatch.setattr(engine_pool, "_remap_current", lambda *a, **k: True)
    monkeypatch.setattr(engine_pool, "_schedule_prune", lambda: None)
    first, created = engine_pool.acquire("fig.py", str(tmp_path), "main")
    assert created is True and engine_pool.acquired_here(first) is True
    again, created = engine_pool.acquire("fig.py", str(tmp_path), "main")
    assert again is first and created is False
    assert engine_pool.acquired_here(first) is False


# ===================================================================== 三、取消与取会话的交错（T11 压测）
def _wait_set(event) -> bool:
    """等到事件置位，或真的等满 `_STEP_WAIT`。

    macOS 上限时的 `Event.wait` 会提前返回：2026-12-27 合并组记到上限 60 s、实等 0.001 s、门未置位
    （12-17 / 12-22 两次同一现象），所以没到点就接着等，不把提前返回当超时。
    """
    deadline = time.monotonic() + _STEP_WAIT
    while not event.wait(max(0.0, deadline - time.monotonic())):
        if time.monotonic() >= deadline:
            return event.is_set()
    return True


def test_a_wait_that_returns_early_is_not_a_timeout():
    class _Early(threading.Event):
        early = 3

        def wait(self, timeout=None):
            if self.early:
                self.early -= 1
                return False
            self.set()
            return super().wait(timeout)

    event = _Early()
    assert _wait_set(event) is True
    assert event.early == 0


@pytest.fixture
def jittery_pool(monkeypatch):
    """取会话前后随机停顿。自有会话等本轮取消请求返回，共享会话可以自然跑完。"""
    box: dict = {
        "owned": True,
        "workers": [],
        "force_cancel": [],
        "entered": threading.Event(),
        "cancel_done": threading.Event(),
        "timed_out": False,
    }

    def build(script, root, entry, *, before_build=None, **kw):
        time.sleep(random.uniform(0, 0.002))
        worker = _Worker(f"probe-{len(box['workers'])}")
        box["workers"].append(worker)
        box["current"] = worker
        if before_build is not None:
            before_build(worker)
        time.sleep(random.uniform(0, 0.001))
        if box["owned"]:
            box["entered"].set()
            gate = box["cancel_done"]
            started, wall = time.monotonic(), time.time()
            if not _wait_set(gate):
                # 探测可能把异常转成取消响应，主线程也要检查超时。
                # 失败时记下实际等了多久、门此刻的状态。
                box["timed_out"] = (
                    f"上限 {_STEP_WAIT}s，单调钟实等 {time.monotonic() - started:.3f}s，"
                    f"墙钟实等 {time.time() - wall:.3f}s，返回后 is_set={gate.is_set()}，"
                    f"仍是本轮的门={gate is box['cancel_done']}，Python {sys.version.split()[0]}"
                )
                raise AssertionError(f"等待取消请求返回超时（{box['timed_out']}）")
            if not worker.killed.is_set():
                raise AssertionError("取消返回后自有会话仍在运行")
        else:
            worker.killed.wait(0.05)
        if worker.killed.is_set():
            raise engine_pool.WorkerError("worker 被关掉", code="worker_crashed")
        return worker, {
            "stems": {"fig": {"size_mm": [50, 25], "source": "savefig"}},
            "descriptors": [{"stem": "fig", "script": "fig.py"}],
        }

    def force_cancel(script, root, *, expected_worker=None, **kw):
        box["force_cancel"].append(expected_worker)
        if expected_worker is None or expected_worker is not box.get("current"):
            return False
        expected_worker.killed.set()
        return True

    monkeypatch.setattr(engine_pool, "build", build)
    monkeypatch.setattr(engine_pool, "acquired_here", lambda worker: box["owned"])
    monkeypatch.setattr(engine_pool, "force_cancel", force_cancel)
    monkeypatch.setattr(engine_pool, "invalidate", lambda *a, **kw: None)
    monkeypatch.setattr(m, "_materialize_runtime", lambda *a, **kw: None)
    old = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)  # 线程切换尽量频繁：交错点更分散
    yield box
    sys.setswitchinterval(old)
    assert not box["timed_out"], f"等待取消请求返回超时（{box['timed_out']}）"


def _cancel_and_release(client, box):
    try:
        return _cancel(client)
    finally:
        box["cancel_done"].set()


def _race_once(client, pj: str, box: dict) -> dict:
    box["cancel_done"] = threading.Event()
    box["entered"].clear()
    th, done = _start_probe(client)
    deadline = time.monotonic() + _STEP_WAIT
    while (pj, "fig.py") not in m._PROBES and th.is_alive():
        assert time.monotonic() < deadline, "等待试运行登记超时"
        time.sleep(0.0005)
    time.sleep(random.uniform(0, 0.003))
    landed = _cancel_and_release(client, box)["cancelling"]
    th.join(timeout=_STEP_WAIT)
    assert not th.is_alive(), "取消后试运行未退出"
    return {"landed": landed, **done}


def _assert_cancelled(out: dict, context: str) -> None:
    body = out.get("json")
    detail = f"{context}, HTTP {out.get('status')}, 响应={body!r}"
    assert out.get("status") == 200 and isinstance(body, dict), detail
    error = body.get("error")
    assert isinstance(error, dict), detail
    assert error.get("code") == "execution_cancelled", detail


def test_owned_probe_waits_for_cancel_after_entering_build(client, tmp_path, jittery_pool):
    """自有会话进入执行后才发取消，等待期间不能自行返回成功。"""
    pj = _open(client, _project(tmp_path, "p"))
    th, done = _start_probe(client)
    assert _wait_set(jittery_pool["entered"]), "自有会话一直没进入 build"
    worker = jittery_pool["workers"][-1]
    assert th.is_alive() and not done
    assert not worker.killed.is_set()
    assert (pj, "fig.py") in m._PROBE_OWNERS
    cancel = _cancel_and_release(client, jittery_pool)
    th.join(_STEP_WAIT)
    assert not th.is_alive()
    assert cancel["cancelling"] is True
    _assert_cancelled(done, "进入执行后取消")
    assert jittery_pool["force_cancel"] == [worker]
    assert worker.killed.is_set()
    assert (pj, "fig.py") not in m._PROBE_OWNERS


@pytest.mark.parametrize("seed", [11, 23])
def test_cancel_and_taking_the_session_interleaved_never_lose_the_cancel_or_kill_a_stranger(
    client, tmp_path, jittery_pool, seed
):
    """T09b 留下的复核：取消端点「先置标志、再读所有权」与试运行「先记所有权、再看标志」在任意交错下，
    ① 自己建的会话：登记了的取消必须返回 `execution_cancelled`，且只杀本轮新建的会话；
    ② 别人的会话（`owned is False`）：一次都不杀。随机交错 × 2 个种子；不是证明，是把窄窗口反复撞几百次。"""
    random.seed(seed)
    root = _project(tmp_path, "p")
    pj = _open(client, root)
    for i in range(150):
        jittery_pool["owned"] = True
        before = len(jittery_pool["workers"])
        out = _race_once(client, pj, jittery_pool)
        context = f"种子={seed}, 轮次={i}"
        assert out["landed"] is True, (context, out)
        _assert_cancelled(out, context)
        new = jittery_pool["workers"][before:]  # 取消早于进入入口循环时一条会话都不取（空）
        assert all(w.killed.is_set() for w in new), context
        assert all(w in new for w in jittery_pool["force_cancel"]), context
        jittery_pool["force_cancel"].clear()
        assert (pj, "fig.py") not in m._PROBE_OWNERS
    for i in range(100):
        jittery_pool["owned"] = False
        before = len(jittery_pool["workers"])
        out = _race_once(client, pj, jittery_pool)
        assert jittery_pool["force_cancel"] == [], i
        assert not any(w.killed.is_set() for w in jittery_pool["workers"][before:]), i
        assert out["status"] == 200, i


#: 确定性交错里每一步「等对方走到」的上限。这些是 Event 等待，对方到了就立刻返回，上限只在真卡死时才用得上；
#: 之前写死 5 s——慢 runner 整机停顿（macOS 合并组上单条 setup 38 s）超过它，就把「机器卡了」报成「交错坏了」。
_STEP_WAIT = 60.0


class _SteppedLock:
    """`app._PROBES_LOCK` 的替身：在**指定的那一次** `with` 之后 / 之前停住，把两条线程摆成某一种确定的交错。

    按调用它的函数名认是哪一处（`api_registry_probe_cancel` 第 2 次 = 读所有权那一处；`note_owner` = 试运行记所有权那一处），
    不按次数猜别人的线程。真锁照常互斥；停的那一下在锁外。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.cancel_entries = 0
        self.after_cancel_read: threading.Event | None = None  # 取消读完所有权、放锁之后等它
        self.before_note: threading.Event | None = None  # 试运行记所有权、拿锁之前等它
        self.cancel_read_done = threading.Event()

    def __enter__(self):
        caller = sys._getframe(1).f_code.co_name
        if caller == "note_owner" and self.before_note is not None:
            assert _wait_set(self.before_note), "取消一直没走完"
        self._lock.acquire()
        return self

    def __exit__(self, *exc):
        self._lock.release()
        if sys._getframe(1).f_code.co_name == "api_registry_probe_cancel":
            self.cancel_entries += 1
            if self.cancel_entries == 2:
                self.cancel_read_done.set()
                if self.after_cancel_read is not None:
                    assert _wait_set(self.after_cancel_read), "试运行一直没过取会话那一步"
        return False


def _stepped(monkeypatch, jittery_pool) -> _SteppedLock:
    lock = _SteppedLock()
    monkeypatch.setattr(m, "_PROBES_LOCK", lock)
    return lock


def test_a_cancel_that_reads_the_owner_before_the_probe_records_it_is_still_seen(
    client, tmp_path, jittery_pool, monkeypatch
):
    """确定性的交错 ①：取消端点读所有权（此刻还没有）之后、试运行才记所有权并看标志。取消端点「先置标志」，所以试运行
    看标志时一定看得见，自己收掉会话——反过来（先读所有权、后置标志）这一种交错里两边都看不见对方，会话一直跑。"""
    root = _project(tmp_path, "p")
    pj = _open(client, root)
    lock = _stepped(monkeypatch, jittery_pool)
    entered = threading.Event()
    taking = threading.Event()
    checked = threading.Event()
    real_build = engine_pool.build

    def build(script, root_, entry, *, before_build=None, **kw):
        entered.set()
        assert _wait_set(taking)

        def gated(worker):
            try:
                before_build(worker)
            finally:
                checked.set()

        return real_build(script, root_, entry, before_build=gated, **kw)

    monkeypatch.setattr(engine_pool, "build", build)
    lock.after_cancel_read = checked
    th, done = _start_probe(client)
    # 要等试运行**已经进到 build、停在 taking 上**，再放取消出去——只等它登记进 _PROBES 不够：
    # 试运行在调 build 之前先看一次取消标志（probe.py 的 entry 循环），慢 runner 上取消先到，
    # 试运行就正确地提前退出、根本不进 build，checked 永远不置，取消端点里注入的等待 60 s 后冒成 500
    # （11-25 macOS run 45673762570）。那是测试没把它要的交错排出来，不是取消丢了。
    assert _wait_set(entered), "试运行一直没进到 build"
    assert (pj, "fig.py") in m._PROBES
    canceller = threading.Thread(
        target=lambda: done.update(cancel=_cancel_and_release(client, jittery_pool))
    )
    canceller.start()
    assert _wait_set(lock.cancel_read_done)
    taking.set()  # 取消已读完所有权（还没有）：现在才让试运行去取会话、记所有权、看标志
    canceller.join(_STEP_WAIT)
    th.join(_STEP_WAIT)
    assert not th.is_alive()
    assert done["cancel"]["cancelling"] is True
    _assert_cancelled(done, "记录所有权前取消")
    assert jittery_pool["workers"][-1].killed.is_set()


def test_a_probe_that_looks_at_the_flag_before_recording_its_owner_is_still_cancelled(
    client, tmp_path, jittery_pool, monkeypatch
):
    """确定性的交错 ②：试运行取到会话、记所有权之前，取消整条走完（置标志、读所有权=没有、不杀）。试运行「先记所有权、
    再看标志」，所以记完之后看标志一定看得见，自己收掉会话——反过来（先看标志、再记所有权）这一种交错里会话一直跑。"""
    root = _project(tmp_path, "p")
    _open(client, root)
    lock = _stepped(monkeypatch, jittery_pool)
    lock.before_note = lock.cancel_read_done
    th, done = _start_probe(client)
    deadline = time.time() + _STEP_WAIT
    while not jittery_pool["workers"]:
        assert time.time() < deadline  # 试运行已取到会话、停在记所有权之前
        time.sleep(0.005)
    done["cancel"] = _cancel_and_release(client, jittery_pool)
    th.join(_STEP_WAIT)
    assert not th.is_alive()
    assert done["cancel"]["cancelling"] is True
    _assert_cancelled(done, "记录所有权前取消")
    assert jittery_pool["workers"][-1].killed.is_set()


def test_registration_probes_cache_once_per_script_not_per_replaced_stem(tmp_path, monkeypatch):
    """#819 r4232302927：无参数重跑替换 N 个旧图名、项目里有 M 份运行配置——运行配置登记读一次、cache 目录列一次，
    元数据只读真存在的 cache；不是 N × (1+M) 次逐个探。"""
    from tavotto.engine import runconfig, runtimeasset

    root = _project(tmp_path, "p")
    old = [f"old{i}" for i in range(120)]
    _write_registry(root, ["fig", *old])
    cfgs = [runconfig.put(root, "fig.py", ["--n", str(i)]) for i in range(8)]
    _captured_before(root, "old7", tmp_path, cfgs[5].id)
    _captured_before(root, "old9", tmp_path)
    reads, metas, lists = [], [], []
    real_cfg, real_meta, real_list = (
        runconfig.executable_configs_of,
        runtimeasset.load_metadata,
        runtimeasset.cached_slugs,
    )
    monkeypatch.setattr(
        runconfig, "executable_configs_of", lambda *a, **k: reads.append(a) or real_cfg(*a, **k)
    )
    monkeypatch.setattr(
        runtimeasset, "load_metadata", lambda *a, **k: metas.append(a) or real_meta(*a, **k)
    )
    monkeypatch.setattr(
        runtimeasset, "cached_slugs", lambda *a, **k: lists.append(a) or real_list(*a, **k)
    )

    got = engine_probe.register_probed(
        root,
        "fig.py",
        {"script": "fig.py", "entry": "__main__", "stems": ["fig"], "descriptors": []},
    )

    assert got["registered"] is True
    assert got["unlinked_stems"] == ["old7", "old9"]
    assert len(reads) == 1 and len(lists) == 1
    assert len(metas) == 2  # 只读真存在的两份，与 120 × 9 无关


@pytest.mark.parametrize("bad_key", ["/abs/fig.py", "C:/x.py"])
def test_was_captured_treats_a_malformed_script_key_as_no_evidence(tmp_path, bad_key):
    """#819 r4232302913：`was_captured` / `captured_stems` 不让 `runtime_asset_id` 的 ValueError 漏出去。"""
    root = _project(tmp_path, "p")
    assert engine_probe.was_captured(root, bad_key, "x") is False
    assert engine_probe.captured_stems(root, bad_key, ["x", "y"]) == (set(), True)


# ---- #820 r4232425162：注册表 stem 先校验再探文件，默认不跟随且限于项目内 ----
HOSTILE_STEMS = [
    "\\\\attacker\\share\\probe",
    "//attacker/share/x",
    "/etc/x",
    "C:\\x",
    "C:x",
    "../outside",
    "a/../../b",
]


def test_linked_scripts_never_touches_a_path_outside_the_project_for_hostile_registry_stems(
    tmp_path, monkeypatch
):
    import os

    from tavotto.engine import probe as engine_probe

    root = tmp_path / "proj"
    root.mkdir()
    (tmp_path / "outside.pdf").write_bytes(b"x")  # `../outside` 若被拼接会命中它
    (root / "ok.pdf").write_bytes(b"x")
    touched: list[str] = []
    real_isfile, real_lstat = os.path.isfile, os.lstat
    me = threading.get_ident()  # 只记本线程的：项目副本的后台清理也会 lstat

    def spy_isfile(p, *a, **k):
        if threading.get_ident() == me:
            touched.append(os.fspath(p))
        return real_isfile(p, *a, **k)

    def spy_lstat(p, *a, **k):
        if threading.get_ident() == me:
            touched.append(os.fspath(p))
        return real_lstat(p, *a, **k)

    monkeypatch.setattr(os.path, "isfile", spy_isfile)
    monkeypatch.setattr(os, "lstat", spy_lstat)
    stems = {f"s{i}.py": [stem] for i, stem in enumerate(HOSTILE_STEMS)}
    stems["good.py"] = ["ok"]
    linked = engine_probe.linked_scripts(root, stems)
    assert linked == {"good.py"}  # 恶意 stem 的条目不关联
    base = os.path.normpath(str(root))
    assert touched, "好 stem 应当被探过"
    assert all(os.path.normpath(p).startswith(base + os.sep) for p in touched), touched
    assert not any("attacker" in p or "outside" in p for p in touched)


def test_find_original_artifact_rejects_hostile_stems_before_any_join(tmp_path):
    from tavotto.engine import figcapture

    seen: list[str] = []
    for stem in HOSTILE_STEMS:
        assert figcapture.find_original_artifact(str(tmp_path), stem, isfile=seen.append) is None
    assert seen == []
