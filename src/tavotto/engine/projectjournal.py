"""宿主插件的「项目目标期刊」（ADR 0248 第 6 期，工具 `tavotto_project_journal`：`mode = status | set`）。

**同一份绑定、同一条写入**：`set` 写进排版画布的 `profile`（中性底 `journal-base-v1` + 该刊覆盖 + `journalRef` + 出处 + 快照 +
`journalPrev`），页宽跟到该刊离当前页宽最近的一栏——与桌面「选期刊」一次提交写下的内容相同（`lib/journalPick.pickJournal` ↔
`pick_journal`，`store/actions.selectJournal` / `commitJournalPick` ↔ `apply_pick`，严格同源对：
`tests/golden/project_journal_pick_vectors.json` 两侧各自对拍）。落盘与撤销走 `layoutannotate.write_canvas` / `undo`。

**不叠 v2 事实**：桌面取不到 / 来不及取 v2 时就只绑 v1，打开项目时再自动叠上（`useJournalV2Sync`）；这里同样只绑 v1，叠加留给桌面。

纯标准库 + 引擎；不碰 Flask、不起 worker、不联网（期刊目录由调用方解析好传进来）。
"""

from __future__ import annotations

import copy
from pathlib import Path

from . import doclock, journals, layoutannotate as la, profiles

__all__ = ["apply_pick", "pick_journal", "set_journal", "status"]


def _number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _page(canvas: dict) -> dict:
    page = canvas.get("page")
    return page if isinstance(page, dict) else {}


def nearest_column_width(columns: list[dict], current_w: float) -> float | None:
    """离当前页宽最近的一栏（同距取窄的）；一档都没有 = None（页宽不动）。同源：`journalPick.nearestColumnWidth`。"""
    widths = [
        c.get("width_mm")
        for c in columns
        if _number(c.get("width_mm"))
        and profiles.PAGE_MM_MIN <= c["width_mm"] <= profiles.PAGE_MM_MAX
    ]
    return min(widths, key=lambda w: (abs(w - current_w), w)) if widths else None


def journal_prev(canvas: dict) -> dict | None:
    """退路只记「选期刊之前」那一份：从一本期刊换到另一本时沿用最初的。同源：`actions.journalPrevOf`。"""
    before = canvas.get("profile")
    before = before if isinstance(before, dict) else None
    if before and before.get("journalRef"):
        return copy.deepcopy(before.get("journalPrev"))
    keys = ("id", "journal", "snapshot", "snapshotVersion", "follow")
    kept = {k: copy.deepcopy(before[k]) for k in keys if k in before} if before else None
    return {"profile": kept, "pageW": _page(canvas).get("w")}


def pick_journal(journal_id: str, catalog: dict, *, page_w: float, follow: bool, prev) -> dict:
    """选一本期刊 → `{binding, page_w, label}`。同源：`journalPick.pickJournal`（含 `specBinding.bindingFor` 的字段）。"""
    cat = journals.load_catalog(catalog)
    override = journals.journal_override(journal_id, cat)  # 未知 id 在这里抛
    label = next(j["label"] for j in journals.list_journals(cat) if j["journal_id"] == journal_id)
    sources = journals.journal_sources(journal_id, cat)
    base = profiles.load(journals.BASE_PROFILE_ID)
    ref = journals.journal_ref(journal_id, cat)
    binding: dict = {"id": journals.BASE_PROFILE_ID}
    if override:
        binding["journal"] = override
    binding["journalRef"] = {
        "id": journal_id,
        "catalogRev": ref["catalog_rev"],
        "retrieved": ref["retrieved"],
        "label": label,
    }
    # 出版社原条目（`overrides`）只在期刊改写时有，出处卡不展示：不进文档
    binding["journalSources"] = {k: {**v, "overrides": None} for k, v in sources.items()}
    if prev is not None:
        binding["journalPrev"] = copy.deepcopy(prev)
    binding["snapshot"] = copy.deepcopy(base)
    if base.get("version"):
        binding["snapshotVersion"] = base["version"]
    if follow:
        binding["follow"] = True
    columns = profiles.derive_page_columns(profiles.load(journals.BASE_PROFILE_ID, override))
    return {"binding": binding, "page_w": nearest_column_width(columns, page_w), "label": label}


def apply_pick(canvas: dict, journal_id: str, catalog: dict) -> dict:
    """把选期刊写进这张画布（原地改）。同源：`actions.selectJournal` → `commitJournalPick`。"""
    before = canvas.get("profile")
    before = before if isinstance(before, dict) else {}
    old_w = _page(canvas).get("w")
    pick = pick_journal(
        journal_id,
        catalog,
        page_w=old_w,
        follow=before.get("follow") is True,
        prev=journal_prev(canvas),
    )
    binding, width = pick["binding"], pick["page_w"]
    if "journalPrev" in binding:
        # 期刊把页宽设成了多少：「不按期刊」只在页宽仍是它时才退回原页宽
        set_w = width
        if set_w is None:
            kept = (
                (before.get("journalPrev") or {}).get("setW") if before.get("journalRef") else None
            )
            set_w = kept if kept is not None else old_w
        binding["journalPrev"]["setW"] = set_w
    canvas["profile"] = binding
    if width is not None:
        page = canvas.setdefault("page", {})
        page["w"] = min(profiles.PAGE_MM_MAX, max(profiles.PAGE_MM_MIN, width))
    return pick


def _journal_of(canvas: dict) -> dict | None:
    binding = canvas.get("profile")
    ref = binding.get("journalRef") if isinstance(binding, dict) else None
    if not isinstance(ref, dict):
        return None
    return {
        "id": ref.get("id"),
        "label": ref.get("label"),
        "retrieved": ref.get("retrieved"),
        "catalog_rev": ref.get("catalogRev"),
    }


def _column_widths(canvas: dict) -> list[float]:
    """按期刊选的画布：该刊自己写了的栏宽（mm）；没按期刊选 / 期刊没写 = 空。"""
    binding = canvas.get("profile")
    if not _journal_of(canvas):
        return []
    journal = binding.get("journal")
    try:
        columns = profiles.derive_page_columns(journal if isinstance(journal, dict) else {})
    except (profiles.ProfileError, TypeError, AttributeError):
        return []
    return [c["width_mm"] for c in columns if _number(c.get("width_mm"))]


def _outside_page(canvas: dict) -> int:
    """右缘超出页面的可见对象个数（收窄页宽后对象不会自己挪）。"""
    width = _page(canvas).get("w")
    if not _number(width):
        return 0
    return sum(
        1
        for o in canvas.get("objects") or []
        if isinstance(o, dict)
        and not o.get("hidden")
        and _number(o.get("x"))
        and _number(o.get("w"))
        and o["x"] + o["w"] > width + 0.05
    )


def status(project: str | Path, layout: str, *, canvas_id: str | None = None) -> dict:
    """只读：这份排版各画布现在按哪本期刊；`canvas` 是这次说的那一张（缺省 = 当前画布）。"""
    lay = la.open_layout(project, layout)
    canvas = la._canvas(lay.doc, canvas_id)  # noqa: SLF001 — 同一份画布选择
    return {
        "layout": layout,
        "base_revision": lay.revision,
        "canvas": {
            "id": canvas.get("id"),
            "name": canvas.get("name"),
            "page_mm": {k: _page(canvas).get(k) for k in ("w", "h")},
            "journal": _journal_of(canvas),
            "journal_column_widths_mm": _column_widths(canvas),
        },
        "canvases": [
            {"id": c.get("id"), "name": c.get("name"), "journal": _journal_of(c)}
            for c in lay.doc["canvases"]
            if isinstance(c, dict)
        ],
    }


def set_journal(
    project: str | Path,
    layout: str,
    journal_id: str,
    catalog: dict,
    *,
    canvas_id: str | None = None,
    base_revision: str | None = None,
) -> dict:
    """写入目标期刊（一次写入、一个撤销副本）。已经按这本刊 = 不写（不覆盖桌面叠过的 v2 事实与用户改过的页宽）。"""
    lay = la.open_layout(project, layout)
    if base_revision and doclock.revision_conflict(base_revision, lay.revision):
        raise la.LayoutError("layout_changed", revision=lay.revision)
    canvas = la._canvas(lay.doc, canvas_id)  # noqa: SLF001
    current = _journal_of(canvas)
    page_before = {k: _page(canvas).get(k) for k in ("w", "h")}
    out = {"layout": layout, "canvas_id": canvas.get("id"), "page_before_mm": page_before}
    if current and current["id"] == journal_id:
        return {**out, "written": False, "journal": current, "page_after_mm": page_before}
    done: dict = {}

    def mutate(target: dict) -> None:
        apply_pick(target, journal_id, catalog)
        done.update(target)

    after, token = la.write_canvas(project, layout, lay, canvas.get("id"), mutate)
    return {
        **out,
        "written": True,
        "journal": _journal_of(done),
        "previous_journal": current,
        "page_after_mm": {k: _page(done).get(k) for k in ("w", "h")},
        "objects_outside_page": _outside_page(done),
        "revision": after,
        "undo_token": token,
    }
