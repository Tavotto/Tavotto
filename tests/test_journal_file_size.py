"""单个图文件大小上限的取用（ADR 0218 第 4 期 `file_size_max`）：`journalfacts_fold.file_size_cap`。"""

from __future__ import annotations

import pytest

from tavotto.engine import journalfacts_fold, submissioncheck

MB = 1024**2


def fact(fid="a", value=10, *, relation="lte", unit="MB", strength="required", **extra):
    return {
        "id": fid,
        "subject": "figure_file_size",
        "relation": relation,
        "value": value,
        "unit": unit,
        "strength": strength,
        "origin": "journal",
        "stage": "any",
        "quote": "Each individual figure file should not exceed 10 MB.",
        **extra,
    }


def cap(*facts):
    return journalfacts_fold.file_size_cap(list(facts))


@pytest.mark.parametrize(
    ("kwargs", "pass_max", "over_above"),
    [
        ({}, 10_000_000, 10 * MB),
        ({"relation": "lt"}, 9_999_999, 10 * MB),
        ({"value": 500, "unit": "KB"}, 500_000, 500 * 1024),
        ({"value": 1, "unit": "GB"}, 10**9, 1024**3),
        ({"value": 2.5}, 2_500_000, int(2.5 * MB)),
    ],
)
def test_two_lines(kwargs, pass_max, over_above):
    got = cap(fact(**kwargs))
    assert (got["pass_max"], got["over_above"]) == (pass_max, over_above)


@pytest.mark.parametrize(
    "extra",
    [
        {"relation": "gte", "quote": "每张图片不能小于3MB。"},
        {"relation": "eq"},
        {
            "quote": "Figures/images, no greater than 10MB in PDF format (TIFF or JPG are acceptable)"
        },
        {"relation": "text"},
        {"relation": "interval", "value": {"lower": 1, "upper": 10}},
        {"subject": "article_package_size"},
        {"subject": "file_size"},
        {"unit": "Mb"},
        {"unit": "M"},
        {"unit": "kb"},
        {"strength": "example"},
        {"strength": "typical"},
        {"strength": "permitted"},
        {"origin": "other"},
        {"conditions": {"artifact_type": "graphical abstract"}},
        {"conditions": {"artifact_type": ["drawings"]}},
        {"condition_text": "ideally"},
        {"quote": "The graphical abstract should be a maximum of 150KB."},
        {"quote": "Size limit for figures and graphic abstract: 10 MB."},
        {"quote": "Supplementary movies must be under 10 MB."},
        {"quote": "The combined size of all figures must not exceed 10 MB."},
        {"quote": "所有图片合计不超过 10 MB。"},
        {"quote": "For submission only: save/send a smaller sized file for any figures over 1 MB."},
    ],
)
def test_not_judged(extra):
    assert cap(fact(**extra)) is None


def test_binding_takes_the_largest_and_outranks_advice():
    got = cap(fact("a", 5), fact("b", 10), fact("c", 50, strength="recommended"))
    assert got["fact_id"] == "b"


def test_advice_only_takes_the_largest():
    got = cap(fact("a", 1, strength="preferred"), fact("b", 2, strength="recommended"))
    assert got["fact_id"] == "b"


def test_same_cap_is_one_row_with_the_others_folded_in():
    facts = [fact("a", strength="unspecified", relation="lt"), fact("b"), fact("c", 5)]
    bundle = {"facts": [{**f, "source": "s"} for f in facts], "sources": {"s": {"url": "u"}}}
    rows = submissioncheck._mark_file_size(submissioncheck._v2_rows(bundle), bundle)
    assert [(r["origin"]["fact_id"], r["check"]) for r in rows] == [
        ("b", "file_size_max"),
        ("c", None),
    ]
    main = rows[0]
    assert main["source_state"] == "confirm"
    assert main["file_size"] == {"pass_max": 10_000_000, "over_above": 10 * MB}
    assert [o["fact_id"] for o in main["also"]] == ["a"]
    assert submissioncheck.sidecar_rows(rows) == []


@pytest.mark.parametrize(
    "condition",
    [
        {"condition_text": "Individual files"},
        {"condition_text": "per file attachment"},
        {"conditions": {"artifact_type": "each figure file"}},
        {"conditions": {"artifact_type": "each single file/image"}},
        {"conditions": {"artifact_type": "figures"}},
    ],
)
def test_a_condition_that_only_says_each_file_is_not_a_limit(condition):
    assert cap(fact(**condition))["over_above"] == 10 * MB


@pytest.mark.parametrize(
    "condition",
    [
        {"condition_text": "can be sent by email"},
        {"condition_text": "Individual files for line art"},
        {"conditions": {"artifact_type": "drawings (black and white)"}},
        {"conditions": {"artifact_type": "preview map"}},
        {"conditions": {"artifact_type": "figures", "image_kind": "photo"}},
    ],
)
def test_any_other_condition_still_leaves_it_to_the_author(condition):
    assert cap(fact(**condition)) is None
