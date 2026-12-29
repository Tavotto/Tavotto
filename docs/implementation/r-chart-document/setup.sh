#!/usr/bin/env bash
# 云端环境准备（Ubuntu，x86_64）：在仓库根目录运行。装 R、R 包、系统库与 Python 依赖。
set -euo pipefail
as_root() { if [ "$(id -u)" = 0 ]; then "$@"; else sudo "$@"; fi; }
. /etc/os-release
as_root apt-get update -qq
as_root env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends \
  ca-certificates curl gpg librsvg2-bin fonts-liberation fontconfig
curl -fsSL https://cloud.r-project.org/bin/linux/ubuntu/marutter_pubkey.asc | gpg --dearmor | as_root tee /usr/share/keyrings/cran.gpg >/dev/null
echo "deb [signed-by=/usr/share/keyrings/cran.gpg] https://cloud.r-project.org/bin/linux/ubuntu ${VERSION_CODENAME}-cran40/" \
  | as_root tee /etc/apt/sources.list.d/cran.list >/dev/null
as_root apt-get update -qq
as_root env DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends r-base-core
# 预编译包，几十秒装完；从源码编译要十几分钟。R 按浏览器标识决定给不给预编译包。
as_root env PPM="https://packagemanager.posit.co/cran/__linux__/${VERSION_CODENAME}/latest" Rscript -e '
  options(repos = Sys.getenv("PPM"), HTTPUserAgent = sprintf("R/%s R (%s)", getRversion(),
    paste(getRversion(), R.version$platform, R.version$arch, R.version$os)))
  install.packages(c("ggplot2", "svglite", "jsonlite", "dplyr", "tidyr", "readr"), quiet = TRUE)
  for (p in c("ggplot2", "svglite", "jsonlite", "dplyr", "tidyr", "readr")) stopifnot(requireNamespace(p, quietly = TRUE))'
python -m pip install -q -e ".[dev,worker]"
python scripts/fetch_fonts.py
Rscript -e 'cat(R.version.string, "| ggplot2", as.character(packageVersion("ggplot2")), "| svglite", as.character(packageVersion("svglite")), "\n")'
python -c 'import matplotlib, numpy; print("matplotlib", matplotlib.__version__, "numpy", numpy.__version__)'
