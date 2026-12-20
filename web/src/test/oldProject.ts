import { emptyProject, type ProjectDocument } from '@/types/document'

/**
 * 分期 4 之前建的项目（没有 `textBoxCentering` 字段，ADR 0241）：图上不带项目默认的文字居中标记。
 *
 * 新建项目从此写 `glyph`，每张脚本现画的图会多一条派生的 `figure.text_box_centering`。与文字居中无关、
 * 断言精确 override 列表 / 渲染请求的用例用这个夹具，测的是它们自己的行为；新项目下那条标记与各处判据的
 * 交互另有专门的用例（`store/textBoxCentering.test.ts` 及各判据旁的 glyph 用例）。
 */
export function oldProject(): ProjectDocument {
  const { textBoxCentering: _newProjectOnly, ...pd } = emptyProject()
  return pd
}

