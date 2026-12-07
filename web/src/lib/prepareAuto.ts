/**
 * 哪些文件「一选中就让 AI 整理」（ADR 0215 修订 2026-12-07）：这些格式的原始内容只是中间量（逐原子 / 逐记录、按帧存放、混着说明的输出），
 * 直接当表格画出来没有科研意义，要写脚本算出派生量才行。纯函数，只看文件名（后缀或没有后缀的约定文件名）。
 * 后缀与后端 `databinding` 的数据文件后缀集合对齐（`xyz` / `lammpstrj` / `dump` / `log` / `out`），另加后端整理会话认得的结构 / 轨迹格式
 * （`gro`、VASP 的 POSCAR / CONTCAR / XDATCAR / OUTCAR 这类没有后缀的文件名）。
 */
export const SCRIPT_SUFFIXES: readonly string[] = ['lammpstrj', 'dump', 'xyz', 'gro', 'log', 'out']
export const SCRIPT_BASENAMES: readonly string[] = ['xdatcar', 'outcar', 'poscar', 'contcar']

export function needsScriptByName(path: string): boolean {
  const base = (path.split(/[\\/]/).pop() ?? '').toLowerCase()
  if (SCRIPT_BASENAMES.includes(base) || SCRIPT_BASENAMES.some((b) => base.startsWith(`${b}.`))) return true
  if (base.startsWith('log.')) return true // LAMMPS 默认的日志名 log.lammps
  const dot = base.lastIndexOf('.')
  return dot > 0 && SCRIPT_SUFFIXES.includes(base.slice(dot + 1))
}
