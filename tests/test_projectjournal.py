"""项目目标期刊的引擎服务（ADR 0248 第 6 期，`engine/projectjournal`）。

* **同源**：`tests/golden/project_journal_pick_vectors.json`——桌面「选期刊」那一侧由 `web/src/store/projectJournal.golden.test.ts` 对拍；
* **磁盘**：`set_journal` 写进排版文件的内容、撤销后逐字节还原、同一本刊与过期修订号不写。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from tavotto.engine import journals, layoutannotate as la, layoutdir, profiles, projectjournal as pj

GOLDEN = Path(__file__).parent / "golden"
CATALOG = json.loads((GOLDEN / "journal_vectors.json").read_text(encoding="utf-8"))["catalog"]
CASES = json.loads((GOLDEN / "project_journal_pick_vectors.json").read_text(encoding="utf-8"))[
    "cases"
]


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_apply_pick_matches_the_shared_vectors(case):
    canvas = copy.deepcopy(case["canvas"])
    for journal_id in case["picks"]:
        pj.apply_pick(canvas, journal_id, CATALOG)
    profile = canvas["profile"]
    base = profiles.load(journals.BASE_PROFILE_ID)
    assert profile.pop("snapshot") == base
    assert profile.pop("snapshotVersion", None) == base.get("version")
    assert {"page": canvas["page"], "profile": profile} == case["expected"]


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    store = tmp_path / "p" / "tavottofile"
    store.mkdir(parents=True)
    doc = {
        "schema": 3,
        "project": {"id": "p_test0001", "name": "t"},
        "canvases": [
            {
                "id": "c_main0001",
                "name": "图版 1",
                "page": {"w": 180, "h": 80},
                "objects": [
                    {"id": "o_t", "type": "text", "x": 170, "y": 5, "w": 20, "h": 5, "text": "a"}
                ],
                "guides": [],
            },
            {
                "id": "c_two00001",
                "name": "图版 2",
                "page": {"w": 180, "h": 80},
                "objects": [],
                "guides": [],
            },
        ],
        "activeCanvasId": "c_main0001",
        "createdAt": 0,
        "updatedAt": 0,
    }
    layoutdir.write(store, "组图", doc, doc_id="d_pj000001")
    return tmp_path / "p"


def _bytes(root: Path) -> bytes:
    return (root / "tavottofile" / "组图.tavotto" / "layout.json").read_bytes()


def test_set_writes_one_canvas_and_undo_restores_the_bytes(root):
    before = _bytes(root)
    out = pj.set_journal(root, "组图", "fx-cols-inherit", CATALOG)
    assert out["written"] and out["journal"]["id"] == "fx-cols-inherit"
    assert (out["page_before_mm"]["w"], out["page_after_mm"]["w"]) == (180, 184)
    canvases = json.loads(_bytes(root))["canvases"]
    assert canvases[0]["profile"]["journalRef"]["id"] == "fx-cols-inherit"
    assert "profile" not in canvases[1]
    status = pj.status(root, "组图")
    assert status["canvas"]["journal"]["id"] == "fx-cols-inherit"
    assert 184 in status["canvas"]["journal_column_widths_mm"]
    assert status["canvases"][1]["journal"] is None

    la.undo(root, "组图", out["undo_token"])
    assert _bytes(root) == before


def test_objects_beyond_the_new_page_are_counted(root):
    out = pj.set_journal(root, "组图", "fx-cols-inherit", CATALOG)
    assert out["page_after_mm"]["w"] < 190
    assert out["objects_outside_page"] == 1


def test_same_journal_again_writes_nothing(root):
    pj.set_journal(root, "组图", "fx-beta", CATALOG)
    before = _bytes(root)
    out = pj.set_journal(root, "组图", "fx-beta", CATALOG)
    assert out["written"] is False and "undo_token" not in out
    assert _bytes(root) == before


def test_stale_revision_and_unknown_journal_write_nothing(root):
    revision = pj.status(root, "组图")["base_revision"]
    pj.set_journal(root, "组图", "fx-beta", CATALOG, base_revision=revision)
    before = _bytes(root)
    with pytest.raises(la.LayoutError) as stale:
        pj.set_journal(root, "组图", "fx-delta", CATALOG, base_revision=revision)
    assert stale.value.code == "layout_changed"
    with pytest.raises(journals.JournalCatalogError):
        pj.set_journal(root, "组图", "fx-nope", CATALOG)
    assert _bytes(root) == before
