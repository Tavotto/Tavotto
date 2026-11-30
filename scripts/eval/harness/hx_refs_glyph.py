"""参考图定义（第 1 期 10 张，自绘）：每张 = 一份标准答案条目批（`items`，ADR 0220 的 frame / glyph / 免费条目）+ 一句中文描述。

参考图 PNG 由 `hx_build_refs.py` 把这份批经本地真组件铺成对象、再用 `hx_render` 画出来；**入库的只有条目批与 PNG**
（几何由闭源组件现场重新生成，不入库，ADR 0198）。三档：simple（一两个部件）/ medium（膜 + 受体 + 标签 + 箭头）/ complex（多区室、多种部件）。
全部是我们自己组合内置图元画的，没有第三方素材（版权天然干净）。
"""

from __future__ import annotations

import hx_palette
from hx_common import A, arrow, embed, frame as _frame, glyph, text


def frame(title):
    return _frame(title, at=(3, 8), size=(114, 68))


PAGE = {"w": 120, "h": 80}


def mem(length=60, at=(30, 45), block="细胞膜", **kw):
    return glyph("mem", "membrane", at, block=block, identity="质膜", length_mm=length, **kw)


REFS: list[dict] = []


def ref(rid, tier, title, describe, items, **extra):
    REFS.append(
        {
            "id": rid,
            "tier": tier,
            "title": title,
            "describe": describe,
            "style": "native",
            "items": hx_palette.apply(items),
            **extra,
        }
    )


# 膜长上限 60 mm（`membrane.length_mm` 范围 20–60）；嵌膜蛋白按 `embed.at`（0–1 沿膜）落位，中心 x ≈ 膜起点 + at × 膜长。
# ------------------------------------------------------------------ simple（一两个部件）
ref(
    "s01-single-receptor",
    "simple",
    "单个受体",
    "画一个受体插在细胞膜上，标出「受体」和「细胞膜」。",
    [
        frame("受体与细胞膜"),
        mem(),
        embed("r1", "receptor_single", "mem", at=0.5, identity="受体"),
        text("t_rec", "受体", A("r1", "ne", (1, 4))),
        text("t_mem", "细胞膜", A("mem", "sw", (0, 3)), "nw"),
    ],
)
ref(
    "s02-ion-channel",
    "simple",
    "离子通道",
    "画一个离子通道插在细胞膜上，通道开着，一个钠离子从胞外穿过通道进入胞内，标出「离子通道」。",
    [
        frame("离子通道"),
        mem(),
        embed("ch", "ion_channel", "mem", at=0.5, identity="钠通道", is_open=True),
        glyph("na_out", "ion", (58.9, 22), identity="钠离子", charge="plus"),
        glyph("na_in", "ion", (58.9, 63), identity="钠离子", charge="plus"),
        arrow("flow", A("na_out", "s", (0, 1)), A("na_in", "n", (0, -1))),
        text("t_na", "Na+", A("na_out", "e", (1.5, 0))),
        text("t_ch", "离子通道", A("ch", "s", (4, 3)), "nw"),
    ],
)
ref(
    "s03-transporter",
    "simple",
    "转运蛋白",
    "画一个转运蛋白插在细胞膜上，一个小分子底物从胞外一侧被运到胞内一侧，标出「转运蛋白」和「底物」。",
    [
        frame("转运蛋白"),
        mem(),
        embed("tp", "transporter", "mem", at=0.5, identity="转运蛋白"),
        glyph("sub", "small_molecule", (54.5, 18), identity="底物", size_mm=4),
        arrow("go", A("sub", "s", (0, 1)), A("tp", "n", (0, -1))),
        text("t_sub", "底物", A("sub", "e", (1.5, 0))),
        text("t_tp", "转运蛋白", A("tp", "s", (4, 3)), "nw"),
    ],
)
ref(
    "s04-vesicle",
    "simple",
    "囊泡与载物",
    "画一个带货物的囊泡靠近细胞膜，用箭头表示它向膜移动，标出「囊泡」和「细胞膜」。",
    [
        frame("囊泡运输"),
        mem(at=(30, 56)),
        glyph("ves", "vesicle", (55, 18), identity="囊泡", size_mm=10, cargo=True),
        arrow("move", A("ves", "s", (0, 1)), A("mem", "n", (0, -2))),
        text("t_ves", "囊泡", A("ves", "e", (2, 0))),
        text("t_mem", "细胞膜", A("mem", "sw", (0, 3)), "nw"),
    ],
)

# ------------------------------------------------------------------ medium（膜 + 受体 + 标签 + 箭头）
ref(
    "m01-egfr-three-step",
    "medium",
    "配体—受体—激酶三步通路",
    "画「配体结合 → 二聚化 → 胞内磷酸化」的最小机理图：细胞膜上两个受体，各结合一个 EGF，两个受体靠拢，胞内侧各标一个磷酸（P），再把这一步写成「胞内磷酸化」。",
    [
        frame("EGFR 信号"),
        mem(at=(30, 44)),
        embed("r1", "receptor_rtk", "mem", at=0.3, identity="EGFR", dimer=False),
        embed("r2", "receptor_rtk", "mem", at=0.7, identity="EGFR", dimer=False),
        glyph("lig1", "ligand", (46.2, 12), identity="EGF"),
        glyph("lig2", "ligand", (70.2, 12), identity="EGF"),
        arrow("bind1", A("lig1", "s"), A("r1", "n")),
        arrow("bind2", A("lig2", "s"), A("r2", "n")),
        text("t_lig1", "EGF", A("lig1", "e", (1.5, 0))),
        text("t_lig2", "EGF", A("lig2", "e", (1.5, 0))),
        arrow("dim", A("r1", "ne", (0, 1)), A("r2", "nw", (0, 1))),
        text("t_dim", "二聚化", A("dim", "n", (0, -1)), "s"),
        glyph("p1", "phosphate", (46.5, 66), identity="磷酸"),
        glyph("p2", "phosphate", (70.5, 66), identity="磷酸"),
        text("t_p1", "P", A("p1", "e", (1, 0))),
        text("t_p2", "P", A("p2", "e", (1, 0))),
        text("t_phos", "胞内磷酸化", A("mem", "s", (0, 17)), "n"),
    ],
)
ref(
    "m02-gpcr-cascade",
    "medium",
    "GPCR 激活 G 蛋白",
    "画 GPCR 通路：配体结合细胞膜上的 GPCR，GPCR 激活膜内侧的 G 蛋白，G 蛋白再激活一个激酶，用箭头串起来并标出名称。",
    [
        frame("GPCR 信号"),
        mem(length=50, at=(15, 38)),
        embed("rec", "gpcr", "mem", at=0.4, identity="GPCR"),
        glyph("lig", "ligand", (33.2, 14), identity="配体"),
        arrow("bind", A("lig", "s"), A("rec", "n", (0, -1))),
        text("t_lig", "配体", A("lig", "e", (1.5, 0))),
        text("t_rec", "GPCR", A("rec", "ne", (3, -3)), "sw"),
        glyph("gp", "g_protein", (31, 54), identity="G 蛋白"),
        arrow("act1", A("rec", "s", (0, 1)), A("gp", "n", (0, -1))),
        text("t_gp", "G 蛋白", A("gp", "s", (0, 1)), "n"),
        glyph("kin", "kinase", (72, 54), identity="激酶"),
        arrow("act2", A("gp", "e", (1, 0)), A("kin", "w", (-1, 0))),
        text("t_kin", "激酶", A("kin", "s", (0, 1)), "n"),
    ],
)
ref(
    "m03-ion-gradient",
    "medium",
    "通道与泵的离子梯度",
    "画细胞膜上一个离子通道和一个转运蛋白，胞外有较多钠离子、胞内较少，用箭头表示钠离子经通道顺浓度进入、转运蛋白把它运出，并标出「胞外」「胞内」。",
    [
        frame("离子梯度"),
        mem(at=(25, 40)),
        embed("ch", "ion_channel", "mem", at=0.25, identity="通道", is_open=True),
        embed("tp", "transporter", "mem", at=0.75, identity="转运蛋白"),
        glyph("o1", "ion", (30, 14), identity="钠离子", charge="plus"),
        glyph("o2", "ion", (42, 20), identity="钠离子", charge="plus"),
        glyph("o3", "ion", (68.9, 12), identity="钠离子", charge="plus"),
        glyph("o4", "ion", (78, 20), identity="钠离子", charge="plus"),
        glyph("i1", "ion", (40, 62), identity="钠离子", charge="plus"),
        arrow("in", A("o2", "s", (0, 1)), A("i1", "n", (0, -2))),
        arrow("out", A("tp", "n", (0, -1)), A("o3", "s", (0, 1))),
        text("t_out", "胞外", A("mem", "nw", (-2, -16)), "se"),
        text("t_in", "胞内", A("mem", "sw", (-2, 16)), "ne"),
    ],
)

# ------------------------------------------------------------------ complex（多区室 / 多种部件）
ref(
    "c01-cell-organelles",
    "complex",
    "带细胞核与线粒体的细胞",
    "画一个细胞的剖面：细胞里有细胞核、线粒体、内质网，各标出名称。",
    [
        frame("细胞与细胞器"),
        glyph("cell", "cell", (30, 12), identity="细胞", width_mm=60, height_mm=50),
        glyph("nuc", "nucleus", (36, 22), identity="细胞核", size_mm=20),
        glyph("mito", "mitochondrion", (62, 22), identity="线粒体", size_mm=18),
        glyph("er", "er", (42, 46), identity="内质网", radius_mm=10),
        glyph("rib", "ribosome", (70, 46), identity="核糖体", size_mm=6),
        text("t_nuc", "细胞核", A("nuc", "w", (-18, 0)), "e"),
        text("t_er", "内质网", A("er", "w", (-18, 4)), "e"),
        text("t_mito", "线粒体", A("mito", "e", (18, 0))),
        text("t_rib", "核糖体", A("rib", "e", (18, 6))),
        arrow("p_nuc", A("t_nuc", "e", (1, 0)), A("nuc", "w", (-1, 0))),
        arrow("p_er", A("t_er", "e", (1, 0)), A("er", "w", (-1, 4))),
        arrow("p_mito", A("t_mito", "w", (-1, 0)), A("mito", "e", (1, 0))),
        arrow("p_rib", A("t_rib", "w", (-1, 0)), A("rib", "e", (1, 0))),
    ],
)
ref(
    "c02-rtk-to-nucleus",
    "complex",
    "受体 → 激酶 → 细胞核",
    "画一条从膜到核的信号通路：配体结合膜上的受体二聚体，激活一个激酶，激酶传到细胞核里的转录因子；各部分标出名称。",
    [
        frame("信号到转录"),
        mem(length=36, at=(8, 40)),
        embed("rec", "receptor_rtk", "mem", at=0.5, identity="受体", dimer=True),
        glyph("lig", "ligand", (24, 10), identity="配体"),
        arrow("bind", A("lig", "s"), A("rec", "n")),
        glyph("kin", "kinase", (48, 56), identity="激酶"),
        arrow("act", A("rec", "se", (0, 4)), A("kin", "w", (-1, 0))),
        glyph("nuc", "nucleus", (70, 24), identity="细胞核", size_mm=34),
        arrow("enter", A("kin", "e", (1, 0)), A("nuc", "w", (-1, 14))),
        glyph("tf", "transcription_factor", (74, 40), identity="转录因子", dna_length_mm=26),
        text("t_lig", "配体", A("lig", "e", (1.5, 0))),
        text("t_rec", "受体", A("rec", "ne", (3, -3)), "sw"),
        text("t_kin", "激酶", A("kin", "s", (0, 1)), "n"),
        text("t_nuc", "细胞核", A("nuc", "n", (0, -1)), "s"),
        text("t_tf", "转录因子", A("tf", "s", (0, 3)), "n"),
    ],
)
ref(
    "c03-secretory-pathway",
    "complex",
    "内质网—高尔基体—囊泡—质膜",
    "画分泌通路：内质网把蛋白送到高尔基体，高尔基体释放囊泡，囊泡运到细胞膜；各结构标出名称，并用箭头表示方向。",
    [
        frame("分泌通路"),
        glyph("er", "er", (8, 14), identity="内质网", radius_mm=14),
        glyph("gol", "golgi", (50, 18), identity="高尔基体", width_mm=22),
        glyph("ves", "vesicle", (82, 28), identity="囊泡", size_mm=9),
        mem(length=60, at=(48, 62)),
        arrow("a1", A("er", "e", (1, 0)), A("gol", "w", (-1, 0))),
        arrow("a2", A("gol", "e", (1, 0)), A("ves", "nw", (-1, -1))),
        arrow("a3", A("ves", "s", (0, 1)), A("mem", "n", (20, -1))),
        text("t_er", "内质网", A("er", "s", (0, 1)), "n"),
        text("t_gol", "高尔基体", A("gol", "n", (0, -1)), "s"),
        text("t_ves", "囊泡", A("ves", "e", (2, 0))),
        text("t_mem", "细胞膜", A("mem", "sw", (0, 3)), "nw"),
    ],
)


# ================================================================== 第 1 期补到 30 张：再 10 张自绘（native）
ref(
    "n01-ligand-receptor",
    "simple",
    "配体结合受体",
    "画一个配体结合到细胞膜上的受体，用箭头表示结合，标出「配体」和「受体」。",
    [
        frame("配体结合"),
        mem(),
        embed("r1", "receptor_single", "mem", at=0.5, identity="受体"),
        glyph("lig", "ligand", (58.2, 22), identity="配体", accent=True),
        arrow("bind", A("lig", "s", (0, 1)), A("r1", "n", (0, -1))),
        text("t_lig", "配体", A("lig", "e", (2, 0))),
        text("t_rec", "受体", A("r1", "e", (6, -8))),
    ],
)
ref(
    "n02-antibody-antigen",
    "simple",
    "抗体与抗原",
    "画一个抗体，两条臂各结合一个抗原，标出「抗体」和「抗原」。",
    [
        frame("抗体识别"),
        glyph("ab", "antibody", (53, 26), identity="抗体", height_mm=18),
        glyph("ag1", "small_molecule", (38, 18), identity="抗原", size_mm=4),
        glyph("ag2", "small_molecule", (66, 18), identity="抗原", size_mm=4),
        text("t_ab", "抗体", A("ab", "s", (0, 2)), "n"),
        text("t_ag1", "抗原", A("ag1", "s", (0, 2)), "n"),
        text("t_ag2", "抗原", A("ag2", "s", (0, 2)), "n"),
    ],
)
ref(
    "n03-integrin-actin",
    "medium",
    "整合素连接细胞骨架",
    "画细胞膜上的整合素，外侧结合一个胞外基质配体，内侧连着一条肌动蛋白丝，标出名称。",
    [
        frame("整合素"),
        mem(at=(30, 36)),
        embed("ig", "integrin", "mem", at=0.5, identity="整合素"),
        glyph("ecm", "small_molecule", (56, 12), identity="基质配体", size_mm=4),
        arrow("a1", A("ecm", "s", (0, 1)), A("ig", "n", (0, -1))),
        glyph("act", "actin_filament", (38, 60), identity="肌动蛋白丝", length_mm=44),
        arrow("a2", A("ig", "s", (0, 1)), A("act", "n", (0, -1))),
        text("t_ig", "整合素", A("ig", "e", (7, -3))),
        text("t_ecm", "基质配体", A("ecm", "e", (3, 0))),
        text("t_act", "肌动蛋白丝", A("act", "s", (0, 2)), "n"),
    ],
)
ref(
    "n04-transcription",
    "medium",
    "转录与翻译",
    "画基因表达：转录因子结合 DNA，转录出 mRNA，mRNA 再被核糖体翻译；用箭头串起来并标出名称。",
    [
        frame("基因表达"),
        glyph("tf", "transcription_factor", (12, 20), identity="转录因子", dna_length_mm=30),
        glyph("mr", "mrna", (14, 46), identity="mRNA", length_mm=40),
        arrow("a1", A("tf", "s", (0, 2)), A("mr", "n", (-8, -2))),
        glyph("rb", "ribosome", (70, 42), identity="核糖体", size_mm=9),
        arrow("a2", A("mr", "e", (1, 0)), A("rb", "w", (-1, 0))),
        text("t_tf", "转录因子", A("tf", "n", (0, -1)), "s"),
        text("t_mr", "mRNA", A("mr", "s", (0, 2)), "n"),
        text("t_rb", "核糖体", A("rb", "s", (0, 2)), "n"),
        text("t_a1", "转录", A("a1", "e", (2, 0))),
        text("t_a2", "翻译", A("a2", "n", (0, -2)), "s"),
    ],
)
ref(
    "n05-ubiquitin-proteasome",
    "medium",
    "泛素—蛋白酶体降解",
    "画泛素标记降解：一个酶把泛素挂到底物蛋白上，被标记的底物进入蛋白酶体；标出名称。",
    [
        frame("泛素降解"),
        glyph("e3", "enzyme", (12, 30), identity="E3 酶", size_mm=9),
        glyph("ub", "ubiquitin", (28, 26), identity="泛素", units=1),
        glyph("sub", "small_molecule", (44, 30), identity="底物", size_mm=5),
        glyph("ub2", "ubiquitin", (44, 24), identity="泛素", units=1),
        glyph("pr", "proteasome", (84, 22), identity="蛋白酶体"),
        arrow("a1", A("e3", "e", (1, 0)), A("sub", "w", (-1, 0))),
        arrow("a2", A("sub", "e", (2, 0)), A("pr", "w", (-1, 0))),
        text("t_e3", "E3 酶", A("e3", "s", (0, 2)), "n"),
        text("t_ub", "泛素", A("ub2", "n", (0, -1)), "s"),
        text("t_sub", "底物", A("sub", "s", (0, 2)), "n"),
        text("t_pr", "蛋白酶体", A("pr", "s", (0, 2)), "n"),
    ],
)
ref(
    "n06-synapse",
    "medium",
    "化学突触",
    "画一个化学突触：突触前释放囊泡里的递质，递质经突触间隙结合突触后受体；标出「突触前」「突触间隙」「突触后」。",
    [
        frame("突触"),
        glyph("syn", "synapse", (28, 18), identity="突触", width_mm=30),
        text("t_pre", "突触前", A("syn", "ne", (4, 4))),
        text("t_cleft", "突触间隙", A("syn", "e", (4, 6))),
        text("t_post", "突触后", A("syn", "se", (4, 2))),
    ],
)
ref(
    "n07-virus-infection",
    "complex",
    "病毒感染细胞",
    "画病毒感染细胞：病毒靠近细胞，细胞里有细胞核和核糖体，各标出名称并用箭头表示感染方向。",
    [
        frame("病毒感染"),
        glyph("vir", "virus", (8, 30), identity="病毒", size_mm=14),
        glyph("cell", "cell", (48, 14), identity="细胞", width_mm=56, height_mm=44),
        glyph("nuc", "nucleus", (62, 24), identity="细胞核", size_mm=18),
        glyph("rb", "ribosome", (88, 40), identity="核糖体", size_mm=6),
        arrow("inf", A("vir", "e", (2, 0)), A("cell", "w", (-1, 0))),
        text("t_vir", "病毒", A("vir", "s", (0, 2)), "n"),
        text("t_cell", "细胞", A("cell", "n", (0, -2)), "s"),
        text("t_nuc", "细胞核", A("cell", "s", (-14, 4)), "n"),
        arrow("p_nuc", A("t_nuc", "n", (0, -1)), A("nuc", "s", (0, 1))),
        text("t_rb", "核糖体", A("cell", "s", (14, 4)), "n"),
        arrow("p_rb", A("t_rb", "n", (0, -1)), A("rb", "s", (0, 1))),
    ],
)
ref(
    "n08-nucleus-to-ribosome",
    "complex",
    "核内转录、胞质翻译",
    "画细胞核里的染色体转录出 mRNA，mRNA 出核后被胞质里的两个核糖体翻译；标出名称。",
    [
        frame("核质分工"),
        glyph("nuc", "nucleus", (8, 18), identity="细胞核", size_mm=34),
        glyph("chr", "chromosome", (18, 26), identity="染色体", length_mm=18),
        glyph("mr", "mrna", (46, 34), identity="mRNA", length_mm=30),
        arrow("a1", A("chr", "e", (1, 0)), A("mr", "w", (-1, 0))),
        glyph("rb1", "ribosome", (84, 26), identity="核糖体", size_mm=8),
        glyph("rb2", "ribosome", (84, 44), identity="核糖体", size_mm=8),
        arrow("a2", A("mr", "e", (1, -1)), A("rb1", "w", (-1, 0))),
        arrow("a3", A("mr", "e", (1, 1)), A("rb2", "w", (-1, 0))),
        text("t_nuc", "细胞核", A("nuc", "s", (0, 2)), "n"),
        text("t_mr", "mRNA", A("mr", "s", (0, 2)), "n"),
        text("t_rb", "核糖体", A("rb2", "s", (0, 2)), "n"),
    ],
)
ref(
    "n09-cytoskeleton-transport",
    "complex",
    "细胞骨架上的囊泡运输",
    "画囊泡沿微管运输：微管从中心体伸出，囊泡沿微管移动，下方有一条肌动蛋白丝；标出名称。",
    [
        frame("骨架运输"),
        glyph("cen", "centrosome", (8, 22), identity="中心体"),
        glyph("mt", "microtubule", (24, 26), identity="微管"),
        glyph("ves", "vesicle", (56, 16), identity="囊泡", size_mm=8),
        arrow("go", A("ves", "e", (1, 0)), A("ves", "e", (14, 0))),
        glyph("act", "actin_filament", (30, 54), identity="肌动蛋白丝", length_mm=40),
        text("t_cen", "中心体", A("cen", "s", (0, 2)), "n"),
        text("t_mt", "微管", A("mt", "s", (0, 2)), "n"),
        text("t_ves", "囊泡", A("ves", "n", (0, -1)), "s"),
        text("t_act", "肌动蛋白丝", A("act", "s", (0, 2)), "n"),
    ],
)
ref(
    "n10-membrane-proteins",
    "complex",
    "膜上四类蛋白",
    "画一段细胞膜，膜上有 GPCR、受体酪氨酸激酶、离子通道和转运蛋白各一个，在膜上方分别标出名称。",
    [
        frame("膜蛋白"),
        mem(length=60, at=(30, 42)),
        embed("gp", "gpcr", "mem", at=0.2, identity="GPCR"),
        embed("rt", "receptor_rtk", "mem", at=0.42, identity="RTK", dimer=False),
        embed("ic", "ion_channel", "mem", at=0.64, identity="离子通道"),
        embed("tp", "transporter", "mem", at=0.84, identity="转运蛋白"),
        text("t_gp", "GPCR", A("gp", "n", (0, -3)), "s"),
        text("t_rt", "RTK", A("rt", "n", (0, -3)), "s"),
        text("t_ic", "离子通道", A("ic", "n", (0, -12)), "s"),
        text("t_tp", "转运蛋白", A("tp", "n", (0, -12)), "s"),
    ],
)


# ================================================================== 外来风格（foreign）：参考图是手写 SVG（`hx_foreign_svgs.py`），不是我们的图元
# `items` = 我们用自己的部件对这张图做的**最接近的近似**（评测里叫 oracle：证明链路通、也给出「用我们的部件能复刻到多像」的上限）；
# `expect` = 图里实际有的组成清单：每项是一个词，或一组「认哪个都行」的候选词（受体画成 Y 形，用 receptor_single / receptor_rtk 都算对）。
RECEPTORS = ["glyph:receptor_single", "glyph:receptor_rtk", "glyph:gpcr"]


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
            "items": hx_palette.apply(items),
            "expect": expect,
        }
    )


fref(
    "f01-flat-y-receptor",
    "simple",
    "Y 形受体（扁平）",
    "画一个受体插在细胞膜上，标出「受体」和「细胞膜」。",
    "扁平图标风，膜是双线色带，受体画成 Y 形",
    [
        frame("受体与细胞膜"),
        mem(),
        embed("r1", "receptor_single", "mem", at=0.5, identity="受体"),
        text("t_rec", "受体", A("r1", "ne", (1, 4))),
        text("t_mem", "细胞膜", A("mem", "sw", (0, 3)), "nw"),
    ],
    [RECEPTORS, ["glyph:membrane"], "text:受体", "text:细胞膜"],
)
fref(
    "f02-sketch-channel",
    "simple",
    "离子通道（手绘）",
    "画一个离子通道插在细胞膜上，一个离子从细胞外穿过通道到细胞内，标出「离子通道」「细胞外」「细胞内」。",
    "手绘线稿风，膜是两条抖动的线，通道是两个对开的块",
    [
        frame("离子通道"),
        mem(),
        embed("ch", "ion_channel", "mem", at=0.5, identity="通道", is_open=True),
        glyph("io", "ion", (58.9, 22), identity="离子", charge="plus"),
        glyph("ii", "ion", (58.9, 63), identity="离子", charge="plus"),
        arrow("flow", A("io", "s", (0, 1)), A("ii", "n", (0, -1))),
        text("t_ch", "离子通道", A("ch", "s", (4, 3)), "nw"),
        text("t_out", "细胞外", A("mem", "nw", (-2, -12)), "se"),
        text("t_in", "细胞内", A("mem", "sw", (-2, 14)), "ne"),
    ],
    [
        ["glyph:ion_channel"],
        ["glyph:membrane"],
        "glyph:ion",
        "text:离子通道",
        "text:细胞外",
        "text:细胞内",
    ],
)
fref(
    "f03-gradient-vesicle",
    "simple",
    "囊泡靠近膜（渐变）",
    "画一个带货物的囊泡朝细胞膜移动，标出「囊泡」「货物」「细胞膜」。",
    "渐变块面风，膜是圆角橙色条，囊泡是高光球",
    [
        frame("囊泡"),
        mem(at=(30, 56)),
        glyph("ves", "vesicle", (55, 18), identity="囊泡", size_mm=10, cargo=True),
        arrow("move", A("ves", "s", (0, 1)), A("mem", "n", (0, -2))),
        text("t_ves", "囊泡", A("ves", "e", (2, 0))),
        text("t_cargo", "货物", A("ves", "w", (-2, 0)), "e"),
        text("t_mem", "细胞膜", A("mem", "sw", (0, 3)), "nw"),
    ],
    [["glyph:vesicle"], ["glyph:membrane"], "text:囊泡", "text:货物", "text:细胞膜"],
)
fref(
    "f04-dark-line-nucleus",
    "simple",
    "带核孔的细胞核（深色线条）",
    "画一个细胞核，核膜上有核孔，核内有染色质，标出「细胞核」和「核孔」。",
    "深色粗线条风，双圆环 + 黑点核孔",
    [
        frame("细胞核"),
        glyph("nuc", "nucleus", (45, 24), identity="细胞核", size_mm=30, pores=8),
        text("t_nuc", "细胞核", A("nuc", "s", (0, 2)), "n"),
        text("t_pore", "核孔", A("nuc", "ne", (4, 0))),
    ],
    [["glyph:nucleus"], "text:细胞核", "text:核孔"],
)
fref(
    "f05-flat-signalling",
    "medium",
    "配体—受体—激酶（扁平）",
    "画配体结合膜上的受体，受体激活胞内的激酶，激酶上带一个磷酸；标出名称。",
    "扁平图标风，圆点配体、Y 形受体、椭圆激酶",
    [
        frame("信号"),
        mem(length=60, at=(30, 38)),
        embed("r1", "receptor_single", "mem", at=0.3, identity="受体"),
        glyph("lig", "ligand", (43, 12), identity="配体", accent=True),
        arrow("bind", A("lig", "s", (0, 1)), A("r1", "n", (0, -1))),
        glyph("kin", "kinase", (60, 58), identity="激酶"),
        glyph("p", "phosphate", (70, 56), identity="磷酸"),
        arrow("act", A("r1", "s", (0, 1)), A("kin", "w", (-1, 0))),
        text("t_lig", "配体", A("lig", "e", (2, 0))),
        text("t_rec", "受体", A("r1", "e", (7, -8))),
        text("t_kin", "激酶", A("kin", "s", (0, 2)), "n"),
    ],
    [
        RECEPTORS,
        ["glyph:membrane"],
        "glyph:ligand",
        "glyph:kinase",
        "glyph:phosphate",
        "text:配体",
        "text:受体",
        "text:激酶",
    ],
)
fref(
    "f06-sketch-gpcr",
    "medium",
    "七次跨膜受体与 G 蛋白（手绘）",
    "画 GPCR 通路：配体结合七次跨膜的受体，受体激活 G 蛋白，G 蛋白再激活效应酶；标出名称。",
    "手绘线稿风，受体画成一排竖椭圆，G 蛋白是三个小椭圆",
    [
        frame("GPCR"),
        mem(length=50, at=(15, 38)),
        embed("rec", "gpcr", "mem", at=0.4, identity="GPCR"),
        glyph("lig", "ligand", (33.2, 14), identity="配体"),
        arrow("bind", A("lig", "s"), A("rec", "n", (0, -1))),
        glyph("gp", "g_protein", (31, 54), identity="G 蛋白"),
        arrow("act1", A("rec", "s", (0, 1)), A("gp", "n", (0, -1))),
        glyph("enz", "enzyme", (72, 54), identity="效应酶", size_mm=7),
        arrow("act2", A("gp", "e", (1, 0)), A("enz", "w", (-1, 0))),
        text("t_lig", "配体", A("lig", "e", (2, 0))),
        text("t_rec", "受体（七次跨膜）", A("rec", "ne", (3, -3)), "sw"),
        text("t_gp", "G 蛋白", A("gp", "s", (0, 1)), "n"),
        text("t_enz", "效应酶", A("enz", "s", (0, 1)), "n"),
    ],
    [
        ["glyph:gpcr"],
        ["glyph:membrane"],
        "glyph:ligand",
        "glyph:g_protein",
        ["glyph:enzyme", "glyph:kinase"],
        "text:配体",
        "text:G 蛋白",
        "text:效应酶",
    ],
)
fref(
    "f07-gradient-mito",
    "medium",
    "线粒体产 ATP（渐变）",
    "画一个线粒体，内膜折成嵴，箭头指出产生的 ATP；标出「线粒体」「嵴」和「ATP」。",
    "渐变块面风，橙色双层外壳、粗线条嵴",
    [
        frame("线粒体"),
        glyph("mito", "mitochondrion", (30, 26), identity="线粒体", size_mm=32),
        glyph("atp", "small_molecule", (76, 22), identity="ATP", size_mm=3),
        arrow("out", A("mito", "e", (1, -2)), A("atp", "sw", (-1, 1))),
        text("t_mito", "线粒体", A("mito", "s", (0, 2)), "n"),
        text("t_cr", "嵴", A("mito", "n", (0, -2)), "s"),
        text("t_atp", "ATP", A("atp", "e", (2, 0))),
    ],
    [["glyph:mitochondrion"], "text:线粒体", "text:嵴", "text:ATP"],
)
fref(
    "f08-flat-cell",
    "complex",
    "细胞与细胞器（扁平）",
    "画一个细胞的剖面：里面有细胞核、两个线粒体和内质网，标出「细胞核」「线粒体」「内质网」「细胞质」。",
    "扁平图标风，纯色块代表细胞器，线条粗细一致",
    [
        frame("细胞"),
        glyph("cell", "cell", (30, 12), identity="细胞", width_mm=60, height_mm=50),
        glyph("nuc", "nucleus", (36, 22), identity="细胞核", size_mm=20),
        glyph("m1", "mitochondrion", (62, 20), identity="线粒体", size_mm=14),
        glyph("m2", "mitochondrion", (64, 42), identity="线粒体", size_mm=14),
        glyph("er", "er", (46, 46), identity="内质网", radius_mm=8),
        text("t_nuc", "细胞核", A("nuc", "w", (-18, 0)), "e"),
        arrow("p_nuc", A("t_nuc", "e", (1, 0)), A("nuc", "w", (-1, 0))),
        text("t_mito", "线粒体", A("m1", "e", (18, 0))),
        arrow("p_mito", A("t_mito", "w", (-1, 0)), A("m1", "e", (1, 0))),
        text("t_er", "内质网", A("er", "w", (-18, 4)), "e"),
        arrow("p_er", A("t_er", "e", (1, 0)), A("er", "w", (-1, 4))),
        text("t_cyt", "细胞质", A("cell", "s", (0, 3)), "n"),
    ],
    [
        ["glyph:cell"],
        "glyph:nucleus",
        "glyph:mitochondrion",
        "glyph:mitochondrion",
        "glyph:er",
        "text:细胞核",
        "text:线粒体",
        "text:内质网",
        "text:细胞质",
    ],
)
fref(
    "f09-textbook-synapse",
    "complex",
    "化学突触（教科书渐变）",
    "画一个化学突触：突触前膨大里有囊泡，递质穿过突触间隙结合突触后膜上的受体；标出「突触前」「突触间隙」「突触后受体」。",
    "教科书 / BioRender 式渐变块面风，囊泡是高光粉球",
    [
        frame("突触"),
        glyph("syn", "synapse", (28, 18), identity="突触", width_mm=30),
        text("t_pre", "突触前", A("syn", "ne", (4, 4))),
        text("t_cleft", "突触间隙", A("syn", "e", (4, 6))),
        text("t_post", "突触后受体", A("syn", "se", (4, 2))),
    ],
    [["glyph:synapse"], "text:突触前", "text:突触间隙", "text:突触后受体"],
)
fref(
    "f10-dark-line-cascade",
    "complex",
    "激酶级联到细胞核（深色线条）",
    "画一条信号通路：配体结合膜上的受体，受体激活三级激酶依次传递，最后信号进入细胞核；标出名称。",
    "深色粗线条风，空心圆代表激酶，膜是双线带",
    [
        frame("级联"),
        mem(length=40, at=(8, 52)),
        embed("rec", "receptor_single", "mem", at=0.3, identity="受体"),
        glyph("lig", "ligand", (16, 24), identity="配体"),
        arrow("bind", A("lig", "s", (0, 1)), A("rec", "n", (0, -1))),
        glyph("k1", "kinase", (40, 34), identity="激酶", size_mm=6),
        glyph("k2", "kinase", (56, 24), identity="激酶", size_mm=6),
        glyph("k3", "kinase", (72, 34), identity="激酶", size_mm=6),
        arrow("a1", A("rec", "ne", (0, 2)), A("k1", "sw", (-1, 1))),
        arrow("a2", A("k1", "n", (0, -1)), A("k2", "sw", (-1, 1))),
        arrow("a3", A("k2", "e", (1, 0)), A("k3", "n", (0, -1))),
        glyph("nuc", "nucleus", (88, 14), identity="细胞核", size_mm=20),
        arrow("a4", A("k3", "e", (1, 0)), A("nuc", "s", (0, 1))),
        text("t_lig", "配体", A("lig", "e", (2, 0))),
        text("t_k1", "激酶 1", A("k1", "e", (2, 3))),
        text("t_k2", "激酶 2", A("k2", "n", (0, -1)), "s"),
        text("t_k3", "激酶 3", A("k3", "s", (0, 1)), "n"),
        text("t_nuc", "细胞核", A("nuc", "n", (0, -1)), "s"),
    ],
    [
        RECEPTORS,
        "glyph:ligand",
        "glyph:kinase",
        "glyph:kinase",
        "glyph:kinase",
        "glyph:nucleus",
        "text:配体",
        "text:激酶 1",
        "text:激酶 2",
        "text:激酶 3",
        "text:细胞核",
    ],
)
assert len(REFS) == 30
