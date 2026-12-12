/**
 * 舞台镜头的取景计算（ADR 0229 §1「取景规则」）：纯函数，只按画框尺寸与舞台上报的真实矩形算，不读 DOM。
 * `StageFrame` 用它定镜头与舞台视口；单测在 `stageCamera.test.ts`。
 *
 * 规则：
 * - 每一组镜头有一块「主角区域」，主角永远完整入画；画面的边只落在面板边界或窗口自己的边上。
 * - 缩放在 [0.85, 1] 之间：画框大了不放大，多出来的宽度交给真窗口（视口变宽，真布局露出更多画布 / 抽屉）；
 *   画框小了不缩到 0.85 以下，而是让真窗口的视口变窄。
 * - 第 1 站（开场 / 数据）：主角 = 左轨 + 抽屉 + 画布，右栏整个出画；画面左、上两边是窗口自己的边，右边落在右栏左边界。
 * - 出图站（含按下「使用此图」那一拍）：只留工作面板——左边落在左轨右边界（左轨出画）、上边落在顶栏下沿（顶栏出画），
 *   上边落在画布标签行下沿（顶栏、标签行出画），右边落在右栏左边界（12-03 晚减量：这一站一眼只看「选中的那张大图 + 下面一排备选图」）。
 * - 精修 → 助手 → 导出 → 收尾：主角 = 画布 + 右栏；左边落在左轨右边界（左轨出画），上边落在顶栏下沿（顶栏出画），
 *   右边是窗口右缘。这一组共用同一个视口宽度，镜头框不动，画布上的图位置、大小也不变（舞台按同一个框摆图）。
 * - 导出对话框：沿用精修那一组的视口（不重排），镜头只平移到对话框居中；只有画框太窄、对话框装不下时才收窄视口。
 */
import type { Box } from '@/onboardingStage/protocol'

/** 真工作台在 1280 宽时的基准布局：右栏（含右侧 8px 留边）宽 368，左轨宽 72，顶栏高 44 */
export const BASE_W = 1280
export const INSP_W = 368
export const RAIL_W = 72
export const TOPBAR_H = 44
/** 画布标签行（`CanvasTabs`，h-11 含底边线）：出图站镜头的上边落在它的下沿 */
export const TABS_H = 44
/** 精修那一组画布的最小宽度（虚拟像素）：路径胶囊（最长约 420）与缩放比例（约 80）各自完整、互不相撞 */
export const MIN_CANVAS = 620
/** 缩放下限：正文 13px × 0.85 ≈ 11px。画面不够时不再继续缩小，而是让舞台里的真窗口换一个更窄的视口（真布局自己重排） */
export const MIN_S = 0.85
/** 对话框装不下时的缩放下限：正文 13px × 0.7 ≈ 9px、表单里的 12px ≈ 8.4px，再小就读不清；低于它就收窄真窗口（真对话框随之变窄） */
export const FIT_MIN = 0.7
/** 导出对话框镜头：对话框四周在屏幕上至少留这么宽（px） */
export const DIALOG_GAP = 24

/** 每一站镜头对准哪里 */
export type StageCamera = 'overview' | 'data' | 'figure' | 'press' | 'refine' | 'topbar' | 'dialog' | 'export' | 'preview'
export const STAGE_CAMERAS: readonly StageCamera[] = ['overview', 'data', 'figure', 'press', 'refine', 'topbar', 'dialog', 'export', 'preview']

export interface Cam {
  /** 缩放 */
  s: number
  /** 画面左上角在真窗口里的位置（虚拟坐标） */
  x: number
  y: number
  /** 真窗口的视口宽度 */
  vw: number
}

const clampS = (v: number) => Math.max(MIN_S, Math.min(1, v))

export const isDialogCamera = (cam: StageCamera): boolean => cam === 'dialog' || cam === 'export' || cam === 'preview'

export function cameraFor(cam: StageCamera, clipW: number, clipH = 0, dialog?: Box | null): Cam {
  // 精修那一组：画面 = [左轨右边界, 窗口右缘]
  // 画布至少留 MIN_CANVAS 宽：画布顶部居中的路径胶囊和右上角的缩放比例才不相撞。画框太窄时宁可再缩小一点（左边界往左让）
  const sR = Math.min(clampS(clipW / (BASE_W - RAIL_W)), clipW / (MIN_CANVAS + INSP_W))
  const vwR = Math.round(clipW / sR + RAIL_W)
  if (cam === 'refine') return { s: sR, x: RAIL_W, y: TOPBAR_H, vw: vwR }
  // 导出站第一拍：同一个视口，镜头稍微拉远、上移，整条顶栏（左边的品牌与项目、右上角那颗真「导出」按钮）完整入画；
  // 窗口左上角就落在画框左上角（画框自己的暖色留白已经让开了四周），向右、向下出血——不再在画框里再留一圈 24 的桌面，
  // 那会在画框圆角里再套一个窗口圆角，看起来是两层边框（12-07 beta 上手反馈）
  if (cam === 'topbar') {
    return { s: Math.min(sR, clipW / vwR), x: 0, y: 0, vw: vwR }
  }
  if (isDialogCamera(cam)) {
    // 导出对话框（含收尾的版面预览）：沿用精修那一组的视口（不重排、不淡出淡入），整只对话框连四周 24 的遮罩完整入画、居中；
    // 缩放 = min(1, 宽能放下, 高能放下)。舞台报上来了对话框的真位置就用真位置，否则按真组件的规则估一个
    const H = clipH > 0 ? clipH / sR + TOPBAR_H : 0
    const w = dialog?.w ?? Math.min(1040, vwR - 32)
    const h = dialog?.h ?? 720
    const d = dialog ?? { x: (vwR - w) / 2, y: Math.max(0, (H - h) / 2), w, h }
    // 四周留白按**屏幕上**的 DIALOG_GAP 算（以前按虚拟坐标 24，缩到 0.7 时屏幕上只剩约 11px，对话框贴着画框边，12-07 beta 上手反馈）
    const s = Math.min(1, (clipW - 2 * DIALOG_GAP) / d.w, clipH > 0 ? (clipH - 2 * DIALOG_GAP) / d.h : 1)
    // 放不放得下按**精修那一组视口里**对话框的宽度判（真组件规则：min(1040, 视口 − 32)），不按此刻报上来的宽度：
    // 收窄视口后对话框跟着变窄、按它判又「放得下」→ 换回宽视口 → 又放不下，镜头会在两档之间来回跳、舞台一直遮着
    const wAtR = Math.min(1040, vwR - 32)
    const fitsAtR = Math.min(1, (clipW - 2 * DIALOG_GAP) / wAtR, clipH > 0 ? (clipH - 2 * DIALOG_GAP) / d.h : 1) >= FIT_MIN
    if (fitsAtR) return { s, x: Math.round(d.x + d.w / 2 - clipW / s / 2), y: Math.round(d.y + d.h / 2 - (clipH > 0 ? clipH / s : 0) / 2), vw: vwR }
    // 画框太窄（约 1100 宽以下）：缩到下限仍放不下，就收窄真窗口，真对话框跟着变窄（这一拍会有一次淡出淡入的换视口）。
    // 真对话框离视口左右各 16（虚拟）：视口宽让对话框在屏幕上正好占 clipW − 2 × DIALOG_GAP，镜头左移让左右留白相等
    const vw = Math.round((clipW - 2 * DIALOG_GAP) / FIT_MIN + 32)
    return { s: FIT_MIN, x: Math.round(16 - DIALOG_GAP / FIT_MIN), y: Math.round(Math.max(0, (H - h) / 2 + h / 2 - (clipH > 0 ? clipH / FIT_MIN : 0) / 2)), vw }
  }
  // 出图站：画面 = [左轨右边界, 右栏左边界] × [标签行下沿, …]
  if (cam === 'figure' || cam === 'press') {
    const s = clampS(clipW / (BASE_W - INSP_W - RAIL_W))
    return { s, x: RAIL_W, y: TOPBAR_H + TABS_H, vw: Math.round(clipW / s + RAIL_W + INSP_W) }
  }
  // 第 1 站：画面 = [窗口左缘, 右栏左边界]
  const s = clampS(clipW / (BASE_W - INSP_W))
  return { s, x: 0, y: 0, vw: Math.round(clipW / s + INSP_W) }
}

/**
 * 窗口高度：精修那一组（精修 / 上移让出顶栏 / 导出对话框 / 收尾样张）共用一个高度 = 画面高 / sR + 顶栏高，组内换镜头不改窗口尺寸、不重排；
 * 第 1–2 站按自己的缩放算
 */
export function windowHeight(view: Cam, clipW: number, clipH: number): number {
  const r = cameraFor('refine', clipW)
  // 第 1–2 站：窗口正好等于画面高 + 画面上沿以上那一截（左轨最下面的「设置」、抽屉最后一行都在画面里，不向下出血）
  if (view.vw !== r.vw) return Math.ceil(clipH / view.s + view.y)
  return Math.ceil(clipH / r.s + TOPBAR_H)
}

/** 对话框位置量化到 8px：对话框里的小变化（结果行出现、按钮状态）不让镜头抖 */
export function quantizeBox(p: Box | null | undefined): Box | null {
  if (!p) return null
  const q = (v: number) => Math.round(v / 8) * 8
  return { x: q(p.x), y: q(p.y), w: q(p.w), h: q(p.h) }
}

/** 站间移动：一条曲线、一个时长档（620ms）；路程短的按比例缩短（不短于 300ms）；拖窗口（画框尺寸变了）时 180ms 跟随 */
export const MOVE_MS = 620
export function moveDuration(prev: { cam: Cam; w: number; h: number } | null, cam: Cam, size: { w: number; h: number }): number {
  if (!prev) return MOVE_MS
  if (prev.w !== size.w || prev.h !== size.h) return 180
  const dist = Math.max(Math.abs(prev.cam.x * prev.cam.s - cam.x * cam.s), Math.abs(prev.cam.y * prev.cam.s - cam.y * cam.s), Math.abs(prev.cam.s - cam.s) * size.w)
  return Math.round(Math.max(300, Math.min(MOVE_MS, 300 + dist * 0.8)))
}

/**
 * 外层换组时舞台窗口最多遮多久（毫秒）：舞台一直不报「这一刻放好了」时的兜底露出。
 * 慢机器 / 共享 CI 上舞台要等右栏展开、可视区变化之后才量得出最终取景；上限到得太早，露出时还是画布自己「适应」的那一档
 * （184%），随后落定再缩一次（142%）——合并组 run 47776428877（posix-e2e chromium）。原先 1.6 s，CPU 降速 12 倍的本机可复现；
 * 抬到 4 s：舞台真的不报时空白最多 4 s（遮着的是画框底色），换来取景一次到位。
 */
export const SWAP_MAX_MS = 4000
