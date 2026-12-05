/**
 * 数据页：候选图上还有字形画不出的文字（会显示成方框）时，图下写一句灰字（`data-candidate-glyph-gap`）。
 * 主语：后端对**当前预览的那一张**图的事实（store 的 `glyphGaps[id]`），不是前端自己判列名里有没有汉字；没有缺字就不占位。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, describe, expect, it } from 'vitest'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { i18n } from '@/i18n'
import { candidatesFromResponse } from '@/lib/dataFigureAdapter'
import { CandidateStage } from './CandidateStage'

declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

let root: Root
let host: HTMLDivElement
const qa = <T extends Element = HTMLElement>(s: string) => [...document.querySelectorAll<T>(s)]
afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  document.body.innerHTML = ''
})
const item = (id: string, code: string) => ({ id, title_code: code, why_code: code, recommended: id === 'a', unplotted: { count: 0, code: null }, thumbnail_url: `/t/${id}`, thumbnail_status: 'pending' as const })
const show = async (glyphGaps: Record<string, boolean> | undefined) => {
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
  const items = candidatesFromResponse([item('a', 'points_mean'), item('b', 'box_points')], 'pa')
  await act(async () =>
    root.render(
      <TooltipProvider>
        <CandidateStage items={items} thumbs={{ a: 'ready', b: 'ready' }} glyphGaps={glyphGaps} drawingId={null} previewKey={null} onPreview={() => {}} onCreate={() => {}} onThumb={() => {}} />
      </TooltipProvider>,
    ),
  )
}

describe('图上有画不出的字：图下一句灰字', () => {
  it('当前预览的这张有缺字：恰好一处，中文原句，小灰字、没有底色块 / 图标', async () => {
    await show({ a: true })
    const lines = qa('[data-candidate-glyph-gap]')
    expect(lines).toHaveLength(1)
    expect(lines[0]!.textContent).toBe('图中部分文字缺少可用字体，将显示为方框。')
    expect(lines[0]!.tagName).toBe('P')
    expect(lines[0]!.className).toContain('text-ink-3')
    expect(lines[0]!.className).not.toMatch(/\bbg-|border|text-(red|danger|warn)/)
    expect(lines[0]!.querySelector('svg')).toBeNull()
  })

  it('没有缺字（或还没问到）：不出现、不占位', async () => {
    await show({})
    expect(qa('[data-candidate-glyph-gap]')).toHaveLength(0)
    document.body.innerHTML = ''
    host.remove()
    await show(undefined)
    expect(qa('[data-candidate-glyph-gap]')).toHaveLength(0)
  })

  it('只看当前预览的那张：缺字的是另一张时这一张下面没有', async () => {
    await show({ b: true })
    expect(qa('[data-candidate-glyph-gap]')).toHaveLength(0)
  })

  it('英文界面', async () => {
    await i18n.changeLanguage('en-US')
    try {
      await show({ a: true })
      expect(qa('[data-candidate-glyph-gap]')[0]!.textContent).toBe('Some text in the figure has no available font and will appear as boxes.')
    } finally {
      await i18n.changeLanguage('zh-CN')
    }
  })
})
