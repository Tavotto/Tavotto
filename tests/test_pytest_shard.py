"""`tests/support/shard.py`（CI03a 的按文件分片）的看护。

分片选择器坏掉的两个方向都**不会有用例红**：漏掉一个文件，CI 上两片各自全绿；
两片重叠，只是慢一点。所以这里钉的是选择器自己的合同——主语是 **nodeid 集合**：

* 确定性：同一份 collection 在任何机器上得到同一份分配；
* 不拆文件：一个文件的全部 nodeid 落在同一片；
* 并集 == 全集、两两不交、每片非空、无重复——由 `verify()` 判，任一条不成立抛
  `ShardError`（conftest 转成 rc 4）；
* 权重表里没有的文件按 p75 估重，不当成零、不漏掉；
* 负例：K > N、N = 0、空 item 列表、重复 nodeid、某片为空（N > 文件数）、
  权重表坏 JSON / 负数 / 布尔 / 非 .py 键 / 缺出处 → 全部抛异常。

末尾几条起真实子进程跑 `python -m pytest --shard …`，钉的是 conftest 那一层：
错参数是 rc 4（不是静默跑全集、也不是静默跑空集），不带 `--shard` 时 collection 不变。
每条负例写完都做过一次变异反证（删掉对应的检查 → 该条红），记录在
docs/implementation/ci-foundation/CI03A_PYTEST_SHARDS.md。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from support import shard

ROOT = Path(__file__).resolve().parents[1]

W = {
    "tests/test_a.py": 100.0,
    "tests/test_b.py": 10.0,
    "tests/test_c.py": 10.0,
    "tests/test_d.py": 10.0,
    "tests/test_e.py": 1.0,
}


def _items(spec: dict[str, int]) -> dict[str, list[str]]:
    """`{文件: 用例数}` → `{文件: [nodeid…]}`，nodeid 形状与 pytest 的一致。"""
    return {f: [f"{f}::test_{i}" for i in range(n)] for f, n in spec.items()}


def _all(items: dict[str, list[str]]) -> list[str]:
    return [n for ids in items.values() for n in ids]


# ---------------------------------------------------------------- 分配


def test_assignment_is_deterministic_and_greedy_by_weight():
    items = _items({f: 3 for f in W})
    p1 = shard.plan(items, W, 1, 2)
    p2 = shard.plan(items, W, 1, 2)
    assert p1 == p2
    # 最重的 a（100）独占一片，其余四个（31）在另一片：贪心放进当前最轻的
    assert p1.files == (("tests/test_a.py",), tuple(sorted(f for f in W if f != "tests/test_a.py")))
    assert p1.estimated_seconds == (100.0, 31.0)


def test_assignment_does_not_depend_on_collection_order():
    items = _items({f: 2 for f in W})
    reversed_items = dict(reversed(list(items.items())))
    a = shard.plan(items, W, 2, 2)
    b = shard.plan(reversed_items, W, 2, 2)
    assert a.files == b.files
    assert a.estimated_seconds == b.estimated_seconds
    assert [set(s) for s in a.nodeids] == [set(s) for s in b.nodeids]


def test_ties_go_to_the_lower_shard_then_by_path():
    weights = {"tests/test_x.py": 5.0, "tests/test_y.py": 5.0, "tests/test_z.py": 5.0}
    items = _items({f: 1 for f in weights})
    p = shard.plan(items, weights, 1, 2)
    # 三个同重：x → 片 1（同轻按片号小的），y → 片 2，z → 片 1（片 1 与片 2 同重，片号小的）
    assert p.files == (("tests/test_x.py", "tests/test_z.py"), ("tests/test_y.py",))


def test_a_file_is_never_split_across_shards():
    items = _items({f: 7 for f in W})
    p = shard.plan(items, W, 1, 3)
    for f, ids in items.items():
        homes = {i for i, s in enumerate(p.nodeids) if set(ids) & set(s)}
        assert len(homes) == 1, f"{f} 被拆到了 {homes}"
        assert set(ids) <= set(p.nodeids[next(iter(homes))])


def test_nodeids_inside_a_shard_keep_collection_order():
    items = _items({"tests/test_b.py": 3, "tests/test_a.py": 2, "tests/test_c.py": 3})
    p = shard.plan(items, W, 1, 1)
    assert list(p.nodeids[0]) == _all(items)


def test_union_equals_full_set_and_shards_are_disjoint():
    items = _items({f: 4 for f in W})
    for shards in (1, 2, 3, 5):
        p = shard.plan(items, W, 1, shards)
        shard.verify(p, _all(items))  # 不抛
        union = [n for s in p.nodeids for n in s]
        assert sorted(union) == sorted(_all(items))
        assert len(set(union)) == len(union)
        assert all(p.nodeids), "有空片"


# ---------------------------------------------------------------- 默认权重


def test_default_weight_is_the_75th_percentile_nearest_rank():
    assert shard.default_weight({"a": 1.0, "b": 2.0, "c": 3.0, "d": 4.0}) == 3.0
    assert shard.default_weight({"a": 5.0}) == 5.0
    assert shard.default_weight({str(i): float(i) for i in range(1, 101)}) == 75.0


def test_unknown_files_get_the_default_weight_not_zero():
    items = _items({**{f: 1 for f in W}, "tests/test_new_heavy.py": 1})
    p = shard.plan(items, W, 1, 2)
    assert p.unknown_files == ("tests/test_new_heavy.py",)
    assert p.default_weight == 10.0  # p75 of [1, 10, 10, 10, 100]
    # 新文件按 10 估：a（100）独占；其余 31 + 10 = 41
    assert p.estimated_seconds == (100.0, 41.0)
    assert "tests/test_new_heavy.py" in p.files[1]


def test_default_weight_of_an_empty_table_is_an_error():
    with pytest.raises(shard.ShardError, match="为空"):
        shard.default_weight({})


# ---------------------------------------------------------------- 负例：参数


@pytest.mark.parametrize(
    "spec", ["3/2", "0/2", "1/0", "0/0", "abc", "", "1/", "/2", "1/2/3", "-1/2"]
)
def test_bad_shard_spec_is_rejected(spec):
    with pytest.raises(shard.ShardError):
        shard.parse_spec(spec)


@pytest.mark.parametrize("spec,expected", [("1/1", (1, 1)), ("2/2", (2, 2)), (" 1 / 3 ", (1, 3))])
def test_good_shard_spec(spec, expected):
    assert shard.parse_spec(spec) == expected


def test_zero_shards_is_rejected_by_assign_and_plan():
    with pytest.raises(shard.ShardError):
        shard.assign(["tests/test_a.py"], W, 0, 1.0)
    with pytest.raises(shard.ShardError):
        shard.plan(_items({"tests/test_a.py": 1}), W, 1, 0)


def test_shard_index_out_of_range_is_rejected_by_plan():
    with pytest.raises(shard.ShardError):
        shard.plan(_items({"tests/test_a.py": 1}), W, 3, 2)


# ---------------------------------------------------------------- 负例：自验


def test_empty_collection_is_an_error_not_an_empty_green_run():
    p = shard.plan({}, W, 1, 2)
    with pytest.raises(shard.ShardError, match="为空"):
        shard.verify(p, [])


def test_more_shards_than_files_is_an_error():
    items = _items({"tests/test_a.py": 5, "tests/test_b.py": 5})
    p = shard.plan(items, W, 1, 3)
    with pytest.raises(shard.ShardError, match=r"第 3/3 片为空"):
        shard.verify(p, _all(items))


def test_duplicate_nodeids_in_the_collection_are_rejected():
    items = _items({"tests/test_a.py": 2, "tests/test_b.py": 2})
    p = shard.plan(items, W, 1, 2)
    with pytest.raises(shard.ShardError, match="重复 nodeid"):
        shard.verify(p, _all(items) + ["tests/test_a.py::test_0"])


def test_a_plan_that_drops_a_file_fails_the_union_check():
    items = _items({f: 2 for f in W})
    p = shard.plan(items, W, 1, 2)
    dropped = shard.Plan(
        shard=p.shard,
        shards=p.shards,
        files=(p.files[0], tuple(f for f in p.files[1] if f != "tests/test_e.py")),
        nodeids=(
            p.nodeids[0],
            tuple(n for n in p.nodeids[1] if not n.startswith("tests/test_e.py")),
        ),
        estimated_seconds=p.estimated_seconds,
        default_weight=p.default_weight,
        unknown_files=p.unknown_files,
    )
    with pytest.raises(shard.ShardError, match="漏掉 2 条"):
        shard.verify(dropped, _all(items))


def test_a_plan_with_an_extra_nodeid_fails_the_union_check():
    items = _items({f: 2 for f in W})
    p = shard.plan(items, W, 1, 2)
    extra = shard.Plan(
        shard=p.shard,
        shards=p.shards,
        files=p.files,
        nodeids=(p.nodeids[0] + ("tests/test_ghost.py::test_0",), p.nodeids[1]),
        estimated_seconds=p.estimated_seconds,
        default_weight=p.default_weight,
        unknown_files=p.unknown_files,
    )
    with pytest.raises(shard.ShardError, match="多出 1 条"):
        shard.verify(extra, _all(items))


def test_overlapping_shards_fail_the_disjointness_check():
    items = _items({f: 2 for f in W})
    p = shard.plan(items, W, 1, 2)
    overlapping = shard.Plan(
        shard=p.shard,
        shards=p.shards,
        files=p.files,
        nodeids=(p.nodeids[0] + p.nodeids[1][:1], p.nodeids[1]),
        estimated_seconds=p.estimated_seconds,
        default_weight=p.default_weight,
        unknown_files=p.unknown_files,
    )
    # 计数上多了一条，但「并集 == 全集」本身仍成立——只有不交那条抓得到它
    with pytest.raises(shard.ShardError, match="交集"):
        shard.verify(overlapping, _all(items))


# ---------------------------------------------------------------- 负例：权重表


def _table(tmp_path: Path, body: str) -> Path:
    p = tmp_path / "w.json"
    p.write_text(body, encoding="utf-8")
    return p


_BAD_TABLES = {
    "bad_json": '{"source": "s", "measured": "m", "weights": {',
    "not_an_object": "[]",
    "no_provenance": '{"weights": {"tests/test_a.py": 1}}',
    "empty": '{"source": "s", "measured": "m", "weights": {}}',
    "weights_not_an_object": '{"source": "s", "measured": "m", "weights": []}',
    "negative": '{"source": "s", "measured": "m", "weights": {"tests/test_a.py": -1}}',
    "bool": '{"source": "s", "measured": "m", "weights": {"tests/test_a.py": true}}',
    "string": '{"source": "s", "measured": "m", "weights": {"tests/test_a.py": "1"}}',
    "nan": '{"source": "s", "measured": "m", "weights": {"tests/test_a.py": NaN}}',
    "inf": '{"source": "s", "measured": "m", "weights": {"tests/test_a.py": Infinity}}',
    "not_py": '{"source": "s", "measured": "m", "weights": {"tests/test_a": 1}}',
    "backslash": '{"source": "s", "measured": "m", "weights": {"tests\\\\test_a.py": 1}}',
    "absolute": '{"source": "s", "measured": "m", "weights": {"/abs/test_a.py": 1}}',
}


@pytest.mark.parametrize("why", list(_BAD_TABLES))
def test_bad_weight_tables_are_rejected(tmp_path, why):
    with pytest.raises(shard.ShardError):
        shard.load_weights(_table(tmp_path, _BAD_TABLES[why]))


def test_missing_weight_table_is_rejected(tmp_path):
    with pytest.raises(shard.ShardError, match="读不到"):
        shard.load_weights(tmp_path / "nope.json")


def test_a_good_weight_table_loads_as_floats(tmp_path):
    p = _table(
        tmp_path,
        '{"source": "s", "measured": "m", "weights": {"tests/test_a.py": 3, "tests/b/test_b.py": 0.5}}',
    )
    assert shard.load_weights(p) == {"tests/test_a.py": 3.0, "tests/b/test_b.py": 0.5}


@pytest.mark.parametrize(
    ("platform", "name"),
    [
        ("darwin", "shard_weights_macos.json"),
        ("linux", "shard_weights.json"),
        ("win32", "shard_weights.json"),
    ],
)
def test_only_macos_has_its_own_weight_table(platform, name):
    assert shard.weights_path(platform).name == name


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_the_real_weight_table_loads_and_says_where_it_came_from(platform):
    path = shard.weights_path(platform)
    table = shard.load_weights(path)
    assert len(table) >= 100, "真实权重表薄得可疑"
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert "durations_by_file.csv" in doc["source"] or "junit" in doc["source"]
    assert doc["measured"]
    assert shard.default_weight(table) > 0


# ---------------------------------------------------------------- 从 junit 重算


def test_weights_from_junit_sums_time_per_file_and_maps_classnames(tmp_path):
    (tmp_path / "tests" / "pkg").mkdir(parents=True)
    (tmp_path / "tests" / "test_one.py").write_text("", encoding="utf-8")
    (tmp_path / "tests" / "pkg" / "test_two.py").write_text("", encoding="utf-8")
    xml = tmp_path / "junit.xml"
    xml.write_text(
        '<testsuites><testsuite><testcase classname="tests.test_one" name="a" time="1.5"/>'
        '<testcase classname="tests.test_one.TestK" name="b" time="0.25"/>'
        '<testcase classname="tests.pkg.test_two" name="c" time="2"/>'
        "</testsuite></testsuites>",
        encoding="utf-8",
    )
    assert shard.weights_from_junit([xml], tmp_path) == {
        "tests/pkg/test_two.py": 2.0,
        "tests/test_one.py": 1.75,
    }


def test_weights_from_junit_maps_a_collection_level_entry_by_its_name(tmp_path):
    # 3.10 上 tests/test_mcp_registry.py 整模块 importorskip（没有 tomllib），pytest 在 junit 里
    # 记 `<testcase classname="" name="tests.test_mcp_registry">`：classname 空、模块在 name 里。
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_skipped_module.py").write_text("", encoding="utf-8")
    xml = tmp_path / "junit.xml"
    xml.write_text(
        '<testsuites><testsuite><testcase classname="" name="tests.test_skipped_module" time="0.000">'
        '<skipped message="collection skipped"/></testcase></testsuite></testsuites>',
        encoding="utf-8",
    )
    assert shard.weights_from_junit([xml], tmp_path) == {"tests/test_skipped_module.py": 0.0}


def test_weights_from_junit_refuses_an_empty_classname_whose_name_maps_to_no_file(tmp_path):
    xml = tmp_path / "junit.xml"
    xml.write_text(
        '<testsuites><testsuite><testcase classname="" name="tests.test_gone" time="0"/></testsuite></testsuites>',
        encoding="utf-8",
    )
    with pytest.raises(shard.ShardError, match="对不回"):
        shard.weights_from_junit([xml], tmp_path)


def test_weights_from_junit_refuses_a_classname_that_maps_to_no_file(tmp_path):
    xml = tmp_path / "junit.xml"
    xml.write_text(
        '<testsuites><testsuite><testcase classname="tests.test_gone" name="a" time="1"/></testsuite></testsuites>',
        encoding="utf-8",
    )
    with pytest.raises(shard.ShardError, match="对不回"):
        shard.weights_from_junit([xml], tmp_path)


def test_weights_from_junit_refuses_an_empty_junit(tmp_path):
    xml = tmp_path / "junit.xml"
    xml.write_text("<testsuites><testsuite/></testsuites>", encoding="utf-8")
    with pytest.raises(shard.ShardError, match="一条 testcase 都没有"):
        shard.weights_from_junit([xml], tmp_path)


def _junit(path: Path, cases: dict[str, float]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "".join(f'<testcase classname="{c}" name="x" time="{t}"/>' for c, t in cases.items())
    path.write_text(f"<testsuites><testsuite>{body}</testsuite></testsuites>", encoding="utf-8")
    return path


def test_median_weights_of_runs_takes_the_median_not_the_sum(tmp_path):
    """三次运行里一次特别慢：中位数不被它抬高；累加（旧入口）会。片内多份 junit 先按次累加。"""
    (tmp_path / "tests").mkdir()
    for name in ("test_a", "test_b", "test_new"):
        (tmp_path / "tests" / f"{name}.py").write_text("", encoding="utf-8")
    runs = [
        [
            _junit(tmp_path / "r1" / "s1" / "junit.xml", {"tests.test_a": 10}),
            _junit(tmp_path / "r1" / "s2" / "junit.xml", {"tests.test_b": 4}),
        ],
        [_junit(tmp_path / "r2" / "junit.xml", {"tests.test_a": 12, "tests.test_b": 5})],
        [
            _junit(
                tmp_path / "r3" / "junit.xml",
                {"tests.test_a": 90, "tests.test_b": 6, "tests.test_new": 3},
            )
        ],
    ]
    assert shard.median_weights_of_runs(runs, tmp_path) == {
        "tests/test_a.py": 12.0,  # 不是 (10+12+90)/3 或 112
        "tests/test_b.py": 5.0,
        "tests/test_new.py": 3.0,  # 只出现过一次：按出现过的那几次取
    }


def test_median_weights_of_runs_averages_the_middle_pair(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("", encoding="utf-8")
    runs = [
        [_junit(tmp_path / f"r{i}" / "junit.xml", {"tests.test_a": t})]
        for i, t in enumerate((2, 4, 6, 100))
    ]
    assert shard.median_weights_of_runs(runs, tmp_path) == {"tests/test_a.py": 5.0}


def test_main_from_junit_runs_writes_median_table(tmp_path, capsys):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_a.py").write_text("", encoding="utf-8")
    for i, t in enumerate((1, 3, 50)):
        _junit(tmp_path / f"run{i}" / "shard1" / "junit.xml", {"tests.test_a": t})
    rc = shard.main(
        [
            "--from-junit-runs",
            *(str(tmp_path / f"run{i}") for i in range(3)),
            "--root",
            str(tmp_path),
            "--source",
            "s",
            "--measured",
            "m",
        ]
    )
    assert rc == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["weights"] == {"tests/test_a.py": 3.0}
    assert "median" in doc["unit"]


def test_max_of_tables_takes_the_larger_value_and_keeps_one_sided_files():
    a = {"tests/test_a.py": 1.0, "tests/test_only_a.py": 7.0}
    b = {"tests/test_a.py": 9.5, "tests/test_only_b.py": 2.0}
    assert shard.max_of_tables([a, b]) == {
        "tests/test_a.py": 9.5,
        "tests/test_only_a.py": 7.0,
        "tests/test_only_b.py": 2.0,
    }


def test_max_of_tables_refuses_no_tables():
    with pytest.raises(shard.ShardError, match="一张表都没有"):
        shard.max_of_tables([])


def test_main_max_of_merges_tables_per_file(tmp_path, capsys):
    paths = []
    for name, w in (("a", {"tests/test_x.py": 3.0}), ("b", {"tests/test_x.py": 8.0})):
        p = tmp_path / f"{name}.json"
        p.write_text(
            json.dumps({"source": "s", "measured": "m", "unit": "u", "weights": w}),
            encoding="utf-8",
        )
        paths.append(str(p))
    assert shard.main(["--max-of", *paths, "--source", "s", "--measured", "m"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["weights"] == {"tests/test_x.py": 8.0}
    assert "max" in doc["unit"]


def test_main_from_junit_runs_refuses_a_run_without_junit(tmp_path):
    (tmp_path / "empty").mkdir()
    with pytest.raises(shard.ShardError, match="没有 junit.xml"):
        shard.main(
            ["--from-junit-runs", str(tmp_path / "empty"), "--source", "s", "--measured", "m"]
        )


# ---------------------------------------------------------------- conftest 那一层（真子进程）

_TWO_FILES = ("tests/test_aggregate_gate.py", "tests/test_pixel_compare.py")


def _pytest(*args: str) -> subprocess.CompletedProcess[str]:
    # 编码要钉**两侧**：这里 `encoding="utf-8"` 只钉了父进程的解码器；子进程在
    # Windows 上 stdout/stderr 是管道时退回 cp1252，pytest 把编不出的那一整行
    # `UsageError` 转成 `\uXXXX` 转义（PR #374 首跑 backend-platforms (windows, 2)
    # 就是这样红的：stderr 里是 `\u7247\u4e3a\u7a7a` 而不是「片为空」）。
    # `PYTHONIOENCODING=utf-8` 直接钉子进程两条流的编码（实测它优先于 UTF-8 模式：
    # `PYTHONUTF8=1 PYTHONIOENCODING=cp1252` 下 stderr 仍是 cp1252，所以只开 UTF-8
    # 模式挡不住外面带进来的 PYTHONIOENCODING）；`PYTHONUTF8=1` 一并带上，让
    # 文件系统 / 默认文本编码也不随区域走。与 tests/support/ 探针钉 stdout 是同一
    # 条纪律的另一半。本机复现 Windows 形状：父进程 `PYTHONIOENCODING=cp1252` 时
    # 这条用例在修复前红、修复后绿。
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", *args],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
        check=False,
    )


@pytest.mark.parametrize("spec", ["3/2", "0/2", "abc"])
def test_a_bad_shard_spec_is_a_usage_error_not_a_silent_full_run(spec):
    out = _pytest(f"--shard={spec}", "--collect-only", *_TWO_FILES)
    assert out.returncode == pytest.ExitCode.USAGE_ERROR, out.stdout + out.stderr
    assert f"--shard {spec}" in out.stderr


def test_more_shards_than_files_is_a_usage_error_not_an_empty_green_run():
    out = _pytest("--shard=1/3", "--collect-only", *_TWO_FILES)
    assert out.returncode == pytest.ExitCode.USAGE_ERROR, out.stdout + out.stderr
    assert "片为空" in out.stderr


def test_a_manifest_without_a_shard_is_a_usage_error(tmp_path):
    out = _pytest(f"--shard-manifest={tmp_path / 'm.json'}", "--collect-only", *_TWO_FILES)
    assert out.returncode == pytest.ExitCode.USAGE_ERROR, out.stdout + out.stderr
    assert not (tmp_path / "m.json").exists()


def test_two_shards_partition_the_collection_and_write_manifests(tmp_path):
    full = _pytest("--collect-only", *_TWO_FILES)
    assert full.returncode == 0, full.stdout + full.stderr
    full_ids = {ln for ln in full.stdout.splitlines() if "::" in ln}
    assert len(full_ids) > 2
    parts: list[set[str]] = []
    for k in (1, 2):
        out = _pytest(
            f"--shard={k}/2",
            f"--shard-manifest={tmp_path / f'm{k}.json'}",
            "--collect-only",
            *_TWO_FILES,
        )
        assert out.returncode == 0, out.stdout + out.stderr
        parts.append({ln for ln in out.stdout.splitlines() if "::" in ln})
        m = json.loads((tmp_path / f"m{k}.json").read_text(encoding="utf-8"))
        assert (m["shard"], m["shards"]) == (k, 2)
        assert m["nodeids_total"] == len(full_ids)
        assert m["files_total"] == 2 and m["files_selected"] == 1
        assert m["nodeids_selected"] == len(parts[-1])
        assert len(m["git_head"]) == 40 or m["git_head"] == "unknown"
        assert m["weights_source"] == f"tests/support/{shard.weights_path().name}"
    assert parts[0] | parts[1] == full_ids
    assert not (parts[0] & parts[1])
    assert parts[0] and parts[1]


def test_the_manifest_path_may_already_exist_when_written_with_equals(tmp_path):
    """`--shard-manifest=PATH`（`=` 形式）在 PATH **已存在**、且命令行**没有测试路径**时照样工作。

    这是 CI 命令的精确形状（`python -m pytest --shard=K/2 --shard-manifest=… ` 不带路径）。
    空格形式 `--shard-manifest PATH` 在这个形状下会被 pytest 的预解析当成「路径 PATH」去找
    conftest：PATH 存在 → 只加载它所在目录的 conftest → tests/conftest.py 没加载 →
    `unrecognized arguments`，rc 4。托管 runner 的 RUNNER_TEMP 每次是新的，CI 永远撞不上；
    本机第二次跑同一路径就撞——所以这里两种形式各跑一次，钉住 `=` 形式是活的、空格形式是坑。
    `-o testpaths=…` 只是把 collection 收窄到一个文件，不改变「命令行没有路径」这个前提。
    """
    manifest = tmp_path / "m.json"
    manifest.write_text("{}", encoding="utf-8")  # 已存在
    narrow = ("-o", f"testpaths={_TWO_FILES[0]}", "--collect-only")
    ok = _pytest("--shard=1/1", f"--shard-manifest={manifest}", *narrow)
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert json.loads(manifest.read_text(encoding="utf-8"))["shards"] == 1  # 被覆盖成真 manifest
    trap = _pytest("--shard", "1/1", "--shard-manifest", str(manifest), *narrow)
    assert trap.returncode == pytest.ExitCode.USAGE_ERROR, trap.stdout + trap.stderr
    assert "unrecognized arguments" in trap.stderr


# ---------------------------------------------------------------- 按组拆的不变式文件（#2498）

_INV = "tests/test_invariants_engine.py"


def test_split_units_name_exactly_the_invariant_groups():
    """份额表的组名 == INVARIANT_GROUPS 的组名：少一组，那组的用例会落到没有权重的单位上；
    多一组，权重被摊给一个永远空着的单位。"""
    from support.invariant_figures import INVARIANT_GROUPS

    assert set(shard.SPLIT_UNITS) == {_INV}
    assert set(shard.SPLIT_UNITS[_INV]) == set(INVARIANT_GROUPS)
    assert all(v > 0 for v in shard.SPLIT_UNITS[_INV].values())


def test_every_invariant_stem_maps_to_its_own_group_and_rest_goes_to_c():
    from support.invariant_figures import INVARIANT_GROUPS

    for group, stems in INVARIANT_GROUPS.items():
        for stem in stems:
            assert shard.invariant_group_of(stem, rest=False) == group
    assert shard.invariant_group_of(None, rest=True) == "c"
    # rest 标记优先于 stem（与 CI invariants 一步 `-m "not invariant_rest"` 的 a / b 组一致）
    assert shard.invariant_group_of("InvMix", rest=True) == "c"


@pytest.mark.parametrize("stem", [None, "NoSuchFigure"])
def test_an_invariant_case_without_a_known_group_is_an_error_not_a_guess(stem):
    with pytest.raises(shard.ShardError):
        shard.invariant_group_of(stem, rest=False)


def test_unit_weights_spread_the_split_file_by_share_and_keep_the_total():
    weights = {**W, _INV: 1400.0}
    units = shard.unit_weights(weights)
    assert _INV not in units
    split = {k: v for k, v in units.items() if k.startswith(f"{_INV}::")}
    assert set(split) == {shard.unit_key(_INV, g) for g in shard.SPLIT_UNITS[_INV]}
    assert sum(split.values()) == pytest.approx(1400.0)
    assert sum(units.values()) == pytest.approx(sum(weights.values()))
    # 其余文件原样
    assert {k: v for k, v in units.items() if k in W} == W


def test_unit_weights_leave_a_table_without_the_split_file_unchanged():
    assert shard.unit_weights(W) == W


def test_the_invariant_groups_land_on_different_shards():
    """主语是「这个文件不再整块压在一片上」：三组各自进了不同的片。"""
    weights = {**W, _INV: 1400.0}
    units = shard.unit_weights(weights)
    items = _items({f: 2 for f in W})
    for g in shard.SPLIT_UNITS[_INV]:
        key = shard.unit_key(_INV, g)
        items[key] = [f"{_INV}::test_x[{g}-{i}]" for i in range(3)]
    p = shard.plan(items, units, 1, 3, default=shard.default_weight(weights))
    homes = {
        g: next(i for i, s in enumerate(p.files) if shard.unit_key(_INV, g) in s)
        for g in shard.SPLIT_UNITS[_INV]
    }
    assert len(set(homes.values())) == 3, homes
    shard.verify(p, _all(items))


def test_an_explicit_default_weight_wins_over_the_table_percentile():
    items = _items({"tests/test_new.py": 1, **{f: 1 for f in W}})
    p = shard.plan(items, W, 1, 1, default=42.0)
    assert p.default_weight == 42.0
    assert p.unknown_files == ("tests/test_new.py",)


def test_sharding_the_invariant_file_partitions_it_by_figure_group(tmp_path):
    """真子进程：只收这一个文件、切 3 片。并集 == 全集、两两不交、每片非空，且每片的单位都是这个文件的组
    （按组隔开由 test_every_invariant_stem_maps_to_its_own_group_and_rest_goes_to_c 钉）。"""
    full = _pytest("--collect-only", _INV)
    assert full.returncode == 0, full.stdout + full.stderr
    full_ids = {ln for ln in full.stdout.splitlines() if "::" in ln}
    assert len(full_ids) > 50
    parts: list[set[str]] = []
    for k in (1, 2, 3):
        out = _pytest(
            f"--shard={k}/3",
            f"--shard-manifest={tmp_path / f'm{k}.json'}",
            "--collect-only",
            _INV,
        )
        assert out.returncode == 0, out.stdout + out.stderr
        parts.append({ln for ln in out.stdout.splitlines() if "::" in ln})
        m = json.loads((tmp_path / f"m{k}.json").read_text(encoding="utf-8"))
        assert m["selected_files"] and all(f.startswith(f"{_INV}::") for f in m["selected_files"])
    assert set().union(*parts) == full_ids
    assert all(not (a & b) for i, a in enumerate(parts) for b in parts[i + 1 :])
    assert all(parts)
