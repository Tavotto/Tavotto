/**
 * 「打开 Origin 工程」的开关：1.1.0 默认关，界面上没有任何 Origin 入口，`.opju` / `.opj` 当作不认识的文件。
 * 权威在后端（`engine/config.py::origin_projects_enabled`），经 `GET /api/experiments` 给；没读到之前当关着。
 */
import { create } from 'zustand'
import { fetchOriginProjectsEnabled } from '@/lib/api'

export const useOriginSwitch = create<{ on: boolean }>(() => ({ on: false }))

export const originEnabled = () => useOriginSwitch.getState().on

/** 读不到（老后端、请求失败）时保持原样 */
export async function loadOriginSwitch(): Promise<void> {
  const on = await fetchOriginProjectsEnabled()
  if (on !== null) useOriginSwitch.setState({ on })
}
