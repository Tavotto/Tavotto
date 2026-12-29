"""画图进程：闲置自己退出、意外退出能重起、应用退出或崩溃不留残余。"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tavotto import chartjob, chartrender
from tavotto.engine import pool


def _worker():
    """本进程固定画图目录上的那一个。"""
    home = pool._norm_dir(chartjob._folder.name)
    (found,) = [w for k, w in list(pool._workers.items()) if k[0] == home]
    return found


def _draw():
    with chartjob.project() as root:
        chartrender.engine_identity(root)


def _until(done, seconds: float = 30.0) -> bool:
    end = time.monotonic() + seconds
    while not done():
        if time.monotonic() > end:
            return False
        time.sleep(0.05)
    return True


def test_one_drawing_process_serves_every_drawing_and_leaves_when_idle(monkeypatch):
    monkeypatch.setattr(chartjob, "IDLE_S", 3600.0)
    _draw()
    first = _worker()
    _draw()
    assert _worker() is first and first.alive()
    monkeypatch.setattr(chartjob, "IDLE_S", 0.2)
    _draw()
    assert _until(lambda: not first.alive())
    monkeypatch.setattr(chartjob, "IDLE_S", 3600.0)
    _draw()  # 闲置关掉之后照常再起
    assert _worker() is not first and _worker().alive()


def test_it_is_not_closed_in_the_middle_of_a_drawing(monkeypatch):
    monkeypatch.setattr(chartjob, "IDLE_S", 3600.0)
    with chartjob.project() as root:
        chartrender.engine_identity(root)
        chartjob._close_if_idle()
        assert _worker().alive()


def test_an_unexpected_exit_is_followed_by_a_new_one(monkeypatch):
    monkeypatch.setattr(chartjob, "IDLE_S", 3600.0)
    _draw()
    first = _worker()
    first.proc.kill()
    first.proc.wait(30)
    _draw()
    assert _worker() is not first and _worker().alive()


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.mark.skipif(os.name == "nt", reason="os.kill(pid, 0) 在 Windows 上会结束进程")
@pytest.mark.parametrize("ending", ["pass", "os.kill(os.getpid(), signal.SIGKILL)"])
def test_no_drawing_process_outlives_the_application(tmp_path, ending):
    program = tmp_path / "app.py"
    program.write_text(
        "import os, signal\n"
        "from tavotto import chartjob, chartrender\n"
        "from tavotto.engine import pool\n"
        "with chartjob.project() as root:\n"
        "    chartrender.engine_identity(root)\n"
        "print('PID', *[w.proc.pid for w in pool._workers.values()], flush=True)\n"
        f"{ending}\n",
        encoding="utf-8",
    )
    done = subprocess.run(
        [sys.executable, str(program)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=180,
        env=dict(os.environ, PYTHONPATH=str(Path(chartjob.__file__).parents[1])),
    )
    assert done.returncode == (0 if ending == "pass" else -signal.SIGKILL), done.stderr
    (line,) = [x for x in done.stdout.splitlines() if x.startswith("PID")]
    pids = [int(x) for x in line.split()[1:]]
    assert pids and _until(lambda: not any(_alive(p) for p in pids)), pids
