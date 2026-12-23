"""宿主插件导出项目包（ADR 0248 第 10 期，`tavotto_project` 的 `mode = package`）：引擎与 MCP 真入口。

看护三件事：预览什么都不写；写出来的就是桌面那种项目包；内容在预览之后变了不写。
"""

# ruff: noqa: F811  — 夹具从别的测试模块导入后在用例形参里同名使用（pytest 的写法）
import hashlib
import json
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "codex-plugin" / "mcp"))

from tavotto.engine import (  # noqa: E402
    figcapture,
    inputremap,
    patchspec,
    projectpackage,
    svgstore,
)
from tavotto_mcp import bridge  # noqa: E402
from test_mcp_server import _body, _call, _clean_sessions  # noqa: E402, F401

SECRET_ROW = "sample-7,42.5"


def _panel(pid: str, file_id: str) -> dict:
    return {"id": pid, "type": "panel", "fileId": file_id, "x": 0, "y": 0, "w": 40, "h": 30}


def _layout(project: Path, name: str = "main", canvases: int = 1) -> None:
    doc = {
        "schema": 3,
        "project": {"name": name},
        "activeCanvasId": "c_1",
        "canvases": [
            {
                "id": f"c_{i + 1}",
                "name": f"Figure {i + 1}",
                "page": {"w": 180, "h": 100},
                "objects": [_panel(f"P{i + 1}", "Fig1.png" if i == 0 else "other.png")],
            }
            for i in range(canvases)
        ],
    }
    store = project / "tavottofile"
    store.mkdir(exist_ok=True)
    (store / f"{name}.json").write_text(json.dumps(doc), encoding="utf-8")


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    root.mkdir()
    (root / "Fig1.png").write_bytes(b"\x89PNG-one")
    (root / "other.png").write_bytes(b"\x89PNG-two")
    (root / "data.csv").write_text("id,v\n" + SECRET_ROW + "\n", encoding="utf-8")
    (root / "fig1.py").write_text("open('data.csv').read()\n", encoding="utf-8")
    (root / "tavotto_registry.json").write_text(
        json.dumps({"scripts": {"fig1.py": {"stems": ["Fig1"]}}}), encoding="utf-8"
    )
    _layout(root, "main", canvases=2)
    monkeypatch.setenv(bridge.ROOTS_ENV, str(tmp_path))
    bridge.reset_root_authority()
    yield root
    bridge.reset_root_authority()


def _tree(root: Path) -> dict:
    return {
        p.relative_to(root).as_posix(): p.read_bytes() if p.is_file() else None
        for p in sorted(root.rglob("*"))
    }


def _package(project: Path, **extra) -> dict:
    return _body(
        _call(
            "tavotto_project",
            {"mode": "package", "project_path": str(project), "layout": "main", **extra},
        )
    )


def _confirm(project: Path, preview: dict, **extra) -> dict:
    return _package(project, preview_digest=preview["digest"], explicit_confirm=True, **extra)


def test_preview_writes_nothing_and_says_what_goes_in(project):
    before = _tree(project)
    out = _package(project)
    assert out["status"] == "needs_confirmation"
    assert _tree(project) == before
    assert out["format"] == "manifest"
    assert out["categories"]["figures"]["files"] == 2
    assert out["categories"]["scripts"]["names"] == ["fig1.py"]
    assert out["includes_data"] is False
    assert out["records_project_folder_path"] is True
    assert out["directory"] == str(project / "tavottofile" / "export")
    assert out["next"] == {
        "action": "ask_user",
        "question": "是否生成这个项目包？",
        "options": ["生成项目包", "不生成"],
    }


def test_text_tells_the_user_about_scripts_path_and_no_upload(project):
    result = _call(
        "tavotto_project", {"mode": "package", "project_path": str(project), "layout": "main"}
    )
    text = result["content"][0]["text"]
    assert "还没写任何文件" in text
    assert "密钥" in text
    assert "完整路径" in text
    assert "不上传" in text
    assert "只包含已保存的排版" in text
    assert "proj / tavottofile/export" in text


def test_confirmed_write_is_the_desktop_package(project):
    saved = _confirm(project, _package(project))
    assert saved["status"] == "saved"
    out = Path(saved["path"])
    assert out.parent == project / "tavottofile" / "export"
    assert out.suffix == ".tavotto"
    with zipfile.ZipFile(out) as archive:
        names = set(archive.namelist())
        manifest = json.loads(archive.read("package_manifest.json"))
    assert names == {
        "layout.json",
        "package_manifest.json",
        "assets/Fig1.png",
        "assets/other.png",
        "scripts/fig1.py",
    }
    assert manifest["kind"] == "tavotto-package" and manifest["version"] == 1
    # 目录里只多了这一个文件，没有暂存件
    assert [p.name for p in out.parent.iterdir()] == [out.name]


def test_never_overwrites_an_existing_file(project, monkeypatch):
    monkeypatch.setattr(projectpackage, "package_filename", lambda stem: "fixed.tavotto")
    taken = project / "tavottofile" / "export" / "fixed.tavotto"
    taken.parent.mkdir(parents=True)
    taken.write_bytes(b"mine")
    preview = _package(project)
    result = _call(
        "tavotto_project",
        {
            "mode": "package",
            "project_path": str(project),
            "layout": "main",
            "preview_digest": preview["digest"],
            "explicit_confirm": True,
        },
    )
    assert _body(result)["code"] == "package_failed"
    assert taken.read_bytes() == b"mine"
    assert [p.name for p in taken.parent.iterdir()] == ["fixed.tavotto"]


@pytest.mark.parametrize("changed", ["Fig1.png", "fig1.py"])
def test_change_after_preview_writes_nothing(project, changed):
    preview = _package(project)
    (project / changed).write_bytes(b"changed")
    again = _confirm(project, preview)
    assert again["status"] == "needs_confirmation" and again["changed"] is True
    assert again["digest"] != preview["digest"]
    assert not (project / "tavottofile" / "export").exists()


def test_change_between_listing_and_writing_leaves_no_file(project, monkeypatch):
    preview = _package(project)
    real = projectpackage.write_legacy

    def late(out, members):
        (project / "Fig1.png").write_bytes(b"\x89PNG-late")
        real(out, members)

    monkeypatch.setattr(projectpackage, "write_legacy", late)
    out = _confirm(project, preview)
    assert out["code"] == "package_failed" and out["reason"] == "source_changed"
    assert list((project / "tavottofile" / "export").iterdir()) == []


@pytest.mark.parametrize("given", ["confirm_only", "digest_only", "confirm_false"])
def test_needs_both_confirmation_and_digest(project, given):
    digest = _package(project)["digest"]
    extra = {
        "confirm_only": {"explicit_confirm": True},
        "digest_only": {"preview_digest": digest},
        "confirm_false": {"preview_digest": digest, "explicit_confirm": False},
    }[given]
    assert _package(project, **extra)["status"] == "needs_confirmation"
    assert not (project / "tavottofile" / "export").exists()


def test_out_dir_outside_roots_is_refused(project, tmp_path_factory):
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    out = _package(project, out_dir=str(elsewhere))
    assert out["code"] and out.get("status") is None
    assert list(elsewhere.iterdir()) == []


def test_canvas_selection_makes_a_portable_package_with_its_data(project):
    preview = _package(project, canvas_ids=["c_1"])
    assert preview["format"] == "portable" and preview["canvases"] == ["Figure 1"]
    assert preview["includes_data"] is True
    assert preview["categories"]["data_files"]["names"] == ["data.csv"]
    assert preview["records_project_folder_path"] is False
    saved = _confirm(project, preview, canvas_ids=["c_1"])
    assert saved["status"] == "saved" and saved["includes_data"] is True
    with zipfile.ZipFile(saved["path"]) as archive:
        names = set(archive.namelist())
    assert {"assets/data.csv", "assets/Fig1.png", "scripts/fig1.py"} <= names
    assert "assets/other.png" not in names


def test_data_is_named_in_the_preview_text(project):
    result = _call(
        "tavotto_project",
        {
            "mode": "package",
            "project_path": str(project),
            "layout": "main",
            "canvas_ids": ["c_1"],
        },
    )
    text = result["content"][0]["text"]
    assert "项目包中含有原始数据。将它发给他人时，数据也会一并提供。" in text and "data.csv" in text
    assert SECRET_ROW not in json.dumps(result, ensure_ascii=False)
    preview = _body(result)
    receipt = _call(
        "tavotto_project",
        {
            "mode": "package",
            "project_path": str(project),
            "layout": "main",
            "canvas_ids": ["c_1"],
            "preview_digest": preview["digest"],
            "explicit_confirm": True,
        },
    )
    assert (
        "项目包中含有原始数据。将它发给他人时，数据也会一并提供。" in receipt["content"][0]["text"]
    )


# ------------------------- 没有 worker 时，哪些图内编辑归档进包 ---------------------------------

EDITS = [{"gid": "ax0/title", "prop": "text", "value": "edited"}]


def _archive(project: Path, *, patches=(), static: bool = False) -> dict:
    """按桌面保存时的样子，在项目里放一份 `Fig1.png` 的 Figure 归档，回它的引用。"""
    pdf, svg = b"%PDF-paired-snapshot", b"<svg>paired-snapshot</svg>"
    patch = patchspec.patch_hash(list(patches))
    artifact = figcapture.SourceArtifact(
        source_id="Fig1.png",
        origin=figcapture.ORIGIN_EXECUTION,
        kind="pdf",
        bytes_sha256=hashlib.sha256(pdf).hexdigest(),
        size_bytes=len(pdf),
        receipt_id="sha256:" + "a" * 64,
        receipt_identity="sha256:" + "b" * 64,
        generation=1,
        patch_hash=patch,
    )
    static_hash = figcapture.hash_file(project / "Fig1.png")[0] if static else None
    saved = svgstore.save(
        project,
        "Fig1.png",
        patch,
        pdf=pdf,
        svg=svg,
        artifact=artifact.to_payload(),
        receipt={
            "receipt_id": artifact.receipt_id,
            "receipt_identity": artifact.receipt_identity,
            "generation": 1,
            "source_revision": "script-revision",
        },
        static_sha256=static_hash,
        remap_fingerprint=inputremap.fingerprint(project),
        storage_root=projectpackage.storage_root(project),
        activate=True,
    )
    return saved["snapshot_ref"]


def _edit_panel(project: Path, **fields) -> None:
    path = project / "tavottofile" / "main.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["canvases"][0]["objects"][0].update(fields)
    path.write_text(json.dumps(doc), encoding="utf-8")


def _packed(project: Path) -> tuple[dict, list[str]]:
    preview = _package(project)
    saved = _confirm(project, preview)
    assert saved["status"] == "saved", saved
    with zipfile.ZipFile(saved["path"]) as archive:
        names = [n for n in archive.namelist() if "/figure_snapshots/" in n]
    return preview, names


def test_referenced_archive_goes_into_the_package(project):
    reference = _archive(project, patches=EDITS)
    _edit_panel(project, overrides=EDITS, figureSnapshot=reference)
    preview, names = _packed(project)
    assert preview["edits_without_archive"] == []
    assert preview["categories"]["snapshots"]["files"] == len(names) > 0
    assert any(reference["snapshotId"].split(":")[-1] in n for n in names)


def test_edits_without_a_referenced_archive_are_reported_not_borrowed(project):
    # 项目里有同一组修改的归档，但排版没引用它：不许顺手借来用
    _archive(project, patches=EDITS)
    _edit_panel(project, overrides=EDITS)
    preview, names = _packed(project)
    assert names == []
    assert preview["edits_without_archive"] == ["Fig1.png"]


@pytest.mark.parametrize("stale", [False, True])
def test_static_figure_takes_only_the_archive_of_its_current_bytes(project, stale):
    _archive(project, static=True)
    if stale:
        (project / "Fig1.png").write_bytes(b"\x89PNG-redrawn")
    preview, names = _packed(project)
    assert bool(names) is not stale
    assert preview["edits_without_archive"] == []


def test_missing_layout_and_bad_canvas_report_stable_codes(project):
    assert _package(project, canvas_ids=["nope"])["code"] == "package_failed"
    missing = _body(
        _call(
            "tavotto_project",
            {"mode": "package", "project_path": str(project), "layout": "absent"},
        )
    )
    assert missing["code"] == "layout_not_found"


@pytest.mark.parametrize("escape", ["../secret.png", "absolute"])
def test_asset_outside_project_is_never_packed(project, escape):
    secret = project.parent / "secret.png"
    secret.write_bytes(b"\x89PNG-secret")
    file_id = str(secret) if escape == "absolute" else escape
    doc_path = project / "tavottofile" / "main.json"
    doc = json.loads(doc_path.read_text(encoding="utf-8"))
    doc["canvases"][0]["objects"] = [_panel("P1", file_id)]
    doc_path.write_text(json.dumps(doc), encoding="utf-8")

    with zipfile.ZipFile(_confirm(project, _package(project))["path"]) as archive:
        manifest = json.loads(archive.read("package_manifest.json"))
        payloads = [archive.read(name) for name in archive.namelist()]
    assert manifest["missing_at_pack_time"] == [file_id]
    assert secret.read_bytes() not in payloads
