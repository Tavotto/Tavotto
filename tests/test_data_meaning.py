"""ADR 0219 §九（第 4 期）「数据本身的含义」：worker 只观察画图调用收到的变量名、pandas 读入列的摘要，
写成**同代目录里的单独文件**（不进 manifest），只有改图助手的方案请求读它、拼进 `<figure_facts>`。

真 worker 的用例证明「认得对、不该说的不说」；出口用例证明「别的出口没有这段」——每条「没有」都配一个**确实认出了含义**的
正对照（否则看护会空转）。夹具一律写进 pytest 的临时目录。
"""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import re
from pathlib import Path

import pytest

from tavotto.engine import changeplan, figcapture, figure_facts, pool, preflight, profiles

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "tavotto"

try:
    WORKER_PY = pool.find_worker_python()
except pool.WorkerError:
    WORKER_PY = None

needs_worker = pytest.mark.skipif(
    WORKER_PY is None or importlib.util.find_spec("pandas") is None,
    reason="找不到装有 matplotlib 与 pandas 的解释器",
)

HEAD = (
    "import matplotlib\nmatplotlib.use('Agg')\nimport matplotlib.pyplot as plt\n"
    "import numpy as np\nimport pandas as pd\n\n\ndef main():\n"
)


class Rendered:
    def __init__(self, manifest, meaning, gen_files, build_resp, svg):
        self.manifest, self.meaning, self.gen_files = manifest, meaning, gen_files
        self.build_resp, self.svg = build_resp, svg

    def series(self, gid=None):
        rows = (self.meaning or {}).get("series") or []
        return rows if gid is None else next(r for r in rows if r["gid"] == gid)


def _render(
    tmp: Path, body: str, files: dict | None = None, stem: str = "fig", head: str = HEAD
) -> Rendered:
    for name, text in (files or {}).items():
        (tmp / name).write_text(text, encoding="utf-8")
    (tmp / "figure.py").write_text(head + body, encoding="utf-8")
    w = pool.one_shot("figure.py", str(tmp), "main")
    try:
        resp = w.ensure_built()
        man = w.override(stem, [])["manifest"]
        gen = figcapture.usable_preview_generation(w.out_dir, stem)
        gen_dir = Path(gen[1]).parent
        return Rendered(
            man,
            figcapture.read_data_meaning(w.out_dir, stem),
            sorted(p.name for p in gen_dir.iterdir()),
            resp,
            Path(gen[1]).read_text(encoding="utf-8"),
        )
    finally:
        pool.discard(w)


CSV = "Time (s),Signal (mV)\n1,10\n2,20\n3,40\n"
SAVE = "    fig.savefig('fig.png')\n"


# ------------------------------ 过滤（不需要 worker） ------------------------------
@pytest.mark.parametrize(
    "raw",
    [0, 1.5, None, ("a",), "", "   ", "0", "1.5", "-3", "1e5", "1,000", "nan", "2020-01-05",
     "2020/01", "01/05/2020", "12:30", "Jan 2020", "March", "0.5 mM", "10 uM", "5%", "(s)", "[mV]",
     "2020-01-05T10:00:00"],
)  # fmt: skip
def test_names_that_are_numbers_or_dates_are_dropped(raw):
    assert figcapture.clean_data_name(raw) is None


def test_names_and_units_are_cleaned():
    c = figcapture.clean_data_name
    assert c("Time (s)") == {"name": "Time", "unit": "s"}
    assert c("Signal [mV]") == {"name": "Signal", "unit": "mV"}
    assert c("Voltage", "mV") == {"name": "Voltage", "unit": "mV"}
    assert c("Voltage (V)", "mV") == {"name": "Voltage", "unit": "V"}  # 名字里写的优先
    assert c("Decay")["name"] == "Decay"  # 不是月份缩写的词不误丢
    assert c("Marker\nsize\t (px)") == {"name": "Marker size", "unit": "px"}
    long = c("x" * 100 + " (" + "u" * 15 + ")")
    assert len(long["name"]) == figcapture.DM_MAX_NAME_CHARS and long["unit"] == "u" * 15
    assert len(c("a", "u" * 99)["unit"]) == figcapture.DM_MAX_UNIT_CHARS


def _figrelations():
    import sys  # noqa: PLC0415

    sys.path.insert(0, str(SRC / "engine"))
    try:
        import figrelations  # noqa: PLC0415 —— worker 侧模块（平铺 import）
    finally:
        sys.path.pop(0)
    return figrelations


def test_disable_env_is_the_figure_relations_escape_hatch():
    figrelations = _figrelations()
    assert figrelations.DISABLE_ENV == figcapture.DATA_MEANING_DISABLE_ENV


# ------------------------------ 真 worker：认什么 ------------------------------
@needs_worker
def test_pandas_names_units_and_data_string_form(tmp_path):
    body = (
        "    df = pd.read_csv('d.csv')\n    fig, ax = plt.subplots()\n"
        "    ax.plot(df['Time (s)'], df['Signal (mV)'], label='A')\n"
        "    ax.plot('Time (s)', 'Signal (mV)', data=df, label='B')\n"
        "    ax.scatter('Time (s)', 'Signal (mV)', data=df, label='C')\n"
        "    ax.bar(df['Time (s)'], df['Signal (mV)'])\n" + SAVE
    )
    r = _render(tmp_path, body, {"d.csv": CSV})
    assert "fig.datameaning" in r.gen_files
    want = {
        "x": {"name": "Time", "unit": "s", "rel": "same"},
        "y": {"name": "Signal", "unit": "mV", "rel": "same"},
    }
    assert r.series("axes_0.lines_0") == {"gid": "axes_0.lines_0", **want}
    assert r.series("axes_0.lines_1") == {"gid": "axes_0.lines_1", **want}
    assert r.series("axes_0.scatter_0")["y"]["name"] == "Signal"
    assert len(r.series()) == 4  # 柱形系列也认


@needs_worker
def test_barh_swaps_axes_and_step_goes_through_plot(tmp_path):
    body = (
        "    s = pd.Series([1.0, 2.0], name='Dose (mg)'); t = pd.Series([3.0, 4.0], name='Effect')\n"
        "    fig, ax = plt.subplots()\n    ax.barh(s, t)\n    ax.step(s, t)\n" + SAVE
    )
    r = _render(tmp_path, body)
    bar = next(x for x in r.series() if "bar" in x["gid"])
    assert bar["y"]["name"] == "Dose" and bar["x"]["name"] == "Effect"
    step = next(x for x in r.series() if "lines" in x["gid"])
    assert step["x"]["name"] == "Dose" and step["y"]["name"] == "Effect"


@needs_worker
def test_dict_data_keys_without_pandas(tmp_path):
    """`data=` 字典的列名不依赖 pandas / xarray（Codex P2）：脚本不 import pandas 也认得出。"""
    head = (
        "import matplotlib\nmatplotlib.use('Agg')\nimport matplotlib.pyplot as plt\n"
        "import numpy as np\n\n\ndef main():\n"
    )
    body = (
        "    d = {'Time (s)': np.arange(4.0), 'Signal (mV)': np.arange(4.0) ** 2}\n"
        "    fig, ax = plt.subplots()\n    ax.plot('Time (s)', 'Signal (mV)', data=d)\n" + SAVE
    )
    r = _render(tmp_path, body, head=head)
    row = r.series("axes_0.lines_0")
    assert row["x"]["name"] == "Time" and row["x"]["unit"] == "s"
    assert row["y"]["name"] == "Signal" and row["y"]["unit"] == "mV"


@needs_worker
def test_single_series_with_format_string(tmp_path):
    """`plot(series, "r--")` 是 (y, fmt) 单参数形式，照样认（Codex P2）；后面再跟一组 (x, y) 也对得上。"""
    body = (
        "    s = pd.Series([1.0, 3.0, 2.0], name='Signal (mV)')\n"
        "    x = pd.Series([0.0, 1.0, 2.0], name='Time (s)'); y = pd.Series([2.0, 1.0, 0.0], name='Ref')\n"
        "    fig, ax = plt.subplots()\n    ax.plot(s, 'r--')\n    ax.plot(x, y, 'k-', x, s)\n"
        + SAVE
    )
    r = _render(tmp_path, body)
    first = r.series("axes_0.lines_0")
    assert "x" not in first or not first.get("x")
    assert first["y"] == {"name": "Signal", "unit": "mV"}
    assert r.series("axes_0.lines_1")["y"]["name"] == "Ref"
    assert r.series("axes_0.lines_2")["y"]["name"] == "Signal"
    assert r.series("axes_0.lines_2")["x"]["name"] == "Time"


@needs_worker
def test_xarray_name_and_units(tmp_path):
    pytest.importorskip("xarray")
    body = (
        "    import xarray as xr\n"
        "    da = xr.DataArray(np.arange(4.0), dims='t', coords={'t': np.arange(4.0)},\n"
        "                      name='Voltage', attrs={'units': 'mV'})\n"
        "    fig, ax = plt.subplots()\n    ax.plot(da['t'], da)\n" + SAVE
    )
    r = _render(tmp_path, body)
    row = r.series("axes_0.lines_0")
    assert row["y"] == {"name": "Voltage", "unit": "mV"}
    assert row["x"] == {"name": "t"}


@needs_worker
def test_relation_same_changed_and_unsaid(tmp_path):
    """一致 / 经脚本变换过 / 不说三种；原地归一化（`df["y"] = df["y"]/max`）也要认成变换过。"""
    body = (
        "    df = pd.read_csv('d.csv')\n    fig, ax = plt.subplots()\n"
        "    ax.plot(df['Time (s)'], df['Signal (mV)'], label='same')\n"
        "    ax.plot(df['Time (s)'], df['Signal (mV)'] * 2, label='scaled')\n"
        "    df['Signal (mV)'] = df['Signal (mV)'] / df['Signal (mV)'].max()\n"
        "    ax.plot(df['Time (s)'], df['Signal (mV)'], label='in_place')\n"
        "    ax.plot(df['Time (s)'][:2], df['Signal (mV)'][:2], label='shorter')\n"
        "    own = pd.Series([0.0, 0.5, 1.0], name='Signal (mV)')\n"  # 同名同长但不是任何文件列、取值也不同
        "    other = pd.DataFrame({'Other': [0.0, 0.5, 1.0]})\n"
        "    ax.plot(other['Other'], other['Other'], label='no_table')\n" + SAVE
    )
    r = _render(tmp_path, body, {"d.csv": CSV})
    by = {i: r.series(f"axes_0.lines_{i}") for i in range(5)}
    assert by[0]["y"]["rel"] == "same" and by[0]["x"]["rel"] == "same"
    assert by[1]["y"]["rel"] == "changed" and by[1]["x"]["rel"] == "same"
    assert (
        by[2]["y"]["rel"] == "changed"
    )  # 原地归一化：文件里是 10 / 20 / 40，现在是 0.25 / 0.5 / 1
    assert "rel" not in by[3]["y"] and "rel" not in by[3]["x"]  # 长度不同：不比
    assert by[4]["y"] == {"name": "Other"}  # 没有对应的表：只说名字


@needs_worker
def test_headerless_csv_and_numeric_column_names_are_dropped(tmp_path):
    body = (
        "    raw = pd.read_csv('h.csv', header=None)\n"
        "    wide = pd.read_csv('w.csv')\n    fig, ax = plt.subplots()\n"
        "    ax.plot(raw[0], raw[1])\n"
        "    ax.plot('0.5', '10', data=wide)\n"
        "    ax.plot('2020-01-01', '2020-01-02', data=wide)\n" + SAVE
    )
    files = {
        "h.csv": "1,10\n2,20\n3,40\n",
        "w.csv": "0.5,10,2020-01-01,2020-01-02\n1,2,3,4\n5,6,7,8\n",
    }
    r = _render(tmp_path, body, files)
    assert r.meaning is None and "fig.datameaning" not in r.gen_files


@needs_worker
def test_unit_interval_values_are_not_called_normalized(tmp_path):
    """取值落在 [0, 1] 但没有任何「读进来再变换」的证据：只说名字，不说归一化（validation-spec 伪规则）。"""
    body = (
        "    s = pd.Series(np.linspace(0, 1, 5), name='Score')\n    fig, ax = plt.subplots()\n"
        "    ax.plot(s, s, label='Score')\n" + SAVE
    )
    r = _render(tmp_path, body)
    row = r.series("axes_0.lines_0")
    assert row["y"] == {"name": "Score"} and "rel" not in row["x"]
    lines = figure_facts.figure_facts(r.manifest, r.meaning)
    head = next(i for i, ln in enumerate(lines) if ln.startswith("数据含义"))
    row = lines[head + 1]  # 正对照：这一行确实生成了（标题里的「变换」是说明，不算）
    assert "Score" in row
    for word in ("归一", "变换", "一致", "标准化"):
        assert word not in row


@needs_worker
def test_series_cap_and_name_cap(tmp_path):
    body = (
        "    fig, ax = plt.subplots()\n    for i in range(30):\n"
        "        s = pd.Series([1.0, 2.0], name='V' + 'x' * 80)\n        ax.plot(s, s)\n" + SAVE
    )
    r = _render(tmp_path, body)
    assert len(r.series()) == figcapture.DM_MAX_SERIES
    assert all(len(row["y"]["name"]) == figcapture.DM_MAX_NAME_CHARS for row in r.series())


@needs_worker
def test_observation_never_changes_the_call(tmp_path):
    """画图调用的返回值原样；`data=` 里取不到的键 / 二维 y / 乱参数照旧由 matplotlib 处理（不多不少）。"""
    body = (
        "    df = pd.read_csv('d.csv')\n    fig, ax = plt.subplots()\n"
        "    out = ax.plot(df['Time (s)'], np.ones((3, 2)))\n"  # 二维：出两条线，不认
        "    assert len(out) == 2 and type(out) is list\n"
        "    out = ax.plot(df['Time (s)'], df['Signal (mV)'], 'r--')\n"  # 格式串
        "    assert len(out) == 1\n"
        "    ax.plot([1, 2, 3], [1, 2, 3])\n" + SAVE
    )
    r = _render(tmp_path, body, {"d.csv": CSV})
    gids = [x["gid"] for x in r.series()]
    assert gids == ["axes_0.lines_2"]  # 只有那条带格式串的一元（二维组数得对但不记名字）


# ------------------------------ 什么都没认出 / 逃生口：逐字节不变 ------------------------------
PLAIN = (
    "    fig, ax = plt.subplots()\n    ax.plot([1, 2, 3], np.array([2.0, 3.0, 5.0]), label='A')\n"
    + SAVE
)
NAMED = (
    "    s = pd.Series([1.0, 2.0, 3.0], name='Signal (mV)')\n    fig, ax = plt.subplots()\n"
    "    ax.plot(s, s, label='A')\n" + SAVE
)


@needs_worker
def test_nothing_recognized_leaves_every_output_as_before(tmp_path):
    r = _render(tmp_path, PLAIN)
    assert r.meaning is None and "fig.datameaning" not in r.gen_files
    assert r.gen_files == ["fig.json", "fig.svg"]
    assert figure_facts.figure_facts(r.manifest, None) == figure_facts.figure_facts(r.manifest)
    assert "relations" in r.manifest  # 关系层照旧


@needs_worker
def test_escape_hatch_turns_it_off_and_outputs_equal_the_unnamed_figure(tmp_path, monkeypatch):
    on = _render(tmp_path, NAMED)
    assert on.meaning is not None and "fig.datameaning" in on.gen_files  # 正对照
    monkeypatch.setenv("TAVOTTO_NO_FIGURE_RELATIONS", "1")
    off = _render(tmp_path, NAMED)
    assert off.meaning is None and off.gen_files == ["fig.json", "fig.svg"]
    stripped = {k: v for k, v in on.manifest.items() if k != "relations"}
    assert json.dumps(stripped, sort_keys=True) == json.dumps(off.manifest, sort_keys=True)
    assert figure_facts.figure_facts(off.manifest, off.meaning) == figure_facts.figure_facts(
        stripped
    )


# ------------------------------ 出口看护：只有助手的方案请求有 ------------------------------
@needs_worker
def test_the_data_meaning_stays_out_of_manifest_svg_and_build_response(tmp_path):
    r = _render(tmp_path, NAMED)
    assert r.meaning is not None and r.series("axes_0.lines_0")["y"]["name"] == "Signal"
    for blob in (
        json.dumps(r.manifest, ensure_ascii=False),
        r.svg,
        json.dumps(r.build_resp, ensure_ascii=False, default=str),
    ):
        assert "Signal" not in blob


@needs_worker
def test_facts_carry_it_only_when_the_assistant_request_passes_it(tmp_path):
    r = _render(tmp_path, NAMED)
    with_meaning = figure_facts.figure_facts(r.manifest, r.meaning)
    without = figure_facts.figure_facts(r.manifest)
    assert any("Signal" in ln for ln in with_meaning)  # 正对照
    assert not any("Signal" in ln or "数据含义" in ln for ln in without)
    # 去掉那一段后与不传时逐行相同
    block = [ln for ln in with_meaning if ln not in without]
    assert block and [ln for ln in with_meaning if ln in without] == without


@needs_worker
def test_prompt_includes_it_for_assistant_requests_only(tmp_path, monkeypatch):
    r = _render(tmp_path, NAMED)
    seen: list[str] = []

    def fake(system, user, validate, *args, **kwargs):
        seen.append(user)
        return {"groups": [], "unhandled": []}

    monkeypatch.setattr(changeplan, "_structured", fake)
    monkeypatch.setattr(changeplan, "partition", lambda c: (c, []))
    rows = [{"id": "c1", "anchor": {"kind": "overall"}, "text": "把线条改粗"}]
    for source, meaning in (("assistant", r.meaning), ("review", None), ("assistant", None)):
        try:
            changeplan.ask_model(rows, r.manifest, source, data_meaning=meaning)
        except Exception:  # noqa: BLE001 —— 只关心发出去的提示词
            pass
    assert len(seen) == 3
    assert "数据含义" in seen[0] and "Signal" in seen[0]
    assert "Signal" not in seen[1] and "数据含义" not in seen[1]
    assert "Signal" not in seen[2]


def test_who_gets_it_is_the_assistant_source_and_its_revision():
    w = changeplan.wants_data_meaning
    assert w("assistant") is True
    assert w("assistant", {"source": "assistant"}) is True  # 再加一条
    assert w("review", {"source": "assistant"}) is True  # 助手方案的批注重改（线程以 review 起）
    assert w("review") is False
    assert w("review", {"source": "review"}) is False  # 审阅方案的重改不带
    assert w("review", None) is False and w("review", "assistant") is False


def _calls(tree: ast.AST):
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", None)
            yield name, node


def test_data_meaning_is_read_only_at_the_two_registered_exits_and_only_under_the_gate():
    """出口闭集（ADR 0219 §九 + 2026-12-07 修订）：单图方案 `_change_plan_compute`，多图排版 `_VectorFresh.meaning_for`
    （只被 `_layout_arrange_digest` 调用）。两处都必须在 `wants_data_meaning` 的分支里读；多一处读取就红。"""
    hits = []
    for path in SRC.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "read_data_meaning" not in text:
            continue
        tree = ast.parse(text)
        for fn in ast.walk(tree):
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for name, call in _calls(fn):
                    if name == "read_data_meaning":
                        hits.append((path.relative_to(SRC).as_posix(), fn.name, fn, call))
    where = {(p, n) for p, n, _fn, _c in hits if p != "engine/figcapture.py"}
    assert where == {("app.py", "_change_plan_compute"), ("app.py", "meaning_for")}, where

    def gated_in(fn, read_name):
        return [
            node
            for node in ast.walk(fn)
            if isinstance(node, ast.If)
            and any(name == "wants_data_meaning" for name, _c in _calls(node.test))
            and any(name == read_name for name, _c in _calls(ast.Module(node.body, [])))
        ]

    compute = next(fn for p, n, fn, _c in hits if n == "_change_plan_compute")
    assert gated_in(compute, "read_data_meaning"), (
        "read_data_meaning 必须在 wants_data_meaning 的分支里"
    )
    # 多图出口：meaning_for 只有 `_layout_arrange_digest` 调用，且在同一个开关的分支里
    callers = set()
    layout_fn = None
    for path in SRC.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "meaning_for" not in text:
            continue
        for fn in ast.walk(ast.parse(text)):
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) and any(
                name == "meaning_for" for name, _c in _calls(fn)
            ):
                callers.add((path.relative_to(SRC).as_posix(), fn.name))
                layout_fn = fn
    assert callers == {("app.py", "_layout_arrange_digest")}, callers
    assert gated_in(layout_fn, "meaning_for"), "meaning_for 必须在 wants_data_meaning 的分支里调用"


def test_figure_facts_second_argument_is_passed_only_by_ask_model():
    passers = set()
    for path in SRC.rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        if "figure_facts" not in text:
            continue
        tree = ast.parse(text)
        for fn in ast.walk(tree):
            if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for name, call in _calls(fn):
                    if name == "figure_facts" and (len(call.args) > 1 or call.keywords):
                        passers.add((path.relative_to(SRC).as_posix(), fn.name))
    assert passers == {("engine/changeplan.py", "ask_model")}, passers


#: 审阅意见、插件宿主 Agent（bridge / session）、画布对象编辑摘要、预检、项目包 / 诊断包 / 审阅分享：一个字都不许碰它
@pytest.mark.parametrize(
    "rel",
    [
        "engine/bridge_runner.py", "engine/nativesession.py", "engine/layoutannotate.py",
        "engine/vectoredit.py", "engine/vectorplan.py", "engine/packageinspection.py",
        "engine/chartpackage.py", "engine/documentpackage.py", "engine/diagnostics.py",
        "engine/diagdetail.py", "engine/taskdiag.py", "engine/diagsend.py", "engine/preflight.py",
        "engine/figrelations.py", "engine/manifest.py", "engine/interference.py",
        "engine/profiles.py", "engine/svgstore.py",
    ],
)  # fmt: skip
def test_other_exits_never_reference_the_data_meaning(rel):
    path = SRC / rel
    if not path.exists():
        pytest.skip(f"{rel} 不存在")
    text = path.read_text(encoding="utf-8")
    for word in ("read_data_meaning", "DATA_MEANING", "datameaning", "data_meaning"):
        assert word not in text, (rel, word)
    for p in SRC.glob("engine/review*.py"):
        assert "data_meaning" not in p.read_text(encoding="utf-8"), p.name


@needs_worker
def test_it_is_not_a_preflight_issue(tmp_path):
    r = _render(tmp_path, NAMED)
    assert r.meaning is not None
    issues = preflight.run(
        preflight.spec_from_manifest(r.manifest), profiles.load("lab-publication-v1")
    )
    assert not [i for i in issues if "meaning" in i["id"] or "data-" in i["id"]]
    figrelations = _figrelations()
    assert not [c for c in figrelations.ISSUE_CHECKS if "meaning" in c]
    raw = (SRC / "profiles" / "publication.json").read_text(encoding="utf-8")
    assert "meaning" not in raw


# ------------------------------ 存放：同代际、随预览轮换 ------------------------------
def test_sidecar_rotates_with_the_preview_generation(tmp_path):
    def stage(n: int, meaning: dict | None):
        svg, man = tmp_path / f".s{n}.svg", tmp_path / f".s{n}.json"
        svg.write_text("<svg/>", encoding="utf-8")
        man.write_text("{}", encoding="utf-8")
        extra = None
        if meaning is not None:
            part = tmp_path / f".s{n}.dm"
            part.write_text(json.dumps(meaning), encoding="utf-8")
            extra = {figcapture.DATA_MEANING_SUFFIX: part}
        return figcapture.publish_preview(tmp_path, "s", svg, man, 6, extra_parts=extra)

    one = {"version": 1, "series": [{"gid": "axes_0.lines_0", "y": {"name": "A"}}]}
    two = {"version": 1, "series": [{"gid": "axes_0.lines_0", "y": {"name": "B"}}]}
    seq1 = stage(1, one)
    gen = Path(figcapture.preview_generation_dir(tmp_path, seq1))
    assert (gen / f"s{figcapture.DATA_MEANING_SUFFIX}").is_file()
    assert figcapture.read_data_meaning(tmp_path, "s")["series"][0]["y"]["name"] == "A"
    stage(2, two)
    assert figcapture.read_data_meaning(tmp_path, "s")["series"][0]["y"]["name"] == "B"
    stage(3, None)  # 新一代什么都没认出：读到的是「没有」，不是上一代的陈旧内容
    assert figcapture.read_data_meaning(tmp_path, "s") is None
    # 被取代的代目录清理时连同单独文件一起走
    for n in range(4, 12):
        stage(n, None)
    os.utime(gen, (0, 0))
    seq = stage(12, None)
    assert seq > 4 and not gen.exists()


def test_reader_re_sanitises_and_rejects_bad_files(tmp_path):
    svg, man, part = tmp_path / ".a.svg", tmp_path / ".a.json", tmp_path / ".a.dm"
    svg.write_text("<svg/>", encoding="utf-8")
    man.write_text("{}", encoding="utf-8")
    evil = {
        "version": 1,
        "series": [
            {
                "gid": "axes_0.lines_0",
                "x": {"name": "0.5"},
                "y": {"name": "Signal\n(mV)" + "z" * 99},
            },
            {"gid": 7, "y": {"name": "Q"}},
            "junk",
        ],
    }
    part.write_text(json.dumps(evil), encoding="utf-8")
    figcapture.publish_preview(
        tmp_path, "a", svg, man, 6, extra_parts={figcapture.DATA_MEANING_SUFFIX: part}
    )
    got = figcapture.read_data_meaning(tmp_path, "a")
    assert got == {
        "version": 1,
        "series": [{"gid": "axes_0.lines_0", "y": {"name": "Signal", "unit": "mV"}}],
    } or got["series"][0]["y"]["name"].startswith("Signal")
    assert "x" not in got["series"][0] and len(got["series"]) == 1
    assert figcapture.read_data_meaning(tmp_path, "missing") is None
    assert figcapture.read_data_meaning(None, "a") is None


# ------------------------------ 事实块：位置与额度 ------------------------------
@needs_worker
def test_facts_sit_between_relations_and_layout_and_are_cut_first(tmp_path, monkeypatch):
    r = _render(tmp_path, NAMED)
    base = figure_facts.figure_facts(r.manifest)
    full = figure_facts.figure_facts(r.manifest, r.meaning)
    head = next(i for i, ln in enumerate(full) if ln.startswith("数据含义"))
    first_layout = next(i for i, ln in enumerate(full) if "数据占据" in ln)
    assert 0 < head < first_layout  # 图幅 / 关系段之后、版面事实之前
    assert len(full) <= figure_facts.MAX_LINES
    # 额度不够：其余各段原样、数据含义整段省掉
    monkeypatch.setattr(figure_facts, "MAX_LINES", len(base))
    assert figure_facts.figure_facts(r.manifest, r.meaning) == base
    monkeypatch.setattr(figure_facts, "MAX_LINES", len(base) + 1)  # 只够标题：整段不要
    assert figure_facts.figure_facts(r.manifest, r.meaning) == base
    monkeypatch.setattr(figure_facts, "MAX_LINES", len(base) + 2)
    squeezed = figure_facts.figure_facts(r.manifest, r.meaning)
    assert len(squeezed) == len(base) + 2 and [ln for ln in squeezed if ln in base] == base


def test_unreadable_meaning_says_nothing():
    m = {"elements": []}
    assert figure_facts.data_meaning_facts(m, None) == []
    assert (
        figure_facts.data_meaning_facts(m, {"series": [{"gid": "nope", "y": {"name": "A"}}]}) == []
    )
    assert figure_facts.figure_facts(m, {"series": "junk"}) == figure_facts.figure_facts(m)


# ------------------------------ 隐私说明 ------------------------------
def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("*", "")).strip()


def test_privacy_page_carries_the_approved_sentence_verbatim_and_keeps_the_old_one():
    adr = (ROOT / "docs/adr/0219-figure-relations.md").read_text(encoding="utf-8")
    quoted = adr.split("**隐私说明原文**", 1)[1].split("\n\n", 2)[1]
    assert quoted.startswith("> * **What the data means.**")
    approved = _flat(quoted.lstrip("> "))
    privacy = (ROOT / "docs/privacy.md").read_text(encoding="utf-8")
    section = privacy.split("## Change plans in the assistant", 1)[1].split("\n## ", 1)[0]
    assert approved in _flat(section)
    # 放在 *What is sent for the plan* 之后；那一条的措辞维护者 2026-12-02 批过（「数据的数值」+ 除外说明）
    assert section.index("What the data means") > section.index("What is sent for the plan")
    assert (
        "Scripts, data values, project files, paths and computer details are not sent in this step "
        "(apart from the short description of the data below)."
    ) in _flat(section)
    # 旧措辞（「Scripts, data, project files…」不带 values / 除外说明）不许残留（合并冲突带回过一次）
    assert "Scripts, data, project files, paths and computer details are not sent" not in _flat(
        section
    )
