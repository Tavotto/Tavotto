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
from dataclasses import dataclass
from pathlib import Path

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


def inspect(root: Path, folder: str | None = None) -> dict:
    """数据文件清单 + 每份的列名 / 类型 / 行数（读表就是 propose 那一份，`ai_data_overview.overview`）。只读、不调模型、不写文件。

    ``folder``：项目相对的文件夹，缺省项目根。返回里的路径都是**项目相对**的；超出 `INSPECT_MAX_FILES` 的只列路径（`more`）。"""
    from . import ai_data_overview, projectenv

    adf = ai_data_figure

    try:
        rel = ai_data_propose.normalize_rel(folder) if folder else ""
    except ValueError:
        raise adf.DataSourceError("data_path_outside_project") from None
    base = projectenv.contained_path(root, rel)
    if base is None or not Path(base).is_dir():
        raise adf.DataSourceError("data_path_outside_project" if base is None else "data_not_found")
    found, truncated = adf.walk_data_files(Path(base), scan_max=adf.PROFILE_SCAN_MAX)
    names = sorted(
        (f"{rel}/{p}" if rel else p)
        for p, _ in found
        if not Path(p).name.startswith("~$") and "tavotto_figures/" not in f"/{p}"
    )
    files = []
    for path in names[:INSPECT_MAX_FILES]:
        try:
            ov = ai_data_overview.overview(root, path)
        except (adf.DataSourceError, ai_data_propose.ProposeError) as exc:
            files.append({"path": path, "status": "unreadable", "code": exc.code})
            continue
        files.append(
            {
                "path": ov["path"],
                "sheet": ov.get("sheet"),
                "status": ov["status"],
                "code": ov.get("code"),
                "rows": ov.get("rows"),
                "columns": [{"name": f["name"], "kind": f["kind"]} for f in ov.get("fields") or []][
                    :INSPECT_MAX_COLUMNS
                ],
                "more_columns": max(0, len(ov.get("fields") or []) - INSPECT_MAX_COLUMNS),
                "preview_rows": [
                    r["cells"][:INSPECT_MAX_COLUMNS] for r in (ov.get("preview_rows") or [])
                ][:INSPECT_PREVIEW_ROWS],
            }
        )
    return {
        "folder": rel,
        "files": files,
        "more": names[INSPECT_MAX_FILES:],
        "truncated": bool(truncated),
    }


def propose(root: Path, **kwargs) -> dict:
    """出备选：原样交给 `ai_data_propose.propose`（唯一实现）。Agent 入口统一用 `render="eager"`：缩略图在这一次里画完、画不出的备选不进列表，
    提交时不再有「懒渲染补画」的等待。"""
    kwargs.setdefault("render", "eager")
    return ai_data_propose.propose(root, project=str(Path(root).resolve()), **kwargs)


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
#: 给模型看的备选 / 数据摘要的字符上限（列名与单元格是不可信输入，只做数据）
AGENT_TEXT_MAX = 6000
#: 随备选给模型看的缩略图张数
AGENT_THUMBNAILS = 2


@dataclass
class AgentState:
    """一个 `data_to_figure` 任务跨轮的父进程状态。`answers` 与 `picked` **只由界面写**（用户点选）：模型的任何输出都碰不到它们——
    这就是「确认题只有用户能答」「新建要等用户选」的结构性保证（ADR 0236 §四）。"""

    folder: str | None = None
    #: 用户在界面上对确认题的回答（并进每次出备选）
    answers: dict = None  # type: ignore[assignment]
    #: 用户点选的备选 id（只认最近一批里的）
    picked: str | None = None
    #: 最近一次出备选的会话与结果（界面据此画卡片 / 问题）
    session: str | None = None
    last: dict | None = None
    created: dict | None = None

    def __post_init__(self):
        if self.answers is None:
            self.answers = {}

    def user_answered(self, answer: dict) -> None:
        """界面：用户点了确认题的一个选项（选项的 `answer` 原样并入）。"""
        self.answers.update(dict(answer))
        self.picked = None

    def user_picked(self, candidate_id: str) -> bool:
        """界面：用户点了一个备选。只认最近一批里有的 id。"""
        items = (self.last or {}).get("items") or []
        if not any(i.get("id") == candidate_id for i in items):
            return False
        self.picked = candidate_id
        return True


def _clip_text(text: str) -> str:
    return text if len(text) <= AGENT_TEXT_MAX else text[: AGENT_TEXT_MAX - 1] + "…"


def agent_hooks(root: Path, *, project_id: str, commit_hooks: CommitHooks, state: AgentState):
    """给内置执行器的 `DataFigureHooks`（`agent_runner/data_figure_tools.py`）。三个回调都不抛：失败 = `ok=False` + 稳定码。"""
    import json

    from .agent_runner import data_figure_tools as dft

    project = str(Path(root).resolve())

    def inspect_cb(folder):
        try:
            out = inspect(root, folder if folder is not None else state.folder)
        except errors() as exc:
            return dft.HookReply(False, "The data could not be listed.", exc.code)
        files = [
            {
                k: f.get(k)
                for k in ("path", "sheet", "status", "rows", "columns")
                if f.get(k) is not None
            }
            for f in out["files"]
        ]
        return dft.HookReply(
            True,
            _clip_text(json.dumps({"files": files, "more": len(out["more"])}, ensure_ascii=False)),
        )

    def propose_cb(args: dict):
        kwargs = {k: args[k] for k in ("table", "sheet", "hint") if k in args}
        folder = args.get("folder", state.folder)
        try:
            out = propose(
                root,
                folder=folder,
                answers=dict(state.answers) or None,
                understand=False,
                **kwargs,
            )
        except errors() as exc:
            return dft.ProposeReply(
                False, text="Tavotto could not propose figures for this data.", code=exc.code
            )
        view = agent_view(out)
        state.last, state.picked = view, None
        kind = view.get("kind")
        if kind == "candidates":
            state.session = view.get("session")
            listing = [
                {
                    "id": i["id"],
                    "kind": i.get("title_code"),
                    "recommended": i.get("recommended"),
                    "values": i.get("values"),
                }
                for i in view.get("items") or []
            ]
            images = []
            for item in (view.get("items") or [])[:AGENT_THUMBNAILS]:
                try:
                    images.append(
                        Path(
                            ai_data_propose.ensure_thumbnail(project, view["session"], item["id"])
                        ).read_bytes()
                    )
                except Exception:  # noqa: BLE001 — 缩略图只是辅助
                    continue
            text = "The user now sees these options in the app and will pick one:\n" + json.dumps(
                listing, ensure_ascii=False
            )
            return dft.ProposeReply(True, "candidates", _clip_text(text), images)
        if kind == "ask":
            text = (
                f"Tavotto needs the user to answer a question ({view.get('question_code')}). "
                "The app shows it with its options; the user's click is the answer."
            )
            return dft.ProposeReply(True, "ask", text)
        return dft.ProposeReply(
            True,
            "nothing",
            "This data cannot be drawn this way: " + ", ".join(map(str, view.get("reasons") or [])),
        )

    def create_cb(candidate_id: str):
        if state.session is None or state.picked != candidate_id:
            return dft.HookReply(
                False, "The user has not picked this option in the app.", "not_picked"
            )
        try:
            out = commit(
                root, state.session, candidate_id, None, project_id=project_id, hooks=commit_hooks
            )
        except errors() as exc:
            return dft.HookReply(False, "The figure was not created.", exc.code)
        if not out.get("script"):
            return dft.HookReply(
                False,
                "The figure was not created; nothing was written.",
                str(out.get("reason_code") or "not_created"),
            )
        state.created = out
        return dft.HookReply(
            True,
            f"Created {out['script']} (data check: {out.get('data_check')}). The user can open it now.",
        )

    return dft.DataFigureHooks(inspect=inspect_cb, propose=propose_cb, create=create_cb)
