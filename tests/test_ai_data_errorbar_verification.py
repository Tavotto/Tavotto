"""误差棒必须能在最终的坐标区里逐对核对。点和线未变不足以证明误差仍然正确。"""

from __future__ import annotations

import copy
import hashlib
from dataclasses import replace

import pytest

from tavotto.engine import (
    ai_data_figure as source,
    ai_data_recipe as recipes,
    ai_data_template as template,
    figureverify,
)
from tests.test_ai_data_bin_bounds import bins, choices
from tests.test_ai_data_err_column import DOSE, read, write_csv
from tests.test_ai_data_qualified_measurements import infer, records
from tests.test_ai_data_template import mk, needs_worker, run_in_worker


def identities(name):
    # 独立从输入标签算出应有的标识。真 worker 另有整条链路的对拍。
    return "l1:" + hashlib.sha256(name.encode("utf-8")).hexdigest()[:16]


def container(label, pairs, *, axes=0, number=0, role="errorbar"):
    return {
        "role": role,
        "gid": f"axes_{axes}.errorbar_{number}",
        "identity": identities(label),
        "editable": [],
        "data_fingerprint": {
            "status": "ok",
            "parts": {
                "bars": source.digest([v for point in pairs for v in point], (len(pairs), 2))
            },
        },
    }


def bars(values, recipe):
    return [
        r
        for r in template.expected_fingerprints(values, recipe)
        if r.get("errorbar_axes") is not None
    ]


def observed(expected, *elements):
    return figureverify.data_matches_expected({"elements": list(elements)}, expected)


def verdicts(results):
    return [(v.verdict, v.reason_code) for v in results]


def dose_recipe():
    return mk(
        "t.csv",
        "trend",
        ["points", ("line", "none", "overlay")],
        ["mean_response"],
        x="dose_uM",
        err="sd",
        err_kind="sd",
    )


@needs_worker
def test_saved_script_rereads_only_the_error_column_that_changed(tmp_path):
    """真实 worker，故意让所有中心点相同，仅对调首尾的宽度。旧判据在这两张图上都通过。"""
    profile, before, entry = read(tmp_path, DOSE)
    recipe = dose_recipe()
    assert not recipes.validate_recipe(
        profile, recipe, confirmed=recipes.Confirmed(), values=before
    )
    src = template.render_recipe_script(entry, recipe, data_rel="t.csv", stem="scan")
    exp = template.expected_fingerprints(before, recipe)
    project = tmp_path / "d"
    moved = copy.deepcopy(DOSE)
    moved[1][2], moved[-1][2] = moved[-1][2], moved[1][2]
    write_csv(project, moved)
    man = run_in_worker(project, src, "scan")
    now = source.inspect_data_source(project / "t.csv", None, v2=True)
    new = template.expected_fingerprints(now, recipe)
    # 两次的普通点、线和误差棒标签相同，只有端点变了。
    assert new[:-1] == exp[:-1] and new[-1]["label"] == exp[-1]["label"] == "errorbar"
    assert new[-1]["digest"] != exp[-1]["digest"]
    assert verdicts(figureverify.data_matches_expected(man, exp)) == [
        ("verified", None),
        ("verified", None),
        ("failed", "data_mismatch"),
    ]
    assert verdicts(figureverify.data_matches_expected(man, new)) == [("verified", None)] * 3


def separated(tmp_path):
    # A、B 都有一个完全同值的点。误差归属只能靠样品名和分面核对，不能靠点的数值或图元顺序。
    first, second = "cold | lot 1", "hot \\ lot 2"
    rows = [["time", "signal", "sd", "bath", "probe"]]
    given = []
    for i, p in enumerate(["A", "B"]):
        for j, g in enumerate([first, second]):
            e = 0.5 + i + 2 * j
            rows.extend([[3, 11, 0, g, p], [2, 7, "", g, p], [1, 4, e, g, p]])
            label = "errorbar | " + g.replace("\\", "\\\\").replace("|", "\\|") + " | " + p
            given.append(
                container(label, [(1, 4 - e), (1, 4 + e), (3, 11), (3, 11)], axes=i, number=8 - j)
            )
    _, values, _ = read(tmp_path, rows)
    r = mk(
        "t.csv",
        "trend",
        ["points"],
        ["signal"],
        x="time",
        err="sd",
        err_kind="sd",
        group="bath",
        facet="probe",
    )
    return bars(values, r), given


def test_missing_error_real_zero_and_unordered_containers(tmp_path):
    expected, given = separated(tmp_path)
    assert len(expected) == 4
    assert [e["errorbar_axes"] for e in expected] == [0, 0, 1, 1]
    # 空误差不画，真实零保留一条两个端点相同的线。容器序号与图例顺序无关。
    got = observed(expected, *reversed(given))
    assert verdicts(got) == [("verified", None)] * 4
    assert all("lot" not in r.id and "hot" not in r.id for r in got)


@pytest.mark.parametrize(
    "mutation",
    [
        "wrong_error",
        "swapped",
        "absent",
        "missing_identity",
        "wrong_axis",
        "wrong_role",
        "duplicate",
        "unplanned",
        "wrong_shape",
        "missing_fingerprint",
        "budget",
        "absent_bars",
    ],
)
def test_a_correct_center_cannot_hide_an_incorrect_or_unmeasured_error(tmp_path, mutation):
    expected, given = separated(tmp_path)
    assert len(expected) == len(given) == 4
    assert all(v.verdict == "verified" for v in observed(expected, *given))
    first, second = given[:2]
    fp = first["data_fingerprint"]
    if mutation == "wrong_error":
        # 少画了零宽度误差棒。
        fp["parts"]["bars"] = source.digest([1, 3.5, 1, 4.5], (2, 2))
    elif mutation == "swapped":
        first["identity"], second["identity"] = second["identity"], first["identity"]
    elif mutation == "absent":
        given.pop(0)
    elif mutation == "missing_identity":
        del first["identity"]
        first["editable"].append({"prop": "label", "value": expected[0]["label"]})
    elif mutation == "wrong_axis":
        first["gid"] = "axes_1.errorbar_25"
    elif mutation == "wrong_role":
        first["role"] = "bar_series"
    elif mutation == "duplicate":
        given.append({**first, "gid": "axes_0.errorbar_19"})
    elif mutation == "unplanned":
        given.append(container("errorbar | unknown", [(2, 6), (2, 8)], number=22))
    elif mutation == "wrong_shape":
        fp["parts"]["bars"]["shape"] = [2, 4]
    elif mutation == "missing_fingerprint":
        del first["data_fingerprint"]
    elif mutation == "budget":
        fp["status"] = "over_budget"
    elif mutation == "absent_bars":
        del fp["parts"]["bars"]
    else:
        raise AssertionError(mutation)
    checks = observed(expected, *given)
    if mutation in {"missing_fingerprint", "budget", "absent_bars"}:
        assert verdicts(checks).count(("unknown", "not_measured")) == 1
        assert sum(c.verdict == "verified" for c in checks) == 3
    else:
        reason = (
            "data_mismatch"
            if mutation in {"wrong_error", "swapped", "wrong_shape", "unplanned"}
            else "series_missing"
        )
        assert ("failed", reason) in verdicts(checks)


def test_reordered_horizontal_error_positions_and_missing_rows(tmp_path):
    rows = [["name", "value", "sd"], ["low", 2, 0.5], ["high", 10, 3], ["middle", 5, ""]]
    _, v, _ = read(tmp_path, rows)
    r = mk(
        "t.csv",
        "comparison",
        ["points"],
        ["value"],
        x="name",
        err="sd",
        err_kind="sd",
        order="value_desc",
        orient="h",
    )
    exp = bars(v, r)
    assert len(exp) == 1
    # 横向排序图，最大值在第零行。中间一行的误差缺失，下一条仍在第 2 行。
    e = container("errorbar", [(7, 0), (13, 0), (1.5, 2), (2.5, 2)])
    assert verdicts(observed(exp, e)) == [("verified", None)]
    flipped = container("errorbar", [(0, 7), (0, 13), (2, 1.5), (2, 2.5)])
    assert verdicts(observed(exp, flipped)) == [("failed", "data_mismatch")]


@pytest.mark.parametrize("family", ["comparison", "trend"])
def test_computed_spreads_count_each_subject_once_and_omit_singletons(tmp_path, family):
    rows = [
        ["day", "signal", "participant"],
        [1, 1, "A"],
        [1, 3, "A"],
        [1, 3, "B"],
        [1, 4, "C"],
        [2, 5, "A"],
    ]
    _, v, _ = read(tmp_path, rows)
    r = mk(
        "t.csv",
        family,
        ["points", ("errorbar", "mean_sd", "overlay")],
        ["signal"],
        x="day",
        unit="participant",
    )
    exp = bars(v, r)
    assert len(exp) == 1
    # 1 日每位参与者先汇总成 2,3,4，均值 3、样本标准差 1。2 日仅一人。
    x = 0.0 if family == "comparison" else 1.0
    assert verdicts(observed(exp, container("errorbar", [(x, 2), (x, 4)]))) == [("verified", None)]


def test_asymmetric_limits_remain_attached_to_their_own_panel(tmp_path):
    rows = [
        ["time", "location", "rate", "rate 95% CI", "rate 95% CI lower", "rate 95% CI upper"],
        [1, "arm A", 4, 0.1, 0, 5],
        [1, "arm B", 4, 0.1, 1, 9],
    ]
    _, v, _ = read(tmp_path, rows)
    v = replace(v, sections="followup")
    r = mk(
        "t.csv",
        "trend",
        ["points"],
        ["rate"],
        x="time",
        facet="location",
        err="rate 95% CI",
        err_kind="ci95",
    )
    exp = bars(v, r)
    assert len(exp) == 2
    left = container("errorbar | arm A", [(1, 0), (1, 5)])
    right = container("errorbar | arm B", [(1, 1), (1, 9)], axes=1)
    assert verdicts(observed(exp, left, right)) == [("verified", None)] * 2


def test_distinct_errors_for_each_y_in_their_display_order(tmp_path):
    rows = [["time", "signal", "signal_sd", "rate", "rate_sd"], [1, 5, 1, 12, 2], [2, 7, 0, 14, 3]]
    _, v, _ = read(tmp_path, rows)
    r = mk(
        "t.csv",
        "trend",
        ["points"],
        ["rate", "signal"],
        x="time",
        err=["rate_sd", "signal_sd"],
        err_kind=["sd", "sd"],
    )
    exp = bars(v, r)
    assert len(exp) == 2
    rate = container("errorbar | rate", [(1, 10), (1, 14), (2, 11), (2, 17)])
    signal = container("errorbar | signal", [(1, 4), (1, 6), (2, 7), (2, 7)], number=5)
    assert verdicts(observed(exp, signal, rate)) == [("verified", None)] * 2


def test_binned_bounds_check_both_axes_in_the_same_container(tmp_path):
    result, values, _ = choices(tmp_path, bins())
    exp = bars(values, result.items[1].recipe)
    assert len(exp) == 1
    # 第二组误差。横向分箱边界在前，纵向偏差在后，第二个箱的零误差仍占一段。
    horizontal = [(0, 30), (5, 30), (5, 24), (10, 24), (10, 8), (19, 8)]
    vertical = [(2, 28), (2, 31), (7, 24), (7, 24), (11, 7), (11, 9)]
    assert verdicts(observed(exp, container("errorbar", horizontal + vertical))) == [
        ("verified", None)
    ]
    for changed in (
        vertical,
        horizontal[2:] + horizontal[:2] + vertical,
        horizontal + [(2, 29), (2, 33)] + vertical[2:],
    ):
        assert verdicts(observed(exp, container("errorbar", changed))) == [
            ("failed", "data_mismatch")
        ]


def test_qualified_errors_check_lower_and_upper_for_the_selected_source(tmp_path):
    values, result, _ = infer(tmp_path, records())
    exp = bars(values, result.items[1].recipe)
    assert len(exp) == 1
    endpoints = [(37, 0), (42, 0), (14, 1), (24, 1), (9, 2), (12, 2)]
    assert verdicts(observed(exp, container("errorbar", endpoints))) == [("verified", None)]
    # 第一个中心值是 40，只有上偏差是 2。把它镜像到下侧会错画成 38。
    wrong = container("errorbar", [(38, 0), *endpoints[1:]])
    assert verdicts(observed(exp, wrong)) == [("failed", "data_mismatch")]


def test_a_single_container_cannot_satisfy_two_checks(tmp_path):
    expected, given = separated(tmp_path)
    checks = observed(expected + [expected[0]], *given)
    assert verdicts(checks).count(("failed", "series_missing")) == 1


def test_no_observed_spread_has_no_verified_bars(tmp_path):
    _, vals, _ = read(tmp_path, [["day", "signal"], [1, 4], [2, 7], [3, 6]])
    # 每天都只有一个读数，算不出样本标准差。点照常验，误差棒不能记为已经核对。
    recipe = mk(
        "t.csv", "trend", ["points", ("errorbar", "mean_sd", "overlay")], ["signal"], x="day"
    )
    expected = template.expected_fingerprints(vals, recipe)
    assert [e["part"] for e in expected] == ["offsets"]
    coverage = template.fingerprint_coverage(recipe, expected=expected)
    assert coverage.any_checked and coverage.raw_checked
    assert [(c.mark, c.checked, c.reason) for c in coverage.layers] == [
        ("points", True, ""),
        ("errorbar", False, "errorbar_no_segments"),
    ]


def test_a_band_moved_missing_or_extra_is_not_verified():
    """误差带与误差棒同一套：同坐标区、同身份、逐个顶点。"""
    want = template._fill_entry("band | a", 0, [0.0, 1.0, 2.0], [1.0, float("nan"), 3.0], [2.0] * 3)
    # 中间缺一点：两块各一个位置，每块 5 个顶点（含闭合）
    assert want["digest"]["shape"] == [10, 2]

    def drawn(entry, label="band | a", axes=0):
        return {
            "role": "fill",
            "gid": f"axes_{axes}.fill_3",
            "identity": identities(label),
            "editable": [],
            "data_fingerprint": {"status": "ok", "parts": {"paths": entry["digest"]}},
        }

    bridged = template._fill_entry("band | a", 0, [0.0, 2.0], [1.0, 3.0], [2.0] * 2)
    assert verdicts(observed([want], drawn(want))) == [("verified", None)]
    assert verdicts(observed([want], drawn(bridged))) == [("failed", "data_mismatch")]
    for elements in ([], [drawn(want, axes=1)], [drawn(want, label="band | b")]):
        assert ("failed", "series_missing") in verdicts(observed([want], *elements))
    extra = verdicts(observed([want], drawn(want), drawn(want, label="band | b")))
    assert extra == [("verified", None), ("failed", "data_mismatch")]


def test_a_box_with_a_wrong_missing_or_repeated_line_is_not_verified():
    """箱线的线没有名字：同一坐标区里一条不少、一条不重复才算对；别的无名线（显著性标记）不影响。"""
    vals = [1.0, 2.0, 3.0, 4.0, 5.0, 40.0]
    want = template._box_entry("box | a", 0, [1.0], [template.box_stats(vals)], 0.48)
    assert [d["shape"][0] for d in want["digests"]] == [5, 2, 2, 2, 2, 2, 1]

    def lines(digests, axes=0, **over):
        return [
            {
                "role": "line",
                "gid": f"axes_{axes}.lines_{i}",
                "editable": [],
                "data_fingerprint": {"status": "ok", "parts": {"xy": d}},
                **over,
            }
            for i, d in enumerate(digests)
        ]

    good = want["digests"]
    trimmed = template._box_entry("box | a", 0, [1.0], [template.box_stats(vals[:-1])], 0.48)
    moved = template._box_entry("box | a", 0, [2.0], [template.box_stats(vals)], 0.48)
    bracket = {"sha256": "0" * 64, "shape": [4, 2]}
    assert verdicts(observed([want], *lines([bracket, *good]))) == [("verified", None)]
    for bad in (good[:-1], trimmed["digests"], moved["digests"], [*good, good[0]], []):
        assert verdicts(observed([want], *lines(bad))) == [("failed", "data_mismatch")]
    assert verdicts(observed([want], *lines(good, axes=1))) == [("failed", "data_mismatch")]
    late = lines(good[:-1]) + [
        {"role": "line", "gid": "axes_0.lines_9", "data_fingerprint": {"status": "over_budget"}}
    ]
    assert verdicts(observed([want], *late)) == [("unknown", "not_measured")]
