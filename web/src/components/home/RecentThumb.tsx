import { useEffect, useRef, useState } from 'react'
import { CanvasThumb } from '@/components/CanvasThumb'
import { cn } from '@/lib/utils'
import { contentBox } from '@/lib/versionThumbBox'
import type { ThumbObject, ThumbPage } from '@/types/thumb'
import { RetryImg } from '@/components/ui/RetryImg'
import {
  fetchRecentThumb,
  RECENT_THUMB_MAX_PANELS,
  recentThumbImageUrl,
  recentThumbPanelUrl,
  type RecentThumb as ThumbFacts,
} from '@/lib/api'

/**
 * 每个项目上一次取到的事实：再进主页先画它（不闪回斜线），同时**总是重问一次**——「返回当前编辑」不改 `last_opened`，
 * 只按它缓存的话，改完再回主页画的是旧排版，旧 `rev` 的面板图还会全部 404。内容没变就沿用同一个对象，不重画。
 */
const LAST = new Map<string, ThumbFacts>()
/** 在途的请求：同一时刻同一项目只发一个 */
const INFLIGHT = new Map<string, Promise<ThumbFacts>>()

function refreshFacts(path: string): Promise<ThumbFacts> {
  const pending = INFLIGHT.get(path)
  if (pending) return pending
  const req = fetchRecentThumb(path)
    .then((f) => {
      const prev = LAST.get(path)
      const next = prev && JSON.stringify(prev) === JSON.stringify(f) ? prev : f
      LAST.set(path, next)
      return next
    })
    .finally(() => INFLIGHT.delete(path))
  INFLIGHT.set(path, req)
  return req
}

/** 测试用：清掉按项目缓存的缩略图事实 */
export function resetRecentThumbCache() {
  LAST.clear()
  INFLIGHT.clear()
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
/**
 * 两处用到它（类名写成字面量：Tailwind 按源码扫描）：
 * `card` 主页卡片（高 20，左右留出 ⋯ 按钮的安全边距，缩略图直接铺在卡片上）；
 * `detail` 「全部项目」右栏的详情卡：外框就是斜线占位那个框（满宽、高 37），取到缩略图后框不变、
 * 排线去掉（`data-filled`），缩略图在框里居中、四周留白。
 */
/**
 * 详情卡里不画「页面」那一圈：只取页面上有东西的那块（与时间线缩略图同一个判据 `contentBox`），
 * 平移到原点当作新的页面，交给 `flush` 的 CanvasThumb——图按比例直接居中在外框里，没有内框。
 * 内容本来就差不多占满页面时 `contentBox` 返回 null，整页照画（同样不画框）。
 */
function cropToContent(page: ThumbPage, objects: ThumbObject[]): { page: ThumbPage; objects: ThumbObject[] } {
  const box = contentBox(page, objects)
  if (!box) return { page, objects }
  return {
    page: { ...page, w: box.w, h: box.h },
    objects: objects.map((o) => ({ ...o, x: o.x - box.x, y: o.y - box.y })),
  }
}

const SIZE = {
  card: { box: 'h-20', pad: 'px-9' },
  detail: { box: 'h-37', pad: 'p-4' },
} as const

export function RecentThumb({
  path,
  lastOpened,
  size = 'card',
}: {
  path: string
  lastOpened: number
  size?: keyof typeof SIZE
}) {
  const { box: h, pad } = SIZE[size]
  const box = useRef<HTMLSpanElement>(null)
  const visible = useVisible(box)
  const [facts, setFacts] = useState<ThumbFacts | null>(null)
  const [imgFailed, setImgFailed] = useState(false)
  useEffect(() => {
    if (!visible) return
    let alive = true
    setFacts(LAST.get(path) ?? null)
    setImgFailed(false)
    refreshFacts(path).then(
      (f) => {
        if (!alive) return
        setImgFailed(false)
        setFacts(f)
      },
      () => undefined,
    )
    return () => {
      alive = false
    }
  }, [path, lastOpened, visible])

  let body = <span aria-hidden data-home-thumb-placeholder className={cn('hatch-box', h, 'w-full shrink-0 rounded-md')} />
  if (facts?.kind === 'sketch') {
    const rev = facts.rev
    body = (
      <span aria-hidden data-home-thumb="sketch" className={cn('flex', h, 'w-full shrink-0 items-center justify-center', pad)}>
        <CanvasThumb
          page={facts.sketch.page}
          objects={facts.sketch.objects}
          media={false}
          className={cn(h, 'w-full')}
          panelHref={(_o, index) =>
            rev && index < RECENT_THUMB_MAX_PANELS ? recentThumbPanelUrl(path, rev, index) : null
          }
        />
      </span>
    )
  } else if (facts?.kind === 'image' && !imgFailed) {
    body = (
      <span aria-hidden data-home-thumb="image" className={cn('flex', h, 'w-full shrink-0 items-center justify-center', pad, 'py-1')}>
        <RetryImg
          src={recentThumbImageUrl(path, facts.mtime)}
          alt=""
          draggable={false}
          onGiveUp={() => setImgFailed(true)}
          className="max-h-full max-w-full rounded-xs border border-border-strong object-contain"
        />
      </span>
    )
  }
  if (size === 'detail') {
    const sketch = facts?.kind === 'sketch' ? facts : null
    const image = facts?.kind === 'image' && !imgFailed ? facts : null
    const filled = !!(sketch || image)
    return (
      <span
        ref={box}
        aria-hidden
        data-filled={filled || undefined}
        data-home-thumb-placeholder={filled ? undefined : ''}
        className="hatch-box h-37 w-full shrink-0 rounded-md"
      >
        {filled && (
          // .hatch-box 是未分层样式（display:block、position:relative 压过工具类）：居中放在里面这一层
          <span className="absolute inset-0 flex items-center justify-center p-4">
            {sketch ? (
              <span data-home-thumb="sketch" className="flex size-full items-center justify-center">
                <CanvasThumb
                  {...cropToContent(sketch.sketch.page, sketch.sketch.objects)}
                  media={false}
                  flush
                  className="size-full"
                  panelHref={(_o, index) =>
                    sketch.rev && index < RECENT_THUMB_MAX_PANELS ? recentThumbPanelUrl(path, sketch.rev, index) : null
                  }
                />
              </span>
            ) : image ? (
              <span data-home-thumb="image" className="flex size-full items-center justify-center">
                <RetryImg
                  src={recentThumbImageUrl(path, image.mtime)}
                  alt=""
                  draggable={false}
                  onGiveUp={() => setImgFailed(true)}
                  className="max-h-full max-w-full object-contain"
                />
              </span>
            ) : null}
          </span>
        )}
      </span>
    )
  }
  return (
    <span ref={box} className={cn('block', h, 'w-full shrink-0')}>
      {body}
    </span>
  )
}
