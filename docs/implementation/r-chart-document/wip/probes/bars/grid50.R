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
trial <- function(shape,pattern,grouped,flip,rotated,tail,rev) {
  d <- data.frame(x=c("甲","乙","乙","丙"), y=c(1,NA,-4,8),
                  g=c("A","B","B","B"), stringsAsFactors=FALSE)
  expected <- 3L
  if (pattern=="other") d$g[2] <- "A"
  if (pattern=="unrelated") d$x[2] <- "丁"
  if (pattern=="duplicate") {
    d$x[4] <- "乙"
    d$y[4] <- -7
  }
  if (tail) {
    d <- d[c(1,3,4,2),,drop=FALSE]
    expected <- 2L
  }
  d$x <- factor(d$x,levels=if(rev) c("丙","丁","乙","甲") else c("甲","乙","丙","丁"))
  if(shape=="number")d$x <- as.numeric(d$x)
  if(shape=="date")d$x <- as.Date("2025-08-13")+as.numeric(d$x)
  if (rotated) { mapping <- aes(y,x); or <- "y" } else { mapping <- aes(x,y); or <- "x" }
  p <- ggplot(d,mapping)
  if (grouped) {
    p <- p + geom_col(aes(fill=g),position="identity",na.rm=TRUE,orientation=or)
  } else {
    p <- p + geom_col(fill="black",position="identity",na.rm=TRUE,orientation=or)
  }
  if (flip) p <- p+coord_flip()
  st <- paste(shape,pattern,grouped,flip,rotated,tail,rev)
  built <- build(p,st)
  test <- function(e) tryCatch(get_one(e,p,built),error=function(t)conditionMessage(t))
  raw <- test(a)
  fixed <- test(b)
  if (pattern=="duplicate" && shape=="category") {
    stopifnot(identical(raw,"r_duplicate_bar"),identical(fixed,raw))
    return("refusal_unchanged")
  }
  if(is.character(raw)||is.character(fixed))stop(st," read issue ",c(raw,fixed)[[1]])
  stopifnot(identical(raw$rank,fixed$rank))
  if (pattern=="same" && shape=="category" && !(rotated&&flip)) {
    stopifnot(!raw$by_row, !fixed$by_row)
    compare <- fixed$payload
    for(i in seq_along(compare$data)){
      stopifnot(is.null(compare$data[[i]]$row),identical(compare$data[[i]]$copy_row,fixed$rank[i]))
      compare$data[[i]]$copy_row <- NULL
    }
    stopifnot(identical(toJSON(compare,auto_unbox=TRUE,digits=NA,null="null"),
                        toJSON(raw$payload,auto_unbox=TRUE,digits=NA,null="null")))
    category <- "added_build_index"
  } else {
    stopifnot(identical(raw,fixed))
    category <- "unchanged"
  }
  ix <- match(expected,fixed$rank)
  stopifnot(!is.na(ix))
  rec <- fixed$payload$data[[ix]]
  p2 <- b$tavotto_layer_bar(p,1L,category=if(shape=="category") "乙" else NULL,
                            group=if(grouped)"B" else NULL,row=rec$copy_row %||% rec$row,fill="#34785B")
  copy <- build(p2,st)
  modified <- copy$data[[1]]
  stopifnot(identical(which(modified$fill=="#34785B"),expected))
  modified$fill[expected] <- built$data[[1]]$fill[expected]
  stopifnot(identical(modified,built$data[[1]]))
  category
}
grid <- expand.grid(shape="category",pattern=c("same","other","unrelated","duplicate"),
            grouped=c(TRUE,FALSE),flip=c(FALSE,TRUE),rotated=c(FALSE,TRUE),tail=c(FALSE,TRUE),rev=c(FALSE,TRUE),
            stringsAsFactors=FALSE)
grid <- subset(grid,pattern!="other" | grouped)
v <- expand.grid(shape=c("number","date"),pattern=c("same","other","unrelated","duplicate"),
            grouped=c(TRUE,FALSE),flip=c(FALSE,TRUE),rotated=FALSE,tail=c(FALSE,TRUE),rev=FALSE,
            stringsAsFactors=FALSE)
grid <- rbind(grid,v)
result <- character(nrow(grid))
for (i in seq_len(nrow(grid))) {
  result[i] <- do.call(trial,as.list(grid[i,]))
  if(i%%24L==0L)cat("done",i,"\n")
}
cat("ggplot2",as.character(packageVersion("ggplot2")),"R",as.character(getRversion()),"\n")
print(table(result))
cat("All",length(result),"checked\n")
