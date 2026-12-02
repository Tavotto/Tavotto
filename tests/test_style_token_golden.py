"""样式变量对拍样本（ADR 0223 §五）：后端 `styletokens` / `vectoredit` 对 `tests/golden/style_token_vectors.json` 逐条核；前端
`web/src/lib/styleTokens.golden.test.ts` 读同一份——两侧规则只要有一边改了，另一边立刻红。"""

from __future__ import annotations

import copy
import json
from pathlib import Path

from tavotto.engine import styletokens as st, vectoredit as ve

VEC = json.loads(
    (Path(__file__).parent / "golden" / "style_token_vectors.json").read_text(encoding="utf-8")
)


def test_effective_vectors():
    for case in VEC["effective"]:
        eff = st.effective(*case["layers"])
        for path, want in case["expect"].items():
            assert eff[path] == want, (case["layers"], path)


def test_lighten_vectors():
    for src, want in VEC["lighten"]:
        assert st.lighten(src) == want, src


def test_apply_change_vectors():
    for case in VEC["applyChange"]:
        objs = copy.deepcopy(case["objects"])
        rep = st.apply_token_change(objs, st.effective(case["old"]), st.effective(case["new"]))
        assert objs == case["expect"]["objects"], case["name"]
        assert rep["kept"] == case["expect"]["kept"], case["name"]
        assert rep["rewritten"] == case["expect"]["rewritten"], case["name"]


def test_canvas_change_vectors_with_frame_partitions():
    for case in VEC["canvasChange"]:
        res = ve.apply_ops(
            copy.deepcopy(case["objects"]),
            [{"op": "set_tokens", "tokens": case["new"]["values"]}],
            tokens=case["old"],
        )
        by_id = {o["id"]: o for o in res["objects"]}
        assert [by_id[o["id"]] for o in case["objects"]] == case["expect"]["objects"], case["name"]


def test_frame_change_vectors():
    for case in VEC["frameChange"]:
        op = {"op": "set_tokens", "frame": case["outlineId"]}
        new = case["newOver"]
        if new is None:
            outline = next(o for o in case["objects"] if o["id"] == case["outlineId"])
            op["reset"] = list((outline.get("styleTokens") or {}).get("values") or {})
        else:
            if new.get("preset"):
                op["preset"] = new["preset"]
            if new.get("values"):
                op["tokens"] = new["values"]
        res = ve.apply_ops(copy.deepcopy(case["objects"]), [op], tokens=case["canvas"])
        by_id = {o["id"]: o for o in res["objects"]}
        assert [by_id[o["id"]] for o in case["objects"]] == case["expect"]["objects"], case["name"]
