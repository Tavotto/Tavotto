"""「从数据到图」的提交编排——唯一一份（ADR 0236 §一）。

数据页（`app.py` 的 `/api/ai/data-figure/commit`）、Codex 插件的 MCP 工具（`tavotto_data_commit`）与内置改图助手的
`data_to_figure` 工具集（`create_figure`）都经这里提交一个备选；三者只在 :class:`CommitHooks` 上不同（怎么刷新项目、怎么做提交后的那次渲染），
其余语义——请求号去重与在途占位、懒渲染补画、整理会话的采用门、`prepare_v2` → `run_task`、数据指纹判定、反馈与匿名统计记录——全在本模块，
不许在任何入口另抄一份。

纯标准库、父进程 import；不 import Flask。错误以异常抛出，由入口各自翻译（HTTP 状态码 / MCP 错误 / 工具结果）：

* :class:`Superseded` —— 同一请求号已被新请求取代（HTTP 409 `ai_request_superseded`）；
* :class:`RecipeInvalid` —— 配方在落盘前被 Task Core 拒收（HTTP 409 `data_figure_recipe_invalid`）；
* ``ai_data_propose.ProposeError`` / ``ai_data_figure.DataSourceError`` / ``ai_data_prepare_session.SessionError`` /
  ``ai_data_prepare.PrepareError`` —— 原样抛出，码与状态在异常上；
* 子开关关着时读整理好的表的会话抛 ``SessionError("prepare_disabled", 404)``。
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from . import (
    ai_data_figure,
    ai_data_prepare,
    ai_data_prepare_session,
    ai_data_progress,
    ai_data_propose,
    ai_data_task,
    ai_history,
    ai_tasks,
    datafigfeedback,
    datafigsettle,
)

LOG = logging.getLogger(__name__)


class Superseded(Exception):
    """同一请求号已被新请求取代（与 `ai_bridge.AgentError("ai_request_superseded")` 同码）。"""

    code = "ai_request_superseded"


class RecipeInvalid(Exception):
    """`prepare_v2` 阶段 Task Core 拒收（`TaskError`）：什么都没写。"""

    code = "data_figure_recipe_invalid"


def errors() -> tuple[type[Exception], ...]:
    """本模块的入口会抛出的全部「带稳定码」的异常类（入口据此统一翻译；唯一出处）。"""
    return (
        Superseded,
        RecipeInvalid,
        ai_data_propose.ProposeError,
        ai_data_figure.DataSourceError,
        ai_data_prepare_session.SessionError,
        ai_data_prepare.PrepareError,
    )


@dataclass(frozen=True)
class CommitHooks:
    """宿主差异只有这两样。

    * ``refresh(script_rel) -> dict``：脚本落盘后刷新项目，返回 `ai_bridge.refresh_outcome` 形状的结局；
    * ``render(script_rel) -> Callable[[str], object]``：返回「提交后按刚写下字节的 sha256 渲染一次」的回调
      （数据页 = `_ai_task_hooks(...)["after"]`）。
    """

    refresh: Callable[[str], dict]
    render: Callable[[str], Callable[[str], object]]


#: 「请求号已受理」在途表（进程内）：`(项目, 请求号)`。**占位发生在任何可能耗时的步骤之前**（取会话、`ensure_thumbnail`、`prepare_v2`、
#: `run_task`），所以客户端在 prepare 期间断线后用同一请求号重试，查得到「已受理、未完成」，不会掉进「会话已放弃 → `propose_session_expired` →
#: 客户端以为什么都没写、换号重画」而与原调用随后写出的脚本重复。`finally` 里一定清，所以不会有「永远在途」；
#: 进程重启占位随之消失——此时原调用线程也没了、不会再写，同一请求号重来是一次全新的提交（任务若已登记，`find_request` 查得到，照旧去重）。
_COMMIT_INFLIGHT: set[tuple[str, str]] = set()
_COMMIT_INFLIGHT_LOCK = threading.Lock()


def _claim(project: str, rid: str) -> bool:
    with _COMMIT_INFLIGHT_LOCK:
        if (project, rid) in _COMMIT_INFLIGHT:
            return False
        _COMMIT_INFLIGHT.add((project, rid))
        return True


def _release(project: str, rid: str) -> None:
    with _COMMIT_INFLIGHT_LOCK:
        _COMMIT_INFLIGHT.discard((project, rid))


def check_prepare_gate() -> None:
    """读整理好的表需要子开关 `ai.data_figure.prepare` 也开着（总开关由入口先判）。"""
    if not ai_data_prepare_session.prepare_enabled():
        raise ai_data_prepare_session.SessionError("prepare_disabled", 404)


def deduped_script(root: Path, task_id) -> tuple[str, str] | None:
    """去重响应里补上首次执行写下的脚本（项目相对路径, 文件主干）；没有 / 文件已不在 → None。"""
    if not isinstance(task_id, str) or not task_id:
        return None
    row = ai_history.get(task_id)
    try:
        rel = row["envelope"]["output_contract"]["allowed_writes"][0]
    except (TypeError, KeyError, IndexError):
        return None
    if not isinstance(rel, str) or not rel:
        return None
    full = root / rel
    try:
        if (
            full.is_symlink()
            or not full.is_file()
            or not full.resolve().is_relative_to(root.resolve())
        ):
            return None
    except OSError:
        return None
    return rel, full.stem


def commit(
    root: Path,
    session_id: str,
    item_id: str,
    rid: str | None,
    *,
    project_id: str,
    hooks: CommitHooks,
) -> dict:
    """选中一个备选，只**新建**脚本落盘（语义见 `app.api_ai_data_figure_commit` 的说明）。

    ``root`` = 项目根；``project_id`` = 整理会话登记时用的项目 id（数据页的 `ctx.id`）。返回值就是 HTTP 响应体。
    同一请求号的首次提交还在进行中 → ``{"task": {..., "final": False, "deduped": True}}``，调用方保留请求号继续查。"""
    project = str(root.resolve())
    if rid and not _claim(project, rid):
        return {"task": {"task_id": None, "outcome": None, "final": False, "deduped": True}}
    try:
        with ai_data_progress.track(project, rid, "commit"):
            held: dict = {}
            try:
                return _run(root, project, session_id, item_id, rid, held, project_id, hooks)
            finally:
                _release_prepared_hold(held)
    finally:
        if rid:
            _release(project, rid)


def _release_prepared_hold(held: dict) -> None:
    """放下采用门（正常返回与抛异常的出口都走这里）：**按文件实际有没有落盘**收尾，不看 `run_task()` 有没有正常返回——
    文件与注册表已提交、而终态登记（`record_end`）抛错时，会话也必须进 `adopted`（并记下已采用的表），否则退回 `ready` 会让再提交生成第二套。"""
    job = held.get("job")
    if job is None:
        return
    executor = held.get("executor")
    cand = getattr(executor, "candidate", None)
    committed = bool(cand is not None and cand.committed)
    prep = getattr(cand, "prepared", None)
    ai_data_prepare_session.SESSIONS.end_use(
        job, committed, getattr(prep, "adopt_record", None) if committed else None
    )


def _run(
    root: Path,
    project: str,
    session_id: str,
    item_id: str,
    rid,
    held: dict,
    project_id: str,
    hooks: CommitHooks,
) -> dict:
    from . import ai_bridge  # 重模块：只在提交时才要

    if rid:
        # 先去重、后取会话（同 v1）：首次请求已提交、响应丢了（或会话已过期 / 被放弃），同 id 重发只回既有任务的结局，不再取会话
        known = ai_bridge.find_request(project, rid)
        if known is not None and known["status"] == ai_bridge.REQUEST_SUPERSEDED:
            raise Superseded("ai_request_superseded")
        if known is not None:
            sid = known["session"]
            found = ai_tasks.load(sid) or {"task_id": sid, "outcome": None, "final": None}
            out = {"task": {**found, "deduped": True}}
            recorded = deduped_script(root, found.get("task_id"))
            if recorded is not None:
                out.update(script=recorded[0], stem=recorded[1])
            return out
    sess, item = ai_data_propose.get_item(project, session_id, item_id)
    if sess.prepared is not None:
        check_prepare_gate()
        if sess.prepared.adopted_table is None:
            job, cand_now = ai_data_prepare_session.SESSIONS.begin_use(
                sess.prepared.session, project_id, root
            )
            held["job"] = job
            if cand_now != sess.prepared.cand_sid:
                # 出备选之后又「接着说」换了候选：这批备选读的表已不是它了
                raise ai_data_prepare.PrepareError("prepare_candidate_changed", 409)
        # 已采用之后出的备选（`adopted_table`）：表已在项目里，提交只新建画图脚本；不碰会话的状态
    if item.state == "pending":
        # 懒渲染里还没画的备选：提交前先同步走一遍取图同一条路径（`ensure_thumbnail`：同一个渲染 + 指纹核对、同一把单项锁与并发上限），
        # 不能绕过它——否则指纹对不上的备选会先落盘（脚本 + 注册表条目）、随后缩略图才 422
        try:
            ai_data_propose.ensure_thumbnail(project, session_id, item_id)
        except ai_data_propose.ProposeError as exc:
            if exc.code != "propose_thumbnail_failed":
                raise
    if item.state == "failed":
        # 懒渲染里画不出来 / 数据对不上的备选：与旧模式「不进列表」同一保证，不许提交（此时什么都没写）
        raise ai_data_propose.ProposeError("propose_candidate_unknown")
    sel = ai_data_task.Selection(
        folder_rel=sess.folder_rel,
        table=sess.table,
        sheet=sess.sheet,
        data_sha256=sess.data_sha256,
        confirmed=sess.confirmed,
        recipe=item.recipe,
        title_code=item.code,
        header_line=sess.header_line,
        region=sess.region,
        merge=sess.merge,
        style=sess.style,
        prepared=sess.prepared,
    )
    try:
        prepared = ai_data_task.prepare_v2(root, sel)
        env = ai_data_task.envelope_for_v2(project_key=project, prepared=prepared, rid=rid)
    except ai_tasks.TaskError as exc:
        raise RecipeInvalid(str(exc)) from exc
    ai_data_task.ensure_registered_v2()
    pl = prepared.placement
    executor = ai_data_task.TemplateExecutorV2(
        root,
        sel,
        refresh=hooks.refresh,
        render=lambda sha: hooks.render(pl.script_rel)(sha),
    )
    held["executor"] = (
        executor  # 采用门按它的 `candidate.committed` 收尾（见 `_release_prepared_hold`）
    )
    if prepared.values.large is not None:
        # 落盘后 worker 里读原件 + 缩减 + 画图 + 核对：没有字节进度；提交不可取消
        ai_data_progress.enter("render")
    res = ai_tasks.run_task(env, executor)
    cand = executor.candidate
    out: dict = {"task": res}
    committed = bool(cand is not None and cand.committed)
    if res.get("deduped"):
        recorded = deduped_script(root, res.get("task_id"))
        if recorded is not None:
            out.update(script=recorded[0], stem=recorded[1])
    elif committed:
        out.update(script=pl.script_rel, stem=pl.stem, module=pl.module_rel)
        verdict = ai_data_task.data_verdict(ai_history.get(res.get("task_id")))
        out["data_check"] = verdict
        out["can_delete_script"] = verdict == "mismatch"
        # 候选会话留到 TTL：用户可以接着把同一批里的另一个备选也出成图
        # Agent 入口按这次提交实际读到的那份换名（数据页的回包照用原名）
        ai_data_figure.record_names(prepared.values.neutral_columns, prepared.values.neutral_cells)
        out["cells"] = prepared.cell_stats  # 处理规则实际作用的计数（与图下方说明同一份）
        if prepared.values.large is not None:  # 大表：画出的是缩减后的点（小表的响应没有这一项）
            out["reduced"] = ai_data_propose.reduced_of(prepared.values, prepared.selection.recipe)
        out["unplotted"] = {
            "count": ai_data_propose.unplotted_total(prepared.not_plotted),
            "rows": prepared.not_plotted[:50],
            "code": ai_data_propose.UNPLOTTED_CODE if prepared.not_plotted else None,
        }
        fits = ai_data_propose.tpl.fit_report(prepared.values, prepared.selection.recipe)
        if fits:  # 有拟合线才有这一项（与候选卡上的 `fits` 同一个来源）
            out["fits"] = fits
        if prepared.prepared_info is not None:
            # 三样东西都新建好了（准备脚本、整理好的表、画图脚本）：档位 B + 来源证明事实 + 各自的项目相对路径
            out["prepared"] = {**prepared.prepared_info, "script": pl.script_rel}
    else:
        unmet = ((res.get("verification") or {}).get("unmet")) or []
        if unmet:
            out["reason_code"] = unmet[0].get("reason_code")
        if prepared.prepared_info is not None and res.get("error"):
            # 读整理好的表的提交失败 = 三样都没建（原子）；稳定码取任务的 `error`（`prepare_target_exists` / `disk_full` / `data_changed` …）
            out["reason_code"] = res.get("error")
    if not res.get("deduped"):
        _note_feedback_commit(project, sess, item, out, committed)
        # 匿名统计（ADR 0231 三期出处 A）：与上一行那份内存记录互相独立——只受遥测同意管，不读 `ai.data_figure.feedback`
        datafigsettle.commit(project, sess, item, out, committed, prepared.values)
    return out


def _note_feedback_commit(project: str, sess, item, out: dict, committed: bool) -> None:
    """把采用的结局记进「最近一次出图尝试」（ADR 0231；开关关着 / 任何意外都当没发生）。去重的重发不记。"""
    try:
        if not datafigfeedback.enabled():
            return
        order = list(sess.items)
        datafigfeedback.note_commit(
            project,
            ai_data_propose.feedback_key(sess),
            committed=committed,
            data_check=str(out.get("data_check") or ""),
            reason=str(out.get("reason_code") or ""),
            recipe=item.recipe,
            chosen_rank=order.index(item.id) if item.id in order else 0,
        )
    except Exception:  # noqa: BLE001 - 记不下不影响采用的结果
        LOG.debug("data feedback commit record failed", exc_info=True)


# --------------------------------------------------------------------------- Agent 入口共用的只读部分（ADR 0236 §二 / §三）
#: `inspect` 最多列几份数据文件的概览、每份带几行原文、几列（Agent 用来认列，不是看全表）
INSPECT_MAX_FILES = 20
INSPECT_PREVIEW_ROWS = 3
INSPECT_MAX_COLUMNS = 60


def file_facts(root: Path, path: str) -> dict:
    """单份数据文件给 Agent 看的结构事实：列名、类型、行数、开头至多 `INSPECT_PREVIEW_ROWS` 行。`inspect` 与宿主整理数据
    （`preparehost.start`）给宿主 AI 看的数据内容以这一份为界。读不了 = `status: unreadable` + 稳定码。"""
    from . import ai_data_overview

    try:
        ov = ai_data_overview.overview(root, path, outbound=True)
    except (ai_data_figure.DataSourceError, ai_data_propose.ProposeError) as exc:
        return {"path": path, "status": "unreadable", "code": exc.code}
    fields = ov.get("fields") or []
    facts = {
        "path": ov["path"],
        "sheet": ov.get("sheet"),
        "status": ov["status"],
        "code": ov.get("code"),
        "rows": ov.get("rows"),
        "columns": [{"name": f["name"], "kind": f["kind"]} for f in fields][:INSPECT_MAX_COLUMNS],
        "more_columns": max(0, len(fields) - INSPECT_MAX_COLUMNS),
        "preview_rows": [r["cells"][:INSPECT_MAX_COLUMNS] for r in (ov.get("preview_rows") or [])][
            :INSPECT_PREVIEW_ROWS
        ],
    }
    return ai_data_figure.mask_options(facts)  # 问卷列名里的回答选项是单元格内容


def inspect(root: Path, folder: str | None = None) -> dict:
    """数据文件清单 + 每份的列名 / 类型 / 行数（读表就是 propose 那一份，`ai_data_overview.overview`）。只读、不调模型、不写文件。

    ``folder``：项目相对的文件夹，缺省项目根。返回里的路径都是**项目相对**的；超出 `INSPECT_MAX_FILES` 的只列路径（`more`）。"""
    from . import datalink

    adf = ai_data_figure

    try:
        rel = ai_data_propose.normalize_rel(folder) if folder else ""
    except ValueError:
        raise adf.DataSourceError("data_path_outside_project") from None
    base = datalink.resolve(root, rel)  # `@data/…` = 关联的外部数据文件夹（只读）
    if base is None or not Path(base).is_dir():
        raise adf.DataSourceError("data_path_outside_project" if base is None else "data_not_found")
    found, truncated = adf.walk_data_files(Path(base), scan_max=adf.PROFILE_SCAN_MAX)
    names = sorted(
        (f"{rel}/{p}" if rel else p)
        for p, _ in found
        if not Path(p).name.startswith("~$") and "tavotto_figures/" not in f"/{p}"
    )
    files = [file_facts(root, path) for path in names[:INSPECT_MAX_FILES]]
    return {
        "folder": rel,
        "files": files,
        "more": names[INSPECT_MAX_FILES:],
        "truncated": bool(truncated),
    }


#: 看结构（`layout`）里 `table` / `sheet` / `window` 的长度上限：与出备选的文字参数同量级
_LAYOUT_ARG_MAX = 1024


def layout(
    root: Path,
    folder: str | None,
    table: object,
    sheet: object = None,
    window: object = None,
) -> dict:
    """（ADR 0249 第 3 期）外部 agent 看一份表的结构：与内置整理 agent 的 `look_table` 同一个 `ai_data_layout.table_layout`——工作表清单、
    有界的格子窗口（A1 坐标，可翻页）、合并单元格、认出的几块、规则读法。只读、不调模型、不写文件。

    `table` 相对 `folder`（与 `propose` 同一口径），只认发现遍历实际列出的数据文件（链接 / 隐藏项 / 剪枝目录 / 非表格后缀落不进来，同 `with_explicit_table`）；
    参数不对 `propose_input_invalid`（`layout_window_invalid` / `layout_sheet_not_found` 作原因）；文件读不了回 `{"ok": False, "code"}`。返回里每个字符串过 `scrub_secret_shapes`。"""
    from . import ai_data_layout, datalink
    from .fixtools import readscope

    adf = ai_data_figure
    for name, value in (("table", table), ("sheet", sheet), ("window", window)):
        if value is not None and (not isinstance(value, str) or len(value) > _LAYOUT_ARG_MAX):
            raise ai_data_propose.ProposeError("propose_input_invalid", name)
    if not table:
        raise ai_data_propose.ProposeError("propose_input_invalid", "table")
    try:
        rel = ai_data_propose.normalize_rel(folder) if folder else ""
    except ValueError:
        raise adf.DataSourceError("data_path_outside_project") from None
    base = datalink.resolve(root, rel)
    if base is None or not Path(base).is_dir():
        raise adf.DataSourceError("data_path_outside_project" if base is None else "data_not_found")
    found, _ = adf.walk_data_files(
        Path(base), legacy=False, scan_max=adf.PROFILE_SCAN_MAX, want=table
    )
    hit = next(
        (f[0] for f in found if f[0] == table and not Path(f[0]).name.startswith("~$")), None
    )
    if hit is None:
        raise adf.DataSourceError("data_not_found")
    try:
        out = ai_data_layout.table_layout(Path(base) / PurePosixPath(hit), sheet, window)
    except ai_data_layout.LayoutError as exc:
        raise ai_data_propose.ProposeError("propose_input_invalid", exc.code) from None

    def scrub(
        v,
    ):  # 格子、列名、块的第一行都是文件内容：每个字符串都过密钥形状规则（键是坐标 / 字段名，不动）
        if isinstance(v, str):
            return readscope.scrub_secret_shapes(v)
        if isinstance(v, list):
            return [scrub(x) for x in v]
        if isinstance(v, dict):
            return {k: scrub(x) for k, x in v.items()}
        return v

    return {"folder": rel, "table": hit, **scrub(out)}


def propose(root: Path, **kwargs) -> dict:
    """给 Agent 的出备选：`_propose_local` 的结果（与带参数的报错）过一遍 `outbound`。"""
    names: set = set()
    try:
        with ai_data_figure.recording_names(names):
            out = _propose_local(root, **kwargs)
    except ai_data_propose.ProposeError as exc:
        if exc.params:
            exc.params = outbound(exc.params, names)
        raise
    return outbound(out, names)


def outbound(value, names: set):
    """回给 AI 之前的唯一一道：这次读表时记下的拼出来的字样换中性名，再遮回答选项（`mask_options`）。"""
    adf = ai_data_figure
    return adf.mask_options(adf.neutralize(value, *adf.neutral_maps(names)))


def _propose_local(root: Path, **kwargs) -> dict:
    """出备选：交给 `ai_data_propose.propose`（唯一实现），回包是本机列名、不许直接给 AI。Agent 入口统一用 `render="eager"`：
    缩略图在这一次里画完、画不出的备选不进列表，提交时不再有「懒渲染补画」的等待。"""
    kwargs.setdefault("render", "eager")
    if kwargs.get("answers") or kwargs.get("hint"):  # AI 按占位名点列
        local = ai_data_figure.local_names(
            _summaries(
                root,
                kwargs.get("folder"),
                kwargs.get("table"),
                kwargs.get("sheet"),
                kwargs.get("region"),
            )
        )
        for key in ("answers", "hint"):
            if kwargs.get(key) is not None:
                kwargs[key] = ai_data_figure.rename_text(kwargs[key], local)
    return ai_data_propose.propose(root, project=str(Path(root).resolve()), **kwargs)


def _summaries(
    root: Path, folder: str | None, table: str | None, sheet: str | None, region: str | None
) -> list:
    """点名范围里各张表的摘要（占位名 ↔ 本机原文都从这里取）。点了表就照同一张 / 同一块重读（整页读不成、
    只能按区域读的表不在扫描清单里）。读不了 = 空。"""
    from . import datalink

    adf = ai_data_figure
    try:
        base = datalink.resolve(root, ai_data_propose.normalize_rel(folder) if folder else "")
        if base is None:
            return []
        if table:
            target = (Path(base) / table).resolve()
            if not target.is_relative_to(Path(base).resolve()) or not target.is_file():
                return []  # 名字来自模型：不出这个文件夹
            return [adf.inspect_data_source(target, sheet=sheet, v2=True, region=region)]
        tables = adf.profile_folder(Path(base)).tables
    except (ValueError, OSError, adf.DataSourceError):
        return []
    return [t.summary for t in tables if sheet is None or t.sheet == sheet]


#: 给 Agent 看的备选只留这些键（缩略图另取；`thumbnail_url` 是数据页的 HTTP 路径，对 Agent 没用）
_AGENT_ITEM_KEYS = ("id", "title_code", "why_code", "recommended", "coverage", "values", "fits")


def agent_view(out: dict) -> dict:
    """`propose` 的结果 → Agent 入口的紧凑形状（MCP 与内置工具集同一份）：去掉只有数据页用得上的字段。"""
    if out.get("kind") != "candidates":
        return dict(out)
    view = {k: v for k, v in out.items() if k not in ("items",)}
    view["items"] = [
        {k: item[k] for k in _AGENT_ITEM_KEYS if k in item} for item in out.get("items") or []
    ]
    return view


def build_manifests(worker, stems: list[str], expected_sha256: str) -> dict:
    """没有 Flask 的宿主（MCP）提交后的那次渲染：一个**新起的** safe worker 跑新脚本，核对它执行的就是刚写下的字节，读各 stem 的 manifest。

    与 `app._ai_task_hooks(...)["after"]` 同一判据（`last_build_source_sha256` 必须等于提交字节的 sha256，否则 `StaleSession`）。"""
    import json

    from . import ai_figure_edit, figcapture

    if not worker.built:
        worker.ensure_built()
    got = getattr(worker, "last_build_source_sha256", None)
    if got != expected_sha256:
        raise ai_figure_edit.StaleSession(
            f"session executed {got!r}, committed {expected_sha256!r}"
        )
    out = {}
    for stem in stems:
        try:
            out[stem] = json.loads(
                Path(figcapture.usable_preview_path(worker.out_dir, stem, ".json")).read_text(
                    encoding="utf-8"
                )
            )
        except (OSError, ValueError):
            continue
    return out


# --------------------------------------------------------------------------- 内置执行器的父进程一侧（ADR 0236 §三）
#: 给模型看的数据清单 / 画法摘要的字符上限（列名是不可信输入，只做数据）
AGENT_TEXT_MAX = 6000


@dataclass
class Handoff:
    """交给数据页草稿标签的东西：哪张表、引擎按用户的话（`hint`）选定的横轴 / 纵轴 / 分组。**只有这三项**：
    确认题（误差类型 / 数据设计 / 看图目的 / 样本编号）不在这里，只由用户在数据页右栏点（ADR 0236 §四）。"""

    path: str
    sheet: str | None
    picks: dict
    candidates: int
    recommended: str | None

    def public(self) -> dict:
        return {
            "file": {"path": self.path, "sheet": self.sheet},
            "picks": dict(self.picks),
            "candidates": self.candidates,
            "recommended": self.recommended,
        }


@dataclass
class AgentState:
    """一个助手数据会话跨轮的父进程状态。`handoff` 只由出画法的回调写。"""

    folder: str | None = None
    handoff: Handoff | None = None
    #: 本会话读表时记下的拼名（`recording_names`）：界面显示时换回原名，用户带回来的原名再换成中性名
    names: set = field(default_factory=set)


def _clip_text(text: str) -> str:
    text = ai_data_figure.mask_options(text)  # 先遮后截
    return text if len(text) <= AGENT_TEXT_MAX else text[: AGENT_TEXT_MAX - 1] + "…"


def _picks_of(roles: object) -> dict:
    """懒模式响应的 `roles` → 数据页 `answers` 的 `x` / `y` / `group`（列名或 `none`；纵轴一列时是字符串）。
    「把列当分组」（`stack`）、「几列是重复测量」（`replicates`）或形状不认识：不带（数据页按默认出，与直接点文件相同）。"""
    if not isinstance(roles, dict) or roles.get("stack") or roles.get("replicates"):
        return {}
    y = roles.get("y")
    if not isinstance(y, list) or not y or not all(isinstance(c, str) for c in y):
        return {}
    picks: dict = {"y": y[0] if len(y) == 1 else list(y)}
    for key in ("x", "group"):
        value = roles.get(key)
        picks[key] = value if isinstance(value, str) and value else "none"
    return picks


def listing_text(root: Path, folder: str | None, names: set | None = None) -> str:
    """数据清单（给模型的第一条消息用）：表、工作表、行数、列名与类型。**没有单元格的值**（`inspect` 的预览行不给模型）。"""
    import json

    with ai_data_figure.recording_names(set() if names is None else names):
        out = inspect(root, folder)
    files = [
        {
            k: f.get(k)
            for k in ("path", "sheet", "status", "rows", "columns")
            if f.get(k) is not None
        }
        for f in out["files"]
    ]
    return _clip_text(json.dumps({"files": files, "more": len(out["more"])}, ensure_ascii=False))


def _honored(asked: dict, roles) -> dict:
    """`asked`（模型给的 `x` / `y` / `group`）里引擎实际采纳了的那几项：响应 `roles` 里同一个值（`y` 要点名的每一列都在纵轴里）。"""
    if not isinstance(roles, dict):
        return {}
    out = {}
    for key, want in asked.items():
        got = roles.get(key)
        if key == "y":
            names = [want] if isinstance(want, str) else list(want)
            ok = isinstance(got, list) and set(names) <= set(got)
        else:
            ok = got == (None if want == "none" else want)
        if ok:
            out[key] = want
    return out


def agent_hooks(root: Path, *, state: AgentState):
    """给内置执行器的 `DataFigureHooks`（`agent_runner/data_figure_tools.py`）。回调都不抛：失败 = `ok=False` + 稳定码。

    出画法用懒模式（不渲染、每个问题先用默认、不起「读懂数据」）：模型看不到缩略图，也不会碰到确认题。有画法 = 记下交接、放掉这个候选会话
    （数据页打开草稿时按交接的表和列自己再出一次；不占 `MAX_SESSIONS` 的名额）。"""
    import json

    from .agent_runner import data_figure_tools as dft

    project = str(Path(root).resolve())

    def inspect_cb(folder):
        try:
            where = folder if folder is not None else state.folder
            return dft.HookReply(True, listing_text(root, where, state.names))
        except errors() as exc:
            return dft.HookReply(False, "The data could not be listed.", exc.code)

    def propose_cb(args: dict):
        with ai_data_figure.recording_names(state.names):
            return propose_recorded(args)

    def propose_recorded(args: dict):
        kwargs = {k: args[k] for k in ("table", "sheet", "hint") if k in args}
        # 模型给的列角色（P1 改法 6）：与右栏下拉选列同一种 `answers`，引擎按列角色规则核、不合格当没给；
        # 不带 `axes: user`（那是用户亲手选的标记，模型给的与自动套用的都不带）。确认题的答案这里永远没有（ADR 0236 §四）
        asked = {k: args[k] for k in ("x", "y", "group") if k in args}
        # 与数据页同一种写法：不给文件夹、`table` 是项目相对路径（清单里列的就是它）；模型另给了文件夹而表名是相对它的，拼成项目相对
        folder = args.get("folder")
        table = kwargs.get("table")
        if isinstance(folder, str) and folder.strip("/") and isinstance(table, str):
            prefix = folder.strip("/") + "/"
            if not table.startswith(prefix):
                kwargs["table"] = prefix + table

        def run(answers: dict | None) -> dict:
            return _propose_local(
                root, folder=None, render="lazy", understand=False, answers=answers, **kwargs
            )

        try:
            out = None
            if asked:
                try:
                    out = run(asked)
                    # 引擎不收的那几项（不是列名 / 角色不合）只是「当没给」，却仍占着键：`y` 在场时那句话里点名的多列就不再推断（Codex #2844 P1）。
                    # 核对响应里实际用上的列角色，没被采纳的剔掉再出一次；一项都没采纳就只按那句话出
                    kept = (
                        _honored(asked, outbound(out.get("roles"), state.names))
                        if out.get("kind") == "candidates"
                        else {}
                    )
                    if kept != asked:
                        out = run(kept) if kept else None
                except errors():
                    out = None
            # 没给列角色，或照它出不了画法（报错 / 问题 / 一个都没有）：只按那句话出（与没给这三个参数逐字相同），
            # 不让多给的参数把能画的表变成画不出
            if out is None or out.get("kind") != "candidates" or not out.get("items"):
                out = run(None)
        except errors() as exc:
            return dft.ProposeReply(False, text="Tavotto could not read this table.", code=exc.code)
        if out.get("kind") != "candidates" or not out.get("items"):
            reasons = ", ".join(map(str, out.get("reasons") or [])) or "no usable columns"
            return dft.ProposeReply(True, "nothing", f"This table cannot be drawn: {reasons}.")
        session = out.get("session")
        items = out.get("items") or []
        top = next((i for i in items if i.get("recommended")), items[0])
        state.handoff = Handoff(
            path=str(out.get("table") or kwargs.get("table") or ""),
            sheet=out.get("sheet") if isinstance(out.get("sheet"), str) else None,
            picks=_picks_of(out.get("roles")),
            candidates=len(items),
            recommended=top.get("title_code") if isinstance(top.get("title_code"), str) else None,
        )
        shown = outbound(state.handoff.picks, state.names)  # 交给数据页的仍是本机列名
        if isinstance(session, str):
            try:
                ai_data_propose.discard(project, session)
            except Exception:  # noqa: BLE001 — 放不掉也会按 TTL 过期
                pass
        summary = {
            "table": state.handoff.path,
            "columns": shown,
            "options": [i.get("title_code") for i in items],
        }
        return dft.ProposeReply(
            True,
            "handoff",
            _clip_text(
                "The app now shows these options to the user: "
                + json.dumps(summary, ensure_ascii=False)
            ),
        )

    return dft.DataFigureHooks(inspect=inspect_cb, propose=propose_cb)
