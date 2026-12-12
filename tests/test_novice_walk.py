"""`scripts/novice_walk.py` 的口径（不起后端、不起浏览器、不调模型）。

两条要守：任务话里不许透露界面上的叫法（透露了就测不出「找不到入口」）；没跑起来、没跑到的任务不许算成做成。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
_spec = importlib.util.spec_from_file_location("novice_walk", ROOT / "scripts" / "novice_walk.py")
nw = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = nw
_spec.loader.exec_module(nw)

# 界面上的叫法与操作方法；加任务时撞上任何一个，就是把路告诉它了
UI_WORDS = (
    "按钮 点击 单击 双击 右键 快捷键 Shift Ctrl Cmd ⌘ 侧栏 标签页 菜单 "
    "一键排版 合并作图 分别作图 多选 素材 图内 属性 画布 助手 一键修复 稍后 打开并运行"
).split()


@pytest.mark.parametrize("tid", list(nw.TASKS))
def test_task_text_does_not_give_the_way_away(tid):
    task = nw.TASKS[tid][0]
    assert [w for w in UI_WORDS if w in task] == []


def test_report_does_not_count_unrun_tasks_as_done(tmp_path):
    rows = [{"id": "line-from-csv", "failure": "后端没起来"}]
    text = nw.report(tmp_path, "包", rows, SimpleNamespace(model="m", calls=0, tokens=0, cost=None))
    assert "做成 0 / 没做成 0 / 没跑起来 1" in text


def test_seed_comes_from_the_walkthrough_driver(monkeypatch):
    monkeypatch.setattr(nw, "SEED", {})
    monkeypatch.setattr(
        nw.subprocess, "run", lambda cmd, **_: SimpleNamespace(stdout='{"v":1}', cmd=cmd)
    )
    nw._load_seed()
    assert nw.SEED == {"tavotto.onboarding": '{"v":1}'}


def test_worker_logs_survive_the_isolated_directory(tmp_path):
    log = tmp_path / "work" / "data" / "cache" / "engine" / "s1" / "worker.log"
    log.parent.mkdir(parents=True)
    log.write_text("KeyError: '_items'", encoding="utf-8")
    nw.keep_worker_logs(tmp_path / "work", tmp_path / "kept.log")
    assert "KeyError: '_items'" in (tmp_path / "kept.log").read_text(encoding="utf-8")
