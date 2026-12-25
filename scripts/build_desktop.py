#!/usr/bin/env python3
"""构建 Tauri 桌面应用（macOS .app/.dmg、Windows NSIS）。

    python scripts/build_desktop.py                # 完整链路
    python scripts/build_desktop.py --skip-tauri   # 只出 sidecar（调试用）

链路（顺序即依赖）：

1. 版本同步：src/tavotto/__init__.py 是唯一出处，写进 src-tauri/tauri.conf.json
   与 src-tauri/Cargo.toml（Tauri 的 About/安装包版本号不允许漂移）。
2. 前端：scripts/build_frontend.py → src/tavotto/web/（sidecar 从这里出界面）。
3. Rust supervisor：cargo build --release → workerd/target/release/，由
   packaging/tavotto.spec 收进 sidecar 的 _internal/。**没有 cargo 就直接中止**
   ——回退到 Python 渲染池是静默的，做出来的包功能一样不缺、只是慢，
   发出去也不会有人发现。
4. 内置渲染 runtime：scripts/build_worker_runtime.py → runtime/，由
   packaging/tavotto.spec 收进 sidecar 的 _internal/runtime。**Windows 与 macOS
   都要**——没有它，用户得先自己装 Python，而这正是这条链要消灭的东西。
   已有一份且平台/锁文件都对得上时直接复用（重建一次要下 25 MiB + 装 300 MiB）。
5. sidecar：PyInstaller onedir（packaging/tavotto.spec，刻意不含 matplotlib，
   不用 onefile——科学场景的启动解压等不起）→ dist/Tavotto/。之前先按 allowlist 取
   批准字体（scripts/fetch_fonts.py，U10 起 RenderCore 是默认渲染后端，字体随包走）与本目标的私有
   Python 归档（scripts/stage_private_python.py，ADR 0111：没有 Python 的机器上一键修复缺包时不必联网
   下载基础解释器；`--skip-private-python` 跳过，发行构建开 TAVOTTO_REQUIRE_PRIVATE_PYTHON=1）。同一份 Analysis
   里还出一个 console 版 `tavotto-cli`，那是外部程序（Codex 插件）唯一能当
   命令行调的入口——GUI 子系统的 exe 没有 stdout，交接的 JSON 会落进 app.log。
6. Tauri：pnpm dlx @tauri-apps/cli build，把 dist/Tavotto 作为资源打进壳
   （src-tauri/tauri.conf.json 的 bundle.resources）。

签名/公证不在本脚本内：本地无证书时产物是未签名测试包（macOS 上 Tauri 会
落 adhoc 签名），发行签名走 CI（.github/workflows/desktop-tauri.yml）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

# Windows 上 stdout 被重定向成管道时会退回系统区域编码（cp1252/cp936），
# 打印带中文的进度就会 UnicodeEncodeError——构建明明成功了却以非零退出。
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parent.parent


#: 安装文件清单（TVD-MHQJ）：壳在引擎没握手时逐项核对，分辨「杀软隔离 / 锁住了 _internal 里的文件」。
#: 与 `src-tauri/src/sidecar/install_check.rs` 是严格同源对，两侧各读 `tests/golden/desktop_install_manifest.json`。
INSTALL_MANIFEST_NAME = "install-files.txt"
INSTALL_MANIFEST_HEADER = "# tavotto-install-files v2"
#: 另记内容 sha256 的文件（TVD-T56B）：启动期引擎要读、且发行链的签名不会改字节的那些。它们内容坏了时「在、能读」，
#: 只核在不在看不出来。只收这几样而不是全部：核对在启动失败后当场跑，有时间上限。
INSTALL_MANIFEST_HASHED_FILES = ("_internal/base_library.zip",)
INSTALL_MANIFEST_HASHED_UNDER = "_internal/tavotto/"
INSTALL_MANIFEST_HASHED_SUFFIX = ".json"


def manifest_hashes_content(rel: str) -> bool:
    """`rel`（相对 sidecar 目录，/ 分隔）要不要在清单里带内容摘要。"""
    return rel in INSTALL_MANIFEST_HASHED_FILES or (
        rel.startswith(INSTALL_MANIFEST_HASHED_UNDER)
        and rel.endswith(INSTALL_MANIFEST_HASHED_SUFFIX)
    )


def write_install_manifest(sidecar_dir: Path) -> int:
    """在 sidecar 目录写安装文件清单：首行 header，之后每个文件一行相对路径（/ 分隔、排序、不含清单自己），
    [`manifest_hashes_content`] 的那些再跟一个 TAB 和内容的 sha256。

    放在所有构建后自检之后、交给 Tauri 之前：清单记的就是要进安装包的那一份。exe / dll 只记路径——
    发行链之后的签名会改它们的字节。返回记下的文件数。
    """
    target = sidecar_dir / INSTALL_MANIFEST_NAME
    rels = sorted(
        p.relative_to(sidecar_dir).as_posix()
        for p in sidecar_dir.rglob("*")
        if p.is_file() and p != target
    )
    if not rels:
        raise SystemExit(f"安装文件清单：{sidecar_dir} 里一个文件都没有")
    lines = [
        f"{rel}\t{hashlib.sha256((sidecar_dir / rel).read_bytes()).hexdigest()}"
        if manifest_hashes_content(rel)
        else rel
        for rel in rels
    ]
    target.write_text(
        "\n".join([INSTALL_MANIFEST_HEADER, *lines]) + "\n", encoding="utf-8", newline="\n"
    )
    return len(rels)


def _stamp() -> str:
    return time.strftime("%H:%M:%S")


def _phase_label(cmd: list[str]) -> str:
    """阶段名：脚本取文件名，其余（cargo / pnpm / PyInstaller）取前两个词。"""
    for part in cmd:
        if part.endswith(".py") or part.endswith(".spec"):
            return Path(part).name
    return " ".join(cmd[:3])


def run(cmd: list[str], **kw) -> None:
    """跑一个子进程，并在日志里留下带时间戳的开始 / 结束行（`[phase]`）。

    发行构建的 sidecar 步骤曾在 macOS Intel 腿上挂死到 job 超时、日志又取不回来（issue #1911）：
    每个阶段单独打点，下次再挂能从日志尾部直接读出卡在哪一段、前面各段各花了多久。
    """
    label = _phase_label(cmd)
    print(f"$ {' '.join(cmd)}", flush=True)
    print(f"[phase] {_stamp()} 开始 {label}", flush=True)
    t0 = time.monotonic()
    try:
        subprocess.run(cmd, check=True, cwd=str(ROOT), **kw)
    except BaseException:
        print(f"[phase] {_stamp()} 失败 {label}（{time.monotonic() - t0:.0f}s）", flush=True)
        raise
    print(f"[phase] {_stamp()} 结束 {label}（{time.monotonic() - t0:.0f}s）", flush=True)


def read_version() -> str:
    text = (ROOT / "src" / "tavotto" / "__init__.py").read_text(encoding="utf-8")
    m = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    if not m:
        raise SystemExit("src/tavotto/__init__.py 里找不到 __version__")
    return m.group(1)


def sync_version(version: str) -> None:
    conf_path = ROOT / "src-tauri" / "tauri.conf.json"
    conf = json.loads(conf_path.read_text(encoding="utf-8"))
    if conf.get("version") != version:
        conf["version"] = version
        conf_path.write_text(
            json.dumps(conf, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"* tauri.conf.json 版本 → {version}")
    cargo_path = ROOT / "src-tauri" / "Cargo.toml"
    cargo = cargo_path.read_text(encoding="utf-8")
    new = re.sub(r'^version = "[^"]+"', f'version = "{version}"', cargo, count=1, flags=re.M)
    if new != cargo:
        cargo_path.write_text(new, encoding="utf-8")
        print(f"* Cargo.toml 版本 → {version}")


WORKERD_NAME = "tavotto-workerd.exe" if sys.platform == "win32" else "tavotto-workerd"


def build_workerd() -> Path:
    """构建 Rust supervisor，返回二进制路径（tavotto.spec 从同一位置取）。

    `TAVOTTO_WORKERD_BIN` 可指到已经构建好的产物（交叉编译 / CI 分步构建时用），
    此时不跑 cargo。两条路都会**确认文件真的在**：桌面产物缺了 workerd 不会
    报错、只会悄悄慢下来，所以这里宁可当场中止也不留下一个「看起来正常」的包。
    """
    prebuilt = os.environ.get("TAVOTTO_WORKERD_BIN")
    if prebuilt:
        exe = Path(prebuilt)
        if not exe.is_file():
            raise SystemExit(f"TAVOTTO_WORKERD_BIN 指向的文件不存在: {exe}")
        print(f"* workerd（沿用现成产物）: {exe}")
        return exe

    if shutil.which("cargo") is None:
        raise SystemExit(
            "找不到 cargo，无法构建 tavotto-workerd（Rust supervisor）。\n"
            "  · 装一次 Rust 工具链：https://rustup.rs\n"
            "  · 或者在别处构建好，用 TAVOTTO_WORKERD_BIN=<路径> 指过来\n"
            "桌面产物必须自带 workerd——缺了它渲染静默回退到 Python 池，"
            "队列合并/超时强杀/取消全部失效，而界面上一点异常都看不出来。"
        )
    run(["cargo", "build", "--release", "--manifest-path", str(ROOT / "workerd" / "Cargo.toml")])
    exe = ROOT / "workerd" / "target" / "release" / WORKERD_NAME
    if not exe.is_file():
        raise SystemExit(f"cargo 跑完了，但产物不在预期位置: {exe}")
    print(f"* workerd: {exe}（{exe.stat().st_size // 1024} KiB）")
    return exe


RUNTIME_DIR = ROOT / "runtime"
RUNTIME_MANIFEST = RUNTIME_DIR / "runtime-manifest.json"
RUNTIME_LOCK = ROOT / "packaging" / "runtime-lock.json"

sys.path.insert(0, str(ROOT / "scripts"))
from build_channel import release_chain_guard  # noqa: E402
from build_worker_runtime import (  # noqa: E402
    BuildError,
    check_runtime_dir,
    diff_collected_runtime,
    runtime_source_dir,
)
from tavotto.engine import brand, buildchannel  # noqa: E402


def _runtime_is_current() -> str:
    """现成的 runtime/ 能不能直接用；能用回空串，不能用回原因。

    判据三条，缺一不可：平台/架构对得上、冒烟真的过了、锁文件没变过。
    前两条与 packaging/tavotto.spec 共用 `check_runtime_dir()`（同一把尺）；
    第三条是本地复用特有的——改了锁文件却复用旧产物，等于「以为换了 numpy
    版本，其实一个字节都没动」，而这种错要到用户报「版本不对」时才发现。
    """
    if not RUNTIME_MANIFEST.is_file():
        return "还没构建过"
    try:
        info = check_runtime_dir(RUNTIME_MANIFEST, require_smoke=True)
    except BuildError as exc:
        return str(exc).splitlines()[0]
    try:
        lock_sha = hashlib.sha256(RUNTIME_LOCK.read_bytes()).hexdigest()
    except OSError as exc:
        return f"读不到锁文件（{exc}）"
    if (info.get("build") or {}).get("lock_sha256") != lock_sha:
        return "锁文件变过了"
    return ""


NOTICES_OUT = ROOT / "build" / "THIRD_PARTY_NOTICES.txt"


def build_notices(skip_runtime: bool) -> None:
    """生成随安装包走的第三方许可声明（issue #182；tauri.conf.json 的 bundle.resources 指向它）。

    发行构建（`TAVOTTO_REQUIRE_RUNTIME=1`）走 `--strict`：闭包解析不全、runtime 没构建、有未登记的
    copyleft 许可证都当场失败，不产出缺一段的声明。本机开发构建（含 `--skip-runtime`）不 strict，
    但仍要生成——Tauri 校验这个资源文件存在。
    """
    strict = os.environ.get("TAVOTTO_REQUIRE_RUNTIME") == "1" and not skip_runtime
    cmd = [
        sys.executable,
        str(ROOT / "scripts" / "ci" / "third_party_notices.py"),
        "--generate",
        str(NOTICES_OUT),
    ]
    if strict:
        cmd.append("--strict")
    sites = sorted((RUNTIME_DIR / "Lib").glob("site-packages")) + sorted(
        (RUNTIME_DIR / "lib").glob("python*/site-packages")
    )
    if sites:
        cmd += ["--runtime-site", str(sites[0])]
    run(cmd)


def build_runtime(skip: bool, force: bool) -> None:
    """构建（或复用）内置渲染 runtime。

    `--skip-runtime` 是**开发态**的省时开关：产物照样能跑，只是渲染会回退到
    机器上已有的 Python。发行构建绝不能用它——CI 那边还会加
    `TAVOTTO_REQUIRE_RUNTIME=1`，spec 会当场把没有 runtime 的包拦下来。
    """
    if skip:
        print("* --skip-runtime：不构建内置 runtime（产物将依赖机器上已有的 Python，**不可发行**）")
        return
    if not force:
        why = _runtime_is_current()
        if not why:
            info = json.loads(RUNTIME_MANIFEST.read_text(encoding="utf-8"))
            print(
                f"* 内置 runtime（复用现成的）: {info['platform']['os']}/"
                f"{info['platform']['arch']}  Python {info['python']['version']}"
            )
            return
        print(f"* 内置 runtime 需要重建：{why}")
    run([sys.executable, str(ROOT / "scripts" / "build_worker_runtime.py"), "--clean"])


#: 与 `scripts/stage_private_python.BUNDLE_DIR` 同一个目录（`tests/test_private_python_bundle.py` 钉着）：
#: 不 import 那个脚本——它会把 `tavotto` 包拉进构建脚本的进程。
PRIVATE_PYTHON_BUNDLE = ROOT / "build" / "private-python-bundle"


def stage_private_python(skip: bool) -> None:
    """私有 Python 归档（ADR 0111）：本目标那份 pbs install_only，sha256 按锁校验后备进
    `build/private-python-bundle/`，tavotto.spec 收进 `_internal/private-python/`。

    `--skip-private-python` 要**删掉**上一次备好的那份：spec 只看目录在不在（`check_bundle()`），
    光不调备料脚本的话，旧归档照样被收进包里——或者是另一个目标的那份、让打包当场失败（Codex #743 P2）。
    """
    if skip:
        if PRIVATE_PYTHON_BUNDLE.exists():
            shutil.rmtree(PRIVATE_PYTHON_BUNDLE)
        print(
            "* --skip-private-python：不附带私有 Python 归档（无 Python 的机器上一键修复会联网下载）"
        )
        return
    run([sys.executable, str(ROOT / "scripts" / "stage_private_python.py")])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--skip-tauri", action="store_true", help="只构建前端与 sidecar，不打 Tauri 壳")
    ap.add_argument(
        "--skip-runtime",
        action="store_true",
        help="不构建内置渲染 runtime（开发态省时；产物不可发行）",
    )
    ap.add_argument(
        "--rebuild-runtime",
        action="store_true",
        help="强制重建内置 runtime，即使现成的看起来是对的",
    )
    ap.add_argument(
        "--skip-private-python",
        action="store_true",
        help="不附带私有 Python 归档（开发态省时；发行构建开 TAVOTTO_REQUIRE_PRIVATE_PYTHON=1 会拒绝）",
    )
    ap.add_argument(
        "--bundles",
        default="app,dmg" if sys.platform == "darwin" else "nsis",
        help="Tauri bundler 目标（默认按平台）",
    )
    ap.add_argument(
        "--channel",
        choices=buildchannel.PRODUCT_CHANNELS,
        default=buildchannel.PRODUCT_STABLE,
        help="产品通道（ADR 0234）：beta 打出与正式版并存的「Tavotto Beta」",
    )
    args = ap.parse_args()
    # 一个开关管两侧：sidecar 的标记（spec 读这个变量）与壳的叠加配置（下面的 --config），不可能只改一半
    os.environ[buildchannel.ENV_PRODUCT_CHANNEL] = args.channel
    app_name = brand.display_name(args.channel)

    # 发行链不许声明验收构建（engine/buildchannel.py）：验收产物只许出自 CI 的 e2e 腿
    release_chain_guard()
    version = read_version()
    print(f"* Tavotto {version}")
    sync_version(version)

    run([sys.executable, str(ROOT / "scripts" / "build_frontend.py")])
    # 画布（MCP App UI）：`tavotto-cli mcp` 带上它，宿主里的内嵌画布才在；构建物不进库（ADR 0043），
    # tavotto.spec 只收与本次源码一致的这一份
    run([sys.executable, str(ROOT / "scripts" / "build_mcp_widget.py")])
    build_workerd()
    build_runtime(args.skip_runtime, args.rebuild_runtime)
    # 批准字体（U10，ADR 0060 / 0072）：不进 git，按 allowlist 的 sha256 取到 src/tavotto/resources/fonts/，
    # tavotto.spec 的 `resources/` datas 整棵带走；spec 自己还会再核一遍，缺了拒绝打包。
    run([sys.executable, str(ROOT / "scripts" / "fetch_fonts.py")])
    run([sys.executable, str(ROOT / "scripts" / "fetch_fonts.py"), "--check"])
    stage_private_python(args.skip_private_python)
    build_notices(args.skip_runtime)
    run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            str(ROOT / "packaging" / "tavotto.spec"),
            "--noconfirm",
        ]
    )

    sidecar = ROOT / "dist" / "Tavotto" / (app_name + (".exe" if sys.platform == "win32" else ""))
    if not sidecar.is_file():
        raise SystemExit(f"sidecar 产物缺失: {sidecar}")
    # spec 里那条 binaries 真的落到 _internal/ 了没有——这一步只花一次 stat，
    # 却挡住了「打包器换了版本、落点变了」这种发出去才发现的回归
    packed = sidecar.parent / "_internal" / WORKERD_NAME
    if not packed.is_file():
        raise SystemExit(
            f"sidecar 里没有 workerd: {packed}\n"
            "  packaging/tavotto.spec 的 binaries 落点与 "
            "engine/workerd_client.find_workerd() 对不上了。"
        )

    # 发出去的 runtime 必须就是构建时冒烟过的那一份，逐字节。PyInstaller 6 会把 Analysis datas 里的
    # Mach-O / PE 改判成 BINARY 并改写、把依赖复制到 `_internal/` 顶层（macOS 多出 ≈ 48 MB；Windows #1051），
    # spec 因此在 Analysis 之后以 DATA 加入——这里量的是打包器真产出的字节，不是 spec 怎么写。
    runtime_src = runtime_source_dir(ROOT)
    if (runtime_src / "runtime-manifest.json").is_file():
        changed = diff_collected_runtime(runtime_src, sidecar.parent / "_internal" / "runtime")
        if changed:
            raise SystemExit(
                f"打包后的内置 runtime 与 {runtime_src} 不一致（{len(changed)} 处），例如：\n  "
                + "\n  ".join(changed[:10])
                + "\n  多半是 runtime 又被交给了 Analysis（packaging/tavotto.spec 文件头说明 3）。"
            )
        print(f"* 内置 runtime：与 {runtime_src} 逐字节一致")

    # console 版 CLI 同理**缺了就中止**：少了它，装完的桌面版功能一样不缺，
    # 只有「Codex 插件找不到 Tavotto」这一种表现，而那要等用户装完才发现。
    cli = sidecar.parent / ("tavotto-cli.exe" if sys.platform == "win32" else "tavotto-cli")
    if not cli.is_file():
        raise SystemExit(
            f"sidecar 目录里没有 console 版 CLI: {cli}\n"
            "  packaging/tavotto.spec 的第二个 EXE 落点与 "
            "engine/locate.CLI_NAME 对不上了。"
        )
    # 装完的机器上安装器跑的就是这一条；在这儿先跑一次，把「打出来的 CLI 起不来」
    # 挡在发布之前（真产物、真 argv、真 JSON，不是对源码的断言）。
    probe = subprocess.run(
        [str(cli), "doctor", "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    tail = (probe.stdout or probe.stderr or "").strip().splitlines()
    try:
        report = json.loads(tail[-1]) if tail else {}
    except ValueError:
        report = {}
    if not report.get("cli"):
        raise SystemExit(
            f"tavotto-cli 自检没过（退出码 {probe.returncode}）:\n"
            f"  stdout: {(probe.stdout or '').strip()[:400]}\n"
            f"  stderr: {(probe.stderr or '').strip()[:400]}"
        )
    print(f"* tavotto-cli: {cli}（doctor 自检通过，协议 v{report.get('protocol')}）")

    # 冻结产物里 OpenSSL 必须能加载（#1051）：`doctor` 不 import ssl，所以上面那条挡不住「_ssl 与 libcrypto 不配套」，
    # 而那种包一启动（app 的 import 链里有 ssl）就崩。真产物、真加载。
    ssl_probe = subprocess.run(
        [str(cli), "--ssl-selftest"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if ssl_probe.returncode != 0:
        raise SystemExit(
            f"tavotto-cli --ssl-selftest 失败（退出码 {ssl_probe.returncode}）：\n"
            f"  stdout: {(ssl_probe.stdout or '').strip()[:400]}\n"
            f"  stderr: {(ssl_probe.stderr or '').strip()[-800:]}\n"
            "  多半是 _ssl 与收进包的 libcrypto/libssl 版本不配套（#1051，见 scripts/frozen_ssl_gate.py）。"
        )
    print(f"* tavotto-cli: ssl 自检通过（{(ssl_probe.stdout or '').strip()}）")
    # 真产物自报「发行构建」（engine/buildchannel.py）：主语是刚打出来的 sidecar，不是 spec 怎么写。
    # 标记缺失也报 release（fail closed），所以这里只可能在「验收标记被带进发行链」时红。
    probe = subprocess.run(  # noqa: S603
        [str(cli), "--build-channel-selftest"], capture_output=True, text=True, timeout=120
    )
    if probe.returncode != 0 or probe.stdout.strip() != "release":
        raise SystemExit(
            f"tavotto-cli 报告本包不是发行构建（退出码 {probe.returncode}，输出 {probe.stdout.strip()!r}）："
            "发行链产物必须是发行构建，见 engine/buildchannel.py"
        )

    # 真产物自报产品通道：测试版的标记没带上时会报 stable——那种包会用正式版的数据目录，绝不能打出去
    want = f"{args.channel} {brand.desktop_bundle_id(args.channel)}"
    probe = subprocess.run(  # noqa: S603
        [str(cli), "--product-channel-selftest"], capture_output=True, text=True, timeout=120
    )
    if probe.returncode != 0 or probe.stdout.strip() != want:
        raise SystemExit(
            f"tavotto-cli 报告的产品通道不对（退出码 {probe.returncode}，输出 {probe.stdout.strip()!r}，应为 {want!r}）"
        )

    # PyNaCl 的原生 CFFI 依赖只有成品里真验签才能验证，doctor 不触发它。
    journal_probe = subprocess.run(
        [str(cli), "--journal-selftest"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    if journal_probe.returncode != 0:
        raise SystemExit(
            f"tavotto-cli --journal-selftest 失败（退出码 {journal_probe.returncode}）：\n"
            f"  stdout: {(journal_probe.stdout or '').strip()[:400]}\n"
            f"  stderr: {(journal_probe.stderr or '').strip()[-800:]}\n"
            "  检查 PyNaCl 的 nacl._sodium 与 _cffi_backend 是否都已进入成品。"
        )
    print(f"* tavotto-cli: {(journal_probe.stdout or '').strip()}")

    # `tavotto run` 的**打包闭包复核**（ADR 0021）。`runcli` / `runspec` /
    # `runcodes` 这几个模块是靠 PyInstaller 的字节码分析被收进去的——与
    # `handoff` / `codexinstall` 同一条既有路径，spec 里没有它们的名字。
    # 那条路径一向可靠，但"一向可靠"不是证据：漏收的表现不是构建失败，
    # 是装完的机器上 `tavotto run` 报 ModuleNotFoundError，而在源码树上
    # 永远复现不了。
    #
    # 这里只跑**不起任何子进程**的两条：`run --help`（退出 0）与一条故意的
    # 用法错误（退出 2）。第二条比第一条值钱——它证明的不只是"模块在"，
    # 还有 `runcodes` 的码表与退出码闭集真的被打进去了（help 不碰它们）。
    #
    # `want_stream` 是 issue #198 的那一条：同一段用法文本，`--help` 是用户
    # **要**的输出（stdout / 退 0），用法错误是用户**没要**的诊断（stderr /
    # 退 2）。**两个流向一起判**——只判一个，下一个人就会把两种情况改成同一个
    # 流向。判在这里是因为冻结产物上流的接管方式与源码树不同（PyInstaller 的
    # console 壳），`tests/native/test_run_cli_integration.py` 那份看不见它。
    cases = (
        ([str(cli), "run", "--help"], 0, "stdout"),
        ([str(cli), "run", "python", "x.py"], 2, "stderr"),
    )
    for argv, want, want_stream in cases:
        probe = subprocess.run(
            argv, capture_output=True, text=True, encoding="utf-8", errors="replace"
        )
        detail = (
            f"  stdout: {(probe.stdout or '').strip()[:400]}\n"
            f"  stderr: {(probe.stderr or '').strip()[:400]}\n"
        )
        if probe.returncode != want:
            raise SystemExit(
                f"tavotto-cli {' '.join(argv[1:])} 退出码 {probe.returncode}，应为 {want}：\n"
                f"{detail}"
                "  多半是 engine/runcli.py 及其闭包没被 PyInstaller 收进去"
                "（packaging/tavotto.spec 的 hiddenimports）。"
            )
        other = "stderr" if want_stream == "stdout" else "stdout"
        if not (getattr(probe, want_stream) or "").strip():
            raise SystemExit(
                f"tavotto-cli {' '.join(argv[1:])} 什么都没写进 {want_stream}（issue #198）：\n{detail}"
            )
        if (getattr(probe, other) or "").strip():
            raise SystemExit(
                f"tavotto-cli {' '.join(argv[1:])} 写进了 {other}，那条流不该有东西"
                f"（issue #198）：\n{detail}"
            )
    print("* tavotto-cli run: --help（stdout/0）与用法错误（stderr/2）都对，闭包完整")

    n = write_install_manifest(sidecar.parent)
    print(f"* 安装文件清单：{n} 个文件 → {INSTALL_MANIFEST_NAME}")

    if args.skip_tauri:
        print("* --skip-tauri：到此为止")
        return

    # CLI 版本钉死：src-tauri/windows/installer.nsi 是按这个版本的上游模板
    # 打的品牌补丁，模板与打包器必须同源（升级时两处一起动，见模板头注释）
    # Windows 上 pnpm 是 pnpm.cmd：CreateProcess 不按 PATHEXT 找，要先解析成全路径（build_frontend.py 同）
    cmd = [
        shutil.which("pnpm") or "pnpm",
        "dlx",
        "@tauri-apps/cli@2.11.4",
        "build",
        "--bundles",
        args.bundles,
    ]
    # tauri.conf.json 里 createUpdaterArtifacts 常开（发行链要它），但打包器
    # 一开它就要用 minisign 私钥签名——本机开发通常没有那把钥匙。没有就地关掉，
    # 而不是让每个开发者为了跑一次构建去配发行密钥。
    if not os.environ.get("TAURI_SIGNING_PRIVATE_KEY"):
        print("* 没有 TAURI_SIGNING_PRIVATE_KEY：本次不产出更新包（安装包照打）")
        # 走文件，不走内联 JSON：pnpm.cmd 经 cmd.exe 转一道，引号会被拆坏
        no_updater = ROOT / "build" / "tauri-no-updater.json"
        no_updater.parent.mkdir(exist_ok=True)
        no_updater.write_text('{"bundle":{"createUpdaterArtifacts":false}}', encoding="utf-8")
        cmd += ["--config", str(no_updater)]
    arch_config = tauri_arch_config()
    if arch_config:
        print(f"* macOS x86_64：叠 {INTEL_TAURI_CONFIG.name}（最低系统 15.0）")
    cmd += arch_config
    cmd += tauri_channel_config(args.channel)
    run(cmd)
    out = ROOT / "src-tauri" / "target" / "release" / "bundle"
    if sys.platform == "darwin":
        # tauri 把 dist/Tavotto 里的符号链接复制成了真文件（同一份库在 .app 里存 2～3 次）；还原回去。
        # 发行链在 CI 里于签名前做同一件事（desktop-tauri.yml「还原符号链接」）。
        # 不写死 Tavotto.app：beta 等改了 productName 的构建叫别的名字。找不到就当场失败，不静默跳过
        apps = sorted((out / "macos").glob("*.app"))
        if len(apps) != 1:
            sys.exit(
                f"* 还原符号链接：{out / 'macos'} 下应恰有一个 .app，实际 {[a.name for a in apps]}"
            )
        app = apps[0]
        run(
            [
                sys.executable,
                str(ROOT / "scripts" / "relink_macos_symlinks.py"),
                "relink",
                "--src",
                str(ROOT / "dist" / "Tavotto"),
                "--app",
                str(app),
            ]
        )
        run(
            [
                sys.executable,
                str(ROOT / "scripts" / "relink_macos_symlinks.py"),
                "check",
                "--app",
                str(app),
            ]
        )
        # 换链接会破坏 Tauri 已打上的 adhoc 签名封存（Codex #1728）：本地这条路自己重签一遍并验收。
        # 发行链在「还原符号链接」之后另有正式签名 / 公证 / 打 dmg，不走这里。
        codesign = str(ROOT / "scripts" / "codesign_macos.py")
        run(
            [
                sys.executable,
                codesign,
                "sign",
                "--app",
                str(app),
                "--identity",
                "-",
                "--entitlements",
                str(ROOT / "packaging" / "entitlements.plist"),
            ]
        )
        run([sys.executable, codesign, "verify", "--app", str(app)])
        # Tauri 的 dmg 打在还原之前（里面是带重复、签名已失效的旧 .app）：用还原并重签后的 .app 重打同名 dmg
        if "dmg" in args.bundles.split(","):
            for stale in sorted((out / "dmg").glob("*.dmg")):
                stale.unlink()
                run(
                    [
                        "hdiutil",
                        "create",
                        "-volname",
                        app.stem,
                        "-srcfolder",
                        str(app),
                        "-format",
                        "UDZO",
                        "-ov",
                        str(stale),
                    ]
                )
                print(f"* 重打 dmg（还原后的 .app；朴素版式，品牌安装界面只在发行链）: {stale}")
    print(f"* 产物目录: {out}")


#: Intel 腿叠在 tauri.conf.json 上的配置（最低 macOS 15.0；ADR 0072 §2）。**与 desktop-tauri.yml 同一个文件**：
#: CI 与本地构建走同一条判据，不然本地 Intel 构建拿到的是 Apple Silicon 的 14.0（Codex #539）。
INTEL_TAURI_CONFIG = ROOT / "src-tauri" / "tauri.intel.conf.json"


#: 测试版叠在 tauri.conf.json 上的配置（标识、应用名、图标、不带更新地址；ADR 0234）
BETA_TAURI_CONFIG = ROOT / "src-tauri" / "tauri.beta.conf.json"


def tauri_channel_config(channel: str) -> list[str]:
    """按产品通道挑叠加配置：正式版什么都不叠。"""
    return ["--config", str(BETA_TAURI_CONFIG)] if channel == buildchannel.PRODUCT_BETA else []


def tauri_arch_config(system: str | None = None, machine: str | None = None) -> list[str]:
    """按目标平台挑 Tauri 的叠加配置：只有 macOS x86_64 叠 Intel 那份；其余（Apple Silicon、Windows）用默认。"""
    system = sys.platform if system is None else system
    machine = (platform.machine() if machine is None else machine).lower()
    if system == "darwin" and machine in ("x86_64", "amd64"):
        return ["--config", str(INTEL_TAURI_CONFIG)]
    return []


if __name__ == "__main__":
    main()
