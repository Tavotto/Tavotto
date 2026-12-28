`sample.delta` 由 `scripts/make_update_delta.py` 的 `build()` 产出：`old/` → `update_delta.rs::tests::new_tree()`，
身份 `1.0.0 → 9.9.9 / test-x86_64`。客户端（Rust）与生成侧（Python）的用例都读它，任何一侧改了格式都会红。
格式号变了才重做，并保留旧样本。
