---------------------------- MODULE ProjectStartup ----------------------------
EXTENDS Naturals
\* First project lookup after authentication. Each request names a tab, not
\* the process default. Only the slower member of the two-list join is kept.
\* Up to two explicit switches, including A -> B -> A. Deadlines model finite
\* returns, not wall time. The model assumes an event loop that can run timers.
CONSTANTS PinOwner, FenceEpoch, Deadline, DetachLists, Silent, RetryLimit,
          AskDefaultOnError, CheckReturnedId
VARIABLES view, tab, owner, src, epoch, op, attempts, pending
v == <<view,tab,owner,src,epoch,op,attempts,pending>>
Lists == {"recent","opened"}
Init ==
  /\ view = "blank" /\ tab \in {"A","-"} /\ owner = tab /\ src = tab
  /\ epoch = 0 /\ op = "project" /\ attempts = 1 /\ pending = TRUE

Current == pending /\ epoch = 0 /\ op = "project" /\ op \notin Silent

\* Network error. The counter includes the original GET. Silent-first retry
\* is within the same limit. Expire abstracts the final hard deadline.
Reject ==
  /\ Current
  /\ IF attempts <= RetryLimit
       THEN /\ attempts' = attempts + 1 /\ UNCHANGED <<pending,view>>
       ELSE /\ UNCHANGED attempts /\ pending' = FALSE
            /\ view' = IF src = "-" THEN "picker" ELSE "retry"
  /\ UNCHANGED <<owner,src,epoch,op,tab>>

\* Successful lookup, including the default only when no project was named.
Claim ==
  /\ Current
  /\ \E id \in (IF src = "-" THEN {"-","A","B"} ELSE {src}) :
        /\ owner' = id /\ src' = id /\ op' \in Lists
        /\ view' = IF id # "-" THEN "editor"
                   ELSE IF DetachLists THEN "picker" ELSE "blank"
  /\ UNCHANGED <<epoch,attempts,pending,tab>>

\* HTML or 503 is not evidence that the saved project has gone away.
Unreadable ==
  /\ Current /\ src # "-"
  /\ IF AskDefaultOnError
       THEN /\ src' = "-" /\ owner' = "-" /\ attempts' = 1 /\ UNCHANGED <<pending,view>>
       ELSE /\ pending' = FALSE /\ view' = "retry" /\ UNCHANGED <<src,owner,attempts>>
  /\ UNCHANGED <<epoch,op,tab>>

\* Bad response with another project's id (a fault, never a valid reply).
Misrouted ==
  /\ Current /\ src = "A"
  /\ IF CheckReturnedId
       THEN /\ view' = "retry" /\ UNCHANGED owner
       ELSE /\ view' = "editor" /\ owner' = "B"
  /\ pending' = FALSE /\ UNCHANGED <<src,tab,epoch,attempts,op>>

Switch ==
  /\ pending /\ epoch < 2
  /\ epoch' = epoch+1 /\ owner' = IF epoch = 0 THEN "B" ELSE "A"
  /\ view' = "editor" /\ UNCHANGED <<op,attempts,pending,src,tab>>

\* jsonFetch sees no_project before the store sees the rejected promise.
\* /api/projects itself enumerates open projects and does not require a pj.
Gone ==
  /\ pending /\ op \notin Silent /\ op # "opened" /\ src # "-"
  /\ LET live == (IF PinOwner THEN src ELSE owner) = owner
                  /\ (~FenceEpoch \/ epoch = 0)
     IN /\ IF live THEN /\ owner' = "-" /\ view' = "picker"
              ELSE UNCHANGED <<view,owner>>
  /\ pending' = FALSE /\ UNCHANGED <<epoch,src,tab,attempts,op>>

Complete ==
  /\ pending /\ op \notin Silent /\ (op \in Lists \/ epoch # 0)
  /\ view' = IF epoch = 0 /\ view = "blank" THEN "picker" ELSE view
  /\ pending' = FALSE /\ UNCHANGED <<epoch,owner,src,tab,attempts,op>>

Expire ==
  /\ pending /\ op \in Silent /\ Deadline
  /\ view' = IF view # "blank" THEN view ELSE IF op = "project" THEN "retry" ELSE "picker"
  /\ pending' = FALSE /\ UNCHANGED <<epoch,owner,src,tab,attempts,op>>
Auto == Reject \/ Claim \/ Unreadable \/ Misrouted \/ Gone \/ Complete \/ Expire
Next == Switch \/ Auto \/ (UNCHANGED v /\ ~ENABLED Auto)
Spec == Init /\ [][Next]_v /\ WF_v(Auto)
NoStaleRecovery == epoch = 0 \/ (view = "editor" /\ owner = IF epoch=1 THEN "B" ELSE "A")
Bound == attempts <= RetryLimit+1
NoUnownedEditor == view # "editor" \/ owner # "-"
NoOtherProject == (tab # "-" /\ epoch = 0 /\ view = "editor") => owner = tab
NoBlank == <>(view # "blank")
Settled == <>(~pending)
===============================================================================
