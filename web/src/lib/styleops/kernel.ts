/**
 * 样式刷规则内核（`styleops/`，ADR 0250）的按需加载器：第一次用到样式刷才下载、编译（约 28 KB）。
 * 编码与 `styleops/src/lib.rs` 开头那段同一套；这里只管搬数据，规则在 Rust 里、由 Kani 证明。
 * 加载不了 / 跑崩了 = `null`：调用方一处都不写，不退回另一套规则。
 */

/** 与 `styleops/src/lib.rs` 的 `ABI_VERSION` 同步改 */
export const STYLEOPS_ABI = 1

interface Exports {
  memory: WebAssembly.Memory
  abi_version(): number
  alloc(n: number): number
  dealloc(p: number, n: number): void
  out_ptr(): number
  plan_brush(p: number, n: number): number
}

export type StyleopsKernel = (input: readonly number[]) => number[] | null
type Source = () => Promise<BufferSource | null>

/** 内嵌画布是单文件构建、宿主不放行外部请求，没有样式刷入口：与路径查找器同一个开关摇掉 */
const defaultSource: Source = async () => {
  if (import.meta.env.VITE_VECOPS === 'off') return null
  const { default: url } = await import('./styleops.wasm?url')
  const res = await fetch(url)
  return res.ok ? res.arrayBuffer() : null
}

let source: Source = defaultSource
let pending: Promise<StyleopsKernel | null> | null = null

/** 测试用：换字节来源并清掉已加载的实例 */
export function setStyleopsSource(s: Source | null): void {
  source = s ?? defaultSource
  pending = null
}

async function instantiate(): Promise<StyleopsKernel | null> {
  const bytes = await source()
  if (!bytes) return null
  const x = (await WebAssembly.instantiate(bytes, {})).instance.exports as unknown as Exports
  if (x.abi_version() !== STYLEOPS_ABI) return null
  return (input) => {
    try {
      const p = x.alloc(input.length)
      new Uint32Array(x.memory.buffer, p, input.length).set(input)
      const n = x.plan_brush(p, input.length)
      const out = n > 0 ? Array.from(new Uint32Array(x.memory.buffer, x.out_ptr(), n)) : null
      x.dealloc(p, input.length)
      return out
    } catch {
      // trap 之后线性内存不可信：下次重新实例化
      pending = null
      return null
    }
  }
}

/** 并发调用共用一次加载；失败不记住，下次用到时再试 */
export function loadStyleops(): Promise<StyleopsKernel | null> {
  pending ??= instantiate()
    .catch(() => null)
    .then((k) => {
      if (!k) pending = null
      return k
    })
  return pending
}
