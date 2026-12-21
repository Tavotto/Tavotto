"""「难看但真实」样例包（`tests/fixtures/ugly_real/`）的轻量看护。

三件事，都不需要整套应用：

* 清单与 README 同步：`generate.SAMPLES` 里每个样例都在 README 表里有一行（反引号里写 id），README 里没有悬空的 id；
* 该渲染的脚本真的经 worker 渲染出来，该失败的脚本以对的原因失败（没有带科学栈的解释器就跳过，同 `test_specfix_real.py`）；
* 每份 CSV（含空文件、GBK、两张表……）走数据扫描入口（`walk_data_files` + `read_text_table`，`/api/ai/data-files` 同一条）不抛异常。
"""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from tavotto.engine import ai_data_figure as adf, pool as engine_pool

KIT = Path(__file__).resolve().parent / "fixtures" / "ugly_real"
README = KIT / "README.md"


def _load_generate():
    spec = importlib.util.spec_from_file_location("ugly_real_generate", KIT / "generate.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # dataclass 要按模块名找回自己
    spec.loader.exec_module(mod)
    return mod


gen = _load_generate()


def _worker_python():
    try:
        return engine_pool.find_worker_python()
    except engine_pool.WorkerError:
        return None


WORKER_PY = _worker_python()
needs_worker = pytest.mark.skipif(WORKER_PY is None, reason="没有带科学栈的解释器，跳过真渲染用例")


def _readme_ids() -> set[str]:
    return set(re.findall(r"^\|\s*`([^`]+)`", README.read_text(encoding="utf-8"), flags=re.M))


def test_readme_lists_every_sample_and_nothing_else():
    listed = _readme_ids()
    ids = {s.id for s in gen.SAMPLES}
    assert ids - listed == set(), f"README 缺这些样例的行：{sorted(ids - listed)}"
    assert listed - ids == set(), f"README 里有清单没有的 id：{sorted(listed - ids)}"


def test_every_readme_row_names_a_reported_problem_and_a_user():
    """每行至少 4 列有字：id / 难在哪 / 对应的用户反馈 / 谁在用（测试或走查步骤）。"""
    for line in README.read_text(encoding="utf-8").splitlines():
        if re.match(r"^\|\s*`", line):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            assert len(cells) >= 4 and all(cells[:4]), f"README 行不完整：{line}"


def test_static_scripts_match_the_manifest_and_stay_small():
    on_disk = {p.name for p in (KIT / "scripts").glob("*.py")}
    assert on_disk == set(gen.STATIC_SCRIPTS)
    total = sum(p.stat().st_size for p in KIT.rglob("*") if p.is_file())
    assert total < 1_000_000, f"样例包 {total} 字节，超过 1 MB 预算"


def test_generation_is_deterministic(tmp_path):
    a = gen.build_kit(tmp_path / "a")
    b = gen.build_kit(tmp_path / "b")
    assert set(a) == {s.id for s in gen.SAMPLES if s.kind != "folder"}
    for sid in a:
        assert a[sid].read_bytes() == b[sid].read_bytes(), sid
    m1 = gen.build_many_files(tmp_path / "m1")
    m2 = gen.build_many_files(tmp_path / "m2")
    assert gen.count_files(m1) == gen.count_files(m2) == gen.MANY_FILES_COUNT >= 60
    assert sorted(p.relative_to(m1).as_posix() for p in m1.rglob("*")) == sorted(
        p.relative_to(m2).as_posix() for p in m2.rglob("*")
    )


def test_long_names_are_long_chinese_with_spaces_and_fit_the_filesystem():
    for name in (gen.LONG_SCRIPT, gen.LONG_DATA):
        assert len(name) >= 50 and " " in name and re.search(r"[一-鿿]", name)
        assert len(name.encode("utf-8")) < 200  # 单段 255 字节上限内，产物（.pdf）也放得下


def test_csv_samples_go_through_the_data_scan_entry_without_exception(tmp_path):
    gen.build_kit(tmp_path)
    many = gen.build_many_files(tmp_path / "many")
    for root in (tmp_path, many):
        found, truncated = adf.walk_data_files(root, legacy=False, scan_max=50_000)
        assert not truncated
        for rel, _size in found:
            table = adf.read_text_table(root / rel, keep_rows=False).to_dict()
            assert table["status"] in {"ok", "unsure", "unreadable"}, (rel, table)
    # 具体的几份：真有内容的应该读得出来；空文件不是表，不许被误当成数据
    for name in (
        "gbk_zh.csv",
        "units_second_row.csv",
        "semicolon_decimal_comma.csv",
        "long_column_names.csv",
    ):
        t = adf.read_text_table(tmp_path / "data" / name, keep_rows=False).to_dict()
        assert t["status"] in {"ok", "unsure"}, (name, t)
    # 列名行 + 裸单位行（`s,K,kPa`）认得准：新手不该看到「没认准」
    units = adf.read_text_table(
        tmp_path / "data" / "units_second_row.csv", keep_rows=False
    ).to_dict()
    assert units["status"] == "ok" and units["columns"] == 3, units
    empty = adf.read_text_table(tmp_path / "data" / "empty.csv", keep_rows=False).to_dict()
    assert empty["status"] == "unreadable", empty


# ---------------------------------------------------------------- 真渲染（worker）
def _rpc(proc, obj, timeout=180):
    proc.stdin.write(json.dumps(obj) + "\n")
    proc.stdin.flush()
    box: list = []
    reader = threading.Thread(target=lambda: box.append(proc.stdout.readline()), daemon=True)
    reader.start()
    reader.join(timeout)
    assert not reader.is_alive(), f"worker 超时: {obj.get('cmd')}"
    assert box and box[0], f"worker 无响应: {obj.get('cmd')}"
    return json.loads(box[0])


def _build(tmp_path: Path, script: Path) -> dict:
    """直连 worker 跑一遍脚本入口（与 `test_specfix_real._spawn_render` 同一条协议），返回 `build` 的应答。"""
    figs = script.parent
    stderr_log = tmp_path / "worker-stderr.log"
    with open(stderr_log, "w", encoding="utf-8") as stderr_file:
        proc = subprocess.Popen(
            [
                WORKER_PY,
                str(engine_pool.WORKER_PY),
                "--script",
                str(script),
                "--figures-dir",
                str(figs),
                "--out-dir",
                str(tmp_path / "out"),
                "--sandbox",
                str(tmp_path / "sandbox"),
                "--entry",
                "main",
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=stderr_file,
            text=True,
            bufsize=1,
            encoding="utf-8",
            errors="replace",
        )
    try:
        return _rpc(proc, {"cmd": "build"})
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait(timeout=10)


@needs_worker
@pytest.mark.parametrize(
    "sample",
    [s for s in gen.SAMPLES if s.kind == "script" and s.renders is not None],
    ids=lambda s: s.id,
)
def test_scripts_render_or_fail_for_the_documented_reason(tmp_path, sample):
    kit = tmp_path / "kit"
    paths = gen.build_kit(kit)
    resp = _build(tmp_path, paths[sample.id])
    if sample.renders:
        assert resp.get("ok"), (
            f"{sample.id} 应该渲染成功：{resp.get('error')}\n{resp.get('traceback', '')}"
        )
    else:
        assert not resp.get("ok"), f"{sample.id} 应该失败却成功了"
        blob = f"{resp.get('error', '')}\n{resp.get('traceback', '')}"
        assert sample.error_has in blob, blob[-800:]


@needs_worker
def test_long_chinese_named_script_renders(tmp_path):
    kit = tmp_path / "kit"
    paths = gen.build_kit(kit)
    resp = _build(tmp_path, paths["long-name-zh-script"])
    assert resp.get("ok"), resp.get("error")
