---------------------------- MODULE SavedFrame ----------------------------
EXTENDS Naturals
\* Same file name in A and B. The open project is B. Opening A's layout
\* twice does not transfer it. Its first real edit moves ownership to B.
\* A ticket identifies an activation even for byte-identical inputs.
CONSTANTS BindDocument, CheckActivation, CheckReply, DropHidden, ReleaseURL,
          ValidateReference, KeepSaved, AllowSibling, AllowOriginal,
          RequireLive, FinishRead, KeepURL
VARIABLES kind, n, phase, pending, image, allocated
vars == <<kind, n, phase, pending, image, allocated>>
Document(i) == IF i = 3 THEN "B" ELSE "A"
ReadProject(i) == IF BindDocument THEN Document(i) ELSE "B"
Visible == phase \in {"view", "editing", "live"}
Stored == kind \in {"runtime", "saved"} \/ (kind = "broken" /\ ~ValidateReference)
Waiting == Stored /\ phase \in {"view", "editing"}
Read(i) == IF Stored THEN {i} ELSE {}
Init ==
    /\ kind \in {"disk", "runtime", "saved", "broken"}
    /\ n = 0 /\ phase = "idle"
    /\ pending = {} /\ image = 0 /\ allocated = {}

\* Cleanup may leave an already queued completion. Keep the previous
\* reference to test that re-enabling the very same key cannot display it.
Leave(next) ==
    /\ phase' = next
    /\ allocated' = IF ReleaseURL THEN {} ELSE allocated
    /\ UNCHANGED <<kind, n, pending, image>>
Open(i) ==
    /\ phase' = "view" /\ n' = i
    /\ pending' = pending \cup Read(i)
    /\ allocated' = IF ReleaseURL THEN {} ELSE allocated
    /\ UNCHANGED <<kind, image>>
User ==
    \/ (phase = "idle" /\ Open(1))
    \/ (Visible /\ Leave("closed"))
    \/ (Visible /\ n = 1 /\ Leave("hidden"))
    \/ (phase = "hidden" /\ Open(2))
    \/ (Visible /\ n = 2 /\ Open(3))
    \/ (phase = "view" /\ phase' = "editing" /\
        UNCHANGED <<kind, n, pending, image, allocated>>)
    \/ (phase = "editing" /\ Leave("live"))

Complete(i, ok) ==
    LET accept == (CheckReply => i = n) /\ (DropHidden => Waiting)
    IN /\ pending' = pending \ {i}
       /\ image' = IF accept THEN (IF ok THEN i ELSE 0) ELSE image
       /\ allocated' = IF accept /\ ok /\ KeepURL THEN allocated \cup {i} ELSE allocated
       /\ UNCHANGED <<kind, n, phase>>
Work == FinishRead /\ \E i \in pending, ok \in BOOLEAN : Complete(i, ok)
Step == Work \/ User
Next == Step \/ (~ENABLED Step /\ UNCHANGED vars)
Spec == Init /\ [][Next]_vars /\ WF_vars(Work)

\* The panel can show a fallback while waiting for the live edit. Only a
\* matched live frame can authorize a hit. Decoding is not modelled.
ShowURL == Waiting /\ image # 0 /\ (CheckActivation => image = n)
Frame == CASE ~Visible -> "empty"
           [] phase = "live" -> "live"
           [] kind = "disk" -> "disk"
           [] phase = "editing" /\ ~KeepSaved /\ kind = "saved" -> "empty"
           [] ShowURL -> "stored"
           [] kind = "saved" /\ AllowSibling -> "sibling"
           [] kind = "saved" /\ AllowOriginal -> "disk"
           [] OTHER -> "empty"
Authorize == Frame = "live" \/ (~RequireLive /\ Frame = "stored")
OwnProject == Frame \in {"disk", "stored"} => ReadProject(n) = Document(n)
Activation == ShowURL => image = n
CurrentOnly == allocated \subseteq (IF Waiting THEN {n} ELSE {})
NeverRevoked == Frame = "stored" => image \in allocated
ValidSource == kind = "broken" => pending = {} /\ Frame # "stored"
NoBorrow == kind = "saved" => Frame \notin {"disk", "sibling"}
Continuity == kind = "saved" /\ phase = "editing" /\ image = n => Frame = "stored"
Geometry == Authorize => phase = "live"
Drained == <>[](pending = {})
=============================================================================
