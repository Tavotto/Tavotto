"""本机会话凭据文件与客户端助手（纯标准库——Flask 父进程与 handoff 共用）。

浏览器模式的服务端启动时把一份**本机 API 凭据**写进数据目录
（`data_dir()/session/port-<端口>.json`，目录 0700、文件 0600）：

    {"port": 5089, "pid": 12345, "secret": "<256-bit 随机>", "created": ...}

这份文件是「同一个用户的本机进程」的身份证明——能读到它的进程本来就能读
用户的任何文件，网页（含 DNS rebinding 页面）读不到。持有 secret 的调用方
有两条路：

1. 请求头 `X-Tavotto-Auth: <secret>`——CLI / 冒烟脚本 / `tavotto open`
   直接带上即可通过认证（见 tavotto/security.py 的 guard）。
2. `POST /api/session/relaunch {"secret": ...}` 换一枚一次性 nonce，
   拼成 `http://127.0.0.1:<port>/#dnonce=<nonce>` 交给浏览器——第二次
   `tavotto` 启动「把浏览器指过去」的实例复用走的就是这条（安全的
   token 交接，不是裸探测端口）。

服务端退出时删除文件；publish 时顺手清掉遗留的陈旧文件。桌面 sidecar
**不写**这份**完整**凭据——它的端口（壳建议、sidecar 实绑）与 nonce 由 Tauri 壳经 stdin 管道 / 握手文件交接，
磁盘上不应有能换 relaunch nonce、能调任何端点的 secret。

桌面 sidecar 只写另一份**范围受限**的文件（ADR 0008 修订 2026-10-16、ADR 0131 第六节）：

    data_dir()/session/handoff-status-<端口>.json（目录 0700、文件 0600）
    {"port": ..., "pid": ..., "token": "<256-bit 随机，与 nonce / secret 无关>",
     "scope": "handoff_render_status", "created": ...}

这个 token **只**在 `GET /api/handoff/render-status` 与 `GET /api/handoff/open-projects` 上有效
（security.py 的 guard 按路径 + 方法限定），换不到 relaunch nonce，调任何其它端点都是 401。用途：让 `tavotto open`
查「某项目某 stem 最近一次渲染成功与否」；让 MCP 进程在宿主给了空文件夹时问「桌面此刻开着哪些项目」（ADR 0009 §1c）。
"""

from __future__ import annotations

import http.client
import json
import os
import stat
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from . import atomicio, config, procalive

AUTH_HEADER = "X-Tavotto-Auth"
RELAUNCH_PATH = "/api/session/relaunch"
#: 交接状态查询端点——scoped token 唯一能打的路径（security.py 的 guard 与此同源）
HANDOFF_STATUS_PATH = "/api/handoff/render-status"
#: 此刻在桌面里打开着的项目（只读，scoped token 的第二个可用端点；ADR 0009 §1c）。
#: 回 `{"projects": [绝对路径…], "default": 路径 | null}`，没有别的字段。
OPEN_PROJECTS_PATH = "/api/handoff/open-projects"
#: scoped token 能打的 GET 端点（security.py 的 guard 与此同源）
STATUS_SCOPED_PATHS = (HANDOFF_STATUS_PATH, OPEN_PROJECTS_PATH)
OPEN_PROJECTS_MAX_RESPONSE_BYTES = 256 * 1024
STATUS_SCOPE = "handoff_render_status"
_STATUS_PREFIX = "handoff-status-"
_STALE_AFTER_S = 30 * 24 * 3600  # 陈旧文件清理阈值（正常退出会删，这是兜底）


def session_dir() -> str:
    return os.path.join(str(config.data_dir()), "session")


def session_file_path(port: int) -> str:
    return os.path.join(session_dir(), f"port-{int(port)}.json")


@contextmanager
def _file_changes(directory: str):
    """让发布、清旧和退出撤销共享同一把跨进程锁。读者只看原子发布后的文件。"""
    from . import layoutsession

    deadline = time.monotonic() + layoutsession.LOCK_TIMEOUT_S
    fd = layoutsession.acquire_file_lock(Path(directory) / "credentials.lock", deadline)
    try:
        yield
    finally:
        layoutsession.release_file_lock(fd)


def _publish(path: str, payload: dict) -> str:
    d = os.path.dirname(path)
    os.makedirs(d, mode=stat.S_IRWXU, exist_ok=True)
    try:
        os.chmod(d, stat.S_IRWXU)
    except OSError:
        pass
    # 从创建起就是私有文件，不能截断此前留下的固定 .tmp 或继承它的权限。
    fd, tmp = tempfile.mkstemp(dir=d, prefix=os.path.basename(path) + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f)
        with _file_changes(d):
            atomicio.retry_windows_replace(lambda: os.replace(tmp, path))
            # 先发布成功再清旧。即使切换桌面 / 浏览器模式，端口也只能有一个监听者。
            _prune_stale(d, os.path.basename(path), payload["port"])
    except BaseException:
        try:
            atomicio.unlink_owned(tmp)
        except OSError:
            pass
        raise
    return path


def _withdraw(path: str, key: str, expected: str | None) -> None:
    """端口可能已由新实例接手。只删除本进程在本次会话发布的那一份。"""
    if not expected:
        return
    try:
        with _file_changes(os.path.dirname(path)):
            data = _record(path)
            if data is not None and data.get("pid") == os.getpid() and data.get(key) == expected:
                atomicio.unlink_owned(path)
    except (OSError, ValueError):
        pass


def publish_secret(port: int, secret: str) -> str:
    """原子写入本机 API 凭据文件，返回路径。POSIX 上目录 0700、文件 0600；
    Windows 没有等价位，但文件在用户 profile 下，ACL 天然限本人。"""
    payload = {"port": int(port), "pid": os.getpid(), "secret": secret, "created": time.time()}
    return _publish(session_file_path(port), payload)


def remove_secret(port: int, *, expected: str | None) -> None:
    _withdraw(session_file_path(port), "secret", expected)


def read_secret(port: int) -> str | None:
    """读该端口实例的本机 API 凭据；没有 / 读不懂一律 None（不是错误——
    对面可能是老版本或 --insecure-no-auth 的实例）。"""
    try:
        with open(session_file_path(port), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError, RecursionError):
        return None
    secret = data.get("secret") if isinstance(data, dict) else None
    return secret if isinstance(secret, str) and secret else None


def auth_headers(port: int) -> dict:
    """本机调用方的认证请求头；没有凭据文件时为空 dict（老实例兼容）。"""
    secret = read_secret(port)
    return {AUTH_HEADER: secret} if secret else {}


#: `relaunch_nonce` 的响应体上限：只有一枚 nonce。其余调用方（refresh / readiness / probe 的响应随项目里
#: 脚本、素材数量增长）不设上限，与原来 `urlopen` 的完整读取一致，截断会让合法 JSON 解不开
RELAUNCH_MAX_RESPONSE_BYTES = 64 * 1024


def loopback_request(
    port: int,
    path: str,
    *,
    payload: bytes | None = None,
    headers: dict | None = None,
    timeout: float,
    max_bytes: int | None = None,
) -> tuple[int, bytes]:
    """对 `127.0.0.1:<port>` 发一次请求，返回 (状态码, 响应体)；`payload` 非 None 为 POST，否则 GET。

    带 `X-Tavotto-Auth` / 会话 secret 的本机请求一律走这里，**不用 `urlopen`**：后者按
    `HTTP_PROXY` / `ALL_PROXY` / 系统设置走代理，凭据会连同请求发给代理（#1132）。`HTTPConnection`
    不读任何代理设置；也不跟随重定向（3xx 原样交给调用方）。`max_bytes=None` 完整读取，给了就最多读这么多。失败抛 `http.client.HTTPException` /
    `OSError` / `ValueError`，由调用方按自己的「连不上」语义收敛。
    """
    conn = http.client.HTTPConnection("127.0.0.1", int(port), timeout=timeout)
    try:
        conn.request(
            "GET" if payload is None else "POST", path, body=payload, headers=headers or {}
        )
        resp = conn.getresponse()
        return resp.status, resp.read(max_bytes)
    finally:
        conn.close()


def relaunch_nonce(port: int, timeout: float = 3.0) -> str | None:
    """向已在运行的实例换一枚一次性浏览器 nonce。任何失败都返回 None：
    调用方退回「打开不带 fragment 的地址」，页面侧会给出可操作的提示。"""
    secret = read_secret(port)
    if not secret:
        return None
    try:
        status, raw = loopback_request(
            port,
            RELAUNCH_PATH,
            payload=json.dumps({"secret": secret}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            timeout=timeout,
            max_bytes=RELAUNCH_MAX_RESPONSE_BYTES,
        )
        if not 200 <= status < 300:
            return None
        data = json.loads(raw.decode("utf-8", "replace"))
    except (http.client.HTTPException, OSError, ValueError):
        return None
    nonce = data.get("nonce") if isinstance(data, dict) else None
    return nonce if isinstance(nonce, str) and nonce else None


def status_file_path(port: int) -> str:
    return os.path.join(session_dir(), f"{_STATUS_PREFIX}{int(port)}.json")


def _record(path: str) -> dict | None:
    """读当前用户的单份会话记录。过大、异主、损坏的文件不参与发现或清理。"""
    try:
        st = os.lstat(path)
        if not stat.S_ISREG(st.st_mode) or st.st_size > 4096:
            return None
        if os.name == "posix" and st.st_uid != os.getuid():
            return None
        with open(path, "rb") as stream:
            raw = stream.read(4097)
        if len(raw) > 4096:
            return None
        value = json.loads(raw.decode("utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


def _valid_pid(pid: object) -> bool:
    # 不让损坏的整数溢出 pid_t，或在 Windows 上截断后指向另一个进程。
    return type(pid) is int and 0 < pid <= (0xFFFFFFFF if os.name == "nt" else 0x7FFFFFFF)


def publish_status_token(port: int, token: str) -> str:
    """原子写入**只读交接状态**凭据（scoped，见模块文档），返回路径。权限与 `publish_secret` 相同。"""
    payload = {
        "port": int(port),
        "pid": os.getpid(),
        "token": token,
        "scope": STATUS_SCOPE,
        "created": time.time(),
    }
    return _publish(status_file_path(port), payload)


def remove_status_token(port: int, *, expected: str) -> None:
    _withdraw(status_file_path(port), "token", expected)


def status_credentials() -> list[tuple[int, str]]:
    """扫描 `handoff-status-*.json`，返回 (端口, token)：scope 对、pid 没死的才算。

    读不懂 / 不是本人的 / scope 不对 / pid 已死一律跳过——这是发现，不是校验，
    校验在服务端（token 不对就是 401）。
    """
    d = session_dir()
    try:
        names = sorted(os.listdir(d))
    except OSError:
        return []
    out: list[tuple[int, str]] = []
    for name in names:
        if not (name.startswith(_STATUS_PREFIX) and name.endswith(".json")):
            continue
        data = _record(os.path.join(d, name))
        if data is None or data.get("scope") != STATUS_SCOPE:
            continue
        port, pid, token = data.get("port"), data.get("pid"), data.get("token")
        if not (type(port) is int and 0 < port < 65536 and isinstance(token, str) and token):
            continue
        if (
            name != f"{_STATUS_PREFIX}{port}.json"
            or not _valid_pid(pid)
            or procalive.pid_alive(pid) is False
        ):
            continue
        out.append((port, token))
    return out


def query_open_projects(timeout: float = 1.0) -> list[str] | None:
    """问桌面 sidecar「此刻打开着哪些项目」（`OPEN_PROJECTS_PATH`，scoped 只读 token）。

    返回绝对路径列表（可以是空表：桌面开着但没有项目）；**桌面不可用一律 None**——没有凭据文件、pid 已死、
    连接被拒、超时、非 200（401 / 404 旧桌面）、响应读不懂。永不抛异常；`timeout` 是整次查询的总上限。
    直连回环 socket（`loopback_request`，不走任何代理，token 不外泄）。"""
    deadline = time.monotonic() + max(0.05, float(timeout))
    found: list[str] | None = None
    for port, token in status_credentials():
        left = deadline - time.monotonic()
        if left <= 0:
            break
        try:
            status, raw = loopback_request(
                port,
                OPEN_PROJECTS_PATH,
                headers={AUTH_HEADER: token},
                timeout=left,
                max_bytes=OPEN_PROJECTS_MAX_RESPONSE_BYTES,
            )
            if status != 200:
                continue
            data = json.loads(raw.decode("utf-8", "replace"))
        except (http.client.HTTPException, OSError, ValueError):
            continue
        items = data.get("projects") if isinstance(data, dict) else None
        if not isinstance(items, list):
            continue
        found = [*(found or []), *(x for x in items if isinstance(x, str) and x)]
    return found


def _prune_stale(d: str, published: str, claimed_port: int) -> None:
    """在发布锁内清理已退出进程的凭据。不能仅凭文件老就删除还活着的会话。"""
    try:
        names = os.listdir(d)
    except OSError:
        return
    now = time.time()
    for name in names:
        if name == published or not (
            name.startswith(("port-", _STATUS_PREFIX)) and name.endswith(".json")
        ):
            continue
        path = os.path.join(d, name)
        data = _record(path)
        if data is None:
            continue
        port, pid = data.get("port"), data.get("pid")
        if type(port) is not int or not 0 < port < 65536 or not _valid_pid(pid):
            continue
        if name == f"{_STATUS_PREFIX}{port}.json":
            if data.get("scope") != STATUS_SCOPE or not data.get("token"):
                continue
        elif name != f"port-{port}.json" or not data.get("secret"):
            continue
        try:
            if port == claimed_port:
                # 上一模式的进程可能还在等 worker 退出。它已把这个端口交给本次会话。
                atomicio.unlink_owned(path)
                continue
            alive = procalive.pid_alive(pid)
            if alive is False or (alive is None and now - os.path.getmtime(path) > _STALE_AFTER_S):
                os.unlink(path)
        except OSError:
            pass
