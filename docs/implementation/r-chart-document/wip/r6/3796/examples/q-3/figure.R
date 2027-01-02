suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(k=rep(c("one","two"),each=14), g=rep(c('A_%$', 'B_"'),14),
   r=c(1:4,-2,1,2,2,1,1,4,5,2,3,1:5,-2,-3,4,1,2,2,2,1,8))
p <- ggplot(d,aes(k,r,fill=g)) +
    geom_violin(quantiles=c(.1,.45,.9),quantile.linetype="solid",linewidth=.75,
              colour="#213B52",alpha=.55,position=position_dodge(.86)) +
    coord_flip() + labs(y="Change",x="Dose",fill="Group") + theme_bw()
print(p)
