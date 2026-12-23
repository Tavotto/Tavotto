---
level: improvement
area: getting-started
---
## [en] Adding a whole folder of figures now shows what is happening, and says why anything is held back

After "Add all to canvas", the canvas used to stay blank under a generic "Generating N figures…" line. Now, until the first figure lands, each script appears as a card in the middle of the canvas marked "Waiting to generate" or "Generating…", and the status line switches to "N placed; M more generating…" as figures arrive. The workspace no longer flashes into single-figure editing when the first figure lands mid-batch; it settles on the final figure count when the batch ends. When something needs your input, the status line now names the reason ("None added yet; 2 need attention: fill in run arguments"), a script that needs run arguments counts as "needs attention" instead of "could not be generated", and the action reads "Resolve" when only one figure is held back. The figure picker shows one line under its title ("Selected figures are generated and placed on the canvas when added.") instead of repeating a note on every row, and script rows lose their boxed icon. Cards in the asset panel that have no preview yet read "Click to generate preview", and when a script has to save files in the project folder before it can finish, the prompt now names the figure ("fit_decay_cached needs to save files in the current project folder to continue generating") and keeps the "Allow and run" button.

## [zh] 一次添加整个文件夹的图时，画布会显示进度，并说明哪些图需要处理及原因

点按「全部添加到画布」后，画布以往会保持空白，只显示一行笼统的「正在生成 N 张图…」。现在，在第一张图放入之前，每个脚本会以卡片形式显示在画布中央，标注「等待生成」或「生成中…」；随着图陆续放入，状态栏改为「已放入 N 张，还有 M 张正在生成…」。第一张图在批量生成途中放入时，工作区不再闪入单图编辑，而是在整批结束后按最终的图数确定界面。需要您处理时，状态栏会说明原因（例如「暂未添加图，有 2 张需要先填写运行参数」）；需要运行参数的脚本计为「需要处理」，不再计为「未能生成」；只有一张图受阻时，按钮显示为「去处理」。选图框只在标题下方说明一次「所选图将在添加后自动生成并放入画布」，不再逐行重复，脚本行也去掉了图标底框。素材栏中尚无预览的卡片显示「点击生成预览」；当脚本必须先在项目文件夹中保存文件才能运行完成时，提示会点明图名（「fit_decay_cached 需要在当前项目文件夹中保存文件，才能继续生成」），按钮仍为「允许并运行」。
