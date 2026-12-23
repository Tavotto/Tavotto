------------------------- MODULE PreviewStaging -------------------------
(*
 Two processes share one output stem. Writer 1 starts first and can be
 cancelled or exit abruptly. Writer 2 completes normally. A file slot
 represents the SVG, manifest and optional data sidecar of one request.
 A commit moves that slot and changes the pointer under one ledger lock.
 The inline reader can be overtaken after the lock is released.
 A busy file may outlive the old process on Windows. A later successful
 publication for the same stem after all handles close sweeps any retired
 claim. Persistent locks or a machine that never publishes again are out
 of scope. The last sweep abstracts cleanup only, not another edit.
*)
CONSTANTS PrivateFiles, CompareClaim, OwnClear, CheckRead, Reap, RetryLocked, Fence, Finish
VARIABLE s
Writers == {1, 2}
Slot(i) == IF PrivateFiles THEN i ELSE 1
Init ==
    \E busy \in BOOLEAN :
      s = [busy |-> busy, phase |-> <<"drawing", "idle">>, claim |-> 1, latest |-> 1,
         files |-> <<0, 0>>, pending |-> FALSE, swept |-> FALSE,
         disk |-> 0, stale |-> FALSE, mixed |-> FALSE]

StartNext ==
    /\ s.phase[2] = "idle"
    /\ s' = [s EXCEPT !.phase[2] = "drawing", !.claim = 2, !.latest = 2,
                      !.pending = Reap /\ s.busy /\ s.claim = 1,
                      !.files[1] = IF Reap /\ ~s.busy /\ s.claim = 1 THEN 0 ELSE @]

Draw(i) ==
    /\ s.phase[i] = "drawing"
    /\ LET writable == ~Fence \/ s.claim = i \/ s.busy
       IN s' = [s EXCEPT !.files[Slot(i)] = IF writable THEN i ELSE @,
                         !.phase[i] = "staged"]

Clear(i) == IF OwnClear /\ s.claim # i THEN s.claim ELSE 0

Cancel ==
    /\ s.phase[1] \in {"drawing", "staged"}
    /\ s' = [s EXCEPT !.claim = Clear(1), !.files[1] = 0, !.phase[1] = "done"]

Crash ==
    /\ s.phase[1] = "staged"
    /\ s' = [s EXCEPT !.phase[1] = "done"]

Publish(i) ==
    /\ s.phase[i] = "staged"
    /\ LET src == s.files[Slot(i)]
           accept == (~CompareClaim \/ s.claim = i) /\ src # 0
       IN s' = [s EXCEPT !.phase[i] = IF accept THEN "reading" ELSE "done",
                         !.claim = Clear(i), !.files[Slot(i)] = 0,
                         !.disk = IF accept THEN src ELSE @,
                         !.stale = @ \/ (accept /\ s.latest # i)]

Read(i) ==
    /\ s.phase[i] = "reading" /\ Finish
    /\ s' = [s EXCEPT !.phase[i] = "done",
                      !.mixed = @ \/ (~CheckRead /\ s.disk # i)]

Done == s.phase = <<"done", "done">>
Sweep ==
    /\ Done /\ ~s.swept
    /\ s' = [s EXCEPT !.swept = TRUE, !.pending = FALSE,
                      !.files[1] = IF RetryLocked /\ s.pending THEN 0 ELSE @]

Step == Sweep \/ StartNext \/ Cancel \/ Crash \/ (\E i \in Writers : Draw(i) \/ Publish(i) \/ Read(i))
Next == Step \/ (~ENABLED Step /\ UNCHANGED s)
Spec == Init /\ [][Next]_s /\ WF_s(Step)

StillPrivate == s.phase[2] = "staged" => s.files[Slot(2)] = 2
KeepClaim == s.phase[2] \in {"drawing", "staged"} => s.claim = 2
OnlyCurrent == ~s.stale
InlineMatches == ~s.mixed
Clean == Done /\ s.swept => s.files = <<0, 0>> /\ s.claim = 0
Winner == Done => s.disk = 2
Settled == <>(Done /\ s.swept)
=========================================================================
