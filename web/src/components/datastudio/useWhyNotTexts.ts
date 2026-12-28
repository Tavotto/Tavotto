import { useEffect, useState } from 'react'
import { fetchOnlineWhyNot, type AiDataWhyNotCode } from '@/lib/api'

type Texts = Partial<Record<AiDataWhyNotCode, string>>

/** 每种语言取过的文字：舞台重挂时先用它，不闪回译文 */
const taken = new Map<string, Texts>()
/** 正在进行的那一轮。只合并同时发出的请求；多久联网一次由后端定（成功一天一次，失败一小时后可再试） */
const loading = new Map<string, Promise<void>>()

/** 正显示着的舞台：文字到了一起重画 */
const changed = new Set<() => void>()

async function load(locale: string) {
  // 已有文字就不必再读本机的那份
  for (const refresh of taken.has(locale) ? [true] : [false, true]) {
    try {
      const { why_not } = await fetchOnlineWhyNot(locale, refresh)
      taken.set(locale, why_not ?? {})
      changed.forEach((f) => f())
    } catch {
      /* 离线 / 后端没响应：保持现状，下次打开再问 */
    }
  }
}

/** 「为什么不是这张」的线上文字（ADR 0257）：先读本机的，再让后端到点取一次；取不到就是空的，界面用应用里的译文 */
export function useWhyNotTexts(locale: string): Texts {
  const [, bump] = useState(0)
  useEffect(() => {
    const redraw = () => bump((n) => n + 1)
    changed.add(redraw)
    if (!loading.has(locale)) loading.set(locale, load(locale).finally(() => loading.delete(locale)))
    return () => { changed.delete(redraw) }
  }, [locale])
  return taken.get(locale) ?? {}
}

export function resetWhyNotTextsForTest() {
  taken.clear()
  loading.clear()
}
