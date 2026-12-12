/**
 * 「复制修复说明」的正文（脚本出错卡，UX 3.1 第 3 条）：纯函数，**只拼接报告里已有的事实**，按界面语言输出，
 * 用户把它粘贴给编写这份脚本的 AI 工具。
 *
 * 隐私：这段文字只写进本机剪贴板（用户点了才写）。`excerpt` 是用户源码，从不进遥测与诊断包（ADR 0134 白名单不含它）；
 * 这里不读运行参数（argv 值）——报告里本来就没有，也不去别处取。没有行号 / 没有代码片段时对应一节整节省略。
 */
import { t as translate } from '@/i18n'
import type { Locale } from '@/i18n/locale'
import type { PreparationReport } from '@/lib/api'
import { displayTraceback } from '@/lib/tracebackText'
import { scriptErrorLine } from '@/lib/scriptErrorText'

const ft = (lng: Locale, key: string, values?: Record<string, unknown>) =>
  translate(`prep.fixPrompt.${key}`, { ns: 'workspace', lng, ...(values ?? {}) }) as string

/** 报告里的 Python 版本：只有参数表单那一份载荷带它（`script_arguments` 的 `schema.python_version`）；没有就不写 */
function pythonVersionOf(report: PreparationReport): string | null {
  const req = report.requirements.find((r) => r.kind === 'script_arguments')
  const v = req?.kind === 'script_arguments' ? req.payload.schema.python_version : null
  return typeof v === 'string' && v ? v : null
}

/**
 * `script`：脚本文件名（不是路径）。完整错误信息里的绝对路径原样保留——剪贴板只在本机，规格允许
 * （UX 3.1 第 3.2 节；项目根换占位只是【建议】，前端拿不到项目根，不自己猜）。
 */
export function buildFixPrompt(report: PreparationReport, script: string, lang: Locale): string {
  const error = report.result?.error
  const params = error?.params
  const traceback = error?.traceback ?? ''
  const lines = traceback.split('\n').map((l) => l.trim()).filter(Boolean)
  const last = lines[lines.length - 1] ?? ''
  const line = scriptErrorLine(params?.line)
  const excerpt = Array.isArray(params?.excerpt) ? params.excerpt : []
  const version = pythonVersionOf(report)
  const kind = report.environment?.kind ?? null
  const envName = kind ? (translate(`prep.env.${kind}`, { ns: 'workspace', lng: lang }) as string) : ''

  const out: string[] = [ft(lang, 'intro'), '']
  out.push(ft(lang, 'script', { script }))
  if (last) out.push(ft(lang, 'error', { error: last }))
  if (line !== null) out.push(ft(lang, 'location', { line }))
  if (excerpt.length > 0 && line !== null) {
    out.push(ft(lang, 'code'))
    const width = String(Math.max(...excerpt.map((r) => r.n))).length
    for (const r of excerpt) out.push(`    ${String(r.n).padStart(width)} | ${r.text}`)
  }
  const env = [version ? `Python ${version}` : '', envName].filter(Boolean).join(' · ')
  if (env) out.push(ft(lang, 'env', { env }))
  if (traceback) out.push(ft(lang, 'full'), displayTraceback(traceback))
  return out.join('\n')
}
