library(ggplot2)
source('src/tavotto/resources/chart_r/r_layer_helpers.R')
source('src/tavotto/resources/chart_r/r_layer_lines.R')
source('src/tavotto/resources/chart_r/r_lines.R')
need <- function(x,...) stopifnot(x)
check <- function(code,opacity) {
  d <- data.frame(x=1:5,y=c(3,6,4,7,1),site=LETTERS[1:5],
    edge=c('#26445F','#26445F','transparent','#26445F','#11449980'),
    face=c('#BA476A','transparent','#BA476A',NA,'#09724180'))
  p <- ggplot(d,aes(x,y,group=site))+geom_point(aes(colour=I(edge), fill=I(face)), shape=code, size=4, alpha=opacity)
  change <- function(plot,v) tavotto_trace(plot,1L,1:5,NULL,"alpha",v,FALSE)
  load <- function(plot) ggplot_build(plot)$data[[1]]
  inspect <- function(data) {
    d <- point_styles(data)
    trace <- trace_marks(list(data=transform(data,.level=group), point=TRUE))
    for(i in seq_len(nrow(data))) {
      r <- trace[[i]]
      if (!is.null(r$edge_ink)) stopifnot((r$edge_ink == !d$face[i]),(r$fill_ink == !is.na(d$fill[i]) || d$face[i]))
    }
    d
  }
  a <- inspect(load(p))
  for (sequence in list(c(0,.5),c(.5,0,.3),c(0,0,1),c(.3,.4,.75))) {
    plot <- p
    for (v in sequence) {
      plot <- change(plot,v)
      b <- inspect(load(plot))
      keep <- c('size','shape','stroke','face','colour','fill')
      stopifnot(all(b[keep]==a[keep],na.rm=TRUE),identical(is.na(b[keep]),is.na(a[keep])))
      stopifnot(max(abs(b$alpha-v))<=.5/255+1e-6)
      if(any(!is.na(b$fill))) stopifnot(max(abs(b$fill_alpha[!is.na(b$fill)]-v))<=.5/255+1e-6)
    }
  }
  cat(code,opacity,"all 11 transitions preserve symbol and ink role\n")
}
for (symbol in 21:25) for (alpha in c(NA_real_,.5,0)) check(symbol,alpha)
