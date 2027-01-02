suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(dose=rep(c("A1","A2","A3"),each=2),y=c(-3,4,2,2.1,4,5),
                arm=rep(c('A_$%', 'B_"%'),3))
p <- ggplot(d,aes(dose,y,fill=arm)) +
    geom_hline(yintercept=3,colour="blue",linetype="dotdash") +
    geom_col(position="dodge") +
    geom_hline(yintercept=1.5,colour="#112655",linetype="longdash") +
    coord_flip() + theme_bw()
print(p)
