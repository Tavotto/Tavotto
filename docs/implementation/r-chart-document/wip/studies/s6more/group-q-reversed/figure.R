library(ggplot2)
set.seed(475)
z <- data.frame(group=rep(c('untied','part','all'),each=13),
  x=c(-6,-2,-2,-1,-.5,0,.4,.8,.8,1,2,4,10,
      -2,-1,0,0,0,0,0,.2,.4,.8,.9,1,2,
      -3,-.9,rep(.1,9),.7,5))

fig <- ggplot(z,aes(group,x)) +
 geom_violin(trim=FALSE,quantiles=c(.25,.5,.75),quantile.linetype='solid',quantile.linewidth=.38,quantile.colour='#72374B',fill='#A2CCCA',alpha=.62) +
 theme_minimal() + labs(title='Quartile widths') + scale_y_reverse()
print(fig)
