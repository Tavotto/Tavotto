"""严格诊断报告的组装：桌面（`/api/diagnostics/bundle`、`/api/diagnostics/summary`、发送包的公共部分）与宿主插件
`tavotto_health`（`diagnostics` 参数，ADR 0248 第 11 期）同一份。

这里只管「往报告里放哪些事实」；脱敏、换形与 ZIP 结构仍只在 `diagnostics`。发送包多出的 `detail-…` / `optional-…`
在 `diagdetail`，**这里不调它**。

插件那一侧（`export_summary` / `export_bundle`）只出严格导出那一份、只写数据目录、不联网：不走发送包那条路
（`diagsend` / `diagdetail`，后者带脚本打印内容与单元格值、还做 DNS 解析），也不起编码 Agent 的 CLI 探测。
"""

from __future__ import annotations

import hashlib
import io
import logging
import os
import secrets
import time
import zipfile
from pathlib import Path

from . import (
    config,
    deprepair,
    diagnostics,
    envdiag,
    exectrace,
    exectrace_diag,
    pool,
    projectenv,
    registry,
    taskdiag,
    tutorial,
)

LOG = logging.getLogger("tavotto")

#: 插件存诊断包的目录（数据目录下，不进项目）
BUNDLE_DIR = "diagnostics"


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


def disk_status(root: str, project_id) -> dict:
    """没有 Flask 项目上下文时的 project 段：只读磁盘、不起 worker。备份 / 排版目录的规则只在桌面，这里不抄。"""
    path = Path(root)
    reg = registry.Registry()
    try:
        reg.load(path)
    except (OSError, ValueError, RuntimeError):
        LOG.debug("诊断: 项目注册表读不出来", exc_info=True)
    status = {
        "open": True,
        "id": project_id,
        "figures_dir": str(path),
        "name": path.name,
        "exists": path.is_dir(),
        "writable": os.access(path, os.W_OK),
        "scripts": len(reg.all_scripts()),
        "settings": config.project_settings(str(path)),
        "export_dir": str(config.project_export_location(path)),
        "home_dir": str(Path.home()),
        "tutorial": tutorial.is_tutorial_path(path),
    }
    add_project_facts(status, str(path), project_id)
    return status


def _disk_report(root: str | None, project_id) -> tuple[dict, dict]:
    status = disk_status(root, project_id) if root else {"open": False}
    return status, diagnostics.build_report(status, None, probe_ai=False)


def export_summary(root: str | None, project_id) -> str:
    """与设置里「复制诊断」同一种纯文本（严格脱敏）。"""
    return diagnostics.render_text(_disk_report(root, project_id)[1])


def export_bundle(root: str | None, project_id) -> dict:
    """严格诊断包（与「导出诊断包」同一种）写进数据目录；从不覆盖旧包。回位置与条目清单，不回内容。"""
    status, report = _disk_report(root, project_id)
    inputs = bundle_inputs(status, port=None, project_id=project_id if root else None, root=root)
    data = diagnostics.build_bundle(**inputs, report=report)
    folder = config.data_dir() / BUNDLE_DIR
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = folder / f"tavotto-diagnostics-{stamp}-{secrets.token_hex(4)}.zip"
    with open(dest, "xb") as fh:
        fh.write(data)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        entries = [{"name": i.filename, "bytes": i.file_size} for i in z.infolist()]
    return {
        "path": str(dest),
        "entries": entries,
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }
