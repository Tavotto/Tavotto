"""数据出图：右栏「横轴」下拉可以手动选文字列当类别横轴（ADR 0178 修订 2026-12-05，没有 AI 连接的用户也能走到文字横轴的各条路）。

判据的主语：

* **量的对象**：`propose` 响应里的 `roles.options.x`（下拉里列了谁、什么顺序）、`roles.x`（下拉此刻显示谁）、`kind` / `reasons` / 候选的 `title_code` 与横轴列、
  `group_levels`。不是「某个函数被调用过」。结果全部来自既有的判据（`x_text_pick` / `_rank_wide` / `x_not_categorical`），这里只证明**点得到、点了之后如实、点不到时与从前相同**。
* **边界**：12 / 31 / 97 / 200 / 201 个名字；编号样；每名多行的长表；整列空；已汇总的表；「列当分组」状态；x 与 group 是同一列（两个方向）；`group_keep` 在时改选横轴；
  AI 建议了文字横轴之后用户手动改回数值列 / 「不要横轴」。
* **对照**：没点名横轴时，除了 `roles.options.x` 末尾多出的文字列，响应与「下拉不列文字列」（`text_x_options` 打成空）时逐项相同（`test_without_a_pick_nothing_but_the_listing_differs`）。
* **反证**：把 `text_x_options` 打成空，列出 / 显示所选的用例变红（`test_counter_proof_*`）。
* 数据全是手写的合成表，列名与名字用 ASCII、中性；不调用任何外部模型。
"""

from __future__ import annotations

import csv
import socket
from pathlib import Path

import pytest

from tavotto.engine import ai_data_figure as adf, ai_data_propose as P, ai_data_recipe as R
from tavotto.engine.agent_runner import wires


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("network touched")

    monkeypatch.setattr(wires, "post_json", boom)
    monkeypatch.setattr(socket.socket, "connect", boom)
    monkeypatch.setattr(socket, "getaddrinfo", boom)
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TAVOTTO_NO_TELEMETRY", "1")
    monkeypatch.setattr(P, "CANDIDATE_ROOT", tmp_path / "propose")


def _table(tmp_path: Path, name: str, header: list[str], rows: list[list]) -> Path:
    f = tmp_path / ("proj_" + name) / "g"
    f.mkdir(parents=True)
    with open(f / "t.csv", "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows([header, *rows])
    return f


def _run(f: Path, answers: dict | None = None) -> dict:
    return P.propose(
        f.parent,
        project="p",
        folder="g",
        render="lazy",
        understand=False,
        answers=answers or {},
    )


def _names(n: int, label: str = "item_{:03d}") -> list[str]:
    """n 个互不相同、行序被打乱（不是逐行加 1）的名字（7 与 12 / 31 / 97 / 200 / 201 互质）。"""
    return [label.format((i * 7) % n) for i in range(n)]


def _name_value_table(tmp_path: Path, name: str, names: list[str]) -> Path:
    return _table(
        tmp_path,
        name,
        ["name", "value"],
        [[nm, round(10 + i * 0.37, 3)] for i, nm in enumerate(names)],
    )


def _codes(out: dict) -> list[str]:
    return [i["title_code"] for i in out.get("items", [])]


def _x_of(out: dict, code: str):
    (it,) = [i for i in out["items"] if i["title_code"] == code]
    return it["values"].get("x")


# =========================================================================== 下拉里列谁、什么顺序
def _mixed_columns_table(tmp_path: Path) -> Path:
    """数值列 `dose`、日期列 `day`、文字列 `arm`（3 个水平）与 `site`（每行一个名字）、整列空的 `spare`、数值列 `value`。"""
    rows = [
        [
            d,
            f"2026-03-{i + 1:02d}",
            ["ctrl", "low", "high"][i % 3],
            f"site_{(i * 5) % 12:02d}",
            "",
            3 + i * 0.5 + d,
        ]
        for i, d in enumerate([1, 2, 4, 8] * 3)
    ]
    return _table(tmp_path, "mix", ["dose", "day", "arm", "site", "spare", "value"], rows)


def test_text_columns_are_listed_after_the_numeric_and_date_ones_in_table_order(tmp_path):
    f = _mixed_columns_table(tmp_path)
    out = _run(f)
    opts = out["roles"]["options"]["x"]
    assert opts == [
        "dose",
        "day",
        "arm",
        "site",
    ]  # 数值 / 日期在前（从前就有的）、文字列在后；整列空的 `spare` 不列
    assert opts == _run(f)["roles"]["options"]["x"]  # 顺序稳定
    assert "value" not in opts  # 纵轴不进


def test_a_column_with_no_text_cell_at_all_is_not_listed(tmp_path):
    """唯一被排除的一类：整列没有任何文字格（全空），没有名字可当横轴。反证：不排除它，这条变红。"""
    f = _mixed_columns_table(tmp_path)
    s = adf.inspect_data_source(f / "t.csv", None, v2=True)
    assert "spare" in s.columns and s.per_column["spare"].text_count == 0
    assert "spare" not in R.text_x_options(s)
    assert "spare" not in _run(f)["roles"]["options"]["x"]


def test_numeric_and_date_options_keep_their_old_content_and_order(tmp_path, monkeypatch):
    f = _mixed_columns_table(tmp_path)
    with_text = _run(f)["roles"]["options"]["x"]
    monkeypatch.setattr(R, "text_x_options", lambda s: [])
    before = _run(f)["roles"]["options"]["x"]
    assert before == ["dose", "day"]
    assert with_text[: len(before)] == before


# =========================================================================== 点了之后：每一种结果（全部沿用既有判据）
@pytest.mark.parametrize(
    ("n", "code"),
    [
        (12, "ranking_points"),
        (30, "ranking_points"),
        (31, "ranking_dots"),
        (97, "ranking_dots"),
        (200, "ranking_dots"),
    ],
)
def test_picking_a_names_column_draws_it_and_the_dropdown_shows_it(tmp_path, n, code):
    f = _name_value_table(tmp_path, f"n{n}", _names(n))
    base = _run(f)
    assert base["roles"]["options"]["x"] == ["name"] and base["roles"]["x"] is None
    out = _run(f, {"x": "name"})
    assert out["kind"] == "candidates", out.get("reasons")
    assert _codes(out)[0] == code and _x_of(out, code) == "name"
    assert out["roles"]["x"] == "name"  # 下拉显示所选，不是「不要横轴」
    assert out["roles"]["options"]["x"] == ["name"]


@pytest.mark.parametrize(
    ("label", "reason"), [("run_{:03d}", "x_serial_like"), ("run_{}", "x_serial_like")]
)
def test_picking_a_serial_like_column_says_so_and_still_shows_the_choice(tmp_path, label, reason):
    rows = [[label.format(i), round(5 + (i * 13) % 17 + i * 0.01, 3)] for i in range(1, 121)]
    f = _table(tmp_path, "ser" + label[-4:-1], ["name", "value"], rows)
    out = _run(f, {"x": "name"})
    assert out["kind"] == "nothing" and out["reasons"] == [reason]
    assert out["roles"]["x"] == "name" and out["roles"]["options"]["x"] == ["name"]
    assert _run(f)["kind"] == "candidates"  # 对照：没点就是从前的分布图


def test_picking_more_than_200_names_reports_the_limit(tmp_path):
    f = _name_value_table(tmp_path, "n201", _names(201))
    out = _run(f, {"x": "name"})
    assert out["kind"] == "nothing" and out["reasons"] == ["rank_too_many_labels"]
    assert out["params"] == {"max": adf.MAX_MANY_LEVELS} == {"max": 200}
    assert out["roles"]["x"] == "name"


def test_picking_a_long_table_names_column_is_not_categorical(tmp_path):
    """每个名字多行、名字多于 30 个（每组 2 行 × 40 个名字）：排序点图要求每名一行，这里仍是 `x_not_categorical`。"""
    rows = [
        [f"n{(i * 7) % 40:02d}", rep, round(1 + i * 0.1 + rep, 3)]
        for i in range(40)
        for rep in (0, 1)
    ]
    f = _table(tmp_path, "long", ["name", "rep", "value"], rows)
    base = _run(f)
    assert "name" in base["roles"]["options"]["x"] and "rep" in base["roles"]["options"]["x"]
    out = _run(f, {"x": "name"})
    assert out["kind"] == "nothing" and out["reasons"] == ["x_not_categorical"]
    assert out["roles"]["x"] == "name"


def test_picking_a_text_column_with_numeric_and_group_columns_in_the_table(tmp_path):
    """表里同时有数值横轴 `time`：点文字列 `trt` = 类别横轴（比较类图），数值 `time` 不再当有序横轴；改回 `time` 就回到从前的图。"""
    rows = [[i % 6, f"t{i % 3}", round(5 + i * 0.7, 3)] for i in range(18)]
    f = _table(tmp_path, "num", ["time", "trt", "value"], rows)
    base = _run(f)
    assert base["roles"]["x"] == "time" and _codes(base)[0] == "scatter_fit"
    out = _run(f, {"x": "trt"})
    assert out["roles"]["x"] == "trt" and _codes(out)[0] == "points_mean"
    assert out["roles"]["options"]["x"] == ["time", "trt"]
    back = _run(f, {"x": "time"})  # 改回数值列：与没点文字列的图一致
    assert back["roles"]["x"] == "time" and _codes(back) == _codes(base)
    none = _run(f, {"x": "none"})
    assert none["roles"]["x"] is None and "scatter_fit" not in _codes(none)


# =========================================================================== 没点名时：除了下拉末尾多出的文字列，一切与从前相同
def _essence(out: dict) -> dict:
    roles = dict(out.get("roles") or {})
    opts = dict(roles.get("options") or {})
    opts.pop("x", None)
    roles["options"] = opts
    return {
        "kind": out["kind"],
        "reasons": out.get("reasons"),
        "params": out.get("params"),
        "codes": [
            (i["title_code"], i["values"].get("x"), i["values"].get("group"))
            for i in out.get("items", [])
        ],
        "dropped": out.get("dropped"),
        "roles": roles,
        "group_levels": out.get("group_levels"),
    }


def _control_tables(tmp_path: Path) -> dict[str, Path]:
    tabs = {"mix": _mixed_columns_table(tmp_path)}
    for n in (12, 31, 97):
        tabs[f"n{n}"] = _name_value_table(tmp_path, f"c{n}", _names(n))
    tabs["serial"] = _table(
        tmp_path, "cs", ["name", "value"], [[f"run_{i:03d}", 5 + i * 0.1] for i in range(1, 61)]
    )
    tabs["summarised"] = _table(
        tmp_path, "sm", ["group", "mean", "sd"], [[f"g{i}", 10 + i, 1.0] for i in range(5)]
    )
    return tabs


def test_without_a_pick_nothing_but_the_listing_differs(tmp_path, monkeypatch):
    tabs = _control_tables(tmp_path)
    now = {k: _run(f) for k, f in tabs.items()}
    monkeypatch.setattr(R, "text_x_options", lambda s: [])
    before = {k: _run(f) for k, f in tabs.items()}
    for k in tabs:
        assert _essence(now[k]) == _essence(before[k]), k
        a, b = now[k]["roles"]["options"]["x"], before[k]["roles"]["options"]["x"]
        assert a[: len(b)] == b, k  # 从前列的原样在前，只在末尾多出文字列


def test_a_summarised_table_keeps_its_x_row_hidden(tmp_path):
    """已汇总的分组表（`group, mean, sd`）的类别轴就是右栏「分组」那一行显示的那一列：横轴里不再列一遍文字列，与从前逐字相同（ADR 0178 修订 2026-11-28 起「右栏不出现横轴一行」）。"""
    f = _control_tables(tmp_path)["summarised"]
    out = _run(f)
    assert out["roles"]["options"]["x"] == [] and out["roles"]["group"] == "group"
    named = _run(f, {"x": "group"})  # AI 建议 / 老草稿仍可能带这一列：照旧画、下拉不显示它
    assert _codes(named) == _codes(out) and named["roles"]["x"] is None


def test_the_columns_as_groups_state_lists_the_text_column_too(tmp_path):
    """纵轴点名了全部数值列（没有横轴、「把列当分组」）：下拉里也有文字列；点它就走文字横轴（`_stack_roles` 退让）。"""
    rows = [[f"k{(i * 7) % 20:02d}", 1 + i * 0.1, 2 + i * 0.3, 3 + i * 0.2] for i in range(20)]
    f = _table(tmp_path, "stack", ["pair", "a", "b", "c"], rows)
    out = _run(f, {"y": ["a", "b", "c"]})
    assert out["roles"].get("stack") is True and "pair" in out["roles"]["options"]["x"]
    named = _run(f, {"y": ["a", "b", "c"], "x": "pair"})
    assert named["roles"]["x"] == "pair" and not named["roles"].get("stack")


# =========================================================================== x 与 group 同一列、group_keep、AI 建议之后改回
def test_x_and_group_on_the_same_column_both_ways(tmp_path):
    rows = [[["a", "b", "c"][i % 3], ["u", "v"][i % 2], round(5 + i * 0.3, 3)] for i in range(24)]
    f = _table(tmp_path, "same", ["p", "q", "value"], rows)
    one = _run(f, {"x": "p", "group": "p"})
    two = _run(f, {"group": "p", "x": "p"})
    assert one["kind"] == two["kind"] == "candidates" and _codes(one) == _codes(two)
    assert one["roles"]["x"] == "p" and one["roles"]["group"] == "p"
    other = _run(
        f, {"x": "p", "group": "q"}
    )  # 对照：横轴 p、颜色 q（比较类图的 `roles.group` 历来是类别横轴那一列，颜色分组看备选的 `group`）
    assert other["roles"]["x"] == "p"
    assert [(i["values"].get("x"), i["values"].get("group")) for i in other["items"]][0] == (
        "p",
        "q",
    )


def test_changing_x_with_group_keep_present_does_not_fail(tmp_path):
    """分组列 `species`（17 个水平）带着 `group_keep` 时把横轴改选成另一个文字列 / 同一列：不报错（既有的 `_check_group_keep` 口径）。"""
    rows = [[f"sp_{i % 17:02d}", ["a", "b", "c"][i % 3], round(2 + i * 0.4, 3)] for i in range(51)]
    f = _table(tmp_path, "keep", ["species", "site", "value"], rows)
    keep = ["sp_00", "sp_01", "sp_02"]
    base = _run(f, {"group": "species", "group_keep": keep})
    assert base["group_levels"]["status"] == "subset"
    other = _run(f, {"group": "species", "group_keep": keep, "x": "site"})
    assert other["kind"] == "candidates" and other["roles"]["x"] == "site"
    assert sorted(other["group_levels"]["keep"]) == keep
    same = _run(f, {"group": "species", "group_keep": keep, "x": "species"})
    assert same["kind"] == "candidates" and same["roles"]["x"] == "species"


def test_user_pick_beats_an_ai_suggested_text_x_and_can_go_back(tmp_path):
    f = _name_value_table(tmp_path, "ai", _names(12))
    rows = [[i % 6, f"t{i % 3}", round(5 + i * 0.7, 3)] for i in range(18)]
    g = _table(tmp_path, "ai2", ["time", "trt", "value"], rows)
    values = adf.inspect_data_source(g / "t.csv", None, v2=True)
    sug = P.suggested_answers(values, {"y": ["value"], "x": "trt"})
    assert sug["x"] == "trt"  # AI 的建议仍可以把文字列放在横轴上
    chosen = P.merge_suggested({"x": "time"}, sug)
    assert "x" not in chosen  # 用户显式点的数值列优先，建议的文字横轴不补
    out = _run(g, {**{"x": "time"}, **chosen})
    assert out["roles"]["x"] == "time"
    out2 = _run(g, {**P.merge_suggested({}, sug)})
    assert out2["roles"]["x"] == "trt"  # 没手动改时按建议
    out3 = _run(g, {"x": "none"})  # 手动改成「不要横轴」
    assert out3["roles"]["x"] is None
    del f


# =========================================================================== 反证
def test_counter_proof_without_the_listing_the_columns_cannot_be_picked(tmp_path, monkeypatch):
    f = _name_value_table(tmp_path, "cp", _names(97))
    assert _run(f)["roles"]["options"]["x"] == ["name"]
    assert _run(f, {"x": "name"})["roles"]["x"] == "name"
    monkeypatch.setattr(R, "text_x_options", lambda s: [])
    assert (
        _run(f)["roles"]["options"]["x"] == []
    )  # 打成空：下拉里没有、所选也显示不出来（变红的就是上面两条）
    assert _run(f, {"x": "name"})["roles"]["x"] is None
