/** 写回确认框列出的目标文件（QA 1207 P2-10、Codex #2665）：只列磁盘上确有的，含被同名 PDF 让位隐藏的 PNG */
import { describe, expect, it } from 'vitest'
import { writeBackTargetNames } from './UpdateSourceButton'

describe('writeBackTargetNames', () => {
  it('只有 PDF：只列 PDF，不凭空列 PNG', () => {
    expect(writeBackTargetNames('figs/a.pdf', { 'figs/a.pdf': {} })).toEqual(['a.pdf'])
  })
  it('同名 PNG 被 PDF 让位、不在素材清单里：后端报 write_back_twins 时一并列出', () => {
    expect(writeBackTargetNames('figs/a.pdf', { 'figs/a.pdf': { write_back_twins: ['a.png'] } })).toEqual([
      'a.pdf',
      'a.png',
    ])
  })
  it('两者都在素材清单里：都列', () => {
    expect(writeBackTargetNames('a.png', { 'a.png': {}, 'a.pdf': {} })).toEqual(['a.pdf', 'a.png'])
  })
})
