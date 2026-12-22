# styleops/ — 样式刷的套用规则内核（ADR 0250）

仓库级路由与不变量在根 `AGENTS.md`；规则为什么这样定在 `docs/adr/0250-style-brush.md`。

- **只决定「哪一处写成哪个号」**。颜色、字号、元素名在前端（`web/src/lib/styleBrush.ts`）先编成整数号，这里不认识
  任何单位，不分配内存，坏输入整份不算、不 panic。换算与取舍写在前端，套用规则只写在 `src/plan.rs`，不许两边各写一份。
- **不同的颜色绝不合并成一种**是产品承诺。要证的性质在 `src/proofs.rs`；改 `plan.rs` 先跑证明，有反例就改规则，
  并把反例补成 `tests/rules.rs` 的用例，不许放宽断言。证明的规模（几处、几色、几项）写在各条注释里，超出部分由
  `tests/rules.rs` 的穷举补。
- **提交的 `web/src/lib/styleops/styleops.wasm` 必须与源码逐字节一致**：改了 `src/`、`Cargo.lock` 或
  `rust-toolchain.toml` 就跑 `styleops/build.sh` 再提交。ABI 改了，`src/lib.rs` 的 `ABI_VERSION` 与
  `web/src/lib/styleops/kernel.ts` 的 `STYLEOPS_ABI` 一起加一。
- 验证：`cargo fmt --check && cargo clippy --locked --all-targets --no-deps -- -D warnings && cargo test --locked`；
  证明 `cargo kani --no-assertion-reach-checks --exact --harness proofs::<名>`（Kani 0.68.0），CI 在 `styleops-proofs.yml`。
  本机一次只跑一条并设内存上限（单条可占数 GB，并行曾耗尽 24 GB 内存），跑不下的交给 CI。
