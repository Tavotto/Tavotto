/**
 * 导出面板（ADR 0031）。
 *
 * ### 信息优先级
 *
 * ```text
 * 导出对象（缩略图 · 名字 · 范围 · 最终尺寸）→ 输出范围 → 文件名 → 格式
 *   → 分辨率（仅位图）→ 规范 → 检查（阻断项逐条 + 一句提示）→ 高级选项
 * ```
 *
 * 这个顺序不是排版偏好，是**用户做决定的顺序**：先看清这次导的是哪一张、
 * 多大，再决定文件叫什么、要什么格式，才轮到"够不够清晰"和"合不合规范"
 * （审计 T33：以前文件名在最上面而对象与尺寸要到第二行才出现，正在编
 * Fig1_kinetics 时默认名却是画布名「Figure 1」）。
 *
 * ### 尺寸只有一个出处
 *
 * 原图 = `hooks/useOriginalSpec`（第 ① 档 manifest `size_mm` = 这张图的图幅，与
 * `do_export` 出的页面一致；脚本按 `bbox_inches` 存盘的图，图幅就是 savefig 裁出来的那个框，
 * ADR 0098），画布 = `doc.page`。界面上只在对象头部显示一次。
 * 它与磁盘原件仍可能不同：升级前的排版按 figsize 保留着（`figure.frame = "figsize"`）、或原件
 * 是别的机器 / 别的 matplotlib 存的（文字度量差零点几毫米）——判据是素材是矢量源且
 * `logical_w_mm` / `logical_h_mm` 与图幅差过 0.05 mm，满足时多说一句「磁盘上的原件是 … ；
 * 这里按图幅 … 出图」。
 *
 * ### 这里**不做**的事
 *
 * * 不现算「这个值合不合规范」。阈值一个字都不进组件；要判就加一条规则进
 *   `lib/validation.exportContextRaw()`（Session 11 的第 19 条）。
 * * 不列第二套问题清单。摘要 + 「查看问题」，完整清单在左侧问题面板（§四）。
 *   **唯一例外是阻断项**：它们逐条列在知情确认框上方（无筛选、无修复、一个
 *   「定位」入口），其下一句提示 +「去修改」；**不拦导出**，未处理的项自动记进报告。
 * * 不拼载荷。请求的构造只有 `lib/exportRequest.buildExportRequest()` 一处。
 * * 不出现内部标识：库名、gid、对象 id、绝对路径一个都不进这个界面（§五）。
 */
import {
  Fragment,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { useTranslation } from "react-i18next";
import { flushSync } from "react-dom";
import {
  Check,
  BookOpen,
  Download,
  FileExclamationPoint,
  ImageOff,
  Info,
  OctagonAlert,
  RefreshCw,
  TriangleAlert,
  X,
} from "@/components/ui/icons";
import { ICON_SIZE, IconSlot } from "@/components/ui/Icon";
import { CanvasThumb } from "./CanvasThumb";
import { ExportManuscriptPreview } from "./ExportManuscriptPreview";
import { ExportZoomStage } from "./ExportZoomStage";
import { ScriptStyleAction } from "./ScriptStyleAction";
import { computeManuscriptLayout, type ManuscriptLayout } from "@/lib/manuscriptPreview";
import { columnName } from "@/lib/pageColumns";
import { exportLocationDisplay } from "@/lib/exportLocation";
import { ExportLocationRow, useExportLocationPicker } from "./ExportLocationRow";
import { RASTER_TOO_LARGE, isLocationFailure, largestDpiWithinLimit, missingSourceFigure } from "@/lib/exportRecovery";
import { requestRelinkSource, useClipboardStore } from "@/lib/clipboard";
import { useProjectSettingsPending } from "@/lib/projectSettingsPatch";
import { Checkbox } from "./ui/Checkbox";
import { Tip } from "./ui/Tooltip";
import { Segmented } from "./ui/Segmented";
import {
  engineErrorMsg,
  type AssetOriginalSpec,
  type ExportJob,
  type ExportOutput,
  type ExportScriptReport,
} from "@/lib/api";
import { formatMessage, literal, msg, t as translate, type UiMessage } from "@/i18n";
import { emitActivity } from "@/lib/activity";
import { useHtmlMarkup } from "@/lib/useHtmlMarkup";
import {
  onExportDefaultsHydrated,
  readExportDefaults,
  writeExportDefaults,
} from "@/lib/exportDefaults";
import { artifactValidationIssue, isSourceBackedZeroEdit } from "@/lib/artifactValidation";
import { inspectionState, knownAdvisories, textSizeNote } from "@/lib/artifactInspection";
import { RetryImg } from "@/components/ui/RetryImg";
import { SUBTLE_LINK_CLASS } from "@/components/ui/subtleLink";
import {
  contextFigureId,
  findExportPanel,
  figureOfPanel,
  figureThumbSrc,
  listExportableFigures,
  type ExportableFigure,
} from "@/lib/exportFigures";
import { openProblems } from "@/lib/issueFocus";
import type { Severity } from "@/lib/profile";
import { ignoredTransforms, type OriginalOutputSpec } from "@/lib/originalSpec";
import {
  exportContextIssues,
  exportContextRaw,
  rawIssuesForObject,
  summaryFor,
  type ValidationSummary,
} from "@/lib/validation";
import { buildProofPayload } from "@/lib/preflight";
import {
  defaultScope,
  epsAvailability,
  scriptAvailability,
  runtimeRegistration,
  pixelPreview,
  originalRasterGrid,
  PPI_DEFAULT,
  hasRaster,
  exportTargetKey,
  type ExportFormat,
  type ExportScope,
  type ExportRequestInput,
} from "@/lib/exportRequest";
import { runScriptsForExport, ranThisSession, type AutoRunTarget } from "@/lib/exportAutoRun";
import { copiesSourceVerbatim as copiesVerbatimFromRoute, svgNeedsRunPanels, unavailablePanels, type ExportRoute } from "@/lib/exportRoute";
import { captureExportSources } from "@/lib/exportSources";
import { needsTransparentPreview, pdfRedrawCandidate, pdfRedrawPanels, redrawOffered, scriptedBitmapPanels, transparentFillRedrawable } from "@/lib/scriptedBitmaps";
import { TRANSPARENT_PAPER } from "@/lib/paperBackground";
import { exportWarningLines } from "@/lib/exportWarnings";
import { fetchExportRoute, offerKeyOf, routeKeyOf, useExportRouteStore } from "@/store/exportRouteStore";
import { buildBatchInput, buildMergedPdfInput, type BatchShared } from "@/lib/exportBatchInput";
import { mergePdfPlan } from "@/lib/pdfPagesMerge";
import { useScriptRunStore } from "@/store/scriptRunStore";
import type { OverwritePolicy } from "@/lib/exportRequest";
import { newerObjectCount } from "@/lib/exportPayload";
import { CHECK_PROFILE_ID, type PublicationProfile } from "@/lib/profile";
import { profileName, profileOutputName } from "@/lib/profileText";
import { useLocale } from "@/i18n/react";
import { formatFixed } from "@/i18n/format";
import { journalCatalogUi } from "@/lib/journalUi";
import { JournalPicker } from "@/components/journal/JournalPicker";
import { applyJournalExport, dpiKindOf, journalExportAdvice } from "@/lib/journalExport";
import { exportImageKinds } from "@/lib/exportImageKinds";
import {
  bindingFor,
  journalCarry,
  resolveCheckSpec,
  type SpecCatalogEntry,
} from "@/lib/specBinding";
import { apiUrl, currentProjectId } from "@/lib/session";
import { boundedCount, captureTelemetry } from "@/lib/telemetry";
import { cn } from "@/lib/utils";
import { canRevealInFileManager, isDesktop, revealExportedFile } from "@/lib/desktop";
import { useEpsOpacityGate } from "./EpsOpacityPrompt";
import { groupMasks } from "@/lib/groupTree";
import { annotationsBelow, annotationsOf, clippedFigureDocument, figureClipOf, singleAnnotatedDocument } from "@/lib/singleExportDoc";
import { useOriginalAvailability, useOriginalSpec } from "@/hooks/useOriginalSpec";
import { useExportPanelPreview } from "@/hooks/useExportPanelPreview";
import { ExportPreviewScope } from "@/components/ExportPreviewScope";
import { useExportPreviewImage, useExportPreviewStatus } from "@/hooks/useExportPreviewStatus";
import { figureSnapshotFor } from "@/lib/figureSnapshot";
import { engineTransport } from "@/lib/engineTransport";
import { hasFigureSnapshotPreview } from "@/lib/figureSnapshotPreview";
import { useDocumentPreviewOwner } from "@/hooks/useDocumentPreviewOwner";
import { isJustBakedBaseline, prepareScriptedBitmapsForRedraw, prepareScriptedPdfOriginalsForRedraw, redrawPdfOriginalsWithScript } from "@/store/actions";
import { pdfFontFactsOf, usePdfFontFacts } from "@/store/pdfFontFacts";
import { useAssetStore } from "@/store/assetStore";
import { exactPanelRender, previewRenderForProject, useExactPanelManifest, useRenderStore } from "@/store/renderStore";
import { useRuntimeAssetStore } from "@/store/runtimeAssetStore";
import { useSelectionStore } from "@/store/selectionStore";
import {
  beginExportBatch,
  recordBatchFrozen,
  cancelCurrentExport,
  dropFinishedBatch,
  recordBatchJob,
  recordBatchStartFailure,
  refreshExportStatus,
  requestBatchCancel,
  prepareExport,
  runExport,
  resetExportState,
  useExportStore,
  type ExportBatch,
} from "@/store/exportStore";
import { useProfileStore } from "@/store/profileStore";
import { useProjectStore } from "@/store/projectStore";
import { reviewExportProject } from "@/store/exportProject";
import { captureDocumentPreviewOwner, useDocumentStore } from "@/store/documentStore";
import { PRO_NAME } from "@/lib/brand";
import { licenseVisible, useLicenseStore } from "@/store/licenseStore";
import { openSubmitDialog } from "@/store/submissionCheckActions";
import { PremiumLock } from "./license/PremiumLock";
import { dialogCovered, EXPORT_DONE_DISMISS_MS, useUiStore } from "@/store/uiStore";
import { useWorkspaceStore } from "@/store/workspace";
import { originalExportCrop, isRuntimePanel, objectLabel, originalExportBox, panelFullSize, panelRotation, type CanvasObject, type FigureDocument, type PanelObject } from "@/types/document";
import type { ThumbObject } from "@/types/thumb";
import { cropToVisibleContent, croppedDocument } from "@/lib/exportCrop";
import { frameCanvasOf, isZeroPad } from "@/lib/framePad";
import { panelContentLayout, panelContentTransform, panelTransformCss } from "@/lib/panelTransform";
import {
  getValidationSummary,
  originalValidationFor,
  croppedValidationFor,
  rawIssuesFor,
  runValidation,
  prepareValidationSources,
  useValidationStore,
} from "@/store/validationStore";
import { Button, IconButton } from "./ui/Button";
import { MiddleEllipsis, PathSentence } from "./ui/MiddleEllipsis";
import { scrollFadeStyle, useScrollFade } from "./ui/scrollFade";
import { Details, Summary } from "./ui/Details";
import { FormRow } from "./FormRow";
import { Dialog } from "./ui/Dialog";
import { TextInput } from "./ui/Input";
import { TaskDiagnostic } from "./TaskDiagnostic";
import { SendReportButton } from "./SendReportButton";
import { Select } from "./ui/Select";
import { Spinner } from "./ui/Spinner";
import { Toggle } from "./ui/Toggle";
import { CountChip, type CountTone } from "./ui/CountChip";
import { FieldGroup, FormSection } from "./ui/FormSection";
import { Notice } from "./ui/Notice";
import { splitNoticeSentences } from "@/lib/noticeText";
import { ProgressBar } from "./ui/ProgressBar";


/** 导出终局 toast 的主人：重开对话框 / 新一轮开始时撤掉 */
/** 「规范」下拉末尾「选择期刊」那一项的值（不是规范 id） */
const PICK_JOURNAL = "__choose-journal__";

const EXPORT_STATUS_OWNER = "export.result";

/** 本对话框的文案都在 `dialogs:export.*` 下 */
/** 一条失败的原始材料：标题（一句人话）+ 后端原文 + 可选稳定码 */
interface FailureRaw {
  /** 失败事件的稳定身份（原始错误描述符 / 稳定码，**不是**翻译后的文字）：排先后、重置详情都认它，切语言不改变它 */
  id: string;
  title: string;
  text: string;
  code?: string;
  /** `text` 是标题之外的补充（出路 / 技术原文）：整段进「详情」，不再接在标题后面 */
  detailOnly?: boolean;
}
type FailureKind = "refusal" | "start-error" | "cancel-error" | "poll-error" | "reveal-error";

/**
 * 导出脚部状态区的失败条**同时最多一条**：几路错误各自在不同时刻出现，后来的替换前一条（按「由空变有 / 内容变了」
 * 的先后盖戳，取戳最大的那路）。原文是一句读得懂的话就接在标题后面（连着两句就取开头放得下的整句，其余进详情）；裸的「HTTP 500」、过长或多行的整段进「详情」，
 * 详情里再带上稳定码——不再只剩一个状态码。
 */
function useLatestFailure(raw: Record<FailureKind, FailureRaw | null>) {
  const book = useRef({ n: 0, stamp: {} as Record<string, number>, last: {} as Record<string, string | null> });
  const kinds = Object.keys(raw) as FailureKind[];
  for (const k of kinds) {
    const sig = raw[k] ? raw[k]!.id : null;
    if (sig !== null && sig !== book.current.last[k]) book.current.stamp[k] = ++book.current.n;
    book.current.last[k] = sig;
  }
  const live = kinds.filter((k) => raw[k]);
  if (live.length === 0) return null;
  const kind = live.reduce((a, b) => ((book.current.stamp[b] ?? 0) > (book.current.stamp[a] ?? 0) ? b : a));
  const r = raw[kind]!;
  const bare = /^HTTP \d{3}$/.test(r.text.trim());
  const split = r.detailOnly ? { inline: null, detail: r.text.trim() || null } : bare ? { inline: null, detail: r.text.trim() } : splitNoticeSentences(r.text);
  const detail = [r.code, split.detail].filter(Boolean).join("\n") || null;
  return { kind, id: r.id, title: r.title, inline: split.inline, detail };
}

/**
 * 起作业失败的一条原材料。有具体的、翻译过的原因（源文件已变 / 会话失效 / 连接失败……）时，**那一句就是标题**
 * （用户要读的是原因，不是「导出没完成」）；连着的出路句、稳定码进详情。只有后端原文（裸「HTTP 500」、
 * 没有文案的 code）才用通用标题兜底，原文进详情。
 */
function startFailureRaw(code: string, message: UiMessage): FailureRaw {
  const text = formatMessage(message);
  const id = `${code}:${JSON.stringify(message)}`;
  const known = message.key !== "literal" ? splitNoticeSentences(text) : null;
  if (known?.inline) return { id, title: known.inline, text: known.detail ?? "", code, detailOnly: true };
  return { id, title: ex("failTitle"), text, code };
}

/** 批里「合成的多页 PDF」那一项的占位 id（不是任何一张图的 figureId） */
const MERGED_PDF_ID = "merged-pdf";

const ex = (key: string, values?: Record<string, unknown>) =>
  translate(`export.${key}`, { ns: "dialogs", ...(values ?? {}) });

/** 可选的位图分辨率。**没有第二份**——数字进不了组件之外的任何地方 */
const PPI_VALUES = ["300", "600", "900", "1200"] as const;


/**
 * 默认文件名**跟着导出对象走**（审计 T33）：按原图 = 那张图的名字（面板名，
 * 否则文件 stem），按画布 = 画布名。用户改过之后就不再动它（`filenameTouched`
 * ——按标志不按字符串：他恰好敲回默认值也算改过）。合法性不在这里判，那是
 * `lib/exportName.ts` 的事（严格同源对）。
 */
export function defaultExportName(
  scope: ExportScope,
  panel: PanelObject | null,
  doc: Pick<FigureDocument, "name">,
): string {
  if (scope === "original" && panel) return panel.name ?? figureOfPanel(panel).name;
  return doc.name;
}

/**
 * 「定位」/「查看问题」把对话框让开时留下的表单状态。对话框组件本身一直挂着
 * （`App` 里无条件渲染），所以这只是一个 ref，不进 store、不落盘；再点「导出」
 * 时原样还回去（确认态除外——问题集合可能已经变了）。换了文档就作废。
 */
interface ParkedState {
  documentId: string | null;
  scope: ExportScope;
  formats: string[];
  ppi: string;
  filename: string;
  filenameTouched: boolean;
  withReport: boolean;
  withScript: boolean;
  transparentFor: string | null;
  strict: boolean;
}

/** 此刻快速编辑正在编的那张图（打开对话框那一刻现取，不从渲染闭包里拿） */
function currentFigurePanel(): PanelObject | null {
  const id = useWorkspaceStore.getState().activePanelId;
  if (!id) return null;
  const o = useDocumentStore.getState().doc.objects.find((x) => x.id === id);
  return o?.type === "panel" ? o : null;
}

export function ExportDialog() {
  // 订阅语言变化：文案是模块级 ex() 拼出来的，没有这一句切语言后停在旧语言上
  useTranslation(["dialogs", "common"]);
  const requested = useUiStore((s) => s.exportOpen);
  // 设置 / 论文样式压在上面时整层藏起来（状态不丢），它们关掉就回来（审计 T35）
  const covered = useUiStore((s) => dialogCovered(s.dialogStack, "export"));
  const setOpen = useUiStore((s) => s.setExportOpen);
  const doc = useDocumentStore((s) => s.doc);
  const commit = useDocumentStore((s) => s.commit);
  const documentId = useDocumentStore((s) => s.documentId);
  const activeCanvasId = useDocumentStore((s) => s.activeCanvasId);
  const assets = useAssetStore((s) => s.byId);
  const [redrawBitmaps, setRedrawBitmaps] = useState(true);
  const [redrawBusy0, setRedrawBusy] = useState(false);
  /** 导出开始时替用户运行脚本（SVG / EPS 要同一次运行的结果）：期间主按钮转圈，说「正在运行脚本…」 */
  const [runBusy, setRunBusy] = useState(false);
  const redrawBusy = redrawBusy0 || runBusy;
  /** 本回导出已经自动运行过的图（同一次点击内不重复）；用户重新点导出时清空。ref：重进 `start()` 要立刻读到 */
  const autoRunAttempted = useRef<Set<string>>(new Set());
  /** 自动运行没跑通的图 → 因它而放弃的格式（svg / eps）；其余格式照常导出 */
  const autoRunBlocked = useRef<Map<string, string[]>>(new Map());
  const [autoRunFailedFiles, setAutoRunFailedFiles] = useState<string[]>([]);
  const autoRunAbort = useRef<AbortController | null>(null);
  /** 自动运行没跑通的格式不进请求（整版 / 单张：任何一张没跑通就整体去掉那个格式；每张单独导出：只去掉那一张的） */
  const formatsWithoutBlocked = (list: readonly string[], figure?: string): string[] => {
    const drop = new Set<string>();
    for (const [id, fmts] of autoRunBlocked.current) if (figure === undefined || figure === id) for (const f of fmts) drop.add(f);
    return list.filter((f) => !drop.has(f));
  };

  const [redrawAttempted, setRedrawAttempted] = useState<ReadonlySet<string>>(() => new Set());
  /**
   * PDF 原件那一遍试过的面板，**与上面位图那一遍分开记**：同一块面板会先以位图被换成同脚本的矢量主文件（id 不变），
   * 换来的 PDF 才是 Type 3 的那一份——共用一个集合，这张图就被「位图试过了」挡掉，Type 3 原样导出
   * （体验报告 v3.1 E1）。键带着当时的文件**与它的版本**（素材 mtime）：换了文件、或脚本 / 外部改写了同一路径的 PDF，
   * 都是新的一次——否则上回试画失败的标记会挡住改写后仍是 Type 3 的那一份（Codex #2710）。
   */
  const [pdfRedrawAttempted, setPdfRedrawAttempted] = useState<ReadonlySet<string>>(() => new Set());
  const pdfAttemptKey = (p: PanelObject) => `${p.id}\0${p.fileId}\0${assets[p.fileId]?.mtime ?? ""}`;
  /** 试过但保留了原件的那几张（名字），导出前那一行如实说 */
  const [redrawKept, setRedrawKept] = useState<string[]>([]);
  /** 同上，PDF 原件：字体有问题、想重画却试画失败而保留了原件的那几张 */
  const [redrawPdfKept, setRedrawPdfKept] = useState<string[]>([]);
  const [rerunAfterRedraw, setRerunAfterRedraw] = useState<OverwritePolicy | null>(null);
  const mode = useWorkspaceStore((s) => s.mode);
  const activePanelId = useWorkspaceStore((s) => s.activePanelId);
  // 订阅**值**而不是订阅一个现算的摘要：摘要的组装只有 `summaryFor()` 一份
  const validationIssues = useValidationStore((s) => s.issues);
  const validationReady = useValidationStore((s) => s.ready);
  const validationFailed = useValidationStore((s) => s.failed);
  const storeJob = useExportStore((s) => s.job);
  const running = useExportStore((s) => s.running);
  const batch = useExportStore((s) => s.batch);
  const batchActive = !!batch && !batch.done;
  /** 一批收尾后，结果块读的是汇总作业；其余时候是 store 里当前那一个 */
  const job = batch?.done ? batch.aggregate : storeJob;
  /** 有作业在飞，或一批还没收尾（两张之间也算忙；撞名停住的那一张不算——它在等用户决定） */
  const busy = running || (batchActive && storeJob?.status !== "conflict");
  const startError = useExportStore((s) => s.startError);
  const pollError = useExportStore((s) => s.pollError);
  const refreshing = useExportStore((s) => s.refreshing);
  const cancelError = useExportStore((s) => s.cancelError);
  const cancelState = useExportStore((s) => s.cancelState);
  const editedDuringExport = useExportStore((s) => s.editedDuringExport);

  const [formats, setFormats] = useState<string[]>(
    () => readExportDefaults().formats,
  );
  const [ppi, setPpi] = useState(() => readExportDefaults().dpi);
  /**
   * 按期刊检查时导出初值跟着期刊走（`lib/journalExport`）：每个「文档 + 期刊」只套一次——之后用户在对话框里改的
   * 格式 / 分辨率照常留着，不在每次打开时被期刊再冲掉一遍
   */
  const journalApplied = useRef<string | null>(null);
  /** 上次套用时期刊建议的分辨率：图类变了（确认了图的种类）建议也跟着变，重新打开时只把分辨率往上抬（ADR 0227 §六） */
  const adviceApplied = useRef<string | null>(null);
  const [filename, setFilename] = useState(doc.name);
  /** 用户亲手改过文件名（之后切范围不再替他换默认名） */
  const [filenameTouched, setFilenameTouched] = useState(false);
  const [scopeState, setScope] = useState<ExportScope>(() => defaultScope(mode));
  /**
   * 单图 / 多图两档由工作区 mode 定（`fast_edit` = 单图，`layout` = 多图；以后改成按图数推出时
   * 只换这一行）。单图编辑**没有「输出范围」**：固定按原图尺寸导（标注 / 序号照常带入）。
   */
  const single = mode === "fast_edit";
  /** 多图时左栏预览挑的那一项（"page" = 整版，否则是 figureId）；null = 跟着导出内容走。只换预览，不改导出内容 */
  const [previewId, setPreviewId] = useState<string | null>(null);
  const [previewMode, setPreviewMode] = useState<ExportPreviewMode>("figure");
  const [slotStep, setSlotStep] = useState(0);
  const parked = useRef<ParkedState | null>(null);
  const [withReport, setWithReport] = useState(
    () => readExportDefaults().withProof,
  );
  // 勾选可能启动脚本去底色。只在勾选时所在的项目和文档有效，不能等换图后的 effect 再清空。
  const documentOwner = useDocumentPreviewOwner(doc);
  // 在表单挂载前决定项目。预检、导出目录和脚本的素材表都必须是同一份。
  const foreign = !!documentOwner.pj && documentOwner.pj !== currentProjectId();
  const open = requested && !foreign;
  useEffect(() => {
    if (requested && foreign) void reviewExportProject(documentOwner);
  }, [requested, foreign, documentOwner]);
  const [transparentFor, setTransparentFor] = useState<string | null>(null);
  const transparent = transparentFor === documentOwner.key && documentOwner.still();
  // 修改后的 .py（ADR 0171）：每次都要重跑一遍脚本，所以不记进导出默认值
  const [withScript, setWithScript] = useState(false);
  /** SVG「文字转为轮廓」（ADR 0144 修订 2026-12-21）：默认不勾；本次运行期间记住，不进导出默认值 */
  const [svgOutlineText, setSvgOutlineText] = useState(false);
  /** 严格核验产物（ADR 0068 的 `strict` 政策）：必需项失败或无法核验的那一项不发布 */
  const [strict, setStrict] = useState(
    () => readExportDefaults().strictInspection,
  );
  /**
   * 打开对话框那一刻已经落定的作业：它是**上一回**的结果，不是这一回刚导完的。
   * 完成态脚部（「再次导出 · 完成」）只给这一回在对话框里跑完的作业；重新打开时
   * 脚部回到「开始导出」——用户打开导出就是要导，不该先面对一个「完成」。
   */
  const [settledJobId, setSettledJobId] = useState<string | null>(null);
  /** 全部成功后对话框自己收起的那次作业：再打开时结果块照常摆出，不再按「干净」藏起来 */
  const [autoClosedJobId, setAutoClosedJobId] = useState<string | null>(null);
  /** 完成态「在文件夹中显示」失败时的完整路径（不静默） */
  const [revealError, setRevealError] = useState<string | null>(null);

  /* ------------------------------ 出版规范 ------------------------------- */
  const specRecords = useProfileStore((s) => s.specs);
  const catalog = useMemo<SpecCatalogEntry[]>(
    () =>
      specRecords.map((r) => ({
        id: r.id,
        display_name: profileName(r),
        name_key: r.name_key || undefined,
        version: r.version,
        built_in: r.built_in,
        data: r.data,
      })),
    [specRecords],
  );
  const docProfileId = doc.profile?.id;
  const [profileId, setProfileId] = useState(
    () => docProfileId ?? readExportDefaults().profileId,
  );

  /* --------------------------- 这次要导的是什么 --------------------------- */
  /*
   * 下面几个 memo 读的是 store 的**当前快照**（候选清单问文档 / 素材清单 /
   * runtime 清单，`contextFigureId` 问工作区与选区，`findFigurePanel` 问文档），
   * 所以依赖里必须带上那几份状态——只挂 `figureId` 的话，对话框开着时素材被
   * 删/掉线，组件重渲染了而 memo 还是旧值：那颗按钮继续亮着，按下去后端报
   * `source_missing`（PR #214 复审）。那几份状态是**触发重算的信号**，不是入参，
   * linter 看不见那一层。
   */
  const runtimeAssets = useRuntimeAssetStore((s) => s.assets);
  const runtimeById = useRuntimeAssetStore((s) => s.byId);
  // 缩略图换代用（对象头与清单行共用 `figure.stamp`，runtime 预览重画时要跟着换）
  const runtimePreviewNonce = useRuntimeAssetStore((s) => s.previewNonce);
  const assetPanels = useAssetStore((s) => s.panels);
  const canvases = useDocumentStore((s) => s.canvases);
  const selectedIds = useSelectionStore((s) => s.ids);
  /** 项目里能按原图导的图：文档里的面板优先，其次素材清单里还没上画布的 */
  const figures = useMemo(
    () => listExportableFigures(),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [doc.objects, canvases, activePanelId, selectedIds, assets, assetPanels, runtimeAssets, runtimeById, runtimePreviewNonce],
  );
  /**
   * 多图排版里「每张图」= **当前激活画布上**的图面板（用户 10-21 裁决，设计稿左栏的「整版 / 图 a / 图 b」）。
   * 隐藏的图也算在画布上（与「隐藏的图也计数」一致）；素材库里还没上画布的图、别的画布上的图都不在其内——
   * 左栏缩略图条、`每张图单独导出` 的批都只认它。
   */
  useEffect(() => {
    if (!open) return;
    const store = useAssetStore.getState();
    for (const figure of figures) {
      if (figure.panel?.chart || figure.panel?.figureSnapshot || figure.panel?.figureOrigin) continue;
      void store.ensureOriginalSource(figure.figureId);
    }
  }, [open, figures]);
  const canvasFigures = useMemo(
    () =>
      figures.filter((f) =>
        doc.objects.some((o) => o.type === "panel" && o.fileId === f.figureId),
      ),
    [figures, doc.objects],
  );
  /**
   * 用户在对话框列表里点过的那张。**对话框本地状态**，打开时清空：它是这一次
   * 导出的选择，不是画布选区，也不进工作区——点缩略图不该改画布上选中了什么。
   */
  const [pickedFigureId, setPickedFigureId] = useState<string | null>(null);
  /**
   * 这次导的是哪一张：用户点过的优先（还在清单里才算数——对话框开着时素材
   * 被删了，点过的那张不能变成一个凭空的 id）；没点过就按上下文
   * （快速编辑正在编的 → 画布上选中的面板 → 项目里只有一张时就是它）。
   */
  const figureId = useMemo(
    () =>
      pickedFigureId && figures.some((f) => f.figureId === pickedFigureId)
        ? pickedFigureId
        : contextFigureId(figures),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [pickedFigureId, figures, activePanelId, selectedIds, doc.objects],
  );
  /*
   * 可用性与规格走 `hooks/useOriginalSpec` 那一份绑定——它订阅了规格依赖的
   * **每一份**状态（文档 / 渲染态 / 素材清单 / runtime 清单）。这里从前只挂
   * 素材清单：素材被删/掉线时会重算，但渲染回来、图幅同步进文档时**不会**
   * ——对话框于是停在打开那一刻的旧尺寸，与快速编辑条上的数对不上（审计 T33：
   * 75.3 × 58.7 对 80 × 57.6）。快速编辑条用的是同一个 hook，两处不可能再各挂
   * 各的依赖。`anyFigures` 仍要给：**「没选」与「没得选」是两句不同的话**。
   */
  const target = useMemo(
    () => (figureId ? findExportPanel(figureId) : null),
    // Selection and workspace choose the same-file instance, not just the file.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [figureId, doc.objects, canvases, activePanelId, selectedIds],
  );
  const panel = target?.panel ?? null;
  const availability = useOriginalAvailability(figureId, {
    anyFigures: figures.length > 0,
    panel,
  });
  /**
   * 这次导出每个面板用哪份来源——**后端回答**（`/api/export/validate` 的 `route`，#1209），
   * 对话框与预检不再各自推算。键对不上当前输入（改了编辑 / 范围 / 格式）就当没有，走
   * `lib/exportRoute` 的退路；请求在输入稳定 250ms 后发，失败不打扰用户。
   */
  /**
   * 单图档没有「输出范围」：默认固定按原图尺寸导。**原图口径不可用时**（这张图没有磁盘原件——例如脚本现跑出来后
   * 重开、素材清单里还没有它——或根本没有可选的图）静默改按画布导（内部 canvas scope，界面上不出现范围选择、
   * 不报错）；左栏预览如实显示导出的页面与页面尺寸（`ExportPreviewPane` 的 `fallbackPage`）。多图档由用户选。
   */
  /** 后端成功响应且明确「不认」这张 runtime 图：不静默改走画布，让用户显式选（下面的 note + 按钮） */
  const [canvasAccepted, setCanvasAccepted] = useState(false);
  const runtimeRefused =
    single && !!figureId && figureId.startsWith("runtime:") && runtimeRegistration(figureId) === false;
  useEffect(() => {
    if (!open) setCanvasAccepted(false);
  }, [open, figureId]);
  // 明确「不认」的 runtime 图：留在原图口径（按钮灰、给 note），用户显式点「改按画布导出」才退到画布；其余不可用情形照旧静默退画布
  const scope: ExportScope = single
    ? availability.ok || (runtimeRefused && !canvasAccepted)
      ? "original"
      : "canvas"
    : scopeState;
  const singleFallback = single && scope === "canvas";
  /**
   * 单图档、原图口径、画布上有可见标注（QA-WIN-20）：`lib/singleExportDoc` 把「图 + 标注」合成一份以原图图幅为页面的
   * 文档。**预览画这份；请求里的 `original.objects` 取这份里的标注部分**——预览与文件同一个来源。后端用整版导出那条
   * RenderCore 路径把标注画在原图上（PDF / SVG / PNG / TIFF / EPS 都带）。没有标注 = null，请求与从前逐字节相同。
   */
  // 单图画布留白（ADR 0161）：与画布上画纸同一份事实（`frameCanvasOf`，紧凑边读精确 manifest）；没有留白 = null
  const exactManifest = useExactPanelManifest(single ? panel : null);
  const framePad = useMemo(
    () =>
      single && scope === "original" && panel && !(isZeroPad(doc.framePad) && !doc.framePadTight?.length)
        ? frameCanvasOf(doc, panel, exactManifest).pad
        : null,
    [single, scope, panel, doc, exactManifest],
  );
  const annotatedDoc = useMemo(
    () =>
      single && scope === "original" && availability.ok
        ? singleAnnotatedDocument(doc, panel, availability.spec, framePad ?? undefined)
        : null,
    [single, scope, availability.ok, availability.spec, doc, panel, framePad],
  );
  const annotations = useMemo(() => (annotatedDoc ? annotationsOf(annotatedDoc) : undefined), [annotatedDoc]);
  const annotationsUnder = useMemo(() => (annotatedDoc ? annotationsBelow(annotatedDoc) : 0), [annotatedDoc]);
  const figureClip = useMemo(() => {
    const clipped = !single && scope === "original" ? clippedFigureDocument(doc, panel, availability.spec) : annotatedDoc;
    return clipped ? figureClipOf(clipped) : undefined;
  }, [single, scope, doc, panel, availability.spec, annotatedDoc]);
  /** 单图退路导出的区域 = 可见对象并集包围盒（`lib/exportCrop`）；预览与尺寸读它，与请求同一份 */
  const fallbackCrop = useMemo(
    () =>
      annotatedDoc
        ? { page: annotatedDoc.page, objects: annotatedDoc.objects }
        : singleFallback
          ? cropToVisibleContent(doc.page, doc.objects)
          : null,
    [annotatedDoc, singleFallback, doc.page, doc.objects],
  );
  /**
   * 这次导出的文档：单图退路 = 裁后的文档（只算一次），检查、proof report、请求、预览全吃它；
   * 其余情形就是 `doc` 本身。不另设「裁切开关」——两份判据会分叉。
   */
  const exportDoc = useMemo(
    () => (singleFallback ? croppedDocument(doc) : doc),
    [singleFallback, doc],
  );
  const exportPage = exportDoc.page;
  /**
   * runtime 图的注册状态此刻未知（失效后 / 还没问过，且素材清单里也没有它）：打开对话框时主动问一次（下面的 effect），
   * 问到之前显示「正在确认这张图」并暂不放行导出——未知 ≠ 假，不先灰掉再翻（#1348 Codex）。
   */
  const figureChecking =
    single &&
    !!figureId &&
    figureId.startsWith("runtime:") &&
    runtimeRegistration(figureId) === null &&
    // 问过但没问成（传输失败）= 仍未知，不再「确认中」：照常请求原图口径，交给后端权威校验
    !runtimeById[figureId]?.checked;
  const checkedPanelId = panel?.id;
  const checkedFileId = panel && isRuntimePanel(panel) ? panel.fileId : null;
  useEffect(() => {
    if (!open || !panel || !checkedFileId) return;
    const store = useRuntimeAssetStore.getState();
    store.invalidate([checkedFileId]); // 打开时要**新鲜**的注册状态：旧的 false 在用户重跑注册之后是错的
    store.ensure(panel);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, checkedPanelId, checkedFileId]);
  const renderByKey = useRenderStore((s) => s.byKey);
  const tracked = useRenderStore((s) => s.tracked);
  const stopped = useRenderStore((s) => s.stopped);
  const sources = useMemo(
    () => captureExportSources(exportDoc, panel, { byKey: renderByKey, tracked, stopped }),
    [exportDoc, panel, renderByKey, tracked, stopped],
  );
  const routeKey = routeKeyOf({ scope, formats, ...sources, figureId });
  const offerKey = offerKeyOf({ scope, ...sources, figureId });
  const route = useExportRouteStore((s) => (s.key === routeKey ? s.route : null));
  const offers = useExportRouteStore((s) => (s.offerKey === offerKey ? s.offers : null));
  const refreshRoute = useExportRouteStore((s) => s.refresh);
  const invalidateRoute = useExportRouteStore((s) => s.invalidate);
  // 打开的那一刻先把上一次的答案作废：250 ms 防抖 + 往返期间界面走退路（不比现状乐观），
  // 不拿关着时的旧 offers 去禁用 / 放开 EPS
  useEffect(() => {
    if (open) invalidateRoute();
  }, [open, invalidateRoute]);
  // 只在对话框开着时取；每次打开（`open` false→true）都重取一次，哪怕输入没变——
  // 脚本登记可能在对话框关着的时候变了。关着不发请求
  useEffect(() => {
    if (!open) return;
    const timer = setTimeout(() => void refreshRoute(inputOf()), 250);
    return () => clearTimeout(timer);
    // inputOf 每次渲染都是新函数；真正决定 route 的输入都在 routeKey 里
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, routeKey, refreshRoute]);
  /**
   * 这次的检查、留档与严格核验**按哪张画布算**：原图 = 那张图所在的画布（它可能不是
   * 当前画布），画布 = 当前画布。下面的规范、摘要、导出上下文检查、报告的条目与规范戳、
   * 严格核验的 `profile_id` 全都从这一个 id 取——各取各的，就会出现「摘要按目标画布的
   * 8 pt 判干净、报告却说按当前画布的 10 pt 查过」（Codex 评审 #596 P1）。
   */
  const checkCanvasId =
    scope === "original" && target ? target.canvasId : activeCanvasId;
  const checkOnActive = checkCanvasId === activeCanvasId;
  /**
   * **实际生效的规范只解析一次**（ADR 0029），解析的是 `checkCanvasId` 那张画布的
   * 绑定：有快照就按快照，没有才按全局现值。导出面板不许自己再挑一遍——那正是
   * 「预检说合规、导出按另一套规矩」的来源。
   *
   * - 当前画布：绑定读现值 `doc.profile`（`canvases[]` 那份要等切画布才回写），
   *   没绑过时按检查依据（`resolveCheckSpec` 的回退：通用可读性，与问题面板同一份；ADR 0029 §6e）——
   *   不再看「上次导出用过哪套」的本机偏好，否则面板与导出会按两套规矩说话；
   * - 别的画布：**只按它自己的绑定**，与 `collectCanvases()` 给那张画布跑检查时的
   *   输入逐字相同——摘要是按那一份算出来的，报告与严格核验就不能盖另一份的戳。
   */
  const resolved = useMemo(
    () =>
      resolveCheckSpec(
        checkOnActive
          ? doc.profile
          : canvases.find((c) => c.id === checkCanvasId)?.profile,
        catalog,
      ),
    [checkOnActive, checkCanvasId, doc.profile, canvases, catalog],
  );
  const profile: PublicationProfile = resolved.profile;
  /** 这次生效的那套规范的 id：规范下拉的显示值、严格核验的 `profile_id` 都认它 */
  const checkProfileId =
    resolved.profileId ?? (checkOnActive ? profileId : CHECK_PROFILE_ID);
  /** 这次检查的那张画布是不是按期刊选的（规范下拉据此多出期刊那一项） */
  const checkJournal =
    journalCatalogUi() &&
    !!(checkOnActive ? doc.profile : canvases.find((c) => c.id === checkCanvasId)?.profile)?.journalRef;
  /** 这次按哪套规范查的（检查结论里说出来）；取名与问题面板的证据句同一做法 */
  const locale = useLocale();
  const checkSpecName = useMemo(() => {
    // 按期刊选的绑定（中性底 + 期刊覆盖）：结论里说期刊名，不说「期刊底」
    const journalName = (checkOnActive ? doc.profile : canvases.find((c) => c.id === checkCanvasId)?.profile)
      ?.journalRef?.label;
    if (journalName && journalCatalogUi()) return journalName;
    const record = resolved.profileId
      ? specRecords.find((r) => r.id === resolved.profileId)
      : undefined;
    return profileOutputName(resolved.profile, record);
    // 内置规范的名字（`profileName`）在调用时按当前语言成文：换语言要重算，否则结论行换了语言、
    // 规范名还是旧的（#1194 评审 P2；问题面板 NoneEvidence 同一条，Codex #832）
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [resolved, specRecords, locale, checkOnActive, doc.profile, canvases, checkCanvasId]);
  /** 别的画布上的规范在这里改不了（`applyProfile` 写的是当前画布）——说出原因，不静默改错画布 */
  const checkCanvasName = checkOnActive
    ? null
    : (canvases.find((c) => c.id === checkCanvasId)?.name ?? "");

  useEffect(() => {
    if (!open) return;
    void useProfileStore.getState().load();
    // **当场同步跑一遍检查**：防抖那 250ms 里对话框会说"检查通过"，
    // 而那句话在检查跑完之前是假的。纯计算，没有请求
    runValidation();
    /*
     * 匿名用量统计：**预检真的算完之后**记一次。计数在这里**现取**而不是读
     * 渲染闭包里的 `summary`——上一次渲染发生在 `runValidation()` 之前。
     * 发出去的只有四个计数 + 一个布尔：文案、字体名、对象 id、文件名一个不发。
     */
    const fresh = getValidationSummary("activeCanvas");
    captureTelemetry("preflight_completed", {
      errors: boundedCount(fresh.counts.error),
      warnings: boundedCount(fresh.counts.warn),
      not_verifiable: boundedCount(fresh.counts.not_verifiable),
      suggestions: boundedCount(fresh.counts.suggestion),
      passed: fresh.counts.error === 0 && fresh.counts.warn === 0,
    });
    /*
     * 这几个初值现取，**不从渲染闭包里拿**：下面那行依赖里没有 `doc`，
     * linter 看不见这一层，但闭包里的 `doc` 在 effect 真正跑的时候就是当下
     * 那一份（effect 只在 `open` / `documentId` 变化时跑，两者变化都会带来
     * 一次重渲染）。现取只是把这件事写明白，顺便挡住以后加依赖时的走样
     */
    const snap = useDocumentStore.getState().doc;
    setPreviewId(null);
    setPreviewMode("figure");
    setSlotStep(0);
    const prior = useExportStore.getState();
    setSettledJobId(prior.job && !prior.running ? prior.job.job_id : null);
    setRevealError(null);
    setPickedFigureId(null);
    setProfileId(snap.profile?.id ?? readExportDefaults().profileId);
    const advice = journalCatalogUi()
      ? journalExportAdvice(snap.profile, exportImageKinds(snap.objects, useRenderStore.getState()))
      : null;
    const journalKey = advice
      ? `${useDocumentStore.getState().documentId}\u0000${snap.profile?.journalRef?.id ?? ""}`
      : null;
    // 从「定位」/「查看问题」回来：把用户填过的东西原样还回去。换了文档不还
    const restore = parked.current;
    parked.current = null;
    if (
      restore &&
      restore.documentId === useDocumentStore.getState().documentId
    ) {
      setScope(restore.scope);
      setFormats(restore.formats);
      setPpi(restore.ppi);
      setFilename(restore.filename);
      setFilenameTouched(restore.filenameTouched);
      setWithReport(restore.withReport);
      setWithScript(restore.withScript);
      setTransparentFor(restore.transparentFor);
      setStrict(restore.strict);
      return;
    }
    if (journalKey && journalApplied.current !== journalKey) {
      journalApplied.current = journalKey;
      const d = readExportDefaults();
      const next = applyJournalExport({ formats: d.formats, dpi: d.dpi }, advice);
      setFormats(next.formats);
      setPpi(next.dpi);
      adviceApplied.current = String(advice?.dpi ?? "");
    } else if (journalKey && adviceApplied.current !== String(advice?.dpi ?? "")) {
      // 同一文档同一期刊，但图类变了、建议的分辨率跟着变：只把分辨率往上抬（用户在对话框里自己改的值只升不降，不冲掉）
      adviceApplied.current = String(advice?.dpi ?? "");
      const raise = advice?.dpi;
      if (raise != null) setPpi((prev) => (!Number.isFinite(Number(prev)) || raise > Number(prev) ? String(raise) : prev));
    }
    // scope 默认跟着当前工作流走，**但原图不可用时不静默改成画布**：
    // 那样用户会拿到一张他没要的图。可用性由下面那一行说出来
    const scope0 = defaultScope(useWorkspaceStore.getState().mode);
    setScope(scope0);
    // 默认文件名跟着导出对象走：正在编 Fig1_kinetics 就叫 Fig1_kinetics，不叫画布名
    setFilenameTouched(false);
    setFilename(defaultExportName(scope0, currentFigurePanel(), snap));
    /*
     * **依赖只有「打开」与「换文档」，没有 `doc.profile`。**
     * 在对话框里挑一套出版规范会 `commit()` 一个新的 `d.profile`，把它列进
     * 依赖的话这个初始化 effect 当场重跑：用户刚敲进去的文件名被冲回
     * `doc.name`、确认态被清、输出范围被改回默认——一串他没要求的重置，而且
     * 没有任何提示（PR #214 第七轮评审）。
     * `doc.name` 同理：改名不该顺手把导出名冲掉。
     */
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, documentId]);

  // 导出默认值以后端为准（#715 PR-B）：这个对话框在 App 里常驻挂载，上面几个 useState 的初值
  // 在挂载那一刻读的本机缓存——换了 origin 的首启那一刻还是空的。后端那份取回来之后重读一次；
  // 对话框此刻开着就先记下、**关上时**再重读（用户可能正在改，不当面换掉；但也不丢——
  // 否则关了再开仍是取回前的 600 ppi，#719 Codex P2）
  const hydrationDeferred = useRef(false);
  const applyHydratedDefaults = useCallback(() => {
    const d = readExportDefaults();
    setFormats(d.formats);
    setPpi(d.dpi);
    // 后端那份默认值盖回来了：下次打开时期刊再套一次
    journalApplied.current = null;
    adviceApplied.current = null;
    setWithReport(d.withProof);
    setStrict(d.strictInspection);
  }, []);
  useEffect(
    () =>
      onExportDefaultsHydrated(() => {
        if (useUiStore.getState().exportOpen) hydrationDeferred.current = true;
        else applyHydratedDefaults();
      }),
    [applyHydratedDefaults],
  );
  useEffect(() => {
    if (open || !hydrationDeferred.current) return;
    hydrationDeferred.current = false;
    applyHydratedDefaults();
  }, [open, applyHydratedDefaults]);

  // 本地活动信号：面板开着时输出范围是什么（初值与每次切换都发）。教程按它
  // 判「用户确认过原图 / 画布」——不读 DOM、不猜 CSS class
  useEffect(() => {
    if (open) emitActivity({ kind: "export.scope_changed", scope });
  }, [open, scope]);

  /* -------------------------------- 检查 --------------------------------- */
  const raster = hasRaster(formats);
  /** 期刊对导出的要求（气泡与分辨率选项用；初值在打开时已经套过） */
  const journalAdvice = useMemo(
    () => (journalCatalogUi() ? journalExportAdvice(doc.profile, exportImageKinds(doc.objects, { byKey: renderByKey })) : null),
    [doc.profile, doc.objects, renderByKey],
  );
  /** 期刊列了接受的格式、却没列这一种：照样能勾，气泡里说一句 */
  const unlisted = (f: ExportFormat) => !!journalAdvice?.listed && !journalAdvice.listed.has(f);
  const withJournalNote = (f: ExportFormat, hint: string) =>
    unlisted(f)
      ? `${hint}\n${ex("journalUnlisted", { journal: journalAdvice!.journal, format: f.toUpperCase() })}`
      : hint;
  const ppiOptions = useMemo(() => {
    const extra = journalAdvice?.dpi != null ? String(journalAdvice.dpi) : null;
    const values: string[] = [...PPI_VALUES];
    for (const v of [extra, ppi]) if (v && !values.includes(v)) values.push(v);
    return values.sort((a, b) => Number(a) - Number(b));
  }, [journalAdvice, ppi]);
  const journalDpiNote = journalAdvice?.dpi != null
    ? ex("journalDpi", {
        journal: journalAdvice.journal,
        detail: journalAdvice.dpiParts
          .map(([k, v]) => {
            if (!k) return String(v);
            const kind = dpiKindOf(k);
            return `${kind ? translate(`panel.rasterKindName.${kind}`, { ns: "inspector" }) : k} ${v}`;
          })
          .join("\n"),
      })
    : null;
  // 只出 PDF 时这条规则自己就不出场（`exportContextRaw()` 先看格式里有没有
  // 位图）——**不在这里再判一次**：阈值与适用范围都归求值器，组件里加一层
  // "顺手的"守卫，就是两处判据分叉的起点
  const exportIssues = useMemo(
    () =>
      exportContextIssues({ formats, dpi: Number(ppi) }, profile, {
        documentId,
        canvasId: checkCanvasId,
      }),
    [formats, ppi, profile, documentId, checkCanvasId],
  );
  /**
   * 摘要**按导出目标取范围**（审计 T33）：按原图导出只算那张图上的问题——
   * 别的图的字号、页面的比例都不是这次要出的东西；按画布算整张画布。
   * 范围的裁法在 `summaryFor()` 一处，对话框不自己筛。
   */
  const targetObjectId = scope === "original" && panel ? panel.id : undefined;
  /** 原图导出的图幅（mm）：摘要的原图口径检查与留档的 `page_mm` 认同一份 */
  const originalWidthMm = targetObjectId
    ? (availability.spec?.widthMm ?? panel?.nativeW)
    : undefined;
  const originalHeightMm = targetObjectId
    ? (availability.spec?.heightMm ?? panel?.nativeH)
    : undefined;
  /**
   * 原图范围检查的是**原图那份产物**（scale 1、页面 = 图幅），不是图在画布上的摆法：
   * 画布那份字号乘了画布缩放，160 mm 的图缩到 80 mm 摆着时，8 pt 会被说成 4 pt
   * 的阻断，而导出的文件里它仍是 8 pt（ADR 0028）。同一个求值器、同一份输入，
   * 由 store 给出（`originalValidationFor`），对话框不自己求值；`validationIssues`
   * 只作为「检查刚重跑过」的信号进依赖。
   */
  const original = useMemo(
    () =>
      targetObjectId && originalWidthMm && originalHeightMm
        ? originalValidationFor(checkCanvasId, {
            objectId: targetObjectId,
            widthMm: originalWidthMm,
            heightMm: originalHeightMm,
            formats,
            route,
            pad: framePad,
          })
        : null,
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [validationIssues, checkCanvasId, targetObjectId, originalWidthMm, originalHeightMm, formats, route, framePad],
  );
  /**
   * 原图范围、选中的图只在素材 / 运行时清单里（`panel` 为 null）：它不在任何画布上，
   * 没有对象可按原图口径求值（`originalValidationFor` 要一个画布对象），而当前画布的
   * 问题是**别的东西**的问题——借来当结论，干净画布会被读成「这张图查过、没问题」，
   * 画布上的阻断项也会挡住一张无关的图（#1228 评审 P2）。如实说没检查：摘要记作
   * 「没查成」（`failed`，沿用既有的确认门禁与报告里的 checkFailed 档），不带任何画布条目。
   */
  const uncheckedOffCanvas = scope === "original" && !!figureId && !panel;
  /** 单图退路：检查吃裁后的文档（与交付物同一份），不吃整页的画布结果 */
  const cropped = useMemo(
    () => (singleFallback ? croppedValidationFor(checkCanvasId, exportDoc) : null),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [singleFallback, checkCanvasId, exportDoc, validationIssues],
  );
  const summary = useMemo(
    () =>
      summaryFor(
        uncheckedOffCanvas
          ? []
          : (original?.result?.issues ?? cropped?.result?.issues ?? validationIssues),
        {
        canvasId: checkCanvasId,
        objectId: targetObjectId,
        extra: exportIssues,
        ready: validationReady,
        failed:
          uncheckedOffCanvas ||
          validationFailed ||
          !!original?.failed ||
          !!cropped?.failed,
        },
      ),
    [
      uncheckedOffCanvas,
      original,
      cropped,
      validationIssues,
      checkCanvasId,
      targetObjectId,
      exportIssues,
      validationReady,
      validationFailed,
    ],
  );
  const errors = useMemo(
    () => summary.issues.filter((i) => i.severity === "error"),
    [summary.issues],
  );
  const notVerifiable = useMemo(
    () => summary.issues.filter((i) => i.severity === "not_verifiable"),
    [summary.issues],
  );
  /**
   * 导出时**还没处理的项**：阻断项 + 无法核验项 + **这一次没查成**（查不成时那份清单可能是更早
   * 留下的，不能当成「这一版的结论」）。不再要用户点头——导出永远可点，这批项自动记进
   * 样式检查报告（`forced` / `acknowledged` / `checkFailed`）与请求的 `validation.acknowledged`。
   */
  const hasUnhandled =
    errors.length > 0 || notVerifiable.length > 0 || summary.failed;
  // 有未处理项就**必须**留档：它是「导出时未处理的项」唯一的落点，用户关掉报告开关也不能让它消失
  const reportRequired = hasUnhandled;
  /**
   * 「高级」折叠区：用户本次打开后的手动选择（null = 没动过，跟着当下有效设置走）。
   * 对话框常驻挂载，初值在后端默认值水合 / 校验完成之前就定了，所以**不存「默认值」**，
   * 每次渲染按 `strict || hasUnhandled` 现算；关上对话框就忘掉用户的选择。
   */
  const [advancedUser, setAdvancedUser] = useState<boolean | null>(null);
  // 右栏是固定高度里的滚动区：上下沿有内容被遮住时画一小段渐隐（共享件 `ui/scrollFade`），滚到头就收
  const settingsRef = useRef<HTMLFieldSetElement>(null);
  const { fade: settingsFade, measure: measureSettingsFade } = useScrollFade(settingsRef, "y");
  const advancedOpen = advancedUser ?? (strict || hasUnhandled);
  useEffect(() => {
    if (!open) setAdvancedUser(null);
  }, [open]);
  const reportOn = withReport || reportRequired;

  /**
   * 这次导出会不会**照抄源位图**（而不是让引擎重画一张）。
   *
   * 判据里那个 `overrides.length` 不是细节：面板带 override 时后端会先让
   * worker 全质量重渲染一次，**拿到的是一份 PDF**——像素网格不复存在，
   * PPI 重新变得有意义。少了这一条，界面会对着一张即将被重画的图报源像素
   * 网格、还说 PPI 无关（PR #214 第四轮评审）。
   */
  const composed = !!annotatedDoc || !!figureClip?.length;
  const copiesSourceVerbatim = !composed && copiesVerbatimFromRoute({
    scope,
    spec: availability.spec,
    panel,
    assets,
    formats,
    route,
    guardOk: !panel || !artifactValidationIssue(panel),
  });

  // 有呈现、标注、剪切或留白时，后端按图幅反推源的两轴密度，像素数取整个输出页（转 90° 对调两轴）。
  const originalLook = useMemo(() => {
    const spec = availability.spec;
    if (scope !== "original" || !spec || spec.fallback) return undefined;
    const box = annotatedDoc?.page ?? originalExportBox(panel, spec);
    if (!composed && !panelLookOf(panel, spec)) return { box };
    return { box, sourcePixels: originalRasterGrid(box, spec, panel) };
  }, [scope, availability.spec, panel, annotatedDoc, composed]);

  /** 透明背景这次起不起作用：要有位图格式，且不是「照抄源位图」那条路 */
  const transparentApplies = raster && !copiesSourceVerbatim;
  /**
   * 透明背景对「没有脚本」的图只去掉画布背景（图自己画的底色在文件里，去不掉）：这次范围里有这样的图时
   * 在开关下面补一句。有脚本的图由脚本带着透明的 figure / axes 重画（后端 `_transparent_panel_ids`）。
   */
  const transparentPageOnly =
    transparentApplies &&
    transparent &&
    (scope === "original" && single ? (panel ? [panel] : []) : exportDoc.objects.filter((o): o is PanelObject => o.type === "panel" && !o.hidden)).some(
      (p) => !transparentFillRedrawable(p, assets),
    );

  /**
   * 位图产物的像素数，显示在对象头部那一行里。**只在选了位图格式时算**（§五）。
   * 出来多少像素**按这次的范围算**：原图范围下拿画布页面尺寸乘一遍是在报另一张
   * 图的数字（一张 70.6mm 的图摆在 180mm 画布上，600ppi 会显示成 4252px，而真实
   * 产物约 1668px）；位图原图更是照抄源像素网格，与 ppi 无关。
   */
  const pixels = raster
    ? pixelPreview(
        scope,
        Number(ppi),
        exportPage,
        availability.spec,
        copiesSourceVerbatim,
        originalLook,
      )
    : null;

  /**
   * EPS 这次给不给得出（ADR 0046）。判据在 `epsAvailability()` 一处：画布范围
   * 没有它；原图读后端同来源offer，缺offer才走旧脚本退路。**不隐藏选项**：禁用并
   * 说原因；勾过它的用户切到画布时，请求里自动不带它（`buildExportRequest`）。
   */
  // 「每张图单独导出」没有单一的 figureId：没有脚本的那张由后端逐项说原因
  const script = useMemo(
    () =>
      !single && scope === "original"
        ? { ok: true, reason: "none" as const, suffix: undefined }
        : scriptAvailability(scope, figureId, route),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [single, scope, figureId, assets, runtimeAssets, route],
  );
  const unreachable = useMemo(
    () => (scope === "canvas"
      ? [...new Set(unavailablePanels(route, formats))].filter((id) => {
          // The route describes the current same-name source; a historical
          // input is still drawable from its own execution.
          const owner = doc.objects.find((o) => o.type === "panel" && o.fileId === id)
          return !(owner && owner.type === "panel" && owner.figureOrigin !== undefined)
        })
      : []),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [scope, route, formats, doc.objects],
  );
  // 有脚本的 PDF 图导 SVG 要核同一次运行的快照：点导出之前就说哪几张要先运行（不自动运行）
  const svgNeedsRun = useMemo(
    () => [...new Set(svgNeedsRunPanels(route, formats, (id) => id.startsWith("runtime:") || !!assets[id]?.script))].filter((id) => {
      // 带保存快照引用 / 历史出处的面板按它自己的存档导，不要求现在运行
      const owner = doc.objects.find((o) => o.type === "panel" && o.fileId === id)
      return !(owner && owner.type === "panel" && (owner.figureOrigin !== undefined || figureSnapshotFor(owner) !== undefined))
    }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [route, formats, assets, doc.objects],
  );
  const eps = useMemo(
    () => {
      const own = offers ? epsAvailability(scope, figureId, route, single, offers, panel) : epsAvailability(scope, figureId, route, single, undefined, panel);
      // 「每张图单独导出」：EPS 逐张图判，当前预览的那一张没有脚本不该让整批都说「没有脚本」；
      // 只要有一张给得出就放开，给不出的那几张由各自的请求去掉 EPS / 后端逐项说原因
      if (!single && scope === "original" && !own.ok && canvasFigures.length > 1) {
        const any = canvasFigures.some((f) => f.figureId !== figureId && epsAvailability("original", f.figureId, null, false, undefined, f.panel ?? null).ok);
        if (any) return { ok: true, reason: "none" as const };
      }
      return own;
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [scope, figureId, assets, runtimeAssets, route, offers, single, panel, canvasFigures],
  );

  function inputOf(over?: Partial<ExportRequestInput>): ExportRequestInput {
    return {
      scope,
      formats,
      filename,
      ppi: Number(ppi) || PPI_DEFAULT,
      background: transparent && transparentApplies ? "transparent" : "white",
      includeReport: reportOn,
      includeScript: withScript && script.ok,
      scriptSuffix: script.suffix,
      svgOutlineText,
      strictInspection: strict,
      profileId: checkProfileId,
      // 后端的 `acknowledged` 策略 = 「这些阻断项导出时仍未处理」：自动带上，不再靠勾选
      acknowledged: [...new Set(errors.map((i) => i.ruleCode))],
      documentId,
      ...sources,
      figureId,
      spec: availability.spec,
      annotations,
      annotationsBelow: annotationsUnder,
      figureClip,
      framePad,
      route,
      offers,
      exportDir: exportDirNow,
      ...over,
    };
  }

  /**
   * 「这次能不能导」**只有这一份判断**。
   *
   * 主按钮的 `disabled` 与 `start()` 里的闸读的是同一个值——各写一遍的话，
   * 少写一条的那一侧就成了绕过去的路：第四轮评审那条 P1 是"按钮有闸、
   * `start()` 没有"，第五轮又抓到"两边都有，但 `start()` 那份少了一条"。
   * 一份判断、两个消费点，就没有"少写一条"这回事了。
   */
  // 导出位置的写入还在飞：导出键灰着，免得写到旧目录
  const locationUpdating = useProjectSettingsPending();
  // 此刻生效的导出目录：撞名确认的一部分（改了位置，旧确认列的文件就不在这里了）
  const exportDirNow = useProjectStore((s) => s.project?.export_dir ?? null);
  const prepared = prepareExport(inputOf());
  const filenameIssue = prepared.filenameProblem;
  // 本构建画不出来的对象（更新的构建写进来的，`isKnownObject`）：导出会少画它们，开始之前就拦下。
  // 「每张图单独导出」逐张带的标注出自同一张画布，按整张画布数
  const newerObjects = !single && scope === "original" ? newerObjectCount(exportDoc.objects) : prepared.newerObjects;
  const names = prepared.names;
  // 数的是**这次真会发出去的**格式（`names` 由 `buildExportRequest` 来，画布范围下
  // 勾着的 EPS 不在其中）：只勾 EPS 又切到画布，按钮得灰，不能发一个空格式列表
  const canStart =
    !prepared.error &&
    !figureChecking &&
    names.length > 0 &&
    !filenameIssue &&
    newerObjects === 0 &&
    !locationUpdating &&
    !redrawBusy &&
    (scope !== "original" || availability.ok);

  /**
   * 「每张图单独导出」= 一次点击把项目里每张图各导一份：多图排版 + 原图范围。后端一次作业仍只导一张原图，
   * 所以是**依次发多个普通作业**（下面的驱动 effect），每张各自按它自己的原图口径做检查与留档——
   * 走的就是单张导出的那条路，没有第二套。
   */
  const batchMode = !single && scope === "original";
  /**
   * 画布导出里会整张嵌入磁盘位图、但有脚本能重画的那些图（T-005）。默认导出前先转成脚本重画
   * （`prepareScriptedBitmapsForRedraw`：矢量主文件 / 精确采用，不试要用户对照的来源驱动）；
   * 取消勾选 = 用原文件。同一次打开里每张只试一次，试过没转成的不会每点一次导出就重跑一遍脚本。
   */
  const scriptedBitmaps = useMemo(
    () => (scope === "canvas" && !batchMode ? scriptedBitmapPanels(exportDoc.objects, assets, formats, route) : []),
    [scope, batchMode, exportDoc.objects, assets, formats, route],
  );
  const pendingRedraw = scriptedBitmaps.filter((p) => !redrawAttempted.has(p.id));
  /**
   * 有脚本、零编辑的 PDF 原件（画布 / 原图范围）：打开对话框就只读地问一次它们的字体事实（记忆、不跑脚本）；
   * 事实说用了 Type 3 或有缺字的，导出前与上面的位图一起默认用脚本重画（`prepareScriptedPdfOriginalsForRedraw`，
   * 一次可撤销的文档提交）；同一个勾选项取消 = 用原文件。「每张图单独导出」同样覆盖（画布上的全部面板）。
   */
  const pdfCandidates = useMemo(
    () => pdfRedrawPanels(scope === "original" && !batchMode ? (sources.panel ? [sources.panel] : []) : sources.doc.objects),
    [batchMode, scope, sources],
  );
  const pdfFactsByKey = usePdfFontFacts((s) => s.byKey);
  const pdfCandidateFiles = pdfCandidates.map((p) => p.fileId).join("\0");
  useEffect(() => {
    if (!open || !pdfCandidateFiles) return;
    for (const fileId of new Set(pdfCandidateFiles.split("\0"))) usePdfFontFacts.getState().request(fileId);
  }, [open, pdfCandidateFiles]);
  const pdfProblemPanels = pdfCandidates.filter((p) => redrawOffered(p, pdfFontFactsOf(p.fileId, pdfFactsByKey)));
  /**
   * 「合成一个多页 PDF」（#1370）：多图档 + 勾着 PDF + 这几张图都出自脚本的同一份 `PdfPages` 才提供；
   * 页序跟脚本走、界面上不能改；SVG 没有多页，所以只在 PDF 格式下出现。默认勾上，不勾 = 照旧每张图一个单页文件。
   */
  const scriptPdfPages = useScriptRunStore((s) => s.byScript);
  const mergePlan = useMemo(
    () =>
      batchMode && formats.includes("pdf")
        ? mergePdfPlan(
            canvasFigures.map((f) => f.figureId),
            runtimeAssets,
            (script) => {
              const run = scriptPdfPages[script];
              return run?.pdfPages ? { pages: run.pdfPages, runConfig: run.pdfPagesRunConfig ?? "" } : undefined;
            },
          )
        : null,
    [batchMode, formats, canvasFigures, runtimeAssets, scriptPdfPages],
  );
  const [mergePdfChoice, setMergePdfChoice] = useState(true);
  const mergeOn = mergePlan !== null && mergePdfChoice;
  const canStartBatch =
    batchMode && canvasFigures.length > 0 && (formats.length > 0 || withScript) && !busy && !locationUpdating && !redrawBusy &&
    newerObjects === 0;
  /**
   * 「每张图单独导出」的**冻结**：点「导出」之后分两步，且两步之间没有任何交错——
   * ① 先 await 拿齐每张图的 export route（只取后端的回答，不读文档、不生成请求输入；用户这几秒里改了什么，
   *    ② 都按改后的来）；
   * ② 再在**同一个同步块里**（中间没有任何 await / then / 定时器）对整批图连着调 `buildBatchInput`——
   *    同一个同步块里活 store 不可能被用户或后台（如 `useEngineSync` 校正图幅）改动，整批读的是同一个时刻的状态，
   *    等价于快照，不会混进两个文档版本。route 超时（1.5 s）按退路（无 route）构建，仍在那个同步块里。
   * 之后的发送只读冻结好的输入。表单在冻结段里整块禁用（`fieldset`）。
   */
  /**
   * 「每张图单独导出」也先把字体有问题的 PDF 原件换成脚本重画（与整版 / 单张同一个勾选项、同一套试画）：
   * 提交落进文档后再回到 `startBatch`，批里每张图读的是换过的面板。试过的不再试，所以只绕一圈。
   */
  const [rerunBatch, setRerunBatch] = useState(false);
  const redrawThenBatch = async (ids: string[]) => {
    const keys = pdfCandidates.filter((p) => ids.includes(p.id)).map(pdfAttemptKey);
    setPdfRedrawAttempted((prev) => new Set([...prev, ...keys]));
    setRedrawBusy(true);
    let outcomes: Awaited<ReturnType<typeof prepareScriptedPdfOriginalsForRedraw>> = {};
    try {
      outcomes = await prepareScriptedPdfOriginalsForRedraw(ids);
    } finally {
      setRedrawBusy(false);
    }
    setRedrawPdfKept(pdfCandidates.filter((p) => outcomes[p.id] === "kept").map(objectLabel));
    setRerunBatch(true);
  };
  useEffect(() => {
    if (!rerunBatch) return;
    setRerunBatch(false);
    startBatch();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rerunBatch]);
  const startBatch = () => {
    // 所有会发起导出的入口共用「位置写入在飞」这一个前置条件（canStart / 冲突按钮 / Esc / 批的逐张发送都读它）
    if (locationUpdating || redrawBusy) return;
    const runNeeds = autoRunNeeds().filter((n) => !autoRunAttempted.current.has(n.id));
    if (runNeeds.length > 0) {
      void (async () => {
        if (await runScriptsBeforeExport(runNeeds)) setRerunBatch(true);
      })();
      return;
    }
    const pendingPdf = redrawBitmaps ? pdfCandidates.filter((p) => !pdfRedrawAttempted.has(pdfAttemptKey(p))) : [];
    if (pendingPdf.length > 0) {
      void redrawThenBatch(pendingPdf.map((p) => p.id));
      return;
    }
    writeExportDefaults({ formats, dpi: String(ppi), withProof: withReport, strictInspection: strict });
    const figs = canvasFigures;
    // 合成多页 PDF：每张图的单页 PDF 不再单独出（并进那一个文件），其余格式照旧逐张导；只勾了 PDF 时批里只剩那一项
    const merge = mergeOn ? mergePlan : null;
    const otherFormats = merge ? formats.filter((f) => f !== "pdf") : [...formats];
    const perFigure = otherFormats.length > 0 || withScript ? figs : [];
    const jobIds = [...perFigure.map((f) => f.figureId), ...(merge ? [MERGED_PDF_ID] : [])];
    const jobNames = [...perFigure.map((f) => f.name), ...(merge ? [`${merge.name}.pdf`] : [])];
    if (!beginExportBatch(jobIds, jobNames)) return;
    const shared: BatchShared = {
      formats: otherFormats,
      ppi: String(ppi),
      transparent,
      strict,
      withReport,
      withScript,
      svgOutlineText,
      profileId,
      catalog,
    };
    void freezeBatch(jobIds, perFigure, shared, merge ? { plan: merge, figs } : null);
  };
  const freezeBatch = async (
    batchIds: string[],
    figs: readonly ExportableFigure[],
    shared: BatchShared,
    merge: { plan: { name: string; figureIds: string[] }; figs: readonly ExportableFigure[] } | null,
  ) => {
    const owner = captureDocumentPreviewOwner();
    const alive = () => {
      const b = useExportStore.getState().batch;
      if (!b || b.ids !== batchIds || b.done || b.phase !== "prepare") return false;
      if (!owner.still() || owner.pj !== currentProjectId()) {
        requestBatchCancel();
        return false;
      }
      return true;
    };
    const prepareCurrentSources = async () => {
      while (alive()) if (await prepareValidationSources()) return alive();
      return false;
    };
    if (!await prepareCurrentSources()) return;
    // 自动运行没跑通的图：只去掉它那几个格式，其余的图和格式照常
    const sharedFor = (f: ExportableFigure): BatchShared => ({ ...shared, formats: formatsWithoutBlocked(shared.formats, f.figureId) });
    // ① 只取 route
    const routes = new Map<string, { route: ExportRoute | null; key: string | null }>();
    for (const f of figs) {
      if (!alive()) return;
      // 精确事实也是准备阶段的一部分：不让点击快于只读查询时把隐藏素材误判为缺失。
      if (!f.panel?.chart && !f.panel?.figureSnapshot && !f.panel?.figureOrigin) {
        await useAssetStore.getState().ensureOriginalSource(f.figureId);
        if (!alive()) return;
      }
      const probe = buildBatchInput(f, sharedFor(f), null);
      let route: ExportRoute | null = null;
      if (probe.ok) {
        route = await Promise.race([
          fetchExportRoute(probe.input).catch(() => null),
          new Promise<null>((r) => setTimeout(() => r(null), 1500)),
        ]);
      }
      routes.set(f.figureId, { route, key: probe.ok ? routeKeyOf(probe.input) : null });
    }
    if (!await prepareCurrentSources()) return;
    const failure = (why: Extract<ReturnType<typeof buildBatchInput>, { ok: false }>["reason"]) =>
      why.kind === "unavailable"
        ? ex(`scopeUnavailable.${why.code}`)
        : why.kind === "filename"
          ? ex(`filenameError.${why.code}`)
          : formatMessage(engineErrorMsg(why.error as never));
    // ② 同一个同步块：下面到 `recordBatchFrozen` 之间没有 await
    const items = figs.map((f, pos) => {
      const got = routes.get(f.figureId);
      let res = buildBatchInput(f, sharedFor(f), got?.route ?? null);
      // route 回答的是取它那一刻的面板编辑；等待期间编辑变了（键对不上）就按退路再建一次，不拿旧答案配新内容
      if (res.ok && got?.route && routeKeyOf(res.input) !== got.key) res = buildBatchInput(f, sharedFor(f), null);
      if (res.ok) return { ok: true as const, pos, name: f.name, input: res.input };
      return { ok: false as const, name: f.name, reason: failure(res.reason) };
    });
    if (merge) {
      // 合成的那一项排在最后，与逐张项在同一个同步块里冻结（读的是同一个时刻的 store）
      const name = `${merge.plan.name}.pdf`;
      const res = buildMergedPdfInput(merge.figs, merge.plan, shared);
      items.push(
        res.ok
          ? { ok: true as const, pos: items.length, name, input: res.input }
          : { ok: false as const, name, reason: failure(res.reason) },
      );
    }
    // 冻结时的导出目录跟着每张一起记下：撞名确认之后目录变了，确认就不再成立（QA-WIN-18）
    const dirAtFreeze = useProjectStore.getState().project?.export_dir ?? null;
    recordBatchFrozen(items.map((it) => (it.ok ? { ...it, input: { ...it.input, exportDir: dirAtFreeze } } : it)));
  };

  /* -------------------------------- 动作 --------------------------------- */
  // 「规范」下拉末尾的「选择期刊」：展开现成的期刊选择器，本窗口不关、已选设置不动
  const [journalPickOpen, setJournalPickOpen] = useState(false);
  const profileRowRef = useRef<HTMLDivElement>(null);
  const journalPickNext = useRef(false);
  const applyProfile = (id: string) => {
    // 规范绑定写在当前画布上；检查按的是别的画布时下拉是灰的，这里再挡一道
    if (!checkOnActive) return;
    if (id === PICK_JOURNAL) {
      // 浮层等下拉收起时再开（`onCloseAutoFocus`）
      journalPickNext.current = true;
      return;
    }
    // 从期刊换走 = 期刊绑定整套放下（`journalCarry`）：下面同一次 commit，撤销即回到期刊，不先问
    setProfileId(id);
    writeExportDefaults({ profileId: id });
    const entry = catalog.find((e) => e.id === id);
    if (!entry) return;
    // **跟随的表态跟着项目走，不跟着某一套规范走**
    commit(
      msg("history.setPublicationProfile", undefined, "workspace"),
      (d) => {
        d.profile = bindingFor(entry, {
          ...journalCarry(doc.profile, entry.id),
          follow: doc.profile?.follow,
        });
      },
    );
  };

  const syncProfile = () => {
    if (!checkOnActive) return;
    const entry = catalog.find((e) => e.id === (doc.profile?.id ?? profileId));
    if (!entry) return;
    commit(
      msg("history.syncPublicationProfile", undefined, "workspace"),
      (d) => {
        d.profile = bindingFor(entry, {
          ...journalCarry(doc.profile, entry.id),
          follow: doc.profile?.follow,
        });
      },
    );
  };

  /**
   * 这一张此刻的完整请求输入（含各自按原图口径做的检查与留档）。单张导出的 `start()` 与一批作业的
   * 「冻结」阶段读的是同一份——批的每张在点「导出」那一刻就冻结成这样一份，之后不再读活的表单。
   */
  const buildRequestInput = (overwrite: OverwritePolicy): ExportRequestInput => {
    const report = reportOn
      ? buildProofPayload(
          exportDoc,
          assets,
          [
            // 报告里的条目集合与界面上的摘要裁同一刀（按原图 = 只有那张图的）
            ...(uncheckedOffCanvas
              ? []
              : targetObjectId
              ? rawIssuesForObject(
                  original?.result?.raw ?? rawIssuesFor(checkCanvasId),
                  targetObjectId,
                )
              : (cropped?.result?.raw ?? rawIssuesFor(checkCanvasId))),
            ...exportContextRaw({ formats, dpi: Number(ppi) }, profile),
          ],
          {
            dpi: Number(ppi),
            formats,
            stem: filename,
            // 原图范围：报告的页面 = 这张图的图幅，不写画布页面与摆放（QA FLAG-B1）
            // 直接交那张图本身：它可能不在当前画布（`doc`）上
            original:
              targetObjectId && panel && originalWidthMm && originalHeightMm
                ? {
                    panel,
                    widthMm: originalWidthMm,
                    heightMm: originalHeightMm,
                  }
                : undefined,
          },
          profile,
          {
            forced: errors.length > 0,
            acknowledged: hasUnhandled
              ? [
                  ...new Set(
                    [...errors, ...notVerifiable].map((i) => i.ruleCode),
                  ),
                ]
              : [],
            // 「这一次没查成，仍然导出了」是**独立的一档**：
            // 只看 forced / acknowledged 的话，它与"干干净净跑过一遍"
            // 在报告里长得一模一样
            checkFailed: summary.failed || !summary.ready,
            acknowledgedCheckFailed:
              (summary.failed || !summary.ready) && hasUnhandled,
          },
        )
      : undefined;
    return inputOf({
      overwrite,
      report: report as Record<string, unknown> | undefined,
      formats: formatsWithoutBlocked(formats),
    });
  };

  /**
   * 导出前要替用户运行脚本的图：只看 SVG（后端 route 明说要同一次运行的快照，即 `svgNeedsRun`）。有可运行脚本、
   * 不带保存的快照 / 历史出处、本会话没跑过的。整版 / 单张读弹窗里的 route；「每张图单独导出」按每张图自己。
   * **EPS 不在此列**：它取的是编辑器里已有的活 Figure，前端看不出冷热；导出前多跑一次脚本反而让后端认不出
   * 这张图出自磁盘原文件（`eps_source_unverified`，#3087 合并组 export-eps-opacity 红）。冷的那种照旧由后端说
   * `eps_needs_live_figure`。没有脚本的图不在此列（运行脚本没用，后端照旧逐项说原因）。
   */
  const autoRunNeeds = (): Array<AutoRunTarget & { formats: string[] }> => {
    const byId = new Map<string, AutoRunTarget & { formats: string[] }>();
    const add = (id: string, owner: PanelObject | null, fmt: "svg") => {
      if (owner && (owner.figureOrigin !== undefined || figureSnapshotFor(owner) !== undefined)) return;
      const rt = id.startsWith("runtime:") ? runtimeAssets?.find((a) => a.id === id)?.script : undefined;
      const script = rt ?? assets[id]?.script;
      if (!script) return;
      const have = byId.get(id);
      if (have) {
        if (!have.formats.includes(fmt)) have.formats.push(fmt);
        return;
      }
      const runConfig = owner?.source?.runConfig;
      byId.set(id, { id, script, ...(runConfig ? { runConfig } : {}), formats: [fmt] });
    };
    const panelOf = (id: string): PanelObject | null =>
      (doc.objects.find((o): o is PanelObject => o.type === "panel" && o.fileId === id) ?? null);
    if (batchMode) {
      for (const f of canvasFigures) {
        if (formats.includes("svg")) add(f.figureId, f.panel ?? panelOf(f.figureId), "svg");
      }
    } else {
      if (formats.includes("svg")) for (const id of svgNeedsRun) add(id, panelOf(id), "svg");
    }
    return [...byId.values()].filter((t) => !ranThisSession(t));
  };
  /**
   * 运行这些图的脚本并记下结果。返回 false = 中途被打断（关了对话框 / 换了项目），调用方不再往下发。
   * 没跑通的图因之放弃的格式记进 `autoRunBlocked`，其余格式照常导出；对话框里说一句话。
   */
  const runScriptsBeforeExport = async (needs: Array<AutoRunTarget & { formats: string[] }>): Promise<boolean> => {
    const owner = captureDocumentPreviewOwner();
    const ctrl = new AbortController();
    autoRunAbort.current = ctrl;
    for (const n of needs) autoRunAttempted.current.add(n.id);
    setRunBusy(true);
    let outcome: Awaited<ReturnType<typeof runScriptsForExport>>;
    try {
      outcome = await runScriptsForExport(needs, { signal: ctrl.signal });
    } finally {
      setRunBusy(false);
      if (autoRunAbort.current === ctrl) autoRunAbort.current = null;
    }
    if (ctrl.signal.aborted || !owner.still() || owner.pj !== currentProjectId() || !currentSourceScope.current.open) return false;
    for (const t of outcome.failed) autoRunBlocked.current.set(t.id, needs.find((n) => n.id === t.id)?.formats ?? []);
    setAutoRunFailedFiles([...autoRunBlocked.current.keys()]);
    return true;
  };
  const sourceAttempt = useRef(0);
  const sourceScope = useMemo(() => ({
    open, documentId, doc, canvases, scope, figureId, panel, filename, formats, ppi,
    transparent, strict, withReport, checkProfileId, framePad,
  }), [
    open, documentId, doc, canvases, scope, figureId, panel, filename, formats, ppi,
    transparent, strict, withReport, checkProfileId, framePad,
  ]);
  const currentSourceScope = useRef(sourceScope);
  currentSourceScope.current = sourceScope;
  const latestStart = useRef<(overwrite: OverwritePolicy, sourcesPrepared: boolean) => Promise<void>>(async () => {});
  const epsGate = useEpsOpacityGate(setFormats);
  const start = useCallback(
    async (overwrite: OverwritePolicy, sourcesPrepared = false) => {
      /*
       * **阻断闸放在这一个咽喉上，不挂在按钮上。**
       *
       * 「覆盖 / 另存一份 / 重试」都直接调 `start()`，它们没有经过主按钮的
       * `disabled`——于是一次已确认的导出撞名之后，点「覆盖」会把同一批阻断项
       * **不经确认**再导一次，而且 `acknowledged` 是空的（确认刚被清掉）、
       * 报告也不再被强制生成（PR #214 第四轮评审）。
       *
       * 逐颗按钮加 `disabled` 是治标：下一颗新按钮照样会漏。闸在这里，
       * 任何调用点都绕不过去。
       */
      // 条件要与主按钮的 `disabled` **逐条相同**：少一条就等于那颗按钮上的
      // 判断没有被这个咽喉接管，而「覆盖 / 另存 / 重试」走的正是这里
      // 闸与主按钮读**同一个** `canStart`
      if (!canStart) return;
      if (!sourcesPrepared) {
        const attempt = ++sourceAttempt.current;
        const sourcesBefore = useAssetStore.getState();
        if (!await prepareValidationSources()) return;
        flushSync(() => {
          const sourcesNow = useAssetStore.getState();
          if (sourcesNow.originalSources !== sourcesBefore.originalSources
            || sourcesNow.figureSnapshots !== sourcesBefore.figureSnapshots
            || useValidationStore.getState().queued) runValidation();
        });
        if (attempt !== sourceAttempt.current || sourceScope !== currentSourceScope.current) return;
        await latestStart.current(overwrite, true);
        return;
      }
      // 有脚本的整张位图：先转成脚本重画（会改文档，是可撤销的提交），转成了就等文档落进表单再走同一个入口重来——
      // 检查、proof report、请求读的都是渲染时的 `doc`，同一个事件处理里接着发还是旧文档（与 `rerunAtPpi` 同一手法）
      const pendingPdfRedraw = pdfCandidates.filter((p) => !pdfRedrawAttempted.has(pdfAttemptKey(p)));
      // SVG / EPS 要本会话运行过的脚本：替用户跑一次（成功与否都再回到这个入口——route、可用性按跑完后的状态重取，失败的格式届时已被去掉）
      const runNeeds = autoRunNeeds().filter((n) => !autoRunAttempted.current.has(n.id));
      if (runNeeds.length > 0) {
        if (!(await runScriptsBeforeExport(runNeeds))) return;
        setRerunAfterRedraw(overwrite);
        return;
      }
      if (redrawBitmaps && (pendingRedraw.length > 0 || pendingPdfRedraw.length > 0)) {
        const ids = pendingRedraw.map((p) => p.id);
        const pdfIds = pendingPdfRedraw.map((p) => p.id);
        // 试画 / 等字体事实可能要好几秒：期间关了对话框、换了项目或改了表单，这次就不再往下发——
        // 否则会拿旧的 input 发到此刻的项目里（`startExport` 在发的那一刻才取 `currentProjectId()`）
        const owner = captureDocumentPreviewOwner();
        setRedrawAttempted((prev) => new Set([...prev, ...ids]));
        setPdfRedrawAttempted((prev) => new Set([...prev, ...pendingPdfRedraw.map(pdfAttemptKey)]));
        setRedrawBusy(true);
        let outcomes: Awaited<ReturnType<typeof prepareScriptedBitmapsForRedraw>> = {};
        let pdfOutcomes: Awaited<ReturnType<typeof prepareScriptedPdfOriginalsForRedraw>> = {};
        try {
          if (ids.length > 0) outcomes = await prepareScriptedBitmapsForRedraw(ids);
          if (pdfIds.length > 0) pdfOutcomes = await prepareScriptedPdfOriginalsForRedraw(pdfIds);
        } finally {
          setRedrawBusy(false);
        }
        setRedrawKept(pendingRedraw.filter((p) => (outcomes[p.id] ?? "kept") === "kept").map(objectLabel));
        setRedrawPdfKept(pendingPdfRedraw.filter((p) => pdfOutcomes[p.id] === "kept").map(objectLabel));
        if (
          ids.some((id) => outcomes[id] === "vector" || outcomes[id] === "adopted") ||
          pdfIds.some((id) => pdfOutcomes[id] === "redrawn")
        ) {
          setRerunAfterRedraw(overwrite);
          return;
        }
        // 一张也没换成：接着发——前提是等的时候没关对话框、没换项目 / 文档。
        // 不比表单整体（`sourceScope`）：等待期间预检 / 素材状态本来就会刷新，比它会把正常导出静默吞掉（posix-e2e 实测）
        if (!owner.still() || owner.pj !== currentProjectId() || !currentSourceScope.current.open) return;
      }
      // 这一回在对话框里起的作业：它跑完就该给完成态脚部（不论 job_id 是否与上一回重号）
      setSettledJobId(null);
      setRevealError(null);
      dropFinishedBatch();
      writeExportDefaults({
        formats,
        dpi: String(ppi),
        withProof: withReport,
        strictInspection: strict,
      });
      const input = buildRequestInput(overwrite);
      // 只勾了没跑通的格式：没有可导的东西，失败的那句话已经在对话框里
      if (input.formats.length === 0 && !input.includeScript) return;
      // EPS 画不出标注里的半透明：先问用户（逻辑在 EpsOpacityPrompt，命中就不在这里发）
      if (epsGate.intercept(input, runExport)) return;
      await runExport(input);
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [
      doc,
      assets,
      formats,
      ppi,
      profile,
      checkProfileId,
      filename,
      errors,
      notVerifiable,
      hasUnhandled,
      reportOn,
      withReport,
      withScript,
      script.ok,
      script.suffix,
      scope,
      transparent,
      svgOutlineText,
      strict,
      figureId,
      panel,
      availability.spec,
      canStart,
      targetObjectId,
      uncheckedOffCanvas,
      checkCanvasId,
      original,
      originalWidthMm,
      originalHeightMm,
      redrawBitmaps,
      scriptedBitmaps,
      pdfCandidates,
      redrawAttempted,
      pdfRedrawAttempted,
      sourceScope,
    ],
  );
  latestStart.current = start;

  useEffect(() => {
    if (rerunAfterRedraw === null) return;
    const overwrite = rerunAfterRedraw;
    setRerunAfterRedraw(null);
    void start(overwrite);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rerunAfterRedraw]);
  // 每次打开对话框重新来过：上一次没转成的原因（环境、样式）可能已经解决
  useEffect(() => {
    if (!open) {
      autoRunAbort.current?.abort();
      return;
    }
    autoRunAttempted.current = new Set();
    autoRunBlocked.current = new Map();
    setAutoRunFailedFiles([]);
    setRedrawAttempted(new Set());
    setPdfRedrawAttempted(new Set());
    setRedrawKept([]);
    setRedrawPdfKept([]);
  }, [open]);

  /**
   * 导出结果说用了 Type 3 字体（`type3_fonts` 留意，T-004）时的「用脚本重画并重新导出」（T-005 补充）：
   * 导出前默认重画（ADR 0139 修订 2026-12-08，上面的 `pdfProblemPanels`）之后，这里只剩用户取消了勾选、
   * 照原文件导出的那些——一次可撤销的提交换成脚本重画（`redrawPdfOriginalsWithScript`），再走同一个入口重新导出。
   */
  const resultHasType3 = !!job?.outputs?.some((o) =>
    knownAdvisories(o.manifest).some((a) => a.code === "type3_fonts"),
  );
  const pdfRedrawable = resultHasType3 && !batchMode ? pdfProblemPanels.map((p) => p.id) : [];
  const redrawFontsAndExport =
    pdfRedrawable.length > 0 && !busy && !redrawBusy
      ? () => {
          if (redrawPdfOriginalsWithScript(pdfRedrawable).length > 0) setRerunAfterRedraw("ask");
        }
      : undefined;

  /** 主按钮 / 再次导出 / 重试的同一个入口：一批或单张 */
  const startExport = () => {
    // 用户这一下点击 = 新的一回：上一回没跑通的脚本重新试一次
    autoRunAttempted.current = new Set();
    autoRunBlocked.current = new Map();
    setAutoRunFailedFiles([]);
    if (batchMode) startBatch();
    else void start("ask");
  };

  /**
   * 位图太大之后的「改用 N dpi 导出」：先把分辨率设成 N，等它落进表单再走同一个入口重新导出
   * （`start()` 读的是渲染时的 `ppi`，同一个事件处理里直接调会还是旧值）。
   */
  const [rerunAtPpi, setRerunAtPpi] = useState<string | null>(null);
  const lowerDpiAndExport = (dpi: number) => {
    setPpi(String(dpi));
    setRerunAtPpi(String(dpi));
  };
  useEffect(() => {
    if (rerunAtPpi === null || String(ppi) !== rerunAtPpi) return;
    setRerunAtPpi(null);
    startExport();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rerunAtPpi, ppi]);

  /** 起作业本身失败的原因（store 里的 `startError`） */
  const sendFailureReason = (): string => {
    const st = useExportStore.getState().startError;
    if (!st) return "";
    return st.code === "bad_filename" ? ex(`filenameError.${st.message}`) : formatMessage(st.message);
  };

  /* ------------------------ 一批作业的驱动（先冻结、再依次发） ------------------------ */
  const launched = useRef<{ ids: string[] | null; index: number; prior?: unknown }>({ ids: null, index: -1 });
  const lastRecorded = useRef<unknown>(null);
  // 发（send）：只按冻结的输入依次发
  useEffect(() => {
    if (!batch || batch.done || batch.cancelRequested || batch.phase !== "send" || running || locationUpdating) return;
    if (launched.current.ids === batch.ids && launched.current.index === batch.index) return; // 已发出：等终局或撞名决定
    const cur = batch.prepared[batch.index];
    if (!cur) return;
    // 发之前 store 里留着的是**上一回**的终局：收尾 effect 在同一次提交里读到的还是它，
    // 不记下来就会把它当成这一张的结果记进汇总（QA-WIN-24：回执混入上次文件、这一张被顶掉）
    launched.current = { ids: batch.ids, index: batch.index, prior: storeJob };
    setSettledJobId(null);
    setRevealError(null);
    void runExport(cur.input);
    // 同步路径上就没起来（请求成形被拒）：不会有终局，直接记失败
    if (!useExportStore.getState().running) recordBatchStartFailure(sendFailureReason());
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [batch, running, locationUpdating]);
  // 收尾：这一张落了终局（撞名除外——停在冲突条上等用户选覆盖 / 另存，再发出的是新作业）
  useEffect(() => {
    if (!batch || batch.done || batch.phase !== "send" || running) return;
    // 上面的发送 effect 可在本次 commit 内同步启动下一张；这里的闭包仍是发送前的回执。
    // 只结算当前 store 的同批次 / 同一响应，不拿前一作业推进新的一张。
    const current = useExportStore.getState();
    if (current.batch !== batch || current.running || current.job !== storeJob || current.startError !== startError) return;
    if (launched.current.ids !== batch.ids || launched.current.index !== batch.index) return;
    // 起作业本身失败了（先校验被拒 / 网络断）：不会有终局，记一笔失败，继续下一张
    if (!storeJob) {
      if (startError) recordBatchStartFailure(sendFailureReason());
      return;
    }
    // 认快照对象而不是 job_id：同一个终局只记一次，不依赖 id 在两张之间一定不同
    if (storeJob === launched.current.prior) return; // 发出这一张之前就在 store 里的旧终局
    if (storeJob.status === "conflict" || storeJob === lastRecorded.current) return;
    lastRecorded.current = storeJob;
    recordBatchJob(storeJob);
  }, [batch, running, storeJob, startError]);
  /** 单张撞名确认挂着，而表单里的输出目标已不是触发撞名的那一个 */
  const conflictTargetChanged = (): boolean => {
    if (storeJob?.status !== "conflict") return false;
    if (batch) {
      // 批：每张的输入在点「导出」那一刻就冻结了，表单里的名字 / 格式不再算数；
      // 唯一还会在确认之后变的目标是导出目录（项目设置，不在载荷里）
      const cur = batch.done || batch.phase !== "send" ? null : batch.prepared[batch.index];
      return !!cur && (cur.input.exportDir ?? null) !== exportDirNow;
    }
    const last = useExportStore.getState().lastInput;
    return !!last && exportTargetKey(last) !== exportTargetKey(inputOf());
  };
  // 目标一变就收回撞名确认（回到未确认态，需重新「开始导出」重新检测），确认框与实际覆盖对象才不会分叉
  const targetKeyNow = exportTargetKey(inputOf());
  useEffect(() => {
    if (conflictTargetChanged()) resetExportState();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [targetKeyNow]);
  /** 撞名后的「覆盖 / 另存一份」：一批里重发的是这一张**冻结的**输入，不读活的表单 */
  const restart = (overwrite: OverwritePolicy) => {
    // 位置写入在飞时覆盖 / 另存一份也不许发：会按旧目录写（批的分支直接 runExport，不经 canStart）
    if (locationUpdating) return;
    // 确认问的是触发撞名那一次的输出目标（单张：文件名 / 格式 / 范围 / 目录；批：目录）；已改（QA-WIN-18）就作废确认，绝不按新目标覆盖
    if (conflictTargetChanged()) {
      resetExportState();
      return;
    }
    if (batch && !batch.done && batch.phase === "send") {
      const cur = batch.prepared[batch.index];
      if (!cur) return;
      setSettledJobId(null);
      setRevealError(null);
      void runExport({ ...cur.input, overwrite });
      return;
    }
    void start(overwrite);
  };

  /* ------------------------------ 让开与回来 ------------------------------ */
  /** 关掉对话框去别处（定位 / 问题面板），但把填过的东西留下 */
  const park = () => {
    parked.current = {
      documentId,
      scope,
      formats,
      ppi: String(ppi),
      filename,
      filenameTouched,
      withReport,
      withScript,
      transparentFor,
      strict,
    };
    setOpen(false);
  };

  /** 点芯片 / 「在问题面板中查看」要带过去的目标：摘要是按它算的，面板就得看同一份（Codex #1106 P2） */
  const problemsTarget = { canvasId: checkCanvasId, figureId: targetObjectId ?? null };
  /**
   * 这次导的那张在候选清单里的那一条（名字 = 面板名 / 文件名主干；缩略图的种类与换代）。
   * 素材 / runtime 清单里还没上画布的图也在清单里（`panel === null`）——「选中了对象」
   * 的判据是 `figureId`，不是「文档里有没有它的面板」。
   */
  const figure = figureId
    ? (panel ? figureOfPanel(panel) : (figures.find((f) => f.figureId === figureId) ?? null))
    : null;
  const figureName = figure?.name;

  /** 切换输出范围：用户没碰过文件名的话，默认名跟着换 */
  const changeScope = (next: ExportScope) => {
    setScope(next);
    setPreviewId(null);
    if (!filenameTouched) {
      setFilename(
        next === "original" && figureName
          ? figureName
          : defaultExportName(next, panel, doc),
      );
    }
  };

  /**
   * 在清单里点一张图：意思就是「按它的原图尺寸导」——范围切到原图，不让用户再去
   * 点一次；默认文件名跟着这张图走（用户改过的不动）。
   */
  const pickFigure = (id: string) => {
    setPickedFigureId(id);
    setPreviewId(id);
    setScope("original");
    const f = figures.find((x) => x.figureId === id);
    if (!filenameTouched && f) setFilename(f.name);
  };

  /**
   * 「原图尺寸」这个范围能不能选：项目里**有图可挑**就能选（审计 B20）。
   * 选了之后没有当前图 → 清单展开让用户点一张，主按钮灰着；清单为空才禁用按钮。
   * 「当前这张图此刻导不导得出」是另一个问题（`availability`），它只在原图范围下
   * 说话——画布范围下同时出现「当前画布」与「还没定要导哪一张」是两个状态互相矛盾。
   */
  // 多图排版里「每张图单独导出」只导画布上的图：画布上一张都没有就没得选
  const originalSelectable = single ? figures.length > 0 : canvasFigures.length > 0;

  /**
   * 左栏预览此刻显示什么。单图 = 要导的那张；多图 = 用户点的那一项，没点过就跟着导出内容走
   * （整版 → 页面，每张图单独导出 → 选中的那张）。点缩略图**只换预览**；只有「每张图单独导出」下
   * 点图才同时改要导的那张（后端一次作业只导一张原图，见 `pickFigure`）。
   */
  const shownId: string | null = single
    ? figureId
    : (previewId ?? (scope === "canvas" ? "page" : (figureId ?? "page")));
  const showPreview = (id: string) => {
    if (id !== "page" && scope === "original") pickFigure(id);
    else setPreviewId(id);
  };
  /** 缩略图上打红点的对象：当前画布上有「要改」级问题所指的对象。留意 / 建议 / 无法核验不打点——几乎每张图都有留意项，点全亮就分不出哪张该处理 */
  const flaggedObjectIds = useMemo(() => {
    const ids = new Set<string>();
    for (const i of validationIssues) {
      if (i.severity !== "error") continue;
      if (i.objectRef.objectId) ids.add(i.objectRef.objectId);
    }
    return ids;
  }, [validationIssues]);
  const pageFlagged = flaggedObjectIds.size > 0 || errors.length > 0;

  /**
   * 导出终局报一次状态。**只在终局报一次**（作业 + 终态为键，重复快照不再报），不在每次进度推送上报。
   * 对话框开着（没被设置 / 样式压住）时结果就在眼前的结果块里，不再弹第二份；关着的时候才走通知轨——
   * 失败 / 部分完成 / 等你决定 / 作业丢失带「查看」，点了重开对话框看结果，不自己消失（导出关窗不取消作业，
   * 否则用户以为已经导出了）。
   */
  const announced = useRef<string | null>(null);
  /** 挂载时 store 里就留着的上一回作业：它不是「刚导完」，不触发自动收起 */
  const jobAtMount = useRef(useExportStore.getState().job?.job_id ?? null);
  const resultVisible = open && !covered;
  useEffect(() => {
    if (!job) return;
    if (busy) {
      useUiStore.getState().clearStatusOwnedBy(EXPORT_STATUS_OWNER);
      return;
    }
    const key = `${job.job_id}:${job.status}`;
    if (announced.current === key) return;
    announced.current = key;
    // 对话框开着：结果块就在眼前，不弹第二份——例外是**全部成功**：那一块不插进对话框（不位移），改由浮在
    // 对话框上面的胶囊说一声（见 `exportResultClean`）
    const clean = exportResultClean(job, editedDuringExport);
    // 桌面版全部成功：对话框自己收起（浏览器版产物要靠结果块里的打开 / 下载链接取，不收，见 `exportResultClean`），画布底部一条回执说「已导出 N 个文件」。
    // 有修改没写进 .py 的不收（那句话要留给结果块 / 胶囊，ADR 0171）
    const skippedInScript = job.outputs.reduce((n, o) => n + (o.script_report?.skipped.length ?? 0), 0);
    const collapse =
      clean && !!job.export_dir && skippedInScript === 0 && job.job_id !== jobAtMount.current;
    if (resultVisible && !clean && !collapse) return;
    const ui = useUiStore.getState();
    const view = {
      label: msg("export.viewResult", undefined, "dialogs"),
      run: () => {
        useUiStore.getState().clearStatusOwnedBy(EXPORT_STATUS_OWNER);
        useUiStore.getState().setExportOpen(true);
      },
    };
    const owner = { owner: EXPORT_STATUS_OWNER, action: view };
    const done = job.outputs.filter((o) => o.status === "done" && o.name);
    if (collapse && done.length) {
      // 「查看文件」：在文件夹中显示第一件
      const dir = job.export_dir!; // collapse 已保证有目录
      const first = done[0]!.name!;
      const viewFiles = {
        label: msg("export.viewFiles", undefined, "dialogs"),
        run: () => {
          void revealExportedFile(dir, first).then((ok) => {
            if (!ok)
              useUiStore.getState().setStatus(
                literal(ex("revealFailed", { path: `${dir}/${first}` })),
                "error",
              );
          });
        },
      };
      ui.setStatus(msg("export.exportedCount", { count: done.length }, "dialogs"), "done", {
        // 第二行：文件落在哪个文件夹（与「位置」行、结果块同一种缩写，中间省略）
        subline: msg("export.savedTo", undefined, "dialogs"),
        sublinePath: exportLocationDisplay(dir, useProjectStore.getState().project),
        owner: EXPORT_STATUS_OWNER,
        action: viewFiles,
        secondaryAction: { label: msg("export.exportAgain", undefined, "dialogs"), run: view.run },
        dismissMs: EXPORT_DONE_DISMISS_MS,
      });
      // 重新打开时结果块照常摆出（上一次的详情仍可查），不再按「干净」藏起来
      setAutoClosedJobId(job.job_id);
      if (resultVisible) useUiStore.getState().setExportOpen(false);
    } else if (job.status === "done" && done.length) {
      // 带「在文件夹中显示」（能显示时）：用 job 里的目录与第一件文件，不依赖渲染期闭包
      const dir = job.export_dir;
      const first = done[0]!.name!;
      const reveal =
        dir && canRevealInFileManager()
          ? {
              label: msg("export.showInFolder", undefined, "dialogs"),
              run: () => {
                void revealExportedFile(dir, first).then((ok) => {
                  if (!ok)
                    useUiStore.getState().setStatus(
                      literal(ex("revealFailed", { path: `${dir}/${first}` })),
                      "error",
                    );
                });
              },
            }
          : undefined;
      // 有修改没写进脚本：胶囊就说这一句（ADR 0171），不为它开结果块
      const skipped = done.reduce((n, o) => n + (o.script_report?.skipped.length ?? 0), 0);
      ui.setStatus(
        skipped > 0
          ? msg("export.resultScriptSkipped", { count: skipped }, "dialogs")
          : msg("export.exported", { files: done.map((o) => o.name).join("、") }, "dialogs"),
        "done",
        { owner: EXPORT_STATUS_OWNER, action: reveal, dismissMs: reveal ? EXPORT_DONE_DISMISS_MS : undefined },
      );
    } else if (job.status === "cancelled") {
      ui.setStatus(msg("export.cancelled", undefined, "dialogs"), "info", { owner: EXPORT_STATUS_OWNER });
    } else if (job.status === "failed") {
      ui.setStatus(msg("export.toast.failed", undefined, "dialogs"), "error", owner);
    } else if (job.status === "partial") {
      ui.setStatus(msg("export.toast.partial", undefined, "dialogs"), "error", owner);
    } else if (job.status === "conflict") {
      ui.setStatus(msg("export.toast.conflict", undefined, "dialogs"), "info", owner);
    } else if (job.status === "unknown") {
      ui.setStatus(msg("export.toast.unknown", undefined, "dialogs"), "error", owner);
    }
  }, [job, busy, resultVisible, editedDuringExport]);

  // 重新打开对话框 = 用户已经看到结果：撤掉关窗期间挂着的那条
  useEffect(() => {
    if (resultVisible) useUiStore.getState().clearStatusOwnedBy(EXPORT_STATUS_OWNER);
  }, [resultVisible]);

  const conflicts = job?.status === "conflict" ? job.conflicts : [];
  /**
   * 导完了（至少一件真的写出来了）：脚部换成「再次导出 · 在文件夹中显示 · 完成」。
   * 之前完成后脚部还挂着「开始导出」，用户再点一下就撞上自己刚写出的同名文件
   * （设计审计 §10.2 P0）——新的一次导出必须是显式的「再次导出」。
   */
  const doneOutputs = job ? job.outputs.filter((o) => o.status === "done" && o.name) : [];
  const finished =
    !!job &&
    !busy &&
    job.job_id !== settledJobId &&
    (job.status === "done" || job.status === "partial") &&
    doneOutputs.length > 0;
  const revealTarget =
    finished && job?.export_dir && canRevealInFileManager() ? doneOutputs[0] : null;
  const jobId = job?.job_id;
  /** 每次「在文件夹中显示」/ 换一次导出都换代：只有最近那一次的结果能改 revealError（Codex #821 P2） */
  const revealSeq = useRef(0);
  useEffect(() => {
    revealSeq.current += 1;
    setRevealError(null);
  }, [jobId]);
  /*
   * 完成态换脚部时「开始导出」那颗按钮被卸掉：焦点要是正停在它上面（键盘按 Enter 导出），
   * 就会摔到 body 上——键盘用户当场失去位置。接到唯一的主动作「完成」上。
   */
  const finishRef = useRef<HTMLButtonElement | null>(null);
  useEffect(() => {
    if (!finished) return;
    const active = document.activeElement;
    if (!active || active === document.body) finishRef.current?.focus();
  }, [finished]);
  const revealDone = () => {
    if (!revealTarget || !job?.export_dir) return;
    const dir = job.export_dir;
    const name = revealTarget.name!;
    const seq = ++revealSeq.current;
    void revealExportedFile(dir, name).then((ok) => {
      // 迟到的旧一次（又点了一次 / 已开始新导出）不许覆盖当前状态
      if (seq !== revealSeq.current) return;
      // reveal 失败绝不静默——把完整路径告诉用户
      setRevealError(ok ? null : ex("revealFailed", { path: `${dir}/${name}` }));
    });
  };

  /*
   * 进度 / 冲突 / 拒绝 / 结果：**不在可滚正文的末尾**，而在脚部正上方那块不滚的状态区
   * （`Dialog status`）。正文一长，末尾就在视口外——点了「开始导出」看不见进度，
   * 撞名时看不见那两条出路（设计审计 §10.2 P0）。各种回应一律是 `Notice`（一种说明条，不是七种方言）。
   */
  // 摆有具体原因的那一条（几张都没起来时优先说得出原因的）；全是空原因就摆最后一条
  const batchFailure = batch?.failedStarts.length
    ? (batch.failedStarts.find((f) => f.reason) ?? batch.failedStarts[batch.failedStarts.length - 1])
    : null;
  // 五路失败里此刻要摆的**一条**：最近才出现的那条（见 `useLatestFailure`）
  const failure = useLatestFailure({
    // 拒绝本来就是一句完整的人话（engineErrorMsg）：它自己就是标题
    "refusal": prepared.error
      ? { id: String(prepared.error.reason), title: formatMessage(engineErrorMsg(prepared.error)), text: "" }
      : null,
    // 一批里任何一张没起来（冻结不了 / 预检被拒 / 起作业失败）：照原样渲染 `[data-export-start-error]`，点名哪张 +
    // 那条原因；它同时保留在汇总结果里。`store.startError` 会被后面一张的 `runExport` 复位，所以读批里记下的这份
    "start-error": batchFailure
      ? {
          id: `batch:${batchFailure.name}:${batchFailure.reason}`,
          title: ex("outputFailed", {
            format: batchFailure.name,
            reason: batchFailure.reason || ex("operationFailed", { error: "" }),
          }),
          text: "",
        }
      : startError && !prepared.error
        ? startError.code === "bad_filename"
          ? { id: `bad_filename:${startError.message}`, title: ex(`filenameError.${startError.message}`), text: "" }
          : startFailureRaw(startError.code, startError.message)
        : null,
    "cancel-error": cancelError
      ? { id: JSON.stringify(cancelError), title: ex("cancelFailed"), text: formatMessage(cancelError) }
      : null,
    "poll-error": pollError
      ? { id: JSON.stringify(pollError), title: ex("statusFailed"), text: formatMessage(pollError) }
      : null,
    "reveal-error": revealError ? { id: revealError, title: revealError, text: "" } : null,
  });
  /** 「在文件夹中显示」失败的标题里是完整路径，要能在任意处折行 */
  const failureIsPath = failure?.kind === "reveal-error";
  // 干净地全部成功：结果块不插进对话框（不位移），胶囊在对话框上面说「已导出 …」
  const cleanDone =
    !!job && !busy && job.job_id !== autoClosedJobId && exportResultClean(job, editedDuringExport);
  // 预览台底栏的终稿就绪印记（不推挤，零位移）：不区分桌面 / 浏览器，只要本次全部写出且零警告 / 零核验失败 / 零中途编辑才亮出
  const signoffClean =
    finished &&
    job?.status === "done" &&
    !editedDuringExport &&
    doneOutputs.length === job.outputs.length &&
    (job.warnings?.length ?? 0) === 0 &&
    !doneOutputs.some((o) => svgTextOutlined(o, job)) &&
    !doneOutputs.some((o) => inspectionState(o.manifest).tone === "failed");
  const signoffFormats = signoffClean
    ? [...new Set(doneOutputs.map((o) => (o.format === "script" ? ".py" : o.format.toUpperCase())).filter(Boolean))].join(" · ")
    : null;
  const statusVisible =
    busy ||
    conflicts.length > 0 ||
    !!failure ||
    (!!job && job.status !== "conflict" && !cleanDone);
  const statusBlock = statusVisible ? (
    <div data-export-status className="flex flex-col gap-2 md:ml-auto md:w-[500px] md:max-w-full">
      {busy && <ProgressRow job={running ? storeJob : null} batch={batchActive ? batch : null} />}
      {!!conflicts.length && (
        // 撞名：一句话说清是哪几个文件；两条出路在脚部（另存一份 / 覆盖），不在这里另摆一排小按钮
        <Notice tone="warn" icon={FileExclamationPoint} data-export-conflict>
          {ex("conflict", { files: conflicts.join("、") })}
        </Notice>
      )}
      {/* 失败条同时**最多一条**：几路错误（拒绝 / 启动 / 取消 / 状态 / 在文件夹中显示）后来的替换前一条，不堆叠、不挤正文；
          一句话 + 一个动作，状态码 / 后端 detail 在「详情」里 */}
      {failure && (
        <Notice
          tone="danger"
          data-export-failure={failure.kind}
          {...{ [`data-export-${failure.kind}`]: "" }}
          title={failure.title}
          detailKey={`${failure.kind}\u0000${failure.id}`}
          detail={failure.detail}
          className={failureIsPath ? "break-all" : undefined}
          action={
            failure.kind === "poll-error" ? (
              <Button
                data-export-status-retry
                size="sm"
                disabled={refreshing}
                onClick={() => void refreshExportStatus()}
              >
                {ex("retryStatus")}
              </Button>
            ) : undefined
          }
        >
          {failure.inline}
        </Notice>
      )}
      {job && !busy && job.status !== "conflict" && !cleanDone && (
        <ResultBlock
          job={job}
          edited={editedDuringExport}
          onRetry={startExport}
          onReveal={revealTarget ? revealDone : undefined}
          currentPpi={Number(ppi)}
          onLowerDpi={lowerDpiAndExport}
          onRedrawFonts={redrawFontsAndExport}
        />
      )}
    </div>
  ) : null;

  /*
   * 页脚是一台四态的状态机（2026-10-07 设计审计 §10.2）：
   *   idle     [关闭] [开始导出]
   *   running  [关闭] [取消导出]（关闭不取消作业：作业活在 store 里）
   *   conflict [另存一份] [覆盖]（覆盖是破坏性的那一条：危险浅底胶囊；另存一份是安全答案，也是 Esc）
   *   done     [再次导出] …… [在文件夹中显示] [完成]
   */
  const close = () => setOpen(false);
  const footer = finished
    ? {
        // 完成态：再导一次是显式的次要动作（左），唯一的主动作是「完成」
        start: (
          <Button
            variant="ghost"
            size="lg"
            data-export-again
            disabled={batchMode ? !canStartBatch : !canStart}
            onClick={startExport}
          >
            {ex("exportAgain")}
          </Button>
        ),
        // 干净成功时结果块不在对话框里，「在文件夹中显示」就落在脚部（胶囊 6 秒后会走，这里一直在）
        secondary:
          cleanDone && revealTarget ? (
            <Button variant="secondary" size="lg" data-export-reveal onClick={revealDone}>
              {ex("showInFolder")}
            </Button>
          ) : undefined,
        primary: (
          <Button ref={finishRef} variant="primary" size="lg" data-export-finish onClick={close}>
            {ex("finish")}
          </Button>
        ),
      }
    : conflicts.length > 0
      ? {
          start: (
            <Button variant="ghost" size="lg" data-export-conflict-close onClick={close}>
              {translate("actions.cancel")}
            </Button>
          ),
          secondary: (
            <Button variant="secondary" size="lg" data-export-conflict-rename disabled={locationUpdating} onClick={() => restart("rename")}>
              {ex("conflictRename")}
            </Button>
          ),
          primary: (
            <Button
              variant="danger-tinted"
              size="lg"
              data-export-conflict-replace
              disabled={locationUpdating}
              onClick={() => restart("replace")}
            >
              {ex("conflictReplace")}
            </Button>
          ),
        }
      : {
          // 投稿核对（ADR 0216 §一）：坐在空着的左槽里，不撑大对话框；没授权照 PremiumLock 置灰，授权入口不出现时不画
          start: busy ? undefined : <SubmitCheckEntry onOpen={close} />,
          secondary: (
            <Button variant="secondary" size="lg" onClick={close}>
              {translate("actions.close")}
            </Button>
          ),
          primary: busy ? (
            <Button
              variant="secondary"
              size="lg"
              data-export-cancel
              disabled={!storeJob || cancelState !== "idle"}
              onClick={() => {
                requestBatchCancel();
                void cancelCurrentExport();
              }}
            >
              <X size={ICON_SIZE.sm} />
              {cancelState === "pending"
                ? ex("cancelPending")
                : cancelState === "requested"
                  ? ex("cancelRequested")
                  : ex("cancelExport")}
            </Button>
          ) : (
            <Button
              variant="primary"
              size="lg"
              data-export-start
              disabled={batchMode ? !canStartBatch : !canStart}
              loading={redrawBusy}
              loadingLabel={runBusy ? ex("runningScripts") : ex("redrawingBitmaps")}
              onClick={startExport}
            >
              {/* 先重画位图再导：这一段要跑脚本，按钮灰着却不说在干什么会像卡住了 */}
              <Download size={ICON_SIZE.sm} />
              {ex("start")}
            </Button>
          ),
        };

  // 导出尺寸与磁盘原件不一致的说明（原来在标题下那行里）：挪到预览上方尺寸旁的 ⓘ；差得多时 ⓘ 用提醒色
  const originAsset = scope === "original" && figureId ? assets[figureId] : undefined;
  const originNote = scope === "original" && availability.spec ? diskSizeNote(availability.spec, originAsset?.original_spec) : null;
  const originLoud =
    !!originNote && !!availability.spec && !!originAsset?.original_spec && diskSizeDiffSignificant(availability.spec, originAsset.original_spec);
  return (
    <Dialog
      open={open}
      onOpenChange={setOpen}
      // Esc 的安全答案：撞名时 = 另存一份（绝不是覆盖）；其余 = 关（关掉不取消作业）
      onEscape={conflicts.length > 0 ? () => restart("rename") : close}
      title={ex("title")}
      // 标题下不再有「Figure 1 · 150 × 100 mm」那行（2026-12-17 维护者）：切「每张图单独导出」时它会消失，整页跟着抽动；
      // 要导的是什么由左栏选中的缩略卡和预览说，尺寸在预览上方那一行
      // 左栏预览 + 右栏表单两列；比 `xl` 再宽一点，右栏的标签 + 下拉才排得下
      width="min(1040px, calc(100vw - 32px))"
      // 固定高度（用户实测：点缩略图 / 切预览模式 / 展开「高级」卡片高度都在跳）：高度只由视口决定，
      // 左栏预览在剩余空间里等比缩放，右栏在自己里面滚；窄屏（单栏）由正文区整体滚
      height={EXPORT_DIALOG_HEIGHT}
      covered={covered}
      anchor="export"
      status={statusBlock}
      footer={footer}
    >
      {/* 三组（2026-10-07 设计审计 §10.2）：输出（范围 · 文件名 · 位置）/ 格式（格式 · 分辨率 · 透明背景）/
          检查（规范 · 摘要 + 阻断项 + 一句提示 · 严格核验 · 报告）。「高级选项」拆散进各自所属的组——
          折起来的开关没人看得见，而它们决定的是交出去的文件 */}
      <div
        data-export-layout
        className="grid grid-cols-1 gap-6 md:h-full md:grid-cols-[minmax(0,1fr)_minmax(0,500px)] md:grid-rows-[minmax(0,1fr)]"
      >
      <ExportPreviewPane
        single={single}
        fallbackPage={singleFallback || annotatedDoc !== null}
        fallbackCrop={fallbackCrop}
        doc={doc}
        figures={single ? figures : canvasFigures}
        figureId={figureId}
        shownId={shownId}
        spec={availability.spec}
        transparent={transparent && transparentApplies}
        flaggedObjectIds={flaggedObjectIds}
        pageFlagged={pageFlagged}
        signoffFormats={signoffFormats}
        previewMode={previewMode}
        onPreviewModeChange={setPreviewMode}
        slotStep={slotStep}
        onCycleSlot={() => setSlotStep((s) => s + 1)}
        profile={profile}
        specName={checkSpecName}
        onShow={showPreview}
        originNote={originNote}
        originLoud={originLoud}
      />
      {/* 点「导出」之后的冻结阶段（逐张摆好、生成请求输入）里表单整块禁用：这几百毫秒里改动不会只落进一部分图 */}
      {/* 渐隐遮罩挂在滚动区外面这层不滚动的包裹上，不挂在滚动元素自己身上（2026-12-17 维护者：勾格式复选框后上下渐隐失效）：
          WebKit 把可滚动元素的内容放在单独的合成层里，元素自己的 mask 在局部重绘（勾选动画）后可能不再套到那层上；
          套在祖先上，遮罩作用于整块合成结果。尺寸与滚动区完全一致，渐隐位置不变 */}
      <div data-export-settings-fade className="min-w-0 md:h-full md:min-h-0" style={scrollFadeStyle(settingsFade, "y")}>
      <fieldset
        ref={settingsRef}
        disabled={batchActive && batch?.phase === "prepare"}
        data-export-settings
        className="m-0 flex min-w-0 flex-col gap-5 border-0 p-0 md:h-full md:min-h-0 md:overflow-y-auto md:pb-4 md:pr-1 md:[scrollbar-gutter:stable]"
      >
        <FormSection title={ex("groupOutput")} data-export-group="output">
          <FieldGroup plain>
            {/* 0. 范围 —— 一组互斥取值 → `Segmented`（宪法第五节；2026-09-14 审计 B1 / S3）。
                `data-onboarding-anchor`：新手教程的 coachmark 挂在这一组上（Step 5 / 8） */}
            <section aria-label={ex("scopeLabel")} className="flex flex-col gap-2 empty:hidden">
              {/* 单图编辑没有「输出范围」：固定按原图尺寸导。多图排版才有「导出内容」 */}
              {!single && (
                <FormRow label={ex("contentLabel")}>
                  <Segmented<ExportScope>
                    value={scope}
                    onChange={changeScope}
                    ariaLabel={ex("contentLabel")}
                    data-onboarding-anchor="export-scope"
                    className="w-auto shrink-0"
                    items={[
                      { value: "canvas", label: ex("contentWhole") },
                      {
                        value: "original",
                        label: ex("contentEach"),
                        disabled: !originalSelectable,
                        title: originalSelectable ? undefined : ex("scopeUnavailable.no_figures"),
                      },
                    ]}
                  />
                </FormRow>
              )}
              {figureChecking && (
                <FormRow>
                  <p data-export-figure-checking className="type-caption">
                    {ex("checkingFigure")}
                  </p>
                </FormRow>
              )}
              {runtimeRefused && !canvasAccepted && (
                <FormRow>
                  <div data-export-runtime-refused className="flex flex-col items-start gap-1.5">
                    <p className="type-caption">{ex("needsRerun")}</p>
                    <Button
                      variant="ghost"
                      size="sm"
                      data-export-accept-canvas
                      onClick={() => setCanvasAccepted(true)}
                    >
                      {ex("exportAsCanvas")}
                    </Button>
                  </div>
                </FormRow>
              )}
              {!(runtimeRefused && !canvasAccepted) && (
              <ScopeNote
                  scope={scope}
                  // 每张图单独导出不用先选一张：「尚未选择要导出的图」那句指引在这一档不成立
                  available={availability.ok || (batchMode && availability.reason === "no_figure")}
                  reason={availability.reason}
                  originalSelectable={originalSelectable}
                  fallback={availability.spec?.fallback ?? false}
                />
              )}
            </section>

            {batchMode ? (
              <FormRow label={ex("filenameLabel")}>
                <span data-export-batch-names className="type-meta">
                  {ex("batchNames")}
                </span>
              </FormRow>
            ) : (
            // 文件名：默认名跟着导出对象走；校验在**输入的那一刻**就地给出
            <section className="flex flex-col gap-1.5">
              <FormRow label={<label htmlFor="export-filename">{ex("filenameLabel")}</label>}>
                <TextInput
                  id="export-filename"
                  data-export-filename
                  value={filename}
                  onChange={(e) => {
                    setFilenameTouched(true);
                    setFilename(e.target.value);
                  }}
                  placeholder={ex("filenamePlaceholder")}
                  aria-invalid={filenameIssue ? true : undefined}
                  aria-describedby={filenameIssue ? "export-filename-error" : undefined}
                  className="w-full"
                />
              </FormRow>
              {filenameIssue && (
                <FormRow>
                  <p id="export-filename-error" className="text-sm text-danger-content">
                    {ex(`filenameError.${filenameIssue}`)}
                  </p>
                </FormRow>
              )}
            </section>
            )}
            {/* 两种导出方式都要说清按钮为什么灰（「每张图单独导出」也会被它拦下） */}
            {newerObjects > 0 && (
              <FormRow>
                <p data-export-newer-objects className="text-sm text-danger-content">
                  {ex("newerObjects", { count: newerObjects })}
                </p>
              </FormRow>
            )}

            {/* 2. 位置 —— 导出之前就看得见文件会落到哪（审计 §10.2 P0）；「更改…」直接弹选择文件夹 */}
            <ExportLocationRow disabled={busy} />
          </FieldGroup>
        </FormSection>

        <FormSection title={ex("groupFormat")} data-export-group="format">
          <FieldGroup>
            {/* 格式 —— 复选框均分一行（balanced），前五颗顺序与 `FORMATS` 同源；PY 是修改后的脚本（ADR 0171） */}
            <section className="flex flex-col gap-1.5">
              <fieldset aria-label={ex("formatLabel")} className="m-0 min-w-0 border-0 p-0">
                <FormRow label={ex("formatLabel")}>
                  <div className="grid flex-1 grid-cols-6 items-center gap-2" data-export-formats>
                    <FormatCheck
                      checked={formats.includes("pdf")}
                      onChange={() => toggleFormat("pdf")}
                      format="pdf"
                      hint={withJournalNote("pdf", ex("pdfHint"))}
                      flagged={unlisted("pdf")}
                    />
                    <FormatCheck
                      checked={formats.includes("png")}
                      onChange={() => toggleFormat("png")}
                      format="png"
                      hint={withJournalNote("png", ex("pngHint"))}
                      flagged={unlisted("png")}
                    />
                    {/* EPS只读后端offer；画布始终不可用，旧无offer按脚本退路。 */}
                    <FormatCheck
                      checked={formats.includes("eps") && eps.ok}
                      onChange={() => toggleFormat("eps")}
                      format="eps"
                      hint={eps.ok ? withJournalNote("eps", ex("epsHint")) : ex(`epsUnavailable.${eps.reason}`)}
                      flagged={eps.ok && unlisted("eps")}
                      disabled={!eps.ok}
                      describedBy={formats.includes("eps") && !eps.ok ? "export-eps-reason" : undefined}
                    />
                    <FormatCheck
                      checked={formats.includes("tiff")}
                      onChange={() => toggleFormat("tiff")}
                      format="tiff"
                      hint={withJournalNote("tiff", ex("tiffHint"))}
                      flagged={unlisted("tiff")}
                    />
                    <FormatCheck
                      checked={formats.includes("svg")}
                      onChange={() => toggleFormat("svg")}
                      format="svg"
                      hint={withJournalNote("svg", ex("svgHint"))}
                      flagged={unlisted("svg")}
                    />
                    <FormatCheck
                      checked={withScript && script.ok}
                      onChange={() => setWithScript((v) => !v)}
                      format={script.suffix?.endsWith(".R") ? "r" : "py"}
                      hint={script.ok ? ex("scriptHint") : ex(`scriptUnavailable.${script.reason}`)}
                      disabled={!script.ok}
                    />
                  </div>
                </FormRow>
                <ScriptStyleAction
                  visible={single && script.suffix?.endsWith(".R") === true}
                  available={script.ok && !busy}
                  canvas={activeCanvasId}
                  panel={panel?.id ?? null}
                />
              </fieldset>
              {/* 合成一个多页 PDF（#1370）：只在这几张图出自脚本同一份 PdfPages、且勾着 PDF 时出现；页序跟脚本走 */}
              {mergePlan && (
                <FormRow>
                  <label data-export-merge-pdf className="flex min-h-7 items-center gap-2 text-ink">
                    <Checkbox checked={mergePdfChoice} onChange={() => setMergePdfChoice((v) => !v)} />
                    <span>{ex("mergePdf", { name: `${mergePlan.name}.pdf`, count: mergePlan.figureIds.length })}</span>
                  </label>
                </FormRow>
              )}
              {/* 勾着 EPS 却给不出（切回了画布 / 这张图没有脚本）：原因摆成可见的一行，
                  不只藏在灰掉的复选框的 title 里——一个灰掉的复选框解释不了自己 */}
              {formats.includes("eps") && !eps.ok && (
                <FormRow>
                  <p id="export-eps-reason" className="type-caption">
                    {ex(`epsUnavailable.${eps.reason}`)}
                  </p>
                </FormRow>
              )}
              {/* 导出 SVG / EPS 前软件会替用户运行脚本；只有没跑通时才说一句，其余格式照常导出 */}
              {autoRunFailedFiles.length > 0 && !runBusy && (
                <FormRow>
                  <p data-export-autorun-failed role="alert" className="type-caption">
                    {ex("autoRunFailed", { files: autoRunFailedFiles.join("、") })}
                  </p>
                </FormRow>
              )}
              {/* 画布范围：带编辑的图找不到脚本，后端画不出它——导出必然失败，点之前就说 */}
              {unreachable.length > 0 && (
                <FormRow>
                  <p data-export-route-unavailable className="type-caption">
                    {ex("routeNeedsScript", { files: unreachable.join("、") })}
                  </p>
                </FormRow>
              )}
            </section>

            {/* 分辨率 —— 只在选了位图格式时出现，旁边直接给像素数 */}
            {raster && (
              <FormRow label={ex("ppiLabel")}>
                <Select
                  value={String(ppi)}
                  onChange={setPpi}
                  options={ppiOptions.map((v) => ({
                    value: v,
                    label: translate("measure.ppi", { value: v }),
                  }))}
                  ariaLabel={ex("ppiSelectLabel")}
                  className="w-56"
                />
                {journalDpiNote && (
                  <Tip label={journalDpiNote} side="top" tone="light">
                    <button type="button" data-export-journal-dpi aria-label={journalDpiNote} className="inline-flex shrink-0 text-ink-3">
                      <Info size={ICON_SIZE.xs} aria-hidden />
                    </button>
                  </Tip>
                )}
                {pixels && (
                  <span id="export-pixel-preview" className="type-meta min-w-0 truncate tabular-nums">
                    {pixels}
                  </span>
                )}
              </FormRow>
            )}

            {/* 透明背景只在「有位图格式」且**不是照抄源文件**的那条路上有意义。
                原图 + 位图源出来的就是那张图本身（我们只换容器不换像素），
                背景是它自己的——开着一个不起作用的开关就是说了而不做 */}
            <div className="flex flex-col gap-1">
              <label
                className={cn(
                  "flex min-h-7 items-center justify-between gap-4",
                  transparentApplies ? "text-ink" : "text-ink-3",
                )}
              >
                <span>{ex("transparent")}</span>
                <Toggle
                  aria-label={ex("transparent")}
                  checked={transparent && transparentApplies}
                  onChange={(checked) => setTransparentFor(checked ? documentOwner.key : null)}
                  disabled={!transparentApplies}
                />
              </label>
              {raster && !transparentApplies && (
                <p className="type-caption">{ex("transparentNotForRaster")}</p>
              )}
              {transparentPageOnly && (
                <p data-export-transparent-page-only className="type-caption">{ex("transparentPageOnly")}</p>
              )}
              {/* SVG 文字转为轮廓：只在勾着 SVG 时出现，与透明背景同一种开关行（ADR 0144 修订 2026-12-21） */}
              {formats.includes("svg") && (
                <label data-export-svg-outline-text className="flex min-h-7 items-center justify-between gap-4 text-ink">
                  <span>{ex("svgOutlineText")}</span>
                  <Toggle aria-label={ex("svgOutlineText")} checked={svgOutlineText} onChange={setSvgOutlineText} />
                </label>
              )}
              {/* 画布范围：有脚本的整张位图 / 字体不规范的 PDF 默认先用脚本重画；关掉 = 用原文件。
                  与透明背景同一种开关行、同一组里紧跟其后，不另起分隔线（2026-12-17 维护者：放到透明背景下面，做成切换开关；
                  原来是格式下面的一个复选框） */}
            {(scriptedBitmaps.length > 0 || pdfProblemPanels.length > 0 || redrawKept.length > 0 || redrawPdfKept.length > 0) && (
              <>
                {(scriptedBitmaps.length > 0 || pdfProblemPanels.length > 0) && (
                  <label data-export-redraw-bitmaps className="flex min-h-7 items-center justify-between gap-4 text-ink">
                    <span>
                      {pdfProblemPanels.length > 0
                        ? ex("redrawOriginals", { count: scriptedBitmaps.length + pdfProblemPanels.length })
                        : ex("redrawBitmaps", { count: scriptedBitmaps.length })}
                    </span>
                    <Toggle
                      aria-label={
                        pdfProblemPanels.length > 0
                          ? ex("redrawOriginals", { count: scriptedBitmaps.length + pdfProblemPanels.length })
                          : ex("redrawBitmaps", { count: scriptedBitmaps.length })
                      }
                      checked={redrawBitmaps}
                      onChange={(checked) => setRedrawBitmaps(checked)}
                    />
                  </label>
                )}
                {redrawPdfKept.length > 0 && (
                  <p data-export-redraw-pdf-kept className="type-caption">
                    {ex("redrawPdfKept", { files: redrawPdfKept.join("、") })}
                  </p>
                )}
                {redrawKept.length > 0 && (
                  // 说明放在开关下面、占满整行；一句话，改用重画的做法放 title
                  <p
                    data-export-redraw-kept
                    className="type-caption"
                    title={ex("redrawBitmapsKeptHint", { files: redrawKept.join("、") })}
                  >
                    {ex("redrawBitmapsKept", { files: redrawKept.join("、") })}
                  </p>
                )}
              </>
            )}
            </div>
          </FieldGroup>
        </FormSection>

        {/* 检查 —— 规范 · 摘要行 + 阻断项清单 + 一句提示 · 严格核验 · 报告；
            摘要按导出目标取范围，完整清单在左侧问题面板（§四） */}
        <FormSection title={ex("groupChecks")} data-export-group="checks">
          <FieldGroup>
            <section className="flex flex-col gap-1.5">
              <FormRow label={ex("profileLabel")}>
                <div ref={profileRowRef} data-export-profile-select className="relative w-56">
                  <Select
                    value={checkProfileId}
                    onChange={applyProfile}
                    onCloseAutoFocus={(e) => {
                      if (!journalPickNext.current) return;
                      journalPickNext.current = false;
                      e.preventDefault();
                      setJournalPickOpen(true);
                    }}
                    disabled={!checkOnActive}
                    options={[
                      // 按期刊检查：期刊底不在规范清单里（ADR 0155 §2），没有这一项下拉就是空白的
                      ...(checkJournal && !catalog.some((p) => p.id === checkProfileId)
                        ? [{ value: checkProfileId, label: checkSpecName }]
                        : []),
                      ...catalog.map((p) => ({
                        value: p.id,
                        label: profileName(p),
                      })),
                      ...(journalCatalogUi()
                        ? [{ value: PICK_JOURNAL, label: translate("journal.pick", { ns: "dialogs" }) }]
                        : []),
                    ]}
                    ariaLabel={ex("profileAria")}
                    /* 同一张表单里的下拉只有一种宽（全面打磨 D40） */
                    className="w-56"
                  />
                  {journalCatalogUi() && (
                    <JournalPicker
                      anchor="data-export-journal-picker"
                      open={journalPickOpen}
                      onOpenChange={setJournalPickOpen}
                      returnFocusTo={() => profileRowRef.current?.querySelector<HTMLElement>("[data-select-trigger]") ?? null}
                      renderTrigger={({ journal, pending, anchorProps }) => (
                        // 只给浮层摆位（叠在下拉上、不占位、不拿焦点）；下载期刊要求的那会儿盖住下拉，写着正在选的刊名
                        <button
                          type="button"
                          tabIndex={-1}
                          aria-hidden={!pending}
                          aria-busy={pending || undefined}
                          {...anchorProps}
                          className={cn(
                            "pointer-events-none absolute inset-0",
                            pending
                              ? "pointer-events-auto flex items-center justify-between gap-2 rounded-sm border border-border bg-surface px-2 text-sm text-ink-3"
                              : "opacity-0",
                          )}
                        >
                          {pending && (
                            <>
                              <span className="min-w-0 truncate">{journal}</span>
                              <Spinner size={ICON_SIZE.xs} aria-hidden className="shrink-0" />
                            </>
                          )}
                        </button>
                      )}
                    />
                  )}
                </div>
              </FormRow>
              {/* 图在别的画布上：显示的是那张画布的规范，改它得先切过去（Codex 评审 #596 P1） */}
              {checkCanvasName !== null && (
                <FormRow>
                  <p data-export-profile-canvas className="text-sm text-ink-2">
                    {ex("profileOtherCanvas", { canvas: checkCanvasName })}
                  </p>
                </FormRow>
              )}
              {/* 规范异常提示不藏起来 */}
              {resolved.updateAvailable && checkOnActive && (
                <FormRow>
                  <p className="flex flex-wrap items-center gap-2 text-sm text-ink-2">
                    {ex("profileUpdateAvailable")}
                    <Button variant="secondary" size="sm" onClick={syncProfile}>
                      {ex("profileSync")}
                    </Button>
                  </p>
                </FormRow>
              )}
            </section>

            <section aria-label={ex("checkLabel")} className="flex flex-col gap-2">
              <FormRow label={ex("checkLabel")}>
                <CheckRow
                  summary={summary}
                  specName={checkSpecName}
                  unchecked={uncheckedOffCanvas}
                  scopeHint={
                    uncheckedOffCanvas
                      ? ex("checkScopeOffCanvas", {
                          name: figure?.name ?? defaultExportName(scope, panel, doc),
                        })
                      : scope === "original" && panel
                      ? ex("checkScopeFigureNamed", {
                          name: figure?.name ?? defaultExportName(scope, panel, doc),
                        })
                      : ex("checkScopeCanvasNamed", { name: doc.name })
                  }
                  onOpenPanel={(opts) => {
                    park();
                    openProblems({ severities: opts?.severities, target: problemsTarget });
                  }}
                />
              </FormRow>

            </section>

            {/* 高级（默认折叠）：严格核验与样式检查报告两个开关。**判据 / 默认值 / 请求字段都不变**——只是收起来；
                严格核验已开（用户上次的选择）或报告被规范强制时默认展开，不把已生效的设置藏起来 */}
            <Details
              data-export-advanced
              className="text-ink"
              open={advancedOpen}
              onToggle={(e) => {
                // 程序改 open 属性也会触发 toggle：与当下有效值相同的不是用户操作，不记
                const next = e.currentTarget.open;
                if (next !== advancedOpen) setAdvancedUser(next);
                // 展开后右栏自己滚到能看见新内容（卡片高度不变，只在右栏里滚）
                if (next) {
                  const el = e.currentTarget;
                  // 滚到「检查」整张卡片的下边缘完整可见（含圆角），再留一段间距
                  const card = (el.closest("[data-export-group]") as HTMLElement | null) ?? el;
                  card.style.scrollMarginBottom = "16px";
                  const reveal = () => card.scrollIntoView?.({ block: "nearest" });
                  requestAnimationFrame(() => requestAnimationFrame(reveal));
                  window.setTimeout(reveal, 120);
                }
                // 原生展开 / 收起只改内容高度：不触发提交，右栏自身尺寸也不变（ResizeObserver 不响），
                // 浏览器夹紧 / 还原 scrollTop 时也未必有 scroll 事件——在展开后的滚动落定后补量一次渐隐
                requestAnimationFrame(() => requestAnimationFrame(measureSettingsFade));
                window.setTimeout(measureSettingsFade, 160);
              }}
            >
              <Summary className="min-h-7 text-sm text-ink-2 hover:text-ink">
                <span>{ex("advancedLabel")}</span>
              </Summary>
              <div className="flex flex-col gap-1 pt-1">
            {/* 严格核验（ADR 0068）：按这套规范的阈值重新打开封口的文件量事实，
                必需项失败**或无法核验**的那一项不发布。standard 是缺省，不勾就不发这个键 */}
                <label className="flex min-h-7 items-center justify-between gap-4 text-ink" title={ex("strictTitle")}>
                  <span>{ex("strictToggle")}</span>
              <Toggle aria-label={ex("strictToggle")} checked={strict} onChange={setStrict} />
            </label>
                <label className="flex min-h-7 items-center justify-between gap-4 text-ink" title={ex("reportTitle")}>
                  <span>{ex("reportToggle")}</span>
              <Toggle
                aria-label={ex("reportToggle")}
                checked={reportOn}
                onChange={setWithReport}
                disabled={reportRequired}
              />
            </label>
              </div>
            </Details>
          </FieldGroup>
        </FormSection>
      </fieldset>
      </div>
      </div>
      {epsGate.prompt}
    </Dialog>
  );


  function toggleFormat(f: string) {
    setFormats((prev) =>
      prev.includes(f) ? prev.filter((v) => v !== f) : [...prev, f],
    );
  }
}

/* --------------------------------- 子组件 ---------------------------------- */

/** 导出对话框的固定高度：卡片高度只由视口决定，与预览内容 / 预览模式 / 「高级」是否展开无关（Dialog 另有 86vh 上限） */
const EXPORT_DIALOG_HEIGHT = "min(760px, 86vh)";

/** `useFigureThumbSource` 的结果：清单行与对象头共用，取图只有这一处 */
interface FigureThumbSource {
  plainSrc: (bucket: number) => string | null;
  pending: boolean;
  svgMarkup: { __html: string } | undefined;
  src: string | null;
  /** 导出页面上这张图的框的宽高比：图幅 × 画布裁剪、转 90° 取倒数（读不到图幅时 4:3） */
  ratio: number;
  /** 外框已按位图的物理尺寸定好。横纵密度不同时，像素宽高比不能再参与一次适配。 */
  fitRaster: boolean;
  /** 画布上的裁剪 / 旋转 / 翻转 / 透明度（所见即所得，ADR 0028 §6）；都没有 = undefined */
  look?: PanelLook;
  /**
   * `src` 是不是磁盘原图那条 `figureThumbSrc`：只有它能按舞台放大换档。按 overrides 现出的变体 /
   * runtime 按状态取的预览换档会退回「最近一次渲染」，撤销后显示撤销前（QA-WIN-21）
   */
  plain: boolean;
}

/**
 * 一张图缩略图的取图逻辑——**左栏预览（`ExportPreviewPane`）与原图范围的对象头（`TargetHeader`）
 * 共用这一份**，不各起一套：原图范围导出的就是「带图内修改重渲」的那一版
 * （`_export_produce_original` → `_resolve_panel_source` 带 overrides），所以缩略图也得是
 * 同一版；头部若读磁盘原图而清单读编辑后，同屏会出现两个不一致的「这张图」。
 */
function useFigureThumbSource(
  figure: ExportableFigure,
  bucket: number,
  transparent = false,
): FigureThumbSource {
  const owner = useDocumentPreviewOwner(figure);
  const active = owner.still();
  const panel = figure.panel;
  const assets = useAssetStore((s) => s.byId);
  const spec = useOriginalSpec(figure.figureId, panel);
  // 素材清单里的原图可能还没放上画布。只为这次取图构造全幅面板，不写回文档。
  const previewPanel = transparent ? originalPreviewPanel(figure, spec) : panel;
  const clear = transparent && !!previewPanel && needsTransparentPreview(previewPanel, assets);
  const archived = !!panel && hasFigureSnapshotPreview(panel);
  const tracked = useRenderStore((s) => !!s.tracked[figure.figureId]);
  // 画布等待重画时能暂挂上一版。导出预览只能取这个项目、这个实例当前修改对应的那一版。
  const exact = useRenderStore((s) => panel && !archived ? exactPanelRender(s, panel) : null);
  const render = previewRenderForProject(exact, owner.pj);
  const needsEngine = !!panel && (showsEdits(panel) || figure.kind === "runtime" || (tracked && !isSourceBackedZeroEdit(panel)));
  const svg = active && needsEngine && !clear ? render?.svg : null;
  const svgMarkup = useHtmlMarkup(svg ?? null);
  const preview = useExportPanelPreview(clear ? previewPanel : panel, owner, bucket, figure.stamp ?? 0, {
    enabled: clear || (needsEngine && !svg), runtimeCached: figure.cached, transparent: clear,
  });
  const plain = active && !svg && preview.allowDisk;
  const src = !active ? null : preview.url ?? (plain ? figureThumbSrc(figure, bucket, owner.pj) : null);
  const sizeMm = figure.sizeMm;
  const look = panelLookOf(panel, spec);
  const box = originalExportBox(panel, spec && !spec.fallback ? spec : sizeMm && sizeMm[0] > 0 && sizeMm[1] > 0
    ? { widthMm: sizeMm[0], heightMm: sizeMm[1] } : { widthMm: 4, heightMm: 3 });
  const ratio = box.w / box.h;
  const fitRaster = spec?.sourceKind === "raster" && !spec.fallback;
  return { svgMarkup: svg ? svgMarkup : undefined, src, ratio, look, plain, fitRaster, pending: preview.pending,
    plainSrc: px => owner.still() ? figureThumbSrc(figure, px, owner.pj) : null };
}

function originalPreviewPanel(figure: ExportableFigure, spec: ReturnType<typeof useOriginalSpec>): PanelObject | null {
  if (figure.panel) return figure.panel.hidden ? { ...figure.panel, hidden: false } : figure.panel;
  if (figure.kind !== "pdf" && figure.kind !== "runtime") return null;
  const w = spec?.widthMm ?? figure.sizeMm?.[0];
  const h = spec?.heightMm ?? figure.sizeMm?.[1];
  if (!w || !h) return null;
  return {
    type: "panel", id: figure.figureId, fileId: figure.figureId, fileKind: figure.kind,
    x: 0, y: 0, w, h, nativeW: w, nativeH: h, overrides: [],
  };
}

/**
 * 预览要不要画「带图内修改」的那一版：有自己的 overrides、且不只是磁盘上已经烙好的基线。
 * 单图预览（`useFigureThumbSource`）与整版预览（`CanvasThumb` 的 `editedPanel`）共用这一份。
 */
function showsEdits(panel: PanelObject): boolean {
  return hasFigureSnapshotPreview(panel) || panel.figureOrigin !== undefined || !!panel.chart || panel.chartSource !== undefined || panel.overrides.length > 0 && !isSourceBackedZeroEdit(panel) && !isJustBakedBaseline(panel);
}

/** 整版预览里的一个对象若是带图内修改的面板，返回它（喂给 `CanvasThumb` 的 `editedPanel`） */
function editedPanelOf(o: ThumbObject): PanelObject | null {
  const obj = o as CanvasObject;
  // runtime 面板即使没有图内修改也走这条：它没有磁盘原图，后端 GET 版给的是「最近一次渲染」（可能是别的排版 /
  // 草稿的状态，QA-WIN-30），按此刻的 overrides（含空）取才是「这个状态的图」
  return obj.type === "panel" && (showsEdits(obj) || pdfRedrawCandidate(obj) || (!engineTransport() &&
    (obj.fileKind === "runtime" || !!figureSnapshotFor(obj)))) ? obj : null;
}

/**
 * 缩略图本体：按**真实图幅比例**定盒，再放进调用方给的固定外框里（外框尺寸不变、不溢出）。
 * `boxRatio` = 外框的宽高比，用来判断该贴宽还是贴高。
 */
function FigureThumbArt({
  source,
  boxRatio,
  ratio,
}: {
  source: FigureThumbSource;
  boxRatio: number;
  /** 覆盖图幅比例（对象头用 `OriginalOutputSpec` 的最终图幅） */
  ratio?: number;
}) {
  const r = ratio ?? source.ratio;
  const fit = {
    aspectRatio: String(r),
    ...(r >= boxRatio ? { width: "100%" } : { height: "100%" }),
    maxWidth: "100%",
    maxHeight: "100%",
  };
  if (source.svgMarkup) {
    // store 里的 SVG 已被 `prepareSvg` 改成 width/height 100%，得给它一个
    // 按图幅比例定好的盒子，否则会被拉成缩略格的形状
    if (source.look) {
      return (
        <LookFrame look={source.look} ratio={r} className="block" style={fit}>
          <span data-export-thumb="svg" className="block h-full w-full" dangerouslySetInnerHTML={source.svgMarkup} />
        </LookFrame>
      );
    }
    return (
      <span
        data-export-thumb="svg"
        className="block"
        style={fit}
        dangerouslySetInnerHTML={source.svgMarkup}
      />
    );
  }
  if (source.src) {
    const img = (
      <RetryImg
        data-export-thumb="file"
        src={source.src}
        alt=""
        draggable={false}
        className={cn("block h-full w-full", !source.look && !source.fitRaster && "object-contain")}
      />
    );
    return source.look ? (
      <LookFrame look={source.look} ratio={r} className="block" style={fit}>{img}</LookFrame>
    ) : (
      <span className="block" style={fit}>{img}</span>
    );
  }
  return <span data-export-thumb="none" className="h-full w-full bg-surface-2" />;
}

/**
 * 左栏预览（两档共用，取图复用对象头 / 清单行同一份 `useFigureThumbSource`，不新起渲染）：
 *
 * * 单图：导出后的样子——真实比例的大预览 + mm 尺寸；
 * * 多图：顶部缩略图条「整版 / 每张图」，有检查提示的缩略图带橙点，下面是选中那一项的大预览。
 *
 * 点缩略图只是换预览（`onShow`）；是否同时改要导的那张由对话框按导出内容决定。
 * 预览不是最终文件（位图格式的像素、图内修改的合成不在这里），但不另加文字说明。
 */
type ExportPreviewMode = "figure" | "manuscript";

function ExportPreviewPane({
  single,
  fallbackPage,
  fallbackCrop,
  doc,
  figures,
  figureId,
  shownId,
  spec,
  transparent,
  flaggedObjectIds,
  pageFlagged,
  signoffFormats,
  previewMode,
  onPreviewModeChange,
  slotStep,
  onCycleSlot,
  profile,
  specName,
  onShow,
  originNote,
  originLoud,
}: {
  single: boolean;
  /** 单图档原图口径不可用、改按画布导：预览显示导出的页面 */
  fallbackPage: boolean;
  /** 退路导出裁掉白边后的页面与对象（预览与导出文件一致）；非退路为 null */
  fallbackCrop: { page: { w: number; h: number }; objects: CanvasObject[] } | null;
  doc: FigureDocument;
  figures: readonly ExportableFigure[];
  /** 此刻要导的那张 */
  figureId: string | null;
  /** 预览显示的项："page" = 整版，否则 figureId；null = 没有可显示的 */
  shownId: string | null;
  /** 要导的那张的最终图幅（只对 `figureId` 那张成立） */
  spec: OriginalOutputSpec | null;
  transparent: boolean;
  flaggedObjectIds: ReadonlySet<string>;
  pageFlagged: boolean;
  /** 干净完成时的格式签发摘要（如 "PDF · PNG"）；未完成或有任何瑕疵时为 null */
  signoffFormats?: string | null;
  previewMode: ExportPreviewMode;
  onPreviewModeChange: (mode: ExportPreviewMode) => void;
  slotStep: number;
  onCycleSlot: () => void;
  profile: PublicationProfile;
  specName: string;
  onShow: (id: string) => void;
  /** 导出尺寸与磁盘原件不一致的说明（原图范围）；没有就是 null */
  originNote: string | null;
  /** 差得多：ⓘ 用提醒色 */
  originLoud: boolean;
}) {
  useTranslation("dialogs");
  const [previewAttempt, setPreviewAttempt] = useState(0);
  const shownFigure =
    shownId && shownId !== "page" ? (figures.find((f) => f.figureId === shownId) ?? null) : null;
  const masks = useMemo(() => groupMasks(doc.objects), [doc.objects]);
  // 页签可以预览另一张图。读这一实例的规格，不能借用当前导出对象或同源的另一版。
  const tabSpec = useOriginalSpec(shownFigure && shownId !== figureId ? shownId : null, shownFigure?.panel);
  const shownSpec = shownId === figureId ? spec : tabSpec;
  const figureMm = shownFigure?.sizeMm;
  const shownBox = shownSpec && !shownSpec.fallback
    ? originalExportBox(shownFigure?.panel, shownSpec)
    : figureMm ? originalExportBox(shownFigure?.panel, { widthMm: figureMm[0], heightMm: figureMm[1] }) : null;
  const clipped = useMemo(
    () => !single && shownFigure ? clippedFigureDocument(doc, shownFigure.panel, shownSpec, masks) : null,
    [doc, masks, shownFigure, shownSpec, single],
  );
  const previewDoc = fallbackCrop ?? clipped ?? doc;
  const showPage = fallbackPage || !!clipped || (!single && !shownFigure);
  const sizeMm = showPage
    ? ([previewDoc.page.w, previewDoc.page.h] as const)
    : shownBox
      ? ([shownBox.w, shownBox.h] as const)
      : null;
  const sizeW = sizeMm?.[0] ?? 0;
  const sizeH = sizeMm?.[1] ?? 0;
  const hasContent = showPage || !!shownFigure;
  const canPreviewManuscript = hasContent && sizeW > 0 && sizeH > 0;
  const effectiveMode: ExportPreviewMode =
    previewMode === "manuscript" && canPreviewManuscript ? "manuscript" : "figure";
  const manuscriptLayout = useMemo(
    () =>
      effectiveMode === "manuscript" && sizeW > 0 && sizeH > 0
        ? computeManuscriptLayout([sizeW, sizeH], profile, slotStep)
        : null,
    [effectiveMode, sizeW, sizeH, profile, slotStep],
  );
  const flagged = (f: ExportableFigure) => !!f.panel && flaggedObjectIds.has(f.panel.id);
  const pageSize = previewDoc.page;
  // 预览按图幅比例定高（舞台内仍是 contain，不改导出几何）：灰底面板只包住图，不再被右栏的高度撑出上下大块空白；
  // 比例未知（读不到图幅）才退回铺满整列的旧做法；切到「版面预览」时按论文整页取景比例立起纸面
  const stageRatio = manuscriptLayout
    ? manuscriptLayout.viewportW / manuscriptLayout.viewportH
    : showPage
      ? pageSize.w / pageSize.h
      : sizeMm && sizeMm[1] > 0
        ? sizeMm[0] / sizeMm[1]
        : null;
  const strip = useRef<HTMLDivElement>(null);
  const { fade } = useScrollFade(strip, "x");
  const fitted = stageRatio !== null && stageRatio > 0 && Number.isFinite(stageRatio);
  const hasTabs = !single && figures.length > 0;
  // 单图原图导出按原尺寸（缩放不套用，12-13 决定）：画布上缩放过的图，用一句小字说清缩放比例
  const canvasScalePercent = (() => {
    const p = single && !showPage ? shownFigure?.panel : undefined;
    if (!p || !(p.nativeW > 0)) return null;
    // 「是否缩放」只认 ignoredTransforms 的判据（同一判据一个出处）；比例按未裁剪的完整尺寸算，
    // 只裁剪 / 旋转的面板 `w` 不是完整内容宽度，直接除会误报
    if (!ignoredTransforms(p).includes("scale")) return null;
    const full = panelFullSize(p);
    return full.w > 0 ? Math.round((full.w / p.nativeW) * 100) : null;
  })();
  const canvasScaleNote =
    canvasScalePercent === null ? null : ex("canvasScaleNote", { percent: canvasScalePercent });
  const sizeLabel = (() => {
    if (!sizeMm) return ex("sizeUnknownShort");
    const w = round1(sizeMm[0]);
    const h = round1(sizeMm[1]);
    if (!manuscriptLayout) return ex("mmSize", { w, h });
    if (manuscriptLayout.widthOverflow) {
      const maxW = round1(manuscriptLayout.textBlockW);
      return manuscriptLayout.hasExplicitColumns
        ? ex("previewLayoutOverflowSpec", { w, h, spec: specName, maxW })
        : ex("previewLayoutOverflowGeneric", { w, h, maxW });
    }
    if (manuscriptLayout.heightOverflow) {
      const maxH = round1(manuscriptLayout.textBlockBottom - manuscriptLayout.textBlockTop - 10);
      return ex("previewLayoutTall", { w, h, maxH });
    }
    const column = columnName(manuscriptLayout.targetColumn);
    const colW = round1(manuscriptLayout.targetColumn.w);
    return manuscriptLayout.hasExplicitColumns
      ? ex("previewLayoutSlotSpec", { w, h, spec: specName, column, colW })
      : ex("previewLayoutSlotGeneric", { w, h, column, colW });
  })();
  return (
    // 预览框：画布灰（bg-canvas）+ md 圆角 + 12px 内边距，纸面（白）在里面按图幅比例 contain；缩略卡一排与尺寸标签都在框外
    <div data-export-preview className="relative min-w-0 md:h-full md:min-h-0">
     <div className="flex min-h-0 flex-col md:h-full">
      <ExportPreviewScope>
      {/* 预览上方一行，两端对齐（agy：尺寸靠左、模式居中时左紧右空）：左端尺寸（+ 与磁盘原件不一致的 ⓘ）、预览状态与导完印记；
          右端「换一个位置」与「原图预览 / 版面预览」，分别贴预览框的左右沿。尺寸原来在预览下面单占一行（2026-12-17 维护者），现在并进这一行 */}
      <div
        data-export-preview-toolbar
        data-export-preview-mode={effectiveMode}
        className="mb-2.5 flex min-h-7 shrink-0 items-center justify-between gap-3"
      >
        <span className="type-meta flex min-w-0 items-center gap-2 text-ink-3">
          <span className="flex min-w-0 items-center gap-0.5">
            <span
              data-export-preview-size
              className="min-w-0 truncate tabular-nums"
              title={canvasScaleNote ? `${sizeLabel} · ${canvasScaleNote}` : sizeLabel}
            >
              {sizeLabel}
              {canvasScaleNote && <span data-export-canvas-scale-note className="sr-only"> · {canvasScaleNote}</span>}
            </span>
            {originNote && (
              <IconButton
                label={originNote}
                iconSize="sm"
                data-export-origin-note-info
                data-loud={originLoud || undefined}
                className={originLoud ? "text-warn-content" : undefined}
              >
                <Info size={ICON_SIZE.sm} />
              </IconButton>
            )}
          </span>
          <PreviewLoadStatus onRetry={() => setPreviewAttempt(n => n + 1)} />
          {signoffFormats && (
            <span data-export-signoff className="inline-flex min-w-0 items-center gap-1 font-medium text-ink-2" title={ex("signoffReady", { formats: signoffFormats })}>
              <Check size={ICON_SIZE.xs} className="shrink-0 text-ink-2" aria-hidden />
              <span className="truncate">{ex("signoffReady", { formats: signoffFormats })}</span>
            </span>
          )}
        </span>
        <span className="flex shrink-0 items-center gap-1">
          {manuscriptLayout && manuscriptLayout.placement !== "overflow" && (
            <Button
              variant="ghost"
              size="sm"
              data-export-manuscript-cycle
              title={ex("previewLayoutCycleHint")}
              onClick={onCycleSlot}
              className="gap-1 px-2 text-xs text-ink-3 hover:text-ink"
            >
              <RefreshCw size={ICON_SIZE.xs} aria-hidden />
              <span>{ex("previewLayoutCycle")}</span>
            </Button>
          )}
            <Segmented<ExportPreviewMode>
              value={effectiveMode}
              onChange={onPreviewModeChange}
              ariaLabel={ex("previewModeLabel")}
              data-testid="export-preview-mode"
              className="grid w-44 shrink-0 grid-cols-2"
              items={[
                { value: "figure", label: ex("previewModeFigure") },
                {
                  value: "manuscript",
                  label: ex("previewModeLayout"),
                  disabled: !canPreviewManuscript,
                  title: canPreviewManuscript ? undefined : ex("previewLayoutUnavailable"),
                },
              ]}
            />
        </span>
      </div>
      {/* 灰底框占满左栏剩下的高度（md 起），自己是尺寸容器：舞台按图幅比例在里面等比放大到「恰好放得下」，
          不再由图的高度反过来决定卡片多高。单栏（窄屏）给一个固定高度 */}
      <div
        key={previewAttempt}
        data-export-preview-box
        className="flex h-[min(320px,45vh)] flex-col overflow-hidden rounded-md bg-canvas p-3 [container-type:size] md:h-auto md:min-h-0 md:flex-1"
      >
        <div
          data-export-preview-stage
          className={cn("relative min-h-0", fitted ? "m-auto" : "h-full w-full")}
          style={
            fitted
              ? {
                  aspectRatio: String(stageRatio),
                  width: `min(100cqw, calc(100cqh * ${stageRatio}))`,
                }
              : undefined
          }
        >
          {manuscriptLayout ? (
            showPage ? (
              <ExportManuscriptPreview
                stageKey="manuscript-page"
                layout={manuscriptLayout}
                renderFigure={(px) => (
                  <CanvasThumb
                    exportPreview
                    page={pageSize}
                    objects={previewDoc.objects}
                    className="h-full w-full"
                    transparent={transparent}
                    onPaper
                    flush
                    pxWidth={px || undefined}
                    editedPanel={editedPanelOf}
                  />
                )}
              />
            ) : shownFigure ? (
              <ManuscriptFigureStage
                key={`manuscript-${shownFigure.figureId}`}
                figure={shownFigure}
                layout={manuscriptLayout}
                transparent={transparent}
              />
            ) : null
          ) : showPage ? (
            <ExportZoomStage key={shownFigure?.figureId ?? "page"} ratio={pageSize.w / pageSize.h}>
              {(px) => (
                <CanvasThumb
                  exportPreview
                  page={pageSize}
                  objects={previewDoc.objects}
                  className="h-full w-full shadow-page"
                  transparent={transparent}
                  flush
                  pxWidth={px || undefined}
                  editedPanel={editedPanelOf}
                />
              )}
            </ExportZoomStage>
          ) : shownFigure ? (
            <PreviewStageArt
              key={shownFigure.figureId}
              figure={shownFigure}
              transparent={transparent}
              ratio={sizeMm ? sizeMm[0] / sizeMm[1] : undefined}
            />
          ) : (
            <div className="flex h-full items-center justify-center">
              <ImageOff size={ICON_SIZE.md} className="text-ink-3" aria-hidden />
            </div>
          )}
          {/* 版面预览：周围正文只是示例——悬浮小胶囊说一句，不占预览框外的行、不撑高左栏 */}
          {manuscriptLayout && (
            <span
              data-export-manuscript-note
              className="pointer-events-none absolute bottom-2 left-1/2 max-w-[calc(100%-1rem)] -translate-x-1/2 truncate rounded-full border border-border bg-surface/85 px-2.5 py-0.5 type-meta text-ink-2 shadow-thumb backdrop-blur"
            >
              {ex("previewLayoutSampleNote")}
            </span>
          )}
        </div>
      </div>
      </ExportPreviewScope>
      {/* 缩略卡放在预览下面（2026-12-17 维护者：导出选项栏放预览下方更好看），直接在对话框白面上（无底带、无分隔线），与预览左缘对齐；只有存在单张图可切换时才画（零张图时整版已在下方大预览中，不重复画一张空卡片） */}
        {hasTabs && (
          <div
            role="tablist"
            aria-label={ex("previewTabs")}
            data-export-preview-tabs
            ref={strip}
            style={scrollFadeStyle(fade, "x")}
            className="-mx-1 mt-2 flex max-w-full shrink-0 gap-2 overflow-x-auto p-1"
          >
            <PreviewTab
              id="page"
              label={ex("previewWhole")}
              selected={!shownFigure}
              flagged={pageFlagged}
              onShow={onShow}
            >
              {/* flush：不画页框与内边距（卡片自己有边），页面在缩略图区里 contain 铺满 */}
              <CanvasThumb
                exportPreview
                page={doc.page}
                objects={doc.objects}
                className="h-full w-full"
                flush
                editedPanel={editedPanelOf}
              />
            </PreviewTab>
            {figures.map((f) => (
              <PreviewTab
                key={f.figureId}
                id={f.figureId}
                label={f.name}
                selected={shownFigure?.figureId === f.figureId}
                flagged={flagged(f)}
                onShow={onShow}
              >
                <PreviewTabArt figure={f} doc={doc} masks={masks} />
              </PreviewTab>
            ))}
          </div>
        )}
     </div>
    </div>
  );
}

/** 提示在纸外，只重取当前预览。绝不重交导出作业。 */
function PreviewLoadStatus({ onRetry }: { onRetry: () => void }) {
  const status = useExportPreviewStatus();
  if (!status) return null;
  return (
    <span data-export-preview-status={status} aria-live="polite" className="inline-flex shrink-0 items-center gap-1">
      {status === "loading" ? ex("previewLoading") : (
        <>
          <span className="text-warn-content">{ex("previewIncomplete")}</span>
          <button type="button" data-export-preview-retry onClick={onRetry} className={SUBTLE_LINK_CLASS}>
            {ex("retry")}
          </button>
        </>
      )}
    </span>
  );
}

function PreviewTab({
  id,
  label,
  selected,
  flagged,
  onShow,
  children,
}: {
  id: string;
  label: string;
  selected: boolean;
  flagged: boolean;
  onShow: (id: string) => void;
  children: ReactNode;
}) {
  // 一张独立的小卡：surface 白底 + 1px 发丝边 + md 8 圆角（= 内层缩略图 xs 4 + 内边距 4）。
  // 不用 `ui/Card`：它是 lg 12 圆角的 div + shadow-card，几何对这么小的按钮卡太大，也不该投影——只用细边。
  // 三态互不相同：选中 = accent 1.5px 外环 + 图名 ink 中粗；悬停 = 边框加深到 border-strong；键盘焦点 = 2px 焦点环（outline，随圆角）
  return (
    <button
      type="button"
      role="tab"
      aria-selected={selected}
      title={label}
      data-export-preview-tab={id}
      data-export-figure={id === "page" ? undefined : id}
      data-flagged={flagged ? "" : undefined}
      onClick={() => onShow(id)}
      className={cn(
        "relative flex w-[88px] shrink-0 flex-col gap-1 rounded-md border bg-surface p-1 text-left outline-none focus-visible:focus-ring",
        selected ? "border-transparent ring-[1.5px] ring-accent" : "border-border hover:border-border-strong",
      )}
    >
      <span className="flex h-12 w-full items-center justify-center overflow-hidden rounded-xs bg-paper">
        {children}
      </span>
      <MiddleEllipsis
        text={label}
        className={cn("px-0.5 text-xs", selected ? "font-medium text-ink" : "text-ink-2")}
      />
      {flagged && (
        <span
          data-export-flag
          role="img"
          aria-label={translate("export.previewFlagged", { ns: "dialogs" })}
          className="absolute right-[6px] top-[6px] h-[7px] w-[7px] rounded-full bg-danger ring-[1.5px] ring-surface"
        />
      )}
    </button>
  );
}

function PreviewTabArt({ figure, doc, masks }: {
  figure: ExportableFigure;
  doc: FigureDocument;
  masks: ReturnType<typeof groupMasks>;
}) {
  const spec = useOriginalSpec(masks.size ? figure.figureId : null, figure.panel);
  const clipped = spec && clippedFigureDocument(doc, figure.panel, spec, masks);
  if (clipped) {
    return <CanvasThumb exportPreview page={clipped.page} objects={clipped.objects} className="h-full w-full" flush editedPanel={editedPanelOf} />;
  }
  return <PlainTabArt figure={figure} />;
}

function PlainTabArt({ figure }: { figure: ExportableFigure }) {
  const source = useFigureThumbSource(figure, 160);
  return <FigureThumbArt source={source} boxRatio={80 / 48} />;
}

/**
 * 大预览：放进缩放舞台，按真实图幅比例（`ratio` 优先，其次素材自报 / 渲染清单里的比例）contain 铺满。
 * 位图放大时按舞台给的 `px` 换更高档的 `/api/render`（沿用 `figureThumbSrc`，不新起接口）；
 * 只对磁盘原图那条换档：按 overrides 出的变体 / runtime 按状态取的预览原样挂，换档会退回「最近一次渲染」；
 * 引擎 SVG / 矢量源是矢量，放大本来就清晰。
 */
function PreviewFigureSurface({
  source,
  px,
  shadow,
  transparent = false,
}: {
  figure: ExportableFigure;
  source: FigureThumbSource;
  px: number;
  shadow: boolean;
  transparent?: boolean;
}) {
  const surface = cn("block h-full w-full", !transparent && "bg-paper", shadow && "shadow-page");
  // 舞台宽度是导出框的宽度：换档按整图（未裁剪、未旋转）宽度取，与画布同一口径
  const fullPx = px && source.look ? px * lookFullWidthFactor(source.look, source.ratio) : px;
  const src = fullPx && source.plain ? source.plainSrc(fullPx) : source.src;
  const image = useExportPreviewImage(src, source.svgMarkup ? null : source.pending ? "loading" : "incomplete");
  if (source.svgMarkup) {
    if (source.look) {
      return (
        <LookFrame look={source.look} ratio={source.ratio} className={surface}>
          <span data-export-thumb="svg" className="block h-full w-full" dangerouslySetInnerHTML={source.svgMarkup} />
        </LookFrame>
      );
    }
    return (
      <span
        data-export-thumb="svg"
        className={surface}
        dangerouslySetInnerHTML={source.svgMarkup}
      />
    );
  }
  if (src && source.look) {
    return (
      <LookFrame look={source.look} ratio={source.ratio} className={surface}>
        <RetryImg key={src} {...image} data-export-thumb="file" src={src} alt="" draggable={false} className="block h-full w-full" />
      </LookFrame>
    );
  }
  if (src) {
    return (
      <RetryImg
        key={src}
        {...image}
        data-export-thumb="file"
        src={src}
        alt=""
        draggable={false}
        className={cn(surface, !source.fitRaster && "object-contain")}
      />
    );
  }
  return <span data-export-thumb="none" className="block h-full w-full bg-surface-2" />;
}

function PreviewStageArt({ figure, ratio, transparent }: { figure: ExportableFigure; ratio: number | undefined; transparent: boolean }) {
  const source = useFigureThumbSource(figure, 480, transparent);
  return (
    <ExportZoomStage ratio={ratio ?? source.ratio}>
      {(px) => transparent ? (
        <span data-thumb-transparent="" className="block h-full w-full shadow-page" style={{ background: TRANSPARENT_PAPER }}>
          <PreviewFigureSurface figure={figure} source={source} px={px} shadow={false} transparent />
        </span>
      ) : <PreviewFigureSurface figure={figure} source={source} px={px} shadow />}
    </ExportZoomStage>
  );
}

function ManuscriptFigureStage({
  figure,
  layout,
  transparent,
}: {
  figure: ExportableFigure;
  layout: ManuscriptLayout;
  transparent: boolean;
}) {
  const source = useFigureThumbSource(figure, 480, transparent);
  return (
    <ExportManuscriptPreview
      stageKey={`manuscript-${figure.figureId}`}
      layout={layout}
      renderFigure={(px) => (
        <PreviewFigureSurface figure={figure} source={source} px={px} shadow={false} />
      )}
    />
  );
}

/**
 * 范围说明。**不可用时说出原因，不隐藏选项、不静默改成画布**（§五）。
 *
 * 原图范围下还要把「画布上设了、这次不套用」的变换逐项说出来：
 * 忽略而不说等于骗人（ADR 0028）。尺寸**不在这里**——它只在对象头部出现一次。
 */
function ScopeNote({
  scope,
  available,
  reason,
  originalSelectable,
  fallback,
}: {
  scope: ExportScope;
  available: boolean;
  reason: string;
  /** 「原图尺寸」按钮此刻能不能选（项目里有没有图可挑） */
  originalSelectable: boolean;
  fallback: boolean;
}) {
  useTranslation("dialogs");
  // 「按画布尺寸出图」「按这张图自己的尺寸出图」这两句只是把选中的范围再说一遍
  // （2026-09-14 审计 B4：三句解释同一件事）——删掉；留下的是范围本身说不出的事实：
  // 磁盘原件与图幅不一致、尺寸读不到用了占位值、为什么灰
  // 没话说就不渲染这一行（连它占的 gap 一起消失）。此前靠 `:empty` 选择器把空行藏掉，
  // 而 `<input>` 也是「空元素」——把「文件名」整行一起藏了（2026-09-15 审计 D01）
  const hasNote =
    scope === "canvas"
      ? !originalSelectable
      : !available || fallback;
  if (!hasNote) return null;
  if (scope === "canvas") {
    return (
      <FormRow>
        <div className="type-caption flex flex-col gap-0.5">
          {/* 「原图尺寸」灰着时说一句为什么——一个禁用的按钮解释不了自己（§五：不隐藏
              选项）。这是一句说明，不是错误：用户此刻导的是画布，什么都没挡着他 */}
          <span>{ex("scopeUnavailable.no_figures")}</span>
        </div>
      </FormRow>
    );
  }
  return (
    <FormRow>
      <div className="type-caption flex flex-col gap-0.5">
        {/* 原图范围下当前这张导不出：说出原因。「还没定要导哪一张」是一句指引
          （下面的清单就是给这个的），不是错误；源文件不见了 / 找不到这张图才是 */}
        {!available &&
          (reason === "no_figure" ? (
            <span className="text-ink-2">
              {ex("scopeUnavailable.no_figure")}
            </span>
          ) : (
            <span className="flex items-start gap-1.5 text-danger-content">
              <IconSlot>
                <TriangleAlert size={ICON_SIZE.xs} aria-hidden />
              </IconSlot>
              {/* 三个原因各说各的话——折成两句的话「源文件不见了」会被说成
                「先选中一张图」，用户照做之后按钮还是灰的 */}
              {ex(`scopeUnavailable.${reason}`)}
            </span>
          ))}
        {available && (
          <>
            {fallback && (
              <span className="text-warn-content">{ex("scopeOriginalFallback")}</span>
            )}
          </>
        )}
      </div>
    </FormRow>
  );
}

/** 尺寸比较的容差（mm），与 `originalSpec` 的图幅同步同一档 */
const SIZE_EPS = 0.05;

/**
 * 磁盘原件与图幅不一致时多说一句（审计 T33 的 80×57.6 vs 75.3×58.7）。
 *
 * 图幅按脚本 savefig 的裁切框之后（ADR 0098）两者通常一致；不一致的是升级前按 figsize 保留
 * 的排版、或原件出自别的机器 / 别的 matplotlib。判据：素材是矢量源，且它的 `logical_w_mm` /
 * `logical_h_mm` 与图幅差过 0.05 mm。位图源没有这回事；图幅还是占位值时另有一句
 * 醒目的警告（`ScopeNote`），这里不重复。
 */
export function diskSizeNote(
  spec: OriginalOutputSpec,
  asset:
    | Pick<AssetOriginalSpec, "source_kind" | "logical_w_mm" | "logical_h_mm">
    | null
    | undefined,
): string | null {
  if (spec.fallback || !asset || asset.source_kind !== "vector") return null;
  const differs =
    Math.abs(asset.logical_w_mm - spec.widthMm) > SIZE_EPS ||
    Math.abs(asset.logical_h_mm - spec.heightMm) > SIZE_EPS;
  if (!differs) return null;
  return ex("sizeDiskDiffers", {
    dw: round1(asset.logical_w_mm),
    dh: round1(asset.logical_h_mm),
    w: round1(spec.widthMm),
    h: round1(spec.heightMm),
  });
}

/**
 * 磁盘原件与图幅的差别「有意义」的阈值：任一边差超过 1 mm，或超过图幅该边的 2%（小图上 0.5 mm 也是肉眼可见的）。
 * 低于它的差别（脚本保存时 bbox 裁边常见的 0.x mm）只收进尺寸旁的 ⓘ，不占标题下的第二行。
 */
const DISK_DIFF_MM = 1;
const DISK_DIFF_RATIO = 0.02;
export function diskSizeDiffSignificant(
  spec: OriginalOutputSpec,
  asset: Pick<AssetOriginalSpec, "logical_w_mm" | "logical_h_mm">,
): boolean {
  const dw = Math.abs(asset.logical_w_mm - spec.widthMm);
  const dh = Math.abs(asset.logical_h_mm - spec.heightMm);
  return (
    dw > DISK_DIFF_MM ||
    dh > DISK_DIFF_MM ||
    dw > spec.widthMm * DISK_DIFF_RATIO ||
    dh > spec.heightMm * DISK_DIFF_RATIO
  );
}


const round1 = (v: number) => Math.round(v * 10) / 10;

/**
 * 检查摘要。**只消费统一检查服务的结果**（ADR 0030）——不跑第二遍求值器，
 * 也不在这里列第二套清单（§四）。
 */
function CheckRow({
  summary,
  specName,
  scopeHint,
  unchecked,
  onOpenPanel,
}: {
  summary: ValidationSummary;
  /** 这次导出没有可检查的对象（原图不在画布上）：只说没检查，不报任何画布结论 */
  unchecked?: boolean;
  /** 按哪套规范查的：没查出问题时要说清是「按它没查出」，不是「合规」 */
  specName: string;
  /** 这份摘要算的是哪个范围（只算这张图 / 整个画布） */
  scopeHint: string;
  /**
   * 带名字的 options 对象，不是裸的 `severities?`：`onClick={onOpenPanel}` 时 React 的 click event 会被当成
   * 第一个参数——裸数组签名下它被存进 problemFilter、面板一打开就崩（#1106 P2）；对象签名下 event 过不了类型检查。
   */
  onOpenPanel: (opts?: { severities: Severity[] }) => void;
}) {
  useTranslation(["dialogs", "errors"]);
  if (unchecked) {
    return (
      <div className="flex items-center justify-between gap-3">
        <span
          data-export-check-scope
          className="flex min-w-0 flex-1 items-center gap-2 text-sm text-ink-2"
        >
          <TriangleAlert size={ICON_SIZE.sm} className="shrink-0" aria-hidden />
          {scopeHint}
        </span>
      </div>
    );
  }
  // 「查不了」与「没问题」是两个答案。压成一个 = 用户带着一屏静悄悄的绿投稿
  if (summary.failed || !summary.ready) {
    return (
      <div className="flex items-center justify-between gap-3">
        <span className="flex min-w-0 flex-1 items-center gap-2 text-sm text-danger">
          <TriangleAlert size={ICON_SIZE.sm} className="shrink-0" aria-hidden />
          {ex(summary.total ? "preflightFailedKept" : "preflightFailed")}
        </span>
        <OpenProblems onOpen={() => onOpenPanel()} />
      </div>
    );
  }
  if (summary.total === 0) {
    // 通过态用中性图标，不做绿色横幅：这只是「按这套规范没查出问题」，不是「合规」——
    // 说出按哪套规范、查的是哪个范围，再用一行小字说清检查覆盖到哪（识别不出的内容不在其中）
    return (
      <div data-export-check-ok className="flex min-w-0 flex-col gap-0.5">
        <span className="flex min-w-0 items-center gap-2 text-sm text-ink">
          <Check
            size={ICON_SIZE.sm}
            className="shrink-0 text-ink-2"
            aria-hidden
          />
          <span className="min-w-0">
            {ex("preflightOk", { spec: specName })}
            <span data-export-check-scope className="text-xs text-ink-3">{` · ${scopeHint}`}</span>
          </span>
        </span>
        <span data-export-check-coverage className="pl-6 text-xs text-ink-3">
          {ex("preflightCoverage")}
        </span>
      </div>
    );
  }
  // 有问题：三个（至多四个）计数芯片 + 这份摘要算的是哪个范围 + 问题面板入口。
  // 阻断项由下方的清单逐条列出，完整清单归左侧问题面板（§四）——数量这一行不能省：
  // 只有警告时没有它，用户看到的就是一片空白，既不知道有警告、也没有去问题面板的路。
  // 颜色只在圆点上：要改 = danger、留意 = warn，建议 / 无法核验永远是灰。点芯片 = 带着这一档去问题面板。
  const CHIPS: { sev: Severity; tone: CountTone; key: string }[] = [
    { sev: "error", tone: "danger", key: "chipError" },
    { sev: "warn", tone: "warn", key: "chipWarn" },
    { sev: "not_verifiable", tone: "quiet", key: "chipNotVerifiable" },
    { sev: "suggestion", tone: "quiet", key: "chipSuggestion" },
  ];
  return (
    <div className="flex items-center justify-between gap-3">
      {/* 范围（整个画布 / 仅此图）不再是一段内联灰字：悬停说明，读屏照读 */}
      <span data-export-check-scope title={scopeHint} className="flex min-w-0 flex-1 flex-wrap items-center gap-1.5">
        {CHIPS.filter((c) => summary.counts[c.sev] > 0).map((c) => (
          <CountChip
            key={c.sev}
            tone={c.tone}
            count={summary.counts[c.sev]}
            label={ex(c.key, { count: summary.counts[c.sev] })}
            onClick={() => onOpenPanel({ severities: [c.sev] })}
          />
        ))}
        <span className="sr-only">{scopeHint}</span>
      </span>
      <OpenProblems onOpen={() => onOpenPanel()} />
    </div>
  );
}

/** `onOpen` 不收参数，内部一律无参调用——不把 click event 递给上游那些带可选参数的回调 */
function OpenProblems({ onOpen }: { onOpen: () => void }) {
  return (
    <button
      type="button"
      onClick={() => onOpen()}
      className="shrink-0 rounded-md text-sm text-ink-2 outline-none hover:underline focus-visible:focus-ring"
    >
      {ex("openProblems")}
    </button>
  );
}

/**
 * 进度：阶段句 + 一根扫动的细进度条（`ProgressBar` 不定态，与更新下载 / 包管理同一份；
 * 阶段数是粗粒度的，拿它当百分比是假精确）。屏幕阅读器读得到阶段（§十）
 */
function ProgressRow({ job, batch }: { job: ExportJob | null; batch: ExportBatch | null }) {
  useTranslation("dialogs");
  const phase = job?.progress?.phase ?? "preparing";
  const step = job?.progress?.step ?? 0;
  const total = job?.progress?.total ?? 1;
  // 一批：先说第几张（k/N · 图名），再说这一张走到哪一步
  const text = batch
    ? ex("batchProgress", {
        // 冻结阶段数的是正在冻结的那张；发的阶段数的是冻结好的第几张在 `ids` 里的位置
        k: Math.min((batch.phase === "send" ? (batch.prepared[batch.index]?.pos ?? batch.index) : 0) + 1, batch.ids.length),
        n: batch.ids.length,
        name:
          (batch.phase === "send" ? batch.prepared[batch.index]?.name : batch.names[0]) ?? "",
        phase: ex(`phase.${phase}`, { step, total }),
      })
    : ex(`phase.${phase}`, { step, total });
  return (
    <div
      data-export-progress
      className="flex items-center justify-between gap-4 rounded-md bg-surface-hover px-3 py-1.5"
    >
      <p role="status" aria-live="polite" className="text-shimmer min-w-0 truncate text-sm text-ink-2">
        {text}
      </p>
      <ProgressBar pct={null} label={text} className="w-40 shrink-0" />
    </div>
  );
}

/**
 * 结果。**逐项显示**（§九）：一次请求要 PDF+PNG 而 PNG 挂了，PDF 照常在
 * 这里可点，那一行 PNG 说出自己为什么没出来——不许把部分成功报成全部成功。
 */
export function ResultBlock({
  job,
  edited,
  onRetry,
  onReveal,
  currentPpi,
  onLowerDpi,
  onRedrawFonts,
}: {
  job: ExportJob;
  edited: boolean;
  onRetry: () => void;
  /** 对话框此刻的分辨率（作业请求里没带 ppi 时的退路） */
  currentPpi?: number;
  /** 「改用 N dpi 导出」：把对话框分辨率设成 N 并重新导出 */
  onLowerDpi?: (dpi: number) => void;
  /**
   * 「用脚本重画并重新导出」：结果里有 Type 3 留意、且这次导出里有能由脚本重画的 PDF 原件时才给。
   * 画在那条留意下面；点了 = 画布上落一次可撤销的重画，再重新导出
   */
  onRedrawFonts?: () => void;
  /** 在系统文件管理器中显示第一件写出的文件（只在能显示时给）；摘要行上的唯一动作 */
  onReveal?: () => void;
}) {
  useTranslation(["dialogs", "errors"]);
  // 「换个位置导出」：选完新文件夹直接重新导出（同目录重试必败，所以这类失败不给「重试」）
  const picker = useExportLocationPicker(onRetry);
  // 「重新找到这张图」：开重链接对话框；链上了（文档里不再有面板指着那个旧 id）就直接重新导出，
  // 取消 / 保持缺失就什么都不做（再导一次必败）
  const [relinking, setRelinking] = useState<string | null>(null);
  const relinkPending = useClipboardStore((s) => s.pending);
  const relinkOpened = useRef(false);
  useEffect(() => {
    if (!relinking) return;
    if (relinkPending) {
      relinkOpened.current = true;
      return;
    }
    if (!relinkOpened.current) return;
    relinkOpened.current = false;
    const still = useDocumentStore
      .getState()
      .doc.objects.some((o) => o.type === "panel" && o.fileId === relinking);
    setRelinking(null);
    if (!still) onRetry();
  }, [relinking, relinkPending, onRetry]);
  const missingFigure = (job.status === "failed" && !job.outputs.length)
    ? missingSourceFigure(job.error?.code, job.error?.params)
    : null;
  /**
   * 失败的出口（三种结局之二、之三）：位置写不了 → 换个位置；位图太大 → 改用不超上限的最大一档 dpi，
   * 算不出就发送问题反馈；null = 没有专属出口，调用方沿用原来的动作。
   */
  const failureAction = (
    code: string | null | undefined,
    params: Record<string, unknown> | undefined,
  ): ReactNode | null => {
    const missing = missingSourceFigure(code, params);
    if (missing) {
      const panelThere = useDocumentStore
        .getState()
        .doc.objects.some((o) => o.type === "panel" && o.fileId === missing);
      return panelThere ? (
        <Button
          size="sm"
          variant="primary"
          data-export-find-source
          onClick={() => {
            if (requestRelinkSource(missing)) setRelinking(missing);
          }}
        >
          {ex("findMissingSource")}
        </Button>
      ) : (
        <SendReportButton variant="primary" />
      );
    }
    if (isLocationFailure(code)) {
      return (
        <Button size="sm" variant="primary" data-export-change-location onClick={() => void picker.change()}>
          {ex("changeLocationExport")}
        </Button>
      );
    }
    if (code === RASTER_TOO_LARGE) {
      const reqPpi = Number((job.request as { ppi?: unknown } | undefined)?.ppi);
      const now = Number.isFinite(reqPpi) && reqPpi > 0 ? reqPpi : (currentPpi ?? NaN);
      const dpi = onLowerDpi ? largestDpiWithinLimit(params, now, PPI_VALUES.map(Number)) : null;
      return dpi !== null ? (
        <Button size="sm" variant="primary" data-export-lower-dpi={dpi} onClick={() => onLowerDpi!(dpi)}>
          {ex("lowerDpiExport", { dpi })}
        </Button>
      ) : (
        <SendReportButton variant="primary" />
      );
    }
    return null;
  };
  if (job.status === "cancelled") {
    return <Notice tone="neutral">{ex("cancelledNote")}</Notice>;
  }
  if (job.status === "unknown") {
    // 后端重启 / 作业过期。**这与"失败"是两件事**：我们不知道那些文件写出来
    // 没有，所以既不说"已保存到"，也不说"导出失败"
    return (
      <Notice
        tone="warn"
        data-export-job-lost
        action={
          <Button size="sm" onClick={onRetry}>
            {ex("retry")}
          </Button>
        }
      >
        {ex("jobLost")}
      </Notice>
    );
  }
  if (job.status === "failed" && !job.outputs.length) {
    const special = failureAction(job.error?.code, job.error?.params);
    return (
      <>
      <Notice
        tone="danger"
        data-export-failed
        action={
          special ??
          (job.error?.recoverable !== false ? (
            <Button size="sm" onClick={onRetry}>
              {ex("retry")}
            </Button>
          ) : (
            // 没有可执行的修复动作：发送问题反馈就是这张卡的主按钮（开关关着时不渲染）
            <SendReportButton variant="primary" />
          ))
        }
      >
        {missingFigure
          ? ex("missingSourceNote", { name: missingFigure.split(/[\\/]/).pop() ?? missingFigure })
          : translate(`backend.${job.error?.code ?? "export_failed"}`, {
              ns: "errors",
              ...(job.error?.params ?? {}),
              defaultValue: ex("operationFailed", {
                error: job.error?.code ?? "",
              }),
            })}
        {/* 那一次的诊断（T04）：折叠，主按钮仍是重试；key 绑作业，重试出新作业就是新的一份 */}
        {job.job_id && <TaskDiagnostic key={job.job_id} kind="export" refId={job.job_id} />}
        {picker.error && (
          <p data-export-location-error className="mt-1 text-sm text-danger-content">
            {picker.error}
          </p>
        )}
      </Notice>
      {picker.dialog}
      </>
    );
  }
  const savedCount = job.outputs.filter(outputSaved).length;
  const failedCount = job.outputs.length - savedCount;
  // 文件已交付、但服务端重新打开封口文件量出「核验未通过」：投出去之前得知道，所以这一条要上到摘要行；
  // 「未核验」（常态，如像素密度量不了）与「已核验」只在详情里逐个说，不在摘要行里占一格
  const inspectionFailedCount = job.outputs.filter(
    (o) => outputSaved(o) && inspectionState(o.manifest).tone === "failed",
  ).length;
  // 「留意」（Type 3 字体、有脚本的图整张是位图）：文件照常交付，但投稿时可能被退——和核验未通过一样上到摘要行
  const advisoryCount = job.outputs.filter(
    (o) => outputSaved(o) && knownAdvisories(o.manifest).length > 0,
  ).length;
  const warningCount = job.warnings?.length ?? 0;
  // 脚本少了几处修改：拿去运行之前得知道，和核验未通过一样上到摘要行
  const scriptSkippedCount = job.outputs.reduce((n, o) => n + (o.script_report?.skipped.length ?? 0), 0);
  // 一件都没写出来：原因就在摘要行里（用户要的是「为什么」，不该再点开才知道）；有成功的才把失败原因折进详情
  const firstFailure = savedCount === 0 ? job.outputs.find((o) => !outputSaved(o)) : undefined
  // 几件事同时成立时都要说（一句话里合并），不让优先级链吃掉任何一个：核验未通过 / 警告 / SVG 文字转了轮廓 / 导出期间又被编辑过
  const noteParts = [
    firstFailure ? outputFailureReason(firstFailure) : null,
    inspectionFailedCount > 0 ? ex("resultInspectionFailed", { count: inspectionFailedCount }) : null,
    advisoryCount > 0 ? ex("resultAdvisories", { count: advisoryCount }) : null,
    warningCount > 0 ? ex("resultWarnings", { count: warningCount }) : null,
    scriptSkippedCount > 0 ? ex("resultScriptSkipped", { count: scriptSkippedCount }) : null,
    job.outputs.some((o) => outputSaved(o) && svgTextOutlined(o, job)) ? ex("svgTextOutlined") : null,
    edited ? ex("editedDuringExport") : null,
  ].filter((x): x is string => x !== null);
  const note = noteParts.length ? noteParts.join("；") : undefined;
  const clean = failedCount === 0 && !note;
  const project = useProjectStore.getState().project;
  const rawDir = job.export_dir ?? project?.export_dir ?? "exports/";
  const displayDir = exportLocationDisplay(rawDir, project);
  // 摘要一句话 + 至多一个动作；逐个文件、核验、警告、诊断都在默认折叠的「详情」里（detailPlain：不套内层日志灰框、不画无意义的「复制」钮）
  return (
    <>
    <Notice
      tone={failedCount > 0 ? (savedCount > 0 ? "warn" : "danger") : clean ? "ok" : "warn"}
      icon={clean ? Check : undefined}
      detailPlain
      data-export-result
      title={
        failedCount > 0 ? (
          <span data-export-partial-summary>
            {ex("partialSummary", { ok: savedCount, failed: failedCount })}
          </span>
        ) : (
          ex("exportedCount", { count: savedCount })
        )
      }
      detailKey={job.job_id ?? "result"}
      action={
        onReveal ? (
          <Button size="sm" data-export-reveal onClick={onReveal}>
            {ex("showInFolder")}
          </Button>
        ) : firstFailure ? (
          // 一件都没写出来：失败原因就是摘要，出口也在摘要行上
          failureAction(firstFailure.error?.code, firstFailure.error?.params)
        ) : undefined
      }
      detail={
        <div className="flex flex-col gap-2 whitespace-normal font-sans text-sm">
          {edited && <p className="text-warn-content">{ex("editedDuringExport")}</p>}
          <div className="flex flex-col gap-1.5">
            {job.outputs.map((o) => (
              <OutputRow
                key={`${o.format}-${o.name ?? "x"}`}
                out={o}
                dir={job.export_dir ?? ""}
                onRedrawFonts={onRedrawFonts}
              />
            ))}
          </div>
          <p className="text-xs text-ink-3" title={rawDir}>
            <PathSentence sentence={(slot) => ex("savedTo", { dir: slot })} path={displayDir} />
          </p>
          {/* 部分失败 / 每一件产物都失败（此时 outputs 非空，进不了上面的无产物分支）：同一个折叠入口（T04）；全部成功时不出现 */}
          {(job.status === "partial" || job.status === "failed") && job.job_id && (
            <TaskDiagnostic key={job.job_id} kind="export" refId={job.job_id} />
          )}
          {/* 引擎重渲染的警告：图已经出来了，但可能与画布不完全一致
              （元素不存在 = 脚本改过了）。不吞——用户投出去之前得知道 */}
          {!!job.warnings?.length && (
            <div className="flex flex-col gap-0.5 border-t border-border pt-1.5">
              <p className="text-ink-2">{ex("warningsIntro")}</p>
              {exportWarningLines(job).map((line, i) => (
                <p key={`${i}:${line}`} className="break-all text-ink-3">
                  {line}
                </p>
              ))}
            </div>
          )}
        </div>
      }
    >
      {note}
    </Notice>
    {picker.error && (
      <p data-export-location-error className="text-sm text-danger-content">
        {picker.error}
      </p>
    )}
    {picker.dialog}
    </>
  );
}

/** 一件失败产物的原因（后端错误码的本地化文案）；`OutputRow` 的失败行与摘要行共用这一份 */
const outputFailureReason = (o: ExportOutput) =>
  translate(`backend.${o.error?.code ?? "format_failed"}`, {
    ns: "errors",
    ...(o.error?.params ?? {}),
    defaultValue: o.error?.code ?? "",
  });

/** 这一件产物已被后端确认写出（`OutputRow` 画成功行的同一条判据） */
const outputSaved = (o: ExportOutput) => o.status !== "failed" && !!o.name;

/**
 * 这一件 SVG 里的文字**意外地**被画成了轮廓（QA-WIN-08）：后端明确报了才算，没报 = 文字还是文字。
 * 用户自己选了「文字转为轮廓」时这是预期结果，不再另说一句（也不因此把结果算成不干净）。
 */
const svgTextOutlined = (o: ExportOutput, job: ExportJob) =>
  o.format === "svg" && o.manifest?.text_outlined === true && job.request?.svg_outline_text !== true;

/**
 * 这次导出是不是**干净地全部成功**（没有失败的产物、没有核验未通过 / 警告 / 导出期间被编辑过）。
 * 干净时结果不插进对话框（对话框不位移），由浮在它上面的胶囊说一声；任何一条不干净，结果块照旧留在对话框里
 * （`ResultBlock` 的摘要行与这里是同一个判据：`clean = failedCount === 0 && !note`）。
 */
export function exportResultClean(job: ExportJob, edited: boolean): boolean {
  if (job.status !== "done" || edited) return false;
  // 只有桌面壳里胶囊才带得出「在文件夹中显示」：浏览器 / 远程服务器上，产物的打开 / 下载链接只在结果块的
  // `OutputRow` 里——拿掉它用户就取不到文件了（Codex #1466 P1），所以浏览器里照旧显示结果块、对话框也不自动收起
  if (!canRevealInFileManager()) return false;
  const saved = job.outputs.filter(outputSaved);
  if (saved.length === 0 || saved.length !== job.outputs.length) return false;
  if ((job.warnings?.length ?? 0) > 0) return false;
  // 文字转成了轮廓要在回执里说一句（`ResultBlock` 摘要行），所以这种结果不能只剩一个胶囊
  if (saved.some((o) => svgTextOutlined(o, job))) return false;
  // 有「留意」的产物也要留在对话框里说（胶囊装不下那句话）
  if (saved.some((o) => knownAdvisories(o.manifest).length > 0)) return false;
  return !saved.some((o) => inspectionState(o.manifest).tone === "failed");
}

/** 产物大小：小数点跟界面语言走（`formatFixed`），位数与舍入同 `toFixed` */
function formatOutputBytes(n: number): string {
  if (n >= 1024 * 1024) return `${formatFixed(n / (1024 * 1024), 1)} MB`;
  if (n >= 1024) return `${formatFixed(n / 1024, n >= 10 * 1024 ? 0 : 1)} KB`;
  return `${n} B`;
}

function OutputRow({
  out,
  dir,
  onRedrawFonts,
}: {
  out: ExportOutput;
  dir: string;
  onRedrawFonts?: () => void;
}) {
  useTranslation(["dialogs", "errors"]);
  const [revealError, setRevealError] = useState<string | null>(null);
  if (out.status === "failed" || !out.name) {
    return (
      <p className="flex items-start gap-1.5 text-sm text-danger-content">
        <IconSlot>
          <TriangleAlert size={ICON_SIZE.xs} aria-hidden />
        </IconSlot>
        {ex("outputFailed", {
          // 一批里根本没起来的那张没有格式，点名用图名
          format: out.format === "script" ? ".py" : out.format ? out.format.toUpperCase() : (out.name ?? ""),
          reason: outputFailureReason(out),
        })}
      </p>
    );
  }
  const formatTag = out.format === "script" ? "PY" : out.format.toUpperCase();
  const dims =
    out.dimensions.px?.[0] && out.dimensions.px?.[1]
      ? translate("measure.pxSize", {
          w: out.dimensions.px[0],
          h: out.dimensions.px[1],
        })
      : out.dimensions.mm?.[0] && out.dimensions.mm?.[1]
        ? ex("mmSize", {
            w: round1(out.dimensions.mm[0]),
            h: round1(out.dimensions.mm[1]),
          })
        : "";
  const sizeText = typeof out.bytes === "number" && out.bytes > 0 ? formatOutputBytes(out.bytes) : "";
  const meta = [dims, sizeText].filter(Boolean).join(" · ");
  return (
    <div
      data-export-output-row={out.format}
      className="flex flex-col gap-1 rounded-md bg-surface px-2.5 py-1.5 shadow-thumb"
    >
      <div className="flex items-center gap-2">
        <span
          data-export-format-tag
          className="shrink-0 rounded-xs bg-surface-hover px-1.5 py-0.5 font-mono text-xs font-medium text-ink-2"
        >
          {formatTag}
        </span>
        {isDesktop() ? (
          // 桌面里不开浏览器式文件标签页：在系统文件管理器中显示。
          // reveal 失败绝不静默——把完整路径告诉用户
          <button
            type="button"
            onClick={() => {
              if (!dir) return;
              void revealExportedFile(dir, out.name!).then((ok) => {
                if (!ok)
                  setRevealError(
                    ex("revealFailed", { path: `${dir}/${out.name}` }),
                  );
              });
            }}
            className="min-w-0 flex-1 rounded-md text-left font-mono text-sm text-ink outline-none hover:underline focus-visible:focus-ring"
          >
            <MiddleEllipsis text={out.name!} />
          </button>
        ) : (
          // 后端回的是裸路径 /exports/<name>，必须过 apiUrl() 补 pj：`<a>` 加不了
          // 请求头，不带 pj 时后端落到**默认项目**的导出目录
          <a
            href={apiUrl(out.url ?? "")}
            target="_blank"
            rel="noreferrer"
            className="min-w-0 flex-1 font-mono text-sm text-ink hover:underline"
          >
            <MiddleEllipsis text={out.name ?? ""} />
          </a>
        )}
        {meta && (
          <span data-export-output-meta className="ml-auto shrink-0 text-xs tabular-nums text-ink-3">
            {meta}
          </span>
        )}
      </div>
      {out.script_report ? (
        <ScriptSkipped report={out.script_report} />
      ) : (
        <InspectionLine manifest={out.manifest} onRedrawFonts={onRedrawFonts} />
      )}
      {revealError && <p className="text-sm text-danger-content">{revealError}</p>}
    </div>
  );
}

/** 修改后的 .py 里少了哪几处（ADR 0171）。全写进去了什么都不说 */
function ScriptSkipped({ report }: { report: ExportScriptReport }) {
  useTranslation("dialogs");
  if (report.skipped.length === 0) return null;
  const names = [...new Set(report.skipped.map((s) => s.label || s.gid))];
  return (
    <p data-export-script-report className="type-caption">
      {ex("scriptSkipped", { items: names.slice(0, 6).join("、") })}
    </p>
  );
}

/**
 * 这一件产物核验没过（ADR 0068）：standard 政策下文件照样交付了，用户投出去之前得知道。
 * 解读只有 `lib/artifactInspection.inspectionState()` 一份。核验过、没核验都不画：用户不需要理解这些，
 * 「未核验不显示绿」照样成立（2026-11-06 用户：用户不需要理解的东西不用放上去）。
 *
 * 成品字号（ADR 0203）是唯一带数的一项：失败时它在这一行里说「最小的字多小、规范要多少」，不再只报名字
 * （`textSizeNote()`）；它的 unknown 与别的 unknown 一样不说。
 * 「留意」（`manifest.advisories`，T-004）在同一行下面用警示色说：不是失败，但投稿前得知道。
 */
function InspectionLine({
  manifest,
  onRedrawFonts,
}: {
  manifest: ExportOutput["manifest"];
  onRedrawFonts?: () => void;
}) {
  useTranslation("dialogs");
  const state = inspectionState(manifest);
  const advisories = knownAdvisories(manifest);
  if (state.tone !== "failed" && advisories.length === 0) return null;
  const sizeNote = textSizeNote(manifest);
  const named = sizeNote ? state.failed.filter((k) => k !== "text_size") : state.failed;
  const parts = [
    named.length
      ? ex("inspection.failedItems", {
          items: named.map((k) => ex(`inspection.check.${k}`, { defaultValue: k })).join("、"),
        })
      : null,
    sizeNote ? ex("inspection.textSizeBelow", { min: sizeNote.min, floor: sizeNote.floor }) : null,
  ].filter((x): x is string => x !== null);
  return (
    <>
      {state.tone === "failed" && (
        <p
          data-inspection="failed"
          className="flex items-start gap-1 text-sm text-danger-content"
        >
          {/* 形状也分等级（`lib/validationText` 的 SEVERITY_ICON：要改 = 八角、需留意 = 三角），不只靠颜色 */}
          <IconSlot>
            <OctagonAlert size={ICON_SIZE.sm} aria-hidden />
          </IconSlot>
          {parts.join("；")}
        </p>
      )}
      {/* 留意（不是失败）：投稿时可能被退，或者有更好的做法——说清楚是哪几个字体 / 哪几张图 */}
      {advisories.map((a) => (
        <Fragment key={a.code}>
          <p
            data-inspection-advisory={a.code}
            className="flex items-start gap-1 text-sm text-warn-content"
          >
            <IconSlot>
              <TriangleAlert size={ICON_SIZE.sm} aria-hidden />
            </IconSlot>
            {ex(`inspection.advisory.${a.code}`, {
              fonts: (a.fonts ?? []).join("、"),
              panels: (a.panels ?? []).map((id) => id.split(/[\\/]/).pop() || id).join("、"),
            })}
          </p>
          {/* 用了 Type 3：有脚本的 PDF 原件能就地换成脚本重画再导一次——与画布角标同一步，不用回画布找 */}
          {a.code === "type3_fonts" && onRedrawFonts && (
            <div className="pl-5">
              <Button size="sm" data-export-redraw-fonts onClick={onRedrawFonts}>
                {ex("redrawFontsExport")}
              </Button>
            </div>
          )}
        </Fragment>
      ))}
    </>
  );
}

/**
 * 一种输出格式：普通复选框 + 名字。格式是多选，所以就用复选框的语法，不做成
 * 大卡片。说明（矢量 / 位图 …）进 `title`；禁用的**原因**由调用方写成可见文字，
 * 这里只用 `describedBy` 把它接上——一个灰掉的复选框解释不了自己。
 */
/**
 * 对话框里唯一的一种行（2026-09-15 打磨批次 D）：标签列 80px 在左、控件在右、行高 28。
 * 没有标签的行（说明、清单、确认框）第一列留空，内容与上面的控件同一条竖线。
 */
function FormatCheck({
  checked,
  onChange,
  format,
  hint,
  disabled = false,
  describedBy,
  flagged = false,
}: {
  checked: boolean;
  onChange: () => void;
  format: ExportFormat | "py" | "r";
  hint: string;
  disabled?: boolean;
  /** 禁用原因那段可见文字的 id */
  describedBy?: string;
  /** 期刊没列出这种格式：名字右上角一个小圆点，原因在气泡里（不禁用） */
  flagged?: boolean;
}) {
  // 说明走应用自己的气泡（`Tip`），不用原生 `title`：灰掉的 `<input>` 不派发指针事件，停在复选框上原生提示永远不出，
  // 而「为什么灰」恰恰是灰掉时最要紧的那句。禁用时复选框不吃指针，悬停落到整行 label 上
  return (
    <Tip label={hint} side="top" tone="light">
      <label
        data-export-format={format}
        data-export-format-hint={hint}
        aria-disabled={disabled || undefined}
        className={cn(
          "flex min-h-7 items-center gap-2 font-medium",
          disabled ? "cursor-not-allowed text-ink-faint" : "text-ink",
        )}
      >
        <Checkbox
          checked={checked}
          onChange={onChange}
          disabled={disabled}
          aria-describedby={describedBy}
          className={disabled ? "pointer-events-none" : undefined}
        />
        {/* 期刊没列出：名字右上角一个小圆点（六格均分一行，放不下一枚图标），原因在气泡里 */}
        <span className="relative">
          {format.toUpperCase()}
          {flagged && (
            <span
              data-export-format-journal-unlisted
              aria-hidden
              className="absolute -right-1.5 top-0.5 size-1 rounded-full bg-ink-3"
            />
          )}
        </span>
      </label>
    </Tip>
  );
}

/** 导出对话框左下的「投稿核对…」（高级功能 `submission-pack`，ADR 0216 §一）。授权入口不出现（没有可买的东西）时不画 */
function SubmitCheckEntry({ onOpen }: { onOpen: () => void }) {
  const status = useLicenseStore((s) => s.status);
  if (!licenseVisible(status)) return null;
  return (
    <PremiumLock
      feature="submission-pack"
      side="top"
      align="start"
      tip={translate("submissionCheck.lockTip", { ns: "dialogs", pro: PRO_NAME })}
    >
      <Button
        variant="ghost"
        size="lg"
        data-submit-entry
        onClick={() => {
          onOpen();
          openSubmitDialog("export");
        }}
      >
        <BookOpen size={ICON_SIZE.sm} />
        {translate("submissionCheck.entry", { ns: "dialogs" })}
      </Button>
    </PremiumLock>
  );
}

/** 画布上这张图的呈现（所见即所得，ADR 0028 §6）：字段名与 `PanelObject` 相同；都没有 → undefined（DOM 与从前逐字节相同） */
type PanelLook = Pick<PanelObject, "crop" | "rotation" | "flipH" | "flipV" | "opacity">;

function panelLookOf(panel: PanelObject | null | undefined, spec: OriginalOutputSpec | null): PanelLook | undefined {
  if (!panel) return undefined;
  const crop = originalExportCrop(panel, spec);
  const rotation = panelRotation(panel);
  const faded = panel.opacity != null && panel.opacity < 1;
  if (!crop && !rotation && !panel.flipH && !panel.flipV && !faded) return undefined;
  return { crop, rotation, flipH: panel.flipH, flipV: panel.flipV, opacity: faded ? panel.opacity : undefined };
}

/** 舞台宽度（导出框宽）→ 整图（未裁剪、未旋转）宽度的倍数：取图换档用 */
function lookFullWidthFactor(look: PanelLook, ratio: number): number {
  return panelContentLayout({ ...look, w: 1, h: 1 / ratio }).image.width;
}

/**
 * 按画布那样画一张图（与 `PanelView` 同一套几何）：外框 = 导出框（`overflow-hidden`）；内容框（未旋转）居中、
 * 先翻转后旋转（`panelTransformCss`，画布同一份）；内容框里整图按未裁剪尺寸摆放，只露裁剪那块。
 */
function LookFrame({
  look,
  ratio,
  className,
  style,
  children,
}: {
  look: PanelLook;
  /** 外框（导出框）宽高比 */
  ratio: number;
  className?: string;
  style?: React.CSSProperties;
  children: React.ReactNode;
}) {
  const { content, image } = panelContentLayout({ ...look, w: ratio, h: 1 });
  return (
    <span className={cn("relative overflow-hidden", className)} style={style} data-export-thumb-look>
      <span
        className="absolute block"
        style={{
          left: "50%",
          top: "50%",
          // 转 90° 时内容框的宽 = 外框高 = 外框宽 / ratio（百分比宽高都相对外框的宽 / 高）
          width: `${(content.width / ratio) * 100}%`,
          height: `${content.height * 100}%`,
          transform: ["translate(-50%, -50%)", panelTransformCss(panelContentTransform(look))].filter(Boolean).join(" "),
          opacity: look.opacity,
          overflow: "hidden",
        }}
      >
        <span
          className="absolute block"
          style={
            look.crop
              ? {
                  width: `${(image.width / content.width) * 100}%`,
                  height: `${(image.height / content.height) * 100}%`,
                  left: `${(image.left / content.width) * 100}%`,
                  top: `${(image.top / content.height) * 100}%`,
                }
              : { inset: 0 }
          }
          data-export-thumb-crop={look.crop ? "" : undefined}
        >
          {children}
        </span>
      </span>
    </span>
  );
}
