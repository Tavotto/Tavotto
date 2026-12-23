"""内置助手按需取的建议组与运行设置组（ADR 0248 第 13 期 C）。"""

# ruff: noqa: F811 —— 夹具从别的测试模块导入后在形参里同名使用
import json
import threading
import time

import pytest

from tavotto.engine import ai_bridge, ai_history, changeplan as cp, runconfig, runenv
from tavotto.engine.agenttools import (
    builtin_groups,  # noqa: F401
    ondemand as od,
    runsettingstools,
    suggesttools,
)
from test_vector_edit_measure_e2e import _panel, project as vector_project  # noqa: F401


class Agent:
    def __init__(self, ctx, group):
        self.session = od.Session("figure_edit", context=ctx)
        self.n = 0
        assert self.send("more_tools", "load", {"group": group})["ok"]

    def send(self, name, mode, args):
        self.n += 1
        msg = {"type": "tool_request", "id": f"r{self.n}", "name": name, "mode": mode, "args": args}
        return od.handle(self.session, msg)[0]

    def call(self, name, **args):
        reply = self.send(name, "call", args)
        try:
            reply["json"] = json.loads(reply["content"])
        except ValueError:
            reply["json"] = None
        return reply


# ---------------------------------------------------------------- 分工
def test_the_suggest_group_says_who_answers_what_can_be_improved():
    blurb = od.GROUP_BLURBS["suggest"]
    assert len(blurb) <= od.MAX_BLURB_CHARS
    assert '"What can be improved"' in blurb and '"apply your suggestions"' in blurb
    assert "app's own card, not this" in blurb
    assert (
        "Never for what was asked"
        in od.registered()["builtin:figure_edit:suggest_plan"].description
    )
    assert not [k for k in od.registered() if k.endswith(":suggest_apply")]


def test_suggest_group_is_absent_without_a_figure_or_with_the_plan_card_switched_off(monkeypatch):
    ctx = od.Context(project="p", script="a.py", open_layout_host=lambda: None)
    assert "suggest" not in od.groups_for("figure_edit", ctx)
    ctx.figure = {"id": "o1", "fileId": "f.pdf", "overrides": []}
    assert "suggest" in od.groups_for("figure_edit", ctx)
    monkeypatch.setattr(cp, "enabled", lambda: False)
    assert "suggest" not in od.groups_for("figure_edit", ctx)


# ---------------------------------------------------------------- 建议卡（真 worker）
def test_suggestions_become_one_card_after_the_task_and_are_never_offered_twice(vector_project):
    from tavotto import app as m

    ctx = m.current_ctx()

    def context():
        return od.Context(
            project=str(ctx.path),
            script="figm.py",
            project_id=ctx.id,
            figure={"id": "o_panel001", "fileId": "FigM.pdf", "overrides": []},
            open_layout_host=lambda: m._AgentLayoutHost(ctx),  # noqa: SLF001
        )

    host = m._AgentLayoutHost(ctx)  # noqa: SLF001
    try:
        manifest = host.measure(_panel(), [])["draw_manifest"]
    finally:
        host.close()
    line = next(e["gid"] for e in manifest["elements"] if ".lines_" in e["gid"])
    todo = {"label": "加粗曲线", "changes": [{"gid": line, "prop": "linewidth", "value": 3.0}]}

    first = context()
    agent = Agent(first, "suggest")
    assert agent.call("suggest_plan", todos=[todo])["ok"]
    assert cp.list_agent_plans(ctx.id) == []  # 任务还没收尾：没有卡
    first.finish()
    (card,) = cp.list_agent_plans(ctx.id)
    assert (card["host"], card["panel"], card["target"]) == ("builtin", "o_panel001", "FigM.pdf")
    assert card["todos"] == 1
    seen = agent.call("suggest_status")["json"]["cards"]
    assert seen == [{"todos": ["加粗曲线"], "state": "open"}]

    again = context()
    assert Agent(again, "suggest").call("suggest_plan", todos=[todo])["ok"]
    again.finish()
    assert len(cp.list_agent_plans(ctx.id)) == 1


def test_script_todos_are_refused():
    ctx = od.Context(
        project="p",
        script="a.py",
        figure={"id": "o1", "fileId": "f.pdf"},
        open_layout_host=lambda: None,
    )
    reply = Agent(ctx, "suggest").call("suggest_plan", todos=[{"label": "x", "kind": "script"}])
    assert not reply["ok"] and reply["json"]["code"] == "bad_todos"
    assert not ctx.on_finish


# ---------------------------------------------------------------- 运行设置
@pytest.fixture
def settings(tmp_path):
    (tmp_path / "fig.py").write_text("print(1)\n", encoding="utf-8")
    root = str(tmp_path.resolve())
    runsettingstools._PLANS.clear()  # noqa: SLF001
    runsettingstools._UNDO.clear()  # noqa: SLF001
    retired = []
    ctx = od.Context(project=root, script="fig.py", retire=lambda: retired.append(1))
    yield ctx, root, retired
    runenv.write(root, None)
    runconfig.set_default(root, "fig.py", None)


def _argv(root):
    cfg = runconfig.default_config(root, "fig.py")
    return list(cfg.argv) if cfg else []


def test_arguments_are_written_directly_and_can_be_undone_by_a_later_task(settings):
    ctx, root, retired = settings
    agent = Agent(ctx, "run_settings")
    plan = agent.call("run_settings_plan", argv=["--password", "FakePw1", "--n", "2"])["json"]
    assert "FakePw1" not in json.dumps(plan)
    done = agent.call("run_settings_apply", echo_digest=plan["echo_digest"])
    assert done["ok"], done
    assert _argv(root) == ["--password", "FakePw1", "--n", "2"]
    assert retired and ctx.run_settings_dirty

    later = od.Context(project=root, script="fig.py")
    assert Agent(later, "run_settings").call("run_settings_undo")["ok"]
    assert _argv(root) == []


def test_environment_is_never_written_without_the_users_click(settings):
    ctx, root, _ = settings
    runenv.write(root, {"set": {"PROXY": "http://u:FakePw2@h"}, "path_prepend": [], "dll_dirs": []})
    agent = Agent(ctx, "run_settings")
    plan = agent.call("run_settings_plan", env_set={"NEW": "FakeValue3"})
    body = plan["json"]
    assert "FakePw2" not in plan["content"] and "FakeValue3" not in plan["content"]
    assert body["changes"]["env_set"]["current"] == {"PROXY": "已设置"}
    refused = agent.call("run_settings_apply", echo_digest=body["echo_digest"])
    assert not refused["ok"] and refused["code"] == "confirmation_required"
    assert runenv.for_project(root)["set"] == {"PROXY": "http://u:FakePw2@h"}


def _confirmed(agent, echo, answer):
    """带确认回调发一次 apply：`answer(card)` 代替用户；回 `(回包, 卡)`。"""
    seen = []

    def confirm(request):
        seen.append(request.card)
        if not answer(request.card):
            return False, "{}", "declined"
        return request.execute(request.card)

    msg = {"type": "tool_request", "id": "c1", "name": "run_settings_apply", "mode": "call"}
    reply = od.handle(agent.session, {**msg, "args": {"echo_digest": echo}}, confirm=confirm)[0]
    return reply, (seen[0] if seen else None)


def test_the_env_card_shows_what_is_written_and_values_never_reach_the_model(settings):
    ctx, root, _ = settings
    runenv.write(root, {"set": {"KEEP": "1"}, "path_prepend": [], "dll_dirs": []})
    agent = Agent(ctx, "run_settings")
    plan = agent.call("run_settings_plan", env_set={"NEW": "FakeValue3"})["json"]

    reply, card = _confirmed(agent, plan["echo_digest"], lambda _c: False)
    assert not reply["ok"] and runenv.for_project(root)["set"] == {"KEEP": "1"}
    assert card.kind == "env" and card.view == {"names": ["NEW"]}
    assert card.private == {"NEW": "FakeValue3"}
    assert "private" not in card.public(private=False)

    reply, _ = _confirmed(agent, plan["echo_digest"], lambda _c: True)
    assert reply["ok"], reply
    assert "FakeValue3" not in reply["content"]
    assert runenv.for_project(root)["set"] == {"KEEP": "1", "NEW": "FakeValue3"}


def test_env_only_new_values_are_needed_and_placeholders_are_refused(settings):
    ctx, root, _ = settings
    runenv.write(root, {"set": {"A": "real"}, "path_prepend": [], "dll_dirs": []})
    agent = Agent(ctx, "run_settings")
    for fake in ("已设置", "***"):
        refused = agent.call("run_settings_plan", env_set={"A": fake, "B": "2"})
        assert not refused["ok"] and refused["code"] == "env_placeholder", refused
    plan = agent.call("run_settings_plan", env_set={"B": "2"})["json"]
    reply, card = _confirmed(agent, plan["echo_digest"], lambda _c: True)
    assert reply["ok"] and card.view == {"names": ["B"]}
    assert runenv.for_project(root)["set"] == {"A": "real", "B": "2"}


def test_env_changed_while_waiting_is_not_written(settings):
    ctx, root, _ = settings
    agent = Agent(ctx, "run_settings")
    plan = agent.call("run_settings_plan", env_set={"NEW": "v"})["json"]

    def meanwhile(_card):
        runenv.write(root, {"set": {"OTHER": "x"}, "path_prepend": [], "dll_dirs": []})
        return True

    reply, _ = _confirmed(agent, plan["echo_digest"], meanwhile)
    assert not reply["ok"] and "run_settings_changed" in reply["content"]
    assert runenv.for_project(root)["set"] == {"OTHER": "x"}


def test_an_env_card_never_carries_unseen_argv_or_removals(settings):
    ctx, root, _ = settings
    runenv.write(root, {"set": {"KEEP": "1"}, "path_prepend": [], "dll_dirs": []})
    agent = Agent(ctx, "run_settings")
    for extra, code in (
        ({"env_set": {"A": "1"}, "argv": ["--n", "1"]}, "env_separately"),
        ({"env_clear": ["KEEP"]}, "env_clear_unsupported"),
    ):
        plan = agent.call("run_settings_plan", **extra)["json"]
        reply, card = _confirmed(agent, plan["echo_digest"], lambda _c: True)
        assert card is None and reply["code"] == code, extra
    assert runenv.for_project(root)["set"] == {"KEEP": "1"} and _argv(root) == []


def test_stale_baseline_and_outside_paths_are_refused(settings):
    ctx, root, _ = settings
    agent = Agent(ctx, "run_settings")
    for argv in (["--out", "/etc/x"], ["--out=../x"], ["$HOME/x"], ["@args.txt"]):
        reply = agent.call("run_settings_plan", argv=argv)
        assert reply["json"]["code"] == "argv_outside_project", argv
    plan = agent.call("run_settings_plan", argv=["--n", "2"])["json"]
    cfg = runconfig.put(root, "fig.py", ["--n", "9"], source="test")
    runconfig.set_default(root, "fig.py", cfg.id)
    reply = agent.call("run_settings_apply", echo_digest=plan["echo_digest"])
    assert reply["json"]["code"] == "run_settings_changed"
    assert _argv(root) == ["--n", "9"]


def test_rooted_paths_count_as_outside_where_isabs_says_no(monkeypatch, tmp_path):
    """Windows 上 Python 3.13 起 `os.path.isabs("/etc/x")` 是 False，但它仍指到当前盘的根。"""
    from tavotto.engine.agenttools import runsettingstools

    monkeypatch.setattr(runsettingstools.os.path, "isabs", lambda _v: False)
    assert runsettingstools._outside_project(["--out", "/etc/x"], str(tmp_path))
    assert runsettingstools._outside_project(["--out=/etc/x"], str(tmp_path))
    inside = (tmp_path / "out").as_posix()
    assert not runsettingstools._outside_project(["--out", inside, "--n", "2"], str(tmp_path))


def test_a_read_only_task_does_not_get_the_group():
    assert suggesttools and "run_settings" not in od.groups_for(
        "figure_edit", od.Context(project="p", script="a.py", writable=False)
    )


def test_a_hung_card_render_is_given_up_after_the_limit_and_saves_nothing(monkeypatch):
    monkeypatch.setattr(od, "FINISH_TIMEOUT_S", 0.3)
    release, released, saved = threading.Event(), threading.Event(), []
    ctx = od.Context()

    def hung():
        release.wait(30)
        with ctx.commit_lock:
            if not ctx.abandoned:
                saved.append(1)

    ctx.on_finish.append(hung)
    ctx.on_abandon.append(released.set)
    ctx.finish()
    assert ctx.abandoned, "没到时限就放弃等待：真等到 hung 返回的话，这里是 False"
    assert released.wait(5), "占着的 worker 要收掉"
    release.set()
    time.sleep(0.1)
    assert saved == []


@pytest.mark.parametrize("answer", [True, False])
def test_only_a_confirmed_env_write_is_reported_and_not_as_run_arguments(
    settings, tmp_path, monkeypatch, answer
):
    """终态说「设置了环境变量」的依据：点了同意且写成了；没同意就什么都不记。"""
    ctx, root, _ = settings
    monkeypatch.setattr(ai_history, "DB_PATH", tmp_path / "h.sqlite3")
    ai_history.record_start(
        {"id": "env1", "provider": "builtin", "script": "fig.py", "project": root, "prompt": "p"}
    )
    agent = Agent(ctx, "run_settings")
    plan = agent.call("run_settings_plan", env_set={"NEW": "v"})["json"]
    _confirmed(agent, plan["echo_digest"], lambda _c: answer)
    sess = {"id": "env1", "status": "done", "diff": "", "changed": False, "transcript": [],
            "refresh": None, "error": None, "od_context": ctx, "task": {"task_type": "figure_edit"}}  # fmt: skip
    ai_bridge._finish_session(sess)  # noqa: SLF001
    expected = ["env_set"] if answer else None
    assert sess["task"].get("outward") == expected
    assert "run_settings_written" not in sess["task"]
    row = ai_history.get("env1")
    assert row["outward"] == expected and row["run_settings_written"] is False
    assert (ai_bridge._restored_task(row).get("task") or {}).get("outward") == expected  # noqa: SLF001
