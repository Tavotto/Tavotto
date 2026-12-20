"""Counterexamples for browser qualification. Synthetic records never constitute measurements."""

from __future__ import annotations

import copy
import hashlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/ci"))
import browser_soak as mix  # noqa: E402


@pytest.fixture(scope="module")
def timeline():
    # Build the full chronology independently of the browser and the gate constants.
    science = {"vertices": [36, 32], "glyphs": 17}
    events = [{"event": "start", "ms": 1, **science}]
    resources = []
    size = [9, 9]
    revisions = [0, 0]
    epoch = 8 * 240_000

    def checkpoint(at):
        return dict(
            size=size[at],
            objects=1,
            history=0,
            svg=1,
            png=0,
            byKey=1,
            latest=1,
            elements=1081,
            **science,
        )

    def disk(project):
        return {
            "size": size[project],
            "doc": f"d_{project}",
            "panel": f"p_{project}",
            **{
                k: f"{(revisions[project] + 1) * 10 + j:064x}"
                for j, k in enumerate(("snapshot", "pdf", "svg", "content"))
            },
        }

    for seq in range(128):
        i = seq - 8
        current = seq % 2
        updates = []
        for j in range(10):
            target = (95 + (seq * 7 + (j // 2) * 3) % 19 + (j % 2) * 30) / 10
            updates.append(
                dict(
                    target=target,
                    prior=size[current],
                    requests=1,
                    status=200,
                    ink=20,
                    exact=120,
                    nextFrame=133,
                    http=100,
                    gap=18,
                    **science,
                )
            )
            size[current] = target
        seed = 20261215 + seq
        request = mix.rr.digest(mix.rr.chart(seed))
        answer = f"{seq + 1:064x}"
        fault = dict(
            index=seq,
            seed=seed,
            input_sha256=request,
            first_ms=85,
            first_ok=True,
            clean_sha256=answer,
            recovered_sha256=answer,
            dispatches=2,
            acquisitions=2,
            injections=1,
            phase=("draw_start", "first_series", "draw_end")[seq % 3],
            detect_ms=12,
            begin_recovery_ms=1,
            recovery_ms=840,
            recovered=True,
            live=5,
            capacity=7,
        )
        start = seq * 240_000
        stable = epoch if i == -1 else start + 16_000
        events.extend(
            [
                dict(event="edits", edits=updates, ms=start + 6_000, i=i),
                dict(event="interrupt", i=i, ms=start + 9_000, fault=fault),
                dict(
                    event="stable", i=i, ms=stable, current=current, state=checkpoint(1 - current)
                ),
            ]
        )
        if i < 0:
            continue
        end = start + 234_000
        events.append(
            dict(
                event="cycle",
                i=i,
                ms=end,
                elapsed=end - epoch,
                tasks=[[500, 61]],
                state=checkpoint(1 - current),
            )
        )
        for ms in range(end - 59_000, end, 2000):
            resources.append(
                dict(
                    ms=ms,
                    metrics=dict(
                        rss_kib=1200,
                        pss_kib=1000,
                        host_pss_kib=200,
                        app_children_pss_kib=400,
                        browser_pss_kib=400,
                        fds=300,
                        threads=20,
                        processes=10,
                        app=6,
                        browser=4,
                    ),
                )
            )
    events.append(
        dict(
            event="done", sizes=size, state=checkpoint(1), elapsed=28_800_100, ms=epoch + 28_800_100
        )
    )
    for e in events:
        e["workers"] = {"live": 5, "capacity": 7}
    # Only the controller observes the already closed processes.
    events.append(dict(event="closed", ms=epoch + 28_800_120))
    size = [9, 9]
    for e in events:
        if e["event"] == "edits":
            current = (e["i"] + 8) % 2
            size[current] = e["edits"][-1]["target"]
            revisions[current] = e["i"] + 8
        if e.get("i", 0) < 0 or e["event"] in ("start", "edits"):
            continue
        e["disk"] = [disk(0), disk(1)]
        if e["event"] != "closed":
            seen = current if e["event"] in ("interrupt", "done") else 1 - current
            row = e["disk"][seen]
            e["view"] = [row["doc"], row["panel"], row["snapshot"]]
    return events, resources, dict(deny=401, shutdown=True, survivors=0)


def test_requires_all_cycles_and_both_clocks(timeline):
    report = mix.validate(*timeline)
    assert report["qualified"] and not report["failures"]
    assert report["edits"] == 1200 and report["faults"]["recovered"] == 128
    assert report["disk_checks"] == 362
    assert not mix.validate(*timeline, smoke=True)["qualified"]


@pytest.mark.parametrize(
    ("section", "key", "value", "failure"),
    [
        ("cycle", "elapsed", 1, "browser_period"),
        ("cycle", "ms", 0, "server_period"),
        ("edit", "target", 7, "edit_sequence"),
        ("edit", "status", 500, "render_count"),
        ("edit", "glyphs", 16, "science"),
        ("edit", "vertices", [36, 31], "science"),
        ("edit", "nextFrame", 0, "timing"),
        ("edit", "exact", 150, "timing_order"),
        ("state", "size", 15, "persisted_size"),
        ("cycle", "view", None, "disk_view"),
        ("done", "disk", {}, "disk_missing"),
        ("closed", "disk", [None, "empty"], "disk_identity"),
        ("closed", "disk", [{}, {}], "disk_identity"),
        ("closed", "disk", {"error": "disk_snapshot"}, "disk_snapshot"),
        ("state", "history", 1, "retained_history"),
        ("state", "byKey", 2, "retained_byKey"),
        ("fault", "recovered", False, "fault_recovered"),
        ("fault", "injections", 2, "fault_injected"),
        ("fault", "acquisitions", 3, "recovery_output"),
        ("fault", "recovered_sha256", "0" * 64, "recovery_output"),
        ("fault", "live", 8, "worker_limit"),
        ("fault", "seed", 0, "fault_sequence"),
        ("done", "elapsed", 28_799_999, "elapsed"),
        ("status", "survivors", 1, "auth_or_cleanup"),
        ("status", "deny", 200, "auth_or_cleanup"),
        ("memory", "host_pss_kib", 0, "process_coverage"),
        ("memory", "pss_kib", 500, "process_coverage"),
    ],
)
def test_no_partial_qualification(timeline, section, key, value, failure):
    events, samples, status = copy.deepcopy(timeline)
    rows = {e["event"]: e for e in events}
    rows.update(
        edit=rows["edits"]["edits"][0],
        state=rows["stable"]["state"],
        fault=rows["interrupt"]["fault"],
        status=status,
        memory=samples[-1]["metrics"],
    )
    rows[section][key] = value
    r = mix.validate(events, samples, status)
    assert not r["qualified"] and failure in r["failures"]


@pytest.mark.parametrize("missing", ("both_projects", "after_shutdown"))
def test_no_qualification_from_browser_memory_alone(timeline, missing):
    events, samples, status = copy.deepcopy(timeline)
    if missing == "both_projects":
        for e in events:
            e.pop("disk", None)
    else:
        events = [e for e in events if e["event"] != "closed"]
    assert not mix.validate(events, samples, status)["qualified"]


@pytest.fixture
def persisted(tmp_path):
    """Real document containers and snapshot reader. Blobs test integrity only."""
    from tavotto.engine import config, documentformat, figcapture, layoutdir, patchspec, svgstore

    slots = documentformat.autosave_dir(tmp_path / "TAVOTTO_DATA_DIR" / "layouts", create=True)
    for index, name in enumerate(("a", "b")):
        folder = tmp_path / name
        folder.mkdir()
        store = config.project_store_dir(folder)
        store.mkdir()
        source = "Fig1_kinetics.pdf"
        doc_id = "d_" + name
        edits = [dict(gid="axes_0.title", prop="fontsize", value=12.5 + index)]
        patch = patchspec.patch_hash(edits)
        pdf = b"%PDF-test-" + name.encode()
        receipt = dict(
            receipt_id="sha256:" + name * 64,
            receipt_identity="sha256:" + "c" * 64,
            generation=1,
            source_revision="test",
        )
        artifact = figcapture.SourceArtifact(
            source_id=source,
            origin=figcapture.ORIGIN_EXECUTION,
            kind="pdf",
            bytes_sha256=hashlib.sha256(pdf).hexdigest(),
            size_bytes=len(pdf),
            receipt_id=receipt["receipt_id"],
            receipt_identity=receipt["receipt_identity"],
            generation=1,
            patch_hash=patch,
        )
        proof = svgstore.save(
            folder,
            source,
            patch,
            pdf=pdf,
            svg=b"<svg/>",
            artifact=artifact.to_payload(),
            receipt=receipt,
            static_sha256="d" * 64,
            storage_root=store / svgstore.STORE_DIRNAME,
        )
        panel = dict(
            id="obj_" + name,
            type="panel",
            fileId=source,
            overrides=edits,
            figureSnapshot=proof["snapshot_ref"],
        )
        doc = dict(
            schema=3,
            project=dict(id="project_" + name),
            canvases=[dict(id="c", objects=[panel])],
            activeCanvasId="c",
            updatedAt=1,
        )
        layoutdir.write(store, "figure", doc, doc_id=doc_id, enable_new=True)
        (slots / (doc_id + ".json")).write_bytes(json.dumps(dict(doc, updatedAt=2)).encode())
    return tmp_path, slots


@pytest.mark.parametrize("kind", ("pdf", "svg"))
def test_disk_receipt_reads_both_figures_after_close(persisted, kind):
    from tavotto.engine import config, svgstore

    root, _ = persisted
    saved = mix.read_projects(root)
    assert [(r["doc"], r["size"]) for r in saved] == [("d_a", 12.5), ("d_b", 13.5)]
    store = config.project_store_dir(root / "b") / svgstore.STORE_DIRNAME
    blob = store / "blobs" / (saved[1][kind] + "." + kind)
    blob.write_bytes(blob.read_bytes()[:-1])
    assert mix.disk_evidence(root) == {"error": "disk_snapshot"}


def test_rejects_stale_snapshot_even_with_matching_autosave(persisted):
    from tavotto.engine import config, documents, layoutdir

    root, slots = persisted
    slot = slots / "d_a.json"
    doc = documents.loads_document(slot.read_bytes())
    doc["canvases"][0]["objects"][0]["overrides"][0]["value"] = 11
    slot.write_bytes(json.dumps(doc).encode())
    assert mix.disk_evidence(root) == {"error": "disk_working_copy"}
    layoutdir.write(
        config.project_store_dir(root / "a"), "figure", doc, doc_id="d_a", enable_new=True
    )
    assert mix.disk_evidence(root) == {"error": "disk_snapshot"}


@pytest.mark.parametrize(
    ("stage", "key", "reason"),
    [
        ("interrupt", "doc", "disk_binding"),
        ("interrupt", "content", "disk_inactive"),
        ("stable", "pdf", "disk_changed"),
        ("cycle", "snapshot", "disk_changed"),
        ("closed", "svg", "disk_changed"),
        ("closed", "size", "disk_size"),
    ],
)
def test_disk_pair_must_follow_edits_and_remain_through_shutdown(timeline, stage, key, reason):
    events, samples, status = copy.deepcopy(timeline)
    row = next(e for e in reversed(events) if e["event"] == stage)
    # The last cycle edits project b. Project a must retain its previous proof.
    row["disk"][0][key] = 99 if key == "size" else "a" * 64
    result = mix.validate(events, samples, status)
    assert not result["qualified"] and reason in result["failures"]


def test_missing_or_replayed_evidence(timeline):
    events, samples, status = timeline
    assert not mix.validate(events[:-2] + events[-1:], samples, status)["qualified"]
    assert not mix.validate(events, samples[:-8], status)["qualified"]
    replayed = samples[:-29] + [samples[-1]] * 29
    failures = mix.validate(events, replayed, status)["failures"]
    assert "sample_clock" in failures and "missing_memory" in failures


def test_limits_look_at_distributions_and_retained_memory(timeline):
    events, samples, status = copy.deepcopy(timeline)
    edits = [r for e in events if e["event"] == "edits" for r in e["edits"]]
    # A single slow edit is not a regression.
    edits[-1]["nextFrame"] = 1000
    assert mix.validate(events, samples, status)["qualified"]
    for item in edits[-100:]:
        item.update(ink=51, nextFrame=301)
    for sample in samples[-300:]:
        sample["metrics"].update(pss_kib=1110, browser_pss_kib=510)
    r = mix.validate(events, samples, status)
    assert {
        "ink_p95",
        "hot_p95",
        "drift_ink",
        "drift_nextFrame",
        "drift_pss_kib",
        "drift_browser_pss_kib",
    } <= set(r["failures"])
    assert not r["qualified"]


def test_sustained_growth_even_below_ten_percent(timeline):
    events, samples, status = copy.deepcopy(timeline)
    for n, s in enumerate(samples):
        s["metrics"]["app_children_pss_kib"] += n // 300
        s["metrics"]["pss_kib"] += n // 300
    result = mix.validate(events, samples, status)
    assert "continuous_app_children_pss_kib" in result["failures"]
    assert "drift_pss_kib" not in result["failures"]


def test_nightly_runs_the_short_browser_recovery_on_the_bundled_runtime():
    """Bind the two-cycle smoke test to the checked-out build, never to a release receipt."""
    import shlex

    import yaml

    workflow = mix.ROOT / ".github/workflows/nightly.yml"
    job = yaml.safe_load(workflow.read_text(encoding="utf-8"))["jobs"]["compat-version-matrix"]
    assert job["runs-on"].startswith("ubuntu-")
    assert "if" not in job and not job.get("continue-on-error")
    targets = [spec["target"] for spec in job["strategy"]["matrix"]["include"]]
    assert targets.count("bundled") == 1
    steps = job["steps"]
    (checkout,) = [s for s in steps if s.get("uses", "").startswith("actions/checkout@")]
    assert "ref" not in checkout.get("with", {}) and "if" not in checkout
    (smoke,) = [s for s in steps if s.get("id") == "browser-recovery"]
    assert steps.index(checkout) < steps.index(smoke)
    assert smoke["if"] == "matrix.target == 'bundled'"
    assert not smoke.get("continue-on-error")
    assert shlex.split(smoke["run"]) == [
        "python",
        "scripts/ci/browser_soak.py",
        "--smoke",
        "--browser",
        "$(command -v google-chrome)",
        "--web",
        "$RUNNER_TEMP/browser-web",
        "--out",
        "$RUNNER_TEMP/browser-recovery",
    ]
    (upload,) = [
        s
        for s in steps
        if s.get("uses", "").startswith("actions/upload-artifact@")
        and s.get("with", {}).get("name", "").startswith("browser-recovery-")
    ]
    assert steps.index(upload) > steps.index(smoke)
    assert upload["if"] == "always() && steps.browser-recovery.outcome != 'skipped'"
    assert upload["with"]["if-no-files-found"] == "error"
    assert set(upload["with"]["path"].splitlines()) == {
        "${{ runner.temp }}/browser-recovery/" + name
        for name in ("report.json", "events.jsonl", "resources.jsonl")
    }


def test_release_and_weekly_qualify_on_one_runner_in_one_continuous_session():
    import shlex

    import yaml

    workflow = mix.ROOT / ".github/workflows/_lab-qualification.yml"
    jobs = yaml.safe_load(workflow.read_text(encoding="utf-8"))["jobs"]
    # 竞价机只接一个 job。拆出第二个 job 会等到已退役的常驻机。
    assert set(jobs) == {"qualify"}
    job = jobs["qualify"]
    gate = "inputs.mode == 'weekly' || inputs.mode == 'release'"
    assert job["timeout-minutes"] == "${{ (" + gate + ") && 750 || 180 }}"
    assert not job.get("continue-on-error")
    assert job["env"]["TARGET_SHA"] == "${{ inputs.sha }}"
    steps = job["steps"]
    (checkout,) = [s["with"] for s in steps if s.get("uses", "").startswith("actions/checkout@")]
    assert checkout["repository"] == "Tavotto/Tavotto"
    assert checkout["ref"] == job["env"]["TARGET_SHA"]
    assert not checkout["persist-credentials"]
    isolated = "${{ steps.scratch.outputs.dir }}/source"
    (scratch,) = [s for s in steps if s.get("id") == "scratch"]
    assert scratch["if"] == gate and not scratch.get("continue-on-error")
    (build,) = [s for s in steps if s.get("id") == "browser-build"]
    assert build["if"] == gate and not build.get("continue-on-error")
    assert build["working-directory"] == isolated
    assert steps.index(build) == steps.index(scratch) + 1
    calls = []
    for step in steps[steps.index(build) + 1 :]:
        argv = shlex.split(step.get("run", ""))
        if argv[:2] == ["bash", "scripts/ci/browser_soak_job.sh"]:
            assert not step.get("continue-on-error")
            assert step["working-directory"] == isolated
            assert argv[2] == "$SOAK_ROOT"
            if argv[3] != "stop":
                assert step["if"] == gate and 240 < step["timeout-minutes"] <= 360
                assert step["env"]["GITHUB_TOKEN"] == ""
            else:
                assert step["if"] == "always() && steps.scratch.outputs.dir != ''"
            calls.append(argv[3:])
    assert calls == [["first", "$BROWSER_BIN"], ["finish"], ["stop"]]
    (report,) = [s for s in steps if s.get("with", {}).get("name", "").startswith("browser-soak-")]
    assert report["if"] == "always() && steps.scratch.outputs.dir != ''"
    assert not report.get("continue-on-error")
    assert report["with"]["if-no-files-found"] == "error"


@pytest.mark.skipif(sys.platform == "win32", reason="Bash Actions step on Linux")
def test_long_run_uses_clean_source_and_only_this_attempts_verified_fonts(tmp_path):
    """Exercise the workflow commands against a detached shallow checkout, with no remote access."""
    import os
    import subprocess
    import time

    import yaml

    workflow = mix.ROOT / ".github/workflows/_lab-qualification.yml"
    steps = yaml.safe_load(workflow.read_text(encoding="utf-8"))["jobs"]["qualify"]["steps"]
    (begin,) = [step["run"] for step in steps if step.get("id") == "begin"]
    (isolate,) = [step["run"] for step in steps if step.get("id") == "scratch"]
    source = tmp_path / "short tests"
    output, env_file = tmp_path / "output", tmp_path / "environment"
    env = {
        "HOME": str(tmp_path),
        "PATH": os.environ["PATH"],
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_ALLOW_PROTOCOL": "file",
        "GITHUB_OUTPUT": str(output),
        "GITHUB_ENV": str(env_file),
        "RUNNER_TEMP": str(tmp_path),
        "GIT_CONFIG_GLOBAL": os.devnull,
    }

    def git(cwd, *args):
        return subprocess.check_output(["git", *args], cwd=cwd, env=env, encoding="utf-8").strip()

    entry = Path("src/tavotto/resources/marker")
    repo = tmp_path / "local"
    (repo / entry).parent.mkdir(parents=True)
    git(repo, "init", "-q")
    (repo / entry).write_bytes(b"measured")
    git(repo, "add", str(entry))
    git(repo, "-c", "user.name=CI", "-c", "user.email=ci@example.invalid", "commit", "-qm", "input")
    sha = git(repo, "rev-parse", "HEAD")
    git(tmp_path, "clone", "-q", "--depth=1", repo.as_uri(), str(source))
    git(source, "checkout", "--detach", "-q", sha)
    (source / entry).write_bytes(b"changed by another test")
    fonts = entry.parent / "fonts"
    (source / fonts).mkdir()
    (source / fonts / "license").write_bytes(b"candidate")
    (source / "stale").touch()

    def run(code, **extra):
        return subprocess.run(
            ["bash", "-c", code], cwd=source, env={**env, **extra}, capture_output=True
        )

    assert run(begin).returncode == 0
    (key, started) = output.read_text().strip().split("=")
    assert key == "monotonic"
    assert (
        run(
            isolate, STARTED=str(time.clock_gettime(time.CLOCK_MONOTONIC) - 10801), TARGET_SHA=sha
        ).returncode
        != 0
    )
    assert run(isolate, STARTED=started, TARGET_SHA="a" * 40).returncode != 0
    assert not env_file.exists() and "dir=" not in output.read_text()
    result = run(isolate, STARTED=started, TARGET_SHA=sha)
    assert result.returncode == 0, result.stderr
    values = dict(line.split("=", 1) for line in env_file.read_text().splitlines())
    root = Path(values["SOAK_ROOT"])
    assert root.parent == tmp_path and f"dir={root}" in output.read_text().splitlines()
    assert git(root / "source", "rev-parse", "HEAD") == sha
    assert (root / "source" / entry).read_bytes() == b"measured"
    assert (root / "source" / fonts / "license").read_bytes() == b"candidate"
    assert not (root / "source/stale").exists()
    assert (source / entry).read_bytes() == b"changed by another test"


def write_timeline(out, timeline):
    events, samples, status = timeline
    meta = dict(sha="a" * 40, run_id="81", run_attempt="4", mode="weekly", status=status)
    raw = "".join(json.dumps(row) + "\n" for row in samples).encode()
    (out / "resources.jsonl").write_bytes(raw)
    receipt = dict(meta, resources_sha256=hashlib.sha256(raw).hexdigest())
    rows = [*events[:-1], dict(events[-1], receipt=receipt)]
    (out / "events.jsonl").write_text(
        "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8"
    )
    result = mix.summarize_evidence(out, meta, smoke=False)
    assert result["qualified"]
    return dict(result, **meta)


def test_replay_checks_the_raw_rows_and_the_claimed_metrics(tmp_path, timeline, monkeypatch):
    monkeypatch.setenv("GITHUB_RUN_ID", "81")
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "4")
    monkeypatch.setenv("LAB_MODE", "weekly")
    result = write_timeline(tmp_path, timeline)
    sha = result["sha"]
    report = tmp_path / "report.json"
    report.write_text(json.dumps(result), encoding="utf-8")
    mix.verify_run(tmp_path, sha)
    # An old bundle cannot be used for a retry by updating the report alone.
    with monkeypatch.context() as retry:
        retry.setenv("GITHUB_RUN_ATTEMPT", "5")
        report.write_text(json.dumps(dict(result, run_attempt="5")), encoding="utf-8")
        with pytest.raises(mix.rr.CheckError, match="wrong_receipt"):
            mix.verify_run(tmp_path, sha)
    report.write_text(json.dumps(result), encoding="utf-8")
    events = tmp_path / "events.jsonl"
    original = events.read_bytes()
    # Losing just one checkpoint must fail even if the stored hashes are recomputed.
    short = original[: original.rfind(b"\n", 0, -1) + 1]
    events.write_bytes(short)
    forged = copy.deepcopy(result)
    forged["evidence_sha256"][events.name] = hashlib.sha256(short).hexdigest()
    report.write_text(json.dumps(forged), encoding="utf-8")
    with pytest.raises(mix.rr.CheckError, match="replay_failed"):
        mix.verify_run(tmp_path, sha)
    events.write_bytes(original)
    report.write_text(json.dumps(dict(result, disk_checks=10)), encoding="utf-8")
    with pytest.raises(mix.rr.CheckError, match="evidence_changed"):
        mix.verify_run(tmp_path, sha)
    report.write_text(json.dumps(result), encoding="utf-8")
    # Same reported latency, different evidence.
    events.write_bytes(b" " + original)
    with pytest.raises(mix.rr.CheckError, match="evidence_changed"):
        mix.verify_run(tmp_path, sha)
    events.write_bytes(original)
    samples = tmp_path / "resources.jsonl"
    samples.write_bytes(samples.read_bytes() + b" ")
    with pytest.raises(mix.rr.CheckError, match="wrong_receipt"):
        mix.verify_run(tmp_path, sha)
    samples.unlink()
    with pytest.raises(mix.rr.CheckError, match="missing_evidence"):
        mix.verify_run(tmp_path, sha)


@pytest.mark.skipif(sys.platform != "linux", reason="Linux-only Actions job")
@pytest.mark.parametrize(
    ("exit_code", "change"),
    [
        (0, {}),
        (1, {}),
        (0, {"qualified": False}),
        (0, {"smoke": True}),
        (0, {"sha": "b" * 40}),
        (0, {"run_id": "82"}),
        (0, {"run_attempt": "3"}),
        (0, {"mode": "release"}),
        (0, {"disk_checks": 0}),
        (0, {"evidence_sha256": {}}),
        (0, {"failures": ["recovery_output"]}),
    ],
)
def test_job_requires_exit_code_and_matching_qualification(tmp_path, exit_code, change, timeline):
    import os
    import subprocess

    root = tmp_path / "job files"
    for sub in ("control", "evidence", "venv/bin"):
        (root / sub).mkdir(parents=True)
    (root / "venv/bin/python").write_text('#!/bin/sh\nexec "$TEST_PYTHON" "$@"\n', encoding="utf-8")
    (root / "venv/bin/python").chmod(0o700)
    (root / "control/pid").write_text(str(os.getpid()))
    (root / "control/progress.log").touch()
    (root / "control/exit").write_text(str(exit_code))
    data = write_timeline(root / "evidence", timeline)
    data.update(change)
    (root / "evidence/report.json").write_text(json.dumps(data))
    result = subprocess.run(
        ["bash", mix.ROOT / "scripts/ci/browser_soak_job.sh", root, "finish"],
        env={
            **os.environ,
            "TEST_PYTHON": sys.executable,
            "TARGET_SHA": "a" * 40,
            "GITHUB_RUN_ID": "81",
            "GITHUB_RUN_ATTEMPT": "4",
            "LAB_MODE": "weekly",
        },
        timeout=30,
        check=False,
    )
    assert (result.returncode == 0) == (exit_code == 0 and not change)
