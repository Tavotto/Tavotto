import { ArrowLeftRight, Check } from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import { Fragment, useEffect, useState } from 'react'
import { t as translate } from '@/i18n'
import type { ColormapFacts } from '@/lib/api'
import { COLORMAPS, type CatalogColormap } from '@/lib/palette/catalog'
import { cmapFactsOf, cmapName, definitionOf, reverseCmap, sameCmap, type CmapValue } from '@/lib/palette/colormapValue'
import { userDefinition, userPalettesOf, userScheme } from '@/lib/palette/userPalettes'
import { cn } from '@/lib/utils'
import { usePaletteLibrary, type PaletteLibraryRequest } from '@/store/paletteLibraryStore'
import { useProfileStore } from '@/store/profileStore'
import { PaletteLibraryActions } from '../../palette/PaletteLibraryActions'
import { IconButton } from '../../ui/Button'
import { Popover } from '../../ui/Popover'
import { colormapGradient, registeredStops } from './colormapStops'
import { PickerTrigger } from './PickerTrigger'

/** 多选取值不一致时触发按钮上的占位文案（函数：常量会把语言定死在模块求值那一刻） */

/**
 * 色图在界面上叫什么：注册过的名字**保留原文**（viridis / RdBu_r 是 Matplotlib
 * 标识符，翻译反而对不上文档）；引擎说它是自定义的（`ListedColormap([...])` 那种
 * 没注册的，名字是 matplotlib 给的默认词，哪一档叫什么不归这里管）就叫「自定义」
 * ——那个名字对用户没有任何信息量，而且它根本不是一个能写进 override 的取值。
 * 原文留在可达名里。**自定义与否只认引擎的 `custom`，不拿名字判**：自定义色图
 * 可以顶着 `viridis` 的名字（`ListedColormap([...], name="viridis")`）。
 */
const displayName = (name: string, facts?: ColormapFacts | null) =>
  facts?.custom ? translate('control.customColormapName', { ns: 'inspector' }) : name

const accessibleName = (name: string, facts?: ColormapFacts | null) =>
  facts?.custom || !colormapGradient(name, facts)
    ? translate('control.customColormap', { ns: 'inspector', value: name })
    : name

/**
 * Colormap 选择器：真实渐变条（内置的 stops 离线采样自 matplotlib，白名单之外的
 * 由引擎随 manifest 发来 `cmap_current` / `cmap_original`），名称保留原文。
 *
 * 脚本自定义的 cmap **不是可写的取值**：它只以「当前值」的身份出现，显示为
 * 「自定义」，选它 = 保持原样（不写 override）。换成别的色图之后，引擎发
 * `cmap_original`，列表顶上多一格「脚本原样」——选它走 `onRestore`（清掉 override）
 * 而不是把它的名字写成一条 override（没注册的当场「应用失败」，顶着注册名的
 * 写回去是另一张图）。
 *
 * `acceptsDefinition`（引擎的 `accepts_definition`）时按组列：我的配色 → 目录里的数值配色 → 内置名字；
 * 前两组写的是自带色标的定义（ADR 0210 修订 2026-12-24），底部一排小图标：反转、新建、配色库。
 */

const KIND_LABEL: Record<CatalogColormap['kind'], () => string> = {
  sequential: () => translate('control.cmapSequential', { ns: 'inspector' }),
  diverging: () => translate('control.cmapDiverging', { ns: 'inspector' }),
  cyclic: () => translate('control.cmapCyclic', { ns: 'inspector' }),
}

function GradientBar({
  name,
  facts,
  className,
}: {
  name: string
  facts?: ColormapFacts | null
  className?: string
}) {
  const grad = colormapGradient(name, facts)
  if (!grad) {
    return (
      <span
        aria-hidden
        className={cn(
          'flex h-3.5 items-center justify-center rounded-xs border border-dashed border-border font-mono text-xs leading-none text-ink-3',
          className,
        )}
      >
        ?
      </span>
    )
  }
  return (
    <span
      aria-hidden
      data-cmap-gradient={facts?.discrete ? 'discrete' : 'smooth'}
      // 描边用内描边：真边框会让渐变在边框底下平铺回绕，两端各露一条对侧颜色的细线
      className={cn('block h-3.5 rounded-xs inset-ring inset-ring-border-strong/40', className)}
      style={{ background: grad }}
    />
  )
}

/** 列表长过一屏：打开时当前那一格要看得见（稳定引用，只在挂载时滚一次） */
const showActive = (node: HTMLElement | null) => node?.scrollIntoView?.({ block: 'nearest' })

interface Entry {
  key: string
  name: string
  facts: ColormapFacts | null | undefined
  active: boolean
  /** 这一格的角色：写一条 override / 清掉 override（脚本原样）/ 什么都不做（已是当前值且写不进去） */
  action: 'write' | 'restore' | 'keep'
  /** 写进去的取值；缺席 = 名字本身 */
  value?: CmapValue
  group?: string
}

export function ColormapPicker({
  value: raw,
  options,
  onChange,
  ariaLabel,
  current: engineFacts,
  original,
  onRestore,
  acceptsDefinition = false,
}: {
  /**
   * 当前值。**多选取值不一致时传 null**——那时一个格子都不该被标成选中，
   * 也不该把「空」当成一个自定义值塞进选项表。
   */
  value: CmapValue | null
  /** 写得进 override 的名字（引擎 `_cmap_options`）；当前值可以不在其中 */
  options: string[]
  onChange: (v: CmapValue) => void
  ariaLabel: string
  /** 当前值不在离线表里时它长什么样（manifest 的 `cmap_current`） */
  current?: ColormapFacts | null
  /** 换走之后脚本原来那张（manifest 的 `cmap_original`）；有它就多一格「脚本原样」 */
  original?: ColormapFacts | null
  /** 「脚本原样」那一格：清掉 override。没给就不出那一格 */
  onRestore?: () => void
  /** 这条字段收自带色标的定义：摆目录里的数值配色与自建配色 */
  acceptsDefinition?: boolean
}) {
  const [open, setOpen] = useState(false)
  const records = useProfileStore((s) => s.palettes)
  const canCreate = useProfileStore((s) => s.palettesReady)
  useEffect(() => {
    if (open && acceptsDefinition && !useProfileStore.getState().loaded) void useProfileStore.getState().load()
  }, [open, acceptsDefinition])
  const value = raw === null ? null : cmapName(raw)
  const currentFacts = cmapFactsOf(raw, engineFacts)
  // 事实只对得上名字才作数：override 刚写下、渲染还没回来的那一拍，`value` 已经是
  // 新名字而 manifest 里的事实还是上一张的，拿它画渐变条就是把上一张的色标画到
  // 新名字头上（还会把 viridis 叫成「自定义」）
  const current = currentFacts && currentFacts.name === value ? currentFacts : null
  const entries: Entry[] = []
  if (original && onRestore) {
    entries.push({
      key: '__original',
      name: original.name,
      facts: original,
      active: false,
      action: 'restore',
    })
  }
  // 当前值不在可写选项里、或引擎说它是自定义的（名字可以与选项表里的一格同名：
  // `ListedColormap([...], name="viridis")`）：它是脚本自定义的，写不进 override。
  // 摆出来是为了让用户看见「现在是这一张」，点它什么都不发生——从前这一格写出去
  // 的是 `cmap: "<自定义的名字>"`，引擎当场 ValueError。同名的那格选项照常列在
  // 下面、不标选中：选它 = 换成注册表里真正的那张。
  const mine = acceptsDefinition ? userPalettesOf(records, 'colormap') : []
  const offered: Entry[] = acceptsDefinition
    ? [
        ...mine.map((r) => ({ key: `user.${r.id}`, value: userDefinition(r), group: translate('control.cmapMine', { ns: 'inspector' }) })),
        ...COLORMAPS.map((c) => ({ key: c.id, value: definitionOf(c), group: KIND_LABEL[c.kind]() })),
      ].map((e) => ({ ...e, name: e.value.name, facts: cmapFactsOf(e.value), active: sameCmap(e.value, current?.definition), action: 'write' }))
    : []
  const listed = offered.some((e) => e.active)
  const definition = current?.definition
  const custom = Boolean(value && !definition && (!options.includes(value) || current?.custom))
  if (value && (custom || (definition && !listed))) {
    entries.push({ key: '__current', name: value, facts: current, active: true, action: 'keep' })
  }
  entries.push(...offered)
  for (const name of options) {
    const active = name === value && !custom && !definition
    entries.push({
      key: name,
      name,
      facts: active ? current : null,
      active,
      action: 'write',
      ...(acceptsDefinition ? { group: translate('control.cmapBuiltin', { ns: 'inspector' }) } : {}),
    })
  }
  // 反转要有东西可写：定义倒过来写，注册名写 `<名字>_r`；脚本自定义的两样都不是
  const reversible: CmapValue | null = !acceptsDefinition || !value ? null : (definition ?? (current?.custom ? null : value))
  const openLibrary = (view: PaletteLibraryRequest['view']) => {
    const stops = value === null ? undefined : current?.stops.length ? current.stops : registeredStops(value)
    const own = mine.find((r) => sameCmap(userDefinition(r), definition))
    usePaletteLibrary.getState().show({
      use: 'colormap',
      view,
      seed: stops && { colors: stops, discrete: current?.discrete },
      groups: [
        ...(['sequential', 'diverging', 'cyclic'] as const).map((kind) => ({
          label: KIND_LABEL[kind](),
          items: COLORMAPS.filter((c) => c.kind === kind).map((c) => ({ key: c.id, name: c.name, colors: c.stops })),
        })),
        {
          label: translate('control.cmapBuiltin', { ns: 'inspector' }),
          items: options.map((name) => ({ key: name, name, colors: registeredStops(name) ?? [] })),
        },
      ],
      current: own ? userScheme(own).id : (offered.find((e) => e.active)?.key ?? (custom || definition ? null : value)),
      onPick: (p) => {
        if ('revision' in p) return onChange(userDefinition(p))
        const c = COLORMAPS.find((x) => x.id === p.key)
        onChange(c ? definitionOf(c) : p.key)
      },
    })
  }
  const originalTag = translate('control.scriptOriginal', { ns: 'inspector' })

  return (
    <Popover
      // 弹层宽 = 触发器宽（打磨 E11）：上下相邻的「线型」「标记」此前一个 216、
      // 一个 228，两种宽度挨在一起；Select 的弹层一直是跟着触发器的
      width="trigger"
      align="start"
      open={open}
      onOpenChange={setOpen}
      trigger={
        <PickerTrigger
          ariaLabel={ariaLabel}
          mixed={value === null}
          mono={!current?.custom && !current?.definition}
          data-cmap-custom={current?.custom ? 'true' : undefined}
          textTitle={value !== null && current?.custom ? value : undefined}
          preview={
            value !== null && <GradientBar name={value} facts={current} className="w-12 shrink-0" />
          }
        >
          {value !== null && displayName(value, current)}
        </PickerTrigger>
      }
    >
      <div
        role="radiogroup"
        aria-label={ariaLabel}
        className="flex max-h-72 flex-col gap-0.5 overflow-y-auto"
      >
        {entries.map((entry, i) => {
          const label = displayName(entry.name, entry.facts)
          const name =
            entry.action === 'restore'
              ? `${accessibleName(entry.name, entry.facts)} · ${originalTag}`
              : accessibleName(entry.name, entry.facts)
          return (
            <Fragment key={entry.key}>
            {entry.group && entry.group !== entries[i - 1]?.group && (
              <div role="presentation" data-cmap-group={entry.group} className="shrink-0 px-1.5 pb-1 pt-2.5 text-xs text-ink-3 first:pt-1">
                {entry.group}
              </div>
            )}
            <button
              ref={entry.active ? showActive : undefined}
              type="button"
              role="radio"
              aria-checked={entry.active}
              aria-label={name}
              data-cmap-entry={entry.action}
              onClick={() => {
                if (entry.action === 'write') onChange(entry.value ?? entry.name)
                else if (entry.action === 'restore') onRestore?.()
                setOpen(false)
              }}
              className={cn(
                'flex h-7 shrink-0 items-center gap-2 rounded-sm border px-1.5 outline-none transition-colors',
                'focus-visible:focus-ring',
                entry.active
                  ? 'border-transparent bg-selected'
                  : 'border-transparent hover:bg-surface-hover',
              )}
            >
              <span className="flex w-3.5 shrink-0 items-center">
                {entry.active && <Check size={ICON_SIZE.xs} aria-hidden className="text-ink" />}
              </span>
              <GradientBar name={entry.name} facts={entry.facts} className="w-16 shrink-0" />
              <span
                className={cn(
                  'min-w-0 flex-1 truncate text-left text-xs text-ink',
                  // 等宽只给 matplotlib 的标识符；目录与自建配色的名字是给人看的
                  !entry.facts?.custom && !entry.value && 'font-mono',
                )}
              >
                {label}
              </span>
              {entry.action === 'restore' && (
                <span className="shrink-0 text-xs text-ink-3">{originalTag}</span>
              )}
            </button>
            </Fragment>
          )
        })}
      </div>
      {(reversible || (acceptsDefinition && canCreate)) && (
        <div className="mt-1 flex items-center gap-1 border-t border-border pt-1">
          {reversible && (
            <IconButton
              data-palette-action="reverse"
              variant="ghost"
              iconSize="sm"
              label={translate('control.cmapReverse', { ns: 'inspector' })}
              onClick={() => onChange(reverseCmap(reversible))}
            >
              <ArrowLeftRight size={ICON_SIZE.sm} />
            </IconButton>
          )}
          <span className="flex-1" />
          {canCreate && <PaletteLibraryActions onOpen={openLibrary} />}
        </div>
      )}
    </Popover>
  )
}
