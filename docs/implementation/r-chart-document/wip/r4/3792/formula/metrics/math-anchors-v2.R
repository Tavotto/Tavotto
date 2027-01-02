# Independent plotmath measurements at declared label anchors, including fractional justification.
suppressPackageStartupMessages(library(svglite))
library(grid)
root <- commandArgs(TRUE)[1L]
dir.create(root,recursive=TRUE)
inputs <- list(expression(x^{-1}),expression(y^n),expression(z^"+"),expression(x^g),
   expression(y^{italic(y)}),expression(z^beta),expression(alpha^2),expression(CO[2]),
   expression(x[i]^g),expression(italic(y)[alpha]^{g}))
just <- list(c(0,0), c(.5,1), c(.12,.54),c(1,1))
combinations <- expand.grid(form=seq_along(inputs),j=seq_along(just),rot=c(0,38,90,-22),
                            size=c(8.8,11,17.6,26.4),family=c("sans","serif","mono"),stringsAsFactors=FALSE)
# Split files before high vertical coordinates cost precision in graphics backends.
part <- function(frame,index) {
  base <- file.path(root,paste0("anchors-",index))
  height <- (nrow(frame)+1L)*160
  svglite(paste0(base,".svg"),width=360/72,height=height/72)
  on.exit(invisible(dev.off()))
  grid.newpage()
  rows <- vector("list",nrow(frame))
  for (i in seq_len(nrow(frame))) {
    r <- frame[i,,drop=FALSE]
    f <- inputs[[r$form]]
    gp <- gpar(fontsize=r$size,fontfamily=r$family)
    j <- just[[r$j]]
    ref <- textGrob(f,gp=gp)
    h <- function(value) convertHeight(value,"bigpts",valueOnly=TRUE)
    w <- function(value) convertWidth(value,"bigpts",valueOnly=TRUE)
    rows[[i]] <- data.frame(r,word=paste(deparse(f[[1L]]),collapse=" "),x=180,y=160*i,hj=j[1L],vj=j[2L],
          ascent=h(grobAscent(ref)),descent=h(grobDescent(ref)),height=h(grobHeight(ref)),width=w(grobWidth(ref)))
    grid.text(f,gp=gp,rot=r$rot,hjust=j[1L],vjust=j[2L],x=unit(180,"bigpts"),y=unit(height-160*i,"bigpts"))
  }
  write.csv(do.call(rbind,rows),paste0(base,".csv"),row.names=FALSE)
  cat(index,nrow(frame),"measurements\n")
}
for (i in seq_len(6L)) {
  id <- seq_len(320L) + 320L*(i-1)
  part(combinations[id,],i)
}
cat(nrow(combinations),"total\n")
