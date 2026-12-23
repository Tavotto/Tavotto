----------------------- MODULE EnvironmentProbe -------------------------
EXTENDS Naturals
(*
  A single interpreter path. Its environment, launch context or selection
  can change twice. The first request has already read revision zero. An
  older probe may still be running when a later request needs that path.
  Only global selection retries here. A project result belongs to the
  record it checked. Conditional deletion and adoption have a separate
  commit point. The screen reads a path and the consent for that path.
  No cross-process configuration writer or timing assumption is modeled.
*)
CONSTANTS CheckAdmission, SeparateFlights, CheckCompletion, ClearVersion,
          CompareRecord, KeepChoice, OneRead, SaveFirst, BoundRetry, Returns
VARIABLE s
Absent == 3
AutoChoice == 4
DefaultChoice == 5

Init ==
    \E kind \in {"global", "project", "first", "status", "default"}:
        s = [kind |-> kind, revision |-> 0, record |-> 0, seen |-> 0,
             pc |-> CASE kind = "status" -> "display"
                      [] kind = "default" -> "save"
                      [] OTHER -> "discover",
             attempts |-> 1, started |-> Absent, shared |-> Absent,
             cache |-> Absent, version |-> Absent, shown |-> Absent,
             consent |-> Absent, saved |-> FALSE, closed |-> FALSE]

Change ==
    /\ s.pc # "done" /\ s.kind # "default" /\ s.revision < 2
    /\ s' = [s EXCEPT !.revision = @ + 1, !.record = s.revision + 1,
                      !.cache = Absent]

Discard ==
    IF s.kind = "global" /\ (s.attempts < 2 \/ ~BoundRetry)
    THEN [s EXCEPT !.pc = "discover", !.seen = s.revision, !.attempts = @ + 1,
                   !.version = IF ClearVersion THEN Absent ELSE @]
    ELSE [s EXCEPT !.pc = "done"]

Admit ==
    /\ s.pc = "discover"
    /\ s' = IF CheckAdmission /\ s.seen # s.revision THEN Discard
            ELSE [s EXCEPT !.pc = "probe", !.started = s.revision,
                           !.shared = IF SeparateFlights \/ s.seen = 0
                                      THEN s.seen ELSE s.seen - 1]

\* A version captured by the calling status request may outlive an attempt.
Measure ==
    /\ s.pc = "probe" /\ Returns
    /\ \E hasVersion \in BOOLEAN:
        s' = [s EXCEPT !.pc = "publish",
                       !.version = IF hasVersion THEN s.shared ELSE @]

Publish ==
    /\ s.pc = "publish"
    /\ IF CheckCompletion /\ s.seen # s.revision THEN s' = Discard
       ELSE CASE s.kind = "global" ->
                    s' = [s EXCEPT !.cache = s.shared, !.pc = "done",
                                   !.shown = IF s.version = Absent THEN s.shared ELSE s.version]
              [] s.kind = "project" ->
                    \E ok \in BOOLEAN:
                       s' = [s EXCEPT !.cache = s.shared,
                                      !.pc = IF ok THEN "done" ELSE "forget"]
              [] OTHER -> s' = [s EXCEPT !.pc = "adopt"]

Write ==
    /\ s.pc \in {"forget", "adopt"}
    /\ LET guarded == IF s.pc = "forget" THEN CompareRecord ELSE KeepChoice
       IN s' = [s EXCEPT !.pc = "done",
                         !.record = IF guarded /\ s.record # s.seen THEN @
                                    ELSE IF s.pc = "forget" THEN Absent ELSE AutoChoice]

Display ==
    /\ s.pc = "display"
    /\ s' = [s EXCEPT !.pc = "done", !.shown = s.seen,
                      !.consent = IF OneRead THEN s.seen ELSE s.record]
Save ==
    /\ s.pc = "save"
    /\ \E ok \in BOOLEAN:
        s' = [s EXCEPT !.pc = "done", !.saved = ok, !.closed = ok \/ ~SaveFirst,
                       !.record = IF ok THEN DefaultChoice ELSE @]

Step == Change \/ Admit \/ Measure \/ Publish \/ Write \/ Display \/ Save
Next == Step \/ (~ENABLED Step /\ UNCHANGED s)
Spec == Init /\ [][Next]_s /\ WF_s(Step)

CurrentAtStart == s.pc = "probe" => s.started = s.seen
NoOldFlight == s.pc = "probe" => s.shared = s.seen
CurrentCache == s.cache = Absent \/ s.cache = s.revision
FreshVersion == s.kind = "global" /\ s.shown # Absent => s.shown = s.cache
PreserveChoice == s.revision > 0 => s.record = s.revision
ConsistentStatus == s.kind = "status" => s.shown = s.consent
KeepSession == s.closed => s.saved
Bounded == s.attempts <= 2
Settled == <>(s.pc = "done")
=========================================================================
