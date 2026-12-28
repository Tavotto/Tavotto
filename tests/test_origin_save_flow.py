"""A refused save lets go of the project at once."""

import gc
import weakref

import pytest

from tavotto.engine import saveflow


class _Project:
    pass


class _Writer:
    PAGE_FAILED = "page_failed"
    PAGE_FAILED_RENDER = "page_failed_render"

    def __init__(self, plan):
        self._plan = plan

    def open(self, original):
        project = _Project()
        self.opened = weakref.ref(project)
        return project

    def new_edits(self):
        return None

    def page_of(self, body):
        return "Graph1"

    def plan(self, host, body, project):
        return self._plan()

    def is_plan(self, value):
        return False

    def refusal(self, host, exc):
        return saveflow.SaveRefused("unavailable", 409, {})


def _suggestion():
    return saveflow.SaveRefused("suggestion", 409, {})


def _cannot_plan():
    raise ValueError("cannot be planned")


@pytest.mark.parametrize("plan, code", [(_suggestion, "suggestion"), (_cannot_plan, "unavailable")])
@pytest.mark.parametrize("batch", [False, True], ids=["one", "several"])
def test_a_refused_save_keeps_nothing_alive(monkeypatch, plan, code, batch):
    def broken(*args):
        raise ValueError("cannot be saved with notes either")

    monkeypatch.setattr(saveflow, "save_with_notes", broken)
    # A captured log record would hold the traceback, and with it the frame.
    monkeypatch.setattr(saveflow.LOG, "warning", lambda *args, **kwargs: None)
    monkeypatch.setattr(saveflow, "prompt_repeats", lambda *args: False)
    host = saveflow.Host(**{**dict.fromkeys(saveflow.Host.__dataclass_fields__), "wire": dict})
    writer = _Writer(plan)

    gc.disable()
    try:
        refused = saveflow.plan_copy(
            writer, [{"id": "a.svg"}], lambda: b"project", host, digest="d", batch=batch
        )
        assert writer.opened() is None
    finally:
        gc.enable()
    assert refused.code == ("page_failed" if batch else code)
