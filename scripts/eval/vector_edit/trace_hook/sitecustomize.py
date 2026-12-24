"""评测专用的只读旁路：记下 sidecar 里改图助手每次问模型的提示、回包与用量（hillclimb 要逐题读失败原因、算成本）。

只在 `harness.py run A` 起的 sidecar 里生效：harness 把本目录放进 sidecar 的 `PYTHONPATH`、并设 `EVAL_TRACE_FILE`；
没设 `EVAL_TRACE_FILE` 时什么都不做。不改产品代码、不改调用的参数与结果：只是在 `tavotto.engine.changeplan` 载入后
把它的 `_CALL` 包一层，调用照常走原函数，原样返回，记录失败也不影响调用。

不记连接（`conn` 里有密钥）、不记图片字节（只记张数）。一次调用一行 JSONL，harness 按题前后的行号切分归到 (题, rep)。
"""

from __future__ import annotations

import importlib.abc
import json
import os
import sys
import threading
import time

_TARGET = "tavotto.engine.changeplan"
_PATH = os.environ.get("EVAL_TRACE_FILE", "").strip()
_LOCK = threading.Lock()
_RESULT_FIELDS = (
    "ok",
    "value",
    "reason",
    "detail",
    "attempts",
    "requests",
    "input_tokens",
    "output_tokens",
    "cached_input_tokens",
    "usage_reported",
    "elapsed_ms",
    "cost_usd",
    "wire",
    "model",
    "fell_back",
)


def _write(row: dict) -> None:
    try:
        line = json.dumps(row, ensure_ascii=False, default=str)
        with _LOCK, open(_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:  # noqa: BLE001 - 记录失败不影响被测调用
        pass


def _wrap(orig):
    def traced(*args, **kwargs):
        t0 = time.time()
        said = []  # 模型原样写的（校验、改写之前）：查「没有画」「写法不对」时要看它
        check = kwargs.get("validate")
        if callable(check):

            def keep(obj):
                said.append(json.loads(json.dumps(obj, ensure_ascii=False, default=str)))
                return check(obj)

            kwargs["validate"] = keep
        res = orig(*args, **kwargs)
        try:
            limits = kwargs.get("limits")
            row = {
                "ts": round(t0, 3),
                "wall_s": round(time.time() - t0, 2),
                "kind": kwargs.get("kind"),
                "effort": kwargs.get("effort"),
                "max_output_tokens": getattr(limits, "max_output_tokens", None),
                "images": len(kwargs.get("images") or []),
                "system": kwargs.get("system"),
                "user": kwargs.get("user"),
            }
            row["said"] = said
            row["result"] = {k: getattr(res, k, None) for k in _RESULT_FIELDS}
            _write(row)
        except Exception:  # noqa: BLE001
            pass
        return res

    traced.__wrapped__ = orig
    return traced


def _patch(mod) -> None:
    orig = getattr(mod, "_CALL", None)
    if callable(orig) and not hasattr(orig, "__wrapped__"):
        mod._CALL = _wrap(orig)


class _Finder(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if name != _TARGET:
            return None
        sys.meta_path.remove(self)
        try:
            import importlib.util

            spec = importlib.util.find_spec(name)
        finally:
            sys.meta_path.insert(0, self)
        if spec is None or spec.loader is None:
            return spec
        loader = spec.loader
        exec_module = loader.exec_module

        def exec_and_patch(module):
            exec_module(module)
            _patch(module)

        loader.exec_module = exec_and_patch
        return spec


if _PATH:
    sys.meta_path.insert(0, _Finder())
