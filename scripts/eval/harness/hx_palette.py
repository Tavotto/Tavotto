"""「标准答案」一套的配色：维护者 2026-11-30 选定的缺省调色板 C（色盲高区分，Okabe–Ito 色相降饱和），按**角色**给色（ADR 0223 §5.2.1）。

出处：设计稿 `tokens-C.json`。两处按维护者「期刊里不要暖色、背景中性」落地：画布 `#FCFBF8`（暖白）→ 评测页白底；文字 / 箭头的略带暖调的灰换成无色偏的灰。
样式变量第 3 期才有，所以这里**逐条写字面值**（`style` / `color`），等有了变量再换成引用。纯标准库。
"""

from __future__ import annotations

STROKE = {"thin": 0.6, "normal": 0.95, "bold": 1.5}
TEXT = "#222222"  # tokens-C 的 #211F1D 略暖，换无色偏的灰
ARROW = "#2B2B2B"  # tokens-C 的 #2E2C29 同理
ROLES = {
    "membrane": {"fill": "#F6D5A6", "line": "#935F21", "stroke": "thin"},
    "membrane_protein": {"fill": "#91B5CF", "line": "#004D84", "stroke": "normal"},
    "soluble": {"fill": "#FFEBF4", "line": "#94426B", "stroke": "normal"},
    "nucleic": {"fill": "#FFFFFF", "line": "#274778", "stroke": "normal"},
    "organelle": {"fill": "#A2C9BB", "line": "#1B654C", "stroke": "normal"},
    "accent": {"fill": "#DA7452", "line": "#752415", "stroke": "normal"},
}


def role_style(role: str) -> dict:
    r = ROLES[role]
    return {"color": r["line"], "fill": r["fill"], "strokePt": STROKE[r["stroke"]]}


def apply(items: list[dict]) -> list[dict]:
    """给一份条目批上色（原地改并返回）：箭头 / 文字按中性槽。已经写了 `style` 的键不覆盖。"""
    for it in items:
        k = it.get("kind")
        if k == "arrow":
            it.setdefault("color", ARROW)
            it.setdefault("strokePt", 1.0)
        elif k == "text":
            it.setdefault("color", TEXT)
    return items
