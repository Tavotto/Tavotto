suppressPackageStartupMessages(library(ggplot2))
pdf(NULL)
h <- "src/tavotto/resources/chart_r"
need <- function(ok,code,...) if(!isTRUE(ok)) stop(code)
for (name in c("theme", "bars", "layers", "layer_helpers", "layer_bars", "chart_helpers"))
  source(file.path(h,paste0("r_",name,".R")))
old <- new.env(parent=globalenv())
sys.source("../r_bars_81f.R", envir=old)
d <- data.frame(category=rep(c("B","A","C"),2), amount=c(4,-5,7,-3,6,8), team=rep(c('p','q'),each=3))
options <- expand.grid(geom=c("col","identity","count"),orientation=c("standard","set","infer"),
                      position=c("dodge","stack"), flip=c(FALSE,TRUE),stringsAsFactors=FALSE)
for(i in seq_len(nrow(options))) {
  x <- options[i,]
  horizontal <- x$orientation != "standard"
  mapping <- if (x$geom=="count") {
    if (horizontal) aes(y=category,fill=team) else aes(x=category,fill=team)
  } else if (horizontal) aes(amount,category,fill=team) else aes(category,amount,fill=team)
  params <- list(position=x$position)
  if(x$orientation=="set") params$orientation <- "y"
  if(x$geom=="identity") params$stat <- "identity"
  p <- ggplot(d,mapping) + do.call(if(x$geom=="col")geom_col else geom_bar,params)
  if(x$flip)p <- p + coord_flip()
  b <- ggplot_build(p)
  scale <- if(horizontal)b$layout$panel_scales_y[[1]] else b$layout$panel_scales_x[[1]]
  catAxis <- list(kind="category",major=as.list(as.numeric(scale$map(scale$get_limits()))),categories=as.list(scale$get_limits()))
  axes <- if (xor(horizontal,x$flip)) list(y=catAxis) else list(x=catAxis)
  fields <- function(reader) layer_fields(reader$locate(read_layers(list(reader),b,b)[[1]],axes))
  before <- fields(old$bar_reader)
  after <- fields(bar_reader)
  both <- horizontal && x$flip
  stopifnot(after$scale$horizontal==xor(horizontal,x$flip))
  if(!both) stopifnot(identical(before,after))
  else {
    stopifnot(identical(lapply(after$data,function(r) {r["row"]<-list(NULL);r}),before$data),
              identical(before$scale,after$scale))
  }
  item <- Filter(function(r) r$category==2L && r$level==1L,after$data)
  stopifnot(length(item)==1L)
  target <- item[[1]]
  new <- if (after$scale$horizontal || !is.null(target$row))
    tavotto_layer_bar(p,1L,"B","p",fill="#635321",row=target$row)
  else tavotto_bar(p,"B","p",fill="#635321")
  painted <- ggplot_build(new)$data[[1]]
  base <- b$data[[1]]
  axis <- ggplot2::flip_data(base)
  expected <- which(round(axis$x)==2L & base$fill==after$scale$fills[[1]])
  stopifnot(length(expected)==1L,identical(which(painted$fill != base$fill),expected),
            painted$fill[expected]=="#635321")
  if(both)stopifnot(identical(target$row,expected))
  cat(i,x$geom,x$position,x$orientation,x$flip,"changed",expected,"\n")
}
cat(nrow(options),"checked;",sum(options$orientation!="standard"&options$flip),"double orientation\n")
