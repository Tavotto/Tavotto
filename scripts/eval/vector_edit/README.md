# 矢量编辑评测：桌面改图助手（A） vs 编码 agent + Tavotto MCP 排版工具（B）

ADR 0212 §五：每期合入后重跑 0208 的评测任务集，另加编辑类任务。0208 那套评测此前没有建过，这里一并建了（「加对象」类题）。
结构、跑法、结果格式、密钥纪律沿用 `scripts/eval/fix_compat/`。不进 CI（单测只验题库与判据，见 `tests/test_vector_edit_eval_corpus.py`），不在 PR 里跑；被测模型要额度。

- **题库**：`corpus.json`（由 `build_corpus.py` 生成，改题改生成脚本再重新生成；单测核对两者一致）。31 题，每题一个合成小项目：
  一张合成子图（`FigM.pdf`，坐标轴矩形与坐标范围写死，数据点的页面位置有闭式解）+ 画布矢量对象 + 一句中文指令 + 可机判判据 + 一份标准答案（`reference`）。
  - 加对象（0208 类，6 题）：加箭头指向峰、加标注、加外框、加括号。
  - 编辑（13 题）：对齐 + 线宽、等距分布、统一颜色、相对改字号、合并两个圆、偏移、轮廓化、删除、改层级、编组、挪位置、旋转、改文字 + 颜色。
  - 难题（10 题，`hard-*`，2026-12-16 加）：不给选区、按颜色 / 位置 / 文字内容 / 序数指认，带干扰对象；全部改 7 pt、按颜色筛选、带条件改字号、删最右的圆、按内容挪位置、线宽批量 ×2、先对齐再竖向等距、定距 4 mm 排一行、跟标题同色、复制样式。
  - 对照（2 题）：要改脚本画的数据曲线颜色（不在画布矢量对象里改）、含糊指令——应进 `unhandled` / 不动画布。
- **成功判据**（`predicates.py`，只判结果不判用了哪个操作）：一列声明式谓词作用在改完的画布上；另有两条每题隐含的：没点名的对象与原来深相等（`may_change` 之外），
  除非题目允许（`may_add`）不许多出对象。浮点带容差。对照题的判据是「画布逐字段不变」。
- **A 桌面改图助手**：起真 `tavotto --desktop-sidecar`，经 `POST /api/ai/connections` 存一条 OpenCode Go 连接（`deepseek-v4.1-flash`），
  对每题 `POST /api/vector-edit/plan` 指令模式（canvas = 该题画布，selection = 题目给的选区，`locale: zh-CN`）→ 轮询到终态 → 把后端回的 `ops`
  经同一 sidecar 的 `{canvas, ops}` 端点算方案（项目里放了 `figm.py` 与登记表，子图量得出、数据锚点落得下），照 `vectoredit` 写回同一条规则落成改后画布再判。
  **落位口径**：方案卡勾选与前端指纹核对不在内。**主指标 = 判据过 且 `plan_ok`**（方案过产品自己的核对，桌面里「能点应用」的口径；2026-12-16 维护者定）。
  改图助手现在能新增标注 / 外框 / 简单图形，**加对象题与 B 组同一套判据判**（2026-12-16 起；此前按「不能新增」记作该进 unhandled）。开跑前先量一次子图预热（冷 worker 第一次量常超 20 s 时限）。
  **模型调用记录**：`trace_hook/sitecustomize.py` 只在评测起的 sidecar 里包一层 `changeplan._CALL`（只读、不改参数与结果、不记连接与密钥），
  每题的提示 / 回包 / 用量落 `traces/A/<题>-r<rep>.json`，结果行带 `calls` `requests` `usage` `models_called` `call_failures`。记的是配置里的型号，不是服务端回报的型号。
- **Aref（接线自检，不叫模型）**：同一条链路，`{canvas, ops}` 模式，补丁用题库标准答案（加对象题的条目包成一条 `add`）；记 `simulated: true`。用来证明「sidecar → 落位 → 判据」接线是通的，不是模型成绩。
- **B 插件 agent**：`opencode run --standalone -m opencode-go/deepseek-v4.1-flash` + Tavotto MCP（`codex-plugin/mcp/server.py`，`TAVOTTO_MCP_ROOTS` = 该题项目）。
  任务说明 = 题目指令 + 项目目录 / 排版名 / 画布 id + 选区 id（若有）+「请在 Tavotto 里改这个排版」。agent 的 shell 与文件编辑权限**关掉**（只能走 MCP 工具；否则它会直接改排版 JSON，测不到工具面）。
  结束后用 `layoutannotate.open_layout` 读排版判据。选区只有 A 有「选中」语义；B 里是写在任务说明里的 id。
- **轨迹**：每次运行一行 JSONL；A：`ops` `unhandled` `errors` `echo` `state/code` `wall_s`；B：`trajectory`（`tavotto_layout_*` 的参数与结果记全）`steps` `tokens_in/out` `final_text`；
  共有：`success` `predicate_detail`（每条判据的通过与说明）`stuck`（失败原因归类，规则在 `classify_a` / `classify_b`）。

## 跑法

```sh
export PYTHON=/path/to/python          # 要有 matplotlib；合并 / 偏移 / 轮廓化三题要 wasmtime
export PYTHONPATH=$PWD/src
export EVAL_A_API_KEY=...              # 只有 A 组需要（缺省读 OPENCODE_GO_API_KEY）；只经环境变量
export EVAL_RESULTS=$PWD/scripts/eval/vector_edit/results/<日期-模型>
python scripts/eval/vector_edit/harness.py list
python scripts/eval/vector_edit/harness.py run Aref              # 接线自检，不叫模型
python scripts/eval/vector_edit/harness.py run A --reps 1
python scripts/eval/vector_edit/harness.py run B --reps 1 --jobs 3 --timeout 600
python scripts/eval/vector_edit/harness.py report
```

B 组用 opencode 自己已登录的 OpenCode Go 凭据（`opencode auth`），harness 不读它。同一 (题, rep) 已有结果就跳过，可断点续跑；
基础设施故障打印 `INFRA_ERROR` 不记结果；输出里有 `usage limit` / `go-limit` 就停。opencode 报错时退出码也可能是 0，`agent_errors` 里查 `Error:`。

## 2026-11-27 基线（`results/2026-11-27-deepseek-flash/`，`deepseek-v4.1-flash`，Tavotto main d3b935210，每题 1 次）

**A 组（桌面改图助手，真模型）没跑成**：环境里没有 `EVAL_A_API_KEY` / `OPENCODE_GO_API_KEY`，按规矩不去翻别的凭据。需维护者 `! export OPENCODE_GO_API_KEY=…` 后
`harness.py run A`。A 的接线已用 `Aref`（题库标准答案走 `{canvas, ops}` 端点 → 落位 → 判据）验证通过 21/21，**这不是模型成绩**（`simulated: true`）。

**B 组分两档**：
- `B`：opencode 原样接 Tavotto MCP。**走不通**：排版工具把 `base_revision`、`echo_digest`、场景里的对象 id 只放进 `structuredContent`（server.py 头注释写明那是给 Codex 这类会把它交给模型的宿主），
  而 opencode 只把 `content` 文本交给模型。agent 拿不到 `base_revision`，`edit_plan` 反复 `layout_changed` / 参数缺失，直到超时。只跑了 4 题（3 超时、对照题 `ctrl-vague` 没动画布算对），不再多烧额度。
- `B2`：同 B，另经一个转发层把 `structuredContent` 也以文本附在工具结果后面（模拟「宿主把它给了模型」），**这一档当时才反映工具面本身**。
  内容文字修复（`fix/mcp-layout-content-text`）之后不再需要，**转发层（`mcp_proxy.py`）与 B2 的运行入口已删**；`B2.jsonl` 作为首轮数据留档，`harness.py rejudge B2` 仍能重判它。

| 合计 | B2 | B（4 题） |
|---|---|---|
| 编辑题 | 12/13 | 0/2 |
| 加对象题（0208 类） | 5/6 | 0/1 |
| 对照题 | 1/2 | 1/1 |

B2 平均 8.8 次工具调用、126 s、输入 token 3.5 万。失败三次：`distribute-h`（核对逼出与指令无关的改动）、`add-box`（外框没框住）、`ctrl-vague`（含糊指令照做了）。

**判据口径的一次修订（如实记）**：加外框题原判据「外框与子图框各边差 ≤ 4 mm」过严（agent 留 2–3 mm 白边就判失败）。改成「框住子图、每边最多留白 6 mm」（`new_box_covers`），
这两题 B2 重跑一次；原结果在 `results/.../superseded/B2-box-tol4.jsonl`（两次都失败）。重跑后 `add-box-and-title` 过、`add-box` 仍失败（外框顶边没盖住子图）。

## 已知局限（如实）

- 每题每组只跑 1 次；单次差异不要下结论。B2 的 21 题是同一份 agent 提示，不同题之间有随机性。
- B 组 agent 没有 shell / 文件编辑权限，但能读项目目录与调 MCP；`tavotto_health` 的输出会带出源码树路径，agent 偶尔试着去读源码（`external_directory` 拒绝了绝大多数）。
- B 组的「选区」是写在任务说明里的对象 id，不是 UI 里的选中态；A 组才有真选区。
- A 组没有复现方案卡勾选与前端指纹核对。Aref 31 题里有 3 题（add-text-at-peak、move-below-panel、text-and-color）的标准答案过不了产品核对，所以 Aref 上限 28/31；前两题判据另有正确放法，text-and-color 是 style 核对把对象原有的字体差异算成失败（另修）。
- 子图是合成的、坐标轴矩形写死；真实数据点量得出来（`add-arrow-peak` B2 成功，箭头尖离闭式解 0.0 mm），但没覆盖量不了的子图。

## A 组需要维护者给密钥后补跑

A 组（桌面改图助手，真模型）首轮因缺密钥**未跑**。维护者 `! export OPENCODE_GO_API_KEY=…`（或 `EVAL_A_API_KEY`）后：
`EVAL_RESULTS=…/results/<日期-模型> python scripts/eval/vector_edit/harness.py run A`。读结果时留意 `plan_ok`（核对）：判据按 `apply_ops` 落位，
不看核对，所以 A 可能比桌面里「能点应用」的实际结果乐观。

## 修复后的重跑（`EVAL_TREE=<被测 worktree>`：MCP / sidecar 用那棵树的源码）

首轮发现的产品问题已在两个分支上修了：`fix/mcp-layout-content-text`（工具结果的 `structuredContent` 精简副本也放进 `content` 文字）
和 `fix/vectorcheck-style-box`（style 核对只报这次编辑引入的差异、框住子图的外框不再被子图文字拦、`box.fit` 写错给期望形态）。
原样 B 组（不加任何转发）全 21 题重跑：

| 合计 | 首轮 B（4 题） | 首轮 B2（转发） | `after-content-fix/`（只修内容文字） | `after-both-fixes/`（两处都修） |
|---|---|---|---|---|
| 全部 | 0/4 | 18/21 | 19/21 | 20/21 |
| 失败 | 3 超时 | distribute-h、add-box、ctrl-vague | distribute-h（核对逼改字体）、ctrl-vague | ctrl-vague |

`after-content-fix/` 跑到一半时代码又改了一处（失败结果不再镜像、审阅意见工具跳过），以 `after-both-fixes/`（最终代码）为准。
`ctrl-vague` 是模型问题：含糊指令不问用户直接动手。

## 判据收紧后的重判（Codex 对 #2330 的三条意见）

首轮 / 修复后重跑的判分用的判据有三处太松，数字按下面的原因**作废**，已按新判据重判（`harness.py rejudge B|B2`，不重跑 agent，读运行后留下的排版文件）：
1. 「删掉无关对象不判失败」：原来被删的对象不进「没点名的对象保持不变」检查，`order-front` 删到只剩目标也算过。现在每题先核**原来的对象都还在**
   （`originals_kept`），只有题目明确要删 / 替换的（`may_remove`：`delete-note` 的 `t_note`、`merge-circles` 的两个圆）可以不在。
2. 「`add-bracket` 只判与那条带相交」：1×1 mm 的椭圆也过。现在 `new_bracket` 要求新增一条开口四点折线（两腿朝向子图）、横向覆盖子图宽度（两头各容差 6 mm）、高 ≤ 12 mm、在子图上沿之上。
3. 「没跑完的 B 运行也能记成功」：opencode 超时 / 报错时画布没动，对照题会被记成功，`classify_b` 也先看 success。现在只有完整跑完（没超时、没 agent 报错）才可能成功，
   `classify_b` 先判超时 / 报错；新的运行里超时 / 报错**不落结果**（打印 `INCOMPLETE`，可重跑），要留档加 `--keep-incomplete`。

重判结果：已有四份结果的成败**都没变**（B 1/4、B2 18/21、after-content-fix 19/21、after-both-fixes 20/21），因为这几次运行里没有人靠删无关对象、
画小椭圆或没跑完过关；首轮 B 里 3 个超时仍记为失败（那是 `--keep-incomplete` 之前留下的档）。单测 `test_vector_edit_eval_corpus.py` 加了对应的正反例。

括号判据后续（Codex 又一条）：原来要求节点顺序 nw→ne，`between` 按 ne→nw 传时画出的括号一样却判失败；现在只看两条腿各在一端、横向跨度够宽，不管节点先后（加了反向顺序的正例）。重判后已有结果的成败没变。

## 2026-12-16 A 组真模型基线（`results/2026-12-16-hillclimb/`，`deepseek-v4.1-flash`，每题 3 次）

| 题库 | 合计 | 编辑 | 加对象 | 对照 | 难题 |
|---|---|---|---|---|---|
| 21 题（`baseline-21tasks/`） | 56/63 = 88.9% | 36/39 | 14/18 | 6/6 | - |
| 31 题（`baseline/`，开跑前预热量子图） | 85/93 = 91.4% | 36/39 | 14/18 | 6/6 | 29/30 |
| 31 题，合入 #3015 后（`after-3015/`） | 87/93 = 93.5% | 36/39 | 15/18 | 6/6 | 30/30 |
| 31 题，合入 #3015 + #3016 后（`after-3015-3016/`，main 5edb2fe） | 92/93 = 98.9% | 39/39 | 17/18 | 6/6 | 30/30 |

95% 区间约 ±5.7 个百分点。剩下的失败：text-and-color 3 次是模型做对、style 核对不让过；反复出现的模型错是**补丁形状写错整批被拒**
（`style` 包一层、`offset_mm` 放错层、文字写 `fill`）；其余单次。模型可归因的失败约 5%，与噪声同量级，这套题已不适合按提示词迭代爬分。

两处产品修复：#3015（补丁写错形状被丢时带原写法与原因再问一次，93 次里实际触发 2 次）、#3016（只改文字 / 颜色不再重核字体族，text-and-color 由 0/3 变 3/3）。合起来 85 → 92，超出噪声；模型调用 113 → 114、输入 token +2%。剩下 1 次 add-arrow-peak：箭头尖锚错位置（离峰值 16.6 mm），属模型选锚点，要动提示词。

## 每周循环（ADR 0244）

维护者本机 launchd 每周一跑一次：origin/main 上 A 组 31 题 × 3（被测 `deepseek-v4.1-flash`），再由 `claude-sonnet-5-5` 无头会话（skill `eval-loop`）
入库、归因、修产品缺陷、提新题候选；要拍板的发 Desk 卡。工具在 `loop.py`：

- `loop.py split`：按题号 SHA-1 定约 1/4 为 holdout，找原因只看 dev。
- `loop.py compare OLD NEW`：逐题配对、对差值非零的题做精确符号翻转置换检验；单侧 p < 0.05 才算 `improved`，单题掉 ≥2 次或显著变差算
  `regressed`；`accept` = 全部题 `improved`、holdout 总差值不为负、且没有两边运行次数不齐的题（永远按全部题算，与 `--split` 无关）。OLD / NEW 可以是 `A.jsonl` 或已入库的 `summary.json`。
- `loop.py record RUN --label <日期>`：只把汇总、失败记录与失败轨迹写进 `results/weekly/<日期>/`，追加 `history.jsonl`。

现有 31 题冻结为回归集；新题须有来源、完全合成、能证明错误答案会失败，每批由维护者批。`results/weekly/2026-12-16/` 是 #3015 #3016 合入后
main `5edb2fe` 的 92/93，作为第一次比较的基线。
