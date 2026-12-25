"""工程没指定字体、负号写法时，按 Origin 自己的默认排版。"""

import re
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from tavotto.engine import chartmodel, chartprofile, originchart, svgchart

FIXTURES = Path(__file__).parent / "fixtures" / "origin" / "originlab"
ENGINE = dict(tavotto="test", matplotlib="test", numpy="test")


def _draw(chart, source, edits):
    view = list(map(float, ET.fromstring(source).get("viewBox").split()))
    return svgchart.scaffold_fragment(
        chart["model"],
        dict(view_box=view, w_pt=view[2], h_pt=view[3]),
        patches=edits,
        legend=chart["binding"].get("legend", []),
        render_profile=chartprofile.NATIVE_PROFILE,
    )


@pytest.mark.parametrize(
    ("sample", "long_minus"),
    [("Climate.opju", False), ("LogLog.opju", False), ("EnergyDiagram.opju", True)],
)
def test_imported_text_uses_the_application_font(sample, long_minus):
    source, chart, edits, _ = originchart.import_page((FIXTURES / sample).read_bytes(), ENGINE)
    assert chart["model"]["default_fontfamily"] == "Arial"
    assert chart["model"]["long_minus"] is long_minus
    chartmodel.validate_model(chart["model"])
    fragment = _draw(chart, source, edits)["fragment"].decode()
    # 工程写了字体的照旧；没写的从 Arial 起，DejaVu 只做缺字回退。
    chains = re.findall(r"font(?:-family)?: (?:[^;\"]*?px )?('[^;\"]+)", fragment)
    assert chains and not any(chain.startswith("'DejaVu") for chain in chains), set(chains)
    # EnergyDiagram 整页都写了 Times New Roman。
    assert long_minus or any(chain.startswith("'Arial'") for chain in chains)
    if not long_minus:
        assert "−" not in fragment


def test_saved_charts_without_the_fields_keep_their_drawing():
    source, chart, edits, _ = originchart.import_page(
        (FIXTURES / "Climate.opju").read_bytes(), ENGINE
    )
    model = dict(chart["model"])
    del model["default_fontfamily"], model["long_minus"]
    fragment = _draw({**chart, "model": model}, source, edits)["fragment"].decode()
    assert "−" in fragment
