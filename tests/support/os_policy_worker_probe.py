"""在 **worker 解释器**里跑的探针：敏感运行（`sensitive_argv`）里 worker 带出 / 不带出被拦模块名，以及诊断白名单。

`worker.py` 在模块层 import matplotlib，pytest 进程里没有，所以这两组断言的现场放在带科学栈的子进程里；
判定归调用方 `tests/test_os_policy_block.py`（输出一行 JSON，最后一行为准）。
"""

from __future__ import annotations

import ctypes
import json
import os
import sys
import tempfile
from types import SimpleNamespace

# 与 `engine/worker.py` 同一条 sys.path 纪律：engine 目录进 path，模块平铺 import。
_REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(_REPO, "src", "tavotto", "engine"))

import worker  # noqa: E402  先 import（模块层读 sysconfig），再把平台名换成 win32

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

_BLOCKED = "An Application Control policy has blocked this file.\r\n"


def _attribution() -> dict:
    sys.platform = "win32"
    ctypes.FormatError = lambda code=None: _BLOCKED if code == 4551 else "<no description>"
    site = os.path.join(tempfile.mkdtemp(), "lib")
    sys.path.insert(0, site)
    path = os.path.join(site, "pandas", "_libs", "parsing.pyd")
    exc = ImportError(
        "DLL load failed while importing parsing: " + _BLOCKED.rstrip("\r\n"),
        name="parsing",
        path=path,
    )
    plain = SimpleNamespace(sensitive_argv=False, _module_attributable_to_script=lambda n: False)
    yes = SimpleNamespace(
        sensitive_argv=True, _module_attributable_to_script=lambda n: n == "pandas"
    )
    no = SimpleNamespace(sensitive_argv=True, _module_attributable_to_script=lambda n: False)
    return {
        "plain": worker.Worker._os_policy_fact(plain, exc),
        "attributable": worker.Worker._os_policy_fact(yes, exc),
        "unattributable": worker.Worker._os_policy_fact(no, exc),
    }


def _whitelist() -> dict:
    resp = {
        "ok": False,
        "error": {
            "code": "script_error",
            "message": "脚本执行失败: DLL load failed while importing parsing: secret-text",
            "traceback": "t",
            "os_policy_block": {"winerror": 4551, "policy": "app_control"},
        },
    }
    out = worker.Worker.diagnostic_response(
        SimpleNamespace(sensitive_argv=True, _sensitive_tex_fact=lambda err: None), resp
    )
    return {"fact": out["error"].get("os_policy_block"), "dump": json.dumps(out)}


def main() -> int:
    print(json.dumps({"attribution": _attribution(), "whitelist": _whitelist()}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
