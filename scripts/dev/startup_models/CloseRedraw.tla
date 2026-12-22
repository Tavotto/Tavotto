--------------------------- MODULE CloseRedraw -----------------------------
EXTENDS Naturals
(*
  One save-and-close request for a document with unsaved input. One eligible
  trial may finish on either side of the first save. The user can still edit,
  start a transaction, reopen the same id or switch projects and come back.
  A save call returns an outcome (including a skipped write). The trial need
  not return. Fairness is for internal work, never for a user's next action.
*)
CONSTANTS FlushInput, CheckWrite, CheckSecond, WaitTrial, SaveRepair,
          CheckEdit, CheckTxn, CheckLoad, CheckProject, CheckAfter,
          BoundAttempts, Detach, Deadline, StayOnTimeout, KeepSuccess
VARIABLES phase, entry, context, trial, primary, second, attempts, listening, answer
vars == <<phase, entry, context, trial, primary, second, attempts, listening, answer>>

Init == /\ phase = "ask" /\ entry \in {"field", "document"}
        /\ context = "same"
        /\ trial \in {"none", "active", "stalled"}
        /\ primary = "none" /\ second = "none" /\ attempts = 0
        /\ listening = FALSE /\ answer = "none"

Waiting == trial \in {"active", "stalled"}
Same == context = "same"
Current == /\ (CheckEdit => context # "edit")
           /\ (CheckTxn => context # "transaction")
           /\ (CheckLoad => context # "reload")
           /\ (CheckProject => context # "project")

Ask == /\ phase = "ask"
       /\ IF entry = "field" /\ ~FlushInput
          THEN /\ phase' = "done" /\ attempts' = 0 /\ answer' = "close"
          ELSE /\ phase' = "first" /\ attempts' = 1 /\ answer' = "none"
       /\ UNCHANGED <<entry, context, trial, primary, second, listening>>

Change == /\ phase \in {"first", "wait", "second"} /\ Same
          /\ context' \in {"edit", "transaction", "reload", "project"}
          /\ UNCHANGED <<phase, entry, trial, primary, second, attempts, listening, answer>>

Trial == /\ phase \in {"first", "wait"} /\ trial = "active"
         /\ trial' \in IF Same THEN {"applied", "kept"} ELSE {"kept"}
         /\ UNCHANGED <<phase, entry, context, primary, second, attempts, listening, answer>>

Finish(outcome) == /\ phase' = "done" /\ answer' = outcome
                   /\ listening' = (listening /\ ~Detach)
                   /\ attempts' = attempts

Proceed == IF ~Current THEN Finish("stay")
           ELSE IF trial = "applied" /\ SaveRepair
           THEN /\ phase' = "second" /\ attempts' = 2
                /\ listening' = (listening /\ ~Detach) /\ answer' = "none"
           ELSE Finish(IF KeepSuccess THEN "close" ELSE "stay")

First == /\ phase = "first"
         /\ primary' \in {"ok", "skipped", "error"}
         /\ IF primary' = "error" \/ (primary' = "skipped" /\ CheckWrite) \/ ~Current
            THEN Finish("stay")
            ELSE IF Waiting /\ WaitTrial
                 THEN /\ phase' = "wait" /\ listening' = TRUE
                      /\ UNCHANGED <<answer, attempts>>
                 ELSE Proceed
         /\ UNCHANGED <<entry, context, trial, second>>

Resume == /\ phase = "wait" /\ (~Waiting \/ ~Current) /\ Proceed
          /\ UNCHANGED <<entry, context, trial, primary, second>>

Expire == /\ phase = "wait" /\ Waiting /\ Deadline
          /\ trial' = "timeout" /\ Finish(IF StayOnTimeout THEN "stay" ELSE "close")
          /\ UNCHANGED <<entry, context, primary, second>>

Second == /\ phase = "second"
          /\ second' \in {"ok", "skipped", "error"}
          /\ IF second' # "ok" /\ ~BoundAttempts /\ attempts < 3
             THEN /\ attempts' = attempts + 1 /\ UNCHANGED <<phase, listening, answer>>
             ELSE Finish(IF (Current \/ ~CheckAfter) /\ (second' = "ok" \/ ~CheckSecond)
                         THEN "close" ELSE "stay")
          /\ UNCHANGED <<entry, context, trial, primary>>

Progress == Ask \/ Trial \/ First \/ Resume \/ Expire \/ Second
Next == Change \/ Progress \/ (~ENABLED Progress /\ UNCHANGED vars)
Spec == Init /\ [][Next]_vars /\ WF_vars(Progress)

InputHandled == phase # "ask" => attempts >= 1
OwnDocument == answer = "close" => Same
Bound == attempts <= 2
BaseWritten == answer = "close" => primary = "ok"
TrialSettled == answer = "close" => (~Waiting /\ trial # "timeout")
RepairWritten == (answer = "close" /\ trial = "applied") => second = "ok"
Released == listening => phase = "wait"
NormalClose == (phase = "done" /\ Same /\ primary = "ok" /\ trial \in {"none", "kept"})
               => answer = "close"
Settles == <>(phase = "done")
=============================================================================
