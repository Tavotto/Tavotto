library(ggplot2)
d <- data.frame(well=factor(c("C","B","D","A"),levels=c("B","A","D","C")),ppm=c(5.2,4.8,5.5,3.1))
fig <- ggplot(d,aes(well,ppm)) + geom_point(size=3,colour="#1E3553") +
       scale_x_discrete(labels=c(A="UC-03", C="NE-01", B="SW-05", D="UA-08")) +
    labs(title="Trace ions", x="Well ID", y="Concentration (ppm)") +
    theme_minimal(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
