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
 geom_violin(quantiles=c(.2,.5,.8),quantile.linetype='dashed',quantile.linewidth=.61,na.rm=TRUE,position=position_dodge(.77)) +
 theme_bw() + labs(title='Arm by sample')
print(fig)
