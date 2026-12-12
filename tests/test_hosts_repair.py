"""「接入 AI 编辑器」的启动自愈（ADR 0237）。

主语：**用户机器上宿主配置里 tavotto 那一条指向的那个程序文件还在不在**（这里在临时 HOME 里真的建 / 真的挪走）。
不在了才修、只换命令与参数；还在（哪怕是另一份 Tavotto）、认不出、读不懂的一律一个字节不动。
"""

from __future__ import annotations

import json
import os
import sys

import pytest

from tavotto.engine import hostconnect as H

FILE_HOSTS = ("cursor", "vscode", "trae", "zcode", "workbuddy", "claude-desktop", "antigravity")


@pytest.fixture()
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    monkeypatch.setenv("APPDATA", str(h / "AppData" / "Roaming"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(h / ".config"))
    monkeypatch.setenv("TAVOTTO_CONFIG_DIR", str(tmp_path / "tavotto-config"))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setattr(H, "health", lambda launch, env: H._step("health", ok=True, detail="stub"))
    monkeypatch.setattr(H, "_claude_argv", lambda: None)
    monkeypatch.setattr(H, "_codex_connected", lambda: False)
    return h


class App:
    """一份「装在某处的 Tavotto」：`use()` 之后当前进程就是它；`move()` 把程序文件真的挪走。"""

    def __init__(self, tmp_path, monkeypatch):
        self.tmp, self.mp, self.cli = tmp_path, monkeypatch, None

    def install(self, where: str):
        self.cli = self.tmp / where / "tavotto-cli"
        self.cli.parent.mkdir(parents=True)
        self.cli.write_text("x", encoding="utf-8")
        launch = {"command": str(self.cli), "args": ["mcp"]}
        self.mp.setattr(H, "mcp_launch", lambda: launch)
        return launch

    def move(self, where: str):
        old = self.cli
        launch = self.install(where)
        old.unlink()
        return launch


@pytest.fixture()
def app(tmp_path, monkeypatch):
    return App(tmp_path, monkeypatch)


def _make_hosts(home):
    for d in (
        home / ".cursor",
        home / ".zcode",
        home / ".workbuddy",
        home / ".gemini" / "config",
        H._appdata() / "Code" / "User",
        H._appdata() / "Trae" / "User",
        H._appdata() / "Claude",
    ):
        d.mkdir(parents=True, exist_ok=True)


def _entries(host):
    return [H._target_entry_now(t) for t in H._FILE_HOSTS[host].targets()]


def _snapshot(home):
    return {p: p.read_bytes() for p in home.rglob("*") if p.is_file()}


def _rows(res):
    return {r["id"]: r for r in res["hosts"]}


def _edit_cursor(home, **fields):
    f = home / ".cursor" / "mcp.json"
    d = json.loads(f.read_text(encoding="utf-8"))
    d["mcpServers"]["tavotto"].update(fields)
    f.write_text(json.dumps(d), encoding="utf-8")


def test_moving_the_app_repairs_every_file_host_on_the_next_start(home, app):
    _make_hosts(home)
    old = app.install("Applications")
    for h in FILE_HOSTS:
        assert H.connect(h)["ok"], h
    new = app.move("UserApplications")
    before = _rows(H.list_hosts())
    for h in FILE_HOSTS:
        assert before[h]["state"] == "needs_repair" and not before[h]["connected"], h
    synced = _rows(H.sync())
    for h in FILE_HOSTS:
        assert synced[h]["ok"] and synced[h]["state"] == "repaired", (h, synced[h])
        assert [e["command"] for e in _entries(h)] == [new["command"]] * len(_entries(h)), h
    after = _rows(H.list_hosts())
    assert all(after[h]["state"] == "connected" and after[h]["connected"] for h in FILE_HOSTS)
    book = json.loads((home / ".workbuddy" / "mcp-approvals.json").read_text(encoding="utf-8"))
    assert f"{H.workbuddy_trust_hash(new, {})}::tavotto" in book
    assert old["command"] != new["command"]
    quiet = _snapshot(home)
    assert _rows(H.sync())["cursor"]["state"] == "synced"  # 幂等：第二次启动什么都不写
    assert _snapshot(home) == quiet


def test_a_second_living_copy_never_takes_the_entry_over(home, app):
    """正式版与测试版并存：两份都在，谁启动都不改对方写的那一条。"""
    _make_hosts(home)
    first = app.install("Tavotto")
    for h in FILE_HOSTS:
        H.connect(h)
    app.install("TavottoBeta")
    before = _snapshot(home)
    rows = _rows(H.sync())
    assert all(rows[h]["state"] == "not_connected" for h in FILE_HOSTS)
    assert _snapshot(home) == before
    assert _entries("cursor")[0]["command"] == first["command"]


def test_repair_swaps_the_command_only_and_never_widens_the_folder_scope(home, app):
    _make_hosts(home)
    project = home / "papers" / "figs"
    project.mkdir(parents=True)
    app.install("A")
    for h in ("cursor", "zcode", "antigravity"):
        assert H.connect(h, str(project))["ok"]
    _edit_cursor(home, disabled=True, note="mine")
    new = app.move("B")
    H.sync()
    for h in ("cursor", "zcode", "antigravity"):
        for e in _entries(h):
            assert e["command"] == new["command"]
            assert e["env"] == {H.ROOTS_ENV: str(project.resolve())}, h
    assert _entries("cursor")[0]["disabled"] is True and _entries("cursor")[0]["note"] == "mine"


def test_clicking_connect_on_a_broken_entry_keeps_the_folder_scope_too(home, app):
    _make_hosts(home)
    project = home / "papers"
    project.mkdir()
    app.install("A")
    H.connect("cursor", str(project))
    new = app.move("B")
    res = H.connect("cursor")
    assert res["ok"] and res["state"] == "needs_new_session"
    assert _entries("cursor")[0] == {
        **H._plain(new, {}),
        "env": {H.ROOTS_ENV: str(project.resolve())},
    }


@pytest.mark.parametrize(
    "fields",
    [
        {"command": "npx", "args": ["tavotto-wrapper"]},
        {"command": "/gone/my-own-wrapper", "args": ["mcp"]},
        {"args": ["mcp", "--mine"]},
    ],
)
def test_an_entry_the_user_wrote_is_left_byte_for_byte(home, app, fields):
    _make_hosts(home)
    app.install("A")
    H.connect("cursor")
    _edit_cursor(home, **fields)
    app.move("B")
    before = (home / ".cursor" / "mcp.json").read_bytes()
    assert _rows(H.sync())["cursor"]["state"] == "not_connected"
    assert (home / ".cursor" / "mcp.json").read_bytes() == before


def test_an_entry_removed_in_the_editor_is_not_added_back(home, app):
    _make_hosts(home)
    app.install("A")
    H.connect("cursor")
    (home / ".cursor" / "mcp.json").write_text('{"mcpServers": {}}', encoding="utf-8")
    app.move("B")
    assert _rows(H.sync())["cursor"]["state"] == "not_connected"
    assert _entries("cursor") == [None]


def test_workbuddy_trust_is_carried_over_only_if_it_was_there(home, app):
    _make_hosts(home)
    app.install("A")
    H.connect("workbuddy")
    book = home / ".workbuddy" / "mcp-approvals.json"
    book.write_text("{}", encoding="utf-8")  # 用户撤掉了信任
    new = app.move("B")
    assert _rows(H.sync())["workbuddy"]["state"] == "repaired"
    assert _entries("workbuddy")[0]["command"] == new["command"]
    assert json.loads(book.read_text(encoding="utf-8")) == {}


def test_a_failed_trust_step_leaves_the_entry_for_the_next_start(home, app, monkeypatch):
    _make_hosts(home)
    app.install("A")
    H.connect("workbuddy")
    new = app.move("B")
    real = H._workbuddy_trust
    monkeypatch.setattr(
        H, "_workbuddy_trust", lambda launch, env: H._step("trust", ok=False, code=H.ERR_WRITE)
    )
    row = _rows(H.sync())["workbuddy"]
    assert (
        row["state"] == "failed"
        and row["error_code"] == H.ERR_WRITE
        and H.needs_repair("workbuddy")
    )
    monkeypatch.setattr(H, "_workbuddy_trust", real)
    assert _rows(H.sync())["workbuddy"]["state"] == "repaired"
    book = json.loads((home / ".workbuddy" / "mcp-approvals.json").read_text(encoding="utf-8"))
    assert f"{H.workbuddy_trust_hash(new, {})}::tavotto" in book


# ------------------------------------------------------------------ Claude Code
def test_claude_code_is_repaired_through_its_own_cli_with_the_same_env(home, app, monkeypatch):
    app.install("A")
    (home / ".claude.json").write_text(
        json.dumps(
            {
                "mcpServers": {
                    "tavotto": {"type": "stdio", "env": {H.ROOTS_ENV: "/p"}, **H.mcp_launch()}
                }
            }
        ),
        encoding="utf-8",
    )
    calls = []

    def run(argv, timeout=120):
        calls.append(argv)
        return 0, "tavotto: x mcp - ✓ Connected"

    monkeypatch.setattr(H, "_claude_argv", lambda: ["claude"])
    monkeypatch.setattr(H, "_run", run)
    assert not H.needs_repair("claude-code")
    new = app.move("B")
    row = _rows(H.list_hosts())["claude-code"]
    assert row["state"] == "needs_repair" and not row["connected"]
    calls.clear()
    assert _rows(H.sync())["claude-code"]["state"] == "repaired"
    add = next(a for a in calls if a[1:3] == ["mcp", "add"])
    assert add[add.index("-e") + 1] == f"{H.ROOTS_ENV}=/p"
    assert add[add.index("--") + 1 :] == [new["command"], "mcp"]


class FakeClaude:
    """会真改 `.claude.json` 的 `claude mcp add / remove`；`broken` 时 add 失败。"""

    def __init__(self, home):
        self.file, self.broken = home / ".claude.json", False

    def entry(self):
        return json.loads(self.file.read_text(encoding="utf-8"))["mcpServers"].get("tavotto")

    def put(self, entry):
        box = {"tavotto": entry} if entry else {}
        self.file.write_text(json.dumps({"mcpServers": box}), encoding="utf-8")

    def __call__(self, argv, timeout=120):
        if argv[1:3] == ["mcp", "remove"]:
            self.put(None)
        elif argv[1:3] == ["mcp", "add"]:
            if self.broken:
                return 1, "timed out"
            env = dict(argv[i + 1].split("=", 1) for i, a in enumerate(argv) if a == "-e")
            cmd = argv[argv.index("--") + 1 :]
            self.put({"type": "stdio", "command": cmd[0], "args": cmd[1:], "env": env})
        return 0, ""


@pytest.fixture()
def claude(home, app, monkeypatch):
    fake = FakeClaude(home)
    monkeypatch.setattr(H, "_claude_argv", lambda: ["claude"])
    monkeypatch.setattr(H, "_run", fake)
    app.install("A")
    fake.put({"type": "stdio", "env": {H.ROOTS_ENV: "/p"}, **H.mcp_launch()})
    return fake


def test_a_claude_code_repair_that_fails_halfway_is_finished_next_time(claude, app):
    """它的 CLI 只能先删后加：加失败时原登记已经没了，授权范围不许跟着丢。"""
    new = app.move("B")
    claude.broken = True
    assert _rows(H.sync())["claude-code"]["state"] == "failed"
    assert claude.entry() is None
    assert _rows(H.list_hosts())["claude-code"]["state"] == "needs_repair"
    claude.broken = False
    assert _rows(H.sync())["claude-code"]["state"] == "repaired"
    got = claude.entry()
    assert got["command"] == new["command"] and got["env"] == {H.ROOTS_ENV: "/p"}
    claude.put(None)  # 修好之后用户自己删了：不再加回来
    H.sync()
    assert claude.entry() is None


def test_disconnecting_claude_code_also_forgets_the_unfinished_repair(claude, app):
    app.move("B")
    claude.broken = True
    H.sync()
    claude.broken = False
    assert H.disconnect("claude-code")["ok"]
    H.sync()
    assert claude.entry() is None


def test_a_hand_made_reconnect_ends_the_unfinished_repair(claude, app):
    new = app.move("B")
    claude.broken = True
    H.sync()
    claude.put({"type": "stdio", "env": {}, **new})  # 用户自己接上了
    H.list_hosts()
    claude.put(None)  # 后来又自己删了
    claude.broken = False
    H.sync()
    assert claude.entry() is None


def test_an_unfinished_repair_stays_with_its_own_claude_config(claude, app, home, monkeypatch):
    """`CLAUDE_CONFIG_DIR` 换到另一份配置：不把那一份的授权写过来，也不弄丢它的记录。"""
    app.move("B")
    claude.broken = True
    H.sync()
    claude.broken = False
    other = home / "other"
    other.mkdir()
    first, claude.file = claude.file, other / ".claude.json"
    claude.put(None)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(other))
    H.sync()
    assert claude.entry() is None
    assert H.disconnect("claude-code")["ok"]
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    claude.file = first
    H.sync()
    assert claude.entry()["env"] == {H.ROOTS_ENV: "/p"}


def test_claude_code_is_left_alone_when_the_old_entry_cannot_be_saved(claude, app, monkeypatch):
    app.move("B")
    before = claude.entry()

    def full(state):
        raise OSError("disk full")

    monkeypatch.setattr(H, "_save_state", full)
    assert H.repair("claude-code", H.mcp_launch())[0]["ok"] is False
    assert claude.entry() == before


def test_repair_does_not_turn_zcodes_mcp_switch_back_on(home, app):
    (home / ".zcode").mkdir()
    app.install("A")
    H.connect("zcode")
    f = home / ".zcode" / "cli" / "config.json"
    d = json.loads(f.read_text(encoding="utf-8"))
    d["features"]["mcp"] = False
    f.write_text(json.dumps(d), encoding="utf-8")
    new = app.move("B")
    H.sync()
    d = json.loads(f.read_text(encoding="utf-8"))
    assert d["features"]["mcp"] is False
    assert d["mcp"]["servers"]["tavotto"]["command"] == new["command"]


# ------------------------------------------------------------------ 临时位置
def _fake_volume(monkeypatch, *, read_only):
    class Stat:
        f_flag = 1 if read_only else 0

    monkeypatch.setattr(H.sys, "platform", "darwin")
    monkeypatch.setattr(H.os, "ST_RDONLY", 1, raising=False)
    monkeypatch.setattr(H.os, "statvfs", lambda p: Stat, raising=False)


@pytest.mark.parametrize(
    ("command", "read_only", "temp"),
    [
        ("/Volumes/Tavotto/Tavotto.app/Contents/x/tavotto-cli", True, True),
        ("/Volumes/ExternalSSD/Applications/Tavotto.app/Contents/x/tavotto-cli", False, False),
        ("/private/var/folders/q/AppTranslocation/U/d/Tavotto.app/x/tavotto-cli", False, True),
        ("/Applications/Tavotto.app/Contents/x/tavotto-cli", True, False),
    ],
)
def test_only_a_disk_image_or_a_translocated_app_is_a_temp_location(
    monkeypatch, command, read_only, temp
):
    _fake_volume(monkeypatch, read_only=read_only)
    assert H.running_from_temp_location(command) is temp


def test_a_temp_location_is_never_written_into_an_editor(home, app, monkeypatch):
    _make_hosts(home)
    app.install("A")
    H.connect("cursor")
    app.move("AppTranslocation")
    monkeypatch.setattr(H, "running_from_temp_location", lambda c: "AppTranslocation" in c)
    before = _snapshot(home)
    res = H.connect("cursor")
    assert not res["ok"] and res["error_code"] == H.ERR_TEMP_LOCATION
    assert _rows(H.sync())["cursor"]["state"] == "not_connected"
    assert _snapshot(home) == before


# ------------------------------------------------------------------ 备份
def test_backups_are_capped_but_the_original_is_always_kept(tmp_path, monkeypatch):
    f = tmp_path / "mcp.json"
    f.write_text('{"n": "original"}', encoding="utf-8")
    other = tmp_path / "mcp.json.bak"
    other.write_text("user's own", encoding="utf-8")

    class Clock(H._dt.datetime):
        n = 0

        @classmethod
        def now(cls, tz=None):
            cls.n += 1
            return cls(2026, 12, 11, 10, 0, cls.n)

    monkeypatch.setattr(H._dt, "datetime", Clock)
    for i in range(6):
        assert H.merge_json_file(f, lambda d, i=i: d.update(n=i), what="config")["ok"]
    backups = sorted(tmp_path.glob("mcp.json.tavotto-backup-*"))
    assert [json.loads(b.read_text())["n"] for b in backups] == ["original", 3, 4]
    assert other.read_text(encoding="utf-8") == "user's own"


@pytest.mark.skipif(os.name == "nt" or os.geteuid() == 0, reason="要 POSIX 权限且非 root")
def test_a_program_it_may_not_look_at_is_not_called_gone(tmp_path):
    locked = tmp_path / "locked"
    locked.mkdir()
    (locked / "tavotto-cli").write_text("x", encoding="utf-8")
    entry = {"command": str(locked / "tavotto-cli"), "args": ["mcp"]}
    locked.chmod(0)
    try:
        assert not H._points_nowhere(entry)
    finally:
        locked.chmod(0o755)
    (locked / "tavotto-cli").unlink()
    assert H._points_nowhere(entry)


def test_a_vanished_interpreter_counts_as_gone(tmp_path):
    args = ["-m", "tavotto", "mcp"]
    assert H._points_nowhere({"command": str(tmp_path / "venv" / "python"), "args": args})
    assert not H._points_nowhere({"command": sys.executable, "args": args})


# ------------------------------------------------------------------ 卸载清理
def test_uninstalling_removes_what_it_wrote_everywhere(home, app):
    _make_hosts(home)
    app.install("A")
    (home / ".cursor" / "mcp.json").write_text(
        json.dumps({"mcpServers": {"other": {"command": "x"}}}), encoding="utf-8"
    )
    for h in FILE_HOSTS:
        H.connect(h)
    _edit_cursor(home, disabled=True)  # 用户改过别的字段也一样：程序没了它就起不来
    res = H.disconnect_all()
    assert res["ok"] and {r["id"] for r in res["hosts"]} == set(FILE_HOSTS)
    for h in FILE_HOSTS:
        assert not any(_entries(h)), h
    d = json.loads((home / ".cursor" / "mcp.json").read_text(encoding="utf-8"))
    assert d["mcpServers"] == {"other": {"command": "x"}}
    assert not (home / ".cursor" / "skills" / "tavotto-figure").exists()
    assert H.disconnect_all()["hosts"] == []  # 再跑一次没有可做的


def test_uninstalling_one_copy_leaves_the_other_copys_editors_alone(home, app, monkeypatch):
    _make_hosts(home)
    first = app.install("Tavotto")
    for h in FILE_HOSTS:
        H.connect(h)
    app.install("TavottoBeta")
    monkeypatch.setattr(H, "_codex_connected", lambda: True)
    from tavotto.engine import locate

    monkeypatch.setattr(locate, "read_manifest", lambda: {"cli": first["command"]})
    monkeypatch.setattr(H, "_codex_disconnect", lambda: pytest.fail("插件归另一份"))
    before = _snapshot(home)
    assert H.disconnect_all()["hosts"] == []
    assert _snapshot(home) == before


def test_the_skill_stays_while_the_other_copy_is_still_connected_there(home, app):
    """TRAE 连着一份、TRAE CN 连着另一份：技能按家删，卸载一份不许让另一份没了说明。"""
    for d in (H._appdata() / "Trae" / "User", H._appdata() / "Trae CN" / "User"):
        d.mkdir(parents=True)
    skills = [home / d / "skills" / "tavotto-figure" for d in (".trae", ".trae-cn")]
    for s in skills:
        s.parent.parent.mkdir()
    first = app.install("Tavotto")
    H.connect("trae")
    beta = app.install("TavottoBeta")
    f = H._appdata() / "Trae CN" / "User" / "mcp.json"
    d = json.loads(f.read_text(encoding="utf-8"))
    d["mcpServers"]["tavotto"]["command"] = beta["command"]
    f.write_text(json.dumps(d), encoding="utf-8")
    app.mp.setattr(H, "mcp_launch", lambda: first)
    assert [r["id"] for r in H.disconnect_all()["hosts"]] == ["trae"]
    assert sorted(bool(e) for e in _entries("trae")) == [False, True]
    assert all(s.exists() for s in skills)
    app.mp.setattr(H, "mcp_launch", lambda: beta)
    H.disconnect_all()
    assert not any(s.exists() for s in skills)


def test_uninstalling_leaves_edited_skills_and_foreign_entries(home, app):
    _make_hosts(home)
    app.install("A")
    H.connect("cursor")
    H.connect("workbuddy")
    skill = home / ".cursor" / "skills" / "tavotto-figure" / "SKILL.md"
    skill.write_text("mine", encoding="utf-8")
    f = home / ".workbuddy" / "mcp.json"
    f.write_text('{"mcpServers": {"tavotto": {"command": "npx", "args": ["w"]}}}', encoding="utf-8")
    before = f.read_bytes()
    assert [r["id"] for r in H.disconnect_all()["hosts"]] == ["cursor"]
    assert skill.read_text(encoding="utf-8") == "mine" and f.read_bytes() == before


def test_uninstalling_covers_claude_code_and_the_codex_plugin(home, app, monkeypatch):
    from tavotto.engine import locate

    launch = app.install("A")
    (home / ".claude.json").write_text(
        json.dumps({"mcpServers": {"tavotto": launch}}), encoding="utf-8"
    )
    calls = []
    monkeypatch.setattr(H, "_claude_argv", lambda: ["claude"])
    monkeypatch.setattr(H, "_run", lambda argv, timeout=120: calls.append(argv) or (0, ""))
    monkeypatch.setattr(H, "_codex_connected", lambda: True)
    monkeypatch.setattr(locate, "read_manifest", lambda: {"cli": launch["command"]})
    monkeypatch.setattr(H, "_codex_disconnect", lambda: [H._step("plugin", ok=True)])
    assert [r["id"] for r in H.disconnect_all()["hosts"]] == ["claude-code", "codex"]
    assert ["claude", "mcp", "remove", "--scope", "user", "tavotto"] in calls


def test_one_broken_host_does_not_stop_the_uninstall(home, app, monkeypatch, capsys):
    _make_hosts(home)
    app.install("A")
    for h in FILE_HOSTS:
        H.connect(h)
    real = H._disconnect_own

    def boom(host, launch):
        if host == "cursor":
            raise RuntimeError("x")
        return real(host, launch)

    monkeypatch.setattr(H, "_disconnect_own", boom)
    capsys.readouterr()
    assert H.cli(["disconnect-all", "--json"]) == 1
    rows = _rows(json.loads(capsys.readouterr().out))
    assert rows.pop("cursor")["state"] == "failed"
    assert all(r["state"] == "disconnected" for r in rows.values()) and len(rows) == 6


def test_uninstalling_leaves_the_users_own_script_run_by_the_same_interpreter(
    home, app, monkeypatch
):
    """从源码 / pip 跑时命令是 Python 解释器：路径相同不等于是 Tavotto 那一条。"""
    _make_hosts(home)
    monkeypatch.setattr(
        H, "mcp_launch", lambda: {"command": sys.executable, "args": ["-m", "tavotto", "mcp"]}
    )
    f = home / ".cursor" / "mcp.json"
    mine = {"command": sys.executable, "args": ["my_server.py"]}
    f.write_text(json.dumps({"mcpServers": {"tavotto": mine}}), encoding="utf-8")
    assert H.disconnect_all()["hosts"] == []
    assert _entries("cursor") == [mine]


def test_uninstalling_also_forgets_an_unfinished_claude_code_repair(claude, app):
    app.move("B")
    claude.broken = True
    H.sync()
    claude.broken = False
    H.disconnect_all()
    H.sync()  # 重装后第一次打开
    assert claude.entry() is None
