# ADR 0029：Style / Spec / Export 三层 —— 规范进项目要带着快照，最小字号只留一个数

状态：**Accepted**
日期：2026-08-29
相关：[0006 Codex MCP 与出版规范](0006-codex-mcp-app-and-publication-profile.md)（8.5 / 8.0 两档阈值的出处，本 ADR **修订其中一条**）、
[0023 文档落盘权威](0023-document-persistence-authority.md)（快照落盘走同一条原子写）、
[0028 原图输出规格](0028-original-output-spec.md)（同一条纪律的另一面：「按原图」是一句有定义的话）、
本轨道文档 [`docs/implementation/product-ux-reliability/`](../implementation/product-ux-reliability/STATUS.md)。

## 裁决摘要

| 问题 | 裁决 |
|---|---|
| 三层边界 | **Style** = 图长什么样（应用到图 = 可撤销的文档修改）；**Spec** = 图要满足什么（只检查，不改图）；**Export** = 文件怎么生成（PPI / 格式 / 路径）。三层各有唯一出处 |
| 全局清单存哪 | 用户数据目录 `<data_dir>/profiles/{styles,specs}.json`（`engine/config.data_dir()`），**不在安装目录**。原子写、版本化、损坏回退内置 |
| 谁管磁盘 | `engine/profilestore.py` 一处。React 组件里没有 fetch，更没有磁盘格式的知识 |
| 「任意 id → 规范」 | 后端只有 `profilestore.resolve_spec()`；`engine/profiles.load()` 仍然只读内置那份 canonical JSON（避免 profiles ↔ profilestore 循环 import） |
| 项目里存什么 | **绑定 + 当时生效的规则全文快照**（`CanvasData.profile.snapshot`），外加 `snapshotVersion` 与用户是否选了跟随 |
| 默认优先级 | **项目结果稳定 > 规范自动升级**。有快照就按快照；全局后来变了，界面提示「有新版可同步」，由用户明确确认（那一步进文档历史） |
| 「有没有新版」的判据 | **内容不等**，不是版本号 |
| 最小字号 | 默认规范只留**一个数：8 pt**，删掉的是比它更严的那条。2026-10-26 起下限**含等号**（`eff < floor` 才算违规，正好 8.0 通过），见 §6b |
| 界面上的身份 | 默认视图只出现自然名称（「默认规范」/「默认样式」）；id 与版本进技术详情、导入冲突与迁移 |
| 内置 | 只读。改内置的出口是**复制一份**，不是一个点了没反应的保存按钮 |
| 内置样式 | 从默认规范**派生**，不是第二份数字 |
| 默认输出 PPI | **不进 Style**。PPI 归 Export，"规范推荐多少"已经在 Spec 里 |

---

## 1. 背景：一件事有三个半出处

改造前这三层是混在一起的：

| 层 | 在哪 | 问题 |
|---|---|---|
| Spec | `src/tavotto/profiles/publication.json` | 只有内置两条，用户加不了；文档里只存 `{id, journal}` |
| Style | `<data_dir>/layouts/_styles.json`，`GET/POST/DELETE /api/styles` | 与用户的画布文件同目录（于是要一张 `RESERVED_DOCUMENT_FILENAMES` 表把它从「打开画布」里挡掉）；没有 schema 版本、没有 revision、不能导入导出 |
| Export | `web/src/lib/exportDefaults.ts`（localStorage） | 换台电脑就没了 |

而最小字号有**三个数**：`min_effective_font_size_pt: 8.5`、
`absolute_min_font_size_pt: 8.0`、`legend_policy.min_font_size_pt: 8.5`，
外加两个求值器里各自写死的兜底 `_num_or(..., 8.5)`。

## 2. 裁决一：项目里存快照，默认「项目结果稳定」

改造前文档只存 `profile.id`，注释写着「规范升级后旧文档自动跟新规则走，而不是
把一份过期的规则冻在布局文件里」。那个判断在**规范只会变严**的世界里成立；
一旦规范可以由用户自己改（本阶段做的正是这件事），它的代价变成：

> 改一次全局规范，上个月定稿、已经投出去的图，体检结论换了一套。
> 用户没有任何办法知道结论为什么变了，也没有办法要回原来那一套。

所以默认反过来：**文档里带着当时那份规则的全文**。

```jsonc
"profile": {
  "id": "lab-publication-v1",
  "snapshot": { /* 规则全文 */ },
  "snapshotVersion": "1.1.0",
  "follow": true            // 用户明确选了跟随全局时才写这个字段
}
```

三个字段全部**可选**，磁盘 schema 一个字节没升版：老文档没有它们 = 从没绑过
快照 = 按 id 去全局取现值（这正是「未显式保存的旧默认迁移到新规则」）。

**「有没有新版」的判据是内容不等，不是版本号。** 版本号是人写的，谁都可能
忘了改；而用户在意的从来是"判据变没变"。看护用例两条对称：版本号没动而规则
改了 → 提示；版本号跳了而规则一个字没改 → 不打扰。

**全局那份被删了 ≠ 这个项目没有规范。** 快照还在，照常检查，界面另说一句话
（`globalMissing`）——与 ADR 0028 的 `stale` 是同一条纪律。

**`follow` 是"这个项目对规范更新的姿态"，不是"这一套规范的属性"**：换一套规范
时它跟着走，不会被悄悄关掉。它只在用户明确表态为 `true` 时才写进文档——一个
恒为 `false` 的字段只会让每份文档变大、让 diff 里多一行没有信息的东西。
语义上"没选过"与"选了不跟随"行为相同，所以不给它第三档
（对比 `dpi_source` 的四档：那里三个取值的**行为**各不相同）。

## 3. 裁决二：最小字号统一为 8 pt

ADR 0006 定的是「8.5pt（严格下限）与 8.0pt（绝对下限，必须大于 8pt）」，
而规范文件自己的 `source` 里写着这条 8.5 的来历：

> 8.5 pt 严格下限为本项目补充（原文示例里有 8 pt 图例/刻度，这里从严）

也就是说，**那条规则比它想守护的规范更严**——课题组文档里本来就有 8 pt 的
图例与刻度，而 Tavotto 会把它们判成阻断项。本 ADR 删掉那一条：

```
min_effective_font_size_pt   8.5 → 8.0
legend_policy.min_font_size_pt  8.5 → 8.0
absolute_min_font_size_pt    8.0（不动）
```

**8 pt 那条边的语义一个字没改**：`eff <= floor` 仍然成立，正好 8.0 仍然不算过
（ADR 0006 的「必须大于 8pt」原样有效）。变的只是"比 8 pt 更严的那条规则"——
8.2 pt 从阻断项变成了通过。

`font-too-small` 与 `font-below-absolute-floor` **仍然是两条检查**：默认规范
把两档设成同值，只是让它在这一份规范里退居幕后；`free-form-v1`（6.0 / 5.0）
与任何期刊覆盖照样两条各自出场。看护用例两条都在。

两个求值器里那两处 `_num_or(..., 8.5)` / `8.0` 收成一个常量
`profiles.FALLBACK_MIN_FONT_SIZE_PT`，TS 侧同名，登记为严格同源对。
它**不是"规范的下限"**：规范的下限在 profile 里，这一条只在那两个键缺席时
兜底（外部喂进来的 spec、老文档里的快照）。TS 侧原来根本没有兜底，缺键时
比较对象是 `NaN`——`x < NaN` 恒假，**静默放行**，那是最坏的那种"通过"。

## 4. 裁决三：全局清单在用户数据目录，磁盘只有一个入口

```
<data_dir>/profiles/styles.json     用户自建的样式
<data_dir>/profiles/specs.json      用户自建的规范
<data_dir>/profiles/backup/         坏文件与迁移前的原件（**不删**）
```

- **内置不落盘**：规范来自 `publication.json`，样式**从默认规范派生**。
  规范说正文 9 pt / 拉丁 Times New Roman / 线宽第一档，样式照它生成——
  改规范时样式跟着变，两者从此不可能互相矛盾。
- **乐观并发**：每条带 `revision`，改的时候必须带上手里那一版；对不上回 409
  加磁盘现值。不挡的表现是"我改的东西不见了"，且没有任何报错。
- **损坏回退内置，坏文件挪进 `backup/` 不删**——回退是为了应用起得来，
  不删是因为那是用户的东西，只是我们读不懂它。比本构建**新**的清单
  原样留着完全不动：挪走它等于把用户在新版里建的东西藏起来。
- **导入建成新的一条，id 一律重新分配**，所以不存在「导入把我的改动冲掉了」。
  载荷只取白名单，不执行其中任何东西。
- **规范的身份跟着记录走**：从内置复制一份时 `data.profile_id` 改成新 id。
  留着源 id 的话，proof report 上写的是 `lab-publication-v1` 而实际用的是
  用户改过的规则——「这张图按哪套规矩过的检」就此说不清了。

### 迁移

`<data_dir>/layouts/_styles.json` 首次访问时一次性迁进 store，**迁完腾空旧
位置**（与 `config._migrate_ai_agents()` 同一条纪律：两份权威并存的话，一边
改样式另一边不知道，下次读哪份全看读取顺序）。腾空前把原件**逐字节**复制进
`backup/`；备份写不出来就整个不迁——宁可保持现状，也不在没有退路时动用户的
东西。没能映射的字段进 `data.extra` 并记一条 `unmapped_field:<键名>` 的
**结构化** warning（存句子的话换一次语言就成了历史遗留的外语）。

`RESERVED_DOCUMENT_FILENAMES` 里的 `_styles.json` **保留**：老装机上那份文件
可能还在，而「画布列表 = 对目录 glob("*.json")」。

## 5. 裁决四：默认界面不出现内部身份

`lab-publication-v1 · v1.0.0` 从导出面板上撤掉。它对用户没有任何意义，而摆在
主界面上会让人以为那是要记住的东西。内置的名字**跟界面语言走**（`name_key` →
i18n），用户自己起的名字**不翻译**。id 与版本留在技术详情（那一行的 `title`）、
导入冲突与迁移报告里，唯一出口是 `lib/profileText.profileTechnicalDetail()`。

## 6. 明确不做的事

- **不在 Style 里放"默认输出 PPI"。** PPI 归 Export（`exportDefaults`，一台
  机器一份偏好），"规范推荐多少"已经在 Spec 的 `preferred_formats.
  export_dpi_default` 里。再放一份就是同一个数的第三个出处——正是本阶段要
  消掉的那种东西。顺带：应用样式时**不写**导出偏好，那会把一次临时动作变成
  用户的长期设置。
- **不让 `engine/profiles.py` 知道用户数据目录。** 它是规则文件的读取器；
  "任意 id → 规范"是 `profilestore.resolve_spec()` 的事。
- **前后端对"不认识的 id"取舍不同，且是有意的**：后端抛错（MCP 调用方拿着
  不存在的规范时，"按默认规范放行了"是最坏的答案），前端退默认并把
  `globalMissing` 报出来（旧文档里可能存着已删掉的 id，导出对话框不能整个崩掉）。
- **不信"200 就等于拿到了"。** `fetchProfiles()` 会验响应形状：一个 200 但没有
  `profiles` 的响应（代理页、离线页、别的服务占了端口）会把内置规范一起抹掉，
  而界面上看起来只是"这台机器上没有规范"。**形状不对 = 没拿到，不是拿到了空的**
  ——走失败分支才保得住兜底。
- **不做规范的"继承 / 覆盖链"。** 期刊覆盖（`journal`）已经是一层，再加一层
  会让"这张图按哪套规矩过的检"变成一次图遍历。

## 6a. 修订（2026-09-24）：默认样式的派生规则、样式里数字的单位

用户实测「应用默认样式」之后：字号层级被抹平（所有文字角色一律 9 pt）、数据线一律变成最细的
0.5 pt、字体只换到标题与轴标题、缩小放进拼版的图套完样式检查照样红。§4「规范说正文 9 pt /
拉丁 Times New Roman / 线宽第一档，样式照它生成」那句因此改成下面三条（仍然**只从规范派生、
不写第二份数字**，实现 `profilestore._builtin_style_record`）：

- **字号保留层级**：标题 / 轴标题 / 图内文字 = `default_font_size_pt`；刻度与图例 = 规范允许的
  **最小一档**（0.5 pt 格子上、严格高于 `absolute_min_font_size_pt`、不低于
  `min_effective_font_size_pt`、不高于正文），图例再夹进 `legend_policy` 区间。默认规范下是
  9 / 9 / 8.5 / 8.5——写成 8 的话正好踩在 `eff <= floor` 那条不含等号的边上。（§6b 起下限含等号，
  这一档变成 9 / 9 / 8 / 8。）
- **字体覆盖所有带 `fontfamily` 的文字角色**：`ticks`（ADR 0051 的引擎入口）与 `legend_text`
  （图例容器没有这个字段）。图例标题没有 override 入口，应用时如实进 `unmappable`。
- **数据曲线的线宽不统一**：档位是「允许哪几档」不是「该用哪一档」；偏离档位的线由预检报、
  一键修复吸到**最近**的档位，保留各条线之间的相对粗细。边框（结构）仍统一到边框档位第一档。

**样式里以 pt 计的数字是页面上读者量到的 pt**（与预检的 `panelScale` 同一个口径）：写入 ÷ 缩放比、
提取 × 缩放比（`lib/stylePresets.PAGE_PT_PROPS` / `toScriptValue` / `toPageValue`）。画布标注的
`sizePt` 本来就是页面 pt。应用样式的界面入口是左栏「样式」面板；设置 › 样式页只管库。

> 同日再修订：「应用样式」改成**画布绑定一套样式并跟随它**，见 [ADR 0081](0081-canvas-follows-style.md)。
> 同日第三次修订：属性页也按页面 pt 显示与输入，换算收成 `stylePresets.pagePtLens` 一处、样式面板与属性页共用，
> 见 [ADR 0082](0082-inspector-shows-page-pt.md)。

## 6b. 修订（2026-10-26）：绝对下限含等号

用户裁决：默认的课题组规范改成「大于或等于」。课题组原文示例里本来就有 8 pt 的图例与刻度（§3 删 8.5
那条的理由），可「必须大于 8pt」仍然把它们判成阻断项——宣传片录制时示例图 Fig1_kinetics 一变成可核验就报
4 条「8.00 pt → 大于 8 pt」。§3 的「8 pt 那条边的语义一个字没改」到此为止：

- **判据**：`font-below-absolute-floor` 是 `eff < floor`（原 `eff <= floor`），图内文字与画布文字两处、
  Python / TS 两个求值器同改，`tests/golden/preflight_vectors.json` 重新生成（向量 2 改成 7.9 违规 + 8.0 通过）。
  两条下限从此同一种边界语义，`free-form-v1` 的 5.0 与用户自建规范里的下限一并含等号。
- **措辞**：比较词从「大于」换成「≥」（`validationText` 的 `above` 比较词随之删掉）；边界句是
  「≥ 8 pt，当前值实际略低，显示已四舍五入」——7.995 显示成 8.00 时仍是违规，这句话照样成立。
- **派生值跟着降一档**：自动修复的目标（`specfix._font_bounds`、`issueFix.planFontUp`）与内置默认样式的
  刻度 / 图例档（`profilestore._secondary_font_pt`）都是「能通过的最小 0.5 档」，默认规范下从 8.5 变成 8。

## 6c. 修订（2026-10-28）：含等号 + 数值容差，修复写出正好的下限

维护者裁决：**8 pt 合规**。§6b 已把比较改成 `eff < floor`；这一版补两件事：

- **容差**：违规判据是 `eff < floor - FONT_FLOOR_TOL_PT`，`FONT_FLOOR_TOL_PT = 0.005` pt（`engine/profiles.py`，
  同源对 `web/src/lib/profile.ts`，`test_font_floor_tolerance_is_one_number_on_both_sides` 看护）。
  吸收 mm↔pt、图缩放往返的浮点噪声（7.9996 通过）；0.005 小于编辑器最小一格 0.01 pt，所以真正少 0.01 以上的
  （7.98）仍违规。`font-too-small`（规范下限）与 `font-below-absolute-floor` 共用同一容差；图内文字与画布文字、
  Python / TS 四处同改，`preflight_vectors.json` 经 `python scripts/gen_preflight_vectors.py --write` 重新生成。
- **修复写出正好的下限**：自动修复目标是「能通过的最小 0.5 档」，即 `up(max(strict, floor))`，默认规范下就是 `8`
  （不是 8.01 / 8.000001）；不再有「`target <= floor` 就加一档」的分支。
- 显示舍入：违规只在 `eff < floor - 0.005` 时发生，toFixed(2) 不会再把违规值显示成与阈值相等的 8.00。

## 6d. 修订（2026-11-11）：「按期刊调整样式」不违反「规范永远不改图」

规范仍只用于检查。ADR 0155 §12 的「按期刊调整」是**样式**侧的一次显式动作：用户在样式面板点了才改，走样式绑定唯一的写路径（改所跟随的样式、
或新建一份并跟随），一次 commit、撤销一步——与用户手动把刻度字号改成 7 是同一件事，只是数从期刊来。选期刊本身不改任何图。

## 6e. 修订（2026-12-10）：「检查依据」与「样式默认」分离，未选目标时按通用可读性检查

起因：体验报告 v3.1 第 6 条（维护者 2026-12-09 裁决：方案 C）。未绑定规范的画布此前回退 `default_profile`（`lab-publication-v1`，课题组内部规范），
于是没选任何期刊的新手也被「与某课题组偏好不一致」的问题淹没（页面比例、字体族、线宽档位、刻度朝向……），分不清「会被退稿」与「风格建议」。

**裁决**：「默认规范」拆成两个概念，数据权威仍只有 `publication.json` 一份：

* **样式默认**（`default_profile`，不变）：新画布的字体 / 页宽预设 / 导出默认、候选图的栏宽与字号、序号标签的字体族。TS：`resolveStyleSpec()`；回退 `DEFAULT_PROFILE_ID`。
* **检查依据**（新键 `check_default_profile` = `readability-v1`）：回答「这个项目按什么检查」。TS：`resolveCheckSpec()`；顺序 **画布绑定（含按期刊选的绑定）→ `readability-v1`**。
  解析规则（快照 > 跟随全局 > 全局现值 > 内置回退，ADR 0029 §2）两条路**完全相同**，只有最后的内置回退不同。后端同一口径：`profiles.check_profile_id()` ↔ `CHECK_PROFILE_ID`，
  `profilestore.resolve_spec(None)`（MCP / Codex 插件会话打开、`tavotto_preflight` / `fix_to_journal` / `make_journal_ready`）取它；
  唯一例外：只给了手写 `journal` 覆盖、没给 id —— 调用方已亮出自己的投稿要求，覆盖仍叠在样式默认上、与此前逐字相同（前端绑定一定带 id，没有这种情形）。
* **走检查依据的消费点**：`lib/validation.ts`（经 `validationStore.collectCanvases`）、导出对话框的检查摘要与导出前检查（`ExportDialog` / `exportBatchInput`，`summaryFor` 同源）、
  一键修复（`IssueFixButton` / `issueFixActions`）、一键排版与改图助手的检查口径（`changePlanStandard`）、拖拽缩放的字号下限提示（`interactions`）、设置页「本项目在用」、投稿核对。
  导出对话框里「没绑过规范时的初值」`exportDefaults.profileId` 也随之取检查依据（它只在文档无绑定时当规范下拉的初值；用户存过的选择照旧）。
* **`readability-v1`（「通用可读性」，列出）**：叠在中性底 `journal-base-v1` 的字段上——不限宽高比、不限拉丁字体、不要求中日韩回退、线宽无档位、坐标轴 / 图例策略为空；
  数值只有四处且 `source` 写明出处：字号下限 **6 pt**（维护者 2026-12-09 定；对照期刊库已核对原文：Nature 5 pt、Science 5 pt、Elsevier 上下标 6 pt，6 pt 是读者可读底线而非任何期刊的投稿要求）、
  位图 300 dpi、字号上限 72 pt、图例字号下限 6 pt。等级：越界（`element-outside-figure` / `out-of-page`）、缺素材、渲染失败、未生效覆盖、**缺字形（`glyph-missing`，维护者定为 error）**、位图 DPI 不足为 **error**；
  字号过小、公式排不出、文字重叠等 **warn**（不拦导出）；其余版式偏好一律 suggestion。选了期刊后按期刊自己写的数判（ADR 0155：期刊没写的项不补，也不拿它补）。
* **「严格检查」**：`lab-publication-v1` 在界面上的名字由「默认规范」改为「严格检查」（`builtin.spec.lab-publication-v1`；英文 Strict check），`profile_id`、JSON 里的 `label` 与 `version` **一字不动**
  ——它们进快照，改了内容比较（「有没有新版」的判据）会让所有已绑定的项目都报「有新版可同步」。`readability-v1` 的界面名「通用可读性」（General readability）。
* **兼容**：已绑定 `lab-publication-v1` 的画布检查结果与此前逐字相同；只有**从未绑过规范**的画布从课题组规范改为通用可读性，结果变少（这正是目标）——写进版本说明。
  `preflight.py` / `preflight.ts` 的判据一个字没改，只新增规范数据与 golden `readability-*` 向量（只新增）。
* **导出面板不再看本机偏好**：此前未绑定的画布在导出面板里按「上次选的规范」（`exportDefaults.profileId`，任一导出设置变更都会把当时的值连带写出，多数老用户存的就是 `lab-publication-v1`）检查，与问题面板可能说两套话；
  现在两处都只认画布绑定、没绑就是检查依据。`exportDefaults.profileId` 仍存（新值的初值取检查依据），只是不再参与检查。

## 7. 看护

| 判据 | 在哪 |
|---|---|
| 内置来自 canonical JSON；内置样式派生自默认规范 | `tests/test_profile_store.py` |
| 增删改复制 / 乐观并发 / 恢复默认值 / 重名策略 | 同上 |
| 落盘在用户数据目录、无临时文件残留、损坏回退且坏文件不删、更高 schema 原样不动、单条坏不拖垮整份 | 同上 |
| 导入导出往返、五种非法载荷各自的 code、超限先卡再解析、未识别字段留存 | 同上 |
| 旧 `_styles.json` 迁移：内容进 store、旧位置腾空、有备份、幂等、warning | 同上 |
| 8 pt：默认规范只有一个数；求值器/界面**没有硬编码残留**（代码搜索式看护）；两侧兜底常量同源；显式存下的 8.5 仍然生效 | 同上 + `tests/test_preflight.py` |
| 两条字号检查仍然是两条（`free-form-v1` 6.0 / 5.0） | `tests/test_preflight.py` |
| 快照优先、内容判据、跟随、globalMissing、期刊覆盖 | `web/src/lib/specBinding.test.ts` |
| 检查依据与样式默认分开（6e）：`resolveCheckSpec` 回退 `readability-v1`、`resolveStyleSpec` 仍回退 `lab-publication-v1`、已绑定的结论逐字相同；后端 `resolve_spec(None)` 取检查依据 | `web/src/lib/specBinding.test.ts`；`tests/test_profile_store.py`；golden `readability-*` |
| 后端不在退内置、形状不对不抹清单、并发撞车留现值 | `web/src/store/profileStore.test.ts` |
| 应用样式一条历史可撤销（含背景）、选规范正确 dirty 并带快照、同步是另一条历史 | `web/src/store/styleAndSpec.test.ts` |
| 默认界面不出现 id/版本、内置只读、Style/Spec 不混改、可达名与 `aria-current` | `web/src/components/settings/profilesSettings.test.tsx` |
