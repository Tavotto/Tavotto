"""从 #1883 保留的绑定行为回归；移除已被单一存储替代的格式命名空间。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tavotto.engine import atomicio, layoutsession as sessions

_NO_RECOVERY = object()


def _call(function, *args, **kwargs):
    return getattr(sessions, function)(*args, **kwargs)


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    directory = tmp_path / "data"
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(directory))
    monkeypatch.setattr(sessions, "_now_ms", lambda: 1000)
    return directory


def _axis(editor="editor_A", sequence=1):
    return {"editor_id": editor, "sequence": sequence}


def _revision(value):
    return atomicio.revision_of(value.encode())


def _bytes():
    return sessions.state_path().read_bytes(), sessions.backup_path().read_bytes()


def _read(project="/p", doc="d"):
    return _call("read_project_file", project, doc)


def _edit(axis, base_axis, base_revision):
    return {"axis": axis, "base_axis": base_axis, "base_revision": base_revision}


def _produce(path, body, edit, project="/p", doc="d", *, recovery=_NO_RECOVERY):
    # Real bytes and existing atomic writer. app owns the surrounding document lock.
    actual = atomicio.existing_revision(path)
    prepared = _call(
        "prepare_project_file_edit",
        doc,
        project,
        edit,
        actual_base_revision=actual,
        **({"recovery": recovery} if recovery is not _NO_RECOVERY else {}),
    )
    if prepared["state"] != "accepted":
        return prepared
    atomicio.write_bytes(path, body.encode())
    revision = atomicio.existing_revision(path)
    result = _call(
        "commit_slot",
        doc,
        project,
        revision,
        project_file_edit=edit,
        actual_base_revision=actual,
        **({"project_file_recovery": recovery} if recovery is not _NO_RECOVERY else {}),
    )
    return {**result, "state": result["project_file"]["state"]}


def _reserve(name="A", project="/p", doc="d", expected=None):
    current = _read(project, doc)
    result = _call(
        "reserve_project_file",
        project,
        doc,
        name=name,
        file=f"tavottofile/{name}.json",
        autosave_revision=current["edit"]["autosave_revision"],
        axis=current["edit"]["axis"],
        expected_binding_sequence=expected,
    )
    assert result["state"] == "reserved", result
    return result["ticket"]


def _bind(name="A", project="/p", doc="d", expected=None):
    ticket = _reserve(name, project, doc, expected)
    result = _call("commit_project_file", project, doc, ticket, revision=_revision(name))
    assert result["state"] == "bound"
    return result["binding"]


def test_two_editors_sequence5_are_a_fork_not_max5_and_explicit_rebase_is_required(tmp_path):
    path = tmp_path / "working.json"
    a5, b5 = _axis("editor_A", 5), _axis("editor_B", 5)
    assert _produce(path, "A5", _edit(a5, None, None))["project_file"]["state"] == "accepted"
    original = _bind()
    revision = atomicio.existing_revision(path)
    before = path.read_bytes(), _bytes()
    assert _produce(path, "B5", _edit(b5, None, revision))["state"] == "superseded"
    assert (path.read_bytes(), _bytes()) == before
    assert (
        _produce(path, "B5 explicitly chosen", _edit(b5, a5, revision))["project_file"]["state"]
        == "accepted"
    )
    current = _read()
    assert current["edit"]["axis"] == b5
    assert current["binding"]["dirty"] is True
    assert current["binding"]["revision"] == original["revision"]


def test_edit_during_named_save_keeps_new_target_dirty(tmp_path):
    path = tmp_path / "working.json"
    t1, t2 = _axis(sequence=1), _axis(sequence=2)
    _produce(path, "body1", _edit(t1, None, None))
    ticket = _reserve()
    _produce(path, "body2", _edit(t2, t1, atomicio.existing_revision(path)))
    result = sessions.commit_project_file("/p", "d", ticket, revision=_revision("named body1"))
    assert result["binding"]["dirty"] is True
    assert result["edit"]["axis"] == t2


def test_external_autosave_drift_returns_unconfirmed_before_overwriting_body(tmp_path):
    path = tmp_path / "working.json"
    t1, t2 = _axis(sequence=1), _axis(sequence=2)
    _produce(path, "body1", _edit(t1, None, None))
    original = _bind()
    path.write_bytes(b"external AS body")
    actual = atomicio.existing_revision(path)
    before = path.read_bytes(), _bytes()
    assert (
        _produce(path, "user force request without valid lineage", _edit(t2, t1, actual))["state"]
        == "unconfirmed"
    )
    assert (path.read_bytes(), _bytes()) == before
    assert _read()["binding"]["revision"] == original["revision"]
    observed = sessions.read_project_file("/p", "d", actual_autosave_revision=actual)
    assert observed["edit"]["known"] is False and observed["binding"]["dirty"] is True
    assert observed["binding"]["revision"] == original["revision"]
    assert _bytes() == before[1]


def test_legacy_client_write_marks_axis_unknown_and_dirty_without_retargeting(tmp_path):
    path = tmp_path / "working.json"
    t1 = _axis()
    _produce(path, "body1", _edit(t1, None, None))
    original = _bind()
    atomicio.write_bytes(path, b"old client body")
    result = sessions.commit_slot("d", "/p", atomicio.existing_revision(path))
    assert set(result) == {"owner", "promoted"}
    current = _read()
    assert not current["edit"]["known"] and current["binding"]["dirty"]
    assert current["binding"]["revision"] == original["revision"]
    before = _bytes()
    assert (
        sessions.reserve_project_file(
            "/p",
            "d",
            name="B",
            file="tavottofile/B.json",
            autosave_revision=atomicio.existing_revision(path),
            axis=t1,
            expected_binding_sequence=original["sequence"],
        )["state"]
        == "unconfirmed"
    )
    assert _bytes() == before


def test_clear_client_state_and_restart_inherits_axis_until_first_real_edit(tmp_path):
    path = tmp_path / "working.json"
    old = _axis("old_editor", 5)
    _produce(path, "body5", _edit(old, None, None))
    original = _bind()
    process = subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            "import json,sys;sys.path.insert(0,sys.argv[1]);"
            "from tavotto.engine import layoutsession as ls;"
            "print(json.dumps(ls.read_project_file('/p','d')))",
            str(Path(__file__).resolve().parents[1] / "src"),
        ],
        env=dict(os.environ),
        capture_output=True,
        timeout=15,
        check=False,
    )
    assert process.returncode == 0, process.stderr
    restored = json.loads(process.stdout)
    assert restored["edit"]["axis"] == old and restored["binding"] == original
    # New client first sends a derived autosave using the inherited identity.
    _produce(path, "derived after restart", _edit(old, old, atomicio.existing_revision(path)))
    assert not _read()["binding"]["dirty"]
    new = _axis("new_editor", 1)
    _produce(path, "first actual new edit", _edit(new, old, atomicio.existing_revision(path)))
    assert _read()["binding"]["dirty"] and _read()["edit"]["axis"] == new


def test_named_body_success_but_metadata_failure_is_independent_and_can_retry_receipt(
    tmp_path, monkeypatch
):
    original = _bind()
    ticket = _reserve("B", expected=original["sequence"])
    named = tmp_path / "B.json"
    atomicio.write_bytes(named, b"named B really saved")
    revision = atomicio.existing_revision(named)
    before = _bytes()
    real_write = atomicio.write_json
    with monkeypatch.context() as patch:

        def fail(target, *args, **kwargs):
            if target == sessions.state_path():
                raise OSError("binding metadata failed")
            return real_write(target, *args, **kwargs)

        patch.setattr(atomicio, "write_json", fail)
        with pytest.raises(OSError):
            sessions.commit_project_file("/p", "d", ticket, revision=revision)
    assert named.read_bytes() == b"named B really saved"
    assert _bytes() == before and _read()["binding"] == original
    server_ticket = sessions.pending_project_file(
        "/p", "d", ticket["sequence"], name="B", file="tavottofile/B.json"
    )["ticket"]
    result = sessions.commit_project_file("/p", "d", server_ticket, revision=revision)
    assert result["binding"]["name"] == "B" and result["binding"]["revision"] == revision


def test_cancel_intent_late_A_cannot_cancel_B_or_revive_after_B_cancelled():
    a = _reserve("A")
    b = _reserve("B")
    before = _bytes()
    assert sessions.cancel_project_file_intent("/p", "d", a["sequence"])["state"] == "superseded"
    assert _bytes() == before
    assert (
        sessions.pending_project_file(
            "/p", "d", b["sequence"], name="B", file="tavottofile/B.json"
        )["ticket"]
        == b
    )
    assert sessions.cancel_project_file_intent("/p", "d", b["sequence"])["state"] == "cancelled"
    before = _bytes()
    assert (
        sessions.commit_project_file("/p", "d", a, revision=_revision("A"))["state"] == "superseded"
    )
    assert sessions.cancel_project_file_intent("/p", "d", a["sequence"])["state"] == "superseded"
    assert _bytes() == before
    c = _reserve("C")
    assert c["sequence"] == b["sequence"] + 1


def _recovery(path, *, project="/p", doc="d"):
    actual = atomicio.existing_revision(path)
    return {
        "revision": actual,
        "expected": _call("read_project_file", project, doc, actual_autosave_revision=actual),
    }


@pytest.mark.parametrize("change", ["reserve", "named_ABA", "axis", "owner"])
def test_recovery_full_observed_view_CAS_rejects_metadata_change_before_body(tmp_path, change):
    path = tmp_path / "working.json"
    _produce(path, "A1", _edit(_axis(), None, None))
    original = _bind()
    proof = _recovery(path)
    if change == "reserve":
        _reserve("B", expected=original["sequence"])
    elif change == "named_ABA":
        b = _bind("B", expected=original["sequence"])
        _bind("A", expected=b["sequence"])
    elif change == "axis":
        edit = _edit(_axis("peer"), _axis(), atomicio.existing_revision(path))
        _produce(path, "A1", edit)  # Same body/revision, different actual user axis.
    else:
        sessions.record_owner("d", "/another", atomicio.existing_revision(path))
    before = path.read_bytes(), _bytes()
    outcome = _produce(
        path,
        "old selected body",
        _edit(_axis("recovery"), None, atomicio.existing_revision(path)),
        recovery=proof,
    )
    assert outcome["state"] == "unconfirmed"
    assert (path.read_bytes(), _bytes()) == before


def test_recovery_repairs_metadata_left_behind_by_a_body_write_whose_commit_slot_failed(tmp_path):
    """前端 `prepare` 对 `known:false` 放行写盘方核验的修订（Codex P1，#2450）的后端依据。

    槽位字节写成 R2 但元信息停在 R1（`commit_slot` 没落下）：元信息读到 R1 + known:false。恢复 CAS 用
    **槽位实际字节**的 revision（R2）核 `base_revision` 与 `expected`，对得上才接纳并把元信息推进到 R2；
    对不上（证据说的不是实际字节）一律 `unconfirmed`，正文与元信息零改动。
    """
    path = tmp_path / "working.json"
    _produce(path, "R1", _edit(_axis(), None, None))
    r1 = atomicio.existing_revision(path)
    atomicio.write_bytes(path, b"R2")  # 正文写成，commit_slot 没跑
    r2 = atomicio.existing_revision(path)
    assert r1 != r2
    stale = _call("read_project_file", "/p", "d", actual_autosave_revision=r2)
    assert stale["edit"]["autosave_revision"] == r1 and stale["edit"]["known"] is False
    # 证据声称的修订不是槽位实际字节：拒绝
    before = path.read_bytes(), _bytes()
    forged = {"revision": r1, "expected": stale}
    assert _produce(path, "R3", _edit(_axis("rec"), None, r2), recovery=forged)["state"] == (
        "unconfirmed"
    )
    assert (path.read_bytes(), _bytes()) == before
    # 写盘方核验过的 R2 + 对得上的视图：接纳并修好元信息
    proof = {"revision": r2, "expected": stale}
    outcome = _produce(path, "R3", _edit(_axis("rec"), None, r2), recovery=proof)
    assert outcome["state"] == "accepted"
    assert _read()["edit"]["autosave_revision"] == atomicio.existing_revision(path)
    assert _read()["edit"]["known"] is True


def test_recovery_after_failed_commit_slot_needs_an_axis_distinct_from_the_held_one(tmp_path):
    """前端恢复分支必须换一根新轴（#2450 复核）的后端依据。

    已保存过用户编辑（服务端持有轴 A），之后一次没有新编辑的 PUT 写成 R2 而 `commit_slot` 失败。
    恢复 CAS 若仍带着 A，后端判 `incoming == row["axis"]` 回 `superseded`（HTTP 409 stale_write），
    正文与元信息零改动；带一根新轴才被接纳。
    """
    path = tmp_path / "working.json"
    held = _axis("editor_A", 1)
    _produce(path, "R1", _edit(held, None, None))
    atomicio.write_bytes(path, b"R2")  # 正文写成，commit_slot 没跑
    r2 = atomicio.existing_revision(path)
    stale = _call("read_project_file", "/p", "d", actual_autosave_revision=r2)
    assert stale["edit"]["known"] is False and stale["edit"]["axis"] == held
    proof = {"revision": r2, "expected": stale}
    before = path.read_bytes(), _bytes()
    assert _produce(path, "R3", _edit(held, None, r2), recovery=proof)["state"] == "superseded"
    assert (path.read_bytes(), _bytes()) == before
    fresh = _axis("editor_recovery", 1)
    assert _produce(path, "R3", _edit(fresh, None, r2), recovery=proof)["state"] == "accepted"
    assert _read()["edit"]["axis"] == fresh and _read()["edit"]["known"] is True


@pytest.mark.parametrize(
    "field,value",
    [
        ("version", True),
        ("version", 1.0),
        ("intent_sequence", True),
        ("edit.known", 1),
        ("binding.dirty", 0),
        ("extra", "future"),
    ],
)
def test_recovery_expected_view_uses_strict_JSON_types_and_closed_actual_view(
    tmp_path, field, value
):
    path = tmp_path / "working.json"
    _produce(path, "A1", _edit(_axis(), None, None))
    _bind()
    proof = _recovery(path)
    parent = proof["expected"]
    keys = field.split(".")
    for key in keys[:-1]:
        parent = parent[key]
    parent[keys[-1]] = value
    before = path.read_bytes(), _bytes()
    response = _produce(
        path,
        "must stay unwritten",
        _edit(_axis("recovery"), None, proof["revision"]),
        recovery=proof,
    )
    assert response["state"] == "unconfirmed"
    assert (path.read_bytes(), _bytes()) == before


@pytest.mark.parametrize("incoming", [None, _axis(), _axis("peer")])
def test_recovery_requires_new_branch_distinct_from_current_and_named_synced_axis(
    tmp_path, incoming
):
    path = tmp_path / "working.json"
    _produce(path, "A1", _edit(_axis(), None, None))
    _bind()
    _produce(path, "B1", _edit(_axis("peer"), _axis(), atomicio.existing_revision(path)))
    proof = _recovery(path)
    before = path.read_bytes(), _bytes()
    response = _produce(
        path, "must stay unwritten", _edit(incoming, None, proof["revision"]), recovery=proof
    )
    assert response["state"] == "superseded"
    assert (path.read_bytes(), _bytes()) == before


def test_rejected_edit_axis_still_records_slot_ownership(tmp_path):
    """编辑轴没被采纳 ≠ 正文不属于这个项目：归属与归属对应的 revision 仍要记。

    以前 `commit_slot` 在 `_prepare_project_file_edit` 非 `accepted` 时整段 return，
    于是正文写成了、`project_file` 视图仍是 superseded，`binding_view` 就是 None，
    `commit_project_layout` 根本不会被调用——项目的 target 永远停在旧版，下一次保存
    带着旧基线撞自己刚写下的那份（2026-12-01 CI：agent-merge 196/238）。

    判据的主语：槽位属于哪个项目是 ownership 的事，与「这次编辑轴能不能采纳」是两个
    问题；一次被拒的轴不该让这份槽位变成无主。**起点必须没有归属**，否则量到的是
    上一笔写下的记录，不是这次被拒的写入留下的。
    """
    path = tmp_path / "working.json"
    atomicio.write_bytes(path, b"A1")
    revision = atomicio.existing_revision(path)
    assert sessions.owners() == {}
    # 客户端拿着一份**过时的** base_revision 来写：轴不被采纳
    result = _call(
        "commit_slot",
        "d",
        "/p",
        revision,
        project_file_edit=_edit(_axis(sequence=9), _axis(), _revision("stale-base")),
        actual_base_revision=revision,
    )
    assert result["project_file"]["state"] in {"superseded", "unconfirmed"}
    # 归属照记：正文是落进 /p 的，这份槽位下次仍属于 /p
    assert sessions.owners()["d"] == "/p"
    assert _read("/p", "d")["edit"]["autosave_revision"] == revision
