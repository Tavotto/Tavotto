"""找不到数据时的恢复是各语言共用的一套：认出缺哪个 → 放进副本 → 重跑成功。

`CASES` 必须覆盖 `sourcelang.LANGUAGES`：登记了新语言却没有样例，这里直接失败。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

from tavotto.engine import (
    inputremap,
    missingdata,
    projectreplica as pr,
    replicaputback as rp,
    sourcelang,
)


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
def places(tmp_path, monkeypatch):
    """`(项目, 备好的副本, 副本里的运行目录, 用户另放的数据)`。"""
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(pr, "_idle", [])
    monkeypatch.setattr(pr, "_swept", True)
    monkeypatch.setattr(rp, "_ours", {})
    monkeypatch.setattr(rp, "_kept", {})
    monkeypatch.setattr(rp, "_late", {})
    project = tmp_path / "project"
    (project / "plots").mkdir(parents=True)
    (project / "plots" / "here.csv").write_text("x\n1\n", encoding="utf-8")
    kept = tmp_path / "elsewhere" / "input.csv"
    kept.parent.mkdir()
    kept.write_text("x,y\n1,2\n2,3\n", encoding="utf-8")
    replica = pr.create(project)
    return project, replica, replica.root / "plots", kept


def stage(replica, work, source, language, rules, misses=()):
    """回放好的那几处，从运行目录算起。`misses` 是在运行目录里缺过的。"""
    folder = work.relative_to(replica.root)
    wanted = missingdata.needed(
        replica.project,
        replica.project / folder,
        source,
        language,
        rules,
        misses,
    )
    missingdata.put(replica, wanted)
    return [Path(p.rel).relative_to(folder).as_posix() for p in wanted]


def rule(requested, to):
    return [{"kind": "file", "from": requested, "to": str(to)}]


@pytest.mark.parametrize("language", sorted(CASES))
def test_names_the_missing_file(language, places):
    case = CASES[language]
    found = missingdata.find(case.source, case.report, places[2], language)
    assert found == missingdata.Missing("data/input.csv", False)


@pytest.mark.parametrize("language", sorted(CASES))
def test_real_run_recovers_and_leaves_the_project_alone(language, places):
    project, replica, work, kept = places
    case = CASES[language]
    if case.command is None:
        pytest.skip(f"no {language} interpreter on this machine")
    script = work / f"fig{case.suffix}"

    def run():
        script.write_text(case.source, encoding="utf-8")
        return subprocess.run(
            [*case.command, str(script)],
            cwd=work,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )

    failed = run()
    assert failed.returncode != 0
    found = missingdata.find(case.source, failed.stderr, work, language)
    assert found is not None
    rules = [inputremap.derive(found.requested, str(kept), chosen_is_dir=False)]
    script.unlink()
    placed = stage(replica, work, case.source, language, rules, [found.requested])
    assert placed == [found.requested]
    rp.start(replica, relative_lands=True, native=True)

    again = run()
    assert (again.returncode, again.stdout) == (0, "2"), again.stderr
    script.unlink()
    assert rp.put_back(replica, completed=True) == rp.Report()
    assert sorted(p.name for p in project.rglob("*")) == ["here.csv", "plots"]
    assert kept.read_text(encoding="utf-8") == "x,y\n1,2\n2,3\n"


@pytest.mark.parametrize(
    ("source", "report", "requested"),
    [
        (
            'read_excel("data/input.csv")',
            "无法打开文件'data/input.csv': No such file",
            "data/input.csv",
        ),
        (
            'read_excel("data/input.csv")',
            "`path` does not exist: ‘data/input.csv’",
            "data/input.csv",
        ),
        ('fread("x.csv")', "File 'x.csv' does not exist. getwd()=='/tmp/w'", "x.csv"),
        ('read.csv("./DATA")', "cannot open file './DATA'", "./DATA"),
        (
            'for (i in 1:3) read.csv(paste0("s_", i, ".csv"))',
            "cannot open file 's_1.csv'",
            "s_1.csv",
        ),
        ('read.csv(sprintf("d/s_%02d.csv", 1))', "cannot open file 'd/s_01.csv'", "d/s_01.csv"),
        ('p <- "in/a.csv"\nd <- read.csv(p)', "cannot open file 'in/a.csv'", "in/a.csv"),
        ('# old: "ignore.csv"\nread.csv("real.csv")', "'ignore.csv' ... 'real.csv'", "real.csv"),
        ('d <- read.csv("a.csv")\nwrite.csv(d, "a.csv")', "cannot open file 'a.csv'", "a.csv"),
    ],
)
def test_ways_of_writing_a_path(source, report, requested, places):
    found = missingdata.find(source, report, places[2], "r")
    assert found is not None and found.requested == requested


def test_an_absolute_path_inside_the_run_folder_is_the_relative_one(places):
    work = places[2]
    report = f"cannot open file '{work / 'data' / 'input.csv'}'"
    found = missingdata.find('xlsread("data/input.csv")', report, work, "r")
    assert found == missingdata.Missing("data/input.csv", False)


@pytest.mark.parametrize(
    ("source", "report"),
    [
        ('p <- get("weight")', "object 'weight' not found"),
        ('p <- get("rate.mean")', "object 'rate.mean' not found"),
        ('read.csv("a.csv")', "cannot open file 'b.csv': No such file or directory"),
        ('read.csv("a/raw.csv")', "cannot open file 'b/raw.csv': No such file or directory"),
        ('read.csv("data/input.csv")', "cannot open the connection"),
        ('read.csv("here.csv")', "invalid field in 'here.csv'"),
        ('read.csv("here.csv/x.csv")', "cannot open file 'here.csv/x.csv'"),
        ('write.csv(d, "out/t.csv")', "cannot open file 'out/t.csv': No such file or directory"),
        ('write.csv(d, file.path("out", "t.csv"))', "cannot open file 'out/t.csv'"),
        ('o <- "out/t.csv"\nwrite.csv(d, o)', "cannot open file 'out/t.csv'"),
        ('ggsave("out/p.png")', "cannot open file 'out/p.png'"),
        ('o <- file.path("out", "t.csv")\nwrite.csv(d, o)', "cannot open file 'out/t.csv'"),
        ('con <- file("out/t.csv", open = "wt")', "cannot open file 'out/t.csv'"),
    ],
)
def test_unproven_failures_stay_ordinary_errors(source, report, places):
    assert missingdata.find(source, report, places[2], "r") is None


@pytest.mark.parametrize("requested", ["../../escaped.csv", "here.csv", "/gone/input.csv"])
def test_never_writes_outside_the_copy_or_over_a_file(places, requested):
    _, replica, work, kept = places
    before = sorted(p for p in replica.home.parent.parent.rglob("*") if p.is_file())
    source = f'read.csv("{requested}")'
    assert stage(replica, work, source, "r", rule(requested, kept)) == []
    assert sorted(p for p in replica.home.parent.parent.rglob("*") if p.is_file()) == before
    assert (work / "here.csv").read_text(encoding="utf-8") == "x\n1\n"


def test_a_folder_rule_serves_every_file_the_script_names(places):
    _, replica, work, kept = places
    (kept.parent / "b.csv").write_text("b", encoding="utf-8")
    (kept.parent / "unrelated.csv").write_text("u", encoding="utf-8")
    rules = [{"kind": "prefix", "from": "data", "to": str(kept.parent)}]
    source = (
        'read.csv("data/input.csv"); read.csv("data/b.csv"); write.csv(d, "data/unrelated.csv")'
    )
    assert stage(replica, work, source, "r", rules) == ["data/input.csv", "data/b.csv"]
    assert not (work / "data" / "unrelated.csv").exists()


def _provide(places):
    _, replica, work, kept = places
    source = 'read.csv("data/input.csv")'
    assert stage(replica, work, source, "r", rule("data/input.csv", kept))
    rp.start(replica, relative_lands=True, native=True)
    return work / "data" / "input.csv"


@pytest.mark.parametrize("completed", [True, False])
def test_provided_data_never_reaches_the_project(places, completed):
    project, replica, work, _ = places
    _provide(places)
    (work / "result.csv").write_text("r", encoding="utf-8")
    report = rp.put_back(replica, completed=completed)
    assert report.written == ["plots/result.csv"]
    assert not (project / "plots" / "data").exists()


@pytest.mark.parametrize("finished", [True, False], ids=["list-lost", "still-running"])
def test_a_crash_does_not_bring_provided_data_into_the_project(places, finished):
    project, replica, work, _ = places
    _provide(places)
    (work / "result.csv").write_text("r", encoding="utf-8")
    if finished:
        (replica.holder / rp.NOTHING_DUE_FILE).unlink()
    report = rp.recover(replica.holder)
    assert report is not None and not report.kept_aside
    assert (project / "plots" / "result.csv").read_text(encoding="utf-8") == "r"
    assert not (project / "plots" / "data").exists()


def test_what_the_script_itself_wrote_over_provided_data_is_a_result(places):
    project, replica, _, kept = places
    _provide(places).write_text("cleaned by the script", encoding="utf-8")
    assert rp.put_back(replica, completed=True).written == ["plots/data/input.csv"]
    assert kept.read_text(encoding="utf-8").startswith("x,y")
    assert (project / "plots" / "data" / "input.csv").read_text(encoding="utf-8") == (
        "cleaned by the script"
    )


def test_the_next_copy_starts_without_the_provided_data(places):
    project, replica, _, _ = places
    _provide(places)
    assert replica.is_current()
    rp.put_back(replica, completed=True)
    pr.release(replica)
    again = pr.create(project)
    assert again.root == replica.root
    assert not (again.root / "plots" / "data").exists()


@pytest.mark.parametrize("name", ["fig.R", "fig.r", "fig.py"])
def test_a_script_that_rewrites_its_own_source_does_not_change_the_users(places, name):
    project, _, _, _ = places
    (project / name).write_text("mine", encoding="utf-8")
    replica = pr.create(project)
    replica.sources = (".py", ".r")
    rp.start(replica, relative_lands=True, native=True)
    (replica.root / name).write_text("rewritten", encoding="utf-8")
    assert rp.put_back(replica, completed=True) == rp.Report()
    assert (project / name).read_text(encoding="utf-8") == "mine"
    (replica.root / name).unlink()
    rp.put_back(replica, completed=True)
    assert (project / name).exists()


def test_a_read_only_original_gives_a_writable_copy(places):
    kept = places[3]
    kept.chmod(0o444)
    _provide(places).write_text("changed", encoding="utf-8")
    assert kept.read_text(encoding="utf-8").startswith("x,y")
    kept.chmod(0o644)


@pytest.mark.skipif(os.name == "nt", reason="creating links needs a privilege on Windows")
def test_a_link_as_the_chosen_file_is_copied_not_linked(places, tmp_path):
    project, replica, work, kept = places
    link = tmp_path / "link.csv"
    link.symlink_to(kept)
    kept.chmod(0o444)
    assert stage(replica, work, 'read.csv("d/i.csv")', "r", rule("d/i.csv", link))
    placed = work / "d" / "i.csv"
    assert not placed.is_symlink()
    placed.write_text("changed", encoding="utf-8")
    assert kept.read_text(encoding="utf-8").startswith("x,y")
    assert kept.stat().st_mode & 0o222 == 0
    kept.chmod(0o644)


@pytest.mark.skipif(os.name == "nt", reason="creating links needs a privilege on Windows")
def test_does_not_follow_a_link_out_of_the_copy(places, tmp_path):
    _, replica, work, kept = places
    (tmp_path / "outside").mkdir()
    (work / "data").symlink_to(tmp_path / "outside", target_is_directory=True)
    source = 'read.csv("data/input.csv")'
    with pytest.raises(pr.ReplicaUnavailable):
        stage(replica, work, source, "r", rule("data/input.csv", kept))
    assert not list((tmp_path / "outside").iterdir())


def test_a_script_that_reaches_above_the_project_runs_in_place(places):
    _, replica, work, kept = places
    source = 'read.csv("data/input.csv"); read.csv("../../shared/ref.csv")'
    assert stage(replica, work, source, "r", rule("data/input.csv", kept)) == []


def test_numbered_files_come_together_and_nothing_else_does(places):
    _, replica, work, kept = places
    for name in ("s_1.csv", "s_2.csv", "other.csv", "s_1.txt"):
        (kept.parent / name).write_text(name, encoding="utf-8")
    source = 'for (i in 1:2) read.csv(paste0("raw/s_", i, ".csv"))'
    rules = [{"kind": "prefix", "from": "raw", "to": str(kept.parent)}]
    assert stage(replica, work, source, "r", rules) == []
    assert stage(replica, work, source, "r", rules, ["raw/s_1.csv"]) == [
        "raw/s_1.csv",
        "raw/s_2.csv",
    ]


def test_the_replay_refuses_data_that_changed_after_the_run(places, tmp_path, monkeypatch):
    project, _, _, kept = places
    source, rules = 'read.csv("d.csv")', rule("d.csv", kept)
    monkeypatch.setattr(inputremap, "rules_for", lambda _root: rules)
    provided = missingdata.needed(project, project, source, "r", rules)
    (tmp_path / "replay").mkdir()
    assert missingdata.put_for_replay(project, tmp_path / "replay", provided)
    assert (tmp_path / "replay" / "d.csv").read_bytes() == kept.read_bytes()
    kept.write_text("x,y\n9,9\n", encoding="utf-8")
    (tmp_path / "again").mkdir()
    assert not missingdata.put_for_replay(project, tmp_path / "again", provided)


def test_changing_only_the_permissions_of_provided_data_is_not_a_result(places):
    project, replica, _, _ = places
    _provide(places).chmod(0o444)
    assert rp.put_back(replica, completed=True) == rp.Report()
    assert not (project / "plots" / "data").exists()


@pytest.mark.parametrize("name", ["parameters.m", "tables.R"])
def test_a_python_script_can_still_update_files_other_languages_read(places, name):
    project, _, _, _ = places
    (project / name).write_text("old", encoding="utf-8")
    replica = pr.create(project)
    rp.start(replica, relative_lands=True, native=True)
    (replica.root / name).write_text("new!", encoding="utf-8")
    assert rp.put_back(replica, completed=True).written == [name]


def test_an_interrupted_copy_leaves_nothing_for_the_script_to_read(places, monkeypatch):
    project, replica, work, kept = places

    def half(source, target):
        Path(target).write_text("x,y\n1", encoding="utf-8")
        raise OSError("disk went away")

    monkeypatch.setattr(pr, "_copy_file", half)
    with pytest.raises(pr.ReplicaUnavailable):
        stage(replica, work, 'read.csv("d/i.csv")', "r", rule("d/i.csv", kept))
    assert not (work / "d").exists()
    assert not (replica.holder / pr.INCOMING_FILE).exists()


def test_too_many_files_is_refused_instead_of_cut_short(places, monkeypatch):
    project, _, _, kept = places
    for i in range(6):
        (kept.parent / f"s_{i}.csv").write_text("x", encoding="utf-8")
    source = 'for (i in 0:5) read.csv(sprintf("raw/s_%d.csv", i))'
    rules = [{"kind": "prefix", "from": "raw", "to": str(kept.parent)}]
    got = missingdata.needed(project, project, source, "r", rules, ["raw/s_0.csv"])
    assert len(got) == 6
    for limit in ("MAX_PROVIDED", "MAX_LISTED"):
        with monkeypatch.context() as patch:
            patch.setattr(missingdata, limit, 5)
            with pytest.raises(OverflowError):
                missingdata.needed(project, project, source, "r", rules, ["raw/s_0.csv"])


def test_a_climb_joined_from_pieces_also_keeps_the_script_in_place(places):
    _, replica, work, kept = places
    source = 'read.csv("d.csv"); ref <- file.path("..", "..", "reference.csv")'
    assert stage(replica, work, source, "r", rule("d.csv", kept)) == []


def test_same_name_in_two_folders_is_two_different_files(places):
    project, _, _, kept = places
    source = 'setwd("A"); a <- read.csv("input.csv"); setwd("../B"); b <- read.csv("input.csv")'
    rules = [inputremap.derive("A/input.csv", str(kept), chosen_is_dir=False)]
    misses = ["A/input.csv", "B/input.csv"]
    got = missingdata.needed(project, project / "plots", source, "r", rules, misses)
    assert [p.rel for p in got] == ["plots/A/input.csv"]


def test_a_miss_is_new_only_once_however_many_there_are(places, monkeypatch):
    project = places[0]
    monkeypatch.setattr(inputremap, "MAX_MISSES", 3)
    names = ["a", "b", "c", "d"]
    assert [inputremap.note_miss(project, "f.R", n) for n in names] == [True, True, True, False]
    assert not any(inputremap.note_miss(project, "f.R", n) for n in names)


@pytest.mark.skipif(os.name == "nt", reason="creating links needs a privilege on Windows")
def test_the_replay_refuses_a_link_that_now_leads_elsewhere(places, tmp_path, monkeypatch):
    project, _, _, kept = places
    link = tmp_path / "latest.csv"
    link.symlink_to(kept)
    rules = rule("d.csv", link)
    monkeypatch.setattr(inputremap, "rules_for", lambda _root: rules)
    provided = missingdata.needed(project, project, 'read.csv("d.csv")', "r", rules)
    assert missingdata.still_bound(project, provided)
    (tmp_path / "b.csv").write_text("x,y\n9,9\n", encoding="utf-8")
    link.unlink()
    link.symlink_to(tmp_path / "b.csv")
    assert not missingdata.still_bound(project, provided)


def test_a_figure_drawn_before_the_location_changed_is_not_current(places, monkeypatch):
    project, _, _, kept = places
    rules = rule("d.csv", kept)
    provided = missingdata.needed(project, project, 'read.csv("d.csv")', "r", rules)
    other = kept.with_name("other.csv")
    other.write_text("x,y\n9,9\n", encoding="utf-8")
    monkeypatch.setattr(inputremap, "rules_for", lambda _root: rule("d.csv", other))
    assert not missingdata.still_bound(project, provided)


def test_a_real_name_with_brackets_is_a_file_not_a_pattern(tmp_path):
    chosen = tmp_path / "sample[1].csv"
    chosen.write_text("x", encoding="utf-8")
    got = inputremap.derive("data/sample[1].csv", str(chosen), chosen_is_dir=False)
    assert got["to"] in (str(chosen), str(tmp_path))


@pytest.mark.parametrize(
    "source",
    [
        'ref <- file.path("..",\n  "../reference.csv")',
        'up <- ".."\nref <- file.path(up, "..", "reference.csv")',
        'setwd("..")\nref <- "../reference.csv"',
    ],
)
def test_climbing_out_in_steps_keeps_the_script_in_place(places, source):
    _, replica, work, kept = places
    source = 'read.csv("d.csv")\n' + source
    assert stage(replica, work, source, "r", rule("d.csv", kept)) == []


@pytest.mark.parametrize("folder_change", ['setwd("out")', 'setwd("out"); setwd("..")', ""])
def test_named_files_come_along_even_if_the_script_changes_folder(places, folder_change):
    _, replica, work, kept = places
    (kept.parent / "ref.csv").write_text("r", encoding="utf-8")
    source = (
        f'read.csv("data/input.csv")\n{folder_change}\n'
        'if (file.exists("data/ref.csv")) read.csv("data/ref.csv")'
    )
    rules = [{"kind": "prefix", "from": "data", "to": str(kept.parent)}]
    assert stage(replica, work, source, "r", rules) == ["data/input.csv", "data/ref.csv"]


@pytest.mark.parametrize("miss", ["out/input.csv", "out/data/input.csv"])
def test_optional_files_are_found_where_the_script_moved_to(places, miss):
    """换目录之后才按条件读的：放少了脚本照样跑完，图是缺的。"""
    project, _, _, kept = places
    (kept.parent / "ref.xlsx").write_text("r", encoding="utf-8")
    name = miss.removeprefix("out/")
    (kept.parent / "data").mkdir()
    for folder in (kept.parent, kept.parent / "data"):
        (folder / "input.csv").write_text("x", encoding="utf-8")
    source = (
        f'setwd("out")\nread.csv("{name}")\nif (file.exists("ref.xlsx")) read_excel("ref.xlsx")'
    )
    rules = [{"kind": "prefix", "from": "out", "to": str(kept.parent)}]
    got = missingdata.needed(project, project / "plots", source, "r", rules, [miss])
    assert sorted(p.rel for p in got) == sorted([f"plots/{miss}", "plots/out/ref.xlsx"])


@pytest.mark.parametrize(
    "language, source",
    [
        ("r", 'setwd("out")\nif (file.exists("ref.xlsx")) read_excel("ref.xlsx")'),
        ("r", 'd <- "out"\nsetwd(d)\nif (file.exists("ref.xlsx")) read_excel("ref.xlsx")'),
        ("python", 'os.chdir("out")\nif os.path.isfile("ref.xlsx"): load("ref.xlsx")'),
        ("matlab", "cd('out')\nif isfile('ref.xlsx'), readtable('ref.xlsx'), end"),
    ],
)
def test_a_folder_the_script_names_is_searched_without_a_miss_there(places, language, source):
    project, _, _, kept = places
    (project / "plots" / "out").mkdir()
    (kept.parent / "ref.xlsx").write_text("r", encoding="utf-8")
    rules = [{"kind": "prefix", "from": "out", "to": str(kept.parent)}]
    got = missingdata.needed(project, project / "plots", source, language, rules)
    assert [p.rel for p in got] == ["plots/out/ref.xlsx"]


def test_a_name_that_belongs_to_another_folder_is_not_added_here(places):
    _, replica, work, kept = places
    (kept.parent / "b.csv").write_text("b", encoding="utf-8")
    source = 'read.csv("data/input.csv"); read.csv(file.path("other", "b.csv"))'
    rules = [{"kind": "prefix", "from": "data", "to": str(kept.parent)}]
    assert stage(replica, work, source, "r", rules, ["data/input.csv"]) == ["data/input.csv"]


def test_one_step_up_inside_the_project_is_allowed(places):
    project, _, _, kept = places
    source = 'up <- ".."\nread.csv(file.path(up, "data", "input.csv"))'
    rules = rule("../data/input.csv", kept)
    misses = ["../data/input.csv"]
    got = missingdata.needed(project, project / "plots", source, "r", rules, misses)
    assert [p.rel for p in got] == ["data/input.csv"]


def test_an_excel_lock_file_next_to_the_data_is_ignored(places):
    _, replica, work, kept = places
    for name in ("input.xlsx", "~$input.xlsx"):
        (kept.parent / name).write_text("x", encoding="utf-8")
    rules = [{"kind": "prefix", "from": "data", "to": str(kept.parent)}]
    got = stage(replica, work, 'read_excel("data/input.xlsx")', "r", rules, ["data/input.xlsx"])
    assert got == ["data/input.xlsx"]


def test_a_rewrite_that_keeps_size_and_time_is_still_a_result(places):
    placed = _provide(places)
    was = placed.stat()
    fresh = placed.with_name("fresh")
    fresh.write_bytes(placed.read_bytes().replace(b"1,2", b"7,8"))
    os.utime(fresh, ns=(was.st_atime_ns, was.st_mtime_ns))
    fresh.replace(placed)
    assert rp.put_back(places[1], completed=True).written == ["plots/data/input.csv"]
