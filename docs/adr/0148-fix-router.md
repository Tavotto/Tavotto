# ADR 0148：智能修复路由——脚本跑不了时，后端按失败类型选唯一一种修法

日期：2026-10-23 · 状态：**提议**（维护者 2026-10-23 已批准方案页；本 PR 只落路由、报告字段、前端按钮与反馈卡，AI 环境修复任务在后续 PR）
相关：[0127 执行策略与重试闸门](0127-execution-policy-and-unified-retry-guard.md)（safe→native 静默回退，**不改**）、
[0143 生成可编辑版本](0143-convert-to-editable.md)（转写）、[0118 发送问题反馈](0118-diagnostics-send-report.md)（逐次确认、源码默认不勾）、
[0147 内置执行器](0147-builtin-agent-runner.md)（AI 修复将来的执行面）。

## 问题

用户的脚本跑不了时，今天的卡片按失败码各画各的：缺包给「安装」、位图脚本给「生成可编辑版本」、其余只剩「再试一次」或
「发送问题反馈」。同一类失败在不同入口出路不同；而最常见的「脚本自己的错误 / 环境对不上」没有一个能真正修的动作。
前端又在好几处各自判「这个失败该怎么修」，迟早分叉。

## 决定

### 一、后端一个路由，报告一个字段

`engine/fixrouter.py` 的 `choose(failure, ctx) -> Remedy` 是**纯函数、闭集**，结果写进准备会话报告的新字段 `remedy`
（失败 / 没出图 / 走不通的结局上才有，其余为 `null`；只加字段，旧前端读不到也不坏）。前端 `prepView` 只按它画主按钮，不再自己判。

```ts
type Remedy =
  | { kind: 'switch_native'; silent: true }
  | { kind: 'install_packages'; packages: string[]; ask: boolean }
  | { kind: 'change_python'; from: string; to: string | null }
  | { kind: 'convert_to_matplotlib'; source: string }
  | { kind: 'ai_fix' }
  | { kind: 'connect_ai' }
  | { kind: 'feedback'; tried: string[] }
```

前后端是严格同源对：golden `tests/golden/fix_remedy_vectors.json` + `tests/test_fixrouter_pair.py`（读 `web/src/lib/fixRemedy.ts` 的字段表）+
`web/src/lib/fixRemedy.test.ts`。

### 二、顺序即优先级，取第一条成立的

1. `safe_file_operation_blocked` 且允许 native（没被「只用安全运行」/ 运维开关挡、账本没记「本可回退却没回退」）→ `switch_native`（silent）。
   **只是标注**：真正的回退仍由 `execpolicy.decide_fallback` 做（0127 不改）。
2. `missing_dependency` 且能在会话里装、认得出包名 → `install_packages`。`ask=false` 当且仅当**全部包在 `autoinstall_dists.txt` 名单内**
   且环境允许直接装（自动安装开关开着，环境是 Tavotto 自管的项目 venv / 受管环境，或用户已按「每环境问一次」同意过）——与 `convertdeps` 同一口径。
3. Python 版本类失败（`PYTHON_VERSION_CODES`：`project_env_unsupported_python` / `root_python_mismatch` / `python_out_of_range` /
   `unsupported_python_version`）→ `change_python`。本 PR 只产出 remedy，执行在 PR B；前端此时走现有「选择运行环境」入口。
4. 位图脚本（`no_figure_hint.kind == 'raster_script'`）或 R / MATLAB 来源 → `convert_to_matplotlib`（复用现有「生成可编辑版本」）。
5. 其余：AI 修复轮数用完 → `feedback`；已连 AI（`ai_bridge.capabilities()` 里有 `usable` 的 agent，与设置页同一判据）→ `ai_fix`；否则 `connect_ai`。

   **修订 2026-10-30（#1500）**：`switch_native` 多一个布尔 `silent`——桌面静默回退为 `true`；浏览器模式（没有静默回退，
   [0127 修订 2026-10-30](0127-execution-policy-and-unified-retry-guard.md)）失败卡给「允许并运行」、用户点一次才换，此时为 `silent: false`，
   **优先于** `ai_fix` / `connect_ai`（不把这类失败送进 AI 修复）。字段表不变（仍是 `silent`），只多一条 golden 向量；
   「给不给按钮」的事实由 `prepsession._native_confirm_offered` 量好放进 `Ctx.confirm_native`，路由本身不判来源。

   **修订 2026-11-01（TVD-H1M5，维护者批准）**：第 4、5 条之间插一条——失败码是 `script_error`，且 `Ctx.revertible_ai_edit` 有值
   → `{ kind: 'revert_ai_edit'; session }`（闭集多一种，字段 `session` = 那次 AI 会话 id）。事实由 `prepsession._ai_edit_fact` 量：
   脚本此刻的字节正是**最近一次改过它的** AI 会话结束时留下的那一版（`ai_bridge.revertible_edit`，与回滚的 `_refuse_stale_revert`
   同一条判据，所以卡上的回滚不会撞 `ai_revert_conflict`），**且**那次修改开始之前本会话账本里有跑通的尝试（后端重启后账本空，
   不给——只少一个建议，不会错给）。失败卡：一句话「AI 改过之后运行出错了」+ 主按钮「回滚 AI 的修改」（与助手历史「回滚此次修改」
   同一个端点，成功后沿用「再试一次」重跑），「使用你的 AI 来修复」仍是次按钮。不论给不给这个主按钮，报告的 `ai_edit`
   （`{session, succeeded_before}`）都交给修复助手（`fixtools/runreport.py` 的 `recent_ai_edit`）：那次反馈里助手不知道脚本刚被
   AI 改过，把「改前 native 成功、改后 safe 失败」读成运行方式差异，绕了一圈。只认脚本自己的错误：守卫拦截 / 缺包 / 版本类
   仍走各自更确定的出路；也不绕过脚本自带的检查（那是用户要的判据）。看护 `tests/test_ai_edit_revert_remedy.py`。
   回滚之后的重跑是「`recheck` → 新修订的运行」：为此 `SessionService.check(force=True)`（`recheck`）在会话没标失效、指纹也没变时，
   再按认领时的同一条判据（`preparation.stale_reason`）核一次计划，不成立就换新计划——之前「跑过一次 → 脚本被改写 → 重新检查」
   保留旧计划，随后的 `run` 必然 `preparation_plan_stale`（指纹不含源码修订，`_note_source_change` 对已跑过的修订不提前标失效）。
   直接回滚（助手面板没列着那次会话）同样经 `rebindRenamedIdentities` 把改名改回去（ADR 0083 §五）。

**一次「运行」最多走 3 种修法**：读 `attempt_history` 里本次 run 的 `changed`（换了执行语义 = `switch_native`，换了解释器 =
`change_python`）加本次 run 里装过包（`install_packages`），已满 3 种再失败就是 `feedback`；同一种修法一次运行只走一回。

### 三、按钮规则（维护者 2026-10-23 裁决）

* 卡片仍是**一句话 + 至多一个主按钮**，其余折叠进「详情」；不加挤页面的横条；同一时刻只有一张卡。
* `ai_fix` / `connect_ai` 时主按钮是「✦ 使用你的 AI 来修复」；装包 / 转写 / 选环境三种确定修法主按钮照旧。
* **每张失败卡**（`switch_native` 静默、运行中、教程层激活除外）都有一颗**显眼的次按钮「✦ 使用你的 AI 来修复」**
  （蓝色描边 + 图标集的 Sparkles 图标——iconography 门禁不许拿 ✦ 字符当图标，所以文案本身是「使用你的 AI 来修复」；颜色走语义 token；`connect_again=always`：每次失败都出，不管 remedy 是什么，也不因 `ai_fix_available === false` 而隐藏）。
* 点它：没连 AI → 打开设置的 AI 页，连好回来（`aiStore.caps` 出现可用的 AI）自动接着进入修复，设置关了还没连上就放弃等待；
  已连 AI → `POST /api/ai/fix`（body：准备会话 id / 脚本）。
* AI 环境修复任务本 PR 不实现：端点一律 `200 {ok:false, reason:"ai_fix_unavailable"}`，`/api/ai/capabilities` 带 `ai_fix_available: false`；
  前端两种情况都把卡片落成「这个问题 AI 暂时还不会修」+ 主按钮「发送」。
* `feedback`：一句话「这个脚本暂时用不了，发给我们看看？」+ 主按钮「发送」（复用 `SendReportButton`，0118 的规矩不变：**每次确认、不记住**、
  源码复选框默认不勾）。
* 界面只说「AI」「连接 AI」，不出现「执行器」「CLI」「agent」。

### 四、诊断包「修复经过」

`detail-runs.json` 多一段 `fix_journey`（`prepsession.SESSIONS.fix_journeys`）：每个会话走过的修法（`tried` / 最后的 `remedy`）、账本里每次尝试的
结局码、最后一次的报错原文。与该文件其余字段同一遍 `Scrubber`——路径与密钥形状照常被抹。

## 本阶段不做

AI 环境修复任务本身（PR D）；`change_python` 的执行（PR B）；AI 修复轮数（`ai_rounds_exhausted` 目前恒 false）；R / MATLAB 入口卡（`ForeignScriptCard`）接 remedy。

## 后果

* 失败的出路只有一个判据；新增一种修法要同时改 `REMEDY_KINDS`、golden、`fixRemedy.ts` 的字段表——任何一侧漏改，同源对用例当场红。
* 每张失败卡多一颗按钮，换来「失败 → AI」这条路永远看得见；代价是在任务落地前点它会落到反馈卡（已在文案里如实说）。
* 规则全文：`docs/rules/backend/preparation-and-receipts.md`、`docs/rules/frontend/readiness-and-left-shell.md` 各有一句指向本 ADR；看护
  `tests/test_fixrouter.py` / `tests/test_fixrouter_pair.py` / `tests/test_fixrouter_report.py`、`web/src/lib/preparationText.test.ts`、
  `web/src/components/PreparationCard.test.tsx`（「智能修复」一节）。

## 修订 2026-11-01：装不了的缺包不再以 AI 为主按钮；Python 版本不合时一键改用现成环境（维护者裁决）

1. **装不了的缺包**（`missing_dependency` 且 `missing_installable` 为假，或包名认不出——私有库 / 本地模块 / conda-only）：
   主按钮不是「使用你的 AI 来修复」。AI 不能凭空变出一个私有库，确定的出路是让用户指向装了它的 Python。
   * 新 remedy 种类 **`choose_environment`**（无字段；不带模块名，诊断包里的 `remedy` 因此不含用户的模块名）：主按钮是既有的
     「选择运行环境」（`pick_environment`，文案「换用我的 Python」），AI 修复退为**次按钮**（`aiFix` 照常摆，每张失败卡都有 AI 次入口的规则不变）。
     没连 AI 时同样不以「连接 AI」为主按钮。
   * 缺的是什么都说不出（`Ctx.missing_named` 为假）：没有可指给用户的东西 -> `feedback`。
   * 范围只有「装不了」这一支：装过一次包还缺、以及脚本自身报错等确实适合 AI 的失败，路由与主按钮**不变**。
   * 路由顺序：缺依赖（可装 -> `install_packages`；装不了 -> `choose_environment` / `feedback`）仍在写不了缓存 / 版本类之前。
2. **Python 版本不合**：`change_python` 多一个字段 **`env`**（`{id, generation, name, version}` 或 `null`，无路径），`to` 现在真的有值。
   * 后端（`prepsession._python_switch_target`，失败那一刻只读）：目标范围取 `pyversionfix.required_span`，`to` = 范围内最高小版本；
     候选取 `envadvice.recommend` 的公开投影里**体检确认健康**、版本落在范围内（含补丁位约束）、**不是内置 runtime**、不是当前环境的，
     按 `userenvs.rank`（来源档位 → 官方验证 → Python 新）挑第一个。没量过（`unchecked`）的候选不冒充满足。全局显式解释器压着时
     （采用会 409）不给 `env`。没有候选 `env: null`。
   * 前端：有 `env` -> 主按钮「改用 <环境名>」，点一下走既有候选采用（`adoptCandidate`：后端现场再体检、环境代对不上就拒绝，原文回到卡上、不重跑），
     成功再「打开并运行」（与 #1595 的清选择重跑同一个模式）；`env` 为 `null` 才进选择器。
   * **用户显式选过的环境不碰**：按钮永远是用户点了才切，路由与渲染都不执行任何切换；另外 `prepsession._plan_python_change`
     （版本不合时的自动另建受管环境）遇到用户显式挑过的项目环境（`projectenv` 授权来源 = confirmed、且不是默认链条）时让路，不再把
     「记住的解释器」悄悄换掉——此时只剩失败卡上的按钮。内置 runtime 永远不是 `env` 的目标。
   * `interpreter_cache_denied` 的 `change_python` 仍是 `to: null, env: null`（#1595 的「改用 Tavotto 自带的 Python」不变）。
3. 同源对：种类闭集多 `choose_environment`、`change_python` 字段多 `env`；golden 向量与 `fixRemedy.ts` 的字段表同步，`PrepPrimary` 多 `switch_python`。

## 修订 2026-11-02：图名归属冲突不再路由进 AI（TVD-TZQ9，维护者裁决）

`multiple_stem_conflict`（脚本跑完、图已捕获，只是图名已登记给另一份仍在磁盘上的脚本，`probe.register_probed`）排在全部规则
之前直接 `feedback`（`tried` 照常带）：冲突不在脚本里，AI 修复（不许改用户脚本）、转写、换环境都改变不了它——原来落到第 5 条
给 `ai_fix`，用户点两次都是空跑。闭集与字段表不变，只多一条 golden 向量；失败卡的错误文案（指向「项目接入状态」里的手工指认）不变。
「同名不同目录的两份脚本自动分开登记」是另一件事，单独立 ADR。看护 `tests/test_fixrouter.py::test_stem_ownership_conflict_is_never_routed_to_ai`。

## 修订 2026-11-10：失败卡的出口不是死胡同（产品负责人裁决：用户都是小白，失败只落三种结局）

后端路由 **`fixrouter.choose` 不变**（闭集、字段表、golden 向量都不动）；这一批是 remedy 之上的**呈现层排序**与几处「只翻译」的补齐，
判据没有搬进前端（remedy 仍是后端说的那一个）：

1. **没连 AI（`connect_ai`）**：「使用你的 AI 来修复」点下去只是去设置页，原来想做的事没成。发送入口开着（前端自己的一个事实
   `PrepContext.canSendReport` = `diagSendStore.capability !== null`，设置页同一判据）时，主按钮是「发给我们看看」（`feedback` / `sendUs`），
   AI 降为次按钮；入口关着维持原样。已连 AI（`ai_fix`）不变。这是同一个 remedy 的按钮排序，不是新的路由结论，所以不改 `fixrouter.py`。
2. **图名归属冲突不摆 AI 次按钮**：只限 `not_registered` 卡且 remedy 为 `feedback`（冲突不在脚本里，AI 修不了，见上一条修订 2026-11-02）。
   其余 `feedback`（修法走满、缺的包认不出）的 AI 次按钮照旧——「每次失败都出」的裁决不在这一批收窄。
3. **`multiple_stem_conflict`**：remedy 仍是 `feedback`，但卡片（`not_registered`）保留自己的主按钮「打开接入中心」——那里指定用哪个才是真能解决的路。
4. **必败的「再试一次」**：`interpreter_cache_denied` 后端没给 `switch`、`change_python` 但 `to` 为空（失败卡 / blocked）时，发送入口开着则主按钮是「发给我们看看」。
5. **准备卡对几个码直接说 `errors:backend.<code>` 那句人话**（`output_folder_read_only`、`script_exited`、没有修复令牌的 `import_folder_unreadable`），
   原始报错留在详情里；`blocked` 的一句话是后端给的原因（`engine.dependencyBlocked_*`，与依赖弹窗同一张表），声明里有装不了的几行 / 目标环境查不了时
   主按钮是「换用我的 Python」/「打开设置」，其余确定性原因不再把必败的「重新检查」当主按钮。
6. **跑完没出图 + 缺数据**：后端 `preparation._stem_missing` 以前只带 `workdir_hint`、丢了 `pool.missing_stem_error` 算好的 `missing_input`，
   所以准备会话里 `no_figures_captured*` 没有 `input_location` 需求；现在一并带上（载荷与渲染入口同一份），卡片走与 `missing_data` 相同的指认出口。
   「只复制现成图片」「位图脚本」两种提示仍排在前面（#1823 不回退）。

## 修订 2026-12-01：Windows 系统安全策略拦下编译扩展不再走必败的修法（TVD-4H2M）

开着「智能应用控制」（或 WDAC / AppLocker / 组策略）的 Windows 拒绝装载没有签名的 `.pyd`，CPython 报
`ImportError: DLL load failed while importing <名字>: <系统文案>`。此前它是普通 `script_error`：路由给 AI，AI 提议换 Python、装包
（新环境里 pip 装出来的 `.pyd` 同样没签名、同样被拦），提示词 3k 还把 `DLL load failed` 当缺 VC++ 运行库的信号——全是必败的修法。

1. **事实**：识别只有一处 `bridgeboot.os_policy_block_facts`（safe worker 与 native bridge 共用，纯标准库）。异常链里的 `ImportError` 消息是
   CPython 加载器的形状，且系统文案等于**本进程** `ctypes.FormatError(号)` 对闭集 `OS_POLICY_WINERRORS`（与壳共用 `tests/golden/windows_policy_blocks.json` 验证，ADR 0130） 的结果（两边都用
   FormatMessageW 的默认语言，与界面语言无关，不匹配任何字面量）；另认 `DLL load failed with error code <号> while importing <模块名>` 的回退形状。公开事实
   `os_policy_block = {winerror, policy, module?}`，不带路径与系统文案；`module` 取被拦文件相对所在 `sys.path` 目录的顶层段，敏感运行与
   缺依赖模块名同一条带出纪律。父进程 `pool.os_policy_block_error` → 稳定码 **`module_blocked_by_os_policy`**（先于缺依赖判）。
2. **路由**：与 `interpreter_cache_denied` 同一条出口——`change_python`（`to: null, env: null`），排在 AI 之前；失败的是 Tavotto 自己的解释器时
   `preparation` 给不出要清的选择层，主按钮按修订 2026-11-10 第 4 条落到「发给我们看看」。**新增一条**：`change_python` 这次运行已走过仍是这个码，
   直接 `feedback`，不落进 AI（`interpreter_cache_denied` 的既有行为不变）。golden 向量多两条，闭集与字段表不变。
3. **呈现**：失败卡（`os_policy`）只说 `errors:backend.module_blocked_by_os_policy*` 那一句（按策略类别与有无模块名四选一，`api.backendTextKey`
   唯一出处），不摆 AI 次入口；不建议用户关闭任何系统安全功能。
4. **修复 Agent**：提示词 3k 收窄（`DLL load failed` 只有点名 VCRUNTIME140 / MSVCP140 / VCOMP140 或带 `needs_system_component` 才算缺系统组件），
   新增 3l：报告码是 `module_blocked_by_os_policy` 时什么都不改、一句话说明后 `not_fixed`；`change_python` 工具对这个码硬拒绝。
5. 不在本修订内：`.pyd` / 安装包的签名（另一个 PR）；装包后的导入核验（`deprepair.probe_imports`）暂不产出这条事实。

## 修订 2026-12-10：脚本出错卡（UX 3.1）只改前端排序与文案

`error.code === 'script_error'` 的通用失败卡，按 `remedy` 重排按钮（`REMEDY_KINDS` 与 golden 不动，只翻译）：「每次失败都出 AI 入口」照旧——`feedback` 也按「是否已连 AI」摆「复制修复说明」或「交给 AI 修复」，发送问题反馈留在技术详情。
`recovery_params` 的 `script_error` 分支新增 `line` / `exception` / `excerpt`；`excerpt` 含用户源码，只进本机前端，不进遥测与诊断包（`tests/test_script_error_site.py` 守着）。
**偏离附录 B 3.2 一处**：复制成功后的提示不用 `Notice` 原语（灰底块），改为无底色的一行灰字——维护者「不要带底色的状态文字块」的规则优先。
