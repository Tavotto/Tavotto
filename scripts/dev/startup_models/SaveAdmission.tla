-------------------------- MODULE SaveAdmission --------------------------
EXTENDS Naturals
\* One suspended command and one newer intent. Switching projects twice
\* returns to the same ID. Reopening may reuse the same document ID.
\* A second conflict can replace the first one on the very same load.
CONSTANTS BindWait, BindLoad, BindEpoch, BindConflict, BindStatus, SplitQueue,
          AllowCurrent, DrainQueue
VARIABLES kind, phase, epoch, doc, newer, queued, work, consumed, sent, eligible, cleared
vars == <<kind,phase,epoch,doc,newer,queued,work,consumed,sent,eligible,cleared>>

Init ==
    /\ kind \in {"confirm","retry","queue","fork","reload"}
    /\ phase = "wait" /\ epoch = 0 /\ doc = "original" /\ newer = FALSE
    /\ queued = FALSE /\ work = FALSE /\ consumed = FALSE /\ sent = FALSE /\ eligible = FALSE /\ cleared = FALSE

\* Keep the user's original request distinct from the mutable queue key.
Original == epoch = 0 /\ doc = "original" /\ ~newer
Matches == (epoch = 0 \/ (~BindEpoch /\ epoch = 2))
           /\ (doc = "original" \/ (~BindLoad /\ doc = "reopened"))
           /\ (~newer \/ ~BindConflict)

Intervene ==
    /\ phase \in {"wait","read"} /\ ~queued
    /\ \/ /\ epoch < 2 /\ epoch' = epoch+1 /\ UNCHANGED <<doc,newer>>
       \/ /\ doc = "original" /\ doc' \in {"other","reopened"} /\ UNCHANGED <<epoch,newer>>
       \/ /\ kind \in {"fork","reload"} /\ ~newer /\ newer' = TRUE /\ UNCHANGED <<epoch,doc>>
    /\ UNCHANGED <<kind,phase,work,queued,consumed,sent,eligible,cleared>>

\* Same file, same document load, but the project was left and reopened.
\* The user explicitly saves again before the suspended task gets its turn.
Enqueue ==
    /\ kind = "queue" /\ phase = "wait" /\ epoch = 2 /\ doc = "original" /\ ~queued
    /\ queued' = TRUE /\ work' = SplitQueue
    /\ UNCHANGED <<kind,phase,epoch,doc,newer,consumed,sent,eligible,cleared>>

Resume ==
    LET act == AllowCurrent /\ (Matches \/ (kind = "confirm" /\ ~BindWait))
    IN /\ phase = "wait"
       /\ sent' = act /\ eligible' = Original
       /\ phase' = IF act /\ kind = "reload" THEN "read" ELSE "drain"
       /\ UNCHANGED <<kind,epoch,doc,newer,queued,work,consumed,cleared>>

\* A read that was legal when dispatched can finish after a new failure.
Reply ==
    /\ phase = "read" /\ phase' = "drain"
    /\ cleared' = (~BindStatus \/ ~newer)
    /\ UNCHANGED <<kind,epoch,doc,newer,queued,work,consumed,sent,eligible>>

Drain ==
    /\ phase = "drain" /\ (~work \/ DrainQueue) /\ phase' = "done"
    /\ consumed' = work
    /\ UNCHANGED <<kind,epoch,doc,newer,queued,work,sent,eligible,cleared>>

Step == Intervene \/ Enqueue \/ Resume \/ Reply \/ Drain
Next == Step \/ (~ENABLED Step /\ UNCHANGED vars)
Spec == Init /\ [][Next]_vars /\ WF_vars(Step)
\* For a reload, sent refers to the GET at dispatch. A later switch is legal.
OnlyRequested == sent => eligible
CurrentWorks == eligible => sent
KeepNewStatus == newer => ~cleared
OwnQueueSlot == queued => work
Settles == <>(phase = "done" /\ (queued => consumed))
==========================================================================
