import { fieldLabel } from '@/lib/journalPick'
import type { JournalIssue, JournalTipContext } from '@/lib/journalTip'
import { useContactStore } from '@/store/contactStore'

/**
 * 改图助手起草的期刊线索（ADR 0248 §五）：只打开现有的反馈窗并填上草稿，**从不发送**；附件、诊断信息、署名都不代勾。
 * 窗里已经写着的字不覆盖（`openJournalTip` 会把手上写到一半的普通来信先收起来，结束后还给用户）。
 */
export async function openAssistantJournalTip(journal: Record<string, unknown>, body: string): Promise<void> {
  const text = (k: string) => (typeof journal[k] === 'string' ? (journal[k] as string) : undefined)
  const type = text('type')
  if (type !== 'wrong' && type !== 'missing' && type !== 'editor') return
  if (!useContactStore.getState().capability) await useContactStore.getState().load()
  const contact = useContactStore.getState()
  if (!contact.capability) return
  const ruleKey = text('rule_key')
  const context: JournalTipContext = {
    type,
    journalId: text('journal_id'),
    journalLabel: text('journal_label'),
    ruleKey,
    ruleLabel: ruleKey ? fieldLabel(ruleKey) : undefined,
    current: text('current'),
    sourceId: text('source_id'),
    query: text('query'),
  }
  contact.openJournalTip(context)
  const { journalTip, draft, setDraft } = useContactStore.getState()
  // 正在发送别的内容时窗没有换成线索窗：什么都不往里填
  if (!journalTip || journalTip.type !== type || journalTip.journalId !== context.journalId) return
  setDraft({
    ...(body && !draft.body.trim() ? { body } : {}),
    ...(text('url') && !draft.url?.trim() ? { url: text('url') } : {}),
    ...(text('issue') && !draft.issue ? { issue: text('issue') as JournalIssue } : {}),
  })
}
