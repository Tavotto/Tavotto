------------------------- MODULE ExportReview -------------------------
EXTENDS Naturals
\* B is viewing A's saved layout. The two projects have the same file
\* name. The user can open the dialog twice, or replace the current view
\* once (including leaving B and returning to B with the same layout id).
\* Each approval covers one pair of metadata and layout reads. An aborted
\* pair may still report completion. Publication here means reopening the
\* export form. The export job itself belongs to the export protocol.
CONSTANTS Consent, CheckIntent, CheckCancel, CheckView, CheckProject, CheckContent,
          CheckIndex, CheckQueue, CheckInstall, ReviewAgain,
          ClearRetired, KeepCurrent, Bounded
VARIABLES n, view, bound, phase, approved, pending, handles, receipt, started
vars == <<n, view, bound, phase, approved, pending, handles, receipt, started>>
Ticket == [choice |-> n, revision |-> bound]
Reply(r, proof) == [request |-> r, evidence |-> proof, checkedAt |-> view, adoptedAt |-> 0,
                    cancelled |-> phase = "withdrawn"]
Init ==
    /\ n = 1 /\ view = 0 /\ bound = 0 /\ phase = "ask"
    /\ approved = {} /\ pending = {} /\ handles = {}
    /\ receipt = Reply(Ticket, "none") /\ started = FALSE

Busy == phase \in {"check","queued","install"}
Dispose == IF ClearRetired THEN {} ELSE handles
Decide(yes) ==
    LET begin == (yes \/ ~Consent) /\ bound = view
    IN /\ phase = "ask"
       /\ approved' = IF yes THEN approved \cup {Ticket} ELSE approved
       /\ phase' = IF begin THEN "check" ELSE "idle"
       /\ pending' = IF begin THEN pending \cup {Ticket} ELSE pending
       /\ handles' = IF begin THEN handles \cup {Ticket} ELSE handles
       /\ UNCHANGED <<n,view,bound,receipt,started>>
Reopen ==
    /\ n = 1 /\ phase \notin {"install","review"}
    /\ n' = 2 /\ bound' = view /\ phase' = "ask" /\ handles' = Dispose
    /\ UNCHANGED <<view,approved,pending,receipt,started>>
\* The user may also cancel after approving, with both reads in flight.
Withdraw ==
    /\ phase = "check" /\ phase' = "withdrawn" /\ handles' = Dispose
    /\ UNCHANGED <<n,view,bound,approved,pending,receipt,started>>
Change ==
    /\ view = 0 /\ phase # "review"
    /\ view' = 1 /\ handles' = Dispose
    /\ UNCHANGED <<n,bound,phase,approved,pending,receipt,started>>

Accept(proof) ==
    CASE proof = "other-project" -> ~CheckProject
      [] proof = "other-content" -> ~CheckContent
      [] proof = "other-owner" -> ~CheckIndex
      [] OTHER -> proof = "verified"
Finish(r,proof) ==
    LET mine == r = Ticket /\ phase = "check"
        accept == mine \/ (r # Ticket /\ ~CheckIntent)
                  \/ (r = Ticket /\ phase = "withdrawn" /\ ~CheckCancel)
        current == accept /\ (r.revision = view \/ ~CheckView)
        admit == current /\ Accept(proof)
    IN /\ Bounded
       /\ pending' = pending \ {r}
       /\ handles' = IF KeepCurrent THEN handles \ {r} ELSE {}
       /\ phase' = IF admit THEN "queued" ELSE IF mine THEN "idle" ELSE phase
       /\ receipt' = IF admit THEN Reply(r,proof) ELSE receipt
       /\ UNCHANGED <<n,view,bound,approved,started>>
\* The switch queue can yield to another edit after a successful read.
Adopt ==
    /\ phase = "queued"
    /\ phase' = IF bound = view \/ ~CheckQueue THEN "install" ELSE "idle"
    /\ receipt' = [receipt EXCEPT !.adoptedAt = view]
    /\ UNCHANGED <<n,view,bound,approved,pending,handles,started>>
Installed(ok) ==
    LET show == (ok /\ view = bound) \/ ~CheckInstall
    IN /\ phase = "install"
       /\ phase' = IF show THEN "review" ELSE "idle"
       /\ started' = (show /\ ~ReviewAgain)
       /\ receipt' = IF ok THEN receipt ELSE [receipt EXCEPT !.evidence = "missing"]
       /\ UNCHANGED <<n,view,bound,approved,pending,handles>>

Work == Adopt \/ (\E ok \in BOOLEAN : Installed(ok)) \/
        (\E r \in pending, p \in {"other-project","other-content","other-owner","verified","timeout"} :
            Finish(r,p))
Step == Work \/ Withdraw \/ Reopen \/ Change \/ (\E yes \in BOOLEAN : Decide(yes))
Next == Step \/ (~ENABLED Step /\ UNCHANGED vars)
Spec == Init /\ [][Next]_vars /\ WF_vars(Work)

Authorized == pending \subseteq approved
Selected == phase \in {"queued","install","review"} => receipt.request = Ticket
Withdrawn == phase = "queued" => ~receipt.cancelled
Checked == phase = "queued" => receipt.evidence = "verified"
CheckAfterRead == phase = "queued" => receipt.checkedAt = bound
CheckAfterQueue == phase = "install" => receipt.adoptedAt = bound
ResourceOwner == handles = IF phase = "check" /\ bound = view THEN {Ticket} ELSE {}
OnScreen == phase = "review" => view = bound /\ receipt.evidence = "verified"
NeedsClick == ~started
Drained == <>[](~Busy /\ pending = {})
=======================================================================
