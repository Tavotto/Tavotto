# ruff: noqa: F811 - project 是测试夹具
"""问卷交叉表的回答选项是单元格内容：发给 AI 的摘要里换成占位名，回来时换回本机列名。

判据的主语是外发的那段文字：「读懂数据」的两种请求、给 Agent / MCP 的数据清单与出备选回包。
"""

from __future__ import annotations

import json
import re
from types import SimpleNamespace

import pytest

from tavotto.engine import (
    ai_data_figure as adf,
    ai_data_model as model,
    ai_data_roles as roles,
    ai_data_service as svc,
)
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
