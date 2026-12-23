"""Deterministic WebView2 startup and ownership probes. No browser or real window."""

from __future__ import annotations

import importlib.util
import io
import json
import sys
import urllib.error
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.desktop_windows import _webdriver

SPLASH = "https://tauri.localhost/splash.html?lang=zh-CN"
RENDERER = "http://127.0.0.1:5089/?pj=project#dnonce=omit-credential"
RESCUE = "http://tauri.localhost/error.html?log=omit-path"


def _target(url):
    return {"type": "page", "url": url, "webSocketDebuggerUrl": "ws://localhost/devtools/page/a"}


@pytest.fixture
def launch(monkeypatch, tmp_path):
    # Import the same harness as the installed tests. Replace only the native
    # environment, driver transport, and the actions after a successful attach.
    clock = SimpleNamespace(now=0.0)
    window = SimpleNamespace(hwnd=3, pid=42, cls="Tauri Window", visible=True, title="Tavotto")
    api = SimpleNamespace(top_windows=lambda pids=None: [window] if pids == {42} else [])
    monkeypatch.setitem(sys.modules, "_win32", api)
    monkeypatch.setitem(sys.modules, "_webdriver", _webdriver)
    path = Path(__file__).parent / "desktop_windows" / "_app.py"
    spec = importlib.util.spec_from_file_location("attach_app", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    shell = SimpleNamespace(pid=42, returncode=None)
    shell.poll = lambda: shell.returncode
    app = module.DesktopApp(tmp_path / "shell.exe", "http://localhost:12345", 9222, tmp_path)
    app.fresh = False  # Reopening a different project in the original profile.
    app.ready = lambda *args, **kwargs: None
    app._capture_tree = lambda: None
    state = SimpleNamespace(
        app=app, shell=shell, window=window, probes=[], starts=0, posts=[], pages=[], reject=False
    )

    def start(*args, **kwargs):
        state.starts += 1
        return shell

    def pause(delay):
        assert delay > 0
        clock.now += delay

    state.closed = []
    state.after_post = lambda: None

    def request(url, timeout):
        assert 0 < timeout <= 30
        if isinstance(url, str):
            if url.endswith("/json/version"):
                if state.starts == 0:
                    raise ConnectionRefusedError
                return io.BytesIO(b'{"Browser":"WebView2"}')
            assert url == "http://127.0.0.1:9222/json/list"
            state.probes.append(timeout)
            assert len(state.probes) < 50, "unbounded discovery"
            value = state.pages.pop(0) if state.pages else []
            if callable(value):
                value = value()
            if isinstance(value, OSError):
                raise value
            return io.BytesIO(json.dumps(value).encode())
        if url.get_method() == "DELETE":
            state.closed.append(url.full_url)
            return io.BytesIO(b'{"value":null}')
        assert url.get_method() == "POST" and url.full_url == "http://localhost:12345/session"
        state.posts.append(timeout)
        if state.pages or state.reject:
            details = {
                "value": {
                    "error": "session not created",
                    "message": "unable to connect to renderer",
                }
            }
            raise urllib.error.HTTPError(
                url.full_url, 500, "not created", {}, io.BytesIO(json.dumps(details).encode())
            )
        state.after_post()
        return io.BytesIO(b'{"value":{"sessionId":"new"}}')

    module.subprocess = SimpleNamespace(Popen=start)
    module.time = SimpleNamespace(
        monotonic=lambda: clock.now, sleep=pause, perf_counter_ns=lambda: 0
    )
    monkeypatch.setattr(urllib.request, "urlopen", request)
    return state


def test_reopen_waits_for_project_navigation_before_attaching(launch, capsys):
    launch.pages = [
        ConnectionRefusedError(),
        [],
        [_target("about:blank")],
        [_target("http://127.0.0.1:5089/exports/report.pdf")],
        [{"type": "page", "url": RENDERER}],
        [{**_target(RENDERER), "webSocketDebuggerUrl": " "}],
        [{"type": "worker", "url": RENDERER}],
        [_target(SPLASH)],
        [_target(RENDERER), _target(SPLASH)],
        [_target(RENDERER)],
    ]
    driver = launch.app.launch("--open", "另一个 项目", timeout=4)
    assert driver.sid == "new" and driver.timeout == 30
    assert launch.starts == len(launch.posts) == 1
    assert len(launch.probes) == 10 and 0 < launch.posts[0] < 4
    assert "omit-credential" not in capsys.readouterr().out


@pytest.mark.parametrize("page", [SPLASH, RESCUE])
def test_rescue_and_installation_can_attach_before_the_editor(launch, page, capsys):
    launch.pages = [[_target(page)]]
    assert launch.app.launch_to_window(timeout=2).sid == "new"
    assert launch.starts == len(launch.posts) == len(launch.probes) == 1
    assert "omit-path" not in capsys.readouterr().out


def test_missing_target_consumes_only_the_launch_budget(launch):
    with pytest.raises(TimeoutError):
        launch.app.launch(timeout=0.33)
    assert launch.starts == 1 and not launch.posts
    assert launch.probes and max(launch.probes) <= 0.33


@pytest.mark.parametrize("change", ["exit", "replace"])
def test_do_not_attach_if_owner_changes_during_discovery(launch, change):
    def lose_owner():
        if change == "exit":
            launch.shell.returncode = 1
        else:
            launch.window.hwnd += 1
        return [_target(RENDERER)]

    launch.pages = [lose_owner]
    with pytest.raises(AssertionError):
        launch.app.launch(timeout=2)
    assert launch.starts == 1 and not launch.posts


def test_lost_window_during_session_creation_closes_the_new_session(launch):
    launch.pages = [[_target(RENDERER)]]
    launch.after_post = lambda: setattr(launch.window, "hwnd", 4)
    with pytest.raises(AssertionError, match="原窗口"):
        launch.app.launch(timeout=2)
    assert launch.starts == len(launch.posts) == 1
    assert launch.app.driver is None
    assert launch.closed == ["http://localhost:12345/session/new"]


@pytest.mark.parametrize("page", [RENDERER, RESCUE])
def test_attachment_evidence_survives_driver_rejection_without_page_data(
    launch, page, tmp_path, monkeypatch
):
    from tests.desktop_windows.conftest import _dump_evidence

    monkeypatch.setenv("TAVOTTO_DW_ARTIFACTS", str(tmp_path))
    launch.pages = [[_target(page)]]
    launch.reject = True
    with pytest.raises(_webdriver.WebDriverError, match="unable to connect to renderer"):
        launch.app.launch(timeout=2)
    assert launch.starts == len(launch.probes) == len(launch.posts) == 1
    assert launch.app.driver is None
    _dump_evidence(launch.app, "rejected")
    trace = json.loads((tmp_path / "rejected" / "attach.json").read_bytes())
    assert trace == [
        {
            "early": False,
            "status": "attaching",
            "phase": "app" if page == RENDERER else "rescue",
            "probes": 1,
        }
    ]
