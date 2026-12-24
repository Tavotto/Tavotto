"""生成 corpus.json（评测集题库；以 JSON 为准入库，本脚本是出处，改题改这里再重新生成）。

    python scripts/eval/harness/hx_build_corpus.py          # 写 corpus.json
    python scripts/eval/harness/hx_build_corpus.py --check  # 只核对 corpus.json 与本脚本一致（单测用）

**不需要高级版组件**：题库只含条目批（`items`）、题面与判据；几何由本地真组件在评测时现场铺。30 张参考图 × 三类任务：
A 按描述画（30）· B 按参考图复刻（30）· C 改参数（15）。C 的起点 = 某张参考图的标准答案批，或题目自带的 `start`（核壳颗粒、金刚石晶胞，不加参考图）；
真模型与接线自检在排版里用修改操作改它、从最终对象判（`hx_edit`）。`reference`（改后的完整条目批）是条目级口径的标准答案，`solution` / `counterexamples` 是对象级的标准答案与反例。
"""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
OUT = HERE / "corpus.json"

import hx_predicates as P  # noqa: E402
import hx_refs  # noqa: E402
from hx_common import PAGE, A, base_canvas, frame  # noqa: E402
from hx_native import O, lab, ln, shp  # noqa: E402

for _stream in (
    sys.stdout,
    sys.stderr,
):  # Windows 上被捕获 / 重定向时钉成 UTF-8（tests/test_windows_regressions.py）
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

B_INSTRUCTION = "照这张参考图，在画布上复刻出同样的机理图：图元、相对位置、标签和箭头都要一致。"


def _item(items: list[dict], name: str) -> dict:
    return next(it for it in items if it.get("name") == name)


# ---------------------------------------------------------------- C 类标准答案的补丁写法（`@id:` / `@resize` 由 `hx_edit.resolve_ops` 解析）


def _set(name: str, **fields) -> dict:
    return {"op": "set", "id": f"@id:{name}", "set": fields}


def _move(name: str, dx: float, dy: float) -> dict:
    return {"op": "move", "id": f"@id:{name}", "by_mm": [dx, dy]}


def _delete(name: str) -> dict:
    return {"op": "delete", "id": f"@id:{name}"}


def _resize(name: str, size: tuple, keep: str) -> dict:
    return {"op": "@resize", "id": f"@id:{name}", "size": list(size), "keep": keep}


def _add_ion(name: str, off: tuple) -> dict:
    item = shp(name, "ellipse", A("@name:mem", "n", off), (3.2, 3.2), "soluble")
    del item["frame"]  # 示意图框在画布上：引擎按锚点自动归框
    return {"op": "add", "items": [item]}


def _bad(name: str, category: str, ops: list) -> dict:
    """反例：这串操作必须被判失败，主类是 `category`。"""
    return {"name": name, "category": category, "ops": ops}


def _rel(name: str, ref: str, d=(0, 0), *, axis=None, category="linkage") -> dict:
    out = {"t": "center_rel", "name": name, "ref": ref, "d": list(d), "category": category}
    if axis is not None:
        out["axis"] = axis
    return out


def _new_task(tid, tier, instruction, start, predicates, edit, **extra) -> dict:
    """自带起点（不挂参考图）的 C 题。`reference` = 改后的条目批（条目级口径的标准答案）。"""
    ref_items = copy.deepcopy(start)
    edit(ref_items)
    return {
        "id": tid,
        "type": "C",
        "tier": tier,
        "ref": None,
        "instruction": instruction,
        "start": start,
        "predicates": predicates,
        "may_touch": [],
        "reference": ref_items,
        "final": [],
        **extra,
    }


def _shift(items: list[dict], name: str, dx: float, dy: float) -> None:
    off = _item(items, name)["at"]["offset_mm"]
    _item(items, name)["at"]["offset_mm"] = [off[0] + dx, off[1] + dy]


# ---------------------------------------------------------------- 核壳颗粒


def _particle() -> list[dict]:
    """外壳直径 22、内核直径 20（壳厚 1 mm），同心；两个标签挂在框上，各引一根线到内核 / 外壳。"""
    return [
        frame("核壳颗粒", at=(3, 8), size=(114, 68)),
        shp("shell", "ellipse", O(40, 34), (22, 22), "organelle"),
        shp("core", "ellipse", A("shell", "center"), (20, 20), "soluble"),
        lab("t_shell", "外壳", O(72, 18)),
        lab("t_core", "内核", O(72, 50)),
        ln("lead_shell", A("t_shell", "w", (-1, 0)), A("shell", "e"), head="end"),
        ln("lead_core", A("t_core", "w", (-1, 0)), A("core", "center"), head="end"),
    ]


def _particle_tasks() -> list[dict]:
    def thick(items):
        _item(items, "shell")["size_mm"] = [24, 24]

    def shift(items):
        for n in ("shell", "t_shell", "t_core"):
            _shift(items, n, 15, 0)

    def recolor(items):
        _item(items, "core")["fill"] = "#DA7452"

    grow = _resize("shell", (24, 24), "center")
    moves = [_move(n, 15, 0) for n in ("shell", "t_shell", "t_core")]
    hand = [_set("shell", fill="#C9B8E8")]
    accent = _set("core", fill="#DA7452")
    return [
        _new_task(
            "C-k01-thicker-shell",
            "simple",
            "这是一个核壳颗粒，外壳现在厚 1 mm。把壳厚改成 2 mm：内核大小不变，内核和外壳仍然同心、圆心不动，引线仍指在原来的部位。",
            _particle(),
            [{"t": "size_equals", "name": "shell", "size": [24, 24]}],
            thick,
            final=[
                {"t": "center_kept", "name": "shell"},
                _rel("core", "shell"),
            ],
            solution=[grow],
            counterexamples=[
                _bad("只改宽高，圆心漂了", "param", [_set("shell", w=24, h=24)]),
                _bad("缩内核充当加厚", "param", [_resize("core", (18, 18), "center")]),
                _bad("引线还停在旧壳边上", "linkage", [grow, _move("lead_shell", 0, 0)]),
            ],
        ),
        _new_task(
            "C-k02-move-particle",
            "simple",
            "把整个核壳颗粒连同两个标签和引线一起向右平移 15 mm。",
            _particle(),
            [
                {"t": "offset_shifted", "name": n, "d": [15, 0], "items_only": True}
                for n in ("shell", "t_shell", "t_core")
            ],
            shift,
            final=[
                {"t": "moved_by", "names": ["shell"], "d": [15, 0]},
                {"t": "moved_by", "names": ["core"], "d": [15, 0], "category": "linkage"},
                {
                    "t": "moved_by",
                    "names": ["t_shell", "t_core"],
                    "d": [15, 0],
                    "category": "linkage",
                },
            ],
            solution=moves,
            counterexamples=[
                _bad("只挪了颗粒，标签留在原处", "linkage", [_move("shell", 15, 0)]),
                _bad("挪少了", "param", [_move(n, 5, 0) for n in ("shell", "t_shell", "t_core")]),
                _bad("内核没跟着走", "linkage", [*moves, _move("core", 0, 0)]),
            ],
        ),  # fmt: skip
        _new_task(
            "C-k03-recolor-core",
            "simple",
            "把内核的填充色换成 #DA7452。外壳的颜色是我手动调过的，保持现在的样子。",
            _particle(),
            [{"t": "fill_equals", "name": "core", "to": "#DA7452"}],
            recolor,
            setup_ops=hand,
            solution=[accent],
            counterexamples=[
                _bad("连外壳一起改色", "collateral", [accent, _set("shell", fill="#DA7452")]),
                _bad("外壳改回缺省色", "collateral", [accent, _set("shell", fill="#E8E2F4")]),
                _bad("改错对象", "param", [_set("shell", fill="#DA7452")]),
            ],
        ),
    ]


# ---------------------------------------------------------------- 金刚石晶胞（沿 [001] 的投影）

CELL_MM = 40
ATOM_MM = 5
#: 名字 → 晶胞内的分数坐标（4 个角、5 个面心的投影、4 个内部原子）
LATTICE = {
    "c00": (0, 0), "c10": (1, 0), "c01": (0, 1), "c11": (1, 1),
    "fc": (0.5, 0.5), "ft": (0.5, 0), "fb": (0.5, 1), "fl": (0, 0.5), "fr": (1, 0.5),
    "i1": (0.25, 0.25), "i2": (0.75, 0.75), "i3": (0.25, 0.75), "i4": (0.75, 0.25),
}  # fmt: skip
#: 每个内部原子的四个近邻（投影后的四条键）
BONDS = {
    "i1": ("c00", "fc", "ft", "fl"),
    "i2": ("c11", "fc", "fr", "fb"),
    "i3": ("c01", "fc", "fl", "fb"),
    "i4": ("c10", "fc", "fr", "ft"),
}


def _diamond() -> list[dict]:
    items = [frame("金刚石晶胞", at=(3, 8), size=(114, 68))]
    for n, (fx, fy) in LATTICE.items():
        at = O(14, 10) if n == "c00" else A("c00", "center", (fx * CELL_MM, fy * CELL_MM))
        items.append(shp(n, "ellipse", at, (ATOM_MM, ATOM_MM), "membrane_protein"))
    items += [
        ln(f"b_{a}_{b}", A(a, "center"), A(b, "center")) for a, ends in BONDS.items() for b in ends
    ]
    items.append(lab("t_cell", "沿 [001] 投影", O(76, 34)))
    return items


def _diamond_tasks() -> list[dict]:
    atoms = list(LATTICE)
    #: 键画在原子下面（起点按这个摆叠放顺序：组内单个对象的层级用 `order` 挪不动）
    bonds = [f"b_{a}_{b}" for a, ends in BONDS.items() for b in ends]
    k = 1.25

    def lattice(items):
        for n, (fx, fy) in LATTICE.items():
            if n != "c00":
                _shift(items, n, fx * CELL_MM * (k - 1), fy * CELL_MM * (k - 1))

    def radius(items):
        for n in atoms:
            _item(items, n)["size_mm"] = [7.5, 7.5]

    spread = [
        _move(n, fx * CELL_MM * (k - 1), fy * CELL_MM * (k - 1))
        for n, (fx, fy) in LATTICE.items()
        if n != "c00"
    ]
    fatter = [_resize(n, (7.5, 7.5), "center") for n in atoms]
    return [
        _new_task(
            "C-d01-lattice-constant",
            "complex",
            "这是金刚石晶胞沿 [001] 的投影。把晶格常数放大到现在的 1.25 倍：左上角那个原子不动，各原子按晶格位置外移，原子大小不变，每根键两端仍连着原来的两个原子。右侧的文字不动。",
            _diamond(),
            [
                {"t": "offset_shifted", "name": n, "d": [fx * 10, fy * 10], "items_only": True}
                for n, (fx, fy) in LATTICE.items()
                if n != "c00"
            ],
            lattice,
            below=bonds,
            # 位置由这题自己改的原子：整条豁免隐含比较，位置与大小由 `final` 逐个量
            may_touch=[n for n in atoms if n != "c00"],
            final=[
                {
                    "t": "center_rel",
                    "name": n,
                    "ref": "c00",
                    "d": [fx * CELL_MM * k, fy * CELL_MM * k],
                }
                for n, (fx, fy) in LATTICE.items()
            ]
            + [{"t": "size_kept", "names": atoms}, {"t": "center_kept", "name": "c00"}],
            solution=spread,
            counterexamples=[
                _bad("漏挪一个内部原子", "param", [op for op in spread if op["id"] != "@id:i2"]),
                _bad("键钉在原处", "linkage", [*spread, _move("b_i2_c11", 0, 0)]),
                _bad("原子也跟着放大", "param", [*spread, _resize("fc", (6.25, 6.25), "center")]),
            ],
        ),  # fmt: skip
        _new_task(
            "C-d02-atom-radius",
            "medium",
            "这是金刚石晶胞沿 [001] 的投影。把所有原子的半径放大到现在的 1.5 倍，原子中心的位置不变，键仍然连着原子。",
            _diamond(),
            [{"t": "size_scaled", "name": n, "factor": 1.5} for n in atoms],
            radius,
            below=bonds,
            final=[{"t": "center_kept", "names": atoms}],
            solution=fatter,
            counterexamples=[
                _bad("只改宽高，中心全偏了", "param", [_set(n, w=7.5, h=7.5) for n in atoms]),
                _bad("漏了一个原子", "param", fatter[:-1]),
                _bad("动了一根键", "collateral", [*fatter, _move("b_i1_c00", 3, 0)]),
            ],
        ),
    ]


def _c_tasks() -> list[dict]:
    refs = {r["id"]: r for r in hx_refs.REFS}
    out = []

    def task(
        tid,
        rid,
        instruction,
        predicates,
        edit,
        may_touch=None,
        *,
        solution,
        counterexamples,
        final=None,
    ):
        start = refs[rid]["items"]
        ref_items = copy.deepcopy(start)
        edit(ref_items)
        out.append(
            {
                "id": tid,
                "type": "C",
                "tier": refs[rid]["tier"],
                "ref": rid,
                "instruction": instruction,
                "predicates": predicates,
                "may_touch": may_touch or [],
                "reference": ref_items,
                "final": final or [],
                "solution": solution,
                "counterexamples": counterexamples,
            }
        )

    def halve(items):
        _item(items, "mem")["size_mm"][0] = 33.0
        _item(items, "mem_core")["size_mm"][0] = 31.4
        _item(items, "rec")["at"]["offset_mm"][0] = 16.5

    task("C-s01-halve-membrane", "s01-single-receptor", "把细胞膜缩短一半（受体仍在膜的正中）。",
         [{"t": "size_scaled", "name": "mem", "axis": 0, "factor": 0.5}], halve, ["mem_core", "rec"],
         final=[_rel("rec", "mem", axis=0), _rel("mem_core", "mem")],
         solution=[_set("mem", w=33.0), _set("mem_core", w=31.4), _move("rec", -16.5, 0)],
         counterexamples=[
             _bad("缩了膜，受体钉在原处", "linkage", [_set("mem", w=33.0), _set("mem_core", w=31.4), _move("rec", 0, 0)]),
             _bad("顺手改了标签", "collateral", [_set("mem", w=33.0), _set("mem_core", w=31.4), _move("rec", -16.5, 0), _set("t_mem", text="膜")]),
         ])  # fmt: skip

    def bigger_head(items):
        _item(items, "rec_head")["size_mm"] = [12.0, 12.0]

    task("C-s01-bigger-head", "s01-single-receptor", "把受体胞外的头放大一倍。",
         [{"t": "size_scaled", "name": "rec_head", "factor": 2}], bigger_head,
         solution=[_resize("rec_head", (12.0, 12.0), "s")],
         counterexamples=[
             _bad("放大了柄而不是头", "param", [_resize("rec", (4.0, 32.0), "s")]),
             _bad("把标签钉在原处，压到放大的头上", "gate", [_resize("rec_head", (12.0, 12.0), "s"), _move("t_rec", 0, 0)]),
             _bad("把标签挪离了头", "linkage", [_resize("rec_head", (12.0, 12.0), "s"), _move("t_rec", 12, 0)]),
         ])  # fmt: skip

    def recolor(items):
        _item(items, "ion_out")["fill"] = "#DA7452"

    task("C-s02-accent-ion", "s02-ion-channel", "把胞外的钠离子换成强调色（#DA7452）填充。",
         [{"t": "fill_equals", "name": "ion_out", "to": "#DA7452"}], recolor,
         solution=[_set("ion_out", fill="#DA7452")],
         counterexamples=[
             _bad("连描边一起改", "collateral", [_set("ion_out", fill="#DA7452", color="#000000")]),
             _bad("没换成强调色", "param", [_set("ion_out", fill="#000000")]),
         ])  # fmt: skip

    def bigger(items):
        for n in ("lig1", "lig2"):
            _item(items, n)["size_mm"] = [7.2, 7.2]

    task("C-m01-bigger-ligands", "m01-egfr-three-step", "把两个 EGF 配体都放大到原来的两倍。",
         [{"t": "size_scaled", "name": n, "factor": 2} for n in ("lig1", "lig2")], bigger,
         solution=[_resize(n, (7.2, 7.2), "center") for n in ("lig1", "lig2")],
         counterexamples=[_bad("只放大一个", "param", [_resize("lig1", (7.2, 7.2), "center")])])  # fmt: skip

    def squarify(items):
        _item(items, "enz")["shape"] = "rect"

    task("C-m02-square-kinase", "m02-gpcr-cascade", "把激酶（最右边那个）画成矩形。",
         [{"t": "shape_changed", "name": "enz", "to": "rect"}], squarify,
         solution=[_set("enz", shape="rect")],
         counterexamples=[_bad("换错了形状种类", "param", [_set("enz", shape="diamond")])])  # fmt: skip

    def more_ions(items):
        i = items.index(_item(items, "i1"))
        items.insert(i, shp("o5", "ellipse", A("mem", "n", (-4, -12)), (3.2, 3.2), "soluble"))

    task("C-m03-one-more-ion", "m03-ion-gradient", "胞外再多加一个钠离子（一个圆点）。",
         [{"t": "count_delta", "kind": "shape", "delta": 1}], more_ions,
         solution=[_add_ion("o5", (-4, -12))],
         counterexamples=[_bad("多加了两个", "param", [_add_ion("o5", (-4, -12)), _add_ion("o6", (4, -12))])])  # fmt: skip

    def thick(items):
        for it in items:
            if it.get("kind") in ("shape", "arrow"):
                it["strokePt"] = 1.5

    task("C-c01-thick-lines", "c01-cell-organelles", "整体换成粗线条风格：所有形状和箭头的线宽不小于 1.5 pt。",
         [{"t": "stroke_min", "min_pt": 1.5}], thick,
         solution=[{"op": "@set_kinds", "kinds": ["shape", "arrow"], "set": {"strokePt": 1.5}}],
         counterexamples=[_bad("漏了箭头", "param", [{"op": "@set_kinds", "kinds": ["shape"], "set": {"strokePt": 1.5}}])])  # fmt: skip

    def shorter(items):
        for k in range(7, 11):
            items.remove(_item(items, f"act{k}"))

    beads = [f"act{k}" for k in range(1, 11)]
    task("C-n03-shorter-actin", "n03-integrin-actin", "把肌动蛋白丝缩短到 6 颗珠子，从哪一端去掉都可以。",
         [{"t": "count_prefix", "prefix": "act", "n": 6}], shorter, beads,
         final=[{"t": "run_kept", "names": beads}],
         solution=[_delete(f"act{k}") for k in range(7, 11)],
         counterexamples=[
             _bad("只删了两颗", "param", [_delete(f"act{k}") for k in range(9, 11)]),
             _bad("从中间挖掉四颗", "param", [_delete(f"act{k}") for k in range(3, 7)]),
             _bad("剩下的珠子挪了位置", "param", [*[_delete(f"act{k}") for k in range(7, 11)], _move("act6", 3, 0)]),
         ])  # fmt: skip

    def thicker(items):
        _item(items, "mem")["size_mm"][1] = 7.8
        _item(items, "mem_core")["size_mm"][1] = 3.3

    task("C-n10-thicker-membrane", "n10-membrane-proteins", "把细胞膜加厚到原来的 1.5 倍（宽度不变）。",
         [{"t": "size_scaled", "name": "mem", "axis": 1, "factor": 1.5}], thicker, ["mem_core"],
         final=[_rel("mem_core", "mem")],
         solution=[_set("mem", h=7.8), _resize("mem_core", (64.4, 3.3), "center"), _move("mem_core", 0, 1.3)],
         counterexamples=[
             _bad("改成了加宽", "param", [_set("mem", w=92.0)]),
             _bad("膜芯留在原来的高度", "linkage", [_set("mem", h=7.8), _move("mem_core", 0, 0)]),
         ])  # fmt: skip

    def rename(items):
        _item(items, "t_mr")["text"] = "信使 RNA"

    task("C-n04-rename-mrna", "n04-transcription", "把「mRNA」这个标签改成「信使 RNA」。",
         [{"t": "text_equals", "name": "t_mr", "text": "信使 RNA"}], rename,
         solution=[_set("t_mr", text="信使 RNA")],
         counterexamples=[_bad("改了别的字号", "collateral", [_set("t_mr", text="信使 RNA"), _set("t_tf", sizePt=8)])])  # fmt: skip
    return out + _particle_tasks() + _diamond_tasks()


def build() -> dict:
    refs = hx_refs.REFS
    tasks: list[dict] = []
    for r in refs:
        tasks.append(
            {
                "id": f"A-{r['id']}",
                "type": "A",
                "tier": r["tier"],
                "ref": r["id"],
                "instruction": r["describe"],
            }
        )
    for r in refs:
        tasks.append(
            {
                "id": f"B-{r['id']}",
                "type": "B",
                "tier": r["tier"],
                "ref": r["id"],
                "image": f"refs/{r['id']}.png",
                "instruction": B_INSTRUCTION,
            }
        )
    tasks += _c_tasks()
    # C 类的标准答案必须过自己的判据（条目级，不要组件）
    byref = {r["id"]: r for r in refs}
    for t in tasks:
        if t["type"] == "C":
            got = P.evaluate(t, t.get("start") or byref[t["ref"]]["items"], t["reference"])
            assert got["ok"], (t["id"], got)
    return {
        "version": 1,
        "page": PAGE,
        "canvas": base_canvas(hx_refs.PAGE),
        "refs": [
            {
                "id": r["id"],
                "tier": r["tier"],
                "title": r["title"],
                "style": r["style"],
                **(
                    {"style_note": r["style_note"], "svg": r["svg"], "expect": r["expect"]}
                    if r["style"] == "foreign"
                    else {}
                ),
                "png": f"refs/{r['id']}.png",
                "provenance": f"refs/{r['id']}.provenance.json",
                "items": r["items"],
            }
            for r in refs
        ],
        "tasks": tasks,
    }


def main() -> int:
    text_ = json.dumps(build(), ensure_ascii=False, indent=1) + "\n"
    if "--check" in sys.argv:
        return 0 if OUT.read_text(encoding="utf-8") == text_ else 1
    OUT.write_text(text_, encoding="utf-8")
    c = json.loads(text_)
    print(f"写出 {OUT}（{len(c['refs'])} 张参考图、{len(c['tasks'])} 题）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
