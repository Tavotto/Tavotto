--------------------------- MODULE DesktopHandshake ---------------------------
EXTENDS Naturals
\* Two process launches, the second only by an explicit rescue action.
\* Random handshake paths and single-use credentials are abstract identities.
\* There is no assertion about actual wall time, the network stack, process
\* security, WebView paint or the truth of an engine's reported version.
CONSTANTS Mode, RequireHTTP, FreshPath, AttemptLimit, Deadline, GuardRescue,
          RequireSession, SplashTimer
VARIABLE s
New(g) == [phase |-> "launch", launch |-> g, source |-> 0, child |-> FALSE,
           verified |-> FALSE, tries |-> 0, entered |-> FALSE, auth |-> 0,
           exchanges |-> 0, reason |-> ""]
Init == s = New(1)
Pre == {"launch","await-ready","listener","probe","verified"}
Failure(why) == [s EXCEPT !.phase = "rescue", !.reason = why, !.child = FALSE]
PageError(why) == [s EXCEPT !.phase = "page-error", !.reason = why]
Fails == Mode = "mixed"
Launch ==
  /\ s.phase = "launch"
  /\ s' = [s EXCEPT !.phase = "await-ready", !.child = TRUE]
Announce ==
  /\ s.phase = "await-ready"
  /\ \E g \in (IF Fails /\ ~FreshPath /\ s.launch = 2 THEN {1,2} ELSE {s.launch}):
         s' = [s EXCEPT !.phase = "listener", !.source = g]
Probe ==
  /\ s.phase = "listener" /\ RequireHTTP
  /\ s' = [s EXCEPT !.phase = "probe", !.tries = @+1]
Serve ==
  /\ s.phase = "probe" /\ Mode \notin {"silent","dropped"}
  /\ s' = [s EXCEPT !.phase = "verified", !.verified = TRUE]
Disconnect ==
  /\ s.phase = "probe" /\ (Fails \/ Mode = "dropped")
  /\ s' = IF AttemptLimit /\ s.tries >= 3
          THEN Failure("handshake")
          ELSE [s EXCEPT !.phase = "listener"]
Expire ==
  /\ (Fails \/ Mode = "silent") /\ Deadline
  /\ s.phase \in {"await-ready","listener","probe"}
  /\ s' = Failure("timeout")
Fault ==
  /\ Fails /\ s.phase \in Pre
  /\ s' = Failure(CASE s.phase = "launch" -> "spawn"
                      [] s.phase = "probe" -> "handshake"
                      [] OTHER -> "exit")
Close ==
  /\ Fails /\ s.phase \in Pre
  /\ s' = [s EXCEPT !.phase = "closed", !.child = FALSE]
Navigate ==
  /\ s.phase = "verified" \/ (s.phase = "listener" /\ ~RequireHTTP)
  /\ s' = [s EXCEPT !.phase = "navigation", !.entered = TRUE]
\* Before HTML commits only the previous splash can distinguish slow
\* navigation from service startup. It may give advice, never retry or log in.
Notice ==
  /\ s.phase = "navigation" /\ SplashTimer
  /\ s' = [s EXCEPT !.phase = "notice", !.reason = "navigation"]
Load ==
  /\ s.phase \in {"navigation","notice"} /\ Mode # "html-stall"
  /\ s' = [s EXCEPT !.phase = "auth", !.exchanges = 1, !.reason = ""]
Exchange ==
  /\ s.phase = "auth" /\ s.source = s.launch
  /\ s' = [s EXCEPT !.phase = "bootstrap", !.auth = s.launch]
Reject ==
  /\ s.phase = "auth" /\ (Fails \/ s.source # s.launch)
  /\ s' = IF RequireSession THEN PageError("session")
          ELSE [s EXCEPT !.phase = "bootstrap"]
Mount ==
  /\ s.phase = "bootstrap"
  /\ s' = [s EXCEPT !.phase = "interactive"]
PageFault ==
  /\ Fails /\ s.phase \in {"navigation","bootstrap","interactive"}
  /\ s' = PageError(s.phase)
Rescue ==
  /\ Fails /\ s.launch < 2
  /\ s.phase = "rescue" \/ (~GuardRescue /\ s.phase = "page-error")
  /\ s' = New(s.launch+1)
Automatic == Launch \/ Announce \/ Probe \/ Serve \/ Disconnect \/ Expire \/
             Fault \/ Navigate \/ Notice \/ Load \/ Exchange \/ Reject \/ Mount
Step == Automatic \/ Close \/ Rescue \/ PageFault
Next == Step \/ (UNCHANGED s /\ ~ENABLED Automatic)
Spec == Init /\ [][Next]_s /\ WF_s(Automatic)
NoPrematureNavigation == s.entered => s.verified
SameLaunch == s.entered => s.source = s.launch
Bound == s.tries <= 3 /\ s.exchanges <= 1
NoFailedChild == s.phase \in {"closed","rescue"} => ~s.child
Authenticated == s.phase \in {"bootstrap","interactive"} => s.auth = s.launch
Classified == s.phase \in {"rescue","page-error","notice"} => s.reason # ""
NoRescueAfterEntry == [](s.entered => []s.entered)
Feedback == <>(s.phase \in {"interactive","closed","rescue","page-error","notice"})
Progress == (Mode # "html-stall") => <>(s.phase \in {"interactive","closed","rescue","page-error"})
NoExchangeOnSplash == s.phase = "notice" => s.entered /\ s.exchanges = 0
HealthyStarts == (Mode = "healthy") => <>(s.phase = "interactive")
===============================================================================
