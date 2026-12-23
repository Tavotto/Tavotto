//! 规则的例子，外加小范围**穷举**：Kani 之外的第二条独立证据，普通 `cargo test` 就能跑。
use tavotto_styleops::plan::{Cell, Item, NONE, Report, Status, plan};

fn run(
    items: &[Item],
    colors: &[u32],
    cells: &[Cell],
    deny: &[(u32, u32)],
) -> (Vec<u32>, Vec<Report>) {
    let n = cells.len();
    let (mut out, mut rep) = (vec![0; n], vec![Report::default(); items.len()]);
    assert!(plan(
        items,
        colors,
        cells,
        deny,
        &mut out,
        &mut vec![false; n],
        &mut vec![false; n],
        &mut rep
    ));
    (out, rep)
}
fn after(cells: &[Cell], out: &[u32]) -> Vec<Cell> {
    cells
        .iter()
        .zip(out)
        .map(|(c, &v)| Cell {
            now: if v == NONE { c.now } else { v },
            ..*c
        })
        .collect()
}
fn slots(now: &[u32]) -> Vec<Cell> {
    now.iter()
        .enumerate()
        .map(|(i, &now)| Cell {
            key: 1,
            elem: i as u32,
            name: 100 + i as u32,
            slot: i as u32,
            now,
        })
        .collect()
}
fn palette(len: u32) -> Item {
    Item {
        key: 1,
        name: NONE,
        index: 0,
        only: false,
        palette: true,
        start: 0,
        len,
    }
}
fn only(name: u32, index: u32, start: u32) -> Item {
    Item {
        key: 1,
        name,
        index,
        only: true,
        palette: false,
        start,
        len: 1,
    }
}
fn finals(cells: &[Cell], out: &[u32]) -> Vec<u32> {
    after(cells, out).iter().map(|c| c.now).collect()
}

#[test]
fn colours_map_one_to_one_and_the_rest_stay() {
    let cells = slots(&[1, 2, 3, 4]);
    let (out, rep) = run(&[palette(2)], &[8, 9], &cells, &[]);
    assert_eq!(finals(&cells, &out), [8, 9, 3, 4]);
    assert_eq!(
        rep[0],
        Report {
            status: Status::Applied,
            extra: 2
        }
    );
}

#[test]
fn a_leftover_colour_that_collides_takes_a_freed_one() {
    // 第 3 格原来就是 8，新配色的第 1 种也是 8：不许并成一种，让它用腾出来的 1
    let cells = slots(&[1, 2, 8]);
    let (out, _) = run(&[palette(2)], &[8, 9], &cells, &[]);
    assert_eq!(finals(&cells, &out), [8, 9, 1]);
}

#[test]
fn an_unavoidable_collision_writes_nothing() {
    // 前两格同为 1，只腾得出一种颜色，却有 8、9 两种撞上
    let cells = slots(&[1, 1, 8, 9]);
    let (out, rep) = run(&[palette(2)], &[8, 9], &cells, &[]);
    assert_eq!(out, [NONE; 4]);
    assert_eq!(rep[0].status, Status::Clash);
}

#[test]
fn a_named_item_wins_over_all_and_falls_back_to_order() {
    let cells = slots(&[1, 2, 3]);
    let all = Item {
        palette: false,
        len: 1,
        start: 0,
        ..palette(1)
    };
    let (out, rep) = run(&[only(101, 0, 1), all], &[7, 5], &cells, &[]);
    assert_eq!(finals(&cells, &out), [7, 5, 7]);
    assert_eq!(rep[0].status, Status::Applied);
    let (out, rep) = run(&[only(999, 2, 0)], &[7], &cells, &[]);
    assert_eq!(finals(&cells, &out), [1, 2, 7]);
    assert_eq!(rep[0].status, Status::ByOrder);
    assert_eq!(
        run(&[only(999, 9, 0)], &[7], &cells, &[]).1[0].status,
        Status::Missed
    );
}

#[test]
fn refused_and_broken_input_write_nothing() {
    let cells = slots(&[1, 2]);
    let all = Item {
        palette: false,
        len: 1,
        ..palette(1)
    };
    assert_eq!(run(&[all], &[7], &cells, &[(0, 1)]).0, [7, NONE]);
    assert_eq!(
        run(&[palette(2)], &[7, 8], &cells, &[(0, 1)]).0,
        [NONE, NONE]
    );
    assert!(tavotto_styleops::run(&[]).is_none());
    assert!(tavotto_styleops::run(&[u32::MAX; 4]).is_none());
    assert!(tavotto_styleops::run(&[1, 0, 0, 0, 0, 0, 0, 0, 1, 0]).is_none());
}

/// 五个色位、五种颜色、长度 1–3 的全部配色：不同的颜色不合并、重复套用不变
#[test]
fn exhaustive_palettes_keep_colours_apart_and_are_idempotent() {
    let mut clashes = 0;
    for code in 0..5u32.pow(5) {
        let now: Vec<u32> = (0..5).map(|k| code / 5u32.pow(k) % 5).collect();
        let cells = slots(&now);
        for len in 1..=3u32 {
            for pc in 0..5u32.pow(len) {
                let colors: Vec<u32> = (0..len).map(|k| pc / 5u32.pow(k) % 5).collect();
                let items = [palette(len)];
                let (out, rep) = run(&items, &colors, &cells, &[]);
                let next = after(&cells, &out);
                clashes += (rep[0].status == Status::Clash) as u32;
                assert!(
                    run(&items, &colors, &next, &[])
                        .0
                        .iter()
                        .all(|&v| v == NONE),
                    "{now:?} {colors:?}"
                );
                let distinct = (0..colors.len()).all(|a| !colors[..a].contains(&colors[a]));
                if distinct {
                    for a in 0..5 {
                        for b in 0..a {
                            assert!(
                                now[a] == now[b] || next[a].now != next[b].now,
                                "{now:?} {colors:?}"
                            );
                        }
                    }
                }
            }
        }
    }
    assert!(clashes > 0);
}

/// 三处、两项的全部搭配（同类全部 / 只对某一个 × 单值 / 配色 × 有没有被拒绝的值）：再套一次不变。
/// 反例来自 Kani：撞色的项不写却放开了自己的范围，后面的项改掉颜色，第二次它又写得进去了
#[test]
fn exhaustive_pairs_of_items_are_idempotent() {
    const SHAPES: [[(u32, u32); 3]; 5] = [
        [(0, 0), (0, 0), (0, 1)],
        [(0, 0), (0, 1), (0, 1)],
        [(0, 0), (1, 1), (2, 2)],
        [(0, 0), (0, 1), (1, 2)],
        [(0, 0), (1, 1), (1, 2)],
    ];
    let mut kinds = vec![];
    for only in [false, true] {
        for index in 0..if only { 3 } else { 1 } {
            for (palette, start, len) in [
                (false, 0, 1),
                (false, 1, 1),
                (true, 0, 1),
                (true, 1, 1),
                (true, 0, 2),
            ] {
                kinds.push(Item {
                    key: 1,
                    name: NONE,
                    index,
                    only,
                    palette,
                    start,
                    len,
                });
            }
        }
    }
    let mut clashes = 0u32;
    for shape in SHAPES {
        for now in 0..27u32 {
            let cells: Vec<Cell> = (0..3)
                .map(|k| Cell {
                    key: 1,
                    elem: shape[k].0,
                    name: NONE,
                    slot: shape[k].1,
                    now: now / 3u32.pow(k as u32) % 3,
                })
                .collect();
            for a in &kinds {
                for b in &kinds {
                    for c in 0..16u32 {
                        for d in 0..7u32 {
                            let deny = if d == 6 { vec![] } else { vec![(d / 3, d % 3)] };
                            let (items, colors) = ([*a, *b], [c % 4, c / 4]);
                            let (out, rep) = run(&items, &colors, &cells, &deny);
                            clashes += rep.iter().any(|r| r.status == Status::Clash) as u32;
                            let again = run(&items, &colors, &after(&cells, &out), &deny).0;
                            assert!(
                                again.iter().all(|&v| v == NONE),
                                "{shape:?} {now} {items:?} {colors:?} {deny:?}"
                            );
                        }
                    }
                }
            }
        }
    }
    assert!(clashes > 0);
}
