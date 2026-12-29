---
level: fix
area: pro
---
## [en] Panel letters written one per figure are recognized

When several single-plot figures arranged together carry one letter each in their titles, such as “(a) Signal” and “(b) Response”, and the letters form one series, Auto layout now uses them. Letters follow the reading order and no second set is added. If letters repeat, skip or appear on only one figure, the titles are left as they are.

## [zh] 每张图各写一个序号时也能识别

一起排版的多张单图，标题里各写一个「(a) 信号」「(b) 响应」这类序号、合起来恰好成一套时，一键排版现在会沿用它们：按阅读顺序编号，不再另加一套。序号有重复、有缺漏，或只有一张图带序号时，标题保持原样。
