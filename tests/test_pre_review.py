"""`scripts/dev/pre_review.py`：评审前自查包（prepare / verify）。

用临时 git 仓库造 diff，不碰网络。钉住：五类风险各有正例（会点名）与反例（不该点名）、
改名 / 删除被识别、新增异步写状态在「以前没出过问题的新目录」里也点名（看内容不只看路径）、
同源对命中、packet 记 SHA 且 head 变了 verify 就红、缺输入（非 git 仓库、base 不存在、空 diff、
文件缺失）绝不报通过。
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "dev" / "pre_review.py"


def _mod():
    spec = importlib.util.spec_from_file_location("tavotto_pre_review", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


PR = _mod()


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout.strip()


def _commit(repo: Path, files: dict[str, str | None], msg: str) -> str:
    for rel, text in files.items():
        p = repo / rel
        if text is None:
            _git(repo, "rm", "-q", "-f", rel)
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        _git(repo, "add", rel)
    _git(repo, "commit", "-q", "-m", msg)
    return _git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "r"
    r.mkdir()
    _git(r, "init", "-q", "-b", "main")
    return r


def _run(repo: Path, out: Path, *extra: str, base: str = "base") -> int:
    return PR.main(
        [
            "prepare",
            "--repo",
            str(repo),
            "--base",
            base,
            "--head",
            "HEAD",
            "--out",
            str(out),
            *extra,
        ]
    )


def _prepare(repo: Path, tmp_path: Path, **kw) -> dict:
    out = tmp_path / "out"
    assert _run(repo, out, **kw) == 0
    return json.loads((out / "packet.json").read_text(encoding="utf-8"))


def _risks(packet: dict) -> set[str]:
    return {r["id"] for r in packet["risks"]}


def _two_commits(repo: Path, before: dict, after: dict) -> None:
    _commit(repo, before, "base")
    _git(repo, "tag", "base")
    _commit(repo, after, "feature")


# ------------------------------------------------------------------ 五类：正例与反例

POSITIVE = {
    "F": (
        "src/pkg/store.py",
        "x = 1\n",
        "import os\n\ndef save_all(items):\n    os.replace('a.tmp', 'a')\n",
    ),
    "C": (
        "web/src/newarea/loader.ts",  # 以前没有出过问题的新目录：只看内容也要点名
        "export const a = 1;\n",
        "export async function load(id: string) {\n  const r = await fetch(id);\n  state.value = r;\n}\n",
    ),
    "M": (
        "web/src/lib/api.ts",
        "export interface Fact { a: number }\n",
        "export interface Fact { a: number; b: string }\n",
    ),
    "T": (
        "tests/test_thing.py",
        "def test_a():\n    assert 1\n",
        "def test_a():\n    assert 1\n\n\ndef test_b():\n    assert 2\n",
    ),
    "U": (
        "src/pkg/pick.py",
        "x = 1\n",
        "def choose(sel):\n    return sel or recommend_default()\n",
    ),
}


@pytest.mark.parametrize("rid", sorted(POSITIVE))
def test_each_class_named_on_positive_diff(repo, tmp_path, rid):
    path, before, after = POSITIVE[rid]
    _two_commits(repo, {path: before}, {path: after})
    packet = _prepare(repo, tmp_path)
    assert rid in _risks(packet)
    risk = next(r for r in packet["risks"] if r["id"] == rid)
    assert risk["patterns"], "每类风险都要点名 M-xx"
    assert all(p["rule"] and p["check"] for p in risk["patterns"])  # 正文来自 lessons.load_patterns
    assert any(c["check_id"] == rid for c in packet["checks"])


# 反例：同一类的「看起来像但不该点名」，以及纯文档 / 纯注释改动
NEGATIVE = {
    "F": (
        "src/pkg/calc.py",
        "def add(a, b):\n    return a + b\n",
        "def add(a, b):\n    return b + a\n",
    ),
    "C": (
        "src/pkg/calc.py",
        "def add(a, b):\n    return a + b\n",
        "def add(a, b):\n    return b + a\n",
    ),
    "M": (
        "src/pkg/calc.py",
        "def add(a, b):\n    x = 1\n    return a + b\n",
        "def add(a, b):\n    x = 2\n    return a + b\n",
    ),
    "T": (
        "src/pkg/calc.py",
        "def add(a, b):\n    return a + b\n",
        "def add(a, b):\n    return b + a\n",
    ),
    "U": (
        "src/pkg/calc.py",
        "def add(a, b):\n    return a + b\n",
        "def add(a, b):\n    return b + a\n",
    ),
}


@pytest.mark.parametrize("rid", sorted(NEGATIVE))
def test_each_class_not_named_on_unrelated_diff(repo, tmp_path, rid):
    path, before, after = NEGATIVE[rid]
    _two_commits(repo, {path: before}, {path: after})
    assert rid not in _risks(_prepare(repo, tmp_path))


def test_test_file_only_triggers_T_not_product_classes(repo, tmp_path):
    # 测试里的 await / 默认值不是产品行为：只点名 T
    _two_commits(
        repo,
        {"web/src/a.test.ts": "it('a', () => {});\n"},
        {
            "web/src/a.test.ts": "it('a', async () => {\n  await go();\n  const defaultValue = 1;\n});\n"
        },
    )
    assert _risks(_prepare(repo, tmp_path)) == {"T"}


def test_docs_only_diff_names_nothing(repo, tmp_path):
    _two_commits(repo, {"docs/a.md": "a\n"}, {"docs/a.md": "async await default\n"})
    packet = _prepare(repo, tmp_path)
    assert packet["risks"] == [] and packet["checks"] == []
    md = (tmp_path / "out" / "packet.md").read_text(encoding="utf-8")
    assert "没有命中任何风险类" in md


# ------------------------------------------------------------------ 消费点 / 改名 / 删除 / 同源对


def test_changed_symbol_lists_consumers_outside_diff(repo, tmp_path):
    _two_commits(
        repo,
        {
            "src/pkg/mod.py": "def parse_spec(x):\n    return x\n",
            "src/pkg/user.py": "from mod import parse_spec\nparse_spec(1)\n",
        },
        {"src/pkg/mod.py": "def parse_spec(x, strict):\n    return x\n"},
    )
    packet = _prepare(repo, tmp_path)
    sym = next(s for s in packet["symbols"] if s["name"] == "parse_spec")
    assert sym["kind"] == "def-changed"
    assert {c["path"] for c in sym["consumers"]["shown"]} == {"src/pkg/user.py"}
    assert "M" in _risks(packet)


def test_body_only_change_is_not_a_consumer_trigger(repo, tmp_path):
    _two_commits(
        repo,
        {
            "src/pkg/mod.py": "def parse_spec(x):\n    y = 1\n    return x\n",
            "src/pkg/user.py": "parse_spec(1)\n",
        },
        {"src/pkg/mod.py": "def parse_spec(x):\n    y = 2\n    return x\n"},
    )
    packet = _prepare(repo, tmp_path)
    assert "M" not in _risks(packet)
    assert [s["kind"] for s in packet["symbols"] if s["name"] == "parse_spec"] == ["body"]


def test_rename_is_recognized_and_old_module_consumers_listed(repo, tmp_path):
    body = "def helper_fn(x):\n    return x\n"
    _commit(repo, {"src/pkg/oldname.py": body, "src/pkg/use.py": "import oldname\n"}, "base")
    _git(repo, "tag", "base")
    _git(repo, "mv", "src/pkg/oldname.py", "src/pkg/newname.py")
    _git(repo, "commit", "-q", "-m", "rename")
    packet = _prepare(repo, tmp_path)
    f = next(f for f in packet["files"] if f["path"] == "src/pkg/newname.py")
    assert (f["status"], f["old_path"]) == ("R", "src/pkg/oldname.py")
    mod = next(s for s in packet["symbols"] if s["kind"] == "module")
    assert mod["name"] == "oldname"
    assert {c["path"] for c in mod["consumers"]["shown"]} == {"src/pkg/use.py"}
    assert "M" in _risks(packet)


def test_deleted_file_is_recognized_and_its_symbols_get_consumers(repo, tmp_path):
    _two_commits(
        repo,
        {"src/pkg/gone.py": "def vanish_fn():\n    return 1\n", "src/pkg/use.py": "vanish_fn()\n"},
        {"src/pkg/gone.py": None},
    )
    packet = _prepare(repo, tmp_path)
    assert [f["status"] for f in packet["files"]] == ["D"]
    assert any(s["name"] == "vanish_fn" and s["consumers"]["count"] == 1 for s in packet["symbols"])
    assert "M" in _risks(packet)


def _pair(pid, row, auth, cons, checks):
    return {
        "id": pid,
        "doc_row": row,
        "authoritative": auth,
        "consumers": cons,
        "entries": [],
        "checks": checks,
        "allowed_diff": "测试夹具",
    }


def _pairs_index(tmp_path: Path, pairs: list[dict]) -> Path:
    p = tmp_path / "pairs.json"
    p.write_text(
        json.dumps({"schema_version": 1, "pairs": pairs}, ensure_ascii=False), encoding="utf-8"
    )
    return p


def test_same_origin_pair_hit_by_either_side_or_guard(repo, tmp_path):
    pairs = _pairs_index(
        tmp_path,
        [
            _pair(
                "foo",
                "`engine/foo.py` ↔ `web/src/lib/foo.ts`",
                ["src/tavotto/engine/foo.py"],
                ["web/src/lib/foo.ts"],
                ["tests/golden/foo_vectors.json"],
            ),
            _pair(
                "bar",
                "`engine/bar.py` ↔ `web/src/lib/bar.ts`",
                ["src/tavotto/engine/bar.py"],
                ["web/src/lib/bar.ts"],
                ["tests/test_bar.py"],
            ),
        ],
    )
    _two_commits(
        repo,
        {"src/tavotto/engine/foo.py": "A = 1\n"},
        {"src/tavotto/engine/foo.py": "A = 1\n# touch\n"},
    )
    out = tmp_path / "o2"
    assert _run(repo, out, "--pairs", str(pairs)) == 0
    packet = json.loads((out / "packet.json").read_text(encoding="utf-8"))
    assert [p["label"].split("`")[1] for p in packet["pairs"]] == ["engine/foo.py"]
    assert packet["pairs"][0]["changed_sides"] == ["src/tavotto/engine/foo.py"]
    # 另一侧没碰到：packet 点名它，并给出看护的检查命令（只提示，不要求改）
    assert packet["pairs"][0]["untouched"]["consumers"] == ["web/src/lib/foo.ts"]
    assert packet["pairs"][0]["other_side_untouched"] is True
    assert "M" in _risks(packet)
    # 只改看护用例也点名这一行
    _commit(repo, {"tests/test_bar.py": "def test_b():\n    assert 1\n"}, "guard")
    out = tmp_path / "o2g"
    assert (
        PR.main(
            [
                "prepare",
                "--repo",
                str(repo),
                "--base",
                "HEAD~1",
                "--head",
                "HEAD",
                "--out",
                str(out),
                "--pairs",
                str(pairs),
            ]
        )
        == 0
    )
    g = json.loads((out / "packet.json").read_text(encoding="utf-8"))
    assert g["pairs"][0]["changed_guards"] == ["tests/test_bar.py"] and "M" in _risks(g)
    assert g["pairs"][0]["commands"] == ["python3 -m pytest tests/test_bar.py -q"]


def test_no_pair_hit_for_unlisted_file(repo, tmp_path):
    pairs = _pairs_index(
        tmp_path,
        [
            _pair(
                "foo",
                "`engine/foo.py` ↔ `web/foo.ts`",
                ["src/tavotto/engine/foo.py"],
                ["web/foo.ts"],
                ["tests/test_foo.py"],
            )
        ],
    )
    _two_commits(repo, {"src/other/x.py": "a = 1\n"}, {"src/other/x.py": "a = 2\n"})
    out = tmp_path / "o3"
    assert _run(repo, out, "--pairs", str(pairs)) == 0
    assert json.loads((out / "packet.json").read_text(encoding="utf-8"))["pairs"] == []


# ------------------------------------------------------------------ packet 内容与路由一致性


def test_packet_records_shas_and_md_has_one_ask_per_risk(repo, tmp_path):
    path, before, after = POSITIVE["C"]
    base = _commit(repo, {path: before}, "base")
    _git(repo, "tag", "base")
    head = _commit(repo, {path: after}, "feature")
    packet = _prepare(repo, tmp_path)
    assert (packet["base_sha"], packet["head_sha"]) == (base, head)
    md = (tmp_path / "out" / "packet.md").read_text(encoding="utf-8")
    for r in packet["risks"]:
        assert f"## {r['id']} " in md and r["prove"] in md and r["verify"] in md


def test_route_naming_unknown_pattern_fails_loud(repo, tmp_path):
    routes = json.loads(PR.ROUTES.read_text(encoding="utf-8"))
    routes["risks"]["C"]["patterns"] = ["M-99"]
    bad = tmp_path / "routes.json"
    bad.write_text(json.dumps(routes), encoding="utf-8")
    _two_commits(repo, {"a.py": "x = 1\n"}, {"a.py": "x = 2\n"})
    assert _run(repo, tmp_path / "o", "--routes", str(bad)) == 2


def test_real_routes_only_name_existing_patterns():
    routes = PR.load_routes(PR.ROUTES)
    ids = {p.id for p in PR.L.load_patterns()}
    assert {pid for r in routes["risks"].values() for pid in r["patterns"]} <= ids


def test_focus_folds_but_never_drops(repo, tmp_path):
    # 一次命中五类：重点只列前 N 条，其余折叠，但 json 里每类风险与每条 M-xx 都在
    files = {p: b for p, b, _ in POSITIVE.values()}
    _commit(repo, files, "base")
    _git(repo, "tag", "base")
    _commit(repo, {p: a for p, _, a in POSITIVE.values()}, "feature")
    packet = _prepare(repo, tmp_path)
    assert _risks(packet) == set("FCMTU")
    focus, rest = PR.focus_patterns(packet)
    assert len(focus) == packet["focus_patterns"] and rest
    named = {p["id"] for r in packet["risks"] for p in r["patterns"]}
    assert named == {p["id"] for p in focus + rest}


# ------------------------------------------------------------------ 缺输入不报通过


def test_not_a_git_repo_errors(tmp_path):
    d = tmp_path / "plain"
    d.mkdir()
    assert _run(d, tmp_path / "o") == 2
    assert not (tmp_path / "o" / "packet.json").exists()


def test_missing_base_errors(repo, tmp_path):
    _commit(repo, {"a.py": "x = 1\n"}, "c1")
    assert _run(repo, tmp_path / "o", base="origin/main") == 2
    assert not (tmp_path / "o" / "packet.json").exists()


def test_empty_diff_errors(repo, tmp_path):
    _two_commits(repo, {"a.py": "x = 1\n"}, {"b.py": "y = 1\n"})
    # base 就是 HEAD：没有任何改动
    out = tmp_path / "o"
    assert (
        PR.main(
            ["prepare", "--repo", str(repo), "--base", "HEAD", "--head", "HEAD", "--out", str(out)]
        )
        == 2
    )
    assert not (out / "packet.json").exists()


# ------------------------------------------------------------------ verify


def _packet_with_risks(repo: Path, tmp_path: Path) -> tuple[Path, dict]:
    files = {
        p: b
        for p, b, _ in POSITIVE.values()
        if p in ("web/src/newarea/loader.ts", "tests/test_thing.py")
    }
    _commit(repo, files, "base")
    _git(repo, "tag", "base")
    _commit(repo, {p: a for p, b, a in POSITIVE.values() if p in files}, "feature")
    out = tmp_path / "out"
    assert _run(repo, out) == 0
    return out / "packet.json", json.loads((out / "packet.json").read_text(encoding="utf-8"))


def _good_findings(packet: dict) -> dict:
    return {
        "packet_head": packet["head_sha"],
        "findings": [
            {
                "check_id": c["check_id"],
                "status": "verified",
                "evidence": {"tests": ["tests/x.py::test_y"]},
            }
            for c in packet["checks"]
        ],
    }


def _verify(repo: Path, packet_path: Path, findings, tmp_path: Path) -> int:
    resp = tmp_path / "findings.json"
    resp.write_text(json.dumps(findings), encoding="utf-8")
    return PR.main(
        ["verify", "--packet", str(packet_path), "--response", str(resp), "--repo", str(repo)]
    )


def test_verify_passes_complete_answer(repo, tmp_path):
    pp, packet = _packet_with_risks(repo, tmp_path)
    assert {c["check_id"] for c in packet["checks"]} == {"C", "T"}
    assert _verify(repo, pp, _good_findings(packet), tmp_path) == 0


def test_verify_fails_when_head_moved(repo, tmp_path):
    pp, packet = _packet_with_risks(repo, tmp_path)
    _commit(repo, {"extra.txt": "x\n"}, "later")
    assert _verify(repo, pp, _good_findings(packet), tmp_path) == 1


def test_verify_fails_on_missing_check(repo, tmp_path):
    pp, packet = _packet_with_risks(repo, tmp_path)
    f = _good_findings(packet)
    f["findings"].pop()
    assert _verify(repo, pp, f, tmp_path) == 1


@pytest.mark.parametrize(
    "mutate",
    [
        lambda f: f.update(status="verified", evidence={}),  # 无证据
        lambda f: f.update(status="verified", evidence={"tests": [" "]}),
        lambda f: f.update(status="not_applicable"),  # 无理由
        lambda f: f.update(status="not_applicable", reason="无"),
        lambda f: f.update(status="problem_open"),
        lambda f: f.update(status="problem_fixed"),  # 无修复提交
        lambda f: f.update(status="problem_fixed", fix_commit="0" * 40, evidence={"tests": ["t"]}),
        lambda f: f.update(status="bogus"),
    ],
)
def test_verify_rejects_hollow_answers(repo, tmp_path, mutate):
    pp, packet = _packet_with_risks(repo, tmp_path)
    f = _good_findings(packet)
    mutate(f["findings"][0])
    assert _verify(repo, pp, f, tmp_path) == 1


def test_verify_rejects_unknown_and_duplicate_ids(repo, tmp_path):
    pp, packet = _packet_with_risks(repo, tmp_path)
    f = _good_findings(packet)
    f["findings"].append({"check_id": "Z", "status": "verified", "evidence": {"command": "x"}})
    assert _verify(repo, pp, f, tmp_path) == 1
    g = _good_findings(packet)
    g["findings"].append(dict(g["findings"][0]))
    assert _verify(repo, pp, g, tmp_path) == 1


def test_verify_accepts_not_applicable_with_reason_and_fix_in_range(repo, tmp_path):
    pp, packet = _packet_with_risks(repo, tmp_path)
    f = _good_findings(packet)
    f["findings"][0] = {
        "check_id": f["findings"][0]["check_id"],
        "status": "not_applicable",
        "reason": "只改了注释，未触及状态写入",
    }
    f["findings"][1] = {
        "check_id": f["findings"][1]["check_id"],
        "status": "problem_fixed",
        "fix_commit": packet["head_sha"],
        "evidence": {"command": "pytest tests/test_thing.py"},
    }
    assert _verify(repo, pp, f, tmp_path) == 0


def test_verify_rejects_fix_commit_outside_range(repo, tmp_path):
    pp, packet = _packet_with_risks(repo, tmp_path)
    f = _good_findings(packet)
    f["findings"][0] = {
        "check_id": f["findings"][0]["check_id"],
        "status": "problem_fixed",
        "fix_commit": packet["base_sha"],  # base 自己不在 base..head 里
        "evidence": {"command": "x"},
    }
    assert _verify(repo, pp, f, tmp_path) == 1


def test_verify_missing_or_broken_inputs_never_pass(repo, tmp_path):
    pp, packet = _packet_with_risks(repo, tmp_path)
    nowhere = tmp_path / "nope.json"
    assert PR.main(["verify", "--packet", str(pp), "--response", str(nowhere)]) == 2
    assert PR.main(["verify", "--packet", str(nowhere), "--response", str(pp)]) == 2
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    assert PR.main(["verify", "--packet", str(pp), "--response", str(bad)]) == 2
    assert PR.main(["verify", "--packet", str(bad), "--response", str(pp)]) == 2
    # 回答里没有 findings 数组
    assert _verify(repo, pp, {"packet_head": packet["head_sha"]}, tmp_path) == 2


def test_cli_runs_under_isolated_python(repo, tmp_path):
    """`python3 -I` 不带脚本目录进 sys.path：同目录导入写错会在这里才红。"""
    _two_commits(repo, {"a.py": "x = 1\n"}, {"a.py": "async def f():\n    await g()\n"})
    out = tmp_path / "o"
    r = subprocess.run(
        [
            sys.executable,
            "-I",
            str(SCRIPT),
            "prepare",
            "--repo",
            str(repo),
            "--base",
            "base",
            "--out",
            str(out),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert r.returncode == 0, r.stderr
    assert (out / "packet.json").is_file() and (out / "packet.md").is_file()


def test_pre_review_has_no_matching_logic_of_its_own(monkeypatch):
    """别留两套匹配逻辑（ADR 0244 第二期）：同源对的解析与命中都交给 pair_impact.py，pre_review 只做适配。

    按行为验，不按源码字符串：把 pair_impact 的 load_index / analyze 换成桩，pre_review 的结果必须
    完全由桩决定——桩说命中哪对就是哪对（哪怕改动文件与那对毫不相干），桩说不命中就一对也没有。
    """
    sentinel = [
        {
            "id": "stub",
            "doc_row": "stub",
            "authoritative": ["only/in/stub.py"],
            "consumers": ["only/in/stub.ts"],
            "entries": [],
            "checks": [],
            "allowed_diff": None,
        }
    ]
    loaded = []
    monkeypatch.setattr(PR.PI, "load_index", lambda path: loaded.append(path) or sentinel)
    assert PR.load_pairs(PR.PAIRS) is sentinel and loaded == [PR.PAIRS]

    calls = []

    def fake_analyze(pairs, paths):
        calls.append((pairs, list(paths)))
        return [
            {
                "id": "stub",
                "changed": {"authoritative": ["only/in/stub.py"], "consumers": [], "checks": []},
            }
        ]

    monkeypatch.setattr(PR.PI, "analyze", fake_analyze)
    hits = PR.match_pairs(sentinel, ["unrelated/file.md"])
    assert calls == [(sentinel, ["unrelated/file.md"])]
    assert [h["id"] for h in hits] == ["stub"]
    assert hits[0]["changed_sides"] == ["only/in/stub.py"]

    monkeypatch.setattr(PR.PI, "analyze", lambda pairs, paths: [])
    assert PR.match_pairs(sentinel, ["only/in/stub.py"]) == []
    assert PR.PAIRS.name == "same-origin-pairs.json"


def test_real_registry_resolves_module_qualified_sides():
    """对着仓库真实的同源对索引：改 engine/changeplan.py / deprepair.py / pyproject.toml 都能点名到对应的对。"""
    pairs = PR.load_pairs(PR.PAIRS)
    for f in (
        "src/tavotto/engine/changeplan.py",
        "src/tavotto/engine/deprepair.py",
        "pyproject.toml",
    ):
        assert PR.match_pairs(pairs, [f]), f
