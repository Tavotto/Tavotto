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

import os
import posixpath
import shutil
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
    projectenv,
)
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
    info = ps.SESSIONS.ready_info(sid, scope)
    if info is None:
        raise ps.SessionError("prepare_not_ready", 409)
    cand_sid, proot = info
    if Path(root).resolve() != Path(proot).resolve():
        raise ps.SessionError("prepare_not_found", 404)
    table = dp.candidate_table(cand_sid)
    if table is None:
        raise ps.SessionError("prepare_not_ready", 409)
    plan = dp.plan_adopt(
        cand_sid, root
    )  # 提早核：候选字节没变、原始数据没变（赢得早失败，不是等到提交）
    label = plan.meta["source"]["label"]
    return P.PreparedSource(
        session=str(sid),
        cand_sid=cand_sid,
        table_path=table,
        roles=ps.SESSIONS.roles(sid, scope),
        folder_rel=posixpath.dirname(label),
        source_rel=label,
        facts=facts_of(plan.meta),
    )


def _same_table(a: adf.DataSummary, b: adf.DataSummary) -> bool:
    if list(a.columns) != list(b.columns):
        return False
    if (a.large is None) != (b.large is None):
        return False
    if a.large is not None:
        return a.row_count == b.row_count
    return a.rows == b.rows


def prepare(root: Path, sel: task.Selection) -> task.PreparedV2:
    """`ai_data_task.prepare_v2` 的整理好的表版本：纯读（见模块说明）。失败抛 `PrepareError`（稳定码）/ `TaskError`，什么都没写。"""
    ref = sel.prepared
    assert ref is not None
    plan = dp.plan_adopt(ref.cand_sid, root)
    if plan.meta["out"]["sha256"] != ref.out_sha256:
        raise dp.PrepareError("prepare_candidate_changed", 409)
    table_rel = f"{dp.FIGURES_DIR}/{plan.table_name}"
    # 按最终要写的字节（带来源 `#` 行）读一遍：脚本的读表参数、来源注释里的 sha256、期望指纹都从这份字节来
    probe_dir = ref.work_dir / "final_probe"
    probe_dir.mkdir(parents=True, exist_ok=True)
    probe = probe_dir / plan.table_name
    try:
        probe.write_bytes(plan.table_bytes)
        values = adf.inspect_data_source(probe, None, v2=True, allow_large=True)
        base = adf.inspect_data_source(plan.cdir / dp.OUT_NAME, None, v2=True, allow_large=True)
    except adf.DataSourceError:
        raise dp.PrepareError("prepare_candidate_changed", 409) from None
    finally:
        if probe_dir.exists():
            shutil.rmtree(probe_dir)
    if not _same_table(values, base):  # 加了 `#` 行之后读出来的不是同一张表：不落盘
        raise TaskError("recipe_invalid", "prepared_table_differs")
    module_name, module_bytes = tpl.runtime_module()
    recipe = replace(sel.recipe, table=table_rel)
    summary = values
    entry = adf.TableEntry(table_rel, None, False, summary)
    profile = adf.FolderProfile((entry,), (), False, None)
    problems = recipe_mod.validate_recipe(profile, recipe, confirmed=sel.confirmed, values=values)
    if problems:
        raise TaskError("recipe_invalid", problems[0].code)
    pl = task.place_v2(root, sel.folder_rel, table_rel, module_name, data_exists=False)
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
    src_real = projectenv.contained_path(root, ref.source_rel)
    if src_real is None:
        raise dp.PrepareError("data_changed", 409)
    root_real = Path(os.path.realpath(root))
    src_ref = {
        "kind": "data_file",
        "path_rel": Path(src_real).relative_to(root_real).as_posix(),
        "sha256": plan.meta["source"]["sha256"],
        "size": int(plan.meta["source"]["size"]),
    }
    sel2 = replace(sel, recipe=recipe, table=table_rel, data_sha256=values.sha256)
    rel = lambda p: p.relative_to(root_real).as_posix()  # noqa: E731
    return task.PreparedV2(
        selection=sel2,
        values=values,
        entry=entry,
        placement=pl,
        script=rendered.script,
        module=module_bytes,
        expected=expected,
        coverage=tpl.fingerprint_coverage(recipe),
        not_plotted=task.unplotted_rows(values, recipe),
        cell_stats=P.cell_stats(values, recipe),
        source_refs=[src_ref],
        source_paths=[Path(src_real)],
        extra_files=[(plan.script_path, plan.script_bytes), (plan.table_path, plan.table_bytes)],
        prepared_info={
            "tier": TIER,
            "prepare_script": rel(plan.script_path),
            "table": rel(plan.table_path),
            **facts_of(plan.meta),
        },
    )
