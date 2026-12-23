/**
 * 导出文件夹在界面上怎么写：「位置」行、导出结果块的「已保存到…」、画布底部的回执胶囊、导出项目包的回执，
 * 四处共用这一份，缩写永远一致。只用于**显示**；全路径放在 title / 复制里，不许消失。
 */
import { abbreviateHome, dirTail } from './pathDisplay'

/**
 * 位置的显示串：位于项目文件夹里 → `项目名 / 相对路径`（一眼认出是哪个项目，不再被长前缀从左挤掉）；
 * 项目外（或没有项目信息）→ null，由调用方退化为「家目录缩成 ~ + 中间省略」。
 */
export function projectRelativeLocation(
  exportDir: string,
  projectDir: string | null | undefined,
  projectName: string | null | undefined,
): string | null {
  if (!projectDir) return null
  const root = projectDir.replace(/[\\/]+$/, '')
  if (!root || !exportDir.startsWith(root)) return null
  const c = exportDir.charAt(root.length)
  const rest = exportDir.slice(root.length).replace(/^[\\/]+/, '').replace(/[\\/]+$/, '')
  if (exportDir.length > root.length && c !== '/' && c !== '\\') return null
  const head = projectName || dirTail(root)
  return rest ? `${head} / ${rest.replace(/\\/g, '/')}` : head
}

/** 导出文件夹的显示串：项目内 `项目名 / 相对路径`，项目外 `~` 缩写后的原路径（交给中间省略控件收窄）。 */
export function exportLocationDisplay(
  exportDir: string,
  project: { figures_dir?: string | null; name?: string | null; home_dir?: string | null } | null | undefined,
): string {
  return (
    projectRelativeLocation(exportDir, project?.figures_dir, project?.name) ??
    abbreviateHome(exportDir, project?.home_dir)
  )
}
