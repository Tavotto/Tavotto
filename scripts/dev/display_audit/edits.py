"""改过之后的图（只查不改）：一次只改一个属性，查四件事。由 `run.py --edits` 调起。

    python edits.py <片>/<总片数> <输出目录> <脚本>[::入口] ...   采样
    python edits.py calibrate                                      校准：注入四类故障，每一类都必须报出来
    python edits.py report <输出目录>                              汇总引擎与界面两边的结果

1. 改的那项在图上确实变成新值；2. 原来与本体一致的图例示意仍一致；3. 没改的元素不变；4. 撤销后逐像素复原。
另为界面取样写两份：`settled`（已重画）与 `pending`（刚改、画面还没回来，界面靠覆盖层显示新值）。
"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):  # Windows 默认代码页写不出中文
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

import collect as C  # noqa: E402  抬头已把引擎与本目录放进 sys.path
import numpy as np  # noqa: E402
import truth as T  # noqa: E402

import manifest as M  # noqa: E402
import overrides as O  # noqa: E402

sys.path.insert(0, str(C.HERE.parents[2] / "tests"))
from support.overridesample import _NON_VISUAL_BY_ROLE, _NON_VISUAL_PROPS, _patch_for  # noqa: E402

ROLES = {"line", "scatter", "collection", "fill", "linecoll", "bar_series", "bar", "errorbar",
         "stem_series", "patch", "title", "axis_label", "text", "ticks", "legend_text"}  # fmt: skip
#: 一个采样值不够的：这几项的「没有」和换形状是另一条代码路
EXTRA = {
    "marker": ["*", "x", "None"],
    "linestyle": [":", "None"],
    "handle_marker": ["*"],
    "markerfacecolor": ["none"],
    "facecolor": ["none"],
    "edgecolor": ["none"],
    "weight": ["bold"],
    "style": ["italic"],
}
#: prop → 事实里的键。没列的只查「画面动没动」
KEYS = {
    "line": {"color": "color", "linewidth": "linewidth", "alpha": "alpha", "visible": "visible",
             "markersize": "markersize", "markerfacecolor": "marker_face", "markeredgecolor": "marker_edge"},
    "collection": {"facecolor": "face", "edgecolor": "edge", "linewidth": "linewidth", "alpha": "alpha",
                   "visible": "visible", "size": "sizes"},
    "patch": {"facecolor": "face", "edgecolor": "edge", "linewidth": "linewidth", "alpha": "alpha",
              "visible": "visible"},
    "text": {"color": "color", "fontsize": "fontsize", "visible": "visible"},
}  # fmt: skip
#: 图例跟不跟本体：同类图元逐键比；显隐不比（图例留不留是产品取舍）
SAME = ("color", "line", "linewidth", "alpha", "has_marker", "marker_shape", "markersize",
        "marker_face", "marker_edge", "face", "edge")  # fmt: skip


def pixels(fig) -> np.ndarray:
    fig.canvas.draw()
    return np.asarray(fig.canvas.buffer_rgba()).copy()


def in_legend(text, fig) -> bool:
    legends = [a.get_legend() for a in fig.axes] + list(fig.legends)
    return any(text in leg.get_texts() for leg in legends if leg is not None)


def facts_of(state, man, fig) -> dict:
    out = {}
    for el in man["elements"]:
        try:
            f = C.truth_for(state, el, fig)
        except Exception as e:
            f = {"error": f"{type(e).__name__}: {e}"}
        if f is not None:
            if el["role"] == "legend_text" and not in_legend(state.index.get(el["gid"]), fig):
                f = {**f, "visible": [False]}  # 隐藏的图例项是整行摘掉的，旧文字对象自己仍是可见
            out[el["gid"]] = f
    return out


def handles_of(state, man, fig) -> dict:
    out = {}
    for el in man["elements"]:
        if el["role"] == "legend_text":
            text = state.index.get(el["gid"])
            for leg in [a.get_legend() for a in fig.axes] + list(fig.legends):
                if leg is not None and text in leg.get_texts():
                    out[el["gid"]] = [T.artist_facts(a) for a in T.legend_handle_artists(leg, text)]
    return out


def links_of(man, state, fig) -> dict[str, str]:
    """本体 gid → 图例项 gid：照 matplotlib 自己的「句柄 ↔ 名称」对（容器连成员一起），一图内同名唯一才算。"""
    rows: dict[str, list[str]] = {}
    for e in man["elements"]:
        if e["role"] == "legend_text" and (t := state.index.get(e["gid"])) is not None:
            rows.setdefault(t.get_text(), []).append(e["gid"])
    owner = {}
    for ax in fig.axes:
        for h, name in zip(*ax.get_legend_handles_labels()):
            if len(rows.get(name, [])) == 1:
                kids = [
                    h,
                    *(
                        h.get_children()
                        if hasattr(h, "get_children") and isinstance(h, tuple)
                        else []
                    ),
                ]
                owner.update({id(k): rows[name][0] for k in kids})
    out = {}
    for e in man["elements"]:
        if e["role"] in ("legend_text", "bar"):  # 单根柱不代表整组，改它不该牵动图例
            continue
        obj = state.index.get(e["gid"])
        parts = [obj, *(state.index[g] for g in state.index if g.startswith(e["gid"] + "."))]
        parts += (
            [m for v in vars(obj).values() for m in (v if isinstance(v, (list, tuple)) else [v])]
            if hasattr(obj, "__dict__") and not hasattr(obj, "draw")
            else []
        )
        hits = {owner[id(m)] for m in parts if id(m) in owner}
        if len(hits) == 1:
            out[e["gid"]] = hits.pop()
    return out


def agree(body, handle) -> dict:
    """图例示意与本体在哪些键上一致。"""
    if (
        not body
        or not handle
        or len(handle) != 1
        or not handle[0]
        or body["kind"] != handle[0]["kind"]
    ):
        return {}
    h = handle[0]
    return {k: body[k] == h[k] for k in SAME if k in body and k in h}


def hit(prop, want, facts) -> bool | None:
    """新值有没有画出来；None = 没有对应的事实。"""
    if not facts or "error" in facts:
        return None
    if prop == "marker":
        return (
            facts.get("has_marker") == [want not in ("None", "")] if "has_marker" in facts else None
        )
    if prop == "linestyle" and "line" in facts:
        return facts["line"] == [want != "None"]
    key = KEYS.get(facts["kind"], {}).get(prop)
    if key is None or key not in facts:
        return None
    if isinstance(want, (int, float)) and not isinstance(want, bool):
        return all(abs(float(v) - float(want)) < 0.06 for v in facts[key])
    return facts[key] == ([want.lower()] if isinstance(want, str) else [want])


#: 采样器跳过刻度，这几条开关它没登记
TICK_ENABLERS = {
    "major_step": [("major_mode", "step")],
    **{
        k: [("minor_visible", True)]
        for k in ("minor_length", "minor_mark_color", "minor_width", "minor_format")
    },
}


def offered(el: dict, field: dict) -> bool:
    """界面此刻给不给这一项：没有连线的曲线收起线宽、收起带不动标记的颜色（`roleProfiles.ts` 的 `visibleWhen`）。"""
    prefix = "handle_" if field["prop"].startswith("handle_") else ""
    style = next((f["value"] for f in el["editable"] if f["prop"] == prefix + "linestyle"), "-")
    if str(style).strip().lower() not in ("none", ""):
        return True
    return field["prop"] != prefix + "linewidth" and not field.get("line_only")


def related(a: str, b: str) -> bool:
    return a == b or a.startswith(b + ".") or b.startswith(a + ".")


def audit_figure(fig, stem: str, out: list, ui: list, shard=(0, 1)) -> dict:
    fig.canvas.draw()
    state = O.FigState(fig)
    M.instrument(state)

    def snap():
        px = pixels(fig)
        man = M.build_manifest(state, stem)
        return man, facts_of(state, man, fig), handles_of(state, man, fig), px

    snap()  # 第一遍会落定刻度等惰性状态
    base_man, base, base_h, base_px = snap()
    base_man = copy.deepcopy(base_man)
    links = links_of(base_man, state, fig)
    adv = {e["gid"]: {f["prop"] for f in e["editable"]} for e in base_man["elements"]}
    n = {"edits": 0, "judged": 0, "unjudged": 0}

    def report(kind, gid, role, patch, why):
        out.append({"fig": stem, "gid": gid, "role": role, "prop": patch["prop"],
                    "value": patch["value"], "kind": kind, "why": why})  # fmt: skip

    for i, el in enumerate(base_man["elements"]):
        if el["role"] not in ROLES or i % shard[1] != shard[0]:
            continue
        for field in el["editable"]:
            gid, role, prop = el["gid"], el["role"], field["prop"]
            if not offered(el, field):
                n["界面不提供，不查"] = n.get("界面不提供，不查", 0) + 1
                continue
            en, full = _patch_for(gid, field, adv)
            if full is None:
                n["unjudged"] += 1
                continue
            if role == "ticks" and prop in TICK_ENABLERS:
                en = [{"gid": gid, "prop": k, "value": v} for k, v in TICK_ENABLERS[prop]]
                full = [*en, full[-1]]
            tries = [full]
            opts = field.get("options")
            for v in EXTRA.get(prop, []):
                if v in (field.get("value"), full[-1]["value"]) or (opts and v not in opts):
                    continue
                if v == "none" and not field.get("allow_none", True):
                    continue
                tries.append([*en, {**full[-1], "value": v}])
            for patches in tries:
                n["edits"] += 1
                ref = base_px
                if patches[:-1]:  # 先开的开关自己也会动画面：拿只开开关的那版当底
                    O.apply(state, patches[:-1])
                    ref = pixels(fig)
                main = patches[-1]
                warn = O.apply(state, patches)
                man, now, hand, px = snap()
                if warn:
                    report("警告", gid, role, main, "；".join(map(str, warn))[:200])
                ok = hit(prop, main["value"], now.get(gid))
                if ok is False:
                    report(
                        "没改到",
                        gid,
                        role,
                        main,
                        f"画面事实 {json.dumps(now.get(gid), default=str)[:260]}",
                    )
                elif (
                    prop not in _NON_VISUAL_PROPS
                    and (role, prop) not in _NON_VISUAL_BY_ROLE
                    and np.array_equal(px, ref)
                ):
                    report("画面没动", gid, role, main, "改了之后逐像素相同")
                n["judged" if ok is not None else "unjudged"] += 1
                link = links.get(gid)
                if link:
                    was, is_ = (
                        agree(base.get(gid), base_h.get(link)),
                        agree(now.get(gid), hand.get(link)),
                    )
                    lost = [k for k, v in was.items() if v and is_.get(k) is False]
                    if lost:
                        report(
                            "图例没跟上",
                            gid,
                            role,
                            main,
                            "、".join(
                                f"{k} 本体 {str(now[gid][k])[:60]} / 图例 {str(hand[link][0][k])[:60]}"
                                for k in lost
                            ),
                        )
                for g in base:
                    if not related(g, gid) and g != link and now.get(g) != base[g]:
                        diff = [k for k in base[g] if (now.get(g) or {}).get(k) != base[g][k]]
                        report("别处被动到", gid, role, main, f"{g}: {diff}")
                for g in base_h:
                    if g not in (link, gid) and hand.get(g) != base_h[g]:
                        report("别处被动到", gid, role, main, f"图例示意 {g}")
                row = link or (gid if role == "legend_text" else None)
                card = row and row.rsplit(".texts_", 1)[0]
                only = [gid, *(g for g in (link, card) if g)]
                for mode, m in (("settled", man), ("pending", base_man)):
                    ui.append({
                        "stem": f"{stem}|{gid}|{prop}={main['value']}|{mode}", "only": only, "patches": patches,
                        "pending": mode == "pending", "manifest": copy.deepcopy(m),
                        "truth": {g: now[g] for g in (gid, link) if g in now},
                        "handles": {g: hand[g] for g in only if g in hand},
                        "pixels": {"ok": 0, "unjudged": 0, "bad": []},
                    })  # fmt: skip
                O.apply(state, [])
                back_px, back, back_h = (
                    pixels(fig),
                    facts_of(state, base_man, fig),
                    handles_of(state, base_man, fig),
                )
                if back != base or back_h != base_h or not np.array_equal(back_px, base_px):
                    diff = [g for g in base if back.get(g) != base[g]]
                    report(
                        "撤销没复原",
                        gid,
                        role,
                        main,
                        f"事实不同 {diff[:4]}；像素差 {int((back_px != base_px).any(-1).sum()) if back_px.shape == base_px.shape else '尺寸变了'}",
                    )
                    base_man, base, base_h, base_px = (
                        snap()
                    )  # 从变了样的地方接着量，同一个错不连带后面每一条
                    base_man = copy.deepcopy(base_man)
    return n


# ---------------------------------------------------------------- 校准
FAULTS = ("没改到", "图例没跟上", "别处被动到", "撤销没复原")


def calibration_misses() -> list[str]:
    """换掉 `overrides.apply`，每次注入一类故障；没报出来的就是漏检。不注入时必须一条都不报。"""
    import runpy

    import matplotlib.pyplot as plt

    global ROLES
    real, roles = O.apply, ROLES
    missed = []
    for fault in (None, *FAULTS):
        plt.close("all")
        runpy.run_path(str(C.HERE / "figs" / "edits.py"))["main"]()
        fig = plt.figure(1)

        def faulty(state, patches, fault=fault, fig=fig):
            if fault == "没改到":
                return real(state, [p for p in patches if p["prop"] != "linewidth"])
            warnings, ax = real(state, patches), fig.axes[0]
            if fault == "图例没跟上" and patches:
                ax.get_legend().get_lines()[1].set_color("#d62728")
            if fault == "别处被动到":
                ax.lines[1].set_linewidth(7 if any(p["prop"] == "color" for p in patches) else 1.5)
            if fault == "撤销没复原" and patches:
                ax.title.set_fontsize(ax.title.get_fontsize() + 1)
            return warnings

        out: list = []
        try:
            ROLES, O.apply = {"line"}, faulty
            audit_figure(fig, "calibration", out, [])
        finally:
            ROLES, O.apply = roles, real
        kinds = {o["kind"] for o in out}
        if (fault is None and kinds) or (fault and fault not in kinds):
            missed.append(fault or f"没注入却报了 {sorted(kinds)}")
    plt.close("all")
    return missed


def report(d: Path) -> int:
    import collections

    from compare import compare_dir

    engine, count = [], collections.Counter()
    for p in sorted(d.glob("engine-*.findings")):
        part = json.loads(p.read_text(encoding="utf-8"))
        engine += part["findings"]
        count.update(part["count"])
    ui = compare_dir(d, "*~*.json")
    shown = []
    for f in ui.findings:
        stem, gid, change, mode = f["fig"].split("|")
        if mode == "pending" and f["surface"] == "图例卡" and "legend" not in gid:
            count["重画前图例卡不在屏幕上，不计"] += 1
            continue
        shown.append({**f, "fig": stem, "edited": gid, "change": change, "mode": mode})
    (d / "findings.json").write_text(
        json.dumps(
            {"count": count, "ui": ui.count, "engine": engine, "shown": shown},
            ensure_ascii=False, indent=1, default=str,
        ),
        encoding="utf-8",
    )  # fmt: skip
    print("改动", dict(count), "界面", dict(ui.count))
    groups = collections.defaultdict(list)
    for f in engine:
        groups[("图上", f["kind"], f["role"], f["prop"])].append(
            f"{f['fig']} {f['gid']}={f['value']}：{f['why']}"
        )
    for f in shown:
        when = "已重画" if f["mode"] == "settled" else "重画前"
        groups[(when, f["surface"], f["role"], f["prop"])].append(
            f"{f['fig']} 改 {f['edited']} {f['change']}，{f['gid']}：{f['problem']}"
        )
    # 「画面没动」多半无害（被挡住、取值本来就一样），排在最后，不淹没真的不一致
    for key, items in sorted(groups.items(), key=lambda kv: ("画面没动" in kv[0], -len(kv[1]))):
        print(f"{len(items):4d} 处  {' · '.join(key)}  例：{items[0]}")
    for why in ui.broken:
        print(f"没跑通：{why}")
    return 1 if ui.broken or not count["edits"] else 0


def main() -> None:
    if sys.argv[1] == "calibrate":
        missed = calibration_misses()
        print(f"校准：{'不过 ' + '；'.join(missed) if missed else f'{len(FAULTS)} 类故障全部查出'}")
        raise SystemExit(1 if missed else 0)
    if sys.argv[1] == "report":
        raise SystemExit(report(Path(sys.argv[2])))
    k, _, of = sys.argv.pop(1).partition("/")
    shard = (int(k), int(of))
    dest = Path(sys.argv[1]).resolve()
    dest.mkdir(parents=True, exist_ok=True)
    found: list = []
    total: dict = {}

    def one(fig, stem):
        ui: list = []
        counts = audit_figure(fig, stem, found, ui, shard)
        for k, v in counts.items():
            total[k] = total.get(k, 0) + v
        for i in range(0, len(ui), 60):  # 界面取样按文件分片，拆小才并行得开
            (dest / f"{stem}~{shard[0]}-{i // 60:03d}.json").write_text(
                json.dumps(
                    {"script": stem, "figures": ui[i : i + 60]}, ensure_ascii=False, default=str
                ),
                encoding="utf-8",
            )
        return {"stem": stem}

    C.collect_figure = one
    logs = dest / f"scripts-{shard[0]}"
    logs.mkdir(exist_ok=True)
    for s in sys.argv[2:]:
        C.run_script(s, logs)
        name = Path(s.partition("::")[0]).stem
        res = json.loads((logs / f"{name}.json").read_text(encoding="utf-8"))
        if "error" in res:
            print(res["trace"], file=sys.stderr)
            raise SystemExit(f"{s} 没跑完：{res['error']}")
    (dest / f"engine-{shard[0]}.findings").write_text(
        json.dumps({"count": total, "findings": found}, ensure_ascii=False, default=str),
        encoding="utf-8",
    )
    print(total, len(found))


if __name__ == "__main__":
    main()
