# 一份副本共享一次 build。每个修改只接触指定层，按原始数据定位，在上一笔的结果上绘制。
tavotto_layer <- function(plot, layer, paint, prepare = identity) {
  stopifnot(length(layer) == 1L, layer %in% seq_along(plot$layers))
  edit <- list(layer = layer, paint = paint, prepare = prepare)
  attr(plot, "tavotto_layers") <- c(attr(plot, "tavotto_layers"), list(edit))
  if (inherits(plot, "tavotto_layers")) return(plot)
  registerS3method("ggplot_build", "tavotto_layers", function(plot, ...) {
    edits <- attr(plot, "tavotto_layers")
    inner <- plot
    class(inner) <- setdiff(class(inner), "tavotto_layers")
    for (edit in edits) {
      i <- edit$layer
      inner$layers[[i]] <- edit$prepare(inner$layers[[i]])
    }
    built <- ggplot2::ggplot_build(inner)
    original <- built$data
    for (edit in edits) {
      i <- edit$layer
      built$data[[i]] <- edit$paint(built$data[[i]], original[[i]], built)
    }
    built
  }, envir = asNamespace("ggplot2"))
  class(plot) <- c("tavotto_layers", class(plot))
  plot
}
