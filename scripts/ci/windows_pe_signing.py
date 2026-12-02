#!/usr/bin/env python3
"""Windows 安装树里每一个 PE 文件的 Authenticode 签名：盘点、签、复验（ADR 0228）。

    python scripts/ci/windows_pe_signing.py inventory <根目录> [--json]
    python scripts/ci/windows_pe_signing.py sign <根目录> --ssign <ssign.exe> --name N --url U
    python scripts/ci/windows_pe_signing.py warm --ssign <ssign.exe> --session-dir D --probe <PE> --name N --url U
    python scripts/ci/windows_pe_signing.py sign-one <文件>          # Tauri bundle.windows.signCommand
    python scripts/ci/windows_pe_signing.py signcommand-config <输出.json>   # 生成上面那条的 --config
    python scripts/ci/windows_pe_signing.py verify <根目录> --expected-subject-env VAR --min-own N [--installer-tree]

**判据的主语是文件字节，不是扩展名。** 一个文件是不是 PE、带没带内嵌签名，都读文件头：
`MZ` + `e_lfanew` 处的 `PE\\0\\0`，再读可选头数据目录第 4 项（证书表）是否非空——
ssign 判「已带签名」用的是同一个事实（已签的 PE 它会报 `file already has a signature` 并让整批失败）。

**认证材料只走环境变量，绝不进命令行**（进程列表看得见）：

* `sign` / `warm`：ssign 从继承的环境里读 `CERTUM_EMAIL` 与 `CERTUM_OTP`（种子）；
  这两个只在 workflow 里签内层（S1）、预热会话（S2）两步的 step 级 env 里有。
* `sign-one`：给 `tauri bundle` 用，那一步**没有任何 Certum secret**。它只拿到会话目录路径
  （`TAVOTTO_SSIGN_SESSION_DIR`，S2 建好的 ssign 会话缓存在里面）与 ssign 路径
  （`TAVOTTO_SSIGN_EXE`）。邮箱从会话目录里 S2 留下的文件读、经子进程环境交给 ssign；
  `CERTUM_TOKEN` 给一个占位值——缓存命中时 ssign 不用它，缓存过期时登录必然失败，正好 fail-closed。

`verify` 只在 Windows 上能真跑（一次起一个 PowerShell 进程批量 `Get-AuthenticodeSignature`）；
判定逻辑 `judge()` 与解析拆开，跨平台可单测。

纯标准库：发行构建在装任何依赖之前也能跑，测试在任何平台都能 import。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path

# 打包器经管道起本脚本（signCommand），Windows 上管道默认是系统区域编码（cp1252 / cp936）：
# 打印一句中文就 UnicodeEncodeError、非 0 退出，整个打包随之失败。
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

#: 会话目录与 ssign 路径（sign-one 只认这两个环境变量）。
SESSION_DIR_ENV = "TAVOTTO_SSIGN_SESSION_DIR"
SSIGN_EXE_ENV = "TAVOTTO_SSIGN_EXE"
#: S2 在会话目录里留给 sign-one 的文件：邮箱、签名描述名、URL。会话目录本身随 always() 清理步骤删掉。
SIGNER_FILE = "tavotto-signer.json"
#: ssign 的会话缓存在 `$XDG_RUNTIME_DIR/ssign/session.json`（ssign-core 0.1.8 `session.rs`）。
SSIGN_SESSION_REL = ("ssign", "session.json")
#: 缓存命中时 ssign 不读它；未命中时拿它登录必然失败（不是有效 6 位码）。
PLACEHOLDER_TOKEN = "000000"

#: Windows 命令行上限 32767 字符；留足余量给 ssign 路径与 --name / --url。
DEFAULT_MAX_CMDLINE = 24000

# ── 上游发布者闭集 ────────────────────────────────────────────────────────────
#
# 最终安装树里**不由本项目签**的 PE，只许由下面这些发布者的有效签名覆盖。按 0.21.2 安装包实测
# （337 个 PE，102 个带上游签名：PSF 52、Microsoft Corporation 43、Microsoft Windows Software
# Compatibility Publisher 7）。比对解析后的属性（CN + O + C），不比原样字符串：openssl 写 `ST=`、
# 顺序相反，Windows 写 `S=`、CN 在前，同一张证书两种写法。
#
# 每一条都是**签名者本人**发布的文件原样随包：本项目不改这些字节，所以它们的签名仍有效；
# 改了字节 Windows 会判 HashMismatch，verify 照样红。
UPSTREAM_PUBLISHERS: tuple[dict[str, str], ...] = (
    {
        # python.org 的 Windows 发行版（内置 runtime 用的 embeddable 包、setup-python 装进构建机、
        # 被 PyInstaller 收进 sidecar 的解释器与标准库扩展模块）由 PSF 的代码签名证书签。
        "CN": "Python Software Foundation",
        "O": "Python Software Foundation",
        "C": "US",
        "why": "python.org 发行的解释器、标准库 .pyd 与它随带的 libcrypto / libssl / libffi / sqlite3",
    },
    {
        # VC++ 运行库与 UCRT 的 api-ms-win-*.dll：微软可再发行组件，Python 发行版与 PyInstaller 原样带上。
        "CN": "Microsoft Corporation",
        "O": "Microsoft Corporation",
        "C": "US",
        "why": "微软可再发行运行库（UCRT api-ms-win-*.dll、ucrtbase.dll 等）",
    },
    {
        # 0.21.2 实测 VCRUNTIME140*.dll 与 msvcp140*.dll（含 wheel 改名带哈希的副本）共 7 个文件的签名者
        # 是这一张，O 仍是 Microsoft Corporation。
        "CN": "Microsoft Windows Software Compatibility Publisher",
        "O": "Microsoft Corporation",
        "C": "US",
        "why": "微软 VC++ 运行库 VCRUNTIME140*.dll / msvcp140*.dll",
    },
)

#: 最终安装树里**允许没有签名**的 PE：按相对路径（`/` 分隔）精确点名，每条写理由。
#: 只豁免 NotSigned——带了签名却无效（HashMismatch 等）照样红；点名的文件不存在或已经带签名也红
#: （豁免过期就该删，留着等于给下一个同名文件开门）。
UNSIGNED_EXEMPTIONS: dict[str, str] = {
    "$PLUGINSDIR/nsExec.dll": (
        "NSIS 插件，安装器运行时解到临时目录再装载（installer.nsi 的 doctor 清单两处 nsExec::ExecToStack）。"
        "Tauri 2.11.4 打包器只签它名单里的五个插件（NSISdl / StartMenu / System / nsDialogs / "
        "nsis_tauri_utils），nsExec 不在其中，本拓扑签不到它；已知缺口，见 ADR 0228「已知缺口」。"
    ),
}


# ── PE 盘点 ──────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class PEInfo:
    """一个 PE 文件的头部事实。`rel` 用 `/` 分隔，相对盘点根目录。"""

    rel: str
    bits: int  # 32 / 64（可选头 magic 0x10b / 0x20b）
    signed: bool  # 证书表（数据目录第 4 项）非空
    overlay: int  # 节数据与证书表之外的尾部附加字节数（PyInstaller / pip 启动器有）
    malformed: str = ""  # 有 PE 签名但头部读不全 / 自相矛盾：签不了也验不了，一律当失败


def _u16(buf: bytes, off: int) -> int:
    return struct.unpack_from("<H", buf, off)[0]


def _u32(buf: bytes, off: int) -> int:
    return struct.unpack_from("<I", buf, off)[0]


def read_pe(path: Path, rel: str) -> PEInfo | None:
    """读文件头判断是不是 PE；不是 PE 回 None（不看扩展名）。

    是 PE 但头部截断 / 不自洽时回 `malformed` 非空的 PEInfo——那种文件 Windows 未必装载，
    但本项目签不了它，交给调用方当失败报出来，不静默放过。
    """
    try:
        size = path.stat().st_size
        with path.open("rb") as fh:
            head = fh.read(64)
            if len(head) < 64 or head[:2] != b"MZ":
                return None
            lfanew = _u32(head, 0x3C)
            if lfanew < 64 or lfanew + 4 > size:
                return None
            fh.seek(lfanew)
            hdr = fh.read(24 + 240)  # PE 签名 + COFF 头 + 最长的可选头（PE32+ 带 16 项数据目录）
            if hdr[:4] != b"PE\0\0":
                return None
            if len(hdr) < 24:
                return PEInfo(rel, 0, False, 0, "COFF 头截断")
            n_sections = _u16(hdr, 6)
            opt_size = _u16(hdr, 20)
            opt = hdr[24 : 24 + opt_size]
            if len(opt) < 2:
                return PEInfo(rel, 0, False, 0, "可选头截断")
            magic = _u16(opt, 0)
            if magic == 0x10B:
                bits, n_rva_off, dd_off = 32, 92, 96
            elif magic == 0x20B:
                bits, n_rva_off, dd_off = 64, 108, 112
            else:
                return PEInfo(rel, 0, False, 0, f"可选头 magic 0x{magic:x} 不认识")
            if len(opt) < n_rva_off + 4:
                return PEInfo(rel, bits, False, 0, "可选头截断")
            n_rva = _u32(opt, n_rva_off)
            cert_off = cert_size = 0
            if n_rva > 4:
                if len(opt) < dd_off + 5 * 8:
                    return PEInfo(rel, bits, False, 0, "数据目录截断")
                cert_off, cert_size = struct.unpack_from("<II", opt, dd_off + 4 * 8)
            signed = cert_size > 0
            if signed and (cert_off == 0 or cert_off + cert_size > size):
                return PEInfo(rel, bits, signed, 0, "证书表越过文件末尾")
            fh.seek(lfanew + 24 + opt_size)
            table = fh.read(40 * n_sections)
            if len(table) < 40 * n_sections:
                return PEInfo(rel, bits, signed, 0, "节表截断")
    except OSError as exc:
        return PEInfo(rel, 0, False, 0, f"读不了：{exc}")
    end = 0
    for i in range(n_sections):
        raw_size = _u32(table, 40 * i + 16)
        raw_ptr = _u32(table, 40 * i + 20)
        if raw_size:
            end = max(end, raw_ptr + raw_size)
    if end > size:
        return PEInfo(rel, bits, signed, 0, "节数据越过文件末尾")
    overlay = size - end - (cert_size if signed and cert_off >= end else 0)
    return PEInfo(rel, bits, signed, max(overlay, 0))


def inventory(root: Path) -> list[PEInfo]:
    """根目录下每一个 PE（按字节判），按相对路径排序。符号链接不跟（Windows 安装树里没有）。"""
    found: list[PEInfo] = []
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        for name in sorted(filenames):
            full = Path(dirpath) / name
            if full.is_symlink():
                continue
            rel = full.relative_to(root).as_posix()
            info = read_pe(full, rel)
            if info is not None:
                found.append(info)
    found.sort(key=lambda p: p.rel)
    return found


def _require_root(root: Path) -> None:
    if not root.is_dir():
        raise SystemExit(f"根目录不存在或不是目录：{root}")


def cmd_inventory(args: argparse.Namespace) -> int:
    root = Path(args.root)
    _require_root(root)
    pes = inventory(root)
    if args.json:
        print(json.dumps([asdict(p) for p in pes], ensure_ascii=False, indent=1))
    else:
        for p in pes:
            flag = "malformed" if p.malformed else ("signed" if p.signed else "UNSIGNED")
            extra = f" overlay={p.overlay}" if p.overlay else ""
            note = f" ({p.malformed})" if p.malformed else ""
            print(f"{flag:9} pe{p.bits:<2} {p.rel}{extra}{note}")
    signed = sum(1 for p in pes if p.signed and not p.malformed)
    bad = sum(1 for p in pes if p.malformed)
    unsigned = len(pes) - signed - bad
    print(
        f"PE {len(pes)} 个：带内嵌签名 {signed}、未签名 {unsigned}、头部异常 {bad}；"
        f"带尾部附加数据 {sum(1 for p in pes if p.overlay)}",
        file=sys.stderr if args.json else sys.stdout,
    )
    return 0


# ── 签名 ────────────────────────────────────────────────────────────────────


def batches(paths: list[str], fixed_len: int, limit: int) -> list[list[str]]:
    """按命令行长度切批：每个参数按「长度 + 两个引号 + 一个空格」计。单个参数超限也自成一批。"""
    out: list[list[str]] = []
    cur: list[str] = []
    cur_len = fixed_len
    for p in paths:
        cost = len(p) + 3
        if cur and cur_len + cost > limit:
            out.append(cur)
            cur, cur_len = [], fixed_len
        cur.append(p)
        cur_len += cost
    if cur:
        out.append(cur)
    return out


def _describe(args: argparse.Namespace) -> list[str]:
    extra: list[str] = []
    if args.name:
        extra += ["--name", args.name]
    if args.url:
        extra += ["--url", args.url]
    return extra


def _check_no_inline_auth(argv: list[str]) -> None:
    """认证只走环境变量：命令行里出现认证参数就是写错了，当场停（进程列表看得见）。"""
    for a in argv:
        if a in ("--otp", "--token") or a.startswith(("--otp=", "--token=")):
            raise SystemExit("认证参数不许进命令行（--otp / --token 只能经环境变量给 ssign）")


def cmd_sign(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    _require_root(root)
    ssign = str(Path(args.ssign))
    pes = inventory(root)
    bad = [p for p in pes if p.malformed]
    if bad:
        for p in bad:
            print(f"::error::PE 头部异常，签不了：{p.rel}（{p.malformed}）")
        return 1
    todo = [p for p in pes if not p.signed]
    print(
        f"{root}：PE {len(pes)} 个，已带签名 {len(pes) - len(todo)} 个（不碰），待签 {len(todo)} 个"
    )
    extra = _describe(args)
    fixed = len(ssign) + 3 + sum(len(a) + 3 for a in extra)
    groups = batches([str(root / p.rel) for p in todo], fixed, args.max_cmdline)
    for i, group in enumerate(groups, 1):
        argv = [ssign, *group, *extra]
        _check_no_inline_auth(argv)
        print(f"第 {i}/{len(groups)} 批：{len(group)} 个文件", flush=True)
        rc = subprocess.run(argv).returncode
        if rc != 0:
            print(f"::error::ssign 第 {i} 批失败（退出码 {rc}）——整体失败，后面的批次不再跑")
            return 1
    after = inventory(root)
    left = [p.rel for p in after if not p.signed or p.malformed]
    if left:
        print(f"::error::签完复盘仍有 {len(left)} 个 PE 没有内嵌签名：")
        for rel in left:
            print(f"  {rel}")
        return 1
    print(f"✅ 复盘：{root} 下 {len(after)} 个 PE 全部带内嵌签名（本次签 {len(todo)} 个）")
    return 0


def _session_file(session_dir: Path) -> Path:
    return session_dir.joinpath(*SSIGN_SESSION_REL)


def cmd_warm(args: argparse.Namespace) -> int:
    """S2：用种子登录一次、签一份一次性副本，让 ssign 把会话写进缓存；再留下 sign-one 要的签名者文件。

    邮箱与种子都从本步环境里来（ssign 自己读 `CERTUM_EMAIL` / `CERTUM_OTP`）。会话目录留给下一步，
    由紧随打包之后的 always() 清理步骤删掉。
    """
    email = os.environ.get("CERTUM_EMAIL", "")
    if not email or not os.environ.get("CERTUM_OTP"):
        raise SystemExit("预热要 CERTUM_EMAIL 与 CERTUM_OTP（只在这一步的 step 级 env 里）")
    session = Path(args.session_dir)
    session.mkdir(parents=True, exist_ok=True)
    probe = Path(args.probe)
    info = read_pe(probe, probe.name)
    if info is None or info.malformed or info.signed:
        raise SystemExit(f"预热用的探针必须是一个未签名的 PE：{probe}")
    with tempfile.TemporaryDirectory(prefix="tavotto-ssign-warm-") as tmp:
        copy = Path(tmp) / probe.name
        shutil.copyfile(probe, copy)
        env = dict(os.environ, XDG_RUNTIME_DIR=str(session))
        argv = [str(Path(args.ssign)), str(copy), *_describe(args)]
        _check_no_inline_auth(argv)
        rc = subprocess.run(argv, env=env).returncode
        if rc != 0:
            print(f"::error::预热签名失败（ssign 退出码 {rc}）")
            return 1
        after = read_pe(copy, copy.name)
        if after is None or not after.signed:
            print("::error::ssign 报成功，但一次性副本上没有内嵌签名")
            return 1
    if not _session_file(session).is_file():
        print(
            f"::error::ssign 签完了，会话目录里却没有 {'/'.join(SSIGN_SESSION_REL)}——缓存位置变了？"
        )
        return 1
    (session / SIGNER_FILE).write_text(
        json.dumps({"email": email, "name": args.name or "", "url": args.url or ""}),
        encoding="utf-8",
    )
    print("✅ 签名会话已建立（会话目录留给打包那一步，打包后的清理步骤删掉）")
    return 0


def sign_one_env(base: dict[str, str], session_dir: str, email: str) -> dict[str, str]:
    """sign-one 交给 ssign 的环境：摘掉继承来的一切 CERTUM_*，只给缓存目录、邮箱与占位码。"""
    env = {k: v for k, v in base.items() if not k.upper().startswith("CERTUM_")}
    env["XDG_RUNTIME_DIR"] = session_dir
    env["CERTUM_EMAIL"] = email
    env["CERTUM_TOKEN"] = PLACEHOLDER_TOKEN
    return env


def _redact(text: str, secret: str) -> str:
    return text.replace(secret, "<邮箱>") if secret else text


def cmd_sign_one(args: argparse.Namespace) -> int:
    target = Path(args.file)
    info = read_pe(target, target.name)
    if info is None:
        print(f"::error::sign-one：不是 PE 文件：{target}")
        return 1
    if info.malformed:
        print(f"::error::sign-one：PE 头部异常：{target}（{info.malformed}）")
        return 1
    if info.signed:
        print(f"sign-one：{target.name} 已带内嵌签名，跳过")
        return 0
    session = os.environ.get(SESSION_DIR_ENV, "")
    ssign = os.environ.get(SSIGN_EXE_ENV, "")
    if not session or not ssign:
        print(
            f"::error::sign-one：没有 {SESSION_DIR_ENV} / {SSIGN_EXE_ENV}——"
            "签名会话没预热（或这不是签名使能的发行构建），拒绝签名"
        )
        return 1
    session_dir = Path(session)
    try:
        signer = json.loads((session_dir / SIGNER_FILE).read_text(encoding="utf-8"))
        email = str(signer["email"])
    except (OSError, ValueError, KeyError, TypeError):
        print(f"::error::sign-one：会话目录里读不到签名者文件 {SIGNER_FILE}（预热那一步没跑完？）")
        return 1
    if not email:
        print("::error::sign-one：签名者文件里没有邮箱")
        return 1
    if not _session_file(session_dir).is_file():
        print("::error::sign-one：会话缓存不在（已被清理或预热没成功），拒绝签名")
        return 1
    argv = [ssign, str(target)]
    if signer.get("name"):
        argv += ["--name", str(signer["name"])]
    if signer.get("url"):
        argv += ["--url", str(signer["url"])]
    _check_no_inline_auth(argv)
    proc = subprocess.run(
        argv,
        env=sign_one_env(dict(os.environ), str(session_dir), email),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    for stream, text in ((sys.stdout, proc.stdout), (sys.stderr, proc.stderr)):
        if text:
            stream.write(_redact(text, email))
    if proc.returncode != 0:
        print(
            f"::error::sign-one：ssign 签 {target.name} 失败（退出码 {proc.returncode}）。"
            "会话可能已过期（20 分钟）——这一步不持有种子，不会重新登录"
        )
        return 1
    after = read_pe(target, target.name)
    if after is None or not after.signed:
        print(f"::error::sign-one：ssign 报成功，但 {target.name} 上没有内嵌签名")
        return 1
    print(f"sign-one：已签 {target.name}")
    return 0


def signcommand_config(script: Path | None = None) -> dict:
    """`tauri bundle --config` 叠加的那一份：signCommand 用对象形式，cmd 是 PATH 上的 python。

    * 打包器用 `std::process::Command` 直接起它（不经 shell），所以不能是 .cmd / .ps1；
    * 恰好等于 `%1` 的参数换成待签文件路径；
    * 脚本路径给**绝对路径、正斜杠**：打包器的 cwd 是 src-tauri、会改写「存在的相对路径」，卸载程序那条
      `!uninstfinalize` 命令又是 Rust `Debug` 输出（反斜杠可能被转义成 `\\`）——正斜杠三处都不用猜。
    """
    script = (script or Path(__file__)).resolve()
    return {
        "bundle": {
            "windows": {
                "signCommand": {"cmd": "python", "args": [script.as_posix(), "sign-one", "%1"]}
            }
        }
    }


def cmd_signcommand_config(args: argparse.Namespace) -> int:
    out = Path(args.out)
    out.write_text(json.dumps(signcommand_config(), ensure_ascii=False), encoding="utf-8")
    print(f"signCommand 配置 → {out}")
    return 0


# ── 复验 ────────────────────────────────────────────────────────────────────


def parse_subject(subject: str) -> dict[str, str]:
    """把 X.500 主题字符串拆成属性表（Windows 写法 `CN=…, O=…, S=…`；值可带双引号与逗号）。

    同一属性出现多次时只留第一个——闭集比对用到的 CN / O / C 在代码签名证书里都只出现一次。
    """
    attrs: dict[str, str] = {}
    i, n = 0, len(subject)
    while i < n:
        while i < n and subject[i] in " ,;+":
            i += 1
        eq = subject.find("=", i)
        if eq < 0:
            break
        key = subject[i:eq].strip().upper()
        i = eq + 1
        if i < n and subject[i] == '"':
            i += 1
            buf = []
            while i < n:
                if subject[i] == '"':
                    if i + 1 < n and subject[i + 1] == '"':
                        buf.append('"')
                        i += 2
                        continue
                    i += 1
                    break
                buf.append(subject[i])
                i += 1
            value = "".join(buf)
            while i < n and subject[i] not in ",;+":
                i += 1
        else:
            j = i
            while j < n and subject[j] not in ",;+":
                j += 1
            value = subject[i:j].strip()
            i = j
        if key == "ST":
            key = "S"
        attrs.setdefault(key, value)
    return attrs


def upstream_match(subject: str) -> dict[str, str] | None:
    attrs = parse_subject(subject or "")
    for rule in UPSTREAM_PUBLISHERS:
        if all(attrs.get(k) == v for k, v in rule.items() if k != "why"):
            return rule
    return None


@dataclass(frozen=True)
class SigRecord:
    """一个 PE 的 Windows 判定（Get-AuthenticodeSignature 的 Status / 签名者 / 时间戳 / 签名类型）。"""

    rel: str
    status: str
    signer: str
    timestamper: str
    message: str = ""
    kind: str = ""  # SignatureType：Authenticode（内嵌）/ Catalog（本机目录，不随文件走）


@dataclass
class Verdict:
    ok: bool
    failures: list[str]
    by_signer: Counter
    own: int
    exempted: list[str]


def judge(
    pes: list[PEInfo],
    records: list[SigRecord],
    expected_subject: str,
    min_own: int,
    exemptions: dict[str, str] | None = None,
) -> Verdict:
    """逐个 PE 判签名；返回是否通过、失败清单（相对路径）与按签名者分组的计数。

    规则（全部满足才通过）：
    * 盘点出的每个 PE 恰有一条判定，判定里没有盘点之外的文件（两边对不上 = PowerShell 漏判或读错了文件）；
    * 每个 PE 的 Status 都是 Valid，唯一例外是豁免表点名、且确实没签名（NotSigned）的那几个；
    * Valid 的文件**字节里必须带证书表**（内嵌签名）：Get-AuthenticodeSignature 对本机目录（catalog）覆盖的文件
      也报 Valid，可那份目录签名在用户机器上不存在——字节里没有证书表的一律不算。
      「字节里有证书表、Windows 报的类型却是 Catalog」是另一回事：构建机装着同一份微软运行库时，Windows 对
      VCRUNTIME140.dll 这类文件优先报目录签名（2026-12-02 首次真签演练实测，4 个文件）。目录命中说明字节就是
      发布者的原件，内嵌签名随文件走——这种只对上游闭集里的签名者放行；本项目自己签的必须报内嵌（Authenticode）；
    * 签名者等于期望主题的必须带时间戳；其余签名者必须落在上游闭集里；
    * 本项目签的个数 ≥ min_own（防根目录给错、一个也没扫到也算通过——空集不是通过）；
    * 豁免表里每一条都必须真的命中一个未签名的 PE（过期的豁免要删）。

    `exemptions` 默认空：只有复验**最终安装树**（`verify --installer-tree`）才带 UNSIGNED_EXEMPTIONS，
    内层（dist/Tavotto）一个豁免都没有。
    """
    exemptions = {} if exemptions is None else exemptions
    failures: list[str] = []
    by_signer: Counter = Counter()
    exempted: list[str] = []
    own = 0
    if not expected_subject:
        failures.append("没有期望的签名者主题（vars.CERTUM_SIGNER_SUBJECT 没配？）")
    if not pes:
        failures.append("一个 PE 都没盘点到——根目录给错了？")
    by_rel = {r.rel: r for r in records}
    pe_rels = {p.rel for p in pes}
    for rel in sorted(set(by_rel) - pe_rels):
        failures.append(f"{rel}：判定里有、盘点里没有")
    for p in pes:
        if p.malformed:
            failures.append(f"{p.rel}：PE 头部异常（{p.malformed}）")
            continue
        r = by_rel.get(p.rel)
        if r is None:
            failures.append(f"{p.rel}：没有拿到 Windows 的判定")
            continue
        if r.status == "Valid" and not p.signed:
            failures.append(
                f"{p.rel}：Windows 判 Valid，但文件里没有内嵌签名（{r.kind or '目录签名'}）"
            )
            continue
        if r.status == "Valid" and r.kind == "Catalog" and upstream_match(r.signer) is None:
            # 字节里有证书表、Windows 却按本机目录判：只有上游闭集的原件可以这样（见上面的规则），
            # 本项目证书与闭集外的签名者必须由内嵌签名判 Valid
            failures.append(
                f"{p.rel}：Windows 按本机目录（Catalog）判 Valid，签名者不在上游闭集里：{r.signer}"
            )
            continue
        if r.status != "Valid":
            if p.rel in exemptions and r.status == "NotSigned" and not p.signed:
                exempted.append(p.rel)
                by_signer["（豁免：未签名）"] += 1
                continue
            failures.append(f"{p.rel}：{r.status} {r.message}".rstrip())
            continue
        if expected_subject and r.signer == expected_subject:
            if not r.timestamper:
                failures.append(f"{p.rel}：本项目签名没有时间戳")
                continue
            own += 1
            by_signer[r.signer] += 1
            continue
        if upstream_match(r.signer) is None:
            failures.append(f"{p.rel}：签名者不在期望主题与上游闭集里：{r.signer}")
            continue
        by_signer[r.signer] += 1
    for rel in sorted(set(exemptions) - set(exempted)):
        if rel in pe_rels:
            failures.append(f"{rel}：豁免表点名的文件已经带签名——删掉这条豁免")
        elif pes:
            failures.append(f"{rel}：豁免表点名的文件不在这棵树里——删掉这条豁免，或者主语给错了")
    if own < min_own:
        failures.append(
            f"本项目签名的 PE 只有 {own} 个，低于下限 {min_own}——根目录给错了，或者内层没签"
        )
    return Verdict(not failures, failures, by_signer, own, exempted)


_PS_SCRIPT = r"""
param([string]$ListFile, [string]$OutFile)
$ErrorActionPreference = 'Stop'
$rows = New-Object System.Collections.Generic.List[object]
foreach ($p in [System.IO.File]::ReadAllLines($ListFile, [System.Text.UTF8Encoding]::new($false))) {
  if (-not $p) { continue }
  $s = Get-AuthenticodeSignature -LiteralPath $p
  $signer = ''
  if ($s.SignerCertificate) { $signer = $s.SignerCertificate.Subject }
  $ts = ''
  if ($s.TimeStamperCertificate) { $ts = $s.TimeStamperCertificate.Subject }
  $rows.Add([pscustomobject]@{ path = $p; status = [string]$s.Status; signer = $signer; timestamper = $ts; message = [string]$s.StatusMessage; kind = [string]$s.SignatureType })
}
$json = ConvertTo-Json -InputObject $rows.ToArray() -Depth 3 -Compress
[System.IO.File]::WriteAllText($OutFile, $json, [System.Text.UTF8Encoding]::new($false))
exit 0
"""


def parse_ps_output(text: str, root: Path) -> list[SigRecord]:
    """PowerShell 写出的 JSON → 判定记录（路径换成相对 root、`/` 分隔）。形状不对就抛。"""
    data = json.loads(text.lstrip("﻿") or "[]")
    if isinstance(data, dict):  # 只有一个元素时某些版本会拍平成对象
        data = [data]
    if not isinstance(data, list):
        raise ValueError(f"PowerShell 输出不是数组：{type(data).__name__}")
    out = []
    for row in data:
        full = Path(str(row["path"]))
        try:
            rel = full.relative_to(root).as_posix()
        except ValueError:
            rel = full.as_posix()
        out.append(
            SigRecord(
                rel=rel,
                status=str(row.get("status") or ""),
                signer=str(row.get("signer") or ""),
                timestamper=str(row.get("timestamper") or ""),
                message=str(row.get("message") or ""),
                kind=str(row.get("kind") or ""),
            )
        )
    return out


def _powershell() -> str:
    for exe in ("pwsh", "powershell"):
        found = shutil.which(exe)
        if found:
            return found
    raise SystemExit("找不到 PowerShell（verify 只能在 Windows 上跑：签名由 Windows 自己判）")


def collect_signatures(root: Path, pes: list[PEInfo]) -> list[SigRecord]:
    """一次起一个 PowerShell 进程，批量 Get-AuthenticodeSignature。路径经 UTF-8 文件传（含 `$`、中文）。"""
    with tempfile.TemporaryDirectory(prefix="tavotto-verify-") as tmp:
        t = Path(tmp)
        (t / "check.ps1").write_text(_PS_SCRIPT, encoding="utf-8-sig")
        (t / "list.txt").write_text(
            "\n".join(str(root / p.rel) for p in pes) + "\n", encoding="utf-8"
        )
        argv = [
            _powershell(),
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(t / "check.ps1"),
            "-ListFile",
            str(t / "list.txt"),
            "-OutFile",
            str(t / "out.json"),
        ]
        rc = subprocess.run(argv).returncode
        if rc != 0:
            raise SystemExit(f"PowerShell 判签名失败（退出码 {rc}）")
        return parse_ps_output((t / "out.json").read_text(encoding="utf-8-sig"), root)


def cmd_verify(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    _require_root(root)
    pes = inventory(root)
    records = collect_signatures(root, pes) if pes else []
    exemptions = UNSIGNED_EXEMPTIONS if args.installer_tree else {}
    expected = args.expected_subject
    if args.expected_subject_env:
        expected = os.environ.get(args.expected_subject_env, "")
    v = judge(pes, records, expected, args.min_own, exemptions)
    print(f"{root}：PE {len(pes)} 个，按签名者：")
    for signer, n in v.by_signer.most_common():
        print(f"  {n:4}  {signer}")
    for rel in v.exempted:
        print(f"::warning::{rel} 没有签名（豁免：{exemptions[rel]}）")
    if not v.ok:
        print(f"::error::签名复验不过（{len(v.failures)} 处）：")
        for f in v.failures:
            print(f"  {f}")
        return 1
    print(
        f"✅ {len(pes)} 个 PE 全部通过：本项目签 {v.own} 个（下限 {args.min_own}），其余为上游闭集或豁免"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("inventory", help="按 PE 头盘点")
    p.add_argument("root")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_inventory)

    p = sub.add_parser("sign", help="签根目录下所有未签名的 PE（S1）")
    p.add_argument("root")
    p.add_argument("--ssign", required=True)
    p.add_argument("--name", default="")
    p.add_argument("--url", default="")
    p.add_argument("--max-cmdline", type=int, default=DEFAULT_MAX_CMDLINE)
    p.set_defaults(func=cmd_sign)

    p = sub.add_parser("warm", help="预热签名会话（S2）")
    p.add_argument("--ssign", required=True)
    p.add_argument("--session-dir", required=True)
    p.add_argument("--probe", required=True, help="一个未签名的 PE；签的是它的一次性副本")
    p.add_argument("--name", default="")
    p.add_argument("--url", default="")
    p.set_defaults(func=cmd_warm)

    p = sub.add_parser("sign-one", help="Tauri signCommand：用已有会话签一个文件")
    p.add_argument("file")
    p.set_defaults(func=cmd_sign_one)

    p = sub.add_parser("signcommand-config", help="写 tauri bundle 用的 signCommand 配置")
    p.add_argument("out")
    p.set_defaults(func=cmd_signcommand_config)

    p = sub.add_parser("verify", help="Windows 上逐个 PE 复验")
    p.add_argument("root")
    who = p.add_mutually_exclusive_group(required=True)
    who.add_argument("--expected-subject", help="本项目证书的签名者主题（Windows 原样字符串）")
    who.add_argument(
        "--expected-subject-env",
        help="从这个环境变量读期望主题（主题里可能有引号与逗号，经环境变量传不用操心命令行转义）",
    )
    p.add_argument("--min-own", type=int, required=True, help="本项目签名的 PE 至少这么多个")
    p.add_argument(
        "--installer-tree",
        action="store_true",
        help="主语是解开的安装包（带 $PLUGINSDIR）：启用 UNSIGNED_EXEMPTIONS",
    )
    p.set_defaults(func=cmd_verify)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
