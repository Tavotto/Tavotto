/**
 * 舞台认真组件的锚点在中英两种界面语言下都认得出同一个元素（Codex P1：英文界面下按中文原文找按钮全部落空）。
 * 判据的主语：放回夹具快照、挂真工作台与真导出对话框之后，`anchors.ts` 里每个找控件 / 判状态的函数在 zh-CN 与 en-US 下
 * 找到的元素——两种语言下都找得到、是同一个位置上的同一种控件；zh-CN 下它的文字正是原来舞台按原文认的那一句（锚点没指错）。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { ExportDialog } from '@/components/ExportDialog'
import { WorkspaceFrame } from '@/components/WorkspaceFrame'
import { IconProvider } from '@/components/ui/Icon'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { applyLocale, initI18n, type Locale } from '@/i18n'
import { EngineError } from '@/lib/api'
import { setEngineTransport } from '@/lib/engineTransport'
import { EXPORT_RESULT, EXPORT_START, LAYOUT_PREVIEW, TARGET_SELECTOR, findLayoutPreviewButton, findTarget, isLayoutPreviewOn } from './anchors'
import { applyMoment, loadStory, type Moment } from './seed'

class NoopResizeObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver = NoopResizeObserver as unknown as typeof ResizeObserver
;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const LOCALES: Locale[] = ['zh-CN', 'en-US']

beforeAll(async () => {
  initI18n('zh-CN')
  setEngineTransport({
    render: () => new Promise(() => {}),
    previewPngUrl: () => Promise.reject(new EngineError('stage has no engine')),
    panelSrc: () => null,
  })
  for (const key of ['line_band-1', 'script-0']) expect(await loadStory(key)).toBe(true)
})
afterAll(async () => {
  await applyLocale('zh-CN')
})

/** 按某一门语言挂起某一刻的真工作台 + 导出对话框；回调里找元素，结束卸载 */
async function withMoment<T>(locale: Locale, m: Moment, story: string | null, fn: (host: HTMLElement) => T | Promise<T>): Promise<T> {
  await applyLocale(locale)
  applyMoment(m, story)
  const host = document.createElement('div')
  document.body.appendChild(host)
  const root: Root = createRoot(host)
  try {
    await act(async () => {
      root.render(
        <IconProvider>
          <TooltipProvider>
            <WorkspaceFrame />
            <ExportDialog />
          </TooltipProvider>
        </IconProvider>,
      )
    })
    return await fn(host)
  } finally {
    act(() => root.unmount())
    host.remove()
  }
}

/** 一个元素在两种语言下的「身份」：标签名 + 它身上的 data-* 属性（不含会随文字变的东西） */
const identity = (el: Element | null) =>
  el
    ? `${el.tagName}|${[...el.attributes]
        .filter((a) => a.name.startsWith('data-'))
        .map((a) => `${a.name}=${a.value}`)
        .sort()
        .join(',')}`
    : null
const text = (el: Element | null) => (el as HTMLElement | null)?.textContent?.trim() ?? ''

/** zh-CN 下的那句原文（只用来核锚点指对了地方；舞台本身已不再认文字） */
const ZH = {
  prepRun: '打开并运行',
  exportStart: /^开始导出/,
  layoutPreview: '版面预览',
}

describe('脚本路：准备卡「打开并运行」与图例位置（S0 / S2）', () => {
  it('S0：两种语言下指示圈落在同一颗主按钮上', async () => {
    const seen: (string | null)[] = []
    for (const locale of LOCALES) {
      await withMoment(locale, 'S0', 'script-0', (host) => {
        const el = findTarget('prep-run', host) as Element | null
        expect(el, `${locale}：认不出准备卡的「打开并运行」`).not.toBeNull()
        expect(host.querySelectorAll(TARGET_SELECTOR['prep-run']).length).toBe(1)
        if (locale === 'zh-CN') expect(text(el)).toBe(ZH.prepRun)
        seen.push(identity(el))
      })
    }
    expect(seen[0]).toBe(seen[1])
  })

  it('S2：图例位置器的右下 / 下中两格两种语言下都找得到', async () => {
    const seen: (string | null)[] = []
    for (const locale of LOCALES) {
      await withMoment(locale, 'S2', 'script-0', (host) => {
        const a = findTarget('legend-0', host) as Element | null
        const b = findTarget('legend-1', host) as Element | null
        expect(a, `${locale}：右下`).not.toBeNull()
        expect(b, `${locale}：下中`).not.toBeNull()
        expect(host.querySelectorAll(TARGET_SELECTOR['legend-0']).length).toBe(1)
        expect(host.querySelectorAll(TARGET_SELECTOR['legend-1']).length).toBe(1)
        if (locale === 'zh-CN') {
          expect(a!.getAttribute('aria-label')).toBe('右下')
          expect(b!.getAttribute('aria-label')).toBe('下中')
        }
        seen.push(`${identity(a)}#${identity(b)}`)
      })
    }
    expect(seen[0]).toBe(seen[1])
  })
})

describe('导出：「开始导出」与「版面预览」点得到（I / J）', () => {
  for (const m of ['I', 'J'] as Moment[]) {
    it(`${m}：两种语言下找到的是同一颗「开始导出」与同一格「版面预览」`, async () => {
      const seen: (string | null)[] = []
      for (const locale of LOCALES) {
        await withMoment(locale, m, 'line_band-1', () => {
          // 导出对话框挂在 body 下的浮层里（portal），不在 host 里
          const host = document
          const start = host.querySelector(EXPORT_START)
          expect(start, `${locale}：认不出「开始导出」`).not.toBeNull()
          expect(findTarget('export-run', host)).toBe(start)
          expect(host.querySelectorAll(EXPORT_START).length).toBe(1)
          expect(host.querySelectorAll(LAYOUT_PREVIEW).length).toBe(1)
          const layout = findLayoutPreviewButton(host)
          expect(layout, `${locale}：认不出「版面预览」`).not.toBeNull()
          if (locale === 'zh-CN') {
            expect(text(start)).toMatch(ZH.exportStart)
            expect(text(layout)).toBe(ZH.layoutPreview)
          }
          // 导出之后（J）结果行在：舞台据此去点「版面预览」、报「导出完成」
          expect(host.querySelector(EXPORT_RESULT) != null).toBe(m === 'J')
          // 点下去，预览框切到版面预览（`data-export-preview-mode`）——舞台导出站判「切好了」认的就是它
          expect(isLayoutPreviewOn(host)).toBe(false)
          expect(layout!.disabled).toBe(false)
          act(() => layout!.click())
          expect(isLayoutPreviewOn(host)).toBe(true)
          seen.push(`${identity(start)}#${identity(layout)}`)
        })
      }
      expect(seen[0]).toBe(seen[1])
    })
  }
})

describe('舞台的语言跟命令走（StageCommand.locale）', () => {
  it('首条命令是 en-US 就切到英文；外层换成 zh-CN 的命令就切回；不写语言偏好', async () => {
    await applyLocale('zh-CN')
    const { StageApp } = await import('./StageApp')
    const { IDLE_COMMAND } = await import('./protocol')
    const { currentLocale } = await import('@/i18n')
    const { LOCALE_STORAGE_KEY } = await import('@/i18n/locale')
    const stored = () => {
      try {
        return window.localStorage.getItem(LOCALE_STORAGE_KEY)
      } catch {
        return null
      }
    }
    const before = stored()
    // 舞台只收上级窗口发来的命令：jsdom 里没有上级，换一个假的（收舞台报上来的消息即丢）
    const fakeParent = { postMessage: () => undefined } as unknown as Window
    const parentDesc = Object.getOwnPropertyDescriptor(window, 'parent')
    Object.defineProperty(window, 'parent', { configurable: true, get: () => fakeParent })
    const host = document.createElement('div')
    document.body.appendChild(host)
    const root = createRoot(host)
    try {
      await act(async () => {
        root.render(
          <IconProvider>
            <TooltipProvider>
              <StageApp initial={{ ...IDLE_COMMAND, locale: 'en-US' }} />
            </TooltipProvider>
          </IconProvider>,
        )
      })
      expect(currentLocale()).toBe('en-US')
      expect(document.documentElement.lang).toBe('en-US')
      await act(async () => {
        window.dispatchEvent(new MessageEvent('message', { data: { ...IDLE_COMMAND, locale: 'zh-CN' }, origin: window.location.origin, source: fakeParent as unknown as MessageEventSource }))
      })
      expect(currentLocale()).toBe('zh-CN')
      expect(document.documentElement.lang).toBe('zh-CN')
      expect(stored()).toBe(before)
    } finally {
      act(() => root.unmount())
      host.remove()
      if (parentDesc) Object.defineProperty(window, 'parent', parentDesc)
      else delete (window as { parent?: unknown }).parent
      await applyLocale('zh-CN')
    }
  })
})
