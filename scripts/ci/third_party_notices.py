#!/usr/bin/env python3
"""第三方许可声明：生成 `THIRD_PARTY_NOTICES.txt`，并做 copyleft 许可证门禁（issue #182，B3）。

**单一事实来源是各包管理器自己的元数据，不手写几百条依赖许可证**：

| 段 | 闭包的来源 | 许可证的来源 |
|---|---|---|
| Python（冻结的 Flask 父进程） | `requirements.txt` 的直接依赖，经已安装发行版的 `Requires-Dist` 递归展开 | `importlib.metadata`：`License-Expression` / `License` / classifiers + dist-info 里的许可证文件 |
| Python（内置渲染 runtime） | `packaging/runtime-lock.json`（三个目标的并集） | 有 `--runtime-site`（构建出来的 runtime 的 site-packages）就读 dist-info；否则读 `packaging/third_party_overrides.json` 里写明出处的表 |
| Rust | `src-tauri` 与 `workerd` 各跑一次 `cargo metadata --locked` | crate 的 `license` / `license_file` 字段 + crate 目录里的 LICENSE / COPYING / NOTICE |
| 前端 | `pnpm licenses list --prod --json`（闭包以 `web/pnpm-lock.yaml` 为准） | 包的 `license` 字段 + 包目录里的许可证文件 |
| 原生库与随包资产 | `packaging/third_party_overrides.json` 的 `native_libraries`（没有元数据，手工清单，写明承载它的包与源码地址） | 同上 |
| 随源码内联的素材 | 仓库根 `THIRD_PARTY_NOTICES.md`（原文并入）与 `src/tavotto/profiles/palettes_copyleft.json` 的 `sources` | 同上 |

门禁（`--check`）的规则：GPL / AGPL / LGPL 只允许出现在两处——
1. `palettes_copyleft.json` 这一份随包的 GPL 色板数据（ADR 0210 §三；从它的 `sources` 读出来，不手抄）；
2. `packaging/third_party_overrides.json` 的 `copyleft_review`（**待维护者确认**的显式清单；每条要写包名、版本、层级、许可证、理由）。
SPDX 表达式按语义判：`MIT OR … OR LGPL-2.1-or-later` 有宽松分支可选就不算 copyleft；`AND` 任一支是就算。
清单里的条目不再出现时也判红（清单不许比事实长）。项目自己（AGPL-3.0-only 的 `tavotto-desktop` / `tavotto-workerd`）不算依赖。

    python scripts/ci/third_party_notices.py --generate build/THIRD_PARTY_NOTICES.txt [--strict] [--runtime-site DIR]
    python scripts/ci/third_party_notices.py --check
    python scripts/ci/third_party_notices.py --selftest

`--strict`（发行构建）：任何闭包解析不全（锁里的包没装 / 没有 license 字段 / 没有 cargo / 没有 node_modules）一律失败，
不产出缺一段的声明。`--check` 不要求 runtime 构建在场，但要求能解析 Rust / 前端 / 冻结 Python 三段。

退出码：0 通过；1 门禁红或解析失败；2 用法错。
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata as md
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]
OVERRIDES = ROOT / "packaging" / "third_party_overrides.json"
RUNTIME_LOCK = ROOT / "packaging" / "runtime-lock.json"
REQUIREMENTS = ROOT / "requirements.txt"
INLINE_NOTICES = ROOT / "THIRD_PARTY_NOTICES.md"
COPYLEFT_PALETTES = ROOT / "src" / "tavotto" / "profiles" / "palettes_copyleft.json"
RUST_CRATES = ("src-tauri", "workerd")
#: 项目自己的 crate（不是依赖）
OWN_CRATES = {"tavotto-desktop", "tavotto-workerd"}
#: 项目自己的 Python 发行版
OWN_DISTS = {"tavotto"}

LICENSE_FILE_RE = re.compile(r"^(licen[sc]e|copying|notice|copyright|unlicense)([-_.].*)?$", re.I)
MPL_RE = re.compile(r"\bMPL\b|mozilla public", re.I)
SECTIONS = ("python", "python_runtime", "rust", "frontend", "native", "assets")
SECTION_TITLES = {
    "python": "1. Python packages bundled in the desktop sidecar (frozen with PyInstaller)",
    "python_runtime": "2. Python packages in the built-in rendering runtime (runtime/, locked by packaging/runtime-lock.json)",
    "rust": "3. Rust crates (desktop shell src-tauri and the workerd supervisor)",
    "frontend": "4. Front-end runtime npm packages (bundled into the web UI)",
    "native": "5. Native libraries and bundled assets without package metadata",
    "assets": "6. Inline assets and GPL-licensed data shipped with the source",
}


# ---------------------------------------------------------------------------
# SPDX 表达式：只回答一个问题——这个表达式能不能在不接受 copyleft 的前提下满足
# ---------------------------------------------------------------------------
_COPYLEFT_ATOM = re.compile(
    r"(?<![a-z])(a|l)?gpl(?:v\d|(?![a-z]))|general public licen[sc]e|affero", re.I
)
_SPDX_SHAPE = re.compile(r"^[\w.+()\- ]+$")
_TOKEN = re.compile(r"\(|\)|[^\s()]+")


def atom_is_copyleft(atom: str) -> bool:
    """单个许可证名：GPL / LGPL / AGPL（含「GNU General Public License」「Affero」这类自然语言写法）。"""
    return bool(_COPYLEFT_ATOM.search(atom))


def expression_is_copyleft(expr: str) -> bool:
    """`OR` 有一支非 copyleft 就不算（接收者可选宽松那支）；`AND` 任一支是就算；`WITH` 只修饰左边。

    不是 SPDX 形状的自由文本（`GNU General Public License v3`）整体按单个许可证名判。
    """
    expr = (expr or "").strip()
    if not expr:
        return False
    if not _SPDX_SHAPE.match(expr):
        return atom_is_copyleft(expr)
    tokens = _TOKEN.findall(expr)
    pos = 0

    def parse_or() -> bool:
        nonlocal pos
        vals = [parse_and()]
        while pos < len(tokens) and tokens[pos].upper() == "OR":
            pos += 1
            vals.append(parse_and())
        return all(vals)  # 全部分支都是 copyleft 才算

    def parse_and() -> bool:
        nonlocal pos
        vals = [parse_atom()]
        while pos < len(tokens) and tokens[pos].upper() == "AND":
            pos += 1
            vals.append(parse_atom())
        return any(vals)

    def parse_atom() -> bool:
        nonlocal pos
        if pos >= len(tokens):
            return False
        tok = tokens[pos]
        pos += 1
        if tok == "(":
            val = parse_or()
            if pos < len(tokens) and tokens[pos] == ")":
                pos += 1
            return val
        val = atom_is_copyleft(tok)
        if pos < len(tokens) and tokens[pos].upper() == "WITH":
            pos += 2  # 例外条款不改变 copyleft 与否
        return val

    try:
        val = parse_or()
    except IndexError:
        return atom_is_copyleft(expr)
    if pos != len(tokens):  # 相邻的两个「许可证名」：不是 SPDX 表达式，是自由文本
        return atom_is_copyleft(expr)
    return val


# ---------------------------------------------------------------------------
# 条目
# ---------------------------------------------------------------------------
class Entry(dict):
    """section / name / version / license / url / source_url（MPL 要的源码位置）/ texts[(文件名, 正文)] / note"""


def _read_text(path: Path, limit: int = 200_000) -> str:
    data = path.read_bytes()[:limit]
    return data.decode("utf-8", errors="replace").replace("\r\n", "\n").strip("\n")


def _license_files(directory: Path, *, depth: int = 1) -> list[Path]:
    """目录顶层（和 `licenses/`、`LICENSES/` 一层）的许可证 / NOTICE 文件。"""
    found: list[Path] = []
    if not directory.is_dir():
        return found
    for p in sorted(directory.iterdir()):
        if p.is_file() and LICENSE_FILE_RE.match(
            p.stem if p.suffix.lower() in (".txt", ".md", ".rst") else p.name
        ):
            found.append(p)
        elif (
            p.is_dir()
            and p.name.lower() in ("licenses", "license", "licences", "legal")
            and depth > 0
        ):
            found.extend(_license_files(p, depth=depth - 1))
    return found


def _mpl_source(entry: Entry) -> None:
    if MPL_RE.search(entry["license"]):
        src = entry.get("source_url") or entry.get("url") or ""
        entry["mpl"] = True
        entry["source_url"] = src


# ---- Python ---------------------------------------------------------------
def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _py_license(meta) -> str:
    expr = (meta.get("License-Expression") or "").strip()
    if expr:
        return expr
    lic = (meta.get("License") or "").strip()
    if lic and "\n" not in lic and len(lic) <= 120 and lic.upper() != "UNKNOWN":
        return lic
    cls = [
        c.split("::")[-1].strip()
        for c in meta.get_all("Classifier") or []
        if c.startswith("License ::") and "OSI Approved" not in c.split("::")[-1]
    ]
    cls = [c for c in cls if c]
    return " AND ".join(cls)  # 保守：多个分类器当作都适用，是 copyleft 就要有人看


def _py_url(meta) -> str:
    urls: dict[str, str] = {}
    for item in meta.get_all("Project-URL") or []:
        label, _, url = item.partition(",")
        urls[label.strip().lower()] = url.strip()
    for key in ("source", "source code", "repository", "code", "github", "homepage", "home"):
        if key in urls:
            return urls[key]
    return (meta.get("Home-page") or next(iter(urls.values()), "")).strip()


def _dist_entry(dist, section: str, dist_dir: Path | None = None) -> Entry:
    meta = dist.metadata
    name, version = meta["Name"], meta["Version"]
    lic = _py_license(meta)
    texts: list[tuple[str, str]] = []
    if dist_dir is not None:
        files = _license_files(dist_dir)
        # dist-info 里 licenses/ 子目录
        texts = [(p.name, _read_text(p)) for p in files]
    else:
        for f in dist.files or []:
            parts = f.parts
            low = f.name
            in_info = len(parts) >= 2 and parts[0].endswith(".dist-info")
            if in_info and (
                len(parts) == 2 or parts[1].lower() in ("licenses", "license", "licences")
            ):
                if (
                    LICENSE_FILE_RE.match(Path(low).stem)
                    or LICENSE_FILE_RE.match(low)
                    or len(parts) > 2
                ):
                    try:
                        texts.append((low, _read_text(Path(dist.locate_file(f)))))
                    except OSError:
                        pass
    e = Entry(
        section=section,
        name=name,
        version=version,
        license=lic or "(no license metadata)",
        url=_py_url(meta),
        texts=texts,
    )
    _mpl_source(e)
    if e.get("mpl") and not e["source_url"]:
        e["source_url"] = f"https://pypi.org/project/{name}/{version}/"
    return e


def _requirement_names(path: Path) -> list[str]:
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        m = re.match(r"[A-Za-z0-9_.\-]+", line)
        if m:
            out.append(m.group(0))
    return out


def python_closure(
    requirements: Path = REQUIREMENTS, strict: bool = False
) -> tuple[list[Entry], list[str]]:
    """已安装环境里 requirements.txt 直接依赖的传递闭包。返回 (条目, 解析不到的名字)。"""
    from packaging.requirements import Requirement  # 冻结闭包本身就装了 packaging

    unresolved: list[str] = []
    seen: dict[str, Entry] = {}
    queue = [(n, True) for n in _requirement_names(requirements)]
    while queue:
        name, is_root = queue.pop()
        key = _norm(name)
        if key in seen or key in OWN_DISTS:
            continue
        try:
            dist = md.distribution(name)
        except md.PackageNotFoundError:
            unresolved.append(name + ("" if is_root else "  (transitive)"))
            continue
        seen[key] = _dist_entry(dist, "python")
        for req_s in dist.requires or []:
            req = Requirement(req_s)
            if req.marker is not None and not req.marker.evaluate({"extra": ""}):
                continue  # 带 extra 的、或本平台 / 本 Python 版本用不到的
            queue.append((req.name, False))
    return sorted(seen.values(), key=lambda e: _norm(e["name"])), unresolved


def runtime_closure(
    lock_path: Path, overrides: dict, runtime_site: Path | None
) -> tuple[list[Entry], list[str]]:
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    pins: dict[str, str] = {}
    for target in lock["targets"].values():
        for name, ver in target["packages"].items():
            pins.setdefault(_norm(name), (name, ver))  # type: ignore[assignment]
    table = {
        _norm(k): v
        for k, v in overrides.get("python_runtime_licenses", {}).items()
        if not k.startswith("_")
    }
    site_dists: dict[str, Path] = {}
    if runtime_site is not None and runtime_site.is_dir():
        for info in runtime_site.glob("*.dist-info"):
            pkg, _, _ver = info.name[: -len(".dist-info")].rpartition("-")
            site_dists[_norm(pkg)] = info
    out: list[Entry] = []
    unresolved: list[str] = []
    for key, (name, ver) in sorted(pins.items()):
        if key in site_dists:
            info = site_dists[key]
            dist = md.PathDistribution(info)
            e = _dist_entry(dist, "python_runtime", dist_dir=info)
            e["version"] = ver
            if not e["texts"]:
                e["note"] = "No license file in dist-info; see packaged runtime/licenses/."
            out.append(e)
        elif key in table:
            row = table[key]
            e = Entry(
                section="python_runtime",
                name=name,
                version=ver,
                license=row["license"],
                url=row.get("url", ""),
                texts=[],
                note="License text ships in the installer under runtime/licenses/"
                + _norm(name)
                + "/ (collected at build time).",
            )
            _mpl_source(e)
            out.append(e)
        else:
            unresolved.append(
                f"{name}=={ver}  (not in runtime site-packages and no entry in third_party_overrides.json python_runtime_licenses)"
            )
    return out, unresolved


# ---- Rust -----------------------------------------------------------------
def rust_closure(strict: bool = False, offline: bool = False) -> tuple[list[Entry], list[str]]:
    merged: dict[tuple[str, str], Entry] = {}
    problems: list[str] = []
    for crate in RUST_CRATES:
        cmd = ["cargo", "metadata", "--format-version", "1", "--locked"]
        if offline:
            cmd.append("--offline")
        try:
            res = subprocess.run(
                cmd,
                cwd=ROOT / crate,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=600,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            problems.append(f"{crate}: cannot run cargo ({exc})")
            continue
        if res.returncode != 0:
            problems.append(f"{crate}: cargo metadata failed: {res.stderr.strip()[-300:]}")
            continue
        meta = json.loads(res.stdout)
        nodes = {n["id"] for n in meta["resolve"]["nodes"]}
        for p in meta["packages"]:
            if p["id"] not in nodes or p["name"] in OWN_CRATES:
                continue
            key = (p["name"], p["version"])
            if key in merged:
                merged[key]["layers"].add(crate)
                continue
            lic = p.get("license") or ""
            texts: list[tuple[str, str]] = []
            pkg_dir = Path(p["manifest_path"]).parent
            if p.get("license_file"):
                lf = pkg_dir / p["license_file"]
                if lf.is_file():
                    texts.append((lf.name, _read_text(lf)))
            for f in _license_files(pkg_dir, depth=0):
                if not any(t[0] == f.name for t in texts):
                    texts.append((f.name, _read_text(f)))
            e = Entry(
                section="rust",
                name=p["name"],
                version=p["version"],
                license=lic
                or (
                    f"(see {p['license_file']})"
                    if p.get("license_file")
                    else "(no license metadata)"
                ),
                url=p.get("repository") or p.get("homepage") or "",
                texts=texts,
                layers={crate},
            )
            if not texts:
                e["note"] = (
                    "No license file in the published crate; terms are those of the SPDX identifier above."
                )
            if MPL_RE.search(e["license"]):
                e["mpl"] = True
                e["source_url"] = (
                    f"https://crates.io/crates/{p['name']}/{p['version']} (unmodified upstream; repository: {e['url'] or 'n/a'})"
                )
            merged[key] = e
    return sorted(merged.values(), key=lambda e: (e["name"], e["version"])), problems


# ---- 前端 -----------------------------------------------------------------
def frontend_closure() -> tuple[list[Entry], list[str]]:
    web = ROOT / "web"
    # Windows 上 npm / Corepack 装的是 `pnpm.cmd` 垫片：shell=False 直接起裸 `pnpm` 找不到它
    # （FileNotFoundError）。与前端构建脚本一样先 which 出完整路径（Codex #2814）。
    pnpm = shutil.which("pnpm")
    if pnpm is None:
        return [], ["web: pnpm not found on PATH"]
    try:
        res = subprocess.run(
            [pnpm, "licenses", "list", "--prod", "--json"],
            cwd=web,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=600,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return [], [f"web: cannot run pnpm ({exc})"]
    if res.returncode != 0:
        return [], [
            f"web: pnpm licenses failed (run pnpm install first): {res.stderr.strip()[-300:]}"
        ]
    data = json.loads(res.stdout)
    out: list[Entry] = []
    for lic, pkgs in data.items():
        for p in pkgs:
            for ver, path in zip(p["versions"], p["paths"], strict=False):
                texts = [(f.name, _read_text(f)) for f in _license_files(Path(path), depth=0)]
                e = Entry(
                    section="frontend",
                    name=p["name"],
                    version=ver,
                    # pnpm 把没有许可证元数据的包归到 "Unknown" 组：与 Python 一侧同一个哨兵，
                    # 交给下面的「缺元数据」门禁（Codex #2814）
                    license=lic
                    if lic.strip() and lic.strip() != "Unknown"
                    else "(no license metadata)",
                    url=p.get("homepage") or "",
                    texts=texts,
                )
                if not texts:
                    e["note"] = (
                        "No license file in the published package; terms are those of the SPDX identifier above."
                    )
                _mpl_source(e)
                out.append(e)
    out.sort(key=lambda e: (e["name"], e["version"]))
    return out, []


# ---- 手工清单 + 内联素材 ----------------------------------------------------
def load_overrides() -> dict:
    return json.loads(OVERRIDES.read_text(encoding="utf-8"))


def native_entries(overrides: dict) -> list[Entry]:
    out = []
    for row in overrides["native_libraries"]:
        e = Entry(
            section="native",
            name=row["name"],
            version=row.get("version", ""),
            license=row["license"],
            url=row.get("source_url", ""),
            texts=[],
            note=f"Shipped via: {row['carried_by']}. {row.get('reason', '')}".strip(),
        )
        _mpl_source(e)
        out.append(e)
    return out


def asset_entries() -> list[Entry]:
    out = []
    pal = json.loads(COPYLEFT_PALETTES.read_text(encoding="utf-8"))
    for key, src in pal["sources"].items():
        out.append(
            Entry(
                section="assets",
                name=src["name"],
                version="",
                license=src["license"],
                url=src.get("url", ""),
                texts=[],
                asset="palettes_copyleft.json",
                note=(
                    "Colour data in src/tavotto/profiles/palettes_copyleft.json; the one place GPL-licensed material "
                    "is allowed in this repository (ADR 0210 section 3). The closed-source Pro components never read it."
                ),
            )
        )
    return out


# ---------------------------------------------------------------------------
# 门禁
# ---------------------------------------------------------------------------
def copyleft_findings(entries: list[Entry]) -> list[Entry]:
    found = []
    for e in entries:
        if e.get("asset") == "palettes_copyleft.json":
            continue  # 唯一允许的位置
        if expression_is_copyleft(e["license"]):
            found.append(e)
    return found


def gate(entries: list[Entry], review: list[dict]) -> tuple[list[str], list[str]]:
    """返回 (失败, 已在待审清单里的说明)。"""
    errors: list[str] = []
    pending: list[str] = []
    found = copyleft_findings(entries)
    listed = {(r["section"], _norm(r["name"]), r.get("version", "")) for r in review}
    hit: set[tuple[str, str, str]] = set()
    for e in found:
        k = (e["section"], _norm(e["name"]), e["version"])
        if k in listed:
            hit.add(k)
            pending.append(
                f"{e['section']}: {e['name']} {e['version']} ({e['license']}) — pending maintainer review"
            )
        else:
            errors.append(
                f"copyleft licence outside the allowlist: {e['section']}: {e['name']} {e['version']} ({e['license']}). "
                "GPL/AGPL/LGPL are only allowed in palettes_copyleft.json or in packaging/third_party_overrides.json copyleft_review."
            )
    for r in review:
        for field in ("section", "name", "version", "license", "layer", "reason"):
            if not r.get(field):
                errors.append(f"copyleft_review entry {r.get('name')!r} lacks '{field}'")
        k = (r["section"], _norm(r["name"]), r.get("version", ""))
        if k not in hit:
            errors.append(
                f"stale copyleft_review entry (no longer in the closure): {r['section']}: {r['name']} {r.get('version', '')}"
            )
    return errors, pending


# ---------------------------------------------------------------------------
# 渲染
# ---------------------------------------------------------------------------
def render(entries: list[Entry]) -> str:
    texts: dict[str, tuple[int, str]] = {}  # sha -> (序号, 正文)
    order: list[str] = []

    def tid(body: str) -> int:
        h = hashlib.sha256(body.encode("utf-8")).hexdigest()
        if h not in texts:
            texts[h] = (len(texts) + 1, body)
            order.append(h)
        return texts[h][0]

    lines = [
        "Tavotto — Third-party notices",
        "=" * 30,
        "",
        "Tavotto itself is licensed under AGPL-3.0-only (see LICENSE next to this file).",
        "This file lists the third-party software shipped inside the installer, grouped by where it comes from,",
        "with each component's licence and, for MPL-2.0 components, where the Source Code Form can be obtained.",
        "It is generated from package-manager metadata (scripts/ci/third_party_notices.py); do not edit it by hand.",
        'Licence texts are collected once at the end of the file ("[T123]" refers to them).',
        "",
        "Contents",
    ]
    by_section = {s: [e for e in entries if e["section"] == s] for s in SECTIONS}
    for s in SECTIONS:
        lines.append(f"  {SECTION_TITLES[s]}  [{len(by_section[s])}]")
    mpl = [e for e in entries if e.get("mpl")]
    lines += [
        "",
        "MPL-2.0 components",
        "------------------",
        "The following components are licensed under the Mozilla Public License 2.0 and are distributed here in",
        "unmodified form. Their Source Code Form is available at the addresses below (MPL-2.0 section 3.2).",
        "",
    ]
    for e in mpl:
        lines.append(f"  - {e['name']} {e['version']} ({e['license']}): {e['source_url'] or 'n/a'}")
    if not mpl:
        lines.append("  (none)")
    lines.append("")
    for s in SECTIONS:
        lines += ["", "=" * 78, SECTION_TITLES[s], "=" * 78, ""]
        if s == "assets":
            lines += _inline_assets_block()
        for e in by_section[s]:
            lines.append(f"{e['name']} {e['version']}".rstrip())
            lines.append(f"  License: {e['license']}")
            if e.get("url"):
                lines.append(f"  Source: {e['url']}")
            if e.get("mpl"):
                lines.append(f"  MPL-2.0 Source Code Form: {e['source_url']}")
            if e.get("layers") and len(e["layers"]) == 1:
                lines.append(f"  Used by: {next(iter(e['layers']))}")
            if e.get("note"):
                lines.append(f"  Note: {e['note']}")
            if e["texts"]:
                refs = ", ".join(f"[T{tid(body)}] {fname}" for fname, body in e["texts"])
                lines.append(f"  License text: {refs}")
            lines.append("")
    lines += ["", "=" * 78, "License texts", "=" * 78, ""]
    for h in order:
        n, body = texts[h]
        lines += [f"[T{n}]", "-" * 6, body, ""]
    return "\n".join(lines).rstrip() + "\n"


def _inline_assets_block() -> list[str]:
    """仓库根 THIRD_PARTY_NOTICES.md（内联素材：图标、vecops、wasmtime、配色）原文并入。"""
    if not INLINE_NOTICES.is_file():
        return []
    return [
        "[Inline assets — verbatim copy of THIRD_PARTY_NOTICES.md in the source repository]",
        "",
        _read_text(INLINE_NOTICES, 400_000),
        "",
        "-" * 78,
        "",
    ]


# ---------------------------------------------------------------------------
def collect(
    *, strict: bool, runtime_site: Path | None, offline: bool
) -> tuple[list[Entry], list[str], list[str]]:
    """返回 (条目, 严重问题, 提示)。严重问题 = 某段闭包没解析出来。"""
    overrides = load_overrides()
    problems: list[str] = []
    notes: list[str] = []
    entries: list[Entry] = []

    py, unresolved = python_closure(strict=strict)
    entries += py
    roots_missing = [u for u in unresolved if "transitive" not in u]
    problems += [f"python: requirement not installed: {u}" for u in roots_missing]
    notes += [
        f"python: not installed here (not installed in this environment): {u}"
        for u in unresolved
        if "transitive" in u
    ]
    if strict:
        problems += [f"python: {u}" for u in unresolved if "transitive" in u]

    rt, rt_unres = runtime_closure(RUNTIME_LOCK, overrides, runtime_site)
    entries += rt
    problems += [f"python_runtime: {u}" for u in rt_unres]
    if strict and runtime_site is None:
        problems.append(
            "python_runtime: --strict needs --runtime-site (the built runtime's site-packages)"
        )

    rs, rs_prob = rust_closure(strict=strict, offline=offline)
    entries += rs
    problems += [f"rust: {p}" for p in rs_prob]
    fe, fe_prob = frontend_closure()
    entries += fe
    problems += [f"frontend: {p}" for p in fe_prob]
    entries += native_entries(overrides)
    entries += asset_entries()

    missing_lic = [e for e in entries if e["license"].startswith("(no license metadata)")]
    for e in missing_lic:
        problems.append(
            f"{e['section']}: {e['name']} {e['version']} has no licence metadata (add an override with a reason or fix upstream)"
        )
    return entries, problems, notes


def _carried_by_check(entries: list[Entry]) -> list[str]:
    """手工清单每条要有载体：carried_by 点名的包必须在闭包里（载体没了，条目就是过期的）。"""
    names = {
        _norm(e["name"])
        for e in entries
        if e["section"] in ("python", "python_runtime", "rust", "frontend")
    }
    errs = []
    for row in load_overrides()["native_libraries"]:
        for carrier in row.get("carrier_packages", []):
            if _norm(carrier) not in names:
                errs.append(
                    f"native_libraries entry {row['name']!r}: carrier package {carrier!r} is not in the closure (stale?)"
                )
    return errs


def selftest() -> int:
    ok = True

    def expect(cond: bool, msg: str) -> None:
        nonlocal ok
        if not cond:
            ok = False
            print("SELFTEST FAIL:", msg)

    expect(expression_is_copyleft("GPL-3.0-or-later"), "GPL atom")
    expect(expression_is_copyleft("LGPL-2.1-only"), "LGPL atom")
    expect(expression_is_copyleft("AGPL-3.0-only"), "AGPL atom")
    expect(expression_is_copyleft("GNU General Public License v3 (GPLv3)"), "free text GPL")
    expect(
        not expression_is_copyleft("MIT OR Apache-2.0 OR LGPL-2.1-or-later"),
        "permissive alternative",
    )
    expect(expression_is_copyleft("MIT AND GPL-2.0-only"), "AND with GPL")
    expect(not expression_is_copyleft("Apache-2.0 WITH LLVM-exception"), "exception")
    expect(
        not expression_is_copyleft("MPL-2.0"),
        "MPL is not copyleft for this gate (source offer only)",
    )
    expect(not expression_is_copyleft("BSD-3-Clause"), "BSD")
    expect(expression_is_copyleft("(MIT OR GPL-2.0) AND LGPL-3.0-only"), "nested")
    inject = [Entry(section="rust", name="evil", version="1.0.0", license="GPL-3.0-only", texts=[])]
    errs, _ = gate(inject, [])
    expect(len(errs) == 1, "injected GPL must fail the gate")
    errs, pending = gate(
        inject,
        [
            dict(
                section="rust",
                name="evil",
                version="1.0.0",
                license="GPL-3.0-only",
                layer="x",
                reason="y",
            )
        ],
    )
    expect(not errs and len(pending) == 1, "reviewed GPL passes and is listed")
    errs, _ = gate(
        [], [dict(section="rust", name="gone", version="1", license="GPL", layer="x", reason="y")]
    )
    expect(len(errs) == 1, "stale review entry fails")
    print("selftest:", "ok" if ok else "FAILED")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--generate", metavar="OUT", help="write the merged notices file")
    ap.add_argument("--check", action="store_true", help="copyleft gate")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument(
        "--strict", action="store_true", help="release build: any unresolved closure is an error"
    )
    ap.add_argument(
        "--runtime-site",
        type=Path,
        help="site-packages of the built runtime (runtime/Lib/site-packages …)",
    )
    ap.add_argument("--offline", action="store_true", help="pass --offline to cargo metadata")
    args = ap.parse_args(argv)
    if args.selftest:
        return selftest()
    if not (args.generate or args.check):
        ap.print_usage(sys.stderr)
        return 2

    entries, problems, notes = collect(
        strict=args.strict, runtime_site=args.runtime_site, offline=args.offline
    )
    problems += _carried_by_check(entries)
    review = load_overrides().get("copyleft_review", [])
    errors, pending = gate(entries, review)
    for n in notes:
        print("note:", n)
    for p in pending:
        print("pending review:", p)
    counts = {s: sum(1 for e in entries if e["section"] == s) for s in SECTIONS}
    print(
        "entries:",
        ", ".join(f"{s}={n}" for s, n in counts.items()),
        f"mpl={sum(1 for e in entries if e.get('mpl'))}",
    )
    bad = problems + errors
    if args.generate:
        # 发行构建里解析不全、或有未登记的 copyleft，都不产出声明
        if bad:
            for b in bad:
                print("error:", b, file=sys.stderr)
            return 1
        out = Path(args.generate)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(render(entries), encoding="utf-8", newline="\n")
        print(f"wrote {out} ({out.stat().st_size // 1024} KiB)")
        return 0
    for b in bad:
        print("error:", b, file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
