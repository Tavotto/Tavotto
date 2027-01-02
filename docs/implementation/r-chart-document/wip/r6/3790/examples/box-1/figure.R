suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(arm=rep(c("A","B","C"),c(9,5,1)), y=c(-1,2,3,3,4,4,4,7,14,-4,-4,-4,-4,NA,2))
p <- ggplot(d,aes(arm,y)) +
    geom_boxplot(varwidth=TRUE,na.rm=TRUE,staplewidth=.62,fill="#339789",alpha=.5,colour="#3E6F71") +
    theme_bw() + labs(x="Trial",y="Response",title="Data spread")
print(p)
