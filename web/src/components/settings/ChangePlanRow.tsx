import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { setAnswerBlocksEnabled, setChangePlanEnabled } from '@/lib/api'
import { useAiStore } from '@/store/aiStore'
import { FieldGroup } from '../ui/FormSection'
import { Toggle } from '../ui/Toggle'
import { ag } from './agentState'
import { SettingRow, settingRowLabelId } from './SettingRow'

/** 存一个开关：先动、没存上退回、存上了刷新能力（两行共用，行为同一处） */
function useSwitch(flag: boolean | undefined, fallback: boolean, save: (v: boolean) => Promise<boolean>) {
  const [value, setValue] = useState(flag ?? fallback)
  const [busy, setBusy] = useState(false)
  useEffect(() => setValue(flag ?? fallback), [flag, fallback])
  const change = async (next: boolean) => {
    const prev = value
    setValue(next) // 先动：开关不该等一次本机往返
    setBusy(true)
    try {
      setValue(await save(next))
    } catch {
      setValue(prev) // 没存上就退回原样，不让界面说谎
      setBusy(false)
      return
    }
    // 已存上：能力刷新失败不退回（后端已是新值）
    await useAiStore.getState().loadCaps(false).catch(() => undefined)
    setBusy(false)
  }
  return { value, busy, change }
}

/**
 * 设置 → 改图助手 → 「高级」里的一个开关：「改图前先给我看修改方案」（ADR 0206 PR 4，默认开）。
 * 关掉 = 改图助手直接改脚本（旧行为）；只管改图助手，一键排版从不出卡、直接落地（ADR 0206 修订 2026-11-30）。后端不给 `change_plan_enabled`（老后端 / 还没探测到）= 整行不渲染。
 * 下面跟一行「回答用清单和选项呈现」（ADR 0245，12-21 起默认开）。界面上只有开关行：不加说明、副标题、警告横条。
 */
export function ChangePlanRow() {
  useTranslation('dialogs')
  const flag = useAiStore((s) => s.caps?.change_plan_enabled)
  const blocksFlag = useAiStore((s) => s.caps?.answer_blocks_enabled)
  const plan = useSwitch(flag === undefined ? undefined : flag !== false, true, async (v) => (await setChangePlanEnabled(v)).change_plan_enabled)
  const blocks = useSwitch(blocksFlag, true, async (v) => (await setAnswerBlocksEnabled(v)).answer_blocks_enabled)
  if (typeof flag !== 'boolean') return null

  return (
    <FieldGroup data-change-plan-group>
      <SettingRow
        label={ag('changePlan')}
        controlId="setting-change-plan"
        data-settings-anchor="ai.changePlan"
        data-change-plan-switch
      >
        <Toggle
          aria-labelledby={settingRowLabelId('setting-change-plan')}
          id="setting-change-plan"
          checked={plan.value}
          disabled={plan.busy}
          onChange={(v) => void plan.change(v)}
        />
      </SettingRow>
      {/* 提问回答用结构块（ADR 0245）：只在修改方案开着时有意义（结构块走的是方案这条路），关着就不出这一行；老后端没有这一键也不出 */}
      {plan.value && typeof blocksFlag === 'boolean' && (
        <SettingRow label={ag('answerBlocks')} controlId="setting-answer-blocks" data-settings-anchor="ai.answerBlocks" data-answer-blocks-switch>
          <Toggle
            aria-labelledby={settingRowLabelId('setting-answer-blocks')}
            id="setting-answer-blocks"
            checked={blocks.value}
            disabled={blocks.busy}
            onChange={(v) => void blocks.change(v)}
          />
        </SettingRow>
      )}
    </FieldGroup>
  )
}
