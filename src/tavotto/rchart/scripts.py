"""R script selection and byte-preserving copies, independent of the geometry."""

from __future__ import annotations

import codecs
import os
import secrets
from pathlib import Path
from textwrap import indent

from . import _literal, _need


def encoding(data: bytes) -> str:
    """Check strictly before giving the file to R, which can silently truncate a line."""
    if b"\0" not in data:
        for codec in ("UTF-8", "GBK"):
            try:
                data.decode(codec)
            except UnicodeDecodeError:
                continue
            return codec
    _need(False, code="r_script_encoding")


def request(figure: int | None) -> str:
    if figure is None:
        return ""
    _need(type(figure) is int and 1 <= figure <= 2**31 - 1, code="r_figure_index")
    return str(figure)


def check_selection(facts: dict, figure: int | None) -> None:
    """R lists figures in draw order, before any geometry-specific checks."""
    _need(not facts.get("unsupported_device"), code="r_graphics_device_unsupported")
    if "figures" in facts:
        _need(figure is None, code="r_figure_index")
        _need(False, code="r_figure_choice", figures=facts["figures"])


def _encode(text: str, codec: str) -> bytes:
    # R accepts Unicode escapes in strings, even in a title added to a GBK script.
    output = bytearray()
    while text:
        try:
            output.extend(text.encode(codec))
            break
        except UnicodeEncodeError as exc:
            output.extend(text[: exc.start].encode(codec))
            for c in text[exc.start : exc.end]:
                escape = f"\\u{ord(c):04x}" if ord(c) <= 0xFFFF else f"\\U{ord(c):08x}"
                output.extend(escape.encode("ascii"))
            text = text[exc.end :]
    return bytes(output)


def _newline(data: bytes) -> bytes:
    crlf = data.count(b"\r\n")
    lf = data.count(b"\n") - crlf
    if crlf == lf:
        return b"\r\n" if data.partition(b"\n")[0].endswith(b"\r") else b"\n"
    return b"\r\n" if crlf > lf else b"\n"


def copy_bytes(
    folder: Path,
    source: dict,
    home: str,
    block: list[str],
    *,
    filename: str,
    canvas_pt: tuple[float, float],
) -> bytes:
    """Wrap the original statements as unevaluated R code. Never deparse or re-encode them."""
    path = Path(source["path"])
    data = path.read_bytes()
    codec = encoding(data)
    bom = codecs.BOM_UTF8 if data.startswith(codecs.BOM_UTF8) else b""
    data = data[len(bom) :]
    eol = _newline(data)
    try:
        relative = os.path.relpath(path.parent, home)
    except ValueError:  # different Windows drives
        relative = str(path.parent)
    names = ("r_outputs.R", "r_devices.R", "r_scripts.R")
    modules = [(folder / name).read_text("utf-8") for name in names]
    header = "\n".join(
        [
            "(function(.code) {",
            *(indent(module.rstrip(), "  ") for module in modules),
            "  modify <- function(.plot) {",
            indent("\n".join(block), "    "),
            "    .plot",
            "  }",
            f"  edit <- list(index = {source.get('figure', 1)}L, apply = modify,"
            f" canvas_pt = c({canvas_pt[0]}, {canvas_pt[1]}), home = {_literal(relative)})",
            "  run_script(as.list(substitute(.code))[-1L], edit = edit,",
            f'             destination = copy_outputs("{secrets.token_hex(16)}", {_literal(filename)}))',
            "})({",
            "",
        ]
    )
    if data.endswith(b"\n"):
        close = b"})" + eol
    else:
        # Rscript --encoding can drop an unterminated final line during conversion.
        close = eol + b"})" + (eol + b"# Tavotto" if codec == "GBK" else b"")
    return bom + _encode(header, codec).replace(b"\n", eol) + data + close
