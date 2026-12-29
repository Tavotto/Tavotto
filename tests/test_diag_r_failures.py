"""「用 R 运行」失败的原因进发送包、不进导出包（#3753），路径只留代号。"""

from __future__ import annotations

import io
import json
import re
import string
import zipfile
from types import SimpleNamespace

import pytest

import test_diag_send_detail as detail
from tavotto.engine import diagdetail, diagrrun, nativesession

client = detail.client
world = detail.world

ID = r"[0-9a-f]{10}"

LEAKS = {
    # 名字: (报错, 不许出现的片段, 留下来的样子)
    "windows-home": (
        r"cannot open the connection: cannot open file 'C:\Users\Zhang San\课题A\scores.csv': No such file or directory",
        ["Users", "Zhang", "San", "课题A", "scores"],
        rf"cannot open file '<path {ID}\.csv>': No such file or directory",
    ),
    "windows-home-unquoted": (
        r"Failed at C:\Users\Zhang San\my thesis\scores.csv: denied",
        ["Users", "Zhang", "San", "thesis", "scores"],
        rf"Failed at <path {ID}\.csv>: denied",
    ),
    "unc": (
        r"cannot open file '\\labserver\share$\zhang\run.xlsx': Permission denied",
        ["labserver", "share", "zhang", "run"],
        rf"'<path {ID}\.xlsx>': Permission denied",
    ),
    "unc-unquoted": (
        r"无法读取 \\labserver\共享 盘\zhang\run.xlsx",
        ["labserver", "共享", "zhang", "run"],
        rf"无法读取 <path {ID}\.xlsx>",
    ),
    "chinese-name": (
        "无法打开链结: 无法打开文件'患者王某.csv': No such file or directory",
        ["患者", "王某"],
        rf"无法打开文件'<path {ID}\.csv>'",
    ),
    "chinese-relative-unquoted": (
        "读取 数据/患者王某 失败",
        ["数据", "患者", "王某"],
        rf"^<path {ID}>$",
    ),
    "url-secret": (
        "cannot open URL 'https://alice:hunter2@data.example.org/a.csv?token=SECRETVALUE'",
        ["alice", "hunter2", "example", "SECRETVALUE", "token"],
        rf"cannot open URL '<url {ID}>'",
    ),
    "url-unquoted": (
        "HTTP 403 for https://data.example.org/a.csv?sig=SECRETVALUE now",
        ["example", "SECRETVALUE"],
        rf"HTTP 403 for <url {ID}>",
    ),
    "apostrophe": (
        "cannot open file 'John's data/x.csv': No such file or directory",
        ["John", "data"],
        rf"cannot open file '<path {ID}\.csv>'",
    ),
    "no-extension": (
        "cannot open file 'wanglab': No such file or directory",
        ["wanglab"],
        rf"cannot open file '<path {ID}>'",
    ),
    "unknown-extension": (
        "cannot open file 'data.wanglab': No such file or directory",
        ["wanglab"],
        rf"cannot open file '<path {ID}>'",
    ),
    "curly-quotes": (
        "cannot open file ‘D:/课题/x.rds’",
        ["课题"],
        rf"cannot open file ‘<path {ID}\.rds>’",
    ),
    "cut-by-r": (
        r"cannot open file 'C:\Users\Zhang San\课题",
        ["Users", "Zhang", "课题"],
        rf"cannot open file '<path {ID}>",
    ),
    "home-shorthand": (
        "no access to ~/thesis/x.rds",
        ["thesis"],
        rf"no access to <path {ID}\.rds>",
    ),
}


@pytest.mark.parametrize("name", LEAKS)
def test_paths_become_a_stand_in_that_keeps_only_the_file_type(name):
    raw, gone, kept = LEAKS[name]
    out = diagrrun.rows([{"message": raw}], diagdetail.Scrubber().text)[0]["message"]
    for piece in gone:
        assert piece not in out, out
    assert re.search(kept, out), out


@pytest.mark.parametrize(
    "message",
    [
        "object 'my.data' not found",
        "找不到对象'my.data'",
        'could not find function "geom_foo"',
        "there is no package called ‘data.table’",
        "Column `dose` doesn't exist.",
        "argument of length 0",
        "object 'x' not found",
        "there is no package called 'y'",
        "missing value where TRUE/FALSE needed",
        "valeur manquante là où TRUE / FALSE est requis",
        "Objekt 'my.data' nicht gefunden",
        'could not find function "read.xlsx"',
        "object of type 'closure' is not subsettable",
        "Error in `f()`:\n! Problem while computing.\nCaused by error:\n! object 'dose' not found",
        "non-numeric argument to binary operator",
        "arguments imply differing number of rows: 3, 4",
        "can't subset columns that don't exist.",
    ],
)
def test_what_is_not_a_file_stays_readable(message):
    assert diagrrun.strip_paths(message) == message


#: 目录名里会把「按引号一对一对地认」绊倒的写法
DIRS = {
    "apos-space": "Zqpatients' Wvstudy",
    "apos-letter": "Zqjohn's Wvdata",
    "dquote": 'Zqthe "Wvbest" Kjrun',
    "curly": "Zqdoctor’s ‘Wvnotes’ Kj",
    "paren": "Zqgroup (Wvold) Kj",
    "comma": "Zqsmith, Wvjane",
    "colon": "Zqcohort: Wvbeta",
    "cjk": "课题 患者",
    "space": "Zqmy Wvthesis",
    "inner-dquote": 'Zqmy" Wvthesis',
    "ends-paren": "Zqmy (Wvold)",
    "ends-apos": "Zqmy Wvolds'",
    "url-like": "Zqmy://Wvold",
}
WRAPS = {
    "bare": "{}",
    "single": "'{}'",
    "curly": "‘{}’",
    "double": '"{}"',
    "cut-single": "'{}",
    "cut-bare": "{}",
}
PATHS = {
    "unix": "/Users/Xnuser/{d}/Secret Patient 1.csv",
    "windows": "C:\\Users\\Xnuser\\{d}\\Secret Patient 1.csv",
    "unc": "\\\\Xnserver\\share\\{d}\\Secret Patient 1.csv",
    "home": "~/{d}/Secret Patient 1.csv",
    "relative": "{d}/Secret Patient 1.csv",
    "noext": "/Users/Xnuser/{d}/Secret Patient",
    "ext-inside": "{d}/Secret.csv Patient",
    "ext-glued": "/Users/Xnuser/{d}/Secret.csv_Patient 1",
    "file-url": "file:///Users/Xnuser/{d}/Secret Patient 1.csv",
    "web-url": "https://xnhost.example/{d}/Secret.csv?sig=Patient",
}
PRIVATE = re.compile(r"Xn|Zq|Wv|Kj|Secret|Patient|课题|患者", re.I)


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("wrap", WRAPS)
@pytest.mark.parametrize("folder", DIRS)
@pytest.mark.parametrize(
    "lead,tail",
    [("cannot open file ", ": No such file or directory"), ("无法打开文件 ", " 失败")],
    ids=["en", "zh"],
)
def test_no_piece_of_a_name_survives(lead, tail, folder, wrap, path):
    target = PATHS[path].format(d=DIRS[folder])
    if wrap.startswith("cut"):  # 报错被截断：在最后一段中间、或目录段之后断开
        raws = [lead + WRAPS[wrap].format(target[: target.index("Secret") + n]) for n in (0, 9)]
        raws.append(lead + WRAPS[wrap].format(target[: target.index(DIRS[folder][-1])]))
    else:
        raws = [lead + WRAPS[wrap].format(target) + tail]
    for raw in raws:
        # 没加引号、又截在第一个分隔符之前：剩下的只是几个普通的词，没有可认的迹象
        if wrap == "cut-bare" and not re.search(r"[/\\]", raw):
            continue
        out = diagrrun.rows([{"message": raw}], diagdetail.Scrubber().text)[0]["message"]
        assert not PRIVATE.search(out), (raw, out)


@pytest.mark.parametrize("quote", ["", "'", '"'])
@pytest.mark.parametrize(
    "target",
    [
        "/Users/xn/results.csv",
        "https://xn.example/results.csv",
        "C:\\xn\\results.csv",
        "results.csv",
    ],
    ids=["unix", "url", "windows", "bare"],
)
def test_punctuation_after_an_extension_does_not_end_the_name(target, quote):
    """`x.csv.姓名`、`x.csv;patient=姓名`：标点后面还有字，就还是名字。"""
    for mark in [*string.punctuation, " ", *"：；，。）", ". ", "; ", ": ", ") ", "':", " - "]:
        for rest in ("Zqalice", "patient=Zqalice", "Zqalice failed", "denied Zqalice"):
            for raw in (
                f"cannot open file {quote}{target}{mark}{rest}{quote}: No such file or directory",
                f"cannot open file {quote}{target}{quote}{mark}{rest}",
                f"Error in read.csv({quote}{target}{mark}{rest}{quote}) : unknown input format",
            ):
                out = diagrrun.rows([{"message": raw}], diagdetail.Scrubber().text)[0]["message"]
                assert "Zq" not in out and "xn" not in out, (raw, out)


@pytest.mark.parametrize(
    "raw",
    [
        "✖ The file '/Users/Zqa/Zqb Project For The Zqc Study Group/Zqd\n  Final Zqresults And Zqe' does not exist.",
        "Cannot open /Users/Zqa/Zqb Zqc\n  Zqd Zqe\n  Zqf.csv now",
        "Can't find Zqa Zqb\n  Zqc/Zqd.csv",
        "Cannot find data file: Zqn's Zqo",
        "'Zqname' ist keine existierende Datei",
        "Can't save to Zqname.",
        "`path` does not exist: ‘Zqname’",
        "Unable to open file Zqfile.xlsm",
        "Could not resolve host: zqhost.lab.org",
        "lexical error: invalid char in json text.\n        Zqpatient,1,2\n        (right here) ------^",
        "Cannot use '/Users/Zqa/Zqb Project For The Study/Zqu aaaa\nbbbb cccc 1. Zqv Zqw'.",
        "s.R:3:5: unexpected symbol\n2: y <- c(1,\n3: Zqi Zqj\n        ^",
        "scan() expected 'a real', got 'Zqseven'",
        "invalid multibyte string at '<e9>Zrzq'",
        "Line starting 'Zqa Zqb no colon ...' is malformed!",
        "First discarded non-empty line: <<Zqa,Zqb,3>>",
        "'Zqname'不存在",
        "Cannot find data file: Zqp '18 Zqq",
        "Error in `f()`:\n! Unknown colour name: Zqasmith",
        "Discrete value supplied to a continuous scale.\nℹ Example values: Zq734511 and 2.",
        "invalid fontface Zqasmith",
        "3:5: 意外的符号\n2: y <- c(1,\n3: Zqc Zqd",
    ],
    ids=["cli-wrap", "bare-wrap", "relative-wrap", "apostrophe", "german", "save-to", "path-of"]
    + ["xlsm", "host", "json-data", "flush-wrap", "source-lines", "scan-value", "multibyte"]
    + ["dcf-line", "fread-line", "chinese-bare", "open-quote"]
    + ["colour-value", "example-values", "fontface", "local-syntax"],
)
def test_shapes_found_by_the_independent_review(raw):
    out = diagrrun.rows([{"message": raw}], diagdetail.Scrubber().text)[0]["message"]
    assert "zq" not in out.lower(), out


def test_a_data_value_leaves_no_fingerprint_and_the_reason_stays():
    """短的数据值能从散列反推，所以只写 `<text>`。"""
    assert diagrrun.strip_paths("scan() expected 'a real', got 'Zq'") == (
        "scan() expected 'a real', got '<text>'"
    )
    assert re.fullmatch(
        rf"<path {ID}\.r>:3:5: unexpected symbol",
        diagrrun.strip_paths("s.R:3:5: unexpected symbol\n3: Zqi Zqj\n   ^"),
    )


def test_a_syntax_error_in_another_language_keeps_its_position():
    assert re.fullmatch(
        rf"<path {ID}\.r>:1:3:", diagrrun.strip_paths("syn.R:1:3: 意外的符号\n1: Zqa Zqb")
    )


def test_the_reported_apostrophe_case_does_not_reach_the_sent_rows():
    raw = (
        "cannot open file '/Users/patients' study/Secret Patient 1.csv': No such file or directory"
    )
    out = diagrrun.strip_paths(raw)
    assert re.fullmatch(rf"cannot open file '<path {ID}\.csv>': No such file or directory", out), (
        out
    )


def test_the_quoted_system_reason_after_a_file_name_stays():
    raw = "cannot open compressed file '/x/patients' a.rds', probable reason 'No such file or directory'"
    assert re.fullmatch(
        rf"cannot open compressed file '<path {ID}\.rds>', probable reason 'No such file or directory'",
        diagrrun.strip_paths(raw),
    )


def test_same_file_gets_the_same_stand_in():
    out = diagrrun.strip_paths(
        "cannot open file 'a/x.csv'\ntried 'a/x.csv'\ncannot open file 'b/x.csv'"
    )
    ids = re.findall(rf"<path ({ID})\.csv>", out)
    assert len(ids) == 3 and ids[0] == ids[1] != ids[2]


def test_a_very_long_message_is_cut_after_it_is_cleaned():
    raw = (
        "x" * (diagrrun.MESSAGE_CHARS - 20)
        + " 'C:\\Users\\Zhang San\\课题\\scores.csv'\n"
        + "y" * 9000
    )
    out = diagrrun.rows([{"message": raw}], diagdetail.Scrubber().text)[0]["message"]
    assert len(out) == diagrrun.MESSAGE_CHARS + 1 and out.endswith("…")
    assert "Users" not in out and "Zhang" not in out


@pytest.mark.parametrize(
    "raw",
    ["'" * 100000, "a/" * 50000, "C:\\" * 33000, "a." * 50000, "a" * 100000, " '" * 50000]
    + [": No such file /" * 6000, "object '" * 12000]
    + [", " + " " * 99997 + "x", "a\n " * 33000, "'\n " * 33000, "file's " * 14000],
    ids=[
        "quotes",
        "slashes",
        "drive",
        "dots",
        "word",
        "openers",
        "errors",
        "objects",
        "reason-spaces",
        "wrapped",
        "wrapped-quotes",
        "apostrophes",
    ],  # 不给就拿整串当用例 id，Windows 上超长
)
def test_cleaning_stays_fast_on_hostile_text(raw):
    import time

    start = time.process_time()  # CPU 时间：机器停顿不算数，只抓正则回溯
    diagrrun.strip_paths(raw)
    assert time.process_time() - start < 1


def _session(root, **fields):
    s = nativesession.NativeSession(
        session_id=fields.pop("sid", "native-1"),
        descriptor={"metadata": {"project_root": str(root)}},
        ggplot_target=SimpleNamespace(),
    )
    for key, value in fields.items():
        setattr(s, key, value)
    return s


def test_only_failed_r_sessions_are_recorded(tmp_path):
    err = {"message": "boom"}
    ended = {"state": nativesession.ENDED}
    python = _session(tmp_path, **ended, exit_code=1)
    python.ggplot_target = None
    rows = diagrrun.failures(
        [
            _session(tmp_path, **ended, exit_code=1, script_error=err),
            _session(tmp_path, **ended, exit_code=0),
            _session(tmp_path, **ended, exit_code=143, cancelled=True),
            _session(tmp_path, state=nativesession.BARRIER),
            _session(
                tmp_path,
                state=nativesession.FAILED,
                exit_code=3,
                terminal_error={"code": "bridge_child_exited", "detail": "/Users/x"},
            ),
            python,
        ]
    )
    assert [(r["message"], r["code"], r["exit_code"]) for r in rows] == [
        ("boom", None, 1),
        (None, "bridge_child_exited", 3),
    ]
    many = [_session(tmp_path, **ended, exit_code=i + 1) for i in range(30)]
    assert [r["exit_code"] for r in diagrrun.failures(many)] == list(range(21, 31))


def test_r_version_comes_from_the_handshake_and_junk_is_dropped(tmp_path):
    s = _session(tmp_path)
    s.note_hello({"pid": 1, "language_version": "4.6.2"})
    assert s.language_version == "4.6.2"
    other = _session(tmp_path)
    other.note_hello({"pid": 1, "language_version": "C:\\Users\\x"})
    assert other.language_version == ""


def test_reason_is_in_the_sent_bundle_and_nowhere_in_the_exported_one(client, world, monkeypatch):
    proj = detail._project(client, world["tmp"])
    registry = nativesession.NativeSessionRegistry()
    failed = _session(
        proj.resolve(),
        state=nativesession.ENDED,
        exit_code=1,
        language_version="4.6.2",
        script_error={
            "message": f"R_CANARY cannot open file '{world['home']}/patients' 课题/scores.csv'"
        },
    )
    elsewhere = _session(
        world["tmp"] / "other",
        sid="native-2",
        state=nativesession.ENDED,
        exit_code=1,
        script_error={"message": "OTHER_PROJECT_CANARY"},
    )
    for s in (failed, elsewhere):
        registry._sessions[s.session_id] = s
    monkeypatch.setattr(nativesession, "REGISTRY", registry)

    _prep, sent = detail._prepare(client)
    (row,) = json.loads(sent.read("detail-runs.json"))["r_failures"]
    assert (row["exit_code"], row["r_version"], row["code"]) == (1, "4.6.2", None)
    assert re.fullmatch(rf"R_CANARY cannot open file '<path {ID}\.csv>'", row["message"])
    blob = detail._blob(sent)
    assert (
        "scores" not in blob
        and "课题" not in blob
        and "patients'" not in blob
        and "OTHER_PROJECT_CANARY" not in blob
    )

    for response in (
        client.get("/api/diagnostics/bundle"),
        client.post("/api/diagnostics/bundle", json=detail.PAYLOAD),
    ):
        assert response.status_code == 200
        exported = zipfile.ZipFile(io.BytesIO(response.data))
        assert "R_CANARY" not in detail._blob(exported)
