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

    def interrupt(phase):
        os.write(
            2, f"test interrupted chart draw {os.getpid()} {time.monotonic_ns()} {phase}\n".encode()
        )
        if os.name == "posix":
            os.kill(os.getpid(), signal.SIGKILL)
        os._exit(87)

    def draw(fig, *args, **kwargs):
        # The seeded first ordinate picks a repeatable fault position. All
        # instrumentation stays inside this disposable fixed-task interpreter.
        first = fig.axes[0].lines[0]
        phase = round(100 * float(first.get_ydata()[0])) % 3
        if phase == 0:
            interrupt("draw_start")
        if phase == 1:
            render_line = first.draw

            def draw_line(*a, **kw):
                render_line(*a, **kw)
                interrupt("first_series")

            first.draw = draw_line
        original(fig, *args, **kwargs)
        interrupt("draw_end")

    Figure.draw = draw
    worker = Path(__file__).resolve().parents[2] / "src/tavotto/engine/worker.py"
    runpy.run_path(str(worker), run_name="__main__")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
