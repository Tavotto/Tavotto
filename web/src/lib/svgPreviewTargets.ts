import { svgPreviewCoordinates } from './svgPreviewCoordinates'

export interface SvgPreviewTargets {
  mapped: boolean
  nodes: Element[]
  /** 没有公共 DOM 节点、每根可见柱都能独立核对的原生柱形组。 */
  separateBars?: true
}

type TargetEntry = { transform: string[]; style: string[] }
const MIRROR = 'data-tavotto-svg-targets'
const parsed = new WeakMap<SVGSVGElement, { raw: string; map: Record<string, TargetEntry> | null }>()
const validId = (id: unknown): id is string => typeof id === 'string' && id.length > 0
  && [...id].every(char => char.charCodeAt(0) >= 32)

function targetMap(svg: SVGSVGElement, raw: string): Record<string, TargetEntry> | null {
  const cached = parsed.get(svg)
  if (cached?.raw === raw) return cached.map
  let map: Record<string, TargetEntry> | null = null
  try {
    const value: unknown = JSON.parse(raw)
    if (value && typeof value === 'object' && !Array.isArray(value)
      && Object.keys(value).every(validId)
      && Object.values(value).every(entry => entry && typeof entry === 'object' && !Array.isArray(entry)
        && Object.keys(entry).length === 2 && Object.hasOwn(entry, 'transform') && Object.hasOwn(entry, 'style')
        && ['transform', 'style'].every(kind => {
          const ids = (entry as Record<string, unknown>)[kind]
          return Array.isArray(ids) && ids.every(validId)
        }))) map = value as Record<string, TargetEntry>
  } catch { /* 显式镜像坏了就拒绝，不能退回源场景里碰巧同名的 gid。 */ }
  parsed.set(svg, { raw, map })
  return map
}

const escaped = (id: string) => typeof CSS !== 'undefined' && CSS.escape
  ? CSS.escape(id) : id.replace(/["\\]/g, '\\$&')

function idSelector(id: string): string {
  if (id && typeof CSS !== 'undefined' && typeof CSS.escape === 'function') {
    return `#${CSS.escape(id)}`
  }
  return `[id="${escaped(id)}"]`
}

/** 同一 SVG 子树内出现重复 id 时的哨兵标记，避免误认唯一目标 */
const DUPLICATE_ID = Symbol('duplicate-svg-id')
type IdIndexMap = Map<string, Element | typeof DUPLICATE_ID>

interface IdIndexEntry {
  map: IdIndexMap | null
  dirty: boolean
  observer: MutationObserver
}

/**
 * 按 SVG 实例缓存其子树内的 id 索引，并通过 MutationObserver（childList + id 属性）
 * 在 DOM 变动时同步失效（读取前调用 takeRecords()，不依赖异步 microtask）。
 * 仅在多目标解析时按需建立，且严格限定在单个 `<svg>` 后代范围内，多面板同 id 互不干扰。
 */
const idIndexes = new WeakMap<SVGSVGElement, IdIndexEntry>()

function buildIdIndex(svg: SVGSVGElement): IdIndexMap {
  const index: IdIndexMap = new Map()
  let cur: Element | null = svg.firstElementChild
  while (cur) {
    const id = cur.id
    if (id) {
      index.set(id, index.has(id) ? DUPLICATE_ID : cur)
    }
    if (cur.firstElementChild) {
      cur = cur.firstElementChild
      continue
    }
    while (cur && cur !== svg && !cur.nextElementSibling) {
      cur = cur.parentElement
    }
    if (!cur || cur === svg) break
    cur = cur.nextElementSibling
  }
  return index
}

function getIdIndex(svg: SVGSVGElement): IdIndexMap {
  if (typeof MutationObserver === 'undefined') return buildIdIndex(svg)
  let entry = idIndexes.get(svg)
  if (!entry) {
    const created: IdIndexEntry = {
      map: null,
      dirty: true,
      observer: new MutationObserver(() => {
        created.dirty = true
      }),
    }
    created.observer.observe(svg, {
      subtree: true,
      childList: true,
      attributes: true,
      attributeFilter: ['id'],
    })
    idIndexes.set(svg, created)
    entry = created
  } else if (!entry.dirty && entry.observer.takeRecords().length > 0) {
    entry.dirty = true
  }
  if (entry.dirty || !entry.map) {
    entry.observer.takeRecords()
    entry.map = buildIdIndex(svg)
    entry.dirty = false
  }
  return entry.map
}

function separateBars(
  svg: SVGSVGElement,
  group: string,
  map: Record<string, TargetEntry>,
  nodes: Element[],
): boolean {
  if (nodes.length < 2 || !/^axes_(0|[1-9]\d*)\.barseries_(0|[1-9]\d*)$/.test(group)) return false
  const index = getIdIndex(svg)
  const ids = new Set(map[group].style)
  const prefix = group + '.bar_'
  if (index.has(group) || map[group].transform.length !== nodes.length) return false
  for (const [i, node] of nodes.entries()) {
    const id = node.id
    if (!id.startsWith(prefix) || !/^(0|[1-9]\d*)$/.test(id.slice(prefix.length))
      || map[group].transform[i] !== id || node.localName !== 'g' || node.childElementCount !== 1
      || node.firstElementChild?.localName !== 'path') return false
    const own = map[id]
    if (!own || own.style.length !== 1 || own.style[0] !== id
      || own.transform.length !== 1 || own.transform[0] !== id) return false
  }
  // 不能漏掉可见柱，也不能把别组共用的节点当成这一组独有。隐藏柱两张表都为空。
  for (const id of index.keys()) if (id.startsWith(prefix) && !ids.has(id)) return false
  for (const [owner, entry] of Object.entries(map)) {
    if (owner === group || ids.has(owner)) continue
    if (owner.startsWith(prefix) && (entry.style.length || entry.transform.length)) return false
    if (entry.style.some(id => ids.has(id)) || entry.transform.some(id => ids.has(id))) return false
  }
  return true
}

/**
 * 在指定 `<svg>` 子树内按 id 查找首个匹配后代，严格不越界到其他面板的同 id 元素。
 * 优先走 `ownerDocument.getElementById`（O(1)），命中且确属当前 svg 后代时直接返回；
 * 多面板同 id、离屏或 ShadowRoot 场景退回作用域内 `svg.querySelector`。
 */
export function findSvgElementById(svg: SVGSVGElement | null, id: string): Element | null {
  if (!svg) return null
  if (id && svg.isConnected && svg.getRootNode() === svg.ownerDocument) {
    const el: Element | null = svg.ownerDocument.getElementById(id)
    if (!el) return null
    if (el !== svg && svg.contains(el)) return el
  }
  return svg.querySelector(idSelector(id))
}

/**
 * 只用于当前挂载 SVG 的临时 DOM 预览，不产生可写入文档的几何。
 * 镜像缺席才走旧单 gid；有镜像时缺项、坏目标、非 pt wrapper 或非 antichain 均拒绝。
 */
export function svgPreviewTargets(
  svg: SVGSVGElement | null,
  gid: string,
  kind: 'transform' | 'style',
): SvgPreviewTargets | null {
  if (!svg) return { mapped: false, nodes: [] }
  const raw = svg.getAttribute(MIRROR)
  try {
    if (raw === null) {
      const node = findSvgElementById(svg, gid)
      return { mapped: false, nodes: node ? [node] : [] }
    }
    const map = targetMap(svg, raw)
    if (!map || !Object.hasOwn(map, gid)) return null
    const entry = map[gid]
    const wanted = new Set([...entry.transform, ...entry.style])
    const nodes = new Map<string, Element>()
    // 多目标时使用带 MutationObserver 同步失效的 SVG 局部 id 索引，
    // 避免每帧全量 `querySelectorAll('[id]')` 扫描整棵 SVG，同时保留重 id 拒绝与坐标校验。
    if (wanted.size === 1 && !idIndexes.has(svg)) {
      const onlyId = entry.transform[0] ?? entry.style[0]
      for (const node of svg.querySelectorAll(idSelector(onlyId))) {
        if (node.id !== onlyId) continue
        if (nodes.has(node.id) || node.hasAttribute('data-tavotto-native-viewport-pt')
          || svgPreviewCoordinates(svg, node.parentElement)?.space !== 'native-pt') return null
        nodes.set(node.id, node)
      }
    } else if (wanted.size) {
      const index = getIdIndex(svg)
      for (const id of wanted) {
        const node = index.get(id)
        if (!node || node === DUPLICATE_ID || node.hasAttribute('data-tavotto-native-viewport-pt')
          || svgPreviewCoordinates(svg, node.parentElement)?.space !== 'native-pt') return null
        nodes.set(id, node)
      }
    }
    if (nodes.size !== wanted.size) return null
    const resolved: Record<'transform' | 'style', Element[]> = { transform: [], style: [] }
    for (const operation of ['transform', 'style'] as const) {
      for (const id of entry[operation]) {
        const node = nodes.get(id)!
        const previous = resolved[operation].at(-1)
        // In document order, the first selected descendant of any selected
        // ancestor immediately follows that ancestor. No pairwise scan is needed.
        if (previous && (previous.contains(node) || !(previous.compareDocumentPosition(node) & 4))) return null
        resolved[operation].push(node)
      }
    }
    const result: SvgPreviewTargets = { mapped: true, nodes: resolved[kind] }
    if (kind === 'style' && separateBars(svg, gid, map, result.nodes)) result.separateBars = true
    return result
  } catch { return null }
}
