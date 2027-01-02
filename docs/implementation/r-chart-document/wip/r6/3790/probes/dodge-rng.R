suppressPackageStartupMessages(library(ggplot2))
print(position_jitterdodge)
d <- data.frame(k=rep(c("cold","warm","cool"),c(8,4,3)),
  a=c(rep(c("A","B"),4),c("B","A","A","A"),rep("A",3)),
  v=c(-3,-3,1,2,NA,1,2,2,-3,-3,-2,3,0,0,4))
total <- 0L
for (horizontal in c(FALSE,TRUE)) for (seed in c("default","null","fixed"))
for (direction in c(FALSE,TRUE)) for (size in c("both","horizontal","vertical","none")) {
  set.seed(1031L)
  parts <- list(jitter.width=if(size %in% c("both","horizontal")) .35 else 0,
    jitter.height=if(size %in% c("both","vertical")) .17 else 0,dodge.width=.9,reverse=direction)
  if (seed=="fixed") parts$seed <- 9289L
  if (seed=="null") parts <- c(parts,list(seed=NULL))
  original <- do.call(position_jitterdodge,parts)
  trial <- ggproto(NULL, original, compute_layer=function(data,params,layout) {
    start <- .Random.seed
    target <- original$compute_layer(data,params,layout)
    finish <- .Random.seed
    assign(".Random.seed",start,envir=.GlobalEnv)
    # Compare with a deterministic width-only dodge and the measured centres.
    fixed <- ggplot2::position_dodge()$compute_layer(data,
      list(width=params$dodge.width,flipped_aes=params$flipped_aes,reverse=params$reverse),layout)
    for (axis in c("x","y")) {
      delta <- target[[axis]]-fixed[[axis]]
      for (nm in intersect(paste0(axis,c("min","max")),names(fixed)))
        fixed[[nm]] <- fixed[[nm]] + delta
      fixed[[axis]][] <- target[[axis]]
    }
    if (is.null(params$seed)) {
      if(params$jitter.width>0) stats::runif(nrow(data))
      if(params$jitter.height>0) stats::runif(nrow(data))
    }
    compare <- all.equal(target,fixed,check.attributes=FALSE, tolerance=1e-12)
    rng <- identical(finish,.Random.seed)
    cat(seed,horizontal,direction,size,if(is.null(params$seed)) "NULL" else params$seed,
        paste(compare,collapse=" / "),rng,"\n")
    if (isTRUE(compare) && rng) total <<- total + 1L
    assign(".Random.seed",finish,envir=.GlobalEnv)
    target
  })
  aes_args <- if(horizontal) aes(v,k,colour=a) else aes(k,v,colour=a)
  invisible(ggplot_build(ggplot(d,aes_args)+geom_point(position=trial)))
}
cat(total,"of 48 groups retained both coordinates, scale extents and RNG state.\n")
print(warnings())
