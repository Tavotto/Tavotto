"""把画好的示意图排成「步骤 ▸ 部件」的组（ADR 0223 修订 2026-12-23）。

导出到 Illustrator 里，挪一个部件要连它的名字、引线一起走，所以同组的东西在前后顺序上要挨着。挪前后顺序不许改变画面：
两样东西有重叠，谁压着谁就不能变。放不进组里的（被后画的东西隔开）留在外一层，画面优先。

只看画面上每样东西实际占的地方，不管它是什么。纯标准库。"""

from __future__ import annotations

from collections import Counter

from .drawlabels import Box, overlap

Chain = tuple[str, ...]


def _near(a: list[Box], b: list[Box], pad: float = 0.4) -> bool:
    """两样东西有没有重叠（线有粗细，四周各放宽一点）。"""

    def hull(boxes: list[Box]) -> Box:
        x, y = min(v[0] for v in boxes), min(v[1] for v in boxes)
        return [
            x - pad,
            y - pad,
            max(v[0] + v[2] for v in boxes) - x + 2 * pad,
            max(v[1] + v[3] for v in boxes) - y + 2 * pad,
        ]

    if not a or not b or not overlap(hull(a), hull(b)):
        return False
    whole = hull(b)
    some = [v for v in a if overlap(hull([v]), whole)]
    return any(overlap(hull([v]), w) for v in some for w in b)


def arrange(
    names: list[str],
    chains: dict[str, Chain],
    solid: dict[str, list[Box]],
    needs: dict[str, list[str]],
    loose: set[str],
    count: dict[str, int],
) -> tuple[list[str], dict[str, Chain]]:
    """`names`：现在的前后顺序（先画的在前）；`chains`：想进的组（外 → 内）；`needs`：依附着谁（要排在它后面）；
    `loose`：放不进去时可以退到外一层的（文字、引线、连线）；`count`：每条有几个对象。→ `(新顺序, 实际的组)`。"""
    chains = {n: tuple(chains.get(n, ())) for n in names}
    at = {n: i for i, n in enumerate(names)}
    after: dict[str, list[str]] = {n: [] for n in names}
    for j, b in enumerate(names):
        for a in names[:j]:
            if a in needs.get(b, ()) or _near(solid.get(a, []), solid.get(b, [])):
                after[a].append(b)

    def order(rows: list[str], depth: int) -> list[str]:
        while True:

            def key(n: str) -> tuple:
                c = chains[n]
                return (0, c[depth]) if len(c) > depth else (1, n)

            packs: dict[tuple, list[str]] = {}
            for n in rows:
                packs.setdefault(key(n), []).append(n)
            here = set(rows)
            links = {
                (key(a), key(b), a, b)
                for a in rows
                for b in after[a]
                if b in here and key(a) != key(b)
            }
            left, out = dict(packs), []
            while left:
                held = {b for a, b, *_ in links if a in left}
                free = [k for k in left if k not in held]
                if not free:
                    break
                k = min(free, key=lambda k: at[left[k][0]])
                out.append(left.pop(k))
            if not left:
                done = []
                for pack in out:
                    inner = len(pack) > 1 and len(chains[pack[0]]) > depth
                    done += order(pack, depth + 1) if inner else pack
                return done
            # 互相压着、排不成一前一后：牵扯最多的那条文字 / 连线退到外一层，再排
            stuck = Counter(
                n
                for a, b, *pair in links
                if a in left and b in left
                for n in pair
                if n in loose and len(chains[n]) > depth
            )
            if not stuck:
                return rows  # 部件之间就是交错着的：顺序照旧，组拆成几段
            worst = max(stuck, key=lambda n: (stuck[n], at[n]))
            chains[worst] = chains[worst][:depth]

    done = order(list(names), 0)
    while True:  # 只有一个对象的不另成一组
        size: Counter = Counter()
        for n in done:
            for d in range(len(chains[n])):
                size[chains[n][: d + 1]] += count.get(n, 1)
        lone = next((c for c, k in size.items() if k < 2), None)
        if lone is None:
            return done, chains
        d = len(lone)
        for n in done:
            if chains[n][:d] == lone:
                chains[n] = chains[n][: d - 1] + chains[n][d:]
