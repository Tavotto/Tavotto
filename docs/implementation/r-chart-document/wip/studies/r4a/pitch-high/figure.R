library(ggplot2)
z <- data.frame(group=LETTERS[1:14],cost=c(14,7,2,5,3,4,1,9,11,13,10,6,8,12))
p <- ggplot(z,aes(group,cost,fill=group)) + geom_col() + labs(title="Workload") + theme_bw() +
 theme(legend.key.height=grid::unit(15,"bigpts"),legend.key.spacing.y=grid::unit(.495,"bigpts"),legend.text=element_text(size=11))
print(p)
