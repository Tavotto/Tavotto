# 错题本 · desktop

> 格式与规矩见 `docs/rules/repo/lessons/README.md`。写入只走每日复盘，别直接改。

### L-120 实机测桌面壳的隔离要 DATA_DIR、CONFIG_DIR、HOME 三件套
- 类: 照这样
- 触发: tests/desktop_windows/conftest.py, tests/native/conftest.py, src-tauri/src/main.rs
- Seen: 2026-09-26
- 为什么: 只设 TAVOTTO_DATA_DIR 时应用照样把 recent_projects 写进用户真实配置，多次污染；判据是跑前跑后 stat 用户 config.json 的 mtime 不变。
- 证据: #663

### L-122 测试里写出可执行文件再 exec，写要与同进程所有 fork 互斥
- 类: 别这样
- 触发: src-tauri/src/sidecar.rs, tests/support/procprobe.py
- Seen: 2026-11-03
- 为什么: 写 fd 未关时别的线程 fork 的子进程继承它，exec 得 ETXTBSY 被当成 spawn 失败；合并组偶发红（L-100）。
- 证据: #1603, #1654

### L-152 夹具判「没有新进度」按已收字节数，不按轮询次数或计时片
- 类: 别这样
- 触发: src-tauri/src/app_update_flow_tests.rs
- Seen: 2026-11-06, 2026-11-07
- 为什么: 更新试探用例原用 150 个定时片发假下载，CI 调度一拉长来源就从 Github 变成 Mirror，挡了别的 PR 两次；修法又在每次 Pending 时重置检查点，额外唤醒能让夹具一直扣住尾字节，直到生产代码正确判停滞，再挡一个 PR。稳定区间以已收字节不变为准；反证时在原驱动里注入额外轮询，须仍绿，撤掉修复须红。
- 证据: #1798, #1801

### L-171 给壳诊断包加闭集事实，按「sidecar 已跑过」列全适用的失败码，各写一条用例
- 类: 别这样
- 触发: src-tauri/src/shell_report.rs, src-tauri/src/sidecar/startup_phase.rs, tests/golden/desktop_startup_phase.json, tests/test_app_main_startup.py
- Seen: 2026-11-18
- 为什么: 启动阶段只挂在握手超时一个码上，用例还断言「别的码带了阶段要丢掉」，把缺口钉成了规则；打开上次项目只接 RuntimeError / OSError，桩也只抛 RuntimeError，其余异常让引擎在握手前退出，没有用例碰到，一份用户反馈的包因此看不出原因。启动期只接部分异常的 try/except，用参数化用例喂 ValueError、KeyError、UnicodeDecodeError。
- 证据: #2014

### L-188 卸载器里只在真卸载时做的清理，按真卸载、应用内更新、手动覆盖安装三条路各验一次
- 类: 别这样
- 触发: src-tauri/windows/installer.nsi, scripts/winlab/installer-check.ps1
- Seen: 2026-12-12
- 为什么: 只按 `/UPDATE` 判「是不是真卸载」，手动下载新版覆盖安装时安装器先跑旧卸载器、不带 `/UPDATE`，用户接好的 AI 编辑器会被清掉；改成安装器另传自己的标记。真机验收走 `/P` 的先卸后装，用卸载器写的记号证明旧卸载器真跑过。Lab 清安装记忆只清默认值、别删整条键，否则旧卸载器弹语言框、在看不见的会话里像卡住。
- 证据: #2755
