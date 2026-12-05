import './layeredConnect.css'
import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { ArrowLeft, ChevronRight } from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import type { AiCapabilities, AiConnection, AiVendor } from '@/lib/api'
import { prefersReducedMotion } from '@/lib/motion'
import { cn } from '@/lib/utils'
import { useAiStore } from '@/store/aiStore'
import { BrandLogo } from '../BrandLogo'
import { CompatibleEndpoint } from './CompatibleEndpoint'
import { cx } from './copy'
import { MethodList } from './MethodList'
import { chatgptVendorOf, SubscriptionStarterRow, type StarterIcons } from './StarterChoices'
import { VendorKeyForm } from './VendorKeyForm'
import { VendorRow } from './VendorRow'
import { connectionOf, connectionsOf, customConnections, customVendorOf, listedVendors, methodsOf, vendorName } from './vendors'

/**
 * 第一层「有订阅」那一行的一份不可见的副本，只供调用方量排版（新手引导连接区收起时也要知道这一行展开后会不会换行，
 * 免得点「更换」时槽才长高、主按钮跳一下）。只在 ChatGPT 走 SIWC 时给出：SIWC 那一行挂上时没有任何副作用（不请求、不轮询），
 * 命令行登录那一行会挂安装后自动登录的监听，不复制它（没有副本 = 调用方沿用上次量到的值）。
 */
export function LayeredSubscriptionProbe({ icon }: { icon?: ReactNode }) {
  const caps = useAiStore((s) => s.caps)
  const chatgpt = chatgptVendorOf(listedVendors(caps))
  if (!chatgpt || !methodsOf(chatgpt).some((m) => m.kind === 'siwc')) return null
  return (
    <div aria-hidden inert data-connect-layered-probe="" className="pointer-events-none invisible absolute inset-x-0 top-0 h-0 overflow-hidden">
      <ul className="-mx-4 flex flex-col">
        <SubscriptionStarterRow vendor={chatgpt} onConnected={() => {}} icon={icon} label={cx('starter.subscriptionLayered')} />
      </ul>
    </div>
  )
}

/**
 * 第一层此刻有几行（与下面 `LayeredConnect` 第一层的渲染同一套判断）：「有订阅」（能力表里有 ChatGPT）+「填一个 API Key」
 * （有纯 Key 的厂商）+「其他方式」（总在）+ 调用方给的一行（`hasExtra`）。能力表还没到（null）时只算「其他方式」与 extra。
 */
export function layeredRootRows(caps: AiCapabilities | null | undefined, hasExtra: boolean): number {
  const vendors = listedVendors(caps)
  const subscription = chatgptVendorOf(vendors) ? 1 : 0
  const key = vendors.some((v) => methodsOf(v).every((m) => m.kind === 'key')) ? 1 : 0
  return subscription + key + 1 + (hasExtra ? 1 : 0)
}

/** 第一层末尾由调用方给的一行（例如新手引导的高级版）：点进去是它自己的一层，返回行同一套 */
export interface LayeredExtra {
  /** 第一层那一行的文字 */
  label: string
  icon?: ReactNode
  /** 进去之后返回行上的标题 */
  title: string
  render: () => ReactNode
}

type Layer = { kind: 'root' } | { kind: 'keys' } | { kind: 'all' } | { kind: 'vendor'; vendor: AiVendor; from: 'keys' | 'all' } | { kind: 'extra' }
export type LayerKind = Layer['kind']

/**
 * 「连接一个 AI」的分层编排（新手引导左栏用；连接弹窗仍是 `ConnectAiBody` 的默认编排）。行与表单全是连接卡的真组件，这里只管编排：
 * - 第一层：「有订阅」那一行（`SubscriptionStarterRow`，登录就地进行）+「填一个 API Key」「其他方式」两行 + 调用方给的一行（`extra`）；
 * - 第二层：Key 类厂商 / 完整列表。每一行整行可点、行尾「›」，行上没有按钮（`EntryRow`）；完整列表末尾「其他兼容接口…」打开 `CompatibleEndpoint`；
 * - 第三层：只有这一家（`VendorLayer`）——单一 Key 方式就是 Key 表单（输入框 + 唯一一颗「连接」+「去 … 获取」+ 失败提示，`VendorKeyForm`），
 *   多种方式是真连接卡的方式列表（`MethodList`）。
 * 一次只显示一层，层与层整块替换，非第一层顶部同一位置是「← 上一层」（点它或按 Esc 返回）。当前在哪一层经 `onLayerChange` 报给外面
 * （外面据此决定主按钮的轻重）。
 */
export function LayeredConnect({
  onConnected,
  icons,
  rootBack,
  extra,
  onLayerChange,
}: {
  onConnected: (c?: AiConnection) => void
  /** 第一层每一行前面的图标 */
  icons?: StarterIcons & { extra?: ReactNode }
  /** 第一层顶部也要一行「←」（已连接后点「更换」进来：「← 已连接 DeepSeek」，点它取消更换） */
  rootBack?: { label: string; onBack: () => void }
  extra?: LayeredExtra | null
  onLayerChange?: (kind: LayerKind) => void
}) {
  useTranslation('dialogs')
  const caps = useAiStore((s) => s.caps)
  const vendors = listedVendors(caps)
  const chatgpt = chatgptVendorOf(vendors)
  const keyVendors = vendors.filter((v) => methodsOf(v).every((m) => m.kind === 'key'))
  const [layer, setLayer] = useState<Layer>({ kind: 'root' })
  const [manual, setManual] = useState(false)
  // 进入向左滑入，返回向右滑入（约 200ms，减少动态效果时直接换）
  const [dir, setDir] = useState<'in' | 'back'>('in')
  const go = (next: Layer, d: 'in' | 'back') => {
    setDir(d)
    setLayer(next)
  }
  // 第一层的「高级版」一行被收回（许可不可用了）：在它那一层里的退回第一层
  useEffect(() => {
    if (layer.kind === 'extra' && !extra) setLayer({ kind: 'root' })
  }, [layer.kind, extra])
  const report = useRef(onLayerChange)
  report.current = onLayerChange
  useEffect(() => report.current?.(layer.kind), [layer.kind])
  const back = () => {
    if (layer.kind === 'vendor') go({ kind: layer.from }, 'back')
    else if (layer.kind !== 'root') go({ kind: 'root' }, 'back')
    else rootBack?.onBack()
  }
  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key === 'Escape' && (layer.kind !== 'root' || rootBack)) {
      e.stopPropagation()
      back()
    }
  }

  // 切层后的焦点：第三层落在输入框（没有输入框就落在第一颗按钮），第二层与高级版那一层落在「←」；第一层不抢焦点
  const host = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    if (layer.kind === 'root') return
    const el = host.current
    if (!el) return
    const target =
      layer.kind === 'vendor'
        ? (el.querySelector<HTMLElement>('[data-connect-layer-body] input:not([type="hidden"])') ?? el.querySelector<HTMLElement>('[data-connect-layer-body] button'))
        : el.querySelector<HTMLElement>('[data-connect-layer-back]')
    target?.focus({ preventScroll: true })
  }, [layer])

  const title =
    layer.kind === 'keys'
      ? cx('starter.keyShort')
      : layer.kind === 'all'
        ? cx('starter.otherLayered')
        : layer.kind === 'vendor'
          ? vendorName(layer.vendor)
          : layer.kind === 'extra'
            ? (extra?.title ?? '')
            : (rootBack?.label ?? '')
  const key = layer.kind === 'vendor' ? `vendor:${layer.vendor.id}` : layer.kind
  const entry = (v: AiVendor, from: 'keys' | 'all', connected: boolean, id = v.id) => (
    <EntryRow key={id} anchor={id} logo={v.logo} name={vendorName(v)} connected={connected} onOpen={() => go({ kind: 'vendor', vendor: v, from }, 'in')} />
  )
  const readyOf = (v: AiVendor) => connectionsOf(caps, v).some((c) => c.state === 'ready')

  return (
    <div ref={host} data-connect-layered={layer.kind} onKeyDown={onKeyDown} className="flex min-h-0 flex-1 flex-col overflow-hidden">
      <div key={key} className={cn('flex min-h-0 flex-1 flex-col', !prefersReducedMotion() && (dir === 'in' ? 'connect-layer-in' : 'connect-layer-back'))}>
        {(layer.kind !== 'root' || rootBack) && (
          <button
            type="button"
            data-connect-layer-back=""
            onClick={back}
            className="-mx-2 flex h-11 shrink-0 items-center gap-2 self-start rounded-md px-2 text-left text-lg font-medium text-ink outline-none hover:bg-surface-hover focus-visible:focus-ring"
          >
            <ArrowLeft size={ICON_SIZE.md} aria-hidden className="shrink-0" />
            {layer.kind === 'vendor' && <BrandLogo logo={layer.vendor.logo} size={20} />}
            <span className="truncate">{title}</span>
          </button>
        )}
        <LayerScroll>
          {layer.kind === 'root' && (
            <ul data-connect-layer-body="" className="-mx-4 flex flex-col">
              {chatgpt && <SubscriptionStarterRow vendor={chatgpt} onConnected={onConnected} icon={icons?.subscription} label={cx('starter.subscriptionLayered')} />}
              {keyVendors.length > 0 && <LayeredRow anchor="key" icon={icons?.key} label={cx('starter.key')} onOpen={() => go({ kind: 'keys' }, 'in')} />}
              <LayeredRow anchor="other" icon={icons?.other} label={cx('starter.otherLayered')} onOpen={() => go({ kind: 'all' }, 'in')} />
              {extra && <LayeredRow anchor="extra" icon={icons?.extra} label={extra.label} onOpen={() => go({ kind: 'extra' }, 'in')} />}
            </ul>
          )}
          {layer.kind === 'keys' && (
            <ul data-connect-layer-body="" className="flex flex-col">
              {keyVendors.map((v) => entry(v, 'keys', readyOf(v)))}
            </ul>
          )}
          {layer.kind === 'all' && (
            <ul data-connect-layer-body="" className="flex flex-col">
              {vendors.map((v) => entry(v, 'all', readyOf(v)))}
              {/* 用户自填地址的连接：点进去是它自己那一行（状态与按钮和连接卡同一套） */}
              {customConnections(caps).map((c) => entry(customVendorOf(c), 'all', c.state === 'ready', c.id))}
              {/* 「其他兼容接口…」：真连接卡里它打开的是独立的接口表单小窗（`CompatibleEndpoint`），这里同样打开它 */}
              <EntryRow anchor="other" logo={null} name={cx('other')} onOpen={() => setManual(true)} data-connect-other="" />
            </ul>
          )}
          {layer.kind === 'vendor' && (
            <div data-connect-layer-body="" className="flex flex-col pt-1">
              <VendorLayer vendor={layer.vendor} onConnected={onConnected} />
            </div>
          )}
          {layer.kind === 'extra' && extra && <div data-connect-layer-body="">{extra.render()}</div>}
        </LayerScroll>
      </div>
      {manual && (
        <CompatibleEndpoint
          onClose={() => setManual(false)}
          onSaved={() => {
            setManual(false)
            onConnected()
          }}
        />
      )}
    </div>
  )
}

/** 第三层：这一家的连接方式。单一 Key 方式直接是 Key 表单；自填地址的连接是它自己的那一行；其余是真连接卡的方式列表 */
function VendorLayer({ vendor, onConnected }: { vendor: AiVendor; onConnected: (c?: AiConnection) => void }) {
  const caps = useAiStore((s) => s.caps)
  const methods = methodsOf(vendor)
  if (vendor.region === 'custom') {
    const conn = customConnections(caps).find((c) => customVendorOf(c).id === vendor.id) ?? connectionOf(caps, vendor)
    return (
      <ul className="-mx-4 flex flex-col">
        <VendorRow vendor={vendor} connection={conn} onConnected={onConnected} />
      </ul>
    )
  }
  if (methods.length === 1 && methods[0]!.kind === 'key')
    return <VendorKeyForm vendor={vendor} method={methods[0]} connectionId={connectionOf(caps, vendor)?.id} onConnected={onConnected} />
  return <MethodList vendor={vendor} connections={connectionsOf(caps, vendor)} onConnected={onConnected} />
}

/** 第一层里的一行：整行是一颗按钮（图标列 + 名称 + 行尾「›」），点了进下一层 */
function LayeredRow({ anchor, icon, label, onOpen }: { anchor: string; icon?: ReactNode; label: string; onOpen: () => void }) {
  return (
    <li data-connect-starter={anchor} className="flex px-4">
      {/* 悬停底块向左右各外扩 8px（负外边距 + 等量内边距）：图标、文字、「›」与订阅那一行同一列 */}
      <button
        type="button"
        data-connect-layer-open={anchor}
        onClick={onOpen}
        // 第一层的行高与字号由外层给（`--connect-row` / `--connect-row-text`，新手引导按排版档给）；不给时 44px、正文字号
        className="-mx-2 flex min-h-[var(--connect-row,2.75rem)] w-[calc(100%+1rem)] items-center gap-3 rounded-md px-2 text-left outline-none hover:bg-surface-hover focus-visible:focus-ring"
      >
        {icon != null && (
          <span aria-hidden className="flex shrink-0 items-center">
            {icon}
          </span>
        )}
        <span className="min-w-0 flex-1 truncate text-[length:var(--connect-row-text,var(--text-base))] font-medium text-ink">{label}</span>
        <ChevronRight size={ICON_SIZE.sm} aria-hidden className="connect-layer-chevron shrink-0" />
      </button>
    </li>
  )
}

/** 第二层里的一行：厂商标志 + 名称（已连接的带一句「已连接」）+ 行尾「›」；整行可点，行上没有按钮 */
function EntryRow({
  anchor,
  logo,
  name,
  connected = false,
  onOpen,
  ...rest
}: {
  anchor: string
  logo: string | null
  name: string
  connected?: boolean
  onOpen: () => void
  'data-connect-other'?: string
}) {
  return (
    <li data-connect-entry={anchor}>
      <button
        type="button"
        data-connect-entry-open={anchor}
        onClick={onOpen}
        {...rest}
        className="-mx-2 flex min-h-11 w-[calc(100%+1rem)] items-center gap-3 [[data-story-compact]_&]:min-h-9 rounded-md px-2 text-left outline-none hover:bg-surface-hover focus-visible:focus-ring"
      >
        <span aria-hidden className="flex size-6 shrink-0 items-center justify-center">
          {logo ? <BrandLogo logo={logo} size={20} /> : <span className="size-[18px] rounded-xs border border-dashed border-ink-3" />}
        </span>
        <span className="min-w-0 flex-1 truncate text-base font-medium text-ink">{name}</span>
        {connected && <span className="connect-layer-meta shrink-0 text-sm">{cx('connected')}</span>}
        <ChevronRight size={ICON_SIZE.sm} aria-hidden className="connect-layer-chevron shrink-0" />
      </button>
    </li>
  )
}

/** 内容多于这一块的高度时在内部滚动；还能往下滚时底部渐隐（不画粗滚动条） */
function LayerScroll({ children }: { children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null)
  const [more, setMore] = useState(false)
  useEffect(() => {
    const el = ref.current
    if (!el) return
    const check = () => setMore(el.scrollTop + el.clientHeight < el.scrollHeight - 2)
    check()
    // 没有 ResizeObserver 的环境（老内核、jsdom）：只跟滚动
    const ro = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(check)
    ro?.observe(el)
    el.addEventListener('scroll', check, { passive: true })
    return () => {
      ro?.disconnect()
      el.removeEventListener('scroll', check)
    }
  }, [])
  return (
    <div ref={ref} data-connect-layer-scroll="" data-more={more || undefined} className="connect-layer-scroll -mx-4 min-h-0 flex-1 overflow-y-auto overscroll-contain px-4">
      {children}
    </div>
  )
}
