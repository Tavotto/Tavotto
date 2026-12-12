"""项目关联的外部数据文件夹的记录（`tavottofile/data_link.json`）里有本机绝对路径（可能带用户名）：
项目包导出、诊断包、分享审阅三条出口都不许把它带出去。

判据的主语：量的是**出口的全部字节**（包里每个成员、诊断包里每个文件、分享审阅发出的每个请求体与上传）里有没有这条路径的
金丝雀片段与记录文件本身——不是只看某个成员名不在。生成的脚本里的数据路径是绝对路径，与用户自己写的脚本一样随脚本走，不在这里判。
"""

# ruff: noqa: F811, F401 - fixture 从别的用例文件导入
from __future__ import annotations

import json
import os
import zipfile
from io import BytesIO

import pytest

from tavotto import app as m
from tavotto.engine import datalink, reviewshare
from tests.test_diagnostics_bundle import client as diag_client
from tests.test_review_share import (  # noqa: F401
    _isolated,
    make_png,
    on,
    pki_files,
    renders,
    share_ok,
    srv,
    trust,
)

CANARY = "canary-user-7f3a"


@pytest.fixture
def env(tmp_path, monkeypatch):
    figs = tmp_path / "figs"
    figs.mkdir()
    (figs / "p1.png").write_bytes(make_png(120, 60, 0))
    m.open_project(str(figs))
    monkeypatch.setattr(m, "EXPORT_DIR", tmp_path / "exports")
    m.app.config["TESTING"] = True
    yield m.app.test_client(), figs, tmp_path
    m.reset_projects()


def _layout():
    return {
        "schema": 2,
        "name": "t",
        "page": {"w": 150, "h": 100},
        "objects": [
            {
                "id": "o1",
                "type": "panel",
                "fileId": "p1.png",
                "fileKind": "raster",
                "nativeW": 35,
                "nativeH": 17,
                "x": 0,
                "y": 0,
                "w": 35,
                "h": 17,
                "overrides": [],
            }
        ],
        "guides": [],
    }


def make_link(figs, tmp_path):
    ext = tmp_path / CANARY / "run1"
    ext.mkdir(parents=True)
    (ext / "a.csv").write_text("x,y\n1,2\n", encoding="utf-8")
    datalink.link(figs, str(ext))
    assert (figs / "tavottofile" / "data_link.json").is_file()
    return ext


def every_member(z: zipfile.ZipFile):
    for name in z.namelist():
        yield name, z.read(name)


def test_project_package_does_not_carry_the_link_record(env):
    client, figs, tmp = env
    make_link(figs, tmp)
    r = client.post("/api/package", json={"doc": _layout(), "stem": "t"})
    assert r.status_code == 200, r.get_json()
    with zipfile.ZipFile(figs / "tavottofile" / "export" / r.get_json()["name"]) as z:
        for name, data in every_member(z):
            assert "data_link" not in name, name
            assert CANARY.encode() not in data, name


def test_diagnostic_bundle_does_not_carry_the_link_record(env):
    client, figs, tmp = env
    make_link(figs, tmp)
    for res in (
        client.get("/api/diagnostics/bundle"),
        client.post("/api/diagnostics/bundle", json={}),
    ):
        assert res.status_code == 200
        with zipfile.ZipFile(BytesIO(res.data)) as z:
            for name, data in every_member(z):
                assert "data_link" not in name, name
                assert CANARY.encode() not in data, name


def test_review_share_does_not_send_the_link_record(on, renders, env):
    client, figs, tmp = env
    make_link(figs, tmp)
    share_ok()
    uploads = [u for sh in on.shares.values() for u in sh.uploads.values()]
    assert uploads, "没有上传就没有量到东西"
    wire = b"".join(c["body"] or b"" for c in on.calls) + b"".join(uploads)
    assert CANARY.encode() not in wire and b"data_link" not in wire
