"""ADR 0245：提问回答的结构块——规整（纠正而不丢字）、等价 Markdown、开关关着时提示逐字节不变。"""

from __future__ import annotations

import re

import pytest

from tavotto.engine import answerblocks as ab, changeplan as cp


def _all_visible_text(a: dict) -> list[str]:
    """结构块里用户看得到的每一段文字（发回助手的 `say`、配色 id 与色值不算）。"""
    out = [a.get("lead", ""), a.get("note", "")]
    m = a.get("main") or {}
    for it in m.get("items", []):
        out += [it.get(k, "") for k in ("label", "value", "hint", "title", "detail", "name", "why")]
    for f in m.get("fields", []):
        out += [f["label"], *f["options"]]
    out.append(m.get("text", ""))
    out += [n["label"] for n in a.get("next", [])]
    return [s for s in out if s]


CASES = [
    {
        "lead": "还不能直接投：3 项不合格。",
        "main": {
            "kind": "checks",
            "items": [
                {"label": "图宽", "value": "120 mm", "status": "fail", "hint": "单栏 89 mm"},
                {"label": "字号", "value": "6 pt", "status": "warn"},
                {"label": "分辨率", "value": "矢量", "status": "ok"},
            ],
        },
        "next": [{"label": "按 Nature 改", "say": "按 Nature 单栏规格改这张图"}],
        "note": "依据 Nature 作者指南",
    },
    {
        "lead": "把图例移到左上角就不挡了。",
        "main": {
            "kind": "options",
            "items": [
                {
                    "title": "移到左上角",
                    "detail": "那里没有数据",
                    "say": "把图例移到左上角",
                    "recommended": True,
                },
                {
                    "title": "移到图外",
                    "detail": "曲线全部露出",
                    "say": "把图例移到图外右侧",
                    "recommended": True,
                },
            ],
        },
    },
    {
        "lead": "推荐 Okabe–Ito。",
        "main": {
            "kind": "palettes",
            "series": 2,
            "items": [{"id": "okabe-ito", "why": "色盲安全", "recommended": True}],
        },
    },
    {
        "lead": "先定两个参数。",
        "main": {
            "kind": "ask",
            "fields": [{"label": "栏宽", "options": ["单栏", "双栏", "单栏"], "initial": "三栏"}],
            "say": "按 Nature 规格改",
        },
    },
    {
        "lead": "比较均值用 SD。",
        "main": {"kind": "text", "text": "**SD** 说明个体有多分散。\n第二段。"},
    },
]


@pytest.mark.parametrize("raw", CASES)
def test_every_visible_text_survives_into_the_markdown(raw):
    a, md, dropped = ab.clean(raw)
    assert a is not None and not dropped
    flat = md.replace("**", "")
    for s in _all_visible_text(a):
        for line in s.replace("**", "").split("\n"):
            assert line in flat, (line, md)


def test_coerces_instead_of_dropping():
    a, _md, _ = ab.clean(CASES[1])
    # 「推荐」至多一个
    assert [o.get("recommended") for o in a["main"]["items"]] == [True, None]
    a, _md, _ = ab.clean(CASES[3])
    (f,) = a["main"]["fields"]
    assert (
        f["options"] == ["单栏", "双栏"] and f["initial"] == "单栏"
    )  # 去重；默认值不在选项里 → 第一个
    a, _md, _ = ab.clean(
        {
            "lead": "x",
            "main": {
                "kind": "checks",
                "items": [{"label": "字号", "value": "6 pt", "status": "o"}],
            },
        }
    )
    assert a["main"]["items"] == [
        {"label": "字号", "value": "6 pt"}
    ]  # 状态不认识：不带图标，照样显示
    a, _md, _ = ab.clean(
        {"lead": "x", "main": {"kind": "options", "items": [{"title": "移到图外", "detail": "d"}]}}
    )
    assert a["main"]["items"][0]["say"] == "移到图外"  # 没写发回的话：用标题


def test_palette_colors_come_from_the_catalog_and_unknown_ids_are_dropped():
    raw = {
        "lead": "x",
        "main": {
            "kind": "palettes",
            "series": 3,
            "items": [
                {"id": "crameri.oslo", "why": "编的"},
                {"id": "okabe-ito", "why": "w", "colors": ["#000000"]},
            ],
        },
    }
    a, md, dropped = ab.clean(raw)
    assert dropped == ["crameri.oslo"] and "编的" not in md
    (p,) = a["main"]["items"]
    assert p["name"] == "Okabe–Ito" and p["colors"] == [
        "#E69F00",
        "#56B4E9",
        "#009E73",
    ]  # 不认模型写的色值


def test_lead_missing_uses_the_first_line_of_text_without_inventing():
    a, md, _ = ab.clean({"main": {"kind": "text", "text": "只有一句"}})
    assert a == {"lead": "只有一句"} and md == "只有一句"
    assert ab.clean({"main": {"kind": "checks", "items": []}})[0] is None
    assert ab.clean("不是对象")[0] is None


def test_prompt_is_byte_identical_when_off_and_lists_catalog_ids_when_on():
    off = cp.system_prompt("assistant")
    on = cp.system_prompt("assistant", blocks=True)
    assert on.startswith(off) and on != off
    assert cp.system_prompt("review", blocks=True) == cp.system_prompt("review")  # 只对助手来源
    ids = re.search(r"配色目录 id：(.*)", on).group(1).split("、")
    assert ids == ab.palette_ids() and "okabe-ito" in ids


def _manifest():
    return {
        "elements": [{"gid": "t0", "role": "title", "label": "t", "props": []}],
        "size_mm": [80, 60],
    }


def test_validate_question_uses_the_answer_and_derives_reply():
    obj = {"intent": "question", "answer": CASES[0], "reply": "模型另写的话"}
    p = cp.validate_proposal(obj, _manifest(), comment_ids={"a1"}, advice=True, blocks=True)
    assert p["answer"]["lead"] == "还不能直接投：3 项不合格。"
    assert p["reply"].startswith("还不能直接投") and "模型另写的话" not in p["reply"]
    assert p["groups"] == [] and p["unhandled"] == []


def test_validate_falls_back_to_reply_and_ignores_answer_when_off():
    bad = {"intent": "question", "answer": {"main": {"kind": "x"}}, "reply": "1. 文字回答"}
    p = cp.validate_proposal(bad, _manifest(), comment_ids={"a1"}, advice=True, blocks=True)
    assert "answer" not in p and p["reply"] == "1. 文字回答"
    p = cp.validate_proposal(
        {**bad, "answer": CASES[0]}, _manifest(), comment_ids={"a1"}, advice=True
    )
    assert "answer" not in p and p["reply"] == "1. 文字回答"


def test_answer_without_intent_or_groups_counts_as_a_question_only_when_blocks_on():
    obj = {"answer": {"lead": "数据跨 7 个数量级时用对数轴。"}}
    p = cp.validate_proposal(obj, _manifest(), comment_ids={"a1"}, advice=True, blocks=True)
    assert p["intent"] == "question" and p["answer"]["lead"].startswith("数据跨")
    with pytest.raises(ValueError):
        cp.validate_proposal(obj, _manifest(), comment_ids={"a1"}, advice=True)


def test_lead_missing_and_text_is_one_long_paragraph_loses_nothing():
    """Codex #3078：缺结论、解释只有一段且长于结论上限时，不许截掉后半段。"""
    long_sentence = "对" * 100 + "。"
    two = "先说结论：用对数轴。" + "数据跨好几个数量级时，" * 8 + "刻度等距表示倍数。"
    for text in (long_sentence, two, "甲" * 110):
        a, md, _ = ab.clean({"main": {"kind": "text", "text": text}})
        assert a is not None
        shown = a["lead"] + a.get("main", {}).get("text", "")
        assert shown.replace("\n", "") == text
        for piece in (a["lead"], a.get("main", {}).get("text", "")):
            assert piece in md
    a, _, _ = ab.clean({"main": {"kind": "text", "text": two}})
    assert a["lead"] == "先说结论：用对数轴。"


def test_over_long_fields_are_kept_whole_not_cut_at_the_prompt_word_counts():
    """Codex P1（#3110）：提示里的字数是写法要求，规整不按它截断——超长的标题、说明、结论、清单项都原样留到界面和 Markdown 里。"""
    long_title = "把三个处理组的柱子统一成同一种颜色并加深描边让对比更清楚"
    long_hint = "期刊要求误差线在图注里写明是标准差、标准误还是置信区间，并且所有子图保持一致的写法，否则审稿人会追问"
    long_lead = "还不能直接投：误差线没有写明含义，字号偏小，而且三根柱子用了三种默认颜色，看起来像三类不同的东西，建议一并改掉"
    raw = {
        "lead": long_lead,
        "main": {
            "kind": "options",
            "items": [
                {"title": long_title, "detail": long_hint, "say": "统一柱子颜色"},
                {"title": "保持现状", "detail": "不改"},
            ],
        },
        "note": long_hint,
    }
    out, md, _ = ab.clean(raw)
    assert out["lead"] == long_lead and out["note"] == long_hint
    assert (
        out["main"]["items"][0]["title"] == long_title
        and out["main"]["items"][0]["detail"] == long_hint
    )
    for s in (long_title, long_hint, long_lead):
        assert s in md
    checks = {
        "kind": "checks",
        "items": [{"label": long_title, "value": long_hint, "status": "warn", "hint": long_hint}],
    }
    out, md, _ = ab.clean({"lead": "有一处要改。", "main": checks})
    assert out["main"]["items"][0] == {
        "label": long_title,
        "value": long_hint,
        "status": "warn",
        "hint": long_hint,
    }


def test_colormaps_only_with_its_own_switch_and_only_whitelisted_names(monkeypatch):
    # 其余第二期各件 12-21 起、第三期四种 12-22 起默认开：这里都关掉，才能比「与第一期逐字节相同」
    monkeypatch.setattr(
        ab.config,
        "load",
        lambda: {
            "ai": {
                "answer_blocks": {
                    k: False
                    for k in (
                        "point",
                        "tune",
                        "sketch",
                        "vision",
                        "fit",
                        "journals",
                        "steps",
                        "previews",
                        "relations",
                        "tune_live",
                    )
                }
            }
        },
    )
    """第二期色带（ADR 0245）：单独开关；只认可推荐的白名单色图，编的 / 不推荐的（jet）整项去掉计入 dropped；关着时不出主体、提示逐字节同第一期。"""
    raw = {
        "lead": "数据以 0 为中心，用发散色带。",
        "main": {
            "kind": "colormaps",
            "items": [
                {"id": "RdBu_r", "why": "正负对称", "recommended": True},
                {"id": "jet", "why": "彩虹"},
                {"id": "made_up", "why": "?"},
                {"id": "coolwarm", "why": "柔和"},
            ],
        },
    }
    out, md, dropped = ab.clean(raw, colormaps=True)
    assert [c["id"] for c in out["main"]["items"]] == ["RdBu_r", "coolwarm"]
    assert out["main"]["items"][0] == {
        "id": "RdBu_r",
        "family": "diverging",
        "why": "正负对称",
        "recommended": True,
    }
    assert dropped == ["jet", "made_up"]
    assert "RdBu_r" in md and "coolwarm" in md and "正负对称" in md
    off, md_off, _ = ab.clean(raw, colormaps=False)
    assert "main" not in off and md_off == raw["lead"]
    assert (
        ab.prompt_rules(colormaps=False)
        == ab.PROMPT_RULES_HEAD + "- 配色目录 id：" + "、".join(ab.palette_ids()) + "\n"
    )
    on = ab.prompt_rules(colormaps=True)
    assert "`colormaps`" in on and "RdBu_r" in on and "jet" not in on


def test_colormap_whitelist_is_a_subset_of_the_shipped_cmaps():
    from tavotto.engine import colorscale

    assert set(ab.COLORMAPS) <= set(colorscale.CMAPS)
    assert not {"jet", "turbo", "hot"} & set(ab.COLORMAPS)


def test_a_bare_main_as_the_answer_is_wrapped_not_dropped():
    """12-21 评测：模型把 `{"kind": "text", ...}` 直接当 answer（少一层 main）——曾经整段回答消失，现在包回去、解释照常出现。"""
    text = "**SD** 表示个体数据的离散程度，**SEM** = SD/√n。想说明分布用 SD，想比较组间均值用 SEM。"
    out, md, _ = ab.clean({"kind": "text", "text": text})
    assert out is not None and out["lead"] and text.split("。")[0] in md
    assert "SEM" in md and "比较组间均值" in md


def test_palette_item_detail_is_merged_into_why():
    """12-21 评测 hp1：配色项多写了 `detail`，曾经丢字；现在并进说明。"""
    out, md, _ = ab.clean(
        {
            "lead": "推荐这套。",
            "main": {
                "kind": "palettes",
                "series": 3,
                "items": [{"id": "okabe-ito", "why": "色盲友好", "detail": "蓝橙绿分明"}],
            },
        }
    )
    assert out["main"]["items"][0]["why"] == "色盲友好；蓝橙绿分明"
    assert "蓝橙绿分明" in md


def test_colormaps_switch_is_on_unless_explicitly_false(monkeypatch):
    """12-21 起色带默认开：只有 `ai.answer_blocks.colormaps = false` 才关。"""
    for blocks, want in (
        (None, True),
        ({}, True),
        ({"colormaps": "false"}, True),
        ({"colormaps": False}, False),
    ):
        cfg = {"ai": {} if blocks is None else {"answer_blocks": blocks}}
        monkeypatch.setattr(ab.config, "load", lambda cfg=cfg: cfg)
        assert ab.colormaps_enabled() is want


def test_point_keeps_only_gids_in_the_element_table():
    """指向元素（第二期）：gid 只认当前元素表里的；编的去掉 gid、计入 dropped，那一行照常留着；开关关着一律不带 gid。"""
    raw = {
        "lead": "两处要改。",
        "main": {
            "kind": "checks",
            "items": [
                {"label": "图例", "value": "压住数据", "status": "warn", "gid": "legend0"},
                {"label": "刻度", "value": "6 pt", "status": "warn", "gid": "made_up"},
            ],
        },
    }
    out, _md, dropped = ab.clean(raw, point=True, gids={"legend0", "ax0"})
    assert [c.get("gid") for c in out["main"]["items"]] == ["legend0", None]
    assert dropped == ["gid:made_up"]
    off, _, dropped_off = ab.clean(raw, point=False, gids={"legend0"})
    assert all("gid" not in c for c in off["main"]["items"]) and dropped_off == []
    opts = {
        "lead": "移走图例。",
        "main": {
            "kind": "options",
            "items": [{"title": "移到左上", "detail": "", "gid": "legend0"}],
        },
    }
    o, _, _ = ab.clean(opts, point=True, gids={"legend0"})
    assert o["main"]["items"][0]["gid"] == "legend0"


def test_tune_keeps_numbers_and_says_them_in_markdown():
    raw = {
        "lead": "刻度字号偏小。",
        "main": {
            "kind": "tune",
            "items": [
                {"label": "刻度字号", "unit": "pt", "from": 6, "to": 7, "sample": "text"},
                {"label": "线宽", "unit": "furlong", "to": 1.25, "sample": "dots"},
                {"label": "坏的", "to": "七"},
            ],
            "say": "按这些数值改",
        },
    }
    out, md, _ = ab.clean(raw, tune=True)
    assert out["main"] == {
        "kind": "tune",
        "items": [
            {"label": "刻度字号", "to": 7.0, "unit": "pt", "from": 6.0, "sample": "text"},
            {"label": "线宽", "to": 1.25, "unit": ""},
        ],
        "say": "按这些数值改",
    }
    assert "**刻度字号**：6 pt → 7 pt" in md and "**线宽**：1.25" in md
    # 开关关着：不出这种卡片，字照样留下
    off, md, dropped = ab.clean(raw, tune=False)
    assert off["main"]["kind"] == "text" and "**刻度字号**：6 pt → 7 pt" in md
    assert dropped == ["main:tune"]


def test_sketch_only_known_ids_only_with_text():
    text = {
        "lead": "SD 看个体、SEM 看均值。",
        "main": {"kind": "text", "text": "SEM = SD/√n。"},
        "sketch": "sd-sem",
    }
    assert ab.clean(text, sketch=True)[0]["sketch"] == "sd-sem"
    assert "sketch" not in ab.clean(text, sketch=False)[0]
    assert "sketch" not in ab.clean({**text, "sketch": "made-up"}, sketch=True)[0]
    checks = {
        "lead": "x",
        "main": {"kind": "checks", "items": [{"label": "a", "value": "b"}]},
        "sketch": "sd-sem",
    }
    assert "sketch" not in ab.clean(checks, sketch=True)[0]


def test_phase2_rules_appear_unless_their_switch_is_explicitly_off(monkeypatch):
    """12-21 起第二期各件默认开（c-d63a2b2477）：提示里都有；某件显式 false 时只去掉那一条。"""
    monkeypatch.setattr(ab.config, "load", lambda: {"ai": {}})
    on = ab.prompt_rules()
    for needle in ("指向元素", "`tune`", "示意图", "`colormaps`"):
        assert needle in on
    for name, needle in (
        ("point", "指向元素"),
        ("tune", "`tune`"),
        ("sketch", "示意图"),
        ("colormaps", "`colormaps`"),
    ):
        monkeypatch.setattr(
            ab.config, "load", lambda name=name: {"ai": {"answer_blocks": {name: False}}}
        )
        r = ab.prompt_rules()
        assert needle not in r and all(
            n in r for n in ("指向元素", "`tune`", "示意图", "`colormaps`") if n != needle
        )


def test_sketch_written_inside_main_is_still_used():
    """12-21 评测：模型几乎总把 sketch 写进 main 里——照样认。"""
    out, _md, _ = ab.clean(
        {"lead": "x", "main": {"kind": "text", "text": "SEM = SD/√n。", "sketch": "sd-sem"}},
        sketch=True,
    )
    assert out["sketch"] == "sd-sem" and "sketch" not in out["main"]


def test_tune_targets_are_all_or_nothing_and_need_their_switch(monkeypatch):
    good = [{"gid": "a", "prop": "fontsize"}, {"gid": "b", "prop": "fontsize"}]

    def one(targets, live=True):
        main = {"kind": "tune", "items": [{"label": "字号", "to": 8, "targets": targets}]}
        out, _, dropped = ab.clean(
            {"lead": "x", "main": main}, gids=frozenset("ab"), tune=True, tune_live=live
        )
        return out["main"]["items"][0].get("targets"), dropped

    assert one([*good, good[0]]) == (good, [])
    assert one(good, live=False) == (None, [])
    assert one([good[0], {"gid": "zz", "prop": "fontsize"}]) == (None, ["gid:zz"])
    assert one(good * 9)[0] is None and one("a")[0] is None and one([{"gid": "a"}])[0] is None
    monkeypatch.setattr(ab.config, "load", lambda: {})
    assert ab.TUNE_LIVE_RULE in ab.prompt_rules(), "评测后默认开"
    monkeypatch.setattr(ab.config, "load", lambda: {"ai": {"answer_blocks": {"tune_live": False}}})
    assert ab.TUNE_LIVE_RULE not in ab.prompt_rules()


def test_tune_targets_one_level_up_count_only_for_a_single_value():
    row, tg = {"label": "字号", "to": 8}, [{"gid": "a", "prop": "fontsize"}]
    for n, want in ((1, tg), (2, None)):
        main = {"kind": "tune", "items": [dict(row) for _ in range(n)], "targets": tg}
        out, _, _ = ab.clean(
            {"lead": "x", "main": main}, gids=frozenset("a"), tune=True, tune_live=True
        )
        assert [it.get("targets") for it in out["main"]["items"]] == [want] * n


# --------------------------------------------------------------------------- 主体画不成卡片：字留下、记一条
@pytest.mark.parametrize(
    ("main", "texts", "mark"),
    [
        (
            {"kind": "table", "items": [{"label": "字号", "value": "5 pt"}]},
            ["字号", "5 pt"],
            "main:table",
        ),
        (
            {"kind": "table", "rows": [["字号", 5], ["线宽", "0.5 pt"]]},
            ["字号 | 5", "线宽 | 0.5 pt"],
            "main:table",
        ),
        ({"kind": "explain", "text": "很长的解释"}, ["很长的解释"], "main:explain"),
        ({"text": "漏写了种类"}, ["漏写了种类"], "main:dict"),
        ("直接写成一段话", ["直接写成一段话"], "main:str"),
        ([{"label": "字号", "value": "5 pt"}, "线太细"], ["字号", "5 pt", "线太细"], "main:list"),
        (
            {"kind": "tune", "items": [{"label": "字号", "to": "七号"}]},
            ["字号", "七号"],
            "main:tune",
        ),
        (
            {"kind": "ask", "fields": [{"label": "栏宽", "options": "单栏或双栏"}]},
            ["栏宽"],
            "main:ask",
        ),
        (
            {"kind": "palettes", "items": [{"name": "蓝橙", "why": "分得清"}]},
            ["蓝橙", "分得清"],
            "main:palettes",
        ),
        ({"kind": "steps", "items": ["只有一步"]}, ["只有一步"], "main:steps"),
    ],
)
def test_a_body_that_cannot_be_a_card_keeps_its_words(main, texts, mark):
    a, md, dropped = ab.clean({"lead": "结论。", "main": main})
    assert a["lead"] == "结论。" and a["main"]["kind"] == "text"
    for s in texts:
        assert s in a["main"]["text"].replace("**", "") and s in md.replace("**", "")
    assert dropped == [mark]


def test_loose_body_never_shows_machine_fields_or_invented_items():
    main = {
        "kind": "table",
        "items": [{"label": "字号", "gid": "ax0.t", "prop": "fontsize", "say": "改字号"}],
    }
    _, md, _ = ab.clean({"lead": "x", "main": main})
    assert "字号" in md and not any(s in md for s in ("ax0.t", "fontsize", "改字号"))
    # 编造的配色画不出也叫不出名字：照旧整项去掉；「程序算数」的主体不收模型自己写的数字
    for bad in (
        {"kind": "palettes", "items": [{"id": "nope", "why": "色盲安全"}]},
        {"kind": "vision"},
        {"kind": "fit", "items": [{"label": "单栏", "value": "4.5 pt"}]},
    ):
        a, md, dropped = ab.clean({"lead": "x", "main": bad})
        assert a == {"lead": "x"} and md == "x" and not any(d.startswith("main:") for d in dropped)


def test_plain_string_items_and_numeric_values_stay_on_the_card():
    a, md, dropped = ab.clean(
        {
            "lead": "x",
            "main": {"kind": "checks", "items": ["线太细", {"label": "字号", "value": 5}]},
        }
    )
    assert a["main"]["items"] == [{"label": "线太细", "value": ""}, {"label": "字号", "value": "5"}]
    assert "1. **线太细**\n2. **字号**：5" in md and not dropped
    a, _, _ = ab.clean(
        {"lead": "x", "main": {"kind": "options", "items": ["移到图外", {"detail": "移到左上角"}]}}
    )
    assert [o["title"] for o in a["main"]["items"]] == ["移到图外", "移到左上角"]


def test_loose_body_without_a_lead_is_not_split_into_a_conclusion():
    a, _, _ = ab.clean({"main": ["字号太小", "线太细"]})
    assert a == {"lead": "", "main": {"kind": "text", "text": "- 字号太小\n- 线太细"}}


@pytest.mark.parametrize("answer", ["直接写成一段话。", ["一条"], {"text": "漏了外层"}])
def test_an_answer_without_its_wrapper_reaches_the_user_unless_there_is_a_reply(answer):
    word = (
        answer
        if isinstance(answer, str)
        else (answer[0] if isinstance(answer, list) else "漏了外层")
    )
    p = cp.validate_proposal(
        {"answer": answer}, _manifest(), comment_ids={"a1"}, advice=True, blocks=True
    )
    assert word in p["reply"] and p["unhandled"] == []
    p = cp.validate_proposal(
        {"intent": "question", "answer": answer, "reply": "模型写的整段"},
        _manifest(),
        comment_ids={"a1"},
        advice=True,
        blocks=True,
    )
    assert p["reply"] == "模型写的整段" and "answer" not in p
