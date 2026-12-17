#!/usr/bin/env python3
"""公证提交的两个小工具：带重试的 `submit`，与读 JSON 字段的 `field`（issue #1911）。

1.0.2 发行里「公证 .dmg」失败过一次：`notarytool submit` 在 S3 分片上传中途报
`Error: abortedUpload(...)`，stdout 为空，管道另一端的 `json.load` 随即抛 JSONDecodeError，
真正的原因（上传被打断）被淹没。这里把两件事拆开：

* `submit DMG [--attempts 3] [--backoff 20,60] -- <notarytool 凭据参数>`：
  对**瞬时的上传 / 网络错误**（abortedUpload、连接丢失、超时、5xx、输出为空等）退避重试；
  凭据 / 参数类错误一次就失败。成功时 stdout 只打一行提交 ID，其余日志走 stderr。
  只重试「提交」：公证服务器给出的 Invalid / Rejected 结论来自 `info` / `log`，不经过这里，
  永不重试。重复提交同一个 dmg 只会多一条公证记录，无副作用。
* `field KEY`：从 stdin 读 notarytool 的 JSON 输出取一个字段；输出为空 / 不是 JSON /
  没有该字段时打 `::error::` 并以 1 退出，不再抛 JSONDecodeError。
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time

# 瞬时错误：上传被打断、网络抖动、服务端 5xx。凭据错误（401 / Invalid credentials）不在其内。
TRANSIENT = re.compile(
    r"abortedUpload|connection (?:was )?(?:lost|reset|refused|closed)|"
    r"network connection|internet connection|timed out|timeout|"
    r"could not connect|temporarily unavailable|service unavailable|"
    r"NSURLError|HTTPError|status code:? ?5\d\d|\b5\d\d\b.{0,20}(?:error|unavailable)|"
    r"unexpected EOF|broken pipe|SSL|TLS",
    re.IGNORECASE,
)
HARD = re.compile(
    r"invalid credentials|unauthorized|status code:? ?40[13]|"
    r"app-specific password|not a member of|no such file|does not exist",
    re.IGNORECASE,
)


def parse_json_object(text: str):
    """成功返回 dict，否则返回 None（空输出 / 非 JSON / 不是对象）。"""
    text = text.strip()
    if not text:
        return None
    try:
        data = json.loads(text)
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def is_transient(output: str) -> bool:
    if HARD.search(output):
        return False
    return not output.strip() or bool(TRANSIENT.search(output))


def cmd_submit(args: argparse.Namespace) -> int:
    waits = [float(x) for x in args.backoff.split(",") if x.strip()]
    base = ["xcrun", "notarytool", "submit", args.dmg, *args.creds, "--output-format", "json"]
    last = ""
    for attempt in range(1, args.attempts + 1):
        r = subprocess.run(  # noqa: S603
            base, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False
        )
        data = parse_json_object(r.stdout)
        if r.returncode == 0 and data and data.get("id"):
            print(data["id"])
            return 0
        last = (r.stdout + "\n" + r.stderr).strip()
        print(
            f"::warning::notarytool submit 第 {attempt}/{args.attempts} 次失败"
            f"（退出码 {r.returncode}）：{last[-600:] or '（无输出）'}",
            file=sys.stderr,
            flush=True,
        )
        if r.returncode == 0:
            break  # 退出码 0 却没有 id：不是传输问题，重试没有意义
        if not is_transient(last) or attempt == args.attempts:
            break
        wait = waits[min(attempt - 1, len(waits) - 1)] if waits else 0
        print(f"* 判为瞬时上传 / 网络错误，{wait:g}s 后重试提交", file=sys.stderr, flush=True)
        time.sleep(wait)
    print(
        f"::error title=公证提交失败::notarytool submit 未拿到提交 ID（尝试 {args.attempts} 次内）。"
        f"最后一次输出：{last[-400:] or '（无输出）'}",
        flush=True,
    )
    return 1


def cmd_field(args: argparse.Namespace) -> int:
    text = sys.stdin.read()
    data = parse_json_object(text)
    if data is None or args.key not in data:
        shown = text.strip()[-400:] or "（无输出）"
        print(
            f"::error title=公证输出无法解析::期望 notarytool 的 JSON 里有 `{args.key}`，实际收到：{shown}",
            flush=True,
        )
        return 1
    print(data[args.key])
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = ap.add_subparsers(dest="mode", required=True)
    s = sub.add_parser("submit")
    s.add_argument("dmg")
    s.add_argument("--attempts", type=int, default=3)
    s.add_argument(
        "--backoff", default="20,60", help="各次重试前的等待秒数（逗号分隔，用完取最后一个）"
    )
    s.set_defaults(func=cmd_submit)
    f = sub.add_parser("field")
    f.add_argument("key")
    f.set_defaults(func=cmd_field)
    raw = list(sys.argv[1:] if argv is None else argv)
    creds: list[str] = []
    if "--" in raw:  # `--` 之后原样交给 notarytool（含密码，不经 argparse）
        cut = raw.index("--")
        raw, creds = raw[:cut], raw[cut + 1 :]
    args = ap.parse_args(raw)
    args.creds = creds
    return args.func(args)


def _force_utf8() -> None:
    """Windows 上输出被捕获时 stdout/stderr 会退回本地代码页，中文直接炸掉；钉成 UTF-8。"""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


if __name__ == "__main__":
    _force_utf8()
    sys.exit(main())
