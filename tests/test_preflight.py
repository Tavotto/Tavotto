"""出版规范 profile 与预检的看护。

盯的是三件「坏了也不报错，只是悄悄放行」的事：

1. **规范文件是唯一权威**——Python 与 TypeScript 读的必须是同一个文件；
2. **等级不许静默降级**——新加的检查项忘了在 severity 表里登记，用户会以为它过了；
3. **两个求值器不许分叉**——golden 向量在 pytest 与 vitest 各跑一遍
   （`web/src/lib/preflight.golden.test.ts`），任一侧改了都得让两边同时绿。
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from tavotto.engine import preflight, profiles

ROOT = Path(__file__).resolve().parent.parent
GOLDEN = ROOT / "tests" / "golden" / "preflight_vectors.json"


# --------------------------- profile 的加载与校验 ----------------------------
def test_canonical_file_lives_in_the_package():
    """规范文件必须在包里——装成 wheel 之后源码树的相对路径不存在。"""
    path = profiles.profiles_path()
    assert path.is_file()
    assert path.name == profiles.PROFILE_FILE
    assert path.parent.name == "profiles"
    assert path.parent.parent.name == "tavotto"


def test_typescript_reads_the_same_file():
    """TS 侧的 `@profiles` 别名必须指向同一份 JSON，不能各存一份。"""
    for cfg in ("vite.config.ts", "vitest.config.ts"):
        text = (ROOT / "web" / cfg).read_text(encoding="utf-8")
        assert "'@profiles'" in text, f"{cfg} 没配 @profiles 别名"
        assert "../src/tavotto/profiles/publication.json" in text, (
            f"{cfg} 的 @profiles 指到了别的文件——两侧规则一分叉，"
            "同一张图会得到两个互相矛盾的体检结论"
        )


def test_default_profile_exists_and_validates():
    pid = profiles.default_profile_id()
    profile = profiles.load(pid)
    assert profile["profile_id"] == pid
    for key in profiles._REQUIRED:
        assert key in profile


def test_lab_profile_matches_the_agreed_numbers():
    """课题组规范的硬数字：改这些等于改验收口径，必须是有意识的。"""
    p = profiles.load("lab-publication-v1")
    assert p["widths_mm"]["single"] == 80.0
    assert p["widths_mm"]["double"] == 150.0
    assert p["default_font_size_pt"] == 9.0
    # 最小字号**只有一个数**（ADR 0029）。曾经是 8.5（严格）+ 8.0（绝对），
    # 而规范原文里本来就有 8 pt 的图例/刻度——比被守护的规范更严的那条删了。
    assert p["min_effective_font_size_pt"] == 8.0
    assert p["absolute_min_font_size_pt"] == 8.0
    assert p["legend_policy"]["min_font_size_pt"] == 8.0
    assert p["min_raster_dpi"] == 300
    assert p["line_widths_pt"] == [0.5, 0.75, 1.0, 1.5]
    assert p["axis_policy"]["tick_direction"] == "in"
    assert p["axis_policy"]["enclosed_spines"] is True
    assert p["legend_policy"]["frame"] is False
    assert p["preferred_formats"]["vector"] == ["pdf", "svg"]
    assert {r["id"] for r in p["allowed_aspect_ratios"]} == {"16:9", "4:3", "1:1"}
    # PDF 里把 Times New Roman 拼成了 "Times New Roma"；规范里只许有正确拼写
    assert p["font_family"]["latin"] == "Times New Roman"
    assert "Times New Roma" not in json.dumps(p, ensure_ascii=False).replace("Times New Roman", "")
    assert p["cjk_fallback"]["required"] is True and p["cjk_fallback"]["accepted"]
    assert p["palette_policy"]["auto_recolor"] is False, "绝不能默认替用户的图重新配色"


def test_unknown_profile_is_an_error_not_a_silent_default():
    with pytest.raises(profiles.ProfileError):
        profiles.load("no-such-profile")


def test_journal_override_is_a_shallow_merge_that_keeps_identity():
    p = profiles.load("lab-publication-v1", {"widths_mm": {"double": 178.0}})
    assert p["widths_mm"]["double"] == 178.0
    assert p["widths_mm"]["single"] == 80.0  # 没点名的键继承
    assert p["profile_id"] == "lab-publication-v1"  # 覆盖不换身份
    assert p["derived_from"] == "lab-publication-v1"
    assert p["journal"] == {"widths_mm": {"double": 178.0}}
    assert profiles.stamp(p)["journal"] == {"widths_mm": {"double": 178.0}}


def test_bad_journal_override_is_rejected():
    with pytest.raises(profiles.ProfileError):
        profiles.load("lab-publication-v1", {"widths_mm": {"single": -1}})
    with pytest.raises(profiles.ProfileError):
        profiles.load("lab-publication-v1", {"severity": {"page-width": "fatal"}})


def test_env_override_points_at_another_file(tmp_path, monkeypatch):
    """企业/期刊自带一套规范时的扩展点。"""
    custom = tmp_path / "custom.json"
    doc = json.loads(profiles.profiles_path().read_text(encoding="utf-8"))
    doc["profiles"]["lab-publication-v1"]["widths_mm"]["double"] = 190.0
    custom.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv(profiles.PROFILE_ENV, str(custom))
    assert profiles.load("lab-publication-v1")["widths_mm"]["double"] == 190.0


def test_every_check_id_has_a_registered_severity():
    """检查项忘了登记等级 = 用户以为它通过了。兜底是 warn，但不许靠兜底过日子。"""
    ids = _all_check_ids()
    p = profiles.load("lab-publication-v1")
    # `font-size-recommended` 只在 profile 带 `advisories` 时才出现，但自建 / 导入的规范也可能带，
    # 所以三份内置规范都登记成 suggestion（不然兜底成 warn）。
    missing = sorted(i for i in ids if i not in p["severity"])
    assert not missing, f"这些检查项没在 lab-publication-v1 的 severity 表里登记: {missing}"


def _all_check_ids() -> set[str]:
    """从 golden 向量 + 源码里收集全部检查 id。"""
    ids = set()
    data = json.loads(GOLDEN.read_text(encoding="utf-8"))
    for case in data["cases"]:
        ids |= {i["id"] for i in case["expected"]}
    src = (ROOT / "src" / "tavotto" / "engine" / "preflight.py").read_text(encoding="utf-8")
    import re

    ids |= set(re.findall(r'sink\.add\(\s*"([a-z0-9-]+)"', src))
    return ids


def test_default_severity_is_not_silently_permissive():
    p = profiles.load("lab-publication-v1")
    assert profiles.severity_of(p, "brand-new-check-nobody-registered") == "warn"
    assert profiles.DEFAULT_SEVERITY != "suggestion"


def test_kind_hint_stays_suggestion_in_old_profile_snapshots():
    """旧项目存下的规范快照里没有 raster-dpi-kind-hint：仍是建议，不按 warn 兜底（Codex #2461）。"""
    p = profiles.load("lab-publication-v1")
    old = {**p, "severity": {k: v for k, v in p["severity"].items() if k != "raster-dpi-kind-hint"}}
    assert profiles.severity_of(old, "raster-dpi-kind-hint") == "suggestion"
    assert (
        profiles.severity_of(
            {**old, "severity": {**old["severity"], "raster-dpi-kind-hint": "warn"}},
            "raster-dpi-kind-hint",
        )
        == "warn"
    )
    # 只钉这几项：别的没登记的检查项照旧 warn
    assert profiles.UNREGISTERED_SEVERITY == {
        "raster-dpi-kind-hint": "suggestion",
        "axis-label-missing": "suggestion",
        "font-family-serif": "suggestion",
        "canvas-text-not-verifiable": "not_verifiable",
        "figure-font-inconsistent": "suggestion",
        "page-height": "suggestion",
        "page-width-min": "suggestion",
        "panel-label-style": "suggestion",
    }
    # 「坐标轴缺标题」同样只是建议：旧快照里没登记也不能被当成 warn（#2861）
    assert profiles.severity_of({**p, "severity": {}}, "axis-label-missing") == "suggestion"
    # 「画布文字压住图内文字判不了」在旧快照里也不能被当成 warn 兜底：判不了不是有问题，也不是通过
    old2 = {**p, "severity": {}}
    assert profiles.severity_of(old2, "canvas-text-not-verifiable") == "not_verifiable"


# ------------------------------- 预检本体 -----------------------------------
def _manifest(**fields) -> dict:
    """一张最小的合规图（80×60、9pt、Times、封闭轴、刻度朝内）。"""

    def el(gid, role, **props):
        return {
            "gid": gid,
            "role": role,
            "label": gid,
            "draggable": False,
            "bbox": [0.1, 0.1, 0.2, 0.2],
            "editable": [{"prop": k, "value": v} for k, v in props.items()],
        }

    elements = [
        el(
            "axes_0",
            "axes",
            spine_top=True,
            spine_right=True,
            spine_bottom=True,
            spine_left=True,
            spine_linewidth=0.75,
        ),
        el("axes_0.xticks", "ticks", direction="in", fontsize=fields.get("tick_pt", 9.0)),
        el(
            "axes_0.xlabel",
            "axis_label",
            text="Temperature (K)",
            fontsize=9.0,
            fontfamily=fields.get("family", "Times New Roman"),
        ),
    ]
    return {"stem": "Fig1", "size_mm": [80.0, 60.0], "elements": elements}


def _ids(issues) -> list[str]:
    return [i["id"] for i in issues]


def test_clean_figure_reports_nothing():
    p = profiles.load("lab-publication-v1")
    spec = preflight.spec_from_manifest(_manifest())
    assert preflight.run(spec, p) == []


@pytest.mark.parametrize(
    ("roles", "key"),
    [
        (("body_min",), "fontSizeAdvisedBody"),
        (("script_min",), "fontSizeAdvisedScript"),
        (("body_min", "script_min"), "fontSizeAdvisedBoth"),
    ],
)
def test_approximate_font_advice_is_not_described_as_a_journal_minimum(roles, key):
    profile = profiles.load("journal-base-v1")
    profile["advisories"] = [
        {
            "check": "font-size-recommended",
            "role": role,
            "value_pt": 7 if len(roles) == 2 and role == "script_min" else 9,
            "qualifier": "recommended",
            "journal": "Synthetic Journal",
            "quote": "Text should be approximately 9 pt.",
        }
        for role in roles
    ]
    issues = preflight.run(preflight.spec_from_manifest(_manifest(tick_pt=8.8)), profile)
    advice = next(issue for issue in issues if issue["id"] == "font-size-recommended")
    assert advice["severity"] == "suggestion"
    assert advice["message"]["key"] == key
    assert advice["message"]["params"]["quote"] == " … ".join(
        "Text should be approximately 9 pt." for _ in roles
    )
    assert "不一定是期刊规定的下限" in advice["text"]
    if len(roles) == 2:
        assert "投稿前检查以正文数值比较，未区分文字类型" in advice["text"]
    else:
        assert "投稿前检查未区分文字类型" in advice["text"]
    assert "期刊规定的最小字号" not in advice["text"]
    # Existing threshold and issue shape remain unchanged; no conclusion is made
    # about whether a value above the comparison point satisfies the source.
    assert advice["detail"]["body_min_pt"] == (9 if "body_min" in roles else None)
    assert advice["detail"]["script_min_pt"] == (
        (7 if len(roles) == 2 else 9) if "script_min" in roles else None
    )
    assert "font-size-recommended" not in _ids(
        preflight.run(preflight.spec_from_manifest(_manifest(tick_pt=9.1)), profile)
    )


def test_width_check_uses_the_profile_not_a_hardcoded_number():
    p = profiles.load("lab-publication-v1")
    spec = preflight.spec_from_manifest(_manifest())
    spec["page"]["w_mm"] = 85.0  # 老代码里写死的那个数
    assert "page-width" in _ids(preflight.run(spec, p))
    # 期刊覆盖之后同一张图必须放行
    p85 = profiles.load("lab-publication-v1", {"widths_mm": {"single": 85.0}})
    assert "page-width" not in _ids(preflight.run(spec, p85))


def _width_issue(columns, width, tol=None):
    """给 journal-base-v1 套上 `page_columns`，在 `width` mm 的页宽上跑预检，返回 page-width 条目（或 None）。"""
    journal = {"page_columns": columns, "widths_mm": {"single": None, "double": None}}
    if tol is not None:
        journal["widths_mm"]["tolerance_mm"] = tol
    p = profiles.load("journal-base-v1", journal)
    spec = preflight.spec_from_manifest(_manifest())
    spec["page"]["w_mm"] = width
    return next((i for i in preflight.run(spec, p) if i["id"] == "page-width"), None)


def _col(cid, w, q="exact"):
    return {"id": cid, "label": {"zh": cid, "en": cid}, "width_mm": w, "qualifier": q}


_JACS = [_col("single", 84.7, "max"), _col("double", 177.8, "max")]


def test_max_only_columns_flag_a_page_wider_than_the_largest_max():
    issue = _width_issue(_JACS, 228.6)
    assert issue is not None
    assert issue["message"] == {
        "key": "pageWidthMax",
        "params": {"actual": "228.6", "max": "177.8"},
    }
    assert issue["detail"]["columns"] == [
        {"id": "single", "width_mm": 84.7, "qualifier": "max"},
        {"id": "double", "width_mm": 177.8, "qualifier": "max"},
    ]


def test_max_only_columns_accept_anything_up_to_the_max_plus_tolerance():
    assert _width_issue(_JACS, 60.0) is None
    assert _width_issue(_JACS, 177.8) is None
    assert _width_issue(_JACS, 178.3) is None  # 默认容差 0.5 恰在边上
    assert _width_issue(_JACS, 178.4) is not None


def test_exact_and_max_columns_both_count_as_a_pass():
    cols = [_col("c1", 90.0), _col("cap", 140.0, "max"), _col("typ", 200.0, "typical")]
    assert _width_issue(cols, 90.0) is None  # 命中 exact
    assert _width_issue(cols, 120.0) is None  # 没命中 exact，但不超 max
    assert _width_issue(cols, 150.0) is not None
    assert _width_issue(cols, 200.0) is not None  # typical 不参与


def test_judged_page_columns_match_the_golden_vectors_and_the_ts_helper():
    """与前端 `judgedPageColumns` 同口径：按向量里记录的期望（detail.columns 的 id 集合）断言。"""
    cases = {c["name"]: c for c in json.loads(GOLDEN.read_text(encoding="utf-8"))["cases"]}
    for name in ("journal-max-over", "journal-exact-and-max-over"):
        c = cases[name]
        got = preflight.judged_page_columns(profiles.load(c["profile_id"], c["journal"]))
        want = next(i for i in c["expected"] if i["id"] == "page-width")["detail"]["columns"]
        assert [x["id"] for x in got] == [x["id"] for x in want]
        assert [x["qualifier"] for x in got] == [x.get("qualifier", "exact") for x in want]
    mixed = preflight.judged_page_columns(
        profiles.load(
            cases["journal-exact-and-max-over"]["profile_id"],
            cases["journal-exact-and-max-over"]["journal"],
        )
    )
    assert [c["id"] for c in mixed] == ["col1", "cap"]  # typical 不进


def test_exact_only_columns_keep_the_old_message_and_detail_shape():
    issue = _width_issue([_col("a", 90.0), _col("b", 180.0)], 100.0)
    assert issue["message"]["key"] == "pageWidth"
    assert issue["detail"]["columns"] == [
        {"id": "a", "width_mm": 90.0},
        {"id": "b", "width_mm": 180.0},
    ]


def test_aspect_ratio_check():
    p = profiles.load("lab-publication-v1")
    spec = preflight.spec_from_manifest(_manifest())
    spec["page"] = {"w_mm": 150.0, "h_mm": 40.0, "margin_mm": 0.0}
    assert "page-aspect" in _ids(preflight.run(spec, p))
    spec["page"] = {"w_mm": 150.0, "h_mm": 84.375, "margin_mm": 0.0}  # 16:9
    assert "page-aspect" not in _ids(preflight.run(spec, p))


def test_effective_font_size_follows_the_final_physical_size():
    """**缩放后的字号才是判据**：原始 9pt 的图缩到 80% 就只剩 7.2pt。"""
    p = profiles.load("lab-publication-v1")
    spec = preflight.spec_from_manifest(_manifest())
    assert "font-too-small" not in _ids(preflight.run(spec, p))
    shrunk = preflight.spec_from_manifest(_manifest(), scale=0.8)
    issues = {i["id"]: i for i in preflight.run(shrunk, p)}
    assert "font-below-absolute-floor" in issues
    assert issues["font-below-absolute-floor"]["detail"]["effective_pt"] == 7.2


def test_font_floor_tolerance_absorbs_scale_noise_but_not_real_shortfall():
    """含等号 + 0.005 pt 容差（ADR 0029 修订 2026-10-28）：7.9996（缩放往返噪声）通过，
    7.98 仍违规。容差取 0.005：小于编辑器最小一格 0.01，大于 mm↔pt 往返误差 ~1e-4。"""
    p = profiles.load("lab-publication-v1")
    for pt, bad in [(8.0, False), (7.9996, False), (7.995, False), (7.98, True)]:
        ids = _ids(preflight.run(preflight.spec_from_manifest(_manifest(tick_pt=pt)), p))
        assert ("font-below-absolute-floor" in ids) is bad, pt
        assert "font-too-small" not in ids or bad, pt


def test_the_default_spec_has_exactly_one_minimum_font_size():
    """统一为 8 pt（ADR 0029），且下限含等号（2026-10-26 修订）。

    课题组原文示例里本来就有 8 pt 的图例与刻度：正好 8.0 通过，低于 8 才是阻断项。
    """
    p = profiles.load("lab-publication-v1")
    at_8_0 = _ids(preflight.run(preflight.spec_from_manifest(_manifest(tick_pt=8.0)), p))
    assert "font-too-small" not in at_8_0
    assert "font-below-absolute-floor" not in at_8_0
    at_7_9 = _ids(preflight.run(preflight.spec_from_manifest(_manifest(tick_pt=7.9)), p))
    assert "font-below-absolute-floor" in at_7_9
    # 两档同值时只报下面那条，不报两条：同一件事说两遍等于让用户找两次
    assert "font-too-small" not in at_7_9


def test_the_strict_threshold_and_the_absolute_floor_are_still_two_checks():
    """统一成一个数是**默认规范的取值**，不是把其中一条检查删掉了。

    规范只要把两档设成不同的值（`free-form-v1` 是 6.0 / 5.0），两条判据就
    各自出场——期刊覆盖也走同一条路。
    """
    p = profiles.load("free-form-v1")
    assert p["min_effective_font_size_pt"] != p["absolute_min_font_size_pt"]
    at_5_5 = _ids(preflight.run(preflight.spec_from_manifest(_manifest(tick_pt=5.5)), p))
    assert "font-too-small" in at_5_5
    assert "font-below-absolute-floor" not in at_5_5
    at_5_0 = _ids(preflight.run(preflight.spec_from_manifest(_manifest(tick_pt=5.0)), p))
    assert "font-below-absolute-floor" not in at_5_0, "下限含等号：正好 5.0 只差严格档"
    assert "font-too-small" in at_5_0
    at_4_5 = _ids(preflight.run(preflight.spec_from_manifest(_manifest(tick_pt=4.5)), p))
    assert "font-below-absolute-floor" in at_4_5


def test_font_substitution_is_reported():
    p = profiles.load("lab-publication-v1")
    spec = preflight.spec_from_manifest(_manifest(family="DejaVu Serif"))
    issues = {i["id"]: i for i in preflight.run(spec, p)}
    assert "font-family-substituted" in issues
    assert issues["font-family-substituted"]["detail"]["family"] == "DejaVu Serif"


def test_cjk_without_fallback_is_reported():
    p = profiles.load("lab-publication-v1")
    man = _manifest(family="DejaVu Sans")
    man["elements"][2]["editable"][0]["value"] = "温度 (K)"
    spec = preflight.spec_from_manifest(man)
    issues = {i["id"]: i for i in preflight.run(spec, p)}
    assert "cjk-fallback-missing" in issues
    # 没有任何脸接手：说的是「会是方框」，主语退回正文族
    assert issues["cjk-fallback-missing"]["message"]["key"] == "cjkFallbackMissing"
    assert issues["cjk-fallback-missing"]["detail"] == {
        "family": "DejaVu Sans",
        "face": "DejaVu Sans",
    }


def test_cjk_drawn_by_an_accepted_fallback_face_is_not_reported():
    """回退链（ADR 0045）用白名单里的脸画出了汉字：这条**不响**。

    改造前它只看正文族名——DejaVu Sans 不在中日韩白名单里就报「会是方框」，
    而图上明明画得好好的。一句错的断言比没有断言更坏。
    """
    p = profiles.load("lab-publication-v1")
    man = _manifest(family="DejaVu Sans")
    man["elements"][2]["editable"][0]["value"] = "温度 (K)"
    man["elements"][2]["cjk_family"] = "PingFang SC"
    spec = preflight.spec_from_manifest(man)
    assert "cjk-fallback-missing" not in _ids(preflight.run(spec, p))


def test_cjk_drawn_by_an_unaccepted_face_names_that_face():
    """接手的脸不在白名单里：报的主语是**那张脸**，措辞不再说「方框」。"""
    p = profiles.load("lab-publication-v1")
    man = _manifest(family="Times New Roman")
    man["elements"][2]["editable"][0]["value"] = "温度 (K)"
    man["elements"][2]["cjk_family"] = "Nope Sans CJK"
    spec = preflight.spec_from_manifest(man)
    issues = {i["id"]: i for i in preflight.run(spec, p)}
    assert "cjk-fallback-missing" in issues
    assert issues["cjk-fallback-missing"]["detail"] == {
        "family": "Times New Roman",
        "face": "Nope Sans CJK",
    }
    assert issues["cjk-fallback-missing"]["message"]["key"] == "cjkFallbackUnaccepted"
    assert "方框" not in issues["cjk-fallback-missing"]["text"]


def test_raster_inner_text_is_not_verifiable_never_silently_passing():
    """位图里的文字字号查不了。如实报 not_verifiable，绝不假装通过。"""
    p = profiles.load("lab-publication-v1")
    spec = preflight.spec_from_manifest(_manifest())
    spec["panels"][0].update(kind="raster", manifest=None, px_w=600)
    issues = {i["id"]: i for i in preflight.run(spec, p)}
    assert issues["raster-text-not-verifiable"]["severity"] == "not_verifiable"
    assert issues["raster-dpi"]["severity"] == "error"


def test_vector_panel_without_manifest_is_not_verifiable():
    p = profiles.load("lab-publication-v1")
    spec = preflight.spec_from_manifest(_manifest())
    spec["panels"][0]["manifest"] = None
    issues = {i["id"]: i for i in preflight.run(spec, p)}
    assert issues["panel-text-not-verifiable"]["severity"] == "not_verifiable"


def test_data_semantics_are_only_suggestions():
    """柱状图误差棒、拟合置信带这类判断**绝不替用户裁决**。"""
    p = profiles.load("lab-publication-v1")
    man = _manifest()
    man["elements"].append(
        {
            "gid": "axes_0.barseries_0",
            "role": "bar_series",
            "label": "",
            "draggable": False,
            "bbox": [0, 0, 1, 1],
            "editable": [{"prop": "linewidth", "value": 0.75}],
        }
    )
    spec = preflight.spec_from_manifest(man)
    issues = {i["id"]: i for i in preflight.run(spec, p)}
    assert issues["bar-without-errorbar"]["severity"] == "suggestion"


def test_summarize_blocks_only_on_errors():
    p = profiles.load("lab-publication-v1")
    # 7.9 而不是 8.0：下限含等号之后 8.0 是合规的，用它当"有阻断项"的样例
    # 会让这条用例在实现坏掉时照样绿（判据挑了个不会触发的输入）
    spec = preflight.spec_from_manifest(_manifest(tick_pt=7.9))
    summary = preflight.summarize(preflight.run(spec, p))
    assert summary["blocking"] is True
    assert summary["counts"]["error"] >= 1
    clean = preflight.summarize(preflight.run(preflight.spec_from_manifest(_manifest()), p))
    assert clean["blocking"] is False
    assert clean["counts"] == {"error": 0, "warn": 0, "not_verifiable": 0, "suggestion": 0}


# ----------------------------- golden 向量 ----------------------------------
def test_golden_vectors_match_this_implementation():
    """向量文件与本实现一致（vitest 断言 TS 侧也一致，两边同一份输入）。"""
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "gen_preflight_vectors.py")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_golden_vectors_are_asserted_on_the_typescript_side_too():
    """光有 Python 一侧等于没看护——分叉正是从「只改了一边」开始的。"""
    ts = ROOT / "web" / "src" / "lib" / "preflight.golden.test.ts"
    assert ts.is_file()
    text = ts.read_text(encoding="utf-8")
    assert "tests/golden/preflight_vectors.json" in text


def test_golden_vector_file_covers_the_severity_ladder():
    data = json.loads(GOLDEN.read_text(encoding="utf-8"))
    seen = {i["severity"] for c in data["cases"] for i in c["expected"]}
    assert seen == {"error", "warn", "not_verifiable", "suggestion"}


# --------------------- 可翻译描述符（issue #30） -----------------------------
def test_every_issue_carries_a_translatable_message():
    """每条 issue 必须带 message = {key, params}——MCP 画布按 locale 渲染靠它。

    `_Sink.add` 的 message 是必填参数，这里再从数据层守一遍：向量覆盖的每条
    issue 都真的带着形状合法的描述符（漏写的调用点在 collection 阶段就会
    TypeError，这条防的是将来有人把参数改回可选）。
    """
    data = json.loads(GOLDEN.read_text(encoding="utf-8"))
    seen = 0
    for case in data["cases"]:
        for issue in case["expected"]:
            msg = issue.get("message")
            assert (
                isinstance(msg, dict)
                and isinstance(msg.get("key"), str)
                and msg["key"]
                and isinstance(msg.get("params"), dict)
            ), issue["id"]
            seen += 1
    assert seen > 20


def test_every_message_key_is_registered_in_both_locales():
    """Python 发出的每个 message key 都必须在前端双语文案表里登记。

    渲染发生在 widget（errors:preflight.<key>）：Python 发明了新 key 而前端
    没登记时，widget 会静默回退 Python 的中文成文——英文界面重新漏出中文，
    正是 issue #30 要堵的洞。所以在这儿跨边界对拍，缺一边就红。
    """
    keys = set()
    data = json.loads(GOLDEN.read_text(encoding="utf-8"))
    for case in data["cases"]:
        for issue in case["expected"]:
            keys.add(issue["message"]["key"])
    # bridge 的导出 dpi 检查不经引擎求值器，key 单独登记
    keys.add("exportRasterDpi")
    for locale in ("zh-CN", "en-US"):
        table = json.loads(
            (ROOT / "web" / "src" / "i18n" / "locales" / locale / "errors.json").read_text(
                encoding="utf-8"
            )
        )["preflight"]
        missing = keys - set(table)
        assert not missing, f"{locale} 缺 preflight 文案 key：{sorted(missing)}"


# ----------------------- 导出上下文那条规则的跨语言同源 -----------------------
def test_the_export_context_rule_is_one_rule_on_both_sides():
    """「这次导出的 PPI 够不够」在两条入口上必须是**同一条规则**。

    MCP 那条在 `codex-plugin/mcp/tavotto_mcp/bridge.py::export_raster_issues()`，
    画布这条在 `web/src/lib/validation.ts::exportContextRaw()`（ADR 0030）。
    两侧必须共用同一个 **rule code**（`raster-dpi`）与同一个 **message key**
    （`exportRasterDpi`）：另起一个 code 的话，期刊覆盖里把 `raster-dpi` 调成
    warn 对其中一条路就不生效，同一份规范在两条入口上说不同的话。

    判据落在源码文本上（两侧语言不同，没有共用的运行时），所以**改名会当场红**
    ——那正是这条看护要拦的事。
    """
    py = (ROOT / "codex-plugin" / "mcp" / "tavotto_mcp" / "bridge.py").read_text(encoding="utf-8")
    ts = (ROOT / "web" / "src" / "lib" / "validation.ts").read_text(encoding="utf-8")
    assert "def export_raster_issues(" in py
    assert "export function exportContextRaw(" in ts
    for token, where in (
        ('"raster-dpi"', "Python 侧的 rule code"),
        ('"exportRasterDpi"', "Python 侧的 message key"),
        ('"min_raster_dpi"', "Python 侧读的规范键"),
    ):
        assert token in py, f"{where}变了"
    for token, where in (
        ("'raster-dpi'", "TS 侧的 rule code"),
        ("'preflight.exportRasterDpi'", "TS 侧的 message key"),
        ("min_raster_dpi", "TS 侧读的规范键"),
        ("preferred_formats.raster", "TS 侧读的格式清单"),
    ):
        assert token in ts, f"{where}变了"


# ------------------------- 元素超出图幅（审计 T14） -------------------------
def test_element_outside_the_figure_is_a_blocking_issue_located_on_that_element():
    """图内元素探出图幅，导出时超出的部分会被**静默**裁掉——必须是阻断级、
    定位到那个元素、带着探出的毫米数。数字取自教程 Fig1_kinetics 的真实 manifest
    （figsize 80 × 57.6，x 轴标题底边 1.0425）。"""
    p = profiles.load("lab-publication-v1")
    m = _manifest()
    m["size_mm"] = [80.0, 57.6]
    xlabel = next(e for e in m["elements"] if e["gid"] == "axes_0.xlabel")
    xlabel["bbox"] = [0.3152, 0.9874, 0.3946, 0.0551]
    hit = next(
        i
        for i in preflight.run(preflight.spec_from_manifest(m), p)
        if i["id"] == "element-outside-figure"
    )
    assert hit["severity"] == "error"
    assert hit["gids"] == ["axes_0.xlabel"]
    assert hit["detail"] == {"overflow_mm": 2.45, "side": "bottom"}
    assert hit["message"] == {"key": "elementOutsideFigure", "params": {"mm": "2.45"}}

    # 反例：同一张图，标题框收回图内 → 不报
    xlabel["bbox"] = [0.3152, 0.93, 0.3946, 0.0551]
    assert "element-outside-figure" not in _ids(preflight.run(preflight.spec_from_manifest(m), p))

    # 边界：只探出 0.12 mm（布局框的 descender 留白那一档）→ 容差之内，不报
    xlabel["bbox"] = [0.3152, 0.947, 0.3946, 0.0551]
    assert "element-outside-figure" not in _ids(preflight.run(preflight.spec_from_manifest(m), p))

    # 整组刻度文字探出去不报（由单条 ticklabel 代言），隐藏的元素也不报
    ticks = next(e for e in m["elements"] if e["gid"] == "axes_0.xticks")
    ticks["bbox"] = [0.1, 0.98, 0.8, 0.06]
    xlabel["bbox"] = [0.3152, 0.9874, 0.3946, 0.0551]
    xlabel["editable"].append({"prop": "visible", "value": False})
    assert "element-outside-figure" not in _ids(preflight.run(preflight.spec_from_manifest(m), p))


def test_axes_clipped_data_is_not_an_overflow_but_unclipped_text_still_is():
    """**判据的主语是「真画出来的那部分」，不是「数据到哪儿」**（评审 P1）。

    曲线 / 散点的 manifest bbox 是**未裁剪的整个数据范围**：`xlim=(0, 1)` 配上
    一个 x=1e3 的离群点，包围盒会被撑到图幅的几百倍宽。matplotlib 在 axes patch
    处就把它切掉了，图幅边界处一点内容都没丢——报出来是纯误伤，而且是阻断级的。

    数字取自本机 matplotlib 3.10.8 的真实 manifest（figsize 4×3 in / 100 dpi =
    101.6 × 76.2 mm，子图 display [50,33]–[360,264]）。
    """
    p = profiles.load("lab-publication-v1")
    axes_clip = [0.125, 0.12, 0.775, 0.77]

    def _fig():
        m = _manifest()
        m["size_mm"] = [101.6, 76.2]
        return m

    def _add(m, gid, role, bbox, clip=None):
        el = {
            "gid": gid,
            "role": role,
            "label": gid,
            "draggable": False,
            "bbox": bbox,
            "editable": [],
        }
        if clip is not None:
            el["clip_bbox"] = clip
        m["elements"].append(el)
        return el

    # 1) 裁到子图里的离群散点：不报
    m = _fig()
    _add(m, "axes_0.scatter_0", "scatter", [0.203, 0.505, 774.923, 0.308], axes_clip)
    assert "element-outside-figure" not in _ids(preflight.run(preflight.spec_from_manifest(m), p))

    # 2) 同一个包围盒**没有 clip_bbox**（clip_on=False）：照旧报，而且是阻断级。
    #    这一条与上一条只差 `clip_bbox` 一个键——没有它，第 1 条的「不报」也可能
    #    是这条规则整个不响了。
    m = _fig()
    _add(m, "axes_0.scatter_0", "scatter", [0.203, 0.505, 774.923, 0.308])
    hit = next(
        i
        for i in preflight.run(preflight.spec_from_manifest(m), p)
        if i["id"] == "element-outside-figure"
    )
    assert hit["severity"] == "error"
    assert hit["detail"]["side"] == "right"

    # 3) 裁剪框自己探到图幅外时，落在框内的那部分**仍然**会被图幅切掉——
    #    子图被挪到图幅右边界之外 0.06（≈6.1 mm），裁进去之后照旧超出
    m = _fig()
    _add(m, "axes_0.lines_9", "line", [0.9, 0.3, 774.9, 0.2], [0.9, 0.12, 0.16, 0.77])
    hit = next(
        i
        for i in preflight.run(preflight.spec_from_manifest(m), p)
        if i["id"] == "element-outside-figure"
    )
    assert hit["detail"] == {"overflow_mm": 6.1, "side": "right"}

    # 4) 四边都探出图幅、但整个被子图裁住：一边都不该报。
    #    这一条把**四条边分别**钉住——只造「右边探出」的话，另外三条边的
    #    max/min 写反了都不会有任何用例变红
    m = _fig()
    _add(m, "axes_0.lines_8", "line", [-2.0, -2.0, 4.0, 4.0], axes_clip)
    assert "element-outside-figure" not in _ids(preflight.run(preflight.spec_from_manifest(m), p))

    # 5) 整个被裁掉的元素（一笔墨都没画出来）：不报。
    #    数字是刻意挑的：裁剪框与元素**都在图幅左侧之外**且不相交——不跳过空交集
    #    的话，折出来的框左边是 -0.2，会报出 20.32 mm 的「探出左边」
    m = _fig()
    _add(m, "axes_0.lines_9", "line", [-0.5, 0.3, 0.2, 0.2], [-0.2, 0.12, 0.1, 0.77])
    assert "element-outside-figure" not in _ids(preflight.run(preflight.spec_from_manifest(m), p))

    # 6) 一个**真的被裁到整幅图**的元素画不出图幅外的东西 → 不报。
    #    manifest 那侧对这种框根本不发（`_clip_bbox` 判成「什么都没裁掉」），
    #    这条钉的是规则自己的语义：折进裁剪框之后再量，两侧一致。
    m = _fig()
    _add(m, "axes_0.texts_0", "text", [0.512, -0.379, 0.128, 0.047], [0.0, 0.0, 1.0, 1.0])
    assert "element-outside-figure" not in _ids(preflight.run(preflight.spec_from_manifest(m), p))

    # 7) 读不懂的 clip_bbox 当作「不裁」——盲区宁可多报，绝不静默放行
    m = _fig()
    _add(m, "axes_0.texts_0", "text", [0.512, -0.379, 0.128, 0.047], ["x", None, 1, 1])
    assert "element-outside-figure" in _ids(preflight.run(preflight.spec_from_manifest(m), p))
