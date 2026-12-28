"""A suggestion Origin asks again ends in a noted copy, for every code that asks."""

import pytest

from tavotto.engine import originsave, saveflow
from test_origin_refusal_codes import (
    CONFIRM,
    EDITS,
    REFUSED,
    _asks_for,
    _assert_only_the_refused_change_is_missing,
)
from test_origin_soft_save import IRIS, _page, _patch, _shown, project

__all__ = ["project"]


def _ask_first(monkeypatch, code, params):
    plan = originsave._plan_origin_page

    def asking(host, body, pages):
        if _asks_for(body.get("patches", [])) or _asks_for(body.get("patches", []), "#123456"):
            return originsave.SaveRefused(code, 409, params)
        return plan(host, body, pages)

    monkeypatch.setattr(originsave, "_plan_origin_page", asking)
    monkeypatch.setattr(saveflow, "PROMPTS", {})


@pytest.mark.parametrize("code", sorted(CONFIRM))
def test_a_suggestion_that_is_asked_again_ends_in_a_noted_copy(project, monkeypatch, code):  # noqa: F811
    client, _ = project
    page = _page(client, IRIS, "iris.opju")
    body, _ = _shown(client, page, EDITS)
    _ask_first(monkeypatch, code, {"patches": [_patch(*REFUSED, "#123456")]})
    first = client.post("/api/assets/origin-copy", json=body)
    assert (first.status_code, first.get_json()["code"]) == (409, code)
    body, _ = _shown(client, page, [*EDITS, *first.get_json()["params"]["patches"]])
    _assert_only_the_refused_change_is_missing(
        client, client.post("/api/assets/origin-copy", json=body)
    )
