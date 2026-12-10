import { useEffect, useRef, useState } from 'react'
import { CanvasThumb } from '@/components/CanvasThumb'
import {
  fetchRecentThumb,
  RECENT_THUMB_MAX_PANELS,
  recentThumbImageUrl,
  recentThumbPanelUrl,
  type RecentThumb as ThumbFacts,
} from '@/lib/api'

/** 同一个项目在同一次「上次打开」之内只问一次：主页来回切换不重复请求 */
const FACTS = new Map<string, Promise<ThumbFacts>>()

function factsOf(path: string, lastOpened: number): Promise<ThumbFacts> {
  const key = `${path}|${lastOpened}`
  let hit = FACTS.get(key)
  if (!hit) {
    hit = fetchRecentThumb(path)
    FACTS.set(key, hit)
    // 失败不留：下次再问；成功 / 空的留着
    hit.catch(() => FACTS.delete(key))
  }
  return hit
}

/** 测试用：清掉按项目缓存的缩略图事实 */
export function resetRecentThumbCache() {
  FACTS.clear()
}

/** 卡片进入视口才开始取（事实与图都一样）；没有 IntersectionObserver 的环境（测试）当作一直可见 */
function useVisible(ref: React.RefObject<HTMLElement | null>): boolean {
  const [seen, setSeen] = useState(() => typeof IntersectionObserver === 'undefined')
  useEffect(() => {
    const el = ref.current
    if (seen || !el) return
    const io = new IntersectionObserver((entries) => {
      if (entries.some((e) => e.isIntersecting)) {
        setSeen(true)
        io.disconnect()
      }
    })
    io.observe(el)
    return () => io.disconnect()
  }, [ref, seen])
  return seen
}

/**
 * 最近项目卡片上的缩略图格（高 20、满宽）。先是斜线占位；卡片滚进视口后取事实，换成
 * 最近一份排版的草图（`CanvasThumb`：图面板按位置与大小摆上各自的小缩略图，最多 `RECENT_THUMB_MAX_PANELS` 个，
 * 其余、取不到或排版已变的保留空框）或项目里第一张图（`<img>`，object-contain，细描边与排版草图的页面同款，底色与卡片一致；左右留出 ⋯ 按钮的安全边距）。
 * 取不到 / 没内容 / 图加载失败 → 一直是斜线，不报错、不加文案。
 */
export function RecentThumb({ path, lastOpened }: { path: string; lastOpened: number }) {
  const box = useRef<HTMLSpanElement>(null)
  const visible = useVisible(box)
  const [facts, setFacts] = useState<ThumbFacts | null>(null)
  const [imgFailed, setImgFailed] = useState(false)
  useEffect(() => {
    if (!visible) return
    let alive = true
    setFacts(null)
    setImgFailed(false)
    factsOf(path, lastOpened).then(
      (f) => alive && setFacts(f),
      () => undefined,
    )
    return () => {
      alive = false
    }
  }, [path, lastOpened, visible])

  let body = <span aria-hidden data-home-thumb-placeholder className="hatch-box h-20 w-full shrink-0 rounded-md" />
  if (facts?.kind === 'sketch') {
    const rev = facts.rev
    body = (
      <span aria-hidden data-home-thumb="sketch" className="flex h-20 w-full shrink-0 items-center justify-center px-9">
        <CanvasThumb
          page={facts.sketch.page}
          objects={facts.sketch.objects}
          media={false}
          className="h-20 w-full"
          panelHref={(_o, index) =>
            rev && index < RECENT_THUMB_MAX_PANELS ? recentThumbPanelUrl(path, rev, index) : null
          }
        />
      </span>
    )
  } else if (facts?.kind === 'image' && !imgFailed) {
    body = (
      <span aria-hidden data-home-thumb="image" className="flex h-20 w-full shrink-0 items-center justify-center px-9 py-1">
        <img
          src={recentThumbImageUrl(path, facts.mtime)}
          alt=""
          draggable={false}
          onError={() => setImgFailed(true)}
          className="max-h-full max-w-full rounded-xs border border-border-strong object-contain"
        />
      </span>
    )
  }
  return (
    <span ref={box} className="block h-20 w-full shrink-0">
      {body}
    </span>
  )
}
