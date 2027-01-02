# geom_col 和 geom_bar 在 stat 与 position 计算后共用同一种矩形数据。
check_bar <- function(layer) {
  need(class(layer$position)[1L] %in% c("PositionDodge", "PositionDodge2", "PositionIdentity",
                                      "PositionStack", "PositionFill"), "r_bar_position")
}

check_bar_data <- function(data) {
  need(nrow(data) > 0L && any(complete.cases(data[c("xmin", "xmax", "ymin", "ymax")])),
       "r_missing_values")
}

read_bars <- function(data, painted, scale, layer) {
  # 按几何真正绘制的行取矩形。写回仍用 ggplot_build() 去缺失值前的下标。
  data$.source_row <- seq_len(nrow(data))
  original <- data
  data <- layer$geom$handle_na(data, layer$computed_geom_params)
  need(nrow(data) > 0L && all(vapply(data[c("xmin", "xmax", "ymin", "ymax")],
       function(v) all(is.finite(v)), TRUE)), "r_missing_values")
  horizontal <- any(data$flipped_aes)
  data <- ggplot2::flip_data(data, horizontal)
  opacity <- unique(ifelse(is.na(data$alpha), 1, data$alpha))
  need(length(opacity) == 1L && opacity > 0 && opacity <= 1, "r_translucent_bars")

  fill_scale <- scale("fill")
  levels_shown <- if (is.null(fill_scale)) character(0) else as.character(fill_scale$get_limits())
  if (length(levels_shown)) {
    need(fill_scale$is_discrete(), "r_continuous_fill")
    fills <- fill_scale$map(fill_scale$get_limits())
    need(!anyDuplicated(fills), "r_shared_group_colour")
    need(!anyDuplicated(vapply(fills, hex, "")), "r_legend_colours_repeated")
    level_of <- match(data$fill, fills)
    need(!anyNA(level_of), "r_bar_colour_not_in_legend")
  } else {
    # A fixed vector may leave individual bins hollow. Keep the one common
    # solid ink on the series and let bar_fields record each missing fill.
    solid <- unique(data$fill[!is.na(data$fill)])
    need(length(solid) <= 1L, "r_fill_without_legend")
    fills <- if (length(solid)) solid else data$fill[1L]
    data$fill <- rep(fills, nrow(data))
    level_of <- rep(1L, nrow(data))
  }
  # 副本在 handle_na() 之前定位。同类同组的缺失行也会命中，须以构建行号消歧。
  dropped_match <- FALSE
  if (nrow(original) > nrow(data)) {
    full <- ggplot2::flip_data(original, horizontal)
    keys <- round((full$xmin + full$xmax) / 2)
    if (length(levels_shown)) keys <- paste(keys, match(full$fill, fills))
    kept <- data$.source_row
    dropped_match <- any(keys[kept] %in% keys[-kept])
  }
  changed <- attr(painted, "tavotto_fills")
  if (length(changed)) {
    fills[changed$level] <- changed$fill
    data$fill <- fills[level_of]
  }
  edge <- attr(painted, "tavotto_edge")
  sample <- if (!is.null(edge)) list(hex(edge), stroke(painted$linewidth[data$.source_row[1L]]))
  list(data = data, painted = painted[data$.source_row, ], level_of = level_of,
       stack = inherits(layer$position, "PositionStack"), dropped_match = dropped_match,
       flipped_back = !horizontal && isTRUE(layer$computed_geom_params$flipped_aes),
       guide = list(aesthetic = "fill", scale = fill_scale, levels = levels_shown, fills = fills,
                    layer_fills = length(changed) > 0L,
                    shown = if (length(levels_shown) && !isFALSE(layer$show.legend))
                      as.character(fill_scale$get_breaks()),
                    horizontal = horizontal, edge = sample, opacity = round(255 * opacity) / 255))
}

# 版面确定后才判断类别归属和重复柱，与原来的拒绝顺序一致。
locate_bars <- function(layer, axes) {
  data <- layer$data
  axis <- if (layer$guide$horizontal) axes$y else axes$x
  layer$by_row <- axis$kind != "category"
  if (!layer$by_row) {
    category <- match(round((data$xmin + data$xmax) / 2), unlist(axis$major))
    need(!anyNA(category), "r_bar_without_category")
    repeated <- anyDuplicated(paste(category, layer$level_of)) != 0L
    need(!repeated || layer$stack, "r_duplicate_bar")
    # 翻回竖向的横柱仍要在原 y 轴上找类别，不能用只查原 x 轴的旧单层写法。
    # 行号也能区分重复柱、缺失类别和字面值 "NA"。
    layer$by_row <- layer$flipped_back || repeated ||
      anyNA(unlist(axis$categories[category], use.names = FALSE))
    layer$category_of <- category
  }
  layer
}

bar_fields <- function(layer) {
  data <- layer$data
  painted <- layer$painted
  # 负向堆叠时 y 在靠零的一端，不能把 y 当作柱长或柱顶。
  down <- data$ymax <= 0
  rows <- lapply(seq_len(nrow(data)), function(i) list(
      category = layer$category_of[i], row = if (layer$by_row) data$.source_row[i], level = layer$level_of[i],
      x = (data$xmin[i] + data$xmax[i]) / 2, width = data$xmax[i] - data$xmin[i],
      baseline = if (down[i]) data$ymax[i] else data$ymin[i],
      value = if (down[i]) data$ymin[i] else data$ymax[i],
      fill = if (!identical(painted$fill[i], data$fill[i])) hex(painted$fill[i]),
      edge = if (!is.na(painted$colour[i])) hex(painted$colour[i]),
      edge_width = if (!is.na(painted$colour[i])) stroke(painted$linewidth[i])))
  # 仅供写回。row 还表示类别位置是计算结果，普通类别列不能因此改变。
  if (!layer$by_row && layer$dropped_match) {
    for (i in seq_along(rows)) rows[[i]]$copy_row <- data$.source_row[i]
  }
  rows
}

bar_reader <- list(
  name = "bars", geoms = c("GeomCol", "GeomBar"), wrapper = "tavotto_bar",
  x = c("category", "linear", "date"), y = c("category", "linear", "date"), flip = TRUE,
  scale = function(guide) list(fills = as.list(vapply(guide$fills, hex, "", USE.NAMES = FALSE)),
                               layer_fills = guide$layer_fills,
                               shown = as.list(if (is.numeric(guide$mapping)) guide$shown),
                               horizontal = guide$horizontal, edge = guide$edge, opacity = guide$opacity),
  check = check_bar, check_data = check_bar_data, read = read_bars,
  locate = locate_bars, fields = bar_fields
)
