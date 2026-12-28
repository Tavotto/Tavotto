"""质量闸端到端：真的 `plan` / `plan_figure` + 出故障的假组件，只坏现行解法那一遍。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from tavotto.engine import pool, prohost, quicklayout as q
from test_quicklayout import _grid_solver, _shrinking
from test_quicklayout_assembly_worker import DRIVER as ASSEMBLY_DRIVER
from test_quicklayout_figure import IDENTITY_SOLVER, needs_worker

SRC = Path(__file__).resolve().parent.parent / "src"


def _edit(change):
    def fault(reply):
        change(reply)
        return reply

    return fault


def _raise(code):
    def fault(_reply):
        raise prohost.ProUnavailable(code)

    return fault


#: 组件这一遍怎么坏：崩、超时、回执缺字段、类型不对
FAULTS = {
    "crashed": _raise("crashed"),
    "timeout": _raise("timeout"),
    "bad_request": _raise("bad_request"),
    "empty": lambda _: {},
    "no_grid": _edit(lambda r: r.pop("grid")),
    "ops_missing_one": _edit(lambda r: r["ops"].pop(0)),
    "ops_int": _edit(lambda r: r.update(ops=3)),
    "op_name_list": _edit(lambda r: r["ops"][0].update(op=["panel.place"])),
    "ref_list": _edit(lambda r: r["ops"][0].update(ref=["p1"])),
    "cells_list": _edit(lambda r: r["grid"].update(cells=[1, 2])),
    "cell_short": _edit(lambda r: r["grid"].update(cells={k: [] for k in r["grid"]["cells"]})),
    "spans_list": _edit(lambda r: r["grid"].update(spans=[1])),
    "rows_text": _edit(lambda r: r["grid"].update(rows="x")),
}


def _solve_pair(monkeypatch, fault):
    """两张假图走 `guarded(plan)`。返回（结果, 各图, 旧路径单独跑的结果）。"""
    current = {}

    def call(_cmd, payload, **_kw):
        reply = _grid_solver(json.loads(json.dumps(payload)))
        return fault(reply) if fault and current["new"] else reply

    monkeypatch.setattr(q, "licensed", lambda: True)
    monkeypatch.setattr(q, "target_width", lambda *_a: 150.0)
    monkeypatch.setattr(prohost, "call", call)
    monkeypatch.setattr(prohost, "caps", lambda _f: frozenset({q.CAP_SOLO}))
    monkeypatch.setattr(prohost, "pro_api", lambda _f: 2)

    def solve(panels, caps):
        current["new"] = q.CAP_SOLO in caps
        return q.plan(
            panels,
            [],
            page={"w": 150.0, "h": 200.0, "margin": 0},
            target="double",
            gap_mm=3,
            profile={},
            label_pt=9,
            fix_spec=False,
            pro_caps=caps,
        )

    def pair():
        return [_shrinking(k, lambda *_: 0.0)[0] for k in "ab"]

    alone = solve(pair(), q.BASELINE_CAPS)
    panels = pair()
    return q.guarded(panels, solve), panels, alone


@pytest.mark.parametrize("name", FAULTS)
def test_a_broken_component_reply_ends_in_the_old_layout(monkeypatch, name):
    out, panels, alone = _solve_pair(monkeypatch, FAULTS[name])
    # 网格只管分隔线：缺了它现行解法照样排得成，结果里如实没有网格
    if not (name in ("no_grid", "rows_text") and out["grid"] is None):
        assert out == alone
    for p, e in zip(panels, out["panels"], strict=True):
        assert p.patches == e["patches"]
        size = next(x["value"] for x in e["patches"] if x["prop"] == "size_mm")
        assert p.manifest["size_mm"] == size


def test_both_passes_broken_reports_the_current_error(monkeypatch):
    def call(*_a, **_kw):
        raise prohost.ProUnavailable("crashed")

    monkeypatch.setattr(q, "licensed", lambda: True)
    monkeypatch.setattr(prohost, "call", call)
    monkeypatch.setattr(prohost, "caps", lambda _f: frozenset({q.CAP_SOLO}))

    def solve(panels, caps):
        return q.plan(
            panels, [], page={"w": 150.0, "h": 200.0}, target="double", gap_mm=3,
            profile={}, label_pt=9, fix_spec=False, pro_caps=caps,
        )  # fmt: skip

    with pytest.raises(q.QuickLayoutError, match="unavailable"):
        q.guarded([_shrinking(k, lambda *_: 0.0)[0] for k in "ab"], solve)


def test_the_first_pass_does_not_leak_its_memory_into_the_second(monkeypatch):
    seen = []

    def solve(panels, caps):
        p = panels[0]
        seen.append((set(p.legend_failed), set(p.legend_cols), set(p.legend_over)))
        p.legend_failed.add("tried")
        p.legend_cols.add("legend")
        p.legend_over.add("legend")
        raise q.QuickLayoutError("not_converged")

    with pytest.raises(q.QuickLayoutError):
        q.guarded([_shrinking("a", lambda *_: 0.0)[0]], solve, frozenset({q.CAP_SOLO}))
    assert seen == [(set(), set(), set())] * 2


def test_a_broken_old_pass_does_not_discard_a_good_result():
    def solve(panels, caps):
        if q.CAP_SOLO not in caps:
            raise TypeError("bad reply")
        panels[0].render([])
        return {"page": {"w": 150.0, "h": 50.0}, "panels": [dict(key="a", patches=[], box=[0] * 4)]}

    out = q.guarded([_shrinking("a", lambda *_: 0.0)[0]], solve, frozenset({q.CAP_SOLO}))
    assert out["page"]["h"] == 50.0


# ---------------------------------------------------------------------------
# 图内排版与联合排版：真的 matplotlib 图，在 worker 解释器里整段跑
# ---------------------------------------------------------------------------
BROKEN = r"""
from tavotto.engine import prohost

q.licensed = lambda: True
prohost.pro_api = lambda _f: 2
now = {}


def fail(code):
    def f(_reply):
        raise prohost.ProUnavailable(code)
    return f


def edit(change):
    def f(reply):
        change(reply)
        return reply
    return f


FAULTS = {
    "crashed": fail("crashed"),
    "timeout": fail("timeout"),
    "empty": lambda _: {},
    "ops_missing_one": edit(lambda r: r["ops"].pop(0)),
    "ops_int": edit(lambda r: r.update(ops=3)),
    "op_name_list": edit(lambda r: r["ops"][0].update(op=["figure.size"])),
    "element_ref_list": edit(lambda r: [o.update(element_ref=["e1"]) for o in r["ops"]]),
    "notes_int": edit(lambda r: r.update(notes=3)),
    "cells_list": edit(lambda r: r["grid"].update(cells=[1, 2])),
}
"""

FIGURE_CASE = r"""
import json, sys
sys.path[:0] = sys.argv[1:3]
import logging; logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
import manifest, overrides
from tavotto.engine import quicklayout as q
exec(sys.argv[3])
exec(sys.argv[4])


def panel():
    fig = plt.figure(figsize=(80 / 25.4, 50 / 25.4))
    for x in (0.16, 0.64):
        ax = fig.add_axes([x, 0.2, 0.3, 0.55]); ax.plot([0, 1], [0, 1])
        ax.set_xticks([0, 1]); ax.set_yticks([0, 1])
    state = overrides.FigState(fig); manifest.instrument(state)

    def draw(patches):
        warnings = overrides.apply(state, patches) or []
        return {"manifest": manifest.build_manifest(state, "S"), "warnings": warnings}

    return q.Panel("k", "s.py", [], [0, 0, 80, 50], draw)


def solve(panels, caps):
    now["new"] = q.CAP_SOLO in caps
    return q.plan_figure(
        panels[0], page={"w": 210, "h": 297, "margin": 0}, target="single",
        profile={"widths_mm": {"single": 80.0}, "severity": {}},
        label_pt=8, fix_spec=False, pro_caps=caps,
    )


prohost.caps = lambda _f: frozenset({q.CAP_SOLO})
got = {}
for name, fault in FAULTS.items():
    if name == "cells_list":
        continue

    def call(_cmd, payload, **_kw):
        reply = solver(json.loads(json.dumps(payload)))
        return fault(reply) if now["new"] else reply

    prohost.call = call
    try:
        alone = solve([panel()], q.BASELINE_CAPS)
        p = panel()
        out = q.guarded([p], solve)
        got[name] = "old" if out == alone and p.patches == out["panels"][0]["patches"] else "differs"
    except Exception as exc:
        got[name] = f"{type(exc).__name__}: {exc}"
print(json.dumps(got))
"""

ASSEMBLY_CASE = r"""
exec(sys.argv[3])


def side_by_side(payload):
    ops = []
    for k, p in enumerate(payload["panels"]):
        ref = p["ref"]
        x = 1.6 + k * 79.5
        ops += [
            dict(ref=ref, op="panel.place", x=x, y=1.6, w=77.5, h=77.5),
            dict(ref=ref, op="figure.size", w=77.5, h=77.5),
        ]
    cells = {p["ref"]: [0, k] for k, p in enumerate(payload["panels"])}
    return dict(ops=ops, grid=dict(rows=1, cols=2, cells=cells, col_ratios=[0.5, 0.5], row_ratios=[1]))


def solve(panels, caps):
    now["new"] = q.CAP_SOLO in caps
    return q.plan(
        panels, [], page=dict(w=160.2, h=135, margin=2), target="single", canvas="keep",
        profile={"widths_mm": {"single": 160.2}, "severity": {}},
        gap_mm=3, label_pt=8, fix_spec=False, pro_caps=caps,
    )


def pair():
    return [
        q.Panel(f"k{k}", f"s{k}.py", [], [k * 110, 0, 110, 110], drawing(bool(k)))
        for k in range(2)
    ]


prohost.caps = lambda _f: frozenset({q.CAP_SOLO, layoutassembly.CAP})
got = {}
for name, fault in FAULTS.items():
    if name in ("element_ref_list", "notes_int"):
        continue
    asked = []

    def call(cmd, payload, **_kw):
        if cmd != "quick_layout.plan":
            return solver(json.loads(json.dumps(payload)))
        if payload.get("assembly"):
            asked.append(name)
            reply = place(json.loads(json.dumps(payload)))
            return fault(reply)
        return side_by_side(payload)

    prohost.call = call
    try:
        alone = solve(pair(), q.BASELINE_CAPS)
        panels = pair()
        out = q.guarded(panels, solve)
        same = out == alone and all(p.patches == e["patches"] for p, e in zip(panels, out["panels"]))
        got[name] = ("old" if same else "differs") if asked else "not asked"
    except Exception as exc:
        got[name] = f"{type(exc).__name__}: {exc}"
print(json.dumps(got))
"""


def _worker(*args: str) -> dict:
    proc = subprocess.run(
        [pool.find_worker_python(), "-c", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=300,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout.strip().splitlines()[-1])


@needs_worker
def test_a_broken_reply_for_one_figure_ends_in_the_old_layout():
    got = _worker(FIGURE_CASE, str(SRC / "tavotto" / "engine"), str(SRC), BROKEN, IDENTITY_SOLVER)
    assert got == dict.fromkeys(got, "old") and len(got) == 8


@needs_worker
def test_a_broken_assembly_reply_ends_in_the_old_layout():
    definitions = ASSEMBLY_DRIVER.split("draws = [drawing(False), drawing(True)]")[0]
    engine = SRC / "tavotto" / "engine"
    got = _worker(definitions + ASSEMBLY_CASE, str(engine), str(SRC), BROKEN + IDENTITY_SOLVER)
    assert got == dict.fromkeys(got, "old") and len(got) == 7
