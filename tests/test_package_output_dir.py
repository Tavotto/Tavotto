"""/api/package 回包带实际写入的文件夹（前端回执据此显示与定位，不读打包后的设置）。"""

# ruff: noqa: F811, F401 - fixture 从别的用例文件导入
from __future__ import annotations

from pathlib import Path

from tests.test_data_link_privacy import _layout, env


def test_package_reports_the_folder_it_was_written_to(env):
    client, figs, _tmp = env
    r = client.post("/api/package", json={"doc": _layout(), "stem": "t"})
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    written = Path(body["dir"]) / body["name"]
    assert written.is_file(), body
    assert Path(body["dir"]).resolve() == (figs / "tavottofile" / "export").resolve()
