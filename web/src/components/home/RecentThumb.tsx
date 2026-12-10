import { useEffect, useState } from 'react'
import { CanvasThumb } from '@/components/CanvasThumb'
import { fetchRecentThumb, recentThumbImageUrl, type RecentThumb as ThumbFacts } from '@/lib/api'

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

/**
 * 最近项目卡片上的缩略图格（高 20、满宽）。先是斜线占位；取到事实后换成
 * 最近一份排版的草图（`CanvasThumb`，不请求面板图：那些素材属于别的项目）或项目里第一张图
 * （`<img>`，object-contain，底色与卡片一致）。取不到 / 没内容 / 图加载失败 → 一直是斜线，不报错、不加文案。
 */
export function RecentThumb({ path, lastOpened }: { path: string; lastOpened: number }) {
  const [facts, setFacts] = useState<ThumbFacts | null>(null)
  const [imgFailed, setImgFailed] = useState(false)
  useEffect(() => {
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
  }, [path, lastOpened])

  if (facts?.kind === 'sketch') {
    return (
      <span aria-hidden data-home-thumb="sketch" className="flex h-20 w-full shrink-0 items-center justify-center">
        <CanvasThumb page={facts.sketch.page} objects={facts.sketch.objects} media={false} className="h-20 w-full" />
      </span>
    )
  }
  if (facts?.kind === 'image' && !imgFailed) {
    return (
      <span aria-hidden data-home-thumb="image" className="flex h-20 w-full shrink-0 items-center justify-center">
        <img
          src={recentThumbImageUrl(path, facts.mtime)}
          alt=""
          draggable={false}
          loading="lazy"
          onError={() => setImgFailed(true)}
          className="h-full w-full rounded-md object-contain"
        />
      </span>
    )
  }
  return <span aria-hidden data-home-thumb-placeholder className="hatch-box h-20 w-full shrink-0 rounded-md" />
}
