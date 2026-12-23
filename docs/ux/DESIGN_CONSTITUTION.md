# Tavotto Design Constitution（1.0）

方向：**Paper × Instrument**。一件用于科研图制作与论文排版的精密仪器——微微的纸张感、
工程工具的精确、桌面软件的成熟；极简但不空洞，克制但有设计。精致来自比例、对齐、
间距、字体层级、图标与状态，**不来自装饰**。

本文是全部视觉参数的唯一出处的**说明**；值本身在 `web/src/index.css` 的 `@theme`，
门禁在 `web/src/components/ui/foundation.test.ts`（类名字面量）与
`iconography.test.tsx`（图标）。改值先改 index.css，改规矩先改这里，两边同一次提交。
仓库根的 `DESIGN.md` 是给 impeccable / Stitch 这类工具读的**机器层索引**（frontmatter
里的 token + 每节一两句话指回本文），不是第二份规矩；`web/src/designMd.test.ts` 把它
的 frontmatter、本文第一节的颜色表与 index.css 逐条对拍，漂了就红。

## 一、颜色

| 语义 | 工具类 | 值 | 用途 |
| --- | --- | --- | --- |
| surface-app | `bg` | `#f0efec` | 暖石桌面：顶栏、左轨、停靠的抽屉坐在它上面；作品在纯白工作面板里 |
| surface-panel | `surface` | `#ffffff` | 面板 / 输入框 / 浮层 |
| surface-subtle | `surface-2` | `#f7f7f8` | 只读值、徽章底、禁用框的底（数字框不再用它做静态底，S8） |
| surface-hover | `surface-hover` | ink 4% | hover。三档里最弱 |
| surface-active | `surface-active` | ink 8% | 按下、小 chip 的静态底 |
| surface-selected | `selected` | ink 12% | 选中：hover 的三倍（2026-10-15 G10 起；此前 10%、两倍），白面板与纸底上都成立（2026-09-15 打磨批次 A，此前固定 #ebebe6 在纸底上只有 1.07:1）；配字重 / 对勾再说一遍 |
| ink-1 | `ink` | `#1c1b18` | 主文字，暖黑，不是纯黑 |
| ink-2 | `ink-2` | `#4a4842` | 次级文字、标签（2026-10-07 拉深：此前与 ink-3 几乎同色） |
| ink-3 | `ink-3` | `#6b6860` | 元数据、单位、占位、说明（type-caption / type-meta）。所有底色上 ≥4.5:1（画布灰 5.06） |
| ink-disabled | `ink-faint` | `#a39f95` | 禁用 / 装饰。不用于要读的字 |
| border | `border` | ink 12% | hairline。只给区域边界、次级按钮；浮层不再画边（环在投影里） |
| border-strong | `border-strong` | ink 18% | hover 中的区域边界 |
| border-control | `border-control` | `#848178` | 未选中的复选框 / 单选：边界就是控件的全部识别信息，≥3:1（2026-09-14 审计 S10）。开关关态轨道 2026-12-15 起改用 `switch-*`（见 Toggle） |
| switch | `switch-on` / `switch-off` / `switch-edge` / `switch-knob` | `#2c73de` / `#e4e2dc` / `#c4c1ba` / `#fcfbf9` | 滑动开关专用（`ui/Toggle`）：开 = 主色实轨，关 = 暖灰实轨 + 柔边，钮 = 暖白胶囊；暗色 `#3478db` / `#585652` / 白 10% / `#ededeb` |
| field | `field` / `field-hover` | `#f3f3f5` / `#ececef` | 所有可编辑框的**底**（`ui/fieldBox.ts`）：清透冷瓷灰底 + 微细描边，聚焦 / 打开才是不透明 accent 边。**有框 = 能改**不变 |
| canvas | `canvas` | `#f6f5f3` | 工作面板里画布那一块中性浅底，比桌面浅一档，纯白纸面浮在它上面 |
| group | `group` | ink 3% | 设置页字段组（`FieldGroup`）的底，比 hover 还淡一档 |
| accent | `accent` / `accent-subtle` | `#2c73de` | **小面积**：焦点环（`focus-ring`，**不透明** 2px + 2px offset（2026-10-07 从 1 改 2）——45% 透明那一版对所有底色只有 1.9:1，2026-09-14 审计 S2）、AI。色相取自品牌蓝 #5A92E5，压深到蓝字 4.5:1（第二十五节）；链接不再用蓝 |
| danger | `danger`（锚点） | `#c4442a` | 只表达语义。派生 `-surface` / `-border` / `-content`（第二十六节） |
| warning | `warn`（锚点） | `#b07400` | 同上。锚点对白只有 3.9:1——只给图标 / 圆点，字一律 `warn-content` |
| success | `ok`（锚点） | `#2b7649` | 同上 |
| info | `info` | = accent | 同上（锚点就是 accent） |
| shadow | `shadow`（投影 token、遮罩） | `#1c1b18` | 所有投影模糊层与遮罩的底色（`color-mix(shadow N%)`；`bg-shadow/N` 是对话框 / 覆盖抽屉的遮罩） |
| shadow-edge | `shadow-edge`（只在投影 token 里） | = shadow | 投影的 1px 环；暗色换白（暗底上的黑环看不见，第二十八节） |
| paper | `paper` | `#ffffff` | **纸**：画布上的页面、图的缩略图底。文档内容的颜色，两套主题同值（第二十八节） |
| paper-ink | `paper-ink` | `#1b1b18` | 界面画在纸上的记号（网格、透明棋盘格、占位框的字）。同上，不跟主题走 |
| key | `key` / `key-hover` | `#ebeae6` / `#e0ded8` | 次级按钮的实体面（暖灰键帽，静止 / 悬停）；暗色 `#33312d` / `#45433e`，纸上回到浅色（第五节 Button） |
| thumb | `thumb` | = surface | 浮起的那一块：分段 / 选项格的选中 thumb、开关钮、滑杆钮（配 `shadow-thumb`）；暗色比面板亮一档 |

工具类名沿用旧名（不为了改名动七百处调用），对照表也写在 index.css 顶部。

规矩：蓝色不做任何大块背景、不做按钮填色（主按钮是近黑 `bg-ink`、字是 `surface` 色）；持久表面里只有「真的是一张卡」的
东西（`shadow-card`，**只经 `ui/Card` 一处**）与画布上的白色纸面（`shadow-page`，柔和漫射纸影，不含 1px 环）有投影，分区 / 列表行 / 输入框仍是平的
（按钮与分段控件的键帽材质是按钮自己的一套，见第五节，不是给表面加抬升）；
浮层只有 `shadow-pop`（菜单 / popover / 浮条）与 `shadow-dialog`（对话框 / 命令面板）两种，都是
「1px 半透明环 + 一层大模糊」（`shadow-pop` 另加一层贴边接触阴影），浮层**不再画实色 border**；Tooltip 是 ink 底白字；surface 之间靠极轻的
明度差与半透明 hairline 分层，不靠框。

## 二、圆角

`--radius-*` 先整个清空再定义，Tailwind 自带的 xl / 2xl 写了也不生效。

| 档 | 值 | 给谁 |
| --- | --- | --- |
| `rounded-xs` | 4 | 16px 高以下的小片：kbd、计数角标、缩略图上的标签、复选框 |
| `rounded-sm` | 6 | tooltip、20px 行内小片、分段选择器的内层滑块 |
| `rounded-md` | 8 | 28px 紧凑按钮、分段选择器外槽、行（列表 / 树 / 菜单项 / select 项）、可编辑框、小卡 / 缩略图、说明条（`Notice`） |
| `rounded-lg` | 12 | 卡片（`Card`）、菜单 / popover / select 弹层的外壳、多行浮动面板、空态图标底座 |
| `rounded-panel` | 16 | 对话框、工作面板、改图助手输入框、命令面板 |
| `rounded-full` | | 32px 仪式性主动作（对话框页脚 / 页面 CTA / 顶栏导出）、**圆形图标钮**、chip、toast、单行浮动条、圆点、开关、徽章 |

**外层圆角 = 内层圆角 + 内边距**（菜单 lg 12 = 项 md 8 + 内边距 4；卡 12 包 8 的封面；分段 md 8 = 滑块 sm 6 + 内边距 2）。
**浮动外观三档**：单行（≤36px）的浮动条 = 胶囊；多行浮动面板 = 12；模态 / 面板 / 命令面板 = 16。
门禁：`rounded-*-[…]` 任意值与内联 `borderRadius` 都不许出现。

## 三、密度

Tavotto 是「紧凑工具」那一档：**控件一律 28px（`h-7`）**——按钮、输入框、下拉、图标钮、
树行、菜单项全部同高，一行里的东西天然在一条中线上。行内 gap 按 4 / 8 走
（`gap-1` / `gap-1.5` / `gap-2`），分区之间靠 `Section` 的固定留白。

三档定义：

- compact row 28：控件与列表行（已落地）
- normal control 32：对话框页脚的按钮、页面级 CTA、命令面板输入行（2026-10-07 落地：`Button size="lg"` / `IconButton iconSize="lg"`）
- setting row 48：设置页一行（Session 5 落地：`SettingRow` `density="normal"` 最小 48px，
  `compact` 最小 32px；见第十二节）

不允许某个页面自己决定按钮高度。

## 四、图标

见 `docs/ux/ICONOGRAPHY.md` 与 ADR 0052：只有 `components/ui/icons` 自绘的一套（24 网格、描边 2
按比例缩放、闭合外形外角 ≥ 2.5、标点是直径 2.5 的实心圆、每图 ≤ 3 个元素），四档
12 / 14 / 16 / 20，`IconProvider` 给默认值；开关 / 激活态用实心孪生 `filled`，不只靠底色。下拉的记号**只有 chevron-down**（收起朝下、展开转到朝上），
不许用「<」或别的字形表示下拉。图标钮（Pin / Close / Copy / Refresh / More）走 `IconButton`：
28×28、16px 图标、透明底、hover 才浮出 surface-hover。低频操作不给更重的视觉。

## 五、控件

- **Button**：五档 `primary`（近黑键帽、surface 色字，每个上下文最多一个）/ `secondary`（暖灰键帽 `key` 底，
  工具操作默认）/ `ghost`（无边无底）/ `danger`（红字 ghost，行内 / 菜单旁）/ `danger-tinted`（**只给对话框页脚**的
  破坏性确认：danger-surface 底的浅红键帽 + 0.5px 红环 + danger-content 字 + 600，配 `size="lg"`；永远不用实心红，
  2026-10-07）。高度 28（sm / md）与 32（`lg`，对话框页脚 / 页面 CTA）。`active` 是 selected 轻 tint +
  字重。忙碌态自带。层级落在 `data-variant` 上，用例认它，不认类名。
- **按钮材质**（2026-12-22，用户看原型批准全站一起换；`index.css` 的 `.btn-*`，components 层）：
  primary / secondary / danger-tinted 是实体键——面上一道自上而下到透明的光泽、上沿 1px 高光、下沿 1px 暗边、接触影
  （secondary 与 danger-tinted 另有 0.5px 细环）。悬停：投影加深加远，键抬起来（不位移；danger-tinted 只换底色）；
  按下：**下沉 1px + 内凹**。ghost / 红字 danger 静止与悬停是平的，按下只出一道内凹槽、不下沉。
  规矩：三态的投影层数与内外逐层对应（否则过渡会跳）；时长 `fast`；禁用（含 `aria-disabled`）不抬升不下沉；
  选中（`active` / `aria-pressed`）与开着浮层的触发器（`data-state=open`）压平；`[data-on-paper]` 用浅色那一份；
  forced-colors 下补系统色边框。材质值只在 `index.css`（浅深两套 `--btn-*`），组件与页面不手写投影或渐变。
  这是「交互态不位移」的又一处登记豁免（只有 1px 纵向、只在按下）。
- **IconButton**：`label` 既是可达名也是气泡，一份文案两处用。**圆形**（`rounded-full`，2026-10-07）：28（md / sm）、
  32（`iconSize="lg"`）、20（`xs`，只给行内）。
- **可编辑框只有一副**（`ui/fieldBox.ts`，2026-09-14 审计 S8）：`field` 底、静态无边，hover 底加深一档，
  聚焦 / 打开不透明 accent 边，禁用 opacity-40（形态 2026-09-15 参考 Codex 改成「只换底色」，第二十二节）。
  TextInput / TextArea / NumberField / Select / SearchInput / 样张选择器触发器（`PickerTrigger`）全从这里取；
  改图助手的输入框是浮在对话流上的玻璃，另一副。
- **TextInput**：`invalid`（红边 + aria-invalid）、`suffix`（**框内**后缀，数字自动右对齐）。
- **TextArea**：高度跟着内容走（`scrollHeight` 自适应，`maxRows` 封顶后框内滚动；2026-09-14 二审 A1）。
  调用点不再自己算 `rows`——按硬换行数算的话，一行源码两行显示的图例名第二行会被裁掉。
  画布文字的编辑框也是它（文档字体只是 `style`）。
- **ColorField**：只有一块 32×20 的色块，宽度由它自己定；调用点不传宽度（浮动栏那四处
  `w-[86px]` 是色号框时代的残留，删于二审 A3）。
- **行内的危险动作先就地确认**（二审 A2）：密集列表里的「删除」不弹模态，那一行原位换成
  「删除「x」？ [删除] [取消]」，焦点落「取消」，Esc / 焦点离开 = 取消；Esc 要在 window 的捕获
  阶段拦，否则 Radix 的 Dialog 先把整个设置窗口关了。样式删除、终止会话这类整块对象仍走 `askConfirm`。
- **NumberField**：`unit` 是框内单位 `[ 393.7      mm ]`，数字右对齐、单位靠右，一列数字框的
  单位排成一条竖线；框外后缀（`[393.7] mm`）已于 2026-09-11 最终 Session 全部迁完并删掉，
  单位漂在框外没有来路。
- **Select**：全仓唯一的下拉（`nativeSelect.test` 守着）；`title` 给当前取值的解释。带样张的取值
  （线型 / 标记 / 填充纹理 / 色图 / 箭头端型）用 `Popover + PickerTrigger + OptionGrid`，触发器与
  Select 同一副框；`aria-haspopup` 字面量不在页面里出现（`foundation.test` 守着）。
- **Checkbox / Radio**：16px 方块 / 圆、xs 圆角、选中近黑 + 白勾（唯一允许加粗描边的图标）；hover 只加深
  （2026-09-15 全面打磨 B04 / A07：14 在 48px 的设置行里像角标，OpenAI 18 / Claude 16）。
- **Toggle**：唯一的滑动开关，32×18、胶囊钮 19×14（`switch-*` 色 + `shadow-switch-*` 投影）；开 = 主色实轨 + 顶部 1px 高光，
  关 = 暖灰实轨 + 柔边 + 顶部内阴影；滑动 `duration-base` + `ease-pop`、不过冲，按住时钮朝行进方向拉长 2px。
  2026-12-15 用户嫌原来的 28×16 黑轨 + 空心描边「不精致」，按参考视频做了三版原型、经 agy 审阅后**用户选定 A1（柔边）**：
  关态柔边对白约 1.7:1，**有意不走 border-control 的 ≥3:1**——开 / 关靠整条轨道「蓝 / 灰」与钮在哪一头两条线索区分，不靠那圈边。
  名字必填；滑块动 translate（二审 E4）。复选框的勾 / 单选的点
  与框同一个 `fast` 淡入（E5）。`CopyButton` 的「复制 → 已复制」两份内容叠同一格取宽者、图标淡换（E7）。
- **Badge**：胶囊、16px 高、五种语义色。
- **Tabs / tabClass**：下划线标签页，选中 = **600** + ink + 2px 近黑线（2026-09-15 打磨批次 A，用户拍板「页签选中态可以 600」；
  二审 A4 的关切——加粗让邻居挪 1.5px——由 `Tab` 在布局前量一次加粗后的宽度给自己 `min-width` 解决，
  不复制子元素，`textContent` 类判据不受影响）。那条线是 tablist 上
  **唯一的一条**，切换时滑到新页签（二审 E2）。**只负责切换视图**
  （右栏「属性 / 改图助手 / 画布」、版本抽屉「该版本 / 当前」、问题面板「当前图 / 整个文档」、
  刻度卡「X 刻度 / Y 刻度」）。**键盘**（2026-09-14 审计 S4）：只有当前页在 Tab 顺序里，
  ← → Home End 换页并当场切换；`Tab` 传 `panelId` 得到 id / `aria-controls`，内容区套
  `TabPanel`。右栏三个模式是同一个 tablist 的三个页签（ADR 0010 §3 的 2026-09-14 修订）。
- **Segmented**：分段选择器，**一组互斥的取值**——对齐、刻度方向、纵横比、布局方向、
  作用范围（含导出对话框的输出范围）。28px 一行、容器 `surface-hover` 浅灰 + 一道内影（浅凹槽，`.seg-track`）、无外框、内边距 2；
  选中项是**浮起的键帽 thumb**（`bg-thumb` + `.seg-thumb`：上沿高光 + 0.5px 环 + 0 1px 3px；2026-12-22）+ 600 + ink，未选中 ink-3、hover ink（2026-09-15 打磨批次 A：
  此前白底外框 + `selected` 灰 tint，与列表行的选中同形；OpenAI 与 Claude 的分段控件都是灰容器 + 白 thumb）。OptionGrid 仍是原来的 `shadow-thumb`。
  那块 thumb 是整组**唯一的一块**，换值时滑到新的一格（二审 E2；各格等分，字重变化不会挪动邻居）。页签负责切换视图，不负责属性取值（2026-09-13 审计 §6「控件语法」）：
  此前它也是下划线页签，选一个值长得像在切换页面。互斥取值超过四五档、或标签很长时用 `Select`。
  **键盘**（2026-09-14 审计 S3）：整组只占一个 Tab 停靠点（选中项），← → Home End 换值并带
  焦点，禁用项跳过；`role="radio"` 字面量只许出现在它与空间型选择器（OptionGrid 一族）里，
  `foundation.test` 守着。
- **listRowClass**：树行 / 列表行的共同外观：`size` sm 28 / md 44 / lg 52、圆角 md 8、hover / selected / hidden 三态，
  **选中 = selected 底 + 600**（2026-10-07）；行里的 meta 用 `rowMetaClass(selected)`（选中时 ink-3 → ink-2）。
  拖放落点是 `dropLineClass(pos)`：2px accent 条 + 左端 4px 圆点。
- **RowMenu**（`useRowMenu` + `RowMenu`）：一行的 ⋯、右键、⇧F10 / ContextMenu 键打开**同一份** `MenuItem` 清单；⋯ 只在
  hover / focus-within / 打开时看得见，行聚焦时它在 Tab 顺序里（tabIndex 0），否则 -1；自己管 roving focus、整张列表只许一个
  Tab 停靠点的列表传 `tabStop={false}`，⋯ 恒为 -1，键盘入口只剩 ⇧F10 / ContextMenu 键；宿主自己不可聚焦、又不在一列里
  （当前项目卡）时 `tabbable`，⋯ 常驻 Tab 顺序（两者互斥，`tabStop={false}` 优先）。行的主操作「常态打不开」（目录已不在）用
  `aria-disabled` 不用 `disabled`：焦点仍落得进行里，⋯ 才够得着。菜单项标的快捷键只标那个键在这一行上真会做的事。菜单项图标一律经 `MenuItem icon=`
  （ink-2，危险项跟字走红），不在 children 里自己排。
- **TreeRow**（`treeIndent` / `TreeChevron` / `TreeIcon` / `TreeCount`）：树行的固定列——
  缩进 8 + 14 × 层级、16px 折叠箭头列、16px 类型图标列、右对齐计数。图层树与图内
  元素树共用；叶子行留空的箭头列，同层的图标才对得齐。层级只靠缩进与箭头，不靠留白。
- **SearchInput**：面板顶部的搜索框，唯一的一种——与其它可编辑框同一副框（S8 之前是安静的
  surface-2 填充框）；左侧放大镜固定列，有内容才出清除钮；Esc 先清空再失焦。
- **说明条 `Notice`**（2026-10-07 恢复为原语，第二十六节；2026-09-15 那次删除作废；**2026-10-16 改版为「一行中性提示」**）：`tone` neutral / info / ok /
  warn / danger，8 圆角、`surface-hover` 底、**无边框**、最小高 30，**文字永远 ink 一族**（`title` 之下的 `children` 是次要灰字 ink-2），图标 14px 单色 ink-3、
  **只有 danger 档图标染 danger 色**，图标按语气（阻断圆叹号 / 警告三角 / 信息圆 / 完成对勾），可选 `title`、右侧**一颗 ghost** `action`、折叠的 `detail`
  （「详情 ›」+ 等宽灰底块 +「复制」）。对话框里放在页脚上方（加载错误放顶部）；设置组里作为组内最后一行。设置页的 `InlineWarning` 逐页迁到它。
  细则与门禁见 `docs/rules/frontend/ui-visual-discipline.md`「说明条与不推挤」。
- **StatusPill**：20px 胶囊、11 / 500、锚点派生的底与字，可选锚点色圆点。**状态**（就绪 / 需要登录 / 失败）用它，计数与版本号仍是 `Badge`。
- **Card**：`appearance` raised（白 + shadow-card）/ subtle（surface-2 填充）/ plain；`padding` none / sm 8 / md 12；
  `interactive`（hover 画 1px outline，offset -1，几何不变；`lift` 是登记豁免，见下条）/ `selected`（border-strong outline + selected 底）；可交互的卡
  `:has(:focus-visible)` 画 accent 环。圆角 lg 12。`shadow-card` 只在 `Card.tsx` 里写（门禁）。
- **Card `lift`（几何不变的唯一登记豁免；2026-10-15 用户拍板，同日晚放宽）**：首页项目卡这类「品牌位置」允许明显浮起——hover 与键盘聚焦时整卡
  `translateY(-2px)`（上限 2px、只许整数像素）+ `scale(var(--card-lift-scale))`（默认 1.015，上限 1.02）+ 阴影从 `shadow-card` 升到 `shadow-lift`
  （接触影 + 大主影 + 1px 品牌蓝描边 `--lift-halo`，accent 20%；不要外发光），时长 `duration-base`、`--ease-pop`；按下回落（位移 0、缩放 1，像被按下去）；
  `prefers-reduced-motion` 下不位移不缩放、只换阴影 / 描边；`disabled` / `selected` 不浮起。静止态写恒等变换（`translate-y-0 scale-100`，不是 none——
  none ↔ 非 none 会让每次 hover 整页重排一次）。**禁**：超过上述上限、径向高光、陶土色、常驻 `will-change`、`filter` / `backdrop`。只在 `<Card lift>`
  显式开启（目前仅 `HomeView` 的最近项目卡），其余卡一律「默认几何不变」。门禁：`foundation.test`（交互态位移 / 缩放只有 Card.tsx 一处）、
  `foundationPrimitives.test`（位移 ≤2px 整数、缩放只读 `--card-lift-scale` 且 ≤1.02）。
- **Section / SettingSection / Disclosure / Details**：分区与折叠。
- **「去到」的记号只有一枚**（2026-09-14 审计 A4）：尾随的 `ChevronRight`（xs），给「X 轴刻度 ›」
  「在子图页编辑刻度线与边框 ›」这种往下 / 往旁边走的入口；往上走的路是身份头的**面包屑**，
  每一级祖先都是按钮（`data-crumb=<gid>`），不再另写「所属子图 / 所属系列」一行。
  `CornerUpLeft` 不在检查器里出现。
- **示意图只在一处可编辑**（A5）：四边刻度线 / 边框 / 网格的示意图只在子图页；刻度组页只留字段
  与一条去子图页的链接。示意图的用法说明只给读屏（`aria-describedby` + `sr-only`），不常驻。
- **名字的可读性在 `engineLabel` 出口统一**（A3）：mathtext → 可读文本（`roles/mathtext.ts`）对树 /
  问题面板 / 导出清单 / 上下文栏 / 图例项一律生效；引擎按字数截断的名字在树行用 `untruncatedLabel`
  补回全文、由 CSS 按宽度截（S15）。

- **光标一律箭头**（2026-09-15 拍板；2026-10-07 门禁化）：按钮 / 复选 / 单选 / 折叠头 / 标签一律箭头，手形只给真正的
  `<a>` 链接。页面里的手形光标类全部删掉、`foundation.test` 禁止再写，`index.css` 的 base 层兜住 UA 默认值
  （`button` / `summary` / `label` / `input[type=checkbox|radio|color]`）——同一行里按钮手形、
  分段选择器箭头，是「同一件事第二种写法」的最小形态。**唯一例外**是可拖的卡（素材卡）：抓手光标说的是「能拖」。

状态四态必须可辨：hover（surface-hover）< active（surface-active）≈ selected（selected +
字重 / 对勾）；disabled 统一 **`opacity-40 + cursor-not-allowed`**（一档，2026-09-14 审计 S7 之前
有 35 / 40 / 45 / 60 四种），不用 pointer-events-none（那会连 title / tooltip 一起吞掉），
`foundation.test` 守着两条；destructive 只有红字，不用红底。
未选中复选框 / 单选的边框用 `border-control`（≥3:1；开关关态轨道 2026-12-15 起是柔边，见 Toggle），`border-strong` 只做 hover
输入框与区域边界（S10）。

- **Dialog**：打开后焦点落在 `role=dialog` 容器本身（不预选控件；读屏先念标题与说明），
  关闭钮画在右上角但 DOM 排在正文与脚部之后——第一下 Tab 进正文第一个控件，Shift+Tab 或走到
  末尾才到关闭钮；Esc、`busy` / `blockDismiss` / `covered`、关闭还焦不变（2026-09-14 审计 S1）。
  2026-10-07（第二十六节）：宽度 sm 400 / md 480 / lg 560 / xl 760 / shell；`rounded-panel` 16；标题 15 / 600、正文
  `type-reading`；页脚三槽 `{ start, secondary, primary }`（旧的整段 `footer` 仍可用），按钮 32；正文会滚时页脚吸底变毛玻璃
  （`data-scrolled`，尊重 reduced-transparency）；**Esc 永远是安全答案**（`onEscape`：确认框 = 取消、关窗三选一 = 取消；
  `blockDismiss` 时点外面仍不算回答；真正的闸门 NativeConfirm / ScriptInput 不给它）；遮罩只由最底下那个开着的对话框画；
  **每个上下文一颗主按钮**，对话框页脚的破坏性动作用 `danger-tinted`（CloseGuard：`[不保存] … [取消] [保存并关闭]`）；
  对话框常驻挂载、`open` 由载荷驱动（不写 `if (!x) return null`）。

## 六、文字

十一个角色（`index.css` 的 `@utility type-*`），层级由角色定，不由页面自己挑组合（2026-10-07 增 display / heading / reading，
title 升 600、caption 升 12 / ink-3，第二十六节；2026-10-19 增 hero，只给新手教程欢迎页，ADR 0136）：

| 角色 | 值 | 给谁 |
| --- | --- | --- |
| `type-hero` | 44 / 52 · 650 · 0.02em · ink（≥1280×760 为 56 / 64，矮窗口 36 / 44） | **只给**新手教程欢迎页那一句「直接在图上改」（ADR 0136）；别的页面不许挑 |
| `type-display` | 24 / 30 · 600 · -0.02em · ink | 首页、空画布这类「一屏只有一件事」的大标题（取代 `text-[24px]` 一类例外） |
| `type-heading` | 17 / 24 · 600 · -0.01em · ink | 属性栏对象名、设置页页头 |
| `type-title` | 15 / 20 · 600 · ink | 对话框标题、空态标题（2026-09-15 从 14 抬到 15；2026-10-07 从 500 升 600） |
| `type-reading` | 13 · 行距 1.6 · ink | 阅读面正文：改图助手回答、对话框正文（Dialog 默认给）、设置说明 |
| `type-section` | 12 / 16 · 500 · ink | 分区小标题、菜单组标题。2026-09-14 审计 S9：中文没有大写、字距看不见，靠「深 + 重」与行标签（12 · 400 · ink-2）拉开；二审 B2（拍板「甲」）英文也去掉大写 + 字距，两种语言同一个骨架 |
| `type-body` | 12 / 16 · ink | 正文 |
| `type-control` | 12 · 颜色随控件 | 控件里**要读的值**（输入框 / 数字框 / 下拉 / 分段 / 样张格）。2026-09-14 审计分歧 1 拍板：值试到正文档，标签 / caption / meta 留 11，28px 不变 |
| `type-caption` | 12 · 行距 1.5 · ink-3 | 说明文字（2026-10-07 从 11 / ink-2 改：ink-2 拉深后留给标签） |
| `type-meta` | 11 · ink-3 | 元数据、路径、计数 |
| `type-number` | 12 / 16 · 系统字体 + tabular-nums | 数值：输入框里的值与单位、只读的尺寸 / 计数 / 缩放 / 像素读数（二审 B1，拍板「乙」）。快捷键与 `Kbd` 同样是系统字体 + tabular-nums（2026-09-15 全面打磨 B05：Claude 的 kbd 全部 `font: inherit`）。等宽字体只留给代码、路径、脚本名与 matplotlib 取值代号 |

**数值与单位**只有一个写法（`i18n/format.formatQuantity`，2026-09-14 审计 S11）：字母单位（pt / mm / px /
ppi）前一个空格，`%` / `°` 贴着数字；i18n 字串里写 `{{x}} pt`，代码里拼字符串走 `formatQuantity`；
`NumberField` 框内单位是独立的一列，不经它。此前 `{{x}}pt` 21 处无空格、`{{x}} mm` 22 处有空格并存。
**宽 × 高**也只有一个写法（`formatSize`，二审 A8）：`80 × 57.6 mm`——`×` 两侧各一个空格、单位前一个空格；
i18n 字串里写 `{{w}} × {{h}} mm`，`resources.test` 守着（此前 `{{w}}×{{h}} mm` 十处、`{{w}} × {{h}} mm` 五处、
`{{w}}×{{h}}cm` 一处并存，`measure.mmSize` 与 `mmSizeSpaced` 两个 key 同一件事）。

字号阶梯只有 xs 11 / sm 12 / base 13 / lg 14 / xl 15 五档（xl 只给 `type-title`；17 / 24 只经 heading / display 两个角色出现）；
`text-[Npx]` 不许出现（营销页 /try 的三个展示级字号按个数豁免在门禁里）。字重 400 / 500 / 600：**600 只在角色与原语里**——
标题角色（title / heading / display）、页签 / 分段 / 列表行的选中态（`tabClass` / `Segmented` / `listRowClass`）、表单分区标题
（`FormSection`）、对话框页脚的危险浅底胶囊（`danger-tinted`）；页面里不写 `font-semibold`，`foundation.test` 按文件计数守住。

## 七、动效

时长只来自 token：`fast` 120 / `base` 180 / `slow` 240 / `exit` 90；形态只有
opacity + ≤4px 位移 + scale 0.97~1；没有缩放炫技、漂浮。`prefers-reduced-motion`
是硬约束（JS 动画走 `lib/motion.tween()`）。

**允许适当的回弹**（2026-09-15 用户拍板，改图助手质感那一轮定下）：回弹只有一条曲线
`--ease-spring` = `cubic-bezier(0.34, 1.4, 0.64, 1)`，峰值约 5%，只给「新内容落位」的收尾——对话块 / diff 卡的
`settle-in`、发送 ↔ 中止的图标互换。幅度跟着位移走（4px 位移上的回弹是 0.2px），它改的是收尾的手感，
不是一个看得见的弹跳；退场、hover、跟随输入的东西一律不用它。要更明显只动这一条曲线的 y1（1.56 ≈ 10%
是上限，再大就是弹跳不是收尾），不在页面里另造第二条。JS 侧同一份在 `lib/motion.EASE_SPRING`（motion.test 对拍）。

**2026-09-14 二审 E2 / E3 的修订（用户拍板「甲」）**：「≤4px 位移」针对的是浮层进场。**位置跟随型指示物**
（页签下划线、分段选择器的选中底）允许在同一控件内滑到新位置；**折叠分组**允许高度跟着内容展开 / 收起
（`grid-template-rows: 0fr ↔ 1fr`）。两者都是 `base` 进 / `exit` 出、无回弹、首次落位不播、
`prefers-reduced-motion` 下即时。它们解释的是「谁被选中了 / 哪些行是新出现的」，不是装饰。
实现只有一份：`ui/slidingIndicator.useSlidingIndicator`（Tabs / Segmented 共用）与 `ui/Field.Reveal`
（Disclosure；原生 `<details>` 用 `::details-content` 在支持 `interpolate-size` 的引擎里同样长高）。

**加载只有四种写法**（2026-10-07，第二十六节）：进度条 = `ui/ProgressBar`（点阵：未完成稀点、已完成密点，不定进度是一段密点来回扫，ADR 0168；画布冷启动叠在图上的那条仍是 `animate-sweep`）；骨架 = 静态
`bg-surface-hover` + 65% 不透明，不动；「进行中」的字 = `text-shimmer`；按钮 / 行内 = `LoaderCircle animate-spin`。Tailwind 的
呼吸动画（pulse）被 `foundation.test` 禁掉。唯一例外是改图助手的思考小球（`ui/ThinkingOrb`，ADR 0165）：过程组组首、等第一个字的那一格与空白面板，结束后也慢速在动；它不是通用加载件，别处照旧这四种。一次性的「看这里」（问题定位高亮）是 `animate-attention`，有限三次。

**写了 `transition-*` 没写时长的，默认档也是 token**（二审 E1）：`--default-transition-duration`
= `--duration-fast`、`--default-transition-timing-function` = `--ease-standard`（对称曲线，给 hover /
颜色 / 折叠箭头这类来回都要顺的过渡；`--ease-pop` 进场、`--ease-exit` 退场不变）。此前 53 处落在
Tailwind 自带的 150ms——`foundation.test` 抓 `duration-150` 字面量，抓不到「没写」；`motion.test`
守着默认档与 token 同源。

**图标微动效是登记豁免**（ADR 0156，用户 2026-10-31 在演示页逐个看过、46 个全要）：界面图标（只限 `components/ui/icons`
的图标集，品牌标与画布不在内）可以有超出上面三条形态的动作——整枚转 90° / 360°、格子缩到 0.6、斜线一笔画出——时长 300–720ms
写在 `icons/motion.ts` 的登记表里而不是 token。前提：一次性（只有原来的 `Spinner` 循环）、播完回静止形、跟着用户动作走
（点按钮 / 指针进按钮 / 调用方显式 `playIn` 的状态出现），`prefers-reduced-motion` 下不播。按钮里没有自己点按动作的图标，点的时候整枚轻按一下（缩到 0.84 弹回，260ms）。关键帧只在 `icons/motion.css`，
`icons/motion.test.tsx` 守着登记表与关键帧同源。

**激活码胶囊与激活礼花是登记豁免**（维护者 2026-11-28 拍板；学 sucodee「Code Input」的设计语言）：`license/CodeCapsule`
（Pro 页「通行证」那一行下面）可以超出上面三条形态——形态之间模糊交叉淡化（blur 6px）、字从下面带 3px 模糊落进格子、
光标框在格子间滑（`--ease-spring`）、「激活码不对」整条左右抖一下（420ms，只有这一个失败码抖；别的失败不抖、码留着）；
激活成功变成中性胶囊 + 钛色切面星「已激活 Pro」，并从胶囊撒一小捧礼花（`license/burst.ts`，手写 canvas、经 `lib/motion.tween`、
`BURST_MS` 950ms、颜色只取 `--color-pro-ti-*` 与 `ink-faint`，不加动效依赖）；左轨的星在这次会话里刚点亮时整颗转一圈。
前提：都跟着用户动作走、一次性（只有光标闪烁与「正在验证」的转圈 / shimmer 循环），礼花只在**这一次** `activate()` 成功时放
（载入已激活、刷新、续费都不放），`prefers-reduced-motion` 下不模糊、不抖、不滑、不出粒子、状态直接换。关键帧与超出 token 的
三个时长（抖动 420ms、光标闪烁 1.06s、礼花 950ms）只在 `license/codeCapsule.css` / `burst.ts`，别处不许照抄。

**对比玻璃板入场是登记豁免**（维护者 2026-12-22 批）：修改方案弹窗的「滑动」对比打开时，玻璃板从图的右边滑到中间，一次，
`SLAB_IN_MS` 520ms（`changePlan/GlassCompare`，经 `lib/motion.tween`）。它演示的是「这块板可以拖」，所以走满半张图。前提：用户一碰
把手就停在用户的位置；新版刚出来（已有旧图淡出）时不播；`prefers-reduced-motion` 下直接落在中间。别处不许照抄这个时长。

**跟随选中项滑动的指示物用 `--ease-snap`**（2026-10-15）：Segmented 的 thumb 与 Tabs 的下划线 = `duration-base ease-snap`，
`cubic-bezier(0.32, 0.72, 0, 1)`，不过冲、终点 y = 1；JS 侧同一份是 `lib/motion.ts` 的 `EASE_SNAP`（`motion.test` 逐字节看护）。

## 八、少用容器

留白、对齐、字体层级、hairline 优先；卡片只给「真的是一张卡」的东西（注册表条目、
改图助手里改了脚本的那张 diff 卡）。一个页面里所有东西都有框，说明设计失败。

## 九、素材库 / 脚本区 / 树（Session 3 定下的形态）

- **素材卡**：预览 3:2 白底，上面**不压任何标签**（格式 / 尺寸 / 接入状态 / 使用次数全在
  下方两行文字里，用「·」串起来，使用次数靠右）；hairline 常态、hover 加深一档、选中是
  selected 轻 tint + 名字加粗。抽屉最窄 280px 也是双列——这是素材库不是看图器。
  悬停时右下角的就近入口是 24px 图标小片（名字在 title 与读屏文本里）。
- **脚本行（File Row）**：`● 文件名   状态一句话   ▶`，28px 一行，状态点 6px 坐在 16px 列里
  （实心 = 已关联、空心 = 未运行、呼吸 = 运行中、红 = 失败），运行 / 取消是同一颗
  IconButton，常态 ink-3、行 hover 才与文字同色。分组名 + 计数是 type-meta，不是标题。
  恢复路径（可能需要原环境）是这一行的第二行，缩进到文件名列，不套框。
- **抽屉标题**：`名字  计数`，计数只是一个 type-meta 数字，完整的「N 个元素」给读屏；
  钉住是 IconButton。
- **树**：TreeRow 四列；聚类行有类型图标与右对齐计数；⋯ 菜单 hover / 键盘落到行里才出现。

## 十、问题面板 / 项目接入状态（Session 4 定下的形态）

「自动检查 + 自动修复」是卖点，这两屏要像产品功能，不像 CI 报告或运维面板。

- **筛选条**：`● 阻断 25   ● 警告 110   ● 建议 30` 一行 28px 的开关，等级色只在 6px 的点上；
  选中 = selected 轻 tint + 字重，hover = surface-hover；数字 tabular-nums。不套外框、不铺红黄。
- **自动修复行**：`N 项可自动处理   [全部处理]`——surface-2 底的一条，数字领句、12px 500，
  按钮是这一屏**唯一的 primary**（近黑填色）。组头与行里的修复钮都是 ghost。
- **问题组头**：`折叠箭头(xs) · 等级图标(sm，只有图标带色) · 标题 / N 个对象 · 等级 · [全部修复]`，
  sticky 在滚动区顶上；不再给图标铺淡色方块。
- **问题行**：两行——主语（12px ink）与 `当前 → 要求`（type-meta，箭头 ink-faint、要求 ink-2），
  「修复」常态 ink-3、行 hover / focus-within 才与文字同色；技术详情是 20px 高的 type-meta 折叠，
  **只在行被指到 / 聚焦 / 是「当前」时出现**（打开过就常驻；2026-09-14 审计 C1：五条同类问题曾是五行
  「› 技术详情」）。
  一组默认只展开前 5 行，其余收进「显示其余 N 项」（差不到 3 行不折）；「当前」落在折起部分时
  整组自动展开。
- **接入状态**：对话框 `lg`（560）。一张图一行：`[64×48 缩略图] 文件名 / ✓ 状态 · 脚本名   [主动作] ⋯`，
  行间 hairline，不套卡片。一行只有**一个**主动作（该状态下最可能对的那一个）；重新试运行、改绑 /
  选择源脚本收进 ⋯ 菜单（`IconButton` 触发 `Menu`，脚本列表是 `MenuSub`）；冲突的候选是唯一的例外，
  在第二行逐个列出。状态记号 12px：CircleCheck(ok) / CircleDashed(ink-3) / TriangleAlert(danger) /
  CircleMinus(ink-faint)。全部就绪只说一句「✓ N 张图已就绪」，「重新扫描」是 secondary。

## 十一、2026-09-11 Session 1 的处置记录

改了什么、哪些页面自动受益、哪些留给后续 Session，见同日提交信息与
`docs/rules/frontend/ui-visual-discipline.md`。

## 十二、设置窗口（Session 5 定下的形态）

设置是「成熟桌面设置窗口」那一档，不是全屏面板、也不是内容撑高的对话框。

- **外壳**：`SettingsDialog` 固定 **1000×680**（`SHELL_WIDTH` / `SHELL_HEIGHT`），由 `Dialog` 的
  `max-w-[calc(100vw-2rem)]` / `max-h-[86vh]` 在小窗口上收缩，外框永远在视口内；圆角 `lg`、
  hairline 边框、`shadow-pop`，纸白 surface，没有玻璃。`Dialog chrome="shell"`：44px 标题栏
  （type-title「设置」+ ghost `IconButton` 关闭）+ 一根 hairline，正文不带内边距、不滚，
  子树自己决定哪一列滚。
- **导航**（2026-10-07 修订，设计审计 §9.1）：左列固定 **200px**（`sm:w-50`），与内容之间一根 hairline。顶上一个
  28px 的**搜索框**（`SearchInput type="search"`；按 `settings/settingsRegistry.ts` 登记的行名 + 按语言给的关键词纯本地过滤，
  搜索时分组隐去、只剩命中的分区与它们命中的行，点一行 = 切到那一页并把那一行滚进视野、亮一下；不发任何请求）。
  九个分区按 `NAV_GROUPS` 分四组：应用（通用 / 项目）· 工作流（样式 / 规范 / 导出）· 集成（改图助手 / Python 库）·
  系统（帮助与诊断 / 关于与更新）；组名 **12 / 500 / ink-3**，只在 ≥640px 显示，组间 16px。项 **30px、13px、8 圆角**
  （`listRowClass` 那一份）；当前项 = `selected` 轻 tint + **600**，hover = `surface-hover`，没有深灰块、没有蓝。
  有没存的草稿的那一页，项上挂一颗 6px accent 点，切页 / 关设置先问（`askDiscardDraft`）。<640px 时导航变顶部一条可横滚，
  组名与搜索藏起来只留组间距。
- **内容区**：`[data-settings-content]` 独立滚动，`px-6 py-5`，`scrollbar-gutter: stable`
  （有没有滚动条内容都从同一条竖线起排），底部 `mb-2` 让滚动条在圆角之前结束。分区之间 `gap-6`（24px）由这里统一给，
  页面自己不带外层 gap。**内容模式**由 `CONTENT_MODE` 按分区声明：`normal` 是一列**居中**、最大宽 `CONTENT_MAX_WIDTH` = **680**
  （2026-10-07 修订：此前 640 靠左，右侧空出约 120px，控件浮在对话框中部）；`wide` 铺满（2026-10 起没有分区使用：Python 库的表格改成了条目行）。
  换页时新的一列淡入一次（只有进场，减弱动效时不播）。不给每一页自己随意布局。
- **分组是 `ui/FormSection` + `ui/FieldGroup`**（2026-10-07 修订；此前的 `SettingSection` 已删）：分区标题 13 / 600 +
  可选一句说明，下面一个或几个 12 圆角、ink 3% 底的字段组，行内边距 12 / 16、行间一条左右各内缩 16 的 hairline。
  组里的说明条是 `ui/Notice`（`GroupNotice`，作为组内最后一行；`InlineWarning` 设置页不再用）。原地展开的低频内容是组里的
  一行（`DiagnosticDisclosure variant="row"`：13px 名字 + 行尾当前值 + ›）。**不是卡片**——组底只是分组，不画边框、不投影。
- **SettingRow**：`标题 [?] / 说明 / 现状 ‖ 控件` 的两列网格——标题列弹性，**控件列定宽
  `SETTING_CONTROL_WIDTH` = 240**，开关 / 下拉 / 按钮 / 数字框在列内**贴右缘对齐**（2026-09-15 打磨批次 A，
  用户拍板：此前左起对齐在页面中间、右侧空一大片；Codex / ChatGPT / macOS 的设置行都是控件贴内容区右缘）。
  标题 **13 / ink**，说明 type-caption（12 / ink-3），现状 **12 / ink-2 / 等宽数字**（2026-10-07 修订）；**现状槽只放文字**——
  路径展开、目录编辑器、预览这类要宽度的东西走 `below`（跨两列的 fill 行），不塞进现状里把整行撑跳。`density="normal"` 最小 48px
  （默认）、`compact` 最小 32px（密集字段清单，不放说明）；`control="fill"` 时控件整行宽、落到
  标题下一行（路径输入框那种）。样式 / 规范页的只读摘要行（`SettingValueRow`，一份，2026-10-07 起两页不再各写一份）共用同一份网格，
  「摘要 ↔ 输入框」切换时整列不跳（`settingsDisclosure.test` 量它）。

## 十三、设置页（Session 6 定下的形态）

十一个分区连续切换时应读作「内容不同，同一个产品」。规矩落在 primitive 上，页面只做取舍。

- **控件对齐标题行**：`SettingRow` 的标题行是一个 28px 的盒（与控件同高），行本身 `items-start`。
  有说明 / 现状 / 示意图时开关仍与标题并排，不漂到整行中线。示意图走 `illustration` 槽
  （说明下方、无底无框），只给「空间关系用图讲比文字快」的那几处——关联对象那一张。
- **值在标题列，动作在控件列**：一行既有现状（目录名、脚本数）又有动作时，现状是 `status`（只放文字），
  控件列只放那颗 secondary 按钮（+ 行尾 ⋯：恢复默认 / 显示完整路径 / 复制）；完整路径与目录编辑器展开在这一行的
  `below`（跨两列的 fill 行，2026-10-07 修订）。
- **副作用一句话不套框**：开关管什么（「写回会覆盖原始文件，先备份」）是常驻的 `description`；
  组里的 `Notice` 只给关掉 / 错误 / 缺件那一档（warn / danger，锚点派生的底与字；2026-10-07 修订：此前是 `InlineWarning`）。
- **小问号是 20px 的 IconButton**（透明底、hover 浮 surface-hover、6px 圆角）；键位提示用
  `ui/Kbd`（`sm` 16px 内联小片、无边框；`md` 22px 键帽只给快捷键速查表），不再长得像一颗按钮。
- **单选用 `ui/Radio`**（14px 圆、与 Checkbox 同一套状态；编码 Agent 详情的模型服务），不用
  原生 `accent-*` 单选；选项行的选中态是 `selected` 轻 tint。
- **状态区不是卡片**：包管理的查找结果 / 作业进度是安装组里紧跟安装框的一行（2026-10-07 修订：此前是 surface-2 底的一块），
  不带边框。
- **每页一个页头**（2026-10-07 修订，设计审计 §9.1，推翻 Session 6 的「导航项即其名」）：`type-heading` 17 / 600 的页名 +
  一句 type-caption 说明（短于一行，说这一页管什么），由外壳画；钻入页（改图助手 › Codex）把页头换成面包屑，分区名那一截是
  返回（`useSettingsCrumb`）。此前没有页头，钻入页与长页滚动后失去上下文。分区标题是 `FormSection` 的 13 / 600；页面自己
  不带外层 gap（`display: contents` 让分区直接成为外壳内容容器的子项，分区间距全仓统一 24px）。
- **样式 / 规范是「一行库 + 编辑器」**（2026-09-15 打磨批次 B，L3 / L4；2026-10-07 修订）：库是一行 `SettingRow`——
  **固定一个约 260px 的 `Select`**（此前一份 / 二到四份 / 五份以上各一种控件，宽度跟着跳），新建 / 复制 / 导入 / 导出 / 恢复 / 删除收进行尾的 ⋯ 菜单；
  规范页最上面是「正在使用」组：在用的那一份（名字 + 来源）、四个关键数的**四栏统计条**（17 / 600 等宽数字 + type-caption 名字）、
  「跟随更新」（项目绑定的属性，从页尾搬来）、本项目实际检查的规则（折叠行）；样式页的示例图坐在 plain `Card` 里；字段清单按组
  `FormSection` + `FieldGroup`；可编辑那份有一条**吸底保存条**（「放弃修改」secondary + 「保存」primary，都是 32px；没改过时停用；
  保存失败的原因就在条上），导航蓝点 + 切页 / 关设置的放弃确认照旧；
  此前左边一列 176px 只有两行、右边才是编辑器。样式页先看示例图（360px），规范页顶部先看四个关键数
  （最小字号 / 单栏宽 / 双栏宽 / 最低分辨率，15px 500 + type-meta 标签），两页在第一眼上就分开。
  身份行 = 名字（type-title）+ 徽标 + **这一份唯一的主动作**贴右（2026-09-15 全面打磨 D03 / D04）：样式页是「应用到当前图…」，
  可编辑时是「保存」（恢复 / 删除收进库行的 ⋯）；规范页「本项目在用」按 `resolveDocumentSpec` 的实际在用判定（没显式绑定时
  走内置默认也算在用），回退态只给 ghost「固定为本项目规范」；没用的只读规范给「本项目用这套规范」secondary；
  「复制一份再修改」是 ghost。字段清单是 compact 行，值贴右缘，数字框的单位在框内。
- **导出**是「默认导出」一组三行（2026-10-07 修订：此前三个分区各一行）：格式一行 `layout="balanced"`、复选框标签 12px；
  分辨率只在选了位图格式时可用，停用时原因就在行内现状里。
- **管理页**（改图助手 / Python 库 / 诊断 / 关于与更新）保持各自的信息架构，只把字级、按钮、折叠区、间距收到同一套
  （2026-10-07 修订）：
  - **改图助手**：默认助手是组首**一个 `Select`**（推翻 2026-09-14 D1 的行首 Radio：一行里单选 + 开关 + 整行 + chevron 四种操作）；
    每行只剩一个开关 + ›；状态一律带字的 `StatusPill`（「可用」也有字）；「重新检测」在组标题右侧，失败原因是组里第一行的 Notice；
    「Tavotto for Codex」一行是「安装」+ ⋯（重新诊断 · 使用指南），逐步结论不带框、全部通过时折成一行。详情页：面包屑页头、
    分组 `FieldGroup`、模型服务每条一行 + ⋯（编辑 · 删除，删除是危险项且先确认）、高级设置三条原地展开的行。
  - **Python 库**：环境状态是 `StatusPill`，「重建环境…」在 ⋯ 里先确认；安装一行「输入框 · 在 PyPI 查找 · 安装（primary，贴右）」，
    作业是紧跟它的一行（`ProgressBar`）；用户包是 `FieldGroup` 里的**条目行**（2026-10 设计审计第二轮：一包一个 `SettingRow`——标题列 = 等宽包名 + 版本胶囊 +
    只在不正常时出现的状态胶囊〔缺失 danger / 版本已变化 warn，带点〕，说明 = 来源 · 规范 · 安装时间；控件列一颗 ghost「升级」+ ⋯〔卸载是危险项〕），不再是四列表；
    内置包与技术细节是「背景信息」组里的两条折叠行。
  - **帮助与诊断**：健康 → 报告 → 开发者；结论是一枚 `StatusPill`（不是行标签），结论那一行取数前后同高；会随结果长高的
    （异常项逐条、各项检查结果、恢复入口）在开发者之后的「检查结果」组里——异步结果不挪动正在按的入口（#797）。
    导出诊断包的结果是那一行的现状，诊断摘要的预览是那一行的 fill 行。
  - **关于与更新**：产品信息在页首；「有新版本」是组里一条 accent（info）Notice + 32px 主按钮，发行说明折叠；自动检查那一行
    桌面 / 浏览器同形（桌面版开着、停用、原因在行内）；遥测那一行的现状**只说开关说不出的**（尚未选择 / 待重新确认）。
  `CopyButton` 建在 `Button` 上（ghost 小钮，主动作位传 secondary）。

## 十四、「Remove the Demo Feeling」终审（2026-09-11 最终 Session）

按十四条清单真的走了一遍主要 UI（工作台 / 图内元素 / 问题面板 + 自动修复 / 十一个设置页 /
导出 / 图内编辑 / 助手 / 1024 与 900 宽），抓到并修掉的都是「同一件事第二种写法」：

- **单位漂在框外**是「控件漂在空白里」的最小形态：NumberField 的框外 `suffix` 23 处全部迁到
  框内 `unit`，字段删掉；`[&_input]:w-10` 那类给框外形态打的补丁一并拿掉，定宽 + `fill`。
- **下拉记号只有 chevron-down**：对象类型徽标（`ObjectKindSwitch`）原来收起时是「<」。
- **高度只有 28 与 24 两档**：24px 只给就近入口、筛选小片、缩略图角标；控件、行、图标钮一律 28。
  图例条目 / 顺序列表的 20px 钮、样式对话框自己的 20 / 24px 密度、图例位置的 24px 边框片、
  项目选择器的目录片、恢复提示与文档横幅里 `h-6!` 硬拼的按钮，全部回到 primitive 的默认档。
- **空状态不许折成一根细柱**：画布起步提示的绝对定位盒子只看 `left` 右侧剩下的空间，纸面
  中心靠近视口右缘时折成十几个字一行；盒子按内容定宽（`w-max`）。
- **两条 toast 不叠**：操作提示（HintToast）坐在状态 toast 那一行的上方。
- **字重只有 400 / 500**：`font-semibold` 清零（品牌字、项目选择器标题、面板能力说明、/try）。
- **图标级小 svg 的描边按渲染尺寸对齐图标集（24 网格描边 2）**：12px≈1.0、14px≈1.17、16px≈1.33、20px≈1.67
  （边框示意、网格开关、刻度朝向、线型样张）；讲空间关系的示意图（关联对象、误差棒、
  视角）保留自己的重量，它们是图不是图标。
- 任务历史：标题行与左右抽屉同高 36px，搜索框是 `SearchInput`，起手式小片是 secondary 按钮。

**故意没动**：助手面板还没发过任务时滚动区留白（审计 T37 的决定，有用例钉着「正中不摆空状态」）；
`OptionGrid` 的 32px 格子（预览图形要这个高度）；9px 计数角标；
（**左轨 32px 图标钮已于 2026-09-15 全面打磨拍板改成 28**，与其它图标钮同一档；轨宽仍 44）；
播放态 / 进度条的 `rounded-full`。「`Segmented` 与 `Tabs` 两套下划线页签并存」在这里留给下一轮，
2026-09-13 审计 P1 收掉：`Segmented` 改成真正的分段选择器（取值），下划线只剩 `Tabs`（视图）。

## 十五、2026-09-13 界面成熟度审计 P1（系统规则）

66 张截图的界面成熟度审计（基于 main fffcfe8a）按 P0 → P1 → P2 实施；P0（信任）在 PR #337。P1 第一批是**系统规则**，验收对象是六张基准页
B02 / B09 / B25 / B31 / B45 / B52「像同一套产品」：

- **控件语法**：页签切视图、分段选择器选取值（第五节）。
- **右栏无选中给画布**（B02 / B57）：钉住的右栏在选择清空时切到「画布」页，不留一整栏
  「没有选中对象」；选中一出现切回「属性」（`uiStore.autoHideProperties`）。
- **对象属性页的固定顺序**（B09）：头部（身份 + 紧凑的「编辑图内元素」入口，不再有
  「图内元素」小标题）→ 位置与尺寸 → 图片适配 → 排列（对齐到画布 + 层级）→ 更多 → 源文件与
  高级。单选的「排列」对面板、文字、标注是同一张组（此前三种对象三种排法）。
- **图内编辑态只有一个退出入口**（B45）：上下文栏的「返回画布 Esc」；右栏头部的第二颗 ×
  删掉，右栏上只剩面板关闭那一颗 ×。
- **子图页几何优先**（B52 / B53）：几何（子图尺寸 / 居中）→ 范围与变换 → 刻度与网格 → 边框。
  网格开关留在示意图旁（示意图实时预览它），没有按审计字面搬去「边框与网格」。
- **论文样式对话框**（B25，2026-09-15 全面打磨 D23 改成一栏）：库收成右列顶部一行（与设置 › 样式页同形：一份写名字 /
  ≤4 份分段 / 更多 Select，⋯ 收新建 / 删除），编辑器铺满 920；字段按 文字 / 曲线与系列 / 坐标轴 /
  图例 / 标注与页面 分组（`lib/stylePresets.groupedEntries`），名称 / 字段 / 应用范围同一副 `FormRow`，值一列 224px；应用范围与影响
  在右栏底部自成一段（范围是分段选择器，影响先说总账、明细折叠）；每行 × 的可达名点名
  「从样式中移除「角色 · 属性」」。
- **设置行「值在标题列」**（B31）：自动保存那句现状走 `status`，控件列只放能操作的东西。

**故意没按审计字面做**：设置页不加页标题（第十三节：导航项已经是它的名字）；UI 字阶不改
13/20（第六节：12 是正文档，改字阶是另一个决定）；字段高度不改 32（第三节：控件一律 28）。


## 十六、2026-09-13 界面成熟度审计 P1（核心流迁移）

第二批的验收对象是审计 §8 那句「同一控件在多个页面拥有相同结构和状态；数据和命令语义
不变」。四个区域各做了什么、哪些故意没按字面做：

- **左栏**（B04 / B05 / B06 / B07 / B44 / B55）：左轨「结构」改名**图层**（对象层级的
  名字；图内那棵树仍叫「图内元素」）。`{ }` 这个「可参数化」记号退场，换成**可编辑的图**
  图标（`ui/semanticIcons.EditableFigureIcon`，图框 + 定位符），左轨 / 图层行角标 / 素材卡
  角标 / 素材筛选 / 元素树空态从同一处取；「可参数化」这个实现词不再出现在界面文案里。
  元素树空态分两句话：画布上一张可编辑的图都没有 → 送去素材；有但没选中 → 一键选中。树默认
  展开到语义聚类的成员为止，刻度组 / 柱形系列 / 图例自带的下一层收起；刻度文字行只显示值。
  素材库的「脚本」是可收起的第二层（默认展开，搜索时强制展开）。问题面板两个范围页签各带
  计数；「无法核验」的组自成一段，带「无法自动检查」小标题，排在需要处理的组之后。
- **图内编辑**（B43 / B48 / B50 / B51 / B54）：没选元素时上下文栏面包屑写「整张图」，与右栏
  头部同一个词；在树里点「整张图」与什么都没选是同一副头部。身份头的面包屑多出**容器**一级
  （图例项 → 图例、刻度文字 → X 轴刻度、柱 → 柱形系列；判据 `roles/hierarchy.containerGid`，
  与元素树建树同一份 `parentGid`）。标题只显示可读文本：`displayLabel` 把 mathtext
  （`$\mathrm{min^{-1}}$`）换成 `min⁻¹`，认不出的命令原样保留；源码只在「名称 / 内容」框里。
  曲线首屏分「线条」「数据点」两组（`RoleProfile.primaryGroups`：小标题只钉在每组第一个
  在场的字段前；第二组不叫「标记」，它的第一个字段就叫标记）。刻度文字页给「编辑整个 X 轴刻度…」
  入口；图例项页的「所属图例」并进面包屑，「查看源对象」收成绑定行行尾的图标钮。整张图的图标从
  井字换成外框含内容区（`Fullscreen`）；图幅 W / H 的单位进框内。
- **设置**（B32 / B33 / B35 / B37 / B39 / B41 / B42）：关联对象那一行改成结果式的「移动子图时，
  同步移动标题和图例」。项目页分「项目 / 位置 / 写回源图」三段，写回段一句说清会覆盖什么、备份
  去哪（行上不再重复一句副作用）。规范页顶部先写「当前项目使用」再写是哪一套。编码 Agent 的
  默认钮字面分开：「当前默认」/「设为默认」。包管理页首是「环境」段（标准 `SettingRow`：现状在
  标题列、「重建环境…」在控件列、说明就在旁边），重建先确认；环境没创建时不再有一句指着不存在
  的按钮的话。遥测被 `TAVOTTO_NO_TELEMETRY=1` 关掉时现状写「已由本机配置关闭」，变量名降到
  type-meta，不再是警示横幅。更新页的结论句去掉重复的时刻，事实边界保留。
- **已经成立、这一批只核对了**：B47 浮动栏避让（`context-bar/position.ts` 上方 → 下方 → 区域
  外，且不盖别的文字）、B56 返回排版的视口 / 选择还原（`returnToLayout` 的 parked view）、
  B40 诊断页的摘要 + 异常项首屏 + 正常项折叠、B32 标签点击即切换（`SettingRow` 的 `<label>`）。

**故意没按审计字面做**：B33 路径行不改成「使用默认位置 + 更改…」（第十三节的 `control="fill"`
+「实际位置 › 末级目录」是两天前的决定，审计截图看到的正是它）；B34 / B58 窄窗口把库改成顶部
选择器留给 P2；B54 不把「整张图」改名「原始图」（树根、面包屑、右栏三处同一个词，改名只会多
出第二个词）；B39 页名不改「Python 环境与依赖」（导航项叫「包管理」，页首的「环境」段已经把
状态说在前面）；B32 开关尺寸、B36 导出默认设置（P2）、B44 的 28–30 行高（第三节：一律 28）。

## 十七、2026-09-14 apple-design 二审（R2）

报告 `APPLE_DESIGN_AUDIT_2026-09-14_R2.md`（25 条，四个批次之上）。原语级的规矩已并进上面各节
（第五节 TextArea / ColorField / 就地确认 / Tabs / Segmented / Toggle；第六节 `formatSize`；第七节
滑动指示物、折叠展开、过渡默认档）。页面级定下的形态：

- **通知只有一条轨**（D1）：底部居中、最多三条叠着（新的靠底边；原两条，2026-10-16 UI 2.0 放宽），状态 / 操作提示 / 「已为编辑加入本文档」
  三种来源同一种盒子（`NotificationRail`）。加入说明带「移除」动作（只在撤销栈还停在加入那一刻才给；
  名字不叫「撤销」——顶栏已有一颗，同名两颗读屏与 e2e 都分不清），不再常驻在上下文栏第二行；
  HUD 留在左下（读数不是消息）。aria-live 契约不变：`data-status-live`、错误 assertive、提示区无 role。
  会自己走的那两种（状态 4.5 s、提示 9 s）在指针停在上面、焦点在它的按钮上、页面不可见时不走表；同一条
  换文字原位换（第二十三节）。
- **问题面板**（D3）：说明允许两行（`line-clamp-2`），对象名中间省略保留尾部（`ui/TruncateMiddle`）；
  title 不是读错误原因的唯一途径。
- **改图助手空态**（D2，部分收回 2026-09-13 审计 T37）：「助手会做什么」那一句是滚动区正中的空态
  （`EmptyState`），起手式仍贴着输入框；会话一来空态让位。
- **设置页只放能操作的东西**（D4）：「自动保存」那行没有开关、只是现状（顶栏已在说「已保存」），删。
- 二审 D5「画布上的{{list}}不会带进导出」**撤回**：那句只在画布上有被忽略的变换时出现，是状态不是解释。
- **拍板后的一批**（B1 乙 / B2 甲 / C2 乙 + A5 / A6 / A7 / C3 / E6）：数值读数系统字体 + 等宽数字
  （`type-number`，第六节）；`type-section` 中英都不再大写 + 字距；问题面板标题不带计数；数字框的
  单位列至少 2ch（同列等宽）；刻度页「显示」排在「文字」段首、关着时下面的行 `opacity-40`；
  「添加背景 / 边框」关着时是行内值「无」+ ghost 入口，不再整行 secondary；组内「更多」是无 chevron
  的文字链接（chevron 行只表示分区）；数字框提交被钳位时边框闪一次 `warn`（slow 档）。

## 十八、2026-09-15 改图助手对话区的质感

调研了成熟的内嵌 AI 产品（ChatGPT / Claude / Cursor / Apple Intelligence / Linear 的动效纪律）之后定下的
形态。共同点只有三条：**新到的字浮现一次、旧的字纹丝不动**；**「进行中」只有一个信号，且完成即停**；
**发送与中止是同一个位置**。具体到 Tavotto（全部在 `components/ai/AiPanel.tsx` / `Markdown.tsx` /
`lib/streamMarkdown.ts`，token 在第七节）：

- **流式正文照样按 markdown 渲染**（不等终稿），每个新到的词包一层一次性淡入（`--animate-stream-in`，
  只动 opacity——正在读的字一位移就是抖）。机制是「每个词一个 span、React 按序号复用旧节点」，
  中文靠 `Intl.Segmenter` 切词。终稿到达去掉 span，视觉零变化。此前流式阶段走第三方 `generative-loaders`
  的「涂黑显影」、终稿才换排版——两段观感不同，切换那一下会跳；那个依赖整个删掉。
- **状态行是唯一的「还活着」信号**：进行中一道 ink 的亮带扫过 ink-3 的文字（`text-shimmer`，1.35s 扫 +
  0.45s 停），完成即停。不另摆 loader / 骨架——三样东西同时在动是在互相抢注意力。灰阶不上色：
  Apple Intelligence 的多色描边是它的品牌语法，不是我们的。reduced-motion 下退回一行静止的 ink-3 文字。
- **发送 ↔ 中止同一颗按钮、同一个位置**：正在跑时输入框旁那颗主按钮就是「中止」（图标在同一格里
  缩小淡出 / 放大浮现，`--ease-spring` 收尾），会话行上不再复制一颗。
- **贴底跟随只在看着底部时才跟**：往上翻着看旧回答时新 delta 不拽视口，滚动区底部浮出一颗「回到底部」
  （`shadow-pop` 圆钮，只在「新内容还在来」时出现），到底了自己消失。此前每个 delta 都把视口拽回底部。
- **新的一轮对话 / diff 卡落位**用 `--animate-settle-in`（淡入 + 4px 上浮 + 0.985 缩放，弹簧收尾）；
  **过程步骤的展开与起手式的收起**用第七节的 `Reveal`（跟着内容长高 / 合上），不再原地出现或消失让
  输入框跳一下；输入框高度交给 `fitTextAreaHeight`（第五节的规矩，调用点不自己算）。
- 没做的：逐字光标（ChatGPT 的圆点常被当作「卡住了」）、消息气泡从输入框飞到对话区（侧栏是顶部对齐的，
  第一条会飞过整个面板高度）、思考过程逐行浮现（过程默认折叠，展开时一次到位）。

### 2026-10-07 重做：从「一张卡」到「一段对话」（用户拍板，审计 §6.1–§6.7，对照 OpenBitFun FlowChat）

全部在 `components/ai/`（`AiPanel` 外壳与输入框、`Transcript` 转录、`Markdown` + `CodeBlock`、`DiffView`、`TaskHistory`、`CopyAction`）。
与上文冲突处以这一小节为准。

- **角色分离**：用户消息是右对齐、自适应宽度的气泡（最宽 85%、lg 12 圆角、surface-hover 底、`type-reading`），超过 3 行折叠
  （换行数或真布局的溢出，二者其一），「展开 / 收起」在气泡里；目标 · 时刻与「复制 / 重新发送」只在 hover / 键盘进入时浮出
  （占位常驻，不跳）。「重新发送」按那一轮的原话、当前的作用范围再发一次，不动输入框里的草稿；与发送钮同一条可发判据。
- **助手回答不装卡**：`Markdown` 直接坐在面板上，正文 `type-reading`（13 / 1.6、**ink**）。h1 15 / h2 14 / h3 13，一律 600 + 上方 12；
  块间 8，第一块无上边距、最后一块无下边距。行内代码 `box-decoration-clone`（换行时两段都有圆角）。表格无外框、12 圆角包住、表头 surface-2、
  行间 hairline、行 hover。**链接例外**：回答里的链接是 accent + 1px 下划线（offset 2）——第二十五节「链接不再是蓝字」管的是界面导航，
  回答里的链接是要点开的出处，这是那条规矩唯一的例外。
- **节奏由列表容器管**：转录容器定义 `--turn-gap` 16 / `--item-gap` 8，轮与块都不带外边距。
- **过程是环境级**：连续的思考 / 动作折成**一行**「已思考 6s · 4 步」（ink-3、13）；14px 图标列 hover 时换成 chevron（不 hover 不显示展开提示）；
  进行中这一行是最新一步的原位替换（`text-shimmer`）。展开（`Reveal`）后每步一行：图标 · 动词 · 等宽参数片（surface-hover 底）· 右侧耗时
  （`type-meta` tabular）；动作行可再展开，surface-2 的 md 圆角面板里是完整参数。耗时 = 相邻两条的到达时刻之差（`AiEntry.at`、
  `AiSession.finishedAt`），缺了就不说，绝不编。失败的那一轮，最后一组过程自动展开。
- **改了脚本是显著级**：`DiffView` 是唯一有边框的块——1px border、lg 12；40px 文件头「图标 · **已修改**（13 / 600）· 文件名（等宽、中段省略）·
  右侧 +N −N · 竖线 · ✓」；回滚 / 复制补丁 / 放大在 hover 或键盘进入时**替换**计数的位置（始终可 Tab 到）；文件头可收起行。
  行 22px、整行 `-surface` 淡底、左侧 4px 粘性变更条（新增实色、删除 1px 条纹——不靠颜色也能分）、粘性 tabular 行号（删除行用旧行号，
  其余用新行号）、hunk 之间「⋯ 未改动 N 行」（hunk 之间的内容不在 diff 里，只说行数，不可展开）、相邻删 / 增按顺序配对做**词级**高亮（`-border` 那一档）。
  游离的「回滚」钮删了。
- **代码块**：无边框、lg 12、surface-2 底；28px 工具带（group 底）= 语言名（meta）+ 复制（✓ 停 1.2s）；Python 一族与没写语言的块按
  `--color-syntax-*` 上色（复用 `playground/pythonHighlight`，`ai/codeHighlight` 在它之上细分 function / builtin / type）；行 hover 浮 surface-hover。
  语法色是一组 token（keyword / function / string / number / comment / type / builtin，每个在 surface-2 与白上 ≥4.5:1），/try 的 Code Sheet 用同一组。
- **输入框两态**：空着时是 42px 单行胶囊 [内容 | 发送]；一有内容（或正在跑）就是 panel 16 圆角的两行 [内容 / 工具行 · 发送]，最小 96；同一个
  textarea 换格子（`data-layout`），焦点不丢。输入 13px、插入点 accent；**聚焦只把边框加深到 border-strong，不用 accent 边**（只变色、无环）。
  玻璃照旧（第二十二节）。工具行里「执行器 · 模型」与「推理 强度」是两颗可见的 24px 胶囊，点开是原来那份详情弹层（详情仍是唯一能改的地方）。
- **上下文带**：输入框**上方**一条玻璃带（lg 圆角上沿，下沿压在输入框后 10px），里面一枚「● 目标 · 作用范围」chip（accent 圆点——AI 的那一点蓝），
  点开是作用范围与执行器的详情弹层。作用范围只在这里说一次（打磨 L6 的判据改成数这枚 chip）。
- **发送 / 中止**：26px 黑圆；↑ 与 9px 圆角方块（图标集的 Square 填实）在同一格**交叉淡化，不缩放**（`scale-50` 删了）；进行中（含请求在飞）圆里多一圈 1px 弧线
  绕着转——它是「此刻点下去是停」这个状态的一部分，**不算**第二个「还活着」信号（那仍只有状态行），完成即消失。
- **起手式**：前置小图标、`bg-surface` + 1px border 内描边、hover 填充；一行、溢出向右渐隐、横向滚。**空态时**它们以「示例提示」的形态出现在正中
  （EmptyState v2 + `chipsFor` 的前三条，点一下填进输入框），输入框上方那条只在已有对话、输入框空着、没在跑时出现——同一组字不在一屏摆两遍。
- **回到底部**：34px 毛玻璃圆（glass + 背景模糊 + shadow-pop）。
- **任务历史是弹层**：面板顶部那颗钮下拉一块 320px 的 popover（最近 20 条 + 搜索 + 状态筛选 + 翻页），不再盖住整个面板；每条是 md 圆角行
  （hover 浮底），状态用 `StatusPill`。
- **错误**：发送失败与会话失败都是 danger `Notice`（一行中性提示：「没有发出去 · 原因」+「重试」，技术细节在「详情」里；2026-10-16 起不再有红底红框红字）。
- **没选中对象时的目标（2026-10 UI 审计 C5）**：判据仍只在 `AiPanel` 的 `useTargetPanel`——图内编辑中的 / 单选的可编辑图优先；
  什么都没选（也不在图内编辑）且画布上恰好一张可编辑的图时它就是目标（只定助手的目标，不动画布选区），上下文带 chip 与占位文字照常。
  多张时空态列出可编辑图的名字（`data-ai-pick-panel`），点一下选中那张。
- 没做的（路线图里另立）：`@` 提及图元素 / 附件、Custom Highlight API 的 paint-only 流式淡入、轮次轨、回到底部的未读数、发送时气泡的 WAAPI
  形变（一轮落位已有 settle-in）。

## 十九、2026-09-15 打磨批次 A：token 与原语（用户拍板）

调研 OpenAI `@openai/apps-sdk-ui`（ChatGPT 组件库，25 档灰 / 18 档 alpha / 9 档控件全部一手）与
claude.com 产品壳、anthropic.com 的 CSS token 之后（全文 `docs/ux/POLISH_2026-09-15.md`），两家的精致
来自五个可填进 token 的数：分层靠 ink 的 4%～16% 半透明叠加而不是实色线；浮层是 1px 环 + 一层大模糊；
UI 正文 14 / 控件字最小 12、台阶 2px；强调至少高一档且配深色；selected 是 hover 的三倍、分段控件是白色
浮起的 thumb。本批次把这五个数落进 `index.css` 与五个原语，页面零改动即受益：

| 项 | 改前 | 改后 |
| --- | --- | --- |
| T1 可编辑框的边 | `#8a8a82` 3.48:1 | ink 16%，hover 25%，聚焦 accent 环 |
| T2 字阶 | title 14 | title 15（新 `--text-xl`）；控件字 12 已在 S8 后就位 |
| T3 浮层 | 圆角 8 / 12 + 实色 border + `0 6px 20px 9%` | 圆角 10 / 14；`shadow-pop` = ring 8% + `0 2px 6px 6%`（接触阴影，2026-10-15）+ `0 8px 24px 8%`，`shadow-dialog` 更深一档；不画 border |
| T4 交互面 | hover 4.5% / active 8% / selected `#ebebe6` | 4% / 8% / 12%（2026-10-15 G10 起；此前 5 / 8 / 10），三档都是 ink 叠加，selected = 3 × hover |
| T5 底色 | `#f2f2ef`（白面板 1.12:1） | `#f7f6f3`（1.06:1） |
| T6 分段选择器 | 白底外框、选中灰 tint | 灰容器、白 thumb + `shadow-thumb`、600 |
| T7 Tooltip | 白底 + border + 投影 | ink 底白字，无边无影 |
| T8 字重 | 只有 400 / 500 | 页签 / 分段选中态 600，其余不变 |
| L2 设置行 | 控件在 240 列内左起 | 控件贴列右缘 |

有意保留的「不达标」：可编辑框静态边 ≈1.4:1、selected 在纸底上 ≈1.2:1——都是两家的做法，3:1 由聚焦环、
选中态由字重 / 对勾再说一遍。`tokenContrast.test` 把半透明面合成到每个底上量，主语是合成后的颜色。

### 批次 B～G 落下的版式规矩（2026-09-15，各自一个 PR）

- **一个表单一种行语法**（L1）：标签列在左、控件在右，行高 28；没有标签的行第一列留空，与控件同一条
  竖线。导出对话框、设置 · 项目页、检查器 · 画布对象页都收成这一种。
- **每个语境只有一颗 primary**（L3）：顶栏右侧只剩「导出」是填色钮；缩放是一颗文本钮
  「114% ⌄」（放大 / 缩小 / 预设 / 适应画布都在它的菜单里，快捷键不变），住在画布标签行最右，
  不再是四格边框组；适应画布的图标钮并进了画布底部的浮动工具条，写回进了「⋯」第一项
  （2026-09-30 重设计 A1 / C11）。正在使用的规范不摆主动作。
- **一条行上面最多三层头**（L4）：页 → 筛选 → 组 → 行。问题面板不再在页签下面挂图名（写进页签的
  `title`），「无法核验」小标题只在两段同时在场时出现，组头一行：标题在左、「N 个对象 · 等级」在右。
- **同类分组同一种计数格式**：名字 + meta 数字，不用「名字（N）」。脚本区的「工具与配置脚本」与
  「已关联 N 张图」同形。
- **常驻说明删掉**：脚本区的安全导入说明（带「知道了」的 Notice）整段删除；素材区的接入状态条
  （`AssetCapabilityNotice`）保留——它只在有状态要说时出现，且是键盘用户到达「查看接入状态」的
  唯一真按钮，不是常驻说明。
- **项目 / 文档是面包屑**：顶栏左侧「项目 / 文档」之间是一个斜杠，不是竖线分隔的两个 chip。

## 二十、2026-09-15 全面打磨（原语 → 页面）

用户第二个要求：「学一下 codex 和 claude 的各类组件的精致感从何而来……细到选择栏，大到页面，全面打磨」。做法：
66 张基线截图 → 两份调研（`polish-research-2.md` 逐组件量化 OpenAI apps-sdk-ui 与 Claude 壳；`polish-research-pages.md`
页面级，Codex 壳 CSS 从 ChatGPT.app 解出）→ 五份审计（原语 / 左栏 / 检查器 / 画布与顶栏 / 对话框与设置，约 190 条，每条带
文件:行与量到的数）→ 六条 stacked 分支（原语 → 左栏 → 检查器 → 画布与顶栏 → 对话框与设置）。对比稿：artifact「Tavotto 全面打磨对比」。

### 原语层落下的规矩
- **同一高度只有一种字号**：28px 的按钮（sm / md 只差内边距）、菜单项、页签、Select 项、命令面板行都是 12。11 只留给标签 / caption / meta。
- **菜单分组标题是小一号的半粗字**（11/500/ink-2；原 12/400/ink-3 已修订，见本行末），不再是 type-section；`MenuLabel` 与 `MenuHeading` 同一样式。**2026-10-31 修订（UI 审计 D2）**：组标题改 11 / 500 / ink-2——禁用项是 ink 40% 的灰，与 ink-3 的 12/400 组头撞成同一种浅灰，读起来像两行都不能点；改小一号、半粗、深一档后与禁用项分开。
- **触发钮有打开态**：ghost / secondary 作为 Menu / Popover 触发器时 `data-[state=open]` 底色常驻（surface-active）。
- **20px 行内小钮是 28 之外唯一的一档**（`Button size="icon-xs"` / `IconButton iconSize="xs"`）：标题行里的 ?、搜索框清除、通知 ×。
- **Checkbox / Radio 16、Toggle 32×18 胶囊钮 + shadow-switch-knob**；hover 只能加深。
- **快捷键与 Kbd 是系统字体 + tabular-nums**；等宽字体只留代码 / 路径 / 脚本名 / 取值代号。
- **Dialog 内边距 20、遮罩 ink 30% 不模糊、关闭钮 12 / 12**。
- **分区头上宽下紧**（上 16 下 4）；分区级折叠头（Disclosure）是 type-section 那一档。
- **`duration-fast / base / slow / exit` 是真工具类**（`@utility duration-*`）——此前 Tailwind 4 没有这个命名空间，四档都在跑默认值。
- **Notice 原语删除**：说明条没有独立原语，警告用 `InlineWarning`，状态一句话是 surface-2 底的一条。
- **新槽位**：`Popover width="trigger"`（弹层宽跟触发器）、`MenuRadioItem shortcut`、`MenuButton`（非 Radix 的菜单项形状按钮）、
  `useBoldWidthLock`（加粗量宽钩子）、`SettingSection action`（标题行右侧的动作）、`SettingRow` / `DiagnosticItem` / `DiagnosticDisclosure`
  透传 `data-*`、`FormRow`（`components/FormRow.tsx`，三个对话框共用，`asLabel`）、`Reveal` 的列钉成 `minmax(0,1fr)`。
- **Dialog 的 `description` 只给非说明性的事实**：标题下复述用途的一句（论文样式、项目接入状态）已删（D28 / D34）。
- **字号例外**：科研预设符号格里的字形样张是文档字形不是界面文字，内联 17px 不受 UI 字阶封顶。

### 页面层落下的规矩
**左栏**
- 面板标题与分区标题同一档（`type-section` 12/500）；行主文字 12、meta 11——主文字与 meta 之间必须有 2px 台阶，不能只靠颜色。
- 计数是 `type-meta` 的数字，不跟着父元素的 500 / 600 走（`type-meta` 已显式 400）。
- 同一件事只说一遍：素材页的「文件夹信息 N」删（N 就是「图 N」）；选中卡上的就近入口只在 hover / 聚焦出现（底部操作条已是同一对动作）；
  版本行「来自画布 X」只在能区分什么时出现；空态说明不复述按钮或标题；卡片 title 只留路径。
- 一件东西一个词：轨叫「素材」、区头叫「图」，搜索 / 空态 / 无匹配 / 可达名都叫「图」。
  2026-09-15 拍板**扩到全站**（第二十一节）：画布对象那个「面板 / panel」在界面文案里一律叫「图 / figure」。
- 同一副骨架：「图」与「脚本」同一个可折叠区头（图默认展开、带计数）；左抽屉与版本抽屉同一副头（36、type-section、DrawerCount、IconButton）；
  两处页签条 36；页脚行一种语法（`border-t px-1.5 py-1` + 28px 控件）；行内改名框走 fieldBox；图标钮一律 IconButton（名字与气泡同一份）。
- 少画线：轨与抽屉之间不画线，轨底部的短线删；就近入口去实边用 shadow-thumb；卡片选中态 = border-strong + 名字 500，不铺底；卡圆角 10。
- 左轨气泡在抽屉打开时不出现（面板头已写着名字）。
- 轨钮 **28**、图层行的锁 / 眼**收进 ⋯**（2026-09-15 拍板，见下）；保留：底部操作条与接入状态条（第十九节）。

**检查器**
- 一个表单一种行语法：标签列宽一个出处（`INSPECTOR_LABEL_W` = 88，`inspector/layout.ts`），所有页的 Row / ArrangeGrid / CanvasPage / TextSection / TransformSection / StrokeSection 都传它。
- 几何前缀一律坐在框里（`prefixInside`）：对象页 X / Y / W / H、整张图页图幅、子图页尺寸同一种写法。
- 数字框只有两档宽：`compact`（4ch + 单位列，所有单列数值）与 `fill`（几何网格）；调用点不再各定一个宽。
- 折叠开关只有两种：分区 = `Disclosure`（type-section 那一档，pb-4 与 Section 同节拍）；组内 = 28px 文字链接 11/500 ink-2 无 chevron。
- 分区节奏一套：Section 头上 16 下 4，GroupHead 复用它。
- 常驻说明删：对象页「写回会覆盖原始 PDF/PNG…」、图例「1 em = 一个图例字号」、次刻度旁的值文字、「修改保存在哪里？」问号入口。
- 说一遍：画布页组头不再复述下面 W / H 的尺寸；改图助手的作用范围只在输入框那颗上说；图例项组头「图例项 N」、默认态不挂徽标。
- 图钉：钉住 = Pin 图标 ink 无底，未钉 = PinOff ink-3；不再有常驻灰块。页签纯文字（助手页签去图标）。
- 样张选择器弹层宽跟触发器（`Popover width="trigger"`）；预览里已印名字的单列样张不再包 Tip（`OptionGrid previewHasLabel`）。
- 原始文件组两页同一份（写回 secondary + 历史 / 同步 ghost 一行）；居中 / 恢复这类命令是标签行 + ghost；子图页边框卡回到 Row 语法。
- 改图助手：输入框走 fieldBox；会话块 surface-2 无边、meta 走 type-meta；回滚 danger ghost；⌘↵ 小片删；目标片是钮形。
- 图例「最佳位置」是这一组的**第十格**、画布页预设卡英文改短名（Single / Double）——两条都是 2026-09-15 拍板，见下。
- 保留：字号内联标签、示意图无标签列、组内「更多」无 chevron、32px 样张格。
  **2026-10-07 修订（设计审计 §9.2 拍板①）**：字号内联标签**取消**——文字组改为四行同一张行网格：
  「字体 [全宽] / 字号 [半列][B I 图标组] / 颜色 [色块 + hex] / 对齐 [Segmented]」。B / I 不再单独一行靠 paddingLeft 对齐，
  与字号同一行坐在后半列；画布文字的下划线跟在 B / I 后面（同一组）。细则见第二十六节末「属性栏与画布栏」。

**顶栏 · 画布 · 浮动栏 · 通知 · 命令面板**
- 顶栏所有带字的钮同一副壳（`Button size="md"`、12、圆角 6）；项目 / 文档面包屑两颗同形；缩放值 `type-number`；chevron 一律 ink-3。
- 顶栏不画底线，整屏只剩画布页签条那一条 hairline；页签条左缘与品牌标同为 12。
- 画布页签走 `tabClass`（选中 600 + ink，36 高）；下划线挂在文字盒上；加粗宽度由 `useBoldWidthLock` 锁住。
- 画布层只有一种彩色线：选框 / 参考线 / 元素框 / 端点 / 手柄 / 安全区 / 落点高亮一律 `--color-sel`；accent 只剩焦点环 / 链接 / AI。
  「正在构建」这类状态角标是 ink 底，不是蓝。
- 标尺刻度 11px 系统字体（等宽只给代码 / 路径）；纸面没有投影。
- 浮动栏一副骨架：36 高、内边距 4、gap 4、12 号；分隔线不自带外边距；线型 / 图例位置的触发器走 `PickerTrigger`；键位用 `Kbd`；
  禁用一律 40%（门禁也抓 `aria-disabled` 那条路）。
- 菜单只有一份实现：缩放弹层是 `Menu` + `MenuRadioGroup`（当前档带勾）；标注工具是 `MenuRadioItem`（带 `shortcut`）；
  `role="dialog"` 的快捷编辑弹层用 `MenuButton`（同一份 ITEM_CLASS）；菜单从触发钮右缘垂下；分隔线只在真分组之间。
  菜单里要放一格输入框（缩放菜单的倍率框）一律包 `MenuField`，不放裸 `div`：它是漫游顺序里的一项（`role="group"` 带名字、焦点转交给框），
  键盘打开先落在框里、↓ / Tab 回到菜单项、Enter 提交后焦点留在框里、Esc 关菜单还焦点给触发器；指针一侧悬停不抢焦点（Codex #833）。
- 通知轨最多三条（原两条，2026-10-16 起）：更高档的来满了先顶掉操作提示（提示稍后重播），「已加入」优先级最高；toast 无实边、只 shadow-pop、12 号 ink、底距 16、一种高度；
  HUD 读数盒 `rounded-md shadow-pop` 无边。两种横幅合成一种（贴边、surface-2、border-b、min-h 32）。
- 命令面板 520 宽、行 32 / 12（2026-10-07 起 32 / 13，见第二十七节·外壳）、选中 `selected` 12%、遮罩与 Dialog 同一串、右上不写「Esc」；快捷键帮助用 `SearchInput`、说明 12、组头 type-section、页脚不重复关闭。
- 引导卡：标题 type-title、关闭钮 20 档、箭头无描边、按钮 md、间距只有 8 / 12。
- 文案：「导出项目包（.tavotto）」去掉括号后缀；「可参数化脚本」改「已关联脚本」。

**对话框与设置**
- 管理页与二级页不再自带小原语：编码 Agent 详情用 `SettingSection`（带 `action` 槽）/ `DiagnosticItem` / `DiagnosticDisclosure`；
  诊断技术详情、依赖修复卡去框，蓝色链接改钮；接口对话框、论文样式、另存为、导出共用一份 `FormRow`（`components/FormRow.tsx`）。
- 主动作落在身份行：样式页「应用到当前图…」在身份行贴右（可编辑时是「保存」primary，恢复 / 删除收进 ⋯）；
  规范页「本项目在用」按 `resolveDocumentSpec` 的实际在用判定，回退态只给 ghost「固定为本项目规范」；
  编码 Agent 页首检测条与诊断页两段都收进分区标题行右侧；安装 secondary、重新诊断 ghost。
- 设置外壳：导航组名 12/400/ink-3、项 12；英文组名 App；分区头下缘 8；说明 / 现状 / 示意图合成一段只收一次负边距。
- 论文样式对话框：库收成右列顶部一行（与设置 › 样式页同形），编辑器铺满；名称 / 字段 / 应用范围同一副 FormRow，分段按内容定宽。
- 常驻说明删：项目页分区说明、导出页「默认格式」说明、更新页复述、接入状态与论文样式标题下的一句、包管理输入框下两行灰字；
  「名字（N）」三处改「名字 + meta 数字」；写回那句降为开着时的 status。
- 少画框：Agent 列表、包管理表格（th 加底色）、科研预设卡、看大图的框、浮卡 / 抽屉的 border 全部去掉；四处手画黄块换 `InlineWarning`。
- 图选择器改成接入状态那种行；另存为路径只写末级目录；缺失素材用 warn 不用 danger；弹窗进度条 ink。

## 二十一、2026-09-15 全面打磨的六条拍板

五条 stacked 分支当时**没动**的六条（都与既有形态或此前的拍板相冲突），用户逐条选了「建议」：

1. **左轨钮 28**（`left/LeftRail.tsx`）：图标仍 16、轨宽仍 44，与顶栏 / 面板头的图标钮同一档；
   计数角标横向多探出 2px，免得压住 16px 的图标（轨两侧各 8px，探出去不被裁）。
   撤销的是第十四节「故意没动」里那一条。
2. **图层行的锁 / 眼与图内元素行同款**（`left/LayerTree.tsx`）：行尾不再常驻两颗 28px 钮；
   已锁 / 已隐藏画 12px 状态图标（ink-3），⋯ 菜单 hover / `focus-within` 才浮出，里面是
   锁定 / 隐藏 / 上移一层 / 下移一层。层级两项作用在**打开菜单的那一行**上（与 Alt+方向键
   同一份 `onReorder`），到顶 / 到底时禁用而不是点了没反应。两棵并列的树至此只有一副行尾。
3. **光标一律箭头**：见第五节。
4. **画布页预设卡英文改短名**：Single / Double（Full page / Square 不变，中文不变）。
   「column」由分区标题 Page size 与缩略图的比例说；四张卡这才真的一行一张。
5. **图例「最佳位置」并进格子**（`inspector/controls/LegendPositionPicker.tsx`）：
   从 `h-7 px-5` 的带勾文字钮改成与九宫格、外侧位同一副 32px 方格（`OptionGrid` 一族：
   未选细边、选中 `bg-selected` 去边 + 字重），仍在同一个 radiogroup 里、键盘漫游当第十格。
   **名字仍是「最佳位置」/「Best fit」**（ADR 0034：`best` 是按数据避让，不是无上下文的
   「自动」）——可达名与气泡取 `optionLabel('loc','best')`，格子里那两个字（自动 / Auto）
   只是方格塞得下的短写；同组那九格连可见文字都没有，全靠这一份 label。
6. **「面板」→「图」全站统一**：只改指画布对象的那个词，中英同扫。
   **不改**的四类（判据写在这里，下次扫的时候别再逐条想一遍）：
   ① 界面区域——问题面板 / 导出面板 / 右侧面板 / 属性面板 / 命令面板 / 侧栏；
   ② matplotlib 的 `pane`（三维背景面）——`prop.pane_color` / `pane_visible`；
   ③ 期刊术语 panel label = 序号标签 (a)(b)(c)（中文侧本来就不叫面板）；
   ④ 命令面板的搜索关键词与插值变量名（`{{panel}}` / `{{panels}}`），不是露出的文案。

## 二十二、2026-09-15 学 Beautiful UI 的层级与颜色表达（用户拍板）

调研了 numbers.sfinterface.com（一个会滚的数字组件）与 beautifului.dev（21 个 AI 界面组件）之后的结论
（报告 artifact「Numbers × Beautiful UI 调研」）：Beautiful UI 没有一个组件能原样贴进来——21 份源码全部
命中 `foundation.test`（361 处像素圆角 / `text-[13px]` / `duration-150` / 五级投影），9 份引用站点没给的
原语；它的质感七成来自纪律（一份清单、四级面、三级墨、一种抬升写法），这部分 Tavotto 已有且对比度更严。
所以**不引用、逐组件学**它的层级与颜色表达。用户拍板四条：叠在 #369 栈顶；真卡加环 + 投影；可编辑框改凹框
（做完看对比后改成「只换底色」、助手输入框改玻璃，都参考 Codex，见下）；主按钮保持近黑。

### token 与原语
- **可编辑框只换底色**（`ui/fieldBox`）：`field #f1f0ec`（对白 1.14:1）、静态无边线、无内阴影；hover
  `#edece8`（ink-3 落在上面 4.54:1——`#ebeae5` 只有 4.46，`tokenContrast.test` 拦下过）；**聚焦 / 打开才是
  不透明 accent 边**，3:1 由它承担。参考的是 Codex 设置页的搜索框（底 +1 级灰、无边），用户原话「普通输入框
  稍微换一个颜色就可以了」。同一天先做过 Beautiful UI 式的「凹面」（这个底 + 1px 内阴影 + 聚焦浮回白底），
  看过 69 张走查对比后取消了内阴影与浮白那两层。「有框 = 能改」不变，「框」从一圈 16% 的线变成一块底。
  取色块不是输入框，仍是 hairline；助手输入框占位符 faint → ink-3。第十九节 T1 由此作废。
- **改图助手输入框是浮在对话流上的玻璃**（`AiPanel`，参考 Codex 的 `_ComposerLayoutBody`）：`--color-glass`
  = field 90% 不透明 + `backdrop-blur-lg`（16px）+ `--shadow-composer`（环 4% + 0 2px 8px 4% + 0 4px 40px 8px
  2.4%，Codex 浅色 `--elevation-composer` 的三层）、无边线、圆角 lg。整个输入区 `absolute` 在滚动区底部，
  `ResizeObserver` 把它的高度写成 `--composer-h`，滚动区用它做底边距、「回到底部」钮站在它上面。玻璃只在
  浮着的时候成立——排在流里的输入框糊不到任何东西。聚焦仍是不透明 accent 边。
- **画布浮层玻璃**（2026-12-14 用户要求，依据「液态玻璃评估」报告）：浮在画布上、内容为一行的浮条——底部工具条
  （`CanvasToolbar`）、选区浮栏（`ContextBar`）、工作区上下文条（`WorkspaceContextBar`，带第二行「进不了图内编辑」
  的圆角 12 形态同样适用）、快速编辑的缩放胶囊、画布通知轨的 toast 与 HUD、「换个画法」胶囊、拖动状态条——用工具类
  `glass-chrome`：`--color-glass-chrome`（surface 86%，暗色 90%）+ 16px 背景模糊 + 饱和度 1.15 + 上沿 1px 高光
  `--color-glass-rim`，投影仍是 `shadow-pop`。和 composer 同一个道理：玻璃只在画面从下面经过时才看得出，静止在空画布上
  与实底一致。评估报告原定 78% / 82% + 饱和度 1.5，agy 审阅真页面后收紧：彩图会把浅色玻璃染色、暗色玻璃压在白纸上发浑。底色百分比也守对比度：最坏背景（浅色按纯黑、暗色按纸白）上 ink ≥7:1、ink-2 ≥4.5:1，所以玻璃上的
  **文字**最浅到 ink-2（ink-3 只给图标），`tokenContrast.test` 守着。不用玻璃的：**错误 toast**（常驻到用户关掉、要读完，
  保持实底）、墨底的按钮与胶囊（修改计划胶囊是 primary 按钮）、多行卡片（准备卡、依赖修复卡、会话卡、提示卡）、
  菜单 / popover、对话框、属性栏与导出页、`MeasureChip` 与 Tooltip（墨色实底）。淡入淡出只能做在带 `glass-chrome` 的
  元素自己身上（外层做 opacity / transform / filter 时背景模糊取不到画布）；不支持背景模糊或系统开了「减少透明度」时回到
  surface 实底。不做折射：维护者 2026-12-14 看过真页面演示后决定不做（中间透明处背后的图会搅乱浮条上的字；
  SVG 位移滤镜进 backdrop-filter 在 WKWebView 不成立，两端做不一致）。
- **对比舞台玻璃**（维护者 2026-12-22 看过原型后批，ADR 0206 修订）：修改方案弹窗里，「滑动」是一块与图等大的玻璃板盖在图上（板下 =
  修改后），「切换」是与图等大的磨砂蒙版、只在改动处开清晰的窗。这里**做折射**，与上一条「不做折射」不冲突：上一条否的是浮条
  （背后的图搅乱条上的字、且 WKWebView 不画 backdrop 位移滤镜）；这里玻璃上没有字，两张图是我们自己的，按像素取样
  （`lib/glassLens`），两端逐像素一致。**数据保真是硬线**：只有边缘一圈弯，中间逐像素原样、不加底色与光泽；位移不折返，同一个刻度或
  数据点不会被映出第二份；开窗不把旁边的字切成两半。改动占图面六成以上不蒙。玻璃压在纸上，两套主题同值，颜色只用 `paper` / `paper-ink`。
  画不了（无画布、减少透明度）时退回分隔线与细框。样式只在 `changePlan/glassCompare.css`。
- **真的是一张卡的东西才有抬升**：`--shadow-card` = 1px 环 4% + 0 2px 8px 4%（Codex 浅色抬升的前两层），比 `shadow-pop` 低一档（卡在面上，
  不是浮在面上）。给谁：素材卡（`left/AssetBrowser` 的 cardClass：hover `ring-1 ring-border`、选中
  `ring-border-strong` + 名字加粗，环走 ring 不走 border，三种状态卡片尺寸不变）、改图助手的**一轮对话**
  （`SessionBlock`：提示 → 过程 → 回答 → 状态 → diff 是一件事的五段，卡把它们收在一起，卡与卡之间只靠间距；
  卡里的提示是 surface-2 凹块，diff 是 hairline 框——**卡里不套第二张卡**）、任务历史的每一条（`HistoryRow`，
  此前是 hairline 隔开的段落）、诊断与依赖修复卡。分区、列表行、输入框、分段控件仍是平的。第一节
  「持久表面不用投影」改为「持久表面里只有卡有投影」。
- **语义色只用一对：实色字 + 淡底**。diff 视图的增删行改用 `ok / ok-subtle`、`danger / danger-subtle`
  （此前是四个只在那里出现的自造色，与徽章的绿红两套并存）；行内计数（`+3 −1`）只上字色不加底——底是给整块
  状态的，数字上再加底就成了第二个徽章。任务历史的状态从灰字改成 `Badge`（失败 danger、改过 ok、其余中性）。
- **过程行 = 种类图标 · 动词 · 参数片**（学 Tool Chips）：`ProcessRow` 按后端的前缀拆——「一个非字母数字的符号 +
  空格」是标记，`$` = 跑了命令（Wrench + 「运行」），其它符号 = 改了文件 / 调了工具（Pencil + 名字），参数放进
  surface-2 底的等宽片里；thinking 是一句话，Sparkles + ink-3、无片。前端不写死那个字形（iconography 门禁
  也不许字符当图标），后端换标记照样能拆。

### 只上两处的会滚的数字
`@sfinterface/numbers`（MIT、零依赖、静止时与普通文字像素一致、原生 reduced-motion）只给两处：**顶栏缩放读数**
（`ZoomControls`）与**画布尺寸**（拖页面边时的「宽 / 高 N mm」标注 `canvas/PageEdgeResize` + 属性栏「画布」页头的只读尺寸）。
缩放读数：一步到位的缩放（± / 预设 / 适应）只有变了的位滚过去，说的是「变了多少、往哪变」。
两条边界：读数显示的是**补间的终点值**（`viewportStore.readoutZoom`，一起步就是目标，与画布同拍，不逐帧滚）；
滚轮 / 捏合是连续输入，`readoutRolls` 为假时 `duration={0}` 即时换数——柱子不会永远在半路。时长接 token
（`--sfi-resolve` = slow 240、`--sfi-settle` = exit 90），`useGrouping:false`，locale 跟 i18n，版本锁死
0.3.4（两天九版、作者自述会动）。画布尺寸沿用同一条规矩：逐 mm 的连续拖动即时换（`duration={0}`），吸上 / 离开栏宽、⌥ 按下 / 松开这类离散跳变与属性栏一步到位的改动才滚
（`interactionStore.pageEdge.rolls`）。**不上**的地方：HUD 光标读数（拖动中每帧都变）、输入框、导出像素预览
（先看一周再说）。

### 看到了但不学
会动的胶片颗粒、斜纹槽、蓝色实心主按钮、常驻表面五级投影、0.95 缩放 + 8px 位移的进场、Inter 13px、
亮度 69.5% 的 ink-3、反色 tooltip 四件套（Tavotto 的气泡已是 ink 底白字，够了）。

## 二十三、2026-09-15 从 Spectrum UI 学来的两条手法（用户拍板）

调研了 ui.spectrumhq.in（Spectrum UI，58 个 SaaS 微交互组件 + ai-assistants 等 blocks，framer-motion）之后
的结论（对比页 artifact「Spectrum 手法五对比」）：整库不引——它的语法（scale 0.85 squish、边界摇晃、hover
跟随的弹簧、彩纸）与第七节正面冲突，ai-assistants 那组比第十八节已做的粗。五条对比里用户拍板做前两条，
都是**手法**不是组件，不加依赖：

- **有计时的通知会让路**（`lib/dismissTimer`，Undo Pill 的做法）：`uiStore.setStatus` 的 4.5 s 与
  `onboarding/hints` 的 9 s 此前各是一只裸 `setTimeout`——用户正伸手去点 toast 上的 ×、或读到一半，它在
  指针底下消失；切去别的 app 再回来，状态早就走了。现在三个暂停源：指针停在 toast 上、焦点在它的按钮上
  （`Toast` 报 hold / release，**卸载时把按住的一并放开**——点 × 关掉时 pointerleave 不会再来）、
  `document.visibilityState === 'hidden'`。停表按那一刻结算剩余，续表只排剩下的那截；后台过去的时间不会
  一次落下；同一只计时器再次 `start` 时上一次的 hold 还算数（指针停着时新状态顶掉旧状态，DOM 没换）。
  不是动画所以不走 `motion.tween`（它在 reduced-motion 下直接落终态），也不用 rAF（后台标签页里 rAF 是
  「不触发」不是「暂停」）。错误 toast 本来就不自动走，不受影响；WCAG 2.2.1「时限可调」顺手满足。
  只看 visibilityState、不看窗口焦点：Codex 内嵌画布是个 iframe，焦点在宿主页里时它也「不聚焦」。
- **同一个位置上文字变了就原位换**（`ui/SwapText`，TextStates 手法）：旧字上移 4px 淡出、新字从下 4px
  浮上来，各 fast 一档、对称曲线（第七节允许的形态正是 opacity + ≤4px）；不带 Spectrum 那 2px 的 blur。
  给通知轨的那一句话（两条状态 1.4 s 内先后到达时此前像闪了一下）与改图助手的状态行（running → done）；
  正文不用。三条边界：**DOM 文本永远是当前的**——旧句只在 `data-ghost` 里由 `::before` 画（`content:
  attr() / ''`，不进 textContent、读屏与 e2e 只看到新字，动画只是点缀）；首次渲染不播；reduced-motion 下
  连幽灵都没有。`text-shimmer` 落在会动的那句字自己身上（`textClassName`），不落在外层——`background-clip:
  text` 的父元素带一个合成到独立图层的子元素会把字裁没；换字那 240 ms 里亮带让位给进场，之后从头再扫。
  盒子一开始就按新字定宽，幽灵按盒子裁。
- **没做的三条**（对比页 3–5）：数字框钳位的读屏播报、速查表键帽随真按键按下、删画布「先删再给撤销窗」
  ——最后一条是模式更换（`canvasSession` 删完即丢、文案写着「无法撤销」），不是打磨。
- 看护：`lib/dismissTimer.test`（剩余时间是主语：放开后不重新数满、后台那段不一次落下、hold 账本跨 start）、
  `components/notificationRail.test`（指针 / 焦点 / 卸载放开 / 换字）、`ui/SwapText.test`、
  `ai/assistantMotion.test` 的 running → done 一条。


## 二十四、2026-09-16 从 beUI 学来的两条手法（用户拍板）

调研了 beui.dev（starc007/ui-components，MIT，85 个组件：motion 原语 / blocks / agents / charts，
motion + Tailwind 4，shadcn registry）之后的结论（报告 artifact「beUI 调研」）：整库不引——84/85 依赖
`motion`（Tavotto 的 JS 动画只有 `lib/motion.tween` 一个出口，再装一套等于第二个动效引擎、第二份
reduced-motion 契约）；68/85 命中 `foundation.test`（533 处）；弹簧 83 份、blur 进出场 51 份、scale 越出
0.97～1 的 46 份，都在第七节的三条形态之外。它比 Beautiful UI / Spectrum 强的是 84/85 有 reduced-motion
分支、原语式拆分、helper 里有真工程——能学的正是那些 helper，**都是修缺陷，不是加动效，不加依赖**：

- **命令面板的高亮行按身份记，不按位置记**（`components/CommandPalette`，学 `useRowCursor`）：光标记
  `{ id, query }`——命令 id 加上放置它时的查询；查询一变光标自动失效、回到首行，行还在就跟着行走，
  解析在 render 里做。此前 `active` 是下标、查询变了只在被动 effect 里钳位不复位：↓↓ 停在第 3 行再多打
  一个字，列表换成另一组命令，高亮仍停在「第 3 行」指着一条用户没瞄准过的命令，回车就执行；钳位又落在
  提交之后，列表刚缩短那一帧 `aria-selected` 指向已不在的行。是「判据的主语」那一族：位置不是句柄。
  顺手：查询按空白切词、**每个词都要在 label 或 keywords 里命中、顺序不限**（「pdf 导出」也能中
  「导出 PDF」），排序仍归 `commandRanking`；没搬 beUI 的打分器——它会与固定分区打架。
- **贴底跟随盯的是内容尺寸，不只是 store**（`ai/AiPanel`，学 `MessageScroller` 的 ResizeObserver）：
  底边会长的来源有三个——新 delta（store）、过程 Reveal 展开（内容长高 180 ms）、玻璃输入框长高
  （写 `--composer-h` → 底边距长）。此前只在 store 变化时重滚，后两个来源发生时 `scrollHeight` 长了而
  `scrollTop` 没动：上一条回答的末几行滑到玻璃底下，而 `syncStick` 只在 scroll 事件里算，「回到底部」
  那颗钮也不出现。现在 `pin()` 是唯一的「滚到底」出口，两只 ResizeObserver（内容容器、输入框）与 store
  effect 都调它；仍只在 `stick` 时滚。不需要 beUI 的 programmatic 守卫——Tavotto 是即时 `scrollTop`
  赋值，没有 smooth 竞态。
- **看到了但不学**：spring + blur 的进出场、gooey popover、clip-morph 菜单、morphing modal / tabs /
  search、到处玻璃（第二十二节只给浮在流上的 composer 与画布浮层的浮条）、diff 完成即自动收起（改动直接落盘，diff 是
  唯一证据）、消息导航 rail、Loader 十七种（第十八节：进行中只有一个信号）、shiki 高亮、Approval Card（协议没有这一环）。
- 看护：`components/CommandPalette.test`「高亮行按身份记」四条（换查询回首行 / ↓↓ 后再打字回车不执行
  第 3 行 / 方向键仍按行走 / 多词任意顺序）；`ai/assistantMotion.test`「底边不经过 store 也长」三条
  （输入框长高跟到底 / 内容长高跟到底 / 翻上去了都不拽），jsdom 用假 ResizeObserver 记「谁在观察谁」，
  `fakeGeometry.grow` 让 scrollHeight 长而 scrollTop 原地——那正是缺陷的几何。

## 二十五、2026-09-30 重设计：灰桌面 + 白色工作面板（用户拍板，参照 OpenBitFun）

设计稿与前后对比：artifact「Tavotto 界面重设计」第 5 版（39 屏 + 入口对照）。这一步只换**外观与外壳**，
所有界面一起换；页面结构的改动（设置页合并、文案精简、首页、浮动工具条）按「同一类控件」分后续 PR。

- **桌面与工作面板**：应用底 `bg` = 桌面 `#eeede9`，顶栏、左轨、停靠的抽屉直接坐在上面、不画分隔线；
  作品放进一块白色圆角工作面板（`data-work-panel`，`rounded-panel` 16 + `shadow-card`，右下各留 8px）：
  画布标签行 + 画布 + 属性栏。画布灰 `canvas` `#f3f2ee` 铺到面板边缘、由面板圆角裁切，不留一圈白边。
  画布标签行与属性栏页签条同高 44，底边 hairline 连成一条。
- **抽屉在桌面上**：停靠的抽屉底色就是桌面；里面的可编辑框换成白底（抽屉子树里把 `field` / `field-hover`
  两个 token 改成 surface / `field-hover-desk`（= surface 混 ink 2%，浅色 #fafafa），`fieldBox` 原语不动；2026-10-15 起 hover 不再用 surface-2——
  它对桌面只有 ≈1.07:1，低于 1.1:1 线，tokenContrast.test 守着静态与 hover 对桌面都 ≥1.1:1）。覆盖式抽屉仍是白色浮层。
- **左轨写字**：轨宽 64，轨钮图标下面一个短名（`rail.short.*`，两个字 / 一个英文词，aria-hidden；可达名仍是全名）；
  选中 = 白底 + `shadow-card` + 实心图标。
- **品牌蓝 #5A92E5**：对白只有 3.14:1，不能直接当焦点环或蓝字。同色相压深两档：`accent` `#2c73de`（焦点环 /
  蓝字，≥4.5:1）、`sel` `#4685e2`（画布选择框 / 参考线，对纸白与画布灰 ≥3:1）；浅底 `accent-subtle` `#ebf2fc`。
  **链接不再是蓝字**：`ink-2` + 悬停变 ink 加下划线。蓝色只剩选择与焦点（唯一例外：改图助手回答里的链接，见第十八节「2026-10-07 重做」）。
- **分段控件未选中的字是 `ink-2`**（此前 ink-3）：槽是 ink 5% 叠在灰桌面上，ink-3 只剩 4.14:1（e2e 的 axe 在问题面板里量到）。
- **形状**：带字的按钮、分段控件是胶囊（`rounded-full`）；次按钮 = 灰底无边线，与黑色主按钮
  一浅一深两档（底色与材质自 2026-12-22 起见第五节「按钮材质」）；输入框与图标钮 `rounded-md`。控件高仍是 28。
- **属性栏的身份块**：页签条之下一块「上面一行灰字 + 下面一行大号名字」——图内元素时灰字是祖先路径（每级可点、
  不重复名字、分隔是 chevron 图标），画布对象时灰字是类型（同时是类型切换）；名字 15/500，左边 28px 的角色图标方块；
  下缘一条 hairline。选中一张图时，第一件事「改图里的内容」是整行宽的次按钮。
- **属性栏分组线**：相邻两个 `Section` 之间一条左右各内缩 12px 的 hairline（`index.css` 的 `[data-inspector-panel] [data-section]` 规则），
  只在属性栏里；设置页与抽屉仍靠留白。

## 二十六、2026-10-07 设计刷新 · 基础层（用户拍板，对照 OpenBitFun）

审计全文 `docs/ux/DESIGN_AUDIT_2026-10-07_vs_OpenBitFun.md`（§1–§10 全部认可，§7「不学」除外）。这一节只收**基础层**
（token、原语、门禁）——页面的重做按页分期落，每期仍先改这里。与前文冲突处以本节为准。

### token
- **墨阶拉开**：ink-2 `#4a4a45`（白 8.9:1）、ink-3 `#6c6c66`。拍板值 `#74746e` 在桌面上只有 4.08:1、可编辑框 hover 底 3.98:1，
  按「不过就最小幅度压深」收到 `#6c6c66`——所有底色 ≥4.5:1（画布灰也过了，第一节那条「画布灰上用 ink-2」的限制取消）。
  字段标签 ink-2；单位、元信息、摘要值、说明 ink-3。
- **中性面降黄，三档 + 可编辑框**：桌面 `#efefed` < 画布灰 `#f5f5f3` < 白；surface-2 `#f7f7f5`；field `#f2f2f0` / hover `#eeeeec`；
  字段组底 `group` = ink 3%。「纸感」只留在画布上那张纸本身。
- **圆角族** 4 / 6 / 8 / 12 / 16 / full，「外层 = 内层 + 内边距」，浮动外观三档（第二节）。
- **字体角色** 增 display 24 / heading 17 / reading 13，title 600，caption 12 / ink-3（第六节）。
- **投影**全部写成 `color-mix(in srgb, var(--color-shadow) N%, transparent)`：card = 环 6% + `0 1px 2px` 4% + `0 4px 12px` 4%（此前
  4% / 4% 在白底上几乎看不见）；pop / dialog / thumb / composer 数值不变、只换写法。暗色只换 `--color-shadow`。
- **状态色锚点派生**：danger `#c4442a` · warn `#b07400` · ok `#2b7649` · info = accent；
  `--color-<s>-surface` = `color-mix(in oklab, 锚点 10%, surface)`、`-border` = 30%、`-content` = `color-mix(in oklab, 锚点 70%, black)`。
  字一律用 `-content`（`tokenContrast.test` 按 oklab 重算合成色量 ≥4.5:1）；锚点给图标 / 圆点 / 进度（≥3:1），danger / ok 锚点
  对白 ≥4.5 也可当字（红字 ghost），warn 锚点不当字。旧名 `*-subtle` 是 `-surface` 的别名，迁完删除。
- **层级 token**（`:root` 的 `--z-*` + 同名工具类）：sticky 10 · canvas-chrome 20 · drawer 30 · overlay 40 · dialog 50 · popover 60 ·
  tooltip 70 · toast 80 · onboarding 90（引导高亮环 89）。逐档对应 token 化之前的裸值，叠放顺序不变；原来同为 50 的三类拆成
  dialog < popover < tooltip——从对话框里打开的弹层本来就在它上面（后挂进 DOM），现在由 token 而不是 DOM 顺序保证。通知轨仍在画布列里
  用 canvas-chrome（对话框盖住它），toast 档预留给它移出画布列那一期。门禁：数字 z-index（类名与内联 `zIndex`）不许出现。
- **焦点环** 2px accent、offset 2；可编辑框聚焦只换边色，插入点 `caret-color: accent`。
- **滚动条** 6px 胶囊，只在该滚动区被悬停或内含焦点时画出。
- **画布覆盖层 token**：`--sel-hover-opacity` .6、唯一虚线 `--sel-dash` `4 3`、手柄填充 `--handle-fill` = surface、遮罩 `--color-scrim` = shadow 34%（2026-10-07 暗色主题起从 shadow 派生，此前是 ink 34%——ink 在暗色里是浅色）。
  画布代码逐处迁移在画布那一期。
- **抽屉底** `--drawer-bg`：`LeftPanel` 停靠 = bg、覆盖 = surface；吸顶组头这类「必须与抽屉同色」的子元素读它。

### 原语（`web/src/components/ui/`）
- **Button / IconButton**：`lg` 32；图标钮一律圆；primary 字 `text-surface`；`danger-tinted` 只给对话框页脚；`data-variant` 是层级的稳定判据（第五节）。
- **Card**、**Notice**、**StatusPill**、**FormSection + FieldGroup**（`SettingRow layout="balanced"` 4 : 6；行坐在组里时内边距交给组）、
  **EmptyState v2**（40px lg 圆角图标底座 + type-title + type-caption 42ch + 32px 主动作）、**listRowClass** 三档 + `rowMetaClass` + `dropLineClass`、
  **RowMenu**（第五节）。
- **Dialog**：宽度五档、页脚三槽、浮动毛玻璃页脚、`onEscape`、栈底遮罩、常驻挂载（第五节）。ConfirmDialog 的 Esc = 取消、危险确认 `danger-tinted`；
  CloseGuardDialog `[不保存]（start）… [取消] [保存并关闭]`、Esc = 取消。
- **MenuItem** 的图标一律经 `icon=`（ink-2，危险项跟字走红）。

### 规矩
- **每个上下文一颗主按钮**（顶栏 = 导出、助手 = 发送、对话框 = 确认、空态 = 它自己那一颗）。
- **对话框页脚的危险动作是浅底危险胶囊**，永远不用实心红；行内 / 菜单里的危险动作仍是红字。
- **Esc 永远是安全答案**；只有真正的闸门（NativeConfirm、ScriptInput）不给 Esc 答案。
- **浮动外观三档**：单行浮动条胶囊、多行浮动面板 12、模态 16。
- **加载四种写法**（第七节）；**光标一律箭头**（第五节）；**界面外观不写死白**：原语里 `bg-white` / `text-white` 换成 surface token，
  图与页面内容（纸）才是真白。

### 逐页 · 主页 / Playground / MCP 画布（2026-10-07，审计 §4.2 / §10.4）
- **拖放接收态只有一种样子**（`ui/dropZone.dropZoneClass`）：静态什么都不画（没有常驻虚线框）；有东西拖到上面时 1px
  accent 虚线 + accent-subtle 底 + 一圈柔和外发光，画在 outline 上、几何不变。主页拖放区、/try 上传区与试验台共用。
- **`sel` 只在画布上**：内嵌面（/try、MCP）的拖动、接收、进行中用 accent，横幅用 Notice / ink 胶囊。
- **代码着色七档 token** `syntax-keyword / function / string / number / comment / type / builtin`：只读代码块不写 hex，
  每档在白 / 桌面 / surface-2 上 ≥4.5:1（`tokenContrast.test`）。
- **内嵌工作台的顶栏是一份**（`embedded/WidgetHeader`，44px：20px 品牌标 + 名字 + type-meta 标题，坐在桌面上不画底线）；
  左侧元素抽屉 280 + 36px 标题行（`DrawerShell`），画布 + 属性页在白色圆角工作面板里，侧栏读 `--drawer-bg`、不画分隔线。
- **严重度在 MCP 画布上与问题面板同一张图标表**（`lib/validationText.SEVERITY_ICON`），颜色是锚点；预检结论是 `StatusPill`。
- **主页**：标题走 `type-display`（没有像素字号）；老手版是一句 15px 叙事句 + 两枚 24px 行内 chip（chip = full 圆角、白底）；
  最近项目是 Card interactive 网格。

### 门禁（`components/ui/foundation.test.ts`）
新增：任意值圆角与内联 `borderRadius`、Tailwind 呼吸动画、数字 z-index（类名与内联）、手形光标类、`ui/` 里的写死白、`shadow-card`
只在 `Card.tsx`；`font-semibold` 的豁免扩到 listRow / FormSection / buttonClass。逐页阶段才迁的几处 `shadow-card`（素材卡、问题卡、
左轨激活态）以带个数的 `LATER_PHASE` 豁免列在门禁里，迁完一处删一条（版本对话框缩略图框已在对话框那一期迁到 `Card`）；工作面板是常驻豁免。
`tokenContrast.test` 增：状态色派生（oklab 重算）、墨阶间距、ink-3 在画布灰上；`designMd.test` 对拍新增的四个角色、`control-lg`、Card / danger-tinted / lg 按钮。

### 属性栏与画布栏（逐页阶段，2026-10-07 设计审计 §9.2 / §9.3 / §9.4 P2，用户全部认可）
- **一张行网格**：`[标签 --insp-label] 8 [控件 minmax(0,1fr)] 8 [状态槽 20]`，`--insp-label = clamp(88px, 28cqi, 112px)`
  由属性栏容器（`@container`）给；`ui/Field.Row labelWidth="grid"`（检查器常量 `INSPECTOR_LABEL_W`）。控件只有 **full / half** 两档
  （`NumberField half`、`INSPECTOR_HALF`）；不走 Row 却要对到控件列的块用 `INSPECTOR_CONTROL_X`，不再手写 `pl-20` / `paddingLeft: 88`，
  `[data-stroke-fields]` 那条 CSS 删除。
- **状态槽常驻**：恢复到脚本的 ↺ 是 20px 小钮（`ResetChip`，图标 ink-2），住在第三列——改值不再让控件少 34px；
  一行一颗（成对 / 多开关的行清掉这一行改过的全部）。**修改点悬挂在标签左边 8px**，标签不右移；全部修改实心点、部分修改（多选里只改了几个）空心环。
- **标签** 12/400 ink-2，放不下折两行（line-clamp-2），全栏一条规则。
- **三级标题**：节（`Section`）32px 12/500 ink · 组（`GroupHead`）24px 11/500 ink-3 · 折叠行（`SummaryRow`）32px 12/400 ink + ink-3 右值，
  chevron 坐在与 Row 同一条 20px 状态槽里。
- **发丝线预算**：一屏只有「节与节之间」一条内缩线（节后面接一串摘要行时画在第一行上面）；摘要行之间不画线、身份头下面不画线、
  对齐工具条的组间是 12px 空而不是竖线。
- **折叠只有三种写法**：SummaryRow（低频项）/ GroupToggle（卡内小尾巴）/ Details（技术细节，如渲染失败的 traceback）。
- **身份头固定两行**（路径 24 + 名字 32）：面包屑每级 24px 命中区、长名字中间省略（`TruncateMiddle`）；名字 `type-heading`、折两行、全文在 title；
  角色图标底座圆角 8；右侧簇两种对象同一副——路径行右端是状态胶囊（n 项已修改 / 已锁定 / 已隐藏，点它就是撤销那个状态或去看问题），
  名字行右端是 ⋯；修改徽标是胶囊、hover 只加深；多选图标是 Layers。头部不放问题入口（2026-10-22 起），问题只在左栏「问题」。
- **ColorField**：属性栏与图内文字的快捷编辑弹层里（宿主挂 `ColorFieldContext`）色块旁是可编辑的 hex，点色块开取色面板（文档颜色 / 最近使用 / 系统取色器…）；
  浮动栏不挂这层，色块照旧直接开系统取色盘。`disabled` 是真禁用（画布页透明背景时的背景色），不再 `pointer-events-none` 假禁用。
  「无」与不透明度不进面板：有这两件事的属性各有自己的开关 / 一行（同一属性不出第二个控件）。
- **OptionGrid 与 Segmented 同一副皮**：灰槽 + 无边样张格，选中格浮起白底 + shadow-thumb + 600，不再压角标 check。
- **说明条只有 `Notice` 一种**（能力说明、旧图幅、渲染失败、引擎不支持、运行时无原文件）；图内编辑入口下的引擎状态只占一行。
- **图例项行**：常驻只有色样（真实 marker 图形）+ 名字 + 非默认徽标；拖动柄与 ⋯ 在 hover / focus-within 出现；整张列表一个 Tab 停靠点
  （↑↓ 漫游、⌥↑ / ⌥↓ 排序、拖动柄拖放、⋯ / 右键 / ⇧F10 同一份菜单；⋯ 是 `RowMenu tabStop={false}`，焦点在项上时 Tab 直接离开列表）。
- **文字内容框**：上标 / 下标 / 换行是框右下角 20px 的图标钮。
- **空属性页**是文档摘要卡（尺寸、几张图、几处文字与标注、几处修改、「画布设置 ›」）。
- **页签顺序** 属性 | 画布 | 助手（ADR 0010 §3 当日修订）；右栏宽度把手键盘聚焦是一条 2px accent 竖线。
- **画布页**：与属性页同一副两行头（「画布」/ 画布名 + 尺寸 meta）；页面尺寸 = 一行带缩略图的预设下拉（含「自定义」）+ W / H 两个半列
  （横竖交换在状态槽）+ 方向 Segmented；折叠行可同时开多个、跨会话记住；关掉自动对齐时子开关留在原位变暗；参考线列表用 X / Y 轴标列；
  末尾一行只读「导出 · PDF · 600 ppi ›」打开导出对话框（不是第二条导出管线）。

### 左侧外壳与抽屉（逐页阶段，2026-10-07 审计 §9.4 / §10.3）
- **左轨**：选中 = 白底 + 1px `border` 轮廓（outline，几何不变）+ 实心图标，**不用投影**（第二十五节「白底 + 卡片投影」作废）。
  「问题」的图标是 `ListChecks`，轨上只为**阻断**亮一颗 danger 色小点（贴在图标上），数字在可达名与气泡里（「N 项阻断（共 M）」）。
  第一格叫「项目」（全名与短名一致）。
- **抽屉外壳**：标题行 36px 一行——名字 · 计数 / 范围（meta 槽）……动作（actions 槽：「+」「刷新」「⋯」）· 钉住；
  **搜索行只放搜索**。吸顶头、摘要条、页脚的底色一律读 `--drawer-bg`。宽度把手的命中区 8px、看得见的只有 1px 发丝线。
- **一套行系统**：`listRowClass` 28 / 44 / 52（树与规则行 / 两行文字的列表 / 带缩略图或文件夹记号的行）；子节头 28px
  `type-section` + `type-meta` 计数；页脚 `border-t px-1.5 py-1` + 28px 控件。每一行的菜单只有一份、三个入口（`ui/RowMenu`）。
- **键位契约**（列表与树同一套）：↑↓ 走行（一列一个 Tab 停靠点）· Enter 主操作 · F2 改名 · ⌥↑↓ 排序 · ⇧F10 菜单 · Esc 清除；
  拖动重排画 `dropLineClass` 落点线。树是 `role="tree"` + `aria-level` / `aria-posinset` / `aria-setsize`。
- **问题面板**：卡片 → 就地展开的披露树（图 32 / 子图 28 / 规则 28 / 对象 28）；每行一个 **88px 尾随格**——静止是值，
  热了（指到 / 聚焦 / 当前）**同一格**换成动作，宽高不变；一个动词（修复 / 修复… / 修复 N）；等级记号一张表
  （阻断八角 / 警告三角 / 建议灯泡 / 无法核验虚线圆），只有阻断着色。
- **缩略图画内容本身**：画布缩略图画的是页面矩形（方向看得出），盒子透明；缩略图圆角 4（小）/ 6（大）。

### 对话框与引导（2026-10-07 第三期，审计 §10.2 的 P1 / P2）
- **对话框的说明槽**是 13 / ink-2（与正文同一个阅读字号，不再是比正文还轻的 12 / ink-3），可以是一段结构：导出对话框把
  「要导的是什么」的对象头放在这里。标题是 4–12 字的名词短语或问句——不是生成的长句、不被错误句替换（依赖准备 =「准备环境」，
  那一句话在正文里）。
- **常驻挂载**：对话框常驻、`open={!!x}`、正文读 ref 里最后一份载荷（退场动画画得出来）；多步流程是**一个**对话框换正文
  （缺数据文件 1/2 → 2/2，同一个 md；第 2 步「返回」在 start 槽、Esc = 返回；`tavotto run` 确认从载入到作废一直是同一个 lg）。
- **回应只有 `Notice` 一种**：加载错误放正文顶部，动作的回应（失败、撞名、作废）放页脚正上方；进行中页脚**不撤**——同一副按钮
  原位置灰，主按钮上写进度（「正在下载 42%」）或转圈。会滚的长正文里，回应进 `Dialog status`（不随正文滚）。
- **岔口进页脚**：撞名 / 覆盖这类二选一，安全的那条是 secondary、破坏性的那条是 `danger-tinted`，Esc = 安全的那条（另存一份 / 改名 /
  继续编辑 / 稍后 / 返回）。对话框里**不再叠一层确认框**问「放弃修改？」——在状态区里就地问（`Notice` + 「继续编辑」「放弃修改」）。
- **列表里的删除是暂存的**：行尾一颗 ⋯（`RowMenu`，右键 / ⇧F10 同一份）里点「删除」只在行上标出来、可撤销，页脚唯一的主按钮
  一次提交（「保存并重新运行（N）」）。一行的动作只有一颗 ⋯；选中行要露出的那一两件事是行下面的一条内联条，不是一排图标。
- **小标**：字段标签 / 角色小标 / 日分组头用 `type-section`（12 / 500 / ink）。审计稿里写的「12 / 600」与「600 只在原语里」
  的门禁冲突，按门禁办：600 只经 `FormSection` 标题（13 / 600）与选中态出现；需要更重一档的组头用 `FormSection`。
- **只有一个输入框的对话框**（脚本作答、新建项目起名）打开时焦点直接在那个框上（`initialFocusRef`）；浏览型对话框（渲染环境、
  打开排版）没有页脚。
- **引导卡**是多行浮动面板那一档：圆角 12、宽 320、内边距 16、正文 13、分段进度、关闭写明「暂停教程」。高亮环的圆角 = 锚点圆角 + 4（取最近的圆角 token），
  锚点在对话框里时环也画进对话框。换步骤时焦点原本在卡片里才交接到新卡片。
- **崩溃页 / 启动失败页**与对话框同一副外壳（panel 16 + dialog 投影 + 17 / 600 标题 + 13 正文）：一颗主按钮「重新加载」，
  「打开空白排版」在左、危险浅底胶囊；报错原文收在「详情」里、可复制。启动失败页不经 React，同样只读 CSS 变量。

## 二十七（外壳）、2026-10-07 设计刷新 · 外壳与画布浮层（用户拍板，审计 §10.1）

基础层在第二十六节；这一节是外壳（顶栏 / 画布标签 / 工具条 / 提示条 / 通知轨 / 命令面板）与画布浮层（覆盖层、读数、菜单）
那一期的规矩。与前文冲突处以本节为准。

### 角位与浮动外观
- **画布视口四个角位**，每角 12px 内距、一个堆叠容器：底边居中 = 浮动工具条 + 通知轨；左下 = 工具提示（HUD）；顶边居中 = 工作区
  上下文条；**右上 = 一个容器从上往下：缩放（快速编辑没有标签行时）→ `tavotto run` 会话卡 → 性能探针**（`data-canvas-corner="top-right"`）。
  浮层不各自 absolute 到同一个角上互相压。
- 浮动外观三档落到每一件：工具条 / 选中浮动栏 / 一行的上下文条 / HUD / 普通 toast / 收起的会话卡 = 胶囊；
  错误 toast / 快速编辑弹层 / 命名小框 / 会话卡 / 两行的上下文条 = 12；命令面板 = 16。

### 画布覆盖层语法（token 见第二十六节）
- 选中**只描边、不着色**（图内与画布对象都一样）；悬停描边 = `--sel-hover-opacity`。
- 虚线只有一种（`--sel-dash`），只给**暂定的**东西：正在编辑的文字、拖出中的参考线、草稿框、组框与成员框、图内编辑态的面板、
  落点预览。框选是**实线**（图内框选同）。
- 用户参考线静止 50%；吸附线满色实线、两端 × 帽，只在拖动中闪现。吸附反馈（ADR 0128 §四）：只框对方（跨图目标框，虚线 `--sel-dash`，吸附是拖动中的暂定状态；自身不画框，2026-10-15 手感裁决），吸上的那条边在 `self` 的跨度内加粗到 2px；线宽恒为屏幕像素，不随画布倍率变，颜色只走 `--color-sel`。（间距胶囊：吸附判据还不报间距，留到它报的那一期。）
- 手柄 8px 视觉（`--handle-fill` 底、sel 描边）+ 16px 透明命中层 + 沿边命中带；裁剪 = `--color-scrim` 遮罩 + L 形角标 / 边中点短横杠。
- 覆盖层默认 `geometricPrecision`；需要落在像素网格上的 1px 矩形自己做半像素对齐。覆盖层里不写 `#fff` / `rgba(27,27,24,…)`。
- 页面轮廓只有 `PageOutsideMask` 那一圈（屏幕空间、任何缩放下 1px）；纸本身是真白（内容，不是界面色）。
- 拖动中的几何读数**贴着被改的那个框**（W × H / 对象的 X, Y / 微调的 Δ，`canvas/MeasureChip`），左下角只剩工具提示。
- 标尺：单位角、选区带、整数刻度；颜色按挂载读一次 token。

### 顶栏
- 品牌并进「回到项目列表」那颗胶囊；撤销 / 重做挨着导出。
- **文档状态芯片**：落定 = 一枚图标（✓ 已在项目里 / 硬盘 = 在本机）；进行中满 600ms 才出字、定宽；出事（冲突 / 保存失败 /
  未恢复的编辑 / 上次的排版没打开 / 版本过新）= 锚点色 24px 胶囊 + 320 宽说明块；读屏只播报进入错误（assertive）。
  2026-10 设计审计第二轮：冲突 / 保存失败**只**在这里——进入时说明块自动展开一次、不搬焦点（`URGENT_ISSUES`），
  工作面板里那条常驻提示条删除。
- **项目锚点**（2026-10 设计审计第二轮）：项目名后面一颗同形胶囊（`ProjectStatusPill`）说接入状态——有待连接 = warn「N 张待连接」，
  否则中性「N 张仅版面」；点开是同一副 320 宽说明块（全句 + 查看接入状态 + 关闭）。出现条件只有 `bannerReport` 一份，
  全部可编辑时项目名后面什么都没有。
- **点的词汇**：空心环 = 还没写进项目文件；实心 accent 点 = 有更新。别处不再用圆点说别的事。
- 文档名：单击开菜单，双击 / F2 改名。

### 提示条、通知轨
- 文档 / 项目级的事**不再有提示条**（2026-10 设计审计第二轮）：它们在顶栏的两个锚点里（见上）。2026-10-16 起工作面板里**一条提示条都没有**
  （`BannerStack` 删除）：「构建版本不一致」是顶栏右侧的状态芯片 `BuildMismatchChip`（点开一句话 + 一个「刷新」），不再把画布往下推。
  冲突的三个出口（在文档芯片的说明块里）：重新加载（主）、另存为（次）、覆盖（⋯ 里的危险项 + 确认）。
- 通知轨在底部居中，展开时同一档里**最新的一条最靠近底边**，宽 ≤ 360、最多三条；错误 toast = 胶囊（danger 圆叹号 +「这一步没有完成：」+ 一行原因 + 「复制详情」），
  常驻到用户关；成功类 4 秒收。
- **两条以上叠成一叠**（2026-12-22 用户提出，`components/toastStack`）：最前面那条完整可读，后面的各露 8px 一道边、轻微模糊；悬停 / 键盘焦点 / 触屏点按展开成一列，
  展开期间都不走表。最前面依次是：到时自己走的提示、引擎退出、错误、其余；同一档后来的在前。所以错误最多被普通提示盖住几秒，随后自己回到最前。
- **胶囊左右留白看上去相等**：左 14；右侧按最后一件算（文字 14，× 10 + 图形缩进 4，动作钮 4 + 钮的内边距）。
- **要读的话不被顶掉**：常驻的错误 / 提醒遇到后来的提示时两条并排在轨上（仍在三条以内），带撤销的提示遇到错误时保留按钮。

### 键盘与语义
- **快捷键只有一个出处**：`web/src/lib/keymap.ts`。快捷键帮助、Tip / MenuItem 右侧的键位、命令面板都从它取；
  `lib/keymap.test.tsx` 把整张按键表派发给 `useKeyboard`，被消费却没登记的键当场红。
- 画布标签：一个 Tab 停靠点（roving）、←/→ 挪焦点、Enter 切换、F2 改名、Delete / ⌘W 关、⌥← / ⌥→ 挪位置；× 不进 Tab 顺序。
- 浮动工具条：工具（模式）= 32 圆形图标钮、激活 = 墨色实底 + 实心图标 + `aria-pressed`；一次性动作 = 28 带字 ghost 钮，中间一道竖线；
  条里方向键漫游，鼠标点工具不拿焦点。
- 命令面板 = `ui/Dialog chrome="palette"`：焦点陷阱与归还、输入框是 combobox（`aria-activedescendant`）、行是 option 不嵌按钮；
  输入行 48 / 输入 15、行 32 / 13；不画 Esc 键帽；有选区时输入行右端说出作用对象。

## 二十八、2026-10-07 token 分层与暗色主题（设计审计 P2 #13 / #14）

值仍只在 `web/src/index.css`。这一节定的是**颜色怎么分层、暗色怎么换**；与前文冲突处以本节为准。

### 分层：palette → semantic
- **palette 是每个主题一张值表**，只住在 `index.css`：浅色 = `@theme` 里的 hex；暗色 = 文件末尾那一段。组件看不见 palette。
- **semantic 是 `--color-*` 名字**（surface / ink-2 / danger-content / syntax-keyword / paper / thumb …）。组件**只**引用语义名：
  不写 hex / `rgb()` / `hsl()`、不写 `bg-white` / `text-white` 这类颜色类、`color-mix()` 不调 ink（`foundation.test` 三条门禁，
  判据范围是画界面的代码：components / canvas / playground / mcp / embedded / onboarding 与 App / main）。豁免按文件带个数、写明是哪一种：
  **文档数据**（属性缺省色 `#000000` / `#FFFFFF`、colormap 色标、样式样张）、**遮罩**（mask 里的黑白只是不透明度）、**第三方品牌色**。
  lib / store / types 里的颜色都是文档数据（覆盖值、预设、导出默认），不在判据里。
- **公式类 token 两套共用**：hover 4% / active 8% / selected 12% / border 12% / group 3% = ink 的 N%；状态色 `-surface` / `-border` = 锚点混 surface；
  glass = field 90%；handle-fill = surface；scrim = shadow 34%（暗色 50%）。暗色表只写锚点与底，公式自己跟着变。
- **投影**：Tailwind 把 `--shadow-*` 的值内联进 `shadow-*` 工具类（只有里面的 `var()` 是活的），所以投影串不分主题，
  只读两种颜色：模糊层 `--color-shadow`、1px 环 `--color-shadow-edge`（浅色里 = shadow）。
- **遮罩**（对话框、覆盖式抽屉、裁剪框外）从 shadow 派生（`bg-shadow/30` · `bg-shadow/10` · `--color-scrim`），不从 ink——ink 在暗色里是浅色，遮罩会变成提亮。
- **墨底上的字**是 `text-surface`（主按钮、Tooltip、ink 底角标），不是白；暗色里它们自然反过来（浅底深字）。

### 暗色主题
- **生效条件两条、同一张表写两遍**（`tokenContrast.test` 逐字比对）：系统是暗色且用户没选浅色——
  `@media (prefers-color-scheme: dark) { :root:not([data-theme='light']) {…} }`；用户选了深色——`:root[data-theme='dark'] {…}`。
  两段都写 `color-scheme: dark`，原生控件（滚动条、取色框）跟着变。
- **偏好**：设置 › 通用 › 外观 = 跟随系统 / 浅色 / 深色（三档 `Segmented`，`data-testid="settings-theme"`，每档 `data-value`）。
  存在本机 `tavotto.ui` 的 `theme`（与侧栏、网格同一份界面偏好）；写入口只有 `uiStore.setTheme`，落到 `<html>` 上的只有
  `lib/theme.applyTheme`（system = 不挂 `data-theme`，交给媒体查询，系统切外观当场跟着变；light / dark = 挂上）。首帧之前的落点是
  `index.html` `<head>` 里一段同步内联脚本（入口是延迟执行的 module，等它就晚了一帧）：读同一个 `tavotto.ui`、只认 light / dark、存储抛错就不挂；
  它与 uiStore + `applyTheme` 的读法由 `lib/themeBoot.test` 拿原文逐例对拍。入口在 React 挂载之前再调一次 `applyTheme` 对账。没有 CSP 拦内联脚本（Tauri `security.csp` 为 null，后端不发 CSP）——将来加 CSP 要给这段脚本放 hash。「界面看起来不对？」那颗重置**不动外观**。/try 与 Codex 画布没有这个设置，跟随系统。
- **值表**（暗色）：暖黑曜桌面 `#171614` < 画布灰 `#1c1b18` < 面板 `#23221f` < surface-2 `#292824`；可编辑框 `#2e2c28` / hover `#34322d`（暗底上「深一级」是更亮一级）；
  墨 `#efeee9` / ink-2 `#c5c2b9` / ink-3 `#9d9a90` / faint `#6c6961`；控件边界 `#7d7a72`；accent 就是品牌蓝 `#5a92e5`（暗底上它本身就够 4.5:1）、浅底 `#1d2a3d`；
  锚点 danger `#ef6e55` · warn `#d9a23a` · ok `#4fb37a`，`-content` 改成锚点 70% 混**白**；语法色七档提亮一档、comment 仍 = ink-3；thumb `#3c3a35`；
  shadow 纯黑、shadow-edge 白。
- **纸不变**：`--color-paper` / `--color-paper-ink` 不在暗色表里。画布上的页面、图、图的缩略图底是印刷品，**不反相、不变暗**；暗色只改它周围的界面。
  界面画在纸上的东西用纸上的墨（网格、透明棋盘格、运行时占位框、文字框的占位），世界层里没写颜色的字继承 paper-ink。
  二 / 三级的纸上墨是 `paper-ink-2` / `paper-ink-3`（paper-ink 的 80% / 65%，画布 / 版本缩略图里的文字框与标注线）——纸上不写界面的
  `ink-2` / `ink-3` / `ink-faint`（暗色里变浅，落在白纸上 1.8 / 2.8:1）；`foundation.test`「纸上的东西用纸上的墨」按 AST 认纸面子树。
  透明页面的棋盘格是**不透明**的纸色：深格 `--color-paper-checker` = paper-ink 6% 混进纸（不是混进 transparent），
  页面那一层自己就是底，半透明的格子会透出近黑的画布、成了黑白棋盘（Codex P2）；网格线这类半透明的纸上墨只能压在不透明的纸 / 棋盘格上。
  纸盒里没有图可画时（运行时图没跑过）那块不是纸，底用 `surface-2`。
  运行时图的占位框（`data-runtime-placeholder`）自己是一张小纸片：底 `bg-paper-tint`（paper-ink 3% 混进纸，**不透明**），字 `paper-ink-2` / `paper-ink-3`（合成后 ≥4.5:1）——拖到页面外落在暗色画布上也不是深字压深底；`paper-ink` 不当底（`bg-paper-ink/N` 会透出画布，`foundation.test` 拦）。
  快速编辑没有页面：当前那张图底下垫一张与它同框的纸（`data-fast-edit-paper`），透明底的图也不落在深色画布上。
  直接坐在纸上的界面（空画布的起步提示）垫 `bg-paper-chrome`：浅色里透明（字照旧落在纸上），暗色里是面板色——浅色的字不落在白纸上
  （真浏览器在暗色下跑 `e2e/a11y` 的自算对比度尺子量出来的那一处）。
  画布选择框 `sel` 两套同值（对纸白与两种画布灰都 ≥3:1）。
- **对比度**：浅色里断言过的每一对字 / 底（要读的字 ≥4.5、焦点环与控件边界 ≥3、状态色、语法色、field 上的字、selected 上的字……）在暗色里**逐条再断言一遍**，
  外加纸上的线与字、thumb 上的字、文字选区上的字。量的是合成后的颜色。
- **文字选区**（`::selection`）：底是 accent 28%，**选中的字一律换成 `ink`**——保留原色的话 `ink-3` 的说明 / 元数据落在选区上只剩
  3.65:1（浅色面板）/ 3.70:1（暗色面板），任何不透明度都救不回所有底色（Codex P2）。ink 落在合成后的选区上浅色最低 10.55、暗色最低 6.63；
  画布上改字的那块（`canvas/TextView`）坐在文档的底上，不一定是白纸（页面底色、文字框底色都由用户定）：半透明 tint 叠在用户的底上，
  深底换 paper-ink 看不见、中灰上配哪种纸墨都不到 4.5:1（Codex P2 两轮，#7d7d7d 上 3.95）。所以纸上的选区**自己定不透明的底**：
  `--color-paper-selection`（sel 35% 混进纸）配 `paper-ink`、`--color-paper-selection-deep`（sel 50% 混进 paper-ink）配 `paper`，两套主题同值，
  字对选区底恒为 11.4 / 8.2:1；`lib/canvasSelection` 按实际的底（文字框底色 → 页面底色 → 纸）挑同深浅的那块，与底拉不开 1.3:1 时换另一块。
  `tokenContrast.test` 扫 0–255 灰阶 + accent + 深 / 浅页面色，两套主题都断言字 ≥4.5:1、选区与底 ≥1.3:1。编辑态占位按底的深浅取纸墨 65%。
  `tokenContrast.test` 读 `::selection` 实际写的字色，合成到每一种能选字的底（面板 / 桌面 / 画布灰 / surface-2 / field / field-hover / thumb，外加纸）上断言 ≥4.5:1，
  并要求选区底与原底至少拉开 1.3:1。
- **桌面壳**：Tauri 窗口不设 `theme`，标题栏本来就跟随系统外观；壳自带的启动 / 出错 / 远程连接页各加一段 `prefers-color-scheme: dark`。
  用户在应用里选了与系统相反的外观时，原生标题栏不跟（要给窗口加 `set_theme` 权限与一条桌面桥，ACL 三处同步——留到下一期）。

## 计数芯片：数量的写法只有一种（2026-10-16）
- **`ui/CountChip`**：「N 项要改 / N 项留意 / N 条建议」这类**数量摘要**一律是它——26 高（`size="sm"` 24 高，窄处用）、全圆角、
  `surface-hover` 底、数字 tabular-nums；**颜色只在 6px 圆点上**（danger = 要改、warn = 留意，其余灰），字永远是 ink，
  「建议」永不染色。有 `onClick` 是按钮（可带 `pressed`），没有是只读 span；`lead` 换掉圆点（问题面板用等级记号），`hideLabel` 把文字留给读屏。
- 用在：导出对话框「检查」行（芯片 + 一个「在问题面板中查看」；范围「整个画布 / 仅此图」进 tooltip）、问题面板摘要条的等级开关、
  属性栏标题行的「N 个问题」、接入状态对话框顶部的「可编辑 / 待连接 / 仅版面」。**不再有整行红字、红底红字的胶囊、三种次级文字混排。**
- **清单每条一行**：「对象 · 属性 · 当前值 → 要求」，值用等宽数字，行尾一个动作（定位 / 修复）；先露 3 条，其余「还有 N 项 · 在问题面板中查看全部」。
  长说明（边界句「当前值实际略低，显示已四舍五入」）进 title / 技术详情，行内只留要求本身（`expectationHead`）。问题面板的组头只有一颗圆点带色；
  「全部修复」是 ghost 按钮，不是黑色实心胶囊。接入状态的行内只标异常项（可编辑由分组名与顶部芯片说了）。
