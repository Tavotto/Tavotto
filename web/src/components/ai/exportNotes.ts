/** 导出那一刻排版还有没保存的改动的会话（`ai.done` 到的时候记；页面刷新后没有，不猜） */
const unsaved = new Set<string>()

export const markExportedWhileUnsaved = (sessionId: string): void => void unsaved.add(sessionId)
export const exportedWhileUnsaved = (sessionId: string): boolean => unsaved.has(sessionId)
