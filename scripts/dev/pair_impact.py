"""严格同源对影响提示（ADR 0244 第二期 M 类）：只提示、不阻断，永远退出 0（输入有问题才退 2）。

唯一的机器可读登记是 `docs/rules/repo/same-origin-pairs.json`（人读全文在同目录 `same-origin-pairs.md`，
两者的一致由 `tests/test_same_origin_pairs.py` 钉住）。给一份改动文件列表，本工具回答四件事：

1. 命中了哪几对同源对（改到的是权威侧、消费侧、相关入口，还是看护用例）；
2. 这次 diff **没碰到**的另一侧是哪些——这不是「必须改」，另一侧没改但契约检查能过完全可以；
3. 该对登记的允许差异（一句话）；
4. 应当去跑的检查命令（pytest / vitest / cargo 由登记的看护文件路径推出，不另存一份）。

用法::

    python3 -I scripts/dev/pair_impact.py                      # 默认 git diff --name-only origin/main...HEAD
    python3 -I scripts/dev/pair_impact.py src/tavotto/engine/pool.py web/src/lib/api.ts
    python3 -I scripts/dev/pair_impact.py --base origin/main --head HEAD --json

`scripts/dev/pre_review.py` 复用这里的 `load_index` / `analyze`，不再自己解析同源对总表。纯标准库。
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
INDEX = ROOT / "docs" / "rules" / "repo" / "same-origin-pairs.json"
DOC = ROOT / "docs" / "rules" / "repo" / "same-origin-pairs.md"
SCHEMA_VERSION = 1
#: 每对里的路径分组；`checks` 是看护（测试 / golden / 工具），其余是「两侧」。`entries` 是两侧路径里
#: 的对外入口子集（菜单 / 路由 / 命令行等，只是标注，必须出现在 authoritative 或 consumers 里）。
SIDE_KEYS = ("authoritative", "consumers", "entries")
PATH_KEYS = SIDE_KEYS + ("checks",)
ALLOWED_DIFF_DEFAULT = "文档行未登记允许差异：两侧应一致（真例外以文档行为准）"


class PairError(Exception):
    """索引缺失或格式错（退出码 2）。"""


# --------------------------------------------------------------------------- 索引


def validate_index(index: object) -> list[str]:
    """schema 检查（不碰文件系统）：返回问题清单，空表示合格。"""
    problems: list[str] = []
    if not isinstance(index, dict):
        return ["顶层必须是对象"]
    if index.get("schema_version") != SCHEMA_VERSION:
        problems.append(f"schema_version 必须是 {SCHEMA_VERSION}")
    pairs = index.get("pairs")
    if not isinstance(pairs, list) or not pairs:
        return problems + ["pairs 必须是非空数组"]
    ids: set[str] = set()
    rows: set[str] = set()
    for n, p in enumerate(pairs):
        tag = f"pairs[{n}]"
        if not isinstance(p, dict):
            problems.append(f"{tag} 必须是对象")
            continue
        pid = p.get("id")
        if not isinstance(pid, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_\-]*", pid):
            problems.append(f"{tag}.id 必须是 [a-z0-9_-] 的非空字符串：{pid!r}")
        elif pid in ids:
            problems.append(f"{tag}.id 重复：{pid}")
        else:
            ids.add(pid)
            tag = f"{tag}({pid})"
        row = p.get("doc_row")
        if not isinstance(row, str) or not row.strip():
            problems.append(f"{tag}.doc_row 必须是非空字符串（文档表格第一格的开头）")
        elif row in rows:
            problems.append(f"{tag}.doc_row 重复：{row!r}")
        else:
            rows.add(row)
        for key in PATH_KEYS:
            v = p.get(key)
            if not isinstance(v, list) or not all(isinstance(x, str) and x for x in v):
                problems.append(f"{tag}.{key} 必须是字符串数组")
            elif len(set(v)) != len(v):
                problems.append(f"{tag}.{key} 有重复路径")
        auth = p.get("authoritative")
        if isinstance(auth, list) and not auth:
            problems.append(f"{tag}.authoritative 不能为空")
        if (
            isinstance(p.get("consumers"), list)
            and isinstance(p.get("checks"), list)
            and not p["consumers"]
            and not p["checks"]
        ):
            problems.append(f"{tag} 的 consumers 与 checks 不能同时为空（没有另一侧也没有检查）")
        ad = p.get("allowed_diff")
        if ad is not None and (not isinstance(ad, str) or not ad.strip()):
            problems.append(f"{tag}.allowed_diff 要么是 null（文档没写例外），要么是非空的一句话")
        ign = p.get("ignore_tokens", [])
        if not isinstance(ign, list) or not all(isinstance(x, str) for x in ign):
            problems.append(f"{tag}.ignore_tokens 必须是字符串数组")
        # 权威侧与消费侧不能是同一个文件；看护可以与某一侧同文件（Rust 内联 #[cfg(test)] 就是这样）
        if (
            isinstance(p.get("authoritative"), list)
            and isinstance(p.get("consumers"), list)
            and set(p["authoritative"]) & set(p["consumers"])
        ):
            problems.append(f"{tag} 同一路径不能同时是 authoritative 和 consumers")
        if all(isinstance(p.get(k), list) for k in ("entries", "authoritative", "consumers")):
            stray = set(p["entries"]) - set(p["authoritative"]) - set(p["consumers"])
            if stray:
                problems.append(
                    f"{tag}.entries 必须是两侧路径的子集（标注哪些是对外入口）：{sorted(stray)}"
                )
    return problems


def load_index(path: Path = INDEX) -> list[dict]:
    if not path.is_file():
        raise PairError(f"同源对索引不存在：{path}")
    try:
        index = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as e:
        raise PairError(f"同源对索引不是合法 JSON：{path}：{e}") from None
    problems = validate_index(index)
    if problems:
        raise PairError(f"同源对索引格式错（{path}）：" + "；".join(problems[:5]))
    return index["pairs"]


# --------------------------------------------------------------------------- 文档侧（只给一致性测试用）


_TOKEN = re.compile(r"`([^`\s]+)`")
# 总表里的文件写法：带扩展名的路径（含 pyproject.toml / requirements.txt / .mjs 等），或「目录/模块.符号」
# （如 engine/changeplan.MAX_INSTRUCTION_CHARS → 按模块 engine/changeplan 匹配任意扩展名的源文件）
_EXTS = "py|pyi|ts|tsx|js|mjs|cjs|rs|json|yaml|yml|md|toml|txt|cfg|ini|css|html|ps1|sh|lock|R|r"
_PATHISH = re.compile(rf"^[\w./@\-]+\.(?:{_EXTS})$")
_MODULE_QUALIFIED = re.compile(r"^((?:[\w@\-]+/)+[\w\-]+)\.[A-Za-z_]\w*$")


def path_tokens(cell: str) -> list[str]:
    """文档单元格里反引号点名的文件写法统一成可匹配的 token：路径原样；「目录/模块.符号」记成 ``模块路径.*``。"""
    toks = []
    for t in _TOKEN.findall(cell):
        t = t.split("::")[0].split("(")[0].rstrip(",;。")
        if _PATHISH.match(t):
            tok = t
        else:
            m = _MODULE_QUALIFIED.match(t)
            if not m:
                continue
            tok = m.group(1) + ".*"
        if tok not in toks:
            toks.append(tok)
    return toks


def token_hits(token: str, path: str) -> bool:
    """文档 token 是否指向这条仓库路径（路径按后缀整段匹配；`模块.*` 按去扩展名后的整段匹配）。"""
    if token.endswith(".*"):
        stem = token[:-2]
        base = path.rsplit(".", 1)[0] if "." in path.rsplit("/", 1)[-1] else path
        return base == stem or base.endswith("/" + stem)
    return path == token or path.endswith("/" + token)


def load_doc_rows(path: Path = DOC) -> list[dict]:
    """人读总表的每一行：`first` = 第一格全文，`tokens` = 两格里点名的文件写法（第一格 + 看护格）。"""
    rows = []
    for ln in path.read_text(encoding="utf-8").splitlines():
        s = ln.strip()
        if not s.startswith("|") or set(s) <= set("|- "):
            continue
        cells = re.split(r"\s\|\s", s.strip("|").strip())
        if len(cells) < 2 or cells[0].strip() == "两侧":
            continue
        rows.append({"first": cells[0].strip(), "tokens": path_tokens(" ".join(cells))})
    return rows


# --------------------------------------------------------------------------- 命中与命令


def commands_for(checks: list[str]) -> list[str]:
    """看护文件路径 → 该跑的命令（按类型合并成一条；golden / 工具脚本只是被测试读的数据，不单独出命令）。"""
    py, ts, rust_tauri, rust_workerd = [], [], False, False
    for c in checks:
        name = c.rsplit("/", 1)[-1]
        if re.search(r"\.test\.tsx?$", name) and c.startswith("web/"):
            ts.append(c[len("web/") :])
        elif name.startswith("test_") and name.endswith(".py"):
            py.append(c)
        elif c.startswith("src-tauri/") and c.endswith(".rs"):
            rust_tauri = True
        elif c.startswith("workerd/") and c.endswith(".rs"):
            rust_workerd = True
    cmds = []
    if py:
        cmds.append("python3 -m pytest " + " ".join(sorted(py)) + " -q")
    if ts:
        cmds.append(
            "NODE_OPTIONS=--no-experimental-webstorage pnpm --dir web exec vitest run "
            + " ".join(sorted(ts))
        )
    if rust_tauri:
        cmds.append("cargo test --manifest-path src-tauri/Cargo.toml")
    if rust_workerd:
        cmds.append("cargo test --manifest-path workerd/Cargo.toml")
    return cmds


def analyze(pairs: list[dict], changed: list[str]) -> list[dict]:
    """改动路径 → 命中的同源对。命中 = 改到该对任何一个登记路径（两侧 / 入口 / 看护）。

    返回每对的 `changed`（按分组列出本次改到的）、`untouched`（两侧 / 入口里本次没改的，提示用，
    不是「必须改」）、`checks`（全部看护路径）、`commands`、`allowed_diff`。
    """
    hit_set = set(changed)
    out = []
    for p in pairs:
        ch = {k: [x for x in p[k] if x in hit_set] for k in PATH_KEYS}
        if not any(ch.values()):
            continue
        un = {k: [x for x in p[k] if x not in hit_set] for k in SIDE_KEYS}
        out.append(
            {
                "id": p["id"],
                "label": p["doc_row"],
                "changed": ch,
                "untouched": un,
                "checks": list(p["checks"]),
                "commands": commands_for(p["checks"]),
                "allowed_diff": p["allowed_diff"],
                # 只改了一侧：另一侧（含入口）没碰到——这才是值得去核对的情形
                "other_side_untouched": bool(
                    (ch["authoritative"] or ch["consumers"] or ch["entries"])
                    and (un["authoritative"] or un["consumers"])
                ),
            }
        )
    return out


# --------------------------------------------------------------------------- 输出


#: 文本输出最多详列这么多对（`api.ts` / `errors.json` 这类共享文件会一次命中几十对）；其余只列 id，`--json` 全量。
DETAIL_CAP = 12


def render(hits: list[dict], cap: int = DETAIL_CAP) -> str:
    if not hits:
        return "没有命中任何登记的严格同源对（本工具只认 same-origin-pairs.json 里登记的；未登记的隐含配对它不扫）。\n"
    lines = [f"命中 {len(hits)} 对严格同源对（只提示，不阻断；另一侧没改但检查能过是允许的）", ""]
    cmds: list[str] = []
    # 另一侧没碰到的排前面：那才是最值得核对的
    ordered = sorted(hits, key=lambda h: not h["other_side_untouched"])
    for h in ordered[:cap]:
        lines.append(f"## [{h['id']}] {h['label']}")
        for key, name in (
            ("authoritative", "权威侧"),
            ("consumers", "消费侧"),
            ("entries", "入口"),
            ("checks", "看护"),
        ):
            if h["changed"][key]:
                lines.append(f"- 本次改到的{name}：{', '.join(h['changed'][key])}")
        if h["other_side_untouched"]:
            rest = h["untouched"]["authoritative"] + h["untouched"]["consumers"]
            lines.append(f"- 本次 diff 没碰到的另一侧：{', '.join(rest)}")
            lines.append("  （不是必须改；去跑下面的检查确认契约仍成立，过不了才需要改这一侧）")
        if h["allowed_diff"]:
            lines.append(f"- 允许差异：{h['allowed_diff']}")
        if h["commands"]:
            lines.append("- 应跑的检查：")
            lines += [f"    {c}" for c in h["commands"]]
            cmds += [c for c in h["commands"] if c not in cmds]
        elif h["checks"]:
            lines.append(f"- 看护：{', '.join(h['checks'])}（由两侧测试读取，无单独命令）")
        lines.append("")
    if len(ordered) > cap:
        rest = ", ".join(h["id"] for h in ordered[cap:])
        lines += [
            f"另有 {len(ordered) - cap} 对未详列（共享文件命中多对；`--json` 看全量）：{rest}",
            "",
        ]
        for h in ordered[cap:]:
            cmds += [c for c in h["commands"] if c not in cmds]
    if len(cmds) > 1:
        lines += ["## 全部检查命令（去重）", *[f"  {c}" for c in cmds], ""]
    return "\n".join(lines)


# --------------------------------------------------------------------------- CLI


def git_changed(repo: Path, base: str, head: str) -> list[str]:
    """`git diff --name-only base...head`；关掉改名探测，删除 / 改名的旧路径也算改到。"""
    try:
        r = subprocess.run(
            ["git", "-C", str(repo), "diff", "--name-only", "--no-renames", f"{base}...{head}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
    except (OSError, subprocess.CalledProcessError) as e:
        detail = getattr(e, "stderr", "") or str(e)
        raise PairError(f"git diff {base}...{head} 失败：{detail.strip()[:200]}") from None
    return [ln for ln in r.stdout.splitlines() if ln]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="严格同源对影响提示（只提示，不阻断）")
    ap.add_argument("files", nargs="*", help="改动文件（仓库相对路径）；缺省取 git diff")
    ap.add_argument("--repo", default=str(ROOT))
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--head", default="HEAD")
    ap.add_argument("--index", default=str(INDEX))
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args(argv)
    try:
        pairs = load_index(Path(args.index))
        changed = args.files or git_changed(Path(args.repo), args.base, args.head)
    except PairError as e:
        print(f"pair_impact: {e}", file=sys.stderr)
        return 2
    hits = analyze(pairs, [c.replace("\\", "/") for c in changed])
    if args.json:
        print(json.dumps({"changed": changed, "hits": hits}, ensure_ascii=False, indent=2))
    else:
        print(render(hits), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
