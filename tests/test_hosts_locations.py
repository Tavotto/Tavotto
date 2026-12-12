"""编辑器换了读配置的位置（ADR 0237 第三节）：Claude 商店版、VS Code 的 Copilot 智能体；以及 WorkBuddy 已装插件时不重复接。

主语：**编辑器正在读的那个文件**里有没有 tavotto——不是 Tavotto 以前写的那个文件。
"""

from __future__ import annotations

import json

import pytest

from tavotto.engine import brand, hostconnect as H

LOCAL = {H.SCOPE_ENV: H.SCOPE_LOCAL}


@pytest.fixture()
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    monkeypatch.setenv("APPDATA", str(h / "AppData" / "Roaming"))
    monkeypatch.setenv("LOCALAPPDATA", str(h / "AppData" / "Local"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(h / ".config"))
    monkeypatch.setenv("TAVOTTO_CONFIG_DIR", str(tmp_path / "tavotto-config"))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("COPILOT_HOME", raising=False)
    monkeypatch.setattr(H, "health", lambda launch, env: H._step("health", ok=True, detail="stub"))
    monkeypatch.setattr(H, "_claude_argv", lambda: None)
    monkeypatch.setattr(H, "_codex_connected", lambda: False)
    return h


def _row(res, host):
    return next(r for r in res["hosts"] if r["id"] == host)


def _tavotto(path, key="mcpServers"):
    return json.loads(path.read_text(encoding="utf-8")).get(key, {}).get("tavotto")


# ------------------------------------------------------------------ Claude 商店版
def _profile(d, live=True):
    d.mkdir(parents=True)
    if live:
        (d / "ant-did").write_text("id", encoding="utf-8")
    return d


def _packaged(local, family="Claude_pzs8sxrjxfjjc", **kw):
    return _profile(local / "Packages" / family / "LocalCache" / "Roaming" / "Claude", **kw)


def test_the_moved_out_profile_wins_and_the_emptied_package_folder_is_never_written(tmp_path):
    """往搬空的那份里新建文件，会让 Claude 把它当成更新的资料。"""
    moved = _profile(tmp_path / "Claude-Data" / "claude_pzs8sxrjxfjjc")
    _packaged(tmp_path, live=False)
    assert H._claude_packaged_profiles(tmp_path) == [moved]
    (tmp_path / "Packages/Claude_pzs8sxrjxfjjc/LocalCache/Roaming/Claude/ant-did").write_text("x")
    assert H._claude_packaged_profiles(tmp_path) == [moved]


def test_a_profile_still_inside_the_package_is_found_for_both_package_names(tmp_path):
    a = _packaged(tmp_path)
    b = _packaged(tmp_path, "AnthropicPBC.Claude_fnn82j28hfe8t")
    (tmp_path / "Claude-Data" / "claude_pzs8sxrjxfjjc").mkdir(parents=True)  # 建了还没搬过去
    assert set(H._claude_packaged_profiles(tmp_path)) == {a, b}


def test_no_store_build_means_the_old_place_only(tmp_path, home):
    assert H._claude_packaged_profiles(tmp_path) == []
    (H._appdata() / "Claude").mkdir(parents=True)
    (target,) = H._claude_desktop_targets()
    assert target.path.parent == H._appdata() / "Claude" and not target.legacy


def test_connecting_writes_the_file_the_store_build_reads(home, tmp_path, monkeypatch):
    live = _profile(tmp_path / "local" / "Claude-Data" / "claude_pzs8sxrjxfjjc")
    monkeypatch.setattr(H, "_claude_desktop_profiles", lambda: [live])
    assert H.connect("claude-desktop")["ok"]
    assert _tavotto(live / "claude_desktop_config.json")["env"] == LOCAL
    assert not (H._appdata() / "Claude").exists()  # 没有旧目录就不凭空建
    assert _row(H.list_hosts(), "claude-desktop")["connected"]


def test_someone_who_connected_before_the_store_build_is_carried_over_once(
    home, tmp_path, monkeypatch
):
    (H._appdata() / "Claude").mkdir(parents=True)
    project = home / "papers"
    project.mkdir()
    assert H.connect("claude-desktop", str(project))["ok"]
    H._hosts_state_path().unlink()  # 旧版 Tavotto 接的：没有「补过」的记录
    live = _profile(tmp_path / "local" / "Claude-Data" / "claude_pzs8sxrjxfjjc")
    monkeypatch.setattr(H, "_claude_desktop_profiles", lambda: [live])
    assert not _row(H.list_hosts(), "claude-desktop")["connected"]  # 实际读的那份里没有
    H.sync()
    cfg = live / "claude_desktop_config.json"
    assert _tavotto(cfg)["env"] == {H.ROOTS_ENV: str(project.resolve())}  # 授权范围不放宽
    assert _row(H.list_hosts(), "claude-desktop")["connected"]
    cfg.write_text('{"mcpServers": {}}', encoding="utf-8")  # 用户自己删了
    H.sync()
    assert _tavotto(cfg) is None


# ------------------------------------------------------------------ VS Code
@pytest.mark.parametrize("app", ["Code", "Code - Insiders"])
def test_vscode_writes_the_copilot_file_in_the_shape_vscode_itself_writes(home, app):
    user = H._appdata() / app / "User"
    user.mkdir(parents=True)
    assert H.connect("vscode")["ok"]
    launch = H.mcp_launch()
    assert _tavotto(home / ".copilot" / "mcp-config.json") == {
        "type": "stdio",
        "command": launch["command"],
        "args": launch["args"],
        "env": LOCAL,
        "tools": ["*"],
    }
    assert _tavotto(user / "mcp.json", "servers")["env"] == {}
    assert _row(H.list_hosts(), "vscode")["connected"]
    assert H.disconnect("vscode")["ok"]
    assert _tavotto(home / ".copilot" / "mcp-config.json") is None
    assert _tavotto(user / "mcp.json", "servers") is None


def test_copilot_home_moves_the_file(home, tmp_path, monkeypatch):
    (H._appdata() / "Code" / "User").mkdir(parents=True)
    monkeypatch.setenv("COPILOT_HOME", str(tmp_path / "elsewhere"))
    H.connect("vscode")
    assert _tavotto(tmp_path / "elsewhere" / "mcp-config.json")
    assert not (home / ".copilot" / "mcp-config.json").exists()


def test_vscode_migrating_the_old_file_away_still_counts_as_connected(home):
    user = H._appdata() / "Code" / "User"
    user.mkdir(parents=True)
    H.connect("vscode")
    (user / "mcp.json").write_text('{"servers": {}}', encoding="utf-8")
    assert _row(H.list_hosts(), "vscode")["connected"]
    H.sync()
    assert _tavotto(user / "mcp.json", "servers") is None  # 旧位置不补


def test_an_editor_never_connected_is_not_filled(home):
    (H._appdata() / "Code" / "User").mkdir(parents=True)
    H.sync()
    assert not (home / ".copilot").exists()


def test_connect_that_repairs_the_old_file_also_fills_the_new_one(home, tmp_path, monkeypatch):
    """点「接入」时旧位置那条正好失效：就地修完还要补新位置，不能只修旧的就记成「补过」。"""
    (H._appdata() / "Code" / "User").mkdir(parents=True)
    gone, new = tmp_path / "A" / "tavotto-cli", tmp_path / "B" / "tavotto-cli"
    new.parent.mkdir()
    new.write_text("x", encoding="utf-8")
    old_launch = {"command": str(gone), "args": ["mcp"]}
    legacy = next(t for t in H._FILE_HOSTS["vscode"].targets() if t.legacy)
    env = {H.ROOTS_ENV: "/p"}
    H.merge_json_file(
        legacy.path, H._target_mutate(legacy, legacy.entry(old_launch, env)), what="config"
    )
    monkeypatch.setattr(H, "mcp_launch", lambda: {"command": str(new), "args": ["mcp"]})
    assert H.connect("vscode")["ok"]
    copilot = home / ".copilot" / "mcp-config.json"
    got = _tavotto(copilot)
    assert got and got["command"] == str(new) and got.get("env") == env
    assert _row(H.list_hosts(), "vscode")["connected"]


# ------------------------------------------------------------------ WorkBuddy 插件
def _workbuddy_plugin(home, *, enabled=True, ref=brand.CLAUDE_PLUGIN_REF, installed=True):
    root = home / ".workbuddy"
    (root / "plugins").mkdir(parents=True)
    (root / "plugins" / "installed_plugins.json").write_text(
        json.dumps({"version": 2, "plugins": {ref: [{"scope": "user"}]} if installed else {}}),
        encoding="utf-8",
    )
    (root / "settings.json").write_text(
        json.dumps({"enabledPlugins": {ref: enabled}}), encoding="utf-8"
    )
    return root


def test_workbuddy_with_the_plugin_gets_no_second_tavotto(home):
    root = _workbuddy_plugin(home)
    res = H.connect("workbuddy")
    assert res["ok"] and any(s.get("detail") == H.PLUGIN_DETAIL for s in res["steps"])
    assert _row(H.list_hosts(), "workbuddy")["connected"]
    assert _row(H.sync(), "workbuddy")["skill"] == "plugin"
    assert not (root / "mcp.json").exists() and not (root / "mcp-approvals.json").exists()
    assert not (root / "skills").exists()


@pytest.mark.parametrize("kw", [{"enabled": False}, {"ref": "other@tavotto"}, {"installed": False}])
def test_a_disabled_or_unrelated_plugin_does_not_count(home, kw):
    root = _workbuddy_plugin(home, **kw)
    assert not _row(H.list_hosts(), "workbuddy")["connected"]
    assert H.connect("workbuddy")["ok"]
    assert _tavotto(root / "mcp.json")


# ------------------------------------------------------------------ ZCode 插件
@pytest.mark.parametrize(
    ("enabled", "installed", "as_map", "counts"),
    [
        (True, True, False, True),
        (True, True, True, True),
        (False, True, False, False),
        (True, False, False, False),
    ],
)
def test_zcode_with_the_plugin_gets_no_second_tavotto(home, enabled, installed, as_map, counts):
    cli = home / ".zcode" / "cli"
    (cli / "plugins").mkdir(parents=True)
    ref = brand.CLAUDE_PLUGIN_REF
    records = [{"id": "other@x"}, *([{"id": ref}] if installed else [])]
    (cli / "plugins" / "installed_plugins.json").write_text(
        json.dumps({"plugins": {r["id"]: [r] for r in records} if as_map else records}),
        encoding="utf-8",
    )
    cfg = cli / "config.json"
    cfg.write_text(json.dumps({"plugins": {"enabledPlugins": {ref: enabled}}}), encoding="utf-8")
    before = cfg.read_bytes()
    assert _row(H.list_hosts(), "zcode")["connected"] is counts
    assert H.connect("zcode")["ok"]
    assert (cfg.read_bytes() == before) is counts
    assert _row(H.list_hosts(), "zcode").get("via_plugin", False) is counts
