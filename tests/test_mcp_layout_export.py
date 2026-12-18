"""整页排版导出与整页预检（ADR 0248 第 1 期：`tavotto_layout_export` / `tavotto_layout_preflight`）走真 stdio + 真 worker。

项目与 MCP 客户端复用 `test_mcp_roundtrip.py` 的那套（同一个真脚本、同一个真 server 子进程）。排版手写：一张子图
（`FigM.pdf`，带一条把坐标轴挪进图幅的 override，让它不带阻断项）+ 几个画布对象。合成是桌面画布导出同一个
`rendercore.job.produce`；这里盯**入口的契约**：先预检、拒绝不忠实的排版、越界、画布选择、PDF 选项、产物真值。"""

from __future__ import annotations

import json
import struct
from pathlib import Path

import pytest

from test_mcp_layout_annotate import _layout
from test_mcp_roundtrip import _worker_python, client, project  # noqa: F401 — 夹具

pytestmark = pytest.mark.skipif(_worker_python() is None, reason="没有可用的 worker Python")

#: 让 FigM 的 y 轴标签回到图幅内（不挪的话它超出图幅 0.74 mm，是预检阻断项）
FIT = [{"gid": "axes_0", "prop": "position", "value": [0.18, 0.2, 0.7, 0.68]}]

PAGE_W, PAGE_H = 180, 90


def _text(oid, text, x, y, w=40.0, h=8.0, **extra):
    return {
        "id": oid,
        "type": "text",
        "x": x,
        "y": y,
        "w": w,
        "h": h,
        "text": text,
        "sizePt": 8,
        "bold": False,
        "color": "#000000",
        "align": "left",
        **extra,
    }


def _write(proj: Path, *, objects=(), panel_extra=None, fit=True) -> Path:
    path = _layout(
        proj, {"name": "Panel A", "overrides": FIT if fit else [], **(panel_extra or {})}
    )
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["canvases"][0]["objects"] += list(objects)
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    return path


def _target(proj: Path) -> dict:
    return {"project_path": str(proj), "layout": "组图"}


def _failure(cli, name, args) -> dict:
    res = cli.call("tools/call", {"name": name, "arguments": args})["result"]
    assert res["isError"], res
    return res["structuredContent"]


def _ids(pre: dict) -> set[str]:
    return {
        i["id"] for k in ("errors", "warnings", "not_verifiable", "suggestions") for i in pre[k]
    }


def _files(done: dict) -> dict[str, Path]:
    return {f["format"]: Path(f["path"]) for f in done["files"] if f["status"] == "done"}


# ------------------------------------------------------------------ 预检


def test_preflight_has_canvas_level_findings(client, project):  # noqa: F811
    """画布级检查进整页预检：画布线宽（需要规范带下限）与「画布文字压住图内文字」，且问题带着画布对象 id。"""
    _write(
        project,
        objects=[
            _text("o_cover001", "cover", 20.0, 10.0, w=50.0, h=20.0),  # 压在子图的标题上
            {
                "id": "o_thin0001",
                "type": "arrow",
                "x": 100.0,
                "y": 20.0,
                "w": 30.0,
                "h": 10.0,
                "start": [0, 0.5],
                "end": [1, 0.5],
                "strokePt": 0.1,
                "color": "#000000",
                "head": "triangle",
            },
        ],
    )
    pre = client.tool(
        "tavotto_layout_preflight", {**_target(project), "journal": {"min_line_width_pt": 0.5}}
    )
    assert {"canvas-text-over-figure-text", "line-width-below-min"} <= _ids(pre)
    thin = next(i for i in pre["warnings"] if i["id"] == "line-width-below-min")
    assert thin["object_ids"] == ["o_thin0001"]
    # 回包与单图预检同形，并说清每张子图是怎么来的
    assert set(pre["counts"]) == {"error", "warn", "not_verifiable", "suggestion"}
    assert pre["panels"] == [
        {"id": "o_panel001", "name": "Panel A", "source": "measured", "verified": True}
    ]


def test_preflight_reports_the_in_figure_problem_of_each_panel(client, project):  # noqa: F811
    """每张子图的图内预检也在里面：不挪坐标轴时 y 轴标签超出图幅（单图预检同一条阻断项）。"""
    _write(project, fit=False)
    pre = client.tool("tavotto_layout_preflight", _target(project))
    assert pre["blocking"] is True and pre["needs_confirm"] is True
    err = next(i for i in pre["errors"] if i["id"] == "element-outside-figure")
    assert err["object_ids"] == ["o_panel001"] and err["gids"] == ["axes_0.ylabel"]


def test_unmeasurable_panels_are_not_verifiable_never_passed(client, project):  # noqa: F811
    """量不到 manifest 的子图（这里是对不上输入的冻结快照）落 not_verifiable，不算通过。"""
    _write(project, panel_extra={"figureSnapshot": {"sha256": "0" * 64}})
    pre = client.tool("tavotto_layout_preflight", _target(project))
    assert "panel-text-not-verifiable" in {i["id"] for i in pre["not_verifiable"]}
    assert pre["needs_confirm"] is True
    assert pre["panels"][0]["source"] == "refused"
    assert (
        pre["panels"][0]["why"] == "composed_from_snapshot"
        and pre["panels"][0]["verified"] is False
    )


def test_preflight_is_read_only(client, project):  # noqa: F811
    path = _write(project)
    before = path.read_bytes()
    client.tool("tavotto_layout_preflight", _target(project))
    assert path.read_bytes() == before
    assert not (project / "tavottofile" / "export").exists()


# ------------------------------------------------------------------ 导出


def test_export_pdf_and_png_are_real_files(client, project, tmp_path):  # noqa: F811
    """正常导出：PDF 页数 / 页面尺寸 / 真矢量文字 / 书签，PNG 像素与 dpi 标记，都是从文件里读回来的事实。"""
    import pymupdf

    _write(project, objects=[_text("o_cap00001", "Figure 1", 12.0, 72.0)])
    out_dir = tmp_path / "exp"
    done = client.tool(
        "tavotto_layout_export",
        {**_target(project), "formats": ["pdf", "png"], "dpi": 300, "out_dir": str(out_dir)},
    )
    assert done["status"] == "done" and done["forced"] is False
    files = _files(done)
    assert set(files) == {"pdf", "png"}
    with pymupdf.open(files["pdf"]) as doc:
        assert doc.page_count == 1
        page = doc[0]
        assert abs(page.rect.width / 72 * 25.4 - PAGE_W) < 0.1
        assert abs(page.rect.height / 72 * 25.4 - PAGE_H) < 0.1
        text = page.get_text()
        assert (
            "Time (min)" in text and "Figure 1" in text
        )  # 子图里的字与画布上的字都在，且是文字不是位图
        assert not page.get_images()
        toc = doc.get_toc()
        assert len(toc) == 1 and "Panel A" in toc[0][1]  # 默认带书签（桌面同名选项缺省全开）
    raw = files["png"].read_bytes()
    w, h = struct.unpack(">II", raw[16:24])
    assert (w, h) == (round(PAGE_W / 25.4 * 300), round(PAGE_H / 25.4 * 300))
    i = raw.find(b"pHYs")
    px_per_m, _, unit = struct.unpack(">IIB", raw[i + 4 : i + 13])
    assert unit == 1 and round(px_per_m * 0.0254) == 300
    # 产物核验与 tavotto_export 同一份：每个文件带 manifest，完整性已核验
    for f in done["files"]:
        assert f["manifest"]["checks"]["integrity"] == "verified"
    proof = json.loads(Path(done["proof_path"]).read_text(encoding="utf-8"))
    assert proof["layout"] == "组图" and proof["forced"] is False
    assert proof["files"] == [str(files["pdf"]), str(files["png"])]


def test_export_applies_the_panels_overrides(client, project, tmp_path):  # noqa: F811
    """排版里子图自带的 override 在成品里生效：同一张图，挪不挪坐标轴，PDF 里坐标轴标签的位置不一样。"""
    import pymupdf

    def y_label_x(fit):
        _write(project, fit=fit)
        done = client.tool(
            "tavotto_layout_export",
            {
                **_target(project),
                "formats": ["pdf"],
                "out_dir": str(tmp_path / f"o{int(fit)}"),
                "explicit_confirm": True,
            },
        )
        with pymupdf.open(_files(done)["pdf"]) as doc:
            return min(b[0] for b in doc[0].get_text("blocks") if "Conversion" in b[4])

    assert y_label_x(True) > y_label_x(False) + 1.0


def test_export_with_errors_writes_nothing_until_confirmed(client, project, tmp_path):  # noqa: F811
    _write(project, fit=False)
    out_dir = tmp_path / "exp"
    err = _failure(
        client,
        "tavotto_layout_export",
        {**_target(project), "formats": ["pdf"], "out_dir": str(out_dir)},
    )
    assert err["code"] == "preflight_blocked"
    assert err["preflight"]["errors"][0]["id"] == "element-outside-figure"
    assert not out_dir.exists() or not any(out_dir.iterdir())
    done = client.tool(
        "tavotto_layout_export",
        {**_target(project), "formats": ["pdf"], "out_dir": str(out_dir), "explicit_confirm": True},
    )
    assert done["forced"] is True and done["acknowledged"] == ["element-outside-figure"]
    proof = json.loads(Path(done["proof_path"]).read_text(encoding="utf-8"))
    assert proof["forced"] is True and proof["acknowledged"] == ["element-outside-figure"]


def test_not_verifiable_alone_also_needs_confirmation(client, project, tmp_path):  # noqa: F811
    """没有 error、只有「无法核验」也要用户点头（与导出对话框、tavotto_export 同一条判据）：这里是没有脚本的磁盘 PDF 子图。"""
    (project / "Other.pdf").write_bytes((project / "FigM.pdf").read_bytes())
    other = {
        "id": "o_panel002",
        "type": "panel",
        "x": 100.0,
        "y": 10.0,
        "w": 60.0,
        "h": 40.0,
        "fileId": "Other.pdf",
        "fileKind": "pdf",
        "nativeW": 80,
        "nativeH": 60,
        "overrides": [],
    }
    _write(project, objects=[other])
    pre = client.tool("tavotto_layout_preflight", _target(project))
    assert pre["counts"]["error"] == 0 and pre["counts"]["not_verifiable"] >= 1
    assert pre["needs_confirm"] is True
    assert {p["id"]: p["source"] for p in pre["panels"]} == {
        "o_panel001": "measured",
        "o_panel002": "static",
    }
    out_dir = tmp_path / "exp"
    err = _failure(
        client,
        "tavotto_layout_export",
        {**_target(project), "formats": ["pdf"], "out_dir": str(out_dir)},
    )
    assert err["code"] == "preflight_blocked" and err["preflight"]["errors"] == []
    done = client.tool(
        "tavotto_layout_export",
        {**_target(project), "formats": ["pdf"], "out_dir": str(out_dir), "explicit_confirm": True},
    )
    assert (
        done["forced"] is False and done["acknowledged"]
    )  # 没有 error = 不算强制导出，但确认项照记


def test_unfaithful_layouts_are_refused_even_when_confirmed(client, project, tmp_path):  # noqa: F811
    """剪切蒙版这类桌面才画得对的排版：整页拒绝，explicit_confirm 也绕不过（画不出来不是用户接受的风险）。"""
    mask = {
        "id": "o_mask0001",
        "type": "shape",
        "shape": "rect",
        "x": 10.0,
        "y": 10.0,
        "w": 20.0,
        "h": 20.0,
        "fill": "#ffffff",
        "color": "#000000",
        "strokePt": 0.5,
        "hidden": True,
        "clipMask": True,
    }
    _write(project, objects=[mask])
    out_dir = tmp_path / "exp"
    err = _failure(
        client,
        "tavotto_layout_export",
        {**_target(project), "formats": ["pdf"], "out_dir": str(out_dir), "explicit_confirm": True},
    )
    assert err["code"] == "layout_export_unfaithful"
    assert err["refusals"] == [
        {"code": "unfaithful", "object": "o_mask0001", "type": "shape", "reason": "clip_mask"}
    ]
    # 不只给错误码：点名对象，并问用户下一步（不静默裁掉它再导）
    assert err["next"]["action"] == "ask_user" and "o_mask0001" in err["next"]["question"]
    assert "在 Tavotto 里打开这份排版导出" in err["next"]["options"]
    question = err["next"]["question"]
    assert "剪切蒙版" in question and "o_mask0001" in question
    assert (
        "shape" not in question and "clip_mask" not in question
    )  # 内部码不念给用户，在 refusals 里
    assert not out_dir.exists() or not any(out_dir.iterdir())


def test_a_panel_that_cannot_be_sourced_is_named_and_refused(client, project, tmp_path):  # noqa: F811
    _write(project, panel_extra={"figureSnapshot": {"sha256": "0" * 64}})
    err = _failure(
        client,
        "tavotto_layout_export",
        {
            **_target(project),
            "formats": ["pdf"],
            "out_dir": str(tmp_path / "e"),
            "explicit_confirm": True,
        },
    )
    assert err["code"] == "layout_export_unfaithful"
    assert err["refusals"] == [
        {
            "code": "panel",
            "object": "o_panel001",
            "type": "panel",
            "panel": "o_panel001",
            "name": "Panel A",
            "reason": "composed_from_snapshot",
        }
    ]
    assert err["next"]["action"] == "ask_user"


def test_paths_outside_the_authorized_roots_are_refused(client, project, tmp_path_factory):  # noqa: F811
    _write(project)
    outside = tmp_path_factory.mktemp("outside")
    err = _failure(
        client,
        "tavotto_layout_export",
        {**_target(project), "formats": ["pdf"], "out_dir": str(outside)},
    )
    assert err["code"] == "path_out_of_scope" and not any(outside.iterdir())
    err = _failure(
        client,
        "tavotto_layout_export",
        {"project_path": str(outside), "layout": "组图", "formats": ["pdf"]},
    )
    assert err["code"] == "path_out_of_scope"
    err = _failure(
        client, "tavotto_layout_preflight", {"project_path": str(outside), "layout": "组图"}
    )
    assert err["code"] == "path_out_of_scope"


def test_canvas_id_selects_which_page_is_exported(client, project, tmp_path):  # noqa: F811
    import pymupdf

    path = _write(project)
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["canvases"].append(
        {
            "id": "c_second01",
            "name": "图版 2",
            "page": {"w": 100, "h": 50},
            "objects": [_text("o_only0001", "Only on page two", 5.0, 5.0, w=60.0, h=10.0)],
            "guides": [],
        }
    )
    path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")

    def export(extra):
        done = client.tool(
            "tavotto_layout_export",
            {
                **_target(project),
                **extra,
                "formats": ["pdf"],
                "out_dir": str(tmp_path / f"c{len(extra)}"),
                "explicit_confirm": True,
            },
        )
        assert done["canvas_id"] == (extra.get("canvas_id") or "c_main0001")
        with pymupdf.open(_files(done)["pdf"]) as pdf:
            p = pdf[0]
            return round(p.rect.width / 72 * 25.4), round(p.rect.height / 72 * 25.4), p.get_text()

    w, h, text = export({"canvas_id": "c_second01"})
    assert (w, h) == (100, 50) and "Only on page two" in text and "Time (min)" not in text
    w, h, text = export({})
    assert (w, h) == (PAGE_W, PAGE_H) and "Only on page two" not in text


def test_pdf_options_match_the_desktop_dialog(client, project, tmp_path):  # noqa: F811
    import pymupdf

    _write(project)

    def export(opts, sub):
        done = client.tool(
            "tavotto_layout_export",
            {
                **_target(project),
                "formats": ["pdf"],
                "pdf_options": opts,
                "out_dir": str(tmp_path / sub),
            },
        )
        return done, _files(done)["pdf"]

    done, path = export({"pdf_panel_bookmarks": False}, "off")
    assert done["pdf_options"]["pdf_panel_bookmarks"] is False
    with pymupdf.open(path) as doc:
        assert doc.get_toc() == []
    err = _failure(
        client,
        "tavotto_layout_export",
        {**_target(project), "formats": ["pdf"], "pdf_options": {"pdf_bookmarks": True}},
    )
    assert err["code"] == "bad_arguments"


def test_unsupported_format_and_dpi_are_rejected_before_any_work(client, project):  # noqa: F811
    _write(project)
    assert (
        _failure(client, "tavotto_layout_export", {**_target(project), "formats": ["gif"]})["code"]
        == "bad_format"
    )
    assert (
        _failure(
            client, "tavotto_layout_export", {**_target(project), "formats": ["png"], "dpi": 0}
        )["code"]
        == "bad_dpi"
    )


def test_eps_is_reported_like_the_desktop_not_faked(client, project, tmp_path):  # noqa: F811
    """画布范围没有 EPS（桌面同样）：回包里这一项如实失败，PDF 照常交付，不拿栅格化再裹一层冒充矢量。"""
    _write(project)
    done = client.tool(
        "tavotto_layout_export",
        {**_target(project), "formats": ["pdf", "eps"], "out_dir": str(tmp_path / "e")},
    )
    by_fmt = {f["format"]: f for f in done["files"]}
    assert by_fmt["pdf"]["status"] == "done"
    assert (
        by_fmt["eps"]["status"] != "done" and by_fmt["eps"]["error"]["code"] == "eps_not_for_canvas"
    )
    assert done["ok"] is False and done["status"] == "partial"
    # 不只报错码：问用户是只要已出成的格式，还是去桌面导出
    assert done["next"]["action"] == "ask_user" and "eps" in done["next"]["question"]
    opts = done["next"]["options"]
    assert any("改选 PDF" in o for o in opts) and any("tavotto_export" in o for o in opts)
    assert any("pdf" in o for o in opts) and "在 Tavotto 里打开这份排版导出" in opts


def test_preflight_names_objects_it_cannot_export_instead_of_skipping_them(client, project):  # noqa: F811
    """桌面才画得对的对象（路径文字 / 剪切蒙版…）不悄悄跳过：逐个点名进 not_verifiable，整页需要确认。"""
    _write(
        project,
        objects=[
            {"id": "o_ptext001", "type": "pathText", "x": 10.0, "y": 70.0, "w": 40.0, "h": 8.0},
            _text("o_vert0001", "竖", 100.0, 10.0, w=8.0, h=30.0, writingMode="vertical"),
        ],
    )
    pre = client.tool("tavotto_layout_preflight", _target(project))
    named = {
        i["object_ids"][0]: i["detail"]["reason"]
        for i in pre["not_verifiable"]
        if i["id"] == "layout-object-not-exportable"
    }
    assert named == {"o_ptext001": "path_text", "o_vert0001": "text_writing_mode"}
    assert pre["needs_confirm"] is True
    assert "o_ptext001" in client.last_text


def test_error_code_maps_to_next_even_without_an_explicit_one():
    """`layout_export_unfaithful` 在 nextstep 里登记过（不只是桥上显式带）：只凭回包里的 refusals 就能得到点名对象类型的 ask_user。"""
    from tavotto_mcp import nextstep

    payload = {
        "refusals": [
            {"code": "unfaithful", "object": "o_pt1", "type": "pathText", "reason": "path_text"}
        ]
    }
    step = nextstep.next_for("layout_export_unfaithful", "tavotto_layout_export", {}, payload)
    assert step["action"] == "ask_user"
    assert (
        "路径文字" in step["question"]
        and "o_pt1" in step["question"]
        and "pathText" not in step["question"]  # 类型码在 refusals 里，不念给用户
    )
    assert "在 Tavotto 里打开这份排版导出" in step["options"]
    assert nextstep.next_for("layout_export_unavailable", "tavotto_layout_export", {}, {}) is None


def _raster_panel(proj, kind=None):
    """一张 400 dpi 的磁盘位图面板（50 mm 宽、787 px）；`kind` 是用户确认的图类。"""
    import pymupdf

    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 8, 8), False)
    pix.set_rect(pix.irect, (255, 255, 255))
    (proj / "Scan.png").write_bytes(pix.tobytes("png"))
    return {
        "id": "o_raster01",
        "type": "panel",
        "x": 100.0,
        "y": 10.0,
        "w": 50.0,
        "h": 40.0,
        "fileId": "Scan.png",
        "fileKind": "raster",
        "nativeW": 50,
        "nativeH": 40,
        "overrides": [],
        "pxW": 787,
        **({"rasterKind": kind} if kind else {}),
    }


def test_confirmed_line_art_panel_is_judged_by_the_line_art_floor(client, project):  # noqa: F811
    """400 dpi 的位图面板：没确认图类按通用下限（300）放过；用户确认是线条图，就按线条图下限（这里 600）报分辨率问题。"""
    journal = {"journal": {"min_raster_dpi": 300, "min_raster_dpi_line_art": 600}}

    def dpi_issues(kind):
        _write(project, objects=[_raster_panel(project, kind)])
        pre = client.tool("tavotto_layout_preflight", {**_target(project), **journal})
        return [i for k in ("errors", "warnings") for i in pre[k] if i["id"] == "raster-dpi"]

    assert dpi_issues(None) == []
    issues = dpi_issues("line_art")
    assert len(issues) == 1 and issues[0]["object_ids"] == ["o_raster01"]
    assert issues[0]["detail"]["min_dpi"] == 600 and round(issues[0]["detail"]["dpi"]) == 400
    assert issues[0]["detail"]["rule_path"] == "min_raster_dpi_line_art"


def test_layout_preflight_resolves_a_journal_name_like_the_other_tools(client, project):  # noqa: F811
    """`journal_id` 与单图工具同一条宽松解析（全名 / 缩写，回包 `journal_resolved`）；期刊库总开关关着时这个参数不出现。"""
    _write(project)
    tools = {t["name"]: t for t in client.call("tools/list")["result"]["tools"]}
    for name in ("tavotto_layout_preflight", "tavotto_layout_export"):
        assert "journal_id" in tools[name]["inputSchema"]["properties"], name
    res = client.call(
        "tools/call",
        {
            "name": "tavotto_layout_preflight",
            "arguments": {**_target(project), "journal_id": "Nat Commun"},
        },
    )["result"]
    assert not res.get("isError"), res
    body = res["structuredContent"]
    assert (
        body["journal_resolved"]["id"]
        and body["journal_ref"]["id"] == body["journal_resolved"]["id"]
    )
