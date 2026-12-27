# ruff: noqa: F811 - project 是测试夹具
"""问卷交叉表的回答选项是单元格内容：发给 AI 的摘要里换成占位名，回来时换回本机列名。

判据的主语是外发的那段文字：「读懂数据」的两种请求、给 Agent / MCP 的数据清单与出备选回包。
"""

from __future__ import annotations

import json
import re
import threading
from types import SimpleNamespace

import pytest

from tavotto.engine import (
    ai_data_chat as chat,
    ai_data_figure as adf,
    ai_data_model as model,
    ai_data_overview,
    ai_data_roles as roles,
    ai_data_service as svc,
)
from tavotto.engine.agent_runner import data_figure_tools as dft, loop, tools
from tests import test_ai_data_station_profiles as station_profiles
from tests.test_ai_data_notebook_runs import run
from tests.test_ai_data_survey import codes, pad, survey
from tests.test_ai_data_xlsx_layers import book, read


def yes_no():
    rows = [["Participant type", "Income_cat", "Attitude_Cat"]]
    for group, n, k in (("Staff", 5, 2), ("Others", 8, 6)):
        rows += [[group, f"Range{i % 3}", "Yes" if i < k else "No"] for i in range(n)]
    return rows


#: 表 → 外发里不许出现的选项写法（含数字选项）
CASES = {
    "words": (survey, ("Support", "Do not support")),
    "yes_no": (yes_no, ("Yes", "· No")),
    "numbers": (codes, ("Code 1", "Code 2", "Code 3")),
}


def table(tmp_path, source):
    path = book(tmp_path, pad(source()))
    summary = read(path)
    return path, summary, adf.TableEntry(path.name, "Raw", False, summary)


def outbound(tmp_path, path, summary, entry):
    """这张表发给 AI 的每一段摘要文字。"""
    profile = adf.FolderProfile((entry,), (), False, None)
    return {
        "understanding": roles.build_request(entry, summary, None)[1],
        "model": model.build_request(profile).user,
        "agent_list": svc.listing_text(tmp_path, None),
        "mcp_inspect": json.dumps(svc.inspect(tmp_path), ensure_ascii=False),
        "propose": json.dumps(
            svc.agent_view(
                svc.propose(tmp_path, folder=None, table=path.name, render="lazy", understand=False)
            ),
            ensure_ascii=False,
        ),
    }


@pytest.mark.parametrize("name", CASES)
def test_answer_options_never_leave_in_a_column_name(tmp_path, name):
    source, forbidden = CASES[name]
    path, summary, entry = table(tmp_path, source)
    assert any(word in " ".join(summary.columns) for word in forbidden)  # 本机仍是原名
    for where, text in outbound(tmp_path, path, summary, entry).items():
        assert re.search(r"option \d \(%\)", text), where
        for word in forbidden:
            assert word not in text, (where, word)


def test_a_placeholder_named_by_the_agent_means_the_local_column(tmp_path, monkeypatch):
    path, summary, _entry = table(tmp_path, survey)
    neutral = list(adf.option_aliases(summary).values())
    seen = {}
    real = svc.ai_data_propose.propose

    def spy(root, **kw):
        seen.update(kw)
        return real(root, **kw)

    monkeypatch.setattr(svc.ai_data_propose, "propose", spy)
    out = svc.propose(
        tmp_path,
        folder=None,
        table=path.name,
        render="lazy",
        understand=False,
        answers={"y": neutral, "axes": "user"},
    )
    assert seen["answers"]["y"] == summary.columns[1:]
    assert out["kind"] == "candidates" and out["roles"]["y"] == neutral, out
    svc.propose(
        tmp_path,
        folder=None,
        table=path.name,
        render="lazy",
        understand=False,
        hint=f"compare {neutral[0]}",
    )
    assert seen["hint"] == f"compare {summary.columns[1]}"


@pytest.mark.parametrize("name", CASES)
def test_masking_does_not_depend_on_reading_the_table_again(tmp_path, monkeypatch, name):
    """表在出备选之后读不了了（被改动 / 占用 / 删掉）：回包与清单照样不带选项。"""
    source, forbidden = CASES[name]
    path, _summary, _entry = table(tmp_path, source)
    real = svc.ai_data_propose.propose

    def fail(*_a, **_k):
        raise OSError("gone")

    def then_unreadable(root, **kw):
        out = real(root, **kw)
        monkeypatch.setattr(adf, "inspect_data_source", fail)
        monkeypatch.setattr(adf, "profile_folder", fail)
        return out

    monkeypatch.setattr(svc.ai_data_propose, "propose", then_unreadable)
    out = svc.propose(tmp_path, folder=None, table=path.name, render="lazy", understand=False)
    text = json.dumps(svc.agent_view(out), ensure_ascii=False)
    assert re.search(r"option \d \(%\)", text)
    for word in forbidden:
        assert word not in text, word


def test_a_placeholder_shared_by_two_different_columns_is_not_guessed(tmp_path, monkeypatch):
    """两张问卷表的同一个占位名指不同的列：没点名哪张表就不换；点名了才换成那一张的。"""
    english = yes_no()
    chinese = [english[0]] + [
        [*row[:-1], {"Yes": "是", "No": "否"}[row[-1]]] for row in english[1:]
    ]
    one, two = tmp_path / "one", tmp_path / "two"
    for folder, rows in ((one, english), (two, chinese)):
        folder.mkdir()
        book(folder, pad(rows))
    a, b = (read(next(f.glob("*.xlsx"))) for f in (one, two))
    neutral = adf.option_aliases(a)[a.columns[1]]
    assert adf.option_aliases(b)[b.columns[1]] == neutral and a.columns[1] != b.columns[1]
    assert neutral not in adf.local_names([a, b])
    for summary in (a, b):
        assert adf.local_names([summary])[neutral] == summary.columns[1]


@pytest.mark.parametrize("name", CASES)
def test_a_parameterised_error_carries_no_option(tmp_path, monkeypatch, name):
    source, _forbidden = CASES[name]
    path, summary, _entry = table(tmp_path, source)

    def refuse(*_a, **_k):
        raise svc.ai_data_propose.ProposeError(
            "propose_cells_invalid", params={"key": summary.columns[1]}
        )

    monkeypatch.setattr(svc.ai_data_propose, "propose", refuse)
    with pytest.raises(svc.ai_data_propose.ProposeError) as err:
        svc.propose(tmp_path, folder=None, table=path.name)
    assert err.value.params["key"].endswith("(%)") and "option " in err.value.params["key"]


@pytest.mark.parametrize("yes,no", [pair[:2] for pair in adf.ANSWER_PAIRS])
def test_every_answer_pair_the_table_reader_accepts_is_masked(yes, no):
    rows = [[g, yes if i % 2 else no] for g in ("甲", "乙") for i in range(4)]
    header, _body = adf.frequency_table((["group", "answer"], rows), ("cross", "group", "answer"))
    assert adf.mask_options(header[1:]) == ["answer · option 1 (%)", "answer · option 2 (%)"]


def test_the_understanding_reply_is_mapped_back(tmp_path, monkeypatch):
    path, summary, entry = table(tmp_path, survey)
    neutral = adf.option_aliases(summary)[summary.columns[1]]
    reply = {"columns": [{"name": neutral, "role": "measure"}], "picks": {"y": [neutral]}}
    monkeypatch.setattr(roles, "_add_usage", lambda *_a: None)
    got = roles._judge(entry, summary, None, call=_run_call(reply))
    value = got[0].shape
    assert value["columns"][0]["name"] == summary.columns[1]
    assert value["picks"]["y"] == [summary.columns[1]]


def _run_call(value):
    def call(**_kw):
        return SimpleNamespace(ok=True, value=value, reason=None, requests=1)

    return call


def test_every_scale_code_the_table_reader_accepts_is_masked():
    """读表最多收 8 档（从 1 起即 1–8），都遮得住；再多一档它就不当量表了。"""

    def read_scale(n):
        rows = [[str(i % n + 1)] for i in range(2 * n)]
        return adf.frequency_table((["pain severity"], rows), ("codes", "pain severity"))[0]

    assert adf.mask_options(read_scale(8)[1:]) == [f"option {i} (%)" for i in range(2, 10)]
    with pytest.raises(ValueError):
        read_scale(9)


def test_record_labels_stay_within_the_text_sample_cap(tmp_path):
    rows = [r for i in range(8) for r in run(f"sample{i}", 30, [0, 1, 2], 6)]
    s = read(book(tmp_path, rows))
    entry = adf.TableEntry("t.xlsx", "Raw", False, s)
    sent = json.loads(
        roles.build_request(entry, s, None)[1].split("<data>\n")[1].split("\n</data>")[0]
    )
    series = next(c for c in sent["columns"] if c["name"] == "Series")
    assert 0 < len(series["text_samples"]) <= adf.TEXT_SAMPLES == 20


# --------------------------------------------------------------------------- 长题目与带列名的提示

#: 拼出的列名超过 200 字、且截断正好落在回答词后面（先截后遮会认不出）
LONG = "Do you think the policy should apply " + "x" * 144 + " category"
#: 列名里的回答词（整词或被截掉一半）
LEAKED = re.compile(r" · (?:Sup|Do n|Yes\b|No\b)")


def long_survey():
    rows = survey()
    return [[*rows[0][:-1], LONG], *rows[1:]]


def test_a_long_question_is_masked_before_it_is_cut(tmp_path):
    path, summary, entry = table(tmp_path, long_survey)
    assert len(summary.columns[1]) > 200 and LEAKED.search(summary.columns[1][:199])
    facts = svc.file_facts(tmp_path, path.name)
    assert facts["columns"] and not LEAKED.search(json.dumps(facts, ensure_ascii=False))
    # 本机显示的概览照旧是原名
    shown = ai_data_overview.overview(tmp_path, path.name)["fields"]
    assert any(LEAKED.search(f["name"]) for f in shown)


def test_a_column_name_in_the_hint_is_masked_on_the_way_out(tmp_path):
    """Agent 按占位名写的提示在本机换回了原名，发给模型时要重新遮上。"""
    _path, summary, entry = table(tmp_path, survey)
    hint = f"compare {summary.columns[1]} with {summary.columns[2]}"
    profile = adf.FolderProfile((entry,), (), False, None)
    for text in (
        roles.build_request(entry, summary, hint)[1],
        model.build_request(profile, hint=hint).user,
    ):
        assert "<user_hint>" in text and "option 2 (%)" in text
        assert not LEAKED.search(text), text
    # 用户自己用话说的回答词不是列名，照原样
    said = "Support 和 Do not support 哪边多"
    assert said in roles.build_request(entry, summary, said)[1]


@pytest.mark.parametrize("name", ["words", "long"])
def test_no_exit_carries_an_answer_from_a_column_name(tmp_path, name):
    path, summary, entry = table(tmp_path, survey if name == "words" else long_survey)
    hint = f"plot {summary.columns[1]}"
    profile = adf.FolderProfile((entry,), (), False, None)
    job = chat.ChatJob.__new__(chat.ChatJob)
    job.items = [{"kind": "ai", "text": hint}, {"kind": "user", "text": hint}]
    job.folder = None
    listing = svc.listing_text(tmp_path, None)
    exits = {
        **outbound(tmp_path, path, summary, entry),
        "understanding_with_hint": roles.build_request(entry, summary, hint)[1],
        "model_with_hint": model.build_request(profile, hint=hint).user,
        "chat_first_message": chat._first_message(job, listing),
        "chat_tool_reply": svc._clip_text(hint),
        "file_facts": json.dumps(svc.file_facts(tmp_path, path.name), ensure_ascii=False),
    }
    for where, text in exits.items():
        assert not LEAKED.search(text), (where, LEAKED.search(text), text[-300:])


class _Recorder(loop.DemoModel):
    """记下每一轮交给模型的全部内容：系统提示、对话与工具结果。"""

    def __init__(self, turns):
        super().__init__({"turns": turns})
        self.sent = []

    def complete(self, **kw):
        self.sent.append(repr({k: v for k, v in kw.items() if k != "cancel"}))
        return super().complete(**kw)


def _keep(into: list, reply):
    into.append(reply.text)
    return reply


def told_the_builtin_ai(root, table_name):
    """内置 AI 看数据、出备选各一次，返回实际发给模型的全部文字。

    出备选是交接动作，这一轮到此结束；它的回执留在对话里、下一轮随历史发出，所以一并收进来。"""
    turns = [
        {"tool_calls": [{"name": "inspect_data", "args": {}}]},
        {"tool_calls": [{"name": "propose_figures", "args": {"table": table_name}}]},
    ]
    model_ = _Recorder(turns)
    real, receipts = svc.agent_hooks(root, state=svc.AgentState()), []
    env = tools.RunEnvelope(
        task_type=dft.TASK_TYPE,
        cwd=root,
        target="",
        instruction="The user says: compare groups",
        limits=dft.DATA_FIGURE_LIMITS,
        hooks=dft.DataFigureHooks(
            inspect=lambda f: _keep(receipts, real.inspect(f)),
            propose=lambda a: _keep(receipts, real.propose(a)),
        ),
    )
    res = loop.run(model_, tools.TOOLSETS[dft.TASK_TYPE], env, lambda e: None, threading.Event())
    assert res.ok, res
    assert table_name in model_.sent[-1]
    assert len(receipts) == 2 and "shows these options" in receipts[1], receipts
    return "".join(model_.sent + receipts)


@pytest.mark.parametrize("name", CASES)
def test_no_answer_option_reaches_the_builtin_ai(tmp_path, name):
    source, forbidden = CASES[name]
    path, _summary, _entry = table(tmp_path, source)
    sent = told_the_builtin_ai(tmp_path, path.name)
    assert re.search(r"option \d \(%\)", sent)
    for word in forbidden:
        assert word not in sent, word


def test_the_builtin_ai_is_told_no_data_cell(tmp_path):
    """分组名、拟合系数、预览行只回给用户自己接入的外部 Agent；内置 AI 只收到表名、列名和图型代号。"""
    rows = [["dose", "response", "cohort"]]
    for offset, group in enumerate(("Cohort-Alpha", "Cohort-Bravo")):
        rows += [[x, 2 * x + offset + 0.125, group] for x in (1, 2, 3, 4, 5, 6, 7, 9, 11, 14)]
    path = book(tmp_path, rows)
    sent = told_the_builtin_ai(tmp_path, path.name)
    assert "response" in sent
    for cell in ("Cohort-Alpha", "Cohort-Bravo", "28.125"):
        assert cell not in sent, cell


def test_the_builtin_ai_is_told_no_station_from_a_profile_sheet(tmp_path):
    """整页读法下，站位名是正文数据行的值。"""
    path = book(tmp_path, station_profiles.stations())
    sent = told_the_builtin_ai(tmp_path, path.name)
    assert "Latitude" in sent and "site " not in sent


def _qualified() -> str:
    """限定记录：注释行给条件名与通道名，条件值在数据行里。"""
    segments = []
    for k, label in enumerate(
        ("Kestrel channel", "Osprey channel", "Heron channel", "Swift channel")
    ):
        segments.append(f"#: reaction,{label}\nT,yield,stat +,stat -\n731.5,{2.5 + k},0.1,-0.1\n")
    return "\n".join(segments)


def test_derived_names_reach_no_model_with_their_values(tmp_path):
    path = tmp_path / "records.csv"
    path.write_text(_qualified(), encoding="utf-8")
    summary = adf.inspect_data_source(path, v2=True)
    assert summary.columns[0] == "reaction (T = 731.5)"  # 本机照用原名
    entry = adf.TableEntry(path.name, None, False, summary)
    request = roles.build_request(entry, summary, None)[1]
    hidden = ("Kestrel", "Osprey", "Heron", "Swift", "T = 731.5", "reaction (T")
    seen = [
        request,
        *told_the_builtin_ai(tmp_path, path.name),
        *outbound(tmp_path, path, summary, entry).values(),
    ]
    for text in seen:
        assert not [word for word in hidden if word in str(text)], str(text)[:600]
    assert '"条件 1"' in request and "通道 1" in request
    back = adf.local_names([summary])
    assert back["条件 1"] == summary.columns[0] and back["通道 2"] == "Osprey channel"


def test_bin_profile_row_names_stay_local(tmp_path):
    from tests.test_ai_data_bins import profiles
    from tests.test_ai_data_xlsx_layers import book

    path = book(tmp_path, profiles(), ["B1:D1", "B9:G9"])
    summary = adf.inspect_data_source(path, "Raw", v2=True)
    assert summary.sections == "intervals" and "Readings 1 · A before" in summary.columns
    entry = adf.TableEntry(path.name, "Raw", False, summary)
    request = roles.build_request(entry, summary, None)[1]
    hidden = ("A before", "A after", "B before", "B after", "% reduction", "incremental")
    for text in [request, *told_the_builtin_ai(tmp_path, path.name)]:
        assert not [word for word in hidden if word in str(text)], str(text)[:600]
    assert "Readings 1 · 行 1" in request


@pytest.mark.parametrize("kind", ["kinetic", "reported", "treatment_rows"])
def test_labels_composed_from_data_rows_stay_local(tmp_path, kind):
    from tests.test_ai_data_kinetic_sections import measurements
    from tests.test_ai_data_measured_sections import treatments
    from tests.test_ai_data_reports import reported
    from tests.test_ai_data_xlsx_layers import book

    rows, region, hidden = {
        "kinetic": ([*measurements(23), [], *measurements(37)], "A1:G17", ("= 23", "= 37")),
        "reported": (reported(), "A1:B5", ("(n = 31)", "(n = 42)")),
        "treatment_rows": (treatments(), None, ("Drug (mg) = 2", "Drug (mg) = 4")),
    }[kind]
    path = book(tmp_path, rows) if kind != "treatment_rows" else book(tmp_path, rows, ())
    summary = adf.inspect_data_source(path, "Raw", v2=True, region=region)
    assert summary.sections == kind
    assert [w for w in hidden if w in str(summary.rows)] == list(hidden)  # 本机照用原文
    entry = adf.TableEntry(path.name, "Raw", False, summary)
    request = roles.build_request(entry, summary, None)[1]
    assert not [w for w in hidden if w in request], request[:900]
    assert not [w for w in hidden if w in str(adf.outbound_summary(summary).rows)]
    reply = svc.propose(
        tmp_path, folder=None, table=path.name, sheet="Raw", region=region,
        render="lazy", understand=False,
    )  # fmt: skip
    assert not [w for w in hidden if w in str(reply)], [
        str(reply)[m.start() - 200 : m.end() + 40]
        for m in re.finditer(re.escape(hidden[0]), str(reply))
    ][:2]


def test_citation_and_area_labels_composed_from_rows_stay_local(tmp_path):
    from tests.test_ai_data_cited_pairs import LABELS, combined
    from tests.test_ai_data_xlsx_layers import book

    path = book(tmp_path, combined())
    summary = adf.inspect_data_source(path, "Raw", v2=True, region="F1:I23")
    assert summary.sections == "cited_pairs" and summary.rows[0][4] == LABELS[0]  # 本机照用原文
    hidden = (*LABELS, "North Sea", "Atlantic Ocean")
    entry = adf.TableEntry(path.name, "Raw", False, summary)
    request = roles.build_request(entry, summary, None)[1]
    assert not [w for w in hidden if w in request], request[:900]
    assert "来源 1" in request and "区域 1" in request
    reply = svc.propose(
        tmp_path, folder=None, table=path.name, sheet="Raw", region="F1:I23",
        render="lazy", understand=False,
    )  # fmt: skip
    assert reply["kind"] == "candidates" and not [w for w in hidden if w in str(reply)], reply
