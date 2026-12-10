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
