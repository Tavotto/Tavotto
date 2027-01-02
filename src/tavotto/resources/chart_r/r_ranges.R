# Split a discrete interval stroke or point fill. Literal style vectors retain the
# existing single-group checks. Preserve the original rows for paint order
# and the original group numbers for editing the complete group.
read_ranges <- function(data, painted, scale, layer) {
  mapped <- setdiff(names(layer$computed_mapping), names(layer$aes_params))
  fields <- c("colour", if (inherits(layer$geom, "GeomPointrange")) "fill")
  channels <- intersect(fields, mapped)
  if (!length(channels)) return(range_part(data, painted, scale, layer))
  channel <- channels[1L]
  ink <- scale(channel)
  need(!is.null(ink) && ink$is_discrete(), "r_multiple_legends")
  need(!inherits(layer$geom, "GeomCrossbar"), "r_legend_unrecognised")
  limits <- ink$get_limits()
  colours <- ink$map(limits)
  need(!anyDuplicated(colours), "r_legend_colours_repeated")
  indices <- match(data[[channel]], colours)
  need(!anyNA(indices), "r_legend_unrecognised")
  # A filled point can share its stroke group only if *every row* also
  # belongs to that fill level. The palette colours themselves may differ.
  if (length(channels) > 1L) {
    fill <- scale("fill")
    need(!is.null(fill) && fill$is_discrete(), "r_interval_style", part = "fill")
    levels <- fill$get_limits()
    values <- fill$map(levels)
    filled <- match(data$fill, values)
    need(!anyDuplicated(values) && !anyNA(filled) &&
         identical(as.character(limits[indices]), as.character(levels[filled])),
         "r_interval_style", part = "fill")
  }
  used <- sort(unique(indices))
  parts <- lapply(used, function(id) {
    rows <- which(indices == id)
    painted$.order <- seq_len(nrow(painted))
    part <- range_part(data[rows, ], painted[rows, ], scale, layer)
    part$guide$style$groups <- as.list(sort(unique(data$group[rows])))
    part$data$.level <- match(id, used)
    part
  })
  membership <- unlist(lapply(parts, function(part) part$guide$style$groups))
  need(!anyDuplicated(membership), "r_legend_unrecognised")
  rows <- do.call(rbind, lapply(parts, function(part) part$data))
  list(data=rows[order(rows$.order), ], guide=list(
    aesthetic=channel, mapped=channels, levels=as.character(limits[used]), scale=ink,
    style=list(parts=lapply(parts, function(part) part$guide$style))))
}

range_guide <- function(layer, item, scale, guides) {
  if (is.null(layer$guide$style$parts) || isFALSE(item$show.legend)) return(layer)
  chosen <- Filter(function(g) any(layer$guide$mapped %in% g$aesthetic), guides)
  need(length(chosen) <= 1L, "r_legend_unrecognised")
  if (length(chosen)) {
    layer$guide$aesthetic <- intersect(layer$guide$mapped, chosen[[1L]]$aesthetic)[1L]
    layer$guide$scale <- scale(layer$guide$aesthetic)
    levels <- as.character(chosen[[1L]]$key$.value)
    ids <- match(layer$guide$levels, levels)
    for (i in which(!is.na(ids))) layer$guide$style$parts[[i]]$key <- ids[i]
  }
  layer
}

# 分离点估计、区间和误差帽。区间不是柱长，直接读位置调整后的端点。
range_part <- function(data, painted, scale, layer) {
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
  if (".order" %in% names(d)) fields <- c(fields, ".order")
  list(data = d[fields], guide = list(aesthetic = "interval", levels = character(), style = style))
}

range_reader <- list(
  name = "ranges", geoms = c("GeomErrorbar", "GeomLinerange", "GeomCrossbar", "GeomPointrange"),
  x = c("category", "linear", "date"), y = c("category", "linear", "date"), flip = TRUE,
  check = function(layer) need(!inherits(layer$position, c("PositionJitter", "PositionJitterdodge")),
                               "r_geometry_unrecognised"),
  check_data = function(d) need(nrow(d) > 0L, "r_missing_values"),
  read = read_ranges, guide = range_guide, locate = function(layer, axes) {
    if (length(layer$guide$style$parts)) layer$reader$name <- "grouped_ranges"
    layer
  },
  fields = function(layer) layer$data, scale = function(guide) guide$style
)
