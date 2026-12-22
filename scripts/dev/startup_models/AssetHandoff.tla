---------------------------- MODULE AssetHandoff ----------------------------
EXTENDS Naturals
(*
  One "Run" action, an optional A -> B -> A, and a script that can produce an
  image, fail, or produce a different image. An old scan can arrive after a
  second scan. The disk already contains a PDF of the same name. The timeout
  and second read represent only the first, read-only connection attempt.
  The script has its own result. The model does not execute user code.
*)
CONSTANTS EpochGuard, CheckRun, CheckRead, FenceFailure, UseArtifact,
          Deadline, RetryLimit, Silent
VARIABLES phase, generation, issued, result, old, scan, latest, attempts, shown
vars == <<phase, generation, issued, result, old, scan, latest, attempts, shown>>
Init == /\ phase = "button" /\ generation = 0 /\ issued = 0
        /\ result = "unknown" /\ old = TRUE /\ scan = "none" /\ latest = "none"
        /\ attempts = 0 /\ shown = "none"

Same == generation = 0
Eligible == IF EpochGuard THEN Same ELSE generation # 1
Healthy == result \in {"png","runtime"}
Switch == /\ phase # "done" /\ generation < 2
          /\ generation' = generation + 1
          /\ UNCHANGED <<phase,issued,result,old,scan,latest,attempts,shown>>

Click == /\ phase = "button"
         /\ phase' = IF Eligible THEN "running" ELSE "done"
         /\ issued' = IF Eligible THEN generation + 1 ELSE 0
         /\ UNCHANGED <<generation,result,old,scan,latest,attempts,shown>>

Finish == /\ phase = "running"
          /\ result' \in {"png","runtime","failed","other","cancelled"}
          /\ phase' = IF Eligible /\ (~CheckRun \/ result' \in {"png","runtime"})
                      THEN "waiting" ELSE "done"
          /\ attempts' = IF phase' = "waiting" THEN 1 ELSE 0
          /\ UNCHANGED <<generation,issued,old,scan,latest,shown>>

(* An older, successful response may finish before or after the newer scan. *)
Late == /\ phase \in {"waiting","ready"} /\ old
        /\ old' = FALSE
        /\ scan' = IF latest = "none" \/ (latest = "error" /\ ~FenceFailure)
                   THEN "old" ELSE scan
        /\ UNCHANGED <<phase,generation,issued,result,latest,attempts,shown>>

Respond == /\ phase = "waiting" /\ ~Silent
           /\ latest' \in {"fresh","error"} /\ scan' = latest'
           /\ phase' = "ready"
           /\ UNCHANGED <<generation,issued,result,old,attempts,shown>>

Timeout == /\ phase = "waiting" /\ Deadline
           /\ IF Eligible /\ attempts < RetryLimit
                 THEN /\ attempts' = attempts + 1
                      /\ UNCHANGED <<phase,latest,scan>>
                 ELSE /\ phase' = "ready" /\ latest' = "error" /\ scan' = latest'
                      /\ UNCHANGED attempts
           /\ UNCHANGED <<generation,issued,result,old,shown>>

(* "pdf" is the older same-stem document, even when the run wrote a PNG. *)
Commit == /\ phase = "ready"
          /\ shown' = IF ~Eligible \/ (CheckRead /\ scan = "error") THEN "none"
                      ELSE IF scan # "fresh" \/ ~Healthy THEN "pdf"
                      ELSE IF result = "runtime" \/ UseArtifact THEN result ELSE "pdf"
          /\ phase' = "done"
          /\ UNCHANGED <<generation,issued,result,old,scan,latest,attempts>>

Act == Switch \/ Click \/ Finish \/ Late \/ Respond \/ Timeout \/ Commit
Next == Act \/ (~ENABLED Act /\ UNCHANGED vars)
Spec == Init /\ [][Next]_vars /\ WF_vars(Act)
OwnedAction == issued \in {0,1}
BoundReads == attempts <= 2
NoStaleScan == latest # "none" => scan = latest
ValidRun == shown # "none" => Healthy
ValidRead == shown # "none" => latest = "fresh"
RightArtifact == shown # "none" => shown = result
CurrentProject == shown # "none" => Same
Opens == (phase = "done" /\ Same /\ Healthy /\ latest = "fresh") => shown = result
Settles == <>(phase = "done")
=============================================================================
