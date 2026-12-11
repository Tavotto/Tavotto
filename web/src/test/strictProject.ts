import { emptyProject, type ProjectDocument } from '@/types/document'

/**
 * 夹具按课题组规范（界面名「严格检查」，`lab-publication-v1`）造问题的空项目。
 *
 * 没绑规范的画布检查依据是「通用可读性」（ADR 0029 §6e），几乎不报版式问题；这些用例要的是严格版式的问题，
 * 所以把每张画布显式绑到 `lab-publication-v1`——绑定只带 id，规则按全局 / 内置清单现值解析。
 */
export function strictProject(): ProjectDocument {
  const project = emptyProject()
  return {
    ...project,
    canvases: project.canvases.map((c) => ({ ...c, profile: { id: 'lab-publication-v1' } })),
  }
}
