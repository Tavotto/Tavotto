"""参考图定义（第 1 期 30 张）。**标准答案以原生元素为主**（ADR 0223 §一修订）：形状 / 箭头 / 文字，按语义命名、进同一个示意图框、全部锚点定位
（根零件锚在框左上角，其余锚在已有零件上），颜色按角色取调色板 C；**不用内置图元**。内置图元只在少数题里作可选项（`items_glyph`，见 `hx_refs_glyph.py`）。

两类参考图：`native`（我们用原生零件画的）与 `foreign`（手写 SVG，`hx_foreign_svgs.py`；`items` 是我们用原生零件对它做的最接近的近似，`expect` 是图里实际有的组成清单）。
三档：simple 10 / medium 10 / complex 10；foreign 10 张（simple 4 / medium 3 / complex 3）。
"""

from __future__ import annotations

import hx_refs_glyph
from hx_common import A, frame as _frame
from hx_native import (
    O,
    arrow,
    beads,
    blob,
    channel,
    dot,
    lab,
    ln,
    membrane,
    mito,
    nucleus,
    pump,
    receptor,
    shp,
    stack,
)

PAGE = {"w": 120, "h": 80}
REFS: list[dict] = []
_GLYPH = {r["id"]: r["items"] for r in hx_refs_glyph.REFS}


def frame(title):
    return _frame(title, at=(3, 8), size=(114, 68))


def flat(*parts):
    out = []
    for p in parts:
        out += p if isinstance(p, list) else [p]
    return out


def ref(rid, tier, title, describe, items, *, glyph_from=None, **extra):
    r = {
        "id": rid,
        "tier": tier,
        "title": title,
        "describe": describe,
        "style": "native",
        "items": items,
        **extra,
    }
    if glyph_from:
        r["items_glyph"] = _GLYPH[glyph_from]
    REFS.append(r)


def fref(rid, tier, title, describe, style_note, items, expect):
    REFS.append(
        {
            "id": rid,
            "tier": tier,
            "title": title,
            "describe": describe,
            "style": "foreign",
            "style_note": style_note,
            "svg": f"foreign/{rid}.svg",
            "items": items,
            "expect": expect,
        }
    )


# ------------------------------------------------------------------ 场景（native 与 foreign 的近似共用）
def sc_receptor(title, rec_label="受体", mem_label="细胞膜", extra_ligand=False):
    items = [
        frame(title),
        *membrane("mem", O(24, 32), 66),
        *receptor("rec", "mem", 0.5, 66),
        lab("t_rec", rec_label, A("rec_head", "e", (2.5, 0))),
        lab("t_mem", mem_label, A("mem", "sw", (0, 3)), "nw"),
    ]
    if extra_ligand:
        items += [
            dot("lig", A("rec_head", "n", (0, -12)), 3.6, "accent"),
            arrow("bind", A("lig", "s", (0, 0.5)), A("rec_head", "n", (0, -0.5))),
            lab("t_lig", "配体", A("lig", "e", (2.2, 0))),
        ]
    return items


def sc_channel(title, side_labels=False, ion_label="Na+", ch_label="离子通道"):
    items = [
        frame(title),
        *membrane("mem", O(24, 30), 66),
        *channel("ch", "mem", 0.5, 66),
        dot("ion_out", A("mem", "n", (0, -14)), 3.6, "soluble"),
        dot("ion_in", A("mem", "s", (0, 14)), 3.6, "soluble"),
        arrow("flow", A("ion_out", "s", (0, 0.5)), A("ion_in", "n", (0, -0.5))),
        lab("t_ion", ion_label, A("ion_out", "e", (2.2, 0))),
        lab("t_ch", ch_label, A("mem", "s", (8, 4)), "nw"),
    ]
    if side_labels:
        items += [
            lab("t_out", "细胞外", A("mem", "nw", (-2, -8)), "se"),
            lab("t_in", "细胞内", A("mem", "sw", (-2, 8)), "ne"),
        ]
    return items


def sc_vesicle(title, cargo_label=False):
    items = [
        frame(title),
        *membrane("mem", O(24, 46), 66),
        blob("ves", A("mem", "n", (0, -22)), 11, 11, "organelle"),
        dot("cargo", A("ves", "center"), 4.0, "accent"),
        arrow("move", A("ves", "s", (0, 0.5)), A("mem", "n", (0, -1))),
        lab("t_ves", "囊泡", A("ves", "e", (2.2, 0))),
        lab("t_mem", "细胞膜", A("mem", "sw", (0, 3)), "nw"),
    ]
    if cargo_label:
        items.append(lab("t_cargo", "货物", A("ves", "w", (-2.2, 0)), "e"))
    return items


def sc_nucleus(title, pore_label=False):
    items = [
        frame(title),
        *nucleus("nuc", O(57, 32), 34),
        lab("t_nuc", "细胞核", A("nuc", "s", (0, 2)), "n"),
    ]
    if pore_label:
        items.append(lab("t_pore", "核孔", A("nuc_pore2", "e", (3, -6))))
    return items


def sc_kinase(title, kin_name="激酶"):
    return [
        frame(title),
        *membrane("mem", O(20, 22), 60),
        *receptor("rec", "mem", 0.3, 60),
        dot("lig", A("rec_head", "n", (0, -10)), 3.6, "accent"),
        arrow("bind", A("lig", "s", (0, 0.5)), A("rec_head", "n", (0, -0.5))),
        blob("kin", A("rec_foot", "s", (22, 8)), 10, 7, "soluble"),
        dot("p", A("kin", "ne", (1.5, -1.5)), 2.4, "accent"),
        arrow("act", A("rec_foot", "e", (0.5, 1)), A("kin", "w", (-0.5, 0))),
        lab("t_lig", "配体", A("lig", "e", (2.2, 0))),
        lab("t_rec", "受体", A("rec_head", "e", (2.5, 0))),
        lab("t_kin", kin_name, A("kin", "s", (0, 2)), "n"),
    ]


def gpcr_parts(name, mem, fx, length, block="细胞膜"):
    out = []
    for i in range(5):
        at = A(mem, "nw", (fx * length - 5.6 + i * 2.8, 2.6))
        out.append(shp(f"{name}{i + 1}", "rect", at, (1.8, 9.5), "membrane_protein", block=block))
    return out


def sc_gpcr(title, enzyme="效应酶", g_label="G 蛋白", rec_label="GPCR"):
    return [
        frame(title),
        *membrane("mem", O(12, 22), 60),
        *gpcr_parts("gp", "mem", 0.4, 60),
        dot("lig", A("gp3", "n", (0, -12)), 3.6, "accent"),
        arrow("bind", A("lig", "s", (0, 0.5)), A("gp3", "n", (0, -0.5))),
        blob("g1", A("gp3", "s", (-4, 14)), 7, 6, "soluble"),
        blob("g2", A("g1", "e", (3.2, 0.5)), 5, 5, "soluble"),
        blob("g3", A("g2", "e", (3.0, -1.5)), 3.5, 5.5, "soluble"),
        arrow("act1", A("gp3", "s", (0, 0.5)), A("g1", "n", (0, -0.5))),
        blob("enz", A("g3", "e", (22, 2)), 8, 7, "soluble"),
        arrow("act2", A("g3", "e", (0.5, 0)), A("enz", "w", (-0.5, 0))),
        lab("t_lig", "配体", A("lig", "e", (2.2, 0))),
        lab("t_rec", rec_label, A("gp5", "ne", (2, -3)), "sw"),
        lab("t_g", g_label, A("g1", "s", (4, 2)), "n"),
        lab("t_enz", enzyme, A("enz", "s", (0, 2)), "n"),
    ]


def sc_mito(title):
    return [
        frame(title),
        *mito("mito", O(48, 34), 40),
        blob("atp", A("mito", "e", (16, -12)), 4, 4, "soluble"),
        arrow("out", A("mito", "e", (-1, -4)), A("atp", "sw", (-0.5, 0.5))),
        lab("t_mito", "线粒体", A("mito", "s", (0, 3)), "n"),
        lab("t_cr", "嵴", A("mito_crista2", "n", (0, -3)), "s"),
        lab("t_atp", "ATP", A("atp", "e", (2, 0))),
    ]


def sc_cell(title, cyt_label=False):
    items = [
        frame(title),
        shp("cell", "ellipse", O(57, 34), (76, 54), "organelle", fill="#E6F0EC"),
        *nucleus("nuc", A("cell", "center", (-14, -4)), 20),
        *mito("m1", A("cell", "center", (14, -12)), 18),
        *stack("er", A("cell", "center", (-6, 12)), 16, 3, block="内质网"),
        blob("rib", A("cell", "center", (22, 12)), 5, 4.5, "soluble"),
        lab("t_nuc", "细胞核", A("nuc", "w", (-20, 0)), "e"),
        arrow("p_nuc", A("t_nuc", "e", (0.8, 0)), A("nuc", "w", (-0.8, 0))),
        lab("t_mito", "线粒体", A("m1", "e", (20, 0))),
        arrow("p_mito", A("t_mito", "w", (-0.8, 0)), A("m1", "e", (0.8, 0))),
        lab("t_er", "内质网", A("cell", "s", (-6, 2)), "n"),
        arrow("p_er", A("t_er", "n", (0, -0.8)), A("er3", "s", (0, 0.8))),
    ]
    if cyt_label:
        items += [
            lab("t_cyt", "细胞质", A("cell", "e", (2, 14))),
        ]
    return items


def sc_synapse(title, post_label="突触后"):
    out = [
        frame(title),
        shp("pre", "ellipse", O(50, 20), (44, 24), "organelle", block="突触前", fill="#E6F0EC"),
        dot("v1", A("pre", "center", (-12, -2)), 5, "soluble", block="突触前"),
        dot("v2", A("pre", "center", (0, 2)), 5, "soluble", block="突触前"),
        dot("v3", A("pre", "center", (12, -2)), 5, "soluble", block="突触前"),
        shp(
            "post", "rect", A("pre", "s", (0, 14)), (54, 6), "membrane", attach="n", block="突触后"
        ),
    ]
    for i, dx in enumerate((-16, 0, 16)):
        out.append(
            shp(
                f"rec{i + 1}",
                "triangle",
                A("post", "n", (dx, 0.2)),
                (4.0, 3.6),
                "membrane_protein",
                attach="s",
                block="突触后",
            )
        )
        out.append(dot(f"nt{i + 1}", A("post", "n", (dx, -8)), 1.8, "accent", block="突触间隙"))
    out += [
        lab("t_pre", "突触前", A("pre", "ne", (2, 2))),
        lab("t_cleft", "突触间隙", A("post", "ne", (2, -8))),
        lab("t_post", post_label, A("post", "e", (2, 0))),
    ]
    return out


def sc_cascade(title):
    return [
        frame(title),
        *membrane("mem", O(4, 46), 44),
        *receptor("rec", "mem", 0.3, 44),
        dot("lig", A("rec_head", "n", (0, -9)), 3.6, "accent"),
        arrow("bind", A("lig", "s", (0, 0.5)), A("rec_head", "n", (0, -0.5))),
        blob("k1", A("rec_foot", "e", (12, -6)), 7, 6, "soluble"),
        blob("k2", A("k1", "e", (12, -10)), 7, 6, "soluble"),
        blob("k3", A("k2", "e", (12, 10)), 7, 6, "soluble"),
        arrow("a1", A("rec_foot", "ne", (0, 0)), A("k1", "w", (-0.5, 0))),
        arrow("a2", A("k1", "e", (0.5, 0)), A("k2", "w", (-0.5, 0))),
        arrow("a3", A("k2", "e", (0.5, 0)), A("k3", "w", (-0.5, 0))),
        *nucleus("nuc", O(92, 18), 24, pores=False),
        arrow("a4", A("k3", "e", (0.5, 0)), A("nuc", "s", (0, 0.5))),
        lab("t_lig", "配体", A("lig", "e", (2.2, 0))),
        lab("t_k1", "激酶 1", A("k1", "s", (0, 2)), "n"),
        lab("t_k2", "激酶 2", A("k2", "n", (0, -2)), "s"),
        lab("t_k3", "激酶 3", A("k3", "s", (0, 2)), "n"),
        lab("t_nuc", "细胞核", A("nuc", "n", (0, -2)), "s"),
    ]


# ------------------------------------------------------------------ simple（10 = 4 native + 2 补 + 4 foreign）
ref(
    "s01-single-receptor",
    "simple",
    "单个受体",
    "画一个受体插在细胞膜上，标出「受体」和「细胞膜」。",
    sc_receptor("受体与细胞膜"),
    glyph_from="s01-single-receptor",
)
ref(
    "s02-ion-channel",
    "simple",
    "离子通道",
    "画一个离子通道插在细胞膜上，通道开着，一个钠离子从胞外穿过通道进入胞内，标出「离子通道」。",
    sc_channel("离子通道"),
)
ref(
    "s03-transporter",
    "simple",
    "转运蛋白",
    "画一个转运蛋白插在细胞膜上，一个小分子底物从胞外一侧被运到胞内一侧，标出「转运蛋白」和「底物」。",
    [
        frame("转运蛋白"),
        *membrane("mem", O(24, 34), 66),
        *pump("tp", "mem", 0.5, 66),
        dot("sub", A("mem", "n", (0, -16)), 4.4, "soluble"),
        arrow("go", A("sub", "s", (0, 0.5)), A("mem", "n", (0, -1))),
        lab("t_sub", "底物", A("sub", "e", (2.5, 0))),
        lab("t_tp", "转运蛋白", A("mem", "s", (8, 4)), "nw"),
    ],
)
ref(
    "s04-vesicle",
    "simple",
    "囊泡与载物",
    "画一个带货物的囊泡靠近细胞膜，用箭头表示它向膜移动，标出「囊泡」和「细胞膜」。",
    sc_vesicle("囊泡运输"),
)
ref(
    "n01-ligand-receptor",
    "simple",
    "配体结合受体",
    "画一个配体结合到细胞膜上的受体，用箭头表示结合，标出「配体」和「受体」。",
    sc_receptor("配体结合", extra_ligand=True),
)
ref(
    "n02-antibody-antigen",
    "simple",
    "抗体与抗原",
    "画一个抗体，两条臂各结合一个抗原，标出「抗体」和「抗原」。",
    [
        frame("抗体识别"),
        dot("ab_hinge", O(57, 34), 2.6, "soluble"),
        ln(
            "ab_stem",
            A("ab_hinge", "center", (0, 11)),
            A("ab_hinge", "center"),
            role="soluble",
            stroke=2.4,
        ),
        ln(
            "ab_arm_l",
            A("ab_hinge", "center"),
            A("ab_hinge", "center", (-9, -11)),
            role="soluble",
            stroke=2.4,
        ),
        ln(
            "ab_arm_r",
            A("ab_hinge", "center"),
            A("ab_hinge", "center", (9, -11)),
            role="soluble",
            stroke=2.4,
        ),
        blob("ag1", A("ab_hinge", "center", (-11.5, -14)), 5.5, 5.5, "accent"),
        blob("ag2", A("ab_hinge", "center", (11.5, -14)), 5.5, 5.5, "accent"),
        lab(
            "t_ab",
            "抗体",
            A("ab_stem", "s", (0, 0)) if False else A("ab_hinge", "center", (0, 13)),
            "n",
        ),
        lab("t_ag1", "抗原", A("ag1", "n", (0, -2)), "s"),
        lab("t_ag2", "抗原", A("ag2", "n", (0, -2)), "s"),
    ],
)

# ------------------------------------------------------------------ medium
ref(
    "m01-egfr-three-step",
    "medium",
    "配体—受体—激酶三步通路",
    "画「配体结合 → 二聚化 → 胞内磷酸化」的最小机理图：细胞膜上两个受体，各结合一个 EGF，两个受体靠拢，胞内侧各标一个磷酸（P），再把这一步写成「胞内磷酸化」。",
    [
        frame("EGFR 信号"),
        *membrane("mem", O(20, 34), 74),
        *receptor("r1", "mem", 0.3, 74),
        *receptor("r2", "mem", 0.7, 74),
        dot("lig1", A("r1_head", "n", (0, -9)), 3.6, "accent"),
        dot("lig2", A("r2_head", "n", (0, -9)), 3.6, "accent"),
        arrow("bind1", A("lig1", "s", (0, 0.5)), A("r1_head", "n", (0, -0.5))),
        arrow("bind2", A("lig2", "s", (0, 0.5)), A("r2_head", "n", (0, -0.5))),
        lab("t_lig1", "EGF", A("lig1", "e", (2.2, 0))),
        lab("t_lig2", "EGF", A("lig2", "e", (2.2, 0))),
        arrow("dim", A("r1_head", "e", (1, 0)), A("r2_head", "w", (-1, 0))),
        lab("t_dim", "二聚化", A("dim", "n", (0, -2)), "s"),
        dot("p1", A("r1_foot", "s", (0, 3)), 2.6, "accent"),
        dot("p2", A("r2_foot", "s", (0, 3)), 2.6, "accent"),
        lab("t_p1", "P", A("p1", "e", (1.8, 0))),
        lab("t_p2", "P", A("p2", "e", (1.8, 0))),
        lab("t_phos", "胞内磷酸化", A("mem", "s", (0, 17)), "n"),
    ],
    glyph_from="m01-egfr-three-step",
)
ref(
    "m02-gpcr-cascade",
    "medium",
    "GPCR 激活 G 蛋白",
    "画 GPCR 通路：配体结合细胞膜上的 GPCR，GPCR 激活膜内侧的 G 蛋白，G 蛋白再激活一个激酶，用箭头串起来并标出名称。",
    sc_gpcr("GPCR 信号", enzyme="激酶"),
)
ref(
    "m03-ion-gradient",
    "medium",
    "通道与泵的离子梯度",
    "画细胞膜上一个离子通道和一个转运蛋白，胞外有较多钠离子、胞内较少，用箭头表示钠离子经通道顺浓度进入、转运蛋白把它运出，并标出「胞外」「胞内」。",
    [
        frame("离子梯度"),
        *membrane("mem", O(16, 32), 82),
        *channel("ch", "mem", 0.25, 82),
        *pump("tp", "mem", 0.75, 82),
        dot("o1", A("mem", "n", (-30, -14)), 3.2, "soluble"),
        dot("o2", A("mem", "n", (-16, -8)), 3.2, "soluble"),
        dot("o3", A("mem", "n", (22, -14)), 3.2, "soluble"),
        dot("o4", A("mem", "n", (34, -8)), 3.2, "soluble"),
        dot("i1", A("mem", "s", (-18, 14)), 3.2, "soluble"),
        arrow("in", A("o2", "s", (0, 0.5)), A("i1", "n", (0, -0.5))),
        arrow("out", A("mem", "n", (22, -1)), A("o3", "s", (0, 0.5))),
        lab("t_out", "胞外", A("mem", "nw", (-2, -16)), "se"),
        lab("t_in", "胞内", A("mem", "sw", (-2, 16)), "ne"),
    ],
    glyph_from="m03-ion-gradient",
)
ref(
    "n03-integrin-actin",
    "medium",
    "整合素连接细胞骨架",
    "画细胞膜上的整合素，外侧结合一个胞外基质配体，内侧连着一条肌动蛋白丝，标出名称。",
    [
        frame("整合素"),
        *membrane("mem", O(24, 22), 66),
        *receptor("ig", "mem", 0.5, 66, dimer=True),
        dot("ecm", A("ig_head", "n", (0, -10)), 4.0, "soluble"),
        arrow("a1", A("ecm", "s", (0, 0.5)), A("ig_head", "n", (0, -0.5))),
        *beads("act", A("ig_foot", "s", (-18, 9)), 10, 4.2, step=3.8),
        arrow("a2", A("ig_foot", "s", (0, 0.5)), A("act5", "n", (0, -0.5))),
        lab("t_ig", "整合素", A("ig_head2", "e", (2, 0))),
        lab("t_ecm", "基质配体", A("ecm", "e", (2.5, 0))),
        lab("t_act", "肌动蛋白丝", A("act5", "s", (0, 3)), "n"),
    ],
)
ref(
    "n04-transcription",
    "medium",
    "转录与翻译",
    "画基因表达：转录因子结合 DNA，转录出 mRNA，mRNA 再被核糖体翻译；用箭头串起来并标出名称。",
    [
        frame("基因表达"),
        *beads("dna", O(14, 16), 6, 4.0, "nucleic", step=5.0),
        blob("tf", A("dna3", "n", (0, -1)), 8, 7, "nucleic", attach="s"),
        *beads("mr", O(14, 46), 6, 4.0, "nucleic", step=5.0),
        arrow("a1", A("dna5", "s", (0, 1)), A("mr1", "n", (4, -1))),
        blob("rb", O(88, 44), 9, 7, "soluble"),
        arrow("a2", A("mr6", "e", (1, 0)), A("rb", "w", (-1, 0))),
        lab("t_tf", "转录因子", A("tf", "n", (0, -1)), "s"),
        lab("t_mr", "mRNA", A("mr3", "s", (0, 3)), "n"),
        lab("t_rb", "核糖体", A("rb", "s", (0, 2)), "n"),
        lab("t_a1", "转录", A("a1", "e", (2, 0))),
        lab("t_a2", "翻译", A("a2", "n", (0, -2)), "s"),
    ],
)
ref(
    "n05-ubiquitin-proteasome",
    "medium",
    "泛素—蛋白酶体降解",
    "画泛素标记降解：一个酶把泛素挂到底物蛋白上，被标记的底物进入蛋白酶体；标出名称。",
    [
        frame("泛素降解"),
        blob("e3", O(14, 34), 11, 8, "soluble"),
        blob("sub", O(48, 34), 9, 7, "soluble"),
        dot("ub1", A("sub", "n", (-1.5, -3)), 2.8, "accent", attach="s"),
        dot("ub2", A("sub", "n", (2.5, -4)), 2.8, "accent", attach="s"),
        *stack("pr", O(86, 22), 9, 4, "soluble", h=3.2, gap=1.2),
        arrow("a1", A("e3", "e", (0.5, 0)), A("sub", "w", (-0.5, 0))),
        arrow("a2", A("sub", "e", (0.5, 0)), A("pr2", "w", (-0.5, 4))),
        lab("t_e3", "E3 酶", A("e3", "s", (0, 2)), "n"),
        lab("t_ub", "泛素", A("ub2", "n", (0, -1.5)), "s"),
        lab("t_sub", "底物", A("sub", "s", (0, 2)), "n"),
        lab("t_pr", "蛋白酶体", A("pr4", "s", (0, 3)), "n"),
    ],
)
ref(
    "n06-synapse",
    "medium",
    "化学突触",
    "画一个化学突触：突触前释放囊泡里的递质，递质经突触间隙结合突触后受体；标出「突触前」「突触间隙」「突触后」。",
    sc_synapse("突触"),
)

# ------------------------------------------------------------------ complex
ref(
    "c01-cell-organelles",
    "complex",
    "带细胞核与线粒体的细胞",
    "画一个细胞的剖面：细胞里有细胞核、线粒体、内质网，各标出名称。",
    sc_cell("细胞与细胞器"),
    glyph_from="c01-cell-organelles",
)
ref(
    "c02-rtk-to-nucleus",
    "complex",
    "受体 → 激酶 → 细胞核",
    "画一条从膜到核的信号通路：配体结合膜上的受体二聚体，激活一个激酶，激酶传到细胞核里的转录因子；各部分标出名称。",
    [
        frame("信号到转录"),
        *membrane("mem", O(4, 38), 40),
        *receptor("rec", "mem", 0.5, 40),
        dot("lig", A("rec_head", "n", (0, -11)), 3.6, "accent"),
        arrow("bind", A("lig", "s", (0, 0.5)), A("rec_head", "n", (0, -0.5))),
        blob("kin", A("rec_foot", "e", (16, 2)), 9, 7, "soluble"),
        arrow("act", A("rec_foot", "e", (0.5, 0)), A("kin", "w", (-0.5, 0))),
        *nucleus("nuc", O(88, 28), 38, pores=False),
        *beads("dna", A("nuc", "center", (-8, 4)), 3, 4.5, "nucleic", step=6.0),
        blob("tf", A("dna2", "n", (0, -1)), 6, 5.5, "nucleic", attach="s"),
        arrow("enter", A("kin", "e", (0.5, 0)), A("nuc", "w", (-0.5, 8))),
        lab("t_lig", "配体", A("lig", "e", (2.2, 0))),
        lab("t_rec", "受体", A("rec_head", "e", (2.5, 0))),
        lab("t_kin", "激酶", A("kin", "n", (0, -2)), "s"),
        lab("t_nuc", "细胞核", A("nuc", "n", (0, -2)), "s"),
        lab("t_tf", "转录因子", A("nuc", "s", (0, 2)), "n"),
        arrow("p_tf", A("t_tf", "n", (0, -0.8)), A("tf", "s", (0, 0.8))),
    ],
    glyph_from="c02-rtk-to-nucleus",
)
ref(
    "c03-secretory-pathway",
    "complex",
    "内质网—高尔基体—囊泡—质膜",
    "画分泌通路：内质网把蛋白送到高尔基体，高尔基体释放囊泡，囊泡运到细胞膜；各结构标出名称，并用箭头表示方向。",
    [
        frame("分泌通路"),
        *stack("er", O(6, 10), 24, 3, block="内质网"),
        *stack("gol", O(48, 8), 22, 4, "organelle", block="高尔基体"),
        blob("ves", O(86, 28), 9, 9, "organelle"),
        *membrane("mem", O(28, 54), 70),
        arrow("a1", A("er2", "e", (1, 0)), A("gol2", "w", (-1, 0))),
        arrow("a2", A("gol2", "e", (1, 0)), A("ves", "nw", (-0.5, -0.5))),
        arrow("a3", A("ves", "s", (0, 0.5)), A("mem", "n", (20, -1))),
        lab("t_er", "内质网", A("er3", "s", (0, 2)), "n"),
        lab("t_gol", "高尔基体", A("gol4", "s", (0, 2)), "n"),
        lab("t_ves", "囊泡", A("ves", "e", (2.2, 0))),
        lab("t_mem", "细胞膜", A("mem", "sw", (0, 3)), "nw"),
    ],
)
ref(
    "n07-virus-infection",
    "complex",
    "病毒感染细胞",
    "画病毒感染细胞：病毒靠近细胞，细胞里有细胞核和核糖体，各标出名称并用箭头表示感染方向。",
    [
        frame("病毒感染"),
        shp("vir", "ellipse", O(14, 30), (12, 12), "organelle", block="病毒"),
        *[
            ln(
                f"vir_spike{i + 1}",
                A("vir", "center", (6.0 * cx, 6.0 * sy)),
                A("vir", "center", (9.2 * cx, 9.2 * sy)),
                role="organelle",
                block="病毒",
            )
            for i, (cx, sy) in enumerate(
                [(1, 0), (0.5, 0.87), (-0.5, 0.87), (-1, 0), (-0.5, -0.87), (0.5, -0.87)]
            )
        ],
        shp("cell", "ellipse", O(76, 32), (58, 42), "organelle", fill="#E6F0EC"),
        *nucleus("nuc", A("cell", "center", (-8, -4)), 18),
        blob("rb", A("cell", "center", (16, 8)), 5, 4.5, "soluble"),
        arrow("inf", A("vir", "e", (10, 0)), A("cell", "w", (-0.5, 0))),
        lab("t_vir", "病毒", A("vir", "s", (0, 11)), "n"),
        lab("t_cell", "细胞", A("cell", "n", (0, -2)), "s"),
        lab("t_nuc", "细胞核", A("cell", "s", (-14, 4)), "n"),
        arrow("p_nuc", A("t_nuc", "n", (0, -1)), A("nuc", "s", (0, 0.5))),
        lab("t_rb", "核糖体", A("cell", "s", (14, 4)), "n"),
        arrow("p_rb", A("t_rb", "n", (0, -1)), A("rb", "s", (0, 0.5))),
    ],
)
ref(
    "n08-nucleus-to-ribosome",
    "complex",
    "核内转录、胞质翻译",
    "画细胞核里的染色体转录出 mRNA，mRNA 出核后被胞质里的两个核糖体翻译；标出名称。",
    [
        frame("核质分工"),
        *nucleus("nuc", O(30, 32), 40, pores=False),
        ln(
            "chr_a",
            A("nuc", "center", (-5, -7)),
            A("nuc", "center", (5, 7)),
            role="nucleic",
            stroke=2.6,
            block="染色体",
        ),
        ln(
            "chr_b",
            A("nuc", "center", (5, -7)),
            A("nuc", "center", (-5, 7)),
            role="nucleic",
            stroke=2.6,
            block="染色体",
        ),
        *beads("mr", A("nuc", "e", (4, 0)), 6, 4.0, "nucleic", step=5.0),
        arrow("a1", A("nuc", "e", (-6, 0)), A("mr1", "w", (-1, 0))),
        blob("rb1", A("mr6", "e", (12, -9)), 8, 6.5, "soluble"),
        blob("rb2", A("mr6", "e", (12, 9)), 8, 6.5, "soluble"),
        arrow("a2", A("mr6", "e", (1, -1)), A("rb1", "w", (-0.5, 0))),
        arrow("a3", A("mr6", "e", (1, 1)), A("rb2", "w", (-0.5, 0))),
        lab("t_nuc", "细胞核", A("nuc", "s", (0, 2)), "n"),
        lab("t_chr", "染色体", A("nuc", "n", (0, -2)), "s"),
        lab("t_mr", "mRNA", A("mr3", "s", (0, 3)), "n"),
        lab("t_rb", "核糖体", A("rb2", "s", (0, 2)), "n"),
    ],
)
ref(
    "n09-cytoskeleton-transport",
    "complex",
    "细胞骨架上的囊泡运输",
    "画囊泡沿微管运输：微管从中心体伸出，囊泡沿微管移动，下方有一条肌动蛋白丝；标出名称。",
    [
        frame("骨架运输"),
        shp("cen", "rect", O(10, 26), (3.0, 10.0), "organelle", block="中心体"),
        shp(
            "cen2",
            "rect",
            A("cen", "sw", (0, 0)),
            (10.0, 3.0),
            "organelle",
            attach="nw",
            block="中心体",
        ),
        *beads("mt", A("cen", "e", (4, 2)), 7, 5.0, step=5.2),
        blob("ves", A("mt4", "n", (0, -8)), 8, 8, "organelle"),
        arrow("go", A("ves", "e", (1, 0)), A("ves", "e", (15, 0))),
        *beads("act", O(30, 54), 6, 5.0, "organelle", step=5.2),
        lab("t_cen", "中心体", A("cen2", "s", (0, 2)), "n"),
        lab("t_mt", "微管", A("mt3", "s", (0, 3)), "n"),
        lab("t_ves", "囊泡", A("ves", "n", (0, -1.5)), "s"),
        lab("t_act", "肌动蛋白丝", A("act3", "s", (0, 3)), "n"),
    ],
)
ref(
    "n10-membrane-proteins",
    "complex",
    "膜上四类蛋白",
    "画一段细胞膜，膜上有 GPCR、受体酪氨酸激酶、离子通道和转运蛋白各一个，在膜上方分别标出名称。",
    [
        frame("膜蛋白"),
        *membrane("mem", O(14, 34), 86),
        *gpcr_parts("gp", "mem", 0.14, 86),
        *receptor("rt", "mem", 0.36, 86),
        *channel("ic", "mem", 0.6, 86),
        *pump("tp", "mem", 0.84, 86),
        lab("t_gp", "GPCR", A("gp3", "n", (0, -4)), "s"),
        lab("t_rt", "RTK", A("rt_head", "n", (0, -2)), "s"),
        lab("t_ic", "离子通道", A("ic_l", "n", (4, -4)), "s"),
        lab("t_tp", "转运蛋白", A("tp_l", "n", (4, -4)), "s"),
    ],
)

# ================================================================== foreign：手写 SVG 的参考图；items = 我们用原生零件的近似
REC = "text:受体"
fref(
    "f01-flat-y-receptor",
    "simple",
    "Y 形受体（扁平）",
    "画一个受体插在细胞膜上，标出「受体」和「细胞膜」。",
    "扁平图标风，膜是双线色带，受体画成 Y 形",
    sc_receptor("受体与细胞膜"),
    ["text:受体", "text:细胞膜"],
)
fref(
    "f02-sketch-channel",
    "simple",
    "离子通道（手绘）",
    "画一个离子通道插在细胞膜上，一个离子从细胞外穿过通道到细胞内，标出「离子通道」「细胞外」「细胞内」。",
    "手绘线稿风，膜是两条抖动的线，通道是两个对开的块",
    sc_channel("离子通道", side_labels=True, ion_label="离子"),
    ["text:离子", "text:离子通道", "text:细胞外", "text:细胞内", "arrow"],
)
fref(
    "f03-gradient-vesicle",
    "simple",
    "囊泡靠近膜（渐变）",
    "画一个带货物的囊泡朝细胞膜移动，标出「囊泡」「货物」「细胞膜」。",
    "渐变块面风，膜是圆角橙色条，囊泡是高光球",
    sc_vesicle("囊泡", cargo_label=True),
    ["text:囊泡", "text:货物", "text:细胞膜", "arrow"],
)
fref(
    "f04-dark-line-nucleus",
    "simple",
    "带核孔的细胞核（深色线条）",
    "画一个细胞核，核膜上有核孔，核内有染色质，标出「细胞核」和「核孔」。",
    "深色粗线条风，双圆环 + 黑点核孔",
    sc_nucleus("细胞核", pore_label=True),
    ["text:细胞核", "text:核孔"],
)
fref(
    "f05-flat-signalling",
    "medium",
    "配体—受体—激酶（扁平）",
    "画配体结合膜上的受体，受体激活胞内的激酶，激酶上带一个磷酸；标出名称。",
    "扁平图标风，圆点配体、Y 形受体、椭圆激酶",
    sc_kinase("信号"),
    ["text:配体", "text:受体", "text:激酶", "arrow", "arrow"],
)
fref(
    "f06-sketch-gpcr",
    "medium",
    "七次跨膜受体与 G 蛋白（手绘）",
    "画 GPCR 通路：配体结合七次跨膜的受体，受体激活 G 蛋白，G 蛋白再激活效应酶；标出名称。",
    "手绘线稿风，受体画成一排竖椭圆，G 蛋白是三个小椭圆",
    sc_gpcr("GPCR", rec_label="受体（七次跨膜）"),
    ["text:配体", "text:受体（七次跨膜）", "text:G 蛋白", "text:效应酶", "arrow", "arrow", "arrow"],
)
fref(
    "f07-gradient-mito",
    "medium",
    "线粒体产 ATP（渐变）",
    "画一个线粒体，内膜折成嵴，箭头指出产生的 ATP；标出「线粒体」「嵴」和「ATP」。",
    "渐变块面风，橙色双层外壳、粗线条嵴",
    sc_mito("线粒体"),
    ["text:线粒体", "text:嵴", "text:ATP", "arrow"],
)
fref(
    "f08-flat-cell",
    "complex",
    "细胞与细胞器（扁平）",
    "画一个细胞的剖面：里面有细胞核、两个线粒体和内质网，标出「细胞核」「线粒体」「内质网」「细胞质」。",
    "扁平图标风，纯色块代表细胞器，线条粗细一致",
    sc_cell("细胞", cyt_label=True),
    ["text:细胞核", "text:线粒体", "text:内质网", "text:细胞质"],
)
fref(
    "f09-textbook-synapse",
    "complex",
    "化学突触（教科书渐变）",
    "画一个化学突触：突触前膨大里有囊泡，递质穿过突触间隙结合突触后膜上的受体；标出「突触前」「突触间隙」「突触后受体」。",
    "教科书 / BioRender 式渐变块面风，囊泡是高光粉球",
    sc_synapse("突触", post_label="突触后受体"),
    ["text:突触前", "text:突触间隙", "text:突触后受体"],
)
fref(
    "f10-dark-line-cascade",
    "complex",
    "激酶级联到细胞核（深色线条）",
    "画一条信号通路：配体结合膜上的受体，受体激活三级激酶依次传递，最后信号进入细胞核；标出名称。",
    "深色粗线条风，空心圆代表激酶，膜是双线带",
    sc_cascade("级联"),
    [
        "text:配体",
        "text:激酶 1",
        "text:激酶 2",
        "text:激酶 3",
        "text:细胞核",
        "arrow",
        "arrow",
        "arrow",
        "arrow",
    ],
)

assert len(REFS) == 30, len(REFS)
