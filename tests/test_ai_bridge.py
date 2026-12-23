"""编码 Agent 的 HTTP 面：`/api/ai/agents/<id>/…` 的行为与稳定错误码。

会话认证（ADR 0008）由 `tests/test_browser_auth.py` 统一看护；这里盯的是
「未知 id 一律拒」「禁用的 Agent 派不了活」「验证不过不落盘」这几条。
"""

import json

import pytest

from tavotto import app as app_module
from tavotto.engine import ai_agents, ai_bridge, config


@pytest.fixture
def client(monkeypatch):
    from tavotto import app as m

    m.app.config["TESTING"] = True
    ai_bridge.invalidate_capabilities()
    monkeypatch.setattr(ai_agents, "_run_probe", lambda argv, timeout=10: None)
    yield m.app.test_client()
    ai_bridge.invalidate_capabilities()


def _installed(monkeypatch):
    monkeypatch.setattr(
        ai_agents,
        "candidates",
        lambda agent, override=None: [ai_agents.CliCandidate(f"/x/{agent.id}", "path")],
    )
    monkeypatch.setattr(ai_agents, "probe_version", lambda argv: "v1")
    ai_bridge.invalidate_capabilities()


def _agent(body, agent_id):
    return next(a for a in body["agents"] if a["id"] == agent_id)


def test_capabilities_shape(client, monkeypatch):
    _installed(monkeypatch)
    body = client.get("/api/ai/capabilities?refresh=1").get_json()
    # taf_enabled：旧 TAF 开关（v1 表单与候选副本），只在 app 层并入（不在 engine_ai.capabilities 的缓存里）；默认关
    # data_figure_enabled：「从数据到图」自己的开关，与 taf_enabled 互相独立；1.0 起缺省为开
    # ai_fix_available：AI 环境修复任务能不能跑（ADR 0148 / 0149，同样只在 app 层并入；有可用的 API 连接或 Codex / Claude Code 即 true）
    # vendors / connections / locale_region：「连接 AI」视图（接口约定 2026-10-24；见 tests/test_ai_connections.py）
    assert set(body) == {
        "agents",
        "vendors",
        "connections",
        "locale_region",
        "endpoints",
        "presets",
        "oauth",
        "checked_at_ms",
        "taf_enabled",
        "data_figure_enabled",
        # 「让 AI 整理数据」此刻能不能用（ADR 0215 接线第 3 期，只在 app 层并入；两道开关 + 有整理能用的连接）
        "data_prepare_available",
        # 数据页「反馈绘图问题」入口开关（ADR 0231 一期，`ai.data_figure.feedback`，只在 app 层并入；默认关）
        "data_feedback_available",
        "ai_fix_available",
        # 「改图前先给我看修改方案」开关（ADR 0206 PR 4，只在 app 层并入；默认开）
        "change_plan_enabled",
        # 从零绘制机理图：抢先体验 / 人人可用（ADR 0223 修订 2026-12-24，只在 app 层并入）
        "mechanism_draw",
        # 提问回答用结构块（ADR 0245，只在 app 层并入；默认关）
        "answer_blocks_enabled",
        # 「转换时允许 AI 不受沙盒限制」（#1631）只在 Windows 并入
        *(("convert_unsandboxed_windows",) if app_module._IS_WINDOWS else ()),
    }
    assert body["ai_fix_available"] is True  # 上面装了（假的）Codex / Claude Code：D3 起 CLI 也能修
    assert body["taf_enabled"] is False
    assert body["data_figure_enabled"] is True  # 1.0 起缺省打开（与 taf_enabled 互相独立）
    # 上面装了（假的）已登录 Codex / Claude Code：整理经订阅 CLI 也能跑（ADR 0215 修订 2026-12-07）→ 可用
    assert body["data_prepare_available"] is True
    assert body["data_feedback_available"] is False  # 默认关
    assert body["change_plan_enabled"] is True
    assert isinstance(body["checked_at_ms"], int) and body["checked_at_ms"] > 0
    codex = _agent(body, "codex")
    for key in (
        "id",
        "display_name",
        "icon_key",
        "state",
        "installed",
        "enabled",
        "usable",
        "version",
        "executable_path",
        "path_override",
        "detection_source",
        "models",
        "default_model",
        "efforts",
        "default_effort",
        "endpoint",
        "active_endpoint_id",
        "features",
        "diagnostics",
    ):
        assert key in codex, key
    # 旧形状不再出现——不许悄悄留一份第二权威
    assert "providers" not in body and "settings" not in body
    assert "active" not in body


def test_unknown_agent_id_is_rejected_by_every_endpoint(client):
    for resp in (
        client.patch("/api/ai/agents/opencode", json={"enabled": True}),
        client.post("/api/ai/agents/opencode/install"),
        client.get("/api/ai/agents/opencode/install"),
    ):
        assert resp.status_code == 400
        assert resp.get_json()["code"] == "ai_agent_unknown"


def test_toggle_enabled_returns_fresh_capabilities(client, monkeypatch):
    _installed(monkeypatch)
    client.get("/api/ai/capabilities?refresh=1")
    body = client.patch("/api/ai/agents/codex", json={"enabled": False}).get_json()
    codex = _agent(body, "codex")
    assert codex["enabled"] is False and codex["state"] == "disabled"
    assert codex["usable"] is False
    assert config.ai_agent_settings()["codex"]["enabled"] is False


def test_enabling_an_uninstalled_agent_is_refused(client, monkeypatch):
    monkeypatch.setattr(ai_agents, "candidates", lambda agent, override=None: [])
    ai_bridge.invalidate_capabilities()
    resp = client.patch("/api/ai/agents/codex", json={"enabled": True})
    assert resp.status_code == 409
    assert resp.get_json()["code"] == "ai_agent_not_installed"


def test_invalid_path_override_is_refused_and_nothing_is_written(client, monkeypatch):
    _installed(monkeypatch)
    resp = client.patch("/api/ai/agents/codex", json={"path_override": "/definitely/not/here"})
    assert resp.status_code == 409
    assert resp.get_json()["code"] == "ai_agent_executable_invalid"
    assert "path_override" not in config.ai_agent_settings().get("codex", {})


def test_clearing_path_override_is_an_explicit_action(client, tmp_path, monkeypatch):
    exe = tmp_path / "codex"
    exe.write_text("", encoding="utf-8")
    exe.chmod(0o755)  # 校验要求可执行位，fixture 得是真的
    monkeypatch.setattr(ai_agents, "probe_version_detailed", lambda argv: ("v1", None))
    monkeypatch.setattr(ai_agents, "probe_version", lambda argv: "v1")
    monkeypatch.setattr(
        ai_agents,
        "candidates",
        lambda agent, override=None: [
            ai_agents.CliCandidate(
                (override if override is not None else ai_agents.path_override(agent.id))
                or f"/x/{agent.id}",
                "custom" if (override or ai_agents.path_override(agent.id)) else "path",
            )
        ],
    )
    body = client.patch("/api/ai/agents/codex", json={"path_override": str(exe)}).get_json()
    assert _agent(body, "codex")["path_override"] == str(exe)
    body = client.patch("/api/ai/agents/codex", json={"path_override": ""}).get_json()
    assert _agent(body, "codex")["path_override"] is None


def test_run_refuses_a_disabled_agent(client, tmp_path, monkeypatch):
    """禁用只影响 Tavotto 用不用它——但这条判据必须在后端，
    不能只靠前端把它从选择器里藏掉。"""
    _installed(monkeypatch)
    client.get("/api/ai/capabilities?refresh=1")
    ai_bridge.set_agent_enabled("codex", False)
    with pytest.raises(ai_bridge.AgentError) as exc:
        ai_bridge.run("codex", "fig.py", "prompt", str(tmp_path))
    assert exc.value.code == "ai_agent_disabled"


def test_telemetry_agent_falls_back_to_the_enum_not_the_registry(client, monkeypatch):
    """遥测白名单取自 EVENTS 表，不是注册表。

    注册表一加第三个 Agent，「在注册表里」就恒真，那个 id 会被原样透出，
    而 capture() 只收表里那几个值 → 该 Agent 的调用被静默丢弃。
    （PR #128 评审 P2）
    """
    from tavotto.engine import telemetry

    allowed = telemetry.EVENTS["ai_assistant_invoked"]["agent"]["values"]
    assert set(allowed) == {"codex", "claude", "other"}

    import inspect

    from tavotto import app as m

    src = inspect.getsource(
        m._ai_run_impl
    )  # 路由函数只是包了一层「拒绝时后端删账本行」，真身在 _ai_run_impl
    # 判据必须来自 EVENTS 表；拿注册表当白名单是被这条用例挡住的写法
    assert 'EVENTS["ai_assistant_invoked"]["agent"]["values"]' in src
    assert "agent_ids()" not in src


def test_install_endpoints_never_take_a_package_name(client, monkeypatch):
    """请求体里塞包名不该有任何效果——包名只从适配器取。"""
    started: list[str] = []
    monkeypatch.setattr(
        ai_bridge,
        "start_install",
        lambda agent_id: started.append(agent_id) or {"status": "running"},
    )
    resp = client.post(
        "/api/ai/agents/codex/install", json={"package": "evil-package", "agent": "claude"}
    )
    assert resp.status_code == 200 and started == ["codex"]


def test_install_status_is_per_agent(client, monkeypatch):
    monkeypatch.setattr(ai_bridge, "_INSTALLS", {"codex": {"status": "running"}})
    assert client.get("/api/ai/agents/codex/install").get_json()["status"] == "running"
    assert client.get("/api/ai/agents/claude/install").get_json()["status"] == "idle"


def test_capabilities_response_is_not_cached(client, monkeypatch):
    _installed(monkeypatch)
    resp = client.get("/api/ai/capabilities")
    assert resp.headers["Cache-Control"] == "no-store"


def test_diagnostics_check_ids_follow_the_registry(client, monkeypatch):
    _installed(monkeypatch)
    checks = client.get("/api/diagnostics").get_json()["checks"]
    ids = {c["id"] for c in checks}
    assert {"cli_codex", "cli_claude"} <= ids
    label = next(c["label"] for c in checks if c["id"] == "cli_claude")
    assert label == "Claude Code CLI"  # 显示名来自注册表，不再靠 capitalize()


def test_readiness_details_never_leak_account_info(client, monkeypatch):
    """就绪检查读到的账号信息（邮箱 / 组织 / 订阅档）一个字节都不出现在
    capabilities 里——那是 API 响应，会进诊断包、会被贴进 issue。"""
    _installed(monkeypatch)
    monkeypatch.setattr(
        ai_agents,
        "_run_probe",
        lambda argv, timeout=10: (
            0,
            json.dumps(
                {"loggedIn": True, "email": "someone@example.com", "orgName": "Someone's Org"}
            ),
        ),
    )
    ai_bridge.invalidate_capabilities()
    blob = client.get("/api/ai/capabilities?refresh=1").get_data(as_text=True)
    assert "example.com" not in blob and "Someone" not in blob


class _StopAfterSnapshot(Exception):
    pass


def test_run_snapshots_a_script_registered_under_subdirectories(tmp_path, monkeypatch):
    """登记路径带子目录（`a/b/fig.py`）时快照照样建得出来（#502）。

    主语是**快照文件本身**：它在 SNAP_DIR 里、字节等于原脚本，sidecar 记的
    正是它。旧实现把整串 `a/b/fig.py` 拼进快照名，copy2 在 SNAP_DIR 下找
    不到 `…__a/b/` 这个父目录，FileNotFoundError。起 Agent 之前停下来即可。
    """
    project = tmp_path / "project"
    script = "DataSave/Figures/fig.py"
    (project / "DataSave" / "Figures").mkdir(parents=True)
    (project / script).write_bytes(b"print('fig')\r\n")
    snap_dir = tmp_path / "snapshots"
    monkeypatch.setattr(ai_bridge, "SNAP_DIR", snap_dir)
    monkeypatch.setattr(ai_bridge, "require_usable", lambda agent: None)

    def _stop(*a, **k):
        raise _StopAfterSnapshot

    monkeypatch.setattr(ai_bridge, "_build_prompt", _stop)
    with pytest.raises(_StopAfterSnapshot):
        ai_bridge.run("codex", script, "prompt", str(project))

    (sidecar,) = snap_dir.glob("*.json")
    meta = json.loads(sidecar.read_text(encoding="utf-8"))
    snap = snap_dir / f"{meta['id']}__fig.py"
    assert meta["snapshot"] == str(snap)
    assert snap.read_bytes() == b"print('fig')\r\n"
    assert meta["script"] == script


def test_run_registers_under_the_script_lock(tmp_path, monkeypatch):
    """改写 / 复原脚本持着脚本锁时（ADR 0110 §五），Agent 的「快照 + 登记」要等它落地：否则快照的是
    旧脚本，Agent 之后把确认过的改写覆盖掉（Codex 评 #730 P1）。"""
    import threading

    project = tmp_path / "project"
    project.mkdir()
    (project / "fig.py").write_bytes(b"print('old')\n")
    snap_dir = tmp_path / "snapshots"
    monkeypatch.setattr(ai_bridge, "SNAP_DIR", snap_dir)
    monkeypatch.setattr(ai_bridge, "require_usable", lambda agent: None)

    def _stop(*a, **k):
        raise _StopAfterSnapshot

    monkeypatch.setattr(ai_bridge, "_build_prompt", _stop)
    outcome: list[BaseException] = []

    def start():
        try:
            ai_bridge.run("codex", "fig.py", "prompt", str(project))
        except BaseException as exc:  # noqa: BLE001 —— 结论交回主线程判
            outcome.append(exc)

    with ai_bridge.script_guard(project / "fig.py"):
        t = threading.Thread(target=start, daemon=True)
        t.start()
        t.join(0.3)
        assert t.is_alive()  # 在等锁：还没快照
        assert not list(snap_dir.glob("*__fig.py"))
        (project / "fig.py").write_bytes(b"print('rewritten')\n")
    t.join(10)
    assert not t.is_alive() and isinstance(outcome[0], _StopAfterSnapshot)
    (snap,) = snap_dir.glob("*__fig.py")
    assert snap.read_bytes() == b"print('rewritten')\n"  # 快照的是落地之后的那份


def test_a_probe_started_before_invalidate_does_not_overwrite_the_cache(monkeypatch):
    """诊断超预算留在后台的探测（#512）跑完时，设置已经改过、缓存已经刷新：
    它读的是旧快照，不许把旧结论写回共享缓存。"""
    import threading
    import types

    from tavotto.engine import ai_agents

    ai_bridge.invalidate_capabilities()
    started, release = threading.Event(), threading.Event()
    version = {"v": "old"}

    def fake_caps(agent, saved, npm_available):
        seen = version["v"]
        if seen == "old":
            started.set()
            release.wait(10)
        return {"id": "fake", "version": seen}

    monkeypatch.setattr(ai_agents, "agents", lambda: [types.SimpleNamespace(id="fake")])
    monkeypatch.setattr(ai_bridge, "_agent_caps", fake_caps)
    monkeypatch.setattr(ai_bridge.ai_providers, "list_providers", lambda: [])

    stale: dict = {}
    t = threading.Thread(target=lambda: stale.update(ai_bridge.capabilities()))
    t.start()
    try:
        assert started.wait(10)
        version["v"] = "new"
        ai_bridge.invalidate_capabilities()
        fresh = ai_bridge.capabilities(refresh=True)
        assert fresh["agents"][0]["version"] == "new"
    finally:
        release.set()
        t.join(10)
    # 旧探测照样把它那一刻的结论交给了它的调用方……
    assert stale["agents"][0]["version"] == "old"
    # ……但共享缓存仍是刷新后的那份
    assert ai_bridge.capabilities()["agents"][0]["version"] == "new"
    ai_bridge.invalidate_capabilities()
