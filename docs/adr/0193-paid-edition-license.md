# ADR 0193：高级版授权基建——Stripe 收款 → 签发授权令牌 → 应用内激活

日期：2026-11-18 · 状态：**Proposed（本 ADR 只定契约；服务端、引擎、前端各一路实现。全部先在 Stripe 测试模式里走通，正式收款未开）**
**1.0 收敛纪律：新增产品能力。维护者 2026-11-18 裁决立项并给豁免，登记在 `docs/1.0-release-readiness.md` §1.8；入口在服务端验通前默认藏起来（§七「上线开关」）。**
相关：[0187 外部审阅](0187-external-review-share.md)（CloudBase、设备签名、出站笼子、上线开关的出处）、[0155 期刊标准库](0155-journal-catalog.md)（Ed25519 验签与 PyNaCl 延后 import 的出处）、
[0118 发送问题反馈](0118-diagnostics-send-report.md)（`diagsend` 出站笼子）、[0008 会话认证](0008-unified-local-session-auth.md)（新端点不得绕过）；
隐私声明 `docs/privacy.md` 新增一节（措辞待维护者点头，§九）。

## 问题

Tavotto 要有收入来抵持续的开销（模型调用、CloudBase、CDN），而且要尽快验证付费需求。约束有四条：

1. **永久免费承诺**（官网 FAQ，维护者 2026-11-10 公开）：已经上线的功能永远免费，付费只能买**新增**的东西。
2. **仓库是 AGPL-3.0**：本地任何「锁」别人都能改掉。真正的价值必须放在服务端或授权才能拿到的内容上，本地判断只管界面怎么显示。
3. **所有用户当小白**：激活、断网、过期、验签失败都不许报错卡住，一律静默回到免费版。
4. **大陆用户占多数**：激活接口必须在大陆稳定可达（中国站不用 Vercel 就是因为这个）。

商业细则（权益表、价格、名额、AI 额度）维护者 2026-11-18 定为「先接通基建，细则再谈」。所以本 ADR 只定**管道**，任何价格和权益都不写进代码。

## 决定

### 一、付费只能拦新功能（不变量）

- 权益是一个**闭集的功能键**：本 ADR 登记 `hosted-ai`（内置 AI 额度）和 `review-plus`（外部审阅加量；**修订 2026-12-03**：兑现为每天新建 20 个链接，经授权服务签的审阅加量凭证 `POST /v1/review/pass`，见 [ADR 0187](0187-external-review-share.md) §三之一）两个键；2026-11-20 加 `quick-layout`（一键排版，[ADR 0199](0199-quick-layout.md)，闭源组件经 [ADR 0198](0198-closed-source-pro-extension.md) 分发）；2026-11-24 加 `change-plan-rerun`（修改方案卡的批注重改，[ADR 0206](0206-change-plan-card.md) §五，纯本地逻辑、不涉闭源组件，调用点 `engine/changeplan.py`）。2026-11-27 加 `submission-pack`（投稿核对：跨画布一步核对、统一命名进投稿文件夹、带原文截图的核对报告，[ADR 0216](0216-submission-check.md)；开源调用点 `engine/submissioncheck.py`，闭源组件命令 `submission_check.plan` 见 0216 §九）。2026-11-28 加 `mechanism-diagram`（机理图（示意图框免费，语义图元与通路图算高级版）：[ADR 0220](0220-mechanism-diagram-protocol.md)，图元几何与通路布局在闭源组件，编排与核对在开源 `engine/mechanism.py`，调用点只此一处；**修订 2026-12-24**：图元撤掉后这个键改管「从零画整张机理图」，纯开源逻辑，唯一调用点 `engine/drawhost.py`，见 [ADR 0223](0223-agent-drawing-harness.md) 修订 2026-12-24）。2026-12-22 加 `style-brush`（样式刷：吸取、命名保存、点图套用；时间线的「修改」视图与逐项撤回免费，[ADR 0250](0250-style-brush.md)，纯本地逻辑，调用点 `engine/stylebrush.py`）。具体内容由各自的 ADR 定。以后加键要改本节。
- **凡随任何一个正式版免费发布过的能力，代码里都不许出现权益判断**（不绑版本号：以后免费发布的能力同样一经发布即锁定）。外部审阅的免费额度（每台设备每天新建 1 个链接、更新不限、30 天顺延，ADR 0187 §三）随 0.21.3 发布即锁定，只能上调。
- 期刊库全量免费，不进权益（维护者 2026-11-18：按期刊收费等于随机筛用户）。以后的权益只能按「用得多 / 要省事」切，不能按「覆盖了谁」切。
- 看护：引擎里只有 `license.has(feature)` 一个入口；一个测试列出所有调用点，调用点只许出现在登记过的新功能模块里。
- 已登记的调用点：`engine/hosted_gateway.py`（`hosted-ai`，ADR 0200（内置 AI 额度））。它的 `available()`（经叶子 `hosted_ai` 转出）决定「Tavotto Agent」这条连接出不出现；改图 / AI 修复 / 数据出图的功能代码里**没有**权益判断。

### 二、收款：Stripe Checkout（托管付款页）

- 账户是维护者的 Stripe 香港个人账户。付款方式在 Stripe 后台配置：**银行卡 + 微信支付**。支付宝在该账户上开不了。Checkout Session 不再收 `payment_method_types`，以后台配置为准。
- **只做一次性付款**（`mode=payment`）：微信支付不支持订阅，Checkout 的订阅模式、Billing、客户门户在微信下都不可用。年付 = 买一次给一段时长；再买一次在原到期日上顺延。卡用户的自动续费见文末 2026-12-18 修订。
- **价格和权益只在 Stripe 里**：服务端只认带 `lookup_key` 的 Price，权益从 Price 的 metadata 读：`tavotto_features`（逗号分隔的功能键，必须都在 §一 的闭集里）、`tavotto_term_days`（时长）。metadata 缺失或含未登记的键，这个 Price 就不能下单。改价、加档、限量都在 Stripe 后台做，不发版。
- 官网要有价格页和可用的结账入口：这是 Stripe 审核微信支付的硬要求，正式收款前先上线（官网仓库另开 PR）。

### 三、服务端：腾讯云 CloudBase（维护者 2026-11-18 选定）

- 代码在 `Tavotto/infra` 的 `serverless/license/`，与 `serverless/review/` 分开。部署在外部审阅同一个环境（维护者 2026-11-18 同意），但**函数、集合、密钥都独立**（集合前缀 `lic_`），不读写审阅的任何数据，也不改环境级设置。
- 域名：`license.tavotto.cn`（客户端钉死，见 §五 `LICENSE_HOSTS`）。绑定是生产动作，先报合并大队长、维护者批准。
- **测试模式与正式模式彻底隔离**：
  - 两套函数各带 `STRIPE_MODE=test|live`，`event.livemode` 与之不符的事件一律 400 拒收；
  - 两套集合（`lic_test_*` / `lic_*`）；
  - 两把签名密钥：测试密钥的公钥**不进**正式版的 `PUBLIC_KEYS`，只在设了 `TAVOTTO_LICENSE_ENDPOINT` 的开发 / 验收环境里经 `TAVOTTO_LICENSE_TEST_PUBKEY` 认。测试卡 4242 换出来的令牌，正式安装永远不认。
- 2026-11-18 实测（上海出站，临时函数测完即删）：`api.stripe.com` 16/16 可达，热连接约 70–100 ms；`api.resend.com` 16/16 可达，热连接约 300 ms，偶发 1.6 s。所以发信必须异步并带重试。
- 接口（v1，**本节是唯一出处**）：

| 方法 · 路径 | 用途 |
| --- | --- |
| `POST /v1/checkout` | `{lookup_key, locale, email?, renew?}` → `{url}`：建 Checkout Session，返回付款页地址。新购时付款页上数量可调（1–20 份）；`renew = {license_id, device_pub, ts, sig}` 时是给本机这一份续费，数量固定 1。`lookup_key` 不在 Stripe 里或 metadata 不合规 → `price_unavailable` |
| `POST /v1/claim` | `{session_id}` → `{codes: [...]}`：付款成功页（`success_url` 带 `{CHECKOUT_SESSION_ID}`）直接显示这次买到的每一份的激活码，填错邮箱也拿得到；只在付款后 24 小时内、只对已开通的购买有效 |
| `POST /v1/stripe/webhook` | Stripe 事件入口，见下 |
| `POST /v1/activate` | `{code, device_pub, ts, sig}` → `{token}`：激活码换授权令牌，绑定这台设备 |
| `POST /v1/refresh` | `{license_id, device_pub, ts, sig}` → `{token}` 或 `{state: "revoked" \| "expired"}` |
| `POST /v1/recover` | `{email}`：把激活码重新发到这个邮箱；不论邮箱是否存在，回答一样 |
| `POST /v1/devices/release` | `{license_id, device_pub, ts, sig}`：本机解绑，腾出名额 |
| `GET` · `POST /v1/devices/reset?t=<令牌>` | 电脑丢了时清空这份授权的所有设备：GET 只回确认页、不写任何东西，POST 才清空；令牌来自 `recover` 邮件 |
| `POST /v1/pro/manifest` | 已授权设备取高级版闭源组件的发布清单与限时下载地址；契约以 [ADR 0198](0198-closed-source-pro-extension.md) §五 为唯一出处；本机客户端 `license.pro_manifest()`，设备签名 `op = pro_manifest`（同 §五 的 `op` 闭集） |

- **webhook 处理**：
  - 用 Stripe 官方库对**原始请求体**验签（`constructEvent`），验不过回 400。
  - **幂等的主语是「这一笔购买」，不是事件**：以 Checkout Session id 为键写一条购买记录，「不存在才写入」与开通在同一步完成（先占 `_tx_lock` 再读再写，照 `serverless/review/` 在 PG 模式下的做法；该环境的事务本身不防并发覆盖）。处理中途失败就回 5xx，让 Stripe 重试；重试与 `completed` / `async_payment_succeeded` 两个事件都到，都只算一次。
  - `checkout.session.completed` 且 `payment_status == "paid"`，或 `checkout.session.async_payment_succeeded` → 开通这笔购买。
  - `charge.refunded` 且全额退款、`charge.dispute.created` → 作废**对应的那一笔购买**（经 PaymentIntent 找到 Session）；部分退款不改权益。
  - 其它事件一律回 200 不处理。
- **一份 = 一个授权 = 一个激活码**（维护者 2026-11-18 定）：一次新购买了 n 份，就开 n 个互相独立的授权，各有自己的激活码、设备名额和到期日。同一个邮箱可以持有任意多份；想在更多电脑上用就多买几份，也可以把其中一份的激活码给同门用。
- **每份授权 = 购买台账**：一份授权下挂若干笔购买（首购 + 各次续费），每笔记 `{session_id, payment_intent, lookup_key, features, term_days, paid_at, state: paid|void}`。权益**由未作废的购买算出**：按付款时间顺序把各笔时长首尾相接得到各段 `[起, 止)`，到期日是整条链的末端；功能键只取**止于现在之后**的那些段的并集（已经过期的那一段买的功能不再算）。
- **续费**只顺延指定的那一份（`checkout` 带 `renew`，由已激活的设备发起，所以知道是哪一份）；不带 `renew` 的购买一律是新的份数，不会自动挂到老授权上。
- **退款**：全额退款或争议 → 这笔购买作废，它开出的那几份授权（续费则是被续的那一份）按台账重算，没有剩余有效购买的就失效；部分退款不改权益。
- **激活码**：每份一个，`TVK-XXXX-XXXX-XXXX`，Crockford base32、60 位随机。服务端只存 HMAC-SHA256（服务端密钥），常数时间比较。明文只存在两处、都有期限：待发邮件记录（发出即删，最多保留 24 小时）、`claim` 用的显示槽（付款后 24 小时删除）——两处都用服务端密钥 AES-GCM 加密保存。之后谁也拿不回明文：`recover` 给这个邮箱名下每一份**换发新码**，旧码随即失效，已激活的设备不受影响。
- **发信异步**：开通时写一条待发邮件记录，由定时函数 `license-mailer`（每分钟）发出，失败指数退避重试，最多 24 小时；超时只删明文，用户可用 `claim` 或 `recover` 拿码。webhook 本身不等发信。
- **设备名额**：每份授权最多 2 台设备（维护者 2026-11-18 定；服务端配置项，改它不用发版），满了以后 `activate` 回 `device_limit`。**修订（2026-12-03）**：上限改为按授权计，取台账里有效购买的 `devices` 最大值，缺省仍是这里的配置值；买断档 = 1，并有换机冷却（[ADR 0230](0230-pro-perpetual-license.md) §五）。在用的电脑上可以直接解绑（`devices/release`）；**电脑丢了或重装了**，就用 `recover`：邮件里除了新码，再附一个「清空这份授权的所有设备」链接 `GET /v1/devices/reset?t=<令牌>`（令牌由服务端密钥派生，24 小时有效、一次性）。打开链接只看到一个确认页，什么都不写（邮件扫描器会自动打开链接）；点页面上的按钮（`POST` 同一地址）才真正清空。
- 失败码闭集：`invalid_code`、`device_limit`、`device_cooldown`（买断授权换机冷却，[ADR 0230](0230-pro-perpetual-license.md) §五）、`revoked`、`expired`、`price_unavailable`、`rate_limited`、`network`、`server`、`local_storage`（本机授权文件写不下去，多半是安全软件拦截；只由客户端判，服务端发了不认；TVM-VCKA 补充）、`client_error`（与前端 `license.failure.*` 对拍）。
- 限流：`activate` / `recover` / `claim` 按来源 IP 每小时 20 次、按激活码 / Session 每小时 10 次；`checkout` 按来源 IP 每小时 30 次。

### 四、授权令牌

- 格式与远程期刊目录同形：`{"payload": base64(JSON), "sig": base64(Ed25519(payload)), "kid": "<密钥号>"}`。
- payload 字段：

| 字段 | 含义 |
| --- | --- |
| `v` | 1 |
| `lid` | 授权号（随机，不含邮箱） |
| `features` | 功能键数组（§一 闭集） |
| `exp` | 权益到期时刻（UTC 秒） |
| `iat` | 签发时刻 |
| `device` | 绑定设备公钥的 sha256 |
| `refresh_after` | `iat + 1 天`：过了这个时刻客户端才去刷新 |
| `offline_until` | `min(exp, iat + 断网宽限)`：断网时最多用到这里。宽限 14 天（维护者 2026-11-18 定；服务端配置项，改它不用发版） |
| `email_hint` | 打码后的邮箱（`m***@gmail.com`），只用于界面显示 |
| `perpetual` | 可选，买断的永久本地权益 `{features, maint_until}`；判断规则与签发条件以 [ADR 0230](0230-pro-perpetual-license.md) §三 / §四 为唯一出处 |

- 签名密钥是**新的一对**，不与期刊目录共用。私钥只在函数环境变量里，由维护者本人放进去。公钥按 `kid` 内置在应用里（`license.PUBLIC_KEYS`），换密钥 = 发版加新 `kid`，旧 `kid` 保留到它签出的令牌全部过期。
- 令牌里不放邮箱明文、价格、付款信息。

### 四之二、试用令牌（修订，2026-12-09；维护者同意「一键排版给免费试用一次」，服务端发令牌）

- **修订（2026-12-10，维护者决定：1.0 不提供一键排版免费试用）**：原因是设备密钥在本机生成，换一把就能反复领试用，而每次领到试用都会下载完整的高级版组件包，等于把高级版代码免费公开。本节描述的试用令牌、`POST /v1/trial` 与客户端的试用代码（`has_trial` / `trial_begin` / `trial_consume` / `TRIAL_FEATURES` / `trl_` 识别、`status.trial_available`）已于该日撤销（revert #2713），服务端同步回滚；以下为当时的设计记录，保留作历史，不再生效。
- **形状**：同一把签名密钥、同一信封，负载多两个字段：`trial: true`、`uses: 1`；`lid` = `trl_` + 14 位 base32（由设备哈希经 HMAC 算出，同一设备恒定），`features` 只有 `["quick-layout"]`（闭集，只一键排版能试），`exp` 很短（默认 120 分钟，服务端 `TRIAL_TTL_MIN`），`refresh_after = offline_until = exp`（不刷新、不给断网宽限），`email_hint` 空，`device` 绑定请求的设备。
- **服务端记次数，按设备**：`POST /v1/trial`（设备签名，`op = "trial"`）签发——**签发不扣次数**（下载组件失败、断网、方案排不出来、令牌过期都不烧掉这一次，过期了可以再要）；`POST /v1/trial/consume`（`op = "trial_consume"`，幂等）才扣，客户端在**方案成功之后**调；之后同一设备再要回 200 `{"state": "used"}`（不是错误码，不动 §三 的失败码闭集）。记录 id = HMAC(设备哈希)，只存 `issued_at / last_issued_at / used_at`，不存公钥 / IP / 邮箱。限流：每 IP 每小时 30 次、每设备每小时 12 次。`op` 闭集加 `trial`、`trial_consume`（客户端 `license.OPS`、服务端 `devicesig.ts` 同步）。
- **为什么服务端扣、不靠 sidecar 回执**：sidecar 不知道「方案有没有被应用」（那是引擎后半程的事），也没有网络；只让客户端本地记次数，删一个文件就能无限试。所以：本机先记（`license/trial.json`）并删掉试用令牌，再后台告诉服务端；告诉不成（断网）就留标记，之后每天的后台刷新补报；服务端的「用掉了」优先于本机（下次要令牌时回 `used`，本机跟着记）。
- **试用令牌占 `token.json` 的位置**（只在本机没有真正的授权令牌时才会写入）：组件 sidecar 自核读的就是这份文件，所以组件不用改；但主程序侧 `has()` / `status()` / `token_envelope()` / `refresh()` / 解绑 / 账户一律**不认**它（`trial: true` 的令牌不是授权，`status.licensed` 为假、`state` 仍是 `none`）。激活真正的授权码会覆盖它。已有过授权令牌的设备（含过期、吊销）不再给试用。
- **调用点**：`has_trial` / `trial_begin` / `trial_consume` 只许 `engine/quicklayout.py`，`trial_token_present`（只问「有没有一张没过期的试用令牌」，不是权益判断，给 `proinstall.py` 决定要不要查组件更新）另给 `engine/proinstall.py`；`tests/test_license_callsites.py` 用同一个扫描器看护，加试用入口要同步改本节与 ADR 0199 §十四。
- **`/api/license/status`** 多一个只读键 `trial_available`（本机判断、不联网：功能开着、没有真正的授权令牌、本机没记过「用掉了」）；有授权时为假，功能关闭时没有这个键。
- **已知限制（如实写明，不要求防住）**：「一台设备」= 本机设备密钥（`data_dir()/license/device.key`）的哈希，服务端只据此计数。重装系统、换硬件、删掉应用数据目录都会得到新的设备密钥，再算一台新设备、能再试一次；本机的 `trial.json` 只是与服务端互相印证，不是防线（服务端判「已用」优先于本机，本机记录丢了也只是多问一次服务端）。
- **局限（写明，不假装做到）**：按设备计，删掉本机数据目录换一把设备密钥能再试一次，靠限流与「一次试用价值有限」兜底，不做账号 / 指纹；试用窗口内改过的客户端理论上能多排几次（sidecar 只核签名 / 设备 / 时间 / 功能键），窗口 = `TRIAL_TTL_MIN`。
- **隐私**：新增一条出机请求，只在没有授权的设备上、用户第一次点一键排版时发：设备公钥、签名、时间戳（`/v1/trial`），方案成功后再发一次同形的 `/v1/trial/consume`；组件下载同 0198 §五，只是清单请求带的是试用授权号。不发项目、脚本、数据、路径、本机信息。措辞见 `docs/privacy.md`「Paid edition components」。

### 五、客户端

- `engine/license.py`：
  - 存储在 `config.data_dir()/license/`：`token.json` + `device.key`（Ed25519 私钥 32 字节），文件权限 0600，锁 + 原子写。不写进 `config.json`，也不写进项目文件。
  - 验签走 PyNaCl，延后到用的时候才 import（与 `journalremote._ed25519_verify` 同一个函数，提出来共用，不复制）。
  - `has(feature)` 成立的条件：签名有效、`kid` 已知、`device` 是本机、`now < offline_until`、`now < exp`。任何一项不满足都当作免费版，不报错。另一条成立路径：功能键在令牌的 `perpetual.features` 里（买断，不看 `exp` / `offline_until`，[ADR 0230](0230-pro-perpetual-license.md) §四）。
- 联网时机：只有用户点「激活」，或本机已有令牌且过了 `refresh_after` 时（每次启动最多一次，之后每天最多一次）。**没有令牌时一次网络都不发。** 出站全走 `diagsend._send`，目的地钉死在 `LICENSE_HOSTS = {"license.tavotto.cn"}`。
- 作者端请求（`activate` / `refresh` / `release`）带设备签名：请求体含 `op`（闭集 `activate | refresh | release | renew | pro_manifest | me | ai_usage | review_pass | plate_name | renewal_portal`，服务端核对与端点一致，防止截获的签名拿去别的端点重放）、`device_pub`、`ts`，对去掉 `sig` 的规范化请求体（键排序、紧凑 JSON、不许浮点）的 sha256 连同时间戳用本机设备私钥签名，时间戳偏差 > 10 分钟服务端拒收；被签名字节串的精确定义以 `serverless/license/README.md` 与它的固定向量测试为准（与 ADR 0187 §三 同形，但是**另一把**设备密钥，不与审阅共用）。
- `/api/license/*`（会话认证照旧）：`status`、`activate`、`refresh`、`release`、`checkout`（返回付款页地址，由前端在系统浏览器打开）；Pro 页另有只读的 `account`（包 `/v1/me`：类型、设备名额）与 `usage`（包 `/v1/ai/usage`：内置 AI 已用比例），打开 Pro 页才取、缓存 60 秒，**失败一律静默降级**（`{ok:false}` / `{agent_used:null}`），没有令牌零网络；`plate-name` 写本机 `license/plate.json`（创始铭牌的刻字；默认不联网，勾选「在官网支持页展示」后才同步，见文末 2026-12-14 修订）、`plate-public` 记录这个勾选。
- 编辑器经 MCP 接入时与桌面版共用同一个数据目录，所以应用里激活一次，编辑器那边也生效。
- 诊断包与遥测：`license/` 目录整个排除；激活码、令牌、`email_hint` 列入脱敏规则。
- 逃生口：`TAVOTTO_NO_LICENSE=1` 时整个功能不出现、不联网，`has()` 恒为假。
- 开发 / 验收：`TAVOTTO_LICENSE_ENDPOINT` 指向测试模式的服务端；设了但不合规则，功能关闭，不回退到线上。

### 六、服务端用户的权益判断

- 消费权益的服务（以后的内置 AI 转发、审阅加量）**每次请求都在服务端判断**：
  - 验令牌签名与 `exp`；
  - 验请求带的**设备签名**，且该设备公钥在授权的设备名单里（令牌本身不是不记名凭证，拷到别的电脑上没用，每份 2 台的上限才有意义）；
  - 由授权的购买台账算出当前权益（读 `lic_` 集合），作废立即生效。
  改客户端绕不过。
- 这些服务各自的 ADR 定额度和计量；本 ADR 只保证令牌和授权记录可供它们读。

### 七、上线开关与上线步骤

- `license.PRODUCTION_LIVE = False`：服务端在正式模式部署并验通之前，正式安装里看不到任何入口、零网络（与 ADR 0187 同做法）。
- 下面每一步都先报合并大队长，再由维护者本人批准：
  1. 测试模式部署服务端，走通「付款 → webhook → 开通 → 发信 → 激活 → 刷新 → 退款撤销」；
  2. 官网价格页上线、Stripe 微信支付审核通过；
  3. 正式模式配 webhook 端点、放正式密钥；
  4. 维护者本人真付第一笔、走完全程；
  5. 另开 PR 把 `PRODUCTION_LIVE` 改为 `True`。

### 八、界面（截图稿另给维护者过目后定）

- 入口放在设置「关于与更新」里，一行。没有横条、弹窗、角标，不撑大原有卡片。
- 激活：粘贴激活码 → 一句话结果。失败按失败码给一句人话（例如「这台电脑已经是第 4 台了，先在别的电脑上解绑」）+ 一个按钮。
- 新功能未解锁时：照导出灰格式气泡（#1820）的做法，置灰 + 悬停一句话 +「了解高级版」，不弹窗。

### 九、隐私（措辞待维护者点头）

- 新增一条出机数据流：用户在 Stripe 付款页填的邮箱与付款信息由 Stripe 处理；服务端只存邮箱、授权号、功能键、到期时间、Stripe 的 Session / PaymentIntent 号、绑定设备公钥的哈希。
- 应用侧只在激活和刷新时发送：激活码或授权号、设备公钥、签名、时间戳。不发项目、脚本、数据、路径、本机信息。（修订 2026-12-09 曾加一条试用请求，2026-12-10 已撤销，见 §四之二。）
- `docs/privacy.md` 新增「Paid edition and license activation」一节，具体措辞由维护者本人确认后才合入。

### 十、维护者 2026-11-18 定的参数

| 项 | 定为 | 改它要不要发版 |
| --- | --- | --- |
| 每份授权的设备数 | 2 | 不要（服务端配置） |
| 断网宽限 | 14 天 | 不要（服务端配置，写进令牌） |
| 一份对应什么 | 一份 = 一个激活码；一次可买多份，同一邮箱可持有多份 | 不要（服务端逻辑） |
| 部署环境 | 与外部审阅同一个 CloudBase 环境，函数 / 集合 / 密钥独立 | 不要 |
| 价格、档位、名额、各档含哪些功能键、时长 | 金额与名额未定；不在代码里，全在 Stripe Price | 不要 |

2026-11-19 维护者补充拍板：

| 项 | 定为 | 改它要不要发版 |
| --- | --- | --- |
| 定位 | 高级版 = 「AI 时代的学术产出引擎」；卖的只能是新能力（内置 AI、AI 从数据直接出图、外部审阅加量），今天免费的（含期刊规范库与按期刊检查 / 修正）一律不进付费列 | 不要（官网文案） |
| 付费模式 | 按时长的通行证，一次性付款、不自动续费、可叠加（台账首尾相接，买了投稿季再买年度，年度接在后面）。四档：年度 · 研究者（365 天，创始权益只给年度）、投稿季（90 天，约年度 40%）、冲刺月（30 天，约年度 20%）、课题组（年度 × 份数）。Stripe `lookup_key`：`founding_year_*`、`season_90_*`、`sprint_30_*`（`_cny` / `_usd`） | 不要（加 Price 即可，台账已支持） |
| 退款 | 付款后 1 天内无理由全额退款，写信即可；维护者在 Stripe 后台退款，`charge.refunded` 照 §三 作废该笔购买 | 不要 |
| 应用内「购买」/「续费」 | 打开官网价格页（`/zh/premium/` 或 `/premium/`），在官网选档；应用不再指定档位 | 改入口要发版 |

## 后果

- 正面：付款、开通、发信全自动；价格和档位改在 Stripe 后台，不发版；大陆可达；改客户端绕不过服务端的权益判断。
- 代价：多一条出机数据流和一个付费链路；一份的激活码可以转给别人用（这是允许的；每份 2 台上限与服务端判断保证一份只值一份）；微信付款只能一次性，续费靠用户再买。
- 未做（NOT_RUN）：服务端实现；测试模式全流程；官网价格页；Stripe 微信支付审核；正式模式；Windows / macOS 真机；卡用户自动续费；发票；内置 AI 转发与审阅加量本身。

## 修订（2026-12-11）：官方冻结产物不认开发开关

问题：§三「测试密钥只在设了 `TAVOTTO_LICENSE_ENDPOINT` 的开发 / 验收环境里认」按「端点合规」判断，而正式主机本身也是合规端点，全仓又没有「这是官方产物」的标记，
于是官方构建上也能靠环境变量认一把自己的公钥。判据改为两层、同一处出口 `license.dev_endpoint_active()`：

1. **官方冻结产物里一律不认**（`engine/buildchannel.py`，唯一判据，纯标准库）：`TAVOTTO_LICENSE_TEST_PUBKEY`、`TAVOTTO_PRO_DIR`、`TAVOTTO_PRO_TEST_RELEASE_PUBKEY` 在任何 PyInstaller 冻结进程里都不起作用；
   标记由打包写进 PYZ（见 ADR 0198 §八 修订），冻结产物里标记缺失仍按发行处理（fail closed）。环境变量与用户可写目录都翻不掉它。
2. **非冻结形态（源码 / pytest / wheel）也收紧**：测试公钥只在端点**解析成回环开发端点**时认，指向正式主机时不认。
   联调用例相应改成回环端点 + `TAVOTTO_DIAG_DEV_LOOPBACK=1`（`tests/test_license.py`、`tests/test_hosted_ai.py`）。

`TAVOTTO_LICENSE_ENDPOINT` 本身不受影响（仍受主机白名单约束，`PRODUCTION_LIVE` 关着时正式验收靠它）。

**取值表**：源码 / pytest / `run.sh` = 非发行；pip / PyPI wheel 与 editable = 非发行；桌面冻结产物 = 发行；冻结但标记缺失 = 发行；CI 的 e2e 验收构建 = 非发行（仅放开 `--insecure-no-auth`，见 ADR 0008 修订）。
**wheel 判非发行的理由与残留**：仓库是 AGPL，wheel 里的源码本来就能改，site-packages 里的标记文件用户可写，写了也没有防护力，反而挡住对 wheel 的联调；
所以 wheel 上「回环端点 + `TAVOTTO_DIAG_DEV_LOOPBACK` + 自己的公钥」仍能让本机 `has()` 为真，这是已知并接受的残留——真正的权益判断在服务端（§六）。
目标是「官方冻结产物不能靠环境变量绕过」。

## 修订（2026-12-12）：过期 30 天后停止后台刷新

维护者决定：授权过期后，客户端**过期 30 天内**照常每天在后台刷新一次（续费多半发生在这段时间，付款后无需重新激活即可生效）；**超过 30 天**不再在后台联系服务端（`license.EXPIRED_BACKGROUND_REFRESH_S`）。之后只在用户打开 Pro 页（前端 `refreshQuietly`，失败静默）或手动点「刷新」时联系，续费后打开 Pro 页即恢复。原因：长期不续费的设备每天一次请求会持续叫醒服务端数据库（CloudBase 按 5 分钟一格计费），对用户没有好处。作废（`revoked`）的行为不变：不再刷新，只能重新激活。看护 `tests/test_license.py::test_background_refresh_stops_30_days_after_expiry_*`、`web/src/components/pro/proPage.test.tsx`「已过期：打开这一页就静默刷新一次授权」。

## 修订（2026-12-14）：创始铭牌名字可选公开到官网支持页

维护者批准：创始会员可以勾选「在官网支持页展示此名字」，让刻在铭牌上的名字与席位号、颁发日期一起显示在 tavotto.com 支持页。此前铭牌名字只存本机（`license/plate.json`，不联网），本节只在**用户主动勾选**时打开一条出机路径，默认仍是零网络。

- **默认关、零网络**：勾选框默认不勾；从没勾过（也没有「取消勾选后待撤下」）时，改名、清空都只写本机，一次请求都不发。旧 `plate.json`（没有新键）读作「不公开」。
- **请求**：`POST /v1/founding/name`，设备签名（同 `/v1/me`），`op` 闭集加 `plate_name`（客户端 `license.OPS`、服务端 `devicesig.ts` 同步），负载 `{license_id, name}`，`name` 是字符串（公开 / 更新）或 `null`（撤下）。应答：200 `{state:"ok", shown}`、200 `{state:"revoked"}`、409「不是创始会员」、400 / 401。服务端清洗名字（≤ 24 字符）；取消勾选后官网约 10 分钟内撤下。
- **本机状态**：`plate.json` 保持 `"v": 1`，新增 `public`（期望状态）与 `synced`（服务端是否已反映）；`synced` 不暴露给界面，`status().founding` 只多一个 `public`。
- **同步时机**：勾选 / 取消（`POST /api/license/plate-public`，`{public: bool}`）时立刻一次；公开中改名同步新名字；公开中清空名字 = 撤下并取消勾选。失败（断网、`revoked`、服务端错误）不报错，只留 `synced = false`，由既有后台刷新线程每轮最多重试一次，不新增定时器 / 线程。409 = 不是创始会员：把「公开」关掉、记为已同步。
- **隐私**：授权目录仍整个排除出诊断包与遥测；名字只在用户勾选后发给授权服务（措辞见 `docs/privacy.md`「License activation and Pro account」与 `docs/privacy.zh-CN.md` 对应节）。

## 修订（2026-12-18）：冲刺月可选银行卡自动续费

维护者决定：**只做冲刺月、默认仍是一次性付款、每期扣款后 24 小时内可全额退款，退款同时停止续费**。其余档位与微信支付、支付宝不变；已有用户不会被改成自动续费。

- **下单**：`POST /v1/checkout` 带 `auto_renew: true`，服务端换用循环价 `sprint_30_auto_<币种>`（每 30 天，metadata 与冲刺月相同；周期与时长不等就不卖），Checkout 用 `mode=subscription`。不能与优惠码同用。
- **开通**：首期由 `checkout.session.completed` 开通；之后每期由 `invoice.paid`（`subscription_cycle`）顺延**同一份**授权，激活码不变。续扣的幂等主语是账单 id，其余仍是 Session id（§三）。
- **宽限**：Stripe 在周期末约 1 小时后才扣款，客户端每天只刷新一次，所以链的最后一段是自动续费时到期日多给 2 天；不逐期累加。
- **停扣**：退款或拒付 → 作废那一期，订阅设为本期结束后终止，并停掉草稿与未付账单的自动扣款。不用「立即取消」：Stripe 账户要求人工批准，批准前仍可能扣款。
- **管理**：`POST /v1/renewal/portal`（设备签名，`op = renewal_portal`）→ Stripe 管理页面地址，用户在那里取消或换卡；本机经 `POST /api/license/renewal-portal` 取地址，由系统浏览器打开。
- **账户**：`/v1/me` 在自动续费开着时多一个 `auto_renew: {next_at}`（UTC 秒；Stripe 先翻周期再扣款，本期的钱没到账时为 `null`，Pro 页照常显示有效期与剩余天数）。Pro 页据此显示下次扣款日，并以「管理自动续费」代替「续费」，避免重复付款；开着时不发到期提醒，`account` 也不走 60 秒缓存（从管理页面取消后切回来要立刻看到）。
- **开关**：服务端 `AUTO_RENEW=1` 才能新开，默认关；关着时已有订阅照常续、照常能取消。
- **代价**：Stripe Billing 按续费金额另收 0.7%。
