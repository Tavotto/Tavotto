"""宿主整理数据的引擎侧（ADR 0248 第 7 期，`engine/preparehost`）。脚本真的在 `trial.run_python` 的受保护子进程里跑（本机 Python）。

判据的主语是**磁盘上的字节与父进程的事实**：项目文件夹在用户确认之前逐字节不变、原始数据永远不变、候选目录有没有留下、
交给宿主的回包里有什么、没有绝对路径。没有计时断言。
"""

from __future__ import annotations

import json
import os
import sys
import time

import pytest

from tavotto.engine import ai_data_prepare as dp, ai_data_prepare_session, config, preparehost

RAW = "time;temp\n0;20.5\n1;21.0\n2;bad\n"
GOOD = """\
import csv, json, sys
rows_in, out = 0, []
with open(sys.argv[1], encoding="utf-8") as fh:
    next(fh)
    for line in fh:
        rows_in += 1
        t, v = line.strip().split(";")
        try:
            out.append((float(t), float(v)))
        except ValueError:
            pass
with open(sys.argv[2], "w", encoding="utf-8", newline="") as fh:
    w = csv.writer(fh, lineterminator="\\n")
    w.writerow(["time_s", "temp_c"])
    w.writerows(out)
print(json.dumps({"rows_in": rows_in, "rows_out": len(out),
                  "dropped": [{"reason": "not a number", "count": rows_in - len(out)}]}))
"""


def _tree(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


@pytest.fixture
def proj(tmp_path, monkeypatch):
    root = (tmp_path / "proj").resolve()
    (root / "data").mkdir(parents=True)
    (root / "data" / "run.log").write_text(RAW, encoding="utf-8")
    monkeypatch.setattr(dp, "PREPARE_DIR", tmp_path / "prepare")
    monkeypatch.setattr(config, "ai_settings", lambda: {})
    monkeypatch.setattr(ai_data_prepare_session, "default_python", lambda root: sys.executable)
    preparehost.reset_for_tests()
    yield root
    preparehost.reset_for_tests()


def _dirs():
    return sorted(dp.PREPARE_DIR.iterdir()) if dp.PREPARE_DIR.is_dir() else []


def _start(proj, **kw):
    return preparehost.start(project_root=proj, data="data/run.log", **kw)


def _cont(proj, sid, content):
    return preparehost.continue_(project_root=proj, prepare_id=sid, content=content)


def _adopt(proj, sid, confirm):
    return preparehost.adopt(project_root=proj, prepare_id=sid, explicit_confirm=confirm)


def _code(fn):
    with pytest.raises((preparehost.PrepareHostError, dp.PrepareError)) as got:
        fn()
    return got.value.code


def test_start_returns_bounded_structure_facts_and_writes_nothing(proj):
    (proj / "data" / "t.csv").write_text(
        "a,b\n" + "".join(f"{i},{i}\n" for i in range(50)), encoding="utf-8"
    )
    before = _tree(proj)
    out = preparehost.start(project_root=proj, data="data/t.csv")
    assert out["status"] == "awaiting_script" and _tree(proj) == before
    assert out["data"]["rows"] == 50 and len(out["data"]["preview_rows"]) == 3
    assert [c["name"] for c in out["data"]["columns"]] == ["a", "b"]
    assert str(proj) not in json.dumps(out)
    assert os.path.expanduser("~") not in json.dumps(out)


def test_secret_shaped_cells_are_not_handed_to_the_host(proj):
    token = "ghp_" + "a1B2" * 9
    (proj / "data" / "s.csv").write_text(f"name,value\n{token},1\nb,2\n", encoding="utf-8")
    out = preparehost.start(project_root=proj, data="data/s.csv")
    assert out["data"]["preview_rows"] and token not in json.dumps(out)


def test_adopt_needs_a_preview_then_confirm_and_only_creates_new_files(proj):
    before = _tree(proj)
    out = _start(proj, content=GOOD)
    assert out["status"] == "ready", out
    sid = out["prepare_id"]
    assert out["table"]["columns"] == ["time_s", "temp_c"]
    assert out["table"]["dropped"] == [{"reason": "not a number", "count": 1}]
    assert _tree(proj) == before
    # 没看过预览就带 explicit_confirm：只回预览
    first = _adopt(proj, sid, True)
    assert first["status"] == "needs_confirmation" and first["executed"] is False
    assert _tree(proj) == before
    made = _adopt(proj, sid, True)
    assert made["status"] == "adopted"
    after = _tree(proj)
    assert set(after) - set(before) == set(first["adds"]) == {made["script"], made["table"]}
    assert {k: after[k] for k in before} == before  # 原始数据一个字节不动
    assert _dirs() == []
    assert _adopt(proj, sid, True)["script"] == made["script"]  # 重复确认不再建第二份
    assert _tree(proj) == after


def test_a_new_result_voids_the_earlier_preview(proj):
    sid = _start(proj, content=GOOD)["prepare_id"]
    _adopt(proj, sid, False)
    assert _cont(proj, sid, GOOD.replace("temp_c", "temp_celsius"))["status"] == "ready"
    again = _adopt(proj, sid, True)
    assert again["status"] == "needs_confirmation" and not (proj / "data/tavotto_figures").exists()


def test_a_name_taken_after_the_preview_check_is_not_swapped_for_another(proj, monkeypatch):
    """确认时摘要核过、写入前别的进程占了预览的名字：不改名写，回新预览。"""
    sid = _start(proj, content=GOOD)["prepare_id"]
    first = _adopt(proj, sid, False)
    taken = proj / first["adds"][0]
    real = dp.adopt

    def racing(*args, **kwargs):
        taken.parent.mkdir(exist_ok=True)
        taken.write_bytes(b"other process")
        return real(*args, **kwargs)

    monkeypatch.setattr(dp, "adopt", racing)
    again = _adopt(proj, sid, True)
    assert again["status"] == "needs_confirmation" and again["stale_preview"] is True
    assert set(again["adds"]).isdisjoint(first["adds"])
    assert sorted(taken.parent.iterdir()) == [taken] and taken.read_bytes() == b"other process"
    monkeypatch.setattr(dp, "adopt", real)
    made = _adopt(proj, sid, True)
    assert made["status"] == "adopted" and [made["script"], made["table"]] == again["adds"]


def test_the_script_runs_under_the_desktop_read_allow_list(proj, tmp_path):
    secret = tmp_path / "other.txt"
    secret.write_text("TOPSECRETVALUE", encoding="utf-8")
    peek = f"print(open({str(secret)!r}).read())\n" + GOOD
    out = _start(proj, content=peek)
    assert out["status"] == "needs_fix" and out["reason"] == "blocked_reads", out
    assert "TOPSECRETVALUE" not in json.dumps(out)


def test_failure_text_has_no_absolute_paths(proj):
    out = _start(proj, content="import sys\nraise ValueError(sys.argv[1])\n")
    assert out["status"] == "needs_fix" and out["reason"] == "run_failed"
    text = json.dumps(out)
    assert "ValueError" in text and "source/data/run.log" in text
    assert str(proj) not in text


def test_a_failed_revision_keeps_the_previous_result(proj):
    sid = _start(proj, content=GOOD)["prepare_id"]
    bad = _cont(proj, sid, "syntax error(")
    assert bad["status"] == "needs_fix" and bad["previous_result_kept"] is True
    assert preparehost.status(project_root=proj, prepare_id=sid)["status"] == "ready"
    assert len(_dirs()) == 1
    _adopt(proj, sid, False)
    assert _adopt(proj, sid, True)["status"] == "adopted"


def test_submissions_are_bounded(proj):
    sid = _start(proj)["prepare_id"]
    for _ in range(preparehost.MAX_SUBMISSIONS):
        out = _cont(proj, sid, "syntax error(")
    assert out["submissions_left"] == 0
    assert _code(lambda: _cont(proj, sid, GOOD)) == "prepare_attempts_exhausted"


def test_status_reports_no_submissions_left_once_the_time_budget_is_spent(proj):
    sid = _start(proj, content=GOOD)["prepare_id"]
    preparehost._OPEN[sid].wall_used = preparehost.WALL_S
    out = preparehost.status(project_root=proj, prepare_id=sid)
    assert out["status"] == "ready" and out["submissions_left"] == 0
    assert _code(lambda: _cont(proj, sid, GOOD)) == "prepare_attempts_exhausted"


@pytest.mark.parametrize(
    "content",
    ["", "   \n", "#" * (preparehost.SCRIPT_MAX_BYTES + 1), "\ud800"],
    ids=["empty", "blank", "oversized", "surrogate"],
)
def test_oversized_or_empty_scripts_are_refused_without_running(proj, content):
    sid = _start(proj)["prepare_id"]
    assert _code(lambda: _cont(proj, sid, content)) == "prepare_script_invalid"
    assert preparehost.status(project_root=proj, prepare_id=sid)["submissions_left"] == (
        preparehost.MAX_SUBMISSIONS
    )


def test_credential_files_and_paths_outside_the_project_are_refused(proj, tmp_path):
    (proj / ".env").write_text("A=1\n", encoding="utf-8")
    (tmp_path / "out.csv").write_text("a\n1\n", encoding="utf-8")
    for data in (".env", "../out.csv", str(tmp_path / "out.csv")):
        assert _code(lambda: preparehost.start(project_root=proj, data=data)) == (
            "prepare_source_invalid"
        )
    assert _dirs() == []


def test_discard_and_exit_remove_only_host_candidates(proj):
    desktop = dp.create_candidate(proj, "data/run.log", sys.executable)
    a = _start(proj, content=GOOD)["prepare_id"]
    b = _start(proj)["prepare_id"]
    assert len(_dirs()) == 3
    preparehost.discard(project_root=proj, prepare_id=a)
    assert len(_dirs()) == 2
    assert _code(lambda: preparehost.status(project_root=proj, prepare_id=a)) == "prepare_not_found"
    preparehost.shutdown()  # 进程退出
    assert _dirs() == [desktop.dir]
    assert _code(lambda: preparehost.status(project_root=proj, prepare_id=b)) == "prepare_not_found"


def test_orphan_sweep_only_touches_marked_unstaged_dirs(proj):
    desktop = dp.create_candidate(proj, "data/run.log", sys.executable)
    _start(proj, content=GOOD)  # 留存过的
    _start(proj)  # 没交过脚本的
    preparehost._OPEN.clear()  # 进程被杀：会话表没了，目录还在
    assert len(_dirs()) == 3
    assert preparehost.sweep_orphans(now=time.time() + preparehost.ORPHAN_S + 60) == 1
    left = _dirs()
    assert desktop.dir in left and len(left) == 2
    assert any((d / dp.META_NAME).is_file() for d in left)


def test_another_project_cannot_use_the_session(proj, tmp_path):
    sid = _start(proj, content=GOOD)["prepare_id"]
    other = tmp_path / "other"
    other.mkdir()
    for fn in (
        lambda: preparehost.status(project_root=other, prepare_id=sid),
        lambda: preparehost.adopt(project_root=other, prepare_id=sid, explicit_confirm=True),
        lambda: preparehost.discard(project_root=other, prepare_id=sid),
    ):
        assert _code(fn) == "prepare_not_found"


def test_source_changed_after_check_blocks_adopt(proj):
    sid = _start(proj, content=GOOD)["prepare_id"]
    (proj / "data" / "run.log").write_text(RAW + "3;22\n", encoding="utf-8")
    assert _code(lambda: _adopt(proj, sid, False)) == "data_changed"


@pytest.mark.parametrize(
    "block", [{"enabled": False}, {"prepare": False}], ids=["data_figure", "prepare"]
)
def test_both_switches_gate_the_host_entry(proj, monkeypatch, block):
    monkeypatch.setattr(config, "ai_settings", lambda: {"data_figure": block})
    assert preparehost.available() is False
    assert _code(lambda: _start(proj)) == "prepare_disabled"


def test_discard_never_removes_a_dir_without_the_host_mark(proj):
    sid = _start(proj)["prepare_id"]
    (_dirs()[0] / dp.HOST_MARK).unlink()
    preparehost.discard(project_root=proj, prepare_id=sid)
    assert len(_dirs()) == 1
