import { useContext, useLayoutEffect, useRef, useState, useSyncExternalStore, type CSSProperties } from 'react'
import { mathVersion, subscribeMath } from '@/lib/mathtext'
import { msg, t as translate } from '@/i18n'
import { useLocale } from '@/i18n/react'
import { cn } from '@/lib/utils'
import {
  DEFAULT_INTERPRETATION,
  interpretRuns,
  parseRuns,
  SCRIPT_SIZE,
  SUB_DROP,
  SUP_RISE,
  type TextFormat,
  type TextInterpretation,
  type TextRun,
} from '@/lib/richText'
import { layerOf } from '@/lib/glyphPlan'
import { annotationCodec } from '@/lib/richEditor'
import { MathFormula } from '@/components/ui/MathFormula'
import { RichTextField } from '@/components/ui/RichTextField'
import { MM_PER_PT } from '@/lib/units'
import { canvasSelectionFor, groundInkFor, type CanvasSelection, type SelectionInk } from '@/lib/canvasSelection'
import { useDocumentStore } from '@/store/documentStore'
import type { MeasuredChange } from './measuredWriteback'
import { observeTextBlock, recordMeasurement, TextLayer } from './textReflow'
import { labelRoomMm, measureLabel } from './textFit'
import { blockPixels, measuredTextRect } from './textMeasurement'
import { registerGesture } from '@/store/gestureCoordinator'
import { useSelectionStore } from '@/store/selectionStore'
import { useUiStore } from '@/store/uiStore'
import { mmToWorld, worldToMm } from '@/store/viewportStore'
import { isSourceFont } from '@/lib/sourceFont'
import { useSourceFonts } from '@/lib/sourceFontCache'
import { approvedCjkBoldFor, previewStackOf } from '@/lib/sourceFontPreview'
import { canvasFontStack, effectiveCanvasFamily, textFrameInsets, WRITING_MODE_VERTICAL } from '@/lib/typography'
import { horizontalBaselineFixPx } from '@/lib/lineBox'
import type { TextObject } from '@/types/document'

/**
 * 纸上的文字选区（`lib/canvasSelection`）：不透明的选区底 + 配它的纸墨，字对选区底的对比度与用户的底色无关。
 * 类名写全（Tailwind 只扫字面量）；token 两套主题同值，不跟界面的 ink / accent 走。
 */
const SELECTION_CLASS: Record<CanvasSelection, string> = {
  light: 'selection:bg-paper-selection selection:text-paper-ink',
  deep: 'selection:bg-paper-selection-deep selection:text-paper',
}
/** 编辑态的占位落在底上本身：按底的深浅取纸墨的 65%（白纸上 ≈ 浅色里的 ink-3） */
const PLACEHOLDER_CLASS: Record<SelectionInk, string> = {
  'paper-ink': '[&_.ProseMirror[data-empty]]:before:text-paper-ink/65',
  paper: '[&_.ProseMirror[data-empty]]:before:text-paper/65',
}

/** 决定字形与换行的内容：变了之后贴字的框要重量 */
const lookOf = (o: TextObject): string =>
  JSON.stringify([o.text, o.textFormat, o.interpretation, o.sizePt, o.bold, o.italic, o.fontFamily, o.sourceFont])

/** 撑开框的全部版面输入：`lookOf` 加排向、行距、内边距与用户定的行长 */
function layoutInputs(o: TextObject): string {
  const vertical = o.writingMode === WRITING_MODE_VERTICAL
  return JSON.stringify([lookOf(o), vertical, o.lineHeight ?? null, textFrameInsets(o).insetMm, vertical ? o.h : o.w])
}

/**
 * 文字对象：字体族由对象自己选（`CANVAS_TEXT_FAMILIES` 三选一），没设过就是
 * 文档默认族（衬线 = `--font-doc`），与 UI 字体分离。
 * 高度（竖排是宽度）由内容撑开后回写到文档：并进触发它的那条历史，没有触发者才静默——
 * 全路径一套规则见 `measuredWriteback.ts`（ADR 0163）。
 */
export function TextView({
  obj,
  preview = false,
}: {
  obj: TextObject
  /** 仅用于结构缩略图：保留相同字形，但不测量并写回不存在的文档对象。 */
  preview?: boolean
}) {
  useLocale()
  const layer = useContext(TextLayer)
  const active = !preview && layer !== 'hidden'
  const editing = useUiStore((s) => active && s.editingTextId === obj.id)
  const wasEditing = useRef(editing)
  const pageBg = useDocumentStore((s) => s.doc.page.bg)
  const pageTransparent = useDocumentStore((s) => s.doc.page.transparent)
  const ground = { bg: pageBg, transparent: pageTransparent }
  const selectionClass = SELECTION_CLASS[canvasSelectionFor(obj.bg, ground)]
  const placeholderClass = PLACEHOLDER_CLASS[groundInkFor(obj.bg, ground)]
  const setEditingText = useUiStore((s) => s.setEditingText)
  const ref = useRef<HTMLDivElement>(null)
  const objRef = useRef(obj)
  objRef.current = obj
  // 本实例挂载（或换文档）时的版面输入。旧版整像素读数的容忍只给「自那以后没改过」的标注。
  // 已知取舍：改过之后又重挂载、再撤销回旧尺寸时，基准是改后的输入，会静默按小数写一次（10.5 pt 约 0.13 mm 框高）。
  const loadSeq = useDocumentStore((s) => s.loadSeq)
  const mounted = useRef({ loadSeq, layout: layoutInputs(obj) })
  if (mounted.current.loadSeq !== loadSeq) mounted.current = { loadSeq, layout: layoutInputs(obj) }
  const sizePx = mmToWorld(obj.sizePt * MM_PER_PT)
  const { borderMm, insetMm } = textFrameInsets(obj)
  // 竖排（ADR 0163）：框高是行长（用户定），框宽由列数撑开——与横排「宽用户定、高由内容撑」对称
  const vertical = obj.writingMode === WRITING_MODE_VERTICAL
  const columnPx = sizePx * (obj.lineHeight ?? 1.25)

  // 公式结果到达时重量一次：成品与源码同高时 ResizeObserver 不会响
  const mathTick = useSyncExternalStore(subscribeMath, () => (obj.text.includes('$') ? mathVersion() : 0))
  const lastTick = useRef(mathTick)

  useLayoutEffect(() => {
    // 缩略图的 ID 由 buildPreset 临时生成，不在用户文档中。
    // 之前每个 ResizeObserver 回调都会对整份 doc 做一次无效查找与 Immer produce。
    // 跳过仅文档持久化所需的高度回写，文字渲染本身完全不变。
    // 只有本节点自己重渲染时（切编辑态、公式到达），图层不会替它交付，就地写
    const alone = wasEditing.current !== editing || lastTick.current !== mathTick
    wasEditing.current = editing
    lastTick.current = mathTick
    if (!active) return
    const el = ref.current
    if (!el) return
    const measure = (entry?: ResizeObserverEntry): MeasuredChange | null => {
      if (el !== ref.current) return null
      // 公式还没排好时画的是源码。没改过的标注不按这个过渡版面写回，否则旧尺寸先被它顶掉、回不来。
      if (el.querySelector('[data-math-state="pending"]') &&
          layoutInputs(objRef.current) === mounted.current.layout) return null
      const pixels = blockPixels(el, vertical, entry)
      // 空竖排仍留出一列。横排没有内容高度时不写。
      const mm = worldToMm(vertical ? Math.max(pixels, columnPx) : pixels)
      // 没改过版面输入的标注完全照 1.0.3 及以前的写法：整像素读数（offsetWidth / offsetHeight），只改量出的那一边，
      // 不补对齐点。否则只是打开旧项目（含字体 / 公式晚到），框和转过的标签就会相对旧版挪动。
      // 改过的按小数读数判、保持对齐点（12 → 12.2 pt 整像素高同为 20，不能因此停在旧值）。
      const offset = vertical ? el.offsetWidth : el.offsetHeight
      const legacy = offset > 0 ? worldToMm(vertical ? Math.max(offset, columnPx) : offset) : 0
      const untouched = (o: TextObject) => layoutInputs(o) === mounted.current.layout
      const settled = (o: TextObject) => {
        const size = vertical ? o.w : o.h
        if (Math.abs(mm - size) <= 0.05) return true
        return Math.abs(legacy - size) <= 0.05 && untouched(o)
      }
      if (!(mm > 0) || settled(objRef.current)) return null
      return {
        id: obj.id,
        apply(o) {
          if (o.type !== 'text' || (o.writingMode === WRITING_MODE_VERTICAL) !== vertical) return
          if (settled(o)) return
          if (!legacy || !untouched(o)) {
            Object.assign(o, measuredTextRect(o, vertical ? mm : o.w, vertical ? o.h : mm))
          } else if (vertical) {
            o.x += o.w - legacy
            o.w = legacy
          } else {
            o.h = legacy
          }
        },
      }
    }
    const initial = measure()
    const cancel = initial && recordMeasurement(alone ? null : layer, initial)
    const stop = observeTextBlock(el, measure)
    return () => {
      stop()
      cancel?.()
    }
    // editing 在依赖里：div 带着 key 随编辑态重建（见下），必须重新 observe 新节点
  }, [obj.id, editing, active, vertical, columnPx, layer, mathTick])

  /**
   * 贴着字的标注跟着字变宽变窄（ADR 0163 第 4 条的补充）：把「馏出液」改成「塔顶产品」不该折成两行压住旁边的字。
   * 只在选中时量（改它之前必先选中），改字 / 字号 / 粗斜 / 字体之后宽度不合才写回，并进触发它的那条历史。
   * 宽度也变了的（拖柄）不跟：那是用户定的框。撤销 / 重做 / 取消手势放回来的也不跟，即使宽度没变
   * （框本来比字宽、放大后才贴字的标注，撤销只改回字号，再收就回不到原样了）。
   */
  const selected = useSelectionStore((s) => active && s.ids.includes(obj.id))
  const pageW = useDocumentStore((s) => s.doc.page.w)
  const [snug, setSnug] = useState(false)
  const label = useRef<{ w: number; snug: boolean; look: string; restored: number } | null>(null)
  const restored = useDocumentStore((s) => s.restoreSeq)
  const look = lookOf(obj)
  const follows = (selected || editing) && active && !vertical
  // 贴字宽的记忆属于本次横排标注，不能带去同名的另一张图或竖排。
  useLayoutEffect(() => {
    label.current = null
    setSnug(false)
  }, [layer, obj.id, active, vertical])
  useLayoutEffect(() => {
    if (!active || vertical) return
    const el = ref.current
    const was = label.current
    // 点空白处收尾：先退出编辑、取消选中，文字随后才提交——上一次量的要留到那时用
    if (!el || (!follows && (!was || was.look === look))) {
      if (was) was.restored = restored
      return
    }
    // 撤销 / 重做放回来的框是历史定的：宽度没变也不跟，只按放回来的样子重记
    const rewound = !!was && was.restored !== restored
    const now = measureLabel(obj, el, pageW)
    if (!rewound && was?.snug && was.look !== look && Math.abs(was.w - obj.w) < 0.01 && Math.abs(now.width - obj.w) > 0.05) {
      label.current = { w: now.width, snug: true, look, restored }
      // look 的变更来自图层收到的新对象。与这一轮量到的高度一起写回。
      return recordMeasurement(layer, {
        id: obj.id,
        apply(o) {
          if (o.type !== 'text' || o.writingMode === WRITING_MODE_VERTICAL) return
          Object.assign(o, measuredTextRect(o, now.width, o.h))
        },
      })
    }
    label.current = { w: obj.w, snug: now.snug, look, restored }
    setSnug(now.snug)
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 位置变了不用重量
  }, [active, vertical, layer, obj.id, follows, editing, look, obj.w, obj.align, pageW, restored])
  // 打字时就跟着变宽，不等提交：框按对齐锚住，最宽到页面边缘
  const growing = editing && snug && !vertical

  /**
   * 就地编辑（ADR 0152）：所见即所得文字框，Enter / Esc 提交，⌥/⌘/Ctrl+Enter 换行。
   * 打字期间只记在这里，失焦时整段写成**一条**历史（与改造前同一契约）；写回 LaTeX 子集并标 textFormat。
   */
  const pending = useRef<string | null>(null)
  const commitText = () => {
    const text = pending.current
    pending.current = null
    setEditingText(null)
    if (text !== null && text !== obj.text) {
      useDocumentStore.getState().commit(msg('history.editText', undefined, 'inspector'), (d) => {
        const o = d.objects.find((x) => x.id === obj.id)
        if (o && o.type === 'text') {
          o.text = text
          o.textFormat = 'latex'
        }
      })
    }
  }
  const blurEditor = () => {
    const ae = document.activeElement
    if (ae instanceof HTMLElement && ref.current?.contains(ae)) ae.blur()
    return true
  }
  const commitRef = useRef(commitText)
  commitRef.current = commitText
  useLayoutEffect(() => {
    if (!editing || preview) return
    // 保存等离散动作先收当前编辑。失焦会先冲掉输入法未提交的内容，
    // 再由同一个 onBlur 出口写进文档；焦点已离开时仍提交待写内容。
    return registerGesture(() => {
      const ae = document.activeElement
      if (ae instanceof HTMLElement && ref.current?.contains(ae)) ae.blur()
      else commitRef.current()
    })
  }, [editing, preview])

  // 原图字体（ADR 0164）：本机服务供了字节、浏览器收下之后，预览用同一张脸；否则用 `fontFamily` 的批准族栈
  useSourceFonts()
  const stack = canvasFontStack(effectiveCanvasFamily(obj))
  const source = isSourceFont(obj.sourceFont) ? obj.sourceFont : undefined
  const own = { bold: obj.bold === true, italic: obj.italic === true }
  const boldCjk = approvedCjkBoldFor(effectiveCanvasFamily(obj), obj.text)
  const previewStack = previewStackOf(source, stack, own, undefined, boldCjk)
  // 横排在文字框里上下居中（ADR 0073 修订，2026-11-16）：导出把基线放在行盒中线下固定 em，浏览器按这张脸自己的
  // 度量放——整段内容往下挪二者之差，公式按同一个量错开布局盒（`MathFormula` 的 `lineBox`），逐行与导出一致。
  // 只挪内容层：外层的框（底色 / 描边 / 内边距）与量出来的框高都不变。
  const lineBox = vertical ? undefined : { shiftPx: horizontalBaselineFixPx(previewStack, sizePx, obj.lineHeight ?? 1.25, own) }
  const body = editing ? (
    <RichTextField
      variant="inline"
      // 与属性页文字框同一个名字（「文字」）
      aria-label={translate('text.title', { ns: 'inspector' })}
      value={obj.text}
      codec={annotationCodec(obj.textFormat)}
      onChange={(text) => (pending.current = text)}
      onBlur={commitText}
      onEnter={blurEditor}
      onEscape={blurEditor}
      // 编辑时空着就写一句占位（2026-10-07 设计审计 §10.1），只在 ::before 里、不进正文
      placeholder={translate('stage.textPlaceholder', { ns: 'workspace' })}
      sizePx={sizePx}
      mathFamily={effectiveCanvasFamily(obj)}
      mathLineBox={lineBox}
      selectAllOnMount
      testId="canvas-text-editor"
    />
  ) : (
    <RenderedText
      text={obj.text}
      sizePx={sizePx}
      interpretation={obj.interpretation}
      format={obj.textFormat}
      family={effectiveCanvasFamily(obj)}
      runStack={source || boldCjk ? (run) => previewStackOf(source, stack, own, run, boldCjk) : undefined}
      vertical={vertical ? { stack: previewStack } : undefined}
      lineBox={lineBox}
    />
  )

  return (
    <div
      // key 随编辑态变：编辑器与静态渲染各自从空 DOM 开始，ResizeObserver 也随之重挂
      // （历史：plaintext contentEditable 时代留下的野节点会让正文显示两遍）。
      key={editing ? 'editing' : 'static'}
      ref={ref}
      data-text-body
      data-text-preview={active ? undefined : ''}
      spellCheck={false}
      onPointerDown={editing ? (e) => e.stopPropagation() : undefined}
      className={cn(
        'absolute left-0 top-0 w-full outline-none',
        // 选区：全局 ::selection 是界面的（半透明 accent tint + 界面 ink）。纸上的底由用户定（深色页面、中灰文字框…），
        // tint 叠上去配哪种墨都可能不到 4.5:1（Codex P2 两轮）——纸上的选区自己定不透明的底与墨
        selectionClass,
        // 占位：纸墨 65%，不是界面的 ink-3（暗色里是浅灰，落在白纸上看不见）
        editing && placeholderClass,
      )}
      style={{
        fontFamily: previewStack,
        fontSize: sizePx,
        lineHeight: obj.lineHeight ?? 1.25,
        fontWeight: obj.bold ? 700 : 400,
        fontStyle: obj.italic ? 'italic' : 'normal',
        textDecoration: obj.underline ? 'underline' : undefined,
        color: obj.color,
        textAlign: obj.align,
        whiteSpace: 'pre-wrap',
        wordBreak: 'break-word',
        // 竖排（ADR 0163）= CSS `vertical-rl` + `mixed`：中文直立、拉丁与数字侧躺；`align` 左 / 中 / 右 = 列内 上 / 中 / 下。
        // 框高（= 行长）由对象定，宽度由列数撑开、贴框右边（覆盖上面横排的 left-0 / w-full）。
        // `text-spacing-trim: space-all`：Chrome 默认会把相邻全角标点收成半宽（`，「`），导出的 RenderCore 不收——
        // 竖排的预览关掉它，两边才逐格一致（横排的既有差异不在本次范围）
        ...(vertical
          ? ({
              writingMode: 'vertical-rl',
              textOrientation: 'mixed',
              textSpacingTrim: 'space-all',
              left: 'auto',
              right: 0,
              width: 'auto',
              height: '100%',
            } as CSSProperties)
          : null),
        ...(growing
          ? {
              width: 'max-content',
              minWidth: '100%',
              maxWidth: Number.isFinite(labelRoomMm(obj, pageW)) ? mmToWorld(labelRoomMm(obj, pageW)) : undefined,
              left: obj.align === 'left' ? 0 : obj.align === 'right' ? 'auto' : '50%',
              right: obj.align === 'right' ? 0 : undefined,
              transform: obj.align === 'center' ? 'translateX(-50%)' : undefined,
            }
          : null),
        cursor: editing ? 'text' : 'inherit',
        // 插入点是界面的东西，不是正文的颜色：accent（与所有可编辑框同一条规矩，宪法第二十六节）
        caretColor: editing ? 'var(--color-accent)' : undefined,
        // CSS border 会先按屏幕像素取整，缩放过的线宽因此能多挤进一个词。
        // 用 padding 留出精确的版面宽度，描边单独画在框内，测量与导出取同一份尺寸。
        boxSizing: 'border-box',
        padding: insetMm ? mmToWorld(insetMm) : undefined,
        backgroundColor: obj.bg ?? undefined,
        boxShadow: borderMm ? `inset 0 0 0 ${mmToWorld(borderMm)}px ${obj.borderColor}` : undefined,
      }}
    >
      {lineBox ? (
        <div data-text-lines style={{ position: 'relative', top: lineBox.shiftPx }}>
          {body}
        </div>
      ) : (
        body
      )}
    </div>
  )
}


/**
 * 行内标记的渲染（上标 / 下标、LaTeX 写法的行内斜体 / 粗体，ADR 0152）。
 *
 * 字号与基线偏移用**绝对像素**算，不用 em/百分比：`vertical-align` 的长度值
 * 是相对元素自身字号解析的，套在缩小后的 span 上会再乘一次比例，画布与
 * 导出就对不上了。常量取自 lib/richText.ts，与后端 richtext.py 同源。
 *
 * 公式片段画后端 matplotlib 排出的轮廓（`MathFormula`，与导出同一份结果）；还没排好 / 排不出时
 * 按源码原样画（`$…$`），与导出那一侧（`typography.interpreted_pieces`）同一个退路。
 */
function RenderedText({
  text,
  sizePx,
  interpretation,
  format,
  family,
  runStack,
  vertical,
  lineBox,
}: {
  text: string
  sizePx: number
  interpretation?: TextInterpretation
  format?: TextFormat
  family: string
  /** 带行内粗斜的片段用哪个字体栈（本机字体按片段换脸，ADR 0169 修订）；缺席 = 继承外层 */
  runStack?: (run: { bold: boolean; italic: boolean }) => string
  /** 竖排：公式整块侧躺（`MathFormula` 的竖排形态） */
  vertical?: { stack: string }
  /** 横排：公式撑开所在行（`MathFormula` 的 `lineBox`） */
  lineBox?: { shiftPx: number }
}) {
  // 与导出读同一份判据：`layerOf` 的覆盖表就是 PDF 后端那三张脸的能力。
  // **浏览器自己的字体栈不参与这个判断**——它画得出 `⁵` 不代表导出画得出，
  // 拿它当判据的结果正是「预览好好的、导出上是个方框」。
  const runs = interpretRuns(parseRuns(text, format), {
    isPrimary: (cp) => layerOf(cp) === 'primary',
    isDrawable: (cp) => layerOf(cp) !== 'missing',
    mode: interpretation ?? DEFAULT_INTERPRETATION,
  })
  const plain = (r: TextRun) => r.script === '' && !r.italic && !r.bold && !r.math
  if (runs.every(plain)) return <>{runs.map((r) => r.text).join('')}</>
  return (
    <>
      {runs.map((r, i) => {
        if (r.math) return <MathFormula key={i} src={r.text} family={family} sizePx={sizePx} vertical={vertical} lineBox={lineBox} />
        // 行内样式只在**打开**时写：对象自己是粗 / 斜体时，片段不写 normal 去覆盖它（与导出的「或」一致）
        const style: CSSProperties = {}
        if (r.italic) style.fontStyle = 'italic'
        if (r.bold) style.fontWeight = 700
        if (runStack && (r.bold || r.italic)) style.fontFamily = runStack({ bold: !!r.bold, italic: !!r.italic })
        if (r.script !== '') {
          style.fontSize = sizePx * SCRIPT_SIZE
          // 正 = 抬高；vertical-align 的正值就是往上，故下标取负
          style.verticalAlign = sizePx * (r.script === 'sup' ? SUP_RISE : -SUB_DROP)
          style.lineHeight = 0 // 上下标不参与行盒高度，行距不被它撑开
        }
        return (
          <span key={i} style={style}>
            {r.text}
          </span>
        )
      })}
    </>
  )
}
