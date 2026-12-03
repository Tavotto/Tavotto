"""新手引导舞台（ADR 0229）的静态夹具：把真工作台各个时刻的 store 快照脱敏、压紧后写进前端。

输入是 `web/scripts/onboarding-stage-capture.cjs` 与 `onboarding-stage-capture-story.cjs` 在隔离后端上抓的（数据目录与配置目录
由 `STAGE_DATA_ROOT` 指定，抓取脚本与本脚本用同一个）：
  snap0-<theme>.json  打开只有一份 kinetics.csv 的项目之后
  snapA-<theme>.json  点了左轨「数据」之后（抽屉里列出数据文件）
  snapB-<theme>.json  点了 kinetics.csv、四张备选都出来之后
  thumbs-<theme>.json 那四张备选的缩略图（后端真画的 PNG）
  responses-<theme>.json 真组件挂载时会取的几样 GET 的真响应（舞台的隔离层按路径回放）
  snap-<路>-<写法>-<时刻>-<theme>.json  按（画法 | script）× 精修写法抓的出图之后各站

输出 `web/src/onboardingStage/fixtures/`：
  stage.json      {base: 时刻 0 的全部 store, moments: {A: 与 base 不同的键, B: 同}}（舞台的应用部分随包加载）
  responses.json  {路径: 响应}（舞台入口在隔离层里用，体积小，单独一份）
  thumb-<candidate-id>.png
  candidates.json 左边选项读的那一份（四张备选的 id / 画法 / 为什么；主应用只引它，不引大的快照）
  story-<路>.json 这条路两种精修写法之后各站的快照，**压紧**：`{v: 2, variants: {写法: {时刻: 树}}, pool: [...]}`——
                  序列化后不小于 `INTERN_MIN` 字节的子树（对象 / 数组 / 长字符串）按内容只存一份进 `pool`，原处写
                  `{"$stage-ref": 下标}`（池里的条目也可以引用更早的条目）。前端 `seed.ts` 的 `decodeStory` 是唯一的解码。
  plan-<方案 id>-{before,after}.png  助手卡上那份示例方案的前后对比图
  examples.json   示例方案标题 / 理由的中英两套（取自 engine/onboardingstage.EXAMPLES；舞台英文下放回快照时换文字用）

脱敏：本机路径换成通用的 `/Users/you/...`，最近项目清单清空，AI 能力里的本机探测细节（搜索路径、可执行文件、登录账号）去掉、
都当作没装；写完再扫一遍，残留任何本机路径 / 用户名 / 邮箱就失败退出。

用法：
  STAGE_DATA_ROOT=<抓取用的隔离目录> python scripts/gen_onboarding_stage_fixture.py <capture-dir> [theme]
  python scripts/gen_onboarding_stage_fixture.py --recompact   # 只把已有的 story 夹具重新压紧（不需要抓取产物）
  python scripts/gen_onboarding_stage_fixture.py --examples    # 只重写 examples.json（改了 EXAMPLES 的文字之后）
"""

from __future__ import annotations

import base64
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "web" / "src" / "onboardingStage" / "fixtures"
#: 抓取用的隔离目录（数据目录 `<它>/data`、配置目录 `<它>/config`、项目 `<它>/stage-src/...`）；脱敏时整段换成通用路径
STAGE_DATA_ROOT = os.environ.get("STAGE_DATA_ROOT") or str(ROOT / ".stage-capture")
HOME = str(Path.home())

# 抓取用的项目目录（`stage-src/kinetics`、精修那几轮的 `stage-src/<轮>/<画法>/kinetics`）一律写成同一个通用位置
STAGE_SRC = re.compile(re.escape(STAGE_DATA_ROOT) + r"/stage-src/(?:[^/\"]+/)*?kinetics")
REPLACE = [
    (STAGE_DATA_ROOT + "/data", "/Users/you/Library/Application Support/Tavotto"),
    (STAGE_DATA_ROOT, "/Users/you/Documents"),
    (HOME, "/Users/you"),
]
#: 抓取后端用的解释器：Homebrew 的，或仓库自己的虚拟环境（后端直接从工作树跑时）——一律写成通用的系统 Python
PY = re.compile(r"(?:/opt/homebrew/[^\"]*|" + re.escape(str(ROOT)) + r"/[^\"]*?/bin/)python[0-9.]*")
DROP_KEYS = {
    "searched",
    "executable_path",
    "login_account",
    "diagnostics",
    "detection_source",
    "broken_path",
}


def scrub(v, key=None):
    if isinstance(v, dict):
        out = {}
        for k, x in v.items():
            if k in DROP_KEYS:
                out[k] = None
                continue
            out[k] = scrub(x, k)
        if "installed" in out and "display_name" in out:
            out["installed"] = False
        return out
    if isinstance(v, list):
        return [scrub(x) for x in v]
    if isinstance(v, str):
        v = STAGE_SRC.sub("/Users/you/Documents/kinetics", v)
        for a, b in REPLACE:
            v = v.replace(a, b)
        return PY.sub("/usr/bin/python3", v)
    return v


def diff_against(base: dict, snap: dict) -> dict:
    out = {}
    for store, state in snap.items():
        b = base.get(store, {})
        changed = {k: v for k, v in state.items() if b.get(k) != v}
        if changed:
            out[store] = changed
    return out


def check_leaks(text: str, what: str) -> None:
    leaks = [p for p in (HOME, "/Volumes/", "/opt/homebrew", Path.home().name) if p in text]
    if re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", text):
        leaks.append("email-like")
    if leaks:
        raise SystemExit(f"{what} still contains local details: {leaks}")


def load_snap(path: Path) -> dict:
    snap = scrub(json.loads(path.read_text())["res"])
    ps = snap.get("store/projectStore.ts#useProjectStore")
    if ps is not None:
        ps["recent"] = []
    # 画过的每一版 SVG 都还在 renderStore 里（撤销时直接用）：舞台只放回「此刻」，只留每张图当前那一版
    rs = snap.get("store/renderStore.ts#useRenderStore")
    if rs and isinstance(rs.get("byKey"), dict) and isinstance(rs.get("latest"), dict):
        keep = set(rs["latest"].values())
        rs["byKey"] = {k: v for k, v in rs["byKey"].items() if k in keep}
        # 每份渲染记着它属于哪个项目（`projectId`，画布只显示正文所属项目的那份）：那是抓取窗口里的项目 id，
        # 舞台离线时没有项目（当前项目 = null），带着它画布只出占位框。去掉 = 「当前项目自己的种子」，与舞台对得上
        for entry in rs["byKey"].values():
            if isinstance(entry, dict):
                entry.pop("projectId", None)
    return snap


#: 压紧的门槛：序列化后不小于这么多字节的子树才进池（再小的引用本身就不划算）
INTERN_MIN = 512
REF = "$stage-ref"


WEB_SRC = ROOT / "web" / "src"
_pruned: set[str] = set()


def prune_unknown(snap: dict) -> dict:
    """去掉当前源码里已经没有的 store / 状态键（抓取时的产品比现在多出来的）：放回去也没人读，留着只会让看护测试误报。
    判据与 `web/src/onboardingStage/fixtures.test.ts` 同一条：store 文件还在、状态键名还出现在它的源码里。"""
    out = {}
    for store, state in snap.items():
        file, _, _name = store.partition("#")
        try:
            text = (WEB_SRC / file).read_text(encoding="utf-8")
        except OSError:
            _pruned.add(store)
            continue
        if not isinstance(state, dict):
            out[store] = state
            continue
        kept = {}
        for k, v in state.items():
            if re.search(rf"\b{re.escape(k)}\b", text):
                kept[k] = v
            else:
                _pruned.add(f"{store}.{k}")
        out[store] = kept
    return out


def compact(variants: dict) -> dict:
    """`{写法: {时刻: 快照}}` → `{v: 2, variants, pool}`：大子树按内容只存一份（自底向上，池里的条目也可以引用更早的条目）。"""
    pool: dict[str, int] = {}
    items: list = []

    def walk(v):
        if isinstance(v, dict):
            r = {k: walk(x) for k, x in v.items()}
        elif isinstance(v, list):
            r = [walk(x) for x in v]
        else:
            r = v
        c = json.dumps(r, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        if len(c) < INTERN_MIN:
            return r
        if c not in pool:
            pool[c] = len(items)
            items.append(r)
        return {REF: pool[c]}

    return {
        "v": 2,
        "variants": {
            lab: {m: walk(snap) for m, snap in story.items()} for lab, story in variants.items()
        },
        "pool": items,
    }


def expand(doc: dict) -> dict:
    """`compact` 的逆（只给 `--recompact` 校验往返用；前端的解码在 `seed.ts`）。"""
    pool = doc["pool"]
    memo: dict[int, object] = {}

    def res(v):
        if isinstance(v, dict):
            if set(v) == {REF}:
                i = v[REF]
                if i not in memo:
                    memo[i] = res(pool[i])
                return memo[i]
            return {k: res(x) for k, x in v.items()}
        if isinstance(v, list):
            return [res(x) for x in v]
        return v

    return {lab: {m: res(t) for m, t in story.items()} for lab, story in doc["variants"].items()}


def write_story(path_code: str, variants: dict) -> str:
    doc = compact(variants)
    if expand(doc) != variants:
        raise SystemExit(f"story-{path_code}: 压紧后往返不一致")
    text = json.dumps(doc, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    check_leaks(text, f"story-{path_code}.json")
    (OUT / f"story-{path_code}.json").write_text(text + "\n", encoding="utf-8")
    return f"{path_code}({len(text) // 1024} KB)"


def recompact() -> int:
    """把旧格式的 `story-<路>-<写法>.json`（每个写法一份、未压紧）合并压紧成 `story-<路>.json`，删掉旧文件。"""
    groups: dict[str, dict] = {}
    for f in sorted(OUT.glob("story-*-[0-9].json")):
        path_code, lab = f.stem[len("story-") :].rsplit("-", 1)
        groups.setdefault(path_code, {})[lab] = json.loads(f.read_text(encoding="utf-8"))
    # 已经压紧过的：解开、清掉过时的键、再压一遍（看护测试报「store 改了形状」时先试这一步，不行再重抓）
    for f in sorted(OUT.glob("story-*.json")):
        if f.stem[len("story-") :] not in groups and not re.search(r"-[0-9]$", f.stem):
            groups[f.stem[len("story-") :]] = expand(json.loads(f.read_text(encoding="utf-8")))
    groups = {
        p: {lab: {m: prune_unknown(snap) for m, snap in story.items()} for lab, story in v.items()}
        for p, v in groups.items()
    }
    out = [write_story(p, v) for p, v in groups.items()]
    for f in OUT.glob("story-*-[0-9].json"):
        f.unlink()
    st = OUT / "stage.json"
    data = json.loads(st.read_text(encoding="utf-8"))
    if "responses" in data:
        (OUT / "responses.json").write_text(
            json.dumps(
                data.pop("responses"), ensure_ascii=False, sort_keys=True, separators=(",", ":")
            )
            + "\n",
            encoding="utf-8",
        )
    data["base"] = prune_unknown(data["base"])
    data["moments"] = {m: prune_unknown(snap) for m, snap in data["moments"].items()}
    text = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    check_leaks(text, "stage.json")
    st.write_text(text + "\n", encoding="utf-8")
    print(f"stories: {out}")
    if _pruned:
        print(f"pruned (no longer in source): {sorted(_pruned)}")
    return 0


def _force_utf8() -> None:
    """Windows 上流不是真控制台时会退回系统区域编码：把 stdout / stderr 都钉成 UTF-8。"""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass


def write_examples() -> None:
    """`examples.json`：示例方案写进方案里的标题与理由（内容数据）的中英两套，取自 `engine/onboardingstage.EXAMPLES`（唯一出处）。
    快照是按中文抓的：舞台在英文下放回快照时，按它把方案里那几处原文换成英文那一套（`onboardingStage/exampleText.ts`）。"""
    sys.path.insert(0, str(ROOT / "src"))
    from tavotto.engine import onboardingstage

    table = [
        {
            "id": ex["id"],
            "text": {
                lang: {k: ex["text"][lang][k] for k in ("label", "why")}
                for lang in onboardingstage.LOCALES
            },
        }
        for ex in onboardingstage.EXAMPLES
    ]
    (OUT / "examples.json").write_text(
        json.dumps(table, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )


def main() -> int:
    _force_utf8()
    if sys.argv[1:2] == ["--recompact"]:
        return recompact()
    if sys.argv[1:2] == ["--examples"]:
        write_examples()
        return 0
    cap = Path(sys.argv[1])
    theme = sys.argv[2] if len(sys.argv) > 2 else "light"
    snaps = {m: prune_unknown(load_snap(cap / f"snap{m}-{theme}.json")) for m in ("0", "A", "B")}
    base = snaps["0"]
    moments = {m: diff_against(base, snaps[m]) for m in ("A", "B")}

    OUT.mkdir(parents=True, exist_ok=True)
    for old in [*OUT.glob("thumb-*.png"), *OUT.glob("refine-*.json")]:
        old.unlink()
    responses = scrub(json.loads((cap / f"responses-{theme}.json").read_text()))
    thumbs = json.loads((cap / f"thumbs-{theme}.json").read_text())
    written = []
    for path, item in thumbs.items():
        cid = path.rstrip("/").rsplit("/", 1)[-1]
        if item["type"] != "image/png":
            raise SystemExit(f"unexpected thumbnail type {item['type']}")
        (OUT / f"thumb-{cid}.png").write_bytes(base64.b64decode(item["body"]))
        written.append(cid)
    text = json.dumps(
        {"base": base, "moments": moments},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    check_leaks(text, "stage.json")
    (OUT / "stage.json").write_text(text + "\n", encoding="utf-8")
    rtext = json.dumps(responses, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    check_leaks(rtext, "responses.json")
    (OUT / "responses.json").write_text(rtext + "\n", encoding="utf-8")

    b_df = moments["B"].get("store/dataFigureStore.ts#useDataFigureStore", {})
    cands = [
        {k: c.get(k) for k in ("id", "title_code", "why_code", "error")}
        for c in b_df.get("candidates", [])
    ]
    table = (b_df.get("selected") or {}).get("path", "kinetics.csv")
    (OUT / "candidates.json").write_text(
        json.dumps({"table": table, "candidates": cands}, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8",
    )

    for old in [*OUT.glob("story-*.json"), *OUT.glob("plan-*.png")]:
        old.unlink()
    plans_root = Path(STAGE_DATA_ROOT) / "data" / "cache" / "change_plans"
    plan_ref = re.compile(r"/api/change-plans/([0-9a-f]{12,})/(before|after)\.png")
    stories = []
    for path_code in ["script", *sorted({c["title_code"] for c in cands})]:
        shared = ("S0", "S1", "S2") if path_code == "script" else ("C", "D")
        own = (
            ("S3", "F", "G", "H", "I", "J")
            if path_code == "script"
            else ("E", "F", "G", "H", "I", "J")
        )
        variants = {}
        for lab in (0, 1):
            files = {m: cap / f"snap-{path_code}-0-{m}-{theme}.json" for m in shared}
            files.update({m: cap / f"snap-{path_code}-{lab}-{m}-{theme}.json" for m in own})
            if not all(f.exists() for f in files.values()):
                continue
            story = {m: prune_unknown(diff_against(base, load_snap(f))) for m, f in files.items()}
            st = json.dumps(story, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            for pid, which in set(plan_ref.findall(st)):
                hits = list(plans_root.glob(f"*/{pid}/{which}.png"))
                if hits:
                    (OUT / f"plan-{pid}-{which}.png").write_bytes(hits[0].read_bytes())
            check_leaks(st, f"story-{path_code}-{lab}")
            variants[str(lab)] = story
        if variants:
            stories.append(write_story(path_code, variants))
    write_examples()
    print(f"stories: {stories}")
    print(f"stage.json {len(text)} bytes; thumbs {sorted(written)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
