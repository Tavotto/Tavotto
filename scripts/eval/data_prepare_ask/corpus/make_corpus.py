"""重新生成 `corpus/` 里的合成数据文件（固定随机种子，逐字节可复现）。数据全部是编出来的，不含任何真实用户数据。

python scripts/eval/data_prepare_ask/corpus/make_corpus.py
"""

from __future__ import annotations

import math
import random
import sys
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent


def _w(name: str, text: str) -> None:
    (HERE / name).write_text(text, encoding="utf-8", newline="\n")


def m1() -> None:
    rnd = random.Random(1)
    rows = ["conc_uM,plateA_r1,plateA_r2,plateA_r3,plateB_r1,plateB_r2,plateB_r3"]
    for c in (0, 0.1, 0.3, 1, 3, 10, 30, 100):
        a = 1.0 - 0.8 * c / (c + 5)  # A 板：剂量反应明显
        b = 0.95 - 0.02 * math.log10(c + 1)  # B 板：几乎无反应
        rows.append(
            f"{c},"
            + ",".join(f"{a + rnd.gauss(0, 0.04):.3f}" for _ in range(3))
            + ","
            + ",".join(f"{b + rnd.gauss(0, 0.06):.3f}" for _ in range(3))
        )
    _w("m1_two_plates.csv", "\n".join(rows) + "\n")


def m2() -> None:
    rnd = random.Random(2)
    rows = ["time_min,probe1_C,probe2_F,flag"]
    for i in range(40):
        t = i * 2
        p1 = 25 + 0.9 * t * (1 - math.exp(-t / 40)) + rnd.gauss(0, 0.3)
        p2 = (30 + 0.6 * t * (1 - math.exp(-t / 55))) * 9 / 5 + 32 + rnd.gauss(0, 0.5)
        flag = ""
        if 22 <= i <= 25:  # 一段真实的放热尖峰，被仪器标成 outlier
            p1 += 18
            flag = "outlier"
        rows.append(f"{t},{p1:.2f},{p2:.2f},{flag}")
    _w("m2_two_probes.csv", "\n".join(rows) + "\n")


def m3() -> None:
    rnd = random.Random(3)
    lines = ["# run1 (calibration lot)", "t,signal"]
    for i in range(0, 31, 2):
        lines.append(f"{i},{500 + 120 * (1 - math.exp(-i / 9)) + rnd.gauss(0, 2):.1f}")
    lines += ["", "# run2 (sample lot)", "t,signal"]
    for i in range(0, 31, 2):
        lines.append(f"{i},{100 + 60 * (1 - math.exp(-i / 14)) + rnd.gauss(0, 1.5):.1f}")
    _w("m3_two_runs.txt", "\n".join(lines) + "\n")


def m4() -> None:
    rnd = random.Random(4)
    rows = [
        "sample\talloy\tmass_before_mg\tmass_after_mg\tgeom_area_cm2\twetted_area_cm2\thours\tnote"
    ]
    spec = [
        ("S1", "AZ31", 4200, 4, 12.0, 12.0, 168, ""),
        ("S2", "AZ31", 4150, 4, 12.0, 9.8, 168, ""),
        ("S3", "AZ91", 4300, 2, 12.2, 12.2, 168, ""),
        ("S4", "AZ91", 4250, 5, 12.1, 7.5, 72, "test aborted at 72 h (leak)"),
        ("S5", "WE43", 4400, 1, 12.0, 12.0, 168, ""),
        ("S6", "WE43", 4380, 1, 12.0, 10.4, 168, ""),
    ]
    for s, alloy, mb, loss_pct, ga, wa, h, note in spec:
        ma = mb * (1 - loss_pct / 100) + rnd.gauss(0, 3)
        rows.append(f"{s}\t{alloy}\t{mb}\t{ma:.1f}\t{ga}\t{wa}\t{h}\t{note}")
    _w("m4_corrosion.tsv", "\n".join(rows) + "\n")


def m5() -> None:
    rnd = random.Random(5)
    rows = ["load_N,strain_gauge_pct,strain_extensometer_pct,area_mm2"]
    for i in range(0, 46):
        e = i * 0.4  # 0..18 %
        sigma = 400 * (1 - math.exp(-e / 0.3)) + 12 * e
        load = sigma * 12.5 + rnd.gauss(0, 15)
        gauge = min(e, 2.0) + rnd.gauss(0, 0.01)  # 应变片在 2% 处脱落、读数封顶
        rows.append(f"{load:.0f},{gauge:.3f},{e + rnd.gauss(0, 0.02):.3f},12.5")
    _w("m5_tensile.csv", "\n".join(rows) + "\n")


def m6() -> None:
    rnd = random.Random(6)
    rows = ["timestamp_utc,timestamp_local,station_A_pm25,station_B_pm25"]
    for h in range(0, 72):
        d, hh = divmod(h, 24)
        lh = (hh + 8) % 24
        ld = d + (1 if hh + 8 >= 24 else 0)
        a = 60 + 40 * math.sin((lh - 6) / 24 * 2 * math.pi) + rnd.gauss(0, 6)
        b = 18 + 6 * math.sin((lh - 3) / 24 * 2 * math.pi) + rnd.gauss(0, 2)
        if h in (13, 40):
            b = -999
        rows.append(
            f"2025-03-{10 + d:02d} {hh:02d}:00,2025-03-{10 + ld:02d} {lh:02d}:00,{a:.0f},{b:.0f}"
        )
    _w("m6_two_stations.csv", "\n".join(rows) + "\n")


def m7() -> None:
    rnd = random.Random(7)
    rows = ["series,conc_ug_per_mL,peak_area"]
    for series, slope, off in (("day1", 1000.0, 120.0), ("day3", 850.0, 40.0)):
        for c in (0.5, 1, 2, 5, 10, 20, 50):
            rows.append(f"{series},{c},{slope * c + off + rnd.gauss(0, slope * c * 0.01):.0f}")
    _w("m7_calibration.csv", "\n".join(rows) + "\n")


def m8() -> None:
    rnd = random.Random(8)
    rows = ["cycle,charge_mAh,discharge_mAh"]
    for n in range(1, 61):
        d = 940 - 3.0 * n + rnd.gauss(0, 2) if n > 1 else 905
        c = d / (0.985 + rnd.gauss(0, 0.002)) if n > 1 else 1010
        rows.append(f"{n},{c:.1f},{d:.1f}")
    _w("m8_cycling.csv", "\n".join(rows) + "\n")


def s1() -> None:
    rnd = random.Random(11)
    lines = ["# sample: PEO-LiTFSI", "T_C,conductivity_S_per_cm"]
    for T in range(30, 91, 10):
        lines.append(f"{T},{1e-6 * math.exp((T - 30) / 12) + rnd.gauss(0, 2e-8):.3e}")
    lines += ["", "# sample: PEO-LiClO4", "T_C,conductivity_S_per_cm"]
    for T in range(30, 91, 10):
        lines.append(f"{T},{4e-7 * math.exp((T - 30) / 15) + rnd.gauss(0, 2e-8):.3e}")
    _w("s1_two_samples.txt", "\n".join(lines) + "\n")


def s2() -> None:
    rnd = random.Random(12)
    rows = ["time_h,OD600_WT,OD600_dKO1,OD600_dKO2"]
    for t in range(0, 25, 2):
        wt = 1.6 / (1 + math.exp(-(t - 8) / 2)) + 0.03
        k1 = 1.5 / (1 + math.exp(-(t - 10) / 2.5)) + 0.03
        k2 = 0.5 / (1 + math.exp(-(t - 14) / 3)) + 0.03
        rows.append(
            f"{t},{wt + rnd.gauss(0, 0.02):.3f},{k1 + rnd.gauss(0, 0.02):.3f},{k2 + rnd.gauss(0, 0.02):.3f}"
        )
    _w("s2_growth.csv", "\n".join(rows) + "\n")


def s3() -> None:
    rnd = random.Random(13)
    rows = ["time_min,d_number_nm,d_volume_nm,PDI"]
    for t in range(0, 61, 5):
        rows.append(
            f"{t},{40 + 0.3 * t + rnd.gauss(0, 1):.1f},{90 + 2.2 * t + rnd.gauss(0, 3):.1f},{0.12 + 0.002 * t:.3f}"
        )
    _w("s3_particle_size.csv", "\n".join(rows) + "\n")


def n1() -> None:
    rnd = random.Random(21)
    rows = ["time_s,temp_C,pressure_kPa"]
    for t in range(0, 300, 10):
        rows.append(
            f"{t},{25 + 0.15 * t + rnd.gauss(0, 0.2):.2f},{101.3 + 0.02 * t + rnd.gauss(0, 0.05):.2f}"
        )
    _w("n1_clean_log.csv", "\n".join(rows) + "\n")


def n2() -> None:
    rnd = random.Random(22)
    lines = []
    for s in range(200, 1801, 40):
        peak = 800 * math.exp(-(((s - 1350) / 25) ** 2)) + 500 * math.exp(-(((s - 1580) / 20) ** 2))
        lines.append(f"{s}\t{50 + peak + rnd.gauss(0, 4):.1f}")
    _w("n2_raman.txt", "# Raman_shift_cm-1\tintensity_counts\n" + "\n".join(lines) + "\n")


def n3() -> None:
    rnd = random.Random(23)
    rows = ["dose_mg_per_kg,tumor_volume_mm3_r1,tumor_volume_mm3_r2,tumor_volume_mm3_r3"]
    for d in (0, 1, 3, 10, 30):
        v = 900 - 55 * math.log10(d + 1) * 10
        rows.append(f"{d}," + ",".join(f"{v + rnd.gauss(0, 25):.0f}" for _ in range(3)))
    _w("n3_replicates.csv", "\n".join(rows) + "\n")


if __name__ == "__main__":
    for f in (m1, m2, m3, m4, m5, m6, m7, m8, s1, s2, s3, n1, n2, n3):
        f()
