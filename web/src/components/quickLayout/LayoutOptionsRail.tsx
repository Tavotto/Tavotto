import { useId, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Checkbox } from '@/components/ui/Checkbox'
import { Row } from '@/components/ui/Field'
import { FormSection } from '@/components/ui/FormSection'
import { Select } from '@/components/ui/Select'
import { Tip } from '@/components/ui/Tooltip'
import {
  QUICK_LAYOUT_CANVAS_CHOICES,
  QUICK_LAYOUT_COLUMNS,
  QUICK_LAYOUT_GAPS,
  QUICK_LAYOUT_TARGETS,
  resolveCanvasMode,
  type QuickLayoutColumns,
} from '@/lib/quickLayoutPrefs'
import { cn } from '@/lib/utils'
import type { LayoutOptionKey, LayoutOptions } from './types'

export interface LayoutOptionsRailProps {
  options: LayoutOptions
  onOptions: (o: LayoutOptions) => void
  /** 对这批图不起作用的勾选项：不画 */
  ignored: readonly LayoutOptionKey[]
  userSized?: boolean
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <Row label={<span className="block truncate text-base" title={label}>{label}</span>} labelWidth={60}>
      {children}
    </Row>
  )
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <FormSection title={title} className="gap-1">
      <div className="flex flex-col">{children}</div>
    </FormSection>
  )
}

function Check({ name, label, tip, checked, disabled, onChange }: { name: LayoutOptionKey | 'fix_spec'; label: string; tip?: string; checked: boolean; disabled?: boolean; onChange: (v: boolean) => void }) {
  const id = useId()
  const row = (
    <label htmlFor={id} className={cn('flex min-h-8 items-center gap-2 py-1 text-sm', disabled && 'text-ink-3')}>
      <Checkbox id={id} data-layout-check={name} checked={checked} disabled={disabled} onChange={(e) => onChange(e.target.checked)} />
      <span className="min-w-0">{label}</span>
    </label>
  )
  return tip ? (
    <Tip label={tip} side="left">
      {row}
    </Tip>
  ) : (
    row
  )
}

export function LayoutOptionsRail({ options: o, onOptions, ignored, userSized }: LayoutOptionsRailProps) {
  const { t } = useTranslation('workspace')
  const set = (patch: Partial<LayoutOptions>) => onOptions({ ...o, ...patch })
  const applies = (k: LayoutOptionKey) => !ignored.includes(k)
  const keeping = resolveCanvasMode(o.canvas, userSized) === 'keep'
  const columns = o.columns === null ? 'auto' : String(o.columns)
  const methods = (['same_size', 'group_adjacent', 'inner_reorder'] as const).filter(applies)
  return (
    <>
      <Section title={t('quickLayout.panel.page')}>
        <div className="flex flex-col gap-1">
          <div title={keeping ? t('quickLayout.widthLockedTip') : undefined}>
          <Field label={t('quickLayout.targetLabel')}>
            <Select
              ariaLabel={t('quickLayout.targetLabel')}
              value={o.target}
              disabled={keeping}
              onChange={(target) => set({ target })}
              options={QUICK_LAYOUT_TARGETS.map((value) => ({ value, label: t(`quickLayout.target.${value}`) }))}
            />
          </Field>
          </div>
          <Field label={t('quickLayout.canvasLabel')}>
            <Select
              ariaLabel={t('quickLayout.canvasLabel')}
              value={o.canvas}
              triggerLabel={t(`quickLayout.panel.canvasShort.${o.canvas}`)}
              onChange={(canvas) => set({ canvas })}
              options={QUICK_LAYOUT_CANVAS_CHOICES.map((value) => ({ value, label: t(`quickLayout.canvas.${value}`) }))}
            />
          </Field>
          <Field label={t('quickLayout.gapLabel')}>
            <Select
              ariaLabel={t('quickLayout.gapLabel')}
              value={String(o.gapMm)}
              onChange={(v) => set({ gapMm: Number(v) })}
              options={QUICK_LAYOUT_GAPS.map((mm) => ({ value: String(mm), label: t('quickLayout.gap', { mm }) }))}
            />
          </Field>
          <Field label={t('quickLayout.columnsLabel')}>
            <Select
              ariaLabel={t('quickLayout.columnsLabel')}
              value={columns}
              triggerLabel={o.columns === null ? t('quickLayout.panel.columnsByPosition') : undefined}
              onChange={(v) => set({ columns: (v === 'auto' ? null : Number(v)) as QuickLayoutColumns })}
              options={QUICK_LAYOUT_COLUMNS.map((n) => ({ value: n === null ? 'auto' : String(n), label: t(`quickLayout.columns.${n ?? 'auto'}`) }))}
            />
          </Field>
        </div>
      </Section>
      {methods.length > 0 && (
        <Section title={t('quickLayout.panel.arrangement')}>
          {applies('same_size') && <Check name="same_size" label={t('quickLayout.panel.sameSize')} checked={o.sameSize} onChange={(sameSize) => set({ sameSize })} />}
          {applies('group_adjacent') && (
            <Check name="group_adjacent" label={t('quickLayout.panel.groupAdjacent')} tip={t('quickLayout.panel.groupAdjacentTip')} checked={o.groupAdjacent} onChange={(groupAdjacent) => set({ groupAdjacent })} />
          )}
          {applies('inner_reorder') && <Check name="inner_reorder" label={t('quickLayout.panel.innerReorder')} checked={o.innerReorder} onChange={(innerReorder) => set({ innerReorder })} />}
        </Section>
      )}
      <Section title={t('quickLayout.panel.textLines')}>
        <Check name="fix_spec" label={t('quickLayout.fixSpec')} checked={o.fixSpec} onChange={(fixSpec) => set({ fixSpec })} />
        {applies('match_axis_text') && (
          <Check name="match_axis_text" label={t('quickLayout.matchAxisText')} disabled={!o.fixSpec} checked={o.fixSpec && o.matchAxisText} onChange={(matchAxisText) => set({ matchAxisText })} />
        )}
      </Section>
    </>
  )
}
