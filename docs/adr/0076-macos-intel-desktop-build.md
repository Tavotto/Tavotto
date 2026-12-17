# ADR 0076：macOS Intel 桌面版——按架构各发一个 dmg，在原生 Intel runner 上构建

日期：2026-09-23 · 状态：**Accepted**（2026-12-17 修订：构建位置与证明方式见文末「修订」，实施前仍按原文执行）
相关：[0002 Tauri 桌面壳](0002-tauri-desktop-shell.md)（更新通道、macOS 签名）、
[0063 私有完整 Python](0063-private-python-provisioning.md)（`macos-x86_64` 基础解释器，另一份锁、`enabled` 仍为 false，不在本 ADR 范围）；
`packaging/runtime-lock.json` 的 `macos-x86_64` 目标、`docs/support-matrix.json`、`docs/RELEASING.md`。

## 背景

到 v0.16.0 为止，macOS 桌面版只发 Apple Silicon。原因不是依赖：`macos-x86_64` 的锁早就在，
科学栈（numpy / scipy / pandas / matplotlib / pillow / contourpy / kiwisolver / fonttools）
和 PyMuPDF 在 PyPI 上都有 cp313 的 macOS x86_64 wheel（ADR 0072 起 PyMuPDF 换成 RenderCore 的 pikepdf / pypdfium2，
它们也有，但 pikepdf 的 x86_64 wheel 要求 macOS 15，于是 Intel 桌面版的最低系统是 15.0，见 ADR 0072 §2），python-build-standalone 也发
`x86_64-apple-darwin`。卡住的是**验证**：CI 只有 Apple Silicon runner，Intel 目标从没被构建和冒烟过，
按「空转的门禁比没有门禁更坏」只能标 `shipped: false`、对外不写支持。

GitHub 现在有托管的 Intel 镜像（`macos-15-intel`、`macos-26-intel`）。2026-09-23 的一次性探测
（分支 `probe/intel-mac`，run 35826063142）在两个镜像上原样跑了 ci.yml 的 macOS 打包腿：
原生 i7-8700B（非 Rosetta）、`macos-x86_64` runtime 构建自检（版本核对 + seaborn/scipy/PDF 真实渲染）、
PyInstaller 318 个 Mach-O 全部 x86_64、`smoke_app --expect-source bundled --expect-runtime`
两次（干净环境 / 中文+空格路径）全部通过。

## 裁决

| 问题 | 裁决 | 落点 |
|---|---|---|
| 一个包还是两个 | **按架构各一个 dmg**，不做 universal2。科学栈 wheel 分架构发布，把两份 `.so` 硬拼成 universal2 没有验证过；内置 runtime 的「import + 画真图」闸必须在它要跑的架构上执行 | `desktop-tauri.yml` build 矩阵 |
| 在哪里构建 | Intel 腿 `runs-on: macos-26-intel`，**原生**构建与冒烟，步骤与 Apple Silicon 腿逐条相同（签名、公证、签完名的 .app 从中文+空格路径冒烟、更新包重做） | 同上；`tests/test_runtime_build.py::test_every_shipped_macos_target_has_a_native_desktop_leg` 要求 x86_64 腿跑在 `*-intel` 上 |
| 架构的期望值从哪来 | 矩阵行的 `arch` 字段（这条腿**该**产出什么），不再是 `platform.machine()`（runner 自报什么）——后者在 `macos-latest` 换架构时会恒真 | 架构核对与签名验收两步 |
| 文件名 | Apple Silicon **沿用历史名**（`Tavotto-<ver>-macOS.dmg`、`Tavotto.app.tar.gz`）：官网链接、下载量统计、已装用户的更新 URL 都认它。Intel 加 `-Intel`：`Tavotto-<ver>-macOS-Intel.dmg`、`Tavotto-Intel.app.tar.gz` | job 级 `MAC_SUFFIX` |
| 产物清单角色 | 新增 `macos-intel-installer` / `macos-intel-updater`，各自「恰好一个」；不是把 `macos-installer` 放宽成两个。认不出架构的 dmg / 更新包直接失败，不落进 `*) continue` | `scripts/ci/artifact_manifest.py`；`tests/test_update_chain_gates.py` 把那段 shell `case` 抠出来交给 bash 跑 |
| 更新清单 | `latest.json` 增加 `darwin-x86_64`，`--require` 三平台。两个 macOS 包都用**精确名**匹配：宽模式 `\.app\.tar\.gz$` 会同时认下两个包，靠先后顺序决定谁赢 | `scripts/make_updater_manifest.py`、`scripts/ci/updater_consumer_check.py` |
| 支持口径 | `runtime-lock` 的 `macos-x86_64.shipped = true`；support-matrix 的 `macos-x86_64-desktop` 为 `supported` | `tests/test_support_matrix.py` |

## 后果

- **合并队列不构建 Intel。** ci.yml 的 macOS 打包腿仍只有 Apple Silicon 一档（加 Intel 要连带
  cache-seed 的同 os 种子腿）。Intel 这条链第一次执行在发版前的 `release.yml` 演练
  （`publish=false`）——那一步本来就是「正式 tag 不承担首测」的解药，发 Intel 版之前必须先跑它。
  哪天 Intel 专属的回归变多，再把它加进合并资格档。
- **nightly 的线上更新清单检查会预期红**，直到第一个带 Intel 包的版本发出去：它按同一份
  三平台硬要求核线上 `latest.json`，而线上那份还没有 `darwin-x86_64`。刻意不按版本号开关
  （版本常量迟早说谎）。
- **runner 有有效期。** GitHub 曾宣布 `macos-15-intel` 是最后一个 x86_64 镜像、支持到 2027-08，
  之后又出了 `macos-26-intel`，退役日期未公布。它退役时要么换自备 Intel 机器（进 runner 信任区的
  规矩），要么把这一档降回 unsupported——不许在没有原生验证的情况下继续发。
- 维护成本是一条矩阵腿与一次公证，不是一套新流程；`tauri.conf.json` 的
  `minimumSystemVersion` 仍是 11.0，两个架构同一个下限。

## 修订（2026-12-17）：Intel 腿改在 Apple Silicon 上构建，「Intel 真能跑」改由终验 job 证明

维护者在 Desk 卡 c-e741cc4d1a 批准四项（均按推荐）。本节**只是决策**：workflow、构建脚本与合同测试由后续 PR 改，
在那些 PR 合入、演练通过之前，仓库行为仍是上文的「原生 Intel runner 构建」。

**理由。** GitHub 的 Intel 托管 runner 稀缺且不稳：2026-12 一次发版演练里 Intel 腿的 PyInstaller 步从约 6.5 分钟
挂到 timeout（run 50005371669，第 3 次尝试才成功，期间整条发版链路被它卡住约 1.5 小时）。原生构建的价值
一直是「在目标架构上真执行一次」，这一条没必要绑在整个构建上，只需要放在最后一道关口。

**新裁决（覆盖上文「在哪里构建」与「后果」里的对应条目，其余裁决不变）：**

| 问题 | 裁决 |
|---|---|
| 在哪里构建 | Intel 腿 `runs-on: macos-latest`（arm64），Python 一侧经 Rosetta 2 跑 x86_64，Rust 一侧用 `--target x86_64-apple-darwin` 原生交叉编译；签名、公证、架构核对（`--expect-arch x86_64`）不动 |
| Python 从哪来 | `runtime-lock.json` 里已锁定并校验 sha256 的 pbs `x86_64-apple-darwin` 归档，在 `arch -x86_64` 下建 venv。**不用 universal2**——上文第一条「不做 universal2」维持原判 |
| 「Intel 真能跑」谁证明 | 新增 `intel-smoke` job，`runs-on: macos-26-intel`，下载已公证的 dmg，在**真 Intel（非 Rosetta）**上跑最终 .app 冒烟。构建期那道「import + 画真图」闸在 Rosetta 下**不再证明 Intel 能跑**（见下），只证明产物在翻译层里能 import 与出图 |
| 发布 gate | 发布要求 `intel-smoke` 成功；或维护者在 Desk 上**明确批准本次跳过**（预批按版本 + SHA 生效）。arm64 上 Rosetta 跑的冒烟只当参考，**永远不算通过**；发布说明如实写明「Intel 包未经真机终验」。不许因为没有 Intel runner 就静默跳过 |
| 切换方式 | 切换前的演练里保留**一次**原生 Intel 构建腿做对照（比较 Mach-O 架构与 minos 清单、文件清单），一致才删原生腿；之后矩阵里不再有原生 Intel 构建 |

**为什么 Rosetta 下的闸不再算证明（探针实测，不是推测）。** 探针分支 `probe/rosetta-arm64`（已删），
run 50055028311（`macos-latest` = macos-26-arm64 镜像 20261207.0551.1，macOS 26.7.3，M1 虚拟机，3 核、7 GiB）：

- Rosetta 可用：`/usr/bin/arch -x86_64 /usr/bin/true` 退出码 0；`oahd` 在运行；翻译下 `sysctl -n sysctl.proc_translated` = 1，`uname -m` = x86_64。
- 锁定的 pbs 归档（`cpython-3.13.15+20260814-x86_64-apple-darwin-install_only`）sha256 核对通过；解释器是 x86_64 Mach-O，
  `arch -x86_64` 下 `platform.machine()` = x86_64，建出的 venv 同样返回 x86_64。
- `pip install numpy matplotlib` 在该 venv 里装上 x86_64 wheel（numpy 2.5.5、matplotlib 3.11.2，numpy 的 `.so` 为 x86_64 Mach-O），
  import 并用 Agg 画出 640×480 PNG。耗时：建 venv 约 5 秒、装包约 11 秒、import + 画图约 30 秒。
- **翻译层里没有 AVX**：`hw.optional.avx1_0`、`avx2_0`、`avx512*` 在 `arch -x86_64 sysctl -a` 下全部为 0，`machdep.cpu.features` 止于 SSE4.1/SSE4.2 一档。
  numpy / scipy 按 CPUID 选内核，所以 Rosetta 下选中的是 SSE 内核，真 Intel 上会走 AVX2 内核——两边执行的不是同一份代码，
  这正是「Rosetta 里能画图 ≠ Intel 上能画图」的实证，也是终验必须在真 Intel 上跑的原因。
- 内存：整机 7 GiB（`hw.memsize` = 7516192768），装包与画图前后空闲页约 13832 → 9960（页大小 16 KiB）。
  探针只装了 numpy + matplotlib，**完整构建（PyInstaller + 数百个 Mach-O 签名）是否吃紧未验**，留给演练观察。

**未验证、留给演练的事。** PyInstaller 在 Rosetta 下是否捡到 `/opt/homebrew` 的 arm64 库（架构核对是兜底）；
在 arm64 机器上签名并公证 x86_64 .app 是否 Accepted；Rosetta 下构建总时长（预期比原生慢 20%–40%）。
这些由 `release.yml` 的 `publish=false` 演练证明，不在本节裁决范围。

**对上文「后果」的更新。** 「runner 有有效期」一条改为：Intel runner 退役或长期缺货时，构建不受影响，只有终验 job 缺位——
此时按上表发布 gate 处理（Desk 批准跳过，或降回 unsupported），原则「不许在没有原生验证的情况下**无声**继续发」不变。
