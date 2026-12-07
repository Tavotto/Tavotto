# ruff: noqa: F811  (夹具从别的测试文件导入后按名取用，是 pytest 的惯用写法)
"""修改方案的基线核对（`planbaseline` + `app._change_plan_baseline_check`）：图文件与脚本此刻的输出对不上就不出方案。

起因：用户的面板是 7 月生成的静态 PDF，挂着的脚本 8 月改过、没重跑；审阅分享出的是 PDF，方案的 B0 却重跑脚本，
「中间标签没了、早先没有的斜字回来了」。判据的主语：**静态图文件的渲染 vs 脚本此刻的 B0 渲染**（不是方案里的补丁、不是脚本字节）。

用假 worker 走完整条后台任务链（同 `test_changeplan_endpoints`）；静态文件用真 PNG（Pillow 现画），脚本输出由假 worker 回。
"""

from __future__ import annotations

import base64
import io

from PIL import Image, ImageDraw, ImageFont

from tavotto.engine import planbaseline as pb

# 夹具与小工具沿用端点测试那一套（假 worker / 假模型 / 项目夹具）
from tests.test_changeplan_endpoints import _comments, env, run, wait  # noqa: F401

W, H = 800, 700


def _figure(*, label: bool = True, slanted: bool = False, scale: float = 1.0) -> bytes:
    """一张分组柱状图的替身：四根柱、横轴三段文字；`label=False` = 中间那段标签没有；`slanted` = 压在柱子上的斜字。"""
    im = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(im)
    font = ImageFont.load_default(size=30)
    for i, color in enumerate(["#888888", "#0a6cb0", "#059244", "#a8205f"]):
        x = 120 + i * 80
        d.rectangle([x, 300 - i * 30, x + 64, 600], fill=color)
    d.line([100, 610, 700, 610], fill="black", width=4)
    d.text((110, 640), "Initial", fill="black", font=font)
    if label:
        d.text((250, 640), "Route-specific", fill="black", font=font)
        d.text((290, 676), "intermediate", fill="black", font=font)
    d.text((560, 640), "CMP 60 min", fill="black", font=font)
    if slanted:
        for k, color in enumerate(["#888888", "#059244", "#a8205f"]):
            d.line([150 + k * 150, 420, 330 + k * 150, 150], fill=color, width=26)
    if scale != 1.0:
        im = im.resize((round(W * scale), round(H * scale)), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def _put_script_output(worker, png: bytes):
    real = worker.preview_png_snapshot

    def snap(stem, patches, width, **kw):
        out = real(stem, patches, width, **kw)
        return {**out, "png": base64.b64encode(png).decode()}

    worker.preview_png_snapshot = snap


# --------------------------------------------------------------------------- 度量本身
def test_identical_and_rescaled_figures_are_far_below_the_threshold():
    assert pb.drift_ratio(_figure(), _figure()) == 0
    # 同一张图换个像素尺寸（两条出图路径的底噪）：远低于阈值
    r = pb.drift_ratio(_figure(), _figure(scale=1.25))
    assert r is not None and r < pb.DRIFT_RATIO_MAX / 2


def test_missing_label_plus_slanted_text_is_far_above_the_threshold():
    r = pb.drift_ratio(_figure(), _figure(label=False, slanted=True))
    assert r is not None and r > pb.DRIFT_RATIO_MAX * 2


def test_different_aspect_counts_as_different_and_garbage_cannot_be_compared():
    wide = Image.new("RGB", (1000, 300), "white")
    buf = io.BytesIO()
    wide.save(buf, "PNG")
    assert pb.drift_ratio(_figure(), buf.getvalue()) == 1.0
    assert pb.drift_ratio(b"not a png", _figure()) is None


# --------------------------------------------------------------------------- 端点：拦 / 不拦 / 放过
def _static(figs, png: bytes, name="Kin.png"):
    (figs / name).write_bytes(png)


def test_consistent_file_and_script_output_does_not_block(env):
    _m, client, figs, worker, model, _retired = env
    _static(figs, _figure())
    _put_script_output(worker, _figure(scale=1.25))
    out = run(client, id="Kin.png", patches=[])
    assert out["state"] == "ready" and model.calls == 1


def test_script_changed_after_the_file_was_made_blocks_with_two_pictures(env):
    _m, client, figs, worker, model, _retired = env
    _static(figs, _figure())
    _put_script_output(worker, _figure(label=False, slanted=True))
    out = run(client, id="Kin.png", patches=[])
    assert out["state"] == "failed" and out["code"] == "change_plan_source_differs"
    # 不出方案、不问模型、不碰热态：只渲染过一次 B0
    assert model.calls == 0 and [k for k, _ in worker.calls] == ["snap"]
    params = out["params"]
    assert set(params) >= {"file", "script"} and len(params["file"]) == len(params["script"]) == 16
    pid = out["plan_id"]
    for which, want in (("file", _figure()), ("script", _figure(label=False, slanted=True))):
        img = client.get(f"/api/change-plans/{pid}/{which}.png")
        assert img.status_code == 200 and img.mimetype == "image/png"
        assert Image.open(io.BytesIO(img.data)).size == Image.open(io.BytesIO(want)).size


def test_drift_pictures_are_only_served_for_a_task_that_failed_that_way(env):
    _m, client, figs, worker, _model, _retired = env
    _static(figs, _figure())
    _put_script_output(worker, _figure())
    ok = run(client, id="Kin.png", patches=[])
    assert ok["state"] == "ready"
    assert client.get(f"/api/change-plans/{ok['plan_id']}/file.png").status_code == 404


def test_choosing_the_script_output_goes_on_and_is_remembered_for_the_same_pair_only(env):
    _m, client, figs, worker, model, _retired = env
    _static(figs, _figure())
    _put_script_output(worker, _figure(label=False, slanted=True))
    first = run(client, id="Kin.png", patches=[])
    pair = {k: first["params"][k] for k in ("file", "script")}
    chosen = run(client, id="Kin.png", patches=[], accept_source_differs=pair)
    assert chosen["state"] == "ready"
    # 同一对不再拦（不用再带确认）
    again = run(client, id="Kin.png", patches=[])
    assert again["state"] == "ready"
    # 脚本又改过 = 新的一对：重新拦
    (figs / "fig.py").write_text("print('v2')\n", encoding="utf-8")
    third = run(client, id="Kin.png", patches=[])
    assert third["state"] == "failed" and third["code"] == "change_plan_source_differs"
    assert third["params"]["script"] != pair["script"]
    # 图文件重跑过（文件变了）也是新的一对
    assert model.calls == 2


def test_a_malformed_accept_is_refused_and_script_mode_never_takes_it(env):
    _m, client, figs, _worker, _model, _retired = env
    _static(figs, _figure())
    for bad in ({"file": "x", "script": "y"}, "nope", {"file": "0" * 16}):
        resp = client.post(
            "/api/change-plans",
            json={
                "id": "Kin.png",
                "patches": [],
                "source": "review",
                "comments": _comments(),
                "accept_source_differs": bad,
            },
        )
        assert resp.status_code == 400 and resp.get_json()["code"] == "invalid_change_plan"


def test_cannot_compare_is_let_through(env):
    _m, client, figs, worker, model, _retired = env
    # 文件读得到但不是图：比不了 = 不拦（记日志码，不抛）
    _static(figs, b"definitely not a png")
    _put_script_output(worker, _figure(label=False, slanted=True))
    out = run(client, id="Kin.png", patches=[])
    assert out["state"] == "ready" and model.calls == 1


def test_no_static_file_or_existing_edits_skip_the_check(env):
    _m, client, figs, worker, model, _retired = env
    _put_script_output(worker, _figure(label=False, slanted=True))
    # 没有静态文件（runtime 面板 / 文件不在）
    assert run(client, id="Kin.png", patches=[])["state"] == "ready"
    # 有编辑的 B0：用户看到的本来就是脚本重放，不是静态文件，不比
    _static(figs, _figure())
    edits = [{"gid": "ax0.title", "prop": "fontsize", "value": 8}]
    assert run(client, id="Kin.png", patches=edits)["state"] == "ready"
    assert model.calls == 2
