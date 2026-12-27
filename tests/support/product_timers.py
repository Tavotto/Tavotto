"""产品代码起的延时回调（`threading.Timer`）：用例结束时取消，不让它到点落进后面的用例。

受管安装提交后 `deprepair._schedule_undo_expiry` 挂一个 30 分钟的回收定时器。产品里数据目录不会换；
测试进程里它到点时跑的是**那一刻那条用例**的数据目录与打过桩的全局函数：取环境锁会建
`env-locks/*.lock`，撤销登记过期会改写 manifest（走 `os.replace`）。全量一片跑得超过半小时，
两种都在合并组里红过（`test_private_python` 的目录比对、`test_rendercore_preview` 的 replace 计数）。
"""

from __future__ import annotations

import os
import sys
import threading


def live() -> set[threading.Timer]:
    """还没跑、回调定义在 `tavotto` 包里的 Timer（测试自己起的不算）。"""
    package = sys.modules.get("tavotto")
    if package is None:
        return set()
    root = os.path.dirname(os.path.abspath(package.__file__)) + os.sep
    found = set()
    for t in threading.enumerate():
        if not isinstance(t, threading.Timer):
            continue
        code = getattr(t.function, "__code__", None)
        if code is not None and os.path.abspath(code.co_filename).startswith(root):
            found.add(t)
    return found


def cancel(timers: set[threading.Timer]) -> list[str]:
    """取消并等线程退出（正在跑回调的会跑完）；回停不下来的线程名。"""
    for t in timers:
        t.cancel()
    for t in timers:
        # `enumerate()` 也列出正在 `start()` 途中的线程；还没起来就 join 会抛 RuntimeError
        t._started.wait(10)
        t.join(10)
    return [t.name for t in timers if t.is_alive()]
