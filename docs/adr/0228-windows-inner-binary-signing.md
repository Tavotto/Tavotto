# ADR 0228：Windows 安装树里每一个 PE 都要有签名——内层二进制在 Tauri 打包之前签，壳 / 插件 / 卸载程序 / 安装包由打包器经 signCommand 签

日期：2026-12-01 · 状态：**Proposed（实现随本 ADR 同一 PR；`vars.CERTUM_SIGNING_ENABLED` 关着、或不是发行构建时，Windows 腿与 main 上原样的单步 `tauri build` 一字不变）**
相关：[0202 Windows 签名改用 Certum 云证书 + ssign](0202-windows-signing-certum-ssign.md)（本 ADR 是它「签名范围」一条里「另立决定」的那一份）、
`docs/code-signing-policy.md`（对外政策）、`.github/workflows/desktop-tauri.yml`（build 矩阵的 Windows 腿）、
`scripts/ci/windows_pe_signing.py`（盘点 / 签 / 复验）、`tests/test_windows_pe_signing.py`、`tests/test_release_workflow_contract.py`（Windows Authenticode 一组）、
`docs/rules/packaging/bundled-runtime-build-and-signing.md`。

## 问题与证据

反馈包 TVD-4H2M（0.21.2，Windows 11，开着「智能应用控制」Smart App Control）：系统拒绝装载随包内置渲染 runtime 里 pandas 的一个没有签名的
`.pyd`（`DLL load failed … 应用程序控制策略已阻止此文件`），sidecar 里 `pikepdf._core` 也装载失败。智能应用控制逐个检查进程装载的每个原生文件：
有受信任 CA 的签名就放行；没有签名时只在微软云端信誉认识这份文件时放行。我们自己构建、随版本变化的原生文件，云端信誉不会认识。

ADR 0202 只签 NSIS 外层安装包，并写明「内层 exe 不签：要签就得在 Tauri 打包之前签，是另一种拓扑，另立决定」。签了外层不等于签了里面：
安装包装完就退出，真正被拦的是之后 sidecar 与内置 runtime 进程装载的 `.pyd` / `.dll`。

**盘点**（解开 0.21.2 的 Windows 安装包，按 PE 文件头而非扩展名；`python3 -I scripts/ci/windows_pe_signing.py inventory <解开的目录>` 复现）：

| | 个数 |
| --- | --- |
| PE 文件 | 337 |
| 带上游内嵌签名 | 102（Python Software Foundation 52、Microsoft Corporation 43、Microsoft Windows Software Compatibility Publisher 7） |
| 没有签名 | 235：214 个 `.pyd`、10 个 `.dll`、11 个 `.exe` |

没有签名的分布：随包 runtime `_internal/runtime/Lib/site-packages/` 下 scipy 106+1、pandas 45、numpy 19+1、PIL 8、matplotlib 8、fontTools 6、
kiwisolver 1、contourpy 1，以及 `site-packages/bin/` 下 6 个 pip 启动器 exe（带尾部附加数据）；sidecar `_internal/` 下 PIL、lxml、fontTools、
markupsafe、nacl、pikepdf、pypdfium2_raw、uharfbuzz 等约 20 个，外加 `_internal` 顶层的 `tavotto-workerd.exe` 等；PyInstaller 的 `Tavotto.exe` /
`tavotto-cli.exe`（带尾部附加数据）；Tauri 壳 `Tavotto.exe`；`uninstall.exe`（带尾部附加数据）；`$PLUGINSDIR` 里 6 个 NSIS 插件
（NSISdl、StartMenu、System、nsDialogs、nsExec、nsis_tauri_utils）。

## 决定

### 一、签名范围：最终安装树里每一个 PE，要么带闭集内上游发布者的有效签名，要么由本项目证书签名

- **主语是文件字节**：PE = `MZ` + `e_lfanew` 处的 `PE\0\0`；「带签名」= 可选头数据目录第 4 项（证书表）非空——与 ssign 判「已带签名」是同一个事实。不看扩展名。
- **上游闭集**（`scripts/ci/windows_pe_signing.py` 的 `UPSTREAM_PUBLISHERS`，按解析后的 CN + O + C 比对，不比原样字符串——openssl 与 Windows 对同一张证书写法不同）：

  | CN | O | 为什么可信 |
  | --- | --- | --- |
  | Python Software Foundation | Python Software Foundation | python.org 的 Windows 发行版（内置 runtime 的 embeddable 包；setup-python 装进构建机、被 PyInstaller 收进 sidecar 的解释器、标准库 `.pyd` 与随带的 libcrypto / libssl / libffi / sqlite3）原样随包 |
  | Microsoft Corporation | Microsoft Corporation | 微软可再发行运行库（UCRT `api-ms-win-*.dll`、`ucrtbase.dll`）原样随包 |
  | Microsoft Windows Software Compatibility Publisher | Microsoft Corporation | 0.21.2 实测 `VCRUNTIME140*.dll` 与 `msvcp140*.dll`（含 wheel 改名带哈希的副本）共 7 个文件的签名者 |

  这些文件本项目一个字节都不改，所以签名仍有效；被改过 Windows 会判 HashMismatch，复验照样红。
- **其余一律由本项目证书签名**，包括第三方开源组件的原生文件。这份签名表示「这份字节是本次构建从锁定的版本取来、未经改动地随 Tavotto 发出」，
  **不表示这些组件是本项目写的**（`docs/code-signing-policy.md` 同步改了措辞）。
- **验收 fail-closed**：每个 PE 必须 `Valid`，且文件字节里必须带证书表（内嵌签名；`Get-AuthenticodeSignature` 对只有本机目录签名的文件也报 Valid，那份签名不随文件走，不算）。字节里有证书表而 Windows 报的类型是 Catalog 时，另行独立验内嵌签名，有效且内嵌签名者在上游闭集里才放行（见「首次真签演练」）；
  签名者等于 `vars.CERTUM_SIGNER_SUBJECT` 的必须带 RFC 3161 时间戳；其余签名者必须落在上游闭集里；本项目签名的个数不低于下限（防「根目录给错、一个 PE 都没扫到也算通过」）。
- **显式豁免**（`UNSIGNED_EXEMPTIONS`，只在复验解开的安装包时生效，按相对路径精确点名、只豁免 NotSigned）：`$PLUGINSDIR/nsExec.dll`，理由见「已知缺口」。
  点名的文件不存在或已带签名都判红——过期的豁免必须删。

### 二、拓扑（只在发行构建且 `vars.CERTUM_SIGNING_ENABLED == 'true'` 时生效）

```
构建内置 runtime → 构建 sidecar（build_desktop.py --skip-tauri；install-files.txt 对 PE 只记路径，签名改字节不影响它；带摘要的只有 JSON 与 base_library.zip）
→ 装 ssign                （无 secret；从 0202 的位置提前）
→【S1】签名内层二进制     （种子只在这一步；dist/Tavotto 下所有未签名 PE，分批、同一会话目录、finally 删）
→ 验内层签名              （Windows 自己判，主语 dist/Tavotto）
→ sidecar 冒烟、内置 runtime 冒烟（现在跑在签过名的字节上）
→ Tauri 编译（tauri build --no-bundle；无 secret）
→【S2】预热签名会话       （种子只在这一步；签一份一次性副本以建立 ssign 会话缓存；会话目录**路径**经 GITHUB_ENV 交给下一步）
→ Tauri 打包（tauri bundle --bundles nsis --config <signCommand>；这一步没有任何 secrets.CERTUM_*）
→ 清理签名会话（if: always()；删目录、把路径置空）
→ …原有步骤（安装界面门禁、壳探针、收集产物）…
→ 验签：安装包本身（原有四条判据不变）+ 7z 解开**要上传的那个**安装包后逐个 PE 复验（主语是最终安装树）
→ 未签名即拦停 / 重打更新包 / 上传 / provenance / 产物清单（名字、条件、相对顺序不变）
```

- **signCommand** 用对象形式：`{"cmd": "python", "args": ["<脚本绝对路径，正斜杠>", "sign-one", "%1"]}`，由 `windows_pe_signing.py signcommand-config`
  生成、只在签名使能的发行构建里经 `--config` 叠加。打包器依次签：主程序 exe、`bundle.resources` 里的 exe / dll（S1 已签，`sign-one` 见到证书表直接 0 退出）、
  它名单里的五个 NSIS 插件、卸载程序（`!uninstfinalize`）、安装包本身。`sign-one` 用 S2 留下的会话缓存签；缓存过期就失败——它不持有种子、不会重新登录。
- **原「签名 Windows 安装包」那一步删掉**：打包器对主程序与安装包没有「已签名」检查，打完再签一次 ssign 会报 `file already has a signature`。
- **只有签名使能的 Windows 发行构建拆成「编译」「打包」两步**（外加预热与清理，共四步，条件都是
  `runner.os == 'Windows' && vars.CERTUM_SIGNING_ENABLED == 'true' && env.IS_RELEASE_BUILD == '1'`，清理另带 `always()`）。
  其余构建——macOS 两条腿、nightly、非发行试构建、未使能签名的发版——照旧走原样的单步「Tauri build」（命令与本 PR 之前逐字相同，
  条件是上面那条的补集）。两条路径互补、任何一次构建恰好走一条，合同测试按全部组合求值看护。
  理由：`desktop-tauri.yml` 的 trust 只接受已在 origin/main 上的提交、PR CI 不跑桌面 Windows 腿，拆分在合入前没有一次真实执行；
  只在签名路径上拆，关开关才是一条真正回到已验证路径的退路。
  `scripts/build_desktop.py` 的本地构建路径不变（本地不签名）。

### 三、为什么种子不直接给打包那一步

`tauri bundle` 是 `pnpm dlx` 拉起的 npm 包，跑着它的整个依赖树。给它一个约 20 分钟有效的会话令牌，比给它永久有效（直到在 Certum 重置二维码）的种子暴露面小。
代价是多一步预热、多一个「会话目录留给下一步」的例外；看护测试把这个例外写成精确判据：预热、打包、清理三步紧挨着，清理是 `always()`，
只有预热与清理两步提到会话目录，打包那一步与其余所有步骤一个 `secrets.CERTUM_` 都没有。

## 考虑过、没选的

- **只签随包 runtime**：sidecar 里的 pikepdf、lxml、nacl 等同样会被拦（TVD-4H2M 里 `pikepdf._core` 就是）。
- **种子直接进打包那一步**：见上一节。
- **不用 signCommand、打完包再签**：卸载程序与 NSIS 插件在安装包内部，打完包就签不到了。
- **目录文件（.cat）/ 改用 MSIX**：微软文档说目录签名不是非受管设备上内嵌签名的通用替代，没找到智能应用控制认第三方目录的依据；改 MSIX 是另一条分发链，1.0 收敛期不动。
- **删掉 pip 启动器 exe**（`site-packages/bin/` 那 6 个）：动内置 runtime 的闭包，另议；本期照签。

## 后果与已知缺口

- 好处：安装树里除豁免外每个 PE 都有可验证的签名，签名者是上游原作者或本项目；复验的主语是用户装到的那一份字节。
- 代价：每次发行多约 235 次云端签名（S1 一次登录分批签完）与两次登录（S1、S2；两次相隔远超一个 TOTP 周期）；签名路径上的 Windows 腿变长。
- **退路**：① 关掉 `vars.CERTUM_SIGNING_ENABLED`，Windows 腿即回到 main 上原样的单步构建（不签名，发版要按 0202 的按 tag 豁免才放行）；
  ② 回退本 PR，回到 0202 的「只签外层安装包」拓扑。拆分与 signCommand 只存在于签名路径上，所以 ① 不经过任何未验证的步骤。
- **已知缺口**：
  1. **`$PLUGINSDIR/nsExec.dll` 签不到**：我们的安装器补丁（`installer.nsi` 的 doctor 清单两处 `nsExec::ExecToStack`）用它，Tauri 2.11.4 打包器只签名单里的
     五个插件。安装器在智能应用控制下装载它仍可能被拦。本期显式豁免，出路待维护者定（例如安装器补丁里给一个本项目签过名的插件目录，或换掉 nsExec）。
     任务书原以为缺口是 `LangDLL.dll`；0.21.2 实测安装包里没有 LangDLL，缺的是 nsExec。
  2. **私有 Python 归档**（`_internal/private-python/*.tar.gz`，python-build-standalone）里的 PE 没有签名：本期不处理，解开到用户机器上的那一份同样会被检查。
  3. **用户环境与受管环境里 pip 装的包**：任何产品都签不了。
  4. **签了仍可能因信誉被拦**：有开发者报告新证书签的文件在智能应用控制下仍被拦；微软给的出路是收集 CodeIntegrity 3076 / 3077 事件找支持。
- **未验证（启用前由演练核）**：ssign 对带尾部附加数据的 PE（PyInstaller exe、pip 启动器、卸载程序）签出来是否 Valid、签完 PyInstaller exe 能否启动（冒烟会告诉我们）；
  卸载程序那条 `!uninstfinalize` 命令（Rust `Debug` 输出，引号与反斜杠）能否执行；打包器判资源「已签」用的 `signtool verify /pa` 在 runner 上是否可用；
  打包能否在会话 20 分钟内签完（主程序、插件、卸载程序、安装包四处都在打包末段）；`tauri build --no-bundle` 是否照旧把壳产出为 `target/release/Tavotto.exe`；
  7z 解开的 `uninstall.exe` 是否仍带有效签名；`Get-AuthenticodeSignature` 判 `.pyd` 是否与判 `.dll` 一致；整条 Windows 腿是否仍在 job 的 60 分钟上限内。

## 启用与验收（维护者）

1. 本 PR 改的是判据路径（`.github/workflows/`、`scripts/ci/`），不自动入队，维护者读过 diff 再排。
2. 合入后**签名路径的第一次执行必须是 `release.yml` 的 `publish=false` 演练**，不能是正式 tag。演练要全绿，含「验内层签名」与「验签」两步的安装树复验。
3. 演练产物在**开着智能应用控制的 Windows 11 真机**、或加载了微软 `SmartAppControlAuditNoISG` 审计策略的机器上装一遍、开图渲染一次、导出一次；
   事件查看器 `Microsoft-Windows-CodeIntegrity/Operational` 里，Tavotto 安装目录下 **零 3076 / 3077 事件**才算验收。nsExec.dll 的那一条单独记录结果。
4. 演练若在某个已知未验项上红，按红的位置改，不放宽复验判据；要放宽（加豁免、改闭集）另走维护者拍板。

## 首次真签演练（2026-12-02，run 46814531830，publish=false，main @ 98c25f125）

- **S1 通过**：271 个未签名 PE 约 6 分钟签完（每个约 1.3 秒，一次登录），含带尾部附加数据的 PyInstaller 两个 exe 与 6 个 pip 启动器；
  「验内层签名」里 Windows 对这 271 个全部判 Valid、签名者是本项目证书、带时间戳。CI 构建树共 373 个 PE，上游签名者与 0.21.2 的闭集一致
  （Python Software Foundation 52、Microsoft Corporation 43、Microsoft Windows Software Compatibility Publisher 3）。
- **「验内层签名」红在判据上，不在签名上**：`VCRUNTIME140.dll` / `VCRUNTIME140_1.dll`（sidecar 与内置 runtime 各一份，共 4 个）字节里带微软的内嵌签名，
  但托管 runner 上装着同一份运行库，`Get-AuthenticodeSignature` 报的 `SignatureType` 是 Catalog。原判据把「类型是 Catalog」一律当作没有内嵌签名。
  改为：字节里没有证书表仍然不算；字节里有证书表而类型报 Catalog 的，**独立验随文件走的那份内嵌签名**——目录命中只证明不含证书表的映像哈希、
  报的签名者也是目录的签名者，证书表坏了或被换掉它照样 Valid，到没有那份目录的用户机器上就是签名无效。所以对这类文件另用 `WinVerifyTrust`
  （`WTD_CHOICE_FILE`，不查目录、不联网查吊销）判内嵌签名，并取内嵌签名者：内嵌签名有效且内嵌签名者在上游闭集里才放行，没采到就拒绝；
  本项目证书被报成 Catalog 一律拒绝（Codex 在 #2504 上的 P1）。
- 冒烟、打包（signCommand）、安装树复验这几步本次没有走到，仍未验证。

