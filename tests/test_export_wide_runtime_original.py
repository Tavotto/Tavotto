"""宽幅、零编辑的脚本图做「原图导出」（PDF + PNG + TIFF，600 ppi，后台作业）必须成功，连做三次也一样。

来自一份 1.0.3 Windows 反馈包：项目在非 ASCII 目录里，一张约 370×79 mm、上千个色块的图开进单图编辑后
原图导出，三次都在取源一步失败（`export_failed`）。这里按同样的形状自己构造数据走一遍，Windows Lab 上跑。
"""

from __future__ import annotations

import json
import sys
import time

import pytest

from tavotto import app as m
from tavotto.engine import exportjob, figcapture, pool, project_watch

SCRIPT = """import matplotlib.pyplot as plt
import numpy as np

def main():
    rng = np.random.default_rng(0)
    fig, ax = plt.subplots(figsize=(370 / 25.4, 78.7 / 25.4))
    xs = np.arange(1700)
    ax.bar(xs, rng.random(1700), width=0.8, color="steelblue")
    ax.plot(xs, rng.random(1700), lw=0.5, color="black")
    ax.set_title("宽幅图 wide")
    fig.savefig("宽幅.pdf")
"""


@pytest.fixture
def project(tmp_path, monkeypatch):
    m.reset_projects()
    m.app.config["TESTING"] = True
    monkeypatch.setenv("TAVOTTO_WORKER_PYTHON", sys.executable)
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("MPLCONFIGDIR", str(tmp_path / "mpl"))
    monkeypatch.setattr(m, "EXPORT_DIR", tmp_path / "exports")
    root = tmp_path / "主图与附图" / "数据与脚本" / "作图脚本"
    root.mkdir(parents=True)
    (root / "宽幅.py").write_text(SCRIPT, encoding="utf-8")
    (root / "tavotto_registry.json").write_text(
        json.dumps(
            {
                "version": 1,
                "scripts": {
                    "宽幅.py": {"entry": "main", "cost": "light", "notes": "", "stems": ["宽幅"]}
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    m.open_project(str(root))
    exportjob.reset_for_tests()
    yield m.app.test_client(), root
    pool.shutdown_all(figures_dir=str(root), wait=True)
    m.reset_projects()
    project_watch.stop()
    exportjob.reset_for_tests()
    from tavotto.rendercore import renderhost

    renderhost.shutdown_shared()


def _settle(client, job_id, timeout=240.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        body = client.get(f"/api/export/state?job_id={job_id}").get_json()
        if body.get("status") not in ("pending", "running"):
            return body
        time.sleep(0.2)
    raise AssertionError(f"导出作业 {job_id} 超时")


def test_wide_zero_edit_runtime_figure_exports_original_three_times(project):
    client, _ = project
    resp = client.post("/api/registry/probe", json={"script": "宽幅.py"})
    assert resp.status_code == 200 and resp.get_json().get("registered"), resp.get_json()
    source = figcapture.runtime_asset_id("宽幅.py", "宽幅")
    rendered = client.post("/api/engine/render", json={"id": source, "patches": []})
    assert rendered.status_code == 200, rendered.get_json()
    spec = {
        "scope": "original",
        "filename": "宽幅导出",
        "formats": ["pdf", "png", "tiff"],
        "ppi": 600,
        "background": "white",
        "overwrite": "replace",
        "original": {"figure_id": source, "overrides": [], "source_kind": "vector"},
    }
    for attempt in range(3):
        started = client.post("/api/export/start", json=spec)
        assert started.status_code == 200, started.get_json()
        body = _settle(client, started.get_json()["job_id"])
        assert body["status"] == "done", (attempt, body)
        assert {o["format"] for o in body["outputs"] if o["status"] == "done"} == {
            "pdf",
            "png",
            "tiff",
        }, body
