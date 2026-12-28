import type { ProjectEpochGuard } from '@/lib/projectEpoch'
import type { RenderPurpose } from '@/lib/renderPurpose'
import type { FigureDocument } from '@/types/document'

// 负责预览排队和静默试画的生命周期。画布请求发出后的取消、错误和结果归 renderStore。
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
type Trial = Pick<Job, 'owner' | 'fileId' | 'loadSeq' | 'release' | 'send'> & {
  sourceKey: string
  panelId: string
  resized: (before: FigureDocument, after: FigureDocument) => void
  key?: never
}
type Queue = { active: Job | Trial; waiting: Map<string, Job>; trial?: Trial }

export function previewGroup(fileId: string, chartPanelId?: string) {
  return JSON.stringify(chartPanelId === undefined ? [fileId] : [fileId, chartPanelId])
}
const sending = new Map<string, Queue>()

// 等字体或等单击结束时只登记归属，不占发送队列。停止、源变更或移除面板仍能撤掉它。
type UnqueuedTrial = Pick<Trial, 'owner' | 'fileId' | 'sourceKey' | 'panelId'> & Partial<Pick<Trial, 'resized'>>
const unqueuedTrials = new Set<UnqueuedTrial & { cancel: () => void }>()

export function watchUnqueuedTrial(subject: UnqueuedTrial) {
  let release!: () => void
  const cancelled = new Promise<void>(resolve => { release = resolve })
  const entry = {
    ...subject,
    cancel: () => {
      unqueuedTrials.delete(entry)
      release()
    },
  }
  unqueuedTrials.add(entry)
  return { cancelled, detach: () => unqueuedTrials.delete(entry) }
}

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
  for (const entry of unqueuedTrials) if (fileId === undefined || fileId === entry.fileId) entry.cancel()
  for (const [id, timer] of timers) {
    if (fileId === undefined || fileId === timer.fileId) cancelTimer(id)
  }
  for (const [group, queue] of sending) {
    if (fileId !== undefined && queue.active.fileId !== fileId) continue
    queue.waiting.clear()
    releaseTrials(queue)
    sending.delete(group)
  }
}

export function pruneScheduledRenders(live: Set<string>) {
  for (const entry of unqueuedTrials) if (!live.has(entry.sourceKey)) entry.cancel()
  for (const [id, timer] of timers) if (!live.has(timer.key)) cancelTimer(id)
  for (const queue of sending.values()) {
    for (const key of queue.waiting.keys()) if (!live.has(key)) queue.waiting.delete(key)
    releaseTrials(queue, live)
  }
}

type SizeFollower = (panelId: string, before: FigureDocument, after: FigureDocument) => void
const sizeFollowers = new Set<SizeFollower>()

/** 首图补正实际尺寸会静默换一份文档。凭文档身份判断「用户改没改过」的等待方在这里跟着换。返回取消函数。 */
export function followPreviewSizes(follower: SizeFollower): () => void {
  sizeFollowers.add(follower)
  return () => { sizeFollowers.delete(follower) }
}

// 等字体、等首图期间均可续接。已经发出的试画仍按出发时的文档判定。
export function notePreviewSize(panelId: string, before: FigureDocument, after: FigureDocument) {
  for (const follower of sizeFollowers) follower(panelId, before, after)
  for (const entry of unqueuedTrials) {
    if (entry.panelId === panelId && entry.owner.still()) entry.resized?.(before, after)
  }
  for (const { trial } of sending.values()) {
    if (trial?.panelId === panelId && trial.owner.still()) trial.resized(before, after)
  }
}

function releaseTrials(queue: Queue, live?: Set<string>) {
  if (queue.trial && !live?.has(queue.trial.sourceKey)) {
    queue.trial.release()
    queue.trial = undefined
  }
  if ('sourceKey' in queue.active && !live?.has(queue.active.sourceKey)) queue.active.release()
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
  return drain(group, job)
}

// 进编辑时的 PDF 试画也向同一个 worker 发 render，同一 stem 的在途请求会互相
// 顶掉。每个文件只留一个待试画任务，先交付真正的预览。是否在提交时采用同一份完整回包，由 renderStore 与文档共同核对。
export function trialAfterPreviews<T>(
  subject: Pick<Trial, 'owner' | 'fileId' | 'loadSeq' | 'sourceKey' | 'panelId' | 'resized'>,
  run: (controller: AbortController) => Promise<T>,
): Promise<T | undefined> {
  const group = previewGroup(subject.fileId)
  return new Promise((resolve, reject) => {
    const controller = new AbortController()
    const trial: Trial = {
      ...subject,
      release: () => {
        controller.abort()
        resolve(undefined)
      },
      send: async () => {
        try {
          resolve(await run(controller))
        } catch (err) {
          reject(err)
        }
      },
    }
    const current = sending.get(group)
    if (current?.active.owner.still() && current.active.loadSeq === subject.loadSeq) {
      current.trial?.release()
      current.trial = trial
    } else {
      void drain(group, trial)
    }
  })
}

async function drain(group: string, job: Job | Trial) {
  const previous = sending.get(group)
  if (previous) releaseTrials(previous)
  // send 会同步发布 rendering，订阅者可能立刻为同源副本排期。
  // 在发布前占好位置，否则新队列会被首个请求覆盖。
  const queue: Queue = { active: job, waiting: new Map() }
  sending.set(group, queue)
  try {
    const first = job.send()
    if (first) await first
    while (job.owner.still() && sending.get(group) === queue) {
      const next = takeNext(queue.waiting) ?? queue.trial
      if (!next) break
      if (next === queue.trial) queue.trial = undefined
      queue.active = next
      await next.send()
    }
  } finally {
    queue.trial?.release()
    if (sending.get(group) === queue) sending.delete(group)
  }
}
