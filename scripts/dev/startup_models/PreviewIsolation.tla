------------------------ MODULE PreviewIsolation ------------------------
(*
 The failing capture observed generation 1 (or no pointer). One independent
 writer can replace it with generation 2, including between draw and lock.
 A live rebase uses its last successful generation. Ledger reads/writes and
 marker writes can fail. Unknown means the initial ledger read was denied.
 The replacement clears any marker in the commit critical section.
 No out-of-band mutation of the cached files.
*)
CONSTANTS Freeze, Compare, Hold, RequireRead, RequireMarker, Finish
VARIABLE s
Unknown == 3  \* Outside the modeled generations (1, 2) and missing pointer (0).
Init ==
    \E m \in {"ok","missing","busy","denied","full","recovered","blind"} :
        LET old == IF m = "missing" THEN 0 ELSE 1
            seen == IF m \in {"recovered","blind"} THEN Unknown ELSE old
        IN s = [mode |-> m, phase |-> "draw", ptr |-> old, seen |-> seen,
                replaced |-> FALSE, marked |-> FALSE, poisoned |-> FALSE]

Replace ==
    /\ ~s.replaced
    /\ ~(Hold /\ s.phase = "mark")
    /\ s' = [s EXCEPT !.ptr = 2, !.replaced = TRUE, !.marked = FALSE]

Fail ==
    /\ s.phase = "draw"
    /\ s' = [s EXCEPT !.phase = "waiting",
                      !.seen = IF Freeze THEN @ ELSE s.ptr]

CompareAndDrop ==
    /\ s.phase = "waiting"
    /\ s' = CASE s.seen = 0 -> [s EXCEPT !.phase = "done"]
             [] s.seen = Unknown /\ s.mode = "recovered" -> [s EXCEPT !.phase = "done", !.poisoned = TRUE]
             [] s.mode \in {"denied","blind"} ->
                 IF RequireRead THEN [s EXCEPT !.phase = "done", !.poisoned = TRUE]
                 ELSE [s EXCEPT !.phase = "mark"]
             [] OTHER ->
                 IF Compare /\ s.seen # s.ptr THEN [s EXCEPT !.phase = "done"]
                 ELSE IF s.mode \in {"busy","full"} THEN [s EXCEPT !.phase = "mark"]
                 ELSE [s EXCEPT !.phase = "done", !.ptr = 0]

Marker ==
    /\ s.phase = "mark" /\ Finish
    /\ s' = [s EXCEPT !.phase = "done", !.marked = s.mode # "full",
                      !.poisoned = s.mode = "full" /\ RequireMarker]

Step == Fail \/ CompareAndDrop \/ Marker \/ Replace
Next == Step \/ (~ENABLED Step /\ UNCHANGED s)
Spec == Init /\ [][Next]_s /\ WF_s(Step)

KeepNew == s.replaced => s.ptr = 2 /\ ~s.marked
RejectOld == s.phase = "done" /\ ~s.replaced =>
    s.ptr = 0 \/ s.marked \/ s.poisoned
KeepAvailable == s.mode \in {"ok","busy","missing"} => ~s.poisoned
Settled == <>(s.phase = "done")
=========================================================================
