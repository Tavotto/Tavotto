"""评测集的共用件：`propose`（标准答案批 → 对象）、条目写法的小工具。

只用免费的原生条目，不需要高级版组件、不碰授权（预制图元已撤掉，ADR 0220 修订）。本目录的库模块都带 `hx_` 前缀
（和 `scripts/eval/vector_edit/` 里同名的 `harness` / `predicates` / `build_corpus` 不撞）。
"""

from __future__ import annotations

import copy
import hashlib
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

#: 评测页（毫米）。参考图与标准答案都画在这块页上
PAGE = {"w": 150, "h": 100}
USER_TAG = {
    "id": "t_user0001",
    "type": "text",
    "x": 2.0,
    "y": 1.0,
    "w": 10.0,
    "h": 4.0,
    "text": "Fig. 1",
}


def base_canvas(page: dict | None = None, with_tag: bool = True) -> dict:
    return {
        "id": "c_main0001",
        "name": "图版 1",
        "page": dict(page or PAGE),
        "objects": [dict(USER_TAG)] if with_tag else [],
    }


def propose(canvas: dict, items: list, *, ops: list | None = None) -> dict:
    """标准答案批（或模型产出）→ 方案结果：`vectoredit.propose_memory`（含机理图编排、命名分组、可编辑性核对）。"""
    from tavotto.engine import vectoredit as ve

    return ve.propose_memory(
        copy.deepcopy(canvas),
        ops if ops is not None else [{"op": "add", "items": items}],
        context={"locale": "zh"},
    )


def items_sha256(items: list[dict]) -> str:
    import json

    return hashlib.sha256(
        json.dumps(items, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


# ---------------------------------------------------------------- 条目写法


def A(name: str, point: str, off=(0, 0)) -> dict:
    return {"anchor": {"item": {"name": name, "point": point}}, "offset_mm": list(off)}


def frame(title: str, at=(4, 6), size=(142, 88)) -> dict:
    return {
        "kind": "frame",
        "name": "frm",
        "title": title,
        "at_mm": list(at),
        "size_mm": list(size),
    }


def text(name: str, s: str, at: dict, attach: str = "w", size: float = 7) -> dict:
    return {
        "kind": "text",
        "name": name,
        "text": s,
        "at": at,
        "attach": attach,
        "frame": "frm",
        "sizePt": size,
    }


def arrow(name: str, a: dict, b: dict, **kw) -> dict:
    return {"kind": "arrow", "name": name, "from": a, "to": b, "frame": "frm", **kw}
