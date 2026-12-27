/**
 * 标注公式的排版结果在前端的缓存（ADR 0152 PR 4）。
 *
 * 结果由后端排（`/api/mathtext` → `engine/mathtypeset.py`，matplotlib mathtext），**导出读的是同一份**，
 * 所以画布上的公式与 PDF 里的逐点相同。这里只做三件事：按 (族, 源码) 记住结果、把同一拍里要的
 * 合成一次请求、在结果到达时通知订阅者。键与内容一一对应，与项目无关——不需要项目代际。
 */
import { useLayoutEffect, useSyncExternalStore } from 'react'
import { MATHTEXT_MAX_ITEMS, typesetMath, type MathBox } from './api'

export type { MathBox }

const results = new Map<string, MathBox>()
const pending = new Set<string>()
// 网络和解释器中断不是公式的属性。只保留本次失败的状态，等新视图或手动重试再请求。
// 通知订阅者会触发画布和预检重读，不能让这些重读反复发送同一批。
const interrupted = new Map<string, MathBox | undefined>()
let queued: { src: string; family: string }[] = []
let flushScheduled = false
const listeners = new Set<() => void>()
let version = 0

const keyOf = (src: string, family: string) => `${family}\u0000${src}`

function notify() {
  version++
  for (const l of listeners) l()
}

async function flush() {
  flushScheduled = false
  const batch = queued
  queued = []
  for (let i = 0; i < batch.length; i += MATHTEXT_MAX_ITEMS) {
    const chunk = batch.slice(i, i + MATHTEXT_MAX_ITEMS)
    let got: MathBox[] | undefined
    try {
      const reply = await typesetMath(chunk)
      if (reply?.ok && Array.isArray(reply.results) && reply.results.length === chunk.length) got = reply.results
    } catch {
      got = undefined
    }
    chunk.forEach((it, k) => {
      const key = keyOf(it.src, it.family)
      pending.delete(key)
      const box = got?.[k]
      if (box?.ok === true && Number.isFinite(box.width) && Array.isArray(box.segments)) {
        results.set(key, box)
      } else if (box?.ok === false && typeof box.error === 'string') {
        // 和 engine.mathtypeset.typeset_many 一样，只有稳定的语法错误才按源码长期复用。
        if (box.error === 'no_runtime' || box.error.startsWith('child_failed')) interrupted.set(key, box)
        else results.set(key, box)
      } else {
        interrupted.set(key, undefined)
      }
    })
    notify()
  }
}

/** 读缓存，首次读取时发请求。排版失败后只在视图重新需要这条公式时重试。 */
export function mathBoxOf(src: string, family: string): MathBox | undefined {
  const key = keyOf(src, family)
  const hit = results.get(key)
  if (hit || pending.has(key)) return hit
  if (interrupted.has(key)) return interrupted.get(key)
  pending.add(key)
  queued.push({ src, family })
  if (!flushScheduled) {
    flushScheduled = true
    queueMicrotask(() => void flush())
  }
  return undefined
}

/** 结果批次号：`subscribeMath` 的快照 */
export const mathVersion = (): number => version

export function subscribeMath(l: () => void): () => void {
  listeners.add(l)
  return () => listeners.delete(l)
}

/** React：公式结果到达时重渲染。未取得结果时，画布先保留源码。 */
export function useMathBox(src: string, family: string): MathBox | undefined {
  return useMathBoxes([src], family)[0]
}

export function mathInterrupted(src: string, family: string): boolean {
  return interrupted.has(keyOf(src, family))
}

/** 新视图（包括重试重挂的预览）只补排这次需要且曾中断的公式。 */
export function retryInterruptedMath(srcs: readonly string[], family: string) {
  let retry = false
  for (const src of srcs) {
    if (!interrupted.delete(keyOf(src, family))) continue
    mathBoxOf(src, family)
    retry = true
  }
  if (retry) notify()
}

/** React：一批公式（同一个族）的结果，按入参顺序；订阅只一次——缩略图的一行里公式个数不定，不能逐个调 hook */
export function useMathBoxes(srcs: readonly string[], family: string): (MathBox | undefined)[] {
  useSyncExternalStore(subscribeMath, () => version)
  // 每次渲染都有新数组，按实际内容识别一次新的请求。
  const signature = JSON.stringify(srcs)
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useLayoutEffect(() => retryInterruptedMath(srcs, family), [signature, family])
  return srcs.map((s) => mathBoxOf(s, family))
}

/**
 * 轮廓段 → SVG path 的 `d`（单位 em，**y 向下**：SVG 的 y = −公式的 y）。
 * 视口取 `0 −ascent width (ascent + descent)`，基线就在视口里 y = 0 处。
 */
export function mathPathData(box: MathBox): string {
  const out: string[] = []
  for (const seg of box.segments ?? []) {
    const [op, ...c] = seg as [string, ...number[]]
    const pts: string[] = []
    for (let k = 0; k + 1 < c.length; k += 2) pts.push(`${+c[k].toFixed(5)} ${+(-c[k + 1]).toFixed(5)}`)
    out.push(op + (pts.length ? ' ' + pts.join(' ') : ''))
  }
  return out.join(' ')
}

/** 测试用：清掉缓存与在途状态 */
export function __resetMathForTests() {
  results.clear()
  interrupted.clear()
  pending.clear()
  queued = []
  flushScheduled = false
  notify()
}
