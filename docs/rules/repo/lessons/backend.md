# 错题本 · backend

> 只留已升级条目的指针（规则与看护在细则里，复盘按 `lessons.py --recurrence` 数再犯）。新教训一律写 `patterns.md`（普适模式），单个功能的经验不进错题本；格式见 `README.md`。

### L-028 开发脚本造假项目前先 setdefault TAVOTTO_DATA_DIR → docs/rules/backend/project-system.md

### L-051 联调服务器与演示实例同时隔离数据目录和配置目录 → docs/rules/backend/project-system.md

### L-064 起后台线程或线程池的地方配好收尾，用例 reset 要 join → docs/rules/backend/worker-protocol-and-lifecycle.md

### L-126 新 worktree 先补齐 gitignore 的内置字体，大片同类红先单跑看 stderr → docs/rules/ci/agent-verification.md

### L-130 接外部 CLI 的写入或沙盒行为，目标平台用真 CLI 跑一次，假 CLI 绿不算 → docs/rules/backend/ai-fixtools-mcp-and-guards.md

### L-131 override 不读当前合成值或残留状态，写前问冷重放读到的是否同一份 → docs/rules/backend/override-application-and-replay.md

### L-137 worker 给脚本的运行面要和 python script.py 对拍 → docs/rules/backend/worker-protocol-and-lifecycle.md

### L-138 新失败码进路由先问 AI 手上有没有能解决它的工具 → docs/rules/backend/preparation-and-receipts.md

### L-139 加失败分支时问：包里这条记录分得清哪几种原因 → docs/rules/backend/diagnostics.md

### L-140 修静态扫描漏的写法时枚举整族，判不全要有运行时回路 → docs/rules/backend/registry-discovery-and-probe.md

### L-154 给一类结局配出口前，按脚本常见写法逐个核用户最后落到哪 → docs/rules/backend/preparation-and-receipts.md

### L-181 矢量核对量画出来的面，「改前就有」的豁免带上位置并按补丁后状态重判 → docs/rules/backend/ai-changeplan-and-data-prepare.md
