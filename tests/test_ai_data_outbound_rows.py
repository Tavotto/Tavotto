"""读表时拼进列名、组名的正文内容不随名字发给 AI：外发换中性名，本机照用原名。

判据的主语是实际交给模型的全文：内置 AI 的首次请求、后续对话、工具回执与出错信息（「读懂数据」没开时只有这一路），
以及开了「读懂数据」时的那份摘要。
"""

from __future__ import annotations

import json
import re
import zipfile
from types import SimpleNamespace

import pytest

from tavotto.engine import (
    ai_data_chat as chat,
    ai_data_figure as adf,
    ai_data_propose as prop,
    ai_data_roles as roles,
    ai_data_service as svc,
    config,
    datalink,
)
from tavotto.engine.agent_runner import loop
from tests.test_ai_data_bins import profiles
from tests.test_ai_data_profile import make_xlsx
from tests.test_ai_data_xlsx_layers import book

#: 分箱表正文行首的格子：读法把它们转置成列名
ROW_NAMES = (
    "A before",
    "A after",
    "B before",
    "B after",
    "A % reduction",
    "B % reduction",
    "incremental",
)


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "appdata"))
    monkeypatch.setenv("TAVOTTO_NO_TELEMETRY", "1")
    monkeypatch.setattr(prop, "CANDIDATE_ROOT", tmp_path / "propose")
    monkeypatch.setattr(config, "ai_settings", lambda: {"data_figure": {"enabled": True}})
    chat.SESSIONS.reset_for_tests()
    chat.SESSIONS.background = False
    prop.reset_for_tests()
    adf.reset_neutral_numbers()
    monkeypatch.setattr(adf.secrets, "randbelow", lambda _n: 0)  # 编号从 1 起，用例才稳定
    yield
    chat.SESSIONS.reset_for_tests()
    prop.reset_for_tests()


@pytest.fixture
def binned(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    path = book(root, profiles(), ["B1:D1", "B9:G9"])
    summary = adf.inspect_data_source(path, "Raw", v2=True)
    assert summary.sections == "intervals" and "Readings 1 · A before" in summary.columns
    return root, path, summary


class _Recorder(loop.DemoModel):
    """记下每一轮交给模型的全部内容：系统提示、对话与工具结果。"""

    def __init__(self, turns, sent):
        super().__init__({"turns": turns})
        self.sent = sent

    def complete(self, **kw):
        self.sent.append(repr({k: v for k, v in kw.items() if k != "cancel"}))
        return super().complete(**kw)


def _call(name, **args):
    return {"tool_calls": [{"name": name, "args": args}]}


def _leaked(text) -> list[str]:
    return [word for word in ROW_NAMES if word in str(text)]


def test_the_builtin_ai_never_receives_a_body_row_name(binned):
    root, path, _summary = binned
    sent: list[str] = []
    start = [
        _call("inspect_data"),
        _call("ask_user", question="哪张表？", options=["t.xlsx", "其它"]),
    ]
    job = chat.SESSIONS.start(
        scope="s", project_root=root, text="画一下", folder=None, model=_Recorder(start, sent)
    )
    assert chat.SESSIONS.public(job)["state"] == "asking"
    errors = [
        _call("propose_figures", table="missing.xlsx"),
        _call("propose_figures", table=path.name, sheet="Nope"),
        _call("propose_figures", table=path.name, x="Nope", hint="compare"),
        _call("propose_figures", table=path.name),
    ]
    chat.SESSIONS.reply(job.sid, "s", path.name, model=_Recorder(errors, sent))
    assert chat.SESSIONS.public(job)["state"] == "handoff", chat.SESSIONS.public(job)
    chat.SESSIONS.reply(job.sid, "s", "再看一次", model=_Recorder([_call("inspect_data")], sent))
    # 出备选是交接动作、回执不在当轮回传给模型：另直接取回执
    hooks = svc.agent_hooks(root, state=svc.AgentState())
    receipt = hooks.propose({"table": path.name}).text
    assert "shows these options" in receipt and "row 1" in receipt
    said = "".join(sent)
    assert "row 1" in said and "Earlier in this conversation" in said
    assert "could not read" in said  # 出错回执也在里面
    for text in (said, receipt, hooks.inspect(None).text):
        assert not _leaked(text), text[:900]


def test_the_understanding_request_and_other_agent_replies_use_neutral_names(binned):
    root, path, summary = binned
    entry = adf.TableEntry(path.name, "Raw", False, summary)
    request = roles.build_request(entry, summary, None)[1]
    assert not _leaked(request) and "Readings 1 · row 1" in request
    for reply in (
        svc.inspect(root),
        svc.propose(root, folder=None, table=path.name, render="lazy", understand=False),
    ):
        text = json.dumps(reply, ensure_ascii=False)
        assert not _leaked(text) and "row 1" in text, text[:900]


def test_neutral_names_map_back_to_the_same_figure(binned, monkeypatch):
    root, path, summary = binned
    entry = adf.TableEntry(path.name, "Raw", False, summary)
    real = [summary.columns[1], summary.columns[2], summary.columns[3]]
    neutral = [adf.option_aliases(summary).get(c, c) for c in real]
    assert neutral[1:] == ["Readings 1 · row 1", "Readings 1 · row 2"]

    answered = {"columns": [{"name": neutral[1], "role": "measure"}], "picks": {"y": neutral[1:]}}
    monkeypatch.setattr(roles, "_add_usage", lambda *_a: None)
    judged = roles._judge(
        entry,
        summary,
        None,
        call=lambda **_kw: SimpleNamespace(ok=True, value=answered, reason=None, requests=1),
    )[0].shape
    assert judged["picks"]["y"] == real[1:] and judged["columns"][0]["name"] == real[1]

    def drawn(names):
        out = svc._propose_local(
            root,
            folder=None,
            table=path.name,
            render="lazy",
            understand=False,
            answers={"x": names[0], "y": names[1:]},
        )
        assert out["kind"] == "candidates", out
        assert not re.search("· row ", json.dumps(out, ensure_ascii=False))  # 本机全是原名
        return [item["values"] for item in out["items"]]

    assert drawn(neutral) == drawn(real)
    assert drawn(real)[0]["y"] == real[1:]


def test_a_read_that_fails_after_proposing_still_sends_no_row_name(binned, monkeypatch):
    """换名只认出备选时读到的那份：之后再读全都失败，发出去的仍是中性名。"""
    root, path, _summary = binned
    real = svc.ai_data_propose.propose

    def fail(*_a, **_kw):
        raise OSError("gone")

    def once(*args, **kwargs):
        out = real(*args, **kwargs)
        monkeypatch.setattr(adf, "profile_folder", fail)
        monkeypatch.setattr(adf, "inspect_data_source", fail)
        return out

    monkeypatch.setattr(svc.ai_data_propose, "propose", once)
    reply = svc.propose(root, folder=None, table=path.name, render="lazy", understand=False)
    text = json.dumps(reply, ensure_ascii=False)
    assert not _leaked(text) and "row 1" in text, text[:900]
    monkeypatch.undo()
    monkeypatch.setattr(svc.ai_data_propose, "propose", once)
    receipt = svc.agent_hooks(root, state=svc.AgentState()).propose({"table": path.name}).text
    assert not _leaked(receipt) and "row 1" in receipt, receipt


def test_the_panel_shows_real_names_while_the_history_keeps_neutral_ones(binned):
    root, _path, _summary = binned
    real = ["Readings 1 · A before", "Readings 1 · A after"]
    neutral = ["Readings 1 · row 1", "Readings 1 · row 2"]
    sent: list[str] = []
    ask = _call("ask_user", question=f"用 {neutral[0]} 吗？", options=neutral)
    job = chat.SESSIONS.start(
        scope="s",
        project_root=root,
        text="画第 row 1 行",  # 用户自己的话：不改
        folder=None,
        model=_Recorder([_call("inspect_data"), ask], sent),
    )
    items = chat.SESSIONS.public(job)["items"]
    assert items[0]["text"] == "画第 row 1 行"
    assert items[-1]["text"] == f"用 {real[0]} 吗？" and items[-1]["options"] == real
    later: list[str] = []
    chat.SESSIONS.reply(job.sid, "s", real[1], model=_Recorder([ask], later))
    shown = chat.SESSIONS.public(job)["items"]
    assert shown[2] == {"kind": "user", "text": real[1]}
    said = "".join(later)
    assert neutral[1] in said and not _leaked(said), said[:900]


def test_a_neutral_name_that_is_part_of_the_original_is_not_mapped_back():
    names = {("cell", "A (n = 31)", "A"), ("column", "Readings 1 · x", "Readings 1 · row 1")}
    assert adf.shown_names(names) == {"Readings 1 · row 1": "Readings 1 · x"}


def _second_sheet(root):
    """第一张是说明页，分箱表在第二张。"""
    path = make_xlsx(root / "t.xlsx", {"Notes": [["Read me"]], "Raw": profiles()})
    with zipfile.ZipFile(path) as z:
        members = {i.filename: z.read(i.filename) for i in z.infolist()}
    name = "xl/worksheets/sheet2.xml"
    merged = '<mergeCells count="2"><mergeCell ref="B1:D1"/><mergeCell ref="B9:G9"/></mergeCells>'
    members[name] = members[name].replace(b"</worksheet>", merged.encode() + b"</worksheet>")
    with zipfile.ZipFile(path, "w") as z:
        for member, data in members.items():
            z.writestr(member, data)


def _replies(root, **args):
    """外部 agent 与内置 AI 两路出备选的回话。"""
    reply = svc.propose(root, folder=None, render="lazy", understand=False, **args)
    assert reply["kind"] == "candidates", reply
    hooks = svc.agent_hooks(root, state=svc.AgentState())
    said = {k: v for k, v in {**args.get("answers", {}), **args}.items() if k == "table"}
    return json.dumps(reply, ensure_ascii=False), hooks.propose(said).text


@pytest.mark.parametrize("case", ["second-sheet", "linked-folder", "beyond-the-scan"])
def test_the_names_come_from_the_table_that_was_actually_read(tmp_path, case):
    root = tmp_path / "proj"
    root.mkdir()
    if case == "second-sheet":
        _second_sheet(root)
        args = {"table": "t.xlsx"}
    elif case == "linked-folder":
        outside = tmp_path / "outside"
        outside.mkdir()
        book(outside, profiles(), ["B1:D1", "B9:G9"])
        datalink.link(root, str(outside))
        args = {"table": "@data/t.xlsx"}
    else:
        _beyond_the_scan(root)
        args = {"answers": {"table": "zz.xlsx"}}
    for text in _replies(root, **args):
        assert not _leaked(text) and "row 1" in text, text[:900]


def _beyond_the_scan(root):
    """分箱表排在扫描清单的上限之外，只能靠点名读到。"""
    for i in range(adf.MAX_PROFILE_TABLES + 1):
        (root / f"a{i:02}.csv").write_text("x,y\n1,2\n2,3\n3,5\n", encoding="utf-8")
    book(root, profiles(), ["B1:D1", "B9:G9"], name="zz.xlsx")


@pytest.mark.parametrize("case", ["second-sheet", "linked-folder", "beyond-the-scan"])
def test_neutral_answers_pick_the_columns_of_the_table_that_was_read(tmp_path, case):
    root = tmp_path / "proj"
    root.mkdir()
    y = ["Readings 1 · row 3", "Readings 1 · row 4"]
    answers = {"x": "Diameter (nm)", "y": y}
    if case == "second-sheet":
        _second_sheet(root)
        args = {"table": "t.xlsx", "answers": answers}
    elif case == "linked-folder":
        outside = tmp_path / "outside"
        outside.mkdir()
        book(outside, profiles(), ["B1:D1", "B9:G9"])
        datalink.link(root, str(outside))
        args = {"table": "@data/t.xlsx", "answers": answers}
    else:
        _beyond_the_scan(root)
        args = {"answers": {"table": "zz.xlsx", **answers}}
    reply = svc.propose(root, folder=None, render="lazy", understand=False, **args)
    assert reply["kind"] == "candidates" and reply["roles"]["y"] == y, reply.get("roles")
    assert not _leaked(json.dumps(reply, ensure_ascii=False))
    if case == "second-sheet":
        state = svc.AgentState()
        said = svc.agent_hooks(root, state=state).propose({"table": "t.xlsx", **answers}).text
        assert not _leaked(said) and "row 3" in said, said
        assert state.handoff.picks["y"] == ["Readings 1 · B before", "Readings 1 · B after"]


def test_a_repeated_request_still_sends_no_row_name(binned):
    root, path, _summary = binned
    for _ in range(2):
        reply = svc.propose(
            root, folder=None, table=path.name, render="lazy", understand=False,
            client_request_id="same",
        )  # fmt: skip
        text = json.dumps(reply, ensure_ascii=False)
        assert not _leaked(text) and "row 1" in text, text[:900]


@pytest.mark.parametrize("kind", ["kinetic", "reported", "treatment_rows"])
def test_labels_composed_from_data_rows_are_not_in_any_request(tmp_path, kind):
    from tests.test_ai_data_kinetic_sections import measurements
    from tests.test_ai_data_measured_sections import treatments
    from tests.test_ai_data_reports import reported

    root = tmp_path / "proj"
    root.mkdir()
    rows, region, hidden = {
        "kinetic": ([*measurements(23), [], *measurements(37)], "A1:G17", ("= 23", "= 37")),
        "reported": (reported(), "A1:B5", ("(n = 31)", "(n = 42)")),
        "treatment_rows": (treatments(), None, ("Drug (mg) = 2", "Drug (mg) = 4")),
    }[kind]
    path = book(root, rows)
    summary = adf.inspect_data_source(path, "Raw", v2=True, region=region)
    assert summary.sections == kind
    assert [w for w in hidden if w in str(summary.rows)] == list(hidden)  # 本机照用原文
    request = roles.build_request(adf.TableEntry(path.name, "Raw", False, summary), summary, None)
    reply = svc.propose(
        root, folder=None, table=path.name, sheet="Raw", region=region,
        render="lazy", understand=False,
    )  # fmt: skip
    assert reply["kind"] == "candidates", reply
    listed = svc.agent_hooks(root, state=svc.AgentState()).inspect(None).text
    for text in ("".join(request), json.dumps(reply, ensure_ascii=False), listed):
        assert not [w for w in hidden if w in text], text[:900]


def test_a_placeholder_never_repeats_words_the_table_already_has():
    header = ["Bin", "row 1 size", "Readings 1 · A", "Readings 1 · row 1"]
    body = [["level 1", "", "", ""]]
    columns, _ = adf.derived_neutral("intervals", header, body)
    assert not [new for new in columns.values() if new in header]
    _, cells = adf.derived_neutral("treatment_rows", ["g", "v"], [["level 1", 1], ["a = 2", 2]])
    assert cells["a = 2"] != "level 1" and cells["a = 2"].startswith("level ")


def _two_binned_tables(root):
    """同一文件夹两张分箱表，A 那两列换成 C：「第几行」相同、原名不同。"""
    other = [[c.replace("A ", "C ") if isinstance(c, str) else c for c in r] for r in profiles()]
    book(root, profiles(), ["B1:D1", "B9:G9"], name="a.xlsx")
    book(root, other, ["B1:D1", "B9:G9"], name="b.xlsx")


def test_a_placeholder_means_one_column_across_tables(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    _two_binned_tables(root)
    state = svc.AgentState()
    listed = svc.agent_hooks(root, state=state).inspect(None).text
    assert not _leaked(listed) and "C before" not in listed
    shown = adf.shown_names(state.names)
    a, c = (
        next(k for k, v in shown.items() if v == f"Readings 1 · {real}")
        for real in ("A before", "C before")
    )
    assert a != c  # 两张表里不同的原文不同号，界面上换得回用户认识的名字
    reply = svc.propose(root, folder=None, table="a.xlsx", render="lazy", understand=False)
    assert a in json.dumps(reply, ensure_ascii=False)  # 编号跨轮不变
    with pytest.raises(prop.ProposeError) as hit:  # 另一张表的占位名：让它重选，不落回默认
        svc.propose(
            root, folder=None, table="a.xlsx", render="lazy", understand=False, answers={"y": [c]}
        )
    assert hit.value.detail == prop.NAMES_UNRESOLVED
    said = svc.agent_hooks(root, state=svc.AgentState()).propose({"table": "a.xlsx", "y": [c]})
    assert not said.ok and "Call again with `table`" in said.text


@pytest.mark.parametrize("copied", [True, False])
def test_the_column_the_agent_named_is_the_one_drawn(binned, copied):
    root, path, summary = binned
    want = summary.columns[4:6]  # B before / B after
    y = want if copied else [summary.neutral_columns[n] for n in want]
    state = svc.AgentState()
    reply = svc.agent_hooks(root, state=state).propose({"table": path.name, "y": y})
    assert reply.kind == "handoff" and state.handoff.picks["y"] == want, state.handoff
    assert not _leaked(reply.text)


def test_a_column_the_table_does_not_have_is_not_replaced_by_the_default(binned):
    root, path, _summary = binned
    said = svc.agent_hooks(root, state=svc.AgentState()).propose(
        {"table": path.name, "y": ["B before"]}
    )
    assert not said.ok and "Call again with `table`" in said.text, said.text


def test_placeholders_do_not_merge_the_levels_already_in_the_table(tmp_path):
    from tests.test_ai_data_measured_sections import treatments

    rows = treatments()
    plain = {"Drug (mg) = 2": "level 1", "Drug (mg) = 4": "level 2"}
    path = book(tmp_path, rows)
    body = adf.inspect_data_source(path, "Raw", v2=True).rows
    mixed = [[k, 1] for k in ("level 1", "level 2", "Drug (mg) = 2", "Drug (mg) = 4")]
    _, cells = adf.derived_neutral("treatment_rows", ["g", "v"], mixed)
    assert body and not set(cells.values()) & set(plain.values()), cells
    assert len(set(cells.values())) == len(cells) == 2


def test_cell_rules_named_by_placeholder_reach_the_local_column(binned, monkeypatch):
    root, path, summary = binned
    want = summary.columns[4]
    seen: list[str] = []
    real = prop.recipe_mod.check_cell_rules

    def spy(rules, *args):
        seen.extend(r.column for r in rules)
        return real(rules, *args)

    monkeypatch.setattr(prop.recipe_mod, "check_cell_rules", spy)
    cells = {summary.neutral_columns[want]: {"mode": "skip"}}
    try:
        svc.propose(
            root, folder=None, table=path.name, render="lazy", understand=False,
            answers={"cells": cells},
        )  # fmt: skip
    except prop.ProposeError as exc:  # 这一列没有混合内容：规则本身不成立也可以，名字要是本机的
        assert not _leaked(json.dumps(exc.params, ensure_ascii=False))
    assert seen == [want]


def test_two_merged_binned_tables_send_no_row_name(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    for name in ("a.xlsx", "b.xlsx"):
        book(root, profiles(), ["B1:D1", "B9:G9"], name=name)
    reply = svc.propose(
        root, folder=None, render="lazy", understand=False,
        tables=[{"path": "a.xlsx", "sheet": "Raw"}, {"path": "b.xlsx", "sheet": "Raw"}],
    )  # fmt: skip
    text = json.dumps(reply, ensure_ascii=False)
    assert not _leaked(text) and "row 1" in text, text[:900]


def test_the_panel_names_the_column_the_user_knows_when_two_tables_look_alike(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    _two_binned_tables(root)
    state = svc.AgentState()
    svc.agent_hooks(root, state=state).inspect(None)
    back = adf.shown_names(state.names)
    said = " / ".join(sorted(back))
    shown = adf.rename_text(said, back)
    assert not re.search(r"row \d", shown), shown
    assert "A before" in shown and "C before" in shown
    # 「row 1」不许吃掉「row 12」的前半截
    assert adf.rename_text("row 1, row 12", {"row 1": "A"}) == "A, row 12"


def test_a_placeholder_from_before_a_restart_is_never_another_column(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    root.mkdir()
    _two_binned_tables(root)

    def names(table):
        reply = svc.propose(root, folder=None, table=table, render="lazy", understand=False)
        return set(re.findall(r"Readings 1 · row \d+", json.dumps(reply, ensure_ascii=False)))

    before = names("a.xlsx")
    assert before
    adf.reset_neutral_numbers()  # 重启：进程里的登记清空
    monkeypatch.setattr(adf.secrets, "randbelow", lambda _n: 7)  # 新进程抽到另一个起点
    prop.reset_for_tests()
    after = names("b.xlsx") | names("a.xlsx")  # 换个读表顺序
    assert after and not before & after
    old = sorted(before)[2]
    for args in ({"answers": {"y": [old]}}, {"hint": f"plot {old}"}):
        with pytest.raises(prop.ProposeError) as hit:
            svc.propose(root, folder=None, table="a.xlsx", render="lazy", understand=False, **args)
        assert hit.value.detail == prop.NAMES_UNRESOLVED


def test_an_ordinary_table_treats_an_unknown_name_as_before(tmp_path):
    (tmp_path / "t.csv").write_text("g,v\na,1\nb,2\nc,3\n", encoding="utf-8")
    for args in ({"answers": {"y": ["row 7"]}}, {"hint": "plot Readings 1 · row 7"}):
        reply = svc.propose(
            tmp_path, folder=None, table="t.csv", render="lazy", understand=False, **args
        )
        assert reply["kind"] == "candidates", reply


def test_a_stale_placeholder_on_an_ordinary_table_is_not_replaced_by_the_default(tmp_path):
    (tmp_path / "a.csv").write_text("g,v\na,1\nb,2\nc,3\n", encoding="utf-8")
    book(tmp_path, profiles(), ["B1:D1", "B9:G9"], name="b.xlsx")
    y = ["Readings 1 · row 845699003"]
    for args in ({"table": "a.csv"}, {}):
        with pytest.raises(prop.ProposeError) as hit:
            svc.propose(
                tmp_path, folder=None, render="lazy", understand=False, answers={"y": y}, **args
            )
        assert hit.value.detail == prop.NAMES_UNRESOLVED
        said = svc.agent_hooks(tmp_path, state=svc.AgentState()).propose({"y": y, **args})
        assert not said.ok and "Call again with `table`" in said.text, said.text
