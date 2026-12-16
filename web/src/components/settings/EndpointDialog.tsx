import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ExternalLink, X } from '@/components/ui/icons'
import { Details, Summary } from '../ui/Details'
import { ICON_SIZE } from '@/components/ui/Icon'
import { t as translate } from '@/i18n'
import {
  fetchAiEndpointModels,
  type AiAgentId,
  type AiEndpoint,
  type AiEndpointPreset,
  type AiModelsFetchReason,
  type saveAiEndpoint,
} from '@/lib/api'
import { cn } from '@/lib/utils'
import { FormRow } from '../FormRow'
import { Button } from '../ui/Button'
import { buttonClass } from '../ui/buttonClass'
import { FIELD_ACTION, FIELD_BOX, FIELD_FOCUS_WITHIN, FIELD_WITH_ACTION } from '../ui/fieldBox'
import { Dialog } from '../ui/Dialog'
import { TextInput } from '../ui/Input'
import { Select } from '../ui/Select'
import { VendorIcon } from './VendorIcon'

/** 本节文案在 dialogs:settings.agents.* 下 */
const ag = (key: string, values?: Record<string, unknown>) =>
  translate(`settings.agents.${key}`, { ns: 'dialogs', ...(values ?? {}) })

/** 预设的界面名：厂商目录给 `label_key`（i18n）；夹具 / 老后端没有就用 `label` */
const presetName = (p: AiEndpointPreset) => (p.label_key ? ag(p.label_key) : p.label)

/** 预设下拉的分组顺序与标题：国内 / 海外 / 其他（官方登录态之外的「自定义」行） */
const REGION_ORDER = ['cn', 'global', 'custom'] as const
const regionTitle = (r: (typeof REGION_ORDER)[number]) =>
  ag(`endpoint.${r === 'cn' ? 'regionCn' : r === 'global' ? 'regionGlobal' : 'regionCustom'}`)

/** 按「国内 / 海外 / 其他」分组；后端没给 `region`（老后端 / 夹具）→ 平铺不分组。组内保持目录顺序 */
function groupedPresetOptions(presets: AiEndpointPreset[]) {
  const row = (p: AiEndpointPreset, group?: string) => ({
    value: p.id,
    label: presetName(p),
    group,
    icon: <VendorIcon iconKey={p.icon_key} size={ICON_SIZE.sm} glyphSize={ICON_SIZE.sm} />,
  })
  if (!presets.some((p) => p.region)) return presets.map((p) => row(p))
  return REGION_ORDER.flatMap((r) =>
    presets.filter((p) => (p.region ?? 'custom') === r).map((p) => row(p, regionTitle(r))),
  )
}

/**
 * 一行字段：**标签列在左 80px、控件在右**（全面打磨 D22，L1）——与导出对话框、
 * 论文样式对话框同一副 `FormRow`。此前这里标签在上、控件通栏，是全站唯一一处
 * 竖排表单，而它就开在设置窗口里。整行仍是 `<label>`：这几个控件都是 `<input>`，
 * 点标签文字等于点输入框。
 */
const Field = ({
  label,
  required,
  error,
  children,
}: {
  label: string
  /** 必填的那一个标上星号，并把「必填」念给读屏听 */
  required?: boolean
  error?: string | null
  children: React.ReactNode
}) => (
  <FormRow
    asLabel
    align="start"
    label={
      <span className="flex items-baseline gap-0.5">
        {label}
        {required && (
          <>
            <span aria-hidden className="text-danger">
              *
            </span>
            <span className="sr-only">{ag('endpoint.requiredAria')}</span>
          </>
        )}
      </span>
    }
  >
    <span className="flex min-w-0 flex-1 flex-col gap-1">
      {children}
      {error && (
        <span role="alert" className="text-xs text-danger">
          {error}
        </span>
      )}
    </span>
  </FormRow>
)

/**
 * 第三方接口编辑。
 *
 * 只从 **Agent 详情 → 模型服务** 打开，不出现在一级设置页——Base URL、
 * 密钥、wire api 是少数人用一次的技术细节，摆在首屏只会让「什么都不用配」
 * 这句话失去说服力。
 *
 * 密钥只写不读：后端从不回传，留空即保留原值，所以编辑一个已有接口时
 * 不必重新粘贴密钥。
 *
 * **两步，不是一张大表**（审计 T45）：新建时先选一个服务预设，地址 / 模型 /
 * 协议由它填好，第二步只剩「名称 + 密钥」；预设填好的那三项折在下面，要改
 * 才展开。没有合适的预设时可以「手动填写」，那时字段一起摊开——那才是真需要
 * 逐个填的场景。编辑一个已存在的接口同样直接进第二步。
 *
 * 模型是**一串条目**而不是一行逗号分隔的字符串：分隔符是什么、空格算不算、
 * 哪个是默认，用户从一个输入框里看不出来。
 *
 * 必填只有名称一项——这是**后端的判据**（`app.py` 保存 endpoint 时只挡
 * `name_missing`），不是这里自己定的；地址留空的语义是「用这个 CLI 自己的
 * 登录态」，不是"没填完"。
 */
export function EndpointDialog({
  agent,
  agentLabel,
  wireApi,
  existing,
  presets,
  onClose,
  onSave,
  saveError,
  focus,
  fieldNote,
}: {
  agent: AiAgentId
  agentLabel: string
  /** OpenAI 族（Codex）：只认 Responses 协议，保存时固定带 responses；界面不提供协议选择 */
  wireApi: boolean
  existing: AiEndpoint | null
  presets: AiEndpointPreset[]
  onClose: () => void
  onSave: (rec: Parameters<typeof saveAiEndpoint>[0]) => void
  /** 保存失败的一句原因（调用方给；显示在表单底部的状态区） */
  saveError?: string | null
  /** 打开后先聚焦哪一格（「重填密钥」「改模型」「改地址」直接落到要改的那一格） */
  focus?: 'key' | 'model' | 'url'
  /** 保存后探测不通的原因：一行小红字紧贴对应输入框下方（不进底栏）；`title` 是悬停时的补充说明 */
  fieldNote?: { field: 'key' | 'model' | 'url'; text: string; title?: string } | null
}) {
  const { t } = useTranslation(['dialogs', 'common'])
  const [label, setLabel] = useState(existing?.label ?? '')
  const [baseUrl, setBaseUrl] = useState(existing?.base_url ?? '')
  const [apiKey, setApiKey] = useState('')
  const [models, setModels] = useState<string[]>(existing?.models ?? [])
  const [modelDraft, setModelDraft] = useState('')
  const [nameError, setNameError] = useState<string | null>(null)
  /** 「从服务商获取」型号：取到的列表（点一下加入）/ 没取到的原因 / 进行中 */
  const [fetched, setFetched] = useState<string[]>([])
  const [fetchReason, setFetchReason] = useState<AiModelsFetchReason | 'empty' | null>(null)
  const [fetching, setFetching] = useState(false)

  // 选中的预设留在本地态：`ui/Select` 是受控的，不留住这一格触发器会一直显示
  // 占位文案，用户看不出自己刚选了哪一个（原生 `<select>` 靠浏览器自己记）
  const [preset, setPreset] = useState('')

  /**
   * 还停在「选预设」那一步吗。编辑已有接口、或这个 Agent 一条预设都没有时，
   * 这一步本来就不存在——那时直接进表单，不摆一个只有占位文案的下拉框。
   */
  const [manual, setManual] = useState(false)
  const choosing = !existing && presets.length > 0 && !preset && !manual
  /** 预设填好的那三项（地址 / 模型 / 协议）默认折起来；手动填写时它们就是主体 */
  const fromPreset = !!preset

  const presetRec = presets.find((x) => x.id === preset)

  const fetchModels = async (refresh: boolean) => {
    setFetching(true)
    setFetchReason(null)
    try {
      const r = await fetchAiEndpointModels({
        id: existing?.id,
        base_url: baseUrl.trim(),
        api_key: apiKey.trim() || undefined,
        refresh,
      })
      const fresh = r.models.filter((m) => !models.includes(m))
      setFetched(fresh)
      setFetchReason(r.source === 'none' ? (r.reason ?? 'network') : fresh.length ? null : 'empty')
    } catch {
      // 请求本身没到后端（断网 / 后端重启）：与「连不上服务商」同一句，不另造一种失败
      setFetched([])
      setFetchReason('network')
    } finally {
      setFetching(false)
    }
  }

  const applyPreset = (id: string) => {
    const p = presets.find((x) => x.id === id)
    if (!p) return
    setPreset(id)
    setFetched([])
    setFetchReason(null)
    setLabel(presetName(p))
    setBaseUrl(p.base_url)
    setModels([...p.models])
  }

  const addModel = () => {
    const v = modelDraft.trim()
    if (!v || models.includes(v)) {
      setModelDraft('')
      return
    }
    setModels([...models, v])
    setModelDraft('')
  }

  const submit = () => {
    const name = label.trim()
    if (!name) {
      // 指出**具体是哪一格**，而不是把保存按钮灰掉让用户自己找
      setNameError(ag('endpoint.nameRequired'))
      return
    }
    // 输入框里打了却没加进列表的型号名：保存时一并带上，不静默丢掉
    const draft = modelDraft.trim()
    const finalModels = draft && !models.includes(draft) ? [...models, draft] : models
    if (finalModels !== models) {
      setModels(finalModels)
      setModelDraft('')
    }
    onSave({
      id: existing?.id,
      label: name,
      agent,
      base_url: baseUrl.trim(),
      api_key: apiKey.trim() || undefined,
      models: finalModels,
      ...(wireApi ? { wire_api: 'responses' as const } : {}),
    })
  }

  useEffect(() => {
    if (!focus) return
    // Radix 对话框打开时自己会抢一次焦点：晚一拍再落到要改的那一格
    const id = window.setTimeout(() => document.querySelector<HTMLElement>(`[data-endpoint-field="${focus}"]`)?.focus(), 60)
    return () => window.clearTimeout(id)
  }, [focus])

  const noteFor = (field: 'key' | 'model' | 'url') =>
    fieldNote?.field === field ? (
      <span data-endpoint-field-note={field} role="alert" title={fieldNote.title} className="mt-0.5 text-xs text-danger">
        {fieldNote.text}
      </span>
    ) : null

  const connectionFields = (
    <>
      <Field label={ag('endpoint.baseUrl')}>
        <TextInput
          value={baseUrl}
          onChange={(e) => setBaseUrl(e.target.value)}
          aria-label={ag('endpoint.baseUrl')}
          placeholder={wireApi ? 'https://…/v1' : 'https://…/anthropic'}
          className="w-full font-mono"
          spellCheck={false}
          data-endpoint-field="url"
        />
        {noteFor('url')}
        {/* 明文 http（局域网里的模型服务器）：只放行、不拦，说一句 */}
        {/^http:\/\//i.test(baseUrl.trim()) && (
          <span data-endpoint-insecure className="type-caption">
            {ag('endpoint.insecureLan')}
          </span>
        )}
      </Field>
      <Field label={ag('endpoint.models')}>
        {/* 一个框装下全部：条目是 chip，输入紧跟在最后一个 chip 之后，回车即添加 */}
        {/* 框走全站唯一那一副（全面打磨 D22，§5）：此前它自己描了一圈 18% 的
            `border-strong`，比同一屏里别的可编辑框重一档 */}
        <span className={cn(FIELD_BOX, FIELD_FOCUS_WITHIN, FIELD_WITH_ACTION, 'min-h-7 w-full')}>
        <span className="flex min-w-0 flex-1 flex-wrap items-center gap-1.5 px-2 py-0.5" data-model-list>
          {models.map((m, i) => (
            /* chip 是状态标签的形状，不是一颗 28 高的小按钮（全面打磨 D22）：20 高、
               无边、surface-2 底——与 `Badge` 同一种读法（这里不能直接用 `Badge`：
               里面还挂着一颗删除钮，而 Badge 是纯文字的） */
            <span
              key={m}
              className="flex h-5 max-w-full items-center gap-1 rounded-sm bg-surface-2 pl-1.5 pr-0.5 font-mono text-xs text-ink-2"
            >
              {m}
              {/* 第一个是默认值——这件事以前只写在占位文案里 */}
              {i === 0 && (
                <span className="font-sans text-xs text-ink-3">
                  {ag('endpoint.modelDefault')}
                </span>
              )}
              <button
                type="button"
                aria-label={ag('endpoint.modelRemove', { name: m })}
                onClick={() => setModels(models.filter((x) => x !== m))}
                className="grid size-4 place-items-center rounded-sm text-ink-faint outline-none hover:bg-border hover:text-ink-2 focus-visible:focus-ring"
              >
                <X size={ICON_SIZE.xs} aria-hidden />
              </button>
            </span>
          ))}
          <input
            value={modelDraft}
            onChange={(e) => setModelDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key !== 'Enter') return
              // 回车加一条，**不提交对话框**——否则打一半就存下去了
              e.preventDefault()
              addModel()
            }}
            placeholder={ag('endpoint.modelPlaceholder')}
            aria-label={ag('endpoint.modelDraftAria')}
            className="h-6 min-w-[150px] flex-1 bg-transparent px-1 font-mono text-sm text-ink outline-none placeholder:text-ink-faint"
            spellCheck={false}
            data-endpoint-field="model"
          />
        </span>
          {/* 框右端一整截就是「添加」（来信 TVM-3W7D：以前打了字才冒出一颗框内小钮，很多人不知道要按回车或点它）；没打字时置灰 */}
          <Button
            variant="secondary"
            size="sm"
            className={FIELD_ACTION}
            disabled={!modelDraft.trim()}
            onClick={addModel}
            data-endpoint-model-add
          >
            {ag('endpoint.modelAdd')}
          </Button>
        </span>
        {noteFor('model')}
        {/* 型号以服务商实时列表为准（预设里的会过时）。只在点按钮时才联网，设置页渲染不碰网络 */}
        <span className="flex flex-wrap items-center gap-1.5" data-model-fetch>
          <Button
            variant="secondary"
            size="sm"
            disabled={fetching || !baseUrl.trim()}
            onClick={() => void fetchModels(fetched.length > 0 || fetchReason !== null)}
          >
            {fetching ? ag('endpoint.fetchingModels') : ag('endpoint.fetchModels')}
          </Button>
          {fetchReason && (
            <span role="status" className="text-xs text-ink-3">
              {fetchReason === 'empty'
                ? ag('endpoint.fetchedEmpty')
                : ag(`endpoint.fetchReason.${fetchReason}`)}
            </span>
          )}
        </span>
        {fetched.length > 0 && (
          <span className="flex flex-col gap-1" data-model-fetched>
            <span className="text-xs text-ink-3">{ag('endpoint.fetchedHint')}</span>
            <span className="flex max-h-24 flex-wrap gap-1 overflow-y-auto">
              {fetched.map((m) => (
                <button
                  key={m}
                  type="button"
                  onClick={() => {
                    setModels([...models, m])
                    setFetched(fetched.filter((x) => x !== m))
                  }}
                  className="h-5 rounded-sm bg-surface-2 px-1.5 font-mono text-xs text-ink-2 outline-none hover:bg-border focus-visible:focus-ring"
                >
                  {m}
                </button>
              ))}
            </span>
          </span>
        )}
      </Field>
    </>
  )

  return (
    <Dialog
      open
      onOpenChange={(v) => !v && onClose()}
      title={
        existing
          ? ag('endpoint.editTitle', { label: existing.label })
          : agentLabel
            ? ag('endpoint.addTitle', { name: agentLabel })
            : ag('endpoint.addTitleGeneric')
      }
      size="md"
      status={
        saveError ? (
          <p role="alert" data-endpoint-save-error className="text-sm text-danger">
            {saveError}
          </p>
        ) : undefined
      }
      footer={
        <>
          <Button variant="ghost" size="md" onClick={onClose}>
            {t('common:actions.cancel')}
          </Button>
          {!choosing && (
            <Button variant="primary" size="md" onClick={submit}>
              {t('common:actions.save')}
            </Button>
          )}
        </>
      }
    >
      {choosing ? (
        /* 第一步：选一个预设。地址 / 模型 / 协议由它填好，第二步只剩名称 + 密钥 */
        <div className="flex flex-col gap-4" data-endpoint-step="preset">
          <Field label={ag('endpoint.preset')} required>
            <Select
              value={preset}
              onChange={applyPreset}
              options={groupedPresetOptions(presets)}
              placeholder={ag('endpoint.presetPlaceholder')}
              ariaLabel={ag('endpoint.presetAria')}
              className="w-full"
            />
          </Field>
          <div>
            <Button variant="ghost" size="sm" onClick={() => setManual(true)}>
              {ag('endpoint.manual')}
            </Button>
          </div>
        </div>
      ) : (
        <div className="flex flex-col gap-5" data-endpoint-step="form">
          <Field label={ag('endpoint.name')} required error={nameError}>
            <TextInput
              value={label}
              onChange={(e) => {
                setLabel(e.target.value)
                setNameError(null)
              }}
              aria-label={ag('endpoint.name')}
              aria-invalid={nameError ? true : undefined}
              className="w-full"
            />
          </Field>
          <div className="flex flex-col gap-1.5">
            <Field label={ag('endpoint.apiKey')}>
              <TextInput
                type="password"
                value={apiKey}
                onChange={(e) => setApiKey(e.target.value)}
                aria-label={ag('endpoint.apiKey')}
                placeholder={
                  existing?.has_key
                    ? ag('endpoint.apiKeySaved', { hint: existing.key_hint })
                    : 'sk-…'
                }
                className="w-full font-mono"
                spellCheck={false}
                data-endpoint-field="key"
              />
              {noteFor('key')}
            </Field>
            {presetRec && (presetRec.key_url || presetRec.key_hint_key) && (
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 pl-[92px] text-xs text-ink-3">
                {presetRec.key_url && (
                  // 外链走全站同一种写法：<a target=_blank rel=noreferrer>，由系统浏览器打开
                  <a
                    href={presetRec.key_url}
                    target="_blank"
                    rel="noreferrer"
                    data-key-link
                    className={buttonClass({ variant: 'ghost', size: 'sm' })}
                  >
                    {ag('endpoint.getKey')}
                    <ExternalLink size={ICON_SIZE.xs} aria-hidden />
                  </a>
                )}
                {presetRec.key_hint_key && <span data-key-hint>{ag(presetRec.key_hint_key)}</span>}
              </div>
            )}
            {/* 隐私说明：一句准确的短话紧跟在密钥下面，细节在末尾展开。**不许虚构安全保证**——
                下面每一句都对着 `engine/ai_providers.py` 与 `engine/config.py`
                核过（审计 T45）。特别是权限那条：`_harden()` 在 Windows 上
                直接 return，所以那句话不能说成"已经收好了"。 */}
          </div>

          {fromPreset ? (
            <Details className="group border-y border-border">
              {/* 折叠头与别处同高（全面打磨 D22，§3：一律 28），不是 48 */}
              <Summary className="flex min-h-7 cursor-default items-center gap-2 text-sm font-medium text-ink-2">
                <span className="min-w-0 flex-1 truncate">{ag('endpoint.presetFilled')}</span>
                <span className="shrink-0 truncate text-xs font-normal text-ink-3">
                  {presetRec ? presetName(presetRec) : ''}
                </span>
              </Summary>
              <div className="flex flex-col gap-5 pb-5 pt-1">{connectionFields}</div>
            </Details>
          ) : (
            <div className="flex flex-col gap-5 border-t border-border pt-5">{connectionFields}</div>
          )}

          <Details className="group text-xs leading-relaxed text-ink-3">
            <Summary className="inline-flex cursor-default items-center gap-1 hover:text-ink-2">
              {ag('endpoint.keyNoteMore')}
            </Summary>
            {/* 密钥那一句原本常驻在密钥框下面（全面打磨 D22）：它和这里的三条是同一件事，
                而那一句又是三条里的第一条——常驻一份、展开再读一遍 */}
            <ul className="mt-2 flex list-disc flex-col gap-1.5 pl-5">
              <li>{ag('endpoint.keyNote')}</li>
              <li>{ag('endpoint.keyNoteWhere')}</li>
              <li>{ag('endpoint.keyNotePerms')}</li>
              <li>{ag('endpoint.keyNoteDiagnostics')}</li>
            </ul>
          </Details>
        </div>
      )}
    </Dialog>
  )
}
