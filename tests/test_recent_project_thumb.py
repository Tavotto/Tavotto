"""主页「最近项目」缩略图：`/api/projects/thumb`（草图 / 第一张图 / 无）与 `/api/projects/thumb/image`。

守卫：只认最近 / 收藏列表里的路径（不是任意路径读取）；只读，不往项目里写；坏排版退到下一档、不 500。"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pymupdf
import pytest

from tavotto import app as m
from tavotto.engine import config as engine_config

OBJ = {"id": "r1", "type": "rect", "x": 1, "y": 1, "w": 5, "h": 5}


def _doc():
    return {
        "schema": 3,
        "project": {"id": "p", "name": "排版一"},
        "canvases": [
            {
                "id": "c1",
                "name": "Figure 1",
                "page": {"w": 80, "h": 60},
                "objects": [OBJ],
                "guides": [],
            }
        ],
        "activeCanvasId": "c1",
        "createdAt": 0,
        "updatedAt": 1,
    }


def _pdf(path: Path) -> None:
    d = pymupdf.open()
    d.new_page(width=100, height=50)
    d.save(path)
    d.close()


@pytest.fixture
def client():
    m.app.config["TESTING"] = True
    m.reset_projects()
    yield m.app.test_client()
    m.reset_projects()


def _listed(tmp_path, name="proj"):
    p = tmp_path / name
    p.mkdir()
    engine_config.touch_recent(str(p))
    return p


def _thumb(client, p):
    return client.get("/api/projects/thumb", query_string={"path": str(p)}).get_json()


def test_empty_project_is_none(client, tmp_path):
    assert _thumb(client, _listed(tmp_path)) == {"kind": "none"}


def test_layout_gives_sketch(client, tmp_path):
    p = _listed(tmp_path)
    (p / "tavottofile").mkdir()
    (p / "tavottofile" / "排版一.json").write_text(json.dumps(_doc()), encoding="utf-8")
    got = _thumb(client, p)
    assert got["kind"] == "sketch"
    assert got["sketch"]["page"] == {"w": 80, "h": 60}
    assert [o["type"] for o in got["sketch"]["objects"]] == ["rect"]


def test_legacy_canvases_layout_gives_sketch(client, tmp_path):
    """旧项目的排版还在 `canvases/`、没有 `tavottofile/`：照样显示排版，不退到第一张图。"""
    p = _listed(tmp_path)
    (p / "canvases").mkdir()
    (p / "canvases" / "旧排版.json").write_text(json.dumps(_doc()), encoding="utf-8")
    _pdf(p / "a.pdf")
    assert _thumb(client, p)["kind"] == "sketch"
    assert not (p / "tavottofile").exists()


def test_same_name_prefers_primary_layout_even_if_older(client, tmp_path):
    """重名以 `tavottofile/` 为准（与「打开」列表同一条），哪怕 `canvases/` 里那份更新。"""
    p = _listed(tmp_path)
    for sub, width, mtime in (("tavottofile", 80, 1_000), ("canvases", 120, 2_000)):
        doc = _doc()
        doc["canvases"][0]["page"]["w"] = width
        (p / sub).mkdir()
        f = p / sub / "排版一.json"
        f.write_text(json.dumps(doc), encoding="utf-8")
        os.utime(f, (mtime, mtime))
    got = _thumb(client, p)
    assert got["kind"] == "sketch"
    assert json.dumps(got).count("120") == 0 and "80" in json.dumps(got["sketch"]["page"])


def test_without_layout_falls_back_to_first_figure_and_renders(client, tmp_path):
    p = _listed(tmp_path)
    _pdf(p / "b.pdf")
    _pdf(p / "a.pdf")
    got = _thumb(client, p)
    assert got["kind"] == "image"
    r = client.get("/api/projects/thumb/image", query_string={"path": str(p)})
    assert r.status_code == 200 and r.mimetype == "image/png"
    assert r.data[:4] == b"\x89PNG"


def test_broken_layout_falls_back_instead_of_500(client, tmp_path):
    p = _listed(tmp_path)
    (p / "tavottofile").mkdir()
    (p / "tavottofile" / "坏.json").write_text("{not json", encoding="utf-8")
    _pdf(p / "a.pdf")
    assert _thumb(client, p)["kind"] == "image"


def test_oversize_layout_is_skipped(client, tmp_path, monkeypatch):
    monkeypatch.setattr(m, "RECENT_THUMB_MAX_BYTES", 10)
    p = _listed(tmp_path)
    (p / "tavottofile").mkdir()
    (p / "tavottofile" / "排版一.json").write_text(json.dumps(_doc()), encoding="utf-8")
    assert _thumb(client, p) == {"kind": "none"}


def test_unlisted_path_is_refused_everywhere(client, tmp_path):
    p = tmp_path / "stranger"
    p.mkdir()
    _pdf(p / "a.pdf")
    assert _thumb(client, p) == {"kind": "none"}
    assert client.get("/api/projects/thumb/image", query_string={"path": str(p)}).status_code == 404
    # 列表里的项目的子目录也不是「列表里的路径」
    listed = _listed(tmp_path, "listed")
    (listed / "sub").mkdir()
    assert _thumb(client, listed / "sub") == {"kind": "none"}


def test_pinned_project_counts_and_project_dir_untouched(client, tmp_path):
    p = tmp_path / "pinned"
    p.mkdir()
    _pdf(p / "a.pdf")
    engine_config.edit_pinned("add", str(p))
    before = sorted(x.name for x in p.rglob("*"))
    assert _thumb(client, p)["kind"] == "image"
    assert client.get("/api/projects/thumb/image", query_string={"path": str(p)}).status_code == 200
    assert sorted(x.name for x in p.rglob("*")) == before


# ---- 排版草图里的真实图：`/api/projects/thumb/image?panel=<序号>&rev=<修订标识>` ----


def _panel(fid, x=0, **extra):
    return {
        "id": f"p{x}",
        "type": "panel",
        "fileId": fid,
        "x": x,
        "y": 0,
        "w": 30,
        "h": 20,
        **extra,
    }


def _layout_project(tmp_path, panels, make=("a.pdf", "b.pdf")):
    p = _listed(tmp_path, "withpanels")
    for n in make:
        _pdf(p / n)
    doc = _doc()
    doc["canvases"][0]["objects"] = panels
    (p / "tavottofile").mkdir()
    (p / "tavottofile" / "排版一.json").write_text(json.dumps(doc), encoding="utf-8")
    return p


def _img(client, p, panel, rev):
    return client.get(
        "/api/projects/thumb/image", query_string={"path": str(p), "panel": panel, "rev": rev}
    )


def test_panel_image_served_and_rev_is_in_sketch(client, tmp_path):
    p = _layout_project(tmp_path, [_panel("a.pdf"), _panel("b.pdf", x=40)])
    got = _thumb(client, p)
    assert got["kind"] == "sketch" and got["rev"]
    for i in (0, 1):
        r = _img(client, p, i, got["rev"])
        assert r.status_code == 200 and r.data[:4] == b"\x89PNG"


def test_panel_index_out_of_range_is_404(client, tmp_path):
    p = _layout_project(tmp_path, [_panel("a.pdf")])
    rev = _thumb(client, p)["rev"]
    for bad in (1, -1, 99, "x"):
        assert _img(client, p, bad, rev).status_code == 404


def test_panel_count_is_capped(client, tmp_path, monkeypatch):
    monkeypatch.setattr(m, "RECENT_THUMB_MAX_PANELS", 1)
    p = _layout_project(tmp_path, [_panel("a.pdf"), _panel("b.pdf", x=40)])
    rev = _thumb(client, p)["rev"]
    assert _img(client, p, 0, rev).status_code == 200
    assert _img(client, p, 1, rev).status_code == 404


def test_panel_file_outside_project_or_missing_is_404(client, tmp_path):
    secret = tmp_path / "secret.pdf"
    _pdf(secret)
    p = _layout_project(
        tmp_path,
        [
            _panel("../secret.pdf"),
            _panel(str(secret), x=10),
            _panel("gone.pdf", x=20),
            _panel("runtime:s.py#f", x=30, fileKind="runtime"),
            _panel(".hidden/h.pdf", x=40),
        ],
    )
    (p / ".hidden").mkdir()
    _pdf(p / ".hidden" / "h.pdf")
    rev = _thumb(client, p)["rev"]
    assert [_img(client, p, i, rev).status_code for i in range(5)] == [404] * 5


def test_panel_rev_mismatch_is_404(client, tmp_path):
    p = _layout_project(tmp_path, [_panel("a.pdf")])
    rev = _thumb(client, p)["rev"]
    assert _img(client, p, 0, rev).status_code == 200
    assert _img(client, p, 0, "0-0").status_code == 404
    # 排版在两次请求之间变了：旧 rev 取不到图，新的草图带新 rev
    f = p / "tavottofile" / "排版一.json"
    doc = _doc()
    doc["canvases"][0]["objects"] = [_panel("b.pdf"), _panel("a.pdf", x=40)]
    f.write_text(json.dumps(doc) + " ", encoding="utf-8")
    assert _img(client, p, 0, rev).status_code == 404
    assert _img(client, p, 0, _thumb(client, p)["rev"]).status_code == 200


def test_panel_param_never_reads_unlisted_project(client, tmp_path):
    p = tmp_path / "stranger"
    p.mkdir()
    assert _img(client, p, 0, "x").status_code == 404


def test_first_asset_is_cached_until_directory_changes(client, tmp_path, monkeypatch):
    p = _listed(tmp_path)
    _pdf(p / "b.pdf")
    calls = []
    real = m._recent_thumb_scan_first_asset
    monkeypatch.setattr(m, "_recent_thumb_scan_first_asset", lambda r: calls.append(1) or real(r))
    m._RECENT_THUMB_ASSETS.clear()
    assert _thumb(client, p)["kind"] == "image"
    assert _thumb(client, p)["kind"] == "image"
    assert len(calls) == 1
    _pdf(p / "a.pdf")  # 根目录 mtime 变了 → 失效重扫，字典序第一张换成 a.pdf
    assert _thumb(client, p)["kind"] == "image"
    assert len(calls) == 2


# ---- runtime 图 / 带编辑的图：优先读排版保存时的图快照（只读，不跑脚本、不起 worker） ----

from tavotto.engine import patchspec, svgstore  # noqa: E402
from test_svgstore import _args  # noqa: E402

RUNTIME = "runtime:图.py#panel"


def _tall_pdf(path: Path) -> bytes:
    d = pymupdf.open()
    d.new_page(width=50, height=100)  # 竖版：与 `_pdf` 的横版区分开
    data = d.tobytes()
    d.close()
    path.write_bytes(data)
    return data


def _snapshot(project: Path, source: str, pdf: bytes, overrides=()) -> dict:
    saved = svgstore.save(
        project,
        source,
        patchspec.patch_hash(list(overrides)),
        **_args(source=source, pdf=pdf, patch=patchspec.patch_hash(list(overrides))),
        storage_root=project / "tavottofile" / "figure_snapshots",
        archive_only=True,
    )
    return saved["snapshot_ref"]


def _png_size(data: bytes) -> tuple[int, int]:
    pix = pymupdf.Pixmap(data)
    return pix.width, pix.height


def _snap_project(tmp_path, source, ref=None, disk=None):
    panel = _panel(source)
    if ref is not None:
        panel["figureSnapshot"] = ref
        panel["overrides"] = []
    if source.startswith("runtime:"):
        panel["fileKind"] = "runtime"
    return _layout_project(tmp_path, [panel], make=disk or ())


def test_runtime_panel_with_snapshot_shows_snapshot(client, tmp_path):
    p = _listed(tmp_path, "rt")
    pdf = _tall_pdf(tmp_path / "snap.pdf")
    ref = _snapshot(p, RUNTIME, pdf)
    p2 = _snap_project(tmp_path, RUNTIME, ref)  # 排版写进 _layout_project 新建的另一个项目
    # 快照要在**同一个项目**的库里：把库搬过去（内容寻址，原样复制）
    import shutil

    shutil.copytree(p / "tavottofile" / "figure_snapshots", p2 / "tavottofile" / "figure_snapshots")
    rev = _thumb(client, p2)["rev"]
    r = _img(client, p2, 0, rev)
    assert r.status_code == 200
    w, h = _png_size(r.data)
    assert h > w  # 竖版快照


def test_snapshot_wins_over_disk_file(client, tmp_path):
    p = _layout_project(tmp_path, [], make=("a.pdf",))  # 磁盘上的 a.pdf 是横版
    pdf = _tall_pdf(tmp_path / "snap.pdf")
    ref = _snapshot(p, "a.pdf", pdf)  # 同名图的快照是竖版（带了图内修改的那一版）
    panel = _panel("a.pdf")
    panel["figureSnapshot"], panel["overrides"] = ref, []
    doc = _doc()
    doc["canvases"][0]["objects"] = [panel]
    (p / "tavottofile" / "排版一.json").write_text(json.dumps(doc), encoding="utf-8")
    rev = _thumb(client, p)["rev"]
    w, h = _png_size(_img(client, p, 0, rev).data)
    assert h > w
    # 没有快照引用的同一个面板退到磁盘上的横版图
    panel.pop("figureSnapshot")
    (p / "tavottofile" / "排版一.json").write_text(json.dumps(doc) + " ", encoding="utf-8")
    rev = _thumb(client, p)["rev"]
    w, h = _png_size(_img(client, p, 0, rev).data)
    assert w > h


def test_runtime_panel_without_snapshot_is_404(client, tmp_path):
    p = _snap_project(tmp_path, RUNTIME)
    rev = _thumb(client, p)["rev"]
    assert _img(client, p, 0, rev).status_code == 404


def test_snapshot_never_runs_scripts_or_workers(client, tmp_path, monkeypatch):
    p = _snap_project(tmp_path, RUNTIME)

    def boom(*a, **k):
        raise AssertionError("主页取缩略图不许起 worker / 跑脚本")

    monkeypatch.setattr(m.engine_pool, "get", boom, raising=False)
    monkeypatch.setattr(m, "_resolve_runtime_asset", boom)
    rev = _thumb(client, p)["rev"]
    assert _img(client, p, 0, rev).status_code == 404


def test_broken_snapshot_falls_back_to_disk_then_404(client, tmp_path):
    p = _layout_project(tmp_path, [], make=("a.pdf",))
    ref = _snapshot(p, "a.pdf", _tall_pdf(tmp_path / "snap.pdf"))
    panel = _panel("a.pdf")
    panel["figureSnapshot"], panel["overrides"] = ref, []
    doc = _doc()
    doc["canvases"][0]["objects"] = [panel]
    (p / "tavottofile" / "排版一.json").write_text(json.dumps(doc), encoding="utf-8")
    store = p / "tavottofile" / "figure_snapshots"
    for f in store.rglob("*"):  # 把快照库里的字节全弄坏
        if f.is_file() and f.suffix in (".pdf", ".svg", ".json"):
            f.write_bytes(b"garbage")
    m._RECENT_THUMB_SNAPSHOT_FILES.clear()
    rev = _thumb(client, p)["rev"]
    w, h = _png_size(_img(client, p, 0, rev).data)
    assert w > h  # 退到磁盘上的横版图，不 500
    # 引用的编辑哈希对不上（面板被改过而快照没跟上）：同样不采信
    panel["overrides"] = [{"gid": "g", "prop": "x", "value": 1}]
    (p / "tavottofile" / "排版一.json").write_text(json.dumps(doc) + " ", encoding="utf-8")
    rev = _thumb(client, p)["rev"]
    w, h = _png_size(_img(client, p, 0, rev).data)
    assert w > h


def test_snapshot_copies_are_bounded_on_disk(client, tmp_path, monkeypatch):
    """每存一版快照就多一份 PDF 副本：合计超预算从最旧的删起，刚写的那份留着、照样出图。"""
    import os

    folder = m.CACHE_DIR / "recent-snapshots"
    folder.mkdir(parents=True, exist_ok=True)
    stale = [folder / f"{c * 64}.pdf" for c in "ab"]
    for i, f in enumerate(stale):
        f.write_bytes(b"x" * 4096)
        os.utime(f, (1000 + i, 1000 + i))
    p = _layout_project(tmp_path, [], make=())
    pdf = _tall_pdf(tmp_path / "snap.pdf")
    panel = {**_panel(RUNTIME), "fileKind": "runtime", "overrides": []}
    panel["figureSnapshot"] = _snapshot(p, RUNTIME, pdf)
    doc = _doc()
    doc["canvases"][0]["objects"] = [panel]
    (p / "tavottofile" / "排版一.json").write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setattr(m, "RECENT_THUMB_SNAPSHOT_CACHE_MAX", 1)
    m._RECENT_THUMB_SNAPSHOT_FILES.clear()
    assert _img(client, p, 0, _thumb(client, p)["rev"]).status_code == 200
    assert not any(f.exists() for f in stale)
    assert len(list(folder.glob("*.pdf"))) == 1
