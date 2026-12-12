/**
 * 项目文件夹被改名 / 挪走之后「重新选择文件夹」（B4）。
 *
 * 保存撞上后端 409 `project_folder_missing`（或自动保存回 `folder_missing`）时，编辑一直留在本机槽位。
 * 用户在顶栏点「重新选择文件夹」→ 选新位置 → 这里把**当前内存里这一份**接到新项目里继续：
 *
 *  1. 经 `projectStore.open` 打开选中的文件夹（与普通切项目同一条路：认领、恢复协调、扫描都照常）；
 *  2. 旧文档**真正被换下的那一刻**留下它的最后内容（不经后端槽位——槽位那一笔可能还在队列里）。不能在打开之前拍：
 *     等后端响应期间画布照样能编辑，拿旧快照装回去会把那几笔盖掉；
 *  3. 新项目里没有这份排版（选的不是被挪走的那个文件夹，或它的历史里没有）→ 把快照装回来、归属转给新项目、立刻写进项目；
 *     新项目的恢复协调已经找回了同一份（选的就是被挪走的文件夹）→ 什么都不替用户换，只补一笔写入。
 *
 * 复用的都是现成的：`openProject` 的认领流程（ADR 0211）、`switchDocument`（最近文档同一个装入原语）、
 * `claimDocumentOnEdit`（显式打开别的项目的排版、编辑后归属转给当前项目）。本文件不另造一套「重新定位」。
 */
import { create } from 'zustand'
import { isDesktop, pickDirectory } from '@/lib/desktop'
import { msg, t as translate } from '@/i18n'
import {
  clearProjectFolderMissing,
  claimDocumentOnEdit,
  flushAutosave,
  isDocumentPlaceholder,
  projectFromState,
  useDocumentStore,
} from './documentStore'
import { useProjectStore } from './projectStore'
import { useUiStore } from './uiStore'
import { backendErrorMsg } from '@/lib/api'

interface RelocateState {
  /** 浏览器版（没有系统选择器）：打开服务器端目录浏览器 */
  browsing: boolean
  busy: boolean
  setBrowsing: (v: boolean) => void
}

export const useRelocateStore = create<RelocateState>((set) => ({
  browsing: false,
  busy: false,
  setBrowsing: (v) => set({ browsing: v }),
}))

/** 选好了新位置：把当前这一份接过去。返回是否接成功 */
export async function relocateProjectTo(path: string): Promise<boolean> {
  const relocate = useRelocateStore
  if (relocate.getState().busy) return false
  relocate.setState({ busy: true })
  try {
    const before = useDocumentStore.getState()
    let carried = { id: before.documentId, project: before.buildProject() }
    // 每次换文档都记下被换下的那份，直到换上的是切项目的占位：等待期间用户另开了一份排版，接过去的就是后开的那份
    let leftOldProject = false
    const unsubscribe = useDocumentStore.subscribe((s, prev) => {
      if (leftOldProject || s.documentId === prev.documentId) return
      carried = { id: prev.documentId, project: projectFromState(prev) }
      leftOldProject = isDocumentPlaceholder()
    })
    // 本机槽位先落一笔（同步的那部分），再去换项目：切项目本身也会冲刷，这里是兜底
    flushAutosave(true, false)
    try {
      await useProjectStore.getState().open(path)
    } finally {
      unsubscribe()
    }
    const after = useDocumentStore.getState()
    if (after.documentId !== carried.id) {
      const ok = await after.switchDocument(carried.project, carried.id)
      if (!ok) return false
    }
    // 归属转给新项目，并立刻把这一份写进去（不等 5 秒的节奏）
    claimDocumentOnEdit()
    clearProjectFolderMissing()
    flushAutosave(true, true)
    return true
  } catch (e) {
    // 选的文件夹打不开：改动仍在本机，出路就是换一个文件夹再选
    useUiStore.getState().setStatus(backendErrorMsg(e), 'error', {
      action: { label: msg('docBanner.folderMissingChoose', undefined, 'workspace'), run: () => void startRelocate() },
    })
    return false
  } finally {
    relocate.setState({ busy: false })
  }
}

/** 顶栏的「重新选择文件夹」：桌面壳开系统选择器，浏览器版开目录浏览器（由 `ProjectRelocateHost` 渲染） */
export async function startRelocate(): Promise<void> {
  if (useRelocateStore.getState().busy) return
  if (isDesktop()) {
    const picked = await pickDirectory(translate('docBanner.folderMissingPickTitle', { ns: 'workspace' }))
    if (picked) await relocateProjectTo(picked)
    return
  }
  useRelocateStore.getState().setBrowsing(true)
}
