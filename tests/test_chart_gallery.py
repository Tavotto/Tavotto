"""图库（`scripts/gen_chart_gallery.py`）：每一条都要真能由它的示例数据画出来，清单与图片一一对应。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import gen_chart_gallery as G
from tavotto.engine import ai_data_propose as propose

LISTED = json.loads((G.OUT / "gallery.json").read_text("utf-8"))


def test_the_manifest_matches_the_generator():
    assert LISTED == json.loads(json.dumps(G.manifest()))


def test_every_item_has_its_picture_and_nothing_else_is_there():
    assert {p.stem for p in Path(G.OUT).glob("*.webp")} == {i["id"] for i in LISTED}


@pytest.mark.parametrize("item", G.ITEMS, ids=[i[0] for i in G.ITEMS])
def test_the_sample_table_is_offered_that_figure(tmp_path, monkeypatch, item):
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    ident, _purpose, code, header, rows = item
    folder = tmp_path / "figs"
    folder.mkdir()
    (folder / f"{ident}.csv").write_text(G.table_text(header, rows), encoding="utf-8")
    out = propose.propose(
        folder, project=ident, folder="", table=f"{ident}.csv", understand=False, render="lazy"
    )
    assert code in [i["title_code"] for i in out["items"]]
