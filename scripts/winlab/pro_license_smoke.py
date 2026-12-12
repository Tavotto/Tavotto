"""高级版（真实 Pro 授权）Windows Lab 验收（规则 docs/rules/ci/windows-lab.md「高级版真实授权验收（`pro-license-smoke`）」）。

    python scripts/winlab/pro_license_smoke.py --sidecar <Tavotto.exe> --license-src <授权副本目录> --mode copy|seed-refresh \\
        --repo <检出根> --work <一次性目录> --out <结果.json>

由 `agent.run_pro_license_task` 在 Lab 的 venv 里拉起：执行器先装好正式 beta 包、把 Lab 上已有的授权（`device.key` + `token.json`）拷成
`--license-src`；本驱动再把它放进**本次一次性数据目录**的 `license/`，用**包里的 sidecar**（冻结产物）起实例，只经 HTTP 做判断：

1. `GET /api/license/status`：`licensed`、`state == active`、功能键 ⊇ 产品登记的闭集 `license.FEATURES`（从仓库源码读，不手列）；
2. 高级版组件：产品自己的安装链（正式发布公钥验签、`dl.tavotto.cn` 下载）装出组件，`pro/current.json` 指向 `<版本>-windows-x64`、
   版本目录里有 `tavotto-pro.exe`、`bad.json` 为空；
3. `POST /api/pro/quick-layout/plan`：两张示例图经组件算出方案（`ok`、两个面板各有 `patches` 与 `box`），且**不改项目文件**；
   组件进程（映像在本次数据目录下）确实在跑；
4. `GET /api/review/quota`：`new_left == 20`（**只读额度，不生成链接**）；
5. 一键排版的「撤销能复原」在前端（⌘Z），本驱动不驱动界面：记 `skipped`（NOT TESTED），整次结论因此不会是 `passed`；
6. 收尾：结束自己起的 sidecar，删数据目录（含令牌与种子副本）并核对。

**不碰**：`activate` / `release` / `checkout` / `usage` / 任何内置 AI 端点（Lab 不调官方模型）；不打开数据文件（打开表会在后台发起「读懂数据」）。
**证据白名单**：只记 `licensed` / `state` / 功能键 / `new_left` / 状态码 / 组件版本与平台 / 布尔事实；**不记**令牌、设备种子、授权号、邮箱提示、
响应体原文，数据目录不拷进证据。异常只记类名。

`seed-refresh` 模式（Lab 上只有设备种子、没有成对令牌时）：令牌由本驱动用产品自己的 `license` 模块向正式授权服务换一份（同 `hosted_smoke.py`
的第一步，授权号取自它，不花钱、不碰 AI），只写进本次一次性数据目录。
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

HERE = Path(__file__).resolve().parent
LICENSE_FILES = ("device.key", "token.json")
#: 起实例到就绪、组件装好、一键排版、各自的上限（秒）
BOOT_S = 180
COMPONENT_WAIT_S = 900
#: 令牌有效时启动后的后台检查（STARTUP_DELAY_S = 20）会自己查组件；超过这个时间还没装就主动刷新一次触发
REFRESH_NUDGE_S = 90
PLAN_TIMEOUT_S = 420
EXPECTED_QUOTA = 20
#: 示例图的摆放（mm）与页面：与 canvas 无关，只要两张图都落在页内
PAGE = {"w": 190.0, "h": 130.0, "margin": 5.0}
BOXES = ([10.0, 10.0, 80.0, 55.0], [100.0, 10.0, 80.0, 55.0])
#: 这些环境变量会把授权 / 组件 / 认证带到测试路径上，一律摘掉（要验的是正式公钥 + 正式服务）
HOSTILE_ENV = (
    "TAVOTTO_NO_LICENSE",
    "TAVOTTO_LICENSE_ENDPOINT",
    "TAVOTTO_LICENSE_TEST_PUBKEY",
    "TAVOTTO_PRO_TEST_RELEASE_PUBKEY",
    "TAVOTTO_PRO_DIR",
    "TAVOTTO_INSECURE_NO_AUTH",
    "TAVOTTO_DIAG_DEV_LOOPBACK",
    "TAVOTTO_WORKER_PYTHON",
)


def _check(checks: list, name: str, ok: bool | None | str, **facts) -> bool:
    """ok: True passed / False failed / None environment_unavailable / 'skipped' not run。"""
    if ok == "skipped":
        result = "skipped"
    elif ok is None:
        result = "environment_unavailable"
    else:
        result = "passed" if ok else "failed"
    checks.append({"check": name, "result": result, **facts})
    return result == "passed"


def _overall(checks: list) -> str:
    results = [c["result"] for c in checks]
    for bad in ("failed", "environment_unavailable", "skipped"):
        if bad in results:
            return bad
    return "passed" if results else "error"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _import_smoke_app(repo: Path):
    sys.path.insert(0, str(repo / "scripts"))
    import smoke_app  # noqa: E402 — 会话凭据交接只有这一份实现

    return smoke_app


class Api:
    """对本次实例的 HTTP 调用：只回 (状态码, JSON | None)，不抛、不记请求与响应体。"""

    def __init__(self, base: str, smoke_app) -> None:
        self.base = base
        self.smoke_app = smoke_app

    def call(self, method: str, path: str, body: dict | None = None, timeout: float = 60):
        data = None if body is None else json.dumps(body).encode("utf-8")
        extra = {} if data is None else {"Content-Type": "application/json"}
        req = urllib.request.Request(
            self.base + path,
            data=data,
            headers={**self.smoke_app._AUTH, **extra},
            method=method,
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 — 回环
                raw, status = r.read(), r.status
        except urllib.error.HTTPError as exc:
            raw, status = exc.read(), exc.code
        except (urllib.error.URLError, OSError, TimeoutError):
            return None, None
        try:
            return status, json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return status, None


def _tree_digest(root: Path) -> str:
    """项目目录里非隐藏文件的 (相对路径, sha256) 摘要：一键排版方案只算不写，前后必须一致。"""
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if not p.is_file() or any(part.startswith(".") for part in rel.parts):
            continue
        h.update(rel.as_posix().encode("utf-8"))
        h.update(hashlib.sha256(p.read_bytes()).digest())
    return h.hexdigest()


def _list_processes() -> list[tuple[int, str, str]] | None:
    """(pid, 映像名, 完整路径)；Win32 API 直查（Toolhelp32 + QueryFullProcessImageNameW），不经 PowerShell / WMI
    （非管理员的 ssh 会话里 `Get-CimInstance` 会被拒，退出码 1）。非 Windows = None。路径取不到 = 空串。"""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class ENTRY(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    for fn in (k32.Process32FirstW, k32.Process32NextW):
        fn.argtypes = [wintypes.HANDLE, ctypes.POINTER(ENTRY)]
        fn.restype = wintypes.BOOL
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if snap in (None, wintypes.HANDLE(-1).value):
        return None
    rows: list[tuple[int, str, str]] = []
    try:
        e = ENTRY()
        e.dwSize = ctypes.sizeof(ENTRY)
        ok = k32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            name = e.szExeFile
            if name.lower().startswith("tavotto-pro"):
                path = ""
                h = k32.OpenProcess(0x1000, False, e.th32ProcessID)  # QUERY_LIMITED_INFORMATION
                if h:
                    buf = ctypes.create_unicode_buffer(32768)
                    n = wintypes.DWORD(len(buf))
                    if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
                        path = buf.value
                    k32.CloseHandle(h)
                rows.append((int(e.th32ProcessID), name, path))
            ok = k32.Process32NextW(snap, ctypes.byref(e))
    finally:
        k32.CloseHandle(snap)
    return rows


def _component_images(data: Path) -> list[str] | None:
    """映像在本次数据目录下的 `tavotto-pro.exe` 进程路径；非 Windows / 查不了 = None。"""
    rows = _list_processes()
    if rows is None:
        return None
    return _images_under([p for _, n, p in rows if n.lower() == "tavotto-pro.exe" and p], data)


def _scrub_user(text: str) -> str:
    """路径里的用户名换成 <user>（只记事实、不外泄账号名）。"""
    return re.sub(r"(?i)([\\/]users[\\/])[^\\/]+", r"\1<user>", text)


def _process_facts(data: Path) -> dict:
    """诊断（只记事实、不判成败）：`tavotto-pro*` 进程的原始 Name / 路径（脱敏）与数据目录规范化结果。"""
    facts: dict = {"data_canon": _scrub_user(_canon_path(data)), "data_raw": _scrub_user(str(data))}
    try:
        rows = _list_processes()
    except (OSError, AttributeError, ValueError) as exc:
        facts["query_error"] = f"{type(exc).__name__}: {exc}"[:200]
        return facts
    if rows is not None:
        facts["processes"] = [
            {"name": n, "path": _scrub_user(p), "path_empty": not p} for _, n, p in rows
        ]
    return facts


def _canon_path(p: str | Path) -> str:
    """长路径 + 解符号链接 + 大小写 / 分隔符归一：`C:\\Users\\TAVOTT~1\\...` 与长路径要比得上。"""
    text = str(p)
    if os.name == "nt":
        try:
            import ctypes

            buf = ctypes.create_unicode_buffer(32768)
            if ctypes.windll.kernel32.GetLongPathNameW(text, buf, len(buf)):  # type: ignore[attr-defined]
                text = buf.value
        except (OSError, AttributeError):
            pass
    return os.path.normcase(os.path.realpath(text))


def _images_under(lines: list[str], data: Path) -> list[str]:
    """`lines` 里落在 `data` 目录之下的映像路径（两边先规范化，按目录边界比，不是裸前缀）。"""
    root = _canon_path(data).rstrip("\\/") + os.sep
    return [ln.strip() for ln in lines if ln.strip() and _canon_path(ln.strip()).startswith(root)]


def _bootstrap_token(repo: Path, data: Path, checks: list) -> bool:
    """seed-refresh：用产品自己的 license 模块向正式服务换令牌（授权号取自 hosted_smoke，同样只认预登记的设备公钥）。"""
    sys.path.insert(0, str(HERE))
    import hosted_smoke  # noqa: E402

    os.environ.update(
        {"TAVOTTO_DATA_DIR": str(data), "TAVOTTO_CONFIG_DIR": str(data.parent / "config-boot")}
    )
    for name in HOSTILE_ENV:
        os.environ.pop(name, None)
    try:
        sys.path.insert(0, str(repo / "src"))
        from tavotto.engine import diagsend, license as L  # noqa: E402, I001

        try:
            got = L._call(
                L._target(),
                "/v1/refresh",
                L._signed("refresh", {"license_id": hosted_smoke.LICENSE_ID}),
            )
            if got.get("state") in ("revoked", "expired"):
                return _check(checks, "token_bootstrap", False, state=got.get("state"))
            L._accept_token(got.get("token"), lid=hosted_smoke.LICENSE_ID)
        except diagsend._Failure as fail:
            return _check(checks, "token_bootstrap", False, code=str(fail.code)[:32])
    except Exception as exc:  # noqa: BLE001 — 只记类名
        return _check(checks, "token_bootstrap", False, error=type(exc).__name__)
    return _check(checks, "token_bootstrap", (data / "license" / "token.json").is_file())


def _features_registry(repo: Path) -> list[str]:
    sys.path.insert(0, str(repo / "src"))
    from tavotto.engine import license as L  # noqa: E402

    return sorted(L.FEATURES)


def _read_json(p: Path) -> dict:
    try:
        got = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def _wait_component(api: Api, pro: Path, checks: list) -> dict | None:
    """等产品自己装好组件（`pro/current.json`）；令牌有效时启动后的后台检查会触发，迟迟不来就主动刷新一次。"""
    t0 = time.monotonic()
    trigger = "startup"
    nudged = False
    while time.monotonic() - t0 < COMPONENT_WAIT_S:
        name = _read_json(pro / "current.json").get("current")
        if isinstance(name, str) and (pro / name / "tavotto-pro").is_dir():
            return {"name": name, "trigger": trigger, "waited_s": int(time.monotonic() - t0)}
        if not nudged and time.monotonic() - t0 >= REFRESH_NUDGE_S:
            nudged = True
            trigger = "refresh"
            status, _ = api.call("POST", "/api/license/refresh", {}, timeout=60)
            checks.append({"check": "refresh_nudge", "result": "passed", "status": status})
        time.sleep(5)
    return None


def _component_checks(name: str, pro: Path, checks: list, trigger: dict) -> None:
    root = pro / name / "tavotto-pro"
    rel = _read_json(root / "release.json")
    bad = _read_json(pro / "bad.json").get("bad") or []
    ok = (
        name.endswith("-windows-x64")
        and (root / "tavotto-pro.exe").is_file()
        and not bad
        and rel.get("platform", "windows-x64") == "windows-x64"
    )
    _check(
        checks,
        "component_installed",
        ok,
        version_dir=name,
        pro_version=str(rel.get("pro_version", ""))[:32],
        features=sorted(f for f in (rel.get("features") or []) if isinstance(f, str))[:16],
        bad_versions=len(bad),
        trigger=trigger["trigger"],
        waited_s=trigger["waited_s"],
    )


class _State:
    """收尾要用的句柄：sidecar 进程、日志文件、一次性根目录。"""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.proc: subprocess.Popen | None = None
        self.log_file = None


def run(ns: argparse.Namespace) -> dict:
    checks: list = []
    ns.work.mkdir(parents=True, exist_ok=True)
    st = _State(ns.work / "授权 验收")  # 中文 + 空格：用户目录的常态
    try:
        _body(ns, checks, st)
    except Exception as exc:  # noqa: BLE001 — 只记类名；不打印栈
        _check(checks, "driver", False, error=type(exc).__name__)
    finally:
        _stop(st.proc)
        if st.log_file is not None:
            with contextlib.suppress(OSError):
                st.log_file.close()
        shutil.rmtree(ns.license_src, ignore_errors=True)
        # 令牌与种子副本都在一次性根目录里：删掉并核对，删不掉就是失败
        _check(checks, "cleaned", _rmtree_strict(st.root) and not ns.license_src.exists())
    return {
        "mode": ns.mode,
        "result": _overall(checks),
        "checks": checks,
        "limits": {
            "ai": "not called",
            "endpoints_not_used": ["activate", "release", "checkout", "usage"],
        },
    }


def _body(ns: argparse.Namespace, checks: list, st: _State) -> None:
    root = st.root
    data, config, figures = root / "data", root / "config", root / "figures"
    (data / "license").mkdir(parents=True)
    config.mkdir(parents=True)
    for name in LICENSE_FILES:
        src = ns.license_src / name
        if src.is_file() and not (name == "token.json" and ns.mode == "seed-refresh"):
            shutil.copyfile(src, data / "license" / name)
    shutil.rmtree(ns.license_src, ignore_errors=True)  # 执行器那一份副本不留
    has_token = (data / "license" / "token.json").is_file()
    _check(
        checks,
        "license_staged",
        (data / "license" / "device.key").is_file() and (has_token or ns.mode == "seed-refresh"),
        mode=ns.mode,
        token_present=has_token,
    )
    if not has_token and not _bootstrap_token(ns.repo, data, checks):
        return
    shutil.copytree(ns.repo / "examples" / "figures", figures)

    smoke_app = _import_smoke_app(ns.repo)
    port = _free_port()
    env = {k: v for k, v in os.environ.items() if k not in HOSTILE_ENV}
    env.update(
        {
            "TAVOTTO_DATA_DIR": str(data),
            "TAVOTTO_CONFIG_DIR": str(config),
            "APPDATA": str(root / "AppData" / "Roaming"),
            "LOCALAPPDATA": str(root / "AppData" / "Local"),
            "HOME": str(root / "home"),
            "USERPROFILE": str(root / "home"),
            "TAVOTTO_NO_UPDATE_CHECK": "1",
            "TAVOTTO_NO_TELEMETRY": "1",
            "TAVOTTO_NO_HOSTED_AI": "1",  # Lab 不调官方模型：内置 AI 整个不出现
            "TAVOTTO_ALLOW_SHUTDOWN": "1",
        }
    )
    for key in ("APPDATA", "LOCALAPPDATA", "HOME"):
        Path(env[key]).mkdir(parents=True, exist_ok=True)
    st.log_file = (root / "sidecar.log").open("w", encoding="utf-8")
    st.proc = subprocess.Popen(
        [str(ns.sidecar), "--port", str(port), "--no-browser", "--figures", str(figures)],
        env=env,
        stdout=st.log_file,
        stderr=subprocess.STDOUT,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        smoke_app._wait_ready(base, st.proc, BOOT_S)
    except Exception as exc:  # noqa: BLE001
        _check(checks, "sidecar_start", False, error=type(exc).__name__)
        return
    if not smoke_app.adopt_session_credentials(data, port):
        _check(checks, "sidecar_start", False, error="no_session_credentials")
        return
    _check(checks, "sidecar_start", True)
    api = Api(base, smoke_app)

    # 1. 授权状态
    status, lic = api.call("GET", "/api/license/status")
    want = _features_registry(ns.repo)
    got_feats = sorted(lic.get("features") or []) if isinstance(lic, dict) else []
    missing = [f for f in want if f not in got_feats]
    _check(
        checks,
        "license_status",
        bool(lic and lic.get("licensed") and lic.get("state") == "active" and not missing),
        http=status,
        licensed=bool(lic and lic.get("licensed")),
        state=str((lic or {}).get("state", ""))[:16],
        features=got_feats,
        missing_features=missing,
    )

    # 2. 组件：产品自己下载 / 验签 / 安装
    pro = data / "pro"
    trig = _wait_component(api, pro, checks)
    if trig is None:
        _check(checks, "component_installed", False, waited_s=COMPONENT_WAIT_S)
    else:
        _component_checks(trig["name"], pro, checks, trig)

    # 3. 一键排版方案（只算不写）经组件
    _plan_check(api, figures, data, checks)

    # 4. 审阅额度：只读，不生成链接
    status, quota = api.call("GET", "/api/review/quota", timeout=60)
    left = quota.get("new_left") if isinstance(quota, dict) else None
    is_int = isinstance(left, int) and not isinstance(left, bool)
    _check(
        checks,
        "review_quota",
        is_int and left == EXPECTED_QUOTA,
        http=status,
        new_left=left if is_int else None,
        expected=EXPECTED_QUOTA,
    )

    # 5. 撤销在前端，这里不驱动界面
    _check(
        checks,
        "quick_layout_undo",
        "skipped",
        reason="undo is the front-end Ctrl/Cmd+Z after commit; this driver talks to the API only",
    )


def _plan_check(api: Api, figures: Path, data: Path, checks: list) -> None:
    status, panels = api.call("GET", "/api/panels")
    rows = (panels or {}).get("panels") if isinstance(panels, dict) else None
    scripted = [p for p in (rows or []) if isinstance(p, dict) and p.get("script")]
    if len(scripted) < 2:
        _check(
            checks, "quick_layout_plan", None, summary="fewer than two scripted panels", http=status
        )
        return
    ids = [str(p["id"]) for p in scripted[:2]]
    body = {
        "panels": [
            {"key": pid, "id": pid, "patches": [], "box": box}
            for pid, box in zip(ids, BOXES, strict=True)
        ],
        "fixed": [],
        "page": PAGE,
        "target": "double",
        "gap_mm": 3.0,
        "profile": {"severity": {}},  # 只算排布，不按规范修字（fix_spec 关）
        "label_pt": 8.0,
        "fix_spec": False,
        "canvas": "keep",
    }
    before = _tree_digest(figures)
    status, out = api.call("POST", "/api/pro/quick-layout/plan", body, timeout=PLAN_TIMEOUT_S)
    after = _tree_digest(figures)
    ok = bool(isinstance(out, dict) and out.get("ok") is True)
    placed = out.get("panels") if ok else None
    shaped = (
        isinstance(placed, list)
        and len(placed) == 2
        and all(
            isinstance(p, dict)
            and isinstance(p.get("patches"), list)
            and len(p.get("box") or []) == 4
            for p in placed
        )
    )
    images = _component_images(data)
    checks.append(
        {
            "check": "component_process_facts",
            "result": "passed",
            "note": "diagnostic only",
            **_process_facts(data),
            "plan_keys": sorted(out) if isinstance(out, dict) else [],
            "plan_has_grid": isinstance(out, dict) and isinstance(out.get("grid"), dict),
            "plan_intent": out.get("intent") if isinstance(out, dict) else None,
        }
    )
    _check(
        checks,
        "quick_layout_plan",
        ok and shaped and before == after,
        http=status,
        response_ok=ok,
        code=str((out or {}).get("code", ""))[:32] if isinstance(out, dict) else "",
        panels=len(placed) if isinstance(placed, list) else 0,
        project_files_unchanged=before == after,
    )
    _check(
        checks,
        "component_process",
        None if images is None else bool(images),
        running=None if images is None else len(images),
    )


def _stop(proc: subprocess.Popen | None) -> None:
    """只结束自己起的那个 sidecar（Job Object 会带走它的子孙）。"""
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=20)
    except subprocess.TimeoutExpired:
        proc.kill()
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=20)


def _rmtree_strict(root: Path) -> bool:
    """删整个目录并核对（Windows 上刚结束的进程可能还占着文件，重试几次）。令牌与种子副本都在里面。"""
    for _ in range(10):
        shutil.rmtree(root, ignore_errors=True)
        if not root.exists():
            return True
        time.sleep(1.5)
    return False


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sidecar", required=True, type=Path)
    ap.add_argument("--license-src", required=True, type=Path)
    ap.add_argument("--mode", required=True, choices=("copy", "seed-refresh"))
    ap.add_argument("--repo", required=True, type=Path)
    ap.add_argument("--work", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ns = ap.parse_args(argv)
    ns.out.parent.mkdir(parents=True, exist_ok=True)
    try:
        result = run(ns)
    except Exception as exc:  # noqa: BLE001 — 只记类名
        result = {"mode": ns.mode, "result": "error", "summary": type(exc).__name__}
    ns.out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if result.get("result") == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
