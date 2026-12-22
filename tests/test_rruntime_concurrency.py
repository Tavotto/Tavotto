"""「记住的 R」跨进程写（ADR 0248 第 8 期）：桌面与插件的 MCP 进程写的是同一份 `config.json`。

判据的主语：**另一个进程**在本进程「读到配置、还没落盘」这一刻做写入——它必须等这次事务结束，最后两边的改动都在盘上。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from tavotto.engine import config, rruntime

SRC = Path(__file__).resolve().parent.parent / "src"

CHILD = """
import pathlib, sys
from tavotto.engine import rruntime
project, ready = sys.argv[1], pathlib.Path(sys.argv[2])
ready.write_text("")
rruntime.remember(project, "child.R", "/child/Rscript", None)
"""


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("TAVOTTO_CONFIG_DIR", str(tmp_path / "cfg"))


def test_a_second_process_waits_for_the_first_write_and_neither_is_lost(tmp_path):
    project, ready = tmp_path / "proj", tmp_path / "ready"
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    child = None

    def change(settings: dict) -> dict:
        nonlocal child
        child = subprocess.Popen([sys.executable, "-c", CHILD, str(project), str(ready)], env=env)
        deadline = time.monotonic() + 60
        while not ready.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert ready.exists(), "子进程没起来"
        time.sleep(0.5)  # 没有跨进程锁时它在这里早写完了，随后被本进程的旧快照盖掉
        assert child.poll() is None, "另一个进程没有等锁"
        return {rruntime.SETTINGS_KEY: {"parent.R": {"rscript": "/parent/Rscript"}}}

    try:
        config.update_project_settings(str(project), change, exclusive=True)
        assert child.wait(60) == 0
    finally:
        if child is not None and child.poll() is None:
            child.kill()
            child.wait()
    assert rruntime.remembered(project, "parent.R") == {"rscript": "/parent/Rscript"}
    assert rruntime.remembered(project, "child.R") == {"rscript": "/child/Rscript"}


def test_exclusive_write_refuses_when_an_unlocked_writer_changed_the_file(tmp_path):
    """不认这把锁的旧版本在读与写之间改了文件：一个字节不写。"""
    project = str(tmp_path / "proj")
    theirs = {"projects": {}, "recent_projects": [{"path": "/theirs"}]}

    def change(settings: dict) -> dict:
        config.config_path().write_text(json.dumps(theirs), encoding="utf-8")
        return {rruntime.SETTINGS_KEY: {}}

    with pytest.raises(config.ConfigChanged):
        config.update_project_settings(project, change, exclusive=True)
    assert json.loads(config.config_path().read_text(encoding="utf-8")) == theirs


def test_without_file_locks_the_desktop_still_remembers_and_the_plugin_refuses(
    tmp_path, monkeypatch
):
    """配置目录在不支持文件锁的磁盘上：桌面（不给 `expected`）照旧记得住，插件（严格写）一个字节不写。"""
    from tavotto.engine import layoutsession

    def unavailable(path, deadline):
        raise layoutsession.SessionStateUnavailable("no file locks here")

    monkeypatch.setattr(layoutsession, "acquire_file_lock", unavailable)
    project = tmp_path / "proj"
    with pytest.raises(config.ConfigBusy):
        rruntime.remember(project, "a.R", "/plugin/Rscript", None, expected=None)
    assert not config.config_path().exists()
    rruntime.remember(project, "a.R", "/desktop/Rscript", None)
    assert rruntime.remembered(project, "a.R") == {"rscript": "/desktop/Rscript"}


HOLDER = """
import sys, time
from tavotto.engine import config, layoutsession
path = config.config_dir().resolve() / config.LOCK_FILENAME
fd = layoutsession.acquire_file_lock(path, time.monotonic() + 30)
print("held", flush=True)
sys.stdin.readline()
layoutsession.release_file_lock(fd)
"""


def test_reads_do_not_wait_for_a_lock_held_by_another_process(tmp_path):
    """读不拿跨进程锁（`config.json` 是原子替换）：别的进程占着锁时，桌面的每次请求不能跟着等。"""
    from tavotto.engine import layoutsession

    project = str(tmp_path / "proj")
    config.set_project_settings(project, {"k": 1})
    config.touch_recent(project)
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    holder = subprocess.Popen(
        [sys.executable, "-c", HOLDER],
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout.readline().strip() == "held"
        started = time.monotonic()
        assert config.project_settings(project) == {"k": 1}
        assert config.last_project() == project
        config.recent_projects()
        config.pinned_projects()
        config.view_scope(project)
        config.worker_python()
        config.ai_settings()
        config.ai_agent_settings()
        rruntime.remembered(project, "a.R")
        assert time.monotonic() - started < layoutsession.LOCK_TIMEOUT_S / 2
        assert holder.poll() is None  # 读的整个过程里锁确实被占着
    finally:
        holder.communicate("\n", timeout=30)


def test_remember_refuses_to_replace_a_value_the_caller_has_not_seen(tmp_path):
    project = tmp_path / "proj"
    rruntime.remember(project, "a.R", "/one/Rscript", None)
    with pytest.raises(rruntime.Changed) as info:
        rruntime.remember(project, "a.R", "/two/Rscript", None, expected=None)
    assert info.value.current == {"rscript": "/one/Rscript"}
    assert rruntime.remembered(project, "a.R") == {"rscript": "/one/Rscript"}
