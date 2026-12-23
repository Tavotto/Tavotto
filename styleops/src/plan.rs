//! 套用规则。纯函数、不分配内存、不认识颜色和字号——值在前端先编成整数号（同值同号），这里只决定
//! **哪一处写成哪个号**。要保证的性质写在 `proofs.rs`，由 Kani 逐条证明。

/// 不写；也用作「没有」（没有色位、没有名字）
pub const NONE: u32 = u32::MAX;

/// 目标图上能写的一处。按 `(key, elem, slot)` 升序排好
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Cell {
    /// 角色 + 属性（「曲线的线宽」是一个 key）
    pub key: u32,
    /// 这个 key 之下的第几个元素
    pub elem: u32,
    /// 元素名的号；同名同号
    pub name: u32,
    /// 色位：「各用一种颜色」的第几格；不是配色属性 = `NONE`。同一格可以有几处（同色的几根柱子）
    pub slot: u32,
    /// 此刻的值
    pub now: u32,
}

/// 样式刷里的一项
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Item {
    pub key: u32,
    /// 只对某一个元素：它在来源图上的名字与次序；`NONE` 名字 = 没有名字
    pub name: u32,
    pub index: u32,
    pub only: bool,
    /// 配色：`colors[start..start+len]` 按色位一一对应；否则 `len == 1`，全部写成这一个值
    pub palette: bool,
    pub start: u32,
    pub len: u32,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Default)]
pub struct Report {
    pub status: Status,
    /// 目标图比配色多出来、没有分到新颜色的色位数
    pub extra: u32,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Default)]
#[repr(u32)]
pub enum Status {
    /// 目标图上没有对应的地方
    #[default]
    Missed = 0,
    Applied = 1,
    /// 没有同名元素，按次序对应的
    ByOrder = 2,
    /// 写了就会把两种不同的颜色变成一种，整项不写
    Clash = 3,
}

/// 输入合不合约定；不合就整份不算（调用方当作没有结果）
pub fn valid(items: &[Item], colors: &[u32], cells: &[Cell]) -> bool {
    let mut i = 0;
    while i < items.len() {
        let it = &items[i];
        let Some(end) = it.start.checked_add(it.len) else {
            return false;
        };
        if it.len == 0 || end as usize > colors.len() || (!it.palette && it.len != 1) {
            return false;
        }
        i += 1;
    }
    let mut i = 0;
    while i < colors.len() {
        if colors[i] == NONE {
            return false;
        }
        i += 1;
    }
    let mut i = 0;
    while i < cells.len() {
        let c = &cells[i];
        if c.now == NONE || c.elem == NONE {
            return false;
        }
        if i > 0 {
            let p = &cells[i - 1];
            if p.key > c.key
                || (p.key == c.key && (p.elem > c.elem || p.slot > c.slot))
                || (p.key == c.key && p.elem == c.elem && p.name != c.name)
            {
                return false;
            }
        }
        i += 1;
    }
    true
}

/// `item` 针对的那一个元素：唯一同名的优先；没有同名的按次序；同名有几个时取次序也对得上的那个
fn target(item: &Item, cells: &[Cell], lo: usize, hi: usize) -> Option<(u32, Status)> {
    let mut named = 0u32;
    let mut first = NONE;
    let mut at_index = NONE;
    let mut index_named = false;
    let mut i = lo;
    while i < hi {
        let c = &cells[i];
        if i == lo || cells[i - 1].elem != c.elem {
            let same = item.name != NONE && c.name == item.name;
            if same {
                named += 1;
                if first == NONE {
                    first = c.elem;
                }
            }
            if c.elem == item.index {
                at_index = c.elem;
                index_named = same;
            }
        }
        i += 1;
    }
    match named {
        1 => Some((first, Status::Applied)),
        0 if at_index != NONE => Some((at_index, Status::ByOrder)),
        n if n > 1 && index_named => Some((at_index, Status::Applied)),
        _ => None,
    }
}

fn has(list: &[u32], v: u32) -> bool {
    let mut i = 0;
    while i < list.len() {
        if list[i] == v {
            return true;
        }
        i += 1;
    }
    false
}

/// 一项配色在自己的范围里怎么写
struct Palette<'a> {
    colors: &'a [u32],
    cells: &'a [Cell],
    scope: &'a [bool],
    /// 范围里第一格的色位号
    base: u32,
}

impl Palette<'_> {
    fn gets(&self, i: usize) -> Option<u32> {
        let k = (self.cells[i].slot - self.base) as usize;
        if k < self.colors.len() {
            Some(self.colors[k])
        } else {
            None
        }
    }

    /// 没分到新颜色的格子里有没有这个颜色
    fn kept_has(&self, v: u32) -> bool {
        let mut i = 0;
        while i < self.cells.len() {
            if self.scope[i] && self.cells[i].now == v && self.gets(i).is_none() {
                return true;
            }
            i += 1;
        }
        false
    }

    /// `i` 是不是「撞色」这一类里头一次出现的：没分到新颜色、现在的颜色却在新配色里
    fn clash_at(&self, i: usize) -> bool {
        self.scope[i]
            && self.gets(i).is_none()
            && has(self.colors, self.cells[i].now)
            && self.first(i, false)
    }

    /// `i` 的旧颜色腾出来了没有：分到了新颜色，而且旧颜色此后没有别处在用
    fn free_at(&self, i: usize) -> bool {
        let v = self.cells[i].now;
        self.scope[i]
            && self.gets(i).is_some()
            && !has(self.colors, v)
            && !self.kept_has(v)
            && self.first(i, true)
    }

    /// `i` 之前没有同一类（分到 / 没分到）、同一颜色的
    fn first(&self, i: usize, gets: bool) -> bool {
        let mut j = 0;
        while j < i {
            if self.scope[j]
                && self.cells[j].now == self.cells[i].now
                && self.gets(j).is_some() == gets
            {
                return false;
            }
            j += 1;
        }
        true
    }

    /// 撞色的第 n 种颜色换成第 n 种腾出来的旧颜色；腾出来的不够 = `None`
    fn spare(&self, v: u32) -> Option<u32> {
        let mut n = 0u32;
        let mut i = 0;
        while i < self.cells.len() {
            if self.clash_at(i) {
                if self.cells[i].now == v {
                    break;
                }
                n += 1;
            }
            i += 1;
        }
        let mut i = 0;
        while i < self.cells.len() {
            if self.free_at(i) {
                if n == 0 {
                    return Some(self.cells[i].now);
                }
                n -= 1;
            }
            i += 1;
        }
        None
    }

    /// 范围里现在只有一种颜色、配色也只有一种：整体换，不拆成两种
    fn whole(&self) -> bool {
        if self.colors.len() != 1 {
            return false;
        }
        let mut seen = NONE;
        let mut i = 0;
        while i < self.cells.len() {
            if self.scope[i] {
                if seen != NONE && seen != self.cells[i].now {
                    return false;
                }
                seen = self.cells[i].now;
            }
            i += 1;
        }
        true
    }
}

/// 算出每一处写成什么（`out[i] == NONE` = 不写）。`scope` 是调用方给的工作区，三个切片与 `cells` 等长。
///
/// 一处只归一项管：先「只对某一个」、再「同类全部」，同级里排在后面的优先。被更具体的一项管着的地方，
/// 别的项既不写它、也不拿它的颜色做判断；因撞色整项不写的，也照样占着自己的范围——所以重复套用的结果与套用一次相同。
#[allow(clippy::too_many_arguments)]
pub fn plan(
    items: &[Item],
    colors: &[u32],
    cells: &[Cell],
    deny: &[(u32, u32)],
    out: &mut [u32],
    owned: &mut [bool],
    scope: &mut [bool],
    report: &mut [Report],
) -> bool {
    let n = cells.len();
    if out.len() != n || owned.len() != n || scope.len() != n || report.len() != items.len() {
        return false;
    }
    if !valid(items, colors, cells) {
        return false;
    }
    let mut i = 0;
    while i < n {
        out[i] = NONE;
        owned[i] = false;
        i += 1;
    }
    let mut pass = 0;
    while pass < 2 {
        let mut k = items.len();
        while k > 0 {
            k -= 1;
            if items[k].only == (pass == 0) {
                report[k] = one(k, items, colors, cells, deny, out, owned, scope);
            }
        }
        pass += 1;
    }
    true
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn one(
    k: usize,
    items: &[Item],
    colors: &[u32],
    cells: &[Cell],
    deny: &[(u32, u32)],
    out: &mut [u32],
    owned: &mut [bool],
    scope: &mut [bool],
) -> Report {
    let it = &items[k];
    let missed = Report::default();
    let mut lo = 0;
    while lo < cells.len() && cells[lo].key < it.key {
        lo += 1;
    }
    let mut hi = lo;
    while hi < cells.len() && cells[hi].key == it.key {
        hi += 1;
    }
    let (elem, status) = if it.only {
        match target(it, cells, lo, hi) {
            Some(t) => t,
            None => return missed,
        }
    } else {
        (NONE, Status::Applied)
    };
    let colors = &colors[it.start as usize..(it.start + it.len) as usize];
    // 只看这个 key 的一段：图上元素多时，撞色判断也只在同类之间
    let cells = &cells[lo..hi];
    let (out, owned, scope) = (&mut out[lo..hi], &mut owned[lo..hi], &mut scope[lo..hi]);
    let mut base = NONE;
    let mut any = false;
    let mut i = 0;
    while i < cells.len() {
        let c = &cells[i];
        let mine = elem == NONE || c.elem == elem;
        let refused = denied(deny, k, lo + i);
        scope[i] = mine && !owned[i] && (it.palette || !refused);
        if mine && base == NONE {
            base = c.slot;
        }
        if scope[i] {
            // 配色要整组一起换：有一格写不了，或根本不是配色属性，就整项不写
            if it.palette && (refused || c.slot == NONE) {
                return missed;
            }
            any = true;
        }
        i += 1;
    }
    if !any {
        return missed;
    }
    if !it.palette {
        let mut i = 0;
        while i < cells.len() {
            if scope[i] {
                owned[i] = true;
                set(out, cells, i, colors[0]);
            }
            i += 1;
        }
        return Report { status, extra: 0 };
    }
    let p = Palette {
        colors,
        cells,
        scope,
        base,
    };
    let whole = p.whole();
    // 先看避不避得开撞色，避不开就一处都不写
    if !whole {
        let mut i = 0;
        while i < cells.len() {
            if p.clash_at(i) && p.spare(cells[i].now).is_none() {
                // 不写，但仍归这一项管：让给后面的项会改掉这里的颜色，再套一次结果就变了
                let mut j = 0;
                while j < cells.len() {
                    if p.scope[j] {
                        owned[j] = true;
                    }
                    j += 1;
                }
                return Report {
                    status: Status::Clash,
                    extra: 0,
                };
            }
            i += 1;
        }
    }
    let mut extra = 0;
    let mut last = NONE;
    let mut i = 0;
    while i < cells.len() {
        if p.scope[i] {
            owned[i] = true;
            let now = cells[i].now;
            let v = if whole {
                Some(colors[0])
            } else if let Some(c) = p.gets(i) {
                Some(c)
            } else {
                if cells[i].slot != last {
                    last = cells[i].slot;
                    extra += 1;
                }
                if has(colors, now) { p.spare(now) } else { None }
            };
            if let Some(v) = v {
                set(out, cells, i, v);
            }
        }
        i += 1;
    }
    Report { status, extra }
}

fn set(out: &mut [u32], cells: &[Cell], i: usize, v: u32) {
    out[i] = if cells[i].now == v { NONE } else { v };
}

/// 目标图不接受这个值（超出范围、没有这个选项）
fn denied(deny: &[(u32, u32)], item: usize, cell: usize) -> bool {
    let mut i = 0;
    while i < deny.len() {
        if deny[i].0 as usize == item && deny[i].1 as usize == cell {
            return true;
        }
        i += 1;
    }
    false
}
