# 只改这个图层的绘制结果。改字号时保持编辑器里以 pt 计的基线偏移。
tavotto_label <- function(plot, layer, row, field, value, unit, anchor, offset = NULL) {
  force(row)
  force(field)
  force(value)
  force(unit)
  force(anchor)
  force(offset)
  # 直接改 angle 会把 vjust 产生的基线偏移也旋转。让 geom_text 先按原来的
  # 方式变换数据坐标，再在该行的基线上加固定的物理距离。每层只包一次。
  prepare <- function(item) {
    if (field == "visible") return(tavotto_visibility(item))
    if (field != "angle" || isTRUE(item$geom$tavotto_baselines)) return(item)
    draw <- item$geom$draw_panel
    geom <- ggplot2::ggproto(NULL, item$geom, tavotto_baselines = TRUE,
      parameters = item$geom$parameters,
      draw_panel = function(data, panel_params, coord, ...) {
        words <- draw(data, panel_params, coord, ...)
        words$x <- words$x + grid::unit(data$.tavotto_dx, "bigpts")
        words$y <- words$y + grid::unit(data$.tavotto_dy, "bigpts")
        words
      })
    ggplot2::ggproto(NULL, item, geom = geom)
  }
  paint <- function(data, original, built) {
    stopifnot(row %in% seq_len(nrow(data)))
    if (field == "visible") {
      if (is.null(data$.tavotto_visible)) {
        data$.tavotto_visible <- TRUE
        data$.tavotto_label_x <- data$.tavotto_label_y <- data$.tavotto_anchor <- 0
      }
      data$.tavotto_visible[row] <- value
      data$.tavotto_label_x[row] <- offset[1L]
      data$.tavotto_label_y[row] <- offset[2L]
      data$.tavotto_anchor[row] <- anchor
      return(data)
    }
    # 移动时保留原来的基线和对齐方向，跨过面板中线也不重新选择 inward/outward。
    if (field %in% c("position", "size", "angle") &&
        (is.character(data$vjust) || is.character(data$hjust))) {
      xy <- built$layout$coord$transform(data, built$layout$panel_params[[1L]])
      data$vjust <- ggplot2:::compute_just(data$vjust, xy$y, xy$x, xy$angle)
      data$hjust <- ggplot2:::compute_just(data$hjust, xy$x, xy$y, xy$angle)
    }
    if (field == "position") {
      if (inherits(built$layout$coord, "CoordFlip")) value <- rev(value)
      data$x[row] <- value[1L]
      data$y[row] <- value[2L]
      return(data)
    }
    if (field == "angle") {
      if (is.null(data$.tavotto_dx)) data$.tavotto_dx <- data$.tavotto_dy <- 0
      data$.tavotto_dx[row] <- offset[1L]
      data$.tavotto_dy[row] <- offset[2L]
      data$angle[row] <- value
      data$hjust[row] <- anchor
      data$vjust[row] <- 0
      return(data)
    }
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
        gp <- grid::gpar(fontsize = data$size[row] * unit, fontfamily = data$family[row],
                         fontface = data$fontface[row])
        width <- function(word) grid::convertWidth(
          grid::grobWidth(grid::textGrob(word, gp = gp)), "bigpts", valueOnly = TRUE)
        ratio <- width(data$label[row]) / width(value)
      }
    }
    if (field == "size") {
      value <- value / unit
      ratio <- data$size[row] / value
      data$vjust[row] <- data$vjust[row] * ratio
    }
    if (shift && field != "colour") data$hjust[row] <- anchor + (data$hjust[row] - anchor) * ratio
    data[[field]][row] <- value
    data
  }
  tavotto_layer(plot, layer, paint, prepare)
}
