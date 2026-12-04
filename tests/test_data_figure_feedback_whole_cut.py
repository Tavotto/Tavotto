# ruff: noqa: F811, F401 - fixture 与帮助函数从相邻测试文件导入
"""整份取舍的类别被移除时，包摘要给界面的事实（ADR 0231 二期后续）。

判据的主语：`fit` 回的 `truncated` 条目与发送包 manifest / 备包摘要里同一条记录——
只能整份取舍的类别（`WHOLE_KINDS`）带 `whole: true`，被缩短的类别没有；旧的三个字段（kind / original_bytes / kept_bytes）一个不少。
"""

from __future__ import annotations

import io
import json
import random
import zipfile
import zlib

from test_data_figure_feedback_attach import (  # noqa: F401 - fixture
    _csv,
    _prepare,
    _propose,
    on,
)
from test_ai_data_prepare_api import api  # noqa: F401 - fixture

from tavotto.engine import diagdetail, diagsend

OLD_FIELDS = {"kind", "original_bytes", "kept_bytes"}


def _items():
    big = random.Random(1).randbytes(102_400)  # 压不动：缩短的目标才落在预期范围
    return [
        diagdetail.Item("logs", "a.log", big, shrink=lambda cap: big[:cap]),
        diagdetail.Item("data_files", "table-1.csv", random.Random(2).randbytes(50_000)),
    ]


def _build(items, truncated):
    # 用 zlib 的真实压缩后体积，与 fit 的压缩比估计一致
    return b"h" * (1000 + len(zlib.compress(b"".join(i.data for i in items), 6)))


def test_fit_marks_only_the_whole_kind_that_was_removed():
    # 预算只缺一点点：只会先把编号最大的数据文件整份移除
    data, kept, cut = diagdetail.fit(_items(), _build, 1000 + 102_400 + 500)
    assert [i.kind for i in kept] == ["logs"]
    assert [c["kind"] for c in cut] == ["data_files"]
    assert cut[0]["whole"] is True and cut[0]["kept_bytes"] == 0
    assert OLD_FIELDS <= set(cut[0])


def test_fit_does_not_mark_a_shortened_kind_and_keeps_the_old_fields():
    # 预算再紧：数据文件整份移除之后，日志还要被缩短——缩短的那条没有 whole
    data, kept, cut = diagdetail.fit(_items(), _build, 1000 + 40_000)
    by = {c["kind"]: c for c in cut}
    assert set(by) == {"data_files", "logs"}
    assert by["data_files"]["whole"] is True
    assert "whole" not in by["logs"] and OLD_FIELDS <= set(by["logs"])
    assert 0 < by["logs"]["kept_bytes"] < by["logs"]["original_bytes"]


def test_bundle_summary_carries_the_marker_and_the_manifest_records_it(on, monkeypatch):
    _m, client, figs, _s = on
    rng = random.Random(7)

    def rows():
        return [["g%d" % (i % 3), round(rng.random() * 1000, 6)] for i in range(40000)]

    _csv(figs, "data/w_one.csv", ["group", "value_mV"], rows())
    _csv(figs, "data/w_two.csv", ["group", "value_mV"], rows())
    tables = [{"path": "w_one.csv"}, {"path": "w_two.csv"}]
    assert _propose(client, tables=tables).get_json()["kind"] == "candidates"
    ctx = {"folder": "data", "tables": tables}
    base_out, _ = _prepare(client, ctx)
    full, flat = _prepare(client, ctx, ["data_files"])
    size = len(flat["optional-data.zip"])
    monkeypatch.setattr(diagsend, "MAX_BYTES", base_out["size"] + diagdetail.FIT_SLACK + size // 2)
    out, flat = _prepare(client, ctx, ["data_files"])
    row = next(c for c in out["truncated"] if c["kind"] == "data_files")
    assert row["whole"] is True and row["kept_bytes"] == 0 and OLD_FIELDS <= set(row)
    manifest = json.loads(flat["manifest.json"])
    assert next(c for c in manifest["truncated"] if c["kind"] == "data_files")["whole"] is True
    # 没被整份移除时，包里没有任何 whole
    assert not [c for c in full["truncated"] if "whole" in c]


def test_parse_ignores_a_non_true_marker(tmp_path):
    def info(entry):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("manifest.json", json.dumps({"schema_version": 21, "truncated": [entry]}))
        return diagsend.inspect_bundle(buf.getvalue()).truncated[0]

    base = {"kind": "x", "original_bytes": 1, "kept_bytes": 0}
    assert info({**base, "whole": True}).get("whole") is True
    assert "whole" not in info({**base, "whole": "yes"})
    assert "whole" not in info({**base, "whole": 1})
