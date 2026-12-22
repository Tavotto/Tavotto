#!/usr/bin/env python3
"""更新日志生成器（ADR 0232 §二）：由双语片段生成一版的中英日志、双语摘要与结构化清单。

    python scripts/build_release_notes.py collect --tag v1.0.4   # 发版 PR 第一步：收片段
    python scripts/build_release_notes.py build --tag v1.0.4     # 改完片段 / intro.yml 后生成
    python scripts/build_release_notes.py check                  # CI：生成物与来源一致、待发片段都是 v2

一版的**来源**在 `docs/release-notes/vX.Y.Z/`：

* `items/<id>.md`  ——从 `unreleased/` 收进来的片段（格式 v2，判据是
  `scripts/ci/release_note_gate.py::parse_fragment`，与 PR 闸同一份）。改措辞就改这里。
* `intro.yml`     ——发版人手写的三样：日期、中英各一段总述、亮点（片段 id 列表），
  可选 `area_order`（小节顺序）与 `item_order`（同一小节里先排哪几条）。

**生成物**沿用 1.0 起的平铺文件名，发布链、官网、PR 闸都不用改读法：

| 文件 | 用途 |
| --- | --- |
| `vX.Y.Z.md` | 英文完整日志 |
| `vX.Y.Z.zh-CN.md` | 中文完整日志 |
| `vX.Y.Z.summary.md` | 中英双语摘要：Release 正文开头与 `latest.json` 的 `notes`（旧版应用的弹窗只显示这一段） |
| `vX.Y.Z.notes.json` | 结构化清单（`schema: 1`），应用与官网都读它 |

生成物不手改：`check` 在 CI 里按来源重新生成并逐字比对，手改的内容会让它红。
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import shutil
import sys
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts" / "ci"))


from release_note_gate import AREAS, FRAGMENT_IGNORED, LEVELS, parse_fragment  # noqa: E402
from tavotto.engine import brand  # noqa: E402

NOTES_DIR = ROOT / "docs" / "release-notes"
FRAGMENTS = "unreleased"
SCHEMA = 1
LANG_ORDER = ("en", "zh-CN")
TAG_RE = re.compile(r"^v(\d+\.\d+\.\d+)$")
#: 从这一版起更新日志由本脚本生成；发版时缺 notes.json 即失败（与 docs_scope.GENERATED_SINCE 同源）
GENERATED_SINCE = (1, 0, 4)
#: notes-index.json 最多列几版（应用跨版本合并最多取 5 版，多留几版余量）
INDEX_LIMIT = 20

#: 只在生成的文档里出现、不属于片段闭集的几处字样
TEXT = {
    "title": {"en": "# Tavotto {v}", "zh-CN": "# Tavotto {v} 更新日志"},
    "highlights": {"en": "Highlights", "zh-CN": "亮点"},
    "full": {"en": "Full release notes", "zh-CN": "完整更新日志"},
    "lang_name": {"en": "English", "zh-CN": "中文"},
}
#: 用户看到的四组（security 并进 fix 组、置顶）
GROUPS = ("breaking", "feature", "improvement", "fix")
_LIST_START = re.compile(r"^\s*(?:[-*+]\s|\d+[.)]\s|>|\||```)")


class NotesError(Exception):
    """来源写坏了：报给发版人，退出码 1。"""


# ───────────────────────────────────────────── 读来源


def parse_tag(tag: str) -> str:
    m = TAG_RE.match(tag)
    if not m:
        raise NotesError(f"tag 要写成 vX.Y.Z，读到 {tag!r}")
    return m.group(1)


def load_items(items_dir: Path) -> dict[str, dict]:
    if not items_dir.is_dir():
        raise NotesError(f"找不到 {_rel(items_dir)}——先跑 collect")
    items: dict[str, dict] = {}
    problems: list[str] = []
    for f in sorted(items_dir.glob("*.md")):
        item, errs = parse_fragment(f.read_text(encoding="utf-8"))
        if errs:
            problems.append(f"{_rel(f)}：" + "；".join(errs))
            continue
        items[f.stem] = item
    if problems:
        raise NotesError("\n".join(problems))
    if not items:
        raise NotesError(f"{_rel(items_dir)} 里一个片段都没有")
    return items


def load_intro(path: Path, items: dict[str, dict]) -> dict:
    if not path.is_file():
        raise NotesError(f"找不到 {_rel(path)}——先跑 collect（会写一份模板）")
    import yaml  # 只有 build / check 要读 intro.yml；发布链的 release-assets 不装 PyYAML

    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise NotesError(f"{_rel(path)} 顶层必须是映射")
    known = {"date", "intro", "highlights", "area_order", "item_order"}
    unknown = sorted(set(data) - known)
    problems = (
        [f"未知的键：{', '.join(unknown)}（只认 {', '.join(sorted(known))}）"] if unknown else []
    )

    date = data.get("date")
    if isinstance(date, dt.date):
        date = date.isoformat()
    if not isinstance(date, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        problems.append("`date` 要写成 YYYY-MM-DD")
    intro = data.get("intro") or {}
    if not isinstance(intro, dict):
        problems.append("`intro` 必须是 {en: …, zh-CN: …}")
        intro = {}
    for lang in LANG_ORDER:
        if not isinstance(intro.get(lang), str) or not intro[lang].strip():
            problems.append(f"`intro.{lang}` 必填（一段总述）")
    if set(intro) - set(LANG_ORDER):
        problems.append(f"`intro` 只认 {', '.join(LANG_ORDER)}")

    def id_list(key: str, universe, what: str) -> list[str]:
        v = data.get(key) or []
        if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
            problems.append(f"`{key}` 必须是字符串列表")
            return []
        missing = [x for x in v if x not in universe]
        if missing:
            problems.append(f"`{key}` 里的 {', '.join(missing)} 不是{what}")
        if len(set(v)) != len(v):
            problems.append(f"`{key}` 有重复")
        return [x for x in v if x in universe]

    highlights = id_list("highlights", items, "本版的片段")
    area_order = id_list("area_order", AREAS, " area 闭集里的值")
    item_order = id_list("item_order", items, "本版的片段")
    if problems:
        raise NotesError(f"{_rel(path)}：" + "；".join(problems))
    return {
        "date": date,
        "intro": {lang: intro[lang].strip() for lang in LANG_ORDER},
        "highlights": highlights,
        "area_order": area_order + [a for a in AREAS if a not in area_order],
        "item_order": item_order,
    }


# ───────────────────────────────────────────── 排序与渲染


def ordered_items(items: dict[str, dict], intro: dict) -> list[tuple[str, dict]]:
    """渲染顺序：组（升级前须知 → 新功能 → 改进 → 修复，安全修复在修复组最前）→ area → item_order → id。"""

    def group_rank(item: dict) -> tuple[int, int]:
        level = item["level"]
        if level == "security":
            return GROUPS.index("fix"), 0
        return GROUPS.index(level), 1

    pinned = {iid: n for n, iid in enumerate(intro["item_order"])}
    return sorted(
        items.items(),
        key=lambda kv: (
            group_rank(kv[1]),
            intro["area_order"].index(kv[1]["area"]),
            pinned.get(kv[0], len(pinned)),
            kv[0],
        ),
    )


def _lead(title: str, lang: str) -> str:
    """粗体导语：标题补上句末标点。"""
    t = title.strip()
    if lang == "zh-CN":
        return t if t[-1] in "。！？" else t + "。"
    return t if t[-1] in ".!?" else t + "."


def render_item(item: dict, lang: str) -> str:
    title = _lead(item["title"][lang], lang)
    if item["level"] == "security":
        title = f"{LEVELS['security'][lang]}{'：' if lang == 'zh-CN' else ': '}{title}"
    body = item["body"][lang]
    if _LIST_START.match(body.split("\n", 1)[0]):
        return f"**{title}**\n\n{body}"
    return f"**{title}** {body}"


def render_full(version: str, intro: dict, ordered: list[tuple[str, dict]], lang: str) -> str:
    out = [TEXT["title"][lang].format(v=version), "", intro["intro"][lang], ""]
    by_id = dict(ordered)
    if intro["highlights"]:
        out += [f"## {TEXT['highlights'][lang]}", ""]
        out += [f"- **{by_id[i]['title'][lang]}**" for i in intro["highlights"]]
        out.append("")
    for group in GROUPS:
        members = [
            (i, it)
            for i, it in ordered
            if it["level"] == group or (group == "fix" and it["level"] == "security")
        ]
        if not members:
            continue
        out += [f"## {LEVELS[group][lang]}", ""]
        security = [m for m in members if m[1]["level"] == "security"]
        rest = [m for m in members if m[1]["level"] != "security"]
        for _, it in security:
            out += [render_item(it, lang), ""]
        # 升级前须知不分小节；其余组跨了两个以上 area 才分
        split = group != "breaking" and len({it["area"] for _, it in rest}) > 1
        area = None
        for _, it in rest:
            if split and it["area"] != area:
                area = it["area"]
                out += [f"### {AREAS[area][lang]}", ""]
            out += [render_item(it, lang), ""]
    return "\n".join(out).rstrip() + "\n"


def note_links(tag: str) -> dict[str, str]:
    base = f"{brand.REPO_URL}/blob/{tag}/docs/release-notes"
    return {"en": f"{base}/{tag}.md", "zh-CN": f"{base}/{tag}.zh-CN.md"}


def render_summary(tag: str, version: str, intro: dict, ordered, links: dict[str, str]) -> str:
    """双语摘要：中文在前（Release 正文与旧版应用弹窗里，中文用户先看到自己的语言）。"""
    by_id = dict(ordered)
    breaking = [it for _, it in ordered if it["level"] == "breaking"]
    out = [f"## Tavotto {version}", ""]
    for n, lang in enumerate(("zh-CN", "en")):
        if n:
            out += ["---", ""]
        other = "en" if lang == "zh-CN" else "zh-CN"
        sep = "：" if lang == "zh-CN" else ": "
        out += [
            f"**{TEXT['full'][lang]}{sep}[{TEXT['lang_name'][lang]}]({links[lang]}) · "
            f"[{TEXT['lang_name'][other]}]({links[other]})**",
            "",
            intro["intro"][lang],
            "",
        ]
        if intro["highlights"]:
            out += [f"### {TEXT['highlights'][lang]}", ""]
            out += [f"- **{by_id[i]['title'][lang]}**" for i in intro["highlights"]]
            out.append("")
        if breaking:
            out += [f"### {LEVELS['breaking'][lang]}", ""]
            out += [f"- {it['title'][lang]}" for it in breaking]
            out.append("")
    return "\n".join(out).rstrip() + "\n"


def render_json(version: str, intro: dict, ordered, links: dict[str, str]) -> str:
    doc = {
        "schema": SCHEMA,
        "version": version,
        "date": intro["date"],
        "intro": intro["intro"],
        "highlights": intro["highlights"],
        "items": [
            {
                "id": iid,
                "level": it["level"],
                "area": it["area"],
                "title": {lang: it["title"][lang] for lang in LANG_ORDER},
                "body": {lang: it["body"][lang] for lang in LANG_ORDER},
            }
            for iid, it in ordered
        ],
        "labels": {"levels": LEVELS, "areas": AREAS},
        "links": links,
    }
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


def generate(tag: str, notes_dir: Path = NOTES_DIR) -> dict[Path, str]:
    """一版的全部生成物：{路径: 内容}。不写盘。"""
    version = parse_tag(tag)
    src = notes_dir / tag
    items = load_items(src / "items")
    intro = load_intro(src / "intro.yml", items)
    ordered = ordered_items(items, intro)
    links = note_links(tag)
    return {
        notes_dir / f"{tag}.md": render_full(version, intro, ordered, "en"),
        notes_dir / f"{tag}.zh-CN.md": render_full(version, intro, ordered, "zh-CN"),
        notes_dir / f"{tag}.summary.md": render_summary(tag, version, intro, ordered, links),
        notes_dir / f"{tag}.notes.json": render_json(version, intro, ordered, links),
    }


# ───────────────────────────────────────────── 子命令

INTRO_TEMPLATE = """\
# 发版人手写的部分（ADR 0232 §二）。其余内容全部来自 items/ 里的片段；改措辞改片段，不改生成物。
date: {date}
intro:
  en: >-
    TODO: one paragraph — what this release is about, and what to read first.
  zh-CN: >-
    TODO：一段总述——这一版主要做了什么、升级前先看什么。
# 顶部亮点：3–5 条片段 id（片段里写了 highlight: true 的是候选）
highlights:
{highlights}
# 可选：小节顺序（area 闭集里的值；没列出的按默认顺序排在后面）
# area_order: [data-figure, assistant]
# 可选：同一小节里先排哪几条（片段 id）
# item_order: []
"""


def cmd_collect(tag: str, notes_dir: Path = NOTES_DIR) -> int:
    parse_tag(tag)
    frag_dir = notes_dir / FRAGMENTS
    frags = [f for f in sorted(frag_dir.glob("*.md")) if f.name not in FRAGMENT_IGNORED]
    problems = []
    candidates = []
    for f in frags:
        item, errs = parse_fragment(f.read_text(encoding="utf-8"))
        if errs:
            problems.append(f"{_rel(f)}：" + "；".join(errs))
        elif item["highlight"]:
            candidates.append(f.stem)
    if problems:
        raise NotesError("这些片段不是格式 v2，先改好再收：\n" + "\n".join(problems))
    dest = notes_dir / tag / "items"
    dest.mkdir(parents=True, exist_ok=True)
    clash = [f.name for f in frags if (dest / f.name).exists()]
    if clash:
        raise NotesError(f"{_rel(dest)} 里已有同名片段：{', '.join(clash)}")
    for f in frags:
        shutil.move(str(f), dest / f.name)
    intro = notes_dir / tag / "intro.yml"
    if not intro.exists():
        hl = "\n".join(f"  - {c}" for c in candidates) or "  []"
        if not candidates:
            hl = "  # - <片段 id>"
        intro.write_text(
            INTRO_TEMPLATE.format(date=dt.date.today().isoformat(), highlights=hl), encoding="utf-8"
        )
    print(f"收进 {len(frags)} 个片段 → {_rel(dest)}；写好 {_rel(intro)} 之后跑 build --tag {tag}")
    return 0


def cmd_build(tag: str, notes_dir: Path = NOTES_DIR) -> int:
    for path, text in generate(tag, notes_dir).items():
        path.write_text(text, encoding="utf-8")
        print(f"写好 {_rel(path)}")
    return 0


def release_dirs(notes_dir: Path = NOTES_DIR) -> list[str]:
    # 不按 intro.yml 是否存在筛：intro.yml 被误删时这一版必须报「缺来源」，
    # 而不是悄悄退出一致性检查（生成物随后被手改也没人发现，M-24）。
    return sorted(d.name for d in notes_dir.iterdir() if d.is_dir() and TAG_RE.match(d.name))


def is_legacy_fragment(text: str) -> bool:
    """v2 之前的旧片段（`## 标题` 开头、只有英文）。

    过渡（2026-12-21）：v2 上线时还有十几个开着的 PR 带旧片段。PR 闸只拦**新增**的
    旧片段；已经在路上的旧片段在树上先容着（`check` 只列出、不红），否则它们一进合并队列
    就被全树校验踢出来。发版时 `collect` 不收旧片段——发版人补上中文、改成 v2 才能收，
    所以旧片段进不了生成的日志。写成 `---` 开头的一律按 v2 严格校验。
    """
    return not text.lstrip("\ufeff").lstrip().startswith("---")


def check(notes_dir: Path = NOTES_DIR, legacy: list[str] | None = None) -> list[str]:
    """问题清单；空 = 一致。`legacy` 给了就把容着的旧片段追加进去（只提示）。"""
    problems: list[str] = []
    frag_dir = notes_dir / FRAGMENTS
    for f in sorted(frag_dir.glob("*.md")):
        if f.name in FRAGMENT_IGNORED:
            continue
        text = f.read_text(encoding="utf-8")
        if is_legacy_fragment(text):
            if legacy is not None:
                legacy.append(str(_rel(f)))
            continue
        _, errs = parse_fragment(text)
        if errs:
            problems.append(f"{_rel(f)} 不是格式 v2：" + "；".join(errs))
    for tag in release_dirs(notes_dir):
        try:
            outputs = generate(tag, notes_dir)
        except NotesError as exc:
            problems.append(str(exc))
            continue
        for path, text in outputs.items():
            if not path.is_file():
                problems.append(f"缺 {_rel(path)}——跑 build --tag {tag}")
            elif path.read_text(encoding="utf-8") != text:
                problems.append(
                    f"{_rel(path)} 与来源不一致——改措辞要改 {tag}/items/ 或 intro.yml，"
                    f"再跑 build --tag {tag}"
                )
    return problems


def _vtuple(version: str) -> tuple[int, int, int]:
    a, b, c = version.split(".")
    return int(a), int(b), int(c)


def render_index(tag: str, notes_dir: Path = NOTES_DIR) -> str:
    """notes-index.json：截至这一版（含）有 notes.json 的版本，新的在前。

    应用从 1.0.4 升到 1.0.6 时，靠它知道中间还有哪几版要一起显示（ADR 0232 §四「跨版本」）。
    """
    upto = _vtuple(parse_tag(tag))
    versions = []
    for f in notes_dir.glob("v*.notes.json"):
        m = TAG_RE.match(f.name[: -len(".notes.json")])
        if m and _vtuple(m.group(1)) <= upto:
            doc = json.loads(f.read_text(encoding="utf-8"))
            versions.append({"version": m.group(1), "date": doc.get("date")})
    versions.sort(key=lambda v: _vtuple(v["version"]), reverse=True)
    return (
        json.dumps(
            {"schema": SCHEMA, "versions": versions[:INDEX_LIMIT]}, ensure_ascii=False, indent=2
        )
        + "\n"
    )


def cmd_release_assets(tag: str, out: Path, notes_dir: Path = NOTES_DIR) -> int:
    """发布链用：把这一版的 notes.json 与 notes-index.json 放进 out/（随 Release 挂出）。

    1.0.4 起缺 notes.json 就失败——没有它应用只能退回显示双语摘要，而发布链全绿；
    更早的版本没有结构化日志，什么都不写、退出 0。
    """
    version = parse_tag(tag)
    src = notes_dir / f"{tag}.notes.json"
    if not src.is_file():
        if _vtuple(version) >= GENERATED_SINCE:
            raise NotesError(
                f"缺 {_rel(src)}——{tag} 的更新日志要由 build_release_notes.py 生成（docs/RELEASING.md 第 3 步）"
            )
        print(f"{tag} 早于结构化日志，不挂 notes.json")
        return 0
    doc = json.loads(src.read_text(encoding="utf-8"))
    if doc.get("schema") != SCHEMA or doc.get("version") != version:
        raise NotesError(f"{_rel(src)} 的 schema / version 与 {tag} 对不上")
    # 与来源一致由 CI 的 tests/test_release_notes_build.py 在这个 SHA 上保证（1.0.4 起不走 docs-only）
    out.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, out / "notes.json")
    (out / "notes-index.json").write_text(render_index(tag, notes_dir), encoding="utf-8")
    print(f"写好 {out / 'notes.json'} 与 {out / 'notes-index.json'}")
    return 0


def _rel(path: Path) -> Path:
    return path.relative_to(ROOT) if path.is_relative_to(ROOT) else path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("collect", "build"):
        sp = sub.add_parser(name)
        sp.add_argument("--tag", required=True)
    sub.add_parser("check")
    ra = sub.add_parser("release-assets")
    ra.add_argument("--tag", required=True)
    ra.add_argument("--out", required=True, type=Path)
    args = ap.parse_args(argv)
    try:
        if args.cmd == "release-assets":
            return cmd_release_assets(args.tag, args.out)
        if args.cmd == "collect":
            return cmd_collect(args.tag)
        if args.cmd == "build":
            return cmd_build(args.tag)
        legacy: list[str] = []
        problems = check(legacy=legacy)
        for name in legacy:
            print(f"提示：{name} 还是旧格式（只有英文）——发版 collect 前要改成 v2", file=sys.stderr)
    except NotesError as exc:
        print(exc, file=sys.stderr)
        return 1
    for p in problems:
        print(p, file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
