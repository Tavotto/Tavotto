"""ADR 0221 第 5 期：`run_environment_selftest`（run 档）——在用户机器上把产品的环境自检现场复现一次。

判据的主语：工具**返回的 JSON**（形状、闭集、没有路径原文）、worker 回复里的位置类别、`worker_self_test` 的请求。
一切在 tmp_path；密钥与用户名运行时拼接；Windows 分支用 monkeypatch 模拟（未在真 Windows 上跑）。
"""

# ruff: noqa: F811 — 夹具从兄弟文件导入复用
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tavotto.engine import deprepair, envdiag, figcapture
from tavotto.engine.fixtools import REGISTRY, STAGE_OF_TOOL, envprobe
from tests.test_fixtools import call, make_ctx
from tests.test_fixtools_change import box  # noqa: F401 - box 是夹具

USER = "alice" + "-lab"
HOME_PATH = f"C:\\Users\\{USER}\\AppData\\Local\\Temp\\tavotto-selftest-x1y2"
CANARY = "sk-ant-" + "api03-CANARYsecretValue1234567890"
FACT_KEYS = {"short_name_8dot3", "non_ascii", "synced_or_redirected", "length_ge_200"}

BLOCKED_ERROR = {
    "code": "safe_file_operation_blocked",
    "message": f"{HOME_PATH} 被拦",
    "operations": [{"op": "os.replace", "kind": "rename", "count": 1}],
    "fidelity": {
        "level": "deviated",
        "blocked": [{"op": "os.replace", "kind": "rename", "count": 1}],
        "intercepted": [
            {"op": "os.replace", "kind": "rename", "count": 2},
            {"op": "savefig", "kind": "savefig", "count": 1},
        ],
        "signals": [{"kind": "savefig", "via": "stat", "count": 1}],
        "unobserved": ["C extension fopen"],
    },
    "selftest_zones": [
        {"op": "os.replace", "kind": "rename", "zone": "project", "count": 2},
        {"op": "savefig", "kind": "savefig", "zone": "out", "count": 1},
    ],
}


def _runner(res, probe_fill):
    """注入执行器：把 `res` 当 `worker_self_test` 的返回，`probe_fill` 写进探针。"""
    seen = {}

    def run(python, *, probe):
        seen["python"] = python
        probe.update(probe_fill)
        return res

    run.seen = seen
    return run


def _ctx(box, runner):
    return make_ctx(box, environments={"e": "py-for-e"}, selftest_runner=runner)


def _result(ctx):
    r = call(ctx, "run_environment_selftest", {"env": "e"})
    assert not r.is_error, r.content
    return json.loads(r.content)


def _blocked_res():
    failure = deprepair._selftest_failure(
        deprepair.SELFTEST_STAGE_ERROR_REPLY, exit_code=1, worker_code="safe_file_operation_blocked"
    )
    return {"ok": False, "detail": "x", "failure": failure}


# --------------------------------------------------------------------------- 登记
def test_registered_as_run_tier_and_stage_diagnose():
    tool = REGISTRY["run_environment_selftest"]
    assert tool.tier == "run" and not tool.waits_for_user
    assert STAGE_OF_TOOL["run_environment_selftest"] == "diagnose"
    assert "changes nothing" in tool.description  # 对模型如实说它只读


def test_unknown_environment_id_is_refused_without_running(box):
    runner = _runner({"ok": True}, {})
    r = call(_ctx(box, runner), "run_environment_selftest", {"env": "nope"})
    assert r.is_error and r.code == "env_unknown"
    assert "python" not in runner.seen  # 没起任何东西


def test_env_id_is_resolved_to_its_interpreter(box):
    runner = _runner({"ok": True, "figures": 1}, {})
    _result(_ctx(box, runner))
    assert runner.seen["python"] == "py-for-e"


# --------------------------------------------------------------------------- 三种结果
def test_passing_selftest_reports_figures_and_ledger_summary(box):
    reply = {
        "ok": True,
        "runtime": {
            "fidelity": {
                "level": "none_observed",
                "blocked": [],
                "intercepted": [{"op": "os.remove", "kind": "delete", "count": 1}],
                "signals": [],
                "unobserved": [],
            }
        },
        "selftest_zones": [{"op": "os.remove", "kind": "delete", "zone": "sandbox", "count": 1}],
    }
    out = _result(
        _ctx(box, _runner({"ok": True, "figures": 1}, {"reply": reply, "stderr_tail": "[guard] x"}))
    )
    assert out["outcome"] == "ok" and out["figures"] == 1 and "failure" not in out
    assert out["ledger"]["operations"] == []
    assert out["ledger"]["fidelity"]["level"] == "none_observed"
    assert out["ledger"]["fidelity"]["intercepted"] == [
        {"op": "os.remove", "kind": "delete", "count": 1}
    ]
    assert out["ledger"]["zones"] == reply["selftest_zones"]
    assert out["stderr_tail"] == "[guard] x"
    assert set(out["path_facts"]) == FACT_KEYS


def test_blocked_selftest_carries_ledger_zones_and_stderr(box):
    tail = f"[guard] 跳过改名 {HOME_PATH}\\out\\a.png\nPermissionError: {HOME_PATH}"
    reply = {"ok": False, "error": BLOCKED_ERROR}
    out = _result(_ctx(box, _runner(_blocked_res(), {"reply": reply, "stderr_tail": tail})))
    assert out["outcome"] == "failed"
    assert out["failure"] == {
        "stage": "error_reply",
        "exit_code": 1,
        "worker_code": "safe_file_operation_blocked",
        "structure": [],
        "engine_frame": None,
    }
    ledger = out["ledger"]
    assert ledger["operations"] == [{"op": "os.replace", "kind": "rename", "count": 1}]
    assert ledger["fidelity"]["level"] == "deviated"
    assert ledger["fidelity"]["blocked"] == [{"op": "os.replace", "kind": "rename", "count": 1}]
    assert ledger["fidelity"]["signals"] == [{"kind": "savefig", "via": "stat", "count": 1}]
    assert "unobserved" not in ledger["fidelity"]
    assert ledger["zones"] == BLOCKED_ERROR["selftest_zones"]
    assert out["stderr_tail"]  # 带回来了（内容的脱敏见下一条）


def test_no_reply_still_returns_stderr_and_path_facts(box):
    failure = deprepair._selftest_failure(deprepair.SELFTEST_STAGE_NO_REPLY, exit_code=1)
    out = _result(
        _ctx(
            box,
            _runner(
                {"ok": False, "failure": failure}, {"stderr_tail": "Traceback...\nImportError"}
            ),
        )
    )
    assert out["outcome"] == "failed" and out["failure"]["stage"] == "no_reply"
    assert out["ledger"] == {"operations": [], "fidelity": None, "zones": []}
    assert "ImportError" in out["stderr_tail"] and set(out["path_facts"]) == FACT_KEYS


def test_other_worker_codes_do_not_report_operations(box):
    reply = {
        "ok": False,
        "error": {"code": "script_error", "operations": BLOCKED_ERROR["operations"]},
    }
    out = _result(_ctx(box, _runner(_blocked_res(), {"reply": reply})))
    assert out["ledger"]["operations"] == []


def test_runner_crash_still_returns_path_facts(box):
    def boom(python, *, probe):
        raise OSError("disk gone")

    r = call(_ctx(box, boom), "run_environment_selftest", {"env": "e"})
    assert r.is_error and r.code == "selftest_crashed"
    body = json.loads(r.content)
    assert body["outcome"] == "error" and body["error_type"] == "OSError"
    assert set(body["path_facts"]) == FACT_KEYS and "disk gone" not in r.content


# --------------------------------------------------------------------------- 输出里没有路径原文
def test_output_has_no_path_text_secret_or_open_strings(box):
    hostile = {
        "ok": False,
        "error": {
            **BLOCKED_ERROR,
            "operations": [
                {"op": HOME_PATH, "kind": "rename", "count": 1},  # 开放字符串当 op
                {"op": "os.remove", "kind": HOME_PATH, "count": 1},
                {"op": "os.remove", "kind": "delete", "count": True},
                {"op": "os.remove", "kind": "delete", "count": 10**9},
            ],
            "selftest_zones": [
                {"op": "os.remove", "kind": "delete", "zone": HOME_PATH, "count": 1},
                {"op": "os.remove", "kind": "delete", "zone": "temp", "count": 1},
            ],
            "selftest_fidelity": {
                "level": "deviated",
                "blocked": [HOME_PATH, {"op": "os.remove", "kind": "delete", "count": 1}],
                "intercepted": [],
                "signals": [{"kind": "delete", "via": HOME_PATH, "count": 1}],
            },
        },
    }
    real_home = str(Path.home())  # 诊断包同一套脱敏只认**这台机器**的主目录
    tail = f"open({real_home}/lab/x.csv) key={CANARY}"
    r = call(
        _ctx(box, _runner(_blocked_res(), {"reply": hostile, "stderr_tail": tail})),
        "run_environment_selftest",
        {"env": "e"},
    )
    out = json.loads(r.content)
    assert out["ledger"]["operations"] == [{"op": "os.remove", "kind": "delete", "count": 9999}]
    assert out["ledger"]["zones"] == [
        {"op": "os.remove", "kind": "delete", "zone": "temp", "count": 1}
    ]
    assert out["ledger"]["fidelity"]["blocked"] == [
        {"op": "os.remove", "kind": "delete", "count": 1}
    ]
    assert out["ledger"]["fidelity"]["signals"] == []
    assert CANARY not in r.content and real_home not in r.content and HOME_PATH not in r.content


def test_stderr_tail_is_bounded_and_keeps_the_end(box):
    out = _result(_ctx(box, _runner(_blocked_res(), {"stderr_tail": "A" * 20000 + "THE-END"})))
    assert len(out["stderr_tail"]) <= 4096 and out["stderr_tail"].endswith("THE-END")


def test_closed_sets_come_from_the_ledger_itself():
    L = figcapture.BlockedFileOps
    assert set(L.ZONES) == {"out", "sandbox", "project", "temp", "other"}
    rows = envprobe.ledger_shape(
        {
            "ok": False,
            "error": {
                "code": "safe_file_operation_blocked",
                "operations": [{"op": op, "kind": "delete", "count": 1} for op in L.OPS],
                "selftest_zones": [
                    {"op": "os.remove", "kind": "delete", "zone": z, "count": 1} for z in L.ZONES
                ],
            },
        }
    )
    assert len(rows["operations"]) == len(L.OPS) and len(rows["zones"]) == len(L.ZONES)


# --------------------------------------------------------------------------- 本机路径事实
@pytest.fixture
def posix(monkeypatch):
    monkeypatch.setattr(envprobe, "_is_windows", lambda: False)
    for name in (*envprobe._ONEDRIVE_ENV, "HOMESHARE"):
        monkeypatch.delenv(name, raising=False)


def test_plain_path_has_all_false(posix):
    assert envprobe.path_facts("/var/tmp/x") == {
        "short_name_8dot3": False,
        "non_ascii": False,
        "synced_or_redirected": "none",
        "length_ge_200": False,
    }


def test_short_name_is_windows_only_and_needs_a_different_long_name(monkeypatch, posix):
    path = "C:\\Users\\ALICE~1\\AppData\\Local\\Temp"
    assert envprobe.path_facts(path)["short_name_8dot3"] is False  # 非 Windows 恒 false
    monkeypatch.setattr(envprobe, "_is_windows", lambda: True)
    monkeypatch.setattr(
        envprobe, "_long_path_name", lambda p: "C:\\Users\\alice-lab\\AppData\\Local\\Temp"
    )
    assert envprobe.path_facts(path)["short_name_8dot3"] is True
    monkeypatch.setattr(envprobe, "_long_path_name", lambda p: path.lower())  # 只是大小写不同
    assert envprobe.path_facts(path)["short_name_8dot3"] is False
    monkeypatch.setattr(envprobe, "_long_path_name", lambda p: None)  # 查不到
    assert envprobe.path_facts(path)["short_name_8dot3"] is False
    called = []
    monkeypatch.setattr(envprobe, "_long_path_name", lambda p: called.append(p) or "x")
    envprobe.path_facts("C:\\Users\\alice\\Temp")  # 没有 `~` 就不必问系统
    assert called == []


def test_non_ascii_and_length(posix):
    assert envprobe.path_facts("/tmp/用户/x")["non_ascii"] is True
    assert envprobe.path_facts("/" + "a" * 198)["length_ge_200"] is False  # 199 个字符
    assert envprobe.path_facts("/" + "a" * 199)["length_ge_200"] is True  # 200 个字符


@pytest.mark.parametrize(
    ("path", "env", "expected"),
    [
        ("C:\\Users\\a\\OneDrive\\Temp", {}, "onedrive"),
        ("C:\\Users\\a\\OneDrive - Contoso\\Temp", {}, "onedrive"),
        ("D:\\sync\\tmp", {"OneDrive": "D:\\Sync"}, "onedrive"),
        ("D:\\sync\\tmp", {"OneDriveCommercial": "d:\\SYNC\\"}, "onedrive"),
        ("D:\\syncing\\tmp", {"OneDrive": "D:\\sync"}, "none"),  # 前缀相同但不是同一目录
        ("/Users/a/Dropbox/tmp", {}, "cloud_drive"),
        ("/Users/a/Library/Mobile Documents/x", {}, "cloud_drive"),
        ("\\\\server\\share\\tmp", {}, "network"),
        ("//server/share/tmp", {}, "network"),
        ("Z:\\profile\\tmp", {"HOMESHARE": "Z:\\profile"}, "network"),
        ("/var/tmp", {}, "none"),
    ],
)
def test_sync_and_redirect_rules(monkeypatch, posix, path, env, expected):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    assert envprobe.path_facts(path)["synced_or_redirected"] == expected


def test_path_facts_never_contain_the_path_text(posix):
    facts = envprobe.path_facts(HOME_PATH)
    assert HOME_PATH not in json.dumps(facts) and USER not in json.dumps(facts)
    assert set(facts) == FACT_KEYS


# --------------------------------------------------------------------------- worker_self_test 的探针参数
class _FakeProc:
    def __init__(self, stdout="", stderr="", returncode=0):
        self._out, self._err, self.returncode = stdout, stderr, returncode

    def communicate(self, _input=None, timeout=None):
        return self._out, self._err

    def kill(self):
        pass

    def wait(self, timeout=None):
        return self.returncode

    def poll(self):
        return self.returncode


@pytest.fixture
def fake_worker(monkeypatch, tmp_path):
    monkeypatch.setattr(
        deprepair.launcher, "activate_within", lambda python, env, budget: (env, budget)
    )
    root = tmp_path / "tavotto-selftest-abc"
    root.mkdir()
    monkeypatch.setattr(
        deprepair.tempfile, "mkdtemp", lambda prefix="": (root.mkdir(exist_ok=True), str(root))[1]
    )
    holder = {"root": root, "envelopes": []}
    real = deprepair.pool.build_envelope

    def _envelope(body, **kw):
        env = real(body, **kw)
        holder["envelopes"].append(env)
        return env

    monkeypatch.setattr(deprepair.pool, "build_envelope", _envelope)

    def _popen(argv, **kwargs):
        build = holder["envelopes"][0]
        resp = holder["reply"](build)
        return _FakeProc(
            stdout=json.dumps(resp) + "\n", stderr=holder.get("stderr", ""), returncode=0
        )

    monkeypatch.setattr(deprepair.subprocess, "Popen", _popen)
    monkeypatch.setattr(deprepair, "_kill", lambda proc: None)
    return holder


def _reply(build, **body):
    return {
        "protocol_version": deprepair.pool.PROTOCOL_VERSION,
        "request_id": build["request_id"],
        **body,
    }


def test_probe_flag_is_sent_only_when_asked(fake_worker):
    fake_worker["reply"] = lambda b: _reply(b, ok=True, stems={"a": 1})
    assert deprepair.worker_self_test("python3") == {"ok": True, "figures": 1}
    assert "selftest_probe" not in fake_worker["envelopes"][0]["payload"]
    fake_worker["envelopes"].clear()
    probe: dict = {}
    assert deprepair.worker_self_test("python3", probe=probe) == {"ok": True, "figures": 1}
    assert fake_worker["envelopes"][0]["payload"]["selftest_probe"] is True
    assert probe["reply"]["ok"] is True


def test_probe_masks_the_selftest_root_in_stderr(fake_worker):
    root = str(fake_worker["root"])
    fake_worker["reply"] = lambda b: _reply(b, ok=False, error={"code": "script_error"})
    fake_worker["stderr"] = (
        f"[guard] 跳过删除 {root}/project/a.png\n{root.replace('/', chr(92))}\\out"
    )
    probe: dict = {}
    deprepair.worker_self_test("python3", probe=probe)
    assert str(fake_worker["root"]) not in probe["stderr_tail"]
    assert "<selftest>" in probe["stderr_tail"]


def test_probe_fills_stderr_even_without_a_reply(fake_worker):
    fake_worker["reply"] = lambda b: {"not": "a reply"}
    fake_worker["stderr"] = "boom"
    probe: dict = {}
    res = deprepair.worker_self_test("python3", probe=probe)
    assert res["ok"] is False and probe == {"stderr_tail": "boom"}


# --------------------------------------------------------------------------- 账本的位置类别 + 真 worker
def test_ledger_zones_classifies_by_location_without_exposing_paths(tmp_path):
    out, sandbox, project, other = (
        tmp_path / n for n in ("out", "sandbox", "project", "elsewhere")
    )
    for d in (out, sandbox, project, other):
        d.mkdir()
    ledger = figcapture.BlockedFileOps()
    ledger.blocked("os.remove", ledger.KIND_DELETE, str(project / "a.png"))
    ledger.blocked("os.remove", ledger.KIND_DELETE, str(project / "b.png"))
    ledger.blocked("savefig", ledger.KIND_SAVEFIG, str(out / "c.png"))
    ledger.blocked("os.rename", ledger.KIND_RENAME, str(sandbox / "d"), str(other / "e"))
    ledger.blocked("os.remove", ledger.KIND_DELETE, str(other / "f.png"))
    roots = [("out", out), ("sandbox", sandbox), ("project", project), ("temp", tmp_path)]
    zones = ledger.zones(roots)
    assert zones == [
        {"op": "os.remove", "kind": "delete", "zone": "project", "count": 2},
        {
            "op": "os.remove",
            "kind": "delete",
            "zone": "temp",
            "count": 1,
        },  # elsewhere 在 tmp_path 下
        {"op": "os.rename", "kind": "rename", "zone": "sandbox", "count": 1},  # 改名按源归类
        {"op": "savefig", "kind": "savefig", "zone": "out", "count": 1},
    ]
    assert str(tmp_path) not in json.dumps(zones)
    assert {z["zone"] for z in ledger.zones([])} == {"other"}  # 没有根 = 全是 other


def test_ledger_zones_spill_and_lost_fold_into_other(tmp_path):
    ledger = figcapture.BlockedFileOps()
    ledger.MAX_EVENTS = 1
    for n in range(3):
        ledger.blocked("os.remove", ledger.KIND_DELETE, str(tmp_path / f"{n}.png"))
    zones = ledger.zones([("project", tmp_path)])
    assert sum(z["count"] for z in zones) == 3 and {z["zone"] for z in zones} == {"project"}
    ledger._spill[("os.remove", "delete", False)]["lost"] = True
    assert {z["zone"] for z in ledger.zones([("project", tmp_path)])} == {"project", "other"}


def _real_selftest(probe):
    return deprepair.worker_self_test(sys.executable, probe=probe)


def test_real_worker_reports_ledger_only_when_probed():
    """真起 worker（产品同一条自检）：带探针才回账本摘要与位置类别；不带就与以前逐字节相同。"""
    pytest.importorskip("matplotlib")
    probe: dict = {}
    res = _real_selftest(probe)
    assert res["ok"] is True, res
    reply = probe["reply"]
    assert reply["selftest_fidelity"]["level"] in figcapture.BlockedFileOps.LEVELS
    assert isinstance(reply["selftest_zones"], list)
    plain = deprepair.worker_self_test(sys.executable)
    assert plain == {"ok": True, "figures": res["figures"]}


def test_real_worker_failure_reply_also_carries_the_facts(tmp_path, monkeypatch):
    """失败的回复（`exc.extra`）一样带账本事实：把自检脚本换成一个必然报错的。"""
    pytest.importorskip("matplotlib")
    monkeypatch.setattr(
        deprepair,
        "_SELFTEST_SCRIPT",
        "import os\nos.remove('never-existed-1')\nraise RuntimeError('boom')\n",
    )
    probe: dict = {}
    res = _real_selftest(probe)
    assert res["ok"] is False
    err = probe["reply"]["error"]
    assert "selftest_fidelity" in err and isinstance(err["selftest_zones"], list)
    out = envprobe.selftest_report(res, probe, envprobe.path_facts())
    assert out["outcome"] == "failed" and out["ledger"]["fidelity"] is not None
    assert str(tmp_path) not in json.dumps(out)
    assert "tavotto-selftest-" not in out.get("stderr_tail", "")


def test_probe_leaves_the_environment_alone(box, monkeypatch):
    """只读：不进诊断记录、不换代、不装包。"""
    runner = _runner({"ok": True, "figures": 1}, {})
    before = envdiag.recent_checks(box.proj)
    _result(_ctx(box, runner))
    assert envdiag.recent_checks(box.proj) == before


def test_worker_subprocess_is_still_a_separate_process():
    assert subprocess.Popen is not None  # 防止上面的 monkeypatch 漏到别的用例（夹具已还原）


def test_stderr_tail_stays_out_of_the_repair_transcript(box):
    """`stderr_tail` 只给本机模型：转录（→ 诊断包 detail-runs.json 的 fix_sessions）里有结论与账本、没有自检原文（#2397 Codex）。"""
    sentinel = "LOCAL-ONLY-SELFTEST-STDERR-4417"
    ctx = _ctx(box, _runner(_blocked_res(), {"stderr_tail": "Traceback...\n" + sentinel}))
    out = _result(ctx)
    assert sentinel in out["stderr_tail"]  # 模型这一侧仍拿得到
    dumped = json.dumps(ctx.transcript, ensure_ascii=False)
    assert "run_environment_selftest" in dumped
    assert sentinel not in dumped and "stderr_tail" not in dumped
    (entry,) = ctx.transcript
    kept = json.loads(entry["text"])
    assert kept["outcome"] == out["outcome"] and kept["path_facts"] == out["path_facts"]


def test_crashed_selftest_keeps_stderr_out_of_the_transcript(box):
    sentinel = "LOCAL-ONLY-CRASH-STDERR-9902"

    def boom(python, *, probe):
        probe["stderr_tail"] = sentinel
        raise RuntimeError("no")

    ctx = _ctx(box, boom)
    r = call(ctx, "run_environment_selftest", {"env": "e"})
    assert r.is_error and sentinel in r.content
    assert sentinel not in json.dumps(ctx.transcript, ensure_ascii=False)
