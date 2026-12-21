"""宿主里的「转成可编辑」（ADR 0248 第 3 期）：把 `convert_to_editable` 开放给 Codex / Claude Code 等宿主插件里的 Agent。

**不另写第二套**：改写由宿主自己的模型做（它读原脚本、写整份 Matplotlib 版），Tavotto 只管桌面转换里「不靠模型」的那一半，
而且就是同一份代码——

* 候选工作区、原脚本不动、项目指纹基线：`ai_convert.create_candidate`；
* 写入：`convertwrite.write`（目标路径只由 Tavotto 定，工具参数里没有路径；内容 UTF-8、非空、≤ 2 MiB）；
* 校验：`ConvertAdapter._precommit`（桌面转换任务提交前的**全部**检查：候选树只多目标一个文件、语法、用了 Matplotlib、
  没有用 Pillow 画字、资源路径不指向候选缓存、项目上下文与原脚本不变、影子脚本真跑一遍并捕获到图、项目指纹不变）；
* 并排对照：`ai_convert.comparison_of`（原图 / 新版的尺寸、宽高比、非图形输出证据，与桌面同一份）；
* 留存与采用：`ai_convert.stage` / `adopt` / `discard`（新建不覆盖、原脚本 sha256 与候选摘要采用前再核）。

宿主这一侧只补三件事：

1. **起候选、收内容**：`start` 只开候选并回做法说明；带 `content` 才写入并校验。校验不过回 `needs_fix`（带每条的修正指令），
   宿主改完用同一个 `convert_id` 再交（最多 `MAX_SUBMISSIONS` 次，与桌面「Agent 1 次 + 修正 1 次」同量级略放宽）；
2. **不替用户装包**：桌面转换校验前会按用户的依赖决定自动装包 / 停住等确认；宿主里**不接依赖钩子**（装包要用户点头，宿主没有卡片），
   缺包照实报 `missing_dependency`，由调用方转 `tavotto_fix`；
3. **采用先预览**（ADR §五）：宿主没有「采用」按钮，`adopt` 第一次只回预览（会新建哪个文件）+ `next: ask_user`，用户同意后带
   `explicit_confirm=true` 再调才写进项目。

候选目录在数据目录（`ai_convert.CONVERT_DIR`），与桌面共用；留存后的候选换进程也取得到（`status` / `adopt` 按项目 + id 从磁盘读）。
纯标准库之外只依赖引擎里的纯模块；不 import Flask / app。
"""

from __future__ import annotations

import atexit
import os
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

from . import (
    ai_convert,
    ai_figure_edit,
    ai_prompt_pack,
    ai_tasks,
    convertrun,
    convertwrite,
    projectenv,
    rasterhint,
    sourcelang,
)

#: 同一个候选最多交几次内容（含第一次）：桌面是 Agent 1 次 + 有界修正 1 次，宿主这边模型是外部的，多给一次
MAX_SUBMISSIONS = 3
#: 本进程同时留着几个还没留存的候选（超出时最老的丢掉并删目录）
MAX_OPEN = 8

STATUS_READY = "ready"
STATUS_NEEDS_FIX = "needs_fix"
STATUS_AWAITING = "awaiting_content"
STATUS_CONFIRM = "needs_confirmation"
STATUS_ADOPTED = "adopted"

#: 这个模块自己的失败码（其余沿用 `ai_convert.ConvertError` 的稳定码）
CODE_DISABLED = "convert_disabled"
CODE_BAD_ARGS = "bad_arguments"
CODE_EXHAUSTED = "convert_attempts_exhausted"
CODE_NEEDS_FIX = "convert_needs_fix"


class ConvertHostError(Exception):
    """调用方（桥）按 `code` 翻成回包；`status` 只给日志参考。"""

    def __init__(self, code: str, status: int = 400):
        super().__init__(code)
        self.code = code
        self.status = status


@dataclass
class _Open:
    cand: ai_convert.ConvertCandidate
    project: str
    submissions: int = 0
    #: 最近一次校验里的预览图（线格式，`agent_runner.media` 校验过的才带出）
    images: list = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)


class _HostRun:
    """`ConvertAdapter._precommit` 读的那几项：预算、取消标记、记账。每次提交一份新的（渲染预算每次 1）。"""

    def __init__(self, submissions: int) -> None:
        self.envelope = type(
            "_Envelope",
            (),
            {
                "budget": ai_tasks.Budget(
                    max_agent_runs=MAX_SUBMISSIONS,
                    max_renders=1,
                    max_wall_s=1800.0,
                    max_corrections=MAX_SUBMISSIONS - 1,
                )
            },
        )()
        #: 「接着真会修正」= 缺输出这类失败记成失败、让宿主补；最后一次提交不再要求（结果照常交给用户，缺项随对照带出）
        self.used = {"agent_runs": submissions, "corrections": submissions - 1, "renders": 0}
        self.cancel_event = threading.Event()

    def charge(self, key: str, n: int = 1) -> None:
        if self.used[key] + n > self.envelope.budget.limit(key):
            raise ai_tasks.BudgetExceeded(key)
        self.used[key] += n

    def cancelled(self) -> bool:
        return self.cancel_event.is_set()


_LOCK = threading.Lock()
_OPEN: OrderedDict[str, _Open] = OrderedDict()
#: adopt 的两步确认：id -> 预览时的候选摘要（一次性）；摘要变了（重新提交 / 让 AI 再对一次）就作废
_PREVIEWED: dict[str, str] = {}


def available() -> bool:
    """总开关（与桌面同一个逃生口 `ai.convert.enabled` / `TAVOTTO_NO_CONVERT_TO_EDITABLE=1`）。"""
    return ai_convert.enabled()


def reset_for_tests() -> None:
    with _LOCK:
        for o in list(_OPEN.values()):
            ai_convert.remove_dir(o.cand.dir)
        _OPEN.clear()
        _PREVIEWED.clear()


#: 上一个进程没收尾留下的、还没留存（没有 meta）的候选目录，超过这个年龄才清：
#: 新开的候选（可能是桌面应用或另一个宿主进程正在用的）不碰
ORPHAN_S = 3600.0
#: 宿主候选目录里的空标记文件：`CONVERT_DIR` 桌面与宿主共用，孤儿清扫只认带它的目录，不动桌面自己的候选
HOST_MARK = ".tavotto-host"
_ATEXIT = {"registered": False}


def sweep_orphans(now: float | None = None) -> int:
    """清掉带宿主标记（`HOST_MARK`）、没有留存记录（没有 meta）、不在本进程候选表里、且超过 `ORPHAN_S` 没动过的候选目录。
    没有标记的（桌面应用自己的候选）一律不碰。

    宿主断开时 `shutdown` 来不及跑（被杀 / 崩溃）的候选会留下拷贝的源脚本、参考图和项目上下文；
    已留存（ready / adopted / failed_kept）的目录语义不同，仍由 `ai_convert.prune_expired` 按期清。"""
    now = time.time() if now is None else now
    with _LOCK:
        live = set(_OPEN)
    removed = 0
    try:
        entries = list(ai_convert.CONVERT_DIR.iterdir())
    except OSError:
        return 0
    for d in entries:
        try:
            if not d.is_dir() or d.is_symlink() or d.name in live:
                continue
            if not (d / HOST_MARK).is_file() or (d / ai_convert.META_NAME).exists():
                continue
            if now - d.stat().st_mtime > ORPHAN_S:
                ai_convert.remove_dir(d)
                removed += 1
        except OSError:
            continue
    return removed


def shutdown() -> None:
    """进程退出前删掉没留存的候选（留存的 ready 候选留着，桌面 / 下次会话还能采用）；不抛。"""
    with _LOCK:
        opens = list(_OPEN.values())
        _OPEN.clear()
    for o in opens:
        try:
            if not o.cand.ready:
                ai_convert.remove_dir(o.cand.dir)
        except Exception:  # noqa: BLE001 - 退出路径上不能再抛
            pass


def _project_key(project_root: str | os.PathLike) -> str:
    """与 `ai_convert.stage` 写进 meta 的 `project` 同一个形状。"""
    return str(Path(project_root).resolve())


def _find(sid: object, project: str) -> _Open | None:
    if not isinstance(sid, str):
        return None
    with _LOCK:
        o = _OPEN.get(sid)
    return o if o is not None and o.project == project else None


def _drop(sid: str) -> None:
    with _LOCK:
        _OPEN.pop(sid, None)
        _PREVIEWED.pop(sid, None)


def _validated_request(
    root: Path, script: object, library: object, source_language: object
) -> tuple[Path, str, str | None, str]:
    """与 `POST /api/ai/convert` 同一套请求校验（脚本只认项目内相对路径；python 要 `.py` 加位图库；R / MATLAB 不给库、内容复核语言）。"""
    language = sourcelang.PYTHON if source_language is None else source_language
    if not isinstance(script, str) or not script or language not in sourcelang.LANGUAGES:
        raise ConvertHostError(CODE_BAD_ARGS)
    foreign = language in sourcelang.FOREIGN
    if foreign:
        if library is not None:
            raise ConvertHostError(CODE_BAD_ARGS)
    elif not script.endswith(".py") or library not in rasterhint.LIBRARIES:
        raise ConvertHostError(CODE_BAD_ARGS)
    real = projectenv.contained_path(root, script)
    if real is None or not Path(real).is_file():
        raise ConvertHostError("script_not_found", 404)
    if foreign and sourcelang.detect_file(real) != language:
        raise ConvertHostError("convert_source_language_mismatch")
    rel = Path(os.path.relpath(real, os.path.realpath(root))).as_posix()
    return Path(real), rel, library if isinstance(library, str) else None, language


def _original_in_project(root: Path, original: object) -> str | None:
    """对照用的原图（项目相对）：给了就认（必须在项目里的文件）；R / MATLAB 没给时用脚本旁同名位图。"""
    if isinstance(original, str) and original:
        got = projectenv.contained_path(root, original)
        if got is not None and Path(got).is_file():
            return Path(os.path.relpath(got, os.path.realpath(root))).as_posix()
        return None
    return None


def _guidance(o: _Open) -> dict:
    c = o.cand
    return {
        "guidance": ai_prompt_pack.convert_host_guidance(
            script=Path(c.script_rel).name,
            target=c.target_name,
            library=c.library,
            source_language=c.source_language,
        ),
        "target_name": c.target_name,
        "source_language": c.source_language,
        "library": c.library,
        "original": c.original_rel,
    }


def start(
    *,
    project_root: str | os.PathLike,
    script: object = None,
    library: object = None,
    source_language: object = None,
    original: object = None,
    convert_id: object = None,
    content: object = None,
    hooks: dict | None = None,
) -> dict:
    """起一个转换候选（`convert_id` 缺省）或给已有候选再交一次内容（带 `convert_id`）。

    只给脚本信息 = 只开候选并回做法说明；带 `content` = 写入并校验。`hooks`：测试注入假 runner（`{"runner": ...}`）。"""
    if not available():
        raise ConvertHostError(CODE_DISABLED, 404)
    root = Path(project_root)
    project = _project_key(root)
    if content is not None and not isinstance(content, str):
        raise ConvertHostError(CODE_BAD_ARGS)
    if convert_id is not None:
        o = _find(convert_id, project)
        if o is None:
            raise ai_convert.ConvertError("convert_not_found", 404)
        if content is None:
            raise ConvertHostError(CODE_BAD_ARGS)
        if not o.cand.dir.is_dir():
            # 目录没了（别的进程的孤儿清扫、或被人手动清掉）：忘掉这条，回「找不到」，让宿主重新 start
            with _LOCK:
                _OPEN.pop(str(convert_id), None)
                _PREVIEWED.pop(str(convert_id), None)
            raise ai_convert.ConvertError("convert_not_found", 404)
        return _submit(o, content)
    real, rel, lib, language = _validated_request(root, script, library, source_language)
    original_rel = _original_in_project(root, original)
    if original_rel is None and language in sourcelang.FOREIGN and not original:
        near = ai_convert.sibling_original(real)
        got = projectenv.contained_path(root, str(near)) if near is not None else None
        if got is not None and Path(got).is_file():
            original_rel = Path(os.path.relpath(got, os.path.realpath(root))).as_posix()
    original_path = (
        Path(projectenv.contained_path(root, original_rel) or "") if original_rel else None
    )
    ai_convert.ensure_registered()
    sweep_orphans()
    if not _ATEXIT["registered"]:
        _ATEXIT["registered"] = True
        atexit.register(shutdown)
    sid = uuid.uuid4().hex[:12]
    cand = ai_convert.create_candidate(
        sid,
        real,
        root,
        rel,
        library=lib,
        source_language=language,
        original_path=original_path,
        original_rel=original_rel,
    )
    hooks = hooks or {}
    # 宿主标记在起跑基线之后写，要并进基线，否则候选树检查会把它当成「改了别的文件」
    (cand.dir / HOST_MARK).write_bytes(b"")
    cand.tree_before = ai_figure_edit._tree(cand.dir) or cand.tree_before
    cand.extras["runner"] = hooks.get("runner") or convertrun.make_runner(root, rel)
    cand.extras["cancel"] = threading.Event()
    o = _Open(cand=cand, project=project)
    evicted: list[_Open] = []
    with _LOCK:
        _OPEN[sid] = o
        while len(_OPEN) > MAX_OPEN:
            _sid, old = _OPEN.popitem(last=False)
            _PREVIEWED.pop(_sid, None)
            evicted.append(old)
    for old in evicted:
        if not old.cand.ready:
            ai_convert.remove_dir(old.cand.dir)
    out = {
        "ok": True,
        "status": STATUS_AWAITING,
        "convert_id": sid,
        "script": rel,
        "submissions_left": MAX_SUBMISSIONS,
        **_guidance(o),
    }
    if content is not None:
        return {**out, **_submit(o, content)}
    return out


# --------------------------------------------------------------------------- 交内容、校验
def _wrap_runner(o: _Open) -> None:
    """让校验运行带上渲染预览图：把 `with_images` 版的结果里的图记下来（`run_validation` 只在传 `evidence` 时才取，这里不动它）。"""
    cand = o.cand
    base = cand.extras.get("_host_base_runner") or cand.extras["runner"]
    cand.extras["_host_base_runner"] = base
    plain = getattr(base, "with_images", None)
    if plain is None:
        cand.extras["runner"] = base
        return

    def runner(figures_dir, rel, write_roots=None):
        out = plain(figures_dir, rel, write_roots) or {}
        o.images = list(out.get("images") or [])
        return out

    runner.force_cancel = getattr(base, "force_cancel", None)  # type: ignore[attr-defined]
    runner.runtime_hint = getattr(base, "runtime_hint", None)  # type: ignore[attr-defined]
    cand.extras["runner"] = runner


def _reset_attempt(o: _Open) -> None:
    c = o.cand
    c.new_bytes = None
    c.comparison = None
    c.preview_svg = None
    c.hold = None
    c.late_installed = False
    if c.ready:
        # 已留存过的候选被重新提交：旧的留存记录不能再被采用（候选字节要变了），留存时多出来的预览文件也要清掉，
        # 否则「候选树只多目标一个文件」的检查会把它当成别的文件被改动
        for name in (ai_convert.META_NAME, ai_convert.PREVIEW_NAME):
            try:
                (c.dir / name).unlink(missing_ok=True)
            except OSError:
                pass
    c.ready = False
    c.extras.pop("validation", None)
    o.images = []
    with _LOCK:
        _PREVIEWED.pop(c.sid, None)


def _check_view(check, target: str) -> dict:
    row = {"id": check.id, "reason": check.reason_code or check.verdict}
    text = ai_convert.convert_fix_text(
        (check.id, check.reason_code), {**check.observed, "target": target}
    )
    if text:
        row["fix"] = text
    elif check.observed:
        # 没有现成修正指令的（缺包、依赖决定……）：只带闭集事实（码 / 文件名 / 行号），不带用户数据
        row["observed"] = {
            k: v
            for k, v in check.observed.items()
            if k in ("code", "files", "lineno", "detail", "packages", "installer_code", "stems")
        }
    return row


def _submit(o: _Open, content: str) -> dict:
    c = o.cand
    with o.lock:
        if o.submissions >= MAX_SUBMISSIONS:
            _discard_open(o)
            raise ConvertHostError(CODE_EXHAUSTED, 409)
        o.submissions += 1
        _reset_attempt(o)
        _wrap_runner(o)
        grant = convertwrite.open_grant(c.sid, c.target, c.extras)
        try:
            wrote = convertwrite.write(c.sid, grant.token, content)
        finally:
            convertwrite.close(c.sid)
        if not wrote.get("ok"):
            return _needs_fix(
                o,
                [
                    {
                        "id": "candidate.target",
                        "reason": str(wrote.get("code") or "write_failed"),
                        "fix": "content 必须是整份非空的 UTF-8 脚本文本（不超过 2 MiB）。",
                    }
                ],
            )
        checks = ai_convert.ADAPTER._precommit(_HostRun(o.submissions), c)  # noqa: SLF001
        bad = [k for k in checks if k.verdict not in (ai_tasks.VERIFIED, ai_tasks.NOT_APPLICABLE)]
        if bad:
            return _needs_fix(
                o, [_check_view(k, c.target_name) for k in bad], c.extras.get("validation")
            )
        try:
            ai_convert.stage(c)
        except ai_tasks.TaskError as exc:
            raise ConvertHostError("convert_stage_failed", 500) from exc
        return _ready(o)


def _needs_fix(o: _Open, rows: list[dict], validation: dict | None = None) -> dict:
    left = MAX_SUBMISSIONS - o.submissions
    out = {
        "ok": False,
        "code": CODE_NEEDS_FIX,
        "status": STATUS_NEEDS_FIX,
        "convert_id": o.cand.sid,
        "script": o.cand.script_rel,
        "checks": rows,
        "submissions_left": left,
    }
    if isinstance(validation, dict) and validation.get("code") == "missing_dependency":
        # 缺的包交给修复（宿主里不替用户装）：桥据此把 `next` 指向 `tavotto_fix`
        out["missing_dependency"] = True
        if isinstance(validation.get("module"), str):
            out["module"] = validation["module"]
    if left <= 0:
        out["exhausted"] = True
    return out


#: 给宿主的预览图最多几张（图片走内容块、不进结构化结果：ADR 0069 / result-budget 细则）
MAX_PREVIEW_IMAGES = 4


def _preview_images(o: _Open) -> list[dict]:
    """校验运行渲出来的预览（按捕获顺序）：只留 `agent_runner.media` 认的 PNG / JPEG，格式 `{mime_type, data, label}`。"""
    from .agent_runner import media

    return [i.as_dict() for i in media.from_wire(o.images)[:MAX_PREVIEW_IMAGES]]


def _ready(o: _Open) -> dict:
    c = o.cand
    return {
        "ok": True,
        "status": STATUS_READY,
        "convert_id": c.sid,
        "script": c.script_rel,
        "target_name": c.target_name,
        "comparison": c.comparison,
        "has_preview": bool(c.preview_svg),
        "adopt_adds": ai_convert.adopt_names(c.project_root, c.script_rel, c.target_name),
        "submissions_left": MAX_SUBMISSIONS - o.submissions,
        "_images": _preview_images(o),
    }


# --------------------------------------------------------------------------- 状态 / 采用 / 丢弃
def status(*, project_root: str | os.PathLike, convert_id: object) -> dict:
    project = _project_key(project_root)
    o = _find(convert_id, project)
    if o is not None and not o.cand.ready:
        return {
            "ok": True,
            "status": STATUS_AWAITING if o.submissions == 0 else STATUS_NEEDS_FIX,
            "convert_id": o.cand.sid,
            "script": o.cand.script_rel,
            "submissions_left": MAX_SUBMISSIONS - o.submissions,
        }
    got = ai_convert.status(str(convert_id), project)
    out = {"ok": True, "status": _public_state(got["state"]), "convert_id": convert_id, **got}
    if got["state"] == "adopted" and got.get("adopted_script"):
        # 采用后 `script` 是新建的那份（宿主接着用它打开），原脚本另放 `source_script`
        out["source_script"] = got.get("script")
        out["script"] = got["adopted_script"]
    return out


def _public_state(state: object) -> str:
    return {"ready": STATUS_READY, "adopted": STATUS_ADOPTED}.get(str(state), str(state))


def adopt(*, project_root: str | os.PathLike, convert_id: object, explicit_confirm: bool) -> dict:
    """采用：第一次只回预览（`needs_confirmation`、没写任何文件）；用户同意后带 `explicit_confirm=true` 再调才新建进项目。"""
    project = _project_key(project_root)
    got = ai_convert.status(str(convert_id), project)  # 不存在 / 不是本项目 → `convert_not_found`
    if got["state"] == "adopted" and got.get("adopted_script"):
        return {
            "ok": True,
            "status": STATUS_ADOPTED,
            "script": got["adopted_script"],
            "convert_id": convert_id,
        }
    if got["state"] != "ready":
        raise ai_convert.ConvertError("convert_not_ready", 409)
    digest = _candidate_digest(str(convert_id), project)
    sid = str(convert_id)
    with _LOCK:
        proceed = bool(explicit_confirm) and _PREVIEWED.get(sid) == digest
        if proceed:
            _PREVIEWED.pop(sid, None)  # 一次性
        else:
            _PREVIEWED[sid] = digest
    if not proceed:
        return {
            "ok": True,
            "status": STATUS_CONFIRM,
            "executed": False,
            "convert_id": sid,
            "adds": got.get("adopt_adds") or [],
            "comparison": got.get("comparison"),
            **(
                {"note": "没有对应的预览（或候选已变），所以这次没有写入；请按这份预览确认后再调。"}
                if explicit_confirm
                else {}
            ),
        }
    made = ai_convert.adopt(sid, project)
    _drop(sid)
    return {"ok": True, "status": STATUS_ADOPTED, "convert_id": sid, **made}


def _candidate_digest(sid: str, project: str) -> str:
    """预览绑定的那一份候选：meta 里的候选摘要（候选字节变了——重新提交 / 再对一次——预览就作废）。"""
    cdir, meta = ai_convert._load_meta(sid, project)  # noqa: SLF001
    del cdir
    return f"{meta.get('candidate_sha256')}:{meta.get('base_sha256')}"


def _discard_open(o: _Open) -> None:
    _drop(o.cand.sid)
    ai_convert.remove_dir(o.cand.dir)


def discard(*, project_root: str | os.PathLike, convert_id: object) -> dict:
    project = _project_key(project_root)
    o = _find(convert_id, project)
    if o is not None:
        _discard_open(o)
        return {"ok": True, "status": "discarded", "convert_id": convert_id}
    out = ai_convert.discard(str(convert_id), project)
    _drop(str(convert_id))
    return {**out, "status": "discarded", "convert_id": convert_id}


__all__ = [
    "CODE_DISABLED",
    "CODE_EXHAUSTED",
    "CODE_NEEDS_FIX",
    "ConvertHostError",
    "MAX_SUBMISSIONS",
    "STATUS_ADOPTED",
    "STATUS_AWAITING",
    "STATUS_CONFIRM",
    "STATUS_NEEDS_FIX",
    "STATUS_READY",
    "adopt",
    "available",
    "discard",
    "reset_for_tests",
    "shutdown",
    "start",
    "status",
]
