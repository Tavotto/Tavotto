import { ellipsizeName } from '@/lib/middleEllipsis'
import { msg } from '@/i18n'

/**
 * 脚本写项目里**已有的**文件被系统拒绝（别的程序占着它 / 它是只读的）时，后端把这一笔改写进本次运行的暂存区、
 * 图照常出（ADR 0127 修订 2026-11-28），回包带 `locked_writes`。这里在通知轨上出一枚胶囊说清楚「这次没写进去」——
 * 不是静默成功，也不是横条。
 *
 * - 同一个面板、同一组文件只提醒一次（反复重渲染不再弹）；
 * - 常驻（`sticky`），不几秒后自己消失；换项目时由 `projectStore` 撤掉并清账；
 * - 之后这个面板的回包不再带它（文件放开了、写进去了）就撤掉提醒，下次再被拒重新提醒。
 */
export const LOCKED_WRITE_OWNER_PREFIX = 'locked.write:'
export const lockedWriteOwner = (pj: string | null | undefined, key: string) =>
  `${LOCKED_WRITE_OWNER_PREFIX}${pj ?? ''}:${key}`

const noticed = new Map<string, string>()

export interface LockedWriteNoticeDeps {
  ui: {
    setStatus: (status: ReturnType<typeof msg> | null, tone?: 'info', opts?: { owner?: string; sticky?: boolean }) => void
    clearStatusOwnedBy: (owner: string) => void
  }
}

/** 项目相对路径 → 只留文件名（胶囊里一句话，路径前缀没有信息量） */
const baseName = (rel: string) => rel.split('/').filter(Boolean).pop() ?? rel

/** 同一组内容只说一次；没有了就撤掉 */
function say(owner: string, about: readonly string[], status: () => ReturnType<typeof msg>, deps: LockedWriteNoticeDeps): void {
  if (about.length === 0) {
    if (noticed.delete(owner)) deps.ui.clearStatusOwnedBy(owner)
    return
  }
  const signature = about.join('\n')
  if (noticed.get(owner) === signature) return
  noticed.set(owner, signature)
  deps.ui.setStatus(status(), 'info', { owner, sticky: true })
}

export function noticeLockedWrites(
  owner: string,
  locked: readonly string[] | null | undefined,
  deps: LockedWriteNoticeDeps,
): void {
  const files = (locked ?? []).filter((x) => typeof x === 'string' && x)
  say(
    owner,
    files,
    () => {
      const file = baseName(files[0])
      return files.length === 1
        ? msg('engine.lockedWriteSkipped', { file }, 'errors')
        : msg('engine.lockedWriteSkippedMany', { file, n: files.length }, 'errors')
    },
    deps,
  )
}

/** 脚本与用户同时改了同一个文件：用户那份没动，脚本那份另存在它旁边（ADR 0255） */
export interface KeptAside {
  file: string
  saved_as: string
}

/** 两个名字要同时放进一枚胶囊：各自中间省略，尾部留够（`…_script.csv` 是两者的区别） */
const shortName = (path: string) =>
  ellipsizeName(baseName(path), (s) => [...s].reduce((w, c) => w + (c > '\u2e7f' ? 2 : 1), 0), 28, 13)

export const keptAsideOwner = (pj: string | null | undefined, key: string) => `${LOCKED_WRITE_OWNER_PREFIX}aside:${pj ?? ''}:${key}`

/** 该放文件夹的地方有用户的同名文件：脚本的整个文件夹另存。回 [那个文件, 另存的文件夹]；不是这种情况回 null */
function movedFolder(row: KeptAside): [string, string] | null {
  const from = row.file.split('/')
  const to = row.saved_as.split('/')
  const i = from.findIndex((part, k) => part !== to[k])
  return i >= 0 && i < from.length - 1 && i < to.length - 1 ? [from[i], to[i]] : null
}

/** 同一枚胶囊、同一套「只提醒一次」，只是换一句话。改了同一个文件、文件夹被挡住各说各的 */
export function noticeKeptAside(owner: string, kept: readonly KeptAside[] | null | undefined, deps: LockedWriteNoticeDeps): void {
  const rows = (kept ?? []).filter((r) => r && r.file && r.saved_as)
  const edited = rows.filter((r) => !movedFolder(r))
  const moved = rows.map(movedFolder).filter((m) => m !== null)
  say(
    owner,
    edited.map((r) => r.saved_as),
    () =>
      msg(
        edited.length === 1 ? 'engine.keptAside' : 'engine.keptAsideMany',
        { file: shortName(edited[0].file), saved: shortName(edited[0].saved_as), n: edited.length },
        'errors',
      ),
    deps,
  )
  say(
    `${owner}:folder`,
    moved.map(([, to]) => to),
    () => msg('engine.keptAsideFolder', { file: shortName(moved[0][0]), saved: shortName(moved[0][1]) }, 'errors'),
    deps,
  )
}

export const failedWriteOwner = (pj: string | null | undefined, key: string) => `${LOCKED_WRITE_OWNER_PREFIX}failed:${pj ?? ''}:${key}`

/** 别的原因没能存进项目的结果（磁盘满、建不出文件夹……） */
export function noticeFailedWrites(owner: string, failed: readonly string[] | null | undefined, deps: LockedWriteNoticeDeps): void {
  const files = (failed ?? []).filter((x) => typeof x === 'string' && x)
  say(
    owner,
    files,
    () => msg(files.length === 1 ? 'engine.notSaved' : 'engine.notSavedMany', { file: shortName(files[0]), n: files.length }, 'errors'),
    deps,
  )
}

/** 忘掉「提醒过」的记账（换项目时提示被撤掉了，切回来要能再说一次；测试也用它） */
export function resetLockedWriteNotices(): void {
  noticed.clear()
}
