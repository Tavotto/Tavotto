"""Counterexamples for the seeded chart oracle and its CI exit status."""

from __future__ import annotations

import base64
import json
import math
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts" / "ci"))
import render_reliability as rr  # noqa: E402


def test_nearest_rank_and_distinct_seeded_inputs():
    assert rr.percentiles([*range(100, 0, -1)]) == {"n": 100, "p50": 50, "p95": 95, "p99": 99}
    assert rr.chart(rr.SEED) == rr.chart(rr.SEED)
    assert len({rr.digest(rr.chart(rr.SEED + i)) for i in range(300)}) == 300


def _drawing():
    # Deliberately hand-authored coordinates. (0, 0) is the bottom-left in
    # the source, and (10, 90) in the SVG frame. Do not use the production renderer.
    data = {"x": [0, 0.5, 1], "y1": [0, 1, 0], "y2": [1, 0.5, 0]}
    payload = rr.chart(rr.SEED)
    payload["model"]["dataset"]["columns"] = data
    payload["patches"][0]["value"] = 5
    fragment = (
        '<svg><g id="axes_0.lines_0"><path style="stroke: #ff0000; stroke-width: 5" '
        'd="M 10 90 L 50 10 L 90 90"/></g>'
        '<g id="axes_0.lines_1"><path style="stroke: #0000ff; stroke-width: 3" '
        'd="M 10 10 L 50 50 L 90 90"/></g></svg>'
    )
    reply = {
        "ok": True,
        "roles": {},
        "manifest": {"elements": []},
        "facts": {"series_points": {}},
        "fragment_b64": base64.b64encode(fragment.encode()),
    }
    for i, (color, width) in enumerate([("#ff0000", 5), ("#0000ff", 3)]):
        gid = f"axes_0.lines_{i}"
        reply["roles"][f"series:s{i + 1}"] = {"primary_gid": gid}
        reply["facts"]["series_points"][f"s{i + 1}"] = [
            {"x": x, "y": y} for x, y in zip(data["x"], data[f"y{i + 1}"], strict=True)
        ]
        reply["manifest"]["elements"].append(
            {
                "gid": gid,
                "role": "line",
                "editable": [
                    {"prop": "color", "value": color},
                    {"prop": "linewidth", "value": width},
                ],
            }
        )
    return payload, reply


@pytest.mark.parametrize(
    ("before", "after", "failure"),
    [
        (b"L 50 10", b"L 50 11", "svg_y"),
        (b"L 50 10", b"L 60 10", "svg_x"),
        (b"L 50 50", b"", "point_count"),
        (b"#0000ff", b"#ff0000", "svg_style"),
        (b"width: 5", b"width: 3", "svg_style"),
    ],
)
def test_rejects_visually_or_scientifically_wrong_svgs(before, after, failure):
    payload, reply = _drawing()
    rr.check_chart(payload, reply)
    raw = base64.b64decode(reply["fragment_b64"])
    assert before in raw
    reply["fragment_b64"] = base64.b64encode(raw.replace(before, after))
    with pytest.raises(rr.CheckError, match=failure):
        rr.check_chart(payload, reply)


def test_valid_svg_alone_cannot_certify_edited_data_or_binding():
    payload, reply = _drawing()
    rr.check_chart(payload, reply)
    reply["facts"]["series_points"]["s2"][0]["x"] = 0.1
    with pytest.raises(rr.CheckError, match="display_fraction"):
        rr.check_chart(payload, reply)
    payload, reply = _drawing()
    reply["roles"]["series:s1"]["primary_gid"] = "axes_0.lines_1"
    with pytest.raises(rr.CheckError, match="binding"):
        rr.check_chart(payload, reply)
    payload, reply = _drawing()
    reply["manifest"]["elements"][0]["editable"][1]["value"] = 3
    with pytest.raises(rr.CheckError, match="series_edit"):
        rr.check_chart(payload, reply)


def trials():
    return [
        dict(
            index=i,
            input_sha256=rr.digest(i),
            first_ok=True,
            first_ms=3,
            injections=1,
            recovered=True,
            detect_ms=5,
            begin_recovery_ms=6,
            recovery_ms=34,
            phase=("draw_start", "first_series", "draw_end")[i % 3],
        )
        for i in range(100)
    ]


def test_gate_cannot_ignore_missing_repeated_or_invalid_trials():
    rows = trials()
    assert not rr.failures(rr.summarize(rows, "draw"), "draw", len(rows))
    assert rr.failures(rr.summarize(rows[:-1], "draw"), "draw", len(rows))
    for key, bad in [
        ("input_sha256", rows[1]["input_sha256"]),
        ("injections", 0),
        ("first_ok", False),
        ("recovered", False),
        ("first_ms", -1),
        ("begin_recovery_ms", math.nan),
        ("detect_ms", math.inf),
        ("recovery_ms", None),
    ]:
        altered = [dict(rows[0], **{key: bad}), *rows[1:]]
        assert rr.failures(rr.summarize(altered, "draw"), "draw", len(rows)), key
    del rows[0]["detect_ms"]
    assert rr.failures(rr.summarize(rows, "draw"), "draw", len(rows))


@pytest.mark.parametrize("metric", ["begin_recovery_ms", "detect_ms"])
def test_recovery_speed_gates_the_tail_not_a_single_slow_frame(metric):
    rows = trials()
    for row in rows[:5]:
        row[metric] = 1001
    assert not rr.failures(rr.summarize(rows, "draw"), "draw", len(rows))
    rows[5][metric] = 1001
    assert rr.failures(rr.summarize(rows, "draw"), "draw", len(rows))


def test_repeated_fault_at_one_phase_invalidates_a_large_draw_run():
    rows = [dict(r, phase="draw_start") for r in trials()]
    assert rr.failures(rr.summarize(rows, "draw"), "draw", len(rows))


def test_inline_preview_checks_visible_glyphs_and_both_curves():
    import xml.etree.ElementTree as ET

    import bench_render

    patch = {"gid": "axes_0.title", "prop": "fontsize", "value": 9.5}
    svg = """<svg xmlns="http://www.w3.org/2000/svg">
       <defs><path id="g" d="M 1 0 L 2 1" /></defs>
       <g id="axes_0.lines_0"><path d="M 0 1 L 2 3" /></g>
       <g id="axes_0.lines_1"><path d="M 0 1 L 2 4" /></g>
       <g id="axes_0.title"><g transform="translate(14 15) scale(0.095 -0.095)"><use href="#g" /></g></g>
    </svg>"""
    paths = bench_render.curve_paths(ET.fromstring(svg))
    assert bench_render.paired_preview({"svg": svg}, patch, paths)
    for bad in (
        None,
        "",
        "<svg>",
        "<svg/>",
        svg.replace("0.095", "0.085"),
        svg.replace("lines_1", "lines_0"),
        svg.replace("L 2 4", "L 2 3"),
        svg.replace("axes_0.title", "axes_1.title"),
        svg.replace("use ", "path "),
        svg.replace("#g", "#missing"),
    ):
        assert not bench_render.paired_preview({"svg": bad}, patch, paths)


def test_sweep_changes_size_every_time_even_with_a_two_revision_stale_reply():
    import bench_render

    patch = {"gid": "axes_0.title", "prop": "fontsize", "value": 9}
    values = [bench_render._variant(patch, i, sweep=True)[0]["value"] for i in range(60)]
    assert len(set(values)) == 60 and 9 not in values
    assert min(values) == 8.5 and max(values) == 9.5
    # Keep the previous repeated two-step workload for non-inline baselines and soak.
    assert [bench_render._variant(patch, i)[0]["value"] for i in range(3)] == [8.5, 9.5, 8.5]


def test_fast_blank_or_stale_edit_cannot_satisfy_the_hot_budget():
    import bench_render
    import benchmark as bm

    edit = {"gid": "axes_0.title", "prop": "fontsize", "value": 9.5}
    field = {"prop": "fontsize", "type": "number", "value": 9.5}
    response = {"manifest": {"elements": [{"gid": edit["gid"], "editable": [field]}]}}
    assert bench_render.confirmed_edit(response, [edit])
    assert not bench_render.confirmed_edit(response, [])
    assert not bench_render.confirmed_edit({}, [edit])
    field["value"] = 8.5
    assert not bench_render.confirmed_edit(response, [edit])
    row = {
        "id": "Fig1_kinetics.pdf",
        "hot_n": 60,
        "confirmed_hot_edits": 60,
        "paired_previews": 60,
        "distinct_hot_edits": 60,
        "svg_bytes": 42,
        "export_ok": True,
        "patch": "axes_0.title.fontsize",
        "hot_samples": [{"wall_ms": n} for n in range(1, 61)],
    }
    assert bm.hot_budget({"rows": [row]}, 60)["p95"] == 57
    for bad in [
        {"confirmed_hot_edits": 59},
        {"paired_previews": 59},
        {"distinct_hot_edits": 2},
        {"distinct_hot_edits": None},
        {"distinct_hot_edits": 61},
        {"svg_bytes": 0},
        {"export_ok": False},
        {"id": "other.pdf"},
        {"hot_n": 61},
        {"patch": "(空列表)"},
        {"hot_samples": row["hot_samples"][:-1]},
        {"hot_samples": [*row["hot_samples"][:-1], {"wall_ms": math.inf}]},
    ]:
        with pytest.raises(bm.CiError):
            bm.hot_budget({"rows": [{**row, **bad}]}, 60)
    with pytest.raises(bm.CiError):
        bm.hot_budget({"rows": [row, row]}, 60)


def test_lab_runs_benchmark_on_every_mode_including_scheduled_main():
    import yaml

    wf = Path(__file__).resolve().parents[1] / ".github/workflows/_lab-qualification.yml"
    steps = yaml.safe_load(wf.read_text(encoding="utf-8"))["jobs"]["qualify"]["steps"]
    (step,) = [s for s in steps if s.get("name") == "性能回归"]
    # The caller in ci-infra dispatches main on a schedule. Its event is not a push.
    assert "if" not in step
    assert step.get("continue-on-error", False) is False
    assert "scripts/ci/benchmark.py" in step["run"]
    assert "--check-render-budget" in step["run"]
    assert "--check-render-matrix" in step["run"]
    assert "--check-cold-start" in step["run"]
    pr = yaml.safe_load(wf.with_name("ci.yml").read_text(encoding="utf-8"))
    (smoke,) = [
        s
        for j in pr["jobs"].values()
        for s in j.get("steps", [])
        if "scripts/ci/benchmark.py" in s.get("run", "")
    ]
    assert "--check-cold-start" in smoke["run"]
    assert smoke.get("continue-on-error", False) is False


def cold_rows(n=60):
    return [
        {
            "attempt": i + 1,
            "boot_ms": 700.0,
            "http_ms": 1200.0,
            "launch_ms": 2100.0,
            "script_exec_ms": 100.0,
            "script_build_ms": 500.0,
            "manifest_ok": True,
            "preview_ok": True,
        }
        for i in range(n)
    ]


def test_cold_budget_subtracts_per_request_and_requires_every_attempt():
    import cold_render as cold

    rows = cold_rows()
    # Different trials at P95 of launch and script. Subtract before sorting.
    for row in rows[-3:]:
        row.update(launch_ms=3400, script_exec_ms=200)
    rows[-4].update(launch_ms=3100)
    rows[0].update(script_exec_ms=400)
    record = {"samples": rows}
    checked = cold.budget(record, 60, smoke=False)
    assert (checked["p95"], checked["p99"]) == (3000, 3200)
    assert checked["stages"]["launch_ms"]["p95"] == 3100
    assert record["confirmed"] == 60
    for bad in (
        {"attempt": 2},
        {"failure": "TimeoutExpired"},
        {"preview_ok": False},
        {"manifest_ok": False},
        {"script_exec_ms": None},
        {"script_exec_ms": 600},
        {"script_build_ms": 1300},
        {"launch_ms": 1899},
        {"http_ms": math.nan},
        {"boot_ms": True},
    ):
        changed = {"samples": [rows[0] | bad, *rows[1:]]}
        with pytest.raises(cold.CiError):
            cold.budget(changed, 60, smoke=False)
        assert changed["confirmed"] == 59 and changed["failed_attempts"] == [1]
    with pytest.raises(cold.CiError):
        cold.budget({"samples": rows[:-1]}, 59, smoke=False)
    with pytest.raises(cold.CiError):
        cold.budget({"samples": rows[:-1]}, 60, smoke=False)


def test_cold_preview_uses_glyph_origins_from_the_actual_pdf(tmp_path):
    """Read the finished PDF, independently of both Matplotlib and Tavotto."""
    import ctypes
    import os
    import re
    import subprocess
    import xml.etree.ElementTree as ET

    import pypdfium2 as pdfium

    import cold_render as cold

    where = tmp_path / "reference"
    subprocess.run(
        [sys.executable, cold.__file__, "--native-reference", where],
        env={**os.environ, "MPLBACKEND": "Agg", "MPLCONFIGDIR": str(tmp_path / "mpl")},
        check=True,
        timeout=120,
    )
    svg = ET.parse(where / "reference.svg")
    with pdfium.PdfDocument(where / cold.PANEL) as doc:
        page = doc[0]
        text = page.get_textpage()
        raw = pdfium.raw
        chars = "".join(
            chr(raw.FPDFText_GetUnicode(text.raw, i)) for i in range(text.count_chars())
        )
        for gid, label in (
            ("title", "Line"),
            ("xlabel", "x"),
            ("ylabel", "y"),
            ("legend.texts_0", "sin"),
            ("legend.texts_1", "cos"),
        ):
            node = svg.find(f".//{{*}}g[@id='axes_0.{gid}']/{{*}}g")
            assert node is not None
            move = re.match(r"translate\(([-.\d]+) ([-.\d]+)\)", node.get("transform", ""))
            assert move, gid
            x, y = ctypes.c_double(), ctypes.c_double()
            assert chars.count(label) == 1
            assert raw.FPDFText_GetCharOrigin(
                text.raw, chars.index(label), ctypes.byref(x), ctypes.byref(y)
            )
            # PDFium stores single precision points. SVG translates from the top.
            assert tuple(map(float, move.groups())) == pytest.approx(
                (x.value, page.get_height() - y.value), abs=0.0001, rel=0
            ), gid
        text.close()
        page.close()


def test_cold_reference_checks_both_arrays_visible_paths_and_title():
    import cold_render as cold

    svg = """<svg xmlns="http://www.w3.org/2000/svg">
    <defs><path id="ref" d="M 1 1 L 3 4"/></defs>
    <g id="axes_0.lines_0"><path d="M 1 2 L 3 5" style="stroke: red" /></g>
    <g id="axes_0.lines_1"><path d="M 1 2 L 9 6" /></g>
    <g id="axes_0.title"><g transform="translate(14 15) scale(0.12 -0.12)">
    <use href="#ref"/><use href="#ref" transform="translate(10)"/>
    <use href="#ref"/><use href="#ref"/></g></g></svg>"""
    signature = cold.preview_signature(svg)
    for before, after in (
        ("3 4", "3 0"),
        ("9 6", "9 7"),
        ("red", "blue"),
        ('id="axes_0.lines_0"', 'opacity="0" id="axes_0.lines_0"'),
        ('id="axes_0.title"', 'visibility="hidden" id="axes_0.title"'),
        ("</svg>", '<rect width="200" height="200" fill="white"/></svg>'),
        ("14 15", "14 16"),
        ("translate(10)", "translate(11)"),
    ):
        assert cold.preview_signature(svg.replace(before, after)) != signature
    with pytest.raises(ValueError):
        cold.preview_signature(svg.replace('<use href="#ref"/>', "", 1))

    expected = {f"axes_0.lines_{i}": {"sha256": str(i) * 64, "shape": [200, 2]} for i in range(2)}
    title = {
        "gid": "axes_0.title",
        "editable": [
            {"type": "number", "prop": "fontsize", "value": 12},
            {"type": "text", "prop": "text", "value": "Line"},
        ],
    }
    elements = [title]
    for gid, data in expected.items():
        elements.append(
            {
                "gid": gid,
                "role": "line",
                "data_fingerprint": {"status": "ok", "parts": {"xy": data | {"finite": 400}}},
            }
        )
    reply = {"manifest": {"elements": elements}}
    assert cold.correct_manifest(reply, expected)
    for i in range(1, 3):
        xy = elements[i]["data_fingerprint"]["parts"]["xy"]
        for name, bad in (("sha256", "0" * 63), ("finite", 399), ("shape", [2, 200])):
            saved, xy[name] = xy[name], bad
            assert not cold.correct_manifest(reply, expected)
            xy[name] = saved
    title["editable"][1]["value"] = "Wrong"
    assert not cold.correct_manifest(reply, expected)


def test_cold_gate_modes_and_baseline(tmp_path, monkeypatch):
    import benchmark as bm
    import cold_render as cold

    (tmp_path / "tmp").mkdir()
    monkeypatch.setattr(bm, "ensure_layout", lambda: tmp_path)
    monkeypatch.setattr(bm, "run_metadata", lambda mode: {"sha": "abc"})
    monkeypatch.setattr(bm, "check_environment", lambda: (True, {}))
    monkeypatch.setattr(bm, "summary", lambda *_: None)
    row = {
        "id": bm.SIMPLE_PANEL,
        "hot_n": 60,
        "confirmed_hot_edits": 60,
        "paired_previews": 60,
        "distinct_hot_edits": 60,
        "patch": "axes_0.title.fontsize",
        "svg_bytes": 42,
        "export_ok": True,
        "hot_samples": [{"wall_ms": 100} for _ in range(60)],
    }
    monkeypatch.setattr(bm, "measure", lambda *_: {"rows": [row]})
    rows = cold_rows()
    monkeypatch.setattr(cold, "measure", lambda python, n, tmp, ev: ev.update(samples=rows[:n]))
    args = [
        "--check-cold-start",
        "--repeat",
        "60",
        "--check-render-budget",
        "--gate",
        "false",
        "--mode",
    ]
    report = tmp_path / "reports/benchmark.json"
    for r in rows[-4:]:
        r["launch_ms"] = 3100.1
    # A failed first run cannot create a passing baseline.
    assert bm.main([*args, "main"]) == 1
    assert bm.load_baseline(tmp_path) is None
    rows[-4]["launch_ms"] = 2100
    assert bm.main([*args, "main"]) == 0
    prior = bm.load_baseline(tmp_path)
    assert prior["cold_budget"]["p95"] == prior["metrics"][cold.METRIC] == 2000
    rows[-4]["launch_ms"] = 2700
    assert bm.main([*args, "release"]) == 1
    data = json.loads(report.read_text(encoding="utf-8"))
    assert data["baseline_cold_budget"] == prior["cold_budget"]
    assert data["cold_budget"]["p95"] == 2600
    rows[0]["launch_ms"] = 8000
    assert bm.main([*args, "pr"]) == 0
    data = json.loads(report.read_text(encoding="utf-8"))
    assert data["cold_budget"]["n"] == 1 and data["cold_budget"]["limit_ms"] is None
    assert cold.METRIC not in data["metrics"]
    rows[0]["preview_ok"] = False
    assert bm.main([*args, "pr"]) == 1
    data = json.loads(report.read_text(encoding="utf-8"))
    assert data["code"] == "cold_invalid"
    assert data["cold_evidence"]["failed_attempts"] == [1]
    assert bm.load_baseline(tmp_path) == prior


def test_quick_check_enforces_exact_edits_and_p95_without_lab_history(tmp_path, monkeypatch):
    import benchmark as bm

    monkeypatch.setattr(bm, "ensure_layout", lambda: tmp_path)
    monkeypatch.setattr(bm, "run_metadata", lambda mode: {"mode": mode})
    monkeypatch.setattr(bm, "check_environment", lambda: (True, {"reasons": []}))
    monkeypatch.setattr(bm, "summary", lambda *_: None)
    monkeypatch.setattr(bm, "load_baseline", lambda *_: pytest.fail("read lab baseline"))
    monkeypatch.setattr(bm, "save_baseline", lambda *_: pytest.fail("overwrote lab baseline"))
    (tmp_path / "tmp").mkdir()
    row = {
        "id": "Fig1_kinetics.pdf",
        "hot_n": 60,
        "confirmed_hot_edits": 60,
        "paired_previews": 60,
        "distinct_hot_edits": 60,
        "patch": "axes_0.title.fontsize",
        "svg_bytes": 42,
        "export_ok": True,
        "hot_samples": [{"wall_ms": 55} for _ in range(60)],
    }

    def measure(python, figures, repeat, dest, inline):
        assert inline and repeat == 60
        return {"rows": [row]}

    monkeypatch.setattr(bm, "measure", measure)
    args = ["--mode", "pr", "--repeat", "60", "--check-render-budget"]
    with pytest.raises(SystemExit) as exc:
        bm.main(args[:-1])
    assert exc.value.code != 0
    row["hot_samples"][0]["wall_ms"] = 700
    assert bm.main(args) == 0  # one isolated slow request
    report = tmp_path / "reports" / "benchmark.json"
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["render_budget"]["p95"] == 55
    assert payload["render_budget"]["p99"] == 700
    assert len(payload["render_budget"]["wall_ms"]) == 60
    assert not payload["render_budget_enforced"] and not payload["baseline_updated"]
    assert not payload["render_budget_exceeded"]
    for sample in row["hot_samples"][1:4]:
        sample["wall_ms"] = 300.1
    assert bm.main(args) == 0  # 托管机上超预算只记录
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["ok"] and payload["render_budget_exceeded"]
    row["hot_samples"][1]["wall_ms"] = 300
    row["paired_previews"] -= 1
    row["hot_samples"][9].update(manifest_layout_ms=4.5, path="sensitive", title="secret")
    assert bm.main(args) == 1
    payload = json.loads(report.read_text(encoding="utf-8"))
    assert payload["code"] == "unverified_render"
    assert payload["render_samples"][9] == {"wall_ms": 55, "manifest_layout_ms": 4.5}
    assert payload["render_samples"][2]["wall_ms"] == 300.1
    assert payload["render_counts"]["paired_previews"] == 59


def test_budget_stops_bad_first_run_and_does_not_pollute_a_baseline(tmp_path, monkeypatch):
    import benchmark as bm

    monkeypatch.setattr(bm, "ensure_layout", lambda: tmp_path)
    monkeypatch.setattr(bm, "run_metadata", lambda mode: {"sha": "abc"})
    monkeypatch.setattr(bm, "check_environment", lambda: (True, {"reasons": []}))
    monkeypatch.setattr(bm, "summary", lambda *_: None)
    (tmp_path / "tmp").mkdir()
    row = {
        "id": "Fig1_kinetics.pdf",
        "hot_n": 60,
        "confirmed_hot_edits": 60,
        "paired_previews": 60,
        "distinct_hot_edits": 60,
        "patch": "axes_0.title.fontsize",
        "svg_bytes": 42,
        "export_ok": True,
        "hot": {"total_ms": 50},
        "hot_samples": [{"wall_ms": n} for n in range(1, 61)],
    }
    monkeypatch.setattr(bm, "measure", lambda *_: {"rows": [row]})
    args = ["--mode", "main", "--repeat", "60", "--check-render-budget", "--gate", "false"]
    for sample in row["hot_samples"][-4:]:
        sample["wall_ms"] = 301
    assert bm.main(args) == 1
    assert bm.load_baseline(tmp_path) is None
    row["hot_samples"][-4]["wall_ms"] = 300
    assert bm.main(args) == 0
    assert bm.load_baseline(tmp_path)["metrics"]["Fig1_kinetics.pdf::hot_wall_p95_ms"] == 300
    previous = bm.load_baseline(tmp_path)
    assert previous["render_budget"]["p95"] == 300
    row["hot_samples"][-4]["wall_ms"] = 29
    assert bm.main(["--mode", "release", "--check-render-budget", "--repeat", "60"]) == 0
    result = json.loads((tmp_path / "reports/benchmark.json").read_text(encoding="utf-8"))
    assert result["baseline_render_budget"] == previous["render_budget"]
    assert result["render_budget"]["p95"] == 56
    assert result["render_budget"]["p99"] == 301
    assert result["baseline_metadata"] == {"sha": "abc"}
    assert bm.load_baseline(tmp_path) == previous
    monkeypatch.setattr(bm, "check_environment", lambda: (False, {"reasons": ["busy"]}))
    row["hot_samples"][-4]["wall_ms"] = 29
    assert bm.main([*args, "--allow-contaminated"]) == 1
    assert bm.load_baseline(tmp_path)["metrics"]["Fig1_kinetics.pdf::hot_wall_p95_ms"] == 300


@pytest.mark.parametrize(
    "name,counts", [("decay_series.pdf", (6,)), ("multi_panel.pdf", (1, 1, 1, 1))]
)
def test_fixed_matrix_requires_every_curve_at_its_original_axis(name, counts):
    import xml.etree.ElementTree as ET

    import bench_render as br

    curves = [
        f'<g id="axes_{i}.lines_{j}"><path d="M 0 1 L {i + 2} {j + 1}"/></g>'
        for i, n in enumerate(counts)
        for j in range(n)
    ]
    xml = '<svg xmlns="http://www.w3.org/2000/svg">' + "".join(curves) + "</svg>"
    paths = br.curve_paths(ET.fromstring(xml), name)
    assert len(paths) == sum(counts)
    for last in ("", curves[0], curves[-1] + curves[0], curves[-1].replace("M 0 1", "M 0 2")):
        assert br.curve_paths(ET.fromstring(xml.replace(curves[-1], last)), name) != paths


def test_lab_cannot_average_away_missing_or_over_budget_panels(tmp_path, monkeypatch):
    import benchmark as bm

    monkeypatch.setattr(bm, "ensure_layout", lambda: tmp_path)
    monkeypatch.setattr(bm, "run_metadata", lambda mode: {"sha": "abc"})
    monkeypatch.setattr(bm, "check_environment", lambda: (True, {}))
    monkeypatch.setattr(bm, "summary", lambda *_: None)
    (tmp_path / "tmp").mkdir()
    panels = ("Fig1_kinetics.pdf", "decay_series.pdf", "multi_panel.pdf")
    rows = [
        dict(
            id=panel,
            hot_n=60,
            confirmed_hot_edits=60,
            paired_previews=60,
            distinct_hot_edits=60,
            patch="axes_0.title.fontsize",
            svg_bytes=42,
            export_ok=True,
            hot_samples=[{"wall_ms": ms} for _ in range(60)],
        )
        for panel, ms in zip(panels, (300, 800, 1500))
    ]
    monkeypatch.setattr(bm, "measure", lambda *_: {"rows": rows[:1]})
    monkeypatch.setattr(bm, "measure_matrix", lambda *_: {"rows": rows[1:]})
    args = ["--mode", "main", "--repeat", "60", "--check-render-budget", "--check-render-matrix"]
    report = tmp_path / "reports/benchmark.json"
    for row in rows[1:]:
        row["paired_previews"] -= 1
        assert bm.main(args) == 1
        fail = json.loads(report.read_text(encoding="utf-8"))
        assert fail["matrix_evidence"][row["id"]]["render_counts"]["paired_previews"] == 59
        row["paired_previews"] += 1
        for sample in row["hot_samples"][-4:]:
            sample["wall_ms"] += 1
        assert bm.main(args) == 1
        assert bm.load_baseline(tmp_path) is None
        for sample in row["hot_samples"][-4:]:
            sample["wall_ms"] -= 1
    assert bm.main(args) == 0
    snapshot = bm.load_baseline(tmp_path)
    assert snapshot["matrix_budgets"]["multi_panel.pdf"]["p95"] == 1500
    rows.pop()
    assert bm.main(args) == 1
    assert bm.load_baseline(tmp_path) == snapshot


def test_installed_build_proof_checks_each_artifact_and_the_running_page(tmp_path):
    from support.installed_render import installed_build_proof

    checkout = tmp_path / "src"
    shell = checkout / "src-tauri/target/release/nsis/packaged-shell/Tavotto.exe"
    # Tauri restores the unpatched release binary after the NSIS build.
    unpatched = checkout / "src-tauri/target/release/Tavotto.exe"
    unpatched.parent.mkdir(parents=True)
    unpatched.write_bytes(b"before-bundling")
    exe = tmp_path / "自选 目录/Tavotto/Tavotto.exe"
    entry = "/assets/index-Ab_3-19.js"
    built = checkout / "dist/Tavotto"
    installed = exe.parent / "sidecar/Tavotto"
    targets = [(shell, exe, b"shell")]
    for rel, content in {
        "Tavotto.exe": b"sidecar",
        "_internal/tavotto-workerd.exe": b"supervisor",
        "_internal/tavotto/engine/worker.py": b"worker",
        "_internal/tavotto/web/index.html": f'<script type="module" crossorigin src="{entry}"></script>'.encode(),
        "_internal/tavotto/web" + entry: b"entry",
    }.items():
        targets.append((built / rel, installed / rel, content))
    for reference, actual, content in targets:
        for p in (reference, actual):
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(content)
    proof = installed_build_proof(checkout, exe, [entry])
    assert set(proof) == {"shell", "sidecar", "supervisor", "worker", "html", "entry"}
    assert all(len(value) == 64 for value in proof.values())
    for _, actual, content in targets:
        actual.write_bytes(b"replaced")
        with pytest.raises(ValueError, match="changed"):
            installed_build_proof(checkout, exe, [entry])
        actual.write_bytes(content)
    for modules in [[], [entry, entry], ["/assets/index-older.js"], ["../outside"]]:
        with pytest.raises(ValueError, match="WebView2"):
            installed_build_proof(checkout, exe, modules)
    (built / "_internal/tavotto/web/index.html").write_text(
        '<script type="module" src="/assets/../../outside"></script>', encoding="utf-8"
    )
    with pytest.raises(ValueError, match="local module"):
        installed_build_proof(checkout, exe, [entry])


def test_installed_profile_blocks_background_install_without_touching_existing_config(tmp_path):
    from support.installed_render import prepare_desktop_profile

    cfg = tmp_path / "new"
    prepare_desktop_profile(cfg)
    path = cfg / "config.json"
    assert json.loads(path.read_text("utf-8")) == {"updates": {"auto_download": False}}
    path.write_bytes(b"existing")
    with pytest.raises(FileExistsError):
        prepare_desktop_profile(cfg)
    assert path.read_bytes() == b"existing"


def test_installed_cold_summary_uses_each_launch_and_keeps_failures():
    from support.installed_render import installed_cold_summary

    def attempt(i, total, script):
        return {
            "ordinal": i,
            "requested": 4,
            "sha": "same",
            "os": "windows",
            "ok": True,
            "stage": "complete",
            "observed_ms": total,
            "excluding_script_ms": total - script,
            "stages": {"script_exec_ms": script, "private": 13},
            "dom": {
                "first": 3000,
                "readyOnAttach": False,
                "renders": [[500, 2900]],
                "startup": {"responses": [["engine", 200]]},
            },
        }

    fast = attempt(1, 3300, 100)
    slow = attempt(3, 4100, 1200)
    slow["dom"]["readyOnAttach"] = True
    slow["stages"]["preloaded_handshake_ms"] = 17
    retry = attempt(2, 3900, 200)
    retry["dom"]["renders"].insert(0, [100, 200])
    retry["dom"]["startup"]["responses"].insert(0, ["engine", 500])
    failed = dict(fast, ordinal=0, ok=False, stage="close")
    rows = [slow, retry, fast, failed]
    s = installed_cold_summary(rows, 4)
    assert s["requested"] == 4 and s["complete"] == 3 and s["failed"] == [0]
    assert s["ready_on_attach"] == [3]
    assert s["unconfirmed_first_response"] == [2]
    assert s["ms"]["observed_ms"]["p95"] == 4100
    assert s["ms"]["first_selection_ms"] == {"n": 0}
    # New runs need a real selection after a clear first frame. Do not count
    # time spent in the driver as event-to-selection latency.
    selected = [
        dict(
            r,
            dom=dict(r["dom"], modalAtFirst=False),
            selection={"hit": True, "at": 3140, "responseMs": 24},
        )
        for r in rows
    ]
    active = installed_cold_summary(selected, 4, require_selection=True)
    assert active["ms"]["first_selection_ms"] == {
        "n": 3,
        "p50": 24,
        "p95": 24,
        "p99": 24,
        "max": 24,
    }
    assert active["ms"]["launch_to_selection_ms"]["p95"] == 4240
    # A saved-panel failure after valid clocks still counts in the denominator.
    # Preserve both views so a late failure cannot remove a slow measurement.
    disk_failure = dict(
        selected[-1],
        stage="saved_panel",
        observed_ms=5555,
        excluding_script_ms=5455,
        selection={"at": 3200, "responseMs": 150, "hit": True},
    )
    mixed = installed_cold_summary([*selected[:-1], disk_failure], 4, require_selection=True)
    assert mixed["failed"] == [0] and mixed["complete"] == 3
    assert mixed["ms"] == active["ms"]
    assert mixed["timed_ms"]["observed_ms"]["n"] == 4
    assert mixed["timed_ms"]["excluding_script_ms"]["p95"] == 5455
    assert mixed["timed_ms"]["first_selection_ms"]["p95"] == 150
    assert active["timed_ms"] == active["ms"]
    legacy = dict(disk_failure)
    del legacy["stages"], legacy["excluding_script_ms"]
    prior = installed_cold_summary([*selected[:-1], legacy], 4, require_selection=True)
    assert prior["timed_ms"] == active["ms"] and prior["failed"] == [0]
    with pytest.raises(ValueError, match="Invalid launch clocks"):
        installed_cold_summary([*selected[:-1], dict(disk_failure, observed_ms=9999)], 4)
    for invalid in (
        slow,
        dict(selected[0], dom=dict(slow["dom"], modalAtFirst=True)),
        dict(selected[0], selection={"hit": False, "at": 3140, "responseMs": 24}),
        dict(selected[0], selection={"hit": True, "at": 3020, "responseMs": 24}),
        dict(selected[0], selection={"hit": True, "at": 3140, "responseMs": True}),
        dict(selected[0], selection={"hit": True, "at": math.inf, "responseMs": 24}),
    ):
        with pytest.raises(ValueError):
            installed_cold_summary([invalid, *selected[1:]], 4, require_selection=True)
    assert s["ms"]["excluding_script_ms"]["p95"] == 3700  # 3900 - 200, not 4100 - 1200
    assert s["ms"]["excluding_script_ms"]["n"] == 3
    # Never pair a later successful response with an earlier failed request.
    assert s["ms"]["launch_to_request_ms"] == {
        "n": 2,
        "p50": 800,
        "p95": 1600,
        "p99": 1600,
        "max": 1600,
    }
    assert s["ms"]["request_to_ready_excluding_script_ms"]["p95"] == 2400
    assert s["ms"]["preloaded_handshake_ms"]["n"] == 1
    assert "private" not in json.dumps(s)
    for bad in (
        [slow, retry, fast, fast],
        rows[:-1],
        [*rows[:-1], dict(failed, sha="other")],
        [dict(slow, excluding_script_ms=1), *rows[1:]],
        [dict(slow, requested=60), *rows[1:]],
        [dict(slow, observed_ms=math.inf), *rows[1:]],
        [dict(slow, dom=dict(slow["dom"], renders=[[200, 3100]])), *rows[1:]],
    ):
        with pytest.raises(ValueError):
            installed_cold_summary(bad, 4)
    fast["dom"]["startup"]["responses"] = [["engine", None]]
    assert installed_cold_summary(rows, 4)["unconfirmed_first_response"] == [1, 2]
    # Older WebView2 traces have no responseStatus or no startup block.
    del fast["dom"]["startup"]
    del slow["dom"]["startup"]["responses"]
    archived = installed_cold_summary(rows, 4)
    assert archived["unconfirmed_first_response"] == [1, 2, 3]
    assert archived["ms"]["launch_to_request_ms"] == {"n": 0}
    assert archived["ms"]["observed_ms"]["n"] == 3
    all_failed = installed_cold_summary([dict(failed, ordinal=i) for i in range(4)], 4)
    assert all_failed["ms"]["observed_ms"] == {"n": 0}
    assert all_failed["complete"] == 0 and all_failed["failed"] == list(range(4))


def test_installed_edit_stages_reject_other_windows_and_cold_samples(tmp_path):
    from support.installed_render import installed_edit_stages

    cache = tmp_path / "cache"
    cache.mkdir()
    log = cache / "app.log"

    def line(stem, stages, suffix=""):
        return f"INFO app: 引擎渲染: {stem} 80ms{suffix} timings={json.dumps(stages)}\n".encode()

    keys = dict(
        server_ms=79,
        worker_get_ms=3,
        patch_apply_ms=16,
        manifest_layout_ms=12,
        manifest_measure_ms=5,
        manifest_final_geometry_ms=25,
        canvas_draw_ms=10,
    )
    baseline = line("line", {"script_exec_ms": 12})
    one = line("line", dict(keys, extra="excluded", invisible_ms=123))
    two = line("line", dict(keys, server_ms=82, queue_wait_ms=0))
    other = line("line2", {"private": True})
    log.write_bytes(baseline + other + one + two)

    def snapshot(before=baseline):
        return installed_edit_stages(tmp_path, "line", before, 2)

    assert snapshot() == {
        "status": "complete",
        "samples": [keys, dict(keys, server_ms=82, queue_wait_ms=0)],
    }

    def segmented(boundary):
        return installed_edit_stages(tmp_path, "line", baseline, 2, after_first=boundary)

    assert segmented(baseline + other + one) == snapshot()
    assert segmented(baseline + b"rotated") == {"status": "log_changed"}
    # The initial PDF repair can finish between title selection and Enter.
    # Never assume the last entry belongs to the edit. Only the later interval is clean.
    repaired = baseline + one + one
    log.write_bytes(repaired + two)
    assert segmented(repaired) == {
        "status": "partial",
        "first": {"status": "count_mismatch", "observed": 2},
        "subsequent": {
            "status": "complete",
            "samples": [dict(keys, server_ms=82, queue_wait_ms=0)],
        },
    }
    # The total is now exactly two, but both are before the boundary.
    log.write_bytes(repaired)
    assert segmented(repaired) == {
        "status": "unattributed",
        "first": {"status": "count_mismatch", "observed": 2},
        "subsequent": {"status": "count_mismatch", "observed": 0},
    }
    log.write_bytes(baseline + other + one + two)
    assert snapshot(b"different") == {"status": "log_changed"}
    assert snapshot(None) == {"status": "no_log"}
    for tail, status in [
        (other, "count_mismatch"),
        (two + one, "count_mismatch"),
        (line("line", keys, "（冷启动）"), "cold_render"),
        (line("line", dict(keys, script_exec_ms=1)), "cold_render"),
        (line("line", {}), "incomplete"),
        (line("line", dict(keys, canvas_draw_ms=True)), "invalid"),
        (line("line", dict(keys, manifest_layout_ms=float("nan"))), "invalid"),
        (line("line", dict(keys, server_ms=-1)), "invalid"),
        (line("line", []), "invalid"),
        (b"INFO app: " + "引擎渲染: line 80ms timings={".encode(), "invalid"),
    ]:
        log.write_bytes(baseline + one + tail)
        expected = {"status": status}
        if status == "count_mismatch":
            expected["observed"] = 1 if tail == other else 3
        assert snapshot() == expected
    log.unlink()
    assert snapshot() == {"status": "no_log"}


def test_installed_render_completions_never_replace_the_first_sample(tmp_path):
    from support.installed_render import installed_render_completions, installed_render_stages

    cache = tmp_path / "cache"
    cache.mkdir()
    log = cache / "app.log"

    def entry(stem, data):
        return f"INFO app: 引擎渲染: {stem} 30ms timings={json.dumps(data)}\n"

    first = {"script_exec_ms": 10, "script_build_ms": 21, "server_ms": 30}
    other = entry("line2", {"server_ms": 1100})
    log.write_text(other, encoding="utf-8")
    assert installed_render_completions(tmp_path, "line") == []
    second = {"server_ms": 22, "canvas_draw_ms": 5}
    log.write_text(
        entry("line", first) + other + entry("line", dict(second, path="private", script="text")),
        encoding="utf-8",
    )
    assert installed_render_completions(tmp_path, "line") == [first, second]
    assert installed_render_stages(tmp_path, "line", 42) == first
    for bad in ({}, [], {"server_ms": True}, {"server_ms": -1}, {"server_ms": math.inf}):
        log.write_text(entry("line", first) + entry("line", bad), encoding="utf-8")
        assert installed_render_stages(tmp_path, "line", 42) == first
        with pytest.raises(ValueError):
            installed_render_completions(tmp_path, "line")


def test_installed_cold_timing_is_from_the_first_render_of_this_figure(tmp_path):
    from support.installed_render import installed_render_stages

    cache = tmp_path / "cache"
    cache.mkdir()
    log = cache / "app.log"
    core = {"script_exec_ms": 12, "script_build_ms": 152, "server_ms": 730}
    timings = dict(
        core, build_prepare_ms=12, build_capture_ms=16, build_instrument_ms=105, build_record_ms=7
    )

    def line(stem, values):
        return f"INFO app: 引擎渲染: {stem} 800ms（冷启动） timings={json.dumps(values)}\n"

    # Archived installations still report just the two original build readings.
    log.write_text(line("line", core), encoding="utf-8")
    assert installed_render_stages(tmp_path, "line", 901) == core
    with pytest.raises(ValueError, match="Incomplete build timings"):
        installed_render_stages(tmp_path, "line", 901, require_phases=True)
    other = line("line2", dict(core, script_exec_ms=77))
    good = line(
        "line",
        dict(timings, unreported="excluded", handshake_ms=333.4, preloaded_handshake_ms=331.2),
    )
    log.write_text(other + good + line("line", {"server_ms": 29}), encoding="utf-8")
    assert installed_render_stages(tmp_path, "line", 901) == dict(
        timings, handshake_ms=333.4, preloaded_handshake_ms=331.2
    )
    for invalid in (
        {"server_ms": 25},
        dict(timings, script_exec_ms=True),
        dict(timings, script_exec_ms=-8),
        dict(timings, script_exec_ms=153),
        dict(timings, script_build_ms=800),
        dict(timings, server_ms=999),
        dict(timings, server_ms=math.nan),
        dict(timings, handshake_ms=math.inf),
        dict(core, build_prepare_ms=12),
        dict(timings, build_capture_ms=17),
        dict(timings, build_instrument_ms=math.nan),
        dict(timings, build_record_ms=-1),
        dict(timings, preloaded_handshake_ms=True),
        dict(timings, preloaded_handshake_ms=12.0),
        dict(timings, handshake_ms=20, preloaded_handshake_ms=21),
    ):
        log.write_text(other + line("line", invalid) + good, encoding="utf-8")
        with pytest.raises(ValueError):
            installed_render_stages(tmp_path, "line", 901)
    log.write_text(other, encoding="utf-8")
    with pytest.raises(ValueError):
        installed_render_stages(tmp_path, "line", 901)


def test_installed_cold_copy_must_match_the_project_redraw_and_have_no_user_edits(tmp_path):
    from support.installed_render import installed_panel_edits

    slot = tmp_path / "cold.json"
    frame = dict(gid="figure", prop="frame", value="savefig")
    glyph = dict(gid="figure", prop="text_box_centering", value="glyph")

    def save(mode, edits):
        panel = dict(id="p", type="panel", fileId="Fig1_kinetics.pdf", overrides=edits)
        doc = {"canvases": [{"objects": [panel]}]}
        if mode is not None:
            doc["textBoxCentering"] = mode
        slot.write_text(json.dumps(doc), encoding="utf-8")

    for mode in (None, "layout", "future", "glyph"):
        expected = [frame, glyph] if mode == "glyph" else [frame]
        save(mode, expected)
        assert installed_panel_edits(slot, "p") == expected
        for wrong in (
            [frame] if mode == "glyph" else [frame, glyph],
            [glyph],
            [glyph, frame],
            [frame, glyph, glyph],
            [frame, dict(glyph, value="layout")],
            [dict(frame, value="figsize")],
            [*expected, dict(gid="axes_0.title", prop="fontsize", value=14)],
        ):
            save(mode, wrong)
            with pytest.raises(ValueError, match="automatic redraw"):
                installed_panel_edits(slot, "p")
    save("glyph", [frame, glyph])
    assert installed_panel_edits(slot, "p", require_new_redraw=True) == [frame, glyph]
    for mode, edits in ((None, [frame]), ("layout", [frame]), ("glyph", []), (None, [])):
        save(mode, edits)
        with pytest.raises(ValueError, match="automatic redraw"):
            installed_panel_edits(slot, "p", require_new_redraw=True)
    # Artifacts can distinguish a missing marker from an extra edit without
    # recording the figure content, panel id, project name or user text.
    save("glyph", [frame, {"gid": "user text", "prop": "text", "value": "private"}])
    facts = {}
    with pytest.raises(ValueError, match="automatic redraw"):
        installed_panel_edits(slot, "p", require_new_redraw=True, facts=facts)
    assert facts == {"glyph_project": True, "frame": True, "glyph": False, "count": 2}


def test_installed_saved_title_belongs_to_one_panel_on_disk(tmp_path):
    from support.installed_render import installed_panel_edits

    slot = tmp_path / "slot.json"
    title = dict(gid="axes_0.title", prop="fontsize", value=14)
    frame = dict(gid="figure", prop="frame", value="savefig")
    panel = dict(id="p", type="panel", fileId="Fig1_kinetics.pdf", overrides=[frame, title])

    def save(*objects):
        doc = {"canvases": [{"objects": [dict(panel, id="other")]}, {"objects": list(objects)}]}
        slot.write_text(json.dumps(doc), encoding="utf-8")

    save(panel)
    assert installed_panel_edits(slot, "p", title_size=14) == [frame, title]
    save(dict(panel, overrides=[]))
    assert installed_panel_edits(slot, "p") == []
    for edits in (
        [],
        [frame],
        [dict(title, gid="axes_1.title")],
        [dict(title, value=13)],
        [dict(title, value="14")],
        [title, title],
        [title, dict(title, value=13)],
    ):
        save(dict(panel, overrides=edits))
        with pytest.raises(ValueError):
            installed_panel_edits(slot, "p", title_size=14)
    for objects in ([], [panel, panel], [dict(panel, fileId="some_other.pdf")]):
        save(*objects)
        with pytest.raises(ValueError):
            installed_panel_edits(slot, "p", title_size=14)


def test_installed_drag_keeps_stalls_separate_from_tasks_and_between_gesture_gaps():
    from support.installed_render import panel_drag_summary, timing_distribution

    def movement(start):
        return {
            "down": start,
            "firstMove": start + 80,
            "up": start + 300,
            "selectionMs": 8,
            "dragMs": 12,
            "feedbackMs": 12,
            "feedback": "motion",
            "moves": [[start + 80], [start + 201]],
            "frames": [[start + t - 1, start + t] for t in (0, 77, 90, 195, 210, 290)],
            "tasks": [[start - 100, 99], [start - 1, 64], [start + 301, 90]],
        }

    rows = [movement(200), movement(5200), dict(movement(7200), frames=[], tasks=None)]
    rows[1].update(feedback="guide", feedbackMs=6, dragMs=52)
    rows[1]["frames"][3][0] += 4
    report = panel_drag_summary(rows)
    assert report["first_feedback"] == {"guide": 1, "motion": 2}
    assert report["feedback_ms"]["p95"] == 12 and report["drag_ms"]["p95"] == 52
    assert report["animation_gaps_ms"]["p95"] == 109
    assert report["callback_gaps_ms"] == {"n": 6, "p50": 15, "p95": 105, "p99": 105, "max": 105}
    assert report["long_tasks_ms"]["n"] == 2 and report["long_tasks_ms"]["max"] == 64
    assert report["without_frame_interval"] == report["without_long_task_api"] == 1
    assert timing_distribution(range(1, 101))["p95"] == 95
    assert timing_distribution([]) == {"n": 0}
    with pytest.raises(ValueError):
        panel_drag_summary([dict(rows[0], up=208)])
    for invalid in (-1, True, float("nan")):
        with pytest.raises(ValueError):
            panel_drag_summary([dict(rows[0], dragMs=invalid)])
    for changes in (
        {"feedback": None},
        {"feedbackMs": None},
        {"feedbackMs": 8},
        {"feedback": "guide", "feedbackMs": 14},
    ):
        with pytest.raises(ValueError):
            panel_drag_summary([dict(rows[0], **changes)])
