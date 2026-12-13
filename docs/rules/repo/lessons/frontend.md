# 错题本 · frontend

> 只留已升级条目的指针（规则与看护在细则里，复盘按 `lessons.py --recurrence` 数再犯）。新教训一律写 `patterns.md`（普适模式），单个功能的经验不进错题本；格式见 `README.md`。

### L-072 本机跑 e2e 先 build_frontend，并带齐 PYTHONPATH 与解释器变量 → docs/rules/frontend/verification.md

### L-078 测试/e2e 取元素别用「第一个匹配」的 role、aria-label 或文案 → docs/rules/frontend/verification.md

### L-090 定时阈值别贴分布边缘，放宽要附实测数字加变异反证 → docs/rules/frontend/verification.md

### L-123 await 之后先判上下文还在，请求身份用不复用的代次 → docs/rules/frontend/asset-library.md

### L-136 前端本地验证带 pnpm lint 与 i18n:check，碰 locale 后重生成类型 → docs/rules/frontend/i18n.md

### L-143 失败走兜底时只说没成功，不猜原因，码传丢按未知显示 → docs/rules/frontend/i18n.md

### L-155 改界面行为前在 web/e2e 里搜被改的文案与锚点，钉旧行为的一并改 → docs/rules/frontend/verification.md

### L-173 新增或改 e2e spec 后跑 cd web && npx tsc -b，build 红时不信 e2e 结论 → docs/rules/frontend/verification.md

### L-182 异步回来要写文档的回调，先判有没有进行中的手势事务与只读窗口，提交真落地才推进基线 → docs/rules/frontend/project-document-and-autosave.md
