"""从源文件另起一份模块副本，供测试看「刚 import 时」的样子。

不用 `importlib.reload`：它在原模块里换掉类对象，别处 `from … import 异常类` 拿到的还是旧类，
同一进程里后跑的测试就接不住新抛的异常（`test_online_content` 与 `test_journal_remote` 分到同一片时 12 条红）。
"""

from __future__ import annotations

import importlib.util
import sys


def fresh_copy(module, monkeypatch):
    """执行一遍 `module` 的源文件，返回新副本；原模块和 `sys.modules` 里的那一份都不动。"""
    name = f"{module.__name__}__fresh_copy"  # 同一个包里的名字，相对 import 照常
    spec = importlib.util.spec_from_file_location(name, module.__file__)
    copy = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, name, copy)
    spec.loader.exec_module(copy)
    return copy
