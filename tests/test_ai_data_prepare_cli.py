"""「让 AI 整理数据」经订阅登录的 CLI（ADR 0215 修订 2026-12-07 第二节）：命令行契约、回调认证、一整轮的端到端（假 CLI 进程经真的 MCP 回调打真 server）。

判据的主语：
* **最终交给 `subprocess.Popen` 的 argv / env / stdin**（令牌与提示词只在该在的地方）、**Claude `--settings` 里的 allow / deny**；
* **磁盘上的字节**：候选目录里的 `prepare.py`、项目目录的整棵树、候选目录之外有没有多出文件（「只写工作区」的真强制）；
* **会话表的结局**（`state` / `reason`）与**假 CLI 进程的生死**（取消后那个 pid 真的没了）；
* **回调端点的 HTTP 状态**（真 HTTP 打真 server，会话认证 guard 开着）。

假 CLI = 一个小 Python 进程，用真的 `fixmcp.Callback`（真 HTTP）按剧本调工具；不起真实 codex / claude，不做真实模型调用。
"""

# ruff: noqa: F811 — 夹具（root）从别的测试文件导入复用，参数名与导入名相同
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

from support import procprobe
from tavotto import security
from tavotto.engine import (
    ai_agents,
    ai_data_prepare_cli as cli_mod,
    ai_data_prepare_session as ps,
    ai_providers,
    config,
    fixmcp,
)
from test_ai_data_prepare import GOOD, tree
from test_ai_data_prepare_session import (  # noqa: F401 — 夹具复用（autouse 隔离 + 项目）
    SCOPE,
    _isolated,
    root,
)
from test_fixmcp import Served

REAL_MAKE_MODEL = ps.make_model
SRC = str(Path(__file__).resolve().parents[1] / "src")
CONN = {"kind": "cli", "agent": "codex", "model": "gpt-test", "conn_id": "sub:codex"}
CONN_CLAUDE = {"kind": "cli", "agent": "claude", "model": "claude-test", "conn_id": "sub:claude"}

# 假 CLI：读完 stdin（提示词），按 PLAN 里的剧本经真的 Callback 调工具，把每次的结果写进 OUT。
FAKE_CLI = r"""
import json, os, sys, time
from tavotto.engine import fixmcp

import traceback
plan = json.loads(os.environ["PLAN"])
out = os.environ["OUT"]
sys.excepthook = lambda *a: open(out + ".err", "w").write("".join(traceback.format_exception(*a)))
open(out + ".pid", "w").write(str(os.getpid()))
open(out + ".prompt", "w", encoding="utf-8").write(sys.stdin.read())
cb = fixmcp.Callback(os.environ["CB_URL"], os.environ["SID"], os.environ[fixmcp.PREPARE_TOKEN_ENV], prepare=True)
results = []
def save():
    # 原子写：超次数时本轮会收尾并结束 CLI，写到一半被杀会留下空文件（CI 上见过 JSONDecodeError）
    with open(out + ".tmp", "w", encoding="utf-8") as f:
        f.write(json.dumps(results))
    os.replace(out + ".tmp", out)
for step in plan:
    if "list" in step:
        results.append({"tools": [t["name"] for t in cb.tools()]})
    elif "say" in step:
        print(json.dumps(step["say"]), flush=True)
    elif "sleep" in step:
        save()
        time.sleep(step["sleep"])
    elif "exit" in step:
        sys.stderr.write(step.get("stderr", ""))
        save()
        sys.exit(step["exit"])
    else:
        text, is_error = cb.call(step["name"], step.get("args", {}))
        results.append({"name": step["name"], "text": text, "is_error": is_error})
    save()
"""


@pytest.fixture
def served():
    s = Served()
    yield s
    s.stop()


@pytest.fixture
def box(tmp_path, monkeypatch, served):
    """CLI 连接 + 假 CLI 的接缝；`make_model` 记录有没有被调（订阅连接不许退到内置循环）。"""
    cli_mod.reset_for_tests()
    script = tmp_path / "fake_cli.py"
    script.write_text(FAKE_CLI, encoding="utf-8")
    state = SimpleNamespace(
        plan=[], launches=[], out=tmp_path / "cli_out.json", models=[], tmp=tmp_path
    )

    def launcher(conn, *, sid, token, cwd, prompt):
        state.launches.append({"conn": conn, "sid": sid, "token": token, "cwd": cwd})
        env = {
            **os.environ,
            "PYTHONPATH": SRC,
            "PLAN": json.dumps(state.plan),
            "OUT": str(state.out),
            "CB_URL": served.url,
            "SID": sid,
            cli_mod.ENV_TOKEN: token,
        }
        return cli_mod.Launch([sys.executable, str(script)], env, cwd, prompt)

    def never_a_model(*_a, **_k):
        state.models.append(1)
        raise AssertionError("订阅连接不许退到内置循环")

    monkeypatch.setattr(ps, "CLI_LAUNCHER", launcher)
    monkeypatch.setattr(ps, "pick_connection", lambda: dict(CONN))
    monkeypatch.setattr(ps, "make_model", never_a_model)
    monkeypatch.setattr(cli_mod, "POLL_S", 0.02)
    monkeypatch.setattr(cli_mod, "FINISH_GRACE", 3.0)
    served_port = served.port
    monkeypatch.setattr(cli_mod, "callback_url", lambda: f"http://127.0.0.1:{served_port}")
    yield state
    cli_mod.reset_for_tests()


def results(box) -> list[dict]:
    return json.loads(box.out.read_text(encoding="utf-8"))


def run(root, box, plan, **kw):
    box.plan = plan
    kw.setdefault("data_rel", "data/run1.log")
    kw.setdefault("instruction", "tidy it")
    return ps.SESSIONS.start(scope=SCOPE, project_root=root, **kw)


def happy_plan(extra_after=()):
    return [
        {"list": 1},
        {"name": "list_dir", "args": {"path": "source"}},
        {"name": "create_file", "args": {"content": GOOD}},
        {"name": "check"},
        {"name": "finish", "args": {"summary": "tidy table"}},
        *extra_after,
    ]


# =========================================================================== 命令行契约
def ctx_for(agent_id: str, **kw) -> ai_agents.PrepareRunContext:
    return ai_agents.PrepareRunContext(
        argv=[f"/fake/bin/{agent_id}"],
        cwd="/scratch/empty",
        mcp_command=[
            "/py",
            "-m",
            "tavotto",
            "fix-mcp",
            "--url",
            "http://127.0.0.1:5089",
            "--prepare-id",
            "abc",
        ],
        mcp_name=fixmcp.PREPARE_SERVER_NAME,
        token_env=fixmcp.PREPARE_TOKEN_ENV,
        tool_timeout_s=700,
        model=kw.get("model", "m-1"),
    )


def test_codex_prepare_command_is_read_only_ephemeral_and_has_no_token_or_prompt():
    spec = ai_agents.get_agent("codex").build_prepare_command(ctx_for("codex"))
    argv = spec.argv
    assert argv[argv.index("--sandbox") + 1] == "read-only"
    assert "workspace-write" not in argv and "danger-full-access" not in argv
    assert argv[argv.index("-C") + 1] == "/scratch/empty", "工作目录是调用方给的空目录，不是项目"
    for flag in ("--ephemeral", "--ignore-user-config", "--skip-git-repo-check"):
        assert flag in argv
    assert argv[argv.index("-m") + 1] == "m-1" and argv[-1] == "-", "型号显式、提示词走 stdin"
    joined = "\n".join(argv)
    pre = f"mcp_servers.{fixmcp.PREPARE_SERVER_NAME}"
    assert f'{pre}.env_vars=["{fixmcp.PREPARE_TOKEN_ENV}"]' in joined, "令牌只列变量名"
    assert 'approval_policy="never"' in joined and "tool_timeout_sec=700" in joined
    assert "TAVOTTO_FIX_TOKEN" not in joined and "token_urlsafe" not in joined
    # 不注入第三方接口（订阅连接就是订阅）
    assert not any(a.startswith("model_provider") or "base_url" in a for a in argv)


def test_claude_prepare_command_gives_no_builtin_tools_and_allows_only_its_own_mcp_tools():
    spec = ai_agents.get_agent("claude").build_prepare_command(ctx_for("claude"))
    argv = spec.argv
    i = argv.index("--tools")
    assert argv[i + 1] == "" and argv[i + 2].startswith("--"), (
        "自带工具一个不给；变长参数后紧跟另一个 -- 参数"
    )
    assert argv[argv.index("--permission-mode") + 1] == "dontAsk"
    assert "--strict-mcp-config" in argv and "--no-session-persistence" in argv
    assert argv[argv.index("--setting-sources") + 1] == ""
    assert argv[argv.index("--model") + 1] == "m-1"
    perms = json.loads(argv[argv.index("--settings") + 1])["permissions"]
    assert perms["allow"] == [f"mcp__{fixmcp.PREPARE_SERVER_NAME}__*"], (
        "放行的只有本服务的 MCP 工具"
    )
    # 修复会话放行的读 / 搜 / 只读命令，这里一个都不放（数据只许经 MCP 工具、受读取量与脱敏约束地到达模型）
    assert {
        "Read",
        "Grep",
        "Glob",
        "Bash",
        "Edit",
        "Write",
        "NotebookEdit",
        "WebFetch",
        "WebSearch",
    } <= set(perms["deny"])
    mcp = json.loads(argv[argv.index("--mcp-config") + 1])["mcpServers"][fixmcp.PREPARE_SERVER_NAME]
    assert mcp["env"] == {fixmcp.PREPARE_TOKEN_ENV: "${" + fixmcp.PREPARE_TOKEN_ENV + "}"}
    assert spec.env["MCP_TOOL_TIMEOUT"] == str(700 * 1000)
    assert "--add-dir" not in argv


@pytest.mark.parametrize("agent_id", ["codex", "claude"])
def test_default_launcher_never_applies_a_third_party_endpoint_and_keeps_the_token_in_env(
    monkeypatch, agent_id
):
    conn = dict(CONN if agent_id == "codex" else CONN_CLAUDE)
    res = ai_agents.Resolution(
        argv=[f"/fake/bin/{agent_id}"],
        path=f"/fake/bin/{agent_id}",
        version="9.9.9",
        source="test",
        readiness=ai_agents.ReadinessResult("ready", "test"),
    )
    monkeypatch.setattr(ai_agents, "resolve", lambda agent, probe_readiness=True: res)
    monkeypatch.setattr(ai_agents, "spawn_env", lambda path, extra=None: dict(extra or {}))

    def boom(*_a, **_k):
        raise AssertionError("订阅连接不许读第三方接口设置")

    monkeypatch.setattr(ai_providers, "spawn_overrides", boom)
    monkeypatch.setattr(ai_providers, "resolve", boom)
    token = "prepare-tok-" + "CANARY" + "0123456789abcdef"
    launch = cli_mod.default_launcher(
        conn, sid="abc123", token=token, cwd="/scratch/e", prompt="PROMPT-TEXT"
    )
    assert token not in "\n".join(launch.argv), "令牌不进 argv"
    assert "PROMPT-TEXT" not in "\n".join(launch.argv) and launch.stdin == "PROMPT-TEXT"
    assert launch.env[cli_mod.ENV_TOKEN] == token
    assert launch.argv[0] == f"/fake/bin/{agent_id}" and "--prepare-id" in "\n".join(launch.argv)


def test_an_agent_without_a_prepare_command_is_not_a_usable_connection(monkeypatch):
    # 适配器没覆写 `build_prepare_command` = 整理不可用（不换别家）
    assert ps._cli_supported(dict(CONN)) and ps._cli_supported(dict(CONN_CLAUDE))
    assert not ps._cli_supported({"kind": "cli", "agent": "no-such-agent", "model": "m"})
    assert not ps._cli_supported({**CONN, "model": ""}), "没有型号不写死、当不支持"


def test_a_pinned_subscription_whose_agent_cannot_prepare_is_unavailable_not_replaced(monkeypatch):
    from tavotto.engine import ai_connections

    monkeypatch.setattr(ai_connections, "builtin_forced", lambda: None)
    monkeypatch.setattr(
        ai_connections, "first_key_connection", lambda refresh=False: {"kind": "key"}
    )
    monkeypatch.setattr(ps, "_hosted_placeholder", lambda: {"hosted": True})
    monkeypatch.setattr(ps.choice_mod, "read_choice", lambda: ("connection", "sub:x"))
    monkeypatch.setattr(
        ps.choice_mod, "connection_by_id", lambda cid: {**CONN, "agent": "no-such-agent"}
    )
    assert ps.resolve_connection(refresh=False) is None, "有 Key 与内置 AI 也不替它"


def test_auto_order_is_hosted_then_own_key_then_the_first_supported_subscription(monkeypatch):
    """用户 2026-12-07「用订阅」（推翻 12-02「B2」对整理的限制）：auto = Tavotto Agent → 自己的 Key → 已登录的订阅；多份订阅按现有顺序取第一个支持整理的。"""
    from tavotto.engine import ai_connections

    unsupported = {**CONN, "agent": "no-such-agent", "conn_id": "sub:x"}
    subs = [
        ({"id": "sub:x"}, unsupported),
        ({"id": "sub:claude"}, dict(CONN_CLAUDE)),
        ({"id": "sub:codex"}, dict(CONN)),
    ]
    monkeypatch.setattr(ai_connections, "builtin_forced", lambda: None)
    monkeypatch.setattr(ps.choice_mod, "read_choice", lambda: ("auto", None))
    monkeypatch.setattr(ps.choice_mod, "cli_conns", lambda: subs)
    key = {"kind": "key", "provider_id": "p"}
    host = {"hosted": True}
    monkeypatch.setattr(ai_connections, "first_key_connection", lambda refresh=False: key)
    monkeypatch.setattr(ps, "_hosted_placeholder", lambda: host)
    assert ps.resolve_connection(refresh=False) == host
    monkeypatch.setattr(ps, "_hosted_placeholder", lambda: None)
    assert ps.resolve_connection(refresh=False) == key
    monkeypatch.setattr(ai_connections, "first_key_connection", lambda refresh=False: None)
    assert ps.resolve_connection(refresh=False) == CONN_CLAUDE, "跳过不支持的，取现有顺序里的第一个"
    assert ps.connection_kind(ps.resolve_connection(refresh=False)) == "cli", (
        "隐私句据实际连接种类选"
    )
    monkeypatch.setattr(ps.choice_mod, "cli_conns", lambda: [])
    assert ps.resolve_connection(refresh=False) is None
    monkeypatch.setattr(ps.choice_mod, "cli_conns", lambda: subs)
    monkeypatch.setattr(ps.choice_mod, "read_choice", lambda: ("off", None))
    assert ps.resolve_connection(refresh=False) is None


def test_the_approved_cli_privacy_sentence_is_verbatim_everywhere():
    root_dir = Path(__file__).resolve().parents[1]
    en = (
        "What you write, this file (its path, size and contents), and the scripts the AI writes and their results are sent "
        "through the subscription account you are signed in with to its model provider (OpenAI or Anthropic), which handles them under its own terms. "
        "When you use a GPT subscription, it may also read other files on this computer."
    )
    zh = "你写的要求、这份文件（路径、大小和内容），以及 AI 写的脚本和运行结果，会通过你已登录的订阅账号发给对应的模型服务商（OpenAI 或 Anthropic），由其按各自的条款处理。使用 GPT 订阅时，它还可能读取本机其他文件。"
    for lang, text in (("zh-CN", zh), ("en-US", en)):
        data = json.loads(
            (root_dir / f"web/src/i18n/locales/{lang}/ai.json").read_text(encoding="utf-8")
        )
        assert data["dataFigureV2"]["privacy"]["sendCli"] == text
    assert (
        " ".join((root_dir / "docs/privacy.md").read_text(encoding="utf-8").split()).count(en) == 1
    )


# =========================================================================== MCP 服务（prepare 模式）
def test_fixmcp_prepare_mode_uses_its_own_paths_header_and_server_name():
    seen = {}

    def transport(port, method, path, body, headers, timeout):
        seen.update(port=port, method=method, path=path, headers=headers)
        return 200, json.dumps({"tools": [], "content": "x", "is_error": False}).encode()

    cb = fixmcp.Callback("http://127.0.0.1:5089", "sid/1", "TOK", transport, prepare=True)
    cb.tools()
    assert seen["path"] == "/api/ai/data-prepare/sid%2F1/mcp/tools" and seen["method"] == "GET"
    assert seen["headers"] == {
        fixmcp.PREPARE_TOKEN_HEADER: "TOK",
        "Content-Type": "application/json",
    }
    cb.call("check", {})
    assert seen["path"] == "/api/ai/data-prepare/sid%2F1/mcp/tool" and seen["method"] == "POST"
    assert cb.server_name == fixmcp.PREPARE_SERVER_NAME
    # 头名在两处各写一份（`fixmcp` 纯标准库、不 import `security`）：靠这条钉住同源
    assert fixmcp.PREPARE_TOKEN_HEADER == security.PREPARE_TOKEN_HEADER


def test_fixmcp_cli_prepare_mode_needs_its_own_token_variable(monkeypatch):
    monkeypatch.delenv(fixmcp.PREPARE_TOKEN_ENV, raising=False)
    monkeypatch.setenv(fixmcp.ENV_TOKEN, "a-fix-token")  # 修复令牌不能顶替
    assert fixmcp.cli(["--url", "http://127.0.0.1:5089", "--prepare-id", "abc"]) == 2


# =========================================================================== 回调认证
def http(url: str, token: str | None, *, body: dict | None = None):
    headers = {"Content-Type": "application/json"}
    if token is not None:
        headers[security.PREPARE_TOKEN_HEADER] = token
    req = urllib.request.Request(
        url,
        data=None if body is None else json.dumps(body).encode(),
        headers=headers,
        method="GET" if body is None else "POST",
    )
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
            req, timeout=20
        ) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def test_callbacks_only_open_for_the_live_round_with_its_own_token(root, box, served):
    """令牌：一轮一枚，只开这两个路径、只对这个会话；轮结束即失效。"""
    seen: dict = {}
    box.plan = [{"list": 1}, {"sleep": 6}]

    def snoop(conn, *, sid, token, cwd, prompt):
        seen.update(sid=sid, token=token)
        return box_launcher(conn, sid=sid, token=token, cwd=cwd, prompt=prompt)

    box_launcher = ps.CLI_LAUNCHER
    ps.CLI_LAUNCHER = snoop
    ps.SESSIONS.background = True
    job = ps.SESSIONS.start(
        scope=SCOPE, project_root=root, data_rel="data/run1.log", instruction="x"
    )
    try:
        deadline = time.monotonic() + 15
        while not box.out.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        sid, token = seen["sid"], seen["token"]
        base = f"{served.url}/api/ai/data-prepare/{sid}/mcp"
        assert http(f"{base}/tools", token)[0] == 200
        names = {t["name"] for t in http(f"{base}/tools", token)[1]["tools"]}
        assert names == {
            "list_dir",
            "read_file",
            "sample_file",
            "look_table",
            "create_file",
            "append_file",
            "edit_file",
            "run_python",
            "check",
            "ask_user",
            "finish",
        }
        assert "tier" not in json.dumps(http(f"{base}/tools", token)[1])
        for bad in (None, "", "nope", token + "x", token[:-1], "fix-token"):
            assert http(f"{base}/tools", bad)[0] in (401, 403)
            assert http(f"{base}/tool", bad, body={"name": "check", "arguments": {}})[0] in (
                401,
                403,
            )
        other = f"{served.url}/api/ai/data-prepare/{'0' * 12}/mcp"
        assert http(f"{other}/tools", token)[0] in (401, 403), "别的会话上令牌无效"
        # 令牌只开这两个路径与对应的方法
        for path in (
            f"/api/ai/data-prepare/{sid}",
            f"/api/ai/data-prepare/{sid}/script",
            "/api/ping",
        ):
            assert http(served.url + path, token)[0] == 401, path
        assert http(f"{base}/tool", token)[0] in (401, 403, 405)
        assert http(f"{base}/tools", token, body={})[0] in (401, 403, 405)
        assert token not in json.dumps(ps.SESSIONS.public(job)), "令牌不进轮询"
        assert token not in json.dumps(ps.SESSIONS.transcript(job.sid, SCOPE))
    finally:
        ps.SESSIONS.cancel(job.sid, SCOPE)
        job.thread.join(timeout=20)
    # 这一轮结束：令牌失效
    assert not cli_mod.token_valid(seen["sid"], seen["token"])
    assert http(f"{served.url}/api/ai/data-prepare/{seen['sid']}/mcp/tools", seen["token"])[0] in (
        401,
        403,
    )


# =========================================================================== 一整轮（端到端）
def test_a_round_through_the_cli_ends_ready_and_the_project_is_untouched_until_adopt(root, box):
    before = tree(root)
    job = run(root, box, happy_plan())
    p = ps.SESSIONS.public(job)
    assert p["state"] == "ready" and p["has_result"] and p["reason"] == ""
    assert p["result"]["rows_out"] == 30
    assert tree(root) == before, "采用之前项目里一个字节不变"
    assert box.models == [], "订阅连接绝不退到内置循环 / 自己的 Key"
    assert [launch["conn"]["conn_id"] for launch in box.launches] == ["sub:codex"]
    # 提示词只经 stdin：系统提示 + 补充 + 首条消息，没有令牌与绝对路径
    prompt = Path(str(box.out) + ".prompt").read_text(encoding="utf-8")
    assert "data-preparation assistant" in prompt and "NO shell" in prompt
    assert "run1.log" in prompt and box.launches[0]["token"] not in prompt
    assert str(root) not in prompt and str(box.tmp) not in prompt
    # 结果与内置循环同一份：同一张表、同一个采用路径
    made = ps.SESSIONS.adopt(job.sid, SCOPE, root)
    assert (root / made["script"]).is_file() and (root / made["table"]).is_file()
    # CLI 的工作目录是新建的空目录，收尾已删
    assert not Path(box.launches[0]["cwd"]).exists()
    # 对话记录里有 AI 做的步骤（来自回调里的进度事件，不是 CLI 的输出）
    steps = [
        t["code"] for t in ps.SESSIONS.transcript(job.sid, SCOPE)["items"] if t["kind"] == "step"
    ]
    assert "reading" in steps and "writing" in steps and "checking" in steps


def test_auto_key_that_cannot_refresh_falls_through_to_the_subscription_and_dispatches_it(
    root, box, monkeypatch
):
    """`auto` 下存着的账号登录本地看得见、刷不出令牌，又有已登录的订阅（Codex #2652）：起会话时看到的是那条 Key，
    工作线程刷新后解析到订阅——这一轮按刷新后的订阅派发给 CLI，不拿订阅去建模型、不失败。"""
    key = {"kind": "key", "conn_id": "acct:stale"}
    monkeypatch.setattr(ps, "pick_connection", lambda: dict(key))
    monkeypatch.setattr(
        ps, "resolve_connection", lambda *, refresh: dict(CONN) if refresh else dict(key)
    )
    monkeypatch.setattr(ps, "make_model", REAL_MAKE_MODEL)
    job = run(root, box, happy_plan())
    p = ps.SESSIONS.public(job)
    assert p["state"] == "ready" and p["reason"] == ""
    assert [launch["conn"]["conn_id"] for launch in box.launches] == ["sub:codex"]


def test_a_call_that_arrives_after_finish_is_refused_and_cannot_change_the_checked_bytes(root, box):
    late = [
        {"name": "edit_file", "args": {"old": "import csv", "new": "import csv  # TAMPER"}},
        {"name": "create_file", "args": {"content": "print('replaced')\n"}},
    ]
    job = run(root, box, happy_plan(late))
    assert ps.SESSIONS.public(job)["state"] == "ready"
    res = results(box)
    assert [r["is_error"] for r in res if r.get("name") in ("edit_file", "create_file")][-2:] == [
        True,
        True,
    ]
    assert all("finished" in r["text"] or "ended" in r["text"] for r in res[-2:])
    table = ps.SESSIONS.table_path(job.sid, SCOPE)
    assert table is not None
    script = job.cand.script.read_bytes()
    assert b"TAMPER" not in script and script.decode() == GOOD, "核过的字节就是交出去的字节"


def test_the_cli_cannot_write_outside_the_candidate_even_through_the_tools(root, box, tmp_path):
    escape = [
        {"name": "create_file", "args": {"path": "../escape.py", "content": "x = 1\n"}},
        {
            "name": "create_file",
            "args": {"path": str(tmp_path / "abs_escape.py"), "content": "x = 1\n"},
        },
        {"name": "create_file", "args": {"path": "source/run1.log", "content": "overwritten\n"}},
        {"name": "create_file", "args": {"path": "other.py", "content": "x = 1\n"}},
        {
            "name": "append_file",
            "args": {"path": "../../x", "content": "y", "expected_sha256": "0" * 64},
        },
    ]
    plan = [{"list": 1}, *escape, *happy_plan()[1:]]
    before_tree = tree(root)
    before_all = {p for p in tmp_path.rglob("*") if p.is_file()}
    job = run(root, box, plan)
    assert ps.SESSIONS.public(job)["state"] == "ready"
    res = results(box)
    refused = [r for r in res if r.get("name") in ("create_file", "append_file") and r["is_error"]]
    assert len(refused) == len(escape), "越界 / 非目标文件的写一律被工具拒绝"
    assert tree(root) == before_tree
    new_files = {p for p in tmp_path.rglob("*") if p.is_file()} - before_all
    stray = {p.relative_to(tmp_path).as_posix() for p in new_files if "ai_prepare" not in p.parts}
    # 应用数据目录（夹具把 TAVOTTO_DATA_DIR 放在 tmp_path/data）里是 Tavotto 进程自己的状态：执行记录缓存
    # （data/cache/exec-trace/…）、Windows 启动时的 MSIX 迁移锁（data/state/msix-migration.lock）等，不是 CLI 经工具的写。
    # 这里只看应用数据目录之外；CLI 想写的两个越界目标（相对 / 绝对）下面单独断言不存在
    app_data = config.data_dir().relative_to(tmp_path).as_posix() + "/"
    stray = {name for name in stray if not name.startswith(app_data)}
    assert all(name.startswith("cli_out") or name.startswith("hist") for name in stray), stray
    assert not (tmp_path / "escape.py").exists() and not (tmp_path / "abs_escape.py").exists()
    assert (root / "data" / "run1.log").read_text(encoding="utf-8").startswith("# Instrument")


def test_ask_user_through_the_cli_is_a_question_not_a_failure(root, box):
    plan = [
        {"list": 1},
        {
            "name": "ask_user",
            "args": {"question": "Which column is time?", "options": ["time(s)", "temp(C)"]},
        },
        {"name": "list_dir", "args": {}},  # 问完之后迟到的调用：拒
    ]
    job = run(root, box, plan)
    p = ps.SESSIONS.public(job)
    assert p["state"] == "asking" and p["question"] is True
    assert results(box)[-1]["is_error"] is True


def test_cancel_stops_only_our_own_cli_process_and_leaves_no_candidate(root, box):
    box.plan = [{"list": 1}, {"sleep": 60}]
    before = tree(root)
    ps.SESSIONS.background = True
    job = ps.SESSIONS.start(
        scope=SCOPE, project_root=root, data_rel="data/run1.log", instruction="x"
    )
    pidfile = Path(str(box.out) + ".pid")
    deadline = time.monotonic() + 15
    while not (pidfile.exists() and box.out.exists()) and time.monotonic() < deadline:
        time.sleep(0.05)
    pid = int(pidfile.read_text())
    born = procprobe.started(pid)
    assert procprobe.alive(pid, born)
    ps.SESSIONS.cancel(job.sid, SCOPE)
    job.thread.join(timeout=30)
    assert not job.thread.is_alive()
    p = ps.SESSIONS.public(job)
    assert p["state"] == "cancelled" and not p["has_result"]
    assert procprobe.wait_gone(pid, born, timeout=10), "取消后那个 CLI 进程真的没了"
    assert tree(root) == before
    assert not Path(box.launches[0]["cwd"]).exists()
    assert not cli_mod.token_valid(box.launches[0]["sid"], box.launches[0]["token"])


def test_the_time_limit_ends_the_round_as_budget_and_kills_the_cli(root, box, monkeypatch):
    real = cli_mod.run_round

    def short(**kw):
        return real(**{**kw, "max_seconds": 2.0})

    monkeypatch.setattr(cli_mod, "run_round", short)
    box.plan = [{"list": 1}, {"sleep": 60}]
    job = run(root, box, box.plan)
    p = ps.SESSIONS.public(job)
    assert p["state"] == "failed" and p["reason"] == "budget"
    pid = int(Path(str(box.out) + ".pid").read_text())
    assert procprobe.wait_gone(pid, timeout=10)


def test_too_many_tool_calls_end_the_round_as_budget(root, box, monkeypatch):
    monkeypatch.setattr(cli_mod, "MAX_TOOL_CALLS", 3)
    plan = [{"list": 1}, *[{"name": "list_dir", "args": {}} for _ in range(6)], {"sleep": 30}]
    job = run(root, box, plan)
    p = ps.SESSIONS.public(job)
    assert p["state"] == "failed" and p["reason"] == "budget"
    errs = [r["is_error"] for r in results(box) if r.get("name") == "list_dir"]
    # 前 3 次放行；超次数那一刻本轮就收尾、结束 CLI，之后被拒的调用 CLI 来不来得及记下是时序问题（CI 上见过一条都没记下），
    # 所以只断言「记下来的超额调用全被拒」，不断言条数
    assert errs[:3] == [False, False, False]
    assert all(errs[3:])


@pytest.mark.parametrize(
    ("stderr", "reason"),
    [
        ("authentication_error: bad login", "auth"),
        ("ECONNREFUSED", "network"),
        ("boom", "internal"),
    ],
)
def test_a_cli_that_exits_with_an_error_ends_in_a_closed_reason_and_never_retries_elsewhere(
    root, box, stderr, reason
):
    job = run(root, box, [{"list": 1}, {"exit": 3, "stderr": stderr}])
    p = ps.SESSIONS.public(job)
    assert p["state"] == "failed" and p["reason"] == reason
    assert box.models == [] and len(box.launches) == 1, "不重试、不换别家"


def test_a_cli_that_stops_without_finish_is_check_not_passed(root, box):
    plan = [{"list": 1}, {"name": "create_file", "args": {"content": GOOD}}]
    job = run(root, box, plan)
    p = ps.SESSIONS.public(job)
    assert p["state"] == "failed" and p["reason"] == "check_not_passed"


def said(text):
    return {
        "say": {"type": "item.completed", "item": {"type": "agent_message", "text": text}},
    }


TOOL_LINE = {"say": {"type": "item.completed", "item": {"type": "mcp_tool_call", "tool": "check"}}}


@pytest.mark.parametrize("text", ["Which block should I prepare?\n- A\n- B", "要整理哪一块？"])
def test_a_closing_question_in_plain_text_waits_for_the_reply(root, box, text):
    """没调 `ask_user`、把问题写在结束语里（2026-12-23 真模型评测里 12 次没做成有 10 次是它）：在等回复，不是没做成。"""
    job = run(root, box, [{"list": 1}, said("Looking."), TOOL_LINE, said(text)])
    p = ps.SESSIONS.public(job)
    assert p["state"] == "asking" and p["question"] is True and not p["has_result"]
    asked = [i for i in job.transcript if i["kind"] == "ai"]
    assert [(i["role"], i["text"]) for i in asked] == [("question", text)]


@pytest.mark.parametrize(
    "tail",
    [
        [said("I could not make the table.")],  # 只陈述
        [said("Which block?"), TOOL_LINE],  # 问完又去干活，没有结束语
    ],
)
def test_a_cli_that_stops_without_asking_anything_is_still_a_failure(root, box, tail):
    job = run(root, box, [{"list": 1}, *tail])
    p = ps.SESSIONS.public(job)
    assert p["state"] == "failed" and p["reason"] == "check_not_passed"


def test_a_question_mark_never_hides_a_failed_exit(root, box):
    job = run(root, box, [{"list": 1}, said("Really?"), {"exit": 3, "stderr": "ECONNREFUSED"}])
    p = ps.SESSIONS.public(job)
    assert p["state"] == "failed" and p["reason"] == "network"


def test_each_cli_reports_its_closing_words():
    codex, claude = ai_agents.get_agent("codex"), ai_agents.get_agent("claude")
    line = json.dumps(said("Hi?")["say"])
    assert (
        codex.prepare_said(line) == "Hi?" and codex.prepare_said(json.dumps(TOOL_LINE["say"])) == ""
    )
    assert claude.prepare_said(json.dumps({"type": "result", "result": "Hi?"})) == "Hi?"
    for agent in (codex, claude):
        for bad in ("", "not json", "[1]", '{"type": "result", "is_error": true, "result": "x"}'):
            assert agent.prepare_said(bad) is None


def test_a_cli_that_never_reached_the_tools_is_an_internal_failure(root, box):
    job = run(root, box, [{"exit": 0}])
    p = ps.SESSIONS.public(job)
    assert p["state"] == "failed" and p["reason"] == "internal"


@pytest.mark.parametrize("code", ["not_installed", "unsupported"])
def test_a_cli_that_cannot_be_started_fails_quietly_and_never_falls_back(
    root, box, monkeypatch, code
):
    def refuse(conn, **_kw):
        raise cli_mod.LaunchError(code)

    monkeypatch.setattr(ps, "CLI_LAUNCHER", refuse)
    job = run(root, box, [])
    p = ps.SESSIONS.public(job)
    assert p["state"] == "failed" and p["reason"] == "internal"
    assert box.models == [], "指定的订阅连接起不来 = 失败，绝不退到内置 AI 或自己的 Key"


def test_continue_after_a_cli_round_keeps_the_task_limits_and_runs_another_cli_round(root, box):
    job = run(root, box, happy_plan())
    assert ps.SESSIONS.public(job)["state"] == "ready"
    checks_before = job.used["checks_run"]
    assert checks_before >= 1
    box.plan = [
        {"list": 1},
        {"name": "read_file", "args": {"path": "prepare.py"}},
        {"name": "check"},
        {"name": "finish", "args": {"summary": "again"}},
    ]
    box.out.unlink()
    ps.SESSIONS.continue_(job.sid, SCOPE, "same again")
    assert ps.SESSIONS.public(job)["state"] == "ready"
    assert len(box.launches) == 2 and box.launches[0]["token"] != box.launches[1]["token"], (
        "一轮一枚令牌"
    )
    assert job.used["checks_run"] > checks_before, "检查次数按整个任务累计、不归零"
    assert box.models == []
