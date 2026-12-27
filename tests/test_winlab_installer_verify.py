"""Windows Lab 安装验收（`test installer`）三个漏洞的看护（质量体系升级第一期 ③，设计依据 Astra out2.md §2.2–2.5）。

A. 「干净环境」没有边界：开跑前无条件卸载一切 `Tavotto*`——现在先对账本，身份不明就整个任务停下、什么都不改。
B. 升级检查选错目录：`$dataDirs[0]`（通配取第一个，默认安装目录还与数据目录重叠）——现在只认精确名字。
C. 只收到部分成功步骤也能判通过：现在必需步骤集合 + `finished` 计数哨兵 + 退出码，缺任一项都不是 passed。

全部离线（macOS / Linux 可跑）：PowerShell 只如实逐步输出，判定都在 agent.py，由这里用合成的步骤记录、
目录布局与模拟输出覆盖。**PowerShell 本身在 Lab 上的真实行为（注册表、卸载器、文件散列）要上 Lab 实跑才能确认。**
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WINLAB = ROOT / "scripts" / "winlab"
sys.path.insert(0, str(ROOT / "scripts" / "ci"))
sys.path.insert(0, str(WINLAB))

import agent as A  # noqa: E402

PS = (WINLAB / "installer-check.ps1").read_text(encoding="utf-8")


# --------------------------------------------------------------------------- 合成的步骤记录
def _ok(name, detail="", **extra):
    return {"step": name, "ok": True, "detail": detail, "cause": "", **extra}


def good_run(upgrade: bool) -> list[dict]:
    """一次完整、全部通过的记录：必需步骤 + 升级时按放成功的标记补出 kept / cleanup + 收尾哨兵。"""
    names = A.installer_required_steps(upgrade)
    if upgrade:
        names += ["user-data-dir:data", "user-data-kept:config", "cleanup:marker:config"]
        names += ["user-data-kept:data", "cleanup:marker:data"]
    steps = []
    for n in names:
        detail = ""
        if n.startswith("registry:"):
            detail = "DisplayName=Tavotto DisplayVersion=" + (
                "1.0.0" if n.endswith("from") else "1.0.1"
            )
        steps.append(_ok(n, detail))
    steps.append(_ok("finished", f"steps={len(steps)}"))
    return steps


def judge(steps, upgrade=False, **kw):
    return A.judge_installer_steps(steps, upgrade=upgrade, **kw)


@pytest.mark.parametrize("upgrade", [False, True])
def test_complete_record_passes(upgrade):
    got = judge(good_run(upgrade), upgrade)
    assert got["result"] == "passed", got
    assert got["missing_steps"] == [] and got["incomplete"] == []


# --------------------------------------------------------------------------- 验收 2：截断
@pytest.mark.parametrize("upgrade", [False, True])
@pytest.mark.parametrize("cut", [1, 2, 3, 5])
def test_truncating_the_last_successful_steps_is_never_a_pass(upgrade, cut):
    steps = good_run(upgrade)[:-cut]
    got = judge(steps, upgrade)
    assert got["result"] != "passed"
    assert got["incomplete"], "the record must say why it is incomplete"
    # 剩下的步骤全是 ok：以前的判定在这里会给 passed（Astra 问题 C）
    assert all(s["ok"] for s in steps)


def test_a_missing_middle_step_is_not_a_pass_even_with_a_matching_finish():
    steps = [s for s in good_run(False) if s["step"] != "smoke:reinstall"]
    steps[-1] = _ok(
        "finished", f"steps={len(steps) - 1}"
    )  # 哨兵计数与剩下的吻合，但必需步骤少了一项
    got = judge(steps)
    assert got["result"] != "passed" and "smoke:reinstall" in got["missing_steps"]


def test_finish_count_mismatch_unreadable_line_and_bad_exit_each_block_a_pass():
    steps = good_run(False)
    wrong = steps[:-1] + [_ok("finished", "steps=3")]
    assert judge(wrong)["result"] != "passed"
    assert judge(steps, malformed=1)["result"] != "passed"
    assert judge(steps, exit_code=1)["result"] != "passed"
    assert judge(steps, exit_code=None)["result"] == "passed"  # 退出码拿不到不扣分：以哨兵为准
    assert judge(steps, timed_out=True)["result"] == "error"


def test_parser_counts_a_cut_off_json_line_as_malformed():
    text = "\n".join([json.dumps(_ok("install:new")), '{"step": "registry:new", "ok": tr'])
    steps, malformed = A.parse_installer_output(text)
    assert [s["step"] for s in steps] == ["install:new"] and malformed == 1
    # PowerShell 的杂散输出（不以 { 开头）不算坏行
    assert A.parse_installer_output("WARNING: x\n" + json.dumps(_ok("a")))[1] == 0


def test_an_aborted_script_is_failed_with_its_reason():
    steps = [
        _ok("preflight:identity"),
        _ok("install:new"),
        {"step": "aborted", "ok": False, "detail": "boom", "cause": ""},
        _ok("finished", "steps=3"),
    ]
    got = judge(steps)
    assert got["result"] in ("failed", "error") and "aborted" in got["summary"]


# --------------------------------------------------------------------------- 验收 1：安装身份
def inst(key="Tavotto", name="Tavotto", loc=r"C:\Users\lab\AppData\Local\Tavotto", ver="1.0.0"):
    return {"key": key, "DisplayName": name, "InstallLocation": loc, "DisplayVersion": ver}


LEDGER = [
    {
        "key": "Tavotto",
        "display_name": "Tavotto",
        "install_location": r"c:\users\lab\appdata\local\tavotto",
        "run_id": "r0",
    }
]


def test_preflight_accepts_only_what_the_ledger_vouches_for():
    assert A.installer_preflight([], [])["ok"]
    ok = A.installer_preflight([inst(loc=r'"C:\Users\lab\AppData\Local\Tavotto\"')], LEDGER)
    assert ok["ok"] and ok["owned_keys"] == ["Tavotto"]


@pytest.mark.parametrize(
    "existing",
    [
        inst(key="Tavotto Beta", name="Tavotto Beta"),  # 名字相近的别的产品线
        inst(loc=r"D:\Elsewhere\Tavotto"),  # 键名对、位置不对
        inst(name="Tavotto (portable)"),  # 键名对、显示名不对
        {"key": "Tavotto", "DisplayName": "Tavotto"},  # 没有安装位置
    ],
)
def test_preflight_stops_on_an_install_of_unknown_identity(existing):
    got = A.installer_preflight([existing], LEDGER)
    assert not got["ok"] and got["unknown"] == [existing]
    # 账本是空的（首次部署、账本丢了）：一样拦下，宁可停也不放行
    assert not A.installer_preflight([inst()], [])["ok"]


def _installer_lab(tmp_path, monkeypatch, installs, output, *, exit_code=0, ledger=None):
    lab = A.Lab(tmp_path / "lab")
    for d in (lab.cache / "packages", lab.state, lab.repo / "src-tauri"):
        d.mkdir(parents=True)
    lab.venv_python().parent.mkdir(parents=True)
    lab.venv_python().write_bytes(b"")
    import hashlib

    for name, body in (("new.exe", b"NEW"), ("old.exe", b"OLD")):
        (lab.cache / "packages" / name).write_bytes(body)
        (lab.cache / "packages" / f"{name}.sha256").write_text(hashlib.sha256(body).hexdigest())
    (lab.repo / "src-tauri" / "tauri.conf.json").write_text(json.dumps({"version": "1.0.1"}))
    if ledger is not None:
        (lab.state / A.INSTALLER_LEDGER_NAME).write_text(json.dumps({"entries": ledger}))
    calls = []

    def fake_run(argv, cwd, env, prefix, timeout, stdin_data=None):
        calls.append(argv)
        Path(f"{prefix}.stdout.log").write_text(output, encoding="utf-8")
        return {"exit_code": exit_code, "timed_out": False, "duration_s": 1.0}

    state = {"installs": installs}
    monkeypatch.setattr(A, "_run_logged", fake_run)
    monkeypatch.setattr(A, "_hkcu_tavotto_entries", lambda: list(state["installs"]))
    monkeypatch.setattr(A, "authenticode", lambda p: {"status": "NotSigned"})
    run_dir = lab.runs / "20261217T000000Z-abc123"
    (run_dir / "evidence").mkdir(parents=True)
    return lab, run_dir, calls, state


def test_unknown_existing_install_stops_the_task_before_anything_runs(tmp_path, monkeypatch):
    beta = inst(key="Tavotto Beta", name="Tavotto Beta", loc=r"C:\Beta")
    lab, run_dir, calls, _ = _installer_lab(tmp_path, monkeypatch, [beta], "", ledger=LEDGER)
    before = (lab.state / A.INSTALLER_LEDGER_NAME).read_text()
    got = A.run_installer_task(lab, run_dir, {}, "new.exe", None)
    assert got["result"] == "environment_unavailable" and "did not install" in got["summary"]
    assert calls == [], "the PowerShell check must not even start"
    assert (lab.state / A.INSTALLER_LEDGER_NAME).read_text() == before  # 账本也没动
    assert got["packages"]["new"]["sha256"]  # 被验包的散列照样留下


def test_powershell_only_uninstalls_owned_entries_and_gates_on_identity_first():
    assert "[string]$OwnedKeys" in PS and "Uninstall-All 'before' $true" in PS
    assert "Uninstall-All 'before'\n" not in PS  # 老写法：无条件卸载一切 Tavotto*
    body = PS[PS.index("New-Item -ItemType Directory -Force $Evidence") :]
    assert body.index("Test-Identity") < body.index("Uninstall-All 'before' $true")
    # 安装器记住的注册表位置也是「改动」：必须排在身份核对之后
    assert body.index("Test-Identity") < body.index("foreach ($mem in $Channels.Values.stateKey)")
    assert "if ($onlyOwned -and ($owned -notcontains $h.PSChildName)) { continue }" in PS


# --------------------------------------------------------------------------- 验收 3：数据目录
def test_pick_user_data_dir_never_takes_the_first_similar_name():
    root = r"C:\Users\lab\AppData\Roaming"
    decoys = ["Tavotto Beta", "tavotto-old", "com.tavotto.app", "TavottoCache"]
    for order in (decoys + ["Tavotto"], ["Tavotto"] + decoys, decoys[::-1] + ["Tavotto"]):
        path, note = A.pick_user_data_dir(order, root)
        assert path == root + r"\Tavotto" and note == "existing", order
    # 只有干扰目录：不选任何一个，指向精确名字（产品首次运行自己建）
    path, note = A.pick_user_data_dir(decoys, root)
    assert path == root + r"\Tavotto" and note.startswith("absent")
    # 区分大小写的文件系统上出现两个大小写不同的同名目录：身份不明，不挑
    assert A.pick_user_data_dir(["Tavotto", "tavotto"], root)[0] is None


def test_resolve_user_dirs_on_a_real_directory_layout(tmp_path):
    appdata, local = tmp_path / "Roaming", tmp_path / "Local"
    for d in ("Tavotto Beta", "Another", "com.tavotto.x"):  # 排序在前的干扰目录
        (appdata / d).mkdir(parents=True)
        (local / d).mkdir(parents=True)
    (appdata / "Tavotto").mkdir()
    got = A.resolve_installer_user_dirs({"APPDATA": str(appdata), "LOCALAPPDATA": str(local)})
    assert Path(got["config"][0].replace("\\", "/")).name == "Tavotto"
    assert got["config"][1] == "existing" and got["data"][1].startswith("absent")
    assert A.resolve_installer_user_dirs({})["config"][0] is None


def test_powershell_no_longer_picks_data_dir_by_wildcard():
    assert "$dataDirs[0]" not in PS and "-like 'com.tavotto*'" not in PS
    assert "Place-State $pair[1] $pair[0] $old.loc" in PS
    # 与安装目录重叠的目录不放标记（默认安装目录就是 %LOCALAPPDATA%\Tavotto），记 noted 而不是假装核过
    assert "overlaps the install dir" in PS and "'noted'" in PS


# --------------------------------------------------------------------------- 验收 4：升级后核实
def test_upgrade_verifies_target_version_single_entry_and_both_states():
    steps = good_run(True)
    assert judge(steps, True)["result"] == "passed"
    for broken in (
        "target-version",
        "uninstall-entry-single",
        "user-data-kept:config",
        "state-key-kept",
    ):
        bad = [dict(s, ok=False) if s["step"] == broken else s for s in steps]
        got = judge(bad, True)
        assert got["result"] == "failed" and broken in got["summary"], broken


def test_target_version_that_could_not_be_checked_is_unverified_not_passed():
    steps = [
        dict(s, ok=False, cause="unverified") if s["step"] == "target-version" else s
        for s in good_run(True)
    ]
    got = judge(steps, True)
    assert got["result"] == "not_run" and "target-version" in got["unverified_steps"]


def test_data_dir_overlap_is_noted_but_the_config_state_still_has_to_hold():
    steps = []
    for s in good_run(True):
        if s["step"] in ("user-data-kept:data", "cleanup:marker:data"):
            continue
        if s["step"] == "user-data-dir:data":
            s = dict(s, ok=False, cause="noted")
        steps.append(s)
    steps[-1] = _ok("finished", f"steps={len(steps) - 1}")
    got = judge(steps, True)
    assert got["result"] == "passed" and "user-data-dir:data" in got["unverified_steps"]
    # config 标记没放成（或放了没读回）：不是 passed
    no_cfg = [s for s in steps if s["step"] != "user-data-kept:config"]
    no_cfg[-1] = _ok("finished", f"steps={len(no_cfg) - 1}")
    assert judge(no_cfg, True)["result"] != "passed"


def test_expected_version_comes_from_the_checked_out_conf(tmp_path, monkeypatch):
    lab, *_ = _installer_lab(tmp_path, monkeypatch, [], "")
    assert A.expected_target_version(lab) == "1.0.1"
    (lab.repo / "src-tauri" / "tauri.conf.json").write_text("{")
    assert A.expected_target_version(lab) is None


def test_powershell_checks_target_version_and_marker_hash_and_cleans_up():
    for needle in (
        "'target-version' (Test-TargetVersion $new.reg.DisplayVersion $ExpectVersion $channel.id)",
        "return $registry -eq $expected",
        "Get-FileHash $st.file -Algorithm SHA256",
        '"user-data-kept:$($st.name)"',
        '"cleanup:marker:$($st.name)"',
        "$sameLoc",
    ):
        assert needle in PS, needle


# --------------------------------------------------------------------------- 验收 5：留痕
def test_report_carries_packages_shas_versions_cleanup_and_unverified(tmp_path, monkeypatch):
    steps = good_run(True)
    out = "\n".join(json.dumps(s) for s in steps) + "\n"
    lab, run_dir, calls, _ = _installer_lab(tmp_path, monkeypatch, [], out, ledger=[])
    got = A.run_installer_task(
        lab, run_dir, {"APPDATA": "", "LOCALAPPDATA": ""}, "new.exe", "old.exe"
    )
    assert got["result"] == "passed", got["summary"]
    import hashlib

    assert got["packages"]["new"] == {
        "name": "new.exe",
        "sha256": hashlib.sha256(b"NEW").hexdigest(),
        "version": "1.0.1",
    }
    assert got["packages"]["from"]["sha256"] == hashlib.sha256(b"OLD").hexdigest()
    assert got["packages"]["from"]["version"] == "1.0.0"
    assert got["target_version"] == "1.0.1" and "-ExpectVersion" in calls[0]
    assert calls[0][calls[0].index("-RunId") + 1] == run_dir.name
    assert (
        got["cleanup"]["installs_left"] == []
        and got["cleanup"]["steps"]["registry-clean:after"] is True
    )
    assert got["steps"] and "step_status" in got and "unverified_steps" in got


def test_ledger_records_what_is_left_so_the_next_run_can_reconcile(tmp_path, monkeypatch):
    left = inst()
    lab, run_dir, _, _ = _installer_lab(tmp_path, monkeypatch, [], "", ledger=[])
    monkeypatch.setattr(A, "_hkcu_tavotto_entries", lambda: [left])
    # 运行前机器干净（安装列表在预检时为空）；运行后 _hkcu 返回一条：它是这次装的，进账本
    calls = iter([[], [left]])
    monkeypatch.setattr(A, "_hkcu_tavotto_entries", lambda: next(calls))
    A.run_installer_task(lab, run_dir, {}, "new.exe", None)
    entries = A.read_installer_ledger(lab)
    assert entries and entries[0]["key"] == "Tavotto" and entries[0]["run_id"] == run_dir.name
    assert A.installer_preflight([left], entries)["ok"]  # 下次对账认得它


# --------------------------------------------------------------------------- 兼容：旧包不认识新参数
def test_old_package_rejecting_new_smoke_arguments_is_not_an_upgrade_failure():
    steps = good_run(True)
    tail = "::error:: ssl selftest failed: error: unrecognized arguments: --ssl-selftest"
    steps = [
        dict(s, ok=False, detail=f"exit=1 log_tail={tail}") if s["step"] == "smoke:from" else s
        for s in steps
    ]
    got = judge(steps, True)
    assert got["result"] == "environment_unavailable"
    assert "validator compatibility" in got["summary"] and "smoke:from" in got["unverified_steps"]
    # 同一步骤因别的原因失败：仍是产品失败
    real = [
        dict(s, ok=False, detail="exit=1 log_tail=Traceback ... ImportError numpy")
        if s["step"] == "smoke:from"
        else s
        for s in good_run(True)
    ]
    assert judge(real, True)["result"] == "failed"
    # 新包上的同样报错不享受这个豁免（新包必须认得自己仓库的脚本）
    new_bad = [
        dict(s, ok=False, detail=f"log_tail={tail}") if s["step"] == "smoke:new" else s
        for s in good_run(True)
    ]
    assert judge(new_bad, True)["result"] == "failed"


# --------------------------------------------------------------------------- 按通道取名字（ADR 0234）
def _channel_harness(tmp_path: Path, body: str) -> list[dict]:
    """从脚本里按 AST 取出通道表与被测函数，原样执行；回它发出的步骤记录。"""
    pwsh = shutil.which("pwsh")
    if not pwsh:
        pytest.skip("pwsh not installed")
    harness = tmp_path / "harness.ps1"
    harness.write_text(
        "$ErrorActionPreference = 'Stop'\n"
        "$e=$null;$t=$null\n"
        f"$ast=[System.Management.Automation.Language.Parser]::ParseFile('{WINLAB / 'installer-check.ps1'}',[ref]$t,[ref]$e)\n"
        "$ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.AssignmentStatementAst] -and "
        "$n.Left.Extent.Text -eq '$Channels' }, $true) | ForEach-Object { . ([scriptblock]::Create($_.Extent.Text)) }\n"
        "$ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and "
        "$n.Name -in 'Emit','Resolve-Channel','Test-TargetVersion','Check-Hosts' }, $true) | "
        "ForEach-Object { . ([scriptblock]::Create($_.Extent.Text)) }\n"
        "$script:EmitCount = 0\n" + body,
        encoding="utf-8",
    )
    home = tmp_path / "home"
    home.mkdir()
    out = subprocess.run(
        [pwsh, "-NoProfile", "-NonInteractive", "-File", str(harness)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        env={**os.environ, "HOME": str(home), "USERPROFILE": str(home)},
    )
    assert out.returncode == 0, out.stdout + out.stderr
    return A.parse_installer_output(out.stdout)[0]


@pytest.mark.parametrize(
    ("display", "package", "ok", "channel"),
    [
        ("Tavotto", "Tavotto-1.0.3-Windows-Setup.exe", True, "stable"),
        ("Tavotto Beta", "Tavotto-Beta-1.0.3-beta.152-Windows-Setup.exe", True, "beta"),
        ("Tavotto Beta", "renamed.exe", True, "beta"),
        # 正式版的包名装出了测试版：红，不许因此改按测试版的判据过关
        ("Tavotto Beta", "Tavotto-1.0.3-Windows-Setup.exe", False, "beta"),
        ("Tavotto", "Tavotto-Beta-1.0.3-Windows-Setup.exe", False, "stable"),
    ],
)
def test_channel_comes_from_the_installed_package_and_the_file_name_must_agree(
    tmp_path, display, package, ok, channel
):
    (step,) = _channel_harness(
        tmp_path,
        f"$null = Resolve-Channel @{{ reg = @{{ DisplayName = '{display}' }} }} '{package}' 'new'\n",
    )
    assert step["step"] == "channel:new" and step["ok"] is ok, step
    assert step["detail"].startswith(f"channel={channel} ")


def test_target_version_and_state_key_per_channel(tmp_path):
    cases = [
        ("1.0.3", "stable", True),
        ("1.0.3-beta.152", "stable", False),
        ("1.0.3-beta.152", "beta", True),
        ("1.0.3", "beta", True),
        ("1.0.4-beta.152", "beta", False),
        ("1.0.3-rc.1", "beta", False),
    ]
    body = "".join(
        f"Emit 'v{i}' (Test-TargetVersion '{reg}' '1.0.3' '{ch}') ''\n"
        for i, (reg, ch, _) in enumerate(cases)
    )
    body += "foreach ($n in 'Tavotto','Tavotto Beta') { Emit \"key:$n\" $true $Channels[$n].stateKey }\n"
    body += "Emit 'keys' $true ((@($Channels.Values.stateKey) | Sort-Object) -join ';')\n"
    got = {s["step"]: s for s in _channel_harness(tmp_path, body)}
    assert [got[f"v{i}"]["ok"] for i in range(len(cases))] == [c[2] for c in cases]
    stable, beta = r"HKCU:\Software\Tavotto\Tavotto", r"HKCU:\Software\Tavotto\Tavotto Beta"
    assert got["key:Tavotto"]["detail"] == stable and got["key:Tavotto Beta"]["detail"] == beta
    assert got["keys"]["detail"] == f"{stable};{beta}"


@pytest.mark.skipif(sys.platform == "win32", reason="假的安装器 / CLI 是 POSIX 脚本")
@pytest.mark.parametrize(
    ("channel", "behaviour", "want"),
    [
        ("Tavotto", "writes", [True, True, True]),
        ("Tavotto", "refuses", [False, False, True]),
        ("Tavotto Beta", "refuses", [True, True, True]),
        ("Tavotto Beta", "writes", [False, False, False]),
        # 回了 beta_channel 却还是改了配置
        ("Tavotto Beta", "refuses-but-touches", [False, False, False]),
        # 中文 Windows 上说明文字解码后乱码、吃掉了收尾引号：错误码照样要读出来（2026-12-26 Lab 真机）
        ("Tavotto Beta", "refuses-garbled", [True, True, True]),
        ("Tavotto Beta", "refuses-otherwise", [False, True, True]),
    ],
)
def test_editor_steps_per_channel(tmp_path, channel, behaviour, want):
    """测试版那一步是断言「回 beta_channel 且配置一个字节没动」，不是跳过。"""
    inst = tmp_path / "inst"
    side = inst / "sidecar" / "Tavotto"
    side.mkdir(parents=True)

    def script(path: Path, body: str) -> None:
        path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
        path.chmod(0o755)

    cfg = '"$USERPROFILE/.cursor/mcp.json"'
    write = f'f={cfg}; printf \'{{"mcpServers":{{"other":{{}},"tavotto":{{}}}}}}\' > "$f"\n'
    refuse = 'echo \'{"ok": false, "error_code": "beta_channel"}\'\nexit 1\n'
    cli = {
        "writes": write,
        "refuses": refuse,
        "refuses-but-touches": f"echo >> {cfg}\n" + refuse,
        "refuses-garbled": 'echo \'{"ok": false, "steps": [{"detail": "Tavotto Beta 涓嶆帴鍏?, '
        '"error_code": "beta_channel"}], "error_code": "beta_channel"}\'\nexit 1\n',
        "refuses-otherwise": refuse.replace("beta_channel", "write_failed"),
    }[behaviour]
    script(side / "tavotto-cli.exe", cli)
    # 手动升级：旧卸载器跑过 = 按通道的目录里出现记号
    marker_dir = f'"$USERPROFILE/AppData/Roaming/{channel}"'
    script(
        tmp_path / "setup.exe", f"mkdir -p {marker_dir}; echo x > {marker_dir}/reinstall-marker\n"
    )
    drop = f'f={cfg}; printf \'{{"mcpServers":{{"other":{{}}}}}}\' > "$f"\n'
    script(inst / "uninstall.exe", (drop if behaviour == "writes" else "") + 'rm -- "$0"\n')
    steps = _channel_harness(
        tmp_path,
        f"$Evidence = '{tmp_path}'\n$Setup = '{tmp_path / 'setup.exe'}'\n"
        f"Check-Hosts '{side / 'Tavotto.exe'}' '{inst}' $Channels['{channel}']\n",
    )
    assert [s["step"] for s in steps] == [
        "hosts-connected",
        "hosts-kept:manual-upgrade",
        "hosts-removed:uninstall",
    ]
    assert [s["ok"] for s in steps] == want, steps


def test_agent_hands_both_channels_dirs_to_the_script():
    env = {"APPDATA": r"C:\R", "LOCALAPPDATA": r"C:\L"}
    got = A.resolve_installer_user_dirs(
        env, listdir=lambda root: ["Tavotto", "Tavotto Beta"], expected="Tavotto Beta"
    )
    assert got["config"][0] == r"C:\R\Tavotto Beta" and got["data"][0] == r"C:\L\Tavotto Beta"
    assert "channel:new" in A.installer_required_steps(False)
    assert "channel:from" in A.installer_required_steps(True)
    for name in ("-BetaConfigDir", "-BetaDataDir"):
        assert f'"{name}"' in (WINLAB / "agent.py").read_text(encoding="utf-8")
        assert f"${name[1:]}" in PS


# --------------------------------------------------------------------------- PowerShell ↔ Python 对拍
def _emitted_prefixes() -> set[str]:
    """PS 里所有 Emit 的步骤名，把 `$label` / `${rel}` 之类的插值记成占位。"""
    return set(re.findall(r"Emit\s+['\"]([^'\"\s]+)['\"]?", PS))


def test_every_required_step_is_emitted_by_the_script():
    emitted = _emitted_prefixes()
    for upgrade in (False, True):
        for name in A.installer_required_steps(upgrade):
            kind = name.split(":")[0]
            assert any(e.split(":")[0] == kind for e in emitted), (
                f"{name}: no Emit for '{kind}' in installer-check.ps1"
            )
    # 带标签的名字必须真的按标签区分（以前三次布局检查都叫同一个 bundled:<rel>，缺一次也看不出来）
    assert 'Emit "bundled:${rel}:$label"' in PS
    assert "Emit 'finished' $true \"steps=$($script:EmitCount)\"" in PS
    assert PS.rstrip().endswith("exit 0")
    assert PS.index("Emit 'finished'") > PS.index("} catch {")


def test_script_is_ascii_and_parses_when_powershell_is_available():
    assert all(b < 128 for b in PS.encode("utf-8"))
    pwsh = shutil.which("pwsh")
    if not pwsh:
        pytest.skip("pwsh not installed: syntax check runs where it is")
    cmd = (
        "$e=$null;$t=$null;[void][System.Management.Automation.Language.Parser]::ParseFile("
        f"'{WINLAB / 'installer-check.ps1'}',[ref]$t,[ref]$e);$e.Count"
    )
    out = subprocess.run(
        [pwsh, "-NoProfile", "-Command", cmd],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    assert out.stdout.strip() == "0", out.stdout + out.stderr


@pytest.mark.parametrize("upgrade", [False, True])
def test_no_required_step_depends_on_an_entry_check_hosts_already_removed(upgrade):
    """Codex #3045 P1：成功的运行里 Check-Hosts 已经跑了卸载程序，之后的 Uninstall-All 'after' 只剩
    registry-clean:after，不会发 uninstall:after。把它列为必需会让每一次真跑都判 failed。

    good_run 由必需步骤生成，抓不到这类「脚本实际不发」的必需步骤，所以这里对着脚本本身核：
    脚本在 Uninstall-All 'after' 之前先 Check-Hosts（卸载），uninstall:<label> 只在还有卸载项时才发。
    """
    text = (WINLAB / "installer-check.ps1").read_text(encoding="utf-8")
    assert text.index("Check-Hosts $paths.side") < text.index("Uninstall-All 'after'")
    req = A.installer_required_steps(upgrade)
    assert "uninstall:after" not in req
    assert {"hosts-removed:uninstall", "registry-clean:after"} <= set(req)
