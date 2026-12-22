---
level: improvement
area: export
---
## [en] Very large pictures and pages export on computers that can hold them

Tavotto used to refuse an exported page above 512 million pixels (for example an A1 sheet at 1200 ppi) and any placed picture above 64 million pixels, however much memory the computer had. Pages are now written in strips with a ceiling that only guards against runaway sizes (an A0 sheet at 1200 ppi fits), and the limit for placed pictures follows the computer's physical memory, never lower than before. The strip-based export of a large page needs about the same memory whatever the page size. A page that exports in one pass (up to 64 million pixels) is unchanged pixel for pixel.

## [zh] 电脑内存足够时，可导出超大图片和页面

此前，导出超过 5.12 亿像素的页面（例如 1200 ppi 的 A1 页面），或放入超过 6400 万像素的图片，都会被拒绝，与电脑内存大小无关。现在页面会分段写入，1200 ppi 的 A0 页面也能导出；放入图片的上限按电脑内存计算，且不低于原来的上限。分段导出大页面时，占用的内存基本不随页面大小增加。6400 万像素以内的页面，导出结果与之前逐像素一致。
