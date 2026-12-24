import { useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { t as translate } from '@/i18n'
import type { ScriptInputRequest } from '@/lib/api'
import { useScriptInputStore } from '@/store/scriptInputStore'
import { Button } from './ui/Button'
import { TextInput } from './ui/Input'
import { Notice } from './ui/Notice'
import type { DialogFooterSlots } from './ui/Dialog'

const si = (key: string, values?: Record<string, unknown>) =>
  translate(`scriptInput.${key}`, { ns: 'dialogs', ...(values ?? {}) })

/**
 * 脚本 `input()` 作答的内容，**与展示面无关**（ADR 0099 §六 / §九）：原对话框与准备面板（T09）用同一份。
 *
 * - 答题框的值只在组件状态里：换了一问清空；口令（getpass）一交出去就清空——不进 store、不进历史。
 * - 口令用密码框（`type=password`、不自动补全）；建议（上次的回答）只作为一句话给人看，**不预填、不自动交**：
 *   菜单可能换了序，按 Enter 就交出旧编号正是要防的事。
 * - 脚本的文字（提示、输出片段、建议）一律 React 文本节点，不走 innerHTML。
 */
export interface ScriptInputAnswer {
  head: ScriptInputRequest | null
  value: string
  setValue: (v: string) => void
  busy: boolean
  error: string | null
  submit: () => void
  eof: () => void
  stop: () => void
}

export function useScriptInputAnswer(): ScriptInputAnswer {
  const head = useScriptInputStore((s) => s.queue[0] ?? null)
  const busy = useScriptInputStore((s) => s.busy)
  const error = useScriptInputStore((s) => s.error)
  const [value, setValue] = useState('')
  // 换了一问就清空输入框：上一问的答案与这一问无关
  useEffect(() => setValue(''), [head?.id])
  const store = useScriptInputStore.getState()
  return {
    head,
    value,
    setValue,
    busy,
    error,
    submit: () => {
      if (!head || busy) return
      const answer = value
      // 口令不在界面里多留一刻：交出去就清掉（失败了重新输入）
      if (isSecret(head)) setValue('')
      void store.submit(answer)
    },
    eof: () => void store.submit(null),
    stop: () => void store.stop(),
  }
}

export const isSecret = (req: ScriptInputRequest) => req.secret === true || req.input_kind === 'getpass'

/**
 * 为什么要重新确认上次的回答（后端 `recheck`，ADR 0099 §十）：两种原因用户要做的判断不同——
 * 这台电脑上没有当时的记录（换了机器 / 旧版答案文件）只是没法核对；输出或参数变了是真的可能答错。
 * 键写成字面量（i18n 检查按字面量判活）
 */
export function suggestionText(req: ScriptInputRequest, answer: string): string {
  if (req.recheck === 'legacy_answer') return si('suggestionNoRecord', { answer })
  if (req.recheck === 'config_changed') return si('suggestionArgs', { answer })
  return si('suggestion', { answer })
}

/**
 * @param answerRef 给了就把焦点交给对话框的 `initialFocusRef`（`autoFocus` 会被 Dialog 的「焦点落容器」盖掉，
 *   用户得先点一下才能打字，2026-10-07 设计审计 §10.2）；不给（准备面板等内嵌展示面）仍用 `autoFocus`
 */
export function ScriptInputFields({
  answer,
  answerRef,
}: {
  answer: ScriptInputAnswer
  answerRef?: React.Ref<HTMLInputElement>
}) {
  useTranslation('dialogs')
  const { head, value, setValue, busy, error } = answer
  const outRef = useRef<HTMLPreElement>(null)
  // 输出片段滚到底：编号清单通常就在最后几行
  useEffect(() => {
    const el = outRef.current
    if (el) el.scrollTop = el.scrollHeight
  }, [head?.id])
  if (!head) return null
  const secret = isSecret(head)
  // 输出末尾那句就是脚本的提问：下面「脚本的提示」已单独写出，这里不再重复一遍
  const tail = head.stdout_tail ?? ''
  const output = head.prompt && tail.endsWith(head.prompt) ? tail.slice(0, -head.prompt.length).trimEnd() : tail
  const suggestion = !secret && head.suggestion ? head.suggestion : null

  return (
    <form
      className="flex flex-col gap-3"
      onSubmit={(e) => {
        e.preventDefault()
        answer.submit()
      }}
    >
      {output && (
        <section className="flex flex-col gap-1.5">
          <h3 className="type-section">{si('outputLabel')}</h3>
          <pre
            ref={outRef}
            data-script-input-output=""
            className="max-h-48 overflow-auto whitespace-pre-wrap break-words rounded-md bg-field px-3 py-2 font-mono text-sm leading-[1.5] text-ink"
          >
            {output}
          </pre>
        </section>
      )}
      <section className="flex flex-col gap-1.5">
        <h3 className="type-section">{si('promptLabel')}</h3>
        {head.prompt ? (
          <p data-script-input-prompt="" className="whitespace-pre-wrap break-words font-mono text-sm text-ink">
            {head.prompt}
          </p>
        ) : (
          <p className="text-ink-3">{si('noPrompt')}</p>
        )}
      </section>
      <label className="flex flex-col gap-1.5">
        <span className="type-section">{si('answerLabel')}</span>
        <TextInput
          ref={answerRef}
          autoFocus={answerRef ? undefined : true}
          align="left"
          type={secret ? 'password' : 'text'}
          autoComplete={secret ? 'off' : undefined}
          spellCheck={secret ? false : undefined}
          value={value}
          disabled={busy}
          data-script-input-answer=""
          onChange={(e) => setValue(e.target.value)}
        />
      </label>
      {suggestion !== null && (
        <p data-script-input-suggestion="" className="whitespace-pre-wrap break-words text-sm text-ink-2">
          {suggestionText(head, suggestion)}
        </p>
      )}
      {/* native（桌面拥有的进程）的答复直接交给进程、不写答案记忆:不许暗示「会记住」（Codex #1022） */}
      {(secret || !head.native) && (
        <p className="text-sm text-ink-3">{secret ? si('getpassNote') : si('rememberNote')}</p>
      )}
      {error && <Notice tone="danger">{si('failed', { error })}</Notice>}
    </form>
  )
}

export function ScriptInputActions({ answer }: { answer: ScriptInputAnswer }) {
  useTranslation('dialogs')
  const { busy } = answer
  return (
    <>
      <Button variant="danger" size="md" disabled={busy} onClick={answer.stop}>
        {si('stop')}
      </Button>
      <span className="flex-1" />
      <Button variant="secondary" size="md" disabled={busy} title={si('eofTip')} onClick={answer.eof}>
        {si('eof')}
      </Button>
      <Button
        variant="primary"
        size="md"
        loading={busy}
        data-script-input-submit=""
        onClick={answer.submit}
      >
        {si('submit')}
      </Button>
    </>
  )
}

/** 对话框脚部（分槽）：停止脚本是破坏性的另一条路——start 槽、危险浅底胶囊；结束输入 secondary；提交 primary */
export function scriptInputFooterSlots(answer: ScriptInputAnswer): DialogFooterSlots {
  const { busy } = answer
  return {
    start: (
      <Button variant="danger-tinted" size="lg" data-script-input-stop disabled={busy} onClick={answer.stop}>
        {si('stop')}
      </Button>
    ),
    secondary: (
      <Button
        variant="secondary"
        size="lg"
        data-script-input-eof
        disabled={busy}
        title={si('eofTip')}
        onClick={answer.eof}
      >
        {si('eof')}
      </Button>
    ),
    primary: (
      <Button variant="primary" size="lg" loading={busy} data-script-input-submit="" onClick={answer.submit}>
        {si('submit')}
      </Button>
    ),
  }
}
