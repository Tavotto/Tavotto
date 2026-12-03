/**
 * 舞台的 store 状态：`fixtures/stage.json` 是真工作台在隔离后端上三个时刻的全部 store 快照（脱了敏，
 * `scripts/gen_onboarding_stage_fixture.py` 生成，抓取脚本 `web/scripts/onboarding-stage-capture.cjs`）：
 *   0 = 打开只有 kinetics.csv 的项目之后；A = 点了左轨「数据」；B = 四张备选都出来、数据抽屉收起。
 * 之后各站**按用户走的那条路、挑的画法与精修写法各抓一份**（`fixtures/story-<路>.json` 里按写法分开、压紧存放，只在舞台里按需加载；
 * 抓取脚本 `web/scripts/onboarding-stage-capture-story.cjs`）：
 *   数据路 C 建好可编辑图 / D 元素树里点中纵轴标题 / E 纵轴标题改好；脚本路 S0 准备卡 / S1 跑完出图 / S2 点中图例 / S3 图例挪好；
 *   两条路之后都是 F 助手卡（示例方案）/ G 采用之后 / H 连接 AI 对话框 / I 导出对话框 / J 导出之后。
 * 画布上的图是那一刻引擎真画出来的 SVG（在 renderStore 里），舞台不跑引擎。
 * 放回某一时刻 = 先放 base（时刻 0）再叠那一刻与它不同的键；状态里的函数（动作）不动。
 * 备选缩略图、助手卡前后对比图的地址指向后端，这里换成同一批真图存成的文件。
 */
import type { StoreApi, UseBoundStore } from 'zustand'
import fixture from './fixtures/stage.json'

import { localizeExampleText } from './exampleText'
import type { Moment, StageLocale } from './protocol'
export type { Moment }
/** 按路 / 画法 / 写法取快照的那些时刻 */
export const STORY_MOMENTS: readonly Moment[] = ['C', 'D', 'E', 'S0', 'S1', 'S2', 'S3', 'F', 'G', 'H', 'I', 'J']

type Snapshot = Record<string, Record<string, unknown>>
const FIXTURE = fixture as unknown as { base: Snapshot; moments: Record<'A' | 'B', Snapshot> }

const MODULES = import.meta.glob<Record<string, unknown>>(
  ['/src/store/*.ts', '/src/lib/onboarding/*.ts', '/src/lib/clipboard.ts', '/src/lib/vecops/kernel.ts', '/src/components/CommandPalette.tsx', '/src/components/left/styleScope.ts', '!/src/**/*.test.ts', '!/src/**/*.test.tsx'],
  { eager: true },
)
const STORY = import.meta.glob<{ default: CompactStory }>('./fixtures/story-*.json')
const storyCache = new Map<string, Record<string, Snapshot>>()

/**
 * 压紧的 story 夹具（`scripts/gen_onboarding_stage_fixture.py` 的 `compact` 写出）：大子树按内容只存一份进 `pool`，
 * 原处是 `{"$stage-ref": 下标}`；池里的条目也可以引用更早的条目。这里是唯一的解码（同一个子树解出来是同一个对象，
 * 放回 store 时 `put` 会逐键复制，不会两处共用一份可变对象）。
 */
interface CompactStory {
  v: 2
  variants: Record<string, Record<string, unknown>>
  pool: unknown[]
}
const REF = '$stage-ref'

export function decodeStory(doc: CompactStory, variant: string): Record<string, Snapshot> | null {
  const tree = doc.variants[variant]
  if (!tree) return null
  const memo = new Map<number, unknown>()
  const res = (v: unknown): unknown => {
    if (Array.isArray(v)) return v.map(res)
    if (v && typeof v === 'object') {
      const o = v as Record<string, unknown>
      const keys = Object.keys(o)
      if (keys.length === 1 && keys[0] === REF && typeof o[REF] === 'number') {
        const i = o[REF] as number
        if (!memo.has(i)) memo.set(i, res(doc.pool[i]))
        return memo.get(i)
      }
      return Object.fromEntries(keys.map((k) => [k, res(o[k])]))
    }
    return v
  }
  return Object.fromEntries(Object.entries(tree).map(([m, t]) => [m, res(t) as Snapshot]))
}

/** 这条路（画法 code 或 `script`）× 精修写法之后各站的快照：`key` = `<路>-<写法>`（按需加载、加载一次） */
export async function loadStory(key: string): Promise<boolean> {
  if (storyCache.has(key)) return true
  const cut = key.lastIndexOf('-')
  if (cut <= 0) return false
  // key 来自外层消息：只认 glob 表里自己有的那几份夹具（不走原型链），且取到的确实是加载函数
  const file = `./fixtures/story-${key.slice(0, cut)}.json`
  const load = Object.hasOwn(STORY, file) ? STORY[file] : undefined
  if (typeof load !== 'function') return false
  const story = decodeStory((await load()).default, key.slice(cut + 1))
  if (!story) return false
  storyCache.set(key, story)
  return true
}

const PLAN_IMAGES = import.meta.glob<string>('./fixtures/plan-*.png', { query: '?url', import: 'default', eager: true })
/** 助手卡前后对比图：后端地址 → 同一张图存成的文件 */
const planImage = (v: unknown): unknown =>
  typeof v === 'string'
    ? v.replace(/^.*\/api\/change-plans\/([0-9a-f]+)\/(before|after)\.png.*$/, (all, id: string, which: string) => PLAN_IMAGES[`./fixtures/plan-${id}-${which}.png`] ?? all)
    : Array.isArray(v)
      ? v.map(planImage)
      : v && typeof v === 'object'
        ? Object.fromEntries(Object.entries(v).map(([k, x]) => [k, planImage(x)]))
        : v

const THUMBS = import.meta.glob<string>('./fixtures/thumb-*.png', { query: '?url', import: 'default', eager: true })

type AnyStore = UseBoundStore<StoreApi<Record<string, unknown>>>

function storeOf(key: string): AnyStore | null {
  const [file, name] = key.split('#')
  const mod = MODULES[`/src/${file}`]
  const hook = mod?.[name!] as AnyStore | undefined
  return hook && typeof hook.setState === 'function' ? hook : null
}

/** JSON 里放不下的值在抓取时打过标记：Map / Set / undefined */
function revive(v: unknown): unknown {
  if (Array.isArray(v)) return v.map(revive)
  if (v && typeof v === 'object') {
    const o = v as Record<string, unknown>
    if ('__map' in o) return new Map((o.__map as [unknown, unknown][]).map(([k, x]) => [k, revive(x)]))
    if ('__set' in o) return new Set((o.__set as unknown[]).map(revive))
    if ('__undef' in o) return undefined
    return Object.fromEntries(Object.entries(o).map(([k, x]) => [k, revive(x)]))
  }
  return v
}

const missing = new Set<string>()

/**
 * 不随快照放回的状态：视口（缩放、平移、适应模式、可视区宽高与原点）都是抓取窗口的，放回它们会让图缩到一角或被右栏切掉，
 * 而且与之后的「适应」抢时序；舞台的取景只由 `fitStageNow` 按这扇窗做。
 */
const LIVE_KEYS: Readonly<Record<string, readonly string[] | 'all'>> = {
  // 视口整份都不放回：缩放 / 平移 / 适应模式与可视区宽高一样，是抓取窗口的；取景只由舞台按这扇窗做（`fitStageNow`）
  'store/viewportStore.ts#useViewportStore': 'all',
}

function put(snap: Snapshot, locale: StageLocale) {
  for (const [key, state] of Object.entries(snap)) {
    if (LIVE_KEYS[key] === 'all') continue
    const store = storeOf(key)
    if (!store) {
      missing.add(key)
      continue
    }
    const next = revive(state) as Record<string, unknown>
    const drop = LIVE_KEYS[key]
    if (Array.isArray(drop)) for (const k of drop) delete next[k]
    // 助手卡上的示例方案：前后对比图换成随包的文件；标题与理由按舞台语言换成那一套原文（快照是按中文抓的）
    store.setState(key.startsWith('store/changePlanStore.ts#') ? localizeExampleText(planImage(next) as Record<string, unknown>, locale) : next)
  }
}

/** 放回某一时刻；按路取的时刻要先 `loadStory(key)` 过（没加载到就停在 B）。`locale` = 舞台此刻的语言（示例方案的文字按它换） */
export function applyMoment(m: Moment, key?: string | null, locale: StageLocale = 'zh-CN'): void {
  put(FIXTURE.base, locale)
  const story = key ? storyCache.get(key) : undefined
  if (m === 'A' || m === 'B') put(FIXTURE.moments[m], locale)
  else if (m !== '0') {
    if (story?.[m]) put(story[m], locale)
    else put(FIXTURE.moments.B, locale)
  }
  const df = storeOf('store/dataFigureStore.ts#useDataFigureStore')
  if (df) {
    const cands = (df.getState().candidates ?? []) as { id: string; thumb: string }[]
    if (cands.length) df.setState({ candidates: cands.map((c) => ({ ...c, thumb: THUMBS[`./fixtures/thumb-${c.id}.png`] ?? c.thumb })) })
  }
  // 第一幕：左侧素材抽屉不展开（空项目里它只有两句空状态，和这一步无关）
  if (m === '0') storeOf('store/uiStore.ts#useUiStore')?.setState({ leftOpen: false })
  if (missing.size) console.warn('[stage] stores not found', [...missing])
}

/** 画法 code → 这批真备选里那一张的 id */
export function candidateIdFor(code: string | null): string | null {
  if (!code) return null
  const b = FIXTURE.moments.B['store/dataFigureStore.ts#useDataFigureStore'] as { candidates?: { id: string; title_code: string }[] } | undefined
  return b?.candidates?.find((c) => c.title_code === code)?.id ?? null
}
