----------------------- MODULE VisualConsistency -----------------------
EXTENDS Naturals, FiniteSets
\* Finite model of ownership and publication in renderStore. One project
\* view, two keys ("edits" and "copy"), one active transport per key.
\* n is the identity of the RESPONSE, not rev (which can repeat).
\* A cancelled transport can still finish after another request is issued.
CONSTANTS MaxSends, MaxSwitches, RejectIncomplete, CheckOwner, CheckRelease, OrderLatest
VARIABLES sent, epoch, pending, slot, cache, latest
vars == <<sent,epoch,pending,slot,cache,latest>>
Keys == {"edits", "copy"}
Nothing == [image |-> 0, geometry |-> 0, owner |-> 0,
            raster |-> FALSE, authoritative |-> FALSE]
EmptySlots == [k \in Keys |-> 0]
EmptyCache == [k \in Keys |-> Nothing]
Init == /\ sent = 0 /\ epoch = 0 /\ pending = {}
        /\ slot = EmptySlots /\ cache = EmptyCache /\ latest = 0

Issue(k) ==
   /\ sent < MaxSends /\ slot[k] = 0
   /\ sent' = sent+1
   /\ pending' = pending \cup {[key |-> k, n |-> sent+1, owner |-> epoch]}
   /\ slot' = [slot EXCEPT ![k] = sent+1]
   /\ UNCHANGED <<epoch,cache,latest>>

\* Invalidate before abort. Even A -> B -> A cannot resurrect a request.
Switch ==
   /\ epoch < MaxSwitches
   /\ epoch' = epoch + 1 /\ slot' = EmptySlots /\ cache' = EmptyCache /\ latest' = 0
   /\ UNCHANGED <<sent,pending>>

\* Vector and hybrid responses must include the SVG, even with no explicit
\* preview field. Raster has its own later PNG admission protocol, out of scope.
\* On a detected malformed response the old frame may stay visible, read only.
Publish(r,mode) ==
   LET old == cache[r.key]
   IN IF mode = "missing" /\ RejectIncomplete
      THEN [old EXCEPT !.authoritative = FALSE]
      ELSE [image |-> CASE mode = "missing" -> old.image
                           [] mode = "raster" -> 0
                           [] OTHER -> r.n,
            geometry |-> r.n, owner |-> r.owner,
            raster |-> mode = "raster", authoritative |-> TRUE]

Finish(r,mode) ==
   LET own == r.owner = epoch /\ slot[r.key] = r.n
   IN /\ pending' = pending \ {r}
      /\ slot' = IF own \/ ~CheckRelease
                 THEN [slot EXCEPT ![r.key] = 0] ELSE slot
      /\ cache' = IF own \/ ~CheckOwner
                  THEN [cache EXCEPT ![r.key] = Publish(r,mode)] ELSE cache
      \* Both variants can have consumers. A late completion may populate its
      \* own cache entry but must not replace a newer file-level fallback.
      /\ latest' = IF own /\ (mode # "missing" \/ ~RejectIncomplete)
                        /\ (r.n >= latest \/ ~OrderLatest)
                   THEN r.n ELSE latest
      /\ UNCHANGED <<sent,epoch>>

Step == Switch \/ (\E k \in Keys : Issue(k)) \/
        (\E r \in pending, m \in {"vector", "missing", "raster"} : Finish(r,m))
Next == Step \/ (~ENABLED Step /\ UNCHANGED vars)
Spec == Init /\ [][Next]_vars /\ WF_vars(Step)

Paired == \A k \in Keys : LET v == cache[k] IN
    (v.authoritative /\ v.image # 0) => v.image = v.geometry
HasRepresentation == \A k \in Keys : LET v == cache[k] IN
    v.authoritative => IF v.raster THEN v.image = 0 ELSE v.image # 0
CurrentOwner == \A k \in Keys : cache[k].authoritative => cache[k].owner = epoch
NoRollback == \A k \in Keys : cache[k].authoritative => cache[k].geometry <= latest
StillOwnsSlot == \A r \in pending : r.owner = epoch => slot[r.key] = r.n
NoOrphans == \A k \in Keys : slot[k] # 0 =>
    [owner |-> epoch, key |-> k, n |-> slot[k]] \in pending
Drained == <>(sent = MaxSends /\ pending = {} /\ slot = EmptySlots)
=========================================================================
