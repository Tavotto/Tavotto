"""`trial.run_python(cancel=…)`：取消与超时走同一条收场路径（杀进程组 / 收尾 / 清理），返回 `status: "cancelled"`（与 `timeout` 可区分）。

判据的主语：**子进程是否真的没了**（按 PID / 进程组查）与返回结构，不是时长。同步靠文件标记与 `threading.Event`，不写依赖真实时长的断言；
不传 `cancel` 的行为由 `tests/test_fixtools.py` 等既有用例当回归网。杀进程的方式跟随超时路径（POSIX 杀进程组，Windows `proc.kill()`），测试跨平台。
"""

from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

import pytest

from tavotto.engine import ai_data_prepare as dp, ai_data_prepare_session as ps
from tavotto.engine.fixtools import trial
from test_ai_data_prepare import GOOD, NOTE, RAW, call, turn  # noqa: F401
from test_ai_data_prepare_session import SCOPE, Counting  # noqa: F401

SLEEPER = """\
import os, time
with open(os.path.join(os.environ["TMPDIR"], "started"), "w") as fh:
    fh.write(f"{os.getpid()} {os.getpgid(0) if hasattr(os, 'getpgid') else 0}")
time.sleep(600)
"""


def wait_for(path: Path, give_up: float = 120.0) -> str:
    """文件标记出现（同步点，不是时长断言；超过 `give_up` 视为测试环境坏了）。"""
    end = time.monotonic() + give_up
    while not path.exists() or not path.read_text():
        assert time.monotonic() < end, "子进程没有起来"
        time.sleep(0.02)
    return path.read_text()


def gone(pid: int) -> bool:
    if os.name == "nt":
        return True  # Windows 的进程存在性另在 Lab 验；返回结构与收尾路径同超时
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    return False


def test_cancel_ends_a_sleeping_script_through_the_timeout_path(tmp_path):
    ev, box = threading.Event(), {}
    with trial.scratch_dir("cancel-unit") as d:

        def go():
            box["res"] = trial.run_python(
                sys.executable, script=None, code=SLEEPER, timeout=600, trial_dir=d, cancel=ev
            )

        t = threading.Thread(target=go)
        t.start()
        pid, pgid = (int(x) for x in wait_for(d / "tmp" / "started").split())
        ev.set()
        t.join(120)
        assert not t.is_alive()
    res = box["res"]
    assert res["status"] == "cancelled" and res["status"] != "timeout"
    assert res["returncode"] is None and res["stdout"] == ""
    assert gone(pid)
    if os.name != "nt":
        with pytest.raises(ProcessLookupError):
            os.killpg(pgid, 0)  # 没有遗留进程组
    assert not d.exists(), "试跑目录照旧清掉"


def test_a_timeout_is_still_a_timeout_and_a_set_event_before_the_run_cancels_it(tmp_path):
    with trial.scratch_dir("cancel-unit") as d:
        res = trial.run_python(
            sys.executable, code="import time\ntime.sleep(60)\n", timeout=1, trial_dir=d,
            cancel=threading.Event(),
        )  # fmt: skip
    assert res["status"] == "timeout"
    ev = threading.Event()
    ev.set()
    with trial.scratch_dir("cancel-unit") as d:
        res = trial.run_python(
            sys.executable, code="print(1)\n", timeout=60, trial_dir=d, cancel=ev
        )
    assert res["status"] == "cancelled"


def test_without_cancel_a_normal_run_is_unchanged():
    with trial.scratch_dir("cancel-unit") as d:
        res = trial.run_python(sys.executable, code="print('hi')\n", timeout=60, trial_dir=d)
    assert res["status"] == "ok" and "hi" in res["stdout"]


# --------------------------------------------------------------------------- 会话层：check 的全量第一遍进行中取消
@pytest.fixture
def session_env(tmp_path, monkeypatch):
    import json  # noqa: F401

    from tavotto.engine import ai_history, ai_tasks, config

    monkeypatch.setenv("TAVOTTO_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    (tmp_path / "cfg").mkdir()
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(dp, "PREPARE_DIR", tmp_path / "cache" / "ai_prepare")
    monkeypatch.setitem(dp._PROBE_CACHE, sys.executable, NOTE)
    monkeypatch.setattr(ai_history, "DB_PATH", tmp_path / "hist.sqlite3")
    monkeypatch.setattr(
        config, "ai_settings", lambda: {"taf": {"enabled": True}, "data_figure": {"prepare": True}}
    )
    monkeypatch.setattr(ps, "default_python", lambda _r: sys.executable)
    ps.SESSIONS.reset_for_tests()
    root = tmp_path / "project"
    (root / "data").mkdir(parents=True)
    (root / "data" / "run1.log").write_text(RAW, encoding="utf-8", newline="")
    yield root
    ps.SESSIONS.reset_for_tests()
    ai_tasks.unregister(dp.TASK_TYPE)


def test_cancelling_during_the_full_check_run_kills_the_run_and_ends_the_session(
    session_env, monkeypatch
):
    root = session_env
    real, seen = trial.run_python, {"status": [], "trial_dirs": []}

    def watched(*a, **kw):
        d = kw["trial_dir"]
        seen["trial_dirs"].append(d)

        def watch():
            pid_text = wait_for(d / "tmp" / "started")
            seen["pid"] = int(pid_text.split()[0])
            ps.SESSIONS.cancel(
                next(iter(ps.SESSIONS._by_id)), SCOPE
            )  # 会话级取消（经 ai_tasks.cancel）

        threading.Thread(target=watch, daemon=True).start()
        out = real(*a, **kw)
        seen["status"].append(out["status"])
        return out

    monkeypatch.setattr(dp.trial, "run_python", watched)
    code = SLEEPER + GOOD
    job = ps.SESSIONS.start(
        scope=SCOPE,
        project_root=root,
        data_rel="data/run1.log",
        model=Counting(
            [turn(call("create_file", content=code)), turn(call("finish", summary="x"))]
        ),
        background=True,
    )
    job.thread.join(180)
    assert not job.thread.is_alive()
    p = ps.SESSIONS.public(job)
    assert p["state"] == "cancelled" and p["reason"] == "cancelled" and p["phase"] is None
    assert seen["status"] == ["cancelled"], "check 的全量第一遍被取消，没有再起第二遍"
    assert gone(seen["pid"])
    assert not list(dp.PREPARE_DIR.iterdir()) and not seen["trial_dirs"][0].exists()
