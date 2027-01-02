library(ggplot2)
library(svglite)
library(grid)
root <- file.path(Sys.getenv("Q"),"bands")
dir.create(root,showWarnings=FALSE)
d <- data.frame(cat = rep(c("A", "B", "C"), 2), group = rep(c("ctrl", "treat"), each = 3),
                value = c(3.1,4.2,2.0,5.0,6.2,3.3))
p <- ggplot(d, aes(cat, value, fill=group)) + geom_col(position="dodge") +
  labs(x=expression(x[i]^2),y=expression(y^g),title=expression(x^n),
       subtitle=expression(x^"+"),caption=expression("H"[2]*"O"))
cases <- list(initial=p, number=p+labs(title=expression(x^3)), raised=p+labs(title=expression(x^g)),
              word=p+labs(title=expression(x^m)), down=p+labs(title=expression(x[2])),
              plain=p+labs(title="Plain title"))
for(n in names(cases)) {
  svglite(file.path(root,paste0(n,"-R.svg")), width=5,height=4)
  g <- ggplotGrob(cases[[n]])
  idx <- which(g$layout$name=="title")
  t <- g$grobs[[idx]]
  words <- t$children[[1L]]
  h <- function(x) convertHeight(x, "bigpts", TRUE)
  message(paste(n,"ascent",round(h(grobAscent(words)),4),"descent",round(h(grobDescent(words)),4),
                "band",round(h(g$heights[g$layout$t[idx]]),4),
                "inside",round(h(t$heights[2]),4),
                "M",round(h(grobHeight(textGrob("M",gp=words$gp))),4)))
  print(cases[[n]])
  dev.off()
}
