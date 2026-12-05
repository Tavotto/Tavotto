# ruff: noqa: F811 - `project` 是从 test_ai_data_propose 导入的 fixture，用例参数同名
"""「从数据到图」按文件**内容**认数据文件，而不是只看后缀（ADR 0178 修订 2026-11-30）。

判据的主语：

1. **谁说了算**——`adf.table_kind` 是「这份文件按哪种读法读」的唯一出处：后缀在名单里的结果与以前逐字相同（不嗅探），不在名单里的才读开头一段；
2. **列出来的是什么**——发现（`walk_data_files` / 文件夹摘要 / `/api/ai/data-files`）列出的是**文件系统上的事实**（确有一份规整的表），不是「文件名像」；
   不是表的东西（源码、散文、清单、二进制、空文件、图片、HTML）一律不列、不报错；
3. **父进程读到的表与生成脚本读到的表是同一张**——公共模块真的导入，用它读同一个文件逐项对拍；内容认出来的种类写进摘要（`DataSummary.kind`），脚本只照抄；
4. **成本有上限**——嗅探个数上限、每个文件只读开头；链接 / 隐藏 / 非普通文件不读；防护（`xlsxread`）不绕过。

没有网络、没有计时；写文件一律 `encoding="utf-8"`。
"""

from __future__ import annotations

import importlib.util
import json
import os
import socket
import sys
from pathlib import Path

import pytest

from tavotto.engine import (
    ai_data_figure as adf,
    ai_data_overview as ov,
    ai_data_propose as P,
    ai_data_recipe as R,
    ai_data_template as tpl,
    xlsxread,
)
from tavotto.engine.agent_runner import wires
from tests.test_ai_data_profile import make_xlsx
from tests.test_ai_data_propose import (
    checks_of,
    commit,
    needs_worker,
    project,  # noqa: F401
    propose,
    put,
    simple_rows,
    tree_state,
)

TS = [i * 0.5 for i in range(30)]
WS_BODY = "".join(f"{t:.2f}  {t * t + 1.0:.3f}\n" for t in TS)
CSV_BODY = "time,signal\n" + "".join(f"{t:.2f},{t * 2:.3f}\n" for t in TS)
TAB_BODY = "time\tsignal\n" + "".join(f"{t:.2f}\t{t * 3:.3f}\n" for t in TS)
HASH_BODY = "# run 7 of the test rig\n# time  signal\n" + WS_BODY
SHEET = [["time", "signal"], *[[t, t * 2] for t in TS[:10]]]


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("network touched")

    monkeypatch.setattr(wires, "post_json", boom)
    monkeypatch.setattr(socket.socket, "connect", boom)
    monkeypatch.setattr(socket, "getaddrinfo", boom)
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("TAVOTTO_NO_TELEMETRY", "1")
    monkeypatch.setattr(P, "CANDIDATE_ROOT", tmp_path / "propose")
    adf._SNIFF_CACHE.clear()


def put_text(folder: Path, name: str, text: str, encoding="utf-8") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / name
    p.write_bytes(text.encode(encoding))
    return p


# =========================================================================== 1. 正例：认出来、读对
@pytest.mark.parametrize(
    "name,body,delim,cols,kind",
    [
        ("run.out", "time signal\n" + WS_BODY, "ws", ["time", "signal"], "text"),
        ("run.log", CSV_BODY, ",", ["time", "signal"], "csv"),
        ("run.res", TAB_BODY, "\t", ["time", "signal"], "tsv"),
        ("noext", "time signal\n" + WS_BODY, "ws", ["time", "signal"], "text"),
        ("scan.data1", CSV_BODY, ",", ["time", "signal"], "csv"),
        ("hash.out", HASH_BODY, "ws", ["time", "signal"], "text"),
        ("UPPER.OUT", "time signal\n" + WS_BODY, "ws", ["time", "signal"], "text"),
    ],
)
def test_a_regular_numeric_table_is_recognised_whatever_its_name(
    tmp_path, name, body, delim, cols, kind
):
    p = put_text(tmp_path, name, body)
    assert adf.table_kind(p) == kind
    found, truncated = adf.walk_data_files(tmp_path)
    assert [f[0] for f in found] == [name] and not truncated
    summ = adf.inspect_data_source(p, None, v2=True)
    assert summ.columns == cols and summ.delimiter == delim and summ.row_count is None
    assert len(summ.rows) == len(TS) and summ.kind is None
    # 与同内容的该种类后缀（`.csv` / `.tsv` / `.txt`）读出来逐格相同：未知后缀走的就是那一条读法
    twin = put_text(
        tmp_path / "twin", "same" + {"csv": ".csv", "tsv": ".tsv", "text": ".txt"}[kind], body
    )
    t2 = adf.inspect_data_source(twin, None, v2=True)
    assert (t2.columns, t2.rows, t2.delimiter, t2.header_row) == (
        summ.columns,
        summ.rows,
        summ.delimiter,
        summ.header_row,
    )


def test_a_headerless_instrument_dump_is_recognised_as_col_names(tmp_path):
    p = put_text(tmp_path, "scan.out", WS_BODY)
    assert adf.table_kind(p) == "text"
    assert adf.inspect_data_source(p, None, v2=True).columns == ["col1", "col2"]


def test_gb18030_and_utf16_tables_are_recognised(tmp_path):
    zh = "时间 信号\n" + WS_BODY
    assert adf.table_kind(put_text(tmp_path, "a.out", zh, "gb18030")) == "text"
    assert adf.table_kind(put_text(tmp_path, "b.out", "﻿" + zh, "utf-16")) == "text"


def test_a_workbook_under_an_odd_suffix_is_read_as_xlsx(tmp_path):
    for name in ("book.dat2", "bookfile"):
        make_xlsx(tmp_path / name, {"S": SHEET})
        assert adf.table_kind(tmp_path / name) == "xlsx"
    summ = adf.inspect_data_source(tmp_path / "book.dat2", "S", v2=True)
    assert summ.columns == ["time", "signal"] and len(summ.rows) == 10 and summ.kind == "xlsx"
    prof = adf.profile_folder(tmp_path)
    assert sorted((t.path, t.sheet) for t in prof.tables) == [("book.dat2", "S"), ("bookfile", "S")]
    assert all(t.summary.kind == "xlsx" for t in prof.tables) and not prof.skipped


def test_the_folder_summary_lists_content_recognised_files_next_to_the_known_ones(tmp_path):
    put_text(tmp_path, "a.csv", CSV_BODY)
    put_text(tmp_path / "sub", "b.out", "x y\n" + WS_BODY)
    put_text(tmp_path, "notes.log", "Plain words only, nothing tabular here.\n" * 10)
    prof = adf.profile_folder(tmp_path)
    assert sorted(t.path for t in prof.tables) == ["a.csv", "sub/b.out"]
    assert not prof.skipped and not prof.truncated


def _shapes() -> dict[str, str]:
    """真实数据里常见、曾被「数值格过半」误拒的形状（合成）。"""
    rng = [(i * 37) % 11 for i in range(40)]
    fmri = "subject,timepoint,event,region,signal\n" + "".join(
        f"s{i % 14},{i % 19},{'stim' if i % 2 else 'cue'},{'parietal' if i % 3 else 'frontal'},{(r - 5) / 31:.6f}\n"
        for i, r in enumerate(rng)
    )
    tips = '"total_bill","tip","sex","smoker","day","time","size"\n' + "".join(
        f'{10 + i * 0.37:.2f},{1 + i * 0.11:.2f},"{"Female" if i % 2 else "Male"}","No","Sun","Dinner",{2 + i % 3}\n'
        for i in range(30)
    )
    likert = "subject,group,pain_score\n" + "".join(
        f"P{i:02d},{'ctrl' if i < 15 else 'drug'},{1 + (i * 3) % 5}\n" for i in range(30)
    )
    bom = "\ufeffdepth_m,temp_C,salinity,,\r\n" + "".join(
        f"{i * 50},{18.16 - i * 0.5:.2f},{34 + i * 0.05:.3f},,\r\n" for i in range(20)
    )
    pct = "成分,占比\nSiO2,52.3%\nAl2O3,18.1%\nFe2O3,9.4%\nCaO,8.8%\nMgO,6.2%\n其它,5.2%\n"
    titanic = "rownames,Class,Sex,Age,Survived,Freq\n" + "".join(
        f"{i + 1},{c},{s},{a},{v},{(i * 7) % 40}\n"
        for i, (c, s, a, v) in enumerate(
            (c, s, a, v)
            for c in ("1st", "2nd", "3rd", "Crew")
            for s in ("Male", "Female")
            for a in ("Child", "Adult")
            for v in ("No", "Yes")
        )
    )
    oats = "rownames,B,V,N,Y\n" + "".join(
        f"{i + 1},{'I' if i < 12 else 'II'},Victory,{0.2 * (i % 4):.1f}cwt,{110 + i * 3}\n"
        for i in range(24)
    )
    two_row = ",Control,Control,Treated,Treated\nTime,rep1,rep2,rep1,rep2\n" + "".join(
        f"{2 * i},{1 + i * 0.2:.2f},{1.05 + i * 0.2:.2f},{1 + i * 0.5:.2f},{0.95 + i * 0.5:.2f}\n"
        for i in range(12)
    )
    unit_col = "batch,unit,value\n" + "".join(f"B1,mV,{i * 1.5:.1f}\n" for i in range(8))
    return {
        "mostly_text_columns": fmri,
        "quoted_headers_and_categories": tips,
        "few_columns_integers": likert,
        "bom_crlf_trailing_delimiters": bom,
        "percent_strings_few_rows": pct,
        "row_names_and_factors": titanic,
        "numbers_with_unit_suffix": oats,
        "two_row_header": two_row,
        "constant_unit_column": unit_col,
    }


@pytest.mark.parametrize("shape", sorted(_shapes()))
def test_real_world_table_shapes_are_recognised_and_read_exactly_like_their_csv_twin(
    tmp_path, shape
):
    body = _shapes()[shape]
    a = put_text(tmp_path / "a", "t.csv", body)
    b = put_text(tmp_path / "b", "t.rawdata", body)
    assert adf.table_kind(a) == "csv" and adf.table_kind(b) == "csv"
    assert adf.walk_data_files(tmp_path / "b")[0] == [("t.rawdata", len(body.encode()))]

    def outcome(p):
        t = adf.read_text_table(p)
        s = t.summary
        return (
            t.status,
            t.code,
            t.header_line,
            t.delimiter,
            s and (s.columns, s.rows, s.units_row, s.no_header),
        )

    assert outcome(a) == outcome(b)


def test_a_two_row_header_asks_for_the_header_row_the_same_way_under_any_name(tmp_path):
    # 与 `.csv` 一样「没认准、要用户点表头行」（`inspect_data_source` 同码），不是内容识别造成的差异
    a = put_text(tmp_path / "a", "t.csv", _shapes()["two_row_header"])
    b = put_text(tmp_path / "b", "t.rawdata", _shapes()["two_row_header"])
    codes = []
    for p in (a, b):
        with pytest.raises(adf.DataSourceError) as e:
            adf.inspect_data_source(p, None, v2=True)
        codes.append(e.value.code)
    assert codes == ["data_header_invalid"] * 2
    assert adf.read_text_table(b).status == "unsure"


# =========================================================================== 2. 反例：不列、不报错
def _bad_cases() -> dict[str, bytes]:
    py = "import os\n\n\ndef f(x):\n    return x * 2\n\n\nprint(f(3))\nfor i in range(3):\n    print(i)\n"
    md = "# Title\n\nSome prose about the run.\n\n* item one\n* item two\n\n| a | b |\n|---|---|\n"
    md += "| 1 | 2 |\n" * 8
    return {
        "code.out": py.encode(),
        "readme.res": md.encode(),
        "prose.log": ("The quick brown fox jumps over the lazy dog.\n" * 20).encode(),
        "zh.log": ("这是一段说明文字，里面没有任何表格。\n" * 20).encode(),
        "one_col.log": "".join(f"{i * 1.5}\n" for i in range(60)).encode(),
        "bin.out": bytes(range(256)) * 20,
        "empty.out": b"",
        "blank.out": b"\n\n   \n",
        "pic.out": b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + b"\x01" * 40,
        "page.out": (
            "<html><body>\n" + "<tr><td>1</td><td>2</td></tr>\n" * 12 + "</body></html>\n"
        ).encode(),
        "conf.out": "".join(f"key{i} = {i}\n" for i in range(12)).encode(),
        "yml.out": "".join(f"key{i}: {i}\n" for i in range(12)).encode(),
        "json.out": json.dumps({"a": list(range(30))}, indent=1).encode(),
        "sh.out": ("#!/bin/sh\n" + "echo 1 2\n" * 12).encode(),
        "short.out": b"a b\n1 2\n3 4\n",
        "comma_prose.log": (
            "Well, first, we mixed it, then, as noted, we waited, and, finally, we measured.\n"
            "Then, after a while, the sample, which was cold, warmed up, slowly, to room temperature.\n"
            "In short, nothing, really, happened, apart from the usual, expected, drift.\n"
            "However, later, in the afternoon, the readings, again, looked fine, and stable.\n"
            "So, to conclude, the run, as planned, ended, without, any, surprises.\n"
        ).encode(),
        "csv_log.out": "".join(
            f"2024-01-01 12:00:{i:02d},{'INFO' if i % 2 else 'WARN'},started job worker\n"
            for i in range(30)
        ).encode(),
        "requirements.out": (
            "numpy==1.26.4\nmatplotlib>=3.8\nflask>=3.0,<4\npandas==2.2.1\nscipy\nrequests~=2.31\n"
        ).encode(),
        "gitignore.out": b"__pycache__/\n*.pyc\n.venv/\nbuild/\ndist/\n*.egg-info/\n.DS_Store\n",
        "pipe_table.out": ("| a | b |\n|---|---|\n" + "| 1 | 2 |\n" * 8).encode(),
    }


@pytest.mark.parametrize("name", sorted(_bad_cases()))
def test_things_that_are_not_tables_are_neither_listed_nor_errors(tmp_path, name):
    p = tmp_path / name
    p.write_bytes(_bad_cases()[name])
    assert adf.table_kind(p) is None
    assert adf.walk_data_files(tmp_path) == ([], False)
    prof = adf.profile_folder(tmp_path)
    assert (prof.tables, prof.skipped, prof.truncated) == ((), (), False)


def test_a_single_column_number_list_is_not_a_table(tmp_path):
    # 取舍：只有一列没法画（没有横轴也没有分组），而这类文件（清单、一列序列）更常是别的东西——宁可不列；`.txt` 同样不认
    p = tmp_path / "list.out"
    p.write_text("".join(f"{i}\n" for i in range(100)), encoding="utf-8")
    assert adf.table_kind(p) is None
    q = tmp_path / "list.txt"
    q.write_text(p.read_text(encoding="utf-8"), encoding="utf-8")
    assert adf.read_text_table(q).code == "data_not_table"


def test_a_zip_that_is_not_a_workbook_is_not_a_data_file(tmp_path):
    import zipfile

    p = tmp_path / "other.dat2"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("hello.txt", "hi")
    assert adf.table_kind(p) is None and adf.walk_data_files(tmp_path) == ([], False)


def test_the_xlsx_safety_checks_are_not_bypassed_for_an_odd_suffix(tmp_path, monkeypatch):
    # 声明的解压后总大小超限（炸弹的前提）：与 `.xlsx` 同一条防护，按「不是数据文件」处理，不报错、不读
    make_xlsx(tmp_path / "bomb.dat2", {"S": SHEET})
    monkeypatch.setattr(xlsxread, "MAX_UNZIPPED", 100)
    assert adf.table_kind(tmp_path / "bomb.dat2") is None
    opened = []
    real = xlsxread.XlsxBook.__init__

    def spy(self, path):
        opened.append(Path(path).name)
        return real(self, path)

    monkeypatch.setattr(xlsxread.XlsxBook, "__init__", spy)
    adf._SNIFF_CACHE.clear()
    adf.table_kind(tmp_path / "bomb.dat2")
    assert opened == ["bomb.dat2"], "内容认工作簿经的是 XlsxBook 本身（防护都在里面）"


def test_a_file_that_only_turns_out_binary_after_the_head_is_dropped_not_reported(tmp_path):
    # 开头一段像表（先按开头判）、整份读下来是二进制：文件夹摘要里不列、也不进「读不了」
    body = ("time signal\n" + WS_BODY * 400).encode()
    assert len(body) > adf.SNIFF_HEAD_BYTES
    p = tmp_path / "tail.out"
    p.write_bytes(body + b"\x00" * 50)
    assert adf.table_kind(p) == "text"
    assert adf.read_text_table(p).code == "data_binary"
    prof = adf.profile_folder(tmp_path)
    assert (prof.tables, prof.skipped) == ((), ())
    # 改了文件缓存按字节数 / mtime 失效：开头就是二进制的不再被认
    p.write_bytes(b"\x00" * 50 + body)
    assert adf.table_kind(p) is None


# =========================================================================== 3. 后缀在名单里：与以前逐字相同
@pytest.mark.parametrize(
    "name,kind",
    [
        ("a.csv", "csv"),
        ("A.TSV", "tsv"),
        ("a.tab", "tsv"),
        ("a.txt", "text"),
        ("a.dat", "text"),
        ("a.xy", "text"),
        ("a.xvg", "xvg"),
        ("a.jsonl", "jsonl"),
        ("a.xlsm", "xlsx"),
        ("a.xlsb", "legacy"),
    ],
)
def test_known_suffixes_never_touch_the_file_system(tmp_path, monkeypatch, name, kind):
    def boom(*a, **k):
        raise AssertionError("known suffixes must not be sniffed")

    monkeypatch.setattr(adf, "sniff_kind", boom)
    assert adf.table_kind(tmp_path / name) == kind  # 文件不存在也一样：只看名字


def test_a_known_suffix_keeps_its_old_reading_even_when_the_content_disagrees(tmp_path):
    # `.csv` 里是 xlsx 字节：仍按 `.csv` 读（读不了），不被内容「纠正」——后缀在名单里的行为一点不变
    make_xlsx(tmp_path / "fake.csv", {"S": SHEET})
    assert adf.table_kind(tmp_path / "fake.csv") == "csv"
    prose = put_text(tmp_path, "words.txt", "hello world this is prose\nmore prose here\n")
    t = adf.read_text_table(prose)
    assert (t.status, t.code) == ("unreadable", "data_not_table")
    assert adf.TABLE_SUFFIXES[:3] == (".csv", ".tsv", ".tab")
    assert ".out" not in adf.TABLE_SUFFIXES and ".log" not in adf.TABLE_SUFFIXES


def test_a_clean_old_file_is_still_listed_exactly_as_before(tmp_path):
    put_text(tmp_path, "g.csv", CSV_BODY)
    found, truncated = adf.walk_data_files(tmp_path)
    assert found == [("g.csv", len(CSV_BODY))] and not truncated
    assert adf.profile_folder(tmp_path).tables[0].summary.kind is None


def test_the_closed_set_of_never_read_suffixes_is_sniffed_by_nobody(tmp_path, monkeypatch):
    assert not {".log", ".out", ".res", ".dat", ".txt", ".csv", ".xlsx"} & set(
        adf.NEVER_DATA_SUFFIXES
    )
    assert all(s.startswith(".") and s == s.lower() for s in adf.NEVER_DATA_SUFFIXES)
    assert not set(adf.NEVER_DATA_SUFFIXES) & set(adf.TABLE_SUFFIXES + adf.LEGACY_EXCEL_SUFFIXES)
    calls = []
    monkeypatch.setattr(adf, "sniff_kind", lambda p: calls.append(p) or None)
    # 内容再规整，闭集里的后缀也不看
    for name in ("a.py", "b.md", "c.json", "d.html", "e.png", "f.zip", "g.exe", "h.npy"):
        put_text(tmp_path, name, "time signal\n" + WS_BODY)
    assert adf.walk_data_files(tmp_path) == ([], False) and calls == []
    assert [adf.table_kind(tmp_path / n) for n in ("a.py", "b.md", "e.png")] == [
        None
    ] * 3 and calls == []
    assert not adf.may_be_data_name("x/a.py") and adf.may_be_data_name("x/a.out")
    assert adf.may_be_data_name("noext") and adf.may_be_data_name("a.csv")
    assert not adf.may_be_data_name(".hidden.out") and not adf.may_be_data_name("~$a.out")


# =========================================================================== 4. 上限与遍历规则
def test_unknown_suffix_files_are_sniffed_up_to_a_cap_and_the_cut_is_reported(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(adf, "SNIFF_MAX_FILES", 5)
    for i in range(8):
        put_text(tmp_path, f"f{i}.out", "time signal\n" + WS_BODY)
    put_text(tmp_path, "known.csv", CSV_BODY)
    found, truncated = adf.walk_data_files(tmp_path)
    # 候选按相对路径排序后取前 5 个：确定的一批；已知后缀照列；如实标截断
    assert sorted(f[0] for f in found) == [
        "f0.out",
        "f1.out",
        "f2.out",
        "f3.out",
        "f4.out",
        "known.csv",
    ]
    assert truncated is True
    prof = adf.profile_folder(tmp_path)
    assert prof.truncated and prof.truncated_reason == "scan"
    assert len(adf.walk_data_files(tmp_path)[0]) == 6, "两次发现看到同一批"


def test_a_named_lookup_is_not_subject_to_the_count_cap(tmp_path, monkeypatch):
    monkeypatch.setattr(adf, "SNIFF_MAX_FILES", 2)
    for i in range(6):
        put_text(tmp_path, f"f{i}.out", "time signal\n" + WS_BODY)
    found, truncated = adf.walk_data_files(tmp_path, want="f5.out")
    assert [f[0] for f in found] == ["f5.out"] and not truncated
    assert adf.walk_data_files(tmp_path, want="nope.out")[0] == []


def test_only_the_head_is_read_and_a_big_file_is_still_decided_by_its_head(tmp_path, monkeypatch):
    seen = []
    real_open = os.fdopen

    def spy(fd, mode="r", *a, **k):
        fh = real_open(fd, mode, *a, **k)
        real_read = fh.read
        fh.read = lambda n=-1: (seen.append(n), real_read(n))[1]
        return fh

    monkeypatch.setattr(os, "fdopen", spy)
    big = "time signal\n" + WS_BODY * 1000  # 约 0.4 MB，远大于嗅探的头
    p = put_text(tmp_path, "big.out", big)
    assert len(big) > adf.SNIFF_HEAD_BYTES * 3
    assert adf.table_kind(p) == "text"
    assert seen == [adf.SNIFF_HEAD_BYTES]


def test_links_hidden_files_and_non_regular_files_are_never_sniffed(tmp_path, monkeypatch):
    put_text(tmp_path, "real.out", "time signal\n" + WS_BODY)
    put_text(tmp_path, ".hidden.out", "time signal\n" + WS_BODY)
    put_text(tmp_path / ".dot", "inner.out", "time signal\n" + WS_BODY)
    put_text(tmp_path / "node_modules", "pruned.out", "time signal\n" + WS_BODY)
    put_text(tmp_path, "~$lock.out", "time signal\n" + WS_BODY)
    outside = put_text(
        tmp_path.parent / (tmp_path.name + "_outside"), "o.out", "time signal\n" + WS_BODY
    )
    try:
        os.symlink(outside, tmp_path / "link.out")
        os.symlink(outside.parent, tmp_path / "linkdir")
    except OSError:
        pytest.skip("not_run：这个文件系统不能建符号链接")
    fifo_made = hasattr(os, "mkfifo")
    if fifo_made:
        os.mkfifo(tmp_path / "pipe.out")
    sniffed = []
    real = adf._sniff_uncached
    monkeypatch.setattr(
        adf, "_sniff_uncached", lambda p, s: sniffed.append(Path(p).name) or real(p, s)
    )
    found, _ = adf.walk_data_files(tmp_path)
    assert [f[0] for f in found] == ["real.out"]
    assert sniffed == ["real.out"], sniffed
    # 直接问也一样：链接 / 隐藏 / 非普通文件都不是数据文件
    assert adf.table_kind(tmp_path / "link.out") is None
    assert adf.table_kind(tmp_path / ".hidden.out") is None
    if fifo_made:
        assert adf.table_kind(tmp_path / "pipe.out") is None


def test_sniffing_never_writes_into_the_data_folder(tmp_path):
    put_text(tmp_path, "a.out", "time signal\n" + WS_BODY)
    make_xlsx(tmp_path / "b.dat2", {"S": SHEET})
    put_text(tmp_path, "c.log", "just words\n" * 30)
    before = tree_state(tmp_path)
    adf.walk_data_files(tmp_path)
    adf.profile_folder(tmp_path)
    assert tree_state(tmp_path) == before


# =========================================================================== 5. 父子同口径（脚本里读出来的就是父进程读的那张表）
def _runtime(tmp_path, monkeypatch):
    name, data = tpl.runtime_module()
    path = tmp_path / "rt" / name
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(data)
    spec = importlib.util.spec_from_file_location(path.stem, path)
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, path.stem, mod)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize(
    "name,body",
    [
        ("a.out", "time signal\n" + WS_BODY),
        ("noext", HASH_BODY),
        ("c.log", CSV_BODY),
        ("d.res", TAB_BODY),
        ("e.out", WS_BODY),
    ],
)
def test_the_script_reads_a_content_recognised_text_table_like_the_parent(
    tmp_path, monkeypatch, name, body
):
    mod = _runtime(tmp_path, monkeypatch)
    folder = tmp_path / "d"
    p = put_text(folder, name, body)
    (entry,) = [t for t in adf.profile_folder(folder).tables]
    summ = adf.inspect_data_source(p, None, v2=True)
    expr = tpl._reader_expr(
        adf.TableEntry(name, None, False, summ),
        tpl._is_xlsx(adf.TableEntry(name, None, False, summ)),
    )
    ns = {k: getattr(mod, k) for k in dir(mod) if not k.startswith("__")}
    ns["DATA"] = p
    header, rows = eval(expr, ns)  # noqa: S307 - 表达式由 Tavotto 自己生成
    assert header == summ.columns and rows == [list(r) for r in summ.rows]
    assert entry.summary.columns == summ.columns


def test_the_script_reads_a_content_recognised_workbook_with_the_workbook_reader(
    tmp_path, monkeypatch
):
    mod = _runtime(tmp_path, monkeypatch)
    folder = tmp_path / "d"
    folder.mkdir()
    p = make_xlsx(folder / "bookfile", {"S": SHEET})
    (entry,) = adf.profile_folder(folder).tables
    assert tpl._is_xlsx(entry), "工作簿与否取自父进程读表时定下的种类，不再靠后缀猜"
    recipe = R.FigureRecipe.from_dict(
        {
            "table": "bookfile",
            "family": "trend",
            "layers": [{"mark": "line"}],
            "y": ["signal"],
            "why": "说明",
            "x": "time",
            "sheet": "S",
        }
    )
    rendered = tpl.render_recipe_script(entry, recipe, data_rel="bookfile", stem="bookfile")
    assert "read_xlsx(DATA, SHEET)" in rendered.script and "read_delimited" not in rendered.script
    parent = adf.inspect_data_source(p, "S", v2=True)
    header, rows = mod.read_xlsx(p, "S")
    assert header == parent.columns and rows == [list(r) for r in parent.rows]


def test_the_runtime_module_did_not_change_for_content_recognition():
    # 本次改动不碰任何经 `inspect.getsource` 内嵌进公共模块的函数：脚本里不嗅探，读法以字面量 / 摘要里的种类写进脚本
    name, data = tpl.runtime_module()
    assert b"sniff" not in data and b"table_kind" not in data and b"NEVER_DATA" not in data


# =========================================================================== 6. 端到端（真 app + 真 worker）
def _rows_ws(figs: Path, rel: str):
    return put(figs, rel, simple_rows(), " ")


def test_data_files_endpoint_lists_recognised_files_and_reports_the_workbook_shape(project):
    m, client, figs, _ = project
    _rows_ws(figs, "data/run.out")
    make_xlsx(figs / "data" / "book.dat2", {"S": SHEET})
    put_text(figs / "data", "words.log", "Plain words only.\n" * 20)
    put_text(figs / "data", "code.out", "x = 1\ny = 2\nprint(x)\n" * 6)
    body = client.get("/api/ai/data-files?formats=all").get_json()
    rows = {f["path"]: f for f in body["files"]}
    assert sorted(rows) == ["data/book.dat2", "data/run.out"] and body["truncated"] is False
    assert rows["data/run.out"]["table"]["status"] in ("ok", "unsure")
    assert "sheets" not in rows["data/run.out"]
    assert [s["name"] for s in rows["data/book.dat2"]["sheets"]] == ["S"] and "table" not in rows[
        "data/book.dat2"
    ]
    # 默认（v1，只列 CSV）一个字不变
    assert [f["path"] for f in client.get("/api/ai/data-files").get_json()["files"]] == []
    put(figs, "data/v1.csv", simple_rows())
    assert [f["path"] for f in client.get("/api/ai/data-files").get_json()["files"]] == [
        "data/v1.csv"
    ]


def test_overview_opens_a_content_recognised_file_and_still_refuses_unlisted_ones(project):
    m, client, figs, _ = project
    _rows_ws(figs, "data/run.out")
    make_xlsx(figs / "data" / "book.dat2", {"S": SHEET})
    put_text(figs / "data", "words.log", "Plain words only.\n" * 20)
    root = figs
    o = ov.overview(root, "data/run.out")
    assert o["status"] == "ok" and o["columns"] == 2 and o["rows"] == 18
    b = ov.overview(root, "data/book.dat2", sheet="S")
    assert b["status"] == "ok" and b["sheet"] == "S" and b["rows"] == 10
    from tavotto.engine.ai_data_figure import DataSourceError

    for bad in ("data/words.log", "../outside.out", "data/none.out"):
        with pytest.raises(DataSourceError):
            ov.overview(root, bad)


def test_a_script_comment_pointing_at_an_odd_suffix_still_finds_its_source():
    assert ov._data_path("data/tavotto_figures/g.py", "../run.out") == "data/run.out"
    assert ov._data_path("data/tavotto_figures/g.py", "../noext") == "data/noext"
    assert ov._data_path("data/tavotto_figures/g.py", "../evil.py") is None


@needs_worker
def test_a_dot_out_file_goes_propose_to_candidates_to_commit_and_the_data_is_verified(project):
    m, client, figs, _ = project
    _rows_ws(figs, "data/g.out")
    # 用户文件的原始字节：拿写完那一刻读回来的当准（`put` 在 Windows 上按文本模式写出的是 CRLF，不能拿一份 `\n` 的理想文本去比）
    raw = (figs / "data" / "g.out").read_bytes()
    before = tree_state(figs)
    r = propose(client)
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body["kind"] == "candidates" and body["items"], body
    first = body["items"][0]
    assert first["values"]["x"] == "group" and first["values"]["y"] == ["value_mV"]
    assert tree_state(figs) == before, "出备选不动用户的文件夹"
    c = commit(client, body["session"], first["id"])
    assert c.status_code == 200, c.get_json()
    out = c.get_json()
    assert out["task"]["outcome"] == "completed", out
    assert out["data_check"] == "verified"
    checks = checks_of(out["task"]["task_id"])
    assert checks["render.figure"] == ("verified", None)
    assert checks["data.verifiable"] == ("verified", None)
    script = (figs / out["script"]).read_text(encoding="utf-8")
    assert "g.out" in script and "read_delimited" in script
    assert (figs / "data" / "g.out").read_bytes() == raw, "提交之后用户的数据文件一个字节不变"


@needs_worker
def test_a_workbook_with_an_odd_suffix_goes_through_commit_verified(project):
    m, client, figs, _ = project
    rows = simple_rows()
    (figs / "data").mkdir(parents=True, exist_ok=True)
    make_xlsx(figs / "data" / "book.dat2", {"Data": rows})
    body = propose(client).get_json()
    assert body["kind"] == "candidates", body
    out = commit(client, body["session"], body["items"][0]["id"]).get_json()
    assert out["task"]["outcome"] == "completed" and out["data_check"] == "verified", out
    script = (figs / out["script"]).read_text(encoding="utf-8")
    assert "read_xlsx(" in script and "read_delimited" not in script


@pytest.mark.parametrize(
    "header",
    ["BMI,age", "MZ,intensity", "ID3,score", "RIFF,value", "GIF8,value", "PAR1,value", "BZh,value"],
)
def test_a_column_name_that_looks_like_a_file_signature_is_still_a_table(tmp_path, header):
    """列名恰好以某种二进制格式的可打印魔数开头（`BMI` 撞 BMP 的 `BM`、质谱的 `MZ` 撞可执行文件）：仍是表。"""
    p = tmp_path / "patients.out"
    p.write_text(header + "\n21.2,31\n24.8,46\n19.6,25\n28.1,52\n", encoding="utf-8")
    assert adf.table_kind(p) == "csv"
    summary = adf.inspect_data_source(p, None, v2=True)
    assert list(summary.columns) == header.split(",") and len(summary.rows) == 4


@pytest.mark.parametrize(
    "head",
    [
        b"BM"
        + (1078).to_bytes(4, "little")
        + b"\x00\x00\x00\x00"
        + (54).to_bytes(4, "little"),  # BMP
        b"MZ\x90\x00\x03\x00\x00\x00\x04\x00\x00\x00\xff\xff\x00\x00",  # PE 可执行文件
        b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00",
        b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00",
        b"ID3\x04\x00\x00\x00\x00\x00\x00",
    ],
)
def test_real_binaries_with_printable_signatures_are_still_rejected(tmp_path, head):
    p = tmp_path / "thing.out"
    p.write_bytes(head + bytes(range(256)) * 4)
    assert adf.table_kind(p) is None
