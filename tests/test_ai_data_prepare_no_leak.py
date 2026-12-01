# ruff: noqa: F811, F401 - `api` / `_adapter_registration_is_cleaned` 是从别的测试文件导入的 fixture
"""「让 AI 整理数据」不把脚本内容 / 脚本报错 / 用户的话写进日志、遥测、任务历史库、候选目录以外的任何文件（#2429 对维护者的承诺的长期看护）。

做法：假模型写的脚本里带独特标记（注释里一个、报错信息里一个、用户的话里一个），跑完一轮之后在下面几处**按字节**找：
全程不清空的 caplog（root logger DEBUG）、遥测载荷、任务历史库（库文件字节 + 所有表的全部行 + `ai_tasks.load` + `sessions` 行的 `transcript` / `prompt` 列）、
数据目录 / 配置目录 / 项目目录下候选目录（`cache/ai_prepare/…`）之外的所有文件。候选目录里有脚本是设计（会话在时它就在那）。
真实 HTTP 模型的请求体日志不在范围内（测试不调真模型）。
"""

from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path

import pytest

from tavotto.engine import (
    ai_data_prepare as dp,
    ai_data_prepare_session as ps,
    ai_history,
    ai_tasks,
    telemetry,
)
from test_ai_data_prepare import GOOD, call, turn
from test_ai_data_prepare_api import (  # noqa: F401 - fixture
    _adapter_registration_is_cleaned,
    api,
    post,
    use_model,
)
from test_ai_data_prepare_session import Counting, Hook, finish_turns

SCRIPT_MARK = "ZZ_SCRIPT_MARK_7Q"
ERROR_MARK = "ZZ_ERROR_MARK_7Q"
CONT_MARK = "ZZ_CONTINUE_MARK_7Q"
WORDS_MARK = "ZZ_WORDS_MARK_7Q"
ALL_MARKS = (SCRIPT_MARK, ERROR_MARK, CONT_MARK, WORDS_MARK)

OK_SCRIPT = f"# {SCRIPT_MARK}\n" + GOOD
BAD_SCRIPT = f'# {SCRIPT_MARK}\nraise RuntimeError("{ERROR_MARK}")\n'


@pytest.fixture
def watch(api, monkeypatch, caplog):
    """起点：捕获遥测、把 root logger 开到 DEBUG（之后一次都不清空）。"""
    sent: list = []
    monkeypatch.setattr(telemetry, "capture", lambda *a, **k: sent.append((a, k)) or True)
    caplog.set_level(logging.DEBUG)
    return api, sent, caplog


def _history_text() -> tuple[bytes, str, str, str]:
    """`(库文件字节, 所有表全部行, `sessions` 的 transcript / prompt 列, `ai_tasks.load` 全部内容)`。"""
    db = Path(ai_history.DB_PATH)
    raw = db.read_bytes() if db.exists() else b""
    rows, cols, loaded = [], [], []
    if db.exists():
        con = sqlite3.connect(db)
        try:
            for (table,) in con.execute("select name from sqlite_master where type='table'"):
                rows += [repr(r) for r in con.execute(f"select * from {table}")]
            cols = [repr(r) for r in con.execute("select transcript, prompt from sessions")]
            ids = [r[0] for r in con.execute("select id from sessions")]
        finally:
            con.close()
        loaded = [json.dumps(ai_tasks.load(i), default=str) for i in ids]
    return raw, "".join(rows), "".join(cols), "".join(loaded)


def assert_nothing_leaked(tmp_path: Path, sent: list, caplog, marks=ALL_MARKS) -> None:
    raw, rows, cols, loaded = _history_text()
    log_blob = caplog.text + "".join(str(r.__dict__) for r in caplog.records)
    telemetry_blob = json.dumps(sent, default=str)
    candidates = (tmp_path / "cache" / "ai_prepare").resolve()
    for mark in marks:
        assert mark not in log_blob, f"{mark} 出现在日志里"
        assert mark not in telemetry_blob, f"{mark} 出现在遥测里"
        assert mark.encode() not in raw, f"{mark} 出现在历史库文件里"
        assert mark not in rows, f"{mark} 出现在历史库某行里"
        assert mark not in cols, f"{mark} 出现在 sessions.transcript / prompt 里"
        assert mark not in loaded, f"{mark} 出现在 ai_tasks.load 里"
        for p in tmp_path.rglob("*"):
            if p.is_file() and candidates not in p.resolve().parents:
                assert mark.encode() not in p.read_bytes(), f"{mark} 出现在 {p.name}"
    assert sent == [], "本功能不发任何遥测"


def _results_seen(model) -> str:
    return "".join(repr(x) for step in model.seen for x in step)


def test_ready_round_leaves_no_script_or_words_outside_the_candidate_dir(
    watch, monkeypatch, tmp_path
):
    (_m, client, _figs, _state), sent, caplog = watch
    model = Counting(finish_turns(OK_SCRIPT))
    use_model(monkeypatch, model)
    out = post(
        client, "/api/ai/data-prepare/start", {"data": "data/run1.log", "instruction": WORDS_MARK}
    ).get_json()
    assert out["state"] == "ready"
    cands = list((tmp_path / "cache" / "ai_prepare").glob("*/prepare.py"))
    assert len(cands) == 1 and SCRIPT_MARK in cands[0].read_text(
        encoding="utf-8"
    )  # 候选里有，是设计
    assert_nothing_leaked(tmp_path, sent, caplog)


def test_failed_round_with_a_raising_script_leaves_nothing(watch, monkeypatch, tmp_path):
    (_m, client, _figs, _state), sent, caplog = watch
    model = Counting(
        [
            turn(call("create_file", content=BAD_SCRIPT)),
            turn(call("run_python", source="data/run1.log")),
            turn(call("finish", summary="done")),
        ]
    )
    use_model(monkeypatch, model)
    out = post(
        client, "/api/ai/data-prepare/start", {"data": "data/run1.log", "instruction": WORDS_MARK}
    ).get_json()
    assert out["state"] == "failed"
    # 自检：报错标记确实作为工具结果到过模型——「没出现」不是因为脚本没跑
    assert ERROR_MARK in _results_seen(model)
    assert_nothing_leaked(tmp_path, sent, caplog)


def test_continue_round_with_a_new_script_and_new_words_leaves_nothing(
    watch, monkeypatch, tmp_path
):
    (_m, client, _figs, _state), sent, caplog = watch
    box = use_model(monkeypatch, Counting(finish_turns(OK_SCRIPT)))
    sid = post(
        client, "/api/ai/data-prepare/start", {"data": "data/run1.log", "instruction": WORDS_MARK}
    ).get_json()["sid"]
    box["model"] = Counting(
        [
            turn(call("read_file", path="prepare.py")),
            turn(call("edit_file", old="import csv", new=f"import csv  # {CONT_MARK}")),
            turn(call("finish", summary="renamed")),
        ]
    )
    r = post(client, f"/api/ai/data-prepare/{sid}/continue", {"instruction": CONT_MARK + " words"})
    assert r.status_code == 200 and r.get_json()["round"] == 2 and r.get_json()["state"] == "ready"
    cands = list((tmp_path / "cache" / "ai_prepare").glob("*/prepare.py"))
    assert len(cands) == 1 and CONT_MARK in cands[0].read_text(encoding="utf-8")
    assert_nothing_leaked(tmp_path, sent, caplog)


def test_cancelled_round_leaves_no_trace_even_in_the_data_dir(watch, monkeypatch, tmp_path):
    (_m, client, _figs, _state), sent, caplog = watch

    def cancel_second(n):
        if n == 2:  # 脚本已经写了，第二次请求之前用户点了取消
            job = ps.SESSIONS._by_id[next(reversed(ps.SESSIONS._by_id))]
            ps.SESSIONS.cancel(job.sid, job.scope)

    use_model(monkeypatch, Hook(finish_turns(OK_SCRIPT), cancel_second))
    out = post(
        client, "/api/ai/data-prepare/start", {"data": "data/run1.log", "instruction": WORDS_MARK}
    ).get_json()
    assert out["state"] == "cancelled"
    assert not list((tmp_path / "cache" / "ai_prepare").iterdir())  # 候选目录已清掉
    assert_nothing_leaked(tmp_path, sent, caplog)
    # 取消之后连候选目录里也没有（上面的扫描只豁免候选目录，所以这里再单独核一次）
    for p in tmp_path.rglob("*"):
        if p.is_file():
            assert SCRIPT_MARK.encode() not in p.read_bytes(), p.name
