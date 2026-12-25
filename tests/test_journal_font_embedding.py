"""字体嵌入要求的取用（ADR 0218 第 4 期 `font_embedding`）：`journalfacts_fold.font_embedding_requirement`，
以及四种真实 PDF 的产物核验结果（判定的另一半在前端 `lib/journalFontEmbedding.ts`，读的就是这一项）。"""

from __future__ import annotations

import subprocess

import pytest

from tavotto.engine import journalfacts_fold, pool, submissioncheck
from tavotto.rendercore import inspector

BOTH = ["embedded", "outlined"]


def fact(fid="a", value=("embedded",), *, strength="required", **extra):
    return {
        "id": fid,
        "subject": "font_embedding",
        "relation": "in",
        "value": list(value),
        "strength": strength,
        "origin": "journal",
        "stage": "any",
        "quote": "All fonts should be embedded in the image files.",
        **extra,
    }


def pick(*facts):
    return journalfacts_fold.font_embedding_requirement(list(facts))


@pytest.mark.parametrize(
    "extra",
    [
        {},
        {"value": BOTH},
        {"strength": "unspecified"},
        {"conditions": {"image_representation": "vector"}},
        {"quote": "Embed all fonts in figures and tables."},
    ],
)
def test_judged(extra):
    assert pick(fact(**extra)) == {"fact_id": "a", "same": [], "advised": False}


@pytest.mark.parametrize("strength", ["recommended", "preferred"])
def test_advice(strength):
    assert pick(fact(strength=strength))["advised"] is True


@pytest.mark.parametrize(
    "extra",
    [
        {"relation": "eq", "value": "embedded"},
        {"relation": "eq"},
        {"value": "embedded"},
        {"value": []},
        {"value": ["outlined"]},
        {"value": ["embedded", "type1"]},
        {"value": ["embedded_or_outlined"]},
        {"unit": "none"},
        {"strength": "example"},
        {"strength": "typical"},
        {"strength": "permitted"},
        {"origin": "other"},
        # 只针对 EPS 的操作提示、限 EPS 的转曲要求：带着别的条件键或条件文字
        {
            "conditions": {"artifact_type": "EPS"},
            "quote": "For EPS export, you are likely asked for fonts to be embedded.",
        },
        {"conditions": {"image_representation": "raster"}},
        {"conditions": {"image_representation": ["vector", "raster"]}},
        {"condition_text": "Figures supplied in EPS format"},
        # 图文摘要等非插图对象
        {"quote": "The graphical abstract must have all fonts embedded."},
        {"quote": "Supplementary files: embed all fonts."},
        # 引文整段归在别的主语上：不从原文里猜（禁转曲、「嵌入」指插图进正文、复合原文）
        {
            "subject": "figure_guidance_text",
            "relation": "text",
            "quote": "Do not convert text to outlines or paths.",
        },
        {
            "subject": "figure_guidance_text",
            "relation": "text",
            "quote": "Do not embed figures into the main body file.",
        },
        {"subject": "figure_guidance_text", "relation": "text", "quote": "图需嵌入原文"},
        {
            "subject": "file_format",
            "quote": "EPS (or PDF): Vector drawings; embed all fonts.",
        },
    ],
)
def test_not_judged(extra):
    assert pick(fact(**extra)) is None


def test_one_requirement_binding_first_then_the_stricter_wording():
    got = pick(
        fact("advice", strength="recommended"),
        fact("either", BOTH),
        fact("embed", strength="unspecified"),
    )
    assert (got["fact_id"], sorted(got["same"]), got["advised"]) == (
        "embed",
        ["advice", "either"],
        False,
    )


@pytest.mark.parametrize(("strength", "state"), [("required", "confirm"), ("preferred", "advice")])
def test_rows_merge_and_stay_out_of_the_sidecar(strength, state):
    facts = [fact("a", strength=strength), fact("b", BOTH, strength=strength)]
    bundle = {"facts": [{**f, "source": "s"} for f in facts], "sources": {"s": {"url": "u"}}}
    rows = submissioncheck._mark_font_embedding(submissioncheck._v2_rows(bundle), bundle)
    assert [(r["origin"]["fact_id"], r["check"], r["source_state"]) for r in rows] == [
        ("a", "font_embedding", state)
    ]
    assert [o["fact_id"] for o in rows[0]["also"]] == ["b"]
    assert submissioncheck.sidecar_rows(rows) == []
    # 预检那一侧（折叠与确认清单）不因此多出东西
    folded = journalfacts_fold.fold(bundle)
    assert folded["rules"] == {} and folded["confirm"] == []


# ------------------------------------------------------------------ 四种真实 PDF
WORKER_PY = pool.find_worker_python()

_MAKE = """\
import sys
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import PathPatch
from matplotlib.textpath import TextPath

kind, out = sys.argv[1], sys.argv[2]
plt.rcParams["font.family"] = "sans-serif"
plt.rcParams["pdf.use14corefonts"] = kind == "base14"
plt.rcParams["pdf.fonttype"] = 3 if kind == "type3" else 42
fig = plt.figure(figsize=(3, 2))
if kind == "paths":
    ax = fig.add_axes((0, 0, 1, 1))
    ax.set_axis_off()
    ax.add_patch(PathPatch(TextPath((0.1, 0.5), "outlined", size=0.1)))
else:
    fig.text(0.1, 0.5, "label")
fig.savefig(out)
"""


@pytest.mark.skipif(WORKER_PY is None, reason="找不到装有 matplotlib 的解释器")
@pytest.mark.parametrize(
    ("kind", "expected"),
    [
        ("base14", inspector.FAILED),
        ("type3", inspector.UNKNOWN),
        ("type42", inspector.VERIFIED),
        ("paths", inspector.NOT_APPLICABLE),
    ],
)
def test_real_pdfs(tmp_path, kind, expected):
    out = tmp_path / f"{kind}.pdf"
    run = subprocess.run(
        [WORKER_PY, "-c", _MAKE, kind, str(out)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=90,
    )
    assert run.returncode == 0, run.stderr
    manifest = inspector.inspect(out, "pdf", plan={})
    assert manifest["checks"]["fonts_embedded"] == expected
