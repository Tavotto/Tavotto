suppressPackageStartupMessages(library(ggplot2))
probe <- function(item) {
  raw <- new.env(parent = emptyenv())
  position <- item$position
  wrapped <- ggplot2::ggproto(NULL, position,
    compute_layer = function(data, params, layout) {
      moved <- position$compute_layer(data, params, layout)
      raw$rows <- moved[intersect(c("group","PANEL","fill","colour"), names(moved))]
      moved
    })
  ggplot2::ggproto(NULL, item, position = wrapped, tavotto_unmapped = raw)
}
inspect <- function(p,name) {
  set.seed(1234L)
  a <- ggplot_build(p)
  before <- .Random.seed
  set.seed(1234L)
  p$layers[[1]] <- probe(p$layers[[1]])
  b <- ggplot_build(p)
  after <- .Random.seed
  layer <- b$plot$layers[[1]]
  rows <- layer$tavotto_unmapped$rows
  legend <- b$plot$guides$params[[1L]]
  key <- legend$key
  aesc <- intersect(legend$aesthetic,c('fill','colour'))[1L]
  cat(name,'same built',identical(a$data,b$data),'rng', identical(before,after),'identical groups',identical(rows$group,b$data[[1]]$group),'\n')
  stopifnot(identical(a$data,b$data),identical(before,after),identical(rows$group,b$data[[1]]$group))
  k <- match(as.character(rows[[aesc]]),as.character(key$.value))
  cat(aesc,'key',paste(key$.value,collapse=';'),'raw member levels and keys\n')
  print(unique(data.frame(group=rows$group,level=rows[[aesc]],mapped=b$data[[1]][[aesc]],k=k)))
  stopifnot(!anyNA(k),all(key[[aesc]][k] == b$data[[1]][[aesc]]))
}
localenv <- new.env()
pdf(NULL)
source(commandArgs(trailingOnly=TRUE)[1L], local=localenv)
invisible(dev.off())
fig <- localenv$fig
d <- localenv$d
inspect(fig,'slot-even')
inspect(fig+coord_flip(),'slot-flip')
inspect(ggplot(d,aes(y,sample,colour=arm))+geom_boxplot(na.rm=TRUE)+scale_colour_manual(values=c('magenta','magenta')),'horiz')
inspect(ggplot(d,aes(sample,y,fill=arm))+geom_violin(na.rm=TRUE)+scale_fill_manual(values=c('green','green')),'violin')
inspect(fig + geom_point(position=position_jitter(height=.01,width=.02,seed=NULL)),'jitter')
