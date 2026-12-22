"""内置 Agent 按需取的排版组（ADR 0248 第 13 期）。

判据的主语：

* 「写入要方案、要摘要、要基线」量的是**磁盘上排版文件的字节**，不是回包里写了什么；
* 「不盖掉桌面没保存的修改」量的是**桌面的自动保存槽位字节**和**桌面拿旧基线保存时的 HTTP 结果**；
* 「看不了图不发图」量的是回给 runner 的那一行里有没有 `images`。

量子图用假 `layout host`（与 `test_layoutannotate` 同一个量法）；真 worker 的量法单独一条（文件末尾）。
"""

from __future__ import annotations

import json

import pytest

from tavotto import app as m
from tavotto.engine import (
    ai_bridge,
    ai_history,
    atomicio,
    documents,
    drawingsession,
    layoutannotate as la,
)
from tavotto.engine.agenttools import (
    builtin_groups,  # noqa: F401 —— 登记各组
    catalog as C,
    ondemand as od,
)
from test_layoutannotate import _doc, _items, measure
from test_vector_edit_measure_e2e import project as vector_project  # noqa: F401 —— 夹具

LAYOUT = "组图"


class Host:
    def __init__(self):
        self.pdfs: dict[str, str] = {}
        self.closed = 0

    def measure(self, panel, requests):
        return measure(panel, requests)

    def render_for(self, panel):
        return None

    def close(self):
        self.closed += 1


@pytest.fixture
def project(tmp_path):
    drawingsession.reset()
    (tmp_path / "tavottofile").mkdir()
    atomicio.write_json(tmp_path / "tavottofile" / f"{LAYOUT}.json", _doc(), indent=1)
    yield tmp_path
    drawingsession.reset()


def _file(project) -> str:
    """排版此刻正文的修订号（写过之后可能换成目录形态，不能直接读 `<名>.json`）。"""
    return la.open_layout(project, LAYOUT).revision


class Agent:
    def __init__(self, project, **over):
        self.host = Host()
        self.ctx = od.Context(project=str(project), open_layout_host=lambda: self.host, **over)
        self.session = od.Session("figure_edit", context=self.ctx)
        self.n = 0

    def request(self, name, mode, args, **extra):
        self.n += 1
        msg = {"type": "tool_request", "id": f"r{self.n}", "name": name, "mode": mode, "args": args}
        return od.handle(self.session, {**msg, **extra})[0]

    def load(self):
        return self.request("more_tools", "load", {"group": "layout"})

    def call(self, name, _extra=None, **args):
        reply = self.request(name, "call", args, **(_extra or {}))
        try:
            reply["json"] = json.loads(reply["content"])
        except ValueError:
            reply["json"] = None
        return reply


@pytest.fixture
def agent(project):
    a = Agent(project)
    assert a.load()["ok"]
    return a


def _plan(agent):
    base = agent.call("layout_scene")["json"]["base_revision"]
    reply = agent.call("layout_annotate_plan", items=_items(), base_revision=base)
    assert reply["ok"], reply
    return base, reply["json"]["echo_digest"]


def test_plan_writes_nothing_then_apply_and_undo(project, agent):
    before = _file(project)
    base, digest = _plan(agent)
    assert _file(project) == before, "plan 只算不写"
    done = agent.call(
        "layout_annotate_apply", items=_items(), base_revision=base, echo_digest=digest
    )
    assert done["ok"] and done["json"]["written"], done
    assert _file(project) != before
    assert done["json"]["drawing"]["writes_left"] == drawingsession.WRITES_MAX - 1
    undone = agent.call("layout_annotate_undo", undo_token=done["json"]["undo_token"])
    assert undone["ok"] and _file(project) == before


@pytest.mark.parametrize("wrong", ["echo_digest", "base_revision"])
def test_apply_needs_the_plans_digest_and_an_unchanged_base(project, agent, wrong):
    base, digest = _plan(agent)
    args = {"items": _items(), "base_revision": base, "echo_digest": digest, wrong: "0" * 16}
    before = _file(project)
    reply = agent.call("layout_annotate_apply", **args)
    assert not reply["ok"], reply
    assert _file(project) == before


def test_edit_plan_apply_keeps_the_same_two_steps(project, agent):
    base = agent.call("layout_scene")["json"]["base_revision"]
    ops = [{"op": "add", "items": _items()}]
    plan = agent.call("layout_edit_plan", ops=ops, base_revision=base)
    assert plan["ok"], plan
    before = _file(project)
    done = agent.call(
        "layout_edit_apply", ops=ops, base_revision=base, echo_digest=plan["json"]["echo_digest"]
    )
    assert done["ok"], done
    assert _file(project) != before


def test_read_only_and_cancelled_tasks_write_nothing(project):
    reader = Agent(project, writable=False)
    reply = reader.load()
    names = [t["name"] for t in reply["tools"]]
    assert "layout_scene" in names and not {n for n in names if n.endswith(("_apply", "_undo"))}
    cancelled = Agent(project)
    cancelled.load()
    base, digest = _plan(cancelled)
    cancelled.ctx.cancelled = lambda: True
    before = _file(project)
    reply = cancelled.call(
        "layout_annotate_apply", items=_items(), base_revision=base, echo_digest=digest
    )
    assert reply["code"] == "cancelled" and _file(project) == before


@pytest.mark.parametrize("tool", ["layout_annotate_apply", "layout_edit_apply"])
def test_stop_during_the_remeasure_writes_nothing(project, agent, tool):
    """提交要先重量子图：停在这段时间里的任务不许再落盘。"""
    base = agent.call("layout_scene")["json"]["base_revision"]
    if tool == "layout_annotate_apply":
        payload = {"items": _items()}
    else:
        payload = {"ops": [{"op": "add", "items": _items()}]}
    plan = agent.call(tool.replace("_apply", "_plan"), base_revision=base, **payload)
    assert plan["ok"], plan
    stopped: list[bool] = []
    agent.ctx.cancelled = lambda: bool(stopped)
    agent.host.measure = lambda panel, requests: stopped.append(True) or measure(panel, requests)
    before = _file(project)
    reply = agent.call(tool, base_revision=base, echo_digest=plan["json"]["echo_digest"], **payload)
    assert stopped and reply["code"] == "cancelled" and _file(project) == before, reply
    assert agent.ctx.layout_writes == 0


def test_without_a_layout_host_the_group_does_not_exist(project):
    assert "layout" not in od.blurbs_for("figure_edit", od.Context(project=str(project)))
    assert "layout" not in od.blurbs_for("figure_edit")


@pytest.mark.parametrize("written", [False, True])
def test_round_budget_is_the_same_ledger_as_the_plugins(project, agent, written):
    """次数与宿主同一本账、同一上限；用完就停——内置不给退路方案，只许画框和文字也一样拒。"""
    base = agent.call("layout_scene")["json"]["base_revision"]
    key = drawingsession.key_of(
        str(project), LAYOUT, la.effective_canvas_id(str(project), LAYOUT, None)
    )
    for _ in range(drawingsession.ROUNDS_MAX):
        drawingsession.charge(key, "rounds")
    if written:
        drawingsession.charge(key, "writes")
    before = _file(project)
    reply = agent.call("layout_annotate_plan", items=_items(), base_revision=base)
    assert reply["code"] == "drawing_budget_exhausted", reply
    out = reply["json"]
    assert "fallback_left" not in out["drawing"] and "best_version" not in out
    assert ("What was written stays" if written else "Nothing was written") in out["next_step"]
    assert _file(project) == before


def test_write_budget_stops_the_third_write(project, agent):
    key = drawingsession.key_of(
        str(project), LAYOUT, la.effective_canvas_id(str(project), LAYOUT, None)
    )
    base, digest = _plan(agent)
    for _ in range(drawingsession.WRITES_MAX):
        drawingsession.charge(key, "writes")
    before = _file(project)
    reply = agent.call(
        "layout_annotate_apply", items=_items(), base_revision=base, echo_digest=digest
    )
    assert reply["code"] == "drawing_budget_exhausted" and _file(project) == before


def test_images_only_go_to_a_runner_that_asks_and_a_model_that_can_see(project, agent):
    assert "images" not in agent.call("layout_render", region="page"), "旧 runner 不声明 images"
    seen = agent.call("layout_render", {"images": True}, region="page")
    assert seen["ok"] and seen["images"][0]["mime_type"] == "image/png", seen
    blind = Agent(project, vision=False)
    blind.load()
    left = drawingsession.RENDERS_MAX - 2
    reply = blind.call("layout_render", {"images": True}, region="page")
    assert reply["ok"] and "images" not in reply
    assert reply["json"]["drawing"]["renders_left"] == left, "没发出去的图不扣账"


def test_preflight_and_story_read_without_writing(project, agent):
    before = _file(project)
    pre = agent.call("layout_preflight")
    assert pre["ok"] and pre["json"]["layout"] == LAYOUT and "report" in pre["json"], pre
    assert agent.call("layout_story")["json"]["panels_by_ref"] == {"P1": "figures/fig1.pdf"}
    assert agent.call("mechanism_catalog")["ok"]
    assert _file(project) == before


@pytest.mark.parametrize(
    "binding, expected",
    [
        (None, "readability-v1"),
        ({"id": "lab-publication-v1"}, "lab-publication-v1"),
        ({"id": "gone-from-this-machine"}, "readability-v1"),
    ],
)
def test_preflight_follows_the_canvas_binding_like_the_app(project, agent, binding, expected):
    """依据是画布上的绑定（前端 `resolveCheckSpec` 同序），不是固定的默认规则。"""
    doc = _doc()
    if binding:
        doc["canvases"][0]["profile"] = binding
    atomicio.write_json(project / "tavottofile" / f"{LAYOUT}.json", doc, indent=1)
    assert agent.call("layout_preflight")["json"]["profile"]["profile_id"] == expected


def test_preflight_uses_the_journal_the_canvas_is_bound_to(project, agent):
    """期刊绑定（快照 + 覆盖 + journalRef）：阈值取期刊的，回包点得出期刊名。"""
    plain = agent.call("layout_preflight")["json"]
    doc = _doc()
    doc["canvases"][0]["profile"] = {
        "id": "journal-base-v1",
        "journal": {"page_widths_mm": {"single": 33, "double": 66}},
        "journalRef": {"id": "demo", "label": "Demo Journal"},
    }
    atomicio.write_json(project / "tavottofile" / f"{LAYOUT}.json", doc, indent=1)
    bound = agent.call("layout_preflight")["json"]
    assert bound["journal_ref"]["label"] == "Demo Journal"
    assert bound["report"] != plain["report"]


def test_the_task_remembers_that_it_changed_the_layout(project, agent):
    """终态「改了排版」的依据：真写进去才记，撤掉就不算。"""
    base, digest = _plan(agent)
    assert agent.ctx.layout_writes == 0
    done = agent.call(
        "layout_annotate_apply", items=_items(), base_revision=base, echo_digest=digest
    )
    assert agent.ctx.layout_writes == 1
    assert agent.call("layout_annotate_undo", undo_token=done["json"]["undo_token"])["ok"]
    assert agent.ctx.layout_writes == 0


@pytest.mark.parametrize("writes", [0, 1])
def test_a_layout_only_change_reaches_the_task_and_survives_a_restart(
    tmp_path, monkeypatch, writes
):
    """脚本一行没动时，实时结局与历史行都要说得出「改了排版」。"""
    monkeypatch.setattr(ai_history, "DB_PATH", tmp_path / "h.sqlite3")
    ai_history.record_start(
        {
            "id": "s1",
            "provider": "builtin",
            "script": "f.py",
            "project": str(tmp_path.resolve()),
            "prompt": "p",
        }
    )
    ctx = od.Context(layout_writes=writes)
    sess = {"id": "s1", "status": "done", "diff": "", "changed": False, "transcript": [],
            "refresh": None, "error": None, "od_context": ctx, "task": {"task_type": "figure_edit"}}  # fmt: skip
    ai_bridge._finish_session(sess)  # noqa: SLF001
    assert bool(sess["task"].get("layout_written")) is bool(writes)
    row = ai_history.get("s1")
    assert row["layout_written"] is bool(writes)
    assert bool(ai_bridge._restored_task(row)) is bool(writes)  # noqa: SLF001
    changed = ai_history.changes_since(str(tmp_path.resolve()), 0)["rows"]
    assert [bool(r["layout_written"]) for r in changed] == [bool(writes)]


def test_closing_the_context_closes_the_host_once_and_stays_closed(project, agent):
    agent.call("layout_scene")
    agent.ctx.close()
    agent.ctx.close()
    assert agent.host.closed == 1
    assert not agent.call("layout_scene")["ok"]


def test_every_layout_tool_is_loadable_by_a_real_runner(project, agent):
    """父进程给的定义必须过 runner 的形状上限，否则整组加载失败（模型只看到「不可用」）。"""
    from tavotto.engine.agent_runner import ondemand as runner_od

    agent2 = Agent(project)
    client = runner_od.OnDemandClient(
        od.blurbs_for("figure_edit", agent2.ctx), lambda msg: od.handle(agent2.session, msg)[0]
    )
    result = client._meta({"mode": "load", "group": "layout"})  # noqa: SLF001
    assert not result.is_error, result.content
    expected = [s.name for s in C.on_demand_specs("figure_edit") if s.group == "layout"]
    assert sorted(t.name for t in client.drain()) == sorted(expected) and len(expected) == 14


def test_the_edit_vocabulary_is_fetched_on_demand(agent):
    """默认说明只列常用操作；完整词汇一次只读取回，工具名换成内置路线上的叫法，且不占方案轮次。"""
    from tavotto.engine import vectoredit as ve

    short = json.dumps(od.registered()["builtin:figure_edit:layout_edit_plan"].schema())
    assert "layout_edit_reference" in short and "pathfinder" not in short
    got = agent.call("layout_edit_reference")
    assert got["ok"], got
    full = got["json"]["reference"]
    for op in ("pathfinder", "set_tokens", "move_anchors", "mechanism_catalog"):
        assert op in full
    assert "tavotto_mechanism_catalog" not in full
    assert len(full) >= len(ve.OPS_DOC + ve.OPS_DOC_TOKENS) - 40


def test_the_runner_hands_the_replys_image_to_the_model(project):
    """父进程回的图要落到 `ToolResult.images`；旧父进程不带 `images`（也不认请求里的声明）时照常只有文字。"""
    from tavotto.engine.agent_runner import ondemand as runner_od

    agent = Agent(project)
    sent: list[dict] = []

    def ask(msg):
        sent.append(msg)
        return od.handle(agent.session, msg)[0]

    client = runner_od.OnDemandClient(od.blurbs_for("figure_edit", agent.ctx), ask)
    client._meta({"mode": "load", "group": "layout"})  # noqa: SLF001
    render = next(t for t in client.drain() if t.name == "layout_render")
    result = render.handler({"region": "page"})
    assert sent[-1]["images"] is True
    assert [i.mime_type for i in result.images] == ["image/png"]


# ================================================================ 桌面开着、有没保存的修改
def test_an_agent_write_never_clobbers_what_the_desktop_has_not_saved(tmp_path, monkeypatch):
    drawingsession.reset()
    m.reset_projects()
    monkeypatch.setattr(m, "LAYOUT_DIR", tmp_path / "data_layouts")
    monkeypatch.setattr(m, "AUTOSAVE_DIR", tmp_path / "data_layouts" / documents.AUTOSAVE_DIRNAME)
    m.app.config["TESTING"] = True
    project = tmp_path / "proj"
    (project / "tavottofile").mkdir(parents=True)
    atomicio.write_json(project / "tavottofile" / f"{LAYOUT}.json", _doc(), indent=1)
    pj = m.open_project(str(project))["id"]
    try:
        client, headers = m.app.test_client(), {"X-Tavotto-Project": pj}
        opened = client.get(f"/api/layouts/{LAYOUT}", headers=headers)
        base = opened.headers["X-Tavotto-Revision"]
        # 桌面在内存里改过、只进了自动保存槽位、还没写回项目文件
        unsaved = json.loads(opened.data)
        unsaved["canvases"][0]["objects"][0]["x"] = 33.0
        slot = client.put("/api/autosave/d_desktop01", json=unsaved, headers=headers)
        assert slot.status_code == 200, slot.data
        slot_bytes = client.get("/api/autosave/d_desktop01", headers=headers).data

        agent = Agent(project)
        agent.load()
        rev, digest = _plan(agent)
        assert rev == base
        done = agent.call(
            "layout_annotate_apply", items=_items(), base_revision=rev, echo_digest=digest
        )
        assert done["ok"], done
        written = _file(project)

        assert client.get("/api/autosave/d_desktop01", headers=headers).data == slot_bytes
        saved = client.post(
            f"/api/layouts/{LAYOUT}?base_revision={base}&target=project",
            json=unsaved,
            headers=headers,
        )
        assert saved.status_code == 409, saved.data
        assert _file(project) == written, "桌面带旧基线的保存也盖不掉 Agent 写下的那份"
        got = client.get(
            f"/api/layouts/{LAYOUT}/agent-additions?base_revision={base}", headers=headers
        ).get_json()
        assert got["available"] is True and got["count"] == 2, got
    finally:
        drawingsession.reset()
        m.reset_projects()


# ================================================================ 应用注入的真量法
def test_the_apps_layout_host_measures_with_a_real_worker(vector_project):  # noqa: F811
    """假 host 之外的一条：真项目、真脚本、真 worker——量得到 manifest，PDF 留到任务结束才删。"""
    from pathlib import Path

    from test_vector_edit_measure_e2e import _panel

    host = m._AgentLayoutHost(m.current_ctx())  # noqa: SLF001
    try:
        out = host.measure(_panel(), [{"axes": "axes_0", "x": 1, "y": 0.5}])
        assert out["draw_manifest"]["elements"] and out["data_points"][0]["status"] == "ok"
        pdf = Path(host.pdfs["o_panel001"])
        assert pdf.read_bytes().startswith(b"%PDF")
        fid, render = host.render_for(_panel())
        assert fid == "FigM.pdf" and render([])

        def broken(_panel):
            raise la.PanelUnavailable("export_failed")

        host._worker = broken  # noqa: SLF001
        with pytest.raises(la.PanelUnavailable):
            host.measure(_panel(), [])
        assert "o_panel001" not in host.pdfs, "量不出来就不能继续拿上一次的 PDF 当现状"
    finally:
        host.close()
    assert not pdf.exists()


@pytest.mark.parametrize("code", ["no_script", "export_failed"])
def test_a_failed_remeasure_drops_the_earlier_pdf(vector_project, monkeypatch, code):  # noqa: F811
    """同一任务里先量成功、改了脚本 / 数据后再量失败：留着旧 PDF 的话，导出会悄悄交出旧图（#3292）。"""
    host = m._AgentLayoutHost(m.current_ctx())  # noqa: SLF001
    panel = {"id": "o_panel001", "fileId": "FigM.pdf"}

    def fail(_panel):
        raise la.PanelUnavailable(code)

    monkeypatch.setattr(host, "_worker", fail)
    host.pdfs["o_panel001"] = "earlier.pdf"
    try:
        with pytest.raises(la.PanelUnavailable):
            host.measure(panel, [])
        assert "o_panel001" not in host.pdfs
    finally:
        host.close()


def test_item_syntax_is_the_same_text_on_both_routes():
    """条目写法有两份字面量（插件不依赖引擎版本，内置在引擎里）：一处改了另一处要跟着改。"""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "codex-plugin" / "mcp"))
    from tavotto_mcp import server

    assert (
        server._LAYOUT_ITEMS["description"]
        == la.ITEMS_DOC + "全文见 tavotto_guide section=layout-annotate。"
    )
