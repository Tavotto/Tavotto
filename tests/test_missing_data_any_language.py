"""找不到数据时的恢复是各语言共用的一套：认出缺哪个 → 放进副本 → 重跑成功。

`CASES` 必须覆盖 `sourcelang.LANGUAGES`：登记了新语言却没有样例，这里直接失败。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass

import pytest

from tavotto.engine import inputremap, missingdata, sourcelang


@dataclass(frozen=True)
class Case:
    source: str
    report: str
    suffix: str
    command: tuple[str, ...] | None


def _rscript() -> str | None:
    return os.environ.get("TAVOTTO_TEST_RSCRIPT") or shutil.which("Rscript")


R_SOURCE = (
    'stopifnot(length(list.files("data")) == 1 || !dir.exists("data"))\n'
    'd <- read.csv(file.path("data", "input.csv"))\ncat(nrow(d))\n'
)
CASES = {
    sourcelang.PYTHON: Case(
        'import csv\nrows = list(csv.DictReader(open("data/input.csv")))\nprint(len(rows), end="")\n',
        "FileNotFoundError: [Errno 2] No such file or directory: 'data/input.csv'",
        ".py",
        (sys.executable,),
    ),
    sourcelang.R: Case(
        R_SOURCE,
        "cannot open file 'data/input.csv': No such file or directory",
        ".R",
        (_rscript(), "--vanilla") if _rscript() else None,
    ),
    sourcelang.MATLAB: Case(
        "T = readtable('data/input.csv');\nplot(T.x, T.y)\n",
        "Unable to find or open 'data/input.csv'. Check the path and filename or file permissions.",
        ".m",
        None,
    ),
}


def test_every_registered_language_has_a_case():
    assert set(CASES) == set(sourcelang.LANGUAGES)


@pytest.fixture
def places(tmp_path):
    copy = tmp_path / "copy"
    work = copy / "plots"
    work.mkdir(parents=True)
    kept = tmp_path / "elsewhere" / "input.csv"
    kept.parent.mkdir()
    kept.write_text("x,y\n1,2\n2,3\n", encoding="utf-8")
    return copy, work, kept


@pytest.mark.parametrize("language", sorted(CASES))
def test_names_the_missing_file(language, places):
    _, work, _ = places
    case = CASES[language]
    found = missingdata.find(case.source, case.report, work)
    assert found == missingdata.Missing("data/input.csv", False)


@pytest.mark.parametrize("language", sorted(CASES))
def test_real_run_recovers_after_the_user_points_at_the_file(language, places):
    copy, work, kept = places
    case = CASES[language]
    if case.command is None:
        pytest.skip(f"no {language} interpreter on this machine")
    script = work / f"fig{case.suffix}"
    script.write_text(case.source, encoding="utf-8")

    def run():
        return subprocess.run(
            [*case.command, str(script)], cwd=work, capture_output=True, text=True, timeout=60
        )

    failed = run()
    assert failed.returncode != 0
    found = missingdata.find(case.source, failed.stderr, work)
    assert found is not None
    rule = inputremap.derive(found.requested, str(kept), chosen_is_dir=False)
    assert missingdata.place(copy, work, found.requested, [rule]) == work / "data" / "input.csv"

    again = run()
    assert (again.returncode, again.stdout) == (0, "2"), again.stderr
    assert script.read_text(encoding="utf-8") == case.source
    assert kept.read_text(encoding="utf-8") == "x,y\n1,2\n2,3\n"


@pytest.mark.parametrize(
    "report",
    [
        "无法打开文件'data/input.csv': No such file or directory",
        "cannot open compressed file 'data/input.csv', probable reason 'No such file or directory'",
        "`path` does not exist: ‘data/input.csv’",
    ],
)
def test_wording_and_locale_do_not_matter(report, places):
    found = missingdata.find('x <- read_excel("data/input.csv")', report, places[1])
    assert found is not None and found.requested == "data/input.csv"


@pytest.mark.parametrize(
    ("source", "report"),
    [
        ('p <- get("weight")', "object 'weight' not found"),
        ('read.csv("a.csv")', "cannot open file 'b.csv': No such file or directory"),
        ('read.csv("data/input.csv")', "cannot open the connection"),
        ('read.csv("here.csv")', "invalid field in 'here.csv'"),
    ],
)
def test_unproven_failures_stay_ordinary_errors(source, report, places):
    (places[1] / "here.csv").write_text("x\n1\n", encoding="utf-8")
    assert missingdata.find(source, report, places[1]) is None


def test_never_writes_outside_the_copy_or_over_a_file(places, tmp_path):
    copy, work, kept = places

    def rule(requested):
        return [{"kind": "file", "from": requested, "to": str(kept)}]

    outside = "../../escaped.csv"
    assert missingdata.place(copy, work, outside, rule(outside)) is None
    assert not (tmp_path / "escaped.csv").exists()
    (work / "own.csv").write_text("mine", encoding="utf-8")
    assert missingdata.place(copy, work, "own.csv", rule("own.csv")) is None
    assert (work / "own.csv").read_text(encoding="utf-8") == "mine"
    absolute = str(tmp_path / "gone" / "input.csv")
    assert missingdata.place(copy, work, absolute, rule(absolute)) is None
    assert not (tmp_path / "gone").exists()


def test_a_read_only_original_gives_a_writable_copy(places):
    copy, work, kept = places
    kept.chmod(0o444)
    rules = [{"kind": "file", "from": "data/input.csv", "to": str(kept)}]
    placed = missingdata.place(copy, work, "data/input.csv", rules)
    placed.write_text("changed", encoding="utf-8")
    assert kept.read_text(encoding="utf-8").startswith("x,y")
    kept.chmod(0o644)


@pytest.mark.skipif(os.name == "nt", reason="creating links needs a privilege on Windows")
def test_does_not_follow_a_link_out_of_the_copy(places, tmp_path):
    copy, work, kept = places
    (tmp_path / "project").mkdir()
    (work / "data").symlink_to(tmp_path / "project", target_is_directory=True)
    rules = [{"kind": "file", "from": "data/input.csv", "to": str(kept)}]
    assert missingdata.place(copy, work, "data/input.csv", rules) is None
    assert not list((tmp_path / "project").iterdir())
