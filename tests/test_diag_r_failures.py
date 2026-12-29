"""「用 R 运行」失败的原因进发送包、不进导出包（#3753），路径只留代号。"""

from __future__ import annotations

import io
import json
import re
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
        rf"读取 <path {ID}> 失败",
    ),
    "url-secret": (
        "cannot open URL 'https://alice:hunter2@data.example.org/a.csv?token=SECRETVALUE'",
        ["alice", "hunter2", "example", "SECRETVALUE", "token"],
        rf"cannot open URL '<url {ID}>'",
    ),
    "url-unquoted": (
        "HTTP 403 for https://data.example.org/a.csv?sig=SECRETVALUE now",
        ["example", "SECRETVALUE"],
        rf"HTTP 403 for <url {ID}> now",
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
    ],
)
def test_what_is_not_a_file_stays_readable(message):
    assert diagrrun.strip_paths(message) == message


def test_same_file_gets_the_same_stand_in():
    out = diagrrun.strip_paths("cannot open file 'a/x.csv'; tried 'a/x.csv' and 'b/x.csv'")
    ids = re.findall(rf"<path ({ID})\.csv>", out)
    assert len(ids) == 3 and ids[0] == ids[1] != ids[2]


def test_a_very_long_message_is_cut_after_it_is_cleaned():
    raw = (
        "x" * (diagrrun.MESSAGE_CHARS - 20) + r" 'C:\Users\Zhang San\课题\scores.csv' " + "y" * 9000
    )
    out = diagrrun.rows([{"message": raw}], diagdetail.Scrubber().text)[0]["message"]
    assert len(out) == diagrrun.MESSAGE_CHARS + 1 and out.endswith("…")
    assert "Users" not in out and "Zhang" not in out


@pytest.mark.parametrize(
    "raw",
    ["'" * 60000, "a/" * 30000, "C:\\" * 20000, "a." * 30000],
    ids=["quotes", "slashes", "drive", "dots"],  # 不给就拿整串当用例 id，Windows 上超长
)
def test_cleaning_stays_fast_on_hostile_text(raw):
    import time

    start = time.process_time()  # CPU 时间：机器停顿不算数，只抓正则回溯
    diagrrun.strip_paths(raw[:2100])  # R 侧只传 2000 字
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
        script_error={"message": f"R_CANARY cannot open file '{world['home']}/课题/scores.csv'"},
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
    assert "scores" not in blob and "课题" not in blob and "OTHER_PROJECT_CANARY" not in blob

    for response in (
        client.get("/api/diagnostics/bundle"),
        client.post("/api/diagnostics/bundle", json=detail.PAYLOAD),
    ):
        assert response.status_code == 200
        exported = zipfile.ZipFile(io.BytesIO(response.data))
        assert "R_CANARY" not in detail._blob(exported)
