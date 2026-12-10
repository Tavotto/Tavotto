"""后端自动换用环境（ADR 0124 修订 2026-12-10）：`environment_auto_replaced`。

环境在「检查」与「认领」之间被后端自己换了（记住的解释器不可用 → 回退到另一个），不是用户或外部改的：

* 失效理由记成 `environment_auto_replaced`（不是 `environment_changed`），报告带 `environment_auto_replaced` 事实；
* 「打开并运行」认领时替用户重新检查一次再认领（回显的授权摘要不变才认），不再 409 让他多点；
* 意图期间自动换用不撤销意图（预期变化），换一次以上 / 用户选的 / 全局锁定的环境变化照旧是外部变化。
"""

# ruff: noqa: F811 — 夹具从兄弟文件导入复用，参数名与导入名相同
from __future__ import annotations

import dataclasses

import pytest

from tavotto.engine import pool as engine_pool, preparation, prepsession, projectenv
from test_preparation_api import _open, _project, client, fake_pool  # noqa: F401
from test_preparation_run_intent import (
    SESSIONS,
    _answer_workdir,
    _arm,
    _quiet,
    _recheck,
    _workdir_project,
)
from test_preparation_session import _act, _action, _create, _get, sessions  # noqa: F401

OTHER = "/envs/other/bin/python"


def _swap(monkeypatch, python=OTHER, source="system"):
    monkeypatch.setattr(engine_pool, "same_python", lambda a, b: a == b)  # 替身默认「都一样」
    monkeypatch.setattr(
        engine_pool, "resolve_worker_python", lambda root=None, **kw: (python, source)
    )


def test_the_fake_plan_is_decided_by_default_so_a_swap_is_automatic(
    client, tmp_path, fake_pool, sessions, monkeypatch
):
    root = _project(tmp_path, "p")
    _open(client, root)
    report = _create(client, {"script": "fig.py"}).get_json()
    assert report["environment"] is None or report["environment"].get("decided_by") in (
        "auto",
        "default",
        None,
    )
    assert report["environment_auto_replaced"] is None  # 没发生过：键在、值空


def test_a_manual_run_after_an_automatic_swap_is_refused_with_the_distinct_reason(
    client, tmp_path, fake_pool, sessions, monkeypatch
):
    root = _project(tmp_path, "p")
    _open(client, root)
    report = _create(client, {"script": "fig.py"}).get_json()
    sid = report["session_id"]
    _swap(monkeypatch)
    resp = _act(client, sid, _action(report, "run")["id"], report["config_revision"])
    body = resp.get_json()
    assert resp.status_code == 409 and body["code"] == preparation.ERROR_PLAN_STALE
    assert body["params"]["reason"] == preparation.STALE_ENVIRONMENT_AUTO
    assert fake_pool["build_calls"] == 0  # 一行用户代码都没跑
    after = _get(client, sid).get_json()
    assert after["outcome"]["reason"] == preparation.STALE_ENVIRONMENT_AUTO
    assert after["environment_auto_replaced"]["count"] == 1
    assert after["environment_auto_replaced"]["continued"] is False
    # 只有这几个键：不带路径、不带原因文字
    assert set(after["environment_auto_replaced"]) == {"count", "revision", "continued"}


@pytest.mark.parametrize(
    "source,consent",
    [
        ("configured", None),  # 全局设置压着
        ("env_override", None),  # 环境变量压着
        ("system", projectenv.CONSENT_CONFIRMED),  # 项目记录是用户确认过的
    ],
)
def test_user_or_locked_environment_changes_stay_external(
    client, tmp_path, fake_pool, sessions, monkeypatch, source, consent
):
    root = _project(tmp_path, "p")
    _open(client, root)
    report = _create(client, {"script": "fig.py"}).get_json()
    sid = report["session_id"]
    _swap(monkeypatch, source=source)
    if consent is not None:
        monkeypatch.setattr(projectenv, "consent_of", lambda record: consent)
    resp = _act(client, sid, _action(report, "run")["id"], report["config_revision"])
    assert resp.status_code == 409
    assert resp.get_json()["params"]["reason"] == preparation.STALE_ENVIRONMENT
    assert _get(client, sid).get_json()["environment_auto_replaced"] is None


def test_a_decision_made_by_the_user_before_the_swap_stays_external(
    client, tmp_path, fake_pool, sessions, monkeypatch
):
    root = _project(tmp_path, "p")
    _open(client, root)
    report = _create(client, {"script": "fig.py"}).get_json()
    sid = report["session_id"]
    sess = prepsession.SESSIONS._by_id[sid]
    sess.plan = dataclasses.replace(
        sess.plan, environment={**(sess.plan.environment or {}), "adoption": {"decided_by": "user"}}
    )
    _swap(monkeypatch)
    resp = _act(client, sid, _action(report, "run")["id"], report["config_revision"])
    assert resp.get_json()["params"]["reason"] == preparation.STALE_ENVIRONMENT


def test_arming_after_an_automatic_swap_rechecks_and_arms_without_a_second_click(
    client, tmp_path, fake_pool, sessions, monkeypatch
):
    root = _workdir_project(tmp_path)
    _open(client, root)
    report = _create(client, {"script": "scripts/fig2.py"}).get_json()
    sid = report["session_id"]
    _swap(monkeypatch)
    resp = _arm(client, report)
    assert resp.status_code == 202, resp.get_json()  # 不是 409
    after = _get(client, sid).get_json()
    assert after["intent"]["status"] == "active"
    assert after["config_revision"] > report["config_revision"]  # 替他重新检查过
    assert after["environment_auto_replaced"]["count"] >= 1
    assert fake_pool["build_calls"] == 0  # 还在等目录回答，没执行


def test_arming_after_a_locked_swap_is_still_refused(
    client, tmp_path, fake_pool, sessions, monkeypatch
):
    root = _workdir_project(tmp_path)
    _open(client, root)
    report = _create(client, {"script": "scripts/fig2.py"}).get_json()
    _swap(monkeypatch, source="configured")
    resp = _arm(client, report)
    assert resp.status_code == 409
    assert resp.get_json()["params"]["reason"] == preparation.STALE_ENVIRONMENT
    assert _get(client, report["session_id"]).get_json()["intent"] is None


def test_the_silent_rearm_never_confirms_a_changed_grant_digest(
    client, tmp_path, fake_pool, sessions, monkeypatch
):
    root = _workdir_project(tmp_path)
    _open(client, root)
    report = _create(client, {"script": "scripts/fig2.py"}).get_json()
    _swap(monkeypatch)
    resp = _arm(client, report, echo=False, impact_digest="0" * 32)
    assert resp.status_code == 409  # 回显的摘要对不上：照旧拒，不替用户确认
    assert _get(client, report["session_id"]).get_json()["intent"] is None


def test_an_active_intent_survives_one_automatic_swap_and_continues(
    client, tmp_path, fake_pool, sessions, monkeypatch
):
    root = _workdir_project(tmp_path)
    _open(client, root)
    report = _create(client, {"script": "scripts/fig2.py"}).get_json()
    sid = report["session_id"]
    assert _arm(client, report).status_code == 202
    _swap(monkeypatch)  # 等用户答目录期间，后端把环境回退成另一个
    _answer_workdir(client)
    after = _recheck(client, sid)
    # 答完目录、环境已换好：意图没被当成外部变化撤销，推进到恰一次执行
    assert after["intent"]["status"] in ("active", "launched"), after["intent"]
    assert after["environment_auto_replaced"]["continued"] is True
    final = _quiet(client, sid, rounds=40)
    assert final["intent"]["status"] == "launched"
    assert fake_pool["build_calls"] == 1 and final["provider"]["attempts"] == 1


def test_a_second_automatic_swap_in_one_intent_is_revoked(
    client, tmp_path, fake_pool, sessions, monkeypatch
):
    root = _workdir_project(tmp_path)
    _open(client, root)
    report = _create(client, {"script": "scripts/fig2.py"}).get_json()
    sid = report["session_id"]
    assert _arm(client, report).status_code == 202
    sess = prepsession.SESSIONS._by_id[sid]
    sess.intent.env_replans = 1  # 已经因为自动换用重新检查过一次
    _swap(monkeypatch)
    sess_stale = preparation.stale_reason(sess.plan, source=False)
    assert sess_stale is not None
    prepsession.SESSIONS.advance(sess)
    assert sess.intent.status == "revoked"
    assert sess.intent.reason == "environment_replaced_again"
    assert fake_pool["build_calls"] == 0


def test_a_user_pick_during_the_replan_window_revokes_the_intent_instead_of_following_it(
    client, tmp_path, fake_pool, sessions, monkeypatch
):
    """Codex #2714 P2：后端自动换用把意图标为 stale 之后、重新检查完成之前，用户又手选了环境——
    重检后的计划不再是「自动换用」，不能照预期变化放行，否则意图会在用户新选的环境里不经确认地启动。"""
    root = _workdir_project(tmp_path)
    _open(client, root)
    report = _create(client, {"script": "scripts/fig2.py"}).get_json()
    sid = report["session_id"]
    assert _arm(client, report).status_code == 202
    sess = prepsession.SESSIONS._by_id[sid]
    _swap(monkeypatch)
    sess.stale = {"reason": preparation.STALE_ENVIRONMENT_AUTO}  # 后端自动换用已标记
    # 此时用户手选了另一个环境（项目记录 = 用户确认过）：重检出来的计划，环境是用户定的
    monkeypatch.setattr(projectenv, "consent_of", lambda record: projectenv.CONSENT_CONFIRMED)
    prepsession.SESSIONS.check(
        project_id=sess.project_id, project_root=sess.project_root, target=sess.target, force=True
    )
    assert sess.intent.status == "revoked"
    assert sess.intent.reason == "environment_changed"
    assert fake_pool["build_calls"] == 0


def test_classify_transition_allows_env_parts_only_for_the_automatic_reason():
    from tavotto.engine import prepsession

    assert preparation.STALE_ENVIRONMENT_AUTO in prepsession._INTERNAL_STALE
    assert preparation.STALE_ENVIRONMENT not in prepsession._INTERNAL_STALE
    assert preparation.STALE_ENVIRONMENT_AUTO in preparation.STALE_REASONS
    assert preparation.STALE_ENVIRONMENT_AUTO in preparation._STALE_MESSAGES
    assert SESSIONS  # 路由前缀在这里只为复用导入


def test_environment_auto_replaced_is_a_pure_read_and_false_without_adoption_facts(
    client, tmp_path, fake_pool, sessions, monkeypatch
):
    root = _project(tmp_path, "p")
    _open(client, root)
    report = _create(client, {"script": "fig.py"}).get_json()
    sess = prepsession.SESSIONS._by_id[report["session_id"]]
    assert preparation.environment_auto_replaced(sess.plan) is False  # 环境没变
    _swap(monkeypatch)

    def with_env(env):
        return dataclasses.replace(sess.plan, environment=env)

    assert preparation.environment_auto_replaced(with_env({})) is False  # 认不出谁定的 = 按外部变化
    assert preparation.environment_auto_replaced(with_env({"adoption": {"decided_by": "auto"}}))
    assert not preparation.environment_auto_replaced(
        with_env({"adoption": {"decided_by": "locked"}})
    )
