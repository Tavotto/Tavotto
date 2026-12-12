"""数据整理会话层（ADR 0215 接线第 1 期）：会话表 / 状态机 / 接着说的预算累计 / 取消 / 采用 / 清理。离线：模型是 `loop.DemoModel` 的剧本，
准备脚本真的在 `trial.run_python` 的受保护子进程里跑（本机 Python）；**不联网、不读任何真实密钥或用户路径**——真模型的接缝
（`make_model` / `pick_connection`）在 autouse 夹具里被换成「一调就失败」，测试要用模型必须显式注入假的。

判据的主语：磁盘上的字节与会话表的状态（不是函数有没有被调用）；没有 sleep / 轮询断言（同步模式 `SESSIONS.background = False`；
需要「正在跑」的用例用 `threading.Event` 把假模型卡在请求里，不靠时间）。
"""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
from pathlib import Path

import pytest

from tavotto.engine import (
    ai_data_prepare as dp,
    ai_data_prepare_session as ps,
    ai_history,
    ai_tasks,
    config,
    telemetry,
)
from tavotto.engine.agent_runner import loop, prepare_tools
from tavotto.engine.agent_runner.redact import Redactor
from tavotto.engine.agent_runner.tools import Limits
from test_ai_data_prepare import END, GOOD, NOTE, RAW, Spy, call, tree, turn

SCOPE = "proj-A"
_REAL_DEFAULT_PYTHON, _REAL_MAKE_MODEL = ps.default_python, ps.make_model
MARK_INSTRUCTION = "ZQXINSTRUCTIONMARK explain the thing"
MARK_FILE = "zqxfilemark.log"


def finish_turns(code: str = GOOD) -> list[dict]:
    return [turn(call("create_file", content=code)), turn(call("finish", summary="done"))]


class Counting(Spy):
    """剧本模型，另记它被请求了几次（「零次模型请求」的判据）。"""

    def __init__(self, turns):
        super().__init__(turns)
        self.requests = 0

    def complete(self, **kw):
        self.requests += 1
        return super().complete(**kw)


class Hook(Counting):
    """每次被请求之前先调一下 `on_request(第几次)`（在里面取消 / 观察会话）。"""

    def __init__(self, turns, on_request):
        super().__init__(turns)
        self.on_request = on_request

    def complete(self, **kw):
        self.on_request(self.requests + 1)
        return super().complete(**kw)


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    cfg, data = tmp_path / "cfg", tmp_path / "data"
    cfg.mkdir()
    data.mkdir()
    monkeypatch.setenv("TAVOTTO_CONFIG_DIR", str(cfg))
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(data))
    monkeypatch.setattr(dp, "PREPARE_DIR", tmp_path / "cache" / "ai_prepare")
    monkeypatch.setitem(dp._PROBE_CACHE, sys.executable, NOTE)
    monkeypatch.setattr(ai_history, "DB_PATH", tmp_path / "hist.sqlite3")
    monkeypatch.setattr(
        config, "ai_settings", lambda: {"taf": {"enabled": True}, "data_figure": {"prepare": True}}
    )

    def no_real_model(*_a, **_k):
        raise AssertionError("测试不许建真模型")

    monkeypatch.setattr(ps, "make_model", no_real_model)
    monkeypatch.setattr(ps, "pick_connection", lambda: None)
    monkeypatch.setattr(ps, "default_python", lambda _root: sys.executable)
    ps.SESSIONS.reset_for_tests()
    ps.SESSIONS.background = False
    yield
    ps.SESSIONS.reset_for_tests()
    ps.SESSIONS.background = True
    ai_tasks.unregister(dp.TASK_TYPE)


@pytest.fixture
def root(tmp_path) -> Path:
    r = tmp_path / "project"
    (r / "data").mkdir(parents=True)
    (r / "data" / "run1.log").write_text(RAW, encoding="utf-8", newline="")
    (r / "data" / "other.txt").write_text("other\n", encoding="utf-8", newline="")
    return r


def start(root, model, **kw):
    kw.setdefault("data_rel", "data/run1.log")
    kw.setdefault("instruction", "tidy it")
    return ps.SESSIONS.start(scope=SCOPE, project_root=root, model=model, **kw)


def pub(job) -> dict:
    return ps.SESSIONS.public(job)


# --------------------------------------------------------------------------- start → ready → adopt
def test_start_ready_adopt_and_the_project_is_only_touched_by_adopt(root):
    before = tree(root)
    job = start(root, Counting(finish_turns()))
    p = pub(job)
    assert p["state"] == "ready" and p["has_result"] and p["reason"] == ""
    assert p["result"]["rows_out"] == 30 and p["result"]["columns"] == 2
    assert tree(root) == before, "采用之前项目里一个字节不变"
    table = ps.SESSIONS.table_path(job.sid, SCOPE)
    assert table is not None and table.read_text().startswith("time_s,temp_c")
    made = ps.SESSIONS.adopt(job.sid, SCOPE, root)
    assert (root / made["script"]).is_file() and (root / made["table"]).is_file()
    assert pub(job)["state"] == "adopted" and not pub(job)["has_result"]
    after = tree(root)
    assert set(after) - set(before) == {made["script"], made["table"]}
    assert {k: v for k, v in after.items() if k in before} == before
    # 采用只有一次：第二次不会得到 `_2` 号副本
    with pytest.raises(ps.SessionError) as e:
        ps.SESSIONS.adopt(job.sid, SCOPE, root)
    assert e.value.code == "prepare_not_ready"
    assert set(tree(root)) == set(after)


def test_polling_has_only_closed_codes_and_integers(root):
    job = start(root, Counting(finish_turns()), instruction=MARK_INSTRUCTION)
    blob = json.dumps(pub(job), ensure_ascii=False)
    for forbidden in ("time_s", "temp_c", "run1", "data/", MARK_INSTRUCTION, "not a number", "csv"):
        assert forbidden not in blob, forbidden
    assert set(pub(job)) == {
        "sid",
        "state",
        "round",
        "phase",
        "reason",
        "last_round",
        "has_result",
        "question",
        "transcript_rev",
        "budget",
        "result",
    }
    assert pub(job)["state"] in ps.STATES


# --------------------------------------------------------------------------- 失败收场
def test_a_loop_that_never_finishes_fails_with_a_closed_reason_and_leaves_nothing(
    root, monkeypatch
):
    monkeypatch.setattr(ps, "LIMITS", Limits(max_turns=3, max_total_tokens=10**6, max_seconds=600))
    before = tree(root)
    job = start(root, Counting([turn(call("list_dir")) for _ in range(6)]))
    p = pub(job)
    assert p["state"] == "failed" and p["reason"] == "max_turns" and not p["has_result"]
    assert tree(root) == before
    assert not [d for d in dp.PREPARE_DIR.iterdir()]
    with pytest.raises(ps.SessionError):
        ps.SESSIONS.adopt(job.sid, SCOPE, root)


def test_a_script_that_never_passes_the_check_fails_with_check_not_passed(root):
    bad = GOOD.replace('"rows_out": len(out)', '"rows_out": len(out) + 1')
    turns = [
        turn(call("create_file", content=bad)),
        turn(call("finish")),
        turn(call("finish")),
        turn(call("finish")),
        END,
    ]
    job = start(root, Counting(turns))
    assert pub(job)["state"] == "failed"
    assert pub(job)["reason"] == "check_not_passed"
    assert not list(dp.PREPARE_DIR.iterdir())


def test_a_model_failure_maps_to_its_closed_code(root):
    class Quota:
        def complete(self, **_kw):
            from tavotto.engine.agent_runner.wires import RunnerFailure

            raise RunnerFailure("quota", "x")

    job = start(root, Quota())
    assert pub(job)["state"] == "failed" and pub(job)["reason"] == "quota"


# --------------------------------------------------------------------------- 取消
def test_cancel_in_the_middle_of_the_loop_removes_everything(root):
    before = tree(root)

    def on_request(n):
        if n == 2:  # 已经写了脚本，第二次请求之前用户点了取消
            ps.SESSIONS.cancel(next(iter(ps.SESSIONS._by_id)), SCOPE)

    job = start(root, Hook(finish_turns(), on_request))
    assert pub(job)["state"] == "cancelled" and pub(job)["reason"] == "cancelled"
    assert not list(dp.PREPARE_DIR.iterdir()) and tree(root) == before
    assert ps.SESSIONS.table_path(job.sid, SCOPE) is None


def test_cancel_between_the_two_runs_of_a_check_stops_the_check(root, monkeypatch):
    real, state = dp.run_trial, {"n": 0, "status": []}

    def run_then_cancel(*a, **kw):
        out = real(*a, **kw)
        state["n"] += 1
        state["status"].append(out.status)
        if state["n"] == 1:  # check 的第一遍刚跑完（试跑中途）
            ps.SESSIONS.cancel(next(iter(ps.SESSIONS._by_id)), SCOPE)
            state["phase_after_cancel"] = pub(next(iter(ps.SESSIONS._by_id.values())))["phase"]
        return out

    monkeypatch.setattr(dp, "run_trial", run_then_cancel)
    before = tree(root)
    job = start(root, Counting(finish_turns()))
    assert pub(job)["state"] == "cancelled"
    assert state["status"] == ["ok", "cancelled"], "取消之后第二遍没有真的起子进程"
    assert state["phase_after_cancel"] == "cancelling"
    assert not list(dp.PREPARE_DIR.iterdir()) and tree(root) == before


def test_cancel_on_a_session_that_is_not_running_is_a_noop(root):
    job = start(root, Counting(finish_turns()))
    assert ps.SESSIONS.cancel(job.sid, SCOPE)["state"] == "ready"
    assert ps.SESSIONS.table_path(job.sid, SCOPE) is not None


# --------------------------------------------------------------------------- 去重
def test_the_same_request_id_returns_the_same_session_and_runs_once(root):
    m1, m2 = Counting(finish_turns()), Counting(finish_turns())
    a = start(root, m1, client_request_id="req-aaaaaaaa")
    b = start(root, m2, client_request_id="req-aaaaaaaa")
    assert a is b and m2.requests == 0
    c = start(root, Counting(finish_turns()), client_request_id="req-bbbbbbbb")
    assert c.sid != a.sid
    # 别的项目用同一个请求号不会拿到本项目的会话
    d = ps.SESSIONS.start(
        scope="proj-B",
        project_root=root,
        data_rel="data/run1.log",
        model=Counting(finish_turns()),
        client_request_id="req-aaaaaaaa",
    )
    assert d.sid != a.sid


@pytest.mark.parametrize("rid", ["short", "has space 1234", 5, ""])
def test_a_malformed_request_id_is_refused(root, rid):
    with pytest.raises(ps.SessionError) as e:
        start(root, Counting(finish_turns()), client_request_id=rid)
    assert e.value.code == "prepare_input_invalid"


# --------------------------------------------------------------------------- 接着说
EDITED = GOOD.replace("time_s", "t_s")


def swap(new: str) -> list[dict]:
    """读脚本、把 `time_s` 换成 `t_s`、finish。"""
    return [
        turn(call("read_file", path="prepare.py")),
        turn(call("edit_file", old='"time_s"', new='"t_s"')),
        turn(call("finish", summary="renamed")),
    ]


def test_continue_edits_the_same_script_in_the_same_session_and_the_new_result_replaces_the_old(
    root,
):
    job = start(root, Counting(finish_turns()))
    first_cand = job.cand
    assert "time_s" in ps.SESSIONS.table_path(job.sid, SCOPE).read_text()
    model = Counting(swap(""))
    again = ps.SESSIONS.continue_(job.sid, SCOPE, "rename the column", model=model)
    assert again is job and pub(job)["state"] == "ready" and pub(job)["round"] == 2
    assert pub(job)["last_round"] == {"ok": True, "reason": ""}
    assert ps.SESSIONS.table_path(job.sid, SCOPE).read_text().startswith("t_s,temp_c")
    assert not first_cand.dir.exists(), "旧候选在新结果就位之后才删"
    assert len(list(dp.PREPARE_DIR.iterdir())) == 1


def test_the_second_round_first_message_names_the_existing_script_and_the_earlier_requests(root):
    job = start(root, Counting(finish_turns()), instruction="FIRST-REQUEST")
    seen = {}

    class Peek(Counting):
        def complete(self, *, history, **kw):
            seen.setdefault("first", history[0].text)
            return super().complete(history=history, **kw)

    ps.SESSIONS.continue_(job.sid, SCOPE, "SECOND-REQUEST", model=Peek(swap("")))
    text = seen["first"]
    assert "already exists" in text and "Script to create" not in text
    assert "FIRST-REQUEST" in text and "SECOND-REQUEST" in text


def test_limits_accumulate_across_rounds_and_are_not_reset(root, monkeypatch):
    monkeypatch.setattr(ps, "LIMITS", Limits(max_turns=7, max_total_tokens=10**6, max_seconds=600))
    job = start(root, Counting(finish_turns()))  # 第一轮：2 次模型请求
    used1 = job.used["turns"]
    assert used1 == 2 and job.used["checks_run"] == 1
    spin = Counting([turn(call("list_dir")) for _ in range(20)])
    ps.SESSIONS.continue_(job.sid, SCOPE, "more", model=spin)
    # 第二轮的上限 = 7 - 2 = 5：恰好 5 次请求就撞上轮数上限（不是 7、更不是 7 + 5）
    assert spin.requests == 7 - used1
    assert job.used["turns"] == 7
    assert pub(job)["state"] == "ready" and pub(job)["last_round"]["reason"] == "max_turns"
    # 第三轮：一次模型请求都不发就被拒
    never = Counting(finish_turns())
    with pytest.raises(ps.SessionError) as e:
        ps.SESSIONS.continue_(job.sid, SCOPE, "again", model=never)
    assert e.value.code == "prepare_budget_exhausted" and never.requests == 0


def test_check_run_and_raw_reading_counters_carry_into_the_next_round(root, monkeypatch):
    monkeypatch.setattr(prepare_tools, "SOURCE_TOTAL_MAX", 700)
    r1 = [
        turn(call("sample_file", path="source/data/run1.log", mode="head", n_bytes=1024)),
        turn(call("create_file", content=GOOD)),
        turn(call("run_python", source="data/run1.log")),
        turn(call("finish", summary="ok")),
    ]
    job = start(root, Counting(r1))
    assert job.used["runs_used"] == 1 and job.used["checks_run"] == 1
    assert job.used["run_chars"] > 0 and job.used["tokens"] == 4 * 15, "每次请求记 10 + 5"
    assert 0 < job.used["source_bytes"] <= 700
    carried = job.used["source_bytes"]
    r2 = [
        turn(call("sample_file", path="source/data/run1.log", mode="head", n_bytes=2048)),
        turn(call("run_python", source="data/run1.log")),
        turn(call("run_python", source="data/run1.log")),
        turn(call("run_python", source="data/run1.log")),
        turn(call("run_python", source="data/run1.log")),
        turn(call("run_python", source="data/run1.log")),
        turn(call("run_python", source="data/run1.log")),
        turn(call("check")),
        turn(call("check")),
        turn(call("check")),
        END,
    ]
    spy = Counting(r2)
    ps.SESSIONS.continue_(job.sid, SCOPE, "more", model=spy)
    results = list({r.call_id: r for step in spy.seen for r in step}.values())
    sample = next(r for r in results if r.name == "sample_file")
    assert carried + len(RAW) > 700 and sample.code == "read_budget", "累计量没有归零"
    runs = [r for r in results if r.name == "run_python"]
    assert [r.code for r in runs if r.code == "run_budget"], "第一轮的 1 次试跑还算在 6 次里"
    assert sum(1 for r in runs if r.code != "run_budget") == prepare_tools.MAX_RUNS - 1
    checks = [r for r in results if r.name == "check"]
    assert any(r.code == "check_budget" for r in checks), "第一轮 finish 的那次 check 还算在 3 次里"


def test_a_failed_continue_keeps_the_previous_ready_result_intact(root):
    job = start(root, Counting(finish_turns()))
    table_before = ps.SESSIONS.table_path(job.sid, SCOPE).read_bytes()
    broken = [
        turn(call("create_file", content="this is not python (")),
        turn(call("finish")),
        turn(call("finish")),
        END,
    ]
    ps.SESSIONS.continue_(job.sid, SCOPE, "break it", model=Counting(broken))
    p = pub(job)
    assert p["state"] == "ready" and p["has_result"] and p["last_round"]["ok"] is False
    assert ps.SESSIONS.table_path(job.sid, SCOPE).read_bytes() == table_before
    assert len(list(dp.PREPARE_DIR.iterdir())) == 1, "失败那一轮的新候选目录已删"
    made = ps.SESSIONS.adopt(job.sid, SCOPE, root)  # 上一轮的结果仍可采用
    assert (root / made["table"]).read_bytes().endswith(table_before)


def test_cancel_during_a_continue_round_keeps_the_previous_result(root):
    job = start(root, Counting(finish_turns()))
    box = {}

    def on_request(n):
        if n == 1:
            ps.SESSIONS.cancel(job.sid, SCOPE)
            box["state_while"] = pub(job)["state"]

    ps.SESSIONS.continue_(job.sid, SCOPE, "x", model=Hook(swap(""), on_request))
    assert box["state_while"] == "running"
    p = pub(job)
    assert p["state"] == "ready" and p["last_round"] == {"ok": False, "reason": "cancelled"}
    assert ps.SESSIONS.table_path(job.sid, SCOPE).read_text().startswith("time_s,temp_c")
    assert len(list(dp.PREPARE_DIR.iterdir())) == 1


def test_while_a_round_runs_the_result_is_not_handed_out_and_cannot_be_adopted(root):
    job = start(root, Counting(finish_turns()))
    seen = {}

    def on_request(_n):
        seen["state"] = pub(job)["state"]
        seen["table"] = ps.SESSIONS.table_path(job.sid, SCOPE)
        seen["roles"] = ps.SESSIONS.roles(job.sid, SCOPE)
        try:
            ps.SESSIONS.adopt(job.sid, SCOPE, root)
        except ps.SessionError as exc:
            seen["adopt"] = exc.code
        try:
            ps.SESSIONS.continue_(job.sid, SCOPE, "again", model=Counting([]))
        except ps.SessionError as exc:
            seen["continue"] = exc.code
        try:
            ps.SESSIONS.discard(job.sid, SCOPE)
        except ps.SessionError as exc:
            seen["discard"] = exc.code

    ps.SESSIONS.continue_(job.sid, SCOPE, "x", model=Hook(swap(""), on_request))
    assert seen == {
        "state": "running",
        "table": None,
        "roles": {},
        "adopt": "prepare_not_ready",
        "continue": "prepare_not_ready",
        "discard": "prepare_busy",
    }


def test_continue_needs_a_ready_session_and_dedups_by_request_id(root):
    job = start(root, Counting([turn(call("list_dir"))] * 40))
    # 第一轮没出结果（撞轮数）：整个任务的轮数已经用完，接着说在任何模型请求之前就被拒（失败后能接着说的用例在 test_ai_data_prepare_dialogue.py）
    assert pub(job)["state"] == "failed"
    none = Counting([])
    with pytest.raises(ps.SessionError) as e:
        ps.SESSIONS.continue_(job.sid, SCOPE, "x", model=none)
    assert e.value.code == "prepare_budget_exhausted" and none.requests == 0
    job2 = start(root, Counting(finish_turns()))
    m = Counting(swap(""))
    ps.SESSIONS.continue_(job2.sid, SCOPE, "x", client_request_id="cont-aaaaaaaa", model=m)
    n = m.requests
    again = Counting(swap(""))
    ps.SESSIONS.continue_(job2.sid, SCOPE, "x", client_request_id="cont-aaaaaaaa", model=again)
    assert again.requests == 0 and pub(job2)["round"] == 2 and n > 0


def big(*calls, tokens=4000) -> dict:
    return {"tool_calls": list(calls), "text": "", "usage": {"input": tokens, "output": 0}}


def test_tokens_accumulate_across_rounds_and_the_wall_clock_remainder_is_what_the_round_gets(
    root, monkeypatch
):
    monkeypatch.setattr(
        ps, "LIMITS", Limits(max_turns=32, max_total_tokens=40_000, max_seconds=600)
    )
    job = start(
        root,
        Counting([big(call("create_file", content=GOOD)), big(call("finish", summary="done"))]),
    )
    assert job.used["tokens"] == 8000
    spin = Counting([big(call("list_dir")) for _ in range(20)])
    ps.SESSIONS.continue_(job.sid, SCOPE, "more", model=spin)
    # 第二轮的 token 上限 = 40 000 - 8 000 = 32 000：恰好 8 次请求（每次 4 000）后撞上限；不归零的话会是 10 次
    assert spin.requests == 8
    assert pub(job)["last_round"] == {"ok": False, "reason": "budget"}
    assert job.used["tokens"] == 40_000 and pub(job)["budget"]["tokens"] == [40_000, 40_000]
    never = Counting([])
    with pytest.raises(ps.SessionError) as e:
        ps.SESSIONS.continue_(job.sid, SCOPE, "again", model=never)
    assert e.value.code == "prepare_budget_exhausted" and never.requests == 0

    # 墙钟：已用的各轮时间之和从总量里扣；这一轮拿到的是剩下的（给 Task Core 的 `max_wall_s` 与循环的 `max_seconds` 同一个数）
    monkeypatch.setattr(ps, "LIMITS", Limits(max_turns=32, max_total_tokens=10**7, max_seconds=600))
    job2 = start(root, Counting(finish_turns()), instruction="second")
    job2.used["wall_s"] = dp.WALL_S - 100.0
    seen = {}
    real_env = dp.envelope_for

    def spy_env(cand, instruction, **kw):
        seen["wall_s"] = kw.get("wall_s")
        return real_env(cand, instruction, **kw)

    monkeypatch.setattr(dp, "envelope_for", spy_env)
    ps.SESSIONS.continue_(job2.sid, SCOPE, "x", model=Counting(swap("")))
    assert 90 < seen["wall_s"] <= 100
    job2.used["wall_s"] = dp.WALL_S - (ps.MIN_ROUND_SECONDS - 1)
    never = Counting([])
    with pytest.raises(ps.SessionError) as e:
        ps.SESSIONS.continue_(job2.sid, SCOPE, "y", model=never)
    assert e.value.code == "prepare_budget_exhausted" and never.requests == 0


def test_script_output_budget_carries_into_the_next_round(root, monkeypatch):
    r1 = [
        turn(call("create_file", content=GOOD)),
        turn(call("run_python", source="data/run1.log")),
        turn(call("finish", summary="ok")),
    ]
    job = start(root, Counting(r1))
    used = job.used["run_chars"]
    assert used > 0
    monkeypatch.setattr(prepare_tools, "RUN_OUTPUT_TOTAL_MAX", used + 5)
    spy = Counting([turn(call("run_python", source="data/run1.log")), END])
    ps.SESSIONS.continue_(job.sid, SCOPE, "more", model=spy)
    got = next(r for step in spy.seen for r in step if r.name == "run_python")
    assert len(got.content) <= 5, "只剩 5 个字符的脚本输出额度"


def test_a_failed_round_is_not_listed_as_an_answered_request_in_the_next_one(root):
    job = start(root, Counting(finish_turns()), instruction="FIRST-REQUEST")
    broken = [turn(call("create_file", content="this is not python (")), END]
    ps.SESSIONS.continue_(job.sid, SCOPE, "FAILED-REQUEST", model=Counting(broken))
    assert pub(job)["last_round"]["ok"] is False
    seen = {}

    class Peek(Counting):
        def complete(self, *, history, **kw):
            seen.setdefault("first", history[0].text)
            return super().complete(history=history, **kw)

    ps.SESSIONS.continue_(job.sid, SCOPE, "THIRD-REQUEST", model=Peek(swap("")))
    assert "FIRST-REQUEST" in seen["first"] and "THIRD-REQUEST" in seen["first"]
    assert "FAILED-REQUEST" not in seen["first"]


def test_a_concurrent_resend_of_the_same_request_id_gets_the_existing_session(root, monkeypatch):
    real = ps._source_label
    box = {}

    def label_then_race(r, rel):
        out = real(r, rel)
        if "inner" not in box:  # 项目遍历期间，同请求号的另一次请求先插进来了
            box["inner"] = None
            box["inner"] = start(root, Counting(finish_turns()), client_request_id="req-race-0001")
        return out

    monkeypatch.setattr(ps, "_source_label", label_then_race)
    late = Counting(finish_turns())
    outer = start(root, late, client_request_id="req-race-0001")
    assert outer is box["inner"] and late.requests == 0


def test_adopting_the_oldest_session_does_not_make_it_vanish_from_the_table(root):
    oldest = start(root, Counting(finish_turns()), instruction="oldest")
    for i in range(ps.KEEP_TERMINAL):
        start(root, Counting([END]), instruction=f"failed {i}")
    out = ps.SESSIONS.adopt(oldest.sid, SCOPE, root)
    assert out["state"] == "adopted" and out["script"] and out["table"]
    assert pub(ps.SESSIONS._find(oldest.sid, SCOPE))["state"] == "adopted", "采用完马上还能查到"
    assert (root / out["script"]).is_file()


def test_the_real_python_and_model_seams_fail_with_stable_codes(root, monkeypatch):
    from tavotto.engine.agent_runner.wires import RunnerFailure

    def unusable(*_a, **_k):
        raise RuntimeError("explicit_python_unusable")

    monkeypatch.setattr(ps.pool, "resolve_worker_python", unusable)
    monkeypatch.setattr(ps, "default_python", _REAL_DEFAULT_PYTHON)
    with pytest.raises(ps.SessionError) as e:
        ps.SESSIONS.start(
            scope=SCOPE, project_root=root, data_rel="data/run1.log", model=Counting([])
        )
    assert e.value.code == "prepare_python_unavailable" and e.value.status == 409
    assert not dp.PREPARE_DIR.exists() or not list(dp.PREPARE_DIR.iterdir())
    monkeypatch.setattr(ps.pool, "resolve_worker_python", lambda *_a, **_k: (sys.executable, "x"))
    assert _REAL_DEFAULT_PYTHON(root) == sys.executable
    # 真的 `make_model`：没有连接 = `auth`（不是异常漏出去）
    monkeypatch.setattr(ps, "resolve_connection", lambda refresh: None)
    with pytest.raises(RunnerFailure) as f:
        _REAL_MAKE_MODEL()
    assert f.value.reason == "auth"
    # 有连接：建模型走 `fixsession.build_model`（这里换成桩，不建真模型），并把它的 Redactor 带回来
    monkeypatch.setattr(ps, "resolve_connection", lambda refresh: {"k": 1})
    monkeypatch.setattr(ps.fixsession, "build_model", lambda conn: ("MODEL", "REDACTOR"))
    assert _REAL_MAKE_MODEL() == ("MODEL", "REDACTOR")


# --------------------------------------------------------------------------- 开关 / 连接
def test_the_sub_switch_explicit_false_refuses_start(root, monkeypatch):
    # 2026-12-04 起缺省为开：只有显式 False 关；非布尔值取缺省（与总开关同口径，见 test_ai_data_prepare_default_on.py）
    for cfg in (
        {"data_figure": {"prepare": False}},
        {"taf": {"enabled": True}, "data_figure": {"prepare": False}},
    ):
        monkeypatch.setattr(config, "ai_settings", lambda cfg=cfg: cfg)
        with pytest.raises(ps.SessionError) as e:
            start(root, Counting(finish_turns()))
        assert e.value.code == "prepare_disabled" and e.value.status == 404
    monkeypatch.setattr(
        config, "ai_settings", lambda: {"taf": {"enabled": True}, "data_figure": {"prepare": True}}
    )
    assert start(root, Counting(finish_turns())).state == "ready"


def test_without_a_usable_connection_start_says_so_and_creates_nothing(root):
    with pytest.raises(ps.SessionError) as e:
        ps.SESSIONS.start(scope=SCOPE, project_root=root, data_rel="data/run1.log")
    assert e.value.code == "prepare_no_connection" and e.value.status == 409
    assert not dp.PREPARE_DIR.exists() or not list(dp.PREPARE_DIR.iterdir())


def test_a_failing_model_build_ends_the_session_failed_not_crashed(root, monkeypatch):
    from tavotto.engine.agent_runner.wires import RunnerFailure

    def boom():
        raise RunnerFailure("auth", "needs_login")

    monkeypatch.setattr(ps, "pick_connection", lambda: {"fake": 1})
    monkeypatch.setattr(ps, "make_model", boom)
    job = ps.SESSIONS.start(scope=SCOPE, project_root=root, data_rel="data/run1.log")
    assert pub(job)["state"] == "failed" and pub(job)["reason"] == "auth"
    assert not list(dp.PREPARE_DIR.iterdir())


def test_a_rejected_connection_is_named_in_the_dialogue_but_not_in_polling(
    root, monkeypatch, caplog
):
    """登录失败要写明是哪一个连接：名字只进对话记录，轮询仍只有闭集码；日志只记种类，不记名字。"""
    from tavotto.engine.agent_runner.wires import RunnerFailure

    class Rejected:
        def complete(self, **_k):
            raise RunnerFailure("auth", "http_401")

    opts = [{"id": "p1", "label": "My Claude"}, {"id": "sub:codex", "label": "ChatGPT"}]
    monkeypatch.setattr(ps.choice_mod, "options", lambda: opts)
    monkeypatch.setattr(ps, "pick_connection", lambda: KEY)
    monkeypatch.setattr(ps, "make_model", lambda: ps._Built(Rejected(), ps.NO_REDACTION, conn=KEY))
    with caplog.at_level("INFO", logger=ps.LOG.name):
        job = ps.SESSIONS.start(scope=SCOPE, project_root=root, data_rel="data/run1.log")
    assert pub(job)["state"] == "failed" and pub(job)["reason"] == "auth"
    end = [i for i in job.transcript if i["kind"] == "end"][-1]
    assert end["connection"] == "My Claude"
    assert "My Claude" not in repr(pub(job)) and "My Claude" not in caplog.text
    assert "conn=key" in caplog.text


def test_which_name_a_failed_connection_gets(monkeypatch):
    opts = [{"id": "p1", "label": "Claude"}, {"id": "sub:codex", "label": "ChatGPT"}]
    monkeypatch.setattr(ps.choice_mod, "options", lambda: opts)
    _Choice(monkeypatch, "auto")
    assert ps.failed_connection_label(KEY) == "Claude"
    assert ps.failed_connection_label({"kind": "cli", "conn_id": "sub:codex"}) == "ChatGPT"
    assert ps.failed_connection_label({"hosted": True, "provider_id": "tavotto-agent"}) == ""
    assert ps.failed_connection_label(None) == "", "auto 下没解析出来：不猜是哪个"
    _Choice(monkeypatch, "connection", "p1")
    assert ps.failed_connection_label(None) == "Claude"
    _Choice(monkeypatch, "connection", "gone")
    assert ps.failed_connection_label(None) == ""


class _Choice:
    def __init__(self, monkeypatch, mode, cid=None):
        monkeypatch.setattr(ps.choice_mod, "read_choice", lambda: (mode, cid))


KEY = {"kind": "key", "provider_id": "p1", "model": "m"}
CLI = {"kind": "cli", "agent": "codex", "model": "m", "conn_id": "sub:codex"}


def test_connection_resolution_honours_the_data_ai_choice_and_never_picks_another(monkeypatch):
    from tavotto.engine import ai_connections

    monkeypatch.setattr(ai_connections, "builtin_forced", lambda: None)
    monkeypatch.setattr(ai_connections, "first_key_connection", lambda refresh=False: KEY)
    monkeypatch.setattr(ps.fixsession, "connection", lambda: KEY)
    _Choice(monkeypatch, "auto")
    assert ps.resolve_connection(refresh=False) == KEY
    _Choice(monkeypatch, "off")
    assert ps.resolve_connection(refresh=False) is None, "用户关了「读懂数据」的 AI：不发"
    _Choice(monkeypatch, "connection", "gone")
    monkeypatch.setattr(ps.choice_mod, "connection_by_id", lambda cid: None)
    assert ps.resolve_connection(refresh=False) is None, "指定的用不了就是没有，不换别家"
    monkeypatch.setattr(ps.choice_mod, "connection_by_id", lambda cid: CLI)
    assert ps.resolve_connection(refresh=False) == CLI, (
        "用户亲手指定的订阅连接可用（ADR 0215 修订 2026-12-07 第二节）"
    )
    # 适配器不支持整理的命令 = 没有（不换别家）
    monkeypatch.setattr(ps, "_cli_supported", lambda conn: False)
    assert ps.resolve_connection(refresh=False) is None
    monkeypatch.setattr(ai_connections, "builtin_forced", lambda: False)
    _Choice(monkeypatch, "auto")
    assert ps.resolve_connection(refresh=False) is None


# --------------------------------------------------------------------------- 数据文件的校验
def test_only_files_the_discovery_walk_lists_can_be_sources(root, tmp_path):
    (root / "data" / "traj.lammpstrj").write_text(RAW, encoding="utf-8", newline="")
    (root / "data" / ".hidden.log").write_text(RAW, encoding="utf-8", newline="")
    (root / "node_modules").mkdir()
    (root / "node_modules" / "x.log").write_text(RAW, encoding="utf-8", newline="")
    for name in ("password.txt", "server.pem", "id_rsa"):
        (root / "data" / name).write_text("hunter2\n", encoding="utf-8", newline="")
    outside = tmp_path / "outside.log"
    outside.write_text(RAW, encoding="utf-8", newline="")
    linked = False
    try:
        (root / "data" / "link.log").symlink_to(outside)
        linked = True
    except (OSError, NotImplementedError):
        pass
    bad = [
        "../outside.log",
        str(outside),
        "data",
        "data/missing.log",
        "data/.hidden.log",
        "node_modules/x.log",
        "data/password.txt",
        "data/server.pem",
        "data/id_rsa",
        "C:\\x.log",
        "",
        None,
        5,
        *(["data/link.log"] if linked else []),
    ]
    for rel in bad:
        with pytest.raises(dp.PrepareError) as e:
            start(root, Counting(finish_turns()), data_rel=rel)
        assert e.value.code == "prepare_source_invalid" and e.value.status == 400, rel
    assert not list(dp.PREPARE_DIR.iterdir()) if dp.PREPARE_DIR.exists() else True
    # 对照：不是表格后缀的数据（轨迹 / 日志）照常
    job = start(root, Counting(finish_turns()), data_rel="data/traj.lammpstrj")
    assert pub(job)["state"] == "ready"


def test_an_instruction_must_be_a_short_string_and_empty_means_the_default(root):
    for bad in (5, ["x"], "x" * (ps.INSTRUCTION_MAX_CHARS + 1), "a\x00b"):
        with pytest.raises(ps.SessionError) as e:
            start(root, Counting(finish_turns()), instruction=bad)
        assert e.value.code == "prepare_input_invalid"
    seen = {}

    class Peek(Counting):
        def complete(self, *, history, **kw):
            seen.setdefault("first", history[0].text)
            return super().complete(history=history, **kw)

    start(root, Peek(finish_turns()), instruction="   ")
    assert ps.DEFAULT_INSTRUCTION in seen["first"]


# --------------------------------------------------------------------------- 项目隔离 / 并发
def test_a_session_of_another_project_is_not_found(root):
    job = start(root, Counting(finish_turns()))
    for call_ in (
        lambda: ps.SESSIONS.get(job.sid, "proj-B"),
        lambda: ps.SESSIONS.cancel(job.sid, "proj-B"),
        lambda: ps.SESSIONS.discard(job.sid, "proj-B"),
        lambda: ps.SESSIONS.adopt(job.sid, "proj-B", root),
        lambda: ps.SESSIONS.continue_(job.sid, "proj-B", "x", model=Counting([])),
        lambda: ps.SESSIONS.table_path(job.sid, "proj-B"),
    ):
        with pytest.raises(ps.SessionError) as e:
            call_()
        assert e.value.code == "prepare_not_found" and e.value.status == 404
    # 大写变体：首位换成 "A"。sid 是 12 位十六进制，碰上全是数字时 `.upper()` 等于原值、会被找到（约 0.4% 偶发红）
    for bad in ("../x", "zzzzzzzzzzzz", "", None, 5, "A" + job.sid[1:]):
        with pytest.raises(ps.SessionError):
            ps.SESSIONS.get(bad, SCOPE)
    assert pub(job)["state"] == "ready"


def test_adopt_for_a_different_project_folder_is_refused(root, tmp_path):
    job = start(root, Counting(finish_turns()))
    other = tmp_path / "elsewhere"
    other.mkdir()
    with pytest.raises(ps.SessionError) as e:
        ps.SESSIONS.adopt(job.sid, SCOPE, other)
    assert e.value.code == "prepare_not_found"
    assert not (other / "data").exists() and pub(job)["state"] == "ready"


class Gate(Counting):
    """卡在第一次请求里，直到 `release` 被置位（不靠时间）。"""

    def __init__(self, turns=()):
        super().__init__(list(turns))
        self.entered, self.release = threading.Event(), threading.Event()

    def complete(self, **kw):
        self.entered.set()
        self.release.wait(30)
        return super().complete(**kw)


def test_concurrency_rules_same_data_and_running_cap(root):
    (root / "data" / "b.log").write_text(RAW, encoding="utf-8", newline="")
    (root / "data" / "c.log").write_text(RAW, encoding="utf-8", newline="")
    gates = [Gate(finish_turns()) for _ in range(3)]
    a = start(root, gates[0], background=True)
    assert gates[0].entered.wait(30)
    with pytest.raises(ps.SessionError) as e:  # 同一份数据已经有一次在整理
        start(root, gates[1], background=True)
    assert e.value.code == "prepare_busy"
    b = start(root, gates[1], data_rel="data/b.log", background=True)
    assert gates[1].entered.wait(30)
    with pytest.raises(ps.SessionError) as e:  # 同时在跑的会话数上限
        start(root, gates[2], data_rel="data/c.log", background=True)
    assert e.value.code == "prepare_busy" and ps.MAX_RUNNING == 2
    assert pub(a)["state"] == "running" and pub(b)["state"] == "running"
    for g in gates:
        g.release.set()
    for j in (a, b):
        j.thread.join(60)
        assert pub(j)["state"] == "ready"
    # 都结束了：同一份数据可以再开一次（上一次的结果是 ready、不占「在跑」）
    again = start(root, Counting(finish_turns()))
    assert pub(again)["state"] == "ready"


def test_cancelling_a_gated_session_from_another_thread_ends_it_cancelled(root):
    gate = Gate(finish_turns())
    job = start(root, gate, background=True)
    assert gate.entered.wait(30)
    assert ps.SESSIONS.cancel(job.sid, SCOPE)["state"] == "running"
    p = pub(job)
    assert p["state"] == "running" and p["phase"] == "cancelling", (
        "已请求取消、还没停下：不再显示成在跑"
    )
    gate.release.set()
    job.thread.join(60)
    assert pub(job)["state"] == "cancelled" and not list(dp.PREPARE_DIR.iterdir())
    assert pub(job)["phase"] is None


# --------------------------------------------------------------------------- 弃用 / 过期 / 采用的边界
def test_discard_removes_the_candidate_and_the_session(root):
    job = start(root, Counting(finish_turns()))
    assert ps.SESSIONS.discard(job.sid, SCOPE) == {"discarded": True}
    assert not list(dp.PREPARE_DIR.iterdir())
    with pytest.raises(ps.SessionError):
        ps.SESSIONS.get(job.sid, SCOPE)


def test_a_ready_session_expires_with_its_candidate(root, monkeypatch):
    job = start(root, Counting(finish_turns()))
    monkeypatch.setattr(dp, "RETAIN_S", -1)
    with pytest.raises(ps.SessionError):
        ps.SESSIONS.get(job.sid, SCOPE)
    assert not list(dp.PREPARE_DIR.iterdir())


def test_a_candidate_directory_that_vanished_drops_the_session(root):
    job = start(root, Counting(finish_turns()))
    dp.remove_dir(job.cand.dir)
    with pytest.raises(ps.SessionError):
        ps.SESSIONS.get(job.sid, SCOPE)


def test_terminal_sessions_are_capped(root):
    for i in range(ps.KEEP_TERMINAL + 3):
        start(root, Counting([END]), instruction=f"x{i}")
    assert sum(1 for j in ps.SESSIONS._by_id.values() if j.state == "failed") <= ps.KEEP_TERMINAL


def test_adopt_never_overwrites_an_existing_file_and_a_race_fails_cleanly(root, monkeypatch):
    figs = root / "data" / "tavotto_figures"
    figs.mkdir()
    mine = figs / "run1_prepare.py"
    mine.write_bytes(b"# mine\n")
    job = start(root, Counting(finish_turns()))
    made = ps.SESSIONS.adopt(job.sid, SCOPE, root)
    assert mine.read_bytes() == b"# mine\n", "已有的文件字节不变"
    assert made["script"].endswith("run1_prepare_2.py")
    # 赛跑：建文件时别人抢先建了同名文件 → 失败、不覆盖、不留半套
    job2 = start(root, Counting(finish_turns()))
    from tavotto.engine import scriptlock

    real = scriptlock.create_script

    def racing(path, data):
        Path(path).write_bytes(b"# raced\n")
        return real(path, data)

    monkeypatch.setattr(scriptlock, "create_script", racing)
    before = tree(root)
    with pytest.raises(dp.PrepareError) as e:
        ps.SESSIONS.adopt(job2.sid, SCOPE, root)
    assert e.value.code == "prepare_target_exists"
    after = tree(root)
    raced = [k for k in after if after[k] == b"# raced\n"]
    assert len(raced) == 1 and {k: v for k, v in after.items() if k not in raced} == {
        k: v for k, v in before.items() if k not in raced
    }
    assert pub(job2)["state"] == "ready", "采用失败后结果还在、可以重试"


@pytest.mark.skipif(os.name == "nt", reason="建符号链接在 Windows 上要特权")
def test_a_symlinked_figures_folder_blocks_adoption(root, tmp_path):
    job = start(root, Counting(finish_turns()))
    target = tmp_path / "elsewhere"
    target.mkdir()
    (root / "data" / "tavotto_figures").symlink_to(target)
    with pytest.raises(dp.PrepareError) as e:
        ps.SESSIONS.adopt(job.sid, SCOPE, root)
    assert e.value.code == "figures_dir_unusable" and not list(target.iterdir())


# --------------------------------------------------------------------------- 密钥 / 隐私
def test_a_connection_key_cannot_be_written_into_the_script(root):
    key = "sk-" + "test-" + "CANARYkey1234567890"
    leaky = GOOD + f"\n# {key}\n"
    turns = [turn(call("create_file", content=leaky)), turn(call("create_file", content=GOOD))]
    spy = Counting(turns + [turn(call("finish"))])
    job = start(root, spy, redactor=Redactor(key))
    results = [r for step in spy.seen for r in step if r.name == "create_file"]
    assert results[0].is_error and results[0].code == "secret_in_content"
    assert pub(job)["state"] == "ready"
    adopted = ps.SESSIONS.adopt(job.sid, SCOPE, root)
    assert key not in (root / adopted["script"]).read_text()


def test_logs_telemetry_and_task_history_never_carry_the_instruction_or_file_names(
    root, monkeypatch, caplog
):
    (root / "data" / MARK_FILE).write_text(RAW, encoding="utf-8", newline="")
    sent = []
    monkeypatch.setattr(telemetry, "capture", lambda *a, **k: sent.append((a, k)) or True)
    caplog.set_level(logging.DEBUG)
    job = start(
        root, Counting(finish_turns()), data_rel=f"data/{MARK_FILE}", instruction=MARK_INSTRUCTION
    )
    ps.SESSIONS.continue_(job.sid, SCOPE, MARK_INSTRUCTION + " again", model=Counting(swap("")))
    ps.SESSIONS.adopt(job.sid, SCOPE, root)
    blob = caplog.text + json.dumps(sent, default=str) + json.dumps(pub(job))
    for needle in ("ZQXINSTRUCTIONMARK", "zqxfilemark", "time_s", "temp_c"):
        assert needle not in blob, needle
    assert sent == [], "本功能不发任何遥测"
    # 任务历史库里也没有用户的话（`user_intent` 只是占位）
    db = (Path(ai_history.DB_PATH)).read_bytes()
    assert b"ZQXINSTRUCTIONMARK" not in db


def test_a_crashing_round_logs_only_the_exception_type(root, monkeypatch, caplog):
    secret_path = str(root / "data" / "run1.log")

    def explode(*_a, **_k):
        raise OSError(f"cannot open {secret_path} ZQXINSTRUCTIONMARK")

    monkeypatch.setattr(ai_tasks, "run_task", explode)
    caplog.set_level(logging.DEBUG)
    job = start(root, Counting(finish_turns()))
    assert pub(job)["state"] == "failed" and pub(job)["reason"] == "internal"
    assert secret_path not in caplog.text and "ZQXINSTRUCTIONMARK" not in caplog.text
    assert "OSError" in caplog.text
    assert not [r for r in caplog.records if r.exc_info], "不带 traceback（路径会在消息里）"


# --------------------------------------------------------------------------- 工具集一侧的「接着说」放行
def _tools(cand_dir, hooks, **kw):
    env = prepare_tools.RunEnvelope(
        task_type="data_prepare", cwd=cand_dir, target="", instruction="x", hooks=hooks, **kw
    )
    return prepare_tools.DataPrepareToolset().tools(env)


def test_an_existing_script_is_only_accepted_with_the_parents_matching_sha(root, tmp_path):
    cand = dp.create_candidate(root, "data/run1.log", sys.executable)
    hooks = dp.make_hooks(cand, remaining=lambda: 600.0)
    cand.script.write_text(GOOD, encoding="utf-8", newline="")
    with pytest.raises(prepare_tools.BadEnvelope):
        _tools(cand.dir, hooks)  # 没有 resume：已有 prepare.py 一律拒绝（第一轮的老规矩）
    import hashlib

    sha = hashlib.sha256(GOOD.encode()).hexdigest()
    carried = {
        "script_sha256": sha,
        "runs_used": 2,
        "checks_run": 1,
        "source_bytes": 100,
        "run_chars": 50,
        "earlier": [],
    }
    for bad in (
        {**carried, "script_sha256": "0" * 64},
        {**carried, "runs_used": prepare_tools.MAX_RUNS + 1},
        {**carried, "checks_run": -1},
        {**carried, "source_bytes": True},
        {k: v for k, v in carried.items() if k != "runs_used"},
    ):
        with pytest.raises(prepare_tools.BadEnvelope):
            _tools(cand.dir, dp.make_hooks(cand, remaining=lambda: 600.0, resume=bad))
    ok_hooks = dp.make_hooks(cand, remaining=lambda: 600.0, resume=carried)
    assert {t.name for t in _tools(cand.dir, ok_hooks)} >= {"edit_file", "finish"}
    assert ok_hooks.extras["usage"]() == {
        "runs_used": 2,
        "checks_run": 1,
        "source_bytes": 100,
        "run_chars": 50,
    }


def test_a_linked_prepare_py_is_never_accepted_as_a_resumed_script(root):
    if os.name == "nt":
        pytest.skip("建符号链接在 Windows 上要特权")
    import hashlib

    cand = dp.create_candidate(root, "data/run1.log", sys.executable)
    real = cand.dir / "real.py"
    real.write_text(GOOD, encoding="utf-8", newline="")
    cand.script.symlink_to(real)
    carried = {
        "script_sha256": hashlib.sha256(GOOD.encode()).hexdigest(),
        "runs_used": 0,
        "checks_run": 0,
        "source_bytes": 0,
        "run_chars": 0,
        "earlier": [],
    }
    with pytest.raises(prepare_tools.BadEnvelope):
        _tools(cand.dir, dp.make_hooks(cand, remaining=lambda: 600.0, resume=carried))


def test_loop_module_still_runs_one_done_event_per_round(root):
    """接着说不改循环：每一轮恰好一条 done。"""
    events: list[dict] = []
    job = start(root, Counting(finish_turns()))
    cand = dp.continue_candidate(job.cand)
    hooks = dp.make_hooks(
        cand,
        remaining=lambda: 600.0,
        resume={
            "script_sha256": job.cand.checked["script_sha256"],
            "runs_used": 0,
            "checks_run": 1,
            "source_bytes": 0,
            "run_chars": 0,
            "earlier": ["a"],
        },
    )
    env = prepare_tools.RunEnvelope(
        task_type="data_prepare",
        cwd=cand.dir,
        target="",
        instruction="x",
        hooks=hooks,
        limits=prepare_tools.PREPARE_LIMITS,
    )
    loop.run(Counting(swap("")), prepare_tools.DataPrepareToolset(), env, events.append)
    assert [e["type"] for e in events].count("done") == 1 and events[-1]["ok"] is True
    dp.remove_dir(cand.dir)


# --------------------------------------------------------------------------- 内置 AI（Tavotto Agent）当整理的连接（ADR 0215 修订 2026-12-07）
_REAL_PICK = ps.pick_connection
HOSTED_PLACEHOLDER = {
    "wire": "anthropic",
    "base_url": "https://ai.tavotto.cn",
    "api_key": "",
    "model": "tavotto-auto",
    "auth": "key",
    "provider_id": "tavotto-agent",
    "hosted": True,
}


class _FakeLease:
    """`hosted_ai.Lease` 的替身：只记「开过没有 / 关了几次」，上限取一个比整理自己的上限更紧的值。"""

    def __init__(self, ok=True, error=None):
        self.ok, self.error, self.closed = ok, error, 0
        self.kind = None
        self._limits = ps.hosted_ai.TaskLimits(
            max_turns=3, max_total_tokens=50_000, max_output_tokens=2048
        )

    def limits(self):
        return self._limits if self.ok else None

    def conn(self):
        return {**HOSTED_PLACEHOLDER, "api_key": "tvk_task_x"} if self.ok else None

    def close(self):
        self.closed += 1


@pytest.fixture
def hosted(monkeypatch):
    """内置 AI 此刻可用：占位连接可取；`lease(kind)` 记下开过的类型并返回 `box["lease"]`。"""
    from tavotto.engine import ai_connections

    box = {"lease": _FakeLease(), "kinds": []}
    monkeypatch.setattr(ai_connections, "builtin_forced", lambda: None)
    monkeypatch.setattr(
        ps.hosted_ai, "virtual_record", lambda: {"hosted": True, "id": "tavotto-agent"}
    )
    monkeypatch.setattr(
        ps.ai_providers, "builtin_conn", lambda rec, model=None: dict(HOSTED_PLACEHOLDER)
    )
    monkeypatch.setattr(ai_connections, "first_key_connection", lambda refresh=False: KEY)
    monkeypatch.setattr(ps.fixsession, "connection", lambda: KEY)

    def fake_lease(kind):
        box["kinds"].append(kind)
        box["lease"].kind = kind
        return box["lease"]

    monkeypatch.setattr(ps.hosted_ai, "lease", fake_lease)
    monkeypatch.setattr(
        ps.fixsession, "build_model", lambda conn: (("MODEL", conn.get("api_key", "")), "RED")
    )
    return box


def test_hosted_is_a_prepare_connection_in_auto_and_the_pinned_choice_is_still_exclusive(
    hosted, monkeypatch
):
    _Choice(monkeypatch, "auto")
    for refresh in (False, True):
        c = ps.resolve_connection(refresh=refresh)
        assert c is not None and c["hosted"] is True and ps.hosted_ai.needs_task(c)
    assert _REAL_PICK()["hosted"] is True, "起会话只问有没有：占位即可，不开网关任务"
    assert hosted["kinds"] == [], "挑连接不联网：不许在这里开任务"
    # 没有内置 AI：照旧用自己的 Key
    monkeypatch.setattr(ps.hosted_ai, "virtual_record", lambda: None)
    assert ps.resolve_connection(refresh=False) == KEY
    monkeypatch.setattr(
        ps.hosted_ai, "virtual_record", lambda: {"hosted": True, "id": "tavotto-agent"}
    )
    # 用户指定了自己的 Key：只用它，绝不换成内置 AI；用户关了：没有
    _Choice(monkeypatch, "connection", "p1")
    monkeypatch.setattr(ps.choice_mod, "connection_by_id", lambda cid: KEY)
    monkeypatch.setattr(ps.choice_mod, "refresh_key", lambda c: c)
    assert ps.resolve_connection(refresh=True) == KEY
    monkeypatch.setattr(ps.choice_mod, "connection_by_id", lambda cid: None)
    assert ps.resolve_connection(refresh=False) is None, "指定的用不了 = 没有，不退到内置 AI"
    _Choice(monkeypatch, "off")
    assert ps.resolve_connection(refresh=False) is None
    # 订阅：用户亲手指定才算（指定了订阅就是订阅，不是内置 AI）
    _Choice(monkeypatch, "connection", "sub:codex")
    monkeypatch.setattr(ps.choice_mod, "connection_by_id", lambda cid: CLI)
    assert ps.resolve_connection(refresh=False) == CLI


def test_make_model_opens_a_data_prepare_task_and_carries_the_lease_and_its_limits(
    hosted, monkeypatch
):
    _Choice(monkeypatch, "auto")
    built = _REAL_MAKE_MODEL()
    model, red = built  # 解包仍是两个
    assert hosted["kinds"] == ["data_prepare"]
    assert model == ("MODEL", "tvk_task_x"), "模型用的是任务通行证，不是占位"
    assert built.lease is hosted["lease"] and built.limits.max_turns == 3
    # 预算被网关下发的上限压一次，墙钟与别的不动
    capped = ps._capped(ps.LIMITS, built.limits)
    assert (capped.max_turns, capped.max_total_tokens, capped.max_output_tokens) == (
        3,
        50_000,
        2048,
    )
    assert capped.max_seconds == ps.LIMITS.max_seconds
    assert ps._capped(ps.LIMITS, None) is ps.LIMITS


@pytest.mark.parametrize(
    "code,reason",
    [
        ("quota_exhausted", "quota"),
        ("daily_limit", "quota"),
        ("kind_disabled", "quota"),  # 服务端还没部署这一类任务
        ("not_entitled", "auth"),
        ("paused", "network"),
        ("network", "network"),
    ],
)
def test_hosted_task_refusal_is_a_closed_failure_code_when_there_is_no_own_key(
    hosted, monkeypatch, code, reason
):
    from tavotto.engine.agent_runner.wires import RunnerFailure

    _Choice(monkeypatch, "auto")
    monkeypatch.setattr(ps.fixsession, "connection", lambda: None)
    # 也没有登录订阅：不声明的话会读到本机真实的登录状态（连接缓存被前面的测试填过时）
    monkeypatch.setattr(ps, "_first_subscription", lambda: None)
    hosted["lease"] = _FakeLease(ok=False, error=ps.hosted_ai.HostedError(code))
    with pytest.raises(RunnerFailure) as f:
        _REAL_MAKE_MODEL()
    assert f.value.reason == reason and reason in ps.AGENT_REASONS


def test_hosted_task_refusal_falls_back_to_the_own_key_only_in_auto(hosted, monkeypatch):
    from tavotto.engine.agent_runner.wires import RunnerFailure

    hosted["lease"] = _FakeLease(ok=False, error=ps.hosted_ai.HostedError("kind_disabled"))
    _Choice(monkeypatch, "auto")
    built = _REAL_MAKE_MODEL()
    assert built.lease is None and built[0] == ("MODEL", ""), "auto：静默退到自己的 Key"
    # 指定了连接时 resolve 不会给出占位；万一给出（不该发生），也不退到别家
    _Choice(monkeypatch, "connection", "p1")
    monkeypatch.setattr(ps.choice_mod, "connection_by_id", lambda cid: dict(HOSTED_PLACEHOLDER))
    monkeypatch.setattr(ps.choice_mod, "refresh_key", lambda c: c)
    with pytest.raises(RunnerFailure) as f:
        _REAL_MAKE_MODEL()
    assert f.value.reason == "quota"


def test_hosted_task_refusal_falls_back_to_the_subscription_when_there_is_no_own_key(
    hosted, monkeypatch
):
    """只登录了订阅的用户：内置 AI 开不成任务时退到订阅，不是「无法连接 AI」；指定了内置 AI 时不换别家。"""
    from tavotto.engine.agent_runner.wires import RunnerFailure

    hosted["lease"] = _FakeLease(ok=False, error=ps.hosted_ai.HostedError("not_entitled"))
    monkeypatch.setattr(ps.fixsession, "connection", lambda: None)
    monkeypatch.setattr(ps, "_first_subscription", lambda: CLI)
    _Choice(monkeypatch, "auto")
    with pytest.raises(ps.UseSubscription) as sub:
        _REAL_MAKE_MODEL()
    assert sub.value.conn == CLI
    _Choice(monkeypatch, "connection", "tavotto-agent")
    with pytest.raises(RunnerFailure) as f:
        _REAL_MAKE_MODEL()
    assert f.value.reason == "auth"


def _hosted_start(root, hosted, monkeypatch, model):
    _Choice(monkeypatch, "auto")
    monkeypatch.setattr(ps, "pick_connection", lambda: dict(HOSTED_PLACEHOLDER))
    monkeypatch.setattr(
        ps, "make_model", lambda: ps._Built(model, ps.NO_REDACTION, hosted["lease"])
    )
    return ps.SESSIONS.start(
        scope=SCOPE, project_root=root, data_rel="data/run1.log", instruction="tidy it"
    )


def test_the_gateway_task_is_closed_after_every_round_however_it_ends(root, hosted, monkeypatch):
    # 成功的一轮
    job = _hosted_start(root, hosted, monkeypatch, Counting(finish_turns()))
    assert pub(job)["state"] == "ready" and hosted["lease"].closed == 1
    # 接着说的下一轮：再开一个任务、再关一次
    hosted["lease"] = _FakeLease()
    ps.SESSIONS.continue_(job.sid, SCOPE, "again", model=None)
    assert hosted["lease"].closed == 1
    # 失败的一轮（模型直接停下、没交结果）
    hosted["lease"] = _FakeLease()
    job2 = _hosted_start(root, hosted, monkeypatch, Counting([turn()]))
    assert pub(job2)["state"] in ("failed", "asking") and hosted["lease"].closed == 1


def test_a_cancel_before_the_round_runs_still_closes_the_gateway_task(root, hosted, monkeypatch):
    _Choice(monkeypatch, "auto")
    monkeypatch.setattr(ps, "pick_connection", lambda: dict(HOSTED_PLACEHOLDER))

    def make():
        job_box["job"].cancel_requested = True  # 开了任务之后、跑之前收到取消
        return ps._Built(Counting(finish_turns()), ps.NO_REDACTION, hosted["lease"])

    job_box: dict = {}
    monkeypatch.setattr(ps, "make_model", make)
    ps.SESSIONS.background = False
    orig = ps.PrepareJob

    def spy_job(*a, **k):
        job_box["job"] = orig(*a, **k)
        return job_box["job"]

    monkeypatch.setattr(ps, "PrepareJob", spy_job)
    job = ps.SESSIONS.start(scope=SCOPE, project_root=root, data_rel="data/run1.log")
    assert pub(job)["state"] == "cancelled" and hosted["lease"].closed == 1


def test_the_round_budget_is_clamped_by_the_gateway_limits(root, hosted, monkeypatch):
    seen = {}

    class Probe(Counting):
        pass

    real_agent = ps._agent

    def spy_agent(job, model, redactor, limits):
        seen["limits"] = limits
        return real_agent(job, model, redactor, limits)

    monkeypatch.setattr(ps, "_agent", spy_agent)
    _hosted_start(root, hosted, monkeypatch, Probe(finish_turns()))
    assert seen["limits"].max_turns <= 3 and seen["limits"].max_output_tokens <= 2048
