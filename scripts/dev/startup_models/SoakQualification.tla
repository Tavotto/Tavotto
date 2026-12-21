------------------------ MODULE SoakQualification ------------------------
EXTENDS Naturals, Sequences

\* A saves revision 2. B must retain revision 1. A missing PDF/SVG or
\* an unpaired autosave reads as 0. Only the parent observes shutdown.
CONSTANTS ReadSave, ReadSwitch, ReadIdle, ReadLast, ReadExit, Both,
          CheckView, NeedExit, MatchRun, BindReceipt, Replay, Compare,
          AllowClean, Deadline

VARIABLES step, disk, view, observed, records, damaged, phase,
          code, claimed, raw, summary
vars == <<step, disk, view, observed, records, damaged, phase,
          code, claimed, raw, summary>>

Expected == <<2, 1>>
Active(i) == IF i \in {2, 3} THEN 2 ELSE 1
Read(i) == <<ReadSave, ReadSwitch, ReadIdle, ReadLast, ReadExit>>[i]
Init ==
    /\ step = 1 /\ disk = Expected /\ view = 2
    /\ observed = <<>> /\ records = <<>> /\ damaged = FALSE
    /\ phase = "run" /\ code = "running" /\ claimed = FALSE
    /\ raw = "current" /\ summary = "current"

\* At most one late write, missing file or stale view. It can be repaired
\* before a subsequent read. Earlier failures must remain in the record.
Change ==
    /\ phase = "run" /\ ~damaged
    /\ \/ /\ disk' \in {<<1, 1>>, <<0, 1>>, <<2, 0>>, <<2, 2>>}
          /\ UNCHANGED view
       \/ /\ step < 5 /\ view' = 0 /\ UNCHANGED disk
    /\ damaged' = TRUE
    /\ UNCHANGED <<step, observed, records, phase, code, claimed, raw, summary>>

Observe ==
    /\ phase = "run"
    /\ LET pos == Active(step)
           pair == IF Both \/ step = 5 THEN disk = Expected
                   ELSE disk[pos] = Expected[pos]
           shown == step = 5 \/ view = Expected[pos]
       IN /\ observed' = Append(observed, disk = Expected /\ shown)
          /\ records' = Append(records, (~Read(step) \/ pair) /\ (~CheckView \/ shown))
    /\ disk' \in {disk, Expected}
    /\ view' = Expected[Active(step + 1)]
    /\ step' = step + 1
    /\ phase' = IF step = 5 THEN "write" ELSE "run"
    /\ UNCHANGED <<damaged, code, claimed, raw, summary>>

Complete(s) == Len(s) = 5 /\ \A i \in 1..5 : s[i]
Write ==
    /\ phase = "write"
    /\ claimed' = Complete(records)
    /\ phase' = "wait"
    /\ UNCHANGED <<step, disk, view, observed, records, damaged, code, raw, summary>>

\* Publication of the summary precedes the exit marker. A process can
\* fail between these writes. The reader may receive a previous bundle,
\* a relabelled retry, a shorter record with a recomputed digest, or a
\* plausible but changed metric. The raw receipt identifies its attempt.
Handoff ==
    /\ phase = "wait"
    /\ \/ /\ code' = "ok" /\ claimed
       \/ code' = "failed"
       \/ code' = "lost"
    /\ phase' = "verify"
    /\ UNCHANGED <<step, disk, view, observed, records, damaged, claimed, raw, summary>>

Replace ==
    /\ phase \in {"wait", "verify"}
    /\ raw = "current" /\ summary = "current"
    /\ \/ /\ raw' = "old" /\ summary' \in {"old", "current"}
       \/ /\ raw' \in {"missing", "short"} /\ UNCHANGED summary
       \/ /\ summary' = "changed" /\ UNCHANGED raw
    /\ UNCHANGED <<step, disk, view, observed, records, damaged, phase, code, claimed>>

Ready == code # "lost" \/ Deadline
Eligible ==
    /\ claimed /\ AllowClean
    /\ ~NeedExit \/ code = "ok"
    /\ ~MatchRun \/ summary # "old"
    /\ ~BindReceipt \/ raw # "old" \/ summary = "old"
    /\ ~Replay \/ raw \notin {"missing", "short"}
    /\ ~Compare \/ summary # "changed"
Finish ==
    /\ phase = "verify" /\ Ready
    /\ phase' = IF Eligible THEN "pass" ELSE "reject"
    /\ UNCHANGED <<step, disk, view, observed, records, damaged, code, claimed, raw, summary>>

Done == phase \in {"pass", "reject"}
Step == Change \/ Observe \/ Write \/ Handoff \/ Replace \/ Finish
Next == Step \/ ((Done \/ (phase = "verify" /\ ~Ready)) /\ UNCHANGED vars)
Spec == Init /\ [][Next]_vars /\ WF_vars(Step)

AllSamples == phase = "pass" => Complete(observed)
Exited == phase = "pass" => code = "ok"
ThisRun == phase = "pass" => raw = "current" /\ summary = "current"
Useful == (Done /\ Complete(observed) /\ code = "ok" /\
           raw = "current" /\ summary = "current") => phase = "pass"
Settles == <>Done
=========================================================================
