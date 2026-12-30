"""app-shot 一键排版场景的样例：现场生成几张自造的脚本图（随机数固定种子），不带任何外部数据。

    python figures.py <样例名> <项目目录>

写出脚本、它们出的 PDF（与照片样例的一张 PNG）、`tavotto_registry.json`，并在 stdout 打印要按顺序加进画布的文件名。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

HEAD = """from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


def main():
    r = np.random.default_rng(1)
    x = np.linspace(0, 10, 60)
"""


def line(title: str, first: str, second: str) -> str:
    return f"""    fig, ax = plt.subplots(figsize=(3.2, 2.4), layout="constrained")
    ax.plot(x, 1 - np.exp(-x / 2), label="{first}")
    ax.plot(x, 1 - np.exp(-x / 6), label="{second}")
    ax.set_xlabel("Time (h)")
    ax.set_ylabel("Response")
    ax.set_title("{title}")
    ax.legend()
"""


def bar(title: str, label: str) -> str:
    return f"""    fig, ax = plt.subplots(figsize=(3.0, 2.6), layout="constrained")
    ax.bar(list("ABCD"), [3.2, 4.8, 2.6, 5.9])
    ax.set_ylabel("{label}")
    ax.set_title("{title}")
"""


SCATTER = """    fig, ax = plt.subplots(figsize=(3.0, 2.8), layout="constrained")
    a = r.normal(size=60)
    ax.scatter(a, a * 0.7 + r.normal(size=60) * 0.4)
    ax.set_xlabel("Normalised load")
    ax.set_ylabel("Normalised response")
    ax.set_title("Correlation")
"""

SHARED_COLORBAR = """    fig, axs = plt.subplots(1, 2, figsize=(5.2, 2.4), layout="constrained", sharey=True)
    for name, ax in zip(["Control", "Treated"], axs):
        im = ax.imshow(r.random((10, 10)), vmin=0, vmax=1, cmap="magma")
        ax.set_title(name)
        ax.set_xlabel("x (um)")
    axs[0].set_ylabel("y (um)")
    fig.colorbar(im, ax=axs, label="Signal")
"""

PHOTO = """from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

r = np.random.default_rng(3)
yy, xx = np.mgrid[0:600, 0:900]
img = np.full((600, 900), 0.18) + r.normal(0, 0.02, (600, 900))
for _ in range(28):
    cx, cy, rad = r.uniform(40, 860), r.uniform(40, 560), r.uniform(18, 48)
    img += 0.6 * np.exp(-((((xx - cx) ** 2 + (yy - cy) ** 2) / rad**2) ** 3))
plt.imsave(Path(__file__).parent / "显微照片.png", np.clip(img, 0, 1), cmap="gray", vmin=0, vmax=1)
"""

KINETICS = line("Reaction kinetics", "Catalyst", "Blank")
RELEASE = line("Drug release", "Coated", "Bare")
UPTAKE = line("Cell uptake", "Targeted", "Free")
YIELD = bar("Sample comparison", "Yield (mg per h)")
PURITY = bar("Batch comparison", "Purity (%)")

#: 样例名 → 按添加顺序的 {脚本名: 画图代码}；`photo` 另加一张 PNG。脚本名带中文的两张顺带走中文文件名
SETS: dict[str, dict[str, str]] = {
    "photo": {"kinetics": KINETICS, "yield": YIELD, "correlation": SCATTER},
    "colorbar": {"pair": SHARED_COLORBAR, "kinetics": KINETICS, "yield": YIELD},
    "rotated": {"correlation": SCATTER, "kinetics": KINETICS, "yield": YIELD},
    "similar": {
        "kinetics": KINETICS,
        "yield": YIELD,
        "释放曲线": RELEASE,
        "purity": PURITY,
        "uptake": UPTAKE,
    },
}


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    name, project = argv[0], Path(argv[1])
    project.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "MPLBACKEND": "Agg"}
    registry = {}
    for stem, body in SETS[name].items():
        script = project / f"{stem}.py"
        tail = f'    fig.savefig(Path(__file__).parent / "{stem}.pdf")\n'
        script.write_text(
            HEAD + body + tail + '\n\nif __name__ == "__main__":\n    main()\n', encoding="utf-8"
        )
        subprocess.run([sys.executable, str(script)], check=True, env=env)
        registry[script.name] = {"entry": "main", "cost": "light", "stems": [stem]}
    (project / "tavotto_registry.json").write_text(
        json.dumps({"scripts": registry}, ensure_ascii=False), encoding="utf-8"
    )
    files = [f"{stem}.pdf" for stem in SETS[name]]
    if name == "photo":
        photo = project.parent / "photo.py"
        photo.write_text(
            PHOTO.replace("Path(__file__).parent", f"Path({str(project)!r})"), encoding="utf-8"
        )
        subprocess.run([sys.executable, str(photo)], check=True, env=env)
        files.append("显微照片.png")
    print(json.dumps(files, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
