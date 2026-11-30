"""投稿核对报告（ADR 0216 §二.4 / §八.5）：前端排好字的报告内容 → 一份 A4 PDF，写进用户选的投稿文件夹。

**只排版，不判断**：每一格文字都由前端按界面语言写好（「符合」「已改」「没核到」……），本模块不认识任何期刊要求，
也不改写措辞（ADR 0216 §四 的表达纪律在前端那一处）。排版走 RenderCore 的画布合成（`facade.compose`）：
每页一块 A4 画布，文字对象自动折行、中日韩字落批准的 Noto 族，原文截图作位图面板放进去，逐页 `save_pdf`
后由 `facade.concat_pdf` 按页序拼成一份——与导出同一套字体与写 PDF 的路径，不另引 PDF 库。

原文截图由前端转成 PNG 送来（期刊库里是 webp，父进程不解 webp、也不为它引 Pillow，见 export-pipeline）。
本模块只认 PNG 签名、按 IHDR 取像素宽高定比例。

权益判断不在这里（`test_license_callsites` 登记表不变）：路由先问 `submissioncheck.licensed()`。
"""

from __future__ import annotations

import base64
import contextlib
import os
import shutil
import struct
import tempfile
from pathlib import Path

PAGE_W, PAGE_H = 210.0, 297.0
MARGIN_X, MARGIN_TOP, MARGIN_BOTTOM = 20.0, 20.0, 18.0
CONTENT_W = PAGE_W - 2 * MARGIN_X
#: 页脚页码的基线带（页面底部留给它，正文不越过）
FOLIO_Y = PAGE_H - 12.0

INK = "#1c1c1c"
MUTED = "#6b6b6b"
FAINT = "#8f8f8f"
RULE = "#d6d6d6"

MAX_ITEMS = 300
MAX_FILES = 200
MAX_TEXT = 4000
MAX_SNAPSHOT_BYTES = 4 * 1024 * 1024
MAX_SNAPSHOT_MM = 48.0
MAX_SNAPSHOT_W_MM = 120.0
#: 截图按这个密度换算自然尺寸（期刊库截图是 2× 屏幕像素）
SNAPSHOT_PPI = 240.0
PNG_SIG = b"\x89PNG\r\n\x1a\n"
#: 报告文件名的扩展名；基名由前端按界面语言给（「投稿核对报告」），经与导出同一份文件名规则校验
EXT = ".pdf"


class ReportError(ValueError):
    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code


# ---------------------------------------------------------------------------
# 输入
# ---------------------------------------------------------------------------
def _text(value: object, *, allow_empty: bool = True) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str) or len(value) > MAX_TEXT:
        raise ReportError("invalid_report", "文字字段不合规")
    if not allow_empty and not value.strip():
        raise ReportError("invalid_report", "必填文字为空")
    # 旧标记里只有 `^{` / `_{` 有含义（上下标）；报告里的原话一律按字面排
    return value.replace("^{", "^ {").replace("_{", "_ {")


#: 短字段（名字、要求、结果、出处、文件表一格、抬头）最多排这么多字，多了截成「…」：
#: 这些框窄，不截的话一格就可能比一页还高（原话 `quote` 不截，按行跨页续排，见 `layout`）
SHORT_TEXT = 240
FOOTER_TEXT = 800


def _short(value: object, limit: int = SHORT_TEXT, *, allow_empty: bool = True) -> str:
    text = _text(value, allow_empty=allow_empty)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def png_size(data: bytes) -> tuple[int, int]:
    """PNG 的像素宽高（IHDR）。不是 PNG / 尺寸不合理 → `ReportError`。"""
    if len(data) < 24 or not data.startswith(PNG_SIG) or data[12:16] != b"IHDR":
        raise ReportError("invalid_snapshot", "原文截图不是 PNG")
    w, h = struct.unpack(">II", data[16:24])
    if not (0 < w <= 20000 and 0 < h <= 20000):
        raise ReportError("invalid_snapshot", "原文截图尺寸不合规")
    return int(w), int(h)


def _snapshot(value: object) -> bytes | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ReportError("invalid_snapshot", "原文截图必须是 base64 PNG")
    try:
        data = base64.b64decode(value, validate=True)
    except (ValueError, TypeError) as exc:
        raise ReportError("invalid_snapshot", "原文截图不是合法 base64") from exc
    if len(data) > MAX_SNAPSHOT_BYTES:
        raise ReportError("invalid_snapshot", "原文截图太大")
    png_size(data)
    return data


def normalize(raw: object) -> dict:
    """前端送来的报告 → 校验过的内部形状。形状不对 → `ReportError("invalid_report")`。"""
    if not isinstance(raw, dict):
        raise ReportError("invalid_report", "报告必须是对象")
    files = raw.get("files") or {}
    if not isinstance(files, dict):
        raise ReportError("invalid_report", "files 必须是对象")
    head = files.get("head") or []
    rows = files.get("rows") or []
    if not isinstance(head, list) or not isinstance(rows, list) or len(rows) > MAX_FILES:
        raise ReportError("invalid_report", "files 形状不对")
    cols = len(head)
    if cols not in (0, 3):
        raise ReportError("invalid_report", "文件表必须是三列")
    out_rows = []
    for r in rows:
        if not isinstance(r, list) or len(r) != 3:
            raise ReportError("invalid_report", "文件表每行三格")
        out_rows.append([_short(c) for c in r])
    items = raw.get("items") or []
    if not isinstance(items, list) or len(items) > MAX_ITEMS:
        raise ReportError("invalid_report", "items 形状不对")
    out_items = []
    for it in items:
        if not isinstance(it, dict):
            raise ReportError("invalid_report", "item 必须是对象")
        out_items.append(
            {
                "name": _short(it.get("name"), allow_empty=False),
                "want": _short(it.get("want")),
                "result": _short(it.get("result")),
                "quote": _text(it.get("quote")),
                "source": _short(it.get("source")),
                "snapshot": _snapshot(it.get("snapshot")),
            }
        )
    return {
        "kicker": _short(raw.get("kicker")),
        "title": _short(raw.get("title"), allow_empty=False),
        "meta": _short(raw.get("meta")),
        "head": [_short(c) for c in head],
        "rows": out_rows,
        "items": out_items,
        "footer": _short(raw.get("footer"), FOOTER_TEXT),
        "folio": _short(raw.get("folio")) or "{page} / {pages}",
    }


# ---------------------------------------------------------------------------
# 排版
# ---------------------------------------------------------------------------
class _Measure:
    """文字块在给定框宽下的高度（mm），与真正落笔用同一份排版（`typography.layout_text`）。"""

    def __init__(self) -> None:
        from ..rendercore import facade

        self._facade = facade

    def height(self, t: dict) -> float:
        from ..rendercore import typography
        from ..rendercore.ir import mm2pt

        fs = self._facade._faces(
            t.get("font_family", "sans-serif"), bool(t.get("bold")), bool(t.get("italic"))
        )
        block = typography.layout_text({**t, "h_mm": 1000.0}, fs, None)
        if block is None or not block.lines:
            return 0.0
        top = mm2pt(t["y_mm"])
        size = float(t["size_pt"])
        line_h = float(t.get("line_height") or 1.25)
        bottom = block.lines[-1].baseline + size * (line_h - 1.0 + 0.25)
        return max((bottom - top) * 25.4 / 72.0, 0.0)

    def split(self, t: dict, avail_mm: float) -> tuple[str, str]:
        """按排好的行把文字切成「这页放得下的」与「剩下的」（都按行拼回，同一框宽重排出同样的行）。"""
        from ..rendercore import typography

        fs = self._facade._faces(
            t.get("font_family", "sans-serif"), bool(t.get("bold")), bool(t.get("italic"))
        )
        block = typography.layout_text({**t, "y_mm": 0.0, "h_mm": 1000.0}, fs, None)
        if block is None or not block.lines:
            return "", ""
        size = float(t["size_pt"])
        line_h = float(t.get("line_height") or 1.25)
        tail = size * (line_h - 1.0 + 0.25)
        fit = 0
        for k, line in enumerate(block.lines):
            if (line.baseline + tail) * 25.4 / 72.0 > avail_mm:
                break
            fit = k + 1
        lines = [ln.logical for ln in block.lines]
        return "\n".join(lines[:fit]), "\n".join(lines[fit:])


def _txt(
    oid: str,
    text: str,
    x: float,
    y: float,
    w: float,
    size: float,
    *,
    color: str = INK,
    bold: bool = False,
    italic: bool = False,
    family: str = "sans-serif",
    align: str = "left",
    line_height: float = 1.35,
) -> dict:
    return {
        "id": oid,
        "type": "text",
        "text": text,
        "x_mm": x,
        "y_mm": y,
        "w_mm": w,
        "h_mm": 10.0,
        "size_pt": size,
        "bold": bold,
        "italic": italic,
        "color": color,
        "align": align,
        "font_family": family,
        "line_height": line_height,
    }


def _rule(oid: str, x: float, y: float, w: float, color: str = RULE) -> dict:
    return {
        "id": oid,
        "type": "shape",
        "shape": "rect",
        "x_mm": x,
        "y_mm": y,
        "w_mm": w,
        "h_mm": 0.2,
        "fill": color,
        "stroke": False,
    }


class _Pages:
    """逐块往下排；放不下就换页。每块（一行文件表 / 一条要求）是不可分的整体。"""

    def __init__(self, measure: _Measure) -> None:
        self.measure = measure
        self.pages: list[list[dict]] = [[]]
        self.y = MARGIN_TOP
        self._n = 0

    def oid(self) -> str:
        self._n += 1
        return f"r{self._n}"

    def room(self) -> float:
        return FOLIO_Y - 6.0 - self.y

    def new_page(self) -> None:
        if self.pages[-1]:
            self.pages.append([])
        self.y = MARGIN_TOP

    def block(self, height: float, build) -> None:
        if height > self.room() and self.pages[-1]:
            self.pages.append([])
            self.y = MARGIN_TOP
        self.pages[-1].extend(build(self.y))
        self.y += height

    def h(self, t: dict) -> float:
        return self.measure.height(t)


def layout(
    report: dict, snapshot_paths: dict[int, tuple[Path, tuple[int, int]]]
) -> list[list[dict]]:
    """报告 → 每页的画布对象（`facade.compose` 的输入）。纯排版，可单测。"""
    p = _Pages(_Measure())

    # 抬头：小标题 / 期刊名 / 日期与出处一行
    head: list[dict] = []
    y = MARGIN_TOP
    if report["kicker"]:
        t = _txt(p.oid(), report["kicker"], MARGIN_X, y, CONTENT_W, 8.5, color=MUTED)
        head.append(t)
        y += p.h(t) + 1.0
    t = _txt(p.oid(), report["title"], MARGIN_X, y, CONTENT_W, 17, family="serif", line_height=1.2)
    head.append(t)
    y += p.h(t) + 1.2
    if report["meta"]:
        t = _txt(p.oid(), report["meta"], MARGIN_X, y, CONTENT_W, 8.5, color=MUTED)
        head.append(t)
        y += p.h(t)
    y += 4.0
    head.append(_rule(p.oid(), MARGIN_X, y, CONTENT_W, "#bdbdbd"))
    p.pages[-1].extend(head)
    p.y = y + 5.0

    # 文件表（三列：文件 / 尺寸 / 核验）
    widths = (62.0, 40.0, CONTENT_W - 102.0)
    xs = (MARGIN_X, MARGIN_X + widths[0], MARGIN_X + widths[0] + widths[1])

    def row(cells: list[str], color: str, top_rule: bool):
        objs = [
            _txt(p.oid(), c, xs[i] + (0 if i == 0 else 2.0), 0.0, widths[i] - 2.0, 8.5, color=color)
            for i, c in enumerate(cells)
        ]
        hgt = max((p.h({**o, "y_mm": 0.0}) for o in objs), default=0.0) + 3.0

        def build(top: float):
            out = []
            if top_rule:
                out.append(_rule(p.oid(), MARGIN_X, top, CONTENT_W, "#e6e6e6"))
            for o in objs:
                out.append({**o, "y_mm": top + 1.5})
            return out

        p.block(hgt, build)

    if report["head"] and report["rows"]:
        row(report["head"], MUTED, False)
        for r in report["rows"]:
            row(r, INK, True)
        p.y += 7.0

    # 逐条要求
    num_w = 7.0
    result_w = 52.0
    for i, it in enumerate(report["items"]):
        n = _txt(p.oid(), str(i + 1), MARGIN_X, 0.0, num_w, 8.5, color=FAINT)
        title = it["name"] + (f"  {it['want']}" if it["want"] else "")
        name = _txt(
            p.oid(),
            title,
            MARGIN_X + num_w,
            0.0,
            CONTENT_W - num_w - result_w - 3.0,
            10,
            bold=False,
        )
        result = _txt(
            p.oid(),
            it["result"],
            PAGE_W - MARGIN_X - result_w,
            0.0,
            result_w,
            8.5,
            color=MUTED,
            align="right",
        )
        line_h = max(p.h(name), p.h(result), p.h(n))
        body_x = MARGIN_X + num_w
        body_w = CONTENT_W - num_w
        snap = snapshot_paths.get(i)
        quote = None
        img_h = 0.0
        img_w = 0.0
        if snap is not None:
            _, (pw, ph) = snap
            # 截图按 SNAPSHOT_PPI 的自然尺寸放，宽不超过 MAX_SNAPSHOT_W_MM、高不超过 MAX_SNAPSHOT_MM
            img_w = min(body_w, MAX_SNAPSHOT_W_MM, pw * 25.4 / SNAPSHOT_PPI)
            img_h = img_w * ph / pw
            if img_h > MAX_SNAPSHOT_MM:
                img_h = MAX_SNAPSHOT_MM
                img_w = img_h * pw / ph
        elif it["quote"]:
            quote = _txt(
                p.oid(),
                it["quote"],
                body_x,
                0.0,
                body_w,
                9.5,
                color="#333333",
                italic=True,
                family="serif",
            )
        source = (
            _txt(p.oid(), it["source"], body_x, 0.0, body_w, 7.5, color=FAINT)
            if it["source"]
            else None
        )
        source_h = p.h(source) if source else 0.0
        head_h = line_h + 1.5 + (img_h + 1.5 if snap else 0.0)
        # 抬头（名字 / 结果 / 截图）不拆：连同原话的第一行（或出处）一起放不下就换页
        first = min(p.h(quote), 6.0) if quote else source_h
        if head_h + first > p.room():
            p.new_page()
        top = p.y
        objs = [{**n, "y_mm": top + 0.4}, {**name, "y_mm": top}, {**result, "y_mm": top + 0.4}]
        if snap is not None:
            y2 = top + line_h + 1.5
            objs.append(
                {
                    "id": f"snap{i}",
                    "type": "panel",
                    "x_mm": body_x,
                    "y_mm": y2,
                    "w_mm": img_w,
                    "h_mm": img_h,
                }
            )
            objs.append(_frame(p.oid(), body_x, y2, img_w, img_h))
        p.pages[-1].extend(objs)
        p.y = top + head_h
        # 原话按行往下排，一页放不下就接着排到下一页（再长也不会越出页面、悄悄丢字）
        rest = quote["text"] if quote else ""
        while rest:
            piece = {**quote, "text": rest, "id": p.oid()}
            fit, rest = p.measure.split(piece, p.room())
            if not fit:
                if not p.pages[-1] or p.y == MARGIN_TOP:
                    # 空白页上一行都放不下：不可能（行高远小于一页），防御性地整段放下去
                    fit, rest = piece["text"], ""
                else:
                    p.new_page()
                    continue
            placed = {**piece, "text": fit, "y_mm": p.y}
            p.pages[-1].append(placed)
            p.y += p.h(placed) + 1.0
        if source is not None:
            if source_h > p.room():
                p.new_page()
            p.pages[-1].append({**source, "y_mm": p.y})
            p.y += source_h
        p.y += 6.0

    if report["footer"]:
        p.y += 2.0
        foot = _txt(p.oid(), report["footer"], MARGIN_X, 0.0, CONTENT_W, 7.5, color=FAINT)
        fh = p.h(foot) + 3.0

        def build_footer(top: float, foot=foot):
            return [
                _rule(p.oid(), MARGIN_X, top, CONTENT_W, "#bdbdbd"),
                {**foot, "y_mm": top + 2.5},
            ]

        p.block(fh, build_footer)

    pages = p.pages
    total_pages = len(pages)
    if total_pages > 1:
        for k, objs in enumerate(pages):
            label = (
                report["folio"].replace("{page}", str(k + 1)).replace("{pages}", str(total_pages))
            )
            objs.append(
                _txt(
                    f"folio{k}",
                    label,
                    MARGIN_X,
                    FOLIO_Y,
                    CONTENT_W,
                    7.5,
                    color=FAINT,
                    align="center",
                )
            )
    return pages


def _frame(oid: str, x: float, y: float, w: float, h: float) -> dict:
    return {
        "id": oid,
        "type": "shape",
        "shape": "rect",
        "x_mm": x,
        "y_mm": y,
        "w_mm": w,
        "h_mm": h,
        "stroke_pt": 0.4,
        "stroke_color": "#e0e0e0",
        "color": "#e0e0e0",
    }


def render(report: dict, out: Path) -> int:
    """排好的报告写成 `out`（一份多页 PDF）；回页数。临时文件放在系统临时目录，结束删掉。"""
    from ..rendercore import facade

    tmp = Path(tempfile.mkdtemp(prefix="tavotto-report-"))
    try:
        snaps: dict[int, tuple[Path, tuple[int, int]]] = {}
        for i, it in enumerate(report["items"]):
            data = it.get("snapshot")
            if data:
                path = tmp / f"snap{i}.png"
                path.write_bytes(data)
                snaps[i] = (path, png_size(data))
        pages = layout(report, snaps)
        singles = []
        for k, objs in enumerate(pages):
            single = tmp / f"page{k}.pdf"
            with facade.compose(PAGE_W, PAGE_H) as canvas:
                for o in objs:
                    canvas.place(o, 300, lambda obj, _dpi: snaps[int(str(obj["id"])[4:])][0])
                canvas.save_pdf(single)
            singles.append(single)
        return facade.concat_pdf(singles, out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------
# 投稿文件夹
# ---------------------------------------------------------------------------
def target_folder(raw: object) -> Path:
    """用户在系统对话框 / 目录浏览器里选的投稿文件夹（与「导出位置」设置同一档信任：本机用户自己选的路径）。

    只收绝对路径；不存在就建；建不了或不是目录 → `ReportError("folder_unwritable")`。
    """
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw or len(raw) > 4096:
        raise ReportError("invalid_folder", "folder 不合规")
    path = Path(os.path.expanduser(raw))
    if not path.is_absolute():
        raise ReportError("invalid_folder", "folder 必须是绝对路径")
    path = path.resolve()
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ReportError("folder_unwritable", "建不了这个文件夹") from exc
    if not path.is_dir() or not os.access(path, os.W_OK):
        raise ReportError("folder_unwritable", "这个文件夹写不进去")
    return path


def write(report: dict, folder: Path, base: str, *, replace: bool) -> tuple[Path, int]:
    """写进 `folder/<base>.pdf`：先写临时文件、拼好再原子替换。`replace=False` 且已有同名 → `ReportError("conflict")`。"""
    from . import atomicio

    dest = folder / f"{base}{EXT}"
    if dest.exists() and not replace:
        raise ReportError("conflict", dest.name)
    fd, tmp_name = tempfile.mkstemp(prefix=".tavotto-report-", suffix=EXT, dir=folder)
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        pages = render(report, tmp)
        # mkstemp 建的是 0600：报告要和旁边导出的图一样能被别人读（发给合作者、拖进投稿系统）
        with contextlib.suppress(OSError):
            os.chmod(tmp, 0o644)
        if replace:
            atomicio.publish_file(tmp, dest)
        else:
            # 没让替换：原子「不存在才建」。开头查过不存在，排版途中有人建了同名文件（另一次保存）也不盖掉它
            try:
                atomicio.publish_file_if_absent(tmp, dest)
            except FileExistsError as exc:
                raise ReportError("conflict", dest.name) from exc
    finally:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
    return dest, pages
