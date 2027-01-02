from __future__ import annotations

import csv
import os
import json
from pathlib import Path

D='''library(ggplot2)
d <- data.frame(arm = rep(c("Early", "Late"), each = 3),
                label = rep(c("Leaf", "Root", "Stem"), 2),
                count = c(6, 11, 15, 12, 9, 17))
'''
EXPR='''ggplot(d, aes(label, count, fill=arm)) +
  geom_col(position = "dodge", width=.76) +
  labs(title="Dry mass", x="Tissue", y="Grams") +
  theme_bw() + theme(plot.title=element_text(size=11))'''
A=D+'p <- '+EXPR+'\n'
SINGLE='''library(ggplot2)
d <- data.frame(region=c("West","North","South"), n=c(4, 7, 3))
p <- ggplot(d, aes(region,n)) + geom_col(fill="#477462") + labs(title="Samples")
'''
TITLE='fig.texts_0'
ONE='axes_0.barseries_0.bar_1'
TWO='axes_0.barseries_1.bar_2'
CASES=[]
def example(key, body, edit, *, figure=None, encoding='utf-8', crlf=False, nl=True, outputs=(), relative=False, other=False):
    body=body.strip('\n')+('\n' if nl else '')
    if crlf:
        body=body.replace('\n','\r\n')
    CASES.append(dict(key=key, script=body, edit=edit, figure=figure, encoding=encoding, crlf=crlf, nl=nl, outputs=outputs, relative=relative, other=other))
def edit(gid, prop, value):
    return dict(object=gid, prop=prop, value=value)
def fill(gid=ONE,colour="#A04524"):
    return [edit(gid,"facecolor",colour)]
example("expression",D+EXPR,[edit(TITLE,"fontsize",22)])
example("dollars",A.replace('"Early", "Late"',r'"$X$ %_A", "S_\"2\""').replace('"Leaf", "Root", "Stem"','"叶", "根", "茎"')+"p",fill(TWO),crlf=True)
example("save-default",SINGLE+'ggsave("Traces.pdf", width=9, height=7, units="cm", scale=1.5)', [edit(TITLE,"text","Phase one\nPhase two"),*fill()],outputs=("Traces.pdf",))
example("save-pixels",A+'''q <- p + ggtitle("Do not choose me")
my_save <- ggplot2::ggsave
my_save(filename="quality.png",plot=p, width=1440, height=960, units="px", dpi=240)
''',fill(),outputs=("quality.png",))
example("pdf-loop",A+'''show_groups <- function(x, filename) {
  grDevices::pdf(filename, width=7, height=5)
  on.exit(grDevices::dev.off())
  for (label in c("Survey", "Climate", "Results")) {
    chart <- x + labs(title=label)
    print(chart)
  }
}
show_groups(p, "@OUT@")
''', [edit(TITLE,"text","Climate / revised"),*fill(TWO)],figure=2,outputs=("Paper data.pdf",),other=True)
example("png-function",SINGLE+'''draw_site <- function(out) {
  png(out, width=1050, height=720, res=180)
  base::print(p)
  dev.off()
}
draw_site("样本 image.png")
''',fill(),outputs=("样本 image.png",))
example("device-svg",A+'''grDevices::svg("study.svg", onefile=TRUE, width=4.75,height=3.5)
print(p)
print(p + ggtitle("Selected"))
dev.off()
''',fill(TWO),figure=2,outputs=("study.svg",),other=True)
example("table",'''library(ggplot2)
library(dplyr)
prepared <- readr::read_csv("表格 输入.csv", show_col_types=FALSE) %>%
  filter(Area != "Discard") %>%
  tidyr::pivot_longer(cols=c(Day, Night), names_to="period", values_to="growth")
p <- prepared %>% ggplot(aes(Area, growth, fill=period)) +
  geom_col(position="dodge") + labs(title="Growth by period") +
  theme_classic()
ggplot2::ggsave(plot=p, filename="table.svg", width=6.5, height=4.25)
''',fill(),outputs=("table.svg",),relative=True)
example("native-pipe",'''design <- function() ggplot2::theme_minimal() +
  ggplot2::theme(plot.title=ggplot2::element_text(color="#346169"))
ggplot2::theme_set(design())
ggplot2::update_geom_defaults("col", list(fill="#468793"))
draw <- function(table) table |>
  ggplot2::ggplot(ggplot2::aes(letter, score)) +
  ggplot2::geom_col() +
  ggplot2::ggtitle("Scores")
data.frame(letter=LETTERS[1:4],score=c(5,4,7,6)) |> draw()
''',fill(),nl=False)
example("state",'''library(ggplot2)
theme_set(theme_classic())
update_geom_defaults("col", list(fill="#2B6371"))
d <- data.frame(group=c("Small", "Medium", "Large"), n=c(3, 10, 6))
p <- ggplot(d, aes(group, n)) + geom_col() + ggtitle("Before")
print(p)
theme_set(theme_bw())
update_geom_defaults("col", list(fill="#C98345"))
p + ggtitle("After")
''',fill(),figure=1,other=True)
example("legacy-encoding",SINGLE.replace('"West","North","South"','"西南","东北","南方"').replace('"Samples"','"区域样本量"')+'# 一张带注释的样本图\np # 中文注释', [edit(TITLE,"text","样本与基准")],encoding="gbk",crlf=True,nl=False)
example("negative",A.replace("6, 11, 15", "-6, 11, 15")+"p",fill())
example("missing",A.replace("6, 11, 15", "6, NA, 15")+"p",fill())
example("list-save",A+'''ggsave("several.pdf", plot=list(p, p + ggtitle("Collected")), width=6,height=4)''',fill(),figure=2,outputs=("several.pdf",),other=True)
example("counts",'''library(ggplot2)
data.frame(hour=c("Morning","Night","Morning","Noon","Morning","Night")) |>
  ggplot(aes(hour)) + geom_bar(fill="#426A81") + ggtitle("Frequency")
''',[edit(TITLE,"text","Time of day\nIntervals"),*fill()])
example("utf8-bom",A+'''ggplot2::ggsave(plot=p, filename = "结果.svg", width = 135, height = 98, units = "mm")
''',fill(),encoding='utf-8-sig',outputs=("结果.svg",))
example("reused",A+'''p
ggplot2::ggsave("first.svg",width=6,height=4)
ggplot2::ggsave("last.svg", width=5,height=3)
''',[edit(TITLE,"text","Harvest"),*fill(TWO)],figure=1,outputs=("first.svg","last.svg"),other=True)
example("bad-script",D+'stop("not safe to show this error")',fill())
example("other-geometry",D+'ggplot(d, aes(label, count)) + geom_point()',fill())
example("two-layers",A+'p+geom_point()',fill())
if __name__=='__main__':
    print(len(CASES), [c['key'] for c in CASES])
