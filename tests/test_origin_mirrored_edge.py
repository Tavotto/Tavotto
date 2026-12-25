"""A mirrored axis draws the opposite edge even when the layer has no frame."""

from pathlib import Path

import pytest

from support.origin_http import import_origin_page, post_origin_copy, read_origin_copy
from tavotto.engine import originchart
from test_origin_curves_http import _render, project  # noqa: F401

SAMPLE = Path(__file__).parent / "fixtures/origin/originlab/gStackedLines.opju"
ENGINE = {"tavotto": "test", "matplotlib": "test", "numpy": "test"}


def test_mirrored_axes_close_the_box():
    _, chart, edits, _ = originchart.import_page(SAMPLE.read_bytes(), ENGINE)
    spines = {e["prop"]: e["value"] for e in edits if e["gid"] == "axes_0" and e["prop"] in SIDES}
    assert spines == dict.fromkeys(SIDES, True)
    # The tick labels keep following the axis they belong to.
    assert chart["model"]["axes"][0]["tick_label_spines"] == {"x": "bottom", "y": "left"}


SIDES = ("spine_bottom", "spine_top", "spine_left", "spine_right")


@pytest.mark.parametrize("start", [(True, True), (False, False)])
@pytest.mark.parametrize("wanted", [(True, True), (False, False), (True, False), (False, True)])
def test_each_edge_of_a_mirrored_pair_saves_and_reads_back(project, start, wanted):  # noqa: F811
    """Origin draws the mirrored edge with the line of the axis it copies."""
    client, _ = project

    def save(file, page, values):
        patches = [
            *page["overrides"],
            *(
                dict(gid="axes_0", prop=prop, value=value)
                for prop, value in zip(("spine_left", "spine_right"), values, strict=True)
            ),
        ]
        hot = _render(client, page["chart"], patches, file=file)
        response = post_origin_copy(
            client, file, page, chart=page["chart"], patches=patches, render=hot
        )
        assert response.status_code == 201, response.get_json()
        data = read_origin_copy(response.get_json())
        return import_origin_page(client, "copy.opju", data, statuses=(200, 201))

    def shown(page):
        values = {p["prop"]: p["value"] for p in page["overrides"] if p["gid"] == "axes_0"}
        return values.get("spine_left", True), values.get("spine_right", True)

    file, page = import_origin_page(client, "mirrored.opju", SAMPLE.read_bytes())
    if start != (True, True):
        file, page = save(file, page, start)
    assert shown(page) == start
    assert shown(save(file, page, wanted)[1]) == wanted
