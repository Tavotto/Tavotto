"""MATLAB 图表文档适配：提取结果 → chart-model、自动标定、画面核对。

``Refusal`` 带稳定机器码与参数；给用户看的话由显示方按码选。
"""

from __future__ import annotations

import re
import unicodedata

from tavotto.engine.mixedtext import math_runs

TOLERANCE_PT = 0.5


class Refusal(ValueError):
    """``local``：脚本或程序的报错原文，只供本机界面显示，不进参数、日志、诊断与文档。"""

    def __init__(self, reason_code: str, *, local: str = "", **params):
        super().__init__(reason_code, params)
        self.reason_code, self.params = reason_code, params
        self.local_only = {"message": local[:600]} if local else None


def key(text: str) -> str:
    """按文字认领用的归一形：连写拆开、去空白、减号统一；连续的 f 并成一个。

    PDF 抽字把 ``ff`` 这类连写字形读成“f 加一个补出来的空格”，少掉一个字母；两页与来源字串
    都过这一道才对得上。
    """
    text = str(text)
    if "$" in text and (rows := math_runs(text, 1, 1)):
        # 页上的上下标是另起的小字：认领只按基线上那一行
        text = " ".join(run["text"] for row in rows for run in row if "rise" not in run)
    plain = "".join(unicodedata.normalize("NFKC", text).split()).replace("\u2212", "-")
    return re.sub("f+", "f", plain)


def claims(label: str, piece: str) -> bool:
    """页上归一形为 ``piece`` 的一段文字是不是 ``label``：带上下标的一行，页上可能在叠放处断成几段。"""
    whole = key(label)
    return (
        piece == whole
        or bool(piece and "$" in str(label) and math_runs(str(label), 1, 1))
        and (piece in whole)
    )


def need(condition, reason_code: str, **params) -> None:
    if not condition:
        raise Refusal(reason_code, **params)
