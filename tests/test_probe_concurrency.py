"""首开环境决定里互不依赖的探测并发跑（`pool.run_probes_concurrently`）。

看护：
1. 首次（缓存未命中）并发：几个探测同时在跑（用栅栏证明，不量墙钟——慢 runner 上墙钟会抖）；
2. 结果与异常和串行逐项对得上（最靠前的失败优先、`CaptureDeferred` 原样抛出）；
3. 缓存命中 / 池锁被持 / `no_capture` 里：不起任何线程；
4. 子段 `probe_*_ms` 属于闭集、只在真探测时出现，并发线程里的也记进调用线程的分段表。
"""

from __future__ import annotations

import threading
import time

import pytest

from tavotto.engine import depplan, deprepair, launcher, pool, userenvs

NAP = 0.3
#: 栅栏等同伴的上限：并发时瞬间凑齐；串行时第一个等满这么久后 `BrokenBarrierError`，用例红
RENDEZVOUS_S = 10.0


@pytest.fixture
def no_threads(monkeypatch):
    """任何 `tavotto-probe` 线程被起都当场失败。"""
    real = threading.Thread.start

    def start(self, *a, **k):
        assert self.name != "tavotto-probe", "不该起探测线程"
        return real(self, *a, **k)

    monkeypatch.setattr(threading.Thread, "start", start)


def _nap(value):
    def fn():
        time.sleep(NAP)
        return value

    return fn


def _meet(barrier, value):
    def fn():
        barrier.wait()  # 三个都在跑才过得去：串行跑会在这里等满 RENDEZVOUS_S 后报错
        return value

    return fn


def test_runs_concurrently_and_keeps_order():
    barrier = threading.Barrier(3, timeout=RENDEZVOUS_S)
    got = pool.run_probes_concurrently(
        _meet(barrier, "a"), _meet(barrier, "b"), _meet(barrier, "c")
    )
    assert got == ("a", "b", "c")


def test_first_failure_in_order_wins_and_all_finish():
    ran = []

    def slow_ok():
        time.sleep(NAP)
        ran.append("slow")
        return 1

    def first():
        raise ValueError("first")

    def second():
        raise KeyError("second")

    with pytest.raises(ValueError):
        pool.run_probes_concurrently(first, second, slow_ok)
    assert ran == ["slow"]  # 全部跑完才抛，不留悬空线程
    with pytest.raises(KeyError):
        pool.run_probes_concurrently(slow_ok, second)


def test_capture_deferred_and_launcher_unavailable_propagate_unchanged():
    exc = launcher.CaptureDeferred("x")
    with pytest.raises(launcher.CaptureDeferred) as info:
        pool.run_probes_concurrently(lambda: 1, lambda: (_ for _ in ()).throw(exc))
    assert info.value is exc
    exc2 = launcher.LauncherUnavailable("y")
    with pytest.raises(launcher.LauncherUnavailable) as info:
        pool.run_probes_concurrently(lambda: (_ for _ in ()).throw(exc2), _nap(1))
    assert info.value is exc2


def test_serial_fallbacks_start_no_thread(no_threads):
    assert pool.run_probes_concurrently(lambda: 1) == (1,)
    with launcher.no_capture():
        assert pool.run_probes_concurrently(lambda: 1, lambda: 2) == (1, 2)
    with pool._lock:
        assert pool.run_probes_concurrently(lambda: 1, lambda: 2) == (1, 2)


def _managed_env(monkeypatch, *, facts_cached: bool, base_cached: bool, meet=None):
    """`meet` 给一个两方栅栏时，两个探测都要等到对方也在跑才返回（证明并发，不量时间）。"""
    wait = meet.wait if meet is not None else (lambda: time.sleep(NAP))
    monkeypatch.setattr(deprepair.managedenv, "python_of", lambda root: "")
    monkeypatch.setattr(depplan, "facts_cached", lambda py: facts_cached)
    monkeypatch.setattr(deprepair, "_base_python_cached", lambda: base_cached)
    monkeypatch.setattr(depplan, "target_facts", lambda py, use_cache=True: (wait(), "F")[1])
    monkeypatch.setattr(deprepair, "base_python", lambda: (wait(), "/base")[1])
    monkeypatch.setattr(depplan, "fresh_venv_facts", lambda base, **k: ("fresh", base))
    monkeypatch.setattr(depplan, "adapter_distributions", lambda: ())


def test_facts_and_base_python_probe_concurrently_on_first_miss(monkeypatch):
    meet = threading.Barrier(2, timeout=RENDEZVOUS_S)
    _managed_env(monkeypatch, facts_cached=False, base_cached=False, meet=meet)
    got = deprepair._facts_for_inner(deprepair.TARGET_MANAGED, "/py", "/root")
    assert got == ("F", ("fresh", "/base"), "/py")  # 与串行同一结果


def test_cache_hits_stay_serial_without_threads(monkeypatch, no_threads):
    _managed_env(monkeypatch, facts_cached=True, base_cached=False)
    assert deprepair._facts_for_inner(deprepair.TARGET_MANAGED, "/py", "/root")[0] == "F"
    _managed_env(monkeypatch, facts_cached=False, base_cached=True)
    assert deprepair._facts_for_inner(deprepair.TARGET_MANAGED, "/py", "/root")[0] == "F"
    # 非受管目标不问基础解释器：单个探测，没有可并发的
    _managed_env(monkeypatch, facts_cached=False, base_cached=False)
    got = deprepair._facts_for_inner("user_venv", "/py", "/root")
    assert got == ("F", None, "/py")


def test_facts_failure_wins_over_base_python(monkeypatch):
    _managed_env(monkeypatch, facts_cached=False, base_cached=False)

    def boom(py, use_cache=True):
        raise launcher.LauncherUnavailable("activation")

    monkeypatch.setattr(depplan, "target_facts", boom)
    with pytest.raises(deprepair.RepairError) as info:
        deprepair._facts_for(deprepair.TARGET_MANAGED, "/py", "/root")
    assert info.value.code == launcher.UNAVAILABLE_CODE


def _plan_env(monkeypatch, *, silent=True, needs_ask=True, meet=None):
    calls = []
    wait = meet.wait if meet is not None else (lambda: time.sleep(NAP))
    monkeypatch.setattr(deprepair.projectenv, "silent_adoption_enabled", lambda: silent)
    monkeypatch.setattr(userenvs, "login_shell_needs_ask", lambda: needs_ask)
    monkeypatch.setattr(userenvs, "login_shell_pythons", lambda: (wait(), calls.append("shell"))[0])
    monkeypatch.setattr(deprepair, "joint_plan_for", lambda root, script: (wait(), ("plan",))[1])
    return calls


def test_login_shell_warmed_concurrently_with_joint_plan(monkeypatch):
    calls = _plan_env(monkeypatch, meet=threading.Barrier(2, timeout=RENDEZVOUS_S))
    assert deprepair._joint_plan_warming_login_shell("/r", "s.py") == ("plan",)
    assert calls == ["shell"]


@pytest.mark.parametrize("silent,needs_ask", [(False, True), (True, False)])
def test_login_shell_not_warmed_when_unneeded(monkeypatch, no_threads, silent, needs_ask):
    calls = _plan_env(monkeypatch, silent=silent, needs_ask=needs_ask)
    assert deprepair._joint_plan_warming_login_shell("/r", "s.py") == ("plan",)
    assert calls == []


def test_joint_plan_error_propagates_even_when_shell_warmed(monkeypatch):
    _plan_env(monkeypatch)

    def bad(root, script):
        raise pool.WorkerError("no python", code="no_worker_python")

    monkeypatch.setattr(deprepair, "joint_plan_for", bad)
    with pytest.raises(pool.WorkerError):
        deprepair._joint_plan_warming_login_shell("/r", "s.py")


def test_subsegments_are_closed_set_and_only_on_real_probe(monkeypatch):
    sub = {k for k in pool.ACQUIRE_SEGMENTS if k.startswith("probe_")}
    assert sub == {
        "probe_matplotlib_ms",
        "probe_facts_ms",
        "probe_base_python_ms",
        "probe_login_shell_ms",
        "probe_user_envs_ms",
    }
    # 未命中：两个探测都记，并发线程里的也记进调用线程的分段表
    _managed_env(monkeypatch, facts_cached=False, base_cached=False)
    pool._TRACE.cur = cur = {}
    try:
        deprepair._facts_for_inner(deprepair.TARGET_MANAGED, "/py", "/root")
    finally:
        pool._TRACE.cur = None
    assert set(cur) == {"probe_facts_ms", "probe_base_python_ms"}
    # 命中：不出现键
    _managed_env(monkeypatch, facts_cached=True, base_cached=True)
    pool._TRACE.cur = cur = {}
    try:
        deprepair._facts_for_inner(deprepair.TARGET_MANAGED, "/py", "/root")
    finally:
        pool._TRACE.cur = None
    assert cur == {}


def test_has_matplotlib_records_its_subsegment(monkeypatch):
    class Done:
        returncode = 0

    monkeypatch.setattr(pool.subprocess, "run", lambda *a, **k: Done())
    monkeypatch.setattr(pool.launcher_mod, "activate_env", lambda py, env, timeout=None: env)
    pool._TRACE.cur = cur = {}
    try:
        assert pool._has_matplotlib("/py") is True
    finally:
        pool._TRACE.cur = None
    assert "probe_matplotlib_ms" in cur


# ---- 解析解释器那一段与事实预热并发（`ENVIRONMENT_PREFETCHERS`）-------------------------------------------


class _W:
    python = "/py"
    entry = "main"
    script_name = "a.py"
    build_failed = False
    last_used = 0

    def alive(self):
        return True

    def shutdown(self):
        pass


@pytest.fixture
def acq(monkeypatch):
    import collections
    import sys

    monkeypatch.setattr(pool, "_workers", {})
    monkeypatch.setattr(pool, "_pending_retirements", {})
    monkeypatch.setattr(pool, "_last_acquired", threading.local())
    monkeypatch.setattr(pool, "_TRACE", threading.local())
    monkeypatch.setattr(pool, "_health", {"created": 0, "evicted": 0, "seq": 0})
    monkeypatch.setattr(pool, "_cold_starts", collections.deque(maxlen=8))
    monkeypatch.setattr(pool, "COLD_ACQUIRE_OBSERVER", None)
    monkeypatch.setattr(pool, "ENVIRONMENT_DECIDERS", [lambda *a: None])
    monkeypatch.setattr(pool, "ACQUIRE_LEASE", 0.0)
    monkeypatch.setattr(pool, "_refuse_if_mutating", lambda *a: None)
    monkeypatch.setattr(pool.launcher_mod, "prewarm", lambda *a: None)
    monkeypatch.setattr(pool, "_schedule_prune", lambda: None)
    monkeypatch.setattr(pool, "generation_stale", lambda w: False)
    monkeypatch.setattr(pool, "_remap_current", lambda *a: True)
    monkeypatch.setattr(pool, "_workdir_gate", lambda *a: None)
    monkeypatch.setattr(pool, "_new_worker", lambda *a, **k: _W())
    monkeypatch.setattr(pool, "same_python", lambda a, b: True)
    monkeypatch.setattr(pool, "ENVIRONMENT_PREFETCHERS", [])
    return sys.executable


def test_resolve_overlaps_with_prefetch_on_cold_acquire(acq, monkeypatch):
    """解析与预热真的同时在跑：两边各等对方开始（不按墙钟判，CI 机器慢也不误报）。串行时第一个等的那边
    会超时，记下 False。"""
    resolving = threading.Event()
    prefetching = threading.Event()
    seen = {}

    def resolve(*a, **k):
        if "resolve" not in seen:
            resolving.set()
            seen["resolve"] = prefetching.wait(5)
        return ("/py", "t")

    def prefetch():
        prefetching.set()
        seen["prefetch"] = resolving.wait(5)

    monkeypatch.setattr(pool, "resolve_worker_python", resolve)
    # 与真提供者一样：预热过一次（缓存已有）之后不再给 thunk
    pool.register_environment_prefetch(lambda fd, sc: None if "prefetch" in seen else prefetch)
    pool.acquire("a.py", "/p", "main")
    assert seen == {"resolve": True, "prefetch": True}


def test_resolve_error_wins_over_prefetch(acq, monkeypatch):
    def bad(*a, **k):
        raise pool.WorkerError("explicit", code="explicit_python_unusable")

    monkeypatch.setattr(pool, "resolve_worker_python", bad)
    pool.register_environment_prefetch(lambda fd, sc: lambda: time.sleep(0.05))
    with pytest.raises(pool.WorkerError) as info:
        pool.acquire("a.py", "/p", "main")
    assert info.value.code == "explicit_python_unusable"


def test_no_prefetch_when_a_live_worker_exists_or_nothing_registered(acq, monkeypatch, no_threads):
    monkeypatch.setattr(pool, "resolve_worker_python", lambda *a, **k: ("/py", "t"))
    pool.acquire("a.py", "/p", "main")  # 没有注册任何预热：不起线程
    started = []
    pool.register_environment_prefetch(lambda fd, sc: started.append(1))
    pool.acquire("a.py", "/p", "main")  # 已有活会话：连提供者都不问
    assert started == []


@pytest.mark.parametrize("source", ["env", "configured"])
@pytest.mark.parametrize("mode", ["detect", "confirm"])
def test_pinned_start_does_not_plan_unused_install_or_prefetch(tmp_path, monkeypatch, source, mode):
    """有全局显式选择时，起会话不需要安装计划；显式查询计划仍要给出锁定原因。"""
    python = tmp_path / "python"
    python.touch()
    path = str(python)
    monkeypatch.setattr(pool, "worker_python_env", lambda: path if source == "env" else "")
    monkeypatch.setattr(
        pool.config, "worker_python", lambda: path if source == "configured" else ""
    )
    monkeypatch.setattr(pool, "_bootstrap_venv_python", lambda: None)
    monkeypatch.setattr(deprepair.projectenv, "adoption_mode", lambda: mode)
    monkeypatch.setattr(deprepair, "_gate_open", lambda *args: True)
    monkeypatch.setattr(depplan, "facts_cached", lambda py: False)
    monkeypatch.setattr(launcher, "launcher_for_interpreter", lambda py: None)
    calls = []

    def plan(*args, include_inactive_targets=False):
        calls.append((args, include_inactive_targets))
        return {"pinned": deprepair.pinned_payload(), "plan": {"status": depplan.STATUS_READY}}, []

    monkeypatch.setattr(deprepair, "_preparation_offer", plan)
    assert pool.explicit_worker_python()[0] == path
    assert deprepair.gate(tmp_path, "a.py") is None
    assert calls == []
    assert deprepair._prefetch_facts(str(tmp_path), "a.py") is None
    assert deprepair.preparation_offer(tmp_path, "a.py")["pinned"]["python"] == path
    assert len(calls) == 1 and calls[0][1] is True
    # 文件不在了就不是生效的显式解释器，不能把上次的判断跨调用缓存。
    python.unlink()
    assert deprepair.gate(tmp_path, "a.py")["plan"]["status"] == depplan.STATUS_READY
    assert len(calls) == 2


@pytest.mark.parametrize(
    "status,clean,asks",
    [
        (depplan.STATUS_NOTHING_NEEDED, False, False),
        (depplan.STATUS_BLOCKED, False, False),
        (depplan.STATUS_READY, False, True),
        (depplan.STATUS_NOTHING_NEEDED, True, True),
    ],
)
def test_only_public_or_actionable_plans_probe_install_targets(
    tmp_path, monkeypatch, status, clean, asks
):
    """无授权问题时启动路径不查私有 Python。公开计划、用户需决定时目标表都不能消失。"""
    from types import SimpleNamespace

    joint = SimpleNamespace(status=status, blocked=(), to_payload=lambda: {"status": status})
    monkeypatch.setattr(pool, "explicit_worker_python", lambda: None)
    monkeypatch.setattr(deprepair, "_gate_open", lambda *args: True)
    monkeypatch.setattr(
        deprepair, "joint_plan_for", lambda *args: (joint, depplan.TARGET_MANAGED, "/py")
    )
    monkeypatch.setattr(
        deprepair, "private_python_target", lambda *args: object() if clean else None
    )
    monkeypatch.setattr(deprepair.privatepython, "offer_payload", lambda: {"required": True})
    monkeypatch.setattr(deprepair, "_unknown_missing_here", lambda *args: [])
    monkeypatch.setattr(deprepair, "user_environment_offer", lambda *args: [])
    monkeypatch.setattr(deprepair, "offer_impact", lambda *args: None)
    target = {"kind": depplan.TARGET_MANAGED, "available": True}
    probes = []

    def targets(root, kind, python):
        probes.append((root, kind, python))
        return [target]

    monkeypatch.setattr(deprepair, "joint_targets", targets)
    got = deprepair.gate(tmp_path, "a.py")
    expected = (str(tmp_path), depplan.TARGET_MANAGED, "/py")
    if asks:
        assert got["targets"] == [target]
        assert probes == [expected]
    else:
        assert got is None
        assert not probes
    probes.clear()
    assert deprepair.preparation_offer(tmp_path, "a.py")["targets"] == [target]
    assert probes == [expected]


def test_managed_python_still_plans_and_late_pin_still_blocks_offer(tmp_path, monkeypatch):
    """自建的解释器不算全局显式，出计划时才被锁定也要放行。"""
    python = tmp_path / "python"
    python.touch()
    path = str(python)
    monkeypatch.setattr(pool, "worker_python_env", lambda: "")
    monkeypatch.setattr(pool.config, "worker_python", lambda: path)
    monkeypatch.setattr(pool, "_bootstrap_venv_python", lambda: path)
    monkeypatch.setattr(deprepair, "_gate_open", lambda *args: True)
    assert pool.explicit_worker_python() is None
    offer = {"plan": {"status": depplan.STATUS_READY}}
    monkeypatch.setattr(deprepair, "_preparation_offer", lambda *args: (offer, []))
    assert deprepair.gate(tmp_path, "a.py") is offer
    offer["pinned"] = {"source": pool.SOURCE_ENV}
    assert deprepair.gate(tmp_path, "a.py") is None


def test_legacy_decision_still_uses_facts_with_global_pin(monkeypatch):
    monkeypatch.setattr(pool, "explicit_worker_python", lambda: ("/chosen", pool.SOURCE_ENV))
    monkeypatch.setattr(deprepair.projectenv, "adoption_mode", lambda: "legacy")
    monkeypatch.setattr(depplan, "facts_cached", lambda py: False)
    monkeypatch.setattr(launcher, "launcher_for_interpreter", lambda py: None)
    assert callable(deprepair._prefetch_facts("/p", "a.py"))


def test_prefetch_facts_skips_cached_and_conda(monkeypatch):
    monkeypatch.setattr(pool, "explicit_worker_python", lambda: None)
    monkeypatch.setattr(pool, "likely_worker_python", lambda fd: "/py")
    monkeypatch.setattr(depplan, "facts_cached", lambda py: True)
    assert deprepair._prefetch_facts("/p", "a.py") is None
    monkeypatch.setattr(depplan, "facts_cached", lambda py: False)
    monkeypatch.setattr(deprepair.launcher, "launcher_for_interpreter", lambda py: object())
    assert deprepair._prefetch_facts("/p", "a.py") is None
    monkeypatch.setattr(deprepair.launcher, "launcher_for_interpreter", lambda py: None)
    monkeypatch.setattr(pool, "likely_worker_python", lambda fd: "")
    assert deprepair._prefetch_facts("/p", "a.py") is None


def test_prefetch_facts_swallows_probe_failure_and_records_segment(monkeypatch):
    monkeypatch.setattr(pool, "explicit_worker_python", lambda: None)
    monkeypatch.setattr(pool, "likely_worker_python", lambda fd: "/py")
    monkeypatch.setattr(depplan, "facts_cached", lambda py: False)
    monkeypatch.setattr(deprepair.launcher, "launcher_for_interpreter", lambda py: None)

    def boom(py, use_cache=True):
        raise launcher.LauncherUnavailable("x")

    monkeypatch.setattr(depplan, "target_facts", boom)
    thunk = deprepair._prefetch_facts("/p", "a.py")
    thunk()  # 不抛
    seen = []
    monkeypatch.setattr(depplan, "target_facts", lambda py, use_cache=True: seen.append(py))
    pool._TRACE.cur = cur = {}
    try:
        thunk()
    finally:
        pool._TRACE.cur = None
    assert seen == ["/py"] and "probe_facts_ms" in cur


def test_likely_python_prefers_project_choice_then_first_existing(monkeypatch, tmp_path):
    real = tmp_path / "python"
    real.write_text("")
    monkeypatch.setattr(pool, "peek_worker_python", lambda fd: ("/chosen", "x"))
    assert pool.likely_worker_python("/p") == "/chosen"
    monkeypatch.setattr(pool, "peek_worker_python", lambda fd: None)
    monkeypatch.setattr(
        pool, "_prioritized_candidates", lambda: [("/nope/python", "a"), (str(real), "b")]
    )
    assert pool.likely_worker_python("/p") == str(real)
