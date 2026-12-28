; ======================================================================
; TAVOTTO VENDORED TEMPLATE
; 上游：tauri-apps/tauri @ tauri-cli-v2.11.4
;       crates/tauri-bundler/src/bundle/windows/nsis/installer.nsi
; 改动：全部以 `TAVOTTO PATCH` 注释标出。首次 GUI 安装是三页——
;       选安装位置（MUI_PAGE_DIRECTORY）→ 真实安装进度（MUI_PAGE_INSTFILES）
;       → 完成页（MUI_PAGE_FINISH）；覆盖安装 / 自动更新 / 被动模式不问位置，
;       只剩后两页。欢迎页删除、开始菜单页恒被 Skip 掉、日志列表 nevershow、
;       完成页去掉伪 README 复选框并本地化「打开 Tavotto」。
;       异常流程（同版本 / 降级 / WiX 迁移 / 应用在跑 / WebView2 失败 /
;       卸载）的页面与判断一个都没动。头图与侧栏图不在此文件——走
;       tauri.conf.json 的 nsis.headerImage / sidebarImage。
;       另有一处与界面无关的补丁：装完/卸载时调 tavotto-cli 维护**安装清单**
;       （见 Section Install / Section Uninstall 里的 TAVOTTO PATCH），
;       外部程序（Codex 插件）靠它发现这台机器上的 Tavotto CLI。
; 升级 @tauri-apps/cli 时：模板与打包器必须同源——取新版模板重打
;       这些补丁，并同步 scripts/build_desktop.py 与
;       .github/workflows/desktop-tauri.yml 里钉住的版本号。
; ======================================================================
Unicode true
ManifestDPIAware true
; Add in `dpiAwareness` `PerMonitorV2` to manifest for Windows 10 1607+ (note this should not affect lower versions since they should be able to ignore this and pick up `dpiAware` `true` set by `ManifestDPIAware true`)
; Currently undocumented on NSIS's website but is in the Docs folder of source tree, see
; https://github.com/kichik/nsis/blob/5fc0b87b819a9eec006df4967d08e522ddd651c9/Docs/src/attributes.but#L286-L300
; https://github.com/tauri-apps/tauri/pull/10106
ManifestDPIAwareness PerMonitorV2

!if "{{compression}}" == "none"
  SetCompress off
!else
  ; Set the compression algorithm. We default to LZMA.
  SetCompressor /SOLID "{{compression}}"
!endif

; Keep above !include to stay ahead of any plugin command
; see https://github.com/tauri-apps/tauri/pull/15422#discussion_r3289239624
{{#if signed_plugins_path}}
!addplugindir "{{signed_plugins_path}}"
{{/if}}

!include MUI2.nsh
!include FileFunc.nsh
!include x64.nsh
!include WordFunc.nsh
!include "utils.nsh"
!include "FileAssociation.nsh"
!include "Win\COM.nsh"
!include "Win\Propkey.nsh"
!include "StrFunc.nsh"
${StrCase}
${StrLoc}

{{#if installer_hooks}}
!include "{{installer_hooks}}"
{{/if}}

!define WEBVIEW2APPGUID "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"

!define MANUFACTURER "{{manufacturer}}"
!define PRODUCTNAME "{{product_name}}"
!define VERSION "{{version}}"
!define VERSIONWITHBUILD "{{version_with_build}}"
!define HOMEPAGE "{{homepage}}"
!define INSTALLMODE "{{install_mode}}"
!define LICENSE "{{license}}"
!define INSTALLERICON "{{installer_icon}}"
!define SIDEBARIMAGE "{{sidebar_image}}"
!define HEADERIMAGE "{{header_image}}"
!define UNINSTALLERICON "{{uninstaller_icon}}"
!define UNINSTALLERHEADERIMAGE "{{uninstaller_header_image}}"
!define MAINBINARYNAME "{{main_binary_name}}"
!define MAINBINARYSRCPATH "{{main_binary_path}}"
!define BUNDLEID "{{bundle_id}}"
!define COPYRIGHT "{{copyright}}"
; TAVOTTO PATCH: 同一份脚本带 -DTAVOTTO_SWAP=<输出路径> 再编译一次，就是差异更新用的小安装程序（ADR 0258）：
; 登记、快捷方式、断开编辑器全部沿用，只把「释放文件」换成「把 .tu\new 里还原好的新版改名换上」。
!ifdef TAVOTTO_SWAP
  !define OUTFILE "${TAVOTTO_SWAP}"
!else
  !define OUTFILE "{{out_file}}"
!endif
!define ARCH "{{arch}}"
!define ADDITIONALPLUGINSPATH "{{additional_plugins_path}}"
!define ALLOWDOWNGRADES "{{allow_downgrades}}"
!define DISPLAYLANGUAGESELECTOR "{{display_language_selector}}"
!define INSTALLWEBVIEW2MODE "{{install_webview2_mode}}"
!define WEBVIEW2INSTALLERARGS "{{webview2_installer_args}}"
!define WEBVIEW2BOOTSTRAPPERPATH "{{webview2_bootstrapper_path}}"
!define WEBVIEW2INSTALLERPATH "{{webview2_installer_path}}"
!define MINIMUMWEBVIEW2VERSION "{{minimum_webview2_version}}"
!define UNINSTKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\${PRODUCTNAME}"
!define MANUKEY "Software\${MANUFACTURER}"
!define MANUPRODUCTKEY "${MANUKEY}\${PRODUCTNAME}"
!define UNINSTALLERSIGNCOMMAND "{{uninstaller_sign_cmd}}"
!define ESTIMATEDSIZE "{{estimated_size}}"
!define STARTMENUFOLDER "{{start_menu_folder}}"

Var PassiveMode
Var UpdateMode
; TAVOTTO PATCH: 安装器先卸旧版再装新版时传 /KEEPHOSTS（见 Section Uninstall 的「断开 AI 编辑器」）
Var KeepHosts
; TAVOTTO PATCH: AI 编辑器经 tavotto-cli.exe 连着 Tavotto 时，它占着 sidecar 里的 DLL / .pyd。删旧文件**之前**就要
; 发现：等展开到被占用的文件才报错，旧版已经没了，用户点「中止」就剩一份缺文件的安装（Lab 20261222T090408Z-6e3050）。
; 只在动文件之前用；ASK=1 先问一句（静默 / 被动模式不问），点「取消」走 Abort，什么都没改。
; 编辑器可能马上重新拉起，所以断开后复查，最多五次；仍在就再问一次。用自己的变量，不碰调用处的 $R0/$R1。
Var CliFound
Var CliTries
; 测试版（ADR 0234）不接入外部编辑器，也就没有自己的连接要关；正在跑的 tavotto-cli.exe 是正式版的，按名字结束会断掉用户的日常工作。
!if "${BUNDLEID}" == "com.tavotto.tavotto"
  !define TAVOTTO_STABLE
!endif
!macro CloseEditorConnections ASK
!ifdef TAVOTTO_STABLE
  !define CEC_ID ${__LINE__}
  !if "${ASK}" == "1"
    cec_check_${CEC_ID}:
  !endif
    StrCpy $CliTries 0
    nsis_tauri_utils::FindProcessCurrentUser "tavotto-cli.exe"
    Pop $CliFound
    StrCmp $CliFound 0 0 cec_done_${CEC_ID}
    !if "${ASK}" == "1"
      IfSilent cec_kill_${CEC_ID}
      StrCmp $PassiveMode 1 cec_kill_${CEC_ID}
      MessageBox MB_OKCANCEL|MB_ICONEXCLAMATION "$(editorUsingTavotto)" IDOK cec_kill_${CEC_ID}
      Abort
    !endif
  cec_kill_${CEC_ID}:
    nsis_tauri_utils::KillProcessCurrentUser "tavotto-cli.exe"
    Pop $CliFound
    Sleep 500
    nsis_tauri_utils::FindProcessCurrentUser "tavotto-cli.exe"
    Pop $CliFound
    StrCmp $CliFound 0 0 cec_done_${CEC_ID}
    IntOp $CliTries $CliTries + 1
    IntCmp $CliTries 5 0 cec_kill_${CEC_ID}
    !if "${ASK}" == "1"
      IfSilent cec_done_${CEC_ID}
      StrCmp $PassiveMode 1 cec_done_${CEC_ID} cec_check_${CEC_ID}
    !endif
  cec_done_${CEC_ID}:
  !undef CEC_ID
!endif
!macroend
; TAVOTTO PATCH END
Var NoShortcutMode
Var WixMode
Var OldMainBinaryName
; TAVOTTO PATCH: 这台机器上**现在**有没有一份安装（卸载注册表项的
; UninstallString）。目录页只在它为空时出现，见「5. Choose install directory」。
Var ExistingInstall
Var InstallGuard
; TAVOTTO PATCH: 差异更新的换文件步骤（ADR 0258 第五节）------------------
!ifdef TAVOTTO_SWAP
Var SwapDir
Var SwapOk
; MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH；$SwapOk = 0 是失败。同一个盘上的改名，要么成要么没动
!macro SwapMove FROM TO
  System::Call 'kernel32::MoveFileExW(w "${FROM}", w "${TO}", i 9) i .s'
  Pop $SwapOk
!macroend
; 旧版完好时才用：把记号改成 failed（壳下次启动不再接着装，只清暂存），照常把应用拉起来，然后退出
!macro SwapGiveUp CODE
  !insertmacro SwapMove "$SwapDir\swapping" "$SwapDir\failed"
  SetErrorLevel ${CODE}
  Call .onInstSuccess
  Quit
!macroend
; 只在测试编译里：/HOLD=n 停在第 n 步，好在那里结束进程
!macro SwapHold N
  !ifdef TAVOTTO_SWAP_TEST
    ${GetOptions} $CMDLINE "/HOLD=" $SwapOk
    ${If} $SwapOk == "${N}"
      FileOpen $SwapOk "$SwapDir\hold" w
      FileClose $SwapOk
      Sleep 120000
    ${EndIf}
  !endif
!macroend
!endif
; TAVOTTO PATCH END

Name "${PRODUCTNAME}"
; TAVOTTO PATCH: 左下角不放角标文字，界面更安静
BrandingText " "
OutFile "${OUTFILE}"

; We don't actually use this value as default install path,
; it's just for nsis to append the product name folder in the directory selector
; https://nsis.sourceforge.io/Reference/InstallDir
!define PLACEHOLDER_INSTALL_DIR "placeholder\${PRODUCTNAME}"
InstallDir "${PLACEHOLDER_INSTALL_DIR}"

VIProductVersion "${VERSIONWITHBUILD}"
VIAddVersionKey "ProductName" "${PRODUCTNAME}"
VIAddVersionKey "FileDescription" "${PRODUCTNAME}"
VIAddVersionKey "LegalCopyright" "${COPYRIGHT}"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"

# additional plugins
!addplugindir "${ADDITIONALPLUGINSPATH}"

; Uninstaller signing command
!if "${UNINSTALLERSIGNCOMMAND}" != ""
  !uninstfinalize '${UNINSTALLERSIGNCOMMAND}'
!endif

; Handle install mode, `perUser`, `perMachine` or `both`
!if "${INSTALLMODE}" == "perMachine"
  RequestExecutionLevel admin
!endif

!if "${INSTALLMODE}" == "currentUser"
  RequestExecutionLevel user
!endif

!if "${INSTALLMODE}" == "both"
  !define MULTIUSER_MUI
  !define MULTIUSER_INSTALLMODE_INSTDIR "${PRODUCTNAME}"
  !define MULTIUSER_INSTALLMODE_COMMANDLINE
  !if "${ARCH}" == "x64"
    !define MULTIUSER_USE_PROGRAMFILES64
  !else if "${ARCH}" == "arm64"
    !define MULTIUSER_USE_PROGRAMFILES64
  !endif
  !define MULTIUSER_INSTALLMODE_DEFAULT_REGISTRY_KEY "${UNINSTKEY}"
  !define MULTIUSER_INSTALLMODE_DEFAULT_REGISTRY_VALUENAME "CurrentUser"
  !define MULTIUSER_INSTALLMODEPAGE_SHOWUSERNAME
  !define MULTIUSER_INSTALLMODE_FUNCTION RestorePreviousInstallLocation
  !define MULTIUSER_EXECUTIONLEVEL Highest
  !include MultiUser.nsh
!endif

; Installer icon
!if "${INSTALLERICON}" != ""
  !define MUI_ICON "${INSTALLERICON}"
!endif

; Installer sidebar image
!if "${SIDEBARIMAGE}" != ""
  !define MUI_WELCOMEFINISHPAGE_BITMAP "${SIDEBARIMAGE}"
!endif

; Enable header images for installer and uninstaller pages when either image is configured.
!if "${HEADERIMAGE}" != ""
  !define MUI_HEADERIMAGE
!else if "${UNINSTALLERHEADERIMAGE}" != ""
  !define MUI_HEADERIMAGE
!endif

; Installer header image
!if "${HEADERIMAGE}" != ""
  !define MUI_HEADERIMAGE_BITMAP "${HEADERIMAGE}"
!endif

; Uninstaller header image
!if "${UNINSTALLERHEADERIMAGE}" != ""
  !define MUI_HEADERIMAGE_UNBITMAP "${UNINSTALLERHEADERIMAGE}"
!endif

; Uninstaller icon
!if "${UNINSTALLERICON}" != ""
  !define MUI_UNICON "${UNINSTALLERICON}"
!endif

; Define registry key to store installer language
!define MUI_LANGDLL_REGISTRY_ROOT "HKCU"
!define MUI_LANGDLL_REGISTRY_KEY "${MANUPRODUCTKEY}"
!define MUI_LANGDLL_REGISTRY_VALUENAME "Installer Language"

; TAVOTTO PATCH: MUI 只在进度页记安装语言，`/S` 没有页面；值为空时卸载器会弹语言框（`/P` 重装停在那里）。空时才补写。
Var SavedLanguage
!macro SaveInstallerLanguageIfUnset
  ReadRegStr $SavedLanguage "${MUI_LANGDLL_REGISTRY_ROOT}" "${MUI_LANGDLL_REGISTRY_KEY}" "${MUI_LANGDLL_REGISTRY_VALUENAME}"
  ${If} $SavedLanguage == ""
    WriteRegStr "${MUI_LANGDLL_REGISTRY_ROOT}" "${MUI_LANGDLL_REGISTRY_KEY}" "${MUI_LANGDLL_REGISTRY_VALUENAME}" $LANGUAGE
  ${EndIf}
!macroend
; TAVOTTO PATCH END

; TAVOTTO PATCH: 品牌极简界面 ------------------------------------------
; 纸色底 + ink 文字（web/src/index.css 的 --color-bg / --color-ink），
; 安装过程只留一根进度条，不出日志列表与 Nullsoft 角标。
!define MUI_BGCOLOR "F2F2EF"
!define MUI_TEXTCOLOR "1B1B18"
; 日志列表恒不可见（连「显示详细信息」按钮一起消失）。DetailPrint 一条
; 都没删——它仍然是排障时唯一的现场记录，只是用户不该被它糊一脸。
ShowInstDetails nevershow
ShowUninstDetails nevershow
; 日志列表的配色（藏起来了，留着是为了万一有人把 nevershow 改回来时
; 不会突然冒出一块白底黑字）。进度条钉住 MUI 的默认 smooth——一整条，
; 不分格；颜色仍由系统主题画，**不做假的百分比也不做假的染色**。
!define MUI_INSTFILESPAGE_COLORS "1B1B18 F2F2EF"
!define MUI_INSTFILESPAGE_PROGRESSBAR "smooth"
; TAVOTTO PATCH END ----------------------------------------------------

; Installer pages, must be ordered as they appear
; 1. Welcome Page
; TAVOTTO PATCH: 欢迎页删除（宏一并去掉，不是藏起来）。
; 首次 GUI 安装的第一屏就是选安装位置（默认值已填好，直接点「安装」
; 等于旧行为）；没有欢迎页、没有开始菜单页、没有许可证页。

; 2. License Page (if defined)
!if "${LICENSE}" != ""
  !define MUI_PAGE_CUSTOMFUNCTION_PRE SkipIfPassive
  !insertmacro MUI_PAGE_LICENSE "${LICENSE}"
!endif

; 3. Install mode (if it is set to `both`)
!if "${INSTALLMODE}" == "both"
  !define MUI_PAGE_CUSTOMFUNCTION_PRE SkipIfPassive
  !insertmacro MULTIUSER_PAGE_INSTALLMODE
!endif

; 4. Custom page to ask user if he wants to reinstall/uninstall
;    only if a previous installation was detected
Var ReinstallPageCheck
Page custom PageReinstall PageLeaveReinstall
Function PageReinstall
  ; Uninstall previous WiX installation if exists.
  ;
  ; A WiX installer stores the installation info in registry
  ; using a UUID and so we have to loop through all keys under
  ; `HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall`
  ; and check if `DisplayName` and `Publisher` keys match ${PRODUCTNAME} and ${MANUFACTURER}
  ;
  ; This has a potential issue that there maybe another installation that matches
  ; our ${PRODUCTNAME} and ${MANUFACTURER} but wasn't installed by our WiX installer,
  ; however, this should be fine since the user will have to confirm the uninstallation
  ; and they can chose to abort it if doesn't make sense.
  StrCpy $0 0
  wix_loop:
    EnumRegKey $1 HKLM "SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall" $0
    StrCmp $1 "" wix_loop_done ; Exit loop if there is no more keys to loop on
    IntOp $0 $0 + 1
    ReadRegStr $R0 HKLM "SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\$1" "DisplayName"
    ReadRegStr $R1 HKLM "SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\$1" "Publisher"
    StrCmp "$R0$R1" "${PRODUCTNAME}${MANUFACTURER}" 0 wix_loop
    ReadRegStr $R0 HKLM "SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\$1" "UninstallString"
    ${StrCase} $R1 $R0 "L"
    ${StrLoc} $R0 $R1 "msiexec" ">"
    StrCmp $R0 0 0 wix_loop_done
    StrCpy $WixMode 1
    StrCpy $R6 "SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\$1"
    Goto compare_version
  wix_loop_done:

  ; Check if there is an existing installation, if not, abort the reinstall page
  ReadRegStr $R0 SHCTX "${UNINSTKEY}" ""
  ReadRegStr $R1 SHCTX "${UNINSTKEY}" "UninstallString"
  ${IfThen} "$R0$R1" == "" ${|} Abort ${|}

  ; Compare this installar version with the existing installation
  ; and modify the messages presented to the user accordingly
  compare_version:
  StrCpy $R4 "$(older)"
  ${If} $WixMode = 1
    ReadRegStr $R0 HKLM "$R6" "DisplayVersion"
  ${Else}
    ReadRegStr $R0 SHCTX "${UNINSTKEY}" "DisplayVersion"
  ${EndIf}
  ${IfThen} $R0 == "" ${|} StrCpy $R4 "$(unknown)" ${|}

  nsis_tauri_utils::SemverCompare "${VERSION}" $R0
  Pop $R0
  ; Reinstalling the same version
  ${If} $R0 = 0
    StrCpy $R1 "$(alreadyInstalledLong)"
    StrCpy $R2 "$(addOrReinstall)"
    StrCpy $R3 "$(uninstallApp)"
    !insertmacro MUI_HEADER_TEXT "$(alreadyInstalled)" "$(chooseMaintenanceOption)"
  ; Upgrading
  ${ElseIf} $R0 = 1
    StrCpy $R1 "$(olderOrUnknownVersionInstalled)"
    StrCpy $R2 "$(uninstallBeforeInstalling)"
    StrCpy $R3 "$(dontUninstall)"
    !insertmacro MUI_HEADER_TEXT "$(alreadyInstalled)" "$(choowHowToInstall)"
  ; Downgrading
  ${ElseIf} $R0 = -1
    StrCpy $R1 "$(newerVersionInstalled)"
    StrCpy $R2 "$(uninstallBeforeInstalling)"
    !if "${ALLOWDOWNGRADES}" == "true"
      StrCpy $R3 "$(dontUninstall)"
    !else
      StrCpy $R3 "$(dontUninstallDowngrade)"
    !endif
    !insertmacro MUI_HEADER_TEXT "$(alreadyInstalled)" "$(choowHowToInstall)"
  ${Else}
    Abort
  ${EndIf}

  ; Skip showing the page if passive
  ;
  ; Note that we don't call this earlier at the begining
  ; of this function because we need to populate some variables
  ; related to current installed version if detected and whether
  ; we are downgrading or not.
  ${If} $PassiveMode = 1
    Call PageLeaveReinstall
  ${Else}
    nsDialogs::Create 1018
    Pop $R4
    ${IfThen} $(^RTL) = 1 ${|} nsDialogs::SetRTL $(^RTL) ${|}

    ${NSD_CreateLabel} 0 0 100% 24u $R1
    Pop $R1

    ${NSD_CreateRadioButton} 30u 50u -30u 8u $R2
    Pop $R2
    ${NSD_OnClick} $R2 PageReinstallUpdateSelection

    ${NSD_CreateRadioButton} 30u 70u -30u 8u $R3
    Pop $R3
    ; Disable this radio button if downgrading and downgrades are disabled
    !if "${ALLOWDOWNGRADES}" == "false"
      ${IfThen} $R0 = -1 ${|} EnableWindow $R3 0 ${|}
    !endif
    ${NSD_OnClick} $R3 PageReinstallUpdateSelection

    ; Check the first radio button if this the first time
    ; we enter this page or if the second button wasn't
    ; selected the last time we were on this page
    ${If} $ReinstallPageCheck <> 2
      SendMessage $R2 ${BM_SETCHECK} ${BST_CHECKED} 0
    ${Else}
      SendMessage $R3 ${BM_SETCHECK} ${BST_CHECKED} 0
    ${EndIf}

    ${NSD_SetFocus} $R2
    nsDialogs::Show
  ${EndIf}
FunctionEnd
Function PageReinstallUpdateSelection
  ${NSD_GetState} $R2 $R1
  ${If} $R1 == ${BST_CHECKED}
    StrCpy $ReinstallPageCheck 1
  ${Else}
    StrCpy $ReinstallPageCheck 2
  ${EndIf}
FunctionEnd
Function PageLeaveReinstall
  ${NSD_GetState} $R2 $R1

  ; If migrating from Wix, always uninstall
  ${If} $WixMode = 1
    Goto reinst_uninstall
  ${EndIf}

  ; In update mode, always proceeds without uninstalling
  ${If} $UpdateMode = 1
    Goto reinst_done
  ${EndIf}

  ; $R0 holds whether same(0)/upgrading(1)/downgrading(-1) version
  ; $R1 holds the radio buttons state:
  ;   1 => first choice was selected
  ;   0 => second choice was selected
  ${If} $R0 = 0 ; Same version, proceed
    ${If} $R1 = 1              ; User chose to add/reinstall
      Goto reinst_done
    ${Else}                    ; User chose to uninstall
      Goto reinst_uninstall
    ${EndIf}
  ${ElseIf} $R0 = 1 ; Upgrading
    ${If} $R1 = 1              ; User chose to uninstall
      Goto reinst_uninstall
    ${Else}
      Goto reinst_done         ; User chose NOT to uninstall
    ${EndIf}
  ${ElseIf} $R0 = -1 ; Downgrading
    ${If} $R1 = 1              ; User chose to uninstall
      Goto reinst_uninstall
    ${Else}
      Goto reinst_done         ; User chose NOT to uninstall
    ${EndIf}
  ${EndIf}

  reinst_uninstall:
    ; TAVOTTO PATCH: 已装的旧卸载器不会查，所以在调用它之前查；取消 = 留在本页，旧版原样
    !insertmacro CloseEditorConnections 1
    ; TAVOTTO PATCH: 静默装的旧版本没记语言，它的卸载器改不了，调用前替它补上
    !insertmacro SaveInstallerLanguageIfUnset
    HideWindow
    ClearErrors

    ${If} $WixMode = 1
      ReadRegStr $R1 HKLM "$R6" "UninstallString"
      ExecWait '$R1' $0
    ${Else}
      ReadRegStr $4 SHCTX "${MANUPRODUCTKEY}" ""
      ReadRegStr $R1 SHCTX "${UNINSTKEY}" "UninstallString"
      ${IfThen} $UpdateMode = 1 ${|} StrCpy $R1 "$R1 /UPDATE" ${|} ; append /UPDATE
      ${IfThen} $PassiveMode = 1 ${|} StrCpy $R1 "$R1 /P" ${|} ; append /P
      ; TAVOTTO PATCH: 这是「先卸旧版再装新版」，不是真卸载——手动升级默认就走这里，而且**不带 /UPDATE**。
      ; 不告诉卸载器的话，每次手动升级都会把用户接好的 AI 编辑器全部断开，装完也没人接回来。
      StrCpy $R1 "$R1 /KEEPHOSTS"
      StrCpy $R1 "$R1 _?=$4" ; append uninstall directory
      ExecWait '$R1' $0
    ${EndIf}

    BringToFront

    ${IfThen} ${Errors} ${|} StrCpy $0 2 ${|} ; ExecWait failed, set fake exit code

    ${If} $0 <> 0
    ${OrIf} ${FileExists} "$INSTDIR\${MAINBINARYNAME}.exe"
      ; User cancelled wix uninstaller? return to select un/reinstall page
      ${If} $WixMode = 1
      ${AndIf} $0 = 1602
        Abort
      ${EndIf}

      ; User cancelled NSIS uninstaller? return to select un/reinstall page
      ${If} $0 = 1
        Abort
      ${EndIf}

      ; Other erros? show generic error message and return to select un/reinstall page
      MessageBox MB_ICONEXCLAMATION "$(unableToUninstall)"
      Abort
    ${EndIf}
  reinst_done:
FunctionEnd

; 5. Choose install directory page
; TAVOTTO PATCH: 目录页**只在首次安装时**出现（2026-09-23 用户拍板，推翻
; 730bfcee 的「恒不可见」）。默认值仍由 .onInit 决定：新装是
; $LOCALAPPDATA\Tavotto，以前装过（注册表里留着老路径）就预填老路径。
; 三种情况不问（SkipDirectoryIfInstalled）：
;   - 已经装着一份（覆盖安装 / 升级）：换位置会在老目录留下一份没人管的
;     副本，卸载项却只指向新的那份；
;   - /UPDATE（应用内更新）与 /P（被动）：本来就不该有任何交互。
; 离开时（DirectoryLeave）先验写权限：安装器是 currentUser + asInvoker，
; 选到 Program Files 这类要管理员的目录，不拦的话会在解压到一半时失败。
; 按钮与说明文字：NSIS 按**静态**页序决定「下一步 / 安装」——紧挨在
; instfiles 前面的是（恒被跳过的）开始菜单页，于是这一屏会写着「下一步」、
; 说明里也是「单击下一步继续」，点了却直接开始装。SHOW 里把按钮改成
; 「安装」，说明文字用自己的一句。
!define MUI_DIRECTORYPAGE_TEXT_TOP "$(installDirText)"
!define MUI_PAGE_CUSTOMFUNCTION_PRE SkipDirectoryIfInstalled
!define MUI_PAGE_CUSTOMFUNCTION_SHOW DirectoryShow
!define MUI_PAGE_CUSTOMFUNCTION_LEAVE DirectoryLeave
!insertmacro MUI_PAGE_DIRECTORY

; 6. Start menu shortcut page
; TAVOTTO PATCH: 开始菜单文件夹选择页恒不可见（两个分支都 Skip）。
; 上游只在没配 startMenuFolder 时才 Skip；Tavotto 确实没配（快捷方式直接
; 落在 $SMPROGRAMS\Tavotto.lnk），但「页面可见与否」不该由一个可选配置
; 顺带决定——那样以后有人加一行配置，选择页就会无声地回来。
; **宏本身保留**：$AppStartMenuFolder 与 MUI_STARTMENU_WRITE_BEGIN /
; MUI_STARTMENU_GETFOLDER 是安装与卸载两侧的既有依赖，删掉会连带把
; 「卸载时清掉开始菜单快捷方式」一起弄坏。开始菜单快捷方式照常创建。
Var AppStartMenuFolder
!if "${STARTMENUFOLDER}" != ""
  !define MUI_STARTMENUPAGE_DEFAULTFOLDER "${STARTMENUFOLDER}"
!endif
!define MUI_PAGE_CUSTOMFUNCTION_PRE Skip
!insertmacro MUI_PAGE_STARTMENU Application $AppStartMenuFolder

; 7. Installation page
; TAVOTTO PATCH: 页眉说人话。上游用的是 NSIS 语言包里的
; 「正在安装 / 请稍候，安装程序正在安装 Tavotto……」——后半句是典型的
; 传统安装器说明，删掉；标题换成本地化的「正在安装 Tavotto」。
; MUI_PAGE_HEADER_TEXT/SUBTEXT 是 MUI2 的每页官方开关，用完自动 unset。
!define MUI_PAGE_HEADER_TEXT "$(installingTavotto)"
!define MUI_PAGE_HEADER_SUBTEXT ""
; TAVOTTO PATCH: 装完那一瞬的页眉也归自己管。MUI 在 instfiles 的 LEAVE 里
; 把页眉换成 $(MUI_TEXT_FINISH_TITLE)/$(SUBTITLE)——「Installation Complete /
; Setup was completed successfully.」，又是一句传统安装器说明，而且它就闪在
; 自动跳完成页之前（nightly 的 GUI 探针在真安装器上抓到过这两行）。换成与
; 完成页同一句品牌文案，闪过去也不出戏。中止时的 ABORTHEADER 不动：那是
; 异常流程，「安装未完成」正是该说的话。
!define MUI_INSTFILESPAGE_FINISHHEADER_TEXT "$(finishTitle)"
!define MUI_INSTFILESPAGE_FINISHHEADER_SUBTEXT ""
!insertmacro MUI_PAGE_INSTFILES

; 8. Finish page
;
; Don't auto jump to finish page after installation page,
; because the installation page has useful info that can be used debug any issues with the installer.
; TAVOTTO PATCH: 进度页不再展示日志，装完直接进完成页。
; **不要重新 !define MUI_FINISHPAGE_NOAUTOCLOSE**——上游那一行正是
; 「装完还停在日志页、要再点一次」的来源（test_nsis_template 看护它不存在）。
;
; TAVOTTO PATCH: 完成页只剩品牌文案 + 一个「打开 Tavotto」。
; 上游把 showreadme 复选框借去当「创建桌面快捷方式」（伪 README 选项），
; 这里删掉。**桌面快捷方式本身没删**——它默认就是勾上的，等于既有默认
; 行为，现在改由 Section Install 无条件创建，与静默/被动安装同一条路径。
!define MUI_FINISHPAGE_TITLE "$(finishTitle)"
!define MUI_FINISHPAGE_TEXT "$(finishText)"
; Show run app after installation.
; MUI 的 RUN 控件是**复选框**不是按钮（勾上后按「完成」才启动）。要做成
; 真按钮只能整页换成自定义 nsDialogs，那就得自己接管自动跳页 / 取消 /
; 多语言 / DPI 缩放——为一个控件形态引入第二套完成页不划算。这里保留
; MUI 官方控件，只把文案本地化。启动仍走 RunAsUser（见 RunMainBinary）：
; 普通 Exec 会把安装器的令牌继承给应用，那是权限继承事故的来源。
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_TEXT "$(openTavotto)"
!define MUI_FINISHPAGE_RUN_FUNCTION RunMainBinary
!define MUI_PAGE_CUSTOMFUNCTION_PRE SkipIfPassive
!insertmacro MUI_PAGE_FINISH

Function RunMainBinary
  nsis_tauri_utils::RunAsUser "$INSTDIR\${MAINBINARYNAME}.exe" ""
FunctionEnd

; Uninstaller Pages
; 1. Confirm uninstall page
Var DeleteAppDataCheckbox
Var DeleteAppDataCheckboxState
!define /ifndef WS_EX_LAYOUTRTL         0x00400000
!define MUI_PAGE_CUSTOMFUNCTION_SHOW un.ConfirmShow
Function un.ConfirmShow ; Add add a `Delete app data` check box
  ; $1 inner dialog HWND
  ; $2 window DPI
  ; $3 style
  ; $4 x
  ; $5 y
  ; $6 width
  ; $7 height
  FindWindow $1 "#32770" "" $HWNDPARENT ; Find inner dialog
  System::Call "user32::GetDpiForWindow(p r1) i .r2"
  ${If} $(^RTL) = 1
    StrCpy $3 "${__NSD_CheckBox_EXSTYLE} | ${WS_EX_LAYOUTRTL}"
    IntOp $4 50 * $2
  ${Else}
    StrCpy $3 "${__NSD_CheckBox_EXSTYLE}"
    IntOp $4 0 * $2
  ${EndIf}
  IntOp $5 100 * $2
  IntOp $6 400 * $2
  IntOp $7 25 * $2
  IntOp $4 $4 / 96
  IntOp $5 $5 / 96
  IntOp $6 $6 / 96
  IntOp $7 $7 / 96
  System::Call 'user32::CreateWindowEx(i r3, w "${__NSD_CheckBox_CLASS}", w "$(deleteAppData)", i ${__NSD_CheckBox_STYLE}, i r4, i r5, i r6, i r7, p r1, i0, i0, i0) i .s'
  Pop $DeleteAppDataCheckbox
  SendMessage $HWNDPARENT ${WM_GETFONT} 0 0 $1
  SendMessage $DeleteAppDataCheckbox ${WM_SETFONT} $1 1
FunctionEnd
!define MUI_PAGE_CUSTOMFUNCTION_LEAVE un.ConfirmLeave
Function un.ConfirmLeave
  SendMessage $DeleteAppDataCheckbox ${BM_GETCHECK} 0 0 $DeleteAppDataCheckboxState
FunctionEnd
!define MUI_PAGE_CUSTOMFUNCTION_PRE un.SkipIfPassive
!insertmacro MUI_UNPAGE_CONFIRM

; 2. Uninstalling Page
!insertmacro MUI_UNPAGE_INSTFILES

;Languages
{{#each languages}}
!insertmacro MUI_LANGUAGE "{{this}}"
{{/each}}
!insertmacro MUI_RESERVEFILE_LANGDLL
{{#each language_files}}
  !include "{{this}}"
{{/each}}

; TAVOTTO PATCH: 品牌文案。安装器页面极少，这几句就是用户会读到的全部。
; 为什么不走 tauri.conf.json 的 customLanguageFiles：那个开关是**整份替换**
; 内置语言文件，为一句「打开 Tavotto」要把上游三十来条字符串抄一份，
; 升级 CLI 时必然漂。就地 LangString 更小也更难错。
; NSIS 允许先引用后定义（上游自己的 $(alreadyInstalled) 就在前面用着）。
; **新增 nsis.languages 时必须在这里补齐对应语言**，否则 NSIS 只给一条
; 警告然后把空字符串顶上去——安装器照样打得出来，只是完成页没字。
; tests/test_nsis_template.py 拿 tauri.conf.json 的语言表逐个对。
!ifdef LANG_ENGLISH
  LangString preparingTavotto  ${LANG_ENGLISH} "Preparing ${PRODUCTNAME}"
  LangString installingTavotto ${LANG_ENGLISH} "Installing ${PRODUCTNAME}"
  LangString finishTitle       ${LANG_ENGLISH} "${PRODUCTNAME} is ready"
  LangString finishText        ${LANG_ENGLISH} "${PRODUCTNAME} has been installed on this computer."
  LangString openTavotto       ${LANG_ENGLISH} "Open ${PRODUCTNAME}"
  LangString registeringTavotto ${LANG_ENGLISH} "Registering the ${PRODUCTNAME} command line"
  LangString disconnectingEditors ${LANG_ENGLISH} "Disconnecting AI editors"
  LangString editorUsingTavotto ${LANG_ENGLISH} "An AI editor is using ${PRODUCTNAME}. Close the AI editor first, then click OK to continue the installation."
  LangString installDirText    ${LANG_ENGLISH} "${PRODUCTNAME} will be installed in the folder below. To use a different folder, click Browse."
  LangString installDirNotWritable ${LANG_ENGLISH} "This folder can't be written to without administrator rights. Choose a folder in your user profile or on another drive."
!endif
!ifdef LANG_SIMPCHINESE
  LangString preparingTavotto  ${LANG_SIMPCHINESE} "正在准备 ${PRODUCTNAME}"
  LangString installingTavotto ${LANG_SIMPCHINESE} "正在安装 ${PRODUCTNAME}"
  LangString finishTitle       ${LANG_SIMPCHINESE} "${PRODUCTNAME} 已安装完成"
  LangString finishText        ${LANG_SIMPCHINESE} "${PRODUCTNAME} 已经装到这台电脑上。"
  LangString openTavotto       ${LANG_SIMPCHINESE} "打开 ${PRODUCTNAME}"
  LangString registeringTavotto ${LANG_SIMPCHINESE} "正在登记 ${PRODUCTNAME} 命令行入口"
  LangString disconnectingEditors ${LANG_SIMPCHINESE} "正在断开与 AI 编辑器的连接"
  LangString editorUsingTavotto ${LANG_SIMPCHINESE} "AI 编辑器正在使用 ${PRODUCTNAME}，请先关闭 AI 编辑器，再点击「确定」继续安装。"
  LangString installDirText    ${LANG_SIMPCHINESE} "${PRODUCTNAME} 将安装到下面这个文件夹。要换位置，请点「浏览」。"
  LangString installDirNotWritable ${LANG_SIMPCHINESE} "没有管理员权限写不进这个文件夹。请换一个用户目录下或其他磁盘上的位置。"
!endif

Function .onInit
  ${GetOptions} $CMDLINE "/P" $PassiveMode
  ${IfNot} ${Errors}
    StrCpy $PassiveMode 1
  ${EndIf}

  ${GetOptions} $CMDLINE "/NS" $NoShortcutMode
  ${IfNot} ${Errors}
    StrCpy $NoShortcutMode 1
  ${EndIf}

  ${GetOptions} $CMDLINE "/UPDATE" $UpdateMode
  ${IfNot} ${Errors}
    StrCpy $UpdateMode 1
  ${EndIf}

  !if "${DISPLAYLANGUAGESELECTOR}" == "true"
    !insertmacro MUI_LANGDLL_DISPLAY
  !endif

  !insertmacro SetContext

  ; TAVOTTO PATCH: 必须在这里记，不能等到目录页的 PRE 再读——重装页
  ; （PageLeaveReinstall）可能已经先把旧版卸掉了，那时注册表是空的，
  ; 覆盖安装会被误当成首次安装而弹出目录页。判据用卸载项而不是
  ; MANUPRODUCTKEY：后者在普通卸载后仍留着（只有勾了删除数据才清），
  ; 它回答的是「以前装在哪儿」，不是「现在装着没有」。
  ReadRegStr $ExistingInstall SHCTX "${UNINSTKEY}" "UninstallString"

  ${If} $INSTDIR == "${PLACEHOLDER_INSTALL_DIR}"
    ; Set default install location
    !if "${INSTALLMODE}" == "perMachine"
      ${If} ${RunningX64}
        !if "${ARCH}" == "x64"
          StrCpy $INSTDIR "$PROGRAMFILES64\${PRODUCTNAME}"
        !else if "${ARCH}" == "arm64"
          StrCpy $INSTDIR "$PROGRAMFILES64\${PRODUCTNAME}"
        !else
          StrCpy $INSTDIR "$PROGRAMFILES\${PRODUCTNAME}"
        !endif
      ${Else}
        StrCpy $INSTDIR "$PROGRAMFILES\${PRODUCTNAME}"
      ${EndIf}
    !else if "${INSTALLMODE}" == "currentUser"
      StrCpy $INSTDIR "$LOCALAPPDATA\${PRODUCTNAME}"
    !endif

    Call RestorePreviousInstallLocation
  ${EndIf}


  !if "${INSTALLMODE}" == "both"
    !insertmacro MULTIUSER_INIT
  !endif
FunctionEnd


Section EarlyChecks
  ; TAVOTTO PATCH: 状态行说实话——这一档在做降级判断，还没开始装
  DetailPrint "$(preparingTavotto)"

  ; Abort silent installer if downgrades is disabled
  !if "${ALLOWDOWNGRADES}" == "false"
  ${If} ${Silent}
    ; If downgrading
    ${If} $R0 = -1
      System::Call 'kernel32::AttachConsole(i -1)i.r0'
      ${If} $0 <> 0
        System::Call 'kernel32::GetStdHandle(i -11)i.r0'
        System::call 'kernel32::SetConsoleTextAttribute(i r0, i 0x0004)' ; set red color
        FileWrite $0 "$(silentDowngrades)"
      ${EndIf}
      Abort
    ${EndIf}
  ${EndIf}
  !endif

SectionEnd

Section WebView2
  ; Check if Webview2 is already installed and skip this section
  ${If} ${RunningX64}
    ReadRegStr $4 HKLM "SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\${WEBVIEW2APPGUID}" "pv"
  ${Else}
    ReadRegStr $4 HKLM "SOFTWARE\Microsoft\EdgeUpdate\Clients\${WEBVIEW2APPGUID}" "pv"
  ${EndIf}
  ${If} $4 == ""
    ReadRegStr $4 HKCU "SOFTWARE\Microsoft\EdgeUpdate\Clients\${WEBVIEW2APPGUID}" "pv"
  ${EndIf}

  ${If} $4 == ""
    ; Webview2 installation
    ;
    ; Skip if updating
    ${If} $UpdateMode <> 1
      !if "${INSTALLWEBVIEW2MODE}" == "downloadBootstrapper"
        Delete "$TEMP\MicrosoftEdgeWebview2Setup.exe"
        DetailPrint "$(webview2Downloading)"
        NSISdl::download "https://go.microsoft.com/fwlink/p/?LinkId=2124703" "$TEMP\MicrosoftEdgeWebview2Setup.exe"
        Pop $0
        ${If} $0 == "success"
          DetailPrint "$(webview2DownloadSuccess)"
        ${Else}
          DetailPrint "$(webview2DownloadError)"
          Abort "$(webview2AbortError)"
        ${EndIf}
        StrCpy $6 "$TEMP\MicrosoftEdgeWebview2Setup.exe"
        Goto install_webview2
      !endif

      !if "${INSTALLWEBVIEW2MODE}" == "embedBootstrapper"
        Delete "$TEMP\MicrosoftEdgeWebview2Setup.exe"
        File "/oname=$TEMP\MicrosoftEdgeWebview2Setup.exe" "${WEBVIEW2BOOTSTRAPPERPATH}"
        DetailPrint "$(installingWebview2)"
        StrCpy $6 "$TEMP\MicrosoftEdgeWebview2Setup.exe"
        Goto install_webview2
      !endif

      !if "${INSTALLWEBVIEW2MODE}" == "offlineInstaller"
        Delete "$TEMP\MicrosoftEdgeWebView2RuntimeInstaller.exe"
        File "/oname=$TEMP\MicrosoftEdgeWebView2RuntimeInstaller.exe" "${WEBVIEW2INSTALLERPATH}"
        DetailPrint "$(installingWebview2)"
        StrCpy $6 "$TEMP\MicrosoftEdgeWebView2RuntimeInstaller.exe"
        Goto install_webview2
      !endif

      Goto webview2_done

      install_webview2:
        DetailPrint "$(installingWebview2)"
        ; $6 holds the path to the webview2 installer
        ExecWait "$6 ${WEBVIEW2INSTALLERARGS} /install" $1
        ${If} $1 = 0
          DetailPrint "$(webview2InstallSuccess)"
        ${Else}
          DetailPrint "$(webview2InstallError)"
          Abort "$(webview2AbortError)"
        ${EndIf}
      webview2_done:
    ${EndIf}
  ${Else}
    !if "${MINIMUMWEBVIEW2VERSION}" != ""
      ${VersionCompare} "${MINIMUMWEBVIEW2VERSION}" "$4" $R0
      ${If} $R0 = 1
        update_webview:
          DetailPrint "$(installingWebview2)"
          ${If} ${RunningX64}
            ReadRegStr $R1 HKLM "SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate" "path"
          ${Else}
            ReadRegStr $R1 HKLM "SOFTWARE\Microsoft\EdgeUpdate" "path"
          ${EndIf}
          ${If} $R1 == ""
            ReadRegStr $R1 HKCU "SOFTWARE\Microsoft\EdgeUpdate" "path"
          ${EndIf}
          ${If} $R1 != ""
            ; Chromium updater docs: https://source.chromium.org/chromium/chromium/src/+/main:docs/updater/user_manual.md
            ; Modified from "HKEY_LOCAL_MACHINE\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\Microsoft EdgeWebView\ModifyPath"
            ExecWait `"$R1" /install appguid=${WEBVIEW2APPGUID}&needsadmin=true` $1
            ${If} $1 = 0
              DetailPrint "$(webview2InstallSuccess)"
            ${Else}
              MessageBox MB_ICONEXCLAMATION|MB_ABORTRETRYIGNORE "$(webview2InstallError)" IDIGNORE ignore IDRETRY update_webview
              Quit
              ignore:
            ${EndIf}
          ${EndIf}
      ${EndIf}
    !endif
  ${EndIf}
SectionEnd

Section Install
  ; TAVOTTO PATCH: 进度条上方那行只说人话。
  ; 展开文件时 NSIS 默认把每个文件名刷上去（Extract: python313.dll…），
  ; 内置渲染 runtime 有几千个文件，那一行会疯狂闪。listonly 让这些只进
  ; 日志（诊断照旧留着，只是 nevershow 不给用户看），状态行停在
  ; 「正在安装 Tavotto」；复制完再还原 both，后面的 DetailPrint 两边都进。
  DetailPrint "$(installingTavotto)"
  SetDetailsPrint listonly

  SetOutPath $INSTDIR

  !ifmacrodef NSIS_HOOK_PREINSTALL
    !insertmacro NSIS_HOOK_PREINSTALL
  !endif

  !insertmacro CheckIfAppIsRunning "${MAINBINARYNAME}.exe" "${PRODUCTNAME}"
  !insertmacro CloseEditorConnections 1 ; TAVOTTO PATCH

  ; TAVOTTO PATCH: an immediate reopen can see the shell before its resources.
  ; Exclusive CREATE_NEW. Never truncate or remove an existing path. Windows
  ; drops our temporary file on handle close, also if setup exits prematurely.
  System::Call 'kernel32::CreateFileW(w "$INSTDIR\.tavotto-installing", i 0x40000000, i 0, p 0, i 1, i 0x04200100, p 0) p .s'
  Pop $InstallGuard

  ; TAVOTTO PATCH: 差异更新的小安装程序走这一支，完整安装走 !else（ADR 0258）
  !ifdef TAVOTTO_SWAP
  StrCpy $SwapDir "$INSTDIR\.tu"
  ${If} ${FileExists} "$SwapDir\ready"
    ; 改名成 swapping 才算动手：之后被中断，壳下次启动会再运行本程序。重跑从任何一步都接得上
    !insertmacro SwapMove "$SwapDir\ready" "$SwapDir\swapping"
  ${EndIf}
  ${IfNot} ${FileExists} "$SwapDir\swapping"
    ; 没有核对好的还原结果：什么都不动
    SetErrorLevel 21
    Call .onInstSuccess
    Quit
  ${EndIf}
  !insertmacro SwapHold 1
  CreateDirectory "$INSTDIR\sidecar"
  CreateDirectory "$SwapDir\old"
  ${If} ${FileExists} "$SwapDir\new\sidecar\Tavotto\*.*"
    ${If} ${FileExists} "$INSTDIR\sidecar\Tavotto\*.*"
      ; 里面有任何文件被占用，这一步就失败，此时什么都没动
      !insertmacro SwapMove "$INSTDIR\sidecar\Tavotto" "$SwapDir\old\engine"
      ${If} $SwapOk = 0
        !insertmacro SwapGiveUp 22
      ${EndIf}
    ${EndIf}
    !insertmacro SwapHold 2
    !insertmacro SwapMove "$SwapDir\new\sidecar\Tavotto" "$INSTDIR\sidecar\Tavotto"
    ${If} $SwapOk = 0
      !insertmacro SwapMove "$SwapDir\old\engine" "$INSTDIR\sidecar\Tavotto"
      ${If} $SwapOk <> 0
        !insertmacro SwapGiveUp 23
      ${EndIf}
      ; 退也退不回去：留着 swapping，下次启动接着装
      SetErrorLevel 25
      Quit
    ${EndIf}
  ${EndIf}
  !insertmacro SwapHold 3
  ${If} ${FileExists} "$SwapDir\new\${MAINBINARYNAME}.exe"
    !insertmacro SwapMove "$SwapDir\new\${MAINBINARYNAME}.exe" "$INSTDIR\${MAINBINARYNAME}.exe"
    ${If} $SwapOk = 0
      ; 主程序换不了：把引擎目录也退回去，不留一新一旧
      !insertmacro SwapMove "$INSTDIR\sidecar\Tavotto" "$SwapDir\new\sidecar\Tavotto"
      ${If} $SwapOk <> 0
        !insertmacro SwapMove "$SwapDir\old\engine" "$INSTDIR\sidecar\Tavotto"
        ${If} $SwapOk <> 0
          !insertmacro SwapGiveUp 24
        ${EndIf}
      ${EndIf}
      SetErrorLevel 25
      Quit
    ${EndIf}
  ${EndIf}
  !insertmacro SwapHold 4
  !insertmacro SwapMove "$SwapDir\new\LICENSE.txt" "$INSTDIR\LICENSE.txt"
  !insertmacro SwapMove "$SwapDir\new\THIRD_PARTY_NOTICES.txt" "$INSTDIR\THIRD_PARTY_NOTICES.txt"
  !else
  ; 完整安装作废没做完的差异更新：留着它，壳下次启动会「接着装」那一版，把刚装好的新版换回去
  RMDir /r "$INSTDIR\.tu"
  ; TAVOTTO PATCH END

  ; Copy main executable
  File "${MAINBINARYSRCPATH}"

  ; Copy resources
  {{#each resources_dirs}}
    CreateDirectory "$INSTDIR\\{{this}}"
  {{/each}}
  {{#each resources}}
    File /a "/oname={{this.[1]}}" "{{no-escape @key}}"
  {{/each}}

  ; TAVOTTO PATCH: 清掉 1.0.0 / 1.0.1 装在安装根的旧许可证全文 `LICENSE`（TVM-VCKA）。
  ; 默认按用户安装时安装根同时是数据目录，NTFS 不分大小写，这个文件会占住授权目录 `license\`。
  ; 正常升级时旧卸载器的资源清单已经删过它；这里兜住「选了不卸载直接覆盖装」与旧卸载器没跑成的情形。
  ; `Delete` 只删文件、碰到同名目录（用户的 `license\`）什么都不做，也不会碰 `pro-license\`；
  ; 新的 `LICENSE.txt` 是另一个名字，不受影响。
  Delete "$INSTDIR\LICENSE"
  ; TAVOTTO PATCH END ----------------------------------------------------

  ; Copy external binaries
  {{#each binaries}}
    File /a "/oname={{this}}" "{{no-escape @key}}"
  {{/each}}
  !endif

  ${If} $InstallGuard != -1
    Push $InstallGuard
    System::Call 'kernel32::CloseHandle(p s)'
  ${EndIf}
  ; TAVOTTO PATCH END

  ; TAVOTTO PATCH: 文件展开完毕，状态行交还给后面的 DetailPrint
  SetDetailsPrint both

  ; Create file associations
  {{#each file_associations as |association| ~}}
    {{#each association.ext as |ext| ~}}
       !insertmacro APP_ASSOCIATE "{{ext}}" "{{or association.name ext}}" "{{association-description association.description ext}}" "$INSTDIR\${MAINBINARYNAME}.exe,0" "Open with ${PRODUCTNAME}" "$INSTDIR\${MAINBINARYNAME}.exe $\"%1$\""
    {{/each}}
  {{/each}}

  ; TAVOTTO PATCH: 注册 tavotto:// 链接协议（ADR 0242，官网「在 Tavotto 中激活」）。不用 tauri-plugin-deep-link：
  ; 取链接靠单实例 argv 转发（macOS 靠 RunEvent::Opened），这里只需要把协议指到本次安装的可执行文件。
  ; 每次安装 / 覆盖安装 / 应用内更新都重写，安装目录变了也跟着变；卸载段只在它仍指向本安装目录时才删。
  ; 只有正式版注册（ADR 0234）：两版授权共用，链接始终交给正式版；测试版写了就把正式版的注册抢走了。
  !ifdef TAVOTTO_STABLE
  WriteRegStr SHCTX "Software\Classes\tavotto" "URL Protocol" ""
  WriteRegStr SHCTX "Software\Classes\tavotto" "" "URL:${BUNDLEID} protocol"
  WriteRegStr SHCTX "Software\Classes\tavotto\DefaultIcon" "" "$\"$INSTDIR\${MAINBINARYNAME}.exe$\",0"
  WriteRegStr SHCTX "Software\Classes\tavotto\shell\open\command" "" "$\"$INSTDIR\${MAINBINARYNAME}.exe$\" $\"%1$\""
  !endif

  ; Register deep links
  {{#each deep_link_protocols as |protocol| ~}}
    WriteRegStr SHCTX "Software\Classes\\{{protocol}}" "URL Protocol" ""
    WriteRegStr SHCTX "Software\Classes\\{{protocol}}" "" "URL:${BUNDLEID} protocol"
    WriteRegStr SHCTX "Software\Classes\\{{protocol}}\DefaultIcon" "" "$\"$INSTDIR\${MAINBINARYNAME}.exe$\",0"
    WriteRegStr SHCTX "Software\Classes\\{{protocol}}\shell\open\command" "" "$\"$INSTDIR\${MAINBINARYNAME}.exe$\" $\"%1$\""
  {{/each}}

  ; Create uninstaller
  WriteUninstaller "$INSTDIR\uninstall.exe"

  ; Save $INSTDIR in registry for future installations
  WriteRegStr SHCTX "${MANUPRODUCTKEY}" "" $INSTDIR

  ; TAVOTTO PATCH: 静默安装没有进度页，在这里记安装语言
  !insertmacro SaveInstallerLanguageIfUnset

  !if "${INSTALLMODE}" == "both"
    ; Save install mode to be selected by default for the next installation such as updating
    ; or when uninstalling
    WriteRegStr SHCTX "${UNINSTKEY}" $MultiUser.InstallMode 1
  !endif

  ; Remove old main binary if it doesn't match new main binary name
  ReadRegStr $OldMainBinaryName SHCTX "${UNINSTKEY}" "MainBinaryName"
  ${If} $OldMainBinaryName != ""
  ${AndIf} $OldMainBinaryName != "${MAINBINARYNAME}.exe"
    Delete "$INSTDIR\$OldMainBinaryName"
  ${EndIf}

  ; Save current MAINBINARYNAME for future updates
  WriteRegStr SHCTX "${UNINSTKEY}" "MainBinaryName" "${MAINBINARYNAME}.exe"

  ; Registry information for add/remove programs
  WriteRegStr SHCTX "${UNINSTKEY}" "DisplayName" "${PRODUCTNAME}"
  WriteRegStr SHCTX "${UNINSTKEY}" "DisplayIcon" "$\"$INSTDIR\${MAINBINARYNAME}.exe$\""
  WriteRegStr SHCTX "${UNINSTKEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr SHCTX "${UNINSTKEY}" "Publisher" "${MANUFACTURER}"
  WriteRegStr SHCTX "${UNINSTKEY}" "InstallLocation" "$\"$INSTDIR$\""
  WriteRegStr SHCTX "${UNINSTKEY}" "UninstallString" "$\"$INSTDIR\uninstall.exe$\""
  WriteRegDWORD SHCTX "${UNINSTKEY}" "NoModify" "1"
  WriteRegDWORD SHCTX "${UNINSTKEY}" "NoRepair" "1"

  ${GetSize} "$INSTDIR" "/M=uninstall.exe /S=0K /G=0" $0 $1 $2
  IntOp $0 $0 + ${ESTIMATEDSIZE}
  IntFmt $0 "0x%08X" $0
  WriteRegDWORD SHCTX "${UNINSTKEY}" "EstimatedSize" "$0"

  !if "${HOMEPAGE}" != ""
    WriteRegStr SHCTX "${UNINSTKEY}" "URLInfoAbout" "${HOMEPAGE}"
    WriteRegStr SHCTX "${UNINSTKEY}" "URLUpdateInfo" "${HOMEPAGE}"
    WriteRegStr SHCTX "${UNINSTKEY}" "HelpLink" "${HOMEPAGE}"
  !endif

  ; Create start menu shortcut
  !insertmacro MUI_STARTMENU_WRITE_BEGIN Application
    Call CreateOrUpdateStartMenuShortcut
  !insertmacro MUI_STARTMENU_WRITE_END

  ; TAVOTTO PATCH: 桌面快捷方式改为无条件创建。
  ; 上游只在静默/被动安装时建，GUI 安装靠完成页那个伪 README 复选框——
  ; 而它**默认就是勾上的**，所以「装完桌面上有 Tavotto」一直是既有默认
  ; 行为。完成页不再提供这个选择，就把同一件事收进这里，三种安装方式
  ; 一致。/NS（不建快捷方式）与 /UPDATE（升级不动用户已有快捷方式）的
  ; 豁免在 CreateOrUpdateDesktopShortcut 内部，语义一个字没改。
  Call CreateOrUpdateDesktopShortcut

  ; TAVOTTO PATCH: 登记安装清单，让外部程序发现得了这台机器上的 CLI ------
  ; 只写卸载注册表**不等于** Codex 能找到 Tavotto：插件不读卸载信息，也不该
  ; 只靠注册表（企业策略能锁掉它）。这里跑一次装进来的 console 版 CLI，由它
  ; 把自己的绝对路径写进用户配置目录的 install.json——顺带就是一次**无 GUI
  ; 的装后健康检查**：这条命令跑不通，等于这个包发出去也只会表现为
  ; 「Codex 找不到 Tavotto」。
  ;
  ; · 路径与 tauri.conf.json 的 bundle.resources（"../dist/Tavotto":
  ;   "sidecar/Tavotto"）同源，改那份映射要同步这里（tests/test_nsis_template.py
  ;   的 test_install_manifest_is_registered_from_the_bundled_cli 看护）。
  ; · nsExec 不弹窗口、不闪黑框；/TIMEOUT 保证冷启动异常时不会把安装器挂住。
  ; · **失败绝不中断安装**：清单只是快路径，已知安装位置那条腿还在。
  SetDetailsPrint both
  DetailPrint "$(registeringTavotto)"
  StrCpy $R8 "$INSTDIR\sidecar\Tavotto\tavotto-cli.exe"
  ${If} ${FileExists} "$R8"
    nsExec::ExecToStack /TIMEOUT=60000 '"$R8" doctor --json --write-manifest'
    Pop $R9
    Pop $R7
    ${If} $R9 != 0
      DetailPrint "tavotto-cli doctor 未通过（$R9）: $R7"
    ${EndIf}
  ${Else}
    DetailPrint "未找到 $R8：外部程序将改用已知安装位置发现 Tavotto"
  ${EndIf}
  ; TAVOTTO PATCH END ----------------------------------------------------

  !ifmacrodef NSIS_HOOK_POSTINSTALL
    !insertmacro NSIS_HOOK_POSTINSTALL
  !endif

  ; TAVOTTO PATCH: 差异更新全部做完才清暂存。先删大目录、再删记号：中途被打断，下次启动重跑一遍即可
  !ifdef TAVOTTO_SWAP
    !insertmacro SwapHold 5
    RMDir /r "$SwapDir\old"
    RMDir /r "$SwapDir\new"
    Delete "$SwapDir\swapping"
    RMDir /r "$SwapDir"
  !endif
  ; TAVOTTO PATCH END

  ; Auto close this page for passive mode
  ${If} $PassiveMode = 1
    SetAutoClose true
  ${EndIf}
SectionEnd

Function .onInstSuccess
  ; Check for `/R` flag only in silent and passive installers because
  ; GUI installer has a toggle for the user to (re)start the app
  ${If} $PassiveMode = 1
  ${OrIf} ${Silent}
    ${GetOptions} $CMDLINE "/R" $R0
    ${IfNot} ${Errors}
      ; 应用内更新「退出时安装」（ADR 0121 §八）：用户已经退出了，装完不再把应用拉起来。
      ; 插件在 passive 下总带 /R、参数又在 check 时就定死，所以由壳在退出前设这个环境变量
      ; （ShellExecuteW 起的安装器继承它，app_update::install_ready_on_exit）；「现在重启」不设，照旧重启。
      ReadEnvStr $R1 TAVOTTO_UPDATE_NO_RELAUNCH
      ${If} $R1 != "1"
        ${GetOptions} $CMDLINE "/ARGS" $R0
        nsis_tauri_utils::RunAsUser "$INSTDIR\${MAINBINARYNAME}.exe" "$R0"
      ${EndIf}
    ${EndIf}
  ${EndIf}
FunctionEnd

Function un.onInit
  !insertmacro SetContext

  !if "${INSTALLMODE}" == "both"
    !insertmacro MULTIUSER_UNINIT
  !endif

  !insertmacro MUI_UNGETLANGUAGE

  ${GetOptions} $CMDLINE "/P" $PassiveMode
  ${IfNot} ${Errors}
    StrCpy $PassiveMode 1
  ${EndIf}

  ${GetOptions} $CMDLINE "/UPDATE" $UpdateMode
  ${IfNot} ${Errors}
    StrCpy $UpdateMode 1
  ${EndIf}

  ; TAVOTTO PATCH: 见 Section Uninstall 的「断开 AI 编辑器」
  ${GetOptions} $CMDLINE "/KEEPHOSTS" $KeepHosts
  ${IfNot} ${Errors}
    StrCpy $KeepHosts 1
  ${EndIf}
FunctionEnd

Section Uninstall

  !ifmacrodef NSIS_HOOK_PREUNINSTALL
    !insertmacro NSIS_HOOK_PREUNINSTALL
  !endif

  !insertmacro CheckIfAppIsRunning "${MAINBINARYNAME}.exe" "${PRODUCTNAME}"
  !insertmacro CloseEditorConnections 0 ; TAVOTTO PATCH: 卸载已由用户确认，不再问

  ; TAVOTTO PATCH: 断开 AI 编辑器（ADR 0237）--------------------------------
  ; 编辑器配置里写着 tavotto-cli.exe 的绝对路径，文件删了它们每次启动都会报错。只有**真卸载**才断开：
  ; 应用内更新（/UPDATE）与「先卸旧版再装新版」（/KEEPHOSTS）都不断。必须排在清安装清单之前：
  ; Codex 插件归不归这一份，是看清单判的。撤哪些条目只在 engine/hostconnect.py；失败、超时都不影响卸载。
  ${If} $UpdateMode <> 1
  ${AndIf} $KeepHosts <> 1
    StrCpy $R8 "$INSTDIR\sidecar\Tavotto\tavotto-cli.exe"
    ${If} ${FileExists} "$R8"
      DetailPrint "$(disconnectingEditors)"
      nsExec::ExecToStack /TIMEOUT=60000 '"$R8" hosts disconnect-all --json'
      Pop $R9
      Pop $R7
    ${EndIf}
  ${EndIf}
  ; TAVOTTO PATCH END ----------------------------------------------------

  ; TAVOTTO PATCH: 先清安装清单，再删文件 --------------------------------
  ; 顺序不能换：清单是那个 CLI 自己删的，文件删完就没人删得掉了。留下一份
  ; 指向已卸载路径的清单，外部程序会拿着一条不存在的路径去 spawn——报出来
  ; 的错是「执行不了」而不是「没装」。（读的一方也会核实路径还在，这里是
  ; 第一道。）升级时卸载器先跑、安装段随后重写，两边都对。
  StrCpy $R8 "$INSTDIR\sidecar\Tavotto\tavotto-cli.exe"
  ${If} ${FileExists} "$R8"
    nsExec::ExecToStack /TIMEOUT=60000 '"$R8" doctor --json --remove-manifest'
    Pop $R9
    Pop $R7
  ${EndIf}
  ; TAVOTTO PATCH END ----------------------------------------------------

  ; TAVOTTO PATCH: 卸载记号（卸载后重装 → 当新手，ADR 0136 修订 2026-10-21）--
  ; 卸载默认不删 EBWebView（前端 localStorage 里记着「教程已完成」）和配置目录，
  ; 重装后用户会被当成老手。这里在配置目录（与 engine/config.py 的 Windows
  ; config_dir() 同址：%APPDATA%\<应用名>，测试版是 Tavotto Beta）留一个记号，下次启动后端告诉前端、前端
  ; 把 onboarding 迁回新手态后 ack 删除。应用内更新以 /UPDATE 跑本卸载器
  ; （$UpdateMode = 1）——更新不是重装，不写。写不出来不影响卸载（静默忽略）。
  ${If} $UpdateMode <> 1
    SetShellVarContext current
    CreateDirectory "$APPDATA\${PRODUCTNAME}"
    ClearErrors
    FileOpen $R9 "$APPDATA\${PRODUCTNAME}\reinstall-marker" w
    ${IfNot} ${Errors}
      FileWrite $R9 "uninstalled"
      FileClose $R9
    ${EndIf}
  ${EndIf}
  ; TAVOTTO PATCH END ----------------------------------------------------

  ; TAVOTTO PATCH: 差异更新的暂存（ADR 0258）
  RMDir /r "$INSTDIR\.tu"
  RMDir /r "$INSTDIR\.tu.old"

  ; Delete the app directory and its content from disk
  ; Copy main executable
  Delete "$INSTDIR\${MAINBINARYNAME}.exe"

  ; Delete resources
  {{#each resources}}
    Delete "$INSTDIR\\{{this.[1]}}"
  {{/each}}

  ; Delete external binaries
  {{#each binaries}}
    Delete "$INSTDIR\\{{this}}"
  {{/each}}

  ; Delete app associations
  {{#each file_associations as |association| ~}}
    {{#each association.ext as |ext| ~}}
      !insertmacro APP_UNASSOCIATE "{{ext}}" "{{or association.name ext}}"
    {{/each}}
  {{/each}}

  ; TAVOTTO PATCH: 删 tavotto:// 协议（只在它仍指向本安装目录时；别的安装接管了就不动）
  ReadRegStr $R7 SHCTX "Software\Classes\tavotto\shell\open\command" ""
  ${If} $R7 == "$\"$INSTDIR\${MAINBINARYNAME}.exe$\" $\"%1$\""
    DeleteRegKey SHCTX "Software\Classes\tavotto"
  ${EndIf}

  ; Delete deep links
  {{#each deep_link_protocols as |protocol| ~}}
    ReadRegStr $R7 SHCTX "Software\Classes\\{{protocol}}\shell\open\command" ""
    ${If} $R7 == "$\"$INSTDIR\${MAINBINARYNAME}.exe$\" $\"%1$\""
      DeleteRegKey SHCTX "Software\Classes\\{{protocol}}"
    ${EndIf}
  {{/each}}


  ; Delete uninstaller
  Delete "$INSTDIR\uninstall.exe"

  {{#each resources_ancestors}}
  RMDir /REBOOTOK "$INSTDIR\\{{this}}"
  {{/each}}
  RMDir "$INSTDIR"

  ; Remove shortcuts if not updating
  ${If} $UpdateMode <> 1
    !insertmacro DeleteAppUserModelId

    ; Remove start menu shortcut
    !insertmacro MUI_STARTMENU_GETFOLDER Application $AppStartMenuFolder
    !insertmacro IsShortcutTarget "$SMPROGRAMS\$AppStartMenuFolder\${PRODUCTNAME}.lnk" "$INSTDIR\${MAINBINARYNAME}.exe"
    Pop $0
    ${If} $0 = 1
      !insertmacro UnpinShortcut "$SMPROGRAMS\$AppStartMenuFolder\${PRODUCTNAME}.lnk"
      Delete "$SMPROGRAMS\$AppStartMenuFolder\${PRODUCTNAME}.lnk"
      RMDir "$SMPROGRAMS\$AppStartMenuFolder"
    ${EndIf}
    !insertmacro IsShortcutTarget "$SMPROGRAMS\${PRODUCTNAME}.lnk" "$INSTDIR\${MAINBINARYNAME}.exe"
    Pop $0
    ${If} $0 = 1
      !insertmacro UnpinShortcut "$SMPROGRAMS\${PRODUCTNAME}.lnk"
      Delete "$SMPROGRAMS\${PRODUCTNAME}.lnk"
    ${EndIf}

    ; Remove desktop shortcuts
    !insertmacro IsShortcutTarget "$DESKTOP\${PRODUCTNAME}.lnk" "$INSTDIR\${MAINBINARYNAME}.exe"
    Pop $0
    ${If} $0 = 1
      !insertmacro UnpinShortcut "$DESKTOP\${PRODUCTNAME}.lnk"
      Delete "$DESKTOP\${PRODUCTNAME}.lnk"
    ${EndIf}
  ${EndIf}

  ; Remove registry information for add/remove programs
  !if "${INSTALLMODE}" == "both"
    DeleteRegKey SHCTX "${UNINSTKEY}"
  !else if "${INSTALLMODE}" == "perMachine"
    DeleteRegKey HKLM "${UNINSTKEY}"
  !else
    DeleteRegKey HKCU "${UNINSTKEY}"
  !endif

  ; Removes the Autostart entry for ${PRODUCTNAME} from the HKCU Run key if it exists.
  ; This ensures the program does not launch automatically after uninstallation if it exists.
  ; If it doesn't exist, it does nothing.
  ; We do this when not updating (to preserve the registry value on updates)
  ${If} $UpdateMode <> 1
    DeleteRegValue HKCU "Software\Microsoft\Windows\CurrentVersion\Run" "${PRODUCTNAME}"
  ${EndIf}

  ; Delete app data if the checkbox is selected
  ; and if not updating
  ${If} $DeleteAppDataCheckboxState = 1
  ${AndIf} $UpdateMode <> 1
    ; Clear the install location $INSTDIR from registry
    DeleteRegKey SHCTX "${MANUPRODUCTKEY}"
    DeleteRegKey /ifempty SHCTX "${MANUKEY}"

    ; Clear the install language from registry
    DeleteRegValue HKCU "${MANUPRODUCTKEY}" "Installer Language"
    DeleteRegKey /ifempty HKCU "${MANUPRODUCTKEY}"
    DeleteRegKey /ifempty HKCU "${MANUKEY}"

    SetShellVarContext current
    RmDir /r "$APPDATA\${BUNDLEID}"
    RmDir /r "$LOCALAPPDATA\${BUNDLEID}"
  ${EndIf}

  !ifmacrodef NSIS_HOOK_POSTUNINSTALL
    !insertmacro NSIS_HOOK_POSTUNINSTALL
  !endif

  ; Auto close if passive mode or updating
  ${If} $PassiveMode = 1
  ${OrIf} $UpdateMode = 1
    SetAutoClose true
  ${EndIf}
SectionEnd

Function RestorePreviousInstallLocation
  ReadRegStr $4 SHCTX "${MANUPRODUCTKEY}" ""
  StrCmp $4 "" +2 0
    StrCpy $INSTDIR $4
FunctionEnd

Function Skip
  Abort
FunctionEnd

Function SkipIfPassive
  ${IfThen} $PassiveMode = 1  ${|} Abort ${|}
FunctionEnd

; TAVOTTO PATCH: 目录页的 PRE。只有「首次、交互式」安装才问装到哪儿。
Function SkipDirectoryIfInstalled
  ${IfThen} $PassiveMode = 1 ${|} Abort ${|}
  ${IfThen} $UpdateMode = 1 ${|} Abort ${|}
  ${IfThen} $ExistingInstall != "" ${|} Abort ${|}
FunctionEnd

; TAVOTTO PATCH: 目录页的 SHOW。按钮写「安装」（理由见「5. Choose install directory」）。
Function DirectoryShow
  GetDlgItem $0 $HWNDPARENT 1
  SendMessage $0 ${WM_SETTEXT} 0 "STR:$(^InstallBtn)"
FunctionEnd

; TAVOTTO PATCH: 目录页的 LEAVE。在这一屏就验「装得进去」，而不是等解压失败。
; 判据就是安装本身要做的两件事：建出 $INSTDIR、在里面写文件。**不**去问
; 「最近的祖先目录能不能写」——那需要先判断哪一层存在，而一层目录只要列不出
; 内容（ACL 拒了 SYNCHRONIZE / FILE_LIST_DIRECTORY），IfFileExists 就当它不存在，
; 往上找到的可写祖先会替目标目录作证。2026-09-24 真机实测：对 Deny 写的目录
; 选它下面的子目录，旧写法放行了，装到解压 Tavotto.exe 才报错。
; 离开本页即开始安装（后面只有恒被跳过的开始菜单页与进度页），所以先建目录
; 不会在「取消」时留下空目录。被拒时只收拾本函数刚建的那一层：是否原本存在
; 用 GetFileAttributesW 判（只看属性，不列内容），RMDir 不带 /r，非空绝不删。
; 在 LEAVE 里 Abort = 留在本页让用户重选，不是中止安装。
Function DirectoryLeave
  StrCpy $R6 0
  System::Call 'kernel32::GetFileAttributesW(w "$INSTDIR") i .R5'
  ${IfThen} $R5 = -1 ${|} StrCpy $R6 1 ${|}
  ClearErrors
  CreateDirectory "$INSTDIR"
  IfErrors dir_not_writable
  ; 写探针不用固定文件名（#533）：`FileOpen … w` 会先截断、随后 Delete 删掉
  ; 用户目录里恰好同名的已有文件。GetTempFileName 在 $INSTDIR 里新建一个
  ; 不撞名的空文件（Win32 GetTempFileName + CREATE_NEW，建不出来置错误标志），
  ; 这一步本身就是写权限探测；Delete 只删它刚返回的那一个路径。它要求目录
  ; 已存在，所以放在 CreateDirectory 之后。
  GetTempFileName $R7 "$INSTDIR"
  IfErrors dir_not_writable
  Delete "$R7"
  Return
  dir_not_writable:
  ${IfThen} $R6 = 1 ${|} RMDir "$INSTDIR" ${|}
  MessageBox MB_OK|MB_ICONEXCLAMATION "$(installDirNotWritable)"
  Abort
FunctionEnd

Function un.SkipIfPassive
  ${IfThen} $PassiveMode = 1  ${|} Abort ${|}
FunctionEnd

Function CreateOrUpdateStartMenuShortcut
  ; We used to use product name as MAINBINARYNAME
  ; migrate old shortcuts to target the new MAINBINARYNAME
  StrCpy $R0 0

  !insertmacro IsShortcutTarget "$SMPROGRAMS\$AppStartMenuFolder\${PRODUCTNAME}.lnk" "$INSTDIR\$OldMainBinaryName"
  Pop $0
  ${If} $0 = 1
    !insertmacro SetShortcutTarget "$SMPROGRAMS\$AppStartMenuFolder\${PRODUCTNAME}.lnk" "$INSTDIR\${MAINBINARYNAME}.exe"
    StrCpy $R0 1
  ${EndIf}

  !insertmacro IsShortcutTarget "$SMPROGRAMS\${PRODUCTNAME}.lnk" "$INSTDIR\$OldMainBinaryName"
  Pop $0
  ${If} $0 = 1
    !insertmacro SetShortcutTarget "$SMPROGRAMS\${PRODUCTNAME}.lnk" "$INSTDIR\${MAINBINARYNAME}.exe"
    StrCpy $R0 1
  ${EndIf}

  ${If} $R0 = 1
    Return
  ${EndIf}

  ; Skip creating shortcut if in update mode or no shortcut mode
  ; but always create if migrating from wix
  ${If} $WixMode = 0
    ${If} $UpdateMode = 1
    ${OrIf} $NoShortcutMode = 1
      Return
    ${EndIf}
  ${EndIf}

  !if "${STARTMENUFOLDER}" != ""
    CreateDirectory "$SMPROGRAMS\$AppStartMenuFolder"
    CreateShortcut "$SMPROGRAMS\$AppStartMenuFolder\${PRODUCTNAME}.lnk" "$INSTDIR\${MAINBINARYNAME}.exe"
    !insertmacro SetLnkAppUserModelId "$SMPROGRAMS\$AppStartMenuFolder\${PRODUCTNAME}.lnk"
  !else
    CreateShortcut "$SMPROGRAMS\${PRODUCTNAME}.lnk" "$INSTDIR\${MAINBINARYNAME}.exe"
    !insertmacro SetLnkAppUserModelId "$SMPROGRAMS\${PRODUCTNAME}.lnk"
  !endif
FunctionEnd

Function CreateOrUpdateDesktopShortcut
  ; We used to use product name as MAINBINARYNAME
  ; migrate old shortcuts to target the new MAINBINARYNAME
  !insertmacro IsShortcutTarget "$DESKTOP\${PRODUCTNAME}.lnk" "$INSTDIR\$OldMainBinaryName"
  Pop $0
  ${If} $0 = 1
    !insertmacro SetShortcutTarget "$DESKTOP\${PRODUCTNAME}.lnk" "$INSTDIR\${MAINBINARYNAME}.exe"
    Return
  ${EndIf}

  ; Skip creating shortcut if in update mode or no shortcut mode
  ; but always create if migrating from wix
  ${If} $WixMode = 0
    ${If} $UpdateMode = 1
    ${OrIf} $NoShortcutMode = 1
      Return
    ${EndIf}
  ${EndIf}

  CreateShortcut "$DESKTOP\${PRODUCTNAME}.lnk" "$INSTDIR\${MAINBINARYNAME}.exe"
  !insertmacro SetLnkAppUserModelId "$DESKTOP\${PRODUCTNAME}.lnk"
FunctionEnd
