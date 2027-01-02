library(ggplot2)
d <- data.frame(t=rep(c("A","B","C"),2),g=rep(c("Inside","Outside"),each=3),n=c(4,8,6,9,11,7),se=c(.3,.5,.2,.35,.6,.5))
   pos <- position_dodge(.84)
fig <- ggplot(d,aes(t,n,fill=g))+geom_col(position=pos,width=.72) +
       geom_errorbar(aes(ymin=n-se,ymax=n+se),position=pos,width=.21,linewidth=.5) +
       geom_text(aes(y=n+se,label=n),position=pos,vjust=-.75,size=3,show.legend=FALSE) +
       scale_y_continuous(expand=expansion(mult=c(.04,.2))) +
    labs(title="Flow balance", x="Valve", y="Flow (L/min)") +
    theme_minimal(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
