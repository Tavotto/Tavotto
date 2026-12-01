"""别的文件的表头行号不该拖垮这一份文件的出备选（ADR 0178「文本表格 · 按文件指定表头行」）。

判据的主语是 `/api/ai/data-figure/propose` 的响应：请求带着**另一份**文件的表头行号、而那份按它读不成表时，
选中的这份（本身读得好）照常出备选；选中的正是那一份时，仍然直说它的原因（`data_ragged`），不悄悄变成「没有可画的」。
"""

# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
from __future__ import annotations

from tests.test_ai_data_propose import (
    project,  # noqa: F401
    propose,
    put,
    simple_rows,
)

RAGGED_AT_3 = b"run 7\nnote a b c\nt v\n1 2 3\n2 3 4\n3 4 5\n"


def _setup(figs):
    put(figs, "data/good.csv", simple_rows())
    (figs / "data" / "other.dat").write_bytes(RAGGED_AT_3)


def test_another_files_header_row_does_not_fail_this_table(project):
    m, client, figs, state = project
    _setup(figs)
    plain = propose(client, table="good.csv", render="lazy")
    assert plain.status_code == 200
    r = propose(client, table="good.csv", render="lazy", header_rows={"other.dat": 3})
    assert r.status_code == 200, r.get_json()
    assert r.get_json()["kind"] == plain.get_json()["kind"]


def test_the_selected_files_own_header_row_still_reports_its_reason(project):
    m, client, figs, state = project
    _setup(figs)
    r = propose(client, table="other.dat", render="lazy", header_rows={"other.dat": 3})
    assert r.status_code == 400 and r.get_json()["code"] == "data_ragged"


def test_without_a_selected_table_a_bad_header_row_is_still_reported(project):
    m, client, figs, state = project
    _setup(figs)
    r = propose(client, render="lazy", header_rows={"other.dat": 3})
    assert r.status_code == 400 and r.get_json()["code"] == "data_ragged"
