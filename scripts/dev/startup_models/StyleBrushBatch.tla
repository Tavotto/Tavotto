---- MODULE StyleBrushBatch ----
\* 样式刷套用到整张画布 / 整份排版（ADR 0250 第 3 期）：两张图逐张读，全部读到或读不到之后一起写。
\* 期间图可以被改动或按住拖动、渲染可以出错或没有回音、可以换文档、按 Esc。单张图的读取细节在 StyleBrush.tla。
\* 产品侧：web/src/store/brushStore.ts 的 applyBrushToAll。
EXTENDS Naturals

CONSTANTS CheckDocument, CheckCancel, Recheck, WaitRelease, AllAtOnce, SkipBroken, Deadline

Figures == {1, 2}
None == 99

VARIABLES pc, version, seen, reply, failed, written, document, cancelled, edits, held, foreign, late, stale, merged
vars == <<pc, version, seen, reply, failed, written, document, cancelled, edits, held, foreign, late, stale, merged>>

Init ==
    /\ pc = "read"
    /\ version = [f \in Figures |-> 0]
    /\ seen = [f \in Figures |-> None]
    /\ reply = [f \in Figures |-> "ok"]
    /\ failed = [f \in Figures |-> FALSE]
    /\ written = [f \in Figures |-> FALSE]
    /\ document = 1
    /\ cancelled = FALSE
    /\ edits = 0
    /\ held = FALSE
    /\ foreign = FALSE /\ late = FALSE /\ stale = FALSE /\ merged = FALSE

Alive == (CheckDocument => document = 1) /\ (CheckCancel => ~cancelled)
\* 这张图不必再读：读不到，或读到的就是此刻这一版
Settled(f) == failed[f] \/ (IF Recheck THEN seen[f] = version[f] ELSE seen[f] # None)

Read(f) ==
    /\ pc = "read" /\ Alive /\ ~Settled(f) /\ reply[f] = "ok"
    /\ seen' = [seen EXCEPT ![f] = version[f]]
    /\ UNCHANGED <<pc, version, reply, failed, written, document, cancelled, edits, held, foreign, late, stale, merged>>

\* 渲染出错，或一直没有回音、到了时限：记下这张，继续别的
GiveUp(f) ==
    /\ pc = "read" /\ Alive /\ ~Settled(f)
    /\ (reply[f] = "error" /\ SkipBroken) \/ (reply[f] = "lost" /\ Deadline)
    /\ failed' = [failed EXCEPT ![f] = TRUE]
    /\ UNCHANGED <<pc, version, seen, reply, written, document, cancelled, edits, held, foreign, late, stale, merged>>

Note(fs) ==
    /\ foreign' = (foreign \/ document # 1)
    /\ late' = (late \/ cancelled)
    /\ stale' = (stale \/ \E f \in fs : seen[f] # version[f])
    /\ merged' = (merged \/ held)

WriteAll ==
    /\ AllAtOnce /\ pc = "read" /\ Alive /\ (WaitRelease => ~held)
    /\ \A f \in Figures : Settled(f)
    /\ LET fs == {f \in Figures : ~failed[f]} IN
        /\ written' = [f \in Figures |-> f \in fs]
        /\ version' = [f \in Figures |-> IF f \in fs THEN version[f] + 1 ELSE version[f]]
        /\ Note(fs)
    /\ pc' = "done"
    /\ UNCHANGED <<seen, reply, failed, document, cancelled, edits, held>>

\* 反例：读到一张写一张
WriteOne(f) ==
    /\ ~AllAtOnce /\ pc = "read" /\ Alive /\ ~held /\ ~written[f] /\ ~failed[f] /\ seen[f] = version[f]
    /\ written' = [written EXCEPT ![f] = TRUE]
    /\ Note({f})
    /\ pc' = IF \A g \in Figures \ {f} : written[g] \/ failed[g] THEN "done" ELSE "read"
    /\ UNCHANGED <<version, seen, reply, failed, document, cancelled, edits, held>>

Drop ==
    /\ pc = "read" /\ ~Alive
    /\ pc' = "dropped"
    /\ UNCHANGED <<version, seen, reply, failed, written, document, cancelled, edits, held, foreign, late, stale, merged>>

Trouble(f, what) ==
    /\ pc = "read" /\ reply = [g \in Figures |-> "ok"]
    /\ reply' = [reply EXCEPT ![f] = what]
    /\ UNCHANGED <<pc, version, seen, failed, written, document, cancelled, edits, held, foreign, late, stale, merged>>

Edit(f) ==
    /\ edits < 2 /\ ~held
    /\ edits' = edits + 1
    /\ version' = [version EXCEPT ![f] = @ + 1]
    /\ UNCHANGED <<pc, seen, reply, failed, written, document, cancelled, held, foreign, late, stale, merged>>

Press ==
    /\ ~held /\ edits < 2
    /\ held' = TRUE /\ edits' = edits + 1
    /\ UNCHANGED <<pc, version, seen, reply, failed, written, document, cancelled, foreign, late, stale, merged>>

\* 松手：图变了；或拖动被取消、图没变
Release ==
    /\ held /\ held' = FALSE
    /\ version' \in {version, [version EXCEPT ![1] = @ + 1]}
    /\ UNCHANGED <<pc, seen, reply, failed, written, document, cancelled, edits, foreign, late, stale, merged>>

Switch ==
    /\ document = 1 /\ document' = 2
    /\ UNCHANGED <<pc, version, seen, reply, failed, written, cancelled, edits, held, foreign, late, stale, merged>>

Cancel ==
    /\ ~cancelled /\ cancelled' = TRUE
    /\ UNCHANGED <<pc, version, seen, reply, failed, written, document, edits, held, foreign, late, stale, merged>>

Work == WriteAll \/ Drop \/ \E f \in Figures : Read(f) \/ GiveUp(f) \/ WriteOne(f)
Next == UNCHANGED vars \/ Work \/ Press \/ Release \/ Switch \/ Cancel
        \/ \E f \in Figures : Edit(f) \/ Trouble(f, "error") \/ Trouble(f, "lost")

Spec == Init /\ [][Next]_vars /\ WF_vars(Release) /\ WF_vars(Work)

OwnDocument == ~foreign
NoWriteAfterCancel == ~late
ExactBasis == ~stale
OwnTransaction == ~merged
\* 写之前停下，一张都没有动
NothingHalfDone == pc = "dropped" => \A f \in Figures : ~written[f]
\* 有一张读不到时，另一张照样写得成（反例即见证）
NeverPartial == ~(pc = "done" /\ \E f \in Figures : failed[f] /\ \E g \in Figures : written[g])
Settles == (pc = "read") ~> (pc # "read")
====
