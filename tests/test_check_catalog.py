"""期刊规范检查项清单（ADR 0218 第 1 期）：一份定义、两边生成，取值与之前手写的逐字相同。

- 生成物（`engine/check_catalog.py`、`web/src/lib/checkCatalog.ts`）必须等于 yaml 当前内容；
- 锁文件挡住没带 ADR 修订号的破坏性改动（删项、改单位、收窄值集）；
- v2 折叠用的常量与第 1 期之前手写的值逐字相同（第 2 期起改动它们是判据改动）。
"""

import ast
import importlib.util
import json
import sys
from pathlib import Path

import pytest

from tavotto.engine import check_catalog, journalfacts_fold as fold

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "gen_check_catalog", ROOT / "scripts" / "gen_check_catalog.py"
)
gen = importlib.util.module_from_spec(_spec)
sys.modules["gen_check_catalog"] = gen
_spec.loader.exec_module(gen)


def test_generated_files_and_lock_match_the_yaml():
    assert gen.main([]) == 0, (
        "跑 python scripts/gen_check_catalog.py --write（形状变了再加 --accept-breaking）"
    )


def test_runtime_module_is_plain_literals_without_yaml_or_linkml():
    tree = ast.parse((ROOT / "src/tavotto/engine/check_catalog.py").read_text(encoding="utf-8"))
    imports = [n for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))]
    assert [getattr(n, "module", None) for n in imports] == ["__future__"]


#: 折叠常量的现行值（第 1 期从手写值逐字搬来，之后每改一处都是判据改动、要维护者对那个 PR 当面点头）。
BEFORE = {
    # unspecified 由维护者 2026-12-16「按你说的办」加入（IEEE「>300 dpi」这类没说语气的规定也进预检）
    "PRESCRIPTIVE": ("required", "recommended", "preferred", "unspecified"),
    "LISTABLE": ("required", "recommended", "preferred", "unspecified"),
    "EXTRA_LISTABLE": {"font_family": ("example", "typical"), "font_size": ("example", "typical")},
    "FONT_FAMILY_FOLD_STRENGTHS": ("required", "recommended"),
    "FOLDABLE": {
        ("raster_dpi", "gte", "dpi"): ("min_raster_dpi", "min"),
        ("min_line_width", "gte", "pt"): ("min_line_width_pt", "min"),
        ("font_family", "in", None): ("font_family.latin_accepted", "exact"),
    },
    # 宽度三项 2026-12-24 补 cm（1788 本候选刊里 187 本用厘米写宽度）
    "CONFIRM_UNITS": {
        "raster_dpi": ("dpi",),
        "min_line_width": ("pt",),
        "width": ("mm", "cm", "in"),
        "figure_piece_width": ("mm", "cm", "in"),
        "figure_size_max": ("mm", "cm", "in"),
        "font_size": ("pt",),
    },
    "CONFIRM_RELATIONS": ("gte", "lte", "eq"),
    "CONFIRM_LISTS": ("color_mode", "file_format", "font_family"),
    "_STAGE": {
        "unknown": "any",
        "any": "any",
        "submission": "submission",
        # 第 2 期第一个判据改动（维护者 2026-11-30）：revision / accepted 并入 production
        "revision": "production",
        "accepted": "production",
        "production": "production",
    },
}


@pytest.mark.parametrize("name", sorted(BEFORE))
def test_fold_constants_are_unchanged_by_moving_them_into_the_catalog(name):
    now = getattr(fold, name)
    assert now == BEFORE[name] and type(now) is type(BEFORE[name])
    if isinstance(
        now, dict
    ):  # 键序也不变（CONFIRM_UNITS 的顺序影响不了结果，但「逐字相同」就是逐字）
        assert list(now) == list(BEFORE[name])


def test_catalog_shape_matches_adr_0218():
    items = check_catalog.CHECK_ITEMS
    tiers = {t: sorted(k for k, v in items.items() if v["tier"] == t) for t in "ABC"}
    assert len(items) == 19
    assert tiers["A"] == sorted(
        [
            "width_final",
            "font_size_min",
            "font_size_max",
            "raster_dpi_min",
            "line_width_min",
            "font_family",
        ]
    )
    assert len(tiers["B"]) == 7 and len(tiers["C"]) == 6
    assert items["width_final"]["relations"] == ("eq", "lte", "interval")  # 1.5 栏允许区间
    assert check_catalog.VALUE_SETS["text_role"] == ("panel_label", "other_text", "script")
    assert check_catalog.VALUE_SET_BINDING["article_type"] == "extensible"
    assert all(
        b == "required" for k, b in check_catalog.VALUE_SET_BINDING.items() if k != "article_type"
    )
    # 阶段：v1 三档；v2 的六种阶段都有归处（revision / accepted 并入 production，ADR 0218 §三）
    assert check_catalog.VALUE_SETS["stage"] == ("any", "submission", "production")
    assert check_catalog.V2_STAGE["accepted"] == check_catalog.V2_STAGE["revision"] == "production"
    for path, item in check_catalog.V2_FOLDABLE_CHECK_ITEM.items():
        folded = (
            {p for p, _ in check_catalog.V2_FOLDABLE.values()}
            | set(check_catalog.V2_KIND_FOLD_PATHS.values())
            | set(check_catalog.V2_COLUMN_FOLD_PATHS.values())
            | {check_catalog.V2_FONT_INTERVAL_TARGET[0]}
            | {check_catalog.V2_HEIGHT_FOLD_PATH, *check_catalog.V2_HEIGHT_FOLD_PATHS.values()}
            | {p for v in check_catalog.V2_PANEL_LABEL_PATHS.values() for p in v.values()}
            | {check_catalog.V2_WIDTH_MIN_FOLD_PATH}
        )
        assert item in items and path in folded


def _model():
    return gen.model(gen.load())


def test_breaking_changes_are_detected():
    old = gen.lock_of(_model())
    m = _model()
    del m["items"]["text_only"]
    m["items"]["width_final"]["unit"] = "in"
    m["items"]["width_final"]["input_units"] = ["mm"]
    m["value_sets"]["column"]["values"] = ["single", "double"]
    m["value_sets"]["article_type"]["binding"] = "required"
    found = gen.breaking_changes(old, gen.lock_of(m))
    assert len(found) == 5, found


def test_additions_are_not_breaking():
    old = gen.lock_of(_model())
    m = _model()
    m["items"]["new_item"] = {"unit": "none", "input_units": []}
    m["value_sets"]["image_kind"]["values"] = [*m["value_sets"]["image_kind"]["values"], "x"]
    m["items"]["width_final"]["input_units"] = [*m["items"]["width_final"]["input_units"], "px"]
    assert gen.breaking_changes(old, gen.lock_of(m)) == []


def test_breaking_change_without_a_new_adr_revision_is_refused(tmp_path, monkeypatch):
    schema = gen.load()
    del schema["enums"]["CheckItem"]["permissible_values"]["text_only"]
    monkeypatch.setattr(gen, "load", lambda path=gen.SRC: schema)
    assert gen.main([]) == 1
    lock_before = gen.LOCK.read_text(encoding="utf-8")
    monkeypatch.setattr(gen, "PY_OUT", tmp_path / "c.py")
    monkeypatch.setattr(gen, "TS_OUT", tmp_path / "c.ts")
    assert (
        gen.main(["--write", "--accept-breaking"]) == 1
    )  # 带 --accept-breaking 也不收：要先改 adr_revision
    assert gen.LOCK.read_text(encoding="utf-8") == lock_before


@pytest.mark.parametrize(
    "mutate, needle",
    [
        (
            lambda s: s["enums"]["CheckItem"]["permissible_values"]["width_final"][
                "annotations"
            ].update(tier="D"),
            "tier",
        ),
        (
            lambda s: s["enums"]["CheckItem"]["permissible_values"]["width_final"][
                "annotations"
            ].update(dimensions="nope"),
            "dimensions",
        ),
        (
            lambda s: s["annotations"]["engine_v2_binding"]["foldable"]["min_raster_dpi"].update(
                check_item="nope"
            ),
            "check_item",
        ),
        (
            lambda s: s["annotations"]["engine_v2_binding"]["stage"].update(accepted="final"),
            "stage",
        ),
        (lambda s: s["enums"]["Column"]["annotations"].update(binding="preferred"), "binding"),
    ],
)
def test_malformed_definitions_are_rejected(mutate, needle):
    schema = gen.load()
    mutate(schema)
    with pytest.raises(gen.CatalogError, match=needle):
        gen.model(schema)


def test_lock_file_is_json_with_the_current_revision():
    lock = json.loads(gen.LOCK.read_text(encoding="utf-8"))
    assert lock["adr_revision"] == check_catalog.ADR_REVISION
