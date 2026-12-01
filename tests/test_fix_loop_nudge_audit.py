"""修复会话的「连续同错先拉一把」审计：只记工具名与错误码，不含内容（ADR 0149）。"""

from __future__ import annotations

import json
from pathlib import Path

from tavotto.engine import fixsession
from tavotto.engine.fixtools import FixContext
from tavotto.engine.fixtools.audit import AuditLog


def test_loop_nudge_is_audited_with_codes_only(tmp_path):
    audit = AuditLog(tmp_path / "fix_audit.jsonl")
    ctx = FixContext.for_fix_session("s1", Path("."), case_insensitive=False)
    ts = fixsession.FixToolset(ctx, "fig.py", audit, language="")
    ts.on_loop_nudge("install_packages", "bad_arguments")
    lines = [json.loads(ln) for ln in (tmp_path / "fix_audit.jsonl").read_text().splitlines()]
    assert len(lines) == 1
    line = lines[0]
    assert line["session"] == "s1" and line["tool"] == "_session"
    assert line["args"] == {}
    assert line["result"]["code"] == "loop_nudge"
    assert line["result"]["summary"] == "install_packages: repeated bad_arguments, nudged once"
    assert ctx.loop_nudged is True  # 修复会话统计（ai_fix_session.loop_nudged）读这一笔


def test_loop_nudge_without_audit_is_a_noop():
    ctx = FixContext.for_fix_session("s1", Path("."), case_insensitive=False)
    assert ctx.loop_nudged is False
    fixsession.FixToolset(ctx, "fig.py", None, language="").on_loop_nudge("t", "c")
    assert ctx.loop_nudged is True
