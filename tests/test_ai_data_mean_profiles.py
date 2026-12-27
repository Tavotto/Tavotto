# ruff: noqa: F811 - project 是测试夹具
"""同一层里的均值和外部标准误不应被当作两条测量曲线。"""

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_recipe as recipe
from tests.test_ai_data_first_choice import _proposed_items
from tests.test_ai_data_propose import commit, project, propose  # noqa: F401
from tests.test_ai_data_xlsx_layers import book, read

X = "Time (h)"
Y = "Average velocity (µm/sec)"
E = "Standard error to the mean (µm/sec)"
TITLES = ["Starting state (height < threshold)", "Starting state (height > threshold)"]
BOTH = "A1:I7"


def blocks():
    headings = [TITLES[0], None, None, *([None] * 3), TITLES[1], None, None]
    data = [[X, Y, E, None, None, None, X, Y, E]]
    for i in range(5):
        data.append([i, 20 - i, i / 10, None, None, None, 2 * i + 1, i - 4, (6 - i) / 5])
    return [headings, *data]


@pytest.mark.parametrize("link", ["to the", "of the", "of"])
def test_sem_with_compound_unit_is_source_not_extra_curve(tmp_path, link):
    rows = blocks()
    err = rows[1][2] = E.replace("to the", link)
    path = book(tmp_path, rows)
    s = read(path, region="A1:C7")
    assert recipe.error_owners(s) == {err: Y}
    d = _proposed_items(tmp_path, table=path.name, sheet="Raw", region="A1:C7")
    (top,) = d
    assert top["title_code"] == "line_err"
    assert top["values"]["x"] == X and top["values"]["y"] == [Y]
    assert (top["error_source"], top["error_column"], top["error"]) == ("column", err, "sem")
    assert top["error_stated"] and top["facts"]["drawn"] == 5
    assert all(i["summary"] == "none" for i in top["values"]["layers"])


def test_side_by_side_uses_whole_heading_and_independent_clocks(tmp_path):
    path = book(tmp_path, blocks())
    s = read(path, region=BOTH)
    out = _proposed_items(tmp_path, table=path.name, sheet="Raw", region=BOTH)
    assert len(out) == 2
    for i, top in enumerate(out):
        x, y, err = s.columns[i * 3 : i * 3 + 3]
        assert x == TITLES[i] + adf.LAYER_SEP + X
        assert top["title_code"] == "line_err" and top["quantity"] == TITLES[i]
        assert top["values"]["x"] == x and top["values"]["y"] == [y]
        assert top["error_column"] == err and top["error"] == "sem"
        assert top["unplotted"]["count"] == 0


@pytest.mark.parametrize(
    "i,j,bad",
    [
        (1, 2, "Standard error of the mean (mm/sec)"),
        (1, 1, "Median velocity (µm/sec)"),
        (1, 1, "Average velocity (µm/min)"),
        (1, 1, "Velocity (µm/sec)"),
    ],
)
def test_sem_does_not_guess_unmatched_partner(tmp_path, i, j, bad):
    rows = blocks()
    rows[i][j] = bad
    s = read(book(tmp_path, rows), region=BOTH)
    e1, e2 = s.columns[2::3]
    assert recipe.error_owners(s) == {e1: None, e2: s.columns[4]}
    assert not recipe._mean_profiles(s)


@pytest.mark.parametrize(
    "i,j,bad", [(3, 2, -0.5), (4, 6, 3), (5, 8, None), (5, 0, 1), (1, 0, "ID")]
)
def test_pair_all_blocks_or_leave_to_normal_validation(tmp_path, i, j, bad):
    rows = blocks()
    rows[i][j] = bad
    s = read(book(tmp_path, rows), region=BOTH)
    assert not recipe._mean_profiles(s)


def test_more_than_one_mean_does_not_establish_an_owner(tmp_path):
    rows = blocks()
    rows[1][0] = "Mean spread (µm/sec)"
    s = read(book(tmp_path, rows), region="A1:C7")
    assert recipe.error_owners(s) == {E: None}
    assert not recipe._mean_profiles(s)


@pytest.mark.parametrize(
    "name",
    [
        "Standard error rate (µm/sec)",
        "Standard error of the median (µm/sec)",
        "Average speed (µm/sec)",
    ],
)
def test_only_exact_sem_phrase_for_declared_measurement(name):
    assert adf.error_match(name, [Y]) == (None, [])


def test_user_can_choose_single_time_axis(tmp_path):
    path = book(tmp_path, blocks())
    s = read(path, region=BOTH)
    x, y = s.columns[3:5]
    out = _proposed_items(
        tmp_path, table=path.name, sheet="Raw", region=BOTH, answers=dict(x=x, y=y, group="none")
    )
    assert out[0]["values"]["x"] == x and out[0]["values"]["y"] == [y]


@pytest.mark.parametrize("idx", [0, 1])
def test_both_views_verified_with_original_columns(project, idx):
    _m, client, figs, _s = project
    folder = figs / "data"
    folder.mkdir(exist_ok=True)
    path = book(folder, blocks())
    before = path.read_bytes()
    out = propose(
        client, table=path.name, sheet="Raw", region=BOTH, render="lazy", understand=False
    ).get_json()
    item = out["items"][idx]
    assert item["title_code"] == "line_err"
    result = commit(client, out["session"], item["id"]).get_json()
    assert result["data_check"] == "verified", result
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    "source", ["Standard error of the mean (μm / sec)", "Std. Error of Mean (µm/sec)"]
)
def test_same_compound_unit_keeps_prefix_and_allows_explicit_spacing(source):
    assert adf.error_match(source, [Y]) == ("sem", [Y])
    assert adf.error_match(source, [Y.replace("µm", "mm")]) == ("sem", [])


def test_ambiguous_partner_and_incompatible_layer_cannot_steal_an_error(tmp_path):
    rows = blocks()
    rows[1][1] = "Signal (µm/sec)"
    rows[1][7] = "Average signal (µm/sec)"
    p = book(tmp_path, rows)
    s = read(p, region=BOTH)
    assert recipe.paired_error(s, s.columns[1]) is None
    assert recipe.paired_error(s, s.columns[4]) == s.columns[5]
    items = _proposed_items(tmp_path, table=p.name, sheet="Raw", region=BOTH)
    for it in items:
        v = it["values"]
        assert not set(s.columns[2::3]).intersection([v["x"], *v["y"]])
        assert it.get("error_column") != s.columns[2]


@pytest.mark.parametrize(
    "x,values,error",
    [
        ("Time (h)", [0, 1, 2, 3, 4], "Standard error of the mean (%)"),
        ("Group", ["ctrl", "a", "b", "c", "d"], "Std. Error of Mean (%)"),
    ],
)
def test_sem_keeps_its_bars_when_no_column_is_called_a_mean(tmp_path, x, values, error):
    rows = [[x, "Viability (%)", error]]
    rows += [[v, 90 - 5 * i, 2 + i / 10] for i, v in enumerate(values)]
    book(tmp_path, rows)
    top = _proposed_items(tmp_path)[0]
    assert top["error_column"] == error and top["values"]["y"] == ["Viability (%)"], top
