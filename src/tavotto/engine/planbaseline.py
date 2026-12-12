"""修改方案的基线核对：图文件（静态 PDF / PNG）与挂在它上面的脚本此刻的输出是否还是同一张图。

起因（beta 实测）：面板显示 / 审阅分享出的是磁盘上的静态图文件，而改图方案的 B0 与候选都要重跑脚本。脚本在出图文件之后改过、
文件没重跑时，用户看到的图与方案「改前」的图不是一张——方案一应用，面板就换成脚本现在的样子（标签没了、删掉的文字回来了）。
所以出 B0 时先比一次；对不上就不出方案，由用户选「按脚本当前输出改」还是「先运行脚本更新图文件」。

度量只用来**拦**，不用来证明一致：统一缩到同宽、轻微模糊（抗锯齿 / 字体栅格化的亚像素差抹平）、再数「明显不同」的像素占比。
比不了（读不到文件、渲染失败、没有 Pillow）一律返回 None = 不拦（宁可放过），调用方记日志码。
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import secrets
from pathlib import Path

from . import projectroot

LOG = logging.getLogger("tavotto")

#: 比较时统一缩到的宽度（px）：够看出文字 / 标签 / 柱子的有无，又把栅格化差抹得很小。
COMPARE_WIDTH = 480
#: 缩放后的高斯模糊半径（px）：抹平抗锯齿与字体微小差异；不能更大，否则一行小字就被模糊掉、拦不住标签丢失。
BLUR_RADIUS = 1.2
#: 单通道灰度差超过它（0–255）才算「这一点不同」。
PIXEL_DELTA = 40
#: 不同像素占比超过它就判「对不上」。取值依据（本次事故实测，480 px 宽）：同一张 PDF 经两条出图路径、不同像素尺寸的底噪约 0.85%；
#: 事故图（标签没了 + 斜字 + 柱边 + 网格）约 15%。2% = 底噪的两倍多、远低于真实脱节，宁可放过小差异（只差一行小字的约 0.5% 不拦）。
DRIFT_RATIO_MAX = 0.02
#: 两张图的宽高比相差超过它直接算对不上（图幅都变了）。
ASPECT_TOLERANCE = 0.03
#: 静态文件渲染的宽度（px）：与脚本预览同一档，缩放损失最小。
FILE_RENDER_WIDTH = 960
STATIC_SUFFIXES = (".pdf", ".png")
_ACCEPTED_FILE = "accepted-drift.json"
_ACCEPTED_MAX = 64


def drift_ratio(file_png: bytes, script_png: bytes) -> float | None:
    """两张 PNG 的「明显不同」像素占比（0–1）；宽高比对不上 = 1.0；任何一步失败 = None（比不了）。"""
    try:
        from PIL import Image, ImageChops, ImageFilter

        with (
            Image.open(io.BytesIO(file_png)) as a0,
            Image.open(io.BytesIO(script_png)) as b0,
        ):
            a, b = _flat(a0), _flat(b0)
        if a.width <= 0 or a.height <= 0 or b.width <= 0 or b.height <= 0:
            return None
        if abs((a.width / a.height) / (b.width / b.height) - 1.0) > ASPECT_TOLERANCE:
            return 1.0
        h = max(1, round(COMPARE_WIDTH * a.height / a.width))
        size = (COMPARE_WIDTH, h)
        pa = a.resize(size, Image.LANCZOS).filter(ImageFilter.GaussianBlur(BLUR_RADIUS))
        pb = b.resize(size, Image.LANCZOS).filter(ImageFilter.GaussianBlur(BLUR_RADIUS))
        hist = ImageChops.difference(pa, pb).convert("L").histogram()
        return sum(hist[PIXEL_DELTA + 1 :]) / float(size[0] * size[1])
    except Exception:  # noqa: BLE001 —— 比不了就是比不了：不拦
        LOG.info("修改方案基线核对: 比不了 原因=compare_failed", exc_info=True)
        return None


def _flat(im):
    """带透明的图铺到白底（PDF 渲染与脚本预览的背景处理不一定相同）。"""
    from PIL import Image

    rgba = im.convert("RGBA")
    bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
    return Image.alpha_composite(bg, rgba).convert("RGB")


def static_file_of(root: Path, rel_id: str) -> Path | None:
    """面板 id → 项目内的静态图文件（PDF / PNG 普通文件、不跟符号链接、不出项目）；不是就 None。"""
    if not isinstance(rel_id, str) or not rel_id.lower().endswith(STATIC_SUFFIXES):
        return None
    try:
        base = root.resolve()
        p = root / rel_id
        if p.is_symlink() or not p.is_file():
            return None
        p = p.resolve()
        return p if p.is_relative_to(base) else None
    except (OSError, ValueError):
        return None


def file_png(path: Path, render_pdf) -> bytes | None:
    """静态文件 → PNG 字节。PNG 原样读；PDF 交给调用方给的渲染函数（`pdfbackend.render_preview_png` 同形：`(path, width, out)`）。"""
    try:
        if path.suffix.lower() == ".png":
            return path.read_bytes()
        import tempfile

        with tempfile.TemporaryDirectory(prefix="plan-baseline-") as tmp:
            out = Path(tmp) / "file.png"
            render_pdf(path, FILE_RENDER_WIDTH, out)
            return out.read_bytes()
    except Exception:  # noqa: BLE001
        LOG.info("修改方案基线核对: 比不了 原因=file_render_failed", exc_info=True)
        return None


def file_digest(path: Path) -> str | None:
    try:
        h = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()[:16]
    except OSError:
        return None


def pair_key(file_sha: str, script_sha: str) -> str:
    return f"{file_sha}:{script_sha}"


# --------------------------------------------------------------------------- 「按脚本当前输出改」之后不再拦同一对
def _accepted_path(project_dir: Path) -> Path:
    return project_dir / _ACCEPTED_FILE


def accepted(project_dir: Path) -> set[str]:
    try:
        raw = json.loads(_accepted_path(project_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    items = raw.get("pairs") if isinstance(raw, dict) else None
    return {s for s in items if isinstance(s, str)} if isinstance(items, list) else set()


def accept(project_dir: Path, key: str) -> None:
    """记一对（文件摘要 + 脚本摘要）为「用户看过、按脚本改」；写不进去不抛（下次再问一次而已）。"""
    try:
        projectroot.mkdirs(project_dir)
        old = [s for s in _read_list(project_dir) if s != key]
        pairs = [*old, key][-_ACCEPTED_MAX:]
        tmp = project_dir / f".tmp-accepted-{secrets.token_hex(4)}"
        tmp.write_text(json.dumps({"pairs": pairs}), encoding="utf-8")
        os.replace(tmp, _accepted_path(project_dir))
    except OSError:
        LOG.info("修改方案基线核对: 记不下已确认的一对", exc_info=True)


def _read_list(project_dir: Path) -> list[str]:
    try:
        raw = json.loads(_accepted_path(project_dir).read_text(encoding="utf-8"))
        items = raw.get("pairs") if isinstance(raw, dict) else None
        return [s for s in items if isinstance(s, str)] if isinstance(items, list) else []
    except (OSError, ValueError):
        return []
