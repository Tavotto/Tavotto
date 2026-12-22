"""导出作业的兜底码 `export_failed` 必须在日志里留下异常类型与回溯（一份反馈包：原图导出连失败三次，
包里只剩一个不说原因的错误码）。诊断包那份日志只出类型与帧行，异常原文不出门。"""

from __future__ import annotations

import logging

from tavotto.engine import diagnostics, exportjob, exportreq

_ORIGINAL = {
    "scope": "original",
    "filename": "fig",
    "formats": ["pdf"],
    "original": {"figure_id": "p1.pdf", "w_mm": 70.6, "h_mm": 52.9, "source_kind": "vector"},
}

_SECRET = "private-user-text-7f3a"


def _records(caplog):
    return [r for r in caplog.records if r.name == exportjob.LOG.name]


def test_an_unclassified_export_failure_is_logged_with_its_traceback(tmp_path, caplog):
    job = exportjob.prepare(_ORIGINAL, tmp_path / "out")

    def produce(job, tmp_dir):
        raise KeyError(_SECRET)

    with caplog.at_level(logging.WARNING, logger=exportjob.LOG.name):
        payload = exportjob.run(job, produce)
    assert job.error_code == "export_failed", payload
    (rec,) = _records(caplog)
    assert rec.exc_info and isinstance(rec.exc_info[1], KeyError)
    assert "source" in rec.getMessage()
    # 诊断包那份：模板与异常类型在，原文不在
    line = diagnostics.ExportLogFormatter().format(rec)
    assert "KeyError" in line and "未分类失败" in line
    assert _SECRET not in line


def test_classified_failures_do_not_add_a_log_line(tmp_path, caplog):
    job = exportjob.prepare(_ORIGINAL, tmp_path / "out")

    def produce(job, tmp_dir):
        raise exportreq.ExportRequestError("export_render_failed", "x", {"id": "fig"})

    with caplog.at_level(logging.WARNING, logger=exportjob.LOG.name):
        exportjob.run(job, produce, classify_error=lambda exc: None)
    assert job.error_code == "export_render_failed"
    assert _records(caplog) == []

    job = exportjob.prepare(_ORIGINAL, tmp_path / "out2")

    def produce2(job, tmp_dir):
        raise RuntimeError("backend gone")

    with caplog.at_level(logging.WARNING, logger=exportjob.LOG.name):
        exportjob.run(job, produce2, classify_error=lambda exc: ("backend_unavailable", {}))
    assert job.error_code == "backend_unavailable"
    assert _records(caplog) == []
