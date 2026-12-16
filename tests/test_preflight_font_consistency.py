"""各图字体不一致（ADR 0224 修订，#2902）：族名折叠键两侧同值，期刊对正文字体写了要求时升级。"""

import pytest

from tavotto.engine import journals, preflight, profiles


@pytest.mark.parametrize(
    ("name", "key"),
    [
        ("Times New Roman", "timesnewroman"),
        ("TimesNewRomanPSMT", "timesnewroman"),
        ("times-new_roman", "timesnewroman"),
        ("Helvetica", "helvetica"),
        ("psmt", "psmt"),
        ("宋体", "宋体"),
    ],
)
def test_family_key_folds_case_spacing_and_postscript_suffix(name, key):
    assert preflight._family_key(name) == key


def _panel(pid, family, drawn=None):
    field = {"prop": "fontfamily", "type": "enum", "value": family}
    if drawn:
        field["drawn_family"] = drawn
    return {
        "id": pid,
        "kind": "pdf",
        "hidden": False,
        "manifest": {"elements": [{"gid": "t", "role": "axis_label", "editable": [field]}]},
    }


def _run(panels, profile_id="lab-publication-v1"):
    profile = profiles.load(profile_id, None)
    return [
        i
        for i in preflight.run(
            {"panels": panels, "texts": [], "page": {"w_mm": 200, "h_mm": 60}}, profile
        )
        if i["id"] == "figure-font-inconsistent"
    ]


def test_two_panels_with_different_body_fonts_are_reported_once():
    hits = _run([_panel("a", "Times New Roman"), _panel("b", "sans-serif", "Helvetica")])
    assert len(hits) == 1 and set(hits[0]["object_ids"]) == {"a", "b"}


def test_same_family_in_any_spelling_is_not_reported():
    assert _run([_panel("a", "Times New Roman"), _panel("b", "TimesNewRomanPSMT")]) == []


def test_default_is_a_suggestion_and_a_font_requirement_lifts_it():
    # 课题组规范要求 Times New Roman：同级升到 warn；无字体要求的底仍是 suggestion
    assert (
        profiles.severity_of(profiles.load("lab-publication-v1", None), "figure-font-inconsistent")
        == "warn"
    )
    old = {**profiles.load("lab-publication-v1", None), "severity": {}}
    assert profiles.severity_of(old, "figure-font-inconsistent") == "suggestion"
    assert journals.SEVERITY_BUMP_COMPANIONS == {
        "font-family-substituted": ("figure-font-inconsistent",)
    }
