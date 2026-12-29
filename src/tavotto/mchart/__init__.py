"""MATLAB 图表文档适配：提取结果 → chart-model、自动标定、画面核对。

``Refusal`` 带稳定机器码与参数；给用户看的话由显示方按码选。
"""

from __future__ import annotations

TOLERANCE_PT = 0.5


class Refusal(ValueError):
    def __init__(self, reason_code: str, **params):
        super().__init__(reason_code, params)
        self.reason_code, self.params = reason_code, params


def need(condition, reason_code: str, **params) -> None:
    if not condition:
        raise Refusal(reason_code, **params)
