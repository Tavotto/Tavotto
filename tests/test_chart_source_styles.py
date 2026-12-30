"""An editable SVG carries which overrides are the figure's own look.

Without it, importing the file again counts every one of them as the user's
change, and "restore the figure" would strip the look the figure arrived with.
"""

import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from support.origin_http import import_origin_page
from tavotto import chartbundle
from test_origin_soft_save import _patch, _render, _values, project

__all__ = ["project"]

FIXTURES = Path(__file__).parent / "fixtures/origin"


def _export(client, asset, page, overrides, styles=None, name="styled"):
    original = {
        "figure_id": asset,
        "source_kind": "vector",
        "w_mm": 120,
        "h_mm": 90,
        "chart": page["chart"],
        "chart_render_profile": "native-manifest/1",
        **({"chart_source": page["chart_source"]} if "chart_source" in page else {}),
        "overrides": overrides,
        **({"source_overrides": styles} if styles else {}),
    }
    body = {"scope": "original", "filename": name, "formats": ["svg"], "original": original}
    result = client.post("/api/export", json=body).get_json()
    assert result["outputs"][0]["status"] == "done", result
    return (Path(result["export_dir"]) / result["outputs"][0]["name"]).read_bytes()


def _reimport(client, data, name="back.svg"):
    response = client.post(f"/api/assets/import?name={name}", data=data)
    assert response.status_code == 201, response.get_json()
    return response.get_json()["id"], response.get_json()["imported_chart"]


@pytest.fixture
def origin(project):
    client, _ = project
    data = (FIXTURES / "iris.opju").read_bytes()
    asset, page = import_origin_page(client, "Iris.opju", data)
    return client, asset, page


def test_an_unchanged_figure_comes_back_with_no_user_change(origin):
    client, asset, page = origin
    own = page["overrides"]
    data = _export(client, asset, page, own, own)
    _, back = _reimport(client, data)
    assert back["source_overrides"] == back["overrides"] == own


@pytest.mark.parametrize(
    ("name", "page"),
    [("originlab/gpyramid.opju", "Graph2"), ("originlab/2Ys_StackColLine.opju", "Graph1")],
)
def test_styles_that_address_tick_groups_are_kept(project, name, page):
    client, _ = project
    data = (FIXTURES / name).read_bytes()
    asset, state = import_origin_page(client, f"{Path(name).name}&page={page}", data)
    own = state["overrides"]
    assert any(o["gid"].endswith("ticks") for o in own)
    _, back = _reimport(client, _export(client, asset, state, own, own))
    assert back.get("source_overrides") == own


def test_one_change_stays_one_and_restoring_it_keeps_the_look(origin):
    client, asset, page = origin
    own = page["overrides"]
    before = _values(_render(client, page["chart"], own, file=asset)["manifest"])
    edit = _patch("axes_0.lines_0", "color", "#c0392b")
    data = _export(client, asset, page, [*own, edit], own)
    again, back = _reimport(client, data)
    assert [o for o in back["overrides"] if o not in back["source_overrides"]] == [edit]
    assert [o for o in back["source_overrides"] if o not in back["overrides"]] == []
    # "Restore the figure" returns to the source styles, not to an empty list.
    restored = _render(client, back["chart"], back["source_overrides"], file=again)
    assert _values(restored["manifest"]) == before


def test_exporting_again_gives_the_same_file(origin):
    client, asset, page = origin
    own = page["overrides"]
    edits = [*own, _patch("axes_0.lines_0", "color", "#c0392b")]
    first = _export(client, asset, page, edits, own)
    again, back = _reimport(client, first)
    second = _export(client, again, back, back["overrides"], back["source_overrides"], name="again")
    assert second == first


def test_nothing_is_written_without_source_styles(origin):
    client, asset, page = origin
    data = _export(client, asset, page, page["overrides"])
    assert chartbundle.SOURCE_STYLES_ID.encode() not in data
    _, back = _reimport(client, data)
    assert "source_overrides" not in back


def _note(data):
    root = ET.fromstring(data)
    (element,) = [e for e in root if e.get("id") == chartbundle.SOURCE_STYLES_ID]
    return root, element


def _break(text, how):
    value = json.loads(text)
    styles = value["overrides"]
    if how == "other scene":
        value["scene_digest"] = "0" * 64
    elif how == "extra key":
        value["file"] = "x"
    elif how == "extra field":
        styles[0]["file"] = "x"
    elif how == "duplicate entry":
        styles.append(dict(styles[0]))
    elif how == "too large":
        return text + " " * chartbundle.MAX_SOURCE_STYLES_BYTES
    elif how in ("not json", "[1]"):
        return how
    return json.dumps(value)


@pytest.mark.parametrize(
    "how",
    [
        "not json",
        "[1]",
        "other scene",
        "extra key",
        "extra field",
        "duplicate entry",
        "too large",
    ],
)
def test_a_note_that_cannot_be_trusted_is_ignored_whole(origin, how):
    client, asset, page = origin
    own = page["overrides"]
    root, element = _note(_export(client, asset, page, own, own))
    element.text = _break(element.text, how)
    _, back = _reimport(client, ET.tostring(root))
    assert "source_overrides" not in back and back["overrides"] == own


def test_an_entry_naming_an_object_the_figure_lacks_is_dropped_alone(origin):
    client, asset, page = origin
    own = page["overrides"]
    root, element = _note(_export(client, asset, page, own, own))
    value = json.loads(element.text)
    value["overrides"].insert(1, {"gid": "axes_9.lines_0", "prop": "color", "value": "#000000"})
    element.text = json.dumps(value)
    _, back = _reimport(client, ET.tostring(root))
    assert back["source_overrides"] == own and back["overrides"] == own


def test_two_notes_are_a_duplicate_id_and_the_picture_still_imports(origin):
    client, asset, page = origin
    own = page["overrides"]
    root, element = _note(_export(client, asset, page, own, own))
    root.append(element)
    response = client.post("/api/assets/import?name=two.svg", data=ET.tostring(root))
    assert response.status_code in (201, 415, 422), response.get_json()
    assert "source_overrides" not in (response.get_json().get("imported_chart") or {})


def test_a_file_cleaned_by_another_program_opens_with_the_same_picture(origin):
    client, asset, page = origin
    own = page["overrides"]
    data = _export(client, asset, page, own, own)
    root, element = _note(data)
    root.remove(element)
    kept, with_note = _reimport(client, data, "kept.svg")
    bare, without = _reimport(client, ET.tostring(root), "bare.svg")
    assert "source_overrides" not in without and without["overrides"] == with_note["overrides"]
    values = [
        _values(_render(client, back["chart"], back["overrides"], file=name)["manifest"])
        for name, back in ((kept, with_note), (bare, without))
    ]
    assert values[0] == values[1]


def test_the_note_names_appearance_only(origin, tmp_path):
    client, asset, page = origin
    own = page["overrides"]
    _, element = _note(_export(client, asset, page, own, own))
    value = json.loads(element.text)
    assert set(value) == {"scene_digest", "overrides"}
    assert {key for entry in value["overrides"] for key in entry} == {"gid", "prop", "value"}
    for leak in (".opju", ".svg", "Iris", str(tmp_path), "/Users", "/Volumes"):
        assert leak not in element.text


def test_the_inspector_route_reports_the_source_styles(origin):
    client, asset, page = origin
    own = page["overrides"]
    again, _ = _reimport(client, _export(client, asset, page, own, own))
    inventory = client.get("/api/svg/chart/inspect", query_string={"id": again})
    assert inventory.status_code == 200, inventory.get_json()
    assert inventory.get_json()["restored_source_overrides"] == own
