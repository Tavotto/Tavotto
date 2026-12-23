"""项目目标期刊开放给宿主（ADR 0248 第 6 期）：`tavotto_project_journal`，经 MCP 真入口（`server.call_tool` / `tools/list`）。

不起 worker、不联网：排版是手写的目录形态文件，期刊用内置种子目录。
"""

# ruff: noqa: F811  — 夹具从别的测试模块导入后在用例形参里同名使用（pytest 的写法）
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "codex-plugin" / "mcp"))

from tavotto.engine import journals, profiles, projectjournal  # noqa: E402
from tavotto_mcp import bridge, server  # noqa: E402
from test_mcp_server import _body, _call, _clean_sessions, project  # noqa: E402, F401
from test_mcp_versions import _args, _layout_bytes, layout_project  # noqa: E402, F401

NAME = "tavotto_project_journal"


def _journal_with_width(current: float = 120) -> tuple[dict, float]:
    """种子目录里第一本写了栏宽、且会把 120 mm 页面挪走的刊。"""
    for item in journals.list_journals():
        columns = profiles.derive_page_columns(journals.journal_override(item["journal_id"]))
        width = projectjournal.nearest_column_width(columns, current)
        if width is not None and width != current:
            return item, width
    raise AssertionError("种子目录里没有带栏宽的期刊")


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setattr(bridge, "_journal_remote", lambda: None)


def test_listed_and_tells_it_apart_from_the_single_figure_tools():
    t = {t["name"]: t for t in server._tools()}[NAME]
    assert len(t["description"]) <= 250
    assert "tavotto_make_journal_ready" in t["description"]
    assert t["inputSchema"]["properties"]["mode"]["enum"] == ["status", "set"]


def test_set_by_full_name_writes_and_the_undo_step_restores(layout_project):
    item, width = _journal_with_width()
    before = _layout_bytes(layout_project)
    status = _body(_call(NAME, {"mode": "status", **_args(layout_project)}))
    assert status["canvas"]["journal"] is None
    assert _layout_bytes(layout_project) == before

    res = _call(
        NAME,
        {
            "mode": "set",
            "journal_id": item["label"].upper(),
            "base_revision": status["base_revision"],
            **_args(layout_project),
        },
    )
    out = _body(res)
    assert out["journal"]["id"] == item["journal_id"], out
    assert out["page_after_mm"]["w"] == width
    assert item["label"] in res["content"][0]["text"]

    again = _body(_call(NAME, {"mode": "status", **_args(layout_project)}))
    assert again["canvas"]["journal"]["id"] == item["journal_id"]
    _body(_call(out["undo"]["tool"], out["undo"]["args"]))
    assert _layout_bytes(layout_project) == before


def test_stale_revision_points_back_to_status(layout_project):
    item, _ = _journal_with_width()
    before = _layout_bytes(layout_project)
    res = _call(
        NAME,
        {
            "mode": "set",
            "journal_id": item["journal_id"],
            "base_revision": "stale",
            **_args(layout_project),
        },
    )
    body = res["structuredContent"]
    assert res["isError"] and body["code"] == "layout_changed", body
    assert body["next"]["tool"] == NAME and body["next"]["args"]["mode"] == "status"
    assert _layout_bytes(layout_project) == before


@pytest.mark.parametrize(
    "args, code",
    [
        ({"mode": "adjust"}, "bad_arguments"),
        ({"mode": "set"}, "bad_arguments"),
        ({"mode": "set", "journal_id": "no such journal zzz"}, "journal_unknown"),
    ],
)
def test_refusals_write_nothing(layout_project, args, code):
    before = _layout_bytes(layout_project)
    res = _call(NAME, {**args, **_args(layout_project)})
    assert res["isError"] and res["structuredContent"]["code"] == code, res["structuredContent"]
    assert _layout_bytes(layout_project) == before


def test_project_outside_the_allowed_roots_is_refused(layout_project, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside")
    res = _call(NAME, {"mode": "status", "project_path": str(outside), "layout": "组图"})
    assert res["isError"] and res["structuredContent"]["code"] != "bad_arguments"


def test_gate_off_hides_the_tool(monkeypatch):
    monkeypatch.setattr(bridge, "project_journal_available", lambda: False)
    assert NAME not in {t["name"] for t in server._tools()}
    res = _call(NAME, {"mode": "status", "project_path": ".", "layout": "x"})
    assert res["structuredContent"]["code"] == "project_journal_unavailable"
