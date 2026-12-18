"""浏览器模式「允许并运行」按项目 × 脚本记住（ADR 0127 修订 2026-12-18，ADR 0239 D4-4）。

授权的**依据**仍是「人在页面上点了」：记录只由 `_claim_confirm_native`（页面 cookie + 一次性 token 都核过、native 尝试接上）写入；
有记录时后端自己核它——键 = 项目 × 脚本路径，值 = 那一份脚本字节（`script_revision`）。记录只顶替**这一次点击**，
不顶替**人在页面上**：自动回退还要求这次运行的认领本身是页面 cookie 发起的（MCP / 本机凭据头发起的运行照旧出卡）。
看护的主语是「谁写记录、谁读记录、记录绑定了什么」，不是「按钮没出现」。
"""

# ruff: noqa: F811 — 夹具从兄弟文件导入复用，参数名与导入名相同
from __future__ import annotations

import pytest

from tavotto import app as m, security
from tavotto.engine import execpolicy, prepsession
from tavotto.engine.session_client import AUTH_HEADER
from test_execution_fallback import BLOCKED, _history  # noqa: F401
from test_execution_fallback_origin import (  # noqa: F401
    NONCE,
    SECRET,
    _restore_auth_config,
    _run,
    native,
)
from test_native_confirm_browser import KIND, _browser, _confirm, _kinds, blocked  # noqa: F401
from test_preparation_api import (  # noqa: F401
    _FakeWorker,
    _open,
    _project,
    client,
    fake_pool,
)
from test_preparation_session import SESSIONS, _action, _settle, sessions  # noqa: F401


def _root(report) -> str:
    return prepsession.SESSIONS.session(report["session_id"], report["project_id"]).project_root


def _rerun(client, report):
    """用户在同一个会话里再点一次「运行」。"""
    done = client.get(f"{SESSIONS}/{report['session_id']}").get_json()
    resp = client.post(
        f"{SESSIONS}/{report['session_id']}/actions",
        json={
            "action_id": _action(done, "run")["id"],
            "expected_config_revision": done["config_revision"],
        },
    )
    assert resp.status_code == 202, resp.get_json()
    return _settle(client, report["session_id"])


def _run_after_edit(client, pool):
    """脚本改过之后用户的真实路径：会话报失效 → 重新检查 → 再运行。"""
    pool["error"] = BLOCKED
    report = client.post(SESSIONS, json={"script": "fig.py"}).get_json()
    if "recheck" in _kinds(report):
        resp = client.post(
            f"{SESSIONS}/{report['session_id']}/actions",
            json={
                "action_id": _action(report, "recheck")["id"],
                "expected_config_revision": report["config_revision"],
            },
        )
        assert resp.status_code in (200, 202), resp.get_json()
        report = client.get(f"{SESSIONS}/{report['session_id']}").get_json()
    resp = client.post(
        f"{SESSIONS}/{report['session_id']}/actions",
        json={
            "action_id": _action(report, "run")["id"],
            "expected_config_revision": report["config_revision"],
        },
    )
    assert resp.status_code == 202, resp.get_json()
    return _settle(client, report["session_id"])


@pytest.fixture
def remembered(client, blocked):
    """点过一次「允许并运行」之后的状态。"""
    report = blocked["report"]
    assert _confirm(client, report).status_code == 202
    _settle(client, report["session_id"])
    return {**blocked, "root": _root(report)}


# ---------------------------------------------------------------- 记住


def test_a_page_confirmation_writes_the_project_by_script_record(remembered):
    root = remembered["root"]
    assert [g["script"] for g in execpolicy.grants_listing(root)] == ["fig.py"]
    # 只存脚本路径 + 字节摘要，不含可执行信息；不动 safe_only 那一键、不写 nativeperm
    assert execpolicy.decided(root) is False


def test_a_refused_click_writes_nothing(client, blocked, monkeypatch):
    report = blocked["report"]
    monkeypatch.setenv(execpolicy.FALLBACK_ENV, "0")
    assert _confirm(client, report).status_code == 409
    assert execpolicy.grants_listing(_root(report)) == []
    assert blocked["native"]["calls"] == []


def test_a_wrong_token_writes_nothing(client, blocked):
    report = blocked["report"]
    assert _confirm(client, report, token="nope").status_code == 403
    assert execpolicy.grants_listing(_root(report)) == []


def test_a_header_only_click_writes_nothing(client, blocked):
    report = blocked["report"]
    client.delete_cookie(security.COOKIE_NAME)
    assert _confirm(client, report, headers={AUTH_HEADER: SECRET}).status_code == 403
    assert execpolicy.grants_listing(_root(report)) == []


# ---------------------------------------------------------------- 记住之后不再要点


def test_the_next_page_run_falls_back_without_a_card(client, remembered):
    native = remembered["native"]
    assert len(native["calls"]) == 1
    remembered["pool"]["error"] = BLOCKED
    again = _rerun(client, remembered["report"])
    assert KIND not in _kinds(again)
    assert len(native["calls"]) == 2 and again["phase"] == "completed"
    hist = _history(again)[-2:]
    assert [h["profile"] for h in hist] == ["safe", "native"]
    assert not hist[0].get("declined")  # 不是「没回退」，是按记录回退了


def test_a_new_session_in_the_same_project_is_also_remembered(client, tmp_path, remembered):
    """记录在项目设置里，不在会话里：重新打开 / 新会话照样生效。"""
    remembered["pool"]["error"] = BLOCKED
    fresh = _run(client, tmp_path, remembered["pool"])
    assert KIND not in _kinds(fresh)
    assert len(remembered["native"]["calls"]) == 2


# ---------------------------------------------------------------- 失效：换脚本 / 改字节 / 撤销


def test_changed_script_bytes_ask_again(client, tmp_path, remembered):
    root = remembered["root"]
    path = tmp_path / "p" / "fig.py"
    path.write_text(path.read_text("utf-8") + "# edited\n", encoding="utf-8")
    fresh = _run_after_edit(client, remembered["pool"])
    assert KIND in _kinds(fresh)
    assert len(remembered["native"]["calls"]) == 1
    assert execpolicy.grant_held(root, "fig.py", "no-such-revision") is False


def test_another_script_is_not_covered(client, remembered):
    root = remembered["root"]
    assert execpolicy.grant_held(root, "other.py", "anything") is False
    revision = execpolicy._grants(root)["fig.py"]["revision"]
    assert execpolicy.grant_held(root, "fig.py", revision) is True
    assert execpolicy.grant_held(root, "other.py", revision) is False
    assert execpolicy.grant_held(root, "fig.py", None) is False
    assert execpolicy.grant_held(root, None, revision) is False


def test_a_stale_schema_record_is_ignored(client, tmp_path, remembered):
    from tavotto.engine import config

    root = remembered["root"]
    grants = dict(execpolicy._grants(root))
    grants["fig.py"] = {**grants["fig.py"], "schema": execpolicy.GRANT_SCHEMA + 1}
    config.set_project_settings(root, {execpolicy.GRANTS_KEY: grants})
    remembered["pool"]["error"] = BLOCKED
    assert KIND in _kinds(_run(client, tmp_path, remembered["pool"]))


def test_revoking_brings_the_card_back(client, tmp_path, remembered):
    assert execpolicy.forget_grants(remembered["root"]) == 1
    remembered["pool"]["error"] = BLOCKED
    assert KIND in _kinds(_run(client, tmp_path, remembered["pool"]))
    assert len(remembered["native"]["calls"]) == 1


@pytest.mark.parametrize("how", ["set_mode_safe_only", "forget"])
def test_the_safe_only_entry_clears_the_records_and_they_do_not_come_back(
    client, tmp_path, remembered, how
):
    """撤销入口与 safe_only 同：切到 safe_only / forget 都清；切回 compatible 记录不复活。"""
    root = remembered["root"]
    if how == "set_mode_safe_only":
        execpolicy.set_mode(root, execpolicy.MODE_SAFE_ONLY)
        assert execpolicy.grants_listing(root) == []
        execpolicy.set_mode(root, execpolicy.MODE_COMPATIBLE)
    else:
        execpolicy.forget(root)
    assert execpolicy.grants_listing(root) == []
    remembered["pool"]["error"] = BLOCKED
    assert KIND in _kinds(_run(client, tmp_path, remembered["pool"]))
    assert len(remembered["native"]["calls"]) == 1


def test_safe_only_still_vetoes_a_record(client, tmp_path, remembered):
    """记录只顶替点击，不顶替策略：用户后来设了只用安全运行，记录（即使还在）也不回退。"""
    root = remembered["root"]
    grants = dict(execpolicy._grants(root))
    execpolicy.set_mode(root, execpolicy.MODE_SAFE_ONLY)
    from tavotto.engine import config

    config.set_project_settings(root, {execpolicy.GRANTS_KEY: grants})  # 模拟记录还在
    remembered["pool"]["error"] = BLOCKED
    final = _run(client, tmp_path, remembered["pool"])
    assert KIND not in _kinds(final)
    assert len(remembered["native"]["calls"]) == 1
    execpolicy.forget(root)


def test_the_ops_switch_still_vetoes_a_record(client, tmp_path, remembered, monkeypatch):
    monkeypatch.setenv(execpolicy.FALLBACK_ENV, "0")
    remembered["pool"]["error"] = BLOCKED
    final = _run(client, tmp_path, remembered["pool"])
    assert KIND not in _kinds(final)
    assert len(remembered["native"]["calls"]) == 1


# ---------------------------------------------------------------- 记录只顶替点击、不顶替「人在页面上」


def test_a_header_initiated_run_does_not_use_the_record(client, tmp_path, remembered):
    """本机凭据头（MCP / CLI / AI 修复工具链）发起的运行：有记录也不静默 native，仍记「不是桌面发起」。"""
    client.delete_cookie(security.COOKIE_NAME)
    remembered["pool"]["error"] = BLOCKED
    final = _run(client, tmp_path, remembered["pool"], headers={AUTH_HEADER: SECRET})
    assert len(remembered["native"]["calls"]) == 1
    assert _history(final)[0]["declined"] == "not_desktop_initiated"
    assert KIND not in _kinds(final)  # 这个读者不是页面：既没有静默回退、也没有确认动作


# ---------------------------------------------------------------- 前端不能凭字段绕过


@pytest.mark.parametrize(
    "field",
    ["remembered", "native_remembered", "user_confirmed", "page_confirmed", "grant", "confirmed"],
)
def test_self_reported_fields_on_a_run_are_rejected_and_nothing_runs(
    client, tmp_path, fake_pool, native, sessions, field
):
    _open(client, _project(tmp_path, "p"))
    _browser(client)
    fake_pool["error"] = BLOCKED
    report = client.post(SESSIONS, json={"script": "fig.py"}).get_json()
    resp = client.post(
        f"{SESSIONS}/{report['session_id']}/actions",
        json={
            "action_id": _action(report, "run")["id"],
            "expected_config_revision": report["config_revision"],
            field: True,
        },
    )
    assert resp.status_code == 400
    assert native["calls"] == []


def test_without_a_record_a_blocked_page_run_still_asks(
    client, tmp_path, fake_pool, native, sessions
):
    _open(client, _project(tmp_path, "p"))
    _browser(client)
    final = _run(client, tmp_path, fake_pool)
    assert KIND in _kinds(final) and native["calls"] == []


def test_a_hand_written_record_for_other_bytes_does_not_help(
    client, tmp_path, fake_pool, native, sessions
):
    """伪造记录（手改设置文件）也得是**这一份字节**的摘要；猜不中的值不放行。"""
    from tavotto.engine import config

    _open(client, _project(tmp_path, "p"))
    _browser(client)
    root = str(next(iter(m.PROJECTS.values())).path)
    config.set_project_settings(
        root,
        {
            execpolicy.GRANTS_KEY: {
                "fig.py": {"schema": execpolicy.GRANT_SCHEMA, "revision": "x", "granted_at": 1}
            }
        },
    )
    try:
        final = _run(client, tmp_path, fake_pool)
    finally:
        execpolicy.forget_grants(root)
    assert KIND in _kinds(final) and native["calls"] == []


# ---------------------------------------------------------------- 谁写、谁读


def test_only_the_session_service_writes_or_reads_the_record():
    """`remember_grant` / `grant_held` 的调用点只在 prepsession（app / MCP / CLI / fixtools 都没有）；写在确认认领里、读在 `_grant_held` 里。"""
    import ast
    from pathlib import Path

    src = Path(__file__).resolve().parent.parent / "src" / "tavotto"
    callers: dict[str, set[str]] = {}
    for path in src.rglob("*.py"):
        rel = path.relative_to(src).as_posix()
        for node in ast.walk(ast.parse(path.read_text("utf-8"))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr in ("remember_grant", "grant_held"):
                    callers.setdefault(node.func.attr, set()).add(rel)
    assert callers == {
        "remember_grant": {"engine/prepsession.py"},
        "grant_held": {"engine/prepsession.py"},
    }
    tree = ast.parse((src / "engine" / "prepsession.py").read_text("utf-8"))
    fn = next(
        n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "_grant_held"
    )
    assert "page" in {n.attr for n in ast.walk(fn) if isinstance(n, ast.Attribute)}


# ---------------------------------------------------------------- 读-改-写原子：撤销不会被并发的写入复活


def test_a_concurrent_revoke_is_not_resurrected_by_remember(tmp_path, monkeypatch):
    """remember 读到旧记录之后、写回之前，另一个线程 `set_mode`（清记录）：最终必须是空的，不能把旧记录连同新的写回。"""
    import threading
    import time as _time

    from tavotto.engine import config

    monkeypatch.setattr(config, "config_dir", lambda: tmp_path / "cfg")
    root = str(tmp_path / "proj")
    assert execpolicy.remember_grant(root, "old.py", "rev-old")

    read_done, release = threading.Event(), threading.Event()
    real_time = _time.time

    def slow_time():
        # 在 remember 已读到 old.py 之后被调用：停一下，给 set_mode 一个插进来的窗口
        read_done.set()
        release.wait(0.5)
        return real_time()

    monkeypatch.setattr(execpolicy.time, "time", slow_time)
    t = threading.Thread(target=execpolicy.remember_grant, args=(root, "new.py", "rev-new"))
    t.start()
    assert read_done.wait(5)
    revoker = threading.Thread(target=execpolicy.set_mode, args=(root, execpolicy.MODE_SAFE_ONLY))
    revoker.start()
    release.set()
    t.join(5)
    revoker.join(5)
    assert not t.is_alive() and not revoker.is_alive()
    assert execpolicy.grants_listing(root) == []
