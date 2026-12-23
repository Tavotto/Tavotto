"""`tavotto_health(diagnostics=summary|bundle)`（ADR 0248 第 11 期）：只出严格脱敏那一份、只在本机。

金丝雀：脚本打印的数据行与报错里引用的单元格值——发送包的日志尾巴会带它们，这条路上一处都不许出现。
"""

import hashlib
import json
import logging
import socket
import sys
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "codex-plugin" / "mcp"))

from tavotto.engine import config, diagdetail, diagnostics, pool  # noqa: E402
from tavotto_mcp import bridge  # noqa: E402
from test_mcp_server import _body, _call, _clean_sessions  # noqa: E402, F401
from test_mcp_zero_onboarding import _srv  # noqa: E402

PRINTED = "CANARY_PRINTED_ROW_7731"
CELL = "CANARY_CELL_VALUE_9042"


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "secret_thesis_project"
    root.mkdir()
    monkeypatch.setenv(bridge.ROOTS_ENV, str(tmp_path))
    bridge.reset_root_authority()

    # 渲染进程日志：脚本自己打印的数据行 + 引用了单元格值的报错
    worker_dir = pool.ENGINE_CACHE / f"{pool.cache_digest(root)}-diagtest"
    worker_dir.mkdir(parents=True, exist_ok=True)
    (worker_dir / "worker.log").write_text(
        f"   patient  value\n0  {PRINTED}  12.5\n"
        "Traceback (most recent call last):\n"
        '  File "/x/plot.py", line 3, in <module>\n'
        f"ValueError: could not convert string to float: '{CELL}'\n",
        encoding="utf-8",
    )
    # 应用日志（出门版）：同样两个值当日志参数与异常文字进来
    log_path = config.data_dir() / "cache" / diagnostics.EXPORT_LOG_NAME
    log_path.parent.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(log_path, encoding="utf-8")
    handler.setFormatter(diagnostics.ExportLogFormatter())
    log = logging.getLogger("tavotto.diagtest")
    log.addHandler(handler)
    try:
        log.error("渲染失败: %s", PRINTED)
        try:
            raise ValueError(CELL)
        except ValueError:
            log.exception("脚本出错")
    finally:
        log.removeHandler(handler)
        handler.close()

    def forbidden(*a, **k):
        raise AssertionError("诊断导出不许走发送包那条路、不许联网、不许探测 AI CLI")

    monkeypatch.setattr(diagdetail, "collect", forbidden)
    monkeypatch.setattr(diagnostics, "_fresh_ai_capabilities", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    yield root
    bridge.reset_root_authority()
    (worker_dir / "worker.log").unlink()
    log_path.unlink()


def _diag(mode, **extra):
    out = _call("tavotto_health", {"diagnostics": mode, **extra})
    assert not out.get("isError"), out
    return out, _body(out)["diagnostics"]


def _assert_clean(blob: str):
    assert PRINTED not in blob and CELL not in blob
    assert "secret_thesis_project" not in blob


def test_summary_is_strict_and_local(project):
    out, diag = _diag("summary", project_path=str(project))
    assert diag["project_included"] and diag["sent"] is False and not diag["truncated"]
    # 现场确实进了报告（否则下面的「不含」是空话）
    assert "Traceback (most recent call last)" in diag["text"] and "ValueError" in diag["text"]
    assert "渲染失败" in diag["text"]
    assert "ai_probe: skipped" in diag["text"]
    _assert_clean(json.dumps(out, ensure_ascii=False))


def test_bundle_saved_in_data_dir_without_content_in_reply(project):
    out, diag = _diag("bundle", project_path=str(project))
    path = Path(diag["path"])
    assert path.parent == config.data_dir() / "diagnostics"
    assert not path.is_relative_to(project)
    data = path.read_bytes()
    assert (diag["size"], diag["sha256"]) == (len(data), hashlib.sha256(data).hexdigest())
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        assert [e["name"] for e in diag["entries"]] == names
        assert not [n for n in names if n.startswith(("detail-", "optional-"))]
        report = z.read("report.json").decode("utf-8")
        assert "ValueError" in report
        assert json.loads(z.read("manifest.json"))["contains_detail"] is False
        for name in names:
            _assert_clean(z.read(name).decode("utf-8"))
    reply = json.dumps(out, ensure_ascii=False)
    _assert_clean(reply)
    assert "Traceback" not in reply and set(diag) == {
        "mode",
        "project_included",
        "sent",
        "path",
        "entries",
        "size",
        "sha256",
    }
    _, again = _diag("bundle", project_path=str(project))
    assert again["path"] != diag["path"] and path.read_bytes() == data  # 不覆盖旧包


def test_without_project_and_bad_arguments(project, tmp_path):
    _, diag = _diag("summary")
    assert diag["project_included"] is False and "project.open: False" in diag["text"]
    for args, code in (
        ({"diagnostics": "send"}, "bad_arguments"),
        ({"diagnostics": "summary", "project_path": str(tmp_path / "nope")}, "not_found"),
    ):
        out = _call("tavotto_health", args)
        assert out["isError"] and _body(out)["code"] == code


def test_inferred_project_is_checked_against_current_roots(project, tmp_path, monkeypatch):
    monkeypatch.setitem(bridge._SESSIONS, "s1", SimpleNamespace(project=str(project)))
    _, diag = _diag("summary")
    assert diag["project_included"] and "Traceback (most recent call last)" in diag["text"]

    other = tmp_path / "other_workspace"
    other.mkdir()
    monkeypatch.setenv(bridge.ROOTS_ENV, str(other))  # 宿主换了工作区根，会话还在账本里
    bridge.reset_root_authority()
    _, diag = _diag("summary")
    assert diag["project_included"] is False
    assert "project.open: False" in diag["text"]


def test_old_engine_keeps_health_without_the_params(monkeypatch):
    def props():
        tools = _srv().dispatch("tools/list", {})["tools"]
        return next(t for t in tools if t["name"] == "tavotto_health")["inputSchema"]["properties"]

    assert {"diagnostics", "project_path"} <= set(props())
    real = bridge._optional_engine
    monkeypatch.setattr(
        bridge, "_optional_engine", lambda n: None if n == "diagreport" else real(n)
    )
    assert set(props()) == {"probe_worker", "probe_kernel"}
    out = _call("tavotto_health", {})
    assert not out.get("isError") and _body(out)["engine"]["available"]
    out = _call("tavotto_health", {"diagnostics": "summary"})
    assert out["isError"] and _body(out)["code"] == "diagnostics_export_unavailable"


@pytest.mark.parametrize("available", [True, False])
def test_the_bundle_reply_names_every_way_to_send_it(monkeypatch, available):
    from tavotto_mcp import bridge, server

    monkeypatch.setattr(bridge, "feedback_available", lambda: available)
    out = {"mode": "bundle", "path": "p.zip", "size": 1, "sha256": "0", "entries": []}
    text = "\n".join(server._diagnostics_lines(out))  # noqa: SLF001
    assert "联系作者" in text and ("tavotto_feedback" in text) is available
