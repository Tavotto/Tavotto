/**
 * 应用级退出前冲刷的前端一半（2026-12-04，配 `src-tauri/src/main.rs` 的 `QuitGate`）。
 *
 * **为什么要壳专门通知一声**：⌘Q / 「退出」菜单退的是整个应用，不经关窗询问闸；
 * `beforeunload` 在 WKWebView / WebView2 里此时派不派不保证。不通知的话，1 s 防抖窗口里的
 * 最后一次编辑既没进本机副本也没进磁盘，就丢了。
 *
 * **不问用户**：用户要的是退出，这里只静默冲刷（不弹三选一，那是关窗的事）。
 * 顺序：先同步写本机副本（`flushAutosave` 的第一步，下次启动能恢复）→ 答 `hold` →
 * 等磁盘那笔写完（有上限）→ 答 `done`。写不成、等超时、哪一步抛了，都照样答 `done`：
 * 退出不许被冲刷卡住（壳那边另有两条看门狗兜底）。
 */

import { flushAutosaveBeforeQuit } from '@/store/documentStore'
import { finishFocusedRichText, runDiscreteAction } from '@/store/gestureCoordinator'
import { armDesktopQuitGuard, onDesktopQuitRequested, resolveDesktopQuitRequest } from './desktop'

/**
 * 前端等磁盘那笔的上限。壳的总时限是 5 s（`QUIT_FLUSH_TIMEOUT`），这里留 1 s 余量给
 * 答复本身的往返——到点之前前端自己先放手，不让壳的看门狗替它答。
 */
export const QUIT_FLUSH_BUDGET_MS = 4000

/** 正在冲刷（同一次退出不冲两遍）。 */
let flushing = false

/** 壳说「要退出了」：冲刷、答复。返回的 promise 在答完 `done` 之后落定，绝不拒绝。 */
export async function answerQuitRequest(budgetMs = QUIT_FLUSH_BUDGET_MS): Promise<void> {
  if (flushing) {
    await resolveDesktopQuitRequest('hold')
    return
  }
  flushing = true
  let timer: ReturnType<typeof setTimeout> | undefined
  try {
    let idle: Promise<void> = Promise.resolve()
    try {
      // 先收尾正在进行的编辑，与手动保存（⌘S / 菜单「保存」）同一套：正在画布上打字时新文字只在
      // 编辑器的暂存里（失焦或手势收尾器才提交），不收的话快照拍到的是旧文字，甚至把文档判成干净。
      // 退出是应用级动作（`app` 作用域：不看焦点、总是先 `finishActiveGesture()` 再执行）。
      finishFocusedRichText()
      // 同步的那一段：本机副本此刻已写好，磁盘那笔排进了队列
      idle = runDiscreteAction('app', document.activeElement, flushAutosaveBeforeQuit) ?? idle
    } catch {
      // 冲刷本身抛了（构建快照失败之类）：照样退出，别让壳等到看门狗
    }
    await resolveDesktopQuitRequest('hold')
    const budget = new Promise<void>((resolve) => {
      timer = setTimeout(resolve, budgetMs)
    })
    await Promise.race([idle.catch(() => {}), budget])
  } finally {
    clearTimeout(timer)
    flushing = false
    await resolveDesktopQuitRequest('done')
  }
}

/**
 * 订阅壳的退出通知，**注册成功之后**才 arm（反过来的话两者之间的那次退出会白等一个看门狗）。
 * 返回取消订阅。浏览器模式下是空订阅。
 */
export function installDesktopQuitGuard(): () => void {
  let unlisten: (() => void) | undefined
  let disposed = false
  void onDesktopQuitRequested(() => void answerQuitRequest()).then((u) => {
    if (disposed) {
      u()
      return
    }
    unlisten = u
    void armDesktopQuitGuard()
  })
  return () => {
    disposed = true
    unlisten?.()
  }
}
