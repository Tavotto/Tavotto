# Standalone regression probe, no changes to the checkers or either checkout.
suppressPackageStartupMessages({library(ggplot2);library(grid);library(svglite);library(jsonlite)})
opts <- commandArgs(TRUE)
old <- normalizePath(opts[1],mustWork=TRUE)
new <- normalizePath(opts[2],mustWork=TRUE)
refuse <- function(code, ...) stop(code, call.=FALSE)
need <- function(ok,code,...) if (!isTRUE(ok)) refuse(code,...)
env_of <- function(where) {
  env <- new.env(parent=globalenv())
  for (part in c("theme","axes","bars","layers","layer_helpers","layer_bars")) {
    sys.source(file.path(where,paste0("r_",part,".R")),envir=env)
  }
  env
}
a <- env_of(old)
b <- env_of(new)
get_one <- function(E,p,built) {
  handlers <- list(E$bar_reader)
  E$check_panel(p,handlers)
  handlers[[1]]$check_data(built$data[[1]])
  scales <- E$axis_scales(built,handlers)
  layers <- E$read_layers(handlers,built,built)
  labels <- built$layout$coord$labels(built$plot$labels)
  axes <- E$axis_fields(built$layout$panel_params[[1]],scales,labels)
  out <- E$locate_bars(layers[[1]],axes)
  list(payload=E$layer_fields(out),by_row=out$by_row,rank=out$data$.source_row)
}
build <- function(p,st) {
  err <- tryCatch(ggplot_build(p),error=function(e)conditionMessage(e))
  if(is.character(err)) stop("undecodable copy at ",st,call.=FALSE)
  err
}
check_place <- function(position,pattern,flip,rotated,tail,rev) {
  d <- data.frame(x=c("C","B","C","B","B"), y=c(3,NA,7,5,4),
                  g=c("B","B","A","A","B"), stringsAsFactors=FALSE)
  if(pattern=="far")d$x[2] <- "X"
  if(pattern=="absent")d <- d[-2L,]
  if(tail)d <- d[rev(seq_len(nrow(d))),]
  d$x <- factor(d$x,levels=if(rev)c("X","C","B") else c("B","C","X"))
  d$g <- factor(d$g,levels=if(tail)c("B","A") else c("A","B"))
  if(rotated){map <- aes(y,x,fill=g);or <- "y"}else{map <- aes(x,y,fill=g);or <- "x"}
  st <- paste(position,pattern,flip,rotated,tail,rev)
  p <- ggplot(d,map)+geom_col(position=position,orientation=or,na.rm=TRUE,colour="black")
  if(flip)p <- p+coord_flip()
  built <- build(p,st)
  raw <- get_one(a,p,built)
  fixed <- get_one(b,p,built)
  stopifnot(identical(raw$rank,fixed$rank))
  original <- built$data[[1]]
  l <- built$plot$layers[[1L]]
  reference <- original
  reference$id <- seq_len(nrow(original))
  visible <- l$geom$handle_na(reference,l$computed_geom_params)
  stopifnot(identical(visible$id,fixed$rank))
  original_x <- if(rotated) built$layout$panel_scales_y[[1L]] else built$layout$panel_scales_x[[1L]]
  k <- original_x$map('B')
  scale <- built$plot$scales$get_scales("fill")
  ink <- scale$map("B")
  near <- function(frame) {
    values <- if(rotated)(frame$ymax+frame$ymin)/2 else (frame$xmax+frame$xmin)/2
    frame$id[which(abs(values-k)<.5 & frame$fill==ink)]
  }
  intended <- near(visible)
  stopifnot(length(intended)>=1L)
  all_hits <- near(reference)
  if (identical(raw,fixed)) {
    kind <- "no_change"
    stopifnot(length(all_hits)==1L||isTRUE(raw$by_row))
  } else {
    stopifnot(length(all_hits)>length(intended),!isTRUE(raw$by_row),!isTRUE(fixed$by_row))
    kind <- "disambiguated"
    for(i in seq_along(fixed$payload$data)) {
      tmp <- fixed$payload$data[[i]]
      stopifnot(is.null(tmp$row),identical(tmp$copy_row,fixed$rank[i]))
      tmp$copy_row <- NULL
      stopifnot(identical(tmp,raw$payload$data[[i]]))
    }
  }
  for (index in intended) {
    loc <- fixed$payload$data[[match(index,visible$id)]]
    change <- b$tavotto_layer_bar(p,1L,category="B",group="B",row=loc$copy_row %||% loc$row,fill="#34785B")
    altered <- build(change,st)$data[[1L]]
    stopifnot(identical(which(altered$fill=="#34785B"),index))
    altered$fill[index] <- original$fill[index]
    stopifnot(identical(original,altered))
  }
  kind
}
grid <- expand.grid(position=c("dodge","dodge2","stack","fill"),pattern=c("same","far","absent"),
                    flip=c(FALSE,TRUE),rotated=c(FALSE,TRUE),tail=c(FALSE,TRUE),rev=c(TRUE,FALSE),
                    stringsAsFactors=FALSE)
results <- character(nrow(grid))
for(i in seq_len(nrow(grid))) {
  results[i] <- do.call(check_place,as.list(grid[i,]))
  if(i%%48L==0L)cat("done",i,"\n")
}
print(table(grid$position,results))
cat("All",length(results),"checked\n")
