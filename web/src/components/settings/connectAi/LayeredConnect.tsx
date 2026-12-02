import './layeredConnect.css'
import { useEffect, useLayoutEffect, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { ArrowLeft, ChevronRight } from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import type { AiConnection, AiVendor } from '@/lib/api'
import { prefersReducedMotion } from '@/lib/motion'
import { cn } from '@/lib/utils'
import { useAiStore } from '@/store/aiStore'
import { Button } from '../../ui/Button'
import { BrandLogo } from '../BrandLogo'
import { CompatibleEndpoint } from './CompatibleEndpoint'
import { cx } from './copy'
import { MethodList } from './MethodList'
import { chatgptVendorOf, SubscriptionStarterRow, type StarterIcons } from './StarterChoices'
import { VendorRow } from './VendorRow'
import { connectionOf, connectionsOf, customConnections, customVendorOf, listedVendors, methodsOf, vendorName } from './vendors'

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

/**
 * 「连接一个 AI」的分层编排（新手引导左栏用；连接弹窗仍是 `ConnectAiBody` 的默认编排）。行与表单全是连接卡的真组件：
 * 第一层是「有订阅」那一行（`SubscriptionStarterRow`，登录就地进行）+「填一个 API Key」「其他方式」两行（整行可点、行尾「›」）
 * + 调用方给的一行（`extra`）；第二层是 Key 类厂商 / 完整列表（`VendorRow`，Key 表单就地展开），完整列表末尾「其他兼容接口…」
 * 打开 `CompatibleEndpoint`；一家有多种方式时进第三层（`MethodList`）。一次只显示一层，层与层整块替换，
 * 非第一层顶部同一位置是「← 上一层」（点它或按 Esc 返回）。
 */
export function LayeredConnect({
  onConnected,
  icons,
  rootBack,
  extra,
}: {
  onConnected: (c?: AiConnection) => void
  /** 第一层每一行前面的图标 */
  icons?: StarterIcons & { extra?: ReactNode }
  /** 第一层顶部也要一行「←」（已连接后点「更换」进来：「← 已连接 DeepSeek」，点它取消更换） */
  rootBack?: { label: string; onBack: () => void }
  extra?: LayeredExtra | null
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

  // 切层后的焦点落在「←」上（第一层不抢焦点）
  const host = useRef<HTMLDivElement>(null)
  useLayoutEffect(() => {
    if (layer.kind === 'root') return
    host.current?.querySelector<HTMLElement>('[data-connect-layer-back]')?.focus({ preventScroll: true })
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
  const toVendor = (from: 'keys' | 'all') => (v: AiVendor) => go({ kind: 'vendor', vendor: v, from }, 'in')
  const row = (v: AiVendor, from: 'keys' | 'all') => (
    <VendorRow key={v.id} vendor={v} connection={connectionOf(caps, v)} connections={connectionsOf(caps, v)} onConnected={onConnected} onChooseMethods={toVendor(from)} />
  )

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
              {chatgpt && <SubscriptionStarterRow vendor={chatgpt} onConnected={onConnected} icon={icons?.subscription} />}
              {keyVendors.length > 0 && <LayeredRow anchor="key" icon={icons?.key} label={cx('starter.key')} onOpen={() => go({ kind: 'keys' }, 'in')} />}
              <LayeredRow anchor="other" icon={icons?.other} label={cx('starter.otherLayered')} onOpen={() => go({ kind: 'all' }, 'in')} />
              {extra && <LayeredRow anchor="extra" icon={icons?.extra} label={extra.label} onOpen={() => go({ kind: 'extra' }, 'in')} />}
            </ul>
          )}
          {layer.kind === 'keys' && (
            <ul data-connect-layer-body="" className="-mx-4 flex flex-col">
              {keyVendors.map((v) => row(v, 'keys'))}
            </ul>
          )}
          {layer.kind === 'all' && (
            <div data-connect-layer-body="" className="flex flex-col">
              <ul className="-mx-4 flex flex-col">
                {vendors.map((v) => row(v, 'all'))}
                {/* 用户自填地址的连接：状态与按钮和厂商行同一套 */}
                {customConnections(caps).map((c) => (
                  <VendorRow key={c.id} vendor={customVendorOf(c)} connection={c} onConnected={onConnected} onChooseMethods={toVendor('all')} />
                ))}
              </ul>
              <div>
                <Button variant="ghost" size="sm" data-connect-other onClick={() => setManual(true)}>
                  {cx('other')}
                </Button>
              </div>
            </div>
          )}
          {layer.kind === 'vendor' && (
            <div data-connect-layer-body="" className="pt-1">
              <MethodList vendor={layer.vendor} connections={connectionsOf(caps, layer.vendor)} onConnected={onConnected} />
            </div>
          )}
          {layer.kind === 'extra' && extra && <div data-connect-layer-body="">{extra.render()}</div>}
          {/* 外发说明（ADR 0223 §4.3，维护者批准原文，两句逐字不改）：与连接弹窗一样每一层都有，跟在这一层的列表后面滚动——
              第一层就能直接发起订阅登录。高级版那一层（`extra`）没有：那一层的动作是把激活码发给许可服务，不向任何模型外发 */}
          {layer.kind !== 'extra' && (
            <div data-connect-outbound="" className="mt-3 space-y-1.5 border-t border-border pt-3 pb-2 text-xs leading-[1.6] text-ink-3">
              <p>{cx('outbound.reference')}</p>
              <p>{cx('outbound.drawing')}</p>
            </div>
          )}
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

/** 第一层里的一行：整行是一颗按钮（图标列 + 名称 + 行尾「›」），点了进下一层 */
function LayeredRow({ anchor, icon, label, onOpen }: { anchor: string; icon?: ReactNode; label: string; onOpen: () => void }) {
  return (
    <li data-connect-starter={anchor} className="flex px-4">
      {/* 悬停底块向左右各外扩 8px（负外边距 + 等量内边距）：图标、文字、「›」与订阅那一行同一列 */}
      <button
        type="button"
        data-connect-layer-open={anchor}
        onClick={onOpen}
        className="-mx-2 flex min-h-11 w-[calc(100%+1rem)] items-center gap-3 rounded-md px-2 text-left outline-none hover:bg-surface-hover focus-visible:focus-ring"
      >
        {icon != null && (
          <span aria-hidden className="flex shrink-0 items-center">
            {icon}
          </span>
        )}
        <span className="min-w-0 flex-1 truncate text-base font-medium text-ink">{label}</span>
        <ChevronRight size={ICON_SIZE.sm} aria-hidden className="shrink-0 text-ink-3" />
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
