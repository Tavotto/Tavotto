"""Test child only. Terminate this fixed chart worker after entering the first draw."""

from __future__ import annotations

import os
import runpy
import signal
import sys
import time
from pathlib import Path


def main() -> None:
    if "--task" not in sys.argv or sys.argv[sys.argv.index("--task") + 1 :][:1] != ["chart"]:
        raise SystemExit("only for an isolated chart test process")
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib.figure import Figure

    original = Figure.draw

    def draw(fig, *args, **kwargs):
        original(fig, *args, **kwargs)
        os.write(2, f"test interrupted chart draw {os.getpid()} {time.monotonic_ns()}\n".encode())
        if os.name == "posix":
            os.kill(os.getpid(), signal.SIGKILL)
        os._exit(87)

    Figure.draw = draw
    worker = Path(__file__).resolve().parents[2] / "src/tavotto/engine/worker.py"
    runpy.run_path(str(worker), run_name="__main__")


if __name__ == "__main__":
    main()
