suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(group=rep(c("red","gold"),c(7,10)), r=c(-2,1,2,2,3,4,NA,-1,-2,-1,0,0,1,1,1,3,4))
p <- ggplot(d,aes(r,group)) +
    geom_violin(orientation="y",quantiles=.5,quantile.colour="#903214",quantile.linewidth=1.8,
        quantile.linetype="dotted",fill="#A1CDF8",colour="#3D5B78",alpha=.72,na.rm=TRUE,scale="count") +
    labs(y="Group",x="Residual",title="Response") + theme_classic()
ggsave("wide.svg", p, width=6.2, height=3.5, units="in")
