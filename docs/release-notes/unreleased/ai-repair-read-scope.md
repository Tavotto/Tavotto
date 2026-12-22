---
level: breaking
area: fix-ai
---
## [en] AI repair can now look outside your home folder

When AI repair in the Tavotto window investigates a problem, it can now read files anywhere on your computer, such as a Python or R installation under /usr, /opt or Program Files, not only your home folder and project. It still never reads credentials, private keys, `.env` files or browser profiles, and what it reads is still redacted before it is sent to the AI you connected.

## [zh] AI 修复现在可以查看主目录以外的位置

在 Tavotto 窗口里用 AI 修复排查问题时，现在可以读取电脑上任意位置的文件，例如 /usr、/opt 或 Program Files 下的 Python、R 安装，而不再只限主目录和项目。凭据、私钥、`.env` 文件和浏览器资料仍然一律不读，读到的内容照旧先脱敏，再交给你连接的 AI。
