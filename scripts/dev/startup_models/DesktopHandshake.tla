--------------------------- MODULE DesktopHandshake ---------------------------
EXTENDS Naturals
\* Two process launches, the second only by an explicit rescue action.
\* Random handshake paths and single-use credentials are abstract identities.
\* There is no assertion about actual wall time, the network stack, process
\* security, WebView paint or the truth of an engine's reported version.
CONSTANTS Mode, RequireHTTP, FreshPath, AttemptLimit, Deadline, GuardRescue,
          RequireSession, SplashTimer, WaitForStdinExit, CleanTmp, CleanBad,
          CleanLast, KeepCredential, LoginLimit, RedeemOnce
VARIABLE s
New(g) == [phase |-> "launch", launch |-> g, source |-> 0, child |-> "none",
           file |-> "none", verified |-> FALSE, tries |-> 0, entered |-> FALSE,
           auth |-> 0, exchanges |-> 0, sends |-> 0, reason |-> ""]
Init == s = New(1)
Pre == {"launch","hello","await-ready","listener","probe","verified"}
Fails == Mode = "mixed"
Failure(why) ==
  [s EXCEPT !.phase = "settle", !.reason = why,
            !.child = IF why = "exit" THEN "exited" ELSE @,
            !.file = IF CleanLast THEN @ ELSE "none"]
PageError(why) == [s EXCEPT !.phase = "page-error", !.reason = why]
Launch ==
  /\ s.phase = "launch"
  /\ s' = [s EXCEPT !.phase = "hello", !.child = "live"]
Hello ==
  /\ s.phase = "hello"
  /\ s' = [s EXCEPT !.phase = "await-ready"]
Write ==
  /\ s.phase = "await-ready" /\ s.file = "none"
  /\ s' = [s EXCEPT !.file = "temporary"]
Corrupt ==
  /\ Fails /\ s.phase = "await-ready" /\ s.file = "temporary"
  /\ s' = [s EXCEPT !.file = "malformed"]
Announce ==
  /\ s.phase = "await-ready" /\ s.file = "temporary"
  /\ \E g \in (IF Fails /\ ~FreshPath /\ s.launch = 2 THEN {1,2} ELSE {s.launch}):
         s' = [s EXCEPT !.phase = "listener", !.source = g, !.file = "published"]
\* Sending termination, process exit and collecting status are distinct.
\* Assume an OS that honours termination and permits cleanup. A writer can
\* still make a file between an early unlink and the actual process exit.
Stop ==
  /\ s.phase = "settle" /\ s.child = "live"
  /\ s' = [s EXCEPT !.child = "stopping"]
Finish ==
  /\ s.phase = "settle" /\ s.child = "stopping"
  /\ s' = [s EXCEPT !.child = "exited"]
LastWrite ==
  /\ s.phase = "settle" /\ s.child \in {"live","stopping"}
  /\ s.source = 0 /\ s.reason # "stdin" /\ s.file = "none"
  /\ s' = [s EXCEPT !.file = "temporary"]
Wait ==
  /\ s.phase = "settle" /\ s.child = "exited"
  /\ s' = [s EXCEPT !.child = "reaped"]
Release ==
  /\ s.phase = "settle"
  /\ \/ s.child \in {"none","reaped"}
     \/ (~WaitForStdinExit /\ s.reason = "stdin" /\ s.child = "exited")
  /\ s' = [s EXCEPT !.phase = IF s.reason = "close" THEN "closed" ELSE "rescue",
                    !.file = IF ~CleanLast \/ (~CleanTmp /\ @ = "temporary")
                               \/ (~CleanBad /\ @ = "malformed")
                             THEN @ ELSE "none"]
Probe ==
  /\ s.phase = "listener" /\ RequireHTTP
  /\ s' = [s EXCEPT !.phase = "probe", !.tries = @+1]
Serve ==
  /\ s.phase = "probe" /\ Mode \notin {"silent","dropped"}
  /\ s' = [s EXCEPT !.phase = "verified", !.verified = TRUE, !.file = "none"]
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
                      [] s.phase = "hello" -> "stdin"
                      [] s.phase = "probe" -> "handshake"
                      [] OTHER -> "exit")
Close ==
  /\ Fails /\ s.phase \in Pre
  /\ s' = Failure("close")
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
  /\ s' = [s EXCEPT !.phase = "auth", !.sends = 1, !.reason = ""]
Redeemable == s.source = s.launch /\ (s.exchanges = 0 \/ ~RedeemOnce)
Exchange ==
  /\ s.phase = "auth" /\ Redeemable
  /\ Mode # "login-dead" /\ (Mode # "login-drop" \/ s.sends > 1)
  /\ s' = [s EXCEPT !.phase = "bootstrap", !.auth = s.launch, !.exchanges = @+1]
\* A dropped connection is ambiguous to the page. The request may never have
\* arrived, or the server redeemed it and the reply (with its cookie) was lost.
\* The page repeats the same credential; the server decides if it is spent.
LoginLost ==
  /\ s.phase = "auth"
  /\ Fails \/ Mode = "login-dead" \/ (Mode = "login-drop" /\ s.sends = 1)
  /\ \E served \in (IF Fails /\ Redeemable THEN {0,1} ELSE {0}):
       s' = IF KeepCredential /\ (s.sends < 4 \/ ~LoginLimit)
            THEN [s EXCEPT !.sends = IF @ < 5 THEN @+1 ELSE @, !.exchanges = @+served]
            ELSE [PageError("session") EXCEPT !.exchanges = @+served]
Reject ==
  /\ s.phase = "auth" /\ (Fails \/ ~Redeemable)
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
Automatic == Launch \/ Hello \/ Write \/ Corrupt \/ Announce \/ Probe \/ Serve \/ Disconnect \/ Expire \/
             Stop \/ Finish \/ LastWrite \/ Wait \/ Release \/
             Fault \/ Navigate \/ Notice \/ Load \/ Exchange \/ LoginLost \/ Reject \/ Mount
Step == Automatic \/ Close \/ Rescue \/ PageFault
Next == Step \/ (UNCHANGED s /\ ~ENABLED Automatic)
Spec == Init /\ [][Next]_s /\ WF_s(Automatic)
NoPrematureNavigation == s.entered => s.verified
SameLaunch == s.entered => s.source = s.launch
Bound == s.tries <= 3 /\ s.exchanges <= 1 /\ s.sends <= 4
NoFailedChild == s.phase \in {"closed","rescue"} => s.child \in {"none","reaped"}
NoLeftovers == s.phase \in {"closed","rescue"} => s.file = "none"
Authenticated == s.phase \in {"bootstrap","interactive"} => s.auth = s.launch
Classified == s.phase \in {"rescue","page-error","notice"} => s.reason # ""
NoRescueAfterEntry == [](s.entered => []s.entered)
Feedback == <>(s.phase \in {"interactive","closed","rescue","page-error","notice"})
Progress == (Mode # "html-stall") => <>(s.phase \in {"interactive","closed","rescue","page-error"})
NoExchangeOnSplash == s.phase = "notice" => s.entered /\ s.sends = 0
HealthyStarts == (Mode \in {"healthy","login-drop"}) => <>(s.phase = "interactive")
===============================================================================
