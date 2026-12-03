import { useEffect, useState } from 'react'
import { fetchAiCapabilities } from '@/lib/api'
import { useAiStore } from '@/store/aiStore'

/** 能力接口读到的「数据页反馈入口」开关（本机级，不随项目变）：读到一次就记住，读不到当关 */
let cached: boolean | null = null
let inflight: Promise<void> | null = null

export function resetDataFeedbackProbe(): void {
  cached = null
  inflight = null
}

/**
 * 「反馈这次出图」入口此刻该不该出现（ADR 0231 一期；后端 `ai.data_figure.feedback`，默认关，能力字段 `data_feedback_available`）。
 * 助手面板已经探测过就直接用它的结果；否则问一次能力接口。老后端 / 读不到 = 关，不报错。
 */
export function useDataFeedbackAvailable(): boolean {
  const caps = useAiStore((s) => s.caps)
  const [probed, setProbed] = useState<boolean | null>(cached)
  useEffect(() => {
    if (caps || cached !== null) return
    inflight ??= fetchAiCapabilities(false)
      .then((c) => {
        cached = c?.data_feedback_available === true
      })
      .catch(() => {
        /* 读不到当关 */
      })
      .finally(() => {
        inflight = null
      })
    let live = true
    void inflight.then(() => {
      if (live) setProbed(cached)
    })
    return () => {
      live = false
    }
  }, [caps])
  return caps ? caps.data_feedback_available === true : probed === true
}
