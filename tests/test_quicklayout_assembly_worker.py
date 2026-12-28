"""真实 Matplotlib 的两份独立稿件。只用一个写死毫米框的协议对端。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from tavotto.engine import pool, quicklayout

DRIVER = r"""
import sys, json

sys.path[:0] = sys.argv[1:3]
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import manifest, overrides
from tavotto.engine import layoutassembly, quicklayout as q, quicklayoutfig as geometry

q.licensed = lambda: True
plt.rcParams.update({"font.size": 7, "font.family": "DejaVu Sans"})


def drawing(numbered, side=110, *, series=9):
    f = plt.figure(figsize=(side / 25.4, side / 25.4))
    for i in range(4):
        ax = f.add_axes([(10 + i % 2 * 50) / 110, (60 - i // 2 * 50) / 110, 40 / 110, 40 / 110])
        if i == 0:
            a = np.arange(36)[:, None]
            ax.imshow(np.sin(a + a.T), extent=[0, 1, 0, 1], interpolation="nearest")
            ax.set_xlim(1, 0)
        elif i == 3:
            t = np.linspace(0, 1, 200)
            for j in range(series):
                ax.plot(t, (j + 0.5 + 0.3 * np.cos(10 * t + j)) / series, lw=1.0)
        else:
            ax.plot([0, 1], [0, 1])
        ax.set(xticks=[], yticks=[])
        if numbered:
            ax.set_title(f"({chr(97 + i)}) Trial", loc="left", fontsize=8 if side == 110 else 8.5)
    state = overrides.FigState(f)
    manifest.instrument(state)

    def draw(patches):
        warnings = overrides.apply(state, patches) or []
        assert not warnings, warnings
        return dict(manifest=manifest.build_manifest(state, "S"), warnings=warnings)

    return draw


calls = []


def place(p, *, series=9, expected=None):
    assert p.get("assembly"), (p.get("round"), list(p))
    calls.append(p["round"])
    assert not any(
        x in json.dumps(p) for x in ("Trial", "source-name", "axes_0", "data_fingerprint", "sha256")
    )
    ops = []
    top = max(t["margin_mm"][1] for s in p["panels"] for t in s["assembly"]["axes"])
    reserve = p["target"]["label_h_mm"] + 0.65
    for k, sub in enumerate(p["panels"]):
        a = sub["assembly"]
        assert a["numbered"] == bool(k)
        assert a["rows"] == [["e1", "e2"], ["e3", "e4"]]
        assert [t["detail_level"] for t in a["axes"]] == [5, 1, 1, 5 if series == 9 else 4]
        assert a["axes"][-1]["readouts"] == [series, 0, 0, 0]
        assert all("trace_spacing" not in t for t in a["axes"][:-1])
        if expected is None:
            assert "trace_spacing" not in a["axes"][-1]
        else:
            assert a["axes"][-1]["trace_spacing"] == expected
            assert all(k not in json.dumps(p) for k in ("layout_traces", "members", "lines_"))
        ref = sub["ref"]
        x = 1.6 + k * 79.5
        y = 1.6 + (0 if k else reserve)
        h = 92.5 + 2 * top + (reserve if k else 0)
        w = 77.5
        ops.extend(
            [
                dict(ref=ref, op="panel.place", x=x, y=y, w=w, h=h),
                dict(ref=ref, op="figure.size", w=w, h=h),
            ]
        )
        if not k:
            ops.append(dict(ref=ref, op="label.place", x=2.1, y=2.1))
        y0 = 0.5 + top + (reserve if k else 0)
        y1 = y0 + 46.5 + (top if k else 0)
        rects = [(0.5, y0, 45), (47, y0, 30), (0.5, y1, 30), (32, y1, 45)]
        for i, (l, t, width) in enumerate(rects):
            dy = 45 + (top if i >= 2 and not k else 0)
            ops.append(
                dict(
                    ref=ref,
                    op="axes.position",
                    element_ref=f"e{i + 1}",
                    x=l / w,
                    y=t / h,
                    w=width / w,
                    h=dy / h,
                )
            )
    return dict(
        assembly=True,
        ops=ops,
        grid=dict(
            rows=1,
            cols=2,
            cells={"p1": [0, 0], "p2": [0, 1]},
            row_ratios=[1],
            col_ratios=[0.5, 0.5],
        ),
    )


def props(m):
    return {e["gid"]: e.get("data_fingerprint") for e in m["elements"] if "data_fingerprint" in e}


def boxes(m):
    return [[round(float(x), 4) for x in u.plot] for u in geometry.analyze(m).mains]


def arrange(draws, previous=None, solver=place, caps=True, *, spacing=False, corner=False):
    panels = []
    for k, d in enumerate(draws):
        old = previous["panels"][k] if previous else dict(patches=[], box=[k * 110, 0, 110, 110])
        panels.append(q.Panel(f"k{k}", f"source-name-{k}.py", old["patches"], old["box"], d))
    out = q.plan(
        panels,
        [],
        page=dict(w=160.2, h=135, margin=2),
        target="single",
        canvas="keep",
        profile={"widths_mm": {"single": 160.2}, "severity": {}},
        gap_mm=3,
        label_pt=8,
        solver=solver,
        fix_spec=False,
        pro_caps=frozenset(
            ([q.CAP_SOLO, layoutassembly.CAP] if caps else [])
            + (["layout_trace_spacing"] if spacing else [])
            + (["layout_end_corner"] if corner else [])
        ),
    )
    return out, [p.manifest for p in panels]


draws = [drawing(False), drawing(True)]
initial = [d([])["manifest"] for d in draws]
first, live = arrange(draws)
assert calls and len(calls) <= 3 and first["ok"]
assert first["labels"][0]["index"] == 0
assert q.own_letters(live[1]) == [1, 2, 3, 4]
assert all(props(a) == props(b) for a, b in zip(initial, live))
for m in live:
    dims = [((x1 - x0), (y1 - y0)) for x0, y0, x1, y1 in boxes(m)]
    assert [round(w) for w, h in dims] == [45, 30, 30, 45] and all(round(h) >= 45 for w, h in dims)
calls.clear()
again, second = arrange(draws, first)
assert calls and again["unchanged"]
assert first["labels"] == again["labels"]
assert first["grid"] == again["grid"]
assert list(map(boxes, live)) == list(map(boxes, second))
for k, d in enumerate(draws):
    replay = drawing(bool(k))(first["panels"][k]["patches"])["manifest"]
    assert boxes(replay) == boxes(live[k])
    assert props(replay) == props(initial[k])
    assert boxes(d([])["manifest"]) == boxes(initial[k])


# 大稿会先按字号等比缩小，再重新放置。首次缩小后清单的毫米量已舍入，
# 复点时却能拿到未舍入的脚本比例。两次发给求解器的原稿量必须逐项相同。
seen = []


def capture(payload):
    if payload.get("assembly") and payload["round"] == 1:
        seen.append([[a["source_plot_mm"] for a in p["assembly"]["axes"]] for p in payload["panels"]])
    return place(payload)


with plt.rc_context({"font.size": 8.5}):
    large = [drawing(False, 250.234), drawing(True, 250.234)]
    adjusted, _ = arrange(large, solver=capture)
    repeated, _ = arrange(large, adjusted, solver=capture)
    assert repeated["unchanged"]
    assert len(seen) == 2 and seen[0][1][0][0] < 90, seen
    assert seen[0] == seen[1], seen


# 宿主收到计算能力声明后，才把完整测得的曲线分档加到联合请求。
# 两张独立稿件重画、重试和复点，原始间距不应随新框变化。
def with_spacing(enabled):
    def observe(p):
        return place(p, series=7, expected=hint if enabled else None)

    pair = [drawing(False, series=7), drawing(True, series=7)]
    original = [d([])["manifest"] for d in pair]
    hint = next(e for e in original[0]["elements"] if e["gid"] == "axes_3")["layout_traces"]["spacing"]
    assert 1 <= hint[0] <= 64 and 1 <= hint[1] <= 64 and hint[2] == 10 and 0 < hint[3] <= 64
    calls.clear()
    a, fresh = arrange(pair, solver=observe, spacing=enabled)
    assert calls and a["ok"]
    calls.clear()
    b, newer = arrange(pair, a, solver=observe, spacing=enabled)
    assert calls and b["unchanged"]
    assert list(map(props, original)) == list(map(props, newer))
    assert list(map(boxes, fresh)) == list(map(boxes, newer))
    return list(map(boxes, fresh))


assert with_spacing(True) == with_spacing(False)


# 组件只排外框时，内部排版第一次收到的就应当是整页占位后的字母。
# 反向放置两张都有序号的稿件，前十二个字母已被其它画布对象占用。
def backwards(payload):
    assert not payload.get("assembly")
    ops = []
    for k, p in enumerate(payload["panels"]):
        ref = p["ref"]
        x = 1.6 + (1 - k) * 79.5
        ops.extend(
            [
                dict(ref=ref, op="panel.place", x=x, y=1.6, w=77.5, h=77.5),
                dict(ref=ref, op="figure.size", w=77.5, h=77.5),
            ]
        )
    return dict(
        ops=ops,
        grid=dict(
            rows=1, cols=2, cells={"p1": [0, 1], "p2": [0, 0]},
            col_ratios=[0.5, 0.5], row_ratios=[1],
        ),
    )


def verify_numbers():
    panels = [
        q.Panel(f"k{k}", "study.py", [], [k * 110, 0, 110, 110], drawing(True, series=7))
        for k in range(2)
    ]
    seen = []

    def inside(panels, *_args, **_kw):
        seen.append([q.own_letters(p.manifest) for p in panels])
        return False

    real = q._tidy_insides
    q._tidy_insides = inside
    try:
        result = q.plan(
            panels, [], page=dict(w=160.2, h=135, margin=2), target="single", canvas="keep",
            profile={"widths_mm": {"single": 160.2}, "severity": {}},
            gap_mm=3, label_pt=8, solver=backwards, figure_solver=backwards, fix_spec=False,
            pro_caps=frozenset([q.CAP_SOLO]), taken=set(range(12)),
        )
        assert result["ok"]
        assert seen and seen[0] == [[16, 17, 18, 19], [12, 13, 14, 15]], seen
        assert all(item == seen[0] for item in seen)
        assert seen[0] == [q.own_letters(p.manifest) for p in panels]
    finally:
        q._tidy_insides = real


verify_numbers()


class OldRoute(Exception):
    pass


def check_column(n, enabled):
    def observe(payload):
        assert payload.get("assembly") and len(payload["panels"]) == n
        expected = {"canvas", "height_limit_mm"}
        if enabled and n == 3:
            expected.add("end_corner")
            assert payload["arrange"]["end_corner"] is True
        assert set(payload["arrange"]) == expected
        assert all(
            "trace_spacing" not in axis
            for s in payload["panels"] for axis in s["assembly"]["axes"]
        )
        raise OldRoute

    try:
        arrange([drawing(False, series=7) for _ in range(n)], solver=observe, corner=enabled)
    except OldRoute:
        return
    raise AssertionError("expected assembly negotiation")


for n, enabled in [(3, False), (3, True), (2, True)]:
    check_column(n, enabled)


def legacy(payload):
    assert "assembly" not in payload
    assert all("assembly" not in p for p in payload["panels"])
    raise OldRoute


def reject(payload):
    if payload.get("assembly"):
        r = place(payload)
        # 数量合法，但普通小图的下沿比另一幅缩进去一截。
        op = next(e for e in r["ops"] if e.get("element_ref") == "e2")
        op["h"] -= 0.02
        return r
    # 旧途径读取的须是原稿，不能沿用被否决的高度或标题。
    for p in payload["panels"]:
        assert p["size_mm"] == [110, 110]
    return legacy(payload)


for fn, enabled, spacing in [(legacy, False, False), (legacy, False, True), (reject, True, False)]:
    try:
        arrange(draws, solver=fn, caps=enabled, spacing=spacing)
    except OldRoute:
        pass
    else:
        raise AssertionError("expected fallback")
print(json.dumps(dict(grid=first["grid"], calls=calls)))
"""


def test_separate_worker_assembles_then_replays_and_restores_both_scripts():
    try:
        python = pool.find_worker_python()
    except Exception:
        pytest.skip("no worker Python with Matplotlib")
    engine = Path(quicklayout.__file__).resolve().parent
    result = subprocess.run(
        [python, "-c", DRIVER, str(engine), str(engine.parents[1])],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
    )
    assert result.returncode == 0, result.stderr[-2400:]
    data = json.loads(result.stdout)
    assert data["grid"]["cells"] == {"k0": [0, 0], "k1": [0, 1]}
    assert data["calls"]
