------------------------ MODULE RecentSelection ------------------------
EXTENDS Naturals
\* One pending "Open recent". A later click invalidates this intent even
\* if it ultimately fails, with no corresponding document load.
CONSTANTS CheckIntent, CheckEpoch, CheckLoad, CheckConsent, AdoptEarly, CheckStatus, AlwaysInstall
VARIABLES phase, newer, replaced, epoch, doc, outcome, issue, adopted, reported, approved
vars == <<phase,newer,replaced,epoch,doc,outcome,issue,adopted,reported,approved>>

Init == /\ phase = "foreign"
        /\ newer = FALSE /\ replaced = FALSE /\ epoch = 0
        /\ doc = "original" /\ outcome = "pending" /\ issue = FALSE
        /\ adopted = FALSE /\ reported = FALSE /\ approved = FALSE

\* Two project changes include A -> B -> A. Epoch 2 has the initial ID.
Current == ~newer /\ ~replaced /\ epoch = 0
Guard == (~CheckIntent \/ ~newer) /\ (~CheckLoad \/ ~replaced)
         /\ (epoch = 0 \/ (~CheckEpoch /\ epoch = 2))

Intervene ==
    /\ phase # "done"
    /\ \/ /\ ~newer /\ newer' = TRUE /\ UNCHANGED <<replaced,epoch,doc>>
       \/ /\ ~replaced /\ replaced' = TRUE /\ doc' = "other"
          /\ UNCHANGED <<newer,epoch>>
       \/ /\ epoch < 2 /\ epoch' = epoch + 1 /\ UNCHANGED <<newer,replaced,doc>>
    /\ UNCHANGED <<phase,outcome,issue,adopted,reported,approved>>

Foreign(agree) ==
    /\ phase = "foreign"
    /\ phase' = IF agree /\ Guard THEN "read" ELSE "done"
    /\ issue' = (agree /\ Guard /\ ~Current)
    /\ UNCHANGED <<newer,replaced,epoch,doc,outcome,adopted,reported,approved>>

\* A rejected read may update the index (404) or offer a retry. A successful
\* read must not promote a recovery copy or queue a PUT before consent.
Read(found) ==
    /\ phase = "read"
    /\ phase' = IF Guard /\ found THEN "confirm" ELSE "done"
    /\ adopted' = (found /\ AdoptEarly)
    /\ reported' = (Guard /\ ~found)
    /\ issue' = (issue \/ (reported' /\ ~Current))
    /\ UNCHANGED <<newer,replaced,epoch,doc,outcome,approved>>

Consent(agree) ==
    LET install == agree /\ AlwaysInstall /\ (~CheckConsent \/ Guard)
    IN /\ phase = "confirm"
       /\ phase' = IF install THEN "binding" ELSE "done"
       /\ approved' = (agree /\ Current)
       /\ doc' = IF install THEN "chosen" ELSE doc
       /\ outcome' = IF install THEN "installed" ELSE "abandoned"
       /\ adopted' = (adopted \/ install)
       /\ issue' = (issue \/ (install /\ ~Current))
       /\ UNCHANGED <<newer,replaced,epoch,reported>>

Binding ==
    /\ phase = "binding"
    /\ phase' = "done"
    /\ reported' = (~CheckStatus \/ Guard)
    /\ issue' = (issue \/ (reported' /\ ~Current))
    /\ UNCHANGED <<newer,replaced,epoch,doc,outcome,adopted,approved>>

Step == Intervene \/ Binding \/
        (\E b \in BOOLEAN : Foreign(b) \/ Read(b) \/ Consent(b))
Next == Step \/ (phase = "done" /\ UNCHANGED vars)
Spec == Init /\ [][Next]_vars /\ WF_vars(Step)
OnlyCurrentEffects == ~issue
NoEarlyAdoption == adopted = (outcome = "installed")
OpenIfApproved == approved => outcome = "installed"
KeepLaterView == replaced => doc = "other"
Feedback == phase = "done" /\ outcome = "installed" /\ Current => reported
Settles == <>(phase = "done")
===========================================================================
