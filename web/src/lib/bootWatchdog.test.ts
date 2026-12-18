/**
 * index.html 的开机看门狗（Windows 上某个 JS 分块被网络层拒掉 → 模块图停住 → 整窗白屏）。
 * 拿 index.html 里那段经典内联脚本的**原文**，经构建时同一个插件嵌入文案后逐例执行：
 * 计时到 / 入口 import 被拒 → 静默重载一次；本标签页再失败 → 一句话 +「重新加载」；挂载成功撤销计时。
 */
import { describe, expect, it, vi } from 'vitest'
import indexHtml from '/index.html?raw'
import { BOOT_COPY_PLACEHOLDER, bootCopy, injectBootCopy } from '../../scripts/boot-copy.mjs'
import zhWorkspace from '@/i18n/locales/zh-CN/workspace.json'
import enWorkspace from '@/i18n/locales/en-US/workspace.json'
import zhCommon from '@/i18n/locales/zh-CN/common.json'
import enCommon from '@/i18n/locales/en-US/common.json'
import jaWorkspace from '@/i18n/locales/ja-JP/workspace.json'
import jaCommon from '@/i18n/locales/ja-JP/common.json'
import twWorkspace from '@/i18n/locales/zh-TW/workspace.json'
import deWorkspace from '@/i18n/locales/de-DE/workspace.json'
import { SUPPORTED_LOCALES } from '@/i18n/locale'

const TIMEOUT_MS = 20_000

/** `<body>` 里的经典（非 module）内联脚本：看门狗那一段 */
function watchdogSource(html: string): string {
  const doc = new DOMParser().parseFromString(html, 'text/html')
  const s = [...doc.body.querySelectorAll('script')].filter((el) => !el.src && !el.type)
  if (s.length !== 1) throw new Error(`index.html <body> 里应有且只有一段看门狗内联脚本，实际 ${s.length}`)
  return s[0].textContent ?? ''
}

const SOURCE = watchdogSource(injectBootCopy(indexHtml))

type Boot = { fail(): void; done(): void }

function memoryStorage(throws = false) {
  const m = new Map<string, string>()
  return {
    getItem: (k: string) => {
      if (throws) throw new Error('blocked')
      return m.get(k) ?? null
    },
    setItem: (k: string, v: string) => {
      if (throws) throw new Error('blocked')
      m.set(k, v)
    },
    removeItem: (k: string) => {
      if (throws) throw new Error('blocked')
      m.delete(k)
    },
    map: m,
  }
}

function run(opts: { search?: string; languages?: string[]; stored?: string; session?: ReturnType<typeof memoryStorage> } = {}) {
  vi.useFakeTimers()
  const doc = document.implementation.createHTMLDocument('t')
  const root = doc.createElement('div')
  root.id = 'root'
  doc.body.appendChild(root)
  const reload = vi.fn()
  const win: { __tavottoBoot?: Boot } = {}
  const session = opts.session ?? memoryStorage()
  const local = memoryStorage()
  if (opts.stored) local.map.set('tavotto.locale', opts.stored)
  const nav = { languages: opts.languages ?? ['zh-CN'], language: (opts.languages ?? ['zh-CN'])[0] }
  new Function('window', 'location', 'sessionStorage', 'localStorage', 'navigator', 'document', SOURCE)(
    win,
    { search: opts.search ?? '', reload },
    session,
    local,
    nav,
    doc,
  )
  return { win, root, reload, session, doc }
}

describe('index.html 开机看门狗', () => {
  it('应用入口按时求值（done）：撤销计时，不重载、不碰 #root，清掉重载计次', () => {
    const session = memoryStorage()
    session.map.set('tavotto.bootRetry', '1')
    const { win, root, reload } = run({ session })
    win.__tavottoBoot!.done()
    vi.advanceTimersByTime(TIMEOUT_MS * 2)
    expect(reload).not.toHaveBeenCalled()
    expect(root.childNodes.length).toBe(0)
    expect(session.map.has('tavotto.bootRetry')).toBe(false)
    vi.useRealTimers()
  })

  it('第一次失败（计时到）：静默重载一次并记下计次，不显示提示', () => {
    const { root, reload, session } = run()
    vi.advanceTimersByTime(TIMEOUT_MS - 1)
    expect(reload).not.toHaveBeenCalled()
    vi.advanceTimersByTime(1)
    expect(reload).toHaveBeenCalledTimes(1)
    expect(session.map.get('tavotto.bootRetry')).toBe('1')
    expect(root.childNodes.length).toBe(0)
    vi.useRealTimers()
  })

  it('入口 import 被拒（fail）立即生效，不等计时', () => {
    const { win, reload } = run()
    win.__tavottoBoot!.fail()
    expect(reload).toHaveBeenCalledTimes(1)
    vi.useRealTimers()
  })

  it('本标签页已经重载过还失败：显示一句话 +「重新加载」，不再自动重载', () => {
    const session = memoryStorage()
    session.map.set('tavotto.bootRetry', '1')
    const { win, root, reload } = run({ session })
    win.__tavottoBoot!.fail()
    expect(reload).not.toHaveBeenCalled()
    const alert = root.querySelector('[role="alert"]')!
    expect(alert.textContent).toContain(zhWorkspace.boot.loadFailed)
    const btn = root.querySelector<HTMLButtonElement>('[data-boot-reload]')!
    expect(btn.textContent).toBe(zhCommon.actions.reload)
    btn.click()
    expect(reload).toHaveBeenCalledTimes(1)
    vi.useRealTimers()
  })

  it('文案跟界面语言：系统英文 → 英文；手动选过中文时以手动为准', () => {
    const s1 = memoryStorage()
    s1.map.set('tavotto.bootRetry', '1')
    const en = run({ languages: ['en-GB'], session: s1 })
    en.win.__tavottoBoot!.fail()
    expect(en.root.textContent).toContain(enWorkspace.boot.loadFailed)
    expect(en.root.textContent).toContain(enCommon.actions.reload)
    vi.useRealTimers()

    const s2 = memoryStorage()
    s2.map.set('tavotto.bootRetry', '1')
    const zh = run({ languages: ['en-US'], stored: 'zh-CN', session: s2 })
    zh.win.__tavottoBoot!.fail()
    expect(zh.root.textContent).toContain(zhWorkspace.boot.loadFailed)
    vi.useRealTimers()
  })

  it('二档语言：手动选的日语、系统繁中都说自己的语言（同 normalizeLocale 的规则）', () => {
    const s1 = memoryStorage()
    s1.map.set('tavotto.bootRetry', '1')
    const ja = run({ languages: ['zh-CN'], stored: 'ja-JP', session: s1 })
    ja.win.__tavottoBoot!.fail()
    expect(ja.root.textContent).toContain(jaWorkspace.boot.loadFailed)
    expect(ja.root.textContent).toContain(jaCommon.actions.reload)
    vi.useRealTimers()

    const s2 = memoryStorage()
    s2.map.set('tavotto.bootRetry', '1')
    const tw = run({ languages: ['zh-Hant-HK'], session: s2 })
    tw.win.__tavottoBoot!.fail()
    expect(tw.root.textContent).toContain(twWorkspace.boot.loadFailed)
    vi.useRealTimers()

    // 认不出的语言（荷兰语）跳过，落到下一个认得的
    const s3 = memoryStorage()
    s3.map.set('tavotto.bootRetry', '1')
    const nl = run({ languages: ['nl-NL', 'de-AT'], session: s3 })
    nl.win.__tavottoBoot!.fail()
    expect(nl.root.textContent).toContain(deWorkspace.boot.loadFailed)
    vi.useRealTimers()
  })

  it('sessionStorage 用不了：直接显示提示，不会陷入重载循环', () => {
    const { win, root, reload } = run({ session: memoryStorage(true) })
    win.__tavottoBoot!.fail()
    expect(reload).not.toHaveBeenCalled()
    expect(root.querySelector('[data-boot-reload]')).not.toBeNull()
    vi.useRealTimers()
  })

  it('已撤销后再报失败（晚到的 import 拒绝）：什么都不做', () => {
    const { win, root, reload } = run()
    win.__tavottoBoot!.done()
    win.__tavottoBoot!.fail()
    vi.advanceTimersByTime(TIMEOUT_MS * 2)
    expect(reload).not.toHaveBeenCalled()
    expect(root.childNodes.length).toBe(0)
    vi.useRealTimers()
  })

  it('舞台（?stage=1）不装看门狗', () => {
    const { win, reload } = run({ search: '?stage=1' })
    expect(win.__tavottoBoot).toBeUndefined()
    vi.advanceTimersByTime(TIMEOUT_MS * 2)
    expect(reload).not.toHaveBeenCalled()
    vi.useRealTimers()
  })
})

describe('看门狗文案由构建插件从 locale JSON 搬运', () => {
  it('index.html 原文里占位符恰好一处，嵌入后不再剩下', () => {
    expect(indexHtml.split(BOOT_COPY_PLACEHOLDER).length - 1).toBe(1)
    expect(injectBootCopy(indexHtml)).not.toContain(BOOT_COPY_PLACEHOLDER)
  })

  it('嵌入的文案就是 locale JSON 里那两句（不另写一份）', () => {
    const copy = bootCopy()
    expect(copy['zh-CN']).toEqual({ text: zhWorkspace.boot.loadFailed, reload: zhCommon.actions.reload })
    expect(copy['en-US']).toEqual({ text: enWorkspace.boot.loadFailed, reload: enCommon.actions.reload })
    expect(copy['ja-JP']).toEqual({ text: jaWorkspace.boot.loadFailed, reload: jaCommon.actions.reload })
  })

  it('十一门界面语言都带着（与 SUPPORTED_LOCALES 同一个闭集）', () => {
    expect(Object.keys(bootCopy()).sort()).toEqual([...SUPPORTED_LOCALES].sort())
  })
})
