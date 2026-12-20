"""撤销一次受管环境安装（ADR 0239 D4-3）：被取代的那一代在撤销保留期内留在磁盘上，撤销 = `active` 切回它。

判据的主语：**manifest 的 active / 账 / undo 登记**、**磁盘上各代解释器文件在不在**、**`undo_install` 的返回码与异常码**、
**项目记着的环境决策**。真实的 `managedenv`、真实的 `_run_generation` / `_commit_generation` / `retire_unused` / `mutating_environment`，
只有 pip / 建 venv / 自检用替身（同 `test_fixrollback_managed.py`）。
"""

from __future__ import annotations

import threading
import time

import pytest

from tavotto.engine import config, deprepair, envlease, managedenv, pool, projectenv


@pytest.fixture
def box(tmp_path, monkeypatch):
    home = tmp_path / "home"
    proj = home / "proj"
    proj.mkdir(parents=True)
    cfg, data = tmp_path / "cfg", tmp_path / "data"
    cfg.mkdir()
    data.mkdir()
    for k in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(k, str(home))
    monkeypatch.setenv("TAVOTTO_CONFIG_DIR", str(cfg))
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(data))
    (cfg / "config.json").write_bytes(b'{"ai": {"providers": []}}')
    envlease.reset_for_tests()

    def create_venv(project, generation, base):
        py = managedenv.generation_python(project, generation)
        py.parent.mkdir(parents=True, exist_ok=True)
        py.write_bytes(b"")
        return True, ""

    monkeypatch.setattr(managedenv, "create_generation_venv", create_venv)
    monkeypatch.setattr(deprepair, "_run", lambda *a, **k: (0, ""))
    monkeypatch.setattr(deprepair, "_run_pip_install", lambda *a, **k: ("", ""))
    monkeypatch.setattr(deprepair, "_verify_imports", lambda *a, **k: None)
    monkeypatch.setattr(deprepair, "_verify_distributions", lambda *a, **k: [])
    monkeypatch.setattr(deprepair, "worker_self_test", lambda python: {"ok": True})
    monkeypatch.setattr(deprepair, "_versions_of", lambda *a, **k: {})
    monkeypatch.setattr(deprepair, "_freeze", lambda python: "")
    monkeypatch.setattr(deprepair, "inventory", lambda python: {})
    monkeypatch.setattr(deprepair, "_private_runtime_of", lambda base: "")
    monkeypatch.setattr(deprepair.privatepython, "retire_unused", lambda **k: None)
    monkeypatch.setattr(deprepair, "_note_unreadable_installs", lambda *a, **k: None)
    monkeypatch.setattr(deprepair, "_provider_receipt", lambda *a, **k: [])
    monkeypatch.setattr(deprepair, "_schedule_undo_expiry", lambda project: None)
    monkeypatch.setattr(deprepair, "UNDO_IDLE_WAIT_S", 0.2)  # 一直忙的用例不必真等满 8 秒
    monkeypatch.setattr(managedenv, "python_version_of", lambda python: "3.12")
    monkeypatch.setattr(projectenv, "probe_environment", lambda python, *a, **k: {"ok": True})
    monkeypatch.setattr(deprepair, "base_python", lambda *a, **k: "/base/python")
    yield type("Box", (), {"proj": str(proj)})
    envlease.reset_for_tests()


REC = {
    "distribution": "lmfit",
    "import_name": "lmfit",
    "specifier": "",
    "resolution_source": "project_declared",
}


def install(box, name: str, *, undoable=True, rec=REC):
    job = deprepair._GenerationJob(
        progress_id=f"pid-{name}",
        project=box.proj,
        script="",
        delta=(),
        constraints=(),
        hashes={},
        require_hashes=False,
        needed_imports=(),
        record=(rec,),
        reason="test",
        identity=name * 12,
        emit=lambda state, **kw: kw.get("result") or {},
        on_log=lambda text: None,
        undoable=undoable,
    )
    return deprepair._run_generation(job, threading.Event())


def gen_dirs(box) -> set[str]:
    root = managedenv.env_dir(box.proj) / managedenv.ENVS_DIRNAME
    return {p.name for p in root.iterdir()} if root.exists() else set()


def test_the_install_notice_is_recorded_in_memory_at_commit(box, monkeypatch):
    """准备报告轮询零 I/O：「已为本次运行安装 …」在提交那一刻记进内存里的进度记录，报告只读它（#3107 CI）。"""
    for pid in ("pid-a", "pid-b"):
        monkeypatch.setitem(deprepair._progress, pid, {"state": "running", "plan_id": pid})
    install(box, "a", undoable=False)
    assert "managed_install" not in deprepair.progress("pid-a")  # 不可撤销的换代不说
    second = install(box, "b")["generation"]
    notice = deprepair.progress("pid-b")["managed_install"]
    assert notice == deprepair.managed_install_notice(managedenv.undo_record(box.proj))
    assert notice["id"].startswith(f"{second}:") and notice["names"]


def test_undo_switches_back_to_previous_generation_and_restores_ledger(box):
    first = install(box, "a", undoable=False)["generation"]
    managedenv.record_install(
        box.proj,
        import_name="old",
        distribution="old",
        requested_specifier="",
        resolved_version="1",
        reason="r",
    )
    before = managedenv.ledger_entries(box.proj)
    second = install(box, "b")["generation"]
    assert managedenv.active_generation(box.proj) == second
    # 旧代在撤销保留期内不被回收
    assert first in gen_dirs(box)
    undo = managedenv.undo_record(box.proj)
    assert undo and undo["generation"] == first and undo["names"] == ["lmfit"]
    assert any(e["distribution"] == "lmfit" for e in managedenv.ledger_entries(box.proj))

    out = deprepair.undo_install(box.proj)

    assert out == {"undone": True, "names": ["lmfit"]}
    assert managedenv.active_generation(box.proj) == first
    assert managedenv.ledger_entries(box.proj) == before
    assert managedenv.undo_record(box.proj) is None
    assert managedenv.python_of(box.proj) == str(managedenv.generation_python(box.proj, first))
    assert second not in gen_dirs(box)  # 被撤销的新一代随后回收，不泄漏磁盘


def test_undo_of_first_generation_returns_to_no_environment(box):
    gen = install(box, "a")["generation"]
    assert managedenv.python_of(box.proj)
    deprepair.undo_install(box.proj)
    assert managedenv.python_of(box.proj) is None
    assert gen not in gen_dirs(box)
    assert managedenv.ledger_entries(box.proj) == []
    # 之后仍能装：新一代照常建
    again = install(box, "c")["generation"]
    assert managedenv.python_of(box.proj) == str(managedenv.generation_python(box.proj, again))


def test_next_generation_releases_held_generation(box):
    first = install(box, "a", undoable=False)["generation"]
    install(box, "b")
    assert first in gen_dirs(box)
    install(box, "c")  # 又换代：登记换成「b」，a 不再受保护
    assert first not in gen_dirs(box)
    undo = managedenv.undo_record(box.proj)
    assert undo and undo["generation"] != first


def test_expired_undo_is_not_held_and_is_refused(box, monkeypatch):
    first = install(box, "a", undoable=False)["generation"]
    install(box, "b")
    monkeypatch.setattr(managedenv, "UNDO_TTL_S", -1)
    assert managedenv.undo_record(box.proj) is None
    with pytest.raises(deprepair.RepairError) as e:
        deprepair.undo_install(box.proj)
    assert e.value.code == deprepair.ERROR_UNDO_UNAVAILABLE
    managedenv.retire_unused(box.proj, in_use=lambda p: False)
    assert first not in gen_dirs(box)  # 过期后回收，不泄漏


def test_in_place_package_change_voids_undo(box):
    install(box, "a", undoable=False)
    install(box, "b")
    managedenv.clear_undo(box.proj)
    with pytest.raises(deprepair.RepairError) as e:
        deprepair.undo_install(box.proj)
    assert e.value.code == deprepair.ERROR_UNDO_UNAVAILABLE


def test_non_undoable_install_registers_nothing(box):
    install(box, "a", undoable=False)
    install(box, "b", undoable=False)
    assert managedenv.undo_record(box.proj) is None


def test_undo_refused_while_environment_is_mutating(box):
    install(box, "a", undoable=False)
    second = install(box, "b")["generation"]
    key = deprepair._env_key(deprepair.TARGET_MANAGED, "", box.proj)
    with pool.mutating_environment(
        key, str(managedenv.generation_python(box.proj, second)), shutdown=False
    ):
        with pytest.raises(deprepair.RepairError) as e:
            deprepair.undo_install(box.proj)
    assert e.value.code == deprepair.ERROR_BUSY
    assert managedenv.active_generation(box.proj) == second  # 零副作用
    assert managedenv.undo_record(box.proj) is not None


class _FakeWorker:
    """池里 worker 的最小替身：`python`、`lock`（EngineWorker 请求期间持有；WorkerdWorker 只是不持有的兼容占位）、`_holds`（`hold()` 计数）。"""

    def __init__(self, python: str):
        self.python = python
        self.lock = threading.Lock()
        self._holds = 0
        self._lease_until = 0.0
        self._evicted = False


@pytest.fixture
def fake_pool(monkeypatch):
    workers: dict = {}
    retired: list = []
    monkeypatch.setattr(pool, "_workers", workers)
    monkeypatch.setattr(pool, "_remember_retirements", lambda victims: None)
    monkeypatch.setattr(pool, "_shutdown_retired", lambda key, w: retired.append(key))
    return workers, retired


def _two_generations(box):
    install(box, "a", undoable=False)
    second = install(box, "b")["generation"]
    return second, str(managedenv.generation_python(box.proj, second))


def test_undo_refused_while_workerd_style_worker_has_inflight_request(box, fake_pool):
    """WorkerdWorker 的请求期间 `lock` 不被持有，在飞请求只体现在 `hold()` 的计数里。"""
    workers, retired = fake_pool
    second, python = _two_generations(box)
    w = _FakeWorker(python)
    w._holds = 1
    workers["k"] = w
    with pytest.raises(deprepair.RepairError) as e:
        deprepair.undo_install(box.proj)
    assert e.value.code == deprepair.ERROR_BUSY
    assert managedenv.active_generation(box.proj) == second  # 零副作用
    assert managedenv.undo_record(box.proj) is not None
    assert workers == {"k": w} and retired == []  # worker 没被摘、没被关


def test_undo_refused_while_engine_worker_holds_its_lock(box, fake_pool):
    workers, retired = fake_pool
    second, python = _two_generations(box)
    w = _FakeWorker(python)
    w.lock.acquire()
    workers["k"] = w
    with pytest.raises(deprepair.RepairError) as e:
        deprepair.undo_install(box.proj)
    assert e.value.code == deprepair.ERROR_BUSY
    assert managedenv.active_generation(box.proj) == second
    assert workers == {"k": w} and retired == []


@pytest.mark.parametrize("how", ["holds", "lock"])
def test_undo_waits_out_a_short_request_instead_of_refusing(box, fake_pool, monkeypatch, how):
    """图刚出来时应用自己的渲染还在飞：点一次「撤销」就该成功，不该让用户等它结束再点（#3134）。
    等待期间不立 `_evicted`、不占换代租约——那条请求照常跑完。"""
    monkeypatch.setattr(deprepair, "UNDO_IDLE_WAIT_S", 30)
    workers, retired = fake_pool
    second, python = _two_generations(box)
    w = _FakeWorker(python)
    if how == "holds":
        w._holds = 1
    else:
        w.lock.acquire()
    workers["k"] = w
    seen: list = []
    key = deprepair._env_key(deprepair.TARGET_MANAGED, "", box.proj)
    real_sleep, polls = time.sleep, []

    def finish_after_a_few_polls(s):
        polls.append(s)
        seen.append((w._evicted, managedenv.active_generation(box.proj) == second))
        with pool.mutating_environment(key, python, shutdown=False):  # 租约没被等待的一方占着
            pass
        if len(polls) == 3:
            w._holds = 0
            if how == "lock":
                w.lock.release()
        real_sleep(0)

    monkeypatch.setattr(deprepair.time, "sleep", finish_after_a_few_polls)
    retire, tries = pool.retire_idle_workers_using, []
    monkeypatch.setattr(
        pool, "retire_idle_workers_using", lambda python: tries.append(python) or retire(python)
    )
    assert deprepair.undo_install(box.proj)["undone"] is True
    assert seen == [(False, True)] * 3
    assert len(tries) == 1  # 只在看到空闲之后才立牌，等待期间一次都不立
    assert retired == ["k"] and managedenv.active_generation(box.proj) != second


def test_undo_waits_out_a_short_environment_lease(box, monkeypatch):
    """同一刻也可能是环境检查占着租约：同样等它过去，不报「有脚本正在运行」。"""
    monkeypatch.setattr(deprepair, "UNDO_IDLE_WAIT_S", 30)
    second, python = _two_generations(box)
    key = deprepair._env_key(deprepair.TARGET_MANAGED, "", box.proj)
    lease = pool.mutating_environment(key, python, shutdown=False)
    lease.__enter__()
    polls: list = []

    def release_on_second_poll(s):
        polls.append(s)
        if len(polls) == 2:
            lease.__exit__(None, None, None)

    monkeypatch.setattr(deprepair.time, "sleep", release_on_second_poll)
    assert deprepair.undo_install(box.proj)["undone"] is True
    assert len(polls) == 2
    assert managedenv.active_generation(box.proj) != second


def test_a_fresh_session_lease_does_not_block_undo_and_the_late_request_is_fenced(box, fake_pool):
    """普通渲染每次取会话都立 30 秒租约、命中缓存就不发请求：拿租约判在用，跑完脚本半分钟内撤销都被拒（#3107 e2e）。
    租约不算在用；那个「取到了、还没发」的窗口由句柄上的 `_evicted` 关——迟到的请求按 LRU 淘汰那条路换会话重来。"""
    workers, retired = fake_pool
    second, python = _two_generations(box)
    w = _FakeWorker(python)
    w._lease_until = time.monotonic() + 30
    workers["k"] = w
    deprepair.undo_install(box.proj)
    assert workers == {} and retired == ["k"]
    assert w._evicted is True
    assert managedenv.active_generation(box.proj) != second


def test_a_refused_undo_puts_the_fence_back_as_it_was(box, fake_pool):
    """先立牌再判在用：判出在用就整体放弃，牌摘回原样（本来就被 LRU 淘汰的那条保持淘汰）。"""
    workers, retired = fake_pool
    second, python = _two_generations(box)
    busy, idle, already = _FakeWorker(python), _FakeWorker(python), _FakeWorker(python)
    busy._holds = 1
    already._evicted = True
    workers.update(busy=busy, idle=idle, already=already)
    with pytest.raises(deprepair.RepairError) as e:
        deprepair.undo_install(box.proj)
    assert e.value.code == deprepair.ERROR_BUSY
    assert busy._evicted is False and idle._evicted is False and already._evicted is True
    assert len(workers) == 3 and retired == []
    assert managedenv.active_generation(box.proj) == second


def test_undo_retires_idle_workers_of_the_undone_generation_only(box, fake_pool):
    workers, retired = fake_pool
    second, python = _two_generations(box)
    other = _FakeWorker("/somewhere/else/python")
    other._holds = 1  # 别的环境上在用的 worker 不影响这次撤销
    workers["mine"] = _FakeWorker(python)
    workers["other"] = other
    deprepair.undo_install(box.proj)
    assert "mine" not in workers and "other" in workers
    assert retired == ["mine"]
    assert managedenv.active_generation(box.proj) != second


def test_undo_refused_when_previous_interpreter_is_gone(box):
    first = install(box, "a", undoable=False)["generation"]
    install(box, "b")
    managedenv.generation_python(box.proj, first).unlink()
    with pytest.raises(deprepair.RepairError) as e:
        deprepair.undo_install(box.proj)
    assert e.value.code == deprepair.ERROR_UNDO_UNAVAILABLE


def test_undo_restores_remembered_environment_only_if_still_pointing_at_new_generation(box):
    first = install(box, "a", undoable=False)["generation"]
    projectenv.remember(
        box.proj, str(managedenv.generation_python(box.proj, first)), automatic=False, trigger="t"
    )
    prior = config.project_settings(box.proj).get(projectenv.SETTINGS_KEY)
    second = install(box, "b")["generation"]
    # 提交时 `remember` 在 `_commit_generation` 里把决策指向新一代；这里手动模拟用户之后自己改选了别的
    projectenv.remember(
        box.proj, "/somewhere/else/python", automatic=False, trigger="user_selected"
    )
    deprepair.undo_install(box.proj)
    kept = config.project_settings(box.proj).get(projectenv.SETTINGS_KEY)
    assert kept.get("python") == "/somewhere/else/python"  # 用户改选的不碰
    assert prior and second


def test_a_fenced_request_waits_for_the_undo_to_hand_over_before_retaking_a_session(tmp_path):
    """Codex #3107 P2：迟到请求被收走后马上重取，撤销事务还握着租约，重取撞上 `environment_mutating` 直接报给用户。
    重取前等租约交接（`envlease.wait_while_mutating`）：撤销一放手就醒、此刻不再算在改动中。"""
    from tavotto.engine import envlease

    envlease.reset_for_tests()
    python = str(tmp_path / "gen2" / "bin" / "python")
    entered, release, waited = threading.Event(), threading.Event(), {}

    def undo():
        with pool.mutating_environment("tavotto_managed:x", python, shutdown=False):
            entered.set()
            release.wait(5)

    t = threading.Thread(target=undo)
    t.start()
    assert entered.wait(5)
    with pytest.raises(pool.WorkerError) as e:
        pool._refuse_if_mutating(python)  # 不等就重取：撞上改动中
    assert e.value.code == pool.ENVIRONMENT_MUTATING

    def late_caller():
        waited["ok"] = envlease.wait_while_mutating(python, 5)
        waited["mutating_after"] = envlease.is_mutating(python)

    c = threading.Thread(target=late_caller)
    c.start()
    time.sleep(0.05)
    assert "ok" not in waited  # 撤销还握着：在等
    release.set()
    c.join(5)
    t.join(5)
    assert waited == {"ok": True, "mutating_after": False}
    pool._refuse_if_mutating(python)  # 交接之后重取不再被拒


def test_waiting_for_an_environment_nobody_mutates_returns_at_once_and_times_out_otherwise(
    tmp_path,
):
    from tavotto.engine import envlease

    envlease.reset_for_tests()
    python = str(tmp_path / "py")
    assert envlease.wait_while_mutating(python, 0) is True  # LRU 淘汰不占租约：立即返回
    assert envlease.wait_while_mutating("", 0) is True
    with envlease.mutating("k", python):
        assert envlease.wait_while_mutating(python, 0.1) is False
