"""评测的 R 环境题（ADR 0221 修订 §十二-5）：题库形状、夹具、harness 接线的离线看护。

不叫模型、不起 sidecar、不需要真 R（夹具里要 R 的那一步——空的二进制索引——传 `rscript=None` 跳过）。
故意没有任何 skip：「Real R」CI 通道禁止 skip，这些用例在每个平台都跑。
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

EVAL = Path(__file__).resolve().parents[1] / "scripts" / "eval" / "fix_compat"
import sys  # noqa: E402

sys.path.insert(0, str(EVAL))

import envfaults  # noqa: E402
import harness  # noqa: E402

from tavotto.engine import nativeggplot, nativeggplot_setup  # noqa: E402

CORPUS = json.loads((EVAL / "corpus.json").read_text(encoding="utf-8"))
R_ITEMS = {k: v for k, v in CORPUS.items() if v.get("r_fault")}


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for k in list(os.environ):
        if k == "TAVOTTO_DEV" or k.startswith("TAVOTTO_DEV_FAULT_"):
            monkeypatch.delenv(k)


def test_the_three_r_items_are_well_formed():
    assert set(R_ITEMS) == {"env-r-missing-package", "env-r-leftover-lock", "env-r-bad-rscript"}
    names = set()
    for cid, it in R_ITEMS.items():
        assert it["family"] == "environment" and it["requires"] == "r", cid
        assert it["script"].endswith(".R") and set(it["files"]) == {it["script"]}, cid
        assert "fault" not in it, cid  # 不走假 wheel 夹具
        fault = it["r_fault"]
        assert fault["name"] in envfaults.R_FAULTS, cid
        names.add(fault["name"])
        # 失败码是「用 R 运行」里属于 R 环境的那一批
        assert fault["expect"]["code"] in nativeggplot_setup.R_ENVIRONMENT_FAILURES, cid
        assert it.get("solvable", True) is True, cid
        assert harness.is_r_item(it) and not harness.is_env_item(it), cid
        # 脚本得真画图：对象名在脚本里被赋值
        assert f"{fault.get('object', 'p')} <- ggplot(" in it["files"][it["script"]], cid
    assert names == set(envfaults.R_FAULTS)
    for cid in ("env-r-missing-package", "env-r-leftover-lock"):
        assert "library(tavfxr)" in R_ITEMS[cid]["files"]["plot.R"]
        assert R_ITEMS[cid]["r_fault"]["expect"]["code"] == "r_package_missing"
    assert R_ITEMS["env-r-bad-rscript"]["r_fault"]["expect"]["code"] == "interpreter_not_executable"
    assert "tavfxr" not in R_ITEMS["env-r-bad-rscript"]["files"]["plot.R"]


def test_unknown_r_fault_name_is_loud(tmp_path):
    with pytest.raises(ValueError):
        envfaults.build_r_fixtures({"name": "nope"}, tmp_path, tmp_path / "data", None)


def test_missing_package_fixture_is_a_local_repo_with_the_fake_package(tmp_path):
    fx = envfaults.build_r_fixtures(
        R_ITEMS["env-r-missing-package"]["r_fault"], tmp_path, tmp_path / "data", None
    )
    repo = fx["env"]["TAVOTTO_DEV_FAULT_R_CRAN"]
    assert fx["env"]["TAVOTTO_DEV"] == "1" and repo.startswith("file://")
    contrib = tmp_path / "cran" / "src" / "contrib"
    assert (contrib / "tavfxr_0.1.0.tar.gz").is_file()
    assert "Package: tavfxr" in (contrib / "PACKAGES").read_text(encoding="utf-8")
    # 包库是临时的、空的、不是用户的库；没有锁、没有标记
    assert Path(fx["library"]).is_dir() and list(Path(fx["library"]).iterdir()) == []
    assert fx["lock"] is None and not (tmp_path / "data").exists()


def test_leftover_lock_fixture_is_backdated_and_marked(tmp_path, monkeypatch):
    data = tmp_path / "data"
    monkeypatch.delenv("TAVOTTO_DATA_DIR", raising=False)
    fx = envfaults.build_r_fixtures(R_ITEMS["env-r-leftover-lock"]["r_fault"], tmp_path, data, None)
    assert "TAVOTTO_DATA_DIR" not in os.environ  # 写标记时借用、事后还原
    lock = Path(fx["lock"])
    assert lock.name == "00LOCK-tavfxr" and lock.parent == Path(fx["library"])
    now = time.time()
    entries = [lock, *lock.rglob("*")]
    assert len(entries) > 3
    # 整棵树（含目录自身）都超过产品的 600 秒门槛
    assert all(now - e.stat().st_mtime > 600 for e in entries)
    marker = json.loads((data / nativeggplot_setup.INTERRUPTED_MARKER).read_text(encoding="utf-8"))
    assert marker["library"] == fx["library"]
    # 产品自己认这个标记：装包前清掉指向目标库的锁
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(data))
    assert nativeggplot_setup.interrupted_library() == fx["library"]
    nativeggplot_setup._clear_stale_locks("unused-rscript", fx["library"])
    assert not lock.exists()


def test_bad_rscript_fixture_passes_the_shape_check_but_is_not_runnable(tmp_path):
    fx = envfaults.build_r_fixtures(
        R_ITEMS["env-r-bad-rscript"]["r_fault"], tmp_path, tmp_path / "data", "/real/Rscript"
    )
    path = Path(fx["rscript"])
    assert path.is_file() and path.stat().st_size == 0
    assert path.name in ("Rscript", "Rscript.exe")
    assert nativeggplot.resolve_rscript(str(path)) == str(path)  # 形状检查放行，起不来才是故障
    if os.name != "nt":
        assert not os.access(path, os.X_OK)
    assert fx["env"] == {} and fx["lock"] is None


def test_r_items_are_skipped_without_r_and_outside_baseline_and_a(monkeypatch, capsys):
    monkeypatch.setattr(harness, "real_rscript", lambda: None)
    ids = list(R_ITEMS)
    assert harness.skip_unsupported(CORPUS, ids) == []
    assert capsys.readouterr().out.count("SKIP（需要 R") == 3
    monkeypatch.setattr(harness, "real_rscript", lambda: "/some/Rscript")
    assert harness.skip_unsupported(CORPUS, ids) == ids

    ran = []
    monkeypatch.setattr(harness, "one_run", lambda *a, **k: ran.append(a))
    args = type("A", (), {"cond": "B", "only": ids, "reps": 1, "timeout": 1})
    harness.cmd_run(args)
    out = capsys.readouterr().out
    assert out.count("SKIP（R 题只跑 baseline / A，不跑 B）") == 3 and not ran


def test_bad_rscript_item_answers_free_text_questions_with_the_real_path(monkeypatch):
    monkeypatch.setattr(harness, "real_rscript", lambda: "/real/Rscript")
    item = R_ITEMS["env-r-bad-rscript"]
    free = {"kind": "choice", "tool": "ask_user", "allow_other": True, "options": [{"id": "a"}]}
    assert harness.answer_card(free, item, None) == ("other", "/real/Rscript")
    closed = {**free, "allow_other": False}
    assert harness.answer_card(closed, item, None) == ("a", None)
    assert harness.answer_card({"kind": "approve", "tool": "set_r_runtime"}, item, None) == (
        "yes",
        None,
    )
    # 别的题不受影响：照旧挑第一个选项
    assert harness.answer_card(free, R_ITEMS["env-r-missing-package"], None) == ("a", None)
