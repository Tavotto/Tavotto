/**
 * vitest 全局前置：**把界面语言钉成 zh-CN**。
 *
 * 不钉的话每个用例的语言取决于跑测试那台机器——`detectLocale()` 在没有
 * 手动选择时读系统语言，而 jsdom 的 `navigator.language` 是 `en-US`。
 * 于是整套按中文文案取节点的既有用例会在别人机器上红，排查时看到的还是
 * 「找不到这个按钮」这种毫无线索的报错。
 *
 * 两件事都要做：
 *   ① 改 `navigator.language(s)`——不少用例用 `vi.resetModules()` 重建模块图，
 *      那时 `@/i18n` 会重新求值并再跑一次 `detectLocale()`，只钉住当前实例
 *      是拦不住的；
 *   ② 钉住已经建好的那个实例，给不重建模块图的用例兜底。
 *
 * 关心语言的用例自己 `setLocale('en-US')` 或改 `navigator.language`，跑完由
 * 这里的 beforeEach 收回。用 `i18n.changeLanguage` 而不是 `setLocale`：后者
 * 会写 localStorage 偏好，那本身是被测行为，前置动作不该替它写。
 */
import { afterEach, beforeEach } from 'vitest'
import { DEFAULT_LOCALE, i18n, initI18n } from '@/i18n'
import { __resetOutboxForTests } from '@/lib/aiDraftOutbox'
import { cancelFocusRescues } from '@/lib/focusRescue'
import { cancelStartupProbe } from '@/lib/startupProbe'
import { forgetProjectFilesInSession } from '@/lib/projectFile'
import { useInspectorPrefs } from '@/store/inspectorPrefs'
import { __stopThinkingOrbsForTests } from '@/components/ui/thinkingOrb/loop'
import { cancelPrepareTimer } from '@/lib/prepareTimer'
import { cancelDataChatTimer } from '@/lib/dataChatTimer'
import { PREPARE_NOTICE_KEY, usePrepareNoticeStore } from '@/store/prepareNoticeStore'

const pinNavigator = () => {
  Object.defineProperty(navigator, 'language', {
    value: DEFAULT_LOCALE,
    configurable: true,
  })
  Object.defineProperty(navigator, 'languages', {
    value: [DEFAULT_LOCALE],
    configurable: true,
  })
}

pinNavigator()
initI18n(DEFAULT_LOCALE)

beforeEach(async () => {
  // 项目文件绑定的会话层（`lib/projectFile.ts`）是模块级的：不清的话上一条用例的绑定会
  // 盖住这一条用例自己往 localStorage 里摆的（或清掉的）那一份
  forgetProjectFilesInSession()
  // 属性栏摘要行的展开状态是会话内的模块级 store：上一条用例点开的行不该带到这一条
  // 的「默认收起」断言里（`moreOpen` 的持久化是被测行为，不在这里动）
  useInspectorPrefs.setState({ foldOpen: {} })
  // 「让 AI 整理数据」隐私说明的「看过没有」是本机级记忆：每条用例都当作一台没看过的新机器开始（被测行为在 prepareNotice.test.tsx）
  try { window.localStorage?.removeItem(PREPARE_NOTICE_KEY) } catch { /* 无存储环境 */ }
  usePrepareNoticeStore.setState({ seen: false })
  pinNavigator()
  if (i18n.language !== DEFAULT_LOCALE) await i18n.changeLanguage(DEFAULT_LOCALE)
})


// 焦点救援（`lib/focusRescue.ts`）不属于任何组件：store 的状态切换发起、最多活 2 秒后自己
// 收掉。用例在这 2 秒里结束的话，文件跑完 jsdom 被拆掉，它的定时器 / MutationObserver
// 再醒来就是 `document is not defined`——用例全绿，vitest 却记一个 Unhandled Error、
// 退出码 1（#679 的 CI run 36660528689）。全量里有十来个文件、上百条用例会留下它，
// 所以这里一刀切：每条用例结束都停掉，谁也活不过它的用例
afterEach(() => {
  cancelFocusRescues()
  // 开局读项目的连接层重试等待（#1175）同理：不许活过用例
  cancelStartupProbe()
})

// 草稿发件箱（`lib/aiDraftOutbox.ts`）是模块级的：它的防抖 / 重试定时器与未落定的版本不属于任何组件，会活过用例——
// 上一条用例没写成的版本不该在下一条用例里被重试到它的替身后端上
afterEach(() => {
  __resetOutboxForTests()
})

// jsdom 没装 canvas 包：`getContext` 本来就返回 null，只是每次都往控制台打一行「Not implemented」。思考小球（ADR 0165）
// 让助手面板的每个用例都会调到它——换成同语义的静默版本（返回 null）；要量画布的用例照旧自己换上假 context
HTMLCanvasElement.prototype.getContext = (() => null) as typeof HTMLCanvasElement.prototype.getContext

// 思考小球（ADR 0165）共用一个模块级循环（rAF + 兜底定时器）与一个 IntersectionObserver：不许活过用例（L-087）
afterEach(() => {
  __stopThinkingOrbsForTests()
})

// 「让 AI 整理数据」的轮询计时器（`lib/prepareTimer.ts`，`store/dataPrepareStore.ts` 用）是 store 级的：不许活过用例（L-087）
afterEach(() => {
  cancelPrepareTimer()
})

// 助手「从数据出图」的轮询计时器（`lib/dataChatTimer.ts`，`store/dataChatStore.ts` 用）同理：不许活过用例（L-087）
afterEach(() => {
  cancelDataChatTimer()
})

// ProseMirror（所见即所得文字框，ADR 0152）聚焦 / 滚动时要量选区的矩形：jsdom 没有版面，
// Range 上这两个方法不存在，补成「零大小」——用例只断言文档与状态，不断言位置。
if (typeof Range !== 'undefined' && !Range.prototype.getClientRects) {
  Range.prototype.getClientRects = () => ({ length: 0, item: () => null, [Symbol.iterator]: [][Symbol.iterator] }) as unknown as DOMRectList
  Range.prototype.getBoundingClientRect = () => new DOMRect()
}
// ProseMirror 的 `pasteText`（粘贴识别用例）会 new 一个 ClipboardEvent：jsdom 没有这个构造器，
// 补成不带剪贴板数据的普通事件——编辑框此时退回读 slice 里的文字，正是用例要走的那条路。
if (typeof globalThis.ClipboardEvent === 'undefined') {
  ;(globalThis as { ClipboardEvent?: unknown }).ClipboardEvent = class extends Event {
    clipboardData: DataTransfer | null = null
  }
}
