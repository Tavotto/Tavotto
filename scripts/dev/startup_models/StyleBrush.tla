---- MODULE StyleBrush ----
\* 样式刷点图套用（ADR 0250）：两张图，第一张至多点两次、第二张一次；等渲染时可以换文档、按 Esc；第一张还可以被改动、渲染出错或没有回音；那一次改动也可以是按住拖动，松手时图变了或没变。
\* 产品侧：web/src/store/brushStore.ts 的 applyBrushTo / untilReadable / settleGestures / fitAfter。
EXTENDS Naturals

CONSTANTS CheckDocument, CheckCancel, AskAgain, RecheckFigure, WaitRelease, Deadline

Figures == {1, 2}
None == 99

VARIABLES pc, clicks, writes, owner, ticket, version, asked, inflight, shown, broken, seen, document, cancels, edits, trouble, outcome, foreign, late, stale, held, merged
vars == <<pc, clicks, writes, owner, ticket, version, asked, inflight, shown, broken, seen, document, cancels, edits, trouble, outcome, foreign, late, stale, held, merged>>

Init ==
    /\ pc = [f \in Figures |-> "idle"]
    /\ clicks = [f \in Figures |-> 0]
    /\ writes = [f \in Figures |-> 0]
    /\ owner = [f \in Figures |-> 1]
    /\ ticket = [f \in Figures |-> 0]
    /\ version = [f \in Figures |-> 0]
    /\ asked = [f \in Figures |-> None]
    /\ inflight = [f \in Figures |-> None]
    /\ shown = [f \in Figures |-> None]
    /\ broken = [f \in Figures |-> None]
    /\ seen = [f \in Figures |-> None]
    /\ document = 1
    /\ cancels = 0
    /\ edits = 0
    /\ trouble = [f \in Figures |-> FALSE]
    /\ outcome = [f \in Figures |-> "none"]
    /\ foreign = FALSE
    /\ late = FALSE
    /\ stale = FALSE
    /\ held = FALSE
    /\ merged = FALSE

Alive(f) ==
    /\ CheckDocument => document = owner[f]
    /\ CheckCancel => cancels = ticket[f]

Click(f) ==
    /\ pc[f] = "idle" /\ clicks[f] < (IF f = 1 THEN 2 ELSE 1)
    /\ pc' = [pc EXCEPT ![f] = "wait"]
    /\ clicks' = [clicks EXCEPT ![f] = @ + 1]
    /\ owner' = [owner EXCEPT ![f] = document]
    /\ ticket' = [ticket EXCEPT ![f] = cancels]
    /\ asked' = [asked EXCEPT ![f] = None]
    /\ outcome' = [outcome EXCEPT ![f] = "none"]
    /\ UNCHANGED <<writes, version, inflight, shown, broken, seen, document, cancels, edits, trouble, foreign, late, stale, held, merged>>

MayAsk(f) ==
    /\ shown[f] # version[f]
    /\ asked[f] = None \/ (AskAgain /\ asked[f] # version[f])

Ask(f) ==
    /\ pc[f] = "wait" /\ Alive(f) /\ MayAsk(f)
    /\ asked' = [asked EXCEPT ![f] = version[f]]
    /\ inflight' = [inflight EXCEPT ![f] = version[f]]
    /\ broken' = [broken EXCEPT ![f] = None]
    /\ UNCHANGED <<pc, clicks, writes, owner, ticket, version, shown, seen, document, cancels, edits, trouble, outcome, foreign, late, stale, held, merged>>

Return(f) ==
    /\ inflight[f] # None
    /\ shown' = [shown EXCEPT ![f] = inflight[f]]
    /\ inflight' = [inflight EXCEPT ![f] = None]
    /\ UNCHANGED <<pc, clicks, writes, owner, ticket, version, asked, broken, seen, document, cancels, edits, trouble, outcome, foreign, late, stale, held, merged>>

Error(f) ==
    /\ inflight[f] # None /\ f = 1 /\ ~trouble[f]
    /\ broken' = [broken EXCEPT ![f] = inflight[f]]
    /\ inflight' = [inflight EXCEPT ![f] = None]
    /\ trouble' = [trouble EXCEPT ![f] = TRUE]
    /\ UNCHANGED <<pc, clicks, writes, owner, ticket, version, asked, shown, seen, document, cancels, edits, outcome, foreign, late, stale, held, merged>>

Lose(f) ==
    /\ inflight[f] # None /\ f = 1 /\ ~trouble[f]
    /\ inflight' = [inflight EXCEPT ![f] = None]
    /\ trouble' = [trouble EXCEPT ![f] = TRUE]
    /\ UNCHANGED <<pc, clicks, writes, owner, ticket, version, asked, shown, broken, seen, document, cancels, edits, outcome, foreign, late, stale, held, merged>>

\* 有了此刻这一版的元素表，再让出一轮等派生写回
Read(f) ==
    /\ pc[f] = "wait" /\ Alive(f) /\ shown[f] = version[f]
    /\ pc' = [pc EXCEPT ![f] = "turn"]
    /\ seen' = [seen EXCEPT ![f] = version[f]]
    /\ UNCHANGED <<clicks, writes, owner, ticket, version, asked, inflight, shown, broken, document, cancels, edits, trouble, outcome, foreign, late, stale, held, merged>>

Again(f) ==
    /\ pc[f] = "turn" /\ Alive(f) /\ RecheckFigure /\ seen[f] # version[f]
    /\ pc' = [pc EXCEPT ![f] = "wait"]
    /\ asked' = [asked EXCEPT ![f] = None]
    /\ UNCHANGED <<clicks, writes, owner, ticket, version, inflight, shown, broken, seen, document, cancels, edits, trouble, outcome, foreign, late, stale, held, merged>>

Write(f) ==
    /\ pc[f] = "turn" /\ Alive(f) /\ (RecheckFigure => seen[f] = version[f]) /\ (WaitRelease => ~held)
    /\ pc' = [pc EXCEPT ![f] = "idle"]
    /\ writes' = [writes EXCEPT ![f] = @ + 1]
    /\ version' = [version EXCEPT ![f] = @ + 1]
    /\ inflight' = [inflight EXCEPT ![f] = version[f] + 1]
    /\ outcome' = [outcome EXCEPT ![f] = "done"]
    /\ foreign' = (foreign \/ document # owner[f])
    /\ late' = (late \/ cancels # ticket[f])
    /\ stale' = (stale \/ seen[f] # version[f])
    /\ merged' = (merged \/ held)
    /\ UNCHANGED <<clicks, owner, ticket, asked, shown, broken, seen, document, cancels, edits, trouble, held>>

\* 写入自带一次重画（setOverrides）。写完发现文字出界：按写后的样子发一次重排，回来时那张图没变才并进同一条历史
Measure(f) ==
    /\ pc[f] = "idle" /\ outcome[f] = "done" /\ Alive(f) /\ shown[f] = version[f]
    /\ pc' = [pc EXCEPT ![f] = "fit"]
    /\ seen' = [seen EXCEPT ![f] = version[f]]
    /\ outcome' = [outcome EXCEPT ![f] = "fitting"]
    /\ UNCHANGED <<clicks, writes, owner, ticket, version, asked, inflight, shown, broken, document, cancels, edits, trouble, foreign, late, stale, held, merged>>

Fit(f) ==
    /\ pc[f] = "fit" /\ Alive(f) /\ (RecheckFigure => seen[f] = version[f]) /\ (WaitRelease => ~held)
    /\ pc' = [pc EXCEPT ![f] = "idle"]
    /\ version' = [version EXCEPT ![f] = @ + 1]
    /\ inflight' = [inflight EXCEPT ![f] = version[f] + 1]
    /\ outcome' = [outcome EXCEPT ![f] = "fitted"]
    /\ foreign' = (foreign \/ document # owner[f])
    /\ late' = (late \/ cancels # ticket[f])
    /\ stale' = (stale \/ seen[f] # version[f])
    /\ merged' = (merged \/ held)
    /\ UNCHANGED <<clicks, writes, owner, ticket, asked, shown, broken, seen, document, cancels, edits, trouble, held>>

End(f, why) ==
    /\ pc' = [pc EXCEPT ![f] = "idle"]
    /\ outcome' = [outcome EXCEPT ![f] = why]
    /\ UNCHANGED <<clicks, writes, owner, ticket, version, asked, inflight, shown, broken, seen, document, cancels, edits, trouble, foreign, late, stale, held, merged>>

Drop(f) == pc[f] # "idle" /\ ~Alive(f) /\ End(f, "dropped")
Unfit(f) == pc[f] = "fit" /\ End(f, "done as is")
Fail(f) == pc[f] = "wait" /\ Alive(f) /\ asked[f] = version[f] /\ broken[f] = version[f] /\ End(f, "failed")

\* 到时限仍没有回音：渲染不在途中，也没有别的事可做
Timeout(f) ==
    /\ Deadline /\ pc[f] = "wait" /\ Alive(f)
    /\ inflight[f] = None /\ shown[f] # version[f] /\ ~MayAsk(f)
    /\ broken[f] # version[f]
    /\ End(f, "failed")

Edit(f) ==
    /\ f = 1 /\ edits < 1
    /\ edits' = edits + 1
    /\ version' = [version EXCEPT ![f] = @ + 1]
    /\ UNCHANGED <<pc, clicks, writes, owner, ticket, asked, inflight, shown, broken, seen, document, cancels, trouble, outcome, foreign, late, stale, held, merged>>

\* 按住拖动：事务一直开着，这时写入会并进它，取消拖动就连套用一起丢。与 Edit 共用一次额度（拖动本身就是一次改动）
Press ==
    /\ ~held /\ edits < 1
    /\ held' = TRUE /\ edits' = edits + 1
    /\ UNCHANGED <<pc, clicks, writes, owner, ticket, version, asked, inflight, shown, broken, seen, document, cancels, trouble, outcome, foreign, late, stale, merged>>

\* 松手：第一张图变了；或拖动被取消、拖的是别的东西，图没变
Release ==
    /\ held /\ held' = FALSE
    /\ version' \in {version, [version EXCEPT ![1] = @ + 1]}
    /\ UNCHANGED <<pc, clicks, writes, owner, ticket, asked, inflight, shown, broken, seen, document, cancels, edits, trouble, outcome, foreign, late, stale, merged>>

Switch ==
    /\ document = 1 /\ document' = 2
    /\ UNCHANGED <<pc, clicks, writes, owner, ticket, version, asked, inflight, shown, broken, seen, cancels, edits, trouble, outcome, foreign, late, stale, held, merged>>

Cancel ==
    /\ cancels = 0 /\ cancels' = 1
    /\ UNCHANGED <<pc, clicks, writes, owner, ticket, version, asked, inflight, shown, broken, seen, document, edits, trouble, outcome, foreign, late, stale, held, merged>>

Work(f) == Ask(f) \/ Read(f) \/ Again(f) \/ Write(f) \/ Fit(f) \/ Unfit(f) \/ Drop(f) \/ Fail(f) \/ Timeout(f)
Reply(f) == Return(f) \/ Error(f) \/ Lose(f)
\* 停在原地总是允许的；该不该停由 Settles 判
Rest == UNCHANGED vars
Next == Rest \/ Switch \/ Cancel \/ Press \/ Release \/ \E f \in Figures : Click(f) \/ Edit(f) \/ Measure(f) \/ Work(f) \/ Reply(f)

Spec == Init /\ [][Next]_vars /\ WF_vars(Release) /\ \A f \in Figures : WF_vars(Work(f)) /\ WF_vars(Reply(f))

OwnDocument == ~foreign
NoWriteAfterCancel == ~late
ExactBasis == ~stale
OwnTransaction == ~merged
\* 收尾那一步真的走得到（反例即见证）
NeverFits == \A f \in Figures : outcome[f] # "fitted"
OncePerClick == \A f \in Figures : writes[f] <= clicks[f]
\* 没出过错、没丢过回音，就不会报「未能读取」
FailsOnlyForCause == \A f \in Figures : outcome[f] = "failed" => trouble[f]
Settles == \A f \in Figures : (pc[f] # "idle") ~> (pc[f] = "idle")
====
