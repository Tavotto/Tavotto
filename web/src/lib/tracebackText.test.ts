import { describe, expect, it } from 'vitest'
import { displayTraceback } from './tracebackText'

const engine = (n: number) =>
  `  File "/home/user/tavotto/src/tavotto/engine/worker.py", line ${n}, in build\n    self.build(timings)\n`
const user = `  File "/proj/fig8_broken.py", line 7, in <module>\n    y = undefined_variable + 1\n`

describe('displayTraceback：只在展示时去掉开头的 Tavotto 自己的帧', () => {
  it('开头的引擎帧被去掉，用户帧与异常行保留', () => {
    const tb = `Traceback (most recent call last):\n${engine(2961)}${engine(3010)}${user}NameError: name 'undefined_variable' is not defined\n`
    const out = displayTraceback(tb)
    expect(out).not.toContain('worker.py')
    expect(out).toContain('Traceback (most recent call last):')
    expect(out).toContain('fig8_broken.py')
    expect(out).toContain('NameError')
  })

  it('Windows 路径也认', () => {
    const tb = `Traceback (most recent call last):\n  File "C:\\Program Files\\Tavotto\\tavotto\\engine\\worker.py", line 1, in x\n${user}ValueError: x\n`
    expect(displayTraceback(tb)).not.toContain('worker.py')
  })

  it('全是引擎帧（Tavotto 自己的错）：原样保留，不把线索删光', () => {
    const tb = `Traceback (most recent call last):\n${engine(1)}${engine(2)}RuntimeError: boom\n`
    expect(displayTraceback(tb)).toBe(tb)
  })

  it('用户帧之后出现的引擎帧不动；没有 traceback 头的文本原样', () => {
    const tb = `Traceback (most recent call last):\n${engine(1)}${user}${engine(9)}KeyError: 1\n`
    const out = displayTraceback(tb)
    expect(out).toContain('line 9')
    expect(out).not.toContain('line 1,')
    expect(displayTraceback('plain text')).toBe('plain text')
  })

  it('链式异常的每一段各自处理', () => {
    const block = `Traceback (most recent call last):\n${engine(1)}${user}KeyError: 1\n`
    const tb = `${block}\nDuring handling of the above exception, another exception occurred:\n\n${block}`
    expect(displayTraceback(tb).match(/worker\.py/g)).toBeNull()
  })
})

import { scriptErrorSummary } from './tracebackText'

describe('scriptErrorSummary：状态行用的一句话（异常 + 用户脚本里出错的行号）', () => {
  const tb = `Traceback (most recent call last):\n${engine(1)}${user}NameError: name 'undefined_variable' is not defined\n`
  it('取最后一行异常与脚本文件里最内层那一帧的行号', () => {
    expect(scriptErrorSummary(tb, 'fig8_broken.py')).toEqual({
      error: "NameError: name 'undefined_variable' is not defined",
      line: 7,
    })
  })
  it('脚本是子目录里的：按路径结尾匹配（含反斜杠）', () => {
    const w = `Traceback (most recent call last):\n  File "C:\\proj\\sub\\a.py", line 3, in <module>\n    x\nValueError: bad\n`
    expect(scriptErrorSummary(w, 'sub/a.py')).toEqual({ error: 'ValueError: bad', line: 3 })
  })
  it('找不到脚本帧：只有异常，没有行号；没有 traceback：null', () => {
    expect(scriptErrorSummary(tb, 'other.py')?.line).toBeNull()
    expect(scriptErrorSummary('', 'a.py')).toBeNull()
  })
})
