----------------------- MODULE DocumentExchange -----------------------
EXTENDS Naturals
\* Start after the last successful version check for an existing document.
\* 0 = deleted, 1 = authorized baseline, 2,3 = successive outside edits,
\* 4 = bytes staged by the application. A recovery file is not a PID temp.
CONSTANTS KeepOld, VerifyOld, SafeName, GuardCurrent, KeepLater, CheckLater,
          PreserveMoved, ReportRecovery, CleanKnown, FinishRestore, CheckReceipt
VARIABLES disk, spare, was, writers, owed, phase, mode, verdict, observed
vars == <<disk,spare,was,writers,owed,phase,mode,verdict,observed>>
Init ==
    /\ disk = 1 /\ writers = 0 /\ phase = "publish"
    /\ spare = 0 /\ was = 0 /\ owed = {} /\ observed = 0
    /\ mode \in {"ok", "unreadable", "busy", "moved", "sync"}
    /\ verdict = "none"

\* Outside editors may supersede each other. They never target the private
\* recovery name. Only outside versions displaced by this app are owed.
Outside ==
    /\ phase # "done" /\ writers < 2
    /\ disk' \in {0, writers+2} /\ writers' = writers+1
    /\ owed' = owed \ {disk}
    /\ UNCHANGED <<spare,was,phase,mode,verdict,observed>>

Displace == owed \cup ({disk} \cap {2,3})
Recovery == IF ReportRecovery THEN "recovery" ELSE "failed"
Publish ==
    /\ phase = "publish" /\ was' = disk
    /\ owed' = Displace
    /\ CASE disk = 0 ->
            /\ phase' = "done" /\ verdict' = "missing"
            /\ UNCHANGED <<disk,spare>>
         [] disk # 0 /\ mode = "moved" ->
            \* Windows ERROR_UNABLE_TO_MOVE_REPLACEMENT_2.
            /\ phase' = "done" /\ verdict' = Recovery
            /\ disk' = 0 /\ spare' = IF PreserveMoved THEN disk ELSE 0
         [] OTHER ->
            /\ phase' = "inspect" /\ disk' = 4
            /\ spare' = IF KeepOld THEN disk ELSE 0
            /\ UNCHANGED verdict
    /\ UNCHANGED <<writers,mode,observed>>

Inspect ==
    /\ phase = "inspect"
    /\ CASE mode = "unreadable" ->
            /\ phase' = "done" /\ verdict' = Recovery /\ UNCHANGED spare
         [] mode # "unreadable" /\ (spare = 1 \/ ~VerifyOld) ->
            /\ phase' = "done"
            /\ verdict' = IF mode = "sync" THEN "unconfirmed" ELSE "saved"
            /\ spare' = IF CleanKnown THEN 0 ELSE spare
         [] OTHER ->
            /\ phase' = "guard" /\ UNCHANGED <<verdict,spare>>
    /\ UNCHANGED <<was,writers,owed,mode,disk,observed>>

Guard ==
    /\ phase = "guard" /\ observed' = disk
    /\ IF GuardCurrent /\ disk # 4
          THEN phase' = "done" /\ verdict' = Recovery
          ELSE phase' = "restore" /\ UNCHANGED verdict
    /\ UNCHANGED <<was,writers,owed,mode,disk,spare>>

Restore ==
    /\ phase = "restore" /\ FinishRestore
    /\ IF mode = "busy" \/ disk = 0
          THEN /\ phase' = "done" /\ verdict' = Recovery
               /\ UNCHANGED <<owed,disk,spare>>
          ELSE /\ phase' = "finish" /\ disk' = spare /\ owed' = Displace
               /\ spare' = IF KeepLater THEN disk ELSE 0
               /\ UNCHANGED verdict
    /\ UNCHANGED <<was,writers,mode,observed>>

Finish ==
    /\ phase = "finish" /\ phase' = "done"
    /\ IF CheckLater /\ spare # 4
          THEN verdict' = Recovery /\ UNCHANGED spare
          ELSE /\ verdict' = IF CheckReceipt THEN "conflict" ELSE "saved"
               /\ spare' = IF CleanKnown THEN 0 ELSE spare
    /\ UNCHANGED <<was,writers,owed,mode,disk,observed>>

Crash ==
    /\ phase # "done" /\ phase' = "done" /\ verdict' = "interrupted"
    /\ spare' = IF SafeName THEN spare ELSE 0
    /\ UNCHANGED <<was,writers,owed,mode,disk,observed>>

Advance == Publish \/ Inspect \/ Guard \/ Restore \/ Finish
Step == Outside \/ Advance \/ Crash
Next == Step \/ (~ENABLED Step /\ UNCHANGED vars)
Spec == Init /\ [][Next]_vars /\ WF_vars(Advance)
Preserved == owed \subseteq {disk,spare}
AuthorizedRestore == phase = "restore" => observed = 4
Honest == verdict = "saved" => was = 1
Warn == phase = "done" /\ spare # 0 /\ verdict # "interrupted" => verdict = "recovery"
Clean == verdict \in {"saved","conflict","unconfirmed"} => spare = 0
Normal == phase = "done" /\ writers = 0 /\ mode = "ok" /\ verdict # "interrupted"
          => verdict = "saved" /\ disk = 4
Settles == <>(phase = "done")
==========================================================================
