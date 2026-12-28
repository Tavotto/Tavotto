"""「从数据到图」的 MCP 工具（ADR 0236 §二 / §四）：查看数据 → 出备选 → 新建图，选择题弹框优先、否则交给 Agent 转问。

真 MCP 桥、真引擎服务（`engine/ai_data_service.py`）；出备选与提交要真 worker（没有带科学栈的解释器就跳过那几条）。"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "codex-plugin" / "mcp"))

from tavotto.engine import (  # noqa: E402
    ai_data_figure,
    ai_data_propose as P,
    ai_data_recipe,
    ai_data_task,
    ai_figure_edit,
    ai_history,
    ai_tasks,
    config,
    pool as engine_pool,
)
from tavotto_mcp import bridge, dataask, rpc, server  # noqa: E402
from tests.test_ai_data_template import _csv  # noqa: E402

try:
    _HAS_WORKER = engine_pool.find_worker_python() is not None
except engine_pool.WorkerError:
    _HAS_WORKER = False
needs_worker = pytest.mark.skipif(not _HAS_WORKER, reason="没有带科学栈的解释器")


def simple_rows():
    rows = [["group", "value_mV"]]
    for gi, g in enumerate(("ctrl", "drugA", "drugB")):
        for k in range(6):
            rows.append([g, round(2 + gi * 1.5 + k * 0.3 + (k % 3) * 0.1, 3)])
    return rows


@pytest.fixture
def gate():
    return {"on": True}


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch, gate):
    monkeypatch.setenv(bridge.ROOTS_ENV, str(tmp_path / "work"))
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "appdata"))
    monkeypatch.setenv("TAVOTTO_NO_TELEMETRY", "1")
    monkeypatch.setenv("TAVOTTO_USER_ENV_DISCOVERY", "0")
    monkeypatch.setenv("PYTHONPATH", str(ROOT / "src"))
    monkeypatch.setattr(ai_figure_edit, "CANDIDATE_DIR", tmp_path / "cand")
    monkeypatch.setattr(P, "CANDIDATE_ROOT", tmp_path / "propose")
    monkeypatch.setattr(ai_history, "DB_PATH", tmp_path / "hist.sqlite3")
    monkeypatch.setattr(
        config, "ai_settings", lambda: {"data_figure": {"enabled": bool(gate["on"])}}
    )
    # 刷新只走本地（测试里绝不去探 5089 上的真应用）
    monkeypatch.setattr(bridge, "_app_reachable", lambda port, http: False)
    (tmp_path / "work").mkdir()
    bridge.reset_root_authority()
    ai_data_figure.reset_neutral_numbers()
    monkeypatch.setattr(ai_data_figure.secrets, "randbelow", lambda _n: 0)
    yield
    P.reset_for_tests()
    bridge.shutdown_all()
    bridge.reset_root_authority()
    ai_tasks.unregister(ai_data_task.V2_TASK_TYPE)


def _project(tmp_path: Path, files: dict[str, list]) -> Path:
    proj = tmp_path / "work" / "proj"
    for rel, rows in files.items():
        p = proj / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(_csv(rows), encoding="utf-8")
    return proj


def _srv() -> server.Server:
    return server.Server(rpc.StdioConnection(io.BytesIO(), io.BytesIO()))


def _call(srv: server.Server, name: str, args: dict) -> dict:
    return srv.dispatch("tools/call", {"name": name, "arguments": args})


def _handle(srv: server.Server, params: dict) -> dict:
    """经协议入口 `Server.handle` 走一次 tools/call（确认框的钩子挂在那里），读回写出的响应。"""
    out = io.BytesIO()
    srv.conn._out = out
    srv.handle({"jsonrpc": "2.0", "id": 41, "method": "tools/call", "params": params})
    replies = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
    return next(r for r in replies if r.get("id") == 41)["result"]


@pytest.fixture
def human_clock(monkeypatch):
    """作答耗时按「有人读完再点」计：每读一次钟前进 5 s（真人下限是 `HUMAN_RESPONSE_FLOOR_S`）。"""
    ticks = iter(range(10_000))
    monkeypatch.setattr(server, "_confirmation_clock", lambda: next(ticks) * 5.0)


# --------------------------------------------------------------------------- 工具清单与措辞表
def test_tools_follow_the_data_figure_switch(gate):
    names = {t["name"] for t in _srv().dispatch("tools/list", {})["tools"]}
    assert set(server.DATA_FIGURE_TOOLS) <= names
    gate["on"] = False
    names = {t["name"] for t in _srv().dispatch("tools/list", {})["tools"]}
    assert not set(server.DATA_FIGURE_TOOLS) & names
    out = _call(_srv(), "tavotto_data_inspect", {"project_path": "proj"})
    assert out["isError"] and out["structuredContent"]["code"] == "data_figure_unavailable"


def test_wording_tables_cover_the_engine_closed_sets():
    assert set(dataask.QUESTIONS) == set(ai_data_recipe.QUESTION_CODES)
    assert set(ai_data_recipe.CANDIDATE_CODES) <= set(dataask.CANDIDATES)


# --------------------------------------------------------------------------- 查看数据
def test_inspect_lists_tables_with_project_relative_paths(tmp_path):
    proj = _project(tmp_path, {"data/a.csv": simple_rows()})
    out = _call(_srv(), "tavotto_data_inspect", {"project_path": str(proj)})
    assert not out.get("isError"), out
    sc = out["structuredContent"]
    assert [f["path"] for f in sc["files"]] == ["data/a.csv"]
    assert [c["name"] for c in sc["files"][0]["columns"]] == ["group", "value_mV"]
    assert str(tmp_path) not in json.dumps(out, ensure_ascii=False)


def test_project_outside_the_authorized_root_is_refused(tmp_path):
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "a.csv").write_text(_csv(simple_rows()), encoding="utf-8")
    out = _call(_srv(), "tavotto_data_inspect", {"project_path": str(outside)})
    assert out["isError"]


def test_folder_escaping_the_project_is_refused(tmp_path):
    proj = _project(tmp_path, {"data/a.csv": simple_rows()})
    out = _call(_srv(), "tavotto_data_inspect", {"project_path": str(proj), "folder": "../.."})
    assert out["isError"]
    assert out["structuredContent"]["code"] == "data_path_outside_project"


# --------------------------------------------------------------------------- 出备选 → 新建图
@needs_worker
def test_inspected_path_works_with_the_same_folder(tmp_path):
    """查看数据回的是相对项目的路径；照文档连同同一个 folder 传给出备选也要找得到（Codex #2676 P2）"""
    proj = _project(tmp_path, {"data/a.csv": simple_rows()})
    srv = _srv()
    seen = _call(srv, "tavotto_data_inspect", {"project_path": str(proj), "folder": "data"})
    path = seen["structuredContent"]["files"][0]["path"]
    assert path == "data/a.csv"
    res = _call(
        srv, "tavotto_data_propose", {"project_path": str(proj), "folder": "data", "table": path}
    )
    assert not res.get("isError"), res
    assert res["structuredContent"]["kind"] == "candidates", res["structuredContent"]
    # 相对 folder 的写法照旧
    res = _call(
        srv, "tavotto_data_propose", {"project_path": str(proj), "folder": "data", "table": "a.csv"}
    )
    assert res["structuredContent"]["kind"] == "candidates"


@needs_worker
def test_propose_then_commit_creates_only_new_files(tmp_path):
    proj = _project(tmp_path, {"data/a.csv": simple_rows()})
    before = (proj / "data" / "a.csv").read_bytes()
    srv = _srv()
    res = _call(srv, "tavotto_data_propose", {"project_path": str(proj), "folder": "data"})
    assert not res.get("isError"), res
    view = res["structuredContent"]
    assert view["kind"] == "candidates"
    assert view["items"] and all("thumbnail_url" not in i for i in view["items"])
    assert any(c["type"] == "image" for c in res["content"]), "排在前面的备选带缩略图"
    first = view["items"][0]
    done = _call(
        srv,
        "tavotto_data_commit",
        {"project_path": str(proj), "session": view["session"], "id": first["id"]},
    )
    assert not done.get("isError"), done
    out = done["structuredContent"]
    assert out["ok"] and out["script"].startswith("data/tavotto_figures/")
    assert (proj / out["script"]).is_file()
    assert out["data_check"] in ("verified", "unverifiable")
    assert (proj / "data" / "a.csv").read_bytes() == before, "用户数据一个字节不动"
    assert str(tmp_path) not in json.dumps(done, ensure_ascii=False)
    # 新脚本已登记：随后能直接打开
    reg = json.loads((proj / "tavotto_registry.json").read_text(encoding="utf-8"))
    assert out["script"] in reg["scripts"]


@needs_worker
def test_commit_is_idempotent_by_client_request_id(tmp_path):
    proj = _project(tmp_path, {"data/a.csv": simple_rows()})
    srv = _srv()
    view = _call(srv, "tavotto_data_propose", {"project_path": str(proj), "folder": "data"})[
        "structuredContent"
    ]
    args = {
        "project_path": str(proj),
        "session": view["session"],
        "id": view["items"][0]["id"],
        "client_request_id": "rq-commit-1",
    }
    first = _call(srv, "tavotto_data_commit", args)["structuredContent"]
    again = _call(srv, "tavotto_data_commit", args)["structuredContent"]
    assert again["deduped"] and again["script"] == first["script"]
    assert (
        len(list((proj / "data" / "tavotto_figures").glob("*.py"))) == 2
    )  # 脚本 + 公共模块，没有第二份


# --------------------------------------------------------------------------- 选择题：弹框优先、否则转问
def _two_tables(tmp_path):
    return _project(tmp_path, {"data/a.csv": simple_rows(), "data/b.csv": simple_rows()})


@needs_worker
def test_p_values_brought_by_the_agent_never_reach_the_engine(tmp_path, monkeypatch):
    """显著性标注的 P 值只由用户在数据页填：Agent 在 answers 里带来的当没给，别的回答照传。"""
    got = {}

    def propose(root, **kw):
        got.update(kw)
        return {"kind": "none"}

    proj = _project(tmp_path, {"a.csv": simple_rows()})
    monkeypatch.setattr(bridge._data_service(), "propose", propose)
    marks = {"as": "p", "pairs": [{"a": ["ctrl", ""], "b": ["drugA", ""], "p": "0.001"}]}
    bridge.data_propose(str(proj), answers={"design": "independent", "signif": marks})
    assert got["answers"] == {"design": "independent"}


def test_ask_without_elicitation_is_returned_for_the_agent_to_relay(tmp_path, monkeypatch):
    proj = _two_tables(tmp_path)
    monkeypatch.setattr(bridge, "client_supports_elicitation", lambda: False)
    srv = _srv()
    res = srv._ask_data_questions(
        {
            "name": "tavotto_data_propose",
            "arguments": {"project_path": str(proj), "folder": "data"},
        },
        _call(srv, "tavotto_data_propose", {"project_path": str(proj), "folder": "data"}),
    )
    view = res["structuredContent"]
    assert view["kind"] == "ask" and view["question_code"] == "pick_table"
    assert "不要替用户选" in res["content"][0]["text"]


@needs_worker
def test_ask_with_elicitation_uses_the_users_choice(tmp_path, monkeypatch, human_clock):
    proj = _two_tables(tmp_path)
    monkeypatch.setattr(bridge, "client_supports_elicitation", lambda: True)
    srv = _srv()
    asked: list[dict] = []

    def fake_request(label, method, params, timeout):
        asked.append(params)
        enum = params["requestedSchema"]["properties"]["choice"]["enum"]
        pick = next(e for e in enum if e.startswith("b.csv"))
        return {"result": {"action": "accept", "content": {"choice": pick}}}, None

    monkeypatch.setattr(srv, "_client_request", fake_request)
    params = {
        "name": "tavotto_data_propose",
        "arguments": {"project_path": str(proj), "folder": "data"},
    }
    res = _handle(srv, params)
    view = res["structuredContent"]
    assert asked and "要用哪一份数据" in asked[0]["message"]
    assert view["kind"] == "candidates"
    assert view["user_answers"] == {"table": "b.csv"}
    assert {i["values"]["table"] for i in view["items"]} == {"b.csv"}


@needs_worker
def test_declined_elicitation_falls_back_to_the_ask(tmp_path, monkeypatch):
    proj = _two_tables(tmp_path)
    monkeypatch.setattr(bridge, "client_supports_elicitation", lambda: True)
    srv = _srv()
    monkeypatch.setattr(
        srv, "_client_request", lambda *a: ({"result": {"action": "decline"}}, None)
    )
    params = {
        "name": "tavotto_data_propose",
        "arguments": {"project_path": str(proj), "folder": "data"},
    }
    res = _handle(srv, params)
    assert res["structuredContent"]["kind"] == "ask"


@needs_worker
@pytest.mark.parametrize("how", ["auto_review_meta", "too_fast"])
def test_an_accept_the_host_gave_for_the_user_is_not_a_confirmation(tmp_path, monkeypatch, how):
    """宿主自动审查替用户点的 accept 不是用户确认：不并进答案，原样交回 Agent 转问。"""
    proj = _two_tables(tmp_path)
    monkeypatch.setattr(bridge, "client_supports_elicitation", lambda: True)
    if how == "auto_review_meta":
        ticks = iter(range(10_000))
        monkeypatch.setattr(server, "_confirmation_clock", lambda: next(ticks) * 5.0)
    else:
        monkeypatch.setattr(server, "_confirmation_clock", lambda: 0.0)
    srv = _srv()

    def fake_request(label, method, params, timeout):
        enum = params["requestedSchema"]["properties"]["choice"]["enum"]
        body = {"action": "accept", "content": {"choice": enum[0]}}
        if how == "auto_review_meta":
            key, value = server.AUTO_REVIEWER_META
            body["_meta"] = {key: value}
        return {"result": body}, None

    monkeypatch.setattr(srv, "_client_request", fake_request)
    params = {
        "name": "tavotto_data_propose",
        "arguments": {"project_path": str(proj), "folder": "data"},
    }
    view = _handle(srv, params)["structuredContent"]
    assert view["kind"] == "ask" and "user_answers" not in view


# --------------------------------------------------------------------------- 恢复、项目根、预算
def test_commit_on_a_lost_session_points_back_to_propose(tmp_path):
    proj = _project(tmp_path, {"data/a.csv": simple_rows()})
    out = _call(
        _srv(),
        "tavotto_data_commit",
        {"project_path": str(proj), "session": "0" * 24, "id": "c0"},
    )
    assert out["isError"]
    sc = out["structuredContent"]
    assert sc["code"] == "propose_session_expired"
    assert sc["next"]["tool"] == "tavotto_data_propose"
    assert sc["next"]["args"]["project_path"] == str(proj)
    assert "propose_session_expired" not in out["content"][0]["text"], "码不进念给用户的文字"


@needs_worker
def test_project_path_inside_a_gallery_registers_into_that_gallery(tmp_path):
    proj = _project(tmp_path, {"data/a.csv": simple_rows()})
    (proj / "tavotto_registry.json").write_text(
        json.dumps({"version": 1, "scripts": {}}), encoding="utf-8"
    )
    srv = _srv()
    view = _call(srv, "tavotto_data_propose", {"project_path": str(proj / "data")})[
        "structuredContent"
    ]
    assert view["kind"] == "candidates", view
    done = _call(
        srv,
        "tavotto_data_commit",
        {
            "project_path": str(proj / "data"),
            "session": view["session"],
            "id": view["items"][0]["id"],
        },
    )["structuredContent"]
    assert done["script"].startswith("data/tavotto_figures/")
    assert not (proj / "data" / "tavotto_registry.json").exists(), "不在子目录里另建第二个注册表"
    reg = json.loads((proj / "tavotto_registry.json").read_text(encoding="utf-8"))
    assert done["script"] in reg["scripts"]


def test_oversized_result_keeps_its_handles():
    big = {
        "content": [
            {"type": "text", "text": "x" * 10},
            {"type": "image", "data": "A" * (300 * 1024), "mimeType": "image/png"},
        ],
        "structuredContent": {"kind": "candidates", "session": "s" * 24, "items": [{"id": "c1"}]},
    }
    out = server._fit_data_budget(big)
    assert server._inspection_result_size(out) <= server.DATA_RESULT_BUDGET_BYTES
    assert out["structuredContent"]["session"] == "s" * 24
    assert out["structuredContent"]["items"] == [{"id": "c1"}]
    assert "thumbnails" in out["structuredContent"]["elided"]


def test_commit_reply_carries_no_body_row_name(tmp_path, monkeypatch):
    """提交回包里的系列名（拟合、缩减、格子计数）与出备选同一套换名。"""
    from tavotto.engine import ai_data_service as svc
    from tests.test_ai_data_bins import profiles
    from tests.test_ai_data_xlsx_layers import book

    project = tmp_path / "work" / "proj"
    project.mkdir(parents=True)
    book(project, profiles(), ["B1:D1", "B9:G9"])
    monkeypatch.setattr(
        svc.ai_data_propose.tpl,
        "fit_report",
        lambda *_a: [{"series": "Readings 1 · A before"}],
    )
    srv = _srv()
    args = {"project_path": str(project), "table": "t.xlsx", "include_thumbnails": False}
    proposed = _call(srv, "tavotto_data_propose", args)["structuredContent"]
    assert "session" in proposed, proposed
    args = {
        "project_path": str(project),
        "session": proposed["session"],
        "id": proposed["items"][0]["id"],
    }
    out = _call(srv, "tavotto_data_commit", args)["structuredContent"]
    assert out["ok"], out
    assert out["fits"] == [{"series": "Readings 1 · row 1"}]


def test_commit_reply_names_no_measured_condition_in_its_fits(tmp_path):
    """按初始浓度分组的动力学表：真实提交算出的拟合带组名，组名里是数据行的值。"""
    from tests.test_ai_data_kinetic_sections import measurements
    from tests.test_ai_data_xlsx_layers import book

    project = tmp_path / "work" / "proj"
    project.mkdir(parents=True)
    book(project, [*measurements(137.25), [], *measurements(211.5)])
    srv = _srv()
    proposed = _call(
        srv,
        "tavotto_data_propose",
        {
            "project_path": str(project),
            "table": "t.xlsx",
            "reading": {"region": "A1:G17"},
            "include_thumbnails": False,
        },
    )["structuredContent"]
    assert "session" in proposed, proposed
    assert "137.25" not in json.dumps(proposed, ensure_ascii=False)
    replies = []
    for item in proposed["items"]:
        args = {"project_path": str(project), "session": proposed["session"], "id": item["id"]}
        replies.append(_call(srv, "tavotto_data_commit", args)["structuredContent"])
    text = json.dumps(replies, ensure_ascii=False)
    assert any(r.get("fits") for r in replies), replies
    assert "level 1" in text and "= 137.25" not in text and "= 211.5" not in text, text[:1500]
