# ADR 0072：默认渲染后端切换为 RenderCore 与 PyMuPDF 退役

日期：2026-09-22 · 状态：**Accepted（U10；默认已切、旧实现已删；发行资格未取得——那是 U11）** · 发行：**v0.17.0**
（用户 2026-09-22 拍板：v0.16.0 = 已落地的 20 个 PR（U02–U08 + 旁支），U09–U11 归 v0.17.0；v0.16.0 的发行包默认仍是 PyMuPDF）
相关：[0067 候选切换开关](0067-render-backend-switch-and-execution-sources.md)、[0060 字体政策](0060-font-policy-and-allowlist.md)、
[0073 字体默认变更的布局政策](0073-default-font-layout-policy.md)、[0055 render_spike](0055-render-spike.md)、
[0059 Render IR](0059-render-ir-and-render-plan.md)、[0065 合成](0065-imported-page-composition.md)、
[0066 render child](0066-render-child-and-raster-buffer.md)、[0068 产物验证](0068-artifact-inspector-and-manifest.md)、
[0070 回执与身份](0070-execution-receipt-and-manifest-identities.md)、[0053 合同与准备](0053-foundation-contracts-and-preparation.md)；
实施包 `docs/implementation/tavotto-foundation/`（`phases/U10_cutover.md`、`00_MASTER_PROMPT.md` §4、
`01_SCOPE_AND_DECISIONS.md` D03 / D07 / D15、`03_CI_POLICY.md` §3–§4 / §6、`06_ENABLE_AND_RELEASE.md` §3；
registry R13 / R14 / R15 / CP08 / CP08-E）；`docs/legal/COMMERCIALIZATION_DEPENDENCY_AUDIT.md` 的 2026-09-22 附录。

## 裁决摘要

| 问题 | 裁决 | 落点 / 证据 |
|---|---|---|
| 默认后端 | **`pdfbackend.BACKEND_DEFAULT = rendercore`**，`BACKENDS` 闭集只剩它；`TAVOTTO_RENDER_BACKEND=pymupdf` 是明确的 `BackendSelectionError(backend_retired)`（`app.py` 漏斗 → 500 + 稳定 code + 双语文案），不认识的取值仍 `backend_unknown`；**不静默回退、不猜** | `pdfbackend/__init__.py`；`tests/test_rendercore_facade.py::test_the_retired_pymupdf_name_is_a_loud_error_not_a_fallback`、`tests/test_rendercore_app.py::test_the_retired_backend_name_is_refused_at_the_real_entry_not_swapped` |
| 旧实现 | **删除** `pdfbackend/pymupdf_backend.py`（D03 的另一条路——移到隔离迁移路径——没选：留着它就留着「悄悄 import 回来」的入口）；`app.py` 的旧分支（`_export_produce_canvas` / 旧 `/api/render` 键 / `_write_render_cache` / `_publish_render_cache` / `source_sha1` memo）一并删除，`/api/render` 只剩 `PreviewCache` 一条路 | `app.py`；`tests/test_render_cache.py`（真实端点的用户合同）|
| 依赖 | pikepdf / fonttools / uharfbuzz / pypdfium2 / pillow **从可选 extra 变成 `dependencies`**（`requirements.txt` 钉死镜像同名同序；`requirements-rendercore.txt` 与 `rendercore` extra 删除）；`pymupdf` 只在 **`legacy-pymupdf`** extra（`dev` 经自引用 extra 带进来，给测试的独立读取器与 `scripts/dev/` / 维护者资产脚本），绝不进运行时闭包 | `pyproject.toml`、`requirements*.txt`；`tests/test_rendercore_fonts.py` 两条镜像用例 |
| 退役扫描（06 §3「切换后正式发行闭包没有旧库」） | `scripts/ci/retirement_scan.py` **五把尺子**：应用源码 AST（含 `import_module` / `__import__` 字面量）/ 发行版声明的运行时依赖闭包（递归、无 extra）/ 干净新进程（`-I`）装 meta_path 阻断器跑主要路径（契约层 14 条 + doctor + MCP bridge；阻断器先在标准库模块上证明会咬）/ 产物 native 名单 + wheel METADATA + 字体 13 张 / SBOM（发布链才有）。**主语是应用 / 发行 / runtime 闭包**（D15）：`tests/**` 读取器、`scripts/dev/**`、维护者资产脚本、用户科学脚本的 `import fitz`、git 历史与文档字样按类别写明为例外，`--selftest` 七条正负例 | `tests/test_retirement_scan.py`（前三把随 pytest）；ci.yml `package` 扫 wheel、`windows-exe-smoke` / `macos-app-smoke` 扫冻结产物；切换前在旧闭包上判红的记录 `evidence/u10/pre_cutover/retirement_scan_old_closure.json` |
| 生成物 | `pdfbackend/canvas_coverage.json` 与 `tests/golden/glyph_plan_vectors.json` 由批准字体集合出（生成器只剩一个落点，`--backend` 删除）；旧表 / 旧向量存档为批准资产 `evidence/u10/*.pymupdf.json`，差异闭集由 `tests/test_rendercore_glyph_vectors.py` 钉着（§2） | 两个生成脚本、`tests/test_rendercore_glyph_vectors.py` |
| 旧行为的参照 | 只在批准资产：`tests/fixtures/legacy_pymupdf/`（退役前一提交 `8961883d` 上旧后端跑出的 `oracle.json` / `preview_300.png` / `calibration/<case>.pdf`）与 `tests/golden/shape_geometry_vectors.json`（旧 facade 记下的多边形 / 虚线向量，前端与 rendercore 各跑一遍）。对拍运行器 `scripts/dev/u08_parity.py` 与 `foundation-u06-rendercore.yml` 的对拍步删除——普通测试就是「在新实现上跑」 | `tests/test_rendercore_facade.py`、`test_rendercore_calibration.py`、`test_rendercore_geometry.py`、`web/src/lib/shapeGeometry.golden.test.ts` |
| 旧测试 | **用户合同一条不删**：直接驱动旧私有函数的排版 / 箭头 / 裁剪用例改走契约层 `compose()` + 独立读取器（PDFium 字符级文字层 `tests/support/pdftext.py`、内容流坐标）——期望值一字未改（§3）；U08 的 14 条 deselect 逐条处置（ledger `candidate_parity.deselected[*].u10_disposition`：deleted 2 / migrated 9 / kept 3） | `tests/test_compose_text.py`、`test_compose_arrow.py`、`test_paths_and_baked.py`、`test_typography_families.py`、`test_glyph_plan.py`、`tests/test_foundation_facade_ledger.py::test_candidate_parity_deselections_were_each_dispositioned_at_cutover` |
| 打包 | `tavotto.spec`：缺批准字体拒绝打包（判据与 `fetch_fonts.py --check` 同源）、`collect_dynamic_libs("pypdfium2_raw")` + `collect_all("pikepdf")`、`PIL` 出 excludes、`pymupdf` / `fitz` 进 excludes；`packaging/entry.py` 最先分派 `--render-child`；`build_desktop.py` / ci.yml / nightly / desktop-tauri 在 PyInstaller 前取字体、打包依赖装 `requirements.txt`；`lab_acceptance.py` 结构检查加字体 / 覆盖表 / 闭包零 pymupdf | `tests/test_runtime_build.py::test_spec_ships_the_rendercore_closure_and_refuses_to_freeze_without_the_fonts`、`tests/test_merge_queue_workflows.py::TestApprovedFontsAndRetirementScan` |
| CI | 每条装项目 / 打 wheel / PyInstaller 的腿先 `fetch_fonts.py`（不上 actions/cache：CI02 把它钉成 CPython 归档的闭集，12 MiB 两个文件不值得开第二类）；rendercore 用例从此在必需矩阵里真跑（U08-R1 提升 enforced，§5）；`foundation-u06-rendercore.yml` 只剩三平台 evidence 复现 + 冻结 child + FO32 观察腿 | `.github/workflows/*.yml`、`enrollment.json` |
| 仓库规则修订 | 根 `AGENTS.md` 两条不变量正式改写（「pymupdf 唯一 import 点」→「渲染闭包零 PyMuPDF，扫描门禁看护」；1.0 收敛纪律加实施包登记例外）；`docs/rules/backend/pdf-backend-boundary.md` 重写为 RenderCore 边界；同源对表加 `dependencies ↔ requirements.txt` 一对、shapeGeometry 一对换共享向量 | 各文件；`tests/test_agents_rules_index.py` |
| 回退 | `git revert` 本切换变更即回到「候选未启用」（U09 tip 的形状）：不自动发布、不删用户项目 / 环境、不把旧依赖装进新发行包；预览缓存旧文件不用清（键含后端身份，自然不命中、按预算淘汰） | §6 |

## 1. 切换前核验（都在退役前的 U09 tip `8961883d` 上做，evidence/u10/pre_cutover）

* **facade 覆盖 × 入口**：U08 的 19 项 + Canvas 面 + 真实入口（HTTP 同步 / 异步 / SSE、MCP、`/api/render`、写回）
  在候选下逐字重跑：`u08_parity.py` **654 通过 / 0 失败 / 13 skip / 14 deselect**（skip 全是 workerd 二进制与画布产物
  没建，与后端无关）；退役扫描的 block 尺子在 `TAVOTTO_RENDER_BACKEND=rendercore` 下 17 步全过；`smoke_app.py`
  全路径（启动 → 版本 → 环境自检 → 开项目 → 渲染 × 2 → 导出 × 2 → 干净退出）退出 0 且阻断器在父进程装上；
  U09 的 `existing_env_join` 出口已在候选下通过（ADR 0070）。
* **负例**：同一把扫描器在旧闭包上 source / deps / block 三尺**全红**（`retirement_scan_old_closure.json`）——
  切换前「候选不依赖旧库」与切换后「闭包没有旧库」是两个判据，不是循环前置。
* **依赖闭包 wheel 表**（`scripts/dev/u10_wheel_matrix.py`，`evidence/u10/wheel_matrix.json`）：五个原生包 ×
  Python 3.10–3.14 × 四个正式目标（win x64 / macOS arm64 / macOS x86_64 / Linux x86_64）全部有 wheel；informational：
  Linux aarch64 全有。**合入 main 时（2026-09-24）的更正**：第一版这里写的是「macOS x86_64：pikepdf 10.x 五档全部没有
  wheel」，**那是假阴性**——脚本给 Intel 的平台标签只列到 `macosx_14_0`，而 pikepdf 10.x 的 x86_64 wheel 标的是
  `macosx_15_0`；Apple Silicon 那组一次给了 11–15，拿到 `macosx_14_0` 的 wheel 也记「有」。两个方向都没量「要求多高」。
  真实情况：**pikepdf 10.13 要求 macOS 14（arm64）/ 15（x86_64）**，pypdfium2 5.13 要求 13，其余 ≤ 11。于是：
  ① 桌面版的最低系统随之抬到 **14.0 / 15.0**（见 §2 表；用户 2026-09-24 拍板「如实抬」）；② main 上此时已有 Intel
  桌面版（ADR 0076），第一版据假阴性写的「Intel 不支持 / pip 需自编 qpdf」**作废**，Intel 桌面版保留；③ 脚本改成把标签
  列到当前最新系统、每格记 `macos_min`、按目标汇总 `macos_floor`。`docs/support-matrix.json` 的 `min_os`、
  `src-tauri/tauri.conf.json`（14.0）/ `tauri.intel.conf.json`（15.0）与这张表三处一致由 `tests/test_support_matrix.py`
  看护；真 `.app` 上逐个 Mach-O 的 minos 由 `desktop-tauri.yml` 的架构核对步（`codesign_macos.py scan --expect-min-os`）核。
* **fonttools 的下限是 4.63，不是 U06 spike 实测的 4.65**（合入 main 时，2026-09-24）：内置渲染 runtime 的锁
  （`packaging/runtime-lock.json`）为像素基线钉着 matplotlib 用的 fonttools 4.63.0；两者被装进同一个解释器时（CI 的
  invariants 腿、pip 用户的 `[worker]`）后装的会覆盖前者，`>=4.65` 让依赖一致性检查判 `dependency_consistency_failed`
  （#539 的 invariants 腿实红）。4.65 只是 spike 装到的版本（ADR 0055 的表），RenderCore 只用 `ttLib.TTFont` 与
  `subset`；在 4.63.0 上把 RenderCore / 排版 / 导出相关的全部用例（约 716 条，含逐字节的字形向量与排版金标准）跑过，
  全过。桌面版的 RenderCore 跑在应用自己的包里（`requirements.txt` 钉 4.65.0），不在内置 runtime 里（RC-102 隔离），
  所以「产品用哪个版本」不因下限而变。看护：`tests/test_rendercore_fonts.py::test_runtime_lock_versions_satisfy_the_app_dependency_ranges`。
* **许可与 NOTICE**（D15 主语是应用 / 发行闭包）：pikepdf MPL-2.0（qpdf Apache-2.0；传递 lxml BSD-3 / Pillow HPND）
  / fontTools MIT / uharfbuzz Apache-2.0（HarfBuzz MIT-old）/ pypdfium2 Apache-2.0 + BSD-3（PDFium）/ Liberation 与
  Noto Sans SC OFL 1.1。义务：MPL §3.2 告知源码获取方式（与既有 5 个 MPL crate 同一类，#182 的 NOTICE 链）；
  OFL 全文与版权随字体同目录分发（已做）。法务文档的处理：`LICENSING.md` / 权利政策改口，审计文档加附录
  不重基线——重基线与律师复核是另一项工作。
* **冻结候选闭包**：`scripts/dev/u07_freeze_child.py` 本机 macOS arm64 **7/7**（PDFium 库进产物、13 张脸、
  child 以同一 exe `--render-child` 自起、真 probe / 真渲染）；其它目标 not_run（不借宿主）。

## 2. 用户可见变化（一张表，全部是批准过的迁移，不是缺陷）

| 变化 | 旧（PyMuPDF 1.28.2） | 新（RenderCore） | 出处 |
|---|---|---|---|
| 画布文字的脸 | base-14（Times-Roman / Helvetica / Courier 三族）+ Droid Sans Fallback CJK + 渲染器自选的 Noto Serif 回退 | Liberation Serif / Sans / Mono（12 张脸，子集嵌入）+ Noto Sans SC 子集；**没有回退脸** | ADR 0060 §1、0073 |
| 覆盖表（`canvas_coverage.json`） | primary 653 / cjk 34 012 / fallback 27 610 个码位 | primary 2305（+1668 / −16）/ cjk 30 887 / fallback 0；可画码位 61 238 → 32 608 | `tests/test_rendercore_glyph_vectors.py::test_the_coverage_table_lost_only_the_fallback_layer_and_gained_only_approved_primary` |
| 字形归属向量（69 条）里变的 7 条样例 | `⁵` / `₂` fallback、`⁻` / `😀` / `𝛼` fallback | `⁵` / `₂` → primary；`⁻` / `😀` / `𝛼` → missing（`⁻` 由 auto 档合成成上标 `-`，画面零方框、ActualText 还原原文；`😀` / `𝛼` 是方框 + 问题面板一条 + 文本层里字还在） | `test_vectors_differ_from_the_retired_backend_only_in_the_approved_ways` |
| 预检 `glyph-substituted` | `×10⁵` 报一条「⁵ 换了脸」 | 不报（没有换脸这回事）；`canvas-text-glyph-substituted` 向量期望改成空 | `tests/golden/preflight_vectors.json` |
| 预检 `bitmap-embed` 与检查器「翻转 / 半透明将嵌入为位图」 | 翻转 / opacity < 1 的面板退位图，矢量文字不可选 | **保矢量**（透明组 / 负缩放，ADR 0065）；规则与三段文案**删除**（它们说的事不再发生） | `preflight.py` / `preflight.ts` / `PanelSection.tsx` |
| `scientific` 解释档 | `×10⁵ H₂O` 折成 `×105 H2O`（Helvetica 没有 `⁵` / `₂`） | 主脸自带就原样落笔、文本层不降级；只合成主脸没有的（`⁻`），且 ActualText 还原原文 | `tests/test_glyph_plan.py::test_scientific_mode_draws_everything_with_one_face` |
| 文字基线 | Times bbox ascender 1.053 | Liberation OS/2 typo ascender 0.693（12 pt 差 1.77 pt）；advance 相同、换行不变、位置 / 内容 / 框尺寸不变 | ADR 0073；`tests/test_compose_text.py`（全部换行期望值一字未改仍过） |
| 零修改往返的像素 | `Two` 样例 < 2% / mean 0.5 | PDFium 对 Type 3 字形的抗锯齿不同：3.28% / mean 1.33，阈值按 case 记 4% / 1.6（另外两个 case 不动） | `tests/test_mcp_normalize.py` |
| PNG 的 pHYs | 矢量源栅格化的 PNG 恒 96 dpi | 写真实 ppi | ADR 0067 §2 |
| 写回带标注 | incremental save | 整份重写（原内容流与资源不动） | ADR 0067 §2 |
| `/api/render` 缓存 | 键 `sha1(id|内容 sha1|宽|后端-版本)` + (mtime, size) memo | `PreviewCache`（键多 PDFium 版本 / 字体政策 / 背景；身份从抄出来的字节上算）；旧缓存文件不命中、按预算淘汰 | `docs/rules/backend/pdf-backend-boundary.md` |
| 错误 | — | `TAVOTTO_RENDER_BACKEND=pymupdf` → `backend_retired`（500 + 双语文案） | `errors.json` |
| 产物核验 | PDF 的 `fonts_embedded` / PNG 的 `dpi_tag` 在默认路上是可选项 failed | 都 verified（子集嵌入、真实 ppi） | ADR 0068 |
| **桌面版最低 macOS** | 11.0（PyMuPDF 的 wheel 要求 ≤ 11） | **Apple Silicon 14.0 / Intel 15.0**——打进去的 pikepdf 10.x wheel 要求的下限（pypdfium2 要求 13）；更老的系统上 dmg 打不开，而不是打开后渲染失败 | `support-matrix.json` 的 `min_os`；`tests/test_support_matrix.py` |

## 3. 旧测试的处置（D07 / RC-093：用户合同一条不删）

直接驱动旧私有函数的用例改走契约层，独立读取器换成 PDFium 字符级文字层（`tests/support/pdftext.py`：原点 /
字号 / 字体 / 包围盒，与旧 `rawdict` 同一口径）与内容流坐标（`test_compose_arrow.py`）——`test_compose_text.py`
21 条的换行 / 对齐 / 行距 / 上下标 / 超宽单词期望值**一字未改**仍全过（advance 兼容成立的直接证据）；
`_crop_clip` → `placement.place().clip`；`hex2rgb` 经契约层。按 D07 改口的断言（base-14 名 → Liberation 名、
`₂` 层归属、`×10⁵` 层集合、scientific 档）逐条写在用例 docstring 里。测试文件里 33 处 `import pymupdf` 保留：
它们是**独立读取器 / 夹具制造者**（D15），经 `legacy-pymupdf` extra 进测试环境，不在任何发行闭包里；
`scripts/ci/compat_matrix.py` 的「解得开」判据改用 pypdfium2（在闭包里，不再有「没装就跳过」的档）。

## 4. 反证（每条变异一次就红）

| 变异 | 红在 |
|---|---|
| `BACKEND_DEFAULT` 改回 `pymupdf` | `test_the_default_backend_is_rendercore_…`；`scan_deps` 不红（主语是依赖）但 `scan_block` 红（import 被阻断） |
| `selected()` 把 `pymupdf` 静默映射成 `rendercore` | `test_the_retired_pymupdf_name_is_a_loud_error_not_a_fallback`、`test_the_retired_backend_name_is_refused_at_the_real_entry_not_swapped` |
| 往 `dependencies` 塞回 `pymupdf` | `test_pymupdf_is_only_the_legacy_extra_never_a_runtime_dependency`、`scan_deps`（`retired_in_closure`）、wheel 尺子 |
| 应用源码里加一行 `import fitz` / `import_module("pymupdf")` | `scan_source`（selftest 两条正例） |
| 扫描器忘了装阻断器 | `blocker_selftest`（标准库靶子不咬 → 后面的绿不算数） |
| 产物目录里出现 `libmupdf.so` / 少字体 | `scan_dist`（selftest） |
| spec 把 `PIL` 放回 excludes / 不收 pdfium | `test_spec_ships_the_rendercore_closure_…` |
| ci.yml 哪条腿漏了取字体 / 装了 `pymupdf` | `TestApprovedFontsAndRetirementScan` |
| 覆盖表多出一个 fallback 码位 / 少一条批准差异 | `test_the_coverage_table_lost_only_…`、`test_vectors_differ_…` |
| 排版基线换回 bbox ascender | `test_compose_text.py::test_baseline_matches_css_line_box`、`test_rendercore_calibration.py::text` |
| ledger 里把 deleted 的用例标成 migrated | `test_candidate_parity_deselections_were_each_dispositioned_at_cutover` |
| `tauri.conf.json` 的 `minimumSystemVersion` 改回 11.0 / 矩阵 `min_os` 低于 wheel 表的 `macos_floor` / 钉的 pikepdf 换了版本而 wheel 表没重生成 | `test_macos_min_os_covers_the_bundled_wheels`、`test_wheel_floor_evidence_is_for_the_pinned_versions` |
| Intel 腿不叠 `tauri.intel.conf.json` / 叠的条件漏了 `runner.os`（Windows 腿的 arch 也是 x86_64） | `test_intel_leg_layers_its_own_minimum_and_checks_the_real_app` |
| spec 不把 `_IMPL_MODULES` 铺进 hiddenimports / 手写模块名 / 留着退役模块 `pymupdf_backend` 的 hidden import / `_IMPL_MODULES` 加回 pymupdf | `test_spec_ships_every_backend_the_contract_layer_can_select`（选择器按名字装载躲过 PyInstaller 静态分析——#476 干净 Windows 冻结产物的 `ModuleNotFoundError`；清单只许从契约层取；产物级由两条 app smoke 腿 + `retirement_scan --dist` 兜底）；`warm()` 选错后端启动即抛：`test_warm_loads_the_selected_backend_up_front_…` |

## 5. enrollment 与门禁

* `U08-R1`（facade 19 项 + 真实入口 + 产物验证）**observing → enforced（pr）**：它的用例现在在 backend-fast /
  backend-platforms 的必需矩阵里真跑（依赖在 `dependencies`、字体每条腿取），有正负例（本 ADR §4）。
* `U07-R1`（三平台 evidence 复现 + 冻结 child）仍 observing：主语是别的平台的字节，留在 `foundation-u06-rendercore.yml`。
* 没有新增 required job；新增的都是接在现有 job 上的步骤（字体、退役扫描）。`03_CI_POLICY` §4 的提升条件
  ——预期、合法输入、fixture 先验、命令、产物、证据、负例、预算——在 `enrollment.json` 的 notes 里逐项。

## 6. 没做 / 边界 / 已拍板的默认

* **发行资格未取得**（U11）：最终签名安装物、no-system-Python 目标、SBOM 尺子的第一次真跑（发布链演练）。
* **最低 macOS 抬到 14 / 15**（§1 更正、§2 表）——已拍板（2026-09-24）：如实抬，不从源码自编低 deployment target 的
  qpdf / pikepdf、不降回 pikepdf 9.x。`desktop-tauri.yml` 只在发版链上跑，叠 Intel 配置与 `--expect-min-os` 两步在 PR 上
  **not_run**，第一次真跑是下一次发版（发布链上「每一步第一次执行都可能失败」的那一类风险：发版前先手动触发一次 desktop-tauri）。
* **覆盖收窄**（61 238 → 32 608 个可画码位；Hangul / 阿拉伯 / 天城 / 数学字母 / emoji 不在）默认**不加脸**：
  产品如实表达（覆盖表 / 预检 / 问题面板），文档写明集合与集合外行为（ADR 0073 §2）；加脸 = allowlist 加一张
  OFL 脸，是后续路径不是本轮——**用户 2026-09-22 已认可这个默认**。
* **前端同源预览**（把字体带进浏览器、改 `canvasFontStack`）**不做**（用户 2026-09-22 已认可）：画布预览继续用
  CSS 字体栈，只切覆盖表与测量来源；`test_no_web_font_is_fetched_or_embedded` 继续成立。
* `glyph-substituted` 规则与 `fallback` 层保留为空档（ADR 0060 的四步顺序不变、两侧闭集常量不变），不删。
* `MIN_TAVOTTO_VERSION`：桥的 import 集本阶段没变，本 PR **不抬**；U08 的备注（`artifactinspect` 进 bridge import 集）
  随 v0.16.0 发出后在 v0.17.0 抬到 0.17.0——归 U11 的发行准备。

## 修订（2026-12-05）：批准的中文字体也给 worker 的图内文字回退链用

本 ADR 与 ADR 0060 把批准字体（Liberation / Noto SC）的用途限在 RenderCore（画布文字），matplotlib 这条路只认系统字体
（ADR 0045 §3 第 1 条）。调查证实这让没装中文字体的机器（干净 Linux、没装中文字体的 Windows 英文版）上的图内中文全是方框，
维护者 2026-12-05 拍板修订：**系统中文字体画不全时，worker 的回退尾巴末尾接上随包的 Noto Sans / Serif SC（只补缺，系统字体在前；画得全就不注册）**（ADR 0045 §8 全文：
范围、只认 allowlist 字节、子集覆盖实测、不解决的事）。本 ADR 的其余裁决不变：渲染闭包仍零 PyMuPDF；字体仍不进 git、
随包 datas 与缺字体拒绝打包不变；许可证仍是 OFL 1.1（嵌入文档与随软件分发都被允许，不修改字体）；**安装包体积不变**（字体本来就在包里）。
