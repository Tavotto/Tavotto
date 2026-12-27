# 本地验证：按改动补跑的那几步

> 原文出自根 `AGENTS.md`「最常用验证」（2026-10-24 根文件瘦身时迁出，正文逐字未改）。
> 这里是这一主题的**唯一全文**；根 `AGENTS.md` 只留一句索引。改规则改这里，并同步那一句。

- **改完 Python 先过 Ruff，再跑针对性 pytest，最后才是完整验证。** 提交前那条
  与 CI 那一格逐字相同；`--unsafe-fixes` 会动语义，要逐条看过再用。规则集在
  `pyproject.toml` 的 `[tool.ruff]`，细节与取舍在 `docs/ci/ruff.md`。示例图库 /
  playground 示例 / CompatBench 语料**不参与格式化**。**Ruff 不替代任何语义门禁。**
- **新增 `sys.path` 源码根要同步审查 `[tool.ruff]` 的 `src`**，否则平铺 import 被判成第三方
  （`docs/rules/ci/ruff-lint-lane.md`）。
- 改了 `src/tavotto/rendercore/` 里字体 / 字形归属相关的东西、或换了批准字体集合
  （`rendercore/fonts_allowlist.json`，先改 ADR 0060）：`python scripts/gen_canvas_coverage.py --write`
  与 `python scripts/gen_glyph_plan_vectors.py --write`——那张覆盖表是前端「这个字
  导出后是不是方框」的唯一依据。字体文件不进 git：跑用例 / 打包前先 `python scripts/fetch_fonts.py`。
- 改了 `web/src` 或引擎四模块（manifest/overrides/pathgeom/patchspec）：
  playground 产物 `python scripts/build_browser_playground.py`（网站仓库提交它，
  `--check` 防漂移）；Codex 画布 `python scripts/build_mcp_widget.py` **只为本地
  试用**——它不进 git（ADR 0043），CI 从每次 checkout 现建并验证。
- 引擎改动后重启服务：`lsof -ti:5089 -sTCP:LISTEN | xargs kill; ./run.sh --no-browser`。
- 完整验证链（CompatBench / 等价性矩阵 / 不变式 / nightly / E2E / 性能基线）
  见 `docs/rules/ci/verification-chain.md`（`.github/AGENTS.md` 是速查表）。指导文档自身的门禁：`tests/test_agents_rules_index.py`
  （速查表 ↔ 细则一一对应、引用都在、每份指令的棘轮上限、速查表每格 ≤ 300 B），
  体积：`python scripts/dev/agents_budget.py --check`。
- **验证结论取自命令本身的退出码（错题本 L-002 升级，2026-11-03）。** 不靠管道末端、`grep -c`、
  `cmd || echo 0` 或分号串联得出「过了」；要串联就 `cmd; echo rc=$?` 单独看，管道里开 `set -o pipefail`；
  提交 / 推送只接在退出码判过的那一步后面。为什么：ruff 改了输出格式后 `grep -c` 恒为 0，六个分支报绿；
  `cmd || echo 0` 是追加不是替换；`测试 | grep … && git commit` 在测试红时照样提交推送
  （#454、#528、#539、#820、#1255、#1325）。循环里先 `rc=$?` 存下再打印：`echo "… $(cmd2) … $?"`
  的命令替换先执行、把 `$?` 重置成 0，五个变异全显示绿（2026-11-03，#1652）。2026-11-23 `pytest …; echo tests=$?; git commit && git push`
  测试红（tests=1）照样提交推送：`echo` 恒成功，`&&` 只看它（#2129）。2026-11-25 同一会话两次：`ruff format --check . | tail -1 && … git commit` 打出「1 file would be reformatted」照样提交推送，`pytest … | tail -1; git add && git commit && git push` 在体积门禁红时照样推上 PR，`&&` 看见的都是 tail 的 0（#2204、#2213）。2026-11-28 两次用 `;` 把检查和推送串在一起：pytest 退出码 1（新 worktree 缺字体）照样推送开了 PR，`ruff format --check` 红了照推、CI 多红一轮（#2349、#2381）。2026-11-30 pytest 命令里的通配符没匹配到文件，shell 报 no matches found、整条没跑，同一行后面的 `git push` 照样执行（#2434、#2435）：测试没跑成也是「没有退出码可判」，推送单独一步。看护：只靠人记。
- **子进程与假脚本显式钉 UTF-8，判据量字节而非父进程解码结果（错题本 L-010 升级，2026-11-06）。**
  捕获文本用 `encoding="utf-8"`，不用仅有 `text=True` 的平台默认编码；假脚本读写中文材料也显式给编码。
  为什么：Windows 默认 cp1252 把破折号写成 0x97，父进程解码失败使 stderr 变 None；假脚本按默认编码读中文
  JSON，10 条用例在合并组连红五轮（#253、#725）。11-06 导出脚本用例再漏显式编码，被源码规范扫描拦下（#1790）。2026-12-01 用例探针里 `Path.write_text` 写中文没带 `encoding`：托管的 Windows runner 是 cp1252、一写就抛，Windows Lab 是 cp936、写得进去，Lab 整文件绿而合并组 Windows 分片红，抛出的异常还把一条真缺陷的证据盖掉了（#2433）。测试里写文件一律 `encoding="utf-8"` 或 `write_bytes`；缺省编码的问题 Lab 测不出，Lab 绿不等于合并组的 Windows 腿会绿。2026-12-02 同一个错一天三个 PR 被踢：测试写模拟日志 `write_text` 没给编码（#2500）、用例在 `capsys.disabled()` 里 `print` 中文样本路径（#2504）、假包导入子进程没钉 `PYTHONIOENCODING`（#2508），都在英文区域的托管 Windows 上 cp1252 抛错，Lab 上全绿。本机提前拦：`python -X warn_default_encoding -m pytest <相关文件> -W error::EncodingWarning`，落到缺省编码的 open / read_text / write_text / text=True 子进程全变红；向真实 stdout 打诊断先 `encode("ascii", "backslashreplace")`。2026-12-18 同一天三个 PR 又漏：生成脚本的 stdout / stderr（#3092）、测试里的 `Popen`（#3094）、新加的 `ps` 调用（#3114），都是事后补一个提交。2026-12-24 评测脚本读中文题库没写编码（#3351 移出队列后补 UTF-8），新功能卡的素材脚本也事后补钉输出编码（#3437）。看护：`tests/test_source_hygiene.py`（`src/` `scripts/` `tests/` 文本方式读写缺 `encoding`，只拦新增，存量按文件处数登记在 `tests/encoding_baseline.json`，#2528；子进程解码同文件另一条，只查 `tests/` 与两个冒烟脚本。向真实 stdout 打非 ASCII、子进程的 `PYTHONIOENCODING` 仍靠人记）。
- **变基或合并零冲突不等于对（错题本 L-004 升级，2026-11-05）。** 重放后先数提交数、diff 关键文件，再扫顶层
  重名、读双方 hunk 查语义交互。为什么：`rebase --onto` 起点误写成 HEAD，重放范围为空，10 个提交全部脱落而 git
  报成功（#177、#186）。2026-11-24 rebase 报 `MERGE_RR.lock` 停在半截（HEAD 已是 origin/main、提交没重放），解完冲突直接强推 HEAD，PR 分支被推成 main、GitHub 自动关闭 PR（#2161）：强推前核 `git status` 不在 rebase 中、`git diff --stat origin/main..HEAD` 非空、`log -1` 是自己的提交，报锁就 abort 重来。2026-12-25 叠层 PR 在下层压缩合入后直接合并主线，自己删掉的两行（下层新加的）被自动加回，源码没报冲突（#3556）：下层压缩合入后只把自己的提交落到主线上，再比对自己的差异前后逐行相同。看护：只靠人记。
- **文档与发行说明的每句断言，指得出兑现它的那行代码（错题本 L-008 升级，2026-11-05）。** 写进文档的命令在目标
  存在与否两个分支各跑一次；发行说明在同版最后一个相关改动合入后再核。为什么：「每个附件都可溯源」而 provenance
  只覆盖两类；文档里的 `mv` 在目标已存在时静默嵌套；先写好的发行说明被同版后落地的改动推翻（三个不同日子，
  2026-08-22 至 09-04，迁入时未留 PR 号）。看护：只靠人记。
- **worktree 里 `PYTHONPATH` 用绝对路径并探针确认来源；main 对照用独立干净树（错题本 L-040 升级，2026-11-05）。**
  为什么：相对路径在起子进程换 cwd 后失效，退回主工作区旧 main；进程内用例正常、起应用的用例是空对照，本机绿
  CI 红，几个子代理的「通过」全得重跑（#599、#595、#1162）。2026-11-26 worktree 没有 .venv，主仓库 venv 里的 tavotto 是可编辑安装、指向主检出的 src，worktree 里跑 e2e 实际起的是主检出的代码（素材列表出不来、dblclick 超时）：同时设 `TAVOTTO_PYTHON=<主仓库 venv 解释器>` 与 `PYTHONPATH=<worktree>/src`（#2228）。2026-12-11 再犯：借别的工作区的 venv 跑 `PYTHONPATH=src`，起子进程的用例换了工作目录后落回 editable 安装指向的另一棵旧树，两条红看着像修复不完整（#2743）；写 `PYTHONPATH=$PWD/src`，换目录后打印 `tavotto.__file__` 核一次。看护：只靠人记。
- **入队前本地跑全量，别只跑相关测试子集（错题本 L-044 升级，2026-11-05）。** 子代理也一样：它只跑自列目录时，
  由主会话补全量。为什么：子集约 1100 条全绿，CI 全量加多平台一跑红九条，源码规范、既有保证被误伤、Windows
  布局都在子集外；子代理还报过确定性失败的「已过」；2026-11-03 子代理只跑自列文件，三处登记到 full-ci 才红
  （#820、#1639、#1655、#1671、#1733、#1757）。2026-11-24 新界面 PR 本地与子代理只跑相关目录的 vitest（418 条全过），扫全仓源码的 web 端 foundation 结构用例在 PR 的 frontend 腿红两条（手拼 radio 组、页面里写 600 字重），按目录选测试永远跑不到这类全仓扫描（#2176）。2026-11-26 改公共 Radio 的修复只跑了 `src/components/ai` 与 `settings/connectAi` 的 vitest，`components/ui/foundation.test.ts` 两条全仓扫描（像素字号、手形光标）在 frontend 腿红：改了 className 推送前至少加跑这一份（#2228）。2026-12-01 又两次：方案卡灰字写了 `text-[11px]`，只跑两个目录的 vitest，`components/ui/foundation.test.ts` 的像素字号扫描第三次在 frontend 腿红（#2463）；给准备会话的私有函数加了读新字段的代码，只跑会话与修复工具两份测试，另外两处用简化替身直接调它的用例到 CI 才红（#2462）——改函数读的字段前先 grep 全仓对它的直接调用。2026-12-26 换默认运行方式的 PR 按关键字筛出 492 个测试文件当成「全部」，经 MCP、服务端路由、子进程间接走到引擎的都漏了，CI 红 24 个文件、牵出三处真缺陷（#3568）：改默认值要么跑全量，要么在被改的函数里打点证明名单不漏。看护：只靠人记。
- **合 main、改 base 或并行开 PR 时，先核 ADR 号再推（错题本 L-006 升级，2026-11-05）。** 取号按目录最大号加 1，
  并发 PR 会拿到同一个号，`tests/test_docs_references.py::test_adr_numbers_are_unique` 报重复。改号只替换本 PR
  新增的行。为什么：三个不同日子撞过号；10-31 三个 PR 都用了 0154，合入后 main 红，修复 PR 排在队尾，7.5 小时
  连踢 12 次（#294、#1034、#1548、#1564、#1580）。

- **验证输入取自真实响应，协议两端至少一条用例直接消费对方的实际输出（错题本 L-042 升级，2026-11-09）。**
  别自造响应、别对 JSON 做 grep；生产者与消费者各写手造的同构夹具，两边会一起绿、互不相通。涉及字段名大小写、
  规范排序、字段闭集或跨进程消息编码时，样本的队列顺序与规范序相反、形状可区分，改字段名或排序须让这条合同红。
  为什么：自造的 `author:null` 让判定器报假缺陷，Windows 夹具 `.cmd` 栽在 CreateProcess 不搜 `.cmd`（#184）；
  2026-11-07 两起：资格服务按 PR 号排序返回 `head_sha`，消费者自写夹具用 `headSha` 按队列顺序比，各自全绿、真实
  合并组被拒（#1791、#1794）；拖放桥页面发对象、原生端按字符串读，两侧单测各钉自己一半，真 WebView2 才看出消息到不了（#1796）。2026-11-23 本机记住修好的做法：用例手造了带失败类型的
  试运行记录，真会话里 AI 先改运行参数、报告随即重置，试运行记下的失败类型是空的，整条不记；评测才暴露（#2100 → #2135）。2026-11-26 批注里显示元素名的函数没拿引擎真实截断的名字喂过，露出 `$` 不成对的 mathtext 原文（#2187 → #2211）。看护：只靠人记。

- **新解析器或转换器：认得的输入要么兑现、要么报 issue，不许静默丢（错题本 L-167 升级，2026-11-28）。** 每个认得的属性
  或格式写一条「兑现」或「报 issue」的用例；判能不能转换读计算后的样式（内联 `style`、CSS 类、继承），不只读表现属性；
  「没画」与「画了但目标格式表达不了」（透明度、上下文取色、绘制顺序）分开，后者报不支持、保留回退。镜像校验与权威实现
  共用一份含拒绝样例的向量。为什么：SVG 场景转换器认得嵌套 clip-path 与 textLength 却当没写（#1879）；粘贴表格空格与
  重名表头悄悄丢失、issues 为空（#1880）；偏移路径丢了 evenodd 填充规则（#2031）；2026-11-27 线端标记换路径端型时，
  隐藏或全透明的三角照转、`context-fill` 取成描边色、半透明填充当成没画、`style` 里的 `paint-order` 没读到，两轮四条 P1（#2329）。2026-12-12 再犯：XLSX 单位行认得了 `Mass (g)` 这类括号表头的单位，判同轴时却只认下划线后缀，括号里的单位被静默丢掉，评审报 P1（#2766）。
  看护：只靠人记。
