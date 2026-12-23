----------------------- MODULE ProjectWriteQueue -----------------------
EXTENDS Naturals
\* A project write is in flight. A newer draft can already be queued or
\* arrive during the acknowledgement. A binding is <<project,file,revision>>.
CONSTANTS CheckProject, CheckFile, CheckRevision, CheckSession, CheckQueued,
          PropagateOwn, PropagateForeign, KeepDirty, ContinueLocal, Dispatch

Original == <<1,1,1>>
Confirmed == <<1,1,2>>
Others == {<<2,1,1>>, <<1,2,1>>, <<1,1,3>>}

VARIABLES phase, view, session, target, dirty, reply, edited, changed,
          applied, eligible, sent, local, saved
vars == <<phase,view,session,target,dirty,reply,edited,changed,
          applied,eligible,sent,local,saved>>

Init ==
    /\ phase = "pending" /\ view = Original /\ session = 1
    /\ target = Original /\ dirty = TRUE
    /\ reply \in {"bound", "legacy", "unconfirmed", "failed"}
    /\ edited \in BOOLEAN /\ changed = FALSE
    /\ applied = FALSE /\ eligible = FALSE /\ sent = FALSE
    /\ local = FALSE /\ saved = FALSE

Matches(a,b) ==
    /\ (~CheckProject \/ a[1] = b[1]) /\ (~CheckFile \/ a[2] = b[2])
    /\ (~CheckRevision \/ a[3] = b[3])

\* Replacement and adoption may preserve two of the three fields. A reload
\* can also preserve all three but replaces the session that owns the UI.
Change ==
    /\ phase \in {"pending","ready"} /\ ~changed
    /\ (\/ (view' \in Others /\ session' = session)
        \/ (view' = view /\ session' = 2))
    /\ changed' = TRUE /\ dirty' = TRUE
    /\ target' = IF PropagateForeign THEN view' ELSE target
    /\ UNCHANGED <<phase,reply,edited,applied,eligible,sent,local,saved>>

Ack ==
    LET authorized == Matches(view,Original) /\ (~CheckSession \/ session = 1)
        update == authorized /\ reply # "failed"
    IN  /\ phase = "pending" /\ phase' = "ready"
        /\ eligible' = (view = Original /\ session = 1)
        /\ applied' = update
        /\ view' = IF update THEN Confirmed ELSE view
        /\ dirty' = IF update THEN KeepDirty /\ edited ELSE dirty
        /\ target' = IF update /\ PropagateOwn THEN Confirmed ELSE target
        /\ UNCHANGED <<session,reply,edited,changed,sent,local,saved>>

\* A local slot can still accept the queued working copy after rebinding.
\* A superseded load is cancelled separately before any PUT.
Send ==
    /\ phase = "ready" /\ Dispatch /\ phase' = "done"
    /\ sent' = (session = 1 /\ (~CheckQueued \/ Matches(target,view)))
    /\ local' = (session = 1 /\ (ContinueLocal \/ sent'))
    /\ saved' = (~dirty /\ applied)
    /\ UNCHANGED <<view,session,target,dirty,reply,edited,changed,applied,eligible>>

Advance == Ack \/ Send
Step == Change \/ Advance
Next == Step \/ (~ENABLED Step /\ UNCHANGED vars)
Spec == Init /\ [][Next]_vars /\ WF_vars(Advance)
OnlyCurrent == applied => eligible
EditsRemain == (edited \/ changed) => dirty
NoRetarget == sent => ~changed
OwnSuccessor == phase = "done" /\ ~changed => sent
IndependentSlot == phase = "done" /\ session = 1 => local
NoFalseSuccess == saved => ~edited /\ ~changed /\ reply # "failed"
Settles == <>(phase = "done")
=========================================================================
