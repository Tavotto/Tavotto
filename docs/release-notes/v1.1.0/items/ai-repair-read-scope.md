---
level: breaking
area: fix-ai
---
## [en] AI repair can now look outside your home folder

While diagnosing a problem in the Tavotto window, AI repair can read files anywhere on your computer, such as Python or R installations under /usr, /opt or Program Files, not only your home folder and the project. Credentials, private keys, `.env` files and browser profiles are still never read, and what is read is redacted before it reaches the AI you connected.

## [zh] AI 修复现在可以查看主目录以外的位置

在 Tavotto 窗口里用 AI 修复排查问题时，可以读取电脑上任意位置的文件，例如 /usr、/opt 或 Program Files 下的 Python、R 安装，不再只限主目录和项目。凭据、私钥、`.env` 文件和浏览器资料仍然一律不读，读到的内容照旧先脱敏，再交给您连接的 AI。
