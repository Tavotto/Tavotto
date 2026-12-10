"""主页「最近项目」缩略图：`/api/projects/thumb`（草图 / 第一张图 / 无）与 `/api/projects/thumb/image`。

守卫：只认最近 / 收藏列表里的路径（不是任意路径读取）；只读，不往项目里写；坏排版退到下一档、不 500。"""

from __future__ import annotations

import json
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
