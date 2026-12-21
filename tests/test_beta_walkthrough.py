"""`scripts/beta_walkthrough.py` 的结论口径（不起后端、不起浏览器）。

最要紧的一条：**未执行不能冒充通过**——最后一行要数出三种结论各几步，退出码只在全部通过时为 0。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "beta_walkthrough", ROOT / "scripts" / "beta_walkthrough.py"
)
bw = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = bw
_spec.loader.exec_module(bw)


def _results(*statuses: str) -> list:
    return [bw.StepResult(f"s{i}", f"步骤{i}", st, "x") for i, st in enumerate(statuses)]


def test_summary_counts_all_three_outcomes(tmp_path):
    summary = bw.write_report(
        tmp_path,
        _results(bw.PASS, bw.FAIL, bw.SKIP, bw.SKIP),
        {"target": "t", "when": "w", "work": "k"},
    )
    assert summary == "通过 1 / 未通过 1 / 未执行 2（共 4 步）"
    assert "| 步骤2 | 未执行 |" in (tmp_path / "report.md").read_text(encoding="utf-8")


def test_unreported_step_defaults_to_not_executed_never_passed():
    assert bw.StepResult("x", "y").status == bw.SKIP


def test_disconnect_step_is_failed_when_the_fake_cli_saw_a_logout():
    ok = [bw.StepResult("ai-disconnect", "断开", bw.PASS, "界面说断开了")]
    bw.post_check(ok, ["claude --version", "claude auth status"])
    assert ok[0].status == bw.PASS
    bad = [bw.StepResult("ai-disconnect", "断开", bw.PASS, "界面说断开了")]
    bw.post_check(bad, ["claude auth logout"])
    assert bad[0].status == bw.FAIL and "logout" in bad[0].detail


def test_step_ids_match_the_driver():
    """步骤清单的出处在 Python 侧，驱动里同名函数实现它：两边 id 对得上。"""
    driver = (ROOT / "scripts" / "beta_walkthrough_ui.mjs").read_text(encoding="utf-8")
    for sid in bw.STEP_IDS:
        assert f"'{sid}':" in driver, sid


def test_hardcoded_onboarding_state_matches_e2e_fixtures():
    """驱动把「新手引导走完」写死（纪元与提示种类）：与 `web/e2e/fixtures.ts` 同一份，纪元变了这里要跟，否则引导盖住页面。"""
    import re

    fx = (ROOT / "web" / "e2e" / "fixtures.ts").read_text(encoding="utf-8")
    drv = (ROOT / "scripts" / "beta_walkthrough_ui.mjs").read_text(encoding="utf-8")
    flow = re.search(r"ONBOARDING_FLOW_VERSION = (\d+)", fx).group(1)
    assert re.search(rf"flowVersion: {flow}\b", drv), f"驱动里的 flowVersion 不是 e2e 的 {flow}"
    hints = re.findall(
        r"'([a-z_]+)'", re.search(r"CARD_HINTS = \[(.*?)\] as const", fx, re.S).group(1)
    )
    mine = re.findall(r"'([a-z_]+)'", re.search(r"const HINTS = \[(.*?)\]", drv, re.S).group(1))
    assert hints == mine


def test_resolve_backend_rejects_a_missing_package(tmp_path):
    with pytest.raises(SystemExit):
        bw.resolve_backend(str(tmp_path / "Nope.app"), False, sys.executable)
    with pytest.raises(SystemExit):
        bw.resolve_backend(None, False, sys.executable)


def test_backend_environment_is_isolated(tmp_path, monkeypatch):
    """起后端之前的环境：数据 / 配置 / HOME 都在临时目录里，硬开关全开，外面的 TAVOTTO_* 与 AI 密钥不带进去。"""
    monkeypatch.setenv("TAVOTTO_CONFIG_DIR", "/should/not/leak")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-not-leak")
    captured = {}

    class FakePopen:
        def __init__(self, cmd, env=None, **kw):
            captured["env"], captured["cmd"] = env, cmd

        def poll(self):
            return 0

    monkeypatch.setattr(bw.subprocess, "Popen", FakePopen)
    work = tmp_path / "w"
    work.mkdir()
    b = bw.Backend(["tavotto"], {}, work, work / "p", 1234, work / "bin")
    env = captured["env"]
    for k in ("HOME", "TAVOTTO_CONFIG_DIR", "TAVOTTO_DATA_DIR", "APPDATA", "LOCALAPPDATA"):
        assert str(work) in env[k], k
    assert all(env[k] == "1" for k in bw.HARD_OFF)
    assert "ANTHROPIC_API_KEY" not in env
    assert env["PATH"].startswith(str(work / "bin"))
    import json

    cfg = json.loads((work / "config" / "config.json").read_text(encoding="utf-8"))
    assert cfg["updates"]["auto_check"] is False  # 不许自己去查更新（联网，还会弹窗盖住界面）
    b._log.close()


def test_backend_auth_bypass_is_default_and_real_auth_is_opt_in(tmp_path, monkeypatch):
    """默认与 e2e 同口径（旁路开）；real_auth=True 才走真实会话认证（夜跑要看到「允许并运行」）。"""
    monkeypatch.setenv("TAVOTTO_INSECURE_NO_AUTH", "1")  # 外面误设的也不许泄进 real_auth
    envs = []

    class FakePopen:
        def __init__(self, cmd, env=None, **kw):
            envs.append(env)

        def poll(self):
            return None

    monkeypatch.setattr(bw.subprocess, "Popen", FakePopen)
    backends = []
    for i, real in enumerate((False, True)):
        work = tmp_path / f"w{i}"
        work.mkdir()
        backends.append(
            bw.Backend(["tavotto"], {}, work, work / "p", 1234, work / "bin", real_auth=real)
        )
    assert envs[0]["TAVOTTO_INSECURE_NO_AUTH"] == "1"
    assert "TAVOTTO_INSECURE_NO_AUTH" not in envs[1]
    for b in backends:
        b._log.close()


def test_real_auth_picks_up_launch_url_and_credentials(tmp_path, monkeypatch):
    class FakePopen:
        def __init__(self, cmd, env=None, **kw):
            pass

        def poll(self):
            return None

    monkeypatch.setattr(bw.subprocess, "Popen", FakePopen)
    work = tmp_path / "w"
    work.mkdir()
    b = bw.Backend(["tavotto"], {}, work, work / "p", 1234, work / "bin", real_auth=True)
    b.log_path.write_text("* x\n* 打开 http://127.0.0.1:1234/#dnonce=abc123\n", encoding="utf-8")
    cred = bw.SA.session_credential_path(work / "data", 1234)
    cred.parent.mkdir(parents=True)
    cred.write_text('{"secret": "s3"}', encoding="utf-8")
    monkeypatch.setattr(b, "_get", lambda path: 200)
    b.wait_ready(timeout=5)
    assert b.launch_url == "http://127.0.0.1:1234/#dnonce=abc123"
    assert bw.SA._AUTH == {"X-Tavotto-Auth": "s3"}
    bw.SA._AUTH.clear()
    b._log.close()


def test_clean_path_hides_python_but_keeps_other_tools(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    for name in ("python3", "python3.12", "pip", "conda", "pyenv", "ls-like", "git"):
        f = src / name
        f.write_text("#!/bin/sh\n")
        f.chmod(0o755)
    clean = tmp_path / "clean"
    got = bw.build_clean_path(clean, tmp_path / "fake", str(src))
    assert got.split(bw.os.pathsep) == [str(tmp_path / "fake"), str(clean)]
    assert sorted(p.name for p in clean.iterdir()) == ["git", "ls-like"]


def test_repair_step_passes_only_if_the_package_landed_in_the_isolated_data_dir(tmp_path):
    r = [bw.StepResult("repair-package", "修复", bw.PASS, "图出了")]
    bw.post_check(r, [], tmp_path)
    assert r[0].status == bw.FAIL
    pkg = tmp_path / "data" / "venv" / "site-packages" / "humanize"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    r = [bw.StepResult("repair-package", "修复", bw.PASS, "图出了")]
    bw.post_check(r, [], tmp_path)
    assert r[0].status == bw.PASS
