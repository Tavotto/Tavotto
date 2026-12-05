# ADR 0233：外部审阅的海外线路——英文界面的链接走 Cloudflare（review.tavotto.com），中文界面照旧走 CloudBase

日期：2026-12-05 · 状态：**Accepted（维护者 2026-12-05 拍板：按界面语言分线、海外域名 review.tavotto.com、进 1.0；实现分 PR 进行，海外线路由单独的上线开关控制，部署与开关逐步经维护者当面批准）**
**1.0 收敛纪律：新增托管面，属扩大产品能力。维护者 2026-12-05 给豁免，登记在 `docs/1.0-release-readiness.md` §1.8。**
相关：[0187 外部审阅](0187-external-review-share.md)（接口、额度、令牌、出图规格、隐私面全部沿用，本 ADR 只加「第二条线路」）、
[0205 Agent 发审阅](0205-agent-review-share.md)、[0204 Cloudflare 境外镜像](0204-cloudflare-overseas-mirror-and-probes.md)（「大陆用户的路径一律不变」的同一条硬约束）。
本仓库是公开仓库：本文不写云账号标识、密钥位置、资源 id；这些在 infra 私有仓库的运行手册里。

## 问题

外部审阅（ADR 0187）的服务端在腾讯云 CloudBase（上海），审阅网页只有中文。英文界面的用户把链接发给海外合作者：页面是中文、链接是 `.cn`、图和意见存在中国大陆。维护者 2026-12-05 要求英文用户也能完整使用外部审阅。

审阅网页的英文版（按审阅者浏览器语言切换）与线路无关，另在 infra 做（infra #96），两条线路共用同一份页面。

## 决定

### 一、两条线路，按「建链接那一刻的界面语言」分

| 线路 | 何时用 | 服务端 | 地址 |
| --- | --- | --- | --- |
| `cn` | 界面语言是中文（`zh*`） | 腾讯云 CloudBase（现有，不变） | `https://review.tavotto.cn` |
| `global` | 其他任何界面语言 | Cloudflare Workers + Durable Objects + R2（新） | `https://review.tavotto.com` |

- **前端决定线路、引擎只执行**（Python 不决定界面语言，`docs/rules/frontend/i18n.md`）：前端在「新建链接」与「查今天还能不能新建」的请求里带 `line`；引擎不看系统语言、不猜。
- **一个链接终生留在它被建出来的那一边**：分享记录（`review/shares.json`）新增 `line` 字段；更新、拉意见、回复、标记、停止分享、版本快照**一律按记录上的线路**，与此刻界面语言无关。老记录没有 `line` = `cn`。
- **Agent / MCP 发起的新链接**（ADR 0205）没有界面：引擎记住桌面前端最近一次报来的线路（`review/line.json`，前端每次启动 / 切换语言时报一次）；从没报过 = `cn`。
- **不做自动回退**：选了 `global` 而海外服务出错，就按 ADR 0187 的失败码闭集报错重试，**不**悄悄改发 `cn`（否则「图存在哪」不再由规则决定）。在中国大陆使用英文界面的作者，链接走 Cloudflare，大陆审阅者打开可能偏慢——这是按语言分线的已知代价。
- **上线开关**：`reviewshare.GLOBAL_LIVE`。海外服务部署并端到端验通（建链接、更新、审阅页、额度、停止后图片立即 404）前为 `False`——此时 `line=global` 按 `cn` 执行（英文界面照旧发到 `.cn`，与今天一样），**这是开关关着的定义，不是失败回退**。验通后单独一个 PR 改 `True`。开发 / 验收用 `TAVOTTO_REVIEW_ENDPOINT_GLOBAL`（规则同 `TAVOTTO_REVIEW_ENDPOINT`），设了就视为该线路开着。

### 二、主机按线路钉死，不取并集

- `REVIEW_LINES = {cn: review.tavotto.cn, global: review.tavotto.com}`。**cn 的响应不得给出 `.com` 的 `review_url` / 上传地址，反之亦然**：校验 `review_url`、上传地址、图片地址时只认**本线路**的主机。
- `cn` 的直传存储白名单不变（COS / CloudBase 后缀）；`global` 的上传与读图都经 Worker 自己（`https://review.tavotto.com/v1/blob/...`，HMAC 签名、短时效），**不签发 R2 的 S3 预签名地址**，白名单只有本线路主机一个。
- 设备密钥、签名格式、Pro 审阅加量凭证（`/v1/review/pass`）两边相同；海外服务同样验授权服务的公钥。

### 三、额度与限流按线路各自计数

两边各数各的（不共享数据库）：每台设备在每条线路上每天新建 1 个链接（Pro 20 个），更新不限。**同一天切换界面语言能在另一条线路上再建一个**——接受。防滥用兜底（IP 熔断、全站总量、每链接每小时 30 次版本、意见总数上限）两边同值。

### 四、海外服务端（infra `serverless/review/`，与 CloudBase 共用业务代码）

- 业务代码（`share.ts` / `reviewer.ts` / `validate.ts` / `auth.ts` …）两边**同一份**；只新增 Cloudflare 的适配器：`Store` → Durable Object（SQLite，自带事务；跨链接的查询与额度计数在同一个对象里，保证「未满才 +1」与「先锁再读」语义不变），`Blob` → R2 绑定（上传 / 读图经 Worker），`Clock` / `Secrets` / `Notify` 走 Worker 环境。现有行为用例对 Cloudflare 适配器再跑一遍（在 workerd 里），另加并发额度用例。
- 客户端 IP 只认 `CF-Connecting-IP`；HMAC 密钥与 CloudBase **不同**；图片响应 `Cache-Control: no-store`，停止分享后旧图片地址立即 404（11-17 CDN 缓存那一课）；清理任务每天一次（cron），不做分钟级定时。
- 审阅网页用 Workers 静态资源托管同一份构建产物（同源，CSP `img-src 'self'`）。

### 五、隐私

`docs/privacy.md`「External review links › Where it is stored」改为按界面语言写明两处存放地——**随打开 `GLOBAL_LIVE` 的那个 PR 一起合入**（开关关着时海外线路不存在，提前写会误导；措辞维护者过目后才合入）。上传内容、保留期、停止即删、逃生口 `TAVOTTO_NO_REVIEW_SHARE=1` 全部不变；`global` 线路的数据存放在 Cloudflare（美国公司，数据可能存放在用户所在国家 / 地区以外）。

维护者 2026-12-05 已批准的原文（打开开关的 PR 逐字替换 `docs/privacy.md` 的「Where it is stored」条，并在「Daily limit」条写明「on each of the two services」）：

> **Where it is stored.** This depends on the language of the Tavotto interface when you create the link. With the Chinese interface, the link is stored on a service operated by the Tavotto maintainers on Tencent Cloud CloudBase (mainland China), reached at `review.tavotto.cn`. With any other interface language, it is stored on a service operated by the Tavotto maintainers on Cloudflare (Cloudflare, Inc. is a US company; the data may be kept in data centres outside your country or region), reached at `review.tavotto.com`. A link always stays on the service where it was created: updates, comments and *Stop sharing* go to that service even if you change the interface language later. No other host is contacted for this feature (with Pro, see *Pro daily limit* below).

## 实施顺序

1. infra #96：审阅网页英文版（两边共用）。CloudBase 静态页部署经维护者当面批准。
2. 本 ADR + §1.8 豁免登记 + 隐私措辞（维护者过目）+ 待发说明。
3. 引擎与前端：`line` 字段与按线路钉主机，`GLOBAL_LIVE = False`。
4. infra：Cloudflare 适配器与 Worker（只合代码）→ 非正式主机名上的 staging 演练 → 生产（开 R2、建 Durable Object、绑 `review.tavotto.com`），每一步当面批准、先报合并大队长。
5. 真引擎端到端验通后，单独 PR 把 `GLOBAL_LIVE` 改 `True`，同一 PR 更新隐私说明与待发说明（海外存放）。**1.0 发版时开关若还没打开，1.0 的英文界面照旧发到 `.cn`（网页已是英文）。**

## 后果

- 正面：海外审阅者打开的是英文页面、`.com` 链接，图和意见不存在中国大陆；中文用户路径一字不变。
- 代价：两套托管面（同一份业务代码）；Cloudflare 用量计入现有 Workers Paid（估算远在包含额度内）；大陆的英文界面作者走海外线路可能偏慢；两条线路额度各自计数。
- 2026-12-05：R2 开通、Worker / Durable Object / 桶部署、`review.tavotto.com` 绑定、真引擎端到端全部通过（记录在 infra `serverless/review/README.md`），`GLOBAL_LIVE` 改 `True`。
- 未做（NOT_RUN）：Windows / macOS 真机从界面走一遍。
