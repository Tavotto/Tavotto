"""Both top titles of a population pyramid are drawn, as in the project's own preview."""

from pathlib import Path

from tavotto.engine import originchart

SAMPLE = Path(__file__).parent / "fixtures/origin/originlab/BeAfBar.opju"
ENGINE = {"tavotto": "test", "matplotlib": "test", "numpy": "test"}


def test_the_left_layers_top_title_is_not_hidden():
    _, chart, edits, _ = originchart.import_page(SAMPLE.read_bytes(), ENGINE)
    titles = {
        f"fig.texts_{i}": t["text"]
        for i, t in enumerate(chart["model"]["texts"])
        if t["id"].endswith("axis_title_x_top")
    }
    assert sorted(titles.values()) == ["Post-module Score", "Pre-module Score"]
    hidden = {e["gid"] for e in edits if e["prop"] == "visible" and not e["value"]}
    assert not hidden & set(titles)
