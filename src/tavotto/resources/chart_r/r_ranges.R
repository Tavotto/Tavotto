# 分离点估计、区间和误差帽。区间不是柱长，直接读位置调整后的端点。
read_ranges <- function(data, painted, scale, layer) {
  params <- layer$computed_geom_params
  d <- ggplot2::flip_data(layer$geom$handle_na(painted, params))
  need(nrow(d) > 0L, "r_missing_values")
  cross <- inherits(layer$geom, "GeomCrossbar")
  capped <- inherits(layer$geom, "GeomErrorbar")
  point <- inherits(layer$geom, "GeomPointrange")
  fields <- c("x", "ymin", "ymax", if (cross || point) "y", if (cross || capped) c("xmin", "xmax"))
  need(all(vapply(d[fields], function(v) all(is.finite(v)), TRUE)), "r_missing_values")
  # ggplot2 的横杠与外框分别取 middle_gp、box_gp，未指定时才继承图层的笔。
  one <- function(values, part) {
    value <- unique(values)
    need(length(value) == 1L, "r_interval_style", part = part)
    value
  }
  pen <- function(gp, weight = 1) {
    width <- one(gp$linewidth %||% (d$linewidth * weight), "linewidth")
    need(is.finite(width) && width > 0, "r_interval_style", part = "linewidth")
    list(color = hex(one(gp$colour %||% d$colour, "colour")), linewidth = stroke(width))
  }
  opacity <- one(ifelse(is.na(d$alpha), 1, d$alpha), "alpha")
  need(opacity > 0 && opacity <= 1, "r_interval_style", part = "alpha")
  if (cross) need(all((params$box_gp$linetype %||% d$linetype) %in% c("solid", "1")),
                  "r_interval_style", part = "linetype")
  box <- if (cross) c(pen(params$box_gp), list(fill = hex(one(d$fill, "fill"))))
  line <- if (cross) pen(params$middle_gp, params$fatten) else pen(NULL)
  # GeomPointrange 先画线，再由 GeomPoint 画 size * fatten 的点。
  # 缺失的观测值和对应线段一起由 handle_na 移除，不拿区间中点补值。
  symbol <- if (point) {
    d$.level <- 1L
    d$shape <- point_shapes(d$shape)
    d$size <- d$size * params$fatten
    need(all(is.finite(d$size) & d$size > 0), "r_interval_style", part = "point")
    marks <- trace_marks(list(data = d, point = TRUE))
    one(lapply(marks, function(m) m[setdiff(names(m), c("x", "y", "level"))]), "point")[[1L]]
  }
  linetype <- as.character(one(params$middle_gp$linetype %||% d$linetype, "linetype"))
  need(line$color != "none", "r_interval_style", part = "colour")
  style <- list(horizontal = any(d$flipped_aes), capped = capped, box = box, point = symbol,
                line = line, linetype = linetype, cap = params$lineend %||% "butt",
                join = params$linejoin %||% "round",
                opacity = round(255 * opacity) / 255)
  list(data = d[fields], guide = list(aesthetic = "interval", levels = character(), style = style))
}

range_reader <- list(
  name = "ranges", geoms = c("GeomErrorbar", "GeomLinerange", "GeomCrossbar", "GeomPointrange"),
  x = c("category", "linear", "date"), y = c("category", "linear", "date"), flip = TRUE,
  check = function(layer) need(!inherits(layer$position, c("PositionJitter", "PositionJitterdodge")),
                               "r_geometry_unrecognised"),
  check_data = function(d) need(nrow(d) > 0L, "r_missing_values"),
  read = read_ranges, locate = function(layer, axes) layer,
  fields = function(layer) layer$data, scale = function(guide) guide$style
)
