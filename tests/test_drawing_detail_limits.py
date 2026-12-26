"""持续增长的复杂绘稿从真实请求预算走到整稿复核。无网络、无演示账户。"""

from __future__ import annotations

import json

import pytest

from tavotto.engine import ai_structured, changeplan as cp, drawdetail, svgdraw, vectorplan

PAGE = {"w": 180, "h": 128}
EMPTY = {"page": PAGE, "objects": []}
INSTRUCTION = "保留每个不同的剖面以及各自的显微结构。高光沿弧面，标签置于剖面下方。"
PREPARE = svgdraw.detail_source


def sections(n: int = 12):
    # 反复画不同的接触面和内部纹理。压力输入只在测试中生成，不送入产品提示词。
    board = ["<svg viewBox='0 0 180 128' font-family='Arial'>"]
    pieces = []
    for i in range(n):
        x, y = 6 + 43 * (i % 4), 6 + 40 * (i // 4)
        board.append(f"<g id='Cut_{i}' transform='translate({x} {y})'>")
        board.append("<path d='M0 0H38V30H0Z' fill='#efecea' stroke='#8d9091' stroke-width='.18'/>")
        for j in range(19):
            pos = round(1.2 + 1.96 * j, 2)
            h = 7 + ((j + i) % 5) / 2
            board.append(
                f"<path d='M{pos:g} 0.7q0.6 2 0 4t0 {h:g}' fill='none' stroke='#8d9091' "
                "stroke-width='0.25' stroke-linecap='round'/>"
            )
        board.append(f"<g id='Inside_{i}' data-detail='Section {i}, contact at y=18'/>")
        board.append(f"<text x='0' y='35' font-size='3' fill='#334347'>Section {i}</text></g>")
        lines = []
        for j in range(20):
            left = 1 + j * 1.85
            height = 17 + ((j * 3 + i) % 8) / 2
            lines.append(
                f"<path d='M{left:g} 29q-1 -4 0 -7L{left:g} {height:g}' "
                "fill='none' stroke='#497674' stroke-width='.45'/>"
            )
        pieces.append({"id": f"Inside_{i}", "svg": "".join(lines)})
    board.append("</svg>")
    return "".join(board), {"parts": pieces[::-1]}


def test_long_drawing_uses_one_detail_answer_and_retains_every_section_after_review(monkeypatch):
    sheet, fill = sections()
    assert len(sheet) <= drawdetail.MAX_SHEET_CHARS
    assert sum(len(p["svg"]) for p in fill["parts"]) <= drawdetail.MAX_FILL_CHARS
    assert drawdetail.MAX_PARTS == len(fill["parts"])
    calls = []
    responses = [
        {"ops": [{"op": "draw_svg", "svg": sheet}]},
        fill,
        {"edits": [{"old": ">Section 11<", "new": ">End section<"}]},
        {"edits": [{"old": fill["parts"][0]["svg"], "new": ""}]},
    ]

    def model(system, user, validate, conn, limits, **kw):
        size = len(system) + len(user)
        assert size <= limits.max_input_chars
        assert INSTRUCTION in user
        answer = ai_structured.parse_json_object(json.dumps(responses[len(calls)]))
        calls.append((size, limits.max_input_chars))
        return ai_structured.StructuredResult(True, validate(answer), attempts=1)

    monkeypatch.setattr(cp.drawhost, "licensed", lambda: True)
    monkeypatch.setattr(cp, "_RESOLVE", lambda *a, **kw: ({"kind": "test"}, "", ""))
    monkeypatch.setattr(cp, "_CALL", model)
    result = cp.ask_vector_edits(INSTRUCTION, EMPTY, draw=True)
    art = result["drawing"]
    assert len(art["svg"]) > cp.MODEL_MAX_INPUT_CHARS
    assert calls[0][1] == calls[1][1] == cp.MODEL_MAX_INPUT_CHARS
    assert art["instances"] == {f"Inside_{i}": 1 for i in range(12)}
    update = cp.revise_drawing(art, result, INSTRUCTION, EMPTY)
    assert update["drawing"]["svg"] == art["svg"].replace(">Section 11<", ">End section<")
    assert update["drawing"]["instances"] == art["instances"]
    assert calls[2][0] > cp.MODEL_MAX_INPUT_CHARS
    # 第二次审图抹掉最后一整个区而标签和背景还在，须保留第一次改好的整稿。
    again = cp.revise_drawing(update["drawing"], update, INSTRUCTION, EMPTY)
    assert again is update and len(calls) == 4
    proposal = vectorplan.plan(EMPTY, update["ops"])
    assert proposal["ok"] and len(proposal["objects"]) == 12 * (1 + 19 + 20 + 1)
    assert sum(o.get("text") == "End section" for o in proposal["objects"]) == 1
    assert EMPTY["objects"] == []


def test_length_limits_allow_the_last_character_and_reject_the_next():
    sheet, fill = sections(1)
    pad = drawdetail.MAX_SHEET_CHARS - len(sheet)
    sheet = sheet.replace("</svg>", " " * pad + "</svg>")
    request = drawdetail.read(sheet, PREPARE)
    data = fill["parts"][0]
    data["svg"] = data["svg"].ljust(drawdetail.MAX_FILL_CHARS)
    ok = drawdetail.complete(request, fill, PREPARE)
    assert ok["instances"] == {"Inside_0": 1}
    with pytest.raises(ValueError, match="too long"):
        drawdetail.read(sheet.replace("</svg>", " </svg>"), PREPARE)
    data["svg"] += " "
    with pytest.raises(ValueError, match="detail source"):
        drawdetail.complete(request, fill, PREPARE)


def test_count_and_name_limits_are_per_sheet():
    group = "<g data-detail='contact face' id='{}'/>"
    with pytest.raises(ValueError, match="count"):
        drawdetail.read(
            "<svg>" + "".join(group.format(f"a{i}") for i in range(13)) + "</svg>", PREPARE
        )
    name = "切" * drawdetail.MAX_NAME_CHARS
    assert drawdetail.read("<svg>" + group.format(name) + "</svg>", PREPARE).parts[0].name == name
    with pytest.raises(ValueError, match="id or description"):
        drawdetail.read("<svg>" + group.format(name + "面") + "</svg>", PREPARE)
