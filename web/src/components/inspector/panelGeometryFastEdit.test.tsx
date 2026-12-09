/**
 * 单图编辑（快速编辑）里属性页不显示 X / Y（体验报告 v3.1 第 2 条 2B）：
 * 页面、网格与参考线在单图编辑中都已让开，X / Y 只是这张图在隐藏页面上的坐标。
 * 主语：选中的面板**正是**单图编辑中的那张图时，位置字段不渲染、分区标题为「尺寸」；
 * 回到排版（加入第二张图）后 X / Y 原样回来且数值不变。只读模式，不改文档。
 */
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'

import { literal, t } from '@/i18n'
import { TooltipProvider } from '@/components/ui/Tooltip'
import { useDocumentStore } from '@/store/documentStore'
import { useUiStore } from '@/store/uiStore'
import { useWorkspaceStore } from '@/store/workspaceStore'
import { emptyProject, type PanelObject } from '@/types/document'
import { PanelSection } from './PanelSection'

globalThis.fetch = (async () => new Response('{}', { status: 200 })) as typeof fetch
declare global {
  // eslint-disable-next-line no-var
  var IS_REACT_ACT_ENVIRONMENT: boolean
}
globalThis.IS_REACT_ACT_ENVIRONMENT = true

const panelOf = (): PanelObject =>
  ({
    id: 'p1',
    type: 'panel',
    x: 34.4,
    y: 19.5,
    w: 81.3,
    h: 61,
    fileId: 'fig1.pdf',
    fileKind: 'pdf',
    nativeW: 81.3,
    nativeH: 61,
    script: 'fig1.py',
    overrides: [],
  }) as unknown as PanelObject

let root: Root
let host: HTMLDivElement

const field = (prop: string) => host.querySelector(`[data-inspector-prop="${prop}"]`)
const titles = () => [...host.querySelectorAll('section > header h3')].map((h) => h.textContent?.trim())

async function render() {
  const panel = useDocumentStore.getState().doc.objects[0] as PanelObject
  await act(async () => {
    root.render(
      <TooltipProvider>
        <PanelSection objs={[panel]} />
      </TooltipProvider>,
    )
  })
}

beforeEach(async () => {
  localStorage.clear()
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_geometry_fast_edit')
  useDocumentStore.getState().commit(literal('放面板'), (d) => {
    d.objects.push(panelOf())
  })
  useUiStore.setState({ cropTargetId: null, cropBaseline: null, elementPanelId: null })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  useWorkspaceStore.setState({ mode: 'layout', activePanelId: null })
})

describe('单图编辑隐藏 X / Y', () => {
  it('单图编辑中那张图：没有 X / Y，分区标题为「尺寸」，W 仍在', async () => {
    useWorkspaceStore.setState({ mode: 'fast_edit', activePanelId: 'p1' })
    await render()
    expect(field('panel.x')).toBeNull()
    expect(field('panel.y')).toBeNull()
    expect(field('panel.w')).not.toBeNull()
    expect(titles()).toContain(t('panel.geometrySizeOnly', { ns: 'inspector' }))
    expect(titles()).not.toContain(t('panel.geometry', { ns: 'inspector' }))
  })

  it('排版中：X / Y 照常显示，标题仍是「位置与尺寸」，文档坐标不变', async () => {
    useWorkspaceStore.setState({ mode: 'layout', activePanelId: null })
    await render()
    expect(field('panel.x')).not.toBeNull()
    expect(field('panel.y')).not.toBeNull()
    expect(titles()).toContain(t('panel.geometry', { ns: 'inspector' }))
    const p = useDocumentStore.getState().doc.objects[0] as PanelObject
    expect([p.x, p.y]).toEqual([34.4, 19.5])
  })

  it('单图编辑的是另一张图时（防御）：本面板的 X / Y 不隐藏', async () => {
    useWorkspaceStore.setState({ mode: 'fast_edit', activePanelId: 'other' })
    await render()
    expect(field('panel.x')).not.toBeNull()
  })
})
