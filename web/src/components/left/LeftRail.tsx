import { Fragment, useEffect, useSyncExternalStore } from 'react'
import { useTranslation } from 'react-i18next'
import { ChartLine, Folder, Images, LayoutList, ListChecks, Paintbrush, Settings } from '@/components/ui/icons'
import { EditableFigureIcon } from '@/components/ui/semanticIcons'
import { ICON_SIZE } from '@/components/ui/Icon'
import { PRO_NAME } from '@/lib/brand'
import { cn } from '@/lib/utils'
import { RAIL_ICON_ONLY, RAIL_W, useUiStore, type LeftTab } from '@/store/uiStore'
import { useValidationStore } from '@/store/validationStore'
import { useHasDataFiles } from '@/components/datastudio/useHasDataFiles'
import { useFirstBuildFiles } from '@/hooks/useRenderProgress'
import { useTafFlagStore } from '@/store/tafFlagStore'
import { licenseVisible, useLicenseStore } from '@/store/licenseStore'
import { ProRailMark } from '@/components/license/ProRailMark'
import { Tip } from '../ui/Tooltip'

/**
 * 标签名走 workspace:rail.<id>，图标与顺序留在代码里。
 *
 * 「样式」（2026-09-24）排在「问题」前面：先看这张图长什么样，再看哪里不合规——
 * 两者互相跳转（样式里不合规的那一格直达问题清单里的那一条）。
 *
 * 「状态」（项目接入状态）不再占轨道：它是一个点开是弹窗的项，并进素材抽屉顶部的一行（审计 A3）。
 *
 * 「问题」（Prompt 11）**常驻**：它在没有问题时也要在——「一个问题都没有」
 * 本身就是用户要的答案，而按需出现的入口会让人以为功能坏了。图标上的小点
 * 只在有**阻断项**时出现（2026-09-28 起不再挂红底数字；2026-10-07 起点是 danger 色——
 * 它只为阻断亮，颜色就是它唯一要说的话）；问题数在可达名与气泡里（「3 项阻断（共 20）」）。
 * 图标是 `ListChecks`（检查清单），不再与「警告」同形（审计 §9.4）。
 */
const ITEMS: { id: LeftTab; icon: typeof Images }[] = [
  // 工作区（项目一级）排最上：项目 → 素材 → 大纲（画布 → 图一棵树，2026-10 审计 A3）→ 图内（图内元素，独立抽屉，进图内编辑时自动打开）
  { id: 'workspace', icon: Folder },
  { id: 'assets', icon: Images },
  { id: 'outline', icon: LayoutList },
  { id: 'elements', icon: EditableFigureIcon },
  { id: 'style', icon: Paintbrush },
  { id: 'problems', icon: ListChecks },
]

/**
 * 轨钮（2026-09-30 重设计，参照 OpenBitFun）：图标下面写一个短名（`rail.short.*`，两个字 / 一个
 * 英文词），小白不用悬停去猜图标；选中 = 白底 + 1px 轮廓 + 实心图标，落在灰色桌面上（2026-10-07
 * 审计 §4.1：此前是卡片投影，4% 的投影在桌面上等于没有；卡片投影只属于 `ui/Card`）。
 * 可达名仍是完整名（`rail.<id>`），短名 aria-hidden，读屏不会念两遍。
 */
const RAIL_BUTTON =
  'relative flex w-14 flex-col items-center gap-1 rounded-md pb-1.5 pt-2 outline-none transition-colors focus-visible:focus-ring'
/** 只留图标时的竖向内距：图标上下对称 */
const RAIL_BUTTON_ICON = 'py-2'
const RAIL_IDLE = 'text-ink-2 hover:bg-surface-hover hover:text-ink'
/** 选中：白底 + 1px border 轮廓（outline，几何不变）——不靠投影 */
const RAIL_ACTIVE = 'bg-surface text-ink outline-1 -outline-offset-1 outline-border'

/** 窗口窄于 `RAIL_ICON_ONLY` 时轨钮只留图标：1093×614 这类窗口里省出的竖向空间给 5 个入口 + 设置 */
function subscribeWidth(cb: () => void) {
  window.addEventListener('resize', cb)
  return () => window.removeEventListener('resize', cb)
}
const iconOnlyNow = () => window.innerWidth < RAIL_ICON_ONLY
function useRailIconOnly(): boolean {
  return useSyncExternalStore(subscribeWidth, iconOnlyNow, () => false)
}

/**
 * 常驻图标轨道：每个上下文各占一格，点击打开对应抽屉，再点一次收起。
 * 选中态用浅灰底色标记（比 hover 深一档），不用品牌蓝；状态语义靠 aria-expanded。
 *
 * 钮 28×28、图标仍 16（2026-09-15 全面打磨拍板）：轨钮原先是全产品唯一的 32px
 * 控件，与顶栏 / 面板头的图标钮差一档；现在同档，选中底更贴着图标。轨宽仍 44。
 */
export function LeftRail() {
  const { t } = useTranslation('workspace')
  const tab = useUiStore((s) => s.leftTab)
  const open = useUiStore((s) => s.leftOpen)
  const railClick = useUiStore((s) => s.railClick)
  const problems = useValidationStore((s) => s.issues.length)
  const iconOnly = useRailIconOnly()
  // 首次构建在跑：「图内」图标上亮一个点，点开就是「正在准备图表」（界面精简提案 4；不挤页面、不另加横条）
  const preparing = useFirstBuildFiles().length
  // 「数据」：只看开关——开着就常驻，从脚本入口进来、还没有数据文件的项目也有；点开是空态，里面给「连接数据文件夹」。
  // 开关关着时这一整段什么都不渲染、不请求。`useHasDataFiles` 照旧挂着：它顺手刷新开关的权威值、并预读清单（抽屉开得快）
  const taf = useTafFlagStore((s) => s.enabled)
  useHasDataFiles()
  const showData = taf
  // 「数据」是正式的轨道项（`LeftTab` 'data'，走 `railClick`），挨在「素材」后面；开关关着时不在 `items` 里
  const items = showData ? [...ITEMS.slice(0, 2), { id: 'data' as LeftTab, icon: ChartLine }, ...ITEMS.slice(2)] : ITEMS
  // 高级版入口：授权能力开着才有；没问过时顺手问一次（本机读取，不联网）
  const proVisible = useLicenseStore((s) => licenseVisible(s.status))
  // 这台电脑激活了 Pro：入口换成钛色切面（只决定画法；权益判断在服务端）
  const proActive = useLicenseStore((s) => s.status?.enabled === true && s.status.licensed)
  useEffect(() => {
    if (useLicenseStore.getState().status === null) void useLicenseStore.getState().load()
  }, [])
  const blocking = useValidationStore((s) => s.issues.reduce((n, i) => n + (i.severity === 'error' ? 1 : 0), 0))

  return (
    <nav
      aria-label={t('rail.navLabel')}
      style={{ width: RAIL_W }}
      // 轨与抽屉之间不画线：两个同色面之间的 hairline 只是第三条竖线（抽屉右缘已有一条）；
      // 抽屉关着时轨对着纸色画布，明度差已经够（左栏审计 L16）
      className="flex shrink-0 flex-col items-center gap-1 pb-2 pt-1"
    >
      {items.map(({ id, icon: Icon }) => {
        const active = open && tab === id
        // 角标只写进无障碍名，不再单独挂一个 aria-live——轨道是导航，不是播报区
        const label =
          id === 'elements' && preparing > 0
            ? t('rail.elementsPreparing', { count: preparing })
            : id !== 'problems' || problems === 0
              ? t(`rail.${id}`)
              : blocking > 0
                ? t('rail.problemsBlocking', { count: blocking, total: problems })
                : t('rail.problemsCount', { count: problems })
        const button = (
          <button
            onClick={() => railClick(id)}
            // 焦点救援的落点（`lib/focusRescue.ts`）：aria-label 是本地化文案，
            // 不能当选择器用
            data-rail={id}
            aria-label={label}
            aria-expanded={active}
            className={cn(RAIL_BUTTON, iconOnly && RAIL_BUTTON_ICON, active ? RAIL_ACTIVE : RAIL_IDLE)}
          >
            <Icon size={ICON_SIZE.md} filled={active} />
            {!iconOnly && (
              <span aria-hidden className="max-w-full truncate px-0.5 text-xs leading-none">
                {t(`rail.short.${id}`)}
              </span>
            )}
            {id === 'elements' && preparing > 0 && (
              <span
                aria-hidden
                data-rail-building
                className={cn(
                  'absolute left-1/2 top-1.5 ml-1 h-1.5 w-1.5 rounded-full bg-accent ring-2',
                  active ? 'ring-surface' : 'ring-bg',
                )}
              />
            )}
            {id === 'problems' && blocking > 0 && (
              /* 折叠时唯一的提示，而且**只为阻断项亮**（2026-09-28 用户反馈：红底数字
                 角标一直在余光里报警，数字随每次编辑跳，却不说该做什么）。一颗 6px 的点，
                 **贴在图标上**、不贴在钮角上（审计 §9.4）；颜色是 danger 锚点（非文字 ≥3:1）——
                 它只在有阻断时出现，红就是它唯一要说的事（此前的中性墨点约 2.5:1，几乎看不见）。
                 警告与建议不打扰。数字在可达名与悬停提示里（`rail.problemsBlocking`）。
                 环的颜色跟着钮底走：选中是白底，未选中是桌面 */
              <span
                aria-hidden
                data-rail-blocking
                className={cn(
                  'absolute left-1/2 top-1.5 ml-1 h-1.5 w-1.5 rounded-full bg-danger ring-2',
                  active ? 'ring-surface' : 'ring-bg',
                )}
              />
            )}
          </button>
        )
        // 抽屉开着时不出气泡：它会落在抽屉第二行上、盖住内容，而面板头已经写着这个名字
        // （左栏审计 L15）；开合状态由 aria-expanded 说，可达名不变（e2e 按它找这颗钮）
        const item =
          active && !iconOnly ? (
            <Fragment key={id}>{button}</Fragment>
          ) : (
            <Tip key={id} label={label} side="right">
              {button}
            </Tip>
          )
        return item
      })}

      {/* 设置开的是对话框不是抽屉，所以不进 ITEMS，也不参与「再点一次收起」那套语义。
          `data-rail` 照给：e2e 与焦点救援按它找，不退回按 `aria-label` 的中文文案。
          分区之间只靠留白（`mt-auto` 把它推到底），不画分隔线（左栏审计 L17） */}
      {/* 高级版：授权入口开着（`PRODUCTION_LIVE` / 测试端点）才出现；开的是对话框，与设置同一类，不进 ITEMS */}
      {proVisible && (
        <Tip label={t('rail.pro', { pro: PRO_NAME })} side="right">
          <button
            data-rail="pro"
            onClick={() => useUiStore.getState().setProOpen(true)}
            aria-label={t('rail.pro', { pro: PRO_NAME })}
            className={cn(RAIL_BUTTON, iconOnly && RAIL_BUTTON_ICON, RAIL_IDLE, 'mt-auto')}
          >
            <ProRailMark active={proActive} />
            {!iconOnly && (
              <span aria-hidden className="max-w-full truncate px-0.5 text-xs leading-none">
                {t('rail.short.pro', { pro: PRO_NAME })}
              </span>
            )}
          </button>
        </Tip>
      )}
      <Tip label={t('rail.settings')} side="right">
        <button
          data-rail="settings"
          onClick={() => useUiStore.getState().setSettingsOpen(true)}
          aria-label={t('rail.settings')}
          className={cn(RAIL_BUTTON, iconOnly && RAIL_BUTTON_ICON, RAIL_IDLE, !proVisible && 'mt-auto')}
        >
          <Settings size={ICON_SIZE.md} />
          {!iconOnly && (
            <span aria-hidden className="max-w-full truncate px-0.5 text-xs leading-none">
              {t('rail.short.settings')}
            </span>
          )}
        </button>
      </Tip>
    </nav>
  )
}
