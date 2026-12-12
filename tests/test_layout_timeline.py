"""排版时间线（ADR 0101）：命名节点、关键时刻、裁剪顺序、字节上限提示、节点缩略图。

`tests/test_versions.py` 守的是时间线原有的契约（去重、条数 / 字节两条上限、
整份写回的闸、草图）；这里守 ADR 0101 新加的那几条：

* 命名节点**永不被自动清理**——条数上限不数它、字节上限不删它；
* 未命名节点的牺牲顺序：普通自动 → 关键时刻 → 手动；
* 命名节点自己超出字节上限时，**拒绝再命名**（409，磁盘零改动），已有的一条不动；
* 缩略图单独存、随节点一起删，孤儿图下一次写入顺手清掉。
"""

from __future__ import annotations

import ast
import io
import json
import os
import re
import threading
import time
from pathlib import Path

import pytest

from tavotto import app as m
from tests.support import versionfiles


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(m, "VERSIONS_DIR", tmp_path / "_versions")
    monkeypatch.setattr(m, "PROJECTS", {})
    monkeypatch.setattr(m, "DEFAULT_PROJECT", None)
    m.app.config["TESTING"] = True
    return m.app.test_client()


def _doc(tag: str = "x", pad: int = 0):
    return {
        "schema": 2,
        "name": "fig",
        "page": {"w": 150, "h": 100},
        "objects": [
            {
                "id": "t",
                "type": "text",
                "text": tag + "·" * pad,
                "x": 0,
                "y": 0,
                "w": 10,
                "h": 5,
                "sizePt": 9,
                "bold": False,
                "color": "#000",
                "align": "left",
            }
        ],
        "guides": [],
    }


_seq = 0


def _create(client, doc_id="d1", **kw):
    """每次一份不同的内容：自动检查点的去重不该让用例数错条数。"""
    global _seq
    _seq += 1
    body = {"doc": kw.pop("doc", _doc(f"v{_seq}")), **kw}
    resp = client.post(f"/api/versions/{doc_id}", json=body)
    assert resp.status_code == 200, resp.get_json()
    return resp.get_json()["version"]


def _list(client, doc_id="d1"):
    return client.get(f"/api/versions/{doc_id}").get_json()


def _names(client, doc_id="d1"):
    return [v["name"] for v in _list(client, doc_id)["versions"]]


def _file(doc_id="d1"):
    return m.VERSIONS_DIR / f"{doc_id}.json"


def _project_doc(schema: int):
    """整份项目文档：两张画布，正文里没有图表（schema 4 也只是格式版本）。"""
    return {
        "schema": schema,
        "project": {"id": "p", "name": "项目"},
        "canvases": [
            {
                "id": "c1",
                "name": "Figure 1",
                "page": {"w": 150, "h": 100},
                "objects": [_doc("a")["objects"][0]],
                "guides": [],
            },
            {
                "id": "c2",
                "name": "Figure 2",
                "page": {"w": 120, "h": 90},
                "objects": [_doc("b")["objects"][0]],
                "guides": [],
            },
        ],
        "activeCanvasId": "c2",
        "createdAt": 1,
        "updatedAt": 2,
    }


# --------------------------------------------------------------------------- 类型


def test_each_node_reports_its_kind(client):
    _create(client, auto=True)
    _create(client, auto=True, moment="export")
    _create(client)  # 手动、没起名字
    _create(client, name="投稿前", named=True)
    kinds = [(v["kind"], v["named"], v.get("moment")) for v in _list(client)["versions"]]
    assert kinds == [
        ("auto", False, None),
        ("moment", False, "export"),
        ("manual", False, None),
        ("named", True, None),
    ]


def test_a_name_without_named_is_not_a_named_node(client):
    """「恢复前 10:32」是程序起的名字：名字是谁起的才是判据，不是有没有名字。"""
    v = _create(client, name="恢复前 10:32", auto=True, moment="before_restore")
    assert v["kind"] == "moment" and v["named"] is False


def test_an_unknown_moment_is_refused_not_silently_downgraded(client):
    resp = client.post("/api/versions/d1", json={"doc": _doc(), "auto": True, "moment": "exprot"})
    assert resp.status_code == 400
    assert resp.get_json()["code"] == "version_moment_invalid"
    assert not _file().exists() and not versionfiles.store_root().exists()


def test_export_save_writeback_are_kept_even_when_nothing_changed(client):
    """导出 / 保存 / 写回那一刻内容没变也是一件发生过的事；普通自动检查点照旧去重。"""
    doc = _doc("same")
    _create(client, doc=doc, auto=True)
    again = client.post("/api/versions/d1", json={"doc": doc, "auto": True}).get_json()
    assert again.get("skipped") is True
    for moment in ("export", "save", "writeback"):
        _create(client, doc=doc, auto=True, moment=moment)
    assert [v.get("moment") for v in _list(client)["versions"]] == [
        None,
        "export",
        "save",
        "writeback",
    ]


def test_before_delete_canvas_is_a_moment_that_is_always_recorded(client):
    """删画布前的节点（S3）：是关键时刻（不被当普通自动节点先裁）；内容没变也照记——
    「删除前」这个标记本身就是用户要找的东西。空画布上同样记（发生过的事不缺席）。"""
    doc = _doc("same")
    first = _create(client, doc=doc, auto=True, moment="before_delete_canvas")
    assert first["kind"] == "moment" and first["moment"] == "before_delete_canvas"
    again = client.post(
        "/api/versions/d1", json={"doc": doc, "auto": True, "moment": "before_delete_canvas"}
    ).get_json()
    assert again.get("skipped") is not True and again["version"]["id"] != first["id"]
    assert len(_list(client)["versions"]) == 2


@pytest.mark.parametrize("moment", ["open", "close", "before_restore"])
def test_open_close_before_restore_are_skipped_when_nothing_changed(client, moment):
    """用户 2026-10-31：反复打开项目、内容没变，时间线上一串一模一样的「打开项目」。"""
    doc = _doc("same")
    first = _create(client, doc=doc, auto=True, moment="open")
    again = client.post(
        "/api/versions/d1", json={"doc": doc, "auto": True, "moment": moment}
    ).get_json()
    assert again.get("skipped") is True and again["version"]["id"] == first["id"]
    # 内容变了照记
    _create(client, doc=_doc("changed"), auto=True, moment=moment)
    assert len(_list(client)["versions"]) == 2


@pytest.mark.parametrize("moment", ["open", "close", "before_restore"])
def test_unchanged_moment_after_a_named_node_is_skipped(client, moment):
    doc = _doc("same")
    _create(client, doc=doc, auto=False, name="投稿前", named=True)
    again = client.post(
        "/api/versions/d1", json={"doc": doc, "auto": True, "moment": moment}
    ).get_json()
    assert again.get("skipped") is True


@pytest.mark.parametrize("moment", ["open", "close", "before_restore"])
def test_unchanged_moment_after_a_plain_auto_checkpoint_is_still_recorded(client, moment):
    """e2e（#1575 合并组）：改完停 300ms 记下普通自动检查点，紧接着恢复——「恢复前」与它
    内容相同。普通自动检查点在「命名」视图里看不见、容量不够时最先牺牲，顶替不了「恢复前」。"""
    doc = _doc("same")
    _create(client, doc=doc, auto=True)
    _create(client, doc=doc, auto=True, moment=moment)
    got = [(v["kind"], v.get("moment")) for v in _list(client)["versions"]]
    assert got == [("auto", None), ("moment", moment)]


def test_unchanged_moment_on_another_canvas_is_still_recorded(client):
    """两张画布内容恰好相同：另一张画布的「打开」不算重复。"""
    doc = _doc("same")
    _create(client, doc=doc, auto=True, moment="open", canvasId="c_a")
    _create(client, doc=doc, auto=True, moment="open", canvasId="c_b")
    assert len(_list(client)["versions"]) == 2


def test_named_node_is_never_skipped(client):
    doc = _doc("same")
    _create(client, doc=doc, auto=True)
    _create(client, doc=doc, auto=False, name="投稿前", named=True)
    assert len(_list(client)["versions"]) == 2


def test_list_marks_old_unchanged_moments_but_keeps_them(client, monkeypatch):
    """规则之前记下的重复条：列表标 `unchanged`（界面不显示），数据原样留着。导出不标。"""
    doc = _doc("same")
    with monkeypatch.context() as mp:
        mp.setattr(m, "_skippable_when_unchanged", lambda v: False)
        for moment in (None, "open", "open", "export", "close", "before_restore"):
            _create(client, doc=doc, auto=True, **({"moment": moment} if moment else {}))
        _create(client, doc=_doc("changed"), auto=True, moment="open")
    got = [(v.get("moment"), v.get("unchanged", False)) for v in _list(client)["versions"]]
    assert got == [
        (None, False),
        ("open", False),  # 上一条只是普通自动检查点：顶替不了
        ("open", True),
        ("export", False),
        ("close", True),
        ("before_restore", True),
        ("open", False),
    ]


@pytest.mark.parametrize(
    ("entry", "kind"),
    [
        ({"auto": False, "name": "投稿前"}, "named"),
        ({"auto": False, "name": "09-27 10:32"}, "manual"),
        ({"auto": False, "name": ""}, "manual"),
        ({"auto": True, "name": "恢复前 10:32"}, "auto"),
    ],
)
def test_legacy_entries_without_the_named_field(client, entry, kind):
    """ADR 0101 之前的条目：用户敲过名字的手动版本认作命名节点，升级不让它变得可裁。"""
    _file().parent.mkdir(parents=True, exist_ok=True)
    legacy = {"id": "v1-1", "ts": 1, "doc": _doc(), **entry}
    _file().write_text(json.dumps({"versions": [legacy]}), encoding="utf-8")
    assert _list(client)["versions"][0]["kind"] == kind


# --------------------------------------------------------------------------- 命名


def test_rename_names_the_node_and_unname_turns_it_back(client):
    v = _create(client, auto=True)
    r = client.patch(f"/api/versions/d1/{v['id']}", json={"name": "投稿前"}).get_json()["version"]
    assert (r["kind"], r["named"], r["name"]) == ("named", True, "投稿前")
    r = client.patch(f"/api/versions/d1/{v['id']}", json={"named": False}).get_json()["version"]
    assert r["named"] is False and r["kind"] == "auto"
    # 名字回到它**自己那一刻**的时间串，不是「现在」
    assert r["name"] == time.strftime("%m-%d %H:%M", time.localtime(v["ts"] / 1000))


def test_an_empty_rename_changes_nothing(client):
    v = _create(client, auto=True)
    r = client.patch(f"/api/versions/d1/{v['id']}", json={"name": "   "}).get_json()["version"]
    assert r["named"] is False and r["name"] == v["name"]


def test_duplicating_a_named_node_keeps_it_named_but_not_its_moment_or_thumb(client):
    v = _create(client, auto=True, moment="export")
    client.put(f"/api/versions/d1/{v['id']}/thumb", data=b"\x89PNGx", content_type="image/png")
    client.patch(f"/api/versions/d1/{v['id']}", json={"name": "投稿前"})
    dup = client.post(f"/api/versions/d1/{v['id']}/duplicate").get_json()["version"]
    assert dup["named"] is True and "moment" not in dup and "thumb" not in dup


# --------------------------------------------------------------------------- 裁剪


def test_named_nodes_are_never_pruned_by_the_count_caps(client, monkeypatch):
    monkeypatch.setattr(m, "VERSION_KEEP_AUTO", 2)
    monkeypatch.setattr(m, "VERSION_KEEP_TOTAL", 3)
    _create(client, name="初稿", named=True)
    for _ in range(8):
        _create(client, auto=True)
    _create(client, name="投稿前", named=True)
    for _ in range(8):
        _create(client)  # 未命名的手动
    kinds = [v["kind"] for v in _list(client)["versions"]]
    assert kinds.count("named") == 2
    # 命名节点**不计入**总数：未命名的正好留到上限
    assert len(kinds) - kinds.count("named") == 3
    assert _names(client)[:1] == ["初稿"]


def test_named_nodes_are_never_dropped_by_the_byte_cap(client, monkeypatch):
    big = len(json.dumps(_doc("n", pad=2000), ensure_ascii=False).encode())
    # 三条命名节点（条目比文档本身略大）正好装得下，再多一条未命名的就不行
    monkeypatch.setattr(m, "VERSION_KEEP_BYTES", int(big * 3.3))
    for i in range(3):
        _create(client, doc=_doc(f"n{i}", pad=2000), name=f"命名{i}", named=True)
    for _ in range(6):
        _create(client, doc=_doc(f"a{_seq}", pad=2000), auto=True)
    kinds = [v["kind"] for v in _list(client)["versions"]]
    assert kinds.count("named") == 3
    # 预算被命名节点占满：未命名的只剩最新一条（「至少留一条」）
    assert kinds.count("auto") == 1


def test_unnaming_is_trimmed_by_the_total_cap_but_the_unnamed_node_stays(client, monkeypatch):
    """取消命名让未命名节点多一条：同一次写入照样按牺牲顺序裁，但不裁交回的那一条。
    它变回手动、又是最旧的一条——不护着的话，裁到手动档时第一个就轮到它。Codex #679。"""
    monkeypatch.setattr(m, "VERSION_KEEP_AUTO", 100)
    monkeypatch.setattr(m, "VERSION_KEEP_TOTAL", 2)
    named = _create(client, name="投稿前", named=True)
    _create(client, auto=True, name="auto-0")
    _create(client, auto=True, moment="open", name="moment-0")
    _create(client, name="manual-0")
    _create(client, name="manual-1")
    resp = client.patch(f"/api/versions/d1/{named['id']}", json={"named": False})
    assert resp.status_code == 200 and resp.get_json()["version"]["kind"] == "manual"
    listed = _list(client)["versions"]
    # 未命名的回到条数上限：普通自动 → 关键时刻 → 最旧的手动（跳过交回的那条）
    assert [v["id"] for v in listed][0] == named["id"]
    assert [v["name"] for v in listed][1:] == ["manual-1"]


def test_unnaming_an_auto_node_is_trimmed_by_the_auto_cap_but_the_node_stays(client, monkeypatch):
    monkeypatch.setattr(m, "VERSION_KEEP_AUTO", 2)
    named = _create(client, auto=True, name="投稿前", named=True)
    _create(client, auto=True, name="auto-0")
    _create(client, auto=True, name="auto-1")
    r = client.patch(f"/api/versions/d1/{named['id']}", json={"named": False}).get_json()
    assert r["version"]["kind"] == "auto"
    listed = _list(client)["versions"]
    assert [v["kind"] for v in listed] == ["auto", "auto"]
    assert [v["id"] for v in listed][0] == named["id"]
    assert "auto-0" not in [v["name"] for v in listed]


def test_turning_a_manual_node_back_into_auto_is_trimmed_by_the_auto_cap(client, monkeypatch):
    """同形状的另一条路：`auto` 开关把手动节点变回普通自动，自动档多一条。"""
    monkeypatch.setattr(m, "VERSION_KEEP_AUTO", 2)
    manual = _create(client, name="manual-0")
    _create(client, auto=True, name="auto-0")
    _create(client, auto=True, name="auto-1")
    assert client.patch(f"/api/versions/d1/{manual['id']}", json={"auto": True}).status_code == 200
    listed = _list(client)["versions"]
    assert [v["name"] for v in listed] == ["manual-0", "auto-1"]


def test_sacrifice_order_is_auto_then_moment_then_manual(client, monkeypatch):
    monkeypatch.setattr(m, "VERSION_KEEP_AUTO", 100)
    monkeypatch.setattr(m, "VERSION_KEEP_TOTAL", 100)
    _create(client, name="manual-0")
    _create(client, auto=True, moment="open", name="moment-0")
    _create(client, auto=True, name="auto-0")
    _create(client, name="newest")
    versions = versionfiles.versions()
    order = [versions[i]["name"] for i in m._sacrifice_order(versions)]
    assert order == ["auto-0", "moment-0", "manual-0"]


def test_named_nodes_are_not_in_the_sacrifice_order_at_all(client):
    _create(client, name="投稿前", named=True)
    _create(client, auto=True)
    versions = versionfiles.versions()
    assert m._sacrifice_order(versions) == []


# --------------------------------------------------------------------------- 字节上限


def test_naming_past_the_byte_cap_is_refused_and_the_file_is_untouched(client, monkeypatch):
    one = len(json.dumps(_doc("n", pad=2000), ensure_ascii=False).encode())
    monkeypatch.setattr(m, "VERSION_KEEP_BYTES", int(one * 2.5))
    _create(client, doc=_doc("n0", pad=2000), name="一", named=True)
    _create(client, doc=_doc("n1", pad=2000), name="二", named=True)
    before = versionfiles.snapshot()
    resp = client.post(
        "/api/versions/d1", json={"doc": _doc("n2", pad=2000), "name": "三", "named": True}
    )
    assert resp.status_code == 409
    body = resp.get_json()
    assert body["code"] == "named_budget_exceeded"
    assert set(body["params"]) == {"used", "limit"}
    assert versionfiles.snapshot() == before  # 写回事务不变式：拒了就零改动


def test_renaming_past_the_byte_cap_is_refused_too(client, monkeypatch):
    one = len(json.dumps(_doc("n", pad=2000), ensure_ascii=False).encode())
    monkeypatch.setattr(m, "VERSION_KEEP_BYTES", int(one * 1.5))
    _create(client, doc=_doc("n0", pad=2000), name="一", named=True)
    v = _create(client, doc=_doc("a0", pad=2000), auto=True)
    before = versionfiles.snapshot()
    resp = client.patch(f"/api/versions/d1/{v['id']}", json={"name": "二"})
    assert resp.status_code == 409 and resp.get_json()["code"] == "named_budget_exceeded"
    assert versionfiles.snapshot() == before


def test_renaming_a_named_node_to_a_longer_name_past_the_cap_is_refused(client, monkeypatch):
    """命名节点之间改名也过预算（Codex #679）：受保护字节变多、超了上限就 409，磁盘零改动。"""
    one = len(json.dumps(_doc("n", pad=2000), ensure_ascii=False).encode())
    a = _create(client, doc=_doc("n0", pad=2000), name="一", named=True)
    # 上限卡在「现在正好装得下」：再长一点就超
    monkeypatch.setattr(m, "VERSION_KEEP_BYTES", int(one * 1.05))
    before = versionfiles.snapshot()
    resp = client.patch(f"/api/versions/d1/{a['id']}", json={"name": "一" * 90})
    assert resp.status_code == 409 and resp.get_json()["code"] == "named_budget_exceeded"
    assert versionfiles.snapshot() == before


def test_renaming_a_named_node_to_a_shorter_name_is_allowed_even_over_the_cap(client, monkeypatch):
    """变少或不变的改动永远放行——那正是超限时腾地方的出口之一。"""
    a = _create(client, doc=_doc("n0", pad=2000), name="很长的名字" * 10, named=True)
    monkeypatch.setattr(m, "VERSION_KEEP_BYTES", 100)  # 早就超了
    resp = client.patch(f"/api/versions/d1/{a['id']}", json={"name": "短"})
    assert resp.status_code == 200 and resp.get_json()["version"]["name"] == "短"


def test_growing_the_description_of_a_named_node_past_the_cap_is_refused(client, monkeypatch):
    one = len(json.dumps(_doc("n", pad=2000), ensure_ascii=False).encode())
    a = _create(client, doc=_doc("n0", pad=2000), name="一", named=True)
    monkeypatch.setattr(m, "VERSION_KEEP_BYTES", int(one * 1.05))
    resp = client.patch(f"/api/versions/d1/{a['id']}", json={"description": "说明" * 500})
    assert resp.status_code == 409 and resp.get_json()["code"] == "named_budget_exceeded"


@pytest.mark.parametrize("how", ["create", "rename"])
def test_names_longer_than_the_limit_are_refused(client, how):
    too_long = "名" * (m.VERSION_NAME_MAX + 1)
    if how == "create":
        resp = client.post(
            "/api/versions/d1", json={"doc": _doc(), "name": too_long, "named": True}
        )
    else:
        v = _create(client, name="原名", named=True)
        resp = client.patch(f"/api/versions/d1/{v['id']}", json={"name": too_long})
    assert resp.status_code == 400
    body = resp.get_json()
    assert body["code"] == "version_name_too_long" and body["params"] == {"max": m.VERSION_NAME_MAX}
    # 正好上限：放行
    ok = "名" * m.VERSION_NAME_MAX
    if how == "create":
        assert (
            client.post(
                "/api/versions/d1", json={"doc": _doc("x"), "name": ok, "named": True}
            ).status_code
            == 200
        )
    else:
        assert client.patch(f"/api/versions/d1/{v['id']}", json={"name": ok}).status_code == 200


def test_duplicating_keeps_the_name_within_the_limit(client):
    v = _create(client, name="名" * m.VERSION_NAME_MAX, named=True)
    dup = client.post(f"/api/versions/d1/{v['id']}/duplicate").get_json()["version"]
    assert len(dup["name"]) <= m.VERSION_NAME_MAX and dup["name"].endswith("副本")


def test_the_name_limit_is_the_same_on_both_sides():
    """节点名字长度上限：后端 `VERSION_NAME_MAX` ↔ 前端 `VERSION_NAME_MAX`（严格同源）。"""
    src = (Path(__file__).resolve().parents[1] / "web/src/lib/api.ts").read_text(encoding="utf-8")
    hit = re.search(r"export const VERSION_NAME_MAX = (\d+)", src)
    assert hit, "api.ts 里找不到 VERSION_NAME_MAX"
    assert int(hit.group(1)) == m.VERSION_NAME_MAX


def test_the_list_reports_when_named_nodes_are_over_the_cap(client, monkeypatch):
    """上限被调小（或旧版本升级上来）时命名节点已经超了：**不删**，列表说出来。"""
    _create(client, doc=_doc("n0", pad=2000), name="一", named=True)
    _create(client, doc=_doc("n1", pad=2000), name="二", named=True)
    assert _list(client)["budget"]["namedOver"] is False
    monkeypatch.setattr(m, "VERSION_KEEP_BYTES", 100)
    _create(client, auto=True)  # 一次写入：裁剪照跑
    listed = _list(client)
    assert [v["kind"] for v in listed["versions"]].count("named") == 2
    budget = listed["budget"]
    assert budget["namedOver"] is True and budget["limit"] == 100
    assert budget["namedBytes"] > 100


def test_removing_names_and_deleting_nodes_are_always_allowed_over_the_cap(client, monkeypatch):
    """超限时的出口必须畅通：删名字、删节点都不许被 409 挡住。"""
    a = _create(client, doc=_doc("n0", pad=2000), name="一", named=True)
    b = _create(client, doc=_doc("n1", pad=2000), name="二", named=True)
    monkeypatch.setattr(m, "VERSION_KEEP_BYTES", 100)
    assert client.patch(f"/api/versions/d1/{a['id']}", json={"named": False}).status_code == 200
    assert client.delete(f"/api/versions/d1/{b['id']}").status_code == 200


# --------------------------------------------------------------------------- 缩略图


def _thumbs_dir(doc_id="d1"):
    return m.VERSIONS_DIR / "thumbs" / doc_id


def test_a_thumbnail_round_trips_and_is_recorded_on_the_node(client):
    v = _create(client, auto=True)
    png = b"\x89PNG\r\n\x1a\nfake"
    r = client.put(f"/api/versions/d1/{v['id']}/thumb", data=png, content_type="image/png")
    assert r.status_code == 200 and r.get_json()["thumb"] == "png"
    got = client.get(f"/api/versions/d1/{v['id']}/thumb")
    assert got.status_code == 200 and got.data == png and got.mimetype == "image/png"
    assert (_thumbs_dir() / f"{v['id']}.png").read_bytes() == png
    assert _list(client)["versions"][0]["thumb"] == "png"


def test_a_node_without_a_thumbnail_is_404_not_an_empty_image(client):
    v = _create(client, auto=True)
    assert client.get(f"/api/versions/d1/{v['id']}/thumb").status_code == 404
    assert "thumb" not in _list(client)["versions"][0]


# 参数化按**大小**，字节在用例里现造：直接拿超限的字节串当参数，pytest 会把整串
# 写进用例 id（26 万字符），Windows 上 PYTEST_CURRENT_TEST 撑爆环境变量上限
# （tests/test_windows_regressions.py::test_no_test_id_can_blow_the_windows_env_var_limit）
@pytest.mark.parametrize(
    ("size", "ctype"),
    [
        (1, "image/jpeg"),
        (0, "image/png"),
        (m.VERSION_THUMB_MAX_BYTES + 1, "image/png"),
    ],
    ids=["wrong_type", "empty", "over_limit"],
)
def test_bad_thumbnails_are_refused(client, size, ctype):
    v = _create(client, auto=True)
    r = client.put(f"/api/versions/d1/{v['id']}/thumb", data=b"x" * size, content_type=ctype)
    assert r.status_code == 400 and r.get_json()["code"] == "version_thumb_invalid"
    assert not _thumbs_dir().exists() or not any(_thumbs_dir().iterdir())


def test_a_thumbnail_for_a_node_that_is_gone_is_not_written(client):
    """拍图与裁剪赛跑：节点已经不在了就 404，图不落盘。"""
    _create(client, auto=True)
    r = client.put("/api/versions/d1/vdead-1/thumb", data=b"png", content_type="image/png")
    assert r.status_code == 404
    assert not _thumbs_dir().exists() or not any(_thumbs_dir().iterdir())


def test_the_thumbnail_is_deleted_with_its_node(client):
    v = _create(client, auto=True)
    keep = _create(client, auto=True)
    for x in (v, keep):
        client.put(f"/api/versions/d1/{x['id']}/thumb", data=b"png", content_type="image/png")
    assert client.delete(f"/api/versions/d1/{v['id']}").status_code == 200
    assert sorted(p.name for p in _thumbs_dir().iterdir()) == [f"{keep['id']}.png"]


def test_the_thumbnail_is_pruned_with_its_node(client, monkeypatch):
    monkeypatch.setattr(m, "VERSION_KEEP_AUTO", 2)
    first = _create(client, auto=True)
    client.put(f"/api/versions/d1/{first['id']}/thumb", data=b"png", content_type="image/png")
    for _ in range(3):
        _create(client, auto=True)
    ids = {v["id"] for v in _list(client)["versions"]}
    assert first["id"] not in ids
    assert not (_thumbs_dir() / f"{first['id']}.png").exists()


def test_switching_thumbnail_format_leaves_one_file(client):
    v = _create(client, auto=True)
    client.put(f"/api/versions/d1/{v['id']}/thumb", data=b"png", content_type="image/png")
    client.put(f"/api/versions/d1/{v['id']}/thumb", data=b"webp", content_type="image/webp")
    assert sorted(p.name for p in _thumbs_dir().iterdir()) == [f"{v['id']}.webp"]


def test_orphan_thumbnails_are_swept_on_the_next_write_and_strangers_are_left_alone(client):
    v = _create(client, auto=True)
    _thumbs_dir().mkdir(parents=True)
    (_thumbs_dir() / "vdead-1.png").write_bytes(b"orphan")  # 进程死在删图之前留下的
    (_thumbs_dir() / "notes.txt").write_bytes(b"not ours")  # 不是我们起的名字：不碰
    client.put(f"/api/versions/d1/{v['id']}/thumb", data=b"png", content_type="image/png")
    assert sorted(p.name for p in _thumbs_dir().iterdir()) == sorted(
        [f"{v['id']}.png", "notes.txt"]
    )


class _CountingStream(io.RawIOBase):
    """chunked 上传的替身：总共 `total` 字节、每次最多给 `step` 字节（短读），记下被读走多少。"""

    def __init__(self, total: int, step: int = 4096):
        self.total, self.step, self.read_bytes = total, step, 0

    def readable(self):
        return True

    def readinto(self, buf):
        n = min(len(buf), self.step, self.total - self.read_bytes)
        buf[:n] = b"p" * n
        self.read_bytes += n
        return n


def _put_chunked(client, vid, stream):
    """没有 Content-Length 的 PUT（chunked）：werkzeug 按 `wsgi.input_terminated` 原样交出流。"""
    resp = client.put(
        f"/api/versions/d1/{vid}/thumb",
        content_type="image/png",
        headers={"Transfer-Encoding": "chunked"},
        environ_overrides={
            "wsgi.input": stream,
            "wsgi.input_terminated": True,
            "CONTENT_LENGTH": "",
        },
    )
    assert resp.request.content_length is None  # 判据真的量到了「没有 Content-Length」这一种
    return resp


def test_an_oversized_chunked_thumbnail_is_refused_without_reading_it_all(client):
    """上限卡在读取本身（Codex #679）：没有 Content-Length 的超限流，读到上限 + 1 就停、拒收。"""
    v = _create(client, auto=True)
    stream = _CountingStream(m.VERSION_THUMB_MAX_BYTES * 8)
    resp = _put_chunked(client, v["id"], stream)
    assert resp.status_code == 400 and resp.get_json()["code"] == "version_thumb_invalid"
    assert stream.read_bytes <= m.VERSION_THUMB_MAX_BYTES + 1
    assert not _thumbs_dir().exists() or not any(_thumbs_dir().iterdir())


def test_a_chunked_thumbnail_exactly_at_the_limit_is_accepted_whole(client):
    """刚好上限：收下，而且是**完整**的（流每次只给一小段，也要读到底）。"""
    v = _create(client, auto=True)
    stream = _CountingStream(m.VERSION_THUMB_MAX_BYTES, step=1000)
    resp = _put_chunked(client, v["id"], stream)
    assert resp.status_code == 200, resp.get_json()
    assert (_thumbs_dir() / f"{v['id']}.png").stat().st_size == m.VERSION_THUMB_MAX_BYTES


def _break_thumb_listing(monkeypatch):
    """缩略图目录在、却列不出来（瞬时的文件系统错误 / 没有读权限）。"""
    real = Path.iterdir

    def iterdir(self):
        if self.parent.name == "thumbs":
            raise PermissionError(13, "Permission denied", str(self))
        return real(self)

    monkeypatch.setattr(Path, "iterdir", iterdir)


@pytest.mark.parametrize("op", ["create", "rename", "delete"])
def test_a_thumbnail_folder_that_cannot_be_listed_does_not_fail_a_committed_write(
    client, monkeypatch, caplog, op
):
    """清孤儿图是时间线 JSON 原子提交**之后**的尽力清理：列不出目录只记日志。回 500 的话
    操作其实已经成功，前端一重试就多一个节点（Codex #679）。"""
    keep = _create(client, auto=True)
    gone = _create(client, name="待删")
    client.put(f"/api/versions/d1/{keep['id']}/thumb", data=b"png", content_type="image/png")
    before = [v["id"] for v in _list(client)["versions"]]
    _break_thumb_listing(monkeypatch)
    with caplog.at_level("WARNING"):
        if op == "create":
            resp = client.post("/api/versions/d1", json={"doc": _doc("新的"), "name": "新"})
        elif op == "rename":
            resp = client.patch(f"/api/versions/d1/{keep['id']}", json={"name": "投稿前"})
        else:
            resp = client.delete(f"/api/versions/d1/{gone['id']}")
    assert resp.status_code == 200, resp.get_json()
    after = _list(client)["versions"]
    ids = [v["id"] for v in after]
    if op == "create":
        # 只落一次：多出来的恰好是交回的那一个
        assert ids[:-1] == before and ids[-1] == resp.get_json()["version"]["id"]
    elif op == "rename":
        assert ids == before and after[0]["name"] == "投稿前"
    else:
        assert ids == [keep["id"]]
    assert "列不出来" in caplog.text


def test_switching_format_keeps_the_old_thumbnail_when_the_new_write_fails(client, monkeypatch):
    """换格式时先原子写新图：写不进去就回失败，而旧图原样还在（Codex #679）——先删后写的
    话，写失败时旧图已经没了，接口却说「什么都没换」。"""
    v = _create(client, auto=True)
    client.put(f"/api/versions/d1/{v['id']}/thumb", data=b"webp-old", content_type="image/webp")

    def fail(path, data, *a, **kw):
        raise OSError(28, "No space left on device", str(path))

    monkeypatch.setattr(m.engine_atomicio, "write_bytes", fail)
    resp = client.put(
        f"/api/versions/d1/{v['id']}/thumb", data=b"png-new", content_type="image/png"
    )
    assert resp.status_code == 500
    assert sorted(p.name for p in _thumbs_dir().iterdir()) == [f"{v['id']}.webp"]
    got = client.get(f"/api/versions/d1/{v['id']}/thumb")
    assert got.status_code == 200 and got.data == b"webp-old"


def test_switching_format_deletes_the_old_one_after_the_new_write(client):
    v = _create(client, auto=True)
    client.put(f"/api/versions/d1/{v['id']}/thumb", data=b"webp-old", content_type="image/webp")
    resp = client.put(
        f"/api/versions/d1/{v['id']}/thumb", data=b"png-new", content_type="image/png"
    )
    assert resp.status_code == 200
    assert sorted(p.name for p in _thumbs_dir().iterdir()) == [f"{v['id']}.png"]
    assert client.get(f"/api/versions/d1/{v['id']}/thumb").data == b"png-new"


def test_an_undeletable_old_format_does_not_fail_the_switch_and_the_new_one_wins(
    client, monkeypatch
):
    """写成之后删旧图是尽力清理：删不掉只记日志、响应照常成功；两张同时在时取较新的
    那张——刚写上的新图，而不是按格式先后被先认出来的旧 webp。"""
    v = _create(client, auto=True)
    client.put(f"/api/versions/d1/{v['id']}/thumb", data=b"webp-old", content_type="image/webp")
    old = _thumbs_dir() / f"{v['id']}.webp"
    os.utime(old, ns=(1_000_000_000, 1_000_000_000))  # 旧图确实更旧（与文件系统的时钟粒度无关）
    real = Path.unlink

    def unlink(self, *a, **kw):
        if self.name == f"{v['id']}.webp":
            raise PermissionError(13, "Permission denied", str(self))
        return real(self, *a, **kw)

    monkeypatch.setattr(Path, "unlink", unlink)
    resp = client.put(
        f"/api/versions/d1/{v['id']}/thumb", data=b"png-new", content_type="image/png"
    )
    assert resp.status_code == 200 and resp.get_json()["thumb"] == "png"
    assert sorted(p.name for p in _thumbs_dir().iterdir()) == sorted(
        [f"{v['id']}.png", f"{v['id']}.webp"]
    )
    assert client.get(f"/api/versions/d1/{v['id']}/thumb").data == b"png-new"
    listed = next(x for x in _list(client)["versions"] if x["id"] == v["id"])
    assert listed["thumb"] == "png"


def test_thumbnails_of_one_layout_do_not_touch_another(client):
    a = _create(client, "d1", auto=True)
    b = _create(client, "d2", auto=True)
    client.put(f"/api/versions/d1/{a['id']}/thumb", data=b"a", content_type="image/png")
    client.put(f"/api/versions/d2/{b['id']}/thumb", data=b"b", content_type="image/png")
    client.delete(f"/api/versions/d1/{a['id']}")
    assert (_thumbs_dir("d2") / f"{b['id']}.png").read_bytes() == b"b"


# --------------------------------------------------------------------------- 并发


def test_concurrent_writers_do_not_lose_named_nodes(client):
    """自动检查点、命名、拍图同时进来：锁把「读 → 改 → 整写」串起来，一条都不丢。"""
    errors: list = []

    def worker(k: int):
        c = m.app.test_client()
        try:
            for j in range(5):
                body = {"doc": _doc(f"w{k}-{j}"), "auto": j % 2 == 0}
                if j == 4:
                    body.update(name=f"命名{k}", named=True)
                r = c.post("/api/versions/d1", json=body)
                assert r.status_code == 200, r.get_json()
                vid = r.get_json()["version"]["id"]
                r = c.put(f"/api/versions/d1/{vid}/thumb", data=b"p", content_type="image/png")
                assert r.status_code in (200, 404), r.get_json()
        except Exception as exc:  # noqa: BLE001 —— 线程里的断言要带回主线程
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(k,)) for k in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors, errors
    listed = _list(client)["versions"]
    assert sorted(v["name"] for v in listed if v["named"]) == [f"命名{k}" for k in range(6)]
    assert len(listed) == 30
    # 文件仍是一份合法的时间线，每张图都有主人
    ids = {v["id"] for v in versionfiles.versions()}
    assert {p.stem for p in _thumbs_dir().iterdir()} <= ids


# --------------------------------------------------------------------------- 同源对


def test_key_moments_are_the_same_closed_set_on_both_sides():
    """关键时刻闭集：后端 `VERSION_MOMENTS` ↔ 前端 `LAYOUT_MOMENTS`（顺序无关、集合相等）。

    前端多一个，那个时刻的每一次打点都 400、静默不见；后端多一个，界面上没有它的标记。
    """
    src = (Path(__file__).resolve().parents[1] / "web/src/lib/api.ts").read_text(encoding="utf-8")
    hit = re.search(r"export const LAYOUT_MOMENTS = (\[[^\]]*\]) as const", src)
    assert hit, "api.ts 里找不到 LAYOUT_MOMENTS 的字面量"
    front = ast.literal_eval(hit.group(1))
    assert len(front) == len(set(front))
    assert set(front) == set(m.VERSION_MOMENTS)


# ------------------------------------------- 缩略图只拍内容区域（`?box=`，beta 0.19.3b4 反馈）


def test_a_cropped_thumbnail_records_its_box_and_the_list_reports_it(client):
    v = _create(client, auto=True)
    r = client.put(
        f"/api/versions/d1/{v['id']}/thumb?box=70.5,20,80,45.25",
        data=b"png",
        content_type="image/png",
    )
    assert r.status_code == 200
    got = _list(client)["versions"][0]
    assert got["thumb"] == "png"
    assert got["thumbBox"] == {"x": 70.5, "y": 20.0, "w": 80.0, "h": 45.25}


def test_a_whole_page_thumbnail_drops_the_old_box(client):
    """重拍成整页图（不带 box）：旧框必须一起走，不然整页图会按旧框裁。"""
    v = _create(client, auto=True)
    client.put(
        f"/api/versions/d1/{v['id']}/thumb?box=1,2,3,4", data=b"png", content_type="image/png"
    )
    client.put(f"/api/versions/d1/{v['id']}/thumb", data=b"webp", content_type="image/webp")
    got = _list(client)["versions"][0]
    assert got["thumb"] == "webp" and "thumbBox" not in got
    assert sorted(p.name for p in _thumbs_dir().iterdir()) == [f"{v['id']}.webp"]


@pytest.mark.parametrize(
    "box",
    ["1,2,3", "1,2,3,0", "1,2,-3,4", "a,b,c,d", "nan,1,2,3", "1,2,inf,4", "1,2,3,4,5", "1,2,3,1e9"],
)
def test_bad_thumbnail_boxes_are_refused_and_nothing_is_written(client, box):
    v = _create(client, auto=True)
    r = client.put(
        f"/api/versions/d1/{v['id']}/thumb?box={box}", data=b"png", content_type="image/png"
    )
    assert r.status_code == 400 and r.get_json()["code"] == "version_thumb_invalid"
    assert not _thumbs_dir().exists() or not any(_thumbs_dir().iterdir())


def test_the_box_goes_with_its_node(client):
    v = _create(client, auto=True)
    keep = _create(client, auto=True)
    for x in (v, keep):
        client.put(
            f"/api/versions/d1/{x['id']}/thumb?box=1,2,3,4", data=b"png", content_type="image/png"
        )
    assert client.delete(f"/api/versions/d1/{v['id']}").status_code == 200
    assert sorted(p.name for p in _thumbs_dir().iterdir()) == [
        f"{keep['id']}.box",
        f"{keep['id']}.png",
    ]


def test_an_unreadable_box_file_falls_back_to_whole_page(client):
    v = _create(client, auto=True)
    client.put(
        f"/api/versions/d1/{v['id']}/thumb?box=1,2,3,4", data=b"png", content_type="image/png"
    )
    (_thumbs_dir() / f"{v['id']}.box").write_text("{not json", encoding="utf-8")
    got = _list(client)["versions"][0]
    assert got["thumb"] == "png" and "thumbBox" not in got


def test_when_the_box_cannot_be_written_the_new_image_is_withdrawn(client, monkeypatch):
    """图写上了、框写不上：宁可没有缩略图，也不让局部图按整页摆。"""
    v = _create(client, auto=True)
    real = m.engine_atomicio.write_bytes

    def flaky(path, data, *a, **kw):
        if str(path).endswith(".box"):
            raise OSError("disk full")
        return real(path, data, *a, **kw)

    monkeypatch.setattr(m.engine_atomicio, "write_bytes", flaky)
    r = client.put(
        f"/api/versions/d1/{v['id']}/thumb?box=1,2,3,4", data=b"png", content_type="image/png"
    )
    assert r.status_code == 500 and r.get_json()["code"] == "version_thumb_write_failed"
    assert "thumb" not in _list(client)["versions"][0]


# --------------------------------------------------- 项目文档节点（schema 3 / 4）


@pytest.mark.parametrize("schema", [3, 4])
def test_project_document_node_round_trips_with_all_canvases(client, schema):
    """版本链存的是整份项目文档：读回来逐字段不变，元信息说得出它是 schema 3 / 4。"""
    doc = _project_doc(schema)
    created = _create(client, doc=doc, auto=True, canvasId="c2", canvasName="Figure 2")

    got = client.get(f"/api/versions/d1/{created['id']}").get_json()
    assert got["doc"] == doc
    assert got["doc"]["canvases"] == doc["canvases"]
    assert created["schema"] == schema
    assert created["canvasId"] == "c2"

    meta = _list(client)["versions"][0]
    assert meta["schema"] == schema
    # 列表元信息仍带节点记录的画布身份（时间线按画布分组 / 预览靠它取一张）
    assert meta["canvasId"] == "c2"

    # 读回来的正文保留原 schema：不因为正文里没有 chart 就把版本降成 3
    assert client.get(f"/api/versions/d1/{created['id']}").get_json()["doc"]["schema"] == schema


def test_single_canvas_node_still_reports_schema_2(client):
    """既有单画布节点的判据不变：schema 2、只带一张画布的字段。"""
    created = _create(client, doc=_doc("单画布"), auto=True, canvasId="c1")
    got = client.get(f"/api/versions/d1/{created['id']}").get_json()
    assert created["schema"] == 2
    assert got["doc"]["schema"] == 2
    assert "canvases" not in got["doc"]
    assert [v["schema"] for v in _list(client)["versions"]] == [2]
