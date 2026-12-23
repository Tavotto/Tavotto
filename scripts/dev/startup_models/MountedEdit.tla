------------------------- MODULE MountedEdit ----------------------------
EXTENDS Naturals
\* A saved panel with one editing mount, up to two edits and one reopen.
\* Only cross-variant fallback proposals are modeled. Each has its own
\* variant key and SVG contents. A new payload may reuse the same key.
CONSTANTS KeepShown, NeedMount, SameKey, SameBytes, ClearOnOpen,
          WaitForPaint, RequireCurrent, RememberPaint, FinishPaint, EnableHit
VARIABLES epoch, version, phase, prior, proof, proposed, shown
vars == <<epoch, version, phase, prior, proof, proposed, shown>>
None == [view |-> 0, key |-> 0, svg |-> 0]
Live == [view |-> epoch, key |-> version, svg |-> version]
Init ==
   /\ epoch = 1 /\ version = 1 /\ phase = "propose"
   /\ prior = None /\ proof = None /\ proposed = None /\ shown = None

\* prior records actual history, independent of the component's proof.
\* None denotes the archive path, never editable geometry.
Offers ==
   IF prior = None THEN {[view |-> epoch, key |-> 4, svg |-> 4]}
   ELSE {prior, [prior EXCEPT !.key = 4], [prior EXCEPT !.svg = 4]}
Eligible(x) ==
   IF proof = None THEN ~NeedMount
   ELSE KeepShown /\ (SameKey => proof.key = x.key)
                  /\ (SameBytes => proof.svg = x.svg)
Offer(x) ==
   /\ phase = "propose" /\ x \in Offers
   /\ phase' = "waiting" /\ proposed' = x
   /\ shown' = IF Eligible(x) THEN x ELSE None
   /\ UNCHANGED <<epoch, version, prior, proof>>
Receive ==
   /\ phase = "waiting" /\ phase' = "decoding"
   /\ UNCHANGED <<epoch, version, prior, proof, proposed, shown>>
Mount ==
   /\ phase = "decoding" /\ FinishPaint
   /\ phase' = "painted" /\ prior' = Live /\ shown' = Live
   /\ proof' = IF RememberPaint THEN Live ELSE None
   /\ UNCHANGED <<epoch, version, proposed>>
Edit ==
   /\ phase \in {"painted", "waiting"} /\ prior # None /\ version < 3
   /\ version' = version + 1 /\ phase' = "propose"
   /\ prior' = shown /\ proof' = IF shown = None THEN None ELSE proof
   /\ UNCHANGED <<epoch, proposed, shown>>
Reopen ==
   /\ epoch = 1 /\ prior # None
   /\ epoch' = 2 /\ phase' = "propose" /\ version' = 1
   /\ prior' = None /\ shown' = None
   /\ proof' = IF ClearOnOpen THEN None ELSE proof
   /\ proposed' = None

Work == (\E x \in Offers : Offer(x)) \/ Receive \/ Mount
Step == Work \/ Edit \/ Reopen
Next == Step \/ (~ENABLED Step /\ UNCHANGED vars)
Spec == Init /\ [][Next]_vars /\ WF_vars(Work)

Pending == phase \in {"waiting", "decoding"}
CanHit == (phase = "painted" /\ EnableHit) \/ (~WaitForPaint /\ phase = "decoding")
                           \/ (~RequireCurrent /\ Pending /\ shown # None)
Origin == proof = None \/ proof.view = epoch
NoBorrow == Pending /\ shown # None => shown = prior
Continuity == Pending /\ proposed = prior /\ prior # None => shown = prior
Geometry == CanHit => shown = Live
Useful == phase = "painted" => CanHit /\ shown = Live
Settled == <>[](phase = "painted")
=============================================================================
