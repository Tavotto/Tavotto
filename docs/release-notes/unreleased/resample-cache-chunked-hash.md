---
level: improvement
area: canvas
---
## [en] Faster preview redraws for strided and non-contiguous large images

When a preview redraws a large image backed by a sliced, transposed, or multi-channel strided NumPy array, Tavotto now streams non-contiguous buffers into the resample cache hash in bounded 64 KiB row chunks instead of recursing pixel by pixel. Redrawing strided large images avoids multi-second stalls while preserving full SHA-256 content verification and byte-identical pixels.

## [zh] 含跨步或非连续大图的预览重绘更快

当预览重绘包含切片、转置或多通道跨步 NumPy 数组的大图时，Tavotto 改为使用不超过 64 KiB 的复用行块暂存区流式计算重采样缓存哈希，不再退化为逐像素递归。跨步大图的热态预览不再出现秒级卡顿，同时继续对每次输入执行完整 SHA-256 内容校验，保证渲染像素逐字节一致。
