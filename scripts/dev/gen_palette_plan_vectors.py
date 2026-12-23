#!/usr/bin/env python3
"""重生成推荐配色的同源对向量 `tests/golden/palette_plan_vectors.json`（ADR 0248 第 5 期）。

输入（手写的 manifest / override / 色键表）在本脚本里，`expect` 由 Python 侧（`engine/paletteplan` +
`engine/palettecolor`）算出；`web/src/lib/palette/plan.golden.test.ts` 用 TS 实现独立核同一份，两侧对不上即红。
改了任一侧的判定就重跑本脚本、看 diff、再跑两侧用例。用法：`python scripts/dev/gen_palette_plan_vectors.py [--check]`。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from tavotto.engine import palettecolor as pc, paletteplan as pp, palettes  # noqa: E402

OUT = ROOT / "tests" / "golden" / "palette_plan_vectors.json"


def _f(prop, value, original=None):
    out = {"prop": prop, "value": value}
    if original is not None:
        out["value_original"] = original
    return out


def _line(gid, name="", identity=None, color="#1f77b4", **extra):
    el = {
        "gid": gid,
        "role": "line",
        "label": name,
        "editable": [_f("color", color), _f("label", name)],
    }
    if identity:
        el["identity"] = identity
    return {**el, **extra}


def _bar(gid, facecolor="#888888", **extra):
    return {
        "gid": gid,
        "role": extra.pop("role", "bar_series"),
        "label": "",
        "editable": [_f("facecolor", facecolor)],
        **extra,
    }


def _legend(gid, color, source=None):
    entry = {"source_gid": source} if source else {}
    return {
        "gid": gid,
        "role": "legend_text",
        "label": "",
        "legend_entry": entry,
        "editable": [_f("handle_color", color)],
    }


def _body(gid, color, role="fill"):
    return {
        "gid": gid,
        "role": role,
        "label": "",
        "palette_body": True,
        "editable": [_f("facecolor", color)],
    }


def _bars_manifest():
    return {
        "elements": [
            _bar("axes_0.barseries_0", palette_groups=[0, 1, 0, -1]),
            *[_bar(f"axes_0.barseries_0.bar_{i}", role="bar") for i in range(4)],
        ]
    }


def _violin():
    return {
        "elements": [
            _body("axes_0.fill_0", "#8EBAD9"),
            _body("axes_0.fill_1", "#FFBE86"),
            {
                "gid": "axes_0.linecoll_0",
                "role": "linecoll",
                "label": "",
                "palette_body_part": True,
                "editable": [_f("color", "#8ebad9")],
            },
            _line("axes_0.line_0", color="#ffbe86", palette_series=False),
            _line("axes_0.line_1", color="#333333", palette_series=False),
            _legend("axes_0.legend.text_0", "#8ebad9"),
            _legend("axes_0.legend.text_1", "#ffbe86"),
        ]
    }


def _blocked():
    return {
        "elements": [
            _body("axes_0.fill_0", "#111111"),
            _body("axes_0.fill_1", "#222222"),
            _legend("axes_0.legend.text_0", "#999999"),
        ],
        "palette_unclaimed": 1,
    }


def _covers():
    el = {
        "gid": "axes_0.legend",
        "role": "line",
        "label": "",
        "alias_covers": {"color": {"color": ["axes_0.line_9"]}},
        "editable": [_f("color", "#000000")],
    }
    return {"elements": [el, _line("axes_0.line_9", palette_series=False)]}


def _two_named():
    return {
        "elements": [
            _line("axes_0.line_0", "Control", "l1:a"),
            _line("axes_0.line_1", "Drug A", "l1:b"),
            _line("axes_0.line_2"),
            {
                "gid": "axes_0.scatter_0",
                "role": "scatter",
                "label": "",
                "editable": [_f("facecolor", "#d62728")],
            },
        ]
    }


def _table(keys=(), owned=(), scheme=""):
    return {"version": 1, "scheme": scheme, "keys": list(keys), "owned": list(owned)}


def _key(key, slot, *ids):
    return {"key": key, "slot": slot, "identities": list(ids)}


def _own(gid, prop, value, panel="p1"):
    return {"panel": panel, "gid": gid, "prop": prop, "value": value}


def _case(
    name, manifest, *, scheme="okabe-ito", overrides=(), table=None, yields=(), canvas_owned=()
):
    return {
        "name": name,
        "manifest": manifest,
        "overrides": list(overrides),
        "table": table if table is not None else _table(),
        "yields": [list(y) for y in yields],
        "canvasOwned": list(canvas_owned),
        "scheme": scheme,
    }


def cases() -> list[dict]:
    ov = lambda g, p, v: {"gid": g, "prop": p, "value": v}  # noqa: E731
    return [
        _case("named_unlabeled_scatter", _two_named()),
        _case(
            "existing_keys_and_neutral",
            _two_named(),
            table=_table(
                [_key("k3", "neutral", "l1:a"), _key("k4", 0, "l1:z"), _key("k7", 1, "l1:b")]
            ),
        ),
        _case(
            "hand_edit_skipped_owned_replaced",
            _two_named(),
            overrides=[
                ov("axes_0.line_0", "color", "#123456"),
                ov("axes_0.line_1", "color", "#AAAAAA"),
            ],
            table=_table(owned=[_own("axes_0.line_1", "color", "#aaaaaa")]),
        ),
        _case(
            "style_yields",
            _two_named(),
            overrides=[ov("axes_0.line_0", "color", "#123456")],
            yields=[("axes_0.line_0", "color")],
        ),
        # 画布没建表、插件写过（`paletteOwned`）：值还对得上的换色，改过的跳过
        _case(
            "canvas_registrations_without_a_table",
            _two_named(),
            scheme="tol.bright",
            overrides=[
                ov("axes_0.line_0", "color", "#E69F00"),
                ov("axes_0.line_1", "color", "#123456"),
            ],
            canvas_owned=[
                _own("axes_0.line_0", "color", "#e69f00"),
                _own("axes_0.line_1", "color", "#56b4e9"),
            ],
        ),
        _case(
            "table_registration_wins_over_canvas",
            _two_named(),
            overrides=[ov("axes_0.line_0", "color", "#111111")],
            table=_table(owned=[_own("axes_0.line_0", "color", "#111111")]),
            canvas_owned=[_own("axes_0.line_0", "color", "#222222")],
        ),
        _case("bar_groups", _bars_manifest()),
        _case(
            "bar_groups_series_override_removed_and_one_bar_edited",
            _bars_manifest(),
            overrides=[
                ov("axes_0.barseries_0", "facecolor", "#000000"),
                ov("axes_0.barseries_0.bar_2", "facecolor", "#010101"),
            ],
            table=_table(owned=[_own("axes_0.barseries_0", "facecolor", "#000000")]),
        ),
        _case("violin_bodies_followers_legend", _violin()),
        _case("violin_legend_mismatch_blocked", _blocked()),
        _case(
            "broadcast_covers_edited_narrow",
            _covers(),
            overrides=[ov("axes_0.line_9", "color", "#ff0000")],
        ),
        _case(
            "too_few_colors",
            {"elements": [_line(f"axes_0.line_{i}") for i in range(4)]},
            scheme="tol.high-contrast",
        ),
        _case("no_series", {"elements": [_line("axes_0.line_0", palette_series=False)]}),
    ]


def expect(case: dict) -> dict:
    manifest, overrides = case["manifest"], case["overrides"]
    series = pp.collect_series(manifest, "p1")
    table = pp.read_table(case["table"]) or _table()
    rec = pp.reconcile(table, series)
    owned = pp.merge_owned(rec["table"]["owned"], case["canvasOwned"])
    yields = {tuple(y) for y in case["yields"]}
    palette = palettes.palette(case["scheme"])
    plan = pp.plan_palette(
        {**rec["table"], "owned": owned},
        palette,
        rec["groups"],
        [{"id": "p1", "overrides": overrides}],
        unlabeled=rec["unlabeled"],
        yields=lambda _p, g, pr: (g, pr) in yields,
        covers=lambda _p, g, pr: pp.alias_covered(manifest, g, pr),
    )
    slots = pp.canvas_slots(rec["groups"], rec["unlabeled"])
    return {
        "series": series,
        "unidentified": pp.unidentified(manifest),
        "keys": rec["table"]["keys"],
        "slots": slots,
        "plan": plan,
        "rank": [r["palette"]["id"] for r in pc.rank_palettes(slots)],
        "initialScheme": pc.initial_scheme(slots),
    }


def render() -> str:
    doc = {"cases": [{**c, "expect": expect(c)} for c in cases()]}
    return json.dumps(doc, ensure_ascii=False, indent=1) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0])
    ap.add_argument("--check", action="store_true", help="只核对，不写；不一致退出 1")
    args = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    text = render()
    if args.check:
        return 0 if OUT.is_file() and OUT.read_text(encoding="utf-8") == text else 1
    OUT.write_text(text, encoding="utf-8", newline="\n")
    print(f"已写入 {OUT.relative_to(ROOT).as_posix()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
