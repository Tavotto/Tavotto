"""严格诊断报告的组装：桌面（`/api/diagnostics/bundle`、`/api/diagnostics/summary`、发送包的公共部分）与宿主插件
`tavotto_health`（`diagnostics` 参数，ADR 0248 第 11 期）同一份。

这里只管「往报告里放哪些事实」；脱敏、换形与 ZIP 结构仍只在 `diagnostics`。发送包多出的 `detail-…` / `optional-…`
在 `diagdetail`，**这里不调它**。
"""

from __future__ import annotations

import logging
from pathlib import Path

from . import (
    deprepair,
    envdiag,
    exectrace,
    exectrace_diag,
    pool,
    projectenv,
    taskdiag,
)

LOG = logging.getLogger("tavotto")


def add_project_facts(status: dict, root: str, project_id) -> None:
    """诊断报告 project 段里除项目基本状态之外的事实，原地补进 `status`。"""
    # 「为什么用了这个 Python」必须能在诊断包里读出来（ADR 0018 §诊断）：
    # 是自动接手还是用户挑的、因为缺哪个包、那个环境的版本是多少。
    # **这里不体检**——事实在切换当时就存下来了。
    st = projectenv.state(root)
    try:
        # **按真正生效的那条判**，不是「记住过就算数」：用户在设置里显式
        # 指了别的解释器时，项目记住的那条并不生效，诊断包写成 project_venv
        # 就是在骗人。这一步与报告里既有的 `find_worker_python()` 同档
        # 开销（都可能探测一次），不额外拖慢什么。
        effective = pool.resolve_worker_python(root, discover=False)[1]
    except pool.WorkerError:
        effective = ""
    status["environment_resolution"] = {
        "source": effective,
        "automatic": st.get("automatic", False),
        "trigger": st.get("trigger", ""),
        "module": st.get("module", ""),
        "python_version": st.get("python_version", ""),
        "matplotlib_version": st.get("matplotlib_version", ""),
        "support": st.get("support", ""),
        # 项目内的解释器只出**项目相对**路径：用户主目录名不该无谓地
        # 进诊断包，而相对路径已经足够定位问题。
        "executable": st.get("python_relative", ""),
    }
    # 受控依赖修复的账（ADR 0019 §诊断）：修过几轮、受管环境里装了什么。
    # **不含** index 地址、pip 配置、绝对路径——那三样是这一族功能里
    # 最容易顺手泄漏凭据的地方。
    status["dependency_repair"] = deprepair.diagnostics_state(root)
    # 最近几次缺依赖的现场（缺哪个包、当时谁在渲染、体检过哪些系统解释器、修复目标可不可用）。
    # 这里交原值，换形与脱敏在 `diagnostics._project_section`（bundle schema 4）。
    status["missing_dependencies"] = deprepair.recent_missing_dependencies(root)
    # 脚本拉起外部命令却找不到可执行文件（bundle schema 15）：交原值，换形与脱敏在 `diagnostics._project_section`
    status["missing_commands"] = deprepair.recent_missing_commands(root)
    status["managed_environment_jobs"] = envdiag.recent(Path(root))
    # 最近几次脚本运行 / 准备的结果分类（成功 / 失败 / 取消 + 稳定错误码计数）：试运行与准备把失败接在自己里面
    # （200 + `error` / 会话终局），不进 recent_errors，这里补上「失败过、什么类别」（bundle schema 6）。
    status["recent_runs"] = taskdiag.run_summary(taskdiag.STORE, project_id)


def exec_trace_scopes(project_id, root) -> list[str]:
    """当前项目的两把执行追踪 scope 键（AI 会话按项目根、其余按项目 id）；都没有 = 空（什么都读不到）。"""
    scopes = [exectrace.scope_for(project_id)]
    if root is not None:
        scopes.append(exectrace.scope_for(str(Path(root).resolve())))
    return [s for s in scopes if s]


def exec_trace_section(project_id, root) -> dict | None:
    """诊断包的 `exec-traces.json`：只读、零执行；追踪关闭 / 没有项目 / 读失败都只是「不放这个文件」。"""
    if not exectrace.enabled():
        return None
    try:
        scopes = exec_trace_scopes(project_id, root)
        if not scopes:
            return None
        recent = exectrace.RECORDER.recent(scopes=scopes, limit=exectrace_diag.BUNDLE_TRACES + 1)
        return exectrace_diag.bundle_section(recent)
    except Exception:  # noqa: BLE001 —— 诊断包照出，少这一节
        LOG.debug("执行追踪进诊断包失败", exc_info=True)
        return None


def bundle_inputs(
    status: dict,
    *,
    port: str | None,
    project_id,
    root,
    frontend: dict | None = None,
    frontend_dropped: bool = False,
) -> dict:
    """`diagnostics.build_bundle()` 的参数（导出包与发送包的公共部分）。"""
    return dict(
        project=status,
        port=port,
        frontend=frontend,
        frontend_dropped=frontend_dropped,
        # 本项目最近几次任务的冻结快照（失败在前）；只读登记表，不采集（T04）
        task_snapshots=(
            taskdiag.bundle_section(taskdiag.STORE, project_id) if project_id else None
        ),
        # 本项目最近几次任务的执行追踪（失败在前），出门前经独立的白名单投影（ADR 0151 PR4，bundle schema 9）
        exec_traces=exec_trace_section(project_id, root),
    )
