import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

/**
 * uiStore 在模块加载那一刻就把 persisted 偏好读进来了，所以每个用例都得
 * 先摆好 localStorage、再 resetModules + 动态 import。
 */
async function freshStore() {
  vi.resetModules()
  return (await import('./uiStore')).useUiStore.getState()
}

const LS_KEY = 'tavotto.ui'

// jsdom 默认视口 1024 落在 medium：那里没固定的右栏是覆盖层、开机不开（G1）。
// 这个文件的默认假设是宽屏工作台，窄屏的用例自己改 innerWidth（见 layoutPinning.test.ts）。
const realWidth = window.innerWidth
beforeEach(() => Object.defineProperty(window, 'innerWidth', { value: 1440, configurable: true }))
afterEach(() => Object.defineProperty(window, 'innerWidth', { value: realWidth, configurable: true }))

describe('右栏默认常驻', () => {
  beforeEach(() => {
    localStorage.clear()
  })

  it('全新安装：右栏默认开着且钉住', async () => {
    const s = await freshStore()
    expect(s.rightOpen).toBe(true)
    expect(s.rightPinned).toBeNull() // 没表过态：宽屏按默认算固定（isRightPinned）
  })

  it('老用户（没有 prefsVersion）补一次新默认', async () => {
    localStorage.setItem(LS_KEY, JSON.stringify({ rightOpen: false, rightPinned: false }))
    const s = await freshStore()
    expect(s.rightOpen).toBe(true)
    expect(s.rightPinned).toBe(true) // v0 迁移把老 blob 的 false 补成 true；v3 只重置 blob 里原样存着的 true
  })

  it('补过之后用户自己关掉的就一直是关的', async () => {
    localStorage.setItem(
      LS_KEY,
      JSON.stringify({ prefsVersion: 1, rightOpen: false, rightPinned: false }),
    )
    const s = await freshStore()
    expect(s.rightOpen).toBe(false)
    expect(s.rightPinned).toBe(false)
  })

  it('persist 会把版本号写回去，否则每次启动都被当成老用户', async () => {
    localStorage.setItem(LS_KEY, JSON.stringify({ rightOpen: false, rightPinned: false }))
    const s = await freshStore()
    s.toggleRight()
    const saved = JSON.parse(localStorage.getItem(LS_KEY) ?? '{}')
    expect(saved.prefsVersion).toBe(3)
    expect(saved.rightOpen).toBe(false)
  })

  it('窄屏开机不铺覆盖层，但常驻标记留着', async () => {
    const w = window.innerWidth
    Object.defineProperty(window, 'innerWidth', { value: 900, configurable: true })
    try {
      const s = await freshStore()
      expect(s.layout).toBe('narrow')
      expect(s.rightOpen).toBe(false)
      expect(s.rightPinned).toBeNull()
    } finally {
      Object.defineProperty(window, 'innerWidth', { value: w, configurable: true })
    }
  })
})

describe('右栏宽度：v2 迁移与范围', () => {
  beforeEach(() => {
    localStorage.clear()
  })

  it('全新安装：默认 360px', async () => {
    const s = await freshStore()
    expect(s.rightWidth).toBe(360)
  })

  it('v1 用户的 296–320 旧宽度迁到 360', async () => {
    localStorage.setItem(LS_KEY, JSON.stringify({ prefsVersion: 1, rightWidth: 304 }))
    const s = await freshStore()
    expect(s.rightWidth).toBe(360)
  })

  it('v1 用户主动关掉的右栏不因 v2 迁移被掰回来', async () => {
    localStorage.setItem(
      LS_KEY,
      JSON.stringify({ prefsVersion: 1, rightOpen: false, rightPinned: false, rightWidth: 320 }),
    )
    const s = await freshStore()
    expect(s.rightOpen).toBe(false)
    expect(s.rightPinned).toBe(false)
    expect(s.rightWidth).toBe(360)
  })

  it('v2 用户自己设过的宽度原样保留', async () => {
    localStorage.setItem(LS_KEY, JSON.stringify({ prefsVersion: 2, rightWidth: 420 }))
    const s = await freshStore()
    expect(s.rightWidth).toBe(420)
  })

  it('setRightWidth 收进 320–480', async () => {
    const s = await freshStore()
    s.setRightWidth(9999)
    expect((await import('./uiStore')).useUiStore.getState().rightWidth).toBe(480)
    s.setRightWidth(1)
    expect((await import('./uiStore')).useUiStore.getState().rightWidth).toBe(320)
  })

  it('localStorage 里的越界宽度开机即收进合法区间', async () => {
    localStorage.setItem(LS_KEY, JSON.stringify({ prefsVersion: 2, rightWidth: 9999 }))
    const s = await freshStore()
    expect(s.rightWidth).toBe(480)
  })
})

describe('断点：1366×768 左右栏可共存', () => {
  beforeEach(() => {
    localStorage.clear()
  })

  it('1366 落在 wide（可双栏钉住），1279 仍互斥，1023 是抽屉', async () => {
    const { layoutFor } = await import('./uiStore')
    expect(layoutFor(1366)).toBe('wide')
    expect(layoutFor(1280)).toBe('wide')
    expect(layoutFor(1279)).toBe('medium')
    expect(layoutFor(1024)).toBe('medium')
    expect(layoutFor(1023)).toBe('narrow')
  })

  it('wide 下打开左栏不会关掉右栏', async () => {
    const w = window.innerWidth
    Object.defineProperty(window, 'innerWidth', { value: 1366, configurable: true })
    try {
      const s = await freshStore()
      const store = (await import('./uiStore')).useUiStore
      expect(store.getState().layout).toBe('wide')
      if (!store.getState().rightOpen) s.toggleRight()
      if (!store.getState().leftOpen) s.toggleLeft()
      expect(store.getState().leftOpen).toBe(true)
      expect(store.getState().rightOpen).toBe(true)
    } finally {
      Object.defineProperty(window, 'innerWidth', { value: w, configurable: true })
    }
  })

  it('medium 下仍互斥：打开一侧收起另一侧', async () => {
    const w = window.innerWidth
    Object.defineProperty(window, 'innerWidth', { value: 1100, configurable: true })
    try {
      await freshStore()
      const store = (await import('./uiStore')).useUiStore
      expect(store.getState().layout).toBe('medium')
      store.getState().setLeftTab('outline')
      expect(store.getState().leftOpen).toBe(true)
      expect(store.getState().rightOpen).toBe(false)
      store.getState().setRightTab('properties')
      expect(store.getState().rightOpen).toBe(true)
      expect(store.getState().leftOpen).toBe(false)
    } finally {
      Object.defineProperty(window, 'innerWidth', { value: w, configurable: true })
    }
  })
})

describe('选中对象时回到属性页', () => {
  beforeEach(() => {
    localStorage.clear()
  })

  it('助手开着时选中对象 → 切回属性（助手状态由 aiStore 保留）', async () => {
    await freshStore()
    const store = (await import('./uiStore')).useUiStore
    store.getState().setRightTab('assistant')
    expect(store.getState().rightTab).toBe('assistant')
    store.getState().autoShowProperties()
    expect(store.getState().rightTab).toBe('properties')
    expect(store.getState().rightOpen).toBe(true)
  })
  it('输入框里有没发出的草稿：选中对象留在助手页；清空后照旧；停在别的页不受影响', async () => {
    await freshStore()
    const store = (await import('./uiStore')).useUiStore
    store.getState().setRightTab('assistant')
    store.getState().setAssistantDraft(true)
    store.getState().autoShowProperties()
    expect(store.getState().rightTab).toBe('assistant')
    store.getState().autoShowProperties({ holdAssets: true })
    expect(store.getState().rightTab).toBe('assistant')
    store.getState().setAssistantDraft(false)
    store.getState().autoShowProperties()
    expect(store.getState().rightTab).toBe('properties')
    store.getState().setRightTab('canvas')
    store.getState().setAssistantDraft(true)
    store.getState().autoShowProperties()
    expect(store.getState().rightTab).toBe('properties')
  })
  it('从助手对话里新建图（holdAssistant）：窗口内选中不切走；窗口结束 / 不在助手页照旧', async () => {
    await freshStore()
    const store = (await import('./uiStore')).useUiStore
    store.getState().setRightTab('assistant')
    store.getState().holdAssistant(5000)
    store.getState().autoShowProperties()
    expect(store.getState().rightTab).toBe('assistant')
    store.getState().holdAssistant(0)
    store.getState().autoShowProperties()
    expect(store.getState().rightTab).toBe('properties')
    // 停在别的页时窗口不起作用
    store.getState().setRightTab('canvas')
    store.getState().holdAssistant(5000)
    store.getState().autoShowProperties()
    expect(store.getState().rightTab).toBe('properties')
    store.getState().holdAssistant(0)
  })
})

describe('无选中对象时常驻的右栏给画布（审计 B02）', () => {
  beforeEach(() => {
    localStorage.clear()
  })

  it('钉住 + 选择清空 → 右栏留着，页签切到画布；再选中就切回属性', async () => {
    await freshStore()
    const store = (await import('./uiStore')).useUiStore
    store.setState({ rightPinned: true, rightOpen: true, rightTab: 'properties', layout: 'wide' })
    store.getState().autoHideProperties()
    expect(store.getState().rightOpen).toBe(true)
    expect(store.getState().rightTab).toBe('canvas')
    store.getState().autoShowProperties()
    expect(store.getState().rightTab).toBe('properties')
  })

  it('停在助手页时选择清空不动页签（助手是独立工作流）', async () => {
    await freshStore()
    const store = (await import('./uiStore')).useUiStore
    store.setState({ rightPinned: true, rightOpen: true, rightTab: 'assistant', layout: 'wide' })
    store.getState().autoHideProperties()
    expect(store.getState().rightTab).toBe('assistant')
  })

  it('未钉住时照旧收起，不切页签', async () => {
    await freshStore()
    const store = (await import('./uiStore')).useUiStore
    store.setState({ rightPinned: false, rightOpen: true, rightTab: 'properties', layout: 'wide' })
    store.getState().autoHideProperties()
    expect(store.getState().rightOpen).toBe(false)
    expect(store.getState().rightTab).toBe('properties')
  })
})

describe('左侧工作区：默认常驻、可折叠、偏好跨会话', () => {
  beforeEach(() => {
    localStorage.clear()
  })

  it('全新安装：左抽屉默认展开，停在素材页', async () => {
    const s = await freshStore()
    expect(s.leftOpen).toBe(true)
    expect(s.leftTab).toBe('assets')
  })

  it('用户点同一个轨道按钮收起，偏好落进本机', async () => {
    const s = await freshStore()
    s.railClick('assets')
    const store = (await import('./uiStore')).useUiStore
    expect(store.getState().leftOpen).toBe(false)
    expect(JSON.parse(localStorage.getItem(LS_KEY) ?? '{}').leftOpen).toBe(false)
  })

  it('重启恢复：收起过就一直是收起的', async () => {
    const s = await freshStore()
    s.railClick('assets')
    const restarted = await freshStore()
    expect(restarted.leftOpen).toBe(false)
  })

  it('重启恢复：没动过就还是展开的', async () => {
    const s = await freshStore()
    s.setLeftWidth(320) // 动点别的，逼一次 persist
    const restarted = await freshStore()
    expect(restarted.leftOpen).toBe(true)
    expect(restarted.leftWidth).toBe(320)
  })
})

describe('窄窗口的自动让位不许覆盖桌面偏好', () => {
  beforeEach(() => {
    localStorage.clear()
  })

  /**
   * 这一条是真实缺陷的看护，不是假想：`persist()` 曾经照抄当前状态，而互斥
   * 断点上的自动收起也写在同一个 `leftOpen` 上。于是「把窗口拖窄一次 + 之后
   * 随便改点别的」= 常驻左栏被永久关掉，**而用户从没关过它**。
   */
  it('缩到互斥断点自动收起左栏，本机存的仍然是「展开」', async () => {
    const w = window.innerWidth
    Object.defineProperty(window, 'innerWidth', { value: 1400, configurable: true })
    try {
      await freshStore()
      const store = (await import('./uiStore')).useUiStore
      store.getState().setLeftTab('assets')
      store.getState().setRightTab('properties')
      expect(store.getState().leftOpen).toBe(true)
      expect(store.getState().rightOpen).toBe(true)

      // 窗口缩到 medium：两侧都开着，左侧自动让位
      store.getState().setLayout('medium')
      expect(store.getState().leftOpen).toBe(false)

      // 之后用户改了个完全无关的偏好，触发一次 persist
      store.getState().setShowGrid(false)
      expect(JSON.parse(localStorage.getItem(LS_KEY) ?? '{}').leftOpen).toBe(true)
    } finally {
      Object.defineProperty(window, 'innerWidth', { value: w, configurable: true })
    }
  })

  it('拉回宽屏、重启之后左栏回来了', async () => {
    const w = window.innerWidth
    Object.defineProperty(window, 'innerWidth', { value: 1400, configurable: true })
    try {
      await freshStore()
      const store = (await import('./uiStore')).useUiStore
      store.getState().setRightTab('properties')
      store.getState().setLeftTab('assets')
      store.getState().setLayout('medium')
      store.getState().setShowGrid(false)

      const restarted = await freshStore()
      expect(restarted.leftOpen).toBe(true)
    } finally {
      Object.defineProperty(window, 'innerWidth', { value: w, configurable: true })
    }
  })

  it('窄屏开机不铺右栏覆盖层，但本机存的常驻偏好没被改掉', async () => {
    const w = window.innerWidth
    Object.defineProperty(window, 'innerWidth', { value: 900, configurable: true })
    try {
      const s = await freshStore()
      expect(s.rightOpen).toBe(false)
      s.setShowGrid(false) // 逼一次 persist
      expect(JSON.parse(localStorage.getItem(LS_KEY) ?? '{}').rightOpen).toBe(true)
    } finally {
      Object.defineProperty(window, 'innerWidth', { value: w, configurable: true })
    }
  })

  it('用户自己关掉的那一侧照旧落盘（响应式豁免不是"什么都不记"）', async () => {
    const s = await freshStore()
    s.toggleRight()
    expect(JSON.parse(localStorage.getItem(LS_KEY) ?? '{}').rightOpen).toBe(false)
  })
})

describe('主对话框栈（审计 T35）', () => {
  it('打开就入栈、关掉就出栈；同一个对话框不会在栈里出现两次', async () => {
    await freshStore()
    const { useUiStore, dialogCovered } = await import('./uiStore')
    const s = () => useUiStore.getState()
    s().setExportOpen(true)
    s().setSettingsOpen(true, 'spec')
    s().setStylesOpen(true, { presetId: 'x' })
    expect(s().dialogStack).toEqual(['export', 'settings', 'styles'])
    expect(s().stylesPresetId).toBe('x')
    // 再打开一次已经在栈里的：挪到栈顶，不重复
    s().setExportOpen(true)
    expect(s().dialogStack).toEqual(['settings', 'styles', 'export'])
    expect(dialogCovered(s().dialogStack, 'styles')).toBe(true)
    expect(dialogCovered(s().dialogStack, 'export')).toBe(false)
    s().setExportOpen(false)
    s().setStylesOpen(false)
    expect(s().dialogStack).toEqual(['settings'])
    expect(s().stylesPresetId, '关掉就清').toBeNull()
    s().setSettingsOpen(false)
    expect(s().dialogStack).toEqual([])
  })

  it('关掉设置不改导出面板的开合：它要么一直开着（被盖住），要么本来就没开', async () => {
    await freshStore()
    const { useUiStore } = await import('./uiStore')
    const s = () => useUiStore.getState()
    s().setSettingsOpen(true)
    s().setSettingsOpen(false)
    expect(s().exportOpen).toBe(false)
    s().setExportOpen(true)
    s().setSettingsOpen(true)
    expect(s().exportOpen).toBe(true)
    s().setSettingsOpen(false)
    expect(s().exportOpen).toBe(true)
  })
})

describe('排版时间线是右栏的一个页签（ADR 0101 2026-10-21 修订）', () => {
  beforeEach(() => {
    localStorage.clear()
  })

  it('openTimeline 切到「时间线」页签并展开右栏；再 toggle 回属性页；选中对象也回属性页', async () => {
    await freshStore()
    const { useUiStore: store, isTimelineOpen } = await import('./uiStore')
    const { openTimeline, toggleTimeline } = await import('./actions')
    store.setState({ rightOpen: false, rightTab: 'properties' })
    expect(isTimelineOpen(store.getState())).toBe(false)
    openTimeline()
    expect(store.getState().rightTab).toBe('timeline')
    expect(store.getState().rightOpen).toBe(true)
    expect(isTimelineOpen(store.getState())).toBe(true)
    toggleTimeline()
    expect(store.getState().rightTab).toBe('properties')
    expect(isTimelineOpen(store.getState())).toBe(false)
  })

  it('正在看时间线时选中对象不切走页签；右栏收着时选中仍打开属性页', async () => {
    await freshStore()
    const store = (await import('./uiStore')).useUiStore
    store.setState({ layout: 'wide', rightOpen: true, rightTab: 'timeline', leftOpen: true, leftTab: 'assets', leftPinned: false })
    store.getState().autoShowProperties({ holdAssets: true })
    expect(store.getState().rightTab).toBe('timeline')
    expect(store.getState().leftOpen).toBe(true)
    // 页签留下，素材抽屉照旧让位
    store.getState().autoShowProperties()
    expect(store.getState().rightTab).toBe('timeline')
    expect(store.getState().leftOpen).toBe(false)
    store.setState({ rightOpen: false })
    store.getState().autoShowProperties()
    expect(store.getState().rightOpen).toBe(true)
    expect(store.getState().rightTab).toBe('properties')
  })

  it('刷新后不带着「时间线」页签启动（它依赖打开的排版，是会话态）', async () => {
    localStorage.setItem(LS_KEY, JSON.stringify({ prefsVersion: 2, rightOpen: true, rightTab: 'timeline' }))
    const s = await freshStore()
    expect(s.rightTab).toBe('properties')
  })
})

describe('左栏页签迁移（2026-10 审计 A3）', () => {
  beforeEach(() => {
    localStorage.clear()
  })

  it.each(['canvases', 'layers'])('本机偏好里的旧页签 %s 落到「大纲」', async (old) => {
    localStorage.setItem(LS_KEY, JSON.stringify({ leftTab: old }))
    const s = await freshStore()
    expect(s.leftTab).toBe('outline')
  })

  it.each(['style', 'elements'])('其余页签 %s 原样保留（图内仍是独立页签）', async (tab) => {
    localStorage.setItem(LS_KEY, JSON.stringify({ leftTab: tab }))
    const s = await freshStore()
    expect(s.leftTab).toBe(tab)
  })
})
