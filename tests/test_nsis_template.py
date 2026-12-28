"""Windows NSIS 安装界面的打包卫生。

`src-tauri/windows/installer.nsi` 是按钉住的 @tauri-apps/cli 版本 vendored 的
上游模板 + 品牌补丁：模板与打包器必须同源。这里看护三类事——

1. **首次 GUI 安装是三页**：选安装位置（MUI_PAGE_DIRECTORY）→ 真实安装
   进度（MUI_PAGE_INSTFILES）→ 完成页（MUI_PAGE_FINISH）。目录页只在「首次、
   交互式」安装时出现——覆盖安装 / /UPDATE / /P 仍然只有后两页。
   欢迎页/开始菜单页/许可证页一律不可见。
2. **精简没有顺手删掉安装能力**：currentUser 安装、默认安装路径与升级时
   恢复历史路径、WebView2、快捷方式、卸载注册表、命令行开关、降级保护、
   WiX 迁移——每一条都还在。
3. 四处 CLI 版本同源、配置引用的品牌资产真实存在且是 NSIS 吃得下的形态。
4. **装完真的登记了 CLI 入口**。只写卸载注册表不等于外部程序（Codex 插件）
   能发现 Tavotto——它不读卸载信息，也不该只靠注册表（企业策略能锁掉它）。

**这些是源码级看护，不是「装出来是这样」的证据**：安装器真实页面序列、
UAC、中文路径这些只有 Windows 上跑真产物才算数，走
`.github/workflows/nightly.yml` 的「装一遍再冒烟」那条链路。
"""

import json
import os
import re
import shlex
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "src-tauri" / "windows" / "installer.nsi"
CONF = ROOT / "src-tauri" / "tauri.conf.json"

TEXT = TEMPLATE.read_text(encoding="utf-8")
LINES = TEXT.splitlines()
CONFIG = json.loads(CONF.read_text(encoding="utf-8"))
NSIS_CONF = CONFIG["bundle"]["windows"]["nsis"]
# 整行注释剥掉后的代码。断言「某个 define 不存在」必须打在这上面——
# 补丁注释里正写着那些符号名，打在原文上会被自己的说明骗过去。
CODE = "\n".join(ln for ln in LINES if not ln.lstrip().startswith(";"))
# 同理，「某条 LangString 存在」也只认代码：注释掉的一行在原文里照样搜得到
FLAT = re.sub(r"[ \t]+", " ", CODE)

# 补丁新增的 LangString。安装器页面极少，这几条就是用户会读到的全部文案。
BRAND_STRINGS = (
    "preparingTavotto",
    "installingTavotto",
    "finishTitle",
    "finishText",
    "openTavotto",
    "registeringTavotto",
    "disconnectingEditors",
    "editorUsingTavotto",
    "installDirText",
    "installDirNotWritable",
)


def _pre_function_for(macro: str, lines: list[str] | None = None, hook: str = "PRE") -> str | None:
    """返回某个页面宏生效的 MUI_PAGE_CUSTOMFUNCTION_<hook>（PRE/SHOW/LEAVE）。

    MUI2 在每次插入页面后会 unset 这个 define，所以「生效的那一个」就是
    紧邻其上、上一次页面插入之后最后一条定义。
    """
    target = re.compile(rf"^\s*!insertmacro\s+{re.escape(macro)}\b")
    pre = re.compile(rf"^\s*!define\s+MUI_PAGE_CUSTOMFUNCTION_{hook}\s+(\S+)")
    any_page = re.compile(r"^\s*!insertmacro\s+(MUI_PAGE_\w+|MULTIUSER_PAGE_\w+)\b")
    current = None
    for line in lines if lines is not None else LINES:
        if target.match(line):
            return current
        m = pre.match(line)
        if m:
            current = m.group(1)
            continue
        if any_page.match(line):
            current = None
    raise AssertionError(f"脚本里找不到 !insertmacro {macro}")


# ---------------------------------------------------------------- 页面结构


def test_no_welcome_page():
    """欢迎页连宏一起没了——不是藏起来，是不存在。"""
    assert "!insertmacro MUI_PAGE_WELCOME" not in CODE
    assert "MUI_WELCOMEPAGE_TITLE" not in CODE


def _function_body(name: str) -> str:
    return TEXT.split(f"Function {name}\n")[1].split("FunctionEnd")[0]


def test_directory_page_only_on_first_interactive_install():
    """目录页只在「首次、交互式」安装时出现（2026-09-23 推翻 730bfcee）。

    三个跳过条件缺一不可：
    - 已经装着一份：覆盖安装时换位置，老目录会留下一份没人管的副本；
    - /UPDATE：应用内更新全程不许有交互，否则更新会卡在这一屏；
    - /P：被动模式同理。
    """
    assert _pre_function_for("MUI_PAGE_DIRECTORY") == "SkipDirectoryIfInstalled"
    body = _function_body("SkipDirectoryIfInstalled")
    for cond in ("$PassiveMode = 1", "$UpdateMode = 1", '$ExistingInstall != ""'):
        assert re.search(rf"\$\{{IfThen\}} {re.escape(cond)} \$\{{\|\}} Abort \$\{{\|\}}", body), (
            f"目录页缺少跳过条件 {cond}"
        )
    # 不能无条件 Abort——那就退回了「恒不可见」
    assert not re.search(r"^\s*Abort\s*$", body, re.M)


def test_existing_install_is_recorded_in_oninit_from_the_uninstall_key():
    """「现在装着没有」要在 .onInit 里、按卸载项判。

    - 在目录页 PRE 里再读就晚了：重装页可能已先卸掉旧版，注册表是空的；
    - MANUPRODUCTKEY 不行：普通卸载后它还留着（只有勾了删除数据才清），
      拿它判会让「卸载后重装」永远看不到目录页。
    """
    oninit = _function_body(".onInit")
    read = 'ReadRegStr $ExistingInstall SHCTX "${UNINSTKEY}" "UninstallString"'
    assert read in oninit
    # 在 SetContext 之后读，SHCTX 才指向正确的根
    assert oninit.index("!insertmacro SetContext") < oninit.index(read)
    # 只有这一处写它：别处再赋值会把「现在装着」悄悄改掉
    writes = re.findall(r"^\s*(?:ReadRegStr|StrCpy)\s+\$ExistingInstall\b", CODE, re.M)
    assert len(writes) == 1, writes


def test_directory_page_rejects_unwritable_folders_on_the_page():
    """currentUser + asInvoker：选到 Program Files 要在这一屏拦下，不是解压到一半失败。

    判据的主语必须是 $INSTDIR 本身：建出它、在它里面写探针。旧写法往上找
    「第一个存在的祖先」去试写——列不出内容的目录会被 IfFileExists 当成不存在，
    于是由更上层的可写目录作证，2026-09-24 真机上 Deny 写的目录被放行了。
    """
    assert _pre_function_for("MUI_PAGE_DIRECTORY", hook="LEAVE") == "DirectoryLeave"
    body = _function_body("DirectoryLeave")
    # 主语是 $INSTDIR：先建，建不出来就拒
    assert re.search(r'CreateDirectory "\$INSTDIR"\s*\n\s*IfErrors dir_not_writable', body)
    # 探针直接落在 $INSTDIR 里（名字不固定的那条看护在下一条用例）
    assert re.search(r'GetTempFileName \$R\d "\$INSTDIR"\s*\n\s*IfErrors dir_not_writable', body)
    # 不许再按「存在的祖先」替它作证
    assert "${GetParent}" not in body
    assert "IfFileExists" not in body
    # 被拒时只收拾本函数刚建的那一层：非递归，且有「原本不存在」的前提
    assert "RMDir /r" not in body
    assert re.search(r"\$\{IfThen\} \$R6 = 1 \$\{\|\} RMDir \"\$INSTDIR\" \$\{\|\}", body)
    assert re.search(r"kernel32::GetFileAttributesW\(w \"\$INSTDIR\"\) i \.R5", body)
    assert body.index("GetFileAttributesW") < body.index("CreateDirectory")
    # LEAVE 里 Abort = 留在本页重选
    assert 'MessageBox MB_OK|MB_ICONEXCLAMATION "$(installDirNotWritable)"' in body
    assert re.search(r"MessageBox[^\n]*\n\s*Abort", body)


def _instructions(body: str) -> list[list[str]]:
    """函数体里的**指令**（整行注释剥掉），按 NSIS 的引号规则切成词。

    判据打在指令词上而不是原文子串：解释这条规则的注释里正写着旧的探针名。
    """
    out = []
    for ln in body.splitlines():
        s = ln.strip()
        if not s or s.startswith((";", "#")):
            continue
        out.append(shlex.split(s, posix=True))
    return out


# 会给第一个操作数（一个变量）赋值的指令。${IfThen} … ${|} StrCpy $x … 这种
# 嵌在行中间的也算，所以按「任意位置的词」找，不只看行首。
_VAR_WRITERS = {"StrCpy", "Pop", "GetTempFileName", "FileOpen", "ReadRegStr", "ReadEnvStr", "IntOp"}
# 会在磁盘上建出文件的指令
_FILE_CREATORS = {"FileOpen", "GetTempFileName", "CopyFiles", "File", "Rename"}


def test_directory_page_write_probe_never_touches_a_file_it_did_not_create():
    """写权限探针不许用固定文件名（#533）。

    主语：DirectoryLeave 在用户选的目录里**建**了哪个文件、**删**了哪个文件。
    旧写法 `FileOpen $R7 "$INSTDIR\\.tavotto-write-probe" w` + `Delete` 同一个
    固定名——目录里恰好有同名文件时，先被截断、再被删掉。

    正面判据：本函数里唯一建文件的指令是 `GetTempFileName $x "$INSTDIR"`（由
    系统挑一个不撞名的名字并以 CREATE_NEW 建出来），每一条 Delete 的目标都恰好
    是 $x 本身，且两者之间 $x 没被改写。前提：GetTempFileName 失败时置错误标志、
    紧跟的 IfErrors 跳走，于是 Delete 只会在它成功后执行（上一条用例钉住那条跳转）。
    """
    instrs = _instructions(_function_body("DirectoryLeave"))
    creators = [(i, t) for i, t in enumerate(instrs) if t[0] in _FILE_CREATORS]
    assert len(creators) == 1, f"DirectoryLeave 里建文件的指令应当只有一条: {creators}"
    at, creator = creators[0]
    assert creator[0] == "GetTempFileName" and creator[2:] == ["$INSTDIR"], creator
    var = creator[1]
    assert re.fullmatch(r"\$R?\d", var), var

    # GetTempFileName 要求目录已存在：必须排在 CreateDirectory 之后
    mkdir = [i for i, t in enumerate(instrs) if t[0] == "CreateDirectory"]
    assert mkdir and mkdir[0] < at

    deletes = [t for t in instrs if "Delete" in t]
    assert deletes, "探针用完要删"
    for t in deletes:
        assert t == ["Delete", var], f"Delete 只许删 GetTempFileName 刚建的那个文件: {t}"

    writes = [
        (i, t)
        for i, t in enumerate(instrs)
        if any(w in _VAR_WRITERS and nxt == var for w, nxt in zip(t, t[1:]))
    ]
    assert writes == [(at, creator)], f"{var} 在探针建出之后被改写过: {writes}"


def test_directory_page_button_says_install():
    """静态页序下这一屏会写「下一步」，点了却直接开始装——SHOW 里改成「安装」。"""
    assert _pre_function_for("MUI_PAGE_DIRECTORY", hook="SHOW") == "DirectoryShow"
    body = _function_body("DirectoryShow")
    assert "GetDlgItem $0 $HWNDPARENT 1" in body
    assert "STR:$(^InstallBtn)" in body
    assert '!define MUI_DIRECTORYPAGE_TEXT_TOP "$(installDirText)"' in TEXT


def test_start_menu_page_is_never_visible():
    """开始菜单文件夹选择页同理，且不再由 startMenuFolder 配置顺带决定。"""
    assert _pre_function_for("MUI_PAGE_STARTMENU") == "Skip"
    # 上游的 `!else` 分支（只在没配 startMenuFolder 时才 Skip）必须已经拆掉，
    # 否则加一行配置就能把选择页无声地放回来
    block = TEXT.split("; 6. Start menu shortcut page")[1].split("; 7.")[0]
    assert "SkipIfPassive" not in block


def test_skip_really_aborts():
    """`Skip` 必须是无条件 Abort——开始菜单页不可见全靠它。"""
    body = TEXT.split("Function Skip\n")[1].split("FunctionEnd")[0]
    assert body.strip() == "Abort"


def test_license_page_not_introduced():
    """当前不配许可证；许可证页只在 ${LICENSE} 非空时才插入，且配置里没有。"""
    assert '!if "${LICENSE}" != ""' in TEXT
    assert not NSIS_CONF.get("license")
    assert not CONFIG["bundle"].get("licenseFile")


def test_progress_and_finish_pages_survive():
    """真实进度页与完成页一个都不能少（覆盖安装时它们就是全部页面）。"""
    assert "!insertmacro MUI_PAGE_INSTFILES" in TEXT
    assert "!insertmacro MUI_PAGE_FINISH" in TEXT
    # 进度条必须仍由 NSIS 的真实安装过程驱动：没有自定义页顶替它
    assert "Page custom" not in CODE.replace("Page custom PageReinstall", "")


def test_no_log_list_and_no_manual_step_before_finish():
    """日志列表恒不可见；装完自动进完成页。"""
    assert "ShowInstDetails nevershow" in TEXT
    assert "ShowUninstDetails nevershow" in TEXT
    # MUI 只要看到这个 define 就不会 SetAutoClose，装完会停在日志页等用户再点一次
    assert "MUI_FINISHPAGE_NOAUTOCLOSE" not in CODE
    # DetailPrint 是排障现场，一条都不许删（nevershow 已经让用户看不到了）
    assert TEXT.count("DetailPrint") >= 10


def test_finish_page_has_no_fake_readme_option():
    """完成页不再借 showreadme 复选框当「创建桌面快捷方式」。"""
    assert "MUI_FINISHPAGE_SHOWREADME" not in CODE


def test_finish_page_runs_via_run_as_user():
    """「打开 Tavotto」走 MUI 官方 RUN 控件 + RunAsUser。"""
    assert "!define MUI_FINISHPAGE_RUN\n" in TEXT
    assert "!define MUI_FINISHPAGE_RUN_FUNCTION RunMainBinary" in TEXT
    body = TEXT.split("Function RunMainBinary\n")[1].split("FunctionEnd")[0]
    # 普通 Exec 会把安装器的令牌继承给应用
    assert "nsis_tauri_utils::RunAsUser" in body
    assert not re.search(r"^\s*Exec(Wait|Shell)?\s", body, re.M)


def test_update_installed_on_quit_does_not_relaunch_the_app():
    """应用内更新「退出时安装」（ADR 0121 §八）：插件在 passive 下总带 /R，壳退出前设 NO_RELAUNCH_ENV，
    `.onInstSuccess` 见到它就不再 RunAsUser——否则用户刚退出，装完应用又自己弹出来。
    主语：模板里 /R 分支下的重启调用必须被同名环境变量挡住；变量名与壳里的常量逐字相同（同源）。"""
    rust = (ROOT / "src-tauri" / "src" / "app_update.rs").read_text(encoding="utf-8")
    m = re.search(r'pub const NO_RELAUNCH_ENV: &str = "([A-Z_]+)";', rust)
    assert m, "app_update.rs 里要有 NO_RELAUNCH_ENV"
    name = m.group(1)
    body = CODE.split("Function .onInstSuccess\n")[1].split("FunctionEnd")[0]
    read = body.index(f"ReadEnvStr $R1 {name}")
    guard = body.index('${If} $R1 != "1"', read)
    run = body.index("nsis_tauri_utils::RunAsUser", guard)
    assert body.index("${EndIf}", guard) > run, "RunAsUser 必须在环境变量的判断里面"
    assert "install_ready_on_exit" in rust and "set_var(NO_RELAUNCH_ENV" in rust


def test_user_facing_text_is_localized_for_every_language():
    """每个配置里的语言都必须给全所有品牌文案。

    NSIS 对缺失的 LangString 只给一条警告然后填空字符串——安装器照样打得
    出来，只是完成页没字。加语言时这条测试先红。
    """
    langs = NSIS_CONF["languages"]
    assert langs, "nsis.languages 不能为空"
    for key in BRAND_STRINGS:
        assert f"$({key})" in TEXT, f"{key} 定义了却没人用"
        for lang in langs:
            # 模板里为了对齐用了多个空格，比对前先把空白压平
            needle = 'LangString %s ${LANG_%s} "' % (key, lang.upper())
            assert needle in FLAT, f"{lang} 缺少 LangString {key}"


def test_progress_page_header_is_ours_start_to_finish():
    """进度页的页眉从开始到装完都是品牌文案，中间不闪 MUI 默认那两句。

    「Installation Complete / Setup was completed successfully.」是 MUI 在
    instfiles 的 LEAVE 里塞的，就闪在自动跳完成页之前——nightly 的 GUI 探针
    在真安装器上抓到过它。
    """
    assert '!define MUI_PAGE_HEADER_TEXT "$(installingTavotto)"' in TEXT
    assert '!define MUI_PAGE_HEADER_SUBTEXT ""' in TEXT
    assert '!define MUI_INSTFILESPAGE_FINISHHEADER_TEXT "$(finishTitle)"' in TEXT
    assert '!define MUI_INSTFILESPAGE_FINISHHEADER_SUBTEXT ""' in TEXT
    # 中止时的页眉不动：那是异常流程，「安装未完成」正是该说的话
    assert "MUI_INSTFILESPAGE_ABORTHEADER" not in CODE


def test_status_text_is_honest():
    """进度页的状态行说的是真在做的事，不是假百分比。"""
    assert 'DetailPrint "$(preparingTavotto)"' in TEXT
    assert 'DetailPrint "$(installingTavotto)"' in TEXT
    assert 'DetailPrint "$(installingWebview2)"' in TEXT  # 上游字符串，已本地化
    # 展开文件时的 `Extract: xxx.dll` 只进日志，不刷状态行；复制完还原
    assert "SetDetailsPrint listonly" in TEXT
    assert "SetDetailsPrint both" in TEXT
    for fake in ("78%", "Progress:", 'IntFmt $0 "%d%%"'):
        assert fake not in TEXT


# ------------------------------------------------------------ 安装能力保留


def test_current_user_install_without_admin():
    assert NSIS_CONF["installMode"] == "currentUser"
    block = TEXT.split('!if "${INSTALLMODE}" == "currentUser"')[1].split("!endif")[0]
    assert "RequestExecutionLevel user" in block


def test_install_dir_is_localappdata_and_upgrades_keep_old_path():
    """新装的默认值是 %LOCALAPPDATA%\\Tavotto；已有安装沿用注册表里的老路径。"""
    assert 'InstallDir "${PLACEHOLDER_INSTALL_DIR}"' in TEXT
    assert '${If} $INSTDIR == "${PLACEHOLDER_INSTALL_DIR}"' in TEXT
    assert 'StrCpy $INSTDIR "$LOCALAPPDATA\\${PRODUCTNAME}"' in TEXT
    assert "Call RestorePreviousInstallLocation" in TEXT
    body = TEXT.split("Function RestorePreviousInstallLocation\n")[1].split("FunctionEnd")[0]
    assert 'ReadRegStr $4 SHCTX "${MANUPRODUCTKEY}" ""' in body


def test_shortcut_helpers_and_policy():
    """快捷方式：不给选择页，但入口策略一个没变。"""
    assert "Function CreateOrUpdateStartMenuShortcut" in TEXT
    assert "Function CreateOrUpdateDesktopShortcut" in TEXT
    assert "Call CreateOrUpdateStartMenuShortcut" in TEXT
    # 行为变化：GUI 安装的桌面快捷方式从「完成页复选框（默认勾上）」
    # 改成 Section Install 里无条件创建，与静默/被动安装同一条路径
    section = TEXT.split("Section Install\n")[1].split("SectionEnd")[0]
    assert re.search(r"^\s*Call CreateOrUpdateDesktopShortcut\s*$", section, re.M)
    assert not re.search(
        r"\$\{If\} \$PassiveMode = 1\s*\n\s*\$\{OrIf\} \$\{Silent\}\s*\n"
        r"\s*Call CreateOrUpdateDesktopShortcut",
        section,
    )
    # /NS 与 /UPDATE 的豁免仍在函数内部
    for fn in ("CreateOrUpdateStartMenuShortcut", "CreateOrUpdateDesktopShortcut"):
        body = TEXT.split(f"Function {fn}\n")[1].split("FunctionEnd")[0]
        assert "$UpdateMode = 1" in body and "$NoShortcutMode = 1" in body
    # 卸载时清掉开始菜单与桌面快捷方式（含旧版落点）
    uninst = TEXT.split("Section Uninstall\n")[1].split("SectionEnd")[0]
    assert "$SMPROGRAMS\\$AppStartMenuFolder\\${PRODUCTNAME}.lnk" in uninst
    assert "$SMPROGRAMS\\${PRODUCTNAME}.lnk" in uninst
    assert "$DESKTOP\\${PRODUCTNAME}.lnk" in uninst


def test_command_line_switches_survive():
    for flag in ("/P", "/NS", "/UPDATE", "/R", "/ARGS"):
        assert f'$CMDLINE "{flag}"' in TEXT, f"命令行开关 {flag} 没了"


def test_exception_flows_still_have_their_pages():
    """异常流程该弹的还得弹——精简的是首次安装，不是安全判断。"""
    assert "Page custom PageReinstall PageLeaveReinstall" in TEXT
    assert "$(alreadyInstalledLong)" in TEXT  # 同版本
    assert "$(newerVersionInstalled)" in TEXT  # 降级
    assert '!if "${ALLOWDOWNGRADES}" == "false"' in TEXT
    assert "StrCpy $WixMode 1" in TEXT  # 旧 WiX 安装迁移
    assert "!insertmacro CheckIfAppIsRunning" in TEXT  # 应用仍在运行
    assert 'Abort "$(webview2AbortError)"' in TEXT  # WebView2 装不上
    assert "!insertmacro MUI_UNPAGE_CONFIRM" in TEXT  # 卸载确认
    assert "!insertmacro MUI_UNPAGE_INSTFILES" in TEXT


def test_no_magplot_migration_in_the_installer():
    """安装器**不许**识别 Magplot 0.7 的旧身份（PR #101 review 裁决）。

    曾试过在 Section Install 前静默卸载 `Uninstall\\Magplot`（让 0.7.0 的
    应用内更新一步换成 Tavotto），被 review 按 AGENTS.md 的「干净断裂」
    否掉：那段的语境正是**不认上一代的名字**，唯二例外都是「用户磁盘上
    我们改不到的东西」的读取端回退，安装器新添一处对旧身份的识别不在
    其列。0.7.0 的既定路径是发版说明写明「先卸载旧版」（issue #99），
    `docs/migration-magplot.md` 桌面一节照此描述。
    """
    assert "MigrateMagplot" not in CODE
    assert "Uninstall\\Magplot" not in CODE


def test_payload_and_registration_survive():
    section = TEXT.split("Section Install\n")[1].split("SectionEnd")[0]
    assert "{{#each binaries}}" in section  # sidecar / workerd / 内置 runtime
    assert "{{#each resources}}" in section
    assert "{{#each file_associations" in section
    assert "{{#each deep_link_protocols" in section
    assert 'WriteUninstaller "$INSTDIR\\uninstall.exe"' in section
    for value in ("DisplayName", "DisplayVersion", "InstallLocation", "UninstallString"):
        assert f'"${{UNINSTKEY}}" "{value}"' in section
    assert "Section WebView2" in TEXT


# ---------------------------------------------------------- 版本与品牌资产


def _pinned_versions() -> dict[str, str]:
    pat = re.compile(r"@tauri-apps/cli@([\d.]+)")
    out = {}
    for label, path in [
        ("template", TEMPLATE),
        ("build_desktop", ROOT / "scripts" / "build_desktop.py"),
        ("workflow", ROOT / ".github" / "workflows" / "desktop-tauri.yml"),
        # nightly 的「装一遍再冒烟」也自己打一个 NSIS 安装器，
        # 版本漂了就等于拿另一个打包器去配这份 vendored 模板
        ("nightly", ROOT / ".github" / "workflows" / "nightly.yml"),
    ]:
        text = path.read_text(encoding="utf-8")
        m = pat.search(text) or re.search(r"tauri-cli-v([\d.]+)", text)
        assert m, f"{path} 里找不到钉住的 tauri CLI 版本"
        out[label] = m.group(1)
    return out


def test_template_exists_with_patch_markers():
    assert "TAVOTTO PATCH" in TEXT
    assert 'MUI_BGCOLOR "F2F2EF"' in TEXT
    assert 'MUI_TEXTCOLOR "1B1B18"' in TEXT
    # 前端的 selection blue #2F6FED 不是安装器主色，别混用
    assert "2F6FED" not in TEXT


def test_cli_version_pinned_and_in_sync():
    vers = _pinned_versions()
    assert len(set(vers.values())) == 1, f"CLI 版本不同源: {vers}"


def test_installer_bitmaps_match_the_generator():
    """提交在仓库里的安装器位图必须与生成脚本的当前输出一致。

    这两张 BMP 是受管构建物（与 canvas.html 同一条纪律）：改名 Magplot →
    Tavotto 时脚本改了、产物没重新生成，0.8.0 起发出去的每一个 Windows
    安装包侧栏都还写着 "Magplot"（2026-08-25 用户报告）。逐字节比对会被
    渲染器（PyMuPDF）版本的抗锯齿差异误伤，所以按**强差异像素占比**判：
    字标换字是大面积高强度差（实测 0.76%–3.1%），抗锯齿漂移是低强度差。
    红了的正确动作永远是重跑 `scripts/build_installer_assets.py` 并提交。
    """
    pytest.importorskip("pymupdf")
    import importlib.util
    import struct
    import sys

    spec = importlib.util.spec_from_file_location(
        "build_installer_assets", ROOT / "scripts" / "build_installer_assets.py"
    )
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("build_installer_assets", mod)
    spec.loader.exec_module(mod)

    import tempfile

    def decode(data: bytes) -> tuple[int, int, bytes]:
        off = struct.unpack_from("<I", data, 10)[0]
        w, h = struct.unpack_from("<ii", data, 18)
        stride = (w * 3 + 3) // 4 * 4
        rows = [data[off + y * stride : off + y * stride + w * 3] for y in range(abs(h))]
        return w, abs(h), b"".join(rows)

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        mod.ROOT = tmp_path
        mod.BRAND = tmp_path
        mod.header()
        mod.sidebar()
        for name in ("installer-header.bmp", "installer-sidebar.bmp"):
            committed = (ROOT / "assets" / "brand" / name).read_bytes()
            fresh = (tmp_path / name).read_bytes()
            cw, ch, cpx = decode(committed)
            fw, fh, fpx = decode(fresh)
            assert (cw, ch) == (fw, fh), f"{name} 尺寸变了：提交 {cw}x{ch} vs 生成 {fw}x{fh}"
            strong = sum(1 for a, b in zip(cpx, fpx) if abs(a - b) > 64)
            ratio = strong / len(cpx)
            assert ratio < 0.002, (
                f"{name} 与生成脚本的输出差 {ratio:.2%} 强差异像素——产物过期了，"
                "重跑 scripts/build_installer_assets.py 并提交"
            )


def test_nsis_config_paths_resolve():
    base = ROOT / "src-tauri"
    for key in ("template", "installerIcon", "headerImage", "sidebarImage"):
        p = (base / NSIS_CONF[key]).resolve()
        assert p.is_file(), f"nsis.{key} 指向不存在的文件: {p}"
    # BMP 必须是 bottom-up 的 24 位 BMP3（top-down DIB 在 NSIS 里有兼容风险）
    for key in ("headerImage", "sidebarImage"):
        data = (base / NSIS_CONF[key]).resolve().read_bytes()
        assert data[:2] == b"BM"
        height = int.from_bytes(data[22:26], "little", signed=True)
        assert height > 0, f"nsis.{key} 是 top-down DIB，应为 bottom-up"
        bits = int.from_bytes(data[28:30], "little")
        assert bits == 24, f"nsis.{key} 是 {bits} 位 BMP，NSIS 要 24 位"


# ------------------------------------------------ Tauri 渲染出来的中间脚本
#
# 上面全部打在**仓库模板**上，而真正喂给 makensis 的是 Tauri 把 {{...}}
# 占位符展开后的那份。两者之间隔着一个打包器：`installMode` /
# `startMenuFolder` / `license` / 语言表都是那时候才落定的——模板里写着
# 「没配许可证就不插许可证页」，配置真值只有在中间脚本里才看得见。
#
# 只有 Windows 构建之后才有这个文件。CI 用 TAVOTTO_NSIS_GENERATED 指名，
# 指了就**必须**存在：让它悄悄 skip 等于把门禁变成一条 notice。

GENERATED_ENV = "TAVOTTO_NSIS_GENERATED"


def _generated_script() -> Path | None:
    explicit = os.environ.get(GENERATED_ENV)
    if explicit:
        p = Path(explicit)
        assert p.is_file(), f"{GENERATED_ENV} 指向的中间脚本不存在: {p}"
        return p
    base = ROOT / "src-tauri" / "target" / "release" / "nsis"
    hits = sorted(base.rglob("installer.nsi")) if base.is_dir() else []
    return hits[0] if hits else None


def _assert_install_copy_guard(code: str):
    """The shell may appear before its resources. A pre-existing file is never deleted."""
    from support.rustsrc import rust_code

    rust = ROOT / "src-tauri/src/sidecar/installation.rs"
    source = rust_code(rust.read_text(encoding="utf-8"), keep_strings=True)
    (marker,) = re.findall(r'^const MARKER: &str = "([\w.-]+)";', source, re.M)
    section = code.split("Section Install\n", 1)[1].split("\nSectionEnd", 1)[0]
    ops = _instructions(
        "\n".join(
            line
            for line in section.splitlines()
            if line.strip().startswith(
                ("File ", "System::Call ", "Pop ", "Push ", "!insertmacro CheckIfAppIsRunning ")
            )
        )
    )
    # GENERIC_WRITE, no sharing, CREATE_NEW, delete-on-close, open reparse point,
    # temporary. The NSIS handle must cover both the shell and the whole payload.
    acquire = [
        "System::Call",
        f'kernel32::CreateFileW(w "$INSTDIR\\{marker}", i 0x40000000, i 0, p 0, '
        "i 1, i 0x04200100, p 0) p .s",
    ]
    release = ["System::Call", "kernel32::CloseHandle(p s)"]
    assert ops.count(acquire) == ops.count(release) == 1
    begin, end = ops.index(acquire), ops.index(release)
    files = [i for i, op in enumerate(ops) if op[0] == "File"]
    assert len(files) >= 2 and begin < min(files) < max(files) < end
    assert ops[begin + 1] == ["Pop", "$InstallGuard"]
    assert ops[end - 1] == ["Push", "$InstallGuard"]
    assert any(op[:2] == ["!insertmacro", "CheckIfAppIsRunning"] for op in ops[:begin])


def test_install_copy_guard_spans_the_shell_and_all_resources():
    _assert_install_copy_guard(CODE)


def test_generated_script_has_the_same_pages():
    gen = _generated_script()
    if gen is None:
        pytest.skip("没有 tauri 渲染出来的中间脚本（Windows 打包之后才有）")
    text = gen.read_text(encoding="utf-8")
    _assert_install_copy_guard(text)
    lines = text.splitlines()
    code = "\n".join(ln for ln in lines if not ln.lstrip().startswith(";"))

    # 占位符真的展开了（否则下面几条断言只是在重测模板）
    assert "{{" not in code, "中间脚本里还留着未展开的 handlebars 占位符"

    # 首次安装：目录页（有条件）→ 进度 → 完成
    assert "!insertmacro MUI_PAGE_INSTFILES" in code
    assert "!insertmacro MUI_PAGE_FINISH" in code
    assert "!insertmacro MUI_PAGE_WELCOME" not in code
    assert _pre_function_for("MUI_PAGE_DIRECTORY", lines) == "SkipDirectoryIfInstalled"
    assert _pre_function_for("MUI_PAGE_DIRECTORY", lines, hook="LEAVE") == "DirectoryLeave"
    assert _pre_function_for("MUI_PAGE_STARTMENU", lines) == "Skip"

    # 这三条决定了另外三页存不存在，且只有打包器说了算
    assert '!define INSTALLMODE "currentUser"' in code  # 没有安装模式页，不要管理员
    assert '!define LICENSE ""' in code  # 没有许可证页
    assert '!define STARTMENUFOLDER ""' in code  # 快捷方式直接落 $SMPROGRAMS

    # 完成页的形态
    assert "MUI_FINISHPAGE_SHOWREADME" not in code
    assert "MUI_FINISHPAGE_NOAUTOCLOSE" not in code
    assert "!define MUI_FINISHPAGE_RUN_FUNCTION RunMainBinary" in code

    # 语言表与品牌文案对得上（打包器决定插哪几种语言）
    langs = re.findall(r'!insertmacro MUI_LANGUAGE "(\w+)"', code)
    assert sorted(langs) == sorted(NSIS_CONF["languages"]), (
        f"中间脚本的语言表 {langs} 与 tauri.conf.json 不一致"
    )
    flat = re.sub(r"[ \t]+", " ", code)
    for key in BRAND_STRINGS:
        for lang in langs:
            assert 'LangString %s ${LANG_%s} "' % (key, lang.upper()) in flat, (
                f"中间脚本缺 {lang} 的 {key}"
            )

    # 精简没有把要装的东西弄丢：sidecar / workerd / 内置 runtime 都在
    # 主程序名跟着应用标识走：测试版叫别的名字，装它时才不会按进程名关掉正式版（ADR 0234）
    (ident,) = re.findall(r'^!define BUNDLEID "([^"]*)"', code, re.M)
    names = {brand.desktop_bundle_id(c): brand.display_name(c) for c in ("stable", "beta")}
    assert f'!define MAINBINARYNAME "{names[ident]}"' in code
    assert re.search(r'^\s*File /a "/oname=', code, re.M), "中间脚本里没有任何 binaries/resources"


# ------------------------------------------- 外部程序发现得了这台机器上的 CLI
#
# 起因：只装了桌面版的 Windows 用户那里，Codex 插件一直报「没找到 Tavotto」。
# 装出来的 Tavotto.exe 是 GUI 子系统的可执行文件，当命令行调它拿不到 stdout。
# 修法是安装包里另带一个 console 版 tavotto-cli，并在装完时由它写一份
# 安装清单。下面几条盯的是「安装器有没有真的把这一步做掉」。

from tavotto.engine import brand, locate  # noqa: E402

SECTION_INSTALL = TEXT.split("Section Install\n")[1].split("SectionEnd")[0]
SECTION_UNINSTALL = TEXT.split("Section Uninstall\n")[1].split("SectionEnd")[0]


def _bundled_cli_path() -> str:
    """安装后 CLI 的落点，**由 tauri.conf.json 的 resources 映射推出来**。

    在测试里重新推一遍而不是写死，是为了让「改了那份映射却忘了改安装器」
    当场变红——那种漏改的表现是装完一切正常，只有外部程序发现不了 Tavotto。
    """
    target = CONFIG["bundle"]["resources"]["../dist/Tavotto"]
    return "$INSTDIR\\" + target.replace("/", "\\") + "\\" + locate.CLI_NAME


def test_sidecar_layout_has_a_single_source_of_truth():
    """tauri.conf.json 的 resources 映射 == engine/locate.SIDECAR_REL。

    Rust 壳（src-tauri/src/sidecar.rs）、Python 定位器、NSIS 安装段三处都按
    这个布局找 sidecar 目录；映射一改，三处必须同时改。
    """
    assert CONFIG["bundle"]["resources"]["../dist/Tavotto"] == "/".join(locate.SIDECAR_REL)
    rust = (ROOT / "src-tauri" / "src" / "sidecar.rs").read_text(encoding="utf-8")
    for part in locate.SIDECAR_REL:
        assert f'join("{part}")' in rust, f"sidecar.rs 里找不到 {part}"


# ------------------------------------------------ 项目许可证随安装包走（#182）
#
# 桌面产物在 v0.14.0 之前不带项目 LICENSE（安装包里 0 处、Release 资产里也
# 没有）——AGPL 分发本身就要求它随二进制走。修法**走 resources 不走
# licenseFile**：后者会把许可证页放回安装器（上面 test_license_page_not_introduced
# 有意钉死它为空）。resources 映射落在 $RESOURCES 根：Windows 是壳所在的安装根，
# macOS 是 Contents/Resources。这里只看源码级映射与 tauri 展开后的中间脚本；
# 装出来真有没有由 nightly 的「装一遍再冒烟」与 desktop-tauri 的最终 .app 冒烟看。

LICENCE_SOURCE = "../LICENSE"  # 相对 src-tauri/，即仓库根的 LICENSE
LICENCE_TARGET = (
    "LICENSE.txt"  # $RESOURCES 根，与 sidecar/ 同级；不能叫 LICENSE（见下方 TVM-VCKA 说明）
)


def test_desktop_bundle_carries_the_project_licence():
    """tauri.conf.json 的 resources 把仓库根 LICENSE 映射到 $RESOURCES/LICENSE.txt。

    坏掉之后会怎样：映射一删，两个平台的安装包又回到不带许可证的状态，而
    打包链没有任何一步会红——resources 少一条不是错误。
    """
    resources = CONFIG["bundle"]["resources"]
    assert resources.get(LICENCE_SOURCE) == LICENCE_TARGET, (
        f"tauri.conf.json 的 bundle.resources 里没有 {LICENCE_SOURCE!r} → {LICENCE_TARGET!r}"
        "——桌面安装包不带项目 LICENSE（issue #182）"
    )
    src = (ROOT / "src-tauri" / LICENCE_SOURCE).resolve()
    assert src.is_file(), f"映射的源不存在：{src}"
    assert "GNU AFFERO" in src.read_text(encoding="utf-8"), f"{src} 不是 AGPL 全文"
    # 仍然不走许可证页：那是安装界面的事，与「文件随包走」是两件事
    assert not CONFIG["bundle"].get("licenseFile")


def test_install_removes_the_legacy_licence_file_name():
    """1.0.0 / 1.0.1 装在安装根的旧名字 `LICENSE` 由安装段兜底删掉（TVM-VCKA）。

    正常升级时旧卸载器按资源清单已经删过；选了「不卸载直接覆盖装」时没人删，
    那个文件会继续占住数据目录里的 `license\\`。`Delete` 只对文件生效，
    所以绝不会碰用户的 `license\\` / `pro-license\\` 目录（这里不许出现 RMDir）。
    """
    assert 'Delete "$INSTDIR\\LICENSE"\n' in CODE
    assert "LICENSE" != LICENCE_TARGET  # 新名字不能又撞回去
    block = CODE.split('Delete "$INSTDIR\\LICENSE"')[1].split("\n")[0]
    assert "RMDir" not in block
    assert not re.search(r"RMDir[^\n]*(license|LICENSE)", CODE)


def test_generated_script_packs_the_project_licence():
    """tauri 展开后的中间脚本真的有一条 File 把 LICENSE 装进安装根。

    只有 Windows 打包之后才有这份脚本；CI 的 desktop-tauri Windows 腿用
    TAVOTTO_NSIS_GENERATED 指名（指了就必须存在，见 _generated_script）。
    """
    gen = _generated_script()
    if gen is None:
        pytest.skip("没有 tauri 渲染出来的中间脚本（Windows 打包之后才有）")
    code = "\n".join(
        ln for ln in gen.read_text(encoding="utf-8").splitlines() if not ln.lstrip().startswith(";")
    )
    target = CONFIG["bundle"]["resources"][LICENCE_SOURCE].replace("/", "\\")
    assert re.search(
        rf'^\s*File /a "/oname={re.escape(target)}" ".*[\\/]LICENSE"\s*$', code, re.M
    ), f"中间脚本里没有把 LICENSE 装到 $INSTDIR\\{target} 的 File 行——resources 映射没生效"
    assert f'Delete "$INSTDIR\\{target}"' in code, "卸载段没有对应的 Delete——卸载后会留下残留"


def test_install_registers_the_cli_through_the_bundled_binary():
    """装完跑一次装进来的 tavotto-cli，由它写安装清单。

    为什么让 CLI 自己写、而不是让 NSIS 拼 JSON：安装目录可能带空格和中文，
    NSIS 里手工转义 JSON 反斜杠是纯粹的自找麻烦；而且这一跑同时就是**无 GUI
    的装后健康检查**——CLI 起不来的包，发出去只会表现为「Codex 找不到 Tavotto」。
    """
    assert _bundled_cli_path() in SECTION_INSTALL
    assert "doctor --json --write-manifest" in SECTION_INSTALL
    assert "nsExec::" in SECTION_INSTALL  # 不弹窗、不闪黑框
    assert "/TIMEOUT=" in SECTION_INSTALL  # 冷启动异常时不许挂住安装器


def test_registration_failure_never_aborts_the_install():
    """清单只是快路径：写不出来也不能让整个安装失败。

    已知安装位置那条腿还在，用户照样能用；为一个可选的加速文件把安装打断，
    换来的是一个装不上的产品。
    """
    block = SECTION_INSTALL.split("$(registeringTavotto)")[1]
    block = block.split("TAVOTTO PATCH END")[0]
    assert "Abort" not in block
    assert "DetailPrint" in block  # 但要留下痕迹，别静默


def test_uninstall_removes_the_manifest_before_deleting_files():
    """顺序不能换：清单是那个 CLI 自己删的，文件删完就没人删得掉了。

    留下一份指向已卸载路径的清单，外部程序会拿着不存在的路径去 spawn——
    报出来的是「执行不了」，而用户需要看到的是「没装」。
    """
    assert "doctor --json --remove-manifest" in SECTION_UNINSTALL
    assert SECTION_UNINSTALL.index("--remove-manifest") < SECTION_UNINSTALL.index(
        'Delete "$INSTDIR\\${MAINBINARYNAME}.exe"'
    )


def _uninstall_code() -> str:
    return "\n".join(ln for ln in SECTION_UNINSTALL.splitlines() if not ln.lstrip().startswith(";"))


def test_editors_are_disconnected_only_on_a_real_uninstall():
    """ADR 0237：文件删掉之前、清单清掉之前，且只在真卸载时断开 AI 编辑器。

    手动升级默认是「先卸旧版再装新版」，那次卸载**不带 /UPDATE**：只看 $UpdateMode 的话，
    每次手动升级都会把用户接好的编辑器全部断开。
    """
    code = _uninstall_code()
    call = code.index("hosts disconnect-all --json")
    guard = code.rindex("${If} $UpdateMode <> 1", 0, call)
    assert re.match(
        r"\$\{If\} \$UpdateMode <> 1\s+\$\{AndIf\} \$KeepHosts <> 1\s", code[guard:call]
    ), "断开没有同时挡住 /UPDATE 与 /KEEPHOSTS"
    # 守卫到调用之间没有闭合它的 EndIf
    assert "${EndIf}" not in code[guard:call]
    assert call < code.index("--remove-manifest")  # Codex 插件归谁，看清单
    assert "/TIMEOUT=" in code[code.rindex("nsExec", 0, call) : call]


def test_editor_connections_are_closed_before_any_file_is_touched():
    """AI 编辑器开着 tavotto-cli.exe 时，它占着 DLL / .pyd。

    先删旧版、展开时才撞上占用，用户点「中止」就剩一份缺文件的安装（1.0.3，Lab 复现缺 5440 个文件）。
    已装的旧卸载器不会查，所以新安装器必须在**调用它之前**查；覆盖安装与卸载各自在动文件之前查。
    """
    ask, quiet = ("!insertmacro CloseEditorConnections %d" % n for n in (1, 0))
    assert CODE.count(ask) == 2 and CODE.count(quiet) == 1

    leave = CODE[CODE.index("Function PageLeaveReinstall") :]
    leave = leave[: leave.index("FunctionEnd")]
    assert leave.index("reinst_uninstall:") < leave.index(ask) < leave.index("ExecWait")

    install = CODE.split("Section Install\n")[1].split("SectionEnd")[0]
    first_write = re.search(r"^\s*(File|Delete|CreateDirectory|System::Call)\b", install, re.M)
    assert first_write and install.index(ask) < first_write.start()

    uninstall = _uninstall_code()
    assert uninstall.index(quiet) < uninstall.index("nsExec::") < uninstall.index("Delete ")


def test_closing_editor_connections_asks_first_and_always_ends():
    macro = CODE[CODE.index("!macro CloseEditorConnections") :]
    macro = macro[: macro.index("!macroend")]
    assert macro.count('"tavotto-cli.exe"') == 3  # 查、断开、复查是同一个程序
    box, kill = macro.index("MessageBox"), macro.index("KillProcessCurrentUser")
    # 静默 / 被动（应用内更新）不弹窗；取消 = Abort，排在断开之前
    assert macro.index("IfSilent") < macro.index("$PassiveMode 1") < box
    assert box < macro.index("Abort", box) < kill
    # 编辑器会重新拉起：复查有上限，不会无限循环
    assert "IntOp $CliTries $CliTries + 1" in macro and "IntCmp $CliTries 5" in macro
    # 调用处的 $R0 / $R1 装着用户在重装页的选择，宏里不许用
    assert not re.search(r"\$(R?[0-9])\b", macro)


def test_installs_without_pages_still_record_the_installer_language():
    """MUI 只在进度页的 LEAVE 里记安装语言，`/S` 没有页面；值为空时手动卸载与 `/P` 重装会停在语言框上。

    两处都要补：安装段（本次装的卸载器），以及调用旧卸载器之前（已经静默装好的旧版本改不了它）。
    """
    call = "!insertmacro SaveInstallerLanguageIfUnset"
    assert CODE.count(call) == 2
    macro = CODE[CODE.index("!macro SaveInstallerLanguageIfUnset") :]
    macro = macro[: macro.index("!macroend")]
    # 键名只认 MUI_LANGDLL_REGISTRY_* 三个定义（卸载器读的就是它们），不手抄第二份
    key = " ".join(f'"${{MUI_LANGDLL_REGISTRY_{part}}}"' for part in ("ROOT", "KEY", "VALUENAME"))
    read = macro.index(f"ReadRegStr $SavedLanguage {key}")
    guard = macro.index('${If} $SavedLanguage == ""', read)
    write = macro.index(f"WriteRegStr {key} $LANGUAGE", guard)
    assert write < macro.index("${EndIf}", guard), "只在值为空时写，不覆盖用户以前选过的语言"
    assert not re.search(r"\$(R?[0-9])\b", macro)  # 调用处的寄存器不许碰

    install = CODE.split("Section Install\n")[1].split("SectionEnd")[0]
    assert call in install

    leave = CODE[CODE.index("Function PageLeaveReinstall") :]
    leave = leave[: leave.index("FunctionEnd")]
    # ReadRegStr 读不到会置错误标志：要排在 ClearErrors 之前，别让它冒充「旧卸载器没跑起来」
    uninstall = leave.index("reinst_uninstall:")
    assert uninstall < leave.index(call) < leave.index("ClearErrors", uninstall)
    assert leave.index("ClearErrors", uninstall) < leave.index("ExecWait", uninstall)


def test_the_installer_tells_the_old_uninstaller_to_keep_the_editors():
    leave = CODE[CODE.index("Function PageLeaveReinstall") :]
    leave = leave[: leave.index("FunctionEnd")]
    keep = leave.index('StrCpy $R1 "$R1 /KEEPHOSTS"')
    # `_?=` 之后的一切都被 NSIS 当成目录，参数必须排在它前面
    assert keep < leave.index('StrCpy $R1 "$R1 _?=$4"') < leave.index("ExecWait '$R1' $0", keep)
    init = CODE[CODE.index("Function un.onInit") :]
    init = init[: init.index("FunctionEnd")]
    assert '${GetOptions} $CMDLINE "/KEEPHOSTS" $KeepHosts' in init
    assert "StrCpy $KeepHosts 1" in init


def test_registration_does_not_need_admin():
    """全程仍是 currentUser：清单落在用户配置目录，注册表一个字没多写。"""
    assert NSIS_CONF["installMode"] == "currentUser"
    for needle in ("RequestExecutionLevel admin", "SetShellVarContext all"):
        assert needle not in SECTION_INSTALL


def test_installer_leaves_the_user_path_alone():
    """**不动用户的 PATH**——这是有意的取舍，不是漏做。

    发现链靠清单 + 已知安装位置就够了；改 PATH 要写注册表、广播
    WM_SETTINGCHANGE、处理 1024 字符截断，还要在卸载时准确摘掉自己那一段，
    每一步都可能把用户的 PATH 弄坏。风险与收益不成比例。
    """
    for needle in ("EnVar::", '"Environment"', "WM_SETTINGCHANGE"):
        assert needle not in CODE, f"安装器动了 PATH（{needle}）"


def test_nightly_packaging_does_not_need_a_signing_key():
    """nightly 打安装器时必须就地关掉 createUpdaterArtifacts。

    tauri.conf.json 里它常开（发行链要它），而打包器一开它就要 minisign 私钥；
    私钥只在 release 的 secret 里，nightly 没有也不该有。不关的话安装包明明
    已经打出来了，tauri 仍以「A public key has been found, but no private key」
    退出 1——整条「装一遍再冒烟」的验收根本跑不到。

    这不是假设：`createUpdaterArtifacts` 随应用内更新那个 PR 合进 main 之后，
    nightly 的安装腿就一直红着，而 scripts/build_desktop.py 早有同样的处理
    （那条链路走它，所以没暴露）。
    """
    assert CONFIG["bundle"]["createUpdaterArtifacts"] is True, "配置变了的话这条看护要重新想一遍"
    nightly = (ROOT / ".github" / "workflows" / "nightly.yml").read_text(encoding="utf-8")
    build = nightly.split("Tauri 打包")[1].split("- name:")[0]
    assert "createUpdaterArtifacts" in build and "false" in build, (
        "nightly 的 tauri build 没关掉更新包产出——没有私钥时它会直接失败"
    )
    # build_desktop.py 那条链路同样得有（它是本地/发行走的那条）
    desktop = (ROOT / "scripts" / "build_desktop.py").read_text(encoding="utf-8")
    assert "TAURI_SIGNING_PRIVATE_KEY" in desktop
    assert "createUpdaterArtifacts" in desktop


def test_uninstall_writes_reinstall_marker_only_when_not_updating():
    """卸载记号（ADR 0136 修订 2026-10-21）：非 /UPDATE 的卸载才写，更新不写。

    记号文件名、目录与后端 `engine/reinstall_marker` / `config_dir()`（Windows：%APPDATA%\\<应用名>，
    正式版与测试版各写各的，ADR 0234）同源；写在 `$UpdateMode <> 1` 守卫里，否则应用内更新也会让用户被当成新手。
    """
    from tavotto.engine import reinstall_marker

    target = f'"$APPDATA\\${{PRODUCTNAME}}\\{reinstall_marker.MARKER_NAME}"'
    assert target in SECTION_UNINSTALL
    assert reinstall_marker.MARKER_NAME not in SECTION_INSTALL
    write = SECTION_UNINSTALL.index(target)
    guard = SECTION_UNINSTALL.rindex("${If} $UpdateMode <> 1", 0, write)
    end_if = SECTION_UNINSTALL.index("${EndIf}", write)
    # 写入点前最近的一个 If 就是 $UpdateMode <> 1 守卫，且守卫在写入点之前、与它之间没有别的 EndIf 闭合它
    assert guard < write
    assert SECTION_UNINSTALL.rfind("${If}", 0, write) == guard
    assert "${EndIf}" not in SECTION_UNINSTALL[guard:write].replace("${IfNot} ${Errors}", "")
    assert end_if > write
    # 写不出来不许打断卸载
    assert "Abort" not in SECTION_UNINSTALL[guard:end_if]


def test_installer_publisher_and_copyright_name_the_product():
    """安装包「发布者 / 版权」写产品名（S15，2026-12-12 维护者定：Copyright © 2026 Tavotto）。

    发布者进 NSIS 的 `MANUFACTURER`：卸载项的「发布者」、`HKCU\\Software\\<发布者>` 状态键都用它。
    以前未设置时取 identifier 第二段 `tavotto`；注册表键不区分大小写，改成 `Tavotto` 仍是同一把键，
    找已有安装走的是 `UNINSTKEY`（按产品名），不受影响。"""
    from tavotto.engine.brand import PRODUCT_NAME

    bundle = CONFIG["bundle"]
    assert CONFIG["productName"] == PRODUCT_NAME
    assert bundle["publisher"] == PRODUCT_NAME
    assert bundle["publisher"].lower() == CONFIG["identifier"].split(".")[1]
    assert re.fullmatch(rf"Copyright © \d{{4}} {re.escape(PRODUCT_NAME)}", bundle["copyright"])
    assert (
        'UNINSTKEY "Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\${PRODUCTNAME}"'
        in TEXT
    )


# ---------------------------------------------------------------------------
# 差异更新的小安装程序（ADR 0258）：同一份模板带 TAVOTTO_SWAP 再编译一次
# ---------------------------------------------------------------------------
def _swap_branch() -> tuple[str, str]:
    """Section Install 里的（小安装程序那一支，完整安装那一支）。"""
    section = CODE.split("Section Install\n", 1)[1].split("\nSectionEnd", 1)[0]
    swap, rest = section.split("  !ifdef TAVOTTO_SWAP\n", 1)[1].split("\n  !else\n", 1)
    return swap, rest.split("\n  !endif\n", 1)[0]


def test_the_small_installer_carries_no_files_and_the_full_one_never_swaps():
    swap, full = _swap_branch()
    assert not re.search(r"^\s*File ", swap, re.M)
    assert len(re.findall(r"^\s*File ", full, re.M)) >= 2
    assert "SwapMove" not in full


def test_a_full_install_or_uninstall_drops_an_unfinished_delta_update():
    """留着暂存，壳下次启动会接着装那一版：刚装好的新版被换回旧的。"""
    _, full = _swap_branch()
    drop = 'RMDir /r "$INSTDIR\\.tu"'
    assert full.index(drop) < full.index("File ")
    assert drop in _uninstall_code()
    # 壳清暂存时先改成这个名字再慢慢删
    assert 'RMDir /r "$INSTDIR\\.tu.old"' in _uninstall_code()


def test_the_swap_never_touches_anything_but_the_engine_and_the_shell():
    """安装目录默认同时是用户数据目录：只许动这几样，绝不整个换。"""
    swap, _ = _swap_branch()
    moves = re.findall(r'SwapMove "([^"]+)" "([^"]+)"', swap)
    touched = {p for m in moves for p in m if p.startswith("$INSTDIR")}
    assert touched == {
        r"$INSTDIR\sidecar\Tavotto",
        r"$INSTDIR\${MAINBINARYNAME}.exe",
        r"$INSTDIR\LICENSE.txt",
        r"$INSTDIR\THIRD_PARTY_NOTICES.txt",
    }
    assert "RMDir" not in swap and "Delete" not in swap


def test_the_swap_marker_is_set_first_and_cleared_last():
    swap, _ = _swap_branch()
    assert swap.index(r"$SwapDir\swapping") < swap.index(r'SwapMove "$INSTDIR')
    done = CODE.split('RMDir /r "$SwapDir\\new"', 1)[1]
    assert done.split("\n")[1].strip() == r'Delete "$SwapDir\swapping"'
    assert CODE.index("Call CreateOrUpdateDesktopShortcut") < CODE.index(
        'RMDir /r "$SwapDir\\old"'
    ), "登记做完之前不许清记号"


def test_the_shell_and_the_installer_agree_on_the_names():
    rust = (ROOT / "src-tauri/src/update_delta.rs").read_text(encoding="utf-8")
    swap_rs = (ROOT / "src-tauri/src/update_swap.rs").read_text(encoding="utf-8")
    (work,) = re.findall(r'WORK_DIR: &str = "([^"]+)"', rust)
    assert rf'StrCpy $SwapDir "$INSTDIR\{work}"' in CODE
    assert 'work.join("ready")' in rust
    for marker in ("swapping",):
        assert f'work.join("{marker}")' in swap_rs
        assert rf"$SwapDir\{marker}" in CODE
