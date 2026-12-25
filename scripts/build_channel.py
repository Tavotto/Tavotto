"""打包侧：决定本次构建的种类并生成编进 PYZ 的标记模块（`tavotto.engine.buildchannel` 的写入一侧）。

`packaging/tavotto.spec` 调 `prepare()`；测试与 `build_desktop.py` 的发行链闸门调同一批函数。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from tavotto.engine import buildchannel as bc  # noqa: E402


def resolve_channel(environ=None) -> str:
    """环境变量缺省 / 空 = `release`；不在闭集里直接中止（不静默落到别的种类）。"""
    env = os.environ if environ is None else environ
    raw = (env.get(bc.ENV_BUILD_CHANNEL) or "").strip()
    if not raw:
        return bc.CHANNEL_RELEASE
    if raw not in bc.CHANNELS:
        raise SystemExit(f"{bc.ENV_BUILD_CHANNEL}={raw!r} 不在 {bc.CHANNELS} 里")
    return raw


def release_chain_guard(environ=None) -> None:
    """正式发行链（`build_desktop.py`）的闸门：声明了验收种类就拒绝打包。验收产物只许出自 CI 的 e2e 腿。"""
    if resolve_channel(environ) != bc.CHANNEL_RELEASE:
        raise SystemExit(
            f"发行链不许声明 {bc.ENV_BUILD_CHANNEL}={bc.CHANNEL_ACCEPTANCE}：验收构建只给 CI 的 e2e 产物用，绝不能随正式发布链产出"
        )


def resolve_product_channel(environ=None) -> str:
    """产品通道（ADR 0234）：缺省 / 空 = `stable`；不在闭集里直接中止。与构建种类各自独立。"""
    env = os.environ if environ is None else environ
    raw = (env.get(bc.ENV_PRODUCT_CHANNEL) or "").strip()
    if not raw:
        return bc.PRODUCT_STABLE
    if raw not in bc.PRODUCT_CHANNELS:
        raise SystemExit(f"{bc.ENV_PRODUCT_CHANNEL}={raw!r} 不在 {bc.PRODUCT_CHANNELS} 里")
    return raw


def write_marker(dest: Path, channel: str, product: str = bc.PRODUCT_STABLE) -> Path:
    """在 `dest` 下写标记模块（`dest` 随后进 `pathex`、模块名进 hiddenimports）；返回 `dest`。"""
    if channel not in bc.CHANNELS:
        raise ValueError(channel)
    if product not in bc.PRODUCT_CHANNELS:
        raise ValueError(product)
    dest.mkdir(parents=True, exist_ok=True)
    (dest / f"{bc.MARKER_MODULE}.py").write_text(
        f'"""构建时生成（scripts/build_channel.py），不进 git。"""\n{bc.MARKER_ATTR} = "{channel}"\n'
        f'{bc.PRODUCT_MARKER_ATTR} = "{product}"\n',
        encoding="utf-8",
    )
    return dest


def prepare(build_dir: Path, environ=None) -> tuple[Path, str]:
    """spec 入口：解析种类、写标记，返回（要加进 pathex 的目录, 种类）。"""
    channel = resolve_channel(environ)
    product = resolve_product_channel(environ)
    return write_marker(build_dir / "build-channel", channel, product), channel
