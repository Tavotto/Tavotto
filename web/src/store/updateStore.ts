import { create } from 'zustand'
import { t, type UiMessage } from '@/i18n'
import { captureTelemetry } from '@/lib/telemetry'
import {
  ApiError,
  applyUpdate,
  backendErrorMsg,
  checkUpdate,
  patchUpdateSettings,
  type UpdateStatus,
} from '@/lib/api'
import {
  checkDesktopUpdate,
  desktopStartupCheckDisabled,
  downloadDesktopUpdate,
  fetchDesktopUpdateNotes,
  installDesktopUpdate,
  isDesktop,
  relaunchDesktop,
  type DesktopUpdateInfo,
  type UpdateAttempt,
  type UpdateSource,
} from '@/lib/desktop'
import { startHostSync } from '@/lib/hostSync'
import { readDismissedUpdate, writeDismissedUpdate } from '@/lib/updateNotice'

/**
 * 版本更新状态。启动时静默取一次（后端有 24h 节流，不会真的每次都联网），
 * 拿到 update_available 才露出提示——启动时弹一次 `UpdateNoticeDialog`
 * （「稍后」按版本记住）+「⋯」上的圆点；用户在
 * 「设置 → 检查更新」里可以手动立即检查、关掉自动检查、或直接执行升级。
 *
 * 升级永远不静默**替换**：学术制图要可复现，版本什么时候变必须是用户的决定。桌面版「后台自动下载」
 * （默认开、设置里可关）只把新版**下载好**，下好后顶栏出「新版已就绪」胶囊；装上去只发生在用户点
 * 「现在重启」或退出应用时（壳侧，ADR 0121 修订 2026-11-04），运行中的会话永远不混用新旧代码。
 *
 * **两条互斥的升级通道**（不是两套 UI，是两种机制）：
 *   * 浏览器 / pip / pipx：Python updater（`/api/update/*`）跑 pip 装 wheel，
 *     升完进程里还是旧代码，靠 restart_required 提示重启；
 *   * 桌面壳：Tauri updater 下载签名过的安装包就地替换，装完 relaunch。
 *     后端在桌面模式直接把 `/api/update/*` 关掉（desktop: true），所以这条
 *     绝不会和上面那条同时动。
 */

/** 桌面更新走到哪一步；下载是唯一会持续一段时间的阶段，要给进度 */
export type DesktopPhase = 'idle' | 'checking' | 'downloading' | 'installed'

// A check overlapping a preference write may carry the old auto_check snapshot.
// Only that field is protected; version/check results still settle normally.
let autoCheckWriteVersion = 0

interface UpdateState {
  status: UpdateStatus | null
  checking: boolean
  applying: boolean
  /** 升级成功后为 true——进程还跑着旧代码，界面要一直提示重启 */
  restartRequired: boolean
  applyLog: string | null
  /**
   * 上一次 `apply()` 的结局。**与 applyLog 是两件事**：失败时后端把原因放在
   * 响应体的 `log` 里、`error` 字段是空的，于是 jsonFetch 只留下「HTTP 500」，
   * 界面把它和成功的安装日志画成同一片灰字——用户看不出装没装上，也就不知道
   * 该不该再点一次（审计 T48「失败保留重试路径」）。
   */
  applyFailed: boolean
  /**
   * 用户对哪个版本点过「稍后」。**按版本记，不按会话记**：同一版本下次启动
   * 不再催，出了更新的版本才再提示。落在 localStorage（本机偏好，不进文档），
   * 启动时读回来；「⋯」上的圆点不受它影响——那是安静的提醒，弹窗才是打招呼。
   */
  dismissedVersion: string | null
  /** 手动「立即检查」在 fetch 层就失败时的提示（连不上后端等）；自动检查不写 */
  /** 手动检查连不上后端时的失败；`detail` 是原始原文，只进「详情」，界面句子由 `update.checkFailed` 给 */
  checkError: { detail: string } | null
  check: (force?: boolean) => Promise<void>
  apply: () => Promise<void>
  autoCheckSaving: boolean
  autoCheckFailure: { value: boolean; message: UiMessage } | null
  setAutoCheck: (v: boolean) => Promise<void>
  /**
   * 桌面「后台自动下载」偏好：存在后端用户配置（`status.auto_download`，默认开），读 `autoDownloadOn(status)`。
   * 不放 localStorage——桌面端口会变，按 origin 隔离的存储会让「关掉」悄悄复位。
   */
  autoDownloadSaving: boolean
  autoDownloadFailure: UiMessage | null
  setAutoDownload: (v: boolean) => Promise<void>
  /** 对这个版本说「稍后」 */
  dismiss: (version: string) => void

  /* ------------------------------ 桌面通道 ------------------------------ */
  desktopPhase: DesktopPhase
  /** 查到的新版本；null = 还没查 / 已是最新 */
  desktopUpdate: DesktopUpdateInfo | null
  /** 下载进度 0–1；null = 服务端没给 Content-Length（进度条走不确定态） */
  desktopProgress: number | null
  desktopError: string | null
  /**
   * 更新实际来自哪个来源（国内镜像 / GitHub）：查到时是查到它的那个，装完是真正下载成功的那个
   * （下载失败会换来源，两者可能不同）。只给「技术详情」折叠区看，不进主文案。
   */
  desktopSource: UpdateSource | null
  /** 最近一次失败里逐来源的失败记录（闭集枚举，无原始文本）；新一轮开始或成功时清空 */
  desktopAttempts: UpdateAttempt[]
  /** 查过一次没有新版（用来把「已是最新版本」和「还没查」分开） */
  desktopChecked: boolean
  /**
   * 上一次**成功**查询完成的时刻。界面上的「最新」只能说到这一刻为止——
   * 它是那次查询的回答，不是对发布状态的实时核验（审计 T48）。查询失败时
   * 不更新：拿一个失败的时刻去支撑「那时是最新的」就是在编。
   */
  desktopCheckedAtMs: number | null
  /** 后台已下好、验过签、等着装的那一版（壳里留着包）；null = 没有 */
  desktopReady: { version: string; source: UpdateSource } | null
  /**
   * 查到的那一版的结构化更新日志（ADR 0232 §四）：几版 notes.json 原文，新的在前；`version` 是它对应的目标版本。
   * 取不到就一直是 null——弹窗与设置页退回显示 `desktopUpdate.notes` 双语摘要。按界面语言选哪种文字在渲染时做
   * （`lib/releaseNotes.ts`），切换语言不用重新取。
   */
  releaseNotes: { version: string; docs: unknown[]; truncated: boolean } | null
  /** `retry`：用户手动点的检查，失败先静默重查一次（短延迟）再报；后台检查不传，失败不重试 */
  checkDesktop: (opts?: { retry?: boolean }) => Promise<void>
  /** 后台下载 `desktopUpdate`（不安装）；失败静默：不写 desktopError，用户仍可手动下载 */
  downloadDesktopInBackground: () => Promise<void>
  installDesktop: () => Promise<void>
  /** 「现在重启」：用已下好的包安装（不再下载），装完立刻重启 */
  restartNow: () => Promise<void>
  relaunching: boolean
  relaunchFailed: boolean
  relaunch: () => Promise<void>
}

/** 壳回报的逐来源失败记录（`DesktopUpdateError.attempts`）；别的错误没有。按形状取，不 import 类——测试常整体替换 desktop 模块 */
function attemptsOf(e: unknown): UpdateAttempt[] {
  const a = (e as { attempts?: unknown } | null)?.attempts
  return Array.isArray(a) ? (a as UpdateAttempt[]) : []
}

/**
 * 「后台自动下载」是否开着。**以后端明确回报的为准**（桌面下 `/api/update/check` 的停用响应里带 `auto_download`，
 * 默认 true）；取不到状态时按「关」走旧行为（弹询问框、点了才下），不替用户做没确认过的下载。
 */
export function autoDownloadOn(status: Pick<UpdateStatus, 'auto_download'> | null): boolean {
  return status?.auto_download === true
}

/** 手动检查失败后、自动重查一次之前等多久 */
export const MANUAL_CHECK_RETRY_MS = 1500

export const useUpdateStore = create<UpdateState>((set, get) => ({
  status: null,
  checking: false,
  applying: false,
  restartRequired: false,
  applyLog: null,
  applyFailed: false,
  dismissedVersion: readDismissedUpdate(),
  checkError: null,
  autoCheckSaving: false,
  autoCheckFailure: null,
  autoDownloadSaving: false,
  autoDownloadFailure: null,
  desktopReady: null,
  releaseNotes: null,
  desktopPhase: 'idle',
  desktopUpdate: null,
  desktopProgress: null,
  desktopError: null,
  desktopSource: null,
  desktopAttempts: [],
  desktopChecked: false,
  desktopCheckedAtMs: null,
  relaunching: false,
  relaunchFailed: false,

  check: async (force = false) => {
    if (get().checking) return
    const writeVersion = autoCheckWriteVersion
    set({ checking: true, ...(force ? { checkError: null } : {}) })
    try {
      const status = await checkUpdate(force)
      const current = get()
      const overlapsWrite = writeVersion !== autoCheckWriteVersion || current.autoCheckSaving
      set({
        status:
          overlapsWrite && current.status
            ? { ...status, auto_check: current.status.auto_check }
            : status,
        // A write can commit even when its response is lost. Only a fresh,
        // matching read confirms that choice and resolves its save failure.
        autoCheckFailure:
          !overlapsWrite && status.auto_check === current.autoCheckFailure?.value
            ? null
            : current.autoCheckFailure,
        checkError: null,
      })
    } catch (e) {
      // 自动检查失败保持安静（离线是常态，顶栏什么都不显示即可）；
      // 手动点「立即检查」必须有下文——无声无息的按钮和坏掉没有区别。
      // 走到这里说明 fetch 层就失败了（后端联网失败会以 status.error 正常返回）
      if (force) {
        set({
          checkError: { detail: e instanceof Error ? e.message : '' },
        })
      }
    } finally {
      set({ checking: false })
    }
  },

  apply: async () => {
    if (get().applying) return
    set({ applying: true, applyLog: null, applyFailed: false })
    try {
      const res = await applyUpdate()
      set({ applyLog: res.log, restartRequired: res.restart_required, applyFailed: !res.ok })
    } catch (e) {
      // 后端失败走 500，原因在响应体的 `log` 里而不是 `error`——不取出来的话
      // 用户读到的是「HTTP 500」，pip 真正说的那句话被扔掉了
      const log = e instanceof ApiError && typeof e.body.log === 'string' ? e.body.log : null
      set({
        applyLog:
          log ?? (e instanceof Error ? e.message : t('update.applyFailed', { ns: 'errors' })),
        applyFailed: true,
      })
    } finally {
      set({ applying: false })
    }
  },

  setAutoCheck: async (v) => {
    if (get().autoCheckSaving || !get().status) return
    autoCheckWriteVersion++
    set({ autoCheckSaving: true, autoCheckFailure: null })
    try {
      const saved = await patchUpdateSettings({ auto_check: v })
      const status = get().status
      if (status) set({ status: { ...status, auto_check: saved.auto_check } })
    } catch (e) {
      // Retain the last acknowledged value, not an optimistic toggle. Keep the
      // requested choice for retry and the descriptor for live language changes.
      set({ autoCheckFailure: { value: v, message: backendErrorMsg(e) } })
    } finally {
      autoCheckWriteVersion++
      set({ autoCheckSaving: false })
    }
  },

  setAutoDownload: async (v) => {
    if (get().autoDownloadSaving || !get().status) return
    set({ autoDownloadSaving: true, autoDownloadFailure: null })
    try {
      const saved = await patchUpdateSettings({ auto_download: v })
      const status = get().status
      if (status) set({ status: { ...status, auto_download: saved.auto_download } })
    } catch (e) {
      // 保持上一次确认过的值，不乐观翻转；失败说一句（设置页的开关下面）
      set({ autoDownloadFailure: backendErrorMsg(e) })
    } finally {
      set({ autoDownloadSaving: false })
    }
  },

  dismiss: (version) => {
    writeDismissedUpdate(version)
    set({ dismissedVersion: version })
  },

  checkDesktop: async (opts) => {
    if (get().desktopPhase !== 'idle') return
    if (isBetaBuild(get().status)) {
      // 测试版没有更新通道（ADR 0234）：不调壳。记成一句说明而不是「没有新版本」——那等于说它是最新的
      set({ desktopError: t('settings.update.betaManual', { ns: 'dialogs' }) })
      return
    }
    set({ desktopPhase: 'checking', desktopError: null, desktopAttempts: [] })
    try {
      let info: DesktopUpdateInfo | null
      try {
        info = await checkDesktopUpdate(get().desktopReady?.version)
      } catch (first) {
        if (!opts?.retry) throw first
        await new Promise((r) => setTimeout(r, MANUAL_CHECK_RETRY_MS))
        info = await checkDesktopUpdate(get().desktopReady?.version)
      }
      const ready = get().desktopReady
      set({
        // 壳在查到别的版本 / 没有新版时会丢掉旧包；这边同步，别留一个指着已丢的包的胶囊
        desktopReady: ready && info?.version === ready.version ? ready : null,
        desktopUpdate: info,
        desktopSource: info?.source ?? null,
        desktopChecked: true,
        desktopCheckedAtMs: Date.now(),
        // 换了版本（或没有新版）就丢掉旧的日志；同一版本已取到的留着，不重复取
        releaseNotes: info && get().releaseNotes?.version === info.version ? get().releaseNotes : null,
      })
      if (info?.hasNotes && get().releaseNotes?.version !== info.version) {
        // 不等它：日志只是显示用的文字，取不到照旧显示摘要；回来时候选可能已经换了，核对版本再放
        void fetchDesktopUpdateNotes(info.version).then((r) => {
          if (r && get().desktopUpdate?.version === info.version) {
            set({ releaseNotes: { version: info.version, docs: r.docs, truncated: r.truncated } })
          }
        })
      }
    } catch (e) {
      // 离线是常态，但用户按下的按钮必须有下文——无声无息的按钮和坏掉没区别
      // 重查失败时壳里的旧句柄已经作废（desktop.ts / run_check 都先清它），界面就不能还挂着
      // 旧版本和一个只会回 no_pending_update 的「下载并安装」——一起撤掉。
      // 例外：后台已下好、验过签的那一版——两边都保留它的候选（Codex #1730），「现在重启」照样能用
      const ready = get().desktopReady
      const keep = ready && get().desktopUpdate?.version === ready.version
      set({
        desktopUpdate: keep ? get().desktopUpdate : null,
        desktopSource: keep ? get().desktopSource : null,
        desktopReady: keep ? ready : null,
        desktopError: e instanceof Error ? e.message : t('update.desktopCheckFailed', { ns: 'errors' }),
        desktopAttempts: attemptsOf(e),
      })
    } finally {
      set({ desktopPhase: 'idle' })
    }
  },

  installDesktop: async () => {
    if (get().desktopPhase !== 'idle' || !get().desktopUpdate) return
    // 后台已下好同一版本的包：壳直接用它安装，没有下载过程
    const fromReady = get().desktopReady?.version === get().desktopUpdate?.version
    set({
      desktopPhase: 'downloading',
      desktopProgress: fromReady ? 1 : 0,
      desktopError: null,
      desktopAttempts: [],
    })
    try {
      const used = await installDesktopUpdate((f) => set({ desktopProgress: f }))
      set({ desktopSource: used, desktopReady: null })
      // 装完了但还跑着旧进程：与 pip 那条同一条纪律，重启才算换版本
      set({ desktopPhase: 'installed' })
      // 匿名用量统计：**装成功之后**才记（下载失败 / 用户中途取消都不算）。
      // 桌面这条通道整个在 Tauri 层，后端 updater 在桌面模式是关着的，
      // 所以这一条只能由前端记；pip / pipx 那条由后端 updater 自己记。
      const version = get().desktopUpdate?.version
      captureTelemetry('update_completed', {
        update_kind: 'desktop',
        // 空串在白名单里是非法值（会让整条事件被丢掉），所以拿不到版本号时
        // 干脆不带这个属性——少一个属性好过少一条事件
        ...(version ? { target_version: version } : {}),
      })
    } catch (e) {
      set({
        desktopPhase: 'idle',
        desktopProgress: null,
        // 壳在动手装之前就把槽里的包取走了：失败后不再声称「已就绪」（用户可在设置里重新下载）
        desktopReady: null,
        desktopError:
          e instanceof Error ? e.message : t('update.desktopInstallFailed', { ns: 'errors' }),
        desktopAttempts: attemptsOf(e),
      })
    }
  },

  downloadDesktopInBackground: async () => {
    const info = get().desktopUpdate
    if (get().desktopPhase !== 'idle' || !info) return
    set({ desktopPhase: 'downloading', desktopProgress: 0, desktopAttempts: [] })
    try {
      const done = await downloadDesktopUpdate((f) => set({ desktopProgress: f }))
      // 期间若用户重新检查过、候选已换，不把别的版本标成就绪
      if (get().desktopUpdate?.version === done.version) {
        set({ desktopReady: { version: done.version, source: done.source }, desktopSource: done.source })
      }
    } catch (e) {
      // 静默：不弹窗、不写 desktopError、不出胶囊——「⋯」圆点与设置页里手动下载的入口都还在。
      // 逐来源失败记录留给设置页「技术详情」
      set({ desktopAttempts: attemptsOf(e) })
    } finally {
      set({ desktopPhase: 'idle', desktopProgress: null })
    }
  },

  restartNow: async () => {
    if (get().relaunching || get().desktopPhase !== 'idle') return
    if (get().desktopReady?.version !== get().desktopUpdate?.version) return
    await get().installDesktop()
    // Windows 上装包时壳会让进程自行退出；走到这里说明是 macOS 就地替换完，重启即可
    if (get().desktopPhase === 'installed') await get().relaunch()
  },

  relaunch: async () => {
    if (get().relaunching || get().desktopPhase !== 'installed') return
    set({ relaunching: true, relaunchFailed: false, desktopError: null })
    try {
      await relaunchDesktop()
    } catch (e) {
      set({
        relaunchFailed: true,
        // Native IPC can reject with a string. Diagnostics stay literal; the
        // recovery instruction is translated by both installed-state surfaces.
        desktopError: e instanceof Error ? e.message : typeof e === 'string' ? e : null,
      })
    } finally {
      set({ relaunching: false })
    }
  },
}))

/**
 * 启动时静默查一次。**桌面与浏览器各走各的**：桌面壳里后端的 updater 是
 * 关着的，查它只会拿到一句「已停用」；浏览器模式里 Tauri 的 check 根本不存在。
 */
export type NewerBuildOutcome = 'ready' | 'found' | 'none' | 'error'

/**
 * 「这份排版来自更新的版本」横幅的「检查更新」（只在桌面版）：现在就查，查到了顺手下载。
 * `ready` = 新版已下好（顶栏「现在重启」）；`found` = 有新版但还没下好（调用方给「下载并更新」）；
 * `none` = 已是最新；`error` = 没查成。走壳的自有命令（`checkDesktop`），组件不碰 `@tauri-apps/*`。
 */
export async function fetchNewerDesktopBuild(): Promise<NewerBuildOutcome> {
  const s = useUpdateStore.getState()
  await s.checkDesktop({ retry: true })
  let now = useUpdateStore.getState()
  if (now.desktopError) return 'error'
  if (!now.desktopUpdate) return 'none'
  if (!now.desktopReady) {
    await now.downloadDesktopInBackground()
    now = useUpdateStore.getState()
  }
  return now.desktopReady ? 'ready' : 'found'
}

/** 正在跑的是不是测试版（ADR 0234）。状态没拿到按正式版——壳与后端各自还会拒绝 */
export const isBetaBuild = (status: UpdateStatus | null): boolean => status?.channel === 'beta'

export function checkUpdateOnStartup(): void {
  const s = useUpdateStore.getState()
  if (!isDesktop()) {
    void s.check(false)
    return
  }
  void (async () => {
    // 先取偏好（桌面下 /api/update/check 不联网，只回停用响应 + auto_download）；取不到按关（旧行为）
    await s.check(false)
    // 状态到位了：顺手同步已接入编辑器的技能（ADR 0170）；后台自动下载开着才连 Codex 插件一起更新。不等它
    if (isBetaBuild(useUpdateStore.getState().status)) return // 测试版不查更新，也不同步编辑器（ADR 0234）
    const disabled = desktopStartupCheckDisabled()
    startHostSync(!disabled && autoDownloadOn(useUpdateStore.getState().status))
    if (disabled) return
    await s.checkDesktop()
    const now = useUpdateStore.getState()
    if (autoDownloadOn(now.status) && now.desktopUpdate) await now.downloadDesktopInBackground()
  })()
}
