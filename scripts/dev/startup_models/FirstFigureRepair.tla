-------------------------- MODULE FirstFigureRepair --------------------------
EXTENDS Naturals
(*
  One explicit edit entry, Type 3 original. The first preview already has
  priority. Its one native size correction, if needed, precedes the trial.
  The user can edit, change project, stop/resume or close the panel before
  the trial commits. Stop/resume and invalidation can preserve doc identity.
*)
CONSTANTS TrackSizeEarly, CancelEarly, CheckDocument, CheckGlyphs
VARIABLES facts, preview, owner, size, step, permit, replaced, sizeAccepted, outcome
vars == <<facts, preview, owner, size, step, permit, replaced, sizeAccepted, outcome>>
Init == /\ facts = "pending" /\ preview = "pending"
        /\ owner = "same" /\ size = "initial" /\ step = "waiting"
        /\ permit = TRUE /\ replaced = FALSE /\ sizeAccepted = FALSE /\ outcome = "none"

Font == /\ facts = "pending"
        /\ facts' \in {"type3", "normal", "timeout"}
        /\ UNCHANGED <<preview,owner,size,step,permit,replaced,sizeAccepted,outcome>>

Preview == /\ preview = "pending"
           /\ preview' \in {"ok", "failed"}
           /\ size' \in IF preview' = "ok" THEN {"initial","fit"} ELSE {"initial"}
           /\ sizeAccepted' = (size' = "fit" /\ (TrackSizeEarly \/ facts = "type3"))
           /\ UNCHANGED <<facts,owner,step,permit,replaced,outcome>>

Interrupt == /\ owner = "same" /\ step # "done"
             /\ owner' \in {"new edit", "switch", "stopped", "pruned", "stale"}
             /\ permit' = ~(owner' \in {"switch","stopped","pruned","stale"}
                              /\ (CancelEarly \/ facts # "pending" \/ owner' = "switch"))
             /\ UNCHANGED <<facts,preview,size,step,replaced,sizeAccepted,outcome>>

Eligible == permit /\ (~CheckDocument \/ (owner # "new edit" /\
                             (size = "initial" \/ sizeAccepted)))

Dispatch == /\ step = "waiting" /\ facts # "pending" /\ preview # "pending"
            /\ step' = IF Eligible /\ facts = "type3" /\ preview = "ok"
                       THEN "sent" ELSE "done"
            /\ UNCHANGED <<facts,preview,owner,size,permit,replaced,sizeAccepted,outcome>>

Reply(result) ==
    /\ step = "sent" /\ step' = "done"
    /\ outcome' = result
    /\ replaced' = (Eligible /\ result # "failure" /\ (~CheckGlyphs \/ result = "ok"))
    /\ UNCHANGED <<facts,preview,owner,size,permit,sizeAccepted>>

Act == Font \/ Preview \/ Interrupt \/ Dispatch \/
       (\E result \in {"ok","failure","missing"} : Reply(result))
Next == Act \/ (~ENABLED Act /\ UNCHANGED vars)
Spec == Init /\ [][Next]_vars /\ WF_vars(Act)
NoOrphanWrites == replaced => owner \notin {"pruned","stopped","stale","switch"}
CompleteGlyphs == replaced => outcome = "ok"
NoLostEdit == replaced => owner # "new edit"
FirstFit == (step = "done" /\ facts = "type3" /\ preview = "ok" /\ owner = "same")
            => outcome # "none"
Settles == <>(step = "done")
=============================================================================
