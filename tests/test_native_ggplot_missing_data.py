"""R 脚本找不到数据：真 R、真端点走完「失败 → 认出 → 指认 → 重跑 → 编辑 → 导出改后的脚本」（ADR 0259）。"""

from __future__ import annotations

from pathlib import Path

import pytest

import tavotto.app as service
from tavotto import security
from tavotto.engine import nativesession, projectreplica
from test_native_ggplot_capture import COLD_START_TIMEOUT_S, _rscript_with_capture_packages

DRAW = """
p <- ggplot2::ggplot(d, ggplot2::aes(x, y)) + ggplot2::geom_point() + ggplot2::labs(title = "Signal")
"""


@pytest.fixture
def desk(tmp_path, monkeypatch):
    rscript = _rscript_with_capture_packages()
    monkeypatch.setenv("TAVOTTO_DATA_DIR", str(tmp_path / "state"))
    monkeypatch.setenv(projectreplica.ENV_SWITCH, "1")
    auth = security.SessionState("missing-data")
    monkeypatch.setitem(service.app.config, "TESTING", True)
    monkeypatch.setitem(service.app.config, "TAVOTTO_DESKTOP_MODE", True)
    monkeypatch.setitem(service.app.config, security.STATE_KEY, auth)
    client = service.app.test_client()
    client.set_cookie(security.COOKIE_NAME, auth.redeem("missing-data"))
    root = tmp_path / "项目"
    (root / "scripts").mkdir(parents=True)
    kept = tmp_path / "elsewhere"
    kept.mkdir()
    (kept / "input.csv").write_text("x,y\n1,2\n2,4\n3,3\n", encoding="utf-8")
    service.open_project(str(root))
    sessions = []

    class Desk:
        project, moved = root, kept
        source = root / "scripts" / "fig.R"

        def write(self, code):
            self.source.write_text(code, encoding="utf-8")
            self.before = self.files()

        def files(self):
            return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())

        def run(self):
            launched = client.post(
                "/api/native/ggplot2",
                json={
                    "script": "scripts/fig.R",
                    "object": "p",
                    "frame_pt": [288, 216],
                    "rscript": rscript,
                },
            )
            assert launched.status_code == 202, launched.get_json()
            session = nativesession.REGISTRY.get(launched.json["session"]["session_id"])
            sessions.append(session)
            session.wait_for_state(
                {nativesession.BARRIER, *nativesession.TERMINAL_STATES},
                timeout=COLD_START_TIMEOUT_S,
            )
            return session

        def point(self, requested, chosen):
            done = client.post(
                "/api/engine/input-remap",
                json={"requested": requested, "chosen": str(chosen), "chosen_kind": "file"},
            )
            assert done.status_code == 200, done.get_json()

        def edited_script(self, session, name):
            built = client.post(f"/api/native/sessions/{session.session_id}/build")
            assert built.status_code == 200, built.get_json()
            figure = built.json["descriptors"][0]["asset_id"]
            shown = client.post("/api/engine/render", json={"id": figure, "patches": []})
            title = next(e for e in shown.json["manifest"]["elements"] if e["gid"] == "plot.title")
            patch = {
                "gid": "plot.title",
                "identity": title["identity"],
                "prop": "color",
                "value": "#572B82",
            }
            client.post("/api/engine/render", json={"id": figure, "patches": [patch]})
            out = client.post(
                "/api/export",
                json={
                    "filename": name,
                    "scope": "original",
                    "formats": [],
                    "include_edited_script": True,
                    "original": {"figure_id": figure, "overrides": [patch]},
                },
            )
            return Path(out.json["export_dir"]) / f"{name}_edited.R", out.json["outputs"][0]

    Desk.client = client
    yield Desk()
    for session in sessions:
        if session.owned is not None and not session.owned.finished:
            session.cancel_owned()


def test_pointing_at_the_file_once_is_enough(desk):
    desk.write('d <- read.csv(file.path("data", "input.csv"))\nwrite.csv(d, "table.csv")\n' + DRAW)
    failed = desk.run()
    offer = failed.public_state()["missing_input"]
    assert (offer["script"], offer["requested"]) == ("scripts/fig.R", "data/input.csv")
    assert not offer["linked"]
    desk.point("data/input.csv", desk.moved / "input.csv")

    session = desk.run()
    assert session.state == nativesession.BARRIER, session.public_state()
    assert "missing_input" not in session.public_state()
    assert session.spec.project_root == str(desk.project)
    # 脚本自己的结果照旧到项目里，替它补的数据没有
    assert set(desk.files()) - set(desk.before) == {"scripts/table.csv"}

    edited, output = desk.edited_script(session, "Signal")
    assert not output.get("error"), output
    assert "#572B82" in edited.read_text(encoding="utf-8")
    assert not (desk.project / "scripts" / "data").exists()

    (desk.moved / "input.csv").write_text("x,y\n1,2\n2,40\n3,3\n", encoding="utf-8")
    _, output = desk.edited_script(session, "Changed")
    assert output["error"]["code"] == "script_export_diverged"


def test_file_names_built_in_a_loop_need_one_answer(desk):
    for i in (1, 2, 3):
        (desk.moved / f"s_{i}.csv").write_text(f"x,y\n{i},{i}\n", encoding="utf-8")
    desk.write(
        'd <- do.call(rbind, lapply(1:3, function(i) read.csv(paste0("raw/s_", i, ".csv"))))\n'
        "stopifnot(nrow(d) == 3, length(list.files('raw')) == 3)\n" + DRAW
    )
    assert desk.run().public_state()["missing_input"]["requested"] == "raw/s_1.csv"
    desk.point("raw/s_1.csv", desk.moved / "s_1.csv")
    assert desk.run().state == nativesession.BARRIER


def test_a_script_that_changes_folder_first(desk):
    (desk.project / "scripts" / "analysis").mkdir()
    desk.write('setwd("analysis")\nd <- read.csv("input.csv")\n' + DRAW)
    failed = desk.run().public_state()
    assert failed["missing_input"]["requested"] == "analysis/input.csv"
    desk.point("analysis/input.csv", desk.moved / "input.csv")
    session = desk.run()
    assert session.state == nativesession.BARRIER, session.public_state()
    assert [p.rel for p in session.provided_inputs] == ["scripts/analysis/input.csv"]


def test_a_script_that_moves_up_to_the_project_folder_first(desk):
    desk.write('setwd("..")\nd <- read.csv("input.csv")\n' + DRAW)
    assert desk.run().public_state()["missing_input"]["requested"] == "../input.csv"
    desk.point("../input.csv", desk.moved / "input.csv")
    session = desk.run()
    assert session.state == nativesession.BARRIER, session.public_state()
    assert desk.files() == desk.before


def test_a_second_file_under_the_same_folder_runs_again_without_asking(desk):
    (desk.moved / "more").mkdir()
    (desk.moved / "more" / "b.csv").write_text("x,y\n1,1\n", encoding="utf-8")
    desk.write(
        'read_one <- function(...) read.csv(file.path("data", ...))\n'
        'd <- read_one("input.csv")\nb <- read_one("more", "b.csv")\n' + DRAW
    )
    assert desk.run().public_state()["missing_input"]["requested"] == "data/input.csv"
    desk.point("data/input.csv", desk.moved / "input.csv")
    assert desk.run().public_state()["missing_input"] == {
        "script": "scripts/fig.R",
        "requested": "data/more/b.csv",
        "absolute": False,
        "via": "open",
        "probe_kind": "file",
        "others": [],
        "linked": True,
    }
    assert desk.run().state == nativesession.BARRIER


@pytest.mark.parametrize(
    "code",
    [
        'd <- suppressWarnings(read.csv("data/input.csv"))\n',
        'd <- data.frame(x = 1, y = 1)\nwrite.csv(d, "out/table.csv")\n',
        'stop("something else")\n',
        'try(read.csv("optional.csv"), silent = TRUE)\nstop("did not converge")\n',
        'con <- file("out/t.csv", open = "wt")\n',
        'd <- read.csv("/no/such/place/input.csv")\n',
    ],
    ids=["no-name", "output-folder", "other-error", "optional-file", "output-handle", "absolute"],
)
def test_other_failures_only_show_the_original_error(desk, code):
    desk.write(code + DRAW)
    state = desk.run().public_state()
    assert state["script_error"]["message"]
    assert "missing_input" not in state
    assert desk.files() == desk.before


def test_a_wrong_file_is_not_reported_as_missing(desk):
    (desk.moved / "input.csv").write_bytes(b"")
    desk.write('d <- read.csv("data/input.csv")\n' + DRAW)
    desk.run()
    desk.point("data/input.csv", desk.moved / "input.csv")
    state = desk.run().public_state()
    assert state["script_error"]["message"]
    assert "missing_input" not in state


def test_a_figure_drawn_from_data_pointed_elsewhere_meanwhile_is_dropped(desk):
    desk.write('d <- read.csv("data/input.csv")\n' + DRAW)
    desk.run()
    desk.point("data/input.csv", desk.moved / "input.csv")
    session = desk.run()
    (desk.moved / "input.csv").write_text("x,y\n1,2\n2,40\n3,3\n", encoding="utf-8")
    got = desk.client.post(f"/api/native/sessions/{session.session_id}/build")
    assert (got.status_code, got.json["code"]) == (409, "input_remap_changed"), got.json
