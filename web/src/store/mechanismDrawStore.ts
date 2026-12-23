import { create } from 'zustand'
import type { AiCapabilities } from '@/lib/api'
import { changePlanEnabled } from '@/lib/changePlanSwitch'
import { engineTransport } from '@/lib/engineTransport'
import { useAiStore } from './aiStore'
import { licenseHas, licenseVisible, useLicenseStore } from './licenseStore'
import { useSelectionStore } from './selectionStore'
import { useUiStore } from './uiStore'

/**
 * 「绘制机理图」这一步（ADR 0223 修订 2026-12-24）：助手面板此刻是不是在画整张图。三个入口（助手顶行、空白画布、⌘K）都调 `openMechanismDraw`。
 *
 * 目前是 Pro 用户的抢先体验。**放开给所有人只改引擎 `drawhost.EARLY_ACCESS` 一处**：能力接口随之回 `open`，
 * 这里的授权判断与「抢先体验」标记一起消失，前端不用改。
 */
export const MECHANISM_FEATURE = 'mechanism-diagram'

export const useMechanismDrawStore = create<{ active: boolean; set: (active: boolean) => void }>((set) => ({
  active: false,
  set: (active) => set({ active }),
}))

type Access = 'hidden' | 'locked' | 'early' | 'open'

/** 入口怎么画：`hidden` 不出现；`locked` 出现、点了去 Pro 页；`early` 能用、标着抢先体验；`open` 能用、不带标记 */
export function mechanismAccess(caps: AiCapabilities | null, status: ReturnType<typeof useLicenseStore.getState>['status']): Access {
  if (engineTransport() || !caps?.mechanism_draw || !changePlanEnabled(caps)) return 'hidden'
  if (caps.mechanism_draw === 'open') return 'open'
  if (licenseHas(status, MECHANISM_FEATURE)) return 'early'
  return licenseVisible(status) ? 'locked' : 'hidden'
}

export function useMechanismAccess(): Access {
  const caps = useAiStore((s) => s.caps)
  const status = useLicenseStore((s) => s.status)
  return mechanismAccess(caps, status)
}

export function openMechanismDraw(): void {
  const access = mechanismAccess(useAiStore.getState().caps, useLicenseStore.getState().status)
  if (access === 'hidden') return
  if (access === 'locked') return useUiStore.getState().setProOpen(true)
  useUiStore.getState().setElementPanel(null)
  useSelectionStore.getState().clear()
  useUiStore.getState().setRightTab('assistant')
  useMechanismDrawStore.getState().set(true)
}
