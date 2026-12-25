"""正式版与测试版并存检查（ADR 0234 第 2 期）的看护：脚本、Windows Lab 执行器、每晚 CI 三处说的是同一件事。

真装真卸只在 Windows 上发生（nightly 的 beta-coexist、Lab 的 `coexist`）；这里看的是「步骤少发一条 / 名单漂了 /
夜跑悄悄不判了」这类让检查空转的改动。
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WINLAB = ROOT / "scripts" / "winlab"
sys.path[:0] = [str(WINLAB), str(ROOT / "scripts" / "ci")]
import agent as A  # noqa: E402

import winlab as W  # noqa: E402
from tavotto.engine import brand, license  # noqa: E402

PS = (WINLAB / "coexist-check.ps1").read_text(encoding="utf-8")
_IDS = {"$S": "stable", "$B": "beta"}


def _script_steps() -> list[str]:
    """按出现顺序取出脚本主体会发的步骤名（函数定义里的模板与 before / aborted / finished 除外）。"""
    body = PS[PS.index("New-Item -ItemType Directory -Force $Evidence") :]
    out: list[str] = []
    pat = re.compile(
        r"(?P<app>\b(?:Un)?[Ii]nstall) '(?P<rnd>r\d[\w-]*)' (?P<which>\$[SB])\b"
        r"|\b(?:Emit|Start-App|Stop-App|Test-StableOwns|Test-License|Test-Untouched) '(?P<step>[^']+)'"
    )
    for m in pat.finditer(body):
        if m["step"]:
            out.append(m["step"])
        else:
            kind, which = m["app"].lower(), _IDS[m["which"]]
            out.append(f"{m['rnd']}:{kind}:{which}")
            if kind == "install":
                out.append(f"{m['rnd']}:identity:{which}")
    return [s for s in out if s not in ("aborted", "finished")]


def _good() -> list[dict]:
    steps = [{"step": s, "ok": True, "detail": "", "cause": ""} for s in A.COEXIST_STEPS]
    return [*steps, {"step": "finished", "ok": True, "detail": f"steps={len(steps)}", "cause": ""}]


def _judge(steps, **kw):
    return A.judge_installer_steps(steps, upgrade=False, required_steps=A.COEXIST_STEPS, **kw)


def test_the_executor_requires_exactly_what_the_script_emits():
    steps = _script_steps()
    assert len(steps) == len(set(steps)) and sorted(steps) == sorted(A.COEXIST_STEPS)


def test_both_orders_and_both_departures_are_covered():
    steps = _script_steps()
    at = steps.index
    assert at("r1:install:stable") < at("r1:install:beta") < at("r1:uninstall:beta")
    assert at("r1:uninstall:beta") < at("r1:start:stable-after") < at("r1:uninstall:stable")
    # 卸测试版时正式版与编辑器必须还开着（中间一停，卸载器结束它们也看不出来）
    used = steps[at("r1:editor-connected") : at("r1-inuse:stable-running:beta-uninstalled")]
    assert "r1-inuse:uninstall:beta" in used and "r1:stop:stable" not in used
    assert at("r1-inuse:stable-running:beta-uninstalled") < at("r1:stop:stable")
    assert PS.index("Uninstall 'r1-inuse' $B") < PS.index(
        "$editor.Kill($true); $editor.WaitForExit"
    )
    assert at("r2:install:beta") < at("r2:install:stable") < at("r2:uninstall:stable")
    assert at("r2:uninstall:stable") < at("r2:start:beta-after") < at("r2:uninstall:beta")


def test_a_complete_record_passes_and_a_shortened_one_does_not():
    assert _judge(_good())["result"] == "passed"
    for i in range(len(A.COEXIST_STEPS)):
        steps = _good()
        del steps[i]
        steps[-1]["detail"] = f"steps={len(steps) - 1}"  # 计数也对得上：只有名单能发现少了一条
        got = _judge(steps)
        assert got["result"] == "failed" and got["missing_steps"] == [A.COEXIST_STEPS[i]]
    red = _good()
    red[5]["ok"] = False
    assert _judge(red, exit_code=1)["result"] == "failed"


def test_script_names_match_the_product():
    beta = brand.display_name(brand.CHANNEL_BETA)
    assert (
        f"New-App 'stable' '{brand.PRODUCT_NAME}' '{brand.desktop_bundle_id('stable')}' $Stable"
        in PS
    )
    assert f"New-App 'beta' '{beta}' '{brand.desktop_bundle_id('beta')}' $Beta" in PS
    assert f"{license.DIR_NAME}\\coexist-marker.txt" in PS
    # 数据目录被改指时两版会落到同一处，检查恒绿
    assert "'TAVOTTO_DATA_DIR', 'TAVOTTO_CONFIG_DIR'" in PS


def test_script_is_ascii_and_parses():
    assert PS.isascii()
    pwsh = shutil.which("pwsh")
    if not pwsh:
        pytest.skip("pwsh not installed: syntax check runs where it is")
    cmd = (
        "$e=$null;$t=$null;[void][System.Management.Automation.Language.Parser]::ParseFile("
        f"'{WINLAB / 'coexist-check.ps1'}',[ref]$t,[ref]$e);$e.Count"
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


def test_a_failed_step_reaches_the_exit_code():
    """夜跑只看退出码：失败计数断了，红的步骤也是绿的一晚。"""
    assert "if (-not $ok) { $script:Failed++ }" in PS
    assert PS.rstrip().endswith("exit $(if ($script:Failed) { 1 } else { 0 })")


def test_nightly_runs_the_same_script_on_both_packages():
    yaml = pytest.importorskip("yaml")
    wf = yaml.safe_load((ROOT / ".github/workflows/nightly.yml").read_text(encoding="utf-8"))
    job = wf["jobs"]["beta-coexist"]
    assert "if" not in job and "needs" not in job and "continue-on-error" not in job
    runs = [s for s in job["steps"] if "coexist-check.ps1" in s.get("run", "")]
    assert len(runs) == 1 and "if" not in runs[0] and "continue-on-error" not in runs[0]
    assert 'if ($LASTEXITCODE -ne 0) { throw "并存检查没过' in runs[0]["run"]
    build = next(s["run"] for s in job["steps"] if "build_desktop.py" in s.get("run", ""))
    assert '"stable", "beta"' in build and "--channel $channel" in build


def test_lab_task_needs_both_packages_and_ships_the_script():
    import inspect

    task = A.TASKS["coexist"]
    assert "requires --from" in A.validate_test_args(task, [], None, "direct", "beta.exe")
    assert A.validate_test_args(task, [], None, "direct", "beta.exe", "stable.exe") is None
    assert "coexist-check.ps1" in inspect.getsource(W.admin_deploy_agent)


@pytest.mark.parametrize("known", [False, True])
def test_lab_task_stops_on_an_install_it_does_not_own(tmp_path, monkeypatch, known):
    lab = A.Lab(tmp_path / "lab")
    entry = {"key": "Tavotto Beta", "DisplayName": "Tavotto Beta", "InstallLocation": r"C:\x"}
    calls: list[list[str]] = []
    pkg = tmp_path / "p.exe"
    pkg.write_bytes(b"x")
    monkeypatch.setattr(A, "package_path", lambda _lab, _name: (pkg, None))
    monkeypatch.setattr(A, "_hkcu_tavotto_entries", lambda: [entry])
    if known:
        A.write_installer_ledger(lab, "earlier", [entry])

    def run(argv, _cwd, _env, out, _timeout):
        calls.append(argv)
        Path(f"{out}.stdout.log").parent.mkdir(parents=True, exist_ok=True)
        text = "\n".join(json.dumps(s) for s in _good())
        Path(f"{out}.stdout.log").write_text(text, encoding="utf-8")
        return {"exit_code": 0}

    monkeypatch.setattr(A, "_run_logged", run)
    got = A.run_coexist_task(lab, tmp_path / "run", {}, "b.exe", "s.exe")
    if known:
        assert got["result"] == "passed"
        assert calls[0][calls[0].index("-OwnedKeys") + 1] == "Tavotto Beta"
    else:
        assert got["result"] == "environment_unavailable" and not calls
