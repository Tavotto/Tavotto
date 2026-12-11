# ADR 0224：原生 R／ggplot2 图形——桌面会话、图内编辑、验证后写回与 Windows AppContainer 隔离重放

日期：2026-11-30 · 状态：**已采纳（2026-11-30 用户裁决）**
**1.0 收敛纪律：这是扩大产品能力的例外。用户 2026-11-30 裁决给豁免，登记在 `docs/1.0-release-readiness.md` §1.8。**
相关：[0008 本地会话认证](0008-unified-local-session-auth.md)（已增补「已捕获图形的 MCP 授权」）、[0127 执行策略](0127-execution-policy-and-unified-retry-guard.md)、
[0072 RenderCore 默认后端](0072-default-render-backend-cutover-and-pymupdf-retirement.md)、[0182 计算图表](0182-svg-computational-chart-editing.md)、
[0217 插件与桌面的修改同步](0217-plugin-desktop-override-sync.md)、[0211 始终保存](0211-always-saved-project-local-history.md)；
同批的 [0225 便携项目包](0225-portable-project-package.md)、[0226 画布 PDF 导出增强](0226-canvas-pdf-panel-layers-bookmarks-attachment.md)。

## 问题

Tavotto 的图内编辑原来只认 Matplotlib。用 R／ggplot2 的人只能把图当位图或矢量素材拖进来，改不了图里的字、颜色、图例和刻度。#2067 让桌面直接持有一个 R 进程，
把 ggplot 对象一次构建后的结果（gtable、统计层、坐标范围）留在会话里，用户在元素树里改，撤销、重做和导出只重绘这份已算好的结果，不重跑脚本。
#2067 开发时没有配 ADR，本篇在合入前补上决定和边界。

## 决定

1. **入口只有两个，都要用户亲手触发**：脚本库里 R 脚本旁的「用 R 运行」（填 ggplot 对象名和图幅，可指定 Rscript 与 R 包库目录），
   或在已有的 R 终端／RStudio 控制台里粘贴一次性邀请命令（`POST /api/native/ggplot2/invitation`，180 秒内有效，只认用户选中的那一张图）。
   Tavotto 不自动去找 R 脚本来跑。
2. **会话归桌面所有**：`POST /api/native/ggplot2` 要求「桌面发起 + 页面已认证」（`_desktop_initiated()` 且 `_page_authenticated()`），
   否则返回 `native_desktop_required`；请求体是闭集 `script / object / frame_pt / rscript / library`，多一个键即 400；
   脚本必须是项目内的 `.R` 文件（`projectenv.contained_path`），解释器必须是绝对路径且文件名为 `Rscript`／`Rscript.exe`。
   脚本以当前账户的权限在自己所在目录执行，这一点在用户文档里写明，不假装沙盒。
3. **图内编辑与保存**：改动记为与 Matplotlib 共用的 override；排版保存 SVG 预览与 Cairo PDF 两份快照（Figure 归档）。
   R 会话结束、脚本被移走、预览缓存清空之后，重开排版和导出混排 PDF 仍用这份归档；要继续编辑，由用户主动重新「用 R 运行」。
4. **写回 R 源码走「预览 → 确认提交」**：只写入脚本里可被验证的那部分（`nativeggplot_source.build`），用户在界面看到差异、备份位置后点确认。细节见「写回事务」。
5. **MCP 按图授权编辑**：用户在页面上对某一张已捕获的 R 图点「允许 MCP 编辑」，才签发本机授权（`POST /api/native/edit`，详见 ADR 0008 增补）。
   MCP 能做的动作是闭集：`render`（预览 SVG）、`preview_png`、`export`、`layout_target`、`commit_layout`（把这张图的修改连同导出快照写进项目里已有的排版，
   带 revision，冲突即拒）。不能起 R、不能改写 R 脚本、不能结束用户的 R 会话。
6. **状态仍是实验级**：`docs/support-matrix.json` 的 `native_figure_sources.ggplot2.status = "experimental"`，
   实测组合为 R 4.5.3 + ggplot2 4.0.3（另测 4.0.4）、svglite 2.2.2（另测 2.3.0）、jsonlite 2.0.0，需要能打开 Cairo PDF 设备。可编辑的操作清单（现 73 项）以支持矩阵为准，本文不复制。

## 边界

支持：普通文本的图标题、副标题、图注、四边坐标轴标题（含次轴）、图例标题的文字与颜色；单层纯文本分面标签（`facet_wrap`／`facet_grid`）与离散图例条目改色；
刻度位置与格式、图例列数／顺序／间距／位置、连续与分箱色条的调色板／范围／方向／延伸／位置等，逐项以支持矩阵为准。

明确不支持：

- 浏览器模式（没有桌面发起的凭据）。
- 公式、主题隐藏的文字、标题不唯一而无法区分目标的图例。支持矩阵之外的 ggplot2 主版本、R 版本一律不承诺。
- 非 ggplot2 的 R 图（base graphics、lattice）。
- 在没有本机 R 与原脚本的机器上做图内编辑（只能看和导出归档的图；见 0225）。
- 验证过不了的改动不做猜测，一律不写进脚本。

## 安全边界

- **会话认证**：沿用 ADR 0008 的同一道本地会话认证，不开第二套。起会话与写回提交都要页面 cookie；带本机凭据头的客户端（MCP／CLI／Agent）一律按「非页面」处理，起不了 R，也提交不了源码改写。
- **MCP 授权**：授权只在服务进程内存里，绑定项目、脚本、stem、执行 ID 与屏障代次，最长一小时；磁盘上的发现文件为 0600，只是给 MCP 找地址用，**不授权**，
  服务端每次重新核对内存授权与捕获代次。凭据与主会话 secret 独立，只放本机请求头；MCP 的项目根校验先于文件发现。
- **用户脚本只在显式写回且经验证时才改**：运行、编辑、撤销、导出都不碰脚本。写回前备份原件，写回后脚本与排版作为一个操作提交。
- **`data_dir`**：MCP 发现文件等本机会话状态落在 Tavotto 自己的 `data_dir()`（`session/native-edit/` 等）下，不写进用户项目。
- **重放隔离**：验证用的 R 重放不碰网络。POSIX 走 `cmdsandbox` 的离线前缀；Windows 走一次性 AppContainer（`fixtools/winappcontainer.py`），
  容器只被授予一份一次性工作区的修改权限，拒绝路径重定向（符号链接／重解析点）进入复制的 R 运行库。重放对用户原件的写落在暂存副本里，原件指纹始终有效。

## 写回事务

**prepare → verify → commit，任何一步不过，用户的 R 脚本与排版零改动，返回 409。**

1. **prepare**（`POST /api/script-edit/figure-style/preview`）：要求页面已认证；锁定当前会话、脚本、执行 ID 和代次，生成改写后的脚本字节，但只留在服务端暂存，
   返回差异、备份位置、git 状态和一次性令牌（令牌绑定上述全部身份）。
2. **verify**：在全新的一次性 R 进程里，把改写后的脚本从头重放，把重放得到的 manifest（含图层顺序）与当前图对照；对不上记 `script_export_diverged`，不给提交。
   这里不用热会话，因为热会话「现在的样子」不一定等于「按这组改动从零重放的样子」。
3. **commit**（`POST /api/script-edit/figure-style/commit`，必须带 `confirmed: true` 和令牌）：提交时**再重放一次**，核对脚本改写前后的 sha256 与预览时一致、活 R 会话的代次没变、脚本没有被别处改动，
   然后经 `scriptstyle.commit` 把「脚本 + 命名排版」作为一个带日志的操作写下；中途崩溃由日志在下次启动恢复。
4. 任一核对失败返回 409：`script_style_conflict`（预览后脚本、会话或排版变了）或 `script_style_pending`（上一次改写还在恢复中，先不让开新的）。
   「修改后的 .R」作为导出产物时同理，只产新文件、原脚本一个字节不动，它自己的失败只算它自己，图片格式照常交付。

## 失败时用户看到什么

- 找不到 Rscript 或它不可执行：起会话前就报 `interpreter_not_executable`；Cairo PDF 设备打不开时，适配器在执行脚本前实测并报错（`The selected R could not open its Cairo PDF device.`），不会带着坏设备往下跑。
- 重放不一致：不出写回，提示这次改动不能安全写进脚本，图内的修改仍在，仍可导出。
- 预览之后脚本被改：409，提示重新预览。
- Windows 上准备 AppContainer 失败：`script_export_r_source_unavailable`，只影响写回，不影响图内编辑。
- 会话结束或崩溃：画面从归档恢复，可看可导出，继续编辑要重新运行。

## 关闭与回退

没有开关，也不需要：不点「用 R 运行」、不贴邀请命令，就没有 R 进程，请求、排版、脚本与现有行为逐字不变。
已写进排版的 R 图是 Figure 归档加 override，这些数据不依赖 R 在线。
若发现严重问题，回退办法是撤掉脚本库里的入口，后端端点没有入口就不会被触发（需要另开 PR）。

## 准备步骤：找图与装包（2026-11-30 修订）

「用 R 运行」对话框的图形对象名可以留空。两个新端点和现有 `POST /api/native/ggplot2` 走**同一道门**（桌面发起 + 页面认证，请求体闭集）：

- `POST /api/native/ggplot2/objects`（script / rscript / library）：用随应用发行的 `ggplot_find_objects.R` **只 `parse()`、绝不 `eval` 用户代码**，返回顶层 `x <- ggplot(...)`（含 `->`、`=`、右侧调用链里有 `ggplot(` / `ggplot2::ggplot(` 或已知 ggplot 变量）的 `{name, line}`，以及脚本是否 print / `ggsave` 过图（`printed`）。cwd 为脚本目录，20 秒超时。只有 1 个就直接用；多个让用户选；0 个且 `printed` 时对象名取哨兵 `last_plot()`（`nativeggplot.LAST_PLOT`，R 侧取 `ggplot2::last_plot()`，为空报 `r_object_absent`）；都没有显示「一张都没找到」。**哨兵图不能写回源码**：它在脚本里没有绑定，`replay` 与导出 .R 一律报已有的 `script_export_r_source_unavailable`。
- `POST /api/native/ggplot2/install`（packages / rscript / library）：缺包卡片上点「安装这些包」即同意，不再另弹确认。包名逐个过 CRAN 名正则 `^[A-Za-z][A-Za-z0-9.]*[A-Za-z0-9]$`（1 到 10 个），以 argv 数据交给随应用发行的 `ggplot_install_packages.R`，不拼进 R 代码。装到用户自己的库：用户选了「R 包库目录」就装那里，否则 R 自己的 `R_LIBS_USER`（不存在就建），**不碰系统库**；装完用 `requireNamespace(lib.loc =)` 逐个核实。镜像按 `netregion.region_is_cn`（唯一判据）选：国内 `https://mirrors.tuna.tsinghua.edu.cn/CRAN/`，其余 `https://cloud.r-project.org`。600 秒超时；没装上的回 `r_install_failed`（params.packages）。**联网只发生在用户点安装的那一刻。**

装好后前端用同一组启动参数（store 里按会话记着）自动重新运行；重启后拿不到参数就给「重新运行」打开对话框。

## 与已有 ADR 的关系

- **0008**：不另起认证；MCP 授权是它的增补，已写进 0008。
- **0127**：沿用「桌面用户发起」是执行授权边界的判据，`_desktop_initiated` 是同一个函数。
- **0072**：混排 PDF 与归档图的导出走 RenderCore，不新增 PDF 后端。
- **0182**：共用项目文档、Figure 归档与便携包容器；原生 R 图在包里只带归档，不带可执行授权（见 0225）。
- **0217**：用户在桌面授权的活 R 图可以绑定到已存排版，由持有捕获的桌面服务在同一次 `write_canvas` 里核对并连同导出快照一起写入，任一步失败保留先前版本。
- **0211**：自动保存不得把有效的归档引用清掉（停掉 R 会话后曾出现，已修并有回归）。

## 已知不足与后续

以下来自 #2067 审查，不阻塞豁免，但应排期：

- Windows 重放每次整份复制 R 运行库到一次性工作区，再对整个工作区跑 `icacls /T`；运行库大时 60 秒超时会触发（`winappcontainer.offline` 里 `timeout=60`）。需要缓存或硬链接式的只读共享。
- 重放 120 秒上限（`execute(..., timeout=120)`）且**不可由用户取消**。需要接入取消。
- `.github/workflows/native-ggplot.yml` 只在 PR 上跑（另有手动触发），没有定时跑；它装的 ggplot2／svglite／jsonlite 取 CRAN 最新二进制，**版本未钉**，与支持矩阵里的实测版本可能漂移。
- 「用 R 运行」的图幅仍要用户填；对象名已可留空自动找（见下「准备步骤」）。
- 编辑项仍是逐项加的；支持矩阵是唯一的事实来源，新增项必须带真实 R 验收和反证。
- 真实 R 验收只在 Apple Silicon、Intel macOS、Windows x64 的成品上做过，Linux 上没有验过。
