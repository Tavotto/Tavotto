import type { ProjectEpochGuard } from '@/lib/projectEpoch'
import type { RenderPurpose } from '@/lib/renderPurpose'

// 只管理尚未发出的工作。已发送请求的取消、错误和结果一律归 renderStore。
// 独立于两个 store，切项目、换环境及源失效都能同步释放闭包和定时器。
type Ticket = { fileId: string; panelId: string; key: string }
type Job = Ticket & {
  purpose: RenderPurpose
  loadSeq: number
  owner: ProjectEpochGuard
  needed: () => boolean
  release: () => void
  send: () => Promise<void> | undefined
}
type Queue = { active: Job; waiting: Map<string, Job> }
const sending = new Map<string, Queue>()
const timers = new Map<string, Ticket & { handle: number }>()

export function deferPreview(ticket: Ticket, fire: () => void, delay: number) {
  const handle = window.setTimeout(() => {
    timers.delete(ticket.panelId)
    fire()
  }, delay)
  timers.set(ticket.panelId, { ...ticket, handle })
}

function cancelTimer(panelId: string) {
  const timer = timers.get(panelId)
  if (timer) {
    window.clearTimeout(timer.handle)
    timers.delete(panelId)
  }
  return timer
}

/** 只撤排期，不改占位。连续改值时，原变体如还有其它副本，要交还给同步器。 */
export function cancelScheduledRender(panelId: string, keepWaiting?: string): Ticket | undefined {
  const timer = cancelTimer(panelId)
  if (timer) return timer
  for (const { waiting } of sending.values()) {
    for (const [key, job] of waiting) {
      if (job.panelId !== panelId || key === keepWaiting) continue
      waiting.delete(key)
      return job
    }
  }
}

export function hasScheduledRender(panelId: string, key?: string) {
  const timer = timers.get(panelId)
  if (timer && (key === undefined || key === timer.key)) return true
  for (const { waiting } of sending.values()) {
    if (key !== undefined ? waiting.has(key) : [...waiting.values()].some(job => job.panelId === panelId)) return true
  }
  return false
}

export function cancelPreviewTasks(fileId?: string) {
  for (const [id, timer] of timers) {
    if (fileId === undefined || fileId === timer.fileId) cancelTimer(id)
  }
  for (const [group, queue] of sending) {
    if (fileId !== undefined && queue.active.fileId !== fileId) continue
    queue.waiting.clear()
    sending.delete(group)
  }
}

export function pruneScheduledRenders(live: Set<string>) {
  for (const [id, timer] of timers) if (!live.has(timer.key)) cancelTimer(id)
  for (const { waiting } of sending.values()) {
    for (const key of waiting.keys()) if (!live.has(key)) waiting.delete(key)
  }
}

// 每个文件轮流送往 worker（ADR 0004）。按完整变体去重，优先取前台，同优先级 FIFO。
// 计算图表以面板分组，独立图表仍然可并发。不再需要的中间值不占队列位置。
function takeNext(waiting: Map<string, Job>): Job | undefined {
  let next: Job | undefined
  for (const job of waiting.values()) {
    if (!job.owner.still() || !job.needed()) {
      waiting.delete(job.key)
      if (job.owner.still()) job.release()
      continue
    }
    next ??= job
    if (job.purpose === 'foreground') {
      next = job
      break
    }
  }
  if (next) waiting.delete(next.key)
  return next
}

export async function sendVariant(group: string, job: Job) {
  const current = sending.get(group)
  if (current?.active.owner.still() && current.active.loadSeq === job.loadSeq) {
    // 同键的预览 → 定稿仍由 renderStore 合并；首个 Promise 等整条链结束。
    if (job.key === current.active.key) return job.send()
    for (const [key, old] of current.waiting) {
      if (!old.needed()) {
        current.waiting.delete(key)
        old.release()
      }
    }
    const prev = current.waiting.get(job.key)
    if (prev?.purpose !== 'foreground' || job.purpose === 'foreground') current.waiting.set(job.key, job)
    return
  }
  const first = job.send()
  if (!first) return
  const queue = { active: job, waiting: new Map<string, Job>() }
  sending.set(group, queue)
  try {
    await first
    while (job.owner.still() && sending.get(group) === queue) {
      const next = takeNext(queue.waiting)
      if (!next) break
      queue.active = next
      await next.send()
    }
  } finally {
    if (sending.get(group) === queue) sending.delete(group)
  }
}
