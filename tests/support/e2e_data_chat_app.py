"""真浏览器 e2e 的被测进程入口（助手「从数据出图」，ADR 0236 第 3b 期）：`python tests/support/e2e_data_chat_app.py --port … --figures …`。

与 `python -m tavotto` 唯一的区别：进程内给「从数据出图」的会话注入**按规则回话的假模型**（`ai_data_chat.SESSIONS.start / reply` 本来就留着
`model=` 给测试注入；`availability()` 报「有连接」）——e2e 绝不真调模型。其余（真后端、真引擎出画法、真交接、真数据页、真 worker 渲染与新建、
真前端）一个字不动。数据页自己的 AI（读懂数据 / 整理）不受影响。只在测试环境生效：生产入口 `tavotto` 不认这个文件。

假模型的规则（只读父进程拼的第一条消息：用户的话 + 数据清单）：
  * 话里有「随便」：`ask_user`「用哪张表？」，选项是清单里的表；
  * 否则：`propose_figures`，表 = 话里点名的那张（路径或文件名），没点名就取清单第一张；`hint` = 用户的话。

输入框「这句话去哪」的模型判断（`ai_data_route.judge`）也换成假件：话里有「改成读」= 改当前的（`edit`），否则 = 从数据出图（`data`），
`via="model"`——同样绝不真调模型（e2e 机器上的假 CLI 不是一个能回结构化结果的模型）。

纯标准库 + tavotto；**不 import pytest**（CI 的 posix-e2e 没装）。
"""

import json
import sys
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tavotto.cli_entry import main  # noqa: E402
from tavotto.engine import ai_data_chat, ai_data_route  # noqa: E402
from tavotto.engine.agent_runner.loop import ToolCall, Turn, Usage  # noqa: E402

LISTING_MARK = "(names and column kinds only):\n"


class FakeModel:
    def complete(self, *, history, cancel, **_ignored):
        if any(m.role == "tool" for m in history):
            return Turn(text="", tool_calls=[], usage=Usage(1, 1), stop="end")
        first = history[0].text or ""
        said = first.split("The user says:\n", 1)[1].split("\n", 1)[0]
        tables = [f["path"] for f in json.loads(first.rsplit(LISTING_MARK, 1)[1])["files"]]
        if "随便" in said:
            call = ToolCall("e2e_1", "ask_user", {"question": "用哪张表？", "options": tables[:3]})
        else:
            table = next(
                (t for t in tables if t in said or t.rsplit("/", 1)[-1] in said), tables[0]
            )
            call = ToolCall("e2e_1", "propose_figures", {"table": table, "hint": said})
        return Turn(text="", tool_calls=[call], usage=Usage(1, 1), stop="tool_use")


def apply() -> None:
    sessions = ai_data_chat.SESSIONS
    real_start, real_reply = sessions.start, sessions.reply

    def start(**kw):
        kw["model"] = kw.get("model") or FakeModel()
        return real_start(**kw)

    def reply(*a, **kw):
        kw["model"] = kw.get("model") or FakeModel()
        return real_reply(*a, **kw)

    sessions.start = start
    sessions.reply = reply
    ai_data_route.judge = lambda project_root, args, **_kw: ai_data_route.Verdict(
        "edit" if "改成读" in args["text"] else "data", "model"
    )
    ai_data_chat.availability = lambda: (
        {"available": True, "connection": "key", "reason": None}
        if ai_data_chat.enabled()
        else {"available": False, "connection": None, "reason": "disabled"}
    )


if __name__ == "__main__":
    apply()
    main()
