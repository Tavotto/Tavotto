"""原图 EPS 公共契约 / 固定 owned action；真实 PS 读取器与进程边界。"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tavotto import pdfbackend
from tavotto.engine import chartprofile
from test_native_scene_eps import (
    svg,
)

# Reuse the existing real process owner/lease/reap and independent reader fixtures.
pytest_plugins = ("test_chart_process", "test_native_scene_eps")

# 注：本文件只保留不依赖 4/9 owned 子进程把手（`child` fixture）与
# `chartprocess.MAX_EPS_BYTES` 的契约用例（后者的现行实现是 `chartwire` +
# `rendercore/epscontainer`，等价覆盖归 4/9）。


def prepared():
    return pdfbackend.prepare_original_eps(
        svg('<rect id="keep" x="10" y="15" width="20" height="10" fill="green"/>'),
        (100, 100),
    )["payload"]


def test_public_preparer_returns_json_facts_and_binds_exact_full_scene(faces):
    source = svg(
        '<path id="unbound" d="M10 20H80V30H10Z" fill="green"/>'
        '<text x="5" y="50" font-size="10" font-family="sans-serif">Á 原图</text>'
    )
    value = pdfbackend.prepare_original_eps(source, (100, 100))
    assert set(value) == {"payload", "facts", "notes"}
    chartprofile.check_json_budget(value)
    assert json.loads(json.dumps(value)) == value
    assert value["payload"]["source_svg_sha256"] == hashlib.sha256(source).hexdigest()
    assert value["facts"]["paths"] == 1 and value["facts"]["outlined_glyphs"] >= 4
    assert isinstance(value["notes"], list)
    assert "prepare_original_eps" in pdfbackend.__all__


@pytest.mark.parametrize(
    "size", [None, (100,), (True, 100), ("100", 100), (0, 100), (10**1000, 10)]
)
def test_public_invalid_size_has_contract_error_without_loading_fonts(size, monkeypatch):
    from tavotto.rendercore import facade

    monkeypatch.setattr(facade, "provider", lambda: pytest.fail("invalid size loaded fonts"))
    with pytest.raises(pdfbackend.OriginalEPSError) as caught:
        pdfbackend.prepare_original_eps(svg(""), size)
    assert caught.value.code == "native_eps_invalid_payload"


@pytest.mark.parametrize(
    "body,code,operation",
    [
        (
            '<rect width="10" height="10" fill-opacity=".5"/>',
            "unsupported_capability",
            "object_alpha",
        ),
        (
            '<g opacity=".5"><rect width="10" height="10"/></g>',
            "unsupported_capability",
            "group_opacity",
        ),
        (
            '<defs><linearGradient id="g"/></defs><rect width="10" height="10" fill="url(#g)"/>',
            "svgir_gradient",
            None,
        ),
    ],
)
def test_public_errors_preserve_expression_reason_and_params(faces, body, code, operation):
    with pytest.raises(pdfbackend.OriginalEPSError) as caught:
        pdfbackend.prepare_original_eps(svg(body), (100, 100))
    assert caught.value.code == code
    if operation:
        assert caught.value.params["operation"] == operation
        assert caught.value.params["reason"]
    else:
        assert caught.value.params == {}


def test_public_preparation_does_not_import_parent_scientific_stack_or_pdfium(tmp_path):
    script = r"""
import importlib.abc, json, sys
denied={'matplotlib','numpy','pypdfium2','fitz','pymupdf'}
class Missing(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, *_args):
        if fullname.split('.')[0] in denied:
            raise ModuleNotFoundError(fullname, name=fullname)
sys.meta_path.insert(0,Missing())
from tavotto import pdfbackend
source='<svg xmlns="http://www.w3.org/2000/svg" width="100pt" height="100pt"><text x="5" y="50">原图 Á</text></svg>'.encode()
value=pdfbackend.prepare_original_eps(source,(100,100))
assert value['facts']['outlined_glyphs']>=4
assert not denied.intersection(sys.modules)
print(json.dumps({'outlined_glyphs':value['facts']['outlined_glyphs'],'denied_loaded':[]}))
"""
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
    result = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", "-c", script],
        env=env,
        capture_output=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == 0, result.stderr.decode(errors="replace")
    assert json.loads(result.stdout)["denied_loaded"] == []


def response(payload):
    return {
        "ok": True,
        "engine": {"matplotlib": "m", "numpy": "n", "tavotto": "t"},
        "eps_b64": base64.b64encode(
            b"%!PS-Adobe-3.0 EPSF-3.0\n%%EndComments\n%%EndProlog\nshowpage\n"
        ).decode(),
        **{
            key: payload[key] for key in ("source_svg_sha256", "ps_sha256", "width_pt", "height_pt")
        },
    }
