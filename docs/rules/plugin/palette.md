# 推荐配色开放给宿主（`tavotto_palette`，Agent 工具对齐 ADR 0248 第 5 期）

> 2026-12-22 新增。速查行与修复 / 转换并在 `codex-plugin/AGENTS.md` 的同一行（字节上限，行的 `agents-route` 块在 `fix-for-hosts.md`）；这里是这一主题的**唯一全文**，改规则改这里，并同步那一行。
> 看护用例：`tests/test_mcp_palette.py`（真 MCP 入口）、`tests/test_palette_plan.py` ↔ `web/src/lib/palette/plan.golden.test.ts`（同源对向量）、
> `tests/test_agent_tool_parity.py`（目录对拍）。

- **形状**：一个合并工具 `tavotto_palette`，`mode = list | apply`，对一个打开的会话。引擎没有 `palettehost` 时工具不出现、调用回
  `palette_unavailable`（可选引擎模块，只经 `_optional_engine`）。工具名**不进** `usage.TOOLS`（走 `other` 桶）；降级 server 的 `NORMAL_TOOLS` 要有它。
- **不另写色表、不另判系列**：色值只来自 `engine/palettes`（两份 JSON，按许可开关）；哪些元素是系列、跟着主体改哪些格、槽怎么分、
  哪一格算手改，在 `engine/paletteplan`，它是 `web/src/lib/palette/colorKeys.ts` + `plan.ts`（及 `barColorGroups`、`aliasOverrides`）的
  **严格同源对**；色觉色差与排序在 `engine/palettecolor` ↔ `cvd.ts` + `rank.ts`。改任一侧同步另一侧并重生成
  `tests/golden/palette_plan_vectors.json`（`python scripts/dev/gen_palette_plan_vectors.py`），两侧用例都要绿。
- **`list` 只读**：目录按桌面的推荐顺序（硬约束 → 近乎单色降权 → 最小色差），带 `distinct_in_all_vision`、`min_delta_e`、
  `low_contrast_on_white`、`enough_colors`、`recommended`；系列带当前颜色、槽、`user_edited`。
- **`apply` 就是一次 `apply_overrides`**：锁定元素、规范化合同（`user_authorized`）、写回排版子图、落盘都走那一条，不另开写路径；
  确认方式与 `tavotto_apply_overrides` 相同，不另加两步。回 `undo`（`tavotto_apply_overrides` + 调用前的全量列表）。
- **手改的颜色不覆盖**：会话记 `palette_owned`（配色写过的值，累加、有界，随落盘记录与草稿走）；当前值不在其中的 override 是手改，
  进 `skipped`。与桌面的差别：桌面颜色不够时能上的照上；这里整次拒绝（`palette_too_few_colors`），什么都不改。
- **排版绑定**：读那张画布的 `colorKeys`（同名系列沿用画布的槽、已存的中性灰照用）与样式登记（样式写的颜色让配色接手）；
  画布**已有**色键表时，写回时把这次写的格子记进它的 `owned`，桌面换配色时认得。画布**没有**色键表不建（建了会让桌面给别的图自动补色），记进画布的 `paletteOwned`（ADR 0210 修订 2026-12-22）；撤销时登记一并还原；
  `keys` / `scheme` 一个都不改。画布方案与这次选的不同时回 `canvas_scheme`。
- **内嵌画布的旧账本**（`_rebase_canvas_patches`）：画布不知道模型写过的颜色，它的撤销不等于删除。叠加时盖掉 / 清掉的
  别处的值记在会话的 `canvas_displaced`（落盘），画布把那一格改回原样时还原；那一格又被别处改过就不还原；
  模型的全量 `apply_overrides` 清掉这份记录。
- **稳定错误码**（`next` 在 `nextstep`）：`palette_unknown`、`palette_no_series`、`palette_too_few_colors`、`palette_unavailable`。
