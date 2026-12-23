---------------------------- MODULE SavedInputs -----------------------------
EXTENDS Naturals
(*
  One attempt to close or replace a document while its disk write drains.
  A successful write can attach a PDF snapshot and a chart source, each to
  a new immutable object. An independent edit can happen before, between or
  after those two attachments. The editor has already validated every source
  it attaches. An attachment need not come from the write being awaited.
*)
CONSTANTS Carry, Chain, FromCurrent, OnlyReceipts, ComparingBoth,
          CheckOwner, NeedWrite, Decide
Parts == {"active", "canvases"}
VARIABLE s
Init ==
  s = [body |-> [p \in Parts |-> 0], input |-> [p \in Parts |-> 0],
       attached |-> 0, change |-> "none", owner |-> "same",
       write |-> "pending", result |-> "pending"]

Open == s.result = "pending"
Attach ==
  /\ Open /\ s.attached < 2
  /\ \E p \in Parts:
       LET old == s.body[p]
           token == IF ~Carry \/ (~Chain /\ old > 0) THEN old + 1
                    ELSE IF FromCurrent THEN s.input[p] ELSE 0
       IN s' = [s EXCEPT !.body[p] = old + 1, !.input[p] = token,
                         !.attached = @ + 1]
Change ==
  /\ Open /\ s.change = "none"
  /\ \E p \in Parts, event \in {"edit", "derived", "invalidate"}:
       s' = [s EXCEPT !.change = event, !.body[p] = @ + 1,
                      !.input[p] = IF OnlyReceipts \/ event = "edit"
                                    THEN s.body[p] + 1 ELSE @]
Switch ==
  /\ Open /\ s.owner = "same"
  /\ \E next \in {"reload","project","transaction"}: s' = [s EXCEPT !.owner = next]
Write ==
  /\ Open /\ s.write = "pending"
  /\ \E reply \in {"ok","failed","skipped"}: s' = [s EXCEPT !.write = reply]
Matches ==
  /\ s.input["active"] = 0 /\ (ComparingBoth => s.input["canvases"] = 0)
  /\ (CheckOwner => s.owner = "same") /\ (NeedWrite => s.write = "ok")
Finish ==
  /\ Open /\ s.write # "pending" /\ Decide
  /\ s' = [s EXCEPT !.result = IF Matches THEN "leave" ELSE "stay"]
Step == Attach \/ Change \/ Switch \/ Write \/ Finish
Next == Step \/ (~ENABLED Step /\ UNCHANGED s)
Spec == Init /\ [][Next]_s /\ WF_s(Step)

NoOtherInput == s.result = "leave" => s.change = "none"
SameSession == s.result = "leave" => s.owner = "same"
Proof == s.result = "leave" => s.write = "ok"
CanLeave == (~Open /\ s.change = "none" /\ s.owner = "same" /\ s.write = "ok")
            => s.result = "leave"
Settles == <>(~Open)
=============================================================================
