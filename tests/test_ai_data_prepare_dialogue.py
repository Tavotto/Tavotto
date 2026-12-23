"""「让 AI 整理数据」的对话（ADR 0215 修订 2026-12-01）：AI 可以问用户一句并等回复、没做成之后可以在同一个会话里接着说、
界面拿得到对话记录（用户的话 / AI 做的每一步 / AI 的话）。离线：剧本模型，脚本真的在受保护子进程里跑；不联网、不读真实密钥。

判据的主语：会话表的状态、对话记录的内容、模型下一轮**实际收到的首条消息**、磁盘上的候选目录（不是函数有没有被调用）。
没有 sleep / 轮询断言（同步模式）。
"""

# ruff: noqa: F811 - `root` / `_isolated` 是从 test_ai_data_prepare_session 导入的 fixture，用例参数同名
from __future__ import annotations

import json

import pytest

from tavotto.engine import ai_data_prepare as dp, ai_data_prepare_session as ps
from tavotto.engine.agent_runner import prepare_tools
from tavotto.engine.agent_runner.redact import Redactor
from test_ai_data_prepare import END, GOOD, call, tree, turn
from test_ai_data_prepare_session import (  # noqa: F401
    SCOPE,
    Counting,
    Hook,
    _isolated,
    finish_turns,
    pub,
    root,
    start,
    swap,
)

QUESTION = "ZQXQUESTION per frame or per atom?"
ASK = [
    turn(call("sample_file", path="source/data/run1.log", mode="head")),
    turn(call("ask_user", question=QUESTION)),
]


class Peek(Counting):
    """另记下它这一轮收到的首条消息。"""

    def __init__(self, turns):
        super().__init__(turns)
        self.first = None

    def complete(self, *, history, **kw):
        if self.first is None:
            self.first = history[0].text
        return super().complete(history=history, **kw)


def items(job, kind=None):
    got = ps.SESSIONS.transcript(job.sid, SCOPE)["items"]
    return [i for i in got if kind is None or i["kind"] == kind]


# --------------------------------------------------------------------------- AI 反问
def test_ask_user_ends_the_round_waiting_for_a_reply_not_failed(root):
    before = tree(root)
    job = start(root, Counting(ASK), instruction="FIRST-REQUEST")
    p = pub(job)
    assert p["state"] == "asking" and p["question"] is True and p["reason"] == ""
    assert not p["has_result"] and "result" not in p
    assert ps.SESSIONS.table_path(job.sid, SCOPE) is None
    with pytest.raises(ps.SessionError) as e:
        ps.SESSIONS.adopt(job.sid, SCOPE, root)
    assert e.value.code == "prepare_not_ready"
    assert not list(dp.PREPARE_DIR.iterdir()), "等回复期间不留候选目录"
    assert tree(root) == before
    asked = [i for i in items(job, "ai") if i["role"] == "question"]
    assert [i["text"] for i in asked] == [QUESTION]
    assert items(job, "end") == [{"kind": "end", "round": 1, "ok": False, "reason": "asked"}]


def test_the_reply_runs_in_the_same_session_and_the_model_sees_the_conversation(root):
    job = start(root, Counting(ASK), instruction="FIRST-REQUEST")
    model = Peek(finish_turns())
    again = ps.SESSIONS.continue_(job.sid, SCOPE, "REPLY-PER-FRAME", model=model)
    assert again is job
    p = pub(job)
    assert p["state"] == "ready" and p["round"] == 2 and p["question"] is False
    text = model.first
    assert "FIRST-REQUEST" in text and QUESTION in text and "REPLY-PER-FRAME" in text
    assert text.index("FIRST-REQUEST") < text.index(QUESTION) < text.index("REPLY-PER-FRAME")
    assert "Script to create" in text and "already exists" not in text
    assert (
        ps.SESSIONS.table_path(job.sid, SCOPE)
        .read_text(encoding="utf-8")
        .startswith("time_s,temp_c")
    )
    assert len(list(dp.PREPARE_DIR.iterdir())) == 1


def test_asking_with_a_ready_result_keeps_the_result_and_the_next_round_edits_the_script(root):
    job = start(root, Counting(finish_turns()), instruction="FIRST-REQUEST")
    table = ps.SESSIONS.table_path(job.sid, SCOPE).read_bytes()
    ps.SESSIONS.continue_(
        job.sid,
        SCOPE,
        "SECOND-REQUEST",
        model=Counting([turn(call("ask_user", question=QUESTION))]),
    )
    p = pub(job)
    assert p["state"] == "ready" and p["has_result"] and p["question"] is True
    assert p["last_round"] == {"ok": False, "reason": "asked"}
    assert ps.SESSIONS.table_path(job.sid, SCOPE).read_bytes() == table, "上一轮的结果原样可用"
    model = Peek(swap(""))
    ps.SESSIONS.continue_(job.sid, SCOPE, "THIRD-REPLY", model=model)
    text = model.first
    assert "already exists" in text
    for want in ("FIRST-REQUEST", "SECOND-REQUEST", QUESTION, "THIRD-REPLY"):
        assert want in text, want
    assert pub(job)["state"] == "ready" and pub(job)["question"] is False
    assert (
        ps.SESSIONS.table_path(job.sid, SCOPE).read_text(encoding="utf-8").startswith("t_s,temp_c")
    )


def test_a_bad_question_is_a_tool_error_and_the_round_goes_on(root):
    turns = [turn(call("ask_user", question="   ")), *finish_turns()]
    job = start(root, Counting(turns))
    assert pub(job)["state"] == "ready" and pub(job)["question"] is False


def test_a_choice_question_carries_its_options_and_the_model_sees_them_next_round(root):
    opts = ["ZQXOPT per frame", "  ZQXOPT   per atom  ", "ZQXOPT per frame"]
    job = start(root, Counting([turn(call("ask_user", question=QUESTION, options=opts))]))
    (asked,) = [i for i in items(job, "ai") if i["role"] == "question"]
    assert asked["options"] == ["ZQXOPT per frame", "ZQXOPT per atom"], "去空白、去重"
    assert "ZQXOPT" not in json.dumps(pub(job)), "轮询不带选项的字"
    model = Peek(finish_turns())
    ps.SESSIONS.continue_(job.sid, SCOPE, "ZQXOPT per atom", model=model)
    assert "ZQXOPT per frame | ZQXOPT per atom" in model.first
    assert pub(job)["state"] == "ready"


def test_an_open_question_has_no_options_key(root):
    job = start(root, Counting([turn(call("ask_user", question=QUESTION))]))
    (asked,) = [i for i in items(job, "ai") if i["role"] == "question"]
    assert "options" not in asked


@pytest.mark.parametrize(
    "bad",
    [["only one"], ["a", "a"], ["a", "b", "c", "d", "e"], "a,b", ["a", 2], ["", "  "]],
)
def test_bad_options_are_a_tool_error_and_the_round_goes_on(root, bad):
    turns = [turn(call("ask_user", question=QUESTION, options=bad)), *finish_turns()]
    job = start(root, Counting(turns))
    assert pub(job)["state"] == "ready" and pub(job)["question"] is False


def test_a_long_option_is_cut(root):
    opts = ["x" * 500, "short"]
    job = start(root, Counting([turn(call("ask_user", question=QUESTION, options=opts))]))
    (asked,) = [i for i in items(job, "ai") if i["role"] == "question"]
    assert [len(o) for o in asked["options"]] == [prepare_tools.ASK_OPTION_MAX_CHARS, 5]


def test_a_long_question_is_cut(root):
    job = start(root, Counting([turn(call("ask_user", question="q" * 5000))]))
    (asked,) = [i for i in items(job, "ai") if i["role"] == "question"]
    assert len(asked["text"]) == prepare_tools.ASK_MAX_CHARS


def test_asking_after_a_passed_check_still_waits_for_the_reply(root):
    """先 `check` 通过、再 `ask_user`：是在等回复，不是交了结果（问题不许被当成总结、候选不许被收成 ready）。"""
    turns = [
        turn(call("create_file", content=GOOD)),
        turn(call("check")),
        turn(call("ask_user", question=QUESTION)),
    ]
    job = start(root, Counting(turns))
    p = pub(job)
    assert p["state"] == "asking" and p["question"] is True and not p["has_result"]
    assert ps.SESSIONS.table_path(job.sid, SCOPE) is None
    assert not list(dp.PREPARE_DIR.iterdir())
    assert [i["role"] for i in items(job, "ai")] == ["question"]


def test_a_closing_question_without_the_tool_is_a_question_too(root):
    job = start(root, Counting([{**END, "text": "Which sheet do you mean?"}]))
    p = pub(job)
    assert p["state"] == "asking" and p["question"] is True
    assert [i["role"] for i in items(job, "ai")] == ["question"]


# --------------------------------------------------------------------------- 没做成之后接着说
def test_after_a_failed_first_round_the_same_session_can_go_on_and_remembers_the_request(root):
    job = start(root, Counting([END]), instruction="FIRST-REQUEST")
    assert pub(job)["state"] == "failed" and pub(job)["reason"] == "check_not_passed"
    model = Peek(finish_turns())
    again = ps.SESSIONS.continue_(job.sid, SCOPE, "TRY-AGAIN", model=model)
    assert again is job and pub(job)["state"] == "ready" and pub(job)["round"] == 2
    assert "FIRST-REQUEST" in model.first and "TRY-AGAIN" in model.first
    assert "Script to create" in model.first


def test_after_a_cancelled_first_round_the_next_round_does_not_repeat_the_cancelled_request(root):
    def on_request(n):
        if n == 2:  # 已经写了脚本，第二次请求之前用户点了取消
            ps.SESSIONS.cancel(next(iter(ps.SESSIONS._by_id)), SCOPE)

    job = start(root, Hook(finish_turns(), on_request), instruction="CANCELLED-REQUEST")
    assert pub(job)["state"] == "cancelled"
    model = Peek(finish_turns())
    ps.SESSIONS.continue_(job.sid, SCOPE, "NEW-REQUEST", model=model)
    assert pub(job)["state"] == "ready"
    assert "NEW-REQUEST" in model.first and "CANCELLED-REQUEST" not in model.first
    # 再接着说一轮：取消的那一句也不许出现在「脚本已回答的请求」里
    third = Peek(swap(""))
    ps.SESSIONS.continue_(job.sid, SCOPE, "THIRD-REQUEST", model=third)
    assert "NEW-REQUEST" in third.first and "CANCELLED-REQUEST" not in third.first


def test_limits_keep_counting_through_a_question_and_a_failure(root):
    job = start(root, Counting(ASK))
    used = dict(job.used)
    assert used["source_bytes"] > 0 and used["turns"] == 2
    seen = {}
    real = dp.make_hooks

    def spy(cand, **kw):
        seen["resume"] = kw.get("resume")
        return real(cand, **kw)

    dp.make_hooks = spy
    try:
        ps.SESSIONS.continue_(job.sid, SCOPE, "reply", model=Counting(finish_turns()))
    finally:
        dp.make_hooks = real
    r = seen["resume"]
    assert r["script_sha256"] is None and r["source_bytes"] == used["source_bytes"]
    assert job.used["turns"] == used["turns"] + 2


def test_an_adopted_or_running_session_cannot_be_continued(root):
    job = start(root, Counting(finish_turns()))
    ps.SESSIONS.adopt(job.sid, SCOPE, root)
    with pytest.raises(ps.SessionError) as e:
        ps.SESSIONS.continue_(job.sid, SCOPE, "x", model=Counting([]))
    assert e.value.code == "prepare_not_ready"


def test_a_reply_whose_data_file_is_gone_leaves_the_session_as_it_was(root):
    job = start(root, Counting(ASK), instruction="FIRST-REQUEST")
    (root / "data" / "run1.log").unlink()
    none = Counting([])
    with pytest.raises((ps.SessionError, dp.PrepareError)):
        ps.SESSIONS.continue_(job.sid, SCOPE, "reply", client_request_id="rid-aaaaaaaa", model=none)
    p = pub(job)
    assert (
        p["state"] == "asking" and p["round"] == 1 and p["question"] is True and none.requests == 0
    )
    assert [i["text"] for i in items(job, "user")] == ["FIRST-REQUEST"]


# --------------------------------------------------------------------------- 对话记录
def test_the_transcript_lists_the_words_the_steps_and_how_each_round_ended(root):
    turns = [
        turn(
            call("sample_file", path="source/data/run1.log", mode="head"),
            text="ZQXNOTE looking at the file",
        ),
        turn(call("sample_file", path="source/data/run1.log", mode="tail")),
        turn(call("create_file", content=GOOD)),
        turn(call("finish", summary="ZQXSUMMARY thirty rows")),
    ]
    job = start(root, Counting(turns), instruction="FIRST-REQUEST")
    got = items(job)
    assert got[0] == {"kind": "user", "round": 1, "text": "FIRST-REQUEST", "default": False}
    steps = [(i["code"], i["n"], i["ok"]) for i in got if i["kind"] == "step"]
    assert steps == [("reading", 2, True), ("writing", 1, True), ("checking", 1, True)]
    ai = [(i["role"], i["text"]) for i in got if i["kind"] == "ai"]
    assert ai == [("note", "ZQXNOTE looking at the file"), ("summary", "ZQXSUMMARY thirty rows")]
    assert got[-1] == {"kind": "end", "round": 1, "ok": True, "reason": ""}
    assert pub(job)["transcript_rev"] == ps.SESSIONS.transcript(job.sid, SCOPE)["rev"] > 0


def test_an_empty_request_is_shown_as_the_default_not_as_the_english_prompt(root):
    job = start(root, Counting(finish_turns()), instruction="  ")
    (said,) = items(job, "user")
    assert said == {"kind": "user", "round": 1, "text": "", "default": True}


def test_the_poll_carries_no_words_only_a_flag_and_a_counter(root):
    job = start(root, Counting(ASK), instruction="ZQXREQUEST what")
    blob = json.dumps(pub(job), ensure_ascii=False)
    assert "ZQX" not in blob
    assert type(pub(job)["question"]) is bool and type(pub(job)["transcript_rev"]) is int


def test_ai_words_pass_the_connection_secret_filter_before_they_are_kept(root):
    secret = "sk-zqx-SECRET-0123456789"
    turns = [turn(call("ask_user", question=f"is {secret} your key?"), text=f"note {secret}")]
    job = start(root, Counting(turns), redactor=Redactor(secret))
    blob = json.dumps(ps.SESSIONS.transcript(job.sid, SCOPE), ensure_ascii=False)
    assert secret not in blob and "your key?" in blob


def test_a_secret_cut_by_the_length_limits_is_filtered_before_it_is_cut(root):
    """密钥比选项 / 问题的长度上限还长、或正好跨过截断位置：先过滤再截断，留下的不是密钥的前缀。"""
    secret = "sk-zqx-" + "S3CR3T" * 20  # 127 个字符，超过选项的 60 字上限
    question = "q" * (prepare_tools.ASK_MAX_CHARS - 10) + " " + secret
    turns = [turn(call("ask_user", question=question, options=[secret, f"use {secret}", "plain"]))]
    job = start(root, Counting(turns), redactor=Redactor(secret))
    blob = json.dumps(ps.SESSIONS.transcript(job.sid, SCOPE), ensure_ascii=False)
    assert "S3CR3T" not in blob and "sk-zqx" not in blob
    model = Peek(finish_turns())
    ps.SESSIONS.continue_(job.sid, SCOPE, "plain", model=model, redactor=Redactor(secret))
    assert "S3CR3T" not in model.first


def test_the_transcript_of_another_project_is_not_found(root):
    job = start(root, Counting(ASK))
    with pytest.raises(ps.SessionError) as e:
        ps.SESSIONS.transcript(job.sid, "proj-B")
    assert e.value.code == "prepare_not_found"


def test_the_transcript_is_bounded(root, monkeypatch):
    monkeypatch.setattr(ps, "TRANSCRIPT_MAX", 4)
    turns = [
        turn(call("sample_file", path="source/data/run1.log", mode="head"), text="a"),
        turn(call("create_file", content=GOOD), text="b"),
        turn(call("check"), text="c"),
        turn(call("finish", summary="d")),
    ]
    job = start(root, Counting(turns))
    assert len(items(job)) == 4 and items(job)[-1]["kind"] == "end"


# --------------------------------------------------------------------------- 找回
def test_a_waiting_session_is_found_again_for_its_data_file(root):
    job = start(root, Counting(ASK))
    found = ps.SESSIONS.find_live(SCOPE, "data/run1.log")
    assert found is not None and found["sid"] == job.sid and found["state"] == "asking"


# --------------------------------------------------------------------------- 一次问几件事（ADR 0245 第三期）
FIELDS = [
    {"label": "ZQXF 用哪组", "options": ["第一组", "  第二组 ", "第一组"], "initial": "第二组"},
    {"label": "ZQXF 误差", "options": ["SD", "SEM"], "initial": "95% CI"},
]


def test_a_form_question_carries_its_fields_and_the_model_sees_them_next_round(root):
    job = start(root, Counting([turn(call("ask_user", question=QUESTION, fields=FIELDS))]))
    (asked,) = [i for i in items(job, "ai") if i["role"] == "question"]
    assert asked["fields"] == [
        {"label": "ZQXF 用哪组", "options": ["第一组", "第二组"], "initial": "第二组"},
        {
            "label": "ZQXF 误差",
            "options": ["SD", "SEM"],
            "initial": "SD",
        },  # initial 不在选项里 = 第一个
    ]
    assert "options" not in asked
    assert pub(job)["state"] == "asking" and "ZQXF" not in json.dumps(pub(job)), "轮询不带表单的字"
    model = Peek(finish_turns())
    ps.SESSIONS.continue_(job.sid, SCOPE, "（ZQXF 用哪组：第二组；ZQXF 误差：SEM）", model=model)
    assert "ZQXF 用哪组: 第一组 | 第二组; ZQXF 误差: SD | SEM" in model.first
    assert pub(job)["state"] == "ready"


@pytest.mark.parametrize(
    "bad",
    [
        [],  # 0 项
        [{"label": f"L{i}", "options": ["a", "b"]} for i in range(5)],  # 5 项
        [{"label": "L", "options": ["a"]}],  # 只有一个选项
        [{"label": "L", "options": list("abcdefg")}],  # 7 个选项
        [{"label": "", "options": ["a", "b"]}],
        [{"options": ["a", "b"]}],
        [{"label": "L", "options": "a,b"}],
        [{"label": "L", "options": ["a", "b"]}, {"label": "L", "options": ["c", "d"]}],  # 同名
        "L: a, b",
    ],
)
def test_bad_fields_are_a_tool_error_and_the_round_goes_on(root, bad):
    turns = [turn(call("ask_user", question=QUESTION, fields=bad)), *finish_turns()]
    job = start(root, Counting(turns))
    assert pub(job)["state"] == "ready" and pub(job)["question"] is False


def test_options_and_fields_together_are_a_tool_error(root):
    turns = [
        turn(call("ask_user", question=QUESTION, options=["a", "b"], fields=FIELDS[1:])),
        *finish_turns(),
    ]
    job = start(root, Counting(turns))
    assert pub(job)["state"] == "ready" and pub(job)["question"] is False


def test_form_words_pass_the_secret_filter(root):
    secret = "sk-zqx-SECRET-0123456789"
    flds = [{"label": f"key {secret}", "options": [secret, "plain"], "initial": secret}]
    job = start(
        root,
        Counting([turn(call("ask_user", question=QUESTION, fields=flds))]),
        redactor=Redactor(secret),
    )
    blob = json.dumps(ps.SESSIONS.transcript(job.sid, SCOPE), ensure_ascii=False)
    assert secret not in blob and "plain" in blob
