"""用户发起的脚本运行结果的匿名统计 `script_run_result`（CONSENT_VERSION 8，ADR 0239 的基线）。

判据的主语：
* **出口**——一次运行（成功 / 被拦后回退 / 取消 / 失败）各发**恰好一条**；GET 轮询多次不重复；等用户作答（浏览器里的确认卡）不发，
  用户确认后接上的尝试落定时发一条，一直没人答则在下一次运行开始时补发上一次那一条；
* **被拦类别**——失败尝试的 `failure_fidelity` 里的 `kind` / `via` 折成布尔，回退之后的终态里也带着；
* **闸门**——没同意 / 旧版本 / 引导舞台副本：连属性都不算（`runtelemetry.properties` 零调用）；
* **出站内容**——只有闭集枚举、布尔与有界整数；词表对着 `pool` / `execpolicy` / `figcapture` 的源常量对拍。
升版语义在 `tests/test_telemetry_v3_consent.py`，代理契约对拍在 `tests/test_telemetry_proxy.py`。
"""

# ruff: noqa: F811 — 夹具从兄弟文件导入复用，参数名与导入名相同
from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

import test_execution_fallback_origin as origin
from tavotto import app as m
from tavotto.engine import (
    execpolicy,
    figcapture,
    onboardingstage,
    pool as engine_pool,
    prepsession,
    runtelemetry as rt,
    telemetry,
)
from test_execution_fallback import BLOCKED, _history, _start  # noqa: F401
from test_execution_fallback_origin import (  # noqa: F401
    NONCE,
    SECRET,
    _mode,
    _restore_auth_config,
    _run,
)
from test_native_confirm_browser import KIND, _browser, _confirm, _kinds  # noqa: F401
from test_preparation_api import (  # noqa: F401
    _build_resp,
    _FakeWorker,
    _open,
    _project,
    client,
    fake_pool,
)
from test_preparation_session import (  # noqa: F401
    SESSIONS,
    _act,
    _action,
    _create,
    _get,
    _settle,
    sessions,
)

EVENT = "script_run_result"
CANARY = "/Users/zz_alice_9k/secret_fig.png"


def _blocked_error(fidelity=None, *, canary=False):
    exc = engine_pool.WorkerError("blocked", code="safe_file_operation_blocked")
    exc.extra = {
        "operations": [{"op": "savefig"}],
        "fidelity": fidelity
        if fidelity is not None
        else {
            "level": "deviated",
            "blocked": [{"op": "savefig", "kind": "savefig", "count": 2}],
            "intercepted": [{"op": "savefig", "kind": "savefig", "count": 2}],
            "signals": [{"kind": "savefig", "via": "stat", "count": 1}],
            "unobserved": [],
        },
    }
    if canary:
        exc.extra["path"] = CANARY
    return exc


@pytest.fixture
def sent(monkeypatch, _isolated_user_config):
    monkeypatch.delenv("TAVOTTO_NO_TELEMETRY", raising=False)
    monkeypatch.delenv("TAVOTTO_TELEMETRY_ENDPOINT", raising=False)
    telemetry.reset_for_tests()
    box: list[dict] = []
    monkeypatch.setattr(telemetry, "_post", box.append)
    telemetry.set_consent(telemetry.CONSENT_ENABLED)
    assert telemetry.flush(5.0)
    box.clear()
    yield box
    telemetry.reset_for_tests()


def results(box: list, *, expect: int | None = None, wait: float = 5.0) -> list[dict]:
    """收尾线程发完才看（`_done` 在落账、放锁之后才发）：给了期望条数就等到它；之后再多等一会儿，抓多发。"""
    deadline = time.time() + wait
    while expect is not None and time.time() < deadline:
        assert telemetry.flush(5.0)
        if len([p for p in box if p["event"] == EVENT]) >= expect:
            break
        time.sleep(0.02)
    time.sleep(0.25)
    assert telemetry.flush(5.0)
    auto = {"app_version", "platform", "arch", "distribution"}  # `_auto_props`：每条事件都带
    return [
        {k: v for k, v in p["properties"].items() if k not in auto}
        for p in box
        if p["event"] == EVENT
    ]


@pytest.fixture
def native(monkeypatch, fake_pool, tmp_path):
    """桌面发起 + 可控的 native runner 替身（同 `test_execution_fallback.native`）。"""
    box = {"calls": [], "error": None, "gate": threading.Event()}
    box["gate"].set()

    def runner(pl, before_retry=None):
        box["calls"].append(pl)
        box["gate"].wait(30)
        if box["error"] is not None:
            raise box["error"]
        return _FakeWorker(Path(pl.project_root)), _build_resp(), True

    monkeypatch.setattr(m, "_native_preparation_runner", runner)
    fake_python = str(tmp_path / "envs" / "fake" / "bin" / "python")
    monkeypatch.setattr(
        engine_pool, "resolve_worker_python", lambda root=None, **kw: (fake_python, "system")
    )
    monkeypatch.setattr(m, "_desktop_initiated", lambda: True, raising=False)
    return box


def _flags(props: dict) -> set[str]:
    return {k for k in rt.BLOCKED_PROPS if props[k]}


# --------------------------------------------------------------------------- 词表
def test_the_vocabulary_matches_the_source_constants():
    assert rt.DECLINED[2:] == tuple(execpolicy.REASONS)
    assert set(rt.BLOCKED_CLASSES) >= set(rt.KIND_CLASS.values()) | set(rt.VIA_CLASS.values())
    ops = figcapture.BlockedFileOps
    assert set(rt.KIND_CLASS) == {
        ops.KIND_RENAME,
        ops.KIND_DELETE,
        ops.KIND_DELETE_DIR,
        ops.KIND_WRITE,
        ops.KIND_SAVEFIG,
    }
    assert set(rt.VIA_CLASS) == set(ops.SIGNAL_VIAS)
    assert rt.CHANGED_PROFILE == execpolicy.CHANGED_PROFILE
    assert rt.PROFILE_NATIVE == execpolicy.PROFILE_NATIVE


def test_every_pool_failure_code_the_run_can_end_with_is_in_the_closed_set():
    named = {
        engine_pool.SCRIPT_ERROR_CODE,
        engine_pool.FILE_OPERATION_BLOCKED_CODE,
        engine_pool.WRITE_OUTSIDE_ROOTS_CODE,
        engine_pool.NO_FIGURES_CODE,
        engine_pool.NO_FIGURES_SILENT_CODE,
        engine_pool.SCRIPT_EXITED_CODE,
        engine_pool.SCRIPT_ENTRY_MISSING_CODE,
        engine_pool.SCRIPT_SOURCE_MISSING_CODE,
        engine_pool.MISSING_INPUT_CODE,
        engine_pool.ARGUMENTS_ERROR_CODE,
        engine_pool.BUILD_TIMEOUT_CODE,
        engine_pool.OUTPUT_FOLDER_READ_ONLY_CODE,
        engine_pool.INTERPRETER_CACHE_DENIED_CODE,
        engine_pool.EXPLICIT_UNUSABLE_CODE,
        engine_pool.PROJECT_PYTHON_UNUSABLE_CODE,
        engine_pool.ENGINE_FILES_INCOMPLETE_CODE,
        engine_pool.IMPORT_FOLDER_UNREADABLE_CODE,
        engine_pool.IMPORT_FOLDER_ABI_CODE,
        engine_pool.IMAGE_FORMAT_MISMATCH_CODE,
        engine_pool.OS_POLICY_BLOCKED_CODE,
        "missing_dependency",
    }
    assert named <= set(rt.CODES), named - set(rt.CODES)
    assert len(set(rt.CODES)) == len(rt.CODES)


def test_the_schema_has_no_dict_or_list_and_matches_the_vocabulary():
    schema = telemetry.EVENTS[EVENT]
    assert set(schema) == {
        "outcome",
        "executions",
        "native_runs",
        "fell_back",
        "asked_user",
        "code",
        "declined",
        "app_mode",
        "elapsed_bucket",
        *rt.BLOCKED_PROPS,
    }
    assert telemetry.CONSENT_VERSION >= 8


def test_blocked_classes_fold_kinds_and_vias_and_never_raise():
    fid = {
        "blocked": [
            {"op": "os.remove", "kind": "delete", "count": 1},
            {"op": "shutil.rmtree", "kind": "delete_dir", "count": 1},
            {"op": "os.rename", "kind": "rename", "count": 1},
        ],
        "intercepted": [{"op": "Path.write_text", "kind": "write", "count": 3}],
        "signals": [
            {"kind": "savefig", "via": "stat", "count": 1},
            {"kind": "savefig", "via": "listing", "count": 1},
            {"kind": "delete", "via": "move_failed", "count": 1},
        ],
    }
    assert rt.blocked_classes(fid) == {"delete", "rename", "write", "probe", "listdir", "other"}
    assert rt.blocked_classes({"blocked": [{"op": "x", "kind": "??", "count": 1}]}) == {"other"}
    for junk in (None, 3, "x", [], {"blocked": 7, "signals": [1, None]}):
        assert rt.blocked_classes(junk) == set()


def test_properties_clamp_and_filter_whatever_comes_in():
    note = rt.RunNote(run=1, t0=0.0, desktop=True)
    rows = [
        {
            "outcome": "blocked",
            "code": CANARY,
            "declined": CANARY,
            "profile": "safe",
            "changed": [],
        },
        *[
            {"outcome": "failed", "code": "zz_unknown", "profile": "native", "changed": ["profile"]}
            for _ in range(40)
        ],
    ]
    props = rt.properties(rows, note, now=500.0)
    assert props["code"] == "other" and props["declined"] == "other"
    assert props["executions"] == rt.COUNT_MAX and props["native_runs"] == rt.COUNT_MAX
    assert props["elapsed_bucket"] == "gt_120s" and props["fell_back"] is True
    assert CANARY not in repr(props)
    assert rt.properties([], note, now=1.0) is None
    assert rt.properties([{"outcome": "pending"}], note, now=1.0) is None


# --------------------------------------------------------------------------- 出口：每种结局恰好一条
def test_a_successful_run_sends_exactly_one_record(
    client, tmp_path, fake_pool, native, sessions, sent, monkeypatch
):
    real = rt.properties

    def seven_seconds_later(rows, note, *, now):
        # 耗时钉成 7 秒：慢机器上真实耗时会跨档。两头必须是同一只单调钟
        assert note.t0 <= now <= time.monotonic()
        return real(rows, note, now=note.t0 + 7.0)

    monkeypatch.setattr(rt, "properties", seven_seconds_later)
    sid = _start(client, tmp_path, fake_pool, error=None)
    final = _settle(client, sid)
    assert final["outcome"]["kind"] == "succeeded"
    for _ in range(6):  # 报告每次轮询都会重新派生：不许因此再发
        _get(client, sid)
    (p,) = results(sent, expect=1)
    assert p["outcome"] == "succeeded" and p["code"] == "none" and p["declined"] == "none"
    assert (p["executions"], p["native_runs"]) == (1, 0)
    assert p["fell_back"] is False and p["asked_user"] is False and p["app_mode"] == "desktop"
    assert _flags(p) == set() and p["elapsed_bucket"] == "5_30s"
    assert set(p) == set(telemetry.EVENTS[EVENT])


def test_a_blocked_run_that_falls_back_sends_one_record_with_the_blocked_categories(
    client, tmp_path, fake_pool, native, sessions, sent
):
    sid = _start(client, tmp_path, fake_pool, error=_blocked_error())
    final = _settle(client, sid)
    assert final["outcome"]["kind"] == "succeeded" and len(native["calls"]) == 1
    for _ in range(4):
        _get(client, sid)
    (p,) = results(sent, expect=1)
    assert p["outcome"] == "succeeded" and p["fell_back"] is True
    assert (p["executions"], p["native_runs"]) == (2, 1)
    assert _flags(p) == {"blocked_savefig", "blocked_probe"}
    assert p["asked_user"] is False and p["declined"] == "none"


@pytest.mark.parametrize(
    "fid,expected",
    [
        (
            {
                "level": "deviated",
                "blocked": [{"op": "os.remove", "kind": "delete", "count": 1}],
                "intercepted": [],
                "signals": [],
                "unobserved": [],
            },
            {"blocked_delete"},
        ),
        (
            {
                "level": "deviated",
                "blocked": [{"op": "os.rename", "kind": "rename", "count": 1}],
                "intercepted": [],
                "signals": [],
                "unobserved": [],
            },
            {"blocked_rename"},
        ),
        (
            {
                "level": "deviated",
                "blocked": [{"op": "Path.write_text", "kind": "write", "count": 1}],
                "intercepted": [],
                "signals": [{"kind": "write", "via": "listing", "count": 1}],
                "unobserved": [],
            },
            {"blocked_write", "blocked_listdir"},
        ),
        (None, set()),
    ],
)
def test_the_blocked_category_comes_from_the_failure_fidelity(
    client, tmp_path, fake_pool, native, sessions, sent, fid, expected
):
    err = (
        _blocked_error(fid)
        if fid is not None
        else engine_pool.WorkerError("x", code="safe_file_operation_blocked")
    )
    sid = _start(client, tmp_path, fake_pool, error=err)
    _settle(client, sid)
    (p,) = results(sent, expect=1)
    assert _flags(p) == {e for e in expected}


def test_a_native_failure_after_the_fallback_is_one_failed_record(
    client, tmp_path, fake_pool, native, sessions, sent
):
    native["error"] = engine_pool.WorkerError("boom", code="script_error")
    sid = _start(client, tmp_path, fake_pool, error=_blocked_error())
    _settle(client, sid)
    (p,) = results(sent, expect=1)
    assert p["outcome"] == "failed" and p["code"] == "script_error" and p["fell_back"] is True
    assert (p["executions"], p["native_runs"]) == (2, 1)
    assert "blocked_savefig" in _flags(p)


@pytest.mark.parametrize(
    "code,expect_code",
    [
        ("script_error", "script_error"),
        ("missing_dependency", "missing_dependency"),
        ("zz_new_code", "other"),
    ],
)
def test_a_plain_failure_sends_one_record_with_a_closed_code(
    client, tmp_path, fake_pool, native, sessions, sent, code, expect_code
):
    sid = _start(client, tmp_path, fake_pool, error=engine_pool.WorkerError("x", code=code))
    _settle(client, sid)
    (p,) = results(sent, expect=1)
    assert p["outcome"] == "failed" and p["code"] == expect_code
    assert p["fell_back"] is False and p["native_runs"] == 0 and _flags(p) == set()


def test_a_declined_fallback_carries_the_reason(
    client, tmp_path, fake_pool, native, sessions, sent, monkeypatch
):
    monkeypatch.setattr(execpolicy, "fallback_enabled", lambda: False)
    sid = _start(client, tmp_path, fake_pool, error=_blocked_error())
    _settle(client, sid)
    (p,) = results(sent, expect=1)
    assert p["outcome"] == "failed" and p["declined"] == "fallback_disabled"
    assert p["fell_back"] is False and p["executions"] == 1 and "blocked_savefig" in _flags(p)


def test_a_cancelled_run_sends_one_cancelled_record(
    client, tmp_path, fake_pool, native, sessions, sent
):
    native["gate"].clear()
    sid = _start(client, tmp_path, fake_pool, error=_blocked_error())
    deadline = time.time() + 10
    while not native["calls"]:
        assert time.time() < deadline
        time.sleep(0.02)
    mid = _get(client, sid).get_json()
    assert (
        _act(client, sid, _action(mid, "cancel")["id"], mid["config_revision"]).status_code == 200
    )
    native["gate"].set()
    assert _settle(client, sid)["phase"] == "cancelled"
    (p,) = results(sent, expect=1)
    assert p["outcome"] == "cancelled" and p["code"] == "cancelled"
    assert (p["executions"], p["native_runs"]) == (2, 1) and p["fell_back"] is True


def test_the_intermediate_blocked_attempt_alone_never_sends(
    client, tmp_path, fake_pool, native, sessions, sent, monkeypatch
):
    """safe 刚被拦、native 回退还在路上：只有这一次运行落定的那一条，没有第一次尝试的那一条。"""
    native["gate"].clear()
    sid = _start(client, tmp_path, fake_pool, error=_blocked_error())
    deadline = time.time() + 10
    while not native["calls"]:
        assert time.time() < deadline
        time.sleep(0.02)
    assert results(sent) == []  # native 还在跑：已经落定的 safe 那次不发
    native["gate"].set()
    _settle(client, sid)
    assert len(results(sent, expect=1)) == 1


def test_an_explicit_rerun_is_a_new_run_with_its_own_record(
    client, tmp_path, fake_pool, native, sessions, sent
):
    sid = _start(client, tmp_path, fake_pool, error=None)
    done = _settle(client, sid)
    assert len(results(sent, expect=1)) == 1
    resp = _act(client, sid, _action(done, "run")["id"], done["config_revision"])
    assert resp.status_code == 202, resp.get_json()
    _settle(client, sid)
    assert len(results(sent, expect=2)) == 2


# --------------------------------------------------------------------------- 等用户作答（浏览器里的确认卡）
@pytest.fixture
def browser_native(monkeypatch, fake_pool, tmp_path):
    box = {"calls": []}

    def runner(pl, before_retry=None):
        box["calls"].append(pl)
        return _FakeWorker(Path(pl.project_root)), _build_resp(), True

    monkeypatch.setattr(m, "_native_preparation_runner", runner)
    fake_python = str(tmp_path / "envs" / "fake" / "bin" / "python")
    monkeypatch.setattr(
        engine_pool, "resolve_worker_python", lambda root=None, **kw: (fake_python, "system")
    )
    return box


def _blocked_in_browser(client, tmp_path, fake_pool, monkeypatch):
    _open(client, _project(tmp_path, "p"))
    _browser(client)
    monkeypatch.setattr(origin, "BLOCKED", _blocked_error())  # `_run` 自己把 pool 的错设成它
    final = _run(client, tmp_path, fake_pool)
    assert KIND in _kinds(final)
    return final


def test_waiting_on_the_confirm_card_sends_nothing_then_one_record_after_the_user_confirms(
    client, tmp_path, fake_pool, browser_native, sessions, sent, monkeypatch
):
    report = _blocked_in_browser(client, tmp_path, fake_pool, monkeypatch)
    for _ in range(5):
        _get(client, report)
    assert results(sent) == []  # 等用户作答：不发
    assert _confirm(client, report).status_code == 202
    _settle(client, report["session_id"])
    (p,) = results(sent, expect=1)
    assert p["asked_user"] is True and p["fell_back"] is True and p["outcome"] == "succeeded"
    assert p["declined"] == "not_desktop_initiated" and p["app_mode"] == "browser"
    assert (p["executions"], p["native_runs"]) == (2, 1) and "blocked_savefig" in _flags(p)


def test_a_confirm_card_nobody_answers_is_sent_when_the_next_run_starts(
    client, tmp_path, fake_pool, browser_native, sessions, sent, monkeypatch
):
    report = _blocked_in_browser(client, tmp_path, fake_pool, monkeypatch)
    assert results(sent) == []
    resp = client.post(
        f"{SESSIONS}/{report['session_id']}/actions",
        json={
            "action_id": _action(report, "run")["id"],
            "expected_config_revision": report["config_revision"],
        },
    )
    assert resp.status_code == 202, resp.get_json()
    again = _settle(client, report["session_id"])
    assert KIND in _kinds(again)  # 第二次运行又停在新的确认卡上：它自己还没发
    (p,) = results(sent, expect=1)
    assert (
        p["outcome"] == "failed"
        and p["asked_user"] is True
        and p["code"] == "safe_file_operation_blocked"
    )
    assert p["fell_back"] is False and p["executions"] == 1 and p["native_runs"] == 0
    assert p["declined"] == "not_desktop_initiated"


# --------------------------------------------------------------------------- 闸门
def test_no_consent_computes_nothing_and_sends_nothing(
    client, tmp_path, fake_pool, native, sessions, sent, monkeypatch
):
    telemetry.set_consent(telemetry.CONSENT_DISABLED)
    calls: list = []
    real = rt.properties
    monkeypatch.setattr(rt, "properties", lambda *a, **k: calls.append(1) or real(*a, **k))
    sid = _start(client, tmp_path, fake_pool, error=_blocked_error())
    _settle(client, sid)
    assert results(sent) == [] and calls == []


def test_an_older_consent_version_computes_nothing_and_sends_nothing(
    client, tmp_path, fake_pool, native, sessions, sent, monkeypatch
):
    telemetry._save({"consent": "enabled", "consent_version": telemetry.CONSENT_VERSION - 1})
    calls: list = []
    real = rt.properties
    monkeypatch.setattr(rt, "properties", lambda *a, **k: calls.append(1) or real(*a, **k))
    sid = _start(client, tmp_path, fake_pool, error=None)
    _settle(client, sid)
    assert results(sent) == [] and calls == []


def test_an_onboarding_stage_copy_sends_nothing(
    client, tmp_path, fake_pool, native, sessions, sent, monkeypatch
):
    _open(client, _project(tmp_path, "p"))
    fake_pool["error"] = _blocked_error()
    report = _create(client, {"script": "fig.py"}).get_json()
    sid = report["session_id"]
    # 项目已经开好、会话已经建好：此刻起这个项目才算引导副本
    monkeypatch.setattr(onboardingstage, "is_stage_path", lambda p: True)
    calls: list = []
    real = rt.properties
    monkeypatch.setattr(rt, "properties", lambda *a, **k: calls.append(1) or real(*a, **k))
    resp = _act(client, sid, _action(report, "run")["id"], report["config_revision"])
    assert resp.status_code == 202, resp.get_json()
    final = _settle(client, sid)
    assert final["outcome"]["kind"] == "succeeded"
    assert results(sent) == [] and calls == []


def test_a_recording_failure_never_changes_the_run(
    client, tmp_path, fake_pool, native, sessions, sent, monkeypatch
):
    def boom(*a, **k):
        raise RuntimeError("telemetry exploded")

    monkeypatch.setattr(rt, "properties", boom)
    sid = _start(client, tmp_path, fake_pool, error=_blocked_error())
    final = _settle(client, sid)
    assert final["phase"] == "completed" and final["outcome"]["kind"] == "succeeded"
    assert results(sent) == []


def test_nothing_identifying_leaves_the_process(
    client, tmp_path, fake_pool, native, sessions, sent
):
    native["error"] = engine_pool.WorkerError(f"boom {CANARY}", code="script_error")
    sid = _start(client, tmp_path, fake_pool, error=_blocked_error(canary=True))
    _settle(client, sid)
    results(sent, expect=1)
    dumped = repr([p for p in sent if p["event"] == EVENT])
    assert CANARY not in dumped and "zz_alice" not in dumped and str(tmp_path) not in dumped
    (payload,) = [p for p in sent if p["event"] == EVENT]
    for key, value in payload["properties"].items():
        assert not isinstance(value, (dict, list, tuple)), key


def test_the_only_call_site_is_the_prepsession_done_callback():
    """出处唯一：`telemetry.capture(runtelemetry.EVENT, …)` 只在 prepsession 的 `_emit_run` 里；worker 与 app 里一行都没有。"""
    src = Path(prepsession.__file__).parent
    hits = []
    for path in sorted(src.parent.rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        if "capture(runtelemetry.EVENT" in text:
            hits.append(path.name)
    assert hits == ["prepsession.py"], hits
    worker = (src / "worker.py").read_text(encoding="utf-8")
    assert "runtelemetry" not in worker and "import telemetry" not in worker
