"""A legend background added to an Origin chart stays behind its keys."""

from pathlib import Path
from xml.etree import ElementTree as ET

from test_chart_native_api import _render, project as _native_project

project = _native_project
SOURCE = Path(__file__).parent / "fixtures/origin/originlab/2ZsXYZBars.opju"


def test_a_new_legend_fill_is_painted_below_the_keys(project):
    client = project[0]
    response = client.post("/api/assets/import?name=bars.opju", data=SOURCE.read_bytes())
    assert response.status_code == 201, response.get_json()
    file, opened = response.get_json()["id"], response.get_json()["imported_chart"]
    patches = opened["overrides"] + [
        {"gid": "axes_0.legend", "prop": "facecolor", "value": "#e6195a"}
    ]
    svg = ET.fromstring(_render(client, opened["chart"], patches, file=file)["svg"])
    legend = next(el for el in svg.iter() if el.get("id") == "axes_0.legend")
    order = [ET.tostring(el).decode().lower() for el in legend]
    frame = next(i for i, part in enumerate(order) if "#e6195a" in part)
    keys = [i for i, part in enumerate(order) if "#1a6fdf" in part or "#cadcf8" in part]
    assert keys and min(keys) > frame
