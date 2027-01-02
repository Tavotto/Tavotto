# R3 柱形图的独立复现材料

来源为 [#3773](https://github.com/Tavotto/Tavotto/pull/3773)，暂停时参照头 `6247aed1c9c6cd7b91df9908c4f47779109159b9`。共 59 份独立的真 R 单图输入，包括 `observed/` 下去重的 57 份、`leap-month.R` 与 `clip_probes/angle/angle.R`。另附原来的对照脚本。这里列的是各次历史实测，归档时没有重跑。单图输入保持原始字节。

## 失败、拒绝与待定事项

- `acceptance_replay.py` 重放早期 `replay484` 的 17 例，记录当时能否打开以及原件和目录是否不变。**9 例打开，8 例拒绝**。当时 `nocap`、`grouped-colour`、`grouped-cross` 分别报 `r_interval_style` 的 width、colour、fill，`grouped-point`、`grouped-21`、`no-point-key` 同报 point。`unfilled` 报 `r_missing_values`。透明填充、带边线的正负柱 `transparent` 报 `r_picture_mismatch`，少 8 条边，后由 `cc882b3c3` 修正闭合路径核对。这里的 8 项是早期结果，不能据此认定现有头仍然失败。
- `no-ink/copies.R` 记录了改颜色时的陷阱。21 号点无描边、原填充缺失，显式 `alpha=.5` 时，即使把新颜色的末字节设为 00，旧试验的真 R 仍可画出半透明填充。缺省 alpha 的对照没有画出填充。仅由 `face-writes.R` 断言构建数据，不能证明画面正确。
- `clip_probes/hidden_order.py` 的旧核对在两个场景都报 `paint_order`，只有裁框上沿在 15 时交换文字真会改像素，上沿在 30 时图片相同。`check_lower_probe.py` 的下沿旋转文字在没有实测尺寸时也报了 3 处遮挡，带真实度量后独立重画和重开均无差异。正式测试在 `9ae7eb0f6` 补充。
- [暂停前的重复类别与缺失行问题](https://github.com/Tavotto/Tavotto/pull/3773#issuecomment-8285154655) 在正式头仍会导致单柱改色写回失败。单独的 `copy_row` 隔离修正和它的验证由另一份存档承接，是否采纳待定。本目录没有把这个候选当成正式实现。

## 恢复后复用

把本目录复制到空白工作区，令 `R3DIR` 为复制后的绝对目录，使用独立 HOME、缓存和数据目录。运行引擎脚本时，从对应版本的临时源码根启动，让 Python 可导入 `src`、该检出的测试模块及 `tests/support`。R 需 ggplot2 4.x、svglite、jsonlite。探针会写出输入副本、文档或图形，输出路径每轮换新。不同版本的内部 API 可能不兼容。

### 打开、存回与重画

1. `python "$R3DIR/acceptance_replay.py"` 在 `TEST_SCOPE` 指定的新子目录中生成各次结果。可追加上表中的样本名。按例看 `ok` 和拒绝码，程序正常结束也可包含被拒用例。单图在 `observed`，同名的另一份输入用 `probe_grouped-` 前缀区分。两份生成器放在 `generators`，只在空白目录内独立运行，避免覆盖同名输入。
2. 先预建 `$R3DIR/leap_combined_d6`，再运行 `TEST_SCOPE=leap_combined_d6 python "$R3DIR/leap-check.py"`。在 `d6e610029` 的[闰日对照](https://github.com/Tavotto/Tavotto/pull/3773#issuecomment-8215455299)中，六段柱的先后次序保持，标签拖至当日 21 时，真 R 回读 19782.875 天。预览、重画与重开的裁框最大差 0.003122 pt，撤销回到原图。
3. `double_orientation.R` 对比三种定位。另用 `check_flip_matrix.R` 比较 `81f148a24` 和 `414326917`。把前者的 `src/tavotto/resources/chart_r/r_bars.R` 按脚本所需放在后者临时检出的上一级，名为 `r_bars_81f.R`。36 组通过，其中 12 组同时设横向和翻转。`bar-datasets.R`、`group_keys/group_keys.R`、`range-api.R`、`ranges.R` 可单独在空目录看分箱、图例键和区间的实际构建数据。`interval-jitter.R` 比较随机位置与固定并列位置，随机数值本身不固定。
4. 对照半透明交点时，不设置 `REPLAY`，用 `PROBE_DEST=ink python "$R3DIR/probe_ink.py" capink doubleink repeatedink plusink crossink`，再运行 `ink_pixels.py ink` 和 `point_pixels.py ink`。需要 Pillow 与 rsvg-convert。早期区间交点和重复笔画的最大单通道差 60，十字和叉号为 30。修改后这 5 份抽样差均为 0。仅当新目录里确实有配对的 SVG 和采样输出时才能计数。

### 标签度量与版本对照

- `gg-min/check-min.R` 接收实际包版本。4.0.0 和 4.0.5 各做 360 组字符对齐、5 种单位换算。`6bcf5d93a` 实测两版间双向修改、重画和重开，各通过 1 例，0 跳过。复用时按起始版与目标版分别设置 `GGP_VERSION`、`GGP_NEXT`，`R_LIBS_USER` 与 `GGP_NEXT_DIR` 分别指向对应包库。每个方向用独立进程运行 `python -m pytest -c pytest.ini -s "$R3DIR/gg-min/test_label_replay.py"`。
- `clip_probes/proposal/trial.R` 取 `490661134` 的标签辅助函数，`check_rotation.R` 取 `7da9e5c39` 的版本。早期本地辅助文件与对应提交逐字节相同。4.0.0 与 4.0.5 各通过 24 次拖动和 36 次旋转检查。`angle.py` 检查四个角度和两种裁框状态，90° 在修前偏差 18.71 pt，修后八组均为零。`ordinary_readback.py` 需可读取 `490661134` 的 Git 历史及可直接导入的引擎模块，原有文字字段 48 组相同。
- `clip_probes/orders.R` 接受 `61efcb26b` 的 `test_same_label_keeps_its_anchor_in_both_edit_orders` 所生成的 `forward` 目录及 ggplot2 版本。两版各遍历四项修改的 24 个排列，构建数据与 SVG 均相同。`old_outputs.py` 需在同目录另放 `6bcf5d93a` 的 `src/tavotto/engine/svgchart.py`，命名 `svgchart_6bc.py`，30 组缺省和显式关闭裁框的旧图对照逐字节相同。

### 依赖旧测试产物的辅助脚本

- `replay_old_documents.py` 在历史环境三例通过。需要由早期测试产生的文档和仍位于原处的自造 R 文件。将 `test_fixed_fill_changes_the_series_and_keeps_an_individual_paint` 在旧实现上留下的临时目录放在 `legacy/fixed/`，将 `test_a_bar_or_group_edit_looks_the_same_in_preview_copy_and_reopened` 的并行输出根置于 `legacy/classic/`。保留 pytest 子目录层级。`repeat_edits.py` 另读 `marker_guard/pytest` 下并行的 `test_a_dodged_point_over_a_bar_uses_the_same_key_cell` 中间产物，曾分别复改整组和单柱，均可保存重开。
- `check_lower_probe.py` 需在 `bar_release_clip_extra/pytest` 下生成 `test_angled_label_at_the_lower_edge_stays_clipped_after_dragging` 的临时文件，另设全新的 `TEST_SCOPE` 并预建目录。
- `web-211` 的六组 Chromium 实测覆盖竖向、横向及每种方向下的全组、隐藏一根、单根先改色。两条选择路径的选框误差最大 0.011 px，即时填色与真正渲染结果一致。用上述闰日初始文档和 `bar_release_9/pytest` 下 `test_reordered_groups_keep_their_outlined_stack_and_their_own_bar_targets` 的第二个参数组生成夹具。运行 `collect.py`、`collect-more.py`，再把 `web-211/web` 中的探针和生成的 JSON 放到临时检出自己的 `web`。在该处用 `pnpm exec vite --config probe.config.ts` 启动仅回环监听的页面。另用 Playwright Chromium 运行 `browser-check.py run vertical-full horizontal-full vertical-hidden horizontal-hidden vertical-individual horizontal-individual`，最后运行 `audit-browser-results.py run`。隐藏和恢复后的编号、可见节点另由 `actual-objects.py` 检查。

归档只调整脚本查找输入、辅助模块、依赖和输出的路径。未保存旧检出、依赖、日志、浏览器截图或带本机路径的中间文档。未列实测结论的辅助探针保留作诊断参考。
