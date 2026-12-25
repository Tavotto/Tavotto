"""工程里只存整数磅的刻度字号：改成小数时先给出取整预览，接受后能存回。"""

from pathlib import Path

import pytest

from support.origin_http import import_origin_page, post_origin_copy
from tavotto.engine import originaxisstyle, origintext
from test_chart_native_api import _render, project as _native_project

project = _native_project
FIXTURES = Path(__file__).parent / "fixtures" / "origin" / "originlab"


@pytest.mark.parametrize("sample", ["CircularRadar", "pColormapLine"])
def test_fractional_tick_font_is_offered_as_whole_points(project, sample):
    client, _ = project
    data = (FIXTURES / (sample + ".opju")).read_bytes()
    file, page = import_origin_page(client, sample + ".opju", data)
    chart = page["chart"]
    patches = [*page["overrides"], dict(gid="axes_0.xticks", prop="fontsize", value=27.5)]

    def save():
        hot = _render(client, chart, patches, file=file)
        return post_origin_copy(client, file, page, chart=chart, patches=patches, render=hot)

    preview = save()
    assert preview.status_code == 409 and preview.json["code"] == "origin_copy_axis_font"
    assert preview.json["params"]["patches"] == [
        dict(gid="axes_0.xticks", prop="fontsize", value=28)
    ]
    patches[-1] = preview.json["params"]["patches"][0]
    saved = save()
    assert saved.status_code == 201, saved.json


def test_an_unscaled_layer_does_not_bind_the_default_face_on_its_own():
    size = dict(gid="axes_0.xticks", prop="fontsize", value=22)
    face = dict(gid="axes_0.xticks", prop="fontfamily", value=origintext.INHERITED_FAMILY)
    fields = {("axes_0.xticks", "fontsize"): ((0, 0), 21, "integer_points")}
    # 存档里没绑默认字体、字号也没动：不该多出任何改动
    assert originaxisstyle.scaled_font_preview(fields, [size, face], [size], [size]) == []
