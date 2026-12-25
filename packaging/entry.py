"""独立应用（.app / .exe）的入口。**两个可执行文件共用这一份。**

`packaging/tavotto.spec` 从同一个 Analysis 出两个 exe，只差 console 子系统：

  * `Tavotto(.exe)`  —— `console=False`。双击不弹黑窗；桌面壳启动它当 sidecar。
  * `tavotto-cli(.exe)` —— `console=True`。**外部程序（Codex 插件、安装器、
    编辑器）唯一能当命令行调的那个**：GUI 子系统的 exe 在没有真终端时
    `sys.stdout is None`，下面 `_redirect_streams` 会把输出改道到 app.log，
    调用方 `capture_output` 拿到的是空的 stdout 而不是那行 JSON。

两个 exe 共用同一份 `_internal/`，代价只是多一个 ~1.5 MB 的 bootloader。

窗口化打包（console=False）下没有终端：Windows 上 `sys.stdout` 直接是 None，
一句 `print()` 就是 AttributeError，应用会在用户眼前一声不响地消失。所以这里
先把 stdout/stderr 接到数据目录的日志文件上，再进正常入口——出问题时用户至少
有一份可以发给我们的日志。
"""

import os
import sys

#: macOS 自带、随系统更新维护的 CA 证书包（`security` 钥匙串里的根证书导出）。
MACOS_CA_BUNDLE = "/etc/ssl/cert.pem"


def _ensure_ca_bundle(environ=os.environ, *, platform=sys.platform, exists=os.path.isfile):
    """macOS 冻结父进程找不到任何 CA 时，把 OpenSSL 指到系统证书包（#439）。

    PyInstaller 带走的 libcrypto 里 OPENSSLDIR 是**构建机**上 python.org 框架的
    绝对路径，用户机器上不存在；CPython 在 macOS 上又不读系统钥匙串，于是
    `load_default_certs()` 一张 CA 都装不进来，所有公网 HTTPS 都
    CERTIFICATE_VERIFY_FAILED——遥测按设计静默丢弃，平台指标里整个 macOS 桌面
    版是零。OpenSSL 在**建上下文时**读 `SSL_CERT_FILE`，所以必须在任何 HTTPS
    之前设好；用户自己设了 `SSL_CERT_FILE` / `SSL_CERT_DIR` 的一律不碰。
    Windows 由 CPython 从系统证书库补 CA——但只枚举**已装**的根，缺的根不会按需补装（干净 Windows
    缺 ISRG Root X1，2026-09-28 实测）；私有 Python 下载、遥测投递与检查更新因此都改走
    `engine/tlstrust.py` 的平台原生校验（truststore，macOS 上是 SecTrust），这里的 `SSL_CERT_FILE`
    对这三处不再起作用，留着兜底 truststore 退回 OpenSSL 的情形。Linux 没有桌面版。
    修在打包入口而不是 `engine/telemetry.py`：引擎保持纯标准库、不为冻结态引依赖。
    返回设上的路径（没动就是 None），供测试与日志用。
    """
    if platform != "darwin":
        return None
    if environ.get("SSL_CERT_FILE") or environ.get("SSL_CERT_DIR"):
        return None
    if not exists(MACOS_CA_BUNDLE):
        return None
    environ["SSL_CERT_FILE"] = MACOS_CA_BUNDLE
    return MACOS_CA_BUNDLE


def _redirect_streams() -> None:
    if sys.stdout is not None and sys.stderr is not None:
        return  # 有真终端（比如从命令行启动 .app 里的可执行文件）
    try:
        from tavotto.engine import config

        log_dir = config.data_dir() / "cache"
        log_dir.mkdir(parents=True, exist_ok=True)
        target = open(log_dir / "app.log", "a", encoding="utf-8", errors="replace", buffering=1)
    except OSError:
        target = open(os.devnull, "w", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = target
    if sys.stderr is None:
        sys.stderr = target


def _reopen_child_pipes() -> None:
    """render child 的 stdin / stdout 是它与父进程的协议通道，**不许是 None**。

    Windows 上 `console=False` 的 `Tavotto.exe` 里，PyInstaller 的 bootloader 把 `sys.stdin` / `sys.stdout` /
    `sys.stderr` 设成 None——哪怕父进程（`renderhost`）明明给了管道。桌面版的 sidecar 就是这个 exe，于是
    它以 `--render-child` 自起的 PDFium 子进程一碰 `sys.stdout.buffer` 就 AttributeError，预览与导出报
    `render_child_died`（Codex #539）。`subprocess` 以 `STARTF_USESTDHANDLES` 把管道交给子进程，C 运行时的
    fd 0 / 1 / 2 是好的，在这里按 fd 重新包成流；打不开的（真没有那个句柄）退回 devnull，别让 None 活下去。
    有真终端 / 流本来就在的，一个都不动。
    """
    for fd, name, mode in ((0, "stdin", "r"), (1, "stdout", "w"), (2, "stderr", "w")):
        if getattr(sys, name) is not None:
            continue
        try:
            stream = open(fd, mode, encoding="utf-8", errors="replace", closefd=False)  # noqa: SIM115
        except OSError:
            stream = open(os.devnull, mode, encoding="utf-8")  # noqa: SIM115
        setattr(sys, name, stream)


#: render child 的自起标志（`tavotto.rendercore.renderchild.child_argv()` 在冻结产物里给的形状，ADR 0066 / 0072）。
RENDER_CHILD_FLAG = "--render-child"

#: Windows 离线 R 的 AppContainer 子进程自起标志（`engine/fixtools/winappcontainer.CHILD_FLAG` 的镜像，
#: `tests/test_entry_appcontainer_flag.py` 钉住两者相等）。**先比参数、命中才 import**：`fixtools` 包的 `__init__`
#: 会带进整个修复工具箱，普通启动在 `interpreter` 阶段、日志改道之前不该为一个常量付这份导入（TVD-3HE6）。
WIN_APPCONTAINER_CHILD_FLAG = "--win-offline-r-child"


def _journal_selftest(index_path: str | None = None) -> None:
    """离线验证成品的 Ed25519 闭包；可额外读取一份正式签名目录，不写用户缓存。"""
    from tavotto.engine import journalremote

    # RFC 8032 §7.1 TEST 1（空消息）。固定外部向量避免签名端与验签端同错同过。
    key = bytes.fromhex("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
    sig = bytes.fromhex(
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e065224901555f"
        "b8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b"
    )
    if not journalremote._ed25519_verify(key, b"", sig):
        raise RuntimeError("journal Ed25519 selftest failed: check PyNaCl/_cffi_backend")
    if journalremote._ed25519_verify(key, b"tampered", sig):
        raise RuntimeError("journal Ed25519 selftest accepted a tampered message")
    if index_path is not None:
        from pathlib import Path

        index = journalremote.verify_envelope(Path(index_path).read_bytes())
        catalog = journalremote.Cached(index, {}).catalog
        print(f"journal catalog rev={catalog['catalog_rev']} journals={len(catalog['journals'])}")
    print("journal Ed25519 selftest passed")


def main() -> None:
    # 冻结应用里 sys.path 上没有源码树；datas 把包放在了 _MEIPASS 下
    base = getattr(sys, "_MEIPASS", None)
    if base and base not in sys.path:
        sys.path.insert(0, base)
    # 桌面 sidecar 的启动阶段标记（TVD-DT76）：解释器跑到这里就记一笔，早于 Flask / RenderCore 的 import。
    # 壳握手超时后据此分辨「解释器根本没起来（杀软在扫 / 拦）」与「起来了、卡在后面某一步」。
    from tavotto.engine import startupphase

    if startupphase.enabled():
        startupphase.mark("interpreter")
    # **render child 最先分派**（U10，ADR 0072）：父进程用同一个 exe 加 `--render-child` 起 PDFium 子进程
    # （冻结产物里没有 `-m`），它在 stdin / stdout 上说行分隔 JSON——**不能**先走 `_redirect_streams`
    # （那会把 GUI exe 的管道改道进 app.log，父进程永远收不到响应），也不能进 Flask。
    if sys.argv[1:2] == [RENDER_CHILD_FLAG]:
        _reopen_child_pipes()
        from tavotto.rendercore import renderchild

        sys.exit(renderchild.child_main(sys.argv[2:]))
    if sys.platform == "win32" and sys.argv[1:2] == [WIN_APPCONTAINER_CHILD_FLAG]:
        _reopen_child_pipes()
        from tavotto.engine.fixtools import winappcontainer

        sys.exit(winappcontainer.child_main())
    if sys.argv[1:2] == ["--ssl-selftest"]:
        # 构建后闸门（#1051）：冻结产物里 ssl / hashlib 的 OpenSSL 必须能加载。打出来的 exe 在 import 阶段就崩时，
        # 这条比整套冒烟更早、更直白地失败。
        _reopen_child_pipes()
        import hashlib
        import ssl

        hashlib.sha256(b"x")
        print(ssl.OPENSSL_VERSION)
        sys.exit(0)
    if sys.argv[1:2] == ["--build-channel-selftest"]:
        # 构建后闸门（engine/buildchannel.py）：真产物自己报「我是不是发行构建」；`build_desktop.py` 对 sidecar 断言它为真
        _reopen_child_pipes()
        from tavotto.engine import buildchannel

        print("release" if buildchannel.is_release_build() else "not-release")
        sys.exit(0)
    if sys.argv[1:2] == ["--product-channel-selftest"]:
        # 构建后闸门（ADR 0234）：真产物自己报正式版 / 测试版。标记没带上时测试版会报 stable，`build_desktop.py` 当场拒绝
        _reopen_child_pipes()
        from tavotto.engine import brand

        print(f"{brand.CHANNEL} {brand.desktop_bundle_id()}")
        sys.exit(0)
    if sys.argv[1:2] == ["--journal-selftest"]:
        _reopen_child_pipes()
        if len(sys.argv) > 3:
            sys.exit(2)
        _journal_selftest(sys.argv[2] if len(sys.argv) == 3 else None)
        sys.exit(0)
    if sys.argv[1:2] == ["--private-python-smoke"]:
        _reopen_child_pipes()
        from tavotto.engine import privatepython_smoke

        sys.exit(privatepython_smoke.main())
    _redirect_streams()
    # HTTPS 之前把 OpenSSL 指到系统证书（#541）；render child 不发网络请求，所以放在它的分派之后
    _ensure_ca_bundle()
    # 子命令（open / doctor）只用纯标准库那点逻辑，**在这里就分派掉**：
    # 走 app.main() 会 import Flask + RenderCore + 整个 app.py，而一次交接
    # 一个 HTTP 端点都用不上——那份冷启动全是白付的。
    from tavotto.engine import cli as engine_cli

    # Windows 上冻结的 console exe 被安装器 / Codex 用管道接管时，stdout 退回
    # cp1252/cp936——中文一出现就 UnicodeEncodeError，调用方等的那行 JSON
    # 一个字节都收不到。实现只有一份（engine/cli.py）。
    engine_cli.use_utf8_streams()
    rc = engine_cli.dispatch(sys.argv[1:])
    if rc is not None:
        sys.exit(rc)
    from tavotto.app import main as app_main

    app_main()


if __name__ == "__main__":
    main()
