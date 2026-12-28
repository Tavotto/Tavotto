"""Which chart failures are the execution environment's, and which are the drawing's."""

import pytest

from tavotto.engine import pool


def _error(code, *, cause=None, chart_error=False):
    error = pool.WorkerError("x", code=code)
    if cause:
        error.__cause__ = pool.WorkerError("x", code=cause)
    if chart_error:
        error.extra = {"chart_error": True}
    return error


@pytest.mark.parametrize(
    "code",
    [
        "session_dead",
        "unknown_session",
        "spawn_failed",
        "protocol_mismatch",
        "workerd_dead",
        "workerd_unavailable",
    ],
)
def test_a_lost_environment_may_be_asked_again(code):
    assert pool.chart_execution_fault(_error(code)) == "lost"


@pytest.mark.parametrize(
    "error",
    [
        _error("worker_timeout"),
        _error("handshake_timeout"),
        _error("svg_scaffold_timeout", cause="worker_timeout"),
        _error("chart_engine_unavailable", cause="worker_timeout"),
    ],
    ids=["request", "handshake", "drawing", "probe"],
)
def test_a_timeout_is_told_apart(error):
    assert pool.chart_execution_fault(error) == "timeout"


@pytest.mark.parametrize(
    "error",
    [
        _error("bad_request"),
        _error("svg_resource_limit"),
        _error("svg_scaffold_invalid"),
        _error("chart_engine_unavailable"),
        _error("worker_build_timeout"),
        _error("preview_poisoned"),
        _error("session_dead", chart_error=True),
    ],
    ids=["request", "limit", "drawing", "engine", "build", "preview", "chart-error"],
)
def test_a_verdict_on_the_drawing_is_not_a_fault(error):
    assert pool.chart_execution_fault(error) == ""
