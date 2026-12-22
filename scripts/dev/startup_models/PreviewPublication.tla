----------------------- MODULE PreviewPublication -----------------------
EXTENDS Naturals
(*
 One preview key, two serialized publication attempts (2 and 3) after an
 initial publication (1). Readers can still hold the first path. Directory
 2 may have been reserved by an interrupted writer (9). No grace expiry,
 no external removals. Each file move and the ledger replace are atomic.
 The first attempt may fail after any move, including just before commit.
 A deferred rollback can interleave with all the steps of the next owner.
*)
CONSTANTS Exclusive, HoldForRollback, RemoveFailed, NeedPair, CheckSequence,
          KeepPublished, Rescan, Limit, Complete, OnlyCleanStart
VARIABLE s
Empty == [owner |-> 0, image |-> 0, manifest |-> 0]
Pair(n) == [owner |-> n, image |-> n, manifest |-> n]
Init ==
    \E m \in (IF OnlyCleanStart THEN {"normal"}
               ELSE {"normal", "orphan", "lost", "inconsistent", "busy"}) :
        s = [mode |-> m, writer |-> 2, phase |-> "read", tries |-> 0,
             seq |-> IF m \in {"lost", "inconsistent"} THEN 0 ELSE 1,
             ptr |-> IF m = "lost" THEN 0 ELSE 1,
             latest |-> IF m = "lost" THEN 0 ELSE 1,
             slot |-> 0, rollback |-> 0,
             files |-> [i \in 1..4 |-> CASE i = 1 -> Pair(1)
                 [] i = 2 /\ m = "orphan" -> Pair(9) [] OTHER -> Empty]]

Read ==
    /\ s.phase = "read"
    /\ s' = [s EXCEPT !.phase = IF CheckSequence /\ s.seq < s.ptr
                                THEN "failed" ELSE "reserve"]
\* On a lost ledger or a collision, scan once for a fresh directory.
Reserve ==
    LET next == s.seq + 1
        scan == Rescan /\ (s.seq = 0 \/ s.tries > 0)
        dir == IF scan /\ s.files[next] # Empty THEN next + 1 ELSE next
        busy == s.mode = "busy" \/ (Exclusive /\ s.files[dir] # Empty)
    IN /\ s.phase = "reserve"
       /\ s' = IF busy
               THEN [s EXCEPT !.tries = @ + 1,
                              !.phase = IF s.tries + 1 >= Limit THEN "failed" ELSE "reserve"]
               ELSE [s EXCEPT !.tries = @ + 1, !.files[dir] = [Empty EXCEPT !.owner = s.writer],
                              !.slot = dir, !.phase = "image"]
Image ==
    /\ s.phase = "image"
    /\ s' = [s EXCEPT !.files[s.slot].image = s.writer,
                     !.phase = IF NeedPair THEN "manifest" ELSE "commit"]
Manifest ==
    /\ s.phase = "manifest"
    /\ s' = [s EXCEPT !.files[s.slot].manifest = s.writer, !.phase = "commit"]
Commit ==
    /\ s.phase = "commit" /\ Complete
    /\ s' = [s EXCEPT !.ptr = s.slot, !.seq = s.slot, !.latest = s.writer,
                     !.phase = "release", !.slot = 0]
Abort ==
    /\ s.writer = 2 /\ s.phase \in {"image", "manifest", "commit"}
    /\ s' = [s EXCEPT !.rollback = s.slot, !.slot = 0,
                     !.ptr = IF KeepPublished THEN @ ELSE 0,
                     !.phase = IF HoldForRollback THEN "rollback" ELSE "release"]
Clean ==
    /\ s.rollback # 0 /\ RemoveFailed
    /\ s' = [s EXCEPT !.files[s.rollback] = Empty, !.rollback = 0,
                     !.phase = IF @ = "rollback" THEN "release" ELSE @]
Release ==
    /\ s.phase \in {"release", "failed"}
    /\ s' = [s EXCEPT !.writer = @ + 1, !.tries = 0,
                     !.phase = IF s.writer = 2 THEN "read" ELSE "done"]

Step == Read \/ Reserve \/ Image \/ Manifest \/ Commit \/ Abort \/ Clean \/ Release
Next == Step \/ (~ENABLED Step /\ UNCHANGED s)
Spec == Init /\ [][Next]_s /\ WF_s(Step)

CompletePair == s.ptr = 0 \/ s.files[s.ptr] = Pair(s.latest)
KeepPrior == s.latest # 0 => s.ptr # 0
ReaderSafe == s.files[1] = Pair(1) /\ (s.mode = "orphan" => s.files[2] = Pair(9))
RefuseInconsistent == s.mode = "inconsistent" => s.phase \in {"read", "failed", "done"}
Bound == s.tries <= 2
Final == s.phase = "done" =>
    IF s.mode \in {"busy","inconsistent"} THEN s.latest = 1 ELSE s.latest = 3
Settled == <>(s.phase = "done" /\ s.rollback = 0)
=========================================================================
