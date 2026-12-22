//! Kani 证明（`cargo kani`）。输入在给定规模内**任意取值**，不是抽样：
//! 每条的规模写在函数里（几项、几处、几种颜色），规模之外由 `tests/rules.rs` 与前端的随机对拍补。

use crate::plan::{Cell, Item, NONE, Report, Status, plan};

const N: usize = 4;

struct Run<const I: usize> {
    ok: bool,
    out: [u32; N],
    report: [Report; I],
}

fn run<const I: usize>(
    items: &[Item; I],
    colors: &[u32],
    cells: &[Cell; N],
    deny: &[(u32, u32)],
) -> Run<I> {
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

fn any_cells() -> [Cell; N] {
    [any_cell(), any_cell(), any_cell(), any_cell()]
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

fn after(cells: &[Cell; N], out: &[u32; N]) -> [Cell; N] {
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

/// 不崩溃、不越界、不溢出：**任何**输入都行，合不合约定都一样
#[kani::proof]
#[kani::unwind(6)]
fn never_panics() {
    let colors: [u32; 2] = kani::any();
    let deny = [(kani::any(), kani::any())];
    run(&[any_item(), any_item()], &colors, &any_cells(), &deny);
}

/// 不同的颜色绝不合并成一种：配色里的颜色互不相同时，原来不同的两处，套用后仍然不同
#[kani::proof]
#[kani::unwind(6)]
fn different_colours_never_merge() {
    let item = Item {
        only: false,
        palette: true,
        ..any_item()
    };
    let colors: [u32; 2] = kani::any();
    kani::assume(colors[0] != colors[1]);
    let cells = any_cells();
    let r = run(&[item], &colors, &cells, &[]);
    if r.ok {
        let next = after(&cells, &r.out);
        let (a, b): (usize, usize) = (kani::any(), kani::any());
        kani::assume(a < N && b < N);
        // 同一格的几处本来就要同色；只比较不同格、同一类
        kani::assume(cells[a].key == cells[b].key && cells[a].slot != cells[b].slot);
        assert!(cells[a].now == cells[b].now || next[a].now != next[b].now);
    }
}

/// 样式刷里没有的项不改；目标图拒绝的值不写；没对上（或撞色避不开）的项一处都不写
#[kani::proof]
#[kani::unwind(6)]
fn only_listed_items_are_written() {
    let item = any_item();
    let colors: [u32; 2] = kani::any();
    let deny = [(0u32, kani::any())];
    let cells = any_cells();
    let r = run(&[item], &colors, &cells, &deny);
    if r.ok {
        let i: usize = kani::any();
        kani::assume(i < N);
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
#[kani::unwind(6)]
fn values_are_never_invented() {
    let item = any_item();
    let colors: [u32; 2] = kani::any();
    let cells = any_cells();
    let r = run(&[item], &colors, &cells, &[]);
    if r.ok {
        let i: usize = kani::any();
        kani::assume(i < N);
        let v = r.out[i];
        if v != NONE {
            let k = item.key;
            let mine = |j: usize| cells[j].key == k && cells[j].now == v;
            let from_brush = colors[0] == v || colors[1] == v;
            assert!(from_brush || (item.palette && (mine(0) || mine(1) || mine(2) || mine(3))));
        }
    }
}

/// 重复套用不变：两项任意搭配（配色 / 统一 / 只对某一个），再套一次什么都不写
#[kani::proof]
#[kani::unwind(6)]
fn applying_twice_changes_nothing_more() {
    let items = [any_item(), any_item()];
    let colors: [u32; 2] = kani::any();
    let deny = [(kani::any(), kani::any())];
    let cells = any_cells();
    let r = run(&items, &colors, &cells, &deny);
    if r.ok {
        let next = after(&cells, &r.out);
        let again = run(&items, &colors, &next, &deny);
        assert!(again.ok);
        let i: usize = kani::any();
        kani::assume(i < N);
        assert!(again.out[i] == NONE);
    }
}

/// 配色按次序一一对应：分到颜色的那一格，结果就是配色里的那一种
#[kani::proof]
#[kani::unwind(6)]
fn palettes_map_in_order() {
    let item = Item {
        only: false,
        palette: true,
        start: 0,
        len: 2,
        ..any_item()
    };
    let colors: [u32; 2] = kani::any();
    let cells = any_cells();
    let r = run(&[item], &colors, &cells, &[]);
    if r.ok && r.report[0].status == Status::Applied {
        let next = after(&cells, &r.out);
        let i: usize = kani::any();
        kani::assume(i < N && cells[i].key == item.key);
        let mut first = 0;
        while cells[first].key != item.key {
            first += 1;
        }
        let k = (cells[i].slot - cells[first].slot) as usize;
        if k < 2 {
            assert!(next[i].now == colors[k]);
        }
    }
}
