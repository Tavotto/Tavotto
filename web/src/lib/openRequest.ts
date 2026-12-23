/**
 * 交接请求：外部程序（Codex 插件、`tavotto open`、编辑器、别的 Agent）把一张
 * 刚画好的图送进来时，前端要做的三件事——切到那个项目、**打开那张图**
 * （进快速编辑工作区，Prompt 09）、选中它。
 *
 * 两条入口共用这一份实现，**语义必须完全一样**：
 *   * 浏览器模式 / 桌面首启：地址栏 `?open=<stem>`（项目已由后端 `--figures`
 *     或 `?pj=` 认领），落地形状的唯一出处是
 *     `src/tavotto/engine/handoff.py` 的 `browser_url()`；
 *   * 桌面二次交接：Tauri 事件 `tavotto:open`（带 project + stem）——单实例插件
 *     把第二次启动的 argv 转发给已经在跑的窗口，后端一套进程不动。
 *
 * 三条纪律：
 *  1. **同一个项目绝不调 projectStore.open**：那条路会 switchDocument 成空白
 *     文档，用户正在排的版当场没了。同项目只重扫素材。
 *  2. **必须重扫素材**：交接的图是刚刚才写到磁盘上的，运行中的实例手里那份
 *     panels 是旧的，不重扫就是「打开了，但说找不到这张图」。
 *  3. **找不到就说找不到**：绝不退而求其次选中别的面板——用户要的是那一张。
 */
import { msg } from '@/i18n'
import { captureProjectEpoch, type ProjectEpochGuard } from '@/lib/projectEpoch'
import { whenDocumentSettledForEntry } from '@/store/documentRestore'
import { findFigurePanel, openFastEdit } from '@/store/workspace'
import { pendingPanelLoad, useAssetStore } from '@/store/assetStore'
import { retryOrFeedback } from '@/store/failureExit'
import { useFigurePickerStore } from '@/store/figurePickerStore'
import { useNativeSessionStore } from '@/store/nativeSessionStore'
import { useProjectStore } from '@/store/projectStore'
import { exactPanelRender, renderKeyOf, useRenderStore } from '@/store/renderStore'
import { useRuntimeAssetStore } from '@/store/runtimeAssetStore'
import { useScriptRunStore, whenScriptIdle } from '@/store/scriptRunStore'
import { statusActionShown, type StatusAction, useUiStore } from '@/store/uiStore'
import { backendErrorText, postHandoffDisplayAck } from '@/lib/api'
import type { CapturedFigureDescriptor, HandoffDisplayAck, PanelInfo, PanelsResponse, RuntimeAssetInfo } from '@/lib/api'
import { panelStemOf } from '@/lib/panelStem'

// 「这个磁盘文件属于哪张图」的判据只在 `lib/panelStem.ts`；这里转出给老的 import 路径
export { panelStemOf, panelStemOfFileId, stemOf } from '@/lib/panelStem'

export interface OpenRequest {
  /** 图库目录绝对路径；桌面事件才有，URL 形态下项目由后端认领 */
  project?: string | null
  /** 产物文件名主干（Fig1_kinetics）——注册表与引擎认的就是它。
   *  可以没有：`tavotto open <目录>` 是「把这个图库打开」，不指定面板。 */
  stem?: string | null
  /** 多 Figure 交接：脚本的项目相对路径（`tavotto open` 的 `?pick=` /
   *  `--pick-script`）。不静默选第一张——打开 Figure 选择器让用户挑。 */
  pick?: string | null
  /** `tavotto run` 的一次性交接 ID（ADR 0021 §4）。**不透明串，不是凭据**
   *  ——token 与端口都在那份 0600 的 descriptor 里，这边只拿得到 ID。
   *  与 stem / pick **不互斥**：那两个说"打开哪张图"，这个说"有一条 native
   *  会话在等你确认"。 */
  native?: string | null
}

export type OpenOutcome =
  | 'placed'           // 面板已加入画布并选中
  | 'selected'         // 画布上本来就有，只是选中
  | 'picker'           // 多 Figure：已打开 Figure 选择器
  | 'runtime-uncached' // 运行时图已登记但还没有预览：提示带「运行」
  | 'project-only'     // 只交接了项目，没指定面板
  | 'native-pending'   // `tavotto run` 的确认已排队，没有别的面板要落
  | 'missing'          // 项目里找不到这个 stem
  | 'deferred'         // 上次的排版没恢复好 / 项目已切换：这张图没有放进文档（图仍在素材库里）
  | 'no-project'       // 没有项目可落
  | 'failed'

function findByStem(panels: PanelInfo[], stem: string): PanelInfo | undefined {
  // 同一张图的 PDF 与 PNG 可能同时在（写回会两个载体一起更新）：矢量优先，
  // 它才是能进图内编辑、能导出真矢量的那一份。「同一张图」按 `panelStemOf`——同脚本里另一张图写的
  // `panel.pdf`（stem `panel-2`）不是 `?open=panel` 要的那张。
  const hits = panels.filter((p) => panelStemOf(p) === stem)
  return hits.find((p) => p.kind === 'pdf') ?? hits[0]
}

const norm = (p: string) => p.replace(/[/\\]+$/, '')

/**
 * 地址栏里的 `?open=<stem>`。认下之后立刻抹掉——项目与面板归属都在应用状态里，
 * 地址栏留着它只会在用户之后自己换项目时变成一个撒谎的 URL（与 lib/session.ts
 * 处理 `?pj=` 的理由完全一样）。
 */
export function readOpenRequestFromUrl(): OpenRequest | null {
  try {
    const params = new URLSearchParams(window.location.search)
    const stem = params.get('open')
    const pick = params.get('pick')
    // `?native=` 是 `tavotto run` 首启这一条路（壳的 `landing_query`）。
    // 二次交接走 `tavotto:open` 事件——两条都必须带它，漏掉哪一条，那一条
    // 上的 CLI 就一直挂在「Waiting for Tavotto desktop…」上直到超时。
    const native = params.get('native')
    if (!stem && !pick && !native) return null
    const url = new URL(window.location.href)
    url.searchParams.delete('open')
    url.searchParams.delete('pick')
    url.searchParams.delete('native')
    window.history.replaceState(null, '', url.pathname + url.search + url.hash)
    // stem 定得下来一张就不需要选择器（后端生产侧本来就互斥，这里同语义）；
    // native 与它们不互斥，单独带上
    return { ...(stem ? { stem } : pick ? { pick } : {}), ...(native ? { native } : {}) }
  } catch {
    return null
  }
}

/**
 * 地址栏 `?open=` 的交接**整个页面生命周期只认一次**。读 URL 有副作用（认下就抹掉），所以不能放在组件渲染里读：
 * StrictMode 的双渲染会把第一次读到的丢掉（第二次 URL 已经被抹）。这里在 effect 里认领，用模块级记号——
 * 双挂载 / 项目切换后 `phase` 再次变化都不会重放，也不会丢。**不按脚本名去重**：合法的第二次交接走
 * `tavotto:open` 事件，各自独立（落图本身对「文档里已有这张图」幂等，重复的同一张只会聚焦）。
 */
let urlClaim: OpenRequest | null | undefined

export function claimUrlOpenRequest(): OpenRequest | null {
  if (urlClaim === undefined) urlClaim = readOpenRequestFromUrl()
  const req = urlClaim
  urlClaim = null
  return req
}

/** 仅给用例：忘掉「已经认领过」（真实的页面重载是模块重新求值） */
export function resetUrlOpenRequestClaimForTests(): void {
  urlClaim = undefined
}

/**
 * 交接落地：打开这张图（进快速编辑工作区）。
 *
 * **不再自己拼「有就选中、没有就 addPanel」**——那份判据在
 * `store/workspace.ts` 里只有一处（`findFigurePanel` + `openFastEdit`）。
 * 这里只负责把结果翻译成交接的出参：文档里本来就有 = `selected`，
 * 这次才落进来 = `placed`。
 */
function landFigure(fileId: string): OpenOutcome {
  const existed = findFigurePanel(fileId) != null
  const outcome = openFastEdit(fileId)
  if (outcome === 'deferred') return 'deferred'
  return outcome === 'missing' ? 'missing' : existed ? 'selected' : 'placed'
}

/**
 * 重复交接命中已显示的面板（只选中、不会触发 `/api/engine/render`）：把这张图**此刻的渲染状态**回给后端，
 * 否则 CLI 在结论表里等不到 `since` 之后的新结论，白等满预算再报 `unverified/timeout`（#1154）。
 *
 *   * 正在渲染 / 还没渲染过：不发——那次渲染自己会记结论，别抢在它前面下一个「未验证」；
 *   * 渲染失败：`failed` + 稳定 code；**但 `stale` 的错误不发**——`markStale` 故意保留 `status: 'error'` 直到替换渲染开始，
 *     那是上一版的结论；后端只取 since 之后的第一条，抢发一个旧失败就把随后修好的成功渲染挡死；
 *   * 这一版的精确渲染（`exactPanelRender`，与 overrides 对得上、没过期）：`ok` + manifest 元素数；
 *   * 其余（有渲染但过期 / 不是这一版）：`displayed`，后端记 `unverified/already_displayed`。
 * `verified` 与 `registry_match` 都不在这里判：后端自己查注册表、`summarize` 是唯一判据。
 */
function ackRepeatHandoff(fileId: string): void {
  const found = findFigurePanel(fileId)
  if (!found) return
  const state = useRenderStore.getState()
  const own = state.byKey[renderKeyOf(found.panel)]
  if (!own || own.status === 'rendering' || own.status === 'idle') return
  let ack: HandoffDisplayAck
  if (own.status === 'error') {
    if (own.stale) return
    ack = { id: fileId, status: 'failed', code: own.code || 'render_failed' }
  } else {
    const exact = exactPanelRender(state, found.panel)
    ack = exact?.manifest
      ? { id: fileId, status: 'ok', manifest_elements: exact.manifest.elements.length }
      : { id: fileId, status: 'displayed' }
  }
  void postHandoffDisplayAck(ack)
}

/** 「还没运行过」那条提示的主人：点「运行」先收掉自己那一条 */
const RUNTIME_RUN_OWNER = 'handoff.runtimeNeedsRun'

async function whenAssetsSettledForEntry(target: ProjectEpochGuard) {
  // 落图和 Figure 选择器都等文档恢复。来回切到同一项目也算换代。
  let verdict = target.still() ? await whenDocumentSettledForEntry(target.pj) : 'superseded'
  // 首次请求期间可能已经收到了变更。只等待现有补问，绝不按旧文件名落图。
  while (verdict === 'ready' && target.still()) {
    const disk = pendingPanelLoad()
    const runtime = useRuntimeAssetStore.getState()
    if (!disk && !runtime.assetsLoading) break
    await Promise.all([disk, runtime.assetsLoading && runtime.loadAssets()])
    if (!target.still()) break
    verdict = await whenDocumentSettledForEntry(target.pj)
  }
  return verdict
}

function assetReadFailed(): boolean {
  return useAssetStore.getState().error !== null || useRuntimeAssetStore.getState().assetsError !== null
}

// 提示退场时旧按钮还留在 DOM，且下一次交接可能复用同一个 owner。
function currentAction(still: () => boolean, action?: StatusAction): StatusAction | undefined {
  if (!action) return
  // 提示可能被后来的状态挤到旁边那一槽，两槽都算「还在」（`statusActionShown`）
  const guarded: StatusAction = {
    ...action,
    run: () => {
      if (still() && statusActionShown(guarded)) action.run()
    },
  }
  return guarded
}

function retryAssetRead(still: () => boolean, attempt: number, run: (next: number) => unknown) {
  const owner = 'handoff.assetRead'
  useUiStore.getState().setStatus(msg('assets.loadFailed', undefined, 'workspace'), 'error', {
    owner,
    action: currentAction(still, retryOrFeedback({ owner, attempt, run })),
  })
}

/**
 * 「运行」只认产生按钮的那次交接、点下时启动的脚本和它实际产出的图。
 * 失败、取消和确认门都留给脚本卡片，不能用碰巧同名的磁盘文件补位。
 */
async function runThenLand(asset: RuntimeAssetInfo, target: ProjectEpochGuard): Promise<void> {
  const epoch = useScriptRunStore.getState().epoch
  const stale = () => !target.still() || useScriptRunStore.getState().epoch !== epoch
  const current = () => useScriptRunStore.getState().byScript[asset.script]
  // 同脚本正忙（别的配置在跑）时 run() 是 no-op：先等它离开忙态，再提交这一份。
  await whenScriptIdle(asset.script)
  if (stale()) return
  const config = asset.run_config ?? null
  const before = current()?.gen
  const running = useScriptRunStore.getState().run(asset.script, config)
  const mine = current()?.gen
  await running
  if (stale() || mine === before) return
  await whenScriptIdle(asset.script)
  const result = current()
  if (stale() || !result || result.gen !== mine || result.runConfig !== config) return
  const output = (result.phase === 'captured_one' || result.phase === 'captured_many')
    && result.descriptors.find(d => d.asset_id === asset.id)
  if (!output) {
    useUiStore.setState({ leftTab: 'assets', leftOpen: true })
    return
  }

  const still = () => !stale() && current()?.gen === mine
  await landRunResult(output, target, still)
}

// 不复用运行前的快照。这里的自动补问与手动重试都只刷新素材清单，绝不重放脚本。
async function landRunResult(
  output: CapturedFigureDescriptor, target: ProjectEpochGuard, still: () => boolean, attempt = 0,
) {
  await Promise.all([useAssetStore.getState().load(), useRuntimeAssetStore.getState().loadAssets('refresh')])
  if (!still()) return
  // 早于脚本完成的读取可能已经在路上。原件缺席且没有描述符时，只再取一次清单。
  const runtimeId = () => useRuntimeAssetStore.getState().assets?.find(a =>
    a.id === output.asset_id && a.descriptor?.asset_id === output.asset_id
    && a.descriptor.source_fingerprint === output.source_fingerprint,
  )?.id
  if (!output.original_artifact && !runtimeId() && !assetReadFailed()) {
    await useRuntimeAssetStore.getState().loadAssets()
    if (!still()) return
  }
  const verdict = await whenAssetsSettledForEntry(target)
  if (!still() || verdict !== 'ready') return
  // savefig 的原件由后端按实际写出的格式判定。不能把本次的 PNG 换成旧 PDF。
  const original = output.original_artifact
  const landId = runtimeId() ?? (original ? useAssetStore.getState().byId[original]?.id : undefined)
  if (assetReadFailed()) {
    useUiStore.setState({ leftTab: 'assets', leftOpen: true })
    retryAssetRead(still, attempt, next => landRunResult(output, target, still, next))
    return
  }
  const ui = useUiStore.getState()
  const landed = landId ? landFigure(landId) : 'missing'
  if (!landId || landed === 'missing') {
    useUiStore.setState({ leftTab: 'assets', leftOpen: true })
    ui.setStatus(msg('handoff.panelMissing', { stem: output.stem }, 'project'), 'error')
    return
  }
  if (landed === 'deferred') return
  ui.setStatus(msg(landed === 'selected' ? 'handoff.located' : 'handoff.added', { name: output.stem }, 'project'), 'done')
  if (landed === 'selected') ackRepeatHandoff(landId)
}

/** 执行一次交接。返回值给测试与调用方看，用户看到的是选中的面板或一条 toast。 */
export function applyOpenRequest(req: OpenRequest): Promise<OpenOutcome> {
  return resolveOpenRequest(req)
}

// 工作台挂载时项目已就绪。先认领 URL，再向这个项目发起新扫描，工作台和
// URL 交接等同一份结果。后来的 Tauri 事件仍走 applyOpenRequest，独立重扫。
export function loadWorkspacePanels(): Promise<PanelsResponse | null> {
  const request = claimUrlOpenRequest()
  const panels = useAssetStore.getState().load()
  if (request) void resolveOpenRequest(request, panels)
  return panels
}

async function resolveOpenRequest(
  req: OpenRequest,
  startupPanels?: Promise<PanelsResponse | null>,
  attempt = 0,
): Promise<OpenOutcome> {
  const stem = (req.stem ?? '').trim()
  const pick = (req.pick ?? '').trim()
  const native = (req.native ?? '').trim()
  if (!stem && !pick && !native && !req.project) return 'failed'
  const ui = useUiStore.getState()

  /**
   * `tavotto run` 的确认屏排队。
   *
   * 与「打开哪张图」互不相干，所以**每条出口都要排**——包括项目没能打开的
   * 那两条：确认屏自带项目路径 / 解释器 / 工作目录，attach 也不依赖界面此刻
   * 开着哪个项目。不排的表现是那个终端一直挂到 attach 超时，而界面上什么都
   * 没发生过。
   *
   * 顺序是硬的：**必须在 `proj.open()` 之后**——换项目会把 native 会话状态
   * 整个换代掉（projectStore 的 resetForNewProject），排在前面等于白排。
   */
  const queueNative = () => {
    if (native) void useNativeSessionStore.getState().receive(native)
  }

  /**
   * 落图 / 打开 Figure 选择器 / runtime 落地之前，先等「这个项目的文档」恢复落定。
   *
   * **只有这一步等文档**：native 接收 / 确认（`queueNative`）、素材重扫、runtime 清单都是只读或与文档无关，
   * 不等——否则一次文档恢复卡住会把终端会话的确认堵到 attach 超时。落图却必须等：恢复在路上时往占位文档
   * 加图，要么被门拒掉，要么（旧设计）抢走初始空白、让旧文档的恢复让位，交接的图成了没有原 overrides 的新面板。
   * 终局只有三种：`ready` 继续落；项目被切走 / 恢复被取代 → 不落、说一句；等了很久用户仍没处理 → 说一句，图在素材库里。
   */
  let target = captureProjectEpoch()
  let startupRuntime: Promise<void> | undefined

  try {
    const proj = useProjectStore.getState()
    const current = proj.project?.figures_dir
    if (req.project && (!current || norm(current) !== norm(req.project))) {
      // 换项目：projectStore.open 里已经先冲刷了当前文档的自动保存
      await proj.open(req.project)
      // 打开的就是这次交接要落进的项目；同项目的交接在函数入口记下的就是它
      target = captureProjectEpoch()
    } else if (proj.phase !== 'open') {
      queueNative()
      ui.setStatus(msg('handoff.noProject', undefined, 'project'), 'error')
      return native ? 'native-pending' : 'no-project'
    } else {
      // URL 在工作台初次挂载时就已认领。两份只读清单并行，侧栏挂载也共用同一次在途读取。
      if (startupPanels && (stem || pick)) startupRuntime = useRuntimeAssetStore.getState().loadAssets()
      if ((!startupPanels || !(await startupPanels)) && target.still()) {
        // 连接建立时可能已经排了补问。首读失败可等它，不能再排第三次。
        // 后来的桌面事件仍需要事件之后的新读取。
        const refresh = startupPanels ? pendingPanelLoad() : null
        await (refresh ?? useAssetStore.getState().load())
      }
    }
  } catch (err) {
    queueNative()
    ui.setStatus(
      msg('handoff.openFailed', { error: backendErrorText(err) }, 'project'),
      'error',
    )
    return 'failed'
  }
  queueNative()

  if (!stem && !pick) {
    // `tavotto run` 只排确认屏，不等文档。交接目录只换图库。
    if (native) return 'native-pending'
    ui.setStatus(
      msg('handoff.projectOpened', { name: useProjectStore.getState().project?.name ?? '' }, 'project'),
      'done',
    )
    return 'project-only'
  }

  // pyplot 捕获的图没有原件，同名磁盘文件只是旧样本。每次交接都需新清单。
  // URL 的首读失败可补问一次，之后的桌面事件不能沿用事件之前读到的清单。
  if (startupRuntime) {
    await startupRuntime
    const current = useRuntimeAssetStore.getState()
    if (target.still() && (current.assetsError !== null || current.assetsLoading)) await current.loadAssets()
  } else if (target.still()) {
    await useRuntimeAssetStore.getState().loadAssets('refresh')
  }

  const verdict = await whenAssetsSettledForEntry(target)
  if (!target.still() || verdict !== 'ready') {
    ui.setStatus(
      msg(target.still() && verdict === 'timeout' ? 'handoff.restoreTimeout' : 'handoff.superseded', undefined, 'project'),
      'error',
    )
    return 'deferred'
  }
  // 读失败时，磁盘清单会保留旧值，运行时清单会清空。两者都不能证明同名
  // 产物就是交接要的图。只重试这次落图，不重放项目切换或 native 确认。
  if (assetReadFailed()) {
    retryAssetRead(target.still, attempt, next => resolveOpenRequest({ stem, pick }, undefined, next))
    return 'failed'
  }
  if (pick) {
    useFigurePickerStore.getState().open(pick)
    return 'picker'
  }
  // 等的这段路上素材清单可能刷新过：落图的判断用此刻的
  const info = findByStem(useAssetStore.getState().panels, stem)
  const asset: RuntimeAssetInfo | undefined = (
    useRuntimeAssetStore.getState().assets ?? []
  ).find((a) => a.stem === stem)
  const preferRuntime = asset != null && asset.descriptor?.capture_source === 'pyplot'
  if (!info || preferRuntime) {
    // 磁盘上没有这张图 ≠ 没有这张图：`tavotto open script.py` 探测出的
    // show-only Figure 是 RuntimeFigureAsset（没有原件）。
    if (!asset) {
      ui.setStatus(msg('handoff.panelMissing', { stem }, 'project'), 'error')
      return 'missing'
    }
    if (!asset.descriptor && !findFigurePanel(asset.id)) {
      // 已登记但从没跑出过预览（cache 物化失败/被清理）：不造假值，
      // 引导去素材库跑一次
      // 一句话 +「运行」：直接跑这张图的脚本（与素材库卡片同一个 `scriptRunStore.run`），跑出来接着把图放上画布
      ui.setStatus(msg('handoff.runtimeNeedsRun', { stem }, 'project'), 'error', {
        owner: RUNTIME_RUN_OWNER,
        action: currentAction(target.still, {
          label: msg('prep.btn.run', undefined, 'workspace'),
          run: () => {
            useUiStore.getState().clearStatusOwnedBy(RUNTIME_RUN_OWNER)
            void runThenLand(asset, target)
          },
        }),
      })
      return 'runtime-uncached'
    }
    const landed = landFigure(asset.id)
    if (landed === 'missing') {
      ui.setStatus(msg('handoff.panelMissing', { stem }, 'project'), 'error')
      return 'missing'
    }
    ui.setStatus(
      msg(landed === 'selected' ? 'handoff.located' : 'handoff.added', { name: asset.stem }, 'project'),
      'done',
    )
    if (landed === 'selected') ackRepeatHandoff(asset.id)
    return landed
  }

  // 文档里已经有这张图了就只聚焦它，不再叠一份（重复交接同一张是常态：
  // 用户在 Codex 里改一版就交一次，每次都新增会堆出一摞同名面板）
  const landed = landFigure(info.id)
  if (landed === 'missing') {
    ui.setStatus(msg('handoff.panelMissing', { stem }, 'project'), 'error')
    return 'missing'
  }
  ui.setStatus(
    msg(landed === 'selected' ? 'handoff.located' : 'handoff.added', { name: info.name }, 'project'),
    'done',
  )
  if (landed === 'selected') ackRepeatHandoff(info.id)
  return landed
}
