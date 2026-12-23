"""项目目标期刊开放给宿主（ADR 0248 第 6 期）：`tavotto_project_journal`，经 MCP 真入口（`server.call_tool` / `tools/list`）。

不起 worker、不联网：排版是手写的目录形态文件，期刊用内置种子目录。
"""

# ruff: noqa: F811  — 夹具从别的测试模块导入后在用例形参里同名使用（pytest 的写法）
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "codex-plugin" / "mcp"))

from tavotto.engine import (
    journals,
    layoutannotate as la,
    layoutdir,
    profiles,
    profilestore,
    projectjournal,
)  # noqa: E402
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
    assert "tavotto_fix_to_journal" in t["description"]
    assert t["inputSchema"]["properties"]["mode"]["enum"] == [
        "status",
        "set",
        "adjust_plan",
        "adjust_apply",
    ]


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
        ({"mode": "adjust_apply"}, "bad_arguments"),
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


# ------------------------------------------------------------------ 按期刊调整样式


@pytest.fixture
def adjustable(tmp_path, monkeypatch):
    """按期刊选好、图里字号低于下限的排版；渲染换成向量里的 manifest（不起 worker）。"""
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    vectors = json.loads(
        (Path(__file__).parent / "golden" / "journal_adjust_vectors.json").read_text(
            encoding="utf-8"
        )
    )
    case = next(c for c in vectors["cases"] if c["name"] == "样式已脱离：按没跟随处理")
    canvas = {**case["canvas"], "id": "c_main0001", "name": "图版 1", "guides": []}
    canvas.pop("style")
    doc = {"schema": 3, "project": {"id": "p_test0001", "name": "t"}, "canvases": [canvas]}
    root = tmp_path / "p"
    (root / "tavottofile").mkdir(parents=True)
    layoutdir.write(root / "tavottofile", "fig", json.dumps(doc, ensure_ascii=False).encode())
    monkeypatch.setattr(bridge, "_layout_project", lambda _path: (str(root), None))
    monkeypatch.setattr(
        bridge,
        "_journal_manifest_for",
        lambda *_a: lambda panel: (case["manifests"][panel["id"]], None),
    )
    return {"project_path": str(root), "layout": "fig"}


def _fig_bytes(target: dict) -> bytes:
    return la._current_file(la.layout_target(target["project_path"], "fig")).read_bytes()


def _styles():
    return [r for r in profilestore.list_profiles("style") if not r["built_in"]]


def test_adjust_asks_first_then_writes_and_undo_removes_the_style(adjustable):
    before = _fig_bytes(adjustable)
    res = _call(NAME, {"mode": "adjust_plan", **adjustable})
    plan = _body(res)
    assert plan["status"] == "needs_confirmation", plan
    assert plan["next"]["action"] == "ask_user" and plan["style_name"] in plan["next"]["question"]
    assert "6 → 7" in res["content"][0]["text"]
    assert _fig_bytes(adjustable) == before and not _styles()

    done = _body(_call(NAME, plan["confirm_with"]))
    assert done["written"] and [r["display_name"] for r in _styles()] == ["Fixture J"]

    res = _call(done["undo"]["tool"], done["undo"]["args"])
    assert _body(res)["style"]["removed"] is True
    assert "Fixture J" in res["content"][0]["text"]
    assert _fig_bytes(adjustable) == before and not _styles()


def test_adjust_apply_with_a_stale_preview_points_back_to_the_plan(adjustable):
    plan = _body(_call(NAME, {"mode": "adjust_plan", **adjustable}))
    res = _call(NAME, {**plan["confirm_with"], "echo_digest": "0" * 16})
    body = res["structuredContent"]
    assert res["isError"] and body["code"] == "echo_mismatch"
    assert body["next"]["args"]["mode"] == "adjust_plan"
    assert not _styles()


def test_adjust_without_a_target_journal_asks_for_one(layout_project):
    res = _call(NAME, {"mode": "adjust_plan", **_args(layout_project)})
    body = res["structuredContent"]
    assert res["isError"] and body["code"] == "journal_not_set"
    assert body["next"]["action"] == "ask_user"
