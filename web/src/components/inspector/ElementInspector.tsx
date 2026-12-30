import { isEdited, isFontPartEdited } from '@/lib/overrideCounts'
import { Dialog } from '../ui/Dialog'
import { GradientStopsField, gradientPayload, readGradientWithFact } from './controls/GradientStopsField'
import { EmptyState } from '../ui/EmptyState'
import { structuralParent } from './roles/hierarchy'
import { artifactBackgroundOriginal } from '@/lib/artifactValidation'
import { Fragment, useCallback, useRef, useState, type ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import {
  AlignCenterHorizontal,
  AlignCenterVertical,
  AlignEndHorizontal,
  AlignEndVertical,
  AlignHorizontalDistributeCenter,
  AlignStartHorizontal,
  AlignStartVertical,
  AlignVerticalDistributeCenter,
  ChevronRight,
  Link2,
  MoveDown,
  MoveHorizontal,
  MoveUp,
  MoveVertical,
  RotateCcw,
} from '@/components/ui/icons'
import { ICON_SIZE } from '@/components/ui/Icon'
import type { AlignMode } from '@/lib/geometry'
import { formatMessage, msg, t as translate, type UiMessage } from '@/i18n'
import { ENVIRONMENT_CODES } from '@/lib/api'
import type { EditableField, Manifest, ManifestElement, MarkerShape } from '@/lib/api'
import { requestRender } from '@/store/renderScheduler'
import { takeCopyFocusSkip } from '@/store/figureCopySelect'
import { useQuickEdit } from '@/canvas/quickEditStore'
import { formatNumberList, parseNumberList } from '@/lib/numberList'
import { isStaleIdentityOverride } from '@/lib/overrideIdentity'
import { cn } from '@/lib/utils'
import {
  centerInFigure,
  fracToMm,
  mmToFrac,
  round4,
  scaleGroupAbout,
  type Rect4,
} from '@/lib/axesLayout'
import {
  alignEntries,
  annotationAlignEntries,
  GEOMETRY_WRITE_PROPS,
  geomTarget,
  groupBlockedMessage,
  groupOf,
  groupPatches,
  type Group,
  isAnnotationEntry,
  type MixedEntry,
  positionOf,
  type AlignEntry,
} from '@/lib/elementGeom'
import {
  applyTickSidePlan,
  resolveArtifactBackground,
  isSharedValueEdited,
  readPanelOverride,
  clearOverride,
  clearOverrides,
  detachLegendEntry,
  disableTextEffect,
  setLegendPlacement,
  setColormapOverride,
  setColormapOverrides,
  setOverride,
  setOverrides,
  setFigureFontChoice,
  unhideElement,
} from '@/store/actions'
import { readAxesTickModel, type SidePlan } from '@/lib/tickSides'
import { useDocumentStore } from '@/store/documentStore'
import { previewStyle } from '@/store/svgPreviewStore'
import { PALETTE_PROP, barColorGroups, editableLookup, pagePtLens } from '@/lib/stylePresets'
import { paletteUi } from '@/lib/paletteUi'
import { revealPaletteSection } from '@/components/left/revealPaletteSection'
import { canPreviewStyle } from '@/lib/svgStyle'
import { hasActivePointerGesture } from '@/store/gestureCoordinator'
import { useInteractionStore } from '@/store/interactionStore'
import { useSelectionStore } from '@/store/selectionStore'
import { renderKeyOf, useExactPanelManifest, usePanelInspectorManifest, usePanelRender } from '@/store/renderStore'
import { useUiStore } from '@/store/uiStore'
import { DependencyRepairCard } from '@/components/DependencyRepairCard'
import {
  DependencyPrepareButton,
  MissingInputButton,
  WorkdirChooseButton,
  WorkdirSuggestion,
} from '@/components/WorkdirRow'
import {
  DEPENDENCY_PREPARATION_CODE,
  WORKDIR_CODES,
  WORKDIR_CONFIRMATION_CODE,
  type DependencyPreparationOffer,
  type MissingInputOffer,
  type WorkdirConfirmation,
} from '@/lib/api'
import {
  EngineEnvironmentCard,
  MissingDependencyCard,
} from '@/components/EngineEnvironmentCard'
import type { PanelObject } from '@/types/document'
import {
  engineLabel,
  engineUnit,
  groupLabel,
  groupRank,
  optionLabel,
  fontFamilyOptionLabel,
  propLabel,
  roleName,
  unsupportedOf,
} from './roles/registry'
import { Button } from '../ui/Button'
import { GroupHead } from './GroupHead'
import { GroupToggle } from './GroupToggle'
import { INSPECTOR_CONTROL_X, INSPECTOR_HALF, INSPECTOR_LABEL_W } from './layout'
import { OriginalFileActions } from './OriginalFileActions'
import { ScriptRelinkAction } from './ScriptRelinkAction'
import { useAssetStore } from '@/store/assetStore'
import { Grid2, Reveal, Row, Section } from '../ui/Field'
import { SummaryRow } from '../ui/SummaryRow'
import { Notice } from '../ui/Notice'
import { ColorField, NumberField, TextInput } from '../ui/Input'
import { RichTextField } from '../ui/RichTextField'
import { Select } from '../ui/Select'
import { ErrorKindRow } from './ErrorKindRow'
import { Toggle } from '../ui/Toggle'
import { Tip } from '../ui/Tooltip'
import { useFieldGesture } from './elementWrite'
import {
  absentAppearance,
  controlKindOf,
  fieldHintKey,
  isPercentField,
  pairedProp,
  presentFields,
  primaryGroupHeads,
} from './presentation/registry'
import { foldValue, moreValue, valueText, type FoldReader } from './presentation/foldSummary'
import type { PresentedField, PresentedFold } from './presentation/types'
import { cjkFontShortName } from './controls/fontShortName'
import { ArrowStylePicker } from './controls/ArrowPickers'
import { ColormapPicker } from './controls/ColormapPicker'
import { cmapFactsOf, cmapName, isCmapDefinition } from '@/lib/palette/colormapValue'
import { colormapAliasGids } from '@/lib/colormapAlias'
import { propertyPathOf, withMachineFamilies } from '@/lib/typography'
import { ColorbarExtendPicker, ColorbarOrientationPicker } from './controls/ColorbarPickers'
import { ProjectionPicker } from './controls/ProjectionPicker'
import { ViewAngleDiagram } from './controls/ViewAngleDiagram'
import { EffectToggle } from './controls/EffectToggle'
import { FOLLOW_EDGE, HatchColorField, hasFollowEdge, hatchColorReading } from './controls/HatchColorField'
import { HatchPicker } from './controls/HatchPicker'
import { LegendBindingControl } from './controls/LegendBindingControl'
import { LegendPositionPicker } from './controls/LegendPositionPicker'
import { LineStylePicker } from './controls/LineStylePicker'
import { MarkerPicker } from './controls/MarkerPicker'
import {
  TICK_SPINE_PROPS,
  TickAndSpineDiagram,
  type TickSpineAdapter,
} from './controls/TickAndSpineDiagram'
import { TICK_CARD_PROPS, TickMinorBlock, TickTaskCard } from './controls/TickTaskCard'
import { AspectControl, aspectModeOf } from './controls/AspectControl'
import {
  ErrorBarDiagram,
  isErrorBarSegment,
  type ErrorBarSegment,
} from './controls/ErrorBarDiagram'
import { PercentField } from './controls/PercentField'
import { SPINE_FRAME_PROPS, SpineFrameCard } from './controls/SpineFrameCard'
import {
  axisTickState,
  tickElementOf,
  tickHostOf,
  useTickAxisAdapter,
  type TickAxis,
} from './tickAdapter'
import { useElementWriter } from './elementWrite'
import { markerFollows } from '@/lib/markerFollows'
import { TypographyControls } from './controls/TypographyControls'
import { freshMarkerShape } from './pendingGlyph'
import { fieldMixed, fieldOverride, isTextLikeSelection } from './textStyleModel'
import { FIGURE_TEXT_BATCH_PROPS, useFigureTypography } from './typographyAdapter'
import { fontFamilySelectModel } from './controls/fontFamilySelect'
import { alignSelectedPanelElements } from '@/store/alignAction'
import { useInspectorPrefs } from '@/store/inspectorPrefs'
import { useLocateReveal } from './useLocateReveal'
import { TextCaseMenu } from './TextActions'
import { figureTextCodec } from '@/lib/richEditor'
import { figureMathFamily, mathFontFollow } from '@/lib/figureMathFont'
import { hasTextStyleBar, TextStyleBar, TEXT_BAR_PROPS } from './TextStyleBar'
import { LEGEND_CARD_PROPS, LegendCard } from './LegendCard'
import { LEGEND_SPACING_PROPS, LegendSpacingCard } from './controls/LegendSpacingCard'
import { ColorScaleLink } from './ColorScaleLink'
import { ResetChip, ResetPairChip, labeledWithState } from './controls/textRows'
import {
  LEGEND_ANCHOR_PROP,
  LEGEND_PLACEMENT_PROPS,
  legendAnchorRange,
  legendEntryElements,
  legendPlacementOf,
  toLegendAnchor,
  type LegendAnchor,
} from '@/lib/legendModel'
import { mergeUnsupported, unsupportedReason, UnsupportedProps } from './UnsupportedProps'
import { effectiveOverride, isEffectiveOverrideAt } from '@/lib/effectiveOverride'
import { figureFontChoice, figurePrimaryValue } from '@/lib/figureFontChoice'
import { patchBoundsOf } from '@/lib/patchResize'
import { PatchSizeControls } from './PatchSizeControls'
import { useRenderProgress } from '@/hooks/useRenderProgress'
import { MiddleEllipsis } from '../ui/MiddleEllipsis'
import { useFailureCardCovers } from '../RenderFailureCard'

/** 本文件的文案都在 inspector:element.* 下 */
const el = (key: string, values?: Record<string, unknown>) =>
  translate(`element.${key}`, { ns: 'inspector', ...(values ?? {}) })
const elMsg = (key: string, values?: Record<string, unknown>) =>
  msg(`element.${key}`, values, 'inspector')

function ElementBuildMessage({ fileId, rendering }: { fileId: string; rendering: boolean }) {
  const progress = useRenderProgress(fileId, rendering, el('building'))
  // 首次构建的进度在左栏「正在准备图」里说一次，属性栏只留下面的「源文件」一行，不重复长句
  if (progress.active && progress.first) return null
  return <p
    data-element-building={progress.active || undefined}
    data-render-progress={progress.active ? progress.phase : undefined}
    className="text-xs text-ink-3"
  >
    <span className={cn(progress.active && 'text-shimmer')}>
      {progress.active ? progress.text : el('waiting')}
    </span>
  </p>
}

/**
 * 图内元素编辑器。**能力**完全由 manifest.editable 决定；**版面**由展示注册表
 * 决定（presentation/registry）：primary 永远展开，「更多」是唯一的中频折叠区
 * （展开状态按角色持久化），「源文件与高级」收纳写回/历史/诊断与低频字段。
 */
/** Enter / Esc 提交图内文字：失焦即结束编辑事务（与画布文字同一契约） */
const blurActive = () => {
  const ae = document.activeElement
  if (ae instanceof HTMLElement) ae.blur()
  return true
}

export function ElementInspector({ panel }: { panel: PanelObject }) {
  useTranslation('inspector')
  const render = usePanelRender(panel)
  const selectedGids = useUiStore((s) => s.selectedGids)
  // 显示用：列元素、认 role、画角标。可能来自上一版（画布也正显示那一版）
  const manifest = usePanelInspectorManifest(panel) ?? undefined
  const failureCardCovers = useFailureCardCovers(panel.id)
  /**
   * 几何权威：只有它能喂给对齐、成组缩放、孤儿判定这些**写几何**的地方。
   * null = 这一版还没画出来（改完字号的那 600ms、脚本刚变过），此时那些
   * 入口一律置灰并说明原因，绝不拿上一版的墨迹框硬算（issue #131）。
   */
  const exactManifest = useExactPanelManifest(panel)
  const selected = manifest
    ? selectedGids
        .map((g) => manifest.elements.find((e) => e.gid === g))
        .filter((e): e is ManifestElement => !!e)
    : []
  const picked = selected.at(-1) ?? manifest?.elements.find((e) => e.gid === 'figure') ?? null
  // 色条轴本身没什么可调的，用户想改的是色条：直接换成它的色条元素
  const element =
    picked?.is_colorbar && picked.colorbar_gid
      ? (manifest?.elements.find((e) => e.gid === picked.colorbar_gid) ?? picked)
      : picked
  // shift 加选进来的画布标注（文字/箭头/形状）：与图内元素混排对齐
  const selIds = useSelectionStore((s) => s.ids)
  const docObjects = useDocumentStore((s) => s.doc.objects)
  const annotations = docObjects.filter(
    (o) => selIds.includes(o.id) && (o.type === 'text' || o.type === 'arrow' || o.type === 'shape' || o.type === 'path' || o.type === 'pathText'),
  )
  const annEntries = annotationAlignEntries(panel, annotations)
  /**
   * 权威没就位时选区还在（selectedGids 不清空），但算不出条目。工具条仍要
   * 出现——凭空消失会让用户以为「多选对齐这个功能没了」——只是整排置灰并
   * 说明正在同步。条数按选中的可对齐元素数估，只用于标题文案。
   */
  const syncing =
    !exactManifest && (selected.length > 1 || (selected.length >= 1 && annEntries.length >= 1))
  /**
   * 单选一个**有几何可改**的元素（子图 / 位图代理）时，权威缺席同样不能放行：
   * `AxesSizeMm` 与 editable 里的 `position` 都会拿 manifest 的初值起算，
   * 那份要是上一版的，改尺寸/居中/填数就是把旧几何写成新的。
   * 这条与多选那条分开写：多选走对齐工具条，单选走普通表单，两边的收法不同。
   */
  const patchSizeAvailable = !!element && !!patchBoundsOf(element)
  const singleGeomSyncing = !exactManifest && (!!picked?.resizable || patchSizeAvailable)
  // 多选 → 出对齐工具条，替代单元素表单。位图会归并到宿主子图，
  // 归并后只剩一个几何目标时就没什么可对齐的，仍走单元素表单。
  // 画布标注加进来后与元素同框排版（元素写 override，标注改画布位置）。
  const entries =
    exactManifest && selected.length
      ? alignEntries(panel, exactManifest, selectedGids)
      : []
  const mixed: MixedEntry[] = [...entries, ...annEntries]
  const alignGroup = mixed.length > 1 ? mixed : null
  /**
   * 混排选区里有画布标注时，**两种批量样式都不给**。
   *
   * 两个批量写入器都只写 manifest override（`setOverrides`），标注是文档对象、
   * 走 `updateObjects`——混排时点一次加粗只会改到选中的一部分，而对齐区
   * 明明写着「已选 3 个元素」。这种「改了一半、还不说」正是 web/AGENTS.md
   * 混排对齐那条要求「同一次 commit」的理由（#142 评审 P2）。
   *
   * 跨 writer 的原子写入是延后项（见 docs/ux/UX_CONSISTENCY_PASS.md §8），
   * 在它做出来之前，**宁可不给这个入口**：对齐照旧可用，样式回到单选去改。
   *
   * 判据放在两处的共同上游：`batch`（同角色公共字段）与 `styleBatch`
   * （跨角色文字样式）是同一个形状的两个消费点，只修一个等于没修。
   */
  const mixedWithAnnotations = annotations.length > 0
  // 多选同一种角色 → 批量改公共属性（文字全部调字号、曲线全部换色…）
  const batch =
    !mixedWithAnnotations &&
    selected.length > 1 &&
    selected.every((e) => e.role === selected[0].role)
      ? selected
      : null
  /**
   * 跨角色的**文字样式**批量。与 `batch`（同角色公共字段）和 `alignGroup`
   * （几何对齐）是三个独立概念，可以同时成立：
   *
   *   * 图标题 + X/Y 轴标题 → styleBatch 有、batch 没有（角色不同）；
   *   * 两个轴标题          → 两个都有（样式行在上，其余公共字段在下）；
   *   * 两条曲线            → 只有 batch。
   *
   * 「已经进入对齐模式」**不再是**「不能改公共样式」的理由——旧代码里
   * alignGroup 一出现就把整个属性区换掉，多选三条文字后连字号都改不了。
   */
  const styleBatch =
    !mixedWithAnnotations && isTextLikeSelection(selected) ? selected : null

  // 展示分桶：文字工具条覆盖的属性、刻度任务卡吃掉的字段都让出来
  // （同一属性不出两套控件）。刻度组页上被卡承接的是方向 / 次刻度 / 长宽——
  // 主刻度模式、间距、格式、次刻度定位仍留在通用列表与「更多」里，
  // 逐字段「恢复到脚本」一条都没少（卡里的每一行自己带 ResetChip）。
  // 刻度组只有在宿主存在时才由专用卡接管。其余元素仍可用通用字段。
  const tickHost = tickHostOf(element)
  const sideHost = element?.role === 'axes'
    ? element
    : tickHost && manifest?.elements.find((entry) => entry.gid === tickHost.axesGid)
  const tickCardCoversSelf = !!tickHost && !!sideHost
  // 图例卡只在图例**有项**时出现；没有项的图例（脚本只放了标题）字号照旧
  // 留在通用列表里——能力凭空消失是最坏的那种冗余的反面
  const legendCardCoversSelf =
    element?.role === 'legend' && !!manifest && legendEntryElements(manifest, element.gid).length > 0
  // 子图页：四边状态图、范围 / 坐标变换卡、边框卡各承接一组字段——
  // 同一属性不出两套控件；没被任何卡点名的照旧走通用列表与「更多」
  const consumedBySideDiagram = new Set<string>(
    element?.role === 'axes'
      ? [...TICK_SPINE_PROPS, ...AXES_RANGE_CARD_PROPS, ...SPINE_FRAME_PROPS]
      : element?.role === 'axes3d'
        ? AXES_RANGE_PROPS
        : tickCardCoversSelf
        ? TICK_CARD_PROPS
        : element?.role === 'legend'
          ? // 排版详情那张卡承接五条间距（审计 T17），与有没有条目无关；
            // 字号 / 条目顺序只有图例卡在场时才让出来；锚点由位置控件的
            // 外侧带承接——`loc` 不在场时**不让**，否则能力会连同控件一起消失
            [
              ...LEGEND_SPACING_PROPS,
              ...(legendCardCoversSelf ? LEGEND_CARD_PROPS : []),
              ...(element.editable.some((f) => f.prop === 'loc') ? [LEGEND_ANCHOR_PROP] : []),
            ]
          : [],
  )
  // 形状尺寸由 W/H mm 控件承接，原始 figure 分数不再重复出现在通用列表里。
  if (patchSizeAvailable) consumedBySideDiagram.add('size_frac')
  const buckets =
    element && element.editable.length
      ? presentFields(
          element.role,
          element.editable.filter(
            (f) =>
              (!hasTextStyleBar(element) || !TEXT_BAR_PROPS.has(f.prop)) &&
              !consumedBySideDiagram.has(f.prop) &&
              // 几何字段的初值来自 manifest：权威缺席时连控件都不给，否则
              // 用户看到的是上一版的数字，填一下就把旧几何写成这一版的
              (!!exactManifest || !GEOMETRY_WRITE_PROPS.has(f.prop)),
          ),
          {
            isOverridden: (prop) =>
              isEdited(panel, element.gid, prop),
            read: (prop) => {
              const f = element.editable.find((x) => x.prop === prop)
              return f ? currentValue(panel, element.gid, f) : undefined
            },
            field: (prop) => element.editable.find((x) => x.prop === prop),
          },
        )
      : null

  if (render?.error?.key === 'artifact.backgroundVisibilityRequired')
    return <BackgroundChoice key={`${panel.id} ${renderKeyOf(panel)}`} panel={panel} />

  return (
    <>
      {/* 缺渲染环境不是「出错」而是缺件，给能点的出口；脚本真报错才显示 traceback */}
      {render?.code === 'missing_dependency' ? (
        <Section>
          {/* 后端给了修复建议就先给「安装并继续」这条路（ADR 0019）；
              没给（老服务端 / 没打开项目）时退回原来的换环境引导 */}
          {render.dependencyRepair ? (
            <DependencyRepairCard
              offer={render.dependencyRepair}
              module={render.module}
              script={render.dependencyRepair.script}
            />
          ) : (
            <MissingDependencyCard module={render.module} projectEnv={render.projectEnv ?? undefined} installRoute={render.installRoute} />
          )}
        </Section>
      ) : ENVIRONMENT_CODES.includes(render?.code as (typeof ENVIRONMENT_CODES)[number]) ? (
        <Section>
          <EngineEnvironmentCard compact />
        </Section>
      ) : (
        render?.error && !failureCardCovers && (
          <ErrorBlock
            error={render.error}
            traceback={render.traceback}
            code={render.code}
            confirmation={render.confirmation}
            dependencyPreparation={render.dependencyPreparation}
            missingInput={render.missingInput}
            workdirHint={render.workdirHint}
            onRetry={() => requestRender(panel, true)}
            note={render.code === SCRIPT_SOURCE_MISSING_CODE ? translate('relink.note', { ns: 'inspector' }) : undefined}
            relink={
              // 脚本挪走了（ADR 0211 第一期 6）：卡里给「接到 …」/「选脚本接回」。只给磁盘上的图——
              // 运行时图的身份里带着脚本路径，换脚本等于换一张图
              render.code === SCRIPT_SOURCE_MISSING_CODE && !panel.fileId.startsWith('runtime:') && relinkScriptOf(panel) ? (
                (retry) => <ScriptRelinkAction panel={panel} script={relinkScriptOf(panel)!} fallback={retry} />
              ) : undefined
            }
          />
        )
      )}
      {/* 引擎的 warnings（「应用失败 gid.prop: …」）不再在属性页顶上整段列出
          （2026-09-11 用户反馈）：与某个字段对得上的那条仍在那个字段下面说，
          孤儿 override 的清理入口单独保留。 */}
      <OrphanOverrides panel={panel} manifest={exactManifest} />

      {/* 三层顺序：公共文字样式 → 其余公共属性 → 对齐与排列。
          三者互相独立，谁在谁不在只看选择本身，不再互斥。
          `syncing`（#137：几何同步在途）与 `alignGroup` 同档——它只决定对齐区
          在不在、以及单元素表单让不让位，**不影响样式批量**：等一次几何写回
          落地的时候，用户照样该能改字号。 */}
      {styleBatch && <TextStyleBatchSection panel={panel} elements={styleBatch} />}
      {batch && <BatchSection panel={panel} elements={batch} skip={styleBatch ? TEXT_BAR_PROPS : undefined} />}
      {(alignGroup || syncing) && (
        <AlignSection panel={panel} items={alignGroup ?? []} syncing={syncing} />
      )}
      {alignGroup || syncing || batch || styleBatch ? null : (
      /* `data-inspector-gid`：这一页属于哪个元素。定位（`issueFocus.focusField`）认锚点的主人——
         从一个元素跳到另一个时旧页还挂着，同名字段（都叫 `fontsize`）不认主人就会落到上一个元素上 */
      <div className="contents" data-inspector-gid={element?.gid}>
      <Section>
        {manifest && element && <RelatedRow manifest={manifest} element={element} />}
        {/* 色条与它上色的图像共用一份色阶（审计 T22 / T23）：关系说出口，
            并给一个「选中对方」的入口。没有对家时组件自己不渲染 */}
        {manifest && element && <ColorScaleLink manifest={manifest} element={element} />}
        {!manifest ? (
          // 正在构建是「进行中的字」：text-shimmer（宪法第七节的加载方言之一），等待态是静止的 ink-3
          // 已经失败时不说「等待」：失败由右下角的卡或上面的错误块说
          render?.status !== 'error' && <ElementBuildMessage fileId={panel.fileId} rendering={render?.status === 'rendering'} />
        ) : !element?.editable.length || !buckets ? (
          <>
            <p className="text-xs text-ink-3">{el('clickToEdit')}</p>
            {/* 一条能改的都没有、但有说得出原因的不可改项时，原因仍然要出现
                ——否则这个元素在界面上就只剩一句「点一下开始编辑」 */}
            {element && <UnsupportedProps elements={[element]} />}
          </>
        ) : tickHost && sideHost && element ? (
          /* 刻度组页：「刻度 / 文字」两段（审计 T13），X / Y / Z 同一套 */
          <TickPage
            panel={panel}
            manifest={manifest}
            host={sideHost}
            element={element}
            axis={tickHost.axis}
            warnings={render?.warnings ?? []}
            buckets={buckets}
          />
        ) : element?.role === 'errorbar' &&
          element.editable.some((f) => f.prop === 'capsize' || f.prop === 'cap_thickness') ? (
          /* 误差棒：端帽长度 / 端帽线宽配一张示意图（审计 T20） */
          <ErrorBarPage
            panel={panel}
            element={element}
            warnings={render?.warnings ?? []}
            buckets={buckets}
          />
        ) : (
          <FieldList
            panel={panel}
            element={element}
            warnings={render?.warnings ?? []}
            buckets={buckets}
            /* 阴影带（趋势图的均值 ± 误差）：与误差棒页同一行「误差线」；组件自己判这张图是不是带 */
            lead={element?.role === 'fill' ? <ErrorKindRow panel={panel} band /> : undefined}
            primaryExtra={
              patchSizeAvailable && exactManifest ? (
                <PatchSizeControls key={element.gid} panel={panel} element={element} />
              ) : element?.role === 'axes' && sideHost ? (
                /* 子图页四段：几何（子图尺寸 / 居中）→ 范围与坐标变换 → 刻度与网格 → 边框
                   （审计 T12：范围、比例、边框三类任务互不混杂；2026-09-13 审计 B53：
                   改尺寸是最常用的几何操作，放首屏，不再排在整页刻度设置之后） */
                <div className="flex flex-col gap-4">
                  {exactManifest && (
                    <AxesSizeMm
                      panel={panel}
                      element={geomTarget(exactManifest, element)}
                      sizeMm={exactManifest.size_mm}
                      proxied={!!element.geom_gid}
                      group={groupOf(alignEntries(panel, exactManifest, [element.gid]), 1)}
                      first
                    />
                  )}
                  <ViewAngleRow panel={panel} element={element} />
                  <AxesRangeCard panel={panel} element={element} warnings={render?.warnings ?? []} />
                  <div className="flex flex-col gap-1.5">
                    <GroupHead>{el('groupTicksGrid')}</GroupHead>
                    <TickControl panel={panel} manifest={manifest} host={sideHost} element={element} />
                  </div>
                  <div className="flex flex-col gap-1.5">
                    <GroupHead>{el('groupFrame')}</GroupHead>
                    <SpineFrameCard panel={panel} element={element} labelWidth={LABEL_W} />
                  </div>
                </div>
              ) : sideHost && element ? (
                <TickControl
                  panel={panel}
                  manifest={manifest}
                  host={sideHost}
                  element={element}
                />
              ) : element?.role === 'axes3d' ? (
                /* 角度改在数值框里；这个静态示意只是旁注（审计 T24：
                   「不增加装饰性三维动画」），随数值重画、没有动画 */
                <div className="flex flex-col gap-4">
                  <ViewAngleRow panel={panel} element={element} />
                  <AxesRangeCard panel={panel} element={element} warnings={render?.warnings ?? []} />
                </div>
              ) : element?.role === 'legend' ? (
                /* 图例页：条目列表（有项时）+ 排版详情（审计 T17：五条间距
                   标签独占一行、不截断；默认展开，改过的必定展开） */
                <>
                  {legendCardCoversSelf && (
                    <LegendCard panel={panel} manifest={manifest} legend={element} labelWidth={LABEL_W} />
                  )}
                  {/* 按图例 gid 取 key：直接从一个图例点到另一个时组件不复用，收起状态不带过去
                      （「换一次选中又是展开的」） */}
                  <LegendSpacingCard key={element.gid} panel={panel} element={element} />
                </>
              ) : null
            }
          />
        )}
        {element && <UnsupportedNote role={element.role} />}
        {/* 改尺寸 / 居中是几何写操作：只认权威那一份（issue #131）。
            子图自己的那份已经在页首的「几何」段里；这里只剩位图代理那类
            resizable 元素 */}
        {element?.resizable && exactManifest && element.role !== 'axes' && (
          <AxesSizeMm
            panel={panel}
            element={geomTarget(exactManifest, element)}
            sizeMm={exactManifest.size_mm}
            proxied={!!element.geom_gid}
            group={groupOf(alignEntries(panel, exactManifest, [element.gid]), 1)}
          />
        )}
        {singleGeomSyncing && (
          <p className="mt-2 text-xs leading-relaxed text-ink-3">{el('alignSyncing')}</p>
        )}
      </Section>
      </div>
      )}

      <HiddenElements panel={panel} manifest={manifest} />

      <SourceAdvancedSection
        panel={panel}
        element={alignGroup || syncing || batch || styleBatch ? null : element}
        advanced={
          alignGroup || syncing || batch || styleBatch ? [] : (buckets?.advanced ?? [])
        }
      />
    </>
  )
}

/**
 * 脚本被改过后，旧基线里指向已消失元素的 override 会一直报「元素不存在」。
 * 它们既改不到东西也删不掉，只能整条清掉——认两种失效：gid 整个没了，以及
 * gid 还在、却已经指向另一个对象（目标身份对不上，ADR 0083：引擎不应用它、
 * 报「编辑的对象已找不到」）。「属性不支持」类警告是另一回事，不在这里处理。
 */
function OrphanOverrides({ panel, manifest }: { panel: PanelObject; manifest?: Manifest | null }) {
  useTranslation('inspector')
  if (!manifest) return null
  const targets = new Set(manifest.elements.map((e) => e.gid))
  for (const gid of manifest.unlisted_override_gids ?? []) targets.add(gid)
  // 清除按 (gid, prop) 删除整组。旧文档前一条过期的身份不能连带删掉最后一条有效编辑。
  const orphans = panel.overrides.filter(
    (o, i) =>
      (!targets.has(o.gid) || isStaleIdentityOverride(o, manifest)) &&
      isEffectiveOverrideAt(panel.overrides, i),
  )
  if (!orphans.length) return null
  const gids = new Set(orphans.map((o) => o.gid))
  return (
    <Section>
      <div className="flex items-center gap-2">
      <Button
        size="sm"
        variant="secondary"
        data-clear-orphans=""
        onClick={() =>
          clearOverrides(
            panel.id,
            elMsg('clearOrphans'),
            orphans.map((o) => ({ gid: o.gid, prop: o.prop })),
            'discard',
          )
        }
      >
        {el('clearOrphans')}
      </Button>
      <span className="text-xs text-ink-3">
        {el('orphanCount', { overrides: orphans.length, elements: gids.size })}
      </span>
      </div>
    </Section>
  )
}

/**
 * 有些角色在 SVG 里没有自己的命中区：柱形系列只画出一根根柱子、刻度组根本
 * 不是图元，点画布永远选不到它们。属性页之间互相跳转是它们唯一的入口。
 */
function relatedGids(
  manifest: Manifest,
  target: ManifestElement,
): { gid: string; label: string; hint?: string; text?: string }[] {
  const find = (gid: string) =>
    manifest.elements.find((e) => e.gid === gid && e.editable.length > 0)
  const out: { gid: string; label: string; hint?: string; text?: string }[] = []
  const push = (e: ManifestElement | undefined, hint?: string, text?: (label: string) => string) => {
    // label 是引擎发来的散文（`曲线 “电流”`），过 engineLabel 换成当前语言
    if (e) out.push({ gid: e.gid, label: engineLabel(e.label), hint, text: text?.(engineLabel(e.label)) })
  }

  // 「所属系列」「所属子图」「所属图例」这种往上一级的路不在这里写一行：身份头的面包屑
  // （2026-09-14 审计 A4）已于 2026-11-03 由维护者撤掉，往上一级的导航走左侧图内元素树；
  // 这里只留往下 / 往旁边走的入口
  // 单个刻度文字 → 整条轴的刻度（审计 B51）：这一页改的只是这一个刻度的文字，
  // 字号 / 朝向 / 间距那些整条轴的事在刻度组页；入口就写成「编辑整条 X 轴刻度」
  if (target.role === 'ticklabel') {
    const parent = structuralParent(manifest)(target.gid)
    if (parent) push(find(parent), undefined, (label) => el('relatedTicksAll', { label }))
  }
  if (target.role === 'axes' || target.role === 'axes3d') {
    push(find(`${target.gid}.xticks`))
    push(find(`${target.gid}.yticks`))
    push(find(`${target.gid}.zticks`))
    push(find(`${target.gid}.z2ticks`))
  }
  if (target.role === 'ticks' && target.tick_host?.axis === 'z') {
    const primary = `${target.tick_host.axes_gid}.zticks`
    const secondary = find(`${target.tick_host.axes_gid}.z2ticks`)
    if (secondary && target.gid === primary) push(secondary)
    if (target.gid === secondary?.gid) push(find(primary), undefined, () => el('sharedDepthStyle'))
  }
  return out
}

function RelatedRow({ manifest, element }: { manifest: Manifest; element: ManifestElement }) {
  useTranslation('inspector')
  const items = relatedGids(manifest, element)
  if (!items.length) return null
  return (
    <div className="mb-1.5 -ml-1.5 flex flex-wrap items-center gap-1">
      {items.map((it) => (
        <Button
          key={it.gid}
          size="sm"
          className="max-w-full px-1.5 text-ink-2"
          onClick={() => useUiStore.getState().setSelectedGid(it.gid)}
        >
          <span className="truncate">
            {it.text ?? (it.hint ? el('relatedWithHint', { hint: it.hint, label: it.label }) : it.label)}
          </span>
          {/* 「去到」的记号只有一枚：尾随的 chevron-right（此前是回转箭头 CornerUpLeft，
              同一枚图标既用于上到所属子图、也用于下到 X / Y 刻度） */}
          <ChevronRight size={ICON_SIZE.xs} className="shrink-0 text-ink-3" aria-hidden />
        </Button>
      ))}
    </div>
  )
}

export function BackgroundChoice({ panel }: { panel: PanelObject }) {
  const { t } = useTranslation('errors')
  const [open, setOpen] = useState(false)
  const choose = (transparent: boolean) => {
    resolveArtifactBackground(panel.id, renderKeyOf(panel), transparent)
    setOpen(false)
  }
  return <>
    <EmptyState art="select" title={t('artifact.backgroundVisibilityRequired', { ns: 'errors' })}
      action={{ label: t('artifact.chooseBackground', { ns: 'errors' }), onClick: () => setOpen(true) }} />
    <Dialog open={open} onOpenChange={setOpen} anchor="artifact-background" size="sm"
      title={t('artifact.chooseBackground', { ns: 'errors' })} description={t('artifact.backgroundVisibilityRequired', { ns: 'errors' })}
      footer={<Button variant="secondary" data-background-cancel onClick={() => setOpen(false)}>{translate('actions.cancel')}</Button>}>
      <div className="flex flex-wrap gap-2">
        <Button variant="secondary" data-background-choice="transparent" onClick={() => choose(true)}>{t('artifact.keepTransparent', { ns: 'errors' })}</Button>
        <Button variant="secondary" data-background-choice="visible" onClick={() => choose(false)}>{t('artifact.showBackground', { ns: 'errors' })}</Button>
      </div>
    </Dialog>
  </>
}

/** 渲染报「脚本文件不在」（worker 的 `script_source_missing`）：错误卡主按钮位换成接回脚本的出口 */
const SCRIPT_SOURCE_MISSING_CODE = 'script_source_missing'

/** 注册表里那个已经不在的脚本键：就绪度事实（`source_missing` 带着它）优先，退回面板上记的脚本 */
function relinkScriptOf(panel: PanelObject): string | null {
  const cap = useAssetStore.getState().byId[panel.fileId]?.capability
  return (cap?.status === 'source_missing' ? cap.script : null) || panel.script || null
}

export function ErrorBlock({
  error,
  traceback,
  code,
  confirmation,
  dependencyPreparation,
  missingInput,
  workdirHint,
  onRetry,
  relink,
  note,
}: {
  error: UiMessage
  traceback: string
  code?: string
  confirmation?: WorkdirConfirmation | null
  dependencyPreparation?: DependencyPreparationOffer | null
  missingInput?: MissingInputOffer | null
  workdirHint?: WorkdirConfirmation | null
  onRetry?: () => void
  /**
   * 脚本挪走时接回它的出口：占卡右侧那唯一的动作位，替掉「重试渲染」（脚本不在，重试只会再报同一句）。
   * 收到的是「重试渲染」按钮本身——还没问出来 / 不是这种情况时照旧显示它
   */
  relink?: (retry: ReactNode) => ReactNode
  /** 换掉「仍显示上一版图像」那行灰字（脚本挪走时把「可能被挪走或删了」并进这一行，主句只剩一句短的） */
  note?: ReactNode
}) {
  const retry = onRetry && (
    <Button size="sm" onClick={onRetry}>
      <RotateCcw size={ICON_SIZE.xs} />
      {el('retryRender')}
    </Button>
  )
  return (
    <Section>
      {/* 一行中性提示：一句话 + 至多一个动作（重试）；完整 traceback 在「详情」里（折叠、可复制） */}
      <Notice
        tone="danger"
        data-render-error
        detail={traceback || null}
        action={relink ? relink(retry) : retry}
        // 原因句占满宽度、按钮另起一行（侧栏窄，并排会把原因挤成一条细柱）
        stacked
      >
        {/* 描述符在**显示这一刻**才翻，切语言后这条跟着换 */}
        <p className="text-ink">{formatMessage(error)}</p>
        {/* 「先选运行目录」（U03）：确认框被「稍后」关掉之后从这里再开；
            「脚本跑完没出图」：多半是沙盒 cwd 下相对路径找不到数据，给出口（ADR 0047） */}
        {code === WORKDIR_CONFIRMATION_CODE ? (
          <WorkdirChooseButton confirmation={confirmation ?? null} />
        ) : code === DEPENDENCY_PREPARATION_CODE ? (
          <DependencyPrepareButton offer={dependencyPreparation ?? null} />
        ) : (
          code && (WORKDIR_CODES as readonly string[]).includes(code) && <WorkdirSuggestion />
        )}
        {/* 数据找不到（ADR 0106）：指认对话框被关掉之后从这里再开 */}
        <MissingInputButton offer={missingInput ?? null} />
        {/* 沙盒里落空、脚本目录里找得到（#1254）：不论错误码都给「在脚本目录里运行」的入口 */}
        {code !== WORKDIR_CONFIRMATION_CODE && <WorkdirChooseButton confirmation={workdirHint ?? null} />}
        <p className="text-xs">{note ?? el('keptPrevious')}</p>
      </Notice>
    </Section>
  )
}

/**
 * 动态表单：无 group 的字段平铺在前，其余按 group 收进可折叠小节。
 * 分组和顺序都由 manifest 决定，前端不排字段清单。
 */
/** 标签列宽：全检查器同一个数，出处在 `inspector/layout.ts`（打磨 L1） */
const LABEL_W = INSPECTOR_LABEL_W

/**
 * 「移除 override」在不同字段上的自然说法；没有专属说法的用通用那条。
 * 注意查的是**固定的几个 prop**，不是开放集合，所以这里可以放心用 key。
 */
/**
 * pair / rect 的**每一格都要有自己的名字**。
 *
 * 两个框都只挂一个「图幅」等于没名字：辅助技术里读出来是"编辑框 80"
 * "编辑框 57.6"，用户不知道哪个是宽、哪个是高。axe 的 `label` 规则按
 * **critical** 报——PR #214 新加的问题面板 a11y 用例在 Windows/webkit 上抓到
 * 的就是这一对（那一次恰好停在快速编辑，右栏摆着「图幅」）。
 *
 * 这几格的语义**随属性变**，所以不能用统一的序号名糊过去：
 * `size_mm` 是宽/高、`xlim`/`ylim` 是最小/最大、`position`（rect）是
 * x/y/宽/高。表里没有的属性退回带序号的名字——**有个不精确的名字也好过没有
 * 名字**，而且这种退化是听得见的（读出来就是"第 1 项"），不会假装解决了。
 */
const PAIR_AXES: Record<string, readonly string[]> = {
  size_mm: ['width', 'height'],
  xlim: ['min', 'max'],
  ylim: ['min', 'max'],
  zlim: ['min', 'max'],
}
const RECT_AXES = ['x', 'y', 'width', 'height'] as const
/**
 * 成对数值框里的**可见**短前缀（审计 T11：图幅两个框光靠顺序分不出宽高）。
 * W / H 与画布页的写法一致，不随语言变；可达名仍是完整的「图幅 宽 (mm)」。
 * 范围类（min / max）由 AxesRangeCard 承接，这里不给它们发明缩写。
 */
const PAIR_PREFIX: Record<string, string> = { width: 'W', height: 'H' }

function axisAriaLabel(
  field: { prop: string; type: string; unit?: string },
  label: string,
  i: number,
): string {
  const names = field.type === 'rect' ? RECT_AXES : PAIR_AXES[field.prop]
  const name = names?.[i]
  const axis = name ? el(`axis.${name}`) : el('axis.indexed', { n: i + 1 })
  return field.unit ? `${label} ${axis} (${field.unit})` : `${label} ${axis}`
}

const RESET_HINT_PROPS = new Set(['vmin', 'vmax', 'size_mm'])
const resetHint = (prop: string) =>
  el(`resetHint.${RESET_HINT_PROPS.has(prop) ? prop : 'default'}`)

/** 字段行 + 贴在它下面的引擎警告（单条 patch 失败时） */
function FieldBlock({
  panel,
  element,
  field,
  warnings,
}: {
  panel: PanelObject
  element: ManifestElement
  field: EditableField
  warnings: string[]
}) {
  // 用词边界匹配：gid 里的 "texts_0" 不该被认成 text 字段的报错
  const propRe = new RegExp(`(^|[^A-Za-z_])${field.prop}([^A-Za-z_0-9]|$)`)
  const warning = warnings.find((w) => propRe.test(w))
  return (
    /* `data-prop` 是**定位服务的落点**（`lib/issueFocus.ts`）：问题面板要把
       焦点落到出问题的那个字段上，而选择器只能用稳定的机器标识——
       aria-label 是本地化文案，换个语言就选不中了（focusRescue 同一条理由）。 */
    <div data-prop={field.prop} data-gid={element.gid}>
      <FieldRow panel={panel} element={element} field={field} />
      {warning && (
        <p className={cn('mt-0.5 text-sm leading-relaxed text-danger-content', INSPECTOR_CONTROL_X)}>{warning}</p>
      )}
    </div>
  )
}

/**
 * 三维子图的方向示意（审计 T24）：X / Y / Z 在当前视角下指向屏幕的哪里。
 *
 * **它不是控件**——没有点击、没有拖动、没有动画，只是角度数值框的旁注，
 * 与控件列对齐着摆。角度仍在上面三个数值框里改；这里读的是同一份值
 * （override 优先），所以「角度与示意一致」不需要第二条同步路径。
 * 引擎没发 `roll`（matplotlib < 3.6）时按 0 画。
 */
function ViewAngleRow({ panel, element }: { panel: PanelObject; element: ManifestElement }) {
  const num = (prop: string) => {
    const f = element.editable.find((x) => x.prop === prop)
    return f ? Number(currentValue(panel, element.gid, f) ?? 0) : 0
  }
  if (!element.editable.some((x) => x.prop === 'elev' || x.prop === 'azim')) return null
  return (
    <div className={cn('flex', INSPECTOR_CONTROL_X)}>
      <ViewAngleDiagram elev={num('elev')} azim={num('azim')} roll={num('roll')} />
    </div>
  )
}

/**
 * 并排行的文案：行标题 + 两格的前缀。**每一对在这里点名**（闭集），不按
 * `pairLabel.${a}_${b}` 动态拼 key——动态拼的键 i18n 门禁看不住，漏一条就是
 * 界面上一串 `pairLabel.vmin_vmax`。表里没有的对子不并排，各画各的行。
 */
interface PairText {
  /** 显示顺序在这里定（下限在前），不跟着引擎发过来的顺序走 */
  props: [string, string]
  label: () => string
  prefixes: [() => string, () => string]
}

/** 与 `pairedProp` 无关的查表键：与顺序无关，两条属性名排序后拼起来 */
const pairKey = (a: string, b: string) => [a, b].sort().join('|')

const PAIR_TEXTS: PairText[] = [
  {
    props: ['vmin', 'vmax'],
    label: () => el('pairColorScale'),
    prefixes: [() => el('pairMin'), () => el('pairMax')],
  },
]
// 键**由 pairKey 自己生成**：手写字面量键会和它的排序规则悄悄分叉
// （'vmin|vmax' 排序之后其实是 'vmax|vmin'——第一版就是这么错的，
// 表查不到于是安静地退回两行，界面上看不出任何异常）
const PAIR_TEXT: Record<string, PairText> = Object.fromEntries(
  PAIR_TEXTS.map((t) => [pairKey(t.props[0], t.props[1]), t]),
)

/**
 * 两条数值字段并排成一行（审计 T22：色阶上下限并排）。
 *
 * 两条仍是**各自的** manifest 字段：各写各的 override、各自可恢复（状态槽一格，
 * 两条都改过时是 `ResetPairChip` 的小菜单），
 * 值也不互相钳制（下限大于上限是 matplotlib 自己的事，界面不替它裁决）。
 * 这里只管排版：一个行标题 + 两个带前缀的数字框。写入走 `useElementWriter`
 * ——与刻度卡、边框卡同一份（局部预览 / 事务 / 渲染时机收在一处）。
 */
function PairRow({
  panel,
  element,
  a,
  b,
}: {
  panel: PanelObject
  element: ManifestElement
  a: EditableField
  b: EditableField
}) {
  const w = useElementWriter(panel, element)
  const text = PAIR_TEXT[pairKey(a.prop, b.prop)]
  const overridden = (prop: string) =>
    isEdited(panel, element.gid, prop)
  const byProp = (prop: string) => (a.prop === prop ? a : b)
  const cell = (field: EditableField, prefix: string) => {
    const label = field.prop === 'fontfamily' && field.font_fallback_selection
    ? translate('textBar.latinFont', { ns: 'inspector' })
    : propLabel(field.prop, element.role)
    return (
      <div key={field.prop} data-prop={field.prop} className={cn('flex min-w-0 items-center', INSPECTOR_HALF)}>
        <NumberField
          // 半列（行网格的 half 档）：两个框各占控件列的一半，右缘对齐整列
          fill
          prefix={prefix}
          prefixInside
          ariaLabel={label}
          value={Number(w.read(field.prop) ?? 0)}
          // 界随读数一起过写入器（页面 pt 的量换到页面上；成对的色阶上下限原样）
          min={w.fieldOf(field.prop)?.min ?? field.min}
          max={w.fieldOf(field.prop)?.max ?? field.max}
          step={field.step ?? 1}
          precision={2}
          unit={engineUnit(field.unit)}
          onChange={(v) => w.write(field.prop, v)}
          onScrubStart={() => w.beginGesture()}
          onScrubEnd={w.endGesture}
        />
      </div>
    )
  }
  const dirty = [a, b].filter((f) => overridden(f.prop))
  return (
    <div data-pair-row={`${text.props[0]}|${text.props[1]}`}>
      <Row
        label={labeledWithState(text.label(), dirty.length === 0 ? 'none' : 'all')}
        labelWidth={LABEL_W}
        status={
          // 状态槽只有一格，但两条各自可恢复：只改了一条就只清那一条，两条都改了给一张
          // 「恢复下限 / 恢复上限 / 两项都恢复」小菜单（Codex #829 P2）
          <ResetPairChip
            label={text.label()}
            fields={dirty.map((f) => ({ prop: f.prop, label: propLabel(f.prop, element.role) }))}
            onReset={(props, label) =>
              clearOverrides(
                panel.id,
                elMsg('resetProp', { label }),
                props.map((prop) => ({ gid: element.gid, prop })),
              )
            }
          />
        }
      >
        {/* 两个半列：控件列的左右两半（2026-10-07 行网格） */}
        <div className="flex w-full min-w-0 items-center gap-1.5">
          {cell(byProp(text.props[0]), text.prefixes[0]())}
          {cell(byProp(text.props[1]), text.prefixes[1]())}
        </div>
      </Row>
    </div>
  )
}

/**
 * 误差棒页：三个几何字段配一张示意图（审计 T20）。
 *
 * 高亮跟着**焦点或指针**走，而不是让每一行自己带一张小图——一张图上
 * 三段的相对关系才说得清「长度」和「线宽」量的是同一根横线的两个方向。
 * 追踪落在容器上读 `data-prop`：字段行照旧是普通的 FieldRow，示意图不
 * 接管任何写入，也不承接任何字段（拿掉它，能改的东西一个都不少）。
 */
function ErrorBarPage({
  panel,
  element,
  warnings,
  buckets,
}: {
  panel: PanelObject
  element: ManifestElement
  warnings: string[]
  buckets: { primary: PresentedField[]; more: PresentedField[]; folds: PresentedFold[] }
}) {
  const [active, setActive] = useState<ErrorBarSegment | null>(null)
  const segAt = (target: EventTarget | null): ErrorBarSegment | null => {
    const row = target instanceof Element ? target.closest('[data-prop]') : null
    const prop = row instanceof HTMLElement ? row.dataset.prop : undefined
    return isErrorBarSegment(prop) ? prop : null
  }
  return (
    <div
      onFocusCapture={(e) => setActive(segAt(e.target))}
      onBlurCapture={() => setActive(null)}
      onPointerOver={(e) => setActive(segAt(e.target))}
      onPointerLeave={() => setActive(null)}
    >
      <FieldList
        panel={panel}
        element={element}
        warnings={warnings}
        buckets={buckets}
        lead={<ErrorKindRow panel={panel} />}
        primaryExtra={
          <div className="flex justify-center" data-errorbar-figure>
            <ErrorBarDiagram active={active} />
          </div>
        }
      />
    </div>
  )
}

/**
 * 「图上有、这里改不了」的一条能力提示 + 源对象入口（审计 T19）。
 *
 * 与 `UnsupportedProps` 是**同一种说法的两个来源**：那条的理由来自
 * manifest 的 `unsupported_props`（引擎说「这个属性在这个对象上没意义」），
 * 这条来自「引擎根本没发这个字段」。两者视觉一致——属性名置灰 + 一句
 * 理由——因为对用户来说是同一件事：这一项在这儿改不了，去哪儿改。
 *
 * **不摆一个点了没反应的控件，也不装作这个属性不存在**（#76 的老教训）。
 */
function AbsentAppearanceNote({ element }: { element: ManifestElement }) {
  const setAdvancedOpen = useInspectorPrefs((s) => s.setAdvancedOpen)
  // 角色与字段表都从元素本身取：调用点只递元素，递不错
  const role = element.role
  const props = absentAppearance(role, element.editable)
  if (props.length === 0) return null
  return (
    <div className="mt-1.5 flex flex-col gap-1.5 border-t border-border pt-1.5">
      {props.map((prop) => (
        <div key={prop} data-absent-appearance={prop} className="flex flex-col gap-0.5">
          <span aria-disabled className="text-xs text-ink-faint">
            {propLabel(prop, role)}
          </span>
          <p className="text-xs leading-relaxed text-ink-3">{el('absentAppearance')}</p>
        </div>
      ))}
      <Button
        variant="ghost"
        size="sm"
        className="-ml-2"
        onClick={() => {
          setAdvancedOpen(role, true)
          // 展开是 store 里的一次状态变化，滚动要等这一帧渲染完
          requestAnimationFrame(() =>
            document
              .querySelector('[data-source-advanced]')
              ?.scrollIntoView({ block: 'nearest' }),
          )
        }}
      >
        {el('openSourceAdvanced')}
      </Button>
    </div>
  )
}

/**
 * 单元素表单：primary 永远展开；「更多」是唯一的中频折叠区，展开状态按角色
 * 持久化（换面板不重置），折叠时标题右侧显示里面有几项被改过——
 * override 不因折叠而不可发现。
 */
function FieldList({
  panel,
  element,
  warnings,
  buckets,
  primaryExtra,
  lead,
}: {
  panel: PanelObject
  element: ManifestElement
  warnings: string[]
  buckets: { primary: PresentedField[]; more: PresentedField[]; folds: PresentedFold[] }
  /** 首屏里的复合控件（四边状态图等），排在 primary 行之后、「更多」之前 */
  primaryExtra?: ReactNode
  /** 排在 primary 行之前的一行（误差棒页的「误差线」类型）；组件自己不渲染时不占位 */
  lead?: ReactNode
}) {
  // 文字元素的字号/加粗/字形/颜色/背景/描边/排版全部收进工具条，
  // 平铺列表要把它们让出来——同一个属性出两套控件是最坏的那种冗余
  const bar = hasTextStyleBar(element)
  const role = element.role
  const moreOpen = useInspectorPrefs((s) => s.moreOpen[role] ?? false)
  const setMoreOpen = useInspectorPrefs((s) => s.setMoreOpen)
  const foldOpen = useInspectorPrefs((s) => s.foldOpen)
  const setFoldOpen = useInspectorPrefs((s) => s.setFoldOpen)
  const reader: FoldReader = {
    fieldOf: (prop) => element.editable.find((f) => f.prop === prop),
    read: (prop) => {
      const f = element.editable.find((x) => x.prop === prop)
      return f ? currentValue(panel, element.gid, f) : undefined
    },
    isOverridden: (prop) => isEdited(panel, element.gid, prop),
    isMixed: (prop) => fieldMixed(panel, element, prop),
  }

  const rows = (fields: PresentedField[], heads?: Map<string, string>) => {
    // 并排成一行的字段对（模板的 `pairRows`，如色阶下限 / 上限）：**两条都在
    // 这一桶里**才并排，否则各画各的——条件显示把其中一条收起来时，剩下那条
    // 不该跟着消失。两条仍是各自的 manifest 字段、各写各的 override。
    const paired = new Set<string>()
    return (
      <div className="flex flex-col gap-1.5">
        {fields.map(({ field }) => {
          if (paired.has(field.prop)) return null
          // 首屏分组小标题（模板的 `primaryGroups`）：只钉在每组第一个在场的字段前
          const head = heads?.get(field.prop)
          const mateProp = pairedProp(role, field.prop)
          const mate = mateProp ? fields.find((p) => p.field.prop === mateProp)?.field : undefined
          let block: ReactNode
          if (mate && PAIR_TEXT[pairKey(field.prop, mate.prop)]) {
            paired.add(mate.prop)
            block = <PairRow panel={panel} element={element} a={field} b={mate} />
          } else {
            block = <FieldBlock panel={panel} element={element} field={field} warnings={warnings} />
          }
          return (
            <Fragment key={field.prop}>
              {head && <GroupHead>{el(head)}</GroupHead>}
              {block}
            </Fragment>
          )
        })}
      </div>
    )
  }

  // 「更多」内部不再有第二层折叠；兜底进来的字段按引擎分组给一行小标题
  const named = buckets.more.filter((pf) => pf.order < 1000)
  const rest = buckets.more.filter((pf) => pf.order >= 1000)
  const restGroups: [string | undefined, PresentedField[]][] = []
  for (const pf of rest) {
    const last = restGroups.at(-1)
    if (last && last[0] === pf.field.group) last[1].push(pf)
    else restGroups.push([pf.field.group, [pf]])
  }

  // 定位要找的字段收在「更多」/ 某一折里：先把那一折打开，落点才进得了 DOM（`useLocateReveal`）
  useLocateReveal(element.gid, buckets.more.map((pf) => pf.field.prop), moreOpen, () => setMoreOpen(role, true))
  const foldProps = buckets.folds.flatMap((f) => f.fields.map((pf) => pf.field.prop))
  const locate = useUiStore((s) => s.fieldLocate)
  const locateFold = buckets.folds.find((f) => f.fields.some((pf) => pf.field.prop === locate?.prop))
  useLocateReveal(
    element.gid,
    foldProps,
    !locateFold || (foldOpen[`${role}:${locateFold.spec.id}`] ?? false),
    () => locateFold && setFoldOpen(`${role}:${locateFold.spec.id}`, true),
  )

  const modifiedInMore = buckets.more.filter((pf) =>
    isEdited(panel, element.gid, pf.field.prop),
  ).length

  // 有文字工具条时，首屏顺序是「内容 → 字体行 → 其余首屏字段（背景等）」：
  // 工具条承接的字体字段已从列表里滤掉，剩下排在 `text` 之后的按模板顺序跟在工具条后面
  const headPrimary = bar ? buckets.primary.filter((pf) => pf.field.prop === 'text') : buckets.primary
  const tailPrimary = bar ? buckets.primary.filter((pf) => pf.field.prop !== 'text') : []
  const groupHeads = primaryGroupHeads(
    role,
    buckets.primary.map((pf) => pf.field.prop),
  )
  return (
    <>
      {lead}
      {rows(headPrimary, groupHeads)}
      {bar && (
        <div className={cn(headPrimary.length > 0 && 'mt-1.5')}>
          <TextStyleBar panel={panel} element={element} labelWidth={LABEL_W} />
        </div>
      )}
      {tailPrimary.length > 0 && <div className="mt-1.5">{rows(tailPrimary)}</div>}
      {primaryExtra && <div className="mt-4">{primaryExtra}</div>}
      {/* guard 挡掉的能力要说得出为什么——否则开关就是「消失了」（#76） */}
      <UnsupportedProps elements={[element]} />
      {/* 引擎压根没发的外观属性（柱形的纹理）：同一种说法，另一个来源 */}
      <AbsentAppearanceNote element={element} />
      {(buckets.folds?.length > 0 || buckets.more.length > 0) && (
        // 图例的首屏以「间距」折叠行收尾：直接接上，一串折叠行同一个 32px 节拍
        <div className={role === 'legend' ? undefined : 'mt-3'} data-summary-rows>
          {buckets.folds?.map((fold) => (
            <SummaryRow
              key={fold.spec.id}
              className="mx-0"
              data-fold={fold.spec.id}
              label={el(fold.spec.labelKey)}
              value={foldValue(fold, reader)}
              open={foldOpen[`${role}:${fold.spec.id}`] ?? false}
              onToggle={() => setFoldOpen(`${role}:${fold.spec.id}`, !(foldOpen[`${role}:${fold.spec.id}`] ?? false))}
            >
              {rows(fold.fields)}
            </SummaryRow>
          ))}
          {buckets.more.length > 0 && (
            <SummaryRow
              className="mx-0"
              data-fold="more"
              label={el('more')}
              value={moreValue(buckets.more.length, modifiedInMore)}
              open={moreOpen}
              onToggle={() => setMoreOpen(role, !moreOpen)}
            >
              <div className="flex flex-col gap-1.5">
                {rows(named)}
                {restGroups.map(([group, fields], i) => (
                  <div key={group ?? `flat-${i}`}>
                    {group && (
                      <p className="mb-1 mt-1 type-section">
                        {groupLabel(group)}
                      </p>
                    )}
                    {rows(fields)}
                  </div>
                ))}
              </div>
            </SummaryRow>
          )}
        </div>
      )}
    </>
  )
}

/**
 * 四边刻度/边框状态图的写入接线：axes 页与刻度组页共用。
 * 字段全部真实存在于宿主 axes 的 manifest 上；写入走 useElementWriter
 * （一次点击 = 一条历史 + 一次渲染），单项恢复走 clearOverride。
 */
/**
 * 刻度与边框的完整任务入口：**状态图 + X/Y 刻度配置在同一处**。
 *
 * 四边点按（刻度线 / 边框）与网格开关照旧写宿主子图的字段；方向 / 次刻度 /
 * 长度 / 宽度写对应轴的刻度元素（`axes_0.xticks` / `.yticks`）。两组字段
 * 分属两个 manifest 元素，界面把它们并到一张卡上——用户不需要理解
 * axes / xticks / yticks 的对象关系才能改一件事。
 *
 * 从子图页进来给两个轴（顶部出 X/Y 切换）；从刻度组页进来只给它自己那个轴
 * （切过去会写到另一个元素，而用户选的是这一个）——**同一个组件、同一套
 * 视觉语言，不是两套控件**。
 */
function TickControl({
  panel,
  manifest,
  host,
  element,
}: {
  panel: PanelObject
  manifest: Manifest | null | undefined
  /** 四边开关与网格的宿主（永远是子图） */
  host: ManifestElement
  /** 当前选中的元素：子图或某一个刻度组 */
  element: ManifestElement
}) {
  useTranslation('inspector')
  const w = useElementWriter(panel, host)
  const xEl = tickElementOf(manifest, host.gid, 'x')
  const yEl = tickElementOf(manifest, host.gid, 'y')
  // hook 数量固定：两个轴各调一次，元素不在时 adapter 回 null
  const xAdapter = useTickAxisAdapter(panel, xEl, 'x')
  const yAdapter = useTickAxisAdapter(panel, yEl, 'y')

  const selfAxis = tickHostOf(element)?.axis
  const all = [xAdapter, yAdapter].filter((a): a is NonNullable<typeof a> => !!a)
  /**
   * 刻度组页只给**它自己那个轴**。
   *
   * 3D 图会发 `axes_i.zticks`（`tick_axes` 里 is3d 那一支），而这张卡只有
   * X / Y 两个适配器——选中 Z 刻度时**一个都不给**，绝不退回 `all`：
   * 那会摆出一组写到 `xticks` / `yticks` 的控件，用户改的是 Z、动的是 X，
   * 而 Z 自己的长度 / 宽度 / 次刻度还被 consumed 规则从通用列表里拿掉了
   * ——改错对象 + 真控件消失，两头都错（#142 评审 P1）。
   */
  const axes = selfAxis ? all.filter((a) => a.axis === selfAxis) : all

  // 四边刻度模型：示意图的内 / 外两带、刻度卡的「隐藏」档与「显示边」开关、
  // 画布上的边框命中区读的都是它，写的都是 applyTickSidePlan（Prompt 16）
  const model = readAxesTickModel(manifest, panel.overrides, host.gid)
  const applyPlan = (plan: SidePlan) => applyTickSidePlan(panel.id, plan)

  const diagramProps = TICK_SPINE_PROPS.filter(
    (p) => w.has(p) && isEdited(panel, host.gid, p),
  )
  const adapter: TickSpineAdapter = {
    has: (p) => w.has(p),
    read: (p) => w.read(p),
    toggle: (p, next) => w.writeOnce(p, next),
    labelOf: (p) => propLabel(p, host.role),
    isOverridden: (p) => isEdited(panel, host.gid, p),
    // 一次恢复示意图承接的全部修改（一条历史）——恢复动作统一，不逐边出 chip
    resetAll: () =>
      clearOverrides(
        panel.id,
        elMsg('resetDiagram'),
        diagramProps.map((p) => ({ gid: host.gid, prop: p })),
      ),
    axisState: (a) => axisTickState(a === 'x' ? xAdapter : yAdapter),
    model,
    applyPlan,
  }
  return (
    <div className="flex flex-col gap-4">
      <TickAndSpineDiagram adapter={adapter} />
      {axes.length > 0 && (
        <TickTaskCard axes={axes} labelWidth={LABEL_W} model={model} applyPlan={applyPlan} />
      )}
    </div>
  )
}

/* ------------------------------ 子图：范围与坐标变换 ------------------------ */

/** zlim 只有三维子图发（`_axes3d_fields`）；二维子图的 manifest 里没有，筛一下就没了 */
const AXES_RANGE_PROPS = ['xlim', 'ylim', 'zlim'] as const
const AXES_SCALE_PROPS = ['xscale', 'yscale'] as const
const AXES_INVERT_PROPS = ['invert_x', 'invert_y'] as const
/** 范围卡承接的字段——子图页的通用列表要把它们让出来 */
const AXES_RANGE_CARD_PROPS = [
  ...AXES_RANGE_PROPS,
  ...AXES_SCALE_PROPS,
  ...AXES_INVERT_PROPS,
  'aspect',
] as const

/**
 * 子图页的「范围」与「坐标变换」两段（审计 T12）。
 *
 * 引擎把 xlim / ylim / xscale / yscale / invert_* / aspect 都发在「数据范围」
 * 一个组里，平铺进列表后「改数据范围」和「换对数轴、反转、纵横比」混在一起，
 * 后两者还有一半掉进「更多」。这里按任务分两段：**范围** = X / Y 各一对
 * 最小 / 最大；**坐标变换** = 缩放、反转、纵横比。控件本身仍是通用的
 * `FieldBlock`（纵横比的三档控件由展示注册表按 `aspect` 分派，见
 * `presentation/registry.controlKindOf`），这里只管顺序与分段。
 *
 * 反转 X / Y 并成一行两个开关：它们是同一件事的两个方向，各占一行只是把
 * 首屏拉长。能力仍由 manifest 说了算：字段不在就不画。
 */
function AxesRangeCard({
  panel,
  element,
  warnings,
}: {
  panel: PanelObject
  element: ManifestElement
  warnings: string[]
}) {
  useTranslation('inspector')
  const w = useElementWriter(panel, element)
  const fieldOf = (p: string) => element.editable.find((f) => f.prop === p)
  // 改不了的范围仍要让人看到当前值；缩放与反转照旧不出现
  const lockedOf = (p: string) => element.locked_fields?.find((f) => f.prop === p)
  const range = AXES_RANGE_PROPS.map((p) => fieldOf(p) ?? lockedOf(p)).filter(
    (f): f is EditableField => !!f,
  )
  const scale = AXES_SCALE_PROPS.map(fieldOf).filter((f): f is EditableField => !!f)
  const invert = AXES_INVERT_PROPS.filter((p) => !!fieldOf(p))
  const aspect = fieldOf('aspect')
  const overridden = (p: string) => isSharedValueEdited(panel, element.gid, p)
  const foldOpen = useInspectorPrefs((s) => s.foldOpen)
  const setFoldOpen = useInspectorPrefs((s) => s.setFoldOpen)
  useLocateReveal(
    element.gid,
    [...scale.map((f) => f.prop), ...invert, ...(aspect ? ['aspect'] : [])],
    foldOpen['axes:coords'] ?? false,
    () => setFoldOpen('axes:coords', true),
  )
  if (!range.length && !scale.length && !invert.length && !aspect) return null
  // 右边只写当前值：X 轴的缩放方式 · 纵横比（反转了就说「反转」）
  const coordsValue = [
    scale[0] ? valueText(scale[0], currentValue(panel, element.gid, scale[0])) : undefined,
    aspect ? aspectValueText(currentValue(panel, element.gid, aspect)) : undefined,
    invert.some((p) => w.read(p) === true) ? el('invert') : undefined,
  ]
    .filter(Boolean)
    .join(' · ')
  const block = (f: EditableField) => (
    <FieldBlock key={f.prop} panel={panel} element={element} field={f} warnings={warnings} />
  )
  const rangeRow = (f: EditableField) =>
    lockedOf(f.prop) ? (
      // 整行同一档置灰、不可操作；理由走悬停
      <div key={f.prop} data-locked-prop={f.prop} title={unsupportedReason('unknown')}>
        <div inert className="opacity-40">
          <FieldBlock
            panel={panel}
            element={{ ...element, editable: [...element.editable, f] }}
            field={f}
            warnings={warnings}
          />
        </div>
      </div>
    ) : (
      block(f)
    )
  const invertLabel = el('invert')
  // 范围与坐标变换收成一块（2026-09-12 critique：子图页六块跨两屏）：X / Y 范围、
  // 缩放、反转、纵横比说的都是「坐标怎么映射」，一个组头就够；顺序不变
  return (
    <div className="flex flex-col gap-1.5" data-axes-range-card>
      <div className="flex flex-col gap-1.5" data-axes-section="range-transform">
        <GroupHead>{el('groupRangeTransform')}</GroupHead>
        {range.map(rangeRow)}
        {/* 缩放方式 / 反转 / 纵横比是低频的「坐标怎么映射」：收成摘要行（设计稿 A6），
            范围（最小 / 最大）留在面上 */}
        {(scale.length > 0 || invert.length > 0 || aspect) && (
          <SummaryRow
            className="mx-0"
            data-fold="coords"
            label={el('foldCoords')}
            value={coordsValue}
            open={foldOpen['axes:coords'] ?? false}
            onToggle={() => setFoldOpen('axes:coords', !(foldOpen['axes:coords'] ?? false))}
          >
            <div className="flex flex-col gap-1.5">
              {scale.map(block)}
              {invert.length > 0 && (
                <Row
                  label={labeledWithState(invertLabel, invert.some(overridden))}
                  labelWidth={LABEL_W}
                  status={
                    // X / Y 是两条各自的 override：各自可恢复，两条都改了才给「两项都恢复」（Codex #829 P2）
                    <ResetPairChip
                      label={invertLabel}
                      fields={invert
                        .filter(overridden)
                        .map((p) => ({ prop: p, label: propLabel(p, element.role) }))}
                      onReset={(props, label) =>
                        clearOverrides(
                          panel.id,
                          elMsg('resetProp', { label }),
                          props.map((prop) => ({ gid: element.gid, prop })),
                        )
                      }
                    />
                  }
                >
                  <div className="flex items-center gap-3" role="group" aria-label={el('invertAria')}>
                    {invert.map((p) => (
                      <span
                        key={p}
                        data-prop={p}
                        data-gid={element.gid}
                        className="flex items-center gap-1.5 text-sm text-ink-2"
                      >
                        <Toggle
                          checked={w.read(p) === true}
                          onChange={(v) => w.writeOnce(p, v)}
                          aria-label={propLabel(p, element.role)}
                        />
                        {el(p === 'invert_x' ? 'axis.x' : 'axis.y')}
                      </span>
                    ))}
                  </div>
                </Row>
              )}
              {aspect && block(aspect)}
            </div>
          </SummaryRow>
        )}
      </div>
    </div>
  )
}

/** 纵横比此刻的说法：自动 / 等比例 / 自定义的那个比值 */
function aspectValueText(value: unknown): string {
  const { mode, ratio } = aspectModeOf(value)
  return mode === 'custom' ? String(ratio) : translate(`control.aspect.${mode}`, { ns: 'inspector' })
}

/* ------------------------------ 刻度组页：刻度 / 文字 ---------------------- */

/**
 * 刻度组页（审计 T13 / T25）：**「刻度」（线与位置）与「文字」（标签）两段**。
 *
 * 修改前标题叫「Y 刻度文字」，主体却大篇幅在编辑刻度线；状态图、方向分段、
 * 左右开关与恢复标签把同一组设置说了四遍。现在：
 *
 *   刻度线   —— 方向 / 长度 / 宽度（刻度任务卡）
 *   刻度数字 —— 显示 / 字号 / 旋转
 *   摘要行   —— 刻度放在哪 / 小刻度 / 数字格式 / 字体和颜色（2026-10-01，设计稿 A5）：
 *               低频项收成「名字 + 当前值 + ›」，点开是原来的控件；主刻度间距 / 固定值
 *               随方式条件出现、次刻度的长宽方式间距格式随开关条件出现（判据不变）
 *   最后一句 —— 去子图页改四边刻度与边框
 *
 * X / Y / Z 同一套：Z（3D）没有的字段由 `has()` 自然少掉——判据是 manifest
 * 发没发这个字段，不是「3D 就隐藏」。字段的可见性（模式从属、已改过的必须
 * 可见）仍由展示注册表算（`buckets`），这里只决定落在哪一段；没被摘要行认领的
 * 字段跟在「刻度数字」后面，绝不丢失。
 */
function TickPage({
  panel,
  manifest,
  host,
  element,
  axis,
  warnings,
  buckets,
}: {
  panel: PanelObject
  manifest: Manifest | null | undefined
  /** 四边开关与网格的宿主（永远是子图） */
  host: ManifestElement
  /** 选中的刻度组 */
  element: ManifestElement
  axis: TickAxis
  warnings: string[]
  buckets: { primary: PresentedField[]; more: PresentedField[]; folds: PresentedFold[] }
}) {
  useTranslation('inspector')
  const self = useTickAxisAdapter(panel, element, axis)

  const model = readAxesTickModel(manifest, panel.overrides, host.gid)
  const applyPlan = (plan: SidePlan) => applyTickSidePlan(panel.id, plan)

  // 桶里的字段已经过展示注册表的 visibleWhen（次刻度关着时方式 / 间距 / 格式
  // 不在桶里；用户改过的仍在）——这里只决定落在哪一段，不再判一遍开关。
  // 摘要行（设计稿 A5）：刻度放在哪 / 小刻度 / 数字格式 / 字体和颜色由注册表认领，
  // 面上只剩刻度线（方向 / 长 / 宽，卡里）与刻度数字（显示 / 字号 / 旋转）
  const labelFields = [...buckets.primary, ...buckets.more].map((pf) => pf.field)
  const foldFields = (id: string) => buckets.folds.find((f) => f.spec.id === id)?.fields.map((pf) => pf.field) ?? []
  // 「显示」管着整段：排在段首（二审 A6），关着时下面的行退到禁用那一档而不是消失——
  // 此前它排在最后，用户从上往下改完字体字号才发现整段是关的
  const labelSwitch = labelFields.find((f) => f.prop === 'visible')
  const axisLine = labelFields.filter((f) => f.prop === 'axline_color' || f.prop === 'axline_width')
  const labels = labelFields.filter((f) => f !== labelSwitch && !axisLine.includes(f))
  const labelsOn = labelSwitch ? currentValue(panel, element.gid, labelSwitch) !== false : true
  const typography = hasTextStyleBar(element)
    ? <TextStyleBar panel={panel} element={element} labelWidth={LABEL_W} />
    : null
  const rows = (list: EditableField[]) =>
    list.length ? (
      <div className="flex flex-col gap-1.5">
        {list.map((f) => (
          <FieldBlock key={f.prop} panel={panel} element={element} field={f} warnings={warnings} />
        ))}
      </div>
    ) : null

  const reader: FoldReader = {
    fieldOf: (prop) => element.editable.find((f) => f.prop === prop),
    read: (prop) => {
      const f = element.editable.find((x) => x.prop === prop)
      return f ? currentValue(panel, element.gid, f) : undefined
    },
  }
  const foldOpen = useInspectorPrefs((s) => s.foldOpen)
  const setFoldOpen = useInspectorPrefs((s) => s.setFoldOpen)
  const fold = (id: string, children: ReactNode, fieldsIn: PresentedFold | undefined) => {
    const key = `ticks:${id}`
    const spec = fieldsIn?.spec ?? { id, labelKey: '', props: [] }
    return (
      <SummaryRow
        key={id}
        className="mx-0"
        data-fold={id}
        label={el(FOLD_LABEL[id])}
        value={foldValue({ spec, fields: fieldsIn?.fields ?? [] }, reader)}
        open={foldOpen[key] ?? false}
        onToggle={() => setFoldOpen(key, !(foldOpen[key] ?? false))}
      >
        {children}
      </SummaryRow>
    )
  }
  const foldOf = (id: string) => buckets.folds.find((f) => f.spec.id === id)
  // 定位要找的字段收在某一折里：打开那一折（与 `FieldList` 同一个钩子）
  const locate = useUiStore((s) => s.fieldLocate)
  const locateFold = buckets.folds.find((f) => f.fields.some((pf) => pf.field.prop === locate?.prop))
  useLocateReveal(
    element.gid,
    buckets.folds.flatMap((f) => f.fields.map((pf) => pf.field.prop)),
    !locateFold || (foldOpen[`ticks:${locateFold.spec.id}`] ?? false),
    () => locateFold && setFoldOpen(`ticks:${locateFold.spec.id}`, true),
  )
  const minorFields = foldFields('minor')
  const hasMajorMarks = self && ['direction', 'length', 'width', 'mark_color'].some(self.has)
  // 小刻度：开关 + 长 / 宽在卡里（`TickMinorBlock`），方式 / 间距 / 格式是认领来的字段。
  // A fixed subdivision count can expose a pen without a visibility toggle.
  const hasMinor = (!!self && TICK_CARD_PROPS.some(prop => prop.startsWith('minor_') &&
    self.has(prop) && self.visible(prop))) || minorFields.length > 0

  return (
    <div className="flex flex-col gap-4">
      {axisLine.length > 0 && (
        <div className="flex flex-col gap-1.5" data-tick-section="axis">
          <GroupHead>{translate('group.axis', { ns: 'inspector' })}</GroupHead>
          {rows(axisLine)}
        </div>
      )}
      {hasMajorMarks && (
        <div className="flex flex-col gap-1.5" data-tick-section="marks">
          <GroupHead>{translate('tick.sectionMarks', { ns: 'inspector' })}</GroupHead>
          <TickTaskCard
            axes={[self]}
            labelWidth={LABEL_W}
            model={model}
            applyPlan={applyPlan}
            hideMinor
          />
        </div>
      )}
      {(labelSwitch || labels.length > 0 || typography) && (
        <div className="flex flex-col gap-1.5" data-tick-section="labels">
          <GroupHead>{translate('tick.sectionLabels', { ns: 'inspector' })}</GroupHead>
          {labelSwitch && rows([labelSwitch])}
          <div className={cn('flex flex-col gap-1.5', !labelsOn && 'opacity-40')} data-tick-labels-body>
            {typography}
            {rows(labels)}
          </div>
        </div>
      )}
      {/* guard 挡掉的能力要说得出为什么——否则开关就是「消失了」（#76） */}
      <UnsupportedProps elements={[element]} />
      {/* 引擎压根没发的外观属性（柱形的纹理）：同一种说法，另一个来源 */}
      <AbsentAppearanceNote element={element} />
      {(foldOf('placement') || hasMinor || foldOf('numformat') || foldOf('fontcolor')) && (
        <div data-summary-rows>
          {foldOf('placement') && fold('placement', rows(foldFields('placement')), foldOf('placement'))}
          {hasMinor &&
            fold(
              'minor',
              self ? (
                <div className="flex flex-col gap-1.5">
                  <TickMinorBlock axis={self} labelWidth={LABEL_W} extra={rows(minorFields)} />
                </div>
              ) : (
                rows(minorFields)
              ),
              foldOf('minor'),
            )}
          {foldOf('numformat') && fold('numformat', rows(foldFields('numformat')), foldOf('numformat'))}
          {foldOf('fontcolor') && fold('fontcolor', rows(foldFields('fontcolor')), foldOf('fontcolor'))}
        </div>
      )}
      {/* 四边刻度线 / 边框 / 网格的示意图只在子图页（2026-09-14 审计 A5，用户拍板）：同一份
          状态两处可编辑、示意图占掉刻度页五分之一——这里只留一条去那边的路，放最后
          （设计稿 A5：写成一句话）。-ml-2 与「原始比例」「全部清除」那些 ghost 文字键同一写法：
          钮内文字与上面的分区头对齐；按钮字 12 之后英文整句在 320px 的 DejaVu Sans 下是
          297.88，超 1.88px（e2e/inspector-overflow 刻度屏）所以仍收在栏内。中文主力字号提到 13px 之后
          连这一点余量也没了：整句允许折成两行（h-auto + whitespace-normal），不截断、不撑破栏宽 */}
      {axisLine.length === 0 && (
        <Button
          size="sm"
          data-tick-spines-link
          className="-ml-2 h-auto min-h-7 w-fit max-w-full shrink whitespace-normal py-1 text-start text-ink-2"
          onClick={() => useUiStore.getState().setSelectedGid(host.gid)}
        >
          {translate('tick.editSpinesOnAxes', { ns: 'inspector' })}
          <ChevronRight size={ICON_SIZE.xs} className="shrink-0 text-ink-3" aria-hidden />
        </Button>
      )}
    </div>
  )
}

/** 刻度页摘要行的名字（`inspector:element.<key>`）：与 `ROLE_PROFILES.ticks.folds` 的 `labelKey` 同源 */
const FOLD_LABEL: Record<string, string> = {
  placement: 'foldTickPlacement',
  minor: 'foldTickMinor',
  numformat: 'foldTickFormat',
  fontcolor: 'foldTickFont',
}

/* -------------------------------------------------------------------------- */
/*  多选同类元素：批量改公共属性                                                */
/* -------------------------------------------------------------------------- */

/**
 * 逐个填才有意义的属性不进批量表单：文字内容、系列名称，以及位置尺寸
 * （几何走上面的对齐工具条，批量写同一个 bbox 会把元素叠在一起）。
 */
const BATCH_SKIP = new Set(['text', 'label', 'position', 'pos_frac', 'size_mm', 'size_frac'])
const BATCH_TYPES = new Set(['number', 'color', 'bool', 'enum', 'gradient'])

/** 选中元素都有、且类型与选项一致的字段——以第一个元素的顺序和分组为准 */
function commonFields(els: ManifestElement[]): EditableField[] {
  const [first, ...rest] = els
  if (!first) return []
  return first.editable.filter((f) => {
    if (BATCH_SKIP.has(f.prop) || !BATCH_TYPES.has(f.type)) return false
    return rest.every((e) => {
      const g = e.editable.find((x) => x.prop === f.prop)
      return (
        !!g &&
        g.type === f.type &&
        JSON.stringify(g.options ?? null) === JSON.stringify(f.options ?? null)
      )
    })
  })
}

/**
 * 跨角色的公共文字样式。控件与单选**完全相同**（`TypographyControls`）：
 * 字体是带 Aa 预览的下拉、字号是数字框、B/I 是三态图标按钮、颜色是色块，
 * 不会因为选中了第二个对象就退化成 `常规 / 加粗` 的通用枚举列表。
 *
 * 只显示 manifest 交集里真有的属性；内容（`text`）刻意不给——批量改内容
 * 等于把三个标题写成同一句话。
 */
function TextStyleBatchSection({
  panel,
  elements,
}: {
  panel: PanelObject
  elements: ManifestElement[]
}) {
  const adapter = useFigureTypography(panel, elements, FIGURE_TEXT_BATCH_PROPS)
  const hasAny = FIGURE_TEXT_BATCH_PROPS.some((p) => adapter.fieldOf(p))
  return (
    // 选了几个由身份头说；这里只写分组名（2026-12-22 维护者：每张卡片去掉多余的文字）
    <Section data-text-batch title={translate('group.text', { ns: 'inspector' })}>
      {!hasAny ? (
        <p className="text-xs text-ink-3">{el('batchNoCommon')}</p>
      ) : (
        <TypographyControls adapter={adapter} labelWidth={LABEL_W} />
      )}
    </Section>
  )
}

function BatchSection({
  panel,
  elements,
  skip,
}: {
  panel: PanelObject
  elements: ManifestElement[]
  /** 已被上面的共享控件承接的属性——同一属性不出两套控件 */
  skip?: ReadonlySet<string>
}) {
  const [openGroups, setOpenGroups] = useState<Record<string, boolean>>({})
  const shared = commonFields(elements)
  // 位置控件的外侧带承接掉锚点（多选路径同样，见 `sharedLegendAnchor`）：
  // 同一属性不出两套控件，而一个裸的 x/y 数字对说不出它是「图外」
  const hasLoc = shared.some((f) => f.prop === 'loc')
  const fields = shared.filter(
    (f) => !skip?.has(f.prop) && !(hasLoc && f.prop === LEGEND_ANCHOR_PROP),
  )
  const flat = fields.filter((f) => !f.group)
  const groups = new Map<string, EditableField[]>()
  for (const f of fields) {
    if (!f.group) continue
    groups.set(f.group, [...(groups.get(f.group) ?? []), f])
  }
  const ordered = [...groups].sort((a, b) => groupRank(a[0]) - groupRank(b[0]))

  // 公共样式已由上面的 TextStyleBatchSection 承接、这里一条不剩时整段不画：
  // 紧挨着可用的样式控件再来一句「没有公共属性」是自相矛盾的
  const unsupported = mergeUnsupported(elements)
  // 多选时单元素表单整个让位给这一段——这里不渲染理由的话，「开关凭空消失」
  // 会在批量路径上原样复发（#76 的现场就在多宿主色条上，而色条常被多选）
  if (skip && !fields.length && unsupported.length === 0) return null

  const rows = (list: EditableField[]) => (
    <div className="flex flex-col gap-1.5">
      {list.map((f) => (
        <BatchFieldRow key={f.prop} panel={panel} elements={elements} field={f} />
      ))}
    </div>
  )

  return (
    <Section
      plainTitle
      title={el('batchTitle', { count: elements.length, role: roleName(elements[0].role) })}
    >
      {!fields.length ? (
        <p className="text-xs text-ink-3">{el('batchNoCommon')}</p>
      ) : (
        <>
          {rows(flat)}
          {ordered.map(([name, list], i) => {
            const open = openGroups[name] ?? false
            return (
              <SummaryRow
                key={name}
                className={cn('mx-0', i === 0 && 'mt-1.5')}
                data-fold={name}
                label={groupLabel(name)}
                value={el('foldCount', { count: list.length })}
                open={open}
                onToggle={() => setOpenGroups((s) => ({ ...s, [name]: !s[name] }))}
              >
                {rows(list)}
              </SummaryRow>
            )
          })}
        </>
      )}
      <UnsupportedProps elements={elements} />
    </Section>
  )
}

/**
 * 多选时的标记形状事实：**全体一致才给**。
 *
 * 两个散点都还是「脚本原始」，图上却一个是圆一个是方——拿第一个的形状去画
 * 就是替另一个撒谎。取值一致（这一行没显示「多个值」）不等于形状一致，
 * 那是两个不同的维度。不一致就整个不给，退回只有状态点的样子。
 *
 * `which` 选的是哪一份事实：图上此刻那个（`marker_current`），还是 override
 * 之前那个（`marker_original`，「脚本原始」那一格点下去会回到的形状）。
 * 两份各自判一致性——「此刻都是菱形」推不出「原来都是圆」，反过来也一样。
 * 原样那一份还多一种不一致：有的成员改过、有的没改（没改的那些引擎根本不发
 * 这个字段），那时同样谁的都不画。
 */
function sharedMarkerShape(
  elements: ManifestElement[],
  prop: string,
  which: 'marker_current' | 'marker_original' = 'marker_current',
): MarkerShape | undefined {
  const facts = elements.map((el) => el.editable.find((f) => f.prop === prop)?.[which])
  if (!facts.length || facts[0] === undefined) return undefined
  const head = JSON.stringify(facts[0])
  return facts.every((f) => JSON.stringify(f) === head) ? facts[0] : undefined
}

/**
 * 多选时的色图事实：**全体一致才给**（与 `sharedMarkerShape` 同一条纪律）。
 * 两张图一张自定义、一张 viridis，拿第一张的色标画渐变条就是替另一张撒谎。
 */
function sharedCmapFacts<K extends 'cmap_current' | 'cmap_original'>(
  elements: ManifestElement[],
  which: K,
): EditableField[K] | undefined {
  const facts = elements.map((el) => el.editable.find((f) => f.prop === 'cmap')?.[which])
  if (!facts.length || facts[0] === undefined) return undefined
  const head = JSON.stringify(facts[0])
  return facts.every((f) => JSON.stringify(f) === head) ? facts[0] : undefined
}

/**
 * 多选时的锚点：**全体一致才给**（与 `sharedMarkerShape` 同一条纪律）。
 *
 * 两个图例一个在右侧、一个在下方，拿第一个的锚点去画示意图就是替另一个
 * 撒谎。不一致回 null：一个外侧位都不标选中，示意图只画容器。
 */
function sharedLegendAnchor(panel: PanelObject, elements: ManifestElement[]): LegendAnchor | null {
  const anchors = elements.map((el) => legendPlacementOf(panel, el).anchor)
  const head = JSON.stringify(anchors[0] ?? null)
  return anchors.every((a) => JSON.stringify(a ?? null) === head) ? (anchors[0] ?? null) : null
}

// A reflow can expand a data interval while its authored value stays fixed.
// This ratio is independent of the panel's physical point scale.
function displayScale(field: EditableField) {
  const k = field.display_scale
  return field.type === 'number' && k && k > 0 && Number.isFinite(k) ? k : 1
}

function displayValue(field: EditableField, v: unknown) {
  return typeof v === 'number' ? v * displayScale(field) : v
}

function storedValue(field: EditableField, v: unknown) {
  return typeof v === 'number' ? v / displayScale(field) : v
}

function BatchFieldRow({
  panel,
  elements,
  field,
}: {
  panel: PanelObject
  elements: ManifestElement[]
  field: EditableField
}) {
  // 页面 pt 的量显示 / 输入都在页面上（`pagePtLens`，与单选、样式面板同一个换算）。
  // 「多个值」在**脚本值**上判：换算后碰巧相等的两个不同值仍然是多个值，不压扁
  const lens = pagePtLens(panel)
  const pageField = lens.field(field)
  const fieldOf = (el: ManifestElement) => el.editable.find((f) => f.prop === field.prop) ?? field
  const values = elements.map((el) => {
    const own = fieldOf(el)
    return displayValue(own, currentValue(panel, el.gid, own))
  })
  // Intersect numeric limits in display units, after each member's reflow.
  const bounds = (key: 'min' | 'max') => {
    if (!elements.some((el) => fieldOf(el).display_scale)) return pageField[key]
    let bound: number | undefined
    for (const el of elements) {
      const own = fieldOf(el)
      const limit = lens.field(own)[key]
      if (limit == null) continue
      const value = limit * displayScale(own)
      bound = bound == null ? value : key === 'min' ? Math.max(bound, value) : Math.min(bound, value)
    }
    return bound
  }
  const mixed =
    values.some((v) => JSON.stringify(v) !== JSON.stringify(values[0])) || elements.some((el) => fieldMixed(panel, el, field.prop))
  const first = lens.toPage(field.prop, values[0])
  const label = propLabel(field.prop, elements[0].role)
  const gesture = useFieldGesture(panel, el('batchEdit', { label }))
  // 只有色图的「脚本原样」要看别的元素（谁是谁的色条）；显示用，上一版也行
  const batchManifest = usePanelInspectorManifest(panel) ?? undefined
  // 多选里每个成员各自判断能不能预览：同时选中曲线和刻度组时，曲线照样
  // 抢先显示，刻度组安静地等后端——**不能因为有一个不支持就整批放弃**
  const previewables = elements.filter((el) => canPreviewStyle(el.role, field.prop))

  const write = (pageValue: unknown, immediate = false) => {
    const v = lens.toScript(field.prop, pageValue)
    if (previewables.length && !gesture.isOpen()) gesture.start()
    let previewed = previewables.length === elements.length
    for (const el of previewables) {
      if (!previewStyle(el.gid, el.role, field.prop, storedValue(fieldOf(el), v), markerFollows(el, panel.overrides))) previewed = false
    }
    // 只要有一个成员没预览成功就照旧走后端：宁可多渲染一次，
    // 也不能让画布上一部分元素显示新值、另一部分停在旧值
    if (field.prop === 'cmap') {
      // 色阶组整组换色：每个被写的元素清掉它所在组里其它成员的 cmap override（同一次 commit）
      setColormapOverrides(
        panel.id,
        elMsg('batchEdit', { label }),
        elements.map((item) => ({
          gid: item.gid,
          value: v,
          aliasGids: colormapAliasGids(batchManifest, item),
        })),
        previewed ? 'none' : immediate,
      )
    } else {
      setOverrides(
        panel.id,
        elMsg('batchEdit', { label }),
        elements.map((item) => ({ gid: item.gid, prop: field.prop, value: storedValue(fieldOf(item), v) })),
        previewed ? 'none' : immediate,
      )
    }
    gesture.touch()
  }

  const writeOnce = (v: unknown) => {
    write(v, true)
    gesture.end()
  }
  const overridden = elements.filter((el) =>
    isEdited(panel, el.gid, field.prop),
  )

  const control = () => {
    switch (field.type) {
      case 'number':
        // 透明度的批量行与单元素行同一种百分比控件（判据同源：isPercentField）
        if (isPercentField(field)) {
          return (
            <PercentField
              value={first}
              mixed={mixed}
              min={field.min}
              max={field.max}
              step={field.step}
              ariaLabel={label}
              onChange={(v) => write(v)}
              onScrubStart={gesture.start}
              onScrubEnd={gesture.end}
            />
          )
        }
        return (
          <NumberField
            half
            value={mixed ? 0 : Number(first ?? 0)}
            mixed={mixed}
            min={bounds('min')}
            max={bounds('max')}
            step={field.step ?? 1}
            precision={2}
            unit={engineUnit(field.unit)}
            onChange={(v) => write(v)}
            onScrubStart={gesture.start}
            onScrubEnd={gesture.end}
          />
        )
      case 'color':
        // 带「跟随边框」的颜色（纹理颜色）：每个成员各读各的，全体都跟随才算跟随
        if (hasFollowEdge(field)) {
          const reads = elements.map((item) => {
            const own = item.editable.find((f) => f.prop === field.prop) ?? field
            return hatchColorReading(
              currentValue(panel, item.gid, own),
              own,
              isEdited(panel, item.gid, field.prop),
            )
          })
          return (
            <HatchColorField
              ariaLabel={label}
              // 色号混不混按**显示的**色号算：都写着 `edge` 的成员边色不同，原始值相同却显示不同色（Codex #972 r4251281733）
              mixed={reads.some((r) => r.hex !== reads[0].hex)}
              hex={reads[0].hex}
              follows={
                reads.every((r) => r.follows) ? true : reads.some((r) => r.follows) ? 'mixed' : false
              }
              onColor={(v) => write(v, true)}
              onFollow={(follow) => {
                if (follow) return writeOnce(FOLLOW_EDGE)
                // 固定成**各自**此刻显示的色号（边色不同的成员不被压成同一个色）
                setOverrides(
                  panel.id,
                  elMsg('batchEdit', { label }),
                  elements.map((item, i) => ({ gid: item.gid, prop: field.prop, value: reads[i].hex })),
                  true,
                )
                gesture.end()
              }}
              onGestureEnd={gesture.end}
            />
          )
        }
        // 不一致时色块自己说「多个值」（`ColorField mixed`）：不画任何一个颜色，
        // value 只当取色盘的起点（第一个成员的真色）
        return (
          <ColorField
            ariaLabel={label}
            mixed={mixed}
            value={String(first ?? '#000000')}
            onChange={(v) => write(v, true)}
            onGestureEnd={gesture.end}
            onPalette={elements.every((el) => paletteLink(el, field.prop)) ? revealPaletteSection : undefined}
          />
        )
      case 'gradient': {
        // 多选的渐变峰：两端颜色写给全部成员；方向 / screen_start 是各成员自己的引擎事实
        // （正向与反向 y 轴的两条渐变一起选时不能互相覆盖），逐成员各取各的
        const grad = readGradientWithFact(first, field.value)
        if (!grad) return null
        return (
          <GradientStopsField
            value={grad}
            label={label}
            mixed={mixed}
            onChange={(stops) => {
              setOverrides(
                panel.id,
                elMsg('batchEdit', { label }),
                elements.map((item) => {
                  const own = item.editable.find((f) => f.prop === field.prop) ?? field
                  const g = readGradientWithFact(currentValue(panel, item.gid, own), own.value) ?? grad
                  return { gid: item.gid, prop: field.prop, value: gradientPayload(stops, g) }
                }),
                true,
              )
              gesture.touch()
            }}
            onGestureEnd={gesture.end}
          />
        )
      }
      case 'bool':
        // 不一致时开关是第三态（滑块居中 + 短横、aria-checked="mixed"），点一下全部设为开
        return <Toggle aria-label={label} mixed={mixed} checked={!mixed && !!first} onChange={writeOnce} />
      case 'enum': {
        // **视觉选择器不因为多选而退化**：线型仍是真实线段预览、marker 仍是
        // 图形网格、图例位置仍是 3×3 网格。同一个属性在单选与多选下是同一种
        // 视觉语言——这是本轮的核心纪律（docs/ux/UX_CONSISTENCY_PASS.md）。
        // 取值不一致时传 null：一个格子都不标选中，也不把「空」当自定义值。
        const v = mixed ? null : String(first ?? '')
        const opts = field.options ?? []
        const kind = controlKindOf(elements[0].role, field)
        const picker = () => {
          switch (kind) {
            case 'line-style':
              return <LineStylePicker value={v} options={opts} onChange={writeOnce} ariaLabel={label} />
            case 'marker':
              return (
                <MarkerPicker
                  value={v}
                  options={opts}
                  current={sharedMarkerShape(elements, field.prop)}
                  original={sharedMarkerShape(elements, field.prop, 'marker_original')}
                  onChange={writeOnce}
                  ariaLabel={label}
                />
              )
            case 'hatch':
              return <HatchPicker value={v} options={opts} onChange={writeOnce} ariaLabel={label} />
            case 'colormap':
              // 事实**全体一致才给**（与 `sharedMarkerShape` 同一条纪律）；
              // 「脚本原样」清的是每个成员（连同它的色条 / mappable）上的 override
              return (
                <ColormapPicker
                  value={mixed ? null : isCmapDefinition(first) ? first : String(first ?? '')}
                  acceptsDefinition={elements.every((item) => fieldOf(item).accepts_definition)}
                  options={opts}
                  onChange={writeOnce}
                  ariaLabel={label}
                  current={sharedCmapFacts(elements, 'cmap_current')}
                  original={sharedCmapFacts(elements, 'cmap_original')}
                  onRestore={() =>
                    clearOverrides(
                      panel.id,
                      elMsg('resetProp', { label }),
                      elements
                        .flatMap((item) => colormapAliasGids(batchManifest, item))
                        .map((gid) => ({ gid, prop: field.prop })),
                    )
                  }
                />
              )
            case 'legend-position':
              // **多选也要给外侧带**：能力凭空消失是最坏的那种（#142 评审 P1）。
              // 锚点取值不一致时传 null——那时一个外侧位都不标选中，示意图
              // 也只画容器，不画一个猜的方块
              return (
                <LegendPositionPicker
                  value={v}
                  options={opts}
                  onChange={writeOnce}
                  ariaLabel={label}
                  anchor={sharedLegendAnchor(panel, elements)}
                  anchorSupported={elements.every((e) =>
                    e.editable.some((f) => f.prop === LEGEND_ANCHOR_PROP),
                  )}
                  anchorRange={legendAnchorRange(elements[0])}
                  onPlace={(next) => setLegendPlacement(panel.id, elements, next)}
                />
              )
            case 'centering':
              // 与单选同一个开关；不一致时是第三态，点一下全部设为居中
              return (
                <Toggle
                  aria-label={label}
                  mixed={mixed}
                  checked={!mixed && v === 'glyph'}
                  onChange={(on) => writeOnce(on ? 'glyph' : 'layout')}
                />
              )
            case 'arrow-style':
              return <ArrowStylePicker value={v} options={opts} onChange={writeOnce} ariaLabel={label} />
            case 'font':
              // 本机字体族接在首选项后面（唯一的并表出处 `withMachineFamilies`）
              {
                const merged = withMachineFamilies(
                  field,
                  batchManifest?.font_families,
                  batchManifest?.font_family_names,
                )
                const fontOpts = merged?.options ?? opts
                const fm = fontFamilySelectModel({
                  value: mixed ? '' : String(first ?? ''),
                  options: fontOpts,
                  labels: merged?.option_labels,
                  faces: merged?.option_faces,
                  onChange: writeOnce,
                })
                return (
                  <Select
                    className="min-w-0 flex-1"
                    value={fm.value}
                    placeholder={el('mixedValues')}
                    onChange={fm.onChange}
                    options={fm.options}
                    title={fm.title}
                    ariaLabel={label}
                  />
                )
              }
            default:
              return (
                <Select
                  value={mixed ? '' : String(first ?? '')}
                  placeholder={el('mixedValues')}
                  onChange={(x) => writeOnce(x)}
                  options={opts.map((o) => ({ value: o, label: optionLabel(field.prop, o) }))}
                  ariaLabel={label}
                />
              )
          }
        }
        // 「多个值」由控件自己说（Select 的占位、样张格一格不选），行尾不再补一句字（§9.2 P0-1）
        return picker()
      }
      default:
        return null
    }
  }

  // 多选的修改状态有三档：全部改过 = 实心点，只改了几个 = 空心环（部分修改），没改 = 无
  const modified =
    overridden.length === 0 ? 'none' : overridden.length === elements.length ? 'all' : 'some'
  return (
    <div>
      <Row
        label={labeledWithState(label, modified)}
        labelWidth={LABEL_W}
        status={
          overridden.length > 0 ? (
            <ResetChip
              label={label}
              hint={
                overridden.length === elements.length
                  ? el('backToScript')
                  : el('backToScriptPartial', { count: overridden.length })
              }
              onReset={() =>
                clearOverrides(
                  panel.id,
                  elMsg('resetProp', { label }),
                  field.prop === 'cmap'
                    ? // 色阶组：与色图选择器的「恢复到脚本」同一口径，整组清
                      elements
                        .flatMap((item) => colormapAliasGids(batchManifest, item))
                        .map((gid) => ({ gid, prop: field.prop }))
                    : overridden.map((item) => ({ gid: item.gid, prop: field.prop })),
                )
              }
            />
          ) : undefined
        }
      >
        {control()}
      </Row>
    </div>
  )
}

/** 当前值：优先取尚未渲染回来的 override，保证输入即时反馈 */
/** xlim / ylim 所在的轴此刻是不是对数刻度（对数轴没有 ≤0 的范围端点） */
function isLogRange(prop: string, element: ManifestElement, panel: PanelObject): boolean {
  const scaleProp = prop === 'xlim' ? 'xscale' : prop === 'ylim' ? 'yscale' : null
  const f = scaleProp ? element.editable.find((x) => x.prop === scaleProp) : undefined
  return !!f && currentValue(panel, element.gid, f) === 'log'
}

function currentValue(panel: PanelObject, gid: string, field: EditableField): unknown {
  const ov = fieldOverride(panel, gid, field.prop, field)
  return ov ? (field.prop === 'fontfamily' ? figurePrimaryValue(ov.value, field.value) : ov.value) : field.value
}

/**
 * 色条此刻的方向。**多宿主色条不宣称 `orientation`**（引擎的 guard，issue #69
 * ——反解新矩形时只拿得到第一个宿主，翻转会把排版弄坏），那时从 bbox 反推：
 * 窄而高 = 竖直。这是观察到的事实，不是猜——它只用来画那几个延伸预览的形状。
 */
function colorbarOrientationOf(panel: PanelObject, element: ManifestElement): string {
  const field = element.editable.find((x) => x.prop === 'orientation')
  if (field) return String(currentValue(panel, element.gid, field) ?? 'vertical')
  const box = element.bbox
  return box && box[2] < box[3] ? 'vertical' : 'horizontal'
}

/**
 * 「住在别人里面」的元素的容器名：gid 去掉最后一段就是宿主（`axes_0.legend`
 * → `axes_0`）。图例的九宫格用它说清参照范围（审计 T17）。宿主不在 manifest
 * 里（fig.legend、脚本自造）时回 undefined——不写比写一个猜的名字好。
 */
function containerLabelOf(
  manifest: Manifest | null | undefined,
  element: ManifestElement,
): string | undefined {
  const m = element.gid.match(/^(.+)\.[^.]+$/)
  const host = m ? manifest?.elements.find((e) => e.gid === m[1]) : undefined
  return host ? engineLabel(host.label) : undefined
}

/**
 * 取色面板底部「配色 ›」的去处：只给推荐配色会去上色的那条颜色字段（`PALETTE_PROP`：曲线的 color、
 * 散点 / 柱形系列的 facecolor，外加单根柱的 facecolor；引擎标了「不是系列」的除外）——文字、坐标轴这些颜色不归配色方案管，不给入口。
 */
function paletteLink(element: ManifestElement, prop: string): (() => void) | undefined {
  // 单根柱（系列里的一根）也给：新手多半先点到一根柱上；配色方案照样按类别逐柱上色（ADR 0210 修订 2026-12-11）
  const target = element.role === 'bar' ? 'facecolor' : PALETTE_PROP[element.role]
  if (!paletteUi() || target !== prop || element.palette_series === false) return undefined
  return revealPaletteSection
}

function FieldRow({
  panel,
  element,
  field,
}: {
  panel: PanelObject
  element: ManifestElement
  field: EditableField
}) {
  // 以 pt 计的量显示、钳位、输入都在页面上（`pagePtLens`，与样式面板 / 问题面板同一个
  // 换算）；写 override 与局部预览之前在 `write` 里换回脚本值。表外的字段原样进出
  const lens = pagePtLens(panel)
  const pageField = lens.field(field)
  const value = lens.toPage(field.prop, displayValue(field, currentValue(panel, element.gid, field)))
  /** 这个元素自己的成员取值就不一样（各点的颜色、各根柱的透明度）：控件写「多个值」 */
  const mixed = fieldMixed(panel, element, field.prop)
  /** 同一个元素上另一条字段此刻的值（override 优先）：色条预览要看色图与方向 */
  const siblingValue = (prop: string) => {
    const other = element.editable.find((x) => x.prop === prop)
    return other ? currentValue(panel, element.gid, other) : undefined
  }
  /** 同一个元素上 `cmap` 字段的只读事实：白名单之外的色图，小色条预览靠它上色 */
  const siblingCmapFacts = () =>
    cmapFactsOf(siblingValue('cmap'), field.cmap_current ?? element.editable.find((x) => x.prop === 'cmap')?.cmap_current)
  // 只有图例项的绑定控件要看别的元素（源对象的名字）；显示用，上一版也行
  const rowManifest = usePanelInspectorManifest(panel) ?? undefined
  const backgroundOriginal = artifactBackgroundOriginal(panel, useExactPanelManifest(panel))
  const gidRef = useRef<string>('')
  const autoFocus = useCallback(
    (el: { focus(): void; select(): void } | null) => {
      // 只在切到新元素的那一次抢焦点，后续重渲染不打断用户
      if (!el || gidRef.current === element.gid) return
      gidRef.current = element.gid
      // ⌘V / ⌘D 建出的副本是程序替用户选中的：不抢焦点（抢了，紧接着的 ⌘Z 会被「内容」框吃掉，#2864）
      if (takeCopyFocusSkip(element.gid)) return
      // 双击弹出的快捷编辑正开着：焦点属于弹层里的内容框，这里不抢
      if (useQuickEdit.getState().target) return
      // 图内指针手势正在选中或拖动元素。浏览器随后会把焦点交给画布；
      // 先聚焦并全选一次会立刻触发失焦、结束文字事务，还留下会截走复制的选区。
      if (useInteractionStore.getState().kind === 'element' && hasActivePointerGesture()) return
      // 键盘用户正在元素树里漫游（焦点在树行上，漫游即选中）：抢过来会把
      // 方向键导航当场掐断——走到任何文字元素树就再也走不下去（issue #37）。
      // 其他入口仍保留「选中即可打字」的便利。
      const ae = document.activeElement
      if (ae instanceof HTMLElement && ae.closest('[role="tree"]')) return
      el.focus()
      el.select()
    },
    [element.gid],
  )
  const label = propLabel(field.prop, element.role)
  // enum 的视觉控件按展示注册表分派；剩下的按字段类型走。**这一句必须排在
  // 「已修改」之前**：图例位置那行是合并控件，它拥有的 prop 不止一条，而
  // 「已修改」与恢复按钮都要按那一组算。
  const kind = controlKindOf(element.role, field)
  /**
   * 这一行的控件**拥有**哪些 prop。
   *
   * 绝大多数字段只拥有它自己。图例位置那行是个合并控件：`LegendPositionPicker`
   * 一次写下 `loc` + `loc_anchor`，并顺手删掉拖动留下的 `loc_frac`
   * （`legendPlacementPlan`）。而 `loc_anchor` 正因为被它承接了，通用列表里
   * **没有第二个入口**能清——只清 `field.prop` 的话，「恢复位置」之后锚框还在，
   * 图例仍然在图外，用户除非连带重置别的无关 override，否则没有任何办法把这
   * 一组属性单独还原回脚本原值（本轮评审 P2）。
   *
   * 清单只有 `LEGEND_PLACEMENT_PROPS` 那一份，这里**不抄第二份**：一个控件写
   * 了哪些 prop 与它的重置清哪些 prop 必须是同一句话，分成两份写就会漂。
   */
  const ownedProps: readonly string[] =
    kind === 'legend-position' ? LEGEND_PLACEMENT_PROPS : [field.prop]
  /**
   * 脚本逐柱分了颜色的柱组（manifest `palette_groups`，≥ 2 种颜色）：填充色一行不再是一个色值框，
   * 而是每种颜色一个色块、各自能改，改一个 = 那一种颜色的几根柱一起换（维护者 2026-12-14：
   * 「四个不同的组就希望是四个不同的颜色，可以单独修改」）。整组填充色已被改成一个颜色时照旧一个框。
   */
  const barGroups =
    field.prop === 'facecolor' && element.role === 'bar_series' && rowManifest && !readPanelOverride(panel, element.gid, 'facecolor')
      ? barColorGroups(element, editableLookup(rowManifest))
      : null
  const groupMode = !!barGroups && barGroups.length >= 2
  const overridden = groupMode
    ? barGroups.flat().some((gid) => isSharedValueEdited(panel, gid, 'facecolor'))
    : ownedProps.some((prop) => isSharedValueEdited(panel, element.gid, prop))
  /** 恢复到脚本：这个控件拥有的**全部** override 进同一次修改（一条历史、一次渲染） */
  const resettable = !(element.gid === 'figure' && field.prop === 'transparent' &&
    backgroundOriginal !== undefined && value === backgroundOriginal)
  const resetOwned = () => {
    if (groupMode) {
      return clearOverrides(
        panel.id,
        elMsg('resetProp', { label }),
        barGroups.flat().map((gid) => ({ gid, prop: 'facecolor' })),
      )
    }
    // 色阶组整组换色：回到脚本原样也要整组清——同组别的成员（例如多选时一起写过的那个）还留着
    // cmap override 的话，它会立刻把改过的色图广播回来，重置看起来没生效（#1159 评审）
    if (field.prop === 'cmap') {
      return clearOverrides(
        panel.id,
        elMsg('resetProp', { label }),
        colormapAliasGids(rowManifest, element).map((gid) => ({ gid, prop: 'cmap' })),
      )
    }
    if (ownedProps.length === 1) return clearOverride(panel.id, element.gid, field.prop)
    clearOverrides(
      panel.id,
      elMsg('resetProp', { label }),
      ownedProps.map((prop) => ({ gid: element.gid, prop })),
    )
  }
  // 标签列定宽 + 自身截断：中文标签长短不一，控件列不能被挤或被压。
  // 已修改的属性带一个状态点（形状而非仅颜色）+ sr-only 文案 + 行尾的恢复按钮，
  // 三重表达「这个值来自你的修改，不是脚本」。
  // 单位或语义会被读错的字段带一句短提示（没有问号按钮，见展示注册表）
  const hintKey = fieldHintKey(field.prop)
  const hint = hintKey ? el(`hint.${hintKey}`) : undefined
  // 修改点悬挂在标签左边 8px（不推字），折两行不截省略号——与卡片里的行同一份 `labeledWithState`
  const labelBody = labeledWithState(label, overridden)
  const labelNode = hint ? <Tip label={hint} side="left">{labelBody}</Tip> : labelBody
  const gesture = useFieldGesture(panel, el('editProp', { label }))
  // 对数轴上被拒的非正范围：框里的字要退回当前值，靠换 key 重挂
  const [rejectTick, setRejectTick] = useState(0)
  const previewable = canPreviewStyle(element.role, field.prop)

  /**
   * 写一个值。
   *
   * 能局部预览的字段：先把新样子贴到 SVG 上（rAF 合并），**这一轮完全不发
   * 后端**（render:'none'）——文档改动照旧经过 documentStore.commit，历史
   * 一条不少，只是 matplotlib 等到这一轮结束才跑一次。scrub 没起手（直接
   * 敲数字回车）时就地开一轮，由安静计时收尾。
   *
   * 预览没生效（不在能力表里 / gid 在 SVG 里查不到 / 值类型不对）就原路走
   * 后端——immediate 参数照旧生效，行为与改动前一字不差。
   */
  const write = (pageValue: unknown, immediate = false) => {
    const v = storedValue(field, lens.toScript(field.prop, pageValue))
    if (previewable && !gesture.isOpen()) gesture.start()
    const previewed = previewable && previewStyle(element.gid, element.role, field.prop, v, markerFollows(element, panel.overrides))
    if (field.prop === 'cmap') {
      // 色阶组任一成员改 cmap = 整组改：同一次 commit 清掉同组其它成员的 cmap override（文档里只留一条）
      setColormapOverride(
        panel.id,
        element.gid,
        v,
        colormapAliasGids(rowManifest, element),
        previewed ? 'none' : immediate,
      )
    } else {
      setOverride(panel.id, element.gid, field.prop, v, previewed ? 'none' : immediate)
    }
    gesture.touch()
  }

  /** 逐柱分色的一种颜色：这几根柱一起写（一条历史）；能贴 SVG 的先贴、这一轮不发后端，同 `write` */
  const writeGroup = (gids: string[], v: string) => {
    if (!gesture.isOpen()) gesture.start()
    const previewed = gids.map((gid) => previewStyle(gid, 'bar', 'facecolor', v)).every(Boolean)
    setOverrides(panel.id, elMsg('editProp', { label }), gids.map((gid) => ({ gid, prop: 'facecolor', value: v })), previewed ? 'none' : true)
    gesture.touch()
  }
  /** 一根柱此刻的填充色（override 优先）；`barColorGroups` 只收暴露 facecolor 的柱，取不到只在清单换代的瞬间 */
  const barFace = (gid: string) => {
    const own = rowManifest?.elements.find((e) => e.gid === gid)?.editable.find((f) => f.prop === 'facecolor')
    return own ? String(currentValue(panel, gid, own) ?? '') : ''
  }

  /** 一次性的离散动作（开关）：写一次当场收尾，一条历史 + 一次权威渲染 */
  const writeOnce = (v: unknown) => {
    write(v, true)
    gesture.end()
  }

  const beginTxn = gesture.start
  // 结束事务 = 这一轮连续调整定稿：把挂起的那次立刻发出去，
  // 并保证最终那张不是拖动期的降质预览（见 flushRender）
  const endTxn = gesture.end

  /** 每种控件都套同一个壳：标签列 + 控件 + （已修改时）恢复到脚本 */
  const wrap = (children: ReactNode, align: 'center' | 'start' = 'center') => (
    <Row
      label={labelNode}
      labelWidth={LABEL_W}
      align={align}
      // 恢复钮住在常驻的 20px 状态槽里：出现 / 消失都不挪动控件（2026-10-07 §9.2 P0-3）
      status={
        overridden && resettable ? (
          <ResetChip label={label} hint={resetHint(field.prop)} onReset={resetOwned} />
        ) : undefined
      }
    >
      {children}
    </Row>
  )

  const enumValue = String(value ?? '')
  const enumOptions = field.options ?? []
  switch (kind) {
    case 'line-style':
      return wrap(
        <LineStylePicker
          value={enumValue}
          options={enumOptions}
          onChange={writeOnce}
          ariaLabel={label}
        />,
      )
    case 'marker':
      return wrap(
        <MarkerPicker
          value={enumValue}
          options={enumOptions}
          // 刚换了取值、画面还没回来：引擎给的形状说的是上一个取值，只有半填充仍然算数
          current={field.prop.endsWith('marker') && enumValue !== String(field.value ?? '') ? freshMarkerShape(enumValue, field.marker_current) : field.marker_current}
          original={field.marker_original}
          onChange={writeOnce}
          ariaLabel={label}
        />,
      )
    case 'hatch':
      return wrap(
        <HatchPicker
          value={enumValue}
          options={enumOptions}
          onChange={writeOnce}
          ariaLabel={label}
        />,
      )
    case 'colormap':
      // 白名单之外的色图（脚本自定义 / `Blues`）长什么样由引擎的两条事实说
      // （`cmap_current` / `cmap_original`）；「脚本原样」那一格清的是这份色图
      // 状态落在哪儿的 override——色条 ↔ mappable 两个 gid 一起清
      return wrap(
        <ColormapPicker
          value={isCmapDefinition(value) ? value : enumValue}
          acceptsDefinition={field.accepts_definition}
          options={enumOptions}
          onChange={writeOnce}
          ariaLabel={label}
          current={field.cmap_current}
          original={field.cmap_original}
          onRestore={() =>
            clearOverrides(
              panel.id,
              elMsg('resetProp', { label }),
              colormapAliasGids(rowManifest, element).map((gid) => ({ gid, prop: field.prop })),
            )
          }
        />,
      )
    case 'centering':
      // 文字上下居中（ADR 0241）：一个开关，写回仍是引擎的两值 glyph / layout
      return wrap(
        <Toggle aria-label={label} checked={value === 'glyph'} onChange={(on) => writeOnce(on ? 'glyph' : 'layout')} />,
      )
    case 'projection':
      // 透视 / 正交各一个小立方体（审计 T24）；写入值仍是 matplotlib 的 proj_type
      return wrap(
        <ProjectionPicker
          value={enumValue}
          options={enumOptions}
          onChange={writeOnce}
          ariaLabel={label}
        />,
      )
    case 'colorbar-orientation':
      // 用当前色图画的小色条做选项预览（审计 T23），不是两个文字下拉
      return wrap(
        <ColorbarOrientationPicker
          value={enumValue}
          options={enumOptions}
          onChange={writeOnce}
          ariaLabel={label}
          cmap={cmapName(siblingValue('cmap') ?? field.cmap_current?.name)}
          cmapFacts={siblingCmapFacts()}
          reversed={element.colorbar_reversed}
        />,
      )
    case 'colorbar-extend':
      return wrap(
        <ColorbarExtendPicker
          value={enumValue}
          options={enumOptions}
          onChange={writeOnce}
          ariaLabel={label}
          cmap={cmapName(siblingValue('cmap') ?? field.cmap_current?.name)}
          cmapFacts={siblingCmapFacts()}
          orientation={colorbarOrientationOf(panel, element)}
          reversed={element.colorbar_reversed}
        />,
      )
    case 'legend-position':
      // 内 / 外两带是同一个控件：`loc` 与 `loc_anchor` 一次写下（一条撤销、
      // 一次渲染），锚点那条字段在不在决定外侧带出不出现
      return wrap(
        <LegendPositionPicker
          value={enumValue}
          options={enumOptions}
          onChange={writeOnce}
          ariaLabel={label}
          containerLabel={containerLabelOf(rowManifest, element)}
          anchor={toLegendAnchor(siblingValue(LEGEND_ANCHOR_PROP))}
          anchorSupported={element.editable.some((f) => f.prop === LEGEND_ANCHOR_PROP)}
          anchorRange={legendAnchorRange(element)}
          onPlace={(next) => setLegendPlacement(panel.id, [element], next)}
        />,
        // 内 / 外两带有五行高，标签垂直居中会掉到控件半腰上
        'start',
      )
    case 'legend-binding':
      // 「恢复跟随」与「断开」都是一次多条 override 的结构性动作，走 store 的
      // restoreLegendEntryFollow / detachLegendEntry（各一条历史）：断开要把此刻的
      // 五条示意线样式一起写进文档，重开后才是同一条示意线（#414）
      return wrap(
        <LegendBindingControl
          panel={panel}
          manifest={rowManifest}
          element={element}
          onSetCustom={() => detachLegendEntry(panel.id, element)}
        />,
      )
    case 'arrow-style':
      return wrap(
        <ArrowStylePicker
          value={enumValue}
          options={enumOptions}
          onChange={writeOnce}
          ariaLabel={label}
        />,
      )
    case 'font': {
      const merged = withMachineFamilies(field, rowManifest?.font_families, rowManifest?.font_family_names)
      const fontOpts = merged?.options ?? enumOptions
      const selection = figureFontChoice(effectiveOverride(panel.overrides, element.gid, 'fontfamily')?.value)
      const latinOnly = new Set(rowManifest?.font_latin_only_families ?? [])
      const allowedOptions = selection ? fontOpts.filter((o) => latinOnly.has(o) || o === enumValue) : fontOpts
      const fm = fontFamilySelectModel({
        value: enumValue,
        options: allowedOptions,
        labels: merged?.option_labels,
        faces: merged?.option_faces,
        onChange: (v) => {
          if (selection && !latinOnly.has(v)) return
          setFigureFontChoice(panel.id, [element.gid], 'primary', v, elMsg('editProp', { label }))
        },
      })
      const fallbackNames = selection && !fontOpts.includes(selection.fallback) ? [selection.fallback, ...fontOpts] : fontOpts
      if (!field.font_fallback_selection) {
        return wrap(<Select value={fm.value} onChange={fm.onChange} options={fm.options} title={fm.title} ariaLabel={label} />)
      }
      // 一行两格：英文字体（宽）+ 中文字体（窄）；英文字体自带中文字形时中文那格置灰（悬停说明原因）
      const shadowed = !!selection && !latinOnly.has(enumValue)
      const cjkLabel = translate('textBar.cjkFallback', { ns: 'inspector' })
      const cjkTitle = shadowed
        ? translate('textBar.cjkFallbackShadowed', { ns: 'inspector' })
        : selection ? fontFamilyOptionLabel(selection.fallback, merged?.option_labels, fallbackNames) : translate('textBar.cjkFallbackAuto', { ns: 'inspector' })
      // 两格各自可恢复（注册表「并成一行的两条字段仍各自可恢复」）：状态槽放 ResetPairChip，
      // 只清自己那一项；两项都改了给小菜单，「两项都恢复」清整条 override、一条历史
      const latinLabel = translate('textBar.latinFont', { ns: 'inspector' })
      const dirtyFonts = [
        ...(isFontPartEdited(panel, element.gid, 'primary') ? [{ prop: 'primary', label: latinLabel }] : []),
        ...(isFontPartEdited(panel, element.gid, 'fallback') ? [{ prop: 'fallback', label: cjkLabel }] : []),
      ]
      return <Row
        label={labelNode}
        labelWidth={LABEL_W}
        align="center"
        status={
          <ResetPairChip
            label={label}
            fields={dirtyFonts}
            onReset={(props, resetLabel) => {
              if (props.length > 1) return clearOverride(panel.id, element.gid, 'fontfamily')
              setFigureFontChoice(panel.id, [element.gid], props[0] === 'primary' ? 'primary' : 'fallback', undefined, elMsg('resetProp', { label: resetLabel }))
            }}
          />
        }
      ><>
        <div className="min-w-0 flex-1">
          <Select className="gap-0.5 pl-2 pr-1.5" value={fm.value} onChange={fm.onChange} options={fm.options} title={fm.title ?? (fm.value ? fontFamilyOptionLabel(fm.value, merged?.option_labels, fontOpts) : undefined)} ariaLabel={translate('textBar.latinFont', { ns: 'inspector' })} />
        </div>
        <span className="contents" data-prop={propertyPathOf('figureText', 'fontFallback') ?? undefined}>
          <div data-font-fallback-cell className="w-[66px] shrink-0">
            <Select
              className="gap-0.5 px-1"
              ariaLabel={cjkLabel}
              prefix={translate('textBar.cjkPrefix', { ns: 'inspector' })}
              disabled={shadowed}
              triggerLabel={cjkFontShortName(selection ? fontFamilyOptionLabel(selection.fallback, merged?.option_labels, fallbackNames) : translate('textBar.cjkFallbackAuto', { ns: 'inspector' }))}
              title={cjkTitle}
              value={selection?.fallback ?? '__auto__'}
              onChange={(v) => setFigureFontChoice(panel.id, [element.gid], 'fallback', v === '__auto__' ? null : v, elMsg('editProp', { label: cjkLabel }))}
              options={[
                { value: '__auto__', label: translate('textBar.cjkFallbackAuto', { ns: 'inspector' }) },
                ...fallbackNames.map((v) => ({ value: v, label: fontFamilyOptionLabel(v, merged?.option_labels, fallbackNames) })),
              ]}
            />
          </div>
        </span>
      </></Row>
    }
    case 'aspect':
      // 纵横比：自动 / 等比例 / 自定义比例——绝不落进下面 text 那一支的富文本编辑器。
      // 自定义档是两行（分段控件 + 数字框），标签对齐第一行，不悬在两行中间
      return wrap(
        <AspectControl
          value={value}
          label={label}
          onPick={writeOnce}
          onRatio={(v) => write(v)}
          onScrubStart={beginTxn}
          onScrubEnd={endTxn}
        />,
        'start',
      )
    case 'effect':
      // 背景 / 描边：关着只给「＋添加」，开了才铺参数（从属字段由展示注册表
      // 按开关收放）。关掉连同从属字段的 override 一起清——一条历史、一次渲染
      return wrap(
        <EffectToggle
          on={value === true}
          label={label}
          addLabel={translate(
            field.prop === 'stroke_enabled' ? 'text.addBorder' : 'text.addBackground',
            { ns: 'inspector' },
          )}
          onAdd={() => writeOnce(true)}
          onOff={() => disableTextEffect(panel.id, element.gid, field.prop)}
        />,
      )
    case 'percent':
      // 透明度：显示 75%、写回 0.75——换算只在 PercentField 一处
      return wrap(
        <PercentField
          value={value}
          mixed={mixed}
          min={field.min}
          max={field.max}
          step={field.step}
          ariaLabel={label}
          onChange={(v) => write(v)}
          onScrubStart={beginTxn}
          onScrubEnd={endTxn}
        />,
      )
    default:
      break
  }

  switch (field.type) {
    case 'text': {
      const text = String(value ?? '')
      return wrap(
        <>
          {/* 所见即所得（ADR 0152）：粗斜体 / 上下标在框里直接显示，存储仍是 mathtext 字符串 */}
          <RichTextField
            // 名字 = 标签列那句可见文字，同一个表达式（axe `label`）
            aria-label={label}
            // 选中带文字的元素就直接可以打字，不用再点一次输入框
            ref={autoFocus}
            maxRows={4}
            value={text}
            codec={figureTextCodec}
            // 公式块按图上画它的那张脸排（含这次编辑会让公式跟正文的情形）；源码模式下方出预览条
            mathFamily={figureMathFamily(panel, element, text)}
            sizePx={13}
            onFocus={beginTxn}
            onBlur={endTxn}
            onChange={(next) => {
              // 用了样式 / 公式而字体族没改过：同一次编辑里让公式字体跟正文（ADR 0152 PR 5）
              const follow = mathFontFollow(panel, element, next)
              if (follow) setOverride(panel.id, element.gid, 'fontfamily', follow, false)
              write(next)
            }}
            // 契约与画布文字一致：Enter 提交，⌥/⌘/Ctrl+Enter 换行；Esc 也是提交
            onEnter={blurActive}
            onEscape={blurActive}
            testId="figure-text-content"
            extra={<TextCaseMenu text={text} onChange={(next) => write(next, true)} />}
          />
        </>,
        // 标签与多行输入框顶对齐（2026-09-11 用户反馈）：居中会让「内容」悬在框的半腰
        'start',
      )
    }

    case 'number':
      return wrap(
        <>
          <NumberField
            half
            value={Number(value ?? 0)}
            mixed={mixed}
            min={pageField.min == null ? undefined : pageField.min * displayScale(field)}
            max={pageField.max == null ? undefined : pageField.max * displayScale(field)}
            step={field.step ?? 1}
            precision={2}
            unit={engineUnit(field.unit)}
            // 可达名：标签只是**旁边的一段文字**，没有任何东西把它和这个输入框
            // 连起来——走查的 AX 树里这些框读出来就是「编辑框 1.1」，用户听不出
            // 改的是线宽还是端帽长度（axe 的 label 规则按 critical 报）。带单位，
            // 与成对数值框的写法一致（`axisAriaLabel`）。
            ariaLabel={field.unit ? `${label} (${engineUnit(field.unit)})` : label}
            // 短提示同时挂在输入框上：标签那个气泡只有鼠标够得着，`title`
            // 是这个控件的**描述**，键盘与读屏都拿得到
            title={hint}
            onChange={(v) => write(v)}
            onScrubStart={beginTxn}
            onScrubEnd={endTxn}
          />
        </>
      )

    case 'gradient': {
      // 渐变色带的两端颜色：两个色块 + 渐变条，取色同「填充颜色」是连续动作（事务由 gesture 收口）
      const grad = readGradientWithFact(value, field.value)
      if (!grad) return null
      return wrap(
        <GradientStopsField
          value={grad}
          label={label}
          onChange={(stops) => write(gradientPayload(stops, grad), true)}
          // 换图例色块是一次离散的选择：一条历史，不开取色那种连续事务
          onLink={(ref) => writeOnce(gradientPayload(grad.stops, grad, ref))}
          onGestureEnd={gesture.end}
        />,
      )
    }
    case 'color':
      if (groupMode) {
        // 每种颜色一个色块（与图里的顺序一致）；一种颜色里的柱被分别改过而不一致时，那一块画「多个值」
        return wrap(
          <div data-bar-group-colors className="flex flex-wrap items-center gap-1.5">
            {barGroups.map((gids, k) => {
              const faces = gids.map(barFace)
              return (
                <ColorField
                  key={gids[0]}
                  swatchOnly
                  ariaLabel={`${label} ${k + 1}`}
                  value={faces[0]!}
                  mixed={faces.some((f) => f.toLowerCase() !== faces[0]!.toLowerCase())}
                  onChange={(v) => writeGroup(gids, v)}
                  onGestureEnd={gesture.end}
                  // 每一块都给「配色 ›」：换整套颜色走配色方案（各组仍各是一种颜色）
                  onPalette={paletteLink(element, field.prop)}
                />
              )
            })}
          </div>,
        )
      }
      if (hasFollowEdge(field)) {
        const read = hatchColorReading(value, field, overridden)
        return wrap(
          <HatchColorField
            ariaLabel={label}
            hex={read.hex}
            follows={read.follows}
            onColor={(v) => write(v, true)}
            onFollow={(follow) => writeOnce(follow ? FOLLOW_EDGE : read.hex)}
            onGestureEnd={gesture.end}
          />,
        )
      }
      return wrap(
        <>
          {/* 取色是**连续**动作：系统取色盘拖着走会发一串 change。开一轮事务，
              每次变化只贴 SVG，blur 或安静一会儿才定稿——否则拖一次颜色就是
              十几条撤销 + 十几次 matplotlib 渲染 */}
          <ColorField
            ariaLabel={label}
            value={String(value ?? '#000000')}
            mixed={mixed}
            onChange={(v) => write(v, true)}
            onGestureEnd={gesture.end}
            onPalette={paletteLink(element, field.prop)}
          />
        </>
      )

    case 'bool':
      return wrap(
        <>
          <Toggle aria-label={label} mixed={mixed} checked={!mixed && !!value} onChange={writeOnce} />
        </>
      )

    case 'enum':
      return wrap(
        <>
          <Select
            value={String(value ?? '')}
            onChange={(v) => write(v, true)}
            options={(field.options ?? []).map((o) => ({
              value: o,
              label: optionLabel(field.prop, o),
            }))}
            ariaLabel={label}
          />
        </>
      )

    case 'order': {
      // 图例条目顺序：value = 按显示顺序排的原始序号，options = **原始序**的文字
      // （options[原始序号] 是那一项的字，重排后不动）
      const perm = Array.isArray(value)
        ? (value as number[])
        : (field.options ?? []).map((_, i) => i)
      const labels = field.options ?? []
      const move = (i: number, delta: -1 | 1) => {
        const j = i + delta
        if (j < 0 || j >= perm.length) return
        const next = [...perm]
        ;[next[i], next[j]] = [next[j], next[i]]
        write(next, true)
      }
      return wrap(
        <>
          <ul className="min-w-0 flex-1 rounded-sm border border-border">
            {perm.map((origIdx, i) => (
              <li
                key={`${origIdx}-${i}`}
                className={cn(
                  'flex h-7 items-center gap-1 pl-1.5 pr-0.5',
                  i > 0 && 'border-t border-border',
                )}
              >
                <span className="min-w-0 flex-1 truncate text-xs text-ink">
                  {labels[origIdx] ?? el('orderEntry', { index: origIdx + 1 })}
                </span>
                <Button
                  size="icon-sm"
                  disabled={i === 0}
                  onClick={() => move(i, -1)}
                  aria-label={el('moveUp')}
                >
                  <MoveUp size={ICON_SIZE.sm} />
                </Button>
                <Button
                  size="icon-sm"
                  disabled={i === perm.length - 1}
                  onClick={() => move(i, 1)}
                  aria-label={el('moveDown')}
                >
                  <MoveDown size={ICON_SIZE.sm} />
                </Button>
              </li>
            ))}
          </ul>
        </>
      )
    }

    case 'number_list': {
      // 一串数（固定刻度位置）。用一个文本框而不是 N 个数字框：刻度个数本来
      // 就是用户要改的东西，固定成 N 个格子等于不让他增删。分隔符逗号、空格、
      // 中文逗号都收——用户多半是从别处粘一串数进来的。
      const arr = Array.isArray(value) ? (value as number[]) : []
      return wrap(
        <>
          <div className="flex w-full min-w-0 flex-col gap-1">
            <TextInput
              defaultValue={formatNumberList(arr)}
              // 受控会在每敲一个字符时把 "1, " 重写成 "1"，逗号根本打不出来。
              // 因此按「失焦 / 回车提交」处理，key 跟着权威值走以便外部更新时重置
              key={arr.join(',')}
              placeholder={el('numberList.placeholder')}
              aria-label={label}
              onKeyDown={(e) => {
                e.stopPropagation()
                if (e.key === 'Enter') e.currentTarget.blur()
                else if (e.key === 'Escape') {
                  e.currentTarget.value = formatNumberList(arr)
                  e.currentTarget.blur()
                }
              }}
              onBlur={(e) => {
                const typed = parseNumberList(e.target.value)
                // **清空 = 把此刻这组刻度定格下来**，而不是提交一个「空」。
                //
                // 空列表的含义要到应用那一刻才由引擎解析成具体位置（脚本原样
                // 的那组），所以清空会让画面当场跳一下——而用户按下删除键时
                // 想的是「就保持现在这个样子」。定格成真数字则所见即所得，
                // 而且这组值实打实进了文档，重开、写回、换台机器都一样。
                // 想让刻度重新跟着脚本走是「自动」档的事，不是清空的事。
                const next = typed.length ? typed : arr
                if (next.length !== arr.length || next.some((v, i) => v !== arr[i])) {
                  write(next, true)
                  gesture.end()
                } else if (!typed.length) {
                  // 没写盘（值没变），得自己把定格下来的那组显示回去——
                  // 输入框的 key 跟着权威值走，值没变就不会重挂载
                  e.target.value = formatNumberList(next)
                }
              }}
            />
            <span className="text-xs text-ink-3">
              {arr.length
                ? el('numberList.count', { count: arr.length })
                : el('numberList.empty')}
            </span>
          </div>
        </>
      )
    }

    case 'pair':
    case 'rect': {
      const arr = Array.isArray(value) ? (value as number[]) : []
      const step = field.type === 'rect' ? 0.01 : 1
      // 一对（图幅 W / H）的单位与单字母标记都进框内，与画布页 / 对象页的 X Y W H 同一种
      // 写法（第五节：单位漂在框外没有来路；2026-09-15 打磨 L2：单字母前缀不再有框外形态）。
      // 四格并排的 rect 放不下框内单位，仍写在行尾
      const pair = field.type === 'pair'
      return wrap(
        <>
          <div className={cn('grid flex-1 gap-1', pair ? 'grid-cols-2' : 'grid-cols-4')}>
            {arr.map((v, i) => (
              <NumberField
                key={`${i}:${rejectTick}`}
                // 几何网格那一档：框撑满自己的格子（打磨 L3 / E1）——此前框是 6ch 定宽、
                // 在 117px 的格里左靠，右缘与下一行的下拉对不上（「X 范围」两个框 zh-11）
                fill
                ariaLabel={axisAriaLabel(field, label, i)}
                prefix={pair ? PAIR_PREFIX[PAIR_AXES[field.prop]?.[i] ?? ''] : undefined}
                prefixInside={pair}
                unit={pair && field.unit ? field.unit : undefined}
                value={Number(v)}
                step={step}
                precision={pair ? 2 : 3}
                onChange={(nv) => {
                  // 对数轴没有 ≤0 的位置：不存成引擎会悄悄改写的值（QA-WIN-37），
                  // 框退回原数
                  if (nv <= 0 && isLogRange(field.prop, element, panel)) {
                    setRejectTick((n) => n + 1)
                    return
                  }
                  const next = [...arr]
                  next[i] = nv
                  write(next)
                }}
                onScrubStart={beginTxn}
                onScrubEnd={endTxn}
              />
            ))}
          </div>
          {!pair && field.unit && <span className="shrink-0 text-xs text-ink-3">{field.unit}</span>}
        </>
      )
    }

    default:
      return null
  }
}

/* -------------------------------------------------------------------------- */
/*  子图布局                                                                   */
/* -------------------------------------------------------------------------- */

/**
 * 对齐按钮。`tip` 是带条件说明的长提示，`history` 是落进撤销栈的短标签——
 * 以前是拿 tip 正则掐掉括号来当历史标签的，换了语言那条正则立刻失效。
 */
const ALIGN_BUTTONS: {
  mode: AlignMode
  icon: typeof AlignStartVertical
  /** 长提示的 key（在 inspector:element 下）；没有就用 alignMode 的短名 */
  tipKey?: string
  min: number
}[] = [
  { mode: 'left', icon: AlignStartVertical, min: 2 },
  { mode: 'hcenter', icon: AlignCenterVertical, min: 2 },
  { mode: 'right', icon: AlignEndVertical, min: 2 },
  { mode: 'top', icon: AlignStartHorizontal, min: 2 },
  { mode: 'vcenter', icon: AlignCenterHorizontal, min: 2 },
  { mode: 'bottom', icon: AlignEndHorizontal, min: 2 },
  { mode: 'hdist', icon: AlignHorizontalDistributeCenter, tipKey: 'alignHdist', min: 3 },
  { mode: 'vdist', icon: AlignVerticalDistributeCenter, tipKey: 'alignVdist', min: 3 },
  { mode: 'samew', icon: MoveHorizontal, tipKey: 'alignSameW', min: 2 },
  { mode: 'sameh', icon: MoveVertical, tipKey: 'alignSameH', min: 2 },
]

/**
 * 按比例缩放：组与单个子图共用。它是**一次性动作**，不是一个持续存在的
 * 属性——输入比例、按「应用」，做完回到 100%。做成「输入即生效、之后又跳回
 * 100%」的旋钮时，用户拿它跟图片对象的绝对缩放（一直显示 91%）对照，
 * 会以为没生效（审计 T12）；一颗明确的按钮把「缩放一次」说清楚，
 * 也不用再配一句解释文字。
 */
export function ScaleField({ panel, group, meta }: { panel: PanelObject; group: Group; meta?: ReactNode }) {
  const [pct, setPct] = useState(100)
  const ready = Number.isFinite(pct) && pct !== 100
  const apply = () => {
    if (!ready) return
    setOverrides(
      panel.id,
      group.entries.length === 1
        ? elMsg('scaleAxes')
        : elMsg('scaleAxesMulti', { count: group.entries.length }),
      groupPatches(group, scaleGroupAbout(group.box, pct / 100)),
    )
    setPct(100)
  }

  return (
    <Row label={el('scaleLabel')} labelWidth={LABEL_W}>
      {/* 单列数值一律 compact 档（4ch + 单位列，打磨 L3）：此前这里定宽 84，同页的
          「长度」62、「边框线宽」142——一列数字框十二种宽 */}
      <NumberField
        half
        ariaLabel={el('scaleLabel')}
        value={pct}
        min={10}
        max={400}
        step={5}
        unit="%"
        onChange={setPct}
      />
      <Button size="sm" variant="secondary" disabled={!ready} onClick={apply} data-scale-apply>
        {el('scaleApply')}
      </Button>
      {/* 整图尺寸是元数据，靠右、meta 字色——与对象页「原始 80.0 × 57.6」同一个位置
          与格式（打磨 E3）；此前它单独占一行、左靠，是第三种行语法 */}
      {meta}
    </Row>
  )
}

/**
 * 位置类对齐的基准是**选区边界**（left 取 minL、right 取 maxR……），
 * 只有等宽 / 等高拿末位元素当参照。UI 上的「基准」角标必须跟着这条走
 * ——issue #131 之前它无条件挂在最后一项上，读起来就是「左对齐到最后选中
 * 的那个」，而算法根本不是那么做的。
 */
const REF_IS_LAST_SELECTED = (mode: AlignMode) => mode === 'samew' || mode === 'sameh'

/**
 * 多选时的对齐工具条：几何全部在面板内容的 top-origin 分数框里算，
 * 子图落成 position、文字/图例落成新锚点，画布标注（shift 加选进来的）
 * 改画布位置——override 与位移进同一次 commit，一条撤销、一次渲染。
 *
 * 按钮**只发意图**：真正的几何在 `alignSelectedPanelElements` 里、于点击那一刻
 * 从 store 现取（issue #131）。这里的 `items` 只用来决定禁用态与列表文案，
 * 绝不参与写入——React 上一轮 render 捕获的 bbox/anchor 闭包到点击时可能
 * 已经过期几百毫秒。
 */
function AlignSection({
  panel,
  items,
  syncing = false,
}: {
  panel: PanelObject
  items: MixedEntry[]
  /** 几何权威还没就位：整排置灰并说明原因，选区照旧留着 */
  syncing?: boolean
}) {
  // 只有子图（含位图代理）能改尺寸，文字/图例/标注进选区就得禁掉等宽等高与成组缩放
  const allResizable = items.length > 0 && items.every((i) => i.resizable)
  const elementItems = items.filter((i): i is AlignEntry => !isAnnotationEntry(i))
  const hasAnnotations = elementItems.length !== items.length
  const group = hasAnnotations || syncing ? null : groupOf(elementItems)
  const setStatus = useUiStore((s) => s.setStatus)

  const apply = (mode: AlignMode) => {
    const res = alignSelectedPanelElements(panel.id, mode)
    if (res.ok) return
    // 拒绝必须说得出原因：什么都不发生而界面一声不吭，用户只会再点几下
    if (res.reason === 'group-blocked' && res.group) setStatus(groupBlockedMessage(res.group), 'info')
    else if (res.reason === 'syncing') setStatus(elMsg('alignSyncing'), 'progress')
    else if (res.reason === 'noop') setStatus(elMsg('alignNoop'), 'info')
    else if (res.reason === 'invalid') setStatus(elMsg('alignInvalid'), 'error')
  }

  return (
    <Section
      data-align-section
      title={translate('arrange.align', { ns: 'inspector' })}
    >
      {/* 与「对齐到画布」同一条工具带：对齐六颗一条，分布与等宽等高一条 */}
      <div className="flex flex-col gap-1.5">
      {[ALIGN_BUTTONS.slice(0, 6), ALIGN_BUTTONS.slice(6)].map((row, i) => (
      <div key={i} className={cn('grid items-center gap-1 rounded-md bg-surface-hover p-1', i === 0 ? 'grid-cols-6' : 'grid-cols-4')}>
        {row.map(({ mode, icon: Icon, tipKey, min }) => {
          const sizeOnly = mode === 'samew' || mode === 'sameh'
          const disabled = syncing || items.length < min || (sizeOnly && !allResizable)
          const base = tipKey
            ? el(tipKey)
            : translate(`alignMode.${mode}`, { ns: 'inspector' })
          // 提示里说清基准是「选区边界」还是「最后选中」——两者的结果差得很远
          const tip = syncing
            ? el('alignSyncingTip', { tip: base })
            : el(REF_IS_LAST_SELECTED(mode) ? 'alignRefLastTip' : 'alignRefBoundsTip', {
                tip: base,
              })
          return (
            <Tip
              key={mode}
              label={sizeOnly && !allResizable ? el('axesOnlySuffix', { tip }) : tip}
              side="left"
            >
              <Button
                size="icon"
                className="h-7 w-full rounded-sm hover:bg-surface"
                disabled={disabled}
                onClick={() => apply(mode)}
                aria-label={base}
              >
                <Icon size={ICON_SIZE.md} />
              </Button>
            </Tip>
          )
        })}
      </div>
      ))}
      </div>
      {group && (
        <div className="mt-2">
          <ScaleField panel={panel} group={group} />
        </div>
      )}
      {(syncing || hasAnnotations) && (
        <p className="mt-2 text-xs leading-relaxed text-ink-3">
          {syncing ? el('alignSyncing') : el('alignHintAnnotations')}
        </p>
      )}
    </Section>
  )
}

/**
 * 单选子图：用 mm 直接给宽高，并可在整张图里居中。
 * element 是几何落点——点位图时这里给的已经是它的宿主子图。
 */
function AxesSizeMm({
  panel,
  element,
  sizeMm,
  proxied,
  group,
  first = false,
}: {
  panel: PanelObject
  element: ManifestElement
  sizeMm: [number, number]
  proxied: boolean
  group: Group | null
  /** 作为页首的「几何」段出现：不带上方的 hairline 与间距 */
  first?: boolean
}) {
  const foldOpen = useInspectorPrefs((s) => s.foldOpen)
  const setFoldOpen = useInspectorPrefs((s) => s.setFoldOpen)
  const rect = positionOf(panel, element)
  if (!rect) return null
  const [figW, figH] = sizeMm

  const write = (next: Rect4, key: string) => {
    setOverrides(panel.id, elMsg(key), [
      { gid: element.gid, prop: 'position', value: next.map(round4) },
    ])
  }

  const figureMeta = (
    <span className="type-meta ml-auto min-w-0 shrink truncate tabular-nums">
      {el('figureSize', { w: figW, h: figH })}
    </span>
  )

  return (
    <div className={cn('flex flex-col gap-1.5', !first && 'mt-2 border-t border-border pt-2')} data-axes-size-block>
      {/* 这一块以前没有组头，一条 hairline 之下突然是 W / H（2026-09-12 critique）；
          宿主代理的场合组头另有一行（下面），带来源入口 */}
      {!proxied && <GroupHead>{el('sizeHead')}</GroupHead>}
      {proxied ? (
        /* 「位置和大小属于宿主子图」原本是两段常驻说明（审计 T22 点名的
           三段之二）。现在由**组标题**回答作用对象（「子图尺寸 · 子图 1」）、
           来源入口回答「是哪一个」，联动的原理进那个按钮的悬停提示——提示挂在
           按钮上而不是一个 tabIndex=-1 的图标上，键盘也到得了 */
        <div className="flex min-w-0 items-center gap-1.5">
          <Link2 size={ICON_SIZE.sm} className="shrink-0 text-ink-3" aria-hidden />
          <p className="min-w-0 flex-1 truncate type-section">
            {el('proxiedSizeHead', { label: engineLabel(element.label) })}
          </p>
          <Tip label={el('proxiedGeometry', { label: engineLabel(element.label) })}>
            <Button
              size="sm"
              className="shrink-0 text-ink-2"
              aria-label={el('selectHostAxes', { label: engineLabel(element.label) })}
              onClick={() => useUiStore.getState().setSelectedGid(element.gid)}
            >
              {el('selectHost')}
              <ChevronRight size={ICON_SIZE.xs} className="shrink-0 text-ink-3" aria-hidden />
            </Button>
          </Tip>
        </div>
      ) : null}
      <Grid2>
        <NumberField
          fill
          prefix="W"
          prefixInside
          unit="mm"
          value={fracToMm(rect[2], figW)}
          step={0.5}
          min={1}
          max={figW}
          onChange={(v) => write([rect[0], rect[1], mmToFrac(v, figW), rect[3]], 'setAxesWidth')}
        />
        <NumberField
          fill
          prefix="H"
          prefixInside
          unit="mm"
          value={fracToMm(rect[3], figH)}
          step={0.5}
          min={1}
          max={figH}
          onChange={(v) =>
            // 高度以顶边为锚点变化，和等高对齐的行为保持一致
            write(
              [rect[0], rect[1] + rect[3] - mmToFrac(v, figH), rect[2], mmToFrac(v, figH)],
              'setAxesHeight',
            )
          }
        />
      </Grid2>
      {/* 成组缩放与居中是低频的一次性命令：收成摘要行「按比例缩放、居中」（设计稿 A6），
          点开是原来的两行。右边没有「当前值」可说（缩放框每次应用后归 100），留空 */}
      <SummaryRow
        className="mx-0"
        data-fold="scaleCenter"
        label={el('foldScaleCenter')}
        open={foldOpen['axes:scaleCenter'] ?? false}
        onToggle={() => setFoldOpen('axes:scaleCenter', !(foldOpen['axes:scaleCenter'] ?? false))}
      >
        <div className="flex flex-col gap-1.5">
        {group && <ScaleField panel={panel} group={group} meta={figureMeta} />}
        {/* 「居中」是两个一次性命令，不是这一页最重的两颗钮（打磨 E2）：与对象页的
            「原始比例 / 原始尺寸」同形——标签列 + 两颗 ghost sm，第一颗 -ml-2 让图标
            压回控件竖线上 */}
        <Row label={el('centerRow')} labelWidth={LABEL_W}>
          {/* 控件列在行网格里有了右缘：两颗命令 + 行尾的尺寸放不下时折行，不撑破列（en 320 实测） */}
          <div className="flex min-w-0 flex-wrap items-center gap-x-1.5">
          <Button
            variant="ghost"
            size="sm"
            className="-ml-2"
            aria-label={el('centerH')}
            onClick={() => write(centerInFigure(rect, 'x'), 'centerAxesH')}
          >
            <AlignCenterVertical size={ICON_SIZE.sm} className="text-ink-2" />
            {el('centerHShort')}
          </Button>
          <Button
            variant="ghost"
            size="sm"
            aria-label={el('centerV')}
            onClick={() => write(centerInFigure(rect, 'y'), 'centerAxesV')}
          >
            <AlignCenterHorizontal size={ICON_SIZE.sm} className="text-ink-2" />
            {el('centerVShort')}
          </Button>
          {/* 没有成组缩放那一行（子图不可改尺寸）时，整图尺寸落在这一行的行尾——
              位置换了，格式还是同一个：type-meta、靠右 */}
          {!group && figureMeta}
          </div>
        </Row>
        </div>
      </SummaryRow>
    </div>
  )
}

/**
 * 第三层「源文件与高级」：一切触碰磁盘原始文件的动作（写回 / 历史 / 同步）、
 * 低频字段（层级、裸坐标）与 gid 诊断。默认折叠、会话内按角色记忆——高风险
 * 低频动作不和日常调样式挤在一起。
 *
 * 「恢复」（只改这份文档、可撤销）**不在这里**：它是身份头那颗「n 项已修改」徽标
 * 的菜单（`RestoreMenu`），与会动磁盘的这一组隔着一个折叠区。审计 T32 用两个组标题
 * 划的那条边界，2026-09-12 critique 发现在中文里看不出来（type-section 没有大写
 * 可用，「恢复 / 原始文件」两个组头与普通标签几乎无法区分），于是改成两个位置。
 */
function SourceAdvancedSection({
  panel,
  element,
  advanced,
}: {
  panel: PanelObject
  element?: ManifestElement | null
  advanced: PresentedField[]
}) {
  useTranslation('inspector')
  const role = element?.role ?? 'panel'
  const open = useInspectorPrefs((s) => s.advancedOpen[role] ?? false)
  const setOpen = useInspectorPrefs((s) => s.setAdvancedOpen)
  const gid = element?.gid
  const script = panel.source?.script ?? panel.script ?? ''

  return (
    /* `data-source-advanced` 是能力提示那个按钮的滚动落点——它要把用户
       送到「在哪儿改」，而不只是把折叠区打开在视口外 */
    <div data-source-advanced>
    <SummaryRow
      label={el('sourceAdvanced')}
      open={open}
      onToggle={() => setOpen(role, !open)}
      value={
        // 整张图（没选元素）收起时写脚本文件名，与面板页同一写法
        !element && script ? (
          <span data-source-script title={script} className="min-w-0 font-mono text-xs">
            <MiddleEllipsis text={script.split(/[\\/]/).pop() ?? script} title={false} />
          </span>
        ) : undefined
      }
    >
      <div className="flex flex-col gap-1.5">
        {advanced.length > 0 && (
          <div className="flex flex-col gap-1.5">
            {element &&
              advanced.map(({ field }) => (
                <div key={field.prop} data-gid={element.gid} data-prop={field.prop}>
                  <FieldRow panel={panel} element={element} field={field} />
                </div>
              ))}
          </div>
        )}

        {/* 这一组全部会覆盖用户的原件（写回）或读它的历史；没有关联脚本时连同标题一起隐藏，不留空组头 */}
        {panel.script && !panel.chart && (
          <>
            <GroupHead>{el('originalFileGroup')}</GroupHead>
            <OriginalFileActions panel={panel} />
          </>
        )}

        {gid && <TechDetails gid={gid} />}
      </div>
    </SummaryRow>
    </div>
  )
}

/** gid 不常驻：收在「技术详情」里，与同组其它折叠行同一副样子（打磨 L4） */
function TechDetails({ gid }: { gid: string }) {
  const [open, setOpen] = useState(false)
  return (
    <div>
      <GroupToggle open={open} onToggle={() => setOpen((v) => !v)} data-tech-details>
        {el('techDetails')}
      </GroupToggle>
      <Reveal open={open}>
        <p className="break-all font-mono text-xs leading-relaxed text-ink-3">{gid}</p>
      </Reveal>
    </div>
  )
}

/**
 * 引擎明确做不到的能力：说清原因，并给一条真能做到的路（改图助手改脚本）。
 * 不画空白页，也不摆假的 disabled 控件。
 */
function UnsupportedNote({ role }: { role: string }) {
  const info = unsupportedOf(role)
  if (!info) return null
  return (
    /* 说明条只有一种皮：`ui/Notice`；入口是 ghost、不撑满（打磨 E10） */
    <Notice
      className="mt-2"
      title={info.title}
      action={
        <Button size="sm" onClick={() => useUiStore.getState().setRightTab('assistant')}>
          {el('useAssistant')}
        </Button>
      }
    >
      {info.reason}
    </Notice>
  )
}

/** 已隐藏元素的恢复入口；一个都没有时整块不显示 */
function HiddenElements({ panel, manifest }: { panel: PanelObject; manifest?: Manifest | null }) {
  const [open, setOpen] = useState(false)
  const hidden = (manifest?.elements ?? []).filter((el) =>
    effectiveOverride(panel.overrides, el.gid, 'visible')?.value === false,
  )
  if (!hidden.length) return null

  return (
    <SummaryRow
      data-hidden-elements=""
      label={el('hiddenElements')}
      value={hidden.length}
      open={open}
      onToggle={() => setOpen((v) => !v)}
    >
        <ul className="flex flex-col gap-0.5 pb-1">
          {hidden.map((item) => (
            <li key={item.gid} className="flex items-center gap-1.5">
              <span className="min-w-0 flex-1 truncate text-sm text-ink-2" title={item.gid}>
                {engineLabel(item.label)}
              </span>
              <Button
                size="sm"
                className="shrink-0 text-ink-2"
                onClick={() => unhideElement(panel.id, item.gid)}
              >
                {el('restore')}
              </Button>
            </li>
          ))}
        </ul>
    </SummaryRow>
  )
}
