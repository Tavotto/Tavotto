## 基线与风险

<!-- 审查人第一眼要看的几行。分层规则与它决定的入队方式见 docs/ci/pr-review-tiers.md。 -->

- Base / head：`main @ <sha>` → `<head sha>`
- 风险等级：低 / 中 / 高 —— 理由：<!-- 纯文档 / 纯测试 / 逐字搬家且分发表逐字节相同 = 低；改行为、协议、CI 拓扑、控制流 = 中高 -->
- 标签：`risk:low` / `risk:normal` / `risk:high`（与上一行一致；低档不叫 Codex，中高档 fast 档绿后只 `@codex review` 一次）
- 唯一目的：<!-- 一句话；一个 PR 只做一件事 -->
- 非目标：<!-- 有意不做、留给别的 PR 的 -->
- 受影响契约：<!-- 同源对 / ADR / docs/rules 里的哪几条；没有就写「无」 -->

## 并行开发

<!-- 与其他 open PR 无关时整段删掉。冲突域与两种协作形态见 docs/ci/parallel-prs.md。 -->

- Depends on: <!-- 阻塞本 PR 的 PR/issue 编号 -->
- Stack parent: <!-- stacked PR 的下层分支；没有就删 -->
- Conflict domain: <!-- 「PR conflict domains」检查报出的域名，如 mcp-widget -->
- 是否修改受管生成物（canvas.html / playground 产物）：
- 生成物是否已在**最终源码状态**上重新生成（train 只重建一次）：
- 是否需要 train branch：

## What this changes

<!-- What a user would notice, or what boundary this moves. One or two sentences. -->

## Why

<!-- The reasoning, or the symptom this fixes. For a fix, say what the user saw:
     "double-clicking a panel did nothing" beats "handle None in build_manifest". -->

Fixes #

## Third-Path Review

<!-- 方案形状触发时才填：禁用 / 置灰能力、让用户在两个有缺陷的选项间选、降保真换性能、错误改警告或
     只改文档、加白名单 / 特例、同类问题修过两轮仍冒新边界、两处对同一事实结论不同、复刻外部系统规则……
     全文与触发清单：docs/rules/repo/third-path-review.md。不触发就整节删掉。
     temporary_mitigation / promising_unverified：用 Refs #N，不写 Fixes / Closes。
     结构自检：python scripts/dev/third_path_review.py --pr <N> -->

- 结论：<structural_solution_found / promising_unverified / necessary_tradeoff / temporary_mitigation / not_applicable>
- 用户目标：<最终希望用户能做什么>
- 现有冲突：<为什么现有方案必须牺牲某项能力>
- 共同前提：<现有各选项共享的那个架构前提>
- 第三路径候选：<研究过的结构性替代，含被实测排除的>
- 证据：<复现 / 反证用例 / 实验，标明等级：代码推断 / 本地复现 / 真实集成 / 跨平台 CI / 真机 / 未验证>
- 最终决定：<为什么选这个>
- 遗留限制：<仍未实现的目标与退出条件；没有写「无」>
- 跟踪：<#根因 issue；temporary_mitigation / promising_unverified 必填>

## 新路径 / 替换路径

<!-- 本 PR 替换一条路径、加一条并行路径或回退路径（做同一件事的第二条路）时才填；不触发就整节删掉。
     全文：docs/rules/repo/predicate-subject.md「新写一条做同一件事的路径」（错题本 L-165）。
     旧路径已有的每一项防护与身份——入口、字节来源、模块名、argv、敏感标记、符号链接处理、拒绝名单、
     校验 / 指纹……——列一行，新路径上各指一个反证用例；写「沿用原样」的也要有用例覆盖。 -->

- 旧路径：<!-- 文件:函数 -->
- 新路径：<!-- 文件:函数 -->

| 旧路径已有的防护 / 身份 | 新路径怎么保持 | 反证用例（拿掉它会红） |
| --- | --- | --- |
|  |  |  |

## How it was verified

<!-- Tick what you ran; delete what doesn't apply. -->

- [ ] `.venv/bin/python -m pytest`
- [ ] `cd web && pnpm test`
- [ ] `cd web && pnpm build` (this is the real type check — `tsc --noEmit` passes unconditionally here)
- [ ] `cd workerd && cargo test && cargo clippy --all-targets -- -D warnings && cargo fmt --check`
- [ ] Tried it in the running app
- [ ] Not needed, because:

### 定向测试与反证

<!-- 新增 / 改动的每条判据：拿掉修复（或打一个变异）它红不红，结论按退出码。
     写成「变异 → 结果」的表；没有新判据就写「无新判据」。 -->

### 未验证范围

<!-- 明确没跑 / 跑不到的：别的平台、别的 matplotlib 档、真机、真网络……
     没有也写「无」，不要留空。 -->

### 回滚

<!-- `git revert` 就够，还是有产物 / 数据 / 设置要一起退？ -->

## Contributor agreement

- [ ] I have completed the Tavotto CLA process, or this PR is made by an account
      explicitly exempt under the repository's CLA policy
      (`.github/cla-policy.json`).

<!-- This checkbox is a reminder, not a signature. It has no legal effect and CI
     does not read it — the `Contributor licence (CLA)` check reads the real
     signature record. See docs/legal/CLA_INDIVIDUAL.md; if your employer owns
     the work, docs/legal/CLA_CORPORATE.md. -->

## Checklist

- [ ] User-visible feature added → registered in `docs/features/registry.json` with at least one real-browser e2e tagged `@feature:<id>`; feature removed or weakened → its entry set to `"status": "removed"` (reason / date / approved_by, never deleted) and this PR labelled `feature:removal` (ADR 0097, `docs/rules/ci/feature-registry.md`)
- [ ] A bug that only reproduces on Windows was turned into a case in `tests/test_windows_regressions.py` first, and that case was seen failing
- [ ] Nothing new imports `pymupdf` outside `src/tavotto/pdfbackend/`
- [ ] Nothing Flask imports gained a non-stdlib dependency (`engine/registry.py`, `pool.py`, `ai_bridge.py`, `config.py`, `updater.py`, `runtime.py`)
- [ ] Dual-source pairs changed on both sides — `engine/patchspec.py` ↔ `workerd/src/patchspec.rs`, `lib/richText.ts` ↔ `richtext.py`, `lib/shapeGeometry.ts` ↔ the geometry in `pymupdf_backend.py`
- [ ] A new Tauri command was registered in all three places (`build.rs`, the capability of the window that should get it — `capabilities/main.json` for the main window, `remote-*.json` for the remote-instance window — and `generate_handler`) — miss one and the call is silently rejected
- [ ] A performance claim points at a number in `docs/perf-baseline.md`

<!-- None of these are style rules; each one cost a real bug to establish.
     CONTRIBUTING.md has the short version, CLAUDE.md the full reasoning. -->
