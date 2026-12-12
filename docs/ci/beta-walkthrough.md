# 交付前走查（beta walkthrough）

每次把 beta 交给用户之前，**先在打好的安装包上**把维护者最近反复撞到的几条用户路径走一遍，
每一步有机器能核的通过条件、浅 / 深两张截图。目的只有一个：自己整齐的测试图复现不了、
真实论文数据一上就出的毛病，交付前就让它自己现形。

- 脚本：`scripts/beta_walkthrough.py`（隔离、造样例、起停后端、写报告）+ `scripts/beta_walkthrough_ui.mjs`（Playwright 驱动）
- 样例：`tests/fixtures/ugly_real/`（全部合成；每个样例对应哪条用户反馈见它的 README）
- 它**不是**CI 门禁：不进 `.github/`，不替任何现有套件；是交付前的人工 + 机器联合清单。

## 怎么跑

```sh
# 打好的 macOS 包（起包里的 sidecar，与 web/e2e 的 TAVOTTO_EXE 同一条命令行）
python scripts/beta_walkthrough.py "/Applications/Tavotto beta.app" --out ~/walk-$(date +%m%d)

# 开发时跑源码树（前端要先 `python scripts/build_frontend.py`；解释器要带 matplotlib）
python scripts/beta_walkthrough.py --source --python .venv/bin/python --out /tmp/walk

# 带 Pro 授权码，才会执行一键排版那一步（会真的向授权服务器激活，请自己决定要不要给）
python scripts/beta_walkthrough.py <包> --license-code <授权码>

# 对另一棵源码树（比如别的分支的 worktree，前端要先构建出 web/dist）
python scripts/beta_walkthrough.py --source --source-root /path/to/worktree --python .venv/bin/python --steps merge-data

# 只跑几步 / 保留隔离目录 / 看着浏览器跑
python scripts/beta_walkthrough.py <包> --steps palette-bars,many-files --keep --headed
```

需要：`node`、`web/node_modules`（`pnpm install` 一次，里面有 `@playwright/test`）和 Playwright 的 chromium
（`cd web && pnpm exec playwright install chromium`）。不加任何依赖。Windows 包：把 `.exe` 路径给第一个参数即可
（假命令行写成 `.cmd`；Windows 上没有实跑过，见下面「还没做到的」）。

最后一行永远是：`通过 N / 未通过 N / 未执行 N（共 8 步）`；退出码非零，除非**全部**通过。
输出目录里有 `report.md`、每步 `<步骤>-light.png` / `<步骤>-dark.png`、`backend.log`、`driver.log`、`fake-cli-calls.log`。

## 隔离（不碰任何真实用户数据）

一个全新的临时目录里放：`HOME`、`TAVOTTO_CONFIG_DIR`、`TAVOTTO_DATA_DIR`（Windows 另有 `APPDATA` / `LOCALAPPDATA`），
`XDG_*` 也指进去；环境里所有 `TAVOTTO_*` / `ANTHROPIC_*` / `OPENAI_*` / `CODEX_*` / `CLAUDE_*` 先清掉再设。
配置里 `updates.auto_check = false`（打好的包在隔离环境里第一次启动会去查更新、联网，还弹「新版本」盖住界面——首次用 0.20 的包试跑时撞到过）。
硬开关：`TAVOTTO_NO_TELEMETRY` / `TAVOTTO_NO_JOURNAL_SYNC` / `TAVOTTO_NO_DIAG_UPLOAD` / `TAVOTTO_NO_CONTACT` 全为 `1`。
不调用任何真实 AI：订阅那一步用 PATH 前面的**假** `codex` / `claude` 命令行，只往日志里记自己被怎么调用，
不联网、不改任何登录。后端以 `TAVOTTO_INSECURE_NO_AUTH=1` 起（与 e2e 同口径：走查测界面行为，会话认证有 `smoke_app.py` 强制断言）。
本机自己的 Python 不许被被测应用找到（W3b 要缺包是确定的）：PATH 换成「假命令行目录 + 一个只含原 PATH 里非 Python 家族可执行文件的软链目录」（`python*` / `pip*` / `conda` / `mamba` / `pyenv` / `uv`……都不在），`SHELL` 指向一个不存在的路径（产品据此不去问登录 shell），pyenv / Conda 都在已隔离的 HOME 下。
不读、不写 `~/TavottoPrivateData`、`~/Library/Application Support/Tavotto` 或任何用户配置。
运行结束隔离目录整个删除（`--keep` 保留）。

## 三种结论，互不冒充

| 结论 | 什么时候 |
| --- | --- |
| 通过 | 这一步所有判据都量到了、都成立 |
| 未通过 | 至少一条判据量到了、不成立；`说明` 列把每条没过的写全（不是第一条不过就停） |
| 未执行 | 这一步没法执行：缺授权码 / 缺 Pro 组件、前置条件不成立、浏览器没起来、后端没起来、没选中这一步……`说明` 写原因 |

未执行不算通过：它进最后一行的计数，退出码照样非零。需要付费授权或闭源组件的步骤只认 `--license-code`，
没给就是未执行，不会悄悄当成通过。

## 八步与通过条件

选择器全部集中在 `beta_walkthrough_ui.mjs` 顶部的 `SEL`。界面改版（多选后的小清单、缺包卡片等）只改那一处。

| 步骤 | 做什么 | 通过条件 |
| --- | --- | --- |
| W1 `quick-layout` | 四张柱状图（`bars_*.py`）各运行、都放上同一张画布，点「一键排版」两次 | 排版后图两两不重叠；再点一次所有图的位置 / 大小变化 ≤ 1 px（收敛）。**要 Pro**：没给授权码 = 未执行 |
| W2 `merge-data` | 数据页，`merge_series/` 里四份连续的文件：a 好认、**b 第二行是单位（界面标「没认准」，排在选区当中）**、c 是 GBK、d 好认。① 点 a、Shift 点 d；② 点 a、Shift 直接点 b；③ 再框 a–d 后点「合并作图」 | ① 四份都被选上（当中的 b 不许无声被略过）；② a、b 两份都被选上；③ 出现「分别作图」「合并作图」，合并后画出图（`data-candidate-image=ok`）。三条判据各量各的，说明列写全 |
| W3 `missing-package` | 素材库里运行 `missing_pkg_invented.py`（import 一个虚构的包），再点准备卡的「稍后」 | 90 s 内**检查器之外**出现一个可见的、带「包名 / 安装 / 修复 / 依赖」字样的入口（现在是准备卡的「确认包名」）；全程不点检查器；点「稍后」收起后，脚本清单里仍有「待确认包名」状态。**注意：这一步在当前 main 上通过——维护者报的「入口藏着」没有复现**（见下） |
| W3b `repair-package` | 运行 `missing_pkg_repairable.py`（缺 `humanize`，纯 Python 小包）→ 准备卡「确认包名」→「核对包名」→「确认并安装」→「打开并运行」 | **前置**：连得上 PyPI（连不上 = 未执行）；第一次运行不能直接出图（出了图 = 隔离环境里本来就有这个包 = 未执行）。入口在检查器之外；装好后图真的画出来，图内元素里有 humanize 算出的「5.6 million」；Python 侧再核 `humanize` 真的装进了**隔离的数据目录** |
| W4 `palette-bars` | 运行 `bars_value_labels_edge.py`，样式 → 画布 → 配色 → Okabe–Ito | 柱子的填充色从脚本里的四种（`#888888 #0B6BB0 #0A9444 #A51C5B`）变成 Okabe–Ito 的四种（`#E69F00 #56B4E9 #009E73 #F0E442`），原色一个不剩 |
| W5 `ai-disconnect` | 设置 → 改图助手 → Claude 一行右侧的箭头（假命令行，显示「已连接」）→ 断开 → 确认（订阅的「断开」只在这里；数据页左下角 AI 胶囊里没有） | 出现确认窗；确认后 Claude 一行不再是「已连接」；Python 侧再核假命令行的调用记录里**没有** logout（断开只许让 Tavotto 不再使用，不许动命令行自己的登录）。前置条件（假命令行被识别成已连接）不成立 = 未执行 |
| W6 `many-files` | 把项目切到 64 个文件的文件夹，数据页，展开所有文件夹，清单滚到底 | 数据行 ≥ 50；清单能滚到底；最后一行完整落在清单可视范围内；没被左下角「用 AI 分析数据」的胶囊压住 |
| W7 `render-failure` | 运行 `render_then_break.py`，图上画布后关掉检查器、**不点图**；改写脚本源文件（`# W7-MARK` 那一行）让下一次渲染失败：① 加 `import squarify`（缺包，纯 Python 小包，在「已知包名」表里）；② 改成抛一句 105 字的 `ValueError`。注意：图上画布后默认处在图内编辑、且被选中（走查没有点它） | ①：屏幕上**每一处**写着缺包原因的文字都读得全（逐级量 scrollWidth/clientWidth、行数截断、是否在窗口内），检查器之外有「一键修复」，点**一次**之后什么都不再点，图自己重画（标题变成 Tiles 3）；Python 侧再核 `squarify` 真的装进了隔离的数据目录。②：整句报错（含尾部「共检查 4 个文件」）每一处都读得全，检查器之外有出路按钮（交给 AI 修复 / 重试渲染 / 查看详情），按钮四个取点都没被别的元素（如浮动工具条）盖住，**不点**它。**前置**：连得上 PyPI；改写后图直接画出来 = 隔离环境里本来就有这个包 = 未执行。要联网，装一次约 2–5 分钟 |

## 怎么读报告

`report.md` 一张表：步骤 / 结论 / 说明 / 截图（浅、深）。**先看未通过的截图**：说明里写的数字对着截图看。
未通过 ≠ 走查坏了：这几步就是为了让已知的毛病现形（例如 W2 在「没认准」的文件上 Shift 点不上、W6 的胶囊压住最后一行）。
走查本身出问题（驱动没跑起来、后端没起来）会写在报告的「驱动备注」里，所有受影响的步骤都是未执行。

## 还没做到的（诚实清单）

- **W3 没有复现「修复入口藏着」**：连在维护者报问题的那个包（beta be8eaa647f）上也没有——缺包脚本运行后准备卡直接给「确认包名」，收起后脚本清单里还有「待确认包名」状态，都在检查器之外；W3b 走完整修复也通过。可能是别的进入路径（脚本在 `main()` 里才 import、从别处打开脚本、项目有自己的 venv……）；要么那条反馈已在这个包里被修掉。
- W7 的触发方式：脚本改写后，只有处在图内编辑（图刚上画布的默认状态）的图才会自动重渲染；Esc 退出后不选中的图只显示「脚本已更新」角标、不重渲染（产品有意的规矩，`useEngineSync.renderTargets`），所以 W7 的 ①② 两段都留在图内编辑里改脚本、没有走「完全没选中」的路径（12-12 前 ② 先按了 Esc，于是永远等不到报错）。截断判据是「任何一处可见的原因文字被截断就不通过」，包括底部胶囊。
- W4 / W6 通过同样只说明量到的那几条：W4 量的是柱子填充色；W6 只量**滚到底时**最后一行与胶囊不重叠，没量滚动途中。
- 步骤标题写的是「AI 菜单」的，实际驱动的是设置里的连接列表（订阅的断开只在那里）。
- 一键排版（W1）要 Pro：没有授权码时只能是未执行。12-12 第一次带真实授权码跑，修了驱动的四处错：卡上「+」是 `[data-card-add]` 不是按钮；运行一张脚本会在它自己的新画布里打开，所以先把四张都跑完、再在最后那张画布上点另外三张的「+」；只数当前画布上看得见的顶层图（别的画布标签里的对象也挂在舞台里、尺寸 0 × 0），并只追踪放上去的那四张（排版会加序号对象）；每次排版都等 `/api/pro/quick-layout/plan` 返回再等取景补间停下才量，第二次排版比较的是图之间的相对位置（扣除重新取景的缩放）。
- 授权服务器对激活有频率限制：短时间内连续带码跑会得到 HTTP 429（记未执行），隔二十分钟左右再跑。
- 任务里说的「闭源组件」没有单独的参数：授权码激活后若 Pro 组件没装上，W1 记未执行（激活会占一个设备名额，走完驱动会调 `/api/license/release` 释放）。
- 机器上只有一个旧的 `Tavotto beta.app`（0.20.1b1）：拿它跑过启动路径（sidecar 起得来、隔离生效、页面能开），但它的界面比较旧（没有数据栏、运行后不开图内编辑），所以各步在它上面是未通过，**没有拿到一份当前版本安装包上的结果**。
- 只在 macOS（Apple Silicon）上实跑；Windows 包、假 `.cmd` 命令行、Windows 路径没有跑过。
- 教程纪元写死为 5（`ONBOARDING_FLOW_VERSION`）：纪元变了而这里没跟，新手引导会盖住页面，走查会在第一步就停；`src/lib/onboarding/e2eFlowVersion.test.ts` 看护的是 e2e 的那份，不是这里。
- 浅 / 深靠浏览器的 `prefers-color-scheme` 仿真（应用「外观」缺省是「跟随系统」），不是切设置。
- 只量事实，不判美观：截图要人看。
