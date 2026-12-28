import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'

import { useChartBindStore } from '@/store/chartBindStore'
import {
  ArrowDownToLine,
  ArrowLeftRight,
  ArrowUpToLine,
  ChevronDown,
  ChevronUp,
  CircleQuestionMark,
  Clipboard,
  ClipboardPaste,
  Copy,
  Crop,
  Eye,
  EyeOff,
  Group,
  Layers,
  Link2,
  Lock,
  LockOpen,
  FigureSolo,
  Minimize2,
  Pencil,
  RefreshCw,
  RotateCcw,
  Shapes,
  PathText,
  Spline,
  SlidersHorizontal,
  Trash2,
  Ungroup,
  ClipMask,
  ReleaseClipMask,
} from '@/components/ui/icons'
import { formatMessage, t as translate } from '@/i18n'
import { emitActivity } from '@/lib/activity'
import { keyOf } from '@/lib/keymap'
import { sourceOverridesOf, userEditCount } from '@/lib/overrideCounts'
import { canPasteFromMenu, copySelectedObjects, pasteObjects } from '@/lib/clipboard'
import {
  ALIGN_BUTTONS,
  DISTRIBUTE_BUTTONS,
  SIZE_BUTTONS,
  type ArrangeButton,
} from '@/components/inspector/arrangeButtons'
import {
  MenuHeading,
  MenuItem,
  MenuRadioGroup,
  MenuRadioItem,
  MenuSeparator,
  MenuSub,
  PointMenu,
} from '@/components/ui/Menu'
import { KIND_SWITCH_ICON } from '@/components/inspector/kindSwitchIcons'
import { useHasSyncSiblings } from '@/components/inspector/SyncOverridesDialog'
import {
  alignModeLabel,
  alignRefLabel,
  alignSelectedTo,
  beginCrop,
  changeZOrder,
  deleteSelected,
  duplicateSelected,
  enterElementEdit,
  fitPanels,
  groupSelected,
  rebuildPanel,
  redrawWithScript,
  resetOverridesConfirmed,
  selectedUnits,
  selectionHasGroupIn,
  setObjectsHidden,
  setObjectsLocked,
  switchObjectKind,
  convertToPath,
  toggleHidden,
  toggleLocked,
  triStateOf,
  ungroupSelected,
  type ZMove,
} from '@/store/actions'
import {
  sharedSwitchKind,
  switchKindLabel,
  switchTargets,
  type SwitchKind,
} from '@/lib/shapeSwitch'
import { useArrangeStore } from '@/store/arrangeStore'
import { useAssetStore } from '@/store/assetStore'
import { openSyncOverrides } from '@/store/syncOverridesStore'
import { useDocumentStore } from '@/store/documentStore'
import { figuresOf } from '@/lib/figuresOf'
import { openFigureAlone } from '@/store/workspace'
import { useProjectReadinessStore } from '@/store/projectReadinessStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import { openArrangeInInspector } from './context-bar/openArrange'
import { canConvertToPath } from '@/lib/convertToPath'
import { PATH_COMMANDS } from '@/store/pathActions'
import { blockedReason, PATHFINDER_COMMANDS } from '@/store/pathfinderActions'
import { canExplodeSvg, explodeSvgPanel } from '@/store/svgImportActions'
import { addPathTextToSelection, pathTextTarget } from '@/store/pathTextActions'
import { canOutlineText, outlineSelectedText } from '@/store/textOutlineActions'
import { canCopyAsSvg, copySelectionAsSvg } from '@/store/svgCopyActions'
import { canMakeClipMask, canReleaseClipMask, makeClipMask, releaseClipMask } from '@/store/groupActions'
import { PATHFINDER_COMMAND_ICONS } from '@/components/pathfinderCommandIcons'
import { loadVecops } from '@/lib/vecops/kernel'
import { PATH_COMMAND_ICONS } from '@/components/pathCommandIcons'
import type { CanvasObject, PanelObject } from '@/types/document'
import { objectLabel, panelRotation } from '@/types/document'
import { isAdoptedPanel } from '@/lib/artifactValidation'
import { needsPngAdmission } from '@/lib/scriptedBitmaps'
import { useCanEditPanel, useChartOpening } from '@/lib/panelEditability'

/**
 * 画布对象的右键菜单（Prompt 18）。
 *
 * **按目标与选区给内容**：单个可编辑面板 / 单个仅排版面板 / 文字 / 箭头与形状 /
 * 两个以上对象，五份清单，顶层只放高频项，层级收进子菜单。每一项**只发意图**——
 * 落地全部走 `store/actions`（与属性页、浮动栏同一个函数、同一条历史标签），
 * 这里不算几何、不判就绪度、不碰 override 数组：
 *
 *   排列 / 成组   alignSelectedTo / groupSelected / ungroupSelected（ADR 0036，T-91）
 *   转为路径      convertToPath（形状 / 箭头 → 自由路径，ADR 0185；判据 `lib/convertToPath`）
 *   重新构建      rebuildPanel（作废热会话 + 按当前 overrides 重画；不进历史）
 *   PNG 原件      和画布角标共用 redrawWithScript（核对后采用，可撤销）
 *   还原为脚本效果  resetOverridesConfirmed（同属性页「重置到脚本原始」；直接执行 + 撤销提示，写回过的才先问一句）
 *   同步修改      openSyncOverrides（打开 `SyncOverridesHost` 那扇窗；有修改且有同脚本兄弟图才摆）
 *   为什么不能编辑 / 连接源脚本   projectReadinessStore.focusPanel（接入中心才是动作面）
 *   锁定 / 隐藏   单个走既有 toggle；多选走批量 action（一条历史）
 *
 * 菜单出现之前 `ObjectView.onContextMenu` 已经保证右键的对象在选区里（不在就换成
 * 它 / 它的组），所以这里「作用范围 = 当前选区」这句话对每一项都成立。
 */

/** 本菜单的文案（workspace:quickEdit.*） */
const qe = (key: string, values?: Record<string, unknown>) =>
  translate(`quickEdit.${key}`, { ns: 'workspace', ...(values ?? {}) })
const ins = (key: string, values?: Record<string, unknown>) =>
  translate(key, { ns: 'inspector', ...(values ?? {}) })
/** 与命令面板同名的命令（剪切蒙版等）：标签就用命令面板那一条 */
const palLabel = (id: string) => translate(`palette.commands.${id}.label`, { ns: 'dialogs' })

/** 菜单形态：Prompt 21 的引导按它挂钩（`data-quick-menu`） */
export type ObjectMenuKind = 'panel' | 'panel-layout-only' | 'text' | 'mark' | 'multi'

const Z_MOVES: readonly { move: ZMove; key: string; shortcut: string; icon: typeof ChevronUp }[] = [
  { move: 'top', key: 'zTop', shortcut: keyOf('zTop'), icon: ArrowUpToLine },
  { move: 'up', key: 'zUp', shortcut: keyOf('zUp'), icon: ChevronUp },
  { move: 'down', key: 'zDown', shortcut: keyOf('zDown'), icon: ChevronDown },
  { move: 'bottom', key: 'zBottom', shortcut: keyOf('zBottom'), icon: ArrowDownToLine },
]

export function ObjectContextMenu({
  id,
  at,
  close,
}: {
  id: string
  at: { x: number; y: number }
  close: () => void
}) {
  const { t } = useTranslation('workspace')
  useTranslation('inspector')
  const objects = useDocumentStore((s) => s.doc.objects)
  const ids = useSelectionStore((s) => s.ids)
  const obj = objects.find((o) => o.id === id)
  const editable = useCanEditPanel(obj?.type === 'panel' ? obj : null)
  // 顺序 = 选择顺序（末位主选），与浮动栏 / OverlaySvg 同一份判据
  const selected = ids
    .map((sid) => objects.find((o) => o.id === sid))
    .filter((o): o is CanvasObject => o != null)
  // 目标没了（撤销 / 删除）就关掉：菜单指着一个不存在的对象比关掉更让人摸不着头脑
  useEffect(() => {
    if (!obj) close()
  }, [obj, close])

  const multi = selected.length >= 2 && selected.some((o) => o.id === id)
  const kind: ObjectMenuKind | null = !obj
    ? null
    : multi
      ? 'multi'
      : obj.type === 'panel'
        ? editable
          ? 'panel'
          : 'panel-layout-only'
        : obj.type === 'text' || obj.type === 'pathText'
          ? 'text'
          : 'mark'
  // 菜单真的打开了（组件挂上 = 用户右键成功落在一个对象上）才发一声本地信号。
  // 挂在早退之前：Hook 顺序不能随 `obj` 变
  useEffect(() => {
    if (kind) emitActivity({ kind: 'menu.opened', menu: kind })
    // 只在挂载那一刻发一次；菜单种类在一次打开里不会变
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  if (!obj || !kind) return null
  /**
   * 同步动作：先做再关。动作抛异常时菜单也必须关掉（卡在屏幕上的菜单比错误本身
   * 更让人摸不着头脑），异常继续往外抛（该进 Console / ErrorBoundary 的还得进）。
   */
  const run = (fn: () => void) => () => {
    try {
      fn()
    } finally {
      close()
    }
  }
  /** 异步动作（要等后端 / 等用户点头的）：先关菜单再做，结果由 action 自己说 */
  const runAsync = (fn: () => Promise<unknown>) => () => {
    close()
    void fn()
  }

  return (
    <PointMenu
      open
      onOpenChange={(open) => {
        if (!open) close()
      }}
      at={at}
      ariaLabel={qe('menuAria')}
      data-quick-menu={kind}
      data-quick-menu-count={selected.length}
    >
      <MenuHeading data-quick-heading>
        {multi
          ? translate('count.selectedObjects', { count: selected.length })
          : objectLabel(obj)}
      </MenuHeading>

      {kind === 'panel' && <EditablePanelItems panel={obj as PanelObject} run={run} runAsync={runAsync} />}
      {kind === 'panel-layout-only' && <LayoutOnlyPanelItems panel={obj as PanelObject} run={run} />}
      {/* 静态 SVG 图拆成可编辑对象（ADR 0189）：判据只有 `canExplodeSvg`，与命令面板同一个 */}
      {!multi && canExplodeSvg(obj) && (
        <MenuItem icon={Spline} data-quick-item="explode-svg" onSelect={runAsync(() => explodeSvgPanel(obj.id))}>
          {translate('palette.commands.explode-svg.label', { ns: 'dialogs' })}
        </MenuItem>
      )}
      {(obj as PanelObject).fileKind === 'svg' && (
        <MenuItem
          icon={Pencil}
          data-quick-item="bind-chart"
          onSelect={run(() =>
            useChartBindStore.getState().openFor(obj as PanelObject),
          )}
        >
          {t('workspace:chartBind.menu')}
        </MenuItem>
      )}
      {kind === 'text' && (
        <MenuItem
          icon={Pencil}
          data-quick-item="edit-text"
          onSelect={run(() => useUiStore.getState().setEditingText(obj.id))}
        >
          {qe('editText')}
        </MenuItem>
      )}
      {/* 文字转轮廓（ADR 0189）：判据 `canOutlineText`（选区里有可转的文字），多选全是文字时也给 */}
      {(kind === 'text' || (multi && selected.every((o) => o.type === 'text' || o.type === 'pathText'))) && canOutlineText() && (
        <MenuItem icon={Spline} shortcut={keyOf('outlineText')} data-quick-item="outline-text" onSelect={runAsync(outlineSelectedText)}>
          {translate('palette.commands.outline-text.label', { ns: 'dialogs' })}
        </MenuItem>
      )}
      {kind === 'multi' && <MultiItems selected={selected} run={run} />}

      {kind === 'mark' && <ChangeKindSub objs={[obj]} run={run} />}
      {kind === 'mark' && <ConvertToPathItem objs={[obj]} run={run} />}
      {/* 路径文字（ADR 0190）：选中一条能放字的路径 / 形状 / 箭头 */}
      {kind === 'mark' && pathTextTarget() && (
        <MenuItem icon={PathText} data-quick-item="add-path-text" onSelect={run(() => void addPathTextToSelection())}>
          {qe('addPathText')}
        </MenuItem>
      )}
      {kind === 'mark' && <PathCommandItems run={run} />}
      {kind === 'mark' && <PathfinderSub run={run} />}

      {kind !== 'multi' && <OpenInspectorItem run={run} />}

      <CommonTail selected={selected} obj={obj} multi={multi} run={run} runAsync={runAsync} />
    </PointMenu>
  )
}

/* -------------------------------------------------------------------------- */
/*  面板                                                                       */
/* -------------------------------------------------------------------------- */

function EditablePanelItems({
  panel,
  run,
  runAsync,
}: {
  panel: PanelObject
  run: (fn: () => void) => () => void
  runAsync: (fn: () => Promise<unknown>) => () => void
}) {
  const rotated = panelRotation(panel) !== 0
  const edits = userEditCount(panel.overrides, sourceOverridesOf(panel))
  const redraw = needsPngAdmission(panel)
  const hasSiblings = useHasSyncSiblings(panel)
  return (
    <>
      <MenuItem icon={Pencil} data-quick-item="edit-elements" onSelect={run(() => enterElementEdit(panel.id))}>
        {qe('editElements')}
      </MenuItem>
      <EditAloneItem panelId={panel.id} run={run} />
      {panel.script && <MenuItem icon={RefreshCw} data-quick-item="rebuild"
        onSelect={runAsync(async () => redraw ? redrawWithScript(panel.id) : rebuildPanel(panel.id))}>
        {redraw ? translate('panelBadge.redraw', { ns: 'workspace' }) : qe('rebuild')}
      </MenuItem>}
      <CropItem panelId={panel.id} rotated={rotated} run={run} />
      <FitItem panelId={panel.id} run={run} />
      {(edits > 0 || isAdoptedPanel(panel)) && (
        <MenuItem
          icon={RotateCcw}
          data-quick-item="reset-overrides"
          onSelect={runAsync(() => resetOverridesConfirmed(panel.id))}
        >
          {qe('resetOverrides')}
        </MenuItem>
      )}
      {/* 同步修改（2026-10-01 设计稿 C5 / C11：原在属性栏「源文件与高级」里）：
          既要有同脚本的兄弟图可去，也要这张图有修改可搬，两个条件缺一就不摆 */}
      {edits > 0 && hasSiblings && (
        <MenuItem
          icon={ArrowLeftRight}
          data-quick-item="sync-overrides"
          onSelect={run(() => openSyncOverrides(panel.id))}
        >
          {ins('sync.menuItem')}
        </MenuItem>
      )}
    </>
  )
}

/**
 * 仅排版面板：解释入口 + 排版动作。
 *
 * 「为什么不能编辑？」与「连接源脚本」都只是**入口**——打开接入中心并滚到这张图，
 * 选择一个字不动、脚本一行不跑、不进裁剪态。试运行 / 手工关联在接入中心里。
 * 两个条件缺一不可（与浮动栏同一判据）：`!script` = 文档记着它此刻没有图内编辑
 * 入口；`capability.status !== 'editable'` = 项目里它确实还没连上。`capability`
 * 缺席 = 这一轮还不知道，**什么都不说**（5b 合同）。
 */
function LayoutOnlyPanelItems({
  panel,
  run,
}: {
  panel: PanelObject
  run: (fn: () => void) => () => void
}) {
  const cap = useAssetStore((s) => s.byId[panel.fileId]?.capability)
  const opening = useChartOpening(panel)
  const explainable = !opening && !panel.script && !!cap && cap.status !== 'editable'
  const connectable = explainable && (cap.can_probe || cap.can_manual_link)
  const focus = run(() => useProjectReadinessStore.getState().focusPanel(panel.fileId, 'quickedit'))
  const rotated = panelRotation(panel) !== 0
  return (
    <>
      {explainable && (
        <MenuItem icon={CircleQuestionMark} data-quick-item="why-not-editable" onSelect={focus}>
          {translate('readiness.whyNotEditable', { ns: 'workspace' })}
        </MenuItem>
      )}
      {connectable && (
        <MenuItem icon={Link2} data-quick-item="connect-source" onSelect={focus}>
          {qe('connectSource')}
        </MenuItem>
      )}
      <EditAloneItem panelId={panel.id} run={run} />
      <CropItem panelId={panel.id} rotated={rotated} run={run} />
      <FitItem panelId={panel.id} run={run} />
    </>
  )
}

/**
 * 「单独编辑这张图」（#3004）：多图排版里把这张图拿到它自己的单图画布去改（`openFigureAlone`）。
 * 只在画布上有两张以上的图时摆——单图编辑里它已经是单独的了（不做置灰）。
 */
function EditAloneItem({ panelId, run }: { panelId: string; run: (fn: () => void) => () => void }) {
  const several = useDocumentStore((s) => figuresOf(s.doc.objects).length >= 2)
  if (!several) return null
  return (
    <MenuItem icon={FigureSolo} data-quick-item="edit-alone" onSelect={run(() => void openFigureAlone(panelId))}>
      {translate('stage.editAloneItem', { ns: 'workspace' })}
    </MenuItem>
  )
}

/** 裁剪：与双击面板同一条规则——旋转过的面板不进裁剪态（裁剪框方向与画布对不上） */
function CropItem({
  panelId,
  rotated,
  run,
}: {
  panelId: string
  rotated: boolean
  run: (fn: () => void) => () => void
}) {
  return (
    <MenuItem
      icon={Crop}
      data-quick-item="crop"
      disabled={rotated}
      reason={rotated ? qe('cropRotatedReason') : undefined}
      onSelect={run(() => beginCrop(panelId))}
    >
      {ins('panel.crop')}
    </MenuItem>
  )
}

function FitItem({ panelId, run }: { panelId: string; run: (fn: () => void) => () => void }) {
  return (
    <MenuItem icon={Minimize2} data-quick-item="fit" onSelect={run(() => fitPanels([panelId]))}>
      {ins('panel.fit')}
    </MenuItem>
  )
}

/** 打开全部属性：选区不动，切到属性页（窄屏下 `setRightTab` 本来就会把抽屉铺开） */
function OpenInspectorItem({ run }: { run: (fn: () => void) => () => void }) {
  return (
    <MenuItem
      icon={SlidersHorizontal}
      data-quick-item="open-inspector"
      onSelect={run(() => useUiStore.getState().setRightTab('properties'))}
    >
      {qe('openInspector')}
    </MenuItem>
  )
}

/* -------------------------------------------------------------------------- */
/*  多选                                                                       */
/* -------------------------------------------------------------------------- */

function MultiItems({
  selected,
  run,
}: {
  selected: CanvasObject[]
  run: (fn: () => void) => () => void
}) {
  const ref = useArrangeStore((s) => s.alignRef)
  const count = selected.length
  const grouped = selectionHasGroupIn(selected)
  // 选区恰好是**一整个组**：再「成组」一次只会换个组 id、多一条历史，没有意义；
  // 含组的混合选区两个动作都给（把它们并成一组 / 把里面的组拆开），不替用户猜
  // 嵌套组（ADR 0191）按当前这一层的单元数：只有一个单元且它是组 = 整个一组
  const units = selectedUnits(selected.map((o) => o.id))
  const wholeGroup = grouped && units.length === 1
  return (
    <>
      <MenuSub label={qe('arrange')} data-quick-item="arrange">
        <MenuHeading data-quick-arrange-ref={ref}>{qe('arrangeRef', { ref: alignRefLabel(ref) })}</MenuHeading>
        <AlignItems buttons={ALIGN_BUTTONS} count={count} run={run} refName={ref} />
        <MenuSeparator />
        <AlignItems buttons={DISTRIBUTE_BUTTONS} count={count} run={run} refName={ref} />
      </MenuSub>
      <AlignItems buttons={SIZE_BUTTONS} count={count} run={run} refName={ref} />
      {!wholeGroup && (
        <MenuItem icon={Group} data-quick-item="group" onSelect={run(groupSelected)}>
          {ins('arrange.group')}
        </MenuItem>
      )}
      {grouped && (
        <MenuItem icon={Ungroup} data-quick-item="ungroup" onSelect={run(ungroupSelected)}>
          {ins('arrange.ungroup')}
        </MenuItem>
      )}
      {canMakeClipMask() && (
        <MenuItem icon={ClipMask} shortcut={keyOf('makeClipMask')} data-quick-item="make-clip-mask" onSelect={run(makeClipMask)}>
          {palLabel('make-clip-mask')}
        </MenuItem>
      )}
      {canReleaseClipMask() && (
        <MenuItem icon={ReleaseClipMask} shortcut={keyOf('releaseClipMask')} data-quick-item="release-clip-mask" onSelect={run(releaseClipMask)}>
          {palLabel('release-clip-mask')}
        </MenuItem>
      )}
      <ChangeKindSub objs={selected} run={run} />
      <ConvertToPathItem objs={selected} run={run} />
      <PathCommandItems run={run} />
      <PathfinderSub run={run} />
      <MenuItem
        icon={SlidersHorizontal}
        data-quick-item="open-arrange"
        onSelect={run(openArrangeInInspector)}
      >
        {qe('openArrange')}
      </MenuItem>
    </>
  )
}

/**
 * 「更改为 ›」：把选中的标注换成同族的另一种类型（矩形 ↔ 椭圆 ↔ …、直线 ↔ 箭头）。
 *
 * **与属性栏那颗类型徽标是同一个动作**——能不能切、能切成什么、切完什么样，
 * 三个问题全部由 `lib/shapeSwitch` 回答（`switchTargets` 返回空数组时整个子菜单
 * 不出现：文字 / 面板不参与，多选跨了族也不给）。这里照 ADR 0037 的规矩只发意图，
 * 不判形状、不算几何。
 *
 * 用 radio 而不是普通菜单项：这一组取值互斥，当前那种带勾——**在菜单里也要看得出
 * 现在是哪一种**，否则用户得先退出菜单去右栏确认。多选取值不一致时一个都不勾。
 */
function ChangeKindSub({
  objs,
  run,
}: {
  objs: CanvasObject[]
  run: (fn: () => void) => () => void
}) {
  const targets = switchTargets(objs)
  if (!targets.length) return null
  const current = sharedSwitchKind(objs)
  const ids = objs.map((o) => o.id)
  return (
    <MenuSub label={qe('changeKind')} icon={Shapes} data-quick-item="change-kind">
      <MenuRadioGroup
        value={current ?? undefined}
        onValueChange={(v) => run(() => switchObjectKind(ids, v as SwitchKind))()}
      >
        {targets.map((k) => (
          <MenuRadioItem
            key={k}
            value={k}
            icon={KIND_SWITCH_ICON[k]}
            data-quick-item={`change-to-${k}`}
          >
            {switchKindLabel(k)}
          </MenuRadioItem>
        ))}
      </MenuRadioGroup>
    </MenuSub>
  )
}

/**
 * 「转为路径」（ADR 0185）：选中的形状 / 箭头换成同 id 的自由路径，画面不动。判据只有
 * `lib/convertToPath.canConvertToPath`（选区里每个都能转才摆），写入只有 `convertToPath`——这里只发意图。
 */
function ConvertToPathItem({
  objs,
  run,
}: {
  objs: CanvasObject[]
  run: (fn: () => void) => () => void
}) {
  if (!objs.length || !objs.every(canConvertToPath)) return null
  const ids = objs.map((o) => o.id)
  return (
    <MenuItem icon={Spline} data-quick-item="convert-to-path" onSelect={run(() => convertToPath(ids))}>
      {qe('convertToPath')}
    </MenuItem>
  )
}

/**
 * 路径编辑的命令（ADR 0185 M1）：编辑锚点；锚点编辑里再有添加 / 删除 / 转换锚点。哪几项出现只看命令表
 * `PATH_COMMANDS` 的 `available()`（与命令面板、快捷键同一份），文案取命令面板那一条，这里只发意图。
 */
function PathCommandItems({ run }: { run: (fn: () => void) => () => void }) {
  const items = PATH_COMMANDS.filter((c) => c.id !== 'pen-tool' && c.available())
  if (!items.length) return null
  return (
    <>
      {items.map((c) => (
        <MenuItem
          key={c.id}
          icon={PATH_COMMAND_ICONS[c.id]}
          data-quick-item={c.id}
          shortcut={c.key ? keyOf(c.key) : undefined}
          onSelect={run(c.run)}
        >
          {translate(`palette.commands.${c.id}.label`, { ns: 'dialogs' })}
        </MenuItem>
      ))}
    </>
  )
}

/**
 * 「路径查找器 ›」（ADR 0185 M2）：合并 / 减去顶层 / 相交 / 排除重叠 / 分割 / 修边、复合路径、偏移路径、轮廓化描边、反转方向。
 * 哪几项出现只看 `PATHFINDER_COMMANDS` 的 `available()`（与属性栏、命令面板、快捷键同一份）；内核加载不了的项
 * `disabled` + 常驻原因。菜单一打开就预取内核。
 */
function PathfinderSub({ run }: { run: (fn: () => void) => () => void }) {
  const items = PATHFINDER_COMMANDS.filter((c) => c.available())
  const needsKernel = items.some((c) => c.kernel)
  useEffect(() => {
    if (needsKernel) void loadVecops()
  }, [needsKernel])
  if (!items.length) return null
  return (
    <MenuSub label={qe('pathfinder')} icon={PATHFINDER_COMMAND_ICONS['pathfinder-unite']} data-quick-item="pathfinder">
      {items.map((c) => {
        const reason = blockedReason(c)
        return (
          <MenuItem
            key={c.id}
            icon={PATHFINDER_COMMAND_ICONS[c.id]}
            data-quick-item={c.id}
            shortcut={c.key ? keyOf(c.key) : undefined}
            disabled={!!reason}
            reason={reason ? formatMessage(reason) : undefined}
            onSelect={run(c.run)}
          >
            {translate(`palette.commands.${c.id}.label`, { ns: 'dialogs' })}
          </MenuItem>
        )
      })}
    </MenuSub>
  )
}

/**
 * 一组排列项：按钮表（图标 / 顺序 / 最少对象数）与浮动栏、属性页同一份。
 * 不够数的项 `disabled` + 常驻原因（分布要三个）；点了不动。
 */
function AlignItems({
  buttons,
  count,
  refName,
  run,
}: {
  buttons: readonly ArrangeButton[]
  count: number
  refName: 'selection' | 'page' | 'primary'
  run: (fn: () => void) => () => void
}) {
  return (
    <>
      {buttons.map(({ mode, icon, min }) => {
        const blocked = count < min
        return (
          <MenuItem
            key={mode}
            icon={icon}
            data-quick-item={`align-${mode}`}
            data-align-mode={mode}
            disabled={blocked}
            reason={blocked ? qe('needObjects', { count: min }) : undefined}
            onSelect={run(() => alignSelectedTo(mode, refName))}
          >
            {alignModeLabel(mode)}
          </MenuItem>
        )
      })}
    </>
  )
}

/* -------------------------------------------------------------------------- */
/*  公共尾巴：创建副本 / 锁定 / 隐藏 / 层级 / 删除                                */
/* -------------------------------------------------------------------------- */

function CommonTail({
  selected,
  obj,
  multi,
  run,
  runAsync,
}: {
  selected: CanvasObject[]
  obj: CanvasObject
  multi: boolean
  run: (fn: () => void) => () => void
  runAsync: (fn: () => Promise<unknown>) => () => void
}) {
  const ids = selected.map((o) => o.id)
  const count = selected.length
  const locked = triStateOf(selected, (o) => !!o.locked)
  return (
    <>
      {/* 剪贴板组（2026-10-07 设计审计 §10.1）：复制 / 粘贴 / 创建副本挨在一起。复制与粘贴调的是属性页按钮那一对
          （`copySelectedObjects` / `pasteObjects`）；⌘C / ⌘V 的主路径仍是原生剪贴板事件（`handleCopyEvent` /
          `handlePasteEvent`），这里只是同一件事的菜单入口。粘贴靠异步 `readText`，WebKit 不给非编辑区读、
          Firefox 默认没有——那里不提供这一项（`canPasteFromMenu`，Codex #833），用 ⌘V。快速编辑里粘贴 / 创建副本都不摆 */}
      <MenuSeparator />
      <MenuItem
        icon={Clipboard}
        data-quick-item="copy"
        shortcut={keyOf('copy')}
        onSelect={runAsync(copySelectedObjects)}
      >
        {qe('copy')}
      </MenuItem>
      {/* 复制为 SVG（ADR 0189）：判据 `canCopyAsSvg`（没有图），与命令面板同一个 */}
      {canCopyAsSvg() && (
        <MenuItem icon={Clipboard} data-quick-item="copy-as-svg" onSelect={runAsync(copySelectionAsSvg)}>
          {translate('palette.commands.copy-as-svg.label', { ns: 'dialogs' })}
        </MenuItem>
      )}
      {canPasteFromMenu() && (
        <MenuItem
          icon={ClipboardPaste}
          data-quick-item="paste"
          shortcut={keyOf('paste')}
          onSelect={runAsync(pasteObjects)}
        >
          {qe('paste')}
        </MenuItem>
      )}
      <MenuItem icon={Copy} data-quick-item="duplicate" shortcut={keyOf('duplicate')} onSelect={run(duplicateSelected)}>
        {qe('duplicate')}
      </MenuItem>
      <MenuSeparator />
      {!multi ? (
        <MenuItem
          icon={obj.locked ? LockOpen : Lock}
          data-quick-item={obj.locked ? 'unlock' : 'lock'}
          onSelect={run(() => toggleLocked(obj.id))}
        >
          {qe(obj.locked ? 'unlock' : 'lock')}
        </MenuItem>
      ) : (
        <>
          {locked !== 'all' && (
            <MenuItem
              icon={Lock}
              data-quick-item="lock"
              onSelect={run(() => setObjectsLocked(ids, true))}
            >
              {qe(locked === 'mixed' ? 'lockAll' : 'lockCount', { count })}
            </MenuItem>
          )}
          {locked !== 'none' && (
            <MenuItem
              icon={LockOpen}
              data-quick-item="unlock"
              onSelect={run(() => setObjectsLocked(ids, false))}
            >
              {qe(locked === 'mixed' ? 'unlockAll' : 'unlockCount', { count })}
            </MenuItem>
          )}
        </>
      )}
      {!multi ? (
        <MenuItem
          icon={obj.hidden ? Eye : EyeOff}
          data-quick-item={obj.hidden ? 'show' : 'hide'}
          onSelect={run(() => toggleHidden(obj.id))}
        >
          {qe(obj.hidden ? 'show' : 'hideObject')}
        </MenuItem>
      ) : (
        <MenuItem icon={EyeOff} data-quick-item="hide" onSelect={run(() => setObjectsHidden(ids, true))}>
          {qe('hideCount', { count })}
        </MenuItem>
      )}
      <MenuSub label={qe('zOrder')} icon={Layers} data-quick-item="z-order">
        {Z_MOVES.map(({ move, key, shortcut, icon }) => (
          <MenuItem
            key={move}
            icon={icon}
            data-quick-item={`z-${move}`}
            shortcut={shortcut}
            onSelect={run(() => changeZOrder(move))}
          >
            {qe(key)}
          </MenuItem>
        ))}
      </MenuSub>
      <MenuSeparator />
      <MenuItem icon={Trash2} danger data-quick-item="delete" shortcut={keyOf('delete')} onSelect={run(deleteSelected)}>
        {multi ? qe('deleteCount', { count }) : translate('actions.delete')}
      </MenuItem>
    </>
  )
}
