"""被测壳的应用标识：正式版与测试版（ADR 0234）的壳数据目录不同，按被测 exe 认。"""

from __future__ import annotations

import os
from pathlib import PureWindowsPath

from tavotto.engine import brand


def bundle_id(exe: str | None = None) -> str:
    exe = os.environ.get("TAVOTTO_DESKTOP_EXE", "") if exe is None else exe
    beta_exe = f"{brand.display_name(brand.CHANNEL_BETA)}.exe"
    is_beta = PureWindowsPath(exe).name.casefold() == beta_exe.casefold()
    return brand.desktop_bundle_id(brand.CHANNEL_BETA if is_beta else brand.CHANNEL_STABLE)
