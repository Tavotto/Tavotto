---------------------- MODULE EnvironmentSelection ---------------------
EXTENDS Naturals
(*
 Two choices arrive in order at one engine. Probe, persist and reply
 order can differ. The server model treats probe failure, refusal to
 save and busy as unsuccessful writes. An interpreter may be replaced
 before the final check or between check and storing its identity.

 On the page both requests have started. A succeeded; B may have
 succeeded or failed. The older reply can arrive on either side of B's
 reply. A successful corrective read returns the persisted selection.
 Cross-project prompts and replies use the project's epoch. An old frame
 can arrive even when cancellation was requested.
*)
CONSTANTS OrderWrites, SeparateScopes, CountOnlySaved, CheckIdentity,
          StoreChecked, CheckPin, GuardReply, GuardEpoch, Reconcile,
          Invalidate, InvalidatePending, BindPrompt, FinishRead
VARIABLE s

Init ==
    \E side \in {"server", "page", "prompt"}:
    \E option \in BOOLEAN:
        s = [side |-> side, separate |-> side = "server" /\ option,
             pending |-> {1,2}, fence |-> 0, first |-> 0, second |-> 0,
             pinned |-> FALSE, rebuilt |-> FALSE, overwritten |-> FALSE,
             wrongFile |-> FALSE, wrongGrant |-> FALSE, ignoredPin |-> FALSE,
             refused |-> FALSE, saved |-> IF option THEN 2 ELSE 1,
             shown |-> 0, switched |-> FALSE, sent |-> FALSE,
             needsRead |-> FALSE, reading |-> FALSE, retired |-> FALSE,
             received |-> FALSE, frame |-> FALSE, latePaint |-> FALSE]

Pin ==
    /\ s.side = "server" /\ ~s.pinned
    /\ s' = [s EXCEPT !.pinned = TRUE]
Rebuild ==
    /\ s.side = "server" /\ ~s.rebuilt
    /\ s' = [s EXCEPT !.rebuilt = TRUE]

Write ==
    /\ s.side = "server"
    /\ \E i \in s.pending, ok, swap \in BOOLEAN:
        LET other == s.separate /\ i = 2
            newer == i = 1 /\ s.fence = 2
            valid == ok /\ ~s.rebuilt /\ ~s.pinned
            block == OrderWrites /\ newer /\ ~(SeparateScopes /\ s.separate)
            commit == ok /\ ~(CheckIdentity /\ s.rebuilt) /\ ~(CheckPin /\ s.pinned) /\ ~block
        IN s' = [s EXCEPT
            !.pending = @ \ {i},
            !.fence = IF i > @ /\ (commit \/ ~CountOnlySaved) THEN i ELSE @,
            !.first = IF commit /\ ~other THEN i ELSE @,
            !.second = IF commit /\ other THEN i ELSE @,
            !.overwritten = @ \/ (commit /\ i = 1 /\ s.first = 2),
            !.wrongFile = @ \/ (commit /\ s.rebuilt),
            !.wrongGrant = @ \/ (commit /\ swap /\ ~StoreChecked),
            !.ignoredPin = @ \/ (commit /\ s.pinned),
            !.refused = @ \/ (valid /\ block /\ s.first # 2)]

Switch ==
    /\ s.side # "server" /\ ~s.switched
    /\ s' = [s EXCEPT !.switched = TRUE, !.shown = 3, !.reading = FALSE,
                       !.needsRead = FALSE, !.retired = TRUE]
Confirm ==
    /\ s.side = "prompt" /\ ~s.sent
    /\ s' = [s EXCEPT !.sent = TRUE, !.shown = IF s.switched /\ BindPrompt THEN @ ELSE 1]

Reply ==
    /\ s.side = "page"
    /\ \E i \in s.pending:
        LET skip == s.switched /\ GuardEpoch
            older == i = 1
            wait == older /\ 2 \in s.pending
            success == older \/ s.saved = 2
            fallback == ~older /\ ~success /\ s.needsRead
            query == ~skip /\ ((older /\ ~wait) \/ (Reconcile /\ fallback))
        IN s' = [s EXCEPT
            !.pending = @ \ {i},
            !.needsRead = ~skip /\ wait,
            !.reading = @ \/ query,
            !.received = @ \/ (~skip /\ success),
            !.retired = @ \/ (~skip /\ success /\ (IF wait THEN InvalidatePending ELSE Invalidate)),
            !.shown = IF skip \/ ~success \/ (older /\ GuardReply) THEN @ ELSE i]

Read ==
    /\ s.reading /\ FinishRead
    /\ s' = [s EXCEPT !.reading = FALSE, !.shown = s.saved]

OldFrame ==
    /\ s.side = "page" /\ ~s.frame
    /\ s' = [s EXCEPT !.frame = TRUE, !.latePaint = s.received /\ ~s.retired]

Step == Pin \/ Rebuild \/ Write \/ Switch \/ Confirm \/ Reply \/ Read \/ OldFrame
Next == Step \/ (~ENABLED Step /\ UNCHANGED s)
\* A user may leave the page open forever. Only outstanding requests
\* must settle; do not force switching projects to rescue a stuck read.
Spec == Init /\ [][Next]_s /\ WF_s(Write \/ Reply \/ Read \/ Confirm)

Ordered == ~s.overwritten
Independent == s.separate => ~s.refused
EarlierValid == ~s.separate => ~s.refused
SameInterpreter == ~s.wrongFile
CheckedGrant == ~s.wrongGrant
GlobalPin == ~s.ignoredPin
Latest == s.side = "page" /\ ~s.switched /\ s.shown = 1 => s.pending = {} /\ s.saved = 1
CurrentProject == s.side = "page" /\ s.switched => s.shown = 3
PromptOwner == s.side = "prompt" /\ s.switched => s.shown = 3
RetiredFrame == ~s.latePaint
Restored == s.side = "page" /\ s.pending = {} /\ ~s.reading /\ ~s.switched => s.shown = s.saved
Drained == (s.side = "page") => <>(s.pending = {} /\ ~s.reading)
=========================================================================
