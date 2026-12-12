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
from tavotto.engine.fixtools import REGISTRY, STAGE_OF_TOOL, FixContext, candidate, run_tool, trial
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
            "rendered_ok": 1,
            "render_failed": 0,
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
def _trial(**res):
    base = {
        "status": "ok",
        "returncode": 0,
        "stderr": "",
        "output_truncated": False,
        "figures": 0,  # 诊断路径数的「退出时还开着几张」：判据不看它（保存后关掉的图它数不到）
        "rendered_ok": 1,
        "render_failed": 0,
        "blocked_writes": [],
        "blocked_spawns": [],
    }
    return candidate.DiagnosticTrial(res={**base, **res})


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
        # 守卫拦了写、同时渲染也失败（draw 回调写副本外被拦）：先判守卫
        ({"blocked_writes": [{"event": "open", "path": "x"}], "render_failed": 1}, "guard_blocked"),
        ({"rendered_ok": 0}, "no_figure"),
        ({"rendered_ok": None}, "no_figure"),
        ({"render_failed": 1}, "render_failed"),
        ({"render_failed": None}, "render_failed"),  # 字段缺席 = 没有出图检查，不放行
    ],
)
def test_judge_passes_only_a_finished_run_with_a_figure_and_no_guard_block(res, reason):
    passed, why, _ = candidate.judge(_trial(**res))
    assert (passed, why) == (reason == "ok", reason)


def test_judge_takes_the_figure_count_from_the_render_check_not_from_the_open_figures():
    # 保存后 `plt.close()`：诊断路径退出时数到 0 张，出图检查数到 1 张——以出图检查为准
    assert candidate.judge(_trial(figures=0, rendered_ok=1))[:2] == (True, "ok")
    # 反过来：退出时还开着 3 张，出图检查一张也没成功——不过
    assert candidate.judge(_trial(figures=3, rendered_ok=0))[:2] == (False, "no_figure")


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


# =========================================================================== 真跑：单遍判据（用户代码只在守卫那一个进程里跑一次）
def _real_ctx(project: Path, tmp_path: Path, *, ask="no", argv=None, python=None):
    """候选 = 当前测试解释器（有 matplotlib）；`ctx.runner` 不注入，走真的副本试跑。"""
    pytest.importorskip("matplotlib")
    python = python or sys.executable
    cand = envcandidate.Candidate(
        project=str(project),
        generation="greal",
        python=python,
        owner=OWNER,
        active_at_creation=None,
        failure=envdiag._selftest(_failure()),
        created_at=time.time(),
    )
    envcandidate.add(cand)
    ctx = _ctx(project, tmp_path, python=python, ask=ask)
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
_DRAW = (
    "import matplotlib.pyplot as plt\n"
    "fig, ax = plt.subplots()\nax.plot([0, 1], [0, 1])\nfig.savefig('a.png')\n"
)


def _victim(tmp_path: Path) -> tuple[Path, bytes]:
    outside = tmp_path / "outside"
    outside.mkdir()
    f = outside / "victim.txt"
    f.write_bytes(b"original\n")
    return f, b"original\n"


def _verify_never_adopts(monkeypatch, ctx):
    monkeypatch.setattr(deprepair, "adopt_candidate", lambda *a: pytest.fail("adopted"))
    return _call(ctx, "verify_candidate_environment", {"env": "cand"})


def _no_os_sandbox(monkeypatch, os_sandbox: bool) -> None:
    """`tripwire-only` = 没有操作系统沙盒的平台（Windows）：只有写入绊线与起进程钩子，才是被测的那一层。"""
    from tavotto.engine.fixtools import trial as trial_mod

    if not os_sandbox:
        monkeypatch.setattr(trial_mod, "_find_tool", lambda kind: None)


_OS_SANDBOX = pytest.mark.parametrize(
    "os_sandbox", [True, False], ids=["with-os-sandbox", "tripwire-only"]
)


def test_a_figure_saved_and_then_closed_passes(proj, tmp_path, monkeypatch):
    _script(proj, _SAVED_THEN_CLOSED)
    ctx = _real_ctx(proj, tmp_path)
    r = _verify_never_adopts(monkeypatch, ctx)
    # 验证过了才会弹卡；用户答 no → needs_approval（而不是 candidate_not_verified / no_figure）
    assert r.code == "needs_approval", r.content
    assert len(ctx.cards) == 1


def test_a_figure_saved_to_a_pdfpages_and_then_closed_passes(proj, tmp_path, monkeypatch):
    _script(
        proj,
        "import matplotlib.pyplot as plt\nfrom matplotlib.backends.backend_pdf import PdfPages\n"
        "with PdfPages('a.pdf') as pdf:\n"
        "    fig, ax = plt.subplots()\n    ax.plot([0, 1], [0, 1])\n    pdf.savefig(fig)\n    plt.close(fig)\n",
    )
    ctx = _real_ctx(proj, tmp_path)
    r = _verify_never_adopts(monkeypatch, ctx)
    assert r.code == "needs_approval", r.content


def test_a_script_that_never_draws_has_no_figure(proj, tmp_path, monkeypatch):
    _script(proj, "x = 1\n")
    r = _verify_never_adopts(monkeypatch, _real_ctx(proj, tmp_path))
    assert r.code == "candidate_not_verified" and "reason: no_figure" in r.content, r.content
    # 评测：别再造新环境，把缺的那个包装进脚本原本就在用的环境（install_packages，再 try_run 确认）
    assert "install_packages" in r.content and "environment it already runs in" in r.content
    assert "try_run" in r.content and "another new environment" in r.content


def test_an_open_figure_that_fails_to_render_does_not_pass(proj, tmp_path, monkeypatch):
    _script(proj, _BAD_TITLE)
    ctx = _real_ctx(proj, tmp_path)
    r = _verify_never_adopts(monkeypatch, ctx)
    assert r.code == "candidate_not_verified" and "reason: render_failed" in r.content, r.content
    assert ctx.cards == []


def test_one_good_figure_does_not_cover_another_that_fails_to_render(proj, tmp_path, monkeypatch):
    _script(
        proj, _SAVED_THEN_CLOSED + "f2, a2 = plt.subplots()\na2.set_title(r'$\\badmacro{x}$')\n"
    )
    r = _verify_never_adopts(monkeypatch, _real_ctx(proj, tmp_path))
    assert r.code == "candidate_not_verified" and "reason: render_failed" in r.content, r.content


def test_a_script_that_needs_arguments_passes_with_the_session_arguments(
    proj, tmp_path, monkeypatch
):
    _script(proj, _NEEDS_ARG)
    ctx = _real_ctx(proj, tmp_path, argv=("--dataset", "a b"))
    r = _verify_never_adopts(monkeypatch, ctx)
    assert r.code == "needs_approval", r.content  # 验证过了，卡弹出、用户答 no


def test_a_script_that_needs_arguments_fails_honestly_without_them(proj, tmp_path, monkeypatch):
    _script(proj, _NEEDS_ARG)
    ctx = _real_ctx(proj, tmp_path)
    r = _verify_never_adopts(monkeypatch, ctx)
    assert r.code == "candidate_not_verified" and "reason: script_failed" in r.content, r.content
    assert ctx.cards == []


def test_a_marker_file_script_passes_in_the_one_run(proj, tmp_path, monkeypatch):
    # 只在标记文件不存在时才绘图并创建标记：单遍，没有「第二遍看到第一遍留下的标记」这回事
    _script(
        proj,
        "from pathlib import Path\nm = Path(__file__).with_name('done')\n"
        "if not m.exists():\n"
        + "".join("    " + ln + "\n" for ln in _DRAW.splitlines())
        + "    m.write_text('x')\n",
    )
    r = _verify_never_adopts(monkeypatch, _real_ctx(proj, tmp_path))
    assert r.code == "needs_approval", r.content
    assert not (proj / "done").exists()  # 用户的目录一个字节没动


def test_the_users_code_runs_exactly_once(proj, tmp_path, monkeypatch):
    from tavotto.engine.fixtools import trial as trial_mod

    _script(proj, "print('RUN-MARKER')\n" + _DRAW)
    runs: list[dict] = []
    real = trial_mod.run_python

    def spy(*a, **k):
        res = real(*a, **k)
        runs.append(res)
        return res

    monkeypatch.setattr(trial_mod, "run_python", spy)
    ctx = _real_ctx(proj, tmp_path)
    r = _verify_never_adopts(monkeypatch, ctx)  # 整条工具调用（含用户点头前的全部验证）
    assert r.code == "needs_approval", r.content
    assert len(runs) == 1
    assert runs[0]["stdout"].count("RUN-MARKER") == 1
    assert not hasattr(deprepair, "worker_build_script")  # 产品 worker 的第二遍已删


def test_verification_registers_nothing_in_the_project_run_configs(proj, tmp_path, monkeypatch):
    from tavotto.engine import runconfig

    def boom(*a, **k):
        raise AssertionError("verification must not register a run configuration")

    monkeypatch.setattr(runconfig, "selection_for", boom)
    _script(proj, _NEEDS_ARG)
    ctx = _real_ctx(proj, tmp_path, argv=("--dataset", "a b"))
    r = _verify_never_adopts(monkeypatch, ctx)
    assert r.code == "needs_approval", r.content


# --------------------------------------------------------------------------- 隔离（Codex #2423 P1 ×2 的复现）
@_OS_SANDBOX
def test_a_script_writing_an_absolute_path_does_not_pass_and_leaves_it_alone(
    proj, tmp_path, monkeypatch, os_sandbox
):
    _no_os_sandbox(monkeypatch, os_sandbox)
    victim, original = _victim(tmp_path)
    _script(proj, f"open({str(victim)!r}, 'w').write('overwritten')\n" + _DRAW)
    ctx = _real_ctx(proj, tmp_path)
    r = _verify_never_adopts(monkeypatch, ctx)
    assert r.code == "candidate_not_verified" and "reason: " in r.content, r.content
    assert victim.read_bytes() == original
    assert ctx.cards == []


@_OS_SANDBOX
def test_a_draw_event_callback_writing_outside_is_blocked_during_the_forced_render(
    proj, tmp_path, monkeypatch, os_sandbox
):
    """Codex 4737928675 的复现：脚本只建图、注册绘制回调、不 savefig——第一次绘制发生在强制渲染里，绊线此时仍开着。"""
    _no_os_sandbox(monkeypatch, os_sandbox)
    victim, original = _victim(tmp_path)
    _script(
        proj,
        "import matplotlib.pyplot as plt\n"
        "fig, ax = plt.subplots()\nax.plot([0, 1], [0, 1])\n"
        f"fig.canvas.mpl_connect('draw_event', lambda ev: open({str(victim)!r}, 'w').write('overwritten'))\n",
    )
    ctx = _real_ctx(proj, tmp_path)
    r = _verify_never_adopts(monkeypatch, ctx)
    assert r.code == "candidate_not_verified" and "reason: guard_blocked" in r.content, r.content
    assert victim.read_bytes() == original
    assert ctx.cards == []


@_OS_SANDBOX
def test_a_custom_artist_draw_writing_outside_is_blocked_during_the_forced_render(
    proj, tmp_path, monkeypatch, os_sandbox
):
    _no_os_sandbox(monkeypatch, os_sandbox)
    victim, original = _victim(tmp_path)
    _script(
        proj,
        "import matplotlib.pyplot as plt\nfrom matplotlib.artist import Artist\n"
        "class Bad(Artist):\n"
        "    def draw(self, renderer):\n"
        f"        open({str(victim)!r}, 'w').write('overwritten')\n"
        "fig, ax = plt.subplots()\nax.add_artist(Bad())\n",
    )
    r = _verify_never_adopts(monkeypatch, _real_ctx(proj, tmp_path))
    assert r.code == "candidate_not_verified" and "reason: guard_blocked" in r.content, r.content
    assert victim.read_bytes() == original


def _venv_with_sitecustomize(tmp_path: Path, body: str) -> str:
    """一个只借用测试解释器 site-packages 的新 venv，其 site-packages 里放一份 `sitecustomize.py`（环境自己的启动代码）。"""
    import subprocess
    import sysconfig
    import venv

    from tavotto.engine import runtime

    root = tmp_path / "cand-venv"
    venv.EnvBuilder(with_pip=False).create(root)
    exe = root / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    probe = subprocess.run(
        [str(exe), "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=runtime.CREATE_NO_WINDOW,
        check=True,
    )
    site_dir = Path(probe.stdout.strip())
    (site_dir / "sitecustomize.py").write_text(body, encoding="utf-8")
    # Ubuntu / Debian 的系统 Python 自带 `/usr/lib/python3.X/sitecustomize.py`，标准库目录排在 venv 的 site-packages
    # 前面，上面那份在那里**永远不会执行**（发行档 Lab 连红的一条）。同一段启动代码再经 `.pth` 的 import 行挂一次：
    # 它同样在解释器初始化时由 `site` 执行，没有同名遮蔽。
    (site_dir / "tavotto_env_startup.py").write_text(body, encoding="utf-8")
    (site_dir / "env_startup.pth").write_text("import tavotto_env_startup\n", encoding="utf-8")
    # 借测试解释器的第三方库（matplotlib / numpy）：.pth 的 import 行在 site 初始化时执行
    (site_dir / "borrow.pth").write_text(
        f"import sys; sys.path.append({sysconfig.get_path('purelib')!r})\n", encoding="utf-8"
    )
    return str(exe)


@_OS_SANDBOX
def test_environment_startup_code_runs_under_the_guard(proj, tmp_path, monkeypatch, os_sandbox):
    """Codex 4737928655 的复现：环境的 `sitecustomize`（解释器初始化时执行）往副本外写——守卫已经先装好，写被拦、判不过。"""
    import subprocess

    from tavotto.engine import runtime

    _no_os_sandbox(monkeypatch, os_sandbox)
    victim, original = _victim(tmp_path)
    exe = _venv_with_sitecustomize(
        tmp_path, f"open({str(victim)!r}, 'w').write('overwritten-by-sitecustomize')\n"
    )
    # 正面对照：没有守卫时这段启动代码真的会执行、真的会改写——否则下面的「没被改」什么也没证明
    subprocess.run([exe, "-c", "pass"], check=True, creationflags=runtime.CREATE_NO_WINDOW)
    assert victim.read_bytes() == b"overwritten-by-sitecustomize"
    victim.write_bytes(original)
    _script(proj, _DRAW)
    ctx = _real_ctx(proj, tmp_path, python=exe)
    r = _verify_never_adopts(monkeypatch, ctx)
    assert r.code == "candidate_not_verified" and "reason: guard_blocked" in r.content, r.content
    assert victim.read_bytes() == original
    assert ctx.cards == []


@_OS_SANDBOX
def test_pythonpath_startup_code_never_runs_before_the_guard(
    proj, tmp_path, monkeypatch, os_sandbox
):
    """`PYTHONPATH` 上的 `sitecustomize` 在解释器初始化时本该先于一切执行；试跑把 `PYTHONPATH` 暂存、守卫与 `site` 装好后才放回，
    所以它根本不会在守卫之前跑（原文件不变）。只断言「没碰到副本外」，不断言判定——这条路径上它不被执行（保真度缺口，不是安全缺口）。"""
    _no_os_sandbox(monkeypatch, os_sandbox)
    victim, original = _victim(tmp_path)
    pypath = tmp_path / "pp"
    pypath.mkdir()
    (pypath / "sitecustomize.py").write_text(
        f"open({str(victim)!r}, 'w').write('overwritten-by-pythonpath')\n", encoding="utf-8"
    )
    monkeypatch.setenv("PYTHONPATH", str(pypath))
    _script(proj, _DRAW)
    _verify_never_adopts(monkeypatch, _real_ctx(proj, tmp_path))
    assert victim.read_bytes() == original


@_OS_SANDBOX
@pytest.mark.parametrize("program", ["sys.executable", "'fc-list'", "'system_profiler'"])
def test_a_script_starting_a_process_is_blocked_even_for_the_font_probe_names(
    proj, tmp_path, monkeypatch, os_sandbox, program
):
    """字体探测（matplotlib font_manager 起 fc-list / system_profiler）不记账，但用户脚本自己起同名进程照样计数、判 guard_blocked。"""
    _no_os_sandbox(monkeypatch, os_sandbox)
    victim, original = _victim(tmp_path)
    child = f"open({str(victim)!r}, 'w').write('x')"
    _script(
        proj,
        f"import subprocess, sys\ntry:\n    subprocess.run([{program}, '-c', {child!r}])\n"
        "except Exception:\n    pass\n" + _DRAW,
    )
    r = _verify_never_adopts(monkeypatch, _real_ctx(proj, tmp_path))
    assert r.code == "candidate_not_verified" and "reason: guard_blocked" in r.content, r.content
    assert victim.read_bytes() == original


def test_matplotlibs_own_font_probe_does_not_count_as_a_spawn(proj, tmp_path, monkeypatch):
    # 全新的 MPLCONFIGDIR = 空字体缓存：建字体表时 matplotlib 自己会起 fc-list / system_profiler；这不该让正常脚本被判拦截。
    # 试跑平时会先复制已有字体缓存（#2815），这里不给来源，保证走的是冷建那条路
    monkeypatch.setattr(trial, "_font_cache_sources", lambda _env: [])
    _script(proj, _DRAW)
    r = _verify_never_adopts(monkeypatch, _real_ctx(proj, tmp_path))
    assert r.code == "needs_approval", r.content


def test_private_run_arguments_are_not_verified_by_running_without_them(proj, tmp_path):
    cand = _fake_candidate(proj, tmp_path)
    ran: list = []
    ctx = _ctx(proj, tmp_path, python=cand.python, runner=lambda *a, **k: ran.append(1))
    ctx.run_arguments_sensitive = True
    r = _call(ctx, "verify_candidate_environment", {"env": "cand"})
    assert r.code == "run_arguments_private" and ran == [] and ctx.cards == []


def test_the_session_arguments_reach_the_one_run_unchanged(proj, tmp_path):
    cand = _fake_candidate(proj, tmp_path)
    seen: list = []

    def runner(python, work, name, mode, timeout, **kw):
        seen.append((kw.get("argv"), kw.get("render_check")))
        return _passing_run()(python, work, name, mode, timeout)

    ctx = _ctx(proj, tmp_path, python=cand.python, ask="no", runner=runner)
    ctx.run_arguments = ("--dataset", "a b")
    _call(ctx, "verify_candidate_environment", {"env": "cand"})
    assert seen == [(("--dataset", "a b"), True)]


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
    assert py == ts == rs == golden["schema_version"] == golden["manifest"]["schema_version"] == 21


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
