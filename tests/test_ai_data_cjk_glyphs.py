# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
"""数据出图候选：图上还有字形画不出的文字时，数据页能知道（`GET …/thumbnail/<会话>/<项>/facts` 的 `glyphs_missing`）。

判据的主语：**候选缩略图在 worker 里真渲染出来的 manifest**（元素的 `glyphs_missing`，引擎按真正解析到的字体链逐字核的），
不是列名里有没有汉字。世界自己造：把 worker 解释器的字体注册表剥成只剩 matplotlib 自带字体（种子缓存，同
`tests/test_worker_font_cache_recovery.py`），再决定随包的 Noto 字体在不在（`TAVOTTO_FONTS_DIR` 指真目录 / 空目录）。

* 没有任何中文字体 + 随包字体在 → 中文列名 / 类别名 / 分组名都画得出：没有这句话的依据；
* 没有任何中文字体 + 随包字体不在（反证：这就是改动前的世界）→ 方框：有；
* 随包子集里没有的字（韩文）→ 仍然缺：有；
* 纯 ASCII → 两种世界都没有。
"""

from __future__ import annotations

import subprocess

import pytest

from tavotto.engine import pool
from tests.test_ai_data_propose import project, propose, put  # noqa: F401
from tests.test_cjk_bundled_fonts import REAL_FONTS

try:
    WORKER_PY = pool.find_worker_python()
except pool.WorkerError:
    WORKER_PY = None

pytestmark = pytest.mark.skipif(WORKER_PY is None, reason="not_run：找不到装有 matplotlib 的解释器")

SEED = """\
import copy, os, sys
from pathlib import Path
import matplotlib as mpl
from matplotlib import font_manager as fm
data = os.path.abspath(os.path.join(mpl.get_data_path(), 'fonts'))
manager = copy.copy(fm.fontManager)
manager.ttflist = [e for e in manager.ttflist if os.path.abspath(str(e.fname)).startswith(data)]
assert not any(e.name in ('PingFang SC', 'Songti SC', 'Microsoft YaHei', 'Noto Sans CJK SC') for e in manager.ttflist)
fm.json_dump(manager, Path(sys.argv[1]) / ('fontlist-v' + str(fm.FontManager.__version__) + '.json'))
"""


@pytest.fixture
def bare_machine(tmp_path, monkeypatch):
    """一台只有 matplotlib 自带字体的机器（随包字体目录另说）。"""
    cache = tmp_path / "bare-mpl"
    cache.mkdir()
    seed_cache = tmp_path / "seed-mpl"
    seed_cache.mkdir()
    subprocess.run(
        [WORKER_PY, "-c", SEED, str(cache)],
        env={**__import__("os").environ, "MPLCONFIGDIR": str(seed_cache)},
        check=True,
        capture_output=True,
        timeout=180,
    )
    monkeypatch.setenv("MPLCONFIGDIR", str(cache))
    monkeypatch.delenv("TAVOTTO_CJK_FALLBACK", raising=False)
    return monkeypatch


def table(header: str, groups: tuple[str, ...]) -> list[list]:
    rows = [[header[0], header[1]]]
    for gi, g in enumerate(groups):
        for k in range(6):
            rows.append([g, round(2 + gi * 1.5 + k * 0.3 + (k % 3) * 0.1, 3)])
    return rows


CN = (("处理", "产量(kg)"), ("对照", "低剂量", "高剂量"))
KO = (("처리", "수확량"), ("대조군", "저용량", "고용량"))
EN = (("group", "value_mV"), ("ctrl", "drugA", "drugB"))


def first_item_facts(client, figs, rows, *, lazy: bool) -> dict:
    put(figs, "data/g.csv", table(*rows))
    r = propose(client, **({"render": "lazy"} if lazy else {}))
    body = r.get_json()
    assert body["kind"] == "candidates", body
    item = body["items"][0]
    url = item["thumbnail_url"]
    if lazy:
        # 图还没画：没有依据，不是「没有缺字」的结论——但答案只能是 False
        assert item["thumbnail_status"] == "pending"
        assert client.get(f"{url}/facts").get_json() == {"glyphs_missing": False}
    assert client.get(url).status_code == 200  # 懒渲染就在这一下画
    got = client.get(f"{url}/facts")
    assert got.status_code == 200
    return got.get_json()


@pytest.mark.parametrize("lazy", [False, True], ids=["eager", "lazy"])
def test_chinese_labels_have_a_font_with_the_bundled_noto(project, bare_machine, lazy):
    _m, client, figs, _ = project
    bare_machine.setenv("TAVOTTO_FONTS_DIR", str(REAL_FONTS))
    assert first_item_facts(client, figs, CN, lazy=lazy) == {"glyphs_missing": False}


@pytest.mark.parametrize("lazy", [False, True], ids=["eager", "lazy"])
def test_without_the_bundled_fonts_the_chinese_labels_are_boxes_and_it_says_so(
    project, bare_machine, tmp_path, lazy
):
    """反证：没有随包字体（= 改动前的干净机器），同一份数据是方框、有这条事实。"""
    _m, client, figs, _ = project
    bare_machine.setenv("TAVOTTO_FONTS_DIR", str(tmp_path / "nowhere"))
    assert first_item_facts(client, figs, CN, lazy=lazy) == {"glyphs_missing": True}


def test_characters_outside_the_bundled_subset_are_still_reported(project, bare_machine):
    _m, client, figs, _ = project
    bare_machine.setenv("TAVOTTO_FONTS_DIR", str(REAL_FONTS))
    assert first_item_facts(client, figs, KO, lazy=True) == {"glyphs_missing": True}


@pytest.mark.parametrize("fonts", ["real", "none"])
def test_plain_ascii_data_never_has_the_sentence(project, bare_machine, tmp_path, fonts):
    _m, client, figs, _ = project
    bare_machine.setenv(
        "TAVOTTO_FONTS_DIR", str(REAL_FONTS if fonts == "real" else tmp_path / "nowhere")
    )
    assert first_item_facts(client, figs, EN, lazy=True) == {"glyphs_missing": False}


def test_facts_of_an_unknown_candidate_is_a_structured_error(project):
    _m, client, figs, _ = project
    put(figs, "data/g.csv", table(*EN))
    body = propose(client, render="lazy").get_json()
    url = body["items"][0]["thumbnail_url"]
    bad = url.rsplit("/", 1)[0] + "/0123456789ab/facts"
    r = client.get(bad)
    assert r.status_code >= 400 and r.get_json()["code"] == "propose_candidate_unknown"
