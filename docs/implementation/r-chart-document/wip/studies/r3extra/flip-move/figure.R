library(ggplot2)
d <- data.frame(site=c("A","B","C","D"),value=c(-3,-8,6,12),word=c("one","two","three","four"))
p <- ggplot(d,aes(site,value)) + geom_col(fill="#437B78",width=.71) +
    geom_text(aes(label=word),colour="#8D421F",hjust="inward",vjust="inward",size=3.35) +
    theme_minimal(base_size=11) + coord_flip() + labs(title="Balance",x="Site",y="Value")
print(p)
