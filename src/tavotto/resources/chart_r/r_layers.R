# 按继承关系先登记具体类，后登记一般类（GeomStep 在 GeomPath 前，GeomBar 在 GeomRect 前）。
geometries <- list(bar_reader, distribution_reader)

# 图层与 ggplot_build() 的数据按原下标配对。先检查几何与位置，避免在不支持的图上求值。
layer_reader <- function(layer, unknown = "r_geometry_unrecognised", registry = geometries) {
  fixed <- layer$aes_params$fill # a gradient arrives alone or wrapped in a list
  need(!inherits(fixed, "GridPattern") && !(is.list(fixed) && any(vapply(fixed, inherits, TRUE, "GridPattern"))),
       "r_gradient_fill")
  for (reader in registry) {
    if (inherits(layer$geom, reader$geoms)) {
      reader$check(layer)
      return(reader)
    }
  }
  refuse(unknown)
}

# The entry point composes the installed families and owns multilayer admission.
layer_readers <- function(layers) {
  need(length(layers) > 0L, "r_layer_count")
  # 映射文字与区间只登记为柱上叠加层。独立注释有自己的坐标与文字。
  overlays <- if (inherits(layers[[1L]]$geom, bar_reader$geoms)) list(range_reader, label_reader)
  registry <- c(geometries, overlays, line_readers())
  readers <- lapply(layers, function(layer) {
    unknown <- if (inherits(layer$geom, "GeomBar")) "r_not_bar" else "r_geometry_unrecognised"
    if (inherits(layer$geom, "GeomText") && isFALSE(layer$inherit.aes))
      return(layer_reader(layer, unknown, list(label_reader)))
    if (identical(class(layer$geom)[1L], "GeomRect") && isFALSE(layer$inherit.aes)) {
      # A fixed annotation has the same data bounds and row edits as a
      # column, but may appear on either side of a point or a path.
      rectangle <- bar_reader
      rectangle$name <- "rectangles"
      rectangle$geoms <- "GeomRect"
      rectangle$trained <- rectangle_reader
      return(layer_reader(layer, unknown, list(rectangle)))
    }
    layer_reader(layer, unknown, registry)
  })
  kinds <- vapply(readers, function(r) r$name, "")
  # 图内文字由最后一批文字对象绘制，不能盖住本应画在它上面的图层。
  need(!is.unsorted(kinds == "labels"), "r_layer_count")
  base <- kinds[!kinds %in% c("segments", "rectangles")]
  if ("bars" %in% base) {
    histogram <- all(vapply(layers[kinds == "bars"], function(x) inherits(x$stat, "StatBin"), TRUE))
    if (histogram && all(vapply(layers[kinds == "bands"], function(x) inherits(x$geom, "GeomDensity"), TRUE)))
      base <- base[base != "bands"]
    need(base[1L] == "bars" && all(base %in% c("bars", "ranges", "points", "labels")), "r_layer_count")
  }
  readers
}

read_layers <- function(handlers, built, painted) {
  # CoordFlip 交换面板方向，不交换 ggplot_build() 返回的列。仅在读取时
  # 转到画面方向，脚本副本仍按原来的轴和行号选中对象。
  display <- function(data) {
    if (!inherits(built$layout$coord, "CoordFlip")) return(data)
    data <- ggplot2::flip_data(data, TRUE)
    if (!is.null(data$flipped_aes)) data$flipped_aes <- !data$flipped_aes
    data
  }
  lapply(seq_along(handlers), function(i) {
    reader <- handlers[[i]]
    item <- built$plot$layers[[i]]
    # 固定颜色的层不继承相邻层的映射。单层保留对显式但未使用的比例尺的旧检查。
    mapped <- setdiff(names(item$computed_mapping), names(item$aes_params))
    scale <- function(name) {
      if (length(handlers) == 1L || name %in% mapped) built$plot$scales$get_scales(name)
    }
    layer <- if (is.null(reader$project)) {
      reader$read(display(built$data[[i]]), display(painted$data[[i]]), scale, painted$plot$layers[[i]])
    } else {
      reader$project(built$data[[i]], painted$data[[i]], painted$plot$layers[[i]], built$layout)
    }
    if (!is.null(reader$guide)) layer <- reader$guide(layer, item, scale, built$plot$guides$params)
    layer$index <- i
    layer$reader <- reader
    if (!is.null(layer$data$.observed_x)) layer$swapped <- inherits(built$layout$coord, "CoordFlip")
    # 使用 ggplot2 实际合并后的图例。同色不同映射不能合并，同一映射的线、点可以共用键。
    aesthetic <- layer$guide$aesthetic
    guides <- which(vapply(built$plot$guides$params, function(p) aesthetic %in% p$aesthetic, TRUE))
    layer$guide$mapping <- if (length(guides) == 1L) guides[[1L]] else aesthetic
    layer
  })
}

layer_fields <- function(layer) {
  reader <- layer$reader
  list(index = layer$index, geometry = reader$name, data = reader$fields(layer),
       scale = c(list(mapping = layer$guide$mapping, levels = as.list(layer$guide$levels)),
                 reader$scale(layer$guide)))
}

helper_conflict <- function(user) {
  # 存过的脚本已有同一份辅助函数。再次另存仍沿用它们，不求值用户的延迟绑定。
  conflict <- function(name) {
    if (!exists(name, envir = user)) return(FALSE)
    if (!exists(name, envir = user, inherits = FALSE) || bindingIsActive(name, user)) return(TRUE)
    value <- do.call(substitute, list(as.name(name), user))
    !identical(value, get(name, envir = environment(helper_conflict)), ignore.environment = TRUE)
  }
  any(vapply(c("tavotto_bar", "tavotto_group"), conflict, TRUE))
}
