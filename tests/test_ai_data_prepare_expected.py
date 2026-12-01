# ruff: noqa: F811, F401 - `api` / `_dirs` / `_adapter_registration_is_cleaned` 是从别的测试文件导入的 fixture
"""采用与出备选的期望值取自会话内存，不取磁盘上的 `meta.json`（issue #2452）。

判据的主语：HTTP 响应的稳定码、项目里的字节（零写入）、会话状态。场景是候选目录里的表（或脚本）与 `meta.json`
被**一起**改成彼此一致——磁盘上自洽，但不是会话核过的那一份——三条路（出备选 / 出图提交 / 单独采用）都必须拒绝。
全程假模型，不联网。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from tavotto.engine import ai_data_prepare as dp, ai_data_prepare_session as ps
from test_ai_data_prepare_api import _adapter_registration_is_cleaned, api, post
from test_ai_data_prepare_figure import (
    PLOT,
    _dirs,
    _proposed,
    commit,
    needs_worker,
    propose,
    ready,
    state_of,
    tree,
)


def _cand() -> Path:
    (cand,) = list(dp.PREPARE_DIR.iterdir())
    return cand


def _rewrite(path: Path, data: bytes) -> None:
    path.chmod(0o644)
    path.write_bytes(data)


def swap_table_and_meta(cand: Path) -> bytes:
    """把 `out.csv` 换成别的数，并把 `meta.json` 里表的 sha256 / 大小 / mtime 改成与新字节一致。回新字节。"""
    out = cand / dp.OUT_NAME
    new = out.read_bytes().replace(b"2", b"7")
    assert new != out.read_bytes()
    _rewrite(out, new)
    meta_p = cand / dp.META_NAME
    meta = json.loads(meta_p.read_text(encoding="utf-8"))
    meta["out"] = {
        "sha256": hashlib.sha256(new).hexdigest(),
        "size": len(new),
        "mtime_ns": out.stat().st_mtime_ns,
    }
    _rewrite(meta_p, json.dumps(meta).encode("utf-8"))
    assert dp.candidate_table(cand.name) is not None, "自检：磁盘上是自洽的（按磁盘 meta 判它没变）"
    return new


def swap_script_and_meta(cand: Path) -> None:
    script = cand / dp.SCRIPT_NAME
    new = script.read_bytes() + b"\n# replaced after the session verified it\n"
    _rewrite(script, new)
    meta_p = cand / dp.META_NAME
    meta = json.loads(meta_p.read_text(encoding="utf-8"))
    meta["script_sha256"] = hashlib.sha256(new).hexdigest()
    _rewrite(meta_p, json.dumps(meta).encode("utf-8"))


def test_propose_refuses_a_table_swapped_together_with_its_meta(api, monkeypatch):
    _m, client, figs, _s = api
    sid = ready(client, monkeypatch, plot=PLOT)
    before = tree(figs)
    swap_table_and_meta(_cand())
    r = propose(client, sid)
    assert r.status_code == 409 and r.get_json()["code"] == "prepare_candidate_changed"
    assert tree(figs) == before and state_of(client, sid) == "ready"


@needs_worker
def test_commit_refuses_a_table_swapped_together_with_its_meta_and_writes_nothing(api, monkeypatch):
    _m, client, figs, _s = api
    sid, session, item = _proposed(client, monkeypatch)
    before = tree(figs)
    swap_table_and_meta(_cand())
    c = commit(client, session, item)
    assert c.status_code == 409 and c.get_json()["code"] == "prepare_candidate_changed"
    assert tree(figs) == before and state_of(client, sid) == "ready"


def test_standalone_adopt_refuses_a_table_swapped_together_with_its_meta(api, monkeypatch):
    _m, client, figs, _s = api
    sid = ready(client, monkeypatch)
    before = tree(figs)
    swap_table_and_meta(_cand())
    r = post(client, f"/api/ai/data-prepare/{sid}/adopt", {})
    assert r.status_code == 409 and r.get_json()["code"] == "prepare_candidate_changed"
    assert tree(figs) == before and state_of(client, sid) == "ready"


def test_standalone_adopt_refuses_a_script_swapped_together_with_its_meta(api, monkeypatch):
    _m, client, figs, _s = api
    sid = ready(client, monkeypatch)
    before = tree(figs)
    swap_script_and_meta(_cand())
    r = post(client, f"/api/ai/data-prepare/{sid}/adopt", {})
    assert r.status_code == 409 and r.get_json()["code"] == "prepare_candidate_changed"
    assert tree(figs) == before


def test_changed_report_numbers_in_meta_are_refused(api, monkeypatch):
    """来源证明里的行数取自 `meta.json`：只改这些数（字节不动）也不放行。"""
    _m, client, figs, _s = api
    sid = ready(client, monkeypatch)
    meta_p = _cand() / dp.META_NAME
    meta = json.loads(meta_p.read_text(encoding="utf-8"))
    meta["report"]["rows_in"] = int(meta["report"]["rows_in"]) + 1000
    _rewrite(meta_p, json.dumps(meta).encode("utf-8"))
    before = tree(figs)
    r = post(client, f"/api/ai/data-prepare/{sid}/adopt", {})
    assert r.status_code == 409 and r.get_json()["code"] == "prepare_candidate_changed"
    assert tree(figs) == before


def test_an_untouched_candidate_is_still_adopted(api, monkeypatch):
    _m, client, figs, _s = api
    sid = ready(client, monkeypatch)
    verified = ps.SESSIONS._by_id[sid].cand.checked["out_sha256"]
    raw = (_cand() / dp.OUT_NAME).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == verified
    r = post(client, f"/api/ai/data-prepare/{sid}/adopt", {})
    assert r.status_code == 200 and (figs / r.get_json()["table"]).read_bytes().endswith(raw)
