"""Shared requests for the Origin HTTP tests, using the real project and renderer."""

from itertools import zip_longest
from pathlib import Path


def as_drawn_sample(top, bottom, *, family="Arial"):
    """A Viewer key height restated for the face the legend is drawn in.

    The official Viewer exports these keys in its default Segoe UI (1.33 em
    line), and a key follows that line. Origin 2027 drawing the same pages in
    Arial makes it shorter about the same centre, as we do.
    """
    from matplotlib import font_manager

    from tavotto.engine import chartmanifest

    face = font_manager.findfont(font_manager.FontProperties(family=family))
    scale = sum(chartmanifest.line_metrics((str(face), 0))) / 1.33
    centre, half = (top + bottom) / 2, (bottom - top) / 2 * scale
    return centre - half, centre + half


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
