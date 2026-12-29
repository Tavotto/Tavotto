#!/usr/bin/env python3
"""发布流程里生成差异包（ADR 0258）。

    release_deltas.py swap-installer --out swap/setup.exe              # Windows：同一份安装脚本再编译一次
    release_deltas.py build --platform P --version V --package <这一版的更新包> [--setup swap/setup.exe] --out out/

`build` 对最近几个旧版（最多 `beta_release.KEEP` 版）各生成一份：测试版取固定预发布里现有的，正式版取最近的正式
Release，且只要**带本功能**的（晚于 `STABLE_AFTER`）。通道由版本号决定。取不到旧包、解不开旧包只记 warning：
那一版的用户照常走整包。但**生成了却还原不一致必须红**——那说明生成程序有错。
签名不在这里做：工作流随后用更新器私钥签 `out/*.delta`。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parents[1] / "src")]

import beta_release  # noqa: E402
import make_update_delta  # noqa: E402
import make_updater_manifest as manifest  # noqa: E402
from tavotto.engine import brand  # noqa: E402

ROOT = HERE.parents[1]
#: 安装包里有、装好的目录里不归它管的：安装程序自用的插件目录、由安装程序现写的卸载程序
NOT_INSTALLED = ("$PLUGINSDIR", "uninstall.exe")


#: 正式版里最后一个不带本功能的版本：它和更早的客户端不会用差异包，不必生成
STABLE_AFTER = (1, 1, 1)


class Unavailable(Exception):
    """这一份做不出来，但不是生成程序的错：跳过，用户走整包。"""


def _run(*argv: str | Path, **kw) -> str:
    done = subprocess.run(
        [str(a) for a in argv], capture_output=True, text=True, encoding="utf-8", errors="replace", **kw
    )  # fmt: skip
    if done.returncode != 0:
        raise Unavailable(f"{Path(str(argv[0])).name} 失败：{(done.stderr or done.stdout)[-400:]}")
    return done.stdout


def swap_installer(out: Path, makensis: Path | None = None) -> None:
    """打包器渲染好的那一份 installer.nsi 带 TAVOTTO_SWAP 再编译一次；签名由调用方接着做。"""
    scripts = sorted((ROOT / "src-tauri/target/release/nsis").rglob("installer.nsi"))
    if len(scripts) != 1:
        raise SystemExit(f"应恰好有一份渲染好的 installer.nsi，实际 {len(scripts)} 份")
    makensis = makensis or Path(os.environ["LOCALAPPDATA"], "tauri", "NSIS", "makensis.exe")
    out = out.resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    argv = [makensis, "-V2", "-INPUTCHARSET", "UTF8", f"-DTAVOTTO_SWAP={out}", scripts[0]]
    try:
        _run(*argv, cwd=scripts[0].parent)
    except Unavailable as e:
        raise SystemExit(str(e)) from e
    if not out.is_file():
        raise SystemExit("makensis 没有产出小安装程序")
    # 它一个应用文件都不该带；带了就是编译开关没生效，产出的是完整安装包
    if out.stat().st_size > 8 << 20:
        raise SystemExit(f"小安装程序有 {out.stat().st_size:,} 字节：编译开关没有生效")


def unpack(package: Path, where: Path) -> Path:
    """更新包 → 装好之后的那棵树（Windows 是安装目录，macOS 是 .app 本身）。"""
    where.mkdir(parents=True)
    if package.name.endswith(".app.tar.gz"):
        _run("tar", "-xzf", package, "-C", where)
        apps = [p for p in where.iterdir() if p.suffix == ".app"]
        if len(apps) != 1:
            raise Unavailable(f"{package.name} 里应恰好一个 .app")
        return apps[0]
    try:
        with zipfile.ZipFile(package) as z:
            (name,) = [n for n in z.namelist() if n.lower().endswith(".exe")]
            exe = Path(z.extract(name, where / "zip"))
    except (OSError, ValueError, zipfile.BadZipFile) as e:
        raise Unavailable(f"解不开 {package.name}：{e}") from e
    tree = where / "tree"
    _run("7z", "x", "-y", f"-o{tree}", exe)
    for extra in NOT_INSTALLED:
        p = tree / extra
        shutil.rmtree(p) if p.is_dir() else p.unlink(missing_ok=True)
    if not (tree / "sidecar" / "Tavotto").is_dir():
        raise Unavailable(f"{package.name} 解出来的不是安装目录的样子")
    return tree


def channel_of(version: str) -> str:
    beta = beta_release.VERSION_RE.fullmatch(version)
    return brand.CHANNEL_BETA if beta else brand.CHANNEL_STABLE


def stable_key(version: str) -> tuple[int, ...]:
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise SystemExit(f"正式版版本号应是 X.Y.Z，收到 {version!r}")
    return tuple(int(x) for x in version.split("."))


def bases(names: list[str], platform: str, version: str) -> dict[str, str]:
    """测试版：{旧版本号: 它的更新包名}，新的在前。"""
    found = {}
    for name in names:
        v = beta_release.asset_version(name)
        if v and manifest.platform_of(name, brand.CHANNEL_BETA) == platform:
            if beta_release.version_key(v) < beta_release.version_key(version):
                found[v] = name
    recent = sorted(found, key=beta_release.version_key, reverse=True)[: beta_release.KEEP]
    return {v: found[v] for v in recent}


def stable_versions(tags: list[str], version: str) -> list[str]:
    """正式版：比本版旧、且带本功能的最近几版，新的在前。"""
    olds = [t[1:] for t in tags if re.fullmatch(r"v\d+\.\d+\.\d+", t)]
    olds = [v for v in olds if STABLE_AFTER < stable_key(v) < stable_key(version)]
    return sorted(olds, key=stable_key, reverse=True)[: beta_release.KEEP]


def _assets(tag: str) -> list[str]:
    view = _run("gh", "release", "view", tag, "--repo", beta_release.REPO, "--json", "assets")
    return [a["name"] for a in json.loads(view)["assets"]]


def published(platform: str, version: str) -> dict[str, tuple[str, str]]:
    """{旧版本号: (Release tag, 更新包名)}。没有可用的旧版 = 空。"""
    listed = json.loads(
        _run("gh", "release", "list", "--repo", beta_release.REPO, "--limit", "1000",
             "--json", "tagName,isDraft,isPrerelease")
    )  # fmt: skip
    if channel_of(version) == brand.CHANNEL_BETA:
        tag = brand.BETA_RELEASE_TAG
        names = _assets(tag) if any(r["tagName"] == tag for r in listed) else []
        return {v: (tag, n) for v, n in bases(names, platform, version).items()}
    tags = [r["tagName"] for r in listed if not r["isDraft"] and not r["isPrerelease"]]
    found = {}
    for v in stable_versions(tags, version):
        hits = [n for n in _assets(f"v{v}") if manifest.platform_of(n) == platform]
        if len(hits) == 1:
            found[v] = (f"v{v}", hits[0])
        else:
            print(f"::warning::v{v} 的 {platform} 更新包应恰好一个，实际 {len(hits)} 个：跳过")
    return found


def download(tag: str, name: str, where: Path) -> Path:
    _run("gh", "release", "download", tag, "--repo", beta_release.REPO,
         "--pattern", name, "--dir", where)  # fmt: skip
    return where / name


def build(platform: str, version: str, package: Path, setup: Path | None, out: Path,
          olds=published, fetch=download) -> list[Path]:  # fmt: skip
    """每个旧版一份差异包，返回做出来的。"""
    made: list[Path] = []
    app = brand.display_name(channel_of(version))
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        try:
            found = olds(platform, version)
        except Unavailable as e:
            print(f"::warning::查不到已发布的旧版，这一版没有差异包：{e}")
            return made
        if not found:
            print("还没有带本功能的旧版：这一版没有差异包")
            return made
        # 这一版自己的包解不开就是真有问题，不当成「跳过」
        try:
            new = unpack(package, tmp / "new")
        except Unavailable as e:
            raise SystemExit(f"这一版自己的更新包解不开：{e}") from e
        for old, (tag, name) in found.items():
            # 正式版 macOS 的包名不带版本，各放各的目录
            work = tmp / old
            work.mkdir()
            try:
                tree = unpack(fetch(tag, name, work), work / "tree")
            except Unavailable as e:
                print(f"::warning::{old} 没有差异包，那一版的用户走整包：{e}")
                continue
            argv = ["--old", tree, "--new", new, "--from", old, "--to", version,
                    "--platform", platform, "--app", app,
                    "--full-size", package.stat().st_size, "--out", out]  # fmt: skip
            if setup:
                argv += ["--setup", setup]
            rc = make_update_delta.main([str(a) for a in argv])
            if rc == 0:
                made.append(out / make_update_delta.delta_name(app, old, version, platform))
            elif rc != make_update_delta.TOO_BIG:
                raise SystemExit(f"生成 {old} → {version} 的差异包失败（{rc}）")
            shutil.rmtree(work)
    return made


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("swap-installer")
    p.add_argument("--out", required=True, type=Path)
    p = sub.add_parser("build")
    p.add_argument("--platform", required=True, choices=make_update_delta.PLATFORMS)
    p.add_argument("--version", required=True)
    p.add_argument("--package", required=True, type=Path)
    p.add_argument("--setup", type=Path)
    p.add_argument("--out", required=True, type=Path)
    a = ap.parse_args(argv)
    if a.cmd == "swap-installer":
        swap_installer(a.out)
    else:
        build(a.platform, a.version, a.package, a.setup, a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
