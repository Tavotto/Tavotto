"""整理数据开放给宿主（ADR 0248 第 7 期）：`tavotto_data_prepare`，经 MCP 真入口（`server.call_tool` / `tools/list`）。

判据的主语：**项目里的文件**（用户确认之前一个新文件都没有）、**回包**（`next` 指向哪一步、结果里没有绝对路径）、
**授权**（项目只来自授权根）、**开关**（关着时工具不出现、调用回 `data_prepare_unavailable`）。
"""

# ruff: noqa: F811  — 夹具从别的测试模块导入后在用例形参里同名使用（pytest 的写法）
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "codex-plugin" / "mcp"))

from tavotto.engine import (  # noqa: E402
    ai_data_prepare as dp,  # noqa: E402
    ai_data_prepare_session,
    config,
    preparehost,
)
from tavotto_mcp import bridge, server, usage  # noqa: E402
from test_mcp_server import _body, _call, _clean_sessions  # noqa: E402, F401
from test_preparehost import GOOD, RAW, _tree  # noqa: E402


@pytest.fixture
def proj(tmp_path, monkeypatch):
    root = (tmp_path / "proj").resolve()
    (root / "data").mkdir(parents=True)
    (root / "data" / "run.log").write_text(RAW, encoding="utf-8")
    monkeypatch.setenv(bridge.ROOTS_ENV, str(tmp_path))
    monkeypatch.setattr(dp, "PREPARE_DIR", tmp_path / "prepare")
    monkeypatch.setattr(config, "ai_settings", lambda: {})
    monkeypatch.setattr(ai_data_prepare_session, "default_python", lambda root: sys.executable)
    bridge._PREPARE_PROJECTS.clear()
    preparehost.reset_for_tests()
    yield root
    preparehost.reset_for_tests()
    bridge._PREPARE_PROJECTS.clear()


def _prep(**args):
    return _call("tavotto_data_prepare", args)


def _code(res):
    assert res.get("isError") is True, res
    return _body(res)["code"]


def test_the_tool_is_one_merged_tool_that_says_when_to_use_the_other_data_tools():
    tool = {t["name"]: t for t in server._tools()}["tavotto_data_prepare"]
    schema = tool["inputSchema"]
    assert schema["required"] == ["mode"]
    assert schema["properties"]["mode"]["enum"] == [
        "start",
        "status",
        "continue",
        "adopt",
        "discard",
    ]
    assert len(tool["description"]) <= 250
    assert "tavotto_data_inspect" in tool["description"] and "commit" in tool["description"]
    assert usage.properties("tavotto_data_prepare", "ok", seconds=0.1, client_name=None)[
        "tool"
    ] == ("other")


def test_full_flow_start_continue_adopt_through_the_mcp_entry(proj):
    before = _tree(proj)
    res = _prep(mode="start", project_path=str(proj), data="data/run.log")
    out = _body(res)
    sid = out["prepare_id"]
    assert out["status"] == "awaiting_script" and out["next"]["args"]["mode"] == "continue"
    assert "_project" not in out
    bad = _body(_prep(mode="continue", prepare_id=sid, content="nope("))
    assert bad["status"] == "needs_fix" and bad["next"]["args"]["mode"] == "continue"
    good = _prep(mode="continue", prepare_id=sid, content=GOOD)
    body = _body(good)
    # 通过后只问一次：先出采用预览（只看不写），由预览那句定稿问句问用户
    assert body["status"] == "ready" and body["next"]["tool"] == "tavotto_data_prepare", good
    assert body["next"]["args"] == {"mode": "adopt", "prepare_id": body["prepare_id"]}
    preview = _body(_prep(mode="adopt", prepare_id=sid))
    assert preview["status"] == "needs_confirmation" and _tree(proj) == before
    done = _body(_prep(mode="adopt", prepare_id=sid, explicit_confirm=True))
    assert done["status"] == "adopted", done
    assert done["next"]["tool"] == "tavotto_data_propose"
    assert done["next"]["args"]["table"] == done["table"]
    assert set(_tree(proj)) - set(before) == {done["script"], done["table"]}
    # 指给下一步的那张表确实能被出备选那条路读到（夹具只有两行：回「点数太少」也说明读到了）
    nxt = _call("tavotto_data_propose", done["next"]["args"])
    assert not nxt.get("isError"), nxt
    for shown in (res, good):
        assert str(proj) not in json.dumps(shown, ensure_ascii=False)


def test_data_relative_to_a_subfolder_project_path(proj):
    res = _prep(mode="start", project_path=str(proj / "data"), data="run.log")
    assert _body(res)["data"]["path"] in ("run.log", "data/run.log"), res


def test_project_must_be_inside_an_authorized_root(proj, tmp_path, monkeypatch):
    sid = _body(_prep(mode="start", project_path=str(proj), data="data/run.log"))["prepare_id"]
    narrow = tmp_path / "narrow"
    narrow.mkdir()
    monkeypatch.setenv(bridge.ROOTS_ENV, str(narrow))
    res = _prep(mode="continue", prepare_id=sid, content=GOOD)
    assert res.get("isError") is True, res
    assert not (proj / "data" / "tavotto_figures").exists()


def test_a_forgotten_session_points_back_to_start(proj):
    res = _prep(mode="status", prepare_id="000000000000")
    assert _code(res) == "prepare_not_found"
    assert _body(res)["next"]["args"]["mode"] == "start"


@pytest.mark.parametrize(
    "args",
    [
        {"mode": "nope"},
        {"mode": "start"},
        {"mode": "continue"},
        {"mode": "adopt", "prepare_id": "x", "explicit_confirm": "yes"},
    ],
)
def test_bad_arguments(proj, args):
    assert _code(_prep(**args)) == "bad_arguments"


def test_switched_off_hides_the_tool_and_refuses(proj, monkeypatch):
    monkeypatch.setattr(config, "ai_settings", lambda: {"data_figure": {"prepare": False}})
    assert "tavotto_data_prepare" not in {t["name"] for t in server._tools()}
    assert _code(_prep(mode="start")) == "data_prepare_unavailable"


def test_an_engine_without_preparehost_hides_the_tool(monkeypatch):
    real = bridge._optional_engine
    monkeypatch.setattr(
        bridge, "_optional_engine", lambda n: None if n == "preparehost" else real(n)
    )
    assert "tavotto_data_prepare" not in {t["name"] for t in server._tools()}
