/**
 * 能动手的那一站（精修，`interactive`）里，舞台压淡的部分对辅助技术与键盘也一并「不在场」。
 *
 * 舞台把这一步用不到的区域压淡（`stage.css` 里 `:root[data-stage-…] …{ opacity: <1 }` 的规则），好让用户只看要操作的那一处；
 * 但压淡的文字对比度达不到 4.5:1，读屏和 Tab 却照样走得到它们。2026-12-12 维护者定：压淡的部分标 `inert`（不可聚焦、
 * 对辅助技术隐藏、也不接点击），外观不变；要操作的那一行和画布照常可用。按 WCAG 1.4.3，当前不可用的界面部分不受对比度要求约束。
 *
 * **单一事实来源是 `stage.css` 本身**：运行时从舞台的样式表里读出「选择器带 `data-stage-`、不透明度小于 1」的规则，
 * 用它们的选择器找元素——改了压淡规则，这里自动跟着变，不另抄一份清单。只读舞台自己的样式（选择器里有 `data-stage-`），
 * 产品组件的样式不碰。
 */

const MARK = 'data-stage-dim-inert'

/** 样式表里「舞台压淡」规则的选择器（含当前生效的 @media 里的） */
export function stageDimSelectors(doc: Document): string[] {
  const out: string[] = []
  const walk = (rules: CSSRuleList) => {
    for (const rule of Array.from(rules)) {
      if ('cssRules' in rule && 'media' in rule) {
        const media = (rule as CSSMediaRule).media.mediaText
        if (!media || doc.defaultView?.matchMedia(media).matches) walk((rule as CSSMediaRule).cssRules)
        continue
      }
      const style = (rule as CSSStyleRule).style
      const sel = (rule as CSSStyleRule).selectorText
      if (!style || !sel || !sel.includes('data-stage-')) continue
      const op = style.getPropertyValue('opacity').trim()
      if (op !== '' && Number.parseFloat(op) < 1) out.push(sel)
    }
  }
  for (const sheet of Array.from(doc.styleSheets)) {
    let rules: CSSRuleList
    try {
      rules = sheet.cssRules
    } catch {
      continue // 跨源样式表读不了，舞台自己的不会是跨源
    }
    walk(rules)
  }
  return out
}

/** 按当前根属性重算：命中压淡规则的元素标 `inert`，不再命中的摘掉（只摘自己标的） */
export function syncDimInert(doc: Document, enabled: boolean): void {
  const want = new Set<Element>()
  if (enabled) {
    for (const sel of stageDimSelectors(doc)) {
      let hits: NodeListOf<Element>
      try {
        hits = doc.querySelectorAll(sel)
      } catch {
        continue // 引擎不认的选择器（如旧引擎的 :has）跳过，与 CSS 一侧同样不生效
      }
      hits.forEach((el) => want.add(el))
    }
  }
  doc.querySelectorAll(`[${MARK}]`).forEach((el) => {
    if (want.has(el)) return
    el.removeAttribute(MARK)
    el.removeAttribute('inert')
  })
  for (const el of want) {
    if (el.hasAttribute('inert') && !el.hasAttribute(MARK)) continue // 产品自己标的 inert 不归这里管
    el.setAttribute(MARK, '')
    el.setAttribute('inert', '')
  }
}

/** 跟着 DOM 变化（右栏换行、选中变化）重算，一帧最多一次；返回停止函数（停止时摘掉全部标记） */
export function watchDimInert(doc: Document, enabled: boolean): () => void {
  let frame = 0
  const schedule = () => {
    if (frame) return
    frame = doc.defaultView!.requestAnimationFrame(() => {
      frame = 0
      syncDimInert(doc, enabled)
    })
  }
  syncDimInert(doc, enabled)
  if (!enabled) return () => {}
  const obs = new MutationObserver((records) => {
    // 自己改 inert / 标记引起的属性变化不再触发
    if (records.every((r) => r.type === 'attributes' && (r.attributeName === 'inert' || r.attributeName === MARK))) return
    schedule()
  })
  obs.observe(doc.body, { subtree: true, childList: true, attributes: true, attributeFilter: ['data-prop', 'data-row-grid', 'class'] })
  return () => {
    obs.disconnect()
    if (frame) doc.defaultView!.cancelAnimationFrame(frame)
    syncDimInert(doc, false)
  }
}
