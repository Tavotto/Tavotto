"""「让 AI 整理数据」→ 出备选 → 出图提交（ADR 0215 接线第 2 期，只有后端）。纯标准库，Flask 父进程 import。

两件事，都不另起一套落盘：

* **出备选读候选表**（`resolve`）：按会话取出整理好的表（`ready` 才有）与模型建议的画法，交给 `ai_data_propose.propose(prepared=…)`——
  候选目录里放的是 `out.csv` 的字节副本，缩略图在副本上渲染，项目里一个字节不写；
* **采用与出图提交合成一步**（`prepare`）：提交那一刻重新核对候选（`prepare_candidate_changed`）与原始数据（`data_changed`）、重新选空闲的名字
  （赛跑失败后再试不会撞同一个名字）、按**最终要写进磁盘的那份字节**（带来源 `#` 行）重读一遍表、再出画图脚本与期望指纹，
  并把准备脚本与整理好的表交给 `ai_data_task.TemplateExecutorV2` 与画图脚本**一起新建**（同一把项目锁、同一条 `scriptlock.create_script`，
  任一步失败全部撤回）。这里只做「准备」那一半，纯读（唯一的写是候选会话目录里一个临时读表文件，读完即删）。

数据指纹核对（`data_check`）的对象是落盘后的那张表；画图脚本的来源注释仍是 `SOURCE_GENERATOR`，`data` 指向 `tavotto_figures/` 里的那张表
（`parse_source_comment` / `annotate_generated_from` 对数据所在目录没有假设）；原始文件与准备脚本的追溯在那张表开头的 `#` 行里（`provenance_lines`）。
"""

from __future__ import annotations

import hashlib
import os
import posixpath
import shutil
import stat
from dataclasses import replace
from pathlib import Path

from . import (
    ai_data_figure as adf,
    ai_data_prepare as dp,
    ai_data_prepare_session as ps,
    ai_data_propose as P,
    ai_data_recipe as recipe_mod,
    ai_data_task as task,
    ai_data_template as tpl,
    datalink,
    projectenv,
)
from .agent_runner.prepare_tools import READ_LIMIT_BYTES
from .ai_tasks import TaskError

#: 响应里这组备选的核对档位（ADR 0215 第一节）：B = 画图这一段同 A（对象是整理好的表），准备这一段只有来源证明
TIER = P.PREPARED_TIER


def facts_of(meta: dict) -> dict:
    """来源证明的事实（取自 `meta.json`，即第 1 期 `result` 已有的字段）：不含文件名 / 列名 / 脚本内容。"""
    report = meta["report"]
    return {
        "source_bytes": int(meta["source"]["size"]),
        "source_sha256": meta["source"]["sha256"],
        "script_sha256": meta["script_sha256"],
        "out_sha256": meta["out"]["sha256"],
        "rows_read": int(report["rows_in"]),
        "rows_written": int(report["rows_out"]),
        "rows_dropped": sum(int(d["count"]) for d in report["dropped"]),
        "accounting": meta["accounting"],
        "determinism": meta["determinism"],
    }


def resolve(sid: object, scope: str, root: Path) -> P.PreparedSource:
    """会话 → 出备选的输入。不在 / 别的项目 `prepare_not_found`（404）；不是 `ready`（在跑 / 已采用 / 失败…）`prepare_not_ready`（409）；
    候选或原始数据此刻已变 `prepare_candidate_changed` / `data_changed`（409）。"""
    info = ps.SESSIONS.ready_expected(sid, scope)
    if info is None:
        rec = ps.SESSIONS.adopted_record(
            sid, scope
        )  # 不在 / 别的项目已在这里抛 `prepare_not_found`
        if rec is None:
            raise ps.SessionError("prepare_not_ready", 409)
        return _resolve_adopted(rec, root, sid, ps.SESSIONS.rounds(sid, scope))
    cand_sid, proot, expected = info
    if Path(root).resolve() != Path(proot).resolve():
        raise ps.SessionError("prepare_not_found", 404)
    table = dp.candidate_table(cand_sid)
    if table is None:
        raise ps.SessionError("prepare_not_ready", 409)
    # 提早核：候选字节没变、原始数据没变（赢得早失败，不是等到提交）。期望值是会话内存里核过的那一份，不是磁盘上的 meta.json
    plan = dp.plan_adopt(cand_sid, root, expected=expected)
    label = plan.meta["source"]["label"]
    return P.PreparedSource(
        session=str(sid),
        cand_sid=cand_sid,
        table_path=table,
        roles=ps.SESSIONS.roles(sid, scope),
        folder_rel=posixpath.dirname(label),
        source_rel=label,
        facts=facts_of(plan.meta),
        rounds=ps.SESSIONS.rounds(sid, scope),
    )


def _identity(st) -> tuple:
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)


def _read_regular_nofollow(
    path: str, size: int | None = None, max_bytes: int | None = None
) -> bytes:
    """读一个**普通文件本身**（不跟随链接）：`lstat` 核不是链接 → `O_NOFOLLOW` 打开（Windows 没有这个标志，靠身份比对）→ 对 **fd** `fstat` 核普通文件 /
    字节数 / 与 `lstat` 同一个身份 → 从这个 fd 读 → 读完再 `lstat` 一次身份没变。任何一步不符抛 `OSError`（调用方转 `data_changed`）。
    写法照 `prepare_tools._read_raw`（开前后核身份）。"""
    before = os.lstat(path)
    if not stat.S_ISREG(before.st_mode) or (size is not None and before.st_size != size):
        raise OSError("not a regular file")
    if max_bytes is not None and before.st_size > max_bytes:  # 只读文本给界面看：超过上限不读
        raise OSError("too large")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(path, flags), "rb") as fh:
        opened = os.fstat(fh.fileno())
        if not stat.S_ISREG(opened.st_mode) or _identity(opened) != _identity(before):
            raise OSError("file changed while opening")
        data = fh.read()
    if _identity(os.lstat(path)) != _identity(before):
        raise OSError("file changed while reading")
    return data


def read_regular_nofollow(
    path: str, size: int | None = None, max_bytes: int | None = None
) -> bytes:
    """`_read_regular_nofollow` 的公开入口（反馈包的数据文件附件由 `app` 注入给 `datafigattach`，ADR 0231 二期）。"""
    return _read_regular_nofollow(path, size, max_bytes)


def attach_prepare_source(sid: str, scope: str, root: Path):
    """反馈包的「与 AI 的对话和整理脚本」：整理会话还在内存里（本项目、对话记录取得到）才有；返回 `(有没有, 取对话与脚本的函数)`。
    脚本取不到（被改 / 换成链接 / 状态不对）就只带对话记录。"""
    try:
        ps.SESSIONS.transcript(sid, scope)
    except Exception:  # noqa: BLE001 — 不在 / 别的项目 / 已过期：选项不出现
        return False, None

    def load() -> dict | None:
        try:
            talk = ps.SESSIONS.transcript(sid, scope)
        except Exception:  # noqa: BLE001
            return None
        try:
            script = read_script(sid, scope, root)
        except Exception:  # noqa: BLE001
            script = None
        return {"transcript": talk, "script": script}

    return True, load


def attach_failed_prepare_source(sid: str, scope: str, root: Path):
    """整理**失败 / 被取消**的会话（还在内存里、属于本项目、状态必须是 failed / cancelled）的「与 AI 的对话和整理脚本」：
    返回 `(有没有, 取对话与脚本的函数)`；成功态（ready / adopted / 在等回复 / 在跑）与任何查不到都是 `(False, None)`，不区分原因、不抛。"""
    try:
        if ps.SESSIONS.state_of(sid, scope) not in (ps.STATE_FAILED, ps.STATE_CANCELLED):
            return False, None
    except Exception:  # noqa: BLE001
        return False, None
    return attach_prepare_source(sid, scope, root)


def _verified_adopted_table(
    root: Path, rec: dict, max_bytes: int | None = None
) -> tuple[Path, bytes]:
    """已采用的表（项目里那一张）：只认会话记下的那条项目相对路径；读之前核它仍是普通文件、不是链接（含上级目录不是链接）、字节与采用时一致。
    不一致 `data_changed`（409）。返回 `(真实路径, 字节)`。"""
    root_real = os.path.realpath(root)
    joined = os.path.normpath(os.path.join(root_real, *str(rec["table"]).split("/")))
    real = projectenv.contained_path(root, rec["table"])
    try:
        if real is None or os.path.normpath(real) != joined:  # 路径上有链接（含上级目录）
            raise dp.PrepareError("data_changed", 409)
        data = _read_regular_nofollow(joined, rec.get("size"), max_bytes)
    except OSError:
        raise dp.PrepareError("data_changed", 409) from None
    if hashlib.sha256(data).hexdigest() != rec["sha256"]:
        raise dp.PrepareError("data_changed", 409)
    return Path(joined), data


def _resolve_adopted(rec: dict, root: Path, sid: object, rounds: int = 0) -> P.PreparedSource:
    path, _data = _verified_adopted_table(root, rec)  # 之后 propose 只用这份字节（不再按路径读）
    label = rec["source_rel"]
    return P.PreparedSource(
        session=str(sid),
        cand_sid="",
        table_path=path,
        roles=dict(rec.get("roles") or {}),
        folder_rel=posixpath.dirname(label),
        source_rel=label,
        facts=facts_of(rec["meta"]),
        adopted_table=rec["table"],
        adopted_sha256=rec["sha256"],
        table_bytes=_data,
        rounds=rounds,
    )


#: 给界面「采用前先看脚本」的大小上限：沿用模型写脚本时 `create_file` 的内容上限（`READ_LIMIT_BYTES`）
SCRIPT_MAX_BYTES = READ_LIMIT_BYTES


def _dir_id(st) -> tuple:
    return (st.st_dev, st.st_ino)


def _link_like(st) -> bool:
    """符号链接，或 Windows 的符号链接 / 目录联接（重解析点）。"""
    tag = getattr(st, "st_reparse_tag", 0)
    return stat.S_ISLNK(st.st_mode) or tag in (
        getattr(stat, "IO_REPARSE_TAG_SYMLINK", -1),
        getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", -1),
    )


def _read_in_dir_nofollow(cdir: str | os.PathLike, name: str, max_bytes: int) -> bytes:
    """读候选目录里的 `name`，把「目录不是链接」与**实际读取**绑在一起。任何不符抛 `OSError`（调用方转稳定码）。
    有 `dir_fd` 的平台（按 `os.supports_dir_fd` 判，不按平台名）：`lstat(cdir)` 核是目录且不是链接 → `O_DIRECTORY | O_NOFOLLOW` 打开目录得 fd → 对目录 fd `fstat` 核同一身份 →
    之后只经这个目录 fd（`dir_fd=`、`O_NOFOLLOW`）核文件、打开、读取，读完对文件再核一次身份；检查之后目录被换成链接也读不到链接那一头。
    没有 `dir_fd`（Windows）：做不到绑定——退路是读前读后各 `lstat` 一次目录（普通目录、非符号链接 / 联接、`(dev, ino)` 不变），文件走 `_read_regular_nofollow`
    （读前读后身份一致）；读取本身仍按路径，所以只能事后发现「读的那一刻目录是链接」，比 POSIX 弱。"""
    cdir = os.fspath(cdir)
    before = os.lstat(cdir)
    if not stat.S_ISDIR(before.st_mode) or _link_like(before):
        raise OSError("candidate dir is not a plain directory")
    if (
        os.open in os.supports_dir_fd
        and os.stat in os.supports_dir_fd
        and hasattr(os, "O_DIRECTORY")
        and hasattr(os, "O_NOFOLLOW")
    ):
        dfd = os.open(cdir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            ds = os.fstat(dfd)
            if not stat.S_ISDIR(ds.st_mode) or _dir_id(ds) != _dir_id(before):
                raise OSError("candidate dir changed")
            fb = os.stat(name, dir_fd=dfd, follow_symlinks=False)
            if not stat.S_ISREG(fb.st_mode) or fb.st_size > max_bytes:
                raise OSError("not a regular file / too large")
            with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=dfd), "rb") as fh:
                opened = os.fstat(fh.fileno())
                if not stat.S_ISREG(opened.st_mode) or _identity(opened) != _identity(fb):
                    raise OSError("file changed while opening")
                data = fh.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise OSError("too large")
            if _identity(os.stat(name, dir_fd=dfd, follow_symlinks=False)) != _identity(fb):
                raise OSError("file changed while reading")
            return data
        finally:
            os.close(dfd)
    data = _read_regular_nofollow(os.path.join(cdir, name), None, max_bytes)
    after = os.lstat(cdir)
    if not stat.S_ISDIR(after.st_mode) or _link_like(after) or _dir_id(after) != _dir_id(before):
        raise OSError("candidate dir changed while reading")
    return data


def read_script(sid: object, scope: str, root: Path) -> dict:
    """**只读**：回这次会话准备脚本的原文，给界面「采用前先看一眼」。`{script, sha256, bytes}`；不执行、不落盘、不记日志 / 遥测 / 历史。
    `ready`：读候选目录里那份（普通文件、不跟随链接、字节与会话核过的 `script_sha256` 一致，否则 `prepare_candidate_changed`）；
    `adopted`：读项目里落盘的那份，走与已采用的表同一套读法（`_verified_adopted_table`，只认会话记的路径、核链接 / 身份 / sha256，否则 `data_changed`）。
    别的状态 `prepare_not_ready`；不在 / 别的项目 `prepare_not_found`。非 UTF-8 / 超 `SCRIPT_MAX_BYTES` 按同一组码拒绝。"""
    info = ps.SESSIONS.ready_script(sid, scope)
    if info is None:
        rec = ps.SESSIONS.adopted_record(
            sid, scope
        )  # 不在 / 别的项目已在这里抛 `prepare_not_found`
        if rec is None:
            raise ps.SessionError("prepare_not_ready", 409)
        try:
            sha = rec["meta"]["script_sha256"]
            _path, raw = _verified_adopted_table(
                root, {"table": rec["script"], "sha256": sha}, SCRIPT_MAX_BYTES
            )
        except (KeyError, TypeError):
            raise dp.PrepareError("data_changed", 409) from None
        bad = "data_changed"
    else:
        cand_sid, proot, sha = info  # `sha` 取自会话内存里已核的候选，不是磁盘上的 meta.json
        if Path(root).resolve() != Path(proot).resolve():
            raise ps.SessionError("prepare_not_found", 404)
        cdir = dp.candidate_script_dir(cand_sid, root, sha)
        bad = "prepare_candidate_changed"
        try:
            raw = _read_in_dir_nofollow(cdir, dp.SCRIPT_NAME, SCRIPT_MAX_BYTES)
        except OSError:
            raise dp.PrepareError(bad, 409) from None
    digest = hashlib.sha256(raw).hexdigest()
    if digest != sha:
        raise dp.PrepareError(bad, 409)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise dp.PrepareError(bad, 409) from None
    return {"script": text, "sha256": digest, "bytes": len(raw)}


def _same_table(a: adf.DataSummary, b: adf.DataSummary) -> bool:
    if list(a.columns) != list(b.columns):
        return False
    if (a.large is None) != (b.large is None):
        return False
    if a.large is not None:
        return a.row_count == b.row_count
    return a.rows == b.rows


def prepare(root: Path, sel: task.Selection) -> task.PreparedV2:
    """`ai_data_task.prepare_v2` 的整理好的表版本：纯读（见模块说明）。失败抛 `PrepareError`（稳定码）/ `TaskError`，什么都没写。
    会话还没采用：核候选与原始数据、选名字、把准备脚本与表交给执行器一起新建；已采用（`ref.adopted_table`）：表就是项目里那一张，只新建画图脚本。"""
    ref = sel.prepared
    assert ref is not None
    if datalink.is_mounted(ref.source_rel):
        # 原始数据在关联的外部数据文件夹里（只读）：整理好的表与脚本都在项目自己的 `tavotto_figures/`，所以从这里起落点就是项目根
        sel = replace(sel, folder_rel="")
    if ref.adopted_table is not None:
        _path, table_bytes = _verified_adopted_table(
            root, {"table": ref.adopted_table, "sha256": ref.adopted_sha256}
        )
        folder = sel.folder_rel
        table_rel = posixpath.relpath(ref.adopted_table, folder or ".")
        if not table_rel.startswith(f"{dp.FIGURES_DIR}/"):
            raise dp.PrepareError("data_changed", 409)
        return _build(root, sel, table_rel, table_bytes, Path(_path).name, None)
    # 期望值 = 出备选时按会话内存核过、留在候选会话（内存）里的事实；磁盘 meta.json 与它不一致即拒绝（issue #2452）
    plan = dp.plan_adopt(
        ref.cand_sid,
        root,
        expected={"script_sha256": ref.facts["script_sha256"], "out_sha256": ref.out_sha256},
    )
    if facts_of(plan.meta) != ref.facts:
        raise dp.PrepareError("prepare_candidate_changed", 409)
    table_rel = f"{dp.FIGURES_DIR}/{plan.table_name}"
    return _build(root, sel, table_rel, plan.table_bytes, plan.table_name, plan)


def _build(
    root: Path,
    sel: task.Selection,
    table_rel: str,
    table_bytes: bytes,
    table_name: str,
    plan: dp.AdoptPlan | None,
) -> task.PreparedV2:
    ref = sel.prepared
    # 按最终要写 / 已经在项目里的那份字节读一遍：脚本的读表参数、来源注释里的 sha256、期望指纹都从它来
    probe_dir = ref.work_dir / "final_probe"
    probe_dir.mkdir(parents=True, exist_ok=True)
    probe = probe_dir / table_name
    try:
        probe.write_bytes(table_bytes)
        values = adf.inspect_data_source(probe, None, v2=True, allow_large=True)
        if plan is not None:
            base = adf.inspect_data_source(plan.cdir / dp.OUT_NAME, None, v2=True, allow_large=True)
    except adf.DataSourceError:
        raise dp.PrepareError("prepare_candidate_changed", 409) from None
    finally:
        if probe_dir.exists():
            shutil.rmtree(probe_dir)
    if plan is not None and not _same_table(
        values, base
    ):  # 加了 `#` 行之后读出来的不是同一张表：不落盘
        raise TaskError("recipe_invalid", "prepared_table_differs")
    module_name, module_bytes = tpl.runtime_module()
    recipe = replace(sel.recipe, table=table_rel)
    entry = adf.TableEntry(table_rel, None, False, values)
    profile = adf.FolderProfile((entry,), (), False, None)
    problems = recipe_mod.validate_recipe(profile, recipe, confirmed=sel.confirmed, values=values)
    if problems:
        raise TaskError("recipe_invalid", problems[0].code)
    pl = task.place_v2(root, sel.folder_rel, table_rel, module_name, data_exists=plan is None)
    if (
        plan is not None
        and plan.runtime is not None
        and (
            os.path.realpath(plan.figures_dir) != os.path.realpath(pl.figures_dir)
            or plan.runtime[0] != module_name
        )
    ):
        # 整理脚本 import 的读表模块由出图提交那份公共模块一并落下（同一目录、同一版本）；对不上就不落盘（ADR 0249 第 2 期）
        raise dp.PrepareError("prepare_candidate_changed", 409)
    rendered = tpl.render_recipe_script(
        entry,
        recipe,
        data_rel=P.script_data_rel(table_rel),
        stem=pl.stem,
        style=sel.style,
        fits=tpl.fit_report(values, recipe),
    )
    try:
        expected = tpl.expected_fingerprints(values, recipe)
    except tpl.LargeRuleError as exc:
        raise TaskError("recipe_invalid", exc.code) from None
    root_real = Path(os.path.realpath(root))

    def rel(p: Path) -> str:
        return p.relative_to(root_real).as_posix()

    if plan is not None:
        src_real = datalink.resolve(root, ref.source_rel)
        if src_real is None:
            raise dp.PrepareError("data_changed", 409)
        link_base = datalink.linked_root(root) if datalink.is_mounted(ref.source_rel) else None
        src_ref = {
            "kind": "data_file",
            "path_rel": (
                f"{datalink.MOUNT}/{Path(src_real).relative_to(link_base).as_posix()}"
                if link_base is not None
                else rel(Path(src_real))
            ),
            "sha256": plan.meta["source"]["sha256"],
            "size": int(plan.meta["source"]["size"]),
        }
        src_path = Path(src_real)
        extra = [(plan.script_path, plan.script_bytes), (plan.table_path, plan.table_bytes)]
        info = {
            "tier": TIER,
            "prepare_script": rel(plan.script_path),
            "table": rel(plan.table_path),
            **facts_of(plan.meta),
        }
        record = {
            "table": rel(plan.table_path),
            "sha256": hashlib.sha256(plan.table_bytes).hexdigest(),
            "size": len(plan.table_bytes),
            "script": rel(plan.script_path),
            "source_rel": ref.source_rel,
            "meta": plan.meta,
        }
    else:  # 表已在项目里：数据文件引用就是它（采用时的 sha256），不新建别的
        src_path = pl.data_path
        src_ref = {
            "kind": "data_file",
            "path_rel": rel(src_path),
            "sha256": ref.adopted_sha256,
            "size": len(table_bytes),
        }
        extra, record = [], None
        info = {"tier": TIER, "table": rel(src_path), "reused_table": True, **ref.facts}
        adopted = {"table": ref.adopted_table, "sha256": ref.adopted_sha256}

        def recheck() -> (
            None
        ):  # 提交那一刻（项目锁内）再做一遍同样的核验：核验之后被换成同字节链接 / 改了 → 不落盘
            _verified_adopted_table(root, adopted)

    sel2 = replace(sel, recipe=recipe, table=table_rel, data_sha256=values.sha256)
    return task.PreparedV2(
        selection=sel2,
        values=values,
        entry=entry,
        placement=pl,
        script=rendered.script,
        module=module_bytes,
        expected=expected,
        coverage=tpl.fingerprint_coverage(recipe, expected=expected),
        not_plotted=task.unplotted_rows(values, recipe),
        cell_stats=P.cell_stats(values, recipe),
        source_refs=[src_ref],
        source_paths=[src_path],
        extra_files=extra,
        prepared_info=info,
        adopt_record=record,
        recheck=recheck if plan is None else None,
    )


task.register_prepared_preparer(prepare)
