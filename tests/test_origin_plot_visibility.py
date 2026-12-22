"""Shared helpers: open an Origin page and toggle element visibility."""

from pathlib import Path

from test_chart_native_api import _render, project as _native_project

project = _native_project
IRIS = Path(__file__).parent / "fixtures/origin/iris.opju"


def _open(client, raw, name, page=None):
    query = {"name": name + ".opju"}
    if page is not None:
        query["page"] = page
    response = client.post("/api/assets/import", query_string=query, data=raw)
    expected = (200, 201) if page is not None else (201,)
    assert response.status_code in expected, response.get_json()
    asset = response.get_json()
    panel = asset["imported_chart"]
    return dict(
        id=asset["id"],
        chart=panel["chart"],
        origin_source=panel["origin_source"],
        patches=panel["overrides"],
    )


def _view(client, panel):
    return _render(client, panel["chart"], panel["patches"], file=panel["id"])


def _toggle(panel, names, value):
    return {
        **panel,
        "patches": [
            *panel["patches"],
            *(
                dict(
                    gid=name if name.startswith("axes_") else "axes_0." + name,
                    prop="visible",
                    value=value,
                )
                for name in names
            ),
        ],
    }
