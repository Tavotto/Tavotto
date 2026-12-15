"""改图助手评测集（`scripts/eval/change_plan/`）的看护：不叫模型，只防评测脚本腐烂。

* 判分（`cpe_checks`）：在合成 manifest 上盯——量的是渲染出来的文字字号、隐藏的不算、量不到不算通过、藏起来蒙混判不过。
* 题库：脚本在、fixture 每套每题齐、检查种类都认得。
* 冒烟：真 worker 跑几条离线任务——理想回答全过，「差一点」与「整条交给脚本」全不过（断言有牙齿）。
  没有带科学栈的解释器就跳过这条（同 `tests/test_specfix_real.py`）。
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

EVAL = Path(__file__).resolve().parents[1] / "scripts" / "eval" / "change_plan"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(f"_cpe_{name}", EVAL / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    sys.path.insert(0, str(EVAL))
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(EVAL))
    return mod


checks = _load("cpe_checks")
TASKS = json.loads((EVAL / "tasks.json").read_text(encoding="utf-8"))["tasks"]


def _el(gid, role, text=None, size=None, face="DejaVu Sans", visible=None, extra=None):
    el = {"gid": gid, "role": role, "face": face, "editable": []}
    if text is not None:
        el["text_block"] = {"text": text, "size": size, "weight": "normal"}
    if visible is not None:
        el["editable"].append({"prop": "visible", "value": visible})
    if size is not None and role != "ticklabel":
        el["editable"].append({"prop": "fontsize", "value": size})
    el["editable"] += extra or []
    return el


def _manifest(*els):
    return {"elements": list(els), "font_families": ["DejaVu Sans", "Arial"]}


TASK7 = {"checks": [{"check": "text_size", "value": 7}]}


def test_text_size_reads_the_rendered_size_of_every_visible_text():
    before = _manifest(_el("t", "title", "T", 12), _el("a.xticklabels_1", "ticklabel", "0", 9))
    good = _manifest(_el("t", "title", "T", 7), _el("a.xticklabels_1", "ticklabel", "0", 7))
    forgot_ticks = _manifest(_el("t", "title", "T", 7), _el("a.xticklabels_1", "ticklabel", "0", 9))
    assert all(v["ok"] for v in checks.run_checks(TASK7, before, good))
    bad = checks.run_checks(TASK7, before, forgot_ticks)
    assert not bad[0]["ok"] and "a.xticklabels_1=9" in bad[0]["detail"]


def test_hidden_text_is_not_visible_and_hiding_cannot_fake_a_pass():
    before = _manifest(_el("t", "title", "T", 12), _el("x", "axis_label", "X", 10))
    hid = _manifest(_el("t", "title", "T", 12, visible=False), _el("x", "axis_label", "X", 7))
    verdict = checks.run_checks(TASK7, before, hid)[0]
    assert not verdict["ok"]  # 标题藏起来了：看得见的文字少了一处
    # 上层（图例）藏起来，里面的项也不算看得见
    legend = _el("ax.legend", "legend", visible=False)
    assert [
        t["gid"]
        for t in checks.visible_texts(
            _manifest(legend, _el("ax.legend.texts_0", "legend_text", "k", 7))
        )
    ] == []


def test_nothing_measured_is_not_a_pass():
    empty = _manifest(_el("ax", "axes"))
    verdict = checks.run_checks(TASK7, empty, empty)[0]
    assert not verdict["ok"] and "量不到" in verdict["detail"]


def test_user_text_must_not_change_but_tick_numbers_may_follow_the_font_size():
    before = _manifest(
        _el("t", "title", "Kinetics", 12), _el("a.xticklabels_1", "ticklabel", "0", 9)
    )
    renamed = _manifest(
        _el("t", "title", "Kinetics 2", 7), _el("a.xticklabels_1", "ticklabel", "0.0", 7)
    )
    verdicts = {v["id"]: v for v in checks.run_checks(TASK7, before, renamed)}
    assert not verdicts["texts_preserved"]["ok"]
    only_ticks = _manifest(
        _el("t", "title", "Kinetics", 7), _el("a.xticklabels_1", "ticklabel", "0.0", 7)
    )
    assert verdicts and all(v["ok"] for v in checks.run_checks(TASK7, before, only_ticks))


def test_missing_font_skips_instead_of_failing():
    task = {"checks": [{"check": "text_face", "value": "Times New Roman"}]}
    with pytest.raises(checks.Skip):
        checks.run_checks(
            task, _manifest(_el("t", "title", "T", 9)), _manifest(_el("t", "title", "T", 9))
        )


def test_prop_check_needs_the_property_to_exist_in_scope():
    task = {
        "checks": [
            {"check": "prop", "prop": "loc", "value": "upper left", "scope": {"roles": ["legend"]}}
        ]
    }
    m = _manifest(_el("l", "legend", extra=[{"prop": "loc", "value": "upper left"}]))
    assert checks.run_checks(task, m, m)[0]["ok"]
    assert not checks.run_checks(
        task, _manifest(_el("x", "title", "T", 9)), _manifest(_el("x", "title", "T", 9))
    )[0]["ok"]


# --------------------------------------------------------------------------- 题库
def test_task_list_is_well_formed():
    ids = [t["id"] for t in TASKS]
    assert len(ids) == len(set(ids)) >= 30
    kinds = {t["kind"] for t in TASKS}
    assert {"fontsize", "fontfamily", "line", "legend", "grid", "text", "axis"} <= kinds
    for t in TASKS:
        assert (EVAL / "corpus" / f"{t['script']}.py").is_file(), t["id"]
        assert t["checks"], t["id"]
        for spec in t["checks"]:
            assert spec["check"] in {
                "text_size",
                "text_size_delta",
                "text_face",
                "text_weight",
                "text_unchanged",
                "prop",
                "prop_uniform",
                "prop_unchanged",
                "text_is",
                "lim_positive",
            }, (t["id"], spec)
    # 单图、2×2、2×3 带色条 / 图例 / 图内文字、rcParams 混写字号、对数轴 都有
    scripts = {t["script"] for t in TASKS}
    assert {
        "single_line",
        "grid_2x2",
        "grid_2x3_colorbar",
        "rcparams_mixed",
        "loglog_axes",
    } <= scripts


@pytest.mark.parametrize(
    "fixture_set", ["ideal", "near_miss", "partial", "needs_script", "hides_text"]
)
def test_every_fixture_set_covers_every_task(fixture_set):
    for t in TASKS:
        path = EVAL / "fixtures" / fixture_set / f"{t['id']}.json"
        assert path.is_file(), path
        answer = json.loads(path.read_text(encoding="utf-8"))
        assert isinstance(answer.get("groups"), list) and isinstance(answer.get("unhandled"), list)


# --------------------------------------------------------------------------- 冒烟（真 worker，离线）
SMOKE = "fontsize7_single,legend_topleft_single,xlabel_text_2x2,yscale_log_single"


def _worker_available() -> bool:
    try:
        from tavotto.engine import pool

        pool.find_worker_python()
        return True
    except Exception:  # noqa: BLE001
        return False


def _run(fixture_set: str, tmp_path: Path, tasks: str = SMOKE) -> list[dict]:
    out = tmp_path / f"{fixture_set}.jsonl"
    env = {k: v for k, v in os.environ.items() if not k.startswith("TAVOTTO_")}
    proc = subprocess.run(
        [
            sys.executable,
            str(EVAL / "harness.py"),
            "run",
            "--model-from",
            f"fixture:{fixture_set}",
            "--tasks",
            tasks,
            "--out",
            str(out),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
        env=env,
        cwd=str(tmp_path),
    )
    assert proc.returncode == 0, proc.stdout[-1500:] + proc.stderr[-1500:]
    return [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]


@pytest.mark.skipif(not _worker_available(), reason="没有带科学栈的解释器，跳过真链路冒烟")
def test_offline_smoke_ideal_passes_and_every_wrong_answer_fails(tmp_path):
    ideal = _run("ideal", tmp_path)
    assert [r["task"] for r in ideal] and all(r["passed"] for r in ideal), [
        (r["task"], r.get("state"), r.get("error")) for r in ideal if not r["passed"]
    ]
    for wrong in ("near_miss", "needs_script", "hides_text"):
        rows = _run(wrong, tmp_path)
        assert len(rows) == len(ideal) and not any(r["passed"] for r in rows), (
            wrong,
            [r["task"] for r in rows if r["passed"]],
        )


def test_real_model_needs_an_explicit_spend_flag(tmp_path):
    proc = subprocess.run(
        [
            sys.executable,
            str(EVAL / "harness.py"),
            "run",
            "--model-from",
            "real",
            "--tasks",
            "fontsize7_single",
            "--out",
            str(tmp_path / "x.jsonl"),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        cwd=str(tmp_path),
    )
    assert proc.returncode != 0 and "--confirm-spend" in (proc.stdout + proc.stderr)
    assert not (tmp_path / "x.jsonl").exists()


def test_hiding_a_text_that_was_visible_fails_unless_the_task_allows_it():
    before = _manifest(_el("t", "title", "T", 12), _el("x", "axis_label", "X", 10))
    hid = _manifest(_el("t", "title", "T", 12), _el("x", "axis_label", "X", 10, visible=False))
    task = {"checks": []}
    assert not checks.preserved_text(task, before, hid)["ok"]
    assert checks.preserved_text({**task, "allowed_hidden": ["x"]}, before, hid)["ok"]
    assert not checks.preserved_text({**task, "allowed_hidden": ["t"]}, before, hid)["ok"]


@pytest.mark.skipif(not _worker_available(), reason="没有带科学栈的解释器，跳过真链路冒烟")
def test_real_mode_leaves_the_users_config_and_recent_projects_untouched(tmp_path):
    """real 模式（这里用测试缝换成假模型、不真调）跑完，真实 config / data 目录里一个字节都不许变（M-14）。"""
    cfg = tmp_path / "real_config"
    cfg.mkdir()
    recent = [{"path": f"/keep/{i}", "name": f"p{i}", "last_opened": i} for i in range(20)]
    (cfg / "config.json").write_text(json.dumps({"recent_projects": recent}), encoding="utf-8")

    def snapshot():
        return {
            p.relative_to(cfg).as_posix(): p.read_bytes()
            for p in sorted(cfg.rglob("*"))
            if p.is_file()
        }

    before = snapshot()
    env = {
        **os.environ,
        "TAVOTTO_CONFIG_DIR": str(cfg),
        "TAVOTTO_DATA_DIR": str(cfg),
        "CPE_FAKE_REAL_MODEL": "1",
    }
    out = tmp_path / "real.jsonl"
    proc = subprocess.run(
        [
            sys.executable,
            str(EVAL / "harness.py"),
            "run",
            "--model-from",
            "real",
            "--confirm-spend",
            "--tasks",
            "legend_topleft_single",
            "--out",
            str(out),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
        env=env,
        cwd=str(tmp_path),
    )
    assert proc.returncode == 0, proc.stdout[-1500:] + proc.stderr[-1500:]
    rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    assert rows and rows[0]["passed"], rows
    assert snapshot() == before
