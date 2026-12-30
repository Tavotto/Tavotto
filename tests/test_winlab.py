"""Windows Lab 执行器（docs/rules/ci/windows-lab.md）的看护用例。

真机行为（Job Object、ForceCommand、代理连通）只在 Lab 上实测；这里钉住
不依赖真机的契约：任务闭集与参数审计、清理不跟随链接、代理失败不回落直连、
提交可信度、代理模板只绑回环、同源的散列钉子。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WINLAB = ROOT / "scripts" / "winlab"
sys.path.insert(0, str(ROOT / "scripts" / "ci"))
sys.path.insert(0, str(WINLAB))

import agent as A  # noqa: E402

import winlab as W  # noqa: E402

RUN = "20261024T120000Z-abc123"


# --------------------------------------------------------------------------- 任务闭集
def test_registered_fixed_test_lists_exist_in_repo():
    for task in A.TASKS.values():
        for sel in task.tests:
            assert (ROOT / sel.split("::")[0]).is_file(), (task.id, sel)


def test_every_task_states_claim_and_unverified():
    for task in A.TASKS.values():
        assert task.claim and task.unverified, task.id


def test_build_tasks_never_route_through_the_proxy():
    # 依赖下载、构建、普通测试只许直连：DMIT 是日常节点，大流量不许进代理
    for task in A.TASKS.values():
        if task.kind in ("pytest", "hosts"):
            assert task.networks == ("direct",), task.id


@pytest.mark.parametrize(
    "sel",
    [
        "-k",
        "--pdb",
        "tests/test_x.py --pdb",
        "tests/../setup.py",
        "tests/a/../../x.py",
        "src/tavotto/x.py",
        "C:/x/tests/a.py",
        "tests/test_x.py;whoami",
        "tests/test_x.py::t -x",
        "tests\\test_x.py",
    ],
)
def test_test_selectors_cannot_smuggle_options_or_escape(sel):
    err = A.validate_test_args(A.TASKS["pytest"], [sel], None, "direct")
    assert err and "selector" in err


def test_valid_selector_and_required_arguments():
    assert (
        A.validate_test_args(
            A.TASKS["pytest"], ["tests/test_windows_regressions.py::test_a[x-1]"], None, "direct"
        )
        is None
    )
    assert "requires --tests" in A.validate_test_args(A.TASKS["pytest"], [], None, "direct")
    assert "requires --shard" in A.validate_test_args(A.TASKS["pytest-shard"], [], None, "direct")
    assert "does not accept --tests" in A.validate_test_args(
        A.TASKS["render-roundtrip"], ["tests/test_a.py"], None, "direct"
    )
    assert "network" in A.validate_test_args(A.TASKS["pytest"], ["tests/test_a.py"], None, "trojan")
    for bad in ("0/4", "5/4", "1/", "a/b", "1/4 -x"):
        assert A.validate_test_args(A.TASKS["pytest-shard"], [], bad, "direct"), bad
    assert A.validate_test_args(A.TASKS["pytest-shard"], [], "2/4", "direct") is None


@pytest.mark.parametrize(
    "argv",
    [
        ["powershell"],
        ["cmd", "/c", "whoami"],
        ["test", "anything"],
        ["test", "pytest", "--tests", "tests/test_a.py", "--", "-x"],
        ["prepare", "--sha", "HEAD"],
        ["reports", "--id", "..\\..\\secrets\\sing-box"],
    ],
)
def test_agent_rejects_unregistered_commands(argv, tmp_path, capsys):
    rc = A.main(argv, lab=A.Lab(tmp_path))
    text = capsys.readouterr().out
    out = json.loads(text[text.index("{") :])
    assert rc != 0 and out["result"] == "error"


def test_ssh_entry_parses_only_ssh_original_command(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("SSH_ORIGINAL_COMMAND", "status")
    monkeypatch.setattr(sys, "argv", ["agent.py", "--ssh"])
    assert A.main(lab=A.Lab(tmp_path)) == 0
    assert '"lock": null' in capsys.readouterr().out


# --------------------------------------------------------------------------- 网络模式
def test_direct_mode_strips_every_proxy_variable():
    env = A.network_env(
        "direct", {"HTTPS_PROXY": "x", "http_proxy": "y", "ALL_PROXY": "z", "PATH": "p"}
    )
    assert env == {"PATH": "p"}


@pytest.mark.parametrize("mode,port", [("trojan", 7890), ("hysteria2", 7891)])
def test_proxy_mode_is_per_process_and_keeps_local_traffic_local(mode, port):
    env = A.network_env(mode, {"PATH": "p"})
    assert env["HTTPS_PROXY"] == f"http://127.0.0.1:{port}"
    for local in ("localhost", "127.0.0.1", "::1", "100.64.0.0/10", ".ts.net"):
        assert local in env["NO_PROXY"].split(",")


def test_unknown_mode_is_an_error():
    with pytest.raises(ValueError):
        A.network_env("auto", {})


def test_proxy_down_is_environment_unavailable_not_a_direct_fallback(monkeypatch):
    monkeypatch.setattr(A, "_tcp_open", lambda *a, **k: False)

    def boom(*a, **k):
        raise AssertionError("must not send any request when the proxy entry is down")

    monkeypatch.setattr(A, "_timed_request", boom)
    monkeypatch.setattr(A, "egress_digest", boom)
    rec = A.probe_mode("trojan", "0" * 64)
    assert rec["result"] == "environment_unavailable"


def test_proxy_egress_must_be_the_dmit_node(monkeypatch):
    monkeypatch.setattr(A, "_tcp_open", lambda *a, **k: True)
    monkeypatch.setattr(
        A, "egress_digest", lambda mode: {"ok": True, "sha256": "f" * 64, "ttfb_ms": 1}
    )
    assert A.probe_mode("hysteria2", "0" * 64)["result"] == "failed"
    assert A.probe_mode("hysteria2", None)["result"] == "environment_unavailable"


def _probe(monkeypatch, mode, outcome, stream_ok=True):
    """outcome: 目标名 -> 单次请求结果（对 3 个样本都一样）；其余目标一律通。"""
    monkeypatch.setattr(A, "_tcp_open", lambda *a, **k: True)
    monkeypatch.setattr(
        A, "egress_digest", lambda m: {"ok": True, "sha256": "0" * 64, "ttfb_ms": 1}
    )
    ok = {"ok": True, "status": 200, "ttfb_ms": 5}
    by_url = {url: outcome.get(name, ok) for name, url in A.PROBE_TARGETS}
    monkeypatch.setattr(A, "_timed_request", lambda opener, url, *a, **k: by_url[url])
    monkeypatch.setattr(A, "_stream_probe", lambda m: {"ok": stream_ok})
    return A.probe_mode(mode, "0" * 64)


FAIL = {"ok": False, "error": "TimeoutError"}
TLS = {"ok": False, "error": "tls_verify_failed"}


@pytest.mark.parametrize("mode", ["trojan", "hysteria2"])
def test_proxy_mode_passes_when_everything_is_reachable(monkeypatch, mode):
    assert _probe(monkeypatch, mode, {})["result"] == "passed"


@pytest.mark.parametrize("mode", ["trojan", "hysteria2"])
@pytest.mark.parametrize("target", sorted(A.PROBE_MUST_REACH["trojan"]))
def test_proxy_mode_failed_when_a_required_target_is_unreachable(monkeypatch, mode, target):
    rec = _probe(monkeypatch, mode, {target: FAIL})
    assert rec["result"] == "failed" and target in rec["reason"]


@pytest.mark.parametrize("mode", ["trojan", "hysteria2"])
def test_proxy_mode_all_targets_zero_of_three_is_failed(monkeypatch, mode):
    rec = _probe(monkeypatch, mode, {n: FAIL for n, _ in A.PROBE_TARGETS})
    assert rec["result"] == "failed"


@pytest.mark.parametrize("mode", ["trojan", "hysteria2"])
def test_proxy_mode_stream_failure_is_failed(monkeypatch, mode):
    rec = _probe(monkeypatch, mode, {}, stream_ok=False)
    assert rec["result"] == "failed" and "stream" in rec["reason"]


@pytest.mark.parametrize("mode", ["direct", "trojan", "hysteria2"])
def test_tls_verify_failure_is_failed_in_every_mode(monkeypatch, mode):
    # chatgpt_web 直连时本就不要求可达，但证书校验失败仍是中间人信号
    rec = _probe(monkeypatch, mode, {"chatgpt_web": TLS})
    assert rec["result"] == "failed" and "tls_verify_failed" in rec["reason"]


def test_direct_mode_tolerates_blocked_overseas_targets_but_records_it(monkeypatch):
    rec = _probe(
        monkeypatch,
        "direct",
        {"anthropic_api": {"ok": True, "status": 403, "ttfb_ms": 9}, "openai_api": FAIL},
        stream_ok=False,
    )
    assert rec["result"] == "passed"
    assert rec["targets"]["anthropic_api"]["expected_unreachable"] is True
    assert rec["targets"]["openai_api"]["expected_unreachable"] is True
    assert "expected_unreachable" not in rec["targets"]["pypi_mirror"]


def test_direct_mode_needs_the_domestic_mirror(monkeypatch):
    rec = _probe(monkeypatch, "direct", {"pypi_mirror": FAIL})
    assert rec["result"] == "failed" and "pypi_mirror" in rec["reason"]


def test_probe_expectations_cover_every_mode_and_known_target():
    names = {n for n, _ in A.PROBE_TARGETS}
    assert set(A.PROBE_MUST_REACH) == set(A.NETWORK_MODES) == set(A.PROBE_STREAM_REQUIRED)
    assert all(v <= names for v in A.PROBE_MUST_REACH.values())


def test_one_unavailable_mode_never_aggregates_to_passed(monkeypatch, tmp_path):
    monkeypatch.setattr(
        A,
        "probe_mode",
        lambda m, e: {
            "mode": m,
            "result": "passed" if m != "hysteria2" else "environment_unavailable",
        },
    )
    monkeypatch.setattr(A, "fail_closed_probe", lambda: {"result": "passed"})
    monkeypatch.setattr(A, "proxy_listeners", lambda: {})
    body = A.run_network_task(A.Lab(tmp_path), list(A.NETWORK_MODES))
    assert body["result"] == "environment_unavailable"


# --------------------------------------------------------------------------- 代理模板
def _template():
    return json.loads((WINLAB / "sing-box.template.json").read_text(encoding="utf-8"))


def test_template_listens_on_loopback_only_and_never_sets_system_proxy():
    t = _template()
    ports = {}
    for ib in t["inbounds"]:
        assert ib["listen"] == "127.0.0.1"
        assert ib["set_system_proxy"] is False
        ports[ib["tag"]] = ib["listen_port"]
    assert ports == {
        "in-trojan": A.PROXY_PORTS["trojan"],
        "in-hysteria2": A.PROXY_PORTS["hysteria2"],
    }


def test_template_has_no_direct_outbound_so_failures_cannot_fall_back():
    t = _template()
    assert "direct" not in {ob["type"] for ob in t["outbounds"]}
    assert t["route"]["final"] == "block"
    tls = [ob["tls"] for ob in t["outbounds"] if "tls" in ob]
    assert tls and all(x["enabled"] and not x.get("insecure") for x in tls)


def _secrets(obfs=True):
    h = {
        "server": "203.0.113.9",
        "server_port": 4443,
        "password": "p2",
        "server_name": "n.example",
        "alpn": ["h3"],
    }
    if obfs:
        h.update(obfs_type="salamander", obfs_password="o")
    return {
        "trojan": {
            "server": "203.0.113.9",
            "server_port": 443,
            "password": "p1",
            "server_name": "n.example",
        },
        "hysteria2": h,
    }


def test_render_fills_every_placeholder_with_typed_values():
    s = _secrets()
    cfg = W.render_proxy_config(s, W._sub_optional(_template(), s))
    assert "${" not in json.dumps(cfg)
    ports = {ob["tag"]: ob.get("server_port") for ob in cfg["outbounds"]}
    assert ports["trojan"] == 443 and ports["hysteria2"] == 4443


def test_render_drops_obfs_when_not_configured_and_rejects_missing_fields():
    s = _secrets(obfs=False)
    cfg = W.render_proxy_config(s, W._sub_optional(_template(), s))
    assert all("obfs" not in ob for ob in cfg["outbounds"])
    del s["trojan"]["password"]
    with pytest.raises(KeyError):
        W.render_proxy_config(s, W._sub_optional(_template(), s))


# --------------------------------------------------------------------------- 可信度
def test_trust_decision():
    me = "me@example.com"
    assert W.trust_decision("a", me, [], True)[0]
    assert W.trust_decision("a", me, [("a", me, me)], False)[0]
    assert not W.trust_decision("a", me, [], False)[0]
    assert not W.trust_decision("a", me, [("a", "other@x", me)], False)[0]
    assert not W.trust_decision("a", me, [("a", me, "bot@x")], False)[0]
    assert not W.trust_decision("a", me, [("a", me, me)] * 201, False)[0]


# --------------------------------------------------------------------------- 清理边界
def test_clean_refuses_anything_but_run_id_children(tmp_path):
    runs = tmp_path / "runs"
    runs.mkdir()
    for bad in ("..", "x", "", "C:", "..\\secrets", RUN + "/../x"):
        assert not A.safe_remove_child(runs, bad)


def test_clean_never_follows_links_out_of_the_workspace(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("precious")
    runs = tmp_path / "runs"
    victim = runs / RUN
    (victim / "nested").mkdir(parents=True)
    (victim / "nested" / "f.txt").write_text("x")
    try:
        os.symlink(outside, victim / "nested" / "escape", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("cannot create symlinks here")
    assert A.safe_remove_child(runs, RUN)
    assert not victim.exists()
    assert (outside / "keep.txt").read_text() == "precious"


def test_clean_refuses_when_runs_dir_itself_is_a_link(tmp_path):
    real = tmp_path / "real"
    (real / RUN).mkdir(parents=True)
    link = tmp_path / "runs"
    try:
        os.symlink(real, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("cannot create symlinks here")
    assert not A.safe_remove_child(link, RUN)
    assert (real / RUN).exists()


def test_clean_keeps_the_active_run(tmp_path, monkeypatch):
    lab = A.Lab(tmp_path)
    names = [f"20261024T12000{i}Z-abc12{i}" for i in range(3)]
    for n in names:
        (lab.runs / n).mkdir(parents=True)
    lab.state.mkdir()
    lab.lock_path.write_text(json.dumps({"pid": os.getpid(), "run_id": names[0]}))
    out = A.cmd_clean(lab, keep=0)
    assert out["removed"] == names[1:]
    assert (lab.runs / names[0]).exists()


# --------------------------------------------------------------------------- 并发
def test_single_job_lock_and_stale_lock_recovery(tmp_path, monkeypatch):
    lab = A.Lab(tmp_path)
    with A.job_lock(lab, RUN, "pytest"):
        with pytest.raises(A.LabBusy):
            with A.job_lock(lab, "other", "network"):
                pass
    assert not lab.lock_path.exists()
    lab.state.mkdir(exist_ok=True)
    lab.lock_path.write_text(json.dumps({"pid": 999999, "run_id": "dead"}))
    monkeypatch.setattr(A, "_pid_alive", lambda pid: False)
    with A.job_lock(lab, RUN, "pytest"):
        assert json.loads(lab.lock_path.read_text())["run_id"] == RUN


def test_empty_fresh_lock_file_is_a_live_lock_not_a_stale_one(tmp_path):
    # 另一进程刚建好文件、还没写完记录：读到空文件不能当成持有者已退出
    lab = A.Lab(tmp_path)
    lab.state.mkdir()
    lab.lock_path.write_text("")
    with pytest.raises(A.LabBusy):
        with A.job_lock(lab, RUN, "pytest"):
            pass
    assert lab.lock_path.exists() and lab.lock_path.read_text() == ""
    assert A.cmd_stop(lab)["result"] == "error" and lab.lock_path.exists()
    assert A.cmd_clean(lab, keep=0)["result"] == "error"


def test_empty_old_lock_file_is_recoverable(tmp_path):
    lab = A.Lab(tmp_path)
    lab.state.mkdir()
    lab.lock_path.write_text("{trunc")
    old = __import__("time").time() - 3600
    os.utime(lab.lock_path, (old, old))
    with A.job_lock(lab, RUN, "pytest"):
        assert json.loads(lab.lock_path.read_text())["run_id"] == RUN
    assert A.cmd_stop(lab) == {"result": "passed", "summary": "no active job"}


def test_lock_is_published_complete_never_empty(tmp_path, monkeypatch):
    # 发布瞬间锁文件就带完整记录（硬链接发布，而不是先建空文件再写）
    lab = A.Lab(tmp_path)
    seen = []
    real_link = os.link

    def spy(src, dst, *a, **k):
        real_link(src, dst, *a, **k)
        seen.append(json.loads(lab.lock_path.read_text(encoding="utf-8")))

    monkeypatch.setattr(A.os, "link", spy)
    with A.job_lock(lab, RUN, "pytest"):
        pass
    assert seen and seen[0]["run_id"] == RUN
    assert not list(lab.state.glob("*.tmp"))


def test_pytest_task_without_venv_is_environment_unavailable(tmp_path):
    body = A.run_pytest_task(A.Lab(tmp_path), A.TASKS["render-roundtrip"], tmp_path, [], None, {})
    assert body["result"] == "environment_unavailable"


# --------------------------------------------------------------------------- 服务器端边界 / 同源钉子
def test_force_command_block_locks_the_lab_key_to_the_agent():
    block = W.FORCE_BLOCK
    assert "ForceCommand C:\\TavottoLab\\tools\\winlab\\agent.cmd" in block
    for directive in (
        "AllowTcpForwarding no",
        "AllowAgentForwarding no",
        "PermitTTY no",
        "PermitTunnel no",
    ):
        assert directive in block
    assert " -I " in W.AGENT_CMD and "--ssh" in W.AGENT_CMD


def test_bootstrap_script_is_ascii_for_windows_powershell_51():
    data = (WINLAB / "bootstrap-admin.ps1").read_bytes()
    assert all(b < 128 for b in data)


def test_sing_box_hash_pinned_identically_on_both_sides():
    ps = (WINLAB / "bootstrap-admin.ps1").read_text(encoding="ascii")
    m = re.search(r"\$SingBoxSha256 = '([0-9A-F]{64})'", ps)
    assert m and m.group(1).lower() == W.SING_BOX_SHA256
    assert f"SingBox = '{W.SING_BOX_VERSION}'" in ps


def test_large_installers_never_use_the_proxy():
    ps = (WINLAB / "bootstrap-admin.ps1").read_text(encoding="ascii")
    assert "127.0.0.1:789" not in ps and "-Proxy" not in ps


def test_deployed_modules_cover_agent_verify_local_imports():
    # agent_verify 的同目录 import 都要随执行器部署，否则 Lab 上 agent 一启动就 ImportError
    src = (ROOT / "scripts" / "ci" / "agent_verify.py").read_text(encoding="utf-8")
    local = {
        m + ".py"
        for m in re.findall(r"^from (\w+) import", src, re.M)
        if (ROOT / "scripts" / "ci" / f"{m}.py").exists()
    }
    assert local | {"agent_verify.py"} <= set(W.DEPLOYED_CI_MODULES)


def test_deployed_files_alone_can_import_the_agent(tmp_path):
    # 结构保证：只把 admin_deploy_agent 实际部署的 .py 放进一个目录、隔离模式下 import agent 必须成功。
    # 上一条只认 `from X import`，漏掉 `import proctree` 这类写法（Lab 上 agent 启动即 ModuleNotFoundError）。
    import shutil
    import subprocess as sp

    for src in (
        WINLAB / "agent.py",
        *(ROOT / "scripts" / "ci" / n for n in W.DEPLOYED_CI_MODULES),
    ):
        shutil.copy(src, tmp_path / src.name)
    r = sp.run(
        [
            sys.executable,
            "-I",
            "-c",
            "import sys; sys.path[:0] = [sys.argv[1]]; import agent",
            str(tmp_path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert r.returncode == 0, r.stderr


def test_lab_ssh_never_multiplexes():
    # Win32-OpenSSH + ForceCommand：复用连接上的后续会话拿到的是第一条命令的 SSH_ORIGINAL_COMMAND
    base = " ".join(W.SSH_BASE)
    assert "ControlMaster=no" in base and "ControlPath=none" in base


def test_ssh_drop_waits_for_the_report_instead_of_judging(monkeypatch):
    import subprocess as sp

    calls = []

    def fake_remote(argv, *, stdin=None, capture=False):
        calls.append(argv)
        if argv[0] == "test":
            return sp.CompletedProcess(
                argv,
                255,
                b"",
                b"WINLAB_RUN_ID " + RUN.encode() + b"\nTimeout, server not responding.",
            )
        if len(calls) == 2:
            return sp.CompletedProcess(argv, 255, b"", b"")  # 还连不上
        return sp.CompletedProcess(
            argv, 1, json.dumps({"run_id": RUN, "result": "failed"}).encode(), b""
        )

    monkeypatch.setattr(W, "remote", fake_remote)
    monkeypatch.setattr(W.time, "sleep", lambda s: None)
    rc, rep = W.remote_json(["test", "pytest"])
    assert rep["result"] == "failed" and rc == 1
    assert calls[-1] == ["reports", "--id", RUN]


def test_ssh_drop_without_run_id_is_an_error_not_a_pass(monkeypatch):
    import subprocess as sp

    monkeypatch.setattr(
        W, "remote", lambda argv, **k: sp.CompletedProcess(argv, 255, b"", b"Connection reset")
    )
    rc, rep = W.remote_json(["status"])
    assert rc != 0 and rep["result"] == "error"


@pytest.mark.parametrize(
    "member", ["../evil.ttf", "a/../../evil.ttf", "/abs.ttf", "C:/x.ttf", "a\\b.ttf"]
)
def test_font_zip_cannot_escape_the_fonts_dir(tmp_path, member):
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("noto/ok.otf", b"x")
        zf.writestr(member, b"evil")
    lab = A.Lab(tmp_path / "lab")
    lab.cache.mkdir(parents=True)
    out = A.receive_fonts(lab, buf.getvalue())
    if member == "a\\b.ttf" and os.sep == "\\":
        # Windows 上 zipfile 读写都把 os.sep 规范成 "/"：这个成员就是合法的 a/b.ttf，必须落在字体目录里面
        assert out["result"] == "passed"
        assert (lab.fonts / "a" / "b.ttf").read_bytes() == b"evil"
    else:
        assert out["result"] == "error"
        assert not lab.fonts.exists()
    assert not (tmp_path / "evil.ttf").exists()


def test_font_zip_replaces_the_fonts_dir(tmp_path):
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("noto/a b.otf", b"x")
        zf.writestr("LICENSE.txt", b"ofl")
    lab = A.Lab(tmp_path)
    (lab.fonts / "stale").mkdir(parents=True)
    out = A.receive_fonts(lab, buf.getvalue())
    assert out == {"result": "passed", "summary": "fonts received", "files": 2}
    assert not (lab.fonts / "stale").exists()


def test_git_trusts_only_the_lab_repo_via_protected_env_config(tmp_path):
    env = A.base_env(A.Lab(tmp_path))
    assert env["GIT_CONFIG_COUNT"] == "1" and env["GIT_CONFIG_KEY_0"] == "safe.directory"
    assert env["GIT_CONFIG_VALUE_0"] == (tmp_path / "repo").as_posix()


def test_failure_summary_strips_the_lab_root(tmp_path):
    junit = tmp_path / "j.xml"
    root = tmp_path / "TavottoLab"
    junit.write_text(
        '<testsuite tests="2" failures="1" errors="1">'
        f'<testcase classname="tests.test_a" name="t1"><failure message="boom at {root}/repo/x.py"/></testcase>'
        '<testcase classname="tests.test_a" name="t2"><error message="ImportError"/></testcase>'
        '<testcase classname="tests.test_a" name="ok"/></testsuite>',
        encoding="utf-8",
    )
    out = A.junit_failures(junit, root)
    assert [f["test"] for f in out] == ["tests.test_a::t1", "tests.test_a::t2"]
    assert str(root) not in out[0]["message"] and "<lab>" in out[0]["message"]


def test_lab_env_matches_ci_on_bytecode_and_encoding(tmp_path):
    # CI 两项都不设：Lab 的价值是用户默认态（写 .pyc、ANSI 代码页），不是 agent_verify 的隔离态
    env = A.base_env(A.Lab(tmp_path))
    assert "PYTHONDONTWRITEBYTECODE" not in env and "PYTHONUTF8" not in env


def test_releasing_never_deletes_another_jobs_lock(tmp_path):
    # 10-24 实测：误判持有者已退出 → 第二个任务接手 → 第一个结束时把第二个的锁也删了
    lab = A.Lab(tmp_path)
    with A.job_lock(lab, RUN, "pytest"):
        lab.lock_path.write_text(json.dumps({"pid": os.getpid(), "run_id": "someone-else"}))
    assert json.loads(lab.lock_path.read_text())["run_id"] == "someone-else"


def test_stop_keeps_the_lock_while_the_holder_is_alive(tmp_path, monkeypatch):
    lab = A.Lab(tmp_path)
    lab.state.mkdir()
    lab.lock_path.write_text(json.dumps({"pid": 4242, "run_id": RUN}))
    monkeypatch.setattr(A, "_terminate", lambda pid: None)
    monkeypatch.setattr(A, "_pid_alive", lambda pid: True)
    monkeypatch.setattr(A.time, "sleep", lambda s: None)
    ticks = iter(range(0, 100, 5))
    monkeypatch.setattr(A.time, "monotonic", lambda: next(ticks))
    out = A.cmd_stop(lab)
    assert out["result"] == "error" and lab.lock_path.exists()


def test_stop_releases_the_lock_once_the_holder_is_gone(tmp_path, monkeypatch):
    lab = A.Lab(tmp_path)
    lab.state.mkdir()
    lab.lock_path.write_text(json.dumps({"pid": 4242, "run_id": RUN}))
    killed = []
    monkeypatch.setattr(A, "_terminate", killed.append)
    monkeypatch.setattr(A, "_pid_alive", lambda pid: False)
    out = A.cmd_stop(lab)
    assert (
        out == {"result": "passed", "stopped": RUN}
        and killed == [4242]
        and not lab.lock_path.exists()
    )


def test_pytest_tasks_run_with_the_ci_hang_watchdog(tmp_path, monkeypatch):
    lab = A.Lab(tmp_path)
    py = lab.venv_python()
    py.parent.mkdir(parents=True)
    py.write_text("")
    (lab.repo / "tests").mkdir(parents=True)
    (lab.repo / "tests" / "test_a.py").write_text("")
    seen = {}
    monkeypatch.setattr(
        A,
        "_run_logged",
        lambda argv, cwd, env, prefix, timeout, **k: (
            seen.update(argv=argv, env=env) or {"exit_code": 0}
        ),
    )
    A.run_pytest_task(lab, A.TASKS["pytest"], tmp_path, ["tests/test_a.py"], None, {})
    assert seen["env"]["TAVOTTO_TEST_HANG_SECONDS"] == "900"
    assert "-vv" in seen["argv"] and "-rs" in seen["argv"]


# --------------------------------------------------------------------------- hosts-live（L4/L5）
def _stream(*events):
    return "\n".join(json.dumps(e) for e in events)


def _use(i, name):
    return {
        "type": "assistant",
        "message": {
            "content": [{"type": "tool_use", "id": i, "name": f"mcp__tavotto__{name}", "input": {}}]
        },
    }


def _res(i, text, err=False):
    return {
        "type": "user",
        "message": {
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": i,
                    "content": [{"type": "text", "text": text}],
                    "is_error": err,
                }
            ]
        },
    }


def test_live_task_is_direct_only_and_needs_a_secret():
    t = A.TASKS["hosts-live"]
    assert t.networks == ("direct",) and t.needs_model_conf
    assert any("Anthropic / OpenAI" in u for u in t.unverified)


def test_live_env_points_at_the_domestic_endpoint_and_silences_anthropic_traffic():
    env = A._host_model_env({"base_url": "https://api.deepseek.com/anthropic", "api_key": "k" * 20})
    assert env["ANTHROPIC_BASE_URL"] == "https://api.deepseek.com/anthropic"
    assert env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] == "1"
    assert not any("PROXY" in k for k in env)


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"not json",
        b'{"api_key": "short", "base_url": "https://x"}',
        b'{"api_key": "' + b"a" * 20 + b'", "base_url": "http://x"}',
        b'{"api_key": "has space in it here", "base_url": "https://x"}',
    ],
)
def test_bad_secrets_are_refused(raw):
    import io

    assert isinstance(A.read_model_conf(io.StringIO(raw.decode())), str)


H1 = "a" * 64
H2 = "b" * 64


def _replay2(sid, patch_hash, ok="true"):
    body = f'{{"ok": {ok}, "session_id": "{sid}"'
    if patch_hash:
        body += f', "patch_hash": "sha256:{patch_hash}"'
    return A.parse_stream(_stream(_use("6", "tavotto_verify_replay"), _res("6", body + "}")))


def _s1_with_hash(h):
    return A.parse_stream(
        _stream(
            _use("2", "tavotto_open_figure"),
            _res("2", '{"session_id": "s-0123456789ab"}'),
            _use("3", "tavotto_apply_overrides"),
            _res("3", '{"ok": true, "patch_hash": "sha256:' + h + '"}'),
            _use("5", "tavotto_verify_replay"),
            _res("5", '{"ok": true}'),
        )
    )


@pytest.mark.parametrize(
    "s2",
    [
        _replay2("s-0123456789ab", H2),  # ok:true，但恢复出来的修改不是第一轮那一组
        _replay2("s-ffffffffffff", H1),  # 恢复的是另一个会话
        _replay2("s-0123456789ab", None),  # 结果里没有 patch_hash：解析不到就是失败
    ],
    ids=["other-patch-hash", "other-session", "no-patch-hash"],
)
def test_fresh_restore_must_match_session_and_edits_not_just_ok(tmp_path, s2):
    pdf = tmp_path / "o.pdf"
    pdf.write_bytes(b"%PDF-1.7 x")
    out = A.judge_live(_s1_with_hash(H1), s2, pdf, True, "s-0123456789ab")
    assert out["L5"] == "failed"
    assert out["checks"]["fresh_process_restored_same_edits"] is False
    assert out["checks"]["edits_in_session_journal"] is True


def test_fresh_restore_uses_the_last_successful_apply(tmp_path):
    pdf = tmp_path / "o.pdf"
    pdf.write_bytes(b"%PDF-1.7 x")
    s1 = A.parse_stream(
        _stream(
            _use("2", "tavotto_open_figure"),
            _res("2", '{"session_id": "s-0123456789ab"}'),
            _use("3", "tavotto_apply_overrides"),
            _res("3", '{"ok": true, "patch_hash": "sha256:' + H2 + '"}'),
            _use("4", "tavotto_apply_overrides"),
            _res("4", '{"ok": true, "patch_hash": "sha256:' + H1 + '"}'),
            _use("5", "tavotto_verify_replay"),
            _res("5", '{"ok": true}'),
        )
    )
    sid = "s-0123456789ab"
    assert A.judge_live(s1, _replay2(sid, H1), pdf, True, sid)["L5"] == "passed"
    assert A.judge_live(s1, _replay2(sid, H2), pdf, True, sid)["L5"] == "failed"


def test_judge_live_requires_real_calls_pdf_journal_and_fresh_restore(tmp_path):
    pdf = tmp_path / "out.pdf"
    pdf.write_bytes(b"%PDF-1.7 x")
    s1 = A.parse_stream(
        _stream(
            _use("1", "tavotto_health"),
            _res("1", "{}"),
            _use("2", "tavotto_open_figure"),
            _res("2", '{"session_id": "s-0123456789ab"}'),
            _use("3", "tavotto_apply_overrides"),
            _res("3", '{"ok": true, "patch_hash": "sha256:' + H1 + '"}'),
            _use("4", "tavotto_export"),
            _res("4", "{}"),
            _use("5", "tavotto_verify_replay"),
            _res("5", '{"ok": true, "divergence": []}'),
        )
    )
    s2 = _replay2("s-0123456789ab", H1)
    sid = "s-0123456789ab"
    assert A.opened_session_id(s1) == sid
    out = A.judge_live(s1, s2, pdf, True, sid)
    assert out["L4"] == "passed" and out["L5"] == "passed" and all(out["checks"].values())
    # 每一样缺了都让 L5 失败：日志里没修改、重开后重放不一致、PDF 不是 PDF、工具报错
    assert A.judge_live(s1, s2, pdf, False, sid)["L5"] == "failed"
    s2_bad = A.parse_stream(_stream(_use("6", "tavotto_verify_replay"), _res("6", '{"ok": false}')))
    assert A.judge_live(s1, s2_bad, pdf, True, sid)["L5"] == "failed"
    pdf.write_bytes(b"<html>")
    assert A.judge_live(s1, s2, pdf, True, sid)["L5"] == "failed"
    s1_err = A.parse_stream(_stream(_use("1", "tavotto_health"), _res("1", "boom", err=True)))
    assert A.judge_live(s1_err, s2, None, True, sid)["L4"] == "failed"


def test_journal_check_reads_the_real_record(tmp_path):
    d = tmp_path / "data" / "mcp-sessions"
    d.mkdir(parents=True)
    sid = "s-0123456789ab"
    (d / f"{sid}.json").write_text(
        json.dumps({"patches": [{"gid": "axes_0.lines_0", "prop": "linewidth", "value": 3}]})
    )
    assert A.journal_has_edits(tmp_path / "data", sid)
    (d / f"{sid}.json").write_text(json.dumps({"patches": []}))
    assert not A.journal_has_edits(tmp_path / "data", sid)
    assert not A.journal_has_edits(tmp_path / "data", None)


def test_a_tool_use_without_any_result_is_not_a_success():
    s = A.parse_stream(_stream(_use("1", "tavotto_health")))
    assert A._ok_calls(s, "tavotto_health") == []


def test_secret_is_scrubbed_from_evidence(tmp_path):
    (tmp_path / "log.txt").write_bytes(b"token=sk-abcdefghijklmnop end")
    A._scrub(tmp_path, "sk-abcdefghijklmnop")
    assert (tmp_path / "log.txt").read_bytes() == b"token=<redacted> end"


def test_live_test_without_local_secret_file_stops_before_ssh(tmp_path, monkeypatch):
    monkeypatch.setattr(W, "MODEL_CONF_PATH", tmp_path / "missing.json")
    monkeypatch.setattr(
        W, "remote_json", lambda *a, **k: pytest.fail("must not reach the Lab without a secret")
    )
    assert W.main(["test", "hosts-live"]) == 3


def test_stream_events_with_string_messages_do_not_crash_the_parser():
    text = _stream(
        {"type": "system", "message": "init"}, {"type": "result", "result": "DONE"}, "not-a-dict"
    )
    assert A.parse_stream(text) == {"calls": [], "final": "DONE"}


def test_an_agent_crash_still_produces_an_error_report(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("kaput")

    monkeypatch.setattr(A, "_run_body", boom)
    rep = A.run_task(A.Lab(tmp_path), A.TASKS["network"], [], None, "direct")
    assert rep["result"] == "error" and "kaput" in rep["summary"]
    assert (tmp_path / "reports" / f"{rep['run_id']}.json").exists()
    assert not (tmp_path / "state" / "job.lock").exists()


def _fake_body_env(monkeypatch):
    monkeypatch.setattr(A, "windows_facts", lambda: {})


def test_report_commit_is_the_one_under_test_even_if_head_moves_mid_run(tmp_path, monkeypatch):
    _fake_body_env(monkeypatch)
    head = ["aaaa111"]
    monkeypatch.setattr(A, "repo_head", lambda lab: head[0])

    def body(*a, **k):
        head[0] = "bbbb222"  # 别人在跑的当口切了提交
        return {"result": "passed", "summary": "x"}

    monkeypatch.setattr(A, "_run_body", body)
    rep = A.run_task(A.Lab(tmp_path), A.TASKS["network"], [], None, "direct")
    assert rep["commit"] == "aaaa111"
    on_disk = json.loads((tmp_path / "reports" / f"{rep['run_id']}.json").read_text("utf-8"))
    assert on_disk["commit"] == "aaaa111"


def test_report_is_written_while_the_run_still_holds_the_lock(tmp_path, monkeypatch):
    _fake_body_env(monkeypatch)
    monkeypatch.setattr(A, "repo_head", lambda lab: None)
    monkeypatch.setattr(A, "_run_body", lambda *a, **k: {"result": "passed", "summary": "x"})
    lab = A.Lab(tmp_path)
    held = []
    real = A._write_report

    def spy(lab_, run_dir, run_id, report):
        held.append((A.read_lock(lab_) or {}).get("run_id") == run_id)
        # 锁内 clean --keep 0 删不掉本 run
        assert A.cmd_clean(lab_, keep=0)["removed"] == []
        real(lab_, run_dir, run_id, report)

    monkeypatch.setattr(A, "_write_report", spy)
    rep = A.run_task(lab, A.TASKS["network"], [], None, "direct")
    assert held == [True]
    assert (lab.reports / f"{rep['run_id']}.json").exists()
    assert not lab.lock_path.exists()


def test_session_id_falls_back_to_other_results_and_the_final_line():
    s = A.parse_stream(
        _stream(
            _use("2", "tavotto_open_figure"),
            _res("2", "Error: result exceeds maximum allowed tokens. Output has been saved"),
            _use("3", "tavotto_apply_overrides"),
            _res("3", '{"ok":true,"session_id":"s-aaaaaaaaaaaa"}'),
        )
    )
    assert A.opened_session_id(s) == "s-aaaaaaaaaaaa"
    s = A.parse_stream(_stream({"type": "result", "result": "all good\nSESSION s-bbbbbbbbbbbb"}))
    assert A.opened_session_id(s) == "s-bbbbbbbbbbbb"


def test_reclaiming_never_takes_away_a_lock_published_after_the_stale_judgement(tmp_path):
    # 两个回收者都判了同一把陈旧锁：先到者回收并发布新锁后，后到者手里的「陈旧」判断已过期，不能动新锁
    lab = A.Lab(tmp_path)
    lab.state.mkdir()
    stale = {"pid": 999999, "run_id": "dead"}
    fresh = {"pid": os.getpid(), "run_id": "winner"}
    lab.lock_path.write_text(json.dumps(fresh))
    assert A._reclaim_stale(lab, stale) is False
    assert json.loads(lab.lock_path.read_text()) == fresh
    assert not list(lab.state.glob("*.stale"))


def test_reclaiming_the_judged_stale_lock_succeeds(tmp_path):
    lab = A.Lab(tmp_path)
    lab.state.mkdir()
    stale = {"pid": 999999, "run_id": "dead"}
    lab.lock_path.write_text(json.dumps(stale))
    assert A._reclaim_stale(lab, stale) is True
    assert not lab.lock_path.exists() and not list(lab.state.glob("*.stale"))


# --------------------------------------------------------------------------- installer
@pytest.mark.parametrize(
    "name", ["..\\x.exe", "a/b.exe", "x.msi", "-x.exe", "x.exe;calc", "C:x.exe", ""]
)
def test_package_names_are_a_closed_shape(name):
    err = A.validate_test_args(A.TASKS["installer"], [], None, "direct", name or None)
    assert err


def test_installer_requires_a_package_and_other_tasks_refuse_one():
    assert "requires --package" in A.validate_test_args(A.TASKS["installer"], [], None, "direct")
    assert A.validate_test_args(A.TASKS["installer"], [], None, "direct", "a.exe", "b.exe") is None
    assert "does not accept --package" in A.validate_test_args(
        A.TASKS["render-roundtrip"], [], None, "direct", "a.exe"
    )


def test_staged_package_must_match_its_pinned_hash(tmp_path):
    lab = A.Lab(tmp_path)
    d = lab.cache / "packages"
    d.mkdir(parents=True)
    (d / "a.exe").write_bytes(b"MZ payload")
    assert A.package_path(lab, "a.exe")[1] == "package a.exe not staged"
    (d / "a.exe.sha256").write_text("0" * 64)
    assert "mismatch" in A.package_path(lab, "a.exe")[1]
    import hashlib

    (d / "a.exe.sha256").write_text(hashlib.sha256(b"MZ payload").hexdigest())
    assert A.package_path(lab, "a.exe") == (d / "a.exe", None)


def test_pro_smoke_takes_only_a_pro_zip_name():
    t = A.TASKS["pro-smoke"]
    good = "tavotto-pro-0.2.0-t5-windows-x64.zip"
    assert A.validate_test_args(t, [], None, "direct", good) is None
    assert "requires --package" in A.validate_test_args(t, [], None, "direct")
    assert "does not accept --from" in A.validate_test_args(t, [], None, "direct", good, good)
    for bad in (
        "a.exe",
        "tavotto-pro-0.2.0-macos-arm64.zip",
        "tavotto-pro-..-windows-x64.zip",
        "x/tavotto-pro-1-windows-x64.zip",
        "tavotto-pro-1-windows-x64.zip;calc",
    ):
        assert A.validate_test_args(t, [], None, "direct", bad), bad
    # 安装包任务仍然只认 .exe
    assert A.validate_test_args(A.TASKS["installer"], [], None, "direct", good)


def test_pro_smoke_needs_the_staged_companions(tmp_path):
    import hashlib

    lab = A.Lab(tmp_path)
    d = lab.cache / "packages"
    d.mkdir(parents=True)
    name = "tavotto-pro-0.2.0-t5-windows-x64.zip"
    (d / name).write_bytes(b"PK zip")
    (d / f"{name}.sha256").write_text(hashlib.sha256(b"PK zip").hexdigest())
    got = A.run_pro_smoke_task(lab, tmp_path / "run", {}, name)
    assert got["result"] == "environment_unavailable"
    assert f"{name}.release.json" in got["summary"]
    assert all(n in got["summary"] for n in A.PRO_SMOKE_COMPANIONS)


def test_pro_smoke_driver_keeps_secrets_out_of_its_result(tmp_path):
    """真跑一遍驱动（子进程，假包 / 假授权），带标记的令牌与设备种子不得出现在结果文件与 stdout 里。"""
    import base64
    import subprocess
    import sys

    staged = tmp_path / "packages"
    staged.mkdir()
    name = "tavotto-pro-0.0.1-windows-x64.zip"
    (staged / name).write_bytes(b"PK not a real zip")
    payload = base64.b64encode(
        json.dumps({"pro_version": "0.0.1", "platform": "windows-x64"}).encode()
    )
    (staged / f"{name}.release.json").write_text(
        json.dumps({"payload": payload.decode(), "sig": "AAAA", "kid": "pro-test"})
    )
    token_marker = "TOKENMARKERzq9" * 4
    seed = b"SEEDMARK" * 4
    (staged / "pro-test-license.json").write_text(
        json.dumps(
            {
                "token_file": {
                    "v": 1,
                    "token": {"payload": token_marker, "sig": token_marker, "kid": "test-2026-11"},
                    "state": "ok",
                },
                "device_seed": base64.b64encode(seed).decode(),
            }
        )
    )
    (staged / "pro-test-release.pub").write_text(base64.b64encode(b"\0" * 32).decode())
    out = tmp_path / "out.json"
    proc = subprocess.run(
        [
            sys.executable,
            str(WINLAB / "pro_smoke.py"),
            "--package",
            str(staged / name),
            "--work",
            str(tmp_path / "work"),
            "--out",
            str(out),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    text = out.read_text(encoding="utf-8") + proc.stdout
    assert json.loads(out.read_text(encoding="utf-8"))["result"] != "passed"
    for marker in (token_marker[:20], base64.b64encode(seed).decode()[:20], "SEEDMARK"):
        assert marker not in text


def test_installer_check_is_ascii_and_mirrors_the_nightly_checks():
    ps = (WINLAB / "installer-check.ps1").read_bytes()
    assert all(b < 128 for b in ps)
    text = ps.decode()
    # Lab 按「父进程 + 可执行文件路径」认 sidecar：非管理员 SSH 会话读不到命令行（PS 7 的
    # CommandLine 也走 WMI）；nightly 按命令行里的 desktop-sidecar 认，同一件事两种取法
    for needle in (
        "runtime\\python.exe",
        "tavotto-workerd.exe",
        "GNU AFFERO",
        "$_.Path -ieq $exePath",
        "--expect-source bundled",
    ):
        assert needle in text, needle
    nightly = (ROOT / ".github" / "workflows" / "nightly.yml").read_text(encoding="utf-8")
    for needle in (
        "runtime\\python.exe",
        "tavotto-workerd.exe",
        "GNU AFFERO",
        "desktop-sidecar",
        "--expect-source bundled",
    ):
        assert needle in nightly, (
            f"nightly no longer checks {needle}: update installer-check.ps1 to match"
        )


def test_installer_check_covers_editors_across_upgrade_and_uninstall():
    """卸载器写的那个记号是「旧卸载器真的跑过」的证据：名字漂了，手动升级那一步就什么也证明不了。"""
    from tavotto.engine import reinstall_marker

    ps = (WINLAB / "installer-check.ps1").read_text(encoding="ascii")
    assert f"Tavotto\\{reinstall_marker.MARKER_NAME}'" in ps
    assert f"Tavotto Beta\\{reinstall_marker.MARKER_NAME}'" in ps
    for step in ("hosts-connected", "hosts-kept:manual-upgrade", "hosts-removed:uninstall"):
        assert step in ps


def test_installer_check_upgrade_proves_one_install_and_the_state_key_survives():
    """升级（--from）后：卸载项恰好一条；安装器状态键 HKCU\\Software\\Tavotto\\Tavotto 指向新安装目录。
    1.0 起 bundle.publisher 从未设置（= identifier 第二段 tavotto）改为 Tavotto，状态键只差大小写（#2812）。"""
    text = (WINLAB / "installer-check.ps1").read_text(encoding="utf-8")
    upgrade = text[text.index("if ($From) {\n    Emit 'version-changed'") :]
    for needle in (
        "'uninstall-entry-single' (($entries.Count -eq 1) -and $sameLoc)",
        "$stateKey = $channel.stateKey",
        "'state-key-kept'",
    ):
        assert needle in upgrade, needle
    assert "stateKey = 'HKCU:\\Software\\Tavotto\\Tavotto';" in text
    conf = json.loads((ROOT / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))
    publisher = conf["bundle"].get("publisher", conf["identifier"].split(".")[1])
    assert (
        f"HKCU:\\Software\\{publisher}\\{conf['productName']}".lower()
        == "hkcu:\\software\\tavotto\\tavotto"
    )


def test_deploy_ships_the_installer_check():
    import inspect

    assert "installer-check.ps1" in inspect.getsource(W.admin_deploy_agent)


def test_pytest_env_leaves_data_isolation_to_conftest_like_ci(tmp_path, monkeypatch):
    # CI 跑 pytest 不在外层设 TAVOTTO_DATA_DIR / MPLCONFIGDIR（tests/conftest.py 自己隔离）；Lab 同口径
    lab = A.Lab(tmp_path)
    py = lab.venv_python()
    py.parent.mkdir(parents=True)
    py.write_text("")
    (lab.repo / "tests").mkdir(parents=True)
    (lab.repo / "tests" / "test_a.py").write_text("")
    seen = {}
    monkeypatch.setattr(
        A,
        "_run_logged",
        lambda argv, cwd, env, prefix, timeout, **k: seen.update(env=env) or {"exit_code": 0},
    )
    A.run_pytest_task(lab, A.TASKS["pytest"], tmp_path, ["tests/test_a.py"], None, {})
    assert "TAVOTTO_DATA_DIR" not in seen["env"] and "MPLCONFIGDIR" not in seen["env"]


# --------------------------------------------------------------------------- 交互会话执行器
import gui_host as G  # noqa: E402


def test_gui_bridge_without_an_interactive_session_is_environment_unavailable(
    tmp_path, monkeypatch
):
    lab = A.Lab(tmp_path)
    lab.state.mkdir()
    monkeypatch.setattr(A, "ensure_gui_task", lambda lab: {"exit_code": 0})
    monkeypatch.setattr(A.subprocess, "run", lambda *a, **k: None)
    monkeypatch.setattr(A, "GUI_START_WAIT_S", 0)
    out = A.run_in_gui(lab, RUN, ["x"], tmp_path, {}, tmp_path / "p", 10)
    assert out["gui"] == "no_interactive_session"
    assert not (lab.state / "gui" / "request.json").exists()  # 没人接的请求不留着等下一次误跑


def _write_request(lab, run_id, argv, written=None, timeout=30):
    gui = lab.state / "gui"
    gui.mkdir(parents=True, exist_ok=True)
    (gui / "request.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "argv": argv,
                "cwd": str(lab.root),
                "env": dict(os.environ),
                "timeout": timeout,
                "out_prefix": str(lab.root / "out" / "p"),
                "written": A.time.time() if written is None else written,
            }
        )
    )


@pytest.mark.parametrize("run_id,age", [("../evil", 0), (RUN, 10_000)])
def test_gui_host_ignores_stale_or_malformed_requests(tmp_path, run_id, age):
    lab = A.Lab(tmp_path)
    _write_request(
        lab, run_id, [sys.executable, "-c", "open('ran','w')"], written=A.time.time() - age
    )
    assert G.serve(lab) == 0
    assert not (tmp_path / "ran").exists() and not list((lab.state / "gui").glob("*.result.json"))


def test_gui_host_runs_the_request_and_writes_the_result(tmp_path):
    lab = A.Lab(tmp_path)
    _write_request(lab, RUN, [sys.executable, "-c", "print('hello from the desktop')"])
    assert G.serve(lab) == 0
    res = json.loads((lab.state / "gui" / f"{RUN}.result.json").read_text())
    assert res["exit_code"] == 0 and res["timed_out"] is False
    assert "hello from the desktop" in (lab.root / "out" / "p.stdout.log").read_text()
    assert not (lab.state / "gui" / "request.json").exists()


def test_gui_host_honours_the_stop_flag(tmp_path):
    lab = A.Lab(tmp_path)
    _write_request(lab, RUN, [sys.executable, "-c", "import time; time.sleep(60)"])
    (lab.state / "gui" / f"{RUN}.stop").write_text("stop")
    G.serve(lab)
    res = json.loads((lab.state / "gui" / f"{RUN}.result.json").read_text())
    assert res["timed_out"] is True and res["exit_code"] is None


def test_desktop_result_from_session_zero_is_not_a_window_test(tmp_path, monkeypatch):
    lab = A.Lab(tmp_path)
    py = lab.venv_python()
    py.parent.mkdir(parents=True)
    py.write_text("")
    monkeypatch.setattr(A, "package_path", lambda lab, name: (tmp_path / "s.exe", None))
    monkeypatch.setattr(
        A, "ensure_msedgedriver", lambda lab, env: (tmp_path / "d.exe", "155.0.0.1")
    )
    monkeypatch.setattr(A, "uninstall_all", lambda: True)
    monkeypatch.setattr(
        A, "install_package", lambda s: {"ok": True, "shell": str(tmp_path / "Tavotto.exe")}
    )
    monkeypatch.setattr(A, "webview2_policy_ok", lambda shell: True)
    monkeypatch.setattr(
        A, "run_in_gui", lambda *a, **k: {"gui": "ran", "exit_code": 0, "session_id": 0}
    )
    out = A.run_desktop_window_task(lab, RUN, tmp_path, {}, "x.exe")
    assert out["result"] == "error" and "session 0" in out["summary"]


def test_stop_also_signals_the_desktop_half(tmp_path, monkeypatch):
    lab = A.Lab(tmp_path)
    lab.state.mkdir()
    lab.lock_path.write_text(json.dumps({"pid": 4242, "run_id": RUN}))
    monkeypatch.setattr(A, "_terminate", lambda pid: None)
    monkeypatch.setattr(A, "_pid_alive", lambda pid: False)
    A.cmd_stop(lab)
    assert (lab.state / "gui" / f"{RUN}.stop").exists()


def test_gui_setup_keeps_the_password_out_of_the_registry():
    ps = W.GUI_SETUP_PS
    assert "LsaStorePrivateData" in ps and "Remove-ItemProperty $wl DefaultPassword" in ps
    assert "Set-ItemProperty $wl DefaultPassword" not in ps
    assert "'__PW__'" in ps  # 只在发送时替换，仓库里没有真值


# --------------------------------------------------------------------------- 环境矩阵 / 脚本语料
def test_corpus_modes_are_a_closed_set():
    assert A.validate_test_args(A.TASKS["corpus"], [], None, "direct", mode="smoke") is None
    assert A.validate_test_args(A.TASKS["corpus"], [], None, "direct", mode="all") is None
    assert "does not accept --mode" in A.validate_test_args(
        A.TASKS["corpus"], [], None, "direct", mode="--pdb"
    )
    assert "does not accept --mode" in A.validate_test_args(
        A.TASKS["pytest"], ["tests/test_a.py"], None, "direct", mode="smoke"
    )


def test_matrix_and_corpus_never_route_through_the_proxy():
    for tid in ("env-matrix", "corpus", "desktop-window", "installer"):
        assert A.TASKS[tid].networks == ("direct",), tid


def test_env_matrix_aggregates_unavailable_envs_honestly(tmp_path, monkeypatch):
    lab = A.Lab(tmp_path)
    py = lab.venv_python()
    py.parent.mkdir(parents=True)
    py.write_text("")
    (lab.repo / "examples" / "figures").mkdir(parents=True)
    shell = tmp_path / "inst" / "Tavotto beta.exe"
    side = tmp_path / "inst" / "sidecar" / "Tavotto" / "Tavotto.exe"
    (side.parent / "_internal").mkdir(parents=True)
    shell.write_text("")
    side.write_text("")
    monkeypatch.setattr(A, "package_path", lambda lab, name: (tmp_path / "s.exe", None))
    monkeypatch.setattr(
        A,
        "prepare_envs",
        lambda lab, env, log: (
            {"cpython-3.13": tmp_path / "py.exe"},
            {"conda": "miniforge download failed"},
        ),
    )
    monkeypatch.setattr(A, "uninstall_all", lambda: True)
    monkeypatch.setattr(
        A, "install_package", lambda s: {"ok": True, "shell": str(shell), "version": "x"}
    )
    monkeypatch.setattr(
        A, "_run_logged", lambda argv, cwd, env, prefix, timeout, **k: {"exit_code": 0, "env": env}
    )
    out = A.run_env_matrix_task(lab, tmp_path / "run", {}, "x.exe")
    legs = {leg["leg"]: leg["result"] for leg in out["legs"]}
    assert legs == {
        "bundled": "passed",
        "cpython-3.13": "passed",
        "conda": "environment_unavailable",
    }
    assert out["result"] == "environment_unavailable"  # 一条腿没环境，整体就不能读成通过


def test_sidecar_is_found_by_layout_not_by_the_shell_name(tmp_path):
    shell = tmp_path / "Tavotto.exe"
    shell.write_text("")
    assert A._find_sidecar(shell) is None
    side = tmp_path / "sidecar" / "Tavotto" / "Tavotto.exe"
    (side.parent / "_internal").mkdir(parents=True)
    side.write_text("")
    assert A._find_sidecar(shell) == side


# --------------------------------------------------------------------------- MCP 记录器 + 多宿主


def test_recorder_passes_bytes_through_and_records_only_bounded_facts(tmp_path):
    import subprocess as sp

    server = tmp_path / "server.py"
    server.write_text(
        "import sys, json\n"
        "for line in sys.stdin:\n"
        "    m = json.loads(line)\n"
        "    if m.get('method') == 'tools/list':\n"
        "        r = {'tools': [{'name': 'tavotto_open_figure'}, {'name': 'tavotto_health'}]}\n"
        "    else:\n"
        "        r = {'content': [{'type': 'text', 'text': json.dumps({'ok': True, 'session_id': 's-0123456789ab', 'patch_hash': 'sha256:ab', 'svg': '<svg>SECRET-PATH</svg>'})}], 'isError': False}\n"
        "    sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': m['id'], 'result': r}) + '\\n'); sys.stdout.flush()\n",
        encoding="utf-8",
    )
    log = tmp_path / "rec.jsonl"
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "tavotto_verify_replay", "arguments": {"path": "C:/x"}},
        },
    ]
    stdin = "".join(json.dumps(r) + "\n" for r in reqs)
    out = sp.run(
        [
            sys.executable,
            str(WINLAB / "mcp_recorder.py"),
            str(log),
            "--",
            sys.executable,
            str(server),
        ],
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    replies = [json.loads(x) for x in out.stdout.splitlines()]
    assert [r["id"] for r in replies] == [1, 2]  # 宿主拿到的就是 server 原样的回复
    facts = A.parse_recorded(log)
    assert facts["listed_tools"] == ["tavotto_health", "tavotto_open_figure"]
    assert (
        facts["calls"][0]["name"] == "mcp__tavotto__tavotto_verify_replay"
        and not facts["calls"][0]["is_error"]
    )
    text = log.read_text(encoding="utf-8")
    assert "SECRET-PATH" not in text and "C:/x" not in text  # 参数与结果正文不进记录


def test_recorder_registers_request_before_forwarding_it(tmp_path):
    import io

    import mcp_recorder as R

    rec = R.Recorder(str(tmp_path / "rec.jsonl"))
    seen = []

    class Dst(io.BytesIO):
        def write(self, b):
            seen.append(1 in rec._pending)  # 转发那一刻 id 必须已登记，否则快回复会被丢
            return super().write(b)

        def close(self):
            pass

    line = (json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}) + "\n").encode()
    R._pump(io.BytesIO(line), Dst(), rec.from_host)
    assert seen == [True]


def test_recorded_split_separates_the_fresh_process(tmp_path):
    log = tmp_path / "r.jsonl"
    rows = [
        {
            "dir": "server",
            "method": "tools/call",
            "tool": "tavotto_open_figure",
            "error": False,
            "facts": {"session_id": "s-aaaaaaaaaaaa"},
        },
        {
            "dir": "server",
            "method": "tools/call",
            "tool": "tavotto_verify_replay",
            "error": False,
            "facts": {"ok": True},
        },
    ]
    log.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    assert len(A.parse_recorded(log)["calls"]) == 2
    assert [c["name"] for c in A.parse_recorded(log, 1)["calls"]] == [
        "mcp__tavotto__tavotto_verify_replay"
    ]


def test_live_hosts_are_a_closed_set_matching_the_modes():
    assert set(A.LIVE_HOSTS) == set(A.LIVE_HOST_IDS) == set(A.TASKS["hosts-live"].modes)
    assert A.validate_test_args(A.TASKS["hosts-live"], [], None, "direct", mode="codex-cli") is None
    assert A.validate_test_args(A.TASKS["hosts-live"], [], None, "direct", mode="anything")


def test_codex_config_uses_env_key_not_the_key_itself(tmp_path):
    conf = {"api_key": "sk-" + "x" * 30, "base_url": "https://api.deepseek.com/anthropic"}
    extra = A._codex_configure(
        A.Lab(tmp_path),
        tmp_path,
        tmp_path,
        tmp_path / "codex.cmd",
        ["py", "rec.py"],
        {"TAVOTTO_MCP_ROOTS": "C:/p"},
        conf,
        {},
    )
    toml = (tmp_path / "work" / "codex-home" / "config.toml").read_text(encoding="utf-8")
    assert conf["api_key"] not in toml and 'env_key = "WINLAB_MODEL_KEY"' in toml
    assert extra["WINLAB_MODEL_KEY"] == conf["api_key"] and 'wire_api = "responses"' in toml


@pytest.mark.parametrize("host", ["codebuddy", "minimax-code", "dsh"])
def test_new_host_configs_never_write_the_key_to_disk(tmp_path, monkeypatch, host):
    key = "sk-" + "k" * 30
    conf = {
        "api_key": key,
        "base_url": "https://api.deepseek.com/anthropic",
        "provider": "deepseek",
    }
    monkeypatch.setattr(A, "_run_logged", lambda *a, **k: {"exit_code": 0})
    proj = tmp_path / "proj"
    proj.mkdir()
    extra = A.LIVE_HOSTS[host].configure(
        A.Lab(tmp_path),
        tmp_path,
        proj,
        tmp_path / "x.cmd",
        ["py", "rec.py", "log", "--", "py", "server.py"],
        {"TAVOTTO_MCP_ROOTS": str(proj)},
        conf,
        {},
    )
    for p in tmp_path.rglob("*"):
        if p.is_file():
            assert key not in p.read_text(encoding="utf-8", errors="replace"), p
    assert key in extra.values()  # 只进宿主进程的环境
    argv = A.LIVE_HOSTS[host].argv(tmp_path / "x.cmd", "PROMPT", extra)
    assert argv[0].endswith("x.cmd") and "PROMPT" in argv


def test_codebuddy_pre_authorizes_the_deferred_tool_path(tmp_path):
    argv = A._codebuddy_argv(
        tmp_path / "cb.cmd", "P", {"WINLAB_MODEL": "m", "WINLAB_MCP_CONFIG": "c.json"}
    )
    i = argv.index("--allowedTools")
    assert {"mcp__tavotto", "ToolSearch", "DeferExecuteTool"} <= set(argv[i + 1 :])
    assert argv.index("P") < i  # 提示词不在可变长选项之后


def test_dsh_patch_uses_the_same_mcp_client_plugin_as_the_bundle(tmp_path):
    A._dsh_configure(
        A.Lab(tmp_path),
        tmp_path,
        tmp_path,
        tmp_path / "dsh.cmd",
        ["py", "rec.py"],
        {},
        {"api_key": "k" * 20},
        {},
    )
    patch = json.loads((tmp_path / "work" / "dsh-tavotto.patch.yml").read_text(encoding="utf-8"))
    bundle = (ROOT / "codex-plugin" / "dsh" / "cordis.patch.yml").read_text(encoding="utf-8")
    name = patch[0]["insert"][0]["name"]
    assert name == "@deepseek-ai/dsh-mcp-client" and name in bundle


def test_login_wall_is_blocked_not_failed():
    assert A.LOGIN_MARKERS.search("Error: Sign in to MiniMax to continue")
    assert A.LOGIN_MARKERS.search("请先登录后再使用")
    assert not A.LOGIN_MARKERS.search("opened the figure; logged 3 patches")


# --------------------------------------------------------------------------- 桌面宿主 L2
def test_desktop_hosts_are_a_closed_set_matching_the_modes():
    assert tuple(A.DESKTOP_HOSTS) == A.DESKTOP_HOST_IDS == A.TASKS["desktop-hosts"].modes
    assert A.TASKS["desktop-hosts"].networks == ("direct",)  # --network 不开放：线路由固定清单决定


def test_desktop_host_pins_are_https_sha256_and_route_domestic_cdns_direct():
    from urllib.parse import urlsplit

    for h in A.DESKTOP_HOSTS.values():
        u = urlsplit(h.url)
        assert u.scheme == "https" and u.hostname, h.id
        assert re.fullmatch(r"[0-9a-f]{64}", h.sha256), h.id
        assert h.network in A.NETWORK_MODES, h.id
        assert h.installer in ("inno", "nsis", "squirrel"), h.id
        assert h.version in h.url, h.id  # 改版本必须同时改 URL 与散列
        # 国内 CDN 一律直连：只有海外 CDN 才允许经 DMIT（用户 10-25 授权的范围）
        if u.hostname.endswith(".cn"):
            assert h.network == "direct", h.id


def test_pinned_download_refuses_when_the_proxy_is_down_instead_of_going_direct(
    tmp_path, monkeypatch
):
    lab = A.Lab(root=tmp_path)
    host = A.DESKTOP_HOSTS["cursor"]
    assert host.network != "direct"
    monkeypatch.setattr(A, "_tcp_open", lambda *a, **k: False)
    opened = []
    monkeypatch.setattr(A, "_opener", lambda mode: opened.append(mode))
    path, info = A.fetch_pinned(lab, host)
    assert path is None and "not listening" in info["unavailable"]
    assert opened == []


class _Resp:
    def __init__(self, data: bytes):
        self._data = [data]

    def read(self, _n):
        return self._data.pop() if self._data else b""

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_pinned_download_with_wrong_hash_leaves_nothing_behind(tmp_path, monkeypatch):
    lab = A.Lab(root=tmp_path)
    host = A.DESKTOP_HOSTS["vscode"]
    modes = []

    class Opener:
        def open(self, req, timeout):
            return _Resp(b"not the installer")

    monkeypatch.setattr(A, "_opener", lambda mode: modes.append(mode) or Opener())
    path, info = A.fetch_pinned(lab, host)
    assert path is None and "sha256_mismatch" in info
    assert modes == [host.network]
    d = lab.cache / "desktop-hosts" / host.id / host.version
    assert not any(d.iterdir())


def test_pinned_download_reuses_a_cached_file_only_when_the_hash_matches(tmp_path, monkeypatch):
    import hashlib

    lab = A.Lab(root=tmp_path)
    data = b"installer-bytes"
    host = A.DesktopHost(
        id="x",
        name="X",
        version="1",
        display_version="1",
        url="https://example.invalid/x/1/X-Setup.exe",
        sha256=hashlib.sha256(data).hexdigest(),
        network="direct",
        installer="nsis",
        display_re="^X",
        exe_name="X.exe",
    )
    d = lab.cache / "desktop-hosts" / "x" / "1"
    d.mkdir(parents=True)
    (d / "X-Setup.exe").write_bytes(data)
    monkeypatch.setattr(A, "_opener", lambda mode: pytest.fail("must not download"))
    path, info = A.fetch_pinned(lab, host)
    assert path == d / "X-Setup.exe" and info["cached"] is True


@pytest.mark.parametrize(
    "cmd,argv",
    [
        (
            '"C:\\Users\\u\\AppData\\Local\\Programs\\Microsoft VS Code\\unins000.exe"',
            ["C:\\Users\\u\\AppData\\Local\\Programs\\Microsoft VS Code\\unins000.exe"],
        ),
        (
            '"C:\\P\\Uninstall ZCode.exe" /currentuser /S',
            ["C:\\P\\Uninstall ZCode.exe", "/currentuser", "/S"],
        ),
        (
            "C:\\Users\\u\\AppData\\Local\\AnthropicClaude\\Update.exe --uninstall",
            ["C:\\Users\\u\\AppData\\Local\\AnthropicClaude\\Update.exe", "--uninstall"],
        ),
    ],
)
def test_uninstall_command_lines_split_like_windows(cmd, argv):
    assert A._command_argv(cmd) == argv


def test_window_probe_only_counts_processes_inside_the_install_dir():
    import window_probe as P

    root = (
        Path("C:/Users/u/AppData/Local/Programs/cursor") if os.name == "nt" else Path("/opt/cursor")
    )
    assert P.under(str(root / "Cursor.exe"), root)
    assert P.under(str(root / "resources" / "app" / "x.exe"), root)
    assert not P.under(str(root.parent / "cursor-other" / "Cursor.exe"), root)
    assert not P.under(None, root)


def test_window_probe_is_deployed_with_the_agent():
    src = (WINLAB / "winlab.py").read_text(encoding="utf-8")
    assert 'HERE / "window_probe.py"' in src


@pytest.mark.parametrize(
    ("name", "plane"),
    [
        ("conda-prefix", "conda-fallback"),
        ("conda-named", "conda-fallback"),
        ("bundled", "workerd"),
        ("cpython-3.13", "workerd"),
        ("uv-3.12", "workerd"),
    ],
)
def test_matrix_leg_control_plane_expectation(name, plane):
    # workerd 按设计不接需要 Conda 激活的启动（回退到 Python 渲染池）；其余腿必须真走 workerd
    argv = A.matrix_leg_argv(Path("py"), Path("side.exe"), name, "env_override", "figs", ["--x"])
    assert argv[argv.index("--expect-control-plane") + 1] == plane
    assert argv[-1] == "--x"


def test_host_exe_is_found_next_to_the_icon_or_uninstaller_when_install_location_is_empty(tmp_path):
    # ZCode（electron-builder NSIS）10-25 实测：InstallLocation 空、DisplayIcon 指向 uninstallerIcon.ico
    root = tmp_path / "Programs" / "ZCode"
    root.mkdir(parents=True)
    (root / "ZCode.exe").write_bytes(b"")
    host = A.DESKTOP_HOSTS["zcode"]
    by_icon = {"DisplayIcon": str(root / "uninstallerIcon.ico"), "InstallLocation": ""}
    by_uninstaller = {"UninstallString": f'"{root / "Uninstall ZCode.exe"}" /currentuser'}
    assert A._host_exe(host, by_icon) == root / "ZCode.exe"
    assert A._host_exe(host, by_uninstaller) == root / "ZCode.exe"
    assert A._host_exe(host, {"DisplayIcon": str(tmp_path / "x.ico")}) is None


def test_every_desktop_host_pins_a_display_version():
    assert all(h.display_version for h in A.DESKTOP_HOSTS.values())


class _FakeDesktopLab:
    """run_desktop_hosts_task 的纯逻辑夹具：登记表、安装器、GUI 桥全部假的。"""

    def __init__(self, monkeypatch, tmp_path, *, entries, installer_exit=0, window=True):
        host = A.DESKTOP_HOSTS["zcode"]
        self.host = host
        self.version = host.display_version  # 安装器登记的版本
        self.entries = list(entries)  # 当前登记项；卸载按 uninstall_ok 决定是否清空
        self.stuck = False  # 为真：卸载器跑完登记项仍在
        self.installer_exit = installer_exit
        root = tmp_path / "ZCode"
        root.mkdir()
        (root / host.exe_name).write_bytes(b"")
        self.root = root
        setup = tmp_path / "setup.exe"
        setup.write_bytes(b"")
        lab = type("L", (), {})()
        lab.venv_python = lambda: tmp_path / "py"
        (tmp_path / "py").write_bytes(b"")
        self.lab = lab
        monkeypatch.setattr(A, "fetch_pinned", lambda lab, host: (setup, {}))
        monkeypatch.setattr(A, "authenticode", lambda p: {"status": "Valid", "org": "x"})
        monkeypatch.setattr(A, "_uninstall_entries", lambda rx: list(self.entries))
        monkeypatch.setattr(A, "_run_until", self._run_until)

        def gui(lab, run_id, argv, work, env, log, timeout):
            out = Path(argv[argv.index("--out") + 1])
            payload = {"window": {"title": "w"}, "seconds_to_window": 1.0} if window else {}
            out.write_text(json.dumps(payload), encoding="utf-8")
            return {"gui": "ran", "session_id": 1}

        monkeypatch.setattr(A, "run_in_gui", gui)
        self.tmp = tmp_path

    def _run_until(self, argv, cwd, env, log, done, timeout):
        if Path(argv[0]).name == "setup.exe":
            if self.installer_exit == 0:
                self.entries.append(self._entry(self.version))
            else:  # 安装器失败，登记表里却留着旧版本
                self.entries.append(_stale(self.host, self.tmp))
            done()  # 真实的 _run_until 在主进程退出后轮询它
            return {"exit_code": self.installer_exit, "seconds": 0.1}
        if not self.stuck:
            self.entries.clear()
        return {"exit_code": 0, "seconds": 0.1}

    def _entry(self, version):
        return {
            "key": "k",
            "DisplayName": "ZCode",
            "DisplayVersion": version,
            "InstallLocation": str(self.root),
            "UninstallString": f'"{self.root / "Uninstall ZCode.exe"}" /currentuser',
        }

    def run(self):
        run_dir = self.tmp / "run"
        run_dir.mkdir()
        return A.run_desktop_hosts_task(self.lab, "rid", run_dir, {}, "zcode")


def _stale(host, tmp_path):
    root = tmp_path / "ZCode"
    return {
        "key": "old",
        "DisplayName": "ZCode",
        "DisplayVersion": "0.0.1",
        "InstallLocation": str(root),
        "UninstallString": f'"{root / "Uninstall ZCode.exe"}" /currentuser',
    }


def test_desktop_host_stale_install_that_cannot_be_removed_is_unavailable(monkeypatch, tmp_path):
    f = _FakeDesktopLab(monkeypatch, tmp_path, entries=[])
    f.entries.append(_stale(f.host, tmp_path))
    f.stuck = True
    r = f.run()
    assert r["result"] == "environment_unavailable"
    assert "旧安装卸不掉" in r["summary"]
    assert "install" not in r


def test_desktop_host_failed_installer_is_not_passed_by_a_stale_registration(monkeypatch, tmp_path):
    f = _FakeDesktopLab(monkeypatch, tmp_path, entries=[], installer_exit=1)
    r = f.run()
    assert r["result"] == "failed"
    assert r["levels"]["L2"] == "failed"


def test_desktop_host_wrong_registered_version_is_failed_with_both_versions(monkeypatch, tmp_path):
    f = _FakeDesktopLab(monkeypatch, tmp_path, entries=[])
    f.version = "9.9.9"
    r = f.run()
    assert r["result"] == "failed"
    assert "9.9.9" in r["summary"] and f.host.display_version in r["summary"]


def test_desktop_host_passed_window_with_failed_final_uninstall_is_error(monkeypatch, tmp_path):
    f = _FakeDesktopLab(monkeypatch, tmp_path, entries=[])
    orig = f._run_until

    def run_until(argv, cwd, env, log, done, timeout):
        r = orig(argv, cwd, env, log, done, timeout)
        f.stuck = Path(argv[0]).name == "setup.exe"  # 安装之后的卸载都卸不掉
        return r

    monkeypatch.setattr(A, "_run_until", run_until)
    r = f.run()
    assert r["levels"]["L2"] == "passed"
    assert r["result"] == "error"
    assert "L2 通过但清理失败" in r["summary"]


@pytest.mark.parametrize(
    "bad_step", [{"exit_code": None, "timed_out": True}, {"exit_code": 1, "seconds": 0.1}]
)
def test_desktop_host_final_uninstall_step_failure_is_error_even_if_entries_are_gone(
    monkeypatch, tmp_path, bad_step
):
    f = _FakeDesktopLab(monkeypatch, tmp_path, entries=[])
    orig = f._run_until

    def run_until(argv, cwd, env, log, done, timeout):
        r = orig(argv, cwd, env, log, done, timeout)  # 登记项照常被清空
        return r if Path(argv[0]).name == "setup.exe" else dict(bad_step)

    monkeypatch.setattr(A, "_run_until", run_until)
    r = f.run()
    assert r["levels"]["L2"] == "passed"
    assert r["uninstall"]["ok"] is False
    assert r["result"] == "error"


def test_desktop_host_clean_pass_stays_passed(monkeypatch, tmp_path):
    r = _FakeDesktopLab(monkeypatch, tmp_path, entries=[]).run()
    assert r["result"] == "passed", r


def test_installer_that_exits_nonzero_returns_at_once_instead_of_waiting_for_the_timeout(tmp_path):
    t0 = __import__("time").monotonic()
    step = A._run_until(
        [sys.executable, "-c", "raise SystemExit(3)"],
        tmp_path,
        dict(os.environ),
        tmp_path / "x",
        lambda: False,
        60,
    )
    assert step["exit_code"] == 3 and "timed_out" not in step
    assert __import__("time").monotonic() - t0 < 20


# --------------------------------------------------------------------------- 桌面宿主 L3–L5（desktop-live）
import desktop_driver as D  # noqa: E402


def test_desktop_live_modes_are_a_closed_set_of_host_extension_cells():
    t = A.TASKS["desktop-live"]
    assert t.modes == A.DESKTOP_LIVE_MODES == tuple(A.DESKTOP_LIVE)
    assert t.networks == ("direct",) and t.needs_model_conf  # --network 不开放；要一次性模型凭据
    for cell in A.DESKTOP_LIVE.values():
        assert cell.host in A.DESKTOP_HOSTS
        assert (
            cell.extension in A.DESKTOP_EXTENSIONS
        ) != cell.native  # 要么装扩展，要么用宿主自己的 Agent
    assert A.validate_test_args(t, [], None, "direct", mode="vscode-claude") is None
    for ok in ("cursor-claude", "trae-claude"):
        assert A.validate_test_args(t, [], None, "direct", mode=ok) is None
    for bad in ("vscode", "vscode-codex", "workbuddy-claude", "../x"):
        assert A.validate_test_args(t, [], None, "direct", mode=bad)
    assert A.validate_test_args(t, [], None, "trojan", mode="vscode-claude")


def test_extension_pin_is_exact_version_sha256_and_goes_through_the_proxy():
    from urllib.parse import urlsplit

    for e in A.DESKTOP_EXTENSIONS.values():
        u = urlsplit(e.url)
        assert u.scheme == "https" and u.hostname == "open-vsx.org", e.id
        assert re.fullmatch(r"[0-9a-f]{64}", e.sha256), e.id
        assert e.version in e.url and e.version in e.dir_name, e.id
        assert e.network == "trojan" and 0 < e.max_bytes <= 500 * 1024**2, e.id
        assert e.id == e.id.lower()


def test_extension_download_refuses_when_the_proxy_is_down_instead_of_going_direct(
    tmp_path, monkeypatch
):
    ext = A.DESKTOP_EXTENSIONS["anthropic.claude-code"]
    monkeypatch.setattr(A, "_tcp_open", lambda *a, **k: False)
    monkeypatch.setattr(A, "_opener", lambda mode: pytest.fail("must not open any connection"))
    path, info = A.fetch_extension(A.Lab(root=tmp_path), ext)
    assert path is None and "not listening" in info["unavailable"]


def test_extension_download_with_wrong_hash_deletes_it(tmp_path, monkeypatch):
    lab = A.Lab(root=tmp_path)
    ext = A.DESKTOP_EXTENSIONS["anthropic.claude-code"]
    monkeypatch.setattr(A, "_tcp_open", lambda *a, **k: True)
    modes = []

    class Opener:
        def open(self, req, timeout):
            return _Resp(b"not the vsix")

    monkeypatch.setattr(A, "_opener", lambda mode, **kw: modes.append(mode) or Opener())
    path, info = A.fetch_extension(lab, ext)
    assert path is None and "sha256_mismatch" in info and modes == ["trojan"]
    d = lab.cache / "desktop-extensions" / ext.id / ext.version
    assert not any(d.iterdir())  # 散列不符：连 .part 都不留


def test_pinned_download_stops_at_the_size_cap_and_leaves_nothing(tmp_path, monkeypatch):
    class Opener:
        def open(self, req, timeout):
            return _Resp(b"0123456789")

    monkeypatch.setattr(A, "_tcp_open", lambda *a, **k: True)
    monkeypatch.setattr(A, "_opener", lambda mode: Opener())
    d = tmp_path / "c"
    path, info = A._fetch_pinned_file(d, "https://open-vsx.org/x.vsix", "0" * 64, "trojan", 4)
    assert path is None and "larger than 4 bytes" in info["unavailable"]
    assert not any(d.iterdir())


def test_extension_cache_is_reused_only_when_the_hash_matches(tmp_path, monkeypatch):
    import hashlib

    data = b"vsix-bytes"
    d = tmp_path / "c"
    d.mkdir()
    (d / "x.vsix").write_bytes(data)
    monkeypatch.setattr(A, "_opener", lambda mode: pytest.fail("must not download"))
    path, info = A._fetch_pinned_file(
        d, "https://open-vsx.org/x.vsix", hashlib.sha256(data).hexdigest(), "trojan", 10**6
    )
    assert path == d / "x.vsix" and info["cached"] is True


def test_secret_env_split_moves_by_value_not_by_name():
    key = "sk-" + "s" * 30
    pub, sec = A.split_secret_env(
        {"ANTHROPIC_AUTH_TOKEN": key, "ANTHROPIC_BASE_URL": "https://x", "ODD": f"a{key}b"}, [key]
    )
    assert sec == {"ANTHROPIC_AUTH_TOKEN": key, "ODD": f"a{key}b"}
    assert pub == {"ANTHROPIC_BASE_URL": "https://x"}
    assert A.split_secret_env({"A": "b"}, [""]) == ({"A": "b"}, {})  # 空密钥不把什么都当密钥


def test_request_json_never_carries_the_secret_only_a_pipe_name(tmp_path, monkeypatch):
    key = "sk-" + "r" * 30
    lab = A.Lab(tmp_path)
    lab.state.mkdir()
    monkeypatch.setattr(A, "ensure_gui_task", lambda lab: {"exit_code": 0})
    monkeypatch.setattr(A, "GUI_START_WAIT_S", 0)
    seen = {}

    class FakePipe:
        name = "tavotto-winlab-" + "a" * 32
        delivered = False
        error = None

        def __init__(self, payload):
            seen["payload"] = payload

        def close(self):
            seen["closed"] = True

    monkeypatch.setattr(A, "_open_secret_pipe", FakePipe)

    def run(argv, **kw):  # schtasks /Run：这一刻 request.json 就在盘上，抓下来
        seen["request"] = (lab.state / "gui" / "request.json").read_text(encoding="utf-8")

    monkeypatch.setattr(A.subprocess, "run", run)
    public, secret = A.split_secret_env({"ANTHROPIC_AUTH_TOKEN": key, "OK": "1"}, [key])
    out = A.run_in_gui(lab, RUN, ["x"], tmp_path, public, tmp_path / "p", 10, secret_env=secret)
    assert out["gui"] == "no_interactive_session"
    assert key not in seen["request"] and json.loads(seen["request"])["env_pipe"] == FakePipe.name
    assert seen["payload"] == {"ANTHROPIC_AUTH_TOKEN": key} and seen["closed"] is True
    for p in tmp_path.rglob("*"):  # 整个 Lab 根下任何文件都没有它
        if p.is_file():
            assert key not in p.read_text(encoding="utf-8", errors="replace"), p


def test_run_in_gui_without_secrets_opens_no_pipe(tmp_path, monkeypatch):
    lab = A.Lab(tmp_path)
    lab.state.mkdir()
    monkeypatch.setattr(A, "ensure_gui_task", lambda lab: {"exit_code": 0})
    monkeypatch.setattr(A, "GUI_START_WAIT_S", 0)
    monkeypatch.setattr(A.subprocess, "run", lambda *a, **k: None)
    monkeypatch.setattr(A, "_open_secret_pipe", lambda p: pytest.fail("no secrets, no pipe"))
    assert A.run_in_gui(lab, RUN, ["x"], tmp_path, {}, tmp_path / "p", 10)["gui"]


def test_gui_host_merges_the_pipe_secret_into_the_child_env_only(tmp_path, monkeypatch):
    key = "sk-" + "p" * 30
    lab = A.Lab(tmp_path)
    pipe = tmp_path / "pipe.json"
    pipe.write_text(json.dumps({"WINLAB_SECRET_PROBE": key}), encoding="utf-8")
    name = "tavotto-winlab-" + "b" * 32
    monkeypatch.setattr(A, "_pipe_path", lambda n: str(pipe) if n == name else "/nonexistent/x")
    _write_request(
        lab,
        RUN,
        [sys.executable, "-c", "import os; print(len(os.environ['WINLAB_SECRET_PROBE']))"],
    )
    req_path = lab.state / "gui" / "request.json"
    req = json.loads(req_path.read_text(encoding="utf-8"))
    req["env_pipe"] = name
    req_path.write_text(json.dumps(req), encoding="utf-8")
    assert G.serve(lab) == 0
    res = json.loads((lab.state / "gui" / f"{RUN}.result.json").read_text())
    assert res["exit_code"] == 0
    assert (lab.root / "out" / "p.stdout.log").read_text().strip() == str(len(key))


@pytest.mark.parametrize(
    "name", ["../evil", "tavotto-winlab-xyz", "C:\\x", "tavotto-winlab-" + "A" * 32]
)
def test_secret_pipe_name_must_have_the_agent_generated_shape(name):
    with pytest.raises(ValueError):
        A.read_secret_pipe(name)


def test_gui_host_with_an_unreadable_secret_pipe_does_not_run_the_command(tmp_path, monkeypatch):
    lab = A.Lab(tmp_path)
    monkeypatch.setattr(A, "_pipe_path", lambda n: "/nonexistent/pipe")
    monkeypatch.setattr(A.time, "sleep", lambda s: None)
    _write_request(lab, RUN, [sys.executable, "-c", "open('ran','w')"])
    req_path = lab.state / "gui" / "request.json"
    req = json.loads(req_path.read_text(encoding="utf-8"))
    req["env_pipe"] = "tavotto-winlab-" + "c" * 32
    req_path.write_text(json.dumps(req), encoding="utf-8")
    G.serve(lab)
    res = json.loads((lab.state / "gui" / f"{RUN}.result.json").read_text())
    assert res["exit_code"] is None and res.get("spawn_error") and not (tmp_path / "ran").exists()


# --- 录制器：首个 initialize 的 client 与进程链 --------------------------------
_HOST_ROOT = "C:/Users/u/AppData/Local/Programs/Microsoft VS Code"


def _init_line(name="claude-code", version="2.1.310"):
    return (
        json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"clientInfo": {"name": name, "version": version}, "secret": "ARGS"},
            }
        )
        + "\n"
    ).encode()


def _records(tmp_path, chain, host_root=_HOST_ROOT):
    import mcp_recorder as R

    log = tmp_path / "rec.jsonl"
    rec = R.Recorder(str(log), host_root, chain=lambda: chain)
    rec.from_host(_init_line())
    rec.from_host(_init_line("again", "9"))  # 只记首个
    return [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()]


def test_recorder_records_client_and_ancestry_with_the_host_ancestor(tmp_path):
    chain = [
        ("python.exe", "C:/v/Scripts/python.exe"),
        ("claude.exe", "C:/run/ext/anthropic.claude-code/resources/native-binary/claude.exe"),
        ("Code.exe", _HOST_ROOT + "/Code.exe"),
        ("explorer.exe", "C:/Windows/explorer.exe"),
    ]
    rows = _records(tmp_path, chain)
    inits = [r for r in rows if r.get("method") == "initialize"]
    assert len(inits) == 2 and "ancestry" in inits[0] and "ancestry" not in inits[1]
    assert inits[0]["client"] == {"name": "claude-code", "version": "2.1.310"}
    assert inits[0]["ancestry"] == ["python.exe", "claude.exe", "Code.exe", "explorer.exe"]
    assert inits[0]["host_ancestor"].endswith("Code.exe")
    assert "ARGS" not in json.dumps(rows)  # 只记映像名与那一条路径，不记参数
    p = A.host_provenance(tmp_path / "rec.jsonl")
    assert p["from_host"] is True and p["host_ancestor"] == "Code.exe"
    assert p["client"]["name"] == "claude-code"


def test_recorder_without_a_host_ancestor_is_not_from_host(tmp_path):
    chain = [
        ("python.exe", "C:/v/python.exe"),
        ("claude.exe", "C:/npm/claude.exe"),
        ("cmd.exe", "C:/Windows/cmd.exe"),
        # 同名但不在安装目录下的程序（另一个 Code.exe）不算宿主
        ("Code.exe", "C:/Users/u/AppData/Local/Programs/Microsoft VS Code Insiders/Code.exe"),
    ]
    rows = _records(tmp_path, chain)
    init = next(r for r in rows if r.get("method") == "initialize")
    assert init["host_ancestor"] is None and init["ancestry"][1] == "claude.exe"
    p = A.host_provenance(tmp_path / "rec.jsonl")
    assert p["seen"] is True and p["from_host"] is False


def test_recorder_ancestry_is_bounded_and_survives_a_failing_chain_provider(tmp_path):
    import mcp_recorder as R

    long = [(f"p{i}.exe", f"C:/x/p{i}.exe") for i in range(30)]
    assert len(R.provenance(long, None)["ancestry"]) == R.MAX_RECORDED_NAMES
    assert "host_ancestor" not in R.provenance(long, None)  # 没给 --host-root：不判
    assert R._under("/a/b/Code.exe", "/a/b") is True
    assert R._under("/a/bc/Code.exe", "/a/b") is False  # 前缀相同的兄弟目录不算
    log = tmp_path / "r.jsonl"

    def boom():
        raise RuntimeError("snapshot failed")

    rec = R.Recorder(str(log), "/a", chain=boom)
    rec.from_host(_init_line())  # 取不到进程链不许打断通信
    row = json.loads(log.read_text(encoding="utf-8").splitlines()[0])
    assert row["method"] == "initialize" and row["ancestry"] == []
    assert A.host_provenance(log)["from_host"] is False


def test_recorder_cli_accepts_host_root_before_the_separator(tmp_path):
    import subprocess as sp

    server = tmp_path / "s.py"
    server.write_text("import sys\nsys.stdin.read()\n", encoding="utf-8")
    log = tmp_path / "rec.jsonl"
    out = sp.run(
        [
            sys.executable,
            str(WINLAB / "mcp_recorder.py"),
            str(log),
            "--host-root",
            "/opt/code",
            "--",
            sys.executable,
            str(server),
        ],
        input=_init_line().decode(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert out.returncode == 0, out.stderr
    rows = [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()]
    init = next(r for r in rows if r.get("method") == "initialize")
    assert "host_ancestor" in init and init["client"]["name"] == "claude-code"


# --- L3 判据：流量必须来自宿主进程树 ------------------------------------------
def _desktop_judge_inputs(tmp_path):
    pdf = tmp_path / "o.pdf"
    pdf.write_bytes(b"%PDF-1.7 x")
    sid = "s-0123456789ab"
    s1 = A.parse_stream(
        _stream(
            _use("1", "tavotto_health"),
            _res("1", "{}"),
            _use("2", "tavotto_open_figure"),
            _res("2", '{"session_id": "s-0123456789ab"}'),
            _use("3", "tavotto_apply_overrides"),
            _res("3", '{"ok": true, "patch_hash": "sha256:' + H1 + '"}'),
            _use("5", "tavotto_verify_replay"),
            _res("5", '{"ok": true}'),
        )
    )
    s1["listed_tools"] = ["tavotto_open_figure", "tavotto_health"]
    return s1, _replay2(sid, H1), pdf, sid


GOOD = {"seen": True, "from_host": True, "host_ancestor": "Code.exe"}
NO_HOST = {"seen": True, "from_host": False, "host_ancestor": None}


def test_desktop_judge_passes_when_the_cli_judge_passes_and_traffic_is_from_the_host(tmp_path):
    s1, s2, pdf, sid = _desktop_judge_inputs(tmp_path)
    base = A.judge_live(s1, s2, pdf, True, sid)
    out = A.judge_desktop_live(s1, s2, pdf, True, sid, GOOD, GOOD)
    assert (base["L4"], base["L5"]) == ("passed", "passed")
    assert (out["L3"], out["L4"], out["L5"]) == ("passed",) * 3
    assert out["checks"] == base["checks"]  # judge_live 的结论原样带出


@pytest.mark.parametrize("bad", [NO_HOST, {"seen": False, "from_host": False}])
def test_desktop_l3_fails_when_traffic_has_no_host_ancestor_and_drags_l4_l5_down(tmp_path, bad):
    s1, s2, pdf, sid = _desktop_judge_inputs(tmp_path)
    assert A.judge_live(s1, s2, pdf, True, sid)["L5"] == "passed"  # 单看 judge_live 本会过
    out = A.judge_desktop_live(s1, s2, pdf, True, sid, bad, GOOD)
    assert (out["L3"], out["L4"], out["L5"]) == ("failed",) * 3


def test_desktop_l5_fails_when_the_fresh_process_round_was_not_from_the_host(tmp_path):
    s1, s2, pdf, sid = _desktop_judge_inputs(tmp_path)
    out = A.judge_desktop_live(s1, s2, pdf, True, sid, GOOD, NO_HOST)
    assert (out["L3"], out["L4"], out["L5"]) == ("passed", "passed", "failed")


def test_desktop_l3_still_needs_the_tools_list(tmp_path):
    s1, s2, pdf, sid = _desktop_judge_inputs(tmp_path)
    s1["listed_tools"] = []
    assert A.judge_desktop_live(s1, s2, pdf, True, sid, GOOD, GOOD)["L3"] == "failed"


def test_desktop_judge_keeps_judge_live_failures(tmp_path):
    s1, s2, pdf, sid = _desktop_judge_inputs(tmp_path)
    assert A.judge_desktop_live(s1, s2, pdf, False, sid, GOOD, GOOD)["L5"] == "failed"
    pdf.write_bytes(b"<html>")
    assert A.judge_desktop_live(s1, s2, pdf, True, sid, GOOD, GOOD)["L5"] == "failed"


def test_host_provenance_only_reads_the_requested_round(tmp_path):
    log = tmp_path / "r.jsonl"
    rows = [
        {
            "dir": "host",
            "method": "initialize",
            "ancestry": ["a"],
            "host_ancestor": "C:/h/Code.exe",
        },
        {"dir": "host", "method": "initialize", "ancestry": ["b"], "host_ancestor": None},
    ]
    log.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    assert A.host_provenance(log, 0, 1)["from_host"] is True
    assert A.host_provenance(log, 1)["from_host"] is False
    assert A.host_provenance(log, 2)["seen"] is False


# --- 驱动器与配置 --------------------------------------------------------------
def test_driver_debug_port_is_loopback_random_and_never_widened():
    assert all(1024 < D.free_port() < 65536 for _ in range(3))
    assert D.LOOPBACK == "127.0.0.1"
    args = D.code_args("C:/u", "C:/e", "C:/w", 40123)
    assert "--remote-debugging-port=40123" in args
    assert not any(a.startswith("--remote-debugging-address") for a in args)
    assert not any("0.0.0.0" in a for a in args)
    assert args[-1] == "C:/w" and "--disable-workspace-trust" in args
    assert not any(re.search(r"token|secret|key", a, re.I) for a in args)
    uri = D.uri_open_args("C:/u", "C:/e")
    assert "--open-url" in uri and uri[-1].startswith("vscode://anthropic.claude-code/open")
    assert not any(a.startswith("--remote-debugging") for a in uri)


def test_driver_websocket_client_follows_rfc6455():
    assert D.ws_accept("dGhlIHNhbXBsZSBub25jZQ==") == "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="  # RFC §1.3
    for n in (5, 200, 70000):
        payload = (bytes(range(256)) * (n // 256 + 1))[:n]
        frame = D.encode_frame(payload, 0x1, mask_key=b"\x01\x02\x03\x04")
        assert frame[1] & 0x80  # 客户端帧必须掩码
        if n < 126:
            head = bytes([0x81, n])
        elif n < 65536:
            head = bytes([0x81, 126]) + n.to_bytes(2, "big")
        else:
            head = bytes([0x81, 127]) + n.to_bytes(8, "big")
        # 服务器帧不掩码
        assert D.decode_frame(head + payload) == (0x1, True, payload, len(head) + n)
        assert D.decode_frame((head + payload)[:-1]) is None  # 半帧：留着等
    key = b"\xaa\xbb\xcc\xdd"
    masked = D.encode_frame(b"hello", 0x1, mask_key=key)
    assert masked[2:6] == key
    assert bytes(b ^ key[i % 4] for i, b in enumerate(masked[6:])) == b"hello"


def test_driver_argv_has_only_the_registered_flags_and_no_credentials(tmp_path):
    argv = A.driver_argv(
        Path("py"),
        Path("desktop_driver.py"),
        exe="C:/vs/Code.exe",
        root="C:/vs",
        profile=tmp_path / "profile",
        ext_dir=tmp_path / "ext",
        workspace=tmp_path / "proj",
        prompt_file=tmp_path / "prompt-1.txt",
        rec_log=tmp_path / "rec.jsonl",
        out_dir=tmp_path / "ev",
        label="round1",
    )
    assert argv[:3] == ["py", "-I", "desktop_driver.py"]
    flags = [a for a in argv if a.startswith("--")]
    assert len(flags) == len(set(flags))
    assert "--remote-debugging-port" not in " ".join(argv)  # 端口由驱动器自己随机选
    assert not any(re.search(r"sk-|token|api[_-]?key", a, re.I) for a in argv)
    # 驱动器真能解析这些 flag（agent 与 driver 两侧参数名同源）
    src = (WINLAB / "desktop_driver.py").read_text(encoding="utf-8")
    for f in flags:
        assert f'"{f}"' in src, f


def test_vscode_settings_and_claude_config_carry_no_secret_and_grant_only_tavotto(tmp_path):
    settings = json.dumps(A.vscode_user_settings())
    assert not re.search(r"token|secret|api[_-]?key|sk-|password", settings, re.I)
    assert json.loads(settings)["claudeCode.disableLoginPrompt"] is True
    cfg, proj = tmp_path / "cfg", tmp_path / "proj"
    cfg.mkdir()
    (cfg / ".claude.json").write_text(json.dumps({"mcpServers": {"tavotto": {}}}), encoding="utf-8")
    A.claude_isolated_config(cfg, proj)
    perms = json.loads((cfg / "settings.json").read_text(encoding="utf-8"))["permissions"]
    # 只放行 tavotto 这一个服务器与只读工具，不是放开全部；会执行 / 写入 / 上网的明确拒绝（面板里没人点弹窗）
    assert set(perms["allow"]) == {"mcp__tavotto", "Read", "Glob", "Grep"}
    assert {"Bash", "PowerShell", "Write", "Edit", "WebFetch"} <= set(perms["deny"])
    assert not set(perms["allow"]) & set(perms["deny"])
    assert "defaultMode" not in perms  # 不靠 bypassPermissions
    state = json.loads((cfg / ".claude.json").read_text(encoding="utf-8"))
    assert state["mcpServers"] == {"tavotto": {}} and state["hasCompletedOnboarding"] is True


def test_desktop_driver_is_deployed_and_importable_from_the_deployed_files_alone(tmp_path):
    import shutil
    import subprocess as sp

    deploy = (WINLAB / "winlab.py").read_text(encoding="utf-8")
    assert 'HERE / "desktop_driver.py"' in deploy and 'HERE / "native_probe.py"' in deploy
    for src in (
        WINLAB / "agent.py",
        WINLAB / "window_probe.py",
        WINLAB / "desktop_driver.py",
        WINLAB / "native_probe.py",
        *(ROOT / "scripts" / "ci" / n for n in W.DEPLOYED_CI_MODULES),
    ):
        shutil.copy(src, tmp_path / src.name)
    r = sp.run(
        [
            sys.executable,
            "-I",
            "-c",
            "import sys; sys.path[:0] = [sys.argv[1]]; import desktop_driver, native_probe",
            str(tmp_path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert r.returncode == 0, r.stderr


# --- 任务编排：不兼容 / 代理 ----------------------------------------------------
class _FakeLive:
    def __init__(self, monkeypatch, tmp_path):
        self.tmp = tmp_path
        host = A.DESKTOP_HOSTS["vscode"]
        self.root = tmp_path / "vs"
        (self.root / "bin").mkdir(parents=True)
        (self.root / "bin" / "code.cmd").write_text("")
        lab = A.Lab(tmp_path / "lab")
        lab.cache.mkdir(parents=True)
        py = lab.venv_python()
        py.parent.mkdir(parents=True)
        py.write_text("")
        self.lab = lab
        setup = tmp_path / "setup.exe"
        setup.write_bytes(b"")
        self.vsix = tmp_path / "x.vsix"
        self.vsix.write_bytes(b"")
        monkeypatch.setattr(A, "fetch_pinned", lambda lab, h: (setup, {}))
        monkeypatch.setattr(A, "fetch_extension", lambda lab, e: (self.vsix, {}))
        monkeypatch.setattr(A, "authenticode", lambda p: {"status": "Valid", "org": "x"})
        monkeypatch.setattr(A, "uninstall_desktop_host", lambda *a: {"ok": True, "steps": []})
        monkeypatch.setattr(
            A,
            "install_desktop_host",
            lambda *a: {
                "ok": True,
                "exe": str(self.root / "Code.exe"),
                "root": str(self.root),
                "version": host.display_version,
            },
        )
        self.conf = {"api_key": "sk-" + "z" * 30, "provider": "deepseek"}

    def run(self):
        run_dir = self.tmp / "run"
        run_dir.mkdir(exist_ok=True)
        return A.run_desktop_live_task(self.lab, "rid", run_dir, {}, self.conf, "vscode-claude")


def test_host_rejecting_the_extension_as_incompatible_is_not_supported_not_failed(
    monkeypatch, tmp_path
):
    f = _FakeLive(monkeypatch, tmp_path)

    def logged(argv, cwd, env, prefix, timeout, stdin_data=None):
        Path(f"{prefix}.stderr.log").parent.mkdir(parents=True, exist_ok=True)
        Path(f"{prefix}.stderr.log").write_text(
            "Unable to install extension 'x' as it is not compatible with VS Code '1.141.2'.",
            encoding="utf-8",
        )
        Path(f"{prefix}.stdout.log").write_text("", encoding="utf-8")
        return {"exit_code": 1}

    monkeypatch.setattr(A, "_run_logged", logged)
    r = f.run()
    assert r["result"] == "skipped" and r["levels"]["L3"] == "not_supported"
    assert r["levels"]["L5"] == "not_supported" and "host limitation" in r["summary"]


def test_extension_that_fails_to_install_for_another_reason_is_failed(monkeypatch, tmp_path):
    f = _FakeLive(monkeypatch, tmp_path)
    monkeypatch.setattr(A, "_run_logged", lambda *a, **k: {"exit_code": 1})
    r = f.run()
    assert r["result"] == "failed" and r["levels"]["L3"] != "not_supported"


def test_desktop_live_proxy_down_or_bad_hash_never_becomes_a_pass(monkeypatch, tmp_path):
    f = _FakeLive(monkeypatch, tmp_path)
    monkeypatch.setattr(
        A, "fetch_extension", lambda lab, e: (None, {"unavailable": "proxy trojan not listening"})
    )
    r = f.run()
    assert r["result"] == "environment_unavailable" and "not listening" in r["summary"]
    monkeypatch.setattr(A, "fetch_extension", lambda lab, e: (None, {"sha256_mismatch": "0" * 64}))
    assert f.run()["result"] == "error"


def test_extension_download_trusts_one_pinned_root_and_keeps_tls_verification_on():
    import ssl

    ext = A.DESKTOP_EXTENSIONS["anthropic.claude-code"]
    pem = A.extension_ca_pem(ext)
    assert (
        pem and A.hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest() == A.EXTENSION_CA_SHA256
    )
    # 钉子对不上（PEM 被改过）就一个额外的根都不信
    import dataclasses

    assert (
        A.extension_ca_pem(dataclasses.replace(ext, extra_ca_pem=pem.replace("MIID3T", "MIID3U")))
        is None
    )
    handlers = [
        h
        for h in A._opener("trojan", ca_pem=pem).handlers
        if isinstance(h, A.urllib.request.HTTPSHandler)
    ]
    ctx = handlers[0]._context
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname is True
    # 域名内置（Open VSX 与它重定向到的 Eclipse 内容站）：这个根不用于别的下载
    for h in A.DESKTOP_HOSTS.values():
        assert not hasattr(h, "extra_ca_pem")


def test_extension_tls_prefers_certifi_then_pinned_root_and_fails_honestly_without_trust(
    tmp_path, monkeypatch
):
    import ssl
    import urllib.error

    lab = A.Lab(root=tmp_path)
    ext = A.DESKTOP_EXTENSIONS["anthropic.claude-code"]
    monkeypatch.setattr(A, "_tcp_open", lambda *a, **k: True)
    seen = {}

    class Opener:
        def open(self, req, timeout):
            raise urllib.error.URLError(ssl.SSLCertVerificationError("unable to get local issuer"))

    def opener(mode, **kw):
        seen.update(kw)
        return Opener()

    monkeypatch.setattr(A, "_opener", opener)
    # 没有 certifi：回退到钉死的单根；信任源缺根 -> 诚实失败，不降级、不关校验
    path, info = A.fetch_extension(lab, ext)
    assert path is None and "download failed" in info["unavailable"]
    assert "ca_pem" in seen and "cafile" not in seen and info["trust_source"] == "pinned-root"
    d = lab.cache / "desktop-extensions" / ext.id / ext.version
    assert not any(d.iterdir())
    # 有 certifi：优先用它，不再追加钉死的根
    cert = lab.venv_python().parent.parent / "Lib" / "site-packages" / "certifi" / "cacert.pem"
    cert.parent.mkdir(parents=True)
    cert.write_text("x")
    seen.clear()
    A.fetch_extension(lab, ext)
    assert seen == {"cafile": str(cert)}
    # 没有额外根：什么都不追加
    seen.clear()
    A._fetch_pinned_file(d, ext.url, ext.sha256, "trojan", 10)
    assert seen == {}
    f = _FakeLive(monkeypatch, tmp_path / "f")
    monkeypatch.setattr(
        A, "fetch_extension", lambda lab, e: (None, {"unavailable": "download failed: URLError"})
    )
    assert f.run()["result"] == "environment_unavailable"


@pytest.mark.skipif(
    os.name != "nt", reason="命名管道 + 进程令牌 SID 只在 Windows 上有意义（在 Lab 上跑）"
)
def test_secret_pipe_delivers_once_to_another_process_of_the_same_user():
    import subprocess as sp

    key = "sk-" + "q" * 30
    pipe = A._open_secret_pipe({"K": key})
    try:
        code = (
            "import sys; sys.path[:0]=[sys.argv[1], sys.argv[3]]; import agent as A, json;"
            "print(json.dumps(A.read_secret_pipe(sys.argv[2])))"
        )
        r = sp.run(
            [
                sys.executable,
                "-I",
                "-c",
                code,
                str(WINLAB),
                pipe.name,
                str(ROOT / "scripts" / "ci"),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        )
        assert r.returncode == 0, r.stderr
        assert json.loads(r.stdout) == {"K": key}
        assert pipe.error is None
        # 只发一次：第二次读不到（单实例、已断开）
        again = sp.run(
            [
                sys.executable,
                "-I",
                "-c",
                code,
                str(WINLAB),
                pipe.name,
                str(ROOT / "scripts" / "ci"),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=120,
        )
        assert again.returncode != 0 and key not in again.stdout
    finally:
        pipe.close()
    assert pipe.delivered is True


def test_driver_waits_for_the_panel_to_stop_being_busy_not_only_for_recorder_silence(
    tmp_path, monkeypatch
):
    """run 20261026T130906Z-feb0dd：模型在 open_figure 之后想了一分多钟，录制器 45 s 没新行就收场，
    面板还在忙（有 Stop 按钮）——L5 判 failed 是驱动器提前走了，不是宿主做不到。"""
    clock = {"t": 0.0}
    monkeypatch.setattr(D.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(D.time, "sleep", lambda s: clock.__setitem__("t", clock["t"] + s))
    rec = tmp_path / "rec.jsonl"
    rec.write_text("a\nb\n", encoding="utf-8")
    busy_until = 200.0
    reason, n = D.wait_quiet(rec, 1, 45, 1200, 300, lambda: True, lambda: clock["t"] < busy_until)
    assert reason == "quiet" and n == 2
    assert clock["t"] >= busy_until
    # 一直在忙 → 到 max_s 如实报 max，不当 quiet
    clock["t"] = 0.0
    reason, _ = D.wait_quiet(rec, 1, 45, 300, 300, lambda: True, lambda: True)
    assert reason == "max"


def test_host_cli_is_found_only_inside_the_install_dir_for_each_vscode_like_host(tmp_path):
    vs, cur, none = tmp_path / "vs", tmp_path / "cursor", tmp_path / "none"
    (vs / "bin").mkdir(parents=True)
    (vs / "bin" / "code.cmd").write_text("")
    (cur / "resources" / "app" / "bin").mkdir(parents=True)
    (cur / "resources" / "app" / "bin" / "cursor.cmd").write_text("")
    none.mkdir()
    assert A.host_cli(vs) == vs / "bin" / "code.cmd"
    assert A.host_cli(cur) == cur / "resources" / "app" / "bin" / "cursor.cmd"
    assert A.host_cli(none) is None


def test_each_desktop_live_cell_opens_the_panel_through_its_own_host_url_scheme(tmp_path):
    for mode, cell in A.DESKTOP_LIVE.items():
        assert A.DESKTOP_HOSTS[cell.host].vscode_like or cell.native, mode
    # Cursor 打开扩展 URI 前弹模态确认框：只走命令面板
    assert A.DESKTOP_HOSTS["vscode"].url_scheme == "vscode"
    assert A.DESKTOP_HOSTS["cursor"].url_scheme == ""
    argv = A.driver_argv(
        Path("py"),
        Path("d.py"),
        exe="C.exe",
        root="r",
        profile=tmp_path,
        ext_dir=tmp_path,
        workspace=tmp_path,
        prompt_file=tmp_path / "p",
        rec_log=tmp_path / "r",
        out_dir=tmp_path,
        label="round1",
        open_uri="cursor://anthropic.claude-code/open",
    )
    assert argv[argv.index("--open-uri") + 1] == "cursor://anthropic.claude-code/open"


def test_native_probe_only_looks_and_its_summary_reports_login_and_byok_markers():
    import native_probe as NP

    args = NP.host_args(1234, None, None)
    assert args == [
        "--remote-debugging-port=1234"
    ]  # 不传 address：只绑回环；非 VS Code 系不带 profile
    assert any(a.startswith("--user-data-dir=") for a in NP.host_args(1, "p", "w"))
    assert NP.host_args(None, None, None) == []  # 宿主拒绝调试端口时的第二次：不带
    assert NP.NOT_READY_RE.search("Preparing Environment") and not NP.NOT_READY_RE.search("Sign in")
    src = (WINLAB / "native_probe.py").read_text(encoding="utf-8")
    for verb in ("Input.dispatch", "--remote-debugging-address", "insertText"):
        assert verb not in src  # 只看，不打字
    assert src.count(".click()") == 1  # 唯一的点击在 peek 里，只点登记的那一个按钮
    for b in A.NATIVE_PEEK.values():
        # 入口按钮可以是「Sign In」（只看登录方式）；不许是确认 / 授权 / 同意 / 提交类
        assert not re.search(r"continue|confirm|allow|授权|同意|提交|确认", b, re.I), b
    nat = A.summarize_native(
        {
            "cdp": True,
            "titles": ["Cursor"],
            "pages": [{"text": "Sign in to continue\nOr add your OpenAI API key"}],
        }
    )
    assert "sign in" in nat["login_markers"] and "api key" in nat["byok_markers"]
    assert A.summarize_native({"titles": ["X"], "pages": []})["login_markers"] == []
    assert "desktop-native" in A.TASKS and A.TASKS["desktop-native"].modes == A.DESKTOP_HOST_IDS


def test_workbench_page_is_recognized_by_its_vscode_file_scheme_too():
    assert D.is_workbench_url("vscode-file://vscode-app/c:/x/workbench/workbench.html")
    assert D.is_workbench_url("vscode-file://vscode-app/c:/x/trae/index.html")
    assert not D.is_workbench_url("vscode-file://vscode-app/c:/x/setup/setup.html")
    # 引导页只点白名单里的按钮：没有登录 / 注册 / 授权
    for b in D.ONBOARDING_BUTTONS:
        assert not re.search(r"登录|注册|sign|log ?in|授权|allow|同意|accept", b, re.I), b
    assert not D.is_workbench_url("vscode-webview://abc/index.html")
    assert (
        D._url_shape("vscode-file://vscode-app/c:/a/b/index.html?x=1") == "vscode-file:index.html"
    )


def test_host_own_login_prompt_is_not_mistaken_for_the_extension_requiring_login(tmp_path):
    """run 20261026T134946Z-82ba4a：Cursor 自己的「AI features require you to be logged in」进了面板文字，
    被判成扩展要登录。判据只看扩展 webview 的文字。"""
    src = (WINLAB / "agent.py").read_text(encoding="utf-8")
    i = src.index("LOGIN_MARKERS.search(panel)")
    assert "round1-webview.txt" in src[i - 400 : i]
    assert "round1-panel" not in src[i - 400 : i]


def test_native_probe_that_aborts_after_the_window_is_an_error_not_a_passed_probe(
    tmp_path, monkeypatch
):
    """Codex #1436：probe_once 保留 window 又写了 error（非回环可连、CDP 失败）时不能报 passed。"""
    lab = A.Lab(tmp_path / "lab")
    lab.cache.mkdir(parents=True)
    py = lab.venv_python()
    py.parent.mkdir(parents=True)
    py.write_text("")
    setup = tmp_path / "s.exe"
    setup.write_bytes(b"")
    root = tmp_path / "z"
    root.mkdir()
    monkeypatch.setattr(A, "fetch_pinned", lambda lab, h: (setup, {}))
    monkeypatch.setattr(A, "authenticode", lambda p: {"status": "Valid", "org": "x"})
    monkeypatch.setattr(A, "uninstall_desktop_host", lambda *a: {"ok": True, "steps": []})
    monkeypatch.setattr(
        A,
        "install_desktop_host",
        lambda *a: {"ok": True, "exe": str(root / "ZCode.exe"), "root": str(root), "version": "1"},
    )

    def fake_gui(lab, run_id, argv, cwd, env, prefix, timeout, secret_env=None):
        out = Path(argv[argv.index("--out") + 1])
        out.write_text(
            json.dumps({"window": {"title": "ZCode"}, "error": "CDPError: boom", "pages": []}),
            encoding="utf-8",
        )
        return {"exit_code": 0, "gui": "ran", "session_id": 1}

    monkeypatch.setattr(A, "run_in_gui", fake_gui)
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    res = A.run_desktop_hosts_task(lab, "rid", run_dir, {}, "zcode", native=True)
    assert res["result"] == "error" and "aborted" in res["summary"]


# --- ZCode 原生 Agent：落盘例外 ---------------------------------------------------
def test_zcode_key_goes_only_into_provider_config_and_mcp_points_at_the_recorder(tmp_path):
    key = "sk-" + "k" * 32
    conf = {
        "api_key": key,
        "base_url": "https://api.deepseek.com/anthropic",
        "provider": "deepseek",
    }
    zdata, proj = tmp_path / "zdata", tmp_path / "proj"
    proj.mkdir()
    pc = A.zcode_isolated_config(
        zdata, proj, ["py", "rec.py", "log", "--", "py", "server.py"], {"X": "1"}, conf
    )
    assert key in pc.read_text(encoding="utf-8")
    p = json.loads(pc.read_text(encoding="utf-8"))["config"]["providerConfigRules"][
        "providerRules"
    ][0]
    assert p["config"]["api"] == {
        "type": "anthropic-messages",
        "baseUrl": "https://api.deepseek.com/anthropic/v1",
    }
    for f in (
        proj / ".zcode" / "config.json",
        zdata / ".zcode" / "cli" / "config.json",
        zdata / ".zcode" / "workspace" / "default" / ".zcode" / "config.json",
    ):
        txt = f.read_text(encoding="utf-8")
        assert key not in txt  # 运行配置（含 MCP）里没有 key
        run = json.loads(txt)
        srv = run["mcp"]["servers"]["tavotto"]
        assert srv["type"] == "stdio" and srv["command"] == "py" and srv["args"][0] == "rec.py"
        assert {"Bash", "Write", "Edit", "WebFetch"} <= set(run["permission"]["disallowedTools"])
        assert run["permission"]["allowedTools"] == []  # 没给工具名就不放行任何东西
    # 只有 provider_config.json 一个文件含 key
    assert A._files_containing([tmp_path], key.encode()) == ([pc], [])


def test_ondisk_key_is_wiped_and_any_residual_fails_the_run(tmp_path, monkeypatch):
    key = "sk-" + "w" * 32
    run_dir = tmp_path / "run"
    conf = {"api_key": key, "base_url": "https://x/anthropic"}
    proj = run_dir / "work" / "project"
    proj.mkdir(parents=True)
    A.zcode_isolated_config(run_dir / "work" / "zdata", proj, ["py"], {}, conf)
    (run_dir / "evidence").mkdir()
    (run_dir / "evidence" / "log.txt").write_text(f"echo {key}", encoding="utf-8")
    appdata = tmp_path / "appdata"
    (appdata / "ZCode" / "Local Storage").mkdir(parents=True)
    (appdata / "ZCode" / "Local Storage" / "leveldb.log").write_bytes(b"x" + key.encode())
    env = {"APPDATA": str(appdata), "LOCALAPPDATA": str(tmp_path / "none")}
    # 真实的应用数据目录与注册表不碰（Lab 上真目录里有 Claude*：run 20261027T095801Z-ae9014）
    monkeypatch.setenv("APPDATA", str(appdata))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "none"))
    monkeypatch.setattr(A, "claude3p_policy_wipe", lambda k: {"wiped": True, "present": False})
    res = A.wipe_ondisk_key(run_dir, env, key)
    assert res["wiped"] is True and res["checked_app_dirs"] == ["ZCode"]
    assert A._files_containing([run_dir, appdata], key.encode()) == ([], [])


@pytest.mark.skipif(
    os.name == "nt", reason="winlab.py 是 Mac 端入口：密钥文件的 0600 权限位检查只在 POSIX 上有意义"
)
def test_ondisk_modes_use_their_own_dedicated_key_file_and_never_fall_back(tmp_path, monkeypatch):
    assert W.ONDISK_MODES == A.DESKTOP_LIVE_ONDISK_MODES
    default = tmp_path / "model.json"
    default.write_text("{}")
    default.chmod(0o600)
    monkeypatch.setattr(W, "MODEL_CONF_PATH", default)
    monkeypatch.setattr(W, "MODEL_CONF_ONDISK_PATH", tmp_path / "model-ondisk.json")
    assert W.load_model_secret("vscode-claude") == b"{}"
    assert W.load_model_secret("zcode-native") is None  # 专用 key 没录：不跑，不拿默认那把凑数


def test_native_onboarding_never_clicks_continue_connect_or_login():
    for b in D.NATIVE_ONBOARDING_BUTTONS:
        assert not re.search(r"continue|connect|sign|log ?in|登录|授权", b, re.I), b
    assert (
        "Skip for now" in D.NATIVE_ONBOARDING_BUTTONS
        and "Use API key" in D.NATIVE_ONBOARDING_BUTTONS
    )


def test_tavotto_tool_names_come_from_the_server_handlers_table():
    names = A.tavotto_tool_names(ROOT / "codex-plugin" / "mcp")
    assert (
        "tavotto_health" in names
        and "tavotto_open_figure" in names
        and "tavotto_close_session" in names
    )
    assert len(names) == len(set(names)) >= 8


def test_driver_stops_waiting_when_the_host_shows_a_permission_prompt(tmp_path, monkeypatch):
    """run 20261026T154420Z-ca5927：ZCode 的权限框没人点，驱动器干等到 1200 s 上限。"""
    clock = {"t": 0.0}
    monkeypatch.setattr(D.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(D.time, "sleep", lambda s: clock.__setitem__("t", clock["t"] + s))
    rec = tmp_path / "rec.jsonl"
    rec.write_text("a\nb\n", encoding="utf-8")
    reason, _ = D.wait_quiet(
        rec, 1, 45, 1200, 300, lambda: True, lambda: True, lambda: clock["t"] > 10
    )
    assert reason == "permission_prompt" and clock["t"] < 20
    assert D.PERMISSION_PROMPT_RE.search(
        "MCP Tavotto Health\n\nPermission required\n\nAwaiting approval"
    )


def test_wipe_scans_large_files_and_counts_unreadable_ones_as_not_verified(tmp_path, monkeypatch):
    """Codex #1439：超过 64 MiB 的文件、读不了的文件都不能算「没有 key」。"""
    key = "sk-" + "L" * 32
    chunk = 1 << 20
    big = tmp_path / "big.bin"
    with open(big, "wb") as f:
        f.write(b"\0" * chunk * 3)
        f.write(b"x" * (chunk - 5) + key.encode())  # 跨块边界
    assert A._files_containing([tmp_path], key.encode()) == ([big], [])
    run_dir = tmp_path / "run"
    (run_dir / "work").mkdir(parents=True)
    locked = run_dir / "work" / "locked.bin"
    locked.write_bytes(b"x")
    real = A._file_contains

    def fake(f, n, **k):
        if f == locked:
            raise OSError("locked")
        return real(f, n, **k)

    monkeypatch.setattr(A, "_file_contains", fake)
    res = A.wipe_ondisk_key(run_dir, {"APPDATA": str(tmp_path / "none")}, key)
    assert res["wiped"] is False and res["unreadable"] == [str(Path("work") / "locked.bin")]


@pytest.mark.skipif(os.name == "nt", reason="winlab.py 是 Mac 端入口（POSIX 权限位）")
def test_default_and_ondisk_keys_must_differ_in_either_order(tmp_path, monkeypatch):
    import getpass

    monkeypatch.setattr(W, "MODEL_CONF_PATH", tmp_path / "model.json")
    monkeypatch.setattr(W, "MODEL_CONF_ONDISK_PATH", tmp_path / "model-ondisk.json")
    same = "sk-" + "s" * 32
    monkeypatch.setattr(getpass, "getpass", lambda prompt="": same)
    assert W.secret_init("deepseek", ondisk=True) == 0
    assert W.secret_init("deepseek") == 2  # 后录默认那把、填了同一个 → 拒收
    # 手工把两个文件改成同一把：落盘那格照样不跑
    (tmp_path / "model.json").write_text(json.dumps({"api_key": same}))
    (tmp_path / "model.json").chmod(0o600)
    assert W.load_model_secret("zcode-native") is None


def test_wipe_keeps_going_when_one_run_file_cannot_be_rewritten(tmp_path, monkeypatch):
    """Codex #1439：run 目录里有个文件写不回去时，应用数据目录里的副本照样要删，结果如实 wiped=False。"""
    key = "sk-" + "R" * 32
    run_dir = tmp_path / "run"
    (run_dir / "evidence").mkdir(parents=True)
    stuck = run_dir / "evidence" / "stuck.log"
    stuck.write_text(key, encoding="utf-8")
    appdata = tmp_path / "appdata"
    (appdata / "ZCode").mkdir(parents=True)
    copy = appdata / "ZCode" / "state.json"
    copy.write_text(key, encoding="utf-8")
    real = Path.write_bytes

    def fake(self, data):
        if self == stuck:
            raise PermissionError("read-only")
        return real(self, data)

    monkeypatch.setattr(Path, "write_bytes", fake)
    res = A.wipe_ondisk_key(run_dir, {"APPDATA": str(appdata)}, key)
    assert not copy.exists()  # 应用数据里的副本删掉了
    assert res["wiped"] is False and res["residual"] == [str(Path("evidence") / "stuck.log")]


def test_ondisk_key_is_wiped_even_when_the_uninstaller_raises(tmp_path, monkeypatch):
    """Codex #1439：最后的卸载抛异常时，provider_config.json 里的 key 也不能留在盘上。"""
    f = _FakeLive(monkeypatch, tmp_path)
    key = "sk-" + "u" * 32
    f.conf = {"api_key": key, "provider": "deepseek", "base_url": "https://x/anthropic"}
    zdata_pc = tmp_path / "run" / "work" / "zdata" / ".zcode" / "v2" / "provider_config.json"

    def body(*a, **k):
        zdata_pc.parent.mkdir(parents=True, exist_ok=True)
        zdata_pc.write_text(key, encoding="utf-8")
        return {"result": "passed", "summary": "ok"}

    calls = {"n": 0}

    def uninstall(*a):
        calls["n"] += 1
        if calls["n"] > 1:  # 第一次是 preexisting 清理；第二次是收尾
            raise PermissionError("uninstaller would not start")
        return {"ok": True, "steps": []}

    monkeypatch.setattr(A, "_desktop_live_body", body)
    monkeypatch.setattr(A, "uninstall_desktop_host", uninstall)
    monkeypatch.setattr(A, "_zcode_app_dirs", lambda env: [])
    run_dir = tmp_path / "run"
    run_dir.mkdir(exist_ok=True)
    with pytest.raises(PermissionError):
        A.run_desktop_live_task(f.lab, "rid", run_dir, {}, f.conf, "zcode-native")
    assert not zdata_pc.exists()


def test_stale_provider_configs_from_killed_runs_are_swept_before_the_next_run(tmp_path):
    runs = tmp_path / "runs"
    old = (
        runs
        / "20261026T000000Z-aaaaaa"
        / "work"
        / "zdata"
        / ".zcode"
        / "v2"
        / "provider_config.json"
    )
    old.parent.mkdir(parents=True)
    old.write_text("{}")
    keep = runs / "20261026T000000Z-aaaaaa" / "evidence" / "x.txt"
    keep.parent.mkdir(parents=True)
    keep.write_text("x")
    assert A.sweep_stale_ondisk_configs(runs) == ["20261026T000000Z-aaaaaa"]
    assert not old.exists() and keep.exists()


def test_shot_returns_only_a_small_png_by_fixed_name_from_the_runs_evidence(tmp_path):
    import base64

    lab = A.Lab(tmp_path / "lab")
    rid = "20261027T000000Z-abcdef"
    ev = lab.runs / rid / "evidence" / "desktop-host"
    ev.mkdir(parents=True)
    png = b"\x89PNG\r\n\x1a\n" + b"x" * 100
    (ev / "native-browser.png").write_bytes(png)
    (ev / "secret.txt").write_text("k")
    (ev / "fake.png").write_bytes(b"not a png")
    ok = A.cmd_shot(lab, rid, "native-browser.png")
    assert ok["result"] == "passed" and base64.b64decode(ok["png_b64"]) == png
    for bad_id, bad_name in (
        (rid, "../x.png"),
        (rid, "secret.txt"),
        (rid, "a/b.png"),
        ("..", "native-browser.png"),
        (rid, "fake.png"),
        (rid, "missing.png"),
    ):
        assert A.cmd_shot(lab, bad_id, bad_name)["result"] == "error", (bad_id, bad_name)
    (ev / "big.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * A.SHOT_MAX_BYTES)
    assert A.cmd_shot(lab, rid, "big.png")["result"] == "error"


def test_native_probe_link_shape_drops_one_time_query_parameters():
    import native_probe as NP

    assert (
        NP.url_shape("https://www.codebuddy.cn/login?state=abc&code=xyz#frag")
        == "https://www.codebuddy.cn/login"
    )
    assert NP.url_shape("not a url") == ""


# --- WorkBuddy 原生：扫码登录、登录态不留 ----------------------------------------
def test_workbuddy_login_link_must_be_https_on_the_registered_host():
    ok = "https://www.workbuddy.cn/login/?platform=workbuddy&state=x"
    assert D.login_link_ok(ok, A.WORKBUDDY_LOGIN_HOST)
    for bad in (
        "http://www.workbuddy.cn/login",
        "https://workbuddy.cn.evil.com/login",
        "https://evil.com/?u=workbuddy.cn",
        "file:///C:/x",
        "",
    ):
        assert not D.login_link_ok(bad, A.WORKBUDDY_LOGIN_HOST), bad
    assert not D.login_link_ok(ok, "")


def test_workbuddy_home_is_isolated_in_the_run_and_its_mcp_config_has_no_credentials(tmp_path):
    home = tmp_path / "run" / "work" / "wbhome"
    env = A._home_env(home)
    assert all(Path(v).is_relative_to(home) for v in env.values())
    f = A.workbuddy_isolated_config(home, ["py", "rec.py", "--", "py", "server.py"], {"X": "1"})
    assert f == home / ".workbuddy" / "mcp.json"
    cfg = json.loads(f.read_text(encoding="utf-8"))
    assert cfg["mcpServers"]["tavotto"]["command"] == "py"
    assert not re.search(r"token|secret|api[_-]?key|sk-|password", f.read_text(), re.I)
    assert "workbuddy-native" in A.DESKTOP_LIVE_LOGIN_MODES and set(
        A.DESKTOP_LIVE_LOGIN_MODES
    ) <= set(A.DESKTOP_LIVE_MODES)


def test_login_state_wipe_removes_the_run_home_and_edge_profile(tmp_path, monkeypatch):
    run_dir = tmp_path / "run"
    for d in ("wbhome/AppData/Roaming/WorkBuddy", "edge-login/Default"):
        (run_dir / "work" / d).mkdir(parents=True)
        (run_dir / "work" / d / "Cookies").write_text("session")
    monkeypatch.setattr(A, "_delete_credentials", lambda f: [])
    res = A.wipe_login_state(run_dir)
    assert res["wiped"] is True
    assert (
        not (run_dir / "work" / "wbhome").exists()
        and not (run_dir / "work" / "edge-login").exists()
    )
    # 登录态常驻（用户 2026-10-27）：收尾不碰 state\\workbuddy-home，也不删凭据管理器条目
    assert "persistent_login" in res and res["credentials_removed"] == []


def test_stale_login_dirs_from_killed_runs_are_swept(tmp_path):
    runs = tmp_path / "runs"
    for d in ("r1/work/wbhome/AppData", "r2/work/edge-login/Default"):
        (runs / d).mkdir(parents=True)
    (runs / "r1" / "evidence").mkdir()
    assert sorted(A.sweep_stale_login_dirs(runs)) == ["r1", "r2"]
    assert not (runs / "r1" / "work" / "wbhome").exists() and (runs / "r1" / "evidence").exists()


def test_workbuddy_login_home_is_persistent_under_state_and_sweep_logout_removes_it(
    tmp_path, monkeypatch
):
    lab = A.Lab(tmp_path / "lab")
    home = A.workbuddy_home(lab)
    assert home.parent == lab.state and not home.is_relative_to(lab.runs)
    (home / ".workbuddy").mkdir(parents=True)
    (home / ".workbuddy" / "session.json").write_text("token")
    lab.runs.mkdir(parents=True)
    monkeypatch.setattr(A, "_delete_credentials", lambda f: [])
    res = A.cmd_sweep(lab)
    assert home.exists() and "workbuddy_logout" not in res  # 不带开关不动常驻登录态
    res = A.cmd_sweep(lab, workbuddy_logout=True)
    assert not home.exists() and res["workbuddy_logout"]["home_removed"] is True
    assert res["result"] == "passed"


def test_sweep_logout_that_cannot_remove_the_home_is_not_reported_as_passed(tmp_path, monkeypatch):
    """撤销登录态是用户要的那件事：「家」删不掉（拒绝访问）就整次 error，不能报 passed、0 left（Codex #1448 P2）。"""
    lab = A.Lab(tmp_path / "lab")
    home = A.workbuddy_home(lab)
    (home / ".workbuddy").mkdir(parents=True)
    lab.runs.mkdir(parents=True)
    monkeypatch.setattr(A, "_delete_credentials", lambda f: [])
    monkeypatch.setattr(A, "_force_rmtree", lambda d, tokens: "PermissionError: [WinError 5]")
    res = A.cmd_sweep(lab, workbuddy_logout=True)
    assert home.exists() and res["result"] == "error"
    assert "NOT fully revoked" in res["summary"]
    monkeypatch.setattr(A, "_force_rmtree", lambda d, tokens: None)
    monkeypatch.setattr(A, "_delete_credentials", lambda f: ["WorkBuddy/session"])  # 凭据删完还在
    assert A.cmd_sweep(lab, workbuddy_logout=True)["result"] == "error"


def test_login_input_only_accepts_well_shaped_values_for_the_running_run(tmp_path):
    lab = A.Lab(tmp_path / "lab")
    rid = "20261027T000000Z-abcdef"
    (lab.runs / rid / "work").mkdir(parents=True)
    lab.state.mkdir(parents=True)
    assert A.cmd_login_input(lab, rid, "phone", "13800000000")["result"] == "error"  # 没有在跑
    lab.lock_path.write_text(json.dumps({"run_id": rid, "pid": 1}))
    for kind, bad in (("phone", "12345"), ("phone", "../x"), ("code", "12ab"), ("pin", "1234")):
        assert A.cmd_login_input(lab, rid, kind, bad)["result"] == "error", (kind, bad)
    ok = A.cmd_login_input(lab, rid, "code", " 123456\n")
    assert ok["result"] == "passed" and "123456" not in json.dumps(ok)  # 不回显
    assert (lab.runs / rid / "work" / "login-code.txt").read_text() == "123456"
    assert A.DESKTOP_LIVE["workbuddy-native-phone"].login == "phone"


def test_use_input_selector_rebuilds_every_js_that_walks_for_the_input(monkeypatch):
    # run 20261027T070525Z-bc2593：新加的 CLEAR_JS 没进重建名单，原生宿主还在找 VS Code 的输入框
    names = [
        n
        for n, v in vars(D).items()
        if n.endswith("_JS") and isinstance(v, str) and "function walk" in v
    ]
    assert "CLEAR_JS" in names
    for n in names:
        monkeypatch.setattr(D, n, getattr(D, n))
    monkeypatch.setattr(D, "_WALK", D._WALK)
    D.use_input_selector(D.NATIVE_INPUT_SELECTOR)
    for n in names:
        js = getattr(D, n)
        assert json.dumps(D.NATIVE_INPUT_SELECTOR) in js, n
        assert json.dumps(D.INPUT_SELECTOR) not in js, n


def test_workbuddy_config_trusts_only_the_tavotto_server_with_workbuddys_own_hash(tmp_path):
    # 期望值由 WorkBuddy 5.8.3 app.asar 里 computeTrustConfigHash 的原样 JS 在 node 里算出
    cmd = ["C:\\py\\python.exe", "-I", "C:\\r\\mcp_recorder.py", "--log", "x"]
    env = {"TAVOTTO_NO_TELEMETRY": "1", "TAVOTTO_MCP_ROOTS": "C:\\p"}
    want = "bb3649d452650514f027a7cc610f88cf40cbc3d4a43371365080e189f63fec14"
    assert A.workbuddy_trust_hash(cmd, env) == want
    approvals = tmp_path / ".workbuddy" / "mcp-approvals.json"
    approvals.parent.mkdir(parents=True)
    approvals.write_text(json.dumps({"old::other": 1}), encoding="utf-8")
    A.workbuddy_isolated_config(tmp_path, cmd, env)
    got = json.loads(approvals.read_text(encoding="utf-8"))
    assert set(got) == {"old::other", f"{want}::tavotto"}
    assert isinstance(got[f"{want}::tavotto"], int)


def test_account_model_modes_never_ask_for_our_key(monkeypatch):
    """WorkBuddy 用账户自带的模型：本机没录 DeepSeek key 也能跑（Codex #1448 P2）。两侧名单同一份。"""
    assert W.ACCOUNT_MODEL_MODES == A.DESKTOP_LIVE_ACCOUNT_MODEL_MODES
    assert set(W.ACCOUNT_MODEL_MODES) <= set(A.DESKTOP_LIVE_MODES)

    def no_secret(mode):
        raise AssertionError(f"{mode} 不该读 key")

    sent: dict = {}
    monkeypatch.setattr(W, "load_model_secret", no_secret)
    monkeypatch.setattr(
        W, "remote_json", lambda argv, stdin=None: sent.update(argv=argv, stdin=stdin) or (0, {})
    )
    monkeypatch.setattr(W, "show", lambda rc, out: rc)
    for mode in W.ACCOUNT_MODEL_MODES:
        assert W.main(["test", "desktop-live", "--mode", mode]) == 0
        assert sent["stdin"] is None and sent["argv"][-1] == mode


def test_claude_desktop_3p_config_talks_only_to_deepseek_and_allows_only_tavotto_tools(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "real-local"))
    policy: dict = {}
    monkeypatch.setattr(A, "claude3p_policy_write", lambda c: policy.update(c) or list(c))
    monkeypatch.setattr(A, "claude3p_policy_wipe", lambda k: {"wiped": True, "present": False})
    conf = {"base_url": "https://api.deepseek.com/anthropic", "api_key": "k" * 8, "model": "m1"}
    cmd = ["py.exe", "rec.py", "log", "--", "py.exe", "server.py"]
    res = A.claude3p_isolated_config(
        tmp_path / "home",
        {},
        cmd,
        {"TAVOTTO_MCP_ROOTS": "p"},
        conf,
        ["tavotto_health", "tavotto_export"],
    )
    written = res["files"]
    assert len(written) == 2  # run 家目录 + 真实 LOCALAPPDATA（跑完删）
    assert set(res["policy_written"]) == set(res["policy_expected"])
    for f in written:
        meta = json.loads((f.parent / "_meta.json").read_text(encoding="utf-8"))
        assert f.name == f"{meta['appliedId']}.json"
        c = json.loads(f.read_text(encoding="utf-8"))
        assert c["inferenceProvider"] == "gateway"
        assert c["inferenceGatewayBaseUrl"] == conf["base_url"]
        # 应用只收 claude 名字的路由；DeepSeek 把 claude-sonnet* 映射到 deepseek-flash，界面标出真实供应商
        assert c["inferenceModels"] == [
            {"name": "claude-sonnet-4-5", "labelOverride": "DeepSeek (m1)"}
        ]
        assert c["modelDiscoveryEnabled"] is False
        # 官方文档「Disabling all Anthropic-bound connections」的六条
        for k in (
            "disableEssentialTelemetry",
            "disableNonessentialTelemetry",
            "disableNonessentialServices",
            "disableAutoUpdates",
            "skipWebFetchPreflight",
        ):
            assert c[k] is True, k
        assert c["modelCatalogEnabled"] is False
        assert {"WebFetch", "Bash", "PowerShell", "Write", "Edit", "mcp__workspace__bash"} <= set(
            c["disabledBuiltinTools"]
        )
        assert c["chatAdvancedFileAnalysisEnabled"] is False
        assert c["coworkTabEnabled"] is False and c["isClaudeCodeForDesktopEnabled"] is False
        (srv,) = c["managedMcpServers"]
        assert srv["transport"] == "stdio" and [srv["command"], *srv["args"]] == cmd
        assert srv["toolPolicy"] == {"tavotto_health": "allow", "tavotto_export": "allow"}
    assert policy["inferenceProvider"] == "gateway"  # 同一份配置也进策略键（只在 Windows 上真写）
    swept = A.sweep_stale_ondisk_configs(tmp_path / "no-runs")
    assert swept == ["LOCALAPPDATA"]
    assert not list((tmp_path / "real-local" / "Claude-3p" / "configLibrary").glob("*.json"))


def test_uia_driver_reports_the_region_block_and_picks_the_lowest_wide_input():
    assert D.REGION_BLOCK_RE.search(
        "App unavailable\nUnfortunately, Claude is only available in certain regions"
    )
    assert not D.REGION_BLOCK_RE.search("How can I help you today?")
    rect = [0, 0, 1000, 800]
    nodes = [
        {"t": "ControlType.Edit", "f": True, "r": [10, 20, 600, 30]},  # 上半部的搜索框
        {"t": "ControlType.Edit", "f": True, "r": [100, 650, 120, 40]},  # 太窄
        {"t": "ControlType.Document", "f": True, "r": [100, 600, 700, 80]},
        {"t": "ControlType.Edit", "f": False, "r": [100, 700, 700, 40]},  # 不可聚焦
    ]
    assert D.uia_input(nodes, rect)["r"] == [100, 600, 700, 80]
    assert D.uia_input(nodes[:2], rect) is None


def test_uia_onboarding_clicks_only_whitelisted_buttons_never_sign_in():
    nodes = [
        {"t": "ControlType.Button", "n": "Or sign in with Claude.ai", "r": [1, 1, 50, 20]},
        {"t": "ControlType.Text", "n": "Continue", "r": [1, 1, 50, 20]},
        {"t": "ControlType.Button", "n": "Continue", "r": [10, 400, 200, 40]},
    ]
    assert D.uia_onboarding(nodes)["r"] == [10, 400, 200, 40]
    assert D.uia_onboarding(nodes[:2]) is None


def test_claude_desktop_pac_sends_only_the_download_host_through_dmit():
    import urllib.request

    pac = A.CLAUDE3P_PAC
    assert '"downloads.claude.ai"' in pac and f"127.0.0.1:{A.PROXY_PORTS['trojan']}" in pac
    assert pac.count("PROXY") == 1 and 'return "DIRECT"' in pac
    port = A.serve_pac(pac)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(f"http://127.0.0.1:{port}/proxy.pac", timeout=5) as r:
        assert r.read().decode() == pac


def test_claude3p_tool_uses_counts_only_tool_names(tmp_path):
    d = tmp_path / "AppData" / "Local" / "Claude-3p" / "local-agent-mode-sessions" / "x"
    d.mkdir(parents=True)
    (d / "t.jsonl").write_text(
        '{"type": "tool_use", "id": "a", "name": "mcp__tavotto__tavotto_health", "input": {}}\n'
        '{"type":"tool_use","id":"b","name":"PowerShell","input":{"command":"dir"}}\n'
        '{"type":"text","text":"name: nope"}\n',
        encoding="utf-8",
    )
    assert A.claude3p_tool_uses(tmp_path) == {"mcp__tavotto__tavotto_health": 1, "PowerShell": 1}


def test_claude_desktop_is_not_launched_unless_every_policy_value_was_written():
    # Codex #1450 P1：策略没写全时应用会以标准模式起来、先连 claude.ai
    src = (WINLAB / "agent.py").read_text(encoding="utf-8")
    body = src[src.index("cfg = claude3p_isolated_config(") :]
    check = body.index("if missing:")
    assert check < body.index("gui_env = dict(env, **_home_env(home))")
    assert '"environment_unavailable"' in body[check : check + 900]
    assert "app not launched" in body[check : check + 900]


# ----------------------------------------------------------------------------- desktop-connect（「接入 AI 编辑器」真机验收）
def _connect_ctx(tmp_path: Path, host_id: str) -> dict:
    home = tmp_path / "home"
    proj = tmp_path / "proj"
    proj.mkdir(parents=True)
    cli = tmp_path / "Tavotto" / "sidecar" / "tavotto-cli.exe"
    return {
        "host_id": host_id,
        "real_home": home,
        "host_home": tmp_path / "host-home",
        "proj": proj,
        "cli": cli,
        "targets": A.connect_targets(host_id, home),
        "host_targets": A.connect_targets(host_id, tmp_path / "host-home"),
    }


def _button_writes(ctx: dict, entry: dict | None = None) -> dict:
    """照 hostconnect 的做法写：每个目标文件只在服务器表里加 tavotto 一条（WorkBuddy 另记信任）。"""
    entry = entry or {
        "command": str(ctx["cli"]),
        "args": ["mcp"],
        "env": dict(A.CONNECT_EXPECTED_ENV[ctx["host_id"]]),
    }
    for f, path in ctx["targets"]:
        d = json.loads(f.read_text(encoding="utf-8"))
        A._servers(d, path, create=True)["tavotto"] = entry
        f.write_text(json.dumps(d), encoding="utf-8")
    if ctx["host_id"] == "workbuddy":
        cmd = [entry["command"], *entry["args"]]
        approvals = ctx["real_home"] / ".workbuddy" / "mcp-approvals.json"
        approvals.write_text(
            json.dumps({f"{A.workbuddy_trust_hash(cmd, entry['env'])}::tavotto": 1}),
            encoding="utf-8",
        )
    return entry


def test_connect_targets_are_where_the_live_cells_proved_the_hosts_read():
    home = Path("H")
    zc = A.connect_targets("zcode", home)
    assert [f for f, _ in zc] == [
        home / ".zcode" / "cli" / "config.json",
        home / ".zcode" / "workspace" / "default" / ".zcode" / "config.json",
    ]
    assert all(p == ("mcp", "servers") for _, p in zc)
    assert A.connect_targets("workbuddy", home) == [
        (home / ".workbuddy" / "mcp.json", ("mcpServers",))
    ]
    assert set(A.CONNECT_CELLS) <= set(A.DESKTOP_LIVE_MODES)
    assert A.TASKS["desktop-connect"].modes == tuple(A.CONNECT_CELLS)
    assert A.TASKS["desktop-connect"].accepts_package


def test_connect_judge_does_not_import_the_product_code():
    """判据是执行器自己的：agent.py 不 import hostconnect（拿被测代码当判据等于没判）。"""
    src = (WINLAB / "agent.py").read_text(encoding="utf-8")
    assert "hostconnect" not in re.sub(r"#.*|\"\"\"[\s\S]*?\"\"\"", "", src)


def test_tavotto_runs_with_the_real_user_profile():
    """改了 USERPROFILE，WebView2 就不开策略给的调试端口（Lab 实测）：Tavotto 的环境不许改用户目录。"""
    import connect_driver as C

    env = C.tavotto_env({"USERPROFILE": "C:\\Users\\lab", "PATH": "x"}, Path("W"))
    assert env["USERPROFILE"] == "C:\\Users\\lab" and "HOME" not in env
    assert env["TAVOTTO_DATA_DIR"] == str(Path("W") / "tavotto-data")
    # agent 问 hosts list 用同一个配置目录（hosts.json 在那里）
    assert A.tavotto_config_env({}, Path("W"))["TAVOTTO_CONFIG_DIR"] == env["TAVOTTO_CONFIG_DIR"]


@pytest.mark.parametrize("host_id", ["zcode", "workbuddy"])
def test_prepare_drops_a_stale_tavotto_entry_and_keeps_everything_else(tmp_path, host_id):
    ctx = _connect_ctx(tmp_path, host_id)
    f, path = ctx["targets"][0]
    f.parent.mkdir(parents=True)
    old = {"keep": 1}
    A._servers(old, path, create=True).update(tavotto={"command": "old"}, other={"command": "x"})
    f.write_text(json.dumps(old), encoding="utf-8")
    before = A.prepare_connect_targets(ctx["targets"])
    d = json.loads(f.read_text(encoding="utf-8"))
    box = A._servers(d, path)
    assert "tavotto" not in box and box["other"] == {"command": "x"} and A.CONNECT_DECOY in box
    assert d["keep"] == 1 and before[str(f)] == d
    for g, _ in ctx["targets"][1:]:
        assert g.is_file()


@pytest.mark.parametrize("host_id", ["zcode", "workbuddy"])
def test_connect_judge_accepts_exactly_what_the_button_should_write(tmp_path, host_id):
    ctx = _connect_ctx(tmp_path, host_id)
    ctx["before"] = A.prepare_connect_targets(ctx["targets"])
    entry = _button_writes(ctx)
    v = A.judge_connect_written(ctx)
    assert v["ok"], v["problems"]
    assert v["written"] == entry


@pytest.mark.parametrize(
    "mutate, problem",
    [
        (lambda e, c: e.update(args=["mcp", "--x"]), "args"),
        (lambda e, c: e.update(command=str(c["proj"] / "python.exe")), "command"),
        (lambda e, c: e["env"].update(EXTRA="1"), "env"),
        # 旧按钮的形状：写死一个文件夹，会把宿主锁在那一个项目里
        (lambda e, c: e.update(env={A.CONNECT_ROOTS_ENV: str(c["proj"])}), "env"),
    ],
)
def test_connect_judge_rejects_a_wrong_entry(tmp_path, mutate, problem):
    ctx = _connect_ctx(tmp_path, "zcode")
    ctx["before"] = A.prepare_connect_targets(ctx["targets"])
    entry = {
        "command": str(ctx["cli"]),
        "args": ["mcp"],
        "env": dict(A.CONNECT_EXPECTED_ENV["zcode"]),
    }
    mutate(entry, ctx)
    _button_writes(ctx, entry)
    v = A.judge_connect_written(ctx)
    assert not v["ok"] and any(problem in p for p in v["problems"]), v["problems"]


def test_connect_judge_rejects_touching_other_keys_or_a_missing_target(tmp_path):
    ctx = _connect_ctx(tmp_path, "zcode")
    ctx["before"] = A.prepare_connect_targets(ctx["targets"])
    _button_writes(ctx)
    f0, _ = ctx["targets"][0]
    d = json.loads(f0.read_text(encoding="utf-8"))
    d["mcp"]["servers"].pop(A.CONNECT_DECOY)
    f0.write_text(json.dumps(d), encoding="utf-8")
    ctx["targets"][1][0].unlink()
    problems = A.judge_connect_written(ctx)["problems"]
    assert any("other keys changed" in p for p in problems)
    assert any("missing" in p for p in problems)


def test_connect_judge_wants_the_workbuddy_trust_record(tmp_path):
    ctx = _connect_ctx(tmp_path, "workbuddy")
    ctx["before"] = A.prepare_connect_targets(ctx["targets"])
    _button_writes(ctx)
    (ctx["real_home"] / ".workbuddy" / "mcp-approvals.json").write_text("{}", encoding="utf-8")
    v = A.judge_connect_written(ctx)
    assert not v["ok"] and any("trust" in p for p in v["problems"])


@pytest.mark.parametrize("host_id", ["zcode", "workbuddy"])
def test_wrap_covers_both_homes_and_unwrap_gives_back_the_button_entry(tmp_path, host_id):
    ctx = _connect_ctx(tmp_path, host_id)
    ctx["before"] = A.prepare_connect_targets(ctx["targets"])
    entry = _button_writes(ctx)
    ctx["written"] = entry
    real = {str(f): f.read_text(encoding="utf-8") for f, _ in ctx["targets"]}
    for f, _ in ctx["host_targets"]:  # 宿主的家里原有的东西要留着
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"own": 1}), encoding="utf-8")
    wrapped_cmd = ["py.exe", "mcp_recorder.py", "rec.jsonl", "--", entry["command"], *entry["args"]]
    A.wrap_connected_entry(ctx, wrapped_cmd)
    for f, path in ctx["host_targets"]:
        d = json.loads(f.read_text(encoding="utf-8"))
        got = A._servers(d, path)["tavotto"]
        assert [got["command"], *got["args"]] == wrapped_cmd and got["env"] == entry["env"]
        assert d["own"] == 1
    approvals = ctx["host_home"] / ".workbuddy" / "mcp-approvals.json"
    if host_id == "workbuddy":
        assert ctx["wrapped_trust"] in json.loads(approvals.read_text(encoding="utf-8"))
    # 真实用户目录里那一条也包上了（ZCode 读的是它）；unwrap 之后一个字不差地换回按钮写的原样
    for f, path in ctx["targets"]:
        got = A._servers(json.loads(f.read_text(encoding="utf-8")), path)["tavotto"]
        assert [got["command"], *got["args"]] == wrapped_cmd
    A.unwrap_connected_entry(ctx)
    assert {str(f): json.loads(f.read_text(encoding="utf-8")) for f, _ in ctx["targets"]} == {
        k: json.loads(v) for k, v in real.items()
    }
    assert A.judge_connect_written(ctx)["ok"]
    for f, path in ctx["host_targets"]:
        assert "tavotto" not in (A._servers(json.loads(f.read_text(encoding="utf-8")), path) or {})
    if host_id == "workbuddy":
        assert json.loads(approvals.read_text(encoding="utf-8")) == {}


@pytest.mark.parametrize("host_id", ["zcode", "workbuddy"])
def test_restore_puts_the_real_home_back_without_tavotto(tmp_path, host_id):
    ctx = _connect_ctx(tmp_path, host_id)
    f0, path0 = ctx["targets"][0]
    f0.parent.mkdir(parents=True)
    orig = {"keep": True}
    A._servers(orig, path0, create=True)["tavotto"] = {"command": "left-over-from-a-debug-run"}
    f0.write_text(json.dumps(orig), encoding="utf-8")
    A.snapshot_real_targets(ctx)
    ctx["before"] = A.prepare_connect_targets(ctx["targets"])
    _button_writes(ctx)
    (f0.parent / f"{f0.name}.tavotto-backup-20261028-120000").write_text("{}", encoding="utf-8")
    out = A.restore_real_targets(ctx)
    d = json.loads(f0.read_text(encoding="utf-8"))
    assert d["keep"] is True and A._servers(d, path0) == {}
    assert not list(f0.parent.glob("*.tavotto-backup-*"))
    for f, _ in ctx["targets"][1:]:
        assert not f.exists()  # 跑前没有的文件跑完也没有
    if host_id == "workbuddy":
        assert not (ctx["real_home"] / ".workbuddy" / "mcp-approvals.json").exists()
    assert out["restored"]


def test_restore_removes_the_dirs_it_had_to_create(tmp_path):
    ctx = _connect_ctx(tmp_path, "workbuddy")
    ctx["real_home"].mkdir()
    A.snapshot_real_targets(ctx)
    ctx["before"] = A.prepare_connect_targets(ctx["targets"])
    _button_writes(ctx)
    A.restore_real_targets(ctx)
    assert not (ctx["real_home"] / ".workbuddy").exists()


def test_disconnect_judge_wants_the_files_back_as_before(tmp_path):
    ctx = _connect_ctx(tmp_path, "zcode")
    ctx["before"] = A.prepare_connect_targets(ctx["targets"])
    _button_writes(ctx)
    assert A.judge_disconnected(ctx)  # 还有 tavotto：不算断开
    for f, path in ctx["targets"]:
        d = json.loads(f.read_text(encoding="utf-8"))
        A._servers(d, path).pop("tavotto")
        f.write_text(json.dumps(d), encoding="utf-8")
    assert A.judge_disconnected(ctx) == []
    f0, path = ctx["targets"][0]
    d = json.loads(f0.read_text(encoding="utf-8"))
    A._servers(d, path).pop(A.CONNECT_DECOY)  # 断开把旁人的条目也删了
    f0.write_text(json.dumps(d), encoding="utf-8")
    assert A.judge_disconnected(ctx) == [f"{f0.name}: differs from before connect"]


def test_connect_driver_row_settles_only_on_a_final_state():
    import connect_driver as C

    busy = {"present": True, "connected": False, "button": {"text": "…", "disabled": True}}
    assert not C.settled(busy, "connect", 999) and not C.settled(busy, "disconnect")
    assert C.settled({"present": True, "connected": True, "button": None}, "connect")
    retry = {"present": True, "connected": False, "button": {"text": "重试", "disabled": False}}
    # 接好了、列表还没刷新回来时按钮也是可点的：过了宽限才当失败落定
    assert not C.settled(retry, "connect", C.CONNECT_REFRESH_GRACE_S - 1)
    assert C.settled(retry, "connect", C.CONNECT_REFRESH_GRACE_S)
    assert not C.settled({"present": True, "connected": True, "button": None}, "disconnect")
    assert C.settled(retry, "disconnect")
    assert not C.settled({"present": False}, "connect")


def test_connect_driver_is_deployed_with_the_agent():
    src = (WINLAB / "winlab.py").read_text(encoding="utf-8")
    deploy = src[src.index("def admin_deploy_agent") :]
    assert 'HERE / "connect_driver.py"' in deploy[: deploy.index("cmdf,")]


def test_scrub_skips_a_file_it_cannot_read_and_says_so(tmp_path, monkeypatch):
    (tmp_path / "a.log").write_text("k=SECRET-123", encoding="utf-8")
    locked = tmp_path / "Setup.exe"
    locked.write_bytes(b"x")
    real = Path.read_bytes

    def read_bytes(self):
        if self == locked:
            raise OSError(22, "Invalid argument")
        return real(self)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    assert A._scrub(tmp_path, "SECRET-123") == ["Setup.exe"]
    assert (tmp_path / "a.log").read_text(encoding="utf-8") == "k=<redacted>"


def test_scrub_with_the_no_key_placeholder_touches_nothing(tmp_path):
    """用账户自带模型的格没有 key，占位是 "\\0"：抹它不能动任何文件（二进制文件里到处是 NUL）。"""
    db = tmp_path / "ai_history.sqlite"
    blob = b"SQLite format 3\x00\x00\x10\x00" + bytes(64)
    db.write_bytes(blob)
    assert A._scrub(tmp_path, A.key_placeholder({})) == []
    assert db.read_bytes() == blob


def test_pick_fresh_tavotto_never_takes_an_old_install_for_the_package():
    """Codex #1473 P1：新包装失败时不许拿残留的旧正式版 / beta 顶替被测版本。"""
    old = {"DisplayName": "Tavotto", "DisplayVersion": "0.18.0", "InstallLocation": "C:\\T"}
    beta = {
        "DisplayName": "Tavotto beta",
        "DisplayVersion": "0.19.0-beta.4",
        "InstallLocation": "C:\\B",
    }
    new = {"DisplayName": "Tavotto", "DisplayVersion": "0.19.0", "InstallLocation": "C:\\T"}
    pkg = "Tavotto-0.19.0-Windows-Setup.exe"
    # 装失败：卸载项还是旧的那两条
    assert A.pick_fresh_tavotto([old, beta], {"C:\\T", "C:\\B"}, pkg) is None
    # 装上了（覆盖在旧位置上，位置没变）：按版本认出来
    assert A.pick_fresh_tavotto([beta, new], {"C:\\T", "C:\\B"}, pkg) is new
    # beta 的包名带 -beta.N：认 beta 那一份不行（DisplayName 不是 Tavotto）
    assert A.pick_fresh_tavotto([beta], set(), "Tavotto-0.19.0-beta.4-Windows-Setup.exe") is None
    # 包名读不出版本：只认新出现的位置
    fresh = {"DisplayName": "Tavotto", "DisplayVersion": "x", "InstallLocation": "C:\\N"}
    assert A.pick_fresh_tavotto([old, fresh], {"C:\\T"}, "custom.exe") is fresh
    assert A.pick_fresh_tavotto([old], {"C:\\T"}, "custom.exe") is None


def test_connect_install_fails_closed_on_a_bad_installer_exit(monkeypatch, tmp_path):
    old = {"DisplayName": "Tavotto", "DisplayVersion": "0.19.0", "InstallLocation": str(tmp_path)}
    (tmp_path / "Tavotto.exe").write_bytes(b"")
    monkeypatch.setattr(A, "uninstall_all", lambda: False)
    monkeypatch.setattr(A, "_hkcu_installs", lambda: [old])

    class P:
        returncode = 1

    monkeypatch.setattr(A.subprocess, "run", lambda *a, **k: P())
    ctx, early = A.install_tavotto_for_connect(tmp_path / "Tavotto-0.19.0-Windows-Setup.exe", {})
    assert ctx is None and early["result"] == "error"


def _fake_uninstall(tmp_path, monkeypatch, polls_until_unregistered: int | None):
    """NSIS 的顺序：uninstall.exe 先没，卸载登记过一会儿才没（None = 一直在）。"""
    exe = tmp_path / "uninstall.exe"
    exe.write_bytes(b"")
    entry = {"DisplayName": "Tavotto", "InstallLocation": str(tmp_path)}
    polls = []

    def installs():
        if exe.exists() or polls_until_unregistered is None:
            return [entry]
        polls.append(1)
        return [entry] if len(polls) <= polls_until_unregistered else []

    sleeps = []
    monkeypatch.setattr(A, "_hkcu_installs", installs)
    monkeypatch.setattr(A.subprocess, "run", lambda *a, **k: exe.unlink())
    monkeypatch.setattr(A.time, "sleep", sleeps.append)
    return sleeps


def test_uninstall_all_waits_for_the_registration_not_only_the_uninstaller(tmp_path, monkeypatch):
    sleeps = _fake_uninstall(tmp_path, monkeypatch, 5)
    assert A.uninstall_all() is True
    assert len(sleeps) == 5


def test_uninstall_all_gives_up_after_a_bound_and_says_so(tmp_path, monkeypatch):
    sleeps = _fake_uninstall(tmp_path, monkeypatch, None)
    assert A.uninstall_all() is False
    assert len(sleeps) == A.UNINSTALL_WAIT_POLLS


@pytest.mark.parametrize("clean", [True, False])
def test_a_task_that_leaves_the_install_behind_says_so(tmp_path, monkeypatch, clean):
    lab = A.Lab(tmp_path)
    py = lab.venv_python()
    py.parent.mkdir(parents=True)
    py.write_text("", encoding="utf-8")
    monkeypatch.setattr(A, "package_path", lambda lab, name: (tmp_path / "s.exe", None))
    monkeypatch.setattr(A, "ensure_msedgedriver", lambda lab, env: (tmp_path / "d.exe", "1.2.3.4"))
    monkeypatch.setattr(A, "uninstall_all", lambda: clean)
    monkeypatch.setattr(A, "_hkcu_installs", lambda: [{"DisplayName": "Tavotto Beta"}])
    monkeypatch.setattr(
        A, "install_package", lambda s: {"ok": True, "shell": str(tmp_path / "Tavotto.exe")}
    )
    monkeypatch.setattr(A, "webview2_policy_ok", lambda shell: True)
    monkeypatch.setattr(
        A, "run_in_gui", lambda *a, **k: {"gui": "ran", "exit_code": 0, "session_id": 0}
    )
    out = A.run_desktop_window_task(lab, RUN, tmp_path, {}, "x.exe")
    assert ("清理失败" in out["summary"]) is not clean
    assert out.get("uninstall_left") == (None if clean else ["Tavotto Beta"])


@pytest.mark.parametrize(
    ("exe", "want"),
    [
        (r"C:\a\Tavotto\Tavotto.exe", "com.tavotto.tavotto"),
        (r"C:\a\Tavotto Beta\Tavotto Beta.exe", "com.tavotto.tavotto.beta"),
        (r"C:\a\tavotto beta.EXE", "com.tavotto.tavotto.beta"),
    ],
)
def test_desktop_window_dirs_follow_the_shell_under_test(monkeypatch, exe, want):
    monkeypatch.syspath_prepend(str(ROOT / "tests" / "desktop_windows"))
    import _identity

    monkeypatch.setenv("TAVOTTO_DESKTOP_EXE", exe)
    assert _identity.bundle_id() == want
    # 两个调用点都走这一个函数，不再写死目录名
    for name in ("conftest.py", "test_page_failure.py"):
        src = (ROOT / "tests" / "desktop_windows" / name).read_text(encoding="utf-8")
        assert "bundle_id()" in src and '"com.tavotto.tavotto"' not in src, name


# --------------------------------------------------------------------------- 页面截图
def test_page_shot_pages_are_a_closed_set_of_repo_files():
    for name, rel in A.SHOT_PAGES.items():
        assert re.fullmatch(r"[a-z0-9][a-z0-9-]*", name), name
        assert rel.startswith("tests/winlab_pages/") and (ROOT / rel).is_file(), rel
    task = A.TASKS["page-shot"]
    assert task.modes == tuple(A.SHOT_PAGES) and task.networks == ("direct",)
    assert A.validate_test_args(task, [], None, "direct", mode="glance-fonts") is None
    assert "does not accept --mode" in A.validate_test_args(
        task, [], None, "direct", mode="../../Windows/win.ini"
    )


def test_glance_page_first_stack_is_the_product_ui_font_stack():
    """登记页 A 行要画的就是产品界面字体栈；index.css 改了栈而页面没跟，截图就证明了别的东西。"""
    css = (ROOT / "web" / "src" / "index.css").read_text(encoding="utf-8")
    sans = " ".join(re.search(r"--font-sans:\s*(.*?);", css, re.S).group(1).split())
    page = (ROOT / A.SHOT_PAGES["glance-fonts"]).read_text(encoding="utf-8")
    sections = re.findall(r"<section>(.*?)</section>", page, re.S)
    assert sections
    for sec in sections:
        # 画字的是 SVG 上的 font-family，`<code>` 只是说明：每张 SVG 都要与本节写出来的栈逐字相同
        label = re.search(r"<code data-stack>(.*?)</code>", sec).group(1)
        drawn = re.findall(r'<svg [^>]*style="font-family: ([^"]*)"', sec)
        assert len(drawn) == 2 and all(d == label for d in drawn), (label, drawn)
    assert re.search(r"<code data-stack>(.*?)</code>", sections[0]).group(1) == sans


@pytest.mark.parametrize(
    ("token", "apple_cjk", "windows_cjk"),
    [
        ("--font-sans", "PingFang SC", "Microsoft YaHei"),
        ("--font-sans-sc", "PingFang SC", "Microsoft YaHei"),
        ("--font-sans-tc", "PingFang TC", "Microsoft JhengHei UI"),
        ("--font-sans-ja", "Hiragino Sans", "Yu Gothic UI"),
        ("--font-sans-ko", "Apple SD Gothic Neo", "Malgun Gothic"),
    ],
)
def test_ui_font_stacks_put_segoe_right_after_apple_system(token, apple_cjk, windows_cjk):
    """Windows 上英文与数字走 Segoe UI（中日韩字体自带西文，排它们前面才轮得到），Mac 仍先命中苹果字体。"""
    css = (ROOT / "web" / "src" / "index.css").read_text(encoding="utf-8")
    stack = re.search(re.escape(token) + r":\s*([^;]*-apple-system[^;]*);", css).group(1)
    names = [n.strip().strip("'") for n in stack.split(",")]
    assert names[:3] == ["-apple-system", "Segoe UI", "BlinkMacSystemFont"], names
    assert names.index(apple_cjk) < names.index(windows_cjk), names


def test_find_edge_only_looks_in_program_files(tmp_path):
    assert A.find_edge({"PROGRAMFILES": str(tmp_path)}) is None
    exe = tmp_path / "Microsoft" / "Edge" / "Application" / "msedge.exe"
    exe.parent.mkdir(parents=True)
    exe.write_text("")
    assert A.find_edge({"ProgramFiles(x86)": str(tmp_path)}) == exe
    assert A.find_edge({"PATH": str(tmp_path), "LOCALAPPDATA": str(tmp_path)}) is None


def test_page_shot_without_edge_is_environment_unavailable_not_passed(tmp_path):
    lab = A.Lab(tmp_path)
    rel = A.SHOT_PAGES["glance-fonts"]
    (lab.repo / rel).parent.mkdir(parents=True)
    (lab.repo / rel).write_text("<html></html>")
    run_dir = lab.runs / RUN
    (run_dir / "evidence").mkdir(parents=True)
    rep = A.run_page_shot_task(
        lab, run_dir, {"PROGRAMFILES": str(tmp_path / "none")}, "glance-fonts"
    )
    assert rep["result"] == "environment_unavailable"
    assert A.run_page_shot_task(lab, run_dir, {}, "nope")["result"] == "error"


def test_page_shot_without_a_png_is_not_passed(tmp_path, monkeypatch):
    """Edge 正常退出但没写出 PNG（或写出的不是 PNG）不算截到了。"""
    lab = A.Lab(tmp_path)
    rel = A.SHOT_PAGES["glance-fonts"]
    (lab.repo / rel).parent.mkdir(parents=True)
    (lab.repo / rel).write_text("<html></html>")
    run_dir = lab.runs / RUN
    (run_dir / "evidence").mkdir(parents=True)
    monkeypatch.setattr(A, "find_edge", lambda env: tmp_path / "msedge.exe")
    seen = {}

    def fake(argv, cwd, env, prefix, timeout, stdin_data=None):
        seen["argv"] = argv
        shot = next(a for a in argv if a.startswith("--screenshot="))[len("--screenshot=") :]
        Path(shot).write_bytes(seen.get("bytes", b"not a png"))
        return {"exit_code": 0, "timed_out": False, "duration_s": 0.1}

    monkeypatch.setattr(A, "_run_logged", fake)
    assert A.run_page_shot_task(lab, run_dir, {}, "glance-fonts")["result"] == "error"
    seen["bytes"] = b"\x89PNG\r\n\x1a\n" + b"0" * 16
    rep = A.run_page_shot_task(lab, run_dir, {}, "glance-fonts")
    assert rep["result"] == "passed" and rep["shot"] == "page.png"
    assert seen["argv"][-1] == (lab.repo / rel).resolve().as_uri()
    assert "--headless=new" in seen["argv"]


# --------------------------------------------------------------------------- 应用截图（app-shot）
APP_SHOT_DIR = ROOT / "tests" / "winlab_app"


def _app_shot_driver():
    """驱动随被验提交走、不在执行器目录里：按文件路径导入（不加载 CDP 客户端，那是 `load_desktop_driver` 才做的）。"""
    import importlib.util

    spec = importlib.util.spec_from_file_location("winlab_app_shot", APP_SHOT_DIR / "app_shot.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_app_shot_task_is_registered_and_its_scenarios_match_the_driver():
    """场景名只有两处登记（执行器的闭集与驱动的 SCENARIOS），逐项对拍：少一处就是一个跑不起来或没人能选的场景。"""
    task = A.TASKS["app-shot"]
    drv = _app_shot_driver()
    assert A.APP_SHOT_SCENARIOS == tuple(drv.SCENARIOS)
    assert task.modes == ("all", "quick-layout", *A.APP_SHOT_SCENARIOS)
    assert task.networks == ("direct",)
    assert not (task.accepts_tests or task.accepts_shard or task.needs_model_conf)
    assert task.accepts_package and task.package_optional  # 只有一键排版场景要组件包
    # `all` 不含要组件的场景：别的界面改动跑 all 不该因为没送组件包而降成 skipped
    assert drv.GROUPS["all"] == list(A.APP_SHOT_BASE_SCENARIOS)
    assert drv.GROUPS["quick-layout"] == list(A.APP_SHOT_PRO_SCENARIOS)
    for name in A.APP_SHOT_SCENARIOS:
        assert A.validate_test_args(task, [], None, "direct", mode=name) is None
        assert re.fullmatch(r"[a-z0-9][a-z0-9-]*", name)
    for bad in ("../../x", "http://example.com", "data-page;whoami", "C:/x"):
        assert "does not accept --mode" in A.validate_test_args(task, [], None, "direct", mode=bad)
    assert A.validate_test_args(task, ["tests/test_x.py"], None, "direct", mode="all")
    assert A.validate_test_args(task, [], None, "trojan", mode="all")
    assert (ROOT / A.APP_SHOT_DRIVER).is_file()


def test_app_shot_shot_names_fit_the_fetch_contract_and_are_unique():
    """每张图要能被 `winlab.py shot --name` 取回：名字符合 SHOT_NAME_RE，且整个证据目录里同名文件只有一个（取回按名字 rglob）。"""
    drv = _app_shot_driver()
    names: list[str] = []
    for sid in drv.SCENARIOS:
        steps = ("canvas", "panel", "recheck", "applied", "undone")
        ql = [f"{zoom}-{step}" for zoom, *_ in drv.ZOOMS for step in steps]
        for stem in ("", "display", "failed", *(ql if drv.SCENARIOS[sid].sample else ())):
            for theme in drv.THEMES:
                names.append(f"{sid}-{stem}-{theme}.png" if stem else f"{sid}-{theme}.png")
    assert len(names) == len(set(names))
    assert all(A.SHOT_NAME_RE.fullmatch(n) for n in names), [
        n for n in names if not A.SHOT_NAME_RE.fullmatch(n)
    ]


def test_app_shot_fixtures_are_hand_written_synthetic_tables():
    import csv

    drv = _app_shot_driver()
    for scn in drv.SCENARIOS.values():
        assert (APP_SHOT_DIR / scn.fixture).is_dir(), scn.id
    rank = list(
        csv.DictReader(
            (APP_SHOT_DIR / "ranking-dots" / "species_scores.csv").open(encoding="utf-8")
        )
    )
    names = [r["name"] for r in rank]
    assert len(names) == 97 and len(set(names)) == 97
    assert not any(
        re.search(r"\d", n) for n in names
    )  # 带数字的名字会被认成序号列（x_serial_like），那就不是排序点图了
    assert all(float(r["value"]) > 0 for r in rank)
    plain = list(
        csv.DictReader((APP_SHOT_DIR / "data-page" / "growth_signal.csv").open(encoding="utf-8"))
    )
    assert {r["group"] for r in plain} == {"Control", "Treated"} and len(plain) == 16
    # 夹具目录里只放这些合成表：不许混进脚本 / 二进制 / 别的东西
    for d in (APP_SHOT_DIR / "ranking-dots", APP_SHOT_DIR / "data-page"):
        assert sorted(p.suffix for p in d.iterdir()) == [".csv"], d


def test_app_shot_quick_layout_samples_are_generated_not_committed_data():
    import importlib.util

    drv = _app_shot_driver()
    fixture = APP_SHOT_DIR / "quick-layout"
    assert sorted(p.name for p in fixture.iterdir() if p.name != "__pycache__") == ["figures.py"]
    spec = importlib.util.spec_from_file_location("winlab_ql_figures", fixture / "figures.py")
    figures = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(figures)
    samples = [sc.sample for sc in drv.SCENARIOS.values() if sc.sample]
    assert samples == list(figures.SETS) == ["photo", "colorbar", "rotated", "similar"]


@pytest.mark.parametrize("component", [None, "empty"])
def test_app_shot_quick_layout_without_a_component_is_unavailable_not_passed(tmp_path, component):
    drv = _app_shot_driver()
    given = drv.Component() if component else None
    rep = drv.run_scenario(
        drv.SCENARIOS["ql-photo"], ROOT, Path("x"), tmp_path, tmp_path / "w", None, given
    )
    assert rep["status"] == "unavailable" and "组件" in rep["reason"] and rep["shots"] == []
    assert A.app_shot_result([rep], tmp_path)[0] == "skipped"
    assert not (tmp_path / "w").exists()  # 连引擎与项目都没起


def _staged_pro_package(where: Path) -> Path:
    where.mkdir(parents=True)
    name = "tavotto-pro-0.0.1-windows-x64.zip"
    (where / name).write_bytes(b"zip")
    (where / f"{name}.sha256").write_text(hashlib.sha256(b"zip").hexdigest(), encoding="utf-8")
    (where / f"{name}.release.json").write_text(
        '{"payload": "", "sig": "", "kid": "pro-test"}', encoding="utf-8"
    )
    (where / "pro-test-release.pub").write_text("cHVi", encoding="utf-8")
    (where / "pro-test-license.json").write_text(
        json.dumps({"token_file": {"v": 1}, "device_seed": "AAAA"}), encoding="utf-8"
    )
    return where / name


@pytest.mark.parametrize("status,ok", [("installed", True), ("unlicensed", False)])
def test_app_shot_installs_the_component_the_way_pro_smoke_does(tmp_path, monkeypatch, status, ok):
    drv = _app_shot_driver()
    package = _staged_pro_package(tmp_path / "packages")
    seen: dict = {}

    def fake_run(argv, **kw):
        seen.update(argv=argv, env=kw["env"])
        return subprocess.CompletedProcess(argv, 0, json.dumps({"status": status}), "")

    monkeypatch.setattr(drv.subprocess, "run", fake_run)
    monkeypatch.setattr(sys, "path", list(sys.path))
    work = tmp_path / "work"

    def call():
        return drv.install_component(drv.Component(package=package), ROOT, work, {"A": "1"})

    if not ok:
        with pytest.raises(drv.StepFailed):
            call()
        return
    extra, server = call()
    server.shutdown()
    server.server_close()
    assert "check_for_update" in seen["argv"][-1]
    assert extra["TAVOTTO_LICENSE_ENDPOINT"].startswith("http://127.0.0.1:")
    assert extra["TAVOTTO_PRO_TEST_RELEASE_PUBKEY"] == "cHVi"
    assert seen["env"]["A"] == "1" and seen["env"]["TAVOTTO_DIAG_DEV_LOOPBACK"] == "1"
    assert (work / "data" / "license" / "device.key").is_file()


def test_app_shot_package_is_only_for_quick_layout_modes(tmp_path, monkeypatch):
    task = A.TASKS["app-shot"]
    name = "tavotto-pro-1.0.3-windows-x64.zip"

    def check(mode, **kw):
        return A.validate_test_args(task, [], None, "direct", mode=mode, **kw)

    assert check("quick-layout") is None and check("quick-layout", package=name) is None
    assert check("ql-photo", package=name) is None
    assert "only with --mode" in check("all", package=name)
    assert "only with --mode" in check(None, package=name)
    assert "bad package name" in check("quick-layout", package="x.exe")
    assert "does not accept --from" in check("quick-layout", package=name, frm=name)

    # 组件包没送到 / 旁边的文件不齐 = 环境不可用；送齐了才把路径交给驱动
    monkeypatch.setattr(A, "find_edge", lambda env: tmp_path / "msedge.exe")
    lab, run_dir = _app_shot_lab(tmp_path / "a", dist=True)
    rep = A.run_app_shot_task(lab, run_dir, {}, "quick-layout", name)
    assert rep["result"] == "environment_unavailable"
    staged = _staged_pro_package(lab.cache / "packages")
    calls: list[list[str]] = []

    def fake(argv, cwd, env, prefix, timeout, stdin_data=None):
        calls.append(argv)
        Path(f"{prefix}.stdout.log").write_text('{"scenarios": []}', encoding="utf-8")
        return {"exit_code": 0, "timed_out": False, "duration_s": 0.1}

    monkeypatch.setattr(A, "_run_logged", fake)
    A.run_app_shot_task(lab, run_dir, {}, "quick-layout", staged.name)
    assert calls[-1][calls[-1].index("--pro-package") + 1] == str(staged)
    calls.clear()
    A.run_app_shot_task(lab, run_dir, {}, "data-page")
    assert "--pro-package" not in calls[-1]


def test_app_shot_driver_config_keeps_every_outward_path_shut():
    drv = _app_shot_driver()
    scn = drv.SCENARIOS
    base = {"PATH": "x"}
    work = Path("/nonexistent-winlab-test")  # engine_env 会建目录：用 tmp 见下
    del work

    import tempfile

    with tempfile.TemporaryDirectory() as td:
        w = Path(td)
        for sid, sc in scn.items():
            env = drv.engine_env(base, w / sid, 5089, 5090, sc)
            assert env["TAVOTTO_NO_TELEMETRY"] == "1" and env["TAVOTTO_NO_JOURNAL_SYNC"] == "1"
            assert env["TAVOTTO_NO_CONTACT"] == "1"
            assert env["TAVOTTO_DATA_DIR"].startswith(td) and env["TAVOTTO_CONFIG_DIR"].startswith(
                td
            )
            assert env["HOME"].startswith(td) and env["USERPROFILE"].startswith(td)
            cfg = drv.engine_config(sc, 5090)
            assert cfg["updates"] == {"auto_check": False}
            assert cfg["ai"]["data_figure"]["enabled"] is True
            if sc.feedback:
                assert env["TAVOTTO_NO_DIAG_UPLOAD"] == "0"
                assert env["TAVOTTO_DIAG_ENDPOINT"] == "https://127.0.0.1:5090"  # 只能是回环
                assert cfg["ai"]["data_figure"]["feedback"] is True
            else:
                assert env["TAVOTTO_NO_DIAG_UPLOAD"] == "1"
                assert "feedback" not in cfg["ai"]["data_figure"]
            assert ("providers" in cfg["ai"]) == sc.ai_connection
    # 假连接：只有 data-ai-menu 有；地址是回环、Key 是明显的假值
    conn = drv.fake_connection(5090)
    assert conn["base_url"] == "http://127.0.0.1:5090" and "NOT-A-REAL-KEY" in conn["api_key"]
    assert [sid for sid, sc in scn.items() if sc.ai_connection] == ["data-ai-menu"]
    assert [sid for sid, sc in scn.items() if sc.feedback] == ["feedback-dialog"]


def test_app_shot_fake_connection_is_a_usable_builtin_connection_pointing_at_loopback():
    """菜单要出现，产品必须把这条记录当「内置执行器能直接用的连接」；它的地址必须过产品自己的地址合规（只许 https 或本机回环）。"""
    sys.path.insert(0, str(ROOT / "src"))
    from tavotto.engine import ai_providers

    drv = _app_shot_driver()
    rec = ai_providers._clean(drv.fake_connection(5090))
    assert ai_providers.check_base_url(rec["base_url"]) is None
    conn = ai_providers.builtin_conn(rec)
    assert conn is not None and conn["base_url"].startswith("http://127.0.0.1:")


def test_app_shot_dead_port_counts_whoever_connects_and_stays_silent():
    import socket

    drv = _app_shot_driver()
    dead = drv.DeadPort()
    try:
        assert dead.connections() == 0
        with socket.create_connection(("127.0.0.1", dead.port), timeout=5):
            deadline = __import__("time").monotonic() + 5
            while dead.connections() == 0 and __import__("time").monotonic() < deadline:
                pass
        assert dead.connections() == 1
    finally:
        dead.close()


def test_app_shot_ranking_scenario_is_unavailable_when_the_commit_lacks_the_feature(tmp_path):
    drv = _app_shot_driver()
    sc = drv.SCENARIOS["data-ranking-dots"]
    recipe = tmp_path / "src" / "tavotto" / "engine" / "ai_data_recipe.py"
    assert "ranking_dots" in sc.requires(tmp_path)  # 没有文件：不可用，且写明缺什么
    recipe.parent.mkdir(parents=True)
    recipe.write_text("X = 1\n", encoding="utf-8")
    assert "ranking_dots" in sc.requires(tmp_path)
    recipe.write_text("RECIPES = ['ranking_dots']\n", encoding="utf-8")
    assert sc.requires(tmp_path) is None
    rep = drv.run_scenario(
        sc, tmp_path / "no-feature", Path("unused"), tmp_path, tmp_path / "w", None
    )
    assert rep["status"] == "unavailable" and rep["shots"] == []


def test_app_shot_closes_the_browser_when_the_debug_port_never_comes_up(tmp_path, monkeypatch):
    drv = _app_shot_driver()
    killed = []

    class FakeProc:
        def poll(self):
            return None if not killed else 0

        def terminate(self):
            killed.append("terminate")

        def wait(self, timeout=None):
            return 0

        def kill(self):
            killed.append("kill")

    monkeypatch.setattr(drv.subprocess, "Popen", lambda *a, **k: FakeProc())

    class FakeD:
        @staticmethod
        def connect_cdp(port, timeout):
            return None

    with pytest.raises(drv.StepFailed):
        drv.Shooter(drv.SCENARIOS["data-page"], 5089, Path("msedge.exe"), tmp_path, tmp_path, FakeD)
    assert killed == ["terminate"]


@pytest.mark.parametrize(
    "scenarios,expect",
    [
        ([], "error"),
        ([{"id": "a", "status": "captured", "shots": [{"name": "a-light.png"}]}], "passed"),
        (
            [
                {"id": "a", "status": "captured", "shots": [{"name": "a-light.png"}]},
                {"id": "b", "status": "unavailable", "reason": "没有这个功能", "shots": []},
            ],
            "skipped",
        ),
        (
            [
                {"id": "a", "status": "unavailable", "reason": "x", "shots": []},
                {"id": "b", "status": "failed", "reason": "停在第 2 步", "shots": []},
            ],
            "failed",
        ),
        ([{"id": "a", "status": "captured", "shots": []}], "failed"),  # 说截到了却没有图
        (
            [{"id": "a", "status": "captured", "shots": [{"name": "gone.png"}]}],
            "failed",
        ),  # 图不在盘上
    ],
)
def test_app_shot_result_only_passes_when_every_scenario_really_has_its_pngs(
    tmp_path, scenarios, expect
):
    (tmp_path / "a-light.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 8)
    assert A.app_shot_result(scenarios, tmp_path)[0] == expect


def test_app_shot_result_rejects_a_file_that_is_not_a_png(tmp_path):
    (tmp_path / "a-light.png").write_bytes(b"not a png")
    rep = [{"id": "a", "status": "captured", "shots": [{"name": "a-light.png"}]}]
    assert A.app_shot_result(rep, tmp_path)[0] == "failed"


def _app_shot_lab(tmp_path, *, driver=True, dist=False):
    lab = A.Lab(tmp_path)
    if driver:
        (lab.repo / A.APP_SHOT_DRIVER).parent.mkdir(parents=True, exist_ok=True)
        (lab.repo / A.APP_SHOT_DRIVER).write_text("# driver", encoding="utf-8")
    (lab.repo / "web").mkdir(parents=True, exist_ok=True)
    (lab.repo / "web" / "package.json").write_text("{}", encoding="utf-8")
    if dist:
        (lab.repo / "web" / "dist").mkdir(parents=True)
        (lab.repo / "web" / "dist" / "index.html").write_text("<html></html>")
    (lab.runs / RUN / "evidence").mkdir(parents=True)
    py = lab.venv_python()
    py.parent.mkdir(parents=True)
    py.write_text("")
    return lab, lab.runs / RUN


def test_app_shot_task_refuses_unknown_scenarios_and_missing_pieces(tmp_path, monkeypatch):
    lab, run_dir = _app_shot_lab(tmp_path, driver=False)
    assert A.run_app_shot_task(lab, run_dir, {}, "../x")["result"] == "error"
    assert A.run_app_shot_task(lab, run_dir, {}, "all")["result"] == "not_run"  # 检出里没有驱动
    lab, run_dir = _app_shot_lab(tmp_path / "b")
    monkeypatch.setattr(A, "find_edge", lambda env: None)
    assert A.run_app_shot_task(lab, run_dir, {}, "all")["result"] == "environment_unavailable"


def test_app_shot_task_builds_the_frontend_only_when_dist_is_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(A, "find_edge", lambda env: tmp_path / "msedge.exe")
    calls: list[list[str]] = []

    def fake(argv, cwd, env, prefix, timeout, stdin_data=None):
        calls.append(argv)
        if "build" in argv:
            (cwd / "dist").mkdir(exist_ok=True)
            (cwd / "dist" / "index.html").write_text("<html></html>")
        if any(a.endswith("app_shot.py") for a in argv):
            out = Path(argv[argv.index("--out") + 1])
            (out / "data-page-light.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 8)
            Path(f"{prefix}.stdout.log").write_text(
                json.dumps(
                    {
                        "scenarios": [
                            {
                                "id": "data-page",
                                "status": "captured",
                                "shots": [{"name": "data-page-light.png", "sha256": "0"}],
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            work = Path(argv[argv.index("--work") + 1])
            (work / "project").mkdir(parents=True)
            (work / "project" / "x.csv").write_text("a\n")
        return {"exit_code": 0, "timed_out": False, "duration_s": 0.1}

    monkeypatch.setattr(A, "_run_logged", fake)
    lab, run_dir = _app_shot_lab(tmp_path / "a")
    rep = A.run_app_shot_task(lab, run_dir, {}, "data-page")
    assert rep["result"] == "passed" and rep["shots"] == ["data-page-light.png"]
    kinds = [a for argv in calls for a in argv if a in ("install", "exec")]
    assert kinds == ["install", "exec"]
    install = calls[0]
    assert "--frozen-lockfile" in install and install[install.index("--store-dir") + 1].startswith(
        str(lab.cache)
    )
    assert not (run_dir / "work" / "app-shot").exists()  # 一次性工作目录用完即删
    driver_argv = calls[-1]
    assert driver_argv[driver_argv.index("--scenario") + 1] == "data-page"
    assert driver_argv[driver_argv.index("--repo") + 1] == str(lab.repo)

    calls.clear()
    lab, run_dir = _app_shot_lab(tmp_path / "b", dist=True)
    assert A.run_app_shot_task(lab, run_dir, {}, "data-page")["result"] == "passed"
    assert [
        a for argv in calls for a in argv if a in ("install", "exec")
    ] == []  # 已有 dist：不重建


def test_app_shot_task_failure_modes_are_not_passed(tmp_path, monkeypatch):
    monkeypatch.setattr(A, "find_edge", lambda env: tmp_path / "msedge.exe")
    state = {"install": 0, "build": 0, "driver": {"exit_code": 0, "timed_out": False}}

    def fake(argv, cwd, env, prefix, timeout, stdin_data=None):
        if "install" in argv:
            return {"exit_code": state["install"], "timed_out": False, "duration_s": 0.1}
        if "exec" in argv:
            return {"exit_code": state["build"], "timed_out": False, "duration_s": 0.1}
        return {**state["driver"], "duration_s": 0.1}

    monkeypatch.setattr(A, "_run_logged", fake)
    lab, run_dir = _app_shot_lab(tmp_path / "a")
    state["install"] = 1
    assert A.run_app_shot_task(lab, run_dir, {}, "all")["result"] == "environment_unavailable"
    state["install"], state["build"] = 0, 1
    assert A.run_app_shot_task(lab, run_dir, {}, "all")["result"] == "failed"  # 构建没产出 dist
    lab, run_dir = _app_shot_lab(tmp_path / "b", dist=True)
    state["driver"] = {"exit_code": 1, "timed_out": False}
    assert A.run_app_shot_task(lab, run_dir, {}, "all")["result"] == "error"
    state["driver"] = {"exit_code": 0, "timed_out": False}  # 驱动退出 0 但没有任何报告
    assert A.run_app_shot_task(lab, run_dir, {}, "all")["result"] == "error"


# --------------------------------------------------------------------------- convert-live（转换真模型复现）
def test_convert_live_is_registered_as_a_closed_set_task_needing_the_secret():
    t = A.TASKS["convert-live"]
    assert t.needs_model_conf and t.networks == ("direct",)
    assert t.modes == A.CONVERT_MODES == ("baseline", "cjk-path", "long-path", "all")
    assert A.validate_test_args(t, [], None, "direct", mode="cjk-path") is None
    assert A.validate_test_args(t, [], None, "direct", mode="anything")
    assert A.validate_test_args(t, ["tests/test_x.py"], None, "direct")  # 不收 --tests
    assert t.claim and t.unverified


def test_convert_live_secret_comes_from_the_default_key_file_not_the_ondisk_one():
    assert "cjk-path" not in W.ONDISK_MODES and "cjk-path" not in W.ACCOUNT_MODEL_MODES
    for m in A.CONVERT_MODES:
        assert W.model_conf_path(m) == W.MODEL_CONF_PATH


def test_convert_live_without_local_secret_file_stops_before_ssh(tmp_path, monkeypatch):
    monkeypatch.setattr(W, "MODEL_CONF_PATH", tmp_path / "missing.json")
    monkeypatch.setattr(
        W, "remote_json", lambda *a, **k: pytest.fail("must not reach the Lab without a secret")
    )
    assert W.main(["test", "convert-live", "--mode", "baseline"]) == 3


def test_convert_live_is_listed_in_test_help_and_deployed():
    text = (WINLAB / "winlab.py").read_text(encoding="utf-8")
    assert "convert-live：baseline | cjk-path | long-path | all" in text
    assert 'HERE / "convert_driver.py"' in text
    assert "convert-live" in W.build_parser().parse_args(["test", "convert-live"]).task


def test_convert_plans_are_bounded_and_each_scenario_has_its_projects():
    for m in A.CONVERT_MODES:
        assert 0 < len(A.convert_plan(m)) <= A.CONVERT_MAX_RUNS
    assert [c.key for c in A.convert_plan("baseline")] == ["baseline-a", "baseline-e"]
    assert {c.scenario for c in A.convert_plan("all")} == {"baseline", "cjk-path", "long-path"}
    assert all(c.cjk and c.backslash for c in A.convert_plan("cjk-path"))
    assert all(c.long_ws for c in A.convert_plan("long-path"))
    assert len(A.convert_plan("all")) == sum(
        len(A.convert_plan(m)) for m in ("baseline", "cjk-path", "long-path")
    )


def test_convert_fixtures_exist_and_are_small():
    fx = ROOT / A.CONVERT_FIXTURES
    for proj, rel in A.CONVERT_FIXTURE_SCRIPTS.items():
        assert (fx / proj / rel).is_file(), proj
    assert sum(p.stat().st_size for p in fx.rglob("*") if p.is_file()) < 100_000


def test_backslash_r_paths_only_rewrites_relative_parent_strings():
    src = 'source("../R/utils.R")\npara <- read.csv("../data/parasitoid.csv")\nx <- read.csv("data/a.csv")\n'
    out = A.backslash_r_paths(src)
    assert 'source("..\\\\R\\\\utils.R")' in out
    assert 'read.csv("..\\\\data\\\\parasitoid.csv")' in out
    assert 'read.csv("data/a.csv")' in out


def test_cjk_case_has_a_cjk_spaced_project_path_and_backslash_sources(tmp_path):
    case = A.ConvertCase("cjk-path", "d", backslash=True, cjk=True)
    root, rel, data = A.materialize_convert_case(case, ROOT / A.CONVERT_FIXTURES, tmp_path)
    assert " " in str(root) and any(ord(ch) > 127 for ch in str(root))
    text = (root / rel).read_text(encoding="utf-8")
    assert '"..\\\\R\\\\utils.R"' in text and "../" not in text.split("source(", 1)[1].split(")")[0]
    assert (root / "data" / "field.csv").is_file() and (root / "R" / "utils.R").is_file()
    assert data == tmp_path / "data"


def test_long_path_case_pads_the_candidate_workspace_close_to_max_path(tmp_path):
    case = A.ConvertCase("long-path", "a", long_ws=True)
    _root, _rel, data = A.materialize_convert_case(case, ROOT / A.CONVERT_FIXTURES, tmp_path)
    ws = data / "cache" / "ai_convert" / ("0" * 12)
    assert abs(len(str(ws)) - A.CONVERT_LONG_WS_LEN) <= 2  # 0.x 段分隔符取整的误差
    assert all(len(seg) <= 255 for seg in data.parts)


def test_codex_home_and_project_workspace_are_different_trees(tmp_path):
    assert A.trees_disjoint(
        tmp_path / "runs" / "r1" / "work" / "codex-home", tmp_path / "cache" / "convert-work" / "r1"
    )
    assert not A.trees_disjoint(tmp_path / "a", tmp_path / "a" / "b")
    assert not A.trees_disjoint(tmp_path / "a" / "b", tmp_path / "a")
    assert A.trees_disjoint(tmp_path / "ab", tmp_path / "a")  # 前缀相同但不是父子


def test_usage_is_summed_over_turn_completed_events_only():
    text = "\n".join(
        [
            json.dumps({"type": "thread.started"}),
            json.dumps(
                {"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 2}}
            ),
            "not json",
            json.dumps({"type": "item.completed", "usage": {"input_tokens": 999}}),
            json.dumps(
                {"type": "turn.completed", "usage": {"input_tokens": 5, "cached_input_tokens": 3}}
            ),
        ]
    )
    assert A.usage_from_jsonl(text) == {
        "turns": 2,
        "input_tokens": 15,
        "output_tokens": 2,
        "cached_input_tokens": 3,
    }


def test_convert_codex_home_has_env_key_and_no_key_value(tmp_path):
    conf = {"api_key": "sk-" + "x" * 30}
    A._write_convert_codex_home(tmp_path / "codex-home", conf)
    toml = (tmp_path / "codex-home" / "config.toml").read_text(encoding="utf-8")
    assert conf["api_key"] not in toml and 'env_key = "WINLAB_MODEL_KEY"' in toml
    assert 'wire_api = "responses"' in toml and "mcp_servers" not in toml


def _fake_convert_lab(tmp_path, monkeypatch, driver):
    """假 Lab：venv / 夹具 / 假 codex 都在，驱动换成 `driver(argv, env)`；不碰网络也不起真进程。"""
    lab = A.Lab(tmp_path / "lab")
    py = lab.venv_python()
    py.parent.mkdir(parents=True)
    py.write_text("", encoding="utf-8")
    shutil_fixtures = lab.repo / A.CONVERT_FIXTURES
    import shutil

    shutil.copytree(ROOT / A.CONVERT_FIXTURES, shutil_fixtures)
    monkeypatch.setattr(
        A, "ensure_live_host", lambda *a, **k: (Path("codex.cmd"), "codex-cli 9.9.9")
    )
    seen: list[dict] = []

    def fake_run(argv, cwd, env, prefix, timeout, stdin_data=None):
        seen.append({"argv": argv, "env": dict(env)})
        driver(argv, env)
        return {"exit_code": 0, "timed_out": False, "duration_s": 0.1}

    monkeypatch.setattr(A, "_run_logged", fake_run)
    return lab, seen


def _argval(argv, flag):
    return argv[argv.index(flag) + 1]


def test_convert_live_run_keeps_the_key_in_env_only_and_scrubs_everything(tmp_path, monkeypatch):
    key = "sk-" + "k" * 30

    def driver(argv, env):
        out = Path(_argval(argv, "--out"))
        # 假装模型把 key 回显进了事件流、日志、CODEX_HOME 的快照和工作区
        (out / "codex_stdout.jsonl").write_text(
            json.dumps({"type": "turn.completed", "usage": {"input_tokens": 7}})
            + f"\nleak {key}\n",
            encoding="utf-8",
        )
        (Path(env["CODEX_HOME"]) / "shell_snapshots").mkdir(parents=True, exist_ok=True)
        (Path(env["CODEX_HOME"]) / "shell_snapshots" / "s.sh").write_text(key, encoding="utf-8")
        (Path(env["TAVOTTO_DATA_DIR"]) / "leak.txt").parent.mkdir(parents=True, exist_ok=True)
        Path(_argval(argv, "--result")).write_text(
            json.dumps(
                {
                    "session": "abc",
                    "finished_in_time": True,
                    "outcome": "completed",
                    "status": "done",
                    "elapsed_s": 12.5,
                    "workspace_files": [{"name": "fig_converted.py", "bytes": 3, "path_len": 99}],
                    "workspace_path_len": 80,
                }
            ),
            encoding="utf-8",
        )

    lab, seen = _fake_convert_lab(tmp_path, monkeypatch, driver)
    run_dir = lab.runs / "20261101T000000Z-abcdef"
    (run_dir / "evidence").mkdir(parents=True)
    rep = A.run_convert_live_task(
        lab, run_dir, {}, {"api_key": key, "provider": "deepseek"}, "baseline"
    )
    assert rep["result"] == "passed" and rep["counts"]["done"] == 2 == rep["counts"]["runs"]
    assert rep["usage_total"] == {"turns": 2, "input_tokens": 14}
    assert rep["conversions"][0]["workspace_files"] == ["fig_converted.py"]
    for call in seen:
        assert key not in " ".join(call["argv"])  # 密钥不进 argv
        assert call["env"]["WINLAB_MODEL_KEY"] == key  # 只进子进程环境
        # Lab 隔离实例的显式认证旁路（test_ci_qualification 的三选一）
        assert call["env"]["TAVOTTO_INSECURE_NO_AUTH"] == "1"
        # CODEX_HOME 与项目 / 工作区不同树
        assert A.trees_disjoint(
            Path(call["env"]["CODEX_HOME"]), Path(call["env"]["TAVOTTO_DATA_DIR"])
        )
        assert A.trees_disjoint(
            Path(call["env"]["CODEX_HOME"]), Path(_argval(call["argv"], "--project"))
        )
    # 证据与 CODEX_HOME 里没有密钥；shell_snapshots 已删；工作树整棵删了
    for f in run_dir.rglob("*"):
        if f.is_file():
            assert key.encode() not in f.read_bytes(), f
    assert not (run_dir / "work" / "codex-home" / "shell_snapshots").exists()
    assert not (lab.cache / "convert-work" / run_dir.name).exists()
    assert "turn.completed" in (
        run_dir / "evidence" / "convert-live" / "baseline-a" / "codex_stdout.jsonl"
    ).read_text(encoding="utf-8")


def test_convert_live_timeout_and_missing_session_are_never_a_pass(tmp_path, monkeypatch):
    def driver(argv, env):
        Path(_argval(argv, "--result")).write_text(
            json.dumps({"session": "abc", "finished_in_time": False, "elapsed_s": 961}),
            encoding="utf-8",
        )

    lab, _ = _fake_convert_lab(tmp_path, monkeypatch, driver)
    run_dir = lab.runs / "20261101T000001Z-abcdef"
    (run_dir / "evidence").mkdir(parents=True)
    rep = A.run_convert_live_task(lab, run_dir, {}, {"api_key": "sk-" + "k" * 30}, "baseline")
    assert rep["result"] == "failed" and rep["counts"]["timeout"] == 2

    def crashed(argv, env):  # 驱动没留下结果文件
        pass

    lab2, _ = _fake_convert_lab(tmp_path / "x", monkeypatch, crashed)
    run2 = lab2.runs / "20261101T000002Z-abcdef"
    (run2 / "evidence").mkdir(parents=True)
    rep2 = A.run_convert_live_task(lab2, run2, {}, {"api_key": "sk-" + "k" * 30}, "long-path")
    assert rep2["result"] == "error" and rep2["counts"]["driver_error"] == 1


def test_convert_live_without_prepared_fixtures_is_environment_unavailable(tmp_path):
    lab = A.Lab(tmp_path / "lab")
    lab.venv_python().parent.mkdir(parents=True)
    lab.venv_python().write_text("", encoding="utf-8")
    rep = A.run_convert_live_task(lab, tmp_path / "run", {}, {"api_key": "sk-" + "k" * 30})
    assert rep["result"] == "environment_unavailable"


def test_convert_driver_has_no_key_argument_and_is_importable_alone(tmp_path):
    import shutil
    import subprocess as sp

    src = (WINLAB / "convert_driver.py").read_text(encoding="utf-8")
    assert "api_key" not in src and "--key" not in src  # 没有任何密钥参数；变量名只出现在文档里
    assert "os.environ[" in src and "WINLAB_MODEL_KEY" not in src.split("def ", 1)[1]
    shutil.copy(WINLAB / "convert_driver.py", tmp_path / "convert_driver.py")
    r = sp.run(
        [
            sys.executable,
            "-I",
            "-c",
            "import sys; sys.path[:0] = [sys.argv[1]]; import convert_driver",
            str(tmp_path),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert r.returncode == 0, r.stderr


# --------------------------------------------------------------------------- render-bench（渲染测量，只读）
def test_render_bench_is_a_closed_set_task_without_model_or_network():
    t = A.TASKS["render-bench"]
    assert not t.needs_model_conf and t.networks == ("direct",) and not t.accepts_package
    assert t.modes == A.RENDER_BENCH_MODES
    for m in A.RENDER_BENCH_MODES:
        assert A.validate_test_args(t, [], None, "direct", mode=m) is None
    assert A.validate_test_args(
        t, [], None, "direct", mode="C:\\Python313"
    )  # 路径 / 解释器不是自由输入
    assert A.validate_test_args(t, ["tests/test_x.py"], None, "direct")
    assert t.claim and t.unverified and t.timeout_s == A.RENDER_BENCH_TIMEOUT_S


def test_render_bench_modes_pick_interpreter_and_location_from_constants():
    assert A.render_bench_plan("rotation") == {
        "driver_mode": "rotation",
        "store": False,
        "drive": None,
    }
    assert A.render_bench_plan("all")["driver_mode"] == "all"
    assert A.render_bench_plan("cold-store") == {
        "driver_mode": "cold",
        "store": True,
        "drive": None,
    }
    assert A.render_bench_plan("cold-drive-p") == {
        "driver_mode": "cold",
        "store": False,
        "drive": "P",
    }
    assert A.render_bench_plan("cold-store-drive-p") == {
        "driver_mode": "cold",
        "store": True,
        "drive": "P",
    }


def test_perf_fixtures_directory_names_match_between_agent_and_admin_script():
    """admin 脚本是 ASCII，中文目录名靠码点拼；agent 这边用真字符——两边必须是同一个目录。"""
    parts = tuple("".join(chr(int(x, 16)) for x in cp.split(",")) for cp in W.PERF_DIR_CODEPOINTS)
    assert parts == A.PERF_DIR_PARTS == ("科研 数据", "项目")
    assert W.PERF_LETTER == A.PERF_DRIVE


def test_perf_fixtures_admin_script_is_ascii_closed_and_scoped():
    fill = W._fill_perf(W.PERF_FIXTURES_PS)
    fill.encode("ascii")  # admin_ssh 要求 ASCII（5.1 按 ANSI 读无 BOM 文件）
    assert not re.findall(r"__[A-Z0-9_]+__", fill)  # 占位符都替换完了
    # 只授 tavotto-lab 修改权限，且只在这个目录上，不碰盘根
    assert "FileSystemAccessRule('tavotto-lab', 'Modify'" in fill
    assert fill.count("Set-Acl") == 1 and "Set-Acl -LiteralPath $dir" in fill
    # 下载包先核散列再核 Authenticode 才装；不经代理
    assert fill.index("sha256 mismatch") < fill.index("Add-AppxProvisionedPackage")
    assert "Get-AuthenticodeSignature" in fill and "-SkipLicense" in fill
    assert "proxy" not in fill.lower() and "7890" not in fill
    # VHDX 在 C:\TavottoLab 下，不放系统目录；开机自动重新挂载
    assert W.PERF_VHDX.startswith("C:\\TavottoLab\\perf\\")
    assert "TavottoLab-PerfVhd" in fill and "-AtStartup" in fill
    # 幂等：已有 VHDX / 已装包都不重建
    assert "Test-Path $vhdx" in fill and "already provisioned" in fill
    rm = W._fill_perf(W.PERF_REMOVE_PS)
    rm.encode("ascii")
    assert "Dismount-DiskImage" in rm and "Remove-AppxProvisionedPackage" in rm


def _ps_statements(script: str) -> list[str]:
    """PowerShell 脚本里**可执行**的语句行（去掉 `<# … #>` 块注释与整行 `#` 注释，去首尾空白）。

    判据只认这些行**以某条命令开头**——子串匹配会把注释掉的命令也算成「在」（Codex #1652 P1）。
    这段 admin 脚本不写行尾注释；真出现了也只会让判据更严（那一行不再以命令开头），不会放过。"""
    script = re.sub(r"<#.*?#>", "", script, flags=re.S)
    out = []
    for raw in script.splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            out.append(line)
    return out


def _stmt_at(lines: list[str], command: str, start: int = 0) -> int:
    """第一条以 `command` 开头的可执行语句的位置（从 `start` 起找）；没有就让断言失败。"""
    for i in range(start, len(lines)):
        if lines[i].startswith(command):
            return i
    raise AssertionError(f"没有可执行语句以 {command!r} 开头（注释掉的不算）")


def test_perf_fixtures_logon_task_can_read_its_admin_written_script():
    """登录任务以 tavotto-lab 身份跑管理员写进 C:\\TavottoLab\\perf 的脚本：那个目录只继承 SYSTEM / Administrators，
    不授读就是「任务触发了、PowerShell 打不开 -File、结果 0xFFFD0000、一行日志都没有」（Lab 11-03 实测）。
    授权必须在写完脚本之后、注册任务之前；已登录时直接启动任务，不必再重启一次。"""
    lines = _ps_statements(W._fill_perf(W.PERF_FIXTURES_PS))
    written = _stmt_at(lines, "'@ | Set-Content -Path $setup")
    grant = _stmt_at(lines, "icacls $setup /grant 'tavotto-lab:(RX)'", written)
    register = _stmt_at(lines, "Register-ScheduledTask -TaskName 'TavottoLab-PerfPython'", grant)
    _stmt_at(lines, "Start-ScheduledTask -TaskName 'TavottoLab-PerfPython'", register)


def test_perf_fixtures_volume_is_openable_by_tavotto_lab():
    """挂上的虚拟磁盘沿用 .vhdx **文件**的安全描述符：文件只继承 SYSTEM / Administrators 时，tavotto-lab 连卷都打不开，
    P: 上任何 stat 都是 WinError 5，里面的 NTFS 授权不起作用（Lab 11-03 实测 cold-drive-p 崩在 `perf_dir.is_dir()`）。
    授权在建盘 / 挂载之后，并且授权之后要重新挂载一次，新的描述符才生效；盘符校验放在重新挂载之后。"""
    lines = _ps_statements(W._fill_perf(W.PERF_FIXTURES_PS))
    created = _stmt_at(lines, "diskpart /s $dp")
    grant = _stmt_at(lines, "icacls $vhdx /grant 'tavotto-lab:(M)'", created)
    dismount = _stmt_at(lines, "Dismount-DiskImage -ImagePath $vhdx", grant)
    remount = _stmt_at(lines, "Mount-DiskImage -ImagePath $vhdx", dismount)
    _stmt_at(lines, "if ($vol.FileSystemLabel -ne 'TavottoPerf') { throw", remount)


def test_pymanager_pin_and_fetch_rejects_a_wrong_download(tmp_path, monkeypatch):
    assert re.fullmatch(r"[0-9a-f]{64}", W.PYMANAGER_SHA256)
    assert W.PYMANAGER_URL.startswith("https://www.python.org/ftp/python/pymanager/")
    import io
    import urllib.request

    used = {}

    class FakeOpener:
        def open(self, url, timeout=0):
            used["url"] = url
            return io.BytesIO(b"not the msix")

    def fake_build_opener(*handlers):
        used["handlers"] = handlers
        return FakeOpener()

    monkeypatch.setattr(urllib.request, "build_opener", fake_build_opener)
    dest = tmp_path / "x.msix"
    with pytest.raises(RuntimeError):
        W.fetch_pymanager(dest)
    assert not dest.exists()  # 不符即删
    # 显式不走环境里的代理
    assert any(
        isinstance(h, urllib.request.ProxyHandler) and h.proxies == {} for h in used["handlers"]
    )


def test_perf_fixtures_verb_is_registered_and_dispatches(monkeypatch):
    calls = []
    monkeypatch.setattr(W, "admin_perf_fixtures", lambda remove=False: calls.append(remove) or 0)
    assert W.main(["admin", "perf-fixtures"]) == 0
    assert W.main(["admin", "perf-fixtures", "--remove"]) == 0
    assert calls == [False, True]


def test_render_bench_modes_do_not_accept_free_paths():
    t = A.TASKS["render-bench"]
    for bad in ("P:\\", "cold-drive-d", "cold-drive-e", "python.exe"):
        assert A.validate_test_args(t, [], None, "direct", mode=bad)


def test_store_python_path_needs_the_alias_file(tmp_path):
    env = {"LOCALAPPDATA": str(tmp_path)}
    assert A.store_python_path(env) is None
    alias = tmp_path / "Microsoft" / "WindowsApps" / "python.exe"
    alias.parent.mkdir(parents=True)
    alias.write_bytes(b"")
    assert A.store_python_path(env) == alias


def test_render_bench_driver_is_deployed_and_listed_in_help():
    text = (WINLAB / "winlab.py").read_text(encoding="utf-8")
    assert 'HERE / "render_bench_driver.py"' in text
    assert (
        "render-bench：rotation | cold | cold-store | cold-drive-p | cold-store-drive-p | all"
        in text
    )
    assert "render-bench" in W.build_parser().parse_args(["test", "render-bench"]).task


def test_render_bench_fixtures_are_six_minimal_numpy_matplotlib_scripts():
    fx = ROOT / A.RENDER_BENCH_FIXTURES
    scripts = sorted(fx.glob("*.py"))
    assert len(scripts) == 6
    reg = json.loads((fx / "tavotto_registry.json").read_text(encoding="utf-8"))["scripts"]
    assert sorted(reg) == [p.name for p in scripts]
    for p in scripts:
        src = p.read_text(encoding="utf-8")
        assert "import numpy" in src and "import matplotlib.pyplot" in src and "def main" in src
        assert reg[p.name]["stems"] == [p.stem]
    assert sum(p.stat().st_size for p in fx.rglob("*") if p.is_file()) < 20_000


def test_render_bench_driver_statistics_and_timing_whitelist():
    import render_bench_driver as R

    assert R.pct([], 0.9) is None
    assert R.pct([5.0], 0.9) == 5.0
    assert R.pct([float(i) for i in range(1, 11)], 0.9) == 9.0  # 最近邻：真实出现过的一次耗时
    assert R.pct([float(i) for i in range(1, 11)], 1.0) == 10.0
    assert R.summarize([1.0, 2.0, 3.0])["median"] == 2.0
    kept = R.numeric_timings(
        {
            "server_ms": 12.5,
            "script_build_ms": 3,
            "bad": "x",
            "nan": float("nan"),
            "neg": -1,
            "flag": True,
            "huge": 9e9,
        }
    )
    assert kept == {"server_ms": 12.5, "script_build_ms": 3.0}
    assert R.variant(None, 1) == []
    assert R.variant({"gid": "g", "prop": "fontsize", "value": 8.0}, 1)[0]["value"] == 8.5
    assert R.variant({"gid": "g", "prop": "fontsize", "value": 8.0}, 2)[0]["value"] == 7.5


@pytest.mark.parametrize("n", [2, 3, 4, 6])
def test_render_bench_rotation_changes_every_panel_value_on_every_visit(n):
    """任何张数下，同一张面板相邻两次访问拿到的补丁值都不同——否则 `overrides.apply()` 跳过没变的值，
    热基线量的是「没改」，各组不可比（Codex #1641 P2）。"""
    import render_bench_driver as R

    patch = {"gid": "g", "prop": "fontsize", "value": 8.0}
    subset = [f"p{i}" for i in range(n)]
    plan = R.rotation_plan(subset, 4)
    assert len(plan) == 4 * n
    last: dict = {}
    for pid, visit in plan:
        value = R.variant(patch, visit)[0]["value"]
        assert last.get(pid) != value, (n, pid, visit)
        last[pid] = value


# --------------------------------------------------------------------------- convert-live 的地区政策看护
def test_no_official_vendor_modes_or_providers_exist_for_convert_live_or_secret_init():
    """docs/rules/ci/windows-lab.md:122-124（地区政策）：Lab 在中国大陆，Anthropic / OpenAI 的真实模型调用保持 BLOCKED，
    经代理出口调用等于绕开服务商地区限制，授权也不改变——所以 convert-live 的 mode 闭集与 secret-init 的 provider
    闭集里都不能出现官方厂商，convert-live 也不能走 trojan 出口。"""
    banned = ("openai", "anthropic", "claude")
    for m in A.CONVERT_MODES:
        assert not any(v in m.lower() for v in banned), m
    assert A.TASKS["convert-live"].networks == ("direct",)
    assert not any(v in p.lower() for p in W.MODEL_PROVIDERS for v in banned)
    parser = W.build_parser()
    for v in banned:
        with pytest.raises(SystemExit):
            parser.parse_args(["secret-init", v])
    for name in ("OPENAI_MODES", "MODEL_CONF_OPENAI_PATH"):
        assert not hasattr(W, name)
    for name in ("CONVERT_OPENAI_PREFIX", "CONVERT_OPENAI_NETWORK", "CODEX_OFFICIAL_KEY_ENV"):
        assert not hasattr(A, name)


def _convert_driver():
    sys.path.insert(0, str(WINLAB))
    try:
        import convert_driver as CD
    finally:
        sys.path.remove(str(WINLAB))
    return CD


class _FakeConvert:
    """假的 ai_convert：公式与产品同形（900 + 2/行，封顶 1800）。"""

    @staticmethod
    def convert_timeout_s(lines):
        return min(1800, 900 + 2 * lines)

    @staticmethod
    def source_line_count(data):
        return data.count(b"\n")


def test_convert_driver_deadline_follows_the_product_formula_per_script():
    CD = _convert_driver()
    assert CD.MARGIN_S == A.CONVERT_TIMEOUT_MARGIN_S == 120
    long_script = b"x\n" * 500  # 900 + 1000 = 1900 → 封顶 1800，再加余量
    assert CD.timeout_for(long_script, _FakeConvert) == 1800 + 120 > 960
    mid = b"x\n" * 97  # d 类项目：1094 s
    assert CD.timeout_for(mid, _FakeConvert) == 900 + 194 + 120
    assert CD.timeout_for(b"x\n" * 10, _FakeConvert) == 900 + 20 + 120  # 短脚本按公式


def test_convert_driver_deadline_falls_back_to_900_plus_margin_without_the_product_function():
    CD = _convert_driver()
    import types

    assert CD.timeout_for(b"x\n" * 500, types.SimpleNamespace()) == 900 + 120
    assert CD.DEFAULT_TIMEOUT_S == A.CONVERT_TIMEOUT_FALLBACK_S + A.CONVERT_TIMEOUT_MARGIN_S


def test_convert_case_timeout_is_passed_to_driver_and_outer_process(tmp_path, monkeypatch):
    def driver(argv, env):
        Path(_argval(argv, "--result")).write_text(
            json.dumps({"session": "abc", "finished_in_time": True, "outcome": "completed"}),
            encoding="utf-8",
        )

    lab, _ = _fake_convert_lab(tmp_path, monkeypatch, driver)
    monkeypatch.setattr(A, "convert_case_timeout_s", lambda py, script, src, env: 1682 + 120)
    outer: list[int] = []
    orig = A._run_logged

    def spy(argv, cwd, env, prefix, timeout, stdin_data=None):
        outer.append(timeout)
        assert _argval(argv, "--timeout") == str(1682 + 120)
        return orig(argv, cwd, env, prefix, timeout, stdin_data)

    monkeypatch.setattr(A, "_run_logged", spy)
    run_dir = lab.runs / "20261102T000000Z-abcdef"
    (run_dir / "evidence").mkdir(parents=True)
    rep = A.run_convert_live_task(lab, run_dir, {}, {"api_key": "sk-" + "k" * 30}, "baseline")
    assert rep["result"] == "passed"
    assert outer and all(t == 1682 + 120 + 180 > 960 for t in outer)


def test_convert_case_timeout_s_falls_back_when_the_driver_cannot_answer(tmp_path):
    script = tmp_path / "s.R"
    script.write_text("x\n", encoding="utf-8")
    missing_python = tmp_path / "no-such-python"
    assert A.convert_case_timeout_s(missing_python, script, tmp_path, {}) == 900 + 120


def test_convert_driver_serves_the_app_on_a_real_loopback_port_and_calls_it_over_http():
    """方案 A 的写入工具回调要连真实端口：驱动起真服务，请求环境里的 SERVER_PORT 就是它；非 2xx 也带回 JSON 体。"""
    flask = pytest.importorskip("flask")
    sys.path.insert(0, str(WINLAB))
    try:
        import convert_driver as CD
    finally:
        sys.path.remove(str(WINLAB))
    app = flask.Flask("fake")

    @app.post("/echo")
    def echo():
        return flask.jsonify(
            {"port": flask.request.environ.get("SERVER_PORT"), "got": flask.request.get_json()}
        )

    @app.get("/nope")
    def nope():
        return flask.jsonify({"code": "x"}), 409

    server, port = CD.serve_app(app)
    try:
        assert port > 0 and server.server_address[0] == "127.0.0.1"
        api = CD.Api(port)
        assert api.call("POST", "/echo", {"a": 1}) == (200, {"port": str(port), "got": {"a": 1}})
        assert api.call("GET", "/nope") == (409, {"code": "x"})
        assert api.call("GET", "/missing")[0] == 404
    finally:
        server.shutdown()


# --------------------------------------------------------------------------- managed-cli（#1739）
def test_managed_cli_modes_are_a_closed_set_and_direct_only():
    t = A.TASKS["managed-cli"]
    assert t.modes == ("all", "npmjs", "mirror") and t.networks == ("direct",)
    assert A.validate_test_args(t, [], None, "direct", None, None, "npmjs") is None
    assert "does not accept --mode" in A.validate_test_args(
        t, [], None, "direct", None, None, "github"
    )
    assert "network" in A.validate_test_args(t, [], None, "trojan", None, None, "all")


def _managed_cli_run(tmp_path, monkeypatch, stdout: str, exit_code: int):
    lab = A.Lab(tmp_path)
    (lab.repo / "scripts").mkdir(parents=True)
    (lab.repo / "scripts" / "verify_managed_cli.py").write_text("# stub\n", encoding="utf-8")
    run_dir = tmp_path / "run"
    (run_dir / "evidence").mkdir(parents=True)
    seen = {}

    def fake(argv, cwd, env, prefix, timeout, stdin_data=None):
        seen["argv"] = argv
        Path(f"{prefix}.stdout.log").write_text(stdout, encoding="utf-8")
        return {"exit_code": exit_code, "timed_out": False, "duration_s": 1.0}

    monkeypatch.setattr(A, "_run_logged", fake)
    return A.run_managed_cli_task(lab, run_dir, {}, "npmjs"), seen


def test_managed_cli_task_passes_only_on_verifier_ok(tmp_path, monkeypatch):
    ok = {
        "cli": "codex",
        "version": "0.166.0",
        "ok": True,
        "results": [{"source": "npmjs", "ok": True, "seconds": 12.0}],
    }
    body, seen = _managed_cli_run(tmp_path, monkeypatch, "log line\n" + json.dumps(ok) + "\n", 0)
    assert body["result"] == "passed" and "npmjs: ok" in body["summary"]
    assert seen["argv"][-2:] == ["--source", "npmjs"]  # 只透传登记过的来源键


def test_managed_cli_task_fails_on_mismatch_or_garbage(tmp_path, monkeypatch):
    bad = {
        "cli": "codex",
        "version": "0.166.0",
        "ok": False,
        "results": [{"source": "npmjs", "ok": False, "error": "managed_cli_hash_mismatch"}],
    }
    body, _ = _managed_cli_run(tmp_path, monkeypatch, json.dumps(bad), 1)
    assert body["result"] == "failed" and "managed_cli_hash_mismatch" in body["summary"]
    body, _ = _managed_cli_run(tmp_path / "b", monkeypatch, "Traceback ...", 1)
    assert body["result"] == "error"


def test_managed_cli_task_without_verifier_is_not_run(tmp_path):
    run_dir = tmp_path / "run"
    (run_dir / "evidence").mkdir(parents=True)
    assert A.run_managed_cli_task(A.Lab(tmp_path), run_dir, {}, "all")["result"] == "not_run"


def test_connect_expected_env_matches_what_the_product_writes():
    """执行器自己的期望（不 import 产品）与产品 `hostconnect.env_for` 对拍：漂了，Lab 会把对的配置判成写错。"""
    from tavotto.engine import hostconnect

    for host_id, env in A.CONNECT_EXPECTED_ENV.items():
        assert hostconnect.env_for(host_id) == env, host_id


# --------------------------------------------------------------------------- fix-compat（兼容性修复评测）
def test_fix_compat_task_is_registered_with_modes_and_a_only_secret():
    t = A.TASKS["fix-compat"]
    assert t.kind == "fix-compat" and t.modes == ("baseline", "A") and t.networks == ("direct",)
    assert t.claim and t.unverified and t.timeout_s >= 3 * 3600
    assert t.needs_model_conf and t.model_conf_modes == ("A",)
    assert any("Anthropic / OpenAI" in u for u in t.unverified)
    assert A.FIX_COMPAT_MODEL.startswith("deepseek/")


def test_fix_compat_only_mode_a_reads_the_secret():
    t = A.TASKS["fix-compat"]
    assert A.wants_model_conf(t, "A")
    assert not A.wants_model_conf(t, "baseline")
    assert not A.wants_model_conf(t, None)  # 缺省模式 = baseline
    # 其它任务的判断不变
    assert A.wants_model_conf(A.TASKS["hosts-live"], "claude-code")
    assert A.wants_model_conf(A.TASKS["desktop-live"], "vscode-claude")
    assert not A.wants_model_conf(A.TASKS["desktop-live"], "workbuddy-native")
    assert not A.wants_model_conf(A.TASKS["pytest"], None)


def test_fix_compat_baseline_stops_nowhere_near_the_secret_file(tmp_path, monkeypatch):
    # baseline 不要 key：本机没有 key 文件也不能在 SSH 之前就被拦下
    monkeypatch.setattr(W, "MODEL_CONF_PATH", tmp_path / "missing.json")
    seen = {}

    def fake(argv, stdin=None):
        seen["argv"], seen["stdin"] = argv, stdin
        return 0, {"result": "passed"}

    monkeypatch.setattr(W, "remote_json", fake)
    monkeypatch.setattr(W, "show", lambda rc, rep: rc)
    assert W.main(["test", "fix-compat", "--mode", "baseline"]) == 0
    assert seen["stdin"] is None
    # A 没有 key 文件就在 SSH 之前停下
    monkeypatch.setattr(
        W, "remote_json", lambda *a, **k: pytest.fail("must not reach the Lab without a secret")
    )
    assert W.main(["test", "fix-compat", "--mode", "A"]) == 3


@pytest.mark.parametrize("ids", [[], ["argv-unpack"], ["argv-unpack", "env-selftest-blocked"]])
def test_fix_compat_items_are_optional_corpus_ids(ids):
    t = A.TASKS["fix-compat"]
    assert A.validate_test_args(t, ids, None, "direct", mode="A") is None


@pytest.mark.parametrize(
    "ids",
    [["tests/test_x.py"], ["--pdb"], ["a;b"], ["Argv"], ["a b"], ["../x"], ["x", "x"]],
)
def test_fix_compat_items_cannot_smuggle_options_or_paths(ids):
    err = A.validate_test_args(A.TASKS["fix-compat"], ids, None, "direct", mode="A")
    assert err and ("bad item id" in err or "distinct" in err)


def test_fix_compat_mode_is_a_closed_set_and_other_tasks_refuse_item_ids():
    t = A.TASKS["fix-compat"]
    assert "does not accept --mode" in A.validate_test_args(t, [], None, "direct", mode="B")
    assert "does not accept --mode" in A.validate_test_args(t, [], None, "direct", mode="C")
    assert A.validate_test_args(t, [], None, "proxy") is not None
    assert A.validate_test_args(A.TASKS["hosts"], ["argv-unpack"], None, "direct") is not None


def test_fix_compat_plan_splits_script_and_environment_items_and_rejects_unknown():
    corpus = {"a": {"family": "x"}, "b": {"family": "environment"}, "c": {"family": "y"}}
    assert A.fix_compat_plan(corpus, []) == (["a", "c"], ["b"])
    assert A.fix_compat_plan(corpus, ["b", "a"]) == (["a"], ["b"])
    assert isinstance(A.fix_compat_plan(corpus, ["nope"]), str)
    real = json.loads((ROOT / "scripts/eval/fix_compat/corpus.json").read_text(encoding="utf-8"))
    assert all(A.FIX_COMPAT_ITEM_RE.fullmatch(k) for k in real)
    assert A.FIX_COMPAT_ENV_REPS == 3 and A.FIX_COMPAT_SCRIPT_REPS == 1


def _fake_fix_compat_lab(tmp_path):
    lab = A.Lab(root=tmp_path / "lab")
    harness_dir = lab.repo / A.FIX_COMPAT_DIR
    harness_dir.mkdir(parents=True)
    (harness_dir / "harness.py").write_text("# fake", encoding="utf-8")
    (harness_dir / "corpus.json").write_text(
        json.dumps({"s1": {"family": "f"}, "e1": {"family": "environment"}}), encoding="utf-8"
    )
    py = lab.venv_python()
    py.parent.mkdir(parents=True)
    py.write_text("", encoding="utf-8")
    run_dir = lab.runs / "20261202T000000Z-abc123"
    (run_dir / "evidence").mkdir(parents=True)
    return lab, run_dir


KEY = "sk-" + "k" * 30


def test_fix_compat_runs_harness_with_run_dir_paths_reps_and_key_only_in_child_env(
    tmp_path, monkeypatch
):
    lab, run_dir = _fake_fix_compat_lab(tmp_path)
    calls = []

    def fake_run(argv, cwd, env, prefix, timeout, stdin_data=None):
        calls.append((argv, dict(env)))
        prefix = Path(f"{prefix}")
        prefix.parent.mkdir(parents=True, exist_ok=True)
        # 模拟 harness：把 key 回显进日志（执行器必须抹掉）、写一行结果
        Path(f"{prefix}.stdout.log").write_text(
            f"hello {env.get('EVAL_A_API_KEY', '')}\n", encoding="utf-8"
        )
        Path(f"{prefix}.stderr.log").write_text("", encoding="utf-8")
        if argv[2] == "run":
            res = Path(env["EVAL_RESULTS"])
            with (res / f"{argv[3]}.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"id": "s1", "rep": 1, "success": True}) + "\n")
        return {"exit_code": 0, "timed_out": False, "duration_s": 0.1}

    monkeypatch.setattr(A, "_run_logged", fake_run)
    rep = A.run_fix_compat_task(lab, run_dir, {"PATH": "x"}, {"api_key": KEY}, "A", [])
    assert rep["result"] == "passed", rep
    assert rep["counts"]["A"]["success"] == rep["counts"]["A"]["runs"] == 2  # 两组各写一行
    runs = [c for c in calls if c[0][2] == "run"]
    assert [(c[0][c[0].index("--reps") + 1], c[0][c[0].index("--only") + 1 :]) for c in runs] == [
        ("1", ["s1"]),
        ("3", ["e1"]),
    ]
    for argv, env in calls:
        assert KEY not in " ".join(argv)
        assert env["EVAL_A_API_KEY"] == KEY
        assert env["EVAL_MODEL"] == "deepseek/deepseek-flash"
        for var in ("EVAL_RESULTS", "EVAL_RUNS", "EVAL_SCRATCH"):
            assert Path(env[var]).is_relative_to(run_dir), var
        assert env["PYTHON"] == str(lab.venv_python())
    # 证据里没有 key
    for p in (run_dir / "evidence").rglob("*"):
        if p.is_file():
            assert KEY.encode() not in p.read_bytes(), p


def test_fix_compat_baseline_never_puts_the_key_in_the_environment(tmp_path, monkeypatch):
    lab, run_dir = _fake_fix_compat_lab(tmp_path)
    envs = []

    def fake_run(argv, cwd, env, prefix, timeout, stdin_data=None):
        envs.append(env)
        Path(f"{prefix}.stdout.log").write_text("ok\n", encoding="utf-8")
        return {"exit_code": 0, "timed_out": False, "duration_s": 0.1}

    monkeypatch.setattr(A, "_run_logged", fake_run)
    rep = A.run_fix_compat_task(lab, run_dir, {}, None, "baseline", ["s1"])
    assert rep["result"] == "passed"
    assert envs and all("EVAL_A_API_KEY" not in e for e in envs)


@pytest.mark.parametrize(
    "step,log",
    [
        ({"exit_code": 1, "timed_out": False}, "x"),
        ({"exit_code": None, "timed_out": True}, "x"),
        ({"exit_code": 0, "timed_out": False}, "s1 1 INFRA_ERROR boom"),
        ({"exit_code": 0, "timed_out": False}, "s1 1 额度用完，停"),
    ],
)
def test_fix_compat_incomplete_runs_are_errors_never_passed(tmp_path, monkeypatch, step, log):
    lab, run_dir = _fake_fix_compat_lab(tmp_path)

    def fake_run(argv, cwd, env, prefix, timeout, stdin_data=None):
        Path(f"{prefix}.stdout.log").write_text(log, encoding="utf-8")
        return {**step, "duration_s": 0.1} if argv[2] == "run" else {"exit_code": 0}

    monkeypatch.setattr(A, "_run_logged", fake_run)
    rep = A.run_fix_compat_task(lab, run_dir, {}, None, "baseline", ["s1"])
    assert rep["result"] == "error"


def test_fix_compat_without_venv_or_key_or_checkout_is_environment_unavailable(tmp_path):
    lab, run_dir = _fake_fix_compat_lab(tmp_path)
    assert (
        A.run_fix_compat_task(lab, run_dir, {}, None, "A", [])["result"]
        == "environment_unavailable"
    )
    lab.venv_python().unlink()
    out = A.run_fix_compat_task(lab, run_dir, {}, {"api_key": KEY}, "baseline", [])
    assert out["result"] == "environment_unavailable"
    lab2 = A.Lab(root=tmp_path / "empty")
    lab2.venv_python().parent.mkdir(parents=True)
    lab2.venv_python().write_text("", encoding="utf-8")
    out = A.run_fix_compat_task(lab2, run_dir, {}, None, "baseline", [])
    assert out["result"] == "environment_unavailable"


def test_fix_compat_nonzero_exit_puts_scrubbed_reason_in_summary_and_stderr_tail(
    tmp_path, monkeypatch
):
    lab, run_dir = _fake_fix_compat_lab(tmp_path)
    reason = "deepseek 连接没存成 / 不可用，A 组中止：{'error': 'key rejected'}"

    def fake_run(argv, cwd, env, prefix, timeout, stdin_data=None):
        if argv[2] != "run":
            return {"exit_code": 0}
        # harness 把 key 与 Lab 路径回显进 stderr：必须在报告里抹掉
        Path(f"{prefix}.stderr.log").write_text(
            f"Traceback: {lab.root}\\x\n{env['EVAL_A_API_KEY']}\n{reason}\n", encoding="utf-8"
        )
        Path(f"{prefix}.stdout.log").write_text("", encoding="utf-8")
        return {"exit_code": 1, "timed_out": False, "duration_s": 0.1}

    monkeypatch.setattr(A, "_run_logged", fake_run)
    rep = A.run_fix_compat_task(lab, run_dir, {}, {"api_key": KEY}, "A", [])
    assert rep["result"] == "error"
    assert rep["summary"].endswith(f"harness exit 1: {reason}"), rep["summary"]
    tail = rep["steps"][0]["stderr_tail"]
    assert reason in tail and "<redacted>" in tail and "<lab>" in tail
    blob = json.dumps(rep, ensure_ascii=False)
    assert KEY not in blob and str(lab.root) not in blob


def test_fix_compat_stderr_tail_falls_back_to_stdout_and_is_capped(tmp_path, monkeypatch):
    lab, run_dir = _fake_fix_compat_lab(tmp_path)

    def fake_run(argv, cwd, env, prefix, timeout, stdin_data=None):
        if argv[2] != "run":
            return {"exit_code": 0}
        Path(f"{prefix}.stderr.log").write_text("", encoding="utf-8")
        Path(f"{prefix}.stdout.log").write_text("x" * 5000 + "\nlast line\n", encoding="utf-8")
        return {"exit_code": 2, "timed_out": False, "duration_s": 0.1}

    monkeypatch.setattr(A, "_run_logged", fake_run)
    rep = A.run_fix_compat_task(lab, run_dir, {}, None, "baseline", ["s1"])
    assert rep["summary"].endswith("harness exit 2: last line")
    assert len(rep["steps"][0]["stderr_tail"]) <= A.FIX_COMPAT_TAIL_CHARS


def test_fix_compat_report_has_compact_per_item_breakdown_with_controls(tmp_path, monkeypatch):
    lab, run_dir = _fake_fix_compat_lab(tmp_path)
    (lab.repo / A.FIX_COMPAT_DIR / "corpus.json").write_text(
        json.dumps(
            {
                "s1": {"family": "f"},
                "e1": {"family": "environment"},
                "c1": {"family": "environment", "solvable": False},
            }
        ),
        encoding="utf-8",
    )
    rows = [
        {"id": "e1", "rep": 1, "success": True, "stuck": "none", "trajectory": ["SECRET-TEXT"]},
        {"id": "e1", "rep": 2, "success": False, "stuck": "gave_up_not_fixed"},
        {"id": "e1", "rep": 3, "success": False, "stuck": "gave_up_not_fixed"},
        {"id": "c1", "rep": 1, "success": False, "stuck": "no_connection"},
    ]

    def fake_run(argv, cwd, env, prefix, timeout, stdin_data=None):
        Path(f"{prefix}.stdout.log").write_text("ok\n", encoding="utf-8")
        if argv[2] == "run" and argv[argv.index("--only") + 1] == "e1":
            with (Path(env["EVAL_RESULTS"]) / "A.jsonl").open("a", encoding="utf-8") as fh:
                fh.writelines(json.dumps(r) + "\n" for r in rows)
        return {"exit_code": 0, "timed_out": False, "duration_s": 0.1}

    monkeypatch.setattr(A, "_run_logged", fake_run)
    rep = A.run_fix_compat_task(lab, run_dir, {}, {"api_key": KEY}, "A", ["e1", "c1"])
    assert rep["result"] == "passed", rep
    assert rep["per_item"] == {
        "c1": {
            "runs": 1,
            "success": 0,
            "stuck": ["no_connection"],
            "family": "environment",
            "control": True,
        },
        "e1": {
            "runs": 3,
            "success": 1,
            "stuck": ["gave_up_not_fixed"],
            "family": "environment",
        },
    }
    assert "SECRET-TEXT" not in json.dumps(rep)


# --------------------------------------------------------------------------- hosted-smoke（内置 AI 真跑，ADR 0200）
def _load_hosted_smoke():
    import importlib.util

    spec = importlib.util.spec_from_file_location("hosted_smoke_script", WINLAB / "hosted_smoke.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_hosted_smoke_modes_are_a_closed_set_and_direct_only():
    t = A.TASKS["hosted-smoke"]
    assert t.modes == ("keygen", "run") and t.networks == ("direct",)
    assert not t.accepts_package and not t.accepts_tests and not t.needs_model_conf
    assert A.validate_test_args(t, [], None, "direct", None, None, "keygen") is None
    assert A.validate_test_args(t, [], None, "direct", None, None, "run") is None
    assert "does not accept --mode" in A.validate_test_args(
        t, [], None, "direct", None, None, "rm -rf"
    )
    assert "network" in A.validate_test_args(t, [], None, "trojan", None, None, "run")
    assert "--package" in A.validate_test_args(t, [], None, "direct", "x.exe", None, "run")
    # 不收模型凭据：Mac 端不读 key 文件、Lab 不读 stdin
    assert not A.wants_model_conf(t, "run")


def test_hosted_smoke_state_is_not_under_secrets(tmp_path):
    # secrets\ 只有 SYSTEM / Administrators 能读，tavotto-lab 读不到
    lab = A.Lab(tmp_path)
    assert A.hosted_smoke_state(lab).parent == lab.state


def test_hosted_smoke_task_passes_through_the_driver_result(tmp_path, monkeypatch):
    lab = A.Lab(tmp_path)
    py = lab.venv_python()
    py.parent.mkdir(parents=True)
    py.write_bytes(b"")
    run_dir = tmp_path / "run"
    (run_dir / "evidence").mkdir(parents=True)
    seen = {}

    def fake(argv, cwd, env, prefix, timeout, stdin_data=None):
        seen["argv"] = argv
        out = Path(argv[argv.index("--out") + 1])
        out.write_text(
            json.dumps({"result": "passed", "checks": [{"check": "keygen", "result": "passed"}]}),
            encoding="utf-8",
        )
        return {"exit_code": 0, "timed_out": False, "duration_s": 0.1}

    monkeypatch.setattr(A, "_run_logged", fake)
    got = A.run_hosted_smoke_task(lab, run_dir, {}, "keygen")
    assert got["result"] == "passed" and got["summary"] == "keygen=passed"
    argv = seen["argv"]
    assert argv[argv.index("--mode") + 1] == "keygen"
    assert argv[argv.index("--state") + 1] == str(A.hosted_smoke_state(lab))
    assert A.run_hosted_smoke_task(lab, run_dir, {}, "x; calc")["result"] == "error"


def test_hosted_smoke_task_without_venv_or_result(tmp_path, monkeypatch):
    lab = A.Lab(tmp_path)
    assert A.run_hosted_smoke_task(lab, tmp_path / "r", {}, "run")["result"] == (
        "environment_unavailable"
    )
    py = lab.venv_python()
    py.parent.mkdir(parents=True)
    py.write_bytes(b"")
    run_dir = tmp_path / "run"
    (run_dir / "evidence").mkdir(parents=True)
    monkeypatch.setattr(
        A, "_run_logged", lambda *a, **k: {"exit_code": 1, "timed_out": True, "duration_s": 1.0}
    )
    got = A.run_hosted_smoke_task(lab, run_dir, {}, "run")
    assert got["result"] == "error" and "timed out" in got["summary"]


def test_hosted_smoke_keygen_returns_only_the_public_half(tmp_path):
    """真跑 keygen 子进程：种子字节与它的 base64 / hex 都不得出现在结果或输出里；二次运行复用同一把。"""
    import base64
    import hashlib
    import subprocess

    pytest.importorskip("nacl")
    state, out = tmp_path / "state", tmp_path / "out.json"

    def run():
        proc = subprocess.run(
            [
                sys.executable,
                str(WINLAB / "hosted_smoke.py"),
                "--mode",
                "keygen",
                "--state",
                str(state),
                "--work",
                str(tmp_path / "work"),
                "--out",
                str(out),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        return json.loads(out.read_text(encoding="utf-8")), proc.stdout + proc.stderr

    first, noise = run()
    seed = (state / "license" / "device.key").read_bytes()
    assert first["result"] == "passed" and len(seed) == 32
    pub = base64.b64decode(first["device_pub"])
    assert len(pub) == 32 and first["device_pub_sha256"] == hashlib.sha256(pub).hexdigest()
    text = out.read_text(encoding="utf-8") + noise
    for leak in (
        seed.hex(),
        base64.b64encode(seed).decode(),
        base64.urlsafe_b64encode(seed).decode(),
    ):
        assert leak not in text
    assert first["checks"][0]["reused"] is False
    second, _ = run()
    assert second["device_pub"] == first["device_pub"] and second["checks"][0]["reused"] is True


def test_hosted_smoke_run_without_a_seed_is_environment_unavailable(tmp_path):
    hs = _load_hosted_smoke()
    got = hs.run_hosted(tmp_path / "state", tmp_path / "work")
    assert got["result"] == "environment_unavailable" and got["steps"] == []
    assert not (tmp_path / "work" / "data").exists()


def test_hosted_smoke_recorder_caps_spend_and_keeps_only_numbers():
    hs = _load_hosted_smoke()
    import types
    import urllib.request

    def real(req, timeout, limit=None):
        return types.SimpleNamespace(
            status=200,
            body=b'{"content":[{"type":"text","text":"SECRET-REPLY"}]}',
            headers={
                "x-tavotto-charged": "1234",
                "x-tavotto-task-spent": "evil <script>",
                "x-tavotto-remaining": "0.5",
                "set-cookie": "sid=SECRET-COOKIE",
            },
        )

    rec = hs._Recorder(real)
    req = urllib.request.Request("https://ai.tavotto.cn/v1/messages?tok=SECRET-Q", data=b"BODY")
    rec(req, 5)
    rec(req, 5)
    step = rec.steps[0]
    assert step["step"] == "message" and step["status"] == 200
    assert step["cost"] == {"x-tavotto-charged": "1234", "x-tavotto-remaining": "0.5"}
    assert "SECRET" not in json.dumps(rec.steps) and "BODY" not in json.dumps(rec.steps)
    with pytest.raises(hs._Budget):  # 第三个请求：本进程直接拒发
        rec(req, 5)
    task_req = urllib.request.Request("https://ai.tavotto.cn/v1/task", data=b"{}")
    rec(task_req, 5)
    with pytest.raises(hs._Budget):  # 第二个任务
        rec(task_req, 5)


def test_hosted_smoke_reply_schema_and_error_codes_do_not_carry_text():
    hs = _load_hosted_smoke()

    def reply(text):
        return json.dumps({"content": [{"type": "text", "text": text}]}).encode()

    assert hs._json_text(reply('{"ok":true,"n":7}')) == hs.EXPECTED
    assert hs._json_text(reply('```json\n{"ok":true,"n":7}\n```')) == hs.EXPECTED
    assert hs._json_text(reply("sure! here you go")) is None
    assert hs._json_text(b"not json") is None
    assert hs._error_code(b'{"error":{"code":"quota_exhausted","message":"SECRET"}}') == (
        "quota_exhausted"
    )
    assert hs._error_code(b'{"error":{"code":"has space <x>"}}') == ""
    assert hs._numeric_fields(
        b'{"spent_micro":42,"charged":"x","remaining":true}',
        ("spent_micro", "charged", "remaining"),
    ) == {"spent_micro": 42}


def test_hosted_smoke_steps_run_in_order_and_record_no_secrets(monkeypatch):
    """假授权 + 假网关：refresh → 判权益 → 开任务 → 1 个请求 → 关任务；证据里没有通行证与回复全文。"""
    hs = _load_hosted_smoke()
    import types

    sys.path.insert(0, str(ROOT / "src"))
    from tavotto.engine import diagsend

    TOKEN = "tvk_task_SECRETTOKEN0123456789"
    closed = []

    class Lease:
        ok = True
        error = None
        grant = types.SimpleNamespace(
            ceiling_micro=50000,
            task_token=TOKEN,
            base_url="https://ai.tavotto.cn",
            limits=types.SimpleNamespace(as_dict=lambda: {"max_turns": 2}),
        )

        def close(self):
            closed.append(1)
            diagsend._send(
                __import__("urllib.request").request.Request(
                    "https://ai.tavotto.cn/v1/task/close", data=b""
                ),
                5,
            )

    target = types.SimpleNamespace(base="https://ai.tavotto.cn", host="ai.tavotto.cn")
    L = types.SimpleNamespace(
        _target=lambda: target,
        _signed=lambda op, f: {"op": op, **f},
        _call=lambda t, p, b: {"token": {"x": 1}, "state": "ok"},
        _accept_token=lambda tok, lid: {},
        status=lambda: {"licensed": True, "features": ["hosted-ai"]},
    )
    hosted_ai = types.SimpleNamespace(lease=lambda kind: Lease(), MODEL="tavotto-auto", _UA="ua")
    gateway = types.SimpleNamespace(available=lambda: True, resolve_target=lambda: target)

    def real(req, timeout, limit=None):
        body = b'{"content":[{"type":"text","text":"{\\"ok\\":true,\\"n\\":7}"}],"usage":{"input_tokens":9,"output_tokens":6}}'
        headers = {"x-tavotto-charged": "37"} if req.full_url.endswith("/messages") else {}
        return types.SimpleNamespace(status=200, body=body, headers=headers)

    rec = hs._Recorder(real)
    monkeypatch.setattr(diagsend, "_send", rec)
    checks: list = []
    hs._run_steps(L, hosted_ai, gateway, rec, checks)
    assert [c["check"] for c in checks] == [
        "refresh",
        "entitled",
        "open_task",
        "message",
        "reply_schema",
        "close_task",
    ]
    assert hs._overall(checks) == "passed" and closed == [1]
    assert rec.messages == 1
    msg = next(s for s in rec.steps if s["step"] == "message")
    assert msg["cost"] == {"x-tavotto-charged": "37"}
    assert TOKEN not in json.dumps({"checks": checks, "steps": rec.steps})


def test_hosted_smoke_closes_the_task_even_when_the_request_fails(monkeypatch):
    hs = _load_hosted_smoke()
    import types

    sys.path.insert(0, str(ROOT / "src"))
    from tavotto.engine import diagsend

    closed = []

    class Lease:
        ok = True
        error = None
        grant = types.SimpleNamespace(
            ceiling_micro=1,
            task_token="tvk_task_abcdefgh",
            base_url="https://ai.tavotto.cn",
            limits=types.SimpleNamespace(as_dict=lambda: {}),
        )

        def close(self):
            closed.append(1)

    target = types.SimpleNamespace(base="https://ai.tavotto.cn", host="ai.tavotto.cn")
    L = types.SimpleNamespace(
        _target=lambda: target,
        _signed=lambda op, f: {},
        _call=lambda t, p, b: {"token": {}},
        _accept_token=lambda tok, lid: {},
        status=lambda: {"licensed": True, "features": ["hosted-ai"]},
    )
    hosted_ai = types.SimpleNamespace(lease=lambda kind: Lease(), MODEL="m", _UA="ua")
    gateway = types.SimpleNamespace(available=lambda: True, resolve_target=lambda: target)

    def real(req, timeout, limit=None):
        return types.SimpleNamespace(
            status=402, body=b'{"error":{"code":"task_budget_exhausted"}}', headers={}
        )

    rec = hs._Recorder(real)
    monkeypatch.setattr(diagsend, "_send", rec)
    checks: list = []
    hs._run_steps(L, hosted_ai, gateway, rec, checks)
    assert hs._overall(checks) == "failed" and closed == [1]
    assert rec.steps[-1]["error_code"] == "task_budget_exhausted"


@pytest.mark.parametrize("close_failure", ["http_500", "transport"])
def test_hosted_smoke_a_failed_close_is_not_a_pass(monkeypatch, close_failure):
    """/v1/task/close 回 500 或传输失败（Lease.close 吞掉异常）：证据里 close_task 必须是 failed，整体 failed。"""
    hs = _load_hosted_smoke()
    import types
    import urllib.request

    sys.path.insert(0, str(ROOT / "src"))
    from tavotto.engine import diagsend

    class Lease:
        ok = True
        error = None
        grant = types.SimpleNamespace(
            ceiling_micro=1,
            task_token="tvk_task_abcdefgh",
            base_url="https://ai.tavotto.cn",
            limits=types.SimpleNamespace(as_dict=lambda: {}),
        )

        def close(self):  # 与产品的 Lease.close 一样：永不抛
            try:
                diagsend._send(
                    urllib.request.Request("https://ai.tavotto.cn/v1/task/close", data=b""), 5
                )
            except Exception:  # noqa: BLE001
                pass

    target = types.SimpleNamespace(base="https://ai.tavotto.cn", host="ai.tavotto.cn")
    L = types.SimpleNamespace(
        _target=lambda: target,
        _signed=lambda op, f: {},
        _call=lambda t, p, b: {"token": {}},
        _accept_token=lambda tok, lid: {},
        status=lambda: {"licensed": True, "features": ["hosted-ai"]},
    )
    hosted_ai = types.SimpleNamespace(lease=lambda kind: Lease(), MODEL="m", _UA="ua")
    gateway = types.SimpleNamespace(available=lambda: True, resolve_target=lambda: target)

    def real(req, timeout, limit=None):
        if req.full_url.endswith("/task/close"):
            if close_failure == "transport":
                raise diagsend._Failure("network")
            return types.SimpleNamespace(status=500, body=b"{}", headers={})
        body = b'{"content":[{"type":"text","text":"{\\"ok\\":true,\\"n\\":7}"}]}'
        return types.SimpleNamespace(status=200, body=body, headers={})

    rec = hs._Recorder(real)
    monkeypatch.setattr(diagsend, "_send", rec)
    checks: list = []
    hs._run_steps(L, hosted_ai, gateway, rec, checks)
    by = {c["check"]: c["result"] for c in checks}
    assert by["message"] == "passed" and by["close_task"] == "failed"
    assert hs._overall(checks) == "failed"


# --------------------------------------------------------------------------- e2e-exe（打包产物上的 Playwright）
E2E_PKG = "tavotto-e2e-0123456789ab-r4242424.zip"


def test_e2e_exe_projects_match_the_playwright_config_and_ci_matrix():
    """mode 闭集 = playwright.config.ts 的 project 名 = ci.yml windows-exe-smoke 实际跑的 project；少一处就是跑不到或没人能选。"""
    cfg = (ROOT / "web" / "playwright.config.ts").read_text(encoding="utf-8")
    assert set(re.findall(r"^\s{6}name: '([a-z-]+)'", cfg, re.M)) == set(A.E2E_PROJECTS)
    task = A.TASKS["e2e-exe"]
    assert task.modes == A.E2E_PROJECTS and task.networks == ("direct",)
    assert task.accepts_package and task.accepts_specs and task.accepts_repeat
    assert not (task.accepts_tests or task.needs_model_conf)  # 假模型入口之外不给任何模型凭据
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    for project in A.E2E_PROJECTS:
        assert f"--project={project}" in ci, project


def test_ci_uploads_the_artifact_the_stager_downloads():
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    i = ci.index("name: windows-exe-dist-shard${{ matrix.shard }}")
    assert W.E2E_ARTIFACT_NAME == "windows-exe-dist-shard1"
    block = ci[ci.rindex("- name:", 0, i) : i + 200]
    assert "matrix.shard == 1" in block and "path: dist/Tavotto" in block
    assert "continue-on-error: true" in block  # 传不上去不能把这条腿判红


def test_e2e_exe_argument_validation():
    t = A.TASKS["e2e-exe"]
    ok = A.validate_test_args(
        t, ["story-onboarding.spec.ts"], None, "direct", E2E_PKG, None, "webkit", 5
    )
    assert ok is None
    assert A.validate_test_args(t, [], "2/4", "direct", E2E_PKG, None, "chromium") is None
    assert "requires --package" in A.validate_test_args(t, [], None, "direct", None, None, "webkit")
    for bad in ("../a.spec.ts", "a/b.spec.ts", "--ui", "a.spec.ts;x", "x.py", "a b.spec.ts"):
        assert A.validate_test_args(t, [bad], None, "direct", E2E_PKG), bad
    for bad_pkg in ("Tavotto-1.0-Windows-Setup.exe", "tavotto-e2e-x.exe", "../tavotto-e2e-x.zip"):
        assert A.validate_test_args(t, [], None, "direct", bad_pkg), bad_pkg
    assert A.validate_test_args(t, [], None, "direct", E2E_PKG, None, "firefox")
    assert A.validate_test_args(t, [], None, "direct", E2E_PKG, "old.zip")  # --from 不收
    assert A.validate_test_args(t, [], "0/4", "direct", E2E_PKG)
    for rep in (0, -1, A.E2E_MAX_REPEAT + 1):
        assert A.validate_test_args(t, [], None, "direct", E2E_PKG, None, None, rep), rep
    assert (
        A.validate_test_args(t, [], None, "direct", E2E_PKG, None, None, A.E2E_MAX_REPEAT) is None
    )
    assert A.validate_test_args(t, [], None, "trojan", E2E_PKG)  # 构建 / 依赖 / 浏览器一律直连
    many = [f"s{i}.spec.ts" for i in range(A.E2E_MAX_SPECS + 1)]
    assert A.validate_test_args(t, many, None, "direct", E2E_PKG)


def test_other_tasks_refuse_e2e_only_arguments():
    assert "repeat-each" in A.validate_test_args(
        A.TASKS["pytest"], ["tests/test_a.py"], None, "direct", repeat=3
    )
    assert A.validate_test_args(
        A.TASKS["installer"], [], None, "direct", E2E_PKG
    )  # 安装包不收 e2e 包
    assert A.validate_test_args(A.TASKS["pytest-shard"], [], "1/4", "direct") is None


def _pw_report():
    def test(project, status, error=None, atts=()):
        res = {"status": "passed" if status == "expected" else "failed", "duration": 12}
        if error:
            res["error"] = {"message": error}
        res["attachments"] = [{"name": "trace", "path": p} for p in atts]
        return {"projectName": project, "status": status, "results": [res]}

    return {
        "suites": [
            {
                "file": "story-onboarding.spec.ts",
                "suites": [
                    {
                        "specs": [
                            {
                                "title": "a",
                                "file": "story-onboarding.spec.ts",
                                "tests": [test("webkit", "expected")],
                            },
                            {
                                "title": "b",
                                "file": "story-onboarding.spec.ts",
                                "tests": [
                                    test(
                                        "webkit",
                                        "unexpected",
                                        "\x1b[31mExpected: 1\x1b[39m\nReceived: 2",
                                        ["/x/test-results/b/trace.zip"],
                                    ),
                                    test("webkit", "flaky", "boom"),
                                    test("webkit", "skipped"),
                                ],
                            },
                        ]
                    }
                ],
            }
        ]
    }


def test_e2e_collect_counts_failures_and_strips_ansi():
    got = A.e2e_collect(_pw_report())
    assert got["counts"] == {"expected": 1, "unexpected": 1, "flaky": 1, "skipped": 1}
    assert [f["status"] for f in got["failures"]] == ["unexpected", "flaky"]
    first = got["failures"][0]
    assert first["error"] == "Expected: 1\nReceived: 2" and first["project"] == "webkit"
    assert first["attachments"] == ["/x/test-results/b/trace.zip"]


@pytest.mark.parametrize(
    ("counts", "rc", "timed_out", "has_report", "want"),
    [
        ({"expected": 5, "unexpected": 0, "flaky": 0, "skipped": 0}, 0, False, True, "passed"),
        ({"expected": 4, "unexpected": 1, "flaky": 0, "skipped": 0}, 1, False, True, "failed"),
        ({"expected": 5, "unexpected": 0, "flaky": 1, "skipped": 0}, 0, False, True, "failed"),
        ({"expected": 4, "unexpected": 0, "flaky": 0, "skipped": 1}, 0, False, True, "skipped"),
        ({"expected": 0, "unexpected": 0, "flaky": 0, "skipped": 0}, 0, False, True, "error"),
        ({"expected": 5, "unexpected": 0, "flaky": 0, "skipped": 0}, 1, False, True, "error"),
        ({"expected": 5, "unexpected": 0, "flaky": 0, "skipped": 0}, None, True, True, "error"),
        ({"expected": 0, "unexpected": 0, "flaky": 0, "skipped": 0}, 1, False, False, "error"),
    ],
)
def test_e2e_result_never_aggregates_non_passed_into_passed(
    counts, rc, timed_out, has_report, want
):
    assert A.e2e_result(counts, rc, timed_out, has_report)[0] == want


def test_e2e_package_names_resolve_through_package_path(tmp_path):
    lab = A.Lab(tmp_path)
    pk = tmp_path / "cache" / "packages"
    pk.mkdir(parents=True)
    (pk / E2E_PKG).write_bytes(b"PK-not-really")
    import hashlib

    (pk / f"{E2E_PKG}.sha256").write_text(hashlib.sha256(b"PK-not-really").hexdigest())
    assert A.package_path(lab, E2E_PKG)[0] == pk / E2E_PKG
    (pk / f"{E2E_PKG}.sha256").write_text("0" * 64)
    assert "mismatch" in A.package_path(lab, E2E_PKG)[1]


def test_stager_zip_roundtrips_through_the_agent_extractor(tmp_path):
    src = tmp_path / "dist"
    (src / "_internal" / "runtime").mkdir(parents=True)
    (src / "Tavotto.exe").write_bytes(b"MZ")
    (src / "_internal" / "runtime" / "python.exe").write_bytes(b"MZ")
    z = W.build_e2e_package(src, "ab" * 20, "4242424", tmp_path)
    assert A.E2E_PACKAGE_RE.fullmatch(z.name) and z.name.startswith("tavotto-e2e-abababababab-r")
    lab = A.Lab(tmp_path / "lab")
    (lab.cache).mkdir(parents=True)
    shell, meta, err = A.e2e_extract_package(lab, z)
    assert err is None and (shell / "Tavotto.exe").is_file()
    assert (shell / "_internal" / "runtime" / "python.exe").is_file()
    assert meta["commit"] == "ab" * 20 and meta["run_id"] == "4242424"
    # 第二次不再解压（标记文件在）
    shell2, _, _ = A.e2e_extract_package(lab, z)
    assert shell2 == shell
    with pytest.raises(SystemExit):
        W.build_e2e_package(tmp_path / "empty", "ab" * 20, "1", tmp_path)


def test_stage_e2e_package_refuses_an_untrusted_run_before_downloading(monkeypatch):
    """包是这个提交编出的可执行文件、Lab 会照跑：送包前与 prepare 同一道可信度检查，不可信就拒、不下载不送。"""
    calls = []

    def fake_run(argv, **_k):
        calls.append(argv)
        if argv[:3] == ["gh", "run", "view"]:
            out = json.dumps({"headSha": "cd" * 20, "conclusion": "success"})
            return type("R", (), {"returncode": 0, "stdout": out, "stderr": ""})()
        return type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    def refuse(_ref):
        raise SystemExit("refused: 1 commit(s) not authored+committed by maintainer")

    monkeypatch.setattr(W.subprocess, "run", fake_run)
    monkeypatch.setattr(W, "resolve_trusted", refuse)
    with pytest.raises(SystemExit, match="refused"):
        W.admin_stage_e2e_package("4242424", None)
    assert not any(a[:3] == ["gh", "run", "download"] for a in calls)
    assert not any(a and a[0] in ("scp", "ssh") for a in calls)


def test_e2e_extract_refuses_path_traversal(tmp_path):
    import zipfile

    z = tmp_path / "tavotto-e2e-evil-r1.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("../escape.txt", "x")
    lab = A.Lab(tmp_path / "lab")
    lab.cache.mkdir(parents=True)
    shell, _, err = A.e2e_extract_package(lab, z)
    assert shell is None and "unsafe" in err
    assert not (tmp_path / "escape.txt").exists()


def test_e2e_failures_zip_only_takes_files_under_test_results(tmp_path):
    import zipfile

    tr = tmp_path / "test-results"
    (tr / "b").mkdir(parents=True)
    (tr / "b" / "trace.zip").write_bytes(b"t")
    (tr / "b" / "shot.png").write_bytes(b"p")
    (tr / "b" / "video.webm").write_bytes(b"v")
    outside = tmp_path / "secret.txt"
    outside.write_text("no")
    fails = [{"attachments": [str(tr / "b" / "trace.zip"), str(outside)]}]
    info = A.e2e_failures_zip(tmp_path, tr, fails)
    names = sorted(zipfile.ZipFile(tmp_path / A.E2E_FAILURES_ZIP_NAME).namelist())
    assert names == ["01/shot.png", "01/trace.zip", "index.txt"] and info["files"] == 2
    assert A.e2e_failures_zip(tmp_path, tr, [])["zip"] is None


def test_shot_command_serves_the_failures_zip_only_by_its_fixed_name(tmp_path):
    lab = A.Lab(tmp_path)
    ev = lab.runs / RUN / "evidence"
    ev.mkdir(parents=True)
    (ev / A.E2E_FAILURES_ZIP_NAME).write_bytes(b"PK\x03\x04zip")
    assert A.cmd_shot(lab, RUN, A.E2E_FAILURES_ZIP_NAME)["result"] == "passed"
    (ev / "other.zip").write_bytes(b"PK\x03\x04")
    assert A.cmd_shot(lab, RUN, "other.zip")["result"] == "error"
    (ev / A.E2E_FAILURES_ZIP_NAME).write_bytes(b"not a zip")
    assert A.cmd_shot(lab, RUN, A.E2E_FAILURES_ZIP_NAME)["result"] == "error"


def test_e2e_exe_task_fails_closed_without_its_pieces(tmp_path):
    lab = A.Lab(tmp_path)
    body = A.run_e2e_exe_task(lab, tmp_path, {}, E2E_PKG, "chromium", [], None, 1)
    assert body["result"] == "environment_unavailable" and "not staged" in body["summary"]
    assert (
        A.run_e2e_exe_task(lab, tmp_path, {}, E2E_PKG, "firefox", [], None, 1)["result"] == "error"
    )


# --------------------------------------------------------------------------- pro-license-smoke（真实 Pro 授权验收）
def _load_pro_license_smoke():
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "pro_license_smoke_script", WINLAB / "pro_license_smoke.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_pro_license_smoke_component_images_match_through_aliased_data_path(tmp_path):
    """数据目录以别名（8.3 短路径的同类：符号链接）给出、进程映像是真实路径时仍要认出；同前缀的兄弟目录不算。"""
    mod = _load_pro_license_smoke()
    real = tmp_path / "real-data"
    exe = real / "pro" / "1.0.0" / "tavotto-pro" / "tavotto-pro.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    sibling = tmp_path / "real-data2" / "tavotto-pro.exe"
    sibling.parent.mkdir()
    sibling.write_bytes(b"")
    alias = tmp_path / "alias-data"
    try:
        alias.symlink_to(real, target_is_directory=True)
    except OSError:
        pytest.skip("symlink unavailable")
    got = mod._images_under([str(exe), str(sibling), "", "  "], alias)
    assert got == [str(exe)]


def test_pro_license_smoke_scrubs_user_name_in_process_facts(monkeypatch):
    mod = _load_pro_license_smoke()
    monkeypatch.setattr(
        mod, "_list_processes", lambda: None
    )  # 与平台无关：Windows 上真实清单会带 processes
    assert (
        mod._scrub_user("C:\\Users\\Alice\\AppData\\Local\\Tavotto\\pro\\tavotto-pro.exe")
        == "C:\\Users\\<user>\\AppData\\Local\\Tavotto\\pro\\tavotto-pro.exe"
    )
    facts = mod._process_facts(Path("/tmp"))
    assert "data_canon" in facts and "processes" not in facts  # 非 Windows 只记目录


def test_pro_license_smoke_component_images_use_win32_listing_not_powershell(tmp_path, monkeypatch):
    """进程清单走 `_list_processes`（不经 PowerShell / WMI）；中文 + 空格的数据目录能认出，其他进程名与路径为空的不算。"""
    mod = _load_pro_license_smoke()
    data = tmp_path / "授权 验收" / "data"
    exe = data / "pro" / "1.0.0" / "tavotto-pro" / "tavotto-pro.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    rows = [
        (1, "tavotto-pro.exe", str(exe)),
        (2, "tavotto-pro.exe", ""),
        (3, "tavotto-pro-helper.exe", str(exe)),
    ]
    monkeypatch.setattr(mod, "_list_processes", lambda: rows)
    assert mod._component_images(data) == [str(exe)]
    assert mod._process_facts(data)["processes"][1]["path_empty"] is True
    monkeypatch.setattr(mod, "_list_processes", lambda: None)
    assert mod._component_images(data) is None


def test_pro_license_smoke_process_facts_records_query_error(tmp_path, monkeypatch):
    mod = _load_pro_license_smoke()

    def boom():
        raise OSError("access denied " + "x" * 400)

    monkeypatch.setattr(mod, "_list_processes", boom)
    err = mod._process_facts(tmp_path)["query_error"]
    assert err.startswith("OSError: access denied") and len(err) == 200


def test_pro_license_smoke_args_are_a_closed_set():
    t = A.TASKS["pro-license-smoke"]
    assert t.modes == ("copy", "seed-refresh") and t.networks == ("direct",)
    assert t.accepts_package and not t.accepts_tests and not t.needs_model_conf
    ok = A.validate_test_args(
        t, [], None, "direct", "Tavotto-1.0.0-Windows-Setup.exe", None, "copy"
    )
    assert ok is None
    assert "requires --package" in A.validate_test_args(t, [], None, "direct", None, None, "copy")
    assert "does not accept --from" in A.validate_test_args(
        t, [], None, "direct", "a.exe", "b.exe", "copy"
    )
    assert "does not accept --mode" in A.validate_test_args(
        t, [], None, "direct", "a.exe", None, "copy; calc"
    )
    assert "network" in A.validate_test_args(t, [], None, "trojan", "a.exe", None, "copy")
    # 授权来源只能是写死的闭集标签，没有自由路径通道
    assert {lab for lab, _ in A.pro_license_candidates(A.Lab(Path("/x")), {})} == {
        "hosted-smoke-state"
    }


def _license_dir(base: Path, key: bool = True, token: bool = True) -> Path:
    base.mkdir(parents=True, exist_ok=True)
    if key:
        (base / "device.key").write_bytes(b"k" * 32)
    if token:
        (base / "token.json").write_text("{}", encoding="utf-8")
    (base / "plate.json").write_text("{}", encoding="utf-8")  # 不在白名单：不许被拷走
    return base


def test_stage_pro_license_copies_only_the_pair(tmp_path):
    lab = A.Lab(tmp_path / "lab")
    _license_dir(A.hosted_smoke_state(lab) / "license")
    dest = tmp_path / "dest"
    got = A.stage_pro_license(lab, dest, "copy", {})
    assert got["ok"] and got["source"] == "hosted-smoke-state"
    assert sorted(p.name for p in dest.iterdir()) == ["device.key", "token.json"]
    # 报告里只有标签与布尔 / 不带路径与内容
    assert "lab" not in json.dumps(got["candidates"]).lower().replace("hosted-smoke-state", "")


def test_stage_pro_license_copy_needs_a_pair_but_seed_refresh_takes_the_seed(tmp_path):
    lab = A.Lab(tmp_path / "lab")
    _license_dir(A.hosted_smoke_state(lab) / "license", token=False)
    assert not A.stage_pro_license(lab, tmp_path / "d1", "copy", {})["ok"]
    assert not (tmp_path / "d1").exists()
    got = A.stage_pro_license(lab, tmp_path / "d2", "seed-refresh", {})
    assert got["ok"]
    assert [p.name for p in (tmp_path / "d2").iterdir()] == ["device.key"]
    # 种子字节数不对（不是 32）= 不算有
    (A.hosted_smoke_state(lab) / "license" / "device.key").write_bytes(b"k" * 5)
    assert not A.stage_pro_license(lab, tmp_path / "d3", "seed-refresh", {})["ok"]


def test_stage_pro_license_finds_the_default_data_dir(tmp_path):
    lab = A.Lab(tmp_path / "lab")
    local = tmp_path / "local"
    _license_dir(local / "Tavotto" / "license")
    got = A.stage_pro_license(lab, tmp_path / "dest", "copy", {"LOCALAPPDATA": str(local)})
    assert got["ok"] and got["source"] == "local-appdata"


def test_pro_license_task_without_a_license_is_environment_unavailable(tmp_path):
    import hashlib

    lab = A.Lab(tmp_path / "lab")
    pk = lab.cache / "packages"
    pk.mkdir(parents=True)
    (pk / "a.exe").write_bytes(b"MZ")
    (pk / "a.exe.sha256").write_text(hashlib.sha256(b"MZ").hexdigest())
    py = lab.venv_python()
    py.parent.mkdir(parents=True)
    py.write_bytes(b"")
    got = A.run_pro_license_task(lab, tmp_path / "run", {}, "a.exe", "copy")
    assert got["result"] == "environment_unavailable"
    assert "license_candidates" in got
    assert A.run_pro_license_task(lab, tmp_path / "run", {}, "a.exe", "x")["result"] == "error"


def test_pro_license_task_always_deletes_the_staged_copy(tmp_path, monkeypatch):
    import hashlib

    lab = A.Lab(tmp_path / "lab")
    pk = lab.cache / "packages"
    pk.mkdir(parents=True)
    (pk / "a.exe").write_bytes(b"MZ")
    (pk / "a.exe.sha256").write_text(hashlib.sha256(b"MZ").hexdigest())
    py = lab.venv_python()
    py.parent.mkdir(parents=True)
    py.write_bytes(b"")
    _license_dir(A.hosted_smoke_state(lab) / "license")
    run_dir = tmp_path / "run"
    (run_dir / "evidence").mkdir(parents=True)
    seen: dict = {}

    def fake_run(argv, cwd, env, prefix, timeout, stdin_data=None):
        src = Path(argv[argv.index("--license-src") + 1])
        seen["src_existed"] = (src / "device.key").is_file() and (src / "token.json").is_file()
        out = Path(argv[argv.index("--out") + 1])
        out.write_text(
            json.dumps({"result": "skipped", "checks": [{"check": "x", "result": "skipped"}]}),
            encoding="utf-8",
        )
        return {"exit_code": 1, "timed_out": False, "duration_s": 0.1}

    uninstalls: list = []
    monkeypatch.setattr(A, "uninstall_all", lambda: uninstalls.append(1) or True)
    monkeypatch.setattr(
        A,
        "install_package",
        lambda setup: {
            "ok": True,
            "shell": str(tmp_path / "S" / "Tavotto Setup.exe"),
            "version": "1.0.0",
        },
    )
    monkeypatch.setattr(A, "_find_sidecar", lambda shell: tmp_path / "S" / "Tavotto.exe")
    monkeypatch.setattr(A, "_run_logged", fake_run)
    got = A.run_pro_license_task(lab, run_dir, {}, "a.exe", "copy")
    assert seen["src_existed"]
    assert not (run_dir / "work" / "license-src").exists()
    # 驱动报 skipped（撤销没测）→ 整次不是 passed；执行器核对过副本已删
    assert got["result"] == "skipped"
    assert any(
        c["check"] == "agent_cleaned" and c["result"] == "passed"
        for c in got["pro_license_smoke"]["checks"]
    )
    assert len(uninstalls) == 2  # 装前一次、收尾一次


def test_pro_license_driver_never_passes_with_a_skipped_check():
    m = _load_pro_license_smoke()
    checks: list = []
    m._check(checks, "a", True)
    assert m._overall(checks) == "passed"
    m._check(checks, "quick_layout_undo", "skipped", reason="x")
    assert m._overall(checks) == "skipped"
    m._check(checks, "b", None)
    assert m._overall(checks) == "environment_unavailable"
    m._check(checks, "c", False)
    assert m._overall(checks) == "failed"
    assert m._overall([]) == "error"


def test_pro_license_driver_touches_no_destructive_or_ai_endpoint():
    """驱动只许调这几个端点：activate / release / checkout / usage 与任何内置 AI 都不在其中。"""
    import re

    src = (WINLAB / "pro_license_smoke.py").read_text(encoding="utf-8")
    paths = set(re.findall(r'api\.call\(\s*"(?:GET|POST)",\s*"(/api/[a-z/_-]+)"', src))
    assert paths == {
        "/api/license/status",
        "/api/license/refresh",
        "/api/panels",
        "/api/pro/quick-layout/plan",
        "/api/review/quota",
    }
    assert "TAVOTTO_NO_HOSTED_AI" in src


def test_pro_license_driver_tree_digest_sees_edits_and_ignores_hidden(tmp_path):
    m = _load_pro_license_smoke()
    (tmp_path / "a.py").write_text("1", encoding="utf-8")
    before = m._tree_digest(tmp_path)
    (tmp_path / ".tavotto").mkdir()
    (tmp_path / ".tavotto" / "x").write_text("y", encoding="utf-8")
    assert m._tree_digest(tmp_path) == before
    (tmp_path / "a.py").write_text("2", encoding="utf-8")
    assert m._tree_digest(tmp_path) != before


def test_pro_license_driver_cleans_license_copies_even_when_the_sidecar_never_starts(tmp_path):
    m = _load_pro_license_smoke()
    src = _license_dir(tmp_path / "src")
    ns = m.argparse.Namespace(
        sidecar=tmp_path / "missing.exe",
        license_src=src,
        mode="copy",
        repo=WINLAB.parents[1],
        work=tmp_path / "work",
        out=tmp_path / "out.json",
    )
    got = m.run(ns)
    assert got["result"] == "failed"
    assert any(c["check"] == "cleaned" and c["result"] == "passed" for c in got["checks"])
    assert not src.exists() and not (tmp_path / "work" / "授权 验收").exists()


def test_pro_license_smoke_check_calls_never_repeat_the_ok_parameter():
    """`_check(checks, name, ok, **facts)`：事实名再叫 `ok` 会 TypeError，驱动在记下排版结果前就退出（#2686 Codex）。"""
    import ast

    tree = ast.parse((WINLAB / "pro_license_smoke.py").read_text(encoding="utf-8"))
    calls = [
        n
        for n in ast.walk(tree)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "_check"
    ]
    assert calls
    for c in calls:
        assert "ok" not in {k.arg for k in c.keywords}, ast.unparse(c)[:120]


# --------------------------------------------------------------------------- startup-fault（TVD-3HE6）
import startup_fault_driver as SF  # noqa: E402

GOLDEN_SF = SF.load_goldens(ROOT)


def test_startup_fault_modes_are_the_drivers_modes():
    assert A.STARTUP_FAULT_MODES == SF.MODES
    assert set(SF.EXPECT) == set(SF.FAULTS) == set(SF.MODES) - {"all"}
    assert (ROOT / A.STARTUP_FAULT_DRIVER).is_file()


def test_startup_fault_takes_only_a_staged_frozen_package_and_a_registered_mode():
    t = A.TASKS["startup-fault"]
    ok = "tavotto-e2e-163aa2b79f-r49421204215.zip"
    assert A.validate_test_args(t, [], None, "direct", ok, None, "all") is None
    assert "requires --package" in A.validate_test_args(t, [], None, "direct")
    assert "bad package name" in A.validate_test_args(t, [], None, "direct", "Tavotto-setup.exe")
    assert "--from" in A.validate_test_args(t, [], None, "direct", ok, ok)
    assert "--mode" in A.validate_test_args(t, [], None, "direct", ok, None, "rm-rf")
    assert "network" in A.validate_test_args(t, [], None, "trojan", ok)


def _log(*lines: str) -> str:
    # 真实 sidecar.log：标记前后各有一个换行，夹在引擎自己的输出与堆栈之间，Windows 上是 CRLF
    return "\r\n".join(lines) + "\r\n"


def test_driver_reads_the_log_the_way_the_shell_does():
    text = _log(
        "",
        "TAVOTTO_STARTUP_PHASE=interpreter",
        "",
        "TAVOTTO_STARTUP_ERROR=dll_load",
        "Traceback (most recent call last):",
        "ImportError: DLL load failed while importing _lzma: TAVOTTO_STARTUP_ERROR=other",
        "TAVOTTO_STARTUP_ERROR=not-a-kind",
        "  TAVOTTO_STARTUP_ERROR=other",
        "TAVOTTO_STARTUP_PHASE=warp-drive",
    )
    m = SF.read_markers(text, GOLDEN_SF)
    assert m == {
        "phases": ["interpreter"],
        "last_phase": "interpreter",
        "kind": "dll_load",
        "detail": None,
    }
    line = SF.EXPECT_DETAIL["data-corrupt"]
    detail = GOLDEN_SF["detail_prefix"] + line
    assert SF.read_markers(_log("TAVOTTO_STARTUP_ERROR=other", detail), GOLDEN_SF)["detail"] == line
    twice = _log("TAVOTTO_STARTUP_ERROR=other", detail, "TAVOTTO_STARTUP_ERROR=other")
    assert SF.read_markers(twice, GOLDEN_SF)["detail"] is None, "细节只属于最后那次异常"
    assert (
        SF.read_markers(_log("x", "TAVOTTO_STARTUP_PHASE=interpreter"), GOLDEN_SF)["kind"] == "none"
    )
    assert SF.read_markers("", GOLDEN_SF)["last_phase"] == "none"


@pytest.mark.parametrize(
    ("scenario", "markers", "exit_code", "want"),
    [
        ("dll-corrupt", {"kind": "dll_load", "last_phase": "interpreter"}, 1, "passed"),
        ("dll-corrupt", {"kind": "other", "last_phase": "interpreter"}, 1, "failed"),
        ("dll-corrupt", {"kind": "dll_load", "last_phase": "interpreter"}, 0, "failed"),
        ("deny-load", {"kind": "dll_load", "last_phase": "interpreter"}, 1, "passed"),
        ("deny-load", {"kind": "permission", "last_phase": "interpreter"}, 1, "failed"),
        ("kill-mid-import", {"kind": "none", "last_phase": "interpreter"}, 1, "passed"),
        ("kill-mid-import", {"kind": "none", "last_phase": "imports_done"}, 1, "failed"),
        ("kill-mid-import", {"kind": "other", "last_phase": "interpreter"}, 1, "failed"),
    ],
)
def test_driver_judges_each_fault_on_kind_exit_code_and_phase(scenario, markers, exit_code, want):
    assert SF.judge(scenario, markers, exit_code)[0] == want


def test_driver_wants_the_exact_detail_for_a_corrupt_data_file():
    m = {"kind": "other", "last_phase": "interpreter", "detail": SF.EXPECT_DETAIL["data-corrupt"]}
    assert SF.judge("data-corrupt", m, 1)[0] == "passed"
    assert SF.judge("data-corrupt", dict(m, detail=None), 1)[0] == "failed"
    assert SF.judge("data-corrupt", dict(m, detail="Exception,-,-,-"), 1)[0] == "failed"


def test_driver_never_aggregates_a_non_pass_into_passed():
    p = {"id": "baseline", "status": "passed"}
    assert SF.aggregate([p, {"id": "a", "status": "passed"}])[0] == "passed"
    assert SF.aggregate([p, {"id": "a", "status": "skipped"}])[0] == "skipped"
    assert (
        SF.aggregate([p, {"id": "a", "status": "skipped"}, {"id": "b", "status": "failed"}])[0]
        == "failed"
    )
    assert SF.aggregate([{"id": "baseline", "status": "error"}])[0] == "error"
    assert SF.aggregate([])[0] == "error"


def test_agent_rejects_a_driver_report_that_does_not_add_up():
    sc = [{"id": "baseline", "status": "passed"}, {"id": "dll-corrupt", "status": "failed"}]
    assert A.startup_fault_result({"result": "failed", "scenarios": sc})[0] == "failed"
    assert A.startup_fault_result({"result": "passed", "scenarios": sc})[0] == "error"
    assert A.startup_fault_result({"result": "passed", "scenarios": []})[0] == "error"
    crashed = {"result": "error", "summary": "driver failed: Error: copy", "scenarios": []}
    assert A.startup_fault_result(crashed) == ("error", "driver failed: Error: copy")
    midway = {"result": "error", "error": "driver failed: PermissionError", "scenarios": sc[:1]}
    assert A.startup_fault_result(midway) == ("error", "driver failed: PermissionError")
    bad = [{"id": "baseline", "status": "great"}]
    assert A.startup_fault_result({"result": "passed", "scenarios": bad})[0] == "error"


def test_startup_fault_without_a_staged_package_or_driver_does_not_run(tmp_path):
    lab = A.Lab(tmp_path)
    body = A.run_startup_fault_task(lab, tmp_path, {}, "tavotto-e2e-x.zip", "all")
    assert body["result"] == "environment_unavailable"
    pk = lab.cache / "packages"
    pk.mkdir(parents=True)
    (pk / "tavotto-e2e-x.zip").write_bytes(b"zip")
    import hashlib

    (pk / "tavotto-e2e-x.zip.sha256").write_text(
        hashlib.sha256(b"zip").hexdigest(), encoding="ascii"
    )
    body = A.run_startup_fault_task(lab, tmp_path, {}, "tavotto-e2e-x.zip", "all")
    assert body["result"] == "not_run"
    assert (
        A.run_startup_fault_task(lab, tmp_path, {}, "tavotto-e2e-x.zip", "nope")["result"]
        == "error"
    )


@pytest.mark.skipif(os.name == "nt", reason="假 sidecar 用 POSIX 脚本")
def test_driver_baseline_reaches_serving_and_restores_nothing_it_did_not_touch(tmp_path):
    """端到端走一遍驱动（只到 baseline）：假 sidecar 照壳的读法写阶段标记，驱动要认出 serving、收掉进程、删掉拷贝。"""
    dist = tmp_path / "dist"
    (dist / "_internal").mkdir(parents=True)
    (dist / "_internal" / SF.VICTIM).write_bytes(b"MZ")
    exe = dist / "Tavotto.exe"
    exe.write_text(
        "#!/bin/sh\n"
        "printf '\\nTAVOTTO_STARTUP_PHASE=interpreter\\n' >&2\n"
        "printf '\\nTAVOTTO_STARTUP_PHASE=serving\\n' >&2\n"
        "sleep 30\n",
        encoding="utf-8",
    )
    exe.chmod(0o755)
    out = tmp_path / "out"
    work = tmp_path / "work"
    import contextlib
    import io

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        # 只跑 baseline：故障场景要 Windows（icacls / LoadLibrary），这里把它们换成空
        orig = SF.FAULTS
        SF.FAULTS = ()
        try:
            SF.main(
                [
                    "--dist",
                    str(dist),
                    "--repo",
                    str(ROOT),
                    "--work",
                    str(work),
                    "--out",
                    str(out),
                    "--mode",
                    "all",
                ]
            )
        finally:
            SF.FAULTS = orig
    report = json.loads(buf.getvalue().strip().splitlines()[-1])
    assert report["scenarios"][0]["id"] == "baseline"
    assert report["scenarios"][0]["status"] == "passed", report
    assert report["result"] == "passed"
    assert not (work / "Tavotto").exists()
    assert (dist / "_internal" / SF.VICTIM).read_bytes() == b"MZ"
    assert (out / "baseline-sidecar.log").is_file()


def test_driver_hello_carries_the_fields_the_shell_sends():
    msg = json.loads(SF.hello_line())
    sidecar = (ROOT / "src-tauri" / "src" / "sidecar.rs").read_text(encoding="utf-8")
    port_memory = (ROOT / "src-tauri" / "src" / "sidecar" / "port_memory.rs").read_text(
        encoding="utf-8"
    )
    assert '"nonce": nonce' in sidecar and '"parent_pid"' in sidecar
    assert (
        f'pub const HELLO_FIELD: &str = "{sorted(set(msg) - {"nonce", "parent_pid"})[0]}";'
        in port_memory
    )
    assert isinstance(msg["preferred_port"], int) and len(msg["nonce"]) == 32
