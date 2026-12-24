import { msg } from '@/i18n'
import { fetchLayout } from '@/lib/api'
import { projectWriteEnabled } from '@/lib/autosaveProject'
import { rememberLayoutRevision } from '@/lib/layoutRevision'
import { normalizeLayout, tooNewSchema } from '@/lib/migrate'
import { openLayoutDocument } from '@/store/actions'
import { activeProjectFile, saveNow, useDocumentStore } from '@/store/documentStore'
import { captureSaveContext, stillCurrent, type SaveContext } from '@/store/saveContext'
import { useUiStore } from '@/store/uiStore'

/**
 * 打开项目里的一份排版（`/api/layouts/<名>`）——「打开排版」对话框与左栏「项目」里的排版列表同走这一条。
 * `skipped` = 读回来之前项目 / 排版已经换了，什么都没打开；`too_new` = 来自更新的版本，已挂横条。读不到时抛出，由调用方报错。
 */
export async function openProjectLayout(
  target: string,
  ctx: SaveContext = captureSaveContext(),
): Promise<'opened' | 'too_new' | 'skipped' | 'cancelled'> {
  const pj = ctx.pj
  // 重开**当前文档绑定的同一个项目文件**：切换文档时旧文档会冲刷一次写进项目，那一笔会推进这个文件的修订号。
  // 先等它写完再读，读到的才是最新的修订号当基线；否则基线是冲刷之前的旧值，下一次自动保存撞上「别处有改动」的假冲突
  if (projectWriteEnabled() && activeProjectFile()?.name === target) await saveNow()
  const { doc, revision, file } = await fetchLayout(target)
  // 来自更新的 Tavotto（schema 比本构建认得的新）：**不打开、不记基线**，挂「来自更新的 Tavotto」
  // 横条（桌面主按钮「检查更新」）。必须在 normalizeLayout 之前判：它认不出的形状会落成一份
  // 空白文档，打开后 ⌘S 就拿空白把磁盘上那份新格式盖掉（#1920 合同「打开排版」那一格）。
  const tooNew = tooNewSchema(doc)
  if (tooNew !== null) {
    if (!stillCurrent(ctx)) return 'skipped'
    useDocumentStore.setState({ docNotice: { kind: 'schema_too_new', docId: `layout:${target}`, schema: tooNew } })
    return 'too_new'
  }
  // 读到了就记下基线：之后覆盖这个名字不必再打扰用户一次（事实，记在 ctx 名下）
  rememberLayoutRevision(target, revision, pj)
  // 切走了就不打开、不碰此刻的对话框，在状态条上说出来
  if (!stillCurrent(ctx)) {
    useUiStore.getState().setStatus(msg('layout.openSkipped', { name: target }, 'dialogs'), 'error')
    return 'skipped'
  }
  // 从项目里打开的排版绑定那个文件：之后 ⌘S 写回它，基线是这次读到的那一份
  const opened = await openLayoutDocument(
    normalizeLayout(doc, target),
    pj && file ? { projectId: pj, name: target, file, revision, dirty: false } : undefined,
  )
  return opened ? 'opened' : 'cancelled'
}
