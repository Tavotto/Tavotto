# 转成可编辑（`tavotto_convert`，有这个工具时）

用户的图是位图库（Pillow / OpenCV / plotly / ROOT / 手拼 SVG）或 R / MATLAB 脚本画的，要得到一份可编辑的 Matplotlib 脚本。
**改写由你来写，校验、对照和写进项目由 Tavotto 做**；不要自己把新脚本写进项目，也不要自己运行它。

1. 开始前告诉用户：转换时读到的脚本和预览图，会交给你在编辑器里使用的 AI。
2. `mode=start`（`project_path`、`script`；python 脚本要 `library`，R / MATLAB 要 `source_language`，有原图就给 `original`）：回 `convert_id`
   和 `guidance`（做法说明，照它写）。先自己读原脚本和它用到的数据 / helper。
3. 写好**整份**脚本，`mode=start` 带 `convert_id` 与 `content`。通过 = `status: ready`（回 `comparison` 与预览图）；不过 = `needs_fix`，
   按每条 `checks[].fix` 改好再交（最多 3 次）。缺包（`missing_dependency`）不要自己装，按 `next` 走 `tavotto_fix`。
4. `ready` 之后把对照和预览图给用户看，问是否采用；要改就带 `convert_id` 与新的 `content` 再交一版。
5. 用户同意：`mode=adopt` 先回预览（会新建哪个文件，一个字节都没写），把它讲给用户，同意后同一个 `convert_id` 带 `explicit_confirm=true` 再调。
   新脚本新建在原脚本旁（不覆盖任何文件、原脚本不动），之后 `tavotto_open_figure` 打开它。
6. 某一步没有可靠对应、或缺真实数据：不要提交 `content`，直接告诉用户是哪一步换不了；放弃用 `mode=discard`。
