"""「让 AI 整理数据」的对话走 HTTP 的那一面（ADR 0215 修订 2026-12-01）：AI 反问 → `asking` → 取对话记录 → 回复 → `ready`，
以及这些文字**不出现在**轮询、日志、遥测、任务历史库和候选目录之外的磁盘上（沿用 `test_ai_data_prepare_no_leak` 的看护办法）。
离线：剧本模型，不联网、不读真实密钥。
"""

# ruff: noqa: F811 - `watch` / `api` 是导入的 fixture，用例参数同名
from __future__ import annotations

import json

from test_ai_data_prepare import call, turn
from test_ai_data_prepare_api import (  # noqa: F401 - fixture
    _adapter_registration_is_cleaned,
    api,
    post,
    use_model,
)
from test_ai_data_prepare_no_leak import OK_SCRIPT, assert_nothing_leaked, watch  # noqa: F401
from test_ai_data_prepare_session import Counting, finish_turns

WORDS = "ZZ_DLG_WORDS_7Q"
QUESTION = "ZZ_DLG_QUESTION_7Q per frame or per atom?"
NOTE = "ZZ_DLG_NOTE_7Q looking"
REPLY = "ZZ_DLG_REPLY_7Q per frame"
SUMMARY = "ZZ_DLG_SUMMARY_7Q"
MARKS = ("ZZ_DLG_WORDS_7Q", "ZZ_DLG_QUESTION_7Q", "ZZ_DLG_NOTE_7Q", "ZZ_DLG_REPLY_7Q", SUMMARY)

ASK = [
    turn(call("sample_file", path="source/data/run1.log", mode="head"), text=NOTE),
    turn(call("ask_user", question=QUESTION)),
]


def test_ask_reply_over_http_and_the_words_stay_in_memory(watch, monkeypatch, tmp_path):
    (_m, client, _figs, _state), sent, caplog = watch
    box = use_model(monkeypatch, Counting(ASK))
    out = post(
        client, "/api/ai/data-prepare/start", {"data": "data/run1.log", "instruction": WORDS}
    ).get_json()
    sid = out["sid"]
    assert out["state"] == "asking" and out["question"] is True
    polled = client.get(f"/api/ai/data-prepare/{sid}")
    assert polled.status_code == 200
    assert not any(m in json.dumps(polled.get_json()) for m in MARKS), "轮询不带任何文字"

    got = client.get(f"/api/ai/data-prepare/{sid}/transcript")
    assert got.status_code == 200 and got.headers["Cache-Control"] == "no-store"
    body = got.get_json()
    assert body["rev"] == polled.get_json()["transcript_rev"]
    kinds = [(i["kind"], i.get("role") or i.get("code") or "") for i in body["items"]]
    assert kinds == [
        ("user", ""),
        ("ai", "note"),
        ("step", "reading"),
        ("ai", "question"),
        ("end", ""),
    ]
    assert body["items"][0]["text"] == WORDS and body["items"][3]["text"] == QUESTION

    box["model"] = Counting(
        [turn(call("create_file", content=OK_SCRIPT)), turn(call("finish", summary=SUMMARY))]
    )
    r = post(client, f"/api/ai/data-prepare/{sid}/continue", {"instruction": REPLY})
    assert r.status_code == 200 and r.get_json()["state"] == "ready"
    assert r.get_json()["round"] == 2 and r.get_json()["question"] is False
    after = client.get(f"/api/ai/data-prepare/{sid}/transcript").get_json()["items"]
    assert [i["text"] for i in after if i["kind"] == "user"] == [WORDS, REPLY]
    assert after[-2]["role"] == "summary" and after[-2]["text"] == SUMMARY

    assert_nothing_leaked(tmp_path, sent, caplog, marks=MARKS)


def test_the_transcript_needs_both_switches_and_the_right_project(api, monkeypatch):
    _m, client, _figs, state = api
    use_model(monkeypatch, Counting(finish_turns()))
    sid = post(client, "/api/ai/data-prepare/start", {"data": "data/run1.log"}).get_json()["sid"]
    assert client.get(f"/api/ai/data-prepare/{sid}/transcript").status_code == 200
    missing = client.get("/api/ai/data-prepare/000000000000/transcript")
    assert missing.status_code == 404 and missing.get_json()["code"] == "prepare_not_found"
    state["prepare"] = False
    off = client.get(f"/api/ai/data-prepare/{sid}/transcript")
    assert off.status_code == 404 and off.get_json()["code"] == "prepare_disabled"
