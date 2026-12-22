--------------------------- MODULE WindowHandoff ---------------------------
EXTENDS Naturals
(*
   One local decision, one possible loss of authority, two queued actions.
   A reopen, a project round trip and a new read-only prompt can all keep
   the same document id. Disk completion is assumed. A peer may stay silent.
   "restore" starts at the ready notification, before the queue microtask.
*)
CONSTANTS CheckAck, CheckProject, CheckLoad, CheckHold, CheckReturn, CheckRetry,
          CheckYield, CheckTarget, CheckHead, CheckTail, CheckQueue, CheckRename,
          KeepTail, Timeout
VARIABLES mode, phase, context, silent, old, result, first, last
vars == <<mode, phase, context, silent, old, result, first, last>>

Init == /\ mode \in {"take","copy","yield","restore"}
        /\ phase = CASE mode = "take" -> "ack"
                     [] mode = "copy" -> "write"
                     [] mode = "yield" -> "flush"
                     [] OTHER -> "start"
        /\ context = "same"
        /\ silent \in IF mode = "take" THEN BOOLEAN ELSE {FALSE}
        /\ old \in IF mode = "yield" THEN {FALSE} ELSE BOOLEAN
        /\ result = "none" /\ first = "none" /\ last = "none"

Current == /\ (CheckProject => context # "project")
           /\ (CheckLoad => context # "reload")
           /\ (CheckHold => context # "prompt")
Same == context = "same"
Change == /\ phase # "done" /\ Same
          /\ context' \in {"project","reload","prompt"}
          /\ UNCHANGED <<mode,phase,silent,old,result,first,last>>

Ack == /\ phase = "ack" /\ (~silent \/ Timeout)
       /\ phase' = IF CheckAck /\ ~Current THEN "done" ELSE "read"
       /\ result' = IF phase' = "read" /\ ~Same THEN "stale read" ELSE "none"
       /\ UNCHANGED <<mode,context,silent,old,first,last>>

Flush == /\ phase = "flush"
         /\ phase' = "done"
         /\ result' = IF Current \/ ~CheckYield
                      THEN IF Same THEN "yielded" ELSE "stale yield"
                      ELSE "ignored"
         /\ UNCHANGED <<mode,context,silent,old,first,last>>

Rename == /\ phase = "write"
          /\ phase' = IF Current \/ ~CheckRename THEN "second" ELSE "done"
          /\ result' = IF phase' = "second" /\ ~Same THEN "stale rename" ELSE "none"
          /\ UNCHANGED <<mode,context,silent,old,first,last>>

Disk == phase \in {"read","write","second"}
Commit == /\ Disk /\ Current
          /\ phase' = "installed"
          /\ result' = IF Same THEN "ready" ELSE "stale install"
          /\ UNCHANGED <<mode,context,silent,old,first,last>>

Return == /\ Disk
          /\ phase' = IF Current /\ mode = "copy" THEN "retry" ELSE "done"
          /\ result' = IF Current \/ ~CheckReturn
                       THEN IF Same THEN "queued" ELSE "stale queue"
                       ELSE "dropped"
          /\ UNCHANGED <<mode,context,silent,old,first,last>>

Retry == /\ phase = "retry" /\ phase' = "done"
         /\ result' = IF Current \/ ~CheckRetry
                      THEN IF Same THEN "retry" ELSE "stale retry"
                      ELSE "dropped"
         /\ UNCHANGED <<mode,context,silent,old,first,last>>

Unlock == /\ phase = "installed"
          /\ phase' = IF Same \/ ~CheckTarget THEN "start" ELSE "done"
          /\ result' = IF phase' = "start" /\ ~Same THEN "stale unlock" ELSE result
          /\ UNCHANGED <<mode,context,silent,old,first,last>>

Run == IF Same THEN "ran" ELSE "wrong destination"
Head == /\ phase = "start" /\ phase' = "tail"
        /\ first' = IF (CheckHead /\ ~Same) \/ (CheckQueue /\ old) THEN "dropped" ELSE Run
        /\ UNCHANGED <<mode,context,silent,old,result,last>>

Tail == /\ phase = "tail" /\ phase' = "done"
        /\ last' = IF ~KeepTail \/ (CheckTail /\ ~Same) THEN "dropped" ELSE Run
        /\ UNCHANGED <<mode,context,silent,old,result,first>>

Act == Change \/ Ack \/ Flush \/ Rename \/ Commit \/ Return \/ Retry \/ Unlock \/ Head \/ Tail
Next == Act \/ (~ENABLED Act /\ UNCHANGED vars)
Spec == Init /\ [][Next]_vars /\ WF_vars(Act)

OwnDecision == result \notin {"stale install","stale read","stale yield","stale rename",
                              "stale queue","stale retry","stale unlock"}
OwnEntry == old => first # "ran"
OwnTarget == "wrong destination" \notin {first,last}
KeepActions == (Same /\ phase = "done" /\ (mode = "restore" \/ result = "ready"))
               => (last = "ran" /\ (first = "ran" \/ old))
Settles == <>(phase = "done")
=============================================================================
