-------------------------- MODULE FirstFigureRepair --------------------------
EXTENDS Naturals
(*
  One explicit edit entry. The first preview has priority. Its one native
  size correction, if needed, precedes the trial. One press on the same
  panel can straddle font lookup or a reply. The pointer may never return.
  Stop/resume and invalidation can preserve document identity.
*)
CONSTANTS TrackSizeEarly, CancelEarly, CheckDocument, CheckGlyphs,
          WaitForTap, KeepReply, RememberGesture, RecheckHeld, Deadline, FreeQueue
VARIABLES facts, preview, owner, size, step, permit, replaced, sizeAccepted,
          outcome, pointer, busy
vars == <<facts, preview, owner, size, step, permit, replaced, sizeAccepted,
          outcome, pointer, busy>>
Init == /\ facts = "pending" /\ preview = "pending"
        /\ owner = "same" /\ size = "initial" /\ step = "waiting"
        /\ permit = TRUE /\ replaced = FALSE /\ sizeAccepted = FALSE /\ outcome = "none"
        /\ pointer = "idle" /\ busy = FALSE

Font == /\ facts = "pending"
        /\ facts' \in {"type3", "normal", "timeout"}
        /\ UNCHANGED <<preview,owner,size,step,permit,replaced,sizeAccepted,outcome,pointer,busy>>

Preview == /\ preview = "pending"
           /\ preview' \in {"ok", "failed"}
           /\ size' \in IF preview' = "ok" THEN {"initial","fit"} ELSE {"initial"}
           /\ sizeAccepted' = (size' = "fit" /\ (TrackSizeEarly \/ facts = "type3"))
           /\ UNCHANGED <<facts,owner,step,permit,replaced,outcome,pointer,busy>>

Interrupt == /\ owner = "same" /\ step # "done"
             /\ owner' \in {"new edit", "switch", "stopped", "pruned", "stale"}
             /\ permit' = ~(owner' \in {"switch","stopped","pruned","stale"}
                              /\ (CancelEarly \/ facts # "pending" \/ owner' = "switch")
                              /\ (RecheckHeld \/ step # "held" \/ owner' = "switch"))
             /\ UNCHANGED <<facts,preview,size,step,replaced,sizeAccepted,outcome,pointer,busy>>

Down == pointer \in {"down","lost"}
Press == /\ preview = "ok" /\ step \in {"waiting","sent"} /\ pointer = "idle"
         /\ pointer' \in {"down","lost"}
         /\ UNCHANGED <<facts,preview,owner,size,step,permit,replaced,sizeAccepted,outcome,busy>>

ResolvePointer == /\ Down /\ step # "done"
                  /\ \/ (pointer = "down" /\ pointer' \in {"tap","drag","cancel"})
                     \/ (Deadline /\ (step = "held" \/ (step = "waiting" /\ facts # "pending"))
                         /\ pointer' = "expired")
                  /\ UNCHANGED <<facts,preview,owner,size,step,permit,replaced,sizeAccepted,outcome,busy>>

Eligible == /\ permit /\ (~CheckDocument \/ (owner # "new edit" /\
                                  (size = "initial" \/ sizeAccepted)))
            /\ pointer # "expired"
            /\ (~RememberGesture \/ pointer \notin {"drag","cancel"})

Dispatch == /\ step = "waiting" /\ facts # "pending" /\ preview # "pending"
            /\ ~Down
            /\ step' = IF Eligible /\ facts = "type3" /\ preview = "ok"
                       THEN "sent" ELSE "done"
            /\ busy' = (step' = "sent")
            /\ UNCHANGED <<facts,preview,owner,size,permit,replaced,sizeAccepted,outcome,pointer>>

Valid(result) == Eligible /\ result # "failure" /\ (~CheckGlyphs \/ result = "ok")
Reply(result) ==
    /\ step = "sent"
    /\ step' = IF Down /\ WaitForTap /\ KeepReply THEN "held" ELSE "done"
    /\ busy' = (step' = "held" /\ ~FreeQueue)
    /\ outcome' = result
    /\ replaced' = (Valid(result) /\ (~Down \/ ~WaitForTap))
    /\ UNCHANGED <<facts,preview,owner,size,permit,sizeAccepted,pointer>>

Resume == /\ step = "held" /\ ~Down
          /\ step' = "done" /\ busy' = FALSE /\ replaced' = Valid(outcome)
          /\ UNCHANGED <<facts,preview,owner,size,permit,sizeAccepted,outcome,pointer>>

Act == Font \/ Preview \/ Interrupt \/ Press \/ ResolvePointer \/ Dispatch \/
       (\E result \in {"ok","failure","missing"} : Reply(result)) \/ Resume
Next == Act \/ (~ENABLED Act /\ UNCHANGED vars)
Spec == Init /\ [][Next]_vars /\ WF_vars(Act)
NoOrphanWrites == replaced => owner \notin {"pruned","stopped","stale","switch"}
CompleteGlyphs == replaced => outcome = "ok"
NoLostEdit == replaced => owner # "new edit"
NoPressWrite == replaced => ~Down
RespectGesture == replaced => pointer \notin {"drag","cancel","expired"}
QueueFree == busy => step = "sent"
Expected == step = "done" /\ facts = "type3" /\ preview = "ok" /\ owner = "same"
            /\ pointer \notin {"drag","cancel","expired"}
FirstFit == Expected => outcome # "none"
KeepGood == Expected /\ outcome = "ok" => replaced
Settles == <>(step = "done")
=============================================================================
