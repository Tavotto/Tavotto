---
level: fix
area: getting-started
---
## [en] Missing packages are offered for installation before running in more conda environments

In some conda environments, Tavotto did not say that a package was missing until the script had already failed. It now recognizes these environments correctly and offers to install the missing package before the script runs.

## [zh] 更多 conda 环境可以在运行前提示缺少的包

在部分 conda 环境中，此前要等脚本运行失败后才会提示缺少某个包。现在可以正确识别这类环境，并在运行脚本前提示安装。
