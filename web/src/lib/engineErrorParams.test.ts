import { describe, expect, it } from 'vitest'
import { EngineError, engineErrorMsg } from './api'
import { formatMessage } from '@/i18n'

/** TeX 工具链失败（后端 `texdiag`）：结构化 params 进文案，`{{error}}` 仍是 traceback 末行 */
const TEX = (code: string, params: Record<string, unknown>, traceback = 'RuntimeError: latex was not able to process') =>
  new EngineError('脚本执行失败: …', traceback, code, '', undefined, undefined, { params })

describe('engineErrorMsg 带结构化 params', () => {
  it('缺宏包：文案里点名缺的文件，不说成缺 Python 包的模块名', () => {
    const text = formatMessage(engineErrorMsg(TEX('tex_package_missing', { command: 'latex', file: 'type1ec.sty' })))
    expect(text).toContain('type1ec.sty')
    expect(text).not.toContain('{{')
  })

  it('缺命令：点名命令', () => {
    const text = formatMessage(engineErrorMsg(TEX('tex_command_missing', { command: 'latex' })))
    expect(text).toContain('latex')
    expect(text).not.toContain('{{')
  })

  it('params 里同名的 error 盖不掉 traceback 末行', () => {
    const text = formatMessage(
      engineErrorMsg(TEX('tex_failed', { error: 'from-params' }, 'Traceback\nValueError: real last line')),
    )
    expect(text).toContain('ValueError: real last line')
    expect(text).not.toContain('from-params')
  })

  it('项目外文件夹读不了：点名文件夹，不露占位符', () => {
    const text = formatMessage(
      engineErrorMsg(TEX('import_folder_unreadable', { folder: '.work_deps' }, 'PermissionError: [Errno 13]')),
    )
    expect(text).toContain('.work_deps')
    expect(text).not.toContain('{{')
  })

  it('私有依赖文件夹是为别的 Python 版本装的：点名文件夹与两个版本，不露占位符', () => {
    const text = formatMessage(
      engineErrorMsg(
        TEX('import_folder_abi_mismatch', { folder: '.kegg_python', abi: '3.12', current: '3.14' }, 'ImportError: cannot import name'),
      ),
    )
    expect(text).toContain('.kegg_python')
    expect(text).toContain('3.12')
    expect(text).toContain('3.14')
    expect(text).not.toContain('{{')
  })

  it('图片内容与扩展名不符：有文件名点名文件，没有就说「这张图片」，不露占位符', () => {
    const base = { claimed: 'PNG', actual: 'JPEG', ext: 'png' }
    const named = formatMessage(engineErrorMsg(TEX('image_format_mismatch', { file: 'a/cell.png', ...base }, 'SyntaxError: not a PNG file')))
    expect(named).toContain('a/cell.png')
    expect(named).toContain('JPEG')
    expect(named).not.toContain('{{')
    const anon = formatMessage(engineErrorMsg(TEX('image_format_mismatch', base, 'SyntaxError: not a PNG file')))
    expect(anon).toContain('这张图片')
    expect(anon).not.toContain('{{')
  })
})

describe('系统安全策略拦下编译扩展（TVD-4H2M）', () => {
  it('四句按策略类别与有无模块名挑，都不露占位符', () => {
    const cases: [Record<string, string>, string][] = [
      [{ policy: 'app_control', winerror: '4551', module: 'pandas' }, 'pandas'],
      [{ policy: 'app_control', winerror: '4551' }, '一个组件'],
      [{ policy: 'group_policy', winerror: '1260', module: 'pandas' }, '组策略'],
      [{ policy: 'group_policy', winerror: '1260' }, '组策略'],
    ]
    const seen = new Set<string>()
    for (const [params, needle] of cases) {
      const text = formatMessage(engineErrorMsg(TEX('module_blocked_by_os_policy', params, 'ImportError: DLL load failed')))
      expect(text).toContain(needle)
      expect(text).not.toContain('{{')
      expect(text).not.toContain('DLL load failed')
      seen.add(text)
    }
    expect(seen.size).toBe(4)
  })
})

it('A newer preview replaces the request without displaying an internal failure', () => {
  const raw = 'PreviewSuperseded request_id=old'
  const err = new EngineError(raw, 'private detail', 'preview_superseded')
  const text = formatMessage(engineErrorMsg(err))
  expect(text).toContain('预览')
  expect(text).not.toMatch(/request_id|private detail|预览不可靠|重新打开|重试/)
  expect(err.message).toBe(raw)
})

describe('进程级失败不再把内部原话直出（SIGKILL / 退出码 / request_id）', () => {
  const raw = '渲染进程退出了：被信号 SIGKILL 结束（0xC0000005）。request_id=r-123'
  it.each(['session_dead', 'protocol_mismatch', 'workerd_dead', 'workerd_unavailable', 'non_finite_response', 'preview_poisoned'])(
    '%s：说一句人话，技术原文留在 EngineError.message / traceback 里',
    (code) => {
      const err = new EngineError(raw, 'tail line', code)
      const text = formatMessage(engineErrorMsg(err))
      expect(text).not.toMatch(/SIGKILL|0xC0000005|request_id|\{\{|^backend\./)
      expect(text.length).toBeGreaterThan(8)
      expect(err.message).toBe(raw)
      expect(err.traceback).toBe('tail line')
    },
  )

  it('公式里认不出的命令：点名它，不露 pyparsing 原文；其余解析错误照旧透出末行', () => {
    const bad = (last: string) => formatMessage(engineErrorMsg(new EngineError('x', `Traceback\n${last}`, 'script_error')))
    const text = bad("ParseFatalException: Unknown symbol: \\nosuchcmd, found '\\'  (at char 0), (line:1, col:1)")
    expect(text).toContain('\\nosuchcmd')
    expect(text).not.toContain('ParseFatalException')
    expect(bad('ParseException: Expected end of text')).toContain('Expected end of text')
  })

  it('请求没到本机服务：不露浏览器的英文原文；别的 TypeError 照旧', () => {
    expect(formatMessage(engineErrorMsg(new TypeError('Failed to fetch')))).not.toContain('fetch')
    expect(formatMessage(engineErrorMsg(new TypeError('x is not a function')))).toContain('x is not a function')
  })
})
