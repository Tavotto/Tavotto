"""一键排版格子版的宿主侧（ADR 0199 2026-12-29 修订）。组件是闭源的：这里用一个最小的摆法顶替它，
只验宿主自己的事——如实报、校验回包、真渲染、核验、缓存与取消、旧路径不受影响。"""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from tavotto.engine import (
    figcapture,
    pool as engine_pool,
    profiles,
    prohost,
    quicklayout,
    quicklayoutgrid as grid,
)


# ---------------------------------------------------------------------------
# 可用性：任何一项不满足都是 False（前端照旧走原来的按钮）
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("licensed", "caps", "want"),
    [
        (True, {"layout_grid"}, True),
        (True, {"layout_solo"}, False),
        (True, set(), False),
        (False, {"layout_grid"}, False),
    ],
)
def test_available_needs_license_and_capability(monkeypatch, licensed, caps, want):
    monkeypatch.setattr(quicklayout, "licensed", lambda: licensed)
    monkeypatch.setattr(prohost, "caps", lambda _f: frozenset(caps))
    assert grid.available() is want


def test_available_is_false_when_component_is_gone(monkeypatch):
    def gone(_f):
        raise prohost.ProUnavailable("missing")

    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    monkeypatch.setattr(prohost, "caps", gone)
    assert grid.available() is False


def test_old_component_payload_ignores_the_new_manifest_field():
    """旧路径发给组件的请求不因清单多了 `layout_shape` 而变一个字节。"""
    axes = {"gid": "axes_0", "role": "axes", "bbox": [0.15, 0.1, 0.8, 0.75], "editable": []}
    fig = {"gid": "figure", "role": "figure", "bbox": [0, 0, 1, 1], "ink_bbox": [0, 0, 1, 1]}
    old = {"size_mm": [80.0, 60.0], "elements": [fig, axes]}
    new = {"size_mm": [80.0, 60.0], "elements": [fig, {**axes, "layout_shape": {"image": "data"}}]}

    def sent(m):
        p = quicklayout.Panel("k", "k.pdf", [], [0, 0, 80, 60], lambda _p: {})
        p.manifest, p.size_mm = m, [80.0, 60.0]
        return json.dumps(quicklayout._panel_input("p1", p), sort_keys=True)

    assert sent(old) == sent(new)


# ---------------------------------------------------------------------------
# 量：没把握当锁定，拆不开当整块
# ---------------------------------------------------------------------------
def test_only_the_layouts_own_auto_is_removed():
    patches = [
        {"gid": "axes_0", "prop": "aspect", "value": "auto"},  # 排版加的
        {"gid": "axes_1", "prop": "aspect", "value": "auto"},  # 用户自己选的
        {"gid": "axes_2", "prop": "aspect", "value": 2.0},  # 排版记过、用户又改了值
        {"gid": "axes_0", "prop": "xlim", "value": [0, 1]},
    ]
    kept, users = grid.split_layout_aspects(patches, ["axes_0", "axes_2"])
    assert kept == patches[1:]
    assert users == {"axes_2"}


RECORDER = """
import json, matplotlib
matplotlib.use("Agg")
import matplotlib.axes as maxes, matplotlib.pyplot as plt, numpy as np
import figcapture, manifest  # worker 侧的平铺导入
assert manifest._ASPECT_EXPLICIT_ATTR == figcapture.ASPECT_EXPLICIT_ATTR
figcapture.install_aspect_capture(maxes)
img, rgb = np.arange(12.0).reshape(3, 4), np.zeros((3, 4, 3))
def shape(draw):
    fig, ax = plt.subplots()
    draw(ax)
    fig.canvas.draw()
    return manifest._layout_shape(ax)
print(json.dumps({
    "plain": shape(lambda a: a.plot([0, 1])),
    "imshow": shape(lambda a: a.imshow(img)),
    "imshow_equal": shape(lambda a: a.imshow(img, aspect="equal")),
    "photo_rgb": shape(lambda a: a.imshow(rgb)),
    "photo_gray": shape(lambda a: a.imshow(img, cmap="gray")),
    "photo_no_ticks": shape(lambda a: (a.imshow(img), a.axis("off"))),
    "script_equal": shape(lambda a: (a.plot([0, 1]), a.set_aspect("equal"))),
    "matshow": shape(lambda a: a.matshow(img)),
}))
"""


def test_what_the_script_wrote_is_told_apart_from_library_defaults():
    out = subprocess.run(
        [sys.executable, "-c", RECORDER],
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
        env={**os.environ, "PYTHONPATH": str(engine_pool.WORKER_PY.parent)},
    )
    got = json.loads(out.stdout.strip().splitlines()[-1])
    assert got["plain"] is None
    assert got["imshow"]["explicit"] is False and got["imshow"]["image"] == "data"
    assert got["imshow_equal"]["explicit"] is True
    assert got["matshow"]["explicit"] is False
    assert got["script_equal"]["explicit"] is True
    assert got["photo_rgb"]["image"] == got["photo_gray"]["image"] == "photo"
    assert got["photo_no_ticks"]["image"] == "photo"


def _axes(gid, bbox, **extra):
    return {"gid": gid, "role": "axes", "bbox": bbox, "editable": [], **extra}


def test_weak_photo_follows_its_data_siblings():
    weak = {"image": "photo", "weak": True, "cmap": "viridis"}
    data = {"image": "data", "cmap": "viridis"}

    def images(second):
        m = {
            "size_mm": [100.0, 40.0],
            "elements": [
                _axes("axes_0", [0.1, 0.1, 0.35, 0.8], layout_shape=weak),
                _axes("axes_1", [0.55, 0.1, 0.35, 0.8], layout_shape=second),
            ],
        }
        return [f.entry["image"] for f in grid.measure(m)]

    assert images(data) == ["data", "data"]
    assert images({"image": "data", "cmap": "magma"}) == ["photo", "data"]


@pytest.mark.parametrize(
    "extra",
    [
        {"gid": "fig.text_0", "role": "text", "bbox": [0.4, 0.0, 0.2, 0.05], "editable": []},
        {"gid": "fig.legend", "role": "legend", "bbox": [0.4, 0.9, 0.2, 0.08], "editable": []},
    ],
)
def test_figure_level_things_make_the_figure_one_block(extra):
    elements = [
        _axes("axes_0", [0.1, 0.2, 0.35, 0.6]),
        _axes("axes_1", [0.55, 0.2, 0.35, 0.6]),
    ]
    m = {"size_mm": [100.0, 50.0], "elements": elements}
    assert [f.entry["block"] for f in grid.measure(m)] == [False, False]
    (only,) = grid.measure({**m, "elements": [*elements, extra]})
    assert only.entry["block"] is True and only.entry["aspect"] == 2.0


def test_projected_axes_make_the_figure_one_block():
    m = {
        "size_mm": [60.0, 60.0],
        "elements": [_axes("axes_0", [0.1, 0.1, 0.8, 0.8], layout_shape={"projected": True})],
    }
    assert grid.measure(m)[0].entry["block"] is True


# ---------------------------------------------------------------------------
# 端到端：真 worker 渲染，最小摆法顶替组件
# ---------------------------------------------------------------------------
SCRIPT = """
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from pathlib import Path


def main():
    fig, ax = plt.subplots(figsize=(3.2, 2.4))
    ax.plot([0, 1, 2], [0, 1, 4])
    ax.set_xlabel("Time (s)")
    ax.set_ylabel("Signal")
    fig.savefig(Path(__file__).parent / "Line.pdf")


if __name__ == "__main__":
    main()
"""


@pytest.fixture
def worker(tmp_path):
    figs = tmp_path / "figures"
    figs.mkdir()
    (figs / "fig.py").write_text(SCRIPT, encoding="utf-8")
    log = open(tmp_path / "worker.log", "w", encoding="utf-8")  # noqa: SIM115 — 跟着进程活
    proc = subprocess.Popen(
        [sys.executable, str(engine_pool.WORKER_PY), "--script", str(figs / "fig.py"),
         "--figures-dir", str(figs), "--out-dir", str(tmp_path / "out"),
         "--sandbox", str(tmp_path / "sandbox"), "--entry", "main"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, text=True, encoding="utf-8",
    )  # fmt: skip
    log.close()

    def rpc(obj):
        proc.stdin.write(json.dumps(obj) + "\n")
        proc.stdin.flush()
        got = json.loads(proc.stdout.readline())
        assert got.get("ok"), got
        return got

    rpc({"cmd": "build"})
    calls: list = []

    def render(patches):
        calls.append(list(patches))
        got = rpc({"cmd": "override", "stem": "Line", "patches": patches})
        got["svg_path"] = figcapture.usable_preview_path(tmp_path / "out", "Line", ".svg")
        return got

    render.calls = calls
    yield render
    proc.kill()
    proc.wait(timeout=10)


def _side_by_side(payload):
    """最小摆法：各图一行，绘图区同大，画板 = 绘图区 + 边距 + 序号带。"""
    ops, x, side = [], 1.5, 30.0
    for panel in payload["panels"]:
        (plot,) = panel["plots"]
        left, top, right, bottom = plot["margins"]
        top += 4.0
        fw, fh = left + side + right, top + side + bottom
        ref = panel["ref"]
        ops += [
            {"op": "panel.place", "ref": ref, "x": x, "y": 1.5, "w": fw, "h": fh},
            {"op": "figure.size", "ref": ref, "w": fw, "h": fh},
            {"op": "axes.position", "ref": ref, "element_ref": plot["ref"],
             "x": left / fw, "y": top / fh, "w": side / fw, "h": side / fh},
            {"op": "label.place", "ref": ref, "x": x, "y": 1.5},
        ]  # fmt: skip
        x += fw + 3.0
    candidate = {
        "id": "g1", "name_code": "one_row", "recommended": True, "renumber": False,
        "page": {"w": x, "h": 60.0}, "columns": len(payload["panels"]), "rows": 1,
        "blank": 0.0, "ops": ops, "order": [p["ref"] for p in payload["panels"]],
    }  # fmt: skip
    return {"candidates": [candidate], "ignored_options": [], "reason": None}


def _listed(worker, solver, project="p"):
    size = worker([])["manifest"]["size_mm"]
    panels = [
        quicklayout.Panel(k, f"{k}.pdf", [], [i * 90.0, 0.0, *size], worker)
        for i, k in enumerate(("a", "b"))
    ]
    job = grid.open_job(project)
    out = grid.list_candidates(
        job, panels, [], page={"w": 180.0, "h": 120.0, "margin": 0.0}, target="double",
        gap_mm=3.0, profile=profiles.load(), solver=solver,
    )  # fmt: skip
    return job, out


def test_candidate_is_rendered_checked_cached_and_repeatable(worker, monkeypatch):
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    job, out = _listed(worker, _side_by_side)
    try:
        assert [c["name_code"] for c in out["candidates"]] == ["one_row"]
        assert "ops" not in out["candidates"][0]
        first = grid.preview(
            job, "g1", {"a": worker, "b": worker}, label_pt=8, solver=_side_by_side
        )
        renders = len(worker.calls)
        again = grid.preview(
            job, "g1", {"a": worker, "b": worker}, label_pt=8, solver=_side_by_side
        )
        assert again == first
        assert len(worker.calls) == renders  # 同一张图同一份覆盖只渲染一次
        result = first["result"]
        assert [p["key"] for p in result["panels"]] == ["a", "b"]
        assert [p["layout_aspects"] for p in result["panels"]] == [[], []]
        assert [x["key"] for x in result["labels"]] == ["a", "b"]
    finally:
        grid.close_job(job.id, "p")


def test_candidate_that_overlaps_is_not_handed_out(worker, monkeypatch):
    """反证：同一套流程，把第二张摆到第一张上面，就过不了核验。"""
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)

    def stacked(payload):
        got = _side_by_side(payload)
        for op in got["candidates"][0]["ops"]:
            if op["op"] in ("panel.place", "label.place"):
                op["x"] = 1.5
        return got

    job, _out = _listed(worker, stacked)
    try:
        with pytest.raises(quicklayout.QuickLayoutError) as exc:
            grid.preview(job, "g1", {"a": worker, "b": worker}, label_pt=8, solver=stacked)
        assert exc.value.code == "not_converged"
    finally:
        grid.close_job(job.id, "p")


@pytest.mark.parametrize(
    "bad",
    [
        {"op": "figure.delete", "ref": "o1"},
        {"op": "axes.aspect", "ref": "o1", "element_ref": "a1", "value": "auto"},  # 没锁比例
        {"op": "axes.position", "ref": "o1", "element_ref": "zz", "x": 0, "y": 0, "w": 1, "h": 1},
        {"op": "figure.size", "ref": "o1", "w": float("nan"), "h": 50},
    ],
)
def test_one_bad_op_voids_the_candidate(worker, monkeypatch, bad):
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)

    def solver(payload):
        got = _side_by_side(payload)
        got["candidates"][0]["ops"].append(bad)
        return got

    job, _out = _listed(worker, solver)
    try:
        with pytest.raises(quicklayout.QuickLayoutError) as exc:
            grid.preview(job, "g1", {"a": worker, "b": worker}, label_pt=8, solver=solver)
        assert exc.value.code == "invalid_plan"
    finally:
        grid.close_job(job.id, "p")


def test_new_job_of_the_same_project_voids_the_old_one():
    first = grid.open_job("p1")
    other = grid.open_job("p2")
    second = grid.open_job("p1")
    try:
        assert first.cancelled.is_set() and not other.cancelled.is_set()
        with pytest.raises(quicklayout.QuickLayoutError) as exc:
            grid.get_job(first.id, "p1")
        assert exc.value.code == "expired"
        with pytest.raises(quicklayout.QuickLayoutError):
            grid.get_job(second.id, "p2")  # 别的项目拿不到
    finally:
        grid.close_job(second.id, "p1")
        grid.close_job(other.id, "p2")


# ---------------------------------------------------------------------------
# 路由
# ---------------------------------------------------------------------------
def test_routes_list_preview_cancel(worker, monkeypatch, tmp_path):
    from types import SimpleNamespace

    from tavotto import app as m

    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    monkeypatch.setattr(m, "_specfix_profile", lambda _id: "safe")
    monkeypatch.setattr(m, "_require_route_unchanged", lambda _id: None)
    monkeypatch.setattr(m, "_retire_hot_worker", lambda _w: True)
    path = worker([])["svg_path"]
    handle = SimpleNamespace(svg_path=lambda _stem: path)
    monkeypatch.setattr(m, "_engine_worker", lambda rel, **_k: (handle, "s"))

    def attempt(rel, wk, st, do, **_k):
        seen: list = []
        do(SimpleNamespace(override=lambda _stem, patches, *_a: seen.append(patches)), "s")
        return wk, st, worker(seen[0])

    monkeypatch.setattr(m, "_engine_attempt", attempt)
    monkeypatch.setattr(prohost, "call", lambda _cmd, payload, **_k: _side_by_side(payload))
    size = worker([])["manifest"]["size_mm"]
    b0 = [{"gid": "axes_0", "prop": "xlabel", "value": "t"}]
    body = {
        "panels": [
            {"key": k, "id": f"{k}.pdf", "patches": b0, "box": [i * 90, 0, *size]}
            for i, k in enumerate(("a", "b"))
        ],
        "page": {"w": 180, "h": 120},
        "profile": profiles.load(),
        "target": "double",
    }
    m.open_project(str(tmp_path / "figures"))
    client = m.app.test_client()
    listed = client.post("/api/pro/quick-layout/grid", json=body).get_json()
    assert listed.get("ok"), listed
    assert worker.calls[-1] == b0  # 列完候选，图回到发请求时的样子
    url = f"/api/pro/quick-layout/grid/{listed['job']}"
    got = client.post(f"{url}/candidates/g1", json={"label_pt": 8}).get_json()
    assert got["ok"], got
    assert worker.calls[-1] == b0 and got["result"]["replay_required"] is False
    assert client.delete(url).get_json() == {"ok": True}
    assert client.post(f"{url}/candidates/g1", json={}).get_json() == {
        "ok": False,
        "code": "expired",
    }
