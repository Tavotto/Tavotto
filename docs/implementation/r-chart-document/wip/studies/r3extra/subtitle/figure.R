library(ggplot2)
d <- data.frame(site=c("Jan","Jun","Oct"),value=c(10,7,1),word=c("January","June","October"))
p <- ggplot(d,aes(site,value)) + geom_col(fill="#437B78",width=.71) +
    geom_text(aes(label=word),colour="#8D421F",vjust=-2.1,size=3.9) +
    theme_minimal(base_size=11) + labs(title="Visits",subtitle="January",x="Month",y="Total")
print(p)
