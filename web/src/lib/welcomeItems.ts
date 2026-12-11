/**
 * 首次打开的欢迎状态（体验报告 v3.1 第 1 条）要列出的「这个文件夹里的全部图」。**唯一的一份**：欢迎状态的标题计数、
 * 缩略图网格、「以及另外 N 张」、右下角准备卡「欢迎状态可见时不自动弹出」的判断，都从这里出，计数与列出的项数因此恒等。
 *
 * 清单 = 后端两份事实的并集，前端只合并、不判断：
 *
 * 1. 已有的图：素材清单里「看得见的图」（`visibleFigureCards`，一图一卡，ADR 0184）；
 * 2. 尚未生成的图：项目扫描里 `role === 'plot'`、而素材清单里没有任何一张图由它画出的脚本，每个脚本计一项。
 *    判据是「素材清单里有没有这个脚本的图」，不是 `registered`：后端会按脚本静态推断的输出名把还没跑过的脚本也登记上
 *    （真实夹具里 9 个脚本全是 `registered: true`），按 `registered === false` 取会数成 0。
 *
 * 一个脚本可能画出多张图：生成之后清单以素材库为准自动更新，标题计数随之变化（生成前前端不估计张数）。
 */
import type { PanelInfo, ProjectScan, ViewScope } from '@/lib/api'
import { sourceScriptOf, visibleFigureCards } from '@/lib/figureGroup'
import { stemOf } from '@/lib/panelStem'

export type WelcomeItem = { kind: 'figure'; panel: PanelInfo } | { kind: 'script'; script: string }

export const welcomeItemKey = (item: WelcomeItem): string =>
  item.kind === 'figure' ? `figure:${item.panel.id}` : `script:${item.script}`

const dirOf = (path: string): string => {
  const i = path.replace(/\\/g, '/').lastIndexOf('/')
  return i < 0 ? '.' : path.slice(0, i).replace(/\\/g, '/') || '.'
}
const folderKey = (folder: string | undefined): string => (!folder || folder === '.' ? '.' : folder.replace(/\\/g, '/'))

/**
 * 尚未生成的绘图脚本：扫描认定是「画图」的、而素材清单里没有它的图（范围之外被藏起来的图也算有，不重复计一项）。
 *
 * **界面上的去重（不写入来源关系）**：后端推断不出输出名的脚本（如输出名来自命令行参数）旁边，常已有它画出的同名图、
 * 但那张图没有来源脚本——不去重就会把同一张图数两次（图一次、脚本一次）。规则：同一文件夹、去扩展名后同名、
 * 且那张图没有来源脚本时，只算已有的图，脚本不再另列；图已有别的来源脚本、或不在同一文件夹时不合并。
 * 这只影响这一屏的清单与计数，不改素材清单，也不记录「脚本 ↔ 图」的关系。（去扩展名用 `panelStem.stemOf`。）
 */
export function pendingScripts(panels: readonly PanelInfo[], scan: ProjectScan | null): string[] {
  if (!scan) return []
  const drawn = new Set<string>()
  for (const p of panels) {
    const s = sourceScriptOf(p)
    if (s) drawn.add(s)
  }
  // 没有来源脚本的图：「文件夹 / 去扩展名的名字」
  const orphan = new Set<string>()
  for (const p of panels) if (!sourceScriptOf(p)) orphan.add(`${folderKey(p.folder)}/${stemOf(p.id)}`)
  const seen = new Set<string>()
  const out: string[] = []
  for (const t of scan.targets ?? []) {
    if (t.role !== 'plot' || drawn.has(t.script) || seen.has(t.script)) continue
    if (orphan.has(`${folderKey(dirOf(t.script))}/${stemOf(t.script)}`)) continue
    seen.add(t.script)
    out.push(t.script)
  }
  return out
}

export function welcomeItems(panels: readonly PanelInfo[], scope: ViewScope, scan: ProjectScan | null): WelcomeItem[] {
  return [
    ...visibleFigureCards(panels, scope).map((panel): WelcomeItem => ({ kind: 'figure', panel })),
    ...pendingScripts(panels, scan).map((script): WelcomeItem => ({ kind: 'script', script })),
  ]
}

/** 标题下说明里的张数：尚未生成的（0 = 只留第一句） */
export const pendingCount = (items: readonly WelcomeItem[]): number => items.filter((i) => i.kind === 'script').length
