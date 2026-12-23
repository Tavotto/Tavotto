---
level: feature
area: agents
---
## [en] AI editors can turn a bitmap-library figure into an editable Matplotlib script

In Codex, Claude Code and other connected AI editors, the assistant can now convert a figure drawn with Pillow, OpenCV, plotly, ROOT, hand-written SVG, R or MATLAB into an editable Matplotlib script. The assistant writes the new script, and Tavotto checks it and shows it next to your original figure. Nothing is added to your project until you agree: then the new script is created beside the original as `<name>_matplotlib.py`, and your original script is never changed or overwritten. While converting, the script and the preview images are shared with the AI you use in your editor. If the new script needs a package that is missing, the assistant is pointed to the repair tool instead of installing it for you.

## [zh] AI 编辑器可以把位图库画的图转成可编辑的 Matplotlib 脚本

在 Codex、Claude Code 等已连接的 AI 编辑器中，助手现在可以把用 Pillow、OpenCV、plotly、ROOT、手写 SVG、R 或 MATLAB 画的图，转成可编辑的 Matplotlib 脚本。新脚本由助手撰写，Tavotto 负责检查，并与你的原图并排展示。你同意之前，项目里不会新增任何文件；同意后，新脚本会以 `<原名>_matplotlib.py` 新建在原脚本旁，原脚本不会被修改或覆盖。转换期间，读到的脚本和预览图会交给你在编辑器里使用的 AI。新脚本若缺少某个包，助手会被引导去使用修复工具，而不会替你安装。
