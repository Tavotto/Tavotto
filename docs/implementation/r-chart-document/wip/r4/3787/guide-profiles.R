# Device only. Capture the data passed to each ggplot2 guide and its per-layer glyphs.
suppressPackageStartupMessages(library(ggplot2))
suppressPackageStartupMessages(library(svglite))
suppressPackageStartupMessages(library(grid))
folder <- commandArgs(TRUE)[1L]
if (!dir.exists(folder)) dir.create(folder)
intro <- c("library(ggplot2)",
  "d <- data.frame(z=rep(1:3,each=2), y=c(3,3,1,5,-4,NA), g=rep(c('ox','ash'),3), v=c(.2, .4, .6, .8, 1, .2))",
  "p <- ggplot(d, aes(z,y,colour=g))")
lines <- "geom_line(na.rm=TRUE)"
points <- "geom_point(size=2,na.rm=TRUE)"
both <- paste(lines,points,sep=" + ")
flipped <- paste(points,lines,sep=" + ")
cases <- list(
  line=list(lines,"linewidth=2"), point=list(points,"size=4"),
  both_l=list(both,"linewidth=2"), both_s=list(both,"size=4"), both_ls=list(both,"linewidth=2,size=4"),
  reverse_both=list(flipped,"linewidth=2,size=4"),
  common_alpha=list(both,"alpha=.6"), per_key=list(both,"size=c(2,5),linewidth=c(3,.6)"),
  colour_size=list("geom_point(aes(size=v),na.rm=TRUE)",""),
  both_colour_size=list(paste0(lines," + geom_point(aes(size=v),na.rm=TRUE)"),""),
  colour_size_fixed=list("geom_point(aes(size=v),na.rm=TRUE) + scale_size_continuous(breaks=c(.3,.8,.9))","size=4"))
profile <- function(name,case) {
  dir <- file.path(folder,name)
  dir.create(dir, showWarnings=FALSE)
  additions <- case[[1]]
  if (nzchar(case[[2]])) additions <- paste0(additions,' + guides(colour=guide_legend(override.aes=list(',case[[2]],')))')
  program <- c(intro,paste0("p <- p + ", additions, " + theme_bw() + theme(legend.position='bottom')"))
  plot <- local({eval(parse(text=program));p})
  writeLines(c(program,"pdf.options(width=6,height=3.4)","print(p)"),file.path(dir,"figure.R"))
  svglite(file.path(dir,"original.svg"),width=6,height=3.4)
  on.exit(invisible(dev.off()))
  b <- ggplot_build(plot)
  table <- ggplot_gtable(b)
  grid.newpage();grid.draw(table)
  report <- capture.output({
    for (spec in b$plot$guides$params) {
      cat("aesthetic",spec$aesthetic,"\n")
      print(spec$key)
      print(spec$override.aes)
      for (n in names(spec$decor)) {
        cat("decor",n,"\n");print(spec$decor[[n]]$data)
      }
    }
  })
  writeLines(report,file.path(dir,"guide.txt"))
  details <- vapply(b$plot$guides$params,function(spec) sprintf("%s %d keys [%s]",paste(spec$aesthetic,collapse=","),nrow(spec$key),paste(names(spec$decor),collapse=",")), "x")
  cat(name,paste(details,collapse=" and "),"\n")
}
for (name in names(cases)) profile(name,cases[[name]])
