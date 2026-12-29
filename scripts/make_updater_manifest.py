#!/usr/bin/env python3
"""合成 Tauri 更新器要的 `latest.json`。

桌面版的「软件内直接更新」靠它：壳按 tauri.conf.json 里的 endpoint 拉这份
清单，比版本号，然后下载对应平台的包、用内置公钥校验签名、就地安装。

**为什么要单独一个 job / 单独一个脚本**：每个平台（Windows、macOS 的两个架构）
在各自的 matrix 腿里构建，谁都只知道自己那一份；清单必须等全部腿都跑完才拼得出来。而拼接本身有真实
的判断（哪个文件对应哪个平台、签名文件在不在、版本号对不对），塞进 YAML
里就没法写用例了。

签名文件（`.sig`）由 Tauri 的 minisign 私钥产生，私钥只在 CI 的 secret 里。
**这里只搬运，不生成签名**——没有 .sig 的平台直接报错，绝不产出一份「看着
完整、装到一半发现签名对不上」的清单。
"""

from __future__ import annotations

import argparse
import base64
import json
import plistlib
import re
import sys
import tarfile
from pathlib import Path

# Windows 上 stdout 一旦不是真控制台（被 CI 捕获 / 管道 / 重定向）就退回系统区域
# 编码（cp1252/cp936），第一句中文或 ✓ 的输出就 UnicodeEncodeError——脚本明明
# 做完了却以非零退出，而父进程只看得见「它挂了」。写法与 build_frontend.py 同源。
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

# 产品名的唯一出处是 brand 常量（AGENTS.md：别处不得手写）。更新包的名字是
# `<.app 名>.app.tar.gz`，而 .app 名就是产品名——品牌改了而这里还写着旧名，
# 构建会产出名字正确的包、collect() 却静默认不出它们，清单缺平台。
from tavotto.engine import brand  # noqa: E402


# 文件名 → Tauri 的平台标识。macOS 按架构各一个包（ADR 0076）：Intel 那份在
# Intel runner 上原生构建、名字带 `-Intel`；Apple Silicon 沿用历史名字。
# **两条都写成精确名**，不靠先后顺序：`\.app\.tar\.gz$` 这种宽模式会同时认下
# Intel 的包，谁排前面谁赢——把一个装不上的包推给另一个架构的用户，且清单全绿。
def platform_patterns(channel: str) -> list[tuple[str, re.Pattern[str]]]:
    """测试版（ADR 0234）的包名都带版本：几版挂在同一个预发布里，旧清单指着的包不能被新包顶掉。"""
    app = re.escape(brand.display_name(channel).replace(" ", "-"))
    ver = r"-\d+\.\d+\.\d+-beta\.\d+" if channel == brand.CHANNEL_BETA else ""
    windows = (
        rf"^{app}_[^_]+_x64-setup\.nsis\.zip$"
        if channel == brand.CHANNEL_BETA
        else r"(?:x64|x86_64)[-_].*setup\.nsis\.zip$|setup\.nsis\.zip$"
    )
    return [
        ("darwin-aarch64", re.compile(rf"^{app}{ver}\.app\.tar\.gz$")),
        ("darwin-x86_64", re.compile(rf"^{app}{ver}-Intel\.app\.tar\.gz$")),
        ("windows-x86_64", re.compile(windows)),
    ]


PLATFORM_PATTERNS = platform_patterns(brand.CHANNEL_STABLE)

RELEASE_URL = "https://github.com/{owner}/{repo}/releases/download/{tag}/{name}"
#: 这一版的结构化更新日志（ADR 0232 §三）：Release 附件 notes.json。Tauri updater 不认识
#: 顶层的 `notes_url`、原样忽略；国内镜像同步时顶层字段也原样照抄（infra 契约）。
NOTES_ASSET = "notes.json"


def platform_of(name: str, channel: str = brand.CHANNEL_STABLE) -> str | None:
    for key, pat in platform_patterns(channel):
        if pat.search(name):
            return key
    return None


def collect(root: Path, channel: str = brand.CHANNEL_STABLE) -> dict[str, tuple[Path, Path]]:
    """扫出 {平台: (包, 签名)}。包在、签名不在 = 硬错误。"""
    found: dict[str, tuple[Path, Path]] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.name.endswith(".sig"):
            continue
        key = platform_of(path.name, channel)
        if key is None:
            continue
        sig = path.with_name(path.name + ".sig")
        if not sig.exists():
            raise SystemExit(
                f"{path.name} 没有配套的 .sig —— 构建时没拿到更新器私钥？"
                "宁可不发更新清单，也不能发一份装不上的"
            )
        if key in found:
            raise SystemExit(f"{key} 匹配到多个包：{found[key][0].name} 与 {path.name}")
        found[key] = (path, sig)
    return found


def signed_name(sig: Path) -> str | None:
    """minisign trusted comment 里签名时的文件名；读不出 = None。"""
    try:
        lines = base64.b64decode(sig.read_text(encoding="utf-8")).decode("utf-8").splitlines()
    except ValueError:
        return None
    prefix = "trusted comment: "
    if len(lines) < 3 or not lines[2].startswith(prefix):
        return None
    fields = lines[2][len(prefix) :].split("\t")
    return next((f[len("file:") :] for f in fields if f.startswith("file:")), "")


def delta_parts(name: str, channel: str = brand.CHANNEL_STABLE) -> dict[str, str] | None:
    """差异包文件名 → {from, to, platform}（ADR 0258）；不是这个通道的差异包 = None。"""
    app = re.escape(brand.display_name(channel).replace(" ", "-"))
    ver = r"\d+\.\d+\.\d+" + (r"-beta\.\d+" if channel == brand.CHANNEL_BETA else "")
    platforms = "|".join(key for key, _ in PLATFORM_PATTERNS)
    m = re.fullmatch(
        rf"{app}_(?P<from>{ver})_to_(?P<to>{ver})_(?P<platform>{platforms})\.delta", name
    )
    return m.groupdict() if m else None


def collect_deltas(
    root: Path, version: str, channel: str = brand.CHANNEL_STABLE
) -> tuple[dict, list[Path]]:
    """（清单的 `deltas`，要带上的文件）。一份都没有是正常的；有就必须签过名、签的就是这个文件名。"""
    deltas: dict[str, dict] = {}
    files: list[Path] = []
    for p in sorted(root.rglob("*.delta")):
        d, sig = delta_parts(p.name, channel), p.with_name(p.name + ".sig")
        if not d or d["to"] != version or d["from"] == version:
            raise SystemExit(f"认不出的差异包：{p.name}")
        if not sig.is_file():
            raise SystemExit(f"{p.name} 没有配套的 .sig")
        if signed_name(sig) != p.name:
            raise SystemExit(f"{p.name} 的签名不是给这个文件名的，客户端会拒收")
        deltas.setdefault(d["platform"], {})[d["from"]] = {
            "name": p.name,
            "signature": sig.read_text(encoding="utf-8").strip(),
        }
        files += [p, sig]
    return deltas, files


def packaged_version(pkg: Path, sig: Path, channel: str = brand.CHANNEL_STABLE) -> str | None:
    """包自己是哪一版，只看签名覆盖到的内容；读不出、或不是这个通道的应用 = None。

    与客户端 `src-tauri/src/update_package.rs` 同一判据（ADR 0121 §十一）：Windows 读
    minisign trusted comment 里签名时的文件名，macOS 读包内顶层 .app 的 Info.plist。
    """
    name = signed_name(sig)
    if name is None:
        return None
    if not name.endswith(".app.tar.gz"):
        stem = re.escape(brand.display_name(channel).replace(" ", "-"))
        m = re.fullmatch(rf"{stem}_([^_]+)_x64-setup\.nsis\.zip", name)
        return m.group(1) if m else None
    try:
        with tarfile.open(pkg, "r|gz") as tar:
            for member in tar:
                if re.fullmatch(r"(?:\./)?[^/]+\.app/Contents/Info\.plist", member.name):
                    body = tar.extractfile(member)
                    info = plistlib.loads(body.read()) if body else {}
                    if info.get("CFBundleIdentifier") != brand.desktop_bundle_id(channel):
                        return None
                    return info.get("CFBundleShortVersionString")
    except (tarfile.TarError, OSError, EOFError, ValueError, plistlib.InvalidFileException):
        return None
    return None


def check_packaged_versions(root: Path, version: str, channel: str = brand.CHANNEL_STABLE) -> None:
    """清单声明的版本必须就是每个包自己的版本。

    客户端对不上就拒装（防拿旧包冒充新版），所以这里漏过去 = 那个平台的用户全都更新不了。
    """
    for key, (pkg, sig) in sorted(collect(root, channel).items()):
        got = packaged_version(pkg, sig, channel)
        if got != version:
            raise SystemExit(
                f"{key} 的包 {pkg.name} 自己的版本是 {got}，清单要写 {version}"
                "——客户端会拒装，那个平台的用户将无法更新"
            )


def build_manifest(
    root: Path,
    version: str,
    tag: str,
    owner: str,
    repo: str,
    notes: str,
    require: list[str] | None = None,
    notes_url: bool = False,
    channel: str = brand.CHANNEL_STABLE,
) -> dict:
    found = collect(root, channel)
    if not found:
        raise SystemExit("一个更新包都没找到——检查 createUpdaterArtifacts 与私钥配置")
    # 「一个都没有」会被上面拦下，「只有一半」以前不会——那才是真正发生过的那次：
    # macOS 的产物没被传成 artifact，清单只剩 windows-x86_64，全链路绿灯，
    # 而 dmg 那批用户从此查不到新版本。缺哪个平台就报哪个。
    if require:
        missing = [key for key in require if key not in found]
        if missing:
            raise SystemExit(
                f"清单缺平台：{', '.join(missing)}（只找到 {', '.join(sorted(found))}）"
                "——那个平台的用户会永远收不到更新。检查该腿有没有把 out/ 传成"
                " desktop-tauri-* artifact"
            )
    manifest: dict = {"version": version, "notes": notes}
    if notes_url:
        manifest["notes_url"] = RELEASE_URL.format(
            owner=owner, repo=repo, tag=tag, name=NOTES_ASSET
        )
    return {
        **manifest,
        "platforms": {
            key: {
                # 签名文件里是 base64 的 minisign 签名，原样塞进去
                "signature": sig.read_text(encoding="utf-8").strip(),
                "url": RELEASE_URL.format(owner=owner, repo=repo, tag=tag, name=pkg.name),
            }
            for key, (pkg, sig) in sorted(found.items())
        },
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--artifacts", required=True, type=Path, help="收集到的产物目录（递归扫描）")
    ap.add_argument("--tag", required=True, help="Release tag，如 v0.6.1")
    ap.add_argument("--owner", default="Tavotto")
    ap.add_argument("--repo", default="tavotto")
    ap.add_argument("--notes", default="", help="更新说明（原样写进清单）")
    ap.add_argument("--require", default="", help="必须齐全的平台（逗号分隔），缺一个即失败")
    ap.add_argument(
        "--notes-url",
        action="store_true",
        help="这一版的 Release 挂了 notes.json：清单里写上 notes_url（ADR 0232）",
    )
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args(argv)

    version = args.tag[1:] if args.tag.startswith("v") else args.tag
    require = [k.strip() for k in args.require.split(",") if k.strip()]
    manifest = build_manifest(
        args.artifacts,
        version,
        args.tag,
        args.owner,
        args.repo,
        args.notes,
        require,
        notes_url=args.notes_url,
    )
    check_packaged_versions(args.artifacts, version)
    if deltas := collect_deltas(args.artifacts, version)[0]:
        manifest["deltas"] = deltas
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"✓ {args.out}（{', '.join(manifest['platforms'])}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
