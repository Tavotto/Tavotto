"""`scripts/novice_walk.py` 的口径（不起后端、不起浏览器、不调模型）。

两条要守：任务话里不许透露界面上的叫法（透露了就测不出「找不到入口」）；没跑起来、没跑到的任务不许算成做成。
"""

from __future__ import annotations

import importlib.util
import json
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


def _net(t, path, status=200, method="POST"):
    return {"t": t * 1000, "path": path, "status": status, "method": method}


def test_metrics_count_machine_facts_not_model_clicks():
    t0 = 1000.0
    net = [
        _net(1010, "/api/engine/preparation-sessions/:id/actions"),
        _net(1012, "/api/engine/render", status=500),
        _net(1030, "/api/engine/render"),
        _net(1050, "/api/engine/render"),
    ]
    attempts = [
        {
            "run": 1,
            "seq": 1,
            "profile": "safe",
            "outcome": "blocked",
            "code": "safe_file_operation_blocked",
            "changed": [],
        },
        {
            "run": 1,
            "seq": 2,
            "profile": "native",
            "outcome": "succeeded",
            "code": "",
            "changed": ["profile"],
        },
    ]
    log = [
        {"dialogs": ["找到 12 个绘图脚本"]},
        {"dialogs": ["找到 12 个绘图脚本"]},
        {"dialogs": []},
        {"dialogs": ["连接一个 AI"]},
    ]
    m = nw.metrics(t0, net, attempts, log)
    assert m["first_figure_s"] == 30.0
    assert m["run_to_figure_s"] == 20.0  # 从认领动作算起，不含之前的模型思考
    assert (m["render_ok"], m["render_failed"], m["prep_actions"]) == (2, 1, 1)
    assert (m["executions"], m["native"], m["fallbacks"]) == (2, 1, 1)
    assert m["blocked_codes"] == ["safe_file_operation_blocked"]
    assert m["dialogs"] == ["找到 12 个绘图脚本", "连接一个 AI"]


def test_run_to_figure_starts_at_the_last_action_before_the_figure():
    # 点运行 → 被问 → 模型想了 60 秒才作答 → 出图：等待只算作答之后那 5 秒
    net = [
        _net(10, "/api/engine/preparation-sessions/:id/actions"),
        _net(75, "/api/engine/preparation-sessions/:id/actions"),
        _net(80, "/api/engine/render"),
        _net(200, "/api/engine/preparation-sessions/:id/actions"),
    ]
    assert nw.metrics(0.0, net, [], [])["run_to_figure_s"] == 5.0


def test_figures_from_add_selected_and_data_figure_paths_count():
    # 「添加所选图」：准备会话跑完后取运行时图，不经过 /api/engine/render；数据出图：候选缩略图
    net = [
        _net(5, "/api/engine/preparation-sessions/:id/actions"),
        _net(8, "/api/runtime/preview"),  # POST 是登记，不算出图
        _net(9, "/api/figure-preview"),  # 整页快照，不算出图
        _net(10, "/api/runtime/preview", method="GET"),
        _net(20, "/api/ai/data-figure/thumbnail/:id", method="GET"),
        _net(21, "/api/ai/data-figure/thumbnail/:id", status=422, method="GET"),
    ]
    m = nw.metrics(0.0, net, [], [])
    assert m["first_figure_s"] == 10.0 and m["run_to_figure_s"] == 5.0
    assert (m["render_ok"], m["render_failed"]) == (2, 1)
    assert m["figure_via"] == ["data_figure", "runtime"]


def test_metrics_without_any_figure_say_so():
    m = nw.metrics(0.0, [], [], [])
    assert m["first_figure_s"] is None and m["run_to_figure_s"] is None and m["executions"] == 0


def test_regression_needs_two_consecutive_worse_nights(tmp_path):
    def night(name, execs):
        d = tmp_path / name
        d.mkdir()
        (d / "results.json").write_text(
            json.dumps(
                [
                    {
                        "id": "write-then-read",
                        "metrics": {
                            "executions": execs,
                            "fallbacks": 0,
                            "run_to_figure_s": 5,
                            "render_ok": 1,
                        },
                    }
                ]
            ),
            encoding="utf-8",
        )

    night("20261201-060000", 1)
    night("20261202-060000", 2)
    out = tmp_path / "20261203-060000"
    out.mkdir()
    rows = [
        {
            "id": "write-then-read",
            "metrics": {"executions": 3, "fallbacks": 0, "run_to_figure_s": 5, "render_ok": 1},
        }
    ]
    nights = nw.previous_nights(out)
    assert [n["write-then-read"]["executions"] for n in nights] == [2, 1]
    assert nw.regressions(rows, nights) == ["write-then-read：脚本执行次数 2→3"]
    # 只差一晚（上一晚没比再上一晚差）不报
    flat = [{"write-then-read": {"executions": 2}}, {"write-then-read": {"executions": 2}}]
    assert nw.regressions(rows, flat) == []


def test_small_timing_jitter_is_not_a_regression():
    assert nw._worse({"run_to_figure_s": 9}, {"run_to_figure_s": 4}) == []
    assert nw._worse({"run_to_figure_s": 40}, {"run_to_figure_s": 12}) == ["点运行到出图 12s→40s"]


def test_task_files_stay_out_of_the_shared_kit():
    shared = set(nw.bw._load_generate().STATIC_SCRIPTS)
    for tid, files in nw.TASK_FILES.items():
        assert tid in nw.TASKS
        assert not shared & {Path(p).name for p in files}
        for rel, text in files.items():
            if rel.endswith(".py"):
                compile(text, rel, "exec")


def test_exports_are_kept_out_of_the_isolated_directory(tmp_path):
    """导出文件只写在随任务删掉的隔离环境里；留存只认任务期间新出现、路径带 export 的文件，不动判定。"""
    project = tmp_path / "project"
    (project / "tavottofile" / "export").mkdir(parents=True)
    (project / "bars.py").write_text("x", encoding="utf-8")
    old = project / "tavottofile" / "export" / "old.pdf"
    old.write_bytes(b"old")
    before = nw.snapshot_files(project)
    (project / "tavottofile" / "export" / "bars.pdf").write_bytes(b"%PDF")
    (project / "tavottofile" / "export" / "bars.png").write_bytes(b"png")
    (project / "growth_curve.pdf").write_bytes(b"script output, not an export")
    dest = tmp_path / "out" / "exports" / "edit-and-export"
    kept = nw.keep_exports(project, before, dest)
    assert sorted(a["name"] for a in kept) == ["bars.pdf", "bars.png"]
    assert (dest / "bars.pdf").read_bytes() == b"%PDF"
    assert (
        next(a for a in kept if a["name"] == "bars.pdf")["path"]
        == "exports/edit-and-export/bars.pdf"
    )
    assert nw.keep_exports(project, nw.snapshot_files(project), dest) == []
