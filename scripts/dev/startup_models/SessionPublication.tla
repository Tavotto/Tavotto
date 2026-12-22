------------------------ MODULE SessionPublication -------------------------
EXTENDS Naturals
(*
  One loopback port, two successive owners, two possible file names.
  1 and 2 identify independent session values, including two in the same PID.
  The first listener has closed; the old process can still be draining.
  Read/check and unlink are separate actions. The OS can refuse publication.
  Assumes cooperating processes, readable metadata, accurate PID liveness,
  a functioning directory lock, atomic rename and eventual file removal.
*)
CONSTANTS HoldCleanup, RespectLock, RequireValue, DropOpposite, CheckAlive,
          KeepLive, Staged, DropTemp, CanFinish
VARIABLE s
Modes == {"desktop", "browser"}
Init ==
  /\ \E old, new \in Modes, alive, same, success \in BOOLEAN:
       /\ (same => alive)
       /\ s = [old |-> old, new |-> new, alive |-> alive, same |-> same,
               file |-> [m \in Modes |-> IF m = old THEN 1 ELSE 0],
               cleanup |-> IF alive THEN "read" ELSE "done",
               approved |-> FALSE, publish |-> "stage", success |-> success,
               temp |-> FALSE, swept |-> FALSE, found |-> "waiting"]
Read ==
  /\ s.cleanup = "read"
  /\ s' = [s EXCEPT !.cleanup = "unlink",
                    !.approved = s.file[s.old] = 1
                              \/ (~RequireValue /\ s.same /\ s.file[s.old] = 2)]
Unlink ==
  /\ s.cleanup = "unlink"
  /\ s' = [s EXCEPT !.cleanup = "done", !.file[s.old] = IF s.approved THEN 0 ELSE @]
Stage ==
  /\ s.publish = "stage"
  /\ s' = [s EXCEPT !.publish = "ready", !.temp = TRUE,
                    !.file[s.new] = IF Staged THEN @ ELSE 3]
Available == ~(HoldCleanup /\ RespectLock /\ s.cleanup = "unlink")
\* The new mode can retire the previous mode only after successful publication.
Commit ==
  /\ s.publish = "ready" /\ Available /\ CanFinish
  /\ s' = [s EXCEPT !.publish = IF s.success THEN "done" ELSE "failed",
                    !.temp = ~s.success /\ ~DropTemp,
                    !.file = [m \in Modes |->
                       CASE ~s.success -> s.file[m]
                         [] m = s.new -> 2
                         [] DropOpposite -> 0
                         [] OTHER -> s.file[m]]]
\* A third instance can prune a long-lived record while publishing on another port.
Sweep ==
  /\ ~s.swept /\ Available
  /\ s' = [s EXCEPT !.swept = TRUE,
                    !.file = [m \in Modes |->
                       IF ~KeepLive \/ (s.file[m] = 1 /\ ~s.alive) THEN 0 ELSE s.file[m]]]
Observe ==
  /\ s.found = "waiting"
  /\ s' = [s EXCEPT !.found = IF s.file["desktop"] = 1 /\ (~CheckAlive \/ s.alive)
                               THEN "old" ELSE "other"]
Step == Read \/ Unlink \/ Stage \/ Commit \/ Sweep \/ Observe
Next == Step \/ (~ENABLED Step /\ UNCHANGED s)
Spec == Init /\ [][Next]_s /\ WF_s(Step)

Atomic == \A m \in Modes: s.file[m] # 3
NewStays == s.publish = "done" => s.file[s.new] = 2
OnlyCurrent == s.publish = "done" /\ s.old # s.new => s.file[s.old] = 0
BeforeReplace == s.publish # "done" /\ s.alive /\ s.cleanup # "done" => s.file[s.old] = 1
NoDeadStatus == s.found = "old" => s.alive
NoTemp == s.publish \in {"failed","done"} => ~s.temp
Settled == <>(s.cleanup = "done" /\ s.publish \in {"done","failed"})
=============================================================================
