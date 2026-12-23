/**
 * 品牌与格式标识的唯一出处。产品正式名称 Tavotto，拼写与大小写固定，
 * 界面任何地方不得再手写产品名。
 *
 * **这一档没有 LEGACY_*，是有意的**（与 `engine/brand.py` 同源的决定）：
 * 2026-08-20 从 Magplot 改名时选的是干净断裂，`magplot-package` / `.magplot` /
 * `magplot/objects@1` 一律不再认，Magic Matplot 时代那一档也一并去掉了——
 * 只认两代前的名字、却不认上一代的，那种半吊子状态比干净断裂更难解释。
 * 文档 schema 的迁移（`migrateToProject`，接受 schema 2/3）是另一回事，照旧。
 */
import type { Locale } from '@/i18n/locale'

export const PRODUCT_NAME = 'Tavotto'

/** 付费版的名字（维护者 2026-11-24：中英文界面都叫 Pro）。界面任何地方不得手写，文案里写 `{{pro}}`、调用处传这个常量 */
/** ↔ `engine/brand.py` 同名常量（严格同源对）；infra `serverless/license/src/brand.ts` 另有一份。看护：`tests/test_license.py::test_pro_name_is_one_constant_on_both_sides` */
export const PRO_NAME = 'Pro'

/** 仓库与发行地址（与 `engine/brand.py` 的 REPO_URL 同源） */
export const REPO_URL = 'https://github.com/Tavotto/Tavotto'
export const RELEASES_LATEST_URL = `${REPO_URL}/releases/latest`
/** 隐私说明（设置页「关于与隐私」、首启遥测询问都链到它） */
export const PRIVACY_DOC_URL = `${REPO_URL}/blob/main/docs/privacy.md`
/**
 * 「关于」页的「隐私政策」按界面语言打开对应版本（中文版是英文版的译本）。
 * 只有简体中文与英文两版：简体中文界面去中文版，其余语言（含繁体与二档各语）一律英文版——下面两个官网页同一口径。
 */
export const privacyDocUrl = (locale: Locale): string =>
  locale === 'zh-CN' ? `${REPO_URL}/blob/main/docs/privacy.zh-CN.md` : PRIVACY_DOC_URL
/**
 * 「在 Codex 里用 Tavotto（插件）」的使用指南（README 的章节锚点）。
 *
 * **「Tavotto for Codex」与「本机装了 Codex CLI」是两件事**：前者是把
 * Tavotto 装进 Codex（插件 + 技能 + MCP 画布），后者是 Tavotto 借用本机的
 * codex 命令行改脚本。设置页的两个小节分别对应这两个方向，别把它们的状态
 * 混在一起说。
 */
/**
 * 「联系作者」的收件地址（ADR 0145，与 `engine/brand.py` 的 FEEDBACK_EMAIL 同源）。只用于展示与
 * 失败时「复制地址」：全产品没有 邮件协议链接，也不唤起系统邮件程序。
 */
export const FEEDBACK_EMAIL = 'feedback@tavotto.com'

/**
 * 官网与它的「支持 Tavotto」页（设置页「关于与更新」的那颗按钮链到这里）。
 * 中文界面去官网的中文页，那一页同时给 Ko-fi 与爱发电两条路。
 */
export const WEBSITE_URL = 'https://www.tavotto.com'
export const supportPageUrl = (locale: Locale): string =>
  `${WEBSITE_URL}${locale === 'zh-CN' ? '/zh/support/' : '/support/'}`
/** 高级版价格页（四档通行证在那里选；应用内「购买」「续费」只是打开它） */
export const premiumPageUrl = (locale: Locale): string =>
  `${WEBSITE_URL}${locale === 'zh-CN' ? '/zh/premium/' : '/premium/'}`
/** 官网更新日志目录（列出每个版本）；更新内容不全时「更新日志」链接去这里，能看到漏掉的那几版 */
export const changelogIndexUrl = (locale: Locale): string =>
  `${WEBSITE_URL}${locale === 'zh-CN' ? '/zh/changelog/' : '/changelog/'}`
export const CODEX_GUIDE_URL = `${REPO_URL}#using-tavotto-in-codex-plugin`

export const PACKAGE_KIND = 'tavotto-package'
export const PROOF_KIND = 'tavotto-proof'
export const CLIPBOARD_FORMAT = 'tavotto/objects@1'
export const PACKAGE_EXT = '.tavotto'
