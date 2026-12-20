-------------------------- MODULE LeaveDocument ---------------------------
EXTENDS Naturals
(*
  One departure to a project, a probed draft or a tutorial template.
  A full local store can still leave a particular disk write in flight.
  The new primary and the recovery copies may have equal timestamps.
  Final source comparison and installation form one step in this model.
  Disk and visible confirmation eventually answer. No concurrent OS-level writes.
*)
CONSTANTS GuardProject, CheckConflict, CheckReceipt, CheckConsent, CheckEdit,
          CheckLoad, CheckProject, CheckKey, CheckBytes, CheckPriority,
          CheckTemplate, RecheckDisk, LateOwner, AllowOpen, Dispatch,
          GuardHidden, SettleDisplaced, SeparateConsent
VARIABLES entry, phase, permission, change, source, opened, touched
vars == <<entry,phase,permission,change,source,opened,touched>>

Init == /\ entry \in {"project","local","recovery","sample"}
        /\ phase = "flush" /\ permission = "none" /\ change = "same"
        /\ source \in IF entry = "sample" THEN {"same","unknown"} ELSE {"same"}
        /\ opened = FALSE /\ touched = FALSE

Flush == /\ phase = "flush"
         /\ permission' \in {"local", "conflict", "pending", "prompt", "hidden", "displaced"}
         /\ phase' = CASE permission' = "pending" -> "disk"
                       [] permission' \in {"prompt","hidden","displaced"} -> "confirm"
                       [] OTHER -> "install"
         /\ touched' = (~LateOwner /\ entry \in {"local","recovery"})
         /\ UNCHANGED <<entry,change,source,opened>>

Disk == /\ phase = "disk" /\ Dispatch
        /\ permission' \in {"written","different receipt","failed"}
        /\ phase' = "install"
        /\ UNCHANGED <<entry,change,source,opened,touched>>

Confirm == /\ phase = "confirm"
           /\ (permission # "hidden" \/ GuardHidden)
           /\ (permission # "displaced" \/ SettleDisplaced)
           /\ permission' \in CASE permission = "hidden" -> {"cancelled"}
                                  [] permission = "displaced" -> {"other answer"}
                                  [] OTHER -> {"agreed","cancelled"}
           /\ phase' = "install"
           /\ UNCHANGED <<entry,change,source,opened,touched>>

Intervene == /\ phase \in {"disk","confirm","install"} /\ change = "same"
             /\ change' \in {"edit","reopened","round trip"}
             /\ UNCHANGED <<entry,phase,permission,source,opened,touched>>

Replace == /\ phase \in {"disk","confirm","install"} /\ source = "same"
           /\ source' \in CASE entry = "local" -> {"bytes"}
                            [] entry = "recovery" -> {"bytes","key","priority"}
                            [] entry = "sample" -> {"installed","bytes"}
                            [] OTHER -> {}
           /\ UNCHANGED <<entry,phase,permission,change,opened,touched>>

Proven == permission \in {"local","written","agreed"}
Accept == Proven \/ (~GuardProject /\ entry = "project")
          \/ (~CheckConflict /\ permission = "conflict")
          \/ (~CheckReceipt /\ permission = "different receipt")
          \/ (~CheckConsent /\ permission = "cancelled")
          \/ (~SeparateConsent /\ permission = "other answer")
Current == /\ (CheckEdit => change # "edit")
           /\ (CheckLoad => change # "reopened")
           /\ (CheckProject => change # "round trip")
SourceOK == /\ (CheckKey => source # "key")
            /\ (CheckBytes => source # "bytes")
            /\ (CheckPriority => source # "priority")
            /\ (CheckTemplate => source # "unknown")
            /\ (RecheckDisk => source # "installed")

Install == /\ phase = "install"
           /\ opened' = (Accept /\ Current /\ SourceOK /\ AllowOpen)
           /\ touched' = (touched \/ (opened' /\ entry \in {"local","recovery"}))
           /\ phase' = "done"
           /\ UNCHANGED <<entry,permission,change,source>>

Act == Flush \/ Disk \/ Confirm \/ Intervene \/ Replace \/ Install
Next == Act \/ (~ENABLED Act /\ UNCHANGED vars)
Spec == Init /\ [][Next]_vars /\ WF_vars(Act)
SafeExit == opened => Proven
NoLaterEdit == opened => change = "same"
SelectedSource == opened => source = "same"
NoEarlyEffects == touched => opened
CanOpen == (phase = "done" /\ Proven /\ change = "same" /\ source = "same") => opened
Settles == <>(phase = "done")
=============================================================================
