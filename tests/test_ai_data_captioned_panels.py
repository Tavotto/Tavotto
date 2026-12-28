# ruff: noqa: F811 - project 是测试夹具
"""同一行的多幅图列名相同、样本数不同。标题里保留图号和本块的指标，不补缺测。"""

from __future__ import annotations

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_layout as layout
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401
from tests.test_ai_data_read_messy import runtime
from tests.test_ai_data_xlsx_layers import book, read

N = None


def panels():
    return [
        [],
        [N, N, "Fig. S4"],
        [N, "E", "REF", "ALT", N, "REF", "ALT", N, "F", "REF", "ALT", N, "REF", "ALT"],
        [N, N, 1, 1.2, N, 1, 2.2, N, N, 1, 3.2, N, 1, 4.2],
        [N, N, 1, 1.5, N, 1, 2.5, N, N, 1, 3.5, N, 1, 4.5],
        [N, N, N, 1.6, N, 1, 2.6, N, N, N, N, N, 1, 4.6],
        [N, N, N, 1.9, N, 1, 2.9],
        [N, N, N, "Marker4", N, N, "Marker9", N, N, N, "Marker4", N, N, "Marker9"],
        [],
        [],
        [],
        [N, "G", "A", "B", "C"],
        [N, N, 3, 7, 8],
        [N, N, 5, 6, 7],
        [N, N, 2, 3, 5],
    ]


AREAS = [
    ("B2:D8", "E", "Marker4", 4),
    ("F3:G8", "E", "Marker9", 4),
    ("I3:K8", "F", "Marker4", 2),
    ("M3:N8", "F", "Marker9", 3),
]


def test_parallel_shorter_blocks_share_only_the_explicit_caption_row(tmp_path):
    p = book(tmp_path, panels())
    found = {b["region"]: b for b in layout.data_blocks(p, "Raw")}
    assert "M3:N6" in found and "B12:E15" in found
    assert list(found)[:4] == [a[0] for a in AREAS]
    for addr, panel, label, n in AREAS:
        q = found[addr]
        assert q["rows"] == n and q["columns"] == ["REF", "ALT"]
        assert q["title"].split(" · ")[-2:] == [panel, label]
    assert found["B2:D8"]["title"].startswith("Fig. S4 · ")
    assert not found["M3:N6"]["title"]
    assert not any(n in found for n in ["I3:K5", "K8:N8"])
    assert len({b["title"] for name, b in found.items() if name.endswith("8")}) == 4


@pytest.mark.parametrize("addr,_panel,caption,n", AREAS)
def test_export_reads_the_exact_selection_with_correct_sample_count(
    tmp_path, monkeypatch, addr, _panel, caption, n
):
    path = book(tmp_path, panels())
    s = read(path, region=addr)
    assert s.sections == "captioned" and s.header_line == 3 and s.section_details == (caption,)
    assert s.row_numbers == list(range(4, n + 4))
    assert s.rows == read(path, region=addr, header_row=3).rows
    assert len([v for v in s.rows if v[0]]) == (2 if addr == "B2:D8" else n)
    mod = runtime(tmp_path, monkeypatch)
    assert mod.read_sections_xlsx(path, "Raw", "captioned", (caption,), addr) == (s.columns, s.rows)
    data = panels()
    data[7][3 if addr == "B2:D8" else 6 if addr == "F3:G8" else 10 if addr == "I3:K8" else 13] = (
        "Marker8"
    )
    book(tmp_path, data)
    with pytest.raises(ValueError, match="data_header_invalid"):
        mod.read_sections_xlsx(path, "Raw", "captioned", (caption,), addr)


def test_two_observations_per_group_require_confirmation_before_saving(project):
    _, client, figs, _ = project
    folder = figs / "data"
    folder.mkdir(exist_ok=True)
    path = book(folder, panels())
    original = path.read_bytes()
    options = dict(table=path.name, sheet="Raw", region="I3:K8", render="lazy", understand=False)
    question = propose(client, **options).get_json()
    assert question["reasons"] == ["too_few_points"] and question["params"]["n"] == 2
    d = propose(client, **options, answers={"few_points": "draw"}).get_json()
    top = d["items"][0]
    assert top["title_code"] == "points_mean"
    vals = top["values"]
    assert vals["stack"] == ["REF", "ALT"] and not vals.get("paired") and not vals["x"]
    assert not top["unplotted"]["count"]
    result = commit(client, d["session"], top["id"]).get_json()
    assert result["task"]["outcome"] == "completed" and result["data_check"] == "verified"
    assert path.read_bytes() == original


@pytest.mark.parametrize(
    "caption",
    ["Note1", "Fig2", "Table3", "Page10", "A8", "Test4", "total", "Group2", "Marker4 and Marker8"],
)
def test_gaps_do_not_make_a_footnote_a_measurement(caption):
    table = [["REF", "ALT"], ["1", "1.9"], ["1", "4.6"], ["", caption]]
    assert not adf.panel_reading(table, [2, 3, 4, 6], [], selected=True)


def test_gap_is_only_at_end_and_only_in_a_bounded_selected_range():
    rows = [["REF", "ALT"], ["1", "1.8"], ["1", "1.3"], ["", "Marker2"]]
    assert not adf.panel_reading(rows, [2, 3, 4, 7], [])
    assert not adf.panel_reading(rows, [2, 3, 4, 8], [], selected=True)
    assert not adf.panel_reading(rows, [2, 4, 5, 7], [], selected=True)
    assert not adf.panel_reading(rows, [2, 3, 5, 7], [], selected=True)
    assert adf.panel_reading(rows, [2, 3, 4, 7], [], selected=True)[0] == "captioned"
    rows[2][0] = ""
    assert not adf.panel_reading(rows, [2, 3, 4, 7], [], selected=True)


def test_no_duplicate_group_id_from_unequal_panels(tmp_path):
    data = panels()
    data[7][-1] = "Marker8"
    p = book(tmp_path, data)
    choices = {b["region"]: b for b in layout.data_blocks(p, "Raw")}
    assert "M3:N6" in choices
    assert "M3:N8" not in choices
    for addr in ("F3:G8", "M3:N8"):
        if addr in choices:
            assert (choices[addr]["title"] or "") not in ("E · Marker9", "F · Marker8")


def test_no_extension_of_a_lone_pair_or_of_a_pair_with_an_intervening_label(tmp_path):
    data = panels()
    data[5][10] = "New table"
    data[7][13] = N
    p = book(tmp_path, data)
    choices = {b["region"] for b in layout.data_blocks(p, "Raw")}
    # 非空的隔行让 I3:N6 成了一个块。原块仍在，不能把下方文字借给它。
    assert "I3:N6" in choices and "M3:N8" not in choices and "I3:K8" not in choices
