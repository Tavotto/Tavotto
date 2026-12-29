import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { ChevronDown, LayoutGrid } from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import {
  QUICK_LAYOUT_CANVAS_CHOICES,
  QUICK_LAYOUT_COLUMNS,
  QUICK_LAYOUT_GAPS,
  QUICK_LAYOUT_TARGETS,
  readQuickLayoutPrefs,
  resolveCanvasMode,
  writeQuickLayoutPrefs,
  type QuickLayoutCanvasChoice,
  type QuickLayoutColumns,
  type QuickLayoutPrefs,
  type QuickLayoutTarget,
} from '@/lib/quickLayoutPrefs'
import { useDocumentStore } from '@/store/documentStore'
import { licenseHas, licenseVisible, useLicenseStore } from '@/store/licenseStore'
import { gridEligible, inFigureScope, useQuickLayoutStore } from '@/store/quickLayoutActions'
import { loadQuickLayoutGridAvailable, startQuickLayout, useQuickLayoutGridStore } from '@/store/quickLayoutGridStore'
import { useSelectionStore } from '@/store/selectionStore'
import { PremiumLock } from './license/PremiumLock'
import { QuickLayoutPreview } from './license/QuickLayoutPreview'
import { Button } from './ui/Button'
import { Menu, MenuCheckItem, MenuLabel, MenuRadioGroup, MenuRadioItem, MenuSeparator } from './ui/Menu'
import { Tip } from './ui/Tooltip'

/**
 * 画布工具条上的「一键排版」（ADR 0199，高级功能 `quick-layout`）：一枚带字的 ghost 钮 + 贴着它的小下拉
 * （目标宽度 单栏 / 双栏 / 整页，子图间距 2 / 3 / 4 mm；选择记在本机）。
 *
 * 授权入口没出现（`licenseVisible` 为假：上线开关关着、老后端）= **整个不画**；出现了但没解锁 = `PremiumLock`
 * 置灰 + 悬停一句话（不弹窗）。这里的判断只决定画法，真正的权益判断在后端（ADR 0199 §九）。
 */
export function QuickLayoutButton({
  label,
  noFocusOnPointer,
}: {
  /** 窄画布下收成只有图标的那层包装（与工具条里别的动作钮同一个） */
  label: (text: string) => React.ReactNode
  noFocusOnPointer: (e: React.MouseEvent) => void
}) {
  const { t } = useTranslation('workspace')
  const status = useLicenseStore((s) => s.status)
  const load = useLicenseStore((s) => s.load)
  useEffect(() => {
    if (status === null) void load()
  }, [status, load])
  const busy = useQuickLayoutStore((s) => s.busy)
  const [prefs, setPrefs] = useState<QuickLayoutPrefs>(readQuickLayoutPrefs)
  const userSized = useDocumentStore((s) => s.doc.page.userSized)
  // 格子版面板自己带全部选项：支持它、且这次会开面板时，旁边的小下拉不画
  const unlocked = licenseHas(status, 'quick-layout')
  useEffect(() => {
    if (unlocked) void loadQuickLayoutGridAvailable()
  }, [unlocked])
  const available = useQuickLayoutGridStore((s) => s.available)
  // 面板里改过的偏好，关掉后小下拉读同一份
  const panelOpen = useQuickLayoutGridStore((s) => s.open)
  useEffect(() => {
    if (!panelOpen) setPrefs(readQuickLayoutPrefs())
  }, [panelOpen])
  const single = useFigureScope(gridEligible)
  const panel = unlocked && available === true && !single
  if (!licenseVisible(status)) return null

  // 保持画布大小时页宽就是画布的宽度：「宽度」三档不起作用，置灰
  const keeping = resolveCanvasMode(prefs.canvas, userSized) === 'keep'

  const update = (next: QuickLayoutPrefs) => {
    setPrefs(next)
    writeQuickLayoutPrefs(next)
  }

  return (
    <PremiumLock feature="quick-layout" panel={<QuickLayoutPreview />}>
      <span data-quick-layout className="inline-flex items-center">
        <Tip label={t('topbar.quickLayoutTip')}>
          <Button
            size="md"
            data-toolbar-item
            data-quick-layout-run
            loading={busy}
            disabled={busy}
            onMouseDown={noFocusOnPointer}
            onClick={() => void startQuickLayout()}
            aria-label={t('topbar.quickLayout')}
            className={panel ? undefined : 'rounded-r-none pr-2'}
          >
            {!busy && <LayoutGrid size={ICON_SIZE.sm} />}
            {label(t('canvasTools.quickLayout'))}
          </Button>
        </Tip>
        {!panel && <Menu
          width={224}
          align="center"
          pointerKeepsFocus
          trigger={
            <Button
              size="md"
              data-toolbar-item
              data-quick-layout-options
              onMouseDown={noFocusOnPointer}
              aria-label={t('topbar.quickLayoutOptions')}
              className="w-auto rounded-l-none px-1 text-ink-3 hover:text-ink"
            >
              <ChevronDown size={ICON_SIZE.xs} />
            </Button>
          }
        >
          <MenuLabel>{t('quickLayout.columnsLabel')}</MenuLabel>
          <MenuRadioGroup
            value={prefs.columns === null ? 'auto' : String(prefs.columns)}
            onValueChange={(v) => update({ ...prefs, columns: (v === 'auto' ? null : Number(v)) as QuickLayoutColumns })}
          >
            <ColumnOptions />
          </MenuRadioGroup>
          <MenuSeparator />
          <MenuLabel>{t('quickLayout.canvasLabel')}</MenuLabel>
          <MenuRadioGroup
            value={prefs.canvas}
            onValueChange={(v) => update({ ...prefs, canvas: v as QuickLayoutCanvasChoice })}
          >
            {QUICK_LAYOUT_CANVAS_CHOICES.map((c) => (
              <MenuRadioItem key={c} value={c} data-quick-layout-canvas={c}>
                {t(`quickLayout.canvas.${c}`)}
              </MenuRadioItem>
            ))}
          </MenuRadioGroup>
          <MenuSeparator />
          <MenuLabel>{t('quickLayout.targetLabel')}</MenuLabel>
          <div title={keeping ? t('quickLayout.widthLockedTip') : undefined} data-quick-layout-width-group>
            <MenuRadioGroup
              value={prefs.target}
              onValueChange={(v) => update({ ...prefs, target: v as QuickLayoutTarget })}
            >
              {QUICK_LAYOUT_TARGETS.map((target) => (
                <MenuRadioItem key={target} value={target} disabled={keeping} data-quick-layout-target={target}>
                  {t(`quickLayout.target.${target}`)}
                </MenuRadioItem>
              ))}
            </MenuRadioGroup>
          </div>
          <MenuSeparator />
          <MenuLabel>{t('quickLayout.gapLabel')}</MenuLabel>
          <MenuRadioGroup
            value={String(prefs.gapMm)}
            onValueChange={(v) => update({ ...prefs, gapMm: Number(v) })}
          >
            {QUICK_LAYOUT_GAPS.map((gap) => (
              <MenuRadioItem key={gap} value={String(gap)} data-quick-layout-gap={gap}>
                {t('quickLayout.gap', { mm: gap })}
              </MenuRadioItem>
            ))}
          </MenuRadioGroup>
          <MenuSeparator />
          <MenuCheckItem
            checked={prefs.fixSpec}
            onSelect={() => update({ ...prefs, fixSpec: !prefs.fixSpec })}
            data-quick-layout-fix-spec
          >
            {t('quickLayout.fixSpec')}
          </MenuCheckItem>
          {prefs.fixSpec && <AxisTextOption checked={prefs.matchAxisText} onSelect={() => update({ ...prefs, matchAxisText: !prefs.matchAxisText })} />}
        </Menu>}
      </span>
    </PremiumLock>
  )
}

// 只在菜单展开时计算范围。图内排版不涉及外层列数和不同脚本的字号协调。
function useFigureScope(eligible?: typeof gridEligible) {
  const doc = useDocumentStore((s) => s.doc)
  // 选中 ≥ 2 张图时只排选中的，选区改变也要重算。
  useSelectionStore((s) => s.ids)
  return inFigureScope(doc, eligible)
}

function AxisTextOption({ checked, onSelect }: { checked: boolean; onSelect: () => void }) {
  const { t } = useTranslation('workspace')
  const inFigure = useFigureScope()
  if (inFigure) return null
  return (
    <MenuCheckItem checked={checked} onSelect={onSelect} data-quick-layout-match-axis-text>
      {t('quickLayout.matchAxisText')}
    </MenuCheckItem>
  )
}

function ColumnOptions() {
  const { t } = useTranslation('workspace')
  const inFigure = useFigureScope()
  return QUICK_LAYOUT_COLUMNS.map((n) => (
    <MenuRadioItem
      key={n ?? 'auto'}
      value={n === null ? 'auto' : String(n)}
      disabled={inFigure}
      data-quick-layout-columns={n ?? 'auto'}
    >
      {t(`quickLayout.columns.${n ?? 'auto'}`)}
    </MenuRadioItem>
  ))
}
