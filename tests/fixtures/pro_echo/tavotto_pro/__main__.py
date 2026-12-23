"""pro 协议 v1 的最小实现：`hello`、`echo`、`sleep`（测超时）、`crash`（测崩溃）、
`submission_check.plan`（每条要求都回 confirm、不给操作）。
`PRO_ECHO_FEATURES`（逗号分隔，缺省 quick-layout）控制握手里报的功能键。
`PRO_ECHO_CAPS`（逗号分隔，缺省空）控制握手里报的可选能力 `caps`；`quick_layout.plan` 是一个**假的**网格排法（不含真求解逻辑）：
给了 `span.side` 就按那一边摆主图（主图占满那一边、其余行优先填另一侧），否则全部排成一行，测宿主的方位协商与「实际版面」一句。"""

import json
import os
import sys
import time


def reply(rid, ok, **kw):
    sys.stdout.write(json.dumps({"protocol_version": 1, "request_id": rid, "ok": ok, **kw}) + "\n")
    sys.stdout.flush()


for raw in sys.stdin:
    req = json.loads(raw)
    rid, cmd, payload = req["request_id"], req["cmd"], req.get("payload") or {}
    if cmd == "hello":
        api = int(os.environ.get("PRO_ECHO_API", "1"))
        if os.environ.get("PRO_ECHO_HELLO_FAIL"):  # 握手回失败信封、自己不退（测宿主回收）
            reply(rid, False, code="unsupported", message="hello refused")
            continue
        reply(
            rid,
            True,
            result={
                "pro_version": "echo",
                "pro_api": api,
                "features": [
                    f for f in os.environ.get("PRO_ECHO_FEATURES", "quick-layout").split(",") if f
                ],
                "platform": sys.platform,
                "caps": [c for c in os.environ.get("PRO_ECHO_CAPS", "").split(",") if c],
            },
        )
        if os.environ.get("PRO_ECHO_NO_READ"):
            time.sleep(120)  # 握手后不再读 stdin（测宿主写入也受超时约束）
    elif cmd == "quick_layout.plan":
        # 用到才导入：安装测试只把本文件打进 zip（tests/test_proinstall.py），握手不能依赖兄弟模块
        from .fake_layout import fake_quick_layout

        reply(rid, True, result=fake_quick_layout(payload))
    elif cmd == "echo":
        reply(rid, True, result={"payload": payload})
    elif cmd == "sleep":
        time.sleep(float(payload.get("s", 5)))
        reply(rid, True, result={})
    elif cmd == "submission_check.plan":
        # 最小实现（ADR 0216 §八.4）：契约测试用，每条要求都交给人确认、不给任何操作
        reqs = payload.get("requirements") or []
        out = {"requirements": [{"ref": r["ref"], "state": "confirm"} for r in reqs], "ops": []}
        reply(rid, True, result=out)
    elif cmd == "crash":
        sys.exit(3)
    elif cmd == "wrong_id":
        reply("nope", True, result={})
    else:
        reply(rid, False, code="unsupported", message=cmd)

# stdin 关了（宿主 close()）也不退：测宿主 kill 之后会不会回收
if os.environ.get("PRO_ECHO_IGNORE_EOF"):
    time.sleep(120)
