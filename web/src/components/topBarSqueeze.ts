import { createContext, useCallback, useContext, useLayoutEffect, useRef, useState, type RefObject } from 'react'

/**
 * 顶栏按实际宽度逐级收起（2026-12-18，多语言排版）。
 *
 * 顶栏的字宽随语言变化很大（德语「Version behalten」「Zur Durchsicht teilen」比英文长一倍），
 * 固定断点（900）挡不住 900–1300 之间的重叠。这里量顶栏**实际**放不放得下，放不下就按下面的顺序
 * 一级一级收，放得下再一级一级放回来。顺序 = 先收最不要紧的字，名字最后才截断：
 *
 * 1. 保存状态只留图标 + 时间（「已于 14:52 保存」→ 硬盘图标 + 14:52）
 * 2. 「命名排版」与期刊胶囊只留图标（书签 / 书，名字进气泡与读屏）
 * 3. 「分享审阅」只留图标
 * 4. 保存状态只留图标
 * 5. 项目名只留文件夹图标
 * 6. 文档名才开始截断（保留最小宽度）
 *
 * 量法：所需宽度 = 左组内容的右沿 + 两组间距 + 右组宽度，与顶栏内宽比。收起某一级时记下「这一级之前需要多宽」，
 * 顶栏宽到那个数（+ 回差）才放回来——右组（分享审阅）参与收起，所以必须连右组一起算，否则会来回跳。
 * 文字、名字、语言一变，记下的宽度作废，从第 0 级重新量（`resetKey`）。
 * 只管 900 及以上；更窄时顶栏本来就只留图标，停在第 0 级。
 * 没有布局的环境（jsdom）里量出来全是 0，永远停在第 0 级，现有测试不受影响。
 */
export const SQUEEZE = {
  saveTime: 1,
  keepIcon: 2,
  reviewIcon: 3,
  saveIcon: 4,
  projectIcon: 5,
  truncateNames: 6,
} as const
export const SQUEEZE_MAX = 6
/** 放回上一级要多留的余量，免得在临界宽度上来回跳 */
const HYSTERESIS = 8
/** 与顶栏 `max-[899px]`、`useWideTopBar` 同一条线 */
const WIDE_QUERY = '(min-width: 900px)'

export const TopBarSqueezeContext = createContext(0)

/** 顶栏收起到第几级（0 = 全展开）；顶栏以外渲染这些组件时是 0 */
export function useTopBarSqueeze(): number {
  return useContext(TopBarSqueezeContext)
}

function measure(header: HTMLElement, left: HTMLElement, right: HTMLElement): { inner: number; need: number } {
  const cs = getComputedStyle(header)
  const inner = header.clientWidth - (parseFloat(cs.paddingLeft) || 0) - (parseFloat(cs.paddingRight) || 0)
  const gap = parseFloat(cs.columnGap) || 0
  const origin = left.getBoundingClientRect().left
  let extent = 0
  for (const child of Array.from(left.children)) {
    const r = child.getBoundingClientRect()
    if (r.width === 0 && r.height === 0) continue // display: contents / 不渲染的占位
    extent = Math.max(extent, r.right - origin)
  }
  return { inner, need: extent + gap + right.getBoundingClientRect().width }
}

export function useTopBarSqueezeLevel(
  headerRef: RefObject<HTMLElement | null>,
  leftRef: RefObject<HTMLElement | null>,
  rightRef: RefObject<HTMLElement | null>,
  resetKey: string,
): number {
  const [level, setLevel] = useState(0)
  const levelRef = useRef(0)
  levelRef.current = level
  // needs[L] = 停在第 L 级时整条顶栏需要多宽（收到 L + 1 那一刻量的）
  const needs = useRef<number[]>([])
  // 换了内容、要回第 0 级重量：第 0 级真正渲染出来之前不量——否则拿旧级别量出的「放不下」会
  // `setLevel(L + 1)` 盖掉排队中的 `setLevel(0)`，低几级的宽度记不下，窗口再宽也放不回来
  const resetPending = useRef(false)

  const check = useCallback(() => {
    const header = headerRef.current
    const left = leftRef.current
    const right = rightRef.current
    if (!header || !left || !right) return
    const L = levelRef.current
    if (resetPending.current) {
      if (L !== 0) return
      resetPending.current = false
    }
    // 窄于 900 顶栏本来就只留图标（CSS 的 `max-[899px]`，「命名排版」收进排版菜单）：那一档不归这里管
    if (typeof matchMedia !== 'undefined' && !matchMedia(WIDE_QUERY).matches) {
      if (L !== 0) {
        needs.current = []
        setLevel(0)
      }
      return
    }
    const { inner, need } = measure(header, left, right)
    if (inner <= 0) return
    if (need > inner + 0.5) {
      if (L < SQUEEZE_MAX) {
        needs.current[L] = need
        setLevel(L + 1)
      }
      return
    }
    const prev = needs.current[L - 1]
    if (L > 0 && prev !== undefined && inner >= prev + HYSTERESIS) setLevel(L - 1)
  }, [headerRef, leftRef, rightRef])

  // 内容变了（语言、名字、保存位置……）：记下的宽度不再可信，从头量
  const lastKey = useRef(resetKey)
  useLayoutEffect(() => {
    if (lastKey.current === resetKey) return
    lastKey.current = resetKey
    needs.current = []
    if (levelRef.current !== 0) resetPending.current = true
    setLevel(0)
  }, [resetKey])

  // 每次渲染后量一次（收 / 放一级后接着量下一级，绘制前就停在合适的一级，不闪）
  useLayoutEffect(() => {
    check()
  })

  // 尺寸变化：窗口、右组（教程胶囊关掉、更新提示出现）、左组各项（保存状态换字、命名排版出现）
  useLayoutEffect(() => {
    if (typeof ResizeObserver === 'undefined') return
    const header = headerRef.current
    const left = leftRef.current
    const right = rightRef.current
    if (!header || !left || !right) return
    let frame = 0
    const schedule = () => {
      cancelAnimationFrame(frame)
      frame = requestAnimationFrame(check)
    }
    const ro = new ResizeObserver(schedule)
    const observeAll = () => {
      ro.disconnect()
      ro.observe(header)
      ro.observe(right)
      for (const c of Array.from(left.children)) ro.observe(c)
      for (const c of Array.from(right.children)) ro.observe(c)
    }
    observeAll()
    const mo =
      typeof MutationObserver === 'undefined'
        ? null
        : new MutationObserver(() => {
            observeAll()
            schedule()
          })
    mo?.observe(left, { childList: true })
    mo?.observe(right, { childList: true })
    return () => {
      cancelAnimationFrame(frame)
      ro.disconnect()
      mo?.disconnect()
    }
  }, [check, headerRef, leftRef, rightRef])

  return level
}
