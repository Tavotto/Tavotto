library(ggplot2)
q <- data.frame(e=c(1,4,5,4,2,1,2,3,3),n=c(2,1,3,6,5,4,3,4,3))
fig <- ggplot(q,aes(e,n)) + geom_path(linewidth=.95,colour="#1E63A3") +
    labs(title="Transect route", x="Easting (km)", y="Northing (km)") +
    theme_bw(base_size = 11) +
    theme(plot.title = element_text(size = 11, colour = "#1E3553"))
print(fig)
