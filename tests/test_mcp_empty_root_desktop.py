"""宿主交来空文件夹时并入桌面当前项目（ADR 0009 §1c，维护者 2026-12-16；WorkBuddy 1.0.0 验收发现）。

主语：**MCP 服务端这条连接的授权边界**，在每次 `check_scope` / `_judge_path` 的那一刻——一条路径允不允许。
WorkBuddy 在用户没选工作目录时给每个任务新建一个空文件夹当 cwd，它按来源 5 成了唯一授权根，桌面里打开的项目全
`path_out_of_scope`。修法是并集：空文件夹仍是根，再加上桌面此刻打开着的项目。

钉死的几条：

* 并集，不是替换；只对来源 cwd / 工作区变量 / roots/list 生效；显式 `TAVOTTO_MCP_ROOTS`、用户确认的目录、本机兜底不适用；
* 「空」在连接初始化时判一次并冻结，已放行的桌面项目本连接内只增不减；
* 桌面不可用（没凭据、pid 已死、拒连、超时、401 / 404、坏 JSON、旧引擎）一律静默等同「没有桌面项目」，不扩范围；
* 桌面项目这一档比普通根更严：丢主目录及其上级，逐段过凭据黑名单；
* 假桌面是本进程里起的回环 HTTP 服务 + 临时 `handoff-status-*.json`，绝不探真实 5089。
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = ROOT / "codex-plugin" / "mcp"
sys.path.insert(0, str(PLUGIN))

from tavotto.engine import session_client  # noqa: E402
from tavotto_mcp import bridge, nextstep, roots  # noqa: E402
from tavotto_mcp.roots import (  # noqa: E402
    DESKTOP_APPLIED,
    DESKTOP_NO_PROJECT,
    DESKTOP_NOT_APPLICABLE,
    DESKTOP_NOT_EMPTY,
    DESKTOP_OFF,
    ROOTS_ENV,
    SCOPE_ENV,
    SCOPE_LOCAL,
    WORKSPACE_ENVS,
    RootAuthority,
    is_effectively_empty,
)

TOKEN = "scoped-token-for-test"


def _real(p) -> str:
    return os.path.realpath(str(p))


# ------------------------------- 假桌面 -------------------------------------
class FakeDesktop:
    """回环上的假 sidecar：按 `mode` 回应；记下每一次请求（方法、路径、凭据头）。"""

    def __init__(self, session_dir: Path):
        self.session_dir = session_dir
        self.projects: list[str] = []
        self.status = 200
        self.raw: bytes | None = None  # 非 None 时原样当响应体（坏 JSON）
        self.delay = 0.0
        self.requests: list[tuple[str, str, str | None]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):  # noqa: D401
                pass

            def do_GET(self):  # noqa: N802
                outer.requests.append(
                    ("GET", self.path, self.headers.get(session_client.AUTH_HEADER))
                )
                if outer.delay:
                    time.sleep(outer.delay)
                body = (
                    outer.raw
                    if outer.raw is not None
                    else json.dumps(
                        {
                            "projects": outer.projects,
                            "default": outer.projects[0] if outer.projects else None,
                        }
                    ).encode()
                )
                self.send_response(outer.status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def publish(self, *, pid: int | None = None, port: int | None = None) -> None:
        self.session_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "port": self.port if port is None else port,
            "pid": os.getpid() if pid is None else pid,
            "token": TOKEN,
            "scope": session_client.STATUS_SCOPE,
            "created": time.time(),
        }
        path = self.session_dir / f"handoff-status-{payload['port']}.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        if os.name == "posix":
            os.chmod(path, 0o600)

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def world(tmp_path, monkeypatch):
    """home、一个空的宿主 cwd、一个桌面项目 P、假桌面；已 chdir 进空 cwd、授权根复位。"""
    h = tmp_path / "home"
    (h / ".ssh").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(h))
    for name in ("USERPROFILE", "HOMEDRIVE", "HOMEPATH"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(bridge, "home_dirs", lambda: (_real(h),))
    monkeypatch.setattr(roots, "home_dirs", lambda: (_real(h),))
    for name in (ROOTS_ENV, SCOPE_ENV, *WORKSPACE_ENVS):
        monkeypatch.delenv(name, raising=False)
    (tmp_path / "plugin").mkdir()
    cwd = h / "WorkBuddy" / "20261216001122"  # 新建的空文件夹（宿主的任务目录）
    cwd.mkdir(parents=True)
    monkeypatch.chdir(cwd)
    project = h / "papers" / "figs"
    project.mkdir(parents=True)
    other = h / "elsewhere"
    other.mkdir()
    monkeypatch.setattr(roots, "DESKTOP_QUERY_TTL_S", 0.0)  # 每次都问：断言看得到变化
    desktop = FakeDesktop(tmp_path / "session")
    monkeypatch.setattr(session_client, "session_dir", lambda: str(desktop.session_dir))
    desktop.projects = [str(project)]
    desktop.publish()
    bridge._ROOT_AUTHORITY.reset()
    bridge._ROOT_AUTHORITY.observe_client("2025-11-25", {}, {"name": "workbuddy"})
    w = type("World", (), {})()
    w.home, w.cwd, w.project, w.other, w.desktop, w.tmp = h, cwd, project, other, desktop, tmp_path
    yield w
    desktop.close()
    bridge._ROOT_AUTHORITY.reset()


def _fresh(world, **caps) -> RootAuthority:
    """另起一个授权对象（不是桥里那个），接同一个假桌面；已初始化。"""
    a = RootAuthority(str(world.tmp / "plugin"))
    a.set_desktop_provider(bridge._desktop_open_projects)
    a.observe_client("2025-11-25", caps, {"name": "host"})
    return a


def _scope_code(path) -> str | None:
    try:
        bridge.check_scope(str(path))
    except bridge.BridgeError as exc:
        return exc.code
    return None


# ------------------------------- 判空 ---------------------------------------
@pytest.mark.parametrize(
    "names, expected",
    [
        ([], True),
        ([".DS_Store"], True),
        ([".git", ".codebuddy", ".workbuddy"], True),
        (["Thumbs.db", "desktop.ini", "~$draft.docx"], True),
        (["THUMBS.DB"], True),
        (["a.py"], False),
        ([".DS_Store", "a.py"], False),
        (["notes"], False),  # 只含（空）子目录：宁可保守
    ],
)
def test_effectively_empty_table(tmp_path, names, expected):
    for n in names:
        (tmp_path / n).mkdir() if n == "notes" else (tmp_path / n).write_text("", encoding="utf-8")
    assert is_effectively_empty(str(tmp_path)) is expected


def test_unreadable_directory_counts_as_not_empty(tmp_path, monkeypatch):
    def boom(path):
        raise PermissionError(path)

    monkeypatch.setattr(os, "scandir", boom)
    assert is_effectively_empty(str(tmp_path)) is False  # 读失败 = 不空（失败封闭）


# ------------------------------- 并集（A / B / C） ---------------------------
def test_empty_cwd_unions_the_open_desktop_project(world):
    snap = bridge._ROOT_AUTHORITY.snapshot()
    assert snap.roots == (_real(world.cwd), _real(world.project))
    assert snap.source == "cwd+desktop_project"
    assert _scope_code(world.project / "fig.py") is None  # A：桌面项目里的路径
    assert _scope_code(world.cwd / "new" / "plot.py") is None  # B：空文件夹本身仍是根
    # 请求带的是 scoped token、GET、只读端点，不是别的东西
    assert world.desktop.requests
    assert all(
        r == ("GET", session_client.OPEN_PROJECTS_PATH, TOKEN) for r in world.desktop.requests
    )


def test_a_path_in_neither_is_refused_with_the_desktop_aware_code(world):
    code = _scope_code(world.other / "x.py")
    assert code == "workspace_empty_desktop_other"
    with pytest.raises(bridge.BridgeError) as exc:
        bridge.check_scope(str(world.other / "x.py"))
    extra = exc.value.extra
    assert extra["disposition"] == "narrow_the_path"
    assert extra["roots"] == [_real(world.cwd), _real(world.project)]
    assert "空文件夹" in str(exc.value) and extra["message_en"].startswith("This workspace")
    assert extra["recovery_en"] and extra["recovery"]


@pytest.mark.parametrize("hidden_only", [[".DS_Store"], [".git"]])
def test_hidden_entries_do_not_make_the_folder_non_empty(world, hidden_only):
    for n in hidden_only:
        (world.cwd / n).write_text("", encoding="utf-8")
    bridge._ROOT_AUTHORITY.observe_client("2025-11-25", {}, {"name": "workbuddy"})
    assert bridge._ROOT_AUTHORITY.snapshot().source == "cwd+desktop_project"
    assert bridge._ROOT_AUTHORITY.desktop_state() == DESKTOP_APPLIED


def test_a_non_empty_cwd_changes_nothing_and_never_asks_the_desktop(world):
    (world.cwd / "plot.py").write_text("x = 1\n", encoding="utf-8")
    bridge._ROOT_AUTHORITY.observe_client("2025-11-25", {}, {"name": "workbuddy"})
    snap = bridge._ROOT_AUTHORITY.snapshot()
    assert snap.roots == (_real(world.cwd),) and snap.source == "cwd"
    assert _scope_code(world.project / "fig.py") == "path_out_of_scope"
    assert world.desktop.requests == []  # F：完全不变，连问都不问
    assert bridge._ROOT_AUTHORITY.desktop_state() == DESKTOP_NOT_EMPTY


def test_several_open_projects_are_all_allowed(world):
    second = world.home / "papers" / "second"
    second.mkdir()
    world.desktop.projects = [str(world.project), str(second)]
    snap = bridge._ROOT_AUTHORITY.snapshot()
    assert snap.roots == (_real(world.cwd), _real(world.project), _real(second))
    assert _scope_code(second / "fig.py") is None


# ------------------------------- 来源矩阵 -----------------------------------
def test_explicit_roots_env_is_untouched_even_when_it_is_an_empty_dir(world, monkeypatch):
    monkeypatch.setenv(ROOTS_ENV, str(world.cwd))
    a = _fresh(world)
    snap = a.snapshot()
    assert snap.source == "explicit_env" and snap.roots == (_real(world.cwd),)
    assert world.desktop.requests == [] and a.desktop_state() == DESKTOP_NOT_APPLICABLE


def test_a_user_confirmed_empty_directory_is_not_widened(world):
    a = _fresh(world, elicitation={})
    assert a.accept_user_binding(_real(world.cwd))
    snap = a.snapshot()
    assert snap.source == "user_elicitation" and snap.roots == (_real(world.cwd),)
    assert world.desktop.requests == []


def test_local_scope_is_not_widened(world, monkeypatch):
    monkeypatch.setenv(SCOPE_ENV, SCOPE_LOCAL)
    a = _fresh(world)
    assert a.snapshot().source == roots.SOURCE_LOCAL_SCOPE
    assert world.desktop.requests == []


def test_a_workspace_variable_pointing_at_an_empty_directory_unions(world, monkeypatch):
    empty = world.home / "ws-empty"
    empty.mkdir()
    monkeypatch.setenv(WORKSPACE_ENVS[0], str(empty))
    a = _fresh(world)
    snap = a.snapshot()
    assert snap.source == f"workspace_env:{WORKSPACE_ENVS[0]}+desktop_project"
    assert snap.roots == (_real(empty), _real(world.project))


def test_roots_list_empty_directory_unions(world):
    empty = world.home / "listed-empty"
    empty.mkdir()
    a = _fresh(world, roots={})
    a.accept_protocol_result({"roots": [{"uri": empty.as_uri()}]})
    snap = a.snapshot()
    assert snap.source == "mcp_roots+desktop_project"
    assert snap.roots == (_real(empty), _real(world.project))


def test_roots_list_with_a_non_empty_directory_does_not_union(world):
    real_ws = world.home / "real-ws"
    real_ws.mkdir()
    (real_ws / "a.py").write_text("", encoding="utf-8")
    a = _fresh(world, roots={})
    a.accept_protocol_result({"roots": [{"uri": real_ws.as_uri()}]})
    assert a.snapshot().roots == (_real(real_ws),) and world.desktop.requests == []


def test_every_host_root_must_be_empty(world):
    empty = world.home / "e1"
    full = world.home / "e2"
    empty.mkdir()
    full.mkdir()
    (full / "a.py").write_text("", encoding="utf-8")
    a = _fresh(world, roots={})
    a.accept_protocol_result({"roots": [{"uri": empty.as_uri()}, {"uri": full.as_uri()}]})
    assert a.snapshot().roots == (_real(empty), _real(full))


# ------------------------------- 冻结与单调 ---------------------------------
def test_emptiness_is_frozen_at_initialize_so_a_script_written_later_does_not_revoke(world):
    assert bridge._ROOT_AUTHORITY.snapshot().source == "cwd+desktop_project"
    (world.cwd / "plot.py").write_text("print()\n", encoding="utf-8")  # I：对话中途 Agent 写了脚本
    assert bridge._ROOT_AUTHORITY.snapshot().source == "cwd+desktop_project"
    assert _scope_code(world.project / "fig.py") is None


def test_a_folder_that_was_not_empty_at_initialize_stays_off_after_it_is_cleared(world):
    stray = world.cwd / "plot.py"
    stray.write_text("", encoding="utf-8")
    bridge._ROOT_AUTHORITY.observe_client("2025-11-25", {}, {"name": "workbuddy"})
    stray.unlink()
    assert bridge._ROOT_AUTHORITY.snapshot().source == "cwd"
    assert world.desktop.requests == []


def test_already_allowed_projects_are_never_revoked_and_new_ones_join(world):
    assert _scope_code(world.project / "fig.py") is None
    newer = world.home / "papers" / "newer"
    newer.mkdir()
    world.desktop.projects = [str(newer)]  # J：用户在桌面里切走了，P 已不在列表里
    assert _scope_code(newer / "fig.py") is None
    assert _scope_code(world.project / "fig.py") is None  # 旧的本连接内不收回
    world.desktop.status = 500  # 桌面这会儿也不可用了
    assert _scope_code(world.project / "fig.py") is None and _scope_code(newer / "fig.py") is None


def test_reinitialize_clears_the_union(world):
    bridge._ROOT_AUTHORITY.snapshot()
    assert bridge._ROOT_AUTHORITY.desktop_roots()
    world.desktop.status = 503
    bridge._ROOT_AUTHORITY.observe_client("2025-11-25", {}, {"name": "workbuddy"})
    assert bridge._ROOT_AUTHORITY.snapshot().roots == (_real(world.cwd),)
    assert bridge._ROOT_AUTHORITY.desktop_roots() == ()


def test_the_query_is_cached_for_a_couple_of_seconds(world, monkeypatch):
    monkeypatch.setattr(roots, "DESKTOP_QUERY_TTL_S", 60.0)
    bridge._ROOT_AUTHORITY.observe_client("2025-11-25", {}, {"name": "workbuddy"})
    for _ in range(5):
        bridge._ROOT_AUTHORITY.snapshot()
        _scope_code(world.project / "fig.py")
    assert len(world.desktop.requests) == 1


# ------------------------------- 降级（D / E / K / M） -----------------------
def _assert_degraded(world):
    snap = bridge._ROOT_AUTHORITY.snapshot()
    assert snap.roots == (_real(world.cwd),) and snap.source == "cwd"
    assert _scope_code(world.cwd / "x.py") is None
    assert _scope_code(world.project / "fig.py") == "workspace_empty_desktop_off"
    assert bridge._ROOT_AUTHORITY.desktop_state() == DESKTOP_OFF


def test_no_token_file_is_silent_degradation(world):
    for f in world.desktop.session_dir.iterdir():
        f.unlink()
    _assert_degraded(world)
    assert world.desktop.requests == []


def test_dead_pid_is_silent_degradation(world):
    if os.name != "posix":
        pytest.skip("Windows 上 pid 探测判不出，靠连接失败降级（下一条）")
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    for f in world.desktop.session_dir.iterdir():
        f.unlink()
    world.desktop.publish(pid=child.pid)
    _assert_degraded(world)
    assert world.desktop.requests == []


def test_connection_refused_is_silent_degradation(world):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        dead_port = s.getsockname()[1]
    for f in world.desktop.session_dir.iterdir():
        f.unlink()
    world.desktop.publish(port=dead_port)
    _assert_degraded(world)


@pytest.mark.parametrize("status", [401, 404, 500])
def test_non_200_is_silent_degradation(world, status):
    world.desktop.status = status
    _assert_degraded(world)


@pytest.mark.parametrize(
    "raw", [b"not json", b"[]", b'{"projects": "x"}', b'{"projects": null}', b""]
)
def test_bad_json_is_silent_degradation(world, raw):
    world.desktop.raw = raw
    _assert_degraded(world)


def test_a_slow_desktop_is_asked_with_a_short_timeout_and_degrades_silently(world, monkeypatch):
    monkeypatch.setattr(roots, "DESKTOP_QUERY_TTL_S", 60.0)  # 失败也缓存：一次工具调用里只等一次
    seen: list[float] = []

    def timed_out(timeout=None):
        seen.append(timeout)  # 桌面慢到超时 = 客户端返回 None（真超时路径见 client_helper 一条）
        return None

    monkeypatch.setattr(session_client, "query_open_projects", timed_out)
    bridge._ROOT_AUTHORITY.observe_client("2025-11-25", {}, {"name": "workbuddy"})
    _assert_degraded(world)
    # 只问一次，且等待上限是秒级
    assert len(seen) == 1 and seen[0] is not None and 0 < seen[0] <= 2.0


def test_a_provider_that_raises_is_silent_degradation(world):
    def boom():
        raise RuntimeError("引擎里出了意外")

    bridge._ROOT_AUTHORITY.set_desktop_provider(boom)
    try:
        _assert_degraded(world)
    finally:
        bridge._ROOT_AUTHORITY.set_desktop_provider(bridge._desktop_open_projects)


def test_an_old_engine_without_the_client_is_silent_degradation(world, monkeypatch):
    monkeypatch.setattr(bridge, "_optional_engine", lambda name: None)
    _assert_degraded(world)


def test_desktop_open_without_any_project_says_the_same_off_code(world):
    world.desktop.projects = []  # E
    snap = bridge._ROOT_AUTHORITY.snapshot()
    assert snap.roots == (_real(world.cwd),)
    assert bridge._ROOT_AUTHORITY.desktop_state() == DESKTOP_NO_PROJECT
    assert _scope_code(world.other / "x.py") == "workspace_empty_desktop_off"


def test_client_helper_returns_none_on_every_failure_and_a_list_on_success(world):
    # 为共享 CI 机器上的线程调度延迟留出余量。
    assert session_client.query_open_projects(2.0) == [str(world.project)]
    world.desktop.status = 404
    assert session_client.query_open_projects(0.5) is None
    world.desktop.status = 200
    world.desktop.raw = b"{"
    assert session_client.query_open_projects(0.5) is None
    world.desktop.raw = None
    world.desktop.delay = 1.0
    assert session_client.query_open_projects(0.2) is None


# ------------------------------- 安全 ---------------------------------------
@pytest.mark.parametrize(
    "which", ["home", "home_parent", "plugin", "fs_root", "relative", "missing", "file"]
)
def test_unsafe_desktop_projects_are_dropped(world, which):
    f = world.home / "afile"
    f.write_text("", encoding="utf-8")
    bad = {
        "home": str(world.home),
        "home_parent": str(world.home.parent),
        "plugin": bridge._PLUGIN_DIR,
        "fs_root": os.path.abspath(os.sep),
        "relative": "papers/figs",
        "missing": str(world.home / "gone"),
        "file": str(f),
    }[which]
    world.desktop.projects = [bad]
    snap = bridge._ROOT_AUTHORITY.snapshot()
    assert snap.roots == (_real(world.cwd),)
    assert bridge._ROOT_AUTHORITY.desktop_roots() == ()


def test_dropping_home_leaves_a_warning_but_good_projects_still_join(world):
    world.desktop.projects = [str(world.home), str(world.project)]
    snap = bridge._ROOT_AUTHORITY.snapshot()
    assert snap.roots == (_real(world.cwd), _real(world.project))
    assert any("主目录" in w for w in snap.warnings)
    assert _scope_code(world.home / "papers" / "other.py") == "workspace_empty_desktop_other"


def test_credentials_inside_a_desktop_project_are_denied(world):
    (world.project / ".env").write_text("K=1\n", encoding="utf-8")
    assert _scope_code(world.project / ".env") == "path_denied"  # H
    assert _scope_code(world.project / "fig.py") is None


def test_a_symlink_from_the_project_into_a_credential_dir_is_denied(world):
    if os.name != "posix":
        pytest.skip("符号链接创建在 Windows 上需要权限")
    link = world.project / "keys"
    os.symlink(world.home / ".ssh", link)
    assert _scope_code(link / "id_rsa") == "path_denied"


def test_a_symlink_that_escapes_the_project_is_out_of_scope(world):
    if os.name != "posix":
        pytest.skip("符号链接创建在 Windows 上需要权限")
    link = world.project / "out"
    os.symlink(world.other, link)
    assert _scope_code(link / "x.py") == "workspace_empty_desktop_other"


def test_the_host_empty_folder_keeps_its_original_judgement(world):
    # 宿主声明的根不过凭据黑名单（今天的行为）；只有桌面项目这一档更严
    assert _scope_code(world.cwd / ".env") is None


def test_judge_path_is_the_only_gate_for_the_desktop_tier(world):
    roots_now = bridge.allowed_roots()
    real, refused = bridge._judge_path(str(world.project / ".env"), roots_now)
    assert refused == "path_denied"
    real, refused = bridge._judge_path(str(world.project / "fig.py"), roots_now)
    assert refused is None and real == _real(world.project / "fig.py")


def test_argv_paths_follow_the_same_union(world):
    roots_now = bridge.allowed_roots()
    assert bridge._argv_path_escapes(str(world.project / "data.csv"), roots_now, None) is None
    assert bridge._argv_path_escapes(str(world.other / "data.csv"), roots_now, None) is not None
    assert bridge._argv_path_escapes(str(world.project / ".env"), roots_now, None) is not None


# ------------------------------- 写入绊线 / 诊断 -----------------------------
def test_tripwire_roots_equal_the_allowed_roots_including_the_desktop_project(world, monkeypatch):
    monkeypatch.setattr(bridge, "engine_features", lambda: {bridge.WRITE_ROOT_TRIPWIRE_FEATURE})
    allowed = bridge.allowed_roots()
    assert _real(world.project) in allowed
    assert bridge._tripwire_roots(str(world.project)) == tuple(allowed)
    assert _real(world.other) not in bridge._tripwire_roots(str(world.project))


def test_health_diagnostics_report_the_desktop_state_without_paths_leaving_the_process(world):
    d = bridge.root_diagnostics()
    assert d["desktop_project"] == {"state": DESKTOP_APPLIED, "count": 1}
    assert d["source"] == "cwd+desktop_project"
    world.desktop.status = 404
    fresh = _fresh(world)
    assert fresh.diagnostics()["desktop_project"]["state"] == DESKTOP_OFF
    (world.cwd / "a.py").write_text("", encoding="utf-8")
    again = _fresh(world)
    assert again.diagnostics()["desktop_project"] == {"state": DESKTOP_NOT_EMPTY, "count": 0}


# ------------------------------- 失败回包 ------------------------------------
def test_the_two_new_codes_have_one_disposition_and_a_registered_next():
    off = roots.WORKSPACE_FAILURES["workspace_empty_desktop_off"]
    other = roots.WORKSPACE_FAILURES["workspace_empty_desktop_other"]
    assert (off.disposition, other.disposition) == (roots.CONFIGURE_ROOTS, roots.NARROW_THE_PATH)
    for code in (off.code, other.code):
        step = nextstep.next_for(
            code, "tavotto_open_figure", {"project_path": "/p"}, {"code": code}
        )
        assert step["action"] == "ask_user" and step["question"]
        assert 1 <= len(step["options"]) <= nextstep.MAX_OPTIONS
        assert code in nextstep.BUILDERS and code not in nextstep.NO_NEXT


@pytest.mark.parametrize("code", sorted(roots.EMPTY_DESKTOP_EN))
def test_model_facing_strings_stay_short_formal_and_free_of_internal_words(code):
    entry = roots.WORKSPACE_FAILURES[code]
    en_summary, en_next = roots.EMPTY_DESKTOP_EN[code]
    for text in (entry.summary, entry.next_step, en_summary, en_next):
        assert 20 < len(text) < 200, text
    for forbidden in ("cwd", "scope", "RootAuthority", "sidecar", "执行器", "大白话"):
        assert not any(
            forbidden in t for t in (entry.summary, entry.next_step, en_summary, en_next)
        )


# ------------------------------- 真 stdio 帧 ---------------------------------
def _rpc(proc, n, method, params):
    proc.stdin.write(
        (
            json.dumps({"jsonrpc": "2.0", "id": n, "method": method, "params": params}) + "\n"
        ).encode()
    )
    proc.stdin.flush()
    line = proc.stdout.readline()
    assert line, proc.stderr.read(2000)
    return json.loads(line.decode("utf-8"))


def test_real_stdio_frames_with_an_empty_cwd_and_a_fake_desktop(world):
    """真 server 子进程：空 cwd + 假桌面——桌面项目里的路径不再 path_out_of_scope，别处是新话术。"""
    data = world.tmp / "data"
    desktop_dir = data / "session"
    world.desktop.session_dir = desktop_dir
    world.desktop.publish()
    env = {**os.environ, "TAVOTTO_DATA_DIR": str(data), "HOME": str(world.home)}
    for name in (ROOTS_ENV, SCOPE_ENV, *WORKSPACE_ENVS):
        env.pop(name, None)
    proc = subprocess.Popen(
        [sys.executable, str(PLUGIN / "server.py")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        cwd=str(world.cwd),
    )
    try:
        _rpc(
            proc,
            1,
            "initialize",
            {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "wb", "version": "1"},
            },
        )
        health = _rpc(proc, 2, "tools/call", {"name": "tavotto_health", "arguments": {}})["result"][
            "structuredContent"
        ]
        auth = health["root_authority"]
        assert auth["source"] == "cwd+desktop_project"
        assert auth["desktop_project"] == {"state": "applied", "count": 1}
        assert _real(world.project) in auth["roots"]
        in_project = _rpc(
            proc,
            3,
            "tools/call",
            {"name": "tavotto_open_figure", "arguments": {"project_path": str(world.project)}},
        )["result"]
        assert in_project["structuredContent"].get("code") != "path_out_of_scope"
        assert not str(in_project["structuredContent"].get("code", "")).startswith(
            "workspace_empty"
        )
        outside = _rpc(
            proc,
            4,
            "tools/call",
            {"name": "tavotto_open_figure", "arguments": {"project_path": str(world.other)}},
        )["result"]
        body = outside["structuredContent"]
        assert outside["isError"] and body["code"] == "workspace_empty_desktop_other"
        assert body["next"]["action"] == "ask_user"
    finally:
        proc.stdin.close()
        proc.wait(timeout=60)
        proc.stdout.close()
        proc.stderr.close()
