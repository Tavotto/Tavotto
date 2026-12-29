"""「用 R 运行」没手填宽高时，图幅以脚本运行时实际存图的尺寸为准（ADR 0224，2026-12-29 修订）。真 R。"""

from __future__ import annotations

import pytest

from tavotto.engine import desktopproc, execspec, nativeggplot, nativesession
from test_native_ggplot_capture import COLD_START_TIMEOUT_S, _rscript_with_capture_packages

DEFAULT = (226.8, 151.2)
PLOTS = """library(ggplot2)
p <- ggplot(mpg, aes(displ, hwy)) + geom_point()
q <- p + labs(title = "另一张")
"""


def _inches(tmp_path, body, name="p", auto=True):
    rscript = _rscript_with_capture_packages()
    script = tmp_path / "图.R"
    script.write_text(PLOTS + body, encoding="utf-8")
    spec = execspec.desktop_native_spec(
        str(script), interpreter=rscript, cwd=str(tmp_path), project_root=str(tmp_path)
    )
    session = desktopproc.start(
        desktopproc.OwnedLaunch(
            spec, ggplot_target=nativeggplot.GgplotTarget(name, DEFAULT, frame_auto=auto)
        ),
        registry=nativesession.NativeSessionRegistry(),
    )
    try:
        state = session.wait_for_state(
            {nativesession.BARRIER, *nativesession.TERMINAL_STATES}, timeout=COLD_START_TIMEOUT_S
        )
        assert state == nativesession.BARRIER, session.script_error or session.public_state()
        (descriptor,) = session.ensure_built()["descriptors"]
        drawn = [round(mm / 25.4, 1) for mm in descriptor["size_mm"]]
        # 写回重放用的就是画出来的这个尺寸
        assert [round(pt / 72, 1) for pt in session.ggplot_target.frame_pt] == drawn
        return drawn
    finally:
        if session.state not in nativesession.TERMINAL_STATES:
            session.cancel_owned()


FALLBACK = [round(pt / 72, 1) for pt in DEFAULT]


@pytest.mark.parametrize(
    "body, name, want",
    [
        ('w <- 12.2\nggsave("a.pdf", p, width = w, height = w / 2)', "p", [12.2, 6.1]),
        (
            "save <- function(plot, file, w = 7, h = 5) ggsave(file, plot, width = w, height = h)\n"
            'save(p, "a.pdf", 9, 4)\nsave(q, "b.pdf")',
            "p",
            [9.0, 4.0],
        ),
        ('h <- 3\npdf("a.pdf", width = 2 * h, height = h)\nprint(p)\ndev.off()', "p", [6.0, 3.0]),
        # 存的是 p 加了一层的变体：全部存图只有一种尺寸，就用它
        ('ggsave("a.pdf", p + theme_bw(), width = 8, height = 5)', "p", [8.0, 5.0]),
        # 尺寸不止一种、又对不上这张图：不猜
        (
            'ggsave("a.pdf", q, width = 8, height = 5)\n'
            'ggsave("b.pdf", q + theme_bw(), width = 4, height = 4)',
            "p",
            FALLBACK,
        ),
        # 只 print（Rplots.pdf 的 7 × 7 没人选过）、根本没存：用交来的初值
        ("print(p)\nprint(p)", "p", FALLBACK),
        ("pdf.options(width = 10, height = 4)\nprint(p)\nprint(p)", "p", FALLBACK),
        ("print(p)\npdf.options(width = 10, height = 4)\nprint(p)", "p", FALLBACK),
        # 脚本自己存到 Rplots.pdf：尺寸不是默认值，就是它定的
        ('w <- 12.2\nggsave("Rplots.pdf", p, width = w, height = w / 2)', "p", [12.2, 6.1]),
        ("", "p", FALLBACK),
        ('s <- 5\nggsave("a.pdf", width = s, height = s)', "last_plot()", [5.0, 5.0]),
    ],
    ids=[
        "variable",
        "function",
        "device",
        "variant",
        "ambiguous",
        "print",
        "options",
        "options-late",
        "explicit-rplots",
        "none",
        "last",
    ],
)
def test_the_size_the_script_saved_wins(tmp_path, body, name, want):
    assert _inches(tmp_path, body, name) == want


def test_a_size_the_user_typed_is_kept(tmp_path):
    body = 'ggsave("a.pdf", p, width = 9, height = 4)'
    assert _inches(tmp_path, body, auto=False) == FALLBACK
