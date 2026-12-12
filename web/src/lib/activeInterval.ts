/**
 * 只在「有人在用这个窗口」时走的定时器：会引出远程请求的周期刷新用它，别用裸 `setInterval`。
 *
 * 窗口不可见，或 `idleMs` 内没有任何输入 = 没人在用：到点不跑，只记「欠一次」；
 * 人一回来（焦点 / 可见 / 动一下鼠标键盘）立刻补上这一次，再恢复原节奏。
 * 没到点的切走再切回不会多跑——来回切窗口不许变成一串请求。
 * 不看 `document.hasFocus()`：它在某个壳里恒为假时刷新会静默地永远停住，而切走的窗口收不到输入，空闲时限已经管住它。
 */
export const ACTIVE_IDLE_MS = 5 * 60 * 1000

const INPUT_EVENTS = ['pointerdown', 'pointermove', 'keydown', 'wheel'] as const

export function startActiveInterval(run: () => void, everyMs: number, idleMs = ACTIVE_IDLE_MS): () => void {
  let lastInput = Date.now()
  let due = false
  let timer = 0

  const inUse = () =>
    document.visibilityState !== 'hidden' && Date.now() - lastInput < idleMs

  const arm = () => {
    timer = window.setTimeout(() => {
      due = true
      settle()
    }, everyMs)
  }
  const settle = () => {
    if (!due || !inUse()) return
    due = false
    arm()
    run()
  }
  const onActivity = () => {
    lastInput = Date.now()
    settle()
  }
  const onVisibility = () => {
    if (document.visibilityState !== 'hidden') onActivity()
  }

  arm()
  const opts = { capture: true, passive: true } as const
  for (const e of INPUT_EVENTS) window.addEventListener(e, onActivity, opts)
  window.addEventListener('focus', onActivity)
  document.addEventListener('visibilitychange', onVisibility)
  return () => {
    window.clearTimeout(timer)
    for (const e of INPUT_EVENTS) window.removeEventListener(e, onActivity, opts)
    window.removeEventListener('focus', onActivity)
    document.removeEventListener('visibilitychange', onVisibility)
  }
}
