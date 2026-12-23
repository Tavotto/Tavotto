# 待发说明片段（格式 v2，ADR 0232）

每个用户可见的 PR 在这里**新增一个文件** `<短横线主题>.md`（例如 `canvas-edge-resize.md`）。
文件名就是这一条的 id（亮点、排序都用它），不同 PR 用不同文件名，所以永远不会互相冲突。

```markdown
---
level: fix            # 必填：breaking / feature / improvement / fix / security
area: data-figure     # 必填：见下表
highlight: true       # 可选：亮点候选（最终由发版人在 intro.yml 里挑）
---
## [en] Scripts with large embedded data run again

A script over 512 KB that carries its data inside the file …

## [zh] 内嵌大量数据的脚本可以再次运行

把数据直接写在脚本里（例如一长串 base64 表格）且超过 512 KB 的脚本……
```

- **中英两段都必填**，各用各的语言写，不机翻。中文用正式书面语；界面上的按钮、菜单名一律照搬
  `web/src/i18n/locales/zh-CN` 里的原文（英文照搬 `en-US`），用「」括起来。
- 按症状和触发条件写，不要按提交写（写法见 `docs/RELEASING.md`「Release notes」）。
- 正文里不写标题行（`#` 开头）：分组、小节由生成器排。可以有多段、列表与代码。
- 一个 PR 既加了功能又改了默认行为：写两个片段（一个 `feature`、一个 `breaking`）。

| level | 用户看到的组 |
| --- | --- |
| `breaking` | 升级前须知：默认行为、名称、快捷键、外发范围变了，或升级后结果与之前不同 |
| `feature` | 新功能：之前做不到、现在能做 |
| `improvement` | 改进：原有功能更好用、更快、更清楚 |
| `fix` | 修复：之前不对、现在对了 |
| `security` | 修复组最前，标「安全」 |

`area` 的取值与中英显示名只在 `scripts/ci/release_note_gate.py` 的 `AREAS` 里定义：
`getting-started`、`assistant`、`agents`、`canvas`、`r`、`data-figure`、`fix-ai`、`journals`、
`export`、`interface`、`account`、`platform`、`pro`、`other`。新增分节改那张表，不在片段里随手造。

PR 闸（`release-note-gate`）只认新增的 v2 片段，写坏了会点名缺哪一项；树上 `---` 开头的片段由
`tests/test_release_notes_build.py` 按 v2 校验。v2 上线前开的 PR 带进来的旧片段（`## 标题` 开头、只有英文）
先容着，发版 `collect` 时不收，要补上中文改成 v2。发版时 `python scripts/build_release_notes.py collect --tag vX.Y.Z`
把这里的片段收进 `docs/release-notes/vX.Y.Z/items/`，再由 `build` 生成中英日志、双语摘要与
`notes.json`（`docs/RELEASING.md` 第 3 步）。带着没收走的片段打 tag，发布闸
（`scripts/check_pending_release_notes.py`）当场红。本 README 留在原处。
