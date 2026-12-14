"""POST /api/data/import（ADR 0178 修订 2026-12-14）：助手输入框拖入项目外的数据文件，后端复制进 `data/` 的那一半。

守的不变式：按内容判数据（不认后缀）、不是数据一个字节都不留、同名不覆盖（`名 (2).ext`）、同名同内容复用、
超限有明确 code、只写 `data/` 且客户端不能指定目录、落盘后没有临时文件、整条链路不经过任何模型 / 脚本。
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest

from tavotto import app as m
from tavotto.engine import assetimport, dataimport, pool, project_watch

CSV = b"day,od600,strain\n0,0.05,WT\n1,0.10,WT\n2,0.21,WT\n3,0.40,WT\n4,0.83,WT\n"
TSV = CSV.replace(b",", b"\t")


def _xlsx(tmp_path: Path) -> bytes:
    from test_ai_data_profile import make_xlsx  # 手写 OOXML 的夹具构造器（不依赖 openpyxl）

    path = tmp_path / "book.xlsx"
    make_xlsx(path, {"S1": [["a", "b"], *([i, i * 2.5] for i in range(6))]})
    return path.read_bytes()


@pytest.fixture
def project(tmp_path, monkeypatch):
    m.reset_projects()
    root = tmp_path / "project"
    root.mkdir()
    m.open_project(str(root))
    # 数据不经过任何模型 / 脚本：碰到 worker 池就是违反「只做本地复制」
    monkeypatch.setattr(pool, "get", lambda *a, **k: pytest.fail("data import executed a script"))
    yield m.app.test_client(), root
    m.reset_projects()
    project_watch.stop()


def _post(client, data: bytes, name: str | None = "growth.csv"):
    kw = {"query_string": {"name": name}} if name is not None else {}
    return client.post("/api/data/import", data=data, content_type="application/octet-stream", **kw)


def _data_files(root: Path) -> list[str]:
    d = root / "data"
    return sorted(p.name for p in d.iterdir()) if d.is_dir() else []


# ---------------------------------------------------------------- 识别为数据


def test_csv_is_copied_into_data_dir_and_listed_by_the_data_files_endpoint(project):
    client, root = project
    resp = _post(client, CSV, "growth.csv")
    assert resp.status_code == 201, resp.json
    assert resp.json["path"] == "data/growth.csv"
    assert resp.json["reused"] is False and resp.json["renamed"] is False
    assert (root / "data" / "growth.csv").read_bytes() == CSV
    assert _data_files(root) == ["growth.csv"]  # 没有留下临时文件
    assert not [p for p in root.iterdir() if p.name.startswith(".tavotto-import")]
    # 数据页 / 助手的 `@` 清单认得它：与 `/api/ai/data-files` 同一种路径写法
    listed = client.get("/api/ai/data-files?formats=all")
    assert listed.status_code in (200, 404)
    if listed.status_code == 200:
        assert "data/growth.csv" in [f["path"] for f in listed.json["files"]]


@pytest.mark.parametrize(
    ("data", "name", "expect"),
    [
        (CSV, "growth", "growth.csv"),  # 没有后缀：按内容定扩展名
        (TSV, "growth.csv", "growth.tsv"),  # 后缀说是 csv、内容是制表符：以内容为准
        (TSV, "growth.tab", "growth.tab"),  # 同类的别写法后缀沿用
        (CSV, "growth.py", "growth.csv"),  # 不是数据的后缀不沿用
        (None, "book.txt", "book.xlsx"),  # 工作簿按内容存成 .xlsx
    ],
)
def test_kind_and_extension_come_from_content(project, tmp_path, data, name, expect):
    client, root = project
    resp = _post(client, _xlsx(tmp_path) if data is None else data, name)
    assert resp.status_code == 201, resp.json
    assert resp.json["file"] == expect


@pytest.mark.parametrize("name", ["records.jsonl", "records.ndjson"])
def test_json_lines_table_is_accepted_by_suffix_and_content(project, name):
    client, root = project
    rows = b"".join(b'{"day": %d, "od": %.2f}\n' % (i, i * 0.5) for i in range(6))
    resp = _post(client, rows, name)
    assert resp.status_code == 201, resp.json
    assert resp.json["file"] == name
    assert (root / "data" / name).read_bytes() == rows


def test_path_traversal_in_name_cannot_choose_the_directory(project):
    client, root = project
    resp = _post(client, CSV, "../../etc/evil.csv")
    assert resp.status_code == 201
    assert resp.json["path"] == "data/evil.csv"
    assert not (root.parent / "etc").exists()


# ---------------------------------------------------------------- 重名


def test_same_name_different_content_never_overwrites(project):
    client, root = project
    _post(client, CSV, "growth.csv")
    other = CSV.replace(b"WT", b"KO")
    resp = _post(client, other, "growth.csv")
    assert resp.status_code == 201
    assert resp.json["file"] == "growth (2).csv" and resp.json["renamed"] is True
    assert (root / "data" / "growth.csv").read_bytes() == CSV  # 原文件一字未动
    assert (root / "data" / "growth (2).csv").read_bytes() == other
    third = _post(client, CSV.replace(b"WT", b"XX"), "GROWTH.csv")  # 大小写不敏感的文件系统上同名
    assert third.json["file"] == "GROWTH (3).csv"


def test_same_name_same_content_is_reused_not_copied_twice(project):
    client, root = project
    _post(client, CSV, "growth.csv")
    resp = _post(client, CSV, "growth.csv")
    assert resp.status_code == 200 and resp.json["reused"] is True
    assert resp.json["path"] == "data/growth.csv"
    assert _data_files(root) == ["growth.csv"]


def test_existing_user_file_in_project_data_dir_is_never_touched(project):
    client, root = project
    (root / "data").mkdir()
    (root / "data" / "growth.csv").write_bytes(b"mine,1\n")
    resp = _post(client, CSV, "growth.csv")
    assert resp.json["file"] == "growth (2).csv"
    assert (root / "data" / "growth.csv").read_bytes() == b"mine,1\n"


# ---------------------------------------------------------------- 超大


def test_over_limit_is_refused_and_nothing_is_written(project, monkeypatch):
    client, root = project
    monkeypatch.setattr(dataimport, "MAX_BYTES", 64)
    resp = _post(client, CSV, "growth.csv")  # 比 64 字节大
    assert resp.status_code == 413 and resp.json["code"] == "data_import_too_large"
    assert _data_files(root) == [] and not (root / "data").exists()


def test_limit_is_the_asset_import_convention():
    assert dataimport.MAX_BYTES == assetimport.MAX_BYTES == 100 * 1024 * 1024


# ---------------------------------------------------------------- 不是数据


@pytest.mark.parametrize(
    "data",
    [
        b"hello world, this is prose.\nNothing tabular here.\n",
        b"MZ\x90\x00" + b"\0" * 64,
        b"\x89PNG\r\n\x1a\n" + b"\0" * 64,
        b"print('hi')\nx = 1\n",
        b"<svg xmlns='http://www.w3.org/2000/svg'/>",
    ],
)
def test_non_data_is_refused_even_with_a_csv_name(project, data):
    client, root = project
    resp = _post(client, data, "evil.csv")  # 后缀说是 csv 也没用
    assert resp.status_code == 415 and resp.json["code"] == "data_import_not_data"
    assert _data_files(root) == [] and not (root / "data").exists()
    assert not [p for p in root.iterdir() if p.name.startswith(".tavotto-import")]


def test_zip_that_is_not_a_workbook_is_refused(project):
    client, root = project
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("a.txt", "x")
    resp = _post(client, buf.getvalue(), "book.xlsx")
    assert resp.status_code == 415 and resp.json["code"] == "data_import_not_data"


def test_empty_body_is_refused(project):
    client, root = project
    resp = _post(client, b"", "a.csv")
    assert resp.status_code == 400 and resp.json["code"] == "data_import_empty"


# ---------------------------------------------------------------- 写盘失败


def test_data_path_that_is_a_file_is_not_writable_and_leaves_no_temp(project):
    client, root = project
    (root / "data").write_text("not a dir")
    resp = _post(client, CSV, "growth.csv")
    assert resp.status_code in (403, 409, 500) and resp.json["code"].startswith("data_import_")
    assert (root / "data").read_text() == "not a dir"
    assert not [p for p in root.iterdir() if p.name.startswith(".tavotto-import")]


def test_all_error_codes_have_text():
    assert set(dataimport.ERROR_CODES) == set(dataimport.ERRORS)
