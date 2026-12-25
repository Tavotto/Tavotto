"""A mirrored axis draws the opposite edge even when the layer has no frame."""

from pathlib import Path

from tavotto.engine import originchart

SAMPLE = Path(__file__).parent / "fixtures/origin/originlab/gStackedLines.opju"
ENGINE = {"tavotto": "test", "matplotlib": "test", "numpy": "test"}


def test_mirrored_axes_close_the_box():
    _, _, edits, _ = originchart.import_page(SAMPLE.read_bytes(), ENGINE)
    spines = {e["prop"]: e["value"] for e in edits if e["gid"] == "axes_0" and e["prop"] in SIDES}
    assert spines == dict.fromkeys(SIDES, True)


SIDES = ("spine_bottom", "spine_top", "spine_left", "spine_right")
