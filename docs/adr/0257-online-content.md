# ADR 0257：线上内容——Pro 功能列表不随应用更新

日期：2026-12-27 · 状态：**Proposed（范围由维护者 2026-12-27 定：先做 Pro 功能列表，再做数据出图的推荐顺序与理由文字；隐私说明待批，内容尚未上线）**
相关：[0155 期刊目录](0155-journal-catalog.md)（签名信封与公钥的出处）、[0193 授权](0193-paid-edition-license.md)、[0254 新功能卡](0254-feature-announcement-card.md)（内容仍随安装包走，本 ADR 不改它）。

## 问题

Pro 页「包含什么」那张表的名称、说明与顺序写死在应用里，改一个字也要用户更新整个应用。

## 决定

1. 官网放一份签名的静态文件 `app-content/content.signed.json`，应用验签后缓存。信封、验签、公钥、HTTPS 出口全用期刊目录那一套（`journalremote.open_envelope`），以 `kind` 区分用途，不另建钥匙与服务。
2. **只放内容**：名称、一句说明、顺序、最低版本。功能有没有只问 `license.has`；图标与演示从应用内置的里按名字选。不下发代码、链接或 HTML。
3. 这一版不认识的功能键、要求更高版本的项不显示。一项都不剩时用内置列表。
4. 一份内容整份采信或整份作废；`rev` 不得低于接受过的最高值。取不到、验不过、离线：用缓存，没有缓存用内置的。界面不报错。
5. 只在打开 Pro 页时取，成功后一天内不再取，失败一小时后可再试。请求不带任何参数与标识。`TAVOTTO_NO_ONLINE_CONTENT=1` 关掉；Pro 入口没开时不取。
6. 内容源在 `services/online_content/content.json`，用 `scripts/online_content.py` 校验与签名。所有文字先经维护者批准；签名与上线是单独批准的动作。
7. 不认识的节忽略，以后加「推荐顺序」一节不影响旧版。

## 后果

- 改文案不用发版；第一次打开 Pro 页时，列表可能在一两秒后换成新的。
- 新功能仍要应用里先有入口。
- 期刊目录的私钥多了一个用途；两边都核 `kind`，一种内容不能冒充另一种。

看护：`tests/test_online_content.py`、`web/src/components/pro/proFeaturesOnline.test.tsx`。
