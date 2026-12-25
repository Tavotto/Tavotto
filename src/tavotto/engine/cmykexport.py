"""导出作业里的「转成 CMYK」这一步（ADR 0256）：`produce` 之后、检查与发布之前。

本体在 `rendercore/cmyk.py`（只认识文件）；这里只把作业的临时产物换掉并记下量到的结果。
**一份要么整份是 CMYK、要么原样是 RGB**：转换写到旁边的新文件，成功才换过去；任何异常都留原文件。
`color_space` 一律打开最后要发布的那个文件量出来，不照抄请求。没有权益判断（权威在投稿核对的端点）。
"""

from __future__ import annotations

import logging

from . import exportjob, exportreq

LOG = logging.getLogger(__name__)


def apply(job: exportjob.ExportJob, produced: list) -> list:
    """把这次作业的 PDF / TIFF 换成 CMYK；别的格式原样（`color_space` 量出来是 `rgb`）。"""
    from ..rendercore import cmyk

    converters = {
        exportreq.FORMAT_PDF: cmyk.convert_pdf,
        exportreq.FORMAT_TIFF: cmyk.convert_tiff,
    }
    for item in produced:
        if item.tmp_path is None or item.error_code is not None:
            continue
        convert = converters.get(item.format)
        if convert is not None:
            out = item.tmp_path.with_name(f"cmyk-{item.tmp_path.name}")
            try:
                convert(item.tmp_path, out, check=job.check_cancelled)
                item.tmp_path = out
            except exportjob.Cancelled:
                raise
            except Exception as exc:  # noqa: BLE001 —— 转不了就交付原来的 RGB，回执照实说
                LOG.warning("导出没有转成 CMYK（%s）：%s: %s", item.format, type(exc).__name__, exc)
        item.color_space = cmyk.measure(item.tmp_path, item.format)
    return produced
