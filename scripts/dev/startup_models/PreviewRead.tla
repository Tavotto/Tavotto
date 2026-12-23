---------------------------- MODULE PreviewRead ----------------------------
EXTENDS Naturals
\* One stored preview. A replacement is allowed before the first response.
\* Reclaiming the same project also changes its epoch, even if the component
\* hasn't unmounted yet. A completed HTTP error can have a silent body.
CONSTANTS HeaderDeadline, BodyDeadline, StopAtTwo, RetryTransient,
          RespectStatus, CheckSession, CheckAbort, GuardResult, GuardTimer,
          ClearTimer
VARIABLES generation, attempt, phase, changed, timers, retired,
          published, evicted, receipt, violation
vars == <<generation, attempt, phase, changed, timers, retired,
          published, evicted, receipt, violation>>
Id == 3 * generation + attempt
Active == phase # "done"
Init == /\ generation = 0 /\ attempt = 1 /\ phase = "headers"
        /\ timers = {Id} /\ retired = {} /\ changed = FALSE
        /\ published = 0 /\ evicted = FALSE /\ receipt = "none" /\ violation = "none"
Disarm == IF ClearTimer THEN timers \ {Id} ELSE timers

\* Network progress is optional. Choose a silent phase explicitly so that
\* fairness for local cleanup does not imply a response from the network.
Progress ==
    /\ phase' \in CASE phase = "headers" -> {"no-headers", "body", "error"}
                     [] phase = "body" -> {"no-body"}
                     [] phase = "error" -> {"no-error-body"}
                     [] OTHER -> {}
    /\ UNCHANGED <<generation, attempt, changed, timers, retired,
                   published, evicted, receipt, violation>>
KnownFailure == phase \in {"error", "no-error-body"}
Header == phase \in {"headers", "no-headers"}
Timed == IF Header THEN HeaderDeadline ELSE BodyDeadline
Silent == phase \in {"no-headers", "no-body", "no-error-body"}
Current == ~changed \/ ~CheckSession

\* A timeout retires the signal immediately. Transport callbacks may still
\* arrive, even during the retry. A dismissed owner may not retry at all.
Complete(reason) ==
    LET transient == reason \in {"timeout", "disconnect"}
        eligible == ~KnownFailure /\ ~changed /\ attempt = 1
        retry == transient /\ (attempt < (IF StopAtTwo THEN 2 ELSE 3)) /\
                 RetryTransient /\ (~KnownFailure \/ ~RespectStatus) /\ Current
    IN /\ Active
       /\ CASE reason = "timeout" -> Timed
            [] reason = "disconnect" -> ~Silent
            [] reason = "ok" -> phase = "body"
            [] reason = "gone" -> phase = "error"
            [] OTHER -> FALSE
       /\ attempt' = IF retry THEN attempt + 1 ELSE attempt
       /\ phase' = IF retry THEN "headers" ELSE "done"
       /\ timers' = IF retry THEN Disarm \cup {Id + 1} ELSE Disarm
       /\ retired' = IF reason = "timeout" THEN retired \cup {Id} ELSE retired
       /\ published' = IF reason = "ok" /\ Current THEN Id ELSE published
       /\ evicted' = (evicted \/ (reason = "gone" /\ Current))
       /\ receipt' = IF ~changed /\ ~retry THEN reason ELSE "none"
       /\ violation' =
          CASE retry /\ KnownFailure -> "http"
            [] retry /\ changed -> "owner"
            [] ~retry /\ transient /\ eligible -> "lost"
            [] OTHER -> violation
       /\ UNCHANGED <<generation, changed>>

Replace ==
    /\ generation = 0 /\ Active
    /\ generation' = 1 /\ attempt' = 1 /\ phase' = "headers"
    /\ changed' = FALSE /\ timers' = Disarm \cup {4}
    /\ retired' = retired \cup {Id}
    /\ UNCHANGED <<published, evicted, receipt, violation>>
Renew ==
    /\ Active /\ ~changed /\ changed' = TRUE
    /\ UNCHANGED <<generation, attempt, phase, timers, retired,
                   published, evicted, receipt, violation>>
Late(i, gone) ==
    /\ retired' = retired \ {i}
    /\ timers' = IF GuardTimer THEN timers ELSE timers \ {Id}
    /\ published' = IF ~gone /\ ~GuardResult THEN i ELSE published
    /\ evicted' = (evicted \/ (gone /\ ~CheckAbort))
    /\ UNCHANGED <<generation, attempt, phase, changed, receipt, violation>>
Work == Progress \/ (\E r \in {"timeout", "disconnect", "ok", "gone"} : Complete(r))
Step == Work \/ Replace \/ Renew \/ (\E i \in retired, gone \in BOOLEAN : Late(i, gone))
Next == Step \/ (~ENABLED Step /\ UNCHANGED vars)
Spec == Init /\ [][Next]_vars /\ WF_vars(Work)

Budget == attempt <= 2
StopOnHTTP == violation # "http"
CanRetry == violation # "lost"
CurrentSession == violation # "owner" /\ (changed => ~evicted /\ published = 0)
CurrentFrame == published = (IF receipt = "ok" THEN Id ELSE 0)
Recovery == evicted = (receipt = "gone")
Timers == timers = (IF Active THEN {Id} ELSE {})
Settled == <>[](phase = "done")
=============================================================================
