/**
 * 导出文件夹的显示串：「位置」行、结果块、回执胶囊、项目包回执共用这一份（缩写必须一致）。
 */
import { describe, expect, it } from 'vitest'

import { exportLocationDisplay, projectRelativeLocation } from './exportLocation'

const mac = { figures_dir: '/Users/ann/paper', name: 'Paper', home_dir: '/Users/ann' }
const win = { figures_dir: 'C:\\Users\\王小明\\论文', name: '论文', home_dir: 'C:\\Users\\王小明' }

describe('exportLocationDisplay', () => {
  it('项目内：项目名 / 相对路径', () => {
    expect(exportLocationDisplay('/Users/ann/paper/exports', mac)).toBe('Paper / exports')
    expect(exportLocationDisplay('/Users/ann/paper', mac)).toBe('Paper')
  })

  it('项目外：家目录缩成 ~，其余原样（交给中间省略控件收窄）', () => {
    expect(exportLocationDisplay('/Users/ann/Desktop/图表', mac)).toBe('~/Desktop/图表')
    expect(exportLocationDisplay('/Volumes/Data/out', mac)).toBe('/Volumes/Data/out')
  })

  it('Windows：反斜杠、盘符、非 ASCII 都正确', () => {
    expect(exportLocationDisplay('C:\\Users\\王小明\\论文\\exports\\2026', win)).toBe('论文 / exports/2026')
    expect(exportLocationDisplay('C:\\Users\\王小明\\Desktop\\图', win)).toBe('~\\Desktop\\图')
    expect(exportLocationDisplay('D:\\出图\\最终', win)).toBe('D:\\出图\\最终')
  })

  it('没有项目信息：原样返回；同名前缀的兄弟目录不算项目内', () => {
    expect(exportLocationDisplay('/a/b', null)).toBe('/a/b')
    expect(projectRelativeLocation('/w/p2/export', '/w/p', 'p')).toBeNull()
  })
})
