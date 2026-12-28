import { useEffect, useState } from 'react'
import { fetchOnlineWhyNot, type AiDataWhyNotCode } from '@/lib/api'

type Texts = Partial<Record<AiDataWhyNotCode, string>>

/** 每种语言取过的文字；备选重出时舞台会重挂，不重复请求 */
const taken = new Map<string, Texts>()
const asked = new Set<string>()

/** 「为什么不是这张」的线上文字（ADR 0257）：先读本机的，再让后端到点取一次；取不到就是空的，界面用应用里的译文 */
export function useWhyNotTexts(locale: string): Texts {
  const [, bump] = useState(0)
  useEffect(() => {
    if (asked.has(locale)) return
    asked.add(locale)
    const load = async (refresh: boolean) => {
      try {
        const { why_not } = await fetchOnlineWhyNot(locale, refresh)
        taken.set(locale, why_not ?? {})
        bump((n) => n + 1)
      } catch {
        /* 离线 / 后端没响应：保持现状 */
      }
    }
    void load(false).then(() => load(true))
  }, [locale])
  return taken.get(locale) ?? {}
}

export function resetWhyNotTextsForTest() {
  taken.clear()
  asked.clear()
}
