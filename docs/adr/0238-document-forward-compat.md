# ADR 0238：文档前向兼容——保留不认识的字段，用「必需功能清单」挡住会让图出错的那一类

日期：2026-12-11 · 状态：**Accepted**（「保留不认识的字段」「必需功能清单」已获同意；用户 2026-12-11 裁决：① 本 ADR 与 ADR 0101 修订涉及的中英文案照用；
② 1.0 遇到不认识的 `requires` 按「不打开、文件不动」处理，只读查看留到 1.0.x，见下「只读还是不打开」）
编号：0238，已用 `adr-reserve.py` 预留（`refs/adr-reservations/0238`）。
相关：[0001](0001-project-canvas-tab-object.md)（项目 / 画布 / 对象层级）、[0182](0182-svg-computational-chart-editing.md) §3（schema 3 / 4 同一套存储）、
[0101](0101-layout-timeline.md)（版本时间线）。

## 问题

仓库惯例是新增**可选字段不升 schema**。旧版打开新版文件时，读档并不丢字段，**丢在写出那一步**：

- `canvasToDoc` / `docToCanvas`（画布 ↔ 活文档）按白名单搬字段；
- `buildProject()` 顶层只拼固定键，`project` 只留 `id` / `name`；
- `duplicateCanvas` 用白名单造副本。

于是旧版打开新版文件、编辑一笔，第一次自动保存就把新字段**静默**抹掉；用户升级回新版时，图已经变了，没有任何提示。

反过来，不是所有新字段丢了都无所谓：有的字段丢了图就**画错**（旧版不认识它、照旧规则画）。这两类要分开处理。

## 决定

### 一、保留不认识的键（所有层）

读档到写出之间，每一层**不在本构建「认识的键」表里的键原样保留**，经 加载 → 迁移 → 编辑 → 切换画布 → 撤销重做 → 保存 → 重开 往返不丢：

- 画布与活文档之间（`canvasToDoc` / `docToCanvas`）、顶层与 `project`（`projectMeta.extras` / `infoExtras`，`buildProject()` 带回）、复制画布都带着未知键；
- **未知键先铺、已知字段后写**：压不过已知字段；
- `__proto__` / `constructor` / `prototype` 在取出时就丢掉，且用 `Object.fromEntries` 取（创建数据属性，不走原型赋值）；
- 「认识的键」表用 `satisfies Record<keyof …, true>`：给类型加了字段却忘了列进表，编译期就红；
- 后端本来就是透传（`validate_document` 只查骨架、原样返回），自动保存 / 另存为 / 版本节点 / 项目包的字节里未知键都在，由测试守住。

**封闭层（有意不保留）**：`chart`（`{model, binding}`）与 `chartSource` 的键集合由后端逐个校验、多一个键就是 `chart_model_invalid`——它们是「这张图怎么画」的权威，不是可选附注。
这一层加字段必须升 schema 或进 `requires`。两层撞名的键（画布上的 `schema`、`id` 与活文档的同名键）不保，仅此一类。

### 二、必需功能清单 `requires`

顶层可选字段 `requires: string[]`。当前版本认识的集合是一处常量（`KNOWN_REQUIRES`，**现在是空集**；后端 `documents.py` ↔ 前端 `types/document.ts` 严格同源，`tests/test_document_requires.py` 对拍）。

- 缺省 = 没有要求；字符串数组且每项都认识 = 满足；
- **含不认识的项，或形状不对（不是字符串数组，含 `null`）= 满足不了**：拿不准就当作读不了，绝不「尽力打开」再用旧规则重写用户的新数据；
- 满足不了的文档与 `schema` 过新**同一个出口**：前端 `futureSchemaOf`（`migrateToProject` 回 null、恢复探测 / 另存打开 / 最近文档都按「来自更新的 Tavotto」）、后端 `validate_document` 抛 `schema_too_new`
  （自动保存 / 另存为 / 版本节点 / 项目包 / 恢复候选列表一次覆盖）；
- 后端另有**盘上那一份**的守卫：自动保存槽位、另存为、自动保存进项目三处，在文档锁内、写之前读盘上现有文件，含满足不了的 `requires` 就不覆盖（409 `document_requires_newer`，项目内写回为 `refused`），一个字节不动；
  读不出来的文件按原规则放行（那是 `external_change` / 坏槽位的事，不加新卡点）。Agent / MCP 的批注、矢量补丁、脚本样式从 `layoutannotate.open_layout` 进，同样按 `layout_format_unsupported` 拒绝。

### 三、什么时候进 `requires`（写给以后加字段的人）

- **新增可选字段：不升 schema，也不进 `requires`。** 旧版保留它、原样写回，图的画法不变。
- **只有「旧版不认识就会让图画错」的功能才进 `requires`**：在同一个 PR 里给新版的 `KNOWN_REQUIRES` 加上这一项，并让写出该功能的路径在文档里写入这一项；旧版遇到它就不打开。
- 改了已有字段的含义、或数据模型不能向旧版解释的改动，才升 schema（`schema_too_new` 那条老路）。
- 拿不准归哪一类：先问「旧版照原样画，图会不会错」。会错 → `requires`；不会 → 什么也不加。

### 只读还是不打开

最初的表述是「遇到不认识的必需功能就**只读打开**」。现有 `schema_too_new` 守卫是**不打开**（当前文档是一份新空白文档、盘上那份一字未动；横幅：「没有打开它，文件没有改动」），不是只读查看。
**用户 2026-12-11 裁决：1.0 按「不打开、零写盘、原文件零改动」处理，与 `schema_too_new` 同一条路；只读查看留到 1.0.x。**
检测与呈现是分开的：检测只有 `requiresUnsupported`（前端）/ `requires_unsupported`（后端）；各写入口只依赖这个判断，呈现由 `schema_too_new` 的横幅与恢复提示承担。1.0.x 改成只读态时，只替换呈现与「只读时拦写」，检测与 `KNOWN_REQUIRES` 不动。
真正的只读查看（能看内容、不能改）需要新的只读状态与文案，不在 1.0。

## 写入路径核对

见 `docs/rules/frontend/project-document-and-autosave.md`「前向兼容」一节的表（自动保存、版本恢复、另存为、最近文档 / 恢复、项目包、Agent / MCP 逐条）。

## 看护

`web/src/store/forwardCompat.test.ts`（持久化边界：自动保存 PUT 的请求体 + 重开；`requires` 零写盘）、`tests/test_document_requires.py`（后端往返 / 拒绝 / 盘上守卫 / 同源对）。
