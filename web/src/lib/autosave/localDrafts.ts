/**
 * 本机在途稿与待裁决副本共用的读写规则。旧副本保持可读。仅在多个不同草稿
 * 相遇时分开存，避免把“最新写过这个键”当成“用户审阅的是这份内容”。
 */
import { extraDraftKeys, extraDraftPrefix, recoveryKey, slotKey } from '@/lib/docOwnership'
import { newId } from '@/lib/id'
import { sameRules } from '@/lib/specBinding'
import { migrateToProject, type ProjectDocument } from '@/types/document'

export interface RecoverySource { id: string; key: string; raw: string }
export const recoverySources = new WeakMap<ProjectDocument, RecoverySource>()

export interface LocalSnapshot {
  bytes: string
  raw: unknown
  doc: ProjectDocument
}

function parse(bytes: string | null): LocalSnapshot | null {
  if (!bytes) return null
  try {
    const raw: unknown = JSON.parse(bytes)
    const doc = migrateToProject(raw)
    return doc ? { bytes, raw, doc } : null
  } catch {
    return null
  }
}

export function readLocalSnapshot(id: string): LocalSnapshot | null {
  try {
    return parse(localStorage.getItem(slotKey(id)))
  } catch {
    return null
  }
}

export function removeMatching(key: string, raw: string): boolean {
  try {
    if (localStorage.getItem(key) !== raw) return false
    localStorage.removeItem(key)
    if (lastLocal?.raw === raw && slotKey(lastLocal.id) === key) lastLocal = undefined
    return true
  } catch {
    return false
  }
}

function bind(doc: ProjectDocument, id: string, key: string, raw: string) {
  recoverySources.set(doc, { id, key, raw })
  return doc
}

export function readRecovery(id: string, key?: string): ProjectDocument | null {
  try {
    const read = (k: string) => {
      const p = parse(localStorage.getItem(k))
      return p && bind(p.doc, id, k, p.bytes)
    }
    if (key !== undefined) return read(key)
    const main = read(recoveryKey(id))
    if (main) return main
    for (const k of extraDraftKeys(id)) {
      const other = read(k)
      if (other) return other
    }
  } catch {
    // 读失败不代表允许删除。
  }
  return null
}

/** 以本机稿作为正文前再验证读到的键和原文。等候期间新来的在途稿仍优先于恢复槽位。 */
export function isCurrentLocalDraft(id: string, doc: ProjectDocument): boolean {
  const source = recoverySources.get(doc)
  if (!source || source.id !== id) return false
  try {
    const primary = slotKey(id)
    const bytes = localStorage.getItem(primary)
    if (source.key === primary) return bytes === source.raw
    if (parse(bytes)) return false
    const pending = readRecovery(id)
    const latest = pending && recoverySources.get(pending)
    return !!latest && latest.key === source.key && latest.raw === source.raw
  } catch {
    return false
  }
}

/** 主键已被另一份稿子占用时，写独立键。只有再次读到原文才算备份成功。 */
export function keepRecovery(id: string, pd: ProjectDocument, original?: string): ProjectDocument | null {
  try {
    let key = recoveryKey(id)
    const raw = JSON.stringify(pd)
    const previous = localStorage.getItem(key)
    if (previous !== null && previous !== raw) {
      key = extraDraftKeys(id).find(k => localStorage.getItem(k) === raw)
        ?? extraDraftPrefix(id) + newId('r')
    }
    const existing = localStorage.getItem(key)
    if (existing !== null && existing !== raw) return null
    if (existing === null) localStorage.setItem(key, raw)
    if (localStorage.getItem(key) !== raw) return null
    if (original !== undefined) removeMatching(slotKey(id), original)
    return bind(pd, id, key, raw)
  } catch {
    return null
  }
}

// 只有本次载入写出的那份，才可以被下一笔编辑直接接替。另一个窗口的在途稿
// 先独立保存。如果副本空间不足，就让原稿留在原键，磁盘通道仍可独立尝试。
let lastLocal: { id: string; loadSeq: number; raw: string } | undefined

export function resetLocalWriter() {
  lastLocal = undefined
}

/** 等待另一个文档核验时，别的窗口可能已移动、清理或替换兜底键。只读，不移动另一份稿。 */
export function captureLocalBackup(id: string, loadSeq: number): () => boolean {
  const written = lastLocal
  return () => {
    if (!written || written.id !== id || written.loadSeq !== loadSeq) return false
    try {
      const matches = (key: string) => {
        const raw = localStorage.getItem(key)
        if (raw === written.raw) return true
        // 同次载入又冲刷过，只有保存时间不同。正常快路径不解析、不遍历文档。
        if (!raw || lastLocal?.id !== id || lastLocal.loadSeq !== loadSeq || lastLocal.raw !== raw) return false
        return sameRules({ ...JSON.parse(written.raw), updatedAt: 0 }, { ...JSON.parse(raw), updatedAt: 0 })
      }
      return matches(slotKey(id)) || matches(recoveryKey(id)) || extraDraftKeys(id).some(matches)
    } catch {
      return false
    }
  }
}

export function writeLocalDraft(id: string, loadSeq: number, pd: ProjectDocument, restored?: RecoverySource): boolean {
  try {
    const key = slotKey(id)
    const raw = JSON.stringify(pd)
    const prior = localStorage.getItem(key)
    const own = lastLocal?.id === id && lastLocal.loadSeq === loadSeq && lastLocal.raw === prior
    const adopted = restored?.key === key && restored.raw === prior
    if (prior !== null && prior !== raw && !own && !adopted) {
      const other = parse(prior)
      if (!other || !keepRecovery(id, other.doc) || localStorage.getItem(key) !== prior) return false
    }
    localStorage.setItem(key, raw)
    if (localStorage.getItem(key) !== raw) return false
    lastLocal = { id, loadSeq, raw }
    return true
  } catch {
    return false
  }
}
