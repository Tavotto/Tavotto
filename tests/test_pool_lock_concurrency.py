"""pool._lock 并发与 single-flight 测试（PR 7：锁外创建 worker，同键合并，生命周期隔离）。

覆盖场景：
1. 慢启动键 A 在 `_new_worker()` 期间不持 `_lock`，无关键 B 的热命中与独立冷启动均零阻塞并发进行；
2. 同一键 A 的并发 `acquire()` 合并为单次 `_new_worker()`，仅一名调用者收到 `created=True`；
3. 创建异常广播给所有同键等待者且不卡死 `_inflight`，后续重取可恢复；
4. 创建期间的 `invalidate` / `invalidate_project` / `shutdown_all` / `shutdown_workers_using` /
   `force_cancel` 立即标作废，产出的过期 worker 立即关闭、绝不泄漏进 `_workers`；
5. `invalidate(..., spare_unbuilt=True)` 保留在飞新建会话；`invalidate(..., force=True)` 同步等硬杀确认；
6. 并发冷启动下的 `max_alive()` LRU 淘汰与后台意图（`PURPOSE_NEIGHBOUR`）名额记账准确；
7. 重建（`old_w.shutdown()` + `_new_worker()`）、Conda `CaptureDeferred` 重预热、`health_snapshot()`
   均在锁外安全协作。
"""

from __future__ import annotations

import collections
import sys
import threading
import time

import pytest

from tavotto.engine import pool


class StubWorker:
    """轻量可观测 worker 替身（可配置是否走退役账本与关停返回值）。"""

    def __init__(
        self,
        script: str = "plot.py",
        entry: str = "main",
        python: str = sys.executable,
        *,
        retirable: bool = False,
        shutdown_result: bool | None = True,
        force_kill_result: bool = True,
    ) -> None:
        self.script_name = script
        self.entry = entry
        self.python = python
        self.build_failed = False
        self.running = True
        self.last_used = 0.0
        self.lock = threading.Lock()
        self.shutdown_calls = 0
        self.force_kill_calls = 0
        self._shutdown_result = shutdown_result
        self._force_kill_result = force_kill_result
        if retirable:
            # 模拟真 EngineWorker / WorkerdWorker，让 `_remember_retirements` 纳入退役账本
            self._terminate_and_reap = lambda graceful=True: self.shutdown()

    def alive(self) -> bool:
        return self.running

    def shutdown(self):
        self.shutdown_calls += 1
        self.running = False
        return self._shutdown_result

    def force_kill(self):
        self.force_kill_calls += 1
        self.running = False
        return self._force_kill_result


class _OwnerTrackingLock:
    """记录持锁线程 ID 的包装锁，只验证「当前线程是否持锁」而非全局 `locked()`。"""

    def __init__(self) -> None:
        self._inner = threading.Lock()
        self.owner: int | None = None

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        got = (
            self._inner.acquire(blocking)
            if timeout == -1
            else self._inner.acquire(blocking, timeout)
        )
        if got:
            self.owner = threading.get_ident()
        return got

    def release(self) -> None:
        self.owner = None
        self._inner.release()

    def locked(self) -> bool:
        return self._inner.locked()

    def owned_by_current_thread(self) -> bool:
        return self.owner == threading.get_ident()

    def __enter__(self) -> bool:
        return self.acquire()

    def __exit__(self, *exc) -> None:
        self.release()


def _track_pending_waiters(monkeypatch):
    """包装 `_PendingSpawn.event.wait`，精确等待指定数量的等待者进入 `event.wait()`。"""
    orig_cls = pool._PendingSpawn
    cond = threading.Condition()
    entered_by_pending: dict[int, int] = {}

    class _TrackedEvent:
        def __init__(self, pending_id: int) -> None:
            self._inner = threading.Event()
            self._pid = pending_id

        def set(self) -> None:
            self._inner.set()

        def is_set(self) -> bool:
            return self._inner.is_set()

        def wait(self, timeout: float | None = None) -> bool:
            with cond:
                entered_by_pending[self._pid] = entered_by_pending.get(self._pid, 0) + 1
                cond.notify_all()
            return self._inner.wait(timeout)

    class _TrackedPendingSpawn(orig_cls):
        def __init__(self, *args, **kwargs) -> None:
            super().__init__(*args, **kwargs)
            self.event = _TrackedEvent(id(self))

    monkeypatch.setattr(pool, "_PendingSpawn", _TrackedPendingSpawn)

    def wait_until(pending, expected: int, timeout: float = 3.0) -> None:
        pid = id(pending)
        with cond:
            ok = cond.wait_for(
                lambda: entered_by_pending.get(pid, 0) >= expected,
                timeout=timeout,
            )
        assert ok, (
            f"expected {expected} waiters on pending {pid}, got {entered_by_pending.get(pid, 0)}"
        )

    return wait_until


@pytest.fixture
def isolated_pool(monkeypatch):
    monkeypatch.setattr(pool, "_lock", _OwnerTrackingLock())
    monkeypatch.setattr(pool, "_workers", {})
    monkeypatch.setattr(pool, "_pending_retirements", {})
    monkeypatch.setattr(pool, "_inflight", {})
    monkeypatch.setattr(pool, "_obsolete_inflight", {})
    monkeypatch.setattr(pool, "_last_acquired", threading.local())
    monkeypatch.setattr(pool, "_TRACE", threading.local())
    monkeypatch.setattr(pool, "_health", {"created": 0, "evicted": 0, "seq": 0})
    monkeypatch.setattr(pool, "_cold_starts", collections.deque(maxlen=pool.COLD_START_RING))
    monkeypatch.setattr(pool, "COLD_ACQUIRE_OBSERVER", None)
    monkeypatch.setattr(pool, "ENVIRONMENT_DECIDERS", [])
    monkeypatch.setattr(pool, "ACQUIRE_LEASE", 0.0)
    monkeypatch.setattr(pool, "MAX_ALIVE", 8)
    monkeypatch.setattr(pool, "resolve_worker_python", lambda *a, **kw: (sys.executable, "test"))
    monkeypatch.setattr(pool, "_refuse_if_mutating", lambda *a: None)
    monkeypatch.setattr(pool, "is_mutating", lambda *a: False)
    monkeypatch.setattr(pool.launcher_mod, "prewarm", lambda *a: None)
    monkeypatch.setattr(pool, "_schedule_prune", lambda: None)
    monkeypatch.setattr(pool, "generation_stale", lambda worker: False)
    monkeypatch.setattr(pool, "_remap_current", lambda *a: True)
    monkeypatch.setattr(pool, "_workdir_gate", lambda *a: None)


def test_unrelated_cache_hit_and_snapshot_do_not_wait_on_slow_spawn(isolated_pool, monkeypatch):
    """键 A 在 `_new_worker()` 里慢启动 300ms 时，键 B 热命中与健康快照完全不被 `_lock` 阻塞。"""
    spawn_entered = threading.Event()
    release_a = threading.Event()
    lock_state_in_spawn: list[bool] = []

    def fake_new(script, figures_dir, entry, **kw):
        lock_state_in_spawn.append(pool._lock.owned_by_current_thread())
        if script == "a.py":
            spawn_entered.set()
            assert release_a.wait(5.0)
        return StubWorker(script, entry)

    monkeypatch.setattr(pool, "_new_worker", fake_new)

    # 先预热 B
    w_b, created_b = pool.acquire("b.py", "/proj", "main")
    assert created_b is True

    result_a: list = []
    thread_a = threading.Thread(
        target=lambda: result_a.append(pool.acquire("a.py", "/proj", "main"))
    )
    thread_a.start()
    assert spawn_entered.wait(2.0)

    try:
        # A 仍被阻塞在 `_new_worker()` 内（`release_a` 未放行）：B 热命中与健康快照必须在其之前直接完成
        mark = pool.acquire_mark()
        got_b, created_b2 = pool.acquire("b.py", "/proj", "main")
        segs = pool.acquire_timings(mark, got_b)

        assert thread_a.is_alive() and not release_a.is_set()
        assert got_b is w_b and created_b2 is False
        assert set(segs) == {"resolve_python_ms", "launcher_prewarm_ms", "pool_wait_ms"}

        snap = pool.health_snapshot()
        assert thread_a.is_alive() and not release_a.is_set()
        assert snap["lock_busy"] is False
        assert snap["alive"] == 1
    finally:
        release_a.set()
        thread_a.join(5.0)

    assert not thread_a.is_alive()
    assert len(result_a) == 1 and result_a[0][1] is True
    assert lock_state_in_spawn == [False, False]
    assert pool._inflight == {}


def test_unrelated_cold_spawns_execute_truly_concurrently(isolated_pool, monkeypatch):
    """键 A 与键 B 同时冷启动：两者的 `_new_worker()` 必须在同一个 Barrier 上会合（旧锁必死锁）。"""
    both_in_spawn = threading.Barrier(2, timeout=3.0)

    def fake_new(script, figures_dir, entry, **kw):
        assert not pool._lock.owned_by_current_thread()
        both_in_spawn.wait()
        return StubWorker(script, entry)

    monkeypatch.setattr(pool, "_new_worker", fake_new)

    results: dict[str, tuple] = {}
    errors: list[BaseException] = []

    def run(name: str) -> None:
        try:
            results[name] = pool.acquire(name, "/proj", "main")
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    ta = threading.Thread(target=run, args=("a.py",))
    tb = threading.Thread(target=run, args=("b.py",))
    ta.start()
    tb.start()
    ta.join(5.0)
    tb.join(5.0)

    assert errors == []
    assert results["a.py"][1] is True and results["b.py"][1] is True
    assert results["a.py"][0] is not results["b.py"][0]
    assert pool._inflight == {}


def test_same_key_concurrent_acquires_coalesce_to_single_spawn(isolated_pool, monkeypatch):
    """同一键 A 的 5 个并发 `acquire()` 只调用一次 `_new_worker()`，且仅 1 个调用者拿到 `created=True`。"""
    wait_waiters = _track_pending_waiters(monkeypatch)
    spawn_entered = threading.Event()
    release_spawn = threading.Event()
    spawn_count = 0
    count_lock = threading.Lock()

    def fake_new(script, figures_dir, entry, **kw):
        nonlocal spawn_count
        with count_lock:
            spawn_count += 1
        spawn_entered.set()
        assert release_spawn.wait(5.0)
        return StubWorker(script, entry)

    monkeypatch.setattr(pool, "_new_worker", fake_new)

    start = threading.Barrier(5)
    outcomes: list[tuple] = []
    errors: list[BaseException] = []
    out_lock = threading.Lock()

    def worker_call() -> None:
        start.wait()
        try:
            res = pool.acquire("a.py", "/proj", "main")
            with out_lock:
                outcomes.append(res)
        except BaseException as exc:  # noqa: BLE001
            with out_lock:
                errors.append(exc)

    threads = [threading.Thread(target=worker_call) for _ in range(5)]
    for t in threads:
        t.start()
    assert spawn_entered.wait(3.0)
    # 确定性等待其余 4 条线程全部进入 `wait_inflight.event.wait()`
    wait_waiters(pool._inflight[pool._worker_key("/proj", "a.py")], 4)
    release_spawn.set()
    for t in threads:
        t.join(5.0)

    assert errors == []
    assert spawn_count == 1
    assert len(outcomes) == 5
    workers = {w for w, _ in outcomes}
    assert len(workers) == 1
    assert sum(1 for _, created in outcomes if created) == 1
    assert pool._inflight == {}


def test_spawn_exception_wakes_waiters_and_does_not_wedge_inflight(isolated_pool, monkeypatch):
    """`_new_worker()` 抛异常时：同键等待者全部被唤醒并拿到异常，`_inflight` 清空，后续重取恢复正常。"""
    wait_waiters = _track_pending_waiters(monkeypatch)
    spawn_entered = threading.Event()
    release_spawn = threading.Event()
    calls = 0

    def fake_new(script, figures_dir, entry, **kw):
        nonlocal calls
        calls += 1
        if calls == 1:
            spawn_entered.set()
            assert release_spawn.wait(5.0)
            raise pool.WorkerError("spawn boom", code="spawn_failed")
        return StubWorker(script, entry)

    monkeypatch.setattr(pool, "_new_worker", fake_new)

    start = threading.Barrier(3)
    caught: list[pool.WorkerError] = []
    lock = threading.Lock()

    def run() -> None:
        start.wait()
        try:
            pool.acquire("a.py", "/proj", "main")
        except pool.WorkerError as exc:
            with lock:
                caught.append(exc)

    threads = [threading.Thread(target=run) for _ in range(3)]
    for t in threads:
        t.start()
    assert spawn_entered.wait(3.0)
    wait_waiters(pool._inflight[pool._worker_key("/proj", "a.py")], 2)
    release_spawn.set()
    for t in threads:
        t.join(5.0)

    assert calls == 1
    assert len(caught) == 3
    assert all(e.code == "spawn_failed" for e in caught)
    assert pool._inflight == {}
    assert pool._workers == {}

    # 后续重取不受上一次异常污染
    fresh, created = pool.acquire("a.py", "/proj", "main")
    assert created is True and fresh.alive()
    assert calls == 2


def test_invalidate_during_inflight_closes_obsolete_worker_without_leaking(
    isolated_pool, monkeypatch
):
    """在飞创建途中调用普通 `invalidate()`：不阻塞，旧 worker 立即关闭不进 `_workers`，发起方重循环拿到新会话。"""
    spawn_entered = threading.Event()
    release_spawn = threading.Event()
    created_workers: list[StubWorker] = []

    def fake_new(script, figures_dir, entry, **kw):
        w = StubWorker(script, entry, retirable=True)
        created_workers.append(w)
        if len(created_workers) == 1:
            spawn_entered.set()
            assert release_spawn.wait(5.0)
        return w

    monkeypatch.setattr(pool, "_new_worker", fake_new)

    results: list[tuple] = []
    errors: list[BaseException] = []

    def do_acquire() -> None:
        try:
            results.append(pool.acquire("a.py", "/proj", "main"))
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    t = threading.Thread(target=do_acquire)
    t.start()
    assert spawn_entered.wait(3.0)

    # `invalidate()` 在 A 仍阻塞于 `_new_worker()` 时直接返回（不阻塞等锁）
    pool.invalidate("a.py", "/proj")
    assert t.is_alive() and not release_spawn.is_set()

    release_spawn.set()
    t.join(5.0)

    assert errors == []
    assert len(created_workers) == 2
    obsolete, fresh = created_workers
    assert obsolete.shutdown_calls == 1 and not obsolete.alive()
    assert len(results) == 1 and results[0] == (fresh, True)
    assert fresh.alive()
    key = pool._worker_key("/proj", "a.py")
    assert pool._workers == {key: fresh}
    assert pool._pending_retirements == {}
    assert pool._inflight == {}
    assert pool._obsolete_inflight == {}


def test_invalidate_during_inflight_lets_subsequent_and_waiting_acquires_get_fresh_session(
    isolated_pool, monkeypatch
):
    """启动中 → `invalidate()` → 发起方、同键等待者与后续 `acquire()` 全部收敛到同一个新建会话。"""
    wait_waiters = _track_pending_waiters(monkeypatch)
    first_entered = threading.Event()
    release_first = threading.Event()
    spawned: list[StubWorker] = []
    spawn_lock = threading.Lock()

    def fake_new(script, figures_dir, entry, **kw):
        w = StubWorker(script, entry, retirable=True)
        with spawn_lock:
            spawned.append(w)
            n = len(spawned)
        if n == 1:
            first_entered.set()
            assert release_first.wait(5.0)
        return w

    monkeypatch.setattr(pool, "_new_worker", fake_new)

    res_first: list[tuple] = []
    res_pre_waiter: list[tuple] = []
    res_post_caller: list[tuple] = []

    t_first = threading.Thread(
        target=lambda: res_first.append(pool.acquire("a.py", "/proj", "main"))
    )
    t_first.start()
    assert first_entered.wait(3.0)
    key = pool._worker_key("/proj", "a.py")
    first_pending = pool._inflight[key]

    # 先挂一个在作废之前到达的同键等待者，确认其真正进入 wait_inflight
    t_pre = threading.Thread(
        target=lambda: res_pre_waiter.append(pool.acquire("a.py", "/proj", "main"))
    )
    t_pre.start()
    wait_waiters(first_pending, 1)

    # 作废进行中的旧启动：占位立即移入 `_obsolete_inflight`
    pool.invalidate("a.py", "/proj")
    assert t_first.is_alive() and not release_first.is_set()
    assert key not in pool._inflight and key in pool._obsolete_inflight

    # 作废之后、旧启动尚未结束前到达的新 `acquire()`，确认其进入 wait_obsolete
    t_post = threading.Thread(
        target=lambda: res_post_caller.append(pool.acquire("a.py", "/proj", "main"))
    )
    t_post.start()
    wait_waiters(first_pending, 2)

    release_first.set()
    t_first.join(5.0)
    t_pre.join(5.0)
    t_post.join(5.0)

    # 过期 worker 已关闭，绝不进 `_workers`
    assert spawned[0].shutdown_calls == 1 and not spawned[0].alive()

    # 发起方、同键等待者与作废后的新请求都拿到同一个新建会话 w2（合并为 1 次新创建）
    assert len(spawned) == 2
    assert len(res_first) == 1 and len(res_pre_waiter) == 1 and len(res_post_caller) == 1
    fresh = spawned[1]
    assert fresh.alive()
    assert res_first[0][0] is fresh
    assert res_pre_waiter[0][0] is fresh
    assert res_post_caller[0][0] is fresh
    assert sum(1 for _, c in (res_first[0], res_pre_waiter[0], res_post_caller[0]) if c) == 1
    assert pool._workers[key] is fresh
    assert pool._inflight == {} and pool._obsolete_inflight == {}


def test_invalidate_during_inflight_initiator_stops_after_retry_limit(isolated_pool, monkeypatch):
    """每次启动途中都被连续 `invalidate()` 时，发起方在达到 3 次重试上限后按 `session_dead` 终止，不死循环。"""
    spawned: list[StubWorker] = []

    def fake_new(script, figures_dir, entry, **kw):
        w = StubWorker(script, entry, retirable=True)
        spawned.append(w)
        # 每次都在本次创建入池前触发一次普通作废
        pool.invalidate(script, figures_dir)
        return w

    monkeypatch.setattr(pool, "_new_worker", fake_new)

    with pytest.raises(pool.WorkerError) as exc_info:
        pool.acquire("a.py", "/proj", "main")

    assert exc_info.value.code == "session_dead"
    # 初次 1 次 + 3 次重试 = 共 4 次，全部关闭且池与账本干净
    assert len(spawned) == 4
    assert all(w.shutdown_calls == 1 and not w.alive() for w in spawned)
    assert pool._workers == {}
    assert pool._pending_retirements == {}
    assert pool._inflight == {}
    assert pool._obsolete_inflight == {}


def test_invalidate_then_shutdown_all_downgrades_retry_and_does_not_resurrect(
    isolated_pool, monkeypatch
):
    """先普通 `invalidate()` 再 `shutdown_all()`：重试标记降级为 False，发起方与等待者均不复活新会话。"""
    wait_waiters = _track_pending_waiters(monkeypatch)
    spawn_entered = threading.Event()
    release_spawn = threading.Event()
    spawned: list[StubWorker] = []

    def fake_new(script, figures_dir, entry, **kw):
        w = StubWorker(script, entry, retirable=True)
        spawned.append(w)
        spawn_entered.set()
        assert release_spawn.wait(5.0)
        return w

    monkeypatch.setattr(pool, "_new_worker", fake_new)

    err_first: list[BaseException] = []
    err_waiter: list[BaseException] = []
    t_first = threading.Thread(
        target=lambda: _capture_error(lambda: pool.acquire("a.py", "/proj", "main"), err_first)
    )
    t_first.start()
    assert spawn_entered.wait(3.0)
    first_pending = pool._inflight[pool._worker_key("/proj", "a.py")]

    t_waiter = threading.Thread(
        target=lambda: _capture_error(lambda: pool.acquire("a.py", "/proj", "main"), err_waiter)
    )
    t_waiter.start()
    wait_waiters(first_pending, 1)

    pool.invalidate("a.py", "/proj")
    pool.shutdown_all("/proj", wait=False)

    release_spawn.set()
    t_first.join(5.0)
    t_waiter.join(5.0)

    assert len(spawned) == 1
    assert not spawned[0].alive()
    assert len(err_first) == 1 and isinstance(err_first[0], pool.WorkerError)
    assert err_first[0].code == "session_dead"
    assert len(err_waiter) == 1 and isinstance(err_waiter[0], pool.WorkerError)
    assert err_waiter[0].code == "session_dead"
    assert pool._workers == {}
    assert pool._inflight == {}
    assert pool._obsolete_inflight == {}


def test_shutdown_all_during_inflight_does_not_resurrect_session_for_waiting_callers(
    isolated_pool, monkeypatch
):
    """`shutdown_all()` 命中在飞启动时，作废前已排队的同键等待者也不得复活新会话。"""
    wait_waiters = _track_pending_waiters(monkeypatch)
    first_entered = threading.Event()
    release_first = threading.Event()
    spawned: list[StubWorker] = []

    def fake_new(script, figures_dir, entry, **kw):
        w = StubWorker(script, entry, retirable=True)
        spawned.append(w)
        first_entered.set()
        assert release_first.wait(5.0)
        return w

    monkeypatch.setattr(pool, "_new_worker", fake_new)

    err_first: list[BaseException] = []
    err_waiter: list[BaseException] = []
    t_first = threading.Thread(
        target=lambda: _capture_error(lambda: pool.acquire("a.py", "/proj", "main"), err_first)
    )
    t_first.start()
    assert first_entered.wait(3.0)
    first_pending = pool._inflight[pool._worker_key("/proj", "a.py")]

    t_waiter = threading.Thread(
        target=lambda: _capture_error(lambda: pool.acquire("a.py", "/proj", "main"), err_waiter)
    )
    t_waiter.start()
    wait_waiters(first_pending, 1)

    pool.shutdown_all("/proj", wait=False)
    release_first.set()
    t_first.join(5.0)
    t_waiter.join(5.0)

    assert len(spawned) == 1 and not spawned[0].alive()
    assert len(err_first) == 1 and err_first[0].code == "session_dead"
    assert len(err_waiter) == 1 and err_waiter[0].code == "session_dead"
    assert pool._workers == {} and pool._inflight == {} and pool._obsolete_inflight == {}


def test_invalidate_spare_unbuilt_preserves_inflight_spawn(isolated_pool, monkeypatch):
    """`invalidate(..., spare_unbuilt=True)` 不得打断在飞的首次创建（试运行共享会话规则）。"""
    spawn_entered = threading.Event()
    release_spawn = threading.Event()

    def fake_new(script, figures_dir, entry, **kw):
        spawn_entered.set()
        assert release_spawn.wait(5.0)
        return StubWorker(script, entry)

    monkeypatch.setattr(pool, "_new_worker", fake_new)

    out: list = []
    t = threading.Thread(target=lambda: out.append(pool.acquire("a.py", "/proj", "main")))
    t.start()
    assert spawn_entered.wait(3.0)

    pool.invalidate("a.py", "/proj", only_run=True, force=True, spare_unbuilt=True)
    release_spawn.set()
    t.join(5.0)

    assert len(out) == 1 and out[0][1] is True and out[0][0].alive()
    assert pool._workers[pool._worker_key("/proj", "a.py")] is out[0][0]


def test_invalidate_force_during_inflight_waits_for_force_kill_confirmation(
    isolated_pool, monkeypatch
):
    """`invalidate(..., force=True)` 命中在飞创建时同步等其硬杀确认，发起方与等待者均不复活会话。"""
    wait_waiters = _track_pending_waiters(monkeypatch)
    spawn_entered = threading.Event()
    release_spawn = threading.Event()
    created_workers: list[StubWorker] = []

    def fake_new(script, figures_dir, entry, **kw):
        w = StubWorker(script, entry, retirable=True, force_kill_result=True)
        created_workers.append(w)
        spawn_entered.set()
        assert release_spawn.wait(5.0)
        return w

    monkeypatch.setattr(pool, "_new_worker", fake_new)

    acquire_errors: list[BaseException] = []
    waiter_errors: list[BaseException] = []
    t_acq = threading.Thread(
        target=lambda: _capture_error(lambda: pool.acquire("a.py", "/proj", "main"), acquire_errors)
    )
    t_acq.start()
    assert spawn_entered.wait(3.0)
    first_pending = pool._inflight[pool._worker_key("/proj", "a.py")]

    t_waiter = threading.Thread(
        target=lambda: _capture_error(lambda: pool.acquire("a.py", "/proj", "main"), waiter_errors)
    )
    t_waiter.start()
    wait_waiters(first_pending, 1)

    inv_done = threading.Event()
    inv_errors: list[BaseException] = []

    def do_force_inv() -> None:
        _capture_error(lambda: pool.invalidate("a.py", "/proj", force=True), inv_errors)
        inv_done.set()

    t_inv = threading.Thread(target=do_force_inv)
    t_inv.start()
    # 确认 `invalidate(force=True)` 已进入 `pending.event.wait()` 且在释放前不会放行
    wait_waiters(first_pending, 2)
    assert not inv_done.is_set()

    release_spawn.set()
    t_inv.join(5.0)
    t_acq.join(5.0)
    t_waiter.join(5.0)

    assert inv_errors == []
    assert len(created_workers) == 1
    assert len(acquire_errors) == 1 and acquire_errors[0].code == "session_dead"
    assert len(waiter_errors) == 1 and waiter_errors[0].code == "session_dead"
    assert created_workers[0].force_kill_calls == 1
    assert not created_workers[0].alive()
    assert pool._workers == {}
    assert pool._pending_retirements == {}
    assert pool._inflight == {}


def test_invalidate_project_only_cancels_matching_project_inflight(isolated_pool, monkeypatch):
    """`invalidate_project(proj_a)` 只作废项目 A 的在飞创建并让其自动重取新会话，不影响项目 B。"""
    both_entered = threading.Barrier(2, timeout=3.0)
    both_ready = threading.Event()
    release = threading.Event()
    spawned: dict[str, list[StubWorker]] = {"/proj_a": [], "/proj_b": []}
    spawn_lock = threading.Lock()

    def fake_new(script, figures_dir, entry, **kw):
        w = StubWorker(script, entry, retirable=True)
        with spawn_lock:
            spawned[figures_dir].append(w)
            first_for_proj = len(spawned[figures_dir]) == 1
            if len(spawned["/proj_a"]) >= 1 and len(spawned["/proj_b"]) >= 1:
                both_ready.set()
        if first_for_proj:
            both_entered.wait()
            assert release.wait(5.0)
        return w

    monkeypatch.setattr(pool, "_new_worker", fake_new)

    res_a: list = []
    res_b: list = []
    ta = threading.Thread(target=lambda: res_a.append(pool.acquire("fig.py", "/proj_a", "main")))
    tb = threading.Thread(target=lambda: res_b.append(pool.acquire("fig.py", "/proj_b", "main")))
    ta.start()
    tb.start()
    assert both_ready.wait(3.0)
    assert len(spawned["/proj_a"]) == 1 and len(spawned["/proj_b"]) == 1

    pool.invalidate_project("/proj_a")
    release.set()
    ta.join(5.0)
    tb.join(5.0)

    # 项目 A：旧会话关闭不入池，发起方重循环拿到新会话
    assert len(spawned["/proj_a"]) == 2
    obsolete_a, fresh_a = spawned["/proj_a"]
    assert obsolete_a.shutdown_calls == 1 and not obsolete_a.alive()
    assert len(res_a) == 1 and res_a[0] == (fresh_a, True)
    assert fresh_a.alive()
    assert pool._workers[pool._worker_key("/proj_a", "fig.py")] is fresh_a

    # 项目 B：完全不受影响，仅创建一次
    assert len(spawned["/proj_b"]) == 1
    assert len(res_b) == 1 and res_b[0] == (spawned["/proj_b"][0], True)
    assert spawned["/proj_b"][0].alive()
    assert pool._workers[pool._worker_key("/proj_b", "fig.py")] is spawned["/proj_b"][0]
    assert pool._inflight == {}
    assert pool._obsolete_inflight == {}


@pytest.mark.parametrize("wait", [False, True])
@pytest.mark.parametrize("project_scoped", [False, True])
def test_shutdown_all_during_inflight_closes_obsolete_without_leak(
    isolated_pool, monkeypatch, wait, project_scoped
):
    """`shutdown_all`（含 `wait=True`/`False` 与单项目/全局）命中在飞创建时不泄漏到 `_workers`。"""
    wait_waiters = _track_pending_waiters(monkeypatch)
    spawn_entered = threading.Event()
    release_spawn = threading.Event()
    spawned: list[StubWorker] = []

    def fake_new(script, figures_dir, entry, **kw):
        w = StubWorker(script, entry, retirable=True)
        spawned.append(w)
        spawn_entered.set()
        assert release_spawn.wait(5.0)
        return w

    monkeypatch.setattr(pool, "_new_worker", fake_new)
    monkeypatch.setattr(pool, "_SHUTDOWN_JOIN_TIMEOUT", 5.0)

    errors: list[BaseException] = []
    t_acq = threading.Thread(
        target=lambda: _capture_error(lambda: pool.acquire("a.py", "/proj", "main"), errors)
    )
    t_acq.start()
    assert spawn_entered.wait(3.0)
    first_pending = pool._inflight[pool._worker_key("/proj", "a.py")]

    target_dir = "/proj" if project_scoped else None
    if wait:
        shut_done = threading.Event()

        def do_shut() -> None:
            pool.shutdown_all(target_dir, wait=True)
            shut_done.set()

        t_shut = threading.Thread(target=do_shut)
        t_shut.start()
        wait_waiters(first_pending, 1)
        assert not shut_done.is_set()
        release_spawn.set()
        t_shut.join(5.0)
        assert shut_done.is_set()
        # `wait=True` 返回时，在飞的过期 worker 已彻底关闭并退出退役账本
        assert not spawned[0].alive()
        assert pool._workers == {}
        assert pool._pending_retirements == {}
    else:
        pool.shutdown_all(target_dir, wait=False)
        release_spawn.set()

    t_acq.join(5.0)
    assert len(errors) == 1 and errors[0].code == "session_dead"
    assert not spawned[0].alive()
    assert (spawned[0].shutdown_calls + spawned[0].force_kill_calls) >= 1
    assert pool._workers == {}
    assert pool._pending_retirements == {}
    assert pool._inflight == {}


def test_shutdown_workers_using_and_retire_idle_respect_inflight(isolated_pool, monkeypatch):
    """在飞创建期间：`retire_idle_workers_using` 返回 None；`shutdown_workers_using` 作废在飞创建防泄漏。"""
    spawn_entered = threading.Event()
    release_spawn = threading.Event()
    spawned: list[StubWorker] = []

    def fake_new(script, figures_dir, entry, **kw):
        w = StubWorker(script, entry, retirable=True)
        spawned.append(w)
        spawn_entered.set()
        assert release_spawn.wait(5.0)
        return w

    monkeypatch.setattr(pool, "_new_worker", fake_new)

    errors: list[BaseException] = []
    t = threading.Thread(
        target=lambda: _capture_error(lambda: pool.acquire("a.py", "/proj", "main"), errors)
    )
    t.start()
    assert spawn_entered.wait(3.0)

    # 正在创建中的解释器不算空闲
    assert pool.busy_workers_using(sys.executable) == 1
    assert pool.safe_workers_using(sys.executable) == 1
    assert pool.retire_idle_workers_using(sys.executable) is None

    # 装包前强制清会话：标作废在飞创建
    pool.shutdown_workers_using(sys.executable)
    release_spawn.set()
    t.join(5.0)

    assert len(errors) == 1 and errors[0].code == "session_dead"
    assert not spawned[0].alive() and spawned[0].shutdown_calls == 1
    assert pool._workers == {}
    assert pool._inflight == {}


@pytest.mark.parametrize("force_kill_result", [True, False])
def test_force_cancel_during_inflight_waits_for_close_confirmation(
    isolated_pool, monkeypatch, force_kill_result
):
    """`force_cancel` 命中在途启动时须等硬杀确认后才返回：确认关闭回 True，未确认回 False 并保留围栏。"""
    wait_waiters = _track_pending_waiters(monkeypatch)
    spawn_entered = threading.Event()
    release_spawn = threading.Event()
    spawned: list[StubWorker] = []

    def fake_new(script, figures_dir, entry, **kw):
        w = StubWorker(script, entry, retirable=True, force_kill_result=force_kill_result)
        spawned.append(w)
        spawn_entered.set()
        assert release_spawn.wait(5.0)
        return w

    monkeypatch.setattr(pool, "_new_worker", fake_new)

    errors: list[BaseException] = []
    t = threading.Thread(
        target=lambda: _capture_error(lambda: pool.acquire("a.py", "/proj", "main"), errors)
    )
    t.start()
    assert spawn_entered.wait(3.0)
    first_pending = pool._inflight[pool._worker_key("/proj", "a.py")]

    # 指向别的旧句柄时立即返回 False 且不作废在飞创建
    assert pool.force_cancel("a.py", "/proj", expected_worker=StubWorker("a.py")) is False

    cancel_done = threading.Event()
    cancel_result: list[bool] = []

    def do_cancel() -> None:
        cancel_result.append(pool.force_cancel("a.py", "/proj"))
        cancel_done.set()

    t_cancel = threading.Thread(target=do_cancel)
    t_cancel.start()
    # 确认 force_cancel 已进入 `pending.event.wait()` 且在硬杀确认前不会提前返回
    wait_waiters(first_pending, 1)
    assert not cancel_done.is_set()

    release_spawn.set()
    t_cancel.join(5.0)
    t.join(5.0)

    assert cancel_result == [force_kill_result]
    assert len(errors) == 1 and errors[0].code == "session_dead"
    assert spawned[0].force_kill_calls == 1 and not spawned[0].alive()
    assert pool._workers == {}
    assert pool._inflight == {} and pool._obsolete_inflight == {}
    key = pool._worker_key("/proj", "a.py")
    if force_kill_result:
        assert key not in pool._pending_retirements
    else:
        assert pool._pending_retirements[key] == [spawned[0]]


def test_force_cancel_during_inflight_returns_false_on_timeout(isolated_pool, monkeypatch):
    """在途启动超时未收尾时，`force_cancel` 返回 False（不假报已关闭），最终完成时仍会关闭防泄漏。"""
    spawn_entered = threading.Event()
    release_spawn = threading.Event()
    spawned: list[StubWorker] = []

    def fake_new(script, figures_dir, entry, **kw):
        w = StubWorker(script, entry, retirable=True)
        spawned.append(w)
        spawn_entered.set()
        assert release_spawn.wait(5.0)
        return w

    monkeypatch.setattr(pool, "_new_worker", fake_new)
    monkeypatch.setattr(pool, "_SHUTDOWN_JOIN_TIMEOUT", 0.05)

    errors: list[BaseException] = []
    t = threading.Thread(
        target=lambda: _capture_error(lambda: pool.acquire("a.py", "/proj", "main"), errors)
    )
    t.start()
    assert spawn_entered.wait(3.0)

    try:
        assert pool.force_cancel("a.py", "/proj") is False
    finally:
        release_spawn.set()
        t.join(5.0)

    assert len(errors) == 1 and errors[0].code == "session_dead"
    assert spawned[0].force_kill_calls == 1 and not spawned[0].alive()
    assert pool._workers == {} and pool._inflight == {} and pool._obsolete_inflight == {}


def test_foreground_concurrent_cold_spawns_are_bounded_by_max_alive(isolated_pool, monkeypatch):
    """同时冷启动 10 个可淘汰脚本且 `MAX_ALIVE=3`：并发在飞创建数严格 <= 3，且期间无关热命中不阻塞。"""
    monkeypatch.setattr(pool, "MAX_ALIVE", 3)
    monkeypatch.setattr(pool, "ACQUIRE_LEASE", 0.0)

    active = 0
    peak_active = 0
    state_lock = threading.Lock()
    three_in_flight = threading.Event()

    def fake_new(script, figures_dir, entry, **kw):
        nonlocal active, peak_active
        with state_lock:
            active += 1
            if active > peak_active:
                peak_active = active
            if active == 3:
                three_in_flight.set()
        try:
            time.sleep(0.03)
            return StubWorker(script, entry)
        finally:
            with state_lock:
                active -= 1

    monkeypatch.setattr(pool, "_new_worker", fake_new)

    start = threading.Barrier(10)
    errors: list[BaseException] = []

    def one(i: int) -> None:
        start.wait()
        _capture_error(lambda: pool.acquire(f"s{i}.py", "/proj", "main"), errors)

    threads = [threading.Thread(target=one, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    assert three_in_flight.wait(5.0)
    for t in threads:
        t.join(10.0)

    assert errors == []
    assert peak_active <= 3
    assert pool.alive_count() <= 3
    assert pool._inflight == {} and pool._obsolete_inflight == {}


def test_soft_cap_leased_workers_do_not_deadlock_fourth_concurrent_open(isolated_pool, monkeypatch):
    """`MAX_ALIVE=3` 且已有 3 条带租约/忙中的会话时，第 4 张图冷启动仍可推进而不死锁，也不淘汰忙会话。"""
    monkeypatch.setattr(pool, "MAX_ALIVE", 3)
    monkeypatch.setattr(pool, "ACQUIRE_LEASE", 30.0)

    active = 0
    peak_active = 0
    state_lock = threading.Lock()

    def fake_new(script, figures_dir, entry, **kw):
        nonlocal active, peak_active
        with state_lock:
            active += 1
            peak_active = max(peak_active, active)
        try:
            time.sleep(0.02)
            return StubWorker(script, entry)
        finally:
            with state_lock:
                active -= 1

    monkeypatch.setattr(pool, "_new_worker", fake_new)

    start = threading.Barrier(4)
    results: list[tuple] = []
    errors: list[BaseException] = []
    out_lock = threading.Lock()

    def one(i: int) -> None:
        start.wait()
        try:
            res = pool.acquire(f"f{i}.py", "/proj", "main")
            with out_lock:
                results.append(res)
        except BaseException as exc:  # noqa: BLE001
            with out_lock:
                errors.append(exc)

    threads = [threading.Thread(target=one, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10.0)

    assert errors == []
    assert len(results) == 4
    assert peak_active <= 3
    assert all(w.alive() and not getattr(w, "_evicted", False) for w, _ in results)
    assert pool._inflight == {} and pool._obsolete_inflight == {}


def test_concurrent_spawns_enforce_max_alive_lru_and_background_cap(isolated_pool, monkeypatch):
    """并发冷启动结束后严格满足 `max_alive()`；且在飞前台创建计入后台补渲染的名额上限。"""
    monkeypatch.setattr(pool, "MAX_ALIVE", 2)
    monkeypatch.setattr(pool, "ACQUIRE_LEASE", 0.0)

    spawn_entered = threading.Event()
    release_a = threading.Event()

    def fake_new(script, figures_dir, entry, **kw):
        if script == "a.py":
            spawn_entered.set()
            assert release_a.wait(5.0)
        return StubWorker(script, entry)

    monkeypatch.setattr(pool, "_new_worker", fake_new)

    # 先占 1 席热会话
    pool.acquire("hot.py", "/proj", "main")

    # 前台 a.py 正在冷启动（占第 2 席在飞名额）
    res_a: list = []
    ta = threading.Thread(target=lambda: res_a.append(pool.acquire("a.py", "/proj", "main")))
    ta.start()
    assert spawn_entered.wait(3.0)

    try:
        # 此时 1 活 + 1 在飞 == MAX_ALIVE(2)：后台邻居请求应被暂缓而不是抢席位
        with pytest.raises(pool.WorkerError) as deferred:
            with pool.acquire_purpose(pool.PURPOSE_NEIGHBOUR):
                pool.acquire("bg.py", "/proj", "main")
        assert deferred.value.code == pool.BACKGROUND_DEFERRED
    finally:
        release_a.set()
        ta.join(5.0)

    assert len(res_a) == 1 and res_a[0][1] is True

    # 再并发冷启动 4 个前台脚本，最终活会话数严格 <= MAX_ALIVE(2)
    monkeypatch.setattr(
        pool, "_new_worker", lambda script, fd, entry, **kw: StubWorker(script, entry)
    )
    barrier = threading.Barrier(4)

    def acquire_one(i: int) -> None:
        barrier.wait()
        pool.acquire(f"c{i}.py", "/proj", "main")

    threads = [threading.Thread(target=acquire_one, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5.0)

    assert pool.alive_count() <= 2
    assert len(pool._workers) <= 2
    assert pool._inflight == {}


def test_rebuild_releases_pool_lock_during_old_shutdown_and_spawn(isolated_pool, monkeypatch):
    """重建失效会话时，`old_w.shutdown()` 与 `_new_worker()` 均在锁外执行，不阻塞无关热会话。"""
    shut_entered = threading.Event()
    release_shut = threading.Event()
    lock_during_shut: list[bool] = []

    class SlowShutdownWorker(StubWorker):
        def shutdown(self):
            lock_during_shut.append(pool._lock.owned_by_current_thread())
            shut_entered.set()
            assert release_shut.wait(5.0)
            return super().shutdown()

    monkeypatch.setattr(
        pool, "_new_worker", lambda script, fd, entry, **kw: StubWorker(script, entry)
    )
    hot_b, _ = pool.acquire("b.py", "/proj", "main")
    old_a = SlowShutdownWorker("a.py", "main")
    old_a.running = False  # 触发「已死」重建
    pool._workers[pool._worker_key("/proj", "a.py")] = old_a

    res_a: list = []
    ta = threading.Thread(target=lambda: res_a.append(pool.acquire("a.py", "/proj", "main")))
    ta.start()
    assert shut_entered.wait(3.0)

    try:
        got_b, created_b = pool.acquire("b.py", "/proj", "main")
        assert ta.is_alive() and not release_shut.is_set()
        assert got_b is hot_b and created_b is False
    finally:
        release_shut.set()
        ta.join(5.0)

    assert lock_during_shut == [False]
    assert len(res_a) == 1 and res_a[0][1] is True and res_a[0][0] is not old_a
    assert pool._inflight == {}


def test_capture_deferred_retry_cleans_inflight_and_wakes_waiters(isolated_pool, monkeypatch):
    """Conda 激活缓存失效抛 `CaptureDeferred` 时：退出占位重预热，不毒害并发同键等待者。"""
    wait_waiters = _track_pending_waiters(monkeypatch)
    spawn_entered = threading.Event()
    release_first = threading.Event()
    attempts = 0
    lock = threading.Lock()

    def fake_new(script, figures_dir, entry, **kw):
        nonlocal attempts
        with lock:
            attempts += 1
            n = attempts
        if n == 1:
            spawn_entered.set()
            assert release_first.wait(5.0)
            raise pool.launcher_mod.CaptureDeferred("cache stale")
        return StubWorker(script, entry)

    monkeypatch.setattr(pool, "_new_worker", fake_new)

    start = threading.Barrier(2)
    results: list[tuple] = []
    errors: list[BaseException] = []

    def run() -> None:
        start.wait()
        try:
            res = pool.acquire("a.py", "/proj", "main")
            with lock:
                results.append(res)
        except BaseException as exc:  # noqa: BLE001
            with lock:
                errors.append(exc)

    t1 = threading.Thread(target=run)
    t2 = threading.Thread(target=run)
    t1.start()
    t2.start()
    assert spawn_entered.wait(3.0)
    wait_waiters(pool._inflight[pool._worker_key("/proj", "a.py")], 1)
    release_first.set()
    t1.join(5.0)
    t2.join(5.0)

    assert errors == []
    assert len(results) == 2
    assert results[0][0] is results[1][0]
    assert sum(1 for _, c in results if c) == 1
    assert pool._inflight == {}


@pytest.mark.parametrize("cancel_kind", ["force_cancel", "shutdown_all", "invalidate_force"])
def test_capture_deferred_after_terminal_cancel_does_not_resurrect(
    isolated_pool, monkeypatch, cancel_kind
):
    """终态取消后 `_new_worker()` 抛 `CaptureDeferred`：绝不无视 `waiter_retry=False` 重试起第二个 worker。"""
    wait_waiters = _track_pending_waiters(monkeypatch)
    spawn_entered = threading.Event()
    release_spawn = threading.Event()
    attempts = 0
    lock = threading.Lock()

    def fake_new(script, figures_dir, entry, **kw):
        nonlocal attempts
        with lock:
            attempts += 1
            n = attempts
        if n == 1:
            spawn_entered.set()
            assert release_spawn.wait(5.0)
            raise pool.launcher_mod.CaptureDeferred("cache stale")
        return StubWorker(script, entry)

    monkeypatch.setattr(pool, "_new_worker", fake_new)

    acq_errors: list[BaseException] = []
    waiter_errors: list[BaseException] = []
    acq_results: list[tuple] = []

    def run_acq() -> None:
        try:
            acq_results.append(pool.acquire("a.py", "/proj", "main"))
        except BaseException as exc:  # noqa: BLE001
            acq_errors.append(exc)

    t_acq = threading.Thread(target=run_acq)
    t_acq.start()
    assert spawn_entered.wait(3.0)
    first_pending = pool._inflight[pool._worker_key("/proj", "a.py")]

    t_waiter = threading.Thread(
        target=lambda: _capture_error(lambda: pool.acquire("a.py", "/proj", "main"), waiter_errors)
    )
    t_waiter.start()
    wait_waiters(first_pending, 1)

    cancel_thread: threading.Thread | None = None
    cancel_results: list[bool] = []
    cancel_errors: list[BaseException] = []
    if cancel_kind == "force_cancel":
        cancel_thread = threading.Thread(
            target=lambda: cancel_results.append(pool.force_cancel("a.py", "/proj"))
        )
        cancel_thread.start()
        wait_waiters(first_pending, 2)
    elif cancel_kind == "invalidate_force":
        cancel_thread = threading.Thread(
            target=lambda: _capture_error(
                lambda: pool.invalidate("a.py", "/proj", force=True), cancel_errors
            )
        )
        cancel_thread.start()
        wait_waiters(first_pending, 2)
    else:
        pool.shutdown_all("/proj", wait=False)

    release_spawn.set()
    t_acq.join(5.0)
    t_waiter.join(5.0)
    if cancel_thread is not None:
        cancel_thread.join(5.0)

    assert attempts == 1
    assert acq_results == []
    assert len(acq_errors) == 1 and isinstance(acq_errors[0], pool.WorkerError)
    assert acq_errors[0].code == "session_dead"
    assert len(waiter_errors) == 1 and isinstance(waiter_errors[0], pool.WorkerError)
    assert waiter_errors[0].code == "session_dead"
    if cancel_kind == "force_cancel":
        assert cancel_results == [True]
    elif cancel_kind == "invalidate_force":
        assert cancel_errors == []
    assert pool._workers == {}
    assert pool._pending_retirements == {}
    assert pool._inflight == {}
    assert pool._obsolete_inflight == {}


def test_obsolete_inflight_still_occupies_a_spawn_slot(isolated_pool, monkeypatch):
    """已作废、尚未收尾的在飞创建仍占名额：满额时别的脚本要等它收完，不能趁机多起一个进程。"""
    monkeypatch.setattr(pool, "MAX_ALIVE", 1)
    a_entered, release_a, b_waiting = threading.Event(), threading.Event(), threading.Event()
    spawned: list[str] = []

    def fake_new(script, figures_dir, entry, **kw):
        spawned.append(script)
        if script == "a.py":
            a_entered.set()
            assert release_a.wait(5.0)
        return StubWorker(script, entry, retirable=True)

    real_wait = pool._wait_for_spawn_slot

    def tracked_wait(seen_seq):
        b_waiting.set()
        real_wait(seen_seq)

    monkeypatch.setattr(pool, "_new_worker", fake_new)
    monkeypatch.setattr(pool, "_wait_for_spawn_slot", tracked_wait)

    err_a: list[BaseException] = []
    res_b: list[tuple] = []
    ta = threading.Thread(
        target=lambda: _capture_error(lambda: pool.acquire("a.py", "/proj", "main"), err_a)
    )
    tb = threading.Thread(target=lambda: res_b.append(pool.acquire("b.py", "/other", "main")))
    ta.start()
    assert a_entered.wait(3.0)
    pool.shutdown_all("/proj", wait=False)
    tb.start()
    try:
        assert b_waiting.wait(3.0), "作废中的创建没有计入名额"
        assert spawned == ["a.py"]
    finally:
        release_a.set()
        ta.join(5.0)
        tb.join(5.0)

    assert len(err_a) == 1 and err_a[0].code == "session_dead"
    assert spawned == ["a.py", "b.py"]
    assert len(res_b) == 1 and res_b[0][1] is True
    assert pool._inflight == {} and pool._obsolete_inflight == {}


def test_shutdown_all_during_old_worker_close_skips_the_rebuild(isolated_pool, monkeypatch):
    """重建时旧会话还在关、期间收到 `shutdown_all()`：不再白起一个新进程。"""
    shut_entered, release_shut = threading.Event(), threading.Event()
    spawned: list[str] = []

    class SlowShutdownWorker(StubWorker):
        def shutdown(self):
            shut_entered.set()
            assert release_shut.wait(5.0)
            return super().shutdown()

    def fake_new(script, figures_dir, entry, **kw):
        spawned.append(script)
        return StubWorker(script, entry, retirable=True)

    monkeypatch.setattr(pool, "_new_worker", fake_new)
    old = SlowShutdownWorker("a.py", "main")
    old.running = False  # 触发「已死」重建
    pool._workers[pool._worker_key("/proj", "a.py")] = old

    errors: list[BaseException] = []
    t = threading.Thread(
        target=lambda: _capture_error(lambda: pool.acquire("a.py", "/proj", "main"), errors)
    )
    t.start()
    assert shut_entered.wait(3.0)
    pool.shutdown_all("/proj", wait=False)
    release_shut.set()
    t.join(5.0)

    assert len(errors) == 1 and errors[0].code == "session_dead"
    assert spawned == []
    assert pool._workers == {} and pool._inflight == {} and pool._obsolete_inflight == {}


def test_unconfirmed_close_after_invalidate_is_not_retried(isolated_pool, monkeypatch):
    """普通作废后旧会话关停未确认：如实报 `session_dead`，不在旧进程可能还活着时另起一个。"""
    spawned: list[StubWorker] = []

    class LateConfirmWorker(StubWorker):
        def shutdown(self):
            super().shutdown()
            return self.shutdown_calls > 1  # 第一次没确认，之后才确认

    def fake_new(script, figures_dir, entry, **kw):
        w = LateConfirmWorker(script, entry, retirable=True)
        spawned.append(w)
        if len(spawned) == 1:
            pool.invalidate(script, figures_dir)
        return w

    monkeypatch.setattr(pool, "_new_worker", fake_new)

    with pytest.raises(pool.WorkerError) as exc_info:
        pool.acquire("a.py", "/proj", "main")

    assert exc_info.value.code == "session_dead"
    assert len(spawned) == 1
    assert pool._workers == {} and pool._inflight == {} and pool._obsolete_inflight == {}


def _capture_error(fn, out: list[BaseException]) -> None:
    try:
        fn()
    except BaseException as exc:  # noqa: BLE001
        out.append(exc)
