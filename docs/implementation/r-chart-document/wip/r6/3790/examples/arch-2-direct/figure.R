suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(group=rep(c("甲","乙"),each=8), score=c(2,3,3,4,4,5,6,NA,2,2,2,3,4,5,7,9))
p <- ggplot(d,aes(group,score)) +
    geom_violin(scale="width",adjust=.8,na.rm=TRUE,fill="#59B799",colour="#35404F",alpha=.67) +
    theme_minimal(base_family="Noto Sans CJK SC") + labs(title="样本分布",x="批次",y="读数")
svglite::svglite("wide.svg",width=5,height=4)
print(p)
invisible(dev.off())
