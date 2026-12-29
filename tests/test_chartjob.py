"""后台核对的状态：总有结论，过期的不当现行的报。"""

from __future__ import annotations

import threading

from tavotto import chartjob


def test_nothing_to_check_is_said_at_once():
    said = chartjob.submit("a")
    assert said["state"] == "ok" and chartjob.status(said["seq"]) == said


def test_a_newer_edit_makes_the_older_answer_stale_and_stops_it():
    started, go, stopped = threading.Event(), threading.Event(), []

    def slow():
        started.set()
        go.wait(30)
        try:
            chartjob.checkpoint()
        except chartjob.Superseded:
            stopped.append(True)
            raise
        return dict(state="ok")

    old = chartjob.submit("b", slow)
    assert old["state"] == "pending" and started.wait(30)
    new = chartjob.submit("b", lambda: dict(state="refused", code="x"))
    assert chartjob.status(old["seq"])["state"] == "superseded"
    go.set()
    said = chartjob.status(new["seq"], wait=30)
    assert (said["state"], said["code"], stopped) == ("refused", "x", [True])
    assert chartjob.status(old["seq"])["state"] == "superseded"


def test_an_answer_already_given_goes_stale_too():
    old = chartjob.submit("c", lambda: dict(state="ok"))
    assert chartjob.status(old["seq"], wait=30)["state"] == "ok"
    chartjob.submit("c")
    assert chartjob.status(old["seq"])["state"] == "superseded"


def test_a_check_that_breaks_ends_as_failed():
    def broken():
        raise RuntimeError("no")

    said = chartjob.status(chartjob.submit("d", broken)["seq"], wait=30)
    assert (said["state"], said["code"]) == ("failed", "chart_copy_check_failed")


def test_a_check_that_takes_too_long_ends_as_timed_out(monkeypatch):
    go = threading.Event()
    monkeypatch.setattr(chartjob, "DEADLINE_S", 0.2)

    def slow():
        go.wait(30)
        return dict(state="ok")

    seq = chartjob.submit("e", slow)["seq"]
    said = chartjob.status(seq, wait=30)
    assert (said["state"], said["code"]) == ("failed", "chart_copy_check_timeout")
    go.set()
    chartjob.status(chartjob.submit("e-after", lambda: dict(state="ok"))["seq"], wait=30)
    assert chartjob.status(seq)["code"] == "chart_copy_check_timeout"  # the late answer is dropped


def test_an_unknown_number_is_said_to_be_unknown():
    assert chartjob.status(10**9)["state"] == "unknown"


def test_another_documents_edit_leaves_this_answer_alone():
    one = chartjob.submit("one", lambda: dict(state="ok"))
    two = chartjob.submit("two", lambda: dict(state="ok"))
    assert [chartjob.status(s["seq"], wait=30)["state"] for s in (one, two)] == ["ok", "ok"]


def test_an_edit_into_another_file_replaces_the_answer_for_the_one_it_read():
    first = chartjob.submit("f", lambda: dict(state="ok"))
    chartjob.submit("g", came_from="f")
    assert chartjob.status(first["seq"])["state"] == "superseded"


def test_a_document_opened_over_drops_its_answer():
    said = chartjob.submit("h")
    chartjob.forget("h")
    assert chartjob.status(said["seq"])["state"] == "superseded"
