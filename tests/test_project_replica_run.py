"""真运行进程跑在独立副本上（ADR 0255 第一期）：身份仍是原项目，副本活到进程退出。"""

from __future__ import annotations

import json

import pytest

from tavotto.engine import pool, projectreplica as pr
from test_worker_overlay import WORKER_PY, needs_worker

SCRIPT = """\
import os
import matplotlib.pyplot as plt
import helper
HERE = os.path.dirname(os.path.abspath(__file__))
v = [float(x) for x in open(os.path.join(HERE, "data.csv"))]
fig, ax = plt.subplots()
ax.plot(v)
ax.set_title(helper.T)
fig.savefig(os.path.join(HERE, "fig.png"))
"""


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TAVOTTO_WORKER_PYTHON", str(WORKER_PY))
    monkeypatch.setenv(pr.ENV_SWITCH, "1")
    root = tmp_path / "proj"
    root.mkdir()
    (root / "fig.py").write_text(SCRIPT, encoding="utf-8")
    (root / "helper.py").write_text('T = "hello"\n', encoding="utf-8")
    (root / "data.csv").write_text("1\n3\n2\n", encoding="utf-8")
    (root / "fig.png").write_bytes(b"old")
    yield root
    pool.shutdown_all(wait=True)


def _worker(root, tmp_path, name):
    return pool.EngineWorker("fig.py", str(root), "__main__", tmp_path / name)


@needs_worker
def test_the_run_uses_a_copy_but_reports_the_project(project, tmp_path):
    w = _worker(project, tmp_path, "w")
    try:
        resp = w.ensure_built()
        assert w.replica is not None
        assert w.spec.project_root == str(project), "身份仍是原项目"
        text = json.dumps(resp, ensure_ascii=False)
        assert w.replica.token not in text, "副本路径不外露"
        assert "data.csv" in json.dumps(w.last_build_inputs_read), "输入照旧认得出"
        assert (project / "fig.png").read_bytes() == b"old"
    finally:
        holder = w.replica.root.parent
        w.shutdown()
    assert not holder.exists(), "进程退出后副本删掉"


@needs_worker
def test_two_open_figures_do_not_share_a_copy(project, tmp_path):
    a = _worker(project, tmp_path, "a")
    try:
        a.ensure_built()
        (project / "data.csv").write_text("9\n9\n", encoding="utf-8")
        b = _worker(project, tmp_path, "b")
        try:
            b.ensure_built()
            assert (a.replica.root / "data.csv").read_text(encoding="utf-8") == "1\n3\n2\n"
            assert (b.replica.root / "data.csv").read_text(encoding="utf-8") == "9\n9\n"
        finally:
            b.shutdown()
        assert a.replica.root.exists()
    finally:
        a.shutdown()


@needs_worker
def test_a_script_error_points_at_the_project_file(project, tmp_path):
    (project / "fig.py").write_text("raise ValueError(__file__)\n", encoding="utf-8")
    w = _worker(project, tmp_path, "e")
    try:
        with pytest.raises(pool.WorkerError) as err:
            w.ensure_built()
        shown = f"{err.value} {err.value.traceback_text}"
        assert str(project / "fig.py") in shown and w.replica.token not in shown
    finally:
        w.shutdown()


@needs_worker
def test_off_by_default_runs_in_the_project(project, tmp_path, monkeypatch):
    monkeypatch.delenv(pr.ENV_SWITCH)
    w = _worker(project, tmp_path, "off")
    try:
        w.ensure_built()
        assert w.replica is None and not pr.base_dir().exists()
    finally:
        w.shutdown()
