"""内置 AI（Tavotto Agent，ADR 0200）Windows Lab 真跑一次（规则 docs/rules/ci/windows-lab.md「内置 AI 真跑（`hosted-smoke`）」）。

    python scripts/winlab/hosted_smoke.py --mode keygen|run --state <持久目录> --work <一次性目录> --out <结果.json>

由 `agent.run_hosted_smoke_task` 在 Lab 的 venv 里、以仓库检出为 cwd 拉起。两阶段：

* **keygen**：在持久目录里生成或复用一把设备种子（`<state>\\license\\device.key`，32 字节，产品自己的 `license.sign_body` 生成），
  结果里只有 `device_pub`（标准 base64，与签名请求体里的同格式）与它的 sha256。**私钥（种子）绝不进结果、日志与返回。**
  维护者把 `device_pub` 登记到临时授权后才跑 run。只依赖 `license.py`。
* **run**：把同一把种子放进**本次一次性数据目录**的 `license/device.key`（跑完整个目录删掉），端点用环境变量明确指向正式
  `https://license.tavotto.cn` 与 `https://ai.tavotto.cn`（不依赖任何 `PRODUCTION_LIVE` 默认值），然后依次：
  `/v1/refresh` 换令牌 → 本机判 `hosted-ai` → 开 1 个任务（`data_roles`，单任务上限最低）→ 至多 1 次 `/v1/messages`（让模型回一个固定 JSON，
  只记是否通过 schema）→ `/v1/task/close`。硬上限：1 个任务、≤2 个请求（`MAX_MESSAGES`；超了本进程直接拒发）。
  需要含 #2103（`hosted_ai` / `hosted_gateway`）的提交；没有这两个模块是 `environment_unavailable`。

证据只记每一步的状态码 / 结果码、耗时与网关回的金额（`X-Tavotto-Charged` / `X-Tavotto-Task-Spent` 等纯数字头）。
**不记**令牌、任务通行证、请求体与回复全文；异常只记类名。
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

#: 临时授权号（用户 2026-12-05 同意的一条临时正式 Pro 授权；无激活码，只认预登记的设备公钥）。授权号不是凭据：
#: 没有登记过的设备私钥签不出 refresh；令牌与种子都不在仓库里。
LICENSE_ID = "lic_vweux5gotvjeoz"
LICENSE_ENDPOINT = "https://license.tavotto.cn"
GATEWAY_ENDPOINT = "https://ai.tavotto.cn"
#: 最便宜的任务类型（ADR 0200 §四之一 E：放行线 5,000 / 上限 50,000 微元，2 轮、4 万 token、单次输出 2,000）
TASK_KIND = "data_roles"
#: 花费硬上限：一次 run 只许 1 个任务、≤ 2 个模型请求；这次只发 1 个（第二个名额留给不发）
MAX_TASKS = 1
MAX_MESSAGES = 2
MESSAGE_MAX_TOKENS = 64
PROMPT = 'Reply with exactly this JSON and nothing else: {"ok":true,"n":7}'
EXPECTED = {"ok": True, "n": 7}

#: 只把这些响应头记进证据，且值必须是纯数字（防网关回怪东西被原样写进报告）
COST_HEADERS = ("x-tavotto-charged", "x-tavotto-task-spent", "x-tavotto-remaining")
_NUM = re.compile(r"^[0-9]{1,18}(\.[0-9]{1,12})?$")
_CODE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
STEP_PATHS = {
    "/v1/refresh": "refresh",
    "/v1/task": "open_task",
    "/v1/messages": "message",
    "/v1/task/close": "close_task",
}


class _Budget(Exception):
    """超出花费硬上限（任务数 / 请求数）。"""


class _Recorder:
    """包住 `diagsend._send`：每次出站只记 步骤名 / 状态码 / 耗时 / 错误码 / 金额头，不记请求与响应的任何别的内容。"""

    def __init__(self, real) -> None:
        self.real = real
        self.steps: list[dict] = []
        self.messages = 0
        self.tasks = 0
        self.last_body: bytes = b""

    def __call__(self, req, timeout, limit=None):
        import urllib.parse

        path = urllib.parse.urlsplit(req.full_url).path
        name = STEP_PATHS.get(path, "other")
        if name == "message":
            if self.messages >= MAX_MESSAGES:
                raise _Budget("message cap")
            self.messages += 1
        if name == "open_task":
            if self.tasks >= MAX_TASKS:
                raise _Budget("task cap")
            self.tasks += 1
        t0 = time.monotonic()
        rec: dict = {"step": name, "path": path}
        try:
            resp = self.real(req, timeout) if limit is None else self.real(req, timeout, limit)
        except Exception as exc:  # noqa: BLE001 — 传输层失败：只记闭集码
            rec.update(status=None, transport=getattr(exc, "code", type(exc).__name__)[:32])
            rec["ms"] = int((time.monotonic() - t0) * 1000)
            self.steps.append(rec)
            raise
        rec["status"] = resp.status
        rec["ms"] = int((time.monotonic() - t0) * 1000)
        if not 200 <= resp.status < 300:
            rec["error_code"] = _error_code(resp.body)
        cost = {h: resp.headers[h] for h in COST_HEADERS if _NUM.match(resp.headers.get(h, ""))}
        if cost:
            rec["cost"] = cost
        if name == "close_task":
            rec["cost_body"] = _numeric_fields(resp.body, ("spent_micro", "charged", "remaining"))
        self.last_body = resp.body if name == "message" else b""
        self.steps.append(rec)
        return resp


def _error_code(body: bytes) -> str:
    try:
        err = json.loads(body.decode("utf-8")).get("error")
        code = err.get("code") if isinstance(err, dict) else None
    except (ValueError, UnicodeDecodeError, AttributeError):
        return ""
    return code if isinstance(code, str) and _CODE.match(code) else ""


def _numeric_fields(body: bytes, keys: tuple[str, ...]) -> dict:
    try:
        obj = json.loads(body.decode("utf-8")) if body else {}
    except (ValueError, UnicodeDecodeError):
        return {}
    if not isinstance(obj, dict):
        return {}
    return {
        k: obj[k]
        for k in keys
        if isinstance(obj.get(k), int | float) and not isinstance(obj.get(k), bool)
    }


def _check(checks: list, name: str, ok: bool | None, **facts) -> bool:
    """ok: True passed / False failed / None environment_unavailable。"""
    result = "passed" if ok else ("environment_unavailable" if ok is None else "failed")
    checks.append({"check": name, "result": result, **facts})
    return bool(ok)


def _overall(checks: list) -> str:
    results = [c["result"] for c in checks]
    if any(r == "failed" for r in results):
        return "failed"
    if any(r == "environment_unavailable" for r in results):
        return "environment_unavailable"
    return "passed" if results else "error"


def _import_license():
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
    from tavotto.engine import license as L  # noqa: E402

    return L


def _device_pub(L, data: Path) -> dict:
    """本数据目录里设备种子对应的公钥（没有就生成：`sign_body` 首次使用时建 `license/device.key`）。"""
    os.environ["TAVOTTO_DATA_DIR"] = str(data)
    pub = L.sign_body({"op": "refresh", "ts": 0})["device_pub"]
    return {
        "device_pub": pub,
        "device_pub_sha256": hashlib.sha256(base64.b64decode(pub)).hexdigest(),
    }


def run_keygen(state: Path) -> dict:
    checks: list = []
    L = _import_license()
    seed_file = state / "license" / "device.key"
    reused = seed_file.is_file() and seed_file.stat().st_size == 32
    try:
        got = _device_pub(L, state)
    except Exception as exc:  # noqa: BLE001
        _check(checks, "keygen", False, error=type(exc).__name__)
        return {"mode": "keygen", "result": _overall(checks), "checks": checks}
    ok = seed_file.is_file() and seed_file.stat().st_size == 32
    _check(checks, "keygen", ok, reused=reused, **got)
    return {"mode": "keygen", "result": _overall(checks), "checks": checks, **got}


def _json_text(body: bytes) -> object:
    """Anthropic 回复里第一个 text 块 → 解 JSON（容忍 ``` 围栏）；解不出 = None。**不把文本带出本函数。**"""
    try:
        obj = json.loads(body.decode("utf-8"))
        text = next(b["text"] for b in obj["content"] if b.get("type") == "text")
    except (ValueError, UnicodeDecodeError, KeyError, TypeError, StopIteration, AttributeError):
        return None
    text = text.strip()
    fence = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, re.S)
    try:
        return json.loads(fence.group(1) if fence else text)
    except ValueError:
        return None


def _usage(body: bytes) -> dict:
    try:
        usage = json.loads(body.decode("utf-8")).get("usage") or {}
    except (ValueError, UnicodeDecodeError, AttributeError):
        return {}
    return {
        k: v
        for k, v in usage.items()
        if k in ("input_tokens", "output_tokens", "cache_read_input_tokens")
        and isinstance(v, int)
        and not isinstance(v, bool)
    }


def run_hosted(state: Path, work: Path) -> dict:
    checks: list = []
    seed_src = state / "license" / "device.key"
    if not (seed_src.is_file() and seed_src.stat().st_size == 32):
        _check(checks, "device_seed", None, summary="run `--mode keygen` first")
        return {"mode": "run", "result": _overall(checks), "checks": checks, "steps": []}
    data = work / "data"
    if data.exists():
        shutil.rmtree(data, ignore_errors=True)
    (data / "license").mkdir(parents=True)
    shutil.copyfile(seed_src, data / "license" / "device.key")
    os.environ.update(
        {
            "TAVOTTO_DATA_DIR": str(data),
            "TAVOTTO_CONFIG_DIR": str(work / "config"),
            "TAVOTTO_LICENSE_ENDPOINT": LICENSE_ENDPOINT,
            "TAVOTTO_HOSTED_AI_ENDPOINT": GATEWAY_ENDPOINT,
            "TAVOTTO_NO_TELEMETRY": "1",
        }
    )
    for name in (
        "TAVOTTO_NO_LICENSE",
        "TAVOTTO_NO_HOSTED_AI",
        "TAVOTTO_DIAG_DEV_LOOPBACK",
        "TAVOTTO_LICENSE_TEST_PUBKEY",
    ):
        os.environ.pop(name, None)  # 只认正式公钥与正式主机
    rec: _Recorder | None = None
    steps: list = []
    try:
        L = _import_license()
        try:
            from tavotto.engine import diagsend, hosted_ai, hosted_gateway  # noqa: F401
        except ImportError:
            _check(checks, "ref_has_hosted_ai", None, summary="ref lacks hosted_ai (needs #2103)")
            return {"mode": "run", "result": _overall(checks), "checks": checks, "steps": []}
        rec = _Recorder(diagsend._send)
        diagsend._send = rec
        steps = rec.steps
        _run_steps(L, hosted_ai, hosted_gateway, rec, checks)
    except _Budget:
        _check(checks, "budget_cap", False)
    except Exception as exc:  # noqa: BLE001 — 只记类名；不打印栈
        _check(checks, "driver", False, error=type(exc).__name__)
    finally:
        shutil.rmtree(data, ignore_errors=True)  # 令牌与种子副本随之删除
    _check(checks, "cleaned", not data.exists())
    return {
        "mode": "run",
        "result": _overall(checks),
        "checks": checks,
        "steps": steps,
        "limits": {"max_tasks": MAX_TASKS, "max_messages": MAX_MESSAGES},
        "sent": {"tasks": rec.tasks if rec else 0, "messages": rec.messages if rec else 0},
    }


def _run_steps(L, hosted_ai, hosted_gateway, rec: _Recorder, checks: list) -> None:
    import urllib.request

    from tavotto.engine import diagsend

    # 1. 刷新令牌：没有本机令牌也没有激活码，授权只认预登记的设备公钥，所以直接用产品自己的签名与验收函数发 refresh
    try:
        target = L._target()
        got = L._call(target, "/v1/refresh", L._signed("refresh", {"license_id": LICENSE_ID}))
        verdict = got.get("state")
        if verdict in ("revoked", "expired"):
            _check(checks, "refresh", False, state=verdict)
            return
        L._accept_token(got.get("token"), lid=LICENSE_ID)
        _check(checks, "refresh", True)
    except diagsend._Failure as fail:
        _check(checks, "refresh", False, code=str(fail.code)[:32])
        return
    # 2. 本机判权益（`license.has` 只许登记的功能模块调；这里经 status() 与 hosted_gateway.available() 看）
    st = L.status()
    feats = sorted(st.get("features") or [])
    ok = bool(st.get("licensed")) and "hosted-ai" in feats and hosted_gateway.available()
    _check(checks, "entitled", ok, features=feats)
    if not ok:
        return
    # 3. 开任务（产品自己的 lease：失败不抛，落在 error 上）
    lease = hosted_ai.lease(TASK_KIND)
    try:
        if not lease.ok:
            _check(checks, "open_task", False, code=lease.error.code if lease.error else "")
            return
        grant = lease.grant
        _check(
            checks,
            "open_task",
            True,
            kind=TASK_KIND,
            ceiling_micro=grant.ceiling_micro,
            limits=grant.limits.as_dict(),
        )
        # 4. 一次最短的结构化调用（Anthropic Messages，非流式）；通行证只放在请求头里，不进任何记录
        target = hosted_gateway.resolve_target()
        if target is None or target.base != grant.base_url or target.host != "ai.tavotto.cn":
            _check(checks, "gateway_pinned", False)
            return
        body = json.dumps(
            {
                "model": hosted_ai.MODEL,
                "max_tokens": MESSAGE_MAX_TOKENS,
                "messages": [{"role": "user", "content": PROMPT}],
            },
            separators=(",", ":"),
        ).encode("utf-8")
        req = urllib.request.Request(  # noqa: S310 — 地址由 Target 钉死为 ai.tavotto.cn 的 https
            target.base + "/v1/messages",
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "anthropic-version": "2023-06-01",
                "x-api-key": grant.task_token,
                "User-Agent": hosted_ai._UA,
            },
        )
        try:
            resp = diagsend._send(req, 60, 256 * 1024)
        except diagsend._Failure as fail:
            _check(checks, "message", False, code=str(fail.code)[:32])
            return
        ok_http = 200 <= resp.status < 300
        schema_ok = ok_http and _json_text(rec.last_body or resp.body) == EXPECTED
        _check(
            checks,
            "message",
            ok_http,
            status=resp.status,
            schema_ok=bool(schema_ok),
            usage=_usage(resp.body) if ok_http else {},
        )
        _check(checks, "reply_schema", bool(schema_ok))
    finally:
        # 5. 关任务：每条路都关（Lease.close 幂等、永不抛）
        lease.close()
        # 成功 = 网关对 /v1/task/close 回了 2xx；发过请求、HTTP 错误、传输失败（status 为 None）都不算
        closes = [s for s in rec.steps if s["step"] == "close_task"]
        _check(
            checks,
            "close_task",
            bool(closes)
            and all(isinstance(s.get("status"), int) and 200 <= s["status"] < 300 for s in closes),
            status=closes[-1].get("status") if closes else None,
        )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", required=True, choices=("keygen", "run"))
    ap.add_argument("--state", required=True, type=Path)
    ap.add_argument("--work", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ns = ap.parse_args(argv)
    ns.work.mkdir(parents=True, exist_ok=True)
    ns.out.parent.mkdir(parents=True, exist_ok=True)
    try:
        result = run_keygen(ns.state) if ns.mode == "keygen" else run_hosted(ns.state, ns.work)
    except Exception as exc:  # noqa: BLE001 — 只记类名
        result = {"mode": ns.mode, "result": "error", "summary": type(exc).__name__}
    ns.out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if result.get("result") == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
