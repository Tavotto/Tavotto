/**
 * 舞台夹具的看护（ADR 0229）：快照是「产品此刻的样子」的镜像，产品的 store 改了名、删了键，舞台放回快照时就会悄悄放空。
 *
 * 判据的主语：
 * - 「还对得上」量的是夹具里**每一个 store 键**（`<文件>#<导出名>`）与**它下面的每一个顶层状态键**，对着**当前源码**：
 *   文件还在、还导出这个名字、源码里还出现这个状态键（store 的状态键都写在 `create` 的初值 / 接口里）。对不上 = 该重抓了
 *   （`web/scripts/onboarding-stage-capture*.cjs` + `scripts/gen_onboarding_stage_fixture.py`）；
 * - 「压紧可解」量的是 `decodeStory` 对每份 story 每个写法解出来的时刻齐不齐；
 * - 「体积」量的是夹具文件的字节数，对着 ADR 0229 实现时定的预算。
 */
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, expect, it } from 'vitest'
import { decodeStory } from './seed'

const HERE = dirname(fileURLToPath(import.meta.url))
const SRC = resolve(HERE, '..')
const FIX = join(HERE, 'fixtures')

type Snapshot = Record<string, Record<string, unknown>>
const read = (f: string) => JSON.parse(readFileSync(join(FIX, f), 'utf8'))

const stage = read('stage.json') as { base: Snapshot; moments: Record<string, Snapshot> }
const storyFiles = readdirSync(FIX).filter((f) => /^story-.+\.json$/.test(f))
const stories = storyFiles.map((f) => ({ file: f, doc: read(f) }))

const DATA_MOMENTS = ['C', 'D', 'E', 'F', 'G', 'H', 'I', 'J']
const SCRIPT_MOMENTS = ['S0', 'S1', 'S2', 'S3', 'F', 'G', 'H', 'I', 'J']

describe('压紧的 story 夹具解得开、时刻齐', () => {
  it('五条路都在', () => {
    expect(storyFiles.sort()).toEqual(['story-box_points.json', 'story-line_band.json', 'story-points_mean.json', 'story-scatter_fit.json', 'story-script.json'])
  })
  it.each(stories.map((s) => [s.file, s.doc]))('%s：两种写法、每一刻都解得出来', (file, doc) => {
    const want = file === 'story-script.json' ? SCRIPT_MOMENTS : DATA_MOMENTS
    for (const variant of ['0', '1']) {
      const story = decodeStory(doc, variant)
      expect(story, `${file} 写法 ${variant}`).not.toBeNull()
      expect(Object.keys(story!).sort()).toEqual([...want].sort())
      // 解出来不应残留引用标记
      expect(JSON.stringify(story)).not.toContain('$stage-ref')
    }
    expect(decodeStory(doc, '9')).toBeNull()
  })
})

/** 夹具里出现的全部「store 键 → 顶层状态键」 */
function storeKeys(): Map<string, Set<string>> {
  const out = new Map<string, Set<string>>()
  const add = (snap: Snapshot) => {
    for (const [store, state] of Object.entries(snap)) {
      const set = out.get(store) ?? new Set<string>()
      for (const k of Object.keys(state)) set.add(k)
      out.set(store, set)
    }
  }
  add(stage.base)
  Object.values(stage.moments).forEach(add)
  for (const { doc } of stories) for (const v of ['0', '1']) Object.values(decodeStory(doc, v) ?? {}).forEach(add)
  return out
}

describe('夹具与当前产品的 store 对得上（对不上 = 该重抓了）', () => {
  const keys = storeKeys()
  it('扫描没瞎：认出了一批 store', () => {
    expect(keys.size).toBeGreaterThan(30)
  })
  it.each([...keys.entries()].map(([store, ks]) => [store, [...ks]]))('%s', (store, ks) => {
    const [file, name] = (store as string).split('#')
    const path = join(SRC, file!)
    let text = ''
    try {
      text = readFileSync(path, 'utf8')
    } catch {
      throw new Error(`夹具里的 store 文件 src/${file} 不在了——重抓夹具`)
    }
    expect(new RegExp(`export (const|function|let) ${name}\\b`).test(text), `src/${file} 不再导出 ${name}——重抓夹具`).toBe(true)
    const missing = (ks as string[]).filter((k) => !new RegExp(`\\b${k.replace(/[$]/g, '\\$')}\\b`).test(text))
    expect(missing, `src/${file} 里找不到这些状态键：${missing.join(', ')}——store 改了形状，重抓夹具`).toEqual([])
  })
})

describe('体积预算', () => {
  const size = (f: string) => statSync(join(FIX, f)).size
  it('每份 story ≤ 600 KB，全部 JSON ≤ 2.5 MB', () => {
    for (const f of storyFiles) expect(size(f), f).toBeLessThanOrEqual(600 * 1024)
    const total = readdirSync(FIX).filter((f) => f.endsWith('.json')).reduce((n, f) => n + size(f), 0)
    expect(total).toBeLessThanOrEqual(2.5 * 1024 * 1024)
  })
  it('舞台入口同步加载的回放表 ≤ 20 KB；图片 ≤ 1.3 MB', () => {
    expect(size('responses.json')).toBeLessThanOrEqual(20 * 1024)
    const png = readdirSync(FIX).filter((f) => f.endsWith('.png')).reduce((n, f) => n + size(f), 0)
    expect(png).toBeLessThanOrEqual(1.3 * 1024 * 1024)
  })
})
