# Locate paired-script changes while the font size varies. Use a single device.
suppressPackageStartupMessages(library(svglite))
library(grid)
D <- commandArgs(TRUE)[1]
grid <- expand.grid(tail=c("Y","i","g"), upper=c("g","beta","italic(y)"),
                    size=c(10,15,17,19,21,22,22.5,23,23.5,24,25,27,30,33,36,39,42),
                    family=c("sans","DejaVu Sans","Liberation Serif","Liberation Mono"), stringsAsFactors=FALSE)
step <- 95
height <- (nrow(grid)+1)*step
svglite(file.path(D,"rows.svg"),width=5,height=height/72)
grid.newpage()
cache <- new.env(parent=emptyenv())
metric <- function(face,sz,word,kind) {
  key <- paste(face,sz,word,kind,sep=";")
  if (is.null(cache[[key]])){
    g <- textGrob(parse(text=word), gp=gpar(fontsize=sz,fontfamily=face))
    m <- if (kind=="ascent") grobAscent(g) else grobDescent(g)
    cache[[key]] <- convertHeight(m,"bigpts",valueOnly=TRUE)
  }
  cache[[key]]
}
output <- lapply(seq_len(nrow(grid)),function(i) {
  row <- grid[i,]
  family <- row$family
  size <- row$size
  expr <- paste0("x[",row$tail,"]^{",row$upper,"}")
  grid.text(parse(text=expr),x=unit(20,"bigpts"),y=unit(height-i*step,"bigpts"),
            gp=gpar(fontfamily=family,fontsize=size),just=c("left","centre"))
  cbind(row,x=metric(family,size,"x","ascent"),H=metric(family,size,"H","ascent"),
        A=metric(family,size*.7,row$tail,"ascent"),D=metric(family,size*.7,row$upper,"descent"))
})
invisible(dev.off())
write.csv(do.call(rbind,output),file.path(D,"rows.csv"),row.names=FALSE)
