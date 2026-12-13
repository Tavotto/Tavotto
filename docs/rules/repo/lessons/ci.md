# 错题本 · ci

> 只留已升级条目的指针（规则与看护在细则里，复盘按 `lessons.py --recurrence` 数再犯）。新教训一律写 `patterns.md`（普适模式），单个功能的经验不进错题本；格式见 `README.md`。

### L-024 肯定式判据只看代码，注释/文案不算兑现的证据 → docs/rules/repo/predicate-subject.md

### L-096 碰 Windows 路径/进程/安装的 PR，开 PR 时就打 full-ci 并看 Windows 腿 → docs/rules/ci/ci-lanes.md

### L-099 读 CI 结论按 workflow 最新一轮列全 job，裸名状态不算结论 → docs/rules/ci/gate-discipline.md

### L-100 偶发红或无关红先读一层根因，别加等待、标 flaky 或直接重跑 → docs/rules/ci/gate-discipline.md

### L-107 新增或大改 e2e spec，入队前先加 full-ci 让 PR 跑一次 Linux e2e → docs/rules/frontend/verification.md

### L-108 改 scripts/ 或加 subprocess 用例后，本地跑三个仓库级扫描用例 → docs/rules/ci/gate-discipline.md

### L-113 入队前验按队列次序累积 merge 出的树，不只是分支 → docs/rules/ci/gate-discipline.md

### L-114 合并组里裸 cancelled 先核 job 时长是否贴 timeout-minutes → docs/rules/ci/ci-lanes.md

### L-134 碰上游 API 与边缘行为写成新旧都认：CI 装当天最新版，本地按锁文件 → docs/rules/ci/gate-discipline.md

### L-149 验字段未泄漏先解析结构，别在整个 JSON 里搜短数字或随机片段 → docs/rules/ci/gate-discipline.md

### L-159 平台故障残局：gate 卡住整轮 rerun，PR 无检查空提交，超时踢出按原 head 重排 → docs/rules/ci/ci-lanes.md

### L-183 叫 Codex 前先看 risk 标签、数这个 PR 已叫过几次，超出档位预算就只回线程 → docs/rules/ci/gate-discipline.md
