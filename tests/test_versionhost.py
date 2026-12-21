"""`engine/versionhost`（ADR 0248 第 4 期）：宿主插件的版本时间线 `save | list | restore`，与桌面同一份存储、同一条写入。

真文件系统 + 临时项目：时间线落在 `<项目>/tavottofile/versions/<docId>.vx/`（桌面 ⌘S 命名版本同一个目录），
排版是目录形态、清单里记着 docId（桌面自动保存写进去的那一份关联）。这里验的是：

* 存 / 列走桌面同一套存储与写入（命名预算、关键时刻、策略），不另起一份；
* 恢复是两步确认：预览不写；摘要 / 修订号对不上不写；先存「恢复前」节点、存不下来就不恢复；可一步撤销；
* 两把锁不嵌套（同一条带也不自锁）；
* 画布配方与前端 `canvasVersionRecipe.OPTIONAL_KEYS` 同源。
"""

from __future__ import annotations

import copy
import re
import zlib
from pathlib import Path

import pytest

from tavotto.engine import (
    atomicio,
    doclock,
    documents,
    layoutannotate as la,
    layoutdir,
    versionhost as vh,
    versionstore as vs,
    versiontimeline as vt,
)

DOC_ID = "d_host0001"


def _panel(fid: str) -> dict:
    return {
        "id": f"p_{fid}",
        "type": "panel",
        "x": 10.0,
        "y": 20.0,
        "w": 80.0,
        "h": 40.0,
        "fileId": fid,
        "fileKind": "pdf",
        "nativeW": 80,
        "nativeH": 40,
        "overrides": [],
    }


def _doc(figs=("figures/a.pdf",), canvas_name="图版 1", extra_canvases=()) -> dict:
    return {
        "schema": 3,
        "project": {"id": "p_test0001", "name": "t"},
        "canvases": [
            {
                "id": "c_main0001",
                "name": canvas_name,
                "page": {"w": 120, "h": 80},
                "objects": [_panel(f) for f in figs],
                "guides": [],
            },
            *extra_canvases,
        ],
        "activeCanvasId": "c_main0001",
        "createdAt": 0,
        "updatedAt": 0,
    }


def _write(project: Path, doc: dict, name: str = "组图", doc_id: str | None = DOC_ID) -> str:
    store = project / "tavottofile"
    store.mkdir(exist_ok=True)
    return layoutdir.write(store, name, doc, doc_id=doc_id)


@pytest.fixture
def project(tmp_path):
    _write(tmp_path, _doc())
    return tmp_path


def _disk(project: Path, name: str = "组图") -> dict:
    return la.open_layout(project, name).doc


def _vdir(project: Path) -> Path:
    return project / "tavottofile" / "versions"


# ------------------------------------------------------------------ save / list


def test_save_and_list_use_the_desktop_store(project):
    out = vh.save(str(project), "组图", name="投稿前", description="终稿")
    v = out["version"]
    assert v["named"] is True and v["kind"] == "named" and v["name"] == "投稿前"
    assert v["canvasId"] == "c_main0001" and v["canvasName"] == "图版 1"
    # 桌面时间线的存储位置：<项目>/tavottofile/versions/<docId>.vx/（同一个目录、同一种信封）
    store = vs.store_dir(_vdir(project), DOC_ID)
    assert (store / "index.json").is_file()
    node = vs.read(_vdir(project), DOC_ID, v["id"])
    assert node["doc"]["schema"] == 3 and node["named"] is True and node["description"] == "终稿"
    listed = vh.list_versions(str(project), "组图")
    assert listed["timeline"] == "ready" and listed["total"] == 1
    assert [x["id"] for x in listed["versions"]] == [v["id"]]
    assert listed["revision"] == la.open_layout(project, "组图").revision


def test_list_is_newest_first_and_bounded_and_filterable(project):
    ids = []
    for i in range(3):
        ids.append(vh.save(str(project), "组图", name=f"v{i}")["version"]["id"])
    listed = vh.list_versions(str(project), "组图", limit=2)
    assert [x["id"] for x in listed["versions"]] == [ids[2], ids[1]]
    assert listed["total"] == 3 and listed["returned"] == 2
    assert vh.list_versions(str(project), "组图", kind="auto")["versions"] == []
    with pytest.raises(vh.VersionHostError) as e:
        vh.list_versions(str(project), "组图", kind="bogus")
    assert e.value.code == "bad_arguments"


def test_save_needs_a_name_and_obeys_the_desktop_name_cap(project):
    with pytest.raises(vh.VersionHostError) as e:
        vh.save(str(project), "组图", name="   ")
    assert e.value.code == "name_required"
    with pytest.raises(vh.VersionHostError) as e:
        vh.save(str(project), "组图", name="长" * (vt.VERSION_NAME_MAX + 1))
    assert e.value.code == "version_name_too_long"
    assert not vs.has_store(_vdir(project), DOC_ID), "被拒的名字不该留下任何存储"


def test_named_budget_is_the_desktop_budget(project, monkeypatch):
    """命名节点占满预算时拒绝新命名（与桌面端点同一个 `named_budget_refusal`），磁盘零改动。"""
    vh.save(str(project), "组图", name="first")
    monkeypatch.setattr(vs, "KEEP_BYTES", 10)
    before = sorted(p.name for p in vs.store_dir(_vdir(project), DOC_ID).rglob("*") if p.is_file())
    with pytest.raises(vh.VersionHostError) as e:
        vh.save(str(project), "组图", name="second")
    assert e.value.code == "named_budget_exceeded"
    assert before == sorted(
        p.name for p in vs.store_dir(_vdir(project), DOC_ID).rglob("*") if p.is_file()
    )


def test_a_layout_without_a_timeline_is_listed_empty_and_refuses_to_write(tmp_path):
    """清单里没有 docId = 桌面从没保存过它：没有时间线。save / restore 拒绝（不替桌面编一个 id），list 回空。"""
    _write(tmp_path, _doc(), doc_id=None)
    listed = vh.list_versions(str(tmp_path), "组图")
    assert listed["timeline"] == "none" and listed["versions"] == []
    with pytest.raises(vh.VersionHostError) as e:
        vh.save(str(tmp_path), "组图", name="x")
    assert e.value.code == "version_timeline_missing"
    with pytest.raises(vh.VersionHostError) as e:
        vh.plan_restore(str(tmp_path), "组图", "v1-1")
    assert e.value.code == "version_timeline_missing"
    assert not (tmp_path / "tavottofile" / "versions").exists()


@pytest.mark.parametrize("bad", ["../x", "a/b", "", "..", "组图/../x"])
def test_layout_names_cannot_leave_the_project(project, bad):
    with pytest.raises(la.LayoutError) as e:
        vh.save(str(project), bad, name="x")
    assert e.value.code in ("layout_not_found", "layout_outside_project")


def test_a_symlinked_versions_dir_is_refused(project, tmp_path_factory):
    outside = tmp_path_factory.mktemp("elsewhere")
    (project / "tavottofile" / "versions").symlink_to(outside, target_is_directory=True)
    with pytest.raises(la.LayoutError) as e:
        vh.save(str(project), "组图", name="x")
    assert e.value.code == "layout_outside_project"
    assert list(outside.iterdir()) == []


# ------------------------------------------------------------------ restore


def _two_versions(project):
    """版本 A（一张图）→ 磁盘改成两张图 → 当前 = B。回 A 的 id。"""
    a = vh.save(str(project), "组图", name="A")["version"]["id"]
    _write(project, _doc(figs=("figures/a.pdf", "figures/b.pdf")))
    return a


def test_restore_preview_writes_nothing_and_says_what_changes(project):
    a = _two_versions(project)
    before = (project / "tavottofile" / "组图.tavotto" / "layout.json").read_bytes()
    nodes_before = vh.list_versions(str(project), "组图")["total"]
    plan = vh.plan_restore(str(project), "组图", a)
    assert plan["version"]["id"] == a and plan["version"]["name"] == "A"
    assert plan["change"]["scope"] == "project"
    assert plan["change"]["objects"] == {"now": 2, "after": 1}
    assert plan["change"]["figures_removed"] == ["figures/b.pdf"]
    assert plan["before_restore"] == "saved_first"
    assert plan["base_revision"] == la.open_layout(project, "组图").revision
    assert re.fullmatch(r"[0-9a-f]{16}", plan["echo_digest"])
    assert (project / "tavottofile" / "组图.tavotto" / "layout.json").read_bytes() == before
    assert vh.list_versions(str(project), "组图")["total"] == nodes_before, "预览不许写节点"


def test_project_wide_restore_digest_ignores_a_stray_canvas_argument(project):
    """整份排版恢复：预览回的 confirm_with 不含画布，带不带 canvas_id 摘要都一致（M-17）。"""
    a = _two_versions(project)
    p1 = vh.plan_restore(str(project), "组图", a)
    p2 = vh.plan_restore(str(project), "组图", a, canvas_id="c_other")
    assert p1["canvas_id"] is None and p1["echo_digest"] == p2["echo_digest"]
    out = vh.restore(
        str(project),
        "组图",
        a,
        base_revision=p1["base_revision"],
        echo_digest=p1["echo_digest"],
        canvas_id="c_other",
    )
    assert out["undo_token"]


def test_restore_swaps_in_the_version_after_saving_a_before_restore_node(project):
    a = _two_versions(project)
    plan = vh.plan_restore(str(project), "组图", a)
    out = vh.restore(
        str(project),
        "组图",
        a,
        base_revision=plan["base_revision"],
        echo_digest=plan["echo_digest"],
    )
    now = _disk(project)
    assert [o["fileId"] for o in now["canvases"][0]["objects"]] == ["figures/a.pdf"]
    assert out["revision"] == la.open_layout(project, "组图").revision
    backup = out["before_restore"]
    assert backup["kind"] == "moment"
    # 「恢复前」节点里存的是恢复之前的那份（两张图）：从它恢复就退回去
    saved = vs.read(_vdir(project), DOC_ID, backup["id"])
    assert saved["moment"] == "before_restore"
    assert len(saved["doc"]["canvases"][0]["objects"]) == 2
    plan2 = vh.plan_restore(str(project), "组图", backup["id"])
    vh.restore(
        str(project),
        "组图",
        backup["id"],
        base_revision=plan2["base_revision"],
        echo_digest=plan2["echo_digest"],
    )
    assert len(_disk(project)["canvases"][0]["objects"]) == 2


def test_restore_can_be_undone_in_one_step(project):
    a = _two_versions(project)
    plan = vh.plan_restore(str(project), "组图", a)
    out = vh.restore(
        str(project),
        "组图",
        a,
        base_revision=plan["base_revision"],
        echo_digest=plan["echo_digest"],
    )
    la.undo(project, "组图", out["undo_token"])
    assert len(_disk(project)["canvases"][0]["objects"]) == 2


def test_restore_refuses_a_stale_revision_or_a_wrong_digest_and_writes_nothing(project):
    a = _two_versions(project)
    plan = vh.plan_restore(str(project), "组图", a)
    layout_file = project / "tavottofile" / "组图.tavotto" / "layout.json"
    before = layout_file.read_bytes()
    total = vh.list_versions(str(project), "组图")["total"]
    with pytest.raises(la.LayoutError) as e:
        vh.restore(str(project), "组图", a, base_revision="0" * 16, echo_digest=plan["echo_digest"])
    assert e.value.code == "layout_changed"
    with pytest.raises(la.LayoutError) as e:
        vh.restore(
            str(project), "组图", a, base_revision=plan["base_revision"], echo_digest="0" * 16
        )
    assert e.value.code == "echo_mismatch"
    assert layout_file.read_bytes() == before
    assert vh.list_versions(str(project), "组图")["total"] == total, "拒绝之前不许先写「恢复前」"


def test_restore_does_not_write_when_the_backup_cannot_be_saved(project, monkeypatch):
    """ADR 0101：「恢复前」节点是这次恢复能被撤销的保证——存不下来就一个字节不换。"""
    a = _two_versions(project)
    plan = vh.plan_restore(str(project), "组图", a)
    layout_file = project / "tavottofile" / "组图.tavotto" / "layout.json"
    before = layout_file.read_bytes()

    def boom(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr(vt, "create_version", boom)
    with pytest.raises(OSError):
        vh.restore(
            str(project),
            "组图",
            a,
            base_revision=plan["base_revision"],
            echo_digest=plan["echo_digest"],
        )
    assert layout_file.read_bytes() == before


def test_restore_with_unknown_or_damaged_versions(project):
    _two_versions(project)
    for bad in ("nope", "v1-1", "../x", 7):
        with pytest.raises(vh.VersionHostError) as e:
            vh.plan_restore(str(project), "组图", bad)
        assert e.value.code == "version_not_found"
    a = vh.list_versions(str(project), "组图")["versions"][0]["id"]
    env = next((vs.store_dir(_vdir(project), DOC_ID) / "s").glob(f"{a}*.json"))
    env.write_bytes(b"garbage")
    with pytest.raises(vh.VersionHostError) as e:
        vh.plan_restore(str(project), "组图", a)
    assert e.value.code == "version_damaged"


def _canvas_node(project, *, canvas_id="c_main0001", fid="figures/old.pdf") -> str:
    """造一个桌面式单画布节点（schema 2）：只带那张画布自己的内容。"""
    node_doc = {
        "schema": 2,
        "name": "旧名",
        "page": {"w": 99, "h": 66},
        "objects": [_panel(fid)],
        "guides": [],
        "style": {"font": "x"},
    }
    ref = vh._locate(str(project), "组图", create=True)  # noqa: SLF001
    with vt.versions_lock(ref.vdir, ref.sid):
        out = vt.create_version(
            ref.vdir,
            ref.sid,
            node_doc,
            vt.Knobs(),
            name="单画布",
            named=True,
            canvas_id=canvas_id,
            canvas_name="旧名",
        )
    return out["version"]["id"]


def test_a_single_canvas_node_only_overlays_its_own_canvas(tmp_path):
    other = {
        "id": "c_other001",
        "name": "图版 2",
        "page": {"w": 50, "h": 50},
        "objects": [_panel("figures/z.pdf")],
        "guides": [],
    }
    _write(tmp_path, _doc(extra_canvases=(other,)))
    vid = _canvas_node(tmp_path)
    plan = vh.plan_restore(str(tmp_path), "组图", vid)
    assert plan["change"]["scope"] == "canvas" and plan["change"]["canvas"]["id"] == "c_main0001"
    vh.restore(
        str(tmp_path),
        "组图",
        vid,
        base_revision=plan["base_revision"],
        echo_digest=plan["echo_digest"],
    )
    doc = _disk(tmp_path)
    main, rest = doc["canvases"]
    assert main["name"] == "旧名" and main["page"] == {"w": 99, "h": 66}
    assert [o["fileId"] for o in main["objects"]] == ["figures/old.pdf"]
    assert main["style"] == {"font": "x"}
    assert rest == other, "别的画布一个字都不许动"


def test_a_single_canvas_node_whose_canvas_is_gone_asks_instead_of_guessing(tmp_path):
    _write(tmp_path, _doc())
    vid = _canvas_node(tmp_path, canvas_id="c_deleted9")
    with pytest.raises(vh.VersionHostError) as e:
        vh.plan_restore(str(tmp_path), "组图", vid)
    assert e.value.code == "restore_canvas_missing"
    assert e.value.detail["canvases"][0]["id"] == "c_main0001"
    # 用户指定了画布才恢复
    plan = vh.plan_restore(str(tmp_path), "组图", vid, canvas_id="c_main0001")
    assert plan["canvas_id"] == "c_main0001"


def test_canvas_recipe_drops_keys_the_node_does_not_have():
    canvas = {
        "id": "c",
        "name": "n",
        "page": {},
        "objects": [],
        "guides": [1],
        "style": {"a": 1},
        "framePad": 3,
    }
    vh.apply_canvas_version(
        canvas, {"schema": 2, "name": "m", "page": {"w": 1}, "objects": [], "layoutGroups": []}
    )
    assert canvas == {"id": "c", "name": "m", "page": {"w": 1}, "objects": []}


def test_canvas_keys_mirror_the_frontend_recipe():
    """`CANVAS_VERSION_KEYS` ↔ `canvasVersionRecipe.ts` 的 `OPTIONAL_KEYS`：严格同源对，改一侧必须改另一侧。"""
    text = (Path(__file__).resolve().parents[1] / "web/src/store/canvasVersionRecipe.ts").read_text(
        encoding="utf-8"
    )
    m = re.search(r"const OPTIONAL_KEYS = \[(.*?)\] as const", text, re.S)
    assert m, "前端配方的键表找不到了"
    assert tuple(re.findall(r"'([A-Za-z]+)'", m.group(1))) == vh.CANVAS_VERSION_KEYS


# ------------------------------------------------------------------ 锁序


def _stripe(path: str) -> int:
    return doclock.lock_stripe(Path(path))


def test_restore_does_not_deadlock_when_both_locks_share_a_stripe(tmp_path, monkeypatch):
    """版本锁（`<docId>.versions`）与排版文件锁（`<名>.json`）可能落在同一条带，锁不可重入：两段必须不嵌套。"""
    layout = "组图"
    target = _stripe(f"{layout}.json")
    doc_id = next(
        f"d_clash{i}"
        for i in range(100000)
        if zlib.crc32(f"d_clash{i}.versions".encode()) % len(doclock.LOCKS) == target
    )
    assert _stripe(f"{doc_id}.versions") == _stripe(f"{layout}.json")
    _write(tmp_path, _doc(), doc_id=doc_id)
    monkeypatch.setattr(doclock, "DEFAULT_TIMEOUT_S", 2.0)
    a = vh.save(str(tmp_path), layout, name="A")["version"]["id"]
    _write(tmp_path, _doc(figs=("figures/a.pdf", "figures/b.pdf")), doc_id=doc_id)
    plan = vh.plan_restore(str(tmp_path), layout, a)
    vh.restore(
        str(tmp_path),
        layout,
        a,
        base_revision=plan["base_revision"],
        echo_digest=plan["echo_digest"],
    )
    assert len(_disk(tmp_path)["canvases"][0]["objects"]) == 1


def test_the_restored_document_is_what_the_desktop_would_load(project):
    a = _two_versions(project)
    plan = vh.plan_restore(str(project), "组图", a)
    vh.restore(
        str(project),
        "组图",
        a,
        base_revision=plan["base_revision"],
        echo_digest=plan["echo_digest"],
    )
    raw = (project / "tavottofile" / "组图.tavotto" / "layout.json").read_bytes()
    documents.validate_document(documents.loads_document(raw))
    assert atomicio.revision_of(raw) == la.open_layout(project, "组图").revision
    assert copy.deepcopy(_disk(project))["activeCanvasId"] == "c_main0001"
