"""PyInstaller 运行时钩子：Windows 冻结产物里未处理的异常不弹英文报错框，写日志后直接退出（TVD-MHQJ）。

`packaging/tavotto.spec` 把它放在 `runtime_hooks` 第一个——自定义钩子先于 PyInstaller 自带的那些执行
（`pyi_rth_multiprocessing` 等）。Windows Lab 实测（0.21.2）：杀软隔离或锁住 `_internal` 里一个 `.pyd` 时，
导入就失败在自带钩子里（早于 `packaging/entry.py`），窗口化 bootloader 随后弹「Unhandled exception in script」：
用户不关它，引擎就挂着直到壳 60 秒握手超时；关掉才以退出码 1 退出。救援页能给的出路（重新安装）被一个英文对话框
挡在后面。

bootloader 在弹框之前先调 `PyErr_Print()`，后者对非 `SystemExit` 的异常调 `sys.excepthook`：这里把堆栈写进
stderr（壳把它重定向到 `sidecar.log`；流已是 None 时写 fd 2），跑完已登记的退出清理，然后 `os._exit(1)`——
与 bootloader 原本的退出码一致，只是没有那个框、不再白等。`SystemExit` 不经过这里（照常退出）。

桌面 sidecar（`--desktop-sidecar`）在写堆栈之前先往 fd 2 写一行出错类别（`startupphase.mark_error`，TVD-3HE6）：
堆栈进 app.log、不进最小诊断包，壳只认这行闭集标记。连 `tavotto.engine.startupphase` 都 import 不进来时写 `other`
（与 `tests/golden/desktop_startup_error.json` 的闭集对得上，`tests/test_no_crash_dialog_rthook.py` 看护）——
「一行都没有」留给壳解释成「没有未处理异常、多半被外部结束」，不能被钩子自己的失败冒充。

只在 Windows 冻结产物里生效：macOS 的窗口化 bootloader 不弹框（只写 syslog），源码树上不动 `sys.excepthook`。
"""

#: 分类模块装载不了时写的那一行（前缀 + `other`）
FALLBACK_MARKER = b"TAVOTTO_STARTUP_ERROR=other"


def _tavotto_install_no_crash_dialog() -> None:
    import sys

    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return
    import os

    def hook(exc_type, exc, tb):
        try:
            try:
                from tavotto.engine import startupphase

                startupphase.mark_error(exc)
            except Exception:  # noqa: BLE001 —— 连分类模块都装载不了：只写一个闭集里的「其他」
                if "--desktop-sidecar" in sys.argv[1:]:
                    os.write(2, b"\n" + FALLBACK_MARKER + b"\n")
        except Exception:  # noqa: BLE001
            pass
        try:
            import traceback

            text = "".join(traceback.format_exception(exc_type, exc, tb))
            stream = sys.stderr
            if stream is not None:
                stream.write(text)
                stream.flush()
            else:
                os.write(2, text.encode("utf-8", "replace"))
        except Exception:  # noqa: BLE001 —— 写不出日志也要退出，不能退回弹框
            pass
        try:
            import atexit

            atexit._run_exitfuncs()
        except Exception:  # noqa: BLE001
            pass
        os._exit(1)

    sys.excepthook = hook


_tavotto_install_no_crash_dialog()
del _tavotto_install_no_crash_dialog
