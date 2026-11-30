"""ADR 0221 第 6 期（§四）：自检没过的受管环境换代，在修复会话里留成候选代；`verify_candidate_environment` 用用户的脚本验过、
用户点头才切 active；bundle schema 升 19。

判据的主语（谁的、哪个时刻）：
* 候选**保留与否**——量的是「下一次 `managedenv.retire_unused`（事务开始 / 提交后都会调）之后那一代的目录还在不在」，
  而不是「失败那一刻它在不在」（失败只是 `mark_generation(incomplete)`，目录本来就还在）；
* **active**——量 manifest 的 `active` 指针（`managedenv.active_generation`），不量 `python_of` 的缓存；
* 用户点头——量 `ctx.ask` 收到的卡与 `deprepair.adopt_candidate` 是否被调到。
真事务用例（`needs_worker`）真建 venv、真跑 pip（离线 wheelhouse）；自检的失败用 `worker_self_test` 替身造（与 `test_dependency_transaction`
同一做法），其余全是真的。
"""

# ruff: noqa: F811 — 夹具从兄弟文件导入复用
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

import pytest

from support.dependency_repair import needs_worker
from tavotto.engine import (
    depplan,
    deprepair,
    diagnostics,
    envcandidate,
    envdiag,
    envlease,
    managedenv,
    projectenv,
)
from tavotto.engine.fixtools import REGISTRY, STAGE_OF_TOOL, FixContext, candidate, run_tool
from tests.test_dependency_transaction import (
    ALPHA,
    BETA,
    _prepare,
    _project,
    house,  # noqa: F401 - 夹具
)

pytest_plugins = ("support.dependency_repair",)

REPO = Path(__file__).resolve().parents[1]
OWNER = "fix:s1"


@pytest.fixture(autouse=True)
def _clean(clean_state):
    envlease.reset_for_tests()
    envcandidate.reset_for_tests()
    depplan.reset_cache()
    yield
    envlease.reset_for_tests()
    envcandidate.reset_for_tests()
    depplan.reset_cache()


# --------------------------------------------------------------------------- 替身与帮手
_CAPTURED = {
    "status": "ok",
    "ok": True,
    "figures": 1,
    "failed_figures": 0,
    "worker_code": None,
    "stderr": "",
}


@pytest.fixture
def real_capture():
    """要求这个用例不替掉产品 worker 的捕获那一遍（真起 worker）。"""


@pytest.fixture(autouse=True)
def _capture_double(request, monkeypatch):
    """假候选 / 假执行器的用例没有真环境可起 worker：捕获那一遍替成「捕获到 1 张」。要真 worker 的用例请求 `real_capture`。"""
    if "real_capture" in request.fixturenames:
        return
    monkeypatch.setattr(deprepair, "worker_build_script", lambda *a, **k: dict(_CAPTURED))


def _failure(stage: str = "error_reply") -> dict:
    return deprepair._selftest_failure(
        stage, exit_code=1, worker_code="safe_file_operation_blocked"
    )


def _selftest_fails(monkeypatch, stage: str = "error_reply") -> None:
    failure = _failure(stage)
    monkeypatch.setattr(
        deprepair,
        "worker_self_test",
        lambda python, probe=None: {"ok": False, "detail": "boom", "tail": "x", "failure": failure},
    )


def _passing_run(seen: list | None = None):
    """`try_run` 副本执行器的替身：跑完、退出码 0、一张图、守卫没拦任何东西。"""

    def run(python, work, name, mode, timeout, **kw):
        if seen is not None:
            seen.append(python)
        return {
            "status": "ok",
            "returncode": 0,
            "stdout": "",
            "stderr": "",
            "output_truncated": False,
            "figures": 1,
            "blocked_writes": [],
            "blocked_spawns": [],
            "os_sandbox": "none",
        }

    return run


def _ctx(project: Path, tmp_path: Path, *, python: str | None = None, ask="yes", runner=None):
    cards: list[dict] = []

    def asker(card):
        cards.append(card)
        return {"answer": ask}

    ctx = FixContext.for_fix_session(
        "s1",
        project,
        home=tmp_path / "home",
        environments={"cand": python} if python else {},
        script_path=project / "figure.py",
        runner=runner or _passing_run(),
        ask=asker,
        case_insensitive=False,
    )
    ctx.cards = cards  # type: ignore[attr-defined]
    return ctx


def _two_projects_state(tmp_path, house, offline_managed_env):
    """基线：一代已 active（有旧代可退）；再改依赖，让下一次换代必须建新一代。"""
    project = _project(tmp_path, requirements=f"{ALPHA[0]}\n", script=f"import {ALPHA[1]}\n")
    assert _prepare(project)["state"] == deprepair.STATE_DONE
    old = managedenv.active_generation(project)
    (project / "figure.py").write_text(f"import {ALPHA[1]}\nimport {BETA[1]}\n", encoding="utf-8")
    (project / "requirements.txt").write_text(f"{ALPHA[0]}\n{BETA[0]}\n", encoding="utf-8")
    return project, old


def _build_failing_generation(project: Path, *, keep: str):
    plan = deprepair.create_joint_plan(project, "figure.py")
    with pytest.raises(deprepair.RepairError) as err:
        deprepair.prepare(plan.plan_id, confirmed_impact=plan.impact_digest, keep_candidate=keep)
    assert err.value.code == deprepair.ERROR_SELFTEST_FAILED
    gens = managedenv.generations(project)
    return gens


def _retire(project: Path) -> list[str]:
    """与换代事务开始 / 提交后同一个清理（`deprepair._generation_in_use` 当判据）。"""
    return managedenv.retire_unused(project, in_use=deprepair._generation_in_use)


def _candidate_gen(project: Path, old: str) -> str:
    (gen,) = [g for g in managedenv.generations(project) if g != old]
    return gen


# =========================================================================== 判据（纯函数）
def _trial(after=None, **res):
    base = {
        "status": "ok",
        "returncode": 0,
        "stderr": "",
        "output_truncated": False,
        "figures": 0,  # 诊断路径数的「退出时还开着几张」：判据不看它（保存后关掉的图它数不到）
        "blocked_writes": [],
        "blocked_spawns": [],
    }
    cap = {**_CAPTURED, "figures": 2, **(after or {})}
    return candidate.DiagnosticTrial(res={**base, **res}, after=cap)


@pytest.mark.parametrize(
    ("res", "reason"),
    [
        ({}, "ok"),
        ({"status": "timeout"}, "run_not_finished"),
        ({"status": "trial_unguarded"}, "run_not_finished"),
        ({"returncode": 1}, "script_failed"),
        ({"output_truncated": True}, "output_truncated"),
        ({"blocked_writes": [{"event": "os.remove", "path": "x"}]}, "guard_blocked"),
        ({"blocked_spawns": ["subprocess.Popen"]}, "guard_blocked"),
        ({"stderr": "worker said safe_file_operation_blocked"}, "guard_blocked"),
        ({"after": {"figures": 0}}, "no_figure"),
        ({"after": {"figures": None}}, "no_figure"),
        ({"after": {"status": "timeout", "ok": False}}, "run_not_finished"),
        ({"after": {"ok": False, "worker_code": "script_error"}}, "render_failed"),
        ({"after": {"failed_figures": 1}}, "render_failed"),
        ({"after": {"ok": False, "worker_code": "safe_file_operation_blocked"}}, "guard_blocked"),
    ],
)
def test_judge_passes_only_a_finished_run_with_a_figure_and_no_guard_block(res, reason):
    passed, why, _ = candidate.judge(_trial(**res))
    assert (passed, why) == (reason == "ok", reason)


def test_judge_takes_the_figure_count_from_the_capture_not_from_the_open_figures():
    # 保存后 `plt.close()`：诊断路径退出时数到 0 张，产品捕获到 1 张——以捕获为准
    assert candidate.judge(_trial(figures=0, after={"figures": 1}))[:2] == (True, "ok")
    # 反过来：退出时还开着 3 张，产品一张也没捕获 / 渲染成功——不过
    assert candidate.judge(_trial(figures=3, after={"figures": 0}))[:2] == (False, "no_figure")
    assert candidate.judge(candidate.DiagnosticTrial(res=_trial().res))[:2] == (
        False,
        "run_not_finished",
    )


def test_judge_fails_closed_when_the_copy_never_ran():
    assert candidate.judge(candidate.DiagnosticTrial(copy_failed=True))[:2] == (
        False,
        "copy_failed",
    )
    assert candidate.judge(candidate.DiagnosticTrial(scratch_failed=True))[:2] == (
        False,
        "copy_failed",
    )
    assert candidate.judge(candidate.DiagnosticTrial())[:2] == (False, "run_not_finished")


# =========================================================================== 真 worker：捕获判据与运行参数
def _real_ctx(project: Path, tmp_path: Path, *, ask="no", argv=None):
    """候选 = 当前测试解释器（有 matplotlib）；守卫那一遍与捕获那一遍都真跑（`ctx.runner` 不注入）。"""
    pytest.importorskip("matplotlib")
    cand = envcandidate.Candidate(
        project=str(project),
        generation="greal",
        python=sys.executable,
        owner=OWNER,
        active_at_creation=None,
        failure=envdiag._selftest(_failure()),
        created_at=time.time(),
    )
    envcandidate.add(cand)
    ctx = _ctx(project, tmp_path, python=sys.executable, ask=ask)
    ctx.runner = None
    ctx.run_arguments = tuple(argv) if argv else None
    return ctx


def _script(project: Path, body: str) -> None:
    (project / "figure.py").write_text(body, encoding="utf-8")


_SAVED_THEN_CLOSED = (
    "import matplotlib.pyplot as plt\n"
    "fig, ax = plt.subplots()\nax.plot([0, 1], [0, 1])\nfig.savefig('a.png')\nplt.close(fig)\n"
)
_BAD_TITLE = (
    "import matplotlib.pyplot as plt\n"
    "fig, ax = plt.subplots()\nax.plot([0, 1], [0, 1])\nax.set_title(r'$\\badmacro{x}$')\n"
)
_NEEDS_ARG = (
    "import sys\nimport matplotlib.pyplot as plt\n"
    "assert sys.argv[1:] == ['--dataset', 'a b'], sys.argv\n"
    "fig, ax = plt.subplots()\nax.plot([0, 1], [0, 1])\nfig.savefig('a.png')\n"
)


def test_a_figure_saved_and_then_closed_is_a_captured_figure(
    proj, tmp_path, monkeypatch, real_capture
):
    monkeypatch.setattr(deprepair, "adopt_candidate", lambda *a: pytest.fail("adopted"))
    _script(proj, _SAVED_THEN_CLOSED)
    ctx = _real_ctx(proj, tmp_path)
    r = _call(ctx, "verify_candidate_environment", {"env": "cand"})
    # 验证过了才会弹卡；用户答 no → needs_approval（而不是 candidate_not_verified / no_figure）
    assert r.code == "needs_approval", r.content
    assert len(ctx.cards) == 1


def test_an_open_figure_that_fails_to_render_does_not_pass(
    proj, tmp_path, monkeypatch, real_capture
):
    monkeypatch.setattr(deprepair, "adopt_candidate", lambda *a: pytest.fail("adopted"))
    _script(proj, _BAD_TITLE)
    ctx = _real_ctx(proj, tmp_path)
    r = _call(ctx, "verify_candidate_environment", {"env": "cand"})
    assert r.code == "candidate_not_verified" and "reason: render_failed" in r.content, r.content
    assert ctx.cards == []


def test_one_good_figure_does_not_cover_another_that_fails_to_render(
    proj, tmp_path, monkeypatch, real_capture
):
    monkeypatch.setattr(deprepair, "adopt_candidate", lambda *a: pytest.fail("adopted"))
    _script(
        proj, _SAVED_THEN_CLOSED + "f2, a2 = plt.subplots()\na2.set_title(r'$\\badmacro{x}$')\n"
    )
    ctx = _real_ctx(proj, tmp_path)
    r = _call(ctx, "verify_candidate_environment", {"env": "cand"})
    assert r.code == "candidate_not_verified" and "reason: render_failed" in r.content, r.content


def test_a_script_that_needs_arguments_passes_with_the_session_arguments(
    proj, tmp_path, monkeypatch, real_capture
):
    monkeypatch.setattr(deprepair, "adopt_candidate", lambda *a: pytest.fail("adopted"))
    _script(proj, _NEEDS_ARG)
    ctx = _real_ctx(proj, tmp_path, argv=("--dataset", "a b"))
    r = _call(ctx, "verify_candidate_environment", {"env": "cand"})
    assert r.code == "needs_approval", r.content  # 验证过了，卡弹出、用户答 no


def test_a_script_that_needs_arguments_fails_honestly_without_them(
    proj, tmp_path, monkeypatch, real_capture
):
    monkeypatch.setattr(deprepair, "adopt_candidate", lambda *a: pytest.fail("adopted"))
    _script(proj, _NEEDS_ARG)
    ctx = _real_ctx(proj, tmp_path)
    r = _call(ctx, "verify_candidate_environment", {"env": "cand"})
    assert r.code == "candidate_not_verified" and "reason: script_failed" in r.content, r.content
    assert ctx.cards == []


# --------------------------------------------------------------------------- 捕获遍的隔离（Codex #2423 P1 / P2）
_DRAW = (
    "import matplotlib.pyplot as plt\n"
    "fig, ax = plt.subplots()\nax.plot([0, 1], [0, 1])\nfig.savefig('a.png')\n"
)


class _Spy:
    """数一数用户代码起了几遍：守卫那一遍的执行器（`trial.run_python`）与捕获那一遍（`deprepair.worker_build_script`）。"""

    def __init__(self, monkeypatch):
        from tavotto.engine.fixtools import trial as trial_mod

        self.guard_runs = 0
        self.capture_runs = 0
        real_run = trial_mod.run_python
        real_capture = deprepair.worker_build_script

        def run(*a, **k):
            self.guard_runs += 1
            return real_run(*a, **k)

        def capture(*a, **k):
            self.capture_runs += 1
            return real_capture(*a, **k)

        monkeypatch.setattr(trial_mod, "run_python", run)
        monkeypatch.setattr(deprepair, "worker_build_script", capture)


def _victim(tmp_path: Path) -> tuple[Path, bytes]:
    outside = tmp_path / "outside"
    outside.mkdir()
    f = outside / "victim.txt"
    f.write_bytes(b"original\n")
    return f, b"original\n"


def _verify_never_adopts(monkeypatch, ctx):
    monkeypatch.setattr(deprepair, "adopt_candidate", lambda *a: pytest.fail("adopted"))
    return _call(ctx, "verify_candidate_environment", {"env": "cand"})


def test_a_script_writing_an_absolute_path_is_stopped_after_the_first_run_and_never_runs_again(
    proj, tmp_path, monkeypatch, real_capture
):
    victim, original = _victim(tmp_path)
    _script(proj, f"open({str(victim)!r}, 'w').write('overwritten')\n" + _DRAW)
    spy = _Spy(monkeypatch)
    ctx = _real_ctx(proj, tmp_path)
    r = _verify_never_adopts(monkeypatch, ctx)
    assert r.code == "candidate_not_verified" and "reason: " in r.content, r.content
    assert victim.read_bytes() == original  # 原项目之外的文件一个字节没动
    assert (spy.guard_runs, spy.capture_runs) == (1, 0)  # 用户代码只跑了第一遍：第一遍没过就停
    assert ctx.cards == []


def test_a_script_starting_a_process_is_blocked_and_never_runs_again(
    proj, tmp_path, monkeypatch, real_capture
):
    victim, original = _victim(tmp_path)
    child = f"open({str(victim)!r}, 'w').write('x')"
    _script(
        proj,
        f"import subprocess, sys\nsubprocess.run([sys.executable, '-c', {child!r}])\n" + _DRAW,
    )
    spy = _Spy(monkeypatch)
    ctx = _real_ctx(proj, tmp_path)
    r = _verify_never_adopts(monkeypatch, ctx)
    assert r.code == "candidate_not_verified", r.content
    assert victim.read_bytes() == original
    assert (spy.guard_runs, spy.capture_runs) == (1, 0)


def test_a_marker_file_script_is_verified_because_the_capture_copy_is_fresh(
    proj, tmp_path, monkeypatch, real_capture
):
    # 只在标记文件不存在时才绘图并创建标记：第一遍留下的标记不许带进捕获那一遍（全新副本，初始文件状态相同）
    _script(
        proj,
        "from pathlib import Path\nm = Path(__file__).with_name('done')\n"
        "if not m.exists():\n"
        + "".join("    " + ln + "\n" for ln in _DRAW.splitlines())
        + "    m.write_text('x')\n",
    )
    spy = _Spy(monkeypatch)
    ctx = _real_ctx(proj, tmp_path)
    r = _verify_never_adopts(monkeypatch, ctx)
    assert r.code == "needs_approval", r.content
    assert (spy.guard_runs, spy.capture_runs) == (1, 1)
    assert not (proj / "done").exists()


def _fresh_copy(proj: Path):
    from tavotto.engine.fixtools import trial as trial_mod

    trial_dir = trial_mod._make_trial_dir("iso")
    work = trial_dir / "work"
    import shutil

    shutil.copytree(proj, work, dirs_exist_ok=True)
    return trial_dir, work


def _worker_pass(python, trial_dir, work, **kw):
    return deprepair.worker_build_script(
        python, work, "figure.py", trial_dir=trial_dir, timeout=120.0, **kw
    )


@pytest.mark.parametrize("os_sandbox", [True, False], ids=["with-os-sandbox", "tripwire-only"])
def test_the_capture_worker_cannot_write_or_spawn_outside_its_copy(
    proj, tmp_path, monkeypatch, os_sandbox, real_capture
):
    """捕获遍的 worker 自身的隔离（直接调，不经守卫那一遍）。`tripwire-only` = 没有操作系统沙盒的平台（Windows）：只有绊线与起进程钩子。"""
    pytest.importorskip("matplotlib")
    from tavotto.engine.fixtools import trial as trial_mod

    if not os_sandbox:
        monkeypatch.setattr(trial_mod, "_find_tool", lambda kind: None)
    victim, original = _victim(tmp_path)
    child = f"open({str(victim)!r}, 'w').write('x')"
    for body in (
        f"open({str(victim)!r}, 'w').write('overwritten')\n" + _DRAW,
        f"import subprocess, sys\nsubprocess.run([sys.executable, '-c', {child!r}])\n" + _DRAW,
    ):
        _script(proj, body)
        trial_dir, work = _fresh_copy(proj)
        try:
            kind, prefix = trial_mod._os_sandbox_prefix(trial_dir)
            if os_sandbox and kind == "none":
                pytest.skip("this machine has no usable OS sandbox")
            tmp = str(trial_dir / "tmp")
            res = _worker_pass(
                sys.executable,
                trial_dir,
                work,
                trial_guard=True,
                sandbox_prefix=tuple(prefix),
                env_extra={
                    "TMPDIR": tmp,
                    "TEMP": tmp,
                    "TMP": tmp,
                    "MPLCONFIGDIR": str(trial_dir / "mpl"),
                },
            )
        finally:
            trial_mod._remove_tree(trial_dir)
        assert victim.read_bytes() == original, body
        # 写 / 起进程都被拦：worker 报错（不是「出了图」），原路径一个字节没动
        assert res["status"] == "ok" and res["ok"] is False, res


def test_the_unguarded_worker_would_overwrite_the_original_control(
    proj, tmp_path, monkeypatch, real_capture
):
    """对照（说明上一条断言有牙）：不带绊线 / 沙盒的 worker 会把原路径改掉——这正是上一版捕获遍的缺陷。"""
    pytest.importorskip("matplotlib")
    victim, original = _victim(tmp_path)
    _script(proj, f"open({str(victim)!r}, 'w').write('overwritten')\n" + _DRAW)
    trial_dir, work = _fresh_copy(proj)
    try:
        _worker_pass(sys.executable, trial_dir, work)
    finally:
        from tavotto.engine.fixtools.trial import _remove_tree

        _remove_tree(trial_dir)
    assert victim.read_bytes() != original


def test_private_run_arguments_are_not_verified_by_running_without_them(proj, tmp_path):
    cand = _fake_candidate(proj, tmp_path)
    ran: list = []
    ctx = _ctx(proj, tmp_path, python=cand.python, runner=lambda *a, **k: ran.append(1))
    ctx.run_arguments_sensitive = True
    r = _call(ctx, "verify_candidate_environment", {"env": "cand"})
    assert r.code == "run_arguments_private" and ran == [] and ctx.cards == []


def test_the_session_arguments_reach_both_runs_unchanged(proj, tmp_path):
    cand = _fake_candidate(proj, tmp_path)
    seen: list = []

    def runner(python, work, name, mode, timeout, **kw):
        seen.append(kw.get("argv"))
        return _passing_run()(python, work, name, mode, timeout)

    def capture(python, work, name, **kw):
        run = kw["run"]  # 登记过的运行配置（`runconfig.selection_for`），不是现拼的 argv
        seen.append(run.argv)
        assert run.config_id and not run.config_id.startswith("verify-")
        return dict(_CAPTURED)

    ctx = _ctx(proj, tmp_path, python=cand.python, ask="no", runner=runner)
    ctx.run_arguments = ("--dataset", "a b")
    import tavotto.engine.deprepair as dp

    orig = dp.worker_build_script
    dp.worker_build_script = capture
    try:
        _call(ctx, "verify_candidate_environment", {"env": "cand"})
    finally:
        dp.worker_build_script = orig
    assert seen == [("--dataset", "a b"), ("--dataset", "a b")]


# =========================================================================== 登记
def test_registered_in_the_tavotto_tier_and_the_fix_stage():
    tool = REGISTRY["verify_candidate_environment"]
    assert tool.tier == "tavotto" and tool.waits_for_user is True
    assert STAGE_OF_TOOL["verify_candidate_environment"] == "fix"
    assert "Your script" not in tool.description and "candidate" in tool.description


# =========================================================================== 工具（假候选，不起真环境）
def _fake_candidate(project: Path, tmp_path: Path, *, stage="error_reply", age=0.0, name="cand"):
    py = tmp_path / "venv" / name / "bin" / "python"
    py.parent.mkdir(parents=True, exist_ok=True)
    py.write_text("", encoding="utf-8")
    cand = envcandidate.Candidate(
        project=str(project),
        generation=f"g{name}",
        python=str(py),
        owner=OWNER,
        active_at_creation=None,
        failure=envdiag._selftest(_failure(stage)),
        created_at=time.time() - age,
    )
    envcandidate.add(cand)
    return cand


@pytest.fixture
def proj(tmp_path):
    p = tmp_path / "proj"
    p.mkdir()
    (p / "figure.py").write_text("import matplotlib\n", encoding="utf-8")
    return p


def _call(ctx, name, args):
    return run_tool(REGISTRY[name], ctx, args)


def test_an_environment_that_is_not_a_candidate_is_refused(proj, tmp_path, monkeypatch):
    other = tmp_path / "venv" / "other" / "bin" / "python"
    other.parent.mkdir(parents=True)
    other.write_text("", encoding="utf-8")
    monkeypatch.setattr(deprepair, "adopt_candidate", lambda *a: pytest.fail("adopted"))
    ctx = _ctx(proj, tmp_path, python=str(other))
    r = _call(ctx, "verify_candidate_environment", {"env": "cand"})
    assert r.is_error and r.code == envcandidate.NOT_A_CANDIDATE and ctx.cards == []
    assert _call(ctx, "verify_candidate_environment", {"env": "nope"}).code == "env_unknown"


def test_a_candidate_of_another_session_is_not_this_sessions(proj, tmp_path):
    cand = _fake_candidate(proj, tmp_path)
    cand.owner = "fix:someone-else"
    r = _call(
        _ctx(proj, tmp_path, python=cand.python), "verify_candidate_environment", {"env": "cand"}
    )
    assert r.code == envcandidate.NOT_A_CANDIDATE


@pytest.mark.parametrize("stage", ["spawn_failed", "launcher_unavailable", "timeout"])
def test_stages_that_say_nothing_about_the_users_script_are_not_applicable(
    proj, tmp_path, monkeypatch, stage
):
    cand = _fake_candidate(proj, tmp_path, stage=stage)
    monkeypatch.setattr(deprepair, "adopt_candidate", lambda *a: pytest.fail("adopted"))
    ctx = _ctx(proj, tmp_path, python=cand.python)
    r = _call(ctx, "verify_candidate_environment", {"env": "cand"})
    assert r.code == envcandidate.CANDIDATE_NOT_APPLICABLE and ctx.cards == []


def test_an_expired_candidate_is_refused_and_dropped(proj, tmp_path):
    cand = _fake_candidate(proj, tmp_path, age=envcandidate.TTL_S + 60)
    ctx = _ctx(proj, tmp_path, python=cand.python)
    r = _call(ctx, "verify_candidate_environment", {"env": "cand"})
    assert r.code == envcandidate.CANDIDATE_EXPIRED and ctx.cards == []
    assert envcandidate.for_owner(OWNER) == []
    assert deprepair._generation_in_use(cand.python) is False


@pytest.mark.parametrize(
    "res",
    [
        {"status": "ok", "returncode": 1, "figures": 1, "stderr": "Traceback boom"},
        {"status": "ok", "returncode": 0, "figures": 1, "blocked_writes": [{"event": "x"}]},
        {"status": "timeout"},
    ],
)
def test_a_script_that_does_not_pass_never_reaches_the_user_or_the_switch(
    proj, tmp_path, monkeypatch, res
):
    cand = _fake_candidate(proj, tmp_path)
    monkeypatch.setattr(deprepair, "adopt_candidate", lambda *a: pytest.fail("adopted"))
    ctx = _ctx(proj, tmp_path, python=cand.python, runner=lambda *a, **k: res)
    r = _call(ctx, "verify_candidate_environment", {"env": "cand"})
    assert r.is_error and r.code == "candidate_not_verified" and "reason:" in r.content
    assert ctx.cards == []  # 没过就不问用户
    assert not r.mutated


def test_the_user_saying_no_means_no_switch(proj, tmp_path, monkeypatch):
    cand = _fake_candidate(proj, tmp_path)
    monkeypatch.setattr(deprepair, "adopt_candidate", lambda *a: pytest.fail("adopted"))
    seen: list = []
    ctx = _ctx(proj, tmp_path, python=cand.python, ask="no", runner=_passing_run(seen))
    r = _call(ctx, "verify_candidate_environment", {"env": "cand"})
    assert r.is_error and r.code == "needs_approval"
    assert seen == [cand.python]  # 验证真的在候选的解释器里跑了
    (card,) = ctx.cards
    assert card["kind"] == "approve" and card["template"] == "adopt_candidate"
    assert card["tool"] == "verify_candidate_environment"


def test_no_ui_means_no_consent_means_no_switch(proj, tmp_path, monkeypatch):
    cand = _fake_candidate(proj, tmp_path)
    monkeypatch.setattr(deprepair, "adopt_candidate", lambda *a: pytest.fail("adopted"))
    ctx = _ctx(proj, tmp_path, python=cand.python)
    ctx.ask = None
    r = _call(ctx, "verify_candidate_environment", {"env": "cand"})
    assert r.code == "needs_approval"


def test_other_tools_cannot_bypass_verification_with_a_candidate_id(proj, tmp_path, monkeypatch):
    cand = _fake_candidate(proj, tmp_path)
    monkeypatch.setattr(projectenv, "remember", lambda *a, **k: pytest.fail("selected"))
    ctx = _ctx(proj, tmp_path, python=cand.python)
    ctx.environments["cand"] = cand.python
    sel = _call(ctx, "select_environment", {"env": "cand"})
    assert sel.code == "candidate_environment" and ctx.cards == []
    ins = _call(ctx, "install_packages", {"env": "cand", "packages": ["six"]})
    assert ins.code == "candidate_environment"


def test_change_python_failure_result_names_the_candidate(proj, tmp_path):
    cand = _fake_candidate(proj, tmp_path)
    ctx = _ctx(proj, tmp_path)
    from tavotto.engine.fixtools import envchecks

    note = envchecks.candidate_note(ctx)
    assert "verify_candidate_environment" in note
    (eid,) = [k for k, v in ctx.environments.items() if v == cand.python]
    assert eid in note


# =========================================================================== 真事务：保留 / 隔离 / 清理
@needs_worker
def test_a_repair_session_generation_that_fails_its_selftest_is_kept_as_a_candidate(
    tmp_path, house, offline_managed_env, monkeypatch
):
    project, old = _two_projects_state(tmp_path, house, offline_managed_env)
    _selftest_fails(monkeypatch)
    gens = _build_failing_generation(project, keep=OWNER)
    gen = _candidate_gen(project, old)
    entry = gens[gen]
    # 不切 active；代仍是自检失败的 incomplete（`managed_selftest_failed` 照读），只多了标记
    assert managedenv.active_generation(project) == old
    assert entry["state"] == managedenv.GEN_STATE_INCOMPLETE
    assert entry["incomplete_reason"] == managedenv.REASON_SELFTEST_FAILED
    assert entry[envcandidate.MANIFEST_MARK] is True
    assert deprepair.managed_selftest_failed(project) is True
    python = str(managedenv.generation_python(project, gen))
    # 判据：下一次旧代清理之后它还在（这条与「界面路径照旧丢弃」是同一把尺）
    assert _retire(project) == []
    assert Path(python).is_file()
    assert envlease.retained_on(python) == [OWNER]
    # 隔离：项目用的解释器不是它；它不在池里被占用
    assert managedenv.python_of(project) != python
    (cand,) = envcandidate.for_owner(OWNER)
    assert cand.generation == gen and cand.active_at_creation == old


@needs_worker
def test_the_ui_path_still_discards_the_generation_that_failed_its_selftest(
    tmp_path, house, offline_managed_env, monkeypatch
):
    project, old = _two_projects_state(tmp_path, house, offline_managed_env)
    _selftest_fails(monkeypatch)
    _build_failing_generation(project, keep="")
    gen = _candidate_gen(project, old)
    python = managedenv.generation_python(project, gen)
    assert envcandidate.for_owner(OWNER) == [] and envlease.retained_on(str(python)) == []
    assert _retire(project) == [gen]
    assert not python.exists()
    assert managedenv.active_generation(project) == old


@needs_worker
def test_a_stage_with_nothing_to_verify_is_not_kept_even_in_a_repair_session(
    tmp_path, house, offline_managed_env, monkeypatch
):
    project, old = _two_projects_state(tmp_path, house, offline_managed_env)
    _selftest_fails(monkeypatch, stage="timeout")
    _build_failing_generation(project, keep=OWNER)
    gen = _candidate_gen(project, old)
    assert envcandidate.for_owner(OWNER) == []
    assert _retire(project) == [gen]


@needs_worker
def test_the_session_ending_clears_the_candidate_with_the_ordinary_old_generation_cleanup(
    tmp_path, house, offline_managed_env, monkeypatch
):
    project, old = _two_projects_state(tmp_path, house, offline_managed_env)
    _selftest_fails(monkeypatch)
    _build_failing_generation(project, keep=OWNER)
    gen = _candidate_gen(project, old)
    python = managedenv.generation_python(project, gen)
    ctx = FixContext.for_fix_session("s1", project, home=tmp_path / "home")
    ctx.release_leases()  # 会话任何一种收尾（`fixsession._settle`）都调它
    assert not python.exists()
    assert gen not in managedenv.generations(project)
    assert envcandidate.for_owner(OWNER) == [] and envlease.retained_on(str(python)) == []
    assert managedenv.active_generation(project) == old
    # 只放自己新加的租约（`change_python` 失败时的 `release_leases(added)`）不会清候选
    _selftest_fails(monkeypatch)
    _build_failing_generation(project, keep=OWNER)
    ctx.release_leases([])
    assert envcandidate.for_owner(OWNER) != []


@needs_worker
def test_a_candidate_older_than_two_hours_is_no_longer_protected(
    tmp_path, house, offline_managed_env, monkeypatch
):
    project, old = _two_projects_state(tmp_path, house, offline_managed_env)
    _selftest_fails(monkeypatch)
    _build_failing_generation(project, keep=OWNER)
    gen = _candidate_gen(project, old)
    (cand,) = envcandidate.for_owner(OWNER)
    assert _retire(project) == []
    cand.created_at = time.time() - envcandidate.TTL_S - 1
    assert _retire(project) == [gen]  # 租约还在，但超时了：同一个旧代清理删它
    assert not managedenv.generation_python(project, gen).exists()


@needs_worker
def test_an_ui_transaction_in_between_does_not_delete_the_candidate_and_makes_it_stale(
    tmp_path, house, offline_managed_env, monkeypatch
):
    project, old = _two_projects_state(tmp_path, house, offline_managed_env)
    with monkeypatch.context() as mp:
        _selftest_fails(mp)
        _build_failing_generation(project, keep=OWNER)
    gen = _candidate_gen(project, old)
    python = str(managedenv.generation_python(project, gen))
    # 界面又装了包：一次成功的换代（它开头与结尾各调一次旧代清理）
    assert _prepare(project)["state"] == deprepair.STATE_DONE
    newer = managedenv.active_generation(project)
    assert newer not in (old, gen)
    assert Path(python).is_file() and envcandidate.for_owner(OWNER)
    with pytest.raises(deprepair.RepairError) as err:
        deprepair.adopt_candidate(str(project), python, OWNER)
    assert err.value.code == envcandidate.CANDIDATE_STALE
    assert managedenv.active_generation(project) == newer


# =========================================================================== 真事务：验证 + 点头 → 采用
@needs_worker
def test_verified_and_approved_candidate_becomes_active_and_is_recorded(
    tmp_path, house, offline_managed_env, monkeypatch
):
    project, old = _two_projects_state(tmp_path, house, offline_managed_env)
    _selftest_fails(monkeypatch)
    _build_failing_generation(project, keep=OWNER)
    gen = _candidate_gen(project, old)
    python = str(managedenv.generation_python(project, gen))
    monkeypatch.undo()  # 采用之后 worker 自检不该再被替身挡着
    # `undo` 把自动替身也撤了；这里的脚本只 import 包、不出图，捕获那一遍仍用替身
    monkeypatch.setattr(deprepair, "worker_build_script", lambda *a, **k: dict(_CAPTURED))
    seen: list = []
    ctx = _ctx(project, tmp_path, python=python, runner=_passing_run(seen))
    r = _call(ctx, "verify_candidate_environment", {"env": "cand"})
    assert not r.is_error, r.content
    assert seen == [python]
    (card,) = ctx.cards
    assert card["template"] == "adopt_candidate"
    # 切 active 走的是现有的提交（`managedenv.activate`），记账 / 记住环境一并做了
    assert managedenv.active_generation(project) == gen
    entry = managedenv.generations(project)[gen]
    assert entry["state"] == managedenv.GEN_STATE_READY
    assert envcandidate.MANIFEST_MARK not in entry and envcandidate.MANIFEST_MARK_AT not in entry
    assert managedenv.installed_entry(project, BETA[0]) is not None
    assert envcandidate.for_owner(OWNER) == []
    # 旧 active 留到会话结束（`rollback` 有地方回去），之后才可能被清
    assert old in managedenv.generations(project)
    assert ctx.verification is None and r.mutated
    # 诊断：这一代记了 adopted_over_selftest（闭集布尔），诊断包导出同一份
    rows = envdiag.recent(project)
    adopted = [row for row in rows if row["adopted_over_selftest"]]
    assert len(adopted) == 1 and adopted[0]["selftest"]["stage"] == "error_reply"
    assert adopted[0]["outcome"] == "done" and adopted[0]["committed"] is True
    assert all(not row["adopted_over_selftest"] for row in rows if row is not adopted[0])
    json.dumps(adopted[0])  # 全是闭集 / 布尔 / 数字，没有路径与原文
    assert str(tmp_path) not in json.dumps(rows)
    # 会话收尾后旧代照旧被清
    ctx.release_leases()
    assert _retire(project) in ([], [old])


@needs_worker
def test_declined_candidate_is_removed_when_the_session_ends_and_nothing_switches(
    tmp_path, house, offline_managed_env, monkeypatch
):
    project, old = _two_projects_state(tmp_path, house, offline_managed_env)
    _selftest_fails(monkeypatch)
    _build_failing_generation(project, keep=OWNER)
    gen = _candidate_gen(project, old)
    python = str(managedenv.generation_python(project, gen))
    ctx = _ctx(project, tmp_path, python=python, ask="no")
    r = _call(ctx, "verify_candidate_environment", {"env": "cand"})
    assert r.code == "needs_approval"
    assert managedenv.active_generation(project) == old
    assert all(not row["adopted_over_selftest"] for row in envdiag.recent(project))
    ctx.release_leases()
    assert not Path(python).exists() and gen not in managedenv.generations(project)


@needs_worker
def test_a_script_that_fails_in_the_candidate_is_cleared_at_session_end(
    tmp_path, house, offline_managed_env, monkeypatch
):
    project, old = _two_projects_state(tmp_path, house, offline_managed_env)
    _selftest_fails(monkeypatch)
    _build_failing_generation(project, keep=OWNER)
    gen = _candidate_gen(project, old)
    python = str(managedenv.generation_python(project, gen))
    ctx = _ctx(
        project,
        tmp_path,
        python=python,
        runner=lambda *a, **k: {"status": "ok", "returncode": 1, "figures": 0},
    )
    r = _call(ctx, "verify_candidate_environment", {"env": "cand"})
    assert r.code == "candidate_not_verified" and ctx.cards == []
    assert managedenv.active_generation(project) == old
    ctx.release_leases()
    assert not Path(python).exists()


# =========================================================================== 诊断包：字段与四处同源
def test_the_job_row_projects_adopted_over_selftest_as_a_closed_boolean():
    base = {"outcome": "done", "finished_at": time.time()}
    assert (
        envdiag._project({**base, "adopted_over_selftest": True})["adopted_over_selftest"] is True
    )
    for junk in (False, None, "yes", 1, {"x": 1}):
        assert (
            envdiag._project({**base, "adopted_over_selftest": junk})["adopted_over_selftest"]
            is False
        )
    assert envdiag._project(base)["adopted_over_selftest"] is False


def test_the_bundle_export_keeps_the_field_and_drops_everything_else_unknown():
    row = {
        "outcome": "done",
        "finished_at": time.time(),
        "adopted_over_selftest": True,
        "path": "/Users/alice/x",
    }
    out = diagnostics._project_section({"open": True, "managed_environment_jobs": [row]}, [])
    (job,) = out["managed_environment_jobs"]
    assert job["adopted_over_selftest"] is True and "path" not in job


def test_bundle_schema_is_the_same_number_on_all_four_sides():
    py = diagnostics.BUNDLE_SCHEMA_VERSION
    ts = int(
        re.search(
            r"export const BUNDLE_SCHEMA_VERSION = (\d+)",
            (REPO / "web/src/diagnostics/types.ts").read_text(encoding="utf-8"),
        ).group(1)
    )
    rs = int(
        re.search(
            r"pub const BUNDLE_SCHEMA: u32 = (\d+);",
            (REPO / "src-tauri/src/shell_report.rs").read_text(encoding="utf-8"),
        ).group(1)
    )
    golden = json.loads((REPO / "tests/golden/diag_shell_report.json").read_text(encoding="utf-8"))
    assert py == ts == rs == golden["schema_version"] == golden["manifest"]["schema_version"] == 19


def test_the_golden_zip_manifest_carries_the_same_schema_and_a_valid_crc():
    import base64
    import io
    import zipfile

    golden = json.loads((REPO / "tests/golden/diag_shell_report.json").read_text(encoding="utf-8"))
    z = zipfile.ZipFile(io.BytesIO(base64.b64decode(golden["zip_base64"])))
    assert z.testzip() is None  # 每个条目的 CRC 都对得上
    assert (
        json.loads(z.read("manifest.json"))["schema_version"] == diagnostics.BUNDLE_SCHEMA_VERSION
    )
