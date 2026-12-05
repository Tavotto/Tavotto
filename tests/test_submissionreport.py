"""投稿核对「保存到文件夹」（ADR 0216 §八.5）：画布导出进用户选的投稿文件夹 + 核对报告 PDF。

判据都落在**产物**上：文件真的出现在选的文件夹里（项目导出目录里没有）、报告是多页 PDF、文字层里有前端给的字、
原文截图作图片放进去了；没授权 / 文件夹不对 / 撞名时什么都不写。截图用测试里现造的 PNG，不用期刊库的私有截图。
"""

from __future__ import annotations

import base64
import os
import struct
import time
import zlib
from pathlib import Path

import pypdfium2
import pytest

from tavotto import app as m
from tavotto.engine import exportjob, submissioncheck, submissionreport


def _png(w: int, h: int, rgb=(40, 90, 200)) -> bytes:
    """纯标准库造一张实心 PNG（测试不依赖 Pillow）。"""

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    row = b"\x00" + bytes(rgb) * w
    raw = row * h
    return (
        submissionreport.PNG_SIG
        + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def _report(items: int = 3, *, snapshot: bool = True) -> dict:
    snap = base64.b64encode(_png(400, 120)).decode()
    return {
        "kicker": "投稿核对报告",
        "title": "Nature",
        "meta": "2026-11-30 · 2 张图",
        "files": {
            "head": ["文件", "尺寸", "核验"],
            "rows": [
                ["Figure 1.pdf", "89 × 60 mm", "尺寸已核验"],
                ["Figure 2.pdf", "—", "没导出：脚本运行出错"],
            ],
        },
        "items": [
            {
                "name": f"要求{i + 1}",
                "want": "单栏 89 mm",
                "result": "符合",
                "quote": "Figures should be 89 mm wide (single column).",
                "source": "nature.com · 2026-10-31",
                "snapshot": snap if snapshot and i == 0 else None,
            }
            for i in range(items)
        ],
        "footer": "这份报告只说明量了什么、改了什么；以期刊最新的作者指南为准。",
    }


def _text_of(pdf: Path) -> str:
    doc = pypdfium2.PdfDocument(str(pdf))
    try:
        return "\n".join(doc[i].get_textpage().get_text_range() for i in range(len(doc)))
    finally:
        doc.close()


def _pages(pdf: Path) -> int:
    doc = pypdfium2.PdfDocument(str(pdf))
    try:
        return len(doc)
    finally:
        doc.close()


# ---------------------------------------------------------------------------
# 排版（纯函数）
# ---------------------------------------------------------------------------
def test_long_reports_flow_onto_more_pages_with_folios():
    rep = submissionreport.normalize(_report(items=30, snapshot=False))
    pages = submissionreport.layout(rep, {})
    assert len(pages) > 1
    # 每一页都有页码，内容都不越过页脚带
    for k, objs in enumerate(pages):
        folio = [o for o in objs if o["id"] == f"folio{k}"]
        assert folio and folio[0]["text"] == f"{k + 1} / {len(pages)}"
        assert all(
            o["y_mm"] < submissionreport.FOLIO_Y for o in objs if not o["id"].startswith("folio")
        )
    # 每条要求只出现一次：不可分的块没有被拆到两页
    names = [
        o["text"]
        for objs in pages
        for o in objs
        if o.get("type") == "text" and o["text"].startswith("要求")
    ]
    assert len(names) == 30


def test_a_one_page_report_has_no_folio():
    rep = submissionreport.normalize(_report(items=1, snapshot=False))
    (page,) = submissionreport.layout(rep, {})
    assert not any(str(o["id"]).startswith("folio") for o in page)


def test_legacy_markup_in_quotes_stays_literal():
    rep = submissionreport.normalize({**_report(items=1, snapshot=False), "title": "H_{2}O x^{2}"})
    assert rep["title"] == "H_ {2}O x^ {2}"


@pytest.mark.parametrize(
    "bad",
    [
        None,
        {"title": ""},
        {"title": "x", "files": {"head": ["a", "b"], "rows": []}},
        {"title": "x", "files": {"head": ["a", "b", "c"], "rows": [["1", "2"]]}},
        {"title": "x", "items": [{"name": ""}]},
        {"title": "x", "items": [{"name": "a", "want": 3}]},
        {"title": "x" * (submissionreport.MAX_TEXT + 1)},
    ],
)
def test_malformed_reports_are_refused(bad):
    with pytest.raises(submissionreport.ReportError) as exc:
        submissionreport.normalize(bad)
    assert exc.value.code == "invalid_report"


@pytest.mark.parametrize("snap", ["not base64!", base64.b64encode(b"GIF89a....").decode(), 7])
def test_snapshots_must_be_png(snap):
    rep = _report(items=1)
    rep["items"][0]["snapshot"] = snap
    with pytest.raises(submissionreport.ReportError) as exc:
        submissionreport.normalize(rep)
    assert exc.value.code == "invalid_snapshot"


def test_render_writes_a_pdf_with_the_given_text_and_the_snapshot_image(tmp_path):
    out = tmp_path / "r.pdf"
    pages = submissionreport.render(submissionreport.normalize(_report(items=3)), out)
    assert pages == _pages(out) == 1
    text = _text_of(out)
    for needle in (
        "投稿核对报告",
        "Nature",
        "Figure 1.pdf",
        "没导出：脚本运行出错",
        "要求3",
        "nature.com",
    ):
        assert needle in text
    doc = pypdfium2.PdfDocument(str(out))
    try:
        images = [o for o in doc[0].get_objects() if o.type == pypdfium2.raw.FPDF_PAGEOBJ_IMAGE]
    finally:
        doc.close()
    assert len(images) == 1  # 截图作位图放进去了；有截图的那条不再排原话


# ---------------------------------------------------------------------------
# 投稿文件夹
# ---------------------------------------------------------------------------
def test_target_folder_creates_missing_folders(tmp_path):
    target = tmp_path / "a" / "Nature 投稿"
    assert submissionreport.target_folder(str(target)) == target.resolve()
    assert target.is_dir()


@pytest.mark.parametrize("raw", [None, "", "relative/dir", "a\x00b", 3])
def test_target_folder_refuses_non_absolute_paths(raw):
    with pytest.raises(submissionreport.ReportError) as exc:
        submissionreport.target_folder(raw)
    assert exc.value.code == "invalid_folder"


def test_target_folder_refuses_a_file(tmp_path):
    f = tmp_path / "x.txt"
    f.write_text("x")
    with pytest.raises(submissionreport.ReportError) as exc:
        submissionreport.target_folder(str(f))
    assert exc.value.code == "folder_unwritable"


# ---------------------------------------------------------------------------
# 端点
# ---------------------------------------------------------------------------
@pytest.fixture
def env(tmp_path, monkeypatch):
    figs = tmp_path / "figs"
    figs.mkdir()
    (figs / "r1.png").write_bytes(_png(120, 80))
    monkeypatch.setattr(m, "EXPORT_DIR", tmp_path / "exports")
    m.open_project(str(figs))
    exportjob.reset_for_tests()
    m.app.config["TESTING"] = True
    monkeypatch.setattr(submissioncheck, "licensed", lambda: True)
    return m.app.test_client(), tmp_path


def _canvas_request(name: str = "Figure 1") -> dict:
    return {
        "scope": "canvas",
        "filename": name,
        "formats": ["pdf"],
        "overwrite": "ask",
        "canvas": {
            "page_w_mm": 89,
            "page_h_mm": 60,
            "objects": [
                {"type": "panel", "id": "r1.png", "x_mm": 0, "y_mm": 0, "w_mm": 89, "h_mm": 60}
            ],
        },
    }


def _wait(client, job_id: str) -> dict:
    for _ in range(400):
        body = client.get(f"/api/export/state?job_id={job_id}").get_json()
        if body["status"] not in ("queued", "running"):
            return body
        time.sleep(0.05)
    raise AssertionError("export job did not finish")


def test_export_lands_in_the_chosen_folder_not_the_project_export_dir(env):
    client, tmp = env
    folder = tmp / "out" / "Nature"
    resp = client.post(
        "/api/pro/submission-check/export/start",
        json={"folder": str(folder), "request": _canvas_request()},
    )
    body = resp.get_json()
    assert resp.status_code == 200 and body["folder"] == str(folder.resolve())
    final = _wait(client, body["job_id"])
    assert final["status"] == "done", final
    assert (folder / "Figure 1.pdf").is_file()
    assert not (m.project_export_dir() / "Figure 1.pdf").exists()
    # 核验与普通导出同一条路：产物带 manifest，量到的尺寸是画布的 89 × 60 mm
    (out,) = [o for o in final["outputs"] if o["format"] == "pdf"]
    w_pt, h_pt = out["manifest"]["size_pt"]
    assert w_pt * 25.4 / 72 == pytest.approx(89, abs=0.1)
    assert h_pt * 25.4 / 72 == pytest.approx(60, abs=0.1)


def test_export_conflicts_are_asked_not_overwritten(env):
    client, tmp = env
    folder = tmp / "out"
    folder.mkdir()
    (folder / "Figure 1.pdf").write_bytes(b"old")
    body = client.post(
        "/api/pro/submission-check/export/start",
        json={"folder": str(folder), "request": _canvas_request()},
    ).get_json()
    final = _wait(client, body["job_id"])
    assert final["status"] == "conflict"
    assert (folder / "Figure 1.pdf").read_bytes() == b"old"


def test_export_refuses_original_scope_and_bad_folders(env):
    client, tmp = env
    resp = client.post(
        "/api/pro/submission-check/export/start",
        json={"folder": str(tmp / "o"), "request": {**_canvas_request(), "scope": "original"}},
    )
    assert resp.status_code == 400
    body = client.post(
        "/api/pro/submission-check/export/start",
        json={"folder": "relative", "request": _canvas_request()},
    ).get_json()
    assert body["ok"] is False and body["code"] == "invalid_folder"


def test_without_a_license_nothing_is_written(env, monkeypatch):
    client, tmp = env
    monkeypatch.setattr(submissioncheck, "licensed", lambda: False)
    folder = tmp / "never"
    body = client.post(
        "/api/pro/submission-check/export/start",
        json={"folder": str(folder), "request": _canvas_request()},
    ).get_json()
    assert body == {"ok": False, "code": "not_licensed"}
    body = client.post(
        "/api/pro/submission-check/report",
        json={"folder": str(folder), "filename": "投稿核对报告", "report": _report()},
    ).get_json()
    assert body == {"ok": False, "code": "not_licensed"}
    assert not folder.exists()


def test_report_is_written_and_conflicts_ask_first(env):
    client, tmp = env
    folder = tmp / "out"
    body = client.post(
        "/api/pro/submission-check/report",
        json={"folder": str(folder), "filename": "投稿核对报告", "report": _report()},
    ).get_json()
    assert body["ok"] is True and body["name"] == "投稿核对报告.pdf" and body["pages"] == 1
    pdf = folder / "投稿核对报告.pdf"
    if os.name != "nt":
        assert pdf.stat().st_mode & 0o044 == 0o044  # 和导出的图一样别人也能读
    assert "Nature" in _text_of(pdf)
    # 同名再写：ask → conflict，文件不动；replace → 换成新的
    before = pdf.read_bytes()
    again = client.post(
        "/api/pro/submission-check/report",
        json={
            "folder": str(folder),
            "filename": "投稿核对报告",
            "report": {**_report(), "title": "Science"},
        },
    ).get_json()
    assert again["ok"] is False and again["code"] == "conflict"
    assert pdf.read_bytes() == before
    replaced = client.post(
        "/api/pro/submission-check/report",
        json={
            "folder": str(folder),
            "filename": "投稿核对报告",
            "overwrite": "replace",
            "report": {**_report(), "title": "Science"},
        },
    ).get_json()
    assert replaced["ok"] is True
    assert "Science" in _text_of(pdf)
    # 没留下临时文件
    assert sorted(p.name for p in folder.iterdir()) == ["投稿核对报告.pdf"]


@pytest.mark.parametrize("name", ["", " x", "a/b", "..", "CON"])
def test_report_filename_follows_the_export_rules(env, name):
    client, tmp = env
    resp = client.post(
        "/api/pro/submission-check/report",
        json={"folder": str(tmp / "o"), "filename": name, "report": _report()},
    )
    assert resp.status_code == 400 and resp.get_json()["code"] == "bad_filename"


def test_malformed_report_body_writes_nothing(env):
    client, tmp = env
    folder = tmp / "o"
    body = client.post(
        "/api/pro/submission-check/report",
        json={"folder": str(folder), "filename": "r", "report": {"title": ""}},
    ).get_json()
    assert body["ok"] is False and body["code"] == "invalid_report"
    assert not folder.exists()


def test_folder_precheck_lists_every_existing_name(env):
    client, tmp = env
    folder = tmp / "pre"
    folder.mkdir()
    (folder / "Figure 2.pdf").write_bytes(b"x")
    (folder / "投稿核对报告.pdf").write_bytes(b"x")
    body = client.post(
        "/api/pro/submission-check/folder",
        json={"folder": str(folder), "names": ["Figure 1.pdf", "Figure 2.pdf", "投稿核对报告.pdf"]},
    ).get_json()
    assert body["ok"] is True and body["existing"] == ["Figure 2.pdf", "投稿核对报告.pdf"]


@pytest.mark.parametrize("names", [["../x.pdf"], ["a/b.pdf"], "x", [3]])
def test_folder_precheck_refuses_paths_in_names(env, names):
    client, tmp = env
    resp = client.post(
        "/api/pro/submission-check/folder", json={"folder": str(tmp / "p"), "names": names}
    )
    assert resp.status_code == 400 and resp.get_json()["code"] == "bad_filename"


def test_folder_precheck_needs_a_license(env, monkeypatch):
    client, tmp = env
    monkeypatch.setattr(submissioncheck, "licensed", lambda: False)
    body = client.post(
        "/api/pro/submission-check/folder", json={"folder": str(tmp / "p"), "names": []}
    ).get_json()
    assert body["ok"] is False and body["code"] == "not_licensed"
    assert not (tmp / "p").exists()


def test_a_quote_longer_than_a_page_flows_on_without_losing_lines():
    # Codex #2437 P1：100 多行的原话比整页还高——不能整块放到新页后越出页面
    quote = "\n".join(f"line {k:03d}" for k in range(150))
    rep = submissionreport.normalize(
        {
            "title": "J",
            "items": [{"name": "要求", "quote": quote, "source": "example.org · 2026-10-31"}],
        }
    )
    pages = submissionreport.layout(rep, {})
    assert len(pages) >= 2
    measure = submissionreport._Measure()
    texts = []
    for objs in pages:
        for o in objs:
            if o.get("type") == "text" and not str(o["id"]).startswith("folio"):
                # 下沿也在页内（只看起点的话，整块挪到新页后越出页面照样过）
                assert o["y_mm"] + measure.height(o) <= submissionreport.FOLIO_Y
                texts.append(o["text"])
    placed = [ln for t in texts for ln in t.split("\n") if ln.startswith("line ")]
    assert placed == [f"line {k:03d}" for k in range(150)]
    # 出处跟在原话最后一段后面
    assert texts[-1] == "example.org · 2026-10-31"


def test_short_fields_are_truncated_not_refused():
    rep = submissionreport.normalize(
        {"title": "J", "items": [{"name": "名" * 1000, "result": "r" * 900}]}
    )
    item = rep["items"][0]
    assert len(item["name"]) == submissionreport.SHORT_TEXT and item["name"].endswith("…")
    assert len(item["result"]) == submissionreport.SHORT_TEXT


def test_report_written_meanwhile_by_someone_else_is_not_clobbered(tmp_path, monkeypatch):
    # Codex #2437 P2：开头查过不存在、排版途中别人建了同名文件——ask 下不盖掉它
    dest = tmp_path / "r.pdf"
    real = submissionreport.render

    def racing(report, out):
        dest.write_bytes(b"theirs")
        return real(report, out)

    monkeypatch.setattr(submissionreport, "render", racing)
    with pytest.raises(submissionreport.ReportError) as exc:
        submissionreport.write(
            submissionreport.normalize(_report(1, snapshot=False)), tmp_path, "r", replace=False
        )
    assert exc.value.code == "conflict"
    assert dest.read_bytes() == b"theirs"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["r.pdf"]
