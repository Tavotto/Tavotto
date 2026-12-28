---
level: fix
area: r
---
## [en] Write styles to R scripts that end with Chinese text

“Write styles to the R script” no longer refuses a script whose plot assignment ends on a line containing Chinese, full-width punctuation or emoji, such as an axis title. A trailing semicolon on that line is accepted too.

## [zh] 图形代码末行含中文时，也能将样式写入 R 脚本

绘图赋值语句的最后一行含中文、全角标点或表情符号（例如中文轴标题）时，「将样式写入 R 脚本」不再被拒绝。该行末尾有单独的分号时也可以写入。
