suppressPackageStartupMessages(library(ggplot2))
d <- data.frame(time=c(0,1,3,4,6), hi=c(4,5,6,8,7),lo=c(-1,1,2,2,2.5))
p <- ggplot(d,aes(time)) +
    geom_ribbon(aes(ymin=lo,ymax=hi),fill="#6D6AA8",alpha=.4,colour="#585980",outline.type="upper") +
    geom_ribbon(aes(ymin=lo+.45,ymax=hi-.8),fill="#B18A4E",alpha=.35,colour="#A88759",outline.type="lower") +
    scale_y_reverse()+theme_minimal()
ggsave("wide.svg", p, width=6.25, height=3.5, units="in")
