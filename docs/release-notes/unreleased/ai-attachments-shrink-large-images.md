---
level: improvement
area: assistant
---
## [en] Very large pictures can now be attached to the assistant

Attaching a picture of more than 40 million pixels (or one with a very long side) used to be refused when the browser could not decode it first, and the only message was that the file "didn't go through". Tavotto now shrinks such pictures on your computer to at most 2048 pixels on the long side before sending them, keeping transparency and the upright orientation. If a picture is too large for your computer to open safely, it is attached as a plain file instead of being refused.

## [zh] 可以向改图助手附上超大图片

此前，超过 4000 万像素或某一边特别长的图片，如果浏览器无法先行解码，就无法附上，也没有说明原因。现在 Tavotto 会先在您的电脑上把图片缩小到长边不超过 2048 像素再发送，并保留透明度和正确的方向。如果图片大到电脑无法安全打开，则会作为普通文件附上，不再拒绝。
