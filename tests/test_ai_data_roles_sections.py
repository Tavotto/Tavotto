"""分段表和独立坐标一经核对，逐列建议不得把它拆回普通表。"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_recipe as recipe
from tests.test_ai_data_channel_axes import traces
from tests.test_ai_data_elapsed import records
from tests.test_ai_data_independent_axes import fixed, recording
from tests.test_ai_data_measured_sections import MERGES, measurements, panels, treatments
from tests.test_ai_data_notebook_runs import notebook
from tests.test_ai_data_roles_evidence import _repropose
from tests.test_ai_data_subject_panels import panels as subjects
from tests.test_ai_data_survey import pad, survey
from tests.test_ai_data_xlsx_layers import book, read


@pytest.mark.parametrize(
    "make",
    [
        panels,
        measurements,
        treatments,
        records,
        notebook,
        traces,
        recording,
        fixed,
        subjects,
        survey,
    ],
)
def test_a_suggested_single_column_keeps_the_recorded_structure(tmp_path, make):
    rows = pad(make()) if make is survey else make()
    path = book(tmp_path, rows, MERGES if make is panels else ())
    values = read(path)
    entry = adf.profile_folder(tmp_path).tables[0]
    column = next(c for c in reversed(values.columns) if values.per_column[c].kind == "numeric")
    _repropose(tmp_path, entry, values, {"y": [column]})
    assert not recipe.named_figure(entry, values, None, {"y": column})


def test_recognized_sections_do_not_protect_a_fallback(tmp_path, monkeypatch):
    path = book(tmp_path, panels(), MERGES)
    entry = adf.profile_folder(tmp_path).tables[0]
    values = read(path)
    assert values.sections == "panels"
    # 例如配方未通过校验。仅凭表形不应排除模型对普通候选的建议。
    monkeypatch.setattr(recipe, "_section_comparisons", lambda *args: None)
    assert not recipe.named_figure(entry, values, None, {})
