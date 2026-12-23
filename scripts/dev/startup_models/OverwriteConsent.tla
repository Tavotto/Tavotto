------------------------- MODULE OverwriteConsent -------------------------
EXTENDS Naturals
\* A user's overwrite decision belongs to the conflict shown at the prompt.
\* A legacy 409 with no revision needs another read before it can write.
CONSTANTS CheckPrompt, CheckSummary
VARIABLES doc, issue, phase, authorised, target, hasHash, agreed
vars == <<doc,issue,phase,authorised,target,hasHash,agreed>>
Init == /\ doc = "A" /\ issue = 1 /\ phase = "prompt"
        /\ authorised = 0 /\ target = 0 /\ hasHash \in BOOLEAN /\ agreed = FALSE

\* max two changes allow A -> B -> A, or another conflict in the same tab
Replace(d) ==
    /\ phase # "done" /\ issue < 3
    /\ doc' = d /\ issue' = issue+1
    /\ UNCHANGED <<phase,authorised,target,hasHash,agreed>>

Answer(ok) ==
    LET valid == ok /\ doc = "A" /\ (~CheckPrompt \/ issue = 1)
    IN /\ phase = "prompt" /\ agreed' = ok
       /\ authorised' = IF valid THEN issue ELSE 0
       /\ target' = IF valid /\ hasHash THEN issue ELSE 0
       /\ phase' = IF valid /\ ~hasHash THEN "reading" ELSE "done"
       /\ UNCHANGED <<doc,issue,hasHash>>

Finish ==
    /\ phase = "reading"
    /\ target' = IF ~CheckSummary \/ issue = authorised THEN issue ELSE 0
    /\ phase' = "done"
    /\ UNCHANGED <<doc,issue,authorised,hasHash,agreed>>

Step == Finish \/ (\E d \in {"A","B"} : Replace(d)) \/ (\E ok \in BOOLEAN : Answer(ok))
Next == Step \/ (~ENABLED Step /\ UNCHANGED vars)
Spec == Init /\ [][Next]_vars /\ WF_vars(Step)
OnlyShownConflict == authorised \in {0,1}
NoOtherTarget == target = 0 \/ target = authorised
ConsentHonoured == phase = "done" /\ issue = 1 => target = (IF agreed THEN 1 ELSE 0)
Settles == <>(phase = "done")
===========================================================================
