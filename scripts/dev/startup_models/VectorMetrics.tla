-------------------------- MODULE VectorMetrics --------------------------
EXTENDS Naturals

\* Two PDF-defined figures. Each SVG save can nest another, fail, and
\* leave a callback holding its renderer, draw function and copied context.
\* Mark which renderer owns a measurement, not its numeric result.
CONSTANTS BindFigure, RequireLive, RestoreFailure, RemoveHook,
          SkipLayout, VectorOnly, AlignPreview, AlignHit, AlignExport, AlignRuns

VARIABLES phase, hooks, held, foreign, delayed, changedLayout, changedRaster,
          preview, hit, exported, advanced
vars == <<phase, hooks, held, foreign, delayed, changedLayout, changedRaster,
          preview, hit, exported, advanced>>
Figures == {1, 2}
Live == {f \in Figures : phase[f] \in {"enter", "probe", "drawn"}}
Finished == {f \in Figures : phase[f] \in {"ok", "error"}}
Painted == {f \in Figures : phase[f] = "drawn"} \cup Finished

Init ==
    /\ phase = [f \in Figures |-> "new"]
    /\ hooks = {} /\ held = {}
    /\ foreign = FALSE /\ delayed = FALSE
    /\ changedLayout = FALSE /\ changedRaster = FALSE
    /\ preview = {} /\ hit = {} /\ exported = {} /\ advanced = {}

Enter(f) ==
    /\ phase[f] = "new"
    /\ phase' = [phase EXCEPT ![f] = "enter"]
    /\ hooks' = hooks \cup {f}
    /\ UNCHANGED <<held, foreign, delayed, changedLayout, changedRaster,
                   preview, hit, exported, advanced>>

\* A retained bound draw can be called even after the instance hook is gone.
Select(token, fig, step) ==
    /\ (token \in Live \/ ~RequireLive)
    /\ (token = fig \/ ~BindFigure)
    /\ (step # "layout" \/ ~SkipLayout)
    /\ (step # "bitmap" \/ ~VectorOnly)

Probe(f) ==
    /\ phase[f] = "enter"
    /\ phase' = [phase EXCEPT ![f] = "probe"]
    /\ changedLayout' = (changedLayout \/ Select(f, f, "layout"))
    /\ UNCHANGED <<hooks, held, foreign, delayed, changedRaster,
                   preview, hit, exported, advanced>>

Draw(f) ==
    /\ phase[f] = "probe"
    /\ phase' = [phase EXCEPT ![f] = "drawn"]
    /\ LET usesPDF == f \in hooks /\ Select(f, f, "paint")
       IN /\ held' = IF usesPDF THEN held \cup {f} ELSE held
          /\ preview' = IF usesPDF /\ AlignPreview THEN preview \cup {f} ELSE preview
          /\ hit' = IF usesPDF /\ AlignHit THEN hit \cup {f} ELSE hit
          /\ exported' = IF usesPDF /\ AlignExport THEN exported \cup {f} ELSE exported
    \* The paired SVG must use the master's advances within a split label.
    /\ advanced' = IF AlignRuns THEN advanced \cup {f} ELSE advanced
    /\ foreign' = (foreign \/ (\E g \in Figures \ {f} : Select(f, g, "paint")))
    /\ changedRaster' = (changedRaster \/ Select(f, f, "bitmap"))
    /\ UNCHANGED <<hooks, delayed, changedLayout>>

Leave(f, result) ==
    /\ phase[f] = "drawn"
    /\ phase' = [phase EXCEPT ![f] = result]
    /\ held' = IF result = "ok" \/ RestoreFailure THEN held \ {f} ELSE held
    /\ hooks' = IF RemoveHook THEN hooks \ {f} ELSE hooks
    /\ UNCHANGED <<preview, hit, exported, advanced, foreign, delayed,
                   changedLayout, changedRaster>>

Deferred(f) ==
    /\ f \in Finished /\ ~delayed /\ Select(f, f, "paint")
    /\ delayed' = TRUE
    /\ UNCHANGED <<phase, hooks, held, foreign, changedLayout, changedRaster,
                   preview, hit, exported, advanced>>

Step == \E f \in Figures :
    Enter(f) \/ Probe(f) \/ Draw(f) \/ Deferred(f) \/
    (\E result \in {"ok", "error"} : Leave(f, result))
Next == Step \/ (~ENABLED Step /\ UNCHANGED vars)
Spec == Init /\ [][Next]_vars /\ WF_vars(Step)

NoLeak == hooks = Live
Released == held \subseteq Live
OwnFigure == ~foreign
Expired == ~delayed
LayoutNative == ~changedLayout
RasterNative == ~changedRaster
PreviewAuthority == Painted \subseteq preview
HitAuthority == Painted \subseteq hit
ExportAuthority == Painted \subseteq exported
RunAuthority == Painted \subseteq advanced
Settles == <>(Finished = Figures)
=========================================================================
