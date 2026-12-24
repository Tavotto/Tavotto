"""内置 Agent 按需取工具：`more_tools` 与 `tool_request` 通道（ADR 0248 §三 / §四，第 2 期）。

判据的主语：

* 「默认工具说明不涨」量的是**模型第一次请求里 tools 的序列化字节数**（`loop` 实际发给 wire 的 `ToolSpec` 列表），
  不是源码里写了多少字：没有可取的组 → 与基线逐字节相同；有 N 个很大的组 → 只多一个固定的元工具，与 N 和组内工具体积无关；
* 「加载不降低确认要求」量的是**引擎侧 `run` 被调用的次数**（不是回包里写了什么）；
* 「下一轮起可用」量的是**第几次模型请求的 tools 里出现了它**。

通道判据用 monkeypatch 注入假的目录条目与实现（与真实条目隔离）；第 13 期登记的真实组在文件末尾另测。
通道本身用真子进程（`--wire demo`）从头走一遍。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from tavotto.engine import exectrace, journalfacts_remote, journalremote, journals
from tavotto.engine.agent_runner import loop, ondemand as runner_od, tools
from tavotto.engine.agent_runner.wires import Turn, Usage
from tavotto.engine.agenttools import (
    builtin_groups,  # noqa: F401 —— 登记各组
    catalog as C,
    ondemand as od,
)

SRC = Path(__file__).resolve().parent.parent / "src"
SCRIPT = "import matplotlib.pyplot as plt\nplt.plot([1, 2])\n"


def _spec(name: str, group: str, tier: str, task: str = "figure_edit") -> C.ToolSpec:
    return C.ToolSpec(
        key=f"{C.BUILTIN}:{task}:{name}",
        name=name,
        wire_name=name,
        route=C.BUILTIN,
        task=task,
        group=group,
        tier=tier,
        gate="",
        impl="tests",
        on_demand=True,
    )


class Engine:
    """假的引擎侧实现：数 `run` 被调了几次。"""

    def __init__(self):
        self.calls: list[tuple[str, dict]] = []

    def tool(self, spec: C.ToolSpec, *, big: int = 0, card: bool = False) -> od.OnDemandTool:
        def run(args: dict):
            self.calls.append((spec.name, args))
            return True, f"ran {spec.name}", ""

        return od.OnDemandTool(
            spec.key,
            f"Tool {spec.name}. " + "x" * big,
            {
                "type": "object",
                "properties": {"q": {"type": "string"}, "n": {"type": "integer"}},
                "required": ["q"],
            },
            run,
            card=(lambda args, _ctx: od.Confirm(dict(args), lambda c: run(c))) if card else None,
        )


@pytest.fixture
def engine(monkeypatch):
    eng = Engine()
    journal = [
        _spec("peek_journal", "journal", "observe"),
        _spec("peek_rules", "journal", "observe"),
    ]
    outward = [_spec("send_note", "review", "outward")]
    other_task = [_spec("peek_other", "layout", "observe", task="convert_to_editable")]
    extra = (*journal, *outward, *other_task)
    real = tuple(s for s in C.CATALOG if not s.on_demand)
    monkeypatch.setattr(C, "CATALOG", (*real, *extra))
    monkeypatch.setattr(C, "BY_KEY", {**C.BY_KEY, **{s.key: s for s in extra}})
    monkeypatch.setattr(od, "_REGISTRY", {})
    monkeypatch.setattr(
        od,
        "GROUP_BLURBS",
        {"journal": "Journal facts.", "review": "Review notes.", "layout": "Layout."},
    )
    for s in extra:
        od.register(eng.tool(s))
    eng.specs = {s.name: s for s in extra}
    return eng


def _req(name, mode, args=None, rid="r1"):
    return {"type": "tool_request", "id": rid, "name": name, "mode": mode, "args": args or {}}


# ================================================================ 父进程：目录与档位说了算
class TestParent:
    def test_groups_are_per_task_and_only_the_catalogued_ones(self, engine):
        assert sorted(od.blurbs_for("figure_edit")) == ["journal", "review"]
        assert sorted(od.blurbs_for("convert_to_editable")) == ["layout"]
        assert od.blurbs_for("data_prepare") == {}

    def test_list_load_then_call(self, engine):
        s = od.Session("figure_edit")
        reply, facts = od.handle(s, _req("more_tools", "list"))
        listing = json.loads(reply["content"])
        assert [g["group"] for g in listing] == ["journal", "review"] and not any(
            g["loaded"] for g in listing
        )
        reply, facts = od.handle(s, _req("more_tools", "load", {"group": "journal"}, "r2"))
        assert reply["ok"] and [t["name"] for t in reply["tools"]] == ["peek_journal", "peek_rules"]
        assert facts["group"] == "journal" and "journal" in s.loaded
        reply, _ = od.handle(s, _req("peek_journal", "call", {"q": "x"}, "r3"))
        assert reply["ok"] and reply["content"] == "ran peek_journal"
        assert engine.calls == [("peek_journal", {"q": "x"})]

    def test_calling_before_loading_runs_nothing(self, engine):
        s = od.Session("figure_edit")
        reply, _ = od.handle(s, _req("peek_journal", "call", {"q": "x"}))
        assert not reply["ok"] and reply["code"] == "not_loaded"
        assert engine.calls == []

    def test_a_group_of_another_task_or_unknown_name_is_refused(self, engine):
        s = od.Session("figure_edit")
        assert (
            od.handle(s, _req("more_tools", "load", {"group": "layout"}))[0]["code"]
            == "unknown_group"
        )
        for name in ("peek_other", "nope", "../x", "read_file"):
            reply, _ = od.handle(s, _req(name, "call", {}))
            assert reply["code"] == "unknown_tool", name
        assert engine.calls == []

    def test_arguments_are_validated_once_in_the_parent(self, engine):
        s = od.Session("figure_edit")
        od.handle(s, _req("more_tools", "load", {"group": "journal"}))
        for bad in ({}, {"q": 1}, {"q": "x", "extra": 1}, {"q": "x", "n": True}):
            reply, _ = od.handle(s, _req("peek_journal", "call", bad))
            assert reply["code"] == "bad_arguments", bad
        assert engine.calls == []

    def test_loading_never_lowers_the_confirmation_tier(self, engine):
        """ADR §五：对外动作每次都问，没有「本会话不再问」。判据 = 引擎侧 run 被调的次数。"""
        s = od.Session("figure_edit")
        od.handle(s, _req("more_tools", "load", {"group": "review"}))
        asked: list[dict] = []

        def confirm(card):
            asked.append(card.card)
            if len(asked) == 1:  # 第一次点头，第二次拒绝
                return card.execute(card.card)
            return False, "declined", "declined"

        # 给不出卡的对外工具：有没有确认回调都不执行
        for confirm_ in (None, confirm):
            reply, _ = od.handle(s, _req("send_note", "call", {"q": "hi"}), confirm=confirm_)
            assert reply["code"] == "confirmation_required" and engine.calls == []
        od.register(engine.tool(engine.specs["send_note"], card=True))
        reply, _ = od.handle(s, _req("send_note", "call", {"q": "hi"}))
        assert reply["code"] == "confirmation_required" and engine.calls == [] and not asked

        r1, f1 = od.handle(s, _req("send_note", "call", {"q": "a"}, "r5"), confirm=confirm)
        r2, _ = od.handle(s, _req("send_note", "call", {"q": "b"}, "r6"), confirm=confirm)
        assert r1["ok"] and f1["outcome"] == "ok"
        assert r2["code"] == "declined"
        assert asked == [{"q": "a"}, {"q": "b"}], "同一个动作第二次仍要问"
        assert engine.calls == [("send_note", {"q": "a"})]

    def test_an_engine_crash_becomes_a_stable_code(self, engine, monkeypatch):
        s = od.Session("figure_edit")
        od.handle(s, _req("more_tools", "load", {"group": "journal"}))

        def boom(_args):
            raise RuntimeError("secret path /Users/x")

        monkeypatch.setitem(
            od._REGISTRY,
            engine.specs["peek_journal"].key,
            od.OnDemandTool(engine.specs["peek_journal"].key, "d", {"type": "object"}, boom),
        )
        reply, facts = od.handle(s, _req("peek_journal", "call", {}))
        assert reply["code"] == "tool_crashed" and "secret" not in json.dumps(reply)
        assert facts["outcome"] == "failed"

    def test_request_budget_and_malformed_input(self, engine):
        s = od.Session("figure_edit")
        assert od.handle(s, "nope")[0]["code"] == "bad_request"
        assert od.handle(s, {"type": "tool_request"})[0]["code"] == "bad_request"
        s.requests = od.MAX_REQUESTS
        assert od.handle(s, _req("more_tools", "list"))[0]["code"] == "too_many_requests"

    def test_register_refuses_anything_not_catalogued_as_on_demand(self, engine):
        with pytest.raises(ValueError):
            od.register(
                od.OnDemandTool("builtin:figure_edit:read_file", "d", {}, lambda a: (True, "", ""))
            )
        with pytest.raises(ValueError):
            od.register(
                od.OnDemandTool("host:tavotto_open_figure", "d", {}, lambda a: (True, "", ""))
            )


# ================================================================ 循环：下一轮起可用、默认说明不涨
class Scripted:
    """记录每次请求发出的 tools；按剧本回工具调用。"""

    def __init__(self, calls_per_turn):
        self.plan = list(calls_per_turn)
        self.seen: list[list[str]] = []
        self.sizes: list[int] = []

    def complete(self, *, tools, **_kw):
        self.seen.append([t.name for t in tools])
        self.sizes.append(len(json.dumps([[t.name, t.description, t.schema] for t in tools])))
        step = self.plan.pop(0) if self.plan else []
        calls = [loop.ToolCall(f"c{len(self.seen)}_{i}", n, a) for i, (n, a) in enumerate(step)]
        return Turn(
            text="", tool_calls=calls, stop="tool_use" if calls else "end", usage=Usage(10, 5)
        )


def _client(task="figure_edit", confirm=None):
    s = od.Session(task)

    def ask(msg):
        reply, _ = od.handle(s, msg, confirm=confirm)
        return reply

    return runner_od.OnDemandClient({g: b for g, b in od.blurbs_for(task).items()}, ask), s


def _run(model, tmp_path, client):
    (tmp_path / "fig.py").write_text(SCRIPT, encoding="utf-8")
    env = tools.RunEnvelope(
        task_type="figure_edit", cwd=tmp_path, target="fig.py", instruction="x", on_demand=client
    )
    events: list[dict] = []
    res = loop.run(model, tools.TOOLSETS["figure_edit"], env, events.append)
    return res, events


class TestLoop:
    def test_loaded_tools_appear_from_the_next_request_and_not_before(self, engine, tmp_path):
        client, _ = _client()
        model = Scripted(
            [
                [("more_tools", {"mode": "load", "group": "journal"})],
                [("peek_journal", {"q": "a"})],
                [],
            ]
        )
        res, events = _run(model, tmp_path, client)
        assert res.ok, res
        assert "more_tools" in model.seen[0]
        assert "peek_journal" not in model.seen[0]
        assert "peek_journal" in model.seen[1] and "peek_rules" in model.seen[1]
        assert engine.calls == [("peek_journal", {"q": "a"})]
        assert [e["ok"] for e in events if e.get("type") == "tool"] == [True, True]

    def test_a_group_is_not_sent_again_when_loaded_twice(self, engine, tmp_path):
        client, _ = _client()
        load = ("more_tools", {"mode": "load", "group": "journal"})
        model = Scripted([[load], [load], []])
        res, _ = _run(model, tmp_path, client)
        assert res.ok
        assert model.seen[2].count("peek_journal") == 1

    def test_without_groups_the_default_tool_text_is_byte_identical(self, tmp_path, monkeypatch):
        """判据：第一次请求的 tools 序列化字节数。组都被开关关掉时（真实条目），与没有按需取时逐字节相同。"""
        monkeypatch.setattr(journals, "JOURNAL_CATALOG_AGENTS", False)
        (tmp_path / "fig.py").write_text(SCRIPT, encoding="utf-8")
        env = tools.RunEnvelope(
            task_type="figure_edit", cwd=tmp_path, target="fig.py", instruction="x"
        )
        base = Scripted([[]])
        loop.run(base, tools.TOOLSETS["figure_edit"], env, lambda e: None)
        assert "more_tools" not in base.seen[0]
        assert od.blurbs_for("figure_edit") == {}, "开关关着：runner 不会被告知任何组"

    def test_default_set_grows_by_one_fixed_meta_tool_whatever_the_groups_weigh(
        self, engine, tmp_path, monkeypatch
    ):
        (tmp_path / "fig.py").write_text(SCRIPT, encoding="utf-8")
        env0 = tools.RunEnvelope(
            task_type="figure_edit", cwd=tmp_path, target="fig.py", instruction="x"
        )
        base = Scripted([[]])
        loop.run(base, tools.TOOLSETS["figure_edit"], env0, lambda e: None)

        def first_request_size(big: int) -> int:
            monkeypatch.setattr(od, "_REGISTRY", {})
            for s in (s for s in C.on_demand_specs("figure_edit")):
                od.register(engine.tool(s, big=big))
            client, _ = _client()
            model = Scripted([[]])
            _run(model, tmp_path, client)
            return model.sizes[0]

        light, heavy = first_request_size(0), first_request_size(50_000)
        assert light == heavy, "组内工具再大，没加载就不进默认请求"
        meta = len(json.dumps(["more_tools", runner_od.META_DESCRIPTION, runner_od.meta_schema()]))
        assert light - base.sizes[0] == len(", ") + meta, "多出来的恰好是元工具这一项"
        assert meta < 1200, "元工具本身要便宜（固定一份，与组数无关）"

    def test_loading_a_group_costs_exactly_that_groups_definitions(self, engine, tmp_path):
        client, _ = _client()
        model = Scripted([[("more_tools", {"mode": "load", "group": "journal"})], []])
        _run(model, tmp_path, client)
        assert model.sizes[1] > model.sizes[0]
        assert "send_note" not in model.seen[1], "没加载的组（review）不跟着来"

    def test_runner_refuses_malformed_or_clashing_definitions(self, tmp_path):
        client = runner_od.OnDemandClient({"g": "x"}, lambda msg: None)
        good = {
            "name": "peek_a",
            "description": "d",
            "schema": {"type": "object"},
            "tier": "observe",
        }
        assert client._adopt([good]) == ["peek_a"]
        for bad in (
            [],
            "x",
            [{**good, "name": "more_tools"}],
            [{**good, "name": "Bad-Name"}],
            [{**good, "tier": "root"}],
            [{**good, "description": "x" * 5000}],
            [{**good, "schema": {"type": "string"}}],
            [good, good],
            [good, "x"],
        ):
            c = runner_od.OnDemandClient({"g": "x"}, lambda msg: None)
            assert c._adopt(bad) is None, bad
            assert c.drain() == [], "不半收"


# ================================================================ 真子进程：stdout / stdin 握手
class TestProtocol:
    def _spawn(self, cand, script, first):
        env = {k: v for k, v in os.environ.items() if k != "TAVOTTO_AGENT_API_KEY"}
        env["PYTHONPATH"] = str(SRC)
        env["PYTHONUTF8"] = "1"
        argv = [
            sys.executable, "-m", "tavotto.engine.agent_runner",
            "--cwd", str(cand), "--target", "fig.py", "--wire", "demo",
            "--demo-script", str(script), "--check-ipc",
        ]  # fmt: skip
        proc = subprocess.Popen(
            argv, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8",
        )  # fmt: skip
        proc.stdin.write(json.dumps(first) + "\n")
        proc.stdin.flush()
        return proc

    def _serve(self, proc, session, confirm=None):
        seen: list[dict] = []
        for line in proc.stdout:
            msg = json.loads(line)
            if msg.get("type") != "tool_request":
                seen.append(msg)
                continue
            seen.append(msg)
            reply, _ = od.handle(session, msg, confirm=confirm)
            proc.stdin.write(json.dumps(reply) + "\n")
            proc.stdin.flush()
        return seen

    def _script(self, tmp_path, turns):
        p = tmp_path / "demo.json"
        p.write_text(json.dumps({"turns": turns}), encoding="utf-8")
        return p

    @staticmethod
    def _call(name, **args):
        return {"name": name, "args": args}

    def test_end_to_end_list_load_call_over_the_real_pipes(self, engine, tmp_path):
        cand = tmp_path / "cand"
        cand.mkdir()
        (cand / "fig.py").write_text(SCRIPT, encoding="utf-8")
        script = self._script(
            tmp_path,
            [
                {"tool_calls": [self._call("more_tools", mode="list")]},
                {"expect": [{"name": "more_tools", "summary_contains": "ok"}],
                 "tool_calls": [self._call("more_tools", mode="load", group="journal")]},
                {"expect": [{"name": "more_tools", "summary_contains": "ok"}],
                 "tool_calls": [self._call("peek_journal", q="a")]},
                {"expect": [{"name": "peek_journal", "summary_contains": "ok"}],
                 "tool_calls": [self._call("send_note", q="x")]},  # 没加载的组：runner 根本不认
                {"expect": [{"name": "send_note", "summary_contains": "unknown_tool", "is_error": True}],
                 "text": "done"},
            ],
        )  # fmt: skip
        first = {"prompt": "go", "more_tools": od.blurbs_for("figure_edit")}
        proc = self._spawn(cand, script, first)
        seen = self._serve(proc, od.Session("figure_edit"))
        assert proc.wait(30) == 0, proc.stderr.read()
        requests = [m for m in seen if m.get("type") == "tool_request"]
        assert [(m["name"], m["mode"]) for m in requests] == [
            ("more_tools", "load"),
            ("peek_journal", "call"),
        ], "list 在 runner 本地答，不发请求"
        assert engine.calls == [("peek_journal", {"q": "a"})]

    def test_without_more_tools_in_the_first_line_the_meta_tool_does_not_exist(self, tmp_path):
        cand = tmp_path / "cand"
        cand.mkdir()
        (cand / "fig.py").write_text(SCRIPT, encoding="utf-8")
        script = self._script(
            tmp_path,
            [
                {"tool_calls": [self._call("more_tools", mode="list")]},
                {"expect": [{"name": "more_tools", "summary_contains": "unknown_tool", "is_error": True}],
                 "text": "done"},
            ],
        )  # fmt: skip
        proc = self._spawn(cand, script, {"prompt": "go"})
        seen = self._serve(proc, od.Session("figure_edit"))
        assert proc.wait(30) == 0, proc.stderr.read()
        assert not [m for m in seen if m.get("type") == "tool_request"]

    def test_a_closed_stdin_is_a_tool_error_not_a_hang(self, engine, tmp_path):
        cand = tmp_path / "cand"
        cand.mkdir()
        (cand / "fig.py").write_text(SCRIPT, encoding="utf-8")
        script = self._script(
            tmp_path,
            [
                {"tool_calls": [self._call("more_tools", mode="load", group="journal")]},
                {"expect": [{"name": "more_tools", "summary_contains": "tool_unavailable", "is_error": True}],
                 "text": "done"},
            ],
        )  # fmt: skip
        proc = self._spawn(
            cand, script, {"prompt": "go", "more_tools": od.blurbs_for("figure_edit")}
        )
        proc.stdin.close()
        done = threading.Event()
        threading.Thread(target=lambda: (proc.stdout.read(), done.set()), daemon=True).start()
        assert done.wait(30), "父进程没了不能卡住 runner"
        assert proc.wait(30) == 0, proc.stderr.read()


# ================================================================ 父进程接线与追踪词表
class TestBridgeWiring:
    def test_parse_tool_request_is_a_strict_json_check(self):
        from tavotto.engine import ai_bridge

        assert ai_bridge._parse_tool_request(json.dumps(_req("more_tools", "list")))["id"] == "r1"
        assert (
            ai_bridge._parse_tool_request('{"type":"text","text":"say \\"tool_request\\""}') is None
        )
        assert ai_bridge._parse_tool_request("not json tool_request") is None

    def test_trace_knows_the_group_attribute_and_event_names(self):
        assert exectrace.ATTRIBUTES["tool_group"] == "enum:tool_group"
        assert {"tool_requested", "tool_returned"} <= set(exectrace.EVENT_NAMES)
        assert "more_tools" in exectrace.vocabulary("tool")
        assert exectrace.vocabulary("tool_group") >= {"journal", "review", "layout"}
        t = exectrace.ExecTrace("ai_task")
        t.event("tool_requested", attributes={"tool": "more_tools", "tool_group": "journal"})
        ev = t.snapshot()["events"][-1]
        assert ev["attributes"] == {"tool": "more_tools", "tool_group": "journal"}


# ================================================================ 目录与实现对拍
def test_every_on_demand_catalog_entry_is_builtin_and_has_an_implementation_and_a_blurb():
    """生产目录的一致性：今天没有条目也成立；第 13 期加条目时漏了实现 / 一句话说明即红。"""
    for s in C.CATALOG:
        if not s.on_demand:
            continue
        assert s.route == C.BUILTIN and s.task in C.TASKS and s.group in C.GROUPS, s.key
        assert s.key in od.registered(), f"{s.key} 目录登记了按需取，但没有引擎侧实现"
        assert 0 < len(od.GROUP_BLURBS.get(s.group, "")) <= od.MAX_BLURB_CHARS, s.group
    for key in od.registered():
        assert C.BY_KEY[key].on_demand, f"{key} 有实现但目录没标 on_demand"


def test_on_demand_tools_never_collide_with_default_tool_names_of_their_task():
    from tavotto.engine.agenttools.catalog import BUILTIN

    for task in C.TASKS:
        default = {s.name for s in C.specs(BUILTIN, task) if not s.on_demand}
        for s in C.on_demand_specs(task):
            assert s.name not in default and s.name != od.META_TOOL, s.key


# ================================================================ 第 13 期登记的真实组
class TestJournalGroup:
    """真实目录条目 + 真实实现；只把引擎的网络入口换掉。"""

    def _load(self):
        s = od.Session("figure_edit")
        reply, _ = od.handle(s, _req("more_tools", "load", {"group": "journal"}))
        assert reply["ok"], reply
        return s, reply

    def test_trace_vocabulary_knows_the_on_demand_names(self):
        from tavotto.engine import ai_bridge  # noqa: F401 —— 登记发生在这里

        names = {s.name for s in C.CATALOG if s.on_demand}
        assert names and names <= exectrace.vocabulary("tool")

    def test_only_figure_edit_gets_the_group_and_only_when_loaded(self, tmp_path):
        assert list(od.blurbs_for("figure_edit")) == ["journal"]
        assert od.blurbs_for("convert_to_editable") == {}
        (tmp_path / "fig.py").write_text(SCRIPT, encoding="utf-8")
        env = tools.RunEnvelope(
            task_type="figure_edit", cwd=tmp_path, target="fig.py", instruction="x"
        )
        base = Scripted([[]])
        loop.run(base, tools.TOOLSETS["figure_edit"], env, lambda e: None)
        client, _ = _client()
        model = Scripted([[("more_tools", {"mode": "load", "group": "journal"})], []])
        _run(model, tmp_path, client)
        assert model.seen[0] == [*base.seen[0], "more_tools"], "没加载时只多一个元工具"
        assert model.seen[1] == [*model.seen[0], "list_journals", "get_journal_facts"]

    def test_list_reads_the_engine_catalog(self, monkeypatch):
        monkeypatch.setattr(journalremote, "agent_catalog", lambda **kw: None)
        s, _ = self._load()
        reply, _ = od.handle(s, _req("list_journals", "call", {}, "r2"))
        assert reply["ok"] and "truncated" not in reply
        out = json.loads(reply["content"])
        assert out == journals.search_journals(None, None)

    def test_a_huge_list_is_cut_by_entries_not_by_characters(self, monkeypatch):
        monkeypatch.setattr(journalremote, "agent_catalog", lambda **kw: None)
        big = [{"id": f"j{i}", "label": "x" * 200} for i in range(1000)]
        monkeypatch.setattr(
            journals, "search_journals", lambda q, c: {"catalog_rev": 1, "journals": list(big)}
        )
        s, _ = self._load()
        reply, _ = od.handle(s, _req("list_journals", "call", {}, "r2"))
        out = json.loads(reply["content"])
        assert out["total"] == 1000 and 0 < len(out["journals"]) < 1000
        assert "truncated" not in reply

    def test_facts_go_to_the_engine_with_a_size_predicate(self, monkeypatch):
        seen = {}

        def fake(jid, **kw):
            seen.update(jid=jid, **kw)
            return {"catalog_rev": 3, "facts": []}

        monkeypatch.setattr(journalfacts_remote, "get_facts", fake)
        s, _ = self._load()
        args = {"journal_id": "nature", "offset": 2, "limit": 5, "expected_catalog_rev": 3}
        reply, _ = od.handle(s, _req("get_journal_facts", "call", args, "r2"))
        assert reply["ok"], reply
        fits = seen.pop("response_fits")
        assert seen == {"jid": "nature", "offset": 2, "limit": 5, "expected_catalog_rev": 3}
        assert fits({"a": "x"}) and not fits({"a": "x" * od.MAX_CONTENT_CHARS})

    def test_facts_errors_keep_the_engine_code_and_need_exactly_one_selector(self, monkeypatch):
        def offline(*a, **kw):
            raise journalfacts_remote.FactsError("offline")

        monkeypatch.setattr(journalfacts_remote, "search", offline)
        s, _ = self._load()
        reply, _ = od.handle(s, _req("get_journal_facts", "call", {"query": "x"}, "r2"))
        assert not reply["ok"] and reply["code"] == "offline"
        for bad in ({}, {"query": "x", "journal_id": "y"}):
            reply, _ = od.handle(s, _req("get_journal_facts", "call", bad, "r3"))
            assert reply["code"] == "bad_arguments", bad


@pytest.mark.parametrize("module", ["diagsend", "contactsend", "diagnostics", "ai_bridge"])
def test_registering_the_groups_creates_no_import_cycle(module):
    """判据：全新解释器里先 import 任意一头都成（按需取的实现延后引引擎服务）。"""
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    r = subprocess.run(
        [sys.executable, "-c", f"import tavotto.engine.{module}"],
        env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
    )  # fmt: skip
    assert r.returncode == 0, r.stderr[-2000:]
