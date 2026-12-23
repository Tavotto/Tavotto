# Agent 绘图评测集（ADR 0223 第 1 期：参考图 + 题库 + 评分骨架）

沿用 `scripts/eval/vector_edit/`、`scripts/eval/mechanism/` 的约定：题库 `corpus.json`（`hx_build_corpus.py` 生成，改题改生成脚本再重新生成，单测核对一致）、判据与评分是纯函数、结果每次运行一行 JSONL、不进 CI、不在 PR 里跑。库模块都带 `hx_` 前缀（与那两个目录里同名的 `harness` / `predicates` / `build_corpus` 不撞）。

**本期没有任何模型成绩**：`Aref`（标准答案走一遍评分）与 `Mut`（故意写坏的变形）都记 `simulated: true`，证明的是「题库 → 铺图 → 核对门 → 各指标」这条链是通的、指标有牙齿，**不是 Agent 能不能画对**。真模型每次跑之前先问维护者用哪个模型与额度（ADR 0223 §十 第 6 条）。

## 口径（2026-11-30 晚调整：易编辑为主线）

- **标准答案以原生元素为主**：形状 / 箭头 / 文字，按语义命名、进同一个示意图框、**全部锚点定位**（根零件锚在框左上角，其余锚在已有零件上，没有绝对毫米坐标），颜色按角色取缺省调色板 C（白底，不用暖色）。
- 参考图 30 张：**20 张自绘（`native`，用我们的原生零件）+ 10 张外来风格（`foreign`，手写 SVG，不用我们的任何零件）**，三档各 10 张，外来风格在每档都有。B 类（复刻）因此不会退化成「复原自己的输出」：外来风格的图和我们的零件对不上，图像指标是真的低（见下）。
- 许可：项目自绘的参考图 provenance 写 `license: repo-license`（随仓库许可，不另作承诺）；第三方素材只收 `CC0-1.0` / `PD`（本期没有第三方素材）。

## 里面有什么

| 文件 | 作用 |
| --- | --- |
| `hx_refs.py` | 30 张参考图的定义：标准答案条目批（原生元素）+ 描述；外来风格另有 `expect`（图里实际有的组成清单） |
| `hx_native.py` | 原生零件写法：`membrane` / `receptor` / `channel` / `pump` / `nucleus` / `mito` / `stack` / `beads` 等，都是形状 + 线 + 文字，锚点定位、语义命名 |
| `hx_palette.py` | 调色板 C 的角色色（膜 / 膜蛋白 / 可溶分子 / 核酸 / 细胞器 / 强调 + 中性槽） |
| `hx_foreign_svgs.py` → `foreign/*.svg` | 10 份外来风格 SVG（扁平图标、手绘线稿、渐变块面、深色线条各数份） |
| `hx_build_refs.py` | 原生条目批 → 引擎铺对象 → `hx_render` 画 PNG；外来 SVG → `rsvg-convert` 转 PNG；都写 `refs/<id>.provenance.json` |
| `refs/` | 参考图 PNG 与出处（来源 / 作者 / 许可 / 取得日期 / sha256 / `style` / 生成器与输入） |
| `hx_build_corpus.py` → `corpus.json` | 75 题：A 按描述画 30 · B 按参考图复刻 30 · C 改参数 15（其中 5 道自带起点：核壳颗粒 3、金刚石晶胞 2，不挂参考图） |
| `hx_predicates.py` | C 类的判据谓词（条目批口径；另有三条每题隐含：没点名的条目原样、没被删、没多出来） |
| `hx_score.py` | 评分指标（见下） |
| `hx_edit.py` | C 类：起点落进排版、从**最终排版对象**判成败（容许引线跟随）、失败归因 |
| `hx_render.py` | 评测用渲染器（matplotlib Agg）：画布对象 → PNG / 灰度。**不是产品渲染**（`tavotto_layout_render` 是第 2 期的事） |
| `hx_run.py` | `list` / `run Aref` / `run Mut` / `run Loop` / `run Replicate` / `run Edit` / `judge <jsonl>` / `report` |
| `hx_agent.py` | **真模型试跑**（`opencode run` + Tavotto MCP）：`run` / `rescore` / `audit-reads` / `sheet` / `probe-image` / `list-tools`（见文末「2026-12-03 第一次真模型试跑」） |
| `results/2026-11-30-local/` | 本次的 `Aref.jsonl`、`Mut.jsonl` |

## 题怎么出

- **A 按描述画**：一句中文描述 → 画布上的示意图。（2026-12-22 撤掉图元时一并去掉 5 道 `AG-` 题；历史结果里的 75 题含它们。）
- **B 按参考图复刻**：只给参考图 + 一句话（题面不含描述、不泄漏答案）。外来风格 10 张都有 B 题。
- **C 改参数**：起点 = 某张参考图的标准答案批，一句修改要求（膜缩短一半、受体头放大一倍、离子换强调色、配体放大两倍、形状换矩形、多加一个离子、整体粗线条、珠串缩短（从哪一端去掉都行）、膜加厚、改标签文字；核壳颗粒改壳厚 / 整体平移 / 改内核颜色并保留手改过的外壳色；金刚石晶胞改晶格常数 / 改原子半径）。**真模型改的是排版里的对象**（见下「C 类：改参数」）；`Aref` / `judge` 仍吃条目批（`reference`）。
- 入库的只有条目批、SVG 与 PNG。标准答案只用原生条目，不需要高级版组件。

## 评分（各项并列，不合总分——权重等拿到基线）

1. **核对门**（二值，硬门）：`vectoredit.propose_memory` 返回 ok（引擎已含可编辑性五条、路径质量、命名分组、文字压对象等）。不过 = 0 分。
2. **硬失败审计**（引擎核对没覆盖的几条）：箭头穿过标签、无关的带箭头连接线交叉、文字出页、位图。有任何一条 = 这题不算成功。
3. **易编辑**（权重最大）：重名数、无名数、进命名分组的占比、原生元素占比、文字是否一框一标签、**锚点占比**（`sibling` 锚在零件上 / `frame_rooted` 只锚框 / `absolute` 写死毫米；箭头两端都锚在零件上的占比）、样式变量引用（第 3 期才有 → `not_applicable`）。
4. **参数 / 位置扰动**：对每个形状的尺寸、每个有偏移的位置做 ×0.8 / ×1.2，重铺并过核对，统计仍通过的比例。
5. **组成清单 F1**：确定性代理（形状种类 / 文字内容 / 箭头各成「词」的多重集合；外来风格按 `expect` 清单，候选词认哪个都行）；模型逐项判有 / 缺 / 多的钩子是 `hx_score.COMPOSITION_JUDGE`，现在为空。
6. **轮廓 IoU / SSIM**：按内容外接框裁开、等比缩进同一画框，轮廓膨胀 2 px。原生题比同一次运行里重画的参考；外来风格比参考图 PNG 本身。SSIM 在大片留白的图上很钝，主要看 IoU。
7. **图元驱动占比**：**中性记录**，不是加分项。**「人认得出」**：需要模型盲评与抽样人评，返回 `not_applicable`。

## 跑法

```sh
export PYTHON=/path/to/python                  # 要有 matplotlib、numpy、Pillow
export TAVOTTO_FONTS_DIR=<批准字体目录>        # 文字量宽要；源码树里先 python scripts/fetch_fonts.py
export EVAL_RESULTS=$PWD/scripts/eval/harness/results/<日期-标签>
python scripts/eval/harness/hx_run.py list
python scripts/eval/harness/hx_run.py run Aref          # 约 15 分钟（含 1500 次扰动重铺）；--no-perturb 约 1 分钟
python scripts/eval/harness/hx_run.py run Mut
python scripts/eval/harness/hx_run.py run Loop         # 闭环的工具层接线自检（不叫模型）：plan → apply → render + 额度，另有「额度用完」演练
python scripts/eval/harness/hx_run.py run Edit         # C 类的工具层接线自检（不叫模型）：标准答案判成功、反例判失败且主类对得上
python scripts/eval/harness/hx_run.py judge <模型产出.jsonl>   # 每行 {"task": 题号, "items": [...]}
python scripts/eval/harness/hx_foreign_svgs.py && python scripts/eval/harness/hx_build_refs.py [--sheet 合图.png]   # 重画参考图（要 rsvg-convert）
python scripts/eval/harness/hx_build_corpus.py [--check]
```

## 2026-11-30 第一轮（`results/2026-11-30-local/`）：只有模拟 / 接线

| 模式 | 结果 | 说明 |
| --- | --- | --- |
| `Aref` | 75/75 | 标准答案过核对门、无硬失败；原生题的组成 F1、IoU、SSIM 满分（同一份东西比自己，只证明接线）；C 类 10 题的标准答案过各自判据 |
| `Mut` | 174 拦下 / 6 铺不出来 / 0 漏（共 180） | 每张图 6 类变形：删标签、删零件（连同悬空的依赖）、换形状、挪一个零件、标签压在零件上、箭头穿过标签。前四类必须让组成 F1 或轮廓 IoU / SSIM 变低，后两类必须被核对门或审计拦下；6 个「铺不出来」是挪过去撞上别的东西被核对门拦了，单列 |

**外来风格 10 张用我们的原生近似去比参考图 PNG**（B 类答案的上限参照）：轮廓 IoU 0.11–0.35，SSIM 0.63–0.81；组成 F1 8 张满分，`f08` 0.73、`f10` 0.95——这两张是我们的近似多画了引线 / 箭头，而参考图的清单里没有（拉低的是精确率）。这说明图像指标对「风格不同」很敏感，只能辅助，不能当唯一依据（ADR §6.3 已写）。

**易编辑指标（A 类原生答案，30 张）**：锚点占比（有零件锚点的条目 / 全部条目）平均 0.90、最低 0.76（`c03`）；无重名、无无名、原生占比 1.0。

**位置 / 尺寸扰动（A 类原生答案，30 张，共 1510 次）**：1463 次仍过核对，47 次不过（32 次是某个零件的偏移 ×0.8 / ×1.2，15 次是某个形状的尺寸 ×1.2 / ×0.8）。不过的几乎全是同一种：**零件移了 / 变大了，锚在它旁边的标签没有跟着让位，压到了零件或出了示意图框**（`text · 示意图框` / `text · 形状` 重叠）。这说明锚点只解决了「跟着走」，没解决「让位」——Agent 的闭环里「看」到标签被压之后要能改，harness 的核对要点名给出哪个标签压了谁（现在 `why` 已能给出）。

## 这一轮暴露的一个硬约束（要维护者 / 引擎侧决定）

**一个 `add` 最多 24 条（含示意图框）**，纯原生画法的一个零件就要 2–3 条（受体 = 杆 + 头 + 脚），所以复杂档的标准答案要靠减零件（核孔、珠串缩成 4–6 颗、不画二聚体头）才塞得进 24 条。跨批无法互相锚定（锚点只认同一批里先声明的条目），所以不能拆成两个 `add`。「原生元素 + 锚点」要真能画机理图，这条上限要放宽（比如含示意图框的批放到 60–80 条），或支持跨批锚在已落地的命名对象上。评测集现在是按 ≤24 条做的，放宽后可以补更细的版本。

## 与别的东西的关系 / 已知边界

- 本目录叠在 #2388（`feat/mechanism-e2e`：含机理图条目的 `add` 放宽到 24 条、免费条目 `item` 锚点贴图元）之上：主线现在一个 `add` 最多 12 条、没有 `item` 锚点，原生画法铺不出来。#2388 squash 合入后，只含本目录与一个测试文件的提交可以直接摘到新 main 上。
- 渲染器只认 `path` / `shape` / `arrow` / `text` 四种对象，填充规则不分奇偶；已目检 30 张，够评测用，不够当产品渲染。外来风格的 PNG 由 `rsvg-convert`（开发机工具）从手写 SVG 转出，文字用系统中文字体，字节不保证跨机器一致，所以单测核对的是入库文件的 sha256，不是重画后逐字节比。
- 「人认得出」「统一风格」「模型评审与盲评流程」「基线框架」是第 1 期验收里还没做的部分，要等真模型 / 样式变量。

## 闭环接线自检（`run Loop`，ADR 0223 第 2 期）

每张参考图的标准答案经插件的**真工具层**走 `tavotto_layout_scene → edit_plan → edit_apply → tavotto_layout_render`，核对额度随回包减少（方案 −1、写入 −1、截图 −1）、截图是一张真 PNG、`facts` 里有对象；
再对一张图做「额度用完」演练：第 7 轮方案、第 13 张截图被结构化拒绝；再演练「交付最好的一版」（best_version 原样交现有 edit_apply 写入）与会话级回到开始（逐字节回去）（`drawing_budget_exhausted`），回包里给出下一步。**不叫任何模型、不起 Chrome**，结果记 `simulated: true`（`results/2026-12-01-loop/Loop.jsonl`：30 张全过 + 演练过）。


## 参考图复刻接线自检（`run Replicate`，ADR 0223 第 4 期）

每道 B 题走插件的**真工具层** `tavotto_reference_attach → tavotto_reference_outline → tavotto_layout_edit_plan → tavotto_layout_edit_apply → tavotto_layout_render（对照图）→ tavotto_reference_finish`：
参考图从 `refs/<id>.png` 拷进临时项目目录（评测结束整个目录删掉），「模型」是**模拟**的——用标准答案条目批，结构清单由 `hx_run.mock_outline` 机械地从条目列出（不看图、不是真识别）；
外来风格（`style: foreign`）的清单项如实标 `approximated`，原生题标 `replicated`。逐项核：接收不扣额度、回包带清单、对照图在、交付说明点名了近似项，再把同一份条目批过原评分（核对门 / 硬失败）。
**不叫任何真模型**，记 `simulated: true`（`results/2026-12-02-replicate/Replicate.jsonl`：30 题全过）。它证明的是接线与「核对通过率不降」——复刻流程没有绕开任何核对；**真模型的复刻质量（结构相似度、认得出）要等维护者批额度后再测**。

## 2026-12-03 第一次真模型试跑（`results/2026-12-03-deepseek-flash/`）

**规模与口径**：模型 `opencode-go/deepseek-v4.1-flash`（经 opencode，凭据走 opencode 自己的登录，harness 不读密钥），被测提交 `542b6d484`，**12 题各 1 次**：A 9 道（simple 3 / medium 3 / complex 3）+ B 3 道（原生简单 `B-s01`、原生中等 `B-m01`、外来风格 `B-f01`）。AG（要高级版组件）与 C（改参数）这次没跑。入口是 `hx_agent.py`（与 `Aref` / `Mut` 不同，**结果行标 `simulated: false`**，并带模型 id、Tavotto 提交号、`prompt_rev`）：

```
python scripts/eval/harness/hx_agent.py run --only A-s01-single-receptor,… [--timeout 600] [--budget-in 1500000]
python scripts/eval/harness/hx_agent.py rescore     # 不重跑模型：每行用自己的产物（runs/<run_id>/）重新评分；产物不在就报错退出
python scripts/eval/harness/hx_agent.py sheet       # 总览拼图（`overview.png`）：每题最终图；B 题左参考图、右成品
python scripts/eval/harness/hx_agent.py probe-image # 看图探测
```

**产物与运行号**：每次运行有不可变的 `run_id`（`<UTC 时间戳>-<题号>-r<第几次>`），agent 日志与最终项目放 `EVAL_RESULTS/runs/<run_id>/`（随结果入库，不放 /tmp）；结果行记 `run_id` 与 `artifacts`。同一题再跑、或换结果目录，都不会覆盖旧产物；`rescore` / `sheet` 只读各行自己的产物，缺了就报错，不回退到别的运行。本目录 12 行的 `run_id` 由当时的临时产物回填（每题只跑过一次，日志里的 token / 步数与结果行逐项对得上，回填后重评分与原行完全一致）。

**项目目录在仓库之外（2026-12-03 第二轮发现并修）**：opencode 把 git 根当边界，项目目录若在仓库工作树里，`external_directory: deny` 就不拦，agent 的 `read` / `grep` / `glob` 能读整个仓库（源码、评测答案）。第二轮（`results/2026-12-03-deepseek-flash-r2/`）因为项目目录放进了 `EVAL_RESULTS/runs/`，**B-f01（30 次）与 A-m02（2 次）读过仓库文件，这两行标了 `contaminated: true`，步数 / tokens / 成败不可与第一轮比**；其余 10 题查过轨迹，没有读过项目目录之外的文件。现在 agent 在 `EVAL_SCRATCH`（默认 /tmp，配进仓库会直接拒绝）下的目录里干活，跑完整个复制进 `runs/<run_id>/project`；实测项目外的绝对路径 `read` / `grep` / `glob` 都被 `external_directory` 拒，项目内相对路径读正常。`hx_agent.py audit-reads` 可对任一结果文件补查、补标（`rescore` 会保留标记）。

**原始日志入库**：`results/**/agent.log`（opencode 的事件流，含每步工具调用与结果）在 `.gitignore` 里单独放行，别处的 `*.log` 仍不入库；这样换一台机器也能 `rescore` / `audit-reads`。入库前扫过：没有密钥、令牌、本机 home 路径（日志里的 `AKIA…` 之类是渲染图的 base64 数据，不是凭据）；以后新增结果前同样扫一遍（`grep -E "/Users/|api[_-]?key|token"`）。

（这一版当时不支持 C 题；现在支持，见下「C 类：改参数」。）

每题一个临时项目 + `opencode run --standalone` + Tavotto MCP；agent 的 shell / 编辑 / 联网权限全关，只能走 MCP 工具（opencode 的 `read` 权限没关，和 `scripts/eval/vector_edit` 的 B 组一致，轨迹里记了每题读 `排版.json` 的次数）。独立进程组、不给 stdin、超时只结束自己起的进程；**额度 / 限流只认 opencode 的错误事件与 `Error:` 行**（第一版整份日志搜 `429` 误中了 token 计数，已改，`detect_limit`）。

**评分桥接**（`hx_run.score` 吃条目批，真模型留下的是排版）：对象类指标（审计 / 轮廓 IoU / 图元占比 / 易编辑的对象指标 / 样式变量引用占比）取最终排版里**相对初始画布新增**的对象；条目批类指标（组成 F1 / 相对锚点占比）只在「恰好一次成功应用、且是单个 `add`」时给——多次应用（比如先 add 再 set / move）一律记 `not_applicable`，不编数。样式变量引用占比按最终对象上的 `styleRefs` 统计。

**结果**：12 题核对门全过、硬失败 0；总 token 入 1,430,747 / 出 294,734 / cache 读 7,393,536（入只算 opencode 的 `input` 字段，不含 cache 读）；B 三题都走完 `attach → outline → apply → render（with_reference 对照图）→ finish`。看图探测答对了颜色，所以「看」的那一轮能量；opencode 的 JSON 事件流里看不到 image 块，只能靠行为探测判断。

**怎么读这些数**：
- **轮廓 IoU 不能当「像不像」用。** `B-m01` 的成品图肉眼和参考图几乎一致，IoU 却只有 0.13（`B-f01` 0.66）：它比的是细边缘（小膨胀）的位置重合，差几毫米就掉得很低。看「像不像」以组成指标和人评为主，IoU 需要校准（这不是模型的问题）。
- **`frame_rooted` 与 `sibling`（相对锚点占比的口径）**：`sibling` = 锚在**同批其它条目**上的位置（改一个零件，旁边的跟着走）；`frame_rooted` = 锚在**示意图框的角上**（可编辑，但零件之间互不牵连）；`absolute` = 绝对毫米坐标。`relative_share` 只算 `sibling`，所以 `A-c03`（20 个条目全锚在框上）是 0.0——**不是**写了绝对坐标，而是结构全挂在框上。
- **`unnamed`**：最终对象没有 `name`。条目没写 `frame: <框名>` 时，对象不进示意图框的组、也不起「形状 · xx」的显示名（12 题里 8 题如此，`A-m03` 71 个新对象里 70 个无名）；写了 `frame:` 的几题是 0。

**已知边界**：每题 1 次、模型 1 个、提示词 `prompt_rev=1`，只能看趋势，不能当成绩单；`tool_image_events` 恒为 0（见上），不是「没收到图」的证据。

## 2026-12-04 r3（`results/2026-12-04-deepseek-flash-r3/`）

只重跑被第二轮污染的 B-f01 与 A-m02，各 1 次，模型与提示词不变；被测提交含 #2565（项目目录在仓库之外）与 #2569（缺省照搬参考图配色）。总 token：输入 158,380、输出 40,378。

1. **隔离后两题都是 0 处污染**（`audit-reads`）。B-f01 从 r2 的 47 步降到 15 步（r1 是 19 步），输入 token 从 135k 降到 80k：证实 r2 的 47 步是读了仓库源码造成的，不是题难。
2. **缺省照搬后 B-f01 的配色对了**：清单给了 `palette_map`（膜 #F7C15A、受体 #127B96、圆 #10C9A1）、没写 `keep_reference_palette`，按 true 处理；成品是亮黄的膜、蓝色受体、绿色的圆，框级覆盖写在示意图框的 `styleTokens` 上。r2 同题清单写了 `keep_reference_palette: false`、没给 `palette_map`，成品是画布缺省的米色与浅粉。
3. **A-m02 的 F1 是 0.54（r1 0.68、r2 0.78）**：模型把 GPCR 画成了一个方块、膜画成两条细带，没有画成七次跨膜。这是模型画法的差异，不是评测或工具的问题；这次也不拿一次采样的 F1 说 #2569 / 隔离让它变好或变差。

**本机路径占位符**：入库前 `agent.log` 与结果行里的本机绝对路径换成 `<TREE>`（被测仓库根）/ `<SCRATCH>`（暂存目录），`rescore` / `audit-reads` 读回时还原成当前机器的路径、写回时再换成占位符（`hx_agent.scrub` / `unscrub`）。第一、二轮的旧结果没有改。

## C 类：改参数（真模型可跑）

```sh
python scripts/eval/harness/hx_agent.py run --type C          # 15 题各 1 次；要维护者批过模型与额度才能跑
python scripts/eval/harness/hx_agent.py run --only C-k01-thicker-shell,C-k02-move-particle,C-k03-recolor-core,C-d01-lattice-constant,C-d02-atom-radius
```

**起点**：题目的条目批（旧题取参考图的标准答案，新题自带 `start`）经引擎落进临时项目的排版；`setup_ops` 模拟「用户手改过」，`below` 点名的条目画在下层（金刚石的键）。起点画布与「条目名 → 对象 id」存 `runs/<run_id>/start.json`，`rescore` 用它。模型用 `tavotto_layout_edit_*` 改它。

**判成败只看最终排版对象**（`hx_edit.judge`），不看用了哪些工具：题目的 `predicates`（把对象读成条目样子后用同一套谓词）＋ `final`（圆心 / 相对位置 / 位移这类只有对象上量得出的）＋ 每题隐含：

- 没点名的对象：样式、文字、尺寸不变，没被删，没多出来；样式谓词只豁免自己授权的字段（`stroke_min` 另容许示意图框跟着加粗）。删了按同名重画的按名认，记进 `rebuilt`。
- **容许也要求的挪动**：锚在别的对象上的箭头 / 标签 / 零件，按引线跟随规则随目标挪（目标位置以最终排版为准；模型自己 `move` 到同一处也算对）。该挪没挪（或挪错）= 联动没跟上；不该挪却挪了 = 误改别的。没有锚点的对象位置不许变。点名的对象（含 `may_touch`）整条豁免，位置对不对由 `final` 量。
- 新出现的硬失败（箭头穿标签、文字出页等；起点本来就有的不算）。

**失败归因**：每条失败记录有 `success: false` 与 `failure: {category, all}`，计入分母；`report` 按类计数。

| `category` | 含义 |
| --- | --- |
| `param` | 参数没改对（含什么都没做） |
| `linkage` | 联动没跟上 |
| `collateral` | 误改别的 |
| `structure` | 画错结构（硬失败审计；A / B 什么都没画出来） |
| `gate` | 核对门没过（引擎拒收，一个字没写进去） |
| `tool` | 工具或额度错误（agent 错误事件、超时且没改对、usage limit、画图额度用完、基础设施错） |

主类按 `tool > gate > structure > param > linkage > collateral` 取一个，`all` 保留全部。回包文字认原因（`hx_agent.text_codes`）。「要不要做多部件配方」看的是 `linkage`（以及 `param` 里多部件的那几题）占比。

**接线自检**（`run Edit`，`results/2026-12-23-edit-wiring/`）：15 题的标准答案补丁经真工具层 `scene → edit_plan → edit_apply → render` 全部判成功，反例（当时 30 个）全部判失败且主类对得上。记 `simulated: true`：证明题、判据与归因有牙齿，**不是模型成绩**。

## 2026-12-23 改参数第一次真模型（`results/2026-12-23-deepseek-flash-edit/`）

模型 `opencode-go/deepseek-v4.1-flash`，15 题各 3 次，被测提交 `bd01c6f6a`；输入约 247 万、输出约 16.8 万 token。

| 口径 | 成功 | 文件 |
| --- | --- | --- |
| 跑的时候的判据 | 37/45 | `Agent.original.jsonl` |
| 改判据与跟随规则后，同一批成品重新评分（没有再叫模型） | 43/45 | `Agent.jsonl` |

**重新评分改了什么**（维护者 2026-12-23 定）：

- `C-n03` 珠串缩短（0/3 → 3/3）：题面没说从哪一端去掉，模型从两端各去 2 颗。现在只要求剩下的是原来连着的 6 颗、没被动过；题面补了「从哪一端去掉都可以」。**这三次用的是旧题面。**
- `C-n10` 膜加厚（0/3 → 3/3）：旧跟随规则要求膜上的蛋白跟着膜的上沿走，会偏离膜中心，模型特意把它们改回了正中。跟随规则已改成跟中心（ADR 0208 2026-12-23 修订），判据按跟随规则算，随之改对。**这三次是在旧规则下跑的**，新规则下模型的表现没有测过。

**剩下的 2 次失败**：`C-m01`、`C-s01-bigger-head` 各 1 次，模型自己给标签算了位移，和自动跟随的位置差约 1 mm / 0.5 mm。核壳颗粒与金刚石晶胞 5 题 15 次全过。

**结论**：没有一次是「多个部件算不过来」，不做多部件配方。单一模型、每题 3 次，只能看趋势。

`audit-reads` 曾标出 5 次「读过项目目录之外」，逐条对过完整日志：都只读了自己的项目，是日志里的路径写法让它误判，所以这里没有保留标记。原始日志约 11 MB，没有入库，因此这份结果不能在别的机器上 `rescore`。
