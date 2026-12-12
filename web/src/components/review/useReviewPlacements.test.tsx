/**
 * 审阅意见锚在画布标注（文字 / 形状…）上：回到应用后按标注对象 id 找到它，不被判成「原位置已变化」。
 * 主语：`useReviewPlacements` 给每条意见的 placement，对象是当前文档里的标注。
 */
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, describe, expect, it } from 'vitest'
import { literal } from '@/i18n'
import type { ReviewComment, ReviewShareDetail } from '@/lib/api'
import { useDocumentStore } from '@/store/documentStore'
import { useReviewStore } from '@/store/reviewStore'
import { useWorkspaceStore } from '@/store/workspaceStore'
import { emptyProject, type CanvasObject } from '@/types/document'
import { useReviewPlacements } from './useReviewPlacements'

;(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true

const note = {
  id: 'note1', type: 'text', x: 10, y: 10, w: 20, h: 6, text: 'hi', sizePt: 8, bold: false, color: '#000', align: 'left',
} as unknown as CanvasObject
const farNote = { ...note, id: 'far', x: 500 } as unknown as CanvasObject

const elementComment = (id: string, gid: string): ReviewComment =>
  ({
    id, v: 1, author: 'r', text: 'x', replies: [], resolved: false, created_at: 0,
    anchor: { kind: 'element', gid, box: [0.1, 0.1, 0.2, 0.1] },
  }) as unknown as ReviewComment

async function placementsFor(objects: CanvasObject[], gids: string[]) {
  await useDocumentStore.getState().switchDocument(emptyProject(), 'd_rp')
  useDocumentStore.getState().commit(literal('准备'), (d) => {
    d.page = { w: 150, h: 100 }
    d.objects = objects
  })
  useWorkspaceStore.setState({ mode: 'canvas' } as never)
  useReviewStore.setState({
    detail: { latest_version: 1, comments: gids.map((g, i) => elementComment(`c${i}`, g)), versions: [] } as unknown as ReviewShareDetail,
    changed: false,
  })
  let out: string[] = []
  const Probe = () => {
    out = useReviewPlacements().map((p) => p.placement)
    return null
  }
  const host = document.createElement('div')
  const root = createRoot(host)
  await act(async () => root.render(<Probe />))
  await act(async () => root.unmount())
  return out
}

afterEach(() => useReviewStore.setState({ detail: null }))

describe('审阅意见锚在画布标注上', () => {
  it('标注还在页面内：落在 element 上，不判 moved', async () => {
    expect(await placementsFor([note], ['note1'])).toEqual(['element'])
  })
  it('标注已删除 / 整个在页面外：moved', async () => {
    expect(await placementsFor([note], ['gone'])).toEqual(['moved'])
    expect(await placementsFor([farNote], ['far'])).toEqual(['moved'])
  })
})
