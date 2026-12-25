/**
 * 显示一致性排查（只报告）：把真实引擎产出的 manifest 喂给真实的属性栏 / 图例卡 / 小样张，
 * 原样记下界面**此刻显示了什么**，不下判断——判断在 `scripts/dev/display_audit/compare.py`。
 * 平时没有 `DISPLAY_AUDIT_DIR` 就整组跳过；由 `scripts/dev/display_audit/run.py` 调起。
 */
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { describe, expect, it, vi } from 'vitest'

import type { Manifest } from '@/lib/api'
import { literal } from '@/i18n'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { useDocumentStore } from '@/store/documentStore'
import { useInspectorPrefs } from '@/store/inspectorPrefs'
import { useRenderStore } from '@/store/renderStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import { seedExactRender } from '@/test/renderFixtures'
import { queryAllOf, queryAtMostOne } from '@/test/requireOne'
import { emptyProject, type PanelObject } from '@/types/document'
import { ElementInspector } from './ElementInspector'
import { ElementSample } from './ElementSample'
import { pendingElementGlyph, sampleValues } from './pendingGlyph'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  engineRender: vi.fn(async () => new Promise(() => {})),
}))
globalThis.fetch = (async () => new Response('{}', { status: 200 })) as typeof fetch
Element.prototype.scrollIntoView ??= function scrollIntoView() {}
;(globalThis as unknown as { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const DIR = process.env.DISPLAY_AUDIT_DIR
const SHARD = (process.env.DISPLAY_AUDIT_SHARD ?? '0/1').split('/').map(Number)
const ROLES = new Set(['line', 'scatter', 'collection', 'fill', 'linecoll', 'bar_series', 'bar', 'errorbar', 'stem_series', 'patch', 'title', 'axis_label', 'text', 'ticks', 'legend_text', 'legend'])

const clean = (el: Element | null) => (el?.textContent ?? '').replace(/\s+/g, ' ').trim()

/** 一行控件此刻的样子：文字、输入框的值、混合标记、标记预览图 */
function rowOf(row: Element) {
  return {
    text: clean(row),
    inputs: [...row.querySelectorAll<HTMLInputElement>('input')].map((i) => ({
      type: i.type,
      value: i.value,
      placeholder: i.placeholder,
      checked: i.type === 'checkbox' ? i.checked : undefined,
    })),
    aria: [...row.querySelectorAll('[aria-label],[aria-checked],[aria-pressed]')].map((e) =>
      [e.getAttribute('aria-label'), e.getAttribute('aria-checked') ?? e.getAttribute('aria-pressed')],
    ),
    // 取色盘本身只吃合法色号，「无」要看色块自己的标记（ColorField 的 data-none）
    none: !!row.querySelector('[data-none]'),
    mixed: row.matches('[data-mixed]') || !!row.querySelector('[data-mixed]'),
    preview: queryAtMostOne(row, 'svg[data-marker-preview]')?.outerHTML ?? null,
  }
}

/** 按属性值建索引；同一个值出现两次 = 多渲染了一份，不许后一份悄悄盖掉前一份 */
function byAttr<T>(root: ParentNode, attr: string, read: (el: Element) => T): Record<string, T> {
  const out: Record<string, T> = {}
  for (const el of queryAllOf(root, `[${attr}]`)) {
    const key = el.getAttribute(attr)!
    if (key in out) throw new Error(`${attr}="${key}" 出现了不止一次`)
    out[key] = read(el)
  }
  return out
}

/** `patches` / `only` / `pending` 只有「改过之后」那一路（`edits.py`）才带 */
interface AuditFigure {
  stem: string
  manifest: Manifest
  patches?: PanelObject['overrides']
  /** 只取这几个元素 */
  only?: string[]
  /** 刚改、画面还没回来：manifest 是改之前的，界面靠覆盖层显示新值 */
  pending?: boolean
}

const fs = await import('node:fs')
const NAMES = DIR
  ? fs.readdirSync(DIR).filter((n) => n.endsWith('.json') && !n.endsWith('.ui.json')).sort().filter((_, i) => i % SHARD[1] === SHARD[0])
  : []

describe.skipIf(!DIR)('显示一致性排查：界面取样', () => {
  let seen = 0

  // 时限按份计：一片里有多少份随样图增长，整片共用一个时限迟早不够（夜跑实测一份约 16 秒）
  it.for(NAMES)('逐个元素取样 %s', { timeout: 180_000 }, async (name, { signal }) => {
    const data = JSON.parse(fs.readFileSync(`${DIR}/${name}`, 'utf8')) as { figures: AuditFigure[] }
    const out: Record<string, unknown> = {}
    for (const fig of data.figures) {
      // 超时只判红、不会停下这一份：自己停，免得与下一份同时改同一批 store
      signal.throwIfAborted()
      const bare = { id: 'p1', type: 'panel', x: 0, y: 0, w: 80, h: 57.6, fileId: `${fig.stem}.pdf`, overrides: [] } as unknown as PanelObject
      const panel: PanelObject = { ...bare, overrides: fig.patches ?? [] }
      useSelectionStore.getState().clear()
      useRenderStore.getState().clear()
      await useDocumentStore.getState().switchDocument(emptyProject(), `d_${fig.stem}`)
      useDocumentStore.getState().commit(literal('加面板'), (d) => { d.objects.push(panel) })
      seedExactRender(fig.pending ? bare : panel, fig.manifest)
      const ui: Record<string, unknown> = {}
      for (const el of fig.manifest.elements.filter((e) => (fig.only ? fig.only.includes(e.gid) : ROLES.has(e.role)))) {
        useInspectorPrefs.setState({ moreOpen: { [el.role]: true }, advancedOpen: { [el.role]: true } })
        useUiStore.setState({ elementPanelId: 'p1', selectedGids: [el.gid] })
        const host = document.createElement('div')
        document.body.appendChild(host)
        const root = createRoot(host)
        let error: string | undefined
        try {
          await act(async () => {
            root.render(
              <TooltipProvider>
                <ElementInspector panel={panel} />
                <div data-sample><ElementSample role={el.role} v={sampleValues(el.gid, fig.manifest, panel)} glyph={pendingElementGlyph(panel, el)} /></div>
              </TooltipProvider>,
            )
          })
        } catch (e) { error = String(e) }
        ui[el.gid] = {
          role: el.role,
          error,
          rows: byAttr(host, 'data-prop', rowOf),
          // 行下面的提示句（「本机未安装此字体……」）不在行里，单独记
          notes: [...host.querySelectorAll('p')].map(clean).join(' '),
          swatches: byAttr(host, 'data-legend-swatch', (s) => s.outerHTML),
          sample: queryAtMostOne(host, '[data-sample] svg')?.outerHTML ?? null,
        }
        seen += 1
        await act(async () => root.unmount())
        host.remove()
      }
      out[fig.stem] = ui
    }
    fs.writeFileSync(`${DIR}/${name.replace(/\.json$/, '.ui.json')}`, JSON.stringify(out))
  })

  it('至少取到一个元素', () => {
    expect(seen, '一个元素都没取到 = 空跑').toBeGreaterThan(0)
  })
})
