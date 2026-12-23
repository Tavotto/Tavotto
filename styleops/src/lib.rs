//! 样式刷的套用规则内核（ADR 0250）。规则在 [`plan`]，证明在 `proofs.rs`（Kani），这里只管搬数据。
//!
//! # 编码（全是 u32）
//!
//! 输入 `[项数, 颜色数, 处数, 拒绝数, 项(key, name, index, start, len, 标志)*, 颜色*, 处(key, elem, name, slot, now)*, 拒绝(项, 处)*]`，
//! 标志位 0 = 配色、位 1 = 只对某一个。输出 `[每处写成的值*, 每项(status, extra)*]`，不写 = `u32::MAX`。
//! 返回输出长度；0 = 输入不合约定（前端当作没有结果，一处都不写）。

pub mod plan;
#[cfg(kani)]
mod proofs;

use plan::{Cell, Item, Report, plan};
use std::cell::RefCell;

/// ABI 改了这里加一，前端 `STYLEOPS_ABI` 同步改
pub const ABI_VERSION: u32 = 1;

thread_local! {
    static OUT: RefCell<Vec<u32>> = const { RefCell::new(Vec::new()) };
}

/// 解码 → 计划 → 编码
pub fn run(input: &[u32]) -> Option<Vec<u32>> {
    let (head, rest) = input.split_at_checked(4)?;
    let [ni, nc, ne, nd] = [head[0], head[1], head[2], head[3]].map(|n| n as usize);
    let (items, rest) = rest.split_at_checked(ni.checked_mul(6)?)?;
    let (colors, rest) = rest.split_at_checked(nc)?;
    let (cells, rest) = rest.split_at_checked(ne.checked_mul(5)?)?;
    if rest.len() != nd.checked_mul(2)? {
        return None;
    }
    if items.chunks_exact(6).any(|i| i[5] > 3) {
        return None;
    }
    let items: Vec<Item> = items
        .chunks_exact(6)
        .map(|i| Item {
            key: i[0],
            name: i[1],
            index: i[2],
            start: i[3],
            len: i[4],
            palette: i[5] & 1 != 0,
            only: i[5] & 2 != 0,
        })
        .collect();
    let cells: Vec<Cell> = cells
        .chunks_exact(5)
        .map(|c| Cell {
            key: c[0],
            elem: c[1],
            name: c[2],
            slot: c[3],
            now: c[4],
        })
        .collect();
    let deny: Vec<(u32, u32)> = rest.chunks_exact(2).map(|d| (d[0], d[1])).collect();
    let mut out = vec![0; ne];
    let mut report = vec![Report::default(); ni];
    if !plan(
        &items,
        colors,
        &cells,
        &deny,
        &mut out,
        &mut vec![false; ne],
        &mut vec![false; ne],
        &mut report,
    ) {
        return None;
    }
    out.extend(report.iter().flat_map(|r| [r.status as u32, r.extra]));
    Some(out)
}

// ---- C ABI（只在这一段用 unsafe） ----

#[unsafe(no_mangle)]
pub extern "C" fn abi_version() -> u32 {
    ABI_VERSION
}

/// 给前端写输入用的缓冲区（`n` 个 u32）；用完调 [`dealloc`]
#[unsafe(no_mangle)]
pub extern "C" fn alloc(n: usize) -> *mut u32 {
    let mut v = vec![0u32; n.max(1)];
    let p = v.as_mut_ptr();
    std::mem::forget(v);
    p
}

/// # Safety
/// `p` / `n` 必须来自同一次 [`alloc`]，且只释放一次。
#[unsafe(no_mangle)]
pub unsafe extern "C" fn dealloc(p: *mut u32, n: usize) {
    let n = n.max(1);
    unsafe { drop(Vec::from_raw_parts(p, n, n)) }
}

/// 上一次计算的结果（长度是那次的返回值）
#[unsafe(no_mangle)]
pub extern "C" fn out_ptr() -> *const u32 {
    OUT.with(|o| o.borrow().as_ptr())
}

/// # Safety
/// `p` 指向 `n` 个可读的 u32（来自 [`alloc`]）。
#[unsafe(no_mangle)]
pub unsafe extern "C" fn plan_brush(p: *const u32, n: usize) -> usize {
    if p.is_null() {
        return 0;
    }
    let Some(v) = run(unsafe { std::slice::from_raw_parts(p, n) }) else {
        return 0;
    };
    let len = v.len();
    OUT.with(|o| *o.borrow_mut() = v);
    len
}
