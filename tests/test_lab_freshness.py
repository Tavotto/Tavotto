"""Lab 新鲜度门禁（issue #287）：判据本身、72 小时边界，以及两份 workflow 的形状。

盯的事故：lab/main 被更新的派发一路挤掉，200 个 main 提交 0 个成功而没有任何红灯。
不用 PyYAML（不在 `.venv` 里，importorskip 会让整个模块静默跳过——那正是空门禁）。
"""

from __future__ import annotations

import datetime as _dt
import importlib.util
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "check_lab_freshness.py"
LAB_CI = ROOT / ".github" / "workflows" / "lab-ci.yml"
FRESH = ROOT / ".github" / "workflows" / "lab-freshness.yml"

if not SCRIPT.is_file():
    pytest.skip("没有 scripts/（wheel/sdist 里不含 CI 脚本）", allow_module_level=True)


def _load():
    spec = importlib.util.spec_from_file_location("check_lab_freshness", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


checker = _load()
NOW = _dt.datetime(2026, 12, 12, 12, 0, tzinfo=_dt.timezone.utc)


def _st(hours_ago: float, state: str = "success", context: str = "lab/main") -> dict:
    ts = NOW - _dt.timedelta(hours=hours_ago)
    return {
        "context": context,
        "state": state,
        "created_at": ts.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "sha": "a" * 40,
    }


def test_recent_success_is_ok():
    status, age, _ = checker.evaluate([_st(5)], 3, NOW)
    assert status == checker.OK and age == pytest.approx(5, abs=0.01)


def test_boundary_is_72_hours():
    assert checker.evaluate([_st(71.9)], 3, NOW)[0] == checker.OK
    assert checker.evaluate([_st(72.1)], 3, NOW)[0] == checker.STALE


def test_only_success_counts():
    """failure / error / pending 都不算「还在给出绿」。"""
    sts = [_st(1, "failure"), _st(2, "error"), _st(3, "pending")]
    assert checker.evaluate(sts, 5, NOW)[0] == checker.NO_SUCCESS


def test_other_contexts_do_not_count():
    """nightly / release 的绿不能替 main 档作证（主语是 lab/main）。"""
    sts = [_st(1, context="lab/nightly"), _st(1, context="lab/release"), _st(1, context="ci/x")]
    assert checker.evaluate(sts, 5, NOW)[0] == checker.NO_SUCCESS


def test_newest_success_wins_over_older_ones():
    status, age, _ = checker.evaluate([_st(100), _st(10), _st(200)], 5, NOW)
    assert status == checker.OK and age == pytest.approx(10, abs=0.01)


def test_no_commits_is_invalid_observation_not_stale():
    assert checker.evaluate([], 0, NOW)[0] == checker.NO_DATA


def test_cli_exit_codes(tmp_path, capsys):
    f = tmp_path / "s.json"
    now = NOW.strftime("%Y-%m-%dT%H:%M:%SZ")
    f.write_text(json.dumps({"commits_seen": 3, "statuses": [_st(80)]}), encoding="utf-8")
    assert checker.main(["--statuses-json", str(f), "--now", now]) == 1
    assert "::error" in capsys.readouterr().out
    f.write_text(json.dumps({"commits_seen": 3, "statuses": [_st(8)]}), encoding="utf-8")
    assert checker.main(["--statuses-json", str(f), "--now", now]) == 0


def _code(path: Path) -> str:
    return "\n".join(
        ln
        for ln in path.read_text(encoding="utf-8").splitlines()
        if not ln.lstrip().startswith("#")
    )


def _fake_api(monkeypatch, commits, statuses):
    """commits: 新到旧的 (sha, 提交时间)；statuses: sha -> status 列表。按 since / page 回放 GitHub 的分页。"""
    from urllib.parse import parse_qs, urlparse

    calls = []

    def get(url, token):
        calls.append(url)
        u = urlparse(url)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if u.path.endswith("/statuses"):
            return statuses.get(u.path.split("/")[-2], [])
        rows = commits
        if "since" in q:
            rows = [c for c in rows if c[1] >= checker._parse(q["since"])]
        if "until" in q:
            rows = [c for c in rows if c[1] <= checker._parse(q["until"])]
        size, page = int(q.get("per_page", 30)), int(q.get("page", 1))
        return [{"sha": sha} for sha, _ in rows[(page - 1) * size : page * size]]

    monkeypatch.setattr(checker, "_get", get)
    return calls


def test_a_success_behind_many_newer_commits_inside_the_window_is_found(monkeypatch):
    """Codex #2824：72 小时内 99 个合入、成功落在第 31 个（16 小时前）上——不能假报 NO_SUCCESS。"""
    now = _dt.datetime(2026, 12, 12, 12, tzinfo=_dt.timezone.utc)
    commits = [(f"c{i:03d}", now - _dt.timedelta(minutes=40 * i)) for i in range(150)]
    ok = {"context": checker.CONTEXT, "state": "success", "created_at": "2026-12-11T20:00:00Z"}
    _fake_api(monkeypatch, commits, {"c030": [ok]})
    statuses, seen = checker.fetch_statuses(None, now)
    assert checker.evaluate(statuses, seen, now)[0] == checker.OK
    assert seen == 31


def test_window_paginates_and_stops_at_the_window_edge(monkeypatch):
    now = _dt.datetime(2026, 12, 12, 12, tzinfo=_dt.timezone.utc)
    # 每 20 分钟一个、错开 7 分钟，没有提交正好落在窗口边界上：窗口内 216 个（i = 0…215）
    commits = [(f"c{i:03d}", now - _dt.timedelta(minutes=20 * i + 7)) for i in range(400)]
    _fake_api(monkeypatch, commits, {})
    shas = checker.list_window_shas(None, now, 72)
    assert len(shas) == 216 + 1  # 再加窗口前最近的一个
    assert shas[-1] == "c216"
    assert shas[0] == "c000"


def test_no_commits_in_the_window_still_checks_the_main_head(monkeypatch):
    now = _dt.datetime(2026, 12, 12, 12, tzinfo=_dt.timezone.utc)
    commits = [("old", now - _dt.timedelta(days=5))]
    ok = {"context": checker.CONTEXT, "state": "success", "created_at": "2026-12-12T09:00:00Z"}
    _fake_api(monkeypatch, commits, {"old": [ok]})
    statuses, seen = checker.fetch_statuses(None, now)
    assert seen == 1 and checker.evaluate(statuses, seen, now)[0] == checker.OK


def test_a_fresh_success_on_the_stale_head_survives_a_new_merge(monkeypatch):
    """Codex #2824 定向复审：main 停更 5 天，定时验证 1 小时前在旧头 A 上成功，随后合入 B——不能误报。"""
    now = _dt.datetime(2026, 12, 12, 12, tzinfo=_dt.timezone.utc)
    commits = [("B", now - _dt.timedelta(minutes=10)), ("A", now - _dt.timedelta(days=5))]
    ok = {"context": checker.CONTEXT, "state": "success", "created_at": "2026-12-12T11:00:00Z"}
    _fake_api(monkeypatch, commits, {"A": [ok]})
    statuses, seen = checker.fetch_statuses(None, now)
    assert checker.evaluate(statuses, seen, now)[0] == checker.OK


def test_context_name_matches_what_ci_infra_reports():
    """ci-infra 回写 `lab/<mode>`；lab-ci.yml 派发 `mode=main`——两侧同源。"""
    assert checker.CONTEXT == "lab/main"
    assert "lab/$LAB_MODE" in LAB_CI.read_text(encoding="utf-8")


def test_lab_ci_main_mode_is_scheduled_not_pushed():
    """main 档只由定时派发，push 不再派发（否则又回到「后来的把先来的挤掉」）。"""
    code = _code(LAB_CI)
    on = re.search(r"(?ms)^on:\n(.*?)^\S", code).group(1)
    assert not re.search(r"(?m)^  push:", on), "lab-ci.yml 又监听 push 了——main 档会被连环挤掉"
    crons = re.findall(r'(?m)^\s+- cron: "([^"]+)"', on)
    assert len(crons) == 3, crons
    # 每条 cron 在档位表里都有对应分支
    for c in crons:
        assert f'"$CRON" = "{c}"' in code, f"cron {c!r} 在 trust-check 的档位表里没有分支"
    main_cron = next(c for c in crons if c not in ("0 19 * * *", "0 20 * * 0"))
    hours = main_cron.split()[1].split(",")
    assert 1 <= len(hours) <= 6, f"main 档一天 {len(hours)} 次，不再是节流"
    assert re.search(rf'"\$CRON" = "{re.escape(main_cron)}" \]; then\n\s+MODE="main"', code)


def test_freshness_workflow_shape():
    code = _code(FRESH)
    assert "scripts/check_lab_freshness.py" in code
    assert re.search(r"(?m)^  push:\n    branches: \[main\]", code), "只靠 cron 会被整槽丢弃"
    assert re.search(r"(?m)^  schedule:", code)
    assert "statuses: read" in code and "write" not in code, "只读：不写仓库、不上报"
    assert "pull_request" not in code and "merge_group" not in code
    # 观测者与被观测者不共享并发组
    assert "lab-qualification" not in code
