"""不画刻度线的轴，类目字也按 Origin 量到的位置摆（分组热图）。"""

import re
from pathlib import Path

import pytest

from test_chart_native_api import _render, project as _native_project

project = _native_project
SAMPLE = Path(__file__).parent / "fixtures/origin/originlab/HeatmapGroup.opju"


def test_labels_on_an_axis_without_tick_marks_keep_the_arm_space(project):
    client = project[0]
    response = client.post("/api/assets/import?name=heat.opju", data=SAMPLE.read_bytes())
    assert response.status_code == 201, response.get_json()
    file, opened = response.get_json()["id"], response.get_json()["imported_chart"]
    svg = _render(client, opened["chart"], opened["overrides"], file=file)["svg"]
    anchors = {
        name: [
            float(v) for v in re.search(rf'x="([\d.]+)" y="([\d.]+)"[^>]*>{name}<', svg).groups()
        ]
        for name in ("ki_1", "ss_1")
    }
    # 与 1600 px 宽的 Origin 2027 导出相比，两处字框都在 1 px 以内
    assert anchors["ki_1"] == pytest.approx([110.93, 400.85], abs=0.3)
    assert anchors["ss_1"] == pytest.approx([74.5, 70.15], abs=0.3)
