#!/usr/bin/env bash
# 限时重试一条**下载安装**命令（用法：retry_download.sh <命令…>）。只给装依赖用，绝不包测试。
# 每次最多 DOWNLOAD_ATTEMPT_SECONDS 秒（默认 120），共 3 次；都不成就非零退出。
set -uo pipefail

(($# > 0)) || { echo "用法：retry_download.sh <命令…>" >&2; exit 2; }
seconds="${DOWNLOAD_ATTEMPT_SECONDS:-120}"
for attempt in 1 2 3; do
  timeout -k 10 "$seconds" "$@" && exit 0
  echo "::warning::第 ${attempt} 次下载安装失败或超过 ${seconds}s：$*"
done
echo "::error::依赖安装失败（下载安装重试 3 次仍不成，测试没有执行）：$*" >&2
exit 1
