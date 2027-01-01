"""The border of pie and sunburst sectors belongs to the plot, so one pen covers them all."""

from pathlib import Path

import pytest

from support.origin_http import import_origin_page, post_origin_copy, read_origin_copy
from test_chart_native_api import _render, project as _native_project

project = _native_project
FIXTURES = Path(__file__).parent / "fixtures/origin/resaved"


def _sectors(client, file, panel):
    elements = _render(client, panel["chart"], panel["overrides"], file=file)["manifest"]
    return {
        element["gid"]: {field["prop"]: field.get("value") for field in element["editable"]}
        for element in elements["elements"]
        if element["gid"].startswith("axes_0.patches_")
    }


def _save(client, file, panel, gids, values):
    edits = [
        *panel["overrides"],
        *({"gid": gid, "prop": prop, "value": v} for gid in gids for prop, v in values.items()),
    ]
    hot = _render(client, panel["chart"], edits, file=file)
    saved = post_origin_copy(client, file, panel, chart=panel["chart"], patches=edits, render=hot)
    assert saved.status_code == 201, saved.get_json()
    return saved.get_json()


# 旭日图每一层各有一条绘图记录，边框要逐层都写上，读回时各层一致才打得开。
@pytest.mark.parametrize(
    ("name", "style"), [("PieCat", "--"), ("PieCat", ":"), ("PieCat", "-."), ("csunburst", "--")]
)
def test_a_border_set_on_every_sector_is_written(project, name, style):
    client, _ = project
    file, panel = import_origin_page(client, "a.opju", (FIXTURES / f"{name}.opju").read_bytes())
    gids = list(_sectors(client, file, panel))
    wanted = {"edgecolor": "#00aa00", "linewidth": 3.0, "linestyle": style}
    reply = _save(client, file, panel, gids, wanted)
    assert not reply.get("not_saved"), reply["not_saved"][:4]
    again, reopened = import_origin_page(client, "b.opju", read_origin_copy(reply))
    after = _sectors(client, again, reopened)
    assert len(after) == len(gids)
    pens = {(s["edgecolor"].lower(), s["linewidth"], s["linestyle"]) for s in after.values()}
    assert pens == {("#00aa00", 3.0, style)}


# 只改一个扇区的边框工程里记不下，必须列为没写进去，不能把整圈都改掉。
def test_a_border_set_on_one_sector_is_listed_as_unsaved(project):
    client, _ = project
    file, panel = import_origin_page(client, "a.opju", (FIXTURES / "PieCat.opju").read_bytes())
    first = next(iter(_sectors(client, file, panel)))
    reply = _save(client, file, panel, [first], {"linewidth": 3.0})
    assert (first, "linewidth") in {(i["gid"], i["prop"]) for i in reply["not_saved"]}
