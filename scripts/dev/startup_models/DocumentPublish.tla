------------------------ MODULE DocumentPublish ------------------------
EXTENDS Naturals
\* Byte identities. 0 means absent, 1 is the original file, 2 and 3 are
\* successive external versions, 4 is the application's new document.
\* The user confirms the summary of 'shown'. The lock serializes app writers.
CONSTANTS BindSummary, RecheckStage, RecheckBusy, ExclusiveCreate, FailClosed,
          ReceiptFromBuffer, Limit, CleanTemp, NoReplay, Retry, SplitReplace
VARIABLES shown, mode, phase, disk, outside, token, attempts, temp, replaced, reply
vars == <<shown,mode,phase,disk,outside,token,attempts,temp,replaced,reply>>
None == 5
Init ==
    /\ shown \in {0,1} /\ disk = shown /\ outside = 0
    /\ mode \in IF shown = 0 THEN {"ok","sync"} ELSE {"ok","brief","held","unreadable","sync"}
    /\ phase = "summary" /\ token = None /\ attempts = 0
    /\ temp = FALSE /\ replaced = None /\ reply = None

\* New files can race even at publication. For an existing file the ordinary
\* run assumes the final check and rename are indivisible to other writers.
\* SplitReplace exposes the actual boundary with a non-cooperating editor.
External ==
    /\ phase # "done" /\ outside < 2
    /\ phase # "publish" \/ shown = 0 \/ SplitReplace
    /\ outside' = outside + 1 /\ disk' = outside + 2
    /\ UNCHANGED <<shown,mode,phase,token,attempts,temp,replaced,reply>>

Summary ==
    /\ phase = "summary" /\ token' = IF BindSummary THEN shown ELSE disk
    /\ phase' = "admit"
    /\ UNCHANGED <<shown,mode,disk,outside,attempts,temp,replaced,reply>>
Admit ==
    /\ phase = "admit" /\ phase' = IF token = disk THEN "prepare" ELSE "done"
    /\ UNCHANGED <<shown,mode,disk,outside,token,attempts,temp,replaced,reply>>
Prepare ==
    /\ phase = "prepare" /\ temp' = TRUE /\ phase' = "check"
    /\ UNCHANGED <<shown,mode,disk,outside,token,attempts,replaced,reply>>
Verify ==
    LET required == IF attempts = 0 THEN RecheckStage ELSE RecheckBusy
        refuse == shown # 0 /\ ((required /\ disk # token) \/ (FailClosed /\ mode = "unreadable"))
    IN /\ phase = "check"
       /\ phase' = IF refuse THEN "done" ELSE "publish"
       /\ temp' = (~refuse \/ ~CleanTemp)
       /\ UNCHANGED <<shown,mode,disk,outside,token,attempts,replaced,reply>>

Publish ==
    LET busy == mode = "held" \/ (mode = "brief" /\ attempts < 2)
        collision == shown = 0 /\ ExclusiveCreate /\ disk # 0
        ok == ~busy /\ ~collision
    IN /\ phase = "publish"
       /\ attempts' = attempts + 1
       /\ temp' = (~ok /\ ~CleanTemp)
       /\ replaced' = IF ok THEN disk ELSE replaced
       /\ disk' = IF ok THEN 4 ELSE disk
       /\ phase' = IF ok THEN "respond" ELSE
                     IF busy /\ attempts + 1 < Limit THEN "backoff" ELSE "done"
       /\ UNCHANGED <<shown,mode,outside,token,reply>>

Wake ==
    /\ phase = "backoff" /\ Retry
    /\ phase' = "prepare"
    /\ UNCHANGED <<shown,mode,disk,outside,token,attempts,temp,replaced,reply>>
Respond ==
    /\ phase = "respond"
    /\ reply' = IF mode = "sync" THEN None ELSE IF ReceiptFromBuffer THEN 4 ELSE disk
    /\ phase' = IF mode = "sync" /\ ~NoReplay THEN "prepare" ELSE "done"
    /\ UNCHANGED <<shown,mode,disk,outside,token,attempts,temp,replaced>>

Step == External \/ Summary \/ Admit \/ Prepare \/ Verify \/ Publish \/ Wake \/ Respond
Next == Step \/ (~ENABLED Step /\ UNCHANGED vars)
Spec == Init /\ [][Next]_vars /\ WF_vars(Step)
SummaryMatches == token \in {None,shown}
OnlyObserved == replaced \in {None,shown}
UnreadableSafe == mode = "unreadable" => replaced = None
OwnReceipt == reply \in {None,4}
Bound == attempts <= 5
Clean == temp => phase \in {"check","publish"}
OnceVisible == replaced # None => phase \in {"respond","done"}
NormalWorks == phase = "done" /\ outside = 0 =>
    /\ (mode \in {"ok","brief"} => reply = 4 /\ disk = 4)
    /\ (mode = "brief" => attempts = 3)
    /\ (mode = "held" => attempts = 5 /\ disk = shown /\ reply = None)
    /\ (mode = "sync" => reply = None /\ disk = 4)
Settles == <>(phase = "done")
==========================================================================
