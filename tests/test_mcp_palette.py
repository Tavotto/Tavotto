"""推荐配色开放给宿主（ADR 0248 第 5 期）：`tavotto_palette`，经 MCP 真入口（`server.call_tool` / `tools/list`），真 matplotlib。

判据的主语：

* **写进会话的 override 与重渲染出来的颜色**：回包的 `applied`、`session_state` 里的 patches / manifest 颜色；
* **用户自己的修改**：别的 override 原样留着、手改过的颜色跳过；
* **失败零改动**：颜色不够 / 没有系列 / 会话不存在时 patches 不变，带稳定码与 `next`；
* **撤销**：`undo` 照抄一次回到选用前；
* **排版绑定**：画布色键表沿用槽、只记 `owned`、画布没有表时不建。
"""

# ruff: noqa: F811  — 夹具从别的测试模块导入后在用例形参里同名使用（pytest 的写法）
import json
import sys
from pathlib import Path

import pytest

pytest.importorskip("matplotlib")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "codex-plugin" / "mcp"))

from tavotto.engine import layoutannotate as la, palettes, pool as engine_pool  # noqa: E402
from tavotto_mcp import bridge, server  # noqa: E402
from test_mcp_server import _body, _call, _clean_sessions  # noqa: E402, F401

SCRIPT = """\
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

OUT = Path(__file__).resolve().parent


def main():
    fig, ax = plt.subplots(figsize=(3, 2))
    ax.plot([0, 1], [0, 1], label="Control")
    ax.plot([0, 1], [0, 2], label="Drug A")
    ax.plot([0, 1], [0, 3])
    ax.plot([0, 1], [0, 4])
    ax.set_title("Kinetics")
    ax.legend()
    fig.savefig(OUT / "FigP.pdf")


def image():
    fig, ax = plt.subplots(figsize=(3, 2))
    ax.imshow([[0, 1], [1, 0]])
    fig.savefig(OUT / "FigI.pdf")


def bars():
    fig, ax = plt.subplots(figsize=(3, 2))
    ax.bar([0, 1, 2], [1, 2, 3], label="Control")
    fig.savefig(OUT / "FigB.pdf")
"""

REGISTRY = {
    "scripts": {
        "figp.py": {"entry": "main", "cost": "light", "stems": ["FigP"]},
        "figi.py": {"entry": "image", "cost": "light", "stems": ["FigI"]},
        "figb.py": {"entry": "bars", "cost": "light", "stems": ["FigB"]},
    }
}


@pytest.fixture
def project(tmp_path, monkeypatch):
    figures = tmp_path / "figures"
    figures.mkdir()
    (figures / "figp.py").write_text(SCRIPT, encoding="utf-8")
    (figures / "figi.py").write_text(SCRIPT, encoding="utf-8")
    (figures / "figb.py").write_text(SCRIPT, encoding="utf-8")
    for name in ("FigP.pdf", "FigI.pdf", "FigB.pdf"):
        (figures / name).write_bytes(b"%PDF-1.4\n")
    (figures / "tavotto_registry.json").write_text(json.dumps(REGISTRY), encoding="utf-8")
    monkeypatch.setenv(bridge.ROOTS_ENV, str(tmp_path))
    yield figures
    engine_pool.shutdown_all()


def _open(project, stem="FigP") -> str:
    res = _call("tavotto_open_figure", {"project_path": str(project), "stem": stem})
    assert not res.get("isError"), _body(res)
    return _body(res)["session_id"]


def _palette(sid, mode, **kw) -> dict:
    return _call("tavotto_palette", {"session_id": sid, "mode": mode, **kw})


def _ok(res) -> dict:
    assert not res.get("isError"), _body(res)
    return _body(res)


def _err(res) -> dict:
    assert res.get("isError"), _body(res)
    return _body(res)


def _patches(sid) -> list:
    return _body(_call("tavotto_session_state", {"session_id": sid}))["patches"]


def _colors(sid) -> dict:
    manifest = bridge.get_session(sid).manifest
    return {
        e["gid"]: f["value"].lower()
        for e in manifest["elements"]
        for f in e["editable"]
        if f["prop"] == "color" and e["role"] == "line"
    }


def test_the_tool_is_listed_with_a_short_description():
    t = {t["name"]: t for t in server._tools()}["tavotto_palette"]
    assert len(t["description"]) <= 250
    assert t["inputSchema"]["properties"]["mode"]["enum"] == ["list", "apply"]
    assert set(t["inputSchema"]["required"]) == {"session_id", "mode"}


def test_list_reports_the_shared_catalog_and_colorable_series_without_writing(project):
    sid = _open(project)
    out = _ok(_palette(sid, "list"))
    assert out["series_count"] == 4 and out["colors_needed"] == 4
    assert [s["name"] for s in out["series"]][:2] == ["Control", "Drug A"]
    catalog = {p["id"]: p for p in palettes.catalog()["palettes"]}
    assert {p["id"] for p in out["palettes"]} == set(catalog)
    for p in out["palettes"]:
        assert p["colors"] == catalog[p["id"]]["colors"]
        assert p["enough_colors"] == (len(p["colors"]) >= 4)
        assert isinstance(p["distinct_in_all_vision"], bool)
    assert sum(1 for p in out["palettes"] if p.get("recommended")) == 1
    assert _patches(sid) == []


def test_apply_colors_the_series_keeps_other_edits_and_undoes_in_one_step(project):
    sid = _open(project)
    title = next(
        e["gid"] for e in bridge.get_session(sid).manifest["elements"] if e["role"] == "title"
    )
    keep = {"gid": title, "prop": "fontsize", "value": 13.0}
    _ok(_call("tavotto_apply_overrides", {"session_id": sid, "patches": [keep]}))
    before = _patches(sid)
    out = _ok(_palette(sid, "apply", palette_id="okabe-ito"))
    colors = palettes.palette("okabe-ito")["colors"]
    lines = sorted(g for g in _colors(sid) if g.startswith("axes_0.line"))
    assert out["status"] == "applied" and not out["skipped"] and not out["rejected"]
    assert [_colors(sid)[g] for g in lines] == [c.lower() for c in colors[:4]]
    assert keep["value"] in [p["value"] for p in _patches(sid) if p["gid"] == title]
    again = _ok(_palette(sid, "apply", palette_id="okabe-ito"))
    assert again["status"] == "unchanged" and again["applied"] == []
    undo = out["undo"]
    assert undo["tool"] == "tavotto_apply_overrides"
    _ok(_call(undo["tool"], undo["args"]))
    assert _patches(sid) == before


def test_a_hand_edited_color_survives_and_a_previous_palette_is_replaced(project):
    sid = _open(project)
    _ok(_palette(sid, "apply", palette_id="okabe-ito"))
    hand = [{**p, "value": "#123456"} if p["gid"] == "axes_0.lines_1" else p for p in _patches(sid)]
    _ok(_call("tavotto_apply_overrides", {"session_id": sid, "patches": hand}))
    out = _ok(_palette(sid, "apply", palette_id="tol.bright"))
    assert [s["gid"] for s in out["skipped"]] == ["axes_0.lines_1"]
    assert _colors(sid)["axes_0.lines_1"] == "#123456"
    assert _colors(sid)["axes_0.lines_0"] == palettes.palette("tol.bright")["colors"][0].lower()
    listed = _ok(_palette(sid, "list"))
    assert [s["gid"] for s in listed["series"] if s.get("user_edited")] == ["axes_0.lines_1"]


def test_palette_ownership_survives_a_server_restart(project):
    sid = _open(project)
    _ok(_palette(sid, "apply", palette_id="okabe-ito"))
    bridge.sessions().clear()  # server 进程换了：按落盘记录重建
    out = _ok(_palette(sid, "apply", palette_id="tol.bright"))
    assert not out["skipped"] and len(out["applied"]) == 4


def test_palette_ownership_survives_an_undo_back_to_the_first_palette(project):
    sid = _open(project)
    _ok(_palette(sid, "apply", palette_id="okabe-ito"))
    second = _ok(_palette(sid, "apply", palette_id="tol.bright"))
    _ok(_call(second["undo"]["tool"], second["undo"]["args"]))
    out = _ok(_palette(sid, "apply", palette_id="tol.muted"))
    assert not out["skipped"] and len(out["applied"]) == 4


def test_too_few_colors_changes_nothing_and_asks_which_palette(project):
    sid = _open(project)
    err = _err(_palette(sid, "apply", palette_id="tol.high-contrast"))
    assert err["code"] == "palette_too_few_colors"
    assert err["colors"] == 3 and err["colors_needed"] == 4 and err["alternatives"]
    assert err["next"]["action"] == "ask_user"
    assert _patches(sid) == []


def test_a_figure_without_series_says_so(project):
    sid = _open(project, "FigI")
    err = _err(_palette(sid, "apply", palette_id="okabe-ito"))
    assert err["code"] == "palette_no_series" and err["next"]["action"] == "ask_user"
    assert _ok(_palette(sid, "list"))["series_count"] == 0


def test_unknown_palette_and_unknown_session_carry_a_next_step(project):
    sid = _open(project)
    err = _err(_palette(sid, "apply", palette_id="nope"))
    assert err["code"] == "palette_unknown"
    assert err["next"] == {
        **err["next"],
        "tool": "tavotto_palette",
        "args": {"session_id": sid, "mode": "list"},
    }
    err = _err(_palette("s-nope", "list"))
    assert err["code"] == "unknown_session" and err["next"]
    assert _err(_palette(sid, "apply"))["code"] == "bad_arguments"


# ------------------------------- 排版绑定 ---------------------------------
def _layout(project, canvas_extra: dict) -> Path:
    canvas = {
        "id": "c_main0001",
        "name": "图版 1",
        "page": {"w": 180, "h": 90},
        "objects": [
            {
                "id": "o_panel001",
                "type": "panel",
                "x": 10.0,
                "y": 10.0,
                "w": 76.0,
                "h": 50.0,
                "fileId": "FigP.pdf",
                "fileKind": "pdf",
                "nativeW": 76,
                "nativeH": 50,
                "overrides": [],
            }
        ],
        "guides": [],
        **canvas_extra,
    }
    doc = {
        "schema": 3,
        "project": {"id": "p_test0001", "name": "t"},
        "canvases": [canvas],
        "activeCanvasId": "c_main0001",
        "createdAt": 0,
        "updatedAt": 0,
    }
    store = project / "tavottofile"
    store.mkdir(exist_ok=True)
    path = store / "组图.json"
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return path


def _canvas(path: Path) -> dict:
    # 写回会把排版迁成目录形态：经引擎读
    return la.open_layout(path.parent.parent, path.stem).doc["canvases"][0]


def test_a_bound_figure_follows_the_canvas_color_keys_and_records_what_it_wrote(project):
    identity = None
    sid = _open(project)
    for e in bridge.get_session(sid).manifest["elements"]:
        if e["gid"] == "axes_0.lines_1":
            identity = e["identity"]
    assert identity
    bridge.sessions().clear()
    table = {
        "version": 1,
        "scheme": "tol.bright",
        "keys": [{"key": "k1", "slot": 3, "identities": [identity]}],
        "owned": [],
    }
    path = _layout(project, {"colorKeys": table})
    sid = _open(project)
    out = _ok(_palette(sid, "apply", palette_id="okabe-ito"))
    colors = palettes.palette("okabe-ito")["colors"]
    assert out["canvas_scheme"] == "tol.bright" and out["layout_written"]
    assert _colors(sid)["axes_0.lines_1"] == colors[3].lower()  # 画布给 Drug A 的槽
    saved = _canvas(path)["colorKeys"]
    assert saved["scheme"] == "tol.bright" and saved["keys"] == table["keys"]
    assert {(o["gid"], o["value"]) for o in saved["owned"]} == {
        (p["gid"], p["value"]) for p in _canvas(path)["objects"][0]["overrides"]
    }
    assert all(o["panel"] == "o_panel001" for o in saved["owned"])


def test_a_canvas_without_color_keys_records_only_what_was_written(project):
    path = _layout(project, {})
    sid = _open(project)
    out = _ok(_palette(sid, "apply", palette_id="okabe-ito"))
    assert out["layout_written"]
    canvas = _canvas(path)
    assert "colorKeys" not in canvas
    assert len(canvas["objects"][0]["overrides"]) == 4
    assert [(o["panel"], o["gid"], o["prop"], o["value"]) for o in canvas["paletteOwned"]] == [
        ("o_panel001", p["gid"], p["prop"], p["value"]) for p in canvas["objects"][0]["overrides"]
    ]


@pytest.mark.parametrize("with_table", [False, True])
def test_undo_restores_the_registrations_too(project, with_table):
    table = {"version": 1, "scheme": "tol.bright", "keys": [], "owned": []}
    path = _layout(project, {"colorKeys": table} if with_table else {})
    sid = _open(project)

    def marks():
        canvas = _canvas(path)
        if not with_table:
            return canvas.get("paletteOwned")
        return canvas["colorKeys"]["owned"]

    empty = marks()
    first = _ok(_palette(sid, "apply", palette_id="okabe-ito"))
    one = marks()
    second = _ok(_palette(sid, "apply", palette_id="tol.muted"))
    assert one and marks() != one
    bridge.sessions().clear()  # 撤销登记跟着会话记录落盘
    _ok(_call(second["undo"]["tool"], second["undo"]["args"]))
    assert marks() == one
    _ok(_call(first["undo"]["tool"], first["undo"]["args"]))
    assert marks() == empty


def test_registrations_from_an_earlier_session_let_the_palette_be_replaced(project):
    _layout(project, {})
    sid = _open(project)
    _ok(_palette(sid, "apply", palette_id="okabe-ito"))
    bridge.get_session(sid).palette_owned = []  # 会话自己记不得：只剩画布上的登记
    out = _ok(_palette(sid, "apply", palette_id="tol.bright"))
    assert not out["skipped"] and len(out["applied"]) == 4


@pytest.mark.parametrize("with_table", [False, True])
def test_the_desktop_can_still_merge_a_palette_write_into_an_open_layout(project, with_table):
    table = {"version": 1, "scheme": "tol.bright", "keys": [], "owned": []}
    path = _layout(project, {"colorKeys": table} if with_table else {})
    sid = _open(project)
    _ok(_call("tavotto_apply_overrides", {"session_id": sid, "patches": []}))
    base = la.open_layout(project, path.stem).revision  # 桌面此刻打开的那一版
    _ok(_palette(sid, "apply", palette_id="okabe-ito"))
    got = la.agent_additions(project, path.stem, base)
    assert got and got["count"] == 1
    diff = got["canvases"][0]
    marks = diff["color_owned" if with_table else "palette_owned"]
    assert not marks["before"] and len(marks["after"]) == 4


def test_a_locked_series_is_rejected_and_not_claimed(project):
    _layout(project, {})
    path = project / "tavottofile" / "组图.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["canvases"][0]["objects"][0]["lockedGids"] = ["axes_0.lines_0"]
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    sid = _open(project)
    out = _ok(_palette(sid, "apply", palette_id="okabe-ito"))
    assert [r["reason"] for r in out["rejected"]] == ["locked"]
    assert "axes_0.lines_0" not in {c["gid"] for c in out["applied"]}
    assert "axes_0.lines_0" not in {p["gid"] for p in _patches(sid)}
    assert "axes_0.lines_0" not in {o["gid"] for o in bridge.get_session(sid).palette_owned}


def _canvas_apply(sid, patches, base) -> dict:
    """内嵌画布那一跳（`web/src/mcp/session.ts`）：全量账本 + 账本上一次的列表。"""
    return _call(
        "tavotto_apply_overrides",
        {"session_id": sid, "patches": patches, "base_patches": base, "origin": "canvas"},
    )


def _title_gid(sid) -> str:
    return next(
        e["gid"] for e in bridge.get_session(sid).manifest["elements"] if e["role"] == "title"
    )


def test_a_stale_canvas_edit_does_not_undo_a_palette_the_model_applied(project):
    sid = _open(project)  # 画布在这里被种下：账本是空的
    title = _title_gid(sid)
    _ok(_palette(sid, "apply", palette_id="okabe-ito"))
    colored = _colors(sid)
    bigger = [{"gid": title, "prop": "fontsize", "value": 14.0}]
    _ok(_canvas_apply(sid, bigger, []))
    assert _colors(sid) == colored and bigger[0] in _patches(sid)
    # 画布账本仍不知道配色：下一次编辑、再下一次撤销都不许把它带走
    weight = bigger + [{"gid": title, "prop": "fontweight", "value": "bold"}]
    _ok(_canvas_apply(sid, weight, bigger))
    assert _colors(sid) == colored
    _ok(_canvas_apply(sid, [], weight))  # 撤销画布自己那两步
    assert _colors(sid) == colored
    assert not [p for p in _patches(sid) if p["gid"] == title]


def test_the_canvas_still_wins_on_the_value_it_changes_itself(project):
    sid = _open(project)
    _ok(_palette(sid, "apply", palette_id="okabe-ito"))
    colored = _colors(sid)
    mine = [{"gid": "axes_0.lines_1", "prop": "color", "value": "#123456"}]
    _ok(_canvas_apply(sid, mine, []))
    assert _colors(sid) == {**colored, "axes_0.lines_1": "#123456"}


def test_a_canvas_that_is_up_to_date_keeps_full_list_semantics(project):
    sid = _open(project)
    _ok(_palette(sid, "apply", palette_id="okabe-ito"))
    seen = _patches(sid)  # 画布在配色之后打开 / 刷新
    _ok(_canvas_apply(sid, [], seen))  # 用户在画布上全部撤销
    assert _patches(sid) == []


LINE = "axes_0.lines_1"


def _recolor(value: str) -> list:
    return [{"gid": LINE, "prop": "color", "value": value}]


@pytest.mark.parametrize("only", [None, [LINE]], ids=["all_series", "one_series"])
def test_undoing_a_canvas_recolor_brings_the_palette_color_back(project, only):
    """画布账本不知道模型配过色：手改一条再撤销，回到的是配色的颜色，不是脚本原色（Codex #3275）。
    `one_series` = 手改之后会话与画布账本完全相同的那种。"""
    sid = _open(project)
    _ok(_palette(sid, "apply", palette_id="okabe-ito"))
    if only:  # 会话里只留这一条系列的配色
        kept = [p for p in _patches(sid) if p["gid"] in only]
        _ok(_call("tavotto_apply_overrides", {"session_id": sid, "patches": kept}))
    colored = _colors(sid)
    red, blue = _recolor("#ff0000"), _recolor("#0000ff")
    _ok(_canvas_apply(sid, red, []))
    _ok(_canvas_apply(sid, blue, red))
    _ok(_canvas_apply(sid, red, blue))  # 撤销一步：回到红
    assert _colors(sid) == {**colored, LINE: "#ff0000"}
    _ok(_canvas_apply(sid, [], red))  # 再撤销：回到配色
    assert _colors(sid) == colored
    _ok(_canvas_apply(sid, red, []))  # 重做
    bridge.sessions().clear()  # 插件进程重启：记录带着走
    _ok(_canvas_apply(sid, [], red))
    assert _colors(sid) == colored


def test_undoing_to_the_canvas_old_value_brings_the_model_value_back(project):
    sid = _open(project)
    old = _recolor("#111111")
    _ok(_canvas_apply(sid, old, []))  # 画布账本里是 #111111
    _ok(_call("tavotto_apply_overrides", {"session_id": sid, "patches": _recolor("#222222")}))
    colored = _colors(sid)
    mine = _recolor("#ff0000")
    _ok(_canvas_apply(sid, mine, old))
    _ok(_canvas_apply(sid, old, mine))
    assert _colors(sid) == colored


def test_a_model_full_list_apply_forgets_what_the_canvas_displaced(project):
    sid = _open(project)
    _ok(_palette(sid, "apply", palette_id="okabe-ito"))
    mine = _recolor("#ff0000")
    _ok(_canvas_apply(sid, mine, []))
    _ok(_call("tavotto_apply_overrides", {"session_id": sid, "patches": mine}))
    _ok(_canvas_apply(sid, [], mine))
    assert _patches(sid) == []


def test_undoing_a_canvas_group_color_restores_the_colors_it_cleared(project):
    """画布改整组色时逐柱的颜色会被清掉；撤销要一起放回。"""
    sid = _open(project, "FigB")
    elements = bridge.get_session(sid).manifest["elements"]
    group, prop, narrow = next(
        (e["gid"], bprop, targets)
        for e in elements
        for bprop, targets in (e.get("alias_covers") or {}).items()
        if "color" in bprop
    )
    per_bar = [
        {"gid": gid, "prop": nprop, "value": "#22aa22"}
        for nprop, gids in narrow.items()
        for gid in gids
    ]
    assert per_bar
    _ok(_call("tavotto_apply_overrides", {"session_id": sid, "patches": per_bar}))
    before = _patches(sid)
    mine = [{"gid": group, "prop": prop, "value": "#ff0000"}]
    _ok(_canvas_apply(sid, mine, []))
    assert _patches(sid) == mine
    _ok(_canvas_apply(sid, [], mine))
    assert sorted(_patches(sid), key=str) == sorted(before, key=str)


def test_a_stale_canvas_edit_cannot_undo_a_normalize(project):
    """规范化另有修改合同挡着（ADR 0051）：叠加之后违约的只剩画布自己加的那一条，照旧整次拒绝。"""
    sid = _open(project)
    _ok(_call("tavotto_normalize_figure", {"session_id": sid, "width_mm": 89, "min_font_pt": 7}))
    done = _patches(sid)
    mine = {"gid": _title_gid(sid), "prop": "fontweight", "value": "bold"}
    err = _err(_canvas_apply(sid, [mine], []))
    assert err["code"] == "requires_authorization"
    assert [v["prop"] for v in err["violations"]] == ["fontweight"]
    assert _patches(sid) == done


def test_a_stale_canvas_edit_does_not_undo_a_journal_fix(project):
    sid = _open(project)
    args = {"session_id": sid, "journal_id": "nature", "column": "single-column"}
    assert _ok(_call("tavotto_fix_to_journal", args))["exit"] == "done"
    done = _patches(sid)
    assert done
    mine = {"gid": _title_gid(sid), "prop": "fontweight", "value": "bold"}
    _ok(_canvas_apply(sid, [mine], []))
    assert _patches(sid) == done + [mine]
