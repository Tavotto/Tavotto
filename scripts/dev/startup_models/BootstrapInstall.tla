----------------------- MODULE BootstrapInstall -------------------------
EXTENDS Naturals
(*
 A server receives a duplicate request before the first attempt exits.
 Scheduling may fail. A user can pick another interpreter while pip runs.
 A disconnected observer must not change a committed result.

 On the page the first terminal reply can arrive by event or HTTP. A
 second click, a process restart, the old HTTP completion, a stale GET
 and delayed events may interleave. Identifiers are distinct. Only the
 receipt of a terminal outcome is modeled, not HTTP delivery or timing.
*)
CONSTANTS Reserve, ProtectChoice, SettleFailure, ObserverOnly, GuardPost,
          GuardProcess, GuardRead, RefreshReceipt, KeepProgress
VARIABLE s

Init ==
    \E side \in {"server", "page"}:
        s = [side |-> side, phase |-> IF side = "server" THEN "queued" ELSE "waiting",
             tasks |-> 1, duplicate |-> FALSE, busy |-> TRUE,
             user |-> FALSE, selected |-> "none", committed |-> FALSE,
             state |-> "running", clicks |-> 1, reply |-> FALSE, event |-> FALSE,
             reached |-> FALSE, reads |-> 0, restarted |-> FALSE, boot |-> 0,
             staleRead |-> FALSE, staleEvent |-> FALSE, shown |-> "initial",
             observed |-> FALSE, lost |-> FALSE]

Duplicate ==
    /\ s.side = "server" /\ s.busy /\ ~s.duplicate
    /\ s' = [s EXCEPT !.duplicate = TRUE, !.tasks = IF Reserve THEN @ ELSE @ + 1]

Pick ==
    /\ s.side = "server" /\ ~s.user
    /\ s' = [s EXCEPT !.user = TRUE, !.selected = "user"]

Execute ==
    /\ s.side = "server"
    /\ s.phase \in {"queued", "working"}
    /\ \/ s' = [s EXCEPT !.phase = "stopped",
                          !.busy = ~SettleFailure,
                          !.state = IF SettleFailure THEN "failed" ELSE @]
       \/ IF s.phase = "queued"
          THEN s' = [s EXCEPT !.phase = "working"]
          ELSE s' = [s EXCEPT !.phase = "notify", !.committed = TRUE,
                               !.selected = IF ProtectChoice /\ s.user THEN @ ELSE "managed",
                               !.busy = FALSE, !.state = "done"]
Notify ==
    /\ s.phase = "notify"
    /\ \E delivered \in BOOLEAN:
        s' = [s EXCEPT !.phase = "stopped",
                       !.state = IF delivered \/ ObserverOnly THEN @ ELSE "failed"]

\* A terminal snapshot can arrive before the POST finishes. If the POST
\* finishes first, a later duplicate of the event must not refresh twice.
Receive ==
    /\ s.side = "page" /\ ~s.restarted
    /\ \E http \in BOOLEAN:
        /\ IF http THEN ~s.reply ELSE ~s.event
        /\ s' = [s EXCEPT !.reply = @ \/ http, !.event = @ \/ ~http,
                          !.reached = TRUE,
                          !.busy = IF s.clicks = 1 \/ (http /\ ~GuardPost) THEN FALSE ELSE @,
                          !.state = IF s.clicks = 1 THEN "done" ELSE @,
                          !.reads = IF ~s.reached /\ (~http \/ RefreshReceipt) THEN @ + 1 ELSE @]

Click ==
    /\ s.side = "page" /\ s.reached /\ s.clicks = 1 /\ ~s.restarted
    /\ s' = [s EXCEPT !.clicks = 2, !.busy = TRUE, !.state = "pending"]
Observe ==
    /\ s.side = "page" /\ s.clicks = 2 /\ ~s.observed /\ ~s.restarted
    /\ s' = [s EXCEPT !.observed = TRUE, !.state = "running", !.busy = TRUE]
PostError ==
    /\ s.side = "page" /\ s.observed /\ ~s.lost /\ ~s.restarted
    /\ s' = [s EXCEPT !.lost = TRUE, !.busy = IF KeepProgress THEN @ ELSE FALSE]
Restart ==
    /\ s.side = "page" /\ ~s.restarted
    /\ s' = [s EXCEPT !.restarted = TRUE, !.boot = 1, !.busy = TRUE, !.state = "running"]
Replay ==
    /\ s.restarted /\ ~s.staleEvent
    /\ s' = [s EXCEPT !.staleEvent = TRUE,
                      !.boot = IF GuardProcess THEN @ ELSE 0,
                      !.state = IF GuardProcess THEN @ ELSE "failed"]
OldGet ==
    /\ s.side = "page" /\ (s.reached \/ s.restarted) /\ ~s.staleRead
    /\ s' = [s EXCEPT !.staleRead = TRUE, !.shown = IF GuardRead THEN @ ELSE "old"]

Step == Duplicate \/ Pick \/ Execute \/ Notify \/ Receive \/ Click \/ Observe
        \/ PostError \/ Restart \/ Replay \/ OldGet
Next == Step \/ (~ENABLED Step /\ UNCHANGED s)
Spec == Init /\ [][Next]_s /\ WF_s(Step)

OneTask == s.side = "server" => s.tasks = 1
UserChoice == s.user => s.selected = "user"
CommitStable == s.committed => s.state = "done"
StillPending == s.phase = "waiting" /\ s.clicks = 2 /\ ~s.observed /\ ~s.restarted => s.busy
ProgressSurvives == s.lost /\ ~s.restarted => s.busy
CurrentProcess == s.restarted => s.boot = 1
CurrentRead == s.shown # "old"
OneRefresh == s.reached => s.reads = 1
Settled == s.side = "server" => <>(s.phase = "stopped" /\ ~s.busy)
=========================================================================
