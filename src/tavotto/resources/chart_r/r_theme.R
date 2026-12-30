# ggplot2 主题属性与图形设备的单位。
theme_reader <- function(p) {
  theme <- ggplot2:::complete_theme(p$theme)
  function(name) calc_element(name, theme)
}

blank <- function(e) is.null(e) || inherits(e, "element_blank") || inherits(e, "ggplot2::element_blank")
prop <- function(e, name) if (isS4(e) || inherits(e, "S7_object")) S7::prop(e, name) else e[[name]]

hex <- function(colour) {
  need(!inherits(colour, "GridPattern"), "r_gradient_fill")
  if (is.null(colour) || is.na(colour)) return("none")
  rgb <- col2rgb(colour, alpha = TRUE)
  need(rgb[4L] %in% c(0L, 255L), "r_translucent_colour")
  if (rgb[4L] == 0L) "none" else sprintf("#%02X%02X%02X", rgb[1L], rgb[2L], rgb[3L])
}
stroke <- function(linewidth) linewidth * ggplot2::.pt * 0.75 # mm -> bigpts
bp <- function(u) convertUnit(u, "bigpts", valueOnly = TRUE)

panel_background <- function(el) {
  background <- el("panel.background")
  page <- el("plot.background")
  need(blank(page) || hex(prop(page, "fill")) %in% c("#FFFFFF", "none"), "r_page_background")
  background
}

theme_fields <- function(el, background, clip) {
  grid_line <- function(name) {
    e <- el(name)
    if (blank(e)) return(NULL)
    need(prop(e, "linetype") %in% list(1, "solid"), "r_dashed_grid")
    list(visible = TRUE, color = hex(prop(e, "colour")), linestyle = "-", linewidth = stroke(prop(e, "linewidth")))
  }
  ticks <- function(dim, side) {
    line <- el(sprintf("axis.ticks.%s.%s", dim, side))
    if (blank(line)) return(NULL)
    cap <- tryCatch(prop(line, "lineend"), error = function(err) NULL)
    list(color = hex(prop(line, "colour")), width = stroke(prop(line, "linewidth")),
         length = bp(el(sprintf("axis.ticks.length.%s.%s", dim, side))),
         cap = if (is.null(cap) || is.na(cap)) "butt" else cap)
  }
  text <- function(name) {
    e <- el(name)
    if (blank(e)) return(NULL)
    list(size = prop(e, "size"), color = hex(prop(e, "colour")))
  }
  edge <- function(name) {
    e <- el(name)
    if (blank(e)) return(NULL)
    # 线端（线）与转角（框）：主题不写时，线是平头，框是 R 默认的圆角。
    end <- function(key, otherwise) {
      value <- tryCatch(prop(e, key), error = function(err) NULL)
      if (is.null(value) || is.na(value)) otherwise else value
    }
    list(
      color = hex(prop(e, "colour")), width = stroke(prop(e, "linewidth")),
      cap = end("lineend", "butt"), join = end("linejoin", "round")
    )
  }
  list(
    background = if (blank(background)) NULL else hex(prop(background, "fill")),
    grid = list(x_major = grid_line("panel.grid.major.x"), y_major = grid_line("panel.grid.major.y"),
                x_minor = grid_line("panel.grid.minor.x"), y_minor = grid_line("panel.grid.minor.y")),
    ticks = list(x = ticks("x", "bottom"), y = ticks("y", "left")),
    opposite_ticks = list(x = ticks("x", "top"), y = ticks("y", "right")),
    border = edge("panel.border"),
    clip = clip,
    axis_line = list(x = edge("axis.line.x.bottom"), y = edge("axis.line.y.left")),
    opposite_axis_line = list(x = edge("axis.line.x.top"), y = edge("axis.line.y.right")),
    text = list(tick_x = text("axis.text.x.bottom"), tick_y = text("axis.text.y.left"), title_x = text("axis.title.x.bottom"),
                title_y = text("axis.title.y.left"),
                opposite_tick_x = text("axis.text.x.top"), opposite_tick_y = text("axis.text.y.right"),
                opposite_title_x = text("axis.title.x.top"), opposite_title_y = text("axis.title.y.right"),
                legend = text("legend.text"), legend_title = text("legend.title"))
  )
}
