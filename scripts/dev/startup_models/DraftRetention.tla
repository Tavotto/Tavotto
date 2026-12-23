------------------------- MODULE DraftRetention -------------------------
EXTENDS Naturals
\* Document IDs, names, timestamps and object counts are identical. Raw bytes
\* (d1/d2), an in-memory edit (m1/m2) and the display epoch are independent.
CONSTANTS ReviewBytes, ReviewLoad, CheckEdit, CheckEpoch, RequireBackup,
          KeepBoth, ClearOldTimer, AllowChoice, GuardMeasure, GuardLeave, HonorSave
VARIABLES phase, epoch, edited, draft, choice, applied, visible, copies,
          timer, disk, storage, readable, followup
vars == <<phase,epoch,edited,draft,choice,applied,visible,copies,
          timer,disk,storage,readable,followup>>

Init == /\ phase = "pending" /\ epoch = 0 /\ edited = FALSE
        /\ draft = "d1" /\ choice \in {"restore","discard","reload"}
        /\ applied = FALSE /\ visible = "m1" /\ copies = {"d1"}
        /\ timer = TRUE /\ disk = "main"
        /\ storage \in BOOLEAN /\ readable \in BOOLEAN
        /\ followup = "none"

\* While a read or a prompt is outstanding, another tab may replace the
\* shared draft. The same document may reopen. Two project changes give ABA.
OtherTab ==
    /\ phase = "pending" /\ draft = "d1"
    /\ draft' = "d2" /\ copies' = {"d2"}
    /\ UNCHANGED <<phase,epoch,edited,choice,applied,visible,timer,disk,storage,readable,followup>>
Edit ==
    /\ phase = "pending" /\ ~edited
    /\ edited' = TRUE /\ visible' = "m2"
    /\ UNCHANGED <<phase,epoch,draft,choice,applied,copies,timer,disk,storage,readable,followup>>
Switch ==
    /\ phase = "pending" /\ epoch < 2
    /\ epoch' = epoch + 1
    /\ UNCHANGED <<phase,edited,draft,choice,applied,visible,copies,timer,disk,storage,readable,followup>>

Reload == choice = "reload"
Replace == choice # "discard"
Mine == IF edited THEN "m2" ELSE "m1"
CanAnswer == IF Reload
             THEN readable /\ (~CheckEdit \/ ~edited)
                  /\ (epoch = 0 \/ (~CheckEpoch /\ epoch = 2))
             ELSE (~ReviewBytes \/ draft = "d1") /\ (~ReviewLoad \/ epoch = 0)

Decide ==
    LET accept == CanAnswer /\ AllowChoice /\ (~Replace \/ storage \/ ~RequireBackup)
    IN /\ phase = "pending" /\ phase' = "settling"
       /\ applied' = accept
       /\ visible' = IF accept /\ Replace THEN (IF Reload THEN "main" ELSE draft) ELSE visible
       /\ copies' = IF ~accept THEN copies
                    ELSE IF ~Replace THEN {}
                    ELSE IF storage THEN (IF KeepBoth THEN copies \cup {Mine} ELSE {Mine})
                    ELSE copies
       /\ timer' = ~(accept /\ Replace /\ ClearOldTimer)
       /\ UNCHANGED <<epoch,edited,draft,choice,disk,storage,readable,followup>>

\* A late measurement, a window flush and an intentional save are distinct.
\* The same frame can pass through several independent paths to the writer.
Review == applied /\ choice = "restore"
Finish(action) ==
    LET metadata == action = "measure" /\ ~GuardMeasure
        unload == action = "leave" /\ ~GuardLeave
        explicit == action = "save" /\ HonorSave
        submit == timer \/ (Review /\ (metadata \/ unload \/ explicit))
    IN /\ phase = "settling" /\ phase' = "done"
       /\ disk' = IF submit THEN visible ELSE disk
       /\ followup' = action /\ timer' = FALSE
       /\ UNCHANGED <<epoch,edited,draft,choice,applied,visible,copies,storage,readable>>

Step == OtherTab \/ Edit \/ Switch \/ Decide \/
        (\E action \in {"measure","leave","save","wait"} : Finish(action))
Next == Step \/ (phase = "done" /\ UNCHANGED vars)
Spec == Init /\ [][Next]_vars /\ WF_vars(Step)

OnlyDisplayed == (applied /\ ~Reload) => (draft = "d1" /\ epoch = 0)
FreshReload == (applied /\ Reload) => (~edited /\ epoch = 0 /\ readable)
KeepMine == Mine \in (copies \cup {visible,disk})
KeepOther == (applied /\ Replace) => draft \in copies
NoImplicitSave == (Review /\ followup # "save") => disk = "main"
ExplicitSave == (Review /\ followup = "save") => disk = draft
Useful == (phase # "pending" /\ epoch = 0 /\ storage /\ readable
           /\ draft = "d1" /\ ~edited) => applied
Settles == <>(phase = "done")
=============================================================================
