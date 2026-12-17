"""CLA job 在合并组上的两处加固：陈旧组快速失败 + 收集步骤的 gh 有界重试。

背景（2026-12-04 ~ 12-14 的 9 次合并组 CLA 红，逐 run 取证）：8 次是「组已被队列销毁 / 被新组取代」，
收集或判定读 mergeQueue 找不到候选（`candidate absent or ambiguous` / `config_error`）；1 次是
`gh: HTTP 503`（#2730）。CLA 本身 10~30 秒就红了，其余重腿却空跑 50~80 分钟。

这里**真跑** ci.yml 里抽出来的 bash（用假 `gh`），而不只是 grep 文字：
  * 陈旧组：8 个形状（收集步骤读到 0 个匹配 / 判定 config_error）+ 队列里确无候选 → 取消；
  * 503：重试后成功、不取消；持续 5xx 与 4xx 的边界；
  * 真没签：判定 reason 不是 config_error、候选仍在队列 → 绝不取消。
夹具说明：run 号 / PR 号取自取证表；队列 JSON 按 GraphQL 响应形状合成（sha 为占位），
因为日志里没有留下当时的队列响应本身。
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
BASH = shutil.which("bash")

pytestmark = pytest.mark.skipif(BASH is None, reason="需要 bash")

BASE = "a" * 40
HEAD = "b" * 40
OTHER = "c" * 40


def _cla_job() -> str:
    m = re.search(r"(?m)^  cla-check:\n(.*?)(?=^  [\w-]+:\n|\Z)", CI, re.S)
    assert m, "切不出 cla-check job"
    return m.group(0)


def _step(prefix: str) -> str:
    job = _cla_job()
    parts = re.split(r"(?m)^(?=      - name: )", job)
    hit = [p for p in parts if p.startswith(f"      - name: {prefix}")]
    assert len(hit) == 1, f"cla-check 里切不出唯一的步骤 `{prefix}`：{len(hit)}"
    return hit[0]


def _run_script(step: str) -> str:
    m = re.search(r"(?m)^        run: \|\n((?:          .*\n|\n)+)", step)
    assert m
    return textwrap.dedent(m.group(1))


def _collect_script() -> str:
    outer = _run_script(_step("收集合并组候选的提交"))
    m = re.search(r"<<'COLLECT_GROUP'\n(.*?)\nCOLLECT_GROUP\n", outer, re.S)
    assert m, "抽不出 COLLECT_GROUP 脚本"
    return m.group(1) + "\n"


STALE_STEP = "merge_group 快速失败（陈旧组"


def _stale_script() -> str:
    return _run_script(_step(STALE_STEP))


# ----------------------------------------------------------------- 假 gh
FAKE_GH = r"""#!/usr/bin/env bash
# 假 gh：行为由 $FAKE_DIR 下的文件决定；每次调用记到 calls.log。
echo "$*" >> "$FAKE_DIR/calls.log"
case "$*" in
  "run cancel"*) echo "cancel $*" >> "$FAKE_DIR/cancelled"; exit 0 ;;
esac
if [[ "$*" == *graphql* ]]; then
  n=$(cat "$FAKE_DIR/gql.count" 2>/dev/null || echo 0); n=$((n+1)); echo "$n" > "$FAKE_DIR/gql.count"
  # queue.<n> 优先（逐次不同的回答），否则 queue.json；graphql_fail 表示总是 503
  if [ -e "$FAKE_DIR/graphql_fail" ]; then echo "gh: HTTP 503" >&2; exit 1; fi
  f="$FAKE_DIR/queue.$n"; [ -e "$f" ] || f="$FAKE_DIR/queue.json"
  cat "$f"; exit 0
fi
if [[ "$*" == *compare*per_page=100* ]]; then echo "[{\"sha\":\"$FAKE_HEAD\"}]"; exit 0; fi
if [[ "$*" == *compare* ]]; then echo 1; exit 0; fi
# 其余（pulls/N 等）：测试不关心，返回失败即可
echo "gh: HTTP 404" >&2; exit 1
"""


def _queue(entries: list[tuple[str, str]]) -> str:
    nodes = [
        {
            "id": f"e{i}",
            "position": i + 1,
            "baseCommit": {"oid": b},
            "headCommit": {"oid": h},
            "pullRequest": {"number": 3000 + i, "headRefOid": "d" * 40, "baseRefName": "main"},
        }
        for i, (b, h) in enumerate(entries)
    ]
    doc = {
        "data": {
            "repository": {
                "databaseId": 1,
                "mergeQueue": {
                    "entries": {
                        "totalCount": len(nodes),
                        "pageInfo": {"hasNextPage": False, "endCursor": None},
                        "nodes": nodes,
                    }
                },
            }
        }
    }
    return json.dumps(doc)


@pytest.fixture
def sandbox(tmp_path):
    fake = tmp_path / "fake"
    fake.mkdir()
    bindir = tmp_path / "bin"
    bindir.mkdir()
    gh = bindir / "gh"
    gh.write_text(FAKE_GH, encoding="utf-8")
    gh.chmod(0o755)
    tmp = tmp_path / "runner_tmp"
    tmp.mkdir()
    return {"fake": fake, "bin": bindir, "tmp": tmp, "path": tmp_path}


def _run(sb, script: str, extra_env: dict | None = None):
    env = {
        "PATH": f"{sb['bin']}{os.pathsep}{os.environ['PATH']}",
        "HOME": str(sb["path"]),
        "FAKE_DIR": str(sb["fake"]),
        "FAKE_HEAD": HEAD,
        "RUNNER_TEMP": str(sb["tmp"]),
        "REPO": "Tavotto/Tavotto",
        "REPOSITORY_ID": "1",
        "GROUP_BASE": BASE,
        "GROUP_HEAD": HEAD,
        "GITHUB_RUN_ID": "49337231725",
        "GITHUB_REPOSITORY": "Tavotto/Tavotto",
        "CLA_GH_RETRY_DELAY": "0",
        "CLA_STALE_RECHECK_DELAY": "0",
        "CLA_GROUP_SNAPSHOT_RETRY_DELAY": "0",
    }
    env.update(extra_env or {})
    sh = sb["path"] / "script.sh"
    sh.write_text(script, encoding="utf-8")
    return subprocess.run(
        [BASH, str(sh)],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        cwd=sb["path"],
    )


def _cancelled(sb) -> bool:
    return (sb["fake"] / "cancelled").exists()


def _calls(sb) -> list[str]:
    f = sb["fake"] / "calls.log"
    return f.read_text(encoding="utf-8").splitlines() if f.exists() else []


# 取证表里 8 个陈旧组 run：(run id, PR, 失败步骤, 信号形状)
STALE_RUNS = [
    (47284373104, 2583, "收集", "marker"),
    (48040423866, 2657, "收集", "marker"),
    (49294568048, 2912, "收集", "marker"),
    (49337231725, 2885, "收集", "marker"),
    (48027051341, 2666, "判定", "config_error"),
    (48027060827, 2646, "判定", "config_error"),
    (48040396036, 2663, "判定", "config_error"),
    (48040406152, 2664, "判定", "config_error"),
]
VERDICT_CONFIG_ERROR = {
    "contributors": [],
    "event": "merge_group",
    "problems": ["mergeQueue 位置、成员或候选不完整"],
    "reason": "config_error",
    "status": "failure",
}


class TestStaleGroupFailFast:
    @pytest.mark.parametrize(("run", "pr", "step", "shape"), STALE_RUNS)
    def test_the_eight_recorded_stale_groups_cancel_the_run(self, sandbox, run, pr, step, shape):
        # 队列里还有别的条目（组已被新组取代：base/head 换了），唯独没有本组的 base/head
        (sandbox["fake"] / "queue.json").write_text(_queue([(OTHER, "e" * 40)]), encoding="utf-8")
        if shape == "marker":
            (sandbox["tmp"] / "cla-stale-group").write_text("", encoding="utf-8")
        else:
            (sandbox["tmp"] / "cla-verdict.json").write_text(
                json.dumps(VERDICT_CONFIG_ERROR), encoding="utf-8"
            )
        r = _run(sandbox, _stale_script(), {"GITHUB_RUN_ID": str(run)})
        assert r.returncode == 0, r.stderr
        assert _cancelled(sandbox), r.stdout + r.stderr
        assert f"cancel run cancel {run}" in (sandbox["fake"] / "cancelled").read_text()
        # 复核两次才取消
        assert sum("graphql" in c for c in _calls(sandbox)) == 2

    def test_config_error_from_the_final_verdict_file_counts_too(self, sandbox):
        (sandbox["fake"] / "queue.json").write_text(_queue([]), encoding="utf-8")
        (sandbox["tmp"] / "cla-final-verdict.json").write_text(
            json.dumps(VERDICT_CONFIG_ERROR), encoding="utf-8"
        )
        assert _run(sandbox, _stale_script()).returncode == 0
        assert _cancelled(sandbox)

    def test_a_real_unsigned_verdict_never_cancels(self, sandbox):
        """真没签：判定 reason 不是 config_error，候选也还在队列里——两道都不放行。"""
        (sandbox["fake"] / "queue.json").write_text(_queue([(BASE, HEAD)]), encoding="utf-8")
        verdict = {
            "contributors": [{"login": "someone", "status": "unsigned"}],
            "problems": ["unsigned: someone"],
            "reason": "unresolved_contributors",
            "status": "failure",
        }
        (sandbox["tmp"] / "cla-verdict.json").write_text(json.dumps(verdict), encoding="utf-8")
        (sandbox["tmp"] / "cla-final-verdict.json").write_text(
            json.dumps(verdict), encoding="utf-8"
        )
        r = _run(sandbox, _stale_script())
        assert r.returncode == 0
        assert not _cancelled(sandbox)
        assert not any("graphql" in c for c in _calls(sandbox)), "没有信号就不该去读队列"

    def test_unsigned_even_if_the_queue_read_says_absent_is_not_a_stale_signal(self, sandbox):
        """信号门在复核之前：真没签 + 恰好队列里读不到，也不取消（信号不成立）。"""
        (sandbox["fake"] / "queue.json").write_text(_queue([]), encoding="utf-8")
        (sandbox["tmp"] / "cla-final-verdict.json").write_text(
            json.dumps({"reason": "unresolved_contributors", "status": "failure"}),
            encoding="utf-8",
        )
        assert _run(sandbox, _stale_script()).returncode == 0
        assert not _cancelled(sandbox)

    def test_503_collect_failure_without_marker_does_not_cancel(self, sandbox):
        """#2730 那次：收集步骤死于 HTTP 503，没有标记、没有判定结论——不取消，只红。"""
        (sandbox["fake"] / "graphql_fail").write_text("", encoding="utf-8")
        assert _run(sandbox, _stale_script()).returncode == 0
        assert not _cancelled(sandbox)

    def test_signal_but_candidate_still_in_queue_does_not_cancel(self, sandbox):
        (sandbox["fake"] / "queue.json").write_text(_queue([(BASE, HEAD)]), encoding="utf-8")
        (sandbox["tmp"] / "cla-stale-group").write_text("", encoding="utf-8")
        assert _run(sandbox, _stale_script()).returncode == 0
        assert not _cancelled(sandbox)

    def test_signal_but_queue_unreadable_does_not_cancel(self, sandbox):
        (sandbox["fake"] / "graphql_fail").write_text("", encoding="utf-8")
        (sandbox["tmp"] / "cla-stale-group").write_text("", encoding="utf-8")
        assert _run(sandbox, _stale_script()).returncode == 0
        assert not _cancelled(sandbox)

    def test_candidate_reappearing_on_the_second_read_does_not_cancel(self, sandbox):
        (sandbox["fake"] / "queue.1").write_text(_queue([]), encoding="utf-8")
        (sandbox["fake"] / "queue.2").write_text(_queue([(BASE, HEAD)]), encoding="utf-8")
        (sandbox["tmp"] / "cla-stale-group").write_text("", encoding="utf-8")
        assert _run(sandbox, _stale_script()).returncode == 0
        assert not _cancelled(sandbox)

    def test_unparsable_queue_answer_does_not_cancel(self, sandbox):
        (sandbox["fake"] / "queue.json").write_text("not json", encoding="utf-8")
        (sandbox["tmp"] / "cla-stale-group").write_text("", encoding="utf-8")
        assert _run(sandbox, _stale_script()).returncode == 0
        assert not _cancelled(sandbox)

    def test_the_step_is_always_green_itself(self, sandbox):
        """取消请求失败（|| true）也不改变本 job 已红的事实；步骤自己不额外 exit 非 0。"""
        assert "gh run cancel" in _stale_script() and "|| true" in _stale_script()


class TestCollectMarker:
    def test_collect_writes_the_marker_when_the_candidate_is_absent(self, sandbox):
        (sandbox["fake"] / "queue.json").write_text(_queue([(OTHER, "e" * 40)]), encoding="utf-8")
        r = _run(sandbox, _collect_script())
        assert r.returncode != 0
        assert (sandbox["tmp"] / "cla-stale-group").exists(), r.stdout + r.stderr

    def test_collect_does_not_mark_when_the_candidate_is_present(self, sandbox):
        (sandbox["fake"] / "queue.json").write_text(_queue([(BASE, HEAD)]), encoding="utf-8")
        _run(sandbox, _collect_script())  # 之后读 pulls/N 会 404 失败，与本断言无关
        assert not (sandbox["tmp"] / "cla-stale-group").exists()

    def test_collect_does_not_mark_an_ambiguous_candidate(self, sandbox):
        """含糊（>1 个匹配）不是陈旧信号：仍红、但不标记。"""
        (sandbox["fake"] / "queue.json").write_text(
            _queue([(BASE, HEAD), (BASE, HEAD)]), encoding="utf-8"
        )
        r = _run(sandbox, _collect_script())
        assert r.returncode != 0
        assert not (sandbox["tmp"] / "cla-stale-group").exists()


class TestGhRetry:
    """#2730 的 503：重试吸收；持续 5xx 与 4xx 的边界。"""

    @staticmethod
    def _fn() -> str:
        body = _collect_script()
        m = re.search(r"(?ms)^gh_retry\(\) \{\n.*?^\}\n", body)
        assert m, "抽不出 gh_retry"
        return m.group(0)

    def _script(self, cmd: str) -> str:
        return f"set -euo pipefail\n{self._fn()}\n{cmd}\n"

    def _flaky(self, sb, fail_with: str, fails: int) -> None:
        flaky = sb["bin"] / "flaky"
        flaky.write_text(
            "#!/usr/bin/env bash\n"
            f'n=$(cat "$FAKE_DIR/n" 2>/dev/null || echo 0); n=$((n+1)); echo $n > "$FAKE_DIR/n"\n'
            f'if [ "$n" -le {fails} ]; then echo "partial"; echo "{fail_with}" >&2; exit 1; fi\n'
            'echo "ok-payload"\n',
            encoding="utf-8",
        )
        flaky.chmod(0o755)

    def _attempts(self, sb) -> int:
        return int((sb["fake"] / "n").read_text())

    def test_one_503_then_success(self, sandbox):
        self._flaky(sandbox, "gh: HTTP 503", 1)
        r = _run(sandbox, self._script("gh_retry flaky > out.txt\ncat out.txt"))
        assert r.returncode == 0, r.stderr
        assert r.stdout.count("ok-payload") == 1 and "partial" not in r.stdout, "半截输出不得混入"
        assert self._attempts(sandbox) == 2

    def test_persistent_5xx_gives_up_after_three_attempts(self, sandbox):
        self._flaky(sandbox, "gh: HTTP 502", 99)
        r = _run(sandbox, self._script("gh_retry flaky"))
        assert r.returncode != 0
        assert self._attempts(sandbox) == 3

    @pytest.mark.parametrize(
        "err", ["gh: HTTP 404 (Not Found)", "gh: HTTP 403 rate limit", "gh: HTTP 422"]
    )
    def test_4xx_is_not_retried(self, sandbox, err):
        self._flaky(sandbox, err, 99)
        r = _run(sandbox, self._script("gh_retry flaky"))
        assert r.returncode != 0
        assert self._attempts(sandbox) == 1

    def test_network_errors_are_retried(self, sandbox):
        self._flaky(
            sandbox, "Get https://api.github.com: dial tcp: lookup api.github.com: no such host", 2
        )
        r = _run(sandbox, self._script("gh_retry flaky"))
        assert r.returncode == 0
        assert self._attempts(sandbox) == 3

    def test_every_gh_call_in_the_collect_script_goes_through_gh_retry(self):
        body = re.sub(r"(?ms)^gh_retry\(\) \{\n.*?^\}\n", "", _collect_script())
        for ln in body.splitlines():
            if re.search(r"\bgh api\b", ln) and not ln.lstrip().startswith("#"):
                assert "gh_retry gh api" in ln, f"没走 gh_retry：{ln.strip()}"


class TestWorkflowShape:
    def test_stale_step_is_last_merge_group_only_and_failure_gated(self):
        steps = re.split(r"(?m)^(?=      - name: )", _cla_job())[1:]
        last = steps[-1]
        assert last.startswith(f"      - name: {STALE_STEP}")
        cond = re.search(r"(?m)^        if: (.+)$", last).group(1)
        assert "failure()" in cond and "github.event_name == 'merge_group'" in cond
        assert "always()" not in cond and "pull_request" not in cond

    def test_the_decision_uses_structured_signals_not_log_text(self):
        code = "\n".join(
            ln for ln in _stale_script().splitlines() if not ln.lstrip().startswith("#")
        )
        assert "cla-stale-group" in code and '.reason == "config_error"' in code
        assert "grep" not in code and ".log" not in code

    def test_the_real_unsigned_path_is_not_touched(self):
        """判定步骤的退出码与输出不变：只是多落一份 verdict 文件。"""
        script = _run_script(_step("判定"))
        assert 'exit "$rc"' in script and "cla-final-verdict.json" in script
        assert script.count("cla_gate.py") == 3

    def test_collect_step_has_its_own_time_limit_inside_the_job_budget(self):
        step = _step("收集合并组候选的提交")
        assert re.search(r"(?m)^        timeout-minutes: 6$", step)
        # 取小于等待步骤（130）与 job（140）；job 本身没动
        assert re.search(r"(?m)^    timeout-minutes: 140$", _cla_job())

    def test_permissions_add_only_actions_write(self):
        assert (
            "    permissions:\n      contents: read\n      pull-requests: read\n      actions: write\n"
            in _cla_job()
        )
