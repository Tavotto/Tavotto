"""请求超时的取证（#2775）：现场要看得出走到哪一步、动没动，而超时本身照常抛出。"""

import http.server
import subprocess
import sys
import threading
import time
import types

import pytest

from support import stalls
from support.foundation_app import RunningApp


@pytest.fixture
def stalled(tmp_path, monkeypatch):
    """一个收了请求就不回的服务、一个带子进程的「服务进程」和一份写到一半的 R 工作目录。"""
    monkeypatch.setattr(stalls, "WAITING_S", (0.1,))
    monkeypatch.setattr(stalls, "AFTER_S", (0, 0))
    release = threading.Event()

    class Silent(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/api/slow":
                release.wait(60)
            time.sleep(0.5)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *_args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Silent)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    parent = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import subprocess, sys\n"
            "child = subprocess.Popen([sys.executable, '-c', 'input()'], stdin=subprocess.PIPE)\n"
            "print(child.pid, flush=True)\n"
            "input()\n"
            "child.communicate(b'\\n')\n",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        encoding="utf-8",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        child = int(parent.stdout.readline())
        replay = tmp_path / "data" / "cache" / "ggplot-source" / "replay-abc"
        (replay / "r-runtime" / "bin").mkdir(parents=True)
        (replay / "request.json").write_text("{}", encoding="utf-8")
        log = tmp_path / "server.log"
        log.write_text("旧的一行\n最后一行\n", encoding="utf-8")
        app = RunningApp(f"http://127.0.0.1:{server.server_port}", {}, parent, log, tmp_path)
        yield types.SimpleNamespace(app=app, child=child, log=log)
    finally:
        release.set()
        parent.communicate("\n", timeout=30)
        server.shutdown()
        server.server_close()
        thread.join(30)


def test_a_timed_out_request_reports_where_the_service_is_and_still_fails(stalled, capsys):
    with pytest.raises(TimeoutError):
        stalled.app.call("/api/slow", timeout=3)
    out = capsys.readouterr().out
    assert "/api/slow" in out and out.count("-- 超时后") == 2
    waiting, after = out.split("-- 超时后", 1)
    for moment in (waiting, after):
        assert "replay-abc/" in moment and f"pid={stalled.child} " in moment
    assert "-- 等待中，第 0.1 秒" in waiting
    assert "replay-abc/" in out and "request.json" in out and "r-runtime  1 项" in out
    assert f"pid={stalled.app.proc.pid} " in out
    # 不核它的父 pid：Windows 的 venv python 是个启动器，中间还隔着一层真正的解释器。
    assert f"pid={stalled.child} " in out
    assert "cpu=?" not in out
    assert "最后一行" in out and "取不到" not in out

    with pytest.raises(TimeoutError):
        stalled.app.call("/api/slow", timeout=3)
    assert capsys.readouterr().out == "", "同一个实例只取证一次"


def test_a_failed_collection_never_hides_the_timeout(stalled, capsys, monkeypatch):
    def broken():
        raise OSError("ps is gone")

    monkeypatch.setattr(stalls, "_processes", broken)
    stalled.log.unlink()
    with pytest.raises(TimeoutError):
        stalled.app.call("/api/slow", timeout=3)
    out = capsys.readouterr().out
    assert "ps is gone" in out and "FileNotFoundError" in out and "replay-abc/" in out


def test_an_answered_request_prints_nothing(stalled, capsys):
    assert stalled.app.call("/api/late", timeout=30) == (200, {})
    assert capsys.readouterr().out == ""
