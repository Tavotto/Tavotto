------------------------- MODULE PublishHandshake --------------------------
EXTENDS Naturals
(*
 One shell launch. DesktopHandshake covers HTTP, navigation and child reaping.
 Scoped credentials are presence bits. The log folder is writable except in
 the explicit create failure. File removal and closing the listener can finish.
 "locked" holds the first N renames, including the entire budget when N = 5.
 No assumption about elapsed time, policy prevalence or actual OS scheduling.
*)
CONSTANTS ClearDebug, AppDirectory, Exclusive, Limit, OnlySharing, Reuse,
          StopUnpublished, ReleasePort, Revoke, RemoveTemp, DeferWatch, Finish
VARIABLE s

Init ==
  /\ s = [phase |-> "hello", fault |-> "choose", held |-> 0, identity |-> "none",
          launches |-> 1, temp |-> "none", tries |-> 0, listening |-> FALSE,
          token |-> FALSE, watch |-> FALSE, ready |-> FALSE]
Hello ==
  /\ s.phase = "hello"
  /\ \E reason \in {"normal","debug","parent","temp-dir","occupied","create",
                    "policy","locked"}:
       \E n \in (IF reason = "locked" THEN 1..5 ELSE {0}):
         s' = [s EXCEPT !.phase = "write", !.fault = reason, !.held = n,
               !.identity = IF ~ClearDebug /\ reason \in {"debug","parent"}
                            THEN "inherited" ELSE "stdin",
               !.temp = IF reason = "occupied" THEN "foreign" ELSE "none",
               !.listening = TRUE, !.token = TRUE, !.watch = ~DeferWatch]
Write ==
  /\ s.phase = "write"
  /\ s' = IF s.fault = "create" \/ (s.fault = "temp-dir" /\ ~AppDirectory)
             \/ (s.temp = "foreign" /\ Exclusive)
          THEN [s EXCEPT !.phase = "abort"]
          ELSE [s EXCEPT !.phase = "rename", !.temp = "ours"]
Rename ==
  /\ s.phase = "rename"
  /\ LET k == s.tries + 1
         failed == s.fault = "policy" \/ k <= s.held
         retry == k < Limit /\ (~OnlySharing \/ s.fault # "policy")
     IN s' = IF ~failed
             THEN [s EXCEPT !.phase = "serve", !.tries = k, !.temp = "none",
                            !.watch = TRUE, !.ready = TRUE]
             ELSE IF retry
                  THEN [s EXCEPT !.tries = k,
                         !.launches = IF Reuse THEN @ ELSE @ + 1]
                  ELSE [s EXCEPT !.phase = "abort", !.tries = k]
Abort ==
  /\ s.phase = "abort" /\ Finish
  /\ s' = IF StopUnpublished
          THEN [s EXCEPT !.phase = "exit", !.listening = ~ReleasePort,
                         !.token = ~Revoke,
                         !.temp = IF RemoveTemp /\ @ = "ours" THEN "none" ELSE @]
          ELSE [s EXCEPT !.phase = "serve", !.watch = TRUE]

Step == Hello \/ Write \/ Rename \/ Abort
Next == Step \/ (~ENABLED Step /\ UNCHANGED s)
Spec == Init /\ [][Next]_s /\ WF_s(Step)
OneLaunch == s.launches = 1
OnlyShell == s.identity # "inherited"
ProtectOthers == s.fault = "occupied" => s.temp = "foreign"
Bound == s.tries <= 5
NoPolicyRetry == s.fault = "policy" => s.tries <= 1
NoBlindServer == s.phase = "serve" => s.ready /\ s.watch
NoEarlyShutdown == s.watch => s.phase = "serve"
CleanExit == s.phase = "exit" => ~s.listening /\ ~s.token /\ s.temp # "ours"
CanStart == s.phase = "exit" => s.fault \in {"occupied","create","policy"} \/ s.held = 5
Progress == <>(s.phase \in {"exit","serve"})
==============================================================================
