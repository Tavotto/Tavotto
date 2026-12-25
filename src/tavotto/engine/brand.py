"""品牌与格式标识常量（纯标准库；Flask 父进程与 worker 都可 import）。

产品正式名称 Tavotto，拼写与大小写固定。

**这一档没有 LEGACY_*，是有意的。** 2026-08-20 从 Magplot 改名时选的是干净
断裂：`magplot-package` / `.magplot` / `magplot-proof` 一律不再认，Magic Matplot
时代那一档（`magic-matplot-package` / `.mmpack.zip`）也一并去掉了——只认两代前
的名字、却不认上一代的，那种半吊子状态比干净断裂更难向用户解释。
存量项目包需要能打开时，做法是写一个一次性转换脚本，而不是把读取端摊成三档。
（文档 schema 的迁移是另一回事，`migrateToProject` 那条链照旧。）
"""

PRODUCT_NAME = "Tavotto"

#: 产品通道（ADR 0234）：`stable` / `beta`，构建时写进产物，**全引擎只在这里读一次**；下面几个函数都由它派生，
#: 别处不得自己判断通道、也不得手写测试版的名字与标识。按路径单独装载本文件的构建脚本没有包上下文，它们在源码树里跑 = `stable`。
CHANNEL_STABLE = "stable"
CHANNEL_BETA = "beta"
if __package__:
    from .buildchannel import product_channel as _product_channel

    CHANNEL = _product_channel()
else:
    CHANNEL = CHANNEL_STABLE

#: 测试版的应用名（安装目录、Dock / 开始菜单、窗口标题、关于页）。`src-tauri/build.rs` 按行读它，
#: 并与 `src-tauri/tauri.beta.conf.json` 的 `productName` 严格同源。导出文件、项目包、文案里的产品名仍是 `PRODUCT_NAME`。
DISPLAY_NAME_BETA = "Tavotto Beta"

#: 测试版不接管的动作（接入 AI 编辑器、装 Codex 插件……）回的稳定错误码
ERR_BETA_CHANNEL = "beta_channel"


def is_beta() -> bool:
    return CHANNEL == CHANNEL_BETA


def display_name(channel: str | None = None) -> str:
    """应用名：只用在应用自己的名字出现的地方。"""
    return DISPLAY_NAME_BETA if (channel or CHANNEL) == CHANNEL_BETA else PRODUCT_NAME


def app_dir_name(channel: str | None = None, *, lower: bool = False) -> str:
    """配置 / 数据目录名。`lower` = Linux 的写法（`tavotto` / `tavotto-beta`）。"""
    name = display_name(channel)
    return name.lower().replace(" ", "-") if lower else name


#: 付费版的名字（维护者 2026-11-24：中英文界面都叫 Pro）。引擎侧凡是用户可见的「Pro」字样都从这里取，别处不得手写。
#: ↔ `web/src/lib/brand.ts` 同名常量（严格同源对）；infra `serverless/license/src/brand.ts` 另有一份（邮件 / 付款页文案用）。
#: 看护：`tests/test_license.py::test_pro_name_is_one_constant_on_both_sides`
PRO_NAME = "Pro"

PACKAGE_KIND = "tavotto-package"
PROOF_KIND = "tavotto-proof"
PACKAGE_EXT = ".tavotto"

# 分发标识：检查更新与 About 里的链接都从这里取，别处不得再手写仓库地址。
DIST_NAME = "tavotto"  # PyPI / wheel 包名
REPO_OWNER = "Tavotto"
REPO_NAME = "Tavotto"
REPO_URL = f"https://github.com/{REPO_OWNER}/{REPO_NAME}"
RELEASES_API = f"https://api.github.com/repos/{REPO_OWNER}/{REPO_NAME}/releases/latest"
RELEASES_URL = f"{REPO_URL}/releases"
#: 测试版的固定预发布（ADR 0234 第三期）：安装包、更新包与更新清单都挂在这一个 tag 上。
#: 同源：`src-tauri/tauri.beta.conf.json` 的 endpoint、`scripts/ci/beta_release.py`
BETA_RELEASE_TAG = "desktop-beta"


def releases_url() -> str:
    """「去下载新安装包」指向哪里：测试版指它自己的预发布页，不把人带去正式版。"""
    return f"{RELEASES_URL}/tag/{BETA_RELEASE_TAG}" if is_beta() else RELEASES_URL


#: 「联系作者」的收件地址（ADR 0145）。只用于**展示**与失败时「复制地址」——产品里任何地方都没有 邮件协议链接，
#: 也不唤起系统邮件程序；真正的投递由 Tavotto 服务器代发。↔ `web/src/lib/brand.ts` 同名常量（严格同源对）。
FEEDBACK_EMAIL = "feedback@tavotto.com"

#: 官网与它的高级版介绍页（「了解高级版」链到这里）。↔ `web/src/lib/brand.ts` 的 `WEBSITE_URL` / `premiumPageUrl`（严格同源对）；
#: 别处不得手写域名。看护：`tests/test_mechanism.py::test_premium_page_url_matches_brand_ts`
WEBSITE_URL = "https://www.tavotto.com"


def premium_page_url(locale: str | None) -> str:
    """高级版介绍页：中文界面（`zh*`）去 `/zh/premium/`，其余去 `/premium/`（与 `brand.ts` 的 `premiumPageUrl` 逐字对齐）。"""
    zh = isinstance(locale, str) and locale.lower().startswith("zh")
    return f"{WEBSITE_URL}{'/zh/premium/' if zh else '/premium/'}"


#: Codex 集成的安装参数。**唯一出处**——README 首用章节、`tavotto codex install`
#: 与 `docs/codex-plugin-distribution.md` 都从这里派生；两处手写就会漂，而漂了
#: 之后的症状是「照文档做装不上」，用户没法自己发现是哪一边错。
#: 看护：`tests/test_codex_install_cli.py::test_readme_and_cli_use_the_same_command`
CODEX_MARKETPLACE = f"{REPO_OWNER}/{REPO_NAME}"
#: 稀疏检出：市场快照只需要市场清单——插件本体来自发行分支（`git-subdir → plugin-stable`，
#: ADR 0043），不再从源码 checkout 里取，所以不必再把 `codex-plugin` 拉到用户机器上。
CODEX_SPARSE_PATHS = (".agents/plugins",)
#: **配置后的 marketplace 名**——与源 `Tavotto/Tavotto` 不是一回事：
#: `codex plugin marketplace remove` 收的是这个名字，给它 `owner/repo` 会被拒
#: （`/` 不是合法的 marketplace 名）。唯一出处是 `.agents/plugins/marketplace.json`
#: 的 `name`，看护在 `tests/test_codex_install_cli.py`。
CODEX_MARKETPLACE_NAME = "tavotto"
#: `codex plugin add` 的目标（插件名@marketplace 名）
CODEX_PLUGIN_REF = "tavotto@tavotto"
#: 插件在 Codex 那边的名字（`codex plugin list` 里的那一列）
CODEX_PLUGIN_NAME = "tavotto"
#: 插件在仓库里 / 发行分支里的目录名（marketplace 清单的 `path` 指向它）
CODEX_PLUGIN_SUBDIR = "codex-plugin"
#: 机器维护的发行分支：完整插件（含内嵌画布）的投影，由 scripts/plugin_publish.py 推进
#: （ADR 0043）。marketplace 的 `git-subdir` 来源指到它；源码分支上不再跟踪画布产物。
CODEX_PLUGIN_STABLE_BRANCH = "plugin-stable"
#: `git-subdir` 来源里的仓库地址（Codex 对 https://github.com/… 会自动补 .git，这里直接写全）
CODEX_PLUGIN_SOURCE_URL = f"{REPO_URL}.git"
#: 没有 git 的机器（只装了 Codex 桌面版的 Windows 最常见，#722）装插件的来源：发行分支的
#: GitHub 源码压缩包。分支本身就是一个本地市场（根上 `.agents/plugins/marketplace.json` →
#: `local ./codex-plugin`），解压后 `codex plugin marketplace add <目录>` 不需要 git。
#: GitHub 把这个地址 302 到 codeload，zip 注释里是那个提交的 SHA。
CODEX_PLUGIN_STABLE_ARCHIVE_URL = f"{REPO_URL}/archive/refs/heads/{CODEX_PLUGIN_STABLE_BRANCH}.zip"
#: 解压后顶层目录名（GitHub 源码压缩包的固定形状 `<仓库名>-<分支名>`）。`tavotto codex install`
#: 与 README 手动步骤（`Expand-Archive`）落到同一个名字，两条路装出来的是同一份本地市场。
CODEX_PLUGIN_STABLE_ARCHIVE_DIR = f"{REPO_NAME}-{CODEX_PLUGIN_STABLE_BRANCH}"
#: 每个 release 附带的插件构建清单（`.github/workflows/release.yml` 把 staging 的
#: `plugin-build.json` 拷成这个名字）。压缩包的 content_digest 要与它对上——发行分支与
#: release 附件由两道不同的工序写出，两边一致才算这份压缩包是那次发行的产物。
CODEX_PLUGIN_BUILD_ASSET = "codex-plugin-build.json"

#: Claude Code 插件的安装参数（ADR 0103）。**同一份插件目录、同一条发行分支**：
#: 仓库根 `.claude-plugin/marketplace.json` 的 `git-subdir` 指向
#: `CODEX_PLUGIN_STABLE_BRANCH` 上的 `CODEX_PLUGIN_SUBDIR`，插件里多一份
#: `.claude-plugin/plugin.json`。稀疏检出只要市场清单那一个目录。
#: 看护：`tests/test_claude_plugin.py`
CLAUDE_MARKETPLACE = CODEX_MARKETPLACE
CLAUDE_SPARSE_PATHS = (".claude-plugin",)
#: `claude plugin install` 的目标（插件名@marketplace 名）；两个名字各自的唯一出处是
#: `.claude-plugin/marketplace.json` 的 `plugins[0].name` 与 `name`
CLAUDE_PLUGIN_REF = "tavotto@tavotto"
#: WorkBuddy 装的是**同一份** Claude 插件（ADR 0109）：它的「插件市场 → 添加市场」收 `owner/repo`，
#: 读仓库根 `.claude-plugin/marketplace.json`，装 `CLAUDE_PLUGIN_REF`。界面里没有稀疏检出选项。
#: 看护：`tests/test_claude_plugin.py`
WORKBUDDY_MARKETPLACE = CODEX_MARKETPLACE

#: DeepSeek Harness 的 bundle（ADR 0104）。同一份插件目录兼作 npm 包：`package.json`
#: 声明 `dsh.bundle.patch`，由 `dsh plugin --profile <名> add <规格>` 经 pnpm 装进 profile。
#: 规格是 pnpm 的 git 子目录写法，与两个市场指向同一条发行分支、同一个目录。
#: 看护：`tests/test_dsh_bundle.py`
DSH_BUNDLE_NAME = "tavotto-dsh"
DSH_PLUGIN_SPEC = (
    f"git+{CODEX_PLUGIN_SOURCE_URL}#{CODEX_PLUGIN_STABLE_BRANCH}&path:/{CODEX_PLUGIN_SUBDIR}"
)
#: README 里示范的 profile（`dsh web` 用的那个）；换 profile 只换这个名字
DSH_DEFAULT_PROFILE = "web"

# 桌面壳的 bundle 标识，与 src-tauri/tauri.conf.json 的 identifier 严格同源。
# 桌面日志目录（tauri 的 app_log_dir）按它推导：macOS 是
# ~/Library/Logs/<id>/，Windows 是 %LOCALAPPDATA%\<id>\logs\。
DESKTOP_BUNDLE_ID_STABLE = "com.tavotto.tavotto"
# 测试版：与 src-tauri/tauri.beta.conf.json 的 identifier 严格同源（build.rs 也按行读它判断壳的通道）。
DESKTOP_BUNDLE_ID_BETA = "com.tavotto.tavotto.beta"


def desktop_bundle_id(channel: str | None = None) -> str:
    return (
        DESKTOP_BUNDLE_ID_BETA if (channel or CHANNEL) == CHANNEL_BETA else DESKTOP_BUNDLE_ID_STABLE
    )
