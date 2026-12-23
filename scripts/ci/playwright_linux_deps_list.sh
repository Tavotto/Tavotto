#!/usr/bin/env bash
# 列出 `playwright install --with-deps` 在本机会交给 apt 装的包（一行一个），不安装任何东西。
# 用法（在 web/ 里，pnpm install 之后）：playwright_linux_deps_list.sh <输出文件> <浏览器…>
#
# 包清单的出处只有当前版本的 Playwright：这里让 `playwright install-deps` 照常拼出那条
# `sudo -- sh -c "apt-get update&& apt-get install …"`，用桩 sudo 把它截下来。仓库里不手抄清单——
# 升级 Playwright 后手抄的那份会少装包。认不出命令形状就非零退出，不猜。
# 装交给 install_tauri_linux_deps.sh（限时、换镜像、.deb 缓存）。
set -euo pipefail

out="${1:?用法：playwright_linux_deps_list.sh <输出文件> <浏览器…>}"
shift
(($# > 0)) || { echo "::error::没有指定浏览器" >&2; exit 1; }
# root 下 Playwright 不经 sudo、直接 `sh -c` 装包，桩拦不住。
[ "$(id -u)" != 0 ] || { echo "::error::请用非 root 用户列包" >&2; exit 1; }

stub_dir="$(mktemp -d)"
trap 'rm -rf "$stub_dir"' EXIT
cat >"$stub_dir/sudo" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "${@: -1}" >"$CAPTURE"
STUB
chmod +x "$stub_dir/sudo"

CAPTURE="$stub_dir/command" PATH="$stub_dir:$PATH" pnpm exec playwright install-deps "$@" >&2

marker="apt-get install -y --no-install-recommends "
command_line="$(cat "$stub_dir/command" 2>/dev/null || true)"
case "$command_line" in
  *"$marker"*) ;;
  *) echo "::error::认不出 Playwright 的安装命令，列不出系统依赖：${command_line:-（没有调用 sudo）}" >&2; exit 1 ;;
esac
# shellcheck disable=SC2086 # 按空白切成一个个包名
printf '%s\n' ${command_line##*"$marker"} >"$out"
# 每一行都得像包名；混进了别的命令或参数就不能当清单用。
if grep -qvE '^[a-z0-9][a-z0-9.+-]*$' "$out"; then
  echo "::error::安装命令里有不像包名的内容：$command_line" >&2
  exit 1
fi
echo "Playwright 要的系统依赖共 $(wc -l <"$out" | tr -d ' ') 个包" >&2
