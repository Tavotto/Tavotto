/**
 * 带有界重试的 `<img>`（`lib/imgRetry`）：`/api/render` 的一次失败可能只是候选后端的
 * 背压（503 + Retry-After），按退避表再取几次；别的地址失败照旧。属性原样透传。
 */
import type { ImgHTMLAttributes } from 'react'

import { useRetryingSrc } from '@/lib/imgRetry'

export function RetryImg({
  src,
  onGiveUp,
  ...rest
}: ImgHTMLAttributes<HTMLImageElement> & {
  src: string
  /** 重试用完仍取不到（换占位图标挂这里，不要挂 `onError`） */
  onGiveUp?: () => void
}) {
  const retry = useRetryingSrc(src, onGiveUp)
  return <img {...rest} src={retry.src} onError={retry.onError} />
}
