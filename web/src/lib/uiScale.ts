/**
 * 界面大小（设置 › 通用 › 界面大小；反馈 TVM-PW9K，维护者 2026-12-30 定三档）。
 *
 * 只有桌面版有：由壳对整个 WebView 做整页缩放（`set_ui_scale` 命令，`src-tauri/src/ui_scale.rs`），浏览器里
 * 用浏览器自己的缩放，这一行不出现。整页缩放之后 CSS 像素变大、`innerWidth` 变小，所有布局断点自然按
 * 「放大后还剩多少地方」走，不需要第二套断点。
 *
 * 两个量分开：**偏好**住在 `uiStore.uiScale`；**已生效的倍率**在 `lib/uiScaleState`（`appliedUiScale`），只有壳答应了才变——
 * 旧壳 / 命令被拒时它停在 1，按它换算的坐标与画布百分比就不会错位。
 *
 * 入口 `main.tsx` 在应用加载之前就要用它：静态 import 只许 `uiScaleState`，不许 import store。
 */
import { commitUiScale } from './uiScaleState'

export { appliedUiScale, onUiScaleApplied } from './uiScaleState'

export const UI_SCALES = [100, 110, 125] as const
export type UiScale = (typeof UI_SCALES)[number]

export const isUiScale = (v: unknown): v is UiScale => (UI_SCALES as readonly unknown[]).includes(v)

/** 入口等壳缩放的上限：到点照常开机，绝不因为它卡住启动 */
export const BOOT_SCALE_TIMEOUT_MS = 1000
/** 壳答应之后等 `resize` 到达的上限：开机读偏好要按缩放后的窗口宽度裁侧栏 */
const RESIZE_SETTLE_MS = 120

let latest = 0

/** 请壳缩放；连点几档时只认最后一次的结果。没有壳 / 壳拒绝返回 false，生效值不动。 */
export async function applyUiScale(percent: UiScale): Promise<boolean> {
  const seq = ++latest
  const { setDesktopUiScale } = await import('./desktop')
  if (!(await setDesktopUiScale(percent))) return false
  if (seq !== latest) return true
  commitUiScale(percent / 100)
  return true
}

function storedUiScale(): UiScale {
  try {
    // 键与 uiStore 的 `UI_PREFS_KEY` 相同（那边读同一份；`uiScale.test` 对拍）
    const v = (JSON.parse(localStorage.getItem('tavotto.ui') ?? 'null') as { uiScale?: unknown } | null)?.uiScale
    return isUiScale(v) ? v : 100
  } catch {
    return 100
  }
}

const wait = (ms: number) => new Promise<void>((r) => setTimeout(r, ms))

/**
 * 开机落一次。放大档要等它完成再加载应用：开机读偏好按 `innerWidth` 决定侧栏开合，也免得首屏先小后大闪一下。
 * 100% 不等，只对账（同一个进程里换过引擎端口时，WebView 可能还留着上一次的倍率）。
 */
export async function bootUiScale(): Promise<void> {
  if (!('__TAURI_INTERNALS__' in window)) return
  const percent = storedUiScale()
  if (percent === 100) {
    void applyUiScale(100).catch(() => false)
    return
  }
  const resized = new Promise<void>((r) => window.addEventListener('resize', () => r(), { once: true }))
  const run = applyUiScale(percent)
    .then((ok) => (ok ? Promise.race([resized, wait(RESIZE_SETTLE_MS)]) : undefined))
    .catch(() => undefined)
  await Promise.race([run, wait(BOOT_SCALE_TIMEOUT_MS)])
}
