"""早先存下的图，照当时的画法重开。"""

import re
from pathlib import Path

from test_chart_native_api import _render, project as _native_project

project = _native_project
# 由页面文字还按原样画 ``\$`` 时的代码（3129a72fdd）导出：Origin 的 BoxHist，
# 把第一段页面文字改成了 ``Cost \$5 and \$x\$``。
SAVED = Path(__file__).parent / "fixtures/chart_literal_dollar/boxhist.svg"


def test_a_panel_whose_page_text_shows_a_backslash_opens_again(project):
    client = project[0]
    data = SAVED.read_bytes()
    asset = client.post("/api/assets/import?name=saved.svg", data=data).get_json()
    assert asset.get("imported_chart"), asset
    opened = asset["imported_chart"]
    again = _render(client, opened["chart"], opened["overrides"], file=asset["id"])["svg"]
    words = re.findall(r">([^<]*Cost[^<]*)<", again)
    assert words == [r"Cost \$5 and \$x\$"]
