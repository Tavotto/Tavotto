"""项目系统：用户配置、无项目守卫、打开/切换/最近列表/目录浏览/项目设置。"""

import json
from pathlib import Path

import pymupdf
import pytest
from werkzeug.exceptions import NotFound

from tavotto import app as m
from tavotto.engine import (
    config as engine_config,
    pool as engine_pool,
    project_watch as engine_watch,
    registry as engine_registry,
)


@pytest.fixture
def client(monkeypatch):
    m.app.config["TESTING"] = True
    m.reset_projects()  # 测试间互不污染：进来就是「一个项目都没开」
    yield m.app.test_client()
    m.reset_projects()
    engine_watch.stop()


def _make_figs(tmp_path, name="figs"):
    figs = tmp_path / name
    figs.mkdir()
    doc = pymupdf.open()
    doc.new_page(width=100, height=50)
    doc.save(figs / "p1.pdf")
    doc.close()
    return figs


class _FakeCtx:
    """watcher 只要 ctx 的三样东西：path / id / registry。"""

    def __init__(self, path):
        self.path = Path(path)
        self.id = self.path.name
        self.registry = engine_registry.Registry()


def _fake_ctx(path):
    return _FakeCtx(path)


# ---------------- engine/config.py ------------------------------------------


def test_config_defaults_when_missing():
    assert engine_config.load() == {
        "recent_projects": [],
        "pinned_projects": [],
        "projects": {},
        "ai": {},
        "updates": {},
        "worker": {},
        "telemetry": {},
    }


def test_config_corrupted_file_falls_back():
    engine_config.config_dir().mkdir(parents=True, exist_ok=True)
    engine_config.config_path().write_text("{not json", encoding="utf-8")
    assert engine_config.load()["recent_projects"] == []


def test_recent_ordering_and_remove(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    engine_config.touch_recent(str(a))
    engine_config.touch_recent(str(b))
    assert [e["path"] for e in engine_config.recent_projects()] == [str(b), str(a)]
    engine_config.touch_recent(str(a))  # 重开提到首位，不重复
    assert [e["path"] for e in engine_config.recent_projects()] == [str(a), str(b)]
    assert engine_config.remove_recent(str(b)) is True
    assert engine_config.remove_recent(str(b)) is False
    assert [e["path"] for e in engine_config.recent_projects()] == [str(a)]


def _pins():
    return [e["path"] for e in engine_config.pinned_projects()]


def test_pinned_ops_by_identity_and_names(tmp_path):
    """add 追加、重复 add 不变；名字沿用最近列表里的，没有就用目录名；remove 幂等。"""
    a, b = tmp_path / "a", tmp_path / "b"
    engine_config.touch_recent(str(a), name="Paper A")
    engine_config.edit_pinned("add", str(b))
    stored = engine_config.edit_pinned("add", str(a))
    engine_config.edit_pinned("add", str(b))
    assert [(e["path"], e["name"]) for e in stored] == [(str(b), "b"), (str(a), "Paper A")]
    assert _pins() == [str(b), str(a)]
    engine_config.edit_pinned("remove", str(tmp_path / "never"))
    engine_config.edit_pinned("remove", str(b))
    assert _pins() == [str(a)]


def test_pinned_two_stale_writers_both_land(tmp_path):
    """两个标签页各自只见过旧列表：A 加 X、B 加 Y——都按操作落在最新那份上，谁也不盖谁
    （整张替换时 B 的 [old, Y] 会把 X 抹掉；Codex #550）。"""
    old, x, y = (str(tmp_path / n) for n in ("old", "x", "y"))
    engine_config.edit_pinned("add", old)
    engine_config.edit_pinned("add", x)  # 标签页 A
    engine_config.edit_pinned("add", y)  # 标签页 B（它的界面还是 [old]）
    assert _pins() == [old, x, y]


def test_pinned_moves_resolve_by_path_at_execution(tmp_path):
    """连点两次「A 下移」：按路径执行 → A 走到末尾；按下标排队的话第二次会把 B 挪回去。
    前面排着的 remove 挪动了下标，后面的 move 仍然作用在它点名的那一条上。"""
    a, b, c, d = (str(tmp_path / n) for n in "abcd")
    for p in (a, b, c):
        engine_config.edit_pinned("add", p)
    engine_config.edit_pinned("move", a, delta=1)
    engine_config.edit_pinned("move", a, delta=1)
    assert _pins() == [b, c, a]
    engine_config.edit_pinned("move", a, delta=5)  # 夹在末尾
    assert _pins() == [b, c, a]
    engine_config.edit_pinned("add", d)
    engine_config.edit_pinned("remove", b)
    engine_config.edit_pinned("move", d, to_path=c)  # 拖到 c 此刻的位置
    assert _pins() == [d, c, a]
    engine_config.edit_pinned("move", str(tmp_path / "gone"), delta=-1)  # 不在列表里 = 不动
    engine_config.edit_pinned("move", a, to_path=str(tmp_path / "gone"))
    assert _pins() == [d, c, a]


def test_pinned_full_says_so(client, tmp_path, monkeypatch):
    """满了还要加：409 + `pinned_full`（带上限），配置不变——不回 200 假装加上了。"""
    monkeypatch.setattr(engine_config, "PINNED_KEEP", 2)
    for n in ("a", "b"):
        engine_config.edit_pinned("add", str(tmp_path / n))
    resp = client.post("/api/projects/pinned", json={"op": "add", "path": str(tmp_path / "c")})
    assert resp.status_code == 409
    body = resp.get_json()
    assert body["code"] == "pinned_full" and body["params"] == {"max": 2}
    assert _pins() == [str(tmp_path / "a"), str(tmp_path / "b")]
    # 已在列表里的再 add 仍然是「什么都不做」，不因为满了就报错
    assert (
        client.post(
            "/api/projects/pinned", json={"op": "add", "path": str(tmp_path / "a")}
        ).status_code
        == 200
    )


def test_pinned_survives_other_config_writes(tmp_path):
    """load() 是白名单：漏收 `pinned_projects` 的话，下一次任何 save() 都会把收藏抹掉。"""
    a = tmp_path / "a"
    engine_config.edit_pinned("add", str(a))
    engine_config.touch_recent(str(tmp_path / "other"))
    engine_config.remove_recent(str(a))  # 从最近列表移除 ≠ 取消收藏
    assert _pins() == [str(a)]


def test_pinned_endpoint_roundtrip(client, tmp_path):
    figs = _make_figs(tmp_path)
    gone = tmp_path / "gone"
    for p in (gone, figs):
        resp = client.post("/api/projects/pinned", json={"op": "add", "path": str(p)})
        assert resp.status_code == 200
    assert [e["path"] for e in resp.get_json()["pinned"]] == [str(gone), str(figs)]
    listed = client.get("/api/projects/recent").get_json()
    assert [(e["path"], e["exists"]) for e in listed["pinned"]] == [
        (str(gone), False),
        (str(figs), True),
    ]
    assert not gone.exists()  # 收藏不创建目录
    resp = client.post("/api/projects/pinned", json={"op": "move", "path": str(figs), "delta": -1})
    assert [e["path"] for e in resp.get_json()["pinned"]] == [str(figs), str(gone)]
    for bad in (
        {},
        {"op": "replace", "path": "x"},
        {"op": "add", "path": " "},
        {"op": "add", "path": "x", "delta": 1},
        {"op": "move", "path": "x"},
        {"op": "move", "path": "x", "delta": 0},
        {"op": "move", "path": "x", "delta": True},
        {"op": "move", "path": "x", "delta": 1, "to_path": "y"},
        {"paths": [str(figs)]},  # 老的整张替换形状：不再接受
    ):
        r = client.post("/api/projects/pinned", json=bad)
        assert r.status_code == 400 and r.get_json()["code"] == "bad_request", bad
    assert _pins() == [str(figs), str(gone)]  # 坏请求不改配置


def test_project_lists_read_open_projects_under_the_lock(client, tmp_path, monkeypatch):
    """两份列表的条目要读「哪些项目开着」：必须在 `_PROJECT_LOCK` 里取快照。别的标签页同时
    开 / 关项目会改 PROJECTS，不持锁的遍历会抛 RuntimeError；收藏端点走到那里时配置已经
    写了，500 会让界面按失败保留旧列表。判据不靠线程赛跑：遍历时锁没被持有就当场红。"""

    class GuardedProjects(dict):
        def values(self):
            assert m._PROJECT_LOCK.locked(), "遍历 PROJECTS 时没持 _PROJECT_LOCK"
            return super().values()

    figs = _make_figs(tmp_path)
    m.open_project(str(figs))
    monkeypatch.setattr(m, "PROJECTS", GuardedProjects(m.PROJECTS))
    assert client.get("/api/projects/recent").status_code == 200
    resp = client.post("/api/projects/pinned", json={"op": "add", "path": str(figs)})
    assert resp.status_code == 200
    assert resp.get_json()["pinned"][0]["opened"] is True  # 快照确实读到了开着的项目


def test_pinned_op_with_stale_project_changes_nothing(client, tmp_path):
    """标签页的 pj 失效（项目已关 / 后端重启）：409，而且配置**一个字都没改**——
    先写后校验的话，界面按失败保留旧列表，重开后那次「失败」的收藏又冒出来。"""
    engine_config.edit_pinned("add", str(tmp_path / "keep"))
    resp = client.post(
        "/api/projects/pinned",
        json={"op": "add", "path": str(tmp_path / "other")},
        headers={"X-Tavotto-Project": "no-such-project"},
    )
    assert resp.status_code == 409
    assert _pins() == [str(tmp_path / "keep")]


def test_project_settings_roundtrip(tmp_path):
    p = str(tmp_path / "proj")
    assert engine_config.project_settings(p) == {}
    merged = engine_config.set_project_settings(p, {"allow_write_back": False})
    assert merged == {"allow_write_back": False}
    # None = 清除
    merged = engine_config.set_project_settings(p, {"allow_write_back": None})
    assert merged == {}


# ---------------- 无项目守卫 -------------------------------------------------


def test_endpoints_409_without_project(client, monkeypatch):
    m.reset_projects()
    for path in ("/api/panels", "/api/render?id=x.pdf&w=200"):
        resp = client.get(path)
        assert resp.status_code == 409, path
        assert resp.get_json()["code"] == "no_project"
    assert client.get("/api/project").get_json() == {"open": False}


# ---------------- 打开 / 切换 / 最近 ------------------------------------------


def test_open_project_and_recent(client, tmp_path, monkeypatch):
    figs = _make_figs(tmp_path)
    resp = client.post("/api/projects/open", json={"path": str(figs)})
    body = resp.get_json()
    assert resp.status_code == 200, body
    assert body["open"] is True and body["figures_dir"] == str(figs)
    # 无注册表的目录自动起草
    assert (figs / "tavotto_registry.json").exists()
    # 面板能列出来
    panels = client.get("/api/panels").get_json()["panels"]
    assert [p["id"] for p in panels] == ["p1.pdf"]
    # 进入最近列表且标记 current
    recent = client.get("/api/projects/recent").get_json()["recent"]
    assert recent[0]["path"] == str(figs)
    assert recent[0]["current"] is True and recent[0]["exists"] is True


def test_status_says_where_documents_are_saved(client, tmp_path):
    """「另存为」把文档写到哪，由后端说（审计 T04）。

    界面要在另存那一屏回答「位置」。让它自己拼 `<项目>/tavottofile` 就是把
    `project_layout_dir()` 抄成第二份——而那个函数还有「未打开项目退回数据
    目录」这条分支，抄不过去。所以这里守两件事：字段在，且它与真正的落盘
    目录**是同一个**（不是一个长得像的字符串）。
    """
    figs = _make_figs(tmp_path)
    body = client.post("/api/projects/open", json={"path": str(figs)}).get_json()
    assert body["document_dir"] == str(m.project_layout_dir())
    # 真的存一份进去，落点就在它说的那个目录里
    doc = {"schema": 2, "name": "x", "page": {"w": 100, "h": 50}, "objects": [], "guides": []}
    assert client.post("/api/layouts/Fig%201", json=doc).status_code == 200
    assert (Path(body["document_dir"]) / "Fig_1.json").exists()


def test_status_reports_the_real_home_dir(client, tmp_path):
    """界面缩写 `~` 用后端说的真实家目录，不靠路径形状猜（/Users/Shared 不是谁的家）。"""
    figs = _make_figs(tmp_path)
    body = client.post("/api/projects/open", json={"path": str(figs)}).get_json()
    assert body["home_dir"] == str(Path.home())


def test_open_missing_dir_keeps_current(client, tmp_path, monkeypatch):
    figs = _make_figs(tmp_path)
    m.open_project(str(figs))
    resp = client.post("/api/projects/open", json={"path": str(tmp_path / "nope")})
    assert resp.status_code == 400
    assert m.default_project_path() == figs  # 当前项目不变


@pytest.mark.parametrize("arrival", ["manual", "legacy", "publish", "corrupt", "denied"])
def test_first_open_keeps_a_registry_created_during_discovery(
    client, tmp_path, monkeypatch, arrival
):
    """暂停在草稿完成或最后写入处，让另一方先发布。静态结果不能抢走用户的图。"""
    figs = _make_figs(tmp_path)
    (figs / "auto.py").write_text('fig.savefig("p1.pdf")\n', encoding="utf-8")
    target = engine_registry.registry_path(figs)
    winner = figs / engine_registry.LEGACY_REGISTRY_NAME if arrival == "legacy" else target
    original = b'{"scripts":{"keep.py":{"stems":["p1","other"],"notes":"manual"}}}'
    if arrival == "corrupt":
        original = b'{"scripts":'
    build = m.engine_discover.build_draft
    publish = m.engine_atomicio._publish_if_absent
    inserted = []

    def inject():
        if not inserted:
            with winner.open("xb") as f:
                f.write(original)
            inserted.append(True)

    def pause_after_scan(path, **kwargs):
        result = build(path, **kwargs)
        if path == figs:
            assert result[0]["scripts"]["auto.py"]["stems"] == ["p1"]
            if arrival != "publish":
                inject()
        return result

    def pause_before_publish(src, dest, **kwargs):
        if dest == target and arrival == "publish":
            # 确认正要发布的是本次完整草稿，再让另一个写者抢先落盘。
            assert json.loads(src.read_bytes())["scripts"]["auto.py"]["stems"] == ["p1"]
            inject()
        return publish(src, dest, **kwargs)

    if arrival == "denied":
        # 写入被拒后再次确认已有文件也读不了，不许把这当成没有注册表的只读目录。
        access = m.os.access
        read = Path.read_text

        def denied_read(path, *args, **kwargs):
            if path == winner:
                raise PermissionError("locked")
            return read(path, *args, **kwargs)

        monkeypatch.setattr(Path, "read_text", denied_read)
        monkeypatch.setattr(m.os, "access", lambda p, mode: p != figs and access(p, mode))

    monkeypatch.setattr(m.engine_discover, "build_draft", pause_after_scan)
    monkeypatch.setattr(m.engine_atomicio, "_publish_if_absent", pause_before_publish)
    response = client.post("/api/projects/open", json={"path": str(figs)})
    assert inserted
    assert winner.read_bytes() == original
    assert engine_registry.existing_registry_path(figs) == winner
    assert not m.engine_discover.runconfig.discovered_stems(figs, "auto.py")
    if arrival in {"corrupt", "denied"}:
        assert response.status_code == 400
        assert response.get_json()["code"] == "open_project_failed"
        assert m.default_project_path() is None
    else:
        assert response.status_code == 200
        assert response.get_json()["drafted"] is False
        scripts = client.get("/api/registry").get_json()["scripts"]
        assert set(scripts) == {"keep.py"}
        assert scripts["keep.py"]["notes"] == "manual"
        assert scripts["keep.py"]["stems"] == ["p1", "other"]


def test_open_does_not_redraft_a_temporarily_unreadable_registry(client, tmp_path, monkeypatch):
    current = _make_figs(tmp_path, "current")
    m.open_project(str(current))
    other = _make_figs(tmp_path, "other")
    path = engine_registry.registry_path(other)
    original = b'{"scripts":{"old.py":{"stems":["p1"],"notes":"manual"}}}'
    path.write_bytes(original)
    read = Path.read_text

    def denied(p, *args, **kwargs):
        if p == path:
            raise PermissionError("denied")
        return read(p, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", denied)
    response = client.post("/api/projects/open", json={"path": str(other)})
    assert path.read_bytes() == original
    assert response.status_code == 400
    assert response.get_json()["code"] == "open_project_failed"
    assert m.default_project_path() == current


def test_create_project(client, tmp_path):
    target = tmp_path / "new_proj"
    resp = client.post("/api/projects/open", json={"path": str(target), "create": True})
    assert resp.status_code == 200
    assert target.is_dir()
    assert resp.get_json()["open"] is True


def test_create_rejects_traversal_and_keeps_the_parent_untouched(client, tmp_path):
    """`create=true` 的路径里出现 `..` 一律拒（评审 #299-2）。

    界面挡住了不是安全边界：桌面新建流程把「用户选的上级目录」与「用户输入的
    名字」拼成一条路径发过来，`mkdir(parents=True, exist_ok=True)` 会把 `..`
    解析掉——落点跑到对话框上写着的目录**之外**，而且 `exist_ok=True` 让一个
    **已经存在**的上级目录被当成新项目初始化，用户看不出发生过什么。

    所以判据不只看状态码：还要证明那个上级目录**没有**被打开成项目。
    """
    parent = tmp_path / "parent"
    (parent / "chosen").mkdir(parents=True)
    resp = client.post(
        "/api/projects/open", json={"path": str(parent / "chosen" / ".."), "create": True}
    )
    assert resp.status_code == 400
    body = resp.get_json()
    assert body["code"] == "unsafe_project_name"
    assert body["params"]["name"] == ".."
    assert m.default_project_path() != parent  # 上级目录没被当成项目打开


def test_create_rejects_a_leaf_that_is_not_a_legal_folder_name(client, tmp_path):
    """末位分量走 `exportreq.check_filename`（路径分量合法性的唯一权威）。"""
    resp = client.post("/api/projects/open", json={"path": str(tmp_path / "CON"), "create": True})
    assert resp.status_code == 400
    assert resp.get_json()["code"] == "unsafe_project_name"
    assert not (tmp_path / "CON").exists()  # 拒了就一个字节都别写


def test_create_judges_the_leaf_the_user_actually_typed(client, tmp_path):
    """两侧判据必须用**同一把尺子**，谁的内建函数都不许先碰那个串。

    端点开头对整条路径做 `raw.strip()`。Python 的 `str.strip()` 与 JavaScript
    的 `String.trim()` 认的空白字符集不一样——`\x1c`–`\x1f` 只有 Python 认，
    `\ufeff` 只有 JS 认。先 strip 再判的话，`parent/figs\x1c` 在前端是
    `control_char`（拒），到后端被 strip 成 `figs` 建了出来：同一个输入，两侧
    两个答案，而这正是「界面挡住了」被当成安全边界时最容易漏掉的一格。

    所以末位分量取自没被 strip 过的原串，合法性交给 `exportreq.check_filename`
    ——它自己带一份写死的空白集合，两侧同源。
    """
    hidden = tmp_path / "figs\x1c"
    resp = client.post("/api/projects/open", json={"path": str(hidden), "create": True})
    assert resp.status_code == 400, "只有 Python 的 strip 认的那种空白被吃掉了"
    assert resp.get_json()["code"] == "unsafe_project_name"
    assert not (tmp_path / "figs").exists()  # 也没有被 strip 成一个「差不多」的名字

    # 另一个方向：只有 JS 的 trim 认的那种（strip 留得住），同样拒
    bom = tmp_path / "figs\ufeff"
    resp = client.post("/api/projects/open", json={"path": str(bom), "create": True})
    assert resp.status_code == 400
    assert resp.get_json()["code"] == "unsafe_project_name"


def test_create_still_accepts_a_normal_name(client, tmp_path):
    """反向：正常名字照旧能建——判据别宽到把正常用法也拦了。"""
    for name in ("figs", "论文插图", "fig-1.v2", "COM10"):
        resp = client.post(
            "/api/projects/open", json={"path": str(tmp_path / name), "create": True}
        )
        assert resp.status_code == 200, name
        assert (tmp_path / name).is_dir()


def test_remove_recent_keeps_disk(client, tmp_path):
    figs = _make_figs(tmp_path)
    engine_config.touch_recent(str(figs))
    resp = client.post("/api/projects/remove", json={"path": str(figs)})
    assert resp.get_json()["ok"] is True
    assert figs.exists()  # 磁盘内容不动
    assert engine_config.recent_projects() == []


# ---------------- 切换清理协议 -----------------------------------------------


def test_watcher_replacement_stops_old(tmp_path):
    """同一目录重开 watcher 换掉旧的；**不同目录的 watcher 各自独立**——
    多标签页各开各的项目时，两个图库都得继续被盯着。

    「换掉」要量到旧那一个**真的停了**（stop_event 被 set），不只是表里少了
    一条：只从注册表里摘掉的话，那个线程还在跑、还在拍快照、还会继续发事件。
    """
    figs = _make_figs(tmp_path, "w1")
    other = _make_figs(tmp_path, "w2")
    a1 = engine_watch.start(_fake_ctx(figs), interval=0.05)
    assert not a1.stop_event.is_set()

    engine_watch.start(_fake_ctx(other), interval=0.05)
    assert not a1.stop_event.is_set()  # 另一个项目的 watcher 不受影响
    assert len(engine_watch.watched_dirs()) == 2

    a2 = engine_watch.start(_fake_ctx(figs), interval=0.05)
    assert a1.stop_event.is_set()  # 同目录的旧 watcher 已被叫停
    assert a2 is engine_watch.watcher_of(figs)

    engine_watch.stop(str(figs))
    assert a2.stop_event.is_set()
    assert engine_watch.watched_dirs() == [engine_pool.norm_dir(str(other))]
    engine_watch.stop()
    assert engine_watch.watched_dirs() == []


def test_ai_interrupt_all_marks_running_sessions():
    from tavotto.engine import ai_bridge

    class FakeProc:
        killed = False

        def kill(self):
            self.killed = True

    proc = FakeProc()
    ai_bridge.SESSIONS["_t1"] = {"id": "_t1", "status": "running", "proc": proc}
    ai_bridge.SESSIONS["_t2"] = {"id": "_t2", "status": "done", "proc": FakeProc()}
    try:
        assert ai_bridge.interrupt_all() == 1
        assert proc.killed is True
        assert ai_bridge.SESSIONS["_t1"]["status"] == "interrupted"
        assert ai_bridge.SESSIONS["_t2"]["status"] == "done"
    finally:
        ai_bridge.SESSIONS.pop("_t1", None)
        ai_bridge.SESSIONS.pop("_t2", None)


def test_switch_between_two_projects(client, tmp_path):
    a = _make_figs(tmp_path, "proj_a")
    b = _make_figs(tmp_path, "proj_b")
    assert client.post("/api/projects/open", json={"path": str(a)}).status_code == 200
    assert client.get("/api/panels").get_json()["figures_dir"] == str(a)
    assert client.post("/api/projects/open", json={"path": str(b)}).status_code == 200
    body = client.get("/api/panels").get_json()
    assert body["figures_dir"] == str(b)
    # 最近列表首位是 b，a 仍在
    recent = client.get("/api/projects/recent").get_json()["recent"]
    assert [e["path"] for e in recent[:2]] == [str(b), str(a)]


# ---------------- 目录浏览 ---------------------------------------------------


def test_browse_lists_dirs_only(client, tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / ".hidden").mkdir()
    (tmp_path / "file.txt").write_text("x")
    body = client.get(f"/api/projects/browse?path={tmp_path}").get_json()
    assert [d["name"] for d in body["dirs"]] == ["sub"]
    assert body["parent"]


def test_browse_has_file_only_for_leaf_names(client, tmp_path):
    (tmp_path / "fig.R").write_text("x")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "deep.R").write_text("x")

    def has(name):
        return client.get(
            "/api/projects/browse", query_string={"path": str(tmp_path), "has_file": name}
        ).get_json()

    assert has("fig.R")["has_file"] is True
    assert has("nope.R")["has_file"] is False
    assert has("sub")["has_file"] is False  # 目录不是文件
    assert has("sub/deep.R")["has_file"] is False  # 只认叶子名
    assert has("../fig.R")["has_file"] is False
    assert has("")["has_file"] is False
    assert "has_file" not in client.get(f"/api/projects/browse?path={tmp_path}").get_json()


def test_browse_missing_dir(client, tmp_path):
    resp = client.get(f"/api/projects/browse?path={tmp_path}/nope")
    assert resp.status_code == 400


# ---------------- 项目只读（写回权限） ----------------------------------------


def test_write_back_forbidden_when_read_only(client, tmp_path, monkeypatch):
    figs = _make_figs(tmp_path)
    m.open_project(str(figs))
    engine_config.set_project_settings(str(figs), {"allow_write_back": False})
    resp = client.post("/api/engine/update_source", json={"id": "p1.pdf", "patches": []})
    assert resp.status_code == 403
    assert resp.get_json()["code"] == "write_back_disabled"
    resp = client.post("/api/engine/history/restore", json={"id": "p1.pdf", "n": -1})
    assert resp.status_code == 403
    # 原文件未被改动
    assert (figs / "p1.pdf").exists()


# ---------------- 项目设置（导出/备份目录） -----------------------------------


def test_settings_export_dir_used_by_export(client, tmp_path, monkeypatch):
    figs = _make_figs(tmp_path)
    m.open_project(str(figs))
    custom = tmp_path / "my_exports"
    resp = client.patch("/api/project/settings", json={"export_dir": str(custom)})
    assert resp.status_code == 200
    assert resp.get_json()["export_dir"] == str(custom)

    resp = client.post(
        "/api/export",
        json={"page_w_mm": 50, "page_h_mm": 30, "formats": ["pdf"], "stem": "s", "objects": []},
    )
    body = resp.get_json()
    assert body["export_dir"] == str(custom)
    assert (custom / body["files"][0]["name"]).exists()

    # 空字符串恢复默认
    resp = client.patch("/api/project/settings", json={"export_dir": ""})
    assert resp.get_json()["settings"].get("export_dir") is None


# ---------------- 诊断 --------------------------------------------------------


def test_diagnostics_reports_checks(client, tmp_path, monkeypatch):
    figs = _make_figs(tmp_path)
    m.open_project(str(figs))
    checks = {c["id"]: c for c in client.get("/api/diagnostics").get_json()["checks"]}
    assert "cli_codex" in checks and "cli_claude" in checks
    assert checks["project_readable"]["ok"] is True
    assert checks["project_writable"]["ok"] is True
    assert "registry_conflicts" in checks


def test_diagnostics_without_project(client, monkeypatch):
    m.reset_projects()
    checks = {c["id"]: c for c in client.get("/api/diagnostics").get_json()["checks"]}
    assert checks["project_open"]["ok"] is False


def test_hidden_dirs_and_files_are_not_assets(client, tmp_path):
    """隐藏目录/文件不进素材库。

    真实图库旁边常年躺着工具产物：.venv、.git、渲染快照 .rendered/、
    .qa_no_survey/page-1.png……全都列出来的话素材库会被淹没（论文的
    supporting_information 曾经因此列出 51 个「面板」，真正有用的只有 17 个）。
    """
    figs = _make_figs(tmp_path)
    doc = pymupdf.open()
    doc.new_page(width=100, height=50)
    for rel in (".rendered/page-1.pdf", ".qa/contact.pdf", "sub/real.pdf"):
        target = figs / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        doc.save(target)
    doc.close()
    (figs / ".DS_Store").write_bytes(b"junk")

    client.post("/api/projects/open", json={"path": str(figs)})
    ids = {p["id"] for p in client.get("/api/panels").get_json()["panels"]}
    assert ids == {"p1.pdf", str(Path("sub/real.pdf"))}


# ---------------- 端口占用（双击启动的应用不能无声退出） ----------------------


def test_resolve_port_uses_preferred_when_free(monkeypatch):
    monkeypatch.setattr(m, "port_is_free", lambda p: True)
    assert m.resolve_port(5089) == 5089


def test_resolve_port_returns_none_when_tavotto_already_running(monkeypatch):
    """端口上是另一个 Tavotto：不再起第二个，调用方把浏览器指过去即可。"""
    monkeypatch.setattr(m, "port_is_free", lambda p: False)
    monkeypatch.setattr(m, "tavotto_is_serving", lambda p: True)
    assert m.resolve_port(5089) is None


def test_resolve_port_steps_aside_for_other_programs(monkeypatch):
    """端口被别的程序占了就顺延——窗口化应用报不出 traceback，不能直接崩。"""
    monkeypatch.setattr(m, "tavotto_is_serving", lambda p: False)
    monkeypatch.setattr(m, "port_is_free", lambda p: p >= 5092)
    assert m.resolve_port(5089) == 5092


def test_resolve_port_gives_up_gracefully(monkeypatch):
    monkeypatch.setattr(m, "tavotto_is_serving", lambda p: False)
    monkeypatch.setattr(m, "port_is_free", lambda p: False)
    assert m.resolve_port(5089, tries=3) == 5089  # 交给 app.run 报错，有日志可查


# ---------------- 多项目并存（不同标签页开不同图库） --------------------------


def test_two_projects_open_at_once_and_pj_routes_requests(client, tmp_path):
    """一个进程同时端着两个图库；请求靠 pj 认领，互不串。

    以前每次打开项目都会 stop_watcher + shutdown_all + interrupt_all，
    等于把另一个标签页正在用的渲染会话和 AI 任务一起打掉——「不同标签页开
    不同项目」根本无从谈起。
    """
    a, b = _make_figs(tmp_path, "proj_a"), _make_figs(tmp_path, "proj_b")
    (b / "extra.pdf").write_bytes((a / "p1.pdf").read_bytes())

    ida = client.post("/api/projects/open", json={"path": str(a)}).get_json()["id"]
    # default=false：只给本标签页用，不改新标签页的默认落点
    idb = client.post("/api/projects/open", json={"path": str(b), "default": False}).get_json()[
        "id"
    ]
    assert ida != idb
    assert m.default_project_path() == a

    # 请求头与查询参数两条路都要认（<img src> / EventSource 加不了请求头）
    via_header = client.get("/api/panels", headers={"X-Tavotto-Project": idb})
    assert via_header.get_json()["figures_dir"] == str(b)
    assert client.get(f"/api/panels?pj={ida}").get_json()["figures_dir"] == str(a)
    # 不带 pj = 默认项目
    assert client.get("/api/panels").get_json()["figures_dir"] == str(a)

    listed = client.get("/api/projects").get_json()
    assert sorted(p["id"] for p in listed["projects"]) == sorted([ida, idb])
    assert listed["default"] == ida


def test_unknown_pj_is_409_not_silently_another_project(client, tmp_path):
    """指名一个不存在的项目必须报错。

    悄悄落到默认项目上的话，标签页会对着**另一个图库**继续编辑——用户看到
    的是「面板莫名其妙全变了」，比一个 409 难查一百倍。
    """
    figs = _make_figs(tmp_path)
    client.post("/api/projects/open", json={"path": str(figs)})
    resp = client.get("/api/panels", headers={"X-Tavotto-Project": "deadbeef0000"})
    assert resp.status_code == 409
    assert resp.get_json()["code"] == "no_project"


def test_reopening_same_project_reuses_context(client, tmp_path):
    figs = _make_figs(tmp_path)
    first = client.post("/api/projects/open", json={"path": str(figs)}).get_json()
    again = client.post("/api/projects/open", json={"path": str(figs)}).get_json()
    assert again["id"] == first["id"] and again["reused"] is True


def test_slow_status_of_an_open_project_does_not_block_switching(client, tmp_path, monkeypatch):
    """Block a directory probe after list capture. Another client must still be able to switch."""
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    a, b = _make_figs(tmp_path, "slow"), _make_figs(tmp_path, "local")
    second = m.open_project(str(b))
    first = m.open_project(str(a))
    probing, release = Event(), Event()
    original = m.project_status

    def slow_status(ctx):
        if ctx is not None and ctx.id == first["id"]:
            probing.set()
            assert release.wait(10)
        return original(ctx)

    monkeypatch.setattr(m, "project_status", slow_status)

    def listed():
        return m.app.test_client().get("/api/projects").get_json()

    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = pool.submit(listed)
        try:
            assert probing.wait(5)
            switched = pool.submit(m.open_project, str(b)).result(timeout=5)
            assert switched["reused"] and switched["id"] == second["id"]
            assert client.get("/api/project").get_json()["id"] == second["id"]
        finally:
            release.set()
        snapshot = pending.result(timeout=5)

    # The default belongs to the same point in time as the open project list.
    assert snapshot["default"] == first["id"]
    assert {p["id"] for p in snapshot["projects"]} == {first["id"], second["id"]}
    assert listed()["default"] == second["id"]


def test_close_project_leaves_others_alone(client, tmp_path):
    a, b = _make_figs(tmp_path, "close_a"), _make_figs(tmp_path, "close_b")
    ida = client.post("/api/projects/open", json={"path": str(a)}).get_json()["id"]
    idb = client.post("/api/projects/open", json={"path": str(b)}).get_json()["id"]
    assert client.post("/api/projects/close", json={"id": ida}).get_json()["ok"] is True
    ids = [p["id"] for p in client.get("/api/projects").get_json()["projects"]]
    assert ids == [idb]
    assert client.get("/api/panels", headers={"X-Tavotto-Project": ida}).status_code == 409


class _FakeWorker:
    """够 api_engine_render 用的最小 worker：不碰科学栈，也不起子进程。"""

    def __init__(self, exc=None):
        self.built = True
        self.rev = 7
        self._exc = exc

    def override(self, stem, patches, preview_dpi=None, inline_svg=False):
        if self._exc is not None:
            raise self._exc
        return {"manifest": {"elements": []}, "warnings": []}


@pytest.fixture
def sse_spy(monkeypatch):
    """记下 sse_publish 实际发出的 (事件, payload)。"""
    events: list[tuple[str, dict]] = []
    real = m.sse_publish
    monkeypatch.setattr(
        m, "sse_publish", lambda ev, data: (events.append((ev, data)), real(ev, data))[1]
    )
    return events


def _stub_engine(monkeypatch, worker):
    monkeypatch.setattr(
        m.engine_registry.Registry,
        "for_stem",
        lambda self, s: {"script": "x.py", "entry": "main", "cost": "light"},
    )
    monkeypatch.setattr(m.engine_pool, "get", lambda *a, **kw: worker)


def test_render_events_carry_pj(client, tmp_path, monkeypatch, sse_spy):
    """render.started/done 必须带 pj。

    renderStore 按 fileId 索引且不分项目，事件不带 pj 时前端一律不过滤——
    另一个标签页里同名的面板（到处都是的 Fig1.pdf）会跟着显示「正在构建…」
    且不会自己消失。
    """
    a, b = _make_figs(tmp_path, "sse_a"), _make_figs(tmp_path, "sse_b")
    ida = client.post("/api/projects/open", json={"path": str(a)}).get_json()["id"]
    idb = client.post("/api/projects/open", json={"path": str(b), "default": False}).get_json()[
        "id"
    ]
    _stub_engine(monkeypatch, _FakeWorker())

    resp = client.post(
        "/api/engine/render",
        json={"id": "p1.pdf", "patches": []},
        headers={"X-Tavotto-Project": idb},
    )
    assert resp.status_code == 200
    sent = dict(sse_spy)
    assert sent["render.preparing"]["pj"] == idb
    assert sent["render.started"]["pj"] == idb
    assert sent["render.done"]["pj"] == idb
    # 认领的是请求指名的项目，不是默认项目
    assert idb != ida


def test_render_response_carries_timings(client, tmp_path, monkeypatch, sse_spy):
    """`/api/engine/render` 的响应必须带 `timings`，且里面有 `worker_get_ms`。

    取会话（必要时 spawn 解释器 + import matplotlib）既不在 worker 的计时里
    也不在 build 里——只有 app 层量得到。少了它，冷启动的十几秒在数据里
    凭空消失，性能判断就全建立在一个漏项上。
    """
    figs = _make_figs(tmp_path, "timing")
    client.post("/api/projects/open", json={"path": str(figs)})
    _stub_engine(monkeypatch, _FakeWorker())

    body = client.post("/api/engine/render", json={"id": "p1.pdf", "patches": []}).get_json()
    assert isinstance(body["timings"], dict)
    assert isinstance(body["timings"]["worker_get_ms"], (int, float))


def test_render_rejects_a_bogus_preview_dpi(client, tmp_path, monkeypatch, sse_spy):
    """preview_dpi 写错是调用方的错（400），不能变成一次 500 渲染失败。"""
    figs = _make_figs(tmp_path, "dpi")
    client.post("/api/projects/open", json={"path": str(figs)})
    _stub_engine(monkeypatch, _FakeWorker())

    for bad in ("很高", 0, -5):
        resp = client.post(
            "/api/engine/render", json={"id": "p1.pdf", "patches": [], "preview_dpi": bad}
        )
        assert resp.status_code == 400, (bad, resp.get_json())
    assert not any(kind.startswith("render.") for kind, _ in sse_spy)
    assert (
        client.post(
            "/api/engine/render", json={"id": "p1.pdf", "patches": [], "preview_dpi": 96}
        ).status_code
        == 200
    )


def test_render_failed_event_carries_pj(client, tmp_path, monkeypatch, sse_spy):
    """失败路径同理：不带 pj 的话别的标签页会永远卡在一条不属于它的错误上。"""
    figs = _make_figs(tmp_path, "sse_fail")
    pid = client.post("/api/projects/open", json={"path": str(figs)}).get_json()["id"]
    _stub_engine(monkeypatch, _FakeWorker(engine_pool.WorkerError("脚本报错", code="script_error")))

    resp = client.post("/api/engine/render", json={"id": "p1.pdf", "patches": []})
    assert resp.status_code == 500
    sent = dict(sse_spy)
    assert sent["render.started"]["pj"] == pid
    assert sent["render.failed"]["pj"] == pid
    assert "render.done" not in sent


def test_render_preparing_is_visible_before_worker_resolution(
    client, tmp_path, monkeypatch, sse_spy
):
    """#479：真正会卡十几秒的取会话入口，执行前已经发出项目级准备信号。"""
    figs = _make_figs(tmp_path, "early_progress")
    pid = client.post("/api/projects/open", json={"path": str(figs)}).get_json()["id"]
    worker = _FakeWorker()
    _stub_engine(monkeypatch, worker)

    def resolve(*args, **kwargs):
        assert ("render.preparing", {"pj": pid, "id": "p1.pdf"}) in sse_spy
        assert not any(kind == "render.started" for kind, _ in sse_spy)
        return worker

    monkeypatch.setattr(m.engine_pool, "get", resolve)
    response = client.post("/api/engine/render", json={"id": "p1.pdf", "patches": []})
    assert response.status_code == 200
    assert [kind for kind, _ in sse_spy if kind.startswith("render.")] == [
        "render.preparing",
        "render.started",
        "render.done",
    ]


def test_render_preparing_reports_acquire_stages_in_order(client, tmp_path, monkeypatch, sse_spy):
    """#479：取会话里进入「找运行环境」「启动 Python」时各补一条带 stage 的准备事件。

    阶段只前进：起子进程之后再解析一次解释器，界面不能倒回「找运行环境」；同一阶段只发一次。
    """
    figs = _make_figs(tmp_path, "stage_progress")
    pid = client.post("/api/projects/open", json={"path": str(figs)}).get_json()["id"]
    worker = _FakeWorker()
    _stub_engine(monkeypatch, worker)

    def resolve(*args, **kwargs):
        for name in ("resolve_python_ms", "env_decide_ms", "pool_wait_ms", "spawn_ms"):
            with engine_pool._seg(name):
                pass
        with engine_pool._seg("handshake_ms"), engine_pool._seg("resolve_python_ms"):
            pass
        return worker

    monkeypatch.setattr(m.engine_pool, "get", resolve)
    response = client.post("/api/engine/render", json={"id": "p1.pdf", "patches": []})
    assert response.status_code == 200
    assert [(kind, data) for kind, data in sse_spy if kind == "render.preparing"] == [
        ("render.preparing", {"pj": pid, "id": "p1.pdf"}),
        ("render.preparing", {"pj": pid, "id": "p1.pdf", "stage": "environment"}),
        ("render.preparing", {"pj": pid, "id": "p1.pdf", "stage": "starting"}),
    ]
    assert [kind for kind, _ in sse_spy if kind.startswith("render.")][-2:] == [
        "render.started",
        "render.done",
    ]
    # 观察者只在这次取会话里挂着：之后进同名子段什么都不发
    before = len(sse_spy)
    with engine_pool._seg("spawn_ms"):
        pass
    assert len(sse_spy) == before


@pytest.mark.parametrize(
    ("exc", "status"),
    [
        (engine_pool.WorkerError("环境未就绪", code="worker_unavailable"), 500),
        (OSError("解释器启动失败"), 500),
        (NotFound("面板不在注册表里"), 404),
    ],
)
def test_render_preparing_is_settled_when_worker_resolution_fails(
    client, tmp_path, monkeypatch, sse_spy, exc, status
):
    """取会话本身失败也必须收掉准备态，原 HTTP 错误码不变。"""
    figs = _make_figs(tmp_path, "early_failure")
    pid = client.post("/api/projects/open", json={"path": str(figs)}).get_json()["id"]
    _stub_engine(monkeypatch, _FakeWorker())
    monkeypatch.setitem(m.app.config, "PROPAGATE_EXCEPTIONS", False)

    def fail(*args, **kwargs):
        raise exc

    monkeypatch.setattr(m.engine_pool, "get", fail)
    response = client.post("/api/engine/render", json={"id": "p1.pdf", "patches": []})
    assert response.status_code == status
    assert [(kind, data) for kind, data in sse_spy if kind.startswith("render.")] == [
        ("render.preparing", {"pj": pid, "id": "p1.pdf"}),
        ("render.failed", {"pj": pid, "id": "p1.pdf", "error": str(exc)}),
    ]


def test_render_preparing_is_settled_when_prepared_metadata_fails(
    client, tmp_path, monkeypatch, sse_spy
):
    """取到 worker 后、发 started 前的准备信息异常也不能遗留准备态。"""
    figs = _make_figs(tmp_path, "prepared_metadata_failure")
    pid = client.post("/api/projects/open", json={"path": str(figs)}).get_json()["id"]
    monkeypatch.setattr(m, "_engine_worker", lambda *a, **kw: (_FakeWorker(), "p1"))
    monkeypatch.setitem(m.app.config, "PROPAGATE_EXCEPTIONS", False)

    def fail(*args, **kwargs):
        raise RuntimeError("登记信息读取失败")

    monkeypatch.setattr(m.engine_registry.Registry, "for_stem", fail)
    response = client.post("/api/engine/render", json={"id": "p1.pdf", "patches": []})
    assert response.status_code == 500
    assert [(kind, data) for kind, data in sse_spy if kind.startswith("render.")] == [
        ("render.preparing", {"pj": pid, "id": "p1.pdf"}),
        ("render.failed", {"pj": pid, "id": "p1.pdf", "error": "登记信息读取失败"}),
    ]


@pytest.mark.parametrize(
    ("exc", "status"),
    [
        (RuntimeError("不是 WorkerError 的异常"), 500),
        (OSError("磁盘炸了"), 500),
        # 重试路上 `_engine_worker` 在注册表变了时 abort(404)：状态码原样保留
        (NotFound("面板不在注册表里"), 404),
    ],
)
def test_render_failed_is_published_for_any_exception_after_started(
    client, tmp_path, monkeypatch, sse_spy, exc, status
):
    """render.started 之后必有 done 或 failed，与异常类型无关（#478）。

    前端文件级 building 表只由这两个事件清；以前只有 WorkerError 发 failed，
    其它异常 500 之后右栏「正在构建图表…」一直挂到刷新。按生产形态关掉
    异常外抛（TESTING 默认会把异常直接抛给测试客户端），量的是真实响应码。
    """
    figs = _make_figs(tmp_path, "sse_any_exc")
    pid = client.post("/api/projects/open", json={"path": str(figs)}).get_json()["id"]
    _stub_engine(monkeypatch, _FakeWorker(exc))
    monkeypatch.setitem(m.app.config, "PROPAGATE_EXCEPTIONS", False)

    resp = client.post("/api/engine/render", json={"id": "p1.pdf", "patches": []})
    assert resp.status_code == status
    sent = dict(sse_spy)
    assert sent["render.started"]["pj"] == pid
    assert sent["render.failed"] == {"pj": pid, "id": "p1.pdf", "error": str(exc)}
    assert "render.done" not in sent


# ---------------- 目录浏览：跨盘符与手输路径 ----------------------------------


def test_browse_exposes_roots_and_shortcuts(client, tmp_path):
    """驱动器一层必须给出来。

    Windows 上 `C:\\` 的 parent 就是它自己，只能从主目录往下钻的话
    **永远到不了 D 盘**（朋友那台机器上就是这样）。
    """
    body = client.get(f"/api/projects/browse?path={tmp_path}").get_json()
    assert body["roots"] and all(r["path"] for r in body["roots"])
    assert any(s["name"] == "主目录" for s in body["shortcuts"])
    assert body["is_roots"] is False

    roots = client.get("/api/projects/browse?path=@roots").get_json()
    assert roots["is_roots"] is True and roots["dirs"] == roots["roots"]


def test_browse_missing_path_reports_nearest_existing(client, tmp_path):
    """路径可以手输/粘贴，打错一个字符不该只换来一句死报错。"""
    (tmp_path / "real").mkdir()
    resp = client.get(f"/api/projects/browse?path={tmp_path}/real/typo/deeper")
    assert resp.status_code == 400
    assert resp.get_json()["nearest"] == str(tmp_path / "real")


# ---------------- 脚本注册表的界面入口 ----------------------------------------


def test_registry_lists_unregistered_candidates(client, tmp_path):
    """空注册表 + 在存图的脚本 = 必须被报成候选，不能让用户对着空列表猜。"""
    figs = _make_figs(tmp_path)
    (figs / "tavotto_registry.json").write_text('{"version":1,"scripts":{}}', encoding="utf-8")
    (figs / "plot_it.py").write_text(
        "from pathlib import Path\n"
        "OUT = Path(__file__).parent\n"
        "def main():\n"
        '    fig.savefig((OUT / "Fig_new").with_suffix(".pdf"))\n',
        encoding="utf-8",
    )
    client.post("/api/projects/open", json={"path": str(figs)})

    body = client.get("/api/registry").get_json()
    assert body["scripts"] == {}
    cand = {c["script"]: c for c in body["candidates"]}
    assert cand["plot_it.py"]["new_stems"] == ["Fig_new"]

    # 扫描 → 写入注册表 → 立即生效
    scanned = client.post("/api/registry/scan").get_json()
    assert scanned["changes"]["added_scripts"] == ["plot_it.py"]
    assert client.get("/api/registry").get_json()["scripts"]["plot_it.py"]["stems"] == ["Fig_new"]


def test_registry_manual_write_resolves_conflict(client, tmp_path):
    """手工裁决：把 stem 判给某个脚本，其它脚本对它的认领一并摘掉。
    否则 registry.load 会因 stem 重复直接报错，整个项目打不开。"""
    figs = _make_figs(tmp_path)
    (figs / "tavotto_registry.json").write_text(
        json.dumps(
            {
                "version": 1,
                "scripts": {
                    "one.py": {
                        "entry": "main",
                        "cost": "light",
                        "notes": "",
                        "stems": ["Shared", "Own"],
                    },
                },
            }
        ),
        encoding="utf-8",
    )
    client.post("/api/projects/open", json={"path": str(figs)})

    resp = client.put(
        "/api/registry", json={"script": "two.py", "entry": "render", "stems": ["Shared"]}
    )
    scripts = resp.get_json()["scripts"]
    assert scripts["two.py"]["stems"] == ["Shared"]
    assert scripts["one.py"]["stems"] == ["Own"]  # 冲突的那个被摘掉了


def test_registry_probe_rejects_paths_outside_project(client, tmp_path):
    """这个端点会真的执行代码，越权路径必须挡死（各拒绝有稳定 code）。"""
    figs = _make_figs(tmp_path)
    (tmp_path / "outside.py").write_text("def main():\n    pass\n", encoding="utf-8")
    client.post("/api/projects/open", json={"path": str(figs)})
    cases = [
        ("../outside.py", 400, "script_path_outside_project"),
        (str(tmp_path / "outside.py"), 400, "script_path_outside_project"),
        ("nope.py", 404, "script_not_found"),
        ("tavotto_registry.json", 400, "unsupported_script_type"),
    ]
    for bad, status, code in cases:
        resp = client.post("/api/registry/probe", json={"script": bad})
        assert resp.status_code == status, (bad, resp.status_code)
        assert resp.get_json()["code"] == code, (bad, resp.get_json())


# --------------------- 路径身份：按卷判，不按 os.name --------------------------
def test_case_probe_agrees_with_the_actual_filesystem(tmp_path):
    """探测结果必须与这台机器上**真实**的行为一致（平台无关的写法）。

    在大小写不敏感的卷上，换个大小写拼出来的路径本来就指向同一个目录；
    敏感的卷上则不存在。两边都拿真实文件系统当答案，Linux/macOS/Windows
    上跑的是同一条断言。
    """
    d = tmp_path / "Probe"
    d.mkdir()
    reality = (tmp_path / "pROBE").exists()
    assert engine_config.path_is_case_insensitive(d) is reality


def test_project_identity_follows_the_volume_not_the_os_name(tmp_path, monkeypatch):
    """同一个图库换个大小写打开，必须还是同一个项目——判据是**卷**。

    这里以前写的是 `os.name == "nt"`，而 macOS 默认的 APFS/HFS+ 同样是
    大小写不敏感的（那儿 `os.name` 是 "posix"）。于是从 Finder 拖进来一次、
    从「最近项目」里手输一次，同一个图库会得到两个不同的 pid 与两个不同的
    池键：两套 worker、两份 `baked_overrides/<项目id>.json` 写回基线，
    用户在一边做的事另一边完全看不见。
    `Path.resolve()` 救不了——POSIX 上它只解析符号链接与 . / ..，不会向
    文件系统问规范大小写。
    """
    a, b = tmp_path / "Figs", tmp_path / "FIGS"

    monkeypatch.setattr(engine_config, "path_is_case_insensitive", lambda p: True)
    assert m._project_id(a) == m._project_id(b)
    assert engine_pool._norm_dir(a) == engine_pool._norm_dir(b)

    monkeypatch.setattr(engine_config, "path_is_case_insensitive", lambda p: False)
    assert m._project_id(a) != m._project_id(b)
    assert engine_pool._norm_dir(a) != engine_pool._norm_dir(b)


def test_case_probe_walks_up_past_uncaseable_components(tmp_path):
    """末段没有字母可翻时要往上走，**不能就此认定平台默认值**。

    `/Volumes/CaseSensitive/Foo/123` 这种目录名全是数字的，翻大小写翻不出
    另一个名字，探测无从下手。以前这时直接留兜底值——而 macOS 的兜底是
    「不敏感」，于是在**大小写敏感**的 macOS 卷上，`/Foo/123` 与 `/foo/123`
    会共用一个项目 id、一个 worker 池、一份写回基线，可它们是两个目录。
    往上找一个有字母的祖先来探，同一个卷答案是一样的。
    """
    parent = tmp_path / "Probe"  # 这一层有字母，探得动
    leaf = parent / "123"  # 这一层没有
    leaf.mkdir(parents=True)
    reality = (tmp_path / "pROBE").exists()

    # 两层问出来的答案必须一致——它们在同一个卷上
    assert engine_config.path_is_case_insensitive(leaf) is reality
    assert engine_config.path_is_case_insensitive(parent) is reality


def test_case_probe_answers_the_same_for_paths_that_do_not_exist_yet(tmp_path):
    """还没建出来的路径按最近的存在祖先探——项目目录可能刚被删掉。"""
    reality = engine_config.path_is_case_insensitive(tmp_path)
    assert engine_config.path_is_case_insensitive(tmp_path / "Nope" / "Deeper") is reality
