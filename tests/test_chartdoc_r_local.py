"""R messages remain local even when a failed save is checked in the background."""

import json
import logging

import pytest

from tavotto import chartdoc, chartdoc_r
from tests.test_chartdoc_r import (
    _ok,
    _renderer as _renderer,
    pytestmark as pytestmark,
)
from tests.test_chartdoc_r_scripts import _FILL, _SCRIPT
from tests.test_diagnostics_log_privacy import (
    _bundle_texts,
    client as client,
    wired_logging as wired_logging,
)

_MESSAGE = "找不到这一列\n只供本机查看"


def _only_local(result, code, caplog):
    assert result["reason"] == result["code"] == code
    assert result["params"] == (
        {"why": "r_script_failed"} if code == "r_copy_not_reopenable" else {}
    )
    assert result["local_only"] == {"message": _MESSAGE}
    public = {k: v for k, v in result.items() if k != "local_only"}
    assert "找不到这一列" not in json.dumps(public, ensure_ascii=False) + caplog.text


def test_script_error_separates_the_r_condition_from_other_output(
    tmp_path, caplog, wired_logging, client
):
    project = tmp_path / "project"
    project.mkdir()
    source = project / "LocalOnlySource.R"
    original = (
        'cat("PrivateOutput\\n")\nmessage("PrivateNote")\nwarning("PrivateWarning")\n'
        'stop("找不到这一列\\n只供本机查看")\n'
    ).encode()
    source.write_bytes(original)
    logging.getLogger("tavotto").warning("R local message test control")
    answer = chartdoc.open_source(source, project / "doc.json")
    assert not answer["ok"]
    _only_local(answer, "r_script_failed", caplog)
    assert set(project.iterdir()) == {source} and source.read_bytes() == original
    with pytest.raises(chartdoc_r.Refusal) as caught:
        chartdoc_r.draft(source)
    assert caught.value.args == ("r_script_failed", {})
    assert "找不到这一列" not in str(caught.value) + repr(caught.value) + caplog.text
    raw = (wired_logging / "app.log").read_text("utf-8")
    bundle = _bundle_texts(client)
    for log in (raw, bundle["app.log"]):
        assert "R local message test control" in log
    for text in (raw, caplog.text, *bundle.values()):
        for private in (
            source.stem,
            "找不到这一列",
            "PrivateOutput",
            "PrivateNote",
            "PrivateWarning",
        ):
            assert private not in text


def test_failed_copy_reopen_keeps_r_error_local_until_the_next_edit(tmp_path, monkeypatch, caplog):
    project = tmp_path / "project"
    project.mkdir()
    source, copy = project / "plot.R", project / "copy.R"
    doc, edited = project / "doc.json", project / "edited.json"
    original = (_SCRIPT + "print(p)\n").encode()
    source.write_bytes(original)
    _ok(chartdoc.open_source(source, doc))
    check = chartdoc._check_copy

    def broken(document, adapter, staged, home):
        # Force the actual second R open to fail, after the first draw succeeded.
        staged.write_text('stop("找不到这一列\\n只供本机查看")\n', encoding="utf-8")
        check(document, adapter, staged, home)

    monkeypatch.setattr(chartdoc, "_check_copy", broken)
    result = _ok(chartdoc.edit(doc, [_FILL], edited))
    seq = result["copy"]["seq"]
    status = chartdoc.copy_status(seq, wait=120)
    assert status["state"] == "refused"
    _only_local(status, "r_copy_not_reopenable", caplog)
    saved = chartdoc.write_copy(edited, copy)
    assert not saved["ok"] and not copy.exists()
    _only_local(saved, "r_copy_not_reopenable", caplog)
    assert status["records"] == saved["records"]
    assert source.read_bytes() == original
    assert "找不到这一列" not in edited.read_text("utf-8") + doc.read_text("utf-8")
    reset = _ok(chartdoc.reset(edited, _FILL["object"], edited))
    assert chartdoc.copy_status(reset["copy"]["seq"], wait=120)["state"] == "ok"
    expired = chartdoc.copy_status(seq)
    assert expired["state"] == "superseded" and "local_only" not in expired
    assert set(project.iterdir()) == {source, doc, edited}
