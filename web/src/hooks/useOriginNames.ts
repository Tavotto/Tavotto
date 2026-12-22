import { useEffect, useState } from 'react'
import { fetchDependencyOffer } from '@/lib/api'
import { draftFromOffer } from '@/lib/importOrigin'
import { captureProjectEpoch } from '@/lib/projectEpoch'

/**
 * 「运行前要确认包名」那张准备卡的标题要直接写出是哪个库（新手夜跑 12-14 至 12-21：只说「有 1 个库要你确认包名」，
 * 要点「详情」才知道是 humanize）。会话报告里只有计数与原因码、不带名字，所以卡片显示这一态时向本机后端取一份依赖载荷、
 * 读它的 `origins[]`（与点主按钮打开「确认包名」框是同一个端点、同一个 `draftFromOffer`）。
 *
 * 取不到 / 还没回来就返回空数组，调用方退回只带计数的那句；一份（项目代际 + 脚本 + 配置修订）只取一次。
 */
const cache = new Map<string, string[]>()

export function useOriginNames(script: string | null, revision: number | string | null, enabled: boolean): string[] {
  // 缓存键带上项目代际：config_revision 每个后端会话都从 1 起，不同项目里同名脚本（plot.py）不能互相命中
  const epoch = captureProjectEpoch()
  const key = script ? `${epoch.pj ?? ''}\n${epoch.generation}\n${script}\n${revision ?? ''}` : null
  const [names, setNames] = useState<string[]>(() => (key ? (cache.get(key) ?? []) : []))
  useEffect(() => {
    if (!enabled || !key || !script) {
      setNames([])
      return
    }
    const hit = cache.get(key)
    if (hit) {
      setNames(hit)
      return
    }
    setNames([])
    const guard = captureProjectEpoch()
    let live = true
    Promise.resolve(fetchDependencyOffer(script))
      .then((res) => {
        const offer = res?.offer
        if (!live || !guard.still() || !offer) return
        const found = draftFromOffer(offer).names
        cache.set(key, found)
        setNames(found)
      })
      .catch(() => {})
    return () => {
      live = false
    }
  }, [enabled, key, script])
  return names
}
