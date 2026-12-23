"""Temporary geometry must not become the next table's font size."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from PIL import Image

from support.previewkit import preview_file
from tavotto.engine import pool

STEM = "measurements"
TABLE = "axes_0.tables_0"
NARROW = [{"gid": "figure", "prop": "size_mm", "value": [57.15, 91.44]}]
SCRIPT = """\
import matplotlib.pyplot as plt

def main():
    fig, ax = plt.subplots(figsize=(6, 3.6))
    ax.plot([0, 1], [1, 0])
    ax.table(cellText=[['oxygen 13.42', '22.86'], ['sodium 24.43', '53.76']],
             bbox=[0.05, 0.6, 0.77, 0.25])
    fig.savefig('measurements.pdf')
"""


@pytest.fixture(scope="module")
def worker_python():
    try:
        return pool.find_worker_python()
    except pool.WorkerError:
        pytest.skip("matplotlib worker unavailable")


def _pixels(path):
    with Image.open(path) as image:
        return image.size, image.convert("RGBA").tobytes()


def _table(worker):
    svg = ET.parse(worker.svg_path(STEM))
    group = svg.find(f".//*[@id='{TABLE}']")
    assert group is not None
    # Keep the actual glyph references and their placement, including scale.
    glyphs = group.findall(".//{*}use")
    assert len(glyphs) >= 30
    return ET.tostring(group)


@pytest.mark.parametrize("action", ["resize", "export", "thumbnail"])
def test_auto_sized_table_restores_actual_type_after_resize(tmp_path, worker_python, action):
    script = tmp_path / "figure.py"
    script.write_text(SCRIPT, encoding="utf-8")
    worker = pool.one_shot(script.name, str(tmp_path), "main")
    try:
        worker.ensure_built()
        original = _pixels(worker.render_png(STEM, 720))
        svg = _table(worker)
        elements = json.loads(preview_file(worker.out_dir, STEM, ".json").read_bytes())["elements"]
        if action == "resize":
            reply = worker.override(STEM, NARROW)
            assert not reply["warnings"] and not reply.get("unrestored")
            assert _table(worker) != svg
            assert _pixels(worker.render_png(STEM, 720))[0][1] > original[0][1]
        elif action == "export":
            target = tmp_path / "other.png"
            worker.export(STEM, NARROW, str(target), fmt="png", dpi=144)
            assert _pixels(target)[0][0] == 324
        else:
            assert _pixels(worker.preview_png(STEM, NARROW, 720, "other"))[0][1] > original[0][1]
        if action != "resize":
            # A subsequent override could hide a non-neutral temporary operation.
            assert _pixels(worker.render_png(STEM, 720)) == original
        restored = worker.override(STEM, [])
        assert not restored["warnings"] and not restored.get("unrestored")
        assert _table(worker) == svg
        assert restored["manifest"]["elements"] == elements
        assert _pixels(worker.render_png(STEM, 720)) == original
        assert script.read_text(encoding="utf-8") == SCRIPT
    finally:
        pool.discard(worker)


def test_thumbnail_preserves_the_already_fitted_live_table_even_on_error(tmp_path, worker_python):
    script = tmp_path / "figure.py"
    script.write_text(
        SCRIPT
        + """
    def refuse_tiny_frame(event):
        if fig.get_figwidth() < 2:
            raise RuntimeError("interrupted after fitting")
    fig.canvas.mpl_connect("draw_event", refuse_tiny_frame)
""",
        encoding="utf-8",
    )
    worker = pool.one_shot(script.name, str(tmp_path), "main")
    try:
        worker.ensure_built()
        reply = worker.override(STEM, NARROW)
        assert not reply["warnings"] and not reply.get("unrestored")
        shown = _pixels(worker.render_png(STEM, 720))
        svg = _table(worker)
        tiny = [{"gid": "figure", "prop": "size_mm", "value": [38.1, 91.44]}]
        with pytest.raises(pool.WorkerError, match="interrupted after fitting"):
            worker.preview_png(STEM, tiny, 720, "refused")
        assert _table(worker) == svg
        assert _pixels(worker.render_png(STEM, 720)) == shown
        assert _pixels(worker.preview_png(STEM, [], 720, "larger"))[0][1] < shown[0][1]
        assert _table(worker) == svg
        assert _pixels(worker.render_png(STEM, 720)) == shown
        # Same dimensions, same figure, same state. Compare decoded pixels.
        assert _pixels(worker.preview_png(STEM, NARROW, 720, "same")) == shown
        target = tmp_path / "narrow.png"
        worker.export(STEM, NARROW, str(target), fmt="png", dpi=320)
        assert _pixels(target) == shown
    finally:
        pool.discard(worker)


def test_untouched_table_does_not_move_while_editing_a_leader_line(tmp_path, worker_python):
    case = "art_layout_annotations"
    source = Path(__file__).parent / "compat/cases/core_artists/ca_layout_annotations.py"
    (tmp_path / source.name).write_bytes(source.read_bytes())
    worker = pool.one_shot(source.name, str(tmp_path), "main")
    try:
        worker.ensure_built()
        first = json.loads(preview_file(worker.out_dir, case, ".json").read_bytes())
        initial = next(row for row in first["elements"] if row["gid"] == TABLE)
        patches = [
            {"gid": "axes_0.lines_0", "prop": "color", "value": "#123456"},
            {"gid": "axes_0.lines_0", "prop": "linewidth", "value": 2.5},
        ]
        for edits in (patches[:1], patches, []):
            reply = worker.override(case, edits)
            assert not reply["warnings"] and not reply.get("unrestored")
            assert (
                next(row for row in reply["manifest"]["elements"] if row["gid"] == TABLE) == initial
            )
    finally:
        pool.discard(worker)
