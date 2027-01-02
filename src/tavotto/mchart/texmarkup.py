"""公式文字写成 MATLAB 的 TeX 标记：``tavotto_rx.tex`` 的逆。

只写读取端认得、量过字形的那些；其余抛 ``ValueError``，由写回列为未写入。
"""

from __future__ import annotations

import re

SYMBOLS = frozenset(
    "alpha beta gamma delta epsilon theta lambda mu pi rho sigma tau phi chi omega Gamma Delta Theta"
    " Lambda Pi Sigma Phi Omega times pm cdot leftarrow rightarrow leq geq approx infty partial eta"
    " zeta iota kappa nu xi upsilon psi Xi Upsilon Psi propto".split()
)
_SCRIPT = re.compile(r"([\^_])(?:\{((?:[^{}]|\{[^{}]*\})*)\}|([0-9]))")
_FACED = re.compile(r"\\math(rm|it|bf|default)\{([^{}]*)\}")
_FACE = {"it": "\\it", "bf": "\\bf"}


def _faced(face: str, text: str, allowed: str) -> str:
    text = text.replace("\\ ", " ")
    if not re.fullmatch(allowed, text):
        raise ValueError(text)
    return f"{{{_FACE[face]}{{{text}}}}}" if face in _FACE else text


def _script(op: str, body: str) -> str:
    if body == r"\circ" and op == "^":
        return r"^{\circ}"
    found = _FACED.fullmatch(body)
    face, text = found.groups() if found else ("it" if re.search("[A-Za-z]", body) else "", body)
    if not re.fullmatch(r"[A-Za-z0-9+\-.,]+", text):
        raise ValueError(body)
    return f"{{{_FACE[face]}{op}{{{text}}}}}" if face in _FACE else f"{op}{{{text}}}"


def _formula(source: str) -> str:
    done, at = "", 0
    while at < len(source):
        if found := _SCRIPT.match(source, at):
            done += _script(found[1], found[2] if found[2] is not None else found[3])
        elif found := _FACED.match(source, at):
            done += _faced(found[1], found[2], r"[A-Za-z0-9+\-.,' ()=/:]+")
        elif (found := re.compile(r"\\([A-Za-z]+) ?").match(source, at)) and found[1] in SYMBOLS:
            done += f"{{\\{found[1]}}}"  # 花括号隔开后面的字母，免得连成另一个记号
        elif found := re.compile("[0-9]+").match(source, at):
            done += found[0]
        else:
            raise ValueError(source[at:])
        at = found.end()
    return done


def markup(value: str) -> tuple[str, bool]:
    """``value`` → (写进 MATLAB 的文字, 要不要 TeX 解释)。"""
    parts = re.split(r"(?<!\\)\$", value)
    plain = [part.replace("\\$", "$") for part in parts]
    if len(parts) < 3:  # 没有成对的美元号：整句是普通文字
        return "$".join(plain), False
    if len(parts) % 2 == 0 or any(re.search(r"[\\^_{}]", part) for part in plain[::2]):
        raise ValueError(value)  # 公式之外的这几个字符在 TeX 里要转义，读取端不认转义
    return "".join(_formula(p) if i % 2 else plain[i] for i, p in enumerate(parts)), True
