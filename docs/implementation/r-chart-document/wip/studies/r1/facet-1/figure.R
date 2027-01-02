library(ggplot2)
q <- data.frame(k=1:6,n=6:1,r=rep(1:2,3))
fig <- ggplot(q,aes(k,n))+geom_point()+facet_wrap(~r) +
    labs(title="Panels", x="Time", y="Area") +
    theme_minimal(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
