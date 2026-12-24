import { useState, type ComponentType, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import {
  Copy,
  Ellipsis,
  Eye,
  EyeOff,
  Image as ImageIcon,
  Layers,
  Lock,
  LockOpen,
  MoveUpRight,
  PathText,
  Replace,
  Spline,
  Square,
  Trash2,
  Type as TypeIcon,
} from '@/components/ui/icons'
import { ICON_SIZE, IconSlot } from '@/components/ui/Icon'
import { msg, t as translate } from '@/i18n'
import { listJoin } from '@/i18n/format'
import { isCopyGid } from '@/lib/figureElementCopy'
import { overrideCounts } from '@/lib/overrideCounts'
import { switchKindOf, switchTargets } from '@/lib/shapeSwitch'
import { cn, MOD } from '@/lib/utils'
import { deleteSelected, duplicateSelected, hideElement, selectedUnits, updateObjects } from '@/store/actions'
import { gidOfKey, groupNameOf, isGroupKey } from '@/lib/groupTree'
import { useDocumentStore } from '@/store/documentStore'
import { usePanelDisplayManifest } from '@/store/renderStore'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import { objectLabel, type CanvasObject, type PanelObject } from '@/types/document'
import { Button } from '../ui/Button'
import { Menu, MenuItem, MenuSeparator } from '../ui/Menu'
import { Tip } from '../ui/Tooltip'
import { displayLabel, identityCrumbs, untruncatedLabel } from './identityCrumbs'
import { KIND_SWITCH_ICON } from './kindSwitchIcons'
import { KindBadge, ObjectKindSwitch } from './ObjectKindSwitch'
import { ReplaceAssetDialog } from './PanelSection'
import { RestoreMenu } from './RestoreMenu'
import { ancestorsOf, containerGid, groupByGid, structuralParent } from './roles/hierarchy'
import { groupName, roleName } from './roles/registry'
import { roleIcon } from './roles/roleIcons'

const TYPE_ICON = {
  panel: ImageIcon,
  text: TypeIcon,
  arrow: MoveUpRight,
  shape: Square,
  path: Spline,
  pathText: PathText,
} as const

/**
 * 唯一的上下文头：现在改的是谁、它处于什么状态、对它还能做什么。
 *
 * 两行骨架（2026-10-07 设计审计 §9.2 P1）：上面 24px 一行是路径（对象类型）+ 状态 chip，
 * 下面 32px 一行是角色图标 + 名字 + ⋯。2026-11-03 起祖先面包屑撤掉：选了元素 / 组时路径行不渲染（不占高度），
 * 「n 项已修改」恢复菜单挪到名字行右侧；路径行只在没选元素（类型小字）与画布对象（类型 / 锁定 / 隐藏）时出现。
 * 两种对象（画布对象 / 图内元素）**同一副右侧簇**：状态 chip（已修改 / 已锁定 / 已隐藏；问题的入口只在左栏「问题」）在路径行右端，
 * 命令收进名字行右端的 ⋯。头部下面不再画分隔线——一屏的发丝线只留节与节之间那一条。
 *
 * 图内编辑态的头上**没有退出按钮**：返回排版的唯一入口是画布上方上下文栏的
 * 「返回画布 Esc」（`WorkspaceContextBar`，它还顺手选中该面板）。
 */
export function IdentityHeader({ objs = [], panel }: { objs?: CanvasObject[]; panel?: PanelObject }) {
  return panel ? <ElementIdentity panel={panel} /> : <ObjectIdentity objs={objs} />
}

/** 两行骨架：路径行 24（左路径、右状态 chip）+ 名字行 32（图标、名字、⋯） */
function IdentityFrame({
  path,
  chips,
  icon,
  name,
  menu,
}: {
  path: ReactNode
  chips: ReactNode
  icon: ReactNode
  name: ReactNode
  menu: ReactNode
}) {
  return (
    // 没有路径行时名字离页签近了：顶上多留 4px（agy）
    <header data-identity className={cn('mx-3 mb-1 flex shrink-0 flex-col', path || chips ? 'pt-2' : 'pt-3')}>
      {/* 路径行：p 是稳定结构（用例按 `header p` 找面包屑），一行 24 高 */}
      {(path || chips) && (
        <p data-identity-path className="flex h-6 min-w-0 items-center gap-1.5 type-caption">
          <span className="flex min-w-0 flex-1 items-center gap-1">{path}</span>
          {chips}
        </p>
      )}
      {/* 角色图标：无框 16px，坐在名字**第一行**的中线上（槽高 32 = 名字单行时的行高；名字折两行时第一行仍在 16 处，
          名字块上下各留 4px 保证这一点）——手帐线稿 2026-10-28，原来是 28px 灰底座 */}
      <div className="flex min-h-8 items-start gap-2">
        <IconSlot data-identity-icon className="h-8 w-4 text-ink-3">
          {icon}
        </IconSlot>
        <div className="flex min-w-0 flex-1 items-center gap-1.5 py-1">{name}</div>
        <span className="flex h-8 shrink-0 items-center">{menu}</span>
      </div>
    </header>
  )
}

/** 名字：type-heading，放不下折两行，完整值在 title 里 */
function NameHeading({ children, title }: { children: string; title?: string }) {
  return (
    <h2 title={title ?? children} className="type-heading line-clamp-2 min-w-0 break-words">
      {children}
    </h2>
  )
}

/** ⋯：两种对象同一颗 */
function MoreMenu({ label, children }: { label: string; children: ReactNode }) {
  return (
    <Menu
      width={172}
      align="end"
      trigger={
        <Button size="icon-sm" data-identity-more className="shrink-0 text-ink-2" aria-label={label}>
          <Ellipsis size={ICON_SIZE.md} />
        </Button>
      }
    >
      {children}
    </Menu>
  )
}

/**
 * 状态 chip：小胶囊，点它就是撤销这个状态（已锁定 → 解锁、已隐藏 → 显示）。
 * 状态与它的反操作是同一个东西——不另起一颗钮。
 */
function StateChip({
  icon: Icon,
  label,
  action,
  onClick,
  ...data
}: {
  icon: ComponentType<{ size?: number; className?: string }>
  label: string
  action: string
  onClick: () => void
} & { [K: `data-${string}`]: string | boolean | undefined }) {
  return (
    <Tip label={action} side="bottom">
      <button
        type="button"
        {...data}
        aria-label={`${label} · ${action}`}
        onClick={onClick}
        className="flex h-5 shrink-0 items-center gap-1 rounded-full bg-surface-hover px-1.5 text-xs text-ink-2 outline-none transition-colors hover:bg-surface-active hover:text-ink focus-visible:focus-ring"
      >
        <Icon size={ICON_SIZE.sm} />
        {label}
      </button>
    </Tip>
  )
}

function ElementIdentity({ panel }: { panel: PanelObject }) {
  const { t } = useTranslation('inspector')
  const selectedGids = useUiStore((s) => s.selectedGids)
  const selIds = useSelectionStore((s) => s.ids)
  const manifest = usePanelDisplayManifest(panel)

  const gid = selectedGids.at(-1)
  // 在树里点「整张图」与什么都没选是同一个对象：头部只有一种写法（「整张图」徽标 +
  // 图名），不因为选中方式不同而换一副面孔（2026-09-13 审计 B54 / B56 的连续性）
  const picked = gid ? manifest?.elements.find((e) => e.gid === gid) : undefined
  // 选了几个就写「已选 n 个元素」：标题写最后点的那一个，会让人以为只改它
  const annotations = useDocumentStore((s) => s.doc.objects)
    .filter((o) => selIds.includes(o.id) && o.type !== 'panel').length
  const multi = selectedGids.length > 0 && selectedGids.length + annotations > 1
  const el = multi || picked?.gid === 'figure' ? undefined : picked
  // 选中的是一个真实的组（`Manifest.groups`）：它不是元素，头部按组写
  const selGroup = !multi && gid && manifest ? groupByGid(manifest, gid) : undefined
  // gid 形如 axes_1.images_0：中段就是宿主子图，拼出「面板 / 子图 / 元素」
  const axesGid = gid?.includes('.') ? gid.split('.')[0] : undefined
  const axes0 = axesGid ? manifest?.elements.find((e) => e.gid === axesGid) : undefined
  // 真实祖先链（显式父级优先，`roles/hierarchy.structuralParent`）：组进面包屑；
  // 色条轴是色条的承载轴、属性页本来就把它换成色条，面包屑里不再单列这一级——
  // 单宿主色条的上一级是宿主子图，共享色条的上一级是组
  const chain = gid && manifest ? ancestorsOf(structuralParent(manifest), gid) : []
  const ancGroup = chain.map((g) => groupByGid(manifest, g)).find((g) => !!g)
  const axes = axes0?.is_colorbar
    ? manifest?.elements.find((e) => e.gid === axes0.parent_gid && (e.role === 'axes' || e.role === 'axes3d'))
    : axes0
  // 子图与元素之间那一级（图例 / X 轴刻度 / 柱形系列）：归属进面包屑
  const has = (g: string) => !!manifest?.elements.some((e) => e.gid === g)
  const containerOf = gid
    ? containerGid(gid, has, (g) => {
        const r = manifest?.elements.find((e) => e.gid === g)?.role
        return r === 'axes' || r === 'axes3d'
      })
    : null
  const container = containerOf ? manifest?.elements.find((e) => e.gid === containerOf) : undefined
  // 文字元素的 `text`、系列的 `label`：都是「名字里被引擎截断的那段用户文字」的全文
  const text = el?.editable.find((f) => f.prop === 'text' || f.prop === 'label')?.value
  const crumbs = identityCrumbs(
    panel.name ?? panel.fileId,
    axes && axes.gid !== gid ? axes.label : undefined,
    // 标题显示可读文本：mathtext 源码只在下面的「名称」框里（审计 B48）
    el
      ? displayLabel(untruncatedLabel(el.label, typeof text === 'string' ? text : undefined))
      : selGroup && manifest
        ? groupName(selGroup, manifest)
        : undefined,
    selectedGids.length,
    container?.label,
    ancGroup && manifest ? groupName(ancGroup, manifest) : undefined,
  )
  const hideable = el && el.gid !== 'figure' && el.editable.some((f) => f.prop === 'visible')
  // 来源状态：选中元素时报它自己被改了几项，没选（整张图）时报面板总数。组没有自己的属性、
  // 也没有「恢复这个组」——恢复菜单在组页上不出现
  const modified = selGroup || multi
    ? 0
    : el
      ? overrideCounts(panel.overrides, el.gid).element
      : overrideCounts(panel.overrides, null).figure
  const RoleIcon = multi ? Layers : roleIcon(el?.role ?? (selGroup ? 'group' : 'figure'))
  // 混选了画布标注：数的是「对象」（元素 + 标注）
  const name = multi && annotations > 0
    ? translate('count.selectedObjects', { count: selectedGids.length + annotations })
    : crumbs.at(-1) ?? t('elementFallback')

  return (
    <IdentityFrame
      path={
        // 类型词只有一种写法（2026-10-16 UI 2.0 §07）：名字上方路径行里的灰色小字——面板写「图」、
        // 整张图写「整张图」，不再是名字前一枚灰底胶囊。
        // 祖先面包屑 2026-11-03 由维护者撤掉（原 2026-09-14 审计 A4 的「每一级可点」）：往上一级
        // 的导航由左侧图内元素树承担；选了元素 / 组时这一行不出现，整行不占高度
        !el && !selGroup && !multi ? <KindBadge>{roleName('figure')}</KindBadge> : null
      }
      // 「n 项已修改」恢复菜单挪到名字那一行（标题右侧、⋯ 左侧），见 name
      chips={null}
      icon={<RoleIcon size={ICON_SIZE.md} aria-hidden />}
      name={
        <>
          {/* 没选元素时标题是面板名；「整张图」这一层写在上面的路径行里（审计 T01 → 2026-10-16 统一类型词） */}
          <NameHeading>{name}</NameHeading>
          {/* 「n 项已修改」徽标本身就是恢复菜单（恢复此元素 / 恢复整张图）；没有修改时它自己不渲染 */}
          <span className="ml-auto shrink-0">
            <RestoreMenu panel={panel} gid={el?.gid} count={modified} />
          </span>
        </>
      }
      menu={
        hideable && el ? (
          <MoreMenu label={t('objectActions')}>
            <MenuItem
              icon={EyeOff}
              data-hide-element
              onSelect={() => {
                hideElement(panel.id, el.gid, el.label)
                useUiStore.getState().setSelectedGid(null)
              }}
            >
              {t(isCopyGid(el.gid) ? 'deleteCopy' : 'hideElement')}
            </MenuItem>
          </MoreMenu>
        ) : (
          // 没有命令也留着位置：两种对象的名字行同宽，切换选择时名字不左右跳
          <span aria-hidden className="h-7 w-7 shrink-0" />
        )
      }
    />
  )
}

function ObjectIdentity({ objs }: { objs: CanvasObject[] }) {
  const { t } = useTranslation('inspector')
  const one = objs.length === 1 ? objs[0] : null
  const kinds = [...new Set(objs.map((o) => o.type))]
  // 标注的图标按**它自己那一种**画（与 MarkerPicker 同一条纪律——形状是事实）；
  // 多选是一摞（Layers），不再借「复制」的图标
  const oneKind = one ? switchKindOf(one) : null
  const Icon = one
    ? oneKind
      ? KIND_SWITCH_ICON[oneKind]
      : TYPE_ICON[one.type]
    : kinds.length === 1
      ? TYPE_ICON[kinds[0]]
      : Layers
  /**
   * 标题 = **用户内容**。没起过名字的标注，`objectLabel` 的兜底正是类型名，
   * 而类型徽标已经在说它了——两格并排写着同一个词看起来像个 bug。这一格没有新话要说时
   * 类型直接当大标题，路径行只剩状态 chip（行高照旧，不跳）。
   */
  // 选区恰好是一整个组（与变换面板同一判据）：标题写组名，没起名就写「组 · N 个对象」
  const allObjects = useDocumentStore((s) => s.doc.objects)
  const units = objs.length > 1 ? selectedUnits(objs.map((o) => o.id)) : []
  const groupTitle =
    units.length === 1 && isGroupKey(units[0])
      ? groupNameOf(allObjects, gidOfKey(units[0])) ||
        translate('layerTree.groupLabel', { ns: 'workspace', count: objs.length })
      : null
  const title = one
    ? oneKind && !one.name
      ? null
      : objectLabel(one)
    : groupTitle ?? translate('count.selectedObjects', { count: objs.length })
  const locked = objs.length > 0 && objs.every((o) => o.locked)
  const hidden = objs.length > 0 && objs.every((o) => o.hidden)
  const ids = objs.map((o) => o.id)
  // 「换一张图」是动作不是设置：单选一张面板时放进 ⋯ 菜单，选完弹出原来的素材选择对话框
  const [replacing, setReplacing] = useState(false)
  const replaceTarget = one?.type === 'panel' ? one : null
  const setLocked = (v: boolean) =>
    updateObjects(ids, msg(v ? 'history.lockObject' : 'history.unlockObject', undefined, 'workspace'), (o) => {
      o.locked = v
    })
  const setHidden = (v: boolean) =>
    updateObjects(ids, msg(v ? 'history.hideObject' : 'history.showObject', undefined, 'workspace'), (o) => {
      o.hidden = v
    })

  return (
    <>
    <IdentityFrame
      path={
        // 类型行只在有话可说时占一行：能切换类型（它是切换入口）或多选（写摘要）。单选一张图 / 一段文字时
        // 名字左边的图标已经在说类型，上面再写一个「图」是空占一行（2026-12-17 维护者：浪费一行）
        title != null && (!one || switchTargets(objs).length > 0) && (
          <>
            <ObjectKindSwitch objs={objs} />
            {!one && <span className="min-w-0 truncate">{summarize(objs)}</span>}
          </>
        )
      }
      chips={
        // 没有状态时给 null：空片段也是真值，会撑出一行空的 24px
        (locked || hidden) && (
        <>
          {locked && (
            <StateChip
              icon={Lock}
              label={t('locked')}
              action={t('unlock')}
              data-state-chip="locked"
              onClick={() => setLocked(false)}
            />
          )}
          {hidden && (
            <StateChip
              icon={EyeOff}
              label={t('hiddenState')}
              action={t('show')}
              data-state-chip="hidden"
              onClick={() => setHidden(false)}
            />
          )}
        </>
        )
      }
      icon={<Icon size={ICON_SIZE.md} />}
      name={title != null ? <NameHeading>{title}</NameHeading> : <ObjectKindSwitch objs={objs} asTitle />}
      menu={
        <MoreMenu label={t('objectActions')}>
          <MenuItem shortcut={`${MOD}D`} onSelect={duplicateSelected} icon={Copy}>
            {translate('actions.copy')}
          </MenuItem>
          <MenuItem icon={hidden ? Eye : EyeOff} onSelect={() => setHidden(!hidden)}>
            {t(hidden ? 'show' : 'hide')}
          </MenuItem>
          <MenuItem icon={locked ? LockOpen : Lock} onSelect={() => setLocked(!locked)}>
            {t(locked ? 'unlock' : 'lock')}
          </MenuItem>
          {replaceTarget && (
            <MenuItem icon={Replace} data-replace-picture onSelect={() => setReplacing(true)}>
              {t('panel.replacePicture')}
            </MenuItem>
          )}
          <MenuSeparator />
          <MenuItem danger shortcut="⌫" onSelect={deleteSelected} icon={Trash2}>
            {translate('actions.delete')}
          </MenuItem>
        </MoreMenu>
      }
    />
    {replaceTarget && <ReplaceAssetDialog panel={replaceTarget} open={replacing} onOpenChange={setReplacing} />}
    </>
  )
}

function summarize(objs: CanvasObject[]): string {
  const n = (type: CanvasObject['type']) => objs.filter((o) => o.type === type).length
  const parts: string[] = []
  if (n('panel')) parts.push(translate('summaryPanels', { ns: 'inspector', count: n('panel') }))
  if (n('text')) parts.push(translate('summaryTexts', { ns: 'inspector', count: n('text') }))
  const marks = n('arrow') + n('shape') + n('path')
  if (marks) parts.push(translate('summaryMarks', { ns: 'inspector', count: marks }))
  return listJoin(parts)
}
