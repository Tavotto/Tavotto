library(ggplot2)
d <- data.frame(site=c("Q1","Q2","Q3"),value=c(2,6,4),word=c("flat","upturn","end"))
p <- ggplot(d,aes(site,value)) + geom_col(fill="#437B78",width=.71) +
    geom_text(aes(label=word),colour="#8D421F",angle=-31,hjust=.5,vjust=-.34,size=4) +
    theme_minimal(base_size=11) + labs(title="Change",x="Period",y="Rate")
print(p)
