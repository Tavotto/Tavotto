"""评测集的共用件：本地真组件的 `ask`、`propose`（标准答案批 → 对象）、条目写法的小工具。

和 `scripts/eval/mechanism/harness.py` 同一套约定：高级版组件用**本地真组件**（`EVAL_PRO_SRC`，缺省 `../tavotto-pro-wt-mech`），
授权在进程里置真，不安装、不发布、不碰任何用户配置。本目录的库模块都带 `hx_` 前缀（和 `scripts/eval/mechanism/`、`scripts/eval/vector_edit/` 里
同名的 `harness` / `predicates` / `build_corpus` 不撞）。
"""

from __future__ import annotations

import copy
import hashlib
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
PRO_SRC = os.environ.get("EVAL_PRO_SRC") or str(ROOT.parent / "tavotto-pro-wt-mech")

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


def pro_module():
    if PRO_SRC not in sys.path:
        sys.path.insert(0, PRO_SRC)
    try:
        from tavotto_pro import mechanism as pro
    except ImportError as exc:
        raise SystemExit(f"找不到本地高级版组件（EVAL_PRO_SRC={PRO_SRC}）：{exc}")
    return pro


def pro_commit() -> str:
    """本地真组件所在仓库的提交（写进 provenance，复现用）；不是 git 仓库就写 unknown。"""
    try:
        return subprocess.check_output(
            ["git", "-C", PRO_SRC, "rev-parse", "--short=12", "HEAD"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except Exception:
        return "unknown"


def local_ask():
    """本地真组件的 `ask(cmd, payload)`：直接调 `tavotto_pro.mechanism`（与 sidecar 同一份代码，只是不经进程）。**惰性**：只有题里真用到内置图元才去 import 组件，
    所以只用原生元素的标准答案不需要高级版源码。"""
    from tavotto.engine import prohost

    def ask(cmd: str, payload: dict) -> dict:
        """和 sidecar 入口（`tavotto_pro/__main__.py`）同一条错误映射：参数 / 约束不合格 = `bad_request`（宿主折成 `bad_item`），其余 = `internal`。"""
        pro = pro_module()
        try:
            return pro.catalog() if cmd == "mechanism.catalog" else pro.glyph(payload)
        except (KeyError, TypeError, ValueError, RecursionError) as exc:
            raise prohost.ProUnavailable("bad_request", str(exc)[:200]) from None
        except Exception as exc:  # noqa: BLE001
            raise prohost.ProUnavailable("internal", type(exc).__name__) from None

    return ask


def catalog() -> dict[str, dict]:
    """图元种类 → 清单条目（参数规格 / 家族 / 能否嵌膜）。"""
    return {k["kind"]: k for k in pro_module().catalog()["kinds"]}


def propose(canvas: dict, items: list, *, licensed: bool = True, ops: list | None = None) -> dict:
    """标准答案批（或模型产出）→ 方案结果：`vectoredit.propose_memory`（含机理图编排、命名分组、可编辑性核对）。"""
    from tavotto.engine import license as engine_license, vectoredit as ve

    saved = engine_license.has
    engine_license.has = lambda feature: licensed
    try:
        return ve.propose_memory(
            copy.deepcopy(canvas),
            ops if ops is not None else [{"op": "add", "items": items}],
            context={"mechanism_ask": local_ask(), "locale": "zh"},
        )
    finally:
        engine_license.has = saved


def items_sha256(items: list[dict]) -> str:
    import json

    return hashlib.sha256(
        json.dumps(items, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


# ---------------------------------------------------------------- 条目写法（和 scripts/eval/mechanism/build_corpus.py 同一套）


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


def glyph(
    name: str,
    kind: str,
    at=None,
    *,
    block: str | None = None,
    identity: str | None = None,
    accent: bool = False,
    **params,
) -> dict:
    it: dict = {"kind": "glyph", "name": name, "glyph": kind, "frame": "frm"}
    if at is not None:
        it["at_mm"] = list(at)
    if block:
        it["block"] = block
    if identity:
        it["identity"] = identity
    if accent:
        it["accent"] = True  # 评测配色用：hx_palette.apply 取走，不会进铺图请求
    if params:
        it["params"] = params
    return it


def embed(
    name: str,
    kind: str,
    mem: str,
    *,
    at: float | None = None,
    identity: str | None = None,
    **params,
) -> dict:
    it = glyph(name, kind, None, block="细胞膜", identity=identity, **params)
    it["embed"] = {"membrane": mem, **({"at": at} if at is not None else {})}
    return it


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
