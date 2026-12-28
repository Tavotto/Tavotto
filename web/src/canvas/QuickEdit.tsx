import { sourceOverridesOf, userEdits } from '@/lib/overrideCounts'
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { msg, t as translate } from '@/i18n'
import { engineLabel, groupName } from '@/components/inspector/roles/registry'
import { createPortal } from 'react-dom'
import { Clipboard, ClipboardPaste, Copy, CopyCheck, ExternalLink, Eye, EyeOff, Minus, Plus, RotateCcw, Trash2 } from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import { round4, scaleGroupAbout } from '@/lib/axesLayout'
import { geomTarget, positionOf, sameKindGids } from '@/lib/elementGeom'
import type { EditableField, ManifestElement } from '@/lib/api'
import { LEGEND_ANCHOR_PROP, legendAnchorRange, toLegendAnchor } from '@/lib/legendModel'
import { pagePtLens, PT_DECIMALS } from '@/lib/stylePresets'
import { cn } from '@/lib/utils'
import {
  deleteFigureCopies,
  duplicateFigureElements,
  hideElement,
  restoreElementEdits,
  setLegendPlacement,
  setOverride,
  setOverrides,
  unhideElement,
} from '@/store/actions'
import { useDocumentStore } from '@/store/documentStore'
import { useExactPanelManifest, usePanelDisplayManifest } from '@/store/renderStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import type { PanelObject } from '@/types/document'
import { propLabel } from '@/components/inspector/roles/registry'
import { ObjectContextMenu } from './ObjectContextMenu'
import { useQuickEdit } from './quickEditStore'
import { TextCaseMenu } from '@/components/inspector/TextActions'
import { RichTextField, richViewOf } from '@/components/ui/RichTextField'
import { figureTextCodec } from '@/lib/richEditor'
import { figureMathFamily, mathFontFollow } from '@/lib/figureMathFont'
import { TextSelection } from 'prosemirror-state'
import { hasTextStyleBar, TextStyleBar } from '@/components/inspector/TextStyleBar'
import { QUICK_EDIT_ROWS } from '@/components/inspector/layout'
import { useRichColorHost } from '@/components/inspector/documentColors'
import { ColorFieldContext } from '@/components/ui/colorPalette'
import { Button } from '@/components/ui/Button'
import { MenuButton } from '@/components/ui/Menu'
import { NumberField } from '@/components/ui/Input'
import { LegendPositionPicker } from '@/components/inspector/controls/LegendPositionPicker'
import { effectiveOverride } from '@/lib/effectiveOverride'
import { figurePrimaryValue } from '@/lib/figureFontChoice'
import { BOTTOM_SAFE } from './context-bar/position'
import { trapTab } from '@/lib/focusTrap'
import { canPasteFromMenu, copyFigureElements, pasteObjects, peekClipboardHasObjects } from '@/lib/clipboard'
import { isCopyableText } from '@/lib/figureTextCopy'
import { copyStyleOverrides, isCopyGid, isDuplicableElement } from '@/lib/figureElementCopy'
import { keyOf } from '@/lib/keymap'
import { DURATION, usePresence } from '@/lib/motion'

/**
 * 右键快捷编辑：光标处的小弹层。
 *
 * 两种目标、两种外壳：
 *
 *   图内元素   → 本文件的 dialog-like 弹层：按角色给 3–6 个高频**控件**（文字框、
 *                样式条、缩放、图例位置），所以它是 `role="dialog"`，不是菜单；
 *   画布对象   → `ObjectContextMenu`：真正的上下文菜单（Radix：`role="menu"`、
 *                子菜单、方向键、越界翻转），按对象与选区给动作（Prompt 18）。
 *
 * 所有写入都走既有 actions（setOverride / 对象操作），因此天然进撤销、天然触发
 * 重渲染——这里只是把属性页里最常用的那几项搬到手边，不是第二套数据通道。
 * 开合状态在 `quickEditStore`（两种外壳同一个开关：ContextBar 让位、切工作流
 * 关闭、问题定位关闭都只认它一个）。
 */

const MARGIN = 8

/** 退场保活期间在根上吞掉输入类事件（捕获阶段先于子控件的 onChange / onKeyDown / onClick） */
const swallow = (e: { stopPropagation: () => void; preventDefault: () => void }) => {
  e.stopPropagation()
  e.preventDefault()
}
const SWALLOW = {
  onChangeCapture: swallow,
  onInputCapture: swallow,
  onBeforeInputCapture: swallow,
  onKeyDownCapture: swallow,
  onKeyUpCapture: swallow,
  onPasteCapture: swallow,
  onCutCapture: swallow,
  onClickCapture: swallow,
  onPointerDownCapture: swallow,
}

/** 快捷编辑的文案（workspace:quickEdit.*） */
const qe = (key: string, values?: Record<string, unknown>) =>
  translate(`quickEdit.${key}`, { ns: 'workspace', ...(values ?? {}) })

export function QuickEdit() {
  const target = useQuickEdit((s) => s.target)
  const at = useQuickEdit((s) => s.at)
  const close = useQuickEdit((s) => s.close)

  // 画布一平移/缩放，锚点就失效了，直接关掉比跟随更诚实；窗口失焦同理。
  // 两种外壳共用这两条（Esc / 点外部由各自的外壳负责）
  useEffect(() => {
    if (!target) return
    window.addEventListener('wheel', close, { passive: true })
    window.addEventListener('blur', close)
    return () => {
      window.removeEventListener('wheel', close)
      window.removeEventListener('blur', close)
    }
  }, [target, close])

  // 图内元素的弹层是自己写的条件渲染，没有 Radix 的 Presence：用 usePresence 保活 fast 那一档，
  // 让淡出（menu-out）播完再卸载；打开与别的菜单一样没有入场动画（对象右键菜单是 Radix 菜单，自带退场）。退场期间弹层读的是**最后一个**元素目标
  const elementTarget = target?.kind === 'element' ? target : null
  const [last, setLast] = useState<{ target: ElementTarget; at: { x: number; y: number } } | null>(null)
  if (elementTarget && (last?.target !== elementTarget || last.at !== at)) setLast({ target: elementTarget, at })
  const { mounted, state } = usePresence(elementTarget !== null, DURATION.fast)

  if (target?.kind === 'object') return <ObjectContextMenu id={target.id} at={at} close={close} />
  const shown = elementTarget ?? (mounted ? last?.target : null)
  if (!shown) return null
  return <ElementPopover target={shown} at={elementTarget ? at : (last?.at ?? at)} state={state} close={close} />
}

type ElementTarget = { kind: 'element'; panelId: string; gid: string; focusText?: boolean }

/* -------------------------------------------------------------------------- */
/*  图内元素的弹层外壳                                                          */
/* -------------------------------------------------------------------------- */

function ElementPopover({
  target,
  at,
  state,
  close,
}: {
  target: ElementTarget
  at: { x: number; y: number }
  /** closed = 正在退场（pop-out 播放中）：不再接键盘 / 指针，也不吃点击 */
  state: 'open' | 'closed'
  close: () => void
}) {
  useTranslation('workspace')
  const ref = useRef<HTMLDivElement>(null)
  const [pos, setPos] = useState(at)
  const opener = useRef<HTMLElement | null>(null)

  // 量出实际尺寸再贴边，避免弹层被视口切掉
  useLayoutEffect(() => {
    const el = ref.current
    const w = el?.offsetWidth ?? 200
    const h = el?.offsetHeight ?? 160
    setPos({
      x: Math.max(MARGIN, Math.min(at.x, window.innerWidth - w - MARGIN)),
      y: Math.max(MARGIN, Math.min(at.y, window.innerHeight - BOTTOM_SAFE - h - MARGIN)),
    })
    // 记下打开前的焦点：退场开始时还给它（没有就让焦点落回 body，全局快捷键照常）
    if (!opener.current) {
      const prev = document.activeElement
      if (prev instanceof HTMLElement && prev !== document.body && !el?.contains(prev)) opener.current = prev
    }
    // 双击文字进来的直接聚焦内容框（全选便于整段替换）；
    // 其余情况焦点给容器，Tab 才能走到弹层里的控件
    const box = target.focusText ? el?.querySelector<HTMLElement>('[data-rich-text]') : null
    if (box) {
      box.focus({ preventScroll: true })
      const view = richViewOf(box)
      if (view) view.dispatch(view.state.tr.setSelection(TextSelection.create(view.state.doc, 0, view.state.doc.content.size)))
    } else {
      el?.focus({ preventScroll: true })
    }
  }, [target, at])

  // 退场开始的同一帧：焦点离开保活的子树（还给打开者，没有就失焦回 body），否则 textarea 仍握着焦点，
  // 退场那 90ms 里的键入会继续写 override、吞掉全局快捷键（Codex #1101 P2）
  useLayoutEffect(() => {
    if (state !== 'closed') return
    const root = ref.current
    const active = document.activeElement
    if (!root || !(active instanceof HTMLElement) || !root.contains(active)) return
    const back = opener.current
    if (back?.isConnected) back.focus({ preventScroll: true })
    else active.blur()
  }, [state])

  useEffect(() => {
    if (state === 'closed') return
    // Esc 走捕获阶段：全局快捷键里的 Esc 另有职责（退编辑态），这里要先接住
    const onKey = (e: KeyboardEvent) => {
      // 焦点陷阱（2026-10-07 设计审计 §10.1）：Tab 在弹层里转圈，不掉回画布 / 页面后面那一串控件——
      // 它是一个对话框（role=dialog），Tab 出去了用户就找不回来，Esc 也没人接
      // 文字框的浮动格式条挂在 body 的 portal 里（不被弹层裁掉）：它自己管 Tab / Esc（Esc 先回框），这里不插手
      // 取色面板同理（Radix 管它的 Tab / Esc：Esc 只收面板）
      if ((e.target as Element | null)?.closest?.('[data-rich-pill], [data-popover]')) return
      if (e.key === 'Tab') {
        trapTab(e, ref.current)
        return
      }
      if (e.key !== 'Escape') return
      // 色号框里的 Esc = 放弃这次输入：这里先关弹层的话，失焦会把打了一半的色号提交进去
      if ((e.target as Element | null)?.closest?.('[data-color-hex]')) return
      e.preventDefault()
      e.stopPropagation()
      close()
    }
    const onDown = (e: PointerEvent) => {
      const node = e.target as Element | null
      if (ref.current?.contains(node)) return
      // 下拉菜单（Select）挂在自己的 portal 里，点它不算点在弹层外面，
      // 否则选一次图例位置就会把弹层连同未提交的选择一起关掉
      if (node?.closest?.('[data-radix-popper-content-wrapper], [data-rich-pill]')) return
      close()
    }
    window.addEventListener('keydown', onKey, true)
    window.addEventListener('pointerdown', onDown, true)
    return () => {
      window.removeEventListener('keydown', onKey, true)
      window.removeEventListener('pointerdown', onDown, true)
    }
  }, [close, state])

  return createPortal(
    <div
      ref={ref}
      tabIndex={-1}
      // 含输入控件，按对话框宣告更诚实（纯菜单那份在 ObjectContextMenu）
      role="dialog"
      aria-label={qe('aria')}
      data-quick-popover
      data-state={state}
      aria-hidden={state === 'closed' || undefined}
      // 退场中整棵保活子树 inert（不可聚焦、不收指针 / 键盘），再用捕获层兜底：退场期间任何输入 / 点击都不进子控件
      inert={state === 'closed'}
      {...(state === 'closed' ? SWALLOW : undefined)}
      onContextMenu={(e) => e.preventDefault()}
      style={{ left: pos.x, top: pos.y }}
      className={cn(
        'fixed z-dialog w-[288px] rounded-lg bg-surface p-1',
        // 12px：与菜单项同档（M2）。此前整块 11，而里面的数字框是 12
        'text-sm text-ink shadow-pop data-[state=closed]:pointer-events-none data-[state=closed]:animate-menu-out',
      )}
    >
      <ElementQuick target={target} close={close} />
    </div>,
    document.body,
  )
}

/* -------------------------------------------------------------------------- */
/*  版式基元                                                                   */
/* -------------------------------------------------------------------------- */

/** 组头：与 `ui/Menu` 的 `MenuLabel` / `MenuHeading` 同一个形（11 / 500 / ink-2） */
function Head({ children, slotRef }: { children: ReactNode; slotRef?: (el: HTMLElement | null) => void }) {
  const name = (
    <div className={cn('min-w-0 truncate py-1 text-xs font-medium text-ink-2', !slotRef && 'px-2')} title={String(children)} data-quick-head>
      {children}
    </div>
  )
  if (!slotRef) return name
  // 有文字框时，格式条就排在名字右边（同一行、右缘对齐下面的控件）：两者在同一个 flex 行里，盖不住名字。
  // 行高固定 28：焦点进出文字框、格式条出没时卡片不跳
  return (
    <div className="mb-0.5 mt-1 flex h-7 items-center justify-between gap-1.5 px-1.5">
      {name}
      <div ref={slotRef} className="shrink-0" />
    </div>
  )
}

function Line({
  label,
  hint,
  children,
}: {
  label: string
  hint?: string
  children: ReactNode
}) {
  return (
    /* 行高 28：宪法第十四节「高度只有 28 与 24 两档，24 只给就近入口 / 筛选小片 / 角标」，
       这里是一整块可编辑的字段，不是角标（2026-09-15 打磨 M2） */
    <div className="grid min-h-7 grid-cols-[4rem_minmax(0,1fr)] items-center gap-1.5 px-2 py-0.5" title={hint}>
      {/* 标签列 64（2026-10-07 设计审计 §10.1）：此前 44，英文的 Legend position / Font size 被截成两三个字母 */}
      <span className="truncate text-ink-2" title={label}>
        {label}
      </span>
      <div className="flex min-w-0 flex-1 items-center gap-1">{children}</div>
    </div>
  )
}


const Divider = () => <div className="my-1 h-px bg-border" />

/* -------------------------------------------------------------------------- */
/*  图内元素                                                                   */
/* -------------------------------------------------------------------------- */

function ElementQuick({
  target,
  close,
}: {
  target: { panelId: string; gid: string; focusText?: boolean }
  close: () => void
}) {
  useTranslation('workspace')
  const panel = useDocumentStore((s) =>
    s.doc.objects.find((o) => o.id === target.panelId && o.type === 'panel'),
  ) as PanelObject | undefined
  const manifest = usePanelDisplayManifest(panel)
  const selectedGids = useUiStore((s) => s.selectedGids)
  // 「创建副本」要读锚点、写位置：只认权威（exact）清单（ADR 0017）；正在重渲染时置灰，不拿旧清单算
  const exact = useExactPanelManifest(panel)
  const [barSlot, setBarSlot] = useState<HTMLElement | null>(null)
  const el = manifest?.elements.find((e) => e.gid === target.gid)
  // 从元素树选中的真实组（ADR 0102，`Manifest.groups`）不在元素表里：右键它的组框手柄时目标是组 gid
  // （Codex #833）。组没有自己的样式字段，弹层只说它是谁、给「全部属性」——不把一个不存在的元素当目标关掉
  const group = el ? undefined : manifest?.groups?.find((g) => g.gid === target.gid)

  useEffect(() => {
    if (!panel || (!el && !group)) close()
  }, [panel, el, group, close])
  if (panel && manifest && group) {
    return (
      <div data-quick-target="group">
        <Head>{groupName(group, manifest)}</Head>
        {/* 选区本来就是这个组：只换到属性页，不动选区 */}
        <MenuButton
          icon={ExternalLink}
          onClick={() => {
            useUiStore.getState().setRightTab('properties')
            close()
          }}
        >
          {qe('openInspector')}
        </MenuButton>
      </div>
    )
  }
  if (!panel || !el || !manifest) return null

  // 以 pt 计的量进出都是页面上的值（`pagePtLens`，与属性页、样式面板同一个换算）
  const lens = pagePtLens(panel)
  /** 当前值：用户改过的 override 优先于渲染时的初值 */
  const read = (prop: string, from: ManifestElement = el) => {
    const ov = effectiveOverride(panel.overrides, from.gid, prop)
    const original = from.editable.find((f) => f.prop === prop)?.value
    return lens.toPage(prop, ov ? prop === 'fontfamily' ? figurePrimaryValue(ov.value, original) : ov.value : original)
  }
  const field = (prop: string, from: ManifestElement = el): EditableField | undefined =>
    lens.field(from.editable.find((f) => f.prop === prop))
  const write = (prop: string, value: unknown, immediate = true) =>
    setOverride(panel.id, el.gid, prop, lens.toScript(prop, value), immediate)

  const openInPanel = () => {
    useUiStore.getState().setSelectedGid(el.gid)
    useUiStore.getState().setRightTab('properties')
    close()
  }

  const hidden = read('visible') === false
  // 图内副本（ADR 0207）：没有「隐藏」，只有「删除副本」（摘掉它的全部修改）；「恢复」只清除 `copy_of` 以外的修改
  const isCopy = isCopyGid(el.gid)
  const toggleVisible = () => {
    if (isCopy) deleteFigureCopies(panel.id, [el.gid])
    else if (hidden) unhideElement(panel.id, el.gid)
    else hideElement(panel.id, el.gid, el.label)
    close()
  }
  // 「恢复此元素修改」：与属性页同一个 action、同一条历史标签，一次 commit
  const source = sourceOverridesOf(panel)
  const changed = source ? userEdits(panel.overrides, source) : panel.overrides
  const own = isCopy ? copyStyleOverrides(changed, el.gid) : changed.filter((o) => o.gid === el.gid)
  const resetElement = () => {
    restoreElementEdits(panel.id, el.gid)
    close()
  }
  const picked = () => {
    const sel = useUiStore.getState().selectedGids
    return sel.includes(el.gid) ? sel : [el.gid]
  }

  // 「选中全部同类」（来信 TVM-CKRH）：同一张图里同角色的元素一次选中，属性页随即给出批量表单。
  // 只有它自己、或这一类已经全选着时不摆（同「同步修改」的先例：没有作用的项不出现，不做置灰）
  const sameKind = sameKindGids(manifest.elements, el, panel.lockedGids)
  const canSelectSameKind = sameKind.length >= 2 && !sameKind.every((g) => selectedGids.includes(g))
  const selectSameKind = () => {
    const ui = useUiStore.getState()
    // 混排进来的画布标注（⇧ 点的文字 / 箭头 / 形状）一并放下：选区里有标注时属性页只给混排对齐、不出批量表单，
    // 这一项要的正是那张批量表单（Codex #2150）
    const sel = useSelectionStore.getState()
    const objects = useDocumentStore.getState().doc.objects
    const keep = sel.ids.filter((id) => objects.find((o) => o.id === id)?.type === 'panel')
    if (keep.length !== sel.ids.length) sel.set(keep)
    ui.setSelectedGids(sameKind)
    ui.setRightTab('properties')
    close()
  }

  return (
    <>
      <Head slotRef={field('text') ? setBarSlot : undefined}>
        {field('text') ? engineCategory(el.label) : engineLabel(el.label)}
      </Head>

      {field('text') && (
        <TextContentRow
          barSlot={barSlot}
          read={read}
          mathFamily={figureMathFamily(panel, el, String(read('text') ?? ''))}
          write={(prop, value, immediate) => {
            // 用了样式 / 公式而字体族没改过：同一次编辑里让公式字体跟正文（ADR 0152 PR 5）。
            // 两条 override **一次 commit**：快捷编辑没有聚焦事务，分两次写会是两条历史，
            // 撤销一次只退掉文字、字体族留着（Codex #1496）
            const follow = prop === 'text' ? mathFontFollow(panel, el, String(value)) : null
            if (!follow) return write(prop, value, immediate)
            setOverrides(
              panel.id,
              msg('history.setProp', { prop: propLabel('text') }, 'workspace'),
              [
                { gid: el.gid, prop: 'fontfamily', value: follow },
                { gid: el.gid, prop, value: lens.toScript(prop, value) },
              ],
              immediate,
            )
          }}
          close={close}
        />
      )}
      {hasTextStyleBar(el) && (
        <div className={cn('px-1.5 py-1', QUICK_EDIT_ROWS)}>
          <RichColors>
            <TextStyleBar panel={panel} element={el} />
          </RichColors>
        </div>
      )}
      {isGeometric(el) && <GeomControls panel={panel} el={el} />}
      {el.role === 'legend' && (
        <LegendControls panel={panel} element={el} read={read} field={field} write={write} />
      )}

      <Divider />
      {canSelectSameKind && (
        <MenuButton icon={CopyCheck} onClick={selectSameKind} data-quick-item="select-same-kind">
          {qe('selectSameKind', { count: sameKind.length })}
        </MenuButton>
      )}
      {/* 复制 / 粘贴 / 创建副本（ADR 0207，取代 0163 的「复制为标注」）：⌘C 写的负载同时带着标注和图内副本两种落法，
          同一张图的图内编辑里 ⌘V 得到图内副本、别处得到标注；「粘贴为标注」在图内编辑里想要标注时用。
          「复制」对文字元素可点（曲线 / 色块 / 刻度组置灰，⌘C 时是顶栏胶囊说「还不能复制」）；「创建副本」只对第一期能当副本的文字可点；
          粘贴靠异步读剪贴板，读不了的引擎上不摆（同对象右键菜单，`canPasteFromMenu`），用 ⌘V；已知剪贴板里没有对象时置灰 */}
      <MenuButton
        icon={Clipboard}
        shortcut={keyOf('copy')}
        disabled={!isCopyableText(el)}
        className="disabled:opacity-40"
        data-quick-item="copy"
        onClick={() => {
          void copyFigureElements(panel.id, picked())
          close()
        }}
      >
        {qe('copy')}
      </MenuButton>
      {canPasteFromMenu() && (
        <PasteItem
          item="paste"
          icon={ClipboardPaste}
          shortcut={keyOf('paste')}
          label={qe('paste')}
          onPaste={() => {
            void pasteObjects()
            close()
          }}
        />
      )}
      <MenuButton
        icon={Copy}
        shortcut={keyOf('duplicate')}
        disabled={!exact || !isDuplicableElement(panel, exact, el)}
        className="disabled:opacity-40"
        data-quick-item="duplicate"
        onClick={() => {
          duplicateFigureElements(panel.id, picked())
          close()
        }}
      >
        {qe('duplicate')}
      </MenuButton>
      {canPasteFromMenu() && (
        <PasteItem
          item="paste-as-annotation"
          icon={ClipboardPaste}
          label={qe('pasteAsAnnotation')}
          onPaste={() => {
            void pasteObjects({ asAnnotation: true })
            close()
          }}
        />
      )}
      {(field('visible') || own.length > 0) && <Divider />}
      {own.length > 0 && (
        <MenuButton icon={RotateCcw} onClick={resetElement} data-quick-item="reset-element">
          {translate('element.resetElementCount', { ns: 'inspector', count: own.length })}
        </MenuButton>
      )}
      {field('visible') && (
        <MenuButton
          icon={isCopy ? Trash2 : hidden ? Eye : EyeOff}
          onClick={toggleVisible}
          data-quick-item={isCopy ? 'delete-copy' : undefined}
        >
          {qe(isCopy ? 'deleteCopy' : hidden ? 'unhide' : 'hide')}
        </MenuButton>
      )}
      <MenuButton icon={ExternalLink} onClick={openInPanel} data-quick-item="open-inspector">
        {qe('openInspector')}
      </MenuButton>
    </>
  )
}

/** 里面的颜色字段带可编辑的色号与取色面板，与属性页同一份 */
function RichColors({ children }: { children: ReactNode }) {
  return <ColorFieldContext.Provider value={useRichColorHost()}>{children}</ColorFieldContext.Provider>
}

/** 「粘贴」/「粘贴为标注」：已知剪贴板里没有本工具的对象时置灰（读不出来 = 不知道 = 可点）。 */
function PasteItem({
  item,
  icon,
  shortcut,
  label,
  onPaste,
}: {
  item: string
  icon: typeof ClipboardPaste
  shortcut?: string
  label: string
  onPaste: () => void
}) {
  const [has, setHas] = useState<boolean | null>(null)
  useEffect(() => {
    let live = true
    void peekClipboardHasObjects().then((v) => live && setHas(v))
    return () => {
      live = false
    }
  }, [])
  return (
    <MenuButton
      icon={icon}
      shortcut={shortcut}
      disabled={has === false}
      className="disabled:opacity-40"
      data-quick-item={item}
      onClick={onPaste}
    >
      {label}
    </MenuButton>
  )
}

/**
 * 元素类别名：引擎名 `标题 “Reaction kinetics”` → 「标题」。文字类元素的头部只写类别——引号里的文字
 * 就在下面的文字框里，头部再写一遍是重复（过 `engineLabel` 取当前语言，认不出的原样透出）。
 */
function engineCategory(label: string): string {
  const m = /^(.*?)\s*“.*”$/s.exec(label)
  if (!m) return engineLabel(label)
  return engineLabel(`${m[1]} “”`).replace(/\s*“”$/, '')
}

/**
 * 文字内容：双击图内文字元素的主入口。契约与画布文字/属性页一致：
 * Enter 提交并关闭，⌥/⌘/Ctrl+Enter 换行，Esc 由弹层统一接管。
 */
function TextContentRow({
  barSlot,
  read,
  mathFamily,
  write,
  close,
}: {
  /** 格式条落在标题行里的位置 */
  barSlot: HTMLElement | null
  read: (prop: string) => unknown
  /** 公式块与源码预览按它排（`figureMathFamily`：图上画公式的那张脸） */
  mathFamily: string
  write: (prop: string, value: unknown, immediate?: boolean) => void
  close: () => void
}) {
  const text = String(read('text') ?? '')
  return (
    <div className="px-1.5 py-0.5">
      {/* 与属性页同一份所见即所得文字框（ADR 0152）：粗斜体 / 上下标 / 换行 / 大小写行为一字不差 */}
      <RichTextField
        // 与属性页那格同一个名字：都是 `text` 这条属性的显示名
        aria-label={propLabel('text')}
        maxRows={3}
        value={text}
        codec={figureTextCodec}
        mathFamily={mathFamily}
        sizePx={13}
        onChange={(next) => write('text', next, false)}
        onEnter={() => {
          close()
          return true
        }}
        testId="quick-edit-text"
        barSlot={barSlot}
        extra={<TextCaseMenu text={text} onChange={(next) => write('text', next, true)} />}
      />
    </div>
  )
}

/**
 * 子图与位图：绕中心缩放 + 占宽读数。
 * 位图自己没有几何属性，缩放落到它的宿主子图上（与画布上拖它一致）。
 *
 * 这是一条**几何写路径**（写 position override），所以 manifest 不吃调用方
 * 传下来的显示那份，自己取权威——`positionOf` 在没有 override 时会退回
 * manifest 里的 position 初值，那份要是上一版的，缩放就以别人的占位起算。
 * 权威没就位时整块不出现（issue #131）。
 */
function GeomControls({
  panel,
  el,
}: {
  panel: PanelObject
  el: ManifestElement
}) {
  useTranslation('workspace')
  const manifest = useExactPanelManifest(panel)
  const host = manifest ? geomTarget(manifest, el) : null
  const pos = host ? positionOf(panel, host) : null
  if (!manifest || !host || !pos) return null

  const scale = (k: number) => {
    setOverride(
      panel.id,
      host.gid,
      'position',
      scaleGroupAbout(pos, k).map(round4),
      true,
    )
  }

  return (
    <Line
      label={qe('scale')}
      hint={
        host.gid === el.gid
          ? qe('scaleTip')
          : qe('scaleProxiedTip', { label: engineLabel(host.label) })
      }
    >
      <Button size="icon-sm" aria-label={qe('scaleDown')} onClick={() => scale(0.95)}>
        <Minus size={ICON_SIZE.sm} />
      </Button>
      <Button size="icon-sm" aria-label={qe('scaleUp')} onClick={() => scale(1.05)}>
        <Plus size={ICON_SIZE.sm} />
      </Button>
      <span className="ml-auto shrink-0 text-xs tabular-nums text-ink-3">
        {qe('widthShare', { percent: Math.round(pos[2] * 100) })}
      </span>
    </Line>
  )
}

/** 图例：位置预设（内 / 外两带）+ 字号 */
function LegendControls({
  panel,
  element,
  read,
  field,
  write,
}: {
  panel: PanelObject
  element: ManifestElement
  read: (prop: string) => unknown
  field: (prop: string) => EditableField | undefined
  write: (prop: string, value: unknown, immediate?: boolean) => void
}) {
  const loc = field('loc')
  const size = field('fontsize')
  const cur = String(read('loc') ?? 'best')

  return (
    <>
      {!!loc?.options?.length && (
        <Line label={propLabel('loc')}>
          {/* 与属性页同一个控件（§16：同一概念同一控件）——外侧带也一样，
              少给一半在这里就等于「快捷编辑里图例只能放在图内」 */}
          <LegendPositionPicker
            value={cur}
            options={loc.options}
            onChange={(v) => write('loc', v)}
            ariaLabel={propLabel('loc')}
            anchor={toLegendAnchor(read(LEGEND_ANCHOR_PROP))}
            anchorSupported={!!field(LEGEND_ANCHOR_PROP)}
            anchorRange={legendAnchorRange(element)}
            onPlace={(next) => setLegendPlacement(panel.id, [element], next)}
          />
        </Line>
      )}
      {size && (
        <Line label={propLabel('fontsize')}>
          <NumberField
            className="min-w-0 flex-1"
            value={Number(read('fontsize') ?? 8)}
            step={size.step ?? 0.5}
            min={size.min ?? 1}
            max={size.max ?? 96}
            precision={PT_DECIMALS}
            onChange={(v) => write('fontsize', v, false)}
          />
        </Line>
      )}
    </>
  )
}

/** 有字号又有颜色的元素就按文字对待——比枚举角色名更耐引擎变动 */
const isGeometric = (el: ManifestElement) => !!el.resizable || !!el.geom_gid
