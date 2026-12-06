# ADR 0045：图内中文的字体回退链——汉字不再画成方框

日期：2026-09-06 · 状态：**Accepted**
相关：[0033 科学文本与字形回退](0033-scientific-text-and-font-fallback.md)（本 ADR **取代**其 §7 第 1 条）、
[0032 属性能力层](0032-typography-capability-layer.md)、[0030 统一检查](0030-validation-and-problem-navigation.md)。

## 裁决摘要

| 问题 | 裁决 |
|---|---|
| 图内文字（matplotlib）里的汉字 | 每段文字的族列表后面接一条**按平台探测**的中日韩尾巴，matplotlib 逐字形退过去（`overrides.cjk_fallback_tail()`） |
| 候选名单 | `overrides.CJK_FALLBACK_CANDIDATES`：macOS PingFang SC → Hiragino Sans GB → STHeiti → Heiti SC → Songti SC → Arial Unicode MS；Windows Microsoft YaHei → SimHei → DengXian → SimSun → KaiTi；Linux Noto Sans CJK SC → Source Han Sans → WenQuanYi → Noto Serif CJK SC → Droid Sans Fallback → AR PL UMing。本平台那组在前，其它平台的跟在后 |
| 进链的条件 | `findfont(fallback_to_default=False)` 真解析得到。**只有装了的才进链**，所以链上没有 matplotlib 会 warn "not found" 的名字 |
| 什么时候接 | **脚本跑完之后、采 baseline 之前**（`figsession.instrument_all()`）：逐个 Text 补（脚本给单个 Text 传的 `fontfamily=`、脚本整个覆盖掉的 `rcParams['font.family']` 都只有事后补才管用），再把 rcParams 补齐给之后才创建的文字（懒建的刻度标签、override 新加的标注）。**有 TeX 文字时不补 rcParams**（`text.usetex` 开着，或图上任何 Text 的 `get_usetex()` 为真）：TexManager 只认长度为 1 的 `font.family`，补了会退成 serif、TeX 文字度量变、零编辑导出的布局漂移（Celerite `sho.py`，2026-10-23）；同图 `usetex=False` 的文字仍逐个补；先补了、之后（native 两个屏障之间）才出现 TeX 文字的，`rebase()` 每个屏障重判并**撤回我们追加的那段**（记补前/补后的值，现值恰好等于补后才撤，脚本自己改的值不碰）；**native 里尾巴只存在于屏障内**：`release_barrier` 放行前撤回（放行被拒则留着），下一个屏障按当时有无 TeX 重新判定 |
| 「当前值」 | 用户 / 脚本设的族仍在最前，`get_fontfamily()[0]` 不变，manifest 与预检报的都是它；下拉里能钉住的中文字体与自动回退的候选是**同一张表** |
| 汉字由尾巴画出算不算「换了脸」 | **不算**（与画布侧 `glyphplan.substituted_chars` 同一个裁决）：那张脸对整台机器恒定、是唯一画得出它的，逐条挂建议只会训练用户忽略问题面板。值得说的是**由谁画的**：manifest 新增 `cjk_family` |
| `cjk-fallback-missing` 的主语 | **真正画出汉字的那张脸**（`cjk_family`，没有就是正文族）对出版规范 `cjk_fallback.accepted`。接手的脸在白名单里就不响；不在就报**那张脸**（`cjkFallbackUnaccepted`），不再说「会是方框」 |
| 字体来源 | ~~不变：本仓库不分发任何字体~~ → **§8（2026-12-05）修订**：候选仍全是系统自带或用户自装的；**系统中文字体画不全 GBK 范围内的字时**，缺的字由随包的 Noto Sans / Serif SC 补（系统字体在前、Noto 在最后） |
| 诊断开关 | `TAVOTTO_CJK_FALLBACK=0` 关掉中日韩尾巴（只留 DejaVu Sans）。测试用它造「一张中文字体都没有」的世界；不是产品设置 |

## 1. 背景：先量，再改

用户反馈第 3 条：「图内中文无法正常渲染」。实测（macOS，matplotlib 3.10.8）：

| 层 | 现象 | 结论 |
|---|---|---|
| ① matplotlib | `plt.title("中文标题")` 走完引擎，manifest 把四个字全列进 `glyphs_missing`；PDF 只嵌了 `DejaVuSans`；PNG 上「中」与「文」是**逐像素相同**的两张位图（同一个 .notdef 空心框）；matplotlib 自己 warn 了 `Glyph 20013 … missing from font(s) DejaVu Sans.`，那条只落在 worker 的 stderr 日志里 | **坏在这一层**。`FONT_FALLBACK_TAIL` 只有 DejaVu Sans，而且尾巴只在用户改字体时才接上——脚本原样创建的 Text 连 DejaVu 尾巴都没有 |
| ② 出版规范 / 预检 | `glyph-missing`（error）与 `cjk-fallback-missing`（warn）都响，此刻都是**对的**；但后者的判据是「正文族名在不在中日韩白名单里」，一旦回退链把字画出来了它仍然会说「导出 PDF 里会是方框」 | 回退链落地之后**会误报**，主语要改成真正画出汉字的那张脸 |
| ③ 画布文字（PyMuPDF） | 三个通用族的 `text_plan("中文标题")` 都是 `cjk` 层；导出的 PDF 嵌了 `Droid Sans Fallback Regular`，文本层读回原字符串 | **没坏**，一行没改 |
| ④ 前端 | `canvas_coverage.json` 把汉字判成 `cjk` 层；图内文字的预览是 matplotlib 出的 SVG（`svg.fonttype=path`），前端不自己排字 | **没坏**；只需认得 manifest 新字段 `cjk_family` 并镜像预检那条规则 |

顺带量到两条 matplotlib 机制，回退链的形状由它们决定：

* **尾巴必须在 `font.family`（Text 的族列表）里，放进 `font.sans-serif` 没用**。
  `_find_fonts_by_props` 对族列表里的每一项各解析出**一个**文件，通用族 `sans-serif`
  只会取 `font.sans-serif` 里得分最高的那一个——列表再长也只是一个候选池，不是回退链。
* **Type 42 嵌入 .ttc 没问题**（Hiragino Sans GB.ttc / Songti.ttc / STHEITI.ttf /
  Arial Unicode.ttf 四种都嵌成 Type0 子集，文本层读回 `中文标题 Ab`），而且尾巴对
  没有汉字的图**一个像素都不改**（拉丁图两种配置的 PNG 逐像素相同）。

## 2. 为什么推翻 ADR 0033 §7 第 1 条

那条的理由是「尾巴里不放平台相关的中文字体：同一份文档在两台机器上会画出不同的字，
比一条说得清楚的问题项更坏」。它成立的前提是用户会去下拉里选一个中文字体。实际
发生的是用户把「中文全是方框」当成产品不支持中文（反馈原话）——**一盏红灯没有替代
「字画出来」**。

两台机器画出不同的字这个代价仍然在，处理方式从「不做」改成「说出来 + 能钉住」：

* manifest 的 `cjk_family` 说得出这一台机器用的是哪张脸；
* 下拉里能选的中文字体与回退候选是同一张表，用户选中的正是自动回退本来会用的那张，
  写回脚本之后就跨机器确定了；
* 出版规范的白名单继续把关：期刊要求方正小标宋时，Hiragino 画出来的中文照样被报。

## 3. 明确没做的

1. ~~**不内置任何字体**（体积与许可证，ADR 0033 §6 原样保留）。没装任何中文字体的机器
   （Pyodide playground、没装 Noto CJK 的 Linux）行为退回改造前：逐字报 `glyph-missing`。~~ **§8（2026-12-05）修订**：没装任何中文字体的机器改用随包的 Noto SC；
   Pyodide playground 不在其内（没有字体目录），行为不变。
2. **画布文字不动**：它走 PyMuPDF 自带的 CJK 脸，本来就画得出。
3. **不区分简繁日韩的偏好**：候选按「简体优先、无衬线优先、系统自带优先」排一次，
   繁体 / 日文 / 韩文文字由链上第一张有那个字形的脸接住，不另设偏好。

## 4. 看护

* `tests/test_cjk_figure_text.py`：manifest / PDF 文本层 / PNG（「中」≠「文」）/ 预检四把尺子，
  加反向对照（关掉尾巴 ⇒ 「中」==「文」）与拉丁图像素不变；
* `tests/test_glyph_coverage_figure.py` 在 `TAVOTTO_CJK_FALLBACK=0` 下继续量「方框被报成问题」；
* `tests/golden/preflight_vectors.json` 新增 `cjk-drawn-by-accepted-fallback-face` /
  `cjk-drawn-by-unaccepted-fallback-face`，pytest 与 vitest 各跑一遍。

## 5. 补充（2026-09-28）：`FontProperties(fname=…)` 锁住的文字

用户反馈（Windows 截图）：改图助手把脚本的全局字体从 `fname="msyh.ttc"` 换成
`fname="times.ttf"`，数字与拉丁字母正常、汉字全是方框。实测：matplotlib 里 `fname`
一旦有值，族列表**整个被忽略**，`_find_fonts_by_props` 对链上每一项都解析回那一个
文件——§1 的回退尾巴接上了也不起作用。更坏的是 manifest 的 `face` / 缺字扫描只看族
列表，报成「中文由回退链画出、没有缺字」，问题面板对方框一盏灯不亮，下拉显示的是
一张根本没参与画字的中文脸；下拉里改字体也改不动它（fname 照样压着）。

| 问题 | 裁决 |
|---|---|
| fname 文字怎么接尾巴 | `overrides._release_font_file`（在 `ensure_text_fallback` 里，同一时刻、写回重放同一段代码）：读那个文件第 0 张脸的族名 / 字形 / 字重，字重归一成 normal / bold（≥600 为 bold）、字形归一成 normal / italic（Oblique 算 italic）——manifest 报的值必须落在「粗细」「字形」下拉的词表里；没注册的先 `addfont`，再按归一后的属性反查。以字体路径作键的缓存（`_FILE_FACE`、`manifest._FT_FONTS`）一律按 `overrides.font_file_key` 的（文件, 面）身份（绝对路径 + dev/ino/mtime/size + 面索引）认——matplotlib 3.11+ 的 `FontPath` 可以指向字体集里第 N 张脸，`fname=` 原样存着、渲染读那一张，转成普通字符串前先取 `font_face_index`，打开与反查验证都用这张脸（反查回同一个文件的另一张脸不算），相对 fname 换了 cwd 就是另一个文件。扩展名只认 `overrides.FONT_FILE_SUFFIXES`（含字体集 `.ttc` / `.otc`） |
| 放开时 `addfont` 了新字体 | 以 `fontManager` 为数据源的派生缓存（`_FONT_PRESENT`、`_CJK_TAIL`、`_FILE_FACE`、`manifest.installed_font_families`）只有一个失效点 `overrides.sync_font_caches`：注册表代次（对象 + 登记的脸数）变了就全部作废——脚本自己 `addfont`、native 会话两次 `plt.show()` 之间引入项目字体同样覆盖 |
| 什么时候不换 | 反查解析不回**同一个文件（或字节相同的拷贝）的第 0 张脸**时原样不动：同名不同版本、字重对不上的兄弟文件（同族有 Regular 的 Light 归一成 normal 后找回的是 Regular）都会换掉拉丁字的脸，宁可留着方框也不改正文 |
| 换不开时 manifest 怎么报 | `_resolved_font_paths(families, file)`：有 fname 就只报那一个文件——`face` 是它、缺的汉字进 `glyphs_missing`，不再按族列表说「画出来了」 |
| 提示词 | `ai_prompt_pack.V1` 的 `rule_fonts`（`ai_bridge._build_prompt` 第 4 条）：字体用族名设，不用 fname |

看护：`tests/test_cjk_figure_text.py` 的 `test_fname_*` 两条（worker 端到端 + 拉丁字换前换后 PNG 逐字节相同 / 字节相同拷贝 / Oblique·Light·Black 归一后仍同一文件 / 同族有 Regular 的 Light 不换 / 相对 fname 换 cwd / `.otc` 字体集 / FontPath 第 N 张脸（mpl ≥ 3.11 真实覆盖）/ addfont 后派生缓存失效 / 换不开时照实报缺字）。

## 6. 补充（2026-10-31）：中文与英文字体选择

用户确认图内文字的「中文字体」「英文字体」两行，以及设置 › 样式的同一入口。
中文为自动时不增加 override，旧项目的族链与渲染不变：旧西文族或中文族均显示在
英文字体行，中文显示自动。显式中文字体按 Matplotlib 原生逐字缺字回退插在正文族后：
`[英文, 中文, …原有尾链]`。不修改字体文件、不派生字体、不拆分 Text。

**筛选判据**：中文非自动时，英文字体选项只列可以证明不会覆盖以下范围的族；一个族
所有注册字重 / 字形都检查，任何一面覆盖或读取失败则排除。判定读取 FreeType 字体的
Unicode cmap，按文件身份与面缓存，字体注册表代次和通用族 rcParams 变化使族集合失效。
通用族的候选脸都须合格。具体范围为 U+2E80–2FFF、3000–303F、3100–312F、
31A0–31EF、3400–4DBF、4E00–9FFF、F900–FAFF、FE30–FE4F、FF01–FF0F、
FF1A–FF20、FF3B–FF40、FF5B–FF60、FFE0–FFE6、20000–2EE5F、2F800–2FA1F、
30000–3347F；包含汉字、部首、注音、中文标点与全角符号。全角数字 U+FF10–FF19 与
全角拉丁字母 U+FF21–FF3A / FF41–FF5A 不排除，与数字、拉丁字母、°、μ 一同由
英文主族优先绘制。字符不做半角转换。范围保守覆盖部分未分配码位，避免未来扩展漏判。

不丢当前选择：已有正文族若不合格（或无法判断），保留原值并提示改选；在改选前
仍按原链绘制，中文字体可能不能接管。不能把这档称为已满足严格分配。选定中文族自身
缺某个字、或者英文族缺全角字母数字等字形时，仍依次落到后续族；没有覆盖就缺字。
数学公式 mathtext、usetex 不在本次严格字符分配范围，fname 未释放与 usetex 不提供
此控件。保留任意含汉字英文主族的分段方案另见 #1530。

图内覆盖使用 `fontfamily` 的 `{primary, fallback}` 原子值；`primary: null` 保留脚本
正文族。恢复自动时移除回退选择；没有正文覆盖时移除 override。热态和全量重放都基于
脚本原始链；旧字符串与列表语义不变。不存在的族保留名字并提示；旧 worker 不发能力
标记时不提供新选择，也不让样式发送新值。

ADR 0152 的文字编辑器仍以原字符串为权威，公式沿用既有 mathtext 规则，本次不改编辑
模型。ADR 0144 的可编辑 SVG 使用原字体族名，不嵌字体；接收端缺字体可能替换。PDF
由 worker 子集嵌入。macOS 用户自带 Matplotlib 3.10.8 的宋体 TTC 可能匹配 Black；
内置运行时 3.11.1 可识别多面，本次不改写系统字体。

## 7. 补充（2026-11-24）：公式与汉字同一行——分段排

§6 说 mathtext 不在范围；这条只补一件事：一行字里有成对的 `$`，matplotlib 把**整行**交给 mathtext，
`$` 外面的汉字也只用正文脸（`findfont(prop)`）画、没有逐字形回退，所以「浓度 ($\mu$mol/L)」在正文脸
是西文字体时画成方框（摸底 T-002；T-001 先让检查把它报出来）。

**裁决**：Tavotto 接手渲染的时段里，这样的行**按段排**（`engine/mixedtext.py`），与文字处理软件的混排
同一个思路——正文脸画不出、回退链画得出的中日韩字连成的段走普通文字（逐字形退到中文脸），含 `$…$`
的段原样交给 mathtext，共用一条基线。切点是渲染器的「量字」与「画字」两个入口
（`get_text_width_height_descent` / `draw_text`），所以排版、tight / constrained、命中框、各后端落笔
同一条路；只用 renderer 的公开协议，3.8–3.11 同一份。

| 问题 | 裁决 |
|---|---|
| 哪些行会切 | 同时满足：`ismath is True`（不碰 usetex）、行里有成对 `$`、`$` 外有中日韩字、其中至少一个正文脸没有而回退链有。其余原样交给 matplotlib，**字节不变**（PNG / PDF / SVG 两种看护） |
| 公式里的汉字 | 不切：归 mathtext 的字体集（`mathtext.fontset` / `mathtext.rm`）管，与原来一样 |
| 什么时候生效 | worker：`instrument_all` 定完图幅之后、采 baseline 之前武装；native：只在屏障内武装，`release_barrier` 放行前撤（与 §1 尾巴同一条纪律）——脚本自己的 `savefig` 拿到的仍是它在终端里会得到的那份 |
| 图幅 / 脚本 savefig 时的 tight 布局 | 按**不切**的度量算（`mixedtext.suspended()`）：那是原件那一刻的事实（ADR 0098），零编辑导出的图幅与原件一致；只有文字本身换成画得出的样子 |
| 缺字检查（T-001） | 武装时 `$` 外的中日韩字按普通文字对回退链判定（就是这么画的）；不武装时（浏览器演示、native 放行后）仍按 mathtext 的正文脸判定 |
| 度量缓存 | 武装 / 撤除时清 matplotlib 的文字度量缓存（键里没有「切不切」）：3.8–3.10 的全局 lru、3.11 的按渲染器 lru 都认 |
| 浏览器演示（Pyodide） | 带上模块但不武装：演示里的行为与 T-001 之前一致 |

**已知差别**：mathtext 的正文与普通文字的字距 / 字偶不完全一样，切开的行在段界处可能与「正文脸恰好有汉字
时 mathtext 整行排」差零点几个像素；比方框好，且只出现在原本就会画成方框的行上。

看护：`tests/test_mixed_math_cjk_runs.py`（切段规则、四种产物逐字节不变、PDF 文本层读回汉字（不武装时
读不回，尺子先验活）、0° / 90° / 30° 与三种对齐下 Agg 墨迹落在 `get_window_extent` 里）；
`tests/test_cjk_figure_text.py` 的 `test_mathtext_mixed_cjk_*`（manifest 与 PDF 说同一件事）。

## 8. 修订（2026-12-05）：本机没有任何中文字体时，用随包的 Noto Sans / Serif SC

**起因**：给数据出图写测试时发现 CI 的 Linux runner 没有中文字体，生成脚本 savefig 报 `Glyph … missing from font(s) Liberation Serif`；
调查（只读 + 复现，三份合成表 × 三种环境）证实：**干净 Linux / 没装中文字体的 Windows 英文版上，横轴刻度、轴标题、图例里的中文全是方框**——
预览缩略图、创建可编辑图后的预览、导出的 PDF（文本层是对的，嵌入的是 LastResort 方框字体）、PNG 一样；有系统中文字体的 macOS / Windows 中文版不受影响。
维护者 2026-12-05 拍板「做 A 和做 B」；本节是 B，A（数据页的一句话、候选名补全）见 ADR 0178 同日修订。

**2026-12-06 修订（#2617 评审与 CI）**：第一版写成「系统候选装了**任意一张**就不注册随包字体」，这个判据量错了对象——量的应当是**这些字体能不能画出用户的字**，不是装没装。只装了一张缺字的中文字体（日文 Yu Gothic、韩文 Malgun Gothic、不全的 Droid Sans Fallback）的机器，简体字照样成方框，而且 PDF 里仍能复制出这几个字（文本层是对的，画的是 .notdef），只看文本提取会判成通过。下表按修订后的做法写；旧表述已划掉的不再保留。

| 问题 | 裁决 |
|---|---|
| 原决定 | §3 第 1 条与「字体来源」：本仓库不给 matplotlib 分发字体；批准字体（ADR 0060）只给画布文字的 RenderCore 用（ADR 0072）。 |
| 为什么现在改 | 原决定的代价落在「没装中文字体的机器」上：用户看到方框、产品只能报一盏红灯（`glyph-missing`），与本 ADR §2 同一个判断——**红灯不能替代「字画出来」**。随包的 Noto Sans / Serif SC 本来就在每个安装包里（体积已计入，**本次不新增任何字节**）。 |
| 改成什么 | `overrides.cjk_fallback_tail()` = **系统候选在前，随包的 `Noto Sans SC`、`Noto Serif SC` 在最后**（matplotlib 逐字形回退：系统字体画得出的字保持原样，只有它缺的字才由 Noto 接手）。**要不要注册随包字体由覆盖闸门定**（下一行），每进程只定一次。 |
| 覆盖闸门 | `overrides._decide_bundled(system)`：已装的系统候选字体的字符映射**合起来**，能不能画全「随包 Noto 画得出且在 GBK 范围内」的全部字符（GB 2312 的 6763 个汉字、全角标点与符号、GBK 扩展，取 Python 自带的 `gbk` 编码表，不另存名单）。**画得全 → 什么都不注册**（行为、输出、manifest 与没有随包字体时逐字相同）；**画不全或一张都没有 → 注册并追加**。判定发生在第一次读字体注册表之前（`ensure_bundled_cjk`，`font_installed` / `installed_font_families` / `instrument_all` 都先经它），所以同一台机器上预览、写回、还原、导出看到的是同一条链、同一份 `font_families`。选 GBK 而不是「随包字体的全部字」：后者在 Windows 的微软雅黑 + 宋体上也会因为几个生僻码位而翻成「画不全」，让大多数 Windows 机器白白多注册两个族；GBK 以内是用户真会写的字，以外的生僻字仍然会是方框，由 `glyphs_missing` 照常报（实测本机 macOS：系统字体并集缺 0 个随包字符，闸门判「画得全」，与 main 逐字相同）。 |
| 范围 | **worker 的回退尾巴整体**，不只是数据出图脚本：尾巴本来就是 worker 给**每段**图内文字接的（§1），一处改动让数据出图的预览 / 编辑器 / 导出 PDF·PNG 与**用户自己脚本**里的中文一起被兜住；生成脚本与公共模块一个字没改（`PINNED_RUNTIME_NAME` 不变）。只做数据出图脚本的替代方案要往每个生成脚本的 `pick_fonts` 里塞字体目录查找，脚本脱离 Tavotto 运行时仍用不上字体，改动面更大、收益更小，所以不取。 |
| 字体怎么找到 | worker 是用户解释器里的子进程，`tavotto.rendercore` 不一定能 import；`overrides.py` 按**自己的位置**找：`<包>/resources/fonts/`（`TAVOTTO_FONTS_DIR` 排他覆盖，与 `rendercore.fonts.fonts_dir()` 同名同义，worker 继承父进程环境）与 `<包>/rendercore/fonts_allowlist.json`。源码树 / wheel / PyInstaller 冻结产物（`_MEIPASS/tavotto/`，`tavotto.spec` 的 datas 已含这两处）布局一致。 |
| 只认批准字节 | 照 ADR 0060 规则 1：逐张核 `allowlist` 里的 sha256，**字节不符不注册**；常规与粗体两个字重缺一个就整族不用（轴标题是粗体，不让粗体悄悄落到别的脸上）。目录缺失 / allowlist 读不到 = 静默退回改动前的行为，不报错。 |
| 衬线配衬线 | 正文第一个画得出的族是衬线（通用族 `serif`；具体字体看 OS/2 的 PANOSE，字体没填就按名字，`overrides._is_serif_family`）时 `Noto Serif SC` 排在 `Noto Sans SC` 前，否则相反。数据出图默认是衬线西文，所以默认配 Noto Serif SC。 |
| 诊断开关 | `TAVOTTO_CJK_FALLBACK=0` 含义不变且更强：**不要任何中文回退**（系统与随包都不要），既有「方框被报成问题」那族用例照旧有效。 |
| 代价 | 每个 worker 一次：读随包字体与已装系统候选的 cmap 做闸门判定（本机 macOS 实测约 0.13 s，含判定本身）；判成「画不全」时再核 4 个字体文件的 sha256 + `addfont`。注册后 manifest 的 `font_families` 里多出这两个族、`font_fallback_tail` 多两项；图内文字本身没有汉字时 PNG / PDF / 转路径的 SVG 与没有随包字体时**逐字节相同**，唯一的差别是「保留文字」SVG（`svg.fonttype=none`）的 `font-family` 列表末尾多 `'Noto Sans SC', 'Noto Serif SC'`（排在 `sans-serif` 之后，CSS 里通用族之后的名字轮不到，不改变任何字怎么画）。 |
| 预检 | 随包字体画出汉字时，manifest 的 `cjk_family` 报 `Noto Sans SC` / `Noto Serif SC`。出版规范 `cjk_fallback.accepted`（`lab-publication-v1`）里有 `Noto Sans CJK SC` / `Noto Serif CJK SC` 而**没有**这两个 SC 子集的名字，所以 `required` 的规范下预检给一条 `cjk-fallback-missing`（warn，文案键 `cjkFallbackUnaccepted`，说的是那张脸：「含中日韩字符的文字由 Noto Serif SC 画出（正文字体 STIXGeneral），它不在规范接受的中文字体里」，实测）。这比改动前的 `glyph-missing`（error）+ `cjk-fallback-missing`（warn）少、且说的是事实；**不改规范数据，也不把它说成合规**。要不要把这两个名字加进白名单留给维护者（同一份字体设计，见下）。 |

**实测：子集覆盖**（`fonts_allowlist.json` 登记的四张脸，FT2Font 字符映射；GB2312 一级 3755 字是常用字表的实测代理，「通用规范汉字一级字表 3500」本机没有逐字表）：

| 脸 | GB2312 一级 | GB2312 二级 | 假名 | 全角 FF01–FF5E | CJK 标点 3000–303F | CJK 基本区 | 扩展 A | 繁体样本 23 | 韩文音节 |
|---|---|---|---|---|---|---|---|---|---|
| Noto Sans SC Regular / Bold | 3755 / 3755 | 3008 / 3008 | 176 / 176 | 94 / 94 | 64 / 64 | 20976 / 20992 | 6582 / 6592 | 23 / 23 | **0 / 11172** |
| Noto Serif SC Regular / Bold | 3755 / 3755 | 3008 / 3008 | 176 / 176 | 94 / 94 | 64 / 64 | 20971 / 20992 | 6582 / 6592 | 23 / 23 | **0 / 11172** |

四张脸都有 °μ±×≤≥≈→Å℃‰α。**韩文完全没有**，基本区缺的 16 / 21 个码位与扩展 A 缺的 10 个是生僻码位：这些字仍然会是方框，由 `manifest.glyphs_missing` / 预检 `glyph-missing` 照常报，数据页那一句话（ADR 0178 同日修订）兜住这种情况。

**不解决的事**
1. 导出的 `.py` 拿到别的机器单独运行时没有这套字体：脚本里写的是族名（ADR 0171 的 `_font_to(obj, chain, family)` 还会把本机探测到的尾巴字面写进去，系统字体如此、随包的 Noto 也如此），那台机器上 matplotlib 会报 `findfont: Font family 'Noto Sans SC' not found` 并退回别的字体。这与 PingFang SC 等系统字体名写进脚本的既有行为同类，本次不另设机制。
2. 韩文、生僻汉字（见上）。只装了韩文字体的机器上，韩文由它自己画，简体由 Noto 补；两边都没有的字仍是方框。
8. matplotlib ≤ 3.10 默认的 `pdf.fonttype=3` 下，Type 3 字体里的汉字没有 ToUnicode 映射，PDF 文本层读不回（字是画了的）；Tavotto 导出用 `fonttype=42`（`figsession.EXPORT_FONTTYPE`），不受影响，用户自己脚本里 `savefig` 的 Type 3 PDF 会遇到。（CI 上 3.10 的 `matplotlib` 就是这样发现测试不能靠文本提取。）
3. SVG 导出（`svg.fonttype: none`）保留文本、不嵌字体：能否显示成汉字取决于打开它的那台机器，与改动前相同。
4. Pyodide playground 没有字体目录，行为不变。
6. **公式里面的汉字**（`$x_{对照}$`、`$\mathrm{浓度}$`）：归 mathtext 的字体集（`mathtext.fontset`），不走回退链，**有无系统字体都是 `¤¤`**（实测，系统字体机器上同样），且 `manifest.missing_glyphs` 跳过 `$…$` 片段、不报缺字（既有行为，§7）。公式**外**的汉字（`浓度 ($\mu$mol/L)`）由 §7 的分段排接住。
7. 斜体中文：随包字体没有斜体脸，matplotlib 在同族内退成正体显示，**不是方框**（实测，常规 / 粗体 / 粗斜体都正常）。
5. 打包层面：wheel（`[tool.hatch.build] artifacts`）与 PyInstaller（`resources/` datas、缺字体拒绝打包）本来就带这批字体，且 `rendercore/fonts_allowlist.json` 已在 datas 里；`overrides.py` 在 `tavotto.spec` 的 worker 源码清单里。**macOS / Windows 冻结产物里 worker 的 `__file__` 相对路径是否真能走到字体目录，本机无法验证**（本机只验证了源码树布局），列为未验证项，发版前由冒烟（`smoke_app.py` 真启动真渲染）与 Windows Lab 补。

看护：`tests/test_cjk_bundled_fonts.py`（剥掉系统字体的 worker 子进程，系统中文字体是 fontTools 从 Noto 切出来改名的**封闭假字体**：无系统字体 / 缺字的系统字体 / 画得全的系统字体三个世界；**逐字**断言由哪张字体文件画、glyph id 不是 .notdef，**不靠文本提取**；系统字体优先于 Noto 的顺序、画得全时不注册且与无随包目录逐字相同、无汉字的图 PNG / PDF / SVG 逐字节不变、注册表读取顺序无关、子集外的字仍报缺、字节被改的字体不注册、目录缺失退回旧行为、`TAVOTTO_CJK_FALLBACK=0`、族名 / 环境变量与字体政策同源）；`tests/test_ai_data_cjk_glyphs.py`（数据出图端到端，含「没有随包字体 = 改动前的世界」的反证）。
