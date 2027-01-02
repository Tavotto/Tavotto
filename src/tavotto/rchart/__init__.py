"""Shared units, refusals and literals for the R chart-document adapter."""

from __future__ import annotations

import json
from itertools import pairwise

TOLERANCE_PT = 0.5


class Refusal(ValueError):
    """The figure or the edit cannot be expressed: a stable code and its parameters.

    The words the user reads are chosen from the code by whoever shows them.
    """

    local_only: dict[str, str] | None = None

    def __init__(self, reason_code: str, **params):
        super().__init__(reason_code, params)
        self.reason_code, self.params = reason_code, params


def _need(condition, code, **params):
    if not condition:
        raise Refusal(code, **params)


def _diff(reason_code: str, **params) -> dict:
    """One way the redrawn picture differs from R's."""
    return dict(code=reason_code, **params)


def _literal(value) -> str:
    return "NULL" if value is None else json.dumps(value, ensure_ascii=False)


def _interleaved(rows) -> bool:
    """Whether the built row order differs from painting one level at a time."""
    return any(a["level"] > b["level"] for a, b in pairwise(rows))
