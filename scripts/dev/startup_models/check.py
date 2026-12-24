"""Check bounded startup and rendering models and their negative controls with TLC 1.8.0."""

import argparse
import hashlib
import json
import os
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
        WaitForStdinExit=True,
        CleanTmp=True,
        CleanBad=True,
        CleanLast=True,
        KeepCredential=True,
        LoginLimit=True,
        RedeemOnce=True,
    )
    inv = "NoPrematureNavigation SameLaunch Bound NoFailedChild NoLeftovers Authenticated Classified NoExchangeOnSplash"
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("normal", dict(Mode='"healthy"'), "pass"),
        ("silent", dict(Mode='"silent"'), "pass"),
        ("dropped", dict(Mode='"dropped"'), "pass"),
        ("kill-without-wait", dict(WaitForStdinExit=False), "NoFailedChild"),
        ("tmp-left-behind", dict(CleanTmp=False), "NoLeftovers"),
        ("parsed-only", dict(CleanBad=False), "NoLeftovers"),
        ("unlink-before-exit", dict(CleanLast=False), "NoLeftovers"),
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
        ("login-drop", dict(Mode='"login-drop"'), "pass"),
        ("login-dead", dict(Mode='"login-dead"'), "pass"),
        ("forget-credential", dict(Mode='"login-drop"', KeepCredential=False), "HealthyStarts"),
        ("endless-login", dict(Mode='"login-dead"', LoginLimit=False), "Bound"),
        ("redeem-twice", dict(RedeemOnce=False), "Bound"),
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
        ClearDebug=True,
        AppDirectory=True,
        Exclusive=True,
        Limit=5,
        OnlySharing=True,
        Reuse=True,
        StopUnpublished=True,
        ReleasePort=True,
        Revoke=True,
        RemoveTemp=True,
        DeferWatch=True,
        Finish=True,
    )
    inv = (
        "OneLaunch OnlyShell ProtectOthers Bound NoPolicyRetry NoBlindServer "
        "NoEarlyShutdown CleanExit CanStart"
    )
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("inherited-credentials", dict(ClearDebug=False), "OnlyShell"),
        ("broken-temp", dict(AppDirectory=False), "CanStart"),
        ("truncate-foreign", dict(Exclusive=False), "ProtectOthers"),
        ("first-error", dict(Limit=1), "CanStart"),
        ("extra-attempt", dict(Limit=6), "Bound"),
        ("repeat-policy", dict(OnlySharing=False), "NoPolicyRetry"),
        ("restart", dict(Reuse=False), "OneLaunch"),
        ("swallow-error", dict(StopUnpublished=False), "NoBlindServer"),
        ("held-port", dict(ReleasePort=False), "CleanExit"),
        ("lost-token", dict(Revoke=False), "CleanExit"),
        ("drop-cleanup", dict(RemoveTemp=False), "CleanExit"),
        ("early-watch", dict(DeferWatch=False), "NoEarlyShutdown"),
        ("await-serve", dict(Finish=False), "Progress"),
    ]:
        yield "PublishHandshake", tag, base | change, inv, "Progress", result
    base = dict(
        HoldCleanup=True,
        RespectLock=True,
        RequireValue=True,
        DropOpposite=True,
        CheckAlive=True,
        KeepLive=True,
        Staged=True,
        DropTemp=True,
        CanFinish=True,
    )
    inv = "Atomic NewStays OnlyCurrent BeforeReplace NoDeadStatus NoTemp"
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("unlock-before-delete", dict(HoldCleanup=False), "NewStays"),
        ("unlocked-publication", dict(RespectLock=False), "NewStays"),
        ("pid-only", dict(RequireValue=False), "NewStays"),
        ("old-mode", dict(DropOpposite=False), "OnlyCurrent"),
        ("trust-stale-status", dict(CheckAlive=False), "NoDeadStatus"),
        ("expiry-only", dict(KeepLive=False), "BeforeReplace"),
        ("in-place", dict(Staged=False), "Atomic"),
        ("abandoned-temp", dict(DropTemp=False), "NoTemp"),
        ("wait-forever", dict(CanFinish=False), "Settled"),
    ]:
        yield "SessionPublication", tag, base | change, inv, "Settled", result
    base = dict(
        CheckRetired=True,
        BeforeLaunch=True,
        AfterLaunch=True,
        HoldBusy=True,
        DrainOnError=True,
        ClosePipes=True,
        HonorStop=True,
        OnlyOnce=True,
        CanReap=True,
    )
    inv = "NoStaleSignal NoLateLaunch StopRegistered RetainBusy DrainFirst NoPipes NoWrite Bounded"
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("reuse-pid", dict(CheckRetired=False), "NoStaleSignal"),
        ("skip-admission", dict(BeforeLaunch=False), "NoLateLaunch"),
        ("miss-inflight", dict(AfterLaunch=False), "StopRegistered"),
        ("release-early", dict(HoldBusy=False), "RetainBusy"),
        ("callback-leak", dict(DrainOnError=False), "DrainFirst"),
        ("keep-handles", dict(ClosePipes=False), "NoPipes"),
        ("allow-late-commit", dict(HonorStop=False), "NoWrite"),
        ("extra-attempt", dict(OnlyOnce=False), "Bounded"),
        ("no-exit", dict(CanReap=False), "Settled"),
    ]:
        yield "EditAttempt", tag, base | change, inv, "Settled", result
    base = dict(
        OrderWrites=True,
        SeparateScopes=True,
        CountOnlySaved=True,
        CheckIdentity=True,
        StoreChecked=True,
        CheckPin=True,
        GuardReply=True,
        GuardEpoch=True,
        Reconcile=True,
        Invalidate=True,
        InvalidatePending=True,
        BindPrompt=True,
        FinishRead=True,
    )
    inv = (
        "Ordered Independent EarlierValid SameInterpreter CheckedGrant GlobalPin "
        "Latest CurrentProject PromptOwner RetiredFrame Restored"
    )
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("old-write", dict(OrderWrites=False), "Ordered"),
        ("shared-sequence", dict(SeparateScopes=False), "Independent"),
        ("failed-supersedes", dict(CountOnlySaved=False), "EarlierValid"),
        ("probe-replaced", dict(CheckIdentity=False), "SameInterpreter"),
        ("trust-replacement", dict(StoreChecked=False), "CheckedGrant"),
        ("late-pin", dict(CheckPin=False), "GlobalPin"),
        ("late-reply", dict(GuardReply=False), "Latest"),
        ("wrong-project", dict(GuardEpoch=False), "CurrentProject"),
        ("no-fallback", dict(Reconcile=False), "Restored"),
        ("late-paint", dict(Invalidate=False), "RetiredFrame"),
        ("waiting-for-second", dict(InvalidatePending=False), "RetiredFrame"),
        ("prompt-moved", dict(BindPrompt=False), "PromptOwner"),
        ("abandoned-read", dict(FinishRead=False), "Drained"),
    ]:
        yield "EnvironmentSelection", tag, base | change, inv, "Drained", result
    base = dict(
        Reserve=True,
        ProtectChoice=True,
        SettleFailure=True,
        ObserverOnly=True,
        GuardPost=True,
        GuardProcess=True,
        GuardRead=True,
        RefreshReceipt=True,
        KeepProgress=True,
    )
    inv = (
        "OneTask UserChoice CommitStable StillPending ProgressSurvives "
        "CurrentProcess CurrentRead OneRefresh"
    )
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("queue-twice", dict(Reserve=False), "OneTask"),
        ("auto-overwrite", dict(ProtectChoice=False), "UserChoice"),
        ("lost-event-undo", dict(ObserverOnly=False), "CommitStable"),
        ("late-post", dict(GuardPost=False), "StillPending"),
        ("retired-boot", dict(GuardProcess=False), "CurrentProcess"),
        ("late-get", dict(GuardRead=False), "CurrentRead"),
        ("receipt-no-refresh", dict(RefreshReceipt=False), "OneRefresh"),
        ("lost-response", dict(KeepProgress=False), "ProgressSurvives"),
        ("launch-stuck", dict(SettleFailure=False), "Settled"),
    ]:
        yield "BootstrapInstall", tag, base | change, inv, "Settled", result
    base = dict(
        CheckAdmission=True,
        SeparateFlights=True,
        CheckCompletion=True,
        ClearVersion=True,
        CompareRecord=True,
        KeepChoice=True,
        OneRead=True,
        SaveFirst=True,
        BoundRetry=True,
        Returns=True,
    )
    inv = (
        "CurrentAtStart NoOldFlight CurrentCache FreshVersion PreserveChoice "
        "ConsistentStatus KeepSession Bounded"
    )
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("old-candidate", dict(CheckAdmission=False), "CurrentAtStart"),
        ("join-before-reset", dict(SeparateFlights=False), "NoOldFlight"),
        ("late-result", dict(CheckCompletion=False), "CurrentCache"),
        ("reuse-version", dict(ClearVersion=False), "FreshVersion"),
        ("delete-after-check", dict(CompareRecord=False), "PreserveChoice"),
        ("replace-after-discovery", dict(KeepChoice=False), "PreserveChoice"),
        ("split-status", dict(OneRead=False), "ConsistentStatus"),
        ("close-before-save", dict(SaveFirst=False), "KeepSession"),
        ("extra-retry", dict(BoundRetry=False), "Bounded"),
        ("probe-stalled", dict(Returns=False), "Settled"),
    ]:
        yield "EnvironmentProbe", tag, base | change, inv, "Settled", result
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
        BindDocument=True,
        CheckActivation=True,
        CheckReply=True,
        DropHidden=True,
        ReleaseURL=True,
        ValidateReference=True,
        KeepSaved=True,
        AllowSibling=False,
        AllowOriginal=False,
        RequireLive=True,
        FinishRead=True,
        KeepURL=True,
    )
    inv = "OwnProject Activation CurrentOnly NeverRevoked ValidSource NoBorrow Continuity Geometry"
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("same-filename", dict(BindDocument=False), "OwnProject"),
        ("reused-key", dict(CheckActivation=False), "Activation"),
        ("late-reply", dict(CheckReply=False), "CurrentOnly"),
        ("reply-after-hide", dict(DropHidden=False), "CurrentOnly"),
        ("revoked-early", dict(KeepURL=False), "NeverRevoked"),
        ("leaked-url", dict(ReleaseURL=False), "CurrentOnly"),
        ("broken-snapshot", dict(ValidateReference=False), "ValidSource"),
        ("drop-on-edit", dict(KeepSaved=False), "Continuity"),
        ("other-copy", dict(AllowSibling=True), "NoBorrow"),
        ("flash-original", dict(AllowOriginal=True), "NoBorrow"),
        ("edit-archive", dict(RequireLive=False), "Geometry"),
        ("stranded", dict(FinishRead=False), "Drained"),
    ]:
        yield "SavedFrame", tag, base | change, inv, "Drained", result
    base = dict(
        KeepShown=True,
        NeedMount=True,
        SameKey=True,
        SameBytes=True,
        ClearOnOpen=True,
        WaitForPaint=True,
        RequireCurrent=True,
        RememberPaint=True,
        FinishPaint=True,
        EnableHit=True,
    )
    inv = "Origin NoBorrow Continuity Geometry Useful"
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("drop-on-edit", dict(KeepShown=False), "Continuity"),
        ("borrow-on-open", dict(NeedMount=False), "NoBorrow"),
        ("check-image-only", dict(SameKey=False), "NoBorrow"),
        ("check-key-only", dict(SameBytes=False), "NoBorrow"),
        ("reuse-mount", dict(ClearOnOpen=False), "Origin"),
        ("use-before-painted", dict(WaitForPaint=False), "Geometry"),
        ("use-previous-geometry", dict(RequireCurrent=False), "Geometry"),
        ("never-record-paint", dict(RememberPaint=False), "Continuity"),
        ("reject-ready", dict(EnableHit=False), "Useful"),
        ("decoder-stalled", dict(FinishPaint=False), "Settled"),
    ]:
        yield "MountedEdit", tag, base | change, inv, "Settled", result
    base = dict(
        Exclusive=True,
        HoldForRollback=True,
        RemoveFailed=True,
        NeedPair=True,
        CheckSequence=True,
        KeepPublished=True,
        Rescan=True,
        Limit=2,
        Complete=True,
        OnlyCleanStart=False,
    )
    inv = "CompletePair KeepPrior ReaderSafe RefuseInconsistent Bound Final"
    for tag, change, result in [
        ("candidate", {}, "pass"),
        (
            "unlocked-cleanup-after-name-reuse",
            dict(Exclusive=False, HoldForRollback=False, OnlyCleanStart=True),
            "CompletePair",
        ),
        ("reuse-occupied", dict(Exclusive=False), "ReaderSafe"),
        ("publish-svg-only", dict(NeedPair=False), "CompletePair"),
        ("trust-backward-sequence", dict(CheckSequence=False), "RefuseInconsistent"),
        ("drop-old-on-failure", dict(KeepPublished=False), "KeepPrior"),
        ("never-rescan", dict(Rescan=False), "Final"),
        ("retry-without-bound", dict(Limit=3), "Bound"),
        ("stalled-rollback", dict(RemoveFailed=False), "Settled"),
        ("stalled-commit", dict(Complete=False), "Settled"),
    ]:
        yield "PreviewPublication", tag, base | change, inv, "Settled", result
    base = dict(
        Freeze=True,
        Compare=True,
        Hold=True,
        RequireRead=True,
        RequireMarker=True,
        Finish=True,
    )
    inv = "KeepNew RejectOld KeepAvailable"
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("observe-after-draw", dict(Freeze=False), "KeepNew"),
        ("drop-without-comparison", dict(Compare=False), "KeepNew"),
        ("unlocked-fallback", dict(Hold=False), "KeepNew"),
        ("stamp-blindly", dict(RequireRead=False), "KeepNew"),
        ("ignore-failed-marker", dict(RequireMarker=False), "RejectOld"),
        ("fallback-stuck", dict(Finish=False), "Settled"),
    ]:
        yield "PreviewIsolation", tag, base | change, inv, "Settled", result
    base = dict(
        PrivateFiles=True,
        CompareClaim=True,
        OwnClear=True,
        CheckRead=True,
        Reap=True,
        RetryLocked=True,
        Fence=True,
        Finish=True,
    )
    inv = "StillPrivate KeepClaim OnlyCurrent InlineMatches Clean Winner"
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("shared-parts", dict(PrivateFiles=False), "StillPrivate"),
        ("publish-after-replacement", dict(CompareClaim=False), "OnlyCurrent"),
        ("cancel-next-owner", dict(OwnClear=False), "KeepClaim"),
        ("read-latest-by-name", dict(CheckRead=False), "InlineMatches"),
        ("forget-dead-writer", dict(Reap=False), "Clean"),
        ("forget-busy-writer", dict(RetryLocked=False), "Clean"),
        ("late-file-after-takeover", dict(Fence=False), "Clean"),
        ("response-never-finishes", dict(Finish=False), "Settled"),
    ]:
        yield "PreviewStaging", tag, base | change, inv, "Settled", result
    base = dict(
        HeaderDeadline=True,
        BodyDeadline=True,
        StopAtTwo=True,
        RetryTransient=True,
        RespectStatus=True,
        CheckSession=True,
        CheckAbort=True,
        GuardResult=True,
        GuardTimer=True,
        ClearTimer=True,
    )
    inv = "Budget StopOnHTTP CanRetry CurrentSession CurrentFrame Recovery Timers"
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("silent-headers", dict(HeaderDeadline=False), "Settled"),
        ("silent-body", dict(BodyDeadline=False), "Settled"),
        ("third-request", dict(StopAtTwo=False), "Budget"),
        ("no-retry", dict(RetryTransient=False), "CanRetry"),
        ("retry-rejected", dict(RespectStatus=False), "StopOnHTTP"),
        ("reclaimed", dict(CheckSession=False), "CurrentSession"),
        ("retired-409", dict(CheckAbort=False), "Recovery"),
        ("late-success", dict(GuardResult=False), "CurrentFrame"),
        ("late-release", dict(GuardTimer=False), "Timers"),
        ("leaked-timer", dict(ClearTimer=False), "Timers"),
    ]:
        yield "PreviewRead", tag, base | change, inv, "Settled", result
    base = dict(
        Consent=True,
        CheckIntent=True,
        CheckCancel=True,
        CheckView=True,
        CheckProject=True,
        CheckContent=True,
        CheckIndex=True,
        CheckQueue=True,
        CheckInstall=True,
        ReviewAgain=True,
        ClearRetired=True,
        KeepCurrent=True,
        Bounded=True,
    )
    inv = "Authorized Selected Withdrawn Checked CheckAfterRead CheckAfterQueue ResourceOwner OnScreen NeedsClick"
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("ignored-cancel", dict(Consent=False), "Authorized"),
        ("late-after-stop", dict(CheckCancel=False), "Withdrawn"),
        ("stale-approval", dict(CheckIntent=False), "Selected"),
        ("reused-project", dict(CheckView=False), "CheckAfterRead"),
        ("same-name", dict(CheckProject=False), "Checked"),
        ("changed-layout", dict(CheckContent=False), "Checked"),
        ("reassigned", dict(CheckIndex=False), "Checked"),
        ("switch-after-edit", dict(CheckQueue=False), "CheckAfterQueue"),
        ("missing-layout", dict(CheckInstall=False), "OnScreen"),
        ("auto-start", dict(ReviewAgain=False), "NeedsClick"),
        ("stranded-read", dict(ClearRetired=False), "ResourceOwner"),
        ("late-cleanup", dict(KeepCurrent=False), "ResourceOwner"),
        ("silent-peer", dict(Bounded=False), "Drained"),
    ]:
        yield "ExportReview", tag, base | change, inv, "Drained", result
    base = dict(
        WaitForFrame=True,
        SharedOpen=True,
        SharedEdit=True,
        ReadLatest=True,
        StopTimer=True,
        StayOffline=True,
        NoticeLoss=True,
        AcceptFrame=True,
        TimersRun=True,
    )
    inv = "OnTime NoTimer Kept Retired LostOnce Usable"
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("ready-without-first-render", dict(WaitForFrame=False), "Settled"),
        ("extra-copy-budget", dict(SharedOpen=False), "OnTime"),
        ("typing-extends-budget", dict(SharedEdit=False), "OnTime"),
        ("old-title", dict(ReadLatest=False), "Kept"),
        ("timer-while-interactive", dict(StopTimer=False), "NoTimer"),
        ("late-frame", dict(StayOffline=False), "Retired"),
        ("ignored-409", dict(NoticeLoss=False), "LostOnce"),
        ("reject-good-frame", dict(AcceptFrame=False), "Usable"),
        ("no-timer-progress", dict(TimersRun=False), "Settled"),
    ]:
        yield "RefineDeadline", tag, base | change, inv, "Settled", result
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

    base = dict(
        TrackSizeEarly=True,
        CancelEarly=True,
        CheckDocument=True,
        CheckGlyphs=True,
        WaitForTap=True,
        KeepReply=True,
        RememberGesture=True,
        RecheckHeld=True,
        Deadline=True,
        FreeQueue=True,
    )
    inv = "NoOrphanWrites NoLostEdit CompleteGlyphs NoPressWrite RespectGesture QueueFree FirstFit KeepGood"
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("late-facts", dict(TrackSizeEarly=False), "FirstFit"),
        ("late-cancel", dict(CancelEarly=False), "NoOrphanWrites"),
        ("allow-edit", dict(CheckDocument=False), "NoLostEdit"),
        ("allow-tofu", dict(CheckGlyphs=False), "CompleteGlyphs"),
        ("drop-on-press", dict(KeepReply=False), "KeepGood"),
        ("apply-on-press", dict(WaitForTap=False), "NoPressWrite"),
        ("forget-cancel", dict(RememberGesture=False), "RespectGesture"),
        ("stopped-while-held", dict(RecheckHeld=False), "NoOrphanWrites"),
        ("queue-held-by-pointer", dict(FreeQueue=False), "QueueFree"),
        ("pointer-never-returns", dict(Deadline=False), "Settles"),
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

    base = dict(
        AdoptProbe=False,
        StopConflict=True,
        CheckLoad=True,
        BindQueue=True,
        BindReply=True,
        CompareCopy=True,
        KeepOthers=True,
    )
    common = "NoSilentOverwrite NoLateReceipt KeepNewCopy"
    # Replay the entire old path past the earlier errors, all the way to a disk overwrite.
    yield (
        "SaveOwnership",
        "replay-unseen",
        base | dict(AdoptProbe=True, StopConflict=False),
        common,
        "OthersDrain",
        "NoSilentOverwrite",
    )
    inv = common + " ProbeNotPermission StopSameBase NewLoadCanSave"
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("unseen-as-base", dict(AdoptProbe=True), "ProbeNotPermission"),
        ("continue-conflict", dict(StopConflict=False), "StopSameBase"),
        ("stale-conflict", dict(CheckLoad=False), "NewLoadCanSave"),
        ("borrow-new-base", dict(BindQueue=False), "NoSilentOverwrite"),
        ("late-receipt", dict(BindReply=False), "NoLateReceipt"),
        ("drop-later-edit", dict(CompareCopy=False), "KeepNewCopy"),
        ("abandon-other", dict(KeepOthers=False), "OthersDrain"),
    ]:
        yield "SaveOwnership", tag, base | change, inv, "OthersDrain", result

    base = dict(CheckPrompt=True, CheckSummary=True)
    inv = "OnlyShownConflict NoOtherTarget ConsentHonoured"
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("same-document", dict(CheckPrompt=False), "OnlyShownConflict"),
        ("after-summary", dict(CheckSummary=False), "NoOtherTarget"),
    ]:
        yield "OverwriteConsent", tag, base | change, inv, "Settles", result

    base = dict(
        CheckIntent=True,
        CheckEpoch=True,
        CheckLoad=True,
        CheckConsent=True,
        AdoptEarly=False,
        CheckStatus=True,
        AlwaysInstall=True,
    )
    inv = "OnlyCurrentEffects NoEarlyAdoption KeepLaterView Feedback OpenIfApproved"
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("newer-fails", dict(CheckIntent=False), "OnlyCurrentEffects"),
        ("return-to-project", dict(CheckEpoch=False), "OnlyCurrentEffects"),
        ("reopened-doc", dict(CheckLoad=False), "OnlyCurrentEffects"),
        ("late-confirm", dict(CheckConsent=False), "OnlyCurrentEffects"),
        ("early-copy", dict(AdoptEarly=True), "NoEarlyAdoption"),
        ("late-status", dict(CheckStatus=False), "OnlyCurrentEffects"),
        ("skip-install", dict(AlwaysInstall=False), "OpenIfApproved"),
    ]:
        yield "RecentSelection", tag, base | change, inv, "Settles", result

    base = dict(
        ReviewBytes=True,
        ReviewLoad=True,
        CheckEdit=True,
        CheckEpoch=True,
        RequireBackup=True,
        KeepBoth=True,
        ClearOldTimer=True,
        AllowChoice=True,
        GuardMeasure=True,
        GuardLeave=True,
        HonorSave=True,
    )
    inv = "OnlyDisplayed FreshReload KeepMine KeepOther NoImplicitSave ExplicitSave Useful"
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("other-tab", dict(ReviewBytes=False), "OnlyDisplayed"),
        ("old-button", dict(ReviewLoad=False), "OnlyDisplayed"),
        ("edit-during-reload", dict(CheckEdit=False), "FreshReload"),
        ("return-to-project", dict(CheckEpoch=False), "FreshReload"),
        ("no-space", dict(RequireBackup=False), "KeepMine"),
        ("single-slot", dict(KeepBoth=False), "KeepOther"),
        ("old-timer", dict(ClearOldTimer=False), "NoImplicitSave"),
        ("measured-text", dict(GuardMeasure=False), "NoImplicitSave"),
        ("before-unload", dict(GuardLeave=False), "NoImplicitSave"),
        ("block-explicit", dict(HonorSave=False), "ExplicitSave"),
        ("refuse-all", dict(AllowChoice=False), "Useful"),
    ]:
        yield "DraftRetention", tag, base | change, inv, "Settles", result

    base = dict(
        BindWait=True,
        BindLoad=True,
        BindEpoch=True,
        BindConflict=True,
        BindStatus=True,
        SplitQueue=True,
        AllowCurrent=True,
        DrainQueue=True,
    )
    inv = "OnlyRequested CurrentWorks KeepNewStatus OwnQueueSlot"
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("unchecked-confirm", dict(BindWait=False), "OnlyRequested"),
        ("reopen-same-id", dict(BindLoad=False), "OnlyRequested"),
        ("return-to-project", dict(BindEpoch=False), "OnlyRequested"),
        ("same-conflict-kind", dict(BindConflict=False), "OnlyRequested"),
        ("late-get", dict(BindStatus=False), "KeepNewStatus"),
        ("coalesce-across-projects", dict(SplitQueue=False), "OwnQueueSlot"),
        ("refuse-current", dict(AllowCurrent=False), "CurrentWorks"),
        ("stalled-queue", dict(DrainQueue=False), "Settles"),
    ]:
        yield "SaveAdmission", tag, base | change, inv, "Settles", result

    base = dict(
        BindSummary=True,
        RecheckStage=True,
        RecheckBusy=True,
        ExclusiveCreate=True,
        FailClosed=True,
        ReceiptFromBuffer=True,
        Limit=5,
        CleanTemp=True,
        NoReplay=True,
        Retry=True,
        SplitReplace=False,
    )
    inv = (
        "SummaryMatches OnlyObserved UnreadableSafe OwnReceipt Bound Clean OnceVisible NormalWorks"
    )
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("summary-path-reread", dict(BindSummary=False), "SummaryMatches"),
        ("skip-before-publish", dict(RecheckStage=False), "OnlyObserved"),
        ("trust-before-sleep", dict(RecheckBusy=False), "OnlyObserved"),
        ("replace-new-file", dict(ExclusiveCreate=False), "OnlyObserved"),
        ("allow-unreadable", dict(FailClosed=False), "UnreadableSafe"),
        ("adopt-external-reply", dict(ReceiptFromBuffer=False), "OwnReceipt"),
        ("retry-once-too-often", dict(Limit=6), "Bound"),
        ("leak-temporary", dict(CleanTemp=False), "Clean"),
        ("replay-after-sync-error", dict(NoReplay=False), "OnceVisible"),
        ("wedged-backoff", dict(Retry=False), "Settles"),
        # A model boundary with a real counterexample, not an implementation fault injection.
        ("external-between-check-and-replace", dict(SplitReplace=True), "OnlyObserved"),
    ]:
        yield "DocumentPublish", tag, base | change, inv, "Settles", result

    base = dict(
        KeepOld=True,
        VerifyOld=True,
        SafeName=True,
        GuardCurrent=True,
        KeepLater=True,
        CheckLater=True,
        PreserveMoved=True,
        ReportRecovery=True,
        CleanKnown=True,
        FinishRestore=True,
        CheckReceipt=True,
    )
    inv = "Preserved AuthorizedRestore Honest Clean Warn Normal"
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("destructive-publish", dict(KeepOld=False), "Preserved"),
        ("discard-without-check", dict(VerifyOld=False), "Preserved"),
        ("reap-after-crash", dict(SafeName=False), "Preserved"),
        ("restore-over-known-edit", dict(GuardCurrent=False), "AuthorizedRestore"),
        ("destructive-rollback", dict(KeepLater=False), "Preserved"),
        ("assume-rollback-won", dict(CheckLater=False), "Preserved"),
        ("discard-after-partial-rename", dict(PreserveMoved=False), "Preserved"),
        ("hide-retained-file", dict(ReportRecovery=False), "Warn"),
        ("leak-baseline", dict(CleanKnown=False), "Clean"),
        ("ack-after-rollback", dict(CheckReceipt=False), "Honest"),
        ("stalled-restore", dict(FinishRestore=False), "Settles"),
    ]:
        yield "DocumentExchange", tag, base | change, inv, "Settles", result

    base = dict(
        CheckProject=True,
        CheckFile=True,
        CheckRevision=True,
        CheckSession=True,
        CheckQueued=True,
        PropagateOwn=True,
        PropagateForeign=False,
        KeepDirty=True,
        ContinueLocal=True,
        Dispatch=True,
    )
    inv = "OnlyCurrent EditsRemain NoRetarget OwnSuccessor IndependentSlot NoFalseSuccess"
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("other-project", dict(CheckProject=False), "OnlyCurrent"),
        ("other-file", dict(CheckFile=False), "OnlyCurrent"),
        ("other-revision", dict(CheckRevision=False), "OnlyCurrent"),
        ("old-load", dict(CheckSession=False), "OnlyCurrent"),
        ("retarget-at-dispatch", dict(CheckQueued=False), "NoRetarget"),
        ("inherit-foreign-revision", dict(PropagateForeign=True), "NoRetarget"),
        ("lose-own-revision", dict(PropagateOwn=False), "OwnSuccessor"),
        ("hide-edits", dict(KeepDirty=False), "EditsRemain"),
        ("drop-local", dict(ContinueLocal=False), "IndependentSlot"),
        ("block-dispatch", dict(Dispatch=False), "Settles"),
    ]:
        yield "ProjectWriteQueue", tag, base | change, inv, "Settles", result

    base = dict(
        CheckAck=True,
        CheckProject=True,
        CheckLoad=True,
        CheckHold=True,
        CheckReturn=True,
        CheckRetry=True,
        CheckYield=True,
        CheckTarget=True,
        CheckHead=True,
        CheckTail=True,
        KeepTail=True,
        CheckQueue=True,
        CheckRename=True,
        Timeout=True,
    )
    inv = "OwnDecision OwnEntry OwnTarget KeepActions"
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("late-ack", dict(CheckAck=False), "OwnDecision"),
        ("project-return", dict(CheckProject=False), "OwnDecision"),
        ("same-id-reloaded", dict(CheckLoad=False), "OwnDecision"),
        ("new-choice", dict(CheckHold=False), "OwnDecision"),
        ("wrong-queue", dict(CheckReturn=False), "OwnDecision"),
        ("retry-another", dict(CheckRetry=False), "OwnDecision"),
        ("late-yield", dict(CheckYield=False), "OwnDecision"),
        ("late-unlock", dict(CheckTarget=False), "OwnDecision"),
        ("run-after-switch", dict(CheckHead=False), "OwnTarget"),
        ("run-after-first", dict(CheckTail=False), "OwnTarget"),
        ("drop-queued", dict(KeepTail=False), "KeepActions"),
        ("old-action", dict(CheckQueue=False), "OwnEntry"),
        ("next-name", dict(CheckRename=False), "OwnDecision"),
        ("silent-peer", dict(Timeout=False), "Settles"),
    ]:
        yield "WindowHandoff", tag, base | change, inv, "Settles", result

    base = dict(
        FlushInput=True,
        CheckWrite=True,
        CheckSecond=True,
        WaitTrial=True,
        SaveRepair=True,
        CheckEdit=True,
        CheckTxn=True,
        CheckLoad=True,
        CheckProject=True,
        CheckAfter=True,
        BoundAttempts=True,
        Detach=True,
        Deadline=True,
        StayOnTimeout=True,
        KeepSuccess=True,
    )
    inv = (
        "InputHandled OwnDocument Bound BaseWritten TrialSettled RepairWritten Released NormalClose"
    )
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("unfinished-input", dict(FlushInput=False), "InputHandled"),
        ("earlier-saved", dict(CheckWrite=False), "BaseWritten"),
        ("late-failure", dict(CheckSecond=False), "RepairWritten"),
        ("early-close", dict(WaitTrial=False), "TrialSettled"),
        ("unsaved-redraw", dict(SaveRepair=False), "RepairWritten"),
        ("later-edit", dict(CheckEdit=False), "OwnDocument"),
        ("new-gesture", dict(CheckTxn=False), "OwnDocument"),
        ("reopen", dict(CheckLoad=False), "OwnDocument"),
        ("project-return", dict(CheckProject=False), "OwnDocument"),
        ("late-switch", dict(CheckAfter=False), "OwnDocument"),
        ("retry-save", dict(BoundAttempts=False), "Bound"),
        ("leaked-listener", dict(Detach=False), "Released"),
        ("no-deadline", dict(Deadline=False), "Settles"),
        ("close-on-timeout", dict(StayOnTimeout=False), "TrialSettled"),
        ("always-stay", dict(KeepSuccess=False), "NormalClose"),
    ]:
        yield "CloseRedraw", tag, base | change, inv, "Settles", result

    base = dict(
        Carry=True,
        Chain=True,
        FromCurrent=True,
        OnlyReceipts=True,
        ComparingBoth=True,
        CheckOwner=True,
        NeedWrite=True,
        Decide=True,
    )
    inv = "NoOtherInput SameSession Proof CanLeave"
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("raw-reference", dict(Carry=False), "CanLeave"),
        ("one-receipt-only", dict(Chain=False), "CanLeave"),
        ("adopt-current", dict(FromCurrent=False), "NoOtherInput"),
        ("derived-as-receipt", dict(OnlyReceipts=False), "NoOtherInput"),
        ("skip-inactive", dict(ComparingBoth=False), "NoOtherInput"),
        ("same-id", dict(CheckOwner=False), "SameSession"),
        ("no-disk-confirmation", dict(NeedWrite=False), "Proof"),
        ("no-answer", dict(Decide=False), "Settles"),
    ]:
        yield "SavedInputs", tag, base | change, inv, "Settles", result

    base = dict(
        GuardProject=True,
        CheckConflict=True,
        CheckReceipt=True,
        CheckConsent=True,
        CheckEdit=True,
        CheckLoad=True,
        CheckProject=True,
        CheckKey=True,
        CheckBytes=True,
        CheckPriority=True,
        CheckTemplate=True,
        RecheckDisk=True,
        LateOwner=True,
        AllowOpen=True,
        Dispatch=True,
        GuardHidden=True,
        SettleDisplaced=True,
        SeparateConsent=True,
        ReadBack=True,
        RequireBackup=True,
        CheckOutgoingBytes=True,
        AcceptMoved=True,
        AcceptReceipt=True,
    )
    inv = "LocalVerified SafeExit NoLaterEdit SelectedSource NoEarlyEffects CanOpen"
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("project-ignores-flush", dict(GuardProject=False), "SafeExit"),
        ("conflict-and-full", dict(CheckConflict=False), "SafeExit"),
        ("other-write", dict(CheckReceipt=False), "SafeExit"),
        ("ignore-cancel", dict(CheckConsent=False), "SafeExit"),
        ("pending-edit", dict(CheckEdit=False), "NoLaterEdit"),
        ("reopen", dict(CheckLoad=False), "NoLaterEdit"),
        ("project-return", dict(CheckProject=False), "NoLaterEdit"),
        ("shifted-slot", dict(CheckKey=False), "SelectedSource"),
        ("same-time", dict(CheckBytes=False), "SelectedSource"),
        ("new-primary", dict(CheckPriority=False), "SelectedSource"),
        ("unknown-progress", dict(CheckTemplate=False), "SelectedSource"),
        ("late-progress", dict(RecheckDisk=False), "SelectedSource"),
        ("early-owner", dict(LateOwner=False), "NoEarlyEffects"),
        ("refuse-all", dict(AllowOpen=False), "CanOpen"),
        ("no-disk-result", dict(Dispatch=False), "Settles"),
        ("invisible-question", dict(GuardHidden=False), "Settles"),
        ("replaced-question", dict(SettleDisplaced=False), "Settles"),
        ("borrow-answer", dict(SeparateConsent=False), "SafeExit"),
        ("silent-store", dict(ReadBack=False), "LocalVerified"),
        ("vanished", dict(RequireBackup=False), "SafeExit"),
        ("other-body", dict(CheckOutgoingBytes=False), "SafeExit"),
        ("primary-only", dict(AcceptMoved=False), "CanOpen"),
        ("ignore-receipt", dict(AcceptReceipt=False), "CanOpen"),
    ]:
        yield "LeaveDocument", tag, base | change, inv, "Settles", result

    base = dict(
        BindFigure=True,
        RequireLive=True,
        RestoreFailure=True,
        RemoveHook=True,
        SkipLayout=True,
        VectorOnly=True,
        AlignPreview=True,
        AlignHit=True,
        AlignExport=True,
        AlignRuns=True,
    )
    inv = (
        "NoLeak Released OwnFigure Expired LayoutNative RasterNative "
        "PreviewAuthority HitAuthority ExportAuthority RunAuthority"
    )
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("other-figure", dict(BindFigure=False), "OwnFigure"),
        ("copied-context", dict(RequireLive=False), "Expired"),
        ("failed-save", dict(RestoreFailure=False), "Released"),
        ("draw-retained", dict(RemoveHook=False), "NoLeak"),
        ("layout-probe", dict(SkipLayout=False), "LayoutNative"),
        ("bitmap", dict(VectorOnly=False), "RasterNative"),
        ("preview-measure", dict(AlignPreview=False), "PreviewAuthority"),
        ("legend-reflow", dict(AlignHit=False), "HitAuthority"),
        ("svg-only", dict(AlignExport=False), "ExportAuthority"),
        ("split-label", dict(AlignRuns=False), "RunAuthority"),
    ]:
        yield "VectorMetrics", tag, base | change, inv, "Settles", result

    base = dict(
        CheckOriginal=True,
        InspectDraw=True,
        InspectComposite=True,
        OwnLayer=True,
        Separate=True,
        RestoreNormal=True,
        RestoreError=True,
    )
    inv = "Honest Useful Grouped Independent NoResidue"
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("inspect-group", dict(CheckOriginal=False), "Useful"),
        ("unverified-draw", dict(InspectDraw=False), "Honest"),
        ("unverified-composite", dict(InspectComposite=False), "Honest"),
        ("missing-target", dict(OwnLayer=False), "Grouped"),
        ("merge-layers", dict(Separate=False), "Independent"),
        ("leaked-layer", dict(RestoreNormal=False), "NoResidue"),
        ("partial-save", dict(RestoreError=False), "NoResidue"),
    ]:
        yield "LayerPairing", tag, base | change, inv, "Settles", result

    base = dict(
        ReadSave=True,
        ReadSwitch=True,
        ReadIdle=True,
        ReadLast=True,
        ReadExit=True,
        Both=True,
        CheckView=True,
        NeedExit=True,
        MatchRun=True,
        BindReceipt=True,
        Replay=True,
        Compare=True,
        AllowClean=True,
        Deadline=True,
    )
    inv = "AllSamples Exited ThisRun Useful"
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("after-save", dict(ReadSave=False), "AllSamples"),
        ("after-switch", dict(ReadSwitch=False), "AllSamples"),
        ("before-next", dict(ReadIdle=False), "AllSamples"),
        ("last-open", dict(ReadLast=False), "AllSamples"),
        ("after-exit", dict(ReadExit=False), "AllSamples"),
        ("active-only", dict(Both=False), "AllSamples"),
        ("memory-only", dict(CheckView=False), "AllSamples"),
        ("summary-before-exit", dict(NeedExit=False), "Exited"),
        ("old-run", dict(MatchRun=False), "ThisRun"),
        ("retry-label", dict(BindReceipt=False), "ThisRun"),
        ("digest-only", dict(Replay=False), "ThisRun"),
        ("changed-metric", dict(Compare=False), "ThisRun"),
        ("refuse-all", dict(AllowClean=False), "Useful"),
        ("no-timeout", dict(Deadline=False), "Settles"),
    ]:
        yield "SoakQualification", tag, base | change, inv, "Settles", result

    base = dict(
        CheckDocument=True,
        CheckCancel=True,
        AskAgain=True,
        RecheckFigure=True,
        WaitRelease=True,
        Deadline=True,
    )
    inv = "OwnDocument NoWriteAfterCancel ExactBasis OwnTransaction OncePerClick FailsOnlyForCause"
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("any-document", dict(CheckDocument=False), "OwnDocument"),
        ("write-after-esc", dict(CheckCancel=False), "NoWriteAfterCancel"),
        ("ask-once", dict(AskAgain=False), "FailsOnlyForCause"),
        ("old-figure", dict(RecheckFigure=False), "ExactBasis"),
        ("write-in-drag", dict(WaitRelease=False), "OwnTransaction"),
        ("no-deadline", dict(Deadline=False), "Settles"),
    ]:
        yield "StyleBrush", tag, base | change, inv, "Settles", result
    yield "StyleBrush", "fit-reached", base, "NeverFits", "Settles", "NeverFits"

    base = dict(
        CheckDocument=True,
        CheckCancel=True,
        Recheck=True,
        WaitRelease=True,
        AllAtOnce=True,
        SkipBroken=True,
        Deadline=True,
    )
    inv = "OwnDocument NoWriteAfterCancel ExactBasis OwnTransaction NothingHalfDone"
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("any-document", dict(CheckDocument=False), "OwnDocument"),
        ("write-after-esc", dict(CheckCancel=False), "NoWriteAfterCancel"),
        ("read-once", dict(Recheck=False), "ExactBasis"),
        ("write-in-drag", dict(WaitRelease=False), "OwnTransaction"),
        ("one-by-one", dict(AllAtOnce=False), "NothingHalfDone"),
        ("stop-at-broken", dict(SkipBroken=False), "Settles"),
        ("no-deadline", dict(Deadline=False), "Settles"),
    ]:
        yield "StyleBrushBatch", tag, base | change, inv, "Settles", result
    yield "StyleBrushBatch", "partial-reached", base, "NeverPartial", "Settles", "NeverPartial"

    base = dict(
        Crashes=2,
        Tag='"process"',
        OwnPending=True,
        FailOld=True,
        Reopen=True,
        Draws=True,
        Closes=True,
    )
    inv = "OwnFigure OwnClose LiveProcess DistinctIds"
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("no-exit", dict(Crashes=0), "pass"),
        ("sequence-only-draw", dict(Tag='"none"', Closes=False), "OwnFigure"),
        ("sequence-only-close", dict(Tag='"none"', Draws=False), "OwnClose"),
        ("reused-pid", dict(Tag='"pid"', Closes=False), "OwnFigure"),
        ("clear-all-pending", dict(OwnPending=False), "LiveProcess"),
        ("ignore-old-reader", dict(FailOld=False), "Recovers Answered"),
        ("refuse-stale", dict(Reopen=False), "Recovers"),
    ]:
        yield "SupervisorEpoch", tag, base | change, inv, "Recovers Answered", result

    base = dict(
        Edits=2,
        RefuseUnknown=True,
        SealFirst=True,
        BackupFirst=True,
        Recheck=True,
        Rollback=True,
        CheckRestore=True,
        FailClosed=True,
        OwnIdentity=True,
        SplitReplace=False,
        SplitRestore=False,
    )
    inv = "ExternalKept OriginalKept HonestFailure OwnReceipt Normal"
    for tag, change, result in [
        ("candidate", {}, "pass"),
        ("no-editor", dict(Edits=0), "pass"),
        ("publish-unknown", dict(RefuseUnknown=False), "OwnReceipt"),
        ("unknown-equals-unknown", dict(RefuseUnknown=False, FailClosed=False), "ExternalKept"),
        ("measure-after-replace", dict(SealFirst=False), "ExternalKept"),
        ("restore-without-check", dict(CheckRestore=False), "ExternalKept"),
        ("replace-without-recheck", dict(Recheck=False), "ExternalKept"),
        ("backup-one-at-a-time", dict(BackupFirst=False), "HonestFailure"),
        ("no-rollback", dict(Rollback=False), "HonestFailure"),
        ("adopt-external-receipt", dict(OwnIdentity=False), "OwnReceipt"),
        ("edit-between-check-and-replace", dict(SplitReplace=True), "ExternalKept"),
        ("edit-between-check-and-restore", dict(SplitRestore=True), "ExternalKept"),
    ]:
        # Other promises break first there and would hide the unsafe restore.
        checks = "ExternalKept" if tag == "unknown-equals-unknown" else inv
        yield "WriteBack", tag, base | change, checks, "Settles", result


def validate_plan(plan):
    """A valid subset of the models cannot stand in for the full protocol check."""
    models = {p.stem for p in Path(__file__).resolve().parent.glob("*.tla")}
    if not models or {row[0] for row in plan} != models:
        raise ValueError("Model inventory does not match the plan")
    if len({(row[0], row[1]) for row in plan}) != len(plan):
        raise ValueError("duplicate model scenario")
    for model in models:
        controls = [(tag, result) for name, tag, *_, result in plan if name == model]
        if ("candidate", "pass") not in controls or not any(r != "pass" for _, r in controls):
            raise ValueError(f"{model} requires a candidate and a negative control")
    for model, tag, _, invariants, properties, expected in plan:
        checks = invariants.split() + properties.split()
        if expected != "pass" and (
            not expected.split() or not set(expected.split()) <= set(checks)
        ):
            raise ValueError(f"{model}/{tag} expects an undeclared counterexample")


def verified(plan, rows):
    return (
        bool(plan)
        and len(plan) == len(rows)
        and all(
            (row["model"], row["scenario"]) == (entry[0], entry[1])
            and row["expected"] == row["outcome"] == entry[-1]
            and 0 < (row["distinct"] or 0) <= (row["generated"] or 0)
            for entry, row in zip(plan, rows, strict=True)
        )
    )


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
        try:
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
        except subprocess.TimeoutExpired as exc:
            partial = (exc.stdout or b"").decode("utf-8", errors="replace")
            result = subprocess.CompletedProcess(cmd, 124, stdout=partial + "\nTLC timed out\n")
    log = result.stdout
    (folder / "result.log").write_text(log, encoding="utf-8")
    # Progress(depth) also reports counters. Only use the final standalone
    # summary and never accept a successful run with unexplored states.
    counts = re.findall(
        r"^(\d+) states generated, (\d+) distinct states found, (\d+) states left on queue\.$",
        log,
        re.MULTILINE,
    )
    generated, distinct, remaining = map(int, counts[0]) if len(counts) == 1 else (None, None, None)
    start = re.search(r"^State 1: <Initial predicate>$", log, re.MULTILINE)
    trace = log[start.end() :] if start else ""
    failure = re.search(r"^Error: Invariant (\w+) is violated\.$", log, re.MULTILINE)
    temporal = re.search(
        r"^Error: Temporal propert(?:y|ies) (.+?) (?:was|were) violated\.$", log, re.MULTILINE
    )
    if (
        result.returncode == 0
        and remaining == 0
        and "Model checking completed. No error has been found." in log
    ):
        observed = "pass"
    elif result.returncode == 12 and failure and re.search(r"^State 2: <", trace, re.MULTILINE):
        observed = failure[1]
    elif (
        result.returncode == 13
        and temporal
        and re.search(r"^(?:State \d+: Stuttering|Back to state \d+)", trace, re.MULTILINE)
    ):
        observed = temporal[1].replace(" and ", " ")
    else:
        observed = "error"
    row = dict(
        model=model,
        scenario=tag,
        expected=expected,
        outcome=observed,
        exit=result.returncode,
        generated=generated,
        distinct=distinct,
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
    plan = list(cases())
    validate_plan(plan)
    rows = [run(case, jar, out) for case in plan]
    passed = verified(plan, rows)
    report = dict(
        sha=os.environ.get("GITHUB_SHA"),
        pr_head=os.environ.get("PROTOCOL_PR_HEAD") or None,
        tlc_sha256=JAR,
        passed=passed,
        cases=rows,
    )
    (out / "results.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if not passed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
