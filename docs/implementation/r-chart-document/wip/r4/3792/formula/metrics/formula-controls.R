# Only synthetic local controls. Capture the actual print method, then measure the same plot on a live svglite device.
suppressPackageStartupMessages(library(ggplot2))
args <- commandArgs(TRUE)
dirs <- list.dirs(args[[1L]],full.names=TRUE,recursive=FALSE)
stopifnot(length(dirs)==8L)
inspect <- function(folder) {
  target <- file.path(args[[2L]],basename(folder))
  dir.create(target,recursive=TRUE)
  svglite::svglite(file.path(target,"base.svg"),width=5,height=4)
  e <- new.env(parent=globalenv())
  source(file.path(folder,"plot.R"),local=e,encoding="UTF-8")
  invisible(dev.off())
  # Same title/text anchors at twice the individual element size.
  variant <- e$p + theme(plot.title=element_text(size=26.4),axis.title=element_text(size=22),
                         axis.text=element_text(size=17.6),legend.text=element_text(size=17.6))
  svglite::svglite(file.path(target,"double.svg"),width=5,height=4)
  on.exit(invisible(dev.off()))
  print(variant)
  ms <- ggplot_build(e$p)
  labs <- get_labs(e$p)
  sx <- ms$layout$panel_scales_x[[1L]]
  sg <- ms$plot$scales$get_scales("fill")
  cat(basename(folder),"title",typeof(labs$title),"y",typeof(labs$y),
      "x labels",typeof(sx$get_labels()),"legend labels",typeof(sg$get_labels()),"\n")
}
for(d in dirs) inspect(d)
cat("16 live ggplot devices complete\n")
