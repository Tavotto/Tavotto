------------------------------ MODULE WriteBack ------------------------------
\* One write-back replaces two files, with an editor that ignores our lock.
\* Contents: 1 is the original the user saw, 2.. are external versions, 9 is ours.
\* 0 is an identity that could not be read.
EXTENDS Naturals
CONSTANTS Edits, RefuseUnknown, SealFirst, BackupFirst, Recheck, Rollback,
          CheckRestore, FailClosed, OwnIdentity, SplitReplace, SplitRestore
VARIABLE s

T == 1..2
Ours == 9
Init == \E seal \in 0..2, backup \in 0..2, lock \in 0..2, restore \in BOOLEAN, blind \in BOOLEAN :
  s = [
    \* Faults of this run: which file fails at which step (0 = none).
    seal |-> seal, backup |-> backup, lock |-> lock, restore |-> restore, blind |-> blind,
    pc |-> "check", i |-> 1,
    disk |-> [t \in T |-> 1], bak |-> [t \in T |-> 0],
    published |-> [t \in T |-> 0], receipt |-> [t \in T |-> 0],
    done |-> {}, reported |-> {}, result |-> "none", outside |-> 0, lost |-> FALSE]

External(t) ==
  /\ s.pc # "done" /\ s.outside < Edits
  /\ s.pc = "swap" => SplitReplace
  /\ s.pc = "restore" => SplitRestore
  /\ s' = [s EXCEPT !.outside = @ + 1, !.disk[t] = s.outside + 2]

Check ==
  /\ s.pc = "check"
  /\ s' = IF \E t \in T : s.disk[t] # 1 THEN [s EXCEPT !.pc = "done", !.result = "failed"]
          ELSE [s EXCEPT !.pc = "seal"]
Seal ==
  /\ s.pc = "seal"
  /\ s' = IF s.seal # 0 /\ RefuseUnknown THEN [s EXCEPT !.pc = "done", !.result = "failed"]
          ELSE [s EXCEPT !.pc = "backup"]
Backup ==
  /\ s.pc = "backup"
  /\ s' = IF s.backup = s.i THEN [s EXCEPT !.pc = "done", !.result = "failed"]
          ELSE IF BackupFirst /\ s.i = 1
          THEN [s EXCEPT !.bak[1] = s.disk[1], !.i = 2]
          ELSE [s EXCEPT !.bak[s.i] = s.disk[s.i], !.pc = "recheck",
                         !.i = IF BackupFirst THEN 1 ELSE @]
Undo == IF Rollback /\ s.done # {} THEN "compare" ELSE "failed"
RecheckSources ==
  /\ s.pc = "recheck"
  /\ s' = [s EXCEPT !.pc = IF Recheck /\ \E t \in s.i..2 : s.disk[t] # 1 THEN Undo ELSE "swap"]
Swap ==
  LET known == IF s.seal = s.i THEN 0 ELSE Ours
  IN /\ s.pc = "swap"
     /\ s' = IF s.lock = s.i THEN [s EXCEPT !.pc = Undo]
             ELSE [s EXCEPT !.lost = @ \/ s.disk[s.i] # 1, !.disk[s.i] = Ours,
                            !.published[s.i] = known, !.done = @ \cup {s.i},
                            !.pc = IF SealFirst THEN "next" ELSE "measure"]
\* The old order: read the path again after the replace and call that ours.
Measure ==
  /\ s.pc = "measure"
  /\ s' = [s EXCEPT !.published[s.i] = s.disk[s.i], !.pc = "next"]
Advance ==
  /\ s.pc = "next"
  /\ s' = IF s.i = 2 THEN [s EXCEPT !.pc = "respond"]
          ELSE [s EXCEPT !.i = 2, !.pc = IF BackupFirst THEN "recheck" ELSE "backup"]

\* Restore a replaced file only while it is known to still hold our version.
Left == s.done \ s.reported
Pick == CHOOSE t \in Left : \A u \in Left : t <= u
Compare ==
  /\ s.pc = "compare"
  /\ s' = IF Left = {} THEN [s EXCEPT !.pc = "failed"]
          ELSE LET now == IF s.blind THEN 0 ELSE s.disk[Pick]
                   same == now = s.published[Pick] /\ (FailClosed => now # 0)
               IN IF same \/ ~CheckRestore THEN [s EXCEPT !.pc = "restore"]
                  ELSE [s EXCEPT !.reported = @ \cup {Pick}]
Restore ==
  /\ s.pc = "restore"
  /\ s' = IF s.restore THEN [s EXCEPT !.reported = @ \cup {Pick}, !.pc = "compare"]
          ELSE [s EXCEPT !.lost = @ \/ s.disk[Pick] # Ours, !.disk[Pick] = s.bak[Pick],
                         !.done = @ \ {Pick}, !.pc = "compare"]
Fail == s.pc = "failed" /\ s' = [s EXCEPT !.pc = "done", !.result = "failed"]
Respond ==
  /\ s.pc = "respond"
  /\ s' = [s EXCEPT !.receipt = IF OwnIdentity THEN s.published ELSE s.disk,
                    !.result = "ok", !.pc = "done"]

Step == \/ Check \/ Seal \/ Backup \/ RecheckSources \/ Swap \/ Measure \/ Advance
        \/ Compare \/ Restore \/ Fail \/ Respond
Next == Step \/ (\E t \in T : External(t)) \/ (s.pc = "done" /\ UNCHANGED s)
Spec == Init /\ [][Next]_s /\ WF_s(Step)

ExternalKept == ~s.lost
OriginalKept == \A t \in s.done : s.bak[t] = 1
\* A failure may leave our version behind only in files it names.
HonestFailure == s.result = "failed" => \A t \in T : s.disk[t] = Ours => t \in s.reported
OwnReceipt == s.result = "ok" => \A t \in T : s.receipt[t] = Ours
Normal ==
  /\ (s.pc = "done" /\ s.outside = 0 /\ s.seal = 0 /\ s.backup = 0 /\ s.lock = 0) =>
       (s.result = "ok" /\ \A t \in T : s.disk[t] = Ours)
  /\ (s.result = "failed" /\ s.outside = 0 /\ ~s.restore /\ ~s.blind) =>
       \A t \in T : s.disk[t] = 1
Settles == <>(s.pc = "done")
==============================================================================
