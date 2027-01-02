suppressPackageStartupMessages({library(ggplot2);library(svglite)})
data <- data.frame(x=1:7,y=c(1,2,3, NA,3,2,4))
base <- ggplot(data,aes(x,y))
for (what in list(geom_point(position="jitter"),geom_jitter(),annotate("text",x=2,y=1,label="A"),geom_text(aes(label=y)))) {
  print(class(what$position));print(what$position$seed);print(class(what$geom));print(what$inherit.aes);print(what$mapping)
}
for(k in c("line","band","density","area","abline","smooth","full")){
 layer <- switch(k, line=geom_segment(aes(xend=x+1,yend=y-.5)), band=geom_ribbon(aes(ymin=y-.2,ymax=y+.5),fill="tan", colour="blue",alpha=.4), density=geom_density(),area=geom_area(fill="pink",colour="navy",alpha=.4), abline=NULL, smooth=geom_smooth(method="lm",formula=y~x,n=12),full=geom_ribbon(aes(ymin=y-.2,ymax=y+.5), fill="red",colour="black",alpha=.3, outline.type="full"))
 p <- if(k=="abline") base + geom_point() + geom_abline(slope=.5,intercept=1, linetype="dashed") else if(k=="density") ggplot(data,aes(x))+layer else base+layer
 b <- ggplot_build(p)
 print(k);print(head(b$data[[1]],8));print(b$plot$layers[[1]]$computed_geom_params)
 svglite(paste0(k,".svg"),width=5,height=4); print(p);invisible(dev.off())
}
