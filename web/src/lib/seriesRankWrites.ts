import { effectiveOverrideIndex } from './effectiveOverride'

type Write = { gid: string; prop: string; value: unknown }

/**
 * In a discrete plot stack moving one series displaces its neighbours. Preserve
 * the new positions of any neighbours the user has already moved. Unedited
 * series keep their relative order and have no override of their own.
 *
 * The manifest only supplies immutable group membership and source order. Read
 * all moves from the document, including edits still waiting for a render.
 */
export function seriesRankWrites(orders: string[][][], current: readonly Write[], writes: Write[]): Write[] {
  let result = writes
  for (const groups of orders) {
    const index = new Map(groups.flatMap((g, i) => g.map(id => [id, i] as const)))
    const matches = (p: Write) => p.prop === 'zorder' && index.has(p.gid)
    const edits = writes.filter(matches)
    if (!edits.length || edits.some(p => !Number.isFinite(p.value))) continue

    const rank = (p: Write) => Math.max(1, Math.min(groups.length, Math.round(p.value as number)))
    const moved = new Map<number, Write>()
    for (const [i, p] of current.entries()) {
      if (!matches(p) || !Number.isFinite(p.value) || effectiveOverrideIndex(current, p.gid, p.prop) !== i) continue
      const group = index.get(p.gid)!
      moved.delete(group)
      moved.set(group, p)
    }
    const source = groups.map((_, i) => i)
    const slots = new Map([...moved].map(([i, p]) => [rank(p), i]))
    const free = source.filter(i => !moved.has(i))
    let next = 0
    const distinct = slots.size === moved.size
    const order = distinct ? source.map(i => slots.get(i + 1) ?? free[next++]!) : source
    // After importing a raw batch with collisions, replay its insertion order.
    for (const p of distinct ? edits : [...moved.values(), ...edits]) {
      const group = index.get(p.gid)!
      order.splice(order.indexOf(group), 1)
      order.splice(rank(p) - 1, 0, group)
      moved.set(group, p)
    }
    result = result.filter(p => !matches(p))
    for (const [group, p] of moved) {
      const value = order.indexOf(group) + 1
      if (p.value !== value || edits.includes(p)) result.push({ ...p, value })
    }
  }
  return result
}
