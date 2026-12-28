"""安全运行途中 Tavotto 被强杀、脚本还在写，再启动：正在用的副本不能被清掉，算出来的结果不能丢（ADR 0255）。"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

import tavotto
from tavotto.engine import figcapture, procalive, projectreplica as pr, workerd_client
from test_worker_overlay import WORKER_PY, needs_worker

HOST = """
import sys
from pathlib import Path
from tavotto.engine import pool
plane, proj, script = sys.argv[1:4]
w = getattr(pool, plane)(script, proj, "__main__", base_dir=Path(proj).parent / Path(script).stem)
w.ensure_built()
w.shutdown()
if len(sys.argv) > 4:  # 开着不关，等上次遗留的脚本结束
    import time
    while Path(sys.argv[4]).exists():
        time.sleep(0.05)
pool.shutdown_all(wait=True)
"""
LONG = """
import time
from pathlib import Path
import matplotlib.pyplot as plt
HERE = Path(__file__).resolve().parent
def write(name, text):
    with open(HERE / name, "w") as f:
        f.write(text)
write("before.csv", "before")
write("old.csv", "script")
write("started.csv", "1")
while not (HERE / "go").exists():
    time.sleep(0.05)
write("after.csv", "after")
plt.plot([1, 2])
"""


def _wait(check, what, seconds=90):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if value := check():
            return value
        time.sleep(0.05)
    pytest.fail(f"等不到：{what}")


@needs_worker
@pytest.mark.parametrize("plane", ["EngineWorker", "WorkerdWorker"])
def test_a_crash_while_the_script_is_still_writing_loses_nothing(tmp_path, plane):
    if plane == "WorkerdWorker" and not workerd_client.find_workerd():
        pytest.skip("没有 workerd 可执行文件")
    proj, data = tmp_path / "proj", tmp_path / "data"
    proj.mkdir()
    (proj / "old.csv").write_text("original", encoding="utf-8")
    (proj / "long.py").write_text(LONG, encoding="utf-8")
    (proj / "other.py").write_text(
        "import matplotlib.pyplot as plt\nplt.plot([1])\n", encoding="utf-8"
    )
    env = {
        **os.environ,
        "TAVOTTO_DATA_DIR": str(data),
        pr.ENV_SWITCH: "1",
        "TAVOTTO_WORKER_PYTHON": str(WORKER_PY),
        "PYTHONPATH": str(Path(tavotto.__file__).parents[1]),
    }
    if plane == "EngineWorker":
        env["TAVOTTO_WORKERD"] = "0"

    def launch(script, *stay):
        with open(tmp_path / f"{Path(script).stem}.log", "ab") as log:
            return subprocess.Popen(
                [sys.executable, "-c", HOST, plane, str(proj), script, *stay],
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
            )

    host = launch("long.py")
    child = None
    try:
        started = _wait(lambda: list((data / pr.DIRNAME).rglob("started.csv")), "脚本开始写")[0]
        copy = started.parent
        holder = Path(figcapture.copy_holder(copy))
        child = int(_wait(lambda: (holder / pr.CHILD_FILE).read_text("ascii"), "进程号"))
        # Windows 虚拟环境的 python.exe 只是启动器，真正的 Tavotto 是它的子进程：按副本上记的号杀
        os.kill(int(holder.name.partition("-")[0]), getattr(signal, "SIGKILL", signal.SIGTERM))
        host.wait(30)
        time.sleep(1)  # 控制面若会跟着收掉脚本，给它时间
        survived = procalive.pid_alive(child) is not False
        if plane == "EngineWorker":
            assert survived, "没有演练到「脚本还在写」"  # workerd 会把脚本一起收掉

        if survived:
            stay = tmp_path / "stay"
            stay.write_text("1", encoding="utf-8")
            again = launch("other.py", str(stay))
            _wait(lambda: len(list(data.glob(f"{pr.DIRNAME}/*"))) > 1, "再启动后备好副本")
            time.sleep(1)
            assert copy.is_dir(), "脚本还在写，副本被清掉了"
            (copy / "go").write_text("1", encoding="utf-8")
            # 不用再启动一次：Tavotto 开着，脚本一结束就找回来
            _wait(lambda: not holder.exists(), "遗留的副本收掉")
            assert (proj / "after.csv").read_text("utf-8") == "after"
            stay.unlink()
            assert again.wait(120) == 0, (tmp_path / "other.log").read_text("utf-8")
        else:
            again = launch("other.py")
            assert again.wait(120) == 0, (tmp_path / "other.log").read_text("utf-8")
        assert (proj / "before.csv").read_text("utf-8") == "before"
        assert (proj / "old.csv").read_text("utf-8") == "original"  # 没跑完的不改写已有文件
        assert not holder.exists()
    finally:
        (tmp_path / "stay").unlink(missing_ok=True)
        if host.poll() is None:
            host.kill()
        for go in (data / pr.DIRNAME).rglob("started.csv"):
            (go.parent / "go").write_text("1", encoding="utf-8")
