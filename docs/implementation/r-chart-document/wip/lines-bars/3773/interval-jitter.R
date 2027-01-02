library(ggplot2)
make_plot <- function(pos) {
  d <- data.frame(x=rep(letters[1:3], each=2), y=c(1.1,2.1,1.9,3.2,4.6,2.8), h=rep(c("ut","vc"),3))
  p <- ggplot(d,aes(x,y,fill=h)) + geom_col(position="dodge") + geom_errorbar(
    aes(ymin=y-.25,ymax=y+.25), width=.2, position=pos)
  unname(c(ggplot_build(p)$data[[2]]$x))
}
for (fn in list(function()position_jitter(width=.1,height=.02),function()position_jitterdodge(jitter.width=.1),function()position_dodge(width=.9))) {
  first <- make_plot(fn())
  second <- make_plot(fn())
  cat(class(fn())[1], max(abs(first - second)), "samples", first[1], second[1], "\n")
}
