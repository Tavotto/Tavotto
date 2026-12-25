import { useRef, useState } from 'react'
import { captureProjectEpoch } from '@/lib/projectEpoch'
import { useTranslation } from 'react-i18next'
import { msg, t as translate } from '@/i18n'
import type { RememberedAnswer } from '@/lib/api'
import { useScriptInputStore } from '@/store/scriptInputStore'
import { runConfigsInOrder } from '@/store/scriptRunStore'
import { useUiStore } from '@/store/uiStore'
import { cn } from '@/lib/utils'
import { Button } from './ui/Button'
import { Dialog } from './ui/Dialog'
import { FieldGroup } from './ui/FormSection'
import { Trash2 } from './ui/icons'
import { MenuItem } from './ui/Menu'
import { Notice } from './ui/Notice'
import { RowMenu } from './ui/RowMenu'
import { useRowMenu } from './ui/useRowMenu'
import { TextInput } from './ui/Input'

/** 选择器的空值必须是同一个引用：每次新建 `[]` 会让 zustand 判成「变了」而无限重渲染 */
const NONE: RememberedAnswer[] = []

const si = (key: string, values?: Record<string, unknown>) =>
  translate(`scriptInput.${key}`, { ns: 'dialogs', ...(values ?? {}) })

/**
 * 一个脚本记住的输入（ADR 0099 §七）：看、改、删。改 / 删之后后端作废热会话并通知重渲染用到它的面板，
 * 这里再对这个脚本发起一次运行——产出的图名可能随选择变化，要重新登记。
 * 提示文字是用户脚本的文字，纯文本渲染。
 *
 * 2026-10-07 设计审计 §10.2：以前每一行各挂一颗深色「保存并重新运行」（N 颗主按钮），「删除」点下去
 * 不问就忘掉答案并重跑。现在每一行是字段组里的一行：行内只改值，「删除」收进行尾 ⋯、是**暂存**的
 * （行上标「将删除」、可撤销）；脚部**唯一**的主动作「保存并重新运行（N）」依次提交所有改过 / 标了删除的
 * 答案、**只重跑一次**。没提交前什么都没发生，所以不再需要第二层确认框。
 *
 * 答案按运行配置分开记（`run_config`，null = 默认配置）：同一序号在两份配置下是两行，改 / 删只动那一行，
 * 重跑也只重跑那份配置（`run(script, run_config)`）。批量提交涉及几份配置就各重跑一次，一份配置仍是一次。
 */
export function ScriptAnswersDialog() {
  useTranslation('dialogs')
  const managing = useScriptInputStore((s) => s.managing)
  // 常驻挂载：关的那 90ms 里 `managing` 已经是 null，正文按最后一个脚本画；每次重新打开换一代 key——
  // 上一次没提交的改动不带进下一次（换了脚本同理）
  const last = useRef<{ script: string; gen: number; open: boolean } | null>(null)
  const prev = last.current
  if (managing && (!prev || !prev.open || prev.script !== managing)) {
    last.current = { script: managing, gen: (prev?.gen ?? 0) + 1, open: true }
  } else if (!managing && prev?.open) {
    last.current = { ...prev, open: false }
  }
  const shown = last.current
  if (!shown) return null
  return <AnswersManager key={`${shown.script}:${shown.gen}`} script={shown.script} open={!!managing} />
}

/** 一行答案的身份：同一序号在不同运行配置下是不同的行 */
const rowKey = (a: RememberedAnswer) => JSON.stringify([a.run_config ?? null, a.index])

/** 这次请求还属于发起时那个项目 / 那个对话框吗（换项目 = store 换代，`managing` 被清） */
function stillCurrent(epoch: number, script: string): boolean {
  const s = useScriptInputStore.getState()
  return s.epoch === epoch && s.managing === script
}

/** 只看项目代际：保存在飞时用户关掉对话框不算作罢——答案已经存进同一个项目，重跑仍要做 */
function sameProject(epoch: number): boolean {
  return useScriptInputStore.getState().epoch === epoch
}

function AnswersManager({ script, open }: { script: string; open: boolean }) {
  useTranslation('dialogs')
  const answers = useScriptInputStore((s) => s.answers?.[script] ?? NONE)
  const location = useScriptInputStore((s) => s.location)
  /** 行内改过、还没保存的值（按行身份 `rowKey`）；与已存答案相同的不算改过 */
  const [edits, setEdits] = useState<Record<string, string>>({})
  /** 标了「删除」、还没提交的行身份（暂存：脚部主按钮才真的忘掉） */
  const [forgets, setForgets] = useState<ReadonlySet<string>>(EMPTY)
  /** 每一行最近一次保存 / 删除失败的原因 */
  const [errors, setErrors] = useState<Record<string, string>>({})
  /**
   * 答案改动锁归 store（`answersBusy`）：关掉再打开，新挂上的对话框照样锁着，直到在飞的那件回来
   * （维护者复审：组件自己的 `saving` 随卸载消失，重开后能再存一次、两份快照互盖、重跑两次）
   */
  const saving = useScriptInputStore((s) => s.answersBusy)

  const close = () => useScriptInputStore.getState().closeManager()
  const valueOf = (a: RememberedAnswer) => edits[rowKey(a)] ?? a.answer
  const staged = answers.filter((a) => forgets.has(rowKey(a)))
  const changed = answers.filter((a) => !forgets.has(rowKey(a)) && valueOf(a) !== a.answer)
  const pending = changed.length + staged.length
  const setError = (key: string, error: string | null) =>
    setErrors((prev) => {
      const next = { ...prev }
      if (error === null) delete next[key]
      else next[key] = error
      return next
    })
  /**
   * 涉及几份配置就各重跑一次，**一份跑完再跑下一份**（同脚本防并发：一口气全发，只有第一份真的探测，
   * Codex #816 P1）。某份失败不挡后面的；失败的配置在事后用一条错误提示说出来。
   */
  const rerun = async (configs: Array<string | null>) => {
    useUiStore.getState().setStatus(msg('scriptInput.manageSaved', { script }, 'dialogs'), 'done')
    const guard = captureProjectEpoch()
    const results = await runConfigsInOrder(script, configs)
    // 重跑期间换了项目：A 的失败清单不许作为状态栏提示出现在 B 上
    if (!guard.still()) return
    const failed = results.filter((r) => r.failed).map((r) => r.config ?? translate('scriptInput.manageDefaultConfig', { ns: 'dialogs' }))
    if (failed.length)
      useUiStore
        .getState()
        .setStatus(msg('scriptInput.manageRerunFailed', { script, configs: failed.join(', ') }, 'dialogs'), 'error')
  }
  const toggleForget = (key: string, on: boolean) =>
    setForgets((prev) => {
      const next = new Set(prev)
      if (on) next.add(key)
      else next.delete(key)
      return next
    })

  /**
   * 依次提交所有改过的答案与标了删除的答案，**只重跑一次**；任何一条回来时已换项目就整个作罢
   * （不在新项目里重跑同名脚本）。对话框在途中被关掉：剩下的不再发，已提交好的照常重跑。
   * 整批算**一件**答案改动、只拿一把 store 锁（`beginAnswersChange()`）：已有一件在飞（含关掉重开前
   * 没回来的那批）就一个请求都不发、也不重跑；批里每一条都带同一个 token，finally 放锁。
   */
  const commitAll = async () => {
    if (!pending) return
    const store = useScriptInputStore.getState()
    const epoch = store.epoch
    const token = store.beginAnswersChange()
    if (token === null) return
    const batch: { key: string; index: number; config: string | null; value: string | null }[] = [
      ...changed.map((a) => ({
        key: rowKey(a),
        index: a.index,
        config: a.run_config ?? null,
        value: valueOf(a),
      })),
      ...staged.map((a) => ({
        key: rowKey(a),
        index: a.index,
        config: a.run_config ?? null,
        value: null,
      })),
    ]
    const submitted = new Map(batch.map((b) => [b.key, b.value]))
    const done: string[] = []
    const configs: Array<string | null> = []
    try {
      for (const { key, index, config, value } of batch) {
        const res =
          value === null
            ? await useScriptInputStore.getState().forgetAnswer(token, script, index, config)
            : await useScriptInputStore.getState().saveAnswer(token, script, index, value, config)
        // 请求在飞时换了项目：什么都不做——尤其不在新项目里重跑同名脚本
        if (res.status === 'stale' || !sameProject(epoch)) return
        const stillOpen = stillCurrent(epoch, script)
        if (res.status === 'error') {
          if (stillOpen) setError(key, res.error)
        } else {
          if (stillOpen) setError(key, null)
          done.push(key)
          if (!configs.includes(config)) configs.push(config)
        }
        // 对话框已关：剩下的改动没人看得见，不再接着发；已提交好的照常重跑
        if (!stillOpen) break
      }
    } finally {
      useScriptInputStore.getState().endAnswersChange(token)
    }
    if (!done.length || !sameProject(epoch)) return
    // 提交好的那几行不再是「改过 / 将删除」：丢掉本地副本，以后台那份为准（对话框已关就不必）
    if (stillCurrent(epoch, script)) {
      setEdits((prev) => {
        const next = { ...prev }
        // 只丢掉与提交时一致的那份；之后又改过的保留（双保险，输入框在批量保存时本就锁着）
        for (const key of done) {
          if (submitted.get(key) === null || next[key] === submitted.get(key)) delete next[key]
        }
        return next
      })
      setForgets((prev) => {
        const next = new Set(prev)
        for (const key of done) if (submitted.get(key) === null) next.delete(key)
        return next
      })
    }
    await rerun(configs)
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(v) => !v && close()}
      // Esc 的安全答案 = 不提交、关掉（没提交前什么都没发生）
      onEscape={close}
      // 批量保存在飞时锁住（Codex #831 P1）：×、点外面、Esc 都关不掉——半途关掉会让 commitAll 停在
      // 第一条之后、只带着部分改动重跑，剩下的暂存改动丢掉；「一次提交、只重跑一次」必须走完
      busy={saving}
      anchor="script-answers"
      size="lg"
      title={si('manageTitle', { script })}
      footer={{
        // 有没提交的改动时这颗是「取消」（放弃这次决定），没有时是「关闭」（无待决）——跨对话框规则
        secondary: (
          <Button variant="secondary" size="lg" data-script-answers-close disabled={saving} onClick={close}>
            {pending ? translate('actions.cancel') : translate('actions.close')}
          </Button>
        ),
        primary: (
          <Button
            variant="primary"
            size="lg"
            data-script-answers-save
            disabled={!pending}
            loading={saving}
            onClick={() => void commitAll()}
          >
            {pending ? si('manageSaveCount', { n: pending }) : si('manageSave')}
          </Button>
        ),
      }}
    >
      <div className="flex flex-col gap-3">
        {answers.length === 0 ? (
          <p className="text-ink-3">{si('manageEmpty')}</p>
        ) : (
          <FieldGroup data-script-answers-rows>
            {answers.map((a) => (
              <AnswerRow
                key={JSON.stringify([script, a.run_config ?? null, a.index, a.prompt])}
                entry={a}
                showConfig={answers.some((x) => x.run_config)}
                value={valueOf(a)}
                forgetting={forgets.has(rowKey(a))}
                error={errors[rowKey(a)] ?? null}
                disabled={saving}
                onChange={(v) => setEdits((prev) => ({ ...prev, [rowKey(a)]: v }))}
                onForget={(on) => toggleForget(rowKey(a), on)}
              />
            ))}
          </FieldGroup>
        )}
        {location && <p className="text-sm text-ink-3" title={location}>{si('manageWhere')}</p>}
      </div>
    </Dialog>
  )
}

const EMPTY: ReadonlySet<string> = new Set()

function AnswerRow({
  entry,
  showConfig,
  value,
  forgetting,
  error,
  disabled,
  onChange,
  onForget,
}: {
  entry: RememberedAnswer
  /** 只有答案分属不同运行参数时才标出是哪一组；全都没带参数时不多写一行 */
  showConfig: boolean
  value: string
  forgetting: boolean
  error: string | null
  disabled: boolean
  onChange: (value: string) => void
  onForget: (on: boolean) => void
}) {
  const menu = useRowMenu({ enabled: !forgetting && !disabled })
  return (
    <div
      {...menu.rowProps}
      className="group flex flex-col gap-1.5"
      data-script-answer={entry.index}
      data-dirty={(!forgetting && value !== entry.answer) || undefined}
      data-forgetting={forgetting || undefined}
    >
      {showConfig && (
        <span className="text-sm text-ink-3">
          {entry.run_config ? si('manageConfig', { config: entry.run_config }) : si('manageDefaultConfig')}
        </span>
      )}
      <span
        className={cn(
          'whitespace-pre-wrap break-words text-sm text-ink-2',
          forgetting && 'text-ink-3 line-through',
        )}
      >
        {entry.prompt
          ? si('managePrompt', { index: entry.index, prompt: entry.prompt })
          : si('manageNoPrompt', { index: entry.index })}
      </span>
      <div className="flex items-center gap-1.5">
        {forgetting ? (
          <>
            <span className="min-w-0 flex-1 text-sm text-danger-content" data-script-answer-staged>
              {si('manageForgetStaged')}
            </span>
            <Button variant="ghost" size="sm" data-script-answer-undo disabled={disabled} onClick={() => onForget(false)}>
              {si('manageForgetUndo')}
            </Button>
          </>
        ) : (
          <>
            <TextInput
              align="left"
              value={value}
              aria-label={si('answerLabel')}
              // 批量保存在飞时锁住：存的是点按钮那一刻的快照，途中再打的字会被存好后的清理冲掉（Codex #821 P1）
              disabled={disabled}
              onChange={(e) => onChange(e.target.value)}
            />
            <RowMenu state={menu} label={si('manageRowActions', { index: entry.index })} visible="always" className="-mr-2">
              <MenuItem icon={Trash2} danger data-script-answer-forget onSelect={() => onForget(true)}>
                {si('manageForget')}
              </MenuItem>
            </RowMenu>
          </>
        )}
      </div>
      {error && <Notice tone="danger">{error}</Notice>}
    </div>
  )
}
