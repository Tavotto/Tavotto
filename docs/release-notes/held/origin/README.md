# 暂不发布的 Origin 更新说明片段

打开 Origin 工程的入口默认关着，用户看不到这些功能，所以这里的片段**不进 1.1.0**
（依据：ADR 0182 修订 2026-12-26）。

入口默认打开的那个版本，**发版前要把本目录里的片段搬回 `docs/release-notes/unreleased/`**
（本 README 除外），由 `scripts/build_release_notes.py collect` 收进那一版的更新日志。

发布闸与生成器只扫 `unreleased/` 和版本目录，不扫这里。
