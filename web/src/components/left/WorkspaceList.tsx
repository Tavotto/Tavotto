import { useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { create } from 'zustand'
import { t as translate } from '@/i18n'
import { Bookmark, ClipboardList, ExternalLink, FolderOpen, FolderPlus, Info } from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import type { ProjectEntry, ProjectStatus } from '@/lib/api'
import { canRevealInFileManager, isDesktop } from '@/lib/desktop'
import { disambiguateRecent, matchesRecent, projectPlace, splitRecent } from '@/lib/recentProjects'
import { useProjectStore } from '@/store/projectStore'
import { reportProjectOpenFailure } from '@/store/projectOpenFailure'
import { useUiStore } from '@/store/uiStore'
import { useProjectEntry } from '../ProjectPicker'
import { BookmarkFilled, ProjectRow, RevealItem } from '../ProjectPickerRow'
import { Button, IconButton } from '../ui/Button'
import { Card } from '../ui/Card'
import { EmptyLine } from '../ui/EmptyLine'
import { SEARCH_MIN_ITEMS } from '../ui/searchThreshold'
import { MenuItem, MenuSeparator } from '../ui/Menu'
import { MiddleEllipsis } from '../ui/MiddleEllipsis'
import { RowMenu } from '../ui/RowMenu'
import { SearchInput } from '../ui/SearchInput'
import { TreeChevron } from '../ui/TreeRow'
import { useRowMenu } from '../ui/useRowMenu'
import { DrawerHeaderActions } from './DrawerHeader'
import { ProjectLayouts, useProjectLayouts } from './ProjectLayouts'
import { openInNewTab } from './projectActions'
import { useRovingList } from './rovingList'

/** 本组文案在 project:workspace.* 下 */
const ws = (key: string, values?: Record<string, unknown>) =>
  translate(`workspace.${key}`, { ns: 'project', ...(values ?? {}) })

/**
 * 「重新选择文件夹」的请求：持久提示的回调不能抓着某次挂载的 `entry`（抽屉关了 / 切了页签组件就卸载，
 * 浏览器版的目录选择器只是它的本地状态）。回调只登记请求并把项目抽屉打开，由挂着的那份 `WorkspaceList` 认领。
 */
const useReselectRequest = create<{ pending: boolean }>(() => ({ pending: false }))

/**
 * 左栏「项目」抽屉：当前项目 + 收藏 + 最近，切项目一次点击。
 *
 * 与 Project Picker 的分工：Picker 是「还没有项目时」的整屏入口（含教程、粘贴路径）；
 * 这里是「已经在干活时」换图库。两处的判据共用 `lib/recentProjects`（同名区分、
 * 筛选、失效分组），「打开文件夹 / 新建项目」共用 `useProjectEntry`，**行共用 `ProjectRow`**
 * （`ProjectPickerRow.tsx`，2026-10-07 设计审计 §10.3；「全部项目」页 2026-10-28 起改用索引行）。
 *
 * 当前项目是顶上一张 subtle 卡（不是一行选中行），**不再出现在收藏里**——此前它被收藏时一屏画两次选中。
 * 顶栏的项目名按钮开的就是这个抽屉——同一份列表只在一处。
 */
export function WorkspaceList() {
  useTranslation('project')
  const project = useProjectStore((s) => s.project)
  const recent = useProjectStore((s) => s.recent)
  const pinned = useProjectStore((s) => s.pinned)
  // 切项目是串行的（projectStore 的切换队列）；切换期间所有「打开」入口一起置灰，
  // 不只是正在打开的那一行
  const switching = useProjectStore((s) => s.switching)
  const [query, setQuery] = useState('')
  const [busyPath, setBusyPath] = useState<string | null>(null)
  /** 拖动起点记**路径**：落下时按路径发 move，由后端查此刻的位置 */
  const dragFrom = useRef<string | null>(null)
  const roving = useRovingList<HTMLDivElement>()

  // 每次打开抽屉取一次最新的两份列表：别的标签页改过收藏、别处打开过项目，这里
  // 不会收到事件（收藏的改动按路径执行，旧列表点下去也不会盖掉别人的，但看到的该是新的）
  useEffect(() => {
    void useProjectStore.getState().refreshRecent()
  }, [])

  const go = async (path: string, create = false, via?: ProjectEntry, attempt = 0) => {
    setBusyPath(path)
    try {
      const store = useProjectStore.getState()
      await (via ? store.open(path, create, via) : store.open(path, create))
    } catch (e) {
      void reportProjectOpenFailure({
        path,
        error: e,
        create,
        attempt,
        retry: (next) => go(path, create, via, next),
        reselect: () => {
          useUiStore.setState({ leftTab: 'workspace', leftOpen: true })
          useReselectRequest.setState({ pending: true })
        },
      })
    } finally {
      setBusyPath(null)
    }
  }
  // 选目录 / 新建 = 明确打开整个文件夹（ADR 0184 §三）；列表里的最近 / 收藏重开不带，沿用上次的范围
  const entry = useProjectEntry((path, create) => void go(path, create, { entry: 'folder' }), project?.figures_dir ?? undefined)

  const reselectPending = useReselectRequest((r) => r.pending)
  useEffect(() => {
    if (!reselectPending) return
    useReselectRequest.setState({ pending: false })
    entry.startOpen()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [reselectPending])

  const currentPath = project?.open ? (project.figures_dir ?? null) : null
  const pinnedPaths = useMemo(() => new Set(pinned.map((p) => p.path)), [pinned])
  // 辨认后缀按收藏 + 最近的**整份**并集算：两个 figs 分在两个区里也仍然要分得开
  const hints = useMemo(() => {
    const seen = new Set<string>()
    return disambiguateRecent(
      [...pinned, ...recent].filter((e) => !seen.has(e.path) && (seen.add(e.path), true)),
    )
  }, [pinned, recent])

  const filtered = !!query.trim()
  // 当前项目只在顶上的卡里：收藏区与最近区都不重复它
  const pinnedRows = pinned.filter((e) => e.path !== currentPath && matchesRecent(e, query))
  const { available, missing } = splitRecent(
    recent.filter((r) => !pinnedPaths.has(r.path) && r.path !== currentPath),
    query,
  )
  // 实际渲染（也就是搜得到）的行数：已去重、已排除当前项目，空态与搜索框阈值共用这一个数
  const searchableRows = pinnedRows.length + available.length + missing.length
  const nothing = searchableRows === 0
  // 排序按**显示出来的**收藏算（Codex #832）：当前项目被收藏时它藏在顶上的卡里，下标、两端判据与
  // 「上移 / 下移」都只认可见的那几行——不然紧挨着它的那一行第一下是跟看不见的它换位，界面上没动静，
  // 可见的首尾行也还亮着上移 / 下移。不筛选时 `pinnedRows` 就是这份显示顺序
  const pinnedIndex = (path: string) => pinnedRows.findIndex((p) => p.path === path)
  /**
   * 与可见的相邻一行换位（跳过藏起来的当前项目）。此刻没有邻居就不排；有的话邻居留给
   * 收藏队列**轮到执行时**按最新列表再找——连按两下 ⌥↓ 是挪两格，不是挪过去又挪回来（Codex #832）
   */
  const movePinnedBy = (path: string, delta: number) => {
    if (!pinnedRows[pinnedIndex(path) + delta]) return
    void useProjectStore.getState().movePinned(path, { step: delta < 0 ? -1 : 1, skip: currentPath })
  }
  const togglePin = (path: string) => void useProjectStore.getState().togglePin(path)

  return (
    <div className="flex min-h-0 flex-1 flex-col" data-workspace-list>
      {/* 名词说明（2026-09-26 用户拍板四个名词，ADR 0001 修订）：项目 ≠ 排版。常驻的一句说明收进
          标题行的 ⓘ（2026-10-16：常驻说明进 tooltip），不再占列表下方的位置 */}
      <DrawerHeaderActions>
        <IconButton label={ws('hintLabel')} tip={ws('hint')} data-workspace-hint iconSize="sm" className="text-ink-3">
          <Info size={ICON_SIZE.sm} />
        </IconButton>
      </DrawerHeaderActions>
      {/* 搜索行只放搜索（审计 §10.3）；条目少于 6 个时不显示，有搜索词时保留 */}
      {(searchableRows >= SEARCH_MIN_ITEMS || query !== '') && (
        <div className="flex shrink-0 items-center px-3 pb-2">
          <SearchInput value={query} onValueChange={setQuery} placeholder={ws('filter')} aria-label={ws('filterLabel')} />
        </div>
      )}

      <div
        ref={roving.ref}
        onFocus={roving.onFocus}
        onKeyDown={roving.onKeyDown}
        className="min-h-0 flex-1 overflow-y-auto pb-2"
      >
        {project?.open && <CurrentProject
            key={project.id ?? project.figures_dir}
            project={project}
            pinned={pinnedPaths.has(currentPath ?? '')}
            hint={hints.get(currentPath ?? '')}
          />}

        {pinnedRows.length > 0 && (
          <Section id="pinned" label={ws('pinned')}>
            {pinnedRows.map((e) => {
              const index = pinnedIndex(e.path)
              return (
                <ProjectRow
                  key={e.path}
                  entry={e}
                  hint={hints.get(e.path)}
                  busy={busyPath === e.path}
                  switching={switching}
                  pinned
                  onTogglePin={() => togglePin(e.path)}
                  onOpen={() => void go(e.path)}
                  // 筛选中索引对不上真实顺序：拖动与上移 / 下移都停用（同画布列表）
                  order={
                    filtered
                      ? undefined
                      : {
                          index,
                          count: pinnedRows.length,
                          dragFrom,
                          indexOf: pinnedIndex,
                          move: (delta) => movePinnedBy(e.path, delta),
                          moveTo: (from) => void useProjectStore.getState().movePinned(from, { toPath: e.path }),
                        }
                  }
                />
              )
            })}
          </Section>
        )}

        {available.length + missing.length > 0 && (
          <Section id="recent" label={ws('recent')}>
            {[...available, ...missing].map((e) => (
              <ProjectRow
                key={e.path}
                entry={e}
                hint={hints.get(e.path)}
                busy={busyPath === e.path}
                switching={switching}
                pinned={false}
                onTogglePin={() => togglePin(e.path)}
                onOpen={() => void go(e.path)}
                onRemove={() => void useProjectStore.getState().remove(e.path)}
              />
            ))}
            {missing.length > 1 && (
              <li className="px-3 pt-1" data-workspace-remove-missing>
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => void useProjectStore.getState().removeMany(missing.map((m) => m.path))}
                >
                  {ws('removeMissing', { count: missing.length })}
                </Button>
              </li>
            )}
          </Section>
        )}

        {nothing &&
          (filtered ? (
            <EmptyLine action={{ label: translate('actions.clearSearch'), onClick: () => setQuery('') }}>
              {ws('noMatch')}
            </EmptyLine>
          ) : (
            // 起步屏只有画布中央那一个动作（canvas-objects-and-workspace.md「空状态」，审计 T03）：这里不配按钮，
            // 打开文件夹在下面的页脚里
            <EmptyLine>{ws('emptyRecent')}</EmptyLine>
          ))}
      </div>

      {/* 页脚（左栏只有一种页脚语法：border-t px-1.5 py-1 + 28px 控件，底是抽屉底）。两个入口平级，
          都不是这一屏的主动作：不给填色（宪法：每个上下文最多一个填色主动作） */}
      <div
        data-workspace-footer
        className="flex shrink-0 gap-1 border-t border-border bg-[var(--drawer-bg,var(--color-surface))] px-1.5 py-1"
      >
        <Button size="md" variant="ghost" className="flex-1" disabled={switching} onClick={entry.startOpen}>
          <FolderOpen size={ICON_SIZE.sm} />
          {ws('openFolder')}
        </Button>
        <Button size="md" variant="ghost" className="flex-1" disabled={switching} onClick={entry.startCreate}>
          <FolderPlus size={ICON_SIZE.sm} />
          {ws('newProject')}
        </Button>
      </div>
      {entry.dialogs}
    </div>
  )
}

/** 子节头：一行浅字，只负责分组，不与项目名抢（2026-12-24：四个同样粗的标题没有主次） */
function Section({ id, label, children }: { id: string; label: string; children: React.ReactNode }) {
  return (
    <section data-workspace-section={id} className="px-1 pt-3">
      <h3 className="flex h-6 items-center px-3 text-xs font-normal text-ink-3">{label}</h3>
      <ul aria-label={ws('listLabel', { section: label })}>{children}</ul>
    </section>
  )
}

/**
 * 顶上的当前项目：一张白卡，项目名在上、它的排版在里面（2026-12-24），归属一眼看得出。
 * 项目行点一下展开 / 收起排版——它不是切换目标，已经在这个项目里了。项目级动作收在「⋯」里
 * （收藏、在新标签页打开、在文件管理器中打开、接入状态），右键 / ⇧F10 开同一份。
 */
function CurrentProject({ project, pinned, hint }: { project: ProjectStatus; pinned: boolean; hint?: string }) {
  useTranslation('project')
  const readOnly = project.settings?.allow_write_back === false
  const menu = useRowMenu()
  const layouts = useProjectLayouts(project.id ?? null)
  const [open, setOpen] = useState(true)
  const place = project.tutorial
    ? translate('picker.tutorialBadge', { ns: 'project' })
    : project.figures_dir
      ? projectPlace(project.figures_dir, hint)
      : ''
  return (
    <section data-workspace-section="current" className="px-2 pt-1">
      <Card appearance="raised" padding="none">
        <div data-workspace-current {...menu.rowProps} tabIndex={-1} className="group flex items-center gap-1 p-1 outline-none">
          <button
            type="button"
            data-roving
            data-project-layouts-toggle
            aria-expanded={open}
            aria-current="true"
            title={project.tutorial ? undefined : (project.figures_dir ?? undefined)}
            onClick={() => setOpen((v) => !v)}
            className="flex min-w-0 flex-1 items-center gap-1 rounded-md py-1 pl-1 pr-2 text-left outline-none hover:bg-surface-hover focus-visible:focus-ring-inset"
          >
            <TreeChevron expanded={open} />
            <FolderOpen size={ICON_SIZE.md} aria-hidden className="shrink-0 text-ink-2" />
            <span className="ml-1 min-w-0 flex-1">
              <MiddleEllipsis text={project.name ?? ''} title={false} className="block text-base font-semibold text-ink" />
              <span className="flex min-w-0 type-meta">
                {place && <MiddleEllipsis text={place} kind={hint ? 'path' : 'name'} title={false} className="min-w-0 shrink" />}
                <span className="shrink-0 whitespace-pre">
                  {place && ' · '}
                  {ws('layoutCount', { count: layouts.rows.length })}
                  {readOnly && ws('readOnlySuffix')}
                </span>
              </span>
            </span>
          </button>
          <RowMenu state={menu} label={ws('currentActions')} visible="always" tabbable width={220}>
          {project.figures_dir && (
            <MenuItem
              icon={pinned ? BookmarkFilled : Bookmark}
              onSelect={() => void useProjectStore.getState().togglePin(project.figures_dir!)}
            >
              {pinned ? ws('unpin') : ws('pin')}
            </MenuItem>
          )}
          {/* 桌面壳不新开窗口（main.rs new_window_decision 一律拒绝），点了会静默无反应：桌面版不给这一项 */}
          {project.id && !isDesktop() && (
            <MenuItem onSelect={() => openInNewTab(project.id!)} icon={ExternalLink}>
              {ws('openInNewTab')}
            </MenuItem>
          )}
          {/* 目录被删 / 卷被卸下时当前项目仍是 open，只是 exists 为 false：与行同一个判据，不给这一项 */}
          {project.figures_dir && project.exists !== false && canRevealInFileManager() && (
            <RevealItem path={project.figures_dir} />
          )}
          <MenuSeparator />
          <MenuItem icon={ClipboardList} onSelect={() => useUiStore.getState().setRegistryOpen(true)}>
            {ws('registry')}
          </MenuItem>
          </RowMenu>
        </div>
        {open && <ProjectLayouts layouts={layouts} />}
      </Card>
    </section>
  )
}
