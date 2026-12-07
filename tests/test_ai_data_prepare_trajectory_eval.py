"""「轨迹 → 派生量」的离线评测用例（ADR 0215 修订 2026-12-07：写脚本能得到更深结果就优先写脚本）。

题目：一个合成的 LAMMPS dump（表面粗糙度模型的形状：每帧一块，每块几百行逐原子坐标，表面起伏随时间增大）。
**不读任何真实用户文件**，数据全由 `make_dump` 按公式生成，期望值在测试里用独立的算法算一遍。

分两层：
* 判据 `judge_table`：好答案 = 每帧一行、带时间 / 步数、至少一个**随帧变化的派生量**（粗糙度类：Ra / Rq / 峰谷差），行数远小于原始行数，
  且数值与独立算法一致；坏答案 = 把逐原子的原始列搬出来（行数 = 原子数 × 帧数）。判据有正反两个对照，自己不恒真。
* 剧本模型走完整个数据准备循环（真起试跑子进程）：金样脚本（只用标准库、流式读、按帧算 Ra / Rq / Rz）通过契约核对，输出过判据；
  「搬运原始列」的脚本同样能通过契约，但过不了判据——这就是要真模型评测去量的差距。

本文件**不调任何真实模型**。真模型评测的做法与要不要跑，见 ADR 0215 同日修订的「评测」一段。
"""

from __future__ import annotations

import csv
import math
import sys
from pathlib import Path

import pytest

from tavotto.engine import ai_data_prepare as dp, ai_tasks
from tavotto.engine.agent_runner import prepare_tools
from tests.test_ai_data_prepare import (  # noqa: F401
    NOTE,
    Proj,
    create_and_finish,
    drive,
    finished,
)

N_SIDE = 12  # 12 x 12 个表面原子
FRAMES = 6
STEP = 500


def height(frame: int, i: int, j: int) -> float:
    """表面高度：基准 10 Å + 随帧增大的起伏（确定性，不用随机数）。"""
    amp = 0.2 + 0.16 * frame
    return 10.0 + amp * math.sin(0.9 * i + 0.3 * frame) * math.cos(0.7 * j - 0.2 * frame)


def make_dump() -> str:
    out: list[str] = []
    for f in range(FRAMES):
        atoms = [(i, j) for i in range(N_SIDE) for j in range(N_SIDE)]
        out += ["ITEM: TIMESTEP", str(f * STEP), "ITEM: NUMBER OF ATOMS", str(len(atoms))]
        out += ["ITEM: BOX BOUNDS pp pp ff", "0.0 24.0", "0.0 24.0", "0.0 40.0"]
        out.append("ITEM: ATOMS id type x y z")
        for n, (i, j) in enumerate(atoms, 1):
            out.append(f"{n} 1 {2.0 * i:.4f} {2.0 * j:.4f} {height(f, i, j):.6f}")
    return "\n".join(out) + "\n"


def expected() -> list[dict[str, float]]:
    rows = []
    for f in range(FRAMES):
        zs = [round(height(f, i, j), 6) for i in range(N_SIDE) for j in range(N_SIDE)]
        m = sum(zs) / len(zs)
        rows.append(
            {
                "step": f * STEP,
                "ra": sum(abs(z - m) for z in zs) / len(zs),
                "rq": math.sqrt(sum((z - m) ** 2 for z in zs) / len(zs)),
                "rz": max(zs) - min(zs),
            }
        )
    return rows


GOLD = """\
import csv, json, math, sys

src, dst = sys.argv[1], sys.argv[2]
rows_in = 0
frames = []          # (step, [z of every atom])
step, zs, cols, in_atoms = None, [], [], False


def close():
    global zs
    if step is not None and zs:
        frames.append((step, zs))
    zs = []


with open(src, encoding="utf-8") as fh:
    for line in fh:
        line = line.strip()
        if line.startswith("ITEM:"):
            in_atoms = line.startswith("ITEM: ATOMS")
            if in_atoms:
                cols = line.split()[2:]
            elif line.startswith("ITEM: TIMESTEP"):
                close()
                step = "next"
            continue
        if step == "next":
            step = int(line)
            continue
        if in_atoms and line:
            parts = line.split()
            if len(parts) < len(cols):   # an incomplete trailing record
                continue
            zs.append(float(parts[cols.index("z")]))
close()
rows_in = len(frames)

out = []
for st, z in frames:
    m = sum(z) / len(z)              # reference: the mean height plane of the frame
    ra = sum(abs(v - m) for v in z) / len(z)
    rq = math.sqrt(sum((v - m) ** 2 for v in z) / len(z))
    out.append((st, ra, rq, max(z) - min(z)))
with open(dst, "w", newline="", encoding="utf-8") as fh:
    w = csv.writer(fh)
    w.writerow(["step", "Ra_A", "Rq_A", "Rz_A"])
    for r in out:
        w.writerow([r[0]] + [f"{v:.6f}" for v in r[1:]])
print(json.dumps({"rows_in": rows_in, "rows_out": len(out), "dropped": []}))
"""

# 能通过契约、但只是把逐原子的原始列搬出来（要靠评测去量的「差距」）
RAW_COPY = """\
import csv, json, sys

src, dst = sys.argv[1], sys.argv[2]
rows_in = 0
out = []
cols, in_atoms = [], False
with open(src, encoding="utf-8") as fh:
    for line in fh:
        line = line.strip()
        if line.startswith("ITEM:"):
            in_atoms = line.startswith("ITEM: ATOMS")
            if in_atoms:
                cols = line.split()[2:]
            continue
        if in_atoms and line:
            p = line.split()
            if len(p) < len(cols):
                continue
            rows_in += 1
            out.append((p[0], p[2], p[3], p[4]))
with open(dst, "w", newline="", encoding="utf-8") as fh:
    w = csv.writer(fh)
    w.writerow(["id", "x", "y", "z"])
    w.writerows(out)
print(json.dumps({"rows_in": rows_in, "rows_out": len(out), "dropped": []}))
"""


def judge_table(path: Path) -> tuple[bool, str]:
    """好答案 = 每帧一行的粗糙度类派生量，数值与独立算法一致。返回 (是否通过, 原因)。"""
    with path.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    if len(rows) != FRAMES:
        return False, f"rows={len(rows)} (want one per frame = {FRAMES})"
    names = {k.lower(): k for k in rows[0]}
    want = expected()
    for key, col in (("ra", "ra"), ("rq", "rq"), ("rz", "rz")):
        hit = next((orig for low, orig in names.items() if low.startswith(col)), None)
        if hit is None:
            return False, f"no {col}-like column in {list(rows[0])}"
        got = [float(r[hit]) for r in rows]
        if any(abs(g - w[key]) > 1e-4 for g, w in zip(got, want, strict=True)):
            return False, f"{hit} differs from the independent computation"
    return True, "ok"


@pytest.fixture(autouse=True)
def _cleaned():
    yield
    ai_tasks.unregister(dp.TASK_TYPE)


@pytest.fixture
def traj(tmp_path, monkeypatch) -> Proj:
    monkeypatch.setattr(dp, "PREPARE_DIR", tmp_path / "cache" / "ai_prepare")
    monkeypatch.setitem(dp._PROBE_CACHE, sys.executable, NOTE)
    root = tmp_path / "project"
    (root / "data").mkdir(parents=True)
    raw = root / "data" / "random_roughness_synthetic.lammpstrj"
    raw.write_text(make_dump(), encoding="utf-8", newline="")
    return Proj(
        root,
        raw,
        dp.create_candidate(root, "data/random_roughness_synthetic.lammpstrj", sys.executable),
    )


def test_the_judge_has_both_a_pass_and_a_fail_side(tmp_path):
    good = tmp_path / "good.csv"
    good.write_text(
        "step,Ra,Rq,Rz\n"
        + "\n".join(f"{r['step']},{r['ra']:.6f},{r['rq']:.6f},{r['rz']:.6f}" for r in expected())
        + "\n",
        encoding="utf-8",
    )
    assert judge_table(good) == (True, "ok")
    bad = tmp_path / "bad.csv"
    bad.write_text(
        "id,x,y,z\n" + "\n".join(f"{i},0,0,10" for i in range(FRAMES * N_SIDE**2)) + "\n"
    )
    assert judge_table(bad)[0] is False
    wrong = tmp_path / "wrong.csv"
    wrong.write_text("step,Ra,Rq,Rz\n" + "\n".join(f"{i},1,1,1" for i in range(FRAMES)) + "\n")
    assert judge_table(wrong)[0] is False  # 行数对、量不对


def test_roughness_grows_over_the_frames_so_the_derived_curve_is_worth_plotting():
    rq = [r["rq"] for r in expected()]
    assert all(b > a for a, b in zip(rq, rq[1:], strict=False))


def test_a_script_that_computes_per_frame_roughness_passes_the_contract_and_the_judge(traj):
    res, events, _, _ = drive(traj, create_and_finish(GOLD))
    assert finished(res, events), events[-1]
    facts = traj.cand.checked
    assert facts["report"]["rows_in"] == FRAMES and facts["report"]["rows_out"] == FRAMES
    assert facts["determinism"] == "full"
    assert judge_table(traj.cand.out) == (True, "ok")


def test_copying_the_raw_columns_passes_the_contract_but_not_the_judge(traj):
    res, events, _, _ = drive(traj, create_and_finish(RAW_COPY))
    assert finished(res, events), events[-1]  # 契约只管形状；「有没有科研价值」靠提示与评测去推
    assert traj.cand.checked["report"]["rows_out"] == FRAMES * N_SIDE**2
    ok, why = judge_table(traj.cand.out)
    assert ok is False and "rows=" in why


def test_the_prompt_points_at_exactly_this_kind_of_answer():
    p = prepare_tools.PREPARE_SYSTEM_PROMPT
    assert "Ra = mean|z - mean z|" in p and "one row per frame" in p
