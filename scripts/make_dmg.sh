#!/bin/sh
# 把 dist/Tavotto.app 打成带品牌安装界面的 .dmg。
#
# 仍只用 macOS 自带工具（hdiutil / osascript / SetFile），CI 上零依赖：
#   1. 暂存目录：.app + Applications 快捷方式 + .background/ 背景图 + 卷图标
#   2. 先建可写 UDRW 镜像并挂载，用 Finder 脚本摆好窗口（背景 / 图标位置 /
#      去工具栏），版式落进 .DS_Store
#   3. 转成压缩只读 UDZO 出货
# 背景图是提交在仓库里的 assets/brand/dmg-background.png（重出跑
# scripts/build_dmg_background.py），图标落点与那张图上的箭头严格同源。
# Finder 脚本失败（无窗口会话等）只降级成朴素版式，绝不让发布链路挂掉。
#
# hdiutil 在托管 macOS runner 上偶发 "Resource busy"（磁盘映像辅助进程 / Spotlight /
# XProtect 占着镜像，issue #1911）。每个 hdiutil 调用都走 hdi_retry：逐步写日志到
# stderr、失败时打印退出码与 hdiutil 原话、有界重试（4 次，退避 2/4/8 秒），
# 重试前清掉残留挂载 / 半成品。重试只对付偶发，最终失败仍以非零退出并给出
# ::error:: 行——绝不吞错。
#
# 用法： scripts/make_dmg.sh <dist 目录> <输出 dmg 路径> [应用名，默认 Tavotto；测试版传 "Tavotto Beta"]
set -eu

DIST="${1:?用法: make_dmg.sh <dist 目录> <输出 dmg>}"
OUT="${2:?用法: make_dmg.sh <dist 目录> <输出 dmg>}"
NAME="${3:-Tavotto}"
APP="$DIST/$NAME.app"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
BG="$ROOT/assets/brand/dmg-background.png"
ICNS="$ROOT/assets/icon/icon.icns"
[ "$NAME" = "Tavotto" ] || ICNS="$ROOT/assets/icon/beta/icon.icns"   # 卷图标跟着应用走
VOL="$NAME"

[ -d "$APP" ] || { echo "找不到 $APP" >&2; exit 1; }

STAGE="$(mktemp -d)"
RW="$(mktemp -d)/tavotto-rw.dmg"
trap 'rm -rf "$STAGE" "$(dirname "$RW")"' EXIT

MOUNT="/Volumes/$VOL"
HDI_LOG="$(dirname "$RW")/hdiutil.log"
HDI_MAX=4
HDI_BACKOFF="${MAKE_DMG_BACKOFF_BASE:-2}"   # 退避起点（秒），测试里可置 0
HDI_SOFT=0                                  # 1：最终失败只告警、交给调用方兜底

log() { echo "[make_dmg] $*" >&2; }

# 残留同名卷（上一次异常退出 / 镜像辅助进程还占着）：尽力强制卸载，失败不致命。
hook_force_detach_stale() {
  if [ -d "$MOUNT" ]; then
    log "清理残留挂载 $MOUNT"
    hdiutil detach "$MOUNT" -force >/dev/null 2>&1 || true
  fi
}
hook_create() { rm -f "$RW"; }
hook_convert() { hook_force_detach_stale; rm -f "$OUT"; }

# hdi_retry <阶段名> <重试前钩子函数|-> hdiutil <参数…>
hdi_retry() {
  phase="$1"; hook="$2"; shift 2
  attempt=1
  delay="$HDI_BACKOFF"
  while :; do
    log "${phase}（第 ${attempt}/${HDI_MAX} 次）：$*"
    rc=0
    "$@" >"$HDI_LOG" 2>&1 || rc=$?
    [ "$rc" -eq 0 ] && return 0
    echo "::warning::make_dmg: ${phase} 失败（退出码 ${rc}，第 ${attempt}/${HDI_MAX} 次）：$*" >&2
    sed 's/^/    hdiutil: /' "$HDI_LOG" >&2 || true
    if [ "$attempt" -ge "$HDI_MAX" ]; then
      if [ "$HDI_SOFT" = 1 ]; then return "$rc"; fi
      echo "::error::make_dmg: ${phase} 重试 ${HDI_MAX} 次仍失败（最后退出码 ${rc}）：$*" >&2
      return "$rc"
    fi
    log "${phase}：${delay}s 后重试"
    sleep "$delay"
    [ "$hook" = "-" ] || "$hook"
    delay=$((delay * 2))
    
    attempt=$((attempt + 1))
  done
}

cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"   # 拖拽安装的目标
if [ -f "$BG" ]; then
  mkdir "$STAGE/.background"
  cp "$BG" "$STAGE/.background/background.png"
fi

# 可写镜像：留出余量给 .DS_Store
SIZE_KB=$(du -sk "$STAGE" | cut -f1)
hdi_retry create hook_create hdiutil create -volname "$VOL" -srcfolder "$STAGE" -ov -format UDRW \
  -size "$((SIZE_KB / 1024 + 64))m" "$RW"

# 上一次异常退出可能残留同名卷
hook_force_detach_stale
hdi_retry attach hook_force_detach_stale hdiutil attach "$RW" -noautoopen

# Finder 摆版式：窗口 660×400、图标 128、背景图、App 与 Applications 左右对位
# （坐标与 build_dmg_background.py 里的箭头同源：165,190 → 495,190）。
# Finder 认识新卷需要一拍，偶发 "disk not found"——重试而不是一次定生死。
layout_ok=0
log "layout：Finder 摆版式"
for i in 1 2 3; do
  sleep "$i"
  if osascript <<APPLESCRIPT
tell application "Finder"
  tell disk "$VOL"
    open
    set current view of container window to icon view
    set toolbar visible of container window to false
    set statusbar visible of container window to false
    set the bounds of container window to {200, 120, 860, 548}
    set opts to the icon view options of container window
    set icon size of opts to 128
    set text size of opts to 13
    set arrangement of opts to not arranged
    set background picture of opts to file ".background:background.png"
    set position of item "$NAME.app" of container window to {165, 190}
    set position of item "Applications" of container window to {495, 190}
    close
    open
    update without registering applications
    delay 1
    close
  end tell
end tell
APPLESCRIPT
  then layout_ok=1; break; fi
  echo "· Finder 版式第 $i 次尝试失败，重试…" >&2
done
[ "$layout_ok" = 1 ] || echo "⚠ Finder 版式设置失败，dmg 将使用朴素版式（不影响安装）" >&2

# 卷图标放在 Finder 版式**之后**：hdiutil -srcfolder 阶段与 Finder 的窗口
# update 都会把它吞掉（实测），最后落位 + Custom icon 属性位才留得住。
# SetFile 缺席（无 Xcode CLT）就跳过，只影响卷图标不影响安装。
if [ -f "$ICNS" ]; then
  cp "$ICNS" "$MOUNT/.VolumeIcon.icns" || true
  command -v SetFile >/dev/null 2>&1 && SetFile -a C "$MOUNT" || true
fi
sync
# 先温和卸载（有界重试），仍不行再强制；强制也失败才算失败。
HDI_SOFT=1
if ! hdi_retry detach - hdiutil detach "$MOUNT"; then
  HDI_SOFT=0
  hdi_retry detach-force - hdiutil detach "$MOUNT" -force
fi
HDI_SOFT=0

rm -f "$OUT"
hdi_retry convert hook_convert hdiutil convert "$RW" -format UDZO -imagekey zlib-level=9 -o "$OUT"

echo "✓ $OUT  $(du -h "$OUT" | cut -f1)"
