/**
 * 舞台夹具的看护（ADR 0229）：快照是「产品此刻的样子」的镜像，产品的 store 改了名、删了键，舞台放回快照时就会悄悄放空。
 *
 * 判据的主语：
 * - 「还对得上」量的是夹具里**每一个 store 键**（`<文件>#<导出名>`）与**它下面的每一个顶层状态键**，对着**当前源码**：
 *   文件还在、还导出这个名字、源码里还出现这个状态键（store 的状态键都写在 `create` 的初值 / 接口里）。对不上 = 该重抓了
 *   （`web/scripts/onboarding-stage-capture*.cjs` + `scripts/gen_onboarding_stage_fixture.py`）；
 * - 「压紧可解」量的是 `decodeStory` 对每份 story 每个写法解出来的时刻齐不齐；
 * - 「体积」量的是夹具文件的字节数，对着 ADR 0229 实现时定的预算；
 * - 「脱敏」量的是夹具文件的**原始字节**（JSON 全文、PNG 里的文本块）：不许有本机路径、用户名、邮箱、真实连接信息或任何 Key。
 */
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { homedir, userInfo } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { inflateSync } from 'node:zlib'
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

const DATA_MOMENTS = ['C', 'D', 'E', 'G', 'I', 'J']
const SCRIPT_MOMENTS = ['S0', 'S1', 'S2', 'S3', 'G', 'I', 'J']

describe('压紧的 story 夹具解得开、时刻齐', () => {
  it('五条路都在', () => {
    expect(storyFiles.sort()).toEqual(['story-box_points.json', 'story-line_band.json', 'story-points_mean.json', 'story-scatter_fit.json', 'story-script.json'])
  })
  it.each(stories.map((s) => [s.file, s.doc]))('%s：两种写法、每一刻都解得出来', (file, doc) => {
    const want = file === 'story-script.json' ? SCRIPT_MOMENTS : DATA_MOMENTS
    for (const variant of ['0', '1', 'skip']) {
      const story = decodeStory(doc, variant)
      expect(story, `${file} 写法 ${variant}`).not.toBeNull()
      expect(Object.keys(story!).sort()).toEqual([...want].sort())
      // 解出来不应残留引用标记
      expect(JSON.stringify(story)).not.toContain('$stage-ref')
    }
    expect(decodeStory(doc, '9')).toBeNull()
  })
  it.each(stories.map((s) => [s.file, s.doc]))('%s：渲染记录不带抓取窗口的项目 id（舞台离线没有项目，带着它画布只出占位框）', (file, doc) => {
    for (const variant of ['0', '1', 'skip'])
      for (const [m, snap] of Object.entries(decodeStory(doc, variant) ?? {})) {
        const byKey = (snap['store/renderStore.ts#useRenderStore']?.byKey ?? {}) as Record<string, Record<string, unknown>>
        for (const [k, entry] of Object.entries(byKey)) expect('projectId' in entry, `${file} ${variant} ${m} ${k}`).toBe(false)
      }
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
  for (const { doc } of stories) for (const v of ['0', '1', 'skip']) Object.values(decodeStory(doc, v) ?? {}).forEach(add)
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
    // 名字原样进正则：正则元字符（含反斜杠）一律转义
    const lit = (x: string) => x.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
    expect(new RegExp(`export (const|function|let) ${lit(name!)}\\b`).test(text), `src/${file} 不再导出 ${name}——重抓夹具`).toBe(true)
    const missing = (ks as string[]).filter((k) => !new RegExp(`\\b${lit(k)}\\b`).test(text))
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

describe('脱敏：夹具里没有本机路径、用户名、邮箱、真实连接信息、Key', () => {
  const files = readdirSync(FIX).filter((f) => /\.(json|png)$/.test(f))
  // PNG 只查文本块（tEXt / iTXt 原样、zTXt 解压后；matplotlib 写的 Software / 来源路径之类都在这里）：压缩的像素数据（IDAT）是
  // 随机字节，整份按文本扫会偶然拼出邮箱形状的串
  const pngText = (buf: Buffer): string => {
    const out: string[] = []
    for (let at = 8; at + 8 <= buf.length; ) {
      const len = buf.readUInt32BE(at)
      const type = buf.toString('latin1', at + 4, at + 8)
      const data = buf.subarray(at + 8, at + 8 + len)
      if (type === 'tEXt' || type === 'iTXt') out.push(data.toString('latin1'))
      if (type === 'zTXt') {
        const nul = data.indexOf(0)
        out.push(data.toString('latin1', 0, nul), inflateSync(data.subarray(nul + 2)).toString('latin1'))
      }
      at += 12 + len
    }
    return out.join('\n')
  }
  const text = (f: string) => (f.endsWith('.png') ? pngText(readFileSync(join(FIX, f))) : readFileSync(join(FIX, f), 'utf8'))
  const me = (() => {
    try {
      return userInfo().username
    } catch {
      return ''
    }
  })()
  const home = homedir()

  it('PNG 的文本块读得到（matplotlib 写的 Software 一项在）：只查文本块不等于什么都没查', () => {
    const pngs = files.filter((f) => f.endsWith('.png'))
    expect(pngs.length).toBeGreaterThan(0)
    expect(pngs.some((f) => /matplotlib/i.test(text(f)))).toBe(true)
  })

  it.each(files)('%s：没有本机路径 / 用户名 / 邮箱 / Key 形状的字符串', (f) => {
    const t = text(f)
    const bad: string[] = []
    for (const m of t.matchAll(/\/Users\/([^/"\\\s]+)/g)) if (m[1] !== 'you') bad.push(m[0])
    for (const s of ['/Volumes/', '/home/', 'C:\\\\Users', 'C:/Users', '/opt/homebrew', '/private/var/', '/private/tmp/', '/tmp/']) if (t.includes(s)) bad.push(s)
    if (home && home !== '/Users/you' && t.includes(home)) bad.push('<本机主目录>')
    if (me && me.length >= 3 && me !== 'you' && new RegExp(`(^|[^A-Za-z0-9])${me}([^A-Za-z0-9]|$)`).test(t)) bad.push('<本机用户名>')
    for (const m of t.matchAll(/[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}/g)) bad.push(`邮箱 ${m[0]}`)
    for (const m of t.matchAll(/sk-[A-Za-z0-9_-]{16,}|sk-ant-[A-Za-z0-9_-]+|AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{20,}|xox[abp]-[A-Za-z0-9-]{10,}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}/g))
      bad.push(`Key 形状 ${m[0].slice(0, 8)}…`)
    expect(bad, `${f} 里有不该出现的内容——重抓前检查 gen_onboarding_stage_fixture.py 的脱敏`).toEqual([])
  })

  /** JSON 里所有「键 → 值」（store 快照、回放表、压紧的 story 池全都在里面） */
  const pairs: [string, unknown][] = []
  const walk = (v: unknown) => {
    if (Array.isArray(v)) v.forEach(walk)
    else if (v && typeof v === 'object')
      for (const [k, x] of Object.entries(v)) {
        pairs.push([k, x])
        walk(x)
      }
  }
  for (const f of files.filter((f) => f.endsWith('.json'))) walk(read(f))

  it('凭据类字段一律为空', () => {
    const SECRET = /^(api_?key|apiKey|secret|client_secret|password|access_token|refresh_token|id_token|cookie|authorization|login_account|account|email)$/i
    const filled = pairs.filter(([k, v]) => SECRET.test(k) && v != null && v !== '' && v !== false)
    expect(filled.map(([k]) => k)).toEqual([])
  })

  it('AI 连接：没有已建的连接 / 自填接口，Agent 一律当作没装、没登录', () => {
    const caps = pairs.filter(([k]) => k === 'caps').map(([, v]) => v as Record<string, unknown>)
    expect(caps.length).toBeGreaterThan(0)
    for (const c of caps) {
      if (!c || typeof c !== 'object') continue
      expect(c.connections ?? []).toEqual([])
      expect(c.endpoints ?? []).toEqual([])
      for (const a of (c.agents as Record<string, unknown>[] | undefined) ?? []) {
        expect([a.installed === true, a.executable_path ?? null, a.login_account ?? null, a.endpoint ?? null, a.active_endpoint_id ?? null]).toEqual([false, null, null, null, null])
      }
    }
  })

  it('出现的接口地址都是产品自带目录（ai_catalog.json）里的公开地址', () => {
    const catalog = readFileSync(resolve(SRC, '../../src/tavotto/engine/ai_catalog.json'), 'utf8')
    const urls = [...new Set(pairs.filter(([k, v]) => /^(base_url|baseUrl|endpoint_url)$/.test(k) && typeof v === 'string' && /^https?:/.test(v)).map(([, v]) => v as string))]
    expect(urls.filter((u) => !catalog.includes(u) && !/^https?:\/\/127\.0\.0\.1/.test(u))).toEqual([])
  })
})
