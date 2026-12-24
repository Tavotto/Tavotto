# 画布对象的右键菜单（2026-09-02，ADR 0037）

> 原文出自 `web/AGENTS.md`「画布对象的右键菜单（2026-09-02，ADR 0037）」（2026-09-17 指导文档治理时迁出，正文逐字未改）。
> 这里是这一主题规则的**唯一全文**；`web/AGENTS.md` 只留速查行。改规则改这里，并同步那一行。
> 看护用例（`web/AGENTS.md` 那一行原「看护」格，2026-10-23 迁入；速查表不再列用例，加用例改这里）：`canvas/objectContextMenu.test.tsx`、`lib/figureTextClipboard.test.tsx`（元素弹层四项）、`store/quickEditActions.test.ts`、`components/inspector/syncOverrides.test.tsx`、`components/inspector/writeBackRecords.test.tsx`、`e2e/sync-overrides.spec.ts`、`e2e/quick-menu.spec.ts`、`e2e/quick-edit-layout.spec.ts`、`tests/test_engine_invalidate.py`

<!-- agents-route
sheet: web/AGENTS.md
order: 130
改到: `canvas/ObjectContextMenu.tsx`、`QuickEdit.tsx`、`quickEditStore`、`rebuildPanel`、`SyncOverridesDialog` / `syncOverridesStore`、写回窗口的「写回记录」页 `WriteBackRecords`
主题: 画布对象的右键菜单 → `object-context-menu.md`
必守要点: 五份清单只发意图；「更改为」的判据在 `lib/shapeSwitch.ts`；同步并写回只走标准 `WriteBackDialog`
-->

完整版在 `docs/adr/0037-quickedit-context-menu.md`，改动前先读。

* **两种外壳一个开关**：画布对象 → `canvas/ObjectContextMenu.tsx`（Radix 菜单，
  `ui/Menu.PointMenu` 外壳：零尺寸锚 + `modal={false}` + 键盘不外泄 + 焦点归还）；图内元素 →
  `QuickEdit.tsx` 里的 `role="dialog"` 弹层（含控件，不是菜单）。开合都在 `quickEditStore`。
* **五份清单只发意图**（`data-quick-menu` = `panel` / `panel-layout-only` / `text` / `mark` /
  `multi`）：排列 / 成组走 `alignSelectedTo` / `groupSelected` / `ungroupSelected`，readiness 走
  `projectReadinessStore.focusPanel`，类型切换走 `switchObjectKind`，其余走既有 action。
  菜单里**不许**出现几何、`!!script` 之外的状态判断、第二份按钮表或参照。
* **「更改为 ›」**（2026-09-07 修订，见 ADR 0037 末节）：`mark` 与同族 `multi` 多一个类型切换
  子菜单，子项是 `role="menuitemradio"`（当前那种带勾，多选取值不一致时一个都不勾）。
  判据与写入都不在这里——见下面「画布标注的类型切换」。
* **右键的选区规则在 `ObjectView.onContextMenu`**：已在选区里一个字不动；不在 → 换成它 / 整组，
  并与左键一样退出图内编辑态（shift 混排进来的标注除外）。
* **选中框的手柄也是对象**（Codex #833）：对象缩放手柄的命中层 / 沿边命中带 / 线状端点、图内元素框的手柄与命中带都画在
  `OverlaySvg` 里、不在 `[data-object-id]` 底下——右键它们由 `OverlaySvg` 自己接住（`stopPropagation`），开那个选中对象 /
  选中元素的同一个菜单，选区不动；正在改字时与 `ObjectView` 一样留给浏览器自己的菜单。不许冒到 `CanvasStage` 被当成空白处。
  选中的是元素树里的真实组（`Manifest.groups`，gid 不在元素表里）时，弹层说的是这个组（组名 + 「全部属性」，`data-quick-target="group"`），
  不拿一个不存在的元素当目标、开了又自己关掉。
  看护 `canvas/overlayHandleContextMenu.test.tsx`。
* **脚本关联的 PNG 原件**（`needsPngAdmission`）右键与角标都发「重新生成」（`redrawWithScript`，ADR 0139）。
  先核对再换图，差异由用户确认，取消保留原件。普通「重新构建」只刷新内存，不能用它绕过 PNG 的核对。
  看护 `canvas/objectContextMenu.test.tsx`、`store/redrawWithScript.test.ts`。
* **`rebuildPanel`** = `POST /api/engine/invalidate`（与 `panel.file_changed` 同一个
  `pool.invalidate`）→ `markStale` → immediate 渲染；不改文档、不进历史；`invalidated: false`
  （native / 内嵌画布）照常重画但 toast 说「源脚本没有重跑」。**`resetOverridesConfirmed`** 就是
  属性页的 `resetOverrides`，只多问一句（写回过的面板换一句话）。批量锁定 / 隐藏收目标状态、
  一条历史（`setObjectsLocked` / `setObjectsHidden`）。
* **Esc 要在 document 捕获层止步**（根菜单与子菜单各一个 `onEscapeKeyDown`）：真浏览器在监听器
  之间有微任务检查点，Radix 关掉菜单后 React 已把节点卸掉，冒泡层的 `onKeyDown` 跑不到；
  **jsdom 没有这个检查点，删掉捕获层守卫照样全绿**——这类判据只有真浏览器抓得到
  （`e2e/quick-menu.spec.ts`）。
* **「把这些修改用到同脚本的其他图…」**（2026-10-01，ADR 0037 末节）：`panel` 形态，只在「这张图有图内修改且有同脚本
  兄弟图」时摆（不做 disabled）；点它只调 `openSyncOverrides`，窗口是画布舞台上常驻的 `SyncOverridesHost`。
  目标图不在画布上时「同步并写回」走标准 `WriteBackDialog`（`detached`），不许在这里再长出第二条写回路径。
* **图内元素弹层的排版**（2026-12-18）：文字元素的格式条排在标题行里、元素名右边（`RichTextField barSlot`，圆角矩形轨槽），
  不浮在卡片上，所以盖不住名字；属性页的文字框仍是浮动胶囊。样式行包 `QUICK_EDIT_ROWS`：恢复钮收进标签列右端，
  控件列伸到卡片内容右缘，与文字框、格式条同一条右边线；颜色行与属性页一样带色号框与取色面板（`useRichColorHost`），
  色号框里的 Esc 只放弃输入、取色面板开着时 Esc 只收面板，都不关弹层。看护 `e2e/quick-edit-layout.spec.ts`。
* 不可用的项用 `MenuItem.reason` 常驻原因，不用 tooltip（禁用项收不到指针）。
* **图内元素弹层的「选中全部同类（N 个）」**（ADR 0037 2026-11-23 修订节）：分隔线下第一项（`data-quick-item="select-same-kind"`），
  同一张图里同 `role`、能进多选的元素一次选中，右键的那个排最后（主选），并切到「属性」页签。判据只在 `lib/elementGeom.sameKindGids` /
  `isMultiSelectable`（与框选同一份）；只有它自己或这一类已全选时不出现，不做置灰。看护 `canvas/objectContextMenu.test.tsx`、`e2e/select-same-kind.spec.ts`。
* **图内元素弹层的「复制 ⌘C」「粘贴 ⌘V」「创建副本 ⌘D」「粘贴为标注」**（ADR 0163 + 0207，取代 0163 的「复制为标注」「粘贴为标注 ⌘V」）：加在元素弹层
  （`QuickEdit.ElementQuick`，`MenuButton` 形状的项，`data-quick-item="copy" / "paste" / "duplicate" / "paste-as-annotation"`；元素弹层与对象右键菜单不会同时开着，
  所以沿用对象菜单同名的 `copy` / `paste` / `duplicate` 锚点）里，其余项不变。键位一律 `keyOf`，「粘贴为标注」没有快捷键。
  「复制」写的负载同 ⌘C（标注 + 图内副本两种落法），只对文字元素可点（`isCopyableText`，曲线 / 色块 / 刻度组置灰）；
  「创建副本」只对第一期能当副本的文字可点（`isDuplicableElement`，且要权威 manifest；不满足时**置灰**，与「复制」同组、位置不跳）；
  「粘贴」同图图内编辑里 = 建图内副本、别处 = 落成标注（分派在 `consumePayload`），「粘贴为标注」强制落成标注（`pasteObjects({ asAnnotation })`）。
  两项粘贴与对象菜单同一判据 `canPasteFromMenu`（读不了的引擎上不摆，用 ⌘V），已授予读权限且剪贴板里没有本工具的对象时置灰（`peekClipboardHasObjects`，
  不为置灰去弹权限窗）。**副本上的弹层**：「隐藏此元素」换成「删除副本」（`data-quick-item="delete-copy"`，摘掉 `copy_of` 与全部修改，一次提交），
  「恢复此元素修改」只清 `copy_of` 以外的、计数不数 `copy_of`（属性页身份头的恢复菜单与「⋯」同口径）。看护 `lib/figureTextClipboard.test.tsx`、`canvas/objectContextMenu.test.tsx`。
* **同步窗口的跳过计数**：后端给每条被跳过的副本相关修改带 `skip_reason: "copy_not_synced"`（ADR 0207），`SyncOverridesDialog` 据此**按副本个数**单独成一行
  （「跳过 N 个图内副本：不跨图同步」，`data-sync-skipped-copies`），不混进「版面几何无法跨图搬运」那句（那句只数没有原因码的）。看护 `components/inspector/syncOverrides.test.tsx`。
* **剪贴板组**（2026-10-07 设计审计 §10.1）：公共尾巴的第一组是「复制 / 粘贴 / 创建副本」（`data-quick-item="copy" / "paste" /
  "duplicate"`）。复制 / 粘贴调属性页按钮那一对 `copySelectedObjects` / `pasteObjects`（菜单点击是用户手势）；
  菜单没有原生 paste 事件可接，粘贴只能走异步 `readText`——WebKit（Safari / 桌面壳）不给非编辑区读、Firefox 默认没有，
  这两类引擎上**两份菜单都不提供「粘贴」**（判据只有 `lib/clipboard.canPasteFromMenu`，Codex #833），用 ⌘V；
  ⌘C / ⌘V 的主路径仍是原生剪贴板事件，这里只是同一件事的菜单入口，不长第二套剪贴板。键位一律 `lib/keymap.keyOf`。
  快速编辑（`fast_edit`）里**不摆「粘贴」与「创建副本」**（只剩复制）：这一屏只画那张图，新对象落在版面上看不见；
  动作本身也挡，判据见 `canvas-objects-and-workspace.md`「快速编辑里…只认正在编辑的那张图」（Codex #833）。
* **空白画布的右键菜单**（2026-10-07）：`canvas/CanvasContextMenu.tsx`，同一份 `PointMenu` 外壳；`CanvasStage.onContextMenu`
  只接空白处（选中框手柄在 `OverlaySvg` 里就截下了，见上；落在 `[data-object-id]` 上的冒泡不接——文字编辑 / 裁剪中留给浏览器自己的菜单）。只放调既有函数的入口：
  粘贴 / 全选 / 适应画布 / 标尺·网格·安全边距开关 / 画布设置（`data-canvas-menu-item`），离散动作过 `runDiscreteAction`。
  「全选」可不可用与 `selectAll` 读同一个判据 `store/actions.isSelectAllTarget`（看得见且没锁）——只有隐藏 / 锁定对象时置灰（Codex #833）；快速编辑里的范围收窄见 `canvas-objects-and-workspace.md`（`selectAllIds`）。「适应画布」走 `fitStage`（与 ⌘1 同一个取景框）。
  快速编辑（`fast_edit`）里不开：这一屏只画那一张图，菜单全是版面级动作；原生菜单照样拦下，开着时切进快速编辑当场收起
  （收起不是藏起，回排版不在旧落点上重新冒出来，Codex #833）。
  看护 `canvas/canvasContextMenu.test.tsx`。
* 看护：`canvas/objectContextMenu.test.tsx` / `store/quickEditActions.test.ts` /
  `components/inspector/syncOverrides.test.tsx` / `components/inspector/writeBackRecords.test.tsx` /
  `e2e/sync-overrides.spec.ts` / `tests/test_engine_invalidate.py` / `e2e/quick-menu.spec.ts`。

## 速查表原要点（2026-09-25 迁入，#608）

`web/AGENTS.md` 那一行的「必守要点」从这天起只留索引（Codex 自动拼接的 32 KiB 上限，#608）。
下面是当时写在那一格、而本文上面没有逐字出现的要点，原文照搬、一字未改；
它们与上文同等有效，改规则时一并改这里。

- 「更改为」的判据在 `lib/shapeSwitch.ts`
- Esc 在 document 捕获层止步（jsdom 抓不到）
- 不可用项用 `reason` 不用 tooltip
