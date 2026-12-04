# ruff: noqa: F811, F401 - `api` 等是从别的测试文件导入的 fixture，用例参数同名
"""反馈包的两个可选附件：数据文件整份原样、整理会话的对话与脚本（ADR 0231 二期）。

判据的主语：**整份发送包的字节**（含内层 zip）与**用户原文件的字节与 mtime**。
哨兵（文件名、工作表名、路径）放进真实的出图尝试，勾选后备包，在每个条目里按字节找；默认一节（`detail-data-figure.json`）必须仍然干净。
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import random
import zipfile

import pytest

from support import linkkit
from tavotto.engine import (
    config,
    datafigattach as A,
    datafigfeedback as F,
    diagdetail,
    diagnostics,
    diagsend,
)
from test_ai_data_prepare import call, turn
from test_ai_data_prepare_api import (  # noqa: F401 - fixture
    _adapter_registration_is_cleaned,
    api,
    post,
    use_model,
)
from test_ai_data_prepare_figure import GOOD, propose as propose_prepared, ready as prepare_ready
from test_ai_data_prepare_session import Counting
from tests.test_ai_data_profile import make_xlsx

FILE = "ZZ_FILE_9K"
SHEET = "ZZ_SHEET_9K"
FOLDER = "ZZ_DIR_9K"
WORDS = "ZZ_WORDS_9K"


@pytest.fixture
def on(api, monkeypatch):
    """`ai.data_figure.feedback` 打开 + 诊断发送入口可用（测试进程默认硬关）。"""
    base = config.ai_settings
    monkeypatch.setattr(
        config,
        "ai_settings",
        lambda: {"data_figure": {**base()["data_figure"], "feedback": True}},
    )
    for name in (
        diagsend.ENV_ENABLE,
        diagsend.ENV_HARD_OFF,
        diagsend.ENV_ENDPOINT,
        diagsend.ENV_DEV_LOOPBACK,
    ):
        monkeypatch.delenv(name, raising=False)
    diagsend.reset_for_tests()
    F.reset_for_tests()
    A.reset_for_tests()
    yield api
    diagsend.reset_for_tests()
    F.reset_for_tests()
    A.reset_for_tests()


def _csv(figs, rel, header, rows):
    path = figs / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\n".join(",".join(map(str, r)) for r in [header, *rows]) + "\n", encoding="utf-8"
    )
    return path


def _rows(n=18, base=2.0):
    return [
        [g, round(base + gi * 1.5 + k * 0.3, 3)]
        for gi, g in enumerate("abc")
        for k in range(n // 3)
    ]


def _propose(client, folder="data", **body):
    return client.post(
        "/api/ai/data-figure/propose", json={"folder": folder, "render": "lazy", **body}
    )


def _prepare(client, ctx=None, options=(), key="data_context"):
    """备一份发送包；返回 (响应 json, 展平的条目 {名: 字节}，内层 zip 的成员以「外层!内层」命名)。"""
    q = f"?options={','.join(options)}" if options else ""
    body = {} if ctx is None else {key: ctx}
    r = client.post(f"/api/diagnostics/send/prepare{q}", json=body)
    assert r.status_code == 200, r.get_json()
    out = r.get_json()
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/api/diagnostics/send/{out['id']}/bundle").data))
    flat: dict[str, bytes] = {}
    for n in z.namelist():
        raw = z.read(n)
        flat[n] = raw
        if n.endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(raw)) as inner:
                for m in inner.namelist():
                    flat[f"{n}!{m}"] = inner.read(m)
    return out, flat


def _find(flat, needle):
    return [n for n, raw in flat.items() if needle.encode() in raw]


def _table_ctx(name, folder="data", sheet=None):
    return {"folder": folder, "table": name, **({"sheet": sheet} if sheet else {})}


def _seeded(client, figs, name=f"{FILE}.csv"):
    path = _csv(figs, f"data/{name}", ["group", "value_mV"], _rows())
    r = _propose(client, table=name)
    assert r.status_code == 200 and r.get_json()["kind"] == "candidates", r.get_json()
    return path


# --------------------------------------------------------------------------- 勾选才附、默认不附
def test_unticked_attaches_nothing_but_the_option_is_offered(on):
    _m, client, figs, _s = on
    _seeded(client, figs)
    out, flat = _prepare(client, _table_ctx(f"{FILE}.csv"))
    assert out["attach"] == {"data_files": "ok", "prepare_log": False}
    assert "optional-data.zip" not in flat and "optional-prepare-log.zip" not in flat
    assert out["options"]["data_files"] is False and out["options"]["prepare_log"] is False


def test_ticked_attaches_the_file_byte_for_byte_with_a_neutral_name(on):
    _m, client, figs, _s = on
    src = _seeded(client, figs)
    raw = src.read_bytes()
    out, flat = _prepare(client, _table_ctx(f"{FILE}.csv"), ["data_files"])
    assert out["options"]["data_files"] is True
    assert flat["optional-data.zip!table-1.csv"] == raw
    index = json.loads(flat["optional-data.zip!index.json"])
    (row,) = index["files"]
    assert row == {
        "file": "table-1.csv",
        "bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "file_kind": "csv",
    }


def test_nothing_in_the_bundle_names_the_original_file_or_path_and_the_default_section_stays_clean(
    on,
):
    _m, client, figs, _s = on
    src = _seeded(client, figs, name=f"{FILE}.csv")
    sha = hashlib.sha256(src.read_bytes()).hexdigest()
    _out, flat = _prepare(client, _table_ctx(f"{FILE}.csv"), ["data_files"])
    for needle in (FILE, str(figs), str(figs.parent), "data/" + FILE):
        assert _find(flat, needle) == [], f"{needle!r} 出现在 {_find(flat, needle)}"
    # 哈希只在容器的清单里；默认一节与别处都没有（金丝雀：登记的来源绝不漏进 detail-data-figure.json）
    assert _find(flat, sha) == ["optional-data.zip!index.json"]
    assert "detail-data-figure.json" in flat
    default = flat["detail-data-figure.json"].decode()
    for needle in (FILE, sha, "table-1", "sha256", "/data/"):
        assert needle not in default


def test_the_sheet_name_of_a_workbook_never_leaves_either(on):
    """xlsx：整本工作簿原样附上；工作表名只在工作簿自己里面（那是用户的数据），清单与包的其余部分都没有。"""
    _m, client, figs, _s = on
    book = figs / "data" / f"{FILE}.xlsx"
    make_xlsx(book, {SHEET: [["group", "value_mV"], *_rows()]})
    r = _propose(client, table=f"{FILE}.xlsx", sheet=SHEET)
    assert r.get_json()["kind"] == "candidates", r.get_json()
    raw = book.read_bytes()
    out, flat = _prepare(client, _table_ctx(f"{FILE}.xlsx", sheet=SHEET), ["data_files"])
    assert out["attach"]["data_files"] == "ok", (
        "xlsx 的读表 sha256 必须等于打包时重算的（否则选项永远不出现）"
    )
    assert flat["optional-data.zip!table-1.xlsx"] == raw
    outside = {n for n in _find(flat, SHEET) if n != "optional-data.zip"}
    assert outside == set(), (
        outside
    )  # 工作簿是压缩包，哨兵只可能在内层 zip 的压缩流里，不在任何明文条目
    assert json.loads(flat["optional-data.zip!index.json"])["files"][0]["file_kind"] == "xlsx"
    assert _find(flat, FILE) == []


def test_select_all_style_extras_do_not_pull_the_attachments_in(on):
    """老的三项全开，也不带这两项：它们只认字面 true 的 `options` 名字。"""
    _m, client, figs, _s = on
    _seeded(client, figs)
    out, flat = _prepare(
        client, _table_ctx(f"{FILE}.csv"), ["source", "crash_reports", "corrupt_sessions"]
    )
    assert "optional-data.zip" not in flat and out["options"]["data_files"] is False


def test_the_engine_only_accepts_a_literal_true_in_the_request_body():
    for v in (1, "true", "yes", [1], {"a": 1}, None, 0):
        o = diagdetail.parse_options({"data_files": v, "prepare_log": v})
        assert o.data_files is False and o.prepare_log is False
    o = diagdetail.parse_options({"data_files": True, "prepare_log": True})
    assert o.data_files is True and o.prepare_log is True


# --------------------------------------------------------------------------- 开关与上下文
def test_without_a_table_context_the_ticked_option_attaches_nothing_and_there_is_no_attach_block(
    on,
):
    _m, client, figs, _s = on
    _seeded(client, figs)
    out, flat = _prepare(client, None, ["data_files", "prepare_log"])
    assert "attach" not in out
    assert "optional-data.zip" not in flat and "optional-prepare-log.zip" not in flat
    assert out["options"]["data_files"] is False


@pytest.mark.parametrize(
    "ctx",
    [
        {"table": "nonexistent.csv", "folder": "data"},
        {"table": f"{FILE}.csv"},  # 缺 folder：不是出备选那一次的参数，签名对不上
        {"table": f"{FILE}.csv", "folder": "data", "extra": 1},
        {"table": f"{FILE}.csv", "tables": [], "folder": "data"},
        {"tables": [{"path": "a.csv"}], "folder": "data"},
        "data/x.csv",
        [],
        {"table": 7, "folder": "data"},
    ],
)
def test_a_context_that_does_not_match_a_recorded_attempt_attaches_nothing(on, ctx):
    _m, client, figs, _s = on
    _seeded(client, figs)
    out, flat = _prepare(client, ctx, ["data_files"])
    assert out["attach"]["data_files"] == "none"
    assert "optional-data.zip" not in flat


def test_switch_off_nothing_is_recorded_offered_or_collected(on, monkeypatch):
    _m, client, figs, _s = on
    monkeypatch.setattr(
        config, "ai_settings", lambda: {"data_figure": {"enabled": True, "feedback": False}}
    )
    _seeded(client, figs)
    assert A._REG == {} or len(A._REG) == 0
    out, flat = _prepare(client, _table_ctx(f"{FILE}.csv"), ["data_files", "prepare_log"])
    assert out["attach"] == {"data_files": "none", "prepare_log": False}
    assert "optional-data.zip" not in flat and "optional-prepare-log.zip" not in flat


def test_switch_turned_off_after_recording_still_collects_nothing(on, monkeypatch):
    _m, client, figs, _s = on
    _seeded(client, figs)
    monkeypatch.setattr(
        config, "ai_settings", lambda: {"data_figure": {"enabled": True, "feedback": False}}
    )
    out, flat = _prepare(client, _table_ctx(f"{FILE}.csv"), ["data_files"])
    assert out["attach"]["data_files"] == "none" and "optional-data.zip" not in flat


def test_only_the_table_being_reported_goes_not_the_others_in_memory(on):
    _m, client, figs, _s = on
    a = _csv(figs, "data/a_table.csv", ["group", "value_mV"], _rows(base=2))
    b = _csv(figs, "data/b_table.csv", ["group", "value_mV"], _rows(base=7))
    assert _propose(client, table="a_table.csv").get_json()["kind"] == "candidates"
    assert _propose(client, table="b_table.csv").get_json()["kind"] == "candidates"
    _out, flat = _prepare(client, _table_ctx("a_table.csv"), ["data_files"])
    got = [n for n in flat if n.startswith("optional-data.zip!table-")]
    assert got == ["optional-data.zip!table-1.csv"]
    assert flat[got[0]] == a.read_bytes() and b.read_bytes() not in flat.values()


def test_an_export_bundle_never_has_the_attachments(on):
    _m, client, figs, _s = on
    _seeded(client, figs)
    z = zipfile.ZipFile(io.BytesIO(client.post("/api/diagnostics/bundle", json={}).data))
    assert not [n for n in z.namelist() if n.startswith("optional-")]


# --------------------------------------------------------------------------- 打包前重新核对
def _ok_after(client, figs, mutate):
    src = _seeded(client, figs)
    mutate(src)
    out, flat = _prepare(client, _table_ctx(f"{FILE}.csv"), ["data_files"])
    return out, flat


@pytest.mark.parametrize("target", ["outside", "inside"])
def test_a_symlinked_file_is_not_offered(on, tmp_path, target):
    """文件本身换成符号链接：指向项目外（越界）与指向项目内另一份同字节的文件（没越界，但「不跟随链接」）都不附。"""
    _m, client, figs, _s = on
    real = (tmp_path / "outside.csv") if target == "outside" else (figs / "data" / "real_copy.csv")

    def swap(src):
        real.write_bytes(src.read_bytes())
        src.unlink()
        linkkit.symlink_or_skip(real, src)  # 非管理员 Windows 建不了符号链接：只这一格跳过

    out, flat = _ok_after(client, figs, swap)
    assert out["attach"]["data_files"] == "none" and "optional-data.zip" not in flat


@pytest.mark.parametrize("target", ["outside", "inside"])
def test_a_symlinked_parent_directory_is_not_offered(on, tmp_path, target):
    """只有上级目录是链接（文件本身是普通文件）：指向项目外与指向项目内都不附。"""
    _m, client, figs, _s = on
    moved = (tmp_path / "elsewhere") if target == "outside" else (figs / "data_moved")

    def swap(src):
        data = src.parent
        data.rename(moved)
        linkkit.symlink_or_skip(moved, data, is_dir=True)  # 同上
        assert not src.is_symlink() and src.read_bytes()

    out, flat = _ok_after(client, figs, swap)
    assert out["attach"]["data_files"] == "none" and "optional-data.zip" not in flat


def test_a_file_swapped_for_other_bytes_of_the_same_size_is_not_offered(on):
    _m, client, figs, _s = on

    def swap(src):
        raw = src.read_bytes()
        src.write_bytes(raw.replace(b"a,", b"z,", 1))  # 同样的体积、不同的字节
        assert len(src.read_bytes()) == len(raw)

    out, flat = _ok_after(client, figs, swap)
    assert out["attach"]["data_files"] == "none" and "optional-data.zip" not in flat


def test_a_file_that_grew_or_vanished_is_not_offered(on):
    _m, client, figs, _s = on
    out, flat = _ok_after(client, figs, lambda p: p.write_bytes(p.read_bytes() + b"x,1\n"))
    assert out["attach"]["data_files"] == "none"
    A.reset_for_tests()
    out, flat = _ok_after(client, figs, lambda p: p.unlink())
    assert out["attach"]["data_files"] == "none" and "optional-data.zip" not in flat


def test_a_registration_pointing_outside_the_project_is_not_offered(on, tmp_path):
    _m, client, figs, _s = on
    outside = tmp_path / "out.csv"
    outside.write_bytes(b"a,b\n1,2\n")
    sig = A.request_sig("data", "x.csv", None, None, None)
    project = str(figs.resolve())
    for rel in ("../out.csv", str(outside), "data/../../out.csv"):
        A.register(project, sig, [(rel, hashlib.sha256(outside.read_bytes()).hexdigest(), 8)])
        out, flat = _prepare(client, _table_ctx("x.csv"), ["data_files"])
        assert out["attach"]["data_files"] == "none", rel
        assert "optional-data.zip" not in flat


def test_over_the_size_cap_the_option_is_unselectable_and_the_file_is_never_hashed(on, monkeypatch):
    _m, client, figs, _s = on
    big = figs / "data" / "big.csv"
    with open(big, "wb") as fh:
        fh.truncate(A.MAX_DATA_BYTES + 1)  # 稀疏文件：不真写 32 MiB
    sig = A.request_sig("data", "big.csv", None, None, None)
    A.register(str(figs.resolve()), sig, [("data/big.csv", "0" * 64, A.MAX_DATA_BYTES + 1)])

    def boom(*_a, **_k):
        raise AssertionError("超限的文件不许被读 / 哈希")

    import tavotto.engine.ai_data_prepare_figure as figure

    monkeypatch.setattr(figure, "_read_regular_nofollow", boom)
    out, flat = _prepare(client, _table_ctx("big.csv"), ["data_files"])
    assert out["attach"]["data_files"] == "too_large"
    assert "optional-data.zip" not in flat and out["options"]["data_files"] is False


def test_exactly_at_the_cap_is_selectable_and_a_cap_patch_makes_a_small_file_too_large(
    on, monkeypatch
):
    _m, client, figs, _s = on
    src = _seeded(client, figs)
    size = len(src.read_bytes())
    monkeypatch.setattr(A, "MAX_DATA_BYTES", size)
    out, _flat = _prepare(client, _table_ctx(f"{FILE}.csv"))
    assert out["attach"]["data_files"] == "ok"
    monkeypatch.setattr(A, "MAX_DATA_BYTES", size - 1)
    out, flat = _prepare(client, _table_ctx(f"{FILE}.csv"), ["data_files"])
    assert out["attach"]["data_files"] == "too_large" and "optional-data.zip" not in flat


def test_the_cap_is_thirty_two_mebibytes():
    assert A.MAX_DATA_BYTES == 32 * 1024 * 1024
    assert diagdetail.SHARE["data_files"] >= A.MAX_DATA_BYTES  # 份额阶段不会把整份数据文件丢成半套


# --------------------------------------------------------------------------- 合画
def test_a_merged_plot_attaches_every_table_that_took_part(on):
    _m, client, figs, _s = on
    a = _csv(figs, "data/m_one.csv", ["group", "value_mV"], _rows(base=2))
    b = _csv(figs, "data/m_two.csv", ["group", "value_mV"], _rows(base=5))
    tables = [{"path": "m_one.csv"}, {"path": "m_two.csv"}]
    r = _propose(client, tables=tables)
    assert r.get_json()["kind"] == "candidates", r.get_json()
    out, flat = _prepare(client, {"folder": "data", "tables": tables}, ["data_files"])
    assert out["attach"]["data_files"] == "ok"
    assert flat["optional-data.zip!table-1.csv"] == a.read_bytes()
    assert flat["optional-data.zip!table-2.csv"] == b.read_bytes()
    names = {n for n in flat if n.startswith("optional-data.zip!")}
    assert names == {
        "optional-data.zip!index.json",
        "optional-data.zip!table-1.csv",
        "optional-data.zip!table-2.csv",
    }
    assert _find(flat, "m_one") == [] and _find(flat, "m_two") == []


def test_a_merged_plot_with_one_changed_member_offers_nothing_not_half(on):
    _m, client, figs, _s = on
    _csv(figs, "data/m_one.csv", ["group", "value_mV"], _rows(base=2))
    b = _csv(figs, "data/m_two.csv", ["group", "value_mV"], _rows(base=5))
    tables = [{"path": "m_one.csv"}, {"path": "m_two.csv"}]
    assert _propose(client, tables=tables).get_json()["kind"] == "candidates"
    b.write_bytes(b.read_bytes() + b"a,9\n")
    out, flat = _prepare(client, {"folder": "data", "tables": tables}, ["data_files"])
    assert out["attach"]["data_files"] == "none" and "optional-data.zip" not in flat


def test_merged_over_the_cap_in_total_is_unselectable(on, monkeypatch):
    _m, client, figs, _s = on
    a = _csv(figs, "data/m_one.csv", ["group", "value_mV"], _rows(base=2))
    b = _csv(figs, "data/m_two.csv", ["group", "value_mV"], _rows(base=5))
    tables = [{"path": "m_one.csv"}, {"path": "m_two.csv"}]
    assert _propose(client, tables=tables).get_json()["kind"] == "candidates"
    total = len(a.read_bytes()) + len(b.read_bytes())
    monkeypatch.setattr(A, "MAX_DATA_BYTES", total - 1)
    out, flat = _prepare(client, {"folder": "data", "tables": tables}, ["data_files"])
    assert out["attach"]["data_files"] == "too_large" and "optional-data.zip" not in flat


# --------------------------------------------------------------------------- 整理会话：原始来源与对话 / 脚本
def test_a_prepared_table_attaches_the_original_source_not_the_prepared_table(on, monkeypatch):
    _m, client, figs, _s = on
    sid = prepare_ready(client, monkeypatch)
    assert propose_prepared(client, sid).status_code == 200
    source = figs / "data" / "run1.log"
    raw = source.read_bytes()
    ctx = {"folder": "data", "prepared": sid}
    out, flat = _prepare(client, ctx, ["data_files", "prepare_log"])
    assert out["attach"] == {"data_files": "ok", "prepare_log": True}
    # 原始来源（后缀不在已知闭集内 → .bin），整理出的表不单独附
    assert flat["optional-data.zip!table-1.bin"] == raw
    assert not [n for n in flat if n.startswith("optional-data.zip!table-2")]
    assert _find(flat, "run1") == []
    log = {n: raw for n, raw in flat.items() if n.startswith("optional-prepare-log.zip!")}
    assert "optional-prepare-log.zip!conversation.json" in log
    assert "optional-prepare-log.zip!prepare-script.txt" in log
    talk = json.loads(log["optional-prepare-log.zip!conversation.json"])
    assert talk["items"], "对话记录应当有内容（至少一轮的结局）"


def test_the_conversation_and_script_go_through_the_scrubber(on, monkeypatch):
    _m, client, figs, _s = on
    home = os.path.expanduser("~")
    code = GOOD + f"\n# {home}/secret_dir token=ZZ_TOKEN_9K\n"
    sid = prepare_ready(client, monkeypatch, code=code)
    assert propose_prepared(client, sid).status_code == 200
    _out, flat = _prepare(client, {"folder": "data", "prepared": sid}, ["prepare_log"])
    script = flat["optional-prepare-log.zip!prepare-script.txt"].decode()
    assert home not in script and "ZZ_TOKEN_9K" not in script and "~" in script


def test_prepare_log_is_not_offered_without_a_live_session(on, monkeypatch):
    _m, client, figs, _s = on
    _seeded(client, figs)
    out, flat = _prepare(client, _table_ctx(f"{FILE}.csv"), ["prepare_log"])
    assert out["attach"]["prepare_log"] is False and "optional-prepare-log.zip" not in flat
    # 整理会话被丢弃后（内存里没有了）：也不再出现
    sid = prepare_ready(client, monkeypatch)
    assert propose_prepared(client, sid).status_code == 200
    ctx = {"folder": "data", "prepared": sid}
    out, _flat = _prepare(client, ctx)
    assert out["attach"]["prepare_log"] is True
    from tavotto.engine import ai_data_prepare_session as ps

    ps.SESSIONS.reset_for_tests()
    out, flat = _prepare(client, ctx, ["prepare_log"])
    assert out["attach"]["prepare_log"] is False and "optional-prepare-log.zip" not in flat


# --------------------------------------------------------------------------- 用户的文件一个字节都不动
def test_the_users_files_are_untouched_bytes_and_mtime(on):
    _m, client, figs, _s = on
    src = _seeded(client, figs)
    before = (src.read_bytes(), src.lstat().st_mtime_ns, src.lstat().st_ino)
    tree = sorted(p.relative_to(figs).as_posix() for p in figs.rglob("*"))
    _prepare(client, _table_ctx(f"{FILE}.csv"), ["data_files"])
    after = (src.read_bytes(), src.lstat().st_mtime_ns, src.lstat().st_ino)
    assert before == after
    assert tree == sorted(p.relative_to(figs).as_posix() for p in figs.rglob("*")), (
        "不往项目里复制 / 新建任何东西"
    )


# --------------------------------------------------------------------------- 条目名与数量、整份取舍
def test_every_entry_name_and_the_count_pass_the_server_zip_rules(on):
    _m, client, figs, _s = on
    _seeded(client, figs)
    out, _flat = _prepare(
        client,
        _table_ctx(f"{FILE}.csv"),
        ["source", "crash_reports", "corrupt_sessions", "prepare_log", "data_files"],
    )
    data = client.get(f"/api/diagnostics/send/{out['id']}/bundle").data
    assert diagsend.zip_problem(data) is None  # 服务端同一组判据：条目数、名字、压缩比、总量
    names = zipfile.ZipFile(io.BytesIO(data)).namelist()
    assert len(names) <= diagsend.ZIP_RULES["max_entries"]
    assert all(diagsend.ZIP_RULES["name"].fullmatch(n) for n in names)
    assert "optional-data.zip" in names
    assert {diagsend.kind_of(n) for n in names if n.startswith("optional-")} >= {
        "detail_data_files"
    }


def test_registered_names_and_priorities():
    assert diagsend.ENTRY_KINDS["optional-data.zip"] == "detail_data_files"
    assert diagsend.ENTRY_KINDS["optional-prepare-log.zip"] == "detail_prepare_log"
    assert diagdetail.CONTAINERS["data_files"] == "optional-data.zip"
    assert diagdetail.CONTAINERS["prepare_log"] == "optional-prepare-log.zip"
    assert diagdetail.PRIORITY["data_files"] == max(diagdetail.PRIORITY.values())
    assert diagdetail.OPTION_KEYS[-2:] == ("prepare_log", "data_files")
    assert diagdetail.OPTION_KINDS["data_files"] == "data_files"
    assert set(diagdetail.OPTION_KEYS) == set(diagdetail.OPTION_KINDS)
    assert diagnostics.BUNDLE_SCHEMA_VERSION == 21
    assert A._neutral_name(1, "a/secret.name.lammpstrj") == "table-1.bin"
    assert A._neutral_name(2, "x/Y.CSV") == "table-2.csv"
    assert A._neutral_name(3, "noext") == "table-3.bin"


def test_over_budget_the_data_files_go_as_a_whole_never_half(on, monkeypatch):
    _m, client, figs, _s = on
    rng = random.Random(7)  # 随机浮点：压不动，体积稳定

    def rows():
        return [["g%d" % (i % 3), round(rng.random() * 1000, 6)] for i in range(40000)]

    _csv(figs, "data/m_one.csv", ["group", "value_mV"], rows())
    _csv(figs, "data/m_two.csv", ["group", "value_mV"], rows())
    tables = [{"path": "m_one.csv"}, {"path": "m_two.csv"}]
    assert _propose(client, tables=tables).get_json()["kind"] == "candidates"
    ctx = {"folder": "data", "tables": tables}
    base_out, _ = _prepare(client, ctx)
    full, flat = _prepare(client, ctx, ["data_files"])
    assert full["options"]["data_files"] is True
    data_size = len(flat["optional-data.zip"])
    assert data_size > 400_000
    # 预算只够放下其中一份：不许留半份（一份 table-1 而没有 table-2）
    monkeypatch.setattr(
        diagsend, "MAX_BYTES", base_out["size"] + diagdetail.FIT_SLACK + data_size // 2
    )
    cut, flat = _prepare(client, ctx, ["data_files"])
    assert cut["too_large"] is False
    assert "optional-data.zip" not in flat and cut["options"]["data_files"] is False
    # 被整份移除的只有数据文件（别的类别本来就有的截短记录不算）
    newly = [c for c in cut["truncated"] if c not in base_out["truncated"]]
    assert [c["kind"] for c in newly] == ["data_files"] and newly[0]["kept_bytes"] == 0
    assert not [n for n in flat if "table-" in n]


def test_a_collector_failure_leaves_no_data_container(on, monkeypatch):
    _m, client, figs, _s = on
    _seeded(client, figs)

    def boom(*_a, **_k):
        raise RuntimeError(f"cannot read {figs}/data/{FILE}.csv")

    monkeypatch.setattr(diagdetail, "collect_data_files", boom)
    out, flat = _prepare(client, _table_ctx(f"{FILE}.csv"), ["data_files"])
    assert "optional-data.zip" not in flat and out["options"]["data_files"] is False
    assert _find(flat, FILE) == []


def test_the_registry_is_bounded_in_memory_only_and_keyed_not_listed(on):
    _m, client, figs, _s = on
    project = str(figs.resolve())
    for i in range(A.MAX_ENTRIES + 10):
        A.register(project, f"sig{i}", [(f"data/f{i}.csv", "0" * 64, 1)])
    assert len(A._REG) == A.MAX_ENTRIES
    # 默认一节的读取口读不到登记：`attempts_for` 里没有路径与哈希
    assert F.attempts_for(project) == []
