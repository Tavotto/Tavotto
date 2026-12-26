"""斜排的类目刻度字按真 Origin 2027 量到的锚点摆。"""

import re
from pathlib import Path

import pytest

from test_chart_native_api import _render, project as _native_project

project = _native_project
SAMPLE = Path(__file__).parent / "fixtures/origin/originlab/RngLabelsHisto.opju"


def test_a_diagonal_label_hangs_where_origin_puts_it(project):
    client = project[0]
    response = client.post("/api/assets/import?name=labels.opju", data=SAMPLE.read_bytes())
    assert response.status_code == 201, response.get_json()
    file, opened = response.get_json()["id"], response.get_json()["imported_chart"]
    svg = _render(client, opened["chart"], opened["overrides"], file=file)["svg"]
    anchor = re.search(r'x="([\d.]+)" y="([\d.]+)" transform="rotate\(-60 [^>]*>&lt;=16<', svg)
    # 1600 px 宽的 Origin 导出上偏差不到 1 px
    assert [float(value) for value in anchor.groups()] == pytest.approx([97.99, 328.71], abs=0.3)
