/**
 * 捕获进画布的 R 图（`capture_source: 'ggplot2'`）以脚本名命名，不用内部身份里的哈希
 * （`ggplot2-2b12…`）；Python 图的规则不变：用描述符里的 stem（#2891）。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { descriptorName, type CapturedFigureDescriptor } from '@/lib/api'
import { emptyProject } from '@/types/document'
import { useDocumentStore } from './documentStore'
import { useViewportStore } from './viewportStore'
import { addRuntimePanelToCanvas, useWorkspaceStore } from './workspace'

globalThis.fetch = (async () => new Response('{}', { status: 200 })) as typeof fetch

const desc = (over: Partial<CapturedFigureDescriptor>): CapturedFigureDescriptor => ({
  asset_id: 'runtime:fig5_growth.R#ggplot2-2b1215313ab338b4a4261df9',
  script: 'fig5_growth.R',
  entry: '__main__',
  stem: 'ggplot2-2b1215313ab338b4a4261df9',
  capture_source: 'ggplot2',
  execution_profile: 'native',
  original_artifact: null,
  size_mm: [80, 60],
  source_fingerprint: 'f',
  can_writeback_artifact: false,
  can_writeback_source: false,
  ...over,
})

beforeEach(async () => {
  vi.stubGlobal('matchMedia', (q: string) => ({ matches: false, media: q, addEventListener() {}, removeEventListener() {} }))
  useWorkspaceStore.getState().clear()
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_name')
  useViewportStore.setState({ zoom: 1, panX: 0, panY: 0, fitted: false })
  useViewportStore.getState().setViewRect({ left: 0, top: 0, width: 800, height: 600 })
})

describe('R 图的图名', () => {
  it('descriptorName：ggplot2 取脚本名（去目录去扩展名）；其余仍是 stem', () => {
    expect(descriptorName(desc({}))).toBe('fig5_growth')
    expect(descriptorName(desc({ script: 'figs/sub/Fig 2.R' }))).toBe('Fig 2')
    expect(descriptorName(desc({ capture_source: 'savefig', script: 'fig.py', stem: 'growth' }))).toBe('growth')
  })

  it('加到画布后面板名是脚本名，不是哈希', () => {
    const panel = addRuntimePanelToCanvas(desc({}))!
    expect(panel.name).toBe('fig5_growth')
  })
})
