"""Check bounded startup and rendering models and their negative controls with TLC 1.8.0."""

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

JAR = "b6cd3c359d6b9f5ee8af6699fb8e0e87606cbbff644954fbe79fd8f4b68da6f7"


def cases():
    base = dict(
        Mode='"mixed"',
        RequireHTTP=True,
        FreshPath=True,
        AttemptLimit=True,
        Deadline=True,
        GuardRescue=True,
        RequireSession=True,
        SplashTimer=True,
    )
    inv = "NoPrematureNavigation SameLaunch Bound NoFailedChild Authenticated Classified NoExchangeOnSplash"
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("normal", dict(Mode='"healthy"'), "pass"),
        ("silent", dict(Mode='"silent"'), "pass"),
        ("dropped", dict(Mode='"dropped"'), "pass"),
        ("listener-only", dict(RequireHTTP=False), "NoPrematureNavigation"),
        ("missing-probe-limit", dict(AttemptLimit=False, Mode='"dropped"'), "Bound"),
        ("stale-path", dict(FreshPath=False), "SameLaunch"),
        ("accept-unauthenticated", dict(RequireSession=False), "Authenticated"),
        ("unsafe-rescue", dict(GuardRescue=False), "NoRescueAfterEntry"),
        ("no-deadline", dict(Mode='"silent"', Deadline=False), "Feedback Progress"),
        (
            "uncommitted-before",
            dict(Mode='"html-stall"', SplashTimer=False),
            "Feedback",
        ),
        ("uncommitted-advice", dict(Mode='"html-stall"'), "pass"),
    ]:
        yield (
            "DesktopHandshake",
            tag,
            base | change,
            inv,
            "Feedback Progress HealthyStarts NoRescueAfterEntry",
            result,
        )
    base = dict(
        PinOwner=True,
        FenceEpoch=True,
        Deadline=True,
        DetachLists=True,
        Silent="{}",
        RetryLimit=6,
        AskDefaultOnError=False,
        CheckReturnedId=True,
    )
    inv = "NoStaleRecovery Bound NoUnownedEditor NoOtherProject"
    opt = [
        ("candidate", {}, "pass"),
        ("unbound-recovery", dict(PinOwner=False, FenceEpoch=False), "NoStaleRecovery"),
        ("id-only", dict(FenceEpoch=False), "NoStaleRecovery"),
        ("fall-back-to-default", dict(AskDefaultOnError=True), "NoOtherProject"),
        ("accept-another-id", dict(CheckReturnedId=False), "NoOtherProject"),
    ]
    for name in ("project", "opened", "recent"):
        silence = '{"' + name + '"}'
        opt += [
            ("silent-" + name, dict(Silent=silence), "pass"),
            (
                "no-bound-" + name,
                dict(Silent=silence, Deadline=False, DetachLists=False),
                "NoBlank Settled",
            ),
        ]
        if name in {"opened", "recent"}:
            # The window can already be usable while a detached read is stranded.
            opt.append(
                ("unbounded-side-read-" + name, dict(Silent=silence, Deadline=False), "Settled")
            )
    for tag, change, result in opt:
        yield "ProjectStartup", tag, base | change, inv, "NoBlank Settled", result
    base = dict(
        MaxSends=3,
        MaxSwitches=2,
        RejectIncomplete=True,
        CheckOwner=True,
        CheckRelease=True,
        OrderLatest=True,
    )
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("missing-first", dict(RejectIncomplete=False), "HasRepresentation"),
        ("retain-old-image", dict(RejectIncomplete=False), "Paired"),
        ("wrong-owner", dict(CheckOwner=False), "CurrentOwner"),
        ("release-new-task", dict(CheckRelease=False), "StillOwnsSlot"),
        ("late-variant", dict(OrderLatest=False), "NoRollback"),
    ]:
        inv = "Paired CurrentOwner StillOwnsSlot NoOrphans NoRollback"
        if tag != "retain-old-image":
            inv += " HasRepresentation"
        yield "VisualConsistency", tag, base | change, inv, "Drained", result

    base = dict(TrackSizeEarly=True, CancelEarly=True, CheckDocument=True, CheckGlyphs=True)
    inv = "NoOrphanWrites NoLostEdit CompleteGlyphs FirstFit"
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("late-facts", dict(TrackSizeEarly=False), "FirstFit"),
        ("late-cancel", dict(CancelEarly=False), "NoOrphanWrites"),
        ("allow-edit", dict(CheckDocument=False), "NoLostEdit"),
        ("allow-tofu", dict(CheckGlyphs=False), "CompleteGlyphs"),
    ]:
        yield "FirstFigureRepair", tag, base | change, inv, "Settles", result

    base = dict(
        EpochGuard=True,
        CheckRun=True,
        CheckRead=True,
        FenceFailure=True,
        UseArtifact=True,
        Deadline=True,
        RetryLimit=2,
        Silent=False,
    )
    inv = "OwnedAction BoundReads NoStaleScan ValidRun ValidRead RightArtifact CurrentProject Opens"
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("silent", dict(Silent=True), "pass"),
        ("reused-project", dict(EpochGuard=False), "OwnedAction"),
        ("unrelated-run", dict(CheckRun=False), "ValidRun"),
        ("ignore-read-error", dict(CheckRead=False), "ValidRead"),
        ("late-success", dict(FenceFailure=False), "NoStaleScan"),
        ("prefer-pdf", dict(UseArtifact=False), "RightArtifact"),
        ("extra-read", dict(RetryLimit=3, Silent=True), "BoundReads"),
        ("unbounded", dict(Deadline=False, Silent=True), "Settles"),
    ]:
        yield "AssetHandoff", tag, base | change, inv, "Settles", result


def run(case, jar, root):
    model, tag, params, invariants, properties, expected = case
    folder = root / model / tag
    folder.mkdir(parents=True)
    content = "SPECIFICATION Spec\nCONSTANTS\n"
    for k, v in params.items():
        value = str(v).upper() if type(v) is bool else str(v)
        content += f"{k} = {value}\n"
    content += f"INVARIANTS {invariants}\nPROPERTIES {properties}\n"
    path = folder / "case.cfg"
    path.write_text(content, encoding="utf-8")
    source = Path(__file__).resolve().parent / (model + ".tla")
    model_bytes = source.read_bytes()
    with tempfile.TemporaryDirectory() as tmp:
        wd = Path(tmp)
        (wd / source.name).write_bytes(model_bytes)
        (wd / path.name).write_bytes(path.read_bytes())
        cmd = [
            "java",
            "-XX:+UseParallelGC",
            "-XX:ActiveProcessorCount=1",
            "-Xmx320m",
            "-cp",
            str(jar),
            "tlc2.TLC",
            "-workers",
            "1",
            "-noGenerateSpecTE",
            "-config",
            path.name,
            source.name,
        ]
        result = subprocess.run(
            cmd,
            cwd=wd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=120,
        )
    log = result.stdout
    (folder / "result.log").write_text(log, encoding="utf-8")
    n = re.search(r"(\d+) states generated, (\d+) distinct states found", log)
    failure = re.search(r"Error: Invariant (\w+) is violated", log)
    temporal = re.search(r"Error: Temporal propert(?:y|ies) (.+?) (?:was|were) violated\.", log)
    if result.returncode == 0 and "Model checking completed. No error has been found." in log:
        observed = "pass"
    elif result.returncode == 12 and failure and "State 2:" in log:
        observed = failure[1]
    elif result.returncode == 13 and temporal and ("Stuttering" in log or "Back to state" in log):
        observed = temporal[1].replace(" and ", " ")
    else:
        observed = "error"
    row = dict(
        model=model,
        scenario=tag,
        expected=expected,
        outcome=observed,
        exit=result.returncode,
        generated=int(n[1]) if n else None,
        distinct=int(n[2]) if n else None,
        source_sha256=hashlib.sha256(model_bytes).hexdigest(),
        config_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
    )
    print(
        model,
        tag,
        expected,
        observed,
        result.returncode,
        row["generated"],
        row["distinct"],
        flush=True,
    )
    return row


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("jar", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    jar = args.jar.resolve()
    if hashlib.sha256(jar.read_bytes()).hexdigest() != JAR:
        raise SystemExit("Use the checked TLA+ v1.8.0 release of tla2tools.jar.")
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    rows = [run(case, jar, out) for case in cases()]
    (out / "results.json").write_text(
        json.dumps(dict(tlc_sha256=JAR, cases=rows), indent=2) + "\n", encoding="utf-8"
    )
    if not rows or not all(r["distinct"] and r["expected"] == r["outcome"] for r in rows):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
