suppressPackageStartupMessages(library(ggplot2))
adapt <- function(folder) {
    local <- new.env(parent = globalenv())
    sys.source(file.path(folder, "src/tavotto/resources/chart_r/r_layer_offsets.R"),local)
    local$tavotto_positions
}
previous <- adapt("../s6-multi30")
current <- adapt(".")
dat <- data.frame(g=rep(c("third","alpha","beta"), c(5L,4L,6L)),
                  h=rep(c(1,2,2,1,2),3), y=c(-5,1,1,1,3,NA,5,5,4,0,0,NA,6,2,9))
# Include a missing group at a position and a pair with equal observations.
dat$h[1:5] <- 1
dat$h <- factor(dat$h)
explore <- function(seed, width, height, list_placement, reverse) {
    if (list_placement == "dodge") {
        pos <- position_jitterdodge(jitter.width=width,jitter.height=height,dodge.width=.63, seed=seed)
    } else {pos <- position_jitter(width=width,height=height,seed=seed)}
    p <- ggplot(dat, if(reverse) aes(y,g,colour=h) else aes(g,y,colour=h)) + geom_point(position=pos, na.rm=TRUE)
    draw <- function(plot) {
        set.seed(345L)
        f <- ggplot_build(plot)
        b <- f$data[[1]]
        fields <- intersect(c("x","y","xmin","xmax","ymin","ymax","group","colour"),names(b))
        record <- lapply(b[fields],function(a) if (is.numeric(a)) as.numeric(a) else as.character(a))
        list(positions=record,xr=f$layout$panel_params[[1]]$x.range,yr=f$layout$panel_params[[1]]$y.range,seed=.Random.seed,future=sample(1:50,13),future2=rnorm(12))
    }
    orig <- draw(p)
    x<-orig$positions$x;y<-orig$positions$y
    same <- function(name,plot) {
        v <- draw(plot)
        diff <- names(orig)[!mapply(identical,orig,v)]
        if(length(diff))cat(list_placement,if(is.null(seed))"NULL" else seed,width,height,reverse,name,'diff',paste(diff,collapse=","),"\n")
        stopifnot(identical(v,orig))
    }
    old <- previous(p,1L,x,y)
    fresh <- current(p,1L,x,y)
    twice <- current(fresh,1L,x,y)
    same('new',fresh)
    same('new2',twice)
    same('old+new',current(old,1L,x,y))
    same('new3',current(twice,1L,x,y))
    same('old2+new',current(previous(old,1L,x,y),1L,x,y))
}
n <- 0L
for(placement in c("dodge","plain")) for(s in list(NULL,NA_integer_,328119L)){
    for(w in c(.31,0))for(h in c(0,.17))for(r in c(FALSE,TRUE)){
        explore(s,w,h,placement,r)
        n<-n+1L
    }
    cat('matched',n,'configurations',n*5L,'comparisons\n')
}
