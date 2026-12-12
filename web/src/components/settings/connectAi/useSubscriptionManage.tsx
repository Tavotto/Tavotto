import { useState, type ReactNode } from 'react'
import { backendErrorText, patchAiAgent, type AiAgentId, type AiConnection, type AiVendor, type AiVendorMethod } from '@/lib/api'
import { msg } from '@/i18n'
import { useAiStore } from '@/store/aiStore'
import { askConfirm } from '@/store/uiStore'
import { Button } from '../../ui/Button'
import { cx } from './copy'
import { useLoginFlow } from './useLoginFlow'
import { loginAgentOf } from './vendors'

const ignoreConnected = () => {}

/**
 * 已连接的订阅登录（Claude Code / Codex CLI 的登录）右侧的两个动作：
 *
 *   * **更换账号**：重新发起这个 CLI 的官方登录命令（`useLoginFlow`，与首次登录同一条路）。登录是整台电脑共用的，
 *     所以先确认，说清命令行里的账号也会一起换；中途放弃则原账号不变；
 *   * **断开**：只让 Tavotto 不再使用它（`PATCH /api/ai/agents/<id> {enabled:false}`），**不动 CLI 自己的登录**——
 *     替用户执行 `auth logout` 会把他终端里的会话一起退掉。之后这一行变成「已断开 + 重新连接」。
 *
 * Tavotto 不读、不存订阅的凭据，所以这里也没有什么可删。
 */
export function useSubscriptionManage(
  vendor: AiVendor,
  method: AiVendorMethod,
  connection: AiConnection | undefined,
): { actions: ReactNode; hint: ReactNode; switching: boolean } {
  const agentId = loginAgentOf(vendor, method) as AiAgentId
  const product = useAiStore((s) => s.caps?.agents.find((a) => a.id === agentId)?.display_name) ?? agentId
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  // 换账号不是「新连上一个」：不通知外层（否则连接弹窗会当成连接完成而收起）
  const flow = useLoginFlow(vendor, method, ignoreConnected)
  const name = connection?.label ?? ''

  const changeAccount = async () => {
    const ok = await askConfirm({
      title: msg('settings.connectAi.changeAccountTitle', { name }, 'dialogs'),
      body: msg('settings.connectAi.changeAccountBody', { product }, 'dialogs'),
      confirmLabel: msg('settings.connectAi.changeAccount', undefined, 'dialogs'),
    })
    if (ok) flow.begin()
  }
  const disconnect = async () => {
    const ok = await askConfirm({
      title: msg('settings.connectAi.disconnectSubscriptionTitle', { name }, 'dialogs'),
      body: msg('settings.connectAi.disconnectSubscriptionBody', { product }, 'dialogs'),
      confirmLabel: msg('settings.connectAi.disconnect', undefined, 'dialogs'),
      danger: true,
    })
    if (!ok) return
    setError(null)
    setBusy(true)
    try {
      await patchAiAgent(agentId, { enabled: false })
      await useAiStore.getState().loadCaps(true)
    } catch (e) {
      setError(backendErrorText(e))
    } finally {
      setBusy(false)
    }
  }

  return {
    /** 正在换账号：行里只留「等待登录…」这一个状态，「已连接」先收起 */
    switching: !flow.idle,
    actions: (
      <span className="flex shrink-0 items-center">
        {flow.idle ? (
          <Button variant="ghost" size="sm" className="text-ink-2" data-connect-change-account onClick={() => void changeAccount()}>
            {cx('changeAccount')}
          </Button>
        ) : (
          flow.button
        )}
        {/* 负右边距让字的右缘与上下行的箭头 / 按钮对齐（同 `SiwcSignOut`） */}
        <Button variant="ghost" size="sm" className="-mr-2 text-ink-2" data-connect-disconnect disabled={busy} onClick={() => void disconnect()}>
          {cx('disconnect')}
        </Button>
      </span>
    ),
    hint: error ? (
      <p role="alert" className="text-xs text-danger">
        {error}
      </p>
    ) : (
      flow.hint
    ),
  }
}
