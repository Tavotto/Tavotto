"""scripts/make_dmg.sh 的 hdiutil 重试护栏（issue #1911）。

托管 macOS runner 上 hdiutil 偶发 "Resource busy"，旧脚本把 stdout 丢进 /dev/null、
`set -eu` 直接静默退出 1。这里钉住：每个 hdiutil 调用都走 hdi_retry；偶发失败会重试
并通过；持续失败仍非零退出并带 ::error::（不吞错）。用假 hdiutil 跑，跨平台可跑。
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "make_dmg.sh"

FAKE_HDIUTIL = r"""#!/bin/sh
echo "$*" >> "$FAKE_LOG"
cmd="$1"; shift
if [ "$cmd" = "$FAKE_FAIL_CMD" ]; then
  n=$(grep -c "^$cmd " "$FAKE_LOG" || true)
  if [ "$n" -le "$FAKE_FAIL_TIMES" ]; then
    echo "hdiutil: $cmd failed: Resource busy" >&2
    exit 16
  fi
fi
case "$cmd" in
  create) for last; do :; done; : > "$last" ;;
  convert) while [ $# -gt 0 ]; do [ "$1" = "-o" ] && : > "$2"; shift; done ;;
esac
exit 0
"""


def test_every_hdiutil_call_goes_through_retry_helper():
    code = [
        ln.strip()
        for ln in SCRIPT.read_text(encoding="utf-8").splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    calls = [ln for ln in code if re.search(r"\bhdiutil (create|attach|detach|convert)\b", ln)]
    assert calls
    # 唯一允许的裸调用：钩子里「尽力强制卸载」，且必须吞掉自己的失败。
    for ln in calls:
        routed = ln.startswith(("hdi_retry ", "if ! hdi_retry "))
        assert routed or "|| true" in ln, f"hdiutil 调用绕过了 hdi_retry：{ln}"
    bare = [ln for ln in calls if "hdi_retry" not in ln]
    assert all("detach" in ln for ln in bare), bare
    # 最终 convert 不许被 || true 掩盖。
    convert = [ln for ln in calls if "convert" in ln and "hdi_retry" in ln]
    assert convert and all("|| true" not in ln for ln in convert)


def _run(tmp_path, fail_cmd, fail_times):
    if shutil.which("sh") is None:
        pytest.skip("需要 sh")
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "hdiutil").write_text(FAKE_HDIUTIL)
    (bindir / "osascript").write_text("#!/bin/sh\nexit 0\n")
    for n in ("hdiutil", "osascript"):
        (bindir / n).chmod(0o755)
    dist = tmp_path / "dist"
    (dist / "Tavotto.app").mkdir(parents=True)
    (dist / "Tavotto.app" / "x").write_text("x")
    log = tmp_path / "calls.log"
    log.write_text("")
    out = tmp_path / "out.dmg"
    env = {
        **os.environ,
        "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}",
        "FAKE_LOG": str(log),
        "FAKE_FAIL_CMD": fail_cmd,
        "FAKE_FAIL_TIMES": str(fail_times),
        "MAKE_DMG_BACKOFF_BASE": "0",
    }
    p = subprocess.run(
        ["sh", str(SCRIPT), str(dist), str(out)],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    return p, out, log.read_text()


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="make_dmg.sh 只在 macOS 上跑；Windows 的 Git sh 建不了 /tmp 下的符号链接",
)
def test_transient_failure_is_retried_and_succeeds(tmp_path):
    p, out, calls = _run(tmp_path, "convert", 2)
    assert p.returncode == 0, p.stderr
    assert out.exists()
    assert calls.count("convert ") == 3
    assert "::warning::" in p.stderr and "Resource busy" in p.stderr
    assert "退出码 16" in p.stderr


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="make_dmg.sh 只在 macOS 上跑；Windows 的 Git sh 建不了 /tmp 下的符号链接",
)
def test_persistent_failure_still_fails_loudly(tmp_path):
    p, out, calls = _run(tmp_path, "create", 99)
    assert p.returncode != 0
    assert "::error::" in p.stderr and "退出码 16" in p.stderr
    assert calls.count("create ") == 4  # 有界，不无限重试
    assert not out.exists()
