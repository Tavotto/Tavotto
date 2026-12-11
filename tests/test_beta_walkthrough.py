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
