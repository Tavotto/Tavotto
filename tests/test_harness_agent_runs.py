"""真模型试跑 runner（`scripts/eval/harness/hx_agent.py`）的产物绑定与 C 题边界（Codex #2555）：不叫模型、不起 opencode。

* 每次运行有不可变的 `run_id`，产物放 `EVAL_RESULTS/runs/<run_id>/`；结果行记 `run_id` 与 `artifacts`；
* `rescore` 只读**该行自己的**产物，找不到就报错、**不回退**到别的运行（同一题跑两次、或换过结果目录时不会把最新产物套到历史行上）；
* C 题（改参数）这一版明确不支持：`run` 直接拒绝，不再用答案当起点、也不拿原地改的对象去判。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

EVAL = Path(__file__).resolve().parents[1] / "scripts" / "eval" / "harness"
sys.path.insert(0, str(EVAL))

pytest.importorskip("numpy")
import hx_agent  # noqa: E402

TASK = "A-s01-single-receptor"


def _log(tokens_in: int) -> str:
    ev = {
        "type": "step_finish",
        "part": {
            "type": "step-finish",
            "tokens": {"input": tokens_in, "output": 7, "reasoning": 0},
        },
    }
    return json.dumps(ev) + "\n"


def _artifacts(results: Path, run_id: str, tokens_in: int) -> None:
    from tavotto.engine import atomicio

    run = results / "runs" / run_id
    store = run / "project" / "tavottofile"
    store.mkdir(parents=True)
    corpus = hx_agent.load_corpus()
    atomicio.write_json(
        store / f"{hx_agent.LAYOUT}.json",
        {
            "schema": 3,
            "project": {"id": "p_t", "name": "t"},
            "canvases": [{**corpus["canvas"], "guides": []}],
            "activeCanvasId": corpus["canvas"]["id"],
            "createdAt": 0,
            "updatedAt": 0,
        },
        indent=1,
    )
    (run / "agent.log").write_text(_log(tokens_in), encoding="utf-8")


def _row(run_id: str, **extra) -> dict:
    return {
        "simulated": False,
        "model": "m",
        "tavotto_commit": "c",
        "prompt_rev": 1,
        "id": TASK,
        "run_id": run_id,
        "artifacts": f"runs/{run_id}",
        **extra,
    }


@pytest.fixture
def results(tmp_path, monkeypatch):
    monkeypatch.setattr(hx_agent, "RESULTS", tmp_path)
    return tmp_path


def test_run_ids_are_unique_per_run_and_count_repetitions_of_the_same_task(results):
    first = hx_agent.new_run_id(TASK)
    (results / "runs" / first).mkdir(parents=True)
    second = hx_agent.new_run_id(TASK)
    assert first != second and first.endswith("-r1") and second.endswith("-r2") and TASK in first
    assert hx_agent.new_run_id("B-s01-single-receptor").endswith("-r1")  # 别的题各自从 1 数


def test_rescore_reads_each_rows_own_artifacts_not_the_latest_run_of_the_task(results):
    _artifacts(results, "20261203T100000-A-s01-single-receptor-r1", 111)
    _artifacts(results, "20261203T110000-A-s01-single-receptor-r2", 222)
    rows = [
        _row("20261203T100000-A-s01-single-receptor-r1"),
        _row("20261203T110000-A-s01-single-receptor-r2"),
    ]
    (results / "Agent.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8"
    )
    assert hx_agent.cmd_rescore(None) == 0
    out = [
        json.loads(x) for x in (results / "Agent.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert [r["tokens_in"] for r in out] == [111, 222]  # 同一题两次运行，各用各的日志
    assert [r["run_id"] for r in out] == [r["run_id"] for r in rows]


def test_rescore_fails_loudly_when_a_rows_artifacts_are_missing_and_does_not_fall_back(results):
    _artifacts(results, "20261203T110000-A-s01-single-receptor-r2", 222)  # 只有「别的运行」的产物在
    rows = [_row("20261203T100000-A-s01-single-receptor-r1")]
    (results / "Agent.jsonl").write_text(json.dumps(rows[0]) + "\n", encoding="utf-8")
    before = (results / "Agent.jsonl").read_text(encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        hx_agent.cmd_rescore(None)
    assert "r1" in str(e.value)
    assert (results / "Agent.jsonl").read_text(encoding="utf-8") == before  # 结果文件原样，没被改写


def test_rescore_refuses_a_row_that_has_no_run_id(results):
    row = {k: v for k, v in _row("x").items() if k not in ("run_id", "artifacts")}
    (results / "Agent.jsonl").write_text(json.dumps(row) + "\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        hx_agent.cmd_rescore(None)


def test_run_refuses_c_tasks_instead_of_starting_from_the_answer(results, capsys):
    class A:
        only = "C-s01-halve-membrane"
        timeout = 5
        budget_in = 0

    assert hx_agent.cmd_run(A) == 2
    assert "C 题" in capsys.readouterr().out
    assert not (results / "runs").exists()  # 什么都没起
