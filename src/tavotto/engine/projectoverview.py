"""宿主插件的项目概览（ADR 0248 第 9 期，工具 `tavotto_project`：`mode = overview`）。

一次回答「项目里有什么」：图（名字、来源脚本、能不能进图内编辑及原因）、排版（画布、每张画布上放了哪些图）、
各画布是否设了目标期刊。

**严格只读**：只读注册表 JSON、排版文件、脚本的 AST、目录项与 `stat()`；不执行用户脚本、不起 worker、不写任何
文件、不联网，也不读数据文件内容。

**判据不另写**：可编辑状态是桌面项目页那一份就绪度报告（`readiness.compute`，ADR 0027）；一张图的几份文件怎么
归成一张（`figuregroup.annotate`）与素材栏同一出处；排版读取经 `layoutannotate`（`layoutdir` 定位、符号链接拒读）。
扫描没做全时状态回 `unknown`，不猜。

**有界**：先带预算走一遍目录（`scanbudget`），超过上限就不做逐脚本静态分析，只列走到的图并说明；回包里的图按
`offset` / `limit` 分页，排版、画布、每张画布上的图都有条数上限，超出记在 `truncated` / `*_total`。

图名、画布名、脚本名等都是项目里的内容，一律当数据回，不当指令。
"""

from __future__ import annotations

import os
import types
from pathlib import Path, PurePosixPath

from . import (
    discover,
    figuregroup,
    foreignoutputs,
    foreignsource,
    layoutannotate as la,
    project_refresh,
    readiness,
    registry as registry_mod,
    scanbudget,
)

MODES = ("overview",)
__all__ = ["ERROR_CODES", "MODES", "ProjectOverviewError", "overview"]
ERROR_CODES = ("bad_arguments",)

#: 静态分析前那一遍有界遍历的上限（超过就只列、不判可编辑状态）
SCAN_MAX_ASSETS = 5000
SCAN_MAX_SCRIPTS = 2000
FIGURES_DEFAULT = 100
FIGURES_MAX = 200
LAYOUTS_MAX = 30
CANVASES_MAX = 20
CANVAS_FIGURES_MAX = 40
#: 所有画布合计列多少张图（超出的画布只给张数）：排版一多，逐张列会把回包撑到几百 KB
LAYOUT_FIGURES_MAX = 400
UNRENDERED_MAX = 50
FORMATS_MAX = 6
CANDIDATES_MAX = 5
NAME_CHARS = 80
#: 扫描没做全时图的状态（就绪度闭集之外）
UNKNOWN = "unknown"


class ProjectOverviewError(Exception):
    """`code` 稳定；`detail` 进回包（不含绝对路径）。"""

    def __init__(self, code: str, **detail: object) -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


def _text(value: object) -> str:
    return str(value or "")[:NAME_CHARS]


def _load_registry(root: Path) -> tuple[registry_mod.Registry, str]:
    reg = registry_mod.Registry()
    try:
        reg.load(root)
    except FileNotFoundError:
        return reg, "missing"
    except (OSError, ValueError, RuntimeError):
        return registry_mod.Registry(), "invalid"
    return reg, "ok"


def _walk(root: Path, reg) -> tuple[list[tuple[str, str]], list[str]]:
    """有界遍历：`[(项目相对路径, kind)]` 与「没看全」的原因码（空 = 看全了）。带预算的遍历不跟进符号链接 / junction，指向项目外的不会被列出。"""
    budget = scanbudget.Budget(
        limits=scanbudget.Limits(max_assets=SCAN_MAX_ASSETS, max_scripts=SCAN_MAX_SCRIPTS)
    )
    assets = [
        (p.relative_to(root).as_posix(), kind)
        for p, kind in project_refresh.iter_assets(root, budget=budget, reg=reg)
    ]
    discover.iter_all_scripts(root, budget=budget)
    blocking = {
        scanbudget.ISSUE_ASSETS,
        scanbudget.ISSUE_SCRIPTS,
        scanbudget.ISSUE_ENTRIES,
        scanbudget.ISSUE_TIME,
    }
    codes = sorted({row["code"] for row in budget.issues() if row["code"] in blocking})
    return assets, codes


def _figures(root: Path, reg, assets: list[tuple[str, str]], capability: dict) -> list[dict]:
    """素材文件 → 「图」（与素材栏同一套归组与主文件选择）。"""
    cache = foreignsource.DirCache(root)

    def sibling(rel: str) -> str | None:
        found = foreignsource.sibling_of(root, cache, rel)
        return found["script"] if found else None

    try:
        foreign = foreignoutputs.output_map(root)
    except OSError:
        foreign = {}
    entries = [{"id": rel, "kind": kind} for rel, kind in assets]
    figuregroup.annotate(entries, reg, foreign, sibling)
    out = []
    for entry in entries:
        if not entry["primary"]:
            continue
        rel = entry["id"]
        cap = capability.get(rel)
        row: dict = {
            "name": _text(reg.display_name(reg.artifact_stem(rel))),
            "file": rel,
            "status": cap["status"] if cap else UNKNOWN,
            "reason": cap["reason_code"] if cap else "not_analyzed",
        }
        if len(entry["formats"]) > 1:
            row["formats"] = entry["formats"][:FORMATS_MAX]
        script = (cap or {}).get("script") or entry.get("source_script")
        if script:
            row["script"] = script
        if cap and cap["candidates"]:
            row["candidate_scripts"] = cap["candidates"][:CANDIDATES_MAX]
        other = (cap or {}).get("foreign_source")
        if other:
            row["script"] = other["script"]
            row["script_language"] = other["language"]
        out.append(row)
    return sorted(out, key=lambda r: r["file"])


def _unrendered(reg, assets: list[tuple[str, str]]) -> list[dict]:
    """注册表登记了、项目里还没有成图文件的脚本与图名。"""
    have = {reg.artifact_stem(rel) for rel, _ in assets}
    out = []
    for script, cfg in sorted(reg.entries().items()):
        missing = [s for s in cfg.get("stems") or [] if s not in have]
        if missing:
            out.append({"script": script, "figures": [_text(s) for s in missing[:CANDIDATES_MAX]]})
    return out


def _relative(file_id: object) -> tuple[str | None, bool]:
    """画布对象记的 `fileId` → `(项目相对路径, 是否项目外)`；绝对路径 / 越级的只回文件名。"""
    if not isinstance(file_id, str) or not file_id:
        return None, False
    rel = file_id.replace("\\", "/")
    path = PurePosixPath(rel)
    if path.is_absolute() or ".." in path.parts or (len(rel) > 1 and rel[1] == ":"):
        return path.name, True
    return rel, False


def _canvas(canvas: dict, room: int) -> dict:
    objects = [o for o in canvas.get("objects") or [] if isinstance(o, dict)]
    panels = [o for o in objects if o.get("type") == "panel"]
    figures = []
    for panel in panels[: min(CANVAS_FIGURES_MAX, room)]:
        rel, outside = _relative(panel.get("fileId"))
        row: dict = {"file": rel}
        if outside:
            row["outside_project"] = True
        if panel.get("hidden"):
            row["hidden"] = True
        figures.append(row)
    profile = canvas.get("profile")
    ref = profile.get("journalRef") if isinstance(profile, dict) else None
    return {
        "id": _text(canvas.get("id")),
        "name": _text(canvas.get("name")),
        "journal": _text(ref.get("label")) or None if isinstance(ref, dict) else None,
        "figures": figures,
        "figures_total": len(panels),
        "texts_total": sum(1 for o in objects if o.get("type") == "text"),
    }


def _layouts(root: Path) -> tuple[list[dict], int]:
    """项目 `tavottofile/` 里的排版，新改的在前。"""
    try:
        names = la.list_layouts(root)
    except OSError:
        return [], 0

    def modified(name: str) -> float:
        try:
            source = la._current_file(la.layout_target(root, name))  # noqa: SLF001 — 与排版读写同一份定位
            return os.stat(source).st_mtime if source else 0.0
        except (OSError, la.LayoutError):
            return 0.0

    ordered = sorted(names, key=lambda n: (-modified(n), n))
    out = []
    room = LAYOUT_FIGURES_MAX
    for name in ordered[:LAYOUTS_MAX]:
        try:
            doc = la.open_layout(root, name).doc
        except la.LayoutError as exc:
            out.append({"name": _text(name), "unreadable": exc.code})
            continue
        canvases = [c for c in doc["canvases"] if isinstance(c, dict)]
        listed = []
        for c in canvases[:CANVASES_MAX]:
            listed.append(_canvas(c, room))
            room -= len(listed[-1]["figures"])
        out.append(
            {
                "name": name,
                "canvases": listed,
                "canvases_total": len(canvases),
            }
        )
    return out, len(names)


def overview(project: str | Path, *, offset: object = None, limit: object = None) -> dict:
    """项目概览。`offset` / `limit` 只分页图清单。"""
    for name, value, low in (("offset", offset, 0), ("limit", limit, 1)):
        if value is not None and (type(value) is not int or value < low):
            raise ProjectOverviewError("bad_arguments", argument=name)
    start = offset or 0
    size = min(limit or FIGURES_DEFAULT, FIGURES_MAX)
    root = Path(project).resolve()
    reg, registry_state = _load_registry(root)
    assets, incomplete = _walk(root, reg)
    capability: dict = {}
    if not incomplete:
        ctx = types.SimpleNamespace(path=root, id="overview", registry=reg)
        report = readiness.compute(ctx)
        # 就绪度的 id 在 Windows 上是反斜杠；这里统一成 `/`
        capability = {p["id"].replace("\\", "/"): p for p in report["panels"]}
    figures = _figures(root, reg, assets, capability)
    counts: dict[str, int] = {}
    for row in figures:
        counts[row["status"]] = counts.get(row["status"], 0) + 1
    page = figures[start : start + size]
    unrendered = [] if incomplete else _unrendered(reg, assets)
    layouts, layouts_total = _layouts(root)
    out: dict = {
        "registry": registry_state,
        "figures_total": len(figures),
        "figures_offset": start,
        "figures": page,
        "status_counts": counts,
        "scripts_without_output": unrendered[:UNRENDERED_MAX],
        "scripts_without_output_total": len(unrendered),
        "layouts": layouts,
        "layouts_total": layouts_total,
        "journal_set": any(c.get("journal") for lay in layouts for c in lay.get("canvases", [])),
    }
    if start + len(page) < len(figures):
        out["next_offset"] = start + len(page)
    if incomplete:
        out["scan_incomplete"] = incomplete
    return out
