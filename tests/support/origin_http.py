"""Shared requests for the Origin HTTP tests, using the real project and renderer."""

from itertools import zip_longest
from pathlib import Path


def as_drawn_sample(top, bottom, *, family="Arial"):
    """A Viewer key height restated for the face the legend is drawn in.

    For keys with no Origin 2027 page to measure. The official Viewer draws
    them taller than we do in Arial; the ratio fits a 1.33 em line, so we
    infer it exported in its default Segoe UI (no file states the font). A key
    follows that line, about the same centre.
    """
    from matplotlib import font_manager

    from tavotto.engine import chartmanifest

    face = font_manager.findfont(font_manager.FontProperties(family=family))
    scale = sum(chartmanifest.line_metrics((str(face), 0))) / 1.33
    centre, half = (top + bottom) / 2, (bottom - top) / 2 * scale
    return centre - half, centre + half


def on_reference_page(root, *ys):
    """SVG ordinates in pixels of Origin 2027's Arial export of the page, 1600 wide."""
    width = float(root.get("viewBox").split()[2])
    return [y * 1600 / width for y in ys]


def read_without_sample_drawing(monkeypatch):
    """Make the importer read like releases before it stated how keys are painted.

    A test that stores a panel "as an older release did" runs today's reader, so
    the panel would otherwise carry fields that no older panel has.
    """
    from tavotto.engine import originchart

    read = originchart.import_selected_page

    def former(*args, **kwargs):
        result = read(*args, **kwargs)
        for legend in result[1]["binding"].get("legend", ()):
            for field in ("sample_ink", "row_offset", "sample_box"):
                legend.pop(field, None)
        return result

    monkeypatch.setattr(originchart, "import_selected_page", former)


def import_origin_page(client, name, data, *, statuses=(201,)):
    response = client.post(f"/api/assets/import?name={name}", data=data)
    assert response.status_code in statuses, response.get_json()
    asset = response.get_json()
    return asset["id"], asset["imported_chart"]


def post_origin_copy(client, asset_id, page, *, chart, patches, render):
    """Submit exactly the displayed revision. Each test checks its own response."""
    return client.post(
        "/api/assets/origin-copy",
        json={
            "id": asset_id,
            "origin_source": page["origin_source"],
            "chart": chart,
            "patches": patches,
            "chart_revision": render["chart_revision"],
        },
    )


def read_origin_copy(result):
    return (Path(result["export_dir"]) / result["file"]).read_bytes()


def worksheet_tsv(columns, *, pad=False):
    """Send columns in displayed order. Only pad known unequal worksheet ranges."""
    rows = (
        zip_longest(*columns.values(), fillvalue="") if pad else zip(*columns.values(), strict=True)
    )
    return "\n".join(["\t".join(columns), *("\t".join(map(str, row)) for row in rows)])


def post_origin_binding(client, asset_id, chart, **changes):
    """Rebind the original scene. Each case checks the response, including rejections."""
    return client.post(
        "/api/svg/chart/bind",
        json=dict(
            file=asset_id,
            existing_chart=chart,
            scene_digest=chart["model"]["scene_digest"],
            **changes,
        ),
    )


def noted_origin_copy(response, *expected):
    """A copy saved with some changes listed instead of refused.

    ``expected`` are (gid, prop, reason) entries that must be among them. The file
    is removed, so a later "nothing else was published" check still holds.
    """
    assert response.status_code == 201, response.get_json()
    receipt = response.get_json()
    listed = {(e["gid"], e["prop"], e["reason"]) for e in receipt.get("not_saved", [])}
    assert set(expected) <= listed, receipt.get("not_saved")
    Path(receipt["export_dir"], receipt["file"]).unlink()
    return receipt


def shared_tick_widths(response, **expected):
    """The tick widths a save asks to preview after an axis line changed.

    Origin draws automatic ticks with the axis line's pen, so the saved ticks
    change with the line. ``expected`` maps ``x`` / ``x_minor`` / ``y`` … to points.
    """
    assert response.status_code == 409, response.get_json()
    body = response.get_json()
    assert body["code"] == "origin_copy_scale_tick_width"
    patches = body["params"]["patches"]
    shown = {
        p["gid"].removeprefix("axes_0.").removesuffix("ticks")
        + ("_minor" if p["prop"] == "minor_width" else ""): p["value"]
        for p in patches
    }
    assert shown == expected, shown
    return patches


def untouched_origin_copy(response, source):
    """Nothing the user changed, so the copy published is the original, byte for byte."""
    assert response.status_code == 201, response.get_json()
    receipt = response.get_json()
    assert "not_saved" not in receipt, receipt["not_saved"]
    path = Path(receipt["export_dir"], receipt["file"])
    assert path.read_bytes() == source
    path.unlink()


def assert_saved_or_listed(hot, base, cold, not_saved, spelled=()):
    """Every value a reopened copy reports is the previewed one, or the project's and listed.

    ``base`` is the untouched project, ``hot`` the preview that was saved and ``cold``
    the reopened copy. A redrawn object is listed by name, so its picture may differ.
    ``spelled`` names settings a project stores in another form, which the caller checks.
    Returns what is listed, as (gid, prop, reason).
    """

    def values(view):
        return {
            (element["gid"], field["prop"]): field["value"]
            for element in view["manifest"]["elements"]
            for field in element["editable"]
            if "value" in field
        }

    listed = {(entry["gid"], entry["prop"]) for entry in not_saved}
    wanted, original, saved = values(hot), values(base), values(cold)
    assert saved.keys() == wanted.keys()
    for key, value in saved.items():
        if value == wanted[key] or key in spelled:
            continue
        assert key in listed, (key, "differs but is not listed", wanted[key], value)
        assert value == original[key], (key, "is neither wanted nor original", value)
    return sorted((entry["gid"], entry["prop"], entry["reason"]) for entry in not_saved)
