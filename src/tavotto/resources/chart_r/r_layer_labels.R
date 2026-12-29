# 只改这个图层的绘制结果。改字号时保持编辑器里以 pt 计的基线偏移。
tavotto_label <- function(plot, layer, row, field, value, unit, anchor) {
  force(row)
  force(field)
  force(value)
  force(unit)
  force(anchor)
  tavotto_layer(plot, layer, function(data, original, built) {
    stopifnot(row %in% seq_len(nrow(data)))
    # svglite 只写左、中、右三种锚点，其余的 hjust 差值已经算进基线的位置。
    shift <- is.numeric(data$hjust) && !data$hjust[row] %in% c(0, .5, 1)
    if (field == "label") {
      data$label <- as.character(data$label)
      if (shift) {
        # 仅调用 ggplot_build() 时也可能需要量宽；不要让 grid 自动创建 Rplots.pdf。
        if (grDevices::dev.cur() == 1L) {
          svglite::svgstring()
          on.exit(invisible(grDevices::dev.off()))
        }
        gp <- grid::gpar(fontsize = data$size[row] * unit, fontfamily = data$family[row])
        width <- function(word) grid::convertWidth(
          grid::grobWidth(grid::textGrob(word, gp = gp)), "bigpts", valueOnly = TRUE)
        ratio <- width(data$label[row]) / width(value)
      }
    }
    if (field == "size") {
      value <- value / unit
      if (is.character(data$vjust)) {
        xy <- built$layout$coord$transform(data, built$layout$panel_params[[1L]])
        data$vjust <- ggplot2:::compute_just(data$vjust, xy$y, xy$x, data$angle)
      }
      ratio <- data$size[row] / value
      data$vjust[row] <- data$vjust[row] * ratio
    }
    if (shift && field != "colour") data$hjust[row] <- anchor + (data$hjust[row] - anchor) * ratio
    data[[field]][row] <- value
    data
  })
}
