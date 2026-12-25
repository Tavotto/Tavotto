"""冒烟脚本的受控退出判据：看进程怎么退的，不看关闭请求的回应读没读到（#2634）。"""

from __future__ import annotations

import http.client
import importlib.util
import subprocess
import sys
import urllib.error
from pathlib import Path

import pytest

SMOKE_PY = Path(__file__).resolve().parents[1] / "scripts" / "smoke_app.py"


@pytest.fixture
def smoke():
    spec = importlib.util.spec_from_file_location("_smoke_app_controlled_exit", SMOKE_PY)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def child():
    procs: list[subprocess.Popen] = []

    def start(code: str) -> subprocess.Popen:
        proc = subprocess.Popen([sys.executable, "-c", code])
        procs.append(proc)
        return proc

    yield start
    for proc in procs:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=30)


def _reply(monkeypatch, smoke, error: Exception | None) -> None:
    def post(url, payload, timeout=30):
        if error is not None:
            raise error
        return {"ok": True}

    monkeypatch.setattr(smoke, "_post", post)


@pytest.mark.parametrize(
    "error",
    [
        None,
        ConnectionResetError("reset"),
        urllib.error.URLError(ConnectionAbortedError("aborted")),
        http.client.RemoteDisconnected("closed"),
        http.client.IncompleteRead(b""),
    ],
    ids=["replied", "reset", "aborted", "disconnected", "truncated"],
)
def test_own_exit_counts_even_when_the_reply_is_lost(monkeypatch, smoke, child, error):
    _reply(monkeypatch, smoke, error)
    proc = child("import time; time.sleep(0.5)")
    assert smoke._controlled_exit(proc, "http://127.0.0.1:1", wait_s=60) is True


@pytest.mark.parametrize("error", [None, ConnectionResetError("reset")], ids=["replied", "reset"])
def test_process_that_never_exits_still_fails(monkeypatch, smoke, child, error):
    _reply(monkeypatch, smoke, error)
    proc = child("import time; time.sleep(120)")
    assert smoke._controlled_exit(proc, "http://127.0.0.1:1", wait_s=0.5) is False
    assert proc.poll() is None  # 只下结论，不在这里硬停


def test_nonzero_exit_still_fails(monkeypatch, smoke, child):
    _reply(monkeypatch, smoke, ConnectionResetError("reset"))
    proc = child("raise SystemExit(3)")
    assert smoke._controlled_exit(proc, "http://127.0.0.1:1", wait_s=60) is False
