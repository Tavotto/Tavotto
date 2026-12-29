# 属性能力层与 Typography 控件（2026-09-01，ADR 0032）

> 原文出自 `web/AGENTS.md`「属性能力层与 Typography 控件（2026-09-01，ADR 0032）」（2026-09-17 指导文档治理时迁出，正文逐字未改）。
> 这里是这一主题规则的**唯一全文**；`web/AGENTS.md` 只留速查行。改规则改这里，并同步那一行。
> 看护用例（`web/AGENTS.md` 那一行原「看护」格，2026-10-23 迁入；速查表不再列用例，加用例改这里）：`lib/pagePtLens.test.ts`、`inspector/pagePtInspector.test.tsx`、`lib/typography.test.ts`、`typographyAdapter.test.tsx`、`lib/canvasTextFont.test.ts`、`tests/test_typography_families.py`
> `web/AGENTS.md`「必守要点」压缩前原文（2026-10-24，与正文同等有效）：不许按对象类型 switch 写属性；值四档不压扁；`propertyPathOf` 唯一；图内 pt 量按页面值进出、换算只在 `pagePtLens`（ADR 0082）

<!-- agents-route
sheet: web/AGENTS.md
order: 80
改到: `lib/typography.ts`、`typographyAdapter.ts`、`TypographyControls.tsx`、`lib/glyphPlan.ts`、图内 pt 量的写入器
主题: 属性能力层与 Typography 控件 → `typography-capability-layer.md`
必守要点: 不许按对象类型 switch 写属性；值四档不压扁；`propertyPathOf` 唯一；图内 pt 量换算只在 `pagePtLens`
-->

完整版在 `docs/adr/0032-typography-capability-layer.md`，改动前先读。
**「一段文字长什么样」只有一套词汇**：

```text
lib/typography.ts          规范属性名 · 取值语义 · 能力表 · property path · 校验
  → components/inspector/typographyAdapter.ts
       useFigureTypography（能力问 manifest，写 setOverride(s)）
       useCanvasTypography（能力看 TextObject 字段，写 updateObjects）
  → components/inspector/controls/TypographyControls.tsx（一份控件）
       属性页图内文字 / 图内批量 / 画布标注 / 浮动工具条 —— 四个入口
```

* **不许在组件里按对象类型 switch 着写属性。** 要新属性就加进
  `TYPOGRAPHY_PROPS`，三张表（支持 / path / 校验）一起改；在第二个组件里抄
  一份换算就是埋一次分叉——`ContextBar` 的文字快捷编辑以前正是那样，
  没有斜体、没有字体、`o.bold = !o.bold` 与属性页的 `!bold` 在多选下算出不同
  的结果。
* **值有四档，一档都不许压扁**：`uniform` / `mixed` / `inherit` / `unsupported`。
  字号 mixed 画成 9 pt、字体 inherit 画成一次显式设置，都是数据损坏级的误导。
* **能力有两层**：静态支持表只答「值不值得问引擎」，图内真正能改什么由
  manifest 的 `editable` 说了算。
* **property path 只有 `propertyPathOf(kind, prop)` 一份**：检查报的字段名、
  控件挂的 `data-prop`、`issueFocus` 查的选择器同源。`TEXT_BAR_PROPS`
  （「平铺列表要让出哪几条」）**从这张表算出来，不手抄**。
* **画布文字的字体族是闭集**（`serif` / `sans-serif` / `monospace`），与
  `pdfbackend.CANVAS_TEXT_FAMILIES` 严格同源（顺序也比）。合成跑在没有
  matplotlib 的 Flask 进程里，画得出来的就是批准字体集合里的 Liberation 三族
  （ADR 0060 / 0072）；摆一个画不出来的选项 = 静默替换。`TextObject.fontFamily` 是**可选字段**，缺席 = 没设过
  = 继承默认族，回到默认值时**删字段**。
* **写入**：invalid 输入不开事务、不 commit、不进历史，校验**不 clamp**；
  连续输入合并成一条历史，且 `write()` **自己会开一轮**——打字那条路没有
  `onScrubStart`。
* **字形归属与科学文本（ADR 0033）**：`lib/glyphPlan.ts` 回答「这个字符导出
  后由哪张脸画、会不会是方框」，判据是**生成的覆盖表**（`@glyphcoverage`
  别名，与 `src/tavotto/glyphplan.py` 严格同源）——**不是浏览器自己的字体
  栈**。拿浏览器画得出当判据的结果正是「预览好好的、导出上是个方框」。
  `TextObject.interpretation` 两档（`auto` 默认 / `scientific`），合成只生成
  渲染表示，**raw text 一个字符不改**；`scientific` 的代价是 PDF 文本层里的
  `⁵` 变成 `5`，所以它必须由用户明确选。缺字形与「换了脸」是**两条规则、
  两句话**（`glyph-missing` / `glyph-substituted`）。
* **图内以 pt 计的量按页面上的实际大小进出**（ADR 0082）：显示 = 脚本值 × `panelScale`、
  输入是页面值、写 override 前换回脚本值，换算只在 `lib/stylePresets.pagePtLens` 一处，
  装在写入器里（`useTextStyleAdapter` / `useElementWriter` / `useTickAxisAdapter` /
  `FieldRow` / `BatchFieldRow` / `QuickEdit`）——控件拿到的已经是页面值，界面代码不许
  import `panelScale` / `toPageValue` / `toScriptValue`（AST 看护）。局部预览拿换回去的脚本值
  （与 override 同一个数）。两位小数、`toFixed`（与问题面板的 `eff.toFixed(2)` 同一种取整）。
  上下界约束的是脚本值，换到页面上显示与钳位。画布标注的 `sizePt` 本来就是页面 pt，不换算。
* 装不上的字体：`manifest` 的 `options_unavailable` → 界面**保留名字 +
  warning**，绝不换掉再改文档。本机表（`font_families`）里有的名字**不算**不可用——撤标记只在
  `withMachineFamilies` 一处，属性页（`unavailableOptions` 读并过的字段）与设置 › 样式页同一口径；
  引擎侧文字与刻度的字体族字段同一条判据（`font_installed`，画不出才标）。
* 图内中文（ADR 0045）：引擎给每段文字接了本机的中日韩回退链，manifest 用
  `cjk_family` 报是哪张脸画的；预检 `cjk-fallback-missing` 的主语是它（不是正文
  族名），`preflight.ts` 与 Python 侧同源，golden 向量看护。系统中文字体画不全的机器
  （一张都没有、或只有缺字的那几张），缺的字由随包的 Noto Sans / Serif SC 补（ADR 0045 §8，排在系统字体之后），那些字的 `cjk_family` 是这两个名字；规范 `accepted` 里没有它们就是一条 warn。
* 看护：`lib/pagePtLens.test.ts` / `components/inspector/pagePtInspector.test.tsx` / `lib/typography.test.ts` / `components/inspector/typographyAdapter.test.tsx`
  / `lib/canvasTextFont.test.ts` / `TextSection.test.tsx` / `textStyleBar.test.tsx`
  / `canvas/TextView.test.tsx` / `canvas/contextBar.test.tsx`；Python 侧
  `tests/test_typography_families.py`。

## 速查表原要点（2026-09-25 迁入，#608）

`web/AGENTS.md` 那一行的「必守要点」从这天起只留索引（Codex 自动拼接的 32 KiB 上限，#608）。
下面是当时写在那一格、而本文上面没有逐字出现的要点，原文照搬、一字未改；
它们与上文同等有效，改规则时一并改这里。

- 不许按对象类型 switch 写属性
- 值四档不压扁
- `propertyPathOf` 唯一
- 画布字体族闭集与后端同源
- invalid 输入不开事务不 clamp
- 字形归属读生成的覆盖表不读浏览器字体栈
- **本机字体带同族脸**（ADR 0169 修订）：`sourceFont` 与 `cjk` 的 `siblings` 由 `lib/fontCatalog` 写入，预览栈按片段经 `previewStackOf` 取，判据与顺序同导出；B / I 永远可按，同族没有的粗斜由浏览器与导出模拟。字体行用 `ui/SearchSelect`，不用 `Select`。
- **画布文字可带原图字体的身份 `sourceFont`**（ADR 0164）：闭集三族不变，`fontFamily` 继续当回退族；`sourceFont`（名字 + 文件 sha256 + 面序号 + 粗斜，
  可选，缺席 = 现状逐字不变）的形状只在 `lib/sourceFont.ts`（↔ 后端 `sourcefont.parse_source_font`，共用向量），取值入口只有
  `sourceFontFromElement(el)`（图内文字 manifest 的 `face_src` / `cjk_src`，「复制为标注」用它：整段换算在 `lib/figureTextCopy.ts`，字号只走 `pagePtLens`，ADR 0163）。写入层 `writeCanvasText`：改字体族 / 粗细 / 斜体
  = 换脸 → 清 `sourceFont`；选它自己的名字 = 不改。本机状态与预览字体只经 `lib/sourceFontCache.ts`（问 `/api/source-fonts/status`，`ok` 才取字节、
  `FontFace` 以身份派生的族名注册；**全前端唯一加载字体字节的地方**，`test_font_provenance.py` 钉）；不可用时属性页用既有 `options_unavailable`
  机制（名字保留 + 字体缺失 warning）、预检 `source-font-unavailable`（事实由 spec 的 `source_font_missing` 带入，两个求值器同源）。
  playground / 旧后端没有这组端点 → `unsupported`，退批准族并提示。
- **图表预览的 `<text>` 用 matplotlib 自带字体**：图表文档的预览 SVG 保留文字，字体链里的 DejaVu / STIX / cm 由 `registerFigureFonts`（`lib/sourceFontCache`）按 `/api/source-fonts/matplotlib/<文件名>` 登记为惰性 `FontFace`（浏览器用到才取，`swap`），让编辑态与画布、导出的字宽一致。不改 SVG 本身。
- **画布文字的排向 `writingMode`**（ADR 0163「横排 / 竖排」）：`TextObject.writingMode?: 'vertical'`，缺席 = 横排、回到横排删字段；`TYPOGRAPHY_PROPS` 的 `writingMode`
  只画布文字支持（三张表一起改，图内文字 `kind_unsupported`）。控件是属性页与浮动工具条各一个「横排 / 竖排」两段（`writingModeItems` 一份选项）。写入层 `writeCanvasText`
  切换时对调 w / h（左上角不动）：竖排的 `h` 是行长、`w` 由 `TextView` 量列数写回（右边缘不动）。折行 / 对齐 / 同源见 ADR 0163 与 `same-origin-pairs.md` 的竖排一行。
  横排标注的框原本贴着字时，改字 / 字号后框跟着字变，用户拉宽的不跟（ADR 0163 第 4 条补充，`textFit.measureLabel`；看护 `web/e2e/label-follows-text.spec.ts`）。
