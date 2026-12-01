"""评分（ADR 0223 §6.3）：对「一份产出」打分。**第 1 期只有模拟与接线，没有任何模型成绩**；每个指标都是独立的数，不合成一个总分（权重等拿到基线再标定）。

指标与口径（纯函数，numpy；不依赖 skimage / PIL）：

1. `gate`            可编辑性核对（二值，硬门）：`vectoredit.propose_memory` 返回 ok（引擎已含 `mechcheck` 五条 + 路径质量 + 命名分组 + 文字压图元等核对）。不过 = 这题 0 分，不看别的。
2. `composition_f1`   组成清单匹配：**第 1 期是确定性代理**——图元种类 / 免费条目种类 / 文字内容各自成「词」，多重集合的 F1。真正的「模型按参考图逐项判有 / 缺 / 多」留钩子
                     （`COMPOSITION_JUDGE`），没有模型时不编数。
3. `edge_iou` / `ssim` 轮廓 IoU 与 SSIM：把产出与参考各自按**内容外接框**裁开、等比缩进同一个画框（所以不挑位置与缩放），转灰度；轮廓 = 梯度幅值阈值后膨胀 2 px（一像素的错位不至于把 IoU 打到 0）。
                     只作辅助：风格不同的图指标会低。比的是**同一次运行里用同一渲染器画出的参考**，不是入库的 PNG（字体 / freetype 差异会让字节对不上）。
4. `editability`     易编辑（权重最大，各项并列，见函数文档）：命名 / 分组 / 原生形状占比 / 活字文字 / 锚点占比 / 连接线端点锚定，另有硬失败审计（箭头穿标签、无关连接线交叉、文字出界、位图）。
4b. `perturbation`    参数 / 位置可调性：对产物里每个图元的每个数值 / 开关 / 枚举参数各做一次 ±20% / 翻转 / 换一个值，重新铺图并过核对，统计「扰动后仍通过核对」的比例；
                     对原生形状还扰动尺寸与相对偏移（×0.8 / ×1.2）；`glyph_share` = 图元驱动的几何占全部路径对象的比例（**中性记录**，不是加分项）。
5. `style_unity`     样式变量还没有（第 3 期）：返回 not_applicable，不编数。
6. `recognisable`    「人认得出」是模型盲评 + 抽样人评：本期没有模型，返回 not_applicable。
"""

from __future__ import annotations

import copy
import math
from collections import Counter
from typing import Callable

import numpy as np

NOT_APPLICABLE_STYLE = {"status": "not_applicable", "reason": "样式变量第 3 期才有（ADR 0223 §五）"}
NOT_APPLICABLE_RECOG = {
    "status": "not_applicable",
    "reason": "需要模型盲评与抽样人评；第 1 期不叫模型",
}

#: 组成清单的模型评审钩子：`(参考条目, 产出条目) -> {"present": [...], "missing": [...], "extra": [...]}`。第 1 期为空（不叫模型）
COMPOSITION_JUDGE: Callable | None = None

FRAME_PREFIX = ("示意图框",)


# ------------------------------------------------------------------ 组成清单（确定性代理）


def tokens(items: list[dict]) -> Counter:
    """条目 → 「词」多重集合：`glyph:<种类>`（配方写的用 `recipe`）、`arrow`、`shape:<形状>`、`text:<内容>`；示意图框不计。"""
    c: Counter = Counter()
    for it in items:
        k = it.get("kind")
        if k == "frame":
            continue
        if k == "glyph":
            c["glyph:" + str(it.get("glyph") or ("recipe" if it.get("recipe") else "?"))] += 1
        elif k == "text":
            c["text:" + str(it.get("text") or "").strip()] += 1
        elif k == "shape":
            c["shape:" + str(it.get("shape") or "?")] += 1
        else:
            c[str(k)] += 1
    return c


def f1(truth: Counter, got: Counter) -> dict:
    inter = sum((truth & got).values())
    nt, ng = sum(truth.values()), sum(got.values())
    p = inter / ng if ng else 0.0
    r = inter / nt if nt else 0.0
    return {
        "f1": round(2 * p * r / (p + r), 4) if p + r else 0.0,
        "precision": round(p, 4),
        "recall": round(r, 4),
        "missing": sorted((truth - got).elements()),
        "extra": sorted((got - truth).elements()),
    }


def composition(truth_items: list[dict], got_items: list[dict]) -> dict:
    out = f1(tokens(truth_items), tokens(got_items))
    out["method"] = "deterministic-proxy"
    return out


def composition_expect(expect: list, got_items: list[dict]) -> dict:
    """外来风格参考图没有我们的标准答案：`expect` = 图里实际有的组成清单，每项是一个词或一组「认哪个都行」的候选词。
    每个产出的词只能认领一项；召回 = 被认领的项 / 总项；精确率 = 被认领的词 / 产出里的图元词、文字词与箭头（形状、框不计）。"""
    got = Counter(
        t for t in tokens(got_items).elements() if t.startswith(("glyph:", "text:")) or t == "arrow"
    )
    pool = Counter(got)
    hit, missing = 0, []
    for e in expect:
        alts = [e] if isinstance(e, str) else list(e)
        pick = next((a for a in alts if pool[a] > 0), None)
        if pick is None:
            missing.append(alts[0] if len(alts) == 1 else "|".join(alts))
        else:
            pool[pick] -= 1
            hit += 1
    r = hit / len(expect) if expect else 0.0
    n_got = sum(got.values())
    p = hit / n_got if n_got else 0.0
    return {
        "f1": round(2 * p * r / (p + r), 4) if p + r else 0.0,
        "precision": round(p, 4),
        "recall": round(r, 4),
        "missing": sorted(missing),
        "extra": sorted(pool.elements()),
        "method": "deterministic-proxy:expect",
    }


def png_gray(path) -> np.ndarray:
    """参考图 PNG → 灰度（0–1）。外来风格参考图没有「同一次运行重画」的版本，图像指标只能比它本身。"""
    from PIL import Image

    return np.asarray(Image.open(path).convert("L"), dtype=np.float64) / 255.0


# ------------------------------------------------------------------ 图像指标（numpy）


def _resize_gray(g: np.ndarray, h: int, w: int) -> np.ndarray:
    """双线性缩放（先沿行再沿列的 `np.interp`；缩小时先用盒式平均降采样，避免走样）。"""
    gh, gw = g.shape
    if gh > 2 * h or gw > 2 * w:  # 盒式预降采样
        fy, fx = max(1, gh // h), max(1, gw // w)
        g = (
            g[: gh // fy * fy, : gw // fx * fx]
            .reshape(gh // fy, fy, gw // fx, fx)
            .mean(axis=(1, 3))
        )
        gh, gw = g.shape
    ys = np.linspace(0, gh - 1, h)
    xs = np.linspace(0, gw - 1, w)
    tmp = np.stack([np.interp(xs, np.arange(gw), row) for row in g])  # (gh, w)
    return np.stack([np.interp(ys, np.arange(gh), tmp[:, j]) for j in range(w)], axis=1)


def letterbox(gray: np.ndarray, h: int = 240, w: int = 320, margin: int = 8) -> np.ndarray:
    """内容裁到非白外接框，等比缩进 `h × w`（留 `margin` 像素白边），居中。全白图返回全白。"""
    ink = gray < 0.97
    if not ink.any():
        return np.ones((h, w))
    ys, xs = np.where(ink)
    g = gray[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]
    k = min((h - 2 * margin) / g.shape[0], (w - 2 * margin) / g.shape[1])
    nh, nw = max(1, round(g.shape[0] * k)), max(1, round(g.shape[1] * k))
    small = np.clip(_resize_gray(g, nh, nw), 0.0, 1.0)
    out = np.ones((h, w))
    y0, x0 = (h - nh) // 2, (w - nw) // 2
    out[y0 : y0 + nh, x0 : x0 + nw] = small
    return out


def edges(g: np.ndarray, thr: float = 0.08, dilate: int = 2) -> np.ndarray:
    gy, gx = np.gradient(g)
    m = np.hypot(gx, gy) > thr
    if dilate:
        p = np.pad(m, dilate)
        out = np.zeros_like(m)
        for dy in range(-dilate, dilate + 1):
            for dx in range(-dilate, dilate + 1):
                out |= p[
                    dilate + dy : dilate + dy + m.shape[0], dilate + dx : dilate + dx + m.shape[1]
                ]
        return out
    return m


def edge_iou(a: np.ndarray, b: np.ndarray) -> float:
    ea, eb = edges(a), edges(b)
    union = (ea | eb).sum()
    return float((ea & eb).sum() / union) if union else 1.0


def _box_mean(x: np.ndarray, k: int) -> np.ndarray:
    p = np.pad(x, k // 2, mode="reflect")
    c = np.cumsum(np.cumsum(p, axis=0), axis=1)
    c = np.pad(c, ((1, 0), (1, 0)))
    h, w = x.shape
    return (c[k : k + h, k : k + w] - c[:h, k : k + w] - c[k : k + h, :w] + c[:h, :w]) / (k * k)


def ssim(a: np.ndarray, b: np.ndarray, k: int = 7) -> float:
    c1, c2 = 0.01**2, 0.03**2
    ma, mb = _box_mean(a, k), _box_mean(b, k)
    va = _box_mean(a * a, k) - ma * ma
    vb = _box_mean(b * b, k) - mb * mb
    cov = _box_mean(a * b, k) - ma * mb
    s = ((2 * ma * mb + c1) * (2 * cov + c2)) / ((ma * ma + mb * mb + c1) * (va + vb + c2))
    return float(s.mean())


def shape_similarity(gray_ref: np.ndarray, gray_got: np.ndarray) -> dict:
    a, b = letterbox(gray_ref), letterbox(gray_got)
    return {"edge_iou": round(edge_iou(a, b), 4), "ssim": round(ssim(a, b), 4)}


# ------------------------------------------------------------------ 参数扰动


def _spec_value(item: dict, spec: dict):
    v = (item.get("params") or {}).get(spec["name"], spec.get("default"))
    return v


def perturb_cases(items: list[dict], catalog: dict[str, dict], factor: float = 0.2) -> list[dict]:
    """对每个 glyph 条目的每个参数出扰动：数值 × (1±factor)（夹进 [min, max]；整数至少差 1；夹完没变就跳过）、布尔翻转、枚举换下一个值。
    `inserts`、嵌膜蛋白的 `membrane_mm` 这类宿主算的参数不扰动（清单里没有 range 的跳过）。返回 `{"label", "items"}`。"""
    out = []
    for idx, it in enumerate(items):
        if it.get("kind") != "glyph" or not it.get("glyph") or it["glyph"] not in catalog:
            continue
        for spec in catalog[it["glyph"]].get("params", []):
            name, typ = spec["name"], spec.get("type")
            if name == "inserts" or (name == "membrane_mm" and it.get("embed")):
                continue  # 宿主算的：膜上的 inserts；嵌膜蛋白的跨膜段长 = 膜厚（用户显式写了反而会和膜对不上）
            cur = _spec_value(it, spec)
            news: list = []
            if typ == "number" and isinstance(cur, (int, float)) and not isinstance(cur, bool):
                lo, hi = spec.get("min"), spec.get("max")
                for f in (1 - factor, 1 + factor):
                    v = round(cur * f, 6)
                    if spec.get("integer"):
                        v = round(v)
                        if v == cur:
                            v = cur + (1 if f > 1 else -1)
                    if lo is not None:
                        v = max(lo, v)
                    if hi is not None:
                        v = min(hi, v)
                    if spec.get("integer"):
                        v = int(v)
                    if v != cur:
                        news.append(v)
            elif typ == "boolean" or isinstance(cur, bool):
                news = [not cur]
            elif typ == "enum" or spec.get("values") or spec.get("options"):
                vals = [
                    x.get("value", x) if isinstance(x, dict) else x
                    for x in (spec.get("values") or spec.get("options") or [])
                ]
                if cur in vals and len(vals) > 1:
                    news = [vals[(vals.index(cur) + 1) % len(vals)]]
            for v in news:
                alt = copy.deepcopy(items)
                alt[idx].setdefault("params", {})[name] = v
                out.append({"label": f"{it.get('name')}.{name}={v}", "items": alt})
    return out


def _scaled_offset(pos: dict, f: float) -> dict | None:
    off = pos.get("offset_mm")
    if not off or not any(off):
        return None
    new = copy.deepcopy(pos)
    new["offset_mm"] = [round(v * f, 6) for v in off]
    return new


def perturb_native_cases(items: list[dict], factor: float = 0.2) -> list[dict]:
    """原生元素的扰动：每个形状的尺寸 × (1±factor)；每个有偏移的位置（`at` / `from` / `to`）的偏移 × (1±factor)。
    锚点摆法对这类扰动应当稳——对象跟着锚走、不压叠；摆死坐标的会在这里露馅。"""
    out = []
    for idx, it in enumerate(items):
        if it.get("kind") == "shape" and isinstance(it.get("size_mm"), list):
            for f in (1 - factor, 1 + factor):
                alt = copy.deepcopy(items)
                alt[idx]["size_mm"] = [round(v * f, 6) for v in it["size_mm"]]
                out.append({"label": f"{it.get('name')}.size×{f:g}", "items": alt})
        for key in ("at", "from", "to"):
            pos = it.get(key)
            if isinstance(pos, dict) and "anchor" in pos:
                for f in (1 - factor, 1 + factor):
                    new = _scaled_offset(pos, f)
                    if new is None:
                        continue
                    alt = copy.deepcopy(items)
                    alt[idx][key] = new
                    out.append({"label": f"{it.get('name')}.{key}.offset×{f:g}", "items": alt})
    return out


def perturbation(
    items: list[dict],
    catalog: dict[str, dict],
    run: Callable[[list[dict]], object],
    factor: float = 0.2,
) -> dict:
    """`run(items') -> 过核对了没有`，或 `(过了没有, 失败原因)`。回 {n, passed, ratio, failed[标签], reasons{标签: 原因}}；没有可扰动的参数时 ratio 为 None（不编 1.0）。"""
    cases = perturb_cases(items, catalog, factor) + perturb_native_cases(items, factor)
    failed, reasons = [], {}
    for c in cases:
        got = run(c["items"])
        ok, why = got if isinstance(got, tuple) else (bool(got), "")
        if not ok:
            failed.append(c["label"])
            reasons[c["label"]] = why
    n = len(cases)
    return {
        "n": n,
        "passed": n - len(failed),
        "ratio": round((n - len(failed)) / n, 4) if n else None,
        "failed": failed,
        "reasons": reasons,
    }


def glyph_share(objects: list[dict]) -> dict:
    """路径对象里带 `glyph`（配方 / 参数驱动）的占比。**中性记录**：图元不是主线，不作加分项。"""
    paths = [o for o in objects if o.get("type") == "path"]
    g = [o for o in paths if isinstance(o.get("glyph"), dict)]
    return {
        "glyph_paths": len(g),
        "paths": len(paths),
        "share": round(len(g) / len(paths), 4) if paths else None,
    }


def not_applicable() -> dict:
    return {"style_unity": NOT_APPLICABLE_STYLE, "recognisable": NOT_APPLICABLE_RECOG}


def objects_gray(objs: list[dict], page: dict, hx_render, *, long_edge_px: int = 640) -> np.ndarray:
    inner = [o for o in objs if not str(o.get("name") or "").startswith(FRAME_PREFIX)]
    if not inner:
        return np.ones((8, 8))
    x0 = min(o["x"] for o in inner)
    y0 = min(o["y"] for o in inner)
    x1 = max(o["x"] + o["w"] for o in inner)
    y1 = max(o["y"] + o["h"] for o in inner)
    pad = 2.0
    crop = (
        max(0.0, x0 - pad),
        max(0.0, y0 - pad),
        min(page["w"], x1 + pad) - max(0.0, x0 - pad),
        min(page["h"], y1 + pad) - max(0.0, y0 - pad),
    )
    rgb = hx_render.render_png(
        objs, page, crop=crop, long_edge_px=long_edge_px, hide_names=FRAME_PREFIX
    )
    return hx_render.to_gray(rgb)


param_share = glyph_share  # 旧名

__all__ = [n for n in dir() if not n.startswith("_")]


# ------------------------------------------------------------------ 易编辑与硬失败审计（ADR 0223 §二之二、§6.3）


def _anchor_item(pos) -> str | None:
    if isinstance(pos, dict):
        return (((pos.get("anchor") or {}).get("item")) or {}).get("name")
    return None


def _positions(it: dict) -> list:
    return [it[k] for k in ("at", "from", "to") if k in it]


def anchoring(items: list[dict]) -> dict:
    """位置怎么摆的：`sibling`（锚在别的零件上）/ `frame_rooted`（只锚在示意图框上，根零件）/ `absolute`（`at_mm` 写死毫米）；
    `arrows_anchored` = 两端都锚在零件（不是框）上的箭头 / 线的占比。"""
    sib = root = absn = 0
    arrows = anch = 0
    for it in items:
        k = it.get("kind")
        if k == "frame":
            continue
        if "embed" in it:
            sib += 1
        elif "at_mm" in it:
            absn += 1
        else:
            names = [_anchor_item(p) for p in _positions(it)]
            names = [n for n in names if n]
            if any(n != "frm" for n in names):
                sib += 1
            elif names:
                root += 1
        if k == "arrow":
            arrows += 1
            ends = [_anchor_item(it.get("from")), _anchor_item(it.get("to"))]
            anch += all(e and e != "frm" for e in ends)
    n = sib + root + absn
    return {
        "sibling": sib,
        "frame_rooted": root,
        "absolute": absn,
        "relative_share": round(sib / n, 4) if n else None,
        "arrows_anchored": round(anch / arrows, 4) if arrows else None,
    }


def _seg_rect(p, q, r, pad=0.2) -> bool:
    """线段 pq 与矩形 r=(x0,y0,x1,y1) 相交（含内部；采样法，毫米级足够）。"""
    x0, y0, x1, y1 = r[0] - pad, r[1] - pad, r[2] + pad, r[3] + pad
    n = max(2, int(math.hypot(q[0] - p[0], q[1] - p[1]) / 0.25))
    for i in range(n + 1):
        t = i / n
        x, y = p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t
        if x0 <= x <= x1 and y0 <= y <= y1:
            return True
    return False


def _seg_cross(a, b, c, d) -> bool:
    def o(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    return o(a, b, c) * o(a, b, d) < 0 and o(c, d, a) * o(c, d, b) < 0


def _ends(o: dict):
    x, y, w, h = o["x"], o["y"], o["w"], o["h"]
    s, e = o.get("start") or {"rx": 0, "ry": 0}, o.get("end") or {"rx": 1, "ry": 1}
    return (x + s["rx"] * w, y + s["ry"] * h), (x + e["rx"] * w, y + e["ry"] * h)


def audit(objects: list[dict], page: dict) -> dict:
    """几何审计里引擎核对**没有**覆盖的几条（硬失败）：箭头穿过标签、无关连接线交叉（两条带箭头的线真交叉，且不共用端点）、文字出页、位图。
    返回 `{hard_fail: [一句话…], counts: {...}}`。引擎自己的核对（重叠、命名分组、文字压图元）在核对门里。"""
    texts = [o for o in objects if o.get("type") == "text"]
    arrows = [o for o in objects if o.get("type") == "arrow"]
    fails = []
    for a in arrows:
        p, q = _ends(a)
        for t in texts:
            r = (t["x"], t["y"], t["x"] + t["w"], t["y"] + t["h"])
            if _seg_rect(p, q, r, pad=-0.3):
                fails.append(f"arrow_through_label:{a.get('name')}→{t.get('name')}")
    conns = [
        o for o in arrows if o.get("head", "end") != "none"
    ]  # 连接线 / 箭头；`head: none` 的是零件的笔画（染色体的 X、抗体的臂），自己交叉不算
    for i, a in enumerate(conns):
        pa, qa = _ends(a)
        for b in conns[i + 1 :]:
            pb, qb = _ends(b)
            shared = any(
                math.hypot(u[0] - v[0], u[1] - v[1]) < 0.6 for u in (pa, qa) for v in (pb, qb)
            )
            if not shared and _seg_cross(pa, qa, pb, qb):
                fails.append(f"arrow_cross:{a.get('name')}×{b.get('name')}")
    for t in texts:
        if (
            t["x"] < -0.01
            or t["y"] < -0.01
            or t["x"] + t["w"] > page["w"] + 0.01
            or t["y"] + t["h"] > page["h"] + 0.01
        ):
            fails.append(f"text_clipped:{t.get('name')}")
    bitmaps = [o for o in objects if o.get("type") in ("image", "raster")]
    fails += [f"bitmap:{o.get('name')}" for o in bitmaps]
    return {"hard_fail": fails}


def editability(items: list[dict], objects: list[dict]) -> dict:
    """易编辑各项并列（不合成分数）。`objects` = 本次新铺出来的对象。
    命名：重名数、无名数；分组：进了命名分组的占比；原生占比：形状 / 箭头 / 文字占全部对象；活字：文字都是 `text` 对象、一框一标签（没有换行、没有一框多标签）；
    锚点：见 `anchoring`；样式变量引用：第 3 期才有，not_applicable。"""
    names = [o.get("name") for o in objects]
    named = [n for n in names if n]
    dup = len(named) - len(set(named))
    types = [o.get("type") for o in objects]
    native = sum(t in ("shape", "arrow", "text") for t in types)
    texts = [o for o in objects if o.get("type") == "text"]
    multi = [t.get("name") for t in texts if "\n" in str(t.get("text") or "")]
    grouped = sum(bool(o.get("groupId")) for o in objects)
    return {
        "duplicate_names": dup,
        "unnamed": len(names) - len(named),
        "grouped_share": round(grouped / len(objects), 4) if objects else None,
        "native_share": round(native / len(objects), 4) if objects else None,
        "texts": len(texts),
        "multi_label_texts": multi,
        "anchoring": anchoring(items),
        "style_variable_refs": NOT_APPLICABLE_STYLE,
    }
