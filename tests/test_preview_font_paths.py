"""Preview font matching must not multiply by the number of ticks and layout passes."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from tavotto.engine import pool


@pytest.fixture(scope="module")
def counts():
    try:
        python = pool.find_worker_python()
    except pool.WorkerError:
        pytest.skip("No Matplotlib worker interpreter")
    probe = Path(__file__).parent / "support" / "preview_font_paths_probe.py"
    result = subprocess.run(
        [python, str(probe)], capture_output=True, text=True, encoding="utf-8", timeout=60
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_repeated_render_uses_an_independent_copy_of_the_resolved_chain(counts):
    assert counts["control"] >= 2
    assert counts["first"] == counts["control"]
    assert counts["repeat"] == 0
    assert counts["same"]
    assert counts["faces"] == counts["control_faces"]


def test_every_property_and_font_registration_invalidates_the_lookup(counts):
    for field in ("family", "size", "weight", "style", "stretch", "variant", "math_fontfamily"):
        assert counts[field] >= 2, field
        assert counts[field + "_same"], field
    assert counts["alias"] >= 2
    assert counts["resolved_alias"]
    assert counts["after_alias"] == 0
    assert counts["registered"] >= 2


def test_first_render_reuses_scores_without_changing_font_matching(counts):
    scores = counts["initial_scores"]
    assert scores["plain"] == scores["other"] == scores["after"] == scores["retained"] == [9, 9]
    assert scores["first"] == scores["again"] == [1, 1]
    assert scores["same"] and scores["updated"] and scores["custom"]
    assert scores["restored"] and scores["no_instance_fields"]
    assert scores["kept"] and scores["calls"] == 2


def test_title_metrics_reuse_only_the_same_scalable_font_chain(counts):
    facts = counts["title"]
    assert facts["reused"] and facts["fresh"] and facts["rescans"] == 0
    assert facts["custom"] and facts["afm"] and facts["fixed"]


def test_size_change_reuses_only_scalable_face_searches_across_draws(counts):
    facts = counts["resolution"]
    assert facts["same"] and facts["size"] == 23.5
    assert facts["fixed"] and facts["scores"] == [23.5]
    assert facts["rescans"] == 0


def test_explicit_requests_missing_fonts_and_other_threads_use_original_lookup(counts):
    for field in ("locked", "explicit", "missing", "other_thread"):
        assert counts[field] >= 2, field


def test_cleanup_after_failure_and_next_render(counts):
    assert counts["restored"] and counts["retained"]
    assert counts["outside"] >= 2 and counts["next_frame"] >= 2
    assert counts["next_hit"] == 0


def test_callback_does_not_lose_its_change_or_leak_the_lookup_lock(counts):
    assert counts["callback_kept"] and counts["hit_after_callback"] == 0


@pytest.mark.parametrize("source_format", ["svg", "pdf"])
def test_hidden_legend_still_repositions_without_painting_scratch_pixels(counts, source_format):
    facts = counts["legend"][source_format]
    assert facts["control"] > 0 and facts["moved"]
    assert facts["painted"] == 0 and facts["same"]


def test_covered_latin_text_does_not_open_unused_fallback_faces(counts):
    facts = counts["primary_only"]
    assert facts["candidates"] >= 3
    assert facts["names"] == {"face": "DejaVu Sans"}
    assert facts["source"] == "DejaVu Sans" and not facts["cjk"]
    assert facts["scan"] == [[], [], []]
    assert facts["primary"] > 0
    assert facts["other"] == 0


def test_each_missing_character_starts_at_the_first_readable_fallback(counts):
    facts = counts["fallback"]
    assert facts["name"] == {"face": "Latin"}
    assert facts["scan"] == [["丙"], [], ["B", "A"]]
    assert facts["sources"] == {"face_src": ["Latin", 0], "cjk_src": ["B", 2]}
