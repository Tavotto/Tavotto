-------------------------- MODULE LayerPairing ---------------------------
EXTENDS Naturals

\* A data image and a separate picture anchored to its axes. The script
\* may replace either of the two instance methods before the export.
\* A normal PDF save is still possible when certification is refused.
CONSTANTS CheckOriginal, InspectDraw, InspectComposite, OwnLayer,
          Separate, RestoreNormal, RestoreError

VARIABLES phase, user, current, qualified, drawn, combined
vars == <<phase, user, current, qualified, drawn, combined>>
Methods == {"draw", "can_composite"}
Group(m) == [m EXCEPT !["draw"] = "group",
                      !["can_composite"] = IF Separate THEN "separate" ELSE @]
Init ==
    /\ phase = "open"
    /\ user \in [Methods -> {"stock", "script"}]
    /\ current = user
    /\ qualified = FALSE
    /\ drawn = FALSE
    /\ combined = FALSE

\* Early instrumentation can hide an instance method or make a stock
\* method look custom. Neither is allowed when deciding PDF/SVG fidelity.
Check ==
    /\ phase = "open"
    /\ phase' = "checked"
    /\ LET methods == IF CheckOriginal THEN current ELSE Group(current)
       IN qualified' = ((~InspectDraw \/ methods["draw"] = "stock") /\
                        (~InspectComposite \/ methods["can_composite"] = "stock"))
    /\ UNCHANGED <<user, current, drawn, combined>>

Prepare ==
    /\ phase = "checked"
    /\ phase' = "saving"
    /\ current' = IF OwnLayer THEN Group(current) ELSE current
    /\ UNCHANGED <<user, qualified, drawn, combined>>

Paint ==
    /\ phase = "saving"
    /\ phase' = "painted"
    /\ combined' = (current["can_composite"] # "separate")
    /\ drawn' = (current["draw"] = "group")
    /\ UNCHANGED <<user, current, qualified>>

Finish(result) ==
    /\ phase \in {"saving", "painted"}
    /\ (result = "error" \/ phase = "painted")
    /\ phase' = result
    /\ current' = IF (IF result = "error" THEN RestoreError ELSE RestoreNormal)
                  THEN user ELSE current
    /\ UNCHANGED <<user, qualified, drawn, combined>>

Done == phase \in {"ok", "error"}
Step == Check \/ Prepare \/ Paint \/ (\E r \in {"ok", "error"} : Finish(r))
Next == Step \/ (Done /\ UNCHANGED vars)
Spec == Init /\ [][Next]_vars /\ WF_vars(Step)

Stock == \A m \in Methods : user[m] = "stock"
Honest == qualified => Stock
Useful == (phase # "open" /\ Stock) => qualified
Grouped == (phase = "ok" /\ qualified) => drawn
Independent == (phase = "ok" /\ qualified) => ~combined
NoResidue == Done => current = user
Settles == <>Done
=========================================================================
