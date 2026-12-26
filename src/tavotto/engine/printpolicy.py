"""导出 PDF、PS 和 EPS 时的字形嵌入规则（T-122）。

供渲染进程和生成独立 Python 的父进程共用。这里不导入 Matplotlib。
"""

EXPORT_FONTTYPE = 42


def font_rc() -> dict:
    """TrueType 保留 α、µ、≤ 等符号的可检索文字层。不要回到非嵌入的核心字体。"""
    return {
        "pdf.fonttype": EXPORT_FONTTYPE,
        "ps.fonttype": EXPORT_FONTTYPE,
        "pdf.use14corefonts": False,
        "ps.useafm": False,
    }
