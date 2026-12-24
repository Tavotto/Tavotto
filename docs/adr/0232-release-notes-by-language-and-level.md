# ADR 0232：更新日志分语言、分级——片段写双语并标级别，发版时生成中英两份与结构化清单，应用内按界面语言分级显示

日期：2026-12-04 · 状态：**Accepted（维护者 2026-12-04 同意方向与三项取舍，原话「都按你的建议来，先写ADR给我看」；看过本 ADR 后原话「可以」）**
**1.0 收敛纪律：第一期只改文档、发布正文与官网，不改应用代码，不需要 1.0 豁免；改应用的第三期放到 1.0.1。**
相关：`docs/RELEASING.md`（发版步骤）、`docs/release-notes/unreleased/README.md`（片段约定）、`scripts/ci/release_note_gate.py`（PR 阶段的发行说明闸）、
`scripts/check_pending_release_notes.py`（打 tag 前的待发条目闸）、`scripts/make_updater_manifest.py`（`latest.json`）、
`web/src/lib/updateNotice.ts` + `web/src/components/UpdateNoticeDialog.tsx`（启动时的更新提示）、`src/tavotto/engine/updater.py`（pip 通道取 Release 正文）。

## 问题

维护者 2026-12-04（原话）：「我还想让以后我们的更新通知分语言发布，中文用户看中文的更新日志，英文用户看英文的更新日志，然后最好功能和bug分级显示。」

核实的现状（main cf4e079f6）：

1. **只有一种语言。** 片段约定写明「英文」（`unreleased/README.md`）；270 个待发片段里 7 个是中文标题，其余英文。发版时合成一份 `docs/release-notes/vX.Y.Z.md`。
2. **应用里看到的是整份正文，不分级。**
   - 桌面通道：`desktop-tauri.yml`「合成 latest.json」把整份 `vX.Y.Z.md` 塞进 `latest.json` 的 `notes`，壳读 `update.body` 交给前端；
   - pip 通道：`updater.py` 取 Release 正文前 4000 字；
   - 前端 `UpdateNoticeDialog` 把它当 markdown 渲染在一个最高 14rem 的滚动框里。
   1.0 的说明约 1300 行：中文用户看到的是英文的「Before you upgrade」开头，修复与改进埋在几千字之后，pip 通道还会截断。
3. **结构只存在于人的排版里。** 「Before you upgrade / New / Improved / Fixed」是手写的二级标题，片段本身不带级别，程序无从分级；同一条内容在 GitHub Release、`latest.json`、官网之间只能整段搬。
4. **官网没有更新日志页**（Tavotto_website 只有首页、技术、支持三页，中英各一套）。

## 决定

### 一、片段改成「双语 + 级别」（片段格式 v2）

每个用户可见的 PR 仍然新增一个 `docs/release-notes/unreleased/<主题>.md`，格式改为：

```markdown
---
level: fix            # 必填，闭集见下表
area: data-figure     # 必填，闭集见下表
---
## [en] Scripts with large embedded data run again

A script over 512 KB that carries its data inside the file …

## [zh] 内嵌大量数据的脚本可以再次运行

把数据直接写在脚本里（例如一长串 base64 表格）且超过 512 KB 的脚本……
```

- **两种语言都必填，不许机翻腔**：中文用正式书面语，界面上的按钮、菜单名一律照搬 `zh-CN` 界面原文（英文同理照搬 `en-US`）；写片段的人（PR 作者，含 Agent）两段一起写。
- **`level` 闭集**（对用户显示四组，第五档并入修复组）：

  | level | 用户看到的组 | 含义 |
  | --- | --- | --- |
  | `breaking` | 升级前须知 | 默认行为、名称、快捷键、外发范围变了，或升级后会看到与之前不同的结果 |
  | `feature` | 新功能 | 之前做不到、现在能做 |
  | `improvement` | 改进 | 原有功能更好用、更快、更清楚 |
  | `fix` | 修复 | 之前不对、现在对了 |
  | `security` | 修复（置顶，带「安全」标记） | 安全修复 |

- **`area` 闭集**沿用 1.0 说明已有的分节：`getting-started`、`assistant`、`agents`、`canvas`、`r`、`data-figure`、`fix-ai`、`journals`、`export`、`platform`、`pro`、`other`。新增分节改这张表与生成器，不在片段里随手造。
- **亮点不由片段自报**：片段可写 `highlight: true` 表示候选；每一版最终挑哪 3–5 条放在顶部，由发版人在 `docs/release-notes/vX.Y.Z/intro.yml` 里写定（见第二节）。避免人人都标亮点。
- 一个 PR 既有新功能又改了默认行为：写两个片段（一个 `feature`、一个 `breaking`），不在一个片段里混级别。

### 二、发版时由片段生成三样东西（单一来源）

新脚本 `scripts/build_release_notes.py --tag vX.Y.Z` 读全部片段与 `intro.yml`，在 `docs/release-notes/vX.Y.Z/` 下生成：

| 文件 | 用途 |
| --- | --- |
| `notes.json` | 结构化清单，应用与官网都读它（结构见下） |
| `en.md` | 英文完整日志：一句话总述 → 亮点 → 升级前须知 → 新功能 / 改进 / 修复（各组内按 `area` 分小节） |
| `zh-CN.md` | 中文完整日志，结构同上 |

`intro.yml` 只放三样手写的东西：中英各一段总述、亮点条目的片段名列表、（可选）每个 `area` 的显示顺序。其余内容一律来自片段；**改措辞改片段，不改生成物**（生成物里手改的内容下次生成即丢，CI 核对生成物与片段一致）。

`notes.json`（`schema: 1`）：

```json
{
  "schema": 1,
  "version": "1.0.1",
  "date": "2026-12-20",
  "intro": { "en": "…", "zh-CN": "…" },
  "highlights": ["large-embedded-data-script-runs"],
  "items": [
    {
      "id": "large-embedded-data-script-runs",
      "level": "fix",
      "area": "other",
      "title": { "en": "…", "zh-CN": "…" },
      "body":  { "en": "…markdown…", "zh-CN": "…markdown…" }
    }
  ]
}
```

`check_pending_release_notes.py` 的语义不变（打 tag 前片段必须并入并删除），只是「并入」从手工搬运变成跑生成器。

### 三、三个出口各取所需

1. **GitHub Release 正文**：中英双语摘要（总述 + 亮点 + 升级前须知的标题行），后接「完整更新日志：English · 中文」两个链接（指向仓库里的 `en.md` / `zh-CN.md`），再接现有的支持矩阵段与签名披露。不再把完整日志整段贴进正文。
2. **`latest.json` 的 `notes`**：同一份双语摘要（长度受控，旧版应用的弹窗放得下）。另加 `notes_url` 字段，指向这一版的 `notes.json`；Tauri updater 不认识的字段会被忽略，旧版应用不受影响。
3. **`notes.json` 的位置**：作为 Release 附件上传，并同步到国内镜像 `https://dl.tavotto.cn/updater/notes/vX.Y.Z.json`（与 `latest.json` 的镜像同一处、同一套上传步骤），另维护 `notes/index.json` 列出已发布的版本号。
4. **官网**：新增 `/changelog` 与 `/zh/changelog` 两页，构建时读各版 `notes.json`，按版本倒序、版内按级别分组；纳入每次发版后的官网同步（现有 `sync-release` 一步）。

### 四、应用内的更新提示（第三期，1.0.1）

- 有新版时，前端经后端取 `notes_url`（镜像优先、GitHub 兜底，与取 `latest.json` 同一条网络路径、同样的超时；不带任何新的标识信息，只多一次对同一主机的 GET）。
- **按界面语言选**：界面语言以 `zh` 开头用 `zh-CN`，其余用 `en`；某条缺所选语言时用另一种语言显示该条，不整份退回。
- **分级显示**：顶部一句总述与亮点；「升级前须知」默认展开；「新功能 / 改进 / 修复」三组默认收起、标题带条数，点开再看；安全修复置于修复组最前并标「安全」。弹窗高度不随内容变（滚动在框内），遵守「不撑大卡片」与「一句话读懂」的界面规矩；文案与外观先出真页面、过 agy，再给维护者看。
- **跨版本**：从 1.0.1 升到 1.0.3 时，读 `index.json` 取两版之间（含目标版，最多 5 版）的清单合并：升级前须知与安全修复全部列出，其余按组合并并标版本号；超过 5 版只合并最近 5 版并给完整日志链接。
- **失败一律静默回退**到今天的做法（显示 `notes` 正文）：取不到、超时、超过 256 KB、`schema` 不认识、JSON 坏了都算。渲染沿用助手回答的 `Markdown` 组件，不开裸 HTML。
- 设置 →「更新」页的「查看更新日志」用同一份数据，同样分组。

### 五、闸

- `release_note_gate.py`（PR 阶段）：新增片段必须是 v2 格式——frontmatter 能解析、`level` 与 `area` 在闭集内、`[en]` 与 `[zh]` 两段都在且各有正文。错误信息点名缺哪一项。
- **过渡**：1.0.0 打 tag 之前不强制（现有 270 个片段与 1.0 说明照旧手工合成）；1.0.0 发布后的第一个 PR 起只认 v2，旧格式片段红。
- 生成器的单测：两种语言都有、级别分组正确、亮点引用的片段必须存在、生成物与片段一致（CI 里重跑生成器比对）。

### 六、1.0.0 这一次（第一期，不改应用）

升到 1.0 时弹出来的是 0.21.x 的旧弹窗，它只会显示一段正文，所以 1.0 只能在内容上做：

1. 在现有英文说明之外，写一份完整的中文版 `docs/release-notes/v1.0.0.zh-CN.md`（结构与英文版一一对应，术语照 `zh-CN` 界面原文）。
2. 新增中英双语摘要，作为 1.0 的 Release 正文开头与 `latest.json` 的 `notes`（需要把「合成 latest.json」一步从「读整份 `vX.Y.Z.md`」改成「读摘要文件，缺了再读整份」，这是发布脚本的改动，不是应用代码）。
3. 官网 `/changelog`、`/zh/changelog` 两页先放 1.0（从两份 markdown 生成，`notes.json` 第二期补）。

### 七、分期

| 期 | 内容 | 时间 |
| --- | --- | --- |
| 1 | 第六节：1.0 中文版、双语摘要、`latest.json` 取摘要、官网两页 | 随 1.0 |
| 2 | 第一、二、三、五节：片段 v2、生成器、`notes.json` 发布与镜像、PR 闸、官网改读 `notes.json`；`unreleased/README.md`、`RELEASING.md` 同步改写 | 1.0 发布后立即开始 |
| 3 | 第四节：应用内按语言分级显示 | 1.0.1 |

## 不做的事

- 不做自动翻译（不接机器翻译，也不在发版时让模型批量翻）：译文质量与术语一致由写片段的人负责，评审时核对。
- 不回头把 1.0 之前的旧版本日志补成双语、补成结构化清单；官网更新日志从 1.0 开始。
- 不在应用里做「新功能导览」式的弹层；更新提示仍只在有新版时出现，「稍后」按版本记的规则不变。
  （2026-12-24 维护者改定：升级后可以介绍一项新功能，见 ADR 0254；更新提示的规则不变。）

## 已知风险与盲区

- **两种语言可能写得不一致**（一边改了、另一边没改）。闸只能查「两段都在」，查不了意思是否一致；靠评审与发版人通读。
- 工作量：今后每个用户可见的 PR 都多写一段中文；1.0 的中文版约 1300 行，需要通读校对。
- `notes_url` 指向的文件没有签名：内容只用于显示、经安全的 markdown 渲染，被篡改最多显示错误文字，不影响安装包校验（安装包仍由 updater 公钥验签）。

## 修订（2026-12-21，第二期实施时；维护者同日原话「可以，现在开始第二期和第三期」）

实施中对第二节、第五节做了四处细化，方向与三项取舍不变：

1. **生成物沿用 1.0 起的平铺文件名**：`vX.Y.Z.md`（英文）、`vX.Y.Z.zh-CN.md`、`vX.Y.Z.summary.md`、`vX.Y.Z.notes.json`，
   不放进 `vX.Y.Z/` 目录。理由：Release 正文、`latest.json` 合成、官网同步、PR 闸的「发版 PR」判据都已按这几个名字读，
   改目录等于同时改五个消费点而没有收益。`vX.Y.Z/` 目录只放**来源**：`intro.yml` 与 `items/<id>.md`（collect 收进来的片段）。
   片段留档，CI 才能在发版之后继续「按来源重新生成并逐字比对」（第二节「CI 核对生成物与片段一致」的前提）。
2. **area 闭集加两项**：`interface`（界面与语言）与 `account`（账户与更新），1.0.1–1.0.3 的手写日志都用到了这两个分节。
   闭集与中英显示名只在 `scripts/ci/release_note_gate.py` 定义（PR 闸经 `python3 -I` 单文件运行，只能自带），生成器 import 它。
3. **`notes.json` 多两个字段**（`schema` 仍是 1，只增不改）：`labels`（级别组名与 area 小节名的中英文）与 `links`
   （两份完整日志的地址）。应用与官网只读 notes.json 画分组标题，新增 area 不必为此发版。
4. **docs-only 快车道不收 1.0.4 起的版本**（`docs_scope.GENERATED_SINCE`）：来源目录与生成的 `.md` 改动都要跑完整 CI，
   否则手改生成物会绕过一致性测试进 main。1.0.3 及更早的手写日志照旧走快车道。

5. **旧片段的过渡**：v2 上线时有 14 个开着的 PR 带旧片段（只有英文）。PR 闸只认**新增**的 v2 片段（往 `UNRELEASED.md`
   加段落也不再算数）；已经在路上的旧片段在树上先容着——全树校验只列出、不红，否则它们一进合并队列就被踢出来；
   发版时 `collect` 不收旧片段，发版人补上中文、改成 v2 才能收，所以旧片段进不了生成的日志。

6. **发布与镜像的路径（第三节）**：Release 资产名是 `notes.json` 与 `notes-index.json`（`notes-index.json` 只列版本与日期，
   最多 20 版、新的在前，应用据此决定要取哪几版）；`latest.json` 顶层加 `notes_url`，有它才说明这一版有结构化日志。
   国内镜像放在 `releases/<版本>/notes.json` 与 `notes-index.json`，随安装包一起同步，但**只是显示用的文字**：
   校验不过只跳过这两个文件，不挡安装包发布；不要求构建来源证明（篡改只能改屏幕上的字，装什么仍由 updater 公钥验签决定）。
   国内加速节点不放 notes，应用只问镜像与 GitHub。
7. **应用取日志由壳做（第四节）**：新命令 `desktop_update_notes`，当前版本取壳自己的版本号，不信前端；来源顺序与检查更新同一个判据。
   前端只拿原文，选语言、合并、分组全在 `web/src/lib/releaseNotes.ts`，切换界面语言不用重新取。
