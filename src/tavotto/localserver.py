"""本机 WSGI server：bind 与 listen 之间**不做任何名字解析**。

浏览器模式（`app.main`）与桌面 sidecar（`desktop.SidecarServer`）起 HTTP 服务
都从这里拿 server；werkzeug 的 `make_server` / Flask 的 `app.run` 不再直接用。

缺陷：`werkzeug.serving.BaseWSGIServer` 继承 `http.server.HTTPServer`，而
`HTTPServer.server_bind` 在 `socket.bind` **之后**、`listen` **之前**调
`socket.getfqdn(host)`——按 127.0.0.1 反查主机名去填一个没人读的 `server_name`
（werkzeug 的 `make_environ` 用的是 `server_address[0]`，Flask 读的是自己的
`SERVER_NAME` 配置）。反向 DNS 无回音的机器上这一步卡 30–60 s：离线、公司 DNS
不答 PTR、部分 VPN，以及 GitHub 的 macOS runner。此间端口**已 bind、未 listen**，
而 macOS 对这种端口的 SYN 是丢掉不是 RST——连上来的不是 refused 而是
timed out，浏览器 / 桌面壳 / CLI 的就绪探测全部干等，用户看到的是首开莫名
多等半分钟。证据：PR #376 首跑（run 35024490379）`package (macos-latest, 3.13)`
的 `ready_seconds` = 35.78 s（Linux 0 / Windows 2）；诊断 run 35028309531 的桩日志
停在「socket 已 bind（还没 listen）；getfqdn 前」之后 15 s 无下一行；CI00 基线里
macOS 起服务那步 48 s vs 其它腿 13 s。werkzeug 3.1.8 没有覆写 `server_bind`，
`make_server` 也不接受自定义类——所以这里自己继承一层。

修法：`server_bind` 只调 `socketserver.TCPServer.server_bind`（bind），
`server_name` 直接填 host，`server_port` 照旧——两个属性都保留，只是不再反查。
请求输入流在大额读取前判断 EOF。线程模型、`WSGIRequestHandler` 的 HTTP/1.1 处理、
`passthrough_errors`、EADDRINUSE 的报错与退出全部沿用父类。
"""

from __future__ import annotations

import io
import os
import socket
import socketserver
from collections.abc import Callable

from flask import Flask
from werkzeug.serving import ThreadedWSGIServer, WSGIRequestHandler


def bind_options(os_name: str = os.name, *, exclusive: bool) -> tuple[str, ...]:
    """本机 socket bind 之前要设的 `SOL_SOCKET` 选项名——**平台策略只在这一处**（#650 / QA STATE-08-B1）。

    * **POSIX：`SO_REUSEADDR`**。上一个实例刚退出留下的 TIME_WAIT（macOS 实测约 31 s）挡不住它；不带的话同端口
      重启会被顺延到下一个端口，浏览器按源存的 localStorage（「上次文档」）换了源就读不到。POSIX 上它**不**允许与
      正在 listen 的 socket 共用端口，排他性不受影响。
    * **Windows：绝不带 `SO_REUSEADDR`**——那里它的语义是「允许与正在 listen 的 socket 共用端口」：两个同时启动的
      实例都带它的话**两个都 bind 得上**，占端口就不再是裁判（Codex #651 P1）；探测带它会把别的程序正占着的端口
      判成空闲。Windows 的 bind 本来就不被 TIME_WAIT 挡住，不需要它。
      `exclusive=True`（要 listen 的 socket）再加 `SO_EXCLUSIVEADDRUSE`：别的 socket 即使带 `SO_REUSEADDR`
      也 bind 不上这个端口。探测（`exclusive=False`）只问「此刻有没有人」，不加。

    回的是名字而不是常量：`SO_EXCLUSIVEADDRUSE` 只在 Windows 的 `socket` 模块里有，名字让策略在任何平台都能被单测。
    """
    if os_name != "nt":
        return ("SO_REUSEADDR",)
    return ("SO_EXCLUSIVEADDRUSE",) if exclusive else ()


def apply_bind_options(sock: socket.socket, *, exclusive: bool) -> None:
    """按 `bind_options` 给一个还没 bind 的 socket 设选项（这个平台没有的常量跳过）。"""
    for name in bind_options(exclusive=exclusive):
        opt = getattr(socket, name, None)
        if opt is not None:
            sock.setsockopt(socket.SOL_SOCKET, opt, 1)


class _SocketReader(io.BufferedReader):
    """EOF on a blocking socket need not allocate the requested bytes."""

    def read(self, size=-1, /):
        # Werkzeug drains request data in large reads after sending a response.
        # The peer has usually closed its write side. Peek in the same buffer:
        # real request bodies still get normal read(n) semantics, even if split.
        if size is not None and size > io.DEFAULT_BUFFER_SIZE and not self.peek(1):
            return b""
        return super().read(size)


class _LocalRequestHandler(WSGIRequestHandler):
    # StreamRequestHandler opens an unbuffered socket so there is just one
    # reader for the request line, headers, body and final drain.
    rbufsize = 0

    def setup(self) -> None:
        super().setup()
        self.rfile = _SocketReader(self.rfile)


class LocalWSGIServer(ThreadedWSGIServer):
    """`ThreadedWSGIServer`，但 bind → listen 之间不解析主机名，socket 选项走 `bind_options`。"""

    #: 不让 socketserver 按类属性设 `SO_REUSEADDR`（它在 Windows 上也设）：选项由 `apply_bind_options` 按平台定
    allow_reuse_address = False

    def __init__(self, host, port, app, handler=None, *args, **kwargs):
        request_handler = _LocalRequestHandler if handler is None else handler
        super().__init__(host, port, app, request_handler, *args, **kwargs)

    def server_bind(self) -> None:
        # 跳过 http.server.HTTPServer.server_bind 里的 socket.getfqdn(host)：
        # 直接调 TCPServer 那层做 bind，再把 HTTPServer 会填的两个属性填上。
        apply_bind_options(self.socket, exclusive=True)
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = host
        self.server_port = port


def claim(host: str, port: int) -> socket.socket:
    """先把浏览器模式的端口 bind + listen 下来，拿着它做完启动再起服务（#650）；占不到抛 `OSError`。

    为什么要先占：`app.main()` 在端口复用判定之后、起服务之前还要做秒级的启动（预热 PDF 后端、开项目）。
    只**探**不**占**的话，两个几乎同时启动的实例会探到同一个空闲端口、各自启动几秒，后 bind 的那个
    EADDRINUSE 退出——而不是认出端口上已经是 Tavotto、走复用。占住之后，这个端口在启动期间对别的实例
    就是「有人在 listen」：它们的复用探测连得上，等到这边起服务就答。

    socket 选项与 `LocalWSGIServer` 自己 bind 时同一份（`apply_bind_options(exclusive=True)`：POSIX 上
    `SO_REUSEADDR`，Windows 上 `SO_EXCLUSIVEADDRUSE`、绝不带 `SO_REUSEADDR`——否则 Windows 上两个同时 claim 都会成功）。
    交给 `serve_browser` 之后 werkzeug 经 `fd=` 接管：不再 setsockopt、不再 bind，选项随 socket 本身走。
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        apply_bind_options(sock, exclusive=True)
        sock.bind((host, port))
        sock.listen(LocalWSGIServer.request_queue_size)
    except BaseException:
        sock.close()
        raise
    return sock


def serve_browser(
    app: Flask,
    host: str,
    port: int,
    listener: socket.socket | None = None,
    announce: Callable[[], None] | None = None,
) -> None:
    """浏览器模式的服务循环：与 `app.run(host, port, threaded=True)` 逐项等价。

    `app.run` → `run_simple` 今天实际做的事，逐项对照：

    * 启动横幅（`Serving Flask app` / `Debug mode: off`）——**不打**，见下面 `log_startup` 那条；
    * `threaded=True` → `ThreadedWSGIServer`——`LocalWSGIServer` 继承它；
    * `request_handler=None` → `WSGIRequestHandler`，多线程下 HTTP/1.1；
      `passthrough_errors=False`；`ssl_context=None`——全是父类默认值；
    * `srv.log_startup()`（`Running on …` + 红色开发服务器警告）与 `Press CTRL+C to quit`——
      **不打**，换成调用方的 `announce()`（server 已 listen 之后、`serve_forever` 之前）。原来那几行是
      终端上最后、最显眼的输出，而最像链接的 `Running on …` 不带 `#dnonce=`、登录不了，真正的登录地址
      被埋在它们上面（Ubuntu 经 SSH 的用户找不到链接，2026-10-22）。本机单用户服务，那条警告也只会吓人；
      要打印什么由 `launchhint.ready_banner` 一处决定；
    * `serve_forever()` 吞 KeyboardInterrupt、退出时 `server_close()`——沿用；
    * debug / reloader / debugger：`app.run` 只在 `FLASK_DEBUG` 环境变量或
      `app.debug` 为真时才开，产品两者都不设，这里**固定关**——不再因为用户
      shell 里碰巧有 `FLASK_DEBUG=1` 就把 werkzeug 的调试器挂到产品上；
    * `WERKZEUG_SERVER_FD` 环境变量 + 监听 socket 置 inheritable：只服务
      reloader 的子进程接管，产品没有 reloader，不做；
    * `.env` / `.flaskenv` 加载：python-dotenv 不是依赖，从来没有生效过，不做；
    * `FLASK_RUN_FROM_CLI` 守卫：只对 `flask run` 有意义，产品入口不是它，不做。

    `listener` 是 `claim()` 先占下的监听 socket（werkzeug 的 `fd=` 接管，reloader 用的同一条路）：
    server 从它 dup 一份，这里的原件随即关掉。没有就照旧自己 bind（占不到时 werkzeug 报错退出）。
    """
    if listener is None:
        srv = LocalWSGIServer(host, port, app)
    else:
        srv = LocalWSGIServer(host, port, app, fd=listener.fileno())
        listener.close()
        # fd 路径不走 server_bind：把 HTTPServer 会填的两个属性照 `server_bind` 那样填上
        srv.server_name = host
        srv.server_port = srv.port
    if announce is not None:
        announce()
    srv.serve_forever()
