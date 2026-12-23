"""Origin HTTP tests for worksheet captions, legends, page notes and tables."""

from __future__ import annotations

from pathlib import Path

from tavotto.engine import (
    origintext,
)
from test_chart_native_api import (
    _preview_on_white,
    project as _native_project,
)

project = _native_project


def test_native_iris_page_matches_independent_origin_export(project):
    """Compare the PNG from the regular OPJU import with OriginPro's published graph."""
    from PIL import Image, ImageChops, ImageFilter

    client, _ = project
    fixtures = Path(__file__).parent / "fixtures" / "origin"
    upload = client.post(
        "/api/assets/import?name=iris.opju", data=(fixtures / "iris.opju").read_bytes()
    )
    assert upload.status_code == 201, upload.get_json()
    asset = upload.get_json()
    panel = asset["imported_chart"]
    with Image.open(fixtures / "iris.png") as original:
        reference = original.convert("RGB")
    page = _preview_on_white(
        client, asset["id"], panel["chart"], panel["overrides"], width=reference.width
    )
    assert abs(page.height - reference.height * page.width / reference.width) <= 2
    rendered = page.resize(reference.size, Image.Resampling.NEAREST)

    # Isolate the last line of black ink below the plot from the numbered ticks.
    def title_top(image):
        strip = image.crop((540, 1200, 1330, image.height)).convert("L")
        bounds = strip.point(lambda value: 255 if value < 110 else 0).resize(
            (1, strip.height), Image.Resampling.BOX
        )
        rows = bounds.tobytes()
        bottom = max(i for i, ink in enumerate(rows) if ink)
        return 1201 + max(i for i in range(bottom) if not rows[i])

    # Vector backends on different platforms may select a metrically different face.
    assert abs(title_top(reference) - title_top(rendered)) <= 10

    def ink(image, colour):
        channels = ImageChops.difference(image, Image.new("RGB", image.size, colour)).split()
        delta = ImageChops.lighter(ImageChops.lighter(channels[0], channels[1]), channels[2])
        return delta.point(lambda value: 255 if value <= 2 else 0)

    # At the reference resolution allow two pixels of edge displacement. Check both
    # directions so adding marks or losing the filled interval can each fail the test.
    for label, colour in (
        ("confidence band", "#ECECD9"),
        ("regression", "#3F3F3F"),
        ("setosa", "#3B6EA8"),
        ("versicolor", "#C44E52"),
        ("virginica", "#4C9A6A"),
    ):
        original_mask, rendered_mask = (ink(image, colour) for image in (reference, rendered))
        for observed, expected in ((original_mask, rendered_mask), (rendered_mask, original_mask)):
            covered = ImageChops.darker(observed, expected.filter(ImageFilter.MaxFilter(5)))
            assert covered.histogram()[255] > 0.90 * observed.histogram()[255], label
        if label != "confidence band":
            # Each of these four keys has an independently positioned swatch in the legend.
            swatches = [
                mask.crop((1000, 815, 1160, 1135)).getbbox()
                for mask in (original_mask, rendered_mask)
            ]
            assert all(swatches), label
            for axis in (0, 1):
                centres = [(box[axis] + box[axis + 2]) / 2 for box in swatches]
                assert abs(centres[0] - centres[1]) <= 3, label


def test_scripted_notes_never_parse_literal_dollars_or_unrecognised_math():
    assert origintext.scripted_caption(r"$5 P\-(2)") is None
    assert origintext.scripted_caption(r"F\-(1) X\=(a,b)") is None
    assert origintext.scripted_caption(r"F\-(1) X\+(\i(a b))") is None
    assert origintext.native_script_edit(r"P$_{\mathrm{a+b}}$") is None
    assert origintext.native_script_edit(r"P$_{2}$ $x$") is None
    assert origintext.native_script_edit(r"A$_{\unknown{1}}$") is None
    assert origintext.scripted_caption(r"N\-(\i(Fe))").text == r"N$_{\mathit{Fe}}$"
    assert origintext.native_script_edit("P" * 8190 + "$_{2}$") is None
