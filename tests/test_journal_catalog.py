"""内置期刊标准库（ADR 0155）：数据结构、双侧同源、每条校验各自的失败码。

向量里的期刊是**测试夹具**（fx-*，example.invalid），不是真实期刊；真实
随包的 `journals.json` 是 PR 3 的种子（几十本头部期刊 + 出版社通用标准），这里证明它合法、没有夹具 / 假期刊、结构随包分发。
"""

from __future__ import annotations

import copy
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

from tavotto.engine import journals, profiles

ROOT = Path(__file__).resolve().parent.parent
VECTORS = json.loads((ROOT / "tests" / "golden" / "journal_vectors.json").read_text("utf-8"))
sys.path.insert(0, str(ROOT / "scripts"))
import gen_journal_vectors as gen  # noqa: E402


def _fixture() -> dict:
    return copy.deepcopy(VECTORS["catalog"])


def _code_of(catalog: dict) -> str:
    with pytest.raises(journals.JournalCatalogError) as exc:
        journals.validate_catalog(catalog)
    return exc.value.code


# ------------------------------ 随包分发 / 空库 ------------------------------
def test_shipped_catalog_is_valid_and_sits_next_to_publication_json():
    assert journals.journals_path().parent == profiles.profiles_path().parent
    assert journals.journals_path().name == journals.JOURNALS_FILE
    doc = journals.load_catalog()
    assert doc["schema"] == 1
    # PR 3：几十本头部期刊 + 出版社通用标准的种子（完整目录走服务端，不进仓库，ADR 0155 §4b）
    assert 30 <= len(doc["journals"]) <= 100
    assert len(journals.list_journals()) == len(doc["journals"])


def test_shipped_seed_has_no_fixture_or_fake_journals():
    """夹具期刊只许在 golden 向量里；PR 1 复审遗留的 7 本 `-sample` 假期刊不得回来。"""
    doc = journals.load_catalog()
    bad = [j for j in doc["journals"] if j.startswith("fx-") or j.endswith("-sample")]
    assert bad == []
    assert "example.invalid" not in json.dumps(doc)


def test_every_shipped_journal_folds_into_a_checkable_profile():
    doc = journals.load_catalog()
    for jid in doc["journals"]:
        prof = journals.journal_profile(jid)
        assert prof["profile_id"] == journals.BASE_PROFILE_ID
        journals.journal_override(jid)
        journals.journal_sources(jid)


def test_shipped_seed_keeps_the_agreed_special_rulings():
    """用户裁决的几条在种子里必须成立（Elsevier 建议级字号、科学通报字高按字号计、Nature 栏位）。"""
    # Elsevier：7 pt 是正文最小（建议级），6 pt 是上下标最小（只进提示、不进字号判据）
    elsevier = journals.journal_sources("chemical-engineering-journal")
    assert elsevier["min_effective_font_size_pt"]["affects"] == "advice"
    assert elsevier["min_script_font_size_pt"]["value"] == 6
    adv = journals.journal_override("chemical-engineering-journal")["advisories"]
    assert {(a["role"], a["value_pt"]) for a in adv} == {("body_min", 7), ("script_min", 6)}
    assert "min_effective_font_size_pt" not in journals.journal_override(
        "chemical-engineering-journal"
    )
    # 科学通报「字高 7 pt」按字号计，原话保留
    kt = journals.journal_sources("kexue-tongbao")["min_effective_font_size_pt"]
    assert kt["value"] == 7 and kt["derivation"] == "字高按字号计" and "字高" in kt["quote"]
    # 用户裁决恢复（覆盖 Codex 驳回）：Science 用自家栏名「2 栏 121 mm / 3 栏 184 mm」，栏位限定词按原文 usually 是 typical
    sci = {
        c["label"]["en"]: (c["width_mm"], c["qualifier"])
        for c in journals.journal_profile("science")["page_columns"]
    }
    assert sci["2 columns"] == (121, "typical") and sci["3 columns"] == (184, "typical")
    # Elsevier 的栏位表在出版社上，系内期刊都继承到：单栏 90 / 1.5 栏 140 / 双栏 190（exact），摘录是原文里连续的一段
    for jid in ("chemical-engineering-journal", "water-research", "acta-materialia"):
        ec = {
            c["label"]["en"]: c["width_mm"] for c in journals.journal_profile(jid)["page_columns"]
        }
        assert ec == {"Single column": 90, "1.5 column": 140, "Double column": 190}
    quote = journals.journal_sources("chemical-engineering-journal")["page_columns"]["quote"]
    assert quote.startswith("Single column 90 mm") and quote.endswith("190 mm")
    # Nature 自己的栏位表：89 / 183 mm 都是 exact，页宽判据读得到
    cols = {
        c["label"]["en"]: c["width_mm"] for c in journals.journal_profile("nature")["page_columns"]
    }
    assert cols == {"single column": 89, "double column": 183}


def test_bundled_snapshots_are_served_by_the_existing_assets_route(tmp_path, monkeypatch):
    """快照图的资产根是 `/assets/journal-catalog/`：走既有的 `/assets/<path>`（公开前缀、不可变缓存），
    不另开路由、不动 `security._PUBLIC_PREFIXES`。前端常量与随包目录必须是同一个位置。"""
    from tavotto import app as m

    ts = (ROOT / "web" / "src" / "store" / "journalCatalogStore.ts").read_text(encoding="utf-8")
    assert "BUNDLED_ASSET_BASE = '/assets/journal-catalog/'" in ts
    snap = next(
        (ROOT / "web" / "public" / "assets" / "journal-catalog" / "snapshots").glob("*.webp")
    )
    dest = tmp_path / "assets" / "journal-catalog" / "snapshots"
    dest.mkdir(parents=True)
    (dest / snap.name).write_bytes(snap.read_bytes())
    monkeypatch.setattr(m, "WEB_DIST", tmp_path)
    m.app.config["TESTING"] = True
    r = m.app.test_client().get(f"/assets/journal-catalog/snapshots/{snap.name}")
    assert r.status_code == 200
    assert r.mimetype == "image/webp"
    assert "immutable" in r.headers.get("Cache-Control", "")
    assert r.data == snap.read_bytes()


def test_shipped_snapshots_are_bundled_and_content_addressed():
    import hashlib

    doc = journals.load_catalog()
    snap_dir = ROOT / "web" / "public" / "assets" / "journal-catalog" / "snapshots"
    used: set[str] = set()
    for owner in [*doc["publishers"].values(), *doc["journals"].values()]:
        for rule in (owner.get("rules") or {}).values():
            if "snapshot" in rule:
                used.add(rule["snapshot"]["file"])
    assert used, "种子里应当有带快照的出处"
    for f in used:
        data = (snap_dir / Path(f).name).read_bytes()
        assert data[:4] == b"RIFF" and data[8:12] == b"WEBP"
        assert f == f"snapshots/{hashlib.sha256(data).hexdigest()}.webp"
    assert {p.name for p in snap_dir.glob("*.webp")} == {
        Path(f).name for f in used
    }  # 没有无人引用的快照


def test_shipped_catalog_is_not_gitignored():
    out = subprocess.run(
        ["git", "check-ignore", "-q", "src/tavotto/profiles/journals.json"],
        cwd=ROOT,
        capture_output=True,
    )
    assert out.returncode == 1  # 1 = 没被忽略


def test_typescript_reads_the_same_file():
    for cfg in ("vite.config.ts", "vitest.config.ts", "vite.mcp.config.ts"):
        text = (ROOT / "web" / cfg).read_text(encoding="utf-8")
        assert "'@journals'" in text, f"{cfg} 没配 @journals 别名"
        assert "../src/tavotto/profiles/journals.json" in text, f"{cfg} 的 @journals 指错了文件"
    tsconfig = (ROOT / "web" / "tsconfig.app.json").read_text(encoding="utf-8")
    assert '"@journals": ["../src/tavotto/profiles/journals.json"]' in tsconfig


def test_error_code_sets_match_typescript():
    ts = (ROOT / "web" / "src" / "lib" / "journals.ts").read_text(encoding="utf-8")
    block = ts[ts.index("JOURNAL_ERROR_CODES = [") :].split("] as const")[0]
    assert tuple(re.findall(r"'(journal_\w+)'", block)) == journals.ERROR_CODES


# ------------------------------ journal-base-v1 ------------------------------
def test_base_profile_is_neutral_and_hidden_from_the_spec_list():
    base = profiles.load(journals.BASE_PROFILE_ID)
    assert base["allowed_aspect_ratios"] == []
    assert base["font_family"]["latin"] == "" and base["font_family"]["latin_accepted"] == []
    assert base["cjk_fallback"]["required"] is False
    assert base["min_effective_font_size_pt"] == 0 and base["absolute_min_font_size_pt"] == 0
    assert base["line_widths_pt"] == [] and base["text_weight_policy"] == {}
    assert base["axis_policy"]["tick_direction"] is None and base["legend_policy"]["frame"] is None
    # 栏宽没规定就是 null，不放占位数字冒充事实
    assert base["widths_mm"]["single"] is None and base["widths_mm"]["double"] is None
    assert base["severity"]["page-width"] == "suggestion"
    # severity 表补齐全部检查 id（默认 warn = DEFAULT_SEVERITY，行为不变），期刊才能对每个检查写规则
    lab = profiles.load("lab-publication-v1")
    assert set(lab["severity"]) <= set(base["severity"])
    for check in set(base["severity"]) - set(
        k for k, v in base["severity"].items() if v == "suggestion"
    ):
        assert base["severity"][check] in ("warn", "error")
    assert base["severity"]["raster-dpi"] == profiles.DEFAULT_SEVERITY
    assert base["severity"]["element-outside-figure"] == "error"
    # 不在规范下拉里，但 load() 取得到（期刊覆盖要叠在它上面）
    assert base.get("listed") is False
    assert journals.BASE_PROFILE_ID not in [p["profile_id"] for p in profiles.list_profiles()]
    assert profiles.list_profiles()[0]["profile_id"] == profiles.default_profile_id()


# ------------------------------ golden 向量 ------------------------------
def test_vector_file_is_what_the_generator_writes():
    assert gen.build() == VECTORS
    assert gen.fixture_catalog() == VECTORS["catalog"]


def test_list_vector():
    assert journals.list_journals(_fixture()) == VECTORS["list"]


@pytest.mark.parametrize("case", VECTORS["cases"], ids=lambda c: c["journal_id"])
def test_fold_vectors(case):
    cat = _fixture()
    jid = case["journal_id"]
    assert journals.journal_override(jid, cat) == case["override"]
    assert journals.journal_sources(jid, cat) == case["sources"]
    merged = journals.journal_profile(jid, cat)
    for path, want in case["merged_fields"].items():
        node = merged
        for part in path.split("."):
            node = node[part]
        assert node == want


@pytest.mark.parametrize("case", VECTORS["invalid"], ids=lambda c: c["name"])
def test_invalid_vectors_fail_with_their_own_code(case):
    assert _code_of(gen.apply_ops(_fixture(), case["ops"])) == case["code"]


def test_every_validation_code_has_a_failing_vector():
    covered = {c["code"] for c in VECTORS["invalid"]}
    assert covered == set(journals.ERROR_CODES) - {"journal_unknown"}


def test_unknown_journal_id():
    for fn in (journals.journal_override, journals.journal_sources, journals.journal_profile):
        with pytest.raises(journals.JournalCatalogError) as exc:
            fn("nope", _fixture())
        assert exc.value.code == VECTORS["unknown_journal_code"]


# ------------------------------ 折叠语义 ------------------------------
def test_journal_rules_override_publisher_rules_and_inherit_the_rest():
    cat = _fixture()
    over = journals.journal_override("fx-beta", cat)
    assert over["widths_mm"] == {"single": 85, "double": 180}  # double 被期刊改写，single 继承
    src = journals.journal_sources("fx-beta", cat)
    dbl = src["widths_mm.double"]
    assert (dbl["rule_scope"], dbl["source_scope"]) == ("journal", "journal")
    assert dbl["overrides"]["value"] == 175 and dbl["overrides"]["rule_scope"] == "publisher"
    assert src["widths_mm.single"]["rule_scope"] == "publisher"
    assert src["widths_mm.single"]["overrides"] is None
    alpha = journals.journal_sources("fx-alpha", cat)["widths_mm.double"]
    assert (alpha["rule_scope"], alpha["source_scope"]) == ("publisher", "publisher")


def test_rule_scope_and_source_scope_are_different_things():
    """期刊自己的规则引用出版社的出处：值是期刊声明的，出处挂在出版社上。"""
    font = journals.journal_sources("fx-beta", _fixture())["min_effective_font_size_pt"]
    assert (font["rule_scope"], font["source_scope"]) == ("journal", "publisher")
    assert font["coverage"] == "publisher_general" and font["qualifier"] == "min"


def test_single_journal_sample_source_cannot_back_publisher_rules():
    cat = _fixture()
    sources = journals.journal_sources("fx-beta", cat)
    assert sources["widths_mm.double"]["coverage"] == "single_journal_sample"
    cat["publishers"]["fx-press"]["sources"]["s1"]["coverage"] = "single_journal_sample"
    assert _code_of(cat) == "journal_source_coverage"


def test_info_rules_are_shown_but_never_folded_into_the_override():
    cat = _fixture()
    over = journals.journal_override("fx-beta", cat)
    assert "info" not in over and "max_height_mm" not in over
    src = journals.journal_sources("fx-beta", cat)
    assert src["info.max_height_mm"]["affects"] == "info"
    assert src["info.one_half_mm"]["value_alt"] == 136
    assert src["widths_mm.single"]["affects"] == "preflight"
    mark = src["info.max_height_mm"]
    assert mark["mark"] in mark["quote"] and mark["derivation"]


def test_only_exact_or_direction_matching_rules_fold_into_the_override():
    """typical / recommended / 方向不符的 min、max 只留在出处里（affects=info），不进预检。"""
    cat = _fixture()
    over = journals.journal_override("fx-zeta", cat)
    assert over["legend_policy"] == {"max_font_size_pt": 9}  # max 配上限字段：折
    assert over["min_raster_dpi"] == 450  # exact：折（盖过出版社的 600）
    for gone in ("min_effective_font_size_pt", "max_font_size_pt", "font_family"):
        assert gone not in over, gone
    src = journals.journal_sources("fx-zeta", cat)
    assert src["min_effective_font_size_pt"]["affects"] == "advice"  # typical → 只生成建议性提示
    for path in ("font_family.latin_accepted", "max_font_size_pt"):
        assert src[path]["affects"] == "info", path
    assert src["min_raster_dpi"]["affects"] == "preflight"
    merged = journals.journal_profile("fx-zeta", cat)
    assert merged["min_effective_font_size_pt"] == 0  # typical 5 pt 没变成硬下限
    assert merged["font_family"]["latin_accepted"] == []
    assert merged["max_font_size_pt"] == 72


def test_page_columns_win_and_derive_single_and_double():
    """期刊自有栏位：page_columns 为准，widths_mm 由 exact 栏位派生（最窄 single、最宽 double）。"""
    cat = _fixture()
    over = journals.journal_override("fx-cols-inherit", cat)  # 出版社写了三档，期刊继承
    assert over["widths_mm"] == {"single": 57, "double": 184}  # 121 栏在中间，不占 single/double
    assert [c["id"] for c in over["page_columns"]] == ["col1", "col2", "col3"]
    prof = journals.journal_profile("fx-cols-inherit", cat)
    assert [c["width_mm"] for c in profiles.derive_page_columns(prof)] == [57, 121, 184]
    assert prof["severity"]["page-width"] == "warn"  # 写了栏位 → 抬升


def test_page_columns_one_exact_one_typical():
    """期刊自己的 page_columns 盖过出版社的；只有一档 exact（另一档 typical 不参与判据）时 double 为 null，
    出版社那条 widths_mm.single=999 被 page_columns 盖掉。"""
    over = journals.journal_override("fx-cols", _fixture())
    # 期刊自己写的 tolerance_mm 不被派生冲掉
    assert over["widths_mm"] == {"tolerance_mm": 2, "single": 90, "double": None}
    assert [c["id"] for c in over["page_columns"]] == ["narrow", "wide"]
    assert journals.journal_profile("fx-cols", _fixture())["widths_mm"]["tolerance_mm"] == 2


def test_default_page_columns_are_derived_from_widths():
    cols = profiles.derive_page_columns(profiles.load("lab-publication-v1"))
    assert [(c["id"], c["label"]["zh"]) for c in cols] == [("single", "单栏"), ("double", "双栏")]
    assert profiles.derive_page_columns(profiles.load(journals.BASE_PROFILE_ID)) == []


def test_advisories_carry_journal_name_and_quote_but_never_become_a_floor():
    cat = _fixture()
    over = journals.journal_override("fx-adv", cat)
    assert "min_effective_font_size_pt" not in over and "min_script_font_size_pt" not in over
    roles = {a["role"]: a for a in over["advisories"]}
    assert roles["body_min"]["value_pt"] == 7 and roles["script_min"]["value_pt"] == 6
    assert roles["body_min"]["journal"] == "Fixture Advice Press"  # 出版社声明 → 出版社名
    assert "FIXTURE 7 pt" in roles["body_min"]["quote"]
    own = journals.journal_override("fx-adv-own", cat)["advisories"]
    assert [a["journal"] for a in own] == ["Fixture Advice Own"]  # 期刊自己声明 → 期刊名
    src = journals.journal_sources("fx-adv", cat)
    assert {
        src[p]["affects"] for p in ("min_effective_font_size_pt", "min_script_font_size_pt")
    } == {"advice"}
    assert journals.journal_profile("fx-adv", cat)["min_effective_font_size_pt"] == 0


def test_unset_removes_the_publisher_rule_for_that_journal_only():
    cat = _fixture()
    assert "min_raster_dpi" in journals.journal_override("fx-alpha", cat)
    assert "min_raster_dpi" not in journals.journal_override("fx-epsilon", cat)
    entry = journals.journal_sources("fx-epsilon", cat)["min_raster_dpi"]
    assert entry["unset"] is True and entry["value"] is None
    assert entry["overrides"]["value"] == 600 and entry["quote"]
    # 底的 300 兜底原样在，没被出版社那条 600 污染
    assert journals.journal_profile("fx-epsilon", cat)["min_raster_dpi"] == 300


def test_severity_rises_with_the_rules_the_journal_filled_in():
    cat = _fixture()
    base = profiles.load(journals.BASE_PROFILE_ID)
    assert base["severity"]["line-width-off-preset"] == "suggestion"
    alpha = journals.journal_profile("fx-alpha", cat)
    assert alpha["severity"]["line-width-off-preset"] == "warn"  # 期刊写了线宽档 → 抬到 warn
    assert alpha["severity"]["page-width"] == "error"  # 期刊显式写了的以它为准，不被抬升覆盖
    beta = journals.journal_profile("fx-beta", cat)
    assert beta["severity"]["font-family-substituted"] == "warn"
    assert beta["severity"]["tick-direction"] == "suggestion"  # 没写的检查不动
    # 只抬不降：底里已经是 warn / error 的不变
    assert beta["severity"]["font-too-small"] == base["severity"]["font-too-small"]
    assert beta["severity"]["element-outside-figure"] == "error"
    delta = journals.journal_profile("fx-delta", cat)
    assert delta["severity"] == base["severity"]


def test_null_widths_mean_unspecified_in_the_evaluator():
    """期刊只写了双栏宽：单栏是 null，提示里不出现编造的数字。"""
    spec = {
        "page": {"w_mm": 120.0, "h_mm": 80.0},
        "panels": [],
        "texts": [],
        "objects": [],
    }
    from tavotto.engine import preflight

    plain = journals.journal_profile("fx-delta", _fixture())
    assert "page-width" not in {i["id"] for i in preflight.run(spec, plain)}
    both = profiles.load(journals.BASE_PROFILE_ID, {"widths_mm": {"double": 170.0}})
    issue = next(i for i in preflight.run(spec, both) if i["id"] == "page-width")
    assert issue["message"]["params"]["want"] == "170"  # 只列期刊写了的那一栏
    assert issue["detail"]["single_mm"] is None


def test_unspecified_items_are_not_filled_in():
    """期刊没写的项一律保持 journal-base-v1 的中性值，不被任何别的规范补上。"""
    cat = _fixture()
    base = profiles.load(journals.BASE_PROFILE_ID)
    assert journals.journal_override("fx-delta", cat) == {}
    assert journals.journal_profile("fx-delta", cat) == base
    merged = journals.journal_profile("fx-beta", cat)
    lab = profiles.load("lab-publication-v1")
    assert merged["axis_policy"] == base["axis_policy"]
    assert merged["axis_policy"] != lab["axis_policy"]
    assert merged["allowed_aspect_ratios"] == []
    assert merged["font_family"]["latin"] == ""  # 只写了 latin_accepted，latin 不被补
    assert merged["derived_from"] == journals.BASE_PROFILE_ID


def test_source_link_forms():
    cat = _fixture()
    src = journals.journal_sources("fx-alpha", cat)
    assert src["widths_mm.single"]["link"].endswith("/artwork#:~:text=FIXTURE%20single")
    assert src["min_raster_dpi"]["link"].endswith("/guide.pdf#page=12")
    assert src["widths_mm.double"]["link"] == src["widths_mm.double"]["url"]


def test_env_override_points_at_another_catalog(tmp_path, monkeypatch):
    other = tmp_path / "j.json"
    other.write_text(json.dumps(_fixture()), encoding="utf-8")
    monkeypatch.setenv(journals.JOURNALS_ENV, str(other))
    assert [j["journal_id"] for j in journals.list_journals()] == [
        "fx-adv",
        "fx-adv-own",
        "fx-alpha",
        "fx-beta",
        "fx-cols",
        "fx-cols-inherit",
        "fx-delta",
        "fx-epsilon",
        "fx-gamma",
        "fx-sans-exact-list",
        "fx-sans-serif-list",
        "fx-sans-text",
        "fx-zeta",
        "fx-zulu",
    ]


def test_unreadable_or_garbled_file_is_a_schema_error(tmp_path, monkeypatch):
    monkeypatch.setenv(journals.JOURNALS_ENV, str(tmp_path / "missing.json"))
    with pytest.raises(journals.JournalCatalogError) as exc:
        journals.load_catalog()
    assert exc.value.code == "journal_catalog_schema"
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    monkeypatch.setenv(journals.JOURNALS_ENV, str(bad))
    with pytest.raises(journals.JournalCatalogError) as exc:
        journals.load_catalog()
    assert exc.value.code == "journal_catalog_schema"


def test_snapshot_fixture_is_content_addressed_webp():
    """夹具快照图真实存在、文件名就是内容的 sha256（内容寻址），向量里的引用与之一致。"""
    import hashlib

    for name in (gen.SNAPSHOT_FILE, gen.NATURE_FILE):
        path = ROOT / "tests" / "fixtures" / "journal_snapshots" / name
        data = path.read_bytes()
        assert data[:4] == b"RIFF" and data[8:12] == b"WEBP"
        assert name == f"snapshots/{hashlib.sha256(data).hexdigest()}.webp"


def test_snapshot_exposed_in_sources_and_absent_means_none():
    src = journals.journal_sources("fx-beta", _fixture())
    assert src["widths_mm.double"]["snapshot"] == {
        "file": gen.SNAPSHOT_FILE,
        "width": 520,
        "height": 150,
    }
    assert src["min_effective_font_size_pt"]["snapshot"] is None


def test_errors_are_profile_errors():
    """调用方按 ProfileError 转 4xx 的既有路径不用改。"""
    assert issubclass(journals.JournalCatalogError, profiles.ProfileError)


# ------------------------------ strength（原文语气标签） ------------------------------
def _without_strength(cat: dict) -> dict:
    out = copy.deepcopy(cat)
    for scope in ("publishers", "journals"):
        for entry in out[scope].values():
            for rule in (entry.get("rules") or {}).values():
                rule.pop("strength", None)
    return out


def test_strength_is_label_only_and_never_changes_folding():
    """strength 只是给人看的标签：去掉它，折叠结果（覆盖、预检判据、建议性提示）逐字不变。"""
    cat = _fixture()
    bare = _without_strength(cat)
    for jid in cat["journals"]:
        assert journals.journal_override(jid, cat) == journals.journal_override(jid, bare)
        got = journals.journal_sources(jid, cat)
        for item in got.values():  # 出版社原条目（overrides）里也可能带
            item.pop("strength", None)
            (item["overrides"] or {}).pop("strength", None)
        assert got == journals.journal_sources(jid, bare)


def test_strength_reaches_field_source_only_when_written():
    cat = _fixture()
    src = journals.journal_sources("fx-alpha", cat)
    assert src["min_raster_dpi"]["strength"] == "recommended"
    assert src["line_widths_pt"]["strength"] == "required"
    assert "strength" not in src["widths_mm.single"]  # 缺省不写：旧绑定形状不变


def test_every_strength_value_is_accepted_and_others_are_schema_errors():
    for value in journals.STRENGTHS:
        cat = gen.apply_ops(_fixture(), [])
        cat["publishers"]["fx-press"]["rules"]["widths_mm.single"]["strength"] = value
        journals.load_catalog(cat)
    cat = _fixture()
    cat["publishers"]["fx-press"]["rules"]["widths_mm.single"]["strength"] = "Required"
    assert _code_of(cat) == "journal_catalog_schema"


def test_a_client_that_ignores_strength_reads_the_same_catalog():
    """旧客户端不认识 strength：没有任何一处按未知键拒绝（去掉后能照常加载，且折叠相同）。"""
    journals.load_catalog(_without_strength(_fixture()))


def _nature_text_spec(sizes: dict[str, float]) -> dict:
    """一个面板、若干画出来的文字元素（gid → 字号 pt），scale = 1。"""
    elements = [
        {
            "gid": gid,
            "role": "text",
            "label": gid,
            "draggable": False,
            "bbox": [0.1, 0.1, 0.2, 0.2],
            "editable": [{"prop": "fontsize", "type": "number", "value": size}],
        }
        for gid, size in sizes.items()
    ]
    rect = [0, 0, 80.0, 60.0]
    return {
        "page": {"w_mm": 80.0, "h_mm": 60.0, "margin_mm": 0.0},
        "panels": [
            {
                "id": "p1",
                "name": "p1",
                "kind": "pdf",
                "rect_mm": rect,
                "scale": 1.0,
                "manifest": {"stem": "Fig1", "size_mm": [80.0, 60.0], "elements": elements},
                "px_w": None,
                "missing": False,
                "stale": False,
                "render_error": None,
                "unapplied_overrides": 0,
                "hidden": False,
            }
        ],
        "texts": [],
        "objects": [{"id": "p1", "type": "panel", "rect_mm": rect, "hidden": False}],
    }


def test_nature_seed_max_font_is_recommended_and_not_a_preflight_limit():
    """Nature 种子记着 7 pt 上限（recommended），它不折进 override：预检不按 7 pt 判，
    原文要求 8 pt 粗体的面板标号不会被报 font-too-large（面板标号另记在 info.panel_label）。"""
    from tavotto.engine import preflight

    doc = journals.load_catalog()
    rules = doc["journals"]["nature"]["rules"]
    assert rules["max_font_size_pt"]["value"] == 7
    assert rules["max_font_size_pt"]["qualifier"] == "recommended"
    assert "info.panel_label" in rules
    assert "max_font_size_pt" not in journals.journal_override("nature")
    profile = journals.journal_profile("nature")
    issues = preflight.run(_nature_text_spec({"panel_label_a": 8.0, "body_text": 6.0}), profile)
    ids = {i["id"] for i in issues}
    assert not ids & {"font-too-large", "font-too-small", "font-below-absolute-floor"}, ids


def test_kind_dpi_floors_are_optional_numbers_in_the_profile_shape():
    """ADR 0227：三个按图类的下限键缺席 / null / 数字都合法，其余类型拒绝（同源对 `profile.ts`）。"""
    base = profiles.load("lab-publication-v1")
    for key in profiles.RASTER_DPI_KIND_KEYS:
        for ok in (None, 0, 600, 300.5):
            profiles.validate_spec({**base, key: ok}, "lab-publication-v1")
        for bad in ("600", True, [600]):
            with pytest.raises(profiles.ProfileError, match=key):
                profiles.validate_spec({**base, key: bad}, "lab-publication-v1")
    jb = profiles.load(journals.BASE_PROFILE_ID)
    assert all(jb[k] == 0 for k in profiles.RASTER_DPI_KIND_KEYS)
    assert not any(k in base for k in profiles.RASTER_DPI_KIND_KEYS)
    for pid in ("lab-publication-v1", "free-form-v1", journals.BASE_PROFILE_ID):
        assert profiles.load(pid)["severity"]["raster-dpi-kind-hint"] == "suggestion"


def test_nature_seed_records_helvetica_arial_as_recommended_font_family():
    """Nature 原文「sans-serif typeface, preferably Helvetica or Arial」记成 `font_family.latin_accepted`（建议级，
    与 `info.font_names_raw` 同一句、同一张快照）：作为参考信息展示，不折进 override，预检不因它报警（#2870）。"""
    rules = journals.load_catalog()["journals"]["nature"]["rules"]
    rule = rules["font_family.latin_accepted"]
    assert rule["value"] == ["Helvetica", "Arial"]
    assert rule["qualifier"] == "recommended"
    assert rule["quote"] == rules["info.font_names_raw"]["quote"]
    assert rule["snapshot"] == rules["info.font_names_raw"]["snapshot"]
    assert "font_family" not in journals.journal_override("nature")


def test_validating_the_catalog_reads_the_base_profile_only_once(monkeypatch):
    """整份校验要折几千本刊：基准规范读一次就够，不能每本都重读磁盘（曾占掉约四分之三的耗时）。"""
    from tavotto.engine import journals, profiles

    catalog = journals.load_catalog()
    assert len(catalog["journals"]) > 1
    reads = []
    real = profiles._load_document
    monkeypatch.setattr(profiles, "_load_document", lambda: reads.append(1) or real())
    journals.validate_catalog(catalog)
    assert len(reads) == 1
