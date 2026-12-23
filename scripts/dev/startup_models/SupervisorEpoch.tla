--------------------------- MODULE SupervisorEpoch ---------------------------
\* Two render handles share one supervisor process that can exit and be replaced.
\* A handle keeps the session id issued by an earlier process.
EXTENDS Naturals, FiniteSets
CONSTANTS Crashes, Tag, OwnPending, FailOld, Reopen, Draws, Closes
VARIABLE s

Handles == {"A","B"}
Epochs == 1..(Crashes + 1)
None == <<0,0>>
\* The process part of an id: its identity, only its (reusable) PID, or nothing.
TagOf(e) == CASE Tag = "process" -> e
              [] Tag = "pid" -> 1 + (e % 2)
              [] OTHER -> 1

Init == s = [
  epoch |-> 1, alive |-> TRUE, seq |-> 0,
  hello |-> "pending",
  reader |-> [e \in Epochs |-> IF e = 1 THEN "reading" ELSE "unborn"],
  sessions |-> {},                       \* [id, owner] in the current process
  held |-> [h \in Handles |-> None],     \* what each handle believes it owns
  call |-> [h \in Handles |-> "idle"],
  to |-> [h \in Handles |-> 0],          \* process that was sent the request
  fresh |-> [h \in Handles |-> FALSE],   \* drawn since the last exit
  closed |-> [h \in Handles |-> FALSE],
  foreignDraw |-> FALSE, foreignClose |-> FALSE, falseDeath |-> FALSE]

Ready == s.alive /\ s.hello = "ok"
Found(id) == {x \in s.sessions : x.id = id}

HelloReply ==
  /\ s.alive /\ s.hello = "pending"
  /\ s' = [s EXCEPT !.hello = "ok"]
Open(h) ==
  /\ Ready /\ s.held[h] = None /\ s.call[h] = "idle" /\ ~s.fresh[h]
  /\ LET id == <<TagOf(s.epoch), s.seq + 1>> IN
     s' = [s EXCEPT !.seq = @ + 1, !.held[h] = id,
                    !.sessions = @ \cup {[id |-> id, owner |-> h]}]
\* Register before writing. The pipe belongs to the process seen at that time.
Send(h) ==
  /\ Draws /\ Ready /\ s.held[h] # None /\ s.call[h] = "idle" /\ ~s.fresh[h]
  /\ s' = [s EXCEPT !.call[h] = "sent", !.to[h] = s.epoch]
Serve(h) ==
  /\ s.alive /\ s.call[h] = "sent" /\ s.to[h] = s.epoch
  /\ LET hit == Found(s.held[h]) IN
     IF hit # {}
     THEN s' = [s EXCEPT !.call[h] = "idle", !.fresh[h] = TRUE,
                         !.foreignDraw = @ \/ \E x \in hit: x.owner # h]
     ELSE s' = [s EXCEPT !.call[h] = IF Reopen THEN "idle" ELSE "refused",
                         !.held[h] = IF Reopen THEN None ELSE @]
\* The client discards a failed handle and later acquires a new one.
Discard(h) ==
  /\ s.call[h] = "failed"
  /\ s' = [s EXCEPT !.call[h] = "idle", !.held[h] = None]
\* Cancellation or eviction may also use an id from an earlier process.
Close(h) ==
  /\ Closes /\ Ready /\ ~s.closed[h] /\ s.held[h] # None
  /\ s.call[h] \in {"idle","failed"}
  /\ LET hit == Found(s.held[h]) IN
     s' = [s EXCEPT !.closed[h] = TRUE, !.held[h] = None, !.call[h] = "idle",
                    !.sessions = @ \ hit,
                    !.foreignClose = @ \/ \E x \in hit: x.owner # h]
Exit ==
  /\ s.alive /\ s.epoch <= Crashes
  /\ s' = [s EXCEPT !.alive = FALSE, !.sessions = {},
                    !.reader[s.epoch] = "eof",
                    !.fresh = [h \in Handles |-> FALSE]]
\* Does not wait for the previous reader. This is the race under test.
Restart ==
  /\ ~s.alive /\ s.hello # "pending"
  /\ s' = [s EXCEPT !.epoch = @ + 1, !.alive = TRUE, !.seq = 0,
                    !.hello = "pending", !.reader[s.epoch + 1] = "reading"]
Hits(e, target) == FailOld /\ (~OwnPending \/ target = e)
ReaderEnds(e) ==
  /\ s.reader[e] = "eof"
  /\ LET hello == s.hello = "pending" /\ Hits(e, s.epoch)
         calls == {h \in Handles : s.call[h] = "sent" /\ Hits(e, s.to[h])} IN
     s' = [s EXCEPT !.reader[e] = "done",
                    !.hello = IF hello THEN "failed" ELSE @,
                    !.call = [h \in Handles |-> IF h \in calls THEN "failed" ELSE s.call[h]],
                    !.falseDeath = @ \/ (s.alive /\
                       (hello \/ \E h \in calls: s.to[h] = s.epoch))]

Step == HelloReply \/ Restart \/ (\E e \in Epochs: ReaderEnds(e))
        \/ (\E h \in Handles: Open(h) \/ Send(h) \/ Serve(h) \/ Discard(h))
Optional == Exit \/ \E h \in Handles: Close(h)
Next == Step \/ Optional \/ (~ENABLED (Step \/ Optional) /\ UNCHANGED s)
Spec == Init /\ [][Next]_s /\ WF_s(Step)

OwnFigure == ~s.foreignDraw
OwnClose == ~s.foreignClose
LiveProcess == ~s.falseDeath
\* A session present in this process is known to its owner under that id only.
DistinctIds == \A x, y \in s.sessions: x.id = y.id => x = y
\* Rejecting every request would satisfy the safety checks. It must not pass.
Recovers == Draws => \A h \in Handles: <>[](s.fresh[h])
Answered == \A h \in Handles: s.call[h] = "sent" ~> s.call[h] # "sent"
=============================================================================
