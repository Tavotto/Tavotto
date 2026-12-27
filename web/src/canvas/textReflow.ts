/**
 * 同一份 DOM 的文字使用一个 ResizeObserver，尺寸按本次布局成批读出再同步写回。
 * 每个元素都只交给负责渲染它的 TextView。移除最后一个时断开，不保留文档数据。
 */
import { createContext, useLayoutEffect, useMemo } from 'react'
import { captureProjectEpoch } from '@/lib/projectEpoch'
import { useDocumentStore } from '@/store/documentStore'
import { writeMeasured, writeMeasurements, type MeasuredChange } from './measuredWriteback'

/**
 * null 用于独立渲染。隐藏图层虽然保留 DOM，不能观察或回写。
 * 每个活跃图层一份登记表，只有换图、换文档才换表。同一图层的普通编辑不重挂所有文字。
 */
type Layer = {
  documentId: string
  loadSeq: number
  canvasId: string
  initial: Set<MeasuredChange>
}
export const TextLayer = createContext<Layer | 'hidden' | null>(null)

export function useTextLayer(active: boolean): Layer | 'hidden' {
  const loadSeq = useDocumentStore((s) => s.loadSeq)
  const canvasId = useDocumentStore((s) => s.activeCanvasId)
  const documentId = useDocumentStore((s) => s.documentId)
  const layer = useMemo<Layer | 'hidden'>(() => active
    ? { documentId, loadSeq, canvasId, initial: new Set() }
    : 'hidden', [active, documentId, loadSeq, canvasId])

  // React 先跑各文字的布局 effect，再到对象图层。初次显示 / 追加图组在同一轮收齐，
  // 在首帧、自动保存和下一次手势之前写回。子节点自己切换编辑态时由 TextView 直接写。
  useLayoutEffect(() => {
    if (layer === 'hidden' || !layer.initial.size) return
    const changes = [...layer.initial]
    layer.initial.clear()
    const state = useDocumentStore.getState()
    if (state.loadSeq !== layer.loadSeq || state.documentId !== layer.documentId ||
        state.activeCanvasId !== layer.canvasId) return
    writeMeasurements(changes)
  })
  return layer
}

/** 登记一次来自本轮图层渲染的尺寸修正。独立编辑没有父图层参与时就地写回。 */
export function recordMeasurement(layer: Layer | null, change: MeasuredChange): (() => void) | undefined {
  if (!layer) {
    writeMeasured(change.id, change.apply)
    return
  }
  layer.initial.add(change)
  return () => { layer.initial.delete(change) }
}

type Read = (entry: ResizeObserverEntry) => MeasuredChange | null
type Batch = { readings: Map<Element, Read>; observer: ResizeObserver }
const active = new WeakMap<Document, Batch>()

function pool(document: Document): Batch {
  const current = active.get(document)
  if (current) return current
  const readings = new Map<Element, Read>()
  const observer = new ResizeObserver((entries) => {
    const changes: MeasuredChange[] = []
    for (const entry of entries) {
      const change = readings.get(entry.target)?.(entry)
      if (change) changes.push(change)
    }
    writeMeasurements(changes)
  })
  const fresh = { readings, observer }
  active.set(document, fresh)
  return fresh
}

export function observeTextBlock(el: HTMLElement, read: Read): () => void {
  const document = el.ownerDocument
  const { readings, observer } = pool(document)
  const { documentId, loadSeq, activeCanvasId } = useDocumentStore.getState()
  const project = captureProjectEpoch()
  const guarded = (entry: ResizeObserverEntry) => {
    const state = useDocumentStore.getState()
    if (!project.still() || !el.isConnected || state.loadSeq !== loadSeq ||
        state.documentId !== documentId || state.activeCanvasId !== activeCanvasId) return null
    return read(entry)
  }
  readings.set(el, guarded)
  observer.observe(el, { box: 'border-box' })
  return () => {
    if (readings.get(el) !== guarded) return
    readings.delete(el)
    if (readings.size) {
      observer.unobserve(el)
    } else {
      observer.disconnect()
      active.delete(document)
    }
  }
}
