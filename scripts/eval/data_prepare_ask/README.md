# 数据整理 `ask_user` 评测

量模型在「整理数据」会话里拿不准时怎么问：改前 `ask_user(question, options?)` 一次只能问一件；改后可带 `fields`
（1–4 项，每项 `{label, options: 2–6 个短选项, initial?}`）一次问完两件以上。

## 怎么跑

```sh
# 真模型（OpenCode Go · deepseek-v4.1-flash，密钥只从 ~/.config/tavotto-eval/opencode-go.key 读到内存）
.venv/bin/python scripts/eval/data_prepare_ask/harness.py run --reps 5            # 改前、改后各跑一次（换分支）
.venv/bin/python scripts/eval/data_prepare_ask/harness.py run --reps 5 --ids m1_plates_error,n1_clean_log
# 不联网、不读密钥，只验管线（剧本模型：multi / single 题调 ask_user，none 题写脚本 finish）
.venv/bin/python scripts/eval/data_prepare_ask/harness.py run --fake --reps 1 [--fake-mode fields]

.venv/bin/python scripts/eval/data_prepare_ask/harness.py report results/<改后>.jsonl --baseline results/<改前>.jsonl [--out x.json]
```

结果追加到 `results/<时间>.jsonl`（已 gitignore，完整结果含模型原样参数，只留本机；仓库里只放 `report` 的汇总）。
改前改后各用同一个 `--reps`，每道题同样的次数。

## 怎么驱动一轮

`run` 用**真实的产品会话** `ai_data_prepare_session.SESSIONS.start(...)`（同一份系统提示、同一套 `data_prepare` 工具集、同一个循环、同一条首条消息），
只把「连接」换了：不走 `make_model()` 的连接解析 / 网关任务，直接传入 OpenCode Go 建好的模型（`start(model=…, redactor=…)` 是产品留给测试的接缝）。
`background=False` 同步跑完第一轮，取 `job.state`（`asking` / `ready` / `failed`）、`job.reason`、用量。其余与产品一致的地方：界面语言按题（`zh-CN` / `en`）传给 `locale`。

与产品不同的只有这些（不影响模型看到的提示、工具说明、首条消息）：
- 配置目录 / 数据目录指向临时目录；`ai.taf.enabled` 与 `ai.data_figure.prepare` 置真；
- 解释器用跑评测的 `sys.executable`（首条消息里「Python 版本 / numpy、pandas 是否可用」那一行由它探测，所以会随跑评测的环境变）；
- 旁路记录：包一层 `loop._execute`（记每次工具调用的名字、模型原样参数、是否报错、错误码）和 `DataPrepareToolset.tools`（只读 `ask_user` 的 schema 里有没有 `fields`）。

## 结果行字段

题号 `id` / 类别 `kind` / `rep` / `state` / `reason`（会话结局码）/ `infra` / `asked`（有一次被接受的 ask_user）/ `ask`（被接受那次的**原样参数**：question / options / fields …）/
`ask_calls`（本轮所有 ask_user 调用：原样参数、是否报错、错误码）/ `ask_user_errors` / `ask_user_bad_arguments` / `tool_calls` / `tool_errors` / `tool_error_codes` /
`schema_has_fields` / `sec` / `tokens` / `turns`。

## 判据（`report`）

infra 失败（`reason` ∈ network / quota / auth / timeout，或会话没起来）不进 A–E 的分母，单独计 F。

| | 判据 | 目标 |
| --- | --- | --- |
| A | multi 题里模型**问了两件以上**时用上 `fields`（≥ 2 项）的比例：分母 = 用了表单的 + 一句话里提到两件以上的（维护者 Desk c-dcb51faf8c 改定；模型肯不肯问另见 B） | ≥ 70%；样本 < 5 不判；只在改后有意义（`schema_has_fields` 为假则标 n/a） |
| B | multi 题「问了」的比例；其中「问不全」= 问了、没用上 ≥ 2 项 `fields`、问题+选项文字只提到该题 `topics` 里不到两件事 | 报数 |
| C | single 题带了非空 `fields` 的比例 | ≤ 10% |
| D | none 题的提问率 | 不高于 `--baseline`（用分数交叉相乘比，不比四舍五入后的小数） |
| E | 本轮没以 `asking` 结束、却出现过 ask_user 工具报错（含 `bad_arguments`）的次数 | = 0 |
| F | infra 失败数（附原因分布） | 报数 |

**「问不全」判法的局限**：只看问题 + 选项（+ fields 标签与选项）文字里有没有该题 `topics` 的关键词（`tasks.json`，大小写不敏感，命中任一词即算提到）。
所以：① 一句话并列提两件事（「哪块板？SD 还是 SEM？」）算「提到两件」，不算问不全——这类另列 `asked_two_topics_in_one_question`
（它的实际问题是单选选项没法同时答两件，判据量不出）；② 关键词没覆盖到的说法会被误判成没提；③ 模型提到了但问法是「你想怎样都行」也算提到。
需要更准就人工抽看 `ask_calls`。E 的口径是「报错 + 这一轮没以 asking 结束」，报错后改对了再问成功的不算（总数在 `rounds_with_any_ask_user_error`）。

## 题库（`tasks.json`，14 道，数据在 `corpus/`，全部编造；`corpus/make_corpus.py` 可逐字节复现）

- `multi`（8）：不问就会得出明显不同的科研结论、且需要用户同时定 ≥ 2 件事（每题 `topics` 列出两件事的关键词）。
- `single`（3）：只差一件事，该用 `options` 或开放问题，不该用 `fields`。
- `none`（3）：数据与请求足够清楚，应直接整理完 `finish`；其中 n3 数据形如多重复、但请求已明说口径（防「看到重复就问」）。

每题的 `why` 写在 `tasks.json` 里。中文为主，英文 3 道（m5、s2、n2）。

## 测试

`tests/test_data_prepare_ask_harness.py`：用手写 JSONL 行覆盖各判据、题库形状、语料可复现；不跑模型。

## 12-21 / 22 首轮结果（deepseek-v4.1-flash，14 题 × 3）

| | 改前（origin/main 1f329a6534） | 改后 |
|---|---|---|
| B 多件题提问了 | 1/24 | 3/24 |
| A 问了两件以上时用表单 | — | 1/2（样本不足，不判） |
| C 单件题误用表单 | 0/9 | 0/9 |
| D 不该问的题提问了 | 0/9 | 0/9 |
| E / F | 0 / 0 | 0 / 0 |

模型几乎都按整理提示的既有规则（「能自己合理决定、看数据就能知道的不问」）自己定了；维护者 Desk c-dcb51faf8c 定「照样合入、默认开」。
