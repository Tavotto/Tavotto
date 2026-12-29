# 合入后全套检查：合并组减量的保险

> 这里是这一主题规则的**唯一全文**；`.github/AGENTS.md` 只留速查行。改规则改这里，并同步那一行。
> 决策背景：`docs/adr/0251-post-merge-suite.md`。看护：`tests/test_post_merge_suite.py`、
> `tests/test_post_merge_verdict.py`、`tests/test_post_merge_gh.py`、`tests/test_post_merge_bisect.py`。

<!-- agents-route
sheet: .github/AGENTS.md
order: 15
改到: `ci.yml` 那 15 个重型 / 快线 job 的任何一行、`post-merge-*.yml`、`scripts/ci/post_merge_*`
主题: 合入后全套检查 → `post-merge-suite.md`
必守要点: 改 ci.yml 后跑 `post_merge_suite.py --write`；缺格不算绿也不算红；只发信号不撤回
-->

## 它是什么

`post-merge-suite.yml` 每 3 小时（也可手动，`force=true`）对 main 的最新提交跑一遍合并组的全套检查。
它不碰合并队列设置。**2026-12-29 起它是一部分测试在 macOS 上唯一跑到的地方**：合并组的 macOS 不跑
`tests/support/macos_post_merge_only.txt` 里的文件，生成时把那个选项删掉、片数恢复为 `MACOS_FULL_SHARDS`。

* 该提交已有 green / flaky / red 结论就跳过；`uncertain` 会再跑。合并组同时 ≥5 个且 6 小时内有过结论时让路。
* 同时最多一轮，不取消跑到一半的。只认 main。
* **macOS 同时不超过 5 台**：`desktop-shell`、`package`、`macos-app-smoke`（共 4 台）先跑，macOS 后端 10 片排在其后、
  `max-parallel: 5`。预计一轮约 2 小时，约 350 macOS 分钟（与一个合并组相同）。

## 生成，不手写

workflow 与 `.github/post-merge-suite.expected.json` 由 `scripts/ci/post_merge_suite.py --write` 从 `ci.yml` 生成。
改了被镜像 job 的步骤、矩阵、超时就要重新生成（只改整行注释不用）。改写项全部写在脚本抬头。
`ci.yml` 新增 job 时必须放进 `SELECTED` 或 `EXCUSED`。

不用 `workflow_call` 复用 `ci.yml`：要改每个 job 的 `if:`（合并队列自己的定义，看护用例逐字钉着）、macOS 限流还要
在 `ci.yml` 里拆矩阵、调用方要授出被调方声明过的全部写权限。代价是生成物约 1600 行，两个 PR 同时改这些 job 会在它上面冲突
（解法：取任一侧后重新生成）。

## 结论

`post-merge-judge.yml` 定时读运行记录，在被测提交上写 commit status `post-merge-suite`：

| 结论 | status | 含义 |
| --- | --- | --- |
| green | success | 应有的每一格都 success，且 native-ggplot 覆盖该提交的结论是绿 |
| flaky | success | 第一次有红，只重跑失败部分后通过；另记在 `post-merge:flaky` issue |
| red | failure | 两次都红（超时的 job 结论是 cancelled，看步骤里的 failure） |
| uncertain | error | 没跑、取消、跳过、缺格、认不出、没列全、重跑没有真正执行 |
| retry | pending | 已请求重跑，或在等 native-ggplot |

只有看到红才重跑；另一轮在跑时推迟（同一 concurrency 组里排队的 run 会被顶掉）。

`native-ggplot.yml`：取 main 上非 PR 触发、head 是被测提交或其祖先、36 小时内的最近一次有结论运行。
祖先上的绿会算数——它合入后按每个提交跑之后覆盖更紧。
正在重跑（attempt ≥2）的那轮无论在哪个提交都要等。被取消的运行要看各次尝试的步骤：最后一次尝试里有 failure 按
失败算；只在更早尝试里红过（重跑没推翻它）或 job 没列全 = uncertain；确实没红过才往前找。
依据的同伴运行记在 status 描述的 `with=<run>.<attempt>`；之后出现更新的运行 / 尝试就只重判这一条结论（不重跑本套），
改判绿时关掉它开的红 issue。

## 红了之后

开 / 更新一个标签 `post-merge:red` 的 issue：首个测到红的提交、上一个全绿的提交、区间里的 PR、失败用例。
pytest 分片红时按系统各做一次二分：只跑失败用例，先验两端，最多 6 步。更新的提交全绿后自动关闭。
**只给信号和建议**：不改仓库设置、不推分支、不撤回。

## 给交付执行器的信号

`python3 scripts/ci/post_merge_gh.py signal`（需 `GH_TOKEN`）输出一行 JSON：
`{"state": "ok" | "pause" | "unknown", "reason", "first_red_sha", "last_green_sha", "suspect_prs", "issue"}`。
`pause` = 有 workflow 开的 open `post-merge:red` issue。`unknown`（查不到、没跑到、超过 24 小时没有结论）不是 ok，
但要不要因此暂停由读的一方定。

## 发版前核验（建议，未接入）

`release.yml` 的 `trust` 今天不看任何检查结果。最小接法是在 `trust` 解析出 SHA 之后加一步
（job 要 `statuses: read`）：

```yaml
      - run: python3 -I scripts/ci/post_merge_gh.py release-check --sha "$SHA" --mode "$MODE"
        env:
          GH_TOKEN: ${{ github.token }}
          SHA: ${{ steps.<解析 SHA 的步骤>.outputs.sha }}
          MODE: ${{ vars.POST_MERGE_GATE_MODE || 'observe' }}
```

`observe` 只提示、`enforce` 要求 green 或 flaky。改成 `enforce` 是改发版门槛，由维护者定。发版提交上没有结论时手动
运行本套（`force=true`）；注意它只能测 main 的最新提交。

## 边界

* 功能登记表「条目不许消失」那一步在这里以自己为 base，恒过：它是 PR diff 的门禁。
* 二分里某个提交装不上依赖或用例还不存在记 skip；新增用例在上个全绿处本就不存在时判「前提不成立」、不二分。
* 非 pytest 的红（前端、e2e、打包、R）不二分。
