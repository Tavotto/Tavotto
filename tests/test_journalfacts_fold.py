"""v2 事实折叠成预检规则 + 「需要你确认」（ADR 0155 §14）。向量在 `tests/golden/journal_v2_fold_vectors.json`。"""

import json
import time
from pathlib import Path

import pytest

from tavotto import app as appmod, security
from tavotto.engine import journalfacts_fold as fold_mod, journalfacts_remote as facts, journals
from test_journalfacts_remote import fact_bundle, index_for, signed

pytest_plugins = ("support.journalfacts_fixture",)

VECTORS = json.loads(
    (Path(__file__).parent / "golden" / "journal_v2_fold_vectors.json").read_text(encoding="utf-8")
)


@pytest.mark.parametrize("case", VECTORS["cases"], ids=lambda c: c["id"])
def test_golden_vectors(case):
    assert fold_mod.fold(case["bundle"]) == case["expected"]


#: 什么都没折出来、也没有格式名单
EMPTY = {
    "rules": {},
    "sources": {},
    "confirm": [],
    "formats": {"listed": [], "partial": [], "any": False},
}


def _case(name):
    return next(c for c in VECTORS["cases"] if c["id"] == name)["expected"]


def test_only_unconditional_minimum_dpi_folds_into_a_v1_shaped_rule():
    out = _case("dpi-min-folds")
    assert list(out["rules"]) == ["min_raster_dpi"] and out["confirm"] == []
    rule = out["rules"]["min_raster_dpi"]
    assert rule["qualifier"] == "min" and rule["value"] == 300 and rule["stage"] == "any"
    assert (
        rule["src"] == "v2:s1:journal"
        and out["sources"]["v2:s1:journal"]["coverage"] == "journal_specific"
    )
    assert rule["snapshot"]["file"].startswith("snapshots/")


def test_preferred_dpi_is_advice_only_and_never_reaches_the_checker():
    """「最低 300，更希望 600」：600 只进展示项（导出初值读它），判据仍是 300。"""
    out = _case("preferred-dpi-above-minimum")
    assert out["rules"]["min_raster_dpi"]["value"] == 300
    advice = out["rules"][fold_mod.PREFERRED_DPI_PATH]
    assert advice["value"] == 600 and advice["qualifier"] == "recommended"
    assert out["confirm"] == []  # 已经列成建议，不再请用户确认同一条
    assert fold_mod.PREFERRED_DPI_PATH.removeprefix(journals.INFO_PREFIX) in journals.INFO_IDS
    # 600 必须、300 更希望：不能反过来建议更低的
    assert (
        fold_mod.PREFERRED_DPI_PATH
        not in _case("preferred-dpi-below-required-is-not-advice")["rules"]
    )


def _interval(lower, upper, *, lower_inclusive=True, upper_inclusive=True):
    return {
        "lower": lower,
        "upper": upper,
        "lower_inclusive": lower_inclusive,
        "upper_inclusive": upper_inclusive,
    }


@pytest.mark.parametrize(
    ("relation", "value", "advised"),
    [
        ("interval", _interval(300, 400), False),
        ("interval", _interval(300, 600), True),
        ("interval", _interval(300, 600, upper_inclusive=False), False),
        ("interval", _interval(600, 800), True),
        ("interval", _interval(600, 800, lower_inclusive=False), False),
        ("interval", _interval(800, 1200), False),
        ("lte", 400, False),
        ("lte", 600, True),
        ("lt", 600, False),
        ("lt", 601, True),
        ("gt", 600, False),
        ("gt", 300, True),
    ],
)
def test_preferred_dpi_must_stay_inside_required_bounds(relation, value, advised):
    """无条件要求不容许 600 时不建议它（导出初值会照着抬）；那条「更希望」留在确认清单。"""
    bundle = json.loads(
        json.dumps(
            next(c for c in VECTORS["cases"] if c["id"] == "preferred-dpi-above-minimum")["bundle"]
        )
    )
    bundle["facts"][0].update(relation=relation, value=value)
    out = fold_mod.fold(bundle)
    assert (fold_mod.PREFERRED_DPI_PATH in out["rules"]) is advised
    assert ("b" in [r["id"] for r in out["confirm"]]) is not advised


def test_unconditional_minimum_line_width_folds_into_a_v1_shaped_rule():
    """用户 2026-11-17 拍板：无条件的线宽下限也折成判据（只判数据线，见 preflight 的 `DATA_LINE_ROLES`）。"""
    out = _case("line-width-minimum-folds")
    assert list(out["rules"]) == ["min_line_width_pt"] and out["confirm"] == []
    rule = out["rules"]["min_line_width_pt"]
    assert rule["qualifier"] == "min" and rule["value"] == 2 and rule["stage"] == "any"
    assert rule["src"] == "v2:s1:journal"


@pytest.mark.parametrize(
    "name",
    [
        "dpi-with-condition-text-confirms",
        "dpi-with-named-condition-confirms",
        "dpi-eq-is-not-a-minimum",
        "line-width-with-condition-text-confirms",
        "line-width-eq-is-not-a-minimum",
        "width-in-with-text-condition-confirms",
    ],
)
def test_conditional_or_unjudgeable_never_folds_but_is_listed_for_confirmation(name):
    out = _case(name)
    assert out["rules"] == {} and len(out["confirm"]) == 1


def test_confirm_row_keeps_the_original_condition_verbatim():
    row = _case("dpi-with-condition-text-confirms")["confirm"][0]
    assert row["condition"] == "All images at final size" and row["value"] == 300


@pytest.mark.parametrize(
    "name",
    [
        "permitted-and-typical-are-not-requirements",
        "unknown-origin-is-ignored",
    ],
)
def test_non_requirements_are_ignored_entirely(name):
    assert _case(name) == EMPTY


def test_conflicting_values_are_not_guessed():
    out = _case("dpi-two-different-values-not-guessed")
    assert out["rules"] == {} and [r["value"] for r in out["confirm"]] == [300, 600]
    assert list(_case("dpi-two-equal-values-fold-once")["rules"]) == ["min_raster_dpi"]


def test_folded_rules_are_accepted_by_the_v1_catalog_validator():
    """叠到 v1 条目上之后整份目录仍过 `validate_catalog`，且折出的覆盖与 v1 同形。"""
    out = _case("dpi-min-folds")
    cat = {
        "schema": journals.SCHEMA,
        "catalog_rev": 1,
        "publishers": {"p": {"label": "P"}},
        "journals": {
            "j": {
                "label": "J",
                "publisher": "p",
                "sources": out["sources"],
                "rules": out["rules"],
            }
        },
    }
    journals.validate_catalog(cat)
    assert journals.journal_override("j", cat)["min_raster_dpi"] == 300


def test_folded_line_width_floor_reaches_the_preflight_as_a_warn():
    """v2 折出的线宽下限进目录后：覆盖里有 `min_line_width_pt`，严重级别从建议抬到警告，预检真的报。"""
    from tavotto.engine import preflight, profiles

    out = _case("line-width-minimum-folds")
    cat = {
        "schema": journals.SCHEMA,
        "catalog_rev": 1,
        "publishers": {"p": {"label": "P"}},
        "journals": {
            "j": {"label": "J", "publisher": "p", "sources": out["sources"], "rules": out["rules"]}
        },
    }
    journals.validate_catalog(cat)
    override = journals.journal_override("j", cat)
    assert override["min_line_width_pt"] == 2
    assert override["severity"]["line-width-below-min"] == "warn"
    profile = profiles.load("journal-base-v1", override)
    manifest = {
        "stem": "F",
        "size_mm": [80.0, 60.0],
        "elements": [
            {
                "gid": "axes_0.lines_0",
                "role": "line",
                "bbox": [0.1, 0.1, 0.2, 0.2],
                "editable": [{"prop": "linewidth", "type": "number", "value": 1.0}],
            }
        ],
    }
    spec = {
        "page": {"w_mm": 80.0, "h_mm": 60.0, "margin_mm": 0.0},
        "panels": [
            {
                "id": "p1",
                "name": "p1",
                "kind": "pdf",
                "rect_mm": [0, 0, 80.0, 60.0],
                "scale": 1.0,
                "manifest": manifest,
                "px_w": None,
                "missing": False,
                "stale": False,
                "render_error": None,
                "unapplied_overrides": 0,
                "hidden": False,
            }
        ],
        "texts": [],
        "objects": [{"id": "p1", "type": "panel", "rect_mm": [0, 0, 80.0, 60.0], "hidden": False}],
    }
    hits = [i for i in preflight.run(spec, profile) if i["id"] == "line-width-below-min"]
    assert [(i["severity"], i["gids"]) for i in hits] == [("warn", ["axes_0.lines_0"])]


@pytest.fixture
def http_client(monkeypatch):
    state = security.SessionState("test-nonce", api_secret="test-secret")
    state.port = 54321
    monkeypatch.setitem(appmod.app.config, security.STATE_KEY, state)
    return appmod.app.test_client(), {"Host": "127.0.0.1:54321", "X-Tavotto-Auth": "test-secret"}


def test_preflight_endpoint_switch_session_and_shape(http_client, isolated, monkeypatch):
    client, headers = http_client
    key, _ = isolated
    bundle = fact_bundle()
    bundle["facts"][0].update(
        subject="raster_dpi", relation="gte", value=300, unit="dpi", stage="unknown"
    )
    bundle["facts"][0].pop("conditions")
    raw = json.dumps(bundle).encode()
    envelope = signed(key, index_for(raw))
    monkeypatch.setattr(
        facts,
        "_request",
        lambda m, url, cap, h: (200, envelope if url.endswith("index.signed.json") else raw),
    )
    res = client.post(
        "/api/journal-facts/preflight",
        json={"journal_id": "fx-journal"},
        headers={"Host": headers["Host"]},
    )
    assert res.status_code == 401
    res = client.post(
        "/api/journal-facts/preflight", json={"journal_id": "fx-journal"}, headers=headers
    )
    assert res.status_code == 200 and res.headers["Cache-Control"] == "no-store"
    assert res.json["rules"]["min_raster_dpi"]["value"] == 300 and res.json["catalog_rev"] >= 1
    for body in ({}, {"journal_id": "fx-journal", "x": 1}, {"journal_id": 3}):
        bad = client.post("/api/journal-facts/preflight", json=body, headers=headers)
        assert bad.status_code == 400 and bad.json["code"] == "bad_request"
    unknown = client.post(
        "/api/journal-facts/preflight", json={"journal_id": "nope"}, headers=headers
    )
    assert unknown.status_code in (404, 503)
    monkeypatch.setattr(journals, "JOURNAL_CATALOG_AGENTS", False)
    off = client.post(
        "/api/journal-facts/preflight", json={"journal_id": "fx-journal"}, headers=headers
    )
    assert off.status_code == 403 and off.json["code"] == "journal_catalog_disabled"


def test_color_mode_and_file_format_are_listed_never_folded():
    out = _case("color-mode-and-format-are-listed-for-confirmation")
    assert out["rules"] == {}
    rows = {r["subject"]: r for r in out["confirm"]}
    assert rows["color_mode"]["value"] == ["RGB", "CMYK"] and rows["color_mode"]["condition"] == ""
    assert rows["file_format"]["condition"] == "Line art only"


def test_example_font_and_typical_size_are_listed_never_folded():
    out = _case("font-example-and-typical-size-are-listed-not-folded")
    assert out["rules"] == {}
    rows = {r["subject"]: r for r in out["confirm"]}
    assert (
        rows["font_family"]["value"] == ["Helvetica"]
        and rows["font_family"]["strength"] == "example"
    )
    assert rows["font_size"]["value"] == 8 and rows["font_size"]["strength"] == "typical"


def test_conflicting_font_lists_all_stay_available_for_confirmation():
    """同一项两份不同的无条件字体名单：不猜、也不吞——两条都进「需要你确认」（Codex #1996）。"""
    base = next(c for c in VECTORS["cases"] if c["id"] == "font-family-recommended-folds")["bundle"]
    template = base["facts"][0]
    bundle = {
        **base,
        "facts": [
            {**template, "id": "a", "value": ["Helvetica"], "strength": "required"},
            {**template, "id": "b", "value": ["Arial"], "strength": "required"},
        ],
    }
    out = fold_mod.fold(bundle)
    assert out["rules"] == {} and out["sources"] == {}
    assert [r["value"] for r in out["confirm"]] == [["Helvetica"], ["Arial"]]


def test_folded_rule_carries_the_fact_id_and_src_is_unchanged():
    """ADR 0213：期刊线索用 `v2:<fact id>`；`src` 的值（带第二个冒号）不能被改，别处拿它当身份键。"""
    out = _case("dpi-min-folds")
    ((sid, src),) = out["sources"].items()
    assert out["rules"]["min_raster_dpi"]["src"] == sid and sid == "v2:s1:journal"
    assert out["rules"]["min_raster_dpi"]["fact_id"] == "a" and "fact_id" not in src
    cat = {
        "schema": journals.SCHEMA,
        "catalog_rev": 1,
        "publishers": {"p": {"label": "P"}},
        "journals": {
            "j": {"label": "J", "publisher": "p", "sources": out["sources"], "rules": out["rules"]}
        },
    }
    assert journals.journal_sources("j", cat)["min_raster_dpi"]["fact_id"] == "a"
    from tavotto.engine import contactsend

    head = contactsend.clean_journal(
        {
            "type": "wrong",
            "journal_id": "j",
            "source_id": "v2:" + out["rules"]["min_raster_dpi"]["fact_id"],
        },
        has_attachments=False,
    )
    assert head["source_id"] == "v2:a"
    # 对照：折叠出的 src 本身带第二个冒号，过不了线缆正则、会被丢掉（这就是不能发 src 的原因）
    dropped = contactsend.clean_journal(
        {"type": "wrong", "journal_id": "j", "source_id": sid}, has_attachments=False
    )
    assert "source_id" not in dropped


def test_two_facts_sharing_one_source_keep_their_own_fact_ids():
    """Codex #2331：同一来源 + origin 的两条事实（分辨率与线宽）共用一个来源条目；fact_id 挂规则上才不会互相覆盖。"""
    bundle = json.loads(
        json.dumps(next(c for c in VECTORS["cases"] if c["id"] == "dpi-min-folds")["bundle"])
    )
    dpi = bundle["facts"][0]
    bundle["facts"].append(
        {
            **dpi,
            "id": "line-fact",
            "subject": "min_line_width",
            "unit": "pt",
            "value": 0.5,
            "quote": "Quote line",
            "mark": "Quote line",
            "anchor": "#:~:text=Quote%20line",
        }
    )
    out = fold_mod.fold(bundle)
    assert set(out["rules"]) == {"min_raster_dpi", "min_line_width_pt"}
    assert len(out["sources"]) == 1  # 两条规则共用一个来源条目
    assert out["rules"]["min_raster_dpi"]["fact_id"] == "a"
    assert out["rules"]["min_line_width_pt"]["fact_id"] == "line-fact"
    cat = {
        "schema": journals.SCHEMA,
        "catalog_rev": 1,
        "publishers": {"p": {"label": "P"}},
        "journals": {
            "j": {"label": "J", "publisher": "p", "sources": out["sources"], "rules": out["rules"]}
        },
    }
    got = journals.journal_sources("j", cat)
    assert (
        got["min_raster_dpi"]["fact_id"] == "a"
        and got["min_line_width_pt"]["fact_id"] == "line-fact"
    )


def test_preferred_font_list_is_listed_not_folded():
    """维护者 2026-11-28：「最好用 X 或 Y」只是偏好——折进预检会把名单外的合规字体都报 `font-family-substituted`。"""
    out = _case("font-family-preferred-is-listed-not-folded")
    assert out["rules"] == {}
    assert [(c["subject"], c["strength"]) for c in out["confirm"]] == [("font_family", "preferred")]
    assert _case("font-family-recommended-folds")["rules"]["font_family.latin_accepted"]


@pytest.mark.parametrize("stage", ["revision", "accepted"])
def test_revision_and_accepted_fold_as_production(stage):
    """ADR 0218 §三：accepted 并入 production（维护者 2026-11-28），revision 也进预检、归 production
    （维护者 2026-11-30「进预检」）。v1 的阶段只是标签，规则照常折、照常判。"""
    out = _case(f"stage-{stage}-folds-as-production")
    rule = out["rules"]["min_raster_dpi"]
    assert rule["stage"] == "production" and rule["value"] == 300 and out["confirm"] == []


# ---- 带图类条件的分辨率下限（ADR 0227 §五；维护者 2026-11-30「就按建议」、2026-12-01「窄规矩」）----
def _floors(name):
    out = _case(name)
    return {k: (v["value"], v["qualifier"]) for k, v in out["rules"].items()}


def test_kind_conditioned_gte_folds_into_a_scalar_path_per_kind():
    out = _case("kind-gte-folds-into-scalar-path-per-kind")
    assert _floors("kind-gte-folds-into-scalar-path-per-kind") == {
        "min_raster_dpi_line_art": (600, "min"),
        "min_raster_dpi_photo": (300, "min"),
        "min_raster_dpi_combination": (500, "min"),
    }
    assert out["confirm"] == [] and "min_raster_dpi" not in out["rules"]
    # 语气原样带上（偏好档也折：新规则路径的语气由出处卡如实标，不改写成「必须」）
    assert out["rules"]["min_raster_dpi_line_art"]["strength"] == "preferred"
    assert out["rules"]["min_raster_dpi_line_art"]["quote"] == "Quote a"


def test_kind_conditioned_interval_with_inclusive_lower_bound_counts_its_lower_bound():
    """窄规矩：只在这三条路径上，下界是数、含下界的区间，下界算下限；引文逐字保留。"""
    out = _case("kind-interval-with-inclusive-lower-folds-its-lower-bound")
    assert out["rules"]["min_raster_dpi_line_art"]["value"] == 600
    assert out["rules"]["min_raster_dpi_line_art"]["quote"] == "Quote a"
    assert out["rules"]["min_raster_dpi_line_art"]["qualifier"] == "min"
    same = _case("kind-same-floor-from-gte-and-interval-folds-once")
    assert same["rules"]["min_raster_dpi_line_art"]["value"] == 600 and same["confirm"] == []


@pytest.mark.parametrize(
    "name",
    [
        "kind-interval-with-open-lower-does-not-fold",
        "unconditional-interval-does-not-fold",
    ],
)
def test_intervals_outside_the_narrow_rule_are_not_a_minimum(name):
    """不含下界的开区间、以及**无条件**的区间（300–600）都不折，也和今天一样不进确认清单。"""
    assert _case(name) == EMPTY


@pytest.mark.parametrize(
    "name",
    [
        "kind-eq-is-not-a-minimum",
        "kind-with-image-origin-does-not-fold",
        "kind-with-condition-text-does-not-fold",
        "kind-outside-the-value-set-does-not-fold",
        "kind-with-an-unlisted-extra-key-does-not-fold",
        "kind-structured-condition-does-not-fold",
    ],
)
def test_kind_conditioned_facts_outside_the_rule_never_fold(name):
    out = _case(name)
    assert out["rules"] == {} and out["sources"] == {} and out["confirm"]


def test_kind_conflicting_floors_are_not_guessed_and_do_not_block_other_kinds():
    out = _case("kind-conflicting-values-not-guessed")
    assert [r["value"] for r in out["confirm"]] == [600, 1200]
    assert list(out["rules"]) == ["min_raster_dpi_photo"]
    mixed = _case("kind-conflict-between-gte-and-interval-lists-the-lower-bound")
    # 区间的确认行只露下界、比较写成 gte（原文条件下它就是按下限算的），引文照旧逐字
    assert [(r["relation"], r["value"]) for r in mixed["confirm"]] == [("gte", 600), ("gte", 1000)]
    assert mixed["rules"] == {}


def test_kind_floor_coexists_with_the_unconditional_floor_and_strength_gates_it():
    both = _case("kind-unconditional-floor-and-kind-floor-coexist")
    assert {k: v["value"] for k, v in both["rules"].items()} == {
        "min_raster_dpi": 300,
        "min_raster_dpi_line_art": 600,
    }
    gated = _case("kind-strength-gates-the-fold")
    # 举例 / 通常 / 允许都不折；分辨率的举例也不进确认（unspecified 2026-12-16 起折叠，见 test_unspecified_strength_folds）
    assert gated["rules"] == {} and gated["confirm"] == []


def test_kind_floors_pass_the_v1_validator_and_reach_the_preflight_per_kind():
    """折出的标量路径过目录校验、进覆盖（不带 min_raster_dpi），预检按图类判：
    用户确认的按该类下限报 raster-dpi；只是自动识别的只多一条建议级提示。"""
    from tavotto.engine import preflight, profiles

    out = _case("kind-gte-folds-into-scalar-path-per-kind")
    cat = {
        "schema": journals.SCHEMA,
        "catalog_rev": 1,
        "publishers": {"p": {"label": "P"}},
        "journals": {
            "j": {"label": "J", "publisher": "p", "sources": out["sources"], "rules": out["rules"]}
        },
    }
    journals.validate_catalog(cat)
    override = journals.journal_override("j", cat)
    assert override["min_raster_dpi_line_art"] == 600 and override["min_raster_dpi_photo"] == 300
    assert "min_raster_dpi" not in override
    profile = profiles.load("journal-base-v1", override)

    def spec(kind):
        panel = {
            "id": "p1",
            "name": "p1",
            "kind": "raster",
            "rect_mm": [0, 0, 80.0, 60.0],
            "scale": 1.0,
            "manifest": None,
            "px_w": 1600,  # 80 mm 宽 ≈ 508 dpi
            "missing": False,
            "stale": False,
            "render_error": None,
            "unapplied_overrides": 0,
            "hidden": False,
        }
        if kind is not None:
            panel["raster_kind"] = kind
        return {
            "page": {"w_mm": 80.0, "h_mm": 60.0, "margin_mm": 0.0},
            "panels": [panel],
            "texts": [],
            "objects": [
                {"id": "p1", "type": "panel", "rect_mm": [0, 0, 80.0, 60.0], "hidden": False}
            ],
        }

    def ids(kind):
        return {i["id"]: i for i in preflight.run(spec(kind), profile)}

    confirmed = ids({"status": "line_art", "basis": "user"})
    assert confirmed["raster-dpi"]["severity"] == "warn"
    assert confirmed["raster-dpi"]["detail"]["min_dpi"] == 600
    guessed = ids({"status": "line_art", "basis": "auto"})
    assert "raster-dpi" not in guessed
    assert guessed["raster-dpi-kind-hint"]["severity"] == "suggestion"
    assert "raster-dpi" not in ids(None) and "raster-dpi-kind-hint" not in ids(None)


def test_submission_check_lists_the_new_paths_as_unmapped_rows_without_error():
    """投稿核对的 v1 路径表这期不动：新路径照 `check: None` 的未映射行列出，不报错、不当成别的检查。"""
    from tavotto.engine import submissioncheck

    out = _case("kind-gte-folds-into-scalar-path-per-kind")
    cat = {
        "schema": journals.SCHEMA,
        "catalog_rev": 1,
        "publishers": {"p": {"label": "P"}},
        "journals": {
            "j": {"label": "J", "publisher": "p", "sources": out["sources"], "rules": out["rules"]}
        },
    }
    rows = submissioncheck._v1_rows("j", cat)
    kinds = [r for r in rows if r["origin"]["path"].startswith("min_raster_dpi_")]
    assert len(kinds) == 3 and all(r["check"] is None for r in kinds)


# ---- 维护者 2026-12-16「按你说的办」：没说语气的也折、按栏的宽度、字号区间的下界作建议 ----


@pytest.mark.parametrize(
    ("name", "path", "value"),
    [
        ("unspecified-strength-folds", "min_raster_dpi", 300),
        ("line-width-unspecified-folds", "min_line_width_pt", 2),
    ],
)
def test_unspecified_strength_folds(name, path, value):
    out = _case(name)
    assert {k: v["value"] for k, v in out["rules"].items()} == {path: value} and out[
        "confirm"
    ] == []
    assert out["rules"][path]["strength"] == "unspecified"  # 语气照原文记，界面不标成「建议」


def test_column_widths_fold_per_column_and_inches_become_mm():
    out = _case("column-width-folds-per-column")
    assert {k: (v["value"], v["qualifier"]) for k, v in out["rules"].items()} == {
        "widths_mm.single": (88.9, "exact"),
        "widths_mm.double": (181.9, "exact"),  # 7.16 in
    }


@pytest.mark.parametrize(
    "name",
    [
        "column-width-with-condition-text-confirms",
        "column-width-with-extra-condition-confirms",
        "column-width-one-half-does-not-fold",
        "column-width-max-does-not-fold",
    ],
)
def test_column_width_fold_is_narrow(name):
    out = _case(name)
    assert out["rules"] == {} and len(out["confirm"]) == 1


def test_column_fold_tolerates_structured_conditions_and_unit_spellings():
    assert _case("column-structured-condition-does-not-fold")["rules"] == {}
    same = _case("column-width-mm-and-in-same-width-fold-once")
    assert {k: v["value"] for k, v in same["rules"].items()} == {"widths_mm.double": 182}
    assert same["confirm"] == []


def test_centimetre_widths_fold_to_mm_and_are_listed_as_written():
    """不少刊只用厘米写图宽（2026-12-24）：按栏的换算成毫米、与同宽的 mm 是同一个值；没写栏的按原文列出。"""
    out = _case("column-width-cm-folds-to-mm")
    assert {k: v["value"] for k, v in out["rules"].items()} == {"widths_mm.double": 182}
    assert out["confirm"] == []
    listed = _case("width-cm-without-column-confirms")
    assert listed["rules"] == {}
    assert [(r["value"], r["unit"]) for r in listed["confirm"]] == [(8.5, "cm")]


def test_kind_floor_folds_unspecified_strength():
    out = _case("kind-unspecified-strength-folds")
    assert {k: v["value"] for k, v in out["rules"].items()} == {"min_raster_dpi_line_art": 600}


def test_font_interval_lower_bound_is_only_a_recommendation():
    out = _case("font-interval-lower-bound-is-a-recommendation")
    rule = out["rules"]["min_effective_font_size_pt"]
    assert (rule["value"], rule["qualifier"]) == (9, "recommended")
    for name in (
        "font-interval-with-condition-text-does-not-fold",
        "font-interval-open-lower-does-not-fold",
    ):
        assert _case(name)["rules"] == {}


def _override_of(out):
    cat = {
        "schema": journals.SCHEMA,
        "catalog_rev": 1,
        "publishers": {"v2": {"label": "v2"}},
        "journals": {
            "v2": {
                "label": "v2",
                "publisher": "v2",
                "sources": out["sources"],
                "rules": out["rules"],
            }
        },
    }
    journals.validate_catalog(cat)
    return journals.journal_override("v2", cat)


def test_new_folds_reach_the_override_as_warn_at_most_and_font_only_advises():
    """栏宽进 widths_mm（page-width 抬到 warn）、字号下界只成建议性提示（不进 min_effective_font_size_pt 判据）。
    最多 warn：不拦导出（只有 error 拦）。"""
    cols = _override_of(_case("column-width-folds-per-column"))
    assert cols["widths_mm"] == {"single": 88.9, "double": 181.9}
    assert cols["severity"]["page-width"] == "warn"
    font = _override_of(_case("font-interval-lower-bound-is-a-recommendation"))
    assert "min_effective_font_size_pt" not in font
    assert [(a["role"], a["value_pt"]) for a in font["advisories"]] == [("body_min", 9)]
    dpi = _override_of(_case("unspecified-strength-folds"))
    assert dpi["min_raster_dpi"] == 300 and "raster-dpi" not in dpi.get("severity", {})
    base = json.loads(
        (Path(appmod.__file__).parent / "profiles" / "publication.json").read_text(encoding="utf-8")
    )
    sev = base["profiles"][journals.BASE_PROFILE_ID]["severity"]  # 期刊一律叠在中性底上
    # 新折出的几项在底里的严重度都不拦导出（只有 error 拦）
    assert {
        sev[k]
        for k in ("raster-dpi", "page-width", "font-size-recommended", "line-width-below-min")
    } <= {
        "warn",
        "suggestion",
    }


def test_format_names_cover_exactly_what_the_app_can_export():
    from tavotto.engine import exportreq

    assert {fmt for fmt, _ in fold_mod._FORMAT_NAMES} == set(exportreq.FORMATS)
    assert fold_mod.format_names(["PostScript", "JPEG", "MS Office files", "AI"]) == []


def test_formats_never_enter_rules_and_unlisted_is_not_a_verdict():
    out = _case("formats-union-of-every-strength-that-lists")
    # permitted（也接受）算列出，example 不算；名单不折成预检规则
    assert out["formats"] == {"listed": ["pdf", "eps", "tiff"], "partial": [], "any": False}
    assert out["rules"] == {}


def test_formats_any_standard_type_counts_but_a_negated_sentence_does_not():
    assert _case("formats-any-standard-type")["formats"]["any"] is True
    assert _case("formats-negated-any-is-not-any")["formats"]["any"] is False


def test_submission_rows_carry_the_unconditional_formats_only():
    from tavotto.engine import submissioncheck

    cases = {c["id"]: c for c in VECTORS["cases"]}
    rows = submissioncheck._v2_rows(cases["formats-conditional-lists-are-partial"]["bundle"])
    assert [(r["check"], r["source_state"], r["formats"]) for r in rows] == [
        (None, "confirm", ["tiff"]),
        (None, "confirm", []),
    ]


def test_v1_format_rows_drop_qualified_entries():
    from tavotto.engine import submissioncheck

    value = {
        "preferred": ["TIFF", "EPS (vector, line art)"],
        "accepted": ["PDF", "TIFF（半色调图）"],
    }
    assert submissioncheck._v1_formats("info.formats_raw", value) == ["pdf", "tiff"]
    assert submissioncheck._v1_formats("info.color_mode", value) == []


# ---------- 成图最大高度（ADR 0218 第 4 期 height_max） ----------


def _rules(name):
    return {k: v["value"] for k, v in _case(name)["rules"].items()}


def test_height_caps_fold_in_millimetres():
    assert _rules("height-single-cap") == {"max_height_mm": 235}
    assert _rules("height-points-convert") == {"max_height_mm": 232.8}
    assert _rules("height-with-caption-text-folds") == {"max_height_mm": 225}
    assert _rules("height-small-and-large-format") == {
        "max_height_small_mm": 195,
        "max_height_large_mm": 234,
    }


def test_several_height_caps_take_the_largest_instead_of_asking():
    assert _rules("height-several-caps-take-the-largest") == {"max_height_mm": 240}


def test_heights_with_other_conditions_or_other_relations_never_fold():
    assert _rules("height-caption-or-format-with-other-limits-never-folds") == {}
    assert _rules("height-other-conditions-never-fold") == {}
    assert _rules("height-not-a-cap-never-folds") == {}


@pytest.mark.parametrize(
    ("name", "warned"), [("height-single-cap", True), ("height-advised-keeps-strength", False)]
)
def test_a_recommended_height_is_judged_but_stays_a_suggestion(name, warned):
    """原文写「必须」的抬到 warn；只是建议的照样判，等级留在 suggestion。"""
    folded = _case(name)
    catalog = {
        "schema": journals.SCHEMA,
        "catalog_rev": 1,
        "publishers": {"p": {"label": "P"}},
        "journals": {
            "j": {
                "label": "J",
                "publisher": "p",
                "sources": folded["sources"],
                "rules": {
                    path: {k: v for k, v in rule.items() if k != "fact_id"}
                    for path, rule in folded["rules"].items()
                },
            }
        },
    }
    override = journals.journal_override("j", catalog)
    assert "max_height_mm" in override
    assert override.get("severity", {}).get("page-height") == ("warn" if warned else None)


@pytest.mark.parametrize(
    ("quote", "expected"),
    [
        ("maximum height of 225 mm for figure and legend", True),
        ("The maximum depth for all graphics is 660 points including the caption", True),
        ("插图最大(包括图题和图注)不超过21.5 cm", True),
        ("The maximum height is 6 inches (15 cm).", False),
    ],
)
def test_caption_inclusive_height_is_recognised(quote, expected):
    assert fold_mod.height_includes_caption({"quote": quote}) is expected


@pytest.mark.parametrize(
    ("text", "only_caption"),
    [
        ("for figure and legend … final PDF version", True),
        ("including the caption", True),
        ("including Figure legends", True),
        ("最大(包括图题和图注)", True),
        ("For full-page figures, including captions", False),
        ("full-page graphic … including space for the figure caption", False),
        ("two columns … illustrations with their legends", False),
        ("maximum page length … must also accommodate the legend", False),
        ("not including captions", False),
        ("整页图(包括图题和图注)", False),
        ("For most journals", False),
    ],
)
def test_caption_condition_folds_only_without_any_other_limit(text, only_caption):
    fact = {
        "subject": "figure_height",
        "relation": "lte",
        "unit": "mm",
        "value": 225,
        "condition_text": text,
    }
    assert fold_mod._height_cap(fact) == (("max_height_mm", 225) if only_caption else None)


# ---------- 图文件最小宽度（ADR 0218 第 4 期 width_min） ----------


def test_width_floors_fold_in_millimetres():
    assert _rules("width-min-single-floor") == {"min_width_mm": 80}
    assert _rules("width-min-units-convert") == {"min_width_mm": 84}
    assert _rules("width-min-interval-lower") == {"min_width_mm": 80}
    assert _rules("width-min-sizes-take-the-smallest") == {"min_width_mm": 86.4}


@pytest.mark.parametrize(
    "name",
    [
        "width-min-pixels-never-fold",
        "width-min-conditions-never-fold",
        "width-min-wording-never-folds",
    ],
)
def test_pixel_conditional_and_alternative_widths_never_become_a_floor(name):
    assert _rules(name) == {}


@pytest.mark.parametrize(
    "quote",
    [
        "At least 80mm canvas size or 1800 pixels wide",
        "The width of figures must be 82 mm, 120–150 mm or 170 mm.",
        "图位宽以8 cm或12~16 cm为宜",
        "Figures should be minimum 5” wide, or 8” tall at 300 ppi",
        "5 inches wide or be at least 25 inches wide at 72 dpi",
        "Graphical abstract: at least 5 inches wide",
        "Vertical images should be at least 9 cm wide",
        "小图 45mm-70mm",
        "Digital photography files should be at least 107 mm wide",
    ],
)
def test_wording_that_is_not_a_file_floor_is_left_alone(quote):
    fact = {"subject": "width", "relation": "gte", "unit": "mm", "value": 90, "quote": quote}
    assert fold_mod.width_floor_mm(fact) is None


@pytest.mark.parametrize(
    "quote",
    [
        "Minimal size 30 mm",
        "Figures are created at a size between 80mm and 180mm in width and between 300dpi and 600dpi.",
        "Images in TIF or EPS, CMYK or grayscale, at least 5 inches wide, and at least 300 pixels per inch",
        "maximum 16 × 20 cm and minimum 8 cm wide",
        'no smaller than 3.33" / 8.5 cm / 20 picas and no larger than 7" / 17.5 cm',
        "图片宽度不宜小于5 cm，不宜超过17 cm",
        "4 cm≤图片宽度≤17 cm",
    ],
)
def test_ordinary_minimum_width_wording_still_folds(quote):
    fact = {"subject": "width", "relation": "gte", "unit": "mm", "value": 90, "quote": quote}
    assert fold_mod.width_floor_mm(fact) == 90


# ---------- 子图编号写法（ADR 0218 第 4 期 panel_label_style） ----------

#: 归一的结论由人读句子填写（不由实现生成）
LABEL_READINGS = json.loads(
    (Path(__file__).parent / "golden" / "panel_label_readings.json").read_text(encoding="utf-8")
)["cases"]


@pytest.mark.parametrize("case", LABEL_READINGS, ids=lambda c: c["id"])
def test_panel_label_readings(case):
    got = {}
    for sentence in fold_mod._label_sentences(case["sentence"]):
        got.update(fold_mod.panel_label_reading(sentence))
    assert got == case["expected"]


def _label_fact(fid, quote, strength="required", **extra):
    return {
        "id": fid,
        "origin": "journal",
        "subject": "figure_guidance_text",
        "relation": "text",
        "value": quote,
        "quote": quote,
        "strength": strength,
        "stage": "unknown",
        **extra,
    }


def _label_values(*facts):
    return {path: value for path, _, value in fold_mod.panel_label_rules(list(facts))}


CAPITALS = "Label each panel with capital letters."


def test_label_strength_picks_the_path_and_a_requirement_wins_over_advice():
    assert _label_values(_label_fact("a", CAPITALS)) == {"panel_label_case": "upper"}
    assert _label_values(_label_fact("a", CAPITALS, "recommended")) == {
        "panel_label_case_advised": "upper"
    }
    assert _label_values(
        _label_fact("a", CAPITALS, "recommended"), _label_fact("b", CAPITALS, "unspecified")
    ) == {"panel_label_case": "upper"}
    assert _label_values(
        _label_fact("a", "We recommend that panels be labelled with capital letters.")
    ) == {"panel_label_case_advised": "upper"}


@pytest.mark.parametrize("strength", ["permitted", "example", "typical"])
def test_label_wording_that_is_not_a_requirement_is_ignored(strength):
    assert _label_values(_label_fact("a", CAPITALS, strength)) == {}


def test_two_different_label_cases_drop_only_that_item():
    assert _label_values(
        _label_fact("a", CAPITALS),
        _label_fact("b", "Panels must be labelled with lowercase bold letters."),
    ) == {"panel_label_bold": True}


@pytest.mark.parametrize(
    "extra",
    [
        {"condition_text": "figures of 3 or more panels"},
        {"condition_text": "lettering in figures (axes, conditions)"},
        {"condition_text": "except for panel labels"},
        {"condition_text": "panels in graphical abstracts"},
        {"condition_text": "补充材料中的分图"},
        {"conditions": {"text_role": "panel labels in supplementary videos"}},
        {"conditions": {"artifact_type": "graphical abstract"}},
        {"conditions": {"column": "double"}},
    ],
)
def test_conditional_label_wording_is_not_judged(extra):
    assert _label_values(_label_fact("a", CAPITALS, **extra)) == {}


@pytest.mark.parametrize(
    "extra",
    [
        {"condition_text": "multi-part figures"},
        {"condition_text": "Figures divided into parts"},
        {"condition_text": "图中包含分图时"},
        {"conditions": {"text_role": "panel_label"}},
        {"conditions": {"artifact_type": "Composite figures"}},
    ],
)
def test_conditions_that_only_name_the_panels_still_count(extra):
    assert _label_values(_label_fact("a", CAPITALS, **extra)) == {"panel_label_case": "upper"}


@pytest.mark.parametrize(
    "quote",
    [
        "Composite figures must be submitted as separate panels without embedded labels.",
        "Panels should not be labelled within the figure file.",
        "Figure parts should not have figure numbers or letters embedded in the photographs.",
    ],
)
def test_a_journal_that_wants_no_embedded_labels_is_not_judged_at_all(quote):
    assert _label_values(_label_fact("a", CAPITALS), _label_fact("b", quote)) == {}


@pytest.mark.parametrize(
    "text",
    ["A&" + " &" * 20_000, "a" + "." * 40_000, "a" + " , " * 15_000, "a" + " and" * 15_000],
    ids=["ampersands", "dots", "commas", "ands"],
)
def test_a_hostile_label_list_is_read_in_linear_time(text):
    """期刊原文是外部数据：列举的分隔符重复很多次也要很快读完（CodeQL py/redos，#3593）。"""
    started = time.process_time()  # CPU 时间：机器忙时不误红
    assert fold_mod._LABEL_LIST.search(text) is None
    assert time.process_time() - started < 2


@pytest.mark.parametrize(
    "text,labels",
    [
        ("(a), (b), (c)", ("a", "b")),
        ("A, B, C", ("A", "B")),
        ("a and b", ("a", "b")),
        ("a, and b", ("a", "b")),
        ("(a) (b)", ("a", "b")),
        ("a…b", ("a", "b")),
        ("a...b", ("a", "b")),
        ("[A] & [B]", ("A", "B")),
        ("a b", None),
        ("ab", None),
        ("a and or b", None),
    ],
)
def test_label_list_separators(text, labels):
    match = fold_mod._LABEL_LIST.search(text)
    assert (match and match.groups()) == labels
