"""``trim_to_limits`` 走整条编辑链：打开、改范围、撤销、导出 PDF；选中与命中按裁过的几何。"""

import functools
import json
from pathlib import Path

import pytest

from tavotto import chartdoc_matlab as cm, chartjob, chartrender, svgscene
from tavotto.engine import chartprofile

_FIXTURES = Path(__file__).parent / "fixtures" / "matlab_chart"


def _compose(folder, document, extra=()):
    scene = document["scene"]
    return chartrender.compose_declared(
        scene,
        document["chart"]["model"],
        document["chart"]["binding"],
        chartrender.source_frame(scene, svgscene.scene_inventory(scene)),
        chartprofile.NATIVE_PROFILE,
        [*document["overrides"], *extra],
        scaffold=functools.partial(chartrender.scaffold, folder),
    )


@pytest.mark.parametrize("name", ["bars_cut", "nan_dashes_cut"])
def test_open_change_limits_undo_and_export(name, tmp_path):
    case = json.loads((_FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    with chartjob.project() as folder:
        engine = chartrender.engine_identity(folder)
        document = cm.from_page(case["facts"], case["page"], engine)
        model = document["chart"]["model"]
        low, high = model["axes"][0]["ylim"]
        narrow = [{"gid": "axes_0", "prop": "ylim", "value": [low, low + (high - low) / 3]}]

        before, _ = _compose(folder, document)
        changed, result = _compose(folder, document, narrow)
        undone, _ = _compose(folder, document)
        assert changed != before
        assert undone == before

        elements = {e["gid"]: e for e in result["manifest"]["elements"]}
        frame = elements["axes_0"]["bbox"]
        trimmed = [e for e in elements.values() if e.get("role") in ("bar", "line", "bar_series")]
        assert trimmed
        for element in trimmed:
            x, y, w, h = element["bbox"]
            # 外扩不超过半个线宽加命中垫片
            assert y >= frame[1] - 0.02 and y + h <= frame[1] + frame[3] + 0.02, element["gid"]
            assert x >= frame[0] - 0.02 and x + w <= frame[0] + frame[2] + 0.02, element["gid"]
            if geometry := element.get("geometry"):
                clip = geometry["clip"]
                assert (
                    clip[1] >= frame[1] - 0.02 and clip[1] + clip[3] <= frame[1] + frame[3] + 0.02
                )

        width, height = case["facts"]["size"]
        cm.page_of(changed, width, height, tmp_path / "changed.pdf")
        sheet = tmp_path / "undone.pdf"  # 读出的页面记着文件位置，两次用同一处
        exported = cm.page_of(undone, width, height, sheet)
        assert exported == cm.page_of(before, width, height, sheet)
        tall = cm.page_of(changed, width, height, tmp_path / "again.pdf")
        top = min(y for s in exported["strokes"] for _, y in s["points"])
        for stroke in tall["strokes"]:  # 被裁掉的部分没有进 PDF
            assert min(y for _, y in stroke["points"]) >= top - 2
