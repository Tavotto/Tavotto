"""An Origin page refused for several settings names all of them at once."""

import pytest

from tavotto.engine import originchart
from tavotto.engine.opju import OriginFormatError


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
