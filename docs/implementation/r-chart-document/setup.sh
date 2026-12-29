#!/usr/bin/env bash
# 云端环境准备（Ubuntu 或 Debian，x86_64）：在仓库根目录运行，需要 root 或 sudo。装 R、R 包、系统库与 Python 依赖。
set -euo pipefail
as_root() { if [ "$(id -u)" = 0 ]; then "$@"; else sudo "$@"; fi; }
[ "$(id -u)" = 0 ] || command -v sudo >/dev/null || { echo "需要 root 或 sudo"; exit 1; }
. /etc/os-release
case "$ID" in
  ubuntu)
    CRAN_REPO="https://cloud.r-project.org/bin/linux/ubuntu ${VERSION_CODENAME}-cran40/"
    CRAN_KEY="https://cloud.r-project.org/bin/linux/ubuntu/marutter_pubkey.asc" ;;
  debian)
    CRAN_REPO="https://cloud.r-project.org/bin/linux/debian ${VERSION_CODENAME}-cran46/"
    # CRAN 的 Debian 说明页给出的签名公钥指纹
    CRAN_KEY="https://keyserver.ubuntu.com/pks/lookup?op=get&search=0xBA4EE5DE858FFFA7CFD8563908FC7B745769E9E4" ;;
  *) echo "只支持 Ubuntu 与 Debian，当前是 $ID"; exit 1 ;;
esac
as_root apt-get update -qq
as_root env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
  ca-certificates curl gpg librsvg2-bin fonts-liberation fontconfig
curl -fsSL "$CRAN_KEY" | gpg --dearmor | as_root tee /usr/share/keyrings/cran.gpg >/dev/null
echo "deb [signed-by=/usr/share/keyrings/cran.gpg] $CRAN_REPO" \
  | as_root tee /etc/apt/sources.list.d/cran.list >/dev/null
as_root apt-get update -qq
as_root env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends r-base-core
# 预编译包，几十秒装完；从源码编译要十几分钟。R 按浏览器标识决定给不给预编译包。
as_root env PPM="https://packagemanager.posit.co/cran/__linux__/${VERSION_CODENAME}/latest" Rscript -e '
  options(repos = Sys.getenv("PPM"), HTTPUserAgent = sprintf("R/%s R (%s)", getRversion(),
    paste(getRversion(), R.version$platform, R.version$arch, R.version$os)))
  packages <- c("ggplot2", "svglite", "jsonlite", "dplyr", "tidyr", "readr", "ragg", "Cairo")
  install.packages(packages, quiet = TRUE)
  for (p in packages) if (!requireNamespace(p, quietly = TRUE)) stop("无法载入测试需要的 R 包 ", p)'
python -m pip install -q -e ".[dev,worker]"
python scripts/fetch_fonts.py
Rscript -e 'cat(R.version.string, "| ggplot2", as.character(packageVersion("ggplot2")), "| svglite", as.character(packageVersion("svglite")), "\n")'
python -c 'import matplotlib, numpy; print("matplotlib", matplotlib.__version__, "numpy", numpy.__version__)'
