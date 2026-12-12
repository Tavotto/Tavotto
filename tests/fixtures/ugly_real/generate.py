"""「难看但真实」样例包的生成器与清单（全部合成、确定性生成，不来自任何用户文件）。

静态的只有 `scripts/` 里的脚本；数据 CSV、超长文件名、60+ 个混杂文件的文件夹都在用的时候生成
（不提交进仓库，体积小也不怕编码被 git 改写）。

    from generate import SAMPLES, build_kit, build_many_files
    build_kit(dest)          # dest/*.py + dest/data/*.csv + dest/<超长中文名>.py|.csv
    build_many_files(dest)   # dest/ 下 64 个混杂文件（含子文件夹）

`SAMPLES` 是清单的唯一出处：`README.md` 每个样例一行（反引号里写样例 id）、`tests/test_ugly_real_samples.py`
逐个核对、`scripts/beta_walkthrough.py` 按 id 找文件。加样例先加这里，再加 README 一行。
"""

from __future__ import annotations

import random
import shutil
from dataclasses import dataclass
from pathlib import Path

KIT = Path(__file__).resolve().parent
SCRIPTS = KIT / "scripts"

#: 超长中文文件名（含空格与全角括号）。UTF-8 约 150 字节，留足 255 字节单段上限的余量。
LONG_STEM = (
    "第三章 等离子体处理后表面粗糙度随抛光时间变化的对比（含误差棒与拟合曲线）最终版 v12 修订"
)
LONG_SCRIPT = f"{LONG_STEM}.py"
LONG_DATA = f"{LONG_STEM} 原始数据.csv"
MANY_FILES_COUNT = 64


@dataclass(frozen=True)
class Sample:
    #: README 里反引号里写的那个 id（文件样例就是文件名）
    id: str
    #: script | data | names | folder
    kind: str
    #: 脚本类：True = 应该渲染成功；False = 应该失败（缺包 / 跑到一半失败）；None = 不适用
    renders: bool | None = None
    #: 失败脚本的错误里应出现的文字
    error_has: str | None = None


SAMPLES: tuple[Sample, ...] = (
    Sample("bars_stacked_pct.py", "script", True),
    Sample("bars_grouped_long_titles.py", "script", True),
    Sample("bars_value_labels_edge.py", "script", True),
    Sample("bars_rotated_annot_log.py", "script", True),
    Sample("panels_abcd_inside.py", "script", True),
    Sample("fonts_type3.py", "script", True),
    Sample("missing_pkg_invented.py", "script", False, "tavotto_ugly_labkit"),
    Sample(
        "missing_pkg_repairable.py", "script", None
    ),  # 缺 humanize：渲染结果取决于解释器装没装它
    Sample("missing_pkg_scipy.py", "script", None),  # 渲染结果取决于解释器装没装 scipy
    Sample("fails_halfway.py", "script", False, "intensity"),
    Sample("render_then_break.py", "script", True),
    Sample("gbk_zh.csv", "data"),
    Sample("units_second_row.csv", "data"),
    Sample("two_tables.csv", "data"),
    Sample("semicolon_decimal_comma.csv", "data"),
    Sample("all_text.csv", "data"),
    Sample("empty.csv", "data"),
    Sample("long_column_names.csv", "data"),
    Sample("utf16_bom.csv", "data"),
    Sample("merge_a.csv", "data"),
    Sample("merge_b_units_row.csv", "data"),
    Sample("merge_c_gbk.csv", "data"),
    Sample("merge_d.csv", "data"),
    Sample("long-name-zh-script", "names", True),
    Sample("long-name-zh-data", "names"),
    Sample("many-files-folder", "folder"),
)

#: 脚本里的数据文件放在 `data/`；超长名的两个文件放项目根（名字就是考点，不再多套一层）
STATIC_SCRIPTS = tuple(s.id for s in SAMPLES if s.kind == "script")


def _gbk_zh() -> bytes:
    rows = ["时间(min),转化率(%),样品"]
    for i, t in enumerate(range(0, 60, 6)):
        rows.append(
            f"{t},{round(100 * (1 - 2.718281828 ** (-t / 20)), 1)},{'催化剂' if i % 2 else '空白'}"
        )
    return ("\n".join(rows) + "\n").encode("gbk")


def _units_second_row() -> bytes:
    rows = ["time,temperature,pressure", "s,K,kPa"]
    for i in range(12):
        rows.append(f"{i * 5},{300 + i * 2.5},{101.3 - i * 0.4:.1f}")
    return ("\n".join(rows) + "\n").encode()


def _two_tables() -> bytes:
    a = ["Table 1. Calibration", "conc,signal"] + [f"{c},{c * 1.9 + 0.1:.2f}" for c in range(1, 7)]
    b = ["Table 2. Samples", "sample,conc", "S1,2.4", "S2,3.9", "S3,5.1"]
    return ("\n".join([*a, "", "", *b]) + "\n").encode()


def _semicolon_decimal_comma() -> bytes:
    rows = ["Zeit;Wert;Fehler"]
    for i in range(10):
        rows.append(f"{i};{(i * 0.75 + 0.5):.2f};{0.1 + i * 0.01:.2f}".replace(".", ","))
    return ("\n".join(rows) + "\n").encode("utf-8")


def _all_text() -> bytes:
    rows = [
        "sample,group,note",
        "A1,control,clear",
        "A2,control,cloudy",
        "B1,treated,clear",
        "B2,treated,precipitate",
    ]
    return ("\n".join(rows) + "\n").encode()


def _long_column_names() -> bytes:
    names = [
        "Surface roughness of the polished wafer measured by atomic force microscopy over a 5 um by 5 um area after plasma-assisted chemical mechanical polishing (nm)",
        "Material removal rate under the standard slurry flow and down force conditions used in the second polishing step (nm per min)",
        "Zeta potential of the silica abrasive particles dispersed in the slurry at the adjusted pH value (mV)",
    ]
    rows = [",".join(f'"{n}"' for n in names)]
    for i in range(8):
        rows.append(f"{1.6 - i * 0.12:.2f},{40 + i * 5},{-30 - i}")
    return ("\n".join(rows) + "\n").encode()


def _utf16_bom() -> bytes:
    rows = ["温度,电阻"] + [f"{300 + i * 10},{1.2 + i * 0.05:.3f}" for i in range(9)]
    return ("\n".join(rows) + "\n").encode("utf-16")  # 带 BOM


def _merge_series(run: int, *, gbk: bool = False, units_row: bool = False) -> bytes:
    """同一台仪器的几次测量：列名相同（`时间(s)`、`强度(a.u.)`），只是文件的「难认」法不同。放在 `data/merge_series/` 里，名字连续，Shift 能框成一段。"""
    rows = ["时间(s),强度(a.u.)"]
    if units_row:
        rows.append("s,a.u.")
    rows += [
        f"{t},{round(10 + run * 2 + 6 * (1 - 2.718281828 ** (-t / 8)), 2)}" for t in range(0, 40, 4)
    ]
    return ("\n".join(rows) + "\n").encode("gbk" if gbk else "utf-8")


#: 相对 `data/` 的路径 → 内容；`merge_series/` 里四份列名一致、能合成一张图的数据（好认两份、一份 GBK、一份第二行是单位；难认的 b 排在 a 和 c 中间，Shift 框 a–d 时它在选区**当中**）
MERGE_DIR = "merge_series"
MERGE_FILES: dict[str, bytes] = {
    "merge_a.csv": _merge_series(0),
    "merge_b_units_row.csv": _merge_series(1, units_row=True),
    "merge_c_gbk.csv": _merge_series(2, gbk=True),
    "merge_d.csv": _merge_series(3),
}

DATA_FILES: dict[str, bytes] = {
    "gbk_zh.csv": _gbk_zh(),
    "units_second_row.csv": _units_second_row(),
    "two_tables.csv": _two_tables(),
    "semicolon_decimal_comma.csv": _semicolon_decimal_comma(),
    "all_text.csv": _all_text(),
    "empty.csv": b"",
    "long_column_names.csv": _long_column_names(),
    "utf16_bom.csv": _utf16_bom(),
}


def long_script_text() -> str:
    return (
        '"""合成样例：文件名很长（中文 + 空格 + 全角括号）的脚本；产物也跟着是长名。"""\n\n'
        "from pathlib import Path\n\n"
        "import matplotlib\n\n"
        'matplotlib.use("Agg")\n'
        "import matplotlib.pyplot as plt\n\n"
        "OUT = Path(__file__).resolve().parent\n\n\n"
        "def main():\n"
        "    fig, ax = plt.subplots(figsize=(3.4, 2.6))\n"
        "    ax.plot([0, 20, 40, 60], [1.6, 1.1, 0.7, 0.2], marker='o')\n"
        '    ax.set_xlabel("Polishing time (min)")\n'
        '    ax.set_ylabel("Ra (nm)")\n'
        "    fig.tight_layout()\n"
        "    fig.savefig(OUT / (Path(__file__).stem + '.pdf'))\n\n\n"
        'if __name__ == "__main__":\n'
        "    main()\n"
    )


def build_kit(dest: Path) -> dict[str, Path]:
    """把样例包写进 `dest`（已存在的同名文件覆盖）。返回 `{样例 id: 路径}`。"""
    dest = Path(dest)
    (dest / "data").mkdir(parents=True, exist_ok=True)
    out: dict[str, Path] = {}
    for sid in STATIC_SCRIPTS:
        shutil.copyfile(SCRIPTS / sid, dest / sid)
        out[sid] = dest / sid
    for name, blob in DATA_FILES.items():
        (dest / "data" / name).write_bytes(blob)
        out[name] = dest / "data" / name
    (dest / "data" / MERGE_DIR).mkdir(exist_ok=True)
    for name, blob in MERGE_FILES.items():
        (dest / "data" / MERGE_DIR / name).write_bytes(blob)
        out[name] = dest / "data" / MERGE_DIR / name
    (dest / LONG_SCRIPT).write_text(long_script_text(), encoding="utf-8")
    out["long-name-zh-script"] = dest / LONG_SCRIPT
    (dest / LONG_DATA).write_bytes(_units_second_row())
    out["long-name-zh-data"] = dest / LONG_DATA
    return out


def build_many_files(dest: Path) -> Path:
    """`dest` 下写 64 个混杂文件（csv / tsv / txt / dat / 脚本 / 笔记，分在根与三个子文件夹里），名字和内容由固定种子决定。"""
    dest = Path(dest)
    rng = random.Random(20261211)
    dest.mkdir(parents=True, exist_ok=True)
    folders = ["", "batch A", "batch B", "归档 2025"]
    n = 0
    for i in range(36):
        folder = folders[i % len(folders)]
        d = dest / folder if folder else dest
        d.mkdir(exist_ok=True)
        rows = ["x,y,err"] + [
            f"{j},{rng.uniform(0, 10):.3f},{rng.uniform(0, 1):.3f}" for j in range(20)
        ]
        (d / f"run_{i:02d}_{rng.choice(['XRD', 'FTIR', 'AFM', 'UV', 'TGA'])}.csv").write_text(
            "\n".join(rows) + "\n"
        )
        n += 1
    for i in range(8):
        d = dest / folders[i % len(folders)]
        rows = ["t\tI"] + [f"{j}\t{rng.uniform(0, 5):.2f}" for j in range(15)]
        (d / f"scan_{i:02d}.tsv").write_text("\n".join(rows) + "\n")
        n += 1
    for i in range(6):
        rows = [f"{j} {rng.uniform(0, 3):.3f}" for j in range(25)]
        (dest / f"trace_{i}.dat").write_text("\n".join(rows) + "\n")
        n += 1
    for i in range(6):
        (dest / f"notes_{i}.txt").write_text(
            f"实验记录 {i}\n温度 25 C，湿度 40%。\n", encoding="utf-8"
        )
        n += 1
    for i in range(4):
        (dest / f"fig_{i}.py").write_text(
            "import matplotlib\nmatplotlib.use('Agg')\nimport matplotlib.pyplot as plt\n\n\n"
            f"def main():\n    fig, ax = plt.subplots()\n    ax.plot([0, 1], [0, {i + 1}])\n    fig.savefig('fig_{i}.pdf')\n",
            encoding="utf-8",
        )
        n += 1
    # 难认的几份混在里面
    for name, blob in list(DATA_FILES.items())[:4]:
        (dest / "归档 2025" / f"混入_{name}").write_bytes(blob)
        n += 1
    assert n == MANY_FILES_COUNT, n
    return dest


def count_files(root: Path) -> int:
    return sum(1 for p in Path(root).rglob("*") if p.is_file())


if __name__ == "__main__":  # 手动看一眼：python generate.py <目录>
    import sys

    target = Path(sys.argv[1] if len(sys.argv) > 1 else "ugly_real_out")
    print(f"kit: {len(build_kit(target))} 个样例 -> {target}")
    print(f"many: {count_files(build_many_files(target.parent / (target.name + '_many')))} 个文件")
