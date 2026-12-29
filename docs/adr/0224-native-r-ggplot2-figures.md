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
刻度位置与格式、图例列数／顺序／间距／位置、连续与分箱色条的调色板／范围／方向／延伸／位置及外框样式等，逐项以支持矩阵为准。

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

单个直角坐标轴的主、次刻度沿用画布中的 `length`、`width`、`minor_length`、`minor_width` 和 `direction`。R 适配器从画布绘制使用的 `ggplot_axis_mark_theme` 读取带符号的长度和原生线宽。导出脚本按轴侧将它们写入主题，同时保留编辑前解析出的次刻度尺寸。分面内的单独修改、由指南局部主题接管的同名设置和双向刻度不能用全局主题表达，仍随排版保存。共同编辑与两种原生文件重开的验证见 `tests/test_origin_ggplot_shared_edits.py`。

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

## 默认图幅：先用脚本自己写的尺寸（2026-12-29 修订）

图幅依次取：用户手填 → 脚本运行时实际存这张图的尺寸 → 脚本里写死的尺寸 → 当前规范单栏宽、3:2（#2904）。
只按单栏宽预填时，按 12.2 × 6.5 英寸设计的图会被画在 80 × 53.3 mm 里，文字把绘图区挤没（诊断包 TVD-87FG）。

- **以运行时为准**（请求带 `frame_auto`，用户没手填才带）：桥在 grid 的 `before.grid.newpage` 钩子里读已打开的设备有多大，
  所以变量、函数传参、循环、`pdf()` / `png()`、`cowplot::save_plot` 一视同仁，不必逐种写法去认。先取与被捕获对象
  `identical` 的最后一次；对不上时，全部存图同一尺寸才用它，否则不猜。只 `print` 到 `Rplots.pdf` 的不算：按「文件名是 `Rplots.pdf` 且尺寸等于 `pdf.options()` 默认值」判，尺寸不同的照常记录（脚本显式按默认尺寸存 `Rplots.pdf` 时同样退回初值）。脚本跑完即撤钩子。
- 实际图幅随 `script_end` 屏障报回，会话据此固定 `GgplotTarget.frame_pt`，写回重放按同一尺寸画。
- 连接已有 R 会话时脚本不由我们运行，仍用下面读源码的结果。
- 对话框里显示的初值来自读源码：`engine/foreignoutputs.r_figure_sizes`，只读源码、不运行；经 `GET /api/native/ggplot2/runtime` 的 `sizes` 交给对话框。
- 先看这个图形对象自己的 `ggsave`，再看全脚本唯一的那一种；没有 `ggsave` 才看 `pdf()` / `png()` 等设备。
- 只认写死的数与乘除换算；变量、读不懂的单位、只写一边、超过 50 英寸都当作没写，初值退回单栏宽；运行时仍按实际存图的尺寸画。
- 比页面大的图由既有的自动缩放等比放进页面，不另做处理。

## Windows 重放：共用一份只读 R 副本（2026-12-12 修订，**已采纳：用户当日裁决，进 1.0**）

关联：#2775。取代「已知不足」第一条。POSIX 不变。实现在 `engine/nativeggplot_runtime.py` 与 `fixtools/winappcontainer.py`，看护 `tests/test_nativeggplot_runtime.py`。

### 要解决的问题

Windows 上每次重放都把整个 R 安装和每个库目录里的全部包复制进一次性工作区，再对整棵树跑两次 `icacls /T`，用完即删。预览、提交各做一次。

- 实测（job 150108181143、150108180945，GitHub windows-latest）：磁盘慢时约每秒 25–30 项，120 秒仍在复制，重放还没开始；前一条用例的预览平时全程约 17 秒。
- 同一份现场还显示，每次重放另外复制约 290 项字体（含目录）。
- 统计（#2775）：约 319 个 Windows R 任务里有 9 次超时。这 9 次没有现场，不能逐一归因。已知不属于这个原因的：#2753 停在状态查询，#2779（job 150113891482）停在 R 会话首次启动，两者都还没走到重放，本方案修不了。
- 由代码推断、未实测：用户装的包越多越慢，装了几百个包时可能要等很久。

### 决定

1. **副本与工作区分开**。R 运行时、包库和重放用到的系统字体放进 `data_dir()/cache/ggplot-r/<键>/`，跨次复用；字体按文件单独增补，不参与整份的键。项目副本、脚本、临时目录和输出仍在一次性工作区，每次新建、用完即删。
2. **隔离进程对副本只读**。
   - 一次性 AppContainer 不变：每次新名字、新 SID，只对自己的工作区有修改权限，仍然没有网络 capability。
   - 进程另带一个 Tavotto 专用的自定义 capability SID，副本目录只对它授予读取与执行（RX）。授权打在空目录上，文件靠继承获得，不跑 `/T`。
   - 副本不打 Low 完整性标签。
   - `test_configures_no_capabilities…` 钉的「零 capability」改为「恰好这一个、且不是系统网络 capability」。
3. **「必须在工作区内」的检查是改判据，不是删除**。父进程与 broker 两处的 `_workspace_command`：工作目录仍必须在工作区内；程序必须在本次核验过的副本内。
4. **R 侧垫片**。`ggplot_windows_profile.R` 在建副本时拼进 base `Rprofile`；`normalizePath` 除工作区外再认副本这一个根。
5. **新鲜度：每次重放前都重新核，核不过就不用**。
   - 键由这些内容算出：R 路径与版本、各库目录路径、每个源文件的相对路径 + 大小 + 修改时间、垫片内容、副本格式版本。任何一项变了就是新键，旧副本不再使用。
   - 副本完成时记下自身清单，使用前按大小 + 修改时间再核一遍，防止副本被别的程序改过。
   - 建副本前后各扫一次源目录，两次不一致就作废重来，避免拷到安装到一半的包。
   - 清单另记每个文件的内容哈希，取自复制时从用户安装里读出的字节。每个 Tavotto 进程第一次使用某份副本前逐个核对哈希，之后只比大小和修改时间，免得每次重放都把整份副本读一遍（装几百个包时要多花几秒）。字体同样按进程首次使用核对内容。
   - 副本目录、字体目录本身是重定向（符号链接 / junction）就不用，只删链接本身。
   - 已知边界：同一进程运行期间，有人保留大小和修改时间改掉副本里的文件，要到下次启动才发现；用户安装里这样改过的文件也认不出来。能这样改的程序同样能直接改用户的 R 安装。重放结果仍要与当前图逐项比对，对不上照旧不写回。
6. **建副本**：在旁边的临时目录建好、核完再改名；同一个键加锁，只建一次。重定向（符号链接 / 重解析点）照旧拒绝。
7. **清理**：每个 R 安装只留最新一份；没有重放在用时才删；30 天没用过的删掉；启动时清掉没建完的残留。
8. **失败时**：副本建不成或授权失败，退回整份复制，写回照常可用，只是慢；R 从副本里起不来时（隔离进程连 Tavotto 自己的包都没加载完），本次会话不再试副本。隔离本身建立不起来，仍报 `script_export_r_source_unavailable`。
9. **耗时日志**：核验、建副本、建工作区、每次 R 运行各记一条耗时，不含路径和包名。

### 实测依据

一次性探针，不合入（GitHub windows-latest，R 4.5.3，3870 个文件、226 MB，run 48828161824）：

| 副本授权 | 进程能否启动 R | 改 / 追加 / 新建 / 建目录 / 删 / 重命名 / 改权限 | 副本是否变化 |
| --- | --- | --- | --- |
| 不授权 | 不能（DLL 加载被拒） | — | 否 |
| 专用 capability，进程带着它 | 能，ggplot2 / svglite / systemfonts / jsonlite 均可加载，出图成功 | 全部被拒 | 否 |
| 专用 capability，进程不带 | 不能 | — | 否 |
| 宽泛的「受限应用包」SID | 能，同上 | 全部被拒 | 否 |

耗时：

- 同一任务里复制整份用了 3.4–11.6 秒，逐个读取副本清单约 0.1 秒。
- Windows Lab 上 3500 个小文件：复制约 3.5 秒，两次 `icacls /T` 合计约 4 秒，扫描 0.02 秒。

**没有验证的**：探针的程序在副本内、工作目录在工作区内，但两者同在一个父目录下；中文 / 带空格路径、Windows 10、企业策略限制、几百个包的真实安装、R 包自己往安装目录写文件的情况，都没试过。

实现后的真 R 实测（GitHub windows-latest 八组，run 48843258196，400 次重放，无一次退回整份复制）：

- 复用副本 393 次：全程中位 5.4 秒，最慢 11.0 秒；其中核验副本中位 0.24 秒。
- 新建副本 7 次：12–24 秒，其中复制 R 与包约 1.5 秒，首次增补字体 5–15 秒。
- 副本在中文加空格的路径下、以及 R 读不了副本时退回整份复制，都由 `test_owned_r_source_export_checks_the_captured_scene` 在真 R 上看护。
- CI 的副本放在 runner 的临时盘，不代表用户电脑的磁盘；Windows 10、企业策略限制和几百个包的真实安装仍没有验证。

### 行为变化

- 用户脚本在重放里往 R 安装目录写东西（例如脚本里有 `install.packages()`），以前写进一次性副本会成功，以后会被拒。给它一个空的、可写的包库放在最前面；仍失败则按现有规则不写回。
- 磁盘：副本会长期留着，大小约等于 R 加全部已装的包，以前是用完即删。
- 用户装或更新一个包之后，下次写回要重建副本。重建先按整份复制做；能否对没变的文件用副本之间的硬链接省掉复制，留到第二期实测后再定。

### 排除的做法

- **对用户的 R 安装直接授权或建硬链接**：会改到用户 R 目录的权限（硬链接与原文件共用同一份权限），不可接受。
- **固定一个长期的容器 SID**：两次并发重放能互读对方的工作区。
- **授权给宽泛的「受限应用包」SID**：也能用，但本机任何同类进程都能读副本；专用 capability 同样可行且更窄。
- **只复制会话加载过的包**：R 本体就占大部分文件，救不了慢盘；漏掉间接用到的包还会让重放失败。
- **只加长等待**：用户仍要等，装包多时更久。

### 实施与验收

1. **第一期**：第 1–9 条。看护：改坏副本 / 删副本文件 / 源目录多一个包 / 建到一半中断 / 两次重放并发 / 正在使用时触发清理，各一条用例；字体只增补新出现的，已有的不重复复制；真 R 在 `Native ggplot2` 的 Windows 各组上跑；Windows Lab 上带中文与空格路径跑。
2. **CI 共享副本**：每条用例有自己的数据目录，副本放在里面仍会每条建一次，只把每条的 2 次以上降到 1 次。因此给测试一个只认环境变量的副本位置（`TAVOTTO_R_RUNTIME_CACHE_DIR`），整个任务共用一份。产品界面不暴露它。
3. **第二期**（按第一期的耗时日志决定）：起 R 会话后在后台提前建副本；重建时复用没变的文件；等待时显示进度并允许取消。

## 与已有 ADR 的关系

- **0008**：不另起认证；MCP 授权是它的增补，已写进 0008。
- **0127**：沿用「桌面用户发起」是执行授权边界的判据，`_desktop_initiated` 是同一个函数。
- **0072**：混排 PDF 与归档图的导出走 RenderCore，不新增 PDF 后端。
- **0182**：共用项目文档、Figure 归档与便携包容器；原生 R 图在包里只带归档，不带可执行授权（见 0225）。
- **0217**：用户在桌面授权的活 R 图可以绑定到已存排版，由持有捕获的桌面服务在同一次 `write_canvas` 里核对并连同导出快照一起写入，任一步失败保留先前版本。
- **0211**：自动保存不得把有效的归档引用清掉（停掉 R 会话后曾出现，已修并有回归）。

## 已知不足与后续

以下来自 #2067 审查，不阻塞豁免，但应排期：

- Windows 重放每次整份复制 R 运行库到一次性工作区，再对整个工作区跑 `icacls /T`；运行库大时 60 秒超时会触发（`winappcontainer.offline` 里 `timeout=60`）。需要缓存或硬链接式的只读共享。**已由「Windows 重放：共用一份只读 R 副本」解决**；整份复制只剩作退路。
- 重放 120 秒上限（`execute(..., timeout=120)`）且**不可由用户取消**。需要接入取消。
- `.github/workflows/native-ggplot.yml` 只在 PR 上跑（另有手动触发），没有定时跑；它装的 ggplot2／svglite／jsonlite 取 CRAN 最新二进制，**版本未钉**，与支持矩阵里的实测版本可能漂移。
- 「用 R 运行」的图幅仍要用户填；对象名已可留空自动找（见下「准备步骤」）。
- 编辑项仍是逐项加的；支持矩阵是唯一的事实来源，新增项必须带真实 R 验收和反证。
- 真实 R 验收只在 Apple Silicon、Intel macOS、Windows x64 的成品上做过，Linux 上没有验过。

## 修订：画布样式的字体与字号作用于 R 图，R 图可用具体字体名（2026-12-14，#2902，用户 2026-12-14 同意）

来源：v1.0.0 真机验收。排版里左 matplotlib、右 ggplot2，画布样式设为 Times New Roman 9 pt；R 图不跟着变，
导出混排 PDF 里有三套字体（`pdffonts`：TimesNewRomanPSMT 系、Times-Roman / Times-Bold、Helvetica / Helvetica-Bold）。
本节只改「图内字体」这一块；其余决定不动。

### 实测事实（本机 macOS，R 4.6.2、ggplot2 4.0.4、svglite 2.2.2；`pdffonts` 为 poppler）

- 目前适配器的 `fontfamily` 字段是封闭枚举（`sans-serif / serif / monospace`，`strict_options`）。具体字体名在 `planStyle` 里进 `unmappable`，
  直接请求会得到 `The requested native R text style is unavailable.`（HTTP 500）。`unmappable` 没有任何界面出口。
- 图标题、四边轴标题、刻度组暴露 `fontfamily` 与 `fontsize`；**图例标题与图例条目（`legend_text`）没有这两项**（只有颜色等），副标题、图注的 role 是 `text`。
- 同一张图用 `grDevices::cairo_pdf` 直接画：family = `"serif"` → `Times-Roman`，`"sans"` → `Helvetica`，`"Times New Roman"` → 嵌入 `TimesNewRomanPSMT`。
  即 Cairo 设备认具体族名，不需要换 PDF 后端，也不经过 PDF 后处理改字体。
- 没有 `library(systemfonts)` 手工注册字体的必要：`systemfonts::match_fonts("Times New Roman")` 与 matplotlib 取的是同一个 `Times New Roman.ttf`。
  这条只在装了该字体的机器上成立，所以下面的判据是「核对」，不是「假定」。

### 决定

1. **映射只有一处**：仍是 `stylePresets.planStyle`（样式 role × prop → 各面板 override），不另造第二套。样式的 `title / axis_label / ticks` 三行的 `fontfamily`、`fontsize`
   对 R 图的同 role 元素生效，字号沿用现有透镜（页面 pt ÷ 面板缩放比）。样式里的字体若是 `{primary, fallback}` 选择，R 取 `primary` 第一项，`fallback` 不传。
   结果仍是这张图的 override（进排版、可撤销、可「恢复原样」），**不写回 R 脚本**；写回仍只走原有「预览 → 确认提交」。
2. **R 图的 `fontfamily` 接受具体字体名**：字段增加 `installed_family: true`（不再是封闭枚举，`options` 仍列三个通用名与原值）。
   R 侧唯一判据：`systemfonts::font_info(family = 名)` 返回的 `family` 与请求名大小写不敏感相等才算可用，规范写法取 systemfonts 返回的拼写；
   不相等（没装、被系统悄悄换成别的脸）一律**不接受**，不做「最接近」替换。粗体、斜体沿用既有字重 / 字形字段，随族取同族的粗、斜体。
   manifest 为这个字段回报 `resolved_family`（通用名解析后的真实族名，如 serif → Times），供下面的检查与界面使用。
3. **字体不可用不让渲染失败**：具体名在这台机器上不可用时，该元素保持原字体，渲染照常返回，`warnings` 带一条 `native_font_unavailable`（族名参数，不含路径）。
   文档里的 override 名字原样保留（换到装了该字体的机器就生效，与 ADR 0164 同一规则）。不先试后退、不重试。
4. **检查新增 `figure-font-inconsistent`**（两侧求值器同源：`engine/preflight.py` ↔ `web/src/lib/preflight.ts`，`tests/golden/preflight_vectors.json`，
   同源对总表加一行）：
   - 主语：一份排版里**每张可判的面板的正文字体**。面板正文字体 = 该面板画出来的文字元素（title / axis_label / ticklabel / legend_text / text）按元素数取多数的实际族
     （R 取 `resolved_family`，matplotlib 取 manifest 的有效 `fontfamily`；名字大小写折叠，`Times New Roman / TimesNewRoman / TimesNewRomanPSMT` 视为同一族，别名表复用规范 `latin_accepted`，不另立）。
   - 判据：两张及以上的面板，正文字体不同 → 命中；对象 id 带上所有相关面板；位图面板、没有精确 manifest 的面板不参与（如实写 `not_verifiable`，不假装通过）。
   - 等级：默认 `suggestion`；**期刊（或规范）对字体有要求时升级为 `warn`**，升级写在各 profile 的 severities 表里，阈值与升级条件不写进求值器。不提供自动修复（修法是画布样式统一字体）。
5. **界面说明「哪几处没跟着改」**：`planStyle` 已经算出的 `unmappable` 与 `unrendered`（R 会话已结束、只剩归档预览的图拿不到 manifest），
   在画布样式面板里汇成**一句话**（用户可见文案先过 agy，再给用户看浅 / 深截图；不加横条、不撑大卡片；明细放悬停）。
   至少包含：图例标题与图例条目的字体（适配器暂无入口，见下）、会话已结束的 R 图（需要重新「用 R 运行」）、具体字体在本机不可用的元素。

### 边界与不做

- 不改用户的 R 脚本；写回只走既有事务，且 `fontfamily` 具体名的源码写回**不在本期**（只有 override，随排版保存与导出）。
- 图例标题、图例条目、副标题、图注的字体 / 字号：适配器今天没有入口（实测见上）。本期**不**宣称已覆盖，进第 5 条的说明。
  给图例加入口要重排原生图例（列数、间距、条目顺序都依赖它），所以另立一期。**用户 2026-12-14 裁决：图例字体（标题与条目的 `fontfamily` / `fontsize` 入口）作为「下一期」，紧接着本期之后做**；
  在那一期合入之前，图例照第 5 条如实说明「没跟着改」。
- 不支持矩阵之外的主版本组合；支持矩阵 `operations` 在实现 PR 里加一行「画布样式的字体与字号、具体字体名」，不在本 ADR 复制清单。
- 「导出缩放不套用」「原图导出 WYSIWYG」的既有决定不动。

### 失败兜底

| 情形 | 行为 |
| --- | --- |
| 具体字体本机没装 / 被系统换脸 | 元素保持原字体 + `native_font_unavailable` 警告；override 保留名字；预检的 `font-family-substituted`（按实际画出的族判）照常提示 |
| R 会话已结束，图只有归档 | 样式不改这张图，进第 5 条的一句话说明；导出仍用归档，不静默改 |
| 样式里没有字体 / 字号 | 不生成对应 override，R 图原样 |
| 重放 / 写回时字体不一致 | 既有规则：对不上不写回，图内改动仍在、仍可导出 |

### 看护用例

- `tests/test_native_ggplot_details.py`（真 R，进 `Native ggplot2` 的 details 组）：Times New Roman 样式作用于 R 图的标题、轴标题、刻度；
  导出混排 PDF 后 `pdffonts` 只出现 TimesNewRomanPSMT 与 TimesNewRomanPS-BoldMT 这一套（与 matplotlib 面板同名），不再有 Helvetica / Times-Roman；
  冷重开后再导出同样成立；未装字体的名字走 `native_font_unavailable` 且渲染不失败。反证：把具体名判据改成「不核对直接放行」，未装字体用例随即失败。
- `web/src/lib/stylePresets.test.ts`：具体字体名与 `{primary, fallback}` 选择映射到 R 元素，图例元素进 `unmappable`。
- `tests/test_preflight_font_consistency.py` + `web/src/lib/preflight.fontConsistency.test.ts` + golden 向量（同一份向量两侧各跑一遍）。
- 界面说明：组件测试断言文案只有一句、列出的项与 `planStyle` 的 `unmappable` / `unrendered` 一致。

### 分期

1. 画布样式映射 + 具体字体名（含 `resolved_family`、`native_font_unavailable`、支持矩阵一行、真 R 的 `pdffonts` 用例）。
2. 检查 `figure-font-inconsistent`（两侧同源 + golden + 各 profile severities）。
3. 界面一句话说明（agy 评审、浅 / 深截图）。
4. **下一期（用户 2026-12-14 裁决）**：图例标题与图例条目的字体 / 字号入口（重排原生图例，保留列数、间距、条目顺序与键样式）；合入后第 5 条说明里不再列图例。
