-------------------------- MODULE EditAttempt ---------------------------
EXTENDS Naturals
(*
  One candidate directory, one process and at most one correction.
  The admission decision starts a launch. The new child can exist before the
  parent has its handle. A stop here means accepted cancellation or a switch
  accepted by Task Core. Exit confirmation and closing the pipes are separate.
  Assume a functioning OS: launches return, termination takes effect, readers
  drain, and the parent runs. No time bound or arbitrary PID reuse is proved.
*)
CONSTANTS CheckRetired, BeforeLaunch, AfterLaunch, HoldBusy, DrainOnError,
          ClosePipes, HonorStop, OnlyOnce, CanReap
VARIABLE s
Init ==
    s = [pc |-> "running", attempt |-> 1, live |-> TRUE, exited |-> FALSE,
         pipes |-> {1}, stopped |-> FALSE, error |-> FALSE, stale |-> FALSE,
         late |-> FALSE, committed |-> FALSE]

Stop ==
    /\ ~s.stopped /\ s.pc \notin {"dispose", "done"}
    /\ s' = [s EXCEPT !.stopped = TRUE,
                      !.stale = ~CheckRetired /\ ~s.live,
                      !.pc = IF s.pc = "running" THEN "waiting" ELSE s.pc]

\* The runner can finish, fail or lose its event consumer.
Finish ==
    /\ s.pc = "running"
    /\ \E reason \in {"complete", "failed", "delivery"}:
         s' = [s EXCEPT !.error = reason # "complete",
                        !.pc = IF reason = "delivery" /\ ~DrainOnError
                               THEN "dispose" ELSE "waiting"]
Reap ==
    /\ s.pc = "waiting" /\ CanReap
    /\ s' = [s EXCEPT !.live = FALSE, !.exited = TRUE, !.pc = "closing"]
Close ==
    /\ s.pc = "closing"
    /\ s' = [s EXCEPT !.pipes = IF ClosePipes THEN @ \ {s.attempt} ELSE @,
                      !.pc = IF s.error THEN "dispose" ELSE "verify"]

Verify ==
    /\ s.pc = "verify"
    /\ \/ s' = [s EXCEPT !.pc = "dispose", !.committed = ~s.stopped \/ ~HonorStop]
       \/ s' = [s EXCEPT !.pc = "dispose"]
       \/ /\ ~s.stopped /\ (s.attempt = 1 \/ ~OnlyOnce)
          /\ s' = [s EXCEPT !.pc = "notice"]
Prepare ==
    /\ s.pc = "notice"
    /\ s' = [s EXCEPT !.pc = IF s.stopped THEN "dispose" ELSE "preparing"]
Admit ==
    /\ s.pc = "preparing"
    /\ s' = IF s.stopped /\ BeforeLaunch THEN [s EXCEPT !.pc = "dispose"]
            ELSE [s EXCEPT !.pc = "launching", !.exited = ~HoldBusy,
                           !.attempt = @ + 1, !.late = s.stopped]
Register ==
    /\ s.pc = "launching"
    /\ \/ s' = [s EXCEPT !.pc = "dispose", !.exited = TRUE]
       \/ s' = [s EXCEPT !.live = TRUE, !.exited = FALSE,
                        !.pipes = @ \cup {s.attempt},
                        !.pc = IF s.stopped /\ AfterLaunch THEN "waiting" ELSE "running"]
Dispose ==
    /\ s.pc = "dispose"
    /\ s' = [s EXCEPT !.pc = "done"]

Step == Stop \/ Finish \/ Reap \/ Close \/ Verify \/ Prepare \/ Admit \/ Register \/ Dispose
Next == Step \/ (~ENABLED Step /\ UNCHANGED s)
Spec == Init /\ [][Next]_s /\ WF_s(Step)

NoStaleSignal == ~s.stale
NoLateLaunch == ~s.late
StopRegistered == s.stopped => s.pc # "running"
RetainBusy == s.stopped /\ s.pc = "launching" => ~s.exited
DrainFirst == s.pc \in {"dispose","done"} => ~s.live /\ s.exited
NoPipes == s.pc \in {"verify","done"} => s.pipes = {}
NoWrite == s.stopped => ~s.committed
Bounded == s.attempt <= 2
Settled == <>(s.pc = "done")
=========================================================================
