"""宿主驱动的修复会话（ADR 0248 第 2 期）的引擎侧：`fixhost` + `fixsession` 的 host 模式 + `ReadScope` 收紧。

判据的主语：

* **看门狗对宿主会话的空闲期限**：宿主在等用户回话，空闲 `STALL_IDLE`（120 s）不能被判成卡住；空闲到 `HOST_IDLE` 才算；
* **读取范围的根集合**：`include_home=False` 时主目录不在可读根里，项目 / 解释器前缀 / 授权根在；凭据硬拦照旧；
* **`host_confirmed` 只活在那一次调用里**：调用结束就清掉，下一次没预览过的调用拿不到它；
* **预览的有效期与一次性**：过期的预览不能当许可。
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from tavotto.engine import fixhost, fixsession
from tavotto.engine.fixtools import readscope


@pytest.fixture
def box(tmp_path, monkeypatch):
    home = tmp_path / "home"
    proj = home / "proj"
    proj.mkdir(parents=True)
    cfg, data = tmp_path / "cfg", tmp_path / "data"
    cfg.mkdir()
    data.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("TAVOTTO_CONFIG_DIR", str(cfg))
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(data))
    (cfg / "config.json").write_bytes(b'{"ai": {"providers": []}}')
    (proj / "fig.py").write_text("import matplotlib\n", encoding="utf-8")
    fixhost.reset_for_tests()
    yield type("Box", (), {"home": home, "proj": proj, "tmp": tmp_path})
    fixhost.reset_for_tests()


def _start(box, **kw):
    return fixhost.start(project_root=box.proj, script="fig.py", project_id="p1", **kw)


def test_host_session_is_not_stalled_by_the_cli_idle_limit_but_by_its_own(box, monkeypatch):
    monkeypatch.setattr(fixsession, "WATCH_TICK", 0.05)
    fix_id = _start(box)["fix_id"]
    s = fixsession.SESSIONS.session(fix_id, "p1")
    assert s.host is True
    s.last_progress = time.monotonic() - (fixsession.STALL_IDLE + 60)  # CLI 会话在这里已经算卡住
    time.sleep(0.4)
    assert s.stalled is None, "宿主在等用户回话，不能按 CLI 的空闲期限判卡住"
    monkeypatch.setattr(fixsession, "HOST_IDLE", 1.0)
    s.last_progress = time.monotonic() - 5
    deadline = time.monotonic() + 3
    while s.stalled is None and time.monotonic() < deadline:
        time.sleep(0.05)
    assert s.stalled and s.stalled["reason"] == fixsession.STALL_IDLE_CODE


def test_read_scope_without_home_keeps_project_prefixes_and_extra_roots(tmp_path):
    home = tmp_path / "home"
    proj = home / "proj"
    other = home / "other"
    extra = tmp_path / "authorized"
    prefix = tmp_path / "venv"
    for d in (proj, other, extra, prefix):
        d.mkdir(parents=True)
    for d in (proj, other, extra, prefix):
        (d / "a.txt").write_text("x", encoding="utf-8")
    scope = readscope.ReadScope(
        home=home,
        project_root=proj,
        env_prefixes=[prefix],
        extra_roots=[extra],
        include_home=False,
    )
    assert scope.check(str(proj / "a.txt")).ok
    assert scope.check(str(prefix / "a.txt")).ok
    assert scope.check(str(extra / "a.txt")).ok
    assert scope.check(str(other / "a.txt")).reason == readscope.REASON_OUTSIDE
    assert scope.check("~/proj/a.txt").ok  # `~` 仍按主目录展开
    wide = readscope.ReadScope(home=home, project_root=proj)
    assert wide.check(str(other / "a.txt")).ok  # 默认（桌面 / CLI 会话）不变
    (proj / ".env").write_text("T=1", encoding="utf-8")
    assert scope.check(str(proj / ".env")).reason == readscope.REASON_DENIED


def test_host_context_scope_is_tight_by_default_and_follows_the_bridge_arguments(box):
    wide_dir = box.home / "elsewhere"
    wide_dir.mkdir()
    (wide_dir / "d.csv").write_text("x", encoding="utf-8")
    fix_id = _start(box)["fix_id"]
    s = fixsession.SESSIONS.session(fix_id, "p1")
    assert s.ctx.scope.check(str(wide_dir / "d.csv")).reason == readscope.REASON_OUTSIDE
    fixhost.reset_for_tests()
    fix_id = _start(box, read_home=True)["fix_id"]
    s = fixsession.SESSIONS.session(fix_id, "p1")
    assert s.ctx.scope.check(str(wide_dir / "d.csv")).ok


def test_host_confirmed_only_lives_inside_the_confirmed_call(box):
    fix_id = _start(box)["fix_id"]
    s = fixsession.SESSIONS.session(fix_id, "p1")
    plan = {"summary": "做点什么"}
    fixhost.call(fix_id, "propose_fix", plan)  # 预览
    assert s.ctx.host_confirmed is False
    out = fixhost.call(fix_id, "propose_fix", plan, explicit_confirm=True)
    assert "approved" in out["result"]
    assert s.ctx.host_confirmed is False  # 调用一结束就清
    again = fixhost.call(fix_id, "propose_fix", plan, explicit_confirm=True)
    assert again["status"] == fixhost.STATUS_CONFIRM  # 没有新的预览，上一次的许可不留着


def test_an_expired_preview_is_not_a_permission(box, monkeypatch):
    fix_id = _start(box)["fix_id"]
    plan = {"summary": "做点什么"}
    fixhost.call(fix_id, "propose_fix", plan)
    monkeypatch.setattr(fixhost, "PREVIEW_TTL", -1.0)
    fixhost.call(fix_id, "propose_fix", plan)  # 重新预览，但立刻过期
    out = fixhost.call(fix_id, "propose_fix", plan, explicit_confirm=True)
    assert out["status"] == fixhost.STATUS_CONFIRM


def test_digest_binds_tool_and_every_argument():
    a = fixhost.digest_of("install_packages", {"env": "e", "packages": ["x"]})
    assert a == fixhost.digest_of("install_packages", {"packages": ["x"], "env": "e"})  # 键序无关
    assert a != fixhost.digest_of("install_packages", {"env": "e", "packages": ["y"]})
    assert a != fixhost.digest_of("run_command", {"env": "e", "packages": ["x"]})


def test_desktop_and_host_share_one_environment_helper():
    from tavotto import app as appmod

    class Plan:
        interpreter = None
        environment = None

    class Sess:
        plan = Plan()

    assert appmod._fix_session_env(Sess()) == fixhost.environment_of(Sess()) == {}
    # 桌面端点不再自己写一份：app 里的函数体只是转交
    import inspect

    assert "environment_of" in inspect.getsource(appmod._fix_session_env)


def test_script_must_stay_inside_the_project(box):
    (box.tmp / "outside.py").write_text("x=1\n", encoding="utf-8")
    for bad in ("../../outside.py", str(box.tmp / "outside.py"), ""):
        with pytest.raises(fixsession.FixError) as e:
            fixhost.start(project_root=box.proj, script=bad, project_id="p1")
        assert e.value.code == "fix_script_outside_project"
    link = box.proj / "link.py"
    try:
        link.symlink_to(box.tmp / "outside.py")
    except OSError:
        pytest.skip("symlinks unavailable")
    with pytest.raises(fixsession.FixError):
        fixhost.start(project_root=box.proj, script="link.py", project_id="p1")


def test_shutdown_settles_unfinished_sessions_and_releases_their_slot(box):
    fix_id = _start(box)["fix_id"]
    fixhost.shutdown()
    s = fixsession.SESSIONS.session(fix_id, "p1")
    assert s.state == fixsession.STATE_FINISHED and s.outcome == fixsession.OUTCOME_CANCELLED
    assert fixsession.SESSIONS.active() is None
    _ = Path  # 占位：路径库已导入供后续用例


# --------------------------------------------------------------------------- 跨进程环境锁
def test_env_file_lock_excludes_a_second_holder_and_is_released_afterwards(box):
    from tavotto.engine import envfilelock, envlease

    py = str(box.tmp / "venv" / "bin" / "python")
    with envfilelock.hold("k", py):
        with pytest.raises(envlease.EnvironmentBusy) as e:
            with envfilelock.hold("k", py):
                pass
        assert e.value.code == envlease.ENVIRONMENT_MUTATING
        with envfilelock.hold("k", str(box.tmp / "other" / "python")):  # 别的环境不受影响
            pass
    with envfilelock.hold("k", py):  # 放手之后又能拿
        pass


def test_pool_mutating_environment_takes_the_cross_process_lock(box):
    from tavotto.engine import envfilelock, pool

    py = str(box.tmp / "venv" / "bin" / "python")
    with envfilelock.hold("x", py):
        with pytest.raises(pool.EnvironmentBusy):
            with pool.mutating_environment("x", py, shutdown=False):
                raise AssertionError("不该进到这里")


def test_env_file_lock_fails_open_when_the_lock_file_cannot_be_made(box, monkeypatch):
    from tavotto.engine import envfilelock

    def boom(*a, **k):
        raise PermissionError("read-only")

    monkeypatch.setattr(envfilelock.os, "open", boom)
    ran = []
    with envfilelock.hold("k", str(box.tmp / "p")):
        ran.append(1)
    assert ran == [1]
