"""撤销「按期刊调整」时处理它新建的那套样式（ADR 0248 第 6 期）。

单独成模块：`layoutannotate.undo` 要调它，而 `journaladjust` 又依赖 `layoutannotate`——放在任一边都成 import 环。
"""

from __future__ import annotations

import json
from pathlib import Path

from . import config, layoutdir, profilestore

__all__ = ["release_style"]


def _style_in_use(project: Path, style_id: str) -> bool:
    """这套样式还被哪份排版引用着吗：当前项目 + 最近项目的全部排版（含每一页）。读不了的排版按「在用」算。"""
    needle = json.dumps(style_id).encode("utf-8")
    roots = [Path(project), *(Path(e["path"]) for e in config.recent_projects())]
    seen: set = set()
    for root in roots:
        if root in seen:
            continue
        seen.add(root)
        base = config.project_store_dir(root)
        if not base.is_dir() or base.is_symlink():
            continue
        for loc in layoutdir.list_layouts(base):
            if loc.read_path is None:
                continue
            try:
                if needle in loc.read_path.read_bytes():
                    return True
            except OSError:
                return True
    return False


def release_style(project: str | Path, created: dict) -> dict:
    """撤销一次调整之后处理它新建的样式：没人改过、没别处在用 = 删；否则保留并说原因。"""
    record = profilestore.get_profile("style", str(created.get("id")))
    if record is None:
        return {"removed": False, "kept_because": "already_deleted"}
    out = {"id": record["id"], "name": record["display_name"], "removed": False}
    if record["revision"] != created.get("revision"):
        return {**out, "kept_because": "modified"}
    if _style_in_use(Path(project), record["id"]):
        return {**out, "kept_because": "in_use"}
    try:
        profilestore.delete_profile("style", record["id"])
    except (OSError, profilestore.ProfileStoreError):
        return {**out, "kept_because": "delete_failed"}
    return {**out, "removed": True}
