"""早先存下的图，照当时的画法重开。"""

import re
import sys
from pathlib import Path

import pytest

from tavotto import app, chartbundle, chartdoc
from tavotto.engine import chartprofile
from test_chart_native_api import _render, project as _native_project

project = _native_project
FIXTURES = Path(__file__).parent / "fixtures"
# 由页面文字还按原样画 ``\\$`` 时的代码（3129a72fdd）导出：Origin 的 BoxHist，
# 把第一段页面文字改成了 ``Cost \\$5 and \\$x\\$``。
SAVED = FIXTURES / "chart_literal_dollar/boxhist.svg"
WORDS = [r"Cost \$5 and \$x\$"]


def _words(svg: str) -> list[str]:
    return re.findall(r">([^<]*Cost[^<]*)<", svg)


@pytest.mark.skipif(
    sys.platform != "darwin", reason="存档的文字排版随系统字体，这份在 macOS 上导出"
)
def test_a_panel_saved_by_the_old_code_opens_again(project):
    client, data = project[0], SAVED.read_bytes()
    if chartbundle.extract_chart(data).model["engine"] != chartdoc.engine_identity():
        pytest.skip("装着的 matplotlib / numpy 与导出这份存档时不同，按设计不能逐字节重放")
    asset = client.post("/api/assets/import?name=saved.svg", data=data).get_json()
    assert asset.get("imported_chart"), asset
    opened = asset["imported_chart"]
    again = _render(client, opened["chart"], opened["overrides"], file=asset["id"])["svg"]
    assert _words(again) == WORDS


def test_a_panel_drawn_with_the_backslash_opens_again(project, monkeypatch):
    # 各系统上都能做的同一件事：按旧画法现存一张，再按现在的代码打开。
    client = project[0]
    source = FIXTURES / "origin/originlab/BoxHist.opju"
    response = client.post("/api/assets/import?name=box.opju", data=source.read_bytes())
    file, opened = response.get_json()["id"], response.get_json()["imported_chart"]
    chart = opened["chart"]
    edit = {"gid": "fig.texts_0", "prop": "text", "value": r"Cost \$5 and \$x\$"}
    patches = [*opened["overrides"], edit]
    producer = app._chart_scaffold_via_worker
    with monkeypatch.context() as former, app.app.test_request_context():
        former.setattr(
            app,
            "_chart_scaffold_via_worker",
            lambda *args, **kwargs: producer(
                *args, **{**kwargs, "former_looks": ["literal_dollars"]}
            ),
        )
        saved = app._render_chart_snapshot(
            file, chart, render_profile=chartprofile.NATIVE_PROFILE, overrides=patches
        )
    visible = saved.svg.decode()
    assert _words(visible) == WORDS
    assert _words(_render(client, chart, patches, file=file)["svg"]) != WORDS
    data = chartbundle.embed_chart(
        saved.svg,
        saved.source_svg,
        chart,
        render_profile=chartprofile.NATIVE_PROFILE,
        overrides=patches,
    )
    asset = client.post("/api/assets/import?name=saved.svg", data=data).get_json()
    assert asset.get("imported_chart"), asset
    assert _render(client, chart, patches, file=asset["id"])["svg"] == visible
