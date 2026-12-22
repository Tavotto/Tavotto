"""更新日志生成器（scripts/build_release_notes.py，ADR 0232 §二 / §五）的看护。

两头都要钉：
* 仓库里真实的来源——待发片段全是 v2、每个已生成的版本与来源逐字一致（手改生成物会红）；
* 生成规则——分组、安全修复置顶并标注、亮点与 intro 的校验、collect 不收坏片段。
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_release_notes as B  # noqa: E402


def frag(
    level="fix",
    area="canvas",
    en="Fixed a thing",
    zh="修好了一件事",
    body_en="Body.",
    body_zh="正文。",
    extra="",
):
    return (
        f"---\nlevel: {level}\narea: {area}\n{extra}---\n"
        f"## [en] {en}\n\n{body_en}\n\n## [zh] {zh}\n\n{body_zh}\n"
    )


INTRO = """date: 2026-12-22
intro:
  en: One paragraph.
  zh-CN: 一段总述。
highlights: [{hl}]
"""


@pytest.fixture
def notes(tmp_path):
    d = tmp_path / "release-notes"
    (d / "unreleased").mkdir(parents=True)
    (d / "unreleased" / "README.md").write_text("说明\n", encoding="utf-8")
    return d


def release(notes, items: dict[str, str], hl="", tag="v9.9.9", intro=None):
    src = notes / tag / "items"
    src.mkdir(parents=True)
    for name, text in items.items():
        (src / f"{name}.md").write_text(text, encoding="utf-8")
    (notes / tag / "intro.yml").write_text(intro or INTRO.format(hl=hl), encoding="utf-8")
    return tag


# ───────────────────────────────────────────── 仓库里的真实来源


class TestRepository:
    def test_pending_fragments_and_generated_releases_are_consistent(self):
        assert B.check() == []

    def test_check_flags_a_hand_edited_output(self, notes):
        tag = release(notes, {"a": frag()})
        B.cmd_build(tag, notes)
        assert B.check(notes) == []
        out = notes / f"{tag}.zh-CN.md"
        out.write_text(out.read_text(encoding="utf-8") + "手改的一行\n", encoding="utf-8")
        assert any("与来源不一致" in p for p in B.check(notes))

    def test_check_flags_a_missing_output(self, notes):
        tag = release(notes, {"a": frag()})
        B.cmd_build(tag, notes)
        (notes / f"{tag}.notes.json").unlink()
        assert any("缺" in p and "notes.json" in p for p in B.check(notes))

    def test_check_tolerates_a_legacy_pending_fragment_but_lists_it(self, notes):
        """过渡：开着的 PR 带的旧片段不让合并队列红；collect 才拦（见 TestCollect）。"""
        (notes / "unreleased" / "old.md").write_text("## Title\n\nBody\n", encoding="utf-8")
        legacy: list[str] = []
        assert B.check(notes, legacy=legacy) == []
        assert [Path(x).name for x in legacy] == ["old.md"]

    def test_check_flags_a_broken_v2_pending_fragment(self, notes):
        (notes / "unreleased" / "bad.md").write_text(frag(area="nowhere"), encoding="utf-8")
        assert any("bad.md" in p and "v2" in p for p in B.check(notes))

    def test_check_flags_an_unknown_highlight(self, notes):
        release(notes, {"a": frag()}, hl="nope")
        assert any("nope" in p for p in B.check(notes))


# ───────────────────────────────────────────── 生成规则


class TestGenerate:
    def test_groups_in_order_and_security_first_in_fixed(self, notes):
        tag = release(
            notes,
            {
                "a-fix": frag("fix", "canvas", "Fix A", "修复甲"),
                "b-sec": frag("security", "platform", "Sec B", "安全乙"),
                "c-new": frag("feature", "assistant", "New C", "新功能丙"),
                "d-brk": frag("breaking", "export", "Breaking D", "须知丁"),
                "e-imp": frag("improvement", "canvas", "Improve E", "改进戊"),
            },
        )
        out = B.generate(tag, notes)
        en = out[notes / f"{tag}.md"]
        order = [
            en.index(s) for s in ("## Before you upgrade", "## New", "## Improved", "## Fixed")
        ]
        assert order == sorted(order)
        fixed = en[en.index("## Fixed") :]
        assert fixed.index("**Security: Sec B.**") < fixed.index("**Fix A.**")
        zh = out[notes / f"{tag}.zh-CN.md"]
        assert "**安全：安全乙。**" in zh and zh.startswith("# Tavotto 9.9.9 更新日志")
        doc = json.loads(out[notes / f"{tag}.notes.json"])
        assert [i["id"] for i in doc["items"]] == ["d-brk", "c-new", "e-imp", "b-sec", "a-fix"]

    def test_area_subsections_only_when_a_group_spans_areas(self, notes):
        tag = release(
            notes,
            {
                "a": frag("fix", "canvas", "One", "一"),
                "b": frag("fix", "canvas", "Two", "二"),
                "c": frag("feature", "canvas", "Three", "三"),
                "d": frag("feature", "export", "Four", "四"),
            },
        )
        en = B.generate(tag, notes)[notes / f"{tag}.md"]
        fixed = en[en.index("## Fixed") :]
        new = en[en.index("## New") : en.index("## Fixed")]
        assert "###" not in fixed
        assert "### Canvas and drawing" in new and "### Export, sharing and projects" in new

    def test_item_order_and_area_order_from_intro(self, notes):
        intro = INTRO.format(hl="") + "area_order: [export]\nitem_order: [z]\n"
        tag = release(
            notes,
            {"a": frag("fix", "canvas"), "y": frag("fix", "export"), "z": frag("fix", "canvas")},
            intro=intro,
        )
        doc = json.loads(B.generate(tag, notes)[notes / f"{tag}.notes.json"])
        assert [i["id"] for i in doc["items"]] == ["y", "z", "a"]

    def test_lead_punctuation_and_list_bodies(self, notes):
        tag = release(
            notes,
            {
                "a": frag(en="Already ends?", zh="已经有句号。"),
                "b": frag(
                    en="List body", zh="列表正文", body_en="- one\n- two", body_zh="- 一\n- 二"
                ),
            },
        )
        out = B.generate(tag, notes)
        en, zh = out[notes / f"{tag}.md"], out[notes / f"{tag}.zh-CN.md"]
        assert "**Already ends?** Body." in en and "**已经有句号。** 正文。" in zh
        assert "**List body.**\n\n- one" in en

    def test_summary_is_bilingual_chinese_first_with_links(self, notes):
        tag = release(
            notes,
            {
                "a": frag("feature", en="Shiny", zh="新东西"),
                "b": frag("breaking", en="Renamed", zh="改名了"),
            },
            hl="a",
        )
        s = B.generate(tag, notes)[notes / f"{tag}.summary.md"]
        assert s.index("亮点") < s.index("Highlights")
        assert "- **新东西**" in s and "- **Shiny**" in s
        assert "### 升级前须知\n\n- 改名了" in s and "### Before you upgrade\n\n- Renamed" in s
        assert f"/blob/{tag}/docs/release-notes/{tag}.zh-CN.md" in s

    def test_notes_json_shape(self, notes):
        tag = release(notes, {"a": frag()}, hl="a")
        doc = json.loads(B.generate(tag, notes)[notes / f"{tag}.notes.json"])
        assert doc["schema"] == 1 and doc["version"] == "9.9.9" and doc["date"] == "2026-12-22"
        assert doc["intro"] == {"en": "One paragraph.", "zh-CN": "一段总述。"}
        assert doc["highlights"] == ["a"]
        assert doc["items"][0] == {
            "id": "a",
            "level": "fix",
            "area": "canvas",
            "title": {"en": "Fixed a thing", "zh-CN": "修好了一件事"},
            "body": {"en": "Body.", "zh-CN": "正文。"},
        }
        assert set(doc["labels"]["levels"]) == set(B.LEVELS)
        assert set(doc["labels"]["areas"]) == set(B.AREAS)
        assert doc["links"]["zh-CN"].endswith(f"{tag}.zh-CN.md")

    @pytest.mark.parametrize(
        ("intro", "needle"),
        [
            ("date: 2026-12-22\nintro:\n  en: x\n", "intro.zh-CN"),
            ("date: tomorrow\nintro:\n  en: x\n  zh-CN: 一\n", "date"),
            ("date: 2026-12-22\nintro:\n  en: x\n  zh-CN: 一\nextra: 1\n", "未知的键"),
            ("date: 2026-12-22\nintro:\n  en: x\n  zh-CN: 一\narea_order: [nowhere]\n", "nowhere"),
        ],
    )
    def test_intro_problems_are_named(self, notes, intro, needle):
        tag = release(notes, {"a": frag()}, intro=intro)
        with pytest.raises(B.NotesError, match=needle):
            B.generate(tag, notes)

    def test_bad_item_is_named(self, notes):
        tag = release(notes, {"a": frag(), "bad": "## Title\n\nBody\n"})
        with pytest.raises(B.NotesError, match="bad.md"):
            B.generate(tag, notes)

    def test_bad_tag(self, notes):
        with pytest.raises(B.NotesError):
            B.generate("1.0.4", notes)


class TestCollect:
    def test_moves_fragments_and_writes_intro_with_candidates(self, notes):
        (notes / "unreleased" / "a.md").write_text(
            frag(extra="highlight: true\n"), encoding="utf-8"
        )
        (notes / "unreleased" / "b.md").write_text(frag(), encoding="utf-8")
        assert B.cmd_collect("v9.9.9", notes) == 0
        assert sorted(p.name for p in (notes / "unreleased").iterdir()) == ["README.md"]
        assert sorted(p.name for p in (notes / "v9.9.9" / "items").iterdir()) == ["a.md", "b.md"]
        intro = (notes / "v9.9.9" / "intro.yml").read_text(encoding="utf-8")
        assert "  - a\n" in intro and "  - b\n" not in intro

    def test_refuses_to_move_anything_when_one_fragment_is_v1(self, notes):
        (notes / "unreleased" / "a.md").write_text(frag(), encoding="utf-8")
        (notes / "unreleased" / "old.md").write_text("## Title\n\nBody\n", encoding="utf-8")
        with pytest.raises(B.NotesError, match="old.md"):
            B.cmd_collect("v9.9.9", notes)
        assert (notes / "unreleased" / "a.md").exists()
        assert not (notes / "v9.9.9").exists()

    def test_collect_then_build_then_pending_gate_is_clean(self, notes):
        """发版 PR 走完 collect + build 之后，打 tag 前的待发片段闸必须是绿的。"""
        sys.path.insert(0, str(ROOT / "scripts"))
        import check_pending_release_notes as P

        (notes / "UNRELEASED.md").write_text("<!-- 说明 -->\n", encoding="utf-8")
        (notes / "unreleased" / "a.md").write_text(frag(), encoding="utf-8")
        assert P.main(["--pending", str(notes / "UNRELEASED.md")]) == 1
        B.cmd_collect("v9.9.9", notes)
        assert P.main(["--pending", str(notes / "UNRELEASED.md")]) == 0


def test_real_pending_fragments_parse(tmp_path):
    """真实片段走一遍 collect + build（在副本上），生成物要能产出。"""
    d = tmp_path / "rn"
    shutil.copytree(B.NOTES_DIR / "unreleased", d / "unreleased")
    # 过渡期树上容着的旧片段 collect 不收（发版人改成 v2 才收），这里同样跳过，
    # 否则一个带旧片段的 PR 进合并队列就会让这条用例红。
    for f in (d / "unreleased").glob("*.md"):
        if f.name not in B.FRAGMENT_IGNORED and B.is_legacy_fragment(f.read_text(encoding="utf-8")):
            f.unlink()
    if len(list((d / "unreleased").glob("*.md"))) <= 1:
        pytest.skip("当前没有待发片段")
    B.cmd_collect("v9.9.9", d)
    intro = d / "v9.9.9" / "intro.yml"
    intro.write_text(INTRO.format(hl=""), encoding="utf-8")
    out = B.generate("v9.9.9", d)
    assert all(text.strip() for text in out.values())


def test_real_pending_fragments_parse_tolerates_legacy(tmp_path, monkeypatch):
    """树上容着的旧片段不让真实片段用例红（合并队列过渡期）。"""
    src = tmp_path / "src"
    shutil.copytree(B.NOTES_DIR / "unreleased", src / "unreleased")
    (src / "unreleased" / "zz-legacy.md").write_text(
        "## Old style\n\nEnglish only.\n", encoding="utf-8"
    )
    (src / "unreleased" / "zz-new.md").write_text(frag(), encoding="utf-8")
    monkeypatch.setattr(B, "NOTES_DIR", src)
    test_real_pending_fragments_parse(tmp_path / "work")


def test_release_dir_without_intro_is_reported(notes):
    """intro.yml 被删的版本仍要被检查：报缺来源，不悄悄跳过。"""
    (notes / "unreleased" / "a.md").write_text(frag(), encoding="utf-8")
    B.cmd_collect("v9.9.9", notes)
    (notes / "v9.9.9" / "intro.yml").write_text(INTRO.format(hl=""), encoding="utf-8")
    B.cmd_build("v9.9.9", notes)
    assert B.check(notes) == []
    (notes / "v9.9.9" / "intro.yml").unlink()
    problems = B.check(notes)
    assert any("intro.yml" in p for p in problems), problems


class TestReleaseAssets:
    def _notes_json(self, notes, version, date="2026-12-22"):
        doc = {"schema": 1, "version": version, "date": date, "items": []}
        (notes / f"v{version}.notes.json").write_text(json.dumps(doc), encoding="utf-8")

    def test_before_structured_notes_it_is_a_no_op(self, notes, tmp_path):
        assert B.cmd_release_assets("v1.0.3", tmp_path / "out", notes) == 0
        assert not (tmp_path / "out").exists()

    @pytest.mark.parametrize("tag", ["v1.0.4", "v1.1.0", "v2.0.0"])
    def test_from_1_0_4_a_missing_notes_json_fails(self, notes, tmp_path, tag):
        with pytest.raises(B.NotesError, match="notes.json"):
            B.cmd_release_assets(tag, tmp_path / "out", notes)

    def test_copies_notes_and_writes_an_index_up_to_this_release(self, notes, tmp_path):
        for v in ("1.0.4", "1.0.5", "1.0.10", "1.1.0"):
            self._notes_json(notes, v)
        out = tmp_path / "out"
        assert B.cmd_release_assets("v1.0.10", out, notes) == 0
        assert json.loads((out / "notes.json").read_text(encoding="utf-8"))["version"] == "1.0.10"
        index = json.loads((out / "notes-index.json").read_text(encoding="utf-8"))
        assert index["schema"] == 1
        assert [v["version"] for v in index["versions"]] == ["1.0.10", "1.0.5", "1.0.4"]

    def test_version_mismatch_fails(self, notes, tmp_path):
        self._notes_json(notes, "1.0.5")
        (notes / "v1.0.4.notes.json").write_text(
            (notes / "v1.0.5.notes.json").read_text(encoding="utf-8"), encoding="utf-8"
        )
        with pytest.raises(B.NotesError, match="对不上"):
            B.cmd_release_assets("v1.0.4", tmp_path / "out", notes)


def test_generated_since_is_the_same_in_the_docs_only_classifier():
    """同源：生成器从哪一版起管更新日志，docs-only 快车道就从哪一版起不收（两处各自独立运行）。"""
    sys.path.insert(0, str(ROOT / "scripts" / "ci"))
    import docs_scope

    assert docs_scope.GENERATED_SINCE == B.GENERATED_SINCE
