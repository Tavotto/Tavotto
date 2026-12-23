# 检查更新

> 原文出自 `src/tavotto/AGENTS.md`「检查更新」（2026-09-17 指导文档治理时迁出，正文逐字未改）。
> 这里是这一主题规则的**唯一全文**；`src/tavotto/AGENTS.md` 只留速查行。改规则改这里，并同步那一行。
> 看护用例（`src/tavotto/AGENTS.md` 那一行原「看护」格，2026-10-23 迁入；速查表不再列用例，加用例改这里）：`tests/test_updater.py`、`tests/test_outbound_https_trust.py`

<!-- agents-route
sheet: src/tavotto/AGENTS.md
order: 40
改到: `engine/updater.py`、`/api/update/*`
主题: 检查更新 → `update-check.md`
必守要点: 纯标准库；升级永不静默、升级后 `restart_required`；桌面模式整个关掉；HTTPS 只经 `tlstrust`
-->

- `engine/updater.py`（纯标准库）：查 GitHub Releases 最新 tag → 与
  `tavotto.__version__` 比 → 按安装方式给升级命令。仓库地址等常量在
  `engine/brand.py`，别处不得手写。
- 启动带 `TAVOTTO_NO_UPDATE_CHECK` 时后台线程和浏览器的非强制状态请求都不联网。
  仍可读缓存、手动检查，不改用户偏好。桌面壳的更新通道独立。
- **证书按平台原生校验**（2026-09-28）：`_fetch_latest_release` 用每次现建的
  `build_opener(tlstrust.https_handler(tlstrust.client_context()))`（truststore），不是模块级
  `urlopen`——`api.github.com` 的链根 USERTrust ECC 在干净 Windows 的证书库里起初没有（实测剔除侧
  6/6 `CERTIFICATE_VERIFY_FAILED`）。失败照旧只如实回报（`update_check_failed`，接口形状不变）；
  日志分得清：证书校验失败 WARNING、别的传输失败 INFO，根异常类型与信任来源闭集明文、消息在诊断包里
  哈希。看护：`tests/test_outbound_https_trust.py`。
- 默认每天一次、可在设置里关（关了**一个包都不发**）；升级永不静默进行，
  且升级后 `restart_required`（进程内存里还是旧代码）。
- **桌面版走另一条通道**（tauri-plugin-updater，来源编排见 ADR 0121：国内镜像 + GitHub）：后端在桌面模式把
  `/api/update/*` 整个关掉。细节见 `src-tauri/AGENTS.md`。
- 安装方式探测：包上两级有 `pyproject.toml` = source（只提示 `git pull`，
  绝不在源码树里跑 pip 覆盖用户工作副本）；`sys.prefix` 含 pipx = pipx；否则 pip。
- 升级目标优先取 Release 里的 `.whl` 资产 URL（没发 PyPI 也能升），
  退回按包名装。

## 速查表原要点（2026-09-25 迁入，#608）

`src/tavotto/AGENTS.md` 那一行的「必守要点」从这天起只留索引（Codex 自动拼接的 32 KiB 上限，#608）。
下面是当时写在那一格、而本文上面没有逐字出现的要点，原文照搬、一字未改；
它们与上文同等有效，改规则时一并改这里。

- 升级永不静默、升级后 `restart_required`
- 源码安装只提示 `git pull`
- 桌面模式整个关掉
