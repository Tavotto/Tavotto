"""推荐配色目录（ADR 0210）的结构、许可分档与排除开关的看护。

主语：`src/tavotto/profiles/palettes.json` / `palettes_copyleft.json` 这两份**文件本身**（前端整份 import 的也是它们），
以及 `engine/palettes.catalog()` 在「收 / 不收 GPL 色板」两档下给出的方案集合。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from tavotto.engine import colorscale, palettes as pal

ROOT = Path(__file__).resolve().parents[1]


def _raw(name: str) -> dict:
    return json.loads((pal.PROFILES_DIR / name).read_text(encoding="utf-8"))


def _lin(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _contrast_on_white(h: str) -> float:
    r, g, b = (int(h[i : i + 2], 16) / 255 for i in (1, 3, 5))
    return 1.05 / (0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b) + 0.05)


def test_both_files_validate_and_ids_are_disjoint():
    pal._clear_cache()
    permissive, copyleft = pal._load()
    assert len(permissive["palettes"]) >= 20
    assert {p["source"] for p in copyleft["palettes"]} == {"ggsci"}


def test_permissive_file_holds_no_copyleft_licence():
    doc = _raw(pal.PERMISSIVE_FILE)
    licences = {s["license"] for s in doc["sources"].values()}
    assert licences <= pal.PERMISSIVE_LICENSES
    assert not licences & pal.COPYLEFT_LICENSES
    assert not doc.get("copyleft")


def test_copyleft_file_is_marked_and_only_copyleft():
    doc = _raw(pal.COPYLEFT_FILE)
    assert doc["copyleft"] is True
    assert {s["license"] for s in doc["sources"].values()} <= pal.COPYLEFT_LICENSES


def test_catalog_without_copyleft_has_no_gpl_entry():
    full = pal.catalog(include_copyleft=True)
    lean = pal.catalog(include_copyleft=False)
    assert any(p["copyleft"] for p in full["palettes"])
    assert not any(p["copyleft"] for p in lean["palettes"])
    assert all(p["license"] in pal.PERMISSIVE_LICENSES for p in lean["palettes"])
    assert "ggsci" not in lean["sources"]
    assert pal.palette("ggsci.npg", include_copyleft=False) is None
    assert pal.palette("ggsci.npg", include_copyleft=True)["colors"][0] == "#E64B35"


def test_env_switch_drops_copyleft(monkeypatch):
    monkeypatch.setenv(pal.NO_COPYLEFT_ENV, "1")
    assert not pal.copyleft_enabled()
    assert not any(p["copyleft"] for p in pal.catalog()["palettes"])
    monkeypatch.delenv(pal.NO_COPYLEFT_ENV)
    assert any(p["copyleft"] for p in pal.catalog()["palettes"])


def test_excluding_copyleft_never_reads_that_file(monkeypatch, tmp_path):
    """发行版可以整个删掉 GPL 文件：排除时只读宽松那份，开关 / 显式 False 都行；要它时才报缺。"""
    (tmp_path / pal.PERMISSIVE_FILE).write_text(
        (pal.PROFILES_DIR / pal.PERMISSIVE_FILE).read_text(encoding="utf-8"), encoding="utf-8"
    )
    monkeypatch.setattr(pal, "palettes_path", lambda name: tmp_path / name)
    pal._clear_cache()
    try:
        lean = pal.catalog(include_copyleft=False)
        assert lean["palettes"] and not any(p["copyleft"] for p in lean["palettes"])
        monkeypatch.setenv(pal.NO_COPYLEFT_ENV, "1")
        assert pal.catalog() == lean
        with pytest.raises(pal.PaletteCatalogError, match=pal.COPYLEFT_FILE):
            pal.catalog(include_copyleft=True)
    finally:
        pal._clear_cache()


def test_catalog_returns_fresh_objects():
    a = pal.catalog(include_copyleft=False)
    a["palettes"][0]["colors"].append("#000001")
    b = pal.catalog(include_copyleft=False)
    assert "#000001" not in b["palettes"][0]["colors"]


def test_crameri_entries_are_legible_on_white():
    """Crameri S 系列里混着很浅的颜色；目录只收对白底 ≥ 3:1 的（细线、小点也看得见）。"""
    doc = _raw(pal.PERMISSIVE_FILE)
    crameri = [p for p in doc["palettes"] if p["source"] == "crameri"]
    assert {"crameri.batlowS", "crameri.davosS", "crameri.hawaiiS", "crameri.lipariS"} <= {
        p["id"] for p in crameri
    }
    for p in crameri:
        low = [c for c in p["colors"] if _contrast_on_white(c) < 3.0]
        assert not low, (p["id"], low)


def test_every_source_has_its_notice():
    """每个来源都在 THIRD_PARTY_NOTICES.md 有一节；Apache-2.0 的 ColorBrewer 还得带上致谢句原文。"""
    notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    full = pal.catalog(include_copyleft=True)
    for sid, src in full["sources"].items():
        assert src["url"] in notices, sid
    assert full["sources"]["colorbrewer"]["attribution"] in notices
    assert "Copyright (c) 2020 Fabio Crameri" in notices
    assert full["sources"]["crameri"]["doi"] in notices


@pytest.mark.parametrize(
    ("mutate", "needle"),
    [
        (lambda d: d["sources"]["crameri"].__setitem__("license", "GPL-3.0-or-later"), "许可"),
        (lambda d: d["palettes"].append(copy.deepcopy(d["palettes"][0])), "重复"),
        (lambda d: d["palettes"][0]["colors"].__setitem__(0, "red"), "非法色值"),
        (lambda d: d["palettes"][0].__setitem__("kind", "sequential"), "kind"),
        (lambda d: d["palettes"][0].__setitem__("source", "nowhere"), "没登记"),
        (lambda d: d["palettes"][0].__setitem__("colors", ["#000000", "#FFFFFF"]), "少于"),
        (lambda d: d.__setitem__("copyleft", True), "copyleft"),
    ],
)
def test_validate_rejects(mutate, needle):
    """反证：判据真的会拒，而不是恒过。"""
    doc = _raw(pal.PERMISSIVE_FILE)
    mutate(doc)
    with pytest.raises(pal.PaletteCatalogError, match=needle):
        pal.validate(doc, copyleft=False)


def test_gpl_palette_rejected_from_permissive_file():
    """把一套 ggsci 方案原样搬进宽松那份：来源的许可就过不了。"""
    doc = _raw(pal.PERMISSIVE_FILE)
    gpl = _raw(pal.COPYLEFT_FILE)
    doc["sources"]["ggsci"] = gpl["sources"]["ggsci"]
    doc["palettes"].append(gpl["palettes"][0])
    with pytest.raises(pal.PaletteCatalogError, match="ggsci"):
        pal.validate(doc, copyleft=False)


# ---------------------------------------------------------------- 数值配色
def test_colormaps_cover_the_three_kinds_and_stay_out_of_the_categorical_list():
    maps = pal.colormaps()
    assert {m["kind"] for m in maps} == pal.COLORMAP_KINDS
    assert all(m["license"] in pal.PERMISSIVE_LICENSES for m in maps)
    ids = {m["id"] for m in maps}
    assert "crameri.batlow" in ids and len(ids) == len(maps)
    assert not ids & {p["id"] for p in pal.catalog(include_copyleft=True)["palettes"]}


def test_every_catalog_colormap_is_a_writable_definition():
    """目录里的每一条原样就是写得进图里的定义；名字不与内置色图撞（撞了界面上分不清是哪一张）。"""
    for m in pal.colormaps():
        d = colorscale.cmap_definition({"name": m["name"], "stops": m["stops"]})
        assert d["discrete"] is False
        assert m["name"] not in colorscale.CMAPS, m["id"]


def test_cyclic_colormaps_close_and_others_do_not():
    for m in pal.colormaps():
        a, b = m["stops"][0], m["stops"][-1]
        gap = max(abs(int(a[i : i + 2], 16) - int(b[i : i + 2], 16)) for i in (1, 3, 5))
        assert (gap <= 8) is (m["kind"] == "cyclic"), (m["id"], gap)


@pytest.mark.parametrize(
    ("mutate", "needle"),
    [
        (lambda m: m.__setitem__("kind", "categorical"), "kind"),
        (lambda m: m.__setitem__("source", "nowhere"), "没登记"),
        (lambda m: m.__setitem__("stops", ["#000000"]), "colours"),
        (lambda m: m.__setitem__("stops", ["#000000", "red"]), "#rrggbb"),
        (lambda m: m.__setitem__("name", ""), "name"),
        (lambda m: m.__setitem__("id", "okabe-ito"), "重复"),
    ],
)
def test_validate_rejects_bad_colormaps(mutate, needle):
    doc = _raw(pal.PERMISSIVE_FILE)
    mutate(doc["colormaps"][0])
    with pytest.raises(pal.PaletteCatalogError, match=needle):
        pal.validate(doc, copyleft=False)
