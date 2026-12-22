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


def test_exclusive_write_refuses_without_the_cross_process_lock(tmp_path, monkeypatch):
    from tavotto.engine import layoutsession

    def unavailable(path, deadline):
        raise layoutsession.SessionStateUnavailable("no file locks here")

    monkeypatch.setattr(layoutsession, "acquire_file_lock", unavailable)
    with pytest.raises(config.ConfigBusy):
        rruntime.remember(tmp_path / "proj", "a.R", "/x/Rscript", None)
    assert not config.config_path().exists()
    config.set_project_settings(str(tmp_path / "proj"), {"k": 1})  # 普通写照旧可用
    assert config.project_settings(str(tmp_path / "proj")) == {"k": 1}


def test_remember_refuses_to_replace_a_value_the_caller_has_not_seen(tmp_path):
    project = tmp_path / "proj"
    rruntime.remember(project, "a.R", "/one/Rscript", None)
    with pytest.raises(rruntime.Changed) as info:
        rruntime.remember(project, "a.R", "/two/Rscript", None, expected=None)
    assert info.value.current == {"rscript": "/one/Rscript"}
    assert rruntime.remembered(project, "a.R") == {"rscript": "/one/Rscript"}
