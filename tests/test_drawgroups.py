"""示意图按「步骤 ▸ 部件」成组：同组挨着，但谁压着谁不许变（ADR 0223 修订 2026-12-23）。"""

from tavotto.engine import drawgroups as dg


def _go(rows, loose=(), needs=None, count=None):
    names = [r[0] for r in rows]
    return dg.arrange(
        names,
        {r[0]: r[1] for r in rows},
        {r[0]: [r[2]] for r in rows},
        needs or {},
        set(loose),
        {n: 1 for n in names} | (count or {}),
    )


def test_a_name_moves_next_to_its_part_when_nothing_is_in_between():
    rows = [
        ("甲", ("步", "甲"), [0, 0, 10, 10]),
        ("乙", ("步", "乙"), [30, 0, 10, 10]),
        ("甲字", ("步", "甲"), [0, 12, 10, 4]),
        ("乙字", ("步", "乙"), [30, 12, 10, 4]),
    ]
    order, chains = _go(rows, {"甲字", "乙字"})
    assert order == ["甲", "甲字", "乙", "乙字"]
    assert chains["甲字"] == ("步", "甲")


def test_a_name_written_over_a_later_part_stays_on_top_of_it():
    # 甲在乙下面，甲的名字写在乙上面：收进甲组就会被乙盖住
    rows = [
        ("甲", ("步", "甲"), [0, 0, 40, 40]),
        ("乙", ("步", "乙"), [5, 5, 30, 30]),
        ("乙二", ("步", "乙"), [8, 8, 5, 5]),
        ("甲二", ("步", "甲"), [50, 0, 5, 5]),
        ("甲字", ("步", "甲"), [10, 10, 10, 4]),
    ]
    order, chains = _go(rows, {"甲字"})
    assert order.index("甲字") > order.index("乙二")
    assert chains["甲字"] == ("步",) and chains["甲二"] == ("步", "甲")


def test_interleaved_parts_keep_their_order():
    rows = [
        ("a1", ("A",), [0, 0, 10, 10]),
        ("b1", ("B",), [5, 0, 10, 10]),
        ("a2", ("A",), [8, 0, 10, 10]),
        ("b2", ("B",), [12, 0, 10, 10]),
    ]
    order, chains = _go(rows)
    assert order == ["a1", "b1", "a2", "b2"] and chains["a2"] == ("A",)


def test_one_object_is_not_a_group_but_a_repeated_item_is():
    rows = [("甲", ("步", "甲"), [0, 0, 5, 5]), ("乙", ("步", "乙"), [9, 0, 5, 5])]
    _, chains = _go(rows, count={"乙": 6})
    assert chains == {"甲": ("步",), "乙": ("步", "乙")}


def test_what_is_leaned_on_comes_first():
    rows = [
        ("甲", ("A",), [0, 0, 5, 5]),
        ("乙", ("B",), [20, 0, 5, 5]),
        ("线", ("A",), [10, 0, 5, 1]),
    ]
    order, _ = _go(rows, {"线"}, needs={"线": ["乙"]})
    assert order.index("线") > order.index("乙")
