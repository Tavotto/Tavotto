import { useEffect, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { ArrowLeft } from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import { BrandMark } from '@/components/ui/BrandMark'
import { useAppName } from '@/hooks/useAppName'
import { PRIVACY_DOC_URL } from '@/lib/brand'
import { t as translate } from '@/i18n'
import { readyConnections, type AiConnection, type AiVendor } from '@/lib/api'
import { useAiStore } from '@/store/aiStore'
import { Button, IconButton } from '../../ui/Button'
import { Dialog } from '../../ui/Dialog'
import { BrandLogo } from '../BrandLogo'
import { BrandLines } from './BrandLines'
import { CompatibleEndpoint } from './CompatibleEndpoint'
import { cx } from './copy'
import { MethodList } from './MethodList'
import { connectionOf, connectionsOf, customConnections, customVendorOf, listedVendors, methodsOf, vendorName } from './vendors'
import { chatgptVendorOf, StarterChoices, type StarterIcons } from './StarterChoices'
import { VendorRow } from './VendorRow'

/** 卡上默认露几家（用户决策：5 家，其余在「更多 AI…」里） */
export const CONNECT_AI_VISIBLE = 5

/** 连接卡里会随用户操作变化的导航状态：展开全部、进了哪家的二级卡片、首屏选了「其他方式」、Key 类展开。
 *  弹窗把它放在自己身上（转到「其他兼容接口」时弹窗内容会卸载，回来要原样），嵌在别处的连接卡可以不传、用自己的一份。 */
export function useConnectAiNav(list?: 'all') {
  const [all, setAll] = useState(false)
  const [step, setStep] = useState<AiVendor | null>(null)
  const [route, setRoute] = useState<'all' | null>(list ?? null)
  const [keysOpen, setKeysOpen] = useState(false)
  return { all, setAll, step, setStep, route, setRoute, keysOpen, setKeysOpen }
}
export type ConnectAiNav = ReturnType<typeof useConnectAiNav>

/**
 * 连接卡的内容（不带对话框外壳）：二级卡片的返回行 / 调用方给的开头、按系统语言排好的厂商列表（或新手首屏的两条路）、
 * 「隐私政策」小字链接。连接弹窗与新手引导用的是同一份逻辑；「其他兼容接口…」、关闭与「稍后」由外壳负责（`onManual`）。
 */
export function ConnectAiBody({
  list,
  nav: navProp,
  onConnected,
  onManual,
  intro,
  headerClassName,
  listClassName,
  starterIcons,
}: {
  list?: 'all'
  /** 导航状态放在外壳上时传进来；不传就用自己的一份 */
  nav?: ConnectAiNav
  onConnected: (c?: AiConnection) => void
  /** 点了「其他兼容接口…」 */
  onManual: () => void
  /** 首层（不在某一家的二级卡片里）时的开头 */
  intro?: ReactNode
  headerClassName?: string
  listClassName?: string
  /** 新手首屏三行前面的图标（不传 = 原样：订阅那一行是厂商标志，另两行没有图标） */
  starterIcons?: StarterIcons
}) {
  useTranslation('dialogs')
  const caps = useAiStore((s) => s.caps)
  const ownNav = useConnectAiNav(list)
  const { all, setAll, step, setStep, route, setRoute, keysOpen, setKeysOpen } = navProp ?? ownNav
  const vendors = listedVendors(caps)
  // 「Tavotto Agent」（内置 AI）排在最前，不占「默认露 5 家」的名额
  const visible = CONNECT_AI_VISIBLE + vendors.filter((v) => v.connect === 'hosted').length
  const shown = all ? vendors : vendors.slice(0, visible)

  // 新手首屏：一个连接都没有 → 两条路；点「其他方式」才是完整列表。已有连接的用户维持现有列表
  const readyCount = readyConnections(caps).length
  const chatgpt = chatgptVendorOf(vendors)
  const starter = !!caps && readyCount === 0 && !!chatgpt && route === null
  // 没有授权的「Tavotto Agent」开通入口：新手首屏也要看得到（没有可用连接的人最需要它）；有授权时它是真连接，此时 readyCount > 0、不走首屏
  const lockedHosted = vendors.find((v) => v.connect === 'hosted' && v.locked)
  const keyVendors = vendors.filter((v) => methodsOf(v).every((m) => m.kind === 'key'))

  return (
    <>
      <div className={headerClassName}>
        {step ? (
          <div data-connect-step={step.id} className="flex items-center gap-3">
            <IconButton data-connect-back label={cx('back')} tip={false} onClick={() => setStep(null)}>
              <ArrowLeft size={ICON_SIZE.md} />
            </IconButton>
            <BrandLogo logo={step.logo} size={32} />
            <span className="truncate text-lg font-medium text-ink">{vendorName(step)}</span>
          </div>
        ) : (
          intro
        )}
      </div>
      <div data-connect-scroll className={listClassName}>
        {step ? (
          <div className="pt-2">
            <MethodList vendor={step} connections={connectionsOf(caps, step)} onConnected={onConnected} />
          </div>
        ) : (
          starter && chatgpt ? (
            <StarterChoices
              chatgpt={chatgpt}
              keyVendors={keyVendors}
              keysOpen={keysOpen}
              onToggleKeys={() => setKeysOpen((v) => !v)}
              onOther={() => setRoute('all')}
              onConnected={onConnected}
              icons={starterIcons}
              renderHostedRow={
                lockedHosted ? () => <VendorRow key={lockedHosted.id} vendor={lockedHosted} onConnected={onConnected} /> : undefined
              }
              renderKeyRow={(v) => (
                <VendorRow
                  key={v.id}
                  vendor={v}
                  connection={connectionOf(caps, v)}
                  connections={connectionsOf(caps, v)}
                  onConnected={onConnected}
                  onChooseMethods={setStep}
                />
              )}
            />
          ) : (
          <>
            <ul className="-mx-4 flex flex-col">
              {shown.map((v) => (
                <VendorRow
                  key={v.id}
                  vendor={v}
                  connection={connectionOf(caps, v)}
                  connections={connectionsOf(caps, v)}
                  onConnected={onConnected}
                  onChooseMethods={setStep}
                />
              ))}
              {/* 用户自填地址的连接：接在厂商后面（「更多 AI…」之前），状态与按钮和厂商行同一套；没有就什么都不出现 */}
              {customConnections(caps).map((c) => (
                <VendorRow key={c.id} vendor={customVendorOf(c)} connection={c} onConnected={onConnected} onChooseMethods={setStep} />
              ))}
            </ul>
            {!all && vendors.length > visible && (
              <div>
                <Button variant="ghost" size="sm" data-connect-more onClick={() => setAll(true)}>
                  {cx('more')}
                </Button>
              </div>
            )}
            {(all || vendors.length <= visible) && (
              <div>
                <Button variant="ghost" size="sm" data-connect-other onClick={onManual}>
                  {cx('other')}
                </Button>
              </div>
            )}
          </>
          )
        )}
        {/* 外发说明已从弹窗移除（维护者 2026-12-11）：改由隐私政策承载，这里只留一个小字链接 */}
        <div className="mt-[18px] pb-5 pt-1">
          <a
            href={PRIVACY_DOC_URL}
            target="_blank"
            rel="noreferrer"
            data-connect-privacy
            className="text-xs text-ink-3 underline underline-offset-2 hover:text-ink"
          >
            {translate('telemetry.policy', { ns: 'dialogs' })}
          </a>
        </div>
      </div>
    </>
  )
}

/**
 * 「连接一个 AI」：宽矩形小弹窗（不是设置页）——左侧是会动的品牌竖线画（`BrandLines`，窄屏不显示），
 * 右侧是标题 + 一句说明 + 按系统语言排好的厂商列表（默认前 5 家 +「更多 AI…」，展开后末尾是「其他兼容接口…」）。
 * 整个弹窗高度固定，列表在右栏里自己滚。点 Key 类就地展开 Key 表单；点订阅类直接登录；一家厂商有多种
 * 连接方式（API Key / 订阅登录）时进二级卡片让用户自己选。连好（capabilities 已刷新）后自动关闭并调
 * `onConnected`。「稍后」= 关闭，什么都不改。卡片内容是 `ConnectAiBody`（与新手引导同一份）。
 */
export function ConnectAiDialog({
  open,
  reason = 'general',
  name,
  list,
  onClose,
  onConnected,
}: {
  open: boolean
  reason?: 'general' | 'fix' | 'convert'
  /** reason=convert 时文案里的脚本名 */
  name?: string
  /** 'all' = 直接给完整厂商列表，不走新手首屏 */
  list?: 'all'
  onClose: () => void
  onConnected?: (c?: AiConnection) => void
}) {
  const appName = useAppName()
  useTranslation('dialogs')
  const caps = useAiStore((s) => s.caps)
  const [manual, setManual] = useState(false)
  const nav = useConnectAiNav(list)
  const title = reason === 'fix' ? cx('titleFix') : reason === 'convert' ? cx('titleConvert') : cx('title')
  const subtitle = reason === 'convert' ? cx('subtitleConvert', { name: name ?? '' }) : cx('subtitle')
  const readyCount = readyConnections(caps).length

  const finished = useRef(false)
  const done = (c?: AiConnection) => {
    if (finished.current) return
    finished.current = true
    onConnected?.(c)
    onClose()
  }
  // 在别处（终端里、另一个窗口）连好了：caps 轮询到新的 ready 连接，同样算连上
  const baseline = useRef<Set<string> | null>(null)
  useEffect(() => {
    if (!open || !caps) return
    const ready = readyConnections(caps)
    if (baseline.current === null) baseline.current = new Set(ready.map((c) => c.id))
    else {
      const fresh = ready.find((c) => !baseline.current!.has(c.id))
      if (fresh) done(fresh)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, caps, readyCount])

  return (
    <>
      <Dialog
        open={open && !manual}
        onOpenChange={(v) => !v && onClose()}
        title={title}
        description={subtitle}
        chrome="split"
        width={800}
        height="480px"
        anchor="connect-ai"
      >
        <div data-connect-ai-dialog={reason} className="flex h-full min-h-0">
          <div
            data-connect-brand
            style={{ backgroundColor: 'var(--color-paper-ink)' }}
            className="relative hidden w-[40%] shrink-0 overflow-hidden text-paper min-[700px]:block"
          >
            <BrandLines className="absolute inset-0 size-full" />
            <div className="pointer-events-none absolute left-5 top-5 flex items-center gap-2">
              <BrandMark size={24} tone="mono" />
              <span className="text-base font-medium">{appName}</span>
            </div>
          </div>
          <div className="flex min-w-0 flex-1 flex-col">
            <ConnectAiBody
              list={list}
              nav={nav}
              onConnected={done}
              onManual={() => setManual(true)}
              headerClassName="shrink-0 px-6 pb-2 pt-5 pr-12"
              listClassName="min-h-0 flex-1 overflow-y-auto px-6 pb-2"
              intro={
                <>
                  <p aria-hidden className="type-title">
                    {title}
                  </p>
                  <p aria-hidden className="mt-1 text-base leading-[1.5] text-ink-2">
                    {subtitle}
                  </p>
                </>
              }
            />
            <div className="flex shrink-0 justify-end px-6 pb-4 pt-2">
              <Button variant="secondary" size="lg" data-connect-later onClick={onClose}>
                {cx('later')}
              </Button>
            </div>
          </div>
        </div>
      </Dialog>
      {open && manual && (
        <CompatibleEndpoint
          onClose={() => setManual(false)}
          onSaved={() => {
            setManual(false)
            done()
          }}
        />
      )}
    </>
  )
}
