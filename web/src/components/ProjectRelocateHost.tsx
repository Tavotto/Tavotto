import { useTranslation } from 'react-i18next'
import { relocateProjectTo, useRelocateStore } from '@/store/projectRelocate'
import { useProjectStore } from '@/store/projectStore'
import { parentDir } from '@/lib/scriptImport'
import { DirBrowser } from './DirBrowser'

/**
 * 「重新选择文件夹」的浏览器版选择器（B4）：桌面壳用系统选择器（`startRelocate` 直接开），浏览器版没有它，
 * 开服务器端目录浏览器。挂在 App 顶层、不放进顶栏说明块——说明块点外面会收起，目录浏览器会被一起卸掉。
 */
export function ProjectRelocateHost() {
  const { t } = useTranslation('workspace')
  const browsing = useRelocateStore((s) => s.browsing)
  const lostPath = useProjectStore((s) => s.project?.figures_dir)
  if (!browsing) return null
  return (
    <DirBrowser
      mode="open"
      title={t('docBanner.folderMissingPickTitle')}
      // 改名 / 挪走的文件夹多半还在旁边：从原位置的上一级开始找（它也不在了，浏览器自己给出最近的上级）
      initialPath={lostPath ? parentDir(lostPath) : undefined}
      onClose={() => useRelocateStore.getState().setBrowsing(false)}
      onPick={(path) => {
        useRelocateStore.getState().setBrowsing(false)
        void relocateProjectTo(path)
      }}
    />
  )
}
