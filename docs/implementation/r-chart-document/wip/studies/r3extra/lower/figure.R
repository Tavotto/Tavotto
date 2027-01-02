library(ggplot2)
d <- data.frame(site=c("A","B","C"),value=c(-7,2,8),word=c("pgy","two","eight"))
p <- ggplot(d,aes(site,value)) + geom_col(fill="#437B78",width=.71) +
    geom_text(aes(label=word),colour="#8D421F",vjust=1.05,size=4.2) +
    theme_minimal(base_size=11) + scale_y_continuous(expand=expansion(mult=c(.01,.08))) + labs(x="Zone",y="Flow")
print(p)
