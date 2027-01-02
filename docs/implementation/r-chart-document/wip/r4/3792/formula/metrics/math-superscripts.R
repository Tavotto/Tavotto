# Independent superscript baselines and actual glyphs.
suppressPackageStartupMessages(library(svglite))
library(grid)
root <- commandArgs(TRUE)[1]
families <- c("sans","serif","mono","DejaVu Sans","Liberation Serif","Liberation Sans",
              "DejaVu Serif","Liberation Mono","Noto Sans CJK SC")
bases <- c("x","CO","alpha","y","italic(x)","italic(Y)")
scripts <- c("2","-1","n",'"+"',"g","italic(y)","beta",'"\u22121"')
tails <- c("","[i]","[Y]")
grid <- expand.grid(script=scripts, base=bases, sub=tails, stringsAsFactors=FALSE)
grid$expr <- paste0(grid$base,grid$sub,"^{",grid$script,"}")
write.csv(grid,file.path(root,"rows.csv"),row.names=FALSE)
measure <- function(family,sz){
  file <- file.path(root,paste0(family,"-",sz))
  width.pt <- 300
  step <- 64
  height.pt <- step*(nrow(grid)+1)
  svglite(paste0(file,".svg"),width=width.pt/72,height=height.pt/72)
  on.exit(invisible(dev.off()))
  grid.newpage()
  vp <- viewport(gp=gpar(fontsize=sz,fontfamily=family))
  pushViewport(vp)
  on.exit(popViewport(),add=TRUE,after=FALSE)
  for (i in seq_along(grid$expr)) {
    grid.text(parse(text=grid$expr[i]),x=unit(20,"bigpts"),y=unit(height.pt-i*step,"bigpts"),
              just=c("left","centre"))
  }
  metrics <- function(word,factor) {
    grob <- textGrob(parse(text=word), gp=gpar(fontsize=sz*factor,fontfamily=family))
    data.frame(family=family,size=sz,word=word,scale=factor,
               ascent=convertHeight(grobAscent(grob),"bigpts",valueOnly=TRUE),
               descent=convertHeight(grobDescent(grob),"bigpts",valueOnly=TRUE),
               advance=convertWidth(grobWidth(grob),"bigpts",valueOnly=TRUE))
  }
  result <- rbind(do.call(rbind,lapply(c(bases,"H","Y","M"),metrics,1)),
                  do.call(rbind,lapply(c(scripts,"x","i","Y"),metrics,.7)))
  write.csv(result,paste0(file,".csv"),row.names=FALSE)
}
for(family in families) for(sz in c(11,23)) {
  measure(family,sz)
  cat(family,sz,"done\n")
}
