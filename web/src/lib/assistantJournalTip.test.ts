/**
 * 改图助手起草的期刊线索（ADR 0248 §五）：只预填反馈窗、不发送；不替用户勾「附上诊断信息」、不带附件；不盖用户写到一半的字。
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

import { sendContact, type ContactCapability } from '@/lib/api'
import { EMPTY_DRAFT, useContactStore } from '@/store/contactStore'
import { openAssistantJournalTip } from './assistantJournalTip'

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  sendContact: vi.fn(),
  dismissContact: vi.fn(async () => ({ state: 'idle', gen: 0 })),
}))

const journal = { type: 'wrong', journal_id: 'fx-alpha', url: 'https://example.org/guide', issue: 'updated' }

beforeEach(() => {
  localStorage.clear()
  vi.clearAllMocks()
  useContactStore.setState({
    capability: { enabled: true, journal_tips: true } as ContactCapability,
    open: false, view: 'write', draft: { ...EMPTY_DRAFT }, phase: 'edit', status: null, failure: null,
    formError: null, journalTip: null, draftStash: null,
  })
})

describe('openAssistantJournalTip', () => {
  it('只打开窗并填草稿：不发送、不勾诊断信息、不带附件', async () => {
    await openAssistantJournalTip(journal, '官网已改为 600 dpi')
    const { open, journalTip, draft } = useContactStore.getState()
    expect(open).toBe(true)
    expect(journalTip?.journalId).toBe('fx-alpha')
    expect([draft.body, draft.url, draft.issue]).toEqual(['官网已改为 600 dpi', journal.url, 'updated'])
    expect(draft.attachDiag).toBe(false)
    expect(draft.files).toEqual([])
    expect(sendContact).not.toHaveBeenCalled()
  })

  it('同一条线索窗里用户已经写的字不被覆盖', async () => {
    await openAssistantJournalTip(journal, '第一稿')
    useContactStore.getState().setDraft({ body: '我自己改过的话', url: 'https://example.org/mine', issue: 'other' })
    await openAssistantJournalTip(journal, '第二稿')
    const { draft } = useContactStore.getState()
    expect([draft.body, draft.url, draft.issue]).toEqual(['我自己改过的话', 'https://example.org/mine', 'other'])
  })

  it('手上写到一半的普通来信先收起来，回到来信窗时原样还回', async () => {
    const mine = { ...EMPTY_DRAFT, subject: '导出的问题', body: '写到一半' }
    useContactStore.setState({ draft: mine })
    await openAssistantJournalTip(journal, '线索正文')
    expect(useContactStore.getState().draft.body).toBe('线索正文')
    useContactStore.getState().setOpen(true)
    expect([useContactStore.getState().draft.subject, useContactStore.getState().draft.body]).toEqual(['导出的问题', '写到一半'])
  })
})
