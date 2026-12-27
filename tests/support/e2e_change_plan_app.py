"""真浏览器 e2e 的被测进程入口（修改方案卡）：`python tests/support/e2e_change_plan_app.py --port … --figures …`。

与 `python -m tavotto` 唯一的区别：进程内把修改方案的**模型缝**换成假件（`engine/changeplan` 里本来就留给测试替换的
`_PRECHECK` / `_RESOLVE` / `_CALL`，pytest 里也是这么换的）——e2e 绝不真调模型。其余（真后端、真 worker 渲染 B0 / 候选、
真落盘、真前端）一个字不动。只在测试环境生效：生产入口 `tavotto` 不认这个文件，也不读下面的环境变量。

`TAVOTTO_E2E_PLAN_MODE`：
  * `ok`（默认）：模型回一份固定方案——把元素表里第一个带 `linewidth` 的元素的线宽改成 4（整条能改，没有「要改脚本」的部分：同一条指令不再既出卡又交脚本，ADR 0206 修订 2026-11-26）；
  * `log`：模型只把第一个带 `yscale` 的坐标轴的纵轴改成对数（不带下限）——方案卡要先问「下限一起改吗」；
  * `unsupported_sync`：同步预检就判「当前连接不支持结构化调用」（409，前端落回改脚本路径）；
  * `unsupported_thread`：预检放行，后台线程里解析连接才判出不支持（轮询得到 failed，前端同样落回改脚本路径）；
  * `arrange`（多图排版助手，ADR 0235）：整张画布的调用（提示里有 `<digest>`）回一份固定方案——对前两张图各出一条逐图修改（线宽）、一条版面建议；
    逐图的单图调用走 `ok` 的假件；
  * `answer`（提问回答的结构块，ADR 0245）：问句（带「？」）回一份提问回答——系统提示里有结构块那一节（设置里开着）时写 `answer`
    （两行可点的方案，第一行替用户说「把线条加粗一点」），没有时只写 `reply`；不是问句的指令照 `ok` 出线宽方案；
  * `draw`（绘制机理图，ADR 0223 修订 2026-12-24）：放行授权，整张图请求（提示里有「用户点的是「绘制机理图」」那句）回一段固定的 SVG，看图修正那轮回「不用改」；
  * `review`：审阅意见交给 Agent（ADR 0206 修订 2026-12-04）。进程内另起一个**回环假审阅服务**（`review_fakes.FakeReviewServer`，
    走 http + `TAVOTTO_DIAG_DEV_LOOPBACK`，绝不连线上），分享一建好就按上传的元素表放两条意见：一条整体意见，一条落在
    第一张图的图例上（单图分享落在图例上）。模型对每条意见各回一处改动：第 k 条意见把元素表里第 k 个带 `linewidth` 的元素线宽改成 4。

纯标准库 + tavotto；**不 import pytest**（CI 的 posix-e2e 没装）。
"""

import json
import os
import re
import sys
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tavotto.cli_entry import main  # noqa: E402
from tavotto.engine import ai_structured, changeplan, drawhost, svgdraw  # noqa: E402

MODE = os.environ.get("TAVOTTO_E2E_PLAN_MODE", "ok")
NEW_WIDTH = 4


def _fake_call(**kw):
    user = kw["user"]
    m = re.search(r"<elements>\n(.*)\n</elements>", user, re.S)
    elements = json.loads(m.group(1)) if m else []
    for el in elements:
        if MODE == "log":
            if any(p.get("prop") == "yscale" for p in el.get("props", [])):
                proposal = {
                    "groups": [
                        {
                            "comment_id": changeplan.ASSISTANT_COMMENT_ID,
                            "changes": [{"gid": el["gid"], "prop": "yscale", "value": "log"}],
                        }
                    ],
                    "unhandled": [],
                }
                return ai_structured.StructuredResult(True, value=kw["validate"](proposal))
            continue
        if any(p.get("prop") == "linewidth" for p in el.get("props", [])):
            proposal = {
                "groups": [
                    {
                        "comment_id": changeplan.ASSISTANT_COMMENT_ID,
                        "changes": [{"gid": el["gid"], "prop": "linewidth", "value": NEW_WIDTH}],
                    }
                ],
                "unhandled": [],
            }
            return ai_structured.StructuredResult(True, value=kw["validate"](proposal))
    return ai_structured.StructuredResult(False, reason="refused")


ANSWER_LEAD = "线条偏细，加粗最直接。"


def _fake_answer_call(**kw):
    """`answer` 模式：问句回提问回答（开着结构块就写 `answer`，否则只写 `reply`）；其余照 `ok`。"""
    m = re.search(r"<comments>\n(.*?)\n</comments>", kw["user"], re.S)
    said = m.group(1) if m else ""  # 只看这一轮的原话：`<previous_turn>` 里还带着上一轮的问句
    if "？" not in said and "?" not in said:
        return _fake_call(**kw)
    if "`answer`" in kw["system"]:
        out = {
            "intent": "question",
            "answer": {
                "lead": ANSWER_LEAD,
                "main": {
                    "kind": "options",
                    "items": [
                        {
                            "title": "加粗线条",
                            "detail": "远看也清楚",
                            "say": "把线条加粗一点",
                            "recommended": True,
                        },
                        {"title": "加深颜色", "detail": "线宽不变", "say": "把线条颜色加深一点"},
                    ],
                },
            },
        }
    else:
        out = {"intent": "question", "reply": ANSWER_LEAD + "可以把线条加粗一点。"}
    return ai_structured.StructuredResult(True, value=kw["validate"](out))


def _fake_arrange_call(**kw):
    """`arrange` 模式：画布级调用（有 `<digest>`）回固定方案；逐图调用走 `_fake_call`。"""
    user = kw["user"]
    m = re.search(r"<digest>\n(.*?)\n</digest>", user, re.S)
    if not m:
        return _fake_call(**kw)
    digest = json.loads(m.group(1))
    refs = [f["ref"] for f in digest.get("figures", []) if f.get("in_scope")]
    obj = {
        "intent": "edit",
        "reply": "两张图的线条都偏细，先统一加粗；图例位置建议保持一致。",
        "todos": [{"label": "两张图的图例保持同一位置", "kind": "layout"}],
        "edits": [{"ref": r, "instruction": "把线条加粗"} for r in refs[:2]],
        "unhandled": [],
    }
    return ai_structured.StructuredResult(True, value=kw["validate"](obj))


DRAW_SVG = (
    "<svg viewBox='0 0 180 120' font-family='Arial'><desc>1 | Pump -> Tank | water\n2 | Pump — Tank | correlation only</desc><g id='Pump'><rect x='30' y='40' width='40' height='30' "
    "rx='3' fill='#dbe7f3' stroke='#2b5b8a'/><text x='50' y='57' font-size='5' text-anchor='middle'>Pump</text></g>"
    "<g id='Tank'><rect x='110' y='40' width='40' height='30' rx='3' fill='#f3e6d6' stroke='#a4682a'/>"
    "<text x='130' y='57' font-size='5' text-anchor='middle'>Tank</text></g>"
    "<g id='Flow' data-link='1'><path d='M72 55H102' fill='none' stroke='#2b5b8a'/>"
    "<path d='M102 52.5L108 55L102 57.5Z' fill='#2b5b8a'/></g>"
    "<g id='Pair' data-link='2'><path d='M72 65H108' fill='none' stroke='#525252' stroke-dasharray='1 1' stroke-width='.35'/></g></svg>"
)


def _fake_draw_call(**kw):
    """`draw` 模式：点了「绘制机理图」才回整段 SVG；没带那个标记 = 不画（用例据此核标记真的到了提示词里）。"""
    if "data-o='" in kw["user"] and ">Tank<" in kw["user"]:  # 画好以后又说了一句：只改储罐的名字
        obj = {"edits": [{"old": ">Tank<", "new": ">Reservoir<"}], "unhandled": [], "links": []}
    elif svgdraw.SURE in kw["user"]:
        obj = {"ops": [{"op": "draw_svg", "svg": DRAW_SVG}], "unhandled": []}
    else:
        obj = {"edits": [], "ops": [], "unhandled": []}
    return ai_structured.StructuredResult(True, value=kw["validate"](obj))


def _fake_review_call(**kw):
    user = kw["user"]
    m = re.search(r"<elements>\n(.*)\n</elements>", user, re.S)
    elements = json.loads(m.group(1)) if m else []
    c = re.search(r"<comments>\n(.*)\n</comments>", user, re.S)
    comments = json.loads(c.group(1)) if c else []
    lines = [
        el for el in elements if any(p.get("prop") == "linewidth" for p in el.get("props", []))
    ]
    if not lines or not comments:
        return ai_structured.StructuredResult(False, reason="refused")
    groups = [
        {
            "comment_id": cm["id"],
            "changes": [
                {"gid": lines[k % len(lines)]["gid"], "prop": "linewidth", "value": NEW_WIDTH}
            ],
        }
        for k, cm in enumerate(comments)
    ]
    return ai_structured.StructuredResult(
        True, value=kw["validate"]({"groups": groups, "unhandled": []})
    )


def _start_fake_review() -> None:
    """回环假审阅服务（http）：分享一建好就放两条意见；之后一直在这个进程里跑。"""
    import threading
    import time

    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from review_fakes import FakeReviewServer  # noqa: PLC0415

    from tavotto.engine import diagsend, reviewshare  # noqa: PLC0415

    class _Plain:
        def wrap_socket(self, sock, server_side=True):
            return sock

    class _PlainFake(FakeReviewServer):
        @property
        def base(self) -> str:
            return f"http://127.0.0.1:{self.port}"

        def _upload_spec(self, sh, v):
            spec = super()._upload_spec(sh, v)
            spec["expires_at"] = "2099-01-01T00:00:00Z"
            return spec

    srv = _PlainFake(_Plain(), new_limit=50)
    srv.__enter__()
    os.environ[reviewshare.ENV_ENDPOINT] = srv.base
    # 两条线路都指向这个回环假服务：英文界面走 global（ADR 0233，GLOBAL_LIVE=True），不设就会去连生产 review.tavotto.com
    os.environ[reviewshare.ENV_ENDPOINT_GLOBAL] = srv.base
    os.environ[diagsend.ENV_DEV_LOOPBACK] = "1"
    os.environ.pop(reviewshare.ENV_HARD_OFF, None)

    def seed() -> None:
        done: set[str] = set()
        while True:
            time.sleep(0.5)
            with srv.lock:
                shares = [
                    sh for sh in srv.shares.values() if sh.share_id not in done and sh.versions
                ]
            for sh in shares:
                v = max(sh.versions)
                els = sh.versions[v].get("elements") or []
                legend = next((e for e in els if e["gid"].endswith("axes_0.legend")), None)
                srv.reviewer_comment(sh.share_id, "c_all", "线条都太细了，整体加粗一点", v=v)
                if legend:
                    anchor = {"kind": "element", "gid": legend["gid"], "box": legend["bbox"]}
                    srv.reviewer_comment(
                        sh.share_id, "c_leg", "图例这里的线也加粗", v=v, anchor=anchor
                    )
                done.add(sh.share_id)

    threading.Thread(target=seed, daemon=True).start()


def apply() -> None:
    if MODE == "unsupported_sync":
        changeplan._PRECHECK = lambda conn_id=None: (False, "unsupported_connection")
    else:
        changeplan._PRECHECK = lambda conn_id=None: (True, "")
    if MODE == "unsupported_thread":
        changeplan._RESOLVE = lambda budget=None, **kw: (None, "unsupported_connection", "e2e")
    else:
        changeplan._RESOLVE = lambda budget=None, **kw: ({"kind": "e2e"}, "", "")
    changeplan._CALL = (
        _fake_review_call
        if MODE == "review"
        else _fake_arrange_call
        if MODE == "arrange"
        else _fake_answer_call
        if MODE == "answer"
        else _fake_draw_call
        if MODE == "draw"
        else _fake_call
    )
    if MODE == "draw":
        drawhost.licensed = lambda: True
    if MODE == "review":
        _start_fake_review()


if __name__ == "__main__":
    apply()
    main()
