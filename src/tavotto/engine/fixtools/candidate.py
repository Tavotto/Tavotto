"""`verify_candidate_environment(env)`：自检没过的候选代，用用户的脚本验证、用户点头才采用（ADR 0221 §四，tavotto 档）。

第三路径审查（`docs/rules/repo/third-path-review.md`）：用户要保持的不变量是「被采用的环境真能把用户的图跑出来」，
不是「极简图能跑」。自检是它的代理；代理本身出错（#2370 的根因）时，用**更强**的判据换掉它——不放松判据。

* 候选在哪留、怎么隔离、怎么清：`deprepair._keep_candidate` / `discard_candidates`（`envcandidate` 是登记簿）。
* 验证分两步，**各用自己的一份一次性副本**（`trial.diagnostic_trial`，`try_run` 诊断路径同一条副本 + 写入根绊线 + 操作系统沙盒；
  第二遍只在第一遍 `trial.guard_pass_clean` 之后才跑，副本是全新的、与第一遍初始文件状态相同；第一遍没过绝不再跑用户代码）：
  ① 守卫那一遍：脚本真跑完（退出码 0）、守卫没拦任何东西（写 / 起进程；`safe_file_operation_blocked` 字样也算）；
  ② 捕获那一遍（`after` 钩子，`deprepair.worker_build_script`）：在新副本上起**产品自己的 safe worker**（`trial_guard`：写入根绊线限在这份副本、同一份操作系统沙盒前缀、不许起进程）做一次 build，
  「出了图」= worker 回 ok 且 `stems` ≥ 1（savefig 拦截 / pyplot 捕获，且预览渲染成功）。**不用**诊断路径的 `figures`
  （脚本退出时还开着几张图）：保存后 `plt.close()` 的图它数不到，开着但延迟渲染才报错的图它又放过去。
  应用路径（`application_runner`）只认会话选中的环境，要先切后验，所以不用。任何一条不满足都不过。
* 命令行参数：两遍都带 `ctx.run_arguments`（会话开始时取自准备会话、`set_run_arguments` / 回滚更新的那一份——`try_run` 应用路径
  验证用的同一份）。用户标成私密的参数不进修复会话（`ctx.run_arguments` 为 None 且 `run_arguments_sensitive`），此时如实说无法验证，
  不无参数硬跑（那会把「需要参数」误判成脚本坏了）。
* 过了才弹卡（`approve`，卡上 `template: adopt_candidate`，界面文案走 i18n），点头后经 `deprepair.adopt_candidate`
  切 active——它与自检过了之后的那一段提交是同一个函数（`_commit_generation`）。
* 切之后 `ctx.verification` 被清（`run_tool` 对 `mutated` 的统一处理）：用户确认「修好了」前仍要 `try_run` 走一次应用验证。
"""

from __future__ import annotations

from ..agent_runner.wires import ToolResult
from .base import FixContext, FixTool, err, obj
from .change import (
    _done,
    _forget_env_caches,
    _lease_current_environment,
    _snapshot_or_error,
    approve,
)
from .readscope import scrub
from .trial import DiagnosticTrial, _os_sandbox_prefix, _tail, diagnostic_trial

VERIFY_TIMEOUT_S = 120.0

#: 验证没过的原因闭集（给模型的 `reason:`）
REASONS = (
    "copy_failed",
    "run_not_finished",
    "script_failed",
    "output_truncated",
    "guard_blocked",
    "render_failed",
    "no_figure",
)

_APPROVE_SUMMARY = (
    "Your script draws its figure in the new environment Tavotto built for this project, even though Tavotto's "
    "own check of that environment failed. Use this environment?"
)


def judge(trial: DiagnosticTrial) -> tuple[bool, str, int | None]:
    """一次副本试跑是否算「这个环境真能把用户的图跑出来」。回 `(过没过, REASONS 里的原因或 "ok", 图数)`；纯函数。

    守卫那一遍（`trial.res`）：没能复制 / 没跑完（超时、守卫没装上、起不来）/ 脚本退出码非 0 / 输出被截断 /
    守卫拦了写或起进程（含 stderr 里出现 `safe_file_operation_blocked`）都不过。
    捕获那一遍（`trial.after`，产品 worker 的 build）：没跑完 → `run_not_finished`；worker 说守卫拦了 → `guard_blocked`；
    worker 回了别的错、或有一张图被隔离（渲染 / 预览阶段失败，`failed_figures`）→ `render_failed`；build 成功但一张都没捕获 → `no_figure`。
    图数只取自捕获那一遍，不取 `res["figures"]`（见模块说明）。"""
    if trial.scratch_failed or trial.copy_failed:
        return False, "copy_failed", None
    res = trial.res if isinstance(trial.res, dict) else {}
    cap = trial.after if isinstance(trial.after, dict) else {}
    figures = cap.get("figures")
    count = figures if isinstance(figures, int) and not isinstance(figures, bool) else None
    if res.get("status") != "ok":
        return False, "run_not_finished", count
    if res.get("returncode") != 0:
        return False, "script_failed", count
    if res.get("output_truncated"):
        return False, "output_truncated", count
    if (
        res.get("blocked_writes")
        or res.get("blocked_spawns")
        or "safe_file_operation_blocked" in str(res.get("stderr") or "")
    ):
        return False, "guard_blocked", count
    if cap.get("status") != "ok":
        return False, "run_not_finished", count
    code = cap.get("worker_code")
    if code == "safe_file_operation_blocked":
        return False, "guard_blocked", count
    if code or not cap.get("ok") or cap.get("failed_figures"):
        return False, "render_failed", count
    if count is None or count < 1:
        return False, "no_figure", count
    return True, "ok", count


def _run_selection(ctx: FixContext, argv: tuple[str, ...]):
    """本会话的运行参数 → 登记过的运行配置（`runconfig.selection_for`，唯一出处；同一 (脚本, argv) 复用已有引用，
    `set_run_arguments` / 准备会话早已登记过同一份）。没有参数 = None（旧行为）。"""
    if not argv:
        return None
    from .. import runconfig
    from .snapshots import script_rel

    rel = script_rel(ctx)
    if rel is None:
        return None
    return runconfig.selection_for(ctx.project_root, rel, list(argv))


def _capture_in_copy(python: str, ctx: FixContext, argv: tuple[str, ...]):
    """`diagnostic_trial` 的 `after` 钩子：在**全新的一份副本**上起产品 worker 判「出了图」（`deprepair.worker_build_script`）。

    隔离与守卫那一遍同一套、不弱于它：worker 装写入根绊线（写只许落在这份一次性副本的试跑目录）、操作系统沙盒用 `trial` 同一份
    前缀包住 worker 进程（`_os_sandbox_prefix`，macOS sandbox-exec / Linux bwrap；没有的平台——Windows——如实只有绊线）、
    TMPDIR / MPLCONFIGDIR 指进试跑目录、worker 里装同一份「不许起进程」钩子（`writetripwire.install_spawn_block`）。"""
    from .. import deprepair, runenv, workdir

    run = _run_selection(ctx, argv)

    def hook(trial_dir, work, name, rules) -> dict:
        mode = workdir.mode_for(ctx.project_root)
        _kind, prefix = _os_sandbox_prefix(trial_dir)
        tmp = str(trial_dir / "tmp")
        return deprepair.worker_build_script(
            python,
            work,
            name,
            trial_dir=trial_dir,
            timeout=VERIFY_TIMEOUT_S,
            run=run,
            input_remap=rules,
            cwd_mode=mode,
            run_env=runenv.for_project(ctx.project_root),
            trial_guard=True,
            sandbox_prefix=tuple(prefix),
            env_extra={
                "TMPDIR": tmp,
                "TEMP": tmp,
                "TMP": tmp,
                "MPLCONFIGDIR": str(trial_dir / "mpl"),
                "MPLBACKEND": "Agg",
            },
        )

    return hook


def verify_candidate_environment(ctx: FixContext, args: dict) -> ToolResult:
    from .. import deprepair, envcandidate

    python = ctx.python_of(args.get("env"))
    if python is None:
        return err(
            "env_unknown",
            "Unknown environment id. Call list_environments first and use one of its ids.",
        )
    owner = f"fix:{ctx.session_id}"
    try:
        deprepair.candidate_of(str(ctx.project_root), python, owner)
    except deprepair.RepairError as exc:
        if exc.code == envcandidate.CANDIDATE_EXPIRED:
            deprepair.discard_candidates(owner)
        return err(exc.code, _REFUSALS.get(exc.code, "This is not a candidate environment."))
    script = ctx.script_path
    if script is None or not script.is_file():
        return err("no_script", "There is no script to run in this session.")
    if ctx.cancel is not None and ctx.cancel.is_set():
        return err("cancelled", "The repair was cancelled; nothing was changed.")
    if ctx.run_arguments_sensitive:
        return err(
            "run_arguments_private",
            "The user marked this script's run arguments as private, so they are not available here and the "
            "script cannot be run with them. The candidate is not verified, so it is not offered to the user.",
        )
    argv = tuple(ctx.run_arguments or ())
    trial = diagnostic_trial(
        ctx,
        python,
        "diagnostic",
        VERIFY_TIMEOUT_S,
        argv=argv,
        after=_capture_in_copy(python, ctx, argv),
    )
    passed, reason, figures = judge(trial)
    if not passed:
        tail = _tail(
            ((trial.after or {}).get("stderr") or "") if reason == "render_failed" else ""
        ) or _tail((trial.res or {}).get("stderr") or "")
        return err(
            "candidate_not_verified",
            "The user's script did not pass in the candidate environment, so it is not offered to the user.\n"
            f"reason: {reason}; figures: {figures if figures is not None else 'unknown'}"
            + (f"\n--- last lines of the error output ---\n{scrub(tail)}" if tail else "")
            + "\nThe candidate is removed when this repair ends.",
        )
    denied = approve(
        ctx,
        "verify_candidate_environment",
        _APPROVE_SUMMARY,
        template="adopt_candidate",
    )
    if denied is not None:
        return denied
    if ctx.cancel is not None and ctx.cancel.is_set():
        return err("cancelled", "The repair was cancelled; nothing was changed.")
    bad = _snapshot_or_error(ctx, "verify_candidate_environment")
    if bad is not None:
        return bad
    added = _lease_current_environment(ctx)  # 旧的 active 留到会话结束，`rollback` 才有地方回去
    try:
        deprepair.adopt_candidate(str(ctx.project_root), python, owner)
    except deprepair.RepairError as exc:
        ctx.release_leases(added)
        return err(
            exc.code,
            _REFUSALS.get(exc.code, "The candidate environment could not be adopted.")
            + f"\nsnapshot: {ctx.call_meta.get('snapshot')}",
        )
    _forget_env_caches(ctx)
    return _done(
        ctx,
        f"The user approved: this project now uses the new environment (the user's script drew {figures} figure(s) "
        "in it). Run try_run to confirm the script in the application before calling finish.",
        "candidate environment adopted",
    )


_REFUSALS = {
    "not_a_candidate": "That environment is not a candidate this repair left behind.",
    "candidate_expired": "The candidate environment was kept for more than 2 hours and has been removed.",
    "candidate_not_applicable": "Tavotto's check failed in a way that says nothing about the user's script "
    "(the interpreter could not start, or timed out), so there is nothing to verify.",
    "candidate_stale": "The project's environment changed after the candidate was built, so it is not adopted.",
}

CANDIDATE_TOOLS: tuple[FixTool, ...] = (
    FixTool(
        "verify_candidate_environment",
        "After change_python ended with `dependency_worker_selftest_failed`, the new environment was kept as a "
        "candidate until this repair ends (the result names its environment id). Tavotto's own check is a tiny "
        "built-in figure, not the user's script, and can itself be wrong. This runs the user's script in the "
        "candidate under the same guarded trial copy as try_run (mode diagnostic), with the run arguments set for "
        "this repair: it must finish, trigger no guard block, and Tavotto's own figure capture must capture and "
        "render at least one figure from it (a figure saved and then closed counts). Only if it passes is the user asked whether to use that "
        "environment; if they agree it becomes the project's environment (takes a snapshot). Does not apply when "
        "Tavotto's check failed because the interpreter could not start or timed out. `env` must be the candidate's "
        "environment id.",
        obj(
            {
                "env": {
                    "type": "string",
                    "description": "Candidate environment id from the change_python result.",
                }
            },
            ["env"],
        ),
        verify_candidate_environment,
        tier="tavotto",
        waits_for_user=True,
    ),
)

__all__ = ["CANDIDATE_TOOLS", "judge", "verify_candidate_environment"]
