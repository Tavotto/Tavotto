suppressPackageStartupMessages(library(ggplot2))
paths <- commandArgs(trailingOnly=TRUE)
out <- paths[3L]
dir.create(out,showWarnings=FALSE)
setwd(out)
cat("Noto Sans CJK SC registered in pdfFonts:", "Noto Sans CJK SC" %in% names(grDevices::pdfFonts()),"\n")
base <- asNamespace("base")
draw <- utils::getS3method("print","ggplot2::ggplot",envir=base)
observe <- function(x,...) {
  held[[length(held)+1L]] <<- x
  cat("  source draws with",names(grDevices::dev.cur()),"\n")
  draw(x,...)
}
registerS3method("print","ggplot2::ggplot",observe,envir=base)
for (device in c("pdf","svglite","default")) for (which in c("original","copy")) {
  name <- paste(which,device,sep="-")
  dir.create(name,showWarnings=FALSE)
  from <- if (which=="original") paths[1L] else
    paths[2L]
  setwd(name)
  held <- warnings <- list()
  if (device=="pdf") pdf(NULL)
  if (device=="svglite") svglite::svglite("parent.svg",width=5,height=4)
  status <- tryCatch(withCallingHandlers({
    source(from,local=new.env(parent=globalenv()),encoding="UTF-8")
    "ok"
  },warning=function(w) {
    warnings[[length(warnings)+1L]] <<- conditionMessage(w)
    invokeRestart("muffleWarning")
  }),error=function(e) conditionMessage(e))
  while(length(grDevices::dev.list())) invisible(dev.off())
  cat(name,status,"warnings",length(warnings),if(length(warnings)) warnings[[1L]],"\n")
  if (length(held)==1L) {
    svglite::svglite("observed.svg",width=5,height=4)
    draw(held[[1L]])
    invisible(dev.off())
    cat("  observed svglite bytes",file.size("observed.svg"),"\n")
  }
  setwd(out)
}
