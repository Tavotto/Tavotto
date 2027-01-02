suppressPackageStartupMessages(library(ggplot2))
source("src/tavotto/resources/chart_r/r_layer_helpers.R")
source("src/tavotto/resources/chart_r/r_layer_labels.R")
cat("version", as.character(packageVersion("ggplot2")),"\n")
draw <- function(plot) {
  svg <- svglite::svgstring(width=5,height=4)
  print(plot)
  invisible(dev.off())
  txt <- strsplit(svg(), "\n")[[1]]
  txt <- txt[grepl(">test[A-D]</text>", txt)]
  xy <- t(vapply(txt, function(line) {
    if (grepl("translate", line)) {
      as.numeric(strsplit(sub(".*translate\\(([^)]+).*", "\\1",line),",")[[1]])
    } else {
      as.numeric(strsplit(sub(".* x='([^']+)' y='([^']+)'.*", "\\1,\\2",line),",")[[1]])
    }
  }, c(0,0)))
  data.frame(x=xy[,1], y=xy[,2], h=ifelse(grepl("middle",txt),.5, ifelse(grepl("anchor='end'",txt),1,0)),
             v=ifelse(grepl("rotate",txt), -as.numeric(sub(".*rotate\\(([^)]+).*", "\\1",txt)), 0))
}
d <- data.frame(visit=c("A","B","C","D"),n=c(3,5,2,4),note=c("testA","testB",NA,"testD"))
n <- 0
for (flip in c(FALSE,TRUE)) for (unit in c("mm","pt")) {
  f <- function(h=.5,v=0,a=0) {
    p <- ggplot(d,aes(visit,n)) + geom_col() + scale_y_continuous(limits=c(0,7)) +
        geom_text(aes(label=note),size=if(unit=="mm")4 else 11.38,size.unit=unit,hjust=h,vjust=v,na.rm=TRUE,angle=a)
    if (flip) p <- p+coord_flip()
    p
  }
  zero <- suppressWarnings(draw(f()))
  for (hv in list(c(.5,-.3), c(1.2,-.4), c("inward","outward"))) {
    p <- f(hv[1], hv[2], 33)
    raw <- draw(p)
    q <- p
    for(i in c(1,3,1)) {
      shift <- c(raw$x[i]-zero$x[i],zero$y[i]-raw$y[i])
      q <- tavotto_label(q,2L,if(i==3)4L else 1L,"angle",if(i==3)-20 else 90,if(unit=="mm").pt else 1,raw$h[i],shift)
      got <- draw(q)
      if (!all(abs(got$x - raw$x) <= .03 & abs(got$y - raw$y) <= .03 & got$h == raw$h)) {
          print(list(flip=flip,unit=unit,hv=hv,i=i,raw=raw,zero=zero,got=got));stop("anchor")
      }
      stopifnot(all(got$v == c(90,33,if (n%%3>0) -20 else 33)))
      n <- n+1
    }
  }
}
stopifnot(grDevices::dev.cur()==1L)
cat("tests",n,"successful\n")
