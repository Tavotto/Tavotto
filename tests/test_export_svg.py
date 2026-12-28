"""Desktop SVG pipeline: real capture, snapshot reopen, partial and safe publication."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import shutil
import sys
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

import pytest

from tavotto import app as m
from tavotto.engine import (
    exportjob,
    figcapture,
    patchspec,
    pool,
    project_watch,
    runconfig,
    runenv,
    runtimeasset,
    scriptstyle,
    svgstore,
    svgtextstore,
    workdir,
)

SCRIPT = """import matplotlib.pyplot as plt

def main():
    fig, ax = plt.subplots(figsize=(3, 2))
    ax.plot([0, 1, 2], [0, 1, 0])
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
    # 画布合成走 RenderCore 共享子进程；不关会漏给同一 xdist worker 里后面的用例（hang_watchdog 的「没有子进程」断言）
    from tavotto.rendercore import renderhost

    renderhost.shutdown_shared()


def spec(source, *, scope="canvas", formats=("svg",), patches=None, strict=False, reference=None):
    common = {
        "scope": scope,
        "filename": "result",
        "formats": list(formats),
        "overwrite": "replace",
    }
    if strict:
        common["inspection"] = {"mode": "strict"}
    if scope == "original":
        common["original"] = {
            "figure_id": source,
            "overrides": patches or [],
            "source_kind": "vector",
        }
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
                    "overrides": patches or [],
                },
                {
                    "type": "text",
                    "id": "caption",
                    "text": "标题 E=mc^{2}",
                    "x_mm": 5,
                    "y_mm": 65,
                    "w_mm": 100,
                    "h_mm": 10,
                    "size_pt": 12,
                },
                {
                    "type": "arrow",
                    "id": "arrow",
                    "x_mm": 80,
                    "y_mm": 20,
                    "w_mm": 15,
                    "h_mm": 10,
                    "start": {"rx": 0, "ry": 0},
                    "end": {"rx": 1, "ry": 1},
                },
            ],
        }
    if reference is not None:
        if scope == "original":
            common["original"]["figure_snapshot"] = reference
        else:
            common["canvas"]["objects"][0]["figure_snapshot"] = reference
    return common


def output(client, value):
    response = client.post("/api/export", json=value)
    assert response.status_code == 200, response.get_json()
    body = response.get_json()
    return body, {o["format"]: o for o in body["outputs"]}


def assert_svg(body, item, *, scope="original", text=None):
    assert item["status"] == "done", body
    path = Path(body["export_dir"]) / item["name"]
    data = path.read_bytes()
    assert not data.startswith(b"\x89PNG")
    root = ET.fromstring(data)
    assert root.tag == "{http://www.w3.org/2000/svg}svg"
    texts = list(root.iter("{http://www.w3.org/2000/svg}text"))
    if text is None:
        text = scope == "canvas"
    if text and scope == "original":
        # 规格变更（ADR 0144，用户追加裁决）：按原图导出的 matplotlib 图也默认留 <text>（独立的 fonttype=none 一路）
        assert texts and any("Source title" in "".join(t.itertext()) for t in texts)
    elif scope == "canvas":
        # 规格变更（ADR 0144）：画布合成由 RenderCore 写 SVG，文字默认留成 <text>（可在 Office 里编辑）。
        assert texts and all((t.text or "").strip() for t in texts)
    else:
        # 已存快照 / 回退路径交的是 path 基准那份（#1185 等价证人）：文字仍是轮廓。
        assert not texts
        assert list(root.iter("{http://www.w3.org/2000/svg}path"))
    return data


def run_script(client):
    response = client.post("/api/registry/probe", json={"script": "plot.py"})
    assert response.status_code == 200, response.get_json()
    assert response.get_json().get("registered"), response.get_json()
    return figcapture.runtime_asset_id("plot.py", "F")


@pytest.mark.parametrize("scope", ["original", "canvas"])
def test_first_script_run_without_edits_and_saved_cold_reopen(project, monkeypatch, scope):
    client, root = project
    source = run_script(client)
    body, outputs = output(client, spec(source, scope=scope, strict=True))
    assert_svg(body, outputs["svg"], scope=scope, text=True)
    saved = client.post("/api/layouts/first?target=project", json=document(source, []))
    assert saved.status_code == 200, saved.get_json()
    reference = saved.get_json()["figure_snapshots"]["panel"]
    pool.shutdown_all(figures_dir=str(root), wait=True)
    m.reset_projects()
    m.open_project(str(root))
    monkeypatch.setattr(pool, "get", lambda *a, **k: pytest.fail("SVG export reran the script"))
    body, outputs = output(
        client, spec(source, scope=scope, formats=("svg", "pdf"), reference=reference)
    )
    assert body["status"] == "done", body
    assert_svg(body, outputs["svg"], scope=scope)
    assert outputs["pdf"]["status"] == "done"
    body, outputs = output(client, spec(source, scope=scope, strict=True, reference=reference))
    assert_svg(body, outputs["svg"], scope=scope)


def test_opaque_pdf_failure_is_per_format_and_names_source(project):
    import pikepdf

    client, root = project
    pdf = pikepdf.new()
    pdf.add_blank_page(page_size=(200, 100))
    pdf.save(root / "external.pdf")
    for scope in ("original", "canvas"):
        body, outputs = output(client, spec("external.pdf", scope=scope, formats=("pdf", "svg")))
        assert body["status"] == "partial", body
        assert outputs["pdf"]["status"] == "done"
        assert outputs["svg"]["status"] == "failed"
        assert "external.pdf" in json.dumps(outputs["svg"]["error"])


def test_raster_original_exports_an_image_svg_without_a_script_rerun(project, monkeypatch):
    import struct
    import zlib

    client, root = project

    def chunk(kind, data):
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    png = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00"))
        + chunk(b"IEND", b"")
    )
    (root / "scan.png").write_bytes(png)
    value = spec("scan.png", scope="original", formats=("svg",))
    value["original"]["source_kind"] = "raster"

    def deny(*args, **kwargs):
        pytest.fail("Static raster SVG must not rerun a script")

    monkeypatch.setattr(m, "_serialize_figure", deny)
    response = client.post("/api/export", json=value)
    assert response.status_code == 200, response.get_json()
    result = response.get_json()
    item = next(o for o in result["outputs"] if o["format"] == "svg")
    assert item["status"] == "done"
    assert item["vector"] is False
    svg = ET.fromstring((Path(result["export_dir"]) / item["name"]).read_bytes())
    assert len(svg.findall(".//{http://www.w3.org/2000/svg}image")) == 1


def test_svg_companion_safety_failure_preserves_pdf(project, monkeypatch):
    client, root = project
    source = run_script(client)
    rendered = client.post("/api/engine/render", json={"id": source, "patches": []})
    assert rendered.status_code == 200, rendered.get_json()
    real = m._normalize_worker_svg

    def reject(path, expected=None):
        raise ValueError("unsafe SVG fixture")

    monkeypatch.setattr(m, "_normalize_worker_svg", reject)
    body, outputs = output(client, spec(source, formats=("pdf", "svg")))
    assert body["status"] == "partial", body
    assert outputs["pdf"]["status"] == "done"
    assert outputs["svg"]["status"] == "failed"
    monkeypatch.setattr(m, "_normalize_worker_svg", real)


def document(source, patches):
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


def _make_disk_pdf(root):
    import subprocess

    subprocess.run(
        [sys.executable, "-c", "import runpy; runpy.run_path('plot.py')['main']()"],
        cwd=root,
        env={**os.environ, "MPLBACKEND": "agg"},
        check=True,
    )


@pytest.mark.parametrize("edited", [False, True])
def test_selected_png_requires_its_byte_guard_after_save(tmp_path, monkeypatch, edited):
    import test_selected_figsize_policy as strict

    monkeypatch.setattr(strict, "WORKER_PY", sys.executable)
    monkeypatch.setitem(m.app.config, "TESTING", True)

    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TAVOTTO_WORKER_PYTHON", sys.executable)
    monkeypatch.setenv("MPLCONFIGDIR", str(tmp_path / "mpl"))
    source = strict._project(tmp_path)
    expected = {k: source[k] for k in ("bytes_sha256", "size_bytes")}
    patches = [strict.FRAME]
    if edited:
        patches.append({"gid": "axes_0.title", "prop": "fontsize", "value": 17})
    doc = document("same.png", patches)
    panel = doc["canvases"][0]["objects"][0]
    panel["artifactValidation"] = {
        "version": 1,
        "requiredFrame": "figsize",
        "sourceId": "same.png",
        "bytesSha256": expected["bytes_sha256"],
        "sizeBytes": expected["size_bytes"],
    }
    m.reset_projects()
    m.open_project(str(tmp_path))
    try:
        client = m.app.test_client()
        draw = client.post(
            "/api/engine/render",
            json={
                "id": "same.png",
                "source_policy": strict.STRICT,
                "expected_source": expected,
                "patches": patches,
                "inline_svg": True,
            },
        )
        assert draw.status_code == 200, draw.get_json()

        def unexpected(*args, **kwargs):
            pytest.fail("ordinary disk archiving would bypass selected PNG byte validation")

        monkeypatch.setattr(m, "_execution_source", unexpected)
        saved = client.put("/api/autosave/d_guard", json=doc)
        assert saved.status_code == 200, saved.get_json()
        assert not saved.get_json().get("figure_snapshots")
        if edited:
            assert saved.get_json()["svg_snapshot_warnings"] == ["same.png"]
        restored = client.get("/api/autosave/d_guard").get_json()
        assert restored["canvases"][0]["objects"] == [panel]
    finally:
        pool.shutdown_all(figures_dir=str(tmp_path), wait=True)
        m.reset_projects()
        project_watch.stop()


def test_automatic_frame_without_an_edit_does_not_archive_a_live_disk_source(project, monkeypatch):
    client, root = project
    _make_disk_pdf(root)
    patches = [{"gid": "figure", "prop": "frame", "value": "savefig"}]
    # Applying the canvas default on open is not an edit. A document save
    # must not promote it to an executed archive or change the current marker.
    draw = client.post("/api/engine/render", json={"id": "F.pdf", "patches": patches})
    assert draw.status_code == 200, draw.get_json()

    def unexpected(*args, **kwargs):
        pytest.fail("automatic frame caused an unnecessary PDF/SVG export or publication")

    monkeypatch.setattr(m, "_execution_source", unexpected)
    monkeypatch.setattr(svgstore, "save", unexpected)
    doc = document("F.pdf", patches)
    saved = client.put("/api/autosave/d_frame", json=doc)
    assert saved.status_code == 200, saved.get_json()
    assert not saved.get_json().get("svg_snapshot_warnings")
    assert not saved.get_json().get("figure_snapshots")
    restored = client.get("/api/autosave/d_frame").get_json()
    assert restored["canvases"][0]["objects"] == doc["canvases"][0]["objects"]


def test_ordinary_disk_edit_autosaves_the_exact_pair_for_cold_export(project, monkeypatch):
    client, root = project
    _make_disk_pdf(root)
    original = (root / "F.pdf").read_bytes()
    patches = [
        {"gid": "figure", "prop": "frame", "value": "savefig"},
        {"gid": "axes_0.title", "prop": "fontsize", "value": 15.5},
    ]
    # No /registry/probe and no explicit "run script" before editing.
    draw = client.post("/api/engine/render", json={"id": "F.pdf", "patches": patches})
    assert draw.status_code == 200, draw.get_json()

    def no_execution(*args, **kwargs):
        pytest.fail("save or cold export executed the user's script")

    monkeypatch.setattr(pool, "get", no_execution)
    save = client.put("/api/autosave/d_disk", json=document("F.pdf", patches))
    assert save.status_code == 200, save.get_json()
    assert "svg_snapshot_warnings" not in save.get_json()
    reference = save.get_json()["figure_snapshots"]["panel"]
    assert reference["patchHash"] == patchspec.patch_hash(patches)
    pool.shutdown_all(figures_dir=str(root), wait=True)
    m.reset_projects()
    m.open_project(str(root))
    panel = client.get("/api/autosave/d_disk").get_json()["canvases"][0]["objects"][0]
    assert panel["overrides"] == patches
    assert panel["figureSnapshot"] == reference
    body, outputs = output(
        client,
        spec(
            "F.pdf", scope="original", formats=("pdf", "svg"), patches=patches, reference=reference
        ),
    )
    # 文字版是保存时同一次绘制旁存的那一份（ADR 0144 修订），仍不跑脚本
    svg = assert_svg(body, outputs["svg"], text=True)
    pdf = (Path(body["export_dir"]) / outputs["pdf"]["name"]).read_bytes()
    assert pdf != original
    assert (root / "F.pdf").read_bytes() == original
    archived = svgstore.load_document_snapshot(
        root,
        reference,
        source_id="F.pdf",
        patch_hash=patchspec.patch_hash(patches),
        remap_fingerprint=m.engine_inputremap.fingerprint(root),
        storage_root=m._svg_storage_root(root),
    )
    # The original-scope PDF export can rewrite the container. Compare the
    # actual page and glyphs at two resolutions and reject the unedited disk PDF.
    import pypdfium2 as pdfium

    def page_content(data):
        with pdfium.PdfDocument(data) as doc:
            assert len(doc) == 1
            page = doc[0]
            text = page.get_textpage()
            try:
                result = [page.get_size(), text.get_text_bounded()]
                for scale in (2, 4):
                    bitmap = page.render(scale=scale)
                    try:
                        result.append(bitmap.to_pil().convert("RGB").tobytes())
                    finally:
                        bitmap.close()
                return result
            finally:
                text.close()
                page.close()

    edited = page_content(pdf)
    assert edited == page_content(archived["pdf"])
    assert edited[2:] != page_content(original)[2:]
    kept = root / "kept.svg"
    kept.write_bytes(svgtextstore.get(lambda: m._svg_storage_root(root), archived["svg"]))
    m._finish_text_svg(kept)  # 取用时与现画的文字版同一道处理
    assert svg == kept.read_bytes()


@pytest.mark.parametrize("kind", ["disk", "runtime"])
def test_edited_figures_exported_from_their_saved_pairs_have_no_type3(project, kind):
    """自动保存给改过的图存了配对，导出直接交付它：字体要和现画的一样（期刊常拒收 Type 3）。"""
    from test_export_pdf_fonttype_cjk_math import pdf_font_types

    client, root = project
    _make_disk_pdf(root)
    assert "Type3" in pdf_font_types(root / "F.pdf")  # 脚本没设 pdf.fonttype，原件就是 Type 3
    source = "F.pdf" if kind == "disk" else run_script(client)
    panels = []
    for size in (13.5, 15.5):  # 同一页两张，各带各的修改与配对
        patches = [{"gid": "axes_0.title", "prop": "fontsize", "value": size}]
        draw = client.post("/api/engine/render", json={"id": source, "patches": patches})
        assert draw.status_code == 200, draw.get_json()
        saved = client.put(f"/api/autosave/d_{size}", json=document(source, patches)).get_json()
        panels.append((patches, saved["figure_snapshots"]["panel"]))

    def font_types(request):
        body, outputs = output(client, request)
        return pdf_font_types(Path(body["export_dir"]) / outputs["pdf"]["name"])

    for patches, reference in panels:
        single = font_types(
            spec(source, scope="original", formats=("pdf",), patches=patches, reference=reference)
        )
        assert single and "Type3" not in single, single
    page, other = (
        spec(source, formats=("pdf",), patches=patches, reference=reference)
        for patches, reference in panels
    )
    page["canvas"]["objects"].append({**other["canvas"]["objects"][0], "x_mm": 40, "y_mm": 30})
    whole = font_types(page)
    assert whole and "Type3" not in whole, whole


def test_ordinary_disk_save_cannot_rebind_a_late_pair_or_advance_current(project, monkeypatch):
    from test_svgstore import _args

    client, root = project
    _make_disk_pdf(root)
    store = m._svg_storage_root(root)
    svgstore.activate(
        root,
        "F.pdf",
        _args()["receipt"],
        storage_root=store,
        remap_fingerprint=m.engine_inputremap.fingerprint(root),
    )
    marker = next((store / "sources").glob("*.json"))
    before = marker.read_bytes()
    patches = [{"gid": "axes_0.title", "prop": "fontsize", "value": 17.0}]
    draw = client.post("/api/engine/render", json={"id": "F.pdf", "patches": patches})
    assert draw.status_code == 200, draw.get_json()
    publish = svgstore.save
    published = []

    # Failure must not reload the unrelated source marker as if it were
    # the result of this save. Keep the edited document even on a full disk.
    with monkeypatch.context() as denied:
        attempted = []

        def fail_write(*args, **kwargs):
            assert kwargs["archive_only"]
            attempted.append(kwargs["receipt"]["receipt_id"])
            denied.setattr(
                svgstore, "load", lambda *a, **k: pytest.fail("reread current after a failed write")
            )
            raise OSError("injected write failure")

        denied.setattr(svgstore, "save", fail_write)
        failed = client.put("/api/autosave/d_full", json=document("F.pdf", patches))
        assert len(attempted) == 1
        assert failed.status_code == 200, failed.get_json()
        assert failed.get_json()["svg_snapshot_warnings"] == ["F.pdf"]
        assert failed.get_json()["figure_snapshots"] == {}
        disk = client.get("/api/autosave/d_full").get_json()["canvases"][0]["objects"][0]
        assert "figureSnapshot" not in disk and disk["overrides"] == patches
        assert marker.read_bytes() == before

    def supersede(*args, **kwargs):
        result = publish(*args, **kwargs)
        assert kwargs["archive_only"]
        owner = kwargs["execution_owner"]
        ledger = m.current_ctx().svg_executions
        old = ledger.get(owner)
        assert result["receipt"]["receipt_id"] in old["receipts"]
        # A different worker starts after I/O and before the layout binds a ref.
        started = old["started_ns"] + 1
        new_id = f"{started:016x}" + "d" * 32
        assert ledger.observe(owner, new_id, started, object()) is not None
        published.append(result["snapshot_ref"])
        return result

    monkeypatch.setattr(svgstore, "save", supersede)
    save = client.put("/api/autosave/d_late", json=document("F.pdf", patches))
    assert len(published) == 1
    assert save.status_code == 200, save.get_json()
    assert save.get_json()["svg_snapshot_warnings"] == ["F.pdf"]
    assert save.get_json()["figure_snapshots"] == {}
    panel = client.get("/api/autosave/d_late").get_json()["canvases"][0]["objects"][0]
    assert "figureSnapshot" not in panel
    assert panel["overrides"] == patches
    assert marker.read_bytes() == before


def test_edited_save_before_first_export_survives_project_move_and_cache_clear(
    project, monkeypatch
):
    import shutil

    client, root = project
    source = run_script(client)
    response = client.post("/api/engine/render", json={"id": source, "patches": []})
    assert response.status_code == 200, response.get_json()
    manifest = response.get_json()["manifest"]
    gid = next(
        el["gid"]
        for el in manifest["elements"]
        for prop in el.get("editable", [])
        if prop["prop"] == "text" and prop.get("value") == "Source title"
    )
    patches = [{"gid": gid, "prop": "text", "value": "Saved edited title"}]
    response = client.post("/api/engine/render", json={"id": source, "patches": patches})
    assert response.status_code == 200, response.get_json()
    saved = client.post("/api/layouts/edited?target=project", json=document(source, patches))
    assert saved.status_code == 200, saved.get_json()
    edited_ref = saved.get_json()["figure_snapshots"]["panel"]
    saved_base = client.post("/api/layouts/base?target=project", json=document(source, []))
    assert saved_base.status_code == 200, saved_base.get_json()
    base_ref = saved_base.get_json()["figure_snapshots"]["panel"]
    pool.shutdown_all(figures_dir=str(root), wait=True)
    m.reset_projects()
    moved = root.with_name("moved-project")
    shutil.copytree(root, moved)
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(root.parent / "fresh-data"))
    m.open_project(str(moved))
    monkeypatch.setattr(pool, "get", lambda *a, **k: pytest.fail("saved SVG reran script"))
    body, outputs = output(client, spec(source, patches=patches, strict=True, reference=edited_ref))
    assert_svg(body, outputs["svg"], scope="canvas")
    assert body["status"] == "done", body
    # Also the unedited variant is export-grade, independent of the data cache.
    body, outputs = output(client, spec(source, scope="original", strict=True, reference=base_ref))
    assert_svg(body, outputs["svg"])


def test_snapshot_staging_failure_does_not_fail_document_save(project, monkeypatch):
    client, root = project
    source = run_script(client)
    monkeypatch.setattr(
        m, "_svg_storage_root", lambda *a: (_ for _ in ()).throw(OSError("disk full"))
    )
    response = client.post("/api/layouts/safe?target=project", json=document(source, []))
    assert response.status_code == 200, response.get_json()
    assert (root / "tavottofile" / "safe.json").is_file()
    assert response.get_json()["svg_snapshot_warnings"] == [source]


def test_cold_render_of_missing_disk_script_does_not_block_archived_export(project, monkeypatch):
    import subprocess

    client, root = project
    subprocess.run(
        [sys.executable, "-c", "import runpy; runpy.run_path('plot.py')['main']()"],
        cwd=root,
        env={**os.environ, "MPLBACKEND": "agg"},
        check=True,
    )
    run_script(client)
    patch = {"gid": "axes_0.title", "prop": "text", "value": "Saved cold drawing"}
    response = client.post("/api/layouts/cold?target=project", json=document("F.pdf", [patch]))
    assert response.status_code == 200, response.get_json()
    reference = response.get_json()["figure_snapshots"]["panel"]
    pool.shutdown_all(figures_dir=str(root), wait=True)
    m.reset_projects()
    (root / "plot.py").rename(root / "plot.py.removed")
    m.open_project(str(root))

    # A snapshot-less timeline node can arrive before a named, archived layout.
    def forbidden_spawn(*args, **kwargs):
        pytest.fail("missing script started a worker")

    monkeypatch.setattr(pool.EngineWorker, "__init__", forbidden_spawn)
    monkeypatch.setattr(pool.WorkerdWorker, "__init__", forbidden_spawn)
    render = client.post("/api/engine/render", json={"id": "F.pdf", "patches": [patch]})
    assert render.get_json()["code"] == "script_source_missing"
    assert render.get_json()["params"] == {"script": "plot.py"}
    body, outputs = output(
        client, spec("F.pdf", patches=[patch], formats=("pdf", "svg"), reference=reference)
    )
    assert body["status"] == "done", body
    assert outputs["pdf"]["status"] == "done"
    assert_svg(body, outputs["svg"], scope="canvas")


def test_matching_disk_pdf_gets_same_figure_svg_without_reexecution(project, monkeypatch):
    client, root = project
    _make_disk_pdf(root)
    run_script(client)
    pool.shutdown_all(figures_dir=str(root), wait=True)
    m.reset_projects()
    m.open_project(str(root))
    monkeypatch.setattr(pool, "get", lambda *a, **k: pytest.fail("disk SVG reran script"))
    for scope in ("original", "canvas"):
        body, outputs = output(client, spec("F.pdf", scope=scope, formats=("pdf", "svg")))
        assert body["status"] == "done", body
        assert_svg(body, outputs["svg"], scope=scope)
    # Nearby Python does not qualify changed bytes for the old representation.
    import pikepdf

    changed = pikepdf.new()
    changed.add_blank_page(page_size=(216, 144))
    changed.save(root / "F.pdf")
    body, outputs = output(client, spec("F.pdf", scope="original", formats=("pdf", "svg")))
    assert body["status"] == "partial", body
    assert outputs["svg"]["status"] == "failed"


@pytest.mark.parametrize("flipped", [False, True])
def test_static_svg_companion_does_not_replace_the_disk_pdf_or_its_eps_check(
    project, monkeypatch, flipped
):
    import pikepdf

    client, root = project
    _run_script_on_disk(root)
    run_script(client)
    load = m._load_svg_snapshot
    checked = []

    def replace_on_disk(*args, **kwargs):
        saved = load(*args, **kwargs)
        assert saved and saved.svg_source_sha256
        # The SVG is tied to the bytes seen on entry. A concurrent save must
        # not change which PDF gets copied or compared with the live Figure.
        with pikepdf.new() as changed:
            changed.add_blank_page(page_size=(360, 360))
            changed.save(root / "F.pdf")
        return saved

    verify = m._verify_disk_figure

    def check(*args, **kwargs):
        checked.append(args[0].artifact.bytes_sha256)
        return verify(*args, **kwargs)

    original_hash = figcapture.hash_file(root / "F.pdf")[0]
    monkeypatch.setattr(m, "_load_svg_snapshot", replace_on_disk)
    monkeypatch.setattr(m, "_verify_disk_figure", check)
    request = spec("F.pdf", scope="original", formats=("pdf", "png", "tiff", "svg", "eps"))
    if flipped:
        request["original"].update(w_mm=76.2, h_mm=50.8, flip_h=True)
    body, outputs = output(client, request)
    assert body["status"] == "done", body
    assert checked == [original_hash]
    assert all(item["status"] == "done" for item in outputs.values())
    with pikepdf.open(Path(body["export_dir"]) / outputs["pdf"]["name"]) as doc:
        assert [float(n) for n in doc.pages[0].MediaBox] == pytest.approx([0, 0, 216, 144])
    assert_svg(body, outputs["svg"], text=False)


def test_implicit_disk_svg_admitted_on_white_must_still_match_the_pdf_alpha(project, monkeypatch):
    client, root = project
    script = root / "plot.py"
    script.write_text(SCRIPT.replace('"F.pdf")', '"F.pdf", transparent=True)'), encoding="utf-8")
    _run_script_on_disk(root)
    script.write_text(SCRIPT, encoding="utf-8")
    render = m.pdfbackend.render_preview_png
    with monkeypatch.context() as legacy:
        # Simulate a pre-upgrade cache where the white Figure covered the
        # same pixels as an unpainted PDF page on a white viewer background.
        legacy.setattr(m.pdfbackend, "render_preview_png", lambda *a, **kw: render(*a))
        run_script(client)
        body, outputs = output(client, spec("F.pdf", scope="original", formats=("pdf", "svg")))
        assert outputs["svg"]["status"] == "done", body
    for scope in ("original", "canvas"):
        body, outputs = output(client, spec("F.pdf", scope=scope, formats=("pdf", "svg")))
        assert body["status"] == "partial", body
        assert outputs["pdf"]["status"] == "done"
        assert outputs["svg"]["status"] == "failed"
    body, outputs = output(client, spec("F.pdf", scope="original", formats=("pdf", "eps")))
    assert outputs["eps"]["error"]["code"] == "eps_source_unverified", body


@pytest.mark.parametrize("extension", ["pdf", "png"])
@pytest.mark.parametrize(
    "options", ["facecolor='magenta'", "transparent=True", "facecolor='#ff008080'"]
)
def test_disk_export_respects_the_selected_save_background_while_the_script_stays_live(
    project, extension, options
):
    import shutil
    import subprocess

    from PIL import Image

    client, root = project
    name = f"F.{extension}"
    script = SCRIPT.replace('fig.savefig("F.pdf")', f"fig.savefig('{name}', dpi=100, {options})")
    (root / "plot.py").write_text(script, encoding="utf-8")
    _run_script_on_disk(root)
    original = (root / name).read_bytes()
    runtime = run_script(client)
    request = spec(name, scope="original", formats=("pdf", "png", "svg", "eps"))
    if extension == "png":
        request["original"]["source_kind"] = "raster"
    body, outputs = output(client, request)
    directory = Path(body["export_dir"])
    partial = options == "facecolor='#ff008080'"
    assert body["status"] == ("partial" if partial else "done"), body
    assert all(outputs[fmt]["status"] == "done" for fmt in ("pdf", "png", "svg"))
    assert (root / name).read_bytes() == original
    if extension == "png":
        assert (directory / outputs["png"]["name"]).read_bytes() == original
    if partial:
        # PostScript would silently turn a half-transparent background opaque.
        assert outputs["eps"]["error"] == {
            "code": "eps_background_unsupported",
            "params": {"figure": name},
        }
        assert not list(directory.glob("*.eps"))
    else:
        assert outputs["eps"]["status"] == "done"
        if gs := shutil.which("gs"):
            png = root / "check.png"
            subprocess.run(
                [
                    gs,
                    "-q",
                    "-dSAFER",
                    "-dBATCH",
                    "-dNOPAUSE",
                    "-dEPSCrop",
                    "-sDEVICE=pngalpha",
                    "-r100",
                    f"-sOutputFile={png}",
                    str(directory / outputs["eps"]["name"]),
                ],
                check=True,
                timeout=60,
            )
            with Image.open(png) as actual:
                corner = actual.convert("RGBA").getpixel((2, 2))
            if options == "transparent=True":
                assert corner[3] == 0
            else:
                assert corner == (255, 0, 255, 255)
    # A save-specific background never becomes a Figure edit. Export the
    # runtime panel in the same project and check its ordinary white fill.
    body, outputs = output(client, spec(runtime, scope="original", formats=("png",)))
    with Image.open(Path(body["export_dir"]) / outputs["png"]["name"]) as image:
        assert image.convert("RGBA").getpixel((2, 2)) == (255, 255, 255, 255)


def test_svg_with_eps_does_not_start_a_cold_worker(project, monkeypatch):
    client, root = project
    source = run_script(client)
    pool.shutdown_all(figures_dir=str(root), wait=True)
    monkeypatch.setattr(pool, "get", lambda *a, **k: pytest.fail("SVG+EPS reran script"))
    body, outputs = output(client, spec(source, scope="original", formats=("svg", "eps")))
    assert_svg(body, outputs["svg"])
    assert outputs["eps"]["status"] == "failed"


def test_cold_eps_is_replayed_outside_the_pool_and_shares_the_disk_basis(project, monkeypatch):
    client, root = project
    _run_script_on_disk(root)
    run_script(client)
    source = "F.pdf"
    pool.shutdown_all(figures_dir=str(root), wait=True)
    # EPS 走一次性 worker（不进池）：核对与磁盘原件是同一幅画才交付，其他格式照旧出自原件
    monkeypatch.setattr(pool, "get", lambda *a, **k: pytest.fail("PDF+EPS reran script"))
    body, outputs = output(
        client, spec(source, scope="original", formats=("pdf", "png", "tiff", "eps"))
    )
    assert body["status"] == "done", body


@pytest.mark.parametrize("scope", ["original", "canvas"])
def test_edited_pdf_without_snapshot_rebuilds_and_preserves_edits(project, scope):
    import pypdfium2 as pdfium

    client, root = project
    source = run_script(client)
    pool.shutdown_all(figures_dir=str(root), wait=True)
    response = client.post(
        "/api/export",
        json=spec(
            source,
            scope=scope,
            formats=("pdf",),
            patches=[
                {"gid": "axes_0.lines_0", "prop": "color", "value": "red"},
            ],
        ),
    )
    body = response.get_json()
    assert response.status_code == 200 and body["status"] == "done", body
    item = next(o for o in body["outputs"] if o["format"] == "pdf")
    assert item["status"] == "done", body
    with pdfium.PdfDocument(str(Path(body["export_dir"]) / item["name"])) as pdf:
        page = pdf[0]
        bitmap = page.render(scale=1)
        try:
            # 原脚本曲线是蓝色；重建后必须消费本次红色编辑，不能交旧原图。
            pixels = bitmap.to_pil().convert("RGB")
            assert sum(r > 180 and g < 100 and b < 100 for r, g, b in pixels.getdata()) > 20
        finally:
            bitmap.close()
            page.close()


SVG_ASSET = (
    b'<svg xmlns="http://www.w3.org/2000/svg" width="96" height="48" viewBox="0 0 96 48">'
    b'<path d="M0 0L96 48" stroke="red"/></svg>'
)


def _scripted_svg_asset(client, root):
    """有脚本（stem F）的 SVG 素材 `F.svg`，脚本已运行、活 Figure 在 worker 里。"""
    (root / "F.svg").write_bytes(SVG_ASSET)
    run_script(client)
    return "F.svg"


def test_svg_asset_svg_and_eps_never_come_from_two_bases(project, monkeypatch):
    """#1185：SVG = 文件字节；EPS 没有字节绑定的证明就逐项失败，且**绝不**为它再跑一次脚本。"""
    client, root = project
    figure = _scripted_svg_asset(client, root)
    monkeypatch.setattr(pool, "get", lambda *a, **k: pytest.fail("EPS reran the script"))
    body, outputs = output(client, spec(figure, scope="original", formats=("svg", "eps")))
    assert body["status"] == "partial", body
    assert (Path(body["export_dir"]) / outputs["svg"]["name"]).read_bytes() == SVG_ASSET
    assert outputs["eps"]["status"] == "failed"
    assert outputs["eps"]["error"]["code"] == "eps_source_unverified"
    assert outputs["eps"]["error"]["params"] == {"figure": "F.svg"}


def test_svg_asset_without_script_keeps_the_no_script_reason(project):
    client, root = project
    (root / "G.svg").write_bytes(SVG_ASSET)
    body, outputs = output(client, spec("G.svg", scope="original", formats=("svg", "eps")))
    assert outputs["eps"]["error"]["code"] == "eps_needs_script"


def _bind(monkeypatch, sha):
    """绑定桩：返回给定 sha、回执 id 取此刻活 Figure 的（冷 worker 则没有）。"""
    from tavotto.rendercore import sources as rc_sources

    def load(rel_id, overrides, out_dir, *, static_source=None, reference=None):
        worker, stem = m._engine_worker(rel_id, existing_only=True)
        receipt = {}
        if worker is not None:
            script = str(m.current_registry().for_stem(stem)["script"])
            receipt = {"receipt_id": m._execution_receipt(worker, script).receipt_id}
        else:
            receipt = {"receipt_id": "cold"}
        return rc_sources.FrozenSource(
            static_source.artifact, static_source.path, receipt, None, svg_source_sha256=sha
        )

    monkeypatch.setattr(m, "_load_svg_snapshot", load)


def test_svg_asset_eps_is_delivered_only_with_a_byte_bound_live_figure(project, monkeypatch):
    import hashlib

    client, root = project
    figure = _scripted_svg_asset(client, root)
    _bind(monkeypatch, hashlib.sha256(SVG_ASSET).hexdigest())
    monkeypatch.setattr(pool, "get", lambda *a, **k: pytest.fail("EPS reran the script"))
    body, outputs = output(client, spec(figure, scope="original", formats=("svg", "eps")))
    assert body["status"] == "done", body
    assert outputs["eps"]["status"] == "done"


def test_svg_asset_bound_eps_on_a_cold_worker_says_it_needs_the_live_figure(project, monkeypatch):
    import hashlib

    client, root = project
    figure = _scripted_svg_asset(client, root)
    pool.shutdown_all(figures_dir=str(root), wait=True)
    _bind(monkeypatch, hashlib.sha256(SVG_ASSET).hexdigest())
    monkeypatch.setattr(pool, "get", lambda *a, **k: pytest.fail("EPS reran the script"))
    body, outputs = output(client, spec(figure, scope="original", formats=("svg", "eps")))
    assert outputs["eps"]["error"]["code"] == "eps_needs_live_figure"


def test_job_asserts_one_basis_even_if_a_format_path_drifts(project, monkeypatch):
    """作业级断言：哪怕某条格式路径自认为有证明，基准身份与 SVG 不同也逐项失败。"""
    client, root = project
    figure = _scripted_svg_asset(client, root)
    _bind(monkeypatch, "0" * 64)
    body, outputs = output(client, spec(figure, scope="original", formats=("svg", "eps")))
    assert outputs["svg"]["status"] == "done"
    assert outputs["eps"]["status"] == "failed"
    assert outputs["eps"]["error"]["code"] == "export_basis_mismatch"


def _script_saving_svg(size):
    return SCRIPT.replace('savefig("F.pdf")', 'savefig("F.svg")').replace(
        "figsize=(3, 2)", f"figsize={size}"
    )


def _disk_svg_from_script(root, size):
    """用户自己跑脚本（非 Tavotto）落在磁盘上的 `F.svg`。"""
    import os
    import subprocess

    (root / "plot.py").write_text(_script_saving_svg(size), encoding="utf-8")
    subprocess.run(
        [sys.executable, "-c", "import runpy; runpy.run_path('plot.py')['main']()"],
        cwd=root,
        env={**os.environ, "MPLBACKEND": "agg"},
        check=True,
    )


def test_svg_asset_saved_by_the_live_figure_gets_svg_and_eps_from_one_basis(project, monkeypatch):
    """磁盘 `F.svg` 正是脚本保存出的那张图：运行后写下字节绑定，svg 与 eps 同一基准、都交付、不重跑。"""
    import hashlib

    client, root = project
    _disk_svg_from_script(root, (3, 2))
    disk = (root / "F.svg").read_bytes()
    source = run_script(client)
    assert source
    monkeypatch.setattr(pool, "get", lambda *a, **k: pytest.fail("EPS reran the script"))
    body, outputs = output(client, spec("F.svg", scope="original", formats=("svg", "eps")))
    assert body["status"] == "done", body
    assert outputs["eps"]["status"] == "done"
    assert hashlib.sha256(disk).hexdigest()
    sha, receipt_id, _archived = m._svg_asset_binding(type("S", (), {"figure_id": "F.svg"})(), root)
    assert sha == hashlib.sha256(disk).hexdigest()
    assert receipt_id


def test_svg_asset_with_user_callbacks_is_never_bound(project, monkeypatch):
    """#1355 Codex P1：#1185 的证人是独立 savefig，配对是单次绘制——有用户回调（哪怕只算值）就不能把
    「证人与磁盘一致」当成「被 freeze 的配对那份也一致」。此处回调是确定的，证人与磁盘必然一致，所以只有阻断条件能挡住绑定。"""
    client, root = project
    script = _script_saving_svg((3, 2)).replace(
        '    ax.set_title("Source title")',
        "    from matplotlib.ticker import FuncFormatter\n"
        '    ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _p: "x"))\n'
        '    ax.set_title("Source title")',
    )
    (root / "plot.py").write_text(script, encoding="utf-8")
    import os
    import subprocess

    subprocess.run(
        [sys.executable, "-c", "import runpy; runpy.run_path('plot.py')['main']()"],
        cwd=root,
        env={**os.environ, "MPLBACKEND": "agg"},
        check=True,
    )
    assert (root / "F.svg").is_file()
    run_script(client)
    assert m._svg_asset_binding(type("S", (), {"figure_id": "F.svg"})(), root) is None
    monkeypatch.setattr(pool, "get", lambda *a, **k: pytest.fail("EPS reran the script"))
    body, outputs = output(client, spec("F.svg", scope="original", formats=("svg", "eps")))
    assert outputs["eps"]["error"]["code"] == "eps_source_unverified"


@pytest.mark.parametrize("edit", ["same_script", "changed_script"])
def test_a_rerun_between_the_binding_check_and_the_worker_never_keeps_the_old_basis(
    project, monkeypatch, edit
):
    """Codex P1（#1230）：绑定校验通过后、拿到 worker 之前跑完一次显式重跑——新的活 Figure 不能挂旧绑定
    的基准；作业开头锁定的那一次被换掉了，也不另跑一遍脚本顶上（脚本改没改都一样）。"""
    client, root = project
    _disk_svg_from_script(root, (3, 2))
    run_script(client)
    real = m._svg_asset_binding

    def binding_then_rerun(src, tmp_dir):
        bound = real(src, tmp_dir)
        assert bound is not None
        if edit == "changed_script":
            changed = _script_saving_svg((3, 2)).replace("[0, 1, 0]", "[1, 0, 1]")
            (root / "plot.py").write_text(changed, encoding="utf-8")
        run_script(client)  # 显式重跑：新的一次 build
        monkeypatch.setattr(pool, "one_shot", lambda *a, **k: pytest.fail("replayed mid-job"))
        return bound

    monkeypatch.setattr(m, "_svg_asset_binding", binding_then_rerun)
    body, outputs = output(client, spec("F.svg", scope="original", formats=("svg", "eps")))
    assert outputs["svg"]["status"] == "done"
    assert outputs["eps"]["status"] == "failed", body
    assert outputs["eps"]["error"]["code"] == "eps_source_unverified"


def test_svg_asset_that_differs_from_the_live_figure_is_never_bound(project, monkeypatch):
    """磁盘 `F.svg` 是脚本另一个版本存的（改过脚本没重跑 / 保存参数不同）：不写绑定，eps 如实失败。"""
    client, root = project
    _disk_svg_from_script(root, (4, 2))
    (root / "plot.py").write_text(_script_saving_svg((3, 2)), encoding="utf-8")
    run_script(client)
    monkeypatch.setattr(pool, "get", lambda *a, **k: pytest.fail("EPS reran the script"))
    body, outputs = output(client, spec("F.svg", scope="original", formats=("svg", "eps")))
    assert outputs["svg"]["status"] == "done"
    assert outputs["eps"]["error"]["code"] == "eps_source_unverified"


def test_svg_asset_never_run_has_no_binding(project, monkeypatch):
    client, root = project
    _disk_svg_from_script(root, (3, 2))
    monkeypatch.setattr(pool, "get", lambda *a, **k: pytest.fail("EPS reran the script"))
    body, outputs = output(client, spec("F.svg", scope="original", formats=("svg", "eps")))
    assert outputs["eps"]["error"]["code"] == "eps_source_unverified"


def test_cold_worker_eps_with_an_existing_script_is_not_reported_as_no_script(project):
    """A3b：脚本存在、只是没有活 Figure（冷 worker）——原因码不能是 `eps_needs_script`。"""
    client, root = project
    source = run_script(client)
    pool.shutdown_all(figures_dir=str(root), wait=True)
    body, outputs = output(client, spec(source, scope="original", formats=("svg", "eps")))
    assert outputs["eps"]["status"] == "failed"
    assert outputs["eps"]["error"]["code"] == "eps_needs_live_figure"
    assert outputs["eps"]["error"]["params"] == {"figure": source}


def test_project_package_contains_only_referenced_portable_snapshots(project, monkeypatch):
    import zipfile

    client, root = project
    source = run_script(client)
    response = client.post("/api/package", json={"doc": document(source, []), "stem": "snapshot"})
    assert response.status_code == 200, response.get_json()
    target = root / "tavottofile" / "export" / response.get_json()["name"]
    with zipfile.ZipFile(target) as archive:
        manifest = json.loads(archive.read("package_manifest.json"))
        assert manifest["figure_snapshots"] == 1
        names = archive.namelist()
        prefix = "assets/tavottofile/figure_snapshots/"
        assert any(name.startswith(prefix + "blobs/") and name.endswith(".svg") for name in names)
        records = [
            json.loads(archive.read(name))["payload"]
            for name in names
            if name.startswith(prefix + "entries/")
        ]
        assert len(records) == 1
        assert records[0]["identity"]["project"] == "."
        assert records[0]["identity"]["source_id"] == source
        packaged_doc = json.loads(archive.read("layout.json"))
        reference = packaged_doc["canvases"][0]["objects"][0]["figureSnapshot"]
        snapshot_name = prefix + "snapshots/" + reference["snapshotId"] + ".json"
        assert snapshot_name in names
        snapshot = json.loads(archive.read(snapshot_name))["payload"]
        assert snapshot["receipt"]["receipt_id"] == reference["receiptId"]
        assert snapshot["identity"]["source_id"] == reference["sourceId"] == source
        moved = root.parent / "unpacked-project"
        moved.mkdir()
        for name in names:
            if name.startswith("assets/") and not name.endswith("/"):
                destination = moved / name.removeprefix("assets/")
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(archive.read(name))

    pool.shutdown_all(figures_dir=str(root), wait=True)
    m.reset_projects()
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(root.parent / "package-fresh-data"))
    m.open_project(str(moved))
    monkeypatch.setattr(pool, "get", lambda *a, **k: pytest.fail("package export ran script"))
    for scope in ("original", "canvas"):
        body, outputs = output(
            client, spec(source, scope=scope, formats=("pdf", "svg"), reference=reference)
        )
        assert body["status"] == "done", body
        assert_svg(body, outputs["svg"], scope=scope)
        assert outputs["pdf"]["status"] == "done"


def test_single_original_svg_supports_live_custom_formatter_with_single_draw_pairing(project):
    client, root = project
    (root / "plot.py").write_text(
        SCRIPT.replace(
            '    ax.set_title("Source title")',
            "    from matplotlib.ticker import FuncFormatter\n"
            '    ax.xaxis.set_major_formatter(FuncFormatter(lambda x, pos: f"{x:.1f} units"))\n'
            '    ax.set_title("Source title")',
        ),
        encoding="utf-8",
    )
    source = run_script(client)
    response = client.post("/api/engine/render", json={"id": source, "patches": []})
    assert response.status_code == 200, response.get_json()
    body, outputs = output(client, spec(source, scope="original", strict=True))
    assert_svg(body, outputs["svg"], text=True)
    # ADR 0150：PDF 与 SVG 出自同一次 draw，自定义刻度回调不再挡配对
    body, outputs = output(client, spec(source, scope="original", formats=("pdf", "svg")))
    assert body["status"] == "done", body
    assert outputs["pdf"]["status"] == "done"
    assert outputs["svg"]["status"] == "done"


def test_expired_live_handle_uses_verified_snapshot_without_reopening(project, monkeypatch):
    client, root = project
    source = run_script(client)
    response = client.post("/api/engine/render", json={"id": source, "patches": []})
    assert response.status_code == 200, response.get_json()
    worker, _ = m._engine_worker(source, existing_only=True)

    def unavailable(*args, **kwargs):
        assert kwargs.get("require_built") is True
        raise pool.WorkerError("expired Figure", code="svg_source_unavailable")

    monkeypatch.setattr(worker, "export", unavailable)
    monkeypatch.setattr(pool, "get", lambda *a, **k: pytest.fail("expired SVG restarted a worker"))
    body, outputs = output(client, spec(source, scope="original", strict=True))
    assert_svg(body, outputs["svg"])


def test_cancel_after_svg_written_never_publishes_it(project, monkeypatch):
    import threading
    import time

    client, root = project
    source = run_script(client)
    gate, written = threading.Event(), threading.Event()
    real = m._export_produce

    def paused(job, directory, **kwargs):
        produced = real(job, directory, **kwargs)
        assert any(item.format == "svg" and item.tmp_path.is_file() for item in produced)
        written.set()
        assert gate.wait(10)
        return produced

    monkeypatch.setattr(m, "_export_produce", paused)
    start = client.post("/api/export/start", json=spec(source, scope="original"))
    assert start.status_code == 200, start.get_json()
    job_id = start.get_json()["job_id"]
    assert written.wait(10)
    assert client.post("/api/export/cancel", json={"job_id": job_id}).get_json()["cancelling"]
    gate.set()
    for _ in range(200):
        result = client.get(f"/api/export/state?job_id={job_id}").get_json()
        if result["status"] == "cancelled":
            break
        time.sleep(0.01)
    assert result["status"] == "cancelled", result
    target = Path(result["export_dir"])
    assert not list(target.glob("*.svg"))
    assert not list(target.glob(exportjob.TMP_PREFIX + "*"))


@pytest.mark.parametrize("scope", ["original", "canvas"])
def test_failed_generation_marker_never_authorizes_an_unknown_current_snapshot(
    project, monkeypatch, scope
):
    import shutil

    from tavotto.engine import svgstore

    client, root = project
    source = run_script(client)
    saved = client.post("/api/layouts/old?target=project", json=document(source, []))
    assert saved.status_code == 200, saved.get_json()
    old_doc = json.loads((root / "tavottofile" / "old.json").read_text(encoding="utf-8"))
    reference = old_doc["canvases"][0]["objects"][0]["figureSnapshot"]
    assert reference == saved.get_json()["figure_snapshots"]["panel"]
    pool.shutdown_all(figures_dir=str(root), wait=True)
    (root / "plot.py").write_text(
        SCRIPT.replace("Source title", "New execution title"), encoding="utf-8"
    )
    monkeypatch.setattr(
        svgstore,
        "activate",
        lambda *a, **k: (_ for _ in ()).throw(PermissionError("read-only source marker")),
    )
    monkeypatch.setattr(m.engine_runtimeasset, "materialize", lambda *a, **k: None)
    assert run_script(client) == source  # SVG storage failures never block running science.
    rejected = client.post("/api/export", json=spec(source, scope=scope, reference=reference))
    assert rejected.status_code >= 400, rejected.get_json()
    assert rejected.get_json()["status"] == "failed", rejected.get_json()
    # 执行来源缺与当前执行匹配的快照：说「先重新运行脚本」的专用码，不是共用的 svg_source_unsupported
    assert rejected.get_json()["code"] == "svg_snapshot_missing", rejected.get_json()
    # The established PDF-only path remains usable with no snapshot reference.
    body, outputs = output(client, spec(source, scope=scope, formats=("pdf",)))
    assert outputs["pdf"]["status"] == "done", body
    failed_save = client.post("/api/layouts/new?target=project", json=old_doc)
    assert failed_save.status_code == 200, failed_save.get_json()
    assert failed_save.get_json()["svg_snapshot_warnings"] == [source]
    assert failed_save.get_json()["figure_snapshots"] == {}
    new_doc = json.loads((root / "tavottofile" / "new.json").read_text(encoding="utf-8"))
    assert "figureSnapshot" not in new_doc["canvases"][0]["objects"][0]
    assert json.loads((root / "tavottofile" / "old.json").read_text(encoding="utf-8")) == old_doc
    pool.shutdown_all(figures_dir=str(root), wait=True)
    m.reset_projects()
    m.open_project(str(root))
    with monkeypatch.context() as cold:
        cold.setattr(pool, "get", lambda *a, **k: pytest.fail("same-machine cold export executed"))
        rejected = client.post("/api/export", json=spec(source, scope=scope))
        assert rejected.status_code >= 400, rejected.get_json()
    m.reset_projects()
    moved = root.with_name("moved-after-failure")
    shutil.copytree(root, moved)
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(root.parent / "fresh-after-failure"))
    m.open_project(str(moved))
    monkeypatch.setattr(pool, "get", lambda *a, **k: pytest.fail("cold snapshot executed code"))
    rejected = client.post("/api/export", json=spec(source, scope=scope))
    assert rejected.status_code >= 400, rejected.get_json()
    # A user explicitly reopening the OLD saved document may export its immutable
    # OLD Figure. It must not be promoted to the unknown latest execution.
    body, outputs = output(
        client, spec(source, scope=scope, formats=("pdf", "svg"), reference=reference)
    )
    assert body["status"] == "done", body
    assert_svg(body, outputs["svg"], scope=scope)
    # A single PDF also honors the same explicit saved identity without executing.
    body, outputs = output(client, spec(source, scope=scope, formats=("pdf",), reference=reference))
    assert outputs["pdf"]["status"] == "done", body
    rejected = client.post(
        "/api/export",
        json=spec(
            source,
            scope=scope,
            patches=[{"gid": "title", "prop": "text", "value": "changed"}],
            reference=reference,
        ),
    )
    assert rejected.status_code >= 400, rejected.get_json()


def test_native_barrier_change_during_capture_never_publishes_a_mislabeled_pair(
    project, monkeypatch
):
    from tavotto.engine import nativesession

    _, root = project
    session = nativesession.NativeSession(
        session_id="native-capture-race",
        descriptor={
            "metadata": {
                "project_root": str(root),
                "cwd": str(root),
                "interpreter": sys.executable,
                "target_kind": "script",
            },
            "out_dir": str(root.parent / "native-out"),
        },
    )
    session.built = True
    session._on_frame({nativesession.EVENT_KEY: "barrier", "stems": ["F"]})

    def changed(*args, **kwargs):
        session._on_frame({nativesession.EVENT_KEY: "released"})
        session._on_frame({nativesession.EVENT_KEY: "barrier", "stems": ["F"]})
        return {"svg": {"path": kwargs["svg_path"]}}

    monkeypatch.setattr(session, "export", changed)
    monkeypatch.setattr(
        m,
        "_save_svg_snapshot",
        lambda *a, **k: pytest.fail("published an old receipt for a new native barrier"),
    )
    desc = {
        "asset_id": figcapture.runtime_asset_id("plot.py", "F"),
        "stem": "F",
        "script": "plot.py",
    }
    m._capture_svg_snapshot_best_effort(session, desc)
    assert session.snapshot_epoch > 1


def test_native_barrier_change_during_export_is_rejected_before_receipt_publication(
    project, monkeypatch
):
    from tavotto.engine import exportreq, nativesession

    _, root = project
    source = figcapture.runtime_asset_id("plot.py", "F")
    session = nativesession.NativeSession(
        session_id="native-export-race",
        descriptor={
            "metadata": {
                "project_root": str(root),
                "cwd": str(root),
                "interpreter": sys.executable,
                "target_kind": "script",
            },
            "out_dir": str(root.parent / "native-export"),
        },
    )
    session.built = True
    session._on_frame({nativesession.EVENT_KEY: "barrier", "stems": ["F"]})

    def changed(*args, **kwargs):
        session._on_frame({nativesession.EVENT_KEY: "released"})
        session._on_frame({nativesession.EVENT_KEY: "barrier", "stems": ["F"]})
        return {}

    monkeypatch.setattr(session, "export", changed)
    monkeypatch.setattr(m, "_engine_worker", lambda *a, **k: (session, "F"))
    with pytest.raises(exportreq.ExportRequestError, match="Figure changed"):
        m._serialize_figure_with_worker(
            source, [], "svg", 600, out_dir=root.parent / "out", existing_only=True
        )


@pytest.mark.parametrize(
    "transition", ["released", "released_then_ended", "continue", "failed_continue"]
)
def test_native_execution_revokes_saved_reference_before_new_materialization(
    project, monkeypatch, transition
):
    from tavotto.engine import nativesession

    _, root = project
    source = figcapture.runtime_asset_id("plot.py", "F")
    session = nativesession.NativeSession(
        session_id="native-reference-authority",
        descriptor={
            "metadata": {
                "project_root": str(root),
                "cwd": str(root),
                "interpreter": sys.executable,
                "target_kind": "script",
            },
            "out_dir": str(root.parent / "native-reference"),
        },
    )
    session._on_frame({nativesession.EVENT_KEY: "barrier", "stems": ["F"]})
    before = m._execution_receipt(session, "plot.py")
    ctx = m._request_ctx()
    ctx.svg_snapshot_receipts[source] = before.receipt_id
    ctx.svg_snapshot_native_sources[source] = (session, "plot.py")
    record = {"receipt": before.public_facts()}
    assert m._svg_snapshot_matches_current(root, source, record, explicit=True)

    if transition == "continue":
        # Response is already successful but no released event has arrived.
        monkeypatch.setattr(session, "_request", lambda *a, **k: {"ok": True})
        session.resume()
        assert session.state == nativesession.CONTINUING
    elif transition == "failed_continue":

        def failed(*a, **k):
            raise pool.WorkerError("continue failed")

        monkeypatch.setattr(session, "_request", failed)
        with pytest.raises(pool.WorkerError, match="continue failed"):
            session.resume()
        assert session.state == nativesession.BARRIER
    else:
        session._on_frame({nativesession.EVENT_KEY: "released"})
        if transition == "released_then_ended":
            session._on_frame({nativesession.EVENT_KEY: "exit", "code": 0})

    # No new capture/materialize updated the old context receipt.
    assert ctx.svg_snapshot_receipts[source] == before.receipt_id
    assert m._svg_snapshot_matches_current(root, source, record, explicit=True) is (
        transition == "failed_continue"
    )


def _original_svg_text_facts(body, outputs):
    path = Path(body["export_dir"]) / outputs["svg"]["name"]
    root = ET.fromstring(path.read_bytes())
    ns = "{http://www.w3.org/2000/svg}"
    return root, list(root.iter(ns + "text"))


def test_original_export_keeps_matplotlib_text_with_its_own_font(project):
    """ADR 0144：原样导出默认 <text>；脚本自己的字体（matplotlib 默认 DejaVu Sans）按输出保留。"""
    client, _ = project
    source = run_script(client)
    body, outputs = output(client, spec(source, scope="original", strict=True))
    root, texts = _original_svg_text_facts(body, outputs)
    title = [t for t in texts if "".join(t.itertext()) == "Source title"]
    assert len(title) == 1
    style = title[0].get("style") or ""
    assert "DejaVu Sans" in style and "Liberation" not in style


def test_original_export_pair_serves_text_but_saved_snapshot_baseline_stays_path(project):
    client, root = project
    source = run_script(client)
    body, outputs = output(client, spec(source, scope="original", formats=("pdf", "svg")))
    assert body["status"] == "done", body
    assert_svg(body, outputs["svg"], text=True)
    # 存下快照：#1185 等价证人那份基准字节仍是 path，没有被文字版替换；旁存件没了、图也关了，交的就是它
    saved = client.post("/api/layouts/first?target=project", json=document(source, []))
    assert saved.status_code == 200, saved.get_json()
    reference = saved.get_json()["figure_snapshots"]["panel"]
    value = spec(source, scope="original", formats=("svg", "pdf"), reference=reference)
    body, outputs = output(client, value)
    assert_svg(body, outputs["svg"], text=True)  # 图还开着：由它补文字版
    pool.shutdown_all(figures_dir=str(root), wait=True)
    body, outputs = output(client, value)
    assert_svg(body, outputs["svg"], text=True)  # 图关掉：取旁存的文字版
    _drop_kept_text(root)
    body, outputs = output(client, value)
    assert_svg(body, outputs["svg"], text=False)


def test_old_worker_without_the_new_fields_falls_back_to_outlines(project, monkeypatch):
    client, _ = project
    source = run_script(client)
    monkeypatch.setattr(m, "_supported_export_kwargs", lambda worker, **wanted: {})
    body, outputs = output(client, spec(source, scope="original", strict=True))
    assert_svg(body, outputs["svg"], text=False)
    body, outputs = output(client, spec(source, scope="original", formats=("pdf", "svg")))
    assert_svg(body, outputs["svg"], text=False)


def test_receipt_says_text_was_outlined_only_when_it_was(project, monkeypatch):
    """QA-WIN-08：缺文字版（旧 worker / 已存快照）退回轮廓时，回执要带 `text_outlined`；留成 <text> 的不带。"""
    client, _ = project
    source = run_script(client)
    body, outputs = output(client, spec(source, scope="original", strict=True))
    assert_svg(body, outputs["svg"], text=True)
    assert outputs["svg"]["manifest"]["text_outlined"] is False
    monkeypatch.setattr(m, "_supported_export_kwargs", lambda worker, **wanted: {})
    body, outputs = output(client, spec(source, scope="original", strict=True))
    assert_svg(body, outputs["svg"], text=False)
    assert outputs["svg"]["manifest"]["text_outlined"] is True


def test_supported_export_kwargs_only_passes_what_the_worker_signature_has():
    class Old:
        def export(self, stem, patches, path, fmt="pdf", dpi=600, *, svg_path=None): ...

    class New:
        def export(
            self, stem, patches, path, fmt="pdf", dpi=600, *, svg_fonttype=None, **extra
        ): ...

    wanted = {"svg_fonttype": "none", "svg_text_path": "x"}
    assert m._supported_export_kwargs(Old(), **wanted) == {}
    assert m._supported_export_kwargs(New(), **wanted) == wanted


def _canvas_panel_texts(body, outputs):
    path = Path(body["export_dir"]) / outputs["svg"]["name"]
    ns = "{http://www.w3.org/2000/svg}"
    return ["".join(t.itertext()) for t in ET.fromstring(path.read_bytes()).iter(ns + "text")]


def test_canvas_live_figure_panel_keeps_matplotlib_text(project):
    """P1（Codex #1283）：画布里的 live Figure 面板也要带上 matplotlib 自己的 <text>，不只画布新增文字。"""
    client, _ = project
    source = run_script(client)
    body, outputs = output(client, spec(source, scope="canvas"))
    assert body["status"] == "done", body
    assert "Source title" in _canvas_panel_texts(body, outputs)


def test_canvas_live_figure_panel_falls_back_to_outlines_on_old_worker(project, monkeypatch):
    client, _ = project
    source = run_script(client)
    monkeypatch.setattr(m, "_supported_export_kwargs", lambda worker, **wanted: {})
    body, outputs = output(client, spec(source, scope="canvas", formats=("svg", "pdf")))
    assert body["status"] == "done", body
    assert outputs["pdf"]["status"] == "done"
    texts = _canvas_panel_texts(body, outputs)
    assert "Source title" not in texts and texts  # 画布自己的文字仍在


FORMATTER_SCRIPT = SCRIPT.replace(
    '    ax.set_title("Source title")',
    "    from matplotlib.ticker import FuncFormatter\n"
    "    calls = [0]\n"
    "    def label(v, _p):\n"
    "        calls[0] += 1\n"
    "        return f'tick{calls[0]}'\n"
    "    ax.xaxis.set_major_formatter(FuncFormatter(label))\n"
    '    ax.set_title("Source title")',
)

#: 自定义 canvas 打印方法：单次绘制接不了（`print_pdf` 必须是 matplotlib 自己的），仍是被保留的阻断
CUSTOM_CANVAS_SCRIPT = SCRIPT.replace(
    '    ax.set_title("Source title")',
    "    import functools\n"
    "    native = fig.canvas.print_figure\n"
    "    fig.canvas.print_figure = functools.wraps(native)(lambda *a, **k: native(*a, **k))\n"
    '    ax.set_title("Source title")',
)


def test_canvas_svg_of_a_script_figure_with_counter_formatter_matches_the_pdf(project):
    """ADR 0150 的端到端：带计数器 FuncFormatter 的脚本图，画布导 SVG 成功，文字与同一次导出的 PDF 一致。"""
    import pymupdf

    client, root = project
    (root / "plot.py").write_text(FORMATTER_SCRIPT, encoding="utf-8")
    source = run_script(client)
    body, outputs = output(client, spec(source, scope="canvas", formats=("svg", "pdf")))
    assert body["status"] == "done", body
    export = Path(body["export_dir"])
    with pymupdf.open(export / outputs["pdf"]["name"]) as pdf:
        pdf_text = pdf[0].get_text()
    ns = "{http://www.w3.org/2000/svg}text"
    svg_text = " ".join(
        "".join(t.itertext())
        for t in ET.fromstring((export / outputs["svg"]["name"]).read_bytes()).iter(ns)
    )
    import re

    # 计数器每画一遍就变：两份产物里的刻度标签必须是同一串（同一次 draw），而不是各自画一遍的 tick1.. / tick121..
    pdf_ticks = re.findall(r"tick\d+", pdf_text)
    svg_ticks = re.findall(r"tick\d+", svg_text)
    assert pdf_ticks and sorted(pdf_ticks) == sorted(svg_ticks), (pdf_ticks, svg_ticks)


def test_canvas_svg_of_a_script_figure_without_svg_pairing_says_so_in_user_words(project):
    """被保留的阻断（自定义 canvas 打印）：该项失败，错误码是面向用户的，不是 `imported_page: …` 内部串（#1348）。"""
    client, root = project
    (root / "plot.py").write_text(CUSTOM_CANVAS_SCRIPT, encoding="utf-8")
    source = run_script(client)
    body, outputs = output(client, spec(source, scope="canvas", formats=("svg", "pdf")))
    assert body["status"] == "partial", body
    assert outputs["pdf"]["status"] == "done"
    error = outputs["svg"]["error"]
    assert error["code"] == "svg_figure_unavailable", error
    assert error["params"]["figure"] == source
    assert "custom" in error["params"]["reason"]  # 技术原因进参数 / 诊断，不进文案
    assert "imported_page" in error["params"]["detail"]  # 原文留作详情


#: 用户自己给元素起了中文 / 带空格的名字（`set_gid`）：matplotlib 原样写进 SVG 的 id，安全闸的 id 语法不认
USER_GID_SCRIPT = SCRIPT.replace(
    '    ax.set_title("Source title")',
    '    ax.set_gid("面板 A")\n    fig.patch.set_gid("背景 图")\n    ax.set_title("Source title")',
)


def test_canvas_svg_of_a_script_figure_with_user_gid_exports(project):
    """反馈包：用户脚本 set_gid 了中文名，导出级 SVG 快照被整份拒收，SVG/PDF/PNG 全挂。可信 worker 边界改名后照常导出。"""
    client, root = project
    (root / "plot.py").write_text(USER_GID_SCRIPT, encoding="utf-8")
    source = run_script(client)
    body, outputs = output(client, spec(source, scope="canvas", formats=("svg", "pdf")))
    assert body["status"] == "done", body
    assert outputs["svg"]["status"] == "done", outputs["svg"]


def _run_script_on_disk(root):
    """按脚本自己的 cwd 跑一遍，让项目里真的有一份 `F.pdf`（probe 的 worker 在别处落产物）。"""
    import os
    import subprocess

    subprocess.run(
        [sys.executable, "-c", "import runpy; runpy.run_path('plot.py')['main']()"],
        cwd=root,
        env={**os.environ, "MPLBACKEND": "agg"},
        check=True,
    )


def _disk_snapshot_reference(root, source="F.pdf"):
    """磁盘别名（`F.pdf` / `F.svg`）的独立接纳快照引用（捕获时按 static 字节绑定保存）。"""
    record = svgstore.load(
        root,
        source,
        patchspec.patch_hash([]),
        static_sha256=figcapture.hash_file(root / source)[0],
        remap_fingerprint=m.engine_inputremap.fingerprint(root),
        storage_root=m._svg_storage_root(root),
    )
    assert record is not None and record.get("snapshot_ref"), record
    return record["snapshot_ref"]


def test_original_pdf_only_uses_the_saved_snapshot_when_the_disk_file_changed(project):
    """明确引用指向保存时的 PDF：磁盘同名文件被替换后，PDF-only 也必须交存档版本（Codex #1926 P1）。"""
    import pikepdf

    client, root = project
    _run_script_on_disk(root)
    run_script(client)
    reference = _disk_snapshot_reference(root)
    changed = pikepdf.new()
    changed.add_blank_page(page_size=(300, 300))
    changed.save(root / "F.pdf")
    body, outputs = output(
        client, spec("F.pdf", scope="original", formats=("pdf",), reference=reference)
    )
    assert outputs["pdf"]["status"] == "done", body
    produced = Path(body["export_dir"]) / outputs["pdf"]["name"]
    with pikepdf.open(produced) as pdf:
        box = pdf.pages[0].MediaBox
        width_pt = float(box[2]) - float(box[0])
        height_pt = float(box[3]) - float(box[1])
    # 脚本是 figsize=(3, 2) → 216×144pt；被替换的空白页是 300×300pt。
    assert width_pt == pytest.approx(216.0)
    assert height_pt == pytest.approx(144.0)


def test_original_export_with_a_historical_input_rejects_a_cold_execution(project, monkeypatch):
    """历史输入没有唯一活执行时拒绝，绝不退回磁盘同名文件（Codex #1926 P1）。"""
    client, root = project
    _run_script_on_disk(root)
    run_script(client)
    reference = _disk_snapshot_reference(root)
    request = spec("F.pdf", scope="original", formats=("pdf",))
    request["original"]["figure_origin"] = {
        "version": 1,
        "snapshot": reference,
        "patches": [],
    }
    # 同进程、活 Figure 还在：出处准入成立，照常导出。
    body, outputs = output(client, request)
    assert outputs["pdf"]["status"] == "done", body
    pool.shutdown_all(figures_dir=str(root), wait=True)
    m.reset_projects()
    m.open_project(str(root))
    monkeypatch.setattr(
        pool, "get", lambda *a, **k: pytest.fail("cold origin export executed code")
    )
    response = client.post("/api/export", json=request)
    assert response.status_code >= 400, response.get_json()
    payload = response.get_json()
    assert payload["status"] == "failed", payload
    assert payload["code"] == "svg_source_unavailable", payload


def test_cold_origin_replay_requests_the_archived_execution_profile(project, monkeypatch):
    """冷回放按归档回执的档位解析 worker；native 离线时拒绝，不静默降级到 safe（Codex #1926 P1）。"""
    _client, root = project
    _run_script_on_disk(root)
    seen = []

    def resolve(**kwargs):
        seen.append(kwargs["execution_profile"])
        if kwargs["execution_profile"] != m.engine_enginesession.PROFILE_NATIVE:
            raise AssertionError("cold replay fell back to a safe session")
        raise m.engine_runcodes.RunError(m.engine_runcodes.NATIVE_SESSION_OFFLINE)

    monkeypatch.setattr(m.engine_enginesession, "resolve", resolve)
    record = {
        "receipt": {"profile": m.engine_enginesession.PROFILE_NATIVE},
        "execution_owner": {"script": "plot.py", "run_config": None},
    }
    with pytest.raises(m.engine_runcodes.RunError) as excinfo:
        m._replay_figure_origin(
            "F.pdf",
            {"version": 1, "snapshot": {}, "patches": []},
            record,
            SimpleNamespace(path=root),
        )
    assert excinfo.value.code == m.engine_runcodes.NATIVE_SESSION_OFFLINE
    assert seen == [m.engine_enginesession.PROFILE_NATIVE]


def test_original_export_checks_the_origin_even_with_a_saved_snapshot(project, monkeypatch):
    """同时带快照与出处时，快照不是出处授权：冷进程没有唯一活执行就拒绝（Codex #1926 P1 残项）。"""
    client, root = project
    _run_script_on_disk(root)
    run_script(client)
    reference = _disk_snapshot_reference(root)
    request = spec("F.pdf", scope="original", formats=("pdf",), reference=reference)
    request["original"]["figure_origin"] = {
        "version": 1,
        "snapshot": reference,
        "patches": [],
    }
    body, outputs = output(client, request)
    assert outputs["pdf"]["status"] == "done", body
    pool.shutdown_all(figures_dir=str(root), wait=True)
    m.reset_projects()
    m.open_project(str(root))
    monkeypatch.setattr(
        pool, "get", lambda *a, **k: pytest.fail("cold origin export executed code")
    )
    response = client.post("/api/export", json=request)
    assert response.status_code >= 400, response.get_json()
    payload = response.get_json()
    assert payload["status"] == "failed", payload
    assert payload["code"] == "svg_source_unavailable", payload


def test_annotated_eps_for_a_historical_svg_asset_uses_its_origin(project):
    """未编辑 `.svg` 的带标注 EPS 有出处时走出处执行，不再按当前文件绑定（Codex #1926 P1 残项）。"""
    client, root = project
    _disk_svg_from_script(root, (3, 2))
    run_script(client)
    reference = _disk_snapshot_reference(root, "F.svg")
    # 当前文件字节改掉：按当前文件绑定的那条路会 eps_source_unverified，存档出处不受影响。
    (root / "F.svg").write_bytes(SVG_ASSET)
    request = spec("F.svg", scope="original", formats=("eps",))
    request["original"].update(
        {
            "w_mm": 76.2,
            "h_mm": 50.8,
            "objects": [
                {
                    "id": "note",
                    "type": "text",
                    "text": "note",
                    "x_mm": 5,
                    "y_mm": 5,
                    "w_mm": 40,
                    "h_mm": 8,
                    "size_pt": 10,
                }
            ],
            "figure_origin": {"version": 1, "snapshot": reference, "patches": []},
        }
    )
    body, outputs = output(client, request)
    assert outputs["eps"]["status"] == "done", body


def test_annotated_eps_cannot_mix_a_new_execution_with_the_frozen_pdf(project, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    client, root = project
    source = run_script(client)
    original = m._produce_annotated_eps

    def replace_execution(*args, **kwargs):
        assert kwargs["expect_receipt_id"]
        pool.shutdown_all(figures_dir=str(root), wait=True)
        # A second request has its own Flask context; nesting a client request
        # on this export's thread would replace its request-local project state.
        with ThreadPoolExecutor(max_workers=1) as executor:
            executor.submit(run_script, m.app.test_client()).result(timeout=60)
        return original(*args, **kwargs)

    monkeypatch.setattr(m, "_produce_annotated_eps", replace_execution)
    request = spec(source, scope="original", formats=("pdf", "eps"))
    request["original"].update(w_mm=76.2, h_mm=50.8, pad_mm=[2, 2, 2, 2])
    body, outputs = output(client, request)
    assert body["status"] == "partial", body
    assert outputs["pdf"]["status"] == "done", body
    assert outputs["eps"]["status"] == "failed", body


def test_merged_pdf_page_cache_distinguishes_a_historical_origin(project):
    """多页 PDF 的页缓存键必须带出处：两页同 id/overrides/快照字段时不能复用另一页的历史渲染（Codex #1926 新 P1）。"""
    import pikepdf
    import pymupdf

    client, root = project
    _run_script_on_disk(root)
    run_script(client)
    reference = _disk_snapshot_reference(root)
    changed = pikepdf.new()
    changed.add_blank_page(page_size=(300, 300))
    changed.save(root / "F.pdf")
    request = {
        "scope": "original",
        "filename": "merged",
        "formats": ["pdf"],
        "merge_pdf": {
            "pages": [
                {
                    "figure_id": "F.pdf",
                    "source_kind": "vector",
                    "figure_origin": {
                        "version": 1,
                        "snapshot": reference,
                        "patches": [],
                    },
                },
                {"figure_id": "F.pdf", "source_kind": "vector"},
            ]
        },
    }
    body, outputs = output(client, request)
    assert outputs["pdf"]["status"] == "done", body
    produced = Path(body["export_dir"]) / outputs["pdf"]["name"]
    with pymupdf.open(produced) as pdf:
        sizes = [(round(page.rect.width), round(page.rect.height)) for page in pdf]
    assert sizes == [(216, 144), (300, 300)], sizes


def test_archived_pdf_raster_reports_the_archived_page_size(project):
    """存档 PDF 出 PNG/TIFF 时，回报尺寸必须是存档那一页，不是请求里替换文件的 w/h（Codex #1926 P2）。"""
    import pikepdf

    client, root = project
    _run_script_on_disk(root)
    run_script(client)
    reference = _disk_snapshot_reference(root)
    changed = pikepdf.new()
    changed.add_blank_page(page_size=(288, 288))
    changed.save(root / "F.pdf")
    request = spec("F.pdf", scope="original", formats=("png",), reference=reference)
    request["original"]["w_mm"] = 101.6
    request["original"]["h_mm"] = 101.6
    body, outputs = output(client, request)
    assert outputs["png"]["status"] == "done", body
    assert outputs["png"]["dimensions"]["mm"] == pytest.approx([76.2, 50.8], abs=0.01)


def test_execution_source_forwards_the_archived_profile_to_the_replay_lookup(monkeypatch):
    """冷回放的第二次取会话也要带归档档位，不能退回 safe（Codex #1926 P1 残项）。"""
    calls = []
    monkeypatch.setattr(m, "_serialize_figure_with_worker", lambda *a, **k: calls.append(k))
    monkeypatch.setattr(m, "_load_svg_snapshot", lambda *a, **k: None)
    with pytest.raises(m.engine_exportreq.ExportRequestError):
        m._execution_source(
            {"id": "F.pdf"}, 600, None, None, include_svg=True, execution_profile="native"
        )
    assert calls and calls[0]["execution_profile"] == "native"


def test_serialize_figure_with_worker_forwards_the_archived_profile(monkeypatch):
    seen = []

    def engine_worker(rel_id, **kwargs):
        seen.append(kwargs)
        return None, "F"

    monkeypatch.setattr(m, "_engine_worker", engine_worker)
    monkeypatch.setattr(m, "_has_runnable_script", lambda rel: rel == "F.pdf")
    assert (
        m._serialize_figure_with_worker(
            "F.pdf", [], "pdf", 600, include_svg=True, execution_profile="native"
        )
        is None
    )
    assert seen == [{"existing_only": True, "execution_profile": "native"}]


def _title_gid(client, source):
    response = client.post("/api/engine/render", json={"id": source, "patches": []})
    assert response.status_code == 200, response.get_json()
    return next(
        el["gid"]
        for el in response.get_json()["manifest"]["elements"]
        for prop in el.get("editable", [])
        if prop["prop"] == "text" and prop.get("value") == "Source title"
    )


def _save_edit(client, source, gid, index, name="work"):
    patches = [{"gid": gid, "prop": "text", "value": f"Edited title {index}"}]
    response = client.post("/api/engine/render", json={"id": source, "patches": patches})
    assert response.status_code == 200, response.get_json()
    saved = client.post(f"/api/layouts/{name}?target=project", json=document(source, patches))
    assert saved.status_code == 200, saved.get_json()
    return patches, saved.get_json()


def _save_edit_through_reclaim(client, source, gid, index, name="work"):
    """The save that finds the store full starts a background reclaim (it holds a document
    lock, so it cannot wait for every lock); the next save of the same edit gets in."""
    patches, saved = _save_edit(client, source, gid, index, name)
    if saved.get("svg_snapshot_warnings"):
        m._wait_svg_reclaim()
        patches, saved = _save_edit(client, source, gid, index, name)
    return patches, saved


def _snapshot_store_bytes(root):
    store = root / "tavottofile" / "figure_snapshots"
    return sum(p.stat().st_size for p in store.rglob("*") if p.is_file() and p.name != ".lock")


def test_full_project_snapshot_store_reclaims_unreferenced_edits_on_save(project, monkeypatch):
    """One user's report: repeated edits filled the project store; SVG export had no way out."""
    from tavotto.engine import svgstore

    client, root = project
    monkeypatch.setattr(svgstore, "RECLAIM_GRACE_SECONDS", 0, raising=False)
    source = run_script(client)
    kept = client.post("/api/layouts/kept?target=project", json=document(source, []))
    assert kept.status_code == 200, kept.get_json()
    kept_ref = kept.get_json()["figure_snapshots"]["panel"]
    gid = _title_gid(client, source)
    first_patches, first = _save_edit(client, source, gid, 1)
    first_ref = first["figure_snapshots"]["panel"]
    for index in (2, 3):
        _save_edit(client, source, gid, index)
    monkeypatch.setattr(svgstore, "MAX_TOTAL_BYTES", _snapshot_store_bytes(root) + 200)
    _, full = _save_edit_through_reclaim(client, source, gid, 4)
    assert not full.get("svg_snapshot_warnings"), full
    assert full["figure_snapshots"]["panel"]["snapshotId"]
    archives = {p.stem for p in (root / "tavottofile" / "figure_snapshots" / "snapshots").glob("*")}
    # A saved document still references this one; it is never reclaimed.
    assert kept_ref["snapshotId"] in archives
    # The overwritten edit is referenced by nothing any more.
    assert first_ref["snapshotId"] not in archives
    body, outputs = output(client, spec(source, scope="original", reference=kept_ref))
    assert_svg(body, outputs["svg"], text=True)
    # A reference whose variant was reclaimed asks for a rerun in one line, like any
    # missing snapshot; it is never an unexplained failure.
    stale = client.post(
        "/api/export",
        json=spec(source, scope="original", patches=first_patches, reference=first_ref),
    )
    assert stale.get_json()["code"] == "svg_snapshot_missing", stale.get_json()


def test_full_project_snapshot_store_deletes_nothing_when_documents_cannot_be_scanned(
    project, monkeypatch
):
    from tavotto.engine import svgstore

    client, root = project
    monkeypatch.setattr(svgstore, "RECLAIM_GRACE_SECONDS", 0, raising=False)
    source = run_script(client)
    gid = _title_gid(client, source)
    for index in (1, 2, 3):
        _save_edit(client, source, gid, index)
    monkeypatch.setattr(svgstore, "MAX_TOTAL_BYTES", _snapshot_store_bytes(root) + 200)
    monkeypatch.setattr(m, "_svg_reference_corpus", lambda root: None, raising=False)
    store = root / "tavottofile" / "figure_snapshots"
    before = sorted(p.name for p in store.rglob("*") if p.is_file())
    _, full = _save_edit(client, source, gid, 4)
    assert full["svg_snapshot_warnings"] == [source], full
    m._wait_svg_reclaim()
    assert sorted(p.name for p in store.rglob("*") if p.is_file()) == before
    # A store that could not be reclaimed is not rescanned on every following edit.
    monkeypatch.setattr(
        m, "_svg_reference_corpus", lambda root: pytest.fail("rescanned inside the backoff")
    )
    _, again = _save_edit(client, source, gid, 5)
    assert again["svg_snapshot_warnings"] == [source], again


def test_reclaim_failure_still_reports_the_original_full_store(project, monkeypatch):
    from tavotto.engine import svgstore

    client, root = project
    monkeypatch.setattr(svgstore, "RECLAIM_GRACE_SECONDS", 0, raising=False)
    source = run_script(client)
    gid = _title_gid(client, source)
    for index in (1, 2, 3):
        _save_edit(client, source, gid, index)
    monkeypatch.setattr(svgstore, "MAX_TOTAL_BYTES", _snapshot_store_bytes(root) + 200)

    def busy(*args, **kwargs):
        raise TimeoutError("Figure snapshot store is busy")

    monkeypatch.setattr(svgstore, "reclaim", busy, raising=False)
    _, full = _save_edit(client, source, gid, 4)
    assert full["svg_snapshot_warnings"] == [source], full
    m._wait_svg_reclaim()
    _, again = _save_edit(client, source, gid, 4)
    assert again["svg_snapshot_warnings"] == [source], again


def test_reclaim_keeps_references_frozen_earlier_in_the_same_save(project):
    client, root = project
    pending = {"objects": [{"figureSnapshot": {"snapshotId": "f" * 64}}]}
    token = m._SVG_PENDING_DOCUMENT.set(pending)
    try:
        corpus = m._svg_reference_corpus(root)
    finally:
        m._SVG_PENDING_DOCUMENT.reset(token)
    assert corpus is not None and ("f" * 64).encode() in corpus


def _checkpoint(client, source, patches, reference, **kind):
    body = document(source, patches)
    body["canvases"][0]["objects"][0]["figureSnapshot"] = reference
    response = client.post("/api/versions/work-doc", json={"doc": body, **kind})
    assert response.status_code == 200, response.get_json()


def test_auto_checkpoints_do_not_pin_snapshots_but_named_versions_do(project, monkeypatch):
    """Long sessions write an auto checkpoint every few minutes; they must not refill the store."""
    from tavotto.engine import svgstore

    client, root = project
    monkeypatch.setattr(svgstore, "RECLAIM_GRACE_SECONDS", 0, raising=False)
    source = run_script(client)
    gid = _title_gid(client, source)
    named_patches, named = _save_edit(client, source, gid, 0)
    named_ref = named["figure_snapshots"]["panel"]
    _checkpoint(client, source, named_patches, named_ref, name="Submitted version")
    patches, first = _save_edit(client, source, gid, 1)
    _checkpoint(client, source, patches, first["figure_snapshots"]["panel"], auto=True)
    # Room for three variants: the named one, the newest one and the incoming edit.
    monkeypatch.setattr(svgstore, "MAX_TOTAL_BYTES", _snapshot_store_bytes(root) * 3 // 2 + 200)
    auto_refs = []
    for index in range(2, 9):  # several times what the budget holds
        patches, saved = _save_edit_through_reclaim(client, source, gid, index)
        assert not saved.get("svg_snapshot_warnings"), (index, saved)
        reference = saved["figure_snapshots"]["panel"]
        auto_refs.append(reference["snapshotId"])
        _checkpoint(client, source, patches, reference, auto=True)
    archives = {p.stem for p in (root / "tavottofile" / "figure_snapshots" / "snapshots").glob("*")}
    assert named_ref["snapshotId"] in archives
    assert not set(auto_refs[:-2]) <= archives


def test_reference_scan_reads_the_legacy_file_while_a_migration_is_pending(project):
    client, root = project
    versions = root / "tavottofile" / "versions"
    store = versions / "doc.vx"
    store.mkdir(parents=True)
    (store / "migration.json").write_text(json.dumps({"state": "pending"}), encoding="utf-8")
    named = "a" * 64
    auto = "b" * 64
    legacy = {
        "versions": [
            {"id": "v1-1", "name": "Submitted", "doc": {"ref": {"snapshotId": named}}},
            {"id": "v2-2", "auto": True, "doc": {"ref": {"snapshotId": auto}}},
        ]
    }
    (versions / "doc.json").write_text(json.dumps(legacy), encoding="utf-8")
    corpus = m._svg_reference_corpus(root)
    assert corpus is not None
    assert named.encode() in corpus
    assert auto.encode() not in corpus


def test_reference_scan_fails_closed_when_version_envelopes_cannot_be_listed(project, monkeypatch):
    client, root = project
    store = root / "tavottofile" / "versions" / "doc.vx"
    (store / "s").mkdir(parents=True)
    (store / "index.json").write_text("{}", encoding="utf-8")

    def unreadable(*args, **kwargs):
        raise m.engine_versionstore.IndexUnreadable("permission denied")

    real_listdir = os.listdir

    def listdir(path):
        if Path(path) == store / "s":
            raise PermissionError("permission denied")
        return real_listdir(path)

    monkeypatch.setattr(m.engine_versionstore, "list_index", unreadable)
    monkeypatch.setattr(m.os, "listdir", listdir)
    assert m._svg_reference_corpus(root) is None


def test_reclaim_excludes_document_and_version_commits_from_scan_to_delete(project, monkeypatch):
    """A named version committed while reclaim runs waits for it, never lands between scan and delete."""
    from tavotto.engine import svgstore

    client, root = project
    seen = {}
    real = svgstore.reclaim

    def observed(*args, **kwargs):
        # Every document lock stripe is held by the reclaiming thread right now.
        seen["held"] = all(lock.locked() for lock in m._DOCUMENT_LOCKS)
        return real(*args, **kwargs)

    monkeypatch.setattr(svgstore, "reclaim", observed)
    (root / "tavottofile" / "figure_snapshots").mkdir(parents=True)
    m._reclaim_svg_snapshots_now(root, 0)
    assert seen == {"held": True}
    assert not any(lock.locked() for lock in m._DOCUMENT_LOCKS)


def test_reclaim_requested_under_a_document_lock_runs_in_the_background(project, monkeypatch):
    client, root = project
    ran = []
    monkeypatch.setattr(m, "_reclaim_svg_snapshots_now", lambda r, n: ran.append(r) or 0)
    with m._document_lock(root / "tavottofile" / "x.json"):
        assert m._reclaim_svg_snapshots(root, incoming_bytes=1) == 0
    m._wait_svg_reclaim()
    assert ran == [root]


@pytest.fixture(autouse=True)
def _legacy_layout_file_form(monkeypatch):
    """ADR 0211 第二期 PR 3 起「排版写成目录形态」默认开；这份用例钉的是改造前 `tavottofile/<名>.json` 的形态与语义，
    显式关开关来跑（与 `TAVOTTO_LAYOUT_DIR_WRITER=0` 应急回退同一档；环境变量也让子进程一并关）。目录形态的对应用例在 `tests/test_layoutdir.py`。"""
    from tavotto.engine import layoutdir

    monkeypatch.setattr(layoutdir, "WRITER_ENABLED", False)
    monkeypatch.setenv(layoutdir.WRITER_ENV, "0")


def test_canvas_svg_export_writes_names_groups_and_one_clip_and_passes_strict_inspection(project):
    """ADR 0208 §七之三 端到端：载荷 → 真实导出作业 → 产物检视（strict）。名字（中文）写进 `id`、文档的组是嵌套 `<g>`、
    剪切组的蒙版只写一次；同一份载荷的 PDF 照常交付。"""
    client, _ = project
    mask = {
        "type": "path",
        "x_mm": 10,
        "y_mm": 10,
        "w_mm": 20,
        "h_mm": 12,
        "group": "g_zoom",
        "subpaths": [
            {"closed": True, "nodes": [{"p": [0, 0]}, {"p": [1, 0]}, {"p": [1, 1]}, {"p": [0, 1]}]}
        ],
    }

    def rect(i, x, name, **kw):
        return {
            "type": "shape",
            "shape": "rect",
            "id": i,
            "x_mm": x,
            "y_mm": 10,
            "w_mm": 20,
            "h_mm": 12,
            "stroke_pt": 1,
            "color": "#333333",
            "fill": "#E69F00",
            "name": name,
            **kw,
        }

    value = {
        "scope": "canvas",
        "filename": "result",
        "formats": ["svg", "pdf"],
        "overwrite": "replace",
        "inspection": {"mode": "strict"},
        "canvas": {
            "page_w_mm": 120,
            "page_h_mm": 90,
            "objects": [
                rect("a", 5, "细胞膜", group_path=["g_all"]),
                rect("b", 30, "放大 细胞核", group_path=["g_all", "g_zoom"], clip=[mask]),
                rect("c", 55, "染色质", group_path=["g_all", "g_zoom"], clip=[mask]),
            ],
        },
    }
    body, outputs = output(client, value)
    assert body["status"] == "done", body
    assert outputs["pdf"]["status"] == "done"
    assert outputs["svg"]["status"] == "done", body
    data = (Path(body["export_dir"]) / outputs["svg"]["name"]).read_bytes()
    root = ET.fromstring(data)
    ns = "{http://www.w3.org/2000/svg}"
    ids = [e.get("id") for e in root.iter() if e.get("id")]
    assert {"细胞膜", "放大_细胞核", "染色质"} <= set(ids)
    assert len(ids) == len(set(ids))
    assert data.count(b"<clipPath") == 1 and data.count(b"clip-path=") == 1
    groups = [g for g in root.iter(f"{ns}g") if set(g.attrib) <= {"id", "clip-path"}]
    assert len(groups) == 2  # g_all 与它里面的 g_zoom（页面翻转用的根 `<g>` 带变换，不算文档的组）


@pytest.mark.parametrize("annotated", [False, True])
def test_cold_static_fallback_cannot_acquire_a_later_figure(project, monkeypatch, annotated):
    client, root = project
    _run_script_on_disk(root)
    run_script(client)
    pool.shutdown_all(figures_dir=str(root), wait=True)
    monkeypatch.setattr(pool, "get", lambda *a, **k: pytest.fail("export ran a cold script"))
    # PDF 冻结自磁盘原件之后，EPS 只认「重放出来与这份字节是同一幅画」：脚本改过就拒绝，PDF 照常
    (root / "plot.py").write_text(SCRIPT.replace("[0, 1, 0]", "[1, 0, 1]"), encoding="utf-8")
    value = spec("F.pdf", scope="original", formats=("pdf", "eps"))
    if annotated:
        value["original"].update(w_mm=76.2, h_mm=50.8)
        value["original"]["objects"] = [
            {
                "type": "text",
                "id": "note",
                "text": "note",
                "x_mm": 2,
                "y_mm": 2,
                "w_mm": 20,
                "h_mm": 8,
                "font_size_pt": 8,
                "color": "#000000",
            }
        ]
    body, outputs = output(client, value)
    assert body["status"] == "partial", body
    assert outputs["pdf"]["status"] == "done"
    assert outputs["eps"]["error"]["code"] == "eps_source_unverified"


def test_unrun_scripted_pdf_original_svg_says_run_the_script_not_use_pdf(project):
    """QA 1207 P1-2a：有可重跑脚本、本次会话没跑过的 PDF 图，按原图导 SVG 要说「先运行脚本」。

    `svg_source_unsupported` 的文案是「请改用 PDF」，只属于真正没有脚本的静态来源。
    """
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    client, root = project
    fig, ax = plt.subplots(figsize=(3, 2))
    ax.plot([0, 1, 2], [0, 1, 0])
    fig.savefig(root / "F.pdf")
    plt.close(fig)
    assert m._has_runnable_script("F.pdf")
    response = client.post("/api/export", json=spec("F.pdf", scope="original", formats=("svg",)))
    body = response.get_json()
    codes = {o["error"]["code"] for o in body.get("outputs", []) if o.get("error")}
    codes.add(body.get("code"))
    assert "svg_snapshot_missing" in codes, body
    assert "svg_source_unsupported" not in codes, body


def _outline_spec(source, **kw):
    return {**spec(source, **kw), "svg_outline_text": True}


@pytest.mark.parametrize(
    ("scope", "formats"),
    [("original", ("svg",)), ("original", ("pdf", "svg")), ("canvas", ("svg",))],
)
def test_svg_outline_text_option_writes_no_text_elements(project, scope, formats):
    """反馈：SVG 插进 Word 再转 PDF 字距会变。用户勾「文字转为轮廓」时，图内文字与画布文字都画成路径。"""
    client, _ = project
    source = run_script(client)
    body, outputs = output(client, spec(source, scope=scope, formats=formats))
    assert body["status"] == "done", body
    # 不勾：照旧保留 <text>（ADR 0144 默认值不变）
    assert "Source title" in _canvas_panel_texts(body, outputs)
    body, outputs = output(client, _outline_spec(source, scope=scope, formats=formats))
    assert body["status"] == "done", body
    assert body["request"]["svg_outline_text"] is True
    path = Path(body["export_dir"]) / outputs["svg"]["name"]
    root = ET.fromstring(path.read_bytes())
    assert not list(root.iter("{http://www.w3.org/2000/svg}text"))
    assert list(root.iter("{http://www.w3.org/2000/svg}path"))
    if scope == "original":
        assert outputs["svg"]["manifest"]["text_outlined"] is True
    if "pdf" in formats:
        assert outputs["pdf"]["status"] == "done"


@pytest.mark.parametrize("edited", [False, True])
@pytest.mark.parametrize("respawn_via", ["preview_png", "pdf_export"])
def test_runtime_panel_persists_archive_snapshot_after_lru_respawn(
    project, monkeypatch, edited, respawn_via
):
    """Issue #3621 #2：runtime 图在 worker 被 LRU 淘汰并经预览/导出冷重拉后，
    磁盘 sources/ 仍停在旧回执；此时自动保存应走 archive_only 持久化 figureSnapshot
    （不篡改 sources 活跃标记、不抛 ValueError），重启后凭该快照可直接导 SVG 而无需重跑脚本。
    """
    client, root = project
    source = run_script(client)
    store = m._svg_storage_root(root)
    marker = next((store / "sources").glob("*.json"))
    before_marker = marker.read_bytes()

    patches = []
    if edited:
        gid = _title_gid(client, source)
        patches = [{"gid": gid, "prop": "text", "value": "After LRU respawn"}]

    # 模拟多脚本触发 LRU 淘汰：旧 worker 关闭，但磁盘 sources/ 标记仍停在旧回执
    pool.shutdown_all(figures_dir=str(root), wait=True)

    # 随后的预览 / PDF 导出冷启动新 safe worker（新回执），但不会调 _materialize_runtime 推进 sources/
    if respawn_via == "preview_png":
        preview = client.post(
            "/api/engine/preview_png", json={"id": source, "patches": patches, "max_px": 256}
        )
        assert preview.status_code == 200, preview.data
    else:
        pdf_body, _ = output(
            client, spec(source, scope="original", patches=patches, formats=("pdf",))
        )
        assert pdf_body["status"] == "done", pdf_body

    # 确认磁盘 sources/ 确实仍停在旧回执
    assert marker.read_bytes() == before_marker

    # 自动保存必须归档并落盘 figureSnapshot，而不是因回执不匹配 sources/ 而抛 ValueError
    saved = client.put("/api/autosave/d_lru", json=document(source, patches))
    assert saved.status_code == 200, saved.get_json()
    body = saved.get_json()
    assert not body.get("svg_snapshot_warnings"), body
    ref = body["figure_snapshots"]["panel"]
    assert ref["sourceId"] == source and ref["snapshotId"]
    disk_panel = client.get("/api/autosave/d_lru").get_json()["canvases"][0]["objects"][0]
    assert disk_panel["figureSnapshot"] == ref
    # archive_only 不改写显式运行落下的 sources/ 当前标记
    assert marker.read_bytes() == before_marker

    # 重启进程后凭落盘的 figureSnapshot 直接导出 SVG，不得再起 worker 重跑脚本
    pool.shutdown_all(figures_dir=str(root), wait=True)
    m.reset_projects()
    m.open_project(str(root))
    monkeypatch.setattr(
        pool, "get", lambda *a, **k: pytest.fail("archived runtime snapshot reran script")
    )
    export_body, outputs = output(
        client,
        spec(source, scope="original", patches=patches, formats=("pdf", "svg"), reference=ref),
    )
    assert export_body["status"] == "done", export_body
    # 重启后仍交可编辑文字（#3674 的旁存文字版随归档一起写下）
    # assert_svg 只认原标题，改过标题的那组直接查新标题仍是 <text>
    title = "After LRU respawn" if edited else "Source title"
    data = (Path(export_body["export_dir"]) / outputs["svg"]["name"]).read_bytes()
    texts = ET.fromstring(data).iter("{http://www.w3.org/2000/svg}text")
    assert any(title in "".join(t.itertext()) for t in texts)


def _drop_kept_text(root):
    """旁存的文字版没了（换过电脑的项目包、旧版本存下的排版）。"""
    kept = m._svg_storage_root(root).parent / svgtextstore.DIRNAME
    assert list(kept.glob("*.svg"))
    shutil.rmtree(kept)


def _edited_and_saved(client, source):
    """改一处标题、保存排版：编辑过的图也会存档，之后的导出带着这份存档的引用。"""
    manifest = client.post("/api/engine/render", json={"id": source, "patches": []}).get_json()[
        "manifest"
    ]
    gid = next(e["gid"] for e in manifest["elements"] if e.get("role") == "line")
    patches = [{"gid": gid, "prop": "color", "value": "#005585"}]
    assert (
        client.post("/api/engine/render", json={"id": source, "patches": patches}).status_code
        == 200
    )
    saved = client.post("/api/layouts/first?target=project", json=document(source, patches))
    assert saved.status_code == 200, saved.get_json()
    return patches, saved.get_json()["figure_snapshots"]["panel"]


def _source_title_kept(body, item):
    assert item["status"] == "done", body
    root = ET.fromstring((Path(body["export_dir"]) / item["name"]).read_bytes())
    return any(
        "Source title" in "".join(t.itertext())
        for t in root.iter("{http://www.w3.org/2000/svg}text")
    )


@pytest.mark.parametrize("formats", [("svg",), ("svg", "pdf")], ids=["svg", "svg-pdf"])
@pytest.mark.parametrize("scope", ["original", "canvas"])
def test_an_edited_and_saved_figure_still_exports_editable_svg_text(project, scope, formats):
    """存档里只有轮廓版 SVG；图还开着时文字版照样要交，线色也是改后的。"""
    client, _ = project
    source = run_script(client)
    patches, reference = _edited_and_saved(client, source)
    value = spec(source, scope=scope, formats=formats, patches=patches, reference=reference)
    body, outputs = output(client, value)
    assert _source_title_kept(body, outputs["svg"])
    data = (Path(body["export_dir"]) / outputs["svg"]["name"]).read_text(encoding="utf-8")
    assert "#005585" in data.lower()
    assert outputs["svg"].get("text_outlined") is not True
    # 用户选了「转为轮廓」就照旧
    body, outputs = output(client, {**value, "svg_outline_text": True})
    assert not _source_title_kept(body, outputs["svg"])


@pytest.mark.parametrize("scope", ["original", "canvas"])
def test_the_text_variant_follows_the_archive_not_later_edits(project, monkeypatch, scope):
    """存档后又改了颜色、却用旧存档导出：文字版画的是存档那一版，图关掉后也一样，不为此重跑脚本。"""
    client, root = project
    source = run_script(client)
    patches, reference = _edited_and_saved(client, source)
    later = [{**patches[0], "value": "#AA3377"}]
    assert (
        client.post("/api/engine/render", json={"id": source, "patches": later}).status_code == 200
    )
    value = spec(source, scope=scope, patches=patches, reference=reference)
    body, outputs = output(client, value)
    data = (Path(body["export_dir"]) / outputs["svg"]["name"]).read_text(encoding="utf-8").lower()
    assert _source_title_kept(body, outputs["svg"])
    assert "#005585" in data and "#aa3377" not in data
    pool.shutdown_all(figures_dir=str(root), wait=True)
    monkeypatch.setattr(pool, "get", lambda *a, **k: pytest.fail("SVG export reran the script"))
    body, outputs = output(client, value)
    data = (Path(body["export_dir"]) / outputs["svg"]["name"]).read_text(encoding="utf-8").lower()
    assert _source_title_kept(body, outputs["svg"])
    assert "#005585" in data and "#aa3377" not in data
    _drop_kept_text(root)
    body, outputs = output(client, value)
    assert not _source_title_kept(body, outputs["svg"])


@pytest.mark.parametrize("formats", [("svg",), ("svg", "pdf")], ids=["svg", "svg-pdf"])
@pytest.mark.parametrize("scope", ["original", "canvas"])
def test_a_reopened_figure_exports_editable_svg_text_without_running_the_script(
    project, monkeypatch, scope, formats
):
    """重开软件、不点开图就导出（常驻进程被挤掉同理）：没有活图，文字版取保存时旁存的那一份。"""
    client, root = project
    source = run_script(client)
    patches, reference = _edited_and_saved(client, source)
    pool.shutdown_all(figures_dir=str(root), wait=True)
    m.reset_projects()
    root = root.rename(root.with_name("moved"))  # 项目整个搬走，旁存件跟着走
    m.open_project(str(root))
    monkeypatch.setattr(pool, "get", lambda *a, **k: pytest.fail("SVG export reran the script"))
    value = spec(source, scope=scope, formats=formats, patches=patches, reference=reference)
    body, outputs = output(client, value)
    assert _source_title_kept(body, outputs["svg"])
    data = (Path(body["export_dir"]) / outputs["svg"]["name"]).read_text(encoding="utf-8")
    assert "#005585" in data.lower()
    assert outputs["svg"].get("text_outlined") is not True

    def pdf_bytes():
        body, outputs = output(client, {**value, "formats": ["pdf", "svg"]})
        return (Path(body["export_dir"]) / outputs["pdf"]["name"]).read_bytes()

    if scope == "original":  # 旁存件只换 SVG 的文字版，PDF 字节不变
        with_kept = pdf_bytes()
    body, outputs = output(client, {**value, "svg_outline_text": True})
    assert not _source_title_kept(body, outputs["svg"])
    if scope == "original":
        _drop_kept_text(root)
        assert pdf_bytes() == with_kept


#: 常见画法各来一样：补写那一遍必须与存档判成同一幅画，否则「保存后仍可编辑」等于没修
BUSY_SCRIPT = """import numpy as np
import matplotlib.pyplot as plt

def main():
    fig, axs = plt.subplots(2, 2, figsize=(5, 4), LAYOUT)
    x = np.linspace(0, 6, 30)
    axs[0, 0].plot(x, np.sin(x), "o-", label="a"); axs[0, 0].plot(x, np.cos(x), "s--", label="b")
    axs[0, 0].legend(); axs[0, 0].set_title("Source title")
    im = axs[0, 1].imshow(np.arange(16).reshape(4, 4)); fig.colorbar(im, ax=axs[0, 1])
    axs[1, 0].bar(["x", "y"], [1, 2], yerr=.2, hatch="//"); axs[1, 0].set_ylabel(r"$\\alpha^2$")
    axs[1, 1].scatter(x, x**2, c=x); axs[1, 1].fill_between(x, x**2, alpha=.3)
    fig.savefig("F.pdf")
"""


@pytest.mark.parametrize("layout", ["layout='constrained'", "layout='tight'", "dpi=100"])
def test_ordinary_drawings_are_recognised_as_the_archived_picture(project, layout):
    client, root = project
    (root / "plot.py").write_text(BUSY_SCRIPT.replace("LAYOUT", layout), encoding="utf-8")
    source = run_script(client)
    patches, reference = _edited_and_saved(client, source)
    value = spec(source, scope="original", patches=patches, reference=reference)
    for _ in range(2):  # 再导一次也一样
        body, outputs = output(client, value)
        assert _source_title_kept(body, outputs["svg"])


@pytest.mark.parametrize("scope", ["original", "canvas"])
def test_a_formatter_that_changes_every_draw_keeps_the_archived_outlines(project, scope):
    """回执相同不等于画面相同：计数器刻度每画一遍都变，补画的文字版会与存档对不上，就只交存档。"""
    client, root = project
    (root / "plot.py").write_text(FORMATTER_SCRIPT, encoding="utf-8")
    source = run_script(client)
    patches, reference = _edited_and_saved(client, source)
    value = spec(source, scope=scope, formats=("svg", "pdf"), patches=patches, reference=reference)
    body, outputs = output(client, value)
    assert body["status"] == "done", body
    # 旁存件与存档出自同一次 draw：刻度标签与存档 PDF 是同一串
    import re

    import pymupdf

    export = Path(body["export_dir"])
    with pymupdf.open(export / outputs["pdf"]["name"]) as pdf:
        pdf_ticks = re.findall(r"tick\d+", pdf[0].get_text())
    svg_ticks = re.findall(
        r"tick\d+",
        " ".join(
            "".join(t.itertext())
            for t in ET.fromstring((export / outputs["svg"]["name"]).read_bytes()).iter(
                "{http://www.w3.org/2000/svg}text"
            )
        ),
    )
    assert pdf_ticks and sorted(pdf_ticks) == sorted(svg_ticks), (pdf_ticks, svg_ticks)
    # 没有旁存件：宁可交存档的轮廓版，也不拿再画一遍的刻度
    _drop_kept_text(root)
    body, outputs = output(client, value)
    assert not _source_title_kept(body, outputs["svg"])


def test_an_unreadable_text_variant_falls_back_to_the_archive(project, monkeypatch):
    client, root = project
    source = run_script(client)
    patches, reference = _edited_and_saved(client, source)
    _drop_kept_text(root)
    read, denied = Path.read_bytes, []

    def guarded(path):
        if path.name.endswith(".text.svg"):
            denied.append(path)
            raise PermissionError(13, "in use")
        return read(path)

    monkeypatch.setattr(Path, "read_bytes", guarded)
    value = spec(source, scope="original", patches=patches, reference=reference)
    body, outputs = output(client, value)
    assert denied and not _source_title_kept(body, outputs["svg"])


def test_an_archive_that_already_has_text_is_not_drawn_again(tmp_path, monkeypatch):
    """R 图存档的 SVG 本来就是 `<text>`：不为补文字版再画一遍。"""
    from types import SimpleNamespace

    from tavotto import app as tavotto_app
    from tavotto.rendercore import sources

    drawn = []
    monkeypatch.setattr(
        tavotto_app, "_serialize_figure_with_worker", lambda *a, **k: drawn.append(a)
    )
    archive = {"data": b"<svg><text>Dose</text></svg>"}
    monkeypatch.setattr(sources, "read_frozen", lambda _source: archive["data"])
    saved = SimpleNamespace(svg_representation=lambda: object())
    call = (saved, "plot.pdf", [], 300, tmp_path, {"receiptId": "r"}, None)
    assert tavotto_app._archive_with_live_text(*call) is saved and not drawn
    archive["data"] = b"<svg><path/></svg>"
    assert tavotto_app._archive_with_live_text(*call) is saved and len(drawn) == 1


GRID_SCRIPT = """import numpy as np
import matplotlib.pyplot as plt

def main():
    x = np.linspace(0, 10, 100)
    fig, axs = plt.subplots(2, 2, figsize=(5, 4), layout='constrained')
    for i, a in enumerate(axs.flat):
        a.plot(x, np.sin(x*(i+1)/2)); a.set_title(f'panel {i+1}'); a.set_xlabel('x')
    fig.savefig("F.pdf")
"""


def _title_edit_saved(client, root, source):
    manifest = client.post("/api/engine/render", json={"id": source, "patches": []}).get_json()[
        "manifest"
    ]
    gid = next(
        el["gid"]
        for el in manifest["elements"]
        for prop in el.get("editable", [])
        if prop["prop"] == "text" and prop.get("value") == "panel 1"
    )
    patches = [{"gid": gid, "prop": "fontsize", "value": 14}]
    assert (
        client.post("/api/engine/render", json={"id": source, "patches": patches}).status_code
        == 200
    )
    saved = client.post("/api/layouts/first?target=project", json=document(source, patches))
    return patches, saved.get_json()["figure_snapshots"]["panel"]


def _text_count(body, item):
    assert item["status"] == "done", body
    data = (Path(body["export_dir"]) / item["name"]).read_bytes()
    return len(list(ET.fromstring(data).iter("{http://www.w3.org/2000/svg}text")))


@pytest.mark.parametrize("scope", ["original", "canvas"])
def test_a_constrained_grid_stays_editable_in_the_session_and_after_a_restart(project, scope):
    """2x2 约束布局：同一张活图重画与存档差一处末位舍入（比对判不同），旁存件不靠重画。"""
    client, root = project
    (root / "plot.py").write_text(GRID_SCRIPT, encoding="utf-8")
    source = run_script(client)
    patches, reference = _title_edit_saved(client, root, source)
    value = spec(source, scope=scope, patches=patches, reference=reference)
    body, outputs = output(client, value)
    assert _text_count(body, outputs["svg"]) >= 20
    pool.shutdown_all(figures_dir=str(root), wait=True)
    m.reset_projects()
    m.open_project(str(root))
    body, outputs = output(client, value)
    assert _text_count(body, outputs["svg"]) >= 20
    # 重启后进图、再保存、再导出：新一次执行的重画与存档常差末位舍入，新存档带自己的旁存件
    assert (
        client.post("/api/engine/render", json={"id": source, "patches": patches}).status_code
        == 200
    )
    saved = client.post("/api/layouts/first?target=project", json=document(source, patches))
    reference = saved.get_json()["figure_snapshots"]["panel"]
    value = spec(source, scope=scope, patches=patches, reference=reference)
    body, outputs = output(client, value)
    assert _text_count(body, outputs["svg"]) >= 20


def test_kept_text_is_dropped_with_its_archived_outlines(tmp_path, monkeypatch):
    store = tmp_path / "figure_snapshots"
    (store / "blobs").mkdir(parents=True)
    directory = tmp_path / svgtextstore.DIRNAME

    def archive(data):
        (store / "blobs" / (hashlib.sha256(data).hexdigest() + ".svg")).write_bytes(data)

    def get(outline):
        return svgtextstore.get(lambda: store, outline)

    archive(b"one")
    svgtextstore.put(store, b"one", b"<svg>1</svg>")
    svgtextstore.put(store, b"one", b"<svg>again</svg>")
    assert get(b"one") == b"<svg>again</svg>" and len(list(directory.iterdir())) == 1
    assert get(b"other") is None
    # 内容与文件名里的摘要对不上 = 当没有
    next(directory.iterdir()).write_bytes(b"<svg>tampered</svg>")
    assert get(b"one") is None
    # 全目录超上限就不再写
    archive(b"two")
    monkeypatch.setattr(svgtextstore, "MAX_TOTAL_BYTES", 8)
    svgtextstore.put(store, b"two", b"<svg>2</svg>")
    assert get(b"two") is None
    # 轮廓版从存档回收：旁存件跟着走
    for blob in (store / "blobs").iterdir():
        blob.unlink()
    svgtextstore.prune(store)
    assert not list(directory.iterdir())


def _text_store(tmp_path, *outlines):
    store = tmp_path / "figure_snapshots"
    (store / "blobs").mkdir(parents=True)
    for data in outlines:
        (store / "blobs" / (hashlib.sha256(data).hexdigest() + ".svg")).write_bytes(data)
    return store


@pytest.mark.parametrize("reason", ["disk-full", "over-budget"])
def test_a_failed_rewrite_keeps_the_previous_kept_text(tmp_path, monkeypatch, reason):
    store = _text_store(tmp_path, b"one")
    svgtextstore.put(store, b"one", b"<svg>1</svg>")
    if reason == "disk-full":

        def refuse(*args, **kwargs):
            raise OSError(errno.ENOSPC, "full")

        monkeypatch.setattr(svgtextstore.atomicio, "write_bytes", refuse)
        with pytest.raises(OSError):
            svgtextstore.put(store, b"one", b"<svg>new</svg>")
    else:
        monkeypatch.setattr(svgtextstore, "MAX_TOTAL_BYTES", 4)
        svgtextstore.put(store, b"one", b"<svg>new</svg>")
    assert svgtextstore.get(lambda: store, b"one") == b"<svg>1</svg>"


def test_a_kept_text_path_is_never_longer_than_its_archived_outline(tmp_path):
    """Windows 默认路径上限 260：存档的轮廓版写得下的项目文件夹，旁存件也必须写得下。"""
    store = _text_store(tmp_path, b"one")
    svgtextstore.put(store, b"one", b"<svg>1</svg>")
    (kept,) = (tmp_path / svgtextstore.DIRNAME).iterdir()
    (blob,) = (store / "blobs").iterdir()
    assert len(str(kept)) <= len(str(blob))


def test_two_writers_share_one_budget(tmp_path, monkeypatch):
    """清点与写入在同一把锁里：第二个写入方等第一个写完才清点，总量不会一起超。"""
    import threading

    store = _text_store(tmp_path, b"one", b"two")
    monkeypatch.setattr(svgtextstore, "MAX_TOTAL_BYTES", 20)
    write, inside, release = svgtextstore.atomicio.write_bytes, threading.Event(), threading.Event()

    def slow(path, *args, **kwargs):
        inside.set()
        release.wait(5)
        return write(path, *args, **kwargs)

    monkeypatch.setattr(svgtextstore.atomicio, "write_bytes", slow)
    writers = [
        threading.Thread(target=svgstore.keep_text, args=(store, name, b"<svg>text</svg>"))
        for name in (b"one", b"two")
    ]
    writers[0].start()
    assert inside.wait(5)
    writers[1].start()
    writers[1].join(0.2)
    assert writers[1].is_alive()
    release.set()
    for writer in writers:
        writer.join(10)
    assert len(list((tmp_path / svgtextstore.DIRNAME).glob("*.svg"))) == 1


@pytest.mark.parametrize("code", [errno.ENOSPC, errno.EACCES], ids=["disk-full", "read-only"])
def test_a_text_variant_that_cannot_be_written_leaves_save_and_export_working(
    project, monkeypatch, code
):
    client, root = project
    source = run_script(client)

    def refuse(*args, **kwargs):
        raise OSError(code, os.strerror(code))

    monkeypatch.setattr(svgtextstore.atomicio, "write_bytes", _only_text(refuse))
    patches, reference = _edited_and_saved(client, source)
    pool.shutdown_all(figures_dir=str(root), wait=True)
    value = spec(source, scope="original", patches=patches, reference=reference)
    body, outputs = output(client, value)
    assert not _source_title_kept(body, outputs["svg"])
    assert outputs["svg"]["manifest"]["text_outlined"] is True  # 界面的提示照旧


def _only_text(refuse, write=svgtextstore.atomicio.write_bytes):
    def guarded(path, *args, **kwargs):
        if Path(path).parent.name == svgtextstore.DIRNAME:
            return refuse()
        return write(path, *args, **kwargs)

    return guarded


def test_an_unsafe_kept_text_is_ignored_even_when_its_name_matches(project):
    client, root = project
    source = run_script(client)
    patches, reference = _edited_and_saved(client, source)
    (kept,) = (m._svg_storage_root(root).parent / svgtextstore.DIRNAME).glob("*.svg")
    hostile = (
        b'<svg xmlns="http://www.w3.org/2000/svg"><script>x</script><text>Source title</text></svg>'
    )
    name = kept.name.split(".")[0] + "." + hashlib.sha256(hostile).hexdigest()[:16] + ".svg"
    kept.unlink()
    (kept.parent / name).write_bytes(hostile)
    pool.shutdown_all(figures_dir=str(root), wait=True)
    value = spec(source, scope="original", patches=patches, reference=reference)
    body, outputs = output(client, value)
    assert not _source_title_kept(body, outputs["svg"])


def test_svg_picture_comparison_ignores_only_the_date_and_random_ids():
    from tavotto.engine.artifactinspect import same_worker_svg

    one = (
        b'<svg><dc:date>2026-01-01</dc:date><path id="m0123456789" d="M 0 3"/><path id="pabcdef0123"/>'
        b'<use xlink:href="#m0123456789" x="1"/><g clip-path="url(#pabcdef0123)"/><!-- 0123456789 --></svg>'
    )
    again = one.replace(b"2026-01-01", b"2027-02-02").replace(b"pabcdef0123", b"p9999999999")
    assert same_worker_svg(one, again)
    assert not same_worker_svg(one, again.replace(b'x="1"', b'x="2"'))
    # 正文里长得像编号的数字也算内容；引用指到别的对象也不同
    assert not same_worker_svg(one, one.replace(b"<!-- 0123456789", b"<!-- 0123456780"))
    assert not same_worker_svg(one, one.replace(b'href="#m0123456789"', b'href="#mabcdef0123"'))


def test_a_live_figure_of_another_run_lends_no_text(project, monkeypatch):
    """活 Figure 换过一次执行：文字版对不上存档，原样交存档的轮廓版。"""
    client, root = project
    source = run_script(client)
    patches, reference = _edited_and_saved(client, source)
    _drop_kept_text(root)
    seen = []

    def other_run(*args, expect_receipt_id=None, **kwargs):
        seen.append(expect_receipt_id)
        raise m.FigureIdentityChanged(source)

    monkeypatch.setattr(m, "_serialize_figure_with_worker", other_run)
    value = spec(source, scope="original", patches=patches, reference=reference)
    body, outputs = output(client, value)
    assert seen == [reference["receiptId"]]
    assert not _source_title_kept(body, outputs["svg"])


@pytest.fixture
def show_only_project(monkeypatch, request):
    """只 `plt.show()`、没有任何 savefig 原件的脚本。"""
    show = SCRIPT.replace('fig.savefig("F.pdf")', "plt.show()")
    monkeypatch.setitem(globals(), "SCRIPT", show)
    return request.getfixturevalue("project")


@pytest.mark.parametrize("respawn_via", [None, "preview_png", "pdf_export"])
def test_runtime_panel_archive_exports_without_type3_fonts(show_only_project, respawn_via):
    """没有 savefig 原件的运行图：存档就是导出成品，字体须按导出口径嵌入（Type 42），回收重拉前后一致。"""
    from test_export_pdf_fonttype_cjk_math import pdf_font_types

    client, root = show_only_project
    probe = client.post("/api/registry/probe", json={"script": "plot.py"}).get_json()
    assert probe["descriptors"][0]["capture_source"] == "pyplot", probe
    source = probe["descriptors"][0]["asset_id"]
    if respawn_via is not None:
        pool.shutdown_all(figures_dir=str(root), wait=True)
    if respawn_via == "preview_png":
        preview = client.post(
            "/api/engine/preview_png", json={"id": source, "patches": [], "max_px": 256}
        )
        assert preview.status_code == 200, preview.data
    elif respawn_via == "pdf_export":
        body, _ = output(client, spec(source, scope="original", formats=("pdf",)))
        assert body["status"] == "done", body
    saved = client.put("/api/autosave/d_fonts", json=document(source, []))
    assert saved.status_code == 200, saved.get_json()
    ref = saved.get_json()["figure_snapshots"]["panel"]
    for scope in ("original", "canvas"):
        body, outputs = output(client, spec(source, scope=scope, formats=("pdf",), reference=ref))
        assert outputs["pdf"]["status"] == "done", body
        subtypes = pdf_font_types(Path(body["export_dir"]) / outputs["pdf"]["name"])
        assert subtypes and "Type3" not in subtypes, (scope, subtypes)


def _save_edited(client, root, title="Edited title"):
    """改标题并保存排版，再做「重启软件」的等价动作：清掉活 worker、重开项目。"""
    source = run_script(client)
    patches = [{"gid": "axes_0.title", "prop": "text", "value": title}]
    saved = client.post("/api/layouts/eps?target=project", json=document(source, patches))
    assert saved.status_code == 200, saved.get_json()
    reference = saved.get_json()["figure_snapshots"]["panel"]
    pool.shutdown_all(figures_dir=str(root), wait=True)
    m.reset_projects()
    m.open_project(str(root))
    return source, patches, reference


def _eps_text(body, item):
    assert item["status"] == "done", body
    return (Path(body["export_dir"]) / item["name"]).read_bytes()


def _one_shot_spy(monkeypatch):
    started = []
    real = pool.one_shot

    def spy(*args, **kwargs):
        worker = real(*args, **kwargs)
        started.append(worker)
        return worker

    monkeypatch.setattr(pool, "one_shot", spy)
    return started


@pytest.mark.parametrize("annotated", [False, True])
@pytest.mark.parametrize("formats", [("eps",), ("pdf", "svg", "eps")])
def test_reopened_saved_figure_exports_eps_with_its_edits(
    project, monkeypatch, roomy, annotated, formats
):
    """重启后不进图直接导 EPS：一次性 worker 重放、核对、导出；存档的修改在里面，会话池与执行账本不动。"""
    client, root = project
    source, patches, reference = _save_edited(client, root)
    value = spec(source, scope="original", formats=formats, patches=patches, reference=reference)
    if annotated:
        value["original"].update(
            w_mm=76.2,
            h_mm=50.8,
            objects=[
                {
                    "type": "text",
                    "id": "note",
                    "text": "note",
                    "x_mm": 2,
                    "y_mm": 2,
                    "w_mm": 20,
                    "h_mm": 8,
                    "font_size_pt": 8,
                    "color": "#000000",
                }
            ],
        )
    started = _one_shot_spy(monkeypatch)
    monkeypatch.setattr(pool, "get", lambda *a, **k: pytest.fail("EPS opened a pooled session"))
    body, outputs = output(client, value)
    assert body["status"] == "done", body
    eps = _eps_text(body, outputs["eps"])
    assert eps.startswith(b"%!PS-Adobe")
    assert len(started) == 1
    # 同一次打开里再导一次照样成（没有留下半截状态），接着用留下的那一个
    body, outputs = output(client, value)
    assert body["status"] == "done", body
    assert len(started) == 1
    pool.close_parked()
    assert not Path(started[0].base).exists()


def test_replayed_eps_contains_the_title_edit(project, monkeypatch):
    client, root = project
    source, patches, reference = _save_edited(client, root, title="Tavotto EPS title")
    body, outputs = output(
        client,
        spec(source, scope="original", formats=("eps",), patches=patches, reference=reference),
    )
    replayed = _eps_text(body, outputs["eps"])
    # matplotlib 的 ps 后端把每段文字的原文写在注释 / 字形调用前：以「进图后导出」那一份为准逐行比
    run_script(client)
    live, live_outputs = output(
        client, spec(source, scope="original", formats=("eps",), patches=patches)
    )
    hot = _eps_text(live, live_outputs["eps"])

    def body_lines(data):
        return [line for line in data.splitlines() if not line.startswith(b"%%")]

    assert body_lines(replayed) == body_lines(hot)


@pytest.mark.parametrize("change", ["script", "data"])
def test_reopened_eps_is_refused_when_the_replay_differs_from_the_saved_figure(project, change):
    client, root = project
    (root / "values.txt").write_text("0 1 0", encoding="utf-8")
    script = SCRIPT.replace(
        "ax.plot([0, 1, 2], [0, 1, 0])",
        'ax.plot([0, 1, 2], [float(v) for v in open("values.txt").read().split()])',
    )
    (root / "plot.py").write_text(script, encoding="utf-8")
    source, patches, reference = _save_edited(client, root)
    if change == "data":
        (root / "values.txt").write_text("1 0 1", encoding="utf-8")
    else:
        (root / "plot.py").write_text(
            script.replace("figsize=(3, 2))\n", "figsize=(3, 2))\n    ax.grid(True)\n"),
            encoding="utf-8",
        )
    body, outputs = output(
        client,
        spec(
            source,
            scope="original",
            formats=("pdf", "png", "eps"),
            patches=patches,
            reference=reference,
        ),
    )
    assert body["status"] == "partial", body
    assert outputs["pdf"]["status"] == outputs["png"]["status"] == "done", body
    assert outputs["eps"]["error"]["code"] == "eps_source_unverified"


@pytest.mark.parametrize("restart", [True, False])
def test_more_figures_than_the_live_limit_all_export_eps(project, monkeypatch, restart):
    """常驻上限 2、5 张图：重启后或同一次打开里被挤掉的，都逐张起逐张导，一张不少。"""
    client, root = project
    monkeypatch.setenv("TAVOTTO_MAX_ALIVE", "2")
    names = [f"p{i}" for i in range(5)]
    for i, name in enumerate(names):
        (root / f"{name}.py").write_text(
            SCRIPT.replace('savefig("F.pdf")', f'savefig("{name}.pdf")').replace(
                "[0, 1, 0]", f"[0, {i + 1}, 0]"
            ),
            encoding="utf-8",
        )
    (root / "tavotto_registry.json").write_text(
        json.dumps(
            {
                "version": 1,
                "scripts": {
                    f"{name}.py": {"entry": "main", "cost": "light", "notes": "", "stems": [name]}
                    for name in names
                },
            }
        ),
        encoding="utf-8",
    )
    m.reset_projects()
    m.open_project(str(root))
    references = {}
    for name in names:
        response = client.post("/api/registry/probe", json={"script": f"{name}.py"})
        assert response.status_code == 200, response.get_json()
        source = figcapture.runtime_asset_id(f"{name}.py", name)
        saved = client.post(f"/api/layouts/{name}?target=project", json=document(source, []))
        assert saved.status_code == 200, saved.get_json()
        references[source] = saved.get_json()["figure_snapshots"]["panel"]
    if restart:
        pool.shutdown_all(figures_dir=str(root), wait=True)
        m.reset_projects()
        m.open_project(str(root))
    for source, reference in references.items():
        body, outputs = output(
            client,
            spec(source, scope="original", formats=("pdf", "eps"), reference=reference),
        )
        assert body["status"] == "done", body


def test_eps_replay_never_runs_a_native_figure(project, monkeypatch):
    """native 图是用户自己终端里的进程（ADR 0021）：没有活会话就不出 EPS，绝不替用户执行脚本。"""
    client, root = project
    source, patches, reference = _save_edited(client, root)
    monkeypatch.setattr(m.engine_enginesession, "profile_of", lambda *a, **k: "native")
    monkeypatch.setattr(pool, "one_shot", lambda *a, **k: pytest.fail("ran without permission"))
    monkeypatch.setattr(pool, "get", lambda *a, **k: pytest.fail("ran without permission"))
    body, outputs = output(
        client,
        spec(
            source,
            scope="original",
            formats=("pdf", "eps"),
            patches=patches,
            reference=reference,
        ),
    )
    assert outputs["pdf"]["status"] == "done", body
    assert outputs["eps"]["status"] == "failed", body


def test_cancelling_an_export_kills_the_eps_replay(project, monkeypatch):
    client, root = project
    source, patches, reference = _save_edited(client, root)
    (root / "plot.py").write_text(
        SCRIPT.replace("def main():\n", "def main():\n    import time\n\n    time.sleep(60)\n"),
        encoding="utf-8",
    )
    job = SimpleNamespace(cancelled=False, warnings=[])

    def check_cancelled():
        if job.cancelled:
            raise exportjob.Cancelled()

    job.check_cancelled = check_cancelled
    real, built = pool.one_shot, []

    def one_shot(*args, **kwargs):
        worker = real(*args, **kwargs)
        build = worker.ensure_built

        def cancel_during_build():
            job.cancelled = True
            built.append(build())  # 没被杀掉的话脚本跑完，这里会记下一条
            return built[-1]

        worker.ensure_built = cancel_during_build
        return worker

    monkeypatch.setattr(pool, "one_shot", one_shot)
    src = SimpleNamespace(figure_id=source, overrides=patches, figure_snapshot=reference)
    with m.app.test_request_context(), pytest.raises(exportjob.Cancelled):
        m._replay_original_eps(
            job,
            src,
            300,
            root.parent,
            artifact_source=None,
            disk_figure=None,
            svg_witness=None,
        )
    assert built == []


FORMAT_DEPENDENT_SCRIPT = """import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter

def main():
    fig, ax = plt.subplots(figsize=(3, 2))
    ax.plot([0, 1, 2], [0, 1, 0])
    ax.set_title("Source title")

    def label(value, position):
        if type(fig.canvas).__name__ == "FigureCanvasPS":
            return "OTHER"
        return f"{value:g}"

    ax.xaxis.set_major_formatter(FuncFormatter(label))
    fig.savefig("F.pdf")
"""


@pytest.mark.parametrize("witness", ["snapshot", "disk"])
def test_reopened_eps_is_refused_for_a_formatter_that_may_draw_differently(project, witness):
    """核对那次绘制通过，不代表写进 EPS 的那次一样：用户的刻度回调一律不重放出 EPS。"""
    client, root = project
    (root / "plot.py").write_text(FORMAT_DEPENDENT_SCRIPT, encoding="utf-8")
    source, patches, reference = _save_edited(client, root)
    _run_script_on_disk(root)
    value = (
        spec(source, scope="original", formats=("pdf", "eps"), patches=patches, reference=reference)
        if witness == "snapshot"
        else spec("F.pdf", scope="original", formats=("pdf", "eps"))
    )
    body, outputs = output(client, value)
    assert outputs["pdf"]["status"] == "done", body
    assert outputs["eps"]["status"] == "failed", body
    assert outputs["eps"]["error"]["code"] == "eps_source_unverified", body


STOCK_TICKS_SCRIPT = """import datetime

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.ticker import MaxNLocator, PercentFormatter

def main():
    fig, axes = plt.subplots(2, 3, figsize=(8, 5))
    days = [datetime.date(2024, 1, 1) + datetime.timedelta(days=30 * i) for i in range(6)]
    axes[0, 0].plot(days, range(6))
    axes[0, 1].bar(["a", "b", "c"], [1, 2, 3])
    axes[0, 2].loglog([1, 10, 100], [1, 100, 10000])
    axes[1, 0].plot([0, 1], [0, 1])
    axes[1, 0].yaxis.set_major_formatter(PercentFormatter(1.0))
    axes[1, 0].xaxis.set_major_formatter("{x:.1f}")
    axes[1, 0].xaxis.set_major_locator(MaxNLocator(3))
    axes[1, 1].plot([0, 1, 2], [0, 1, 0])
    axes[1, 1].set_xticks([0, 1, 2], ["x", "y", "z"])
    axes[1, 1].twinx().plot([0, 1, 2], [3, 2, 1])
    image = axes[1, 2].pcolormesh(
        np.arange(16).reshape(4, 4), cmap=plt.get_cmap("viridis", 8)
    )
    fig.colorbar(image, ax=axes[1, 2])
    axes[1, 2].set_title("Source title")
    fig.savefig("F.pdf")
"""


@pytest.mark.parametrize("witness", ["snapshot", "disk"])
def test_reopened_eps_still_exports_with_matplotlibs_own_ticks(project, witness):
    client, root = project
    (root / "plot.py").write_text(STOCK_TICKS_SCRIPT, encoding="utf-8")
    source = run_script(client)
    _run_script_on_disk(root)
    value = spec("F.pdf", scope="original", formats=("eps",))
    if witness == "snapshot":
        saved = client.post("/api/layouts/stock?target=project", json=document(source, []))
        assert saved.status_code == 200, saved.get_json()
        value = spec(
            source,
            scope="original",
            formats=("eps",),
            reference=saved.get_json()["figure_snapshots"]["panel"],
        )
    pool.shutdown_all(figures_dir=str(root), wait=True)
    m.reset_projects()
    m.open_project(str(root))
    body, outputs = output(client, value)
    assert body["status"] == "done", body
    assert _eps_text(body, outputs["eps"]).startswith(b"%!PS-Adobe")


def _mark_descriptor_native(root, source):
    """把物化描述符改记成 native（`tavotto run` 在用户自己终端里画出的那一档）。"""
    path = runtimeasset.cache_dir(root, source) / "metadata.json"
    meta = json.loads(path.read_text(encoding="utf-8"))
    meta["descriptor"]["execution_profile"] = "native"
    path.write_text(json.dumps(meta), encoding="utf-8")
    assert m.engine_enginesession.profile_of(str(root), source) == "native"


@pytest.mark.parametrize("language", ["native", "r"])
def test_eps_replay_from_a_disk_original_never_runs_native_or_r(project, monkeypatch, language):
    """磁盘原件那条分支同一道资格检查：native 图与 R 脚本不替用户执行，也不拿 Python worker 去跑 `.r`。"""
    client, root = project
    source = run_script(client)
    _run_script_on_disk(root)
    pool.shutdown_all(figures_dir=str(root), wait=True)
    if language == "native":
        _mark_descriptor_native(root, source)
    else:
        (root / "plot.r").write_text('pdf("F.pdf")\nplot(1)\ndev.off()\n', encoding="utf-8")
        registry = json.loads((root / "tavotto_registry.json").read_text(encoding="utf-8"))
        registry["scripts"] = {"plot.r": registry["scripts"]["plot.py"]}
        (root / "tavotto_registry.json").write_text(json.dumps(registry), encoding="utf-8")
    m.reset_projects()
    m.open_project(str(root))
    started = []

    def record(script, *args, **kwargs):
        started.append(script)
        raise AssertionError("ran without permission")

    monkeypatch.setattr(pool, "one_shot", record)
    monkeypatch.setattr(pool, "get", record)
    body, outputs = output(client, spec("F.pdf", scope="original", formats=("pdf", "eps")))
    assert outputs["pdf"]["status"] == "done", body
    assert outputs["eps"]["status"] == "failed", body
    assert started == []


def test_cancelling_keeps_killing_the_eps_replay_until_it_is_gone(project, monkeypatch):
    """一次强杀未必收得掉（workerd 正在重开会话时只杀得到旧的）：直到重放结束前持续补杀。"""
    client, root = project
    source, patches, reference = _save_edited(client, root)
    kills = []
    gone = threading.Event()

    def ensure_built():
        assert gone.wait(10), "only one kill attempt was made"
        raise pool.WorkerError("killed", code="session_dead")

    def force_kill():
        kills.append(1)
        if len(kills) >= 2:
            gone.set()
        return True

    worker = SimpleNamespace(ensure_built=ensure_built, force_kill=force_kill)
    monkeypatch.setattr(pool, "one_shot", lambda *a, **k: worker)
    monkeypatch.setattr(pool, "discard", lambda w: None)
    job = SimpleNamespace(cancelled=True, warnings=[])
    job.check_cancelled = lambda: None
    with m.app.test_request_context(), pytest.raises(pool.WorkerError):
        with m._replay_session(job, source):
            pytest.fail("the replay should not have been built")


def _disk_original_after_restart(client, root, script):
    (root / "plot.py").write_text(script, encoding="utf-8")
    run_script(client)
    _run_script_on_disk(root)
    pool.shutdown_all(figures_dir=str(root), wait=True)
    m.reset_projects()
    m.open_project(str(root))
    return spec("F.pdf", scope="original", formats=("pdf", "eps"))


CUSTOM_ARTIST_SCRIPT = """import matplotlib.pyplot as plt
from matplotlib.artist import Artist
from matplotlib.lines import Line2D


class Mark(Artist):
    def draw(self, renderer):
        if type(self.figure.canvas).__name__ == "FigureCanvasPS":
            line = Line2D([0, 1], [0, 1], transform=self.figure.transFigure)
            line.draw(renderer)


def main():
    fig, ax = plt.subplots(figsize=(3, 2))
    ax.plot([0, 1, 2], [0, 1, 0])
    fig.add_artist(Mark())
    fig.savefig("F.pdf")
"""

DRAW_EVENT_SCRIPT = SCRIPT.replace(
    '    fig.savefig("F.pdf")',
    '    fig.canvas.mpl_connect("draw_event", lambda event: None)\n    fig.savefig("F.pdf")',
)


@pytest.mark.parametrize(
    "script", [CUSTOM_ARTIST_SCRIPT, DRAW_EVENT_SCRIPT], ids=["artist", "event"]
)
def test_disk_original_eps_is_not_replayed_past_the_single_draw_blockers(project, script):
    """单次绘制那道就挡下的图（打开图后照样能导）：不重放，仍报要先打开。"""
    client, root = project
    body, outputs = output(client, _disk_original_after_restart(client, root, script))
    assert outputs["pdf"]["status"] == "done", body
    assert outputs["eps"]["status"] == "failed", body
    assert outputs["eps"]["error"]["code"] == "eps_needs_live_figure", body


@pytest.mark.parametrize("reply", ["no_svg_fields", "svg_error", "unnamed_pairing"])
def test_disk_original_eps_needs_a_confirmed_pairing(project, monkeypatch, reply):
    """没查成不等于查过没问题：回应里没有明确确认配对（旧 worker、SVG 那一路失败）就不写 EPS。"""
    client, root = project
    value = _disk_original_after_restart(client, root, SCRIPT)
    real = pool.one_shot

    def one_shot(*args, **kwargs):
        worker = real(*args, **kwargs)
        export = worker.export

        def answer(*a, **k):
            resp = dict(export(*a, **k))
            if k.get("svg_path") is None:
                return resp
            if reply == "unnamed_pairing":
                del resp["svg_pairing"]
                return resp
            for key in ("svg", "svg_pairing", "svg_error", "svg_strict_blocker"):
                resp.pop(key, None)
            if reply == "svg_error":
                resp["svg_error"] = {"message": "single-draw SVG failed: boom"}
            return resp

        worker.export = answer
        return worker

    monkeypatch.setattr(pool, "one_shot", one_shot)
    body, outputs = output(client, value)
    assert outputs["pdf"]["status"] == "done", body
    assert outputs["eps"]["status"] == "failed", body
    assert outputs["eps"]["error"]["code"] == "eps_needs_live_figure", body


@pytest.mark.parametrize("scope", ["original", "canvas"])
def test_evicted_edited_figure_keeps_pdf_png_and_gets_svg_again(project, scope):
    """带编辑的图没有活会话、也没有归档时（超过常驻上限被淘汰），勾 SVG 不许连累 PDF / PNG。

    PDF / PNG 照「不要 SVG」的路惰性重建，SVG 向同一个刚建好的会话取配对。
    """
    client, root = project
    source = run_script(client)
    pool.shutdown_all(figures_dir=str(root), wait=True)
    patches = [{"gid": "figure", "prop": "text_box_centering", "value": "glyph"}]
    value = spec(source, scope=scope, formats=("pdf", "png", "svg"), patches=patches)
    for _ in range(2):
        body, outputs = output(client, value)
        assert body["status"] == "done", body
        assert {o["status"] for o in outputs.values()} == {"done"}, body
        assert_svg(body, outputs["svg"], scope=scope, text=True)
        pool.shutdown_all(figures_dir=str(root), wait=True)


@pytest.mark.parametrize("scope", ["original", "canvas"])
def test_svg_pair_from_another_execution_only_fails_svg(project, monkeypatch, scope):
    """取配对之前这个会话又跑过一次（回执对不上）：只让 SVG 那一项失败。"""
    client, root = project
    source = run_script(client)
    pool.shutdown_all(figures_dir=str(root), wait=True)
    real = m._serialize_figure_with_worker

    def rerun_before_pairing(*args, **kwargs):
        if kwargs.get("session") is not None:
            worker = kwargs["session"][0]
            worker.last_build_execution_id = worker.last_build_execution_id[::-1]
        return real(*args, **kwargs)

    monkeypatch.setattr(m, "_serialize_figure_with_worker", rerun_before_pairing)
    patches = [{"gid": "axes_0.lines_0", "prop": "color", "value": "red"}]
    body, outputs = output(
        client, spec(source, scope=scope, formats=("pdf", "png", "svg"), patches=patches)
    )
    assert body["status"] == "partial", body
    assert outputs["pdf"]["status"] == outputs["png"]["status"] == "done", body
    assert outputs["svg"]["error"]["code"] == "svg_snapshot_missing", body


@pytest.mark.parametrize("formats", [("pdf", "png"), ("pdf", "png", "svg")])
def test_evicted_sibling_export_and_saved_version_of_the_same_script(project, formats):
    """同一脚本两张图：B 没有归档、会话已淘汰，A 改过并保存。一起导出时先 B 后 A。

    勾了 SVG：B 走一次性重放，A 的保存版本仍然有效。只勾 PDF+PNG：B 在池里重建、登记新执行，A 的保存
    版本随之失效——这是原有行为，这里钉住现状。
    """
    client, root = project
    (root / "plot.py").write_text(
        SCRIPT + "    fig2, ax2 = plt.subplots(figsize=(3, 2))\n    ax2.plot([1, 0])\n"
        '    fig2.savefig("G.pdf")\n',
        encoding="utf-8",
    )
    registry = root / "tavotto_registry.json"
    registry.write_text(
        registry.read_text(encoding="utf-8").replace('["F"]', '["F", "G"]'), encoding="utf-8"
    )
    saved_figure = run_script(client)
    other = figcapture.runtime_asset_id("plot.py", "G")
    patches = [{"gid": "axes_0.lines_0", "prop": "color", "value": "red"}]
    saved = client.post("/api/layouts/x?target=project", json=document(saved_figure, patches))
    assert saved.status_code == 200, saved.get_json()
    reference = saved.get_json()["figure_snapshots"]["panel"]
    pool.shutdown_all(figures_dir=str(root), wait=True)
    glyph = [{"gid": "figure", "prop": "text_box_centering", "value": "glyph"}]
    body, _ = output(client, spec(other, scope="original", formats=formats, patches=glyph))
    assert body["status"] == "done", body
    response = client.post(
        "/api/export",
        json=spec(
            saved_figure,
            scope="original",
            formats=formats,
            patches=patches,
            reference=reference,
        ),
    )
    body = response.get_json()
    if "svg" in formats:
        assert response.status_code == 200 and body["status"] == "done", body
    else:
        assert body["code"] == "svg_snapshot_missing", body


@pytest.mark.parametrize("scope", ["original", "canvas"])
def test_svg_never_starts_a_native_figure(project, monkeypatch, scope):
    client, root = project
    source = run_script(client)
    pool.shutdown_all(figures_dir=str(root), wait=True)
    monkeypatch.setattr(
        m.engine_enginesession,
        "profile_of",
        lambda *a, **k: m.engine_enginesession.PROFILE_NATIVE,
    )
    monkeypatch.setattr(pool, "get", lambda *a, **k: pytest.fail("native figure was run"))
    monkeypatch.setattr(pool, "one_shot", lambda *a, **k: pytest.fail("native figure was run"))
    patches = [{"gid": "axes_0.lines_0", "prop": "color", "value": "red"}]
    results = []
    for formats in (("pdf", "png"), ("pdf", "png", "svg")):
        body = client.post(
            "/api/export", json=spec(source, scope=scope, formats=formats, patches=patches)
        ).get_json()
        results.append((body["status"], body.get("code")))
    assert results[0] == results[1] and results[0][0] == "failed", results


def test_canvas_svg_gap_names_the_figure_that_really_has_it(project, monkeypatch):
    """同页两张图：A 只是没有现成会话、取不到配对，B 是脚本里的自定义代码。SVG 那一项说 B 的原因。"""
    client, root = project
    (root / "custom.py").write_text(
        CUSTOM_CANVAS_SCRIPT.replace("F.pdf", "H.pdf"), encoding="utf-8"
    )
    registry = root / "tavotto_registry.json"
    value = json.loads(registry.read_text(encoding="utf-8"))
    value["scripts"]["custom.py"] = {**value["scripts"]["plot.py"], "stems": ["H"]}
    registry.write_text(json.dumps(value), encoding="utf-8")
    evicted = run_script(client)
    pool.shutdown_all(figures_dir=str(root), wait=True)
    probed = client.post("/api/registry/probe", json={"script": "custom.py"})
    assert probed.status_code == 200, probed.get_json()
    custom = figcapture.runtime_asset_id("custom.py", "H")
    monkeypatch.setattr(m, "_replay_may_run", lambda *a: False)
    request = spec(
        evicted,
        scope="canvas",
        formats=("pdf", "svg"),
        patches=[{"gid": "axes_0.lines_0", "prop": "color", "value": "red"}],
    )
    first = request["canvas"]["objects"][0]
    request["canvas"]["objects"].insert(0, {**first, "id": custom, "x_mm": 40, "overrides": []})
    body, outputs = output(client, request)
    assert outputs["pdf"]["status"] == "done", body
    error = outputs["svg"]["error"]
    assert error["code"] == "svg_figure_unavailable", error
    assert error["params"]["figure"] == custom, error


def test_svg_replay_is_only_for_safe_python(project):
    client, root = project
    source = run_script(client)
    assert m._replay_may_run(str(root), "plot.py", [source])
    assert not m._replay_may_run(str(root), "plot.r", [source])


def test_evicted_edited_figure_svg_alone_still_does_not_run_the_script(project, monkeypatch):
    client, root = project
    source = run_script(client)
    pool.shutdown_all(figures_dir=str(root), wait=True)
    monkeypatch.setattr(pool, "get", lambda *a, **k: pytest.fail("SVG alone reran script"))
    patches = [{"gid": "axes_0.lines_0", "prop": "color", "value": "red"}]
    response = client.post(
        "/api/export", json=spec(source, scope="original", formats=("svg",), patches=patches)
    )
    assert response.get_json()["code"] == "svg_snapshot_missing", response.get_json()


def test_svg_never_starts_an_r_native_figure_again(project, monkeypatch):
    """R 的图来自用户的脚本进程（native）。进程结束后勾不勾 SVG，都不许再启动脚本，结果也一样。"""
    from tavotto import security
    from tavotto.engine import nativesession
    from test_native_ggplot_capture import _rscript_with_capture_packages

    rscript = _rscript_with_capture_packages()
    client, root = project
    (root / "Fig.R").write_text(
        'cat("run\\n", file = "runs.log", append = TRUE)\n'
        "p <- ggplot2::ggplot(data.frame(x = 1:3, y = c(1, 3, 2)), ggplot2::aes(x, y)) +\n"
        '  ggplot2::geom_point() + ggplot2::labs(title = "Signal")\n',
        encoding="utf-8",
    )
    auth = security.SessionState("native-r-svg-test")
    monkeypatch.setitem(m.app.config, "TAVOTTO_DESKTOP_MODE", True)
    monkeypatch.setitem(m.app.config, security.STATE_KEY, auth)
    client = m.app.test_client()
    client.set_cookie(security.COOKIE_NAME, auth.redeem("native-r-svg-test"))
    session = None
    nativesession.REGISTRY.reopen()
    try:
        launched = client.post(
            "/api/native/ggplot2",
            json={"script": "Fig.R", "object": "p", "frame_pt": [288, 216], "rscript": rscript},
        )
        assert launched.status_code == 202, launched.get_json()
        sid = launched.get_json()["session"]["session_id"]
        session = nativesession.REGISTRY.get(sid)
        assert session.wait_for_state({nativesession.BARRIER}, timeout=120)
        built = client.post(f"/api/native/sessions/{sid}/build")
        assert built.status_code == 200, built.get_json()
        (descriptor,) = built.get_json()["descriptors"]
        figure = descriptor["asset_id"]
        rendered = client.post("/api/engine/render", json={"id": figure, "patches": []})
        assert rendered.status_code == 200, rendered.get_json()
        title = next(
            e for e in rendered.get_json()["manifest"]["elements"] if e["gid"] == "plot.title"
        )
        patches = [
            {
                "gid": "plot.title",
                "identity": title["identity"],
                "prop": "color",
                "value": "#ff0000",
            }
        ]
        continued = client.post(f"/api/native/sessions/{sid}/continue")
        assert continued.status_code == 200, continued.get_json()
        assert session.wait_for_state(nativesession.TERMINAL_STATES, timeout=60)
        runs = (root / "runs.log").read_text(encoding="utf-8")
        assert runs == "run\n"
        for scope in ("original", "canvas"):
            results = []
            for formats in (("pdf",), ("pdf", "svg")):
                body = client.post(
                    "/api/export",
                    json=spec(figure, scope=scope, formats=formats, patches=patches),
                ).get_json()
                results.append((body["status"], body.get("code")))
                assert (root / "runs.log").read_text(encoding="utf-8") == runs, (
                    scope,
                    formats,
                    body,
                )
            assert results[0] == results[1], results
    finally:
        nativesession.REGISTRY.shutdown_all()
        nativesession.REGISTRY.reopen()


MULTI_STEM_SCRIPT = """import json
import matplotlib.pyplot as plt

def main():
    offset = json.load(open("data.json"))["offset"]
    for stem in ("F", "G"):
        fig, ax = plt.subplots(figsize=(3, 2))
        ax.plot([0, 1], [offset, offset + 1])
        ax.set_title("Source title " + stem)
        fig.savefig(stem + ".pdf")
"""


def _two_stem_project(client, root):
    (root / "data.json").write_text('{"offset": 0}', encoding="utf-8")
    (root / "plot.py").write_text(MULTI_STEM_SCRIPT, encoding="utf-8")
    registry = root / "tavotto_registry.json"
    value = json.loads(registry.read_text(encoding="utf-8"))
    value["scripts"]["plot.py"]["stems"] = ["F", "G"]
    registry.write_text(json.dumps(value), encoding="utf-8")
    source = run_script(client)
    pool.shutdown_all(figures_dir=str(root), wait=True)
    return source, figcapture.runtime_asset_id("plot.py", "G")


def test_one_script_runs_once_for_all_its_evicted_figures_in_a_job(project, monkeypatch):
    """同一作业里两张被淘汰的图出自同一脚本：只跑一遍；前一张的修改不漏到后一张；作业结束就关掉。"""
    client, root = project
    first, second = _two_stem_project(client, root)
    started = _one_shot_spy(monkeypatch)
    edit = [{"gid": "axes_0.title", "prop": "text", "value": "Only on F"}]
    request = spec(first, formats=("pdf", "svg"), patches=edit)
    panel = request["canvas"]["objects"][0]
    request["canvas"]["objects"].append(
        {
            **panel,
            "id": second,
            "y_mm": 60,
            "h_mm": 25,
            "w_mm": 38,
            "overrides": [{"gid": "axes_0.lines_0", "prop": "color", "value": "red"}],
        }
    )
    body, outputs = output(client, request)
    assert {o["status"] for o in outputs.values()} == {"done"}, body
    svg = assert_svg(body, outputs["svg"], scope="canvas", text=True)
    text = "".join(ET.fromstring(svg).itertext())
    assert text.count("Only on F") == 1 and "Source title G" in text, text
    assert "Source title F" not in text
    assert len(started) == 1
    assert not m._REPLAY_LOCK.locked()
    pool.close_parked()
    assert not started[0].alive()


def _job(cancelled=False):
    job = SimpleNamespace(cancelled=cancelled)
    job.check_cancelled = lambda: None
    return job


def _take(source, job=None):
    with m._replay_session(job or _job(), source) as session:
        return session[0]


@pytest.mark.parametrize("changed", ["plot.py", "data.json"])
def test_replay_worker_is_not_reused_after_a_dependency_changes(project, changed):
    client, root = project
    first, second = _two_stem_project(client, root)
    with m._replay_scope():
        worker = _take(first)
        assert _take(second) is worker
        path = root / changed
        text = path.read_text(encoding="utf-8")
        path.write_text(
            text.replace('"offset": 0', '"offset": 5')
            if changed == "data.json"
            else text + "\n# new\n",
            encoding="utf-8",
        )
        fresh = _take(first)
        assert fresh is not worker
        assert not worker.alive() and fresh.alive()
    pool.close_parked()
    assert not fresh.alive() and not m._REPLAY_LOCK.locked()


def test_replay_worker_of_another_script_replaces_the_current_one(project):
    client, root = project
    first, _ = _two_stem_project(client, root)
    (root / "other.py").write_text(SCRIPT.replace("F.pdf", "H.pdf"), encoding="utf-8")
    registry = root / "tavotto_registry.json"
    value = json.loads(registry.read_text(encoding="utf-8"))
    value["scripts"]["other.py"] = {**value["scripts"]["plot.py"], "stems": ["H"]}
    registry.write_text(json.dumps(value), encoding="utf-8")
    assert client.post("/api/registry/probe", json={"script": "other.py"}).status_code == 200
    pool.shutdown_all(figures_dir=str(root), wait=True)
    with m._replay_scope():
        worker = _take(first)
        other = _take(figcapture.runtime_asset_id("other.py", "H"))
        assert other is not worker and not worker.alive() and other.alive()
    pool.close_parked()
    assert not other.alive() and not m._REPLAY_LOCK.locked()


def test_a_script_that_fails_is_not_run_again_for_the_next_figure(project, monkeypatch):
    client, root = project
    first, second = _two_stem_project(client, root)
    (root / "plot.py").write_text("def main():\n    raise RuntimeError('boom')\n", encoding="utf-8")
    started = _one_shot_spy(monkeypatch)
    with m._replay_scope():
        for source in (first, second):
            with pytest.raises(pool.WorkerError):
                _take(source)
    assert len(started) == 1 and not m._REPLAY_LOCK.locked()


@pytest.fixture
def roomy(monkeypatch):
    """闲置保留要看可用内存与平台；跨作业的用例不让跑测试的机器替它决定。"""
    monkeypatch.setattr(pool, "_linger_memory_tight", lambda: False)
    monkeypatch.setattr(pool, "LINGER_OS", "posix")


def test_separate_jobs_for_figures_of_one_script_run_it_once(project, monkeypatch, roomy):
    """界面「单独导出」一张图一个作业：同一脚本的下一张接着用上一个作业留下的会话。"""
    client, root = project
    first, second = _two_stem_project(client, root)
    started = _one_shot_spy(monkeypatch)
    for source, title in ((first, "Only on F"), (second, "Only on G")):
        value = spec(
            source,
            scope="original",
            formats=("pdf", "svg"),
            patches=[{"gid": "axes_0.title", "prop": "text", "value": title}],
        )
        body, outputs = output(client, value)
        assert body["status"] == "done", body
        path = Path(body["export_dir"]) / outputs["svg"]["name"]
        text = "".join(ET.fromstring(path.read_bytes()).itertext())
        assert title in text and ("Only on F" in text) is (source == first), text
        assert not m._REPLAY_LOCK.locked()
    assert len(started) == 1 and started[0].alive()


@pytest.mark.parametrize("changed", ["plot.py", "data.json"])
def test_a_parked_replay_worker_is_dropped_when_a_dependency_changes(project, roomy, changed):
    client, root = project
    first, _ = _two_stem_project(client, root)
    worker = _take(first)
    assert worker.alive()
    path = root / changed
    text = path.read_text(encoding="utf-8")
    path.write_text(
        text.replace('"offset": 0', '"offset": 5')
        if changed == "data.json"
        else text + "\n# new\n",
        encoding="utf-8",
    )
    # 新会话在用着的时候核；用完留不留由「拿不准就关」决定（内存、期间有人要求关……），不是这条要保证的
    with m._replay_session(_job(), first) as session:
        fresh = session[0]
        assert fresh is not worker and not worker.alive() and fresh.alive()


@pytest.mark.parametrize(
    "close",
    [
        lambda root: pool.shutdown_all(figures_dir=str(root)),
        lambda root: pool.shutdown_all(),
        lambda root: pool.invalidate_project(root),
        lambda root: m.reset_projects(),
    ],
    ids=["project", "exit", "invalidate", "reset"],
)
def test_a_parked_replay_worker_is_closed_with_its_project(project, roomy, close):
    client, root = project
    first, _ = _two_stem_project(client, root)
    worker = _take(first)
    assert worker.alive()
    close(root)
    assert not worker.alive()


def test_a_job_holding_the_worker_does_not_park_it_after_a_close(project, roomy):
    client, root = project
    first, _ = _two_stem_project(client, root)
    with m._replay_scope():
        worker = _take(first)
        pool.close_parked()
        assert worker.alive()
    assert not worker.alive()


def test_an_idle_replay_worker_expires(project, roomy, monkeypatch):
    client, root = project
    first, _ = _two_stem_project(client, root)
    monkeypatch.setattr(pool, "ONESHOT_LINGER", 0.0)
    monkeypatch.setattr(pool, "ONESHOT_LINGER_POLL", 0.05)
    gone = threading.Event()
    real = pool.discard

    def discard(worker):
        real(worker)
        gone.set()

    monkeypatch.setattr(pool, "discard", discard)
    worker = _take(first)
    assert gone.wait(120) and not worker.alive()


def test_no_replay_worker_is_kept_when_memory_is_tight(project, monkeypatch):
    client, root = project
    first, _ = _two_stem_project(client, root)
    monkeypatch.setattr(pool, "_linger_memory_tight", lambda: True)
    assert not _take(first).alive()


def test_cancelling_a_job_does_not_touch_the_next_jobs_worker(project, roomy):
    client, root = project
    first, second = _two_stem_project(client, root)
    earlier = _job()
    worker = _take(first, earlier)
    later = _job()
    with m._replay_session(later, second) as session:
        assert session[0] is worker
        earlier.cancelled = True
        assert not threading.Event().wait(0.6) and worker.alive()
    assert worker.alive()
    cancelled = _job()
    with m._replay_scope():
        _take(first, cancelled)
        cancelled.cancelled = True
    assert not worker.alive()


HELPER_SCRIPT = """import json
import matplotlib.pyplot as plt
import helper

def main():
    offset = json.load(open("data.json"))["offset"] + helper.SHIFT
    fig, ax = plt.subplots(figsize=(3, 2))
    ax.plot([0, 1], [offset, offset + 1])
    fig.savefig("F.pdf")

def other():
    main()
"""


def _replay_take(source):
    job = SimpleNamespace(cancelled=False, check_cancelled=lambda: None)
    with m._replay_session(job, source) as session:
        return session[0]


def _change_helper(root, monkeypatch):
    (root / "helper.py").write_text("SHIFT = 20\n", encoding="utf-8")


def _change_environment(root, monkeypatch):
    runenv.write(root, runenv.clean(set_vars={"DATASET": "b"}))


def _change_entry(root, monkeypatch):
    path = root / "tavotto_registry.json"
    value = json.loads(path.read_text(encoding="utf-8"))
    value["scripts"]["plot.py"]["entry"] = "other"
    path.write_text(json.dumps(value), encoding="utf-8")
    m.reset_projects()
    m.open_project(str(root))


def _change_arguments(root, monkeypatch):
    config = runconfig.put(root, "plot.py", ["--dataset", "b"])
    runconfig.set_default(root, "plot.py", config.id)


def _change_data(root, monkeypatch):
    (root / "data.json").write_text('{"offset": 5}', encoding="utf-8")


def _change_interpreter(root, monkeypatch):
    python, _ = pool.resolve_worker_python(str(root), script="plot.py")
    monkeypatch.setattr(pool, "resolve_worker_python", lambda *a, **k: (python, "system"))


def _change_sandbox(root, monkeypatch):
    workdir.set_mode(root, workdir.MODE_PROJECT)


@pytest.mark.parametrize(
    "change",
    [
        _change_helper,
        _change_environment,
        _change_entry,
        _change_arguments,
        _change_data,
        _change_interpreter,
        _change_sandbox,
    ],
    ids=lambda f: f.__name__.removeprefix("_change_"),
)
def test_replay_worker_is_not_reused_once_the_figure_is_stale(project, monkeypatch, change):
    client, root = project
    (root / "helper.py").write_text("SHIFT = 1\n", encoding="utf-8")
    (root / "data.json").write_text('{"offset": 0}', encoding="utf-8")
    (root / "plot.py").write_text(HELPER_SCRIPT, encoding="utf-8")
    run_script(client)
    pool.shutdown_all(figures_dir=str(root), wait=True)
    # 磁盘原件：运行配置是项目此刻的默认（runtime 素材的配置冻结在 id 里）
    (root / "F.pdf").write_bytes(b"%PDF-1.4\n")
    with m._replay_scope():
        worker = _replay_take("F.pdf")
        assert _replay_take("F.pdf") is worker
        change(root, monkeypatch)
        assert _replay_take("F.pdf") is not worker
        assert not worker.alive()


@pytest.mark.parametrize("formats", [("pdf",), ("pdf", "png", "svg")])
def test_a_pending_style_change_never_runs_a_disk_figures_script(project, monkeypatch, formats):
    client, root = project
    run_script(client)
    pool.shutdown_all(figures_dir=str(root), wait=True)
    (root / "F.pdf").write_bytes(b"%PDF-1.4\n")
    journal = scriptstyle._journal_for(root.resolve(), "plot.py")
    journal.parent.mkdir(parents=True, exist_ok=True)
    journal.write_text("{}", encoding="utf-8")
    started = _one_shot_spy(monkeypatch)
    monkeypatch.setattr(pool, "get", lambda *a, **k: pytest.fail("ran a refused script"))
    patches = [{"gid": "axes_0.lines_0", "prop": "color", "value": "red"}]
    body = client.post(
        "/api/export", json=spec("F.pdf", scope="original", formats=formats, patches=patches)
    ).get_json()
    assert body["status"] == "failed" and "awaiting recovery" in json.dumps(body), body
    assert not started


@pytest.mark.parametrize(
    "change", [_change_helper, _change_environment], ids=["helper", "environment"]
)
def test_the_next_job_reruns_after_a_change_between_jobs(project, monkeypatch, roomy, change):
    """两个导出作业之间改了本地模块或项目环境变量：第二个作业不许接手上一个留下的会话。"""
    client, root = project
    (root / "helper.py").write_text("SHIFT = 1\n", encoding="utf-8")
    (root / "data.json").write_text('{"offset": 0}', encoding="utf-8")
    (root / "plot.py").write_text(HELPER_SCRIPT, encoding="utf-8")
    source = run_script(client)
    pool.shutdown_all(figures_dir=str(root), wait=True)
    started = _one_shot_spy(monkeypatch)
    value = spec(
        source,
        scope="original",
        formats=("pdf", "svg"),
        patches=[{"gid": "axes_0.lines_0", "prop": "color", "value": "red"}],
    )
    for expected in (1, 1):
        body, _ = output(client, value)
        assert body["status"] == "done", body
        assert len(started) == expected
    change(root, monkeypatch)
    body, _ = output(client, value)
    assert body["status"] == "done", body
    assert len(started) == 2 and not started[0].alive()


def test_the_next_job_reruns_after_outside_data_changes_between_jobs(
    project, tmp_path, monkeypatch, roomy
):
    """两个导出作业之间改了项目外的数据：第二个作业不许接手上一个留下的会话。"""
    client, root = project
    outside = tmp_path / "shared.csv"
    outside.write_text("1\n", encoding="utf-8")
    old = time.time() - 60
    os.utime(outside, (old, old))
    source = _unseen_project(client, root, f"open({str(outside)!r}).read()")
    started = _one_shot_spy(monkeypatch)
    value = spec(
        source,
        scope="original",
        formats=("pdf", "svg"),
        patches=[{"gid": "axes_0.lines_0", "prop": "color", "value": "red"}],
    )
    for _ in range(2):
        body, _manifest = output(client, value)
        assert body["status"] == "done", body
        assert len(started) == 1
    outside.write_text("222\n", encoding="utf-8")
    body, _manifest = output(client, value)
    assert body["status"] == "done", body
    assert len(started) == 2 and not started[0].alive()


@pytest.mark.parametrize(
    "platform, where, pins",
    [
        ("nt", "project", True),
        ("nt", "script_dir", True),
        ("nt", "unknown", True),
        ("nt", "sandbox", False),
        ("nt", "replica", False),
        ("posix", "project", False),
        ("posix", "unknown", False),
    ],
)
def test_only_a_windows_worker_inside_the_project_pins_its_folder(tmp_path, platform, where, pins):
    root = tmp_path / "project"
    cwd = {
        "project": root,
        "script_dir": root / "sub",
        "sandbox": tmp_path / "cache" / "sandbox",
        "replica": root,
    }.get(where)
    worker = SimpleNamespace(replica=object() if where == "replica" else None)
    if cwd is not None:
        cwd.mkdir(parents=True, exist_ok=True)
        worker.spec = SimpleNamespace(cwd=str(cwd))
    root.mkdir(exist_ok=True)
    assert pool._pins_project_folder(worker, str(root), platform) is pins


@pytest.mark.parametrize(
    "mode, copy, runs",
    [
        (workdir.MODE_PROJECT, "0", 2),
        (workdir.MODE_SANDBOX, "0", 1),
        (workdir.MODE_PROJECT, "1", 1),
    ],
    ids=["project", "sandbox", "project_copy"],
)
def test_on_windows_a_worker_running_in_the_project_is_not_parked(
    project, monkeypatch, roomy, mode, copy, runs
):
    monkeypatch.setenv("TAVOTTO_PROJECT_COPY", copy)
    client, root = project
    workdir.set_mode(root, mode)
    first, second = _two_stem_project(client, root)
    monkeypatch.setattr(pool, "LINGER_OS", "nt")
    started = _one_shot_spy(monkeypatch)
    for source in (first, second):
        value = spec(
            source,
            scope="original",
            formats=("pdf", "svg"),
            patches=[{"gid": "axes_0.title", "prop": "text", "value": "T"}],
        )
        body, _manifest = output(client, value)
        assert body["status"] == "done", body
    assert len(started) == runs
    assert (pool._parked is None) is (runs == 2)


def test_an_expiry_thread_that_cannot_start_leaves_no_parked_worker(project, roomy, monkeypatch):
    client, root = project
    first, _ = _two_stem_project(client, root)
    real = threading.Thread.start

    def start(thread):
        if thread.name == "tavotto-oneshot-linger":
            raise RuntimeError("can't start new thread")
        real(thread)

    monkeypatch.setattr(threading.Thread, "start", start)
    started = _one_shot_spy(monkeypatch)
    body, _ = output(
        client,
        spec(
            first,
            scope="original",
            formats=("pdf", "svg"),
            patches=[{"gid": "axes_0.lines_0", "prop": "color", "value": "red"}],
        ),
    )
    assert body["status"] == "done", body
    assert len(started) == 1 and not started[0].alive()
    assert pool._parked is None and not m._REPLAY_LOCK.locked()


def _unseen_project(client, root, body):
    (root / "plot.py").write_text(
        "import matplotlib.pyplot as plt\n\ndef main():\n"
        "    fig, ax = plt.subplots(figsize=(3, 2))\n"
        + "".join(f"    {line}\n" for line in body.split("\n"))
        + '    ax.plot([0, 1], [0, 1])\n    fig.savefig("F.pdf")\n',
        encoding="utf-8",
    )
    source = run_script(client)
    pool.shutdown_all(figures_dir=str(root), wait=True)
    return source


@pytest.mark.parametrize("how", ["absolute", "relative", "os_open", "listing", "module"])
def test_replay_worker_is_not_reused_after_an_input_outside_the_project_changes(
    project, tmp_path, how
):
    client, root = project
    shared = tmp_path / "shared"
    shared.mkdir()
    data = shared / "data.csv"
    data.write_text("1\n", encoding="utf-8")
    (shared / "outside_helper.py").write_text("SHIFT = 1\n", encoding="utf-8")
    body = {
        "absolute": f"open({str(data)!r}).read()",
        "relative": 'open("../shared/data.csv").read()',
        "os_open": f"import os\nos.close(os.open({str(data)!r}, os.O_RDONLY))",
        "listing": f"import os\nos.listdir({str(shared)!r})",
        "module": f"import sys\nsys.path.append({str(shared)!r})\nimport outside_helper",
    }[how]
    if how == "relative":
        # 沙盒的只读回退不出项目：相对路径读到项目外只在「脚本目录里运行」时成立
        workdir.set_mode(root, workdir.MODE_PROJECT)
    source = _unseen_project(client, root, body)
    old = time.time() - 60
    for path in shared.iterdir():
        os.utime(path, (old, old))
    with m._replay_scope():
        worker = _replay_take(source)
        assert _replay_take(source) is worker
        if how == "listing":
            (shared / "new.csv").write_text("2\n", encoding="utf-8")
        else:
            target = shared / "outside_helper.py" if how == "module" else data
            target.write_text("SHIFT = 222\n", encoding="utf-8")
        assert _replay_take(source) is not worker


@pytest.mark.parametrize(
    "body",
    [
        'import subprocess, sys\nsubprocess.run([sys.executable, "-c", ""])',
        'import socket\ntry:\n    socket.getaddrinfo("localhost", 80)\nexcept OSError:\n    pass',
        "import h5py",
    ],
    ids=["subprocess", "network", "native_io"],
)
def test_replay_worker_is_not_reused_when_an_input_cannot_be_checked(project, body):
    client, root = project
    # 不装 h5py 也要能测「载入了 C 层读文件的库」这条
    (root / "h5py.py").write_text("", encoding="utf-8")
    source = _unseen_project(client, root, body)
    with m._replay_scope():
        worker = _replay_take(source)
        assert _replay_take(source) is not worker
        assert not worker.alive()


@pytest.mark.parametrize("copy", [False, True], ids=["in_place", "project_copy"])
def test_build_replies_carry_no_paths_and_project_data_is_still_checked(
    project, tmp_path, monkeypatch, copy
):
    """脚本读过的绝对路径只留在引擎里；在项目副本里运行时依赖照样认得出项目里的改动。"""
    client, root = project
    monkeypatch.setenv("TAVOTTO_PROJECT_COPY", "1" if copy else "0")
    outside = tmp_path / "shared.csv"
    outside.write_text("1\n", encoding="utf-8")
    (root / "data.json").write_text('{"offset": 0}', encoding="utf-8")
    source = _unseen_project(
        client, root, f'open("data.json").read()\nopen({str(outside)!r}).read()'
    )
    replies = []
    real = pool._remember_build_response

    def remember(worker, response):
        real(worker, response)
        replies.append(json.dumps(response, ensure_ascii=False))

    monkeypatch.setattr(pool, "_remember_build_response", remember)
    old = time.time() - 60
    for path in (outside, root / "data.json"):
        os.utime(path, (old, old))
    with m._replay_scope():
        worker = _replay_take(source)
        assert (worker.replica is not None) is copy
        assert _replay_take(source) is worker
        (root / "data.json").write_text('{"offset": 5}', encoding="utf-8")
        assert _replay_take(source) is not worker
    assert replies
    assert all("replay_inputs" not in reply and "shared.csv" not in reply for reply in replies)
