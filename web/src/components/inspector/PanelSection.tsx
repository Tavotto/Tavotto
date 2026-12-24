import { useEffect, useId, useMemo, useState } from 'react'
import { useInspectorPrefs } from '@/store/inspectorPrefs'
import { useTranslation } from 'react-i18next'
import { useRenderProgress } from '@/hooks/useRenderProgress'
import {
  Crop,
  FlipHorizontal2,
  FlipVertical2,
  Link2,
  Maximize2,
  Minimize2,
  Pencil,
  Ratio,
  RotateCcw,
  Scaling,
  Unlink2,
} from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import { useExactPanelManifest, usePanelRender } from '@/store/renderStore'
import { frameSwitchAvailable, frameSwitchPatch } from '@/lib/figureFrame'
import { useCanEditPanel, useChartOpening } from '@/lib/panelEditability'
import { msg, t as translate, type UiMessage } from '@/i18n'
import { formatQuantity } from '@/i18n/format'
import { BASE_FONT_PT, effectiveDpi, effectivePt, formatCm, formatMm, round1 } from '@/lib/units'
import { cn } from '@/lib/utils'
import type { PanelInfo } from '@/lib/api'
import {
  adoptScriptFrame,
  beginCrop,
  enterElementEdit,
  fillPanels,
  finishCrop,
  fitPanels,
  replacePanelAsset,
  resetPanelCrop,
  restorePanelAspect,
  restorePanelNativeSize,
  rotatePanels,
  setPanelAspectLocked,
  setPanelOpacity,
  setPanelRasterKind,
  updateObjects,
} from '@/store/actions'
import { reasonText, statusLabel } from '@/lib/readinessText'
import { folderLabel, useAssetStore } from '@/store/assetStore'
import { useProjectReadinessStore } from '@/store/projectReadinessStore'
import { isBusyPhase, useScriptRunStore } from '@/store/scriptRunStore'
import { useUiStore } from '@/store/uiStore'
import { fastEditPanelOf, useWorkspaceStore } from '@/store/workspaceStore'
import { overrideCounts, userEditCount } from '@/lib/overrideCounts'
import { isVectorFileKind, type PanelObject, type PanelRotation } from '@/types/document'
import {
  panelAspectLocked,
  panelFullSize,
  panelRotation,
} from '@/types/document'
import { Button, IconButton } from '../ui/Button'
import { Dialog } from '../ui/Dialog'
import { Row, Section } from '../ui/Field'
import { Select, type SelectOption } from '../ui/Select'
import { SummaryRow } from '../ui/SummaryRow'
import { isRasterKind, RASTER_KINDS, type RasterKind } from '@/lib/rasterKind'
import { NumberField, TextInput } from '../ui/Input'
import { Notice, NoticeReveal } from '../ui/Notice'
import { Tip } from '../ui/Tooltip'
import { ArrangeSection } from './ArrangeSection'
import { INSPECTOR_LABEL_W } from './layout'
import { OriginalFileActions } from './OriginalFileActions'
import { GeometryGrid, GeometrySpacer, MmField } from './MmField'
import { shared } from './common'
import { MiddleEllipsis } from '../ui/MiddleEllipsis'

/** 本文件的文案：inspector:panel.*，历史标签 inspector:history.* */
const pn = (key: string, values?: Record<string, unknown>) =>
  translate(`panel.${key}`, { ns: 'inspector', ...(values ?? {}) })
const hist = (key: string): UiMessage => msg(`history.${key}`, undefined, 'inspector')

/** 多选时取值不一致返回 undefined —— 面板版，省去每处的类型断言 */
function sharedPanel<T>(objs: PanelObject[], pick: (o: PanelObject) => T): T | undefined {
  return shared(objs, (o) => pick(o as PanelObject))
}

export function PanelSection({ objs }: { objs: PanelObject[] }) {
  const one = objs.length === 1 ? objs[0] : null
  const editable = useCanEditPanel(one)
  if (!objs.length) return null

  return (
    <>
      {/* 头部之下先是进图内编辑的紧凑入口（参数化面板的核心动作），然后
          变换 → 内容适配 → 排列 → 更多 → 源文件（2026-09-13 审计 B09 的固定顺序） */}
      {one && editable && <ElementEditEntry panel={one} />}
      {one && <PanelCapabilityNote panel={one} />}
      {one && <PanelFrameNote panel={one} />}
      <GeometrySection objs={objs} />
      <ImageOpsSection objs={objs} />
      {/* 单选的排列（对齐到画布 + 层级）就在这里；多选的排列由属性页统一摆在最后 */}
      {one && <ArrangeSection count={1} />}
      {/* 唯一的「更多」——旋转 / 翻转 / 不透明度 / 替换素材 */}
      <PanelMoreSection objs={objs} />
      {/* 源文件与高级——写回 / 历史 / 质量诊断，默认折叠 */}
      <SourceSection panel={one ?? undefined} objs={objs} />
    </>
  )
}

/**
 * 「这张图为什么没有图内编辑」——**非阻塞**的一句话 + 一个入口。
 *
 * 不是错误、不是空状态：`layout_only` 的图照旧能缩放、裁剪、对齐、标注和导出，
 * 把它画成故障只会让用户去找一个并不存在的问题。所以它是一条平铺的说明，
 * 用中性底色，不带警告图标。
 *
 * 出现条件与画布上那个入口**共用同一份事实**（`PanelInfo.capability`）：
 * 状态是 editable 时什么都不显示，`capability` 缺席时也什么都不显示
 * （「这一轮还不知道」不是一种状态）。
 */
export function PanelCapabilityNote({ panel }: { panel: PanelObject }) {
  const editable = useCanEditPanel(panel)
  useTranslation('inspector')
  const cap = useAssetStore((s) => s.byId[panel.fileId]?.capability)
  const opening = useChartOpening(panel)
  const show = !editable && !opening && !!cap && cap.status !== 'editable'
  return (
    // 能力是异步到的：事后才出现的说明条不硬插，包 NoticeReveal（下面的控件顺着滑下去，不瞬间跳一格）
    <NoticeReveal open={show}>
      {cap && (
        /* 说明条只有一种皮：`ui/Notice`（2026-10-07 设计审计 §9.2：此前属性栏里四种提示框皮肤）；
           一句话（标题）+ 次要灰字（原因）+ 一个入口 */
        <Notice
          data-capability-note
          className="mx-3 mb-1.5"
          title={statusLabel(cap.status)}
          // 一行 +「详情 ›」：状态一句话在行上，原因折进详情
          detail={reasonText(cap)}
          action={
            <Button
              size="sm"
              onClick={() => useProjectReadinessStore.getState().focusPanel(panel.fileId, 'panel')}
            >
              {translate('readiness.openCenter', { ns: 'workspace' })}
            </Button>
          }
        />
      )}
    </NoticeReveal>
  )
}

/**
 * 升级前放上排版的 tight 图（ADR 0098 §三，用户 2026-09-26 选 C）：它保持着升级前按 figsize 的
 * 样子，这里说一句为什么与脚本保存的原图不同，并给一键切换（内容在排版上不动、外框变）。
 * 判据与换算都在 `lib/figureFrame`，依据是这张面板精确的 manifest——没有就不出现。
 * manifest 是异步到的，所以包 NoticeReveal：它长出来时下面的控件顺着滑下去，不瞬间跳。
 */
export function PanelFrameNote({ panel }: { panel: PanelObject }) {
  useTranslation('inspector')
  const blockedId = useId()
  const manifest = useExactPanelManifest(panel)
  const frame = frameSwitchAvailable(panel, manifest)
  // 旧裁剪与新图幅不相交：换过去什么都不剩，不给切换，说清为什么（判据只在 `frameSwitchPatch`）
  const blocked = frame ? !frameSwitchPatch(panel, frame) : false
  return (
    <NoticeReveal open={!!frame}>
      {frame && (
        <Notice
          data-frame-note
          className="mx-3 mb-1.5"
          title={pn('frameLegacyTitle')}
          // 一行 +「详情 ›」：为什么与脚本保存的原图不同折进详情；换不过去的原因必须常显（按钮 aria-describedby 指它）
          detail={pn('frameLegacyBody', {
            w: round1(frame.savefig_mm[2]),
            h: round1(frame.savefig_mm[3]),
          })}
          action={
            <Button
              size="sm"
              data-frame-adopt
              disabled={blocked}
              aria-describedby={blocked ? blockedId : undefined}
              onClick={() => {
                adoptScriptFrame(panel.id)
              }}
            >
              {pn('frameLegacyAdopt')}
            </Button>
          }
        >
          {blocked && (
            <span id={blockedId} data-frame-adopt-blocked className="block">
              {pn('frameLegacyAdoptBlocked')}
            </span>
          )}
        </Notice>
      )}
    </NoticeReveal>
  )
}

/* -------------------------------------------------------------------------- */
/*  位置与尺寸（高频，默认展开）                                                 */
/* -------------------------------------------------------------------------- */

function GeometrySection({ objs }: { objs: PanelObject[] }) {
  useTranslation('inspector')
  const ids = objs.map((o) => o.id)
  const one = objs.length === 1 ? objs[0] : null
  const locked = objs.every(panelAspectLocked)
  // 原始大小是尺寸的锚点：W/H 是当前值，缩放 % 一律相对它，不相对上一次
  const native = sharedPanel(objs, (o) => {
    // 上百毫米的图留到整数：这一格放不下「272.3 × 208.4」，精确值在悬停提示里
    const mm = (v: number) => (Math.max(o.nativeW, o.nativeH) >= 100 ? String(Math.round(v)) : formatMm(v))
    return `${mm(o.nativeW)} × ${mm(o.nativeH)}`
  })
  const scale = sharedPanel(objs, (o) => Math.round((panelFullSize(o).w / o.nativeW) * 100))
  // 单图编辑：页面、网格与参考线都已让开（workflows-and-original-spec.md），X / Y 是这张图在隐藏页面上的坐标，
  // 对用户没有意义——只在选中的正是单图编辑中那张图时不显示；加入第二张图（回到排版）后原样恢复。只读模式判据，不改文档
  const fastEditId = useWorkspaceStore(fastEditPanelOf)
  const hidePosition = one !== null && fastEditId === one.id

  const setEach = (label: UiMessage, fn: (o: PanelObject) => void) =>
    updateObjects(ids, label, (o) => {
      if (o.type === 'panel') fn(o)
    })

  /** 多个不同值时按整体偏移，保持相对位置 */
  const setAxis = (axis: 'x' | 'y', v: number) => {
    const label = hist(axis === 'x' ? 'setX' : 'setY')
    if (sharedPanel(objs, (o) => o[axis]) === undefined && objs.length > 1) {
      const min = Math.min(...objs.map((o) => o[axis]))
      setEach(label, (o) => {
        o[axis] += v - min
      })
    } else {
      setEach(label, (o) => {
        o[axis] = v
      })
    }
  }

  return (
    <Section title={pn(hidePosition ? 'geometrySizeOnly' : 'geometry')}>
      {/* X / Y 与 W / H 各占一列、单位坐在框里，中间一格只放宽高比锁
          （第一行占位）——两行的数字和单位各排成一条竖线；列宽 minmax(0,1fr)，
          窄栏里一起收窄而不是溢出（Session 2） */}
      <GeometryGrid>
        {!hidePosition && (
          <>
            <MmField
              label="X"
              historyLabel={hist('setX')}
              dataProp="panel.x"
              value={sharedPanel(objs, (o) => o.x)}
              onChange={(v) => setAxis('x', v)}
            />
            <GeometrySpacer />
            <MmField
              label="Y"
              historyLabel={hist('setY')}
              dataProp="panel.y"
              value={sharedPanel(objs, (o) => o.y)}
              onChange={(v) => setAxis('y', v)}
            />
          </>
        )}
        <MmField
          label="W"
          historyLabel={hist('setWidth')}
          min={1}
          dataProp="panel.w"
          value={sharedPanel(objs, (o) => o.w)}
          onChange={(v) =>
            setEach(hist('setWidth'), (o) => {
              const k = v / o.w
              o.w = v
              if (panelAspectLocked(o)) o.h *= k
            })
          }
        />
        {/* 锁是个小 ghost 图标钮：名字是动作，气泡讲当前状态；锁上时轻 tint */}
        <IconButton
          data-panel-aspect-lock=""
          label={pn('lockAspect')}
          tip={pn(locked ? 'aspectLocked' : 'aspectUnlocked')}
          iconSize="sm"
          active={locked}
          aria-pressed={locked}
          onClick={() => setPanelAspectLocked(ids, !locked)}
        >
          {locked ? <Link2 size={ICON_SIZE.sm} /> : <Unlink2 size={ICON_SIZE.sm} />}
        </IconButton>
        <MmField
          label="H"
          historyLabel={hist('setHeight')}
          min={1}
          value={sharedPanel(objs, (o) => o.h)}
          onChange={(v) =>
            setEach(hist('setHeight'), (o) => {
              const k = v / o.h
              o.h = v
              if (panelAspectLocked(o)) o.w *= k
            })
          }
        />
      </GeometryGrid>

      <Row className="mt-1.5" label={pn('scale')} labelWidth={INSPECTOR_LABEL_W}>
        <NumberField
          half
          value={scale ?? 100}
          mixed={scale === undefined}
          step={1}
          min={5}
          max={500}
          precision={0}
          unit="%"
          ariaLabel={pn('scale')}
          title={pn('scaleTitle')}
          onChange={(v) =>
            updateObjects(ids, hist('setPanelScale'), (o) => {
              if (o.type !== 'panel') return
              // 裁剪后仍以未裁剪的整图为缩放基准；包围盒等比缩放
              const k = (o.nativeW * (v / 100)) / panelFullSize(o).w
              o.w *= k
              o.h *= k
            })
          }
        />
        <Tip
          label={
            one
              ? pn('nativeTip', { w: formatCm(one.nativeW), h: formatCm(one.nativeH) })
              : pn('nativeTipMulti')
          }
          side="left"
        >
          {/* 原始尺寸是元数据：靠右、meta 字色，不与数字框争视线 */}
          <span className="type-meta ml-auto min-w-0 shrink truncate tabular-nums">
            {native ? pn('native', { size: native }) : pn('nativeMixed')}
          </span>
        </Tip>
      </Row>

      {/*
        「原始比例 / 原始尺寸」改的就是上面那两个数，所以它们跟着 W/H 与缩放走
        （审计 T26 验收：不混淆裁剪、原图尺寸和画布缩放）。两颗都是次级操作，
        与下面「适配」那两颗同一副：同底、同高、放得下就平分一行。
      */}
      <Row className="mt-1.5" label={pn('restore')} labelWidth={INSPECTOR_LABEL_W} align="start">
        <div className="flex min-w-0 flex-1 flex-wrap gap-1.5">
          <Tip label={pn('aspectTip')}>
            <Button data-panel-restore="aspect" variant="secondary" size="sm" className="grow basis-[calc(50%-3px)]" onClick={() => restorePanelAspect(ids)}>
              <Ratio size={ICON_SIZE.sm} className="text-ink-2" />
              {pn('aspect')}
            </Button>
          </Tip>
          <Tip label={pn('nativeSizeTip')}>
            <Button data-panel-restore="size" variant="secondary" size="sm" className="grow basis-[calc(50%-3px)]" onClick={() => restorePanelNativeSize(ids)}>
              <Scaling size={ICON_SIZE.sm} className="text-ink-2" />
              {pn('nativeSize')}
            </Button>
          </Tip>
        </div>
      </Row>
    </Section>
  )
}

/* -------------------------------------------------------------------------- */
/*  外观（折叠）：旋转 / 翻转 / 不透明度                                          */
/* -------------------------------------------------------------------------- */

function PanelMoreSection({ objs }: { objs: PanelObject[] }) {
  useTranslation('inspector')
  const open = useInspectorPrefs((s) => s.moreOpen['panel'] ?? false)
  const setOpen = useInspectorPrefs((s) => s.setMoreOpen)
  const ids = objs.map((o) => o.id)
  const rot = sharedPanel(objs, panelRotation)
  const opacity = sharedPanel(objs, (o) => Math.round((o.opacity ?? 1) * 100))
  const flipped = objs.some((o) => o.flipH || o.flipV)

  const setEach = (label: UiMessage, fn: (o: PanelObject) => void) =>
    updateObjects(ids, label, (o) => {
      if (o.type === 'panel') fn(o)
    })

  // 右边只写当前值（设计稿 A1「0° · 不透明」）：旋转角、透明度（100 = 不透明）、翻转了才补一句
  const summaryBits = [
    rot === undefined ? pn('rotationMixed') : `${rot}°`,
    opacity === undefined ? pn('opacityMixed') : opacity < 100 ? `${opacity}%` : pn('opaque'),
    flipped ? pn('flipped') : null,
  ].filter(Boolean)
  return (
    <>
      <SummaryRow
        open={open}
        onToggle={() => setOpen('panel', !open)}
        label={pn('rotateFlipOpacity')}
        value={summaryBits.join(' · ')}
        // e2e 的稳定锚点（开关按钮上）：旋转 / 翻转 / 不透明度收在这一行里
        triggerProps={{ 'data-panel-more': '' }}
      >
        <div className="flex flex-col gap-1.5">
          {/* 只有一个数字框（2026-09-11 用户反馈）：面板只能转 0 / 90 / 180 / 270，
              步进 90、写回前吸附到这四档 */}
          <Row label={translate('transform.rotation', { ns: 'inspector' })} labelWidth={INSPECTOR_LABEL_W}>
            <NumberField
              half
              value={rot ?? 0}
              mixed={rot === undefined}
              min={-360}
              max={360}
              step={90}
              precision={0}
              unit="°"
              ariaLabel={translate('transform.rotation', { ns: 'inspector' })}
              title={pn('rotationTip')}
              onChange={(v) => {
                const snapped = ((Math.round(v / 90) * 90) % 360 + 360) % 360
                rotatePanels(ids, snapped as PanelRotation)
              }}
            />
          </Row>

          <Row label={pn('flip')} labelWidth={INSPECTOR_LABEL_W}>
            {/* 两颗同高同档的开关键（secondary + active），不撑满整行；控件列放不下（en 320）时折行 */}
            <div className="flex min-w-0 flex-wrap gap-1">
              <Button
                variant="secondary"
                size="sm"
                active={sharedPanel(objs, (o) => o.flipH === true) === true}
                // e2e 的稳定锚点（不认文案）
                data-panel-flip="h"
                onClick={() =>
                  setEach(hist('flipH'), (o) => {
                    o.flipH = o.flipH ? undefined : true
                  })
                }
              >
                <FlipHorizontal2 size={ICON_SIZE.sm} />
                {pn('flipHorizontal')}
              </Button>
              <Button
                variant="secondary"
                size="sm"
                active={sharedPanel(objs, (o) => o.flipV === true) === true}
                data-panel-flip="v"
                onClick={() =>
                  setEach(hist('flipV'), (o) => {
                    o.flipV = o.flipV ? undefined : true
                  })
                }
              >
                <FlipVertical2 size={ICON_SIZE.sm} />
                {pn('flipVertical')}
              </Button>
            </div>
          </Row>

          {/* 只有数字框，不再配滑杆（2026-09-11 用户反馈） */}
          <Row label={pn('opacity')} labelWidth={INSPECTOR_LABEL_W}>
            <NumberField
              half
              ariaLabel={pn('opacity')}
              value={opacity ?? 100}
              mixed={opacity === undefined}
              min={0}
              max={100}
              step={1}
              precision={0}
              unit="%"
              onChange={(v) => setPanelOpacity(ids, v / 100)}
            />
          </Row>
        </div>
      </SummaryRow>

      {/* 「换一张图」是动作不是设置：移进标题行的 ⋯ 菜单（IdentityHeader，2026-10-16 UI 2.0 §07） */}
    </>
  )
}

/* -------------------------------------------------------------------------- */
/*  图片（折叠）：裁剪 / 适配 / 替换素材                                          */
/* -------------------------------------------------------------------------- */

function ImageOpsSection({ objs }: { objs: PanelObject[] }) {
  useTranslation('inspector')
  const ids = objs.map((o) => o.id)
  const cropTargetId = useUiStore((s) => s.cropTargetId)
  const one = objs.length === 1 ? objs[0] : null
  const cropped = objs.some((o) => o.crop)
  const cropping = !!one && cropTargetId === one.id

  return (
    /*
      「图片适配」只管一件事：这张图怎么摆进它的框里——取景（裁剪）、整图放进去
      （完整放入）、把框填满（填满框）。改框本身大小的两颗（原始比例 / 原始尺寸）
      已经跟着 W/H 搬到位置与尺寸那一组（审计 T26）。
    */
    <Section title={pn('image')}>
      {/* 裁剪是进出的模式，完整放入 / 填满框是两个一次性的摆法命令——不是三颗同权重的
          大钮排一行（2026-09-15 打磨批次 C，L3）：模式一行、命令一行，标签列与位置组对齐 */}
      <Row label={pn('cropRow')} labelWidth={INSPECTOR_LABEL_W}>
        <Tip label={pn('cropTip')}>
          <Button
            variant="secondary"
            size="sm"
            disabled={!one}
            active={cropping}
            data-crop-toggle
            onClick={() => {
              if (!one) return
              if (cropping) finishCrop()
              else beginCrop(one.id)
            }}
          >
            <Crop size={ICON_SIZE.sm} className={cropping ? undefined : 'text-ink-2'} />
            {pn(cropping ? 'cropDone' : 'crop')}
          </Button>
        </Tip>
      </Row>
      <Row className="mt-1.5" label={pn('fitRow')} labelWidth={INSPECTOR_LABEL_W} align="start">
        {/* 两颗放得下就平分一行；外语文字长，放不下时换行，不让字溢出按钮 */}
        <div className="flex min-w-0 flex-1 flex-wrap gap-1.5">
        <Tip label={pn('fitTip')}>
          <Button variant="secondary" size="sm" className="grow basis-[calc(50%-3px)]" onClick={() => fitPanels(ids)}>
            <Minimize2 size={ICON_SIZE.sm} className="text-ink-2" />
            {pn('fit')}
          </Button>
        </Tip>
        <Tip label={pn('fillTip')}>
          <Button variant="secondary" size="sm" className="grow basis-[calc(50%-3px)]" onClick={() => fillPanels(ids)}>
            <Maximize2 size={ICON_SIZE.sm} className="text-ink-2" />
            {pn('fill')}
          </Button>
        </Tip>
        </div>
      </Row>
      {cropped && (
        <div className="mt-1 flex justify-end">
          <Tip label={pn('resetCropTip')}>
            <Button variant="ghost" size="sm" onClick={() => resetPanelCrop(ids)}>
              <RotateCcw size={ICON_SIZE.sm} className="text-ink-2" />
              {pn('resetCrop')}
            </Button>
          </Tip>
        </div>
      )}
    </Section>
  )
}

/* -------------------------------------------------------------------------- */
/*  诊断（折叠，摘要常显）：等效字号 / 等效 DPI                                   */
/* -------------------------------------------------------------------------- */

interface Quality {
  id: string
  label: string
  value: string
  hint: string
  bad: boolean
  /** 位图面板：值右侧放「图的种类」下拉（ADR 0227）；矢量面板没有 */
  raster?: PanelObject
}

export function qualityOf(o: PanelObject): Quality {
  const fullW = panelFullSize(o).w
  if (isVectorFileKind(o.fileKind)) {
    const pt = effectivePt(fullW, o.nativeW)
    const bad = pt < 6
    return {
      id: o.id,
      bad,
      label: pn('effectivePt'),
      value: formatQuantity(round1(pt), 'pt'),
      hint: pn(bad ? 'ptHintBad' : 'ptHint', {
        base: BASE_FONT_PT,
        scale: Math.round((fullW / o.nativeW) * 100),
      }),
    }
  }
  const dpi = effectiveDpi(o.pxW ?? 0, fullW)
  const bad = dpi > 0 && dpi < 300
  return {
    id: o.id,
    bad,
    label: pn('effectiveDpi'),
    value: dpi ? `${dpi} dpi` : pn('unknown'),
    hint: pn(bad ? 'dpiHintBad' : 'dpiHint'),
    raster: o,
  }
}

/**
 * 位图面板的「图的种类」：未确认 = 自动（后端 `raster_kind` 的结果，只读素材条目，前端不算像素），
 * 写「看起来是…」；用户确认后去掉「看起来」。缺席（还没算完）与 `unknown`（判不出）都显示「图的种类」。
 * 这一期只记录用户的选择，预检 / 导出都不读它。
 */
export function RasterKindSelect({ panel }: { panel: PanelObject }) {
  useTranslation('inspector')
  const seen = useAssetStore((s) => s.byId[panel.fileId]?.raster_kind?.status)
  const auto = isRasterKind(seen) ? seen : null
  const confirmed = isRasterKind(panel.rasterKind) ? panel.rasterKind : null
  const autoName = auto ? pn(`rasterKindName.${auto}`) : null
  const options: SelectOption<'auto' | RasterKind>[] = [
    {
      value: 'auto',
      // 「自动」后面跟次级浅色的识别结果；没有结果只写「自动」
      label: autoName ? (
        <>
          {pn('rasterKindAuto')}
          <span className="text-ink-3"> · {autoName}</span>
        </>
      ) : (
        pn('rasterKindAuto')
      ),
    },
    // 「自动」与具体图类之间一条 1px 淡线，不加小标题
    ...RASTER_KINDS.map((k, i) => ({
      value: k,
      label: pn(`rasterKindName.${k}`),
      rowClass: i === 0 ? 'mt-1.5 before:absolute before:inset-x-1 before:-top-1 before:h-px before:bg-border/50' : undefined,
    })),
  ]
  return (
    <Select
      value={confirmed ?? 'auto'}
      onChange={(v) => setPanelRasterKind(panel.id, v === 'auto' ? null : v)}
      options={options}
      triggerLabel={confirmed ? pn(`rasterKindName.${confirmed}`) : auto ? pn(`rasterKindLooks.${auto}`) : pn('rasterKind')}
      ariaLabel={pn('rasterKind')}
      title={pn('rasterKindTip')}
      contentAlign="end"
      // 行内轻触发器：默认无底无框，悬停 / 打开才浮一层暖灰底（打开时不画 accent 边，键盘聚焦环仍在）；
      // 自动识别的结果用次级字色，用户确认后提深一档
      className={cn(
        'h-6 w-auto min-w-0 max-w-full shrink-0 gap-1 border-transparent bg-transparent px-1.5 hover:border-transparent hover:bg-surface-hover',
        'data-[state=open]:border-transparent data-[state=open]:bg-surface-hover',
        confirmed ? 'text-ink' : 'text-ink-2',
      )}
    />
  )
}

function PanelQuality({ objs }: { objs: PanelObject[] }) {
  useTranslation('inspector')
  // 算不出 DPI（没有像素尺寸，如脚本直接生成的图）就不占一行写「未知」
  const items = objs.slice(0, 4).map(qualityOf).filter((q) => !q.raster || effectiveDpi(q.raster.pxW ?? 0, panelFullSize(q.raster).w) > 0)
  if (!items.length) return null

  return (
    /* 只读值不套容器（第八节）、状态区不是卡片（十三节）：普通的一行——标签列 +
       type-number 的值，`bad` 只换字色，不铺 surface-2 / danger-surface（打磨 O1） */
    <div className="mt-4 flex flex-col gap-1.5">
      <p className="-mb-0.5 flex h-4 items-center type-section">{pn('diagnostics')}</p>
      {items.map((q) =>
        q.raster ? (
          /* 位图行：提示只包标签和数值；下拉在行尾右对齐，菜单打开时不出提示（它不在 Tip 里） */
          <Row
            key={q.id}
            labelWidth={INSPECTOR_LABEL_W}
            label={
              <Tip label={q.hint} side="left">
                <span>{q.label}</span>
              </Tip>
            }
          >
            {/* 右缘越过状态槽（w-5 + gap），与「层级 >」那几行的箭头对齐 */}
            <div className="flex w-[calc(100%+1.5rem)] shrink-0 items-center justify-between gap-2">
              <Tip label={q.hint} side="left">
                <span className={cn('type-number', q.bad ? 'text-danger' : 'text-ink')}>{q.value}</span>
              </Tip>
              <RasterKindSelect panel={q.raster} />
            </div>
          </Row>
        ) : (
          <Tip key={q.id} label={q.hint} side="left">
            <div>
              <Row label={q.label} labelWidth={INSPECTOR_LABEL_W}>
                <span className={cn('type-number', q.bad ? 'text-danger' : 'text-ink')}>{q.value}</span>
              </Row>
            </div>
          </Tip>
        ),
      )}
      {objs.length > 4 && (
        <p className="text-xs text-ink-3">{pn('morePanels', { count: objs.length - 4 })}</p>
      )}
    </div>
  )
}

/* -------------------------------------------------------------------------- */
/*  替换素材                                                                   */
/* -------------------------------------------------------------------------- */

export function ReplaceAssetDialog({
  panel,
  open,
  onOpenChange,
}: {
  panel: PanelObject
  open: boolean
  onOpenChange: (v: boolean) => void
}) {
  useTranslation('inspector')
  const panels = useAssetStore((s) => s.panels)
  const loaded = useAssetStore((s) => s.loaded)
  const loading = useAssetStore((s) => s.loading)
  const [q, setQ] = useState('')

  useEffect(() => {
    if (open && !loaded && !loading) void useAssetStore.getState().load()
  }, [open, loaded, loading])

  const list = useMemo(() => {
    const k = q.trim().toLowerCase()
    return panels.filter((p) => !k || (p.name + p.id).toLowerCase().includes(k))
  }, [panels, q])

  const pick = async (info: PanelInfo) => {
    if (await replacePanelAsset(panel.id, info)) onOpenChange(false)
  }

  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title={pn('replaceTitle')}
      description={pn('replaceDescription')}
      size="md"
    >
      <TextInput
        autoFocus
        value={q}
        placeholder={pn('searchAssets')}
        onChange={(e) => setQ(e.target.value)}
        onKeyDown={(e) => e.stopPropagation()}
      />
      <div className="mt-2 max-h-[46vh] overflow-y-auto">
        {loading && !panels.length && (
          <p className="py-4 text-center text-xs text-ink-3">{pn('loading')}</p>
        )}
        {!loading && !list.length && (
          <p className="py-4 text-center text-xs text-ink-3">{pn('noAssetMatch')}</p>
        )}
        <ul>
          {list.map((info) => (
            <li key={info.id}>
              <button
                type="button"
                disabled={info.id === panel.fileId}
                onClick={() => void pick(info)}
                className={cn(
                  'flex w-full items-center gap-2 rounded-sm px-1.5 py-1 text-left',
                  'hover:bg-surface-hover disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-transparent',
                )}
              >
                <span className="min-w-0 flex-1 truncate text-xs text-ink" title={info.id}>
                  {info.name}
                </span>
                <span className="shrink-0 text-xs text-ink-3">{folderLabel(info.folder)}</span>
                <span className="shrink-0 text-xs tabular-nums text-ink-3">
                  {translate('measure.cmSize', {
                    w: formatCm(info.native_w_mm),
                    h: formatCm(info.native_h_mm),
                  })}
                </span>
                {info.id === panel.fileId && (
                  <span className="shrink-0 text-xs text-ink-3">{pn('currentAsset')}</span>
                )}
              </button>
            </li>
          ))}
        </ul>
      </div>
    </Dialog>
  )
}

/* -------------------------------------------------------------------------- */
/*  图内编辑入口（核心动作） + 源文件（折叠，涉及磁盘写入）                        */
/* -------------------------------------------------------------------------- */

/**
 * 可参数化面板：进入图内编辑的入口 + 引擎状态。
 *
 * 它是头部的延伸，不是一个分组：此前这里是「图内元素」小标题 + 一颗撑满整栏的
 * 「编辑图内元素」——标题与按钮说的是同一件事（2026-09-13 审计 B09）。现在只有
 * 那颗按钮，整行宽，「n 项已修改」居中放在它下面。
 */
function ElementEditEntry({ panel }: { panel: PanelObject }) {
  useTranslation('inspector')
  const render = usePanelRender(panel)
  const editing = useUiStore((s) => s.elementPanelId === panel.id)
  // 构建中不说「脚本已更新」：这次构建正在把它刷新掉（首次构建的进度在左栏「正在准备图」里说，这里不重复）
  const { active: building } = useRenderProgress(panel.fileId, render?.status === 'rendering', pn('building'))
  const staleShown = !!render?.stale && !(building && !editing)
  // 图源脚本缺失时重建必然失败：此时说「脚本已更新」是错的，改说找不到脚本（短句，只说文件名，QA-WIN-48）
  const cap = useAssetStore((s) => s.byId[panel.fileId]?.capability)
  const sourceMissing = cap?.status === 'source_missing' || render?.code === 'script_not_found'
  const missingScript = (cap?.status === 'source_missing' ? cap.script : null) || panel.source?.script || panel.script || ''
  const missingName = missingScript.split(/[\\/]/).pop() ?? ''
  const staleText = sourceMissing
    ? missingName
      ? pn('staleSourceMissing', { script: missingName })
      : pn('staleSourceMissingNoName')
    : pn('staleScript')
  // 「整张图改了几项」与两颗恢复按钮上的数字是同一件事（审计 T32）：
  // 各自 `panel.overrides.length` 一遍就是同一条判据的两份实现
  const overrides = overrideCounts(panel.overrides, null).figure
  return (
    // pb-4 不能再缩：下面那行「脚本已更新」（2 + 12px）就浮在这段内边距里，pb-3 会盖到下一节
    <Section className="pb-4">
      <div className="flex flex-col gap-1.5">
        {/*
          进图内编辑是导航动作，**不能**绑渲染状态：进去本来就不依赖上一次渲染
          完成，而 renderStore 的 busy 一旦因为某次 fetch 没 settle 卡住，
          status 会永远停在 rendering，按钮就被永久 disable，用户连退路都没有。
          构建进度改用下面那行非阻塞提示表达。
        */}
        <Button
          variant="secondary"
          size="sm"
          // 整行宽（2026-09-30 重设计）：选中一张图时，属性栏第一件事就是「进去改」
          className="w-full min-w-0 justify-center"
          active={editing}
          onClick={() => {
            if (editing) {
              useUiStore.getState().setElementPanel(null)
              return
            }
            enterElementEdit(panel.id)
            // 这颗按钮随属性页切换整个被卸载，焦点会摔到 body——键盘用户
            // 失去落点（WebKit 里顺序导航就此失灵，issue #37 实测）。把焦点
            // 交给编辑态里语义对应的「返回画布」按钮（上下文栏，唯一的退出入口）。
            requestAnimationFrame(() => {
              document.querySelector<HTMLElement>('[data-exit-element-edit]')?.focus()
            })
          }}
        >
          <Pencil size={ICON_SIZE.sm} />
          {pn(editing ? 'exitElementEdit' : 'editElements')}
        </Button>
        {overrides > 0 && (
          <Tip label={pn('overrideCount', { count: overrides })}>
            <span data-override-badge className="type-meta flex justify-center tabular-nums text-ink-3">
              {translate('element.modifiedCount', { ns: 'inspector', count: overrides })}
            </span>
          </Tip>
        )}
      </div>

      {/* 「脚本已更新 / 找不到脚本」一行（2026-11-27：构建中 / 冷启动的进度不再在这里重复——画布上的角标与左栏元素树
          已经在说，用户嫌按钮下面闪出一行小字难看）。足迹为 0：浮在节的下内边距里，只改可见性、不插拔节点，
          渲染回包时不把下方控件挪位；一行、超出截断（完整文案在 title，Codex #1110 P2） */}
      <div data-panel-engine-status className="relative grid h-0 grid-cols-[minmax(0,1fr)]">
        <p
          data-panel-engine-message="stale"
          aria-hidden={!staleShown}
          title={staleShown ? staleText : undefined}
          className={cn(
            'col-start-1 row-start-1 mt-0.5 block h-3 truncate text-xs leading-3',
            'text-ink-2',
            !staleShown && 'invisible',
          )}
        >
          {staleText}
        </p>
      </div>
    </Section>
  )
}

/**
 * 源文件组：唯一会触碰磁盘上原始文件的入口。
 * 写回不要求正处于图内编辑：退出编辑后选中面板，同样能把修改同步回原图。
 */
export function SourceSection({
  panel,
  objs,
}: {
  panel?: PanelObject
  objs: PanelObject[]
}) {
  useTranslation('inspector')
  const open = useInspectorPrefs((s) => s.advancedOpen['panel'] ?? false)
  const setOpen = useInspectorPrefs((s) => s.setAdvancedOpen)
  const overrides = panel ? userEditCount(panel.overrides) : 0
  const runtime = panel?.fileKind === 'runtime'
  if (!panel?.script && !objs.length) return null
  // 收起时右边写当前值：脚本文件名（mono、ink-3；被截断时 title 给完整路径）——「属性 = 值」的一张表，
  // 不再是一行光秃秃的 ›（2026-10-16 UI 2.0 §07）
  const script = panel ? (panel.source?.script ?? panel.script ?? '') : ''
  return (
    <SummaryRow
      label={pn('sourceAdvanced')}
      open={open}
      onToggle={() => setOpen('panel', !open)}
      value={
        script ? (
          <span data-source-script title={script} className="min-w-0 font-mono text-xs">
            <MiddleEllipsis text={script.split(/[\\/]/).pop() ?? script} title={false} />
          </span>
        ) : undefined
      }
    >
      {panel?.script && runtime && <RuntimeSourceArea panel={panel} />}
      {(panel?.script || panel?.figureOrigin) && !runtime && (
        <>
          {/* 两页同一份动作行（打磨 O2） */}
          <OriginalFileActions panel={panel} />
          {overrides > 0 && (
            <p className="mt-1.5 text-xs text-ink-3">
              {pn('overrideCount', { count: overrides })}
            </p>
          )}
          {/* 「写回会覆盖原件、留有备份」这句删了（打磨 L7）：写回确认框里已经讲全
              （`UpdateSourceButton` 的 WriteBackDialog），这里是常驻说明 */}
        </>
      )}
      <PanelQuality objs={objs} />
    </SummaryRow>
  )
}

/**
 * runtime 面板（ADR 0013）的「源文件」区：没有原始图文件，所以不给写回，
 * 只给它真正支持的动作（重新运行）。写回的硬拒绝在后端
 * （runtime_asset_has_no_original_artifact），这里的缺席只是礼貌；
 * 「写回成功」在这条路径上结构性不可能出现。
 */
function RuntimeSourceArea({ panel }: { panel: PanelObject }) {
  useTranslation('inspector')
  const script = panel.source?.script ?? panel.script ?? ''
  const run = useScriptRunStore((s) => (script ? s.byScript[script] : undefined))
  const busy = !!run && isBusyPhase(run.phase)
  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex items-center gap-1.5">
        <MiddleEllipsis text={script} kind="path" className="flex-1 font-mono text-xs text-ink-3" />
        <Button
          variant="secondary"
          size="sm"
          className="shrink-0"
          disabled={!script || busy}
          onClick={() => void useScriptRunStore.getState().run(script)}
        >
          <RotateCcw size={ICON_SIZE.sm} className={cn(busy && 'animate-spin')} />
          {translate(`scripts.${busy ? 'running' : 'rerun'}`, { ns: 'workspace' })}
        </Button>
      </div>
    </div>
  )
}
