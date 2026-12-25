import { useCallback, useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { listJoin } from '@/i18n/format'
import { PRODUCT_NAME } from '@/lib/brand'
import { Ellipsis, RotateCcw, Unplug } from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import {
  HostShellError,
  hostDiagnostic,
  hostErrorText,
  parseDisconnectAll,
  parseHostList,
  parseHostResult,
  type HostList,
  type HostRow,
  type HostResult,
} from '@/lib/hostConnect'
import { isDesktop, runCodexIntegration, runHostIntegration } from '@/lib/desktop'
import { isBetaBuild, useUpdateStore } from '@/store/updateStore'
import { parseCodexResult } from '@/lib/codexInstall'
import { BrandLogo } from './BrandLogo'
import { Button, IconButton } from '../ui/Button'
import { FieldGroup, FormSection } from '../ui/FormSection'
import { Dialog } from '../ui/Dialog'
import { Menu, MenuItem } from '../ui/Menu'
import { DiagnosticDisclosure, GroupNotice, SettingRow } from './SettingRow'

/**
 * 设置 →「AI 编辑器」（用户 2026-10-27，与「连接 AI」并列的独立一组）。
 *
 * 装了的宿主每个一行：一个「接入」；接好的「已接入」+ ⋯（断开）；指向失效的「修复」；经插件接入的不给「断开」（Tavotto 断不开）。
 * 没装的收进最后一行。「全部断开」给 macOS 用户删应用之前用：那里没有卸载器（ADR 0237）。
 * **点一下就接好，不选文件夹**（用户 2026-11-04，ADR 0009 §1b）：范围由 MCP 服务端定——宿主报的项目目录优先，
 * 不报的宿主是本机任意位置，只拦凭据类文件（.env、私钥、凭据目录、浏览器登录数据）。
 *
 * **按钮背后是那条命令，不是第二套安装器**：`tavotto-cli hosts … --json`（`engine/hostconnect.py`），这里只渲染
 * 它那一行 JSON。失败显示翻译过的一句原因，路径、命令输出与错误码只在「详情」里，可一键复制。浏览器模式没有壳，
 * 整组不显示——**不画一个按不动的按钮**。
 */
export function HostsPanel() {
  const { t } = useTranslation('dialogs')
  const tx = useCallback(
    (key: string, values?: Record<string, unknown>) => t(`settings.hosts.${key}`, values ?? {}),
    [t],
  )
  const desktop = isDesktop()
  const beta = useUpdateStore((s) => isBetaBuild(s.status))
  const [list, setList] = useState<HostList | null>(null)
  const [listError, setListError] = useState<string | null>(null)
  /** 「全部断开」本身出的错：和读列表的错分开存，随后那次刷新不许把它清掉 */
  const [allError, setAllError] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [result, setResult] = useState<HostResult | null>(null)
  const [shellCode, setShellCode] = useState<{ host: string; code: string } | null>(null)
  const [announce, setAnnounce] = useState('')
  /** 这次打开设置后新接好的：各自留一句「接下来做什么」，接下一家时不消失 */
  const [fresh, setFresh] = useState<string[]>([])
  const [confirmAll, setConfirmAll] = useState(false)
  const [notDisconnected, setNotDisconnected] = useState<string[]>([])
  const [overwriteHost, setOverwriteHost] = useState<string | null>(null)

  const refresh = useCallback(async () => {
    try {
      setList(parseHostList(await runHostIntegration('list')))
      setListError(null)
    } catch (e) {
      setListError(e instanceof HostShellError ? e.code : 'spawn_failed')
    }
  }, [])

  useEffect(() => {
    if (desktop) void refresh()
  }, [desktop, refresh])

  if (!desktop) return null

  // 测试版（ADR 0234）不改外部编辑器的配置：名单照常看，按钮不可点、悬停说明一句；引擎那边同样拒绝
  const betaReason = beta ? hostErrorText('beta_channel') : undefined

  const label = (id: string) => list?.hosts.find((h) => h.id === id)?.label ?? id

  const run = async (action: 'connect' | 'disconnect', host: string) => {
    setBusy(host)
    setResult(null)
    setShellCode(null)
    try {
      const r = parseHostResult(await runHostIntegration(action, host))
      setResult(r)
      setFresh((ids) => [...ids.filter((x) => x !== host), ...(r.ok && r.state === 'needs_new_session' ? [host] : [])])
      setAnnounce(r.ok ? tx('announce.ok') : tx('announce.failed'))
    } catch (e) {
      setShellCode({ host, code: e instanceof HostShellError ? e.code : 'spawn_failed' })
      setAnnounce(tx('announce.failed'))
    } finally {
      setBusy(null)
      void refresh()
    }
  }

  /** 「更新」：Codex 插件落后时，走 `tavotto codex upgrade`（与终端同一条通道）。失败显示翻译过的一句 */
  const upgradeCodex = async () => {
    setBusy('codex')
    setResult(null)
    setShellCode(null)
    try {
      const r = parseCodexResult(await runCodexIntegration('upgrade'))
      if (r.ok) {
        setAnnounce(tx('announce.ok'))
      } else {
        const code = r.error_code ?? r.steps.find((x) => !x.ok && x.error_code)?.error_code ?? 'other'
        setShellCode({ host: 'codex', code })
        setAnnounce(tx('announce.failed'))
      }
    } catch (e) {
      setShellCode({ host: 'codex', code: e instanceof Error ? e.message : 'spawn_failed' })
      setAnnounce(tx('announce.failed'))
    } finally {
      setBusy(null)
      void refresh()
    }
  }

  /** 「覆盖」：用户在确认框里点过才带 `--force-skill` */
  const overwriteSkill = async (host: string) => {
    setOverwriteHost(null)
    setBusy(host)
    setResult(null)
    setShellCode(null)
    try {
      const r = parseHostResult(await runHostIntegration('connect_force_skill', host))
      setResult(r)
      setAnnounce(r.ok ? tx('announce.ok') : tx('announce.failed'))
    } catch (e) {
      setShellCode({ host, code: e instanceof HostShellError ? e.code : 'spawn_failed' })
      setAnnounce(tx('announce.failed'))
    } finally {
      setBusy(null)
      void refresh()
    }
  }

  /** 「全部断开」：引擎只撤自己写的那些；另一份 Tavotto 写的不动 */
  const disconnectAll = async () => {
    setConfirmAll(false)
    setBusy('*')
    setResult(null)
    setShellCode(null)
    setNotDisconnected([])
    setAllError(null)
    try {
      const failed = parseDisconnectAll(await runHostIntegration('disconnect_all'))
      setNotDisconnected(failed)
      setAnnounce(failed.length ? tx('announce.failed') : tx('announce.ok'))
    } catch (e) {
      setAllError(e instanceof HostShellError ? e.code : 'spawn_failed')
      setAnnounce(tx('announce.failed'))
    } finally {
      setBusy(null)
      void refresh()
    }
  }

  /** 刚接好的那一次多说一句「接下来做什么」；离开设置页就没有了 */
  const statusFor = (h: HostRow): string | undefined => {
    if (!h.connected || !fresh.includes(h.id)) return undefined
    const key = h.id === 'claude-desktop' ? 'next.quit' : h.id === 'codex' ? 'next.reopen' : 'next.newChat'
    return tx(key, { host: h.label, product: PRODUCT_NAME })
  }

  const connectedText = (h: HostRow): string =>
    h.viaPlugin ? tx('viaPlugin', { product: PRODUCT_NAME }) : h.update ? tx('updateAvailable') : tx('connected')

  const missing = list?.hosts.filter((h) => !h.installed) ?? []
  // 失效的那些也算：删应用前最该清的就是它们，`disconnect_all` 也会撤掉指向不存在程序的条目
  const canDisconnect = list?.hosts.some((h) => (h.connected && !h.viaPlugin) || h.state === 'needs_repair') ?? false

  return (
    <FormSection
      title={tx('title')}
      action={
        canDisconnect && !beta && (
          <Button
            variant="ghost"
            size="sm"
            loading={busy === '*'}
            disabled={busy !== null}
            data-hosts-disconnect-all
            onClick={() => setConfirmAll(true)}>
            {tx('disconnectAll')}
          </Button>
        )
      }>
      <p aria-live="polite" className="sr-only">
        {announce}
      </p>
      <FieldGroup data-hosts-section>
        {listError && <GroupNotice tone="danger">{hostErrorText(listError)}</GroupNotice>}
        {allError && (
          <GroupNotice tone="danger" data-hosts-disconnect-all-error>
            {hostErrorText(allError)}
          </GroupNotice>
        )}
        {notDisconnected.length > 0 && (
          <GroupNotice tone="danger" data-hosts-not-disconnected>
            {tx('disconnectAllFailed', { hosts: listJoin(notDisconnected.map(label)) })}
          </GroupNotice>
        )}
        {list?.hosts
          .filter((h) => h.installed)
          .map((h) => {
            const shell = shellCode?.host === h.id ? shellCode.code : null
            const failed = result?.host === h.id && !result.ok ? result : null
            const failure = shell
              ? hostErrorText(shell, h.label)
              : failed
                ? hostErrorText(failed.error_code, h.label)
                : null
            return (
              <div key={h.id} className="flex min-h-12 flex-col gap-2 [&>[data-setting-row]]:min-h-0" data-host-row={h.id}>
                <SettingRow
                  label={h.label}
                  leading={<BrandLogo logo={h.id} size={ICON_SIZE.md} />}
                  status={statusFor(h)}>
                  {h.connected ? (
                    <>
                      <span className="text-sm text-ink-2" data-host-connected data-host-state={hostState(h)}>
                        {connectedText(h)}
                      </span>
                      {h.update && !beta && (
                        <Button
                          variant="secondary"
                          size="sm"
                          loading={busy === h.id}
                          disabled={busy !== null}
                          data-host-update={h.id}
                          onClick={() => void upgradeCodex()}>
                          {busy === h.id ? tx('updating') : tx('update')}
                        </Button>
                      )}
                      {!h.viaPlugin && !beta && (
                        <Menu
                          align="end"
                          width={220}
                          trigger={
                            <IconButton label={tx('more', { host: h.label })} iconSize="sm" data-host-more>
                              <Ellipsis size={ICON_SIZE.sm} aria-hidden />
                            </IconButton>
                          }>
                          {h.skill === 'modified' && h.id !== 'codex' && (
                            <MenuItem
                              icon={RotateCcw}
                              disabled={busy !== null}
                              data-host-overwrite={h.id}
                              onSelect={() => setOverwriteHost(h.id)}>
                              {tx('overwrite')}
                            </MenuItem>
                          )}
                          <MenuItem icon={Unplug} disabled={busy !== null} onSelect={() => void run('disconnect', h.id)}>
                            {tx('disconnect')}
                          </MenuItem>
                        </Menu>
                      )}
                    </>
                  ) : (
                    <>
                      {h.state === 'needs_repair' && busy !== h.id && (
                        <span className="flex items-center gap-1.5 text-sm text-ink-2" data-host-broken>
                          <span className="size-1.5 rounded-full bg-danger" aria-hidden />
                          {tx('needsRepair')}
                        </span>
                      )}
                      <Button
                        variant="secondary"
                        size="sm"
                        loading={busy === h.id}
                        disabled={busy !== null || beta}
                        disabledReason={betaReason}
                        data-host-connect={h.id}
                        onClick={() => void run('connect', h.id)}>
                        {busy === h.id
                          ? tx('running')
                          : failure
                            ? tx('retry')
                            : h.state === 'needs_repair'
                              ? tx('repair')
                              : tx('connect')}
                      </Button>
                    </>
                  )}
                </SettingRow>
                {failure && (
                  <GroupNotice tone="danger" detail={failed ? hostDiagnostic(failed) : undefined} data-host-steps>
                    {failure}
                  </GroupNotice>
                )}
              </div>
            )
          })}
        {missing.length > 0 && (
          <DiagnosticDisclosure variant="row" title={tx('missing', { count: missing.length })} data-hosts-missing>
            <ul className="flex flex-col">
              {missing.map((h) => (
                <li key={h.id} className="flex min-h-8 items-center gap-2.5 text-base text-ink-2" data-host-row={h.id} data-host-missing>
                  <BrandLogo logo={h.id} size={ICON_SIZE.md} />
                  {h.label}
                </li>
              ))}
            </ul>
          </DiagnosticDisclosure>
        )}
      </FieldGroup>
      <ConfirmDialog
        open={overwriteHost !== null}
        onClose={() => setOverwriteHost(null)}
        title={tx('overwriteTitle', { host: label(overwriteHost ?? '') })}
        body={tx('overwriteBody', { product: PRODUCT_NAME })}
        confirm={tx('overwriteConfirm')}
        cancel={tx('cancel')}
        onConfirm={() => overwriteHost && void overwriteSkill(overwriteHost)}
        name="overwrite"
      />
      <ConfirmDialog
        open={confirmAll}
        onClose={() => setConfirmAll(false)}
        title={tx('disconnectAllTitle')}
        body={tx('disconnectAllBody', { product: PRODUCT_NAME })}
        confirm={tx('disconnectAll')}
        cancel={tx('cancel')}
        onConfirm={() => void disconnectAll()}
        name="disconnect-all"
      />
    </FormSection>
  )
}

/** 稳定的 `data-host-state`：via-plugin / plugin-outdated / skill-modified / connected */
function hostState(h: HostRow): string {
  if (h.viaPlugin) return 'via-plugin'
  if (h.update) return 'plugin-outdated'
  return h.skill === 'modified' ? 'skill-modified' : 'connected'
}

function ConfirmDialog({
  open,
  onClose,
  onConfirm,
  title,
  body,
  confirm,
  cancel,
  name,
}: {
  open: boolean
  onClose: () => void
  onConfirm: () => void
  title: string
  body: string
  confirm: string
  cancel: string
  name: string
}) {
  return (
    <Dialog
      open={open}
      onOpenChange={(v) => !v && onClose()}
      title={title}
      size="sm"
      footer={{
        secondary: (
          <Button variant="secondary" size="lg" onClick={onClose}>
            {cancel}
          </Button>
        ),
        primary: (
          <Button variant="primary" size="lg" data-host-confirm={name} onClick={onConfirm}>
            {confirm}
          </Button>
        ),
      }}>
      <p className="text-sm text-ink-2">{body}</p>
    </Dialog>
  )
}
