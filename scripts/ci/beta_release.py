#!/usr/bin/env python3
"""测试版（Tavotto Beta，ADR 0234 第三期）的版本号、更新清单与固定预发布。

    beta_release.py stamp --version 1.0.4-beta.57          # 把版本写进测试版叠加配置（只在 CI 的一次性 checkout 里）
    beta_release.py assemble --artifacts DIR --version V --sha SHA --out DIR   # 核齐三个平台、合成 latest.json
    beta_release.py publish --assets DIR --version V --sha SHA                 # 更新固定预发布

所有测试版挂在同一个预发布（`brand.BETA_RELEASE_TAG`）里：应用只认这一个地址，仓库的 Release 列表与
「最新版本」不受影响。发布顺序不能换：**先传带版本号的包，最后才换 latest.json**，换之前旧清单指着的包原样都在；
再删最旧的几版。比线上更旧（或相同）的版本不发——补跑一次旧 run 不能把测试者带回去。
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]

import make_updater_manifest as manifest  # noqa: E402
from tavotto.engine import brand  # noqa: E402

BETA_CONF = ROOT / "src-tauri" / "tauri.beta.conf.json"
VERSION_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)-beta\.(\d+)")
STEM = brand.DISPLAY_NAME_BETA.replace(" ", "-")
REPO = f"{brand.REPO_OWNER}/{brand.REPO_NAME}"
DELTA_RE = re.compile(
    rf"{re.escape(STEM)}_(?P<from>{VERSION_RE.pattern})_to_(?P<to>{VERSION_RE.pattern})"
    r"_(?P<platform>[a-z]+-[a-z0-9_]+)\.delta"
)
PLATFORMS = ["darwin-aarch64", "darwin-x86_64", "windows-x86_64"]
LATEST = "latest.json"
KEEP = 3


def version_key(version: str) -> tuple[int, ...]:
    m = VERSION_RE.fullmatch(version)
    if not m:
        raise SystemExit(f"测试版版本号应是 X.Y.Z-beta.N，收到 {version!r}")
    return tuple(int(x) for x in m.groups())


def installer_names(version: str) -> list[str]:
    return [
        f"{STEM}-{version}-macOS.dmg",
        f"{STEM}-{version}-macOS-Intel.dmg",
        f"{STEM}-{version}-Windows-Setup.exe",
    ]


def asset_version(name: str) -> str | None:
    """这个附件属于哪一版；认不出（latest.json、人手挂的东西）= None，清理时不碰。

    差异包的名字里有两个版本，属于**新**的那一版。
    """
    if d := DELTA_RE.fullmatch(name.removesuffix(".sig")):
        return d["to"]
    m = re.match(rf"{re.escape(STEM)}[-_]({VERSION_RE.pattern})[-_.]", name)
    return m.group(1) if m else None


def stamp(version: str, conf: Path = BETA_CONF) -> None:
    version_key(version)
    data = json.loads(conf.read_text(encoding="utf-8"))
    data["version"] = version
    conf.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def notes(version: str, sha: str) -> str:
    return f"Tavotto Beta {version} ({sha[:10]})"


def collect_deltas(artifacts: Path, version: str) -> tuple[dict, list[Path]]:
    """（清单的 `deltas`，要带上的文件）。一份都没有是正常的；有就必须签过名、签的就是这个文件名。"""
    deltas: dict[str, dict] = {}
    files: list[Path] = []
    for p in sorted(artifacts.rglob("*.delta")):
        m, sig = DELTA_RE.fullmatch(p.name), p.with_name(p.name + ".sig")
        if not m or m["to"] != version or m["from"] == version or m["platform"] not in PLATFORMS:
            raise SystemExit(f"认不出的差异包：{p.name}")
        if not sig.is_file():
            raise SystemExit(f"{p.name} 没有配套的 .sig")
        if manifest.signed_name(sig) != p.name:
            raise SystemExit(f"{p.name} 的签名不是给这个文件名的，客户端会拒收")
        deltas.setdefault(m["platform"], {})[m["from"]] = {
            "name": p.name,
            "signature": sig.read_text(encoding="utf-8").strip(),
        }
        files += [p, sig]
    return deltas, files


def assemble(artifacts: Path, version: str, sha: str, out: Path) -> dict:
    """三个平台的安装包、更新包、签名一个不少，且每个包自己就是这一版测试版，才写出清单。"""
    version_key(version)
    beta = brand.CHANNEL_BETA
    doc = manifest.build_manifest(
        artifacts,
        version,
        brand.BETA_RELEASE_TAG,
        brand.REPO_OWNER,
        brand.REPO_NAME,
        notes(version, sha),
        PLATFORMS,
        channel=beta,
    )
    manifest.check_packaged_versions(artifacts, version, beta)
    files = [p for pair in manifest.collect(artifacts, beta).values() for p in pair]
    deltas, delta_files = collect_deltas(artifacts, version)
    files += delta_files
    if deltas:
        doc["deltas"] = deltas
    for name in installer_names(version):
        hits = [p for p in artifacts.rglob(name) if p.is_file()]
        if len(hits) != 1:
            raise SystemExit(f"{name} 应恰好一个，实际 {len(hits)} 个")
        files += hits
    wrong = [p.name for p in files if asset_version(p.name) != version]
    if wrong:
        raise SystemExit(f"这些文件名里的版本不是 {version}：{', '.join(wrong)}")
    out.mkdir(parents=True, exist_ok=True)
    for p in files:
        shutil.copy2(p, out / p.name)
    (out / LATEST).write_text(
        json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return doc


def outdated(names: list[str], keep: int = KEEP) -> list[str]:
    """该删的旧附件：只留最近 `keep` 版；不认识的名字不删。"""
    known = {n: v for n in names if (v := asset_version(n))}
    recent = sorted(set(known.values()), key=version_key, reverse=True)[:keep]
    return sorted(n for n, v in known.items() if v not in recent)


def body(version: str, sha: str) -> str:
    commit = f"[{sha[:10]}]({brand.REPO_URL}/commit/{sha})"
    return (
        f"测试版可与正式版同时安装，互不影响。当前版本：{version}，源码：{commit}。\n\n"
        "The beta can be installed alongside the stable version without affecting it. "
        f"Current version: {version}, source: {commit}.\n"
    )


def _gh(*args: str) -> str:
    done = subprocess.run(["gh", *args], capture_output=True, text=True, encoding="utf-8")
    if done.returncode != 0:
        raise SystemExit(f"gh {args[0]} {args[1]} 失败：{done.stderr.strip()[-400:]}")
    return done.stdout


def publish(assets: Path, version: str, sha: str, gh=_gh) -> None:
    tag, repo = brand.BETA_RELEASE_TAG, ["--repo", REPO]
    # 列清单而不是「view 失败就当没有」：网络错误不能被当成「还没建过」
    listed = json.loads(gh("release", "list", *repo, "--limit", "1000", "--json", "tagName"))
    if not any(r["tagName"] == tag for r in listed):
        # --latest=false：绝不能动 releases/latest，那是正式版用户的更新入口
        gh("release", "create", tag, *repo, "--target", sha, "--prerelease", "--latest=false",
           "--title", brand.DISPLAY_NAME_BETA, "--notes", body(version, sha))  # fmt: skip
    info = json.loads(gh("release", "view", tag, *repo, "--json", "assets,isPrerelease"))
    if not info["isPrerelease"]:
        raise SystemExit(f"{tag} 不是预发布，拒绝往上发：它可能顶掉正式版的「最新版本」")
    names = [a["name"] for a in info["assets"]]
    if LATEST in names:
        with tempfile.TemporaryDirectory() as td:
            gh("release", "download", tag, *repo, "--pattern", LATEST, "--dir", td)
            live = json.loads((Path(td) / LATEST).read_text(encoding="utf-8"))["version"]
        if version_key(live) >= version_key(version):
            raise SystemExit(f"线上已经是 {live}，不发 {version}")
    # --clobber 只会碰到同一版上次传了一半的文件：这一版还没进过清单，没有人在下载它
    packages = sorted(str(p) for p in assets.iterdir() if p.name != LATEST)
    gh("release", "upload", tag, *repo, "--clobber", *packages)
    gh("release", "upload", tag, *repo, "--clobber", str(assets / LATEST))
    gh(
        "release",
        "edit",
        tag,
        *repo,
        "--prerelease",
        "--latest=false",
        "--notes",
        body(version, sha),
    )
    for name in outdated([*names, *(Path(p).name for p in packages)]):
        gh("release", "delete-asset", tag, name, *repo, "--yes")
    print(f"✓ {tag} → {version}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, extra in (
        ("stamp", []),
        ("assemble", ["--artifacts", "--sha", "--out"]),
        ("publish", ["--assets", "--sha"]),
    ):
        p = sub.add_parser(name)
        for flag in ("--version", *extra):
            path = flag in ("--artifacts", "--out", "--assets")
            p.add_argument(flag, required=True, type=Path if path else str)
    a = ap.parse_args(argv)
    if a.cmd == "stamp":
        stamp(a.version)
    elif a.cmd == "assemble":
        print(json.dumps(assemble(a.artifacts, a.version, a.sha, a.out), indent=2))
    else:
        publish(a.assets, a.version, a.sha)
    return 0


if __name__ == "__main__":
    sys.exit(main())
