"""样式刷的权益判断（ADR 0250、ADR 0193 §一）。

只拦「新建 / 导入 / 改动」一支样式刷；已存的无论有没有 Pro 都能查看、导出、删除——那是用户自己的东西。
套用规则在 `styleops/`（Rust），存储在 `profilestore`（`KIND_BRUSH`）。
"""

from __future__ import annotations

from . import brand, license as engine_license, profilestore

#: 功能键（`license.FEATURES` 的成员；`test_license_callsites` 登记）
FEATURE = "style-brush"


def licensed() -> bool:
    return engine_license.has(FEATURE)


def require_write(kind: str) -> None:
    """写入清单之前：样式刷要 Pro，其它类型不受影响。"""
    if kind == profilestore.KIND_BRUSH and not licensed():
        raise profilestore.ProfileStoreError(
            "brush_not_licensed",
            f"样式刷是 {brand.PRO_NAME} 功能，已保存的样式刷仍可查看、导出与删除",
            status=403,
        )
