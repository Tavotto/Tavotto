//! Kani 证明（`cargo kani`）。输入在给定规模内**任意取值**，不是抽样：
//! 每条的规模写在函数里（几项、几处、几种颜色），规模之外由 `tests/rules.rs` 与前端的随机对拍补。

use crate::plan::{Cell, Item, NONE, Report, Status, one, plan, valid};

struct Run<const I: usize, const N: usize> {
    ok: bool,
    out: [u32; N],
    report: [Report; I],
}

fn run<const I: usize, const N: usize>(
    items: &[Item; I],
    colors: &[u32],
    cells: &[Cell; N],
    deny: &[(u32, u32)],
) -> Run<I, N> {
    let mut out = [0; N];
    let mut report = [Report::default(); I];
    let ok = plan(
        items,
        colors,
        cells,
        deny,
        &mut out,
        &mut [false; N],
        &mut [false; N],
        &mut report,
    );
    Run { ok, out, report }
}

fn any_cell() -> Cell {
    Cell {
        key: kani::any(),
        elem: kani::any(),
        name: kani::any(),
        slot: kani::any(),
        now: kani::any(),
    }
}

/// 三处，字段全任意：可以跨几类元素、乱序、不合约定
fn any_cells() -> [Cell; 3] {
    [any_cell(), any_cell(), any_cell()]
}

/// 同一类元素的四处：够放「两种新颜色 + 两种多出来的颜色」。不同类之间互不影响由 `only_listed_items_are_written` 管
fn one_kind() -> [Cell; 4] {
    let c = || Cell {
        key: 0,
        ..any_cell()
    };
    [c(), c(), c(), c()]
}

fn palette(len: u32) -> Item {
    Item {
        key: 0,
        name: NONE,
        index: 0,
        only: false,
        palette: true,
        start: 0,
        len,
    }
}

fn any_item() -> Item {
    Item {
        key: kani::any(),
        name: kani::any(),
        index: kani::any(),
        only: kani::any(),
        palette: kani::any(),
        start: kani::any(),
        len: kani::any(),
    }
}

fn after<const N: usize>(cells: &[Cell; N], out: &[u32; N]) -> [Cell; N] {
    let mut next = *cells;
    let mut i = 0;
    while i < N {
        if out[i] != NONE {
            next[i].now = out[i];
        }
        i += 1;
    }
    next
}

/// 内核对值与名字只比相等、对次序只比先后，从不做算术（色位例外：同一项里相减，8 个够覆盖 3 处）。
/// 3 处 + 2 色 + 2 项里最多 7 个不同的号，取 8 个就含全部相等关系；公式小一个数量级。
/// 「任何输入都不崩溃」与两条「不合并」仍是全值域
fn small(v: u32) -> bool {
    v < 8 || v == NONE
}

fn small_cells(cells: &[Cell; 3]) {
    for c in cells {
        kani::assume(small(c.key) && small(c.elem) && small(c.name) && small(c.slot) && c.now < 8);
    }
}

fn small_item(it: &Item) {
    kani::assume(small(it.key) && small(it.name) && small(it.index) && it.start < 4 && it.len < 4);
}

/// 不崩溃、不越界、不溢出：**任何**输入都行，合不合约定都一样
#[kani::proof]
#[kani::solver(kissat)]
#[kani::unwind(5)]
fn never_panics() {
    let colors: [u32; 2] = kani::any();
    let deny = [(kani::any(), kani::any())];
    run(&[any_item()], &colors, &any_cells(), &deny);
}

/// 前面的项把工作区留成**任何**样子，下一项都不崩溃：连同上一条，对任意多项成立
#[kani::proof]
#[kani::solver(kissat)]
#[kani::unwind(5)]
fn next_item_never_panics() {
    let items = [any_item()];
    let colors: [u32; 2] = kani::any();
    let cells = any_cells();
    kani::assume(valid(&items, &colors, &cells));
    let deny = [(kani::any(), kani::any())];
    let (mut out, mut owned, mut scope): ([u32; 3], [bool; 3], [bool; 3]) = kani::any();
    one(
        0, &items, &colors, &cells, &deny, &mut out, &mut owned, &mut scope,
    );
}

/// 不同的颜色绝不合并成一种：配色里的颜色互不相同时，原来不同的两格，套用后仍然不同。
/// 能分到颜色的格，结果就是配色里按次序的那一种
fn palette_keeps_colours_apart(len: u32) {
    let colors: [u32; 2] = kani::any();
    kani::assume(colors[0] != colors[1]);
    let cells = one_kind();
    let r = run(&[palette(len)], &colors, &cells, &[]);
    if r.ok {
        let next = after(&cells, &r.out);
        let (a, b): (usize, usize) = (kani::any(), kani::any());
        kani::assume(a < 4 && b < 4);
        // 同一格的几处本来就要同色，只比较不同的格
        if cells[a].slot != cells[b].slot && cells[a].now != cells[b].now {
            assert!(next[a].now != next[b].now);
        }
        let k = cells[a].slot - cells[0].slot;
        if r.report[0].status == Status::Applied && k < len {
            assert!(next[a].now == colors[k as usize]);
        }
    }
}

#[kani::proof]
#[kani::solver(kissat)]
#[kani::unwind(6)]
fn one_colour_never_merges() {
    palette_keeps_colours_apart(1);
}

#[kani::proof]
#[kani::solver(kissat)]
#[kani::unwind(6)]
fn two_colours_never_merge() {
    palette_keeps_colours_apart(2);
}

/// 样式刷里没有的项不改；目标图拒绝的值不写；没对上（或撞色避不开）的项一处都不写
#[kani::proof]
#[kani::solver(kissat)]
#[kani::unwind(5)]
fn only_listed_items_are_written() {
    let item = any_item();
    let colors: [u32; 2] = kani::any();
    let deny = [(0u32, kani::any())];
    let cells = any_cells();
    small_cells(&cells);
    small_item(&item);
    kani::assume(colors[0] < 8 && colors[1] < 8 && deny[0].1 < 4);
    let r = run(&[item], &colors, &cells, &deny);
    if r.ok {
        let i: usize = kani::any();
        kani::assume(i < 3);
        if r.out[i] != NONE {
            assert!(cells[i].key == item.key);
            assert!(deny[0].1 as usize != i);
            assert!(r.out[i] != cells[i].now);
            assert!(matches!(
                r.report[0].status,
                Status::Applied | Status::ByOrder
            ));
        }
    }
}

/// 写下的值只会来自样式刷，或这张图上同一类元素原有的颜色——不凭空造值
#[kani::proof]
#[kani::solver(kissat)]
#[kani::unwind(5)]
fn values_are_never_invented() {
    let item = any_item();
    let colors: [u32; 2] = kani::any();
    let cells = any_cells();
    small_cells(&cells);
    small_item(&item);
    kani::assume(colors[0] < 8 && colors[1] < 8);
    let r = run(&[item], &colors, &cells, &[]);
    if r.ok {
        let i: usize = kani::any();
        kani::assume(i < 3);
        let v = r.out[i];
        if v != NONE {
            let k = item.key;
            let mine = |j: usize| cells[j].key == k && cells[j].now == v;
            let from_brush = colors[0] == v || colors[1] == v;
            assert!(from_brush || (item.palette && (mine(0) || mine(1) || mine(2))));
        }
    }
}

/// 重复套用不变（配色）
#[kani::proof]
#[kani::solver(kissat)]
#[kani::unwind(6)]
fn palette_twice_changes_nothing_more() {
    let colors: [u32; 2] = kani::any();
    let cells = one_kind();
    let items = [palette(2)];
    let r = run(&items, &colors, &cells, &[]);
    if r.ok {
        let next = after(&cells, &r.out);
        let again = run(&items, &colors, &next, &[]);
        let i: usize = kani::any();
        kani::assume(i < 4);
        assert!(again.ok && again.out[i] == NONE);
    }
}

/// 重复套用不变（两项任意搭配：配色 / 统一 / 只对某一个，含目标图拒绝的值）
#[kani::proof]
#[kani::solver(kissat)]
#[kani::unwind(5)]
fn any_two_items_twice_change_nothing_more() {
    let mine = || Item {
        key: 0,
        ..any_item()
    };
    let items = [mine(), mine()];
    let colors: [u32; 2] = kani::any();
    let deny = [(kani::any(), kani::any())];
    let c = one_kind();
    let cells = [c[0], c[1], c[2]];
    small_cells(&cells);
    small_item(&items[0]);
    small_item(&items[1]);
    kani::assume(colors[0] < 8 && colors[1] < 8 && deny[0].0 < 3 && deny[0].1 < 4);
    let r = run(&items, &colors, &cells, &deny);
    if r.ok {
        let next = after(&cells, &r.out);
        let again = run(&items, &colors, &next, &deny);
        let i: usize = kani::any();
        kani::assume(i < 3);
        assert!(again.ok && again.out[i] == NONE);
    }
}
