"""外来风格参考图的 SVG 源（手写，不用我们的图元；ADR 0223 §6.1 的 `style: foreign`）。

画法故意各不相同：扁平图标风、手绘线稿风、教科书 / BioRender 式渐变块面风、深色粗线条风；受体画成 Y 形或椭圆串，膜画成双线带或圆角条，
细胞器画法各异，**与内置部件对不上**。本脚本把 10 份 SVG 写进 `foreign/`；PNG 由 `hx_build_refs.py` 用 `rsvg-convert` 转（开发机工具，不进运行时）。
"""

from __future__ import annotations

import sys
from pathlib import Path

for _stream in (
    sys.stdout,
    sys.stderr,
):  # Windows 上被捕获 / 重定向时钉成 UTF-8（tests/test_windows_regressions.py）
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

OUT = Path(__file__).resolve().parent / "foreign"
F = 'font-family="PingFang SC, Noto Sans SC, Helvetica, sans-serif"'


def svg(body, bg="#ffffff", w=400, h=280):
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w * 2}" height="{h * 2}">'
        f'<rect width="{w}" height="{h}" fill="{bg}"/>{body}</svg>\n'
    )


def T(x, y, s, size=13, fill="#333", anchor="middle", extra=""):
    return f'<text x="{x}" y="{y}" font-size="{size}" fill="{fill}" text-anchor="{anchor}" {F} {extra}>{s}</text>'


def build() -> dict[str, str]:
    files: dict[str, str] = {}
    files["f01-flat-y-receptor"] = svg(f"""
<rect x="30" y="150" width="340" height="14" fill="#ffd166"/><rect x="30" y="178" width="340" height="14" fill="#ffd166"/>
<rect x="30" y="164" width="340" height="14" fill="#fff3cf"/>
<g fill="#118ab2"><rect x="195" y="100" width="10" height="100" rx="4"/><path d="M200 100 L170 55 L184 47 L204 85 L216 47 L230 55 Z"/></g>
<circle cx="200" cy="212" r="12" fill="#06d6a0"/>
{T(262, 70, "受体", 15, "#118ab2")}{T(60, 222, "细胞膜", 15, "#b8860b")}""")
    files["f02-sketch-channel"] = svg(
        f"""
<g fill="none" stroke="#333" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round">
<path d="M20 150 C60 146 90 154 130 150 C150 149 160 151 168 150"/><path d="M20 190 C55 194 95 186 130 191 C150 192 160 190 168 191"/>
<path d="M232 150 C260 153 300 146 380 151"/><path d="M232 191 C270 187 320 194 380 189"/>
<path d="M170 138 C160 150 162 178 168 202 C176 208 188 204 190 196 C186 176 188 160 192 140 C184 132 174 133 170 138 Z"/>
<path d="M230 140 C238 160 236 180 232 202 C224 208 212 204 210 196 C214 178 212 160 208 140 C216 132 226 133 230 140 Z"/>
</g>
<g fill="#e07a5f" stroke="#333" stroke-width="1.8"><circle cx="200" cy="70" r="7"/><circle cx="200" cy="165" r="7"/><circle cx="196" cy="240" r="7"/></g>
<path d="M200 80 L200 150" stroke="#333" stroke-width="2" stroke-dasharray="4 4" fill="none"/>
{T(290, 95, "离子通道", 15, "#333", extra='font-style="italic"')}{T(230, 72, "离子", 13)}{T(40, 130, "细胞外", 13)}{T(40, 222, "细胞内", 13)}""",
        "#fffdf6",
    )
    files["f03-gradient-vesicle"] = svg(f"""
<defs><radialGradient id="g" cx="35%" cy="30%" r="75%"><stop offset="0" stop-color="#fff"/><stop offset=".5" stop-color="#9fd3f0"/><stop offset="1" stop-color="#2a7fb8"/></radialGradient>
<linearGradient id="m" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#f4b183"/><stop offset="1" stop-color="#c55a11"/></linearGradient></defs>
<rect x="20" y="200" width="360" height="26" rx="13" fill="url(#m)"/>
<circle cx="200" cy="90" r="42" fill="url(#g)"/><g fill="#fff" opacity=".9"><circle cx="185" cy="88" r="7"/><circle cx="208" cy="80" r="6"/><circle cx="205" cy="104" r="7"/></g>
<path d="M200 140 L200 190" stroke="#555" stroke-width="3"/><path d="M190 182 L200 196 L210 182 Z" fill="#555"/>
{T(262, 86, "囊泡", 15, "#1f5f8b")}{T(200, 252, "细胞膜", 14, "#8a4b0f")}{T(150, 60, "货物", 12, "#444")}""")
    files["f04-dark-line-nucleus"] = svg(f"""
<g fill="none" stroke="#111" stroke-width="3.2">
<circle cx="200" cy="140" r="90"/><circle cx="200" cy="140" r="78" stroke-width="2"/>
<path d="M150 150 C170 110 190 190 210 140 S240 120 252 150" stroke-width="2.4"/><circle cx="215" cy="125" r="14" stroke-width="2.4"/></g>
<g fill="#111"><circle cx="200" cy="50" r="5"/><circle cx="264" cy="76" r="5"/><circle cx="290" cy="140" r="5"/><circle cx="264" cy="204" r="5"/><circle cx="200" cy="230" r="5"/><circle cx="136" cy="204" r="5"/><circle cx="110" cy="140" r="5"/><circle cx="136" cy="76" r="5"/></g>
{T(330, 60, "核孔", 14, "#111", "start")}<path d="M326 56 L270 74" stroke="#111" stroke-width="1.6"/>
{T(200, 268, "细胞核", 16, "#111")}""")
    files["f05-flat-signalling"] = svg(f"""
<rect x="30" y="140" width="340" height="12" fill="#ffd166"/><rect x="30" y="164" width="340" height="12" fill="#ffd166"/><rect x="30" y="152" width="340" height="12" fill="#fff3cf"/>
<g fill="#118ab2"><rect x="115" y="110" width="9" height="95" rx="4"/><path d="M120 110 L96 70 L108 63 L124 94 L136 63 L148 70 Z"/></g>
<circle cx="120" cy="30" r="13" fill="#ef476f"/><path d="M120 46 L120 62" stroke="#444" stroke-width="3"/><path d="M112 56 L120 68 L128 56 Z" fill="#444"/>
<ellipse cx="270" cy="225" rx="34" ry="22" fill="#06d6a0"/><path d="M126 210 C170 235 200 230 232 226" stroke="#444" stroke-width="3" fill="none"/><path d="M226 218 L240 226 L226 234 Z" fill="#444"/>
<circle cx="318" cy="206" r="10" fill="#ffd166" stroke="#b8860b" stroke-width="2"/>{T(318, 210, "P", 11, "#7a5800")}
{T(160, 40, "配体", 14, "#ef476f", "start")}{T(160, 92, "受体", 14, "#118ab2", "start")}{T(270, 265, "激酶", 14, "#05906e")}{T(60, 200, "胞内", 13, "#777")}""")
    ovals = "".join(
        f'<ellipse cx="{160 + i * 13}" cy="149" rx="6" ry="34" transform="rotate({(-1) ** i * 2} {160 + i * 13} 149)"/>'
        for i in range(7)
    )
    files["f06-sketch-gpcr"] = svg(
        f"""
<g fill="none" stroke="#2b2b2b" stroke-width="2.3" stroke-linecap="round">
<path d="M15 130 C70 126 120 134 150 129"/><path d="M15 168 C70 172 120 164 150 169"/><path d="M250 129 C290 133 340 125 385 130"/><path d="M250 169 C290 165 340 173 385 168"/>
</g>
<g fill="#f6e3c4" stroke="#2b2b2b" stroke-width="2.2">{ovals}</g>
<circle cx="200" cy="55" r="10" fill="#e07a5f" stroke="#2b2b2b" stroke-width="2"/><path d="M200 68 L200 108" stroke="#2b2b2b" stroke-width="2.2" stroke-dasharray="5 3"/>
<g fill="#cde7d8" stroke="#2b2b2b" stroke-width="2"><ellipse cx="170" cy="222" rx="24" ry="16"/><ellipse cx="218" cy="226" rx="14" ry="11"/><ellipse cx="246" cy="214" rx="9" ry="14"/></g>
<path d="M200 190 L196 205" stroke="#2b2b2b" stroke-width="2" stroke-dasharray="4 3"/><path d="M262 222 C300 222 310 222 325 222" stroke="#2b2b2b" stroke-width="2.2" fill="none"/><path d="M322 214 L336 222 L322 230 Z" fill="#2b2b2b"/>
<ellipse cx="358" cy="224" rx="18" ry="13" fill="#f6e3c4" stroke="#2b2b2b" stroke-width="2"/>
{T(236, 58, "配体", 14, "#2b2b2b", "start", 'font-style="italic"')}{T(110, 102, "受体（七次跨膜）", 13, "#2b2b2b")}{T(200, 256, "G 蛋白", 14)}{T(358, 256, "效应酶", 13)}""",
        "#fffdf6",
    )
    files["f07-gradient-mito"] = svg(f"""
<defs><linearGradient id="o" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#ffd9c0"/><stop offset="1" stop-color="#e07a3f"/></linearGradient></defs>
<ellipse cx="190" cy="140" rx="150" ry="80" fill="url(#o)" stroke="#a84e1a" stroke-width="4"/><ellipse cx="190" cy="140" rx="138" ry="68" fill="#fbe9dc" stroke="#c9733a" stroke-width="2"/>
<path d="M100 82 Q100 140 120 140 Q140 140 140 200" fill="none" stroke="#a84e1a" stroke-width="5"/><path d="M180 72 Q180 130 200 130 Q220 130 220 208" fill="none" stroke="#a84e1a" stroke-width="5"/><path d="M262 84 Q262 140 282 140 Q300 140 300 196" fill="none" stroke="#a84e1a" stroke-width="5"/>
<path d="M342 120 L378 90" stroke="#444" stroke-width="3"/><path d="M368 88 L384 84 L376 100 Z" fill="#444"/>
{T(380, 76, "ATP", 15, "#222", "end", 'font-weight="bold"')}{T(190, 262, "线粒体", 16, "#8a3f10")}{T(140, 226, "嵴", 13, "#8a3f10")}""")
    files["f08-flat-cell"] = svg(f"""
<ellipse cx="200" cy="140" rx="165" ry="115" fill="#e8f1fb" stroke="#4a90d9" stroke-width="5"/>
<circle cx="170" cy="135" r="48" fill="#8e7cc3"/><circle cx="170" cy="135" r="20" fill="#5b4a9c"/>
<ellipse cx="270" cy="105" rx="30" ry="14" fill="#f6a05a"/><ellipse cx="290" cy="190" rx="26" ry="12" fill="#f6a05a"/>
<path d="M230 150 C250 135 270 165 285 150" stroke="#2fa37a" stroke-width="9" fill="none" stroke-linecap="round"/><path d="M225 165 C245 150 265 180 280 165" stroke="#2fa37a" stroke-width="9" fill="none" stroke-linecap="round"/>
{T(170, 205, "细胞核", 14, "#5b4a9c")}{T(272, 84, "线粒体", 14, "#c76d1a")}{T(262, 205, "内质网", 14, "#2fa37a")}{T(110, 70, "细胞质", 13, "#4a90d9")}""")
    vs = "".join(
        f'<circle cx="{x}" cy="{y}" r="11" fill="url(#v)" stroke="#b0345c" stroke-width="1.5"/>'
        for x, y in [(110, 60), (160, 72), (215, 64), (255, 70), (285, 56)]
    )
    nt = "".join(
        f'<circle cx="{x}" cy="{y}" r="3.5" fill="#b0345c"/>'
        for x, y in [(150, 128), (190, 134), (230, 130), (205, 150), (170, 152)]
    )
    rc = "".join(
        f'<path d="M{x} 198 L{x} 212 M{x - 7} 198 L{x} 188 L{x + 7} 198" stroke="#7a3d0a" stroke-width="3" fill="none"/>'
        for x in (100, 160, 220, 280)
    )
    files["f09-textbook-synapse"] = svg(f"""
<defs><linearGradient id="a" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#cfe8ff"/><stop offset="1" stop-color="#7fb4e6"/></linearGradient>
<linearGradient id="b" x1="0" y1="1" x2="0" y2="0"><stop offset="0" stop-color="#ffe0b8"/><stop offset="1" stop-color="#f0a860"/></linearGradient>
<radialGradient id="v" cx="35%" cy="30%"><stop offset="0" stop-color="#fff"/><stop offset="1" stop-color="#e86a92"/></radialGradient></defs>
<path d="M40 20 L300 20 L300 90 Q170 120 40 90 Z" fill="url(#a)" stroke="#3a78b5" stroke-width="3"/>
<path d="M30 210 Q180 175 320 210 L320 260 L30 260 Z" fill="url(#b)" stroke="#c9782a" stroke-width="3"/>
{vs}{nt}{rc}
{T(392, 60, "突触前", 14, "#1f4f7f", "end")}{T(392, 160, "突触间隙", 14, "#333", "end")}{T(392, 240, "突触后受体", 14, "#7a3d0a", "end")}""")
    files["f10-dark-line-cascade"] = svg(f"""
<g fill="none" stroke="#111" stroke-width="3">
<path d="M10 200 H100 M140 200 H390"/><path d="M10 222 H100 M140 222 H390"/>
<path d="M100 170 C100 190 140 190 140 170 L140 252 C140 232 100 232 100 252 Z"/>
<circle cx="60" cy="150" r="9"/><path d="M60 159 V190"/>
<circle cx="190" cy="140" r="16"/><circle cx="260" cy="100" r="16"/><circle cx="330" cy="140" r="14"/>
<path d="M140 200 L178 150 M204 128 L246 108 M274 112 L318 134"/>
<circle cx="330" cy="60" r="44" stroke-width="2.4"/><path d="M296 60 C310 40 320 80 332 60 S352 50 362 62" stroke-width="2"/>
<path d="M332 190 L332 112" stroke-dasharray="6 5"/></g>
<path d="M326 112 L332 100 L338 112 Z" fill="#111"/>
{T(60, 128, "配体", 13, "#111")}{T(120, 270, "受体", 13, "#111")}{T(190, 176, "激酶 1", 12)}{T(260, 136, "激酶 2", 12)}{T(330, 172, "激酶 3", 12)}{T(390, 126, "细胞核", 13, "#111", "end")}""")
    return files


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    for k, v in build().items():
        (OUT / f"{k}.svg").write_text(v, encoding="utf-8")
    print("写出", len(build()), "份 SVG ->", OUT)
