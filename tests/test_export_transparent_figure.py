"""透明背景（PNG / TIFF）对有脚本的图：连 matplotlib 的图 / 坐标轴底色一起去掉（QA 1207 P1-5）。

以前「透明背景」只让页面不铺白，而脚本画的 figure / axes patch 仍是白色矩形，导出的 PNG 实际满是不透明白。
判据看**成品位图里 alpha < 255 的像素占比**，不看「文件有 alpha 通道」。PDF 等矢量格式不受影响。
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pymupdf
import pytest

from tavotto import app as m
from tavotto.engine import exportjob, figcapture, pool, project_watch

SCRIPT = """import matplotlib.pyplot as plt

def main():
    fig, ax = plt.subplots(figsize=(3, 2))
    ax.plot([0, 1, 2], [0, 1, 0], color="black")
    ax.set_title("Source title")
    fig.savefig("F.pdf")
"""


@pytest.fixture
def project(tmp_path, monkeypatch):
    m.reset_projects()
    m.app.config["TESTING"] = True
    monkeypatch.setenv("TAVOTTO_WORKER_PYTHON", sys.executable)
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("MPLCONFIGDIR", str(tmp_path / "mpl"))
    monkeypatch.setattr(m, "EXPORT_DIR", tmp_path / "exports")
    root = tmp_path / "project"
    root.mkdir()
    (root / "plot.py").write_text(SCRIPT, encoding="utf-8")
    (root / "tavotto_registry.json").write_text(
        json.dumps(
            {
                "version": 1,
                "scripts": {
                    "plot.py": {"entry": "main", "cost": "light", "notes": "", "stems": ["F"]}
                },
            }
        ),
        encoding="utf-8",
    )
    m.open_project(str(root))
    exportjob.reset_for_tests()
    yield m.app.test_client(), root
    pool.shutdown_all(figures_dir=str(root), wait=True)
    m.reset_projects()
    project_watch.stop()
    exportjob.reset_for_tests()
    from tavotto.rendercore import renderhost

    renderhost.shutdown_shared()


def _run_script(client) -> str:
    response = client.post("/api/registry/probe", json={"script": "plot.py"})
    assert response.status_code == 200, response.get_json()
    assert response.get_json().get("registered"), response.get_json()
    return figcapture.runtime_asset_id("plot.py", "F")


def _spec(source, scope, formats, background):
    common = {
        "scope": scope,
        "filename": "result",
        "formats": list(formats),
        "ppi": 100,
        "background": background,
        "overwrite": "replace",
    }
    if scope == "original":
        common["original"] = {"figure_id": source, "overrides": [], "source_kind": "vector"}
    else:
        common["canvas"] = {
            "page_w_mm": 120,
            "page_h_mm": 90,
            "objects": [
                {
                    "type": "panel",
                    "id": source,
                    "x_mm": 5,
                    "y_mm": 5,
                    "w_mm": 76.2,
                    "h_mm": 50.8,
                    "overrides": [],
                }
            ],
        }
    return common


def _export(client, spec):
    response = client.post("/api/export", json=spec)
    assert response.status_code == 200, response.get_json()
    body = response.get_json()
    assert body["status"] == "done", body
    return Path(body["export_dir"]), {o["format"]: o for o in body["outputs"]}


def _alpha_share(path: Path) -> float:
    """alpha < 255 的像素占比（没有 alpha 通道 = 0）"""
    pix = pymupdf.Pixmap(str(path))
    if not pix.alpha:
        return 0.0
    n, samples = pix.n, pix.samples
    alphas = samples[n - 1 :: n]
    return sum(1 for a in alphas if a < 255) / len(alphas)


def _alpha_at(path: Path, fx: float, fy: float) -> int:
    pix = pymupdf.Pixmap(str(path))
    x, y = int(pix.width * fx), int(pix.height * fy)
    return pix.samples[y * pix.stride + x * pix.n + pix.n - 1]


@pytest.mark.parametrize("scope", ["original", "canvas"])
def test_transparent_png_of_a_scripted_figure_drops_the_figure_and_axes_fills(project, scope):
    client, _ = project
    source = _run_script(client)
    out, items = _export(client, _spec(source, scope, ["png"], "transparent"))
    share = _alpha_share(out / items["png"]["name"])
    # 绝大部分像素是 figure / axes 的底色：去掉后应当大面积透明（线与文字很小）
    assert share > 0.5, share


def test_transparent_tiff_of_a_scripted_figure_carries_real_alpha(project):
    client, _ = project
    source = _run_script(client)
    out, items = _export(client, _spec(source, "original", ["tiff"], "transparent"))
    assert items["tiff"]["status"] == "done"
    assert _alpha_share(out / items["tiff"]["name"]) > 0.5


@pytest.mark.parametrize("scope", ["original", "canvas"])
def test_the_opaque_png_of_a_scripted_figure_stays_opaque(project, scope):
    client, _ = project
    source = _run_script(client)
    out, items = _export(client, _spec(source, scope, ["png"], "white"))
    assert _alpha_share(out / items["png"]["name"]) == 0.0


@pytest.mark.parametrize("scope", ["original", "canvas"])
def test_transparent_png_does_not_change_the_pdf_of_the_same_job(project, scope):
    """同一个作业里的 PDF 不受影响：figure / axes 的白底仍在矢量里，只有位图那份去掉。"""
    client, _ = project
    source = _run_script(client)
    out_pdf, only_pdf = _export(client, _spec(source, scope, ["pdf"], "transparent"))
    out_both, both = _export(client, _spec(source, scope, ["pdf", "png"], "transparent"))
    assert _alpha_share(out_both / both["png"]["name"]) > 0.5

    def fill_count(path):
        doc = pymupdf.open(str(path))
        try:
            return len([d for d in doc[0].get_drawings() if d.get("fill") == (1.0, 1.0, 1.0)])
        finally:
            doc.close()

    assert fill_count(out_both / both["pdf"]["name"]) == fill_count(
        out_pdf / only_pdf["pdf"]["name"]
    )


@pytest.mark.parametrize("cold", [False, True])
def test_a_zero_edit_disk_panel_with_a_script_is_redrawn_transparent(project, cold):
    """磁盘上的图（脚本存出来的 F.pdf）没有任何编辑，也要由脚本现画才去得掉底色。"""
    client, root = project
    _write_disk_figure(root, title="Source title")
    _run_script(client)  # 注册表里 stem F -> plot.py：磁盘图有可运行脚本
    for scope in ("original", "canvas"):
        if cold:
            pool.shutdown_all(figures_dir=str(root), wait=True)
        out, items = _export(client, _spec("F.pdf", scope, ["png"], "transparent"))
        assert _alpha_share(out / items["png"]["name"]) > 0.5, scope
        assert items["png"]["background"] == "figure_transparent"
        out, items = _export(client, _spec("F.pdf", scope, ["png"], "white"))
        assert _alpha_share(out / items["png"]["name"]) == 0.0, scope


@pytest.mark.parametrize(
    "scope,transform", [("original", False), ("original", True), ("canvas", True)]
)
def test_transparent_png_does_not_replace_a_disk_pdf_with_a_different_plot(
    project, scope, transform
):
    from PIL import Image

    client, root = project
    _write_disk_figure(root)
    # 同名脚本已改动，磁盘原件只有黑色折线。去背景不能把数据换成新脚本的红色直线。
    changed = SCRIPT.replace('[0, 1, 0], color="black"', '[1, 1, 1], color="red", lw=10')
    (root / "plot.py").write_text(changed, encoding="utf-8")
    _run_script(client)
    req = _spec("F.pdf", scope, ["pdf", "png", "tiff"], "transparent")
    if transform:
        panel = req["original"] if scope == "original" else req["canvas"]["objects"][0]
        panel.update(
            w_mm=76.2,
            h_mm=50.8,
            crop={"x": 0.1, "y": 0.1, "w": 0.8, "h": 0.8},
            flip_h=True,
            rotation=90,
        )
    response = client.post("/api/export", json=req)
    body = response.get_json()
    assert response.status_code == 200 and body["status"] == "done", body
    for item in body["outputs"]:
        path = Path(body["export_dir"]) / item["name"]
        if item["format"] == "pdf":
            with pymupdf.open(path) as doc:
                pix = doc[0].get_pixmap(dpi=100, alpha=False)
                rgb = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        else:
            with Image.open(path) as image:
                rgb = image.convert("RGB")
        r, g, b = (ch.tobytes() for ch in rgb.split())
        assert r == g == b and min(r) < 25 and max(r) > 240, item["format"]
        if item["format"] != "pdf":
            assert item["background"] == "page_transparent"
    assert any("transparent figure background unavailable" in w for w in body["warnings"])


def test_transparent_canvas_reuses_the_same_cropped_photo_across_both_passes(project, monkeypatch):
    from PIL import Image

    client, root = project
    photo = root / "setup.png"
    old = (235, 115, 22)
    Image.new("RGB", (80, 60), old).save(photo)
    _write_disk_figure(root)
    _run_script(client)
    req = _spec("F.pdf", "canvas", ["pdf", "png", "tiff"], "transparent")
    req["canvas"]["objects"].append(
        {
            "type": "panel",
            "id": "setup.png",
            "x_mm": 85,
            "y_mm": 10,
            "w_mm": 30,
            "h_mm": 30,
            "crop": {"x": 0.25, "y": 0, "w": 0.75, "h": 1},
            "flip_h": True,
        }
    )
    produce = m._export_produce_plain
    passes = []

    def replace_after_vector(job, *args, **kwargs):
        result = produce(job, *args, **kwargs)
        passes.append(job.request.formats)
        if job.request.has_vector:
            Image.new("RGB", (80, 60), "blue").save(photo)
            # 另一张图被移走时也不能换图。三种格式都要保持作业开始时的内容。
            (root / "F.pdf").unlink()
        return result

    monkeypatch.setattr(m, "_export_produce_plain", replace_after_vector)
    out, files = _export(client, req)
    assert passes == [("pdf",), ("png", "tiff")]
    for fmt in ("pdf", "png", "tiff"):
        target = out / files[fmt]["name"]
        if fmt == "pdf":
            with pymupdf.open(target) as doc:
                pix = doc[0].get_pixmap(dpi=100, alpha=False)
                rgb = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        else:
            with Image.open(target) as img:
                rgb = img.convert("RGB")
        assert rgb.getpixel((394, 98)) == old, fmt
        assert rgb.getpixel((30, 30)) == (255, 255, 255), fmt


@pytest.mark.parametrize("changed", [False, True])
@pytest.mark.parametrize("flip", [False, True])
def test_transparent_job_takes_eps_only_from_a_replay_of_the_frozen_original(
    project, monkeypatch, flip, changed
):
    from concurrent.futures import ThreadPoolExecutor

    client, root = project
    _write_disk_figure(root, title="Source title")
    _run_script(client)
    pool.shutdown_all(figures_dir=str(root), wait=True)
    freeze = m._freeze_original_source
    calls = []

    def rebuild_after_freeze(*args, **kwargs):
        frozen = freeze(*args, **kwargs)
        if not calls:
            if changed:
                script = (root / "plot.py").read_text(encoding="utf-8")
                (root / "plot.py").write_text(
                    script.replace("Source title", "Other title"), encoding="utf-8"
                )
            with ThreadPoolExecutor(max_workers=1) as executor:
                calls.append(executor.submit(_run_script, m.app.test_client()).result(timeout=60))
        return frozen

    monkeypatch.setattr(m, "_freeze_original_source", rebuild_after_freeze)
    req = _spec("F.pdf", "original", ["eps", "png"], "transparent")
    req["original"].update(w_mm=76.2, h_mm=50.8, flip_h=flip)
    response = client.post("/api/export", json=req)
    body = response.get_json()
    assert response.status_code == 200 and calls, body
    outputs = {o["format"]: o for o in body["outputs"]}
    assert outputs["png"]["status"] == "done"
    if changed:
        assert outputs["eps"]["error"]["code"] == "eps_source_unverified", body
    else:
        assert outputs["eps"]["status"] == "done", body
        assert outputs["png"]["background"] == "figure_transparent"


def test_transparency_respects_two_different_choices_for_the_same_pdf(project):
    import numpy as np
    from PIL import Image

    client, root = project
    _write_disk_figure(root)
    (root / "plot.py").write_text(
        SCRIPT.replace('color="black"', 'color="red", lw=8'), encoding="utf-8"
    )
    _run_script(client)
    req = _spec("F.pdf", "canvas", ["png", "pdf"], "transparent")
    req["canvas"]["page_w_mm"] = 180
    disk = req["canvas"]["objects"][0]
    req["canvas"]["objects"].append(
        {
            **disk,
            "x_mm": 95,
            "flip_v": True,
            "overrides": [{"gid": "figure", "prop": "frame", "value": "savefig"}],
        }
    )
    out, files = _export(client, req)
    with Image.open(out / files["png"]["name"]) as image:
        rgba = np.array(image.convert("RGBA"))
    # 左边保留磁盘原件，右边用户明确采用了脚本重画。两张使用同一个文件 id。
    red = (rgba[:, :, 0] > 200) & (rgba[:, :, 1] < 20) & (rgba[:, :, 3] > 240)
    half = image.width // 2
    assert not red[:, :half].any() and red[:, half:].sum() > 100
    assert rgba[30, 30, 3] == 255
    assert rgba[30, half + 30, 3] == 0


def test_a_figure_without_a_script_keeps_page_only_transparency(project):
    """没有脚本的图（磁盘 PDF）保持原样：只去页面底，不碰它自己画的底色。"""
    client, root = project
    doc = pymupdf.open()
    page = doc.new_page(width=200, height=150)
    page.draw_rect(pymupdf.Rect(0, 0, 200, 150), color=None, fill=(1, 1, 1))
    page.draw_rect(pymupdf.Rect(10, 10, 90, 90), color=None, fill=(0.1, 0.2, 0.8))
    doc.save(root / "plain.pdf")
    doc.close()
    out, items = _export(client, _spec("plain.pdf", "original", ["png"], "transparent"))
    assert _alpha_share(out / items["png"]["name"]) == 0.0


def test_the_transparent_flag_reaches_every_control_plane_only_when_asked():
    """各控制面区分导出时去底和复现原件底色，旧调用不带新字段。"""
    import threading

    from tavotto.engine import bridge, nativesession, pool

    for worker_type in (
        pool.EngineWorker,
        pool.WorkerdWorker,
        nativesession.NativeSession,
        bridge.BridgeSession,
    ):
        if worker_type is nativesession.NativeSession:
            worker = nativesession.NativeSession(session_id="transparent", descriptor={})
        else:
            worker = object.__new__(worker_type)
            worker._figure_lock = threading.RLock()
            worker._require_consistent = lambda stem: None
            worker._note_temporary = lambda stem, response: None
        worker.built = True
        sent = []

        def request(payload, timeout, sent=sent):
            sent.append(payload)
            return {"path": "out.pdf"}

        def call(cmd, timeout, *, stem, payload, sent=sent):
            sent.append({"cmd": cmd, "stem": stem, **payload})
            return {"path": "out.pdf"}

        worker.request = worker._request = request
        worker._call = call
        worker.export("F", [], "out.pdf", dpi=300)
        worker.export("F", [], "out.pdf", dpi=300, transparent=True)
        worker.export("F", [], "out.eps", "eps", require_built=True, saved_background_from="png")
        assert "transparent" not in sent[0], worker_type
        assert sent[1]["transparent"] is True, worker_type
        assert all("saved_background_from" not in row for row in sent[:2]), worker_type
        assert sent[2]["saved_background_from"] == "png" and "transparent" not in sent[2]


WIRE_PROBE = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
import matplotlib
matplotlib.use("Agg")
from pathlib import Path
import figcapture, figsession, wireproto
import matplotlib.pyplot as plt

out = Path(sys.argv[2])
fig, ax = plt.subplots(figsize=(3, 2))
ax.plot([0, 1], [0, 1])
session = figsession.LiveFigureSession(out / "preview", preview_dpi=40)
session.add_figure("F", fig, figcapture.SOURCE_PYPLOT)
session.instrument_all()
handler = wireproto.V1Handler(session)
pdf, svg = out / "o.pdf", out / "o.svg"
codes = []
for i, bad in enumerate([
    {"format": "pdf", "transparent": "yes"},
    {"format": "pdf", "transparent": 1},
    {"format": "png", "transparent": True},
    {"format": "pdf", "svg_path": str(svg), "transparent": True},
    {"format":"eps", "saved_background_from":"png"},
    {"format":"eps", "require_built":True, "saved_background_from":{"facecolor":"red"}},
    {"format":"eps", "require_built":True, "saved_background_from":"unknown"},
    {"format":"pdf", "require_built":True, "saved_background_from":"png", "transparent":True},
    {"format":"eps", "require_built":True, "saved_background_from":"pdf",
        "patches":[{"gid":"figure","prop":"facecolor","value":"red"}]},
]):
    response = wireproto.respond(handler, {"protocol_version": 1, "request_id": f"t{i}",
        "cmd": "export", "stem": "F", "payload": {"path": str(pdf), **bad}})
    codes.append(response["error"]["code"] if not response["ok"] else "ok")
print(json.dumps(codes))
"""


def test_the_wire_protocol_only_accepts_a_strict_boolean_for_pdf_without_svg(tmp_path):
    import subprocess

    engine = Path(m.__file__).parent / "engine"
    done = subprocess.run(
        [sys.executable, "-c", WIRE_PROBE, str(engine), str(tmp_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout.strip().splitlines()[-1]) == ["bad_request"] * 9


def _write_disk_figure(root, *, title=None):
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(3, 2))
    ax.plot([0, 1, 2], [0, 1, 0], color="black")
    if title is not None:
        ax.set_title(title)
    fig.savefig(root / "F.pdf")
    fig.savefig(root / "F.png", dpi=100)
    plt.close(fig)


@pytest.mark.parametrize("scope", ["original", "canvas"])
def test_a_zero_edit_scripted_bitmap_is_never_swapped_for_a_redraw(project, scope, monkeypatch):
    """磁盘位图能不能换成脚本重画归 ADR 0139 的采用闸管，导出不绕过它：这里只去页面底，不跑脚本。"""
    client, root = project
    _write_disk_figure(root)
    _run_script(client)

    def deny(*args, **kwargs):
        pytest.fail("a zero-edit bitmap must not be re-executed by the transparent pass")

    monkeypatch.setattr(m, "_serialize_figure_with_worker", deny)
    spec = _spec("F.png", scope, ["png"], "transparent")
    if scope == "original":
        spec["original"]["source_kind"] = "raster"
    out, items = _export(client, spec)
    assert items["png"]["status"] == "done"


@pytest.mark.parametrize("scope", ["original", "canvas"])
def test_a_failing_script_falls_back_to_page_only_transparency_with_a_warning(project, scope):
    """脚本现在跑不通：本来能成的导出不能因此失败——退回磁盘原件、只去页面底，并在 warnings 里留一条。"""
    client, root = project
    _write_disk_figure(root)
    _run_script(client)
    pool.shutdown_all(figures_dir=str(root), wait=True)  # 冷：下一次导出要现跑脚本
    (root / "plot.py").write_text("def main():\n    raise RuntimeError('boom')\n", encoding="utf-8")
    response = client.post("/api/export", json=_spec("F.pdf", scope, ["png"], "transparent"))
    assert response.status_code == 200, response.get_json()
    body = response.get_json()
    assert body["status"] == "done", body
    item = next(o for o in body["outputs"] if o["format"] == "png")
    assert item["status"] == "done"
    # 退回的是磁盘原件：只有页面底透明，图自己的白底还在——图中心那个像素仍是不透明的
    centre = (0.5, 0.5) if scope == "original" else (43.0 / 120, 30.5 / 90)
    assert _alpha_at(Path(body["export_dir"]) / item["name"], *centre) == 255
    assert any("transparent figure background unavailable" in w for w in body["warnings"]), body


@pytest.mark.parametrize("scope", ["original", "canvas"])
def test_outputs_say_whether_the_figure_fill_or_only_the_page_was_dropped(project, scope):
    """输出与报告如实说背景（#2663 的 `background`）：有脚本、真重画透明 → `figure_transparent`；
    同一作业的 PDF 不变；没有脚本 / 脚本跑不通 → 仍是 `page_transparent`。"""
    client, root = project
    source = _run_script(client)
    _, items = _export(client, _spec(source, scope, ["png", "pdf"], "transparent"))
    assert items["png"]["background"] == "figure_transparent", items["png"]
    assert items["pdf"].get("background") != "figure_transparent", items["pdf"]

    _write_disk_figure(root)
    pool.shutdown_all(figures_dir=str(root), wait=True)
    (root / "plot.py").write_text("def main():\n    raise RuntimeError('boom')\n", encoding="utf-8")
    _, items = _export(client, _spec("F.pdf", scope, ["png"], "transparent"))
    assert items["png"]["background"] == "page_transparent", items["png"]


def test_the_report_names_figure_transparency_only_when_a_file_carries_it():
    from tavotto import app as m
    from tavotto.engine import exportjob

    class Req:
        formats = ("png", "pdf")
        background = "transparent"

    both = [
        {"format": "png", "background": exportjob.BG_FIGURE_TRANSPARENT},
        {"format": "pdf", "background": exportjob.BG_AS_SOURCE},
    ]
    assert m._style_check_delivery(Req, both)["background"] == "figure_transparent"
    page = [{"format": "png", "background": exportjob.BG_PAGE_TRANSPARENT}]
    assert m._style_check_delivery(Req, page)["background"] == "page_transparent"


def test_an_edited_panel_and_an_opaque_bitmap_on_one_canvas(project):
    """体验报告 v3.1 E2 的原场景：同一张画布上，带编辑的有脚本图透明（alpha = 0 的像素占大头），
    没有脚本的不透明 PNG 原件按既有设计只去页面底、整块仍不透明（界面另有一行说明）。"""
    client, root = project
    _write_disk_figure(root)
    _run_script(client)
    import pymupdf

    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 40), False)
    pix.set_rect(pix.irect, (200, 30, 30))
    pix.save(str(root / "opaque.png"))
    spec = _spec("F.pdf", "canvas", ["png"], "transparent")
    edited = spec["canvas"]["objects"][0]
    edited["overrides"] = [{"gid": "figure", "prop": "frame", "value": "savefig"}]
    spec["canvas"]["page_w_mm"] = 200
    spec["canvas"]["objects"].append(
        {
            "type": "panel",
            "id": "opaque.png",
            "x_mm": 100,
            "y_mm": 5,
            "w_mm": 60,
            "h_mm": 40,
            "overrides": [],
        }
    )
    out, items = _export(client, spec)
    path = out / items["png"]["name"]
    # 编辑过的图所在区域（左上，x 5–81 mm / y 5–56 mm）：背景透明
    assert _alpha_at(path, 0.12, 0.2) == 0
    # 不透明的 PNG 原件所在区域（x 100–160 mm / y 5–45 mm）：保持不透明
    assert _alpha_at(path, 0.65, 0.3) == 255
    assert "transparent figure background unavailable" not in " ".join(
        items["png"].get("warnings", [])
    )


# ---- 带保存快照（figureSnapshot）的面板（#2863）-----------------------------------------------
# 排版保存时每个有脚本的面板都会铸一份快照；之后画布里的导出走「按快照出」，快照里的 PDF 是不透明的存档。
# 以前「透明那一遍」把带快照的面板整个排除在外，PNG 仍是满屏不透明白。


def _snapshot_document(source, patches):
    return {
        "schema": 3,
        "project": {"id": "p", "name": "Saved figure"},
        "canvases": [
            {
                "id": "c",
                "name": "Figure 1",
                "page": {"w": 120, "h": 90},
                "objects": [
                    {"id": "panel", "type": "panel", "fileId": source, "overrides": patches}
                ],
                "guides": [],
            }
        ],
        "activeCanvasId": "c",
        "createdAt": 0,
        "updatedAt": 1,
    }


def _mint_snapshot(client, source, *, edited):
    """走真实的保存路径铸一份快照；返回 `(patches, reference)`。`edited` 时带一条真实编辑（线色）。"""
    patches = []
    if edited:
        manifest = client.post("/api/engine/render", json={"id": source, "patches": []}).get_json()[
            "manifest"
        ]
        gid = next(
            el["gid"]
            for el in manifest["elements"]
            if el.get("role") == "line"
            and any(p["prop"] == "color" for p in el.get("editable", []))
        )
        patches = [{"gid": gid, "prop": "color", "value": "#005585"}]
    rendered = client.post("/api/engine/render", json={"id": source, "patches": patches})
    assert rendered.status_code == 200, rendered.get_json()
    saved = client.post(
        "/api/layouts/first?target=project", json=_snapshot_document(source, patches)
    )
    assert saved.status_code == 200, saved.get_json()
    reference = saved.get_json()["figure_snapshots"]["panel"]
    assert reference and reference["receiptId"], saved.get_json()
    return patches, reference


def _snapshot_spec(source, scope, patches, reference, background):
    spec = _spec(source, scope, ["png"], background)
    target = spec["original"] if scope == "original" else spec["canvas"]["objects"][0]
    target["overrides"] = patches
    target["figure_snapshot"] = reference
    return spec


@pytest.mark.parametrize("edited", [False, True], ids=["zero-edit", "with-overrides"])
@pytest.mark.parametrize("scope", ["original", "canvas"])
def test_transparent_png_of_a_panel_with_a_saved_snapshot_drops_the_figure_fills(
    project, scope, edited
):
    client, _ = project
    source = _run_script(client)
    patches, reference = _mint_snapshot(client, source, edited=edited)
    out, items = _export(client, _snapshot_spec(source, scope, patches, reference, "transparent"))
    assert _alpha_share(out / items["png"]["name"]) > 0.5
    if scope == "canvas":
        assert _alpha_at(out / items["png"]["name"], 8 / 120, 8 / 90) == 0
    # 白底照旧不透明：只有勾了透明背景才变
    out, items = _export(client, _snapshot_spec(source, scope, patches, reference, "white"))
    assert _alpha_share(out / items["png"]["name"]) == 0.0


def test_transparent_png_with_a_snapshot_is_transparent_when_the_live_figure_is_gone(project):
    """活 Figure 不在了（重开项目 / 会话被回收）：不重跑脚本，直接去掉存档图的页面底与图区底（用户 12-14 选 A）。"""
    client, root = project
    source = _run_script(client)
    patches, reference = _mint_snapshot(client, source, edited=True)
    pool.shutdown_all(figures_dir=str(root), wait=True)
    m.reset_projects()
    m.open_project(str(root))
    spec = _snapshot_spec(source, "canvas", patches, reference, "transparent")
    # 面板铺满整页，四角就是图的四角
    spec["canvas"]["page_w_mm"], spec["canvas"]["page_h_mm"] = 76.2, 50.8
    obj = spec["canvas"]["objects"][0]
    obj["x_mm"], obj["y_mm"] = 0, 0
    out, items = _export(client, spec)
    assert items["png"]["status"] == "done"
    png = out / items["png"]["name"]
    for fx, fy in ((0.002, 0.002), (0.998, 0.002), (0.002, 0.998), (0.998, 0.998)):
        assert _alpha_at(png, fx, fy) == 0, (fx, fy)
    # 图区底也去掉了：绘图区里远离曲线的空白处同样透明
    assert _alpha_at(png, 0.6, 0.2) == 0
    # 曲线 / 文字仍在
    assert _alpha_share(png) < 1.0


def test_archive_background_strip_keeps_other_white_elements():
    """只摘 SVG 确认的页面底 / 图区底；图里白色的柱与图例框保留。"""
    import io

    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from tavotto.engine import archivebg

    fig, (a1, a2) = plt.subplots(1, 2, figsize=(4, 2))
    a1.bar([0, 1], [3, 4], color="white", edgecolor="black")
    a2.plot([0, 1], [0, 1], label="x")
    a2.legend()
    pdf, svg = io.BytesIO(), io.BytesIO()
    fig.savefig(pdf, format="pdf")
    fig.savefig(svg, format="svg")
    plt.close(fig)

    def white_rects(data):
        doc = pymupdf.open(stream=data, filetype="pdf")
        try:
            return len(
                [
                    d
                    for d in doc[0].get_drawings()
                    if d.get("fill") == (1.0, 1.0, 1.0) and d.get("fill_opacity", 1) > 0
                ]
            )
        finally:
            doc.close()

    before = white_rects(pdf.getvalue())
    stripped, removed, wanted = archivebg.strip_backgrounds(pdf.getvalue(), svg.getvalue())
    assert wanted == 3 and removed == 3  # 页面底 + 两个图区底
    after = white_rects(stripped)
    assert after == before - 3  # 白柱（2 根）与图例框原样在
    assert after >= 3


def test_archive_background_strip_does_nothing_it_cannot_confirm():
    import io

    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from tavotto.engine import archivebg

    fig, ax = plt.subplots(figsize=(3, 2))
    ax.plot([0, 1], [0, 1])
    pdf = io.BytesIO()
    fig.savefig(pdf, format="pdf")
    plt.close(fig)
    assert archivebg.strip_backgrounds(pdf.getvalue(), b"<svg/>") == (None, 0, 0)
    other = io.BytesIO()
    fig2, ax2 = plt.subplots(figsize=(5, 4))
    fig2.savefig(other, format="svg")
    plt.close(fig2)
    # 配对 SVG 的几何对不上 PDF：一个也不摘
    assert archivebg.strip_backgrounds(pdf.getvalue(), other.getvalue())[:2] == (None, 0)


def _archive_pair(build):
    """用 `build(fig)` 画一张图，回 (pdf 字节, svg 字节)。"""
    import io

    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig = plt.figure(figsize=(3, 2))
    build(fig)
    pdf, svg = io.BytesIO(), io.BytesIO()
    fig.savefig(pdf, format="pdf")
    fig.savefig(svg, format="svg")
    plt.close(fig)
    return pdf.getvalue(), svg.getvalue()


def _filled_rects(data):
    doc = pymupdf.open(stream=data, filetype="pdf")
    try:
        return [
            tuple(round(v, 1) for v in d["rect"])
            for d in doc[0].get_drawings()
            if d.get("fill") is not None and d.get("fill_opacity", 1) > 0
        ]
    finally:
        doc.close()


def test_archive_strip_keeps_a_data_bar_that_is_the_first_patch_of_an_axis_off_axes():
    """`set_axis_off()` 的轴里第一个 patch_* 是 `clip_on=False` 的柱子不是图区底：保留它，并如实报「应摘」多于「摘掉」。"""
    from matplotlib.patches import Rectangle

    from tavotto.engine import archivebg

    def build(fig):
        ax = fig.add_axes((0.2, 0.2, 0.6, 0.6))
        ax.set_axis_off()
        ax.add_patch(
            Rectangle(
                (0.1, 0.0), 0.3, 0.7, facecolor="#cc3311", clip_on=False, transform=ax.transAxes
            )
        )

    pdf, svg = _archive_pair(build)
    before = _filled_rects(pdf)
    stripped, removed, wanted = archivebg.strip_backgrounds(pdf, svg)
    assert wanted == 2 and removed == 1  # 页面底摘了；那根柱子不能证明是图区底，保留并计入「应摘」
    after = _filled_rects(stripped)
    assert len(after) == len(before) - 1
    # 红柱仍在
    doc = pymupdf.open(stream=stripped, filetype="pdf")
    try:
        reds = [
            d for d in doc[0].get_drawings() if d.get("fill") and abs(d["fill"][0] - 0.8) < 0.01
        ]
    finally:
        doc.close()
    assert len(reds) == 1


def test_archive_strip_keeps_a_clip_off_bar_when_the_axes_patch_is_hidden():
    """图区底被隐藏、轴与刻度仍在：第一个 patch_* 是柱子，刻度锚点不会都落在它的边上，保留。"""
    from matplotlib.patches import Rectangle

    from tavotto.engine import archivebg

    def build(fig):
        ax = fig.add_axes((0.2, 0.2, 0.6, 0.6))
        ax.patch.set_visible(False)
        ax.set_xlim(0, 3)
        ax.set_ylim(0, 3)
        ax.add_patch(Rectangle((0.5, 0), 1.0, 2.0, facecolor="#cc3311", clip_on=False))

    pdf, svg = _archive_pair(build)
    stripped, removed, wanted = archivebg.strip_backgrounds(pdf, svg)
    assert wanted == 2 and removed == 1
    doc = pymupdf.open(stream=stripped, filetype="pdf")
    try:
        reds = [
            d for d in doc[0].get_drawings() if d.get("fill") and abs(d["fill"][0] - 0.8) < 0.01
        ]
    finally:
        doc.close()
    assert len(reds) == 1


def test_archive_strip_still_removes_the_axes_patch_of_a_despined_plot():
    """去掉边框线但刻度还在的常见图（despine）：刻度锚点仍挨着图区边界，图区底照常摘。"""
    from tavotto.engine import archivebg

    def build(fig):
        ax = fig.add_axes((0.2, 0.2, 0.6, 0.6))
        ax.plot([0, 1], [0, 1])
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)

    pdf, svg = _archive_pair(build)
    _, removed, wanted = archivebg.strip_backgrounds(pdf, svg)
    assert (removed, wanted) == (2, 2)


def test_archive_strip_reports_a_polar_axes_background_it_cannot_handle():
    """极坐标等非矩形图区底认不出：不能算「完整成功」，应摘 > 摘掉，由调用方保留提示。"""
    from tavotto.engine import archivebg

    def build(fig):
        ax = fig.add_axes((0.2, 0.2, 0.6, 0.6), projection="polar")
        ax.plot([0, 1, 2], [1, 2, 1])

    pdf, svg = _archive_pair(build)
    stripped, removed, wanted = archivebg.strip_backgrounds(pdf, svg)
    assert wanted == 2 and removed == 1 and removed < wanted
    assert stripped is not None


def test_archive_strip_goes_through_the_pdfbackend_contract_not_pikepdf():
    """engine 侧不 import pikepdf：PDF 改写经 `pdfbackend`（实现在 rendercore 适配层）。"""
    import ast

    from tavotto.engine import archivebg

    tree = ast.parse(Path(archivebg.__file__).read_text(encoding="utf-8"))
    imported = {
        (n.module if isinstance(n, ast.ImportFrom) else a.name).split(".")[0]
        for n in ast.walk(tree)
        if isinstance(n, (ast.Import, ast.ImportFrom))
        for a in (n.names if isinstance(n, ast.Import) else [None])
    }
    assert "pikepdf" not in imported
