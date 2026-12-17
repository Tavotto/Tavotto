"""评审前自查包（第一期）：从 diff 确定性地点名「提交评审前该证明什么」，并核对作者的回答。

不调模型、不联网、不接任何钩子 / CI；只读 git 与仓库文件。用法::

    python3 -I scripts/dev/pre_review.py prepare --base origin/main --head HEAD --out DIR
    python3 -I scripts/dev/pre_review.py verify  --packet DIR/packet.json --response DIR/findings.json

`prepare` 把 diff 映射到五类风险（路由在同目录 `pre_review_routes.json`）：

    F 失败 / 部分失败路径   C 异步上下文代次   M 同类入口 / 消费点漏列
    T 测试自身有洞          U 用户显式意图被默认覆盖

每类点名相关的 M-xx（规则正文由 `lessons.load_patterns` 读，这里不复制）、命中的严格同源对
（`docs/rules/repo/same-origin-pairs.md`）、对改动符号的 `git grep` 消费点清单，写出
`packet.json`（含 base / head SHA）与 `packet.md`（每类一条「要你证明的事」+ 建议验证方式）。
命中既看路径也看 diff 内容：新目录里新增的异步写状态照样点名 C。展示只折叠不删除：
`packet.md` 重点列前 N 条 M-xx，其余折叠保留，`packet.json` 全量。

`verify` 核对 findings.json：packet 里每一条 check 都要有结论，且 packet 的 head SHA 仍是当前 HEAD
（提交变了，旧证据作废，要重新 prepare）。findings.json::

    {
      "packet_head": "<packet.json 里的 head_sha>",       # 可省；写了必须与 packet 一致
      "findings": [
        {"check_id": "C", "status": "verified",
         "evidence": {"tests": ["tests/test_x.py::test_stale"],   # 三选一以上，非空
                      "command": "pytest tests/test_x.py -k stale",
                      "counterexample": "A 挂起 → 切 B → 释放 A，B 状态不变"}},
        {"check_id": "T", "status": "not_applicable",
         "reason": "只改了 fixtures 的注释，没有新增或修改断言"},
        {"check_id": "F", "status": "problem_fixed",
         "fix_commit": "<sha，须在 base..head 之内>", "evidence": {"tests": ["..."]}}
      ]
    }

`status` 只有 verified / not_applicable / problem_fixed / problem_open；problem_open（发现问题还没
修）与缺项、重复、未知 check_id、SHA 过期都让 verify 失败。退出码：0 通过；1 核对不过；
2 输入有问题（不是 git 仓库、base / head 不存在、diff 为空、文件缺失或格式错）——缺输入绝不报通过。

纯标准库。
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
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
ROUTES = HERE / "pre_review_routes.json"
PAIRS = ROOT / "docs" / "rules" / "repo" / "same-origin-pairs.md"
SCHEMA_VERSION = 1
STATUSES = ("verified", "not_applicable", "problem_fixed", "problem_open")
#: packet.json 里每类风险最多留这么多条命中信号（全量会把大 diff 的 JSON 撑爆）。
SIGNAL_CAP = 30
#: 「不适用」的理由至少这么长，挡住「无」「n/a」这类一字回答。
MIN_REASON_CHARS = 8


class PreReviewError(Exception):
    """输入有问题（退出码 2）：不是 git 仓库、ref 不存在、diff 为空、文件缺失或格式错。"""


class VerifyFailed(Exception):
    """核对不过（退出码 1）；args[0] 是问题清单。"""


def _lessons():
    """`python3 -I` 不把脚本目录放进 sys.path：按文件名加载同目录的错题本解析器（同 lessons_for_diff）。"""
    spec = importlib.util.spec_from_file_location("tavotto_lessons", HERE / "lessons.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


L = _lessons()


# --------------------------------------------------------------------------- git


def git(repo: Path, *args: str) -> str:
    try:
        out = subprocess.run(
            ["git", "-c", "core.quotepath=false", "-C", str(repo), *args],
            check=True,
            capture_output=True,
        ).stdout
    except OSError as e:
        raise PreReviewError(f"跑不了 git：{e}") from None
    except subprocess.CalledProcessError as e:
        detail = (e.stderr or b"").decode("utf-8", "replace").strip()
        raise PreReviewError(f"git {' '.join(args[:3])} 失败：{detail}") from None
    return out.decode("utf-8", "replace")


def repo_root(start: Path) -> Path:
    if not start.is_dir():
        raise PreReviewError(f"目录不存在：{start}")
    try:
        return Path(git(start, "rev-parse", "--show-toplevel").strip())
    except PreReviewError:
        raise PreReviewError(f"{start} 不是 git 仓库") from None


def resolve(repo: Path, ref: str, what: str) -> str:
    try:
        return git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").strip()
    except PreReviewError:
        raise PreReviewError(f"{what} {ref!r} 在这个仓库里不存在（先 git fetch？）") from None


# --------------------------------------------------------------------------- diff 解析

_HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@ ?(.*)$")
_DIFF_HEAD = re.compile(r"^diff --git a/(.+) b/(.+)$")


def parse_patch(text: str) -> list[dict]:
    """`git diff -U0 -M` 的输出 → 每个文件一条：路径、旧路径、状态、新增 / 删除的行、hunk 上下文。

    状态 A 新增 / D 删除 / R 改名 / M 修改。改名按新路径记，`old_path` 留旧的；纯改名没有 hunk。
    """
    files: list[dict] = []
    cur: dict | None = None
    in_hunk = False
    new_no = old_no = 0
    for raw in text.split("\n"):
        m = _DIFF_HEAD.match(raw)
        if m:
            cur = {
                "path": m.group(2),
                "old_path": None,
                "status": "M",
                "binary": False,
                "added": [],  # (行号, 文本)
                "removed": [],
                "contexts": [],  # hunk 头里 git 给的「所在函数」文本
            }
            files.append(cur)
            in_hunk = False
            continue
        if cur is None:
            continue
        if not in_hunk:
            if raw.startswith("new file mode"):
                cur["status"] = "A"
            elif raw.startswith("deleted file mode"):
                cur["status"] = "D"
                cur["path"] = cur["path"]  # a/ 与 b/ 同名
            elif raw.startswith("rename from "):
                cur["status"] = "R"
                cur["old_path"] = raw[len("rename from ") :]
            elif raw.startswith("rename to "):
                cur["path"] = raw[len("rename to ") :]
            elif raw.startswith("Binary files "):
                cur["binary"] = True
        h = _HUNK.match(raw)
        if h:
            in_hunk = True
            old_no, new_no = int(h.group(1)), int(h.group(2))
            if h.group(3).strip():
                cur["contexts"].append(h.group(3).strip())
            continue
        if not in_hunk:
            continue
        if raw.startswith("+"):
            cur["added"].append((new_no, raw[1:]))
            new_no += 1
        elif raw.startswith("-"):
            cur["removed"].append((old_no, raw[1:]))
            old_no += 1
    return files


# --------------------------------------------------------------------------- 符号

_PY_DEF = (
    re.compile(r"^\s*(?:async\s+)?def\s+(\w+)"),
    re.compile(r"^\s*class\s+(\w+)"),
    re.compile(r"^([A-Z][A-Z0-9_]{2,})\s*(?::[^=]+)?="),
)
_TS_DEF = (
    re.compile(r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*(\w+)"),
    re.compile(r"^(?:export\s+)?(?:const|let|var)\s+(\w+)"),
    re.compile(
        r"^\s*(?:export\s+)?(?:declare\s+)?(?:abstract\s+)?(?:interface|type|enum|class)\s+(\w+)"
    ),
)
_RS_DEF = (
    re.compile(
        r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:unsafe\s+)?"
        r"(?:fn|struct|enum|trait|const|static|type)\s+(\w+)"
    ),
)
_DEFS = {".py": _PY_DEF, ".rs": _RS_DEF}


def _defs_for(path: str) -> tuple[re.Pattern, ...]:
    return _DEFS.get(Path(path).suffix, _TS_DEF)


def def_names(path: str, line: str) -> list[str]:
    for rx in _defs_for(path):
        m = rx.match(line)
        if m:
            return [m.group(1)]
    return []


def extract_symbols(files: list[dict], routes: dict) -> list[dict]:
    """改动里的符号。`def-changed`：定义行被改 / 删（同名既增又删 = 签名变了，只删 = 删除或改名），
    这类才去找消费点并可触发 M；`body`：只改了函数体（hunk 上下文里的名字），仅供参考；
    `module`：被改名 / 删除的文件，按旧文件名 stem 找 import 它的地方。"""
    exts = set(routes["code_exts"])
    out: dict[tuple[str, str], dict] = {}

    def add(name: str, kind: str, path: str, line: int | None = None) -> None:
        if len(name) < routes["symbol_min_len"]:
            return
        key = (name, path)
        cur = out.get(key)
        if cur is None or (cur["kind"] == "body" and kind != "body"):
            out[key] = {"name": name, "kind": kind, "file": path, "line": line}

    for f in files:
        base = f["old_path"] or f["path"]
        if Path(f["path"]).suffix not in exts and Path(base).suffix not in exts:
            continue
        added = {n for _, t in f["added"] for n in def_names(f["path"], t)}
        removed = {n for _, t in f["removed"] for n in def_names(base, t)}
        for no, t in f["removed"]:
            for n in def_names(base, t):
                add(n, "def-changed", f["path"], no)
        for no, t in f["added"]:
            for n in def_names(f["path"], t):
                if (
                    n in removed
                ):  # 新增的名字仓库里本来没有消费者，只有同名既增又删才算「改了已有符号」
                    add(n, "def-changed", f["path"], no)
        for ctx in f["contexts"]:
            for n in def_names(f["path"], ctx):
                if n not in added | removed:
                    add(n, "body", f["path"])
        if f["status"] in ("R", "D"):
            stem = Path(base).stem
            if stem not in {"index", "__init__", "mod", "lib", "main"}:
                add(stem, "module", base)
    return sorted(out.values(), key=lambda s: (s["kind"] != "def-changed", s["file"], s["name"]))


def find_consumers(repo: Path, head_sha: str, sym: dict, changed: set[str], routes: dict) -> dict:
    """`git grep -w` 在 head 树里找符号的引用；diff 自己改到的文件不算（那些本来就在评审里）。"""
    try:
        out = git(
            repo,
            "grep",
            "-n",
            "-w",
            "-F",
            "--no-color",
            "-e",
            sym["name"],
            head_sha,
            "--",
            *routes["consumer_exts"],
        )
    except PreReviewError:
        out = ""  # git grep 无命中时退出码 1，也走这里
    hits = []
    prefix = f"{head_sha}:"
    for ln in out.splitlines():
        body = ln[len(prefix) :] if ln.startswith(prefix) else ln
        parts = body.split(":", 2)
        if len(parts) < 3 or parts[0] in changed:
            continue
        hits.append(
            {
                "path": parts[0],
                "line": int(parts[1]) if parts[1].isdigit() else 0,
                "text": parts[2].strip()[:120],
            }
        )
    return {"count": len(hits), "shown": hits[: routes["consumer_cap"]]}


# --------------------------------------------------------------------------- 同源对


def load_pairs(path: Path) -> list[dict]:
    """同源对总表的每一行：`sides` = 第一格里反引号点名的路径，`guard` = 看护格里的。"""
    if not path.is_file():
        raise PreReviewError(f"同源对总表不存在：{path}")
    rows = []
    for ln in path.read_text(encoding="utf-8").splitlines():
        s = ln.strip()
        if not s.startswith("|") or set(s) <= set("|- "):
            continue
        cells = re.split(r"\s\|\s", s.strip("|").strip())
        if len(cells) < 2 or cells[0].strip() in ("两侧",):
            continue
        rows.append(
            {
                "label": cells[0].strip()[:70],
                "sides": _path_tokens(cells[0]),
                "guard": _path_tokens(" ".join(cells[1:])),
            }
        )
    return rows


_TOKEN = re.compile(r"`([^`\s]+)`")
# 总表里的文件写法：带扩展名的路径（含 pyproject.toml / requirements.txt / .mjs 等），或「目录/模块.符号」
# （如 engine/changeplan.MAX_INSTRUCTION_CHARS → 按模块 engine/changeplan 匹配任意扩展名的源文件）
_EXTS = "py|pyi|ts|tsx|js|mjs|cjs|rs|json|yaml|yml|md|toml|txt|cfg|ini|css|html|ps1|sh|lock|R|r"
_PATHISH = re.compile(rf"^[\w./@\-]+\.(?:{_EXTS})$")
_MODULE_QUALIFIED = re.compile(r"^((?:[\w@\-]+/)+[\w\-]+)\.[A-Za-z_]\w*$")


def _path_tokens(cell: str) -> list[str]:
    """反引号里的文件写法统一成可匹配的 token：路径原样；「目录/模块.符号」记成 ``模块路径.*``（任意扩展名）。"""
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


def _token_hits(token: str, path: str) -> bool:
    if token.endswith(".*"):
        stem = token[:-2]
        base = path.rsplit(".", 1)[0] if "." in path.rsplit("/", 1)[-1] else path
        return base == stem or base.endswith("/" + stem)
    return path == token or path.endswith("/" + token)


def match_pairs(pairs: list[dict], paths: list[str]) -> list[dict]:
    out = []
    for p in pairs:
        side = [t for t in p["sides"] if any(_token_hits(t, x) for x in paths)]
        guard = [t for t in p["guard"] if any(_token_hits(t, x) for x in paths)]
        if side or guard:
            out.append(
                {
                    "label": p["label"],
                    "changed_sides": side,
                    "changed_guards": guard,
                    "sides": p["sides"],
                    "guard": p["guard"],
                }
            )
    return out


# --------------------------------------------------------------------------- 路由


def load_routes(path: Path) -> dict:
    try:
        routes = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise PreReviewError(f"读不了路由 {path}：{e}") from None
    for need in ("risks", "code_exts", "test_path_re", "doc_path_re", "consumer_exts"):
        if need not in routes:
            raise PreReviewError(f"路由缺 {need}")
    return routes


def _any(rxs: list[str], text: str) -> bool:
    return any(re.search(r, text) for r in rxs)


def classify(
    files: list[dict],
    symbols: list[dict],
    consumers: dict[tuple[str, str], dict],
    pairs_hit: list[dict],
    routes: dict,
) -> dict[str, list[dict]]:
    """风险 id → 命中信号。信号 `{kind, file, line?, text?}`；没有信号的风险不出现。"""
    exts = set(routes["code_exts"])
    sig: dict[str, list[dict]] = {}

    def hit(rid: str, kind: str, file: str, line: int | None = None, text: str = "") -> None:
        sig.setdefault(rid, []).append(
            {"kind": kind, "file": file, "line": line, "text": text.strip()[:140]}
        )

    for f in files:
        paths = [f["path"]] + ([f["old_path"]] if f["old_path"] else [])
        is_test = any(_any(routes["test_path_re"], p) for p in paths)
        is_doc = any(_any(routes["doc_path_re"], p) for p in paths)
        if is_test:
            if "T" in routes["risks"]:
                hit("T", "tests", f["path"], text=f"{f['status']} 测试文件")
            continue  # 测试文件只触发 T：里面的 await / 默认值不是产品行为
        if is_doc:
            continue
        is_code = any(Path(p).suffix in exts for p in paths)
        for rid, r in routes["risks"].items():
            for p in paths:
                if _any(r.get("path_re", []), p):
                    hit(rid, "path", f["path"], text=p)
                    break
            if not is_code:
                continue
            lines = list(f["added"])
            if r.get("content_scope") == "both":
                lines += f["removed"]
            for no, text in lines:
                if _any(r.get("content_re", []), text):
                    hit(rid, "content", f["path"], no, text)
    for p in pairs_hit:
        if p["changed_sides"] or p["changed_guards"]:
            hit("M", "pair", ", ".join(p["changed_sides"] + p["changed_guards"]), text=p["label"])
    for s in symbols:
        c = consumers.get((s["name"], s["file"]))
        if s["kind"] in ("def-changed", "module") and c and c["count"]:
            hit(
                "M",
                "consumer",
                s["file"],
                s["line"],
                f"{s['name']} 另有 {c['count']} 处引用不在本次 diff 里",
            )
    return {rid: v for rid, v in sig.items() if rid in routes["risks"]}


# --------------------------------------------------------------------------- prepare


def _digest(*parts: str) -> str:
    h = hashlib.sha256()
    for p in parts:
        h.update(p.encode("utf-8", "replace"))
        h.update(b"\0")
    return h.hexdigest()[:12]


def build_packet(
    repo: Path, base: str, head: str, routes_path: Path, pairs_path: Path, lessons_dir: Path
) -> dict:
    repo = repo_root(repo)
    base_sha = resolve(repo, base, "base")
    head_sha = resolve(repo, head, "head")
    try:
        mb = git(repo, "merge-base", base_sha, head_sha).strip()
    except PreReviewError:
        raise PreReviewError(f"base {base} 与 head {head} 没有共同祖先，无法算 diff") from None
    patch = git(
        repo,
        "diff",
        "--no-ext-diff",
        "--no-color",
        "-U0",
        "-M",
        "--src-prefix=a/",
        "--dst-prefix=b/",
        mb,
        head_sha,
    )
    files = parse_patch(patch)
    if not files:
        raise PreReviewError(f"{base}...{head} 没有任何改动（空 diff）：没有东西可自查，不报通过")

    routes = load_routes(routes_path)
    try:
        patterns = {p.id: p for p in L.load_patterns(lessons_dir)}
    except L.LessonsError as e:
        raise PreReviewError(f"读不了错题本普适模式：{e}") from None
    for rid, r in routes["risks"].items():
        for pid in r["patterns"]:
            if pid not in patterns:
                raise PreReviewError(
                    f"路由 {rid} 点名了 {pid}，但 patterns.md 里没有这一条（路由与错题本漂了）"
                )

    changed = {f["path"] for f in files} | {f["old_path"] for f in files if f["old_path"]}
    symbols = extract_symbols(files, routes)
    consumers: dict[tuple[str, str], dict] = {}
    for s in symbols[: routes["symbol_cap"]]:
        consumers[(s["name"], s["file"])] = find_consumers(repo, head_sha, s, changed, routes)
    pairs_hit = match_pairs(load_pairs(pairs_path), sorted(changed))
    signals = classify(files, symbols, consumers, pairs_hit, routes)

    risks = []
    for rid, r in routes["risks"].items():
        if rid not in signals:
            continue
        sg = signals[rid]
        risks.append(
            {
                "id": rid,
                "name": r["name"],
                "score": len(sg),
                "signals": sg[:SIGNAL_CAP],
                "signal_total": len(sg),
                "patterns": [
                    {"id": pid, "rule": patterns[pid].rule, "check": patterns[pid].check}
                    for pid in r["patterns"]
                ],
                "prove": r["prove"],
                "verify": r["verify"],
            }
        )
    checks = [{"check_id": r["id"], "question": r["prove"], "verify": r["verify"]} for r in risks]
    return {
        "schema_version": SCHEMA_VERSION,
        "repo": str(repo),
        "base_ref": base,
        "head_ref": head,
        "base_sha": base_sha,
        "head_sha": head_sha,
        "merge_base": mb,
        "diff_digest": _digest(patch),
        "route_revision": _digest(routes_path.read_text(encoding="utf-8")),
        "patterns_revision": _digest(*(f"{p.id}{p.rule}{p.check}" for p in patterns.values())),
        "focus_patterns": routes.get("focus_patterns", 5),
        "files": [
            {
                "path": f["path"],
                "old_path": f["old_path"],
                "status": f["status"],
                "added": len(f["added"]),
                "removed": len(f["removed"]),
                "binary": f["binary"],
            }
            for f in files
        ],
        "symbols": [{**s, "consumers": consumers.get((s["name"], s["file"]))} for s in symbols],
        "pairs": pairs_hit,
        "risks": risks,
        "checks": checks,
    }


def focus_patterns(packet: dict) -> tuple[list[dict], list[dict]]:
    """M-xx 展示：按所属风险的命中信号数排序取前 N 条重点，其余折叠（不删）。"""
    seen: dict[str, dict] = {}
    for r in sorted(packet["risks"], key=lambda r: -r["score"]):
        for p in r["patterns"]:
            seen.setdefault(p["id"], {**p, "risks": []})["risks"].append(r["id"])
    ordered = list(seen.values())
    n = packet["focus_patterns"]
    return ordered[:n], ordered[n:]


def render_md(packet: dict) -> str:
    out = [
        "# 评审前自查包",
        "",
        f"- base `{packet['base_sha'][:12]}`（{packet['base_ref']}）· head `{packet['head_sha'][:12]}`（{packet['head_ref']}）"
        f" · merge-base `{packet['merge_base'][:12]}`",
        f"- 改动 {len(packet['files'])} 个文件；路由版本 {packet['route_revision']}，错题本版本 {packet['patterns_revision']}",
        "- 提交变了，这份包与回答都作废，要重新 `prepare`。回答写 `findings.json`，用 `verify` 核对。",
        "",
    ]
    if not packet["risks"]:
        out += [
            "## 没有命中任何风险类",
            "",
            "这次 diff 没有触到五类风险的路径或内容信号；`verify` 在 SHA 未变时直接通过。",
            "",
        ]
    focus, rest = focus_patterns(packet)
    if packet["risks"]:
        out += ["## 重点错题（M-xx）", ""]
        out += [
            f"- **{p['id']}** {p['rule']} ——自查：{p['check']}（来自 {'/'.join(p['risks'])}）"
            for p in focus
        ]
        if rest:
            out += [
                "",
                "折叠（同样命中，需要时看 patterns.md）："
                + "；".join(f"{p['id']} {p['rule']}" for p in rest),
            ]
        out.append("")
    for r in packet["risks"]:
        out += [
            f"## {r['id']} {r['name']}",
            "",
            f"**要你证明的事**：{r['prove']}",
            "",
            f"**建议的验证**：{r['verify']}",
            "",
        ]
        out.append(f"命中依据（{r['signal_total']} 条，列前 8）：")
        for s in r["signals"][:8]:
            where = f"{s['file']}:{s['line']}" if s["line"] else s["file"]
            out.append(f"- [{s['kind']}] {where} {s['text']}".rstrip())
        out.append("")
        out.append(f'回答时用 `check_id: "{r["id"]}"`。')
        out.append("")
    if packet["pairs"]:
        out += ["## 命中的严格同源对（先开 docs/rules/repo/same-origin-pairs.md 对应行）", ""]
        for p in packet["pairs"]:
            tag = "改到的一侧" if p["changed_sides"] else "改到的看护"
            out.append(
                f"- {p['label']} —— {tag}：{', '.join(p['changed_sides'] or p['changed_guards'])}；两侧：{', '.join(p['sides'])}；看护：{', '.join(p['guard'])}"
            )
        out.append("")
    cons = [s for s in packet["symbols"] if s["consumers"] and s["consumers"]["count"]]
    if cons:
        out += ["## 改动符号的消费点（diff 之外的引用，git grep -w）", ""]
        for s in cons:
            c = s["consumers"]
            out.append(f"- `{s['name']}`（{s['kind']}，{s['file']}）共 {c['count']} 处：")
            out += [f"  - {h['path']}:{h['line']} {h['text']}" for h in c["shown"]]
            if c["count"] > len(c["shown"]):
                out.append(
                    f"  - …另 {c['count'] - len(c['shown'])} 处见 packet.json 之外自行 git grep"
                )
        out.append("")
    out += ["## 改动文件", ""]
    for f in packet["files"]:
        name = f"{f['old_path']} -> {f['path']}" if f["old_path"] else f["path"]
        out.append(f"- {f['status']} {name}（+{f['added']} -{f['removed']}）")
    return "\n".join(out) + "\n"


def cmd_prepare(args: argparse.Namespace) -> int:
    packet = build_packet(
        Path(args.repo),
        args.base,
        args.head,
        Path(args.routes),
        Path(args.pairs),
        Path(args.lessons_dir),
    )
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "packet.json").write_text(
        json.dumps(packet, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (out / "packet.md").write_text(render_md(packet), encoding="utf-8")
    ids = ",".join(r["id"] for r in packet["risks"]) or "无"
    print(f"已写 {out}/packet.json 与 packet.md：命中风险 {ids}；head {packet['head_sha'][:12]}")
    return 0


# --------------------------------------------------------------------------- verify


def _load_json(path: Path, what: str):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except OSError as e:
        raise PreReviewError(f"读不了{what} {path}：{e}") from None
    except ValueError as e:
        raise PreReviewError(f"{what} {path} 不是合法 JSON：{e}") from None


def _evidence_ok(ev) -> bool:
    if not isinstance(ev, dict):
        return False
    for k in ("tests", "command", "counterexample"):
        v = ev.get(k)
        if (isinstance(v, str) and v.strip()) or (
            isinstance(v, list) and any(isinstance(x, str) and x.strip() for x in v)
        ):
            return True
    return False


def verify_problems(packet: dict, response: dict, repo: Path) -> list[str]:
    problems: list[str] = []
    cur = resolve(repo, "HEAD", "HEAD")
    if packet.get("head_sha") != cur:
        problems.append(
            f"packet 的 head {str(packet.get('head_sha'))[:12]} 已不是当前 HEAD {cur[:12]}：证据只对应旧提交，重新 prepare 后再答"
        )
    if "packet_head" in response and response["packet_head"] != packet.get("head_sha"):
        problems.append(
            "findings.json 的 packet_head 与 packet.json 的 head_sha 不一致（回答的不是这份包）"
        )
    findings = response.get("findings")
    if not isinstance(findings, list):
        raise PreReviewError("findings.json 须有 findings 数组")
    required = [c["check_id"] for c in packet.get("checks", [])]
    by_id: dict[str, dict] = {}
    for f in findings:
        cid = f.get("check_id") if isinstance(f, dict) else None
        if cid not in required:
            problems.append(f"未知的 check_id {cid!r}（packet 里只有 {required or '无'}）")
        elif cid in by_id:
            problems.append(f"{cid}: 重复回答")
        else:
            by_id[cid] = f
    for cid in required:
        f = by_id.get(cid)
        if f is None:
            problems.append(f"{cid}: 缺结论")
            continue
        st = f.get("status")
        if st not in STATUSES:
            problems.append(f"{cid}: status 须是 {STATUSES} 之一，得到 {st!r}")
        elif st == "verified" and not _evidence_ok(f.get("evidence")):
            problems.append(
                f"{cid}: verified 须带 evidence（tests / command / counterexample 至少一项非空）"
            )
        elif st == "not_applicable":
            reason = f.get("reason")
            if not isinstance(reason, str) or len(reason.strip()) < MIN_REASON_CHARS:
                problems.append(f"{cid}: not_applicable 须写具体理由（至少 {MIN_REASON_CHARS} 字）")
        elif st == "problem_open":
            problems.append(f"{cid}: 发现了问题还没修（problem_open）")
        elif st == "problem_fixed":
            problems += _fix_problems(cid, f, packet, repo)
    return problems


def _fix_problems(cid: str, f: dict, packet: dict, repo: Path) -> list[str]:
    fix = f.get("fix_commit")
    if not isinstance(fix, str) or not fix.strip():
        return [f"{cid}: problem_fixed 须写 fix_commit"]
    try:
        sha = resolve(repo, fix, "fix_commit")
        in_range = git(repo, "rev-list", f"{packet['base_sha']}..{packet['head_sha']}").split()
    except PreReviewError as e:
        return [f"{cid}: {e}"]
    if sha not in in_range:
        return [f"{cid}: fix_commit {fix} 不在 base..head 的提交里（修复要进这次评审的范围）"]
    if not _evidence_ok(f.get("evidence")):
        return [f"{cid}: problem_fixed 须带复现 / 回归用例的 evidence"]
    return []


def cmd_verify(args: argparse.Namespace) -> int:
    packet = _load_json(Path(args.packet), "packet")
    response = _load_json(Path(args.response), "findings")
    if (
        not isinstance(packet, dict)
        or packet.get("schema_version") != SCHEMA_VERSION
        or "head_sha" not in packet
    ):
        raise PreReviewError("packet 不是本脚本 prepare 写出的（schema_version / head_sha 缺失）")
    if not isinstance(response, dict):
        raise PreReviewError("findings.json 顶层须是对象")
    repo = repo_root(Path(args.repo or packet.get("repo") or "."))
    problems = verify_problems(packet, response, repo)
    if problems:
        print("自查核对未通过：", file=sys.stderr)
        for p in problems:
            print(f"- {p}", file=sys.stderr)
        return 1
    print(f"自查核对通过：{len(packet['checks'])} 项，head {packet['head_sha'][:12]}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    pp = sub.add_parser("prepare", help="从 diff 生成自查包")
    pp.add_argument("--base", required=True)
    pp.add_argument("--head", default="HEAD")
    pp.add_argument("--out", required=True)
    pp.add_argument("--repo", default=".", help="被评审的仓库（默认当前目录）")
    pp.add_argument("--routes", default=str(ROUTES))
    pp.add_argument("--pairs", default=str(PAIRS))
    pp.add_argument("--lessons-dir", default=str(L.LESSONS))
    pv = sub.add_parser("verify", help="核对作者的自查回答")
    pv.add_argument("--packet", required=True)
    pv.add_argument("--response", required=True)
    pv.add_argument("--repo", default=None, help="默认用 packet 里记的仓库")
    args = ap.parse_args(argv)
    try:
        return cmd_prepare(args) if args.cmd == "prepare" else cmd_verify(args)
    except PreReviewError as e:
        print(f"输入有问题：{e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
