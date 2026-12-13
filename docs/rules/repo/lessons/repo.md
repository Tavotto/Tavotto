# 错题本 · repo

> 只留已升级条目的指针（规则与看护在细则里，复盘按 `lessons.py --recurrence` 数再犯）。新教训一律写 `patterns.md`（普适模式），单个功能的经验不进错题本；格式见 `README.md`。

### L-001 轮询取到 0 或空时，先证明这次观测有效再当证据 → docs/rules/repo/predicate-subject.md

### L-002 结论取自命令本身的退出码，不经管道、grep -c 或分号串联 → docs/rules/repo/local-verification.md

### L-004 rebase 或合并零冲突不等于对：扫顶层重名，读双方 hunk 查语义交互 → docs/rules/repo/local-verification.md

### L-005 做变异反证：先提交、python -B、只认退出码、跑后核 git status → docs/rules/ci/gate-discipline.md

### L-006 合 main、改 base 或并行开 PR 时，先核 ADR 号再推 → docs/rules/repo/local-verification.md

### L-008 文档与发行说明的每句断言，指得出兑现它的那行代码 → docs/rules/repo/local-verification.md

### L-009 报数或引用事实前，先确认集合边界没被截断 → docs/rules/repo/predicate-subject.md

### L-010 子进程与假脚本显式钉 UTF-8，判据量字节而非父进程解码结果 → docs/rules/repo/local-verification.md

### L-017 改共享判据要在同一次改动里扫完所有消费点 → docs/rules/repo/predicate-subject.md

### L-019 变异杀不死或抽掉不红：先查夹具缺维度、对象复用、同一保证两份实现 → docs/rules/ci/gate-discipline.md

### L-020 写完断言问一句：反方向越界时它响吗 → docs/rules/repo/predicate-subject.md

### L-030 变异后仍绿或红，都要核「该跑的路径真跑了、红的是目标路径」 → docs/rules/ci/gate-discipline.md

### L-031 改变状态的命令执行后，用另一个查询核对状态 → docs/rules/repo/predicate-subject.md

### L-033 写判据先问缺陷在哪个维度显形，夹具要有相邻碰撞与恢复后时刻 → docs/rules/repo/predicate-subject.md

### L-038 规则常被违反时，先查范围是否宽过它要守的事 → docs/rules/repo/predicate-subject.md

### L-040 worktree 里 PYTHONPATH 用绝对路径并探针确认；main 对照用独立干净树 → docs/rules/repo/local-verification.md

### L-042 验证输入取自真实响应，协议两端至少一条用例吃对方实际输出 → docs/rules/repo/local-verification.md

### L-044 入队前本地跑全量，别只跑相关测试子集 → docs/rules/repo/local-verification.md

### L-165 新写一条做同一件事的路径，先把旧路径已有的防护列出来逐条搬过去 → docs/rules/repo/predicate-subject.md

### L-167 新解析器或转换器：认得的输入要么兑现、要么报 issue，不许静默丢 → docs/rules/repo/local-verification.md

### L-176 拦不可信输入、代码或藏秘密的闸，被找到第一种绕过就换成默认拒绝，别再补一种写法 → docs/rules/repo/third-path-review.md

### L-177 并发与进度用例用栅栏或事件摆出时序，别断言墙钟上限或靠后台线程采样 → docs/rules/ci/gate-discipline.md
