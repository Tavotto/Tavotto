# ruff: noqa: F811  (夹具从别的测试文件导入后按名取用，是 pytest 的惯用写法)
"""审阅分享的基线核对：图文件与脚本当前输出对不上就不发、让用户选；选了之后画面与元素表同一份（ADR 0187 §二）。

用户的图（7 月的静态 PDF 对 8 月改过的脚本）：分享出的画面是磁盘上的图文件，元素表却取自脚本热会话，网页上的框就对不上
（x 轴 0.835 对 0.866）。判据主语：**图文件的渲染 vs 脚本此刻的渲染**，与分享的画面 / 元素表是否「碰巧」对得上无关。
"""

from __future__ import annotations

import io
import subprocess

import pytest
from PIL import Image

from tavotto.engine import changeplan as cp, planbaseline, pool, reviewshare

# 会话层夹具与小工具沿用 test_review_share
from tests.test_review_share import (  # noqa: F401
    _isolated,
    body,
    on,
    pki_files,
    renders,
    srv,
    trust,
    wait_for,
)


# --------------------------------------------------------------------------- 会话层（假渲染回调）
def _drift_renderer(state):
    """第一次没确认 → 抛 SourceDiffers；带着确认的一对再来 → 正常出图（读的是 `ACCEPT_SOURCE`，与真回调同一条路）。"""
    pair = {"file": "a" * 16, "script": "b" * 16, "script_name": "fig.py"}
    key = planbaseline.pair_key(pair["file"], pair["script"])

    def render(target, spec, long_edge):
        state["seen"].append(reviewshare.ACCEPT_SOURCE.get())
        if reviewshare.ACCEPT_SOURCE.get() != key:
            raise reviewshare.SourceDiffers(pair, {"file": b"FILE-PNG", "script": b"SCRIPT-PNG"})
        from tests.test_review_share import ELEMENTS, make_png

        return reviewshare.Rendered(make_png(1200, 800, 0), list(ELEMENTS))

    return pair, render


def test_differs_is_a_choice_not_a_failure_to_retry_and_carries_the_pair(on, renders):
    state = {"seen": []}
    pair, render = _drift_renderer(state)
    reviewshare.set_renderer(render)
    assert reviewshare.start_share(body()) == {"ok": True}
    st = wait_for({"failed"})
    assert st["failure"] == "source_differs" and st["retryable"] is False
    assert st["source_differs"] == pair and st["share"] is None
    assert reviewshare.drift_image("file") == b"FILE-PNG"
    assert reviewshare.drift_image("script") == b"SCRIPT-PNG"
    reviewshare.dismiss()
    # 选「按脚本当前输出」：带着那一对再发 → 出图回调读到它，正常发出
    assert reviewshare.start_share(
        body(accept_source_differs={k: pair[k] for k in ("file", "script")})
    ) == {"ok": True}
    st = wait_for({"done", "failed"})
    assert st["stage"] == "done", st
    assert state["seen"][0] == "" and state["seen"][1] == planbaseline.pair_key(
        pair["file"], pair["script"]
    )
    # 确认只管这一次出图，不漏到别的会话
    assert reviewshare.ACCEPT_SOURCE.get() == ""


@pytest.mark.parametrize("bad", ["x", {"file": "zz", "script": "y"}, {"file": "a" * 16}, 3])
def test_malformed_accept_is_refused(on, renders, bad):
    with pytest.raises(reviewshare.ReviewError) as e:
        reviewshare.start_share(body(accept_source_differs=bad))
    assert e.value.status == 422


# --------------------------------------------------------------------------- 真 worker：用户的情形
try:
    WORKER_PY = pool.find_worker_python()
except pool.WorkerError:
    WORKER_PY = None

real = pytest.mark.skipif(WORKER_PY is None, reason="找不到装有 matplotlib 的解释器")

SCRIPT = """\
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
fig, ax = plt.subplots(figsize=(3.2, 2.4))
ax.bar([0, 1, 2], [1.0, 1.6, 0.4], color='{color}')
ax.set_ylim(0, 2)
ax.set_xticks([0, 1, 2], ['Initial', '{mid}', 'CMP 60 min'])
fig.subplots_adjust(left=0.15, right=0.95, top=0.95, bottom={bottom})
fig.savefig('fig.png', dpi=200)
"""


def _axis_row(png: bytes) -> float:
    im = Image.open(io.BytesIO(png)).convert("L")
    w, h = im.size
    px = im.load()
    best, row = 0, 0
    for y in range(h):
        n = sum(1 for x in range(w) if px[x, y] < 80)
        if n > best:
            best, row = n, y
    return row / h


@pytest.fixture
def stale_original(tmp_path, monkeypatch):
    from tavotto import app as m
    from tavotto.engine import exportjob
    from tavotto.rendercore import fonts

    try:
        ok = fonts.fonts_dir().is_dir()
    except Exception:  # noqa: BLE001
        ok = False
    if not ok:
        pytest.skip("要批准字体目录（TAVOTTO_FONTS_DIR）")
    figs = tmp_path / "figs"
    figs.mkdir()
    script = figs / "fig.py"
    script.write_text(SCRIPT.format(color="#a72061", mid="Route", bottom=0.12), encoding="utf-8")
    subprocess.run([WORKER_PY, "fig.py"], cwd=figs, check=True, capture_output=True, timeout=300)
    # 脚本之后又改了（换色、版面、标签），没有重跑：磁盘上的 fig.png 还是旧版
    script.write_text(SCRIPT.format(color="#0a6cb0", mid="", bottom=0.30), encoding="utf-8")
    monkeypatch.setattr(m, "EXPORT_DIR", tmp_path / "exports")
    monkeypatch.setattr(cp.config, "data_dir", lambda: tmp_path / "data")
    m.app.config["TESTING"] = True
    exportjob.reset_for_tests()
    m.open_project(str(figs))
    yield m, figs
    m.reset_projects()
    pool.shutdown_all(figures_dir=str(figs), wait=True)


RENDER = {"original": {"figure_id": "fig.png", "overrides": [], "w_mm": 81.28, "h_mm": 60.96}}
TARGET = {"kind": "figure", "id": "fig"}


@real
def test_stale_file_is_not_shared_until_the_user_chooses(stale_original):
    m, _figs = stale_original
    with pytest.raises(reviewshare.SourceDiffers) as e:
        m._review_render(TARGET, RENDER, 800)
    assert set(e.value.params) == {"file", "script", "script_name"}
    assert set(e.value.images) == {"file", "script"}
    assert e.value.params["script_name"] == "fig.py"


@real
def test_choosing_the_script_output_draws_picture_and_elements_from_the_same_script(stale_original):
    m, _figs = stale_original
    with pytest.raises(reviewshare.SourceDiffers) as e:
        m._review_render(TARGET, RENDER, 800)
    key = planbaseline.pair_key(e.value.params["file"], e.value.params["script"])
    token = reviewshare.ACCEPT_SOURCE.set(key)
    try:
        out = m._review_render(TARGET, RENDER, 800)
    finally:
        reviewshare.ACCEPT_SOURCE.reset(token)
    axes = next(el for el in out.elements if el["gid"] == "axes_0")
    bottom = axes["bbox"][1] + axes["bbox"][3]
    assert bottom == pytest.approx(0.70, abs=0.01)  # 当前脚本：bottom=0.30
    assert _axis_row(out.png) == pytest.approx(bottom, abs=0.01)  # 画面也是当前脚本画的
    # 记住了：同一对不再拦（不用再带确认）
    again = m._review_render(TARGET, RENDER, 800)
    assert _axis_row(again.png) == pytest.approx(bottom, abs=0.01)


@real
def test_a_figure_whose_script_was_rerun_is_shared_as_before(stale_original):
    m, figs = stale_original
    subprocess.run(
        [WORKER_PY, "fig.py"], cwd=figs, check=True, capture_output=True, timeout=300
    )  # 重跑：文件追上脚本
    out = m._review_render(TARGET, RENDER, 800)  # 不抛
    assert out.png and out.elements


# --------------------------------------------------------------------------- 分享对话框的预览要和实际发出去的那张一致
def _preview(m, render=RENDER):
    return m.app.test_client().post(
        "/api/review/preview", json={"target": TARGET, "render": render}
    )


@pytest.fixture
def review_on(monkeypatch):
    monkeypatch.setattr(reviewshare, "enabled", lambda: True)


@real
def test_dialog_preview_follows_the_accepted_script_output_not_the_stale_file(
    stale_original, review_on
):
    """beta 实测：这一对已选过「按脚本当前输出」后，对话框里仍画旧图文件、上传的却是脚本现画的那张。"""
    m, _figs = stale_original
    # 没确认过：真发时会先给选择卡，预览不替它做主（204 = 前端照旧画画布里的那张），也不渲脚本
    assert _preview(m).status_code == 204
    with pytest.raises(reviewshare.SourceDiffers) as e:
        m._review_render(TARGET, RENDER, 800)
    key = planbaseline.pair_key(e.value.params["file"], e.value.params["script"])
    token = reviewshare.ACCEPT_SOURCE.set(key)
    try:
        sent = m._review_render(TARGET, RENDER, 800)
    finally:
        reviewshare.ACCEPT_SOURCE.reset(token)
    res = _preview(m)
    assert res.status_code == 200 and res.mimetype == "image/png"
    # 预览与实际上传的是同一幅画（脚本当前的版面：坐标轴底边 0.70），不是旧文件的
    assert _axis_row(res.data) == pytest.approx(_axis_row(sent.png), abs=0.01)
    assert _axis_row(res.data) == pytest.approx(0.70, abs=0.01)


@real
def test_dialog_preview_uses_the_script_output_even_when_the_worker_is_cold(
    stale_original, review_on
):
    """重启 / worker 被回收后，已确认的配对还在磁盘上、脚本会话却是冷的：预览仍要画脚本现在的输出，不是旧文件。"""
    m, figs = stale_original
    with pytest.raises(reviewshare.SourceDiffers) as e:
        m._review_render(TARGET, RENDER, 800)
    key = planbaseline.pair_key(e.value.params["file"], e.value.params["script"])
    token = reviewshare.ACCEPT_SOURCE.set(key)
    try:
        m._review_render(TARGET, RENDER, 800)  # 只为把确认写进磁盘
    finally:
        reviewshare.ACCEPT_SOURCE.reset(token)
    pool.shutdown_all(figures_dir=str(figs), wait=True)  # 冷会话
    res = _preview(m)
    assert res.status_code == 200
    assert _axis_row(res.data) == pytest.approx(0.70, abs=0.01)  # 旧文件是 0.88


@real
def test_dialog_preview_leaves_the_canvas_picture_alone_when_the_file_is_current(
    stale_original, review_on
):
    m, figs = stale_original
    subprocess.run([WORKER_PY, "fig.py"], cwd=figs, check=True, capture_output=True, timeout=300)
    assert _preview(m).status_code == 204


def test_dialog_preview_is_off_with_the_feature(monkeypatch):
    from tavotto import app as m

    monkeypatch.setattr(reviewshare, "enabled", lambda: False)
    assert _preview(m).status_code == 404
