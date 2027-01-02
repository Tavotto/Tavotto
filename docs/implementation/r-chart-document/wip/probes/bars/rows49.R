library(ggplot2)
probe <- function(p, group, category, target) {
    b <- ggplot_build(p)
    x <- b$layout$panel_scales_x[[1]]
    l <- b$plot$layers[[1L]]
    original <- b$data[[1L]]
    original$.source_row <- seq_len(nrow(original))
    d <- l$geom$handle_na(original, l$computed_geom_params)
    level <- function(data) {
        f <- b$plot$scales$get_scales("fill")
        if (is.null(f)) return(rep(TRUE, nrow(data)))
        data$fill==f$map(f$get_limits())[match(group,as.character(f$get_limits()))]
    }
    find <- function(z) {
        where <- match(round((z$xmin+z$xmax)/2), as.numeric(x$map(x$get_limits())))
        z$.source_row[which(level(z)&!is.na(where)&as.character(x$get_limits())[where]==category)]
    }
    cat("rendered",paste(d$.source_row,collapse=","),"built hit",paste(find(original),collapse=","),
        "visible hit",paste(find(d),collapse=","),"source row hit",paste(intersect(find(original),target),collapse=","),"\n")
    stopifnot(identical(find(d),target),identical(intersect(find(original),target),target))
}
one <- data.frame(x=c("A","B","B"),y=c(1,NA,4))
groups <- data.frame(x=c("C","B","C","B","B"),y=c(3,NA,7,5,4),
                     g=factor(c("B","B","A","A","B"),levels=c("A","B")))
probe(ggplot(one,aes(x,y))+geom_col(position="identity",na.rm=TRUE,fill="black"),NULL,"B",3L)
probe(ggplot(groups,aes(x,y,fill=g))+geom_col(position="identity",na.rm=TRUE),"B","B",5L)
probe(ggplot(groups,aes(x,y,fill=g))+geom_col(position="identity",na.rm=TRUE),"B","C",1L)
