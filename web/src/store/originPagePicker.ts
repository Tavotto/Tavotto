import { create } from 'zustand'

interface PageRequest {
  name: string
  pages: string[]
  thumbnails: Map<string, string>
  layerCount?: number
  resolve: (pages: string[]) => void
}

export const useOriginPagePicker = create<{ request: PageRequest | null }>(() => ({ request: null }))

export function originPreviewSlice(file: File, span: unknown): Blob | null {
  if (!Array.isArray(span) || span.length !== 2) return null
  const [start, end] = span
  if (!Number.isSafeInteger(start) || !Number.isSafeInteger(end) || start < 0 || start >= end || end > file.size) return null
  return file.slice(start, end, 'image/png')
}

export async function chooseOriginPage(name: string, pages: string[], file: File, previews: unknown, layerCount?: number): Promise<string[]> {
  finishOriginPageChoice(null)
  const thumbnails = new Map<string, string>()
  try {
    if (previews && typeof previews === 'object' && typeof URL.createObjectURL === 'function') {
      for (const page of pages) {
        const span = Object.hasOwn(previews, page) && (previews as Record<string, unknown>)[page]
        const png = originPreviewSlice(file, span)
        if (png) thumbnails.set(page, URL.createObjectURL(png))
      }
    }
    return await new Promise<string[]>(resolve => useOriginPagePicker.setState({ request: { name, pages, thumbnails, layerCount, resolve } }))
  } finally {
    for (const url of thumbnails.values()) URL.revokeObjectURL(url)
  }
}

export function finishOriginPageChoice(page: string | string[] | null): void {
  const { request } = useOriginPagePicker.getState()
  if (!request) return
  useOriginPagePicker.setState({ request: null })
  request.resolve(page === null ? [] : typeof page === 'string' ? [page] : page)
}
