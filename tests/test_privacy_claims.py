"""隐私说明与实际联网要对得上（1.0 发布前清单 B6）：代码里 Tavotto **自己主动**连的每个主机，`docs/privacy.md` 都要点名。

判据的主语：**主机**（出站目的地），不是功能点——一个功能被写进文案却没有主机，用户和审计者仍然没法核对「它到底连了谁」。

三条用例，各管一件事：

1. `test_outbound_registry_matches_code`：显式清单 `OUTBOUND` 里每一项，主机字面量真在登记的源文件里。清单是「人写的事实」，
   这条防它漂（代码换了主机、清单没跟）。
2. `test_every_host_in_code_is_classified`：扫 `src/tavotto`、`src-tauri/src`、`codex-plugin`（非测试）里出现的全部主机——
   `https://主机`、自家域名裸写、资源 JSON 里的下载地址——每个都必须在 `OUTBOUND`（Tavotto 自己连）或 `NOT_OUTBOUND`（只是链接 /
   XML 命名空间 / 用户自己填的服务商 / 注释举例）里。新增主机不归类，这里当场红。
3. `test_host_is_named_in_privacy_policy[主机]`：清单里每个主机都要出现在 `docs/privacy.md`。**目前有一批缺**，用
   `xfail(strict=True)` 标在 `UNDOCUMENTED`；隐私文案经维护者批准合入之后，对应项会变成 XPASS（strict 下算失败），
   那时把它从 `UNDOCUMENTED` 删掉即可——表只会变短，不会悄悄变长。

「出现在文案里」按主机边界匹配（`tavotto.cn` 不会被 `review.tavotto.cn` 满足）。这条判据**只管主机名有没有被点名**，不判描述写得对不对
（时机、内容、能否关闭）——那部分是人读的，见 B6 调查报告。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
PRIVACY = ROOT / "docs" / "privacy.md"
SCAN_ROOTS = ("src/tavotto", "src-tauri/src", "codex-plugin")
SCAN_SUFFIXES = (".py", ".rs", ".json")

pytestmark = pytest.mark.skipif(
    not (PRIVACY.is_file() and (ROOT / "src-tauri" / "src").is_dir()),
    reason="没有 docs/ 或 src-tauri/（wheel/sdist 里不含这些）",
)

#: 主机 → (登记的源文件, 该文件里必须原样出现的字面量, 一句话说明)。**Tavotto 自己主动连的**，不含用户脚本做的事。
#: 用户自己填 / 自己选的 AI 服务商地址不在这里（见 `NOT_OUTBOUND`）。
OUTBOUND: dict[str, tuple[str, str, str]] = {
    "telemetry.tavotto.com": (
        "src/tavotto/engine/telemetry.py",
        "https://telemetry.tavotto.com",
        "匿名用量统计（默认关，同意后）",
    ),
    "license.tavotto.cn": (
        "src/tavotto/engine/license.py",
        "license.tavotto.cn",
        "Pro 激活 / 每日刷新 / 账户与用量 / 结账",
    ),
    "ai.tavotto.cn": (
        "src/tavotto/engine/hosted_ai.py",
        "ai.tavotto.cn",
        "Tavotto Agent 内置 AI 网关",
    ),
    "tavotto.cn": (
        "src/tavotto/engine/diagsend.py",
        '"https://tavotto.cn"',
        "诊断包 / 联系作者 / 期刊目录 / 壳启动诊断",
    ),
    "api.tavotto.com": (
        "src/tavotto/engine/contactsend.py",
        "api.tavotto.com",
        "联系作者（海外转发）",
    ),
    "www.tavotto.com": (
        "src/tavotto/engine/journalremote.py",
        "https://www.tavotto.com/v1/journal-catalog/",
        "期刊目录（海外转发）",
    ),
    "review.tavotto.cn": (
        "src/tavotto/engine/reviewshare.py",
        "review.tavotto.cn",
        "外部审阅链接（中文界面）",
    ),
    "review.tavotto.com": (
        "src/tavotto/engine/reviewshare.py",
        "review.tavotto.com",
        "外部审阅链接（其他界面语言）",
    ),
    "dl.tavotto.cn": (
        "src-tauri/src/app_update.rs",
        "https://dl.tavotto.cn/updater/latest.json",
        "更新镜像 / Pro 组件下载 / 插件版本索引",
    ),
    "up.tavotto.cn": (
        "src-tauri/src/app_update.rs",
        "https://up.tavotto.cn/updater/latest.json",
        "大陆后台下载边缘节点",
    ),
    "github.com": (
        "src/tavotto/engine/brand.py",
        "https://github.com/",
        "更新清单 / 安装包 / Codex 插件包 / 私有 Python 归档",
    ),
    "api.github.com": (
        "src/tavotto/engine/brand.py",
        "https://api.github.com/",
        "浏览器 / pip 版检查更新；AI 修复查 issue",
    ),
    "pypi.org": (
        "src/tavotto/engine/deprepair.py",
        "https://pypi.org/simple",
        "包索引（装包 / 查找）；AI 修复查资料",
    ),
    "pypi.tuna.tsinghua.edu.cn": (
        "src/tavotto/engine/deprepair.py",
        "https://pypi.tuna.tsinghua.edu.cn/simple",
        "PyPI 国内镜像（装包失败 / 卡住时回退）",
    ),
    "registry.npmjs.org": (
        "src/tavotto/engine/managedcli.py",
        "https://registry.npmjs.org/@openai/codex/",
        "一键安装 Codex 命令行工具",
    ),
    "registry.npmmirror.com": (
        "src/tavotto/engine/managedcli.py",
        "https://registry.npmmirror.com/",
        "npm 国内镜像：Codex / Claude 命令行工具；私有 Python 备用",
    ),
    "downloads.claude.ai": (
        "src/tavotto/engine/managedcli.py",
        "https://downloads.claude.ai/",
        "一键安装 Claude Code 命令行工具",
    ),
    "cloud.r-project.org": (
        "src/tavotto/engine/nativeggplot_setup.py",
        "https://cloud.r-project.org",
        "R 包（CRAN）海外",
    ),
    "mirrors.tuna.tsinghua.edu.cn": (
        "src/tavotto/engine/nativeggplot_setup.py",
        "https://mirrors.tuna.tsinghua.edu.cn/CRAN/",
        "R 包（CRAN）大陆",
    ),
    "auth.openai.com": (
        "src/tavotto/engine/siwc_login.py",
        "https://auth.openai.com/",
        "「用 ChatGPT 登录」授权 / 令牌 / 撤销",
    ),
    "api.openai.com": (
        "src/tavotto/engine/agent_runner/siwc_wire.py",
        "https://api.openai.com/v1",
        "ChatGPT 登录后的模型请求",
    ),
    "docs.python.org": (
        "src/tavotto/engine/fixreference.py",
        '"docs.python.org"',
        "AI 修复查资料（经同意）",
    ),
    "conda-forge.org": (
        "src/tavotto/engine/fixreference.py",
        '"conda-forge.org"',
        "AI 修复查资料（经同意）",
    ),
    "aka.ms": (
        "src/tavotto/resources/system_components.json",
        "https://aka.ms/vs/17/release/vc_redist.x64.exe",
        "Windows VC++ 运行库安装包（经同意）",
    ),
    "download.visualstudio.microsoft.com": (
        "src/tavotto/resources/system_components.json",
        "download.visualstudio.microsoft.com",
        "同上的重定向落点",
    ),
    "myqcloud.com": (
        "src/tavotto/engine/diagsend.py",
        r"\.myqcloud\.com$",
        "诊断包 / 联系作者附件上传到腾讯云 COS（服务端给的预签名地址）",
    ),
}

#: 代码里出现、但**不是 Tavotto 自己主动连**的主机，及原因。新增主机必须归到这里或 `OUTBOUND`。
NOT_OUTBOUND: dict[str, str] = {
    # XML / RDF 命名空间
    "www.w3.org": "XML 命名空间",
    "purl.org": "XML 命名空间",
    "creativecommons.org": "SVG 元数据命名空间",
    # 用户在「连接 AI」里自己选 / 自己填的服务商（隐私文案按「服务商的 API 地址」整体描述）
    "account.minimax.io": "用户选的 MiniMax 账号登录",
    "account.minimaxi.com": "用户选的 MiniMax 账号登录",
    "api.minimax.io": "用户选的服务商预设",
    "api.minimaxi.com": "用户选的服务商预设",
    "api.anthropic.com": "用户选的服务商预设（计价表键）",
    "open.bigmodel.cn": "用户选的服务商预设（计价表键）",
    "tavotto.com": "裸域只出现在注释 / 邮箱里；真实出站是 www.tavotto.com / api.tavotto.com / telemetry.tavotto.com",
    # 只是展示 / 注释 / 文档里的链接，不发请求
    "docs.bigmodel.cn": "计价页链接",
    "platform.claude.com": "计价 / 型号文档链接",
    "platform.minimax.cn": "计价页链接",
    "platform.minimax.io": "计价页链接",
    "developers.openai.com": "文档链接（注释 / 计价）",
    "developers.google.com": "注释里的规范链接",
    "opencode.ai": "注释里的文档链接",
    "visualstudio.microsoft.com": "系统组件卡里给用户看的官方链接（不下载）",
    "cran.r-project.org": "系统组件卡里给用户看的官方链接（不下载）",
    # SSRF 防护用的云厂商文档链接（注释）
    "docs.aws.amazon.com": "netpolicy 注释里的文档链接",
    "docs.cloud.google.com": "netpolicy 注释里的文档链接",
    "docs.digitalocean.com": "netpolicy 注释里的文档链接",
    "docs.oracle.com": "netpolicy 注释里的文档链接",
    "learn.microsoft.com": "netpolicy 注释里的文档链接",
    "techdocs.akamai.com": "netpolicy 注释里的文档链接",
    "www.alibabacloud.com": "netpolicy 注释里的文档链接",
}

#: 目前 `docs/privacy.md` 里**没有**点名的主机（B6 调查 2026-12-12）。隐私文案获准合入后逐项删除；
#: 删晚了 strict xfail 会因 XPASS 红灯提醒。
UNDOCUMENTED: dict[str, str] = {
    "license.tavotto.cn": "激活 / 每日刷新（含过期后）/ Pro 页账户与用量查询 / 结账：没有任何一处点名这个主机，也没有对应小节",
    "api.github.com": "浏览器 / pip 版检查更新与 AI 修复查 issue 走它，文案只写「GitHub Releases」",
    "pypi.org": "文案只写「PyPI」，没写主机（装包、包查找、AI 修复查资料都走它）",
    "pypi.tuna.tsinghua.edu.cn": "文案写「the supported PyPI mirror」，没点名清华镜像主机",
    "registry.npmjs.org": "一键安装 Codex 命令行工具的下载：整份隐私文案没有这一项",
    "registry.npmmirror.com": "一键安装 Codex / Claude 命令行工具、私有 Python 备用下载：整份隐私文案没有这一项",
    "downloads.claude.ai": "一键安装 Claude Code 命令行工具的下载：整份隐私文案没有这一项",
    "mirrors.tuna.tsinghua.edu.cn": "文案写「the Tsinghua University mirror」，没写主机",
    "auth.openai.com": "「用 ChatGPT 登录」的授权与令牌交换，文案只写 api.openai.com",
    "conda-forge.org": "AI 修复查资料，文案只写「conda-forge」",
    "aka.ms": "VC++ 运行库下载的入口与重定向，文案只写「Microsoft's official installer」",
    "download.visualstudio.microsoft.com": "同上",
    "myqcloud.com": "诊断包 / 联系作者附件的上传落点，文案只写「Tencent Cloud COS (Shanghai)」",
}

_HOST_CHARS = r"[A-Za-z0-9][A-Za-z0-9.-]*\.[A-Za-z]{2,}"
_URL_HOST = re.compile(rf"https?://({_HOST_CHARS})")
#: 自家域名裸写（`"license.tavotto.cn"` 这类不带 https:// 的常量）
_OWN_BARE = re.compile(r"(?<![\w.-])((?:[a-z0-9-]+\.)*tavotto\.(?:cn|com))(?![\w-])", re.IGNORECASE)
#: 测试夹具 / 回环 / 保留域名：永远不是真实出站
_FIXTURE_HOST = re.compile(
    r"(^|\.)(example\.(com|org|test|invalid)|[a-z0-9-]*\.?invalid|evil\.[a-z.]+|tauri\.localhost|localhost)$"
    r"|\.evil\.com$|^evil\.com$|^evil\.example$|^example\.com$"
)


def _is_fixture(host: str) -> bool:
    return bool(_FIXTURE_HOST.search(host)) or host.endswith(".evil.com") or ".evil." in host


def _scan_files():
    for rel in SCAN_ROOTS:
        base = ROOT / rel
        if not base.is_dir():
            continue
        for path in base.rglob("*"):
            if path.suffix not in SCAN_SUFFIXES or not path.is_file():
                continue
            parts = path.relative_to(ROOT).parts
            # JSON 只看随包的下载 / 来源锁（resources/）；profiles/ 里是期刊与配色的出处链接，ai_catalog.json 是用户自选服务商预设
            if path.suffix == ".json" and parts[:3] != ("src", "tavotto", "resources"):
                continue
            if "tests" in parts or "node_modules" in parts or "target" in parts:
                continue
            if path.name.endswith("_tests.rs"):
                continue
            yield path


def _hosts_in_code() -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for path in _scan_files():
        text = path.read_text(encoding="utf-8", errors="ignore")
        rel = str(path.relative_to(ROOT))
        for m in _URL_HOST.finditer(text):
            found.setdefault(m.group(1).lower(), set()).add(rel)
        for m in _OWN_BARE.finditer(text):
            found.setdefault(m.group(1).lower(), set()).add(rel)
    return found


def _named_in_privacy(host: str, text: str) -> bool:
    pat = rf"(?<![\w.-]){re.escape(host)}(?![\w-]|\.\w)"
    return re.search(pat, text, re.IGNORECASE) is not None


@pytest.mark.parametrize("host", sorted(OUTBOUND))
def test_outbound_registry_matches_code(host: str) -> None:
    rel, needle, _why = OUTBOUND[host]
    path = ROOT / rel
    assert path.is_file(), f"{host}: 登记的源文件不存在 {rel}"
    assert needle in path.read_text(encoding="utf-8"), (
        f"{host}: {rel} 里找不到登记的字面量 {needle!r}——代码换了主机的话，同步改这张表和 docs/privacy.md"
    )


def test_every_host_in_code_is_classified() -> None:
    known = set(OUTBOUND) | set(NOT_OUTBOUND)
    unknown = {
        h: sorted(files)
        for h, files in _hosts_in_code().items()
        if h not in known and not _is_fixture(h)
    }
    assert not unknown, (
        "代码里出现了没归类的主机。Tavotto 自己主动连的 → 加进 OUTBOUND 并写进 docs/privacy.md；"
        "只是链接 / 命名空间 / 用户自选服务商 → 加进 NOT_OUTBOUND 并写原因：\n"
        + "\n".join(f"  {h}  <- {', '.join(f[:3])}" for h, f in sorted(unknown.items()))
    )


def test_classification_tables_do_not_overlap_or_rot() -> None:
    assert not set(OUTBOUND) & set(NOT_OUTBOUND)
    assert set(UNDOCUMENTED) <= set(OUTBOUND), "UNDOCUMENTED 里有不在 OUTBOUND 的主机"
    in_code = set(_hosts_in_code())
    stale = {h for h in NOT_OUTBOUND if h not in in_code}
    assert not stale, f"NOT_OUTBOUND 里这些主机代码里已经没有了，删掉：{sorted(stale)}"


def _param(host: str):
    marks = []
    if host in UNDOCUMENTED:
        marks.append(
            pytest.mark.xfail(
                strict=True, reason=f"B6：docs/privacy.md 未点名 {host}：{UNDOCUMENTED[host]}"
            )
        )
    return pytest.param(host, marks=marks, id=host)


@pytest.mark.parametrize("host", [_param(h) for h in sorted(OUTBOUND)])
def test_host_is_named_in_privacy_policy(host: str) -> None:
    text = PRIVACY.read_text(encoding="utf-8")
    assert _named_in_privacy(host, text), (
        f"docs/privacy.md 没有点名 {host}（{OUTBOUND[host][2]}）。出站目的地要让用户核对得到"
    )
