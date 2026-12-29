"""旧面板的图例读法：后来才记的值，重读时不能凭空多出来，否则没改过也对不上。"""

from pathlib import Path

from tavotto.engine import originchart, originreplay

FIXTURES = Path(__file__).parent / "fixtures" / "origin"
ENGINE = dict(tavotto="test", matplotlib="test", numpy="test")


def _read(name, page, **options):
    raw = (FIXTURES / name).read_bytes()
    _, chart, _, _ = originchart.import_page(raw, ENGINE, page=page, **options)
    return chart


def test_a_panel_saved_before_the_plain_column_key_is_reread_without_it():
    chart = _read("tips.opju", "Graph7")
    new = {"handle_height", "sample_ink"}
    legends = chart["binding"]["legend"]
    assert new <= legends[0].keys()
    old = [{k: v for k, v in leg.items() if k not in new} for leg in legends]
    saved = {**chart, "binding": {**chart["binding"], "legend": old}}
    options = originreplay.archive_options(saved, saved["model"])
    assert _read("tips.opju", "Graph7", **options)["binding"]["legend"] == old


def test_a_panel_saved_with_the_lower_image_key_is_reread_at_that_height():
    chart = _read("origin104/image-key.opju", "ImageKey")
    old = [
        {**leg, "handle_height": (0.9 - 0.35 * 0.7) / 0.65} for leg in chart["binding"]["legend"]
    ]
    saved = {**chart, "binding": {**chart["binding"], "legend": old}}
    options = originreplay.archive_options(saved, saved["model"])
    assert _read("origin104/image-key.opju", "ImageKey", **options)["binding"]["legend"] == old
