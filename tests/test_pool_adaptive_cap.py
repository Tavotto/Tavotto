"""worker 池上限按内存自适应 + 后台（邻居）补渲染不挤掉前台（ADR 0159）。

「渲染越改越慢」(TVM-Y37X)：写死 `MAX_ALIVE=3` 时，4~6 张图轮流渲染是 LRU 的最坏情形——每次都冷启动。
全部用假 worker 与计数器，不依赖真时间、不起子进程。
"""

from __future__ import annotations

import contextlib
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from tavotto import app as app_mod
from tavotto.engine import pool, sysmem

GIB = 1024**3


# ------------------------------- 上限计算 ---------------------------------


@pytest.fixture
def adaptive(monkeypatch):
    """取消 conftest 钉住的 3，让 `max_alive()` 真走环境变量 / 自适应。"""
    monkeypatch.setattr(pool, "MAX_ALIVE", None)
    monkeypatch.setattr(pool, "_cap_cache", None)
    # 上限按「可用内存 + 池里活着的会话」算：同进程里别的用例留下的活会话会把它抬高。
    monkeypatch.setattr(pool, "_workers", {})
    monkeypatch.delenv(pool.MAX_ALIVE_ENV, raising=False)


@pytest.mark.parametrize(
    ("available", "expected"),
    [
        (None, 3),  # 读不到 → 下限
        (0, 3),
        (-5, 3),
        (512 * 1024**2, 3),  # 太小 → 夹到下限
        (4 * GIB, 4),  # 4GiB * 0.5 / 500MiB
        (6 * GIB, 6),
        (64 * GIB, 8),  # 太大 → 夹到上限
    ],
)
def test_cap_from_available_is_clamped(available, expected):
    assert pool.cap_from_available(available) == expected
    assert pool.MIN_ALIVE <= pool.cap_from_available(available) <= pool.MAX_ALIVE_CEILING


def test_max_alive_reads_memory_once_per_window(adaptive, monkeypatch):
    reads = []
    monkeypatch.setattr(sysmem, "available_memory_bytes", lambda: reads.append(1) or 6 * GIB)
    assert pool.max_alive() == 6
    assert pool.max_alive() == 6
    assert len(reads) == 1


def test_max_alive_falls_back_to_floor_when_memory_unreadable(adaptive, monkeypatch):
    monkeypatch.setattr(sysmem, "available_memory_bytes", lambda: None)
    assert pool.max_alive() == pool.MIN_ALIVE


def test_env_override_wins_and_is_clamped(adaptive, monkeypatch):
    monkeypatch.setattr(sysmem, "available_memory_bytes", lambda: 64 * GIB)
    monkeypatch.setenv(pool.MAX_ALIVE_ENV, "5")
    assert pool.max_alive() == 5
    monkeypatch.setenv(pool.MAX_ALIVE_ENV, "0")
    assert pool.max_alive() == 1
    monkeypatch.setenv(pool.MAX_ALIVE_ENV, "9999")
    assert pool.max_alive() == pool.MAX_ALIVE_ENV_LIMIT
    monkeypatch.setenv(pool.MAX_ALIVE_ENV, "lots")  # 非整数：忽略，回自适应
    assert pool.max_alive() == pool.MAX_ALIVE_CEILING


def test_every_cap_consumer_goes_through_max_alive():
    """上限单一出处：生产代码里除了 `max_alive()` 自己，没有任何地方读 `MAX_ALIVE`（AST，不看注释和文档串）。"""
    import ast
    from pathlib import Path

    root = Path(pool.__file__).resolve().parent.parent
    offenders = []
    for path in root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        allowed = set()
        if path.name == "pool.py":
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef) and node.name == "max_alive":
                    allowed.update(id(n) for n in ast.walk(node))
        for node in ast.walk(tree):
            name = node.id if isinstance(node, ast.Name) else getattr(node, "attr", None)
            if name == "MAX_ALIVE" and id(node) not in allowed:
                is_decl = isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
                if not (path.name == "pool.py" and is_decl):  # 模块级声明（钩子本身）不算读取
                    offenders.append(f"{path.name}:{node.lineno}")
    assert offenders == []


# ------------------------- 任务期间的席位（一键排版） -------------------------


@pytest.fixture
def rooms(adaptive, monkeypatch):
    monkeypatch.setattr(pool, "_rooms", {})


def _live(monkeypatch, count, peak):
    """`count` 条建好的活会话，峰值 `peak` 字节（None = 量不到）。"""
    workers = {
        str(i): SimpleNamespace(alive=lambda: True, built=True, child_pid=100 + i)
        for i in range(count)
    }
    monkeypatch.setattr(pool, "_workers", workers)
    monkeypatch.setattr(sysmem, "worker_peak_bytes", lambda _pid: peak)


def _measured_while_empty(monkeypatch):
    """打开项目时池是空的，量到 3 席并缓存一分钟；随后画布把 5 张图都起了起来。"""
    monkeypatch.setattr(sysmem, "available_memory_bytes", lambda: int(3.9 * GIB))
    _live(monkeypatch, 0, None)
    assert pool.max_alive() == 3
    monkeypatch.setattr(sysmem, "available_memory_bytes", lambda: int(3.2 * GIB))
    _live(monkeypatch, 5, 150 * 1024**2)
    assert pool.max_alive() == 3  # 取已有会话沿用缓存 → 要淘汰两条


def test_reservation_keeps_the_sessions_of_one_task_alive(rooms, monkeypatch):
    """8 GB 机器上 5 张图（2026-12-30 Windows 实测）：淘汰 3 条又串行重建约 8 s。"""
    _measured_while_empty(monkeypatch)
    assert pool.reserve_sessions("t", 5) is True
    assert pool.max_alive() == 5


@pytest.mark.parametrize(
    ("alive", "peak", "available", "count"),
    [
        (5, 900 * 1024**2, int(3.2 * GIB), 5),  # 会话本身很大
        (0, None, int(3.9 * GIB), 5),  # 一条都没起：按整个预算算不下
        (5, 150 * 1024**2, 200 * 1024**2, 5),  # 内存见底
        (5, 150 * 1024**2, None, 5),  # 读不到内存
        (8, 150 * 1024**2, 64 * GIB, 9),  # 超过天花板
    ],
)
def test_reservation_is_refused_when_memory_is_tight(
    rooms, monkeypatch, alive, peak, available, count
):
    monkeypatch.setattr(sysmem, "available_memory_bytes", lambda: available)
    _live(monkeypatch, alive, peak)
    before = pool.max_alive()
    monkeypatch.setattr(pool, "_cap_cache", None)
    assert pool.reserve_sessions("t", count) is False
    assert not pool._rooms
    assert pool.max_alive() == before


def test_reservation_is_withdrawn_when_memory_shrinks(rooms, monkeypatch):
    _live(monkeypatch, 5, 150 * 1024**2)
    monkeypatch.setattr(sysmem, "available_memory_bytes", lambda: int(3.2 * GIB))
    pool.reserve_sessions("t", 5)
    monkeypatch.setattr(sysmem, "available_memory_bytes", lambda: 200 * 1024**2)
    pool.reserve_sessions("t", 5)
    assert not pool._rooms


def test_reservation_ends_after_release_and_expiry(rooms, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(pool.time, "monotonic", lambda: now[0])
    _live(monkeypatch, 5, 150 * 1024**2)
    monkeypatch.setattr(sysmem, "available_memory_bytes", lambda: int(3.2 * GIB))
    pool.reserve_sessions("t", 5)
    pool.release_sessions("t")
    now[0] += pool.ROOM_GRACE - 1
    assert pool.max_alive() == 5  # 紧跟着的应用还能用上
    now[0] += 2
    _live(monkeypatch, 0, None)  # 撤掉之后按内存重新算
    monkeypatch.setattr(pool, "_cap_cache", None)
    assert pool.max_alive() == 3 and not pool._rooms
    monkeypatch.setattr(pool, "_cap_cache", None)
    _live(monkeypatch, 5, 150 * 1024**2)
    pool.reserve_sessions("t", 5)
    _live(monkeypatch, 0, None)
    now[0] += pool.ROOM_TTL + 1  # 没人撤也会自己失效
    monkeypatch.setattr(pool, "_cap_cache", None)
    assert pool.max_alive() == 3 and not pool._rooms


def test_reservation_never_exceeds_an_explicit_cap(rooms, monkeypatch):
    monkeypatch.setenv(pool.MAX_ALIVE_ENV, "3")
    _live(monkeypatch, 5, 150 * 1024**2)
    monkeypatch.setattr(sysmem, "available_memory_bytes", lambda: 64 * GIB)
    assert pool.reserve_sessions("t", 5) is False
    assert pool.max_alive() == 3


def test_reservations_of_two_tasks_add_up(rooms, monkeypatch):
    monkeypatch.setattr(sysmem, "available_memory_bytes", lambda: int(3.9 * GIB))  # 按内存只给 3 席
    monkeypatch.setattr(pool, "_room_fits", lambda count: count <= pool.MAX_ALIVE_CEILING)
    _live(monkeypatch, 0, None)
    assert pool.reserve_sessions("a", 4) is True and pool.reserve_sessions("b", 4) is True
    assert pool.max_alive() == 8
    # 合计超过天花板：后来的那个放不下，一张张来，先来的不受影响
    assert pool.reserve_sessions("c", 2) is False
    assert pool.max_alive() == 8 and set(pool._rooms) == {"a", "b"}
    assert pool.reserve_sessions("a", 4) is True  # 续期不把自己算两遍


def test_reservation_counts_what_other_tasks_hold_against_memory(rooms, monkeypatch):
    """A 的 5 条热着、可用只剩 2.5 GB：B 再要 5 条放不下。"""
    monkeypatch.setattr(sysmem, "available_memory_bytes", lambda: int(2.5 * GIB))
    _live(monkeypatch, 5, 150 * 1024**2)
    assert pool.reserve_sessions("a", 5) is True
    assert pool.reserve_sessions("b", 5) is False
    assert set(pool._rooms) == {"a"}


@pytest.mark.parametrize(("cap", "count", "fits"), [(1, 3, False), (2, 2, True), (1, 1, True)])
def test_small_tasks_respect_an_explicit_cap(rooms, monkeypatch, cap, count, fits):
    monkeypatch.setenv(pool.MAX_ALIVE_ENV, str(cap))
    assert pool.reserve_sessions("t", count) is fits


@pytest.mark.parametrize("available", [300 * 1024**2, None])
def test_small_tasks_go_one_at_a_time_when_memory_is_tight(rooms, monkeypatch, available):
    _live(monkeypatch, 0, None)
    monkeypatch.setattr(sysmem, "available_memory_bytes", lambda: available)
    assert pool.reserve_sessions("t", 3) is False


@pytest.mark.parametrize("alive", [0, 3])
def test_small_tasks_stay_parallel_on_an_ordinary_8gb_machine(rooms, monkeypatch, alive):
    _live(monkeypatch, alive, 150 * 1024**2)
    monkeypatch.setattr(sysmem, "available_memory_bytes", lambda: int(3.2 * GIB))
    assert pool.reserve_sessions("t", 3) is True


# ----------------------------- 内存读取（sysmem） ----------------------------


def test_parse_meminfo_and_vm_stat():
    assert sysmem.parse_meminfo("MemTotal: 100 kB\nMemAvailable:    2048 kB\n") == 2048 * 1024
    assert sysmem.parse_meminfo("MemTotal: 100 kB\n") is None
    vm = (
        "Mach Virtual Memory Statistics: (page size of 16384 bytes)\n"
        "Pages free:                               10.\n"
        "Pages inactive:                           20.\n"
        "Pages speculative:                        30.\n"
    )
    assert sysmem.parse_vm_stat(vm) == 60 * 16384
    assert sysmem.parse_vm_stat("garbage") is None


@pytest.mark.parametrize("platform", ["win32", "darwin", "linux", "freebsd13"])
def test_unreadable_memory_is_none_on_every_platform(monkeypatch, platform):
    def boom():
        raise OSError("denied")

    monkeypatch.setattr(sys, "platform", platform)
    for name in ("_windows", "_macos", "_linux"):
        monkeypatch.setattr(sysmem, name, boom)
    assert sysmem.available_memory_bytes() is None


def test_non_positive_reading_is_none(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(sysmem, "_linux", lambda: 0)
    assert sysmem.available_memory_bytes() is None


# ------------------------------ 淘汰 / 冷启动 -------------------------------


class Worker:
    def __init__(self, script, entry="main"):
        self.script_name = script
        self.entry = entry
        self.python = sys.executable
        self.build_failed = False
        self.running = True
        self.last_used = 0.0

    def alive(self):
        return self.running

    def shutdown(self):
        self.running = False


@pytest.fixture
def rig(monkeypatch, tmp_path):
    spawned = []
    monkeypatch.setattr(pool, "_workers", {})
    monkeypatch.setattr(pool, "_pending_retirements", {})
    monkeypatch.setattr(pool, "_last_acquired", threading.local())
    monkeypatch.setattr(pool, "COLD_ACQUIRE_OBSERVER", None)
    monkeypatch.setattr(pool, "ENVIRONMENT_DECIDERS", [])
    monkeypatch.setattr(pool, "resolve_worker_python", lambda *a, **kw: (sys.executable, "test"))
    monkeypatch.setattr(pool, "_refuse_if_mutating", lambda *a: None)
    monkeypatch.setattr(pool.launcher_mod, "prewarm", lambda *a: None)
    monkeypatch.setattr(pool, "_schedule_prune", lambda: None)
    monkeypatch.setattr(pool, "generation_stale", lambda worker: False)
    monkeypatch.setattr(pool, "_remap_current", lambda *a: True)
    monkeypatch.setattr(pool, "_workdir_gate", lambda *a: None)

    def new_worker(script, figures_dir, entry, **kw):
        spawned.append(script)
        return Worker(script, entry)

    monkeypatch.setattr(pool, "_new_worker", new_worker)
    ticks = iter(range(1, 10_000))
    monkeypatch.setattr(pool.time, "time", lambda: float(next(ticks)))

    class Rig:
        project = str(tmp_path)
        cold = spawned

        def take(self, script, purpose=pool.PURPOSE_FOREGROUND):
            with pool.acquire_purpose(purpose):
                w, _ = pool.acquire(script, self.project, "main")
            w._lease_until = 0.0  # 调用方发出了第一条请求：租约结束
            return w

        def alive(self):
            return sorted(w.script_name for w in pool._workers.values() if w.alive())

    return Rig()


def _rotate(rig, scripts, rounds):
    for _ in range(rounds):
        for name in scripts:
            rig.take(name)


@pytest.mark.parametrize("scripts", [2, 3])
def test_few_scripts_never_cold_start_twice(rig, monkeypatch, scripts):
    monkeypatch.setattr(pool, "MAX_ALIVE", 3)
    _rotate(rig, [f"s{i}.py" for i in range(scripts)], rounds=10)
    assert len(rig.cold) == scripts


@pytest.mark.parametrize(
    ("cap", "scripts", "cold_five", "cold_total"),
    [(3, 4, 14, 46), (3, 6, 26, 98), (4, 6, 21, 69), (5, 6, 16, 40)],
)
def test_rotation_preserves_hot_sessions_without_raising_the_cap(
    rig, monkeypatch, cap, scripts, cold_five, cold_total
):
    """同一批 5 轮回归语料，另测到 Windows Lab 的 1 轮预热 + 20 轮正式采样。"""
    monkeypatch.setattr(pool, "MAX_ALIVE", cap)
    names = [f"s{i}.py" for i in range(scripts)]
    reference = []
    previous = None
    for turn in range(21):
        for name in names:
            # 旧的纯 LRU 每次都重建，包括前 5 轮。
            assert name not in reference
            reference = [*reference, name][-cap:]
            current = rig.take(name)
            assert current.alive() and current.script_name == name
            assert previous is None or not getattr(previous, "_evicted", False)
            assert len(rig.alive()) <= cap
            previous = current
        if turn == 4:
            assert len(rig.cold) <= cold_five
    assert len(rig.cold) <= cold_total


def test_rotation_ends_on_changed_order_and_never_overrides_a_lease(rig, monkeypatch):
    monkeypatch.setattr(pool, "MAX_ALIVE", 3)
    scripts = ["a.py", "b.py", "c.py", "d.py"]
    _rotate(rig, scripts, rounds=1)
    a, b, c = [rig.take(name) for name in scripts[:3]]
    b._lease_until = float("inf")
    rig.take("d.py")
    assert a._evicted and rig.alive() == ["b.py", "c.py", "d.py"]
    b._lease_until = 0
    rig.take("new.py")
    assert b._evicted and c.alive()
    assert rig.alive() == ["c.py", "d.py", "new.py"]


def test_irregular_foreground_and_neighbours_still_follow_lru(rig, monkeypatch):
    monkeypatch.setattr(pool, "MAX_ALIVE", 3)
    _rotate(rig, ["a.py", "b.py", "c.py", "d.py", "b.py", "a.py"], rounds=1)
    rig.take("b.py", pool.PURPOSE_NEIGHBOUR)
    rig.take("c.py")
    assert rig.alive() == ["a.py", "b.py", "c.py"]


def test_visit_history_is_bounded_and_does_not_follow_the_user_to_another_project(
    rig, monkeypatch, tmp_path
):
    monkeypatch.setattr(pool, "MAX_ALIVE", 3)
    scripts = ["a.py", "b.py", "c.py", "d.py"]
    _rotate(rig, scripts, rounds=12)
    visits = rig.take("d.py")._foreground_visits
    old = list(visits)
    assert len(old) == 4 * pool.MAX_ALIVE_CEILING
    assert all(isinstance(v, int) for v in old)
    rig.take("d.py", pool.PURPOSE_NEIGHBOUR)
    other = tmp_path / "second"
    other.mkdir()
    rig.project = str(other)
    w = rig.take("a.py")
    assert len(w._foreground_visits) == 1
    assert list(visits) == old


@pytest.mark.parametrize("scripts", [4, 6])
def test_adaptive_cap_removes_the_cliff(rig, monkeypatch, adaptive, scripts):
    monkeypatch.setattr(sysmem, "available_memory_bytes", lambda: 8 * GIB)
    assert pool.max_alive() == 8
    _rotate(rig, [f"s{i}.py" for i in range(scripts)], rounds=5)
    assert len(rig.cold) == scripts  # 每个脚本只冷启动一次


def test_first_full_pool_rechecks_before_discarding_small_figures(rig, adaptive, monkeypatch):
    """上限先按空池估成 4。四张小图建好以后实际还够六张，不应先冷启动一轮。"""
    reads = []

    def available():
        assert not pool._lock.locked()
        reads.append(len(rig.alive()))
        return 4600 * 1024**2 - reads[-1] * 100 * 1024**2

    monkeypatch.setattr(sysmem, "available_memory_bytes", available)
    scripts = [f"s{i}.py" for i in range(6)]
    _rotate(rig, scripts[:4], rounds=3)
    assert reads == [0] and pool.max_alive() == 4
    # 后台补图不触发二次体检，也不挤掉前台。
    with pytest.raises(pool.WorkerError) as deferred:
        rig.take(scripts[4], pool.PURPOSE_NEIGHBOUR)
    assert deferred.value.code == pool.BACKGROUND_DEFERRED
    assert reads == [0]
    _rotate(rig, scripts, rounds=20)
    assert len(rig.cold) == 6
    assert reads == [0, 4] and pool.max_alive() == 6


@pytest.mark.parametrize(("free_mib", "expected"), [(0, 3), (900, 3), (2000, 6)])
def test_rechecked_budget_cannot_keep_growing_with_demand(
    rig, adaptive, monkeypatch, free_mib, expected
):
    reads = []

    def available():
        reads.append(len(rig.alive()))
        mib = 6100 if len(reads) == 1 else free_mib
        return mib * 1024**2 or None

    monkeypatch.setattr(sysmem, "available_memory_bytes", available)
    _rotate(rig, [f"s{i}.py" for i in range(7)], rounds=10)
    assert reads == [0, 6]
    assert pool.max_alive() == expected
    assert len(rig.alive()) == expected


def _small_sessions(rig, monkeypatch, *, free=2900):
    """模拟开五张小图后还剩 2900 MiB。固定按每张 500 MiB 计只能留五张。"""
    monkeypatch.setattr(
        sysmem,
        "available_memory_bytes",
        lambda: (free if len(rig.alive()) >= 5 else 5100) * 1024**2,
    )
    names = [f"s{i}.py" for i in range(6)]
    # 首次估计能容纳五张。给每个已完成的会话各自的进程身份。
    for i, name in enumerate(names[:5]):
        w = rig.take(name)
        w.built = True
        w.child_pid = i + 10
        w.lock = threading.Lock()
    return names


def test_resident_peaks_can_keep_six_small_figures_on_rotation(rig, adaptive, monkeypatch):
    calls = []

    def measured(pid):
        assert not pool._lock.locked()
        calls.append(pid)
        return 130 * 1024**2

    monkeypatch.setattr(sysmem, "worker_peak_bytes", measured)
    names = _small_sessions(rig, monkeypatch)
    assert pool.max_alive() == 5
    with pytest.raises(pool.WorkerError) as deferred:
        rig.take(names[5], pool.PURPOSE_NEIGHBOUR)
    assert deferred.value.code == pool.BACKGROUND_DEFERRED
    assert not calls
    _rotate(rig, names, 21)
    assert len(rig.cold) == 6
    assert pool.max_alive() == 6
    assert sorted(calls) == list(range(10, 15))


@pytest.mark.parametrize(
    "case",
    ["unreadable", "large", "busy", "building", "reused", "changed", "pending", "sometimes-small"],
)
def test_extra_seat_needs_a_complete_stable_measurement(rig, adaptive, monkeypatch, case):
    _small_sessions(rig, monkeypatch)
    first, *_, last = pool._workers.values()
    if case == "busy":
        first._holds = 1
    if case == "building":
        first.built = False
    if case == "reused":
        first.child_pid = last.child_pid
    if case == "pending":
        pool._pending_retirements[("other",)] = [Worker("closing.py")]

    def measured(pid):
        if pid == last.child_pid:
            if case == "unreadable":
                return None
            if case == "large":
                return 251 * 1024**2
            if case == "changed":
                first.child_pid += 100
        # 都是小图也不代表总量够。每张留 400 MiB，另一个新会话预留 500 MiB。
        return (200 if case == "sometimes-small" else 100) * 1024**2

    monkeypatch.setattr(sysmem, "worker_peak_bytes", measured)
    assert pool.max_alive(incoming=("p", "next")) == 5


def test_credit_expires_on_replacement_or_when_actual_peak_grows(rig, adaptive, monkeypatch):
    from dataclasses import replace

    _small_sessions(rig, monkeypatch)
    monkeypatch.setattr(sysmem, "worker_peak_bytes", lambda pid: 100 * 1024**2)
    assert pool.max_alive(incoming=("p", "new")) == 6
    first, *_ = pool._workers.values()
    first.child_pid += 20
    assert pool.max_alive() == 5
    monkeypatch.setattr(pool, "_cap_cache", None)
    sixth = rig.take("sixth.py")
    sixth.built = True
    sixth.lock = threading.Lock()
    sixth.child_pid = 55
    assert pool.max_alive() == 6
    assert pool.max_alive(incoming=("p", "seventh")) == 6

    # 先确认六条都还小，可保留。接着两张图变大，缓存到期后不能把额外一席当作普通上限沿用。
    monkeypatch.setattr(pool, "_cap_cache", replace(pool._cap_cache, measured=-1e9))
    assert pool.max_alive() == 6
    monkeypatch.setattr(
        sysmem, "worker_peak_bytes", lambda pid: (400 if pid >= 30 else 100) * 1024**2
    )
    monkeypatch.setattr(pool, "_cap_cache", replace(pool._cap_cache, measured=-1e9))
    assert pool.max_alive() == 5


def test_peak_counters_are_optional_and_only_for_valid_process_ids(monkeypatch):
    seen = []

    def denied(pid):
        seen.append(pid)
        raise OSError("unavailable")

    monkeypatch.setattr(sysmem, "_windows_peak", denied)
    monkeypatch.setattr(sysmem.sys, "platform", "linux")
    assert sysmem.worker_peak_bytes(101) is None
    monkeypatch.setattr(sysmem.sys, "platform", "win32")
    for bad in (0, -1, None, True, 2**32 + 101):
        assert sysmem.worker_peak_bytes(bad) is None
    assert not seen
    assert sysmem.worker_peak_bytes(101) is None
    assert seen == [101]


@pytest.mark.parametrize(
    ("mode", "expected"), [("open", None), ("read", None), ("empty", None), ("ok", 200)]
)
def test_windows_peak_uses_both_counters_and_closes_handle(monkeypatch, mode, expected):
    import ctypes
    from types import SimpleNamespace

    handle = 2**36 + 99
    closed = []

    def acquire(rights, inherit, pid):
        assert rights == 0x1000 and not inherit and pid == 101
        return 0 if mode == "open" else handle

    def query(received, pointer, size):
        assert received == handle
        counters = pointer._obj
        assert counters.cb == size == 8 + 8 * ctypes.sizeof(ctypes.c_size_t)
        counters.PeakWorkingSetSize = 120
        counters.PeakPagefileUsage = 0 if mode == "empty" else 200
        return mode != "read"

    def close(value):
        closed.append(value)
        return True

    library = SimpleNamespace(OpenProcess=acquire, K32GetProcessMemoryInfo=query, CloseHandle=close)
    monkeypatch.setattr(ctypes, "WinDLL", lambda *_args, **_kw: library, raising=False)
    assert sysmem._windows_peak(101) == expected
    assert acquire.restype is ctypes.c_void_p
    assert query.argtypes[0] is close.argtypes[0] is ctypes.c_void_p
    assert closed == ([] if mode == "open" else [handle])


@pytest.mark.skipif(sys.platform != "win32", reason="Windows process counters")
def test_windows_peak_of_current_process():
    import os

    assert (sysmem.worker_peak_bytes(os.getpid()) or 0) > 0


def test_recheck_is_shared_and_keeps_hot_queries_out_of_the_probe(rig, adaptive, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    reads = []
    entered, release = threading.Event(), threading.Event()

    def available():
        reads.append(1)
        if len(reads) == 2:
            entered.set()
            assert release.wait(5)
        return 4100 * 1024**2

    monkeypatch.setattr(sysmem, "available_memory_bytes", available)
    _rotate(rig, [f"s{i}.py" for i in range(4)], rounds=1)
    with ThreadPoolExecutor(max_workers=3) as threads:
        try:
            first = threads.submit(pool.max_alive, incoming=("p", "fifth"))
            assert entered.wait(5)
            second = threads.submit(pool.max_alive, incoming=("p", "sixth"))
            hit = threads.submit(pool.max_alive, incoming=next(iter(pool._workers)))
            assert hit.result(timeout=2) == 4
            assert not pool._lock.locked()
        finally:
            release.set()
        assert first.result(timeout=5) == second.result(timeout=5) == 6
    assert len(reads) == 2


def test_full_pool_does_not_count_dead_workers_or_reprobe_failed_reads(rig, adaptive, monkeypatch):
    reads = []

    def available():
        reads.append(1)
        return 4100 * 1024**2 if len(reads) == 1 else None

    monkeypatch.setattr(sysmem, "available_memory_bytes", available)
    _rotate(rig, [f"s{i}.py" for i in range(4)], rounds=1)
    worker = next(iter(pool._workers.values()))
    worker.running = False
    assert pool.max_alive(incoming=("p", "next")) == 4
    assert len(reads) == 1
    worker.running = True
    _rotate(rig, ["new.py", "another.py", "third.py", "fourth.py"], rounds=3)
    assert pool.max_alive() == pool.MIN_ALIVE
    assert len(reads) == 2


# ------------------- 正在收尾的会话不算「关不掉」 -------------------


def _retiring_workers(monkeypatch, shutdown):
    """会进退役账本的会话（真 `EngineWorker` 的形状），关停行为由 `shutdown(worker)` 定。"""

    class Retirable(Worker):
        def _terminate_and_reap(self, graceful=True):
            return self.shutdown()

        def shutdown(self):
            return shutdown(self)

    monkeypatch.setattr(pool, "_new_worker", lambda script, d, entry, **kw: Retirable(script))


def test_more_figures_than_sessions_wait_for_closing_sessions(rig, monkeypatch):
    """12 张图同时要画、上限 3：被挤掉的会话还在收尾时，后来的排队等名额，一张都不报错。"""
    monkeypatch.setattr(pool, "MAX_ALIVE", 3)

    def slow_close(worker):
        time.sleep(0.05)
        worker.running = False
        return True

    _retiring_workers(monkeypatch, slow_close)
    errors, start = [], threading.Barrier(12)

    def one(i):
        start.wait()
        try:
            rig.take(f"s{i}.py")
        except pool.WorkerError as exc:
            errors.append(exc.code)

    threads = [threading.Thread(target=one, args=(i,)) for i in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert not any(t.is_alive() for t in threads)
    assert errors == []


def test_waiting_for_a_slot_does_not_hold_the_pool_lock(rig, monkeypatch):
    """等名额时别的热会话照常能取；收尾一完，等的那张立刻放行。"""
    monkeypatch.setattr(pool, "MAX_ALIVE", 1)
    release = threading.Event()

    def close(worker):
        release.wait(20)
        worker.running = False
        return True

    _retiring_workers(monkeypatch, close)
    rig.take("a.py")
    hot = rig.take("b.py")  # 挤掉 a：a 卡在收尾里，占着唯一的名额
    got = []
    waiter = threading.Thread(target=lambda: got.append(rig.take("c.py")))
    waiter.start()
    waiter.join(0.2)
    assert waiter.is_alive() and not got
    assert rig.take("b.py") is hot
    release.set()
    waiter.join(10)
    assert got and got[0].script_name == "c.py"


def test_a_failed_close_still_refuses_at_once(rig, monkeypatch):
    """关闭没被确认的不是「正在收尾」：照旧当场拒绝，名额不放宽。"""
    monkeypatch.setattr(pool, "MAX_ALIVE", 1)
    closed = threading.Event()

    def fail(worker):
        closed.set()
        return False

    _retiring_workers(monkeypatch, fail)
    rig.take("a.py")
    rig.take("b.py")
    assert closed.wait(5)
    t0 = time.monotonic()
    with pytest.raises(pool.WorkerError) as caught:
        rig.take("c.py")
    assert caught.value.code == "session_dead"
    assert time.monotonic() - t0 < pool.RETIRE_WAIT / 2


def test_waiting_for_a_slot_is_bounded(rig, monkeypatch):
    monkeypatch.setattr(pool, "MAX_ALIVE", 1)
    monkeypatch.setattr(pool, "RETIRE_WAIT", 0.2)
    release = threading.Event()
    _retiring_workers(monkeypatch, lambda worker: release.wait(20))
    rig.take("a.py")
    rig.take("b.py")
    try:
        with pytest.raises(pool.WorkerError) as caught:
            rig.take("c.py")
        assert caught.value.code == "session_dead"
    finally:
        release.set()


# ------------------------------ 意图：邻居 --------------------------------


def test_default_purpose_is_foreground_and_unknown_is_rejected():
    assert pool.current_purpose() == pool.PURPOSE_FOREGROUND
    with pytest.raises(ValueError), pool.acquire_purpose("whenever"):
        pass
    with pool.acquire_purpose(pool.PURPOSE_NEIGHBOUR):
        assert pool.current_purpose() == pool.PURPOSE_NEIGHBOUR
    assert pool.current_purpose() == pool.PURPOSE_FOREGROUND


def test_neighbour_hit_does_not_refresh_lru(rig, monkeypatch):
    monkeypatch.setattr(pool, "MAX_ALIVE", 3)
    a = rig.take("a.py")
    before = a.last_used
    rig.take("a.py", pool.PURPOSE_NEIGHBOUR)
    assert a.last_used == before
    rig.take("a.py")
    assert a.last_used > before


def test_neighbour_is_deferred_instead_of_evicting_a_foreground_session(rig, monkeypatch):
    monkeypatch.setattr(pool, "MAX_ALIVE", 3)
    for name in ("a.py", "b.py", "c.py"):
        rig.take(name)
    with pytest.raises(pool.WorkerError) as caught:
        rig.take("n.py", pool.PURPOSE_NEIGHBOUR)
    assert caught.value.code == pool.BACKGROUND_DEFERRED
    assert rig.alive() == ["a.py", "b.py", "c.py"]
    assert rig.cold == ["a.py", "b.py", "c.py"]  # 连会话都没起
    # 同一个请求换成前台：照旧淘汰最久未用的
    rig.take("n.py")
    assert rig.alive() == ["b.py", "c.py", "n.py"]


def test_neighbour_cold_starts_when_there_is_room(rig, monkeypatch):
    monkeypatch.setattr(pool, "MAX_ALIVE", 3)
    rig.take("a.py")
    n = rig.take("n.py", pool.PURPOSE_NEIGHBOUR)
    assert n.alive() and n._background_only is True
    assert rig.alive() == ["a.py", "n.py"]


def test_background_only_sessions_are_evicted_before_foreground_ones(rig, monkeypatch):
    monkeypatch.setattr(pool, "MAX_ALIVE", 3)
    n = rig.take("n.py", pool.PURPOSE_NEIGHBOUR)  # 最先建、last_used 最小也是最先走
    rig.take("a.py")
    rig.take("b.py")
    # 让邻居的 last_used 比前台还新：优先级仍然让它先走
    n.last_used = 10_000.0
    rig.take("c.py")
    assert n._evicted is True
    assert rig.alive() == ["a.py", "b.py", "c.py"]


def test_foreground_touch_promotes_a_background_session(rig, monkeypatch):
    monkeypatch.setattr(pool, "MAX_ALIVE", 3)
    n = rig.take("n.py", pool.PURPOSE_NEIGHBOUR)
    rig.take("n.py")  # 用户进了这张图
    assert n._background_only is False


def test_neighbour_rebuild_of_a_dead_session_counts_only_the_others(rig, monkeypatch):
    monkeypatch.setattr(pool, "MAX_ALIVE", 2)
    rig.take("a.py")
    n = rig.take("n.py")
    n.running = False  # 死了：重建它不占额外名额
    again = rig.take("n.py", pool.PURPOSE_NEIGHBOUR)
    assert again is not n and again.alive()
    # 池里另一条（a）加上新建的 n 刚好 2 条，没有挤掉任何人
    assert rig.alive() == ["a.py", "n.py"]


# ------------------------------- HTTP 契约 --------------------------------


@pytest.fixture
def client():
    app_mod.app.config["TESTING"] = True
    app_mod.reset_projects()
    yield app_mod.app.test_client()
    app_mod.reset_projects()
    from tavotto.engine import project_watch

    project_watch.stop()


def _open_project(client, tmp_path):
    import pymupdf

    figs = tmp_path / "figs"
    figs.mkdir()
    doc = pymupdf.open()
    doc.new_page(width=100, height=50)
    doc.save(figs / "p1.pdf")
    doc.close()
    client.post("/api/projects/open", json={"path": str(figs)})


class _Worker:
    built = True
    rev = 1

    def override(self, stem, patches, preview_dpi=None, inline_svg=False):
        return {"manifest": {"elements": []}, "warnings": []}


@pytest.fixture
def seen(monkeypatch):
    purposes = []

    def get(*a, **kw):
        purposes.append(pool.current_purpose())
        return _Worker()

    monkeypatch.setattr(
        app_mod.engine_registry.Registry,
        "for_stem",
        lambda self, s: {"script": "x.py", "entry": "main", "cost": "light"},
    )
    monkeypatch.setattr(app_mod.engine_pool, "get", get)
    return purposes


def test_render_without_purpose_is_foreground(client, tmp_path, seen):
    _open_project(client, tmp_path)
    resp = client.post("/api/engine/render", json={"id": "p1.pdf", "patches": []})
    assert resp.status_code == 200
    assert seen == [pool.PURPOSE_FOREGROUND]


def test_render_passes_the_neighbour_purpose_down(client, tmp_path, seen):
    _open_project(client, tmp_path)
    resp = client.post(
        "/api/engine/render", json={"id": "p1.pdf", "patches": [], "purpose": "neighbour"}
    )
    assert resp.status_code == 200
    assert seen == [pool.PURPOSE_NEIGHBOUR]


def test_render_rejects_an_unknown_purpose(client, tmp_path, seen):
    _open_project(client, tmp_path)
    resp = client.post("/api/engine/render", json={"id": "p1.pdf", "patches": [], "purpose": "x"})
    assert resp.status_code == 400
    assert resp.get_json()["code"] == "invalid_purpose"
    assert seen == []


def test_deferred_background_render_is_409_without_events_or_toast(
    client, tmp_path, monkeypatch, seen
):
    _open_project(client, tmp_path)
    events = []
    monkeypatch.setattr(app_mod, "sse_publish", lambda kind, data=None: events.append(kind))

    def full(*a, **kw):
        raise pool.WorkerError("full", code=pool.BACKGROUND_DEFERRED)

    monkeypatch.setattr(app_mod.engine_pool, "get", full)
    resp = client.post(
        "/api/engine/render", json={"id": "p1.pdf", "patches": [], "purpose": "neighbour"}
    )
    assert resp.status_code == 409
    body = resp.get_json()
    assert body["code"] == pool.BACKGROUND_DEFERRED and body["deferred"] is True
    assert events == []  # 没有 render.preparing / render.failed（后者前端会弹失败提示）


def test_purpose_set_and_deferred_code_match_the_frontend():
    """严格同源对（same-origin-pairs.md）：后端意图闭集 / 暂缓码 ↔ `web/src/lib/renderPurpose.ts`。"""
    import re
    from pathlib import Path

    ts = (Path(__file__).resolve().parents[1] / "web/src/lib/renderPurpose.ts").read_text(
        encoding="utf-8"
    )
    union = re.search(r"export type RenderPurpose = ([^\n]+)", ts)
    assert union is not None
    assert tuple(re.findall(r"'([a-z]+)'", union.group(1))) == pool.PURPOSES
    code = re.search(r"RENDER_DEFERRED_CODE = '([a-z_]+)'", ts)
    assert code is not None and code.group(1) == pool.BACKGROUND_DEFERRED


def test_render_response_keeps_the_acquire_segment_timings(client, tmp_path, rig, monkeypatch):
    """handler 拆成 `_api_engine_render_body` 之后，worker_get_ms 与池分段（#1637）仍在 timings 里。"""
    _open_project(client, tmp_path)

    class Hot(Worker):
        built = True
        rev = 1

        def override(self, stem, patches, preview_dpi=None, inline_svg=False):
            return {
                "manifest": {"elements": []},
                "warnings": [],
                "timings": {"canvas_draw_ms": 1.0},
            }

    monkeypatch.setattr(pool, "_new_worker", lambda script, fd, entry, **kw: Hot(script, entry))
    monkeypatch.setattr(
        app_mod.engine_registry.Registry,
        "for_stem",
        lambda self, s: {"script": "x.py", "entry": "main", "cost": "light"},
    )
    resp = client.post("/api/engine/render", json={"id": "p1.pdf", "patches": []})
    assert resp.status_code == 200
    timings = resp.get_json()["timings"]
    assert "worker_get_ms" in timings and timings["canvas_draw_ms"] == 1.0
    assert set(pool.ACQUIRE_SEGMENTS) & set(timings), timings


# --------------------------- 上限不自激振荡 --------------------------------


def _sessions(monkeypatch, n):
    monkeypatch.setattr(pool, "_workers", {("k", i): Worker(f"s{i}.py") for i in range(n)})


def test_cap_does_not_shrink_as_pool_sessions_use_memory(adaptive, monkeypatch):
    """同一台机器：每多一个活会话，available 就少一个估计值；上限不许因此下降。"""
    total_free = 8 * GIB  # 没有任何会话时的空闲内存
    caps = []
    for alive in range(0, 9):
        _sessions(monkeypatch, alive)
        monkeypatch.setattr(pool, "_cap_cache", None)
        monkeypatch.setattr(
            sysmem,
            "available_memory_bytes",
            lambda alive=alive: total_free - alive * pool.SESSION_MEMORY_ESTIMATE,
        )
        caps.append(pool.max_alive())
    assert caps == [caps[0]] * len(caps)
    assert caps[0] >= 6


def test_cap_hysteresis_keeps_hot_sessions_at_the_boundary(rig, adaptive, monkeypatch):
    """边界值附近内存来回抖动：已存活的热会话不被反复淘汰。"""
    base = 4 * GIB + 100  # 刚好够 4 个
    jitter = iter([0, -300 * 1024**2, 0, -300 * 1024**2, 0, 0])

    def available():  # 会话占着内存：available = 空闲基数 − 活会话 × 估计值 ± 抖动
        alive = sum(1 for w in pool._workers.values() if w.alive())
        return base - alive * pool.SESSION_MEMORY_ESTIMATE + next(jitter)

    monkeypatch.setattr(sysmem, "available_memory_bytes", available)

    def expire():  # 让缓存窗口过期，下一次 max_alive() 重新读内存
        monkeypatch.setattr(pool, "_cap_cache", pool._Capacity(-1e9, pool._cap_cache.limit, False))

    first = pool.max_alive()
    assert first == 4
    scripts = [f"s{i}.py" for i in range(first)]
    _rotate(rig, scripts, rounds=1)
    colds = len(rig.cold)
    for _ in range(4):  # 抖动的读数（边界上下）：上限维持，轮流渲染零新增冷启动
        expire()
        assert pool.max_alive() == first
        _rotate(rig, scripts, rounds=1)
    assert len(rig.cold) == colds


def test_cap_still_shrinks_on_real_memory_pressure(adaptive, monkeypatch):
    monkeypatch.setattr(sysmem, "available_memory_bytes", lambda: 8 * GIB)
    assert pool.max_alive() == 8
    monkeypatch.setattr(pool, "_cap_cache", pool._Capacity(-1e9, 8, False))
    monkeypatch.setattr(sysmem, "available_memory_bytes", lambda: 2 * GIB)
    assert pool.max_alive() == 3


def test_vm_stat_uses_an_absolute_path(monkeypatch):
    seen = []

    class Done:
        returncode = 0
        stdout = "page size of 4096 bytes\nPages free: 1.\n"

    monkeypatch.setattr(sysmem.subprocess, "run", lambda cmd, **kw: seen.append(cmd) or Done())
    assert sysmem._macos() == 4096
    assert seen == [["/usr/bin/vm_stat"]]


# ------------------- 后台意图在真正发请求那一刻也不刷新 LRU -------------------


def test_neighbour_dispatch_does_not_refresh_last_used_on_a_reused_session(
    rig, monkeypatch, tmp_path
):
    """从 acquire 一路到真正发出请求（WorkerdWorker._call_observed）：邻居复用前台会话时 `last_used` 不动。"""

    class Client:
        def call(self, op, **kw):
            return {"ok": True, "session_id": "s-1"}

    monkeypatch.setattr(
        pool, "select_worker_python", lambda: ("/usr/bin/python3", pool.SOURCE_SYSTEM)
    )
    monkeypatch.setattr(
        pool,
        "_new_worker",
        lambda script, fd, entry, **kw: pool.WorkerdWorker(script, fd, entry, client=Client()),
    )
    fg = rig.take("a.py")
    old = fg.last_used = 1.0
    with pool.acquire_purpose(pool.PURPOSE_NEIGHBOUR):
        w, _ = pool.acquire("a.py", rig.project, "main")
        assert w is fg
        with contextlib.suppress(pool.WorkerError):
            w.ensure_built()  # 真正发请求（走 _call_observed）
    assert fg.last_used == old
    # 前台发请求照旧刷新
    with contextlib.suppress(pool.WorkerError):
        fg.ensure_built()
    assert fg.last_used > old


def test_both_control_planes_stamp_last_used_through_the_purpose_aware_helper():
    """两条控制面（Python 池 / workerd）在 dispatch 处只经 `_note_dispatch`，不自己写 `last_used`。"""
    import ast
    import inspect

    for cls, name in (
        (pool.EngineWorker, "_request_observed"),
        (pool.WorkerdWorker, "_call_observed"),
    ):
        tree = ast.parse(
            inspect.getsource(getattr(cls, name)).lstrip()
            if False
            else __import__("textwrap").dedent(inspect.getsource(getattr(cls, name)))
        )
        calls = [
            n
            for n in ast.walk(tree)
            if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "_note_dispatch"
        ]
        writes = [
            n
            for n in ast.walk(tree)
            if isinstance(n, ast.Attribute)
            and n.attr == "last_used"
            and isinstance(n.ctx, ast.Store)
        ]
        assert calls and not writes, name
