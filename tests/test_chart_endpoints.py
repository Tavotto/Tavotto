"""bind/compute 服务端点测试（SG10 / ADR 0182）：真实子进程脚手架 + 组合。"""

from __future__ import annotations

from pathlib import Path

import pytest

from tavotto import app as m
from tavotto.engine import chartdata, chartmodel, pool, project_watch

REPO = Path(__file__).resolve().parents[1]
CORPUS = REPO / "tests" / "support" / "svg_corpus"

BIND_REQUEST = {
    "axes_id": "ax1",
    "rect": [51.562344, 26.16, 297.637656, 183.717656],
    "x": {"p1_user": 0.0, "p1_value": 0.0, "p2_user": 1.0, "p2_value": 10.0, "scale": "linear"},
    "y": {"p1_user": 0.0, "p1_value": 0.0, "p2_user": 1.0, "p2_value": 100.0, "scale": "linear"},
    "series": [{"node": "line2d_13", "x_col": "x", "y_col": "y1", "style": {"color": "#1f77b4"}}],
    "completeness": "self-contained",
    "dataset_text": "x,y1\n0,0.0\n5,25.0\n10,100.0\n",
}


@pytest.fixture
def project(tmp_path, monkeypatch):
    m.reset_projects()
    root = tmp_path / "project"
    root.mkdir()
    (root / "chart.svg").write_bytes((CORPUS / "line_two_series.svg").read_bytes())
    m.open_project(str(root))
    monkeypatch.setenv("TAVOTTO_WORKER_PYTHON", pool.find_worker_python())
    monkeypatch.setattr(
        pool, "get", lambda *a, **k: pytest.fail("chart compute built a script session")
    )
    try:
        yield m.app.test_client(), root
    finally:
        pool.shutdown_all(figures_dir=str(root), wait=True)
        m.reset_projects()
        project_watch.stop()


def _inspect(client):
    response = client.get("/api/svg/chart/inspect?id=chart.svg")
    assert response.status_code == 200, response.json
    return response.json


def _bind(client, **overrides):
    return client.post(
        "/api/svg/chart/bind",
        json={
            **BIND_REQUEST,
            "file": "chart.svg",
            "scene_digest": _inspect(client)["scene_digest"],
            **overrides,
        },
    )


@pytest.mark.parametrize(
    ("text", "column"),
    [
        ('"x,unit",y1\n0,1\n5,25', "x,unit"),
        ('"x""unit";y1\n0;1\n5;25', 'x"unit'),
        ('"x\nunit"\ty1\n0\t1\n5\t25', "x\nunit"),
    ],
)
def test_chart_table_column_keys_can_be_used_for_binding(project, text, column):
    client, _root = project
    summary = client.post("/api/svg/chart/table", data=text, content_type="text/plain")
    assert summary.status_code == 200
    assert summary.json == {"columns": [column, "y1"], "rows": 2, "issue": None}

    series = {**BIND_REQUEST["series"][0], "x_col": summary.json["columns"][0]}
    response = _bind(client, dataset_text=text, series=[series])
    assert response.status_code == 200, response.json
    assert response.json["model"]["series"][0]["x"] == column


def test_bound_worksheet_keeps_its_width_without_allowing_wider_new_tables(project):
    client, _root = project
    chart = _bind(client).json
    model = chart["model"]
    columns = model["dataset"]["columns"]
    columns.update({f"v{i}": [1, 2, 3] for i in range(chartdata.MAX_COLUMNS - 1)})
    model["data_digest"] = chartmodel.digest_of(model["dataset"])
    width = len(columns)
    rows = list(zip(*columns.values(), strict=True))
    text = "\n".join("\t".join(map(str, row)) for row in [columns, *rows])
    route = "/api/svg/chart/table"
    assert client.post(route, data=text).json["issue"]["code"] == "data_too_wide"
    assert _bind(client, dataset_text=text).status_code == 422
    assert client.post(f"{route}?bound_width={width}", data=text).json == {
        "columns": list(columns),
        "rows": 3,
        "issue": None,
    }
    edited = _bind(client, existing_chart=chart, dataset_text=text.replace("25.0", "26.0"))
    assert edited.status_code == 200, edited.json
    assert edited.json["model"]["dataset"]["columns"] == {**columns, "y1": [0, 26, 100]}
    assert (
        _bind(
            client, existing_chart=chart, dataset_text=text.replace("\n", "\textra\n", 1)
        ).status_code
        == 422
    )


def test_bind_endpoint_returns_model_and_binding(project):
    client, _root = project
    response = _bind(client)
    assert response.status_code == 200
    body = response.json
    assert body["model"]["series"][0]["node"] == "line2d_13"
    assert body["binding"]["entries"] == [{"object": "series:s1", "node": "line2d_13"}]


def test_bind_endpoint_refuses_dirty_data_and_missing_file(project):
    client, root = project
    bad = _bind(client, dataset_text="x,y1\noops\n")
    assert bad.status_code == 422
    assert bad.json["code"] == "bind_evidence_invalid"
    # 诊断以结构化参数给界面：码 + 行列；英文 error 不是界面文案
    assert bad.json["params"]["issue_code"].startswith("data_")
    assert isinstance(bad.json["params"]["row"], int)
    missing = client.post("/api/svg/chart/bind", json={**BIND_REQUEST, "file": ""})
    assert missing.status_code == 422


def test_bind_requires_a_scene_digest(project):
    client, _root = project
    result = client.post("/api/svg/chart/bind", json={**BIND_REQUEST, "file": "chart.svg"})
    assert result.status_code == 422
    assert result.json["code"] == "chart_model_invalid"


def test_bind_rejects_regenerated_svg_with_the_same_node_ids(project):
    client, root = project
    before = _inspect(client)
    source = root / "chart.svg"
    original = source.read_bytes()
    regenerated = original.replace(b'viewBox="0 0 360 252"', b'viewBox="0 0 720 504"', 1)
    assert regenerated != original
    source.write_bytes(regenerated)
    current = _inspect(client)
    assert current["nodes"] == before["nodes"]
    assert current["view_box"] != before["view_box"]

    rejected = _bind(client, scene_digest=before["scene_digest"])

    assert rejected.status_code == 409
    assert rejected.json["code"] == "chart_source_changed"
    assert source.read_bytes() == regenerated
    rebound = _bind(client)
    assert rebound.status_code == 200
    assert rebound.json["binding"]["scene_digest"] == current["scene_digest"]


def test_compute_endpoint_renders_bound_region(project):
    client, root = project
    bound = _bind(client)
    model, binding = bound.json["model"], bound.json["binding"]
    before = (root / "chart.svg").read_bytes()
    response = client.post(
        "/api/svg/chart/compute", json={"file": "chart.svg", "model": model, "binding": binding}
    )
    assert response.status_code == 200
    body = response.json
    assert "<svg" in body["svg"]
    assert body["scene_digest"] == model["scene_digest"]
    # 独立核对：重算点位置落在公式上（x=5 → 0.5 轴分数 + rect 偏移由 facts 表达）
    pts = body["facts"]["series_points"]["s1"]
    assert pts[1]["x"] == pytest.approx(0.5, abs=1e-9)
    # 原文件零改动
    assert (root / "chart.svg").read_bytes() == before


def test_compute_endpoint_refuses_changed_scene(project):
    client, root = project
    bound = _bind(client)
    model, binding = bound.json["model"], bound.json["binding"]
    (root / "chart.svg").write_bytes(
        b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><rect/></svg>'
    )
    response = client.post(
        "/api/svg/chart/compute", json={"file": "chart.svg", "model": model, "binding": binding}
    )
    assert response.status_code == 422
    assert response.json["code"] == "chart_source_mismatch"


def test_compute_endpoint_refuses_engine_mismatch(project):
    client, _root = project
    bound = _bind(client)
    model = bound.json["model"]
    model["engine"]["matplotlib"] = "9.9.9-fake"
    response = client.post(
        "/api/svg/chart/compute",
        json={"file": "chart.svg", "model": model, "binding": bound.json["binding"]},
    )
    assert response.status_code == 409
    assert response.json["code"] == "chart_engine_mismatch"


# ---------------------------------------------------------------------------
# R03：不可变来源快照 + 完整渲染身份
# ---------------------------------------------------------------------------


def test_compute_source_changed_during_subprocess_returns_conflict(project, monkeypatch):
    """计算期间来源文件被改 → 409 `chart_source_changed`，不混合新旧字节。"""
    client, root = project
    bound = _bind(client)
    model, binding = bound.json["model"], bound.json["binding"]
    from tavotto import app as m

    def exploding_scaffold(model, frame):
        # 子进程「运行中」改写来源文件（模拟并发修改）
        (root / "chart.svg").write_bytes(
            b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><rect/></svg>'
        )
        return {
            "fragment": b'<svg xmlns="http://www.w3.org/2000/svg"><g id="tv-axes-ax1"/></svg>',
            "facts": {},
            "engine": model["engine"],
        }

    monkeypatch.setattr(m, "_chart_scaffold_via_worker", exploding_scaffold)
    response = client.post(
        "/api/svg/chart/compute",
        json={"file": "chart.svg", "model": model, "binding": binding},
    )
    assert response.status_code == 409
    assert response.json["code"] == "chart_source_changed"


def test_compute_returns_full_render_identity(project):
    """响应带 render_revision + model/binding digest + engine（R03 完整渲染身份）。"""
    client, _root = project
    bound = _bind(client)
    model, binding = bound.json["model"], bound.json["binding"]
    response = client.post(
        "/api/svg/chart/compute",
        json={"file": "chart.svg", "model": model, "binding": binding},
    )
    assert response.status_code == 200
    body = response.json

    from tavotto.engine import chartmodel

    want = chartmodel.panel_identity(
        chartmodel.SOURCE_DECLARATIVE, body["scene_digest"], model, binding
    )
    assert body["render_revision"] == want
    assert body["model_digest"] == chartmodel.digest_of(model)
    assert body["binding_digest"] == chartmodel.digest_of(binding)
    assert body["engine"]["matplotlib"] == model["engine"]["matplotlib"]
    # 同一模型/来源的重算身份稳定；换范围身份不同
    again = client.post(
        "/api/svg/chart/compute",
        json={"file": "chart.svg", "model": model, "binding": binding},
    )
    assert again.json["render_revision"] == body["render_revision"]


def test_compute_same_data_different_range_is_a_different_revision(project):
    client, _root = project
    bound = _bind(client)
    model, binding = bound.json["model"], bound.json["binding"]
    r1 = client.post(
        "/api/svg/chart/compute", json={"file": "chart.svg", "model": model, "binding": binding}
    )
    model2 = JSON_DEEPCOPY(model)
    model2["axes"][0]["xlim"] = [2.0, 6.0]
    r2 = client.post(
        "/api/svg/chart/compute", json={"file": "chart.svg", "model": model2, "binding": binding}
    )
    assert r1.json["render_revision"] != r2.json["render_revision"]


def test_compute_rejects_missing_scene_digest_mismatch_in_model(project):
    client, _root = project
    bound = _bind(client)
    model = JSON_DEEPCOPY(bound.json["model"])
    binding = bound.json["binding"]
    # 模型里钉的场景摘要与实际文件不一致 → verify_scene 拒绝
    model["scene_digest"] = "0" * 64
    response = client.post(
        "/api/svg/chart/compute", json={"file": "chart.svg", "model": model, "binding": binding}
    )
    assert response.status_code == 422
    assert response.json["code"] == "chart_source_mismatch"


def JSON_DEEPCOPY(obj):
    import copy

    return copy.deepcopy(obj)
