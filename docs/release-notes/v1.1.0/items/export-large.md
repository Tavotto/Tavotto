---
level: improvement
area: export
---
## [en] Export very large images and pages

Export and write-back limits now follow your computer’s memory. Pages are written in strips, so even A0 at 1200 ppi works, and placed images have a memory-based limit no lower than before. Tavotto still stops what your computer cannot hold, and WebP and JPEG keep their format size limits.

## [zh] 内存足够时可导出超大图片和页面

导出与写回的像素上限不再固定，页面分段写入，1200 ppi 的 A0 页面也能导出；放入图片的上限按内存计算且不低于原值。超出电脑能力时仍会停止，WebP、JPEG 仍受格式边长限制。
