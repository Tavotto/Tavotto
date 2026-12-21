---------------------------- MODULE SaveOwnership ----------------------------
EXTENDS Naturals
\* Two writes for one document. A newer local copy may appear before the
\* first reply. A different document has one independent queued write.
\* A revision is a byte identity. 0 is absent, 1 and 2 are external versions,
\* 3 and 4 are the results of the two writes. Disk compare-and-swap is atomic.
CONSTANTS AdoptProbe, StopConflict, CheckLoad, BindQueue, BindReply, CompareCopy, KeepOthers
VARIABLES conflictOwner, reloadedVersion, disk, opened, known, base, op, phase, revision, queued, local, other, violation
vars == <<conflictOwner, reloadedVersion, disk, opened, known, base, op, phase, revision, queued, local, other, violation>>
Unknown == 5
\* known is the first load's actual ancestry, independent of what the writer
\* sends. base holds the two loads' mutable write preconditions.
Init ==
    /\ conflictOwner = 0 /\ reloadedVersion = Unknown /\ disk \in {0,1} /\ opened = "original"
    /\ known \in {Unknown,disk}
    /\ base = <<known,Unknown>>
    /\ op = 1 /\ phase = "wait" /\ revision = Unknown
    /\ queued = FALSE /\ local = 1 /\ other = "waiting" /\ violation = "none"

Edit ==
    /\ op = 1 /\ phase # "done" /\ ~queued
    /\ queued' = TRUE /\ local' = 2
    /\ UNCHANGED <<conflictOwner,reloadedVersion,disk,opened,known,base,op,phase,revision,other,violation>>

\* The external document may change before the tab is opened again. An old
\* response may still be in flight after a successful compare-and-swap.
Reopen(v) ==
    /\ opened # "reloaded" /\ phase # "done"
    /\ opened' = "reloaded" /\ disk' = v /\ base' = [base EXCEPT ![2] = v]
    /\ reloadedVersion' = v /\ conflictOwner' = 0
    /\ UNCHANGED <<known,op,phase,revision,queued,local,other,violation>>
Away ==
    /\ opened = "original" /\ phase # "done" /\ opened' = "away"
    /\ UNCHANGED <<conflictOwner,reloadedVersion,disk,known,base,op,phase,revision,queued,local,other,violation>>

Dispatch ==
    LET owner == IF BindQueue \/ opened # "reloaded" THEN 1 ELSE 2
        b == base[owner]
        unseen == b = Unknown /\ disk # 0
        r == IF b = Unknown THEN disk ELSE b
    IN /\ phase = "wait" /\ revision' = r
       /\ phase' = IF unseen THEN "blocked" ELSE "put"
       /\ base' = IF unseen /\ ~AdoptProbe THEN base ELSE [base EXCEPT ![owner] = r]
       /\ UNCHANGED <<conflictOwner,reloadedVersion,opened,disk,op,known,queued,local,other,violation>>

Put ==
    /\ phase = "put"
    /\ phase' = IF revision = disk THEN "reply" ELSE "blocked"
    /\ disk' = IF revision = disk THEN op+2 ELSE disk
    /\ violation' = IF revision = disk /\ disk # 0 /\ disk # known
                    THEN "overwrite" ELSE violation
    /\ known' = IF revision = disk THEN op+2 ELSE known
    /\ UNCHANGED <<conflictOwner,reloadedVersion,opened,base,op,revision,queued,local,other>>

Complete ==
    LET success == phase = "reply"
        again == queued /\ (success \/ (~StopConflict /\ opened # "original"))
        owner == IF BindReply \/ opened # "reloaded" THEN 1 ELSE 2
    IN /\ phase \in {"blocked","reply"}
       /\ base' = IF success THEN [base EXCEPT ![owner] = op+2] ELSE base
       /\ local' = IF success /\ (local = op \/ ~CompareCopy) THEN 0 ELSE local
       /\ conflictOwner' = IF ~success /\ opened # "away" /\
                         (opened = "original" \/ ~CheckLoad) THEN 1 ELSE conflictOwner
       /\ other' = IF ~success /\ ~KeepOthers THEN "lost" ELSE other
       /\ phase' = IF again THEN "wait" ELSE "done"
       /\ op' = IF again THEN 2 ELSE op
       /\ queued' = FALSE
       /\ UNCHANGED <<reloadedVersion,opened,disk,known,revision,violation>>
Drain ==
    /\ phase = "done" /\ other = "waiting" /\ other' = "saved"
    /\ UNCHANGED <<conflictOwner,reloadedVersion,disk,opened,known,base,op,phase,revision,queued,local,violation>>

Step == Edit \/ Away \/ Reopen(2) \/ Reopen(disk) \/ Dispatch \/ Put \/ Complete \/ Drain
Next == Step \/ (~ENABLED Step /\ UNCHANGED vars)
Spec == Init /\ [][Next]_vars /\ WF_vars(Step)
ProbeNotPermission == known = Unknown => base[1] \in {Unknown,0}
StopSameBase == op = 2 => known \in {3,4}
NoSilentOverwrite == violation = "none"
NoLateReceipt == opened = "reloaded" => base[2] = reloadedVersion
KeepNewCopy == (op = 2 /\ known # 4) => local = 2
NewLoadCanSave == opened = "reloaded" => conflictOwner = 0
OthersDrain == <>(phase = "done" /\ other = "saved")
=============================================================================
