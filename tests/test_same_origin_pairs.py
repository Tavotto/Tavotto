"""严格同源对：机器可读索引（same-origin-pairs.json）与人读总表（same-origin-pairs.md）一致，
且 `scripts/dev/pair_impact.py` 能对真实历史 diff 点名漏掉的另一侧（ADR 0244 第二期 M 类）。

单一权威的取舍：总表（md）仍是人读全文与新增一对的入口，索引（json）是机器侧；两者不各维护一份，
由本文件钉一致——总表每一行都在索引里有且仅有一条（按 `doc_row` 开头对上），总表里点名的每个文件写法
都被该条登记的路径覆盖，索引里每条路径都真实存在。改了一边漏了另一边，这里当场红。
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "dev" / "pair_impact.py"


def _mod():
    spec = importlib.util.spec_from_file_location("tavotto_pair_impact_test", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


PI = _mod()
INDEX = json.loads(PI.INDEX.read_text(encoding="utf-8"))
PAIRS = INDEX["pairs"]


def _entry(**kw):
    base = {
        "id": "a",
        "doc_row": "row a",
        "authoritative": ["x/a.py"],
        "consumers": ["y/a.ts"],
        "entries": [],
        "checks": ["tests/test_a.py"],
        "allowed_diff": "无",
    }
    base.update(kw)
    return base


def _idx(*pairs):
    return {"schema_version": 1, "pairs": list(pairs)}


# ------------------------------------------------------------------ 索引 schema 与路径


def test_real_index_passes_schema():
    assert PI.validate_index(INDEX) == []


def test_allowed_diff_may_be_null_when_the_doc_names_no_exception():
    assert PI.validate_index(_idx(_entry(allowed_diff=None))) == []


def test_real_index_paths_all_exist():
    missing = [
        (p["id"], x) for p in PAIRS for k in PI.PATH_KEYS for x in p[k] if not (ROOT / x).is_file()
    ]
    assert not missing, missing


@pytest.mark.parametrize(
    "bad, needle",
    [
        (_idx(_entry(authoritative=[])), "authoritative 不能为空"),
        (_idx(_entry(consumers=[], checks=[])), "不能同时为空"),
        (_idx(_entry(), _entry(doc_row="row b")), "id 重复"),
        (_idx(_entry(), _entry(id="b")), "doc_row 重复"),
        (_idx(_entry(id="Bad Id")), "id 必须是"),
        (_idx(_entry(allowed_diff="")), "allowed_diff"),
        (_idx(_entry(consumers=["x/a.py"])), "同时是 authoritative 和 consumers"),
        (_idx(_entry(entries=["z/none.py"])), "entries 必须是两侧路径的子集"),
        (_idx(_entry(checks="tests/test_a.py")), "checks 必须是字符串数组"),
        ({"schema_version": 2, "pairs": [_entry()]}, "schema_version"),
        ({"schema_version": 1, "pairs": []}, "非空数组"),
    ],
)
def test_schema_rejects_malformed_entries(bad, needle):
    assert any(needle in p for p in PI.validate_index(bad)), PI.validate_index(bad)


def test_load_index_reports_missing_and_broken_files(tmp_path):
    with pytest.raises(PI.PairError, match="不存在"):
        PI.load_index(tmp_path / "none.json")
    broken = tmp_path / "b.json"
    broken.write_text("{not json", encoding="utf-8")
    with pytest.raises(PI.PairError, match="不是合法 JSON"):
        PI.load_index(broken)
    bad = tmp_path / "s.json"
    bad.write_text(json.dumps(_idx(_entry(authoritative=[]))), encoding="utf-8")
    with pytest.raises(PI.PairError, match="格式错"):
        PI.load_index(bad)


# ------------------------------------------------------------------ 文档与索引一致


def test_every_doc_row_has_exactly_one_index_entry():
    rows = PI.load_doc_rows()
    assert len(rows) >= 100  # 解析没把表读丢
    for r in rows:
        owners = [p["id"] for p in PAIRS if r["first"].startswith(p["doc_row"])]
        assert len(owners) == 1, f"总表这一行在索引里有 {len(owners)} 条登记：{r['first'][:60]}"


def test_every_index_entry_points_at_a_doc_row():
    firsts = [r["first"] for r in PI.load_doc_rows()]
    orphans = [p["id"] for p in PAIRS if not any(f.startswith(p["doc_row"]) for f in firsts)]
    assert not orphans, f"索引里有总表已不存在的条目：{orphans}"
    assert len(PAIRS) == len(firsts)


def test_doc_row_paths_are_covered_by_the_entry():
    """总表里点名的每个文件写法，都得在该条登记的路径里找到——总表加了一个文件而索引没跟，这里红。"""
    uncovered = []
    for r in PI.load_doc_rows():
        entry = next(p for p in PAIRS if r["first"].startswith(p["doc_row"]))
        paths = entry["authoritative"] + entry["consumers"] + entry["checks"]
        for t in r["tokens"]:
            if t in entry.get("ignore_tokens", []):
                continue
            if not any(PI.token_hits(t, x) for x in paths):
                uncovered.append((entry["id"], t))
    assert not uncovered, uncovered


def test_ignore_tokens_are_really_in_the_doc():
    """`ignore_tokens` 是登记在案的豁免（如别的仓库里的文件），不许留已失效的。"""
    tokens = {t for r in PI.load_doc_rows() for t in r["tokens"]}
    stale = [(p["id"], t) for p in PAIRS for t in p.get("ignore_tokens", []) if t not in tokens]
    assert not stale, stale


# ------------------------------------------------------------------ analyze / commands


def test_analyze_names_the_untouched_other_side_and_checks():
    pairs = [_entry(checks=["tests/test_a.py", "web/src/lib/a.test.ts"])]
    (h,) = PI.analyze(pairs, ["x/a.py"])
    assert h["changed"]["authoritative"] == ["x/a.py"]
    assert h["untouched"]["consumers"] == ["y/a.ts"]
    assert h["other_side_untouched"] is True
    assert h["commands"] == [
        "python3 -m pytest tests/test_a.py -q",
        "NODE_OPTIONS=--no-experimental-webstorage pnpm --dir web exec vitest run src/lib/a.test.ts",
    ]


def test_both_sides_changed_is_not_flagged_and_unlisted_file_is_ignored():
    pairs = [_entry()]
    (h,) = PI.analyze(pairs, ["x/a.py", "y/a.ts"])
    assert h["other_side_untouched"] is False
    assert PI.analyze(pairs, ["somewhere/else.py"]) == []


def test_guard_only_change_hits_but_is_not_an_untouched_side_warning():
    (h,) = PI.analyze([_entry()], ["tests/test_a.py"])
    assert h["changed"]["checks"] == ["tests/test_a.py"] and h["other_side_untouched"] is False


def test_commands_cover_rust_and_skip_golden_data():
    cmds = PI.commands_for(
        [
            "tests/golden/v.json",
            "src-tauri/src/main.rs",
            "workerd/src/worker.rs",
            "tests/test_b.py",
            "tests/test_a.py",
        ]
    )
    assert cmds == [
        "python3 -m pytest tests/test_a.py tests/test_b.py -q",
        "cargo test --manifest-path src-tauri/Cargo.toml",
        "cargo test --manifest-path workerd/Cargo.toml",
    ]


def test_render_caps_detail_but_keeps_every_id():
    pairs = [
        _entry(id=f"p{i}", doc_row=f"row {i}", authoritative=["x/shared.py"]) for i in range(20)
    ]
    text = PI.render(PI.analyze(pairs, ["x/shared.py"]), cap=3)
    assert text.count("## [") == 3 and "另有 17 对未详列" in text and "p19" in text


# ------------------------------------------------------------------ 真实历史 diff


CASES = json.loads((ROOT / "tests/fixtures/pair_impact_prs.json").read_text(encoding="utf-8"))[
    "cases"
]


@pytest.mark.parametrize("case", CASES, ids=[f"pr{c['pr']}" for c in CASES])
def test_historic_pr_names_the_side_it_did_not_touch(case):
    hits = {h["id"]: h for h in PI.analyze(PAIRS, case["files"])}
    h = hits[case["pair"]]
    assert h["other_side_untouched"] is True
    named = h["untouched"]["authoritative"] + h["untouched"]["consumers"]
    for want in case["expect_untouched"]:
        assert want in named, (case["pr"], want, named)
    assert h["commands"], "命中一对就要给出该跑的检查命令"
    # 这些 PR 当时没碰另一侧：它不能出现在「本次改到的」里
    for want in case["expect_untouched"]:
        assert want not in sum(h["changed"].values(), [])


# ------------------------------------------------------------------ CLI


def test_cli_prints_hint_and_always_exits_zero(capsys):
    assert PI.main(["src/tavotto/engine/pool.py"]) == 0
    out = capsys.readouterr().out
    assert "web/src/lib/renderPurpose.ts" in out and "不是必须改" in out
    assert PI.main(["README.md"]) == 0
    assert "没有命中" in capsys.readouterr().out


def test_cli_json_and_bad_index(tmp_path, capsys):
    assert PI.main(["--json", "pyproject.toml"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert any(h["id"] == "pyproject" for h in data["hits"])
    assert PI.main(["--index", str(tmp_path / "x.json"), "a.py"]) == 2


def test_cli_default_diff_needs_a_real_base(tmp_path, capsys):
    import subprocess

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    assert PI.main(["--repo", str(tmp_path), "--base", "nope"]) == 2
    assert "git diff" in capsys.readouterr().err


def test_pre_review_and_pair_impact_agree_on_a_diff():
    """pre_review 不自带匹配逻辑：同一份改动清单，两边点名的对一致。"""
    spec = importlib.util.spec_from_file_location(
        "tavotto_pre_review_t", ROOT / "scripts/dev/pre_review.py"
    )
    assert spec and spec.loader
    pr = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = pr
    spec.loader.exec_module(pr)
    files = ["src/tavotto/engine/pool.py", "web/src/lib/api.ts"]
    a = sorted(h["id"] for h in PI.analyze(PAIRS, files))
    b = sorted(h["id"] for h in pr.match_pairs(pr.load_pairs(pr.PAIRS), files))
    assert a == b and a
