library(ggplot2)
d <- data.frame(site=c("A","B","C","D"),value=c(3,12,4,-2),word=c("3","12","4","-2"))
p <- ggplot(d,aes(site,value)) + geom_col(fill="#437B78",width=.71) +
    geom_text(aes(label=word),colour="#8D421F",vjust=-.56,size=3.95) +
    theme_minimal(base_size=11) + labs(title="Net count",x="Site",y="Difference")
print(p)
