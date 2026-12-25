"""An Origin page refused for several settings names all of them at once."""

from pathlib import Path

import pytest

from tavotto.engine import originchart, originmatrix
from tavotto.engine.opju import OriginFormatError

ENGINE = {"tavotto": "test", "matplotlib": "test", "numpy": "test"}


def test_recognised_settings_are_reported_together():
    @originchart._listing_refusals
    def read(*, refusals):
        refusals.append(OriginFormatError("first", code="origin_key_frame"))
        refusals.append(OriginFormatError("second", code="origin_image_transparency"))
        refusals.append(OriginFormatError("first", code="origin_key_frame"))
        return "page"

    with pytest.raises(OriginFormatError) as error:
        read()
    assert error.value.codes == ("origin_key_frame", "origin_image_transparency")
    assert str(error.value) == "first; second"


def test_a_page_without_them_is_returned():
    assert originchart._listing_refusals(lambda *, refusals: "page")() == "page"


def test_a_transparent_heatmap_opens_once_the_transparency_is_reset(monkeypatch):
    """The message tells people to reset it, so a reset must really be enough."""
    raw = (Path(__file__).parent / "fixtures/origin/origin104/heatmap-alpha.opju").read_bytes()
    with pytest.raises(OriginFormatError) as error:
        originchart.import_page(raw, ENGINE, page="Heat50")
    assert error.value.codes == ("origin_heatmap_transparency",)

    read = originmatrix.read_matrix_cells

    def reset(data, plot, *args, **kwargs):
        header = bytearray(plot[0])
        assert header[originmatrix._TRANSPARENCY]
        header[originmatrix._TRANSPARENCY] = 0
        return read(data, (bytes(header), *plot[1:]), *args, **kwargs)

    monkeypatch.setattr(originmatrix, "read_matrix_cells", reset)
    originchart.import_page(raw, ENGINE, page="Heat50")
