"""ADR 0239 D2：桌面拥有的 native 成功记录收口在 `show()` 屏障上时，补齐依据不能靠界面再 build。

桌面拥有的会话界面不 build（`nativeSessionStore.build` 对 owner=desktop 直接返回），所以补齐只能由结束屏障的 barrier 帧
自带的观察 + 会话状态事件触发。钉三件事：帧里的观察进会话、离开屏障清掉；结束屏障事件补齐同一次运行的记录；
有脚本错误 / 不是结束屏障 / 观察不全时不补。真进程端到端在 `test_run_routing_e2e.py`。
"""

from __future__ import annotations

import sys
from types import SimpleNamespace

import pytest

from tavotto import app as app_module
from tavotto.engine import executionfact, launchctx, nativesession, runconfig, scriptargs

INPUTS = {
    "observation": "partial",
    "truncated": False,
    "files": [{"path": "data.csv", "size": 2, "sha256": "d" * 64}],
    "local_modules": [],
}


def _session(tmp_path):
    session = nativesession.NativeSession(
        session_id="basis-script-end",
        descriptor={
            "out_dir": str(tmp_path / "out"),
            "metadata": {
                "project_root": str(tmp_path),
                "cwd": str(tmp_path),
                "interpreter": sys.executable,
                "target_kind": "script",
                "launch_id": "plan-1",
            },
        },
    )
    session._set_state(nativesession.STARTING_PYTHON)
    session._on_frame(
        {
            "bridge_event": "execution_started",
            "execution_id": executionfact.new_id(),
            "script": "fig.py",
        }
    )
    return session


def test_the_script_end_barrier_frame_carries_the_observation_and_release_clears_it(tmp_path):
    session = _session(tmp_path)
    session._on_frame({"bridge_event": "barrier", "reason": "show", "stems": ["f"]})
    assert session.observed_inputs is None
    session._on_frame(
        {
            "bridge_event": "barrier",
            "reason": "script_end",
            "stems": ["f"],
            "observed_inputs": INPUTS,
        }
    )
    assert session.observed_inputs == INPUTS
    session._on_frame({"bridge_event": "released"})
    assert session.observed_inputs is None


@pytest.fixture
def proj(tmp_path):
    root = tmp_path / "proj"
    root.mkdir()
    (root / "fig.py").write_text("print('x')\n", encoding="utf-8")
    plan = SimpleNamespace(
        execution="native",
        interpreter=sys.executable,
        script_revision=scriptargs.source_revision(root / "fig.py"),
        environment={},
        workdir_decision={"mode": "script_dir"},
        binding={},
        plan_id="plan-1",
    )
    record = launchctx.build_native_record(root, "fig.py", plan, inputs=None)  # show() 屏障上收口
    assert record["source"]["basis_observed"] is False
    runconfig.set_launch_record(root, "fig.py", record)
    return root


def _fake(proj, *, observed=INPUTS, script_error=None):
    return SimpleNamespace(
        project_root=str(proj),
        launch_id="plan-1",
        owned=object(),
        observed_inputs=observed,
        script_error=script_error,
        session_id="s",
        public_state=lambda: {},
    )


def _event(session, reason="script_end"):
    app_module._native_session_event(
        session,
        {"seq": 9, "state": nativesession.BARRIER, "barrier_reason": reason},
    )


def _observed(proj) -> bool:
    return runconfig.launch_record(proj, "fig.py")["source"]["basis_observed"]


def test_the_script_end_barrier_event_fills_in_the_record_of_that_run(proj):
    _event(_fake(proj))
    assert _observed(proj) is True


@pytest.mark.parametrize(
    "kwargs, reason",
    [
        ({}, "show"),  # 还在 show() 屏障上：脚本没跑完
        ({"script_error": {"message": "boom"}}, "script_end"),  # 脚本最后出错：不当成一次完整的观察
        ({"observed": {**INPUTS, "truncated": True}}, "script_end"),  # 观察不全：证据不全不沿用
        ({"observed": None}, "script_end"),  # 终端旧 runner / 没观察
    ],
)
def test_it_never_fills_in_without_a_complete_script_end_observation(proj, kwargs, reason):
    _event(_fake(proj, **kwargs), reason)
    assert _observed(proj) is False
