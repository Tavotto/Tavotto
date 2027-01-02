library(ggplot2)
set.seed(475)
d <- expand.grid(take=1:11, sample=c("Rise", "Fall", "Same"), arm=c('Bee%', 'A$_"'))
d$sample <- factor(d$sample, levels=c("Same","Fall","Rise"))
d$arm <- factor(d$arm, levels=c('A$_"','Bee%'))
d$y <- c(-4, -1.2, -1.2, -.25, 0, .1, .1, .1, .9, 1.8, 6)[d$take]
d$y <- d$y + (as.numeric(d$sample)-1)*1.4 + ifelse(d$arm=='Bee%',.3,0)
d <- subset(d, !(sample=='Rise' & take %in% 2:4 & arm=='Bee%'))
d$y[4] <- NA_real_

fig <- ggplot(d,aes(sample,y,fill=arm)) +
 geom_boxplot(position=position_dodge(width=.78),width=.65,outlier.shape=NA,na.rm=TRUE) +
 geom_point(shape=21,alpha=.53,colour='#865967',size=1.7,na.rm=TRUE,
   position=position_jitterdodge(jitter.width=.24,jitter.height=.09,dodge.width=.78,seed=9247,reverse=TRUE)) +
 theme_bw() + labs(title='Displaced records') + coord_flip()
print(fig)
