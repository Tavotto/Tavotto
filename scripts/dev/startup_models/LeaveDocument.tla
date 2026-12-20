-------------------------- MODULE LeaveDocument ---------------------------
EXTENDS Naturals
(*
  One departure to a project, a probed draft or a tutorial template.
  A full local store can still leave a particular disk write in flight.
  The new primary and the recovery copies may have equal timestamps.
  A successful local readback can release a previous recovery. During
  target validation that new copy may move, disappear, or reach disk.
  Final source comparison and installation form one step in this model.
  Disk and visible confirmation eventually answer. No concurrent OS-level writes.
*)
CONSTANTS GuardProject, CheckConflict, CheckReceipt, CheckConsent, CheckEdit,
          CheckLoad, CheckProject, CheckKey, CheckBytes, CheckPriority,
          CheckTemplate, RecheckDisk, LateOwner, AllowOpen, Dispatch,
          GuardHidden, SettleDisplaced, SeparateConsent, ReadBack, RequireBackup,
          CheckOutgoingBytes, AcceptMoved, AcceptReceipt
VARIABLES entry, phase, permission, change, source, opened, touched, copy
vars == <<entry,phase,permission,change,source,opened,touched,copy>>

Init == /\ entry \in {"project","local","recovery","sample"}
        /\ phase = "flush" /\ permission = "none" /\ change = "same"
        /\ source \in IF entry = "sample" THEN {"same","unknown"} ELSE {"same"}
        /\ opened = FALSE /\ touched = FALSE /\ copy = "none"

Flush == /\ phase = "flush"
         /\ permission' \in {"local", "conflict", "pending", "prompt", "hidden", "displaced"}
         /\ copy' \in IF permission' = "local" THEN {"primary","unreadable"} ELSE {"none"}
         /\ phase' = CASE permission' = "pending" -> "disk"
                       [] permission' = "local" -> "readback"
                       [] permission' \in {"prompt","hidden","displaced"} -> "confirm"
                       [] OTHER -> "install"
         /\ touched' = (~LateOwner /\ entry \in {"local","recovery"})
         /\ UNCHANGED <<entry,change,source,opened>>

Read == /\ phase = "readback"
        /\ permission' = IF ReadBack /\ copy = "unreadable" THEN "conflict" ELSE "local"
        /\ phase' = "install"
        /\ UNCHANGED <<entry,change,source,opened,touched,copy>>

Rehome == /\ phase = "install" /\ permission = "local" /\ copy = "primary"
          /\ copy' \in {"recovery","extra","gone","replaced","receipt"}
          /\ UNCHANGED <<entry,phase,permission,change,source,opened,touched>>

Disk == /\ phase = "disk" /\ Dispatch
        /\ permission' \in {"written","different receipt","failed"}
        /\ phase' = "install"
        /\ UNCHANGED <<entry,change,source,opened,touched,copy>>

Confirm == /\ phase = "confirm"
           /\ (permission # "hidden" \/ GuardHidden)
           /\ (permission # "displaced" \/ SettleDisplaced)
           /\ permission' \in CASE permission = "hidden" -> {"cancelled"}
                                  [] permission = "displaced" -> {"other answer"}
                                  [] OTHER -> {"agreed","cancelled"}
           /\ phase' = "install"
           /\ UNCHANGED <<entry,change,source,opened,touched,copy>>

Intervene == /\ phase \in {"disk","confirm","install"} /\ change = "same"
             /\ change' \in {"edit","reopened","round trip"}
             /\ UNCHANGED <<entry,phase,permission,source,opened,touched,copy>>

Replace == /\ phase \in {"disk","confirm","install"} /\ source = "same"
           /\ source' \in CASE entry = "local" -> {"bytes"}
                            [] entry = "recovery" -> {"bytes","key","priority"}
                            [] entry = "sample" -> {"installed","bytes"}
                            [] OTHER -> {}
           /\ UNCHANGED <<entry,phase,permission,change,opened,touched,copy>>

Proven == \/ permission \in {"written","agreed"}
          \/ (permission = "local" /\ copy \in {"primary","recovery","extra","receipt"})
Backup == \/ copy = "primary" \/ ~RequireBackup
          \/ (copy \in {"recovery","extra"} /\ AcceptMoved)
          \/ (copy = "receipt" /\ AcceptReceipt)
          \/ (copy = "replaced" /\ ~CheckOutgoingBytes)
Accept == permission \in {"written","agreed"} \/ (permission = "local" /\ Backup)
          \/ (~GuardProject /\ entry = "project")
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
           /\ UNCHANGED <<entry,permission,change,source,copy>>

Act == Flush \/ Read \/ Rehome \/ Disk \/ Confirm \/ Intervene \/ Replace \/ Install
Next == Act \/ (~ENABLED Act /\ UNCHANGED vars)
Spec == Init /\ [][Next]_vars /\ WF_vars(Act)
LocalVerified == (phase = "install" /\ permission = "local") => copy # "unreadable"
SafeExit == opened => Proven
NoLaterEdit == opened => change = "same"
SelectedSource == opened => source = "same"
NoEarlyEffects == touched => opened
CanOpen == (phase = "done" /\ Proven /\ change = "same" /\ source = "same") => opened
Settles == <>(phase = "done")
=============================================================================
