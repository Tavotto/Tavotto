"""Shared requests for the Origin HTTP tests, using the real project and renderer."""

from itertools import zip_longest
from pathlib import Path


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
