import { useEffect } from 'react'
import { currentProjectId } from '@/lib/session'
import { useDataFigureStore } from '@/store/dataFigureStore'
import { usePrepareStore, hasPrepareConnection } from '@/store/dataPrepareStore'

/** 「让 AI 整理数据」此刻可用吗：后端两道开关开着（探测）且有整理能用的连接（后端判：Key / 账号登录 / 内置 AI，订阅命令行不算）。`PrepareThread` 与备选区的引导句共用这一个判据。 */
export function usePrepareAvailable(): boolean {
  const choice = useDataFigureStore((s) => s.understandingChoice)
  const probed = usePrepareStore((s) => s.probed)
  useEffect(() => {
    void usePrepareStore.getState().probe()
  }, [])
  return probed?.pj === currentProjectId() && probed.ok && hasPrepareConnection(choice)
}
