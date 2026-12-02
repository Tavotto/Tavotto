/**
 * 样式变量（ADR 0223 §五）的写入动作：一次修改 = 一步历史——画布上的 `styleTokens` 与被重写的对象在同一次 commit 里，
 * 撤销一步全部退回。取色 / 拖数这类连续动作由调用方（面板）按「手势」包成一个事务（`beginTxn` / `endTxn`）。
 * 重写规则在 `lib/styleTokens`（与后端 `styletokens.py` 同源）：只重写「字面值 == 记录的值」的字段，手改过的保留并断开。
 */
import { msg } from '@/i18n'
import {
  applyCanvasTokenChange,
  applyFrameTokenChange,
  nextOverrides,
  type TokenChange,
  type TokenChangeReport,
} from '@/lib/styleTokens'
import { useDocumentStore } from './documentStore'

const hist = (key: string) => msg(`history.${key}`, undefined, 'workspace')

/** 改画布级样式变量（离散动作——切预设、恢复缺省——调用前先 `finishActiveGesture()`；连续改动由调用方的手势事务包住，别在里面收手势）；回这次重写了几处、几处因被手改过而保留。什么都没变 / 文档只读时回 null */
export function setStyleTokens(change: TokenChange): TokenChangeReport | null {
  let report: TokenChangeReport | null = null
  useDocumentStore.getState().commit(hist('setStyleTokens'), (d) => {
    const before = d.styleTokens
    const over = nextOverrides(before, change)
    if (JSON.stringify(over) === JSON.stringify(before ?? null)) return
    report = applyCanvasTokenChange(d.objects, before, over)
    if (over) d.styleTokens = over
    else delete d.styleTokens
  })
  return report
}

/** 改一个示意图框的框级覆盖（存在它的外框线对象上）；`outlineId` = 外框线对象的 id */
export function setFrameStyleTokens(outlineId: string, change: TokenChange): TokenChangeReport | null {
  let report: TokenChangeReport | null = null
  useDocumentStore.getState().commit(hist('setFrameStyleTokens'), (d) => {
    const outline = d.objects.find((o) => o.id === outlineId) as unknown as { styleTokens?: unknown } | undefined
    if (!outline) return
    const over = nextOverrides(outline.styleTokens, change, true)
    if (JSON.stringify(over) === JSON.stringify(outline.styleTokens ?? null)) return
    report = applyFrameTokenChange(d.objects, outlineId, d.styleTokens, over)
  })
  return report
}
