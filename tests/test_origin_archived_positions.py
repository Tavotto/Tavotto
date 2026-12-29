"""2afde40fdd 导入的面板在位置规则修正之后仍能存回。

夹具是旧版本真实生成的面板与项目目录；原件与仓库里的样例同一份，用时拷进去。
"""

import json
import shutil
import tarfile
from pathlib import Path

import pytest

from support.origin_http import post_origin_copy
from tavotto import app as m
from test_chart_native_api import _render, project as _native_project

project = _native_project
FIXTURES = Path(__file__).parent / "fixtures" / "origin"


def _archived(tmp_path, name):
    old = tmp_path / "archived"
    with tarfile.open(FIXTURES / "archived" / f"{name}-2afde40fdd.tar.xz") as tar:
        tar.extractall(old, filter="data")
    panel = json.loads((old / "panel.json").read_text(encoding="utf-8"))[0]
    sources = old / "p" / "tavottofile" / "chart_sources"
    digest = panel["origin_source"]["sha256"]
    shutil.copy(FIXTURES / "originlab" / f"{name}.opju", sources / f"{digest}.opju")
    m.open_project(str(old / "p"))
    return panel


@pytest.mark.parametrize("retitle", [False, True])
@pytest.mark.parametrize("name", ["ColumnLine", "PeriodicTable", "waterfallinset"])
def test_a_panel_imported_before_the_position_fixes_saves(project, tmp_path, name, retitle):
    panel = _archived(tmp_path, name)
    client = m.app.test_client()
    patches = list(panel["overrides"])
    if retitle:
        patches.append(dict(gid="axes_0.xlabel", prop="text", value="Renamed"))
    hot = _render(client, panel["chart"], patches, file=panel["id"])
    reply = post_origin_copy(
        client,
        panel["id"],
        panel,
        chart=panel["chart"],
        patches=patches,
        render=hot,
    )
    assert reply.status_code == 201, reply.json
    assert not reply.json.get("not_saved")
