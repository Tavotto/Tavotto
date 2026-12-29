# geom_col 和 geom_bar 在 stat 与 position 计算后共用同一种矩形数据。
check_bar <- function(layer) {
  need(class(layer$position)[1L] %in% c("PositionDodge", "PositionDodge2", "PositionIdentity", "PositionStack"), "r_bar_position")
}

check_bar_data <- function(data) {
  need(nrow(data) > 0L && !anyNA(data[c("xmin", "xmax", "ymin", "ymax", "fill")]), "r_missing_values")
}

read_bars <- function(data, painted, scale, layer) {
  need(all(data$ymin == 0 | data$ymax == 0), "r_stacked_bars")
  need(all(is.na(data$alpha) | data$alpha == 1), "r_translucent_bars")

  fill_scale <- scale("fill")
  levels_shown <- if (is.null(fill_scale)) character(0) else as.character(fill_scale$get_limits())
  if (length(levels_shown)) {
    need(fill_scale$is_discrete(), "r_continuous_fill")
    fills <- fill_scale$map(fill_scale$get_limits())
    need(!anyDuplicated(fills), "r_shared_group_colour")
    level_of <- match(data$fill, fills)
    need(!anyNA(level_of), "r_bar_colour_not_in_legend")
    need(identical(as.character(fill_scale$get_breaks()), levels_shown),
         "r_legend_subset")
    changed <- attr(painted, "tavotto_fills")
    if (length(changed)) {
      fills[changed$level] <- changed$fill
      data$fill <- fills[level_of]
    }
  } else {
    need(length(unique(data$fill)) == 1L, "r_fill_without_legend")
    fills <- data$fill[1L]
    level_of <- rep(1L, nrow(data))
  }
  list(data = data, painted = painted, level_of = level_of,
       guide = list(aesthetic = "fill", scale = fill_scale, levels = levels_shown, fills = fills))
}

# 版面确定后才判断类别归属和重复柱，与原来的拒绝顺序一致。
locate_bars <- function(layer, axes) {
  data <- layer$data
  category_of <- match(round((data$xmin + data$xmax) / 2), unlist(axes$x$major))
  need(!anyNA(category_of), "r_bar_without_category")
  need(!anyDuplicated(paste(category_of, layer$level_of)), "r_duplicate_bar")
  layer$category_of <- category_of
  layer
}

bar_fields <- function(layer) {
  data <- layer$data
  painted <- layer$painted
  lapply(seq_len(nrow(data)), function(i) list(
      category = layer$category_of[i], level = layer$level_of[i], x = (data$xmin[i] + data$xmax[i]) / 2,
      width = data$xmax[i] - data$xmin[i], value = if (data$ymin[i] == 0) data$ymax[i] else data$ymin[i],
      fill = if (painted$fill[i] != data$fill[i]) hex(painted$fill[i]),
      edge = if (!is.na(painted$colour[i])) hex(painted$colour[i]),
      edge_width = if (!is.na(painted$colour[i])) stroke(painted$linewidth[i])))
}

bar_reader <- list(
  name = "bars", geoms = c("GeomCol", "GeomBar"), wrapper = "tavotto_bar", x = "category",
  scale = function(guide) list(fills = as.list(vapply(guide$fills, hex, "", USE.NAMES = FALSE))),
  check = check_bar, check_data = check_bar_data, read = read_bars,
  locate = locate_bars, fields = bar_fields
)
