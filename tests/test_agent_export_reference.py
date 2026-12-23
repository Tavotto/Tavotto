"""内置 Agent 按需取的整页导出与参考图三件（ADR 0248 第 13 期）。

与宿主同一批引擎服务；这里核：只写项目导出目录且不覆盖、检查结果照实带回不拦、画不出来整页拒绝、终态记得导出了什么、
参考图只认用户附的文件且任务结束即清。夹具与 `test_agent_layout_tools` 同一套 `Agent`。"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

from tavotto.engine import (
    ai_bridge,
    ai_history,
    atomicio,
    drawingsession,
    layoutannotate as la,
    layoutexport as lx,
    profiles,
)
from tavotto.engine.agenttools import (
    builtin_groups,  # noqa: F401 —— 登记
    ondemand as od,
)

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parents[1] / "codex-plugin" / "mcp"))

from test_agent_layout_tools import Agent, Host  # noqa: E402

LAYOUT = "page"


class StaticHost(Host):
    """只有静态子图：量不了（没有脚本），导出直接用磁盘原件。"""

    def measure(self, panel, requests):
        raise la.PanelUnavailable("no_script")


def _png(color="white") -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (640, 320), color).save(buf, "PNG")
    return buf.getvalue()


def _document(extra=()):
    panel = {"id": "p1", "type": "panel", "x": 10, "y": 10, "w": 80, "h": 40,
             "fileId": "img.png", "fileKind": "png", "nativeW": 80, "nativeH": 40, "overrides": []}  # fmt: skip
    return {
        "schema": 3,
        "project": {"id": "p_test0001", "name": "t"},
        "canvases": [
            {
                "id": "c_main0001",
                "name": "a",
                "page": {"w": 120, "h": 80},
                "objects": [panel, *extra],
                "guides": [],
            }  # fmt: skip
        ],
        "activeCanvasId": "c_main0001",
        "createdAt": 0,
        "updatedAt": 0,
    }


@pytest.fixture
def project(tmp_path):
    drawingsession.reset()
    (tmp_path / "img.png").write_bytes(_png())
    (tmp_path / "tavottofile").mkdir()
    atomicio.write_json(tmp_path / "tavottofile" / f"{LAYOUT}.json", _document(), indent=1)
    yield tmp_path
    drawingsession.reset()


def _agent(project, group="layout", **over) -> Agent:
    a = Agent(project, **over)
    a.host = StaticHost()
    assert a.request("more_tools", "load", {"group": group})["ok"]
    return a


def _exported(project) -> list[str]:
    folder = project / "tavottofile" / "export"
    return sorted(p.name for p in folder.glob("*")) if folder.is_dir() else []


def test_export_writes_only_the_export_folder_and_never_overwrites(project):
    agent = _agent(project)
    first = agent.call("layout_export", formats=["pdf", "png"])
    assert first["ok"], first
    out = first["json"]
    assert out["status"] == "done" and Path(out["export_dir"]) == project / "tavottofile" / "export"
    assert _exported(project) == ["page.pdf", "page.png"]
    assert "saved on disk" in out["note"]
    before = (project / "tavottofile" / "export" / "page.pdf").read_bytes()
    again = agent.call("layout_export", formats=["pdf"])
    assert again["ok"], again
    assert [f["name"] for f in again["json"]["files"]] != ["page.pdf"]
    assert (project / "tavottofile" / "export" / "page.pdf").read_bytes() == before
    assert len(_exported(project)) == 3
    assert [e["files"] for e in agent.ctx.exports][0] == ["page.pdf", "page.png"]


def test_export_reports_findings_against_the_canvas_journal_without_blocking(project):
    doc = _document()
    doc["canvases"][0]["objects"].append(
        {
            "id": "t1",
            "type": "text",
            "x": 5,
            "y": 60,
            "w": 40,
            "h": 6,
            "text": "tiny",
            "sizePt": 2,
            "color": "#000000",
            "bold": False,
            "align": "left",
        }  # fmt: skip
    )
    atomicio.write_json(project / "tavottofile" / f"{LAYOUT}.json", doc, indent=1)
    agent = _agent(project)
    checked = agent.call("layout_preflight")["json"]
    out = agent.call("layout_export", formats=["png"], dpi=72)["json"]
    assert out["status"] == "done" and out["profile"] == checked["profile"]
    ids = {i["id"] for level in ("errors", "warnings") for i in out["preflight"][level]}
    assert "raster-dpi" in ids, out["preflight"]
    before = {i["id"] for level in ("errors", "warnings") for i in checked[level]}
    assert before and before <= ids, "整页预检看到的问题，导出回包一条不少"
    record = agent.ctx.exports[0]
    assert record["files"] == ["page.png"]
    assert record["errors"] + record["warnings"] == sum(
        len(out["preflight"][level]) for level in ("errors", "warnings")
    )


def test_export_refuses_the_whole_page_when_it_cannot_draw_something(project):
    atomicio.write_json(
        project / "tavottofile" / f"{LAYOUT}.json",
        _document([{"id": "c1", "type": "clipGroup", "x": 0, "y": 0, "w": 5, "h": 5}]),
        indent=1,
    )
    agent = _agent(project)
    reply = agent.call("layout_export", formats=["pdf"])
    assert not reply["ok"] and reply["code"] == "layout_export_unfaithful", reply
    assert _exported(project) == [] and agent.ctx.exports == []


def test_a_read_only_task_cannot_export(project):
    agent = _agent(project, writable=False)
    assert not agent.call("layout_export")["ok"]
    assert _exported(project) == []


@pytest.mark.parametrize("dpi", [72, 300, 1200])
def test_the_export_dpi_finding_is_the_plugins_finding(dpi):
    from tavotto_mcp import bridge

    profile = dict(profiles.load("readability-v1"))
    profile["min_raster_dpi"] = 300
    formats = ["pdf", "png", "tiff"]
    assert lx.raster_export_issues(profile, formats, dpi) == bridge.export_raster_issues(
        profile, formats, dpi
    )


OUTLINE = {"parts": [{"name": "cell"}, {"name": "nucleus", "inside": "cell"}]}
COVERAGE = [
    {"part": "cell", "status": "replicated"},
    {"part": "nucleus", "status": "missing", "note": "too small"},
]


def _attached(tmp_path) -> Path:
    ref = tmp_path / "task" / "ref.png"
    ref.parent.mkdir(exist_ok=True)
    ref.write_bytes(_png("navy"))
    return ref


def test_reference_flow_uses_only_the_attached_file_and_is_cleared_with_the_task(
    project, tmp_path, monkeypatch
):
    agent = _agent(project, group="reference", attachments=(_attached(tmp_path),))
    snapshot = sorted(p.relative_to(project).as_posix() for p in project.rglob("*") if p.is_file())
    got = agent.call("reference_attach", _extra={"images": True})
    assert got["ok"] and got["images"], got
    assert got["json"]["reference"]["has_outline"] is False
    assert not agent.call("reference_attach", attachment="../img.png")["ok"]
    assert agent.call("reference_outline", outline=OUTLINE)["ok"]
    done = agent.call("reference_finish", coverage=COVERAGE)
    assert done["ok"], done
    assert [x["part"] for x in done["json"]["not_replicated"]] == ["nucleus"]
    # 同一个账本上宿主的交付回的是同一份
    from tavotto_mcp import bridge

    monkeypatch.setattr(bridge, "_layout_project", lambda target: (str(project), None))
    monkeypatch.setattr(bridge, "require_layout_annotate", lambda: la)
    host = bridge.reference_finish(str(project), LAYOUT, COVERAGE)
    for key in ("outline", "not_replicated", "honesty_note", "style"):
        assert done["json"][key] == host[key], key
    assert (
        "edition" not in done["json"] and "edition" not in host
    )  # 复刻全部免费，两边都不带版本说明
    assert (
        sorted(p.relative_to(project).as_posix() for p in project.rglob("*") if p.is_file())
        == snapshot
    ), "参考图与清单只在内存里"
    key = drawingsession.key_of(str(project), LAYOUT, "c_main0001")
    assert drawingsession.get_reference(key) is not None
    agent.ctx.close()
    assert drawingsession.get_reference(key) is None


def test_reference_needs_an_attachment_and_a_model_that_reads_images(project, tmp_path):
    none = _agent(project, group="reference")
    assert none.call("reference_attach")["code"] == "reference_not_attached"
    blind = _agent(project, group="reference", vision=False, attachments=(_attached(tmp_path),))
    reply = blind.call("reference_attach", _extra={"images": True})
    assert reply["code"] == "model_cannot_see_images" and not reply.get("images"), reply


def test_the_render_shows_the_reference_beside_the_page(project, tmp_path):
    agent = _agent(project, group="reference", attachments=(_attached(tmp_path),))
    assert agent.call("reference_attach")["ok"]
    assert agent.request("more_tools", "load", {"group": "layout"})["ok"]
    shot = agent.call("layout_render", region="page", _extra={"images": True})
    assert shot["ok"], shot
    assert shot["json"]["reference_sheet"] and shot["json"]["reference"]["reference_id"]


def test_exports_survive_a_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(ai_history, "DB_PATH", tmp_path / "h.sqlite3")
    ai_history.record_start(
        {
            "id": "s1",
            "provider": "builtin",
            "script": "f.py",
            "project": str(tmp_path.resolve()),
            "prompt": "p",
        }  # fmt: skip
    )
    record = {"dir": "/x/export", "files": ["page.pdf"], "failed": [], "errors": 1, "not_verifiable": 0}  # fmt: skip
    ctx = od.Context(exports=[record])
    sess = {"id": "s1", "status": "done", "diff": "", "changed": False, "transcript": [],
            "refresh": None, "error": None, "od_context": ctx, "task": {"task_type": "figure_edit"}}  # fmt: skip
    ai_bridge._finish_session(sess)  # noqa: SLF001
    assert sess["task"]["exports"] == [record]
    row = ai_history.get("s1")
    assert row["exports"] == [record]
    assert ai_bridge._restored_task(row)["task"]["exports"] == [record]  # noqa: SLF001
    assert json.dumps(row["exports"])
