"""只开右侧刻度文字的叠加图层：还画不出来，导入时说明可能不完整。"""

from pathlib import Path

from tavotto.engine import originchart

SAMPLE = Path(__file__).parent / "fixtures/origin_far_labels/linked-right-y.opju"
ENGINE = {"tavotto": "test", "matplotlib": "test", "numpy": "test"}


def test_right_only_labels_are_reported():
    *_, omissions = originchart.import_page(SAMPLE.read_bytes(), ENGINE)
    assert "axis_format" in omissions
