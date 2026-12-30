"""一键排版格子版的宿主侧（ADR 0199 2026-12-29 修订）。组件是闭源的：这里用一个最小的摆法顶替它，
只验宿主自己的事——如实报、校验回包、真渲染、核验、缓存与取消、旧路径不受影响。"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import sys
import threading
from copy import deepcopy

import pytest

from tavotto.engine import (
    figcapture,
    pool as engine_pool,
    profiles,
    prohost,
    quicklayout,
    quicklayoutfig,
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
        encoding="utf-8",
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


def test_only_a_projected_composite_is_one_block():
    m = {
        "size_mm": [60.0, 60.0],
        "elements": [_axes("axes_0", [0.1, 0.1, 0.8, 0.8], layout_shape={"projected": True})],
    }
    only = grid.measure(m)[0].entry  # 单个极坐标：按绘图区摆，圆保持圆
    assert only["block"] is False and only["aspect"] == 1.0 and only["explicit"] is True
    assert only["projected"] is True  # 组件据此不把整页拉成正方形
    two = {"size_mm": [120.0, 60.0], "elements": [
        _axes("axes_0", [0.05, 0.1, 0.4, 0.8], layout_shape={"projected": True}),
        _axes("axes_1", [0.55, 0.1, 0.4, 0.8]),
    ]}  # fmt: skip
    assert grid.measure(two)[0].entry["block"] is True
    flat = {"size_mm": [60.0, 60.0], "elements": [_axes("axes_0", [0.1, 0.1, 0.8, 0.8])]}
    assert "projected" not in grid.measure(flat)[0].entry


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


def _spawn(tmp_path, script):
    figs = tmp_path / "figures"
    figs.mkdir(parents=True)
    (figs / "fig.py").write_text(script, encoding="utf-8")
    log = open(tmp_path / "worker.log", "w", encoding="utf-8")  # noqa: SIM115 — 跟着进程活
    proc = subprocess.Popen(
        [sys.executable, str(engine_pool.WORKER_PY), "--script", str(figs / "fig.py"),
         "--figures-dir", str(figs), "--out-dir", str(tmp_path / "out"),
         "--sandbox", str(tmp_path / "sandbox"), "--entry", "main"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, text=True, encoding="utf-8",
    )  # fmt: skip
    log.close()
    one = threading.RLock()  # 真实的 worker 一次只接一条请求；格子版会按图并行来要

    def rpc(obj):
        with one:
            proc.stdin.write(json.dumps(obj) + "\n")
            proc.stdin.flush()
            got = json.loads(proc.stdout.readline())
        assert got.get("ok"), got
        return got

    rpc({"cmd": "build"})
    calls: list = []

    def render(patches):
        with one:
            calls.append(list(patches))
            got = rpc({"cmd": "override", "stem": "Line", "patches": patches})
            got["svg_path"] = figcapture.usable_preview_path(tmp_path / "out", "Line", ".svg")
        return got

    render.calls = calls
    render.proc = proc
    return render


@pytest.fixture
def spawn(tmp_path):
    started = []

    def make(script, name="w"):
        started.append(_spawn(tmp_path / name, script))
        return started[-1]

    yield make
    for render in started:
        render.proc.kill()
        render.proc.wait(timeout=10)


@pytest.fixture
def worker(spawn):
    return spawn(SCRIPT)


def _side_by_side(payload, side=30.0):
    """最小摆法：各图一行，绘图区同大，画板 = 绘图区 + 边距 + 序号带。"""
    ops, x = [], 1.5
    for panel in payload["panels"]:
        (plot,) = panel["plots"]
        if plot["block"]:  # 整块（含位图）：只给内容矩形，序号另给
            ref, cw = panel["ref"], side * plot["aspect"]
            fw, fh = cw + 3.0, side + 7.0
            ops += [
                {"op": "panel.place", "ref": ref, "x": x, "y": 1.5, "w": fw, "h": fh},
                {"op": "figure.size", "ref": ref, "w": fw, "h": fh},
                {"op": "axes.position", "ref": ref, "element_ref": plot["ref"],
                 "x": 1.5 / fw, "y": 5.5 / fh, "w": cw / fw, "h": side / fh},
                {"op": "label.place", "ref": ref, "x": x, "y": 1.5},
            ]  # fmt: skip
            x += fw + 3.0
            continue
        left, top, right, bottom = plot["margins"]
        top += 4.0
        across = side * (plot["aspect"] or 1.0)  # 锁了比例的照比例给
        fw, fh = left + across + right, top + side + bottom
        ref = panel["ref"]
        ops += [
            {"op": "panel.place", "ref": ref, "x": x, "y": 1.5, "w": fw, "h": fh},
            {"op": "figure.size", "ref": ref, "w": fw, "h": fh},
            {"op": "axes.position", "ref": ref, "element_ref": plot["ref"],
             "x": left / fw, "y": top / fh, "w": across / fw, "h": side / fh},
            {"op": "label.place", "ref": ref, "x": x, "y": 1.5},
        ]  # fmt: skip
        x += fw + 3.0
    candidate = {
        "id": "g1", "name_code": "one_row", "recommended": True, "renumber": False,
        "page": {"w": x, "h": max(60.0, side + 40.0)}, "columns": len(payload["panels"]), "rows": 1,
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
        first = grid.preview(job, "g1", {"a": worker, "b": worker}, solver=_side_by_side)
        renders = len(worker.calls)
        again = grid.preview(job, "g1", {"a": worker, "b": worker}, solver=_side_by_side)
        assert again == first
        assert len(worker.calls) == renders  # 同一张图同一份覆盖只渲染一次
        result = first["result"]
        assert [p["key"] for p in result["panels"]] == ["a", "b"]
        assert [p["layout_aspects"] for p in result["panels"]] == [[], []]
        assert [x["key"] for x in result["labels"]] == ["a", "b"]
    finally:
        grid.close_job(job.id, "p")
    # 关掉面板再开一次（新任务、缓存清空），同一份输入结果相同
    job, out2 = _listed(worker, _side_by_side)
    try:
        assert out2["candidates"] == out["candidates"]
        assert grid.preview(job, "g1", {"a": worker, "b": worker}, solver=_side_by_side) == first
    finally:
        grid.close_job(job.id, "p")


def _meeting(render, barrier):
    """第一次被调用时要等到另一张图也进来才往下走：按图一张一张画就会超时。"""
    waited: list = []

    def wrapped(patches):
        if not waited:
            waited.append(True)
            barrier.wait()
        return render(patches)

    return wrapped


def test_figures_of_one_candidate_are_drawn_at_the_same_time(worker, monkeypatch):
    """一张图的图例试位就要十几次真渲染，逐张画时三张窄图的排法要十几秒（2026-12-30 实测）。"""
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    job, _out = _listed(worker, _side_by_side)
    bound: list = []

    @contextlib.contextmanager
    def bind():
        bound.append(threading.get_ident())
        yield

    barrier = threading.Barrier(2, timeout=20)
    renders = {k: _meeting(worker, barrier) for k in ("a", "b")}
    try:
        got = grid.preview(job, "g1", renders, solver=_side_by_side, bind=bind)
    finally:
        grid.close_job(job.id, "p")
    assert len(set(bound)) == 2 and threading.get_ident() not in bound
    job, _out = _listed(worker, _side_by_side)
    try:  # 与不绑定、不设卡的那次结果一样
        assert grid.preview(job, "g1", {"a": worker, "b": worker}, solver=_side_by_side) == got
    finally:
        grid.close_job(job.id, "p")


def test_figures_are_put_back_at_the_same_time():
    from tavotto import app as m

    barrier = threading.Barrier(2, timeout=20)
    seen: dict = {}
    states = [{"id": i, "clean": True, "base": [i], "worker": None} for i in ("a", "b")]
    panels = [
        quicklayout.Panel(i, i, [], [0.0, 0.0, 1.0, 1.0], _meeting(
            lambda patches, i=i: seen.update({i: patches}), barrier
        ))
        for i in ("a", "b")
    ]  # fmt: skip
    assert m._quick_layout_rollback(states, panels, contextlib.nullcontext) is False
    assert seen == {"a": ["a"], "b": ["b"]} and all(s["clean"] for s in states)


def _list_two(size, renders, **kwargs):
    panels = [
        quicklayout.Panel(k, f"{k}.pdf", [], [i * 90.0, 0.0, *size], renders[k])
        for i, k in enumerate(("a", "b"))
    ]
    job = grid.open_job("p")
    try:
        out = grid.list_candidates(
            job, panels, [], page={"w": 180.0, "h": 120.0, "margin": 0.0}, target="double",
            gap_mm=3.0, profile=profiles.load(), solver=_side_by_side, **kwargs,
        )  # fmt: skip
        return {**out, "job": None}, job.payload
    finally:
        grid.close_job(job.id, "p")


def test_figures_are_measured_at_the_same_time_and_the_answer_is_unchanged(worker, monkeypatch):
    """逐张量 5 张图要 1.7 s 以上（2026-12-30 Windows 实测）：并行量，回包与求解请求逐字不变。"""
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    size = worker([])["manifest"]["size_mm"]
    one_by_one = _list_two(size, {"a": worker, "b": worker})
    barrier = threading.Barrier(2, timeout=20)
    met = {k: _meeting(worker, barrier) for k in ("a", "b")}
    together = _list_two(size, met, parallel=True, bind=contextlib.nullcontext)
    assert together == one_by_one


def test_parallel_measuring_reports_the_first_failing_figure(worker, monkeypatch):
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    size = worker([])["manifest"]["size_mm"]

    def broken(name):
        def render(_patches):
            raise RuntimeError(name)

        return render

    panels = [
        quicklayout.Panel(k, f"{k}.pdf", [], [i * 90.0, 0.0, *size], broken(k))
        for i, k in enumerate(("a", "b"))
    ]
    job = grid.open_job("p")
    try:
        with pytest.raises(RuntimeError, match="a") as caught:
            grid.list_candidates(
                job, panels, [], page={"w": 180.0, "h": 120.0, "margin": 0.0}, target="double",
                gap_mm=3.0, profile=profiles.load(), solver=_side_by_side, parallel=True,
            )  # fmt: skip
        assert caught.value.quicklayout_key == "a"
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
            grid.preview(job, "g1", {"a": worker, "b": worker}, solver=stacked)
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
            grid.preview(job, "g1", {"a": worker, "b": worker}, solver=solver)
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
        "fixed": [],
        "page_labels": [],
        "page": {"w": 180, "h": 120, "margin": 0},
        "target": "auto",
        "gap_mm": 3,
        "profile": profiles.load(),
        "label_pt": 9,
        "fix_spec": True,
        "columns": None,
        "canvas": "fit",
        "options": {"same_size": True, "group_adjacent": True, "inner_reorder": True},
    }
    figures = tmp_path / "w" / "figures"
    (figures / "photo.png").write_bytes(b"\x89PNG\r\n\x1a\n")  # 位图只看后缀与框，不解码
    body["panels"].append({"key": "c", "id": "photo.png", "patches": [], "box": [0, 90, 40, 30]})
    # R 图、没有脚本的矢量图、native 图混进来：固定不动，不起 worker，也不报错
    for i, name in enumerate(("r.pdf", "loose.pdf", "native.pdf")):
        body["panels"].append(
            {"key": name, "id": name, "patches": [], "box": [i * 50, 300, 40, 30]}
        )
    for name in ("a.pdf", "b.pdf", "r.pdf", "loose.pdf", "native.pdf"):
        (figures / name).write_bytes(b"%PDF-1.4\n")
    scripts = {"a.pdf": "fig.py", "b.pdf": "fig.py", "r.pdf": "plot.R", "native.pdf": "fig.py"}
    monkeypatch.setattr(
        m,
        "_disk_panel",
        lambda path: (path.stem, {"script": scripts[path.name]} if path.name in scripts else None),
    )
    started: list = []
    monkeypatch.setattr(
        m, "_engine_worker", lambda rel, **_k: (started.append(rel), (handle, "s"))[1]
    )
    monkeypatch.setattr(
        m, "_specfix_profile", lambda rel: "native" if rel == "native.pdf" else "safe"
    )
    m.open_project(str(figures))
    checked: list = []
    verify = grid.verify
    monkeypatch.setattr(grid, "verify", lambda *a, **k: (checked.append(a[3]), verify(*a, **k))[1])
    client = m.app.test_client()
    listed = client.post("/api/pro/quick-layout/grid", json=body).get_json()
    assert listed.get("ok"), listed
    assert worker.calls[-1] == b0  # 列完候选，图回到发请求时的样子
    url = f"/api/pro/quick-layout/grid/{listed['job']}"
    got = client.post(f"{url}/candidates/g1", json={}).get_json()
    assert got["ok"], got
    assert checked == [body["label_pt"]] and body["label_pt"] != 8
    assert worker.calls[-1] == b0 and got["result"]["replay_required"] is False
    assert [x["patches"] for x in got["result"]["panels"] if x["key"] == "c"] == [[]]
    placed = {x["key"]: x for x in got["result"]["panels"]}
    assert sorted(placed) == ["a", "b", "c"]
    # 照片保持原比例；脚本图的绘图区彼此同大
    assert placed["c"]["box"][2] / placed["c"]["box"][3] == pytest.approx(40 / 30, rel=1e-3)
    sizes = []
    for key in ("a", "b"):
        manifest = worker(placed[key]["patches"])["manifest"]
        (ax,) = [e for e in manifest["elements"] if e.get("role") == "axes"]
        sizes.append([ax["bbox"][i + 2] * manifest["size_mm"][i] for i in (0, 1)])
    assert sizes[0] == pytest.approx(sizes[1], abs=0.05)
    worker(b0)
    assert set(started) == {"a.pdf", "b.pdf"}
    assert client.delete(url).get_json() == {"ok": True}
    assert client.post(f"{url}/candidates/g1", json={}).get_json() == {
        "ok": False,
        "code": "expired",
    }


def _cold_route(monkeypatch, tmp_path, worker, names, scripts, fail, dies=False):
    """真路由 + 真 `_engine_attempt`，worker 是真渲染子进程。`env["fail"]` 时内置环境缺依赖，换到
    项目环境（打桩）后好了；同一脚本只许换一次（`projectenv.mark_attempted` 的语义）。`dies`：同一脚本
    共用的内置环境会话第一次缺依赖之后就废了（真 worker 的项目副本只许跑一次），几张图不同时撞上。"""
    from types import SimpleNamespace

    from tavotto import app as m
    from tavotto.engine import pool as engine_pool

    figures = tmp_path / "cold"
    figures.mkdir()
    for name in names:
        (figures / f"{name}.pdf").write_bytes(b"%PDF-1.4\n")
    lock = threading.Lock()
    env = {"python": "builtin", "fail": fail}
    tried: set = set()
    both = threading.Barrier(len(names), timeout=5)
    waited: set = set()
    broke: set = set()

    def handle(rel):
        python, name = env["python"], scripts[rel]

        def override(_stem, patches, *_a):
            if env["fail"] and python == "builtin":
                if dies:
                    with lock:
                        used = name in broke
                        broke.add(name)
                    if used:
                        raise engine_pool.WorkerError("copy already used", code="session_dead")
                elif rel not in waited:  # 几张图一起撞上缺依赖
                    waited.add(rel)
                    with contextlib.suppress(threading.BrokenBarrierError):
                        both.wait()
                raise engine_pool.WorkerError("no module", code="missing_dependency")
            with lock:
                return worker(patches)

        return SimpleNamespace(
            override=override,
            python=python,
            script_name=name,
            figures_dir=str(figures),
            svg_path=lambda _s: None,
            run=None,
            artifact_source=None,
        )

    def switch(_root, script, _module):
        if script in tried:
            return {"ok": False, "code": engine_pool.PROJECT_ENV_ALREADY_ATTEMPTED}
        tried.add(script)
        env["python"] = "project"
        return {"ok": True, "python": "", "module": "scipy"}

    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    monkeypatch.setattr(m, "_engine_worker", lambda rel, **_k: (handle(rel), "s"))
    monkeypatch.setattr(m, "_specfix_profile", lambda _rel: "safe")
    monkeypatch.setattr(m, "_quick_layout_redrawable", lambda _rel: True)
    monkeypatch.setattr(m, "_require_route_unchanged", lambda _id: None)
    monkeypatch.setattr(engine_pool, "try_project_env", switch)
    monkeypatch.setattr(
        engine_pool, "resolve_worker_python", lambda *_a, **_k: (env["python"], "test")
    )
    monkeypatch.setattr(prohost, "call", lambda _c, payload, **_k: _side_by_side(payload))
    m.open_project(str(figures))
    size = worker([])["manifest"]["size_mm"]
    body = {
        "panels": [
            {"key": n, "id": f"{n}.pdf", "patches": [], "box": [i * 90, 0, *size]}
            for i, n in enumerate(names)
        ],
        "page": {"w": 180, "h": 120, "margin": 0},
        "profile": profiles.load(),
        "canvas": "fit",
    }
    return m, env, body


@pytest.mark.parametrize("same_script", [False, True])
@pytest.mark.parametrize("route", ["list", "candidate", "plan"])
def test_a_missing_dependency_during_parallel_drawing_switches_environment(
    worker, monkeypatch, tmp_path, route, same_script
):
    """并行线程里没有请求上下文：换项目环境的提示回到请求线程再写，不能 500；同一脚本的两张图一起
    缺依赖时，后到的那张直接用换好的环境。"""
    from flask import g

    scripts = {"a.pdf": "a.py", "b.pdf": "a.py" if same_script else "b.py"}
    m, env, body = _cold_route(
        monkeypatch, tmp_path, worker, ["a", "b"], scripts, fail=route != "candidate"
    )
    monkeypatch.setattr(m, "_quick_layout_room", lambda _ids: True)
    seen: list = []

    def note(response):
        seen.append(g.get("environment_switched"))
        return response

    monkeypatch.setitem(m.app.after_request_funcs, None, [*m.app.after_request_funcs[None], note])
    client = m.app.test_client()
    if route == "plan":

        def plan(got, *_a, bind=None, **_k):  # 排版本身不在这里考：按路由给的方式并行画一遍
            def draw(p):
                p.manifest = p.render(p.patches)["manifest"]

            quicklayout._each(got, draw, bind)  # noqa: SLF001
            return {"ok": True, "panels": [], "labels": [], "notes": []}

        monkeypatch.setattr(quicklayout, "plan", plan)
        res = client.post("/api/pro/quick-layout/plan", json=body)
    else:
        res = client.post("/api/pro/quick-layout/grid", json=body)
    if route == "candidate":
        listed = res.get_json()
        assert listed.get("ok"), listed
        env["fail"] = True  # 列完之后才缺依赖：第二步的并行渲染撞上
        seen.clear()
        res = client.post(f"/api/pro/quick-layout/grid/{listed['job']}/candidates/g1", json={})
    got = res.get_json(silent=True) or {}
    assert res.status_code == 200 and got.get("ok"), got
    assert seen[-1] and seen[-1]["module"] == "scipy"


@pytest.mark.parametrize("parallel", [False, True])
def test_two_figures_of_one_script_survive_the_environment_switch(
    worker, monkeypatch, tmp_path, parallel
):
    """第一张缺依赖换了环境，第二张手里的会话已经废了：另取一条，第一次排版就成（真环境下原来回 render_failed）。"""
    m, _env, body = _cold_route(
        monkeypatch,
        tmp_path,
        worker,
        ["a", "b"],
        {"a.pdf": "a.py", "b.pdf": "a.py"},
        fail=True,
        dies=True,
    )
    monkeypatch.setattr(m, "_quick_layout_room", lambda _ids: parallel)
    got = m.app.test_client().post("/api/pro/quick-layout/grid", json=body).get_json()
    assert got.get("ok"), got


SIDE_EFFECT = """import os, time
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from pathlib import Path


def main():
    ctl = Path({ctl!r})
    mode = ctl.read_text() if ctl.exists() else ""
    if mode:
        with open({marks!r}, "a") as fh:
            fh.write(mode + "\\n")
    if mode == "exit":
        os._exit(3)
    if mode == "hang":
        time.sleep(15)
    if mode == "raise":
        raise ValueError("user bug")
    for stem in ("A", "B"):
        fig, ax = plt.subplots(figsize=(3.2, 2.4))
        ax.plot([0, 1], [0, 1])
        fig.savefig(Path(__file__).parent / f"{{stem}}.pdf")


if __name__ == "__main__":
    main()
"""


@pytest.mark.parametrize("mode", ["exit", "hang", "raise"])
def test_a_failed_or_stopped_script_is_run_once(monkeypatch, tmp_path, mode):
    """脚本可能有副作用、停止必须算数：两张图同出一个脚本时，出错 / 退出 / 被停止都不许自动再跑。"""
    import subprocess
    import sys
    import time

    from tavotto import app as m
    from tavotto.engine import pool as engine_pool

    for name in ("TAVOTTO_WORKER_PYTHON", "MM_WORKER_PYTHON"):
        monkeypatch.delenv(name, raising=False)
    root = tmp_path / "proj"
    root.mkdir()
    ctl, marks = tmp_path / "ctl", tmp_path / "marks"
    (root / "one.py").write_text(
        SIDE_EFFECT.format(ctl=str(ctl), marks=str(marks)), encoding="utf-8"
    )
    subprocess.run([sys.executable, str(root / "one.py")], check=True)
    ctl.write_text(mode, encoding="utf-8")
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    monkeypatch.setattr(prohost, "call", lambda _c, payload, **_k: _side_by_side(payload))
    m.open_project(str(root))
    body = {
        "panels": [
            {"key": k, "id": f"{k}.pdf", "patches": [], "box": [i * 90, 0, 81.28, 60.96]}
            for i, k in enumerate("AB")
        ],
        "page": {"w": 180, "h": 120, "margin": 0},
        "profile": profiles.load(),
        "canvas": "fit",
    }
    got: dict = {}
    request = threading.Thread(
        target=lambda: got.update(
            m.app.test_client().post("/api/pro/quick-layout/grid", json=body).get_json()
        )
    )
    request.start()
    try:
        if mode == "hang":
            deadline = time.monotonic() + 60
            while not marks.exists() and time.monotonic() < deadline:
                time.sleep(0.1)
            assert engine_pool.force_cancel("one.py", str(root.resolve()))
        request.join(120)
        assert got.get("code") == "render_failed", got
        assert marks.read_text(encoding="utf-8").split() == [mode]
    finally:
        engine_pool.shutdown_all(wait=True)


@pytest.mark.parametrize(("second", "parallel"), [("a.py", False), ("b.py", True)])
def test_only_figures_of_one_script_are_measured_one_at_a_time(
    worker, monkeypatch, tmp_path, second, parallel
):
    m, _env, body = _cold_route(
        monkeypatch, tmp_path, worker, ["a", "b"], {"a.pdf": "a.py", "b.pdf": second}, fail=False
    )
    monkeypatch.setattr(m, "_quick_layout_room", lambda _ids: True)
    real, seen = grid.list_candidates, []
    monkeypatch.setattr(
        grid,
        "list_candidates",
        lambda *a, **k: (seen.append(k["parallel"]), real(*a, **k))[1],
    )
    assert m.app.test_client().post("/api/pro/quick-layout/grid", json=body).get_json()["ok"]
    assert seen == [parallel]


def test_a_superseded_listing_keeps_the_new_jobs_seats(worker, monkeypatch, tmp_path):
    """清单还在量时改了选项：旧请求走失败路径（cancelled），撤掉的不能是新任务的席位。"""
    from tavotto.engine import pool as engine_pool

    m, _env, body = _cold_route(
        monkeypatch, tmp_path, worker, ["a", "b"], {"a.pdf": "a.py", "b.pdf": "b.py"}, fail=False
    )
    monkeypatch.setattr(engine_pool, "MAX_ALIVE", None)
    monkeypatch.delenv(engine_pool.MAX_ALIVE_ENV, raising=False)
    monkeypatch.setattr(engine_pool, "_rooms", {})
    monkeypatch.setattr(engine_pool, "_room_fits", lambda _n: True)
    owner = f"quicklayout:{m.DEFAULT_PROJECT}"
    real = grid.list_candidates
    started, newer = threading.Event(), threading.Event()
    calls, left, first = [], [], {}

    def post(into):
        into.update(m.app.test_client().post("/api/pro/quick-layout/grid", json=body).get_json())

    old = threading.Thread(target=post, args=(first,))

    def slow(job, *a, **k):
        calls.append(job)
        if len(calls) == 1:
            started.set()
            assert newer.wait(60)  # 新任务已经开了，这个任务随即自己抛 cancelled
        else:
            newer.set()
            old.join(60)
            left.append(engine_pool._rooms[owner][1] - engine_pool.time.monotonic())
        return real(job, *a, **k)

    monkeypatch.setattr(grid, "list_candidates", slow)
    old.start()
    assert started.wait(60)
    second: dict = {}
    post(second)
    assert first["code"] == "cancelled" and second["ok"], (first, second)
    assert left[0] > engine_pool.ROOM_GRACE


def test_only_the_current_job_gives_up_its_seats(worker, monkeypatch, tmp_path):
    """迟到的旧任务取消不能缩短当前任务的席位；清单失败与关项目要撤掉（ADR 0159）。"""
    from tavotto import app as m
    from tavotto.engine import pool as engine_pool

    _m, _env, body = _cold_route(
        monkeypatch, tmp_path, worker, ["a", "b"], {"a.pdf": "a.py", "b.pdf": "b.py"}, fail=False
    )
    monkeypatch.setattr(engine_pool, "MAX_ALIVE", None)
    monkeypatch.delenv(engine_pool.MAX_ALIVE_ENV, raising=False)
    monkeypatch.setattr(engine_pool, "_rooms", {})
    monkeypatch.setattr(engine_pool, "_room_fits", lambda _n: True)
    pid = m.DEFAULT_PROJECT
    owner = f"quicklayout:{pid}"
    client = m.app.test_client()

    def seconds_left():
        return engine_pool._rooms[owner][1] - engine_pool.time.monotonic()

    old = client.post("/api/pro/quick-layout/grid", json=body).get_json()
    new = client.post("/api/pro/quick-layout/grid", json=body).get_json()
    client.delete(f"/api/pro/quick-layout/grid/{old['job']}")
    assert seconds_left() > engine_pool.ROOM_GRACE
    # 没开任务就回去的请求（这里是一张可排的都没有）也不能缩短当前任务的
    assert client.post("/api/pro/quick-layout/grid", json={**body, "panels": []}).get_json()["code"]
    assert seconds_left() > engine_pool.ROOM_GRACE
    client.delete(f"/api/pro/quick-layout/grid/{new['job']}")
    assert seconds_left() <= engine_pool.ROOM_GRACE

    def boom(*_a, **_k):
        raise quicklayout.QuickLayoutError("not_converged")

    monkeypatch.setattr(grid, "list_candidates", boom)
    assert client.post("/api/pro/quick-layout/grid", json=body).get_json()["ok"] is False
    assert seconds_left() <= engine_pool.ROOM_GRACE

    engine_pool.reserve_sessions(owner, 2)
    m.close_project(pid)
    assert owner not in engine_pool._rooms


# ---------------------------------------------------------------------------
# 要靠原来排法才读得懂的组图整块走；特殊图缩小后文字收回画板里
# ---------------------------------------------------------------------------
def _script(body):
    return f"""
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from pathlib import Path


def main():
{body}
    fig.savefig(Path(__file__).parent / "Line.pdf")


if __name__ == "__main__":
    main()
"""


STACK = """    fig, (a, b) = plt.subplots(2, 1, sharex={share}, figsize=(3.2, 3.2))
    a.plot([0, 1], [0, 1])
    b.plot([0, 1], [1, 0])"""
BROKEN = """    fig, (a, b) = plt.subplots(2, 1, figsize=(3.2, 3.2))
    a.plot([0, 1], [8, 9])
    b.plot([0, 1], [0, 1])
    a.spines["bottom"].set_visible(False)
    b.spines["top"].set_visible(False)
    a.set_xticks([])"""
ABOVE = """    fig, ax = plt.subplots(figsize=(3.2, 2.8))
    ax.plot([0, 1], [0, 1], label="a rather long series name")
    ax.plot([0, 1], [1, 0], label="another long series name")
    fig.subplots_adjust(top=0.75)
    ax.legend(loc="lower center", bbox_to_anchor=(0.5, 1.02))"""


@pytest.mark.parametrize(
    ("body", "block"),
    [(STACK.format(share=True), True), (STACK.format(share=False), False), (BROKEN, True)],
)
def test_arrangements_that_carry_meaning_stay_whole(spawn, body, block):
    facts = grid.measure(spawn(_script(body))([])["manifest"])
    assert [f.entry["block"] for f in facts] == ([True] if block else [False, False])


def test_legend_above_the_plot_is_not_reported_as_beside_it(spawn):
    (fact,) = grid.measure(spawn(_script(ABOVE))([])["manifest"])
    assert "outside" not in fact.entry
    assert max(fact.entry["margins"][0], fact.entry["margins"][2]) < 20


SPECIAL = {
    "polar": """    fig = plt.figure(figsize=(3.2, 3.2))
    fig.add_subplot(projection="polar").plot(np.linspace(0, 6, 40), np.linspace(0, 6, 40))""",
    "3d": """    fig = plt.figure(figsize=(3.2, 3.0))
    ax = fig.add_subplot(projection="3d")
    ax.plot([0, 1, 2], [0, 1, 0], [0, 1, 2])
    ax.set_xlabel("x"); ax.set_ylabel("y"); ax.set_zlabel("z")""",
    "inset": """    fig, ax = plt.subplots(figsize=(3.2, 2.6))
    ax.plot([0, 1, 2], [0, 1, 4]); ax.set_ylabel("y")
    fig.add_axes([0.25, 0.55, 0.28, 0.25]).plot([0, 1], [1, 0])""",
}


@pytest.mark.parametrize("kind", sorted(SPECIAL))
def test_a_special_figure_does_not_spoil_the_batch(spawn, monkeypatch, kind):
    """特殊图自己整块走，旁边的普通图照常拆开量、照常排。"""
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    renders = {"a": spawn(_script(SPECIAL[kind]), kind), "b": spawn(SCRIPT, "line")}
    panels = [
        quicklayout.Panel(k, f"{k}.pdf", [], [i * 90.0, 0.0, *r([])["manifest"]["size_mm"]], r)
        for i, (k, r) in enumerate(renders.items())
    ]
    job = grid.open_job("p")
    try:
        grid.list_candidates(
            job, panels, [], page={"w": 180.0, "h": 120.0, "margin": 0.0}, target="double",
            gap_mm=3.0, profile=profiles.load(), solver=_side_by_side,
        )  # fmt: skip
        blocks = [pre.plots[0].entry["block"] for pre in job.prepared]
        # 插图、单个三维、单个极坐标都按一个主绘图区摆，和旁边的图比得出大小
        assert blocks == [False, False]
        got = grid.preview(job, "g1", renders, solver=_side_by_side)
        assert [p["key"] for p in got["result"]["panels"]] == ["a", "b"]
    finally:
        grid.close_job(job.id, "p")


@pytest.mark.parametrize(
    ("body", "tiles"),
    [(STACK.format(share=True), [2, 1]), (BROKEN, [2, 1])],
)
def test_a_whole_composite_reports_how_many_tiles_it_needs(spawn, body, tiles):
    (fact,) = grid.measure(spawn(_script(body))([])["manifest"])
    assert fact.entry["tiles"] == tiles
    assert 0 < fact.entry["inner"][1] < 0.5 < fact.entry["inner"][0] <= 1


# ---------------------------------------------------------------------------
# 位图：整块照片，只移动和等比缩放
# ---------------------------------------------------------------------------
def test_bitmaps_take_part_without_a_worker(monkeypatch):
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    rasters = [
        {"key": "l", "id": "l.png", "box": [0.0, 0.0, 60.0, 40.0]},
        {"key": "r", "id": "r.jpg", "box": [90.0, 0.0, 30.0, 40.0]},
    ]
    seen = []

    def solver(payload):
        seen.append(payload)
        return _side_by_side(payload)

    job = grid.open_job("p")
    try:
        grid.list_candidates(
            job, [], [], page={"w": 180.0, "h": 120.0, "margin": 0.0}, target="double",
            gap_mm=3.0, profile=profiles.load(), rasters=rasters, solver=solver,
        )  # fmt: skip
        assert [p["plots"][0]["image"] for p in seen[0]["panels"]] == ["photo", "photo"]
        result = grid.preview(job, "g1", {}, solver=solver)["result"]
        for panel, raw in zip(result["panels"], rasters, strict=True):
            assert panel["patches"] == []
            assert panel["box"][2] / panel["box"][3] == pytest.approx(
                raw["box"][2] / raw["box"][3], rel=1e-3
            )
    finally:
        grid.close_job(job.id, "p")


# ---------------------------------------------------------------------------
# 记录器：脚本的产出与不装时逐字节一致，记录失败也照常跑
# ---------------------------------------------------------------------------
UNCHANGED = """
import io, hashlib, sys, matplotlib
matplotlib.use("Agg")
matplotlib.rcParams["svg.hashsalt"] = "x"
import matplotlib.axes as maxes, matplotlib.pyplot as plt, numpy as np
mode = sys.argv[1]
if mode != "off":
    import figcapture
    figcapture.install_aspect_capture(maxes)
if mode == "broken":
    def boom(_frame):
        raise RuntimeError("observer failed")
    figcapture._aspect_caller = boom
if mode == "overridden":
    maxes.Axes.set_aspect = maxes.Axes.__mro__[0].set_aspect  # 脚本自己又换了一次
    inner = maxes.Axes.set_aspect
    maxes.Axes.set_aspect = lambda self, *a, **k: inner(self, *a, **k)
fig, axs = plt.subplots(2, 3, figsize=(8, 5))
data = np.arange(12.0).reshape(3, 4)
axs[0, 0].imshow(data)
axs[0, 1].imshow(data, aspect="auto")
axs[0, 2].matshow(data)
axs[1, 0].plot([0, 1]); axs[1, 0].set_aspect("equal")
axs[1, 1].plot([0, 1]); axs[1, 1].axis("equal")
axs[1, 2].plot([0, 1]); axs[1, 2].set_box_aspect(1)
for fmt, meta in (("png", None), ("svg", {"Date": None}), ("pdf", {"CreationDate": None})):
    out = io.BytesIO()
    fig.savefig(out, format=fmt, metadata=meta)
    print(hashlib.sha256(out.getvalue()).hexdigest())
"""


def test_recorder_never_changes_what_the_script_produces():
    def run(mode):
        return subprocess.run(
            [sys.executable, "-c", UNCHANGED, mode],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
            timeout=180,
            env={**os.environ, "PYTHONPATH": str(engine_pool.WORKER_PY.parent)},
        ).stdout.split()

    plain = run("off")
    assert len(plain) == 3
    for mode in ("on", "broken", "overridden"):
        assert run(mode) == plain, mode


# ---------------------------------------------------------------------------
# 单图标题里自带的序号：与现有排版同一套整批判断
# ---------------------------------------------------------------------------
LETTERED = """    fig, ax = plt.subplots(figsize=(3.2, 2.4))
    ax.plot([0, 1], [0, 1])
    ax.set_title("({letter}) run")"""


def _lettered(spawn, monkeypatch, solver):
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    renders = {k: spawn(_script(LETTERED.format(letter=k)), k) for k in ("a", "b", "c")}
    panels = [
        quicklayout.Panel(k, f"{k}.pdf", [], [i * 90.0, 0.0, *r([])["manifest"]["size_mm"]], r)
        for i, (k, r) in enumerate(renders.items())
    ]
    job = grid.open_job("p")
    try:
        grid.list_candidates(
            job, panels, [], page={"w": 180.0, "h": 120.0, "margin": 0.0}, target="double",
            gap_mm=3.0, profile=profiles.load(), solver=solver,
        )  # fmt: skip
        numbered = [pre.numbered for pre in job.prepared]
        return numbered, grid.preview(job, "g1", renders, solver=solver)["result"]
    finally:
        grid.close_job(job.id, "p")


def _titles(result):
    return {
        p["key"]: [x["value"] for x in p["patches"] if x["prop"] == "text"]
        for p in result["panels"]
    }


def test_lettered_titles_are_not_numbered_twice(spawn, monkeypatch):
    def solver(payload):
        got = _side_by_side(payload)
        ops = got["candidates"][0]["ops"]
        numbered = {p["ref"] for p in payload["panels"] if p["numbered"]}
        got["candidates"][0]["ops"] = [
            op for op in ops if not (op["op"] == "label.place" and op["ref"] in numbered)
        ]
        return got

    numbered, result = _lettered(spawn, monkeypatch, solver)
    assert numbered == [True, True, True] and result["labels"] == []
    assert _titles(result) == {"a": [], "b": [], "c": []}  # 顺序没变，标题一个字不改


def test_reordered_figures_get_their_title_letters_rewritten(spawn, monkeypatch):
    def solver(payload):
        got = _side_by_side(payload)
        candidate = got["candidates"][0]
        candidate["name_code"], candidate["renumber"] = "grouped", True
        candidate["order"] = [candidate["order"][i] for i in (2, 0, 1)]
        numbered = {p["ref"] for p in payload["panels"] if p["numbered"]}
        candidate["ops"] = [
            op
            for op in candidate["ops"]
            if not (op["op"] == "label.place" and op["ref"] in numbered)
        ]
        return got

    _numbered, result = _lettered(spawn, monkeypatch, solver)
    assert _titles(result) == {"c": ["(a) run"], "a": ["(b) run"], "b": ["(c) run"]}


def test_numbering_that_skipped_a_taken_letter_survives_repeated_layouts(spawn, monkeypatch):
    """固定图占着 (b)：双子图排在最前只能从 (c) 起，a 空着。之后再排，单图标题里的序号照样认得，
    不另加画布序号、一个字不改。"""
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    double = """    fig, axes = plt.subplots(1, 2, sharey=True, figsize=(4.4, 2.2))
    for ax, title in zip(axes, ("(d) left", "(e) right")):
        ax.plot([0, 1], [0, 1])
        ax.set_title(title)"""
    renders = {
        "m": spawn(_script(double), "m"),
        "a": spawn(_script(LETTERED.format(letter="a")), "a"),
        "c": spawn(_script(LETTERED.format(letter="c")), "c"),
    }

    def solver(payload):
        got = _side_by_side(payload)
        numbered = {p["ref"] for p in payload["panels"] if p["numbered"]}
        got["candidates"][0]["ops"] = [
            op
            for op in got["candidates"][0]["ops"]
            if not (op["op"] == "label.place" and op["ref"] in numbered)
        ]
        return got

    state = {
        k: ([], [i * 120.0, 0.0, *r([])["manifest"]["size_mm"]])
        for i, (k, r) in enumerate(renders.items())
    }
    fixed = [{"box": [0.0, 300.0, 40.0, 30.0], "letters": [1]}]
    seen = []
    for _ in range(3):
        panels = [
            quicklayout.Panel(k, f"{k}.pdf", patches, list(box), renders[k], patches=list(patches))
            for k, (patches, box) in state.items()
        ]
        job = grid.open_job("p")
        try:
            grid.list_candidates(
                job, panels, fixed, page={"w": 260.0, "h": 120.0, "margin": 0.0}, target="auto",
                gap_mm=3.0, profile=profiles.load(), solver=solver, taken={1},
            )  # fmt: skip
            result = grid.preview(job, "g1", renders, solver=solver)["result"]
        finally:
            grid.close_job(job.id, "p")
        assert result["labels"] == []
        state = {p["key"]: (p["patches"], p["box"]) for p in result["panels"]}
        titles = {}
        for key, (patches, _box) in state.items():
            elements = renders[key](patches)["manifest"]["elements"]
            titles[key] = sorted(
                f["value"]
                for e in elements
                if e.get("role") == "title"
                for f in e.get("editable") or []
                if f.get("prop") == "text"
            )
        seen.append(titles)
    assert seen[0] == {"m": ["(c) left", "(d) right"], "a": ["(e) run"], "c": ["(f) run"]}
    assert seen[1] == seen[0] and seen[2] == seen[0]


# ---------------------------------------------------------------------------
# 整块图撞字：只让那一张多占地方，不丢整批
# ---------------------------------------------------------------------------
def test_a_crowded_block_is_reasked_alone_and_the_batch_survives(spawn, monkeypatch):
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    renders = {"a": spawn(_script(STACK.format(share=True)), "stack"), "b": spawn(SCRIPT, "line")}
    panels = [
        quicklayout.Panel(k, f"{k}.pdf", [], [i * 90.0, 0.0, *r([])["manifest"]["size_mm"]], r)
        for i, (k, r) in enumerate(renders.items())
    ]
    asked = []

    def solver(payload):
        asked.append(payload)
        return _side_by_side(payload)

    real = grid.verify

    def verify(ordered, *args):
        level = asked[-1]["panels"][0]["plots"][0].get("crowded", 0)
        clash = [] if level >= 2 else [{"metric": "clash", "ref": "a"}]
        return real(ordered, *args) + clash

    monkeypatch.setattr(grid, "verify", verify)
    job = grid.open_job("p")
    try:
        grid.list_candidates(
            job, panels, [], page={"w": 180.0, "h": 120.0, "margin": 0.0}, target="double",
            gap_mm=3.0, profile=profiles.load(), solver=solver, taken={1},
        )  # fmt: skip
        assert asked[0]["panels"][0]["plots"][0]["natural"][0] > 0
        grid.preview(job, "g1", renders, solver=solver)
        last = asked[-1]
        assert last["options"]["columns"] == 2
        assert [p["plots"][0].get("crowded") for p in last["panels"]] == [2, None]
    finally:
        grid.close_job(job.id, "p")


def test_a_real_clash_in_a_block_is_what_triggers_the_reask(spawn, monkeypatch):
    """不顶替验收：整块图缩到刻度字真撞在一起，重问时给它大一点就过。"""
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    renders = {"a": spawn(_script(STACK.format(share=True)), "stack"), "b": spawn(SCRIPT, "line")}
    panels = [
        quicklayout.Panel(k, f"{k}.pdf", [], [i * 90.0, 0.0, *r([])["manifest"]["size_mm"]], r)
        for i, (k, r) in enumerate(renders.items())
    ]
    crowded = []

    def solver(payload):
        level = payload["panels"][0]["plots"][0].get("crowded", 0)
        crowded.append(level)
        return _side_by_side(payload, side=45.0 if level else 9.0)

    job = grid.open_job("p")
    try:
        grid.list_candidates(
            job, panels, [], page={"w": 180.0, "h": 120.0, "margin": 0.0}, target="double",
            gap_mm=3.0, profile=profiles.load(), solver=solver, taken={1},
        )  # fmt: skip
        assert grid.preview(job, "g1", renders, solver=solver)["ok"]
        assert crowded[-1] >= 1
    finally:
        grid.close_job(job.id, "p")


# ---------------------------------------------------------------------------
# 重问不许换版面、同一排法只给一次、空格只在末行行尾
# ---------------------------------------------------------------------------
def _with_layout(payload, rows, columns):
    got = _side_by_side(payload)
    got["candidates"][0]["layout"] = {
        "name_code": "one_row", "width_mm": 150, "columns": columns, "side": False,
        "order": [p["ref"] for p in payload["panels"]], "rows": rows,
    }  # fmt: skip
    return got


def test_margin_reask_keeps_the_arrangement_or_drops_the_candidate(worker, monkeypatch):
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    short = iter([True])

    def once(payload, panels, job):
        return deepcopy(payload) if next(short, False) else None

    monkeypatch.setattr(grid, "_short", once)
    asked = []

    def solver(payload):
        asked.append(payload)
        kept = "keep" in payload["options"]
        got = _with_layout(payload, [[["o1", "a1", 0, 1], ["o2", "a1", 1, 1]]], 2)
        if kept:
            got["candidates"][0]["rows"] = 2  # 组件换了排法
        return got

    job, _ = _listed(worker, solver)
    try:
        with pytest.raises(quicklayout.QuickLayoutError) as err:
            grid.preview(job, "g1", {"a": worker, "b": worker}, solver=solver)
        assert err.value.code == "not_converged"
        assert asked[-1]["options"]["keep"] == job.candidates[0]["layout"]
    finally:
        grid.close_job(job.id, "p")


def test_reask_tries_outside_first_for_legends_already_moved_out(monkeypatch):
    """轴内八个位置都压数据的图例，边距重问后不必再逐个试一遍；轴外不行仍回头试轴内。"""
    manifest = {
        "size_mm": [50.0, 40.0],
        "elements": [{"gid": "axes_0.legend", "role": "legend", "bbox": [0.2, 0.2, 0.2, 0.1],
                      "editable": [{"prop": "loc", "value": "best"},
                                   {"prop": "loc_anchor", "value": None}]}],
    }  # fmt: skip
    works: list = []
    tried: list = []

    def render(p, patches):
        tried.append({x["prop"]: x["value"] for x in patches})
        p.manifest = {**manifest, "now": dict(tried[-1])}

    def issues(man):
        now = man.get("now", {})
        where = "outside" if now.get("loc_anchor") else now.get("loc")
        return [] if where in works else [{"legend": "axes_0.legend", "kind": "data"}]

    monkeypatch.setattr(quicklayout, "_render", render)
    monkeypatch.setattr(quicklayout, "legend_issues", issues)

    def run(found, outside_first):
        works[:], tried[:] = [found], []
        p = quicklayout.Panel("a", "a.pdf", [], [0.0, 0.0, 50.0, 40.0], None)
        p.manifest = dict(manifest)
        quicklayout._fix_legends(p, outside_first=outside_first)
        return len(tried), bool(quicklayout._anchored(p.patches, "axes_0.legend"))

    inside = len(quicklayout.LEGEND_INSIDE)
    assert run("outside", set()) == (inside + 1, True)
    assert run("outside", {"axes_0.legend"}) == (1, True)
    assert run(quicklayout.LEGEND_INSIDE[0], {"axes_0.legend"})[1] is False


def test_reask_rounds_pass_on_which_legends_went_outside(worker, monkeypatch):
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    short = iter([True, True])
    monkeypatch.setattr(grid, "_short", lambda p, *_a: deepcopy(p) if next(short, False) else None)
    legend = {"gid": "axes_0.legend", "role": "legend", "bbox": [0.4, 0.4, 0.1, 0.1]}
    seen: list = []

    def fix(p, *_a, outside_first=frozenset(), **_k):
        seen.append((p.key, sorted(outside_first)))
        p.manifest = {**p.manifest, "elements": [*p.manifest["elements"], legend]}

    monkeypatch.setattr(quicklayout, "_fix_legends", fix)
    monkeypatch.setattr(quicklayout, "_anchored", lambda _patches, _gid: True)
    monkeypatch.setattr(
        grid, "_finish", lambda _j, c, *_a: {"candidate": c, "result": {"panels": []}}
    )
    monkeypatch.setattr(grid, "_once", lambda *_a: None)
    job, _ = _listed(worker, _side_by_side)
    try:
        grid.preview(job, "g1", {"a": worker, "b": worker}, solver=_side_by_side)
    finally:
        grid.close_job(job.id, "p")
    rounds = [got for key, got in seen if key == "a"]
    assert rounds == [[], ["axes_0.legend"], ["axes_0.legend"]]


def test_the_same_arrangement_is_delivered_once(worker, monkeypatch):
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)

    def solver(payload):
        got = _with_layout(payload, [[["o1", "a1", 0, 1], ["o2", "a1", 1, 1]]], 2)
        got["candidates"].append({**got["candidates"][0], "id": "g2", "name_code": "grouped"})
        return got

    job, _ = _listed(worker, solver)
    renders = {"a": worker, "b": worker}
    try:
        assert grid.preview(job, "g1", renders, solver=solver)["ok"]
        with pytest.raises(quicklayout.QuickLayoutError):
            grid.preview(job, "g2", renders, solver=solver)
        assert grid.preview(job, "g1", renders, solver=solver)["ok"]
    finally:
        grid.close_job(job.id, "p")


@pytest.mark.parametrize(
    "rows,stray",
    [
        ([[[0, 1], [1, 1]], [[0, 1]]], False),  # 末行行尾空一格
        ([[[0, 1]], [[0, 1], [1, 1]]], True),  # 中间行空格
        ([[[0, 1], [1, 1]], [[1, 1]]], True),  # 末行行首空格
    ],
)
def test_blank_cells_only_trail_the_last_row(rows, stray):
    layout = {"columns": 2, "side": False, "rows": [[["r", "p", *c] for c in r] for r in rows]}
    payload = {"panels": [{"plots": [{}]}]}
    assert grid._stray_gap({"layout": layout}, payload) is stray
    assert grid._stray_gap({"layout": layout}, {"panels": [{"plots": [{}, {}]}]}) is False


def test_rigid_figures_move_as_a_whole_and_keep_their_patches(monkeypatch):
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    turned = [{"gid": "axes_0", "prop": "xlabel", "value": "t"}]
    rasters = [
        {"key": "l", "id": "l.png", "box": [0.0, 0.0, 60.0, 40.0]},
        {"key": "r", "id": "r.pdf", "box": [90.0, 0.0, 30.0, 45.0], "patches": turned,
         "layout_aspects": ["axes_0"]},
    ]  # fmt: skip
    job = grid.open_job("p")
    try:
        grid.list_candidates(
            job, [], [], page={"w": 180.0, "h": 120.0, "margin": 0.0}, target="double",
            gap_mm=3.0, profile=profiles.load(), rasters=rasters, solver=_side_by_side,
        )  # fmt: skip
        result = grid.preview(job, "g1", {}, solver=_side_by_side)["result"]
        right = result["panels"][1]
        assert right["patches"] == turned and right["layout_aspects"] == ["axes_0"]
        assert right["box"][2] / right["box"][3] == pytest.approx(30 / 45, rel=1e-3)
        assert len(result["labels"]) == 2
    finally:
        grid.close_job(job.id, "p")


def test_only_the_listed_recommendation_is_marked_and_bigger_plots_are_not_duplicates():
    job = grid.open_job("p")
    layout = {"order": ["a"], "columns": 1, "side": False, "rows": [[["a", "p", 0, 1]]]}
    one = [{"key": "a", "box": [0, 0, 60, 40]}]
    try:
        grid._once(job, "g1", {"layout": layout}, one)
        grid._once(job, "g2", {"layout": layout}, [{"key": "a", "box": [0, 0, 80, 52]}])
        with pytest.raises(quicklayout.QuickLayoutError):
            grid._once(job, "g3", {"layout": layout}, [{"key": "a", "box": [0, 0, 61, 40.5]}])
    finally:
        grid.close_job(job.id, "p")


# ---------------------------------------------------------------------------
# 成品：字在自己的格子里，序号与标题同行时按图元判
# ---------------------------------------------------------------------------
LONG_NUMBERS = """    fig, ax = plt.subplots(figsize=(7.0, 5.0))
    ax.plot([0, 1, 2], [0.0, 0.55, 1.0], label="y")
    ax.set_ylabel("Normalised response"); ax.set_xlabel("Time (s)")
    ax.set_title("Response"); ax.legend()"""


def test_every_figure_keeps_its_ink_inside_its_own_box(spawn, monkeypatch):
    """大图缩小后刻度字变宽变多：按最终尺寸量过再重问，成品里没有伸出自己画板的字。"""
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    renders = {"a": spawn(_script(LONG_NUMBERS), "big"), "b": spawn(SCRIPT, "line")}
    panels = [
        quicklayout.Panel(k, f"{k}.pdf", [], [i * 190.0, 0.0, *r([])["manifest"]["size_mm"]], r)
        for i, (k, r) in enumerate(renders.items())
    ]
    job = grid.open_job("p")
    try:
        grid.list_candidates(
            job, panels, [], page={"w": 180.0, "h": 120.0, "margin": 0.0}, target="double",
            gap_mm=3.0, profile=profiles.load(), solver=_side_by_side,
        )  # fmt: skip
        got = grid.preview(job, "g1", renders, solver=_side_by_side)
        boxes = []
        for placed in got["result"]["panels"]:
            manifest = renders[placed["key"]](placed["patches"])["manifest"]
            w, h = manifest["size_mm"]
            assert [w, h] == pytest.approx(placed["box"][2:], abs=0.05)
            for e in manifest["elements"]:
                if e.get("role") in grid.TEXT_ROLES:
                    x, y, ew, eh = e["bbox"]
                    assert -1e-3 <= x and x + ew <= 1 + 1e-3, (placed["key"], e["gid"])
                    assert -1e-3 <= y and y + eh <= 1 + 1e-3, (placed["key"], e["gid"])
            boxes.append(placed["box"])
        first, second = sorted(boxes)
        assert first[0] + first[2] <= second[0]
    finally:
        grid.close_job(job.id, "p")


def _panel_with(title, key="a", at=0.0):
    elements = [
        {"gid": "figure", "role": "figure", "bbox": [0, 0, 1, 1], "ink_bbox": [0.05, 0.03, 0.9, 0.9]},
        {"gid": "axes_0.title", "role": "title", "bbox": title},
        {"gid": "axes_0", "role": "axes", "bbox": [0.2, 0.2, 0.7, 0.6]},
    ]  # fmt: skip
    p = quicklayout.Panel(key, f"{key}.pdf", [], [at, 0.0, 60.0, 40.0], None)
    p.manifest, p.size_mm = {"size_mm": [60.0, 40.0], "elements": elements}, [60.0, 40.0]
    return p


def test_a_label_on_the_title_row_is_judged_element_by_element():
    page = {"w": 200.0, "h": 60.0}
    mark = [{"key": "a", "x": 3.0, "y": 1.5}]
    short, long = [0.4, 0.04, 0.3, 0.1], [0.05, 0.04, 0.8, 0.1]

    def metrics(title):
        p = _panel_with(title)
        return {b["metric"] for b in grid.verify([p], {"a": {}}, mark, 8, page)}

    assert "label_overlap" not in metrics(short)  # 在墨迹外框里、但没压到任何字
    assert "label_overlap" in metrics(long)
    for title, key in ((short, "label_inline"), (long, "label_blocked")):
        p = _panel_with(title)
        got = grid._title_row(p.manifest["elements"], {"axes_0"}, 3.0, (60.0, 40.0), 8)
        assert got == {key: True}


def test_text_of_neighbouring_figures_keeps_two_millimetres():
    title = [0.0, 0.04, 1.0, 0.1]
    page = {"w": 200.0, "h": 60.0}

    def metrics(gap, gap_mm=3.0):
        pair = [_panel_with(title, "a"), _panel_with(title, "b", 60.0 + gap)]
        return {
            b["metric"] for b in grid.verify(pair, {"a": {}, "b": {}}, [], 8, page, gap_mm=gap_mm)
        }

    assert "crowding" in metrics(1.0)
    assert "crowding" not in metrics(2.5)
    assert "crowding" not in metrics(1.0, gap_mm=1.0)


@pytest.mark.parametrize(
    "labels,wide",
    [(("a", "b", "c", "d"), False), (("a very long series name " * 3,), True)],
)
def test_outside_legends_go_above_the_plot(spawn, labels, wide):
    body = f"""    fig, ax = plt.subplots(figsize=(4.2, 2.6), layout="constrained")
    for i, name in enumerate({list(labels)!r}):
        ax.plot([0, 1], [i, i + 1], label=name)
    ax.legend(loc="center left", bbox_to_anchor=(1.02, 0.5))"""
    render = spawn(_script(body))
    got = render([])
    p = quicklayout.Panel("a", "a.pdf", [], [0, 0, *got["manifest"]["size_mm"]], render)
    p.manifest, p.size_mm, p.svg_path = got["manifest"], got["manifest"]["size_mm"], got["svg_path"]
    grid._legends_above(p)
    by_gid = {e["gid"]: e["bbox"] for e in p.manifest["elements"]}
    legend, plot = by_gid["axes_0.legend"], by_gid["axes_0"]
    assert legend[1] + legend[3] <= plot[1] + 0.01
    (fact,) = grid.measure(p.manifest)
    assert "outside" not in fact.entry and ("above" in fact.entry) is wide
    if not wide:
        assert legend[2] <= plot[2] + 0.01


@pytest.mark.parametrize("own", [False, True])
def test_a_long_legend_above_the_plot_goes_in_two_rows(spawn, own):
    """五项图例排成三列两行，从上到下是图例、标题、绘图区；这一行的序号放到行顶。
    用户自己设过的间距不收紧（那就只排得下两列）。"""
    body = """    fig, ax = plt.subplots(figsize=(3.6, 2.8))
    for i in range(5):
        ax.plot([0, 1], [i, i + 1], label=f"Sample {i + 1}")
    ax.set_ylabel("Signal")
    ax.set_title("Traces")
    ax.legend(loc="center left", bbox_to_anchor=(1.02, 0.5))"""
    render = spawn(_script(body))  # 不用自动布局：绘图区像排版里一样是定死的
    base = [{"gid": "axes_0.legend", "prop": "handlelength", "value": 2.0}] if own else []
    got = render(base)
    box = [0, 0, *got["manifest"]["size_mm"]]
    p = quicklayout.Panel("a", "a.pdf", base, box, render, patches=list(base))
    p.manifest, p.size_mm, p.svg_path = got["manifest"], got["manifest"]["size_mm"], got["svg_path"]
    grid._legends_above(p)
    values = {(q["gid"], q["prop"]): q["value"] for q in p.patches}
    assert values["axes_0.legend", "ncol"] == (2 if own else 3)
    allowed = [t["handlelength"] for t in (grid.LEGEND_TIGHT, grid.LEGEND_TIGHTER)]
    assert values["axes_0.legend", "handlelength"] in ([2.0] if own else allowed)
    by_gid = {e["gid"]: e["bbox"] for e in p.manifest["elements"]}
    legend, title, plot = (by_gid[g] for g in ("axes_0.legend", "axes_0.title", "axes_0"))
    assert legend[1] + legend[3] <= title[1] + 0.005
    assert title[1] + title[3] <= plot[1] + 0.005
    (fact,) = grid.measure(p.manifest)
    # 图例左边让得开序号就同一行，让不开就另占一行；两个字段只给一个
    inline = fact.entry.get("label_inline", False)
    assert inline is not fact.entry.get("label_blocked", False)
    room = grid.layoutframe.label_size(8.0)[0] + grid.LABEL_CLEAR_MM
    art = grid._artwork(p.manifest, {"axes_0"}, grid._rect({"bbox": plot}, p.size_mm), p.size_mm)
    assert inline is (legend[0] * p.size_mm[0] >= art[0] + room)
    again = list(p.patches)
    grid._legends_above(p)
    assert p.patches == again  # 重问之后再排一次，结果不变


def test_block_overflow_counts_text_the_ink_box_leaves_out():
    """matplotlib 3.10 的三维轴名不在整图墨迹框里：文字框逐个并进来。"""
    text = {"gid": "axes_0.zlabel", "role": "axis_label", "bbox": [1.1, 0.4, 0.05, 0.1]}
    figure = {"gid": "figure", "role": "figure", "bbox": [0.0, 0.0, 1.0, 1.0]}
    manifest = {"size_mm": [40.0, 40.0], "elements": [figure, text]}
    over = grid._overflow(manifest, [0.0, 0.0, 1.0, 1.0])
    assert over[2] > 6.0


# ---------------------------------------------------------------------------
# 插图 / 断轴 / 三维按一个主绘图区摆
# ---------------------------------------------------------------------------
INSET = """    fig, ax = plt.subplots(figsize=(3.6, 2.8))
    ax.plot([0, 1, 2], [0, 1, 4]); ax.set_xlabel("t")
    fig.add_axes([0.2, 0.55, 0.28, 0.28]).plot([0, 1], [1, 0])"""
SPLIT_X = """    fig, (a, b) = plt.subplots(1, 2, figsize=(4.4, 2.4), sharey=True,
                               gridspec_kw={"wspace": 0.05})
    for ax in (a, b):
        ax.plot([0, 10, 80, 90], [0, 1, 0, 1], ".")
    a.set_xlim(0, 10); b.set_xlim(80, 90)
    a.spines["right"].set_visible(False); b.spines["left"].set_visible(False)
    b.tick_params(left=False)"""


def _preview(spawn, monkeypatch, bodies, **kwargs):
    """真渲染跑一版：回 `(job 量到的、各图覆盖后的清单、结果)`。"""
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    renders = {k: spawn(_script(body), k) for k, body in bodies.items()}
    panels = [
        quicklayout.Panel(k, f"{k}.pdf", [], [i * 90.0, 0.0, *r([])["manifest"]["size_mm"]], r)
        for i, (k, r) in enumerate(renders.items())
    ]
    job = grid.open_job("p")
    try:
        grid.list_candidates(
            job, panels, [], page={"w": 260.0, "h": 120.0, "margin": 0.0}, target="auto",
            gap_mm=3.0, profile=profiles.load(), solver=_side_by_side, **kwargs,
        )  # fmt: skip
        entries = {pre.key: [f.entry for f in pre.plots] for pre in job.prepared}
        result = grid.preview(job, "g1", renders, solver=_side_by_side)["result"]
    finally:
        grid.close_job(job.id, "p")
    manifests = {p["key"]: renders[p["key"]](p["patches"])["manifest"] for p in result["panels"]}
    return entries, manifests, result


def _main_size(manifest):
    """主绘图区宽高（mm）：非插图各轴外框的并集。"""
    w, h = manifest["size_mm"]
    by_gid = {e["gid"]: e for e in manifest["elements"]}
    hosts = [e for e in manifest["elements"] if e.get("role") == "axes" and not e.get("inset_of")]
    widest = max(e["bbox"][2] * e["bbox"][3] for e in hosts)
    mains = [e["gid"] for e in hosts if e["bbox"][2] * e["bbox"][3] > widest * 0.5]
    box = grid._union([grid._rect(by_gid[g], [w, h]) for g in mains])
    return box[2] - box[0], box[3] - box[1]


def test_inset_and_broken_figures_get_the_same_plot_area_as_plain_ones(spawn, monkeypatch):
    plain = "    fig, ax = plt.subplots(figsize=(3.2, 2.4))\n    ax.plot([0, 1], [0, 1])"
    entries, manifests, _result = _preview(
        spawn, monkeypatch, {"inset": INSET, "split": SPLIT_X, "stack": BROKEN, "plain": plain}
    )
    assert [e["block"] for k in entries for e in entries[k]] == [False] * 4
    sizes = {k: _main_size(m) for k, m in manifests.items()}
    for k, (w, h) in sizes.items():
        assert abs(w - 30.0) <= 0.5 and abs(h - 30.0) <= 0.5, (k, sizes)
    # 插图在主图里的相对位置照旧
    by_gid = {e["gid"]: e["bbox"] for e in manifests["inset"]["elements"]}
    host, inset = by_gid["axes_0"], by_gid["axes_1"]
    assert host[0] < inset[0] and inset[0] + inset[2] < host[0] + host[2]
    assert abs(inset[2] / host[2] - 0.28 / 0.775) < 0.01
    # 断轴两半的端点刻度不许挤在一起
    split = manifests["split"]
    assert grid._tick_clash(split, split["size_mm"], grid.LABEL_CLEAR_MM) is None


def test_colliding_end_ticks_are_dropped_with_an_override(spawn, monkeypatch):
    _entries, manifests, result = _preview(spawn, monkeypatch, {"split": SPLIT_X, "b": SPLIT_X})
    patches = result["panels"][0]["patches"]
    fixed = [x for x in patches if x["prop"] == "major_values"]
    assert fixed and all(x["gid"].endswith(".xticks") for x in fixed)
    split = manifests["split"]
    assert grid._tick_clash(split, split["size_mm"], grid.LABEL_CLEAR_MM) is None


def test_a_colorbar_taller_than_the_image_leaves_no_blank_margin(spawn):
    body = """    fig, ax = plt.subplots(figsize=(3.2, 2.6), layout="constrained")
    im = ax.imshow(np.zeros((10, 30)))
    fig.add_axes([0.9, 0.05, 0.03, 0.9])
    fig.colorbar(im, cax=fig.axes[-1])"""
    manifest = spawn(_script(body))([])["manifest"]
    (fact,) = grid.measure(manifest)
    by_gid = {e["gid"]: e["bbox"] for e in manifest["elements"]}
    height = manifest["size_mm"][1]
    assert (by_gid["axes_1"][3] - by_gid["axes_0"][3]) * height > 10  # 原图里色条高出一大截
    assert fact.entry["margins"][1] < 5


def test_a_legend_wider_than_the_figure_still_gets_the_spec_fixes(spawn, monkeypatch):
    body = """    fig, ax = plt.subplots(figsize=(3.4, 3.0), layout="constrained")
    for i in range(4):
        x = np.linspace(0, 10, 60); ax.plot(x, x * (i + 1), label=f"group {i + 1}")
    ax.set_xlabel("Dose"); ax.set_ylabel("Response")
    ax.legend(loc="lower center", bbox_to_anchor=(0.5, 1.02), ncol=4)"""
    _entries, _manifests, result = _preview(spawn, monkeypatch, {"wide": body, "b": body})
    props = {x["prop"] for x in result["panels"][0]["patches"]}
    assert "direction" in props  # 刻度朝内这类规范修正没有整张回退


# ---------------------------------------------------------------------------
# 带 grid 的请求退回原排法：看不清的版面不给
# ---------------------------------------------------------------------------
def _read(*elements, size=(60.0, 40.0), box=(0.0, 0.0), key="a"):
    p = quicklayout.Panel(key, f"{key}.pdf", [], [*box, *size], lambda _p: {})
    p.manifest = {"size_mm": list(size), "elements": list(elements)}
    return p


def test_unreadable_layouts_are_named():
    plot = _axes("axes_0", [0.15, 0.1, 0.8, 0.7])

    def text(gid, *bbox):
        return {"gid": gid, "role": "ticklabel", "bbox": list(bbox)}

    fine = _read(plot, text("axes_0.xticklabels_0", 0.2, 0.85, 0.1, 0.08))
    assert grid.unreadable([fine], {}) == []
    pressed = [
        plot,
        text("axes_0.xticklabels_0", 0.2, 0.85, 0.2, 0.08),
        text("axes_0.xticklabels_1", 0.3, 0.85, 0.2, 0.08),
    ]
    assert grid.unreadable([_read(*pressed)], {}) == ["a"]
    # 原图里本来就相压的不算
    assert grid.unreadable([_read(*pressed)], {"a": _read(*pressed).manifest}) == []
    cut = _read(plot, text("axes_0.xticklabels_0", 0.95, 0.85, 0.1, 0.08))
    assert grid.unreadable([cut], {}) == ["a"]
    short = _read(_axes("axes_0", [0.15, 0.1, 0.8, 0.3]))  # 绘图区 12 mm
    assert grid.unreadable([short], {}) == ["a"]
    near = text("axes_0.xticklabels_0", 0.9, 0.5, 0.1, 0.08)
    over = text("axes_0.xticklabels_0", 0.0, 0.5, 0.1, 0.08)
    pair = [_read(plot, near), _read(plot, over, box=(58.0, 0.0), key="b")]
    assert grid.unreadable(pair, {}) == ["a", "b"]


@pytest.mark.parametrize("flag", [False, True])
def test_the_plan_route_gates_only_grid_fallbacks(worker, monkeypatch, tmp_path, flag):
    from types import SimpleNamespace

    from tavotto import app as m

    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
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
    figures = tmp_path / "w" / "figures"
    for name in ("a.pdf", "b.pdf"):
        (figures / name).write_bytes(b"%PDF-1.4\n")
    monkeypatch.setattr(m, "_disk_panel", lambda p: (p.stem, {"script": "fig.py"}))
    monkeypatch.setattr(m, "_specfix_profile", lambda _rel: "safe")
    m.open_project(str(figures))
    size = worker([])["manifest"]["size_mm"]
    panels = [quicklayout.Panel(k, f"{k}.pdf", [], [0, 0, *size], worker) for k in ("a", "b")]

    def plan(got, *_a, **_k):  # 排版本身不在这里考：每张图画一次就算排好
        for p in got:
            p.manifest = p.render(p.patches)["manifest"]
        return {"ok": True, "panels": [], "labels": [], "notes": []}

    monkeypatch.setattr(quicklayout, "plan", plan)
    monkeypatch.setattr(grid, "unreadable", lambda got, originals: ["a"] if originals else [])
    body = {
        "panels": [{"key": p.key, "id": p.rel_id, "patches": [], "box": p.box} for p in panels],
        "fixed": [],
        "page": {"w": 180, "h": 120, "margin": 0},
        "profile": profiles.load(),
    }
    if flag:
        body["grid"] = True
    got = m.app.test_client().post("/api/pro/quick-layout/plan", json=body).get_json()
    if flag:
        assert got["ok"] is False and got["code"] == "not_converged" and got["why"] == "unreadable"
    else:
        assert got["ok"] is True


# ---------------------------------------------------------------------------
# 整组共用一根色条的组图：拆开报，可折行
# ---------------------------------------------------------------------------
EIGHT = """    fig, axs = plt.subplots(1, 8, figsize=(19.2, 2.4), layout="constrained", sharey=True)
    for k, ax in enumerate(axs):
        im = ax.imshow(np.arange(100).reshape(10, 10) % (k + 3))
        ax.set_title(f"Dose {k + 1}"); ax.set_xlabel("Position")
    axs[0].set_ylabel("Depth")
    fig.colorbar(im, ax=axs, label="Intensity")"""


def _folded(payload, side=25.0):
    """最小摆法：2 x 4，色条在右侧。"""
    (panel,) = [p for p in payload["panels"] if len(p["plots"]) > 1]
    others = [p for p in payload["panels"] if p is not panel]
    left, top, right, bottom = panel["plots"][0]["margins"]
    (bar,) = panel["shared_bars"]
    cw, ch = left + side + right, top + side + bottom
    fw, fh = cw * 4 + bar["gap_mm"] + bar["size_mm"] + bar["text_mm"], ch * 2 + 4.0
    ref = panel["ref"]
    ops = [
        {"op": "panel.place", "ref": ref, "x": 1.5, "y": 1.5, "w": fw, "h": fh},
        {"op": "figure.size", "ref": ref, "w": fw, "h": fh},
        {"op": "label.place", "ref": ref, "x": 1.5, "y": 1.5},
    ]
    for k, plot in enumerate(panel["plots"]):
        x, y = (k % 4) * cw + left, (k // 4) * ch + top + 4.0
        ops.append({"op": "axes.position", "ref": ref, "element_ref": plot["ref"],
                    "x": x / fw, "y": y / fh, "w": side / fw, "h": side / fh})  # fmt: skip
    ops.append({"op": "axes.position", "ref": ref, "element_ref": bar["ref"],
                "x": (cw * 4 + bar["gap_mm"]) / fw, "y": (top + 4.0) / fh,
                "w": bar["size_mm"] / fw, "h": (ch + side) / fh})  # fmt: skip
    rest = dict(payload, panels=others)
    more = _side_by_side(rest)["candidates"][0]
    below = [dict(op, y=op["y"] + fh + 3.0) if "element_ref" not in op and "y" in op else op
             for op in more["ops"]]  # fmt: skip
    candidate = dict(
        more, ops=ops + below, order=[p["ref"] for p in payload["panels"]],
        page={"w": max(fw + 3.0, more["page"]["w"]), "h": fh + more["page"]["h"] + 6.0},
    )  # fmt: skip
    return {"candidates": [candidate], "ignored_options": [], "reason": None}


@pytest.mark.parametrize("placed", [True, False])
def test_a_group_with_one_shared_colorbar_folds(spawn, monkeypatch, placed):
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    renders = {"a": spawn(_script(EIGHT), "eight"), "b": spawn(SCRIPT, "line")}
    panels = [
        quicklayout.Panel(k, f"{k}.pdf", [], [0, i * 90.0, *r([])["manifest"]["size_mm"]], r)
        for i, (k, r) in enumerate(renders.items())
    ]

    asked: list = []

    def solver(payload):
        asked.append(payload)
        got = _folded(payload)
        if not placed:  # 不认识 shared_bars 的组件：色条没落位，整版作废
            ops = got["candidates"][0]["ops"]
            got["candidates"][0]["ops"] = [o for o in ops if o.get("element_ref") != "b1"]
        return got

    job = grid.open_job("p")
    try:
        grid.list_candidates(
            job, panels, [], page={"w": 180.0, "h": 240.0, "margin": 0.0}, target="double",
            gap_mm=3.0, profile=profiles.load(), solver=solver,
        )  # fmt: skip
        eight = job.prepared[0].plots
        assert len(eight) == 8 and not any(f.entry["block"] for f in eight)
        assert job.payload["panels"][0]["shared_bars"][0]["at"] == "right"
        assert all("attached" not in q for q in job.payload["panels"][0]["plots"])
        if not placed:
            with pytest.raises(quicklayout.QuickLayoutError, match="shared bar"):
                grid.preview(job, "g1", renders, solver=solver)
            return
        result = grid.preview(job, "g1", renders, solver=solver)["result"]
    finally:
        grid.close_job(job.id, "p")
    manifest = renders["a"](result["panels"][0]["patches"])["manifest"]
    w, h = manifest["size_mm"]
    boxes = [grid._rect(e, [w, h]) for e in manifest["elements"] if e.get("role") == "axes"]
    plots = [r for r in boxes if r[2] - r[0] > 10]
    assert len(plots) == 8 and len({round(r[1]) for r in plots}) == 2
    assert all(abs((r[2] - r[0]) - 25.0) < 0.5 for r in plots)
    # 第二行首列补了刻度与名称，左边距变大：重问时要带着新边距
    lefts = [q["panels"][0]["plots"][4]["margins"][0] for q in asked]
    assert len(asked) > 1 and lefts[-1] > lefts[0] + 3.0
    # 共用纵轴：每行最左一格有刻度数字和纵轴名称（字与第一行一样），别的格没有
    drawn = {e["gid"]: e for e in manifest["elements"]}
    numbered = {g.partition(".")[0] for g in drawn if ".yticklabels_" in g}
    assert {"axes_0", "axes_4"} <= numbered and not {"axes_1", "axes_5"} & numbered
    named = grid._rect(drawn["axes_0.ylabel"], [w, h])
    copy = grid._rect(drawn["axes_4.copy_qlylabel"], [w, h])
    assert abs((named[0] + named[2]) - (copy[0] + copy[2])) / 2 < 0.5
    assert abs((copy[1] + copy[3]) / 2 - (boxes[4][1] + boxes[4][3]) / 2) < 0.5
    for prop in ("fontsize", "fontfamily"):
        value = quicklayoutfig._editable
        assert value(drawn["axes_4.copy_qlylabel"], prop) == value(drawn["axes_0.ylabel"], prop)
    # 色条收成常见的间距与宽度
    (spec,) = job.payload["panels"][0]["shared_bars"]
    assert 1.5 <= spec["gap_mm"] <= 2.5 and 2.5 <= spec["size_mm"] <= 3.5
    # 拆开排的组图不跟着整图宽度缩字
    title = quicklayoutfig._editable(drawn["axes_0.title"], "fontsize")
    before = {e["gid"]: e for e in renders["a"]([])["manifest"]["elements"]}
    assert title == quicklayoutfig._editable(before["axes_0.title"], "fontsize")


@pytest.mark.parametrize(
    "body",
    [
        """    fig, axs = plt.subplots(1, 3, figsize=(8, 2.4), layout="constrained")
    for ax in axs:
        im = ax.imshow(np.eye(4))
    fig.colorbar(im, ax=axs[:2])""",  # 只管两格
        """    fig, axs = plt.subplots(1, 2, figsize=(6, 2.4), layout="constrained")
    for ax in axs:
        im = ax.imshow(np.eye(4))
    fig.colorbar(im, ax=axs, location="left")""",  # 色条在左
    ],
)
def test_other_shared_colorbar_layouts_stay_whole(spawn, body):
    facts = grid.measure(spawn(_script(body))([])["manifest"])
    assert [f.entry["block"] for f in facts] == [True]


# ---------------------------------------------------------------------------
# 整数刻度减少后仍是整数
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "now, expected", [([0.0, 2.5, 5.0, 7.5, 10.0], [0.0, 4.0, 8.0]), ([0.0, 5.0, 10.0], None)]
)
def test_integer_ticks_stay_integers(now, expected):
    def manifest(values):
        def field(prop, value):
            return {"prop": prop, "value": value}

        return {
            "size_mm": [60, 40],
            "elements": [
                {"gid": "axes_0", "role": "axes", "editable": [field("ylim", [11.5, -0.5])]},
                {"gid": "axes_0.yticks", "editable": [field("major_values", values)]},
            ],
        }

    p = quicklayout.Panel("a", "a.pdf", [], [0, 0, 60, 40], lambda _p: {"manifest": manifest([])})
    p.manifest, p.size_mm = manifest(now), [60.0, 40.0]
    grid._integer_ticks(p, manifest([0.0, 2.0, 4.0, 6.0, 8.0, 10.0]))
    assert next((q["value"] for q in p.patches if q["prop"] == "major_values"), None) == expected


def test_crowded_ticks_on_a_narrow_axis_are_thinned(spawn):
    body = """    fig = plt.figure(figsize=(0.9, 1.6))
    ax = fig.add_axes([0.3, 0.2, 0.45, 0.7])
    ax.imshow(np.eye(4), extent=(0, 0.5, 0, 1), aspect="auto")
    ax.set_xticks([0, 0.1, 0.2, 0.3, 0.4, 0.5])"""
    render = spawn(_script(body))
    got = render([])
    p = quicklayout.Panel("a", "a.pdf", [], [0, 0, *got["manifest"]["size_mm"]], render)
    p.manifest, p.size_mm, p.svg_path = got["manifest"], got["manifest"]["size_mm"], got["svg_path"]
    assert grid._crowded_axis(p.manifest, p.size_mm) == ("axes_0", "x")
    grid._spread_ticks(p)
    assert grid._crowded_axis(p.manifest, p.size_mm) is None


# ---------------------------------------------------------------------------
# 旋转 / 裁剪过的脚本图：按图处理，不按照片
# ---------------------------------------------------------------------------
def _turned(view, box=(30.0, 60.0), **more):
    def field(prop, value):
        return {"prop": prop, "value": value}

    manifest = {
        "size_mm": [120.0, 60.0],
        "elements": [
            {"gid": "axes_0", "role": "axes", "bbox": [0.2, 0.1, 0.7, 0.7]},
            {"gid": "axes_0.xticks", "role": "ticks", "editable": [field("fontsize", 8.0)]},
            {"gid": "axes_0.title", "role": "title", "editable": [field("fontsize", 10.0)]},
        ],
    }
    item = {"key": "a", "id": "a.pdf", "box": [0, 0, *box], "manifest": manifest, "view": view}
    return grid._raster(item | more).plots[0].entry


def test_a_turned_script_figure_is_not_sized_like_a_photo():
    # 原图 120 mm 宽、画布上显示 60 mm（一半），转 90 度：可见框 30 x 60
    entry = _turned({"rotation": 90, "crop": None}, rigid_script=True)
    assert entry["rigid"] is True
    assert entry["min_w_mm"] == pytest.approx(30 * 5 / (8 * 0.5))
    assert entry["inner"] == [0.7, 0.7]
    # 裁掉左半：可见部分对应整图的一半宽
    entry = _turned(
        {"rotation": 0, "crop": {"x": 0.5, "y": 0, "w": 0.5, "h": 1}},
        (30.0, 30.0),
        rigid_script=True,
    )
    assert entry["min_w_mm"] == pytest.approx(30 * 5 / (8 * 0.5))
    assert entry["inner"] == [0.8, 0.7]
    # 读不出取景 / 清单：只标 rigid；位图什么都不标
    assert {"min_w_mm", "inner"}.isdisjoint(_turned(None, rigid_script=True))
    assert {"rigid", "min_w_mm", "inner"}.isdisjoint(_turned({"rotation": 90}))


@pytest.mark.parametrize(
    "start, kept", [([0.0, 0.1, 0.2, 0.3, 0.4, 0.5], [0.0, 0.4]), ([0.0, 0.25, 0.5], [0.0, 0.5])]
)
def test_crowded_ticks_keep_at_least_the_two_ends(monkeypatch, start, kept):
    p = quicklayout.Panel("a", "a.pdf", [], [0, 0, 10, 10], lambda _p: {})
    p.size_mm = [10.0, 10.0]

    def manifest(values):
        def field(prop, value):
            return {"prop": prop, "value": value}

        return {
            "elements": [
                {"gid": "axes_0", "editable": [field("xlim", [0.0, 0.5])]},
                {"gid": "axes_0.xticks", "editable": [field("major_values", values)]},
            ]
        }

    def render(panel, patches):
        panel.manifest = manifest(patches[-1]["value"])

    p.manifest = manifest(start)
    monkeypatch.setattr(quicklayout, "_render", render)
    monkeypatch.setattr(  # 两个以上就还挤
        grid, "_crowded_axis", lambda m, _s: ("axes_0", "x") if len(_values(m)) > 2 else None
    )
    grid._spread_ticks(p)
    assert _values(p.manifest) == kept


def _values(manifest):
    return manifest["elements"][1]["editable"][0]["value"]


def test_polar_angle_labels_are_not_thinned(spawn):
    body = """    fig = plt.figure(figsize=(1.8, 1.8))
    ax = fig.add_axes([0.15, 0.15, 0.7, 0.7], projection="polar")
    ax.plot(np.linspace(0, 6.3, 50), np.ones(50))"""
    got = spawn(_script(body))([])["manifest"]
    assert grid._crowded_axis(got, got["size_mm"]) is None


# ---------------------------------------------------------------------------
# 整块搬动的图自带的序号照样占用
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("held, expected", [([0], [1, 2]), ([1], [0, 2]), ([], [None, None])])
def test_letters_drawn_inside_a_rigid_figure_are_not_reused(worker, monkeypatch, held, expected):
    monkeypatch.setattr(quicklayout, "licensed", lambda: True)
    size = worker([])["manifest"]["size_mm"]
    panels = [
        quicklayout.Panel(k, f"{k}.pdf", [], [i * 90.0, 0.0, *size], worker)
        for i, k in enumerate(("a", "b"))
    ]
    turned = {"key": "r", "id": "r.pdf", "box": [180.0, 0.0, 30.0, 40.0]}
    turned |= {"rigid_script": True, "letters": held}

    def solver(payload):  # 同组件：自带序号的图不给页序号
        got = _side_by_side(payload)
        numbered = {p["ref"] for p in payload["panels"] if p["numbered"]}
        candidate = got["candidates"][0]
        candidate["ops"] = [
            o for o in candidate["ops"] if o["op"] != "label.place" or o["ref"] not in numbered
        ]
        return got

    job = grid.open_job("p")
    try:
        grid.list_candidates(
            job, panels, [], page={"w": 260.0, "h": 120.0, "margin": 0.0}, target="double",
            gap_mm=3.0, profile=profiles.load(), rasters=[turned], solver=solver,
        )  # fmt: skip
        result = grid.preview(job, "g1", {"a": worker, "b": worker}, solver=solver)["result"]
    finally:
        grid.close_job(job.id, "p")
    placed = {x["key"]: x for x in result["panels"]}
    assert [placed[k].get("index") for k in ("a", "b")] == expected
    assert placed["r"]["patches"] == []  # 图里的内容一个字不改
    # 带着字母的整块图不再加页序号
    assert ("r" in {x["key"] for x in result["labels"]}) is (not held)
