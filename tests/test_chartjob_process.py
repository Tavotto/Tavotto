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
from tavotto.engine import pool, rlocate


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


# ---- 跑用户脚本的进程 --------------------------------------------------------

# 再起一个孙进程（脚本里的 system()），两个都写下自己的号然后一直不结束
_STUCK = (
    "import os, subprocess, sys, time\n"
    "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)'])\n"
    "open(sys.argv[1] + '.part', 'w').write(f'{os.getpid()} {child.pid}')\n"
    "os.replace(sys.argv[1] + '.part', sys.argv[1])\n"
    "time.sleep(600)\n"
)


def _gone(pids: list[int]) -> bool:
    return _until(lambda: not any(_alive(p) for p in pids))


@pytest.mark.skipif(os.name == "nt", reason="os.kill(pid, 0) 在 Windows 上会结束进程")
@pytest.mark.parametrize("ending", ["pass", "os.kill(os.getpid(), signal.SIGKILL)"])
def test_a_script_still_running_ends_with_the_application(tmp_path, ending):
    """后台核对线程正等着一个死循环脚本时应用退出或崩溃。"""
    pids = tmp_path / "pids"
    program = tmp_path / "app.py"
    program.write_text(
        "import os, signal, sys, time\n"
        "from tavotto import chartjob\n"
        f"argv = [sys.executable, '-c', {_STUCK!r}, {str(pids)!r}]\n"
        "chartjob.submit('doc', lambda: chartjob.run_owned(argv, timeout=600, env=dict(os.environ)))\n"
        f"while not os.path.exists({str(pids)!r}):\n"
        "    time.sleep(0.05)\n"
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
    assert _gone([int(x) for x in pids.read_text(encoding="utf-8").split()])


@pytest.mark.skipif(os.name == "nt", reason="os.kill(pid, 0) 在 Windows 上会结束进程")
def test_a_cancelled_check_ends_its_script_at_once(tmp_path):
    pids = tmp_path / "pids"
    argv = [sys.executable, "-c", _STUCK, str(pids)]
    job = chartjob.submit(
        str(tmp_path / "doc"),
        lambda: chartjob.run_owned(argv, timeout=600, env=dict(os.environ)),
    )
    assert _until(pids.exists)
    chartjob.forget(str(tmp_path / "doc"))
    assert chartjob.status(job["seq"])["state"] == "superseded"
    assert _gone([int(x) for x in pids.read_text(encoding="utf-8").split()])
    # 后台线程没有被它拖住：下一次核对照常出结论
    after = chartjob.submit(str(tmp_path / "next"), lambda: {"state": "ok"})
    assert chartjob.status(after["seq"], wait=10)["state"] == "ok"


@pytest.mark.skipif(os.name == "nt", reason="os.kill(pid, 0) 在 Windows 上会结束进程")
def test_a_script_past_its_time_ends_with_everything_it_started(tmp_path):
    pids = tmp_path / "pids"
    argv = [sys.executable, "-c", _STUCK, str(pids)]
    with pytest.raises(subprocess.TimeoutExpired):
        chartjob.run_owned(argv, timeout=5, env=dict(os.environ))
    assert _gone([int(x) for x in pids.read_text(encoding="utf-8").split()])


def test_a_script_that_finishes_answers_as_before(tmp_path):
    said = "import sys; print('out'); print('err', file=sys.stderr); sys.exit(3)"
    done = chartjob.run_owned([sys.executable, "-c", said], timeout=60, env=dict(os.environ))
    assert (done.returncode, done.stdout.strip(), done.stderr.strip()) == (3, "out", "err")


@pytest.mark.skipif(os.name == "nt", reason="os.kill(pid, 0) 在 Windows 上会结束进程")
@pytest.mark.skipif(not rlocate.find_rscript(), reason="没有 R")
def test_a_hanging_r_script_ends_with_the_application(tmp_path):
    script = tmp_path / "stuck.R"
    pid = tmp_path / "pid"
    script.write_text(
        'writeLines(as.character(Sys.getpid()), "pid.part")\n'
        'invisible(file.rename("pid.part", "pid"))\nrepeat Sys.sleep(1)\n',
        encoding="utf-8",
    )
    program = tmp_path / "app.py"
    program.write_text(
        "import os, threading, time\n"
        "from pathlib import Path\n"
        "from tavotto import chartdoc_r\n"
        f"threading.Thread(target=chartdoc_r._run, args=(Path({str(script)!r}), "
        f"Path({str(tmp_path)!r})), daemon=True).start()\n"
        f"while not os.path.exists({str(pid)!r}):\n"
        "    time.sleep(0.05)\n",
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
    assert done.returncode == 0, done.stderr
    assert _gone([int(pid.read_text(encoding="utf-8"))])
