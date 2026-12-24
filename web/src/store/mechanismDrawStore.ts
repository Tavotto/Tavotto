import { create } from 'zustand'
import type { AiCapabilities } from '@/lib/api'
import { changePlanEnabled } from '@/lib/changePlanSwitch'
import { engineTransport } from '@/lib/engineTransport'
import { useAiStore } from './aiStore'
import { licenseHas, useLicenseStore } from './licenseStore'
import { useSelectionStore } from './selectionStore'
import { useUiStore } from './uiStore'

/**
 * 「绘制机理图」这一步（ADR 0223 修订 2026-12-24）：助手面板此刻是不是在画整张图。唯一的入口是助手输入框里的图标（维护者 2026-12-24：只放一处、只有 Pro 用户看得到）。
 *
 * 目前是 Pro 用户的超前体验。**放开给所有人只改引擎 `drawhost.EARLY_ACCESS` 一处**：能力接口随之回 `open`，
 * 这里的授权判断与「超前体验」标记一起消失，前端不用改。
 */
export const MECHANISM_FEATURE = 'mechanism-diagram'

export const useMechanismDrawStore = create<{ active: boolean; set: (active: boolean) => void }>((set) => ({
  active: false,
  set: (active) => set({ active }),
}))

type Access = 'hidden' | 'early' | 'open'

/** 入口怎么画：`hidden` 不出现（没有 Pro 也是）；`early` 能用、标着超前体验；`open` 能用、不带标记 */
export function mechanismAccess(caps: AiCapabilities | null, status: ReturnType<typeof useLicenseStore.getState>['status']): Access {
  if (engineTransport() || !caps?.mechanism_draw || !changePlanEnabled(caps)) return 'hidden'
  if (caps.mechanism_draw === 'open') return 'open'
  return licenseHas(status, MECHANISM_FEATURE) ? 'early' : 'hidden'
}

export function useMechanismAccess(): Access {
  const caps = useAiStore((s) => s.caps)
  const status = useLicenseStore((s) => s.status)
  return mechanismAccess(caps, status)
}

/** 进入绘制：先放开画布上选着的东西，助手才不会对着某一张图 */
export function openMechanismDraw(): void {
  useUiStore.getState().setElementPanel(null)
  useSelectionStore.getState().clear()
  useMechanismDrawStore.getState().set(true)
}
