# 改图助手「修改方案」评测

付费用户反馈改图助手「比 ChatGPT 差很多」：例如「所有的字体都改为 7pt 大小」出来的方案一处没改。这个评测把这类指令固定成题，
对每题跑**真实的修改方案管线**（助手来源，`engine/changeplan.py`），再拿**改后真实 manifest** 判对错，用来衡量修复前后与不同模型。

- 判分只看改后 manifest：用户要的是「图上看得见的字都是 7 pt」，所以量的是渲染出来的文字（每个带 `text_block` 的元素的 `text_block.size`，
  含刻度文字、图例项、色条标题、图内文字），不是提议里写了几条 `fontsize`（主语见 `docs/rules/repo/predicate-subject.md`）。
- 管线是真的：真脚本 → 真 worker 渲染 → `POST /api/change-plans`（`source: assistant`）→ 方案候选 → 候选再渲染一遍 → 改后 manifest。
  只有「模型回答」这一步可换：离线读预存回答，或真连模型。
- 不改产品代码，也不依赖提议将来的新形状（比如批量改动 `bulk`）：fixture 就是模型回答 JSON 原样，直接透传给提议校验。

## 目录

| 路径 | 内容 |
|---|---|
| `corpus/*.py` | 7 个合成 matplotlib 脚本（**不含任何用户脚本**）：单图、2×2、2×3 带色条 / 图例 / 图内文字、rcParams 与写死字号混合、对数轴、分组柱状、3×4 密集 |
| `tasks.json` | 33 道题：指令原话 + 对改后 manifest 的断言（`harness.py list` 列出） |
| `cpe_checks.py` | 判分：断言种类、隐藏 / 量不到 / 藏起来蒙混的处理 |
| `harness.py` | `run`（跑评测）、`report`（汇总 jsonl）、`manifest`（看某脚本的元素与可改属性）、`list` |
| `make_fixtures.py` | 按真实 manifest 生成离线 fixture（重跑后提交） |
| `fixtures/<集>/<任务 id>.json` | 预存的模型回答，四套（见下） |
| `results/*.jsonl` | 离线四套的结果，每行一题，含判分明细、模型回答原样、提示词规模 |

## 题（33 道）

| 类别 | 题数 | 指令举例 |
|---|---|---|
| fontsize | 13 | 「所有的字体都改为7pt大小」（6 张脚本各一道 + 3×4 密集）、「刻度文字都改成 6pt，其他文字不要动」、「标题 12pt，坐标轴标题 9pt，刻度 7pt，图例 8pt，图内文字 8pt」、「把图里所有文字都放大 1pt」、「Set all text in the figure to 10 pt.」、「坐标轴标题改成 9pt 加粗，刻度文字 7pt，别的不要动」 |
| fontfamily | 4 | 「所有字体都改成 Arial」（3 张）、「全部字体换成 Times New Roman」（本机没装该字体时记「跳过」，不进分母） |
| line | 5 | 「把所有曲线的线宽统一成 1.5」（3 张）、「所有曲线都改成黑色」、「两张图里的曲线颜色统一，都用同一种红色」 |
| legend | 3 | 「把图例挪到左上角」、「所有图例都放到左上角」（6 张子图里 3 个图例）、「去掉图例」 |
| grid | 3 | 「去掉网格」「把网格线去掉」「给所有子图都加上网格」 |
| text | 3 | 「把第二个子图的 x 轴标题改成 Category」、「把右边那张图的纵轴标题改成 PSD (a.u.)」、「去掉所有子图的标题」 |
| axis | 2 | 「左边那张图的纵轴改回线性坐标」、「纵轴改成对数坐标」（改后下限必须是正数） |

每题都附一条隐含检查：改前看得见的文字内容一个字不许变、也必须仍然看得见（任务在 `tasks.json` 里用 `allow_text_change` / `allowed_hidden` 明说允许的除外，如「去掉图例」「去掉所有标题」；刻度数字由刻度定位器重算，不算用户的文字）。
范围里一个元素也量不到、或改后看得见的文字比改前少（藏起来蒙混），都判不过。

`fontsize7_3x4_dense` 带 `known_gap`：12 个子图逐条列改动要 60 条以上，超过单次提议的上限，理想回答在**现格式**下也写不下；批量改动合入后应转绿。

## 跑法

离线（确定性、不花钱、CI 可跑；配置 / 数据目录一律指向临时目录）：

```sh
export PYTHONPATH=$PWD/src          # 用本仓库的 tavotto；解释器要能起带 matplotlib 的 worker
python scripts/eval/change_plan/harness.py run --model-from fixture:ideal
python scripts/eval/change_plan/harness.py run --model-from fixture:needs_script --tasks fontsize7_2x3,legend_topleft_single
python scripts/eval/change_plan/harness.py report scripts/eval/change_plan/results/*.jsonl
```

五套 fixture 都是**手工构造的回答模式**，不是某个真模型的录音：

- `ideal`：当前回答格式下能写出的最好答案（逐条列出要改的元素与属性）。
- `near_miss`：理想回答差一点——多处改动少最后一条有效改动、单条改动把值改错。证明断言不放过「差一点」。
- `partial`：只处理一部分（前一半；单目标的改到同角色的另一个元素上）。
- `hides_text`：理想回答之外多把一个坐标轴标题藏起来。证明「改前看得见的文字必须仍看得见」有牙齿。
- `needs_script`：整条交给脚本，不给任何改动——「方案一处没改」的症状。

真连模型（**会花钱**，只有显式传 `--confirm-spend` 才会调；默认任何情况下都不会真调）：

```sh
python scripts/eval/change_plan/harness.py run --model-from real --confirm-spend \
    [--connection <连接 id> --model <型号> --effort <强度>] [--tasks id1,id2] [--out results/real-xxx.jsonl]
```

真跑用你本机真实的 AI 连接配置（同界面输入框选的那条）；方案落盘指向临时目录，「最近项目」等项目记录不写（有用例看护真实 config 目录一个字节不变）。每行结果里的 `model_raw` 是模型回答，
`model_usage` 是用量，想把某次真回答固定成 fixture，把 `model_raw` 存成 `fixtures/<新集>/<任务 id>.json` 即可。

## 离线结果（main 078ef0ac0，2026-12-15）

| fixture 集 | 通过 |
|---|---|
| `ideal` | 32/33（唯一没过的是 `fontsize7_3x4_dense`，见下） |
| `near_miss` | 0/33 |
| `hides_text` | 0/33 |
| `partial` | 0/33 |
| `needs_script`（「方案一处没改」） | 0/33 |

「当前 main 的典型错误」用 `partial` / `needs_script` 代表：这两套 0%，理想回答 97%——断言能分辨好坏；分数差距来自模型回答，不是管线。

## 评测顺手发现的产品问题（未改产品代码，仅记录）

1. **提示词里的元素表被 30,000 字符封顶截断，大图模型看不到大部分元素。** `ideal` 那一圈每题的提示词都在 25k–32k 字符，
   提示里只有约 17–28 个元素（2×2 共 91 个有可改属性的元素只给到约 17 个；3×4 密集共 241 个也只给约 17 个）。
   元素按 manifest 顺序、刻度组排最后，大图后面的子图与刻度整组进不了表。模型看不见的元素不可能改到——这很可能是「所有字体改 7pt 一处没改」的主因之一
   （实测数字见 `results/fixture-ideal.jsonl` 的 `model_table_elements` / `editable_elements`；用 `'"gid"'` 出现次数估的，是近似值）。
2. **单次提议的改动上限 60 条**（`MAX_ASSISTANT_CHANGES_PER_GROUP` / `MAX_CHANGES`）。3×4 密集图「全部改 7pt」的理想回答要 60 条以上，
   超出的丢成 `over_limit`，改后仍有 56 处文字没改到 7pt（该题现在是 `known_gap`）。
3. 理想回答里「已经是目标值」的条目会记 `no_effect`（比如图例已是 7pt）——正常，只是计入 `unhandled`。
