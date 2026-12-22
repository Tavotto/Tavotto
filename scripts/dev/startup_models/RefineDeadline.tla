------------------------ MODULE RefineDeadline -------------------------
EXTENDS Naturals
\* One refinement visit. Each tick represents two seconds of the current
\* waiting interval. No delivery or timing assumption about the server.
\* A ready project can have no render at all. User input can take forever.
CONSTANTS WaitForFrame, SharedOpen, SharedEdit, ReadLatest, StopTimer,
          StayOffline, NoticeLoss, AcceptFrame, TimersRun
VARIABLES stage, timer, elapsed, title, captured, kept, reason, late
vars == <<stage, timer, elapsed, title, captured, kept, reason, late>>
Waiting == stage \in {"copy", "frame", "redraw"}
Online == Waiting \/ stage = "live"
Budget == IF stage = "redraw" THEN 2 ELSE 3
Init ==
   /\ stage = "copy" /\ timer = 3 /\ elapsed = 0
   /\ title = 0 /\ captured = 0 /\ kept = 0
   /\ reason = "" /\ late = FALSE

Copy ==
   /\ stage = "copy" /\ stage' = "frame"
   /\ timer' = IF ~WaitForFrame THEN 0 ELSE IF SharedOpen THEN timer ELSE 3
   /\ UNCHANGED <<elapsed, title, captured, kept, reason, late>>
Render ==
   /\ stage \in {"frame", "redraw"}
   /\ stage' = IF AcceptFrame THEN "live" ELSE "offline"
   /\ reason' = "success" /\ timer' = IF StopTimer THEN 0 ELSE timer
   /\ elapsed' = 0 /\ kept' = title
   /\ UNCHANGED <<title, captured, late>>
TypeTitle ==
   /\ stage \in {"live", "redraw"} /\ title < 2
   /\ stage' = "redraw" /\ title' = title + 1
   /\ captured' = IF stage = "live" THEN title' ELSE captured
   /\ timer' = IF stage = "redraw" /\ SharedEdit THEN timer ELSE 2
   /\ reason' = ""
   /\ UNCHANGED <<elapsed, kept, late>>

Fallback(why) ==
   /\ stage' = IF (why = "lost" /\ ~NoticeLoss) THEN stage ELSE "offline"
   /\ reason' = why
   /\ kept' = IF ReadLatest THEN title ELSE captured
   /\ timer' = 0
   /\ UNCHANGED <<elapsed, title, captured, late>>
Lost == Online /\ Fallback("lost")
Tick ==
   /\ TimersRun /\ Waiting /\ timer > 0
   /\ IF timer = 1 THEN Fallback("timeout")
      ELSE /\ timer' = timer - 1 /\ elapsed' = elapsed + 1
           /\ UNCHANGED <<stage, title, captured, kept, reason, late>>
Leave ==
   /\ Online /\ stage' = "left" /\ timer' = 0 /\ reason' = "left"
   /\ UNCHANGED <<elapsed, title, captured, kept, late>>
ReplyAfterRetire ==
   /\ stage \in {"offline", "left"} /\ ~late
   /\ late' = TRUE /\ stage' = IF StayOffline THEN stage ELSE "live"
   /\ UNCHANGED <<timer, elapsed, title, captured, kept, reason>>

Step == Copy \/ Render \/ TypeTitle \/ Lost \/ Tick \/ Leave \/ ReplyAfterRetire
Next == Step \/ (~ENABLED Step /\ UNCHANGED vars)
Spec == Init /\ [][Next]_vars /\ WF_vars(Tick)

OnTime == Waiting => elapsed < Budget
NoTimer == ~Waiting => timer = 0
Kept == stage = "offline" => kept = title
Retired == late => ~Online
LostOnce == reason = "lost" /\ ~late => stage = "offline"
Usable == reason = "success" => stage = "live"
Settled == <>[]~Waiting
=============================================================================
