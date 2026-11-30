// 绑定对话框挑「哪个图元是数据」的启发式：对话框排序与 store 默认值共用一份。

const NEUTRAL = /^(none|transparent|#000(000)?|#fff(fff)?|black|white|rgb\(0, ?0, ?0\)|rgb\(255, ?255, ?255\))$/i
const CHROME_ID = /^(spine|xtick|ytick|tick|axes|patch|text|legend|grid|matplotlib)/i

/** 图元自己的颜色（描边优先）；黑白 / 无色返回 undefined。 */
export function inkOf(n: { stroke?: string, fill?: string }): string | undefined {
  for (const c of [n.stroke, n.fill]) if (c && !NEUTRAL.test(c.trim())) return c
  return undefined
}

/** 越像数据图元越靠前：有颜色 → 普通图元 → 坐标轴 / 刻度等框架 → 容器组。 */
export function graphicRank(n: { id: string, tag: string, stroke?: string, fill?: string }): number {
  if (n.tag === 'g') return 3
  if (CHROME_ID.test(n.id)) return 2
  return inkOf(n) ? 0 : 1
}
