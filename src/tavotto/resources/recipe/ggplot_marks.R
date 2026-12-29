# ggplot2 的图层 → 配方的 marks。画法照各 Geom 的 draw_panel / draw_group：它怎么画，这里就怎么写。
# 不认得的几何与参数一律 refuse，绝不少画。
recipe_marks <- function(ctx) {
  build <- ctx$build
  plot <- build$plot
  coord <- build$layout$coord
  if (inherits(coord, c("CoordSf", "CoordMap", "CoordQuickmap", "CoordRadial"))) {
    refuse(class(coord)[1])
    return(list())
  }
  if (inherits(coord, c("CoordTrans", "CoordTransform"))) {
    moved <- recipe_coord_data(ctx)
    if (is.null(moved)) return(list())
    build <- ctx$build <- moved
  }
  polar <- inherits(coord, "CoordPolar")
  flip <- inherits(coord, "CoordFlip")
  # 屏幕方向与数据方向对调：coord_flip，或极坐标里 y 是角向（配方的 x 恒为角向）
  swap <- flip || (polar && identical(coord$theta, "y"))
  layout <- build$layout$layout
  marks <- list()
  used <- character()
  # id = 图层序号 + 面板 + 种类 + 离散分组值：同一脚本重跑、数据变了也不变
  add <- function(layer, panel, kind, ..., label = NA, keys = NULL, group = NA) {
    base <- paste(c(paste0("m", layer), paste0("p", panel), kind, if (!is.na(group)) group), collapse = "-")
    id <- base
    n <- 1
    while (id %in% used) {
      n <- n + 1
      id <- paste0(base, "-", n)
    }
    used <<- c(used, id)
    mark <- c(list(id = id, panel = paste0("p", panel), kind = kind, label = label), list(...))
    # 按美学分开的图例键（一项都没有就不给，免得序列化成 []）
    if (length(keys)) mark$keys <- as.list(keys)
    # 同一层同一面板拆开的散点在来源里是按数据行一起画的
    if (!is.null(mark$order)) mark$stack <- paste0("m", layer, "-p", panel)
    marks[[length(marks) + 1]] <<- mark
  }
  for (i in seq_along(build$data)) {
    data <- build$data[[i]]
    if (is.null(data) || !nrow(data)) next
    layer <- plot$layers[[i]]
    keys <- recipe_keys(plot, layer, data)
    # .key 只用来分组：同一组合的图例文字是同一个系列
    data$.key <- keys$key
    data$.label <- keys$label
    data$.group <- keys$group
    before <- length(marks)
    refused <- length(unsupported$items)
    for (panel in sort(unique(as.integer(data$PANEL)))) {
      d <- data[as.integer(data$PANEL) == panel, , drop = FALSE]
      env <- recipe_panel_env(ctx, layout, panel, swap, polar)
      d$.row_all <- which(as.integer(data$PANEL) == panel)
      # 按组画的图层后一组压着前一组，和数据里的行序无关
      if (inherits(layer$geom, c("GeomPath", "GeomRibbon", "GeomSmooth", "GeomPolygon", "GeomViolin"))) d <- d[order(d$group), , drop = FALSE]
      d$.row <- seq_len(nrow(d))
      env$layer <- layer
      env$layout <- build$layout
      env$mapped <- c(names(layer$mapping), if (isTRUE(layer$inherit.aes)) names(plot$mapping))
      params <- c(layer$geom_params, list(.stat = layer$stat_params))
      class <- class(layer$geom)[1]
      if (class %in% RECIPE_ANGLED) {
        params <- recipe_corners(class, params, d, env)
        if (is.null(params)) {
          refuse(class, "尖角超出截断长度，各输出画法不一")
          next
        }
      }
      recipe_layer(layer$geom, params, d, env, function(kind, ..., rows = integer()) {
        first <- if (length(rows)) rows[1] else 1
        fields <- recipe_stroke(kind, params, list(...))
        do.call(add, c(list(i, panel, kind), fields, list(label = d$.label[first], keys = keys$sets[[d$.row_all[first]]], group = d$.group[first])))
      })
    }
    silent <- length(marks) == before && length(unsupported$items) == refused && !inherits(layer$geom, "GeomBlank")
    # 位置全缺失的行本来就画不出（只为在图例里添一项的常见写法），键照 R 量到的样子画；
    # 有能画的行却什么也没画出来，才是漏画
    at <- intersect(c("x", "y", "xintercept", "yintercept", "intercept"), names(data))
    drawable <- Reduce(`&`, lapply(data[at], function(v) !is.na(v)), rep(TRUE, nrow(data)))
    if (silent && any(drawable) && any(lengths(keys$sets) > 0)) refuse(class(layer$geom)[1], "没有可画的数据、却在图例里占着键")
  }
  marks
}

# 图层指定的线端与连接方式写到每一处描边上；没指定的沿用各画法的缺省
recipe_stroke <- function(kind, params, fields) {
  # 小提琴的画法不把线端与连接方式传给多边形
  if (kind == "violins") return(fields)
  cap <- params$lineend
  cap <- if (is.character(cap) && cap %in% c("round", "square")) cap
  join <- params$linejoin
  join <- if (is.character(join)) switch(join, round = "round", bevel = "bevel", mitre = "miter", miter = "miter")
  # 标签框是 grid 的圆角矩形，线端与连接缺省都是圆的（虚线框、直角粗框看得出来）
  if (kind == "text" && is.null(params$lineend)) cap <- "round"
  if (kind == "text" && is.null(params$linejoin)) join <- "round"
  if (is.null(cap) && is.null(join)) return(fields)
  with <- function(line) {
    if (!is.list(line) || is.null(line$width)) return(line)
    line$cap <- cap
    line$join <- join
    line
  }
  if (is.list(fields$line)) fields$line <- with(fields$line)
  if (is.list(fields$median_line)) fields$median_line <- with(fields$median_line)
  if (is.list(fields$whisker_line)) fields$whisker_line <- with(fields$whisker_line)
  if (is.list(fields$caps)) fields$caps$line <- with(fields$caps$line)
  if (kind == "band" && is.list(fields$edge)) fields$edge <- lapply(fields$edge, with)
  if (kind == "grid" && is.list(fields$edge)) fields$edge <- with(fields$edge)
  if (kind == "text" && is.list(fields$box) && is.list(fields$box$edge)) fields$box$edge <- with(fields$box$edge)
  if (kind == "bars") {
    fields$edge_cap <- cap
    fields$edge_join <- join
  }
  fields
}

# 图例对应关系与系列身份。sets = 每行各美学的图例文字；label = 其中第一个；key = 全部（分组用）；
# group = 各离散美学的分组值（不随显示名变）
recipe_keys <- function(plot, layer, data) {
  n <- nrow(data)
  out <- list(key = rep(NA_character_, n), label = rep(NA_character_, n), group = rep(NA_character_, n), sets = vector("list", n))
  mapped <- c(names(layer$mapping), if (isTRUE(layer$inherit.aes)) names(plot$mapping))
  for (aesthetic in c("colour", "fill", "shape", "linetype")) {
    if (!aesthetic %in% mapped || is.null(data[[aesthetic]])) next
    scale <- plot$scales$get_scales(aesthetic)
    if (is.null(scale) || !scale$is_discrete()) next
    breaks <- scale$get_breaks()
    breaks <- breaks[!is.na(breaks)]
    if (!length(breaks)) next
    at <- match(as.character(data[[aesthetic]]), as.character(scale$map(breaks)))
    part <- paste0(aesthetic, "=", as.character(breaks)[at])
    out$group <- ifelse(is.na(at), out$group, ifelse(is.na(out$group), part, paste(out$group, part, sep = ",")))
    if (isFALSE(layer$show.legend)) next
    labels <- scale$get_labels(breaks)
    if (is.null(labels)) next
    text <- as.character(labels)[at]
    key <- recipe_key_text(labels, breaks)[at]
    for (j in which(!is.na(at))) out$sets[[j]][[aesthetic]] <- key[j]
    out$label <- ifelse(is.na(out$label), text, out$label)
    out$key <- ifelse(is.na(key), out$key, ifelse(is.na(out$key), key, paste(out$key, key, sep = "\r")))
  }
  out
}

# coord_trans：统计在原始数值上算、画的时候才变换坐标。把图层数据换到变换后的坐标，之后与标度变换同一条路。
# 只认变换后形状仍由端点决定的几何（点、字、轴对齐的矩形与线段）；折线按 ggplot 自己的细分加点。
recipe_coord_data <- function(ctx) {
  build <- ctx$build
  coord <- build$layout$coord
  straight <- c("GeomPoint", "GeomStep", "GeomText", "GeomLabel", "GeomCol", "GeomBar", "GeomRect", "GeomTile",
                "GeomErrorbar", "GeomLinerange", "GeomPointrange", "GeomHline", "GeomVline", "GeomBlank")
  munched <- c("GeomLine", "GeomPath")
  moved <- function(v, trans) {
    at <- which(is.finite(v))
    v <- as.numeric(v)
    v[at] <- trans$transform(v[at])
    v
  }
  for (i in seq_along(build$data)) {
    class <- base::class(build$plot$layers[[i]]$geom)[1]
    if (!class %in% c(straight, munched)) {
      refuse(class(coord)[1], class)
      return(NULL)
    }
    d <- build$data[[i]]
    if (class %in% munched) {
      if (anyNA(d$x) || anyNA(d$y)) {
        refuse(class(coord)[1], "缺失值处的折线")
        return(NULL)
      }
      d <- do.call(rbind, lapply(split(d, d$PANEL, drop = TRUE), function(part) {
        pp <- build$layout$panel_params[[as.integer(part$PANEL[1])]]
        part <- part[order(part$group), ]
        fine <- ggplot2:::coord_munch(coord, part, pp)
        # 细分结果是面板里的相对位置：换回变换后的坐标
        fine$x <- pp$x.range[1] + as.numeric(fine$x) * diff(pp$x.range)
        fine$y <- pp$y.range[1] + as.numeric(fine$y) * diff(pp$y.range)
        fine
      }))
    } else {
      for (n in intersect(names(d), c("x", "xmin", "xmax", "xend", "xintercept"))) d[[n]] <- moved(d[[n]], coord$trans$x)
      for (n in intersect(names(d), c("y", "ymin", "ymax", "yend", "yintercept"))) d[[n]] <- moved(d[[n]], coord$trans$y)
    }
    build$data[[i]] <- d
  }
  build
}

# 一个面板里的坐标换算与实际尺寸（bigpts）
recipe_panel_env <- function(ctx, layout, panel, swap, polar) {
  build <- ctx$build
  row <- layout[match(panel, as.integer(layout$PANEL)), ]
  pp <- build$layout$panel_params[[panel]]
  range_of <- function(axis) {
    r <- if (polar) pp[[if (axis == "x") "theta.range" else "r.range"]] else pp[[paste0(axis, ".range")]]
    if (is.null(r)) r <- pp[[axis]]$continuous_range
    as.numeric(r)
  }
  scales <- list(x = build$layout$panel_scales_x[[row$SCALE_X]], y = build$layout$panel_scales_y[[row$SCALE_Y]])
  if (swap) scales <- list(x = scales$y, y = scales$x)
  # 每条轴一对换算：变换后的值 ↔ 配方里的值（原始数值；时刻按当地时间算 1970 起的天数）
  convert <- function(scale) {
    trans <- tryCatch(scale$get_transformation(), error = function(e) NULL)
    name <- if (is.null(trans)) "" else trans$name
    if (grepl("^log-", name)) return(list(inverse = trans$inverse, forward = trans$transform, log = TRUE, reversed = FALSE))
    if (name == "reverse") return(list(inverse = function(v) -v, forward = function(v) -v, log = FALSE, reversed = TRUE))
    if (name == "time") {
      shift <- time_shift(scale)
      return(list(inverse = function(v) (v + shift) / 86400, forward = function(v) v * 86400 - shift, log = FALSE, reversed = FALSE))
    }
    curve <- scale_curve(scale)
    if (!is.null(curve)) {
      inverse <- function(v) {
        raw <- curve$inverse(v)
        # 变换空间里画得出、却换不回原始数值的点：宁可整张不画，也不能悄悄丢掉
        if (any((is.nan(raw) | is.infinite(raw)) & is.finite(v))) refuse("transformed axis", "数值超出变换的定义域")
        raw
      }
      return(list(inverse = inverse, forward = curve$forward, log = FALSE, curved = TRUE, reversed = FALSE))
    }
    list(inverse = identity, forward = identity, log = FALSE, reversed = FALSE)
  }
  conv <- list(x = convert(scales$x), y = convert(scales$y))
  for (axis in c("x", "y")) {
    trans <- build$layout$coord$trans[[axis]]
    if (inherits(build$layout$coord, c("CoordTrans", "CoordTransform")) && !identical(trans$name, "identity")) {
      conv[[axis]] <- convert(list(get_transformation = function() trans))
    }
  }
  forward <- list(x = conv$x$forward, y = conv$y$forward)
  ranges <- list(x = range_of("x"), y = range_of("y"))
  # ±Inf 贴到面板边
  value <- function(v, axis) {
    v <- as.numeric(v)
    v[which(v == -Inf)] <- ranges[[axis]][1]
    v[which(v == Inf)] <- ranges[[axis]][2]
    conv[[axis]]$inverse(v)
  }
  # 在这个面板的视口里算：grid 按画上去那一刻的实际尺寸定曲线之类的形状
  inside <- function(measure) {
    cells <- ctx$table$layout[grepl("^panel", ctx$table$layout$name), ]
    cell <- cells[cells$t == sort(unique(cells$t))[row$ROW] & cells$l == sort(unique(cells$l))[row$COL], ][1, ]
    grid::upViewport(0)
    grid::seekViewport(sprintf("%s.%d-%d-%d-%d", cell$name, cell$t, cell$r, cell$b, cell$l))
    on.exit(grid::upViewport(0))
    measure()
  }
  size <- function() {
    inside(function() c(grid::convertWidth(grid::unit(1, "npc"), "bigpts", TRUE), grid::convertHeight(grid::unit(1, "npc"), "bigpts", TRUE)))
  }
  list(
    plot = build$plot, forward = forward, value = value, size = size, inside = inside, pp = pp, coord = build$layout$coord,
    ranges = ranges, swap = swap, polar = polar,
    log = c(x = conv$x$log, y = conv$y$log), curved = c(x = isTRUE(conv$x$curved), y = isTRUE(conv$y$curved)), reversed = c(x = conv$x$reversed, y = conv$y$reversed)
  )
}

# ---- 样式换算 ----------------------------------------------------------------

recipe_st <- function(v) { # 全同写单个值，否则写与数据等长的数组
  if (!length(v)) return(NA)
  if (length(unique(v)) == 1) v[[1]] else I(unname(v))
}

recipe_colour <- function(v, alpha = NULL, n = length(v)) {
  if (is.null(v)) return(rep(NA_character_, n))
  if (!is.null(alpha)) v <- ggplot2::alpha(v, alpha)
  hex(v)
}

recipe_dash <- function(linetype, lwd) {
  if (is.null(linetype) || is.na(linetype)) return(NA)
  lt <- as.character(linetype)
  named <- c("0" = "blank", "1" = "solid", "2" = "dashed", "3" = "dotted", "4" = "dotdash", "5" = "longdash", "6" = "twodash")
  if (lt %in% names(named)) lt <- named[[lt]]
  pattern <- c(dashed = "44", dotted = "13", dotdash = "1343", longdash = "73", twodash = "2262")
  if (lt %in% c("solid", "blank")) return(NA)
  if (lt %in% names(pattern)) lt <- pattern[[lt]]
  I(strtoi(strsplit(lt, "")[[1]], 16L) * max(lwd, 1) * 0.75)
}

# 一段线的样式；colour 已带 alpha
recipe_line <- function(colour, linewidth, linetype = 1) {
  linewidth <- if (is.null(linewidth) || is.na(linewidth)) 0 else linewidth
  if (is.na(colour) || linewidth <= 0 || identical(as.character(linetype), "blank") || identical(as.character(linetype), "0")) return(NA)
  lwd <- linewidth * PT
  list(color = colour, width = lwd * 0.75, dash = recipe_dash(linetype, lwd))
}

# 新版 ggplot2 里停用的参数是占位对象，不是数
recipe_num <- function(v, default) if (is.numeric(v)) v[1] else default

recipe_col <- function(d, name, default = NA) if (is.null(d[[name]])) rep(default, nrow(d)) else d[[name]]

recipe_split <- function(...) {
  k <- paste(..., sep = "\r")
  unname(split(seq_along(k), factor(k, unique(k))))
}

# pch → 配方形状名、外接圆直径 / R 的符号半径 r（r = 0.375 × fontsize，实测各形状得出）
TRC0 <- 1.55512030155621
RECIPE_PCH <- data.frame(
  marker = c("s", "o", "^", "+", "x", "D", "v", "square_x", "asterisk", "diamond_plus", "circle_plus", "triangles",
             "square_plus", "circle_x", "square_triangle", "s", "o", "^", "D", "o", "o", "o", "s", "D", "^", "v"),
  d = c(2 * sqrt(2), 2, 2 * TRC0, 2 * sqrt(2), 2 * sqrt(2), 2 * sqrt(2), 2 * TRC0, 2 * sqrt(2), 2 * sqrt(2), 2 * sqrt(2), 2,
        2 * sqrt(1.34677368708860^2 + 1.16634022616726^2), 2 * sqrt(2), 2 * sqrt(2), 2 * sqrt(2), 2 * sqrt(2), 2, 2 * TRC0, 2, 2, 4 / 3, 2, 2 * sqrt(2) * 0.886226925452758,
        2 * 1.2533141373155, 2 * TRC0, 2 * TRC0)
)

# 一批点（已是屏幕坐标、同一形状名之内拆分）
recipe_points <- function(x, y, shape, size, stroke, colour, fill, alpha, emit, rows, env) {
  n <- length(x)
  shape <- ggplot2:::translate_shape_string(shape)
  if (!is.numeric(shape)) {
    refuse("point shape", "字符形状")
    return(invisible())
  }
  shape <- rep(shape, length.out = n)
  if (any(!is.na(shape) & (shape < 0 | shape > 25))) refuse("point shape", "pch 超出 0-25")
  # 描边色缺失的点来源整个不画（填色的形状也一样）
  keep <- which(!is.na(x) & !is.na(y) & !is.na(shape) & shape >= 0 & shape <= 25 & !is.na(size) & !is.na(rep(colour, length.out = n)))
  if (!length(keep)) return(invisible())
  stroke <- rep(stroke, length.out = n)
  stroke[is.na(stroke)] <- 0
  col <- recipe_colour(rep(colour, length.out = n), rep(alpha, length.out = n))
  bg <- recipe_colour(rep(fill, length.out = n), rep(alpha, length.out = n))
  r <- 0.375 * (rep(size, length.out = n) * PT + stroke * 96 / 25.4 / 2)
  lwd <- stroke * 96 / 25.4 / 2 * 0.75
  face <- ifelse(shape >= 21, bg, ifelse(shape >= 15, col, NA))
  edge <- ifelse(shape >= 15 & shape <= 18, NA, col)
  width <- ifelse(is.na(edge), 0, lwd)
  spec <- RECIPE_PCH[shape + 1, ]
  # 连续色阶：21–25 的颜色在填充上（fill），其余在 colour 上；只映射描边、填充另给颜色的画不成色阶
  colour <- rep(colour, length.out = n)
  fill <- rep(fill, length.out = n)
  opacity <- rep(alpha, length.out = n)
  continuous <- function(j) {
    if (length(unique(opacity[j])) > 1) return(NULL)
    if (all(shape[j] >= 21)) return(recipe_mapped(env, "fill", fill[j]))
    if (all(shape[j] <= 20)) return(recipe_mapped(env, "colour", colour[j]))
    NULL
  }
  series <- recipe_split(spec$marker[keep], rows$key[keep])
  for (ids in series) {
    j <- keep[ids]
    mark <- list("points",
      x = I(x[j]), y = I(y[j]), marker = spec$marker[j[1]], size = recipe_st((spec$d * r)[j]),
      face = recipe_st(face[j]), edge = recipe_st(edge[j]), edge_width = recipe_st(width[j]), rows = rows$index[j]
    )
    if (length(series) > 1) mark$order <- I(rows$index[j])
    do.call(emit, c(mark, continuous(j)))
  }
}

recipe_rows <- function(d, index = seq_len(nrow(d))) list(index = index, key = as.character(d$.key)[index])

# ---- 各几何 ------------------------------------------------------------------

# 屏幕坐标下的列：对调时 x* 与 y* 互换
recipe_screen <- function(d, env) {
  if (env$swap) {
    pairs <- list(c("x", "y"), c("xmin", "ymin"), c("xmax", "ymax"), c("xend", "yend"), c("xintercept", "yintercept"))
    for (p in pairs) {
      a <- d[[p[1]]]
      b <- d[[p[2]]]
      d[[p[1]]] <- b
      d[[p[2]]] <- a
    }
  }
  for (name in intersect(c("x", "xmin", "xmax", "xend", "xintercept"), names(d))) d[[name]] <- env$value(d[[name]], "x")
  for (name in intersect(c("y", "ymin", "ymax", "yend", "yintercept"), names(d))) d[[name]] <- env$value(d[[name]], "y")
  # 倒序轴上由位置调整、统计变换算出来的 min / max（柱、宽度）还原后整列是反的；
  # 直接映射的上下界（误差棒、带）本来就对，不能无条件对调
  for (axis in c("x", "y")) {
    ends <- paste0(axis, c("min", "max"))
    if (!env$reversed[[axis]] || !all(ends %in% names(d))) next
    gap <- as.numeric(d[[ends[1]]]) - as.numeric(d[[ends[2]]])
    if (all(gap >= 0, na.rm = TRUE) && any(gap > 0, na.rm = TRUE)) d[ends] <- list(d[[ends[2]]], d[[ends[1]]])
  }
  d
}

# 各几何会照着画的参数（取什么值都行：画法里读了它，或它只改数据、数据里已经体现）。
# 不在表里又给了值的一律拒绝：新版本多出来的参数、拼错的参数都不会被悄悄忽略。
RECIPE_COMMON <- c("na.rm", "orientation", "lineend", "linejoin", "linemitre", ".stat")
RECIPE_PARAMS <- list(
  GeomLine = c("arrow", "arrow.fill"), GeomPath = c("arrow", "arrow.fill"), GeomFunction = c("arrow", "arrow.fill"),
  GeomStep = c("direction", "arrow", "arrow.fill"), GeomSmooth = "se", GeomRibbon = "outline.type", GeomArea = "outline.type", GeomDensity = "outline.type",
  GeomRaster = c("interpolate", "hjust", "vjust"), GeomBar = "just", GeomCol = "just",
  GeomPolygon = "rule", GeomContourFilled = "rule", GeomDensity2dFilled = "rule",
  GeomPointrange = "fatten", GeomCrossbar = c("fatten", "middle_gp", "box_gp", "width"),
  GeomErrorbar = c("width", "height"), GeomErrorbarh = c("width", "height"),
  GeomBoxplot = c("outliers", "outlier_gp", "whisker_gp", "median_gp", "box_gp", "staple_gp", "notch", "notchwidth", "staplewidth", "varwidth", "fatten"),
  GeomViolin = "quantile_gp", GeomText = c("parse", "check_overlap", "size.unit"),
  GeomLabel = c("parse", "size.unit", "label.padding", "label.r", "border.colour", "text.colour"),
  GeomSegment = c("arrow", "arrow.fill"), GeomSpoke = c("arrow", "arrow.fill"),
  GeomCurve = c("curvature", "angle", "ncp", "arrow", "arrow.fill"),
  GeomLogticks = c("base", "sides", "outside", "scaled", "short", "mid", "long"),
  GeomRug = c("sides", "outside", "length"),
  GeomDotplot = c("binaxis", "stackdir", "stackratio", "dotsize", "stackgroups")
)
# 拐角是任意角度的几何：尖角连接在两个渲染器里的截断长度不同
RECIPE_ANGLED <- c("GeomLine", "GeomPath", "GeomStep", "GeomFunction", "GeomQuantile", "GeomDensity2d", "GeomContour", "GeomSmooth",
  "GeomRibbon", "GeomArea", "GeomDensity", "GeomPolygon", "GeomContourFilled", "GeomDensity2dFilled", "GeomSegment", "GeomSpoke", "GeomRug")

# 浮点尾数之外还有差别
recipe_varies <- function(v) length(v) > 1 && diff(range(v)) > 1e-9 * max(abs(v))

recipe_gate <- function(class, params) {
  given <- function(v) !is.null(v) && !(length(v) == 1 && is.atomic(v) && is.na(v))
  extra <- setdiff(names(params), c(RECIPE_COMMON, RECIPE_PARAMS[[class]]))
  extra <- extra[vapply(params[extra], given, TRUE)]
  if (length(extra)) return(refuse(class, paste("参数", extra[1])))
  if (given(params$linemitre) && params$linemitre != 10 && !identical(params$linejoin, "round") && !identical(params$linejoin, "bevel")) return(refuse(class, "参数 linemitre"))
  stroke <- c("colour", "linewidth", "linetype")
  known <- list(outlier_gp = c("colour", "fill", "shape", "size", "stroke", "alpha"), quantile_gp = stroke,
    box_gp = stroke, median_gp = stroke, middle_gp = stroke, whisker_gp = stroke, staple_gp = stroke)
  for (name in names(known)) {
    set <- names(Filter(given, params[[name]]))
    other <- setdiff(set, known[[name]])
    if (length(other)) return(refuse(class, paste0("参数 ", name, "$", other[1])))
  }
  NULL
}

# 尖角连接超过截断长度就削平，而截断长度各家不同：来源缺省 10、PDF 10、SVG 4、位图不削。
# 只有每个拐角在来源和三种输出里得到同一种画法时才照画

# 各拐角的尖角长与线宽之比（点列按显示坐标给）
recipe_ratios <- function(x, y, closed = FALSE) {
  ok <- is.finite(x) & is.finite(y)
  x <- x[ok]
  y <- y[ok]
  if (length(x) < 2) return(numeric())
  moved <- c(TRUE, abs(diff(x)) + abs(diff(y)) > 1e-6)
  x <- x[moved]
  y <- y[moved]
  n <- length(x)
  if (closed && n > 2 && abs(x[n] - x[1]) + abs(y[n] - y[1]) <= 1e-6) n <- n - 1
  if (n < 3) return(numeric())
  at <- if (closed) seq_len(n) else 2:(n - 1)
  before <- if (closed) c(n, seq_len(n - 1)) else at - 1
  after <- if (closed) c(2:n, 1) else at + 1
  ux <- x[before] - x[at]
  uy <- y[before] - y[at]
  vx <- x[after] - x[at]
  vy <- y[after] - y[at]
  cosine <- (ux * vx + uy * vy) / sqrt((ux^2 + uy^2) * (vx^2 + vy^2))
  sqrt(2 / pmax(1 - cosine, 0))
}

# 显式要尖角（或改了截断长度）时定下实际画法；NULL 表示照不出
recipe_corners <- function(class, params, d, env) {
  limit <- params$linemitre
  limit <- if (is.numeric(limit) && length(limit) == 1 && !is.na(limit)) limit else 10
  filled <- class %in% c("GeomRibbon", "GeomArea", "GeomDensity", "GeomPolygon")
  join <- params$linejoin
  if (!(identical(join, "mitre") || (limit != 10 && is.null(join) && filled))) {
    params$linemitre <- NULL
    return(params)
  }
  # 单段直线没有拐角；带箭头的箭尖另有拐角
  if (class %in% c("GeomSegment", "GeomSpoke", "GeomRug")) {
    if (!is.null(params$arrow)) return(NULL)
    ratios <- numeric()
  } else if (env$polar || !(filled || class %in% c("GeomLine", "GeomPath", "GeomStep", "GeomFunction"))) {
    return(NULL)
  } else if (class == "GeomStep") {
    ratios <- sqrt(2)
  } else {
    size <- env$size()
    shown <- function(x, y) {
      if (env$swap) {
        swapped <- x
        x <- y
        y <- swapped
      }
      list(x = (as.numeric(x) - env$ranges$x[1]) / diff(env$ranges$x) * size[1], y = (as.numeric(y) - env$ranges$y[1]) / diff(env$ranges$y) * size[2])
    }
    flipped <- isTRUE(d$flipped_aes[1])
    ratios <- unlist(lapply(split(seq_len(nrow(d)), list(d$group, recipe_col(d, "subgroup", 1)), drop = TRUE), function(ids) {
      if (class == "GeomPolygon") {
        at <- shown(d$x[ids], d$y[ids])
        return(recipe_ratios(at$x, at$y, closed = TRUE))
      }
      if (class %in% c("GeomRibbon", "GeomArea", "GeomDensity")) {
        along <- as.numeric(if (flipped) d$y[ids] else d$x[ids])
        ids <- ids[order(along)]
        edges <- if (flipped) c("xmin", "xmax") else c("ymin", "ymax")
        if (identical(params$outline.type, "full")) {
          both <- c(ids, rev(ids))
          value <- c(d[[edges[2]]][ids], d[[edges[1]]][rev(ids)])
          at <- if (flipped) shown(value, d$y[both]) else shown(d$x[both], value)
          return(recipe_ratios(at$x, at$y, closed = TRUE))
        }
        return(unlist(lapply(edges, function(edge) {
          at <- if (flipped) shown(d[[edge]][ids], d$y[ids]) else shown(d$x[ids], d[[edge]][ids])
          recipe_ratios(at$x, at$y)
        })))
      }
      if (class != "GeomPath") ids <- ids[order(as.numeric(if (flipped) d$y[ids] else d$x[ids]))]
      at <- shown(d$x[ids], d$y[ids])
      recipe_ratios(at$x, at$y)
    }))
  }
  ratios <- ratios[ratios > 1.001]
  params$linejoin <- if (all(ratios <= min(limit, 4))) "mitre" else if (all(ratios > limit)) "bevel" else return(NULL)
  params$linemitre <- NULL
  params
}

# grid 的箭头 → 配方字段（长度 pt、半角、哪一端、是否实心）；逐条不同时给 NULL。
# 实心箭头另给了填充色才写 fill，否则跟着线的颜色走
recipe_arrow <- function(params, d) {
  a <- params$arrow
  if (any(lengths(lapply(list(as.character(a$length), a$angle, a$ends, a$type), unique)) > 1)) return(NULL)
  arrow <- list(
    length = grid::convertUnit(a$length, "bigpts", valueOnly = TRUE)[1], angle = a$angle[1],
    ends = c("first", "last", "both")[a$ends[1]], closed = a$type[1] == 2
  )
  if (arrow$closed && !is.null(params$arrow.fill)) {
    fill <- unique(recipe_colour(rep(params$arrow.fill, length.out = nrow(d)), recipe_col(d, "alpha")))
    if (length(fill) > 1) return(NULL)
    arrow$fill <- fill
  }
  arrow
}

recipe_layer <- function(geom, params, d, env, emit) {
  class <- class(geom)[1]
  flipped <- isTRUE(d$flipped_aes[1])
  horizontal <- xor(flipped, env$swap)
  orient <- if (horizontal) "h" else "v"
  if (is.list(d$fill)) return(refuse(class, "渐变或图案填充"))
  # 不支持的几何交给下面按几何名拒绝
  if (class %in% c("GeomBlank", names(RECIPE_PARAMS), RECIPE_ANGLED, "GeomPoint", "GeomRect", "GeomTile", "GeomBin2d", "GeomHex", "GeomErrorbar", "GeomErrorbarh", "GeomLinerange", "GeomHline", "GeomVline", "GeomAbline")) recipe_gate(class, params)
  switch(class,
    GeomBlank = NULL,
    GeomPoint = {
      s <- recipe_screen(d, env)
      recipe_points(s$x, s$y, d$shape, d$size, recipe_col(d, "stroke", 0.5), d$colour, recipe_col(d, "fill"), recipe_col(d, "alpha"), emit, recipe_rows(d), env)
    },
    GeomLine = ,
    GeomPath = ,
    GeomStep = ,
    GeomFunction = ,
    GeomQuantile = ,
    GeomDensity2d = ,
    GeomContour = {
      if (!is.null(params$arrow) && !class %in% c("GeomLine", "GeomPath", "GeomStep", "GeomFunction")) return(refuse(class, "带箭头的曲线"))
      arrow <- if (!is.null(params$arrow)) recipe_arrow(params, d) %||% return(refuse(class, "逐条不同的箭头"))
      # 箭头长度按绝对单位给；相对单位随绘图时的视口变
      if (!is.null(arrow) && !grid::unitType(params$arrow$length)[1] %in% c("cm", "mm", "inches", "points", "bigpts")) return(refuse(class, "相对长度的箭头"))
      step <- if (class == "GeomStep") switch(params$direction %||% "hv", hv = "post", vh = "pre", mid = "mid") else NA
      across <- class == "GeomStep" && identical(params$orientation, "y")
      # orientation = "y" 只改排序的自变量；阶梯的横竖次序照旧（实测）
      if (across && env$swap) return(refuse(class, "翻转坐标上的 orientation = \"y\""))
      if (across) flipped <- TRUE
      if (env$swap && !is.na(step)) step <- switch(step, post = "pre", pre = "post", mid = return(refuse(class, "翻转坐标上的居中阶梯")))
      # 阶梯与折线按自变量排好序再画；路径保持数据原序
      if (class %in% c("GeomStep", "GeomLine", "GeomFunction")) d <- d[order(d$group, as.numeric(if (flipped) d$y else d$x)), , drop = FALSE]
      # 阶梯线组内变色：按来源自己的办法展开台阶，再逐段画
      expand <- function(ids) {
        rows <- d[ids, , drop = FALSE]
        rows$.at <- ids
        turned <- isTRUE(params$flipped_aes) || identical(params$orientation, "y")
        direction <- params$direction %||% "hv"
        if (turned) direction <- switch(direction, hv = "vh", vh = "hv", direction)
        stairs <- ggplot2::flip_data(ggplot2:::stairstep(ggplot2::flip_data(rows, turned), direction), turned)
        recipe_screen(stairs, env)
      }
      emit <- recipe_remap(emit, d$.row)
      recipe_path(recipe_screen(d, env), recipe_colour(d$colour, recipe_col(d, "alpha")), step, emit, expand, arrow)
    },
    GeomSmooth = {
      s <- recipe_screen(d, env)
      groups <- recipe_split(d$group)
      wanted <- isTRUE(params$se %||% params$.stat$se %||% TRUE)
      low <- d[[if (flipped) "xmin" else "ymin"]]
      banded <- wanted && !is.null(low) && !all(is.na(low))
      # 算不出置信带时来源的图例键仍带底色
      if (wanted && !banded && any(!is.na(d$.key))) return(refuse(class, "算不出的置信带"))
      col <- recipe_colour(d$colour)
      # 来源一组画完带和线才画下一组；各组系列不同时照这个次序出（同系列的多组仍合成一条线）
      # 同系列的多组在置信带互相压住时也得逐组画，否则合出来的线盖在后一组的带上
      paired <- banded && length(groups) > 1 && (!anyDuplicated(d$.key[vapply(groups, `[`, 1L, 1L)]) || recipe_piled(
        list(low = vapply(groups, function(ids) min(s$x[ids]), 0), high = vapply(groups, function(ids) max(s$x[ids]), 0)),
        list(low = vapply(groups, function(ids) min(s$ymin[ids]), 0), high = vapply(groups, function(ids) max(s$ymax[ids]), 0))
      ))
      for (ids in groups) {
        if (banded) recipe_band(s[ids, ], recipe_colour(d$fill[ids[1]], d$alpha[ids[1]]), NA, NA, orient, emit, ids)
        if (paired) recipe_path(s[ids, ], col[ids], NA, recipe_remap(emit, ids))
      }
      if (!paired) recipe_path(s, col, NA, emit)
    },
    GeomRibbon = ,
    GeomArea = ,
    GeomDensity = {
      # 对齐时补的零点：上边线与面积不含它（看不见），下边线照画，两端的竖边就靠它
      whole <- d
      if (!is.null(d$align_padding)) d <- d[!(d$align_padding %in% TRUE), , drop = FALSE]
      padded <- nrow(d) < nrow(whole)
      plain <- recipe_remap(emit, whole$.row)
      emit <- recipe_remap(emit, d$.row)
      s <- recipe_screen(d, env)
      full_screen <- recipe_screen(whole, env)
      outline <- params$outline.type %||% "both"
      # 整圈描边：来源画成一个闭合多边形（上沿不含补的零点，下沿反向接回）
      ring <- outline == "full" && any(!is.na(d$colour))
      if (ring && (anyNA(s$x) || anyNA(s$y) || anyNA(full_screen$x) || anyNA(full_screen$y))) return(refuse(class, "有缺口的整圈描边带"))
      for (ids in recipe_split(d$group)) {
        line <- recipe_line(hex(d$colour[ids[1]]), d$linewidth[ids[1]], d$linetype[ids[1]])
        if (ring) {
          full <- which(whole$group == d$group[ids[1]])
          top <- s[ids, ]
          bottom <- full_screen[rev(full), ]
          points <- if (orient == "h") cbind(c(top$xmax, bottom$xmin), c(top$y, bottom$y)) else cbind(c(top$x, bottom$x), c(top$ymax, bottom$ymin))
          emit("polygons", rings = list(unname(points)), face = recipe_colour(d$fill[ids[1]], d$alpha[ids[1]]), line = line, rows = ids)
          next
        }
        under <- outline %in% c("both", "lower")
        high <- if (outline %in% c("both", "upper")) line else NA
        recipe_band(s[ids, ], recipe_colour(d$fill[ids[1]], d$alpha[ids[1]]), if (under && !padded) line else NA, high, orient, emit, ids)
        if (under && padded && !identical(line, NA)) {
          full <- which(whole$group == d$group[ids[1]])
          part <- full_screen[full, ]
          plain("line", x = I(if (orient == "h") part$xmin else part$x), y = I(if (orient == "h") part$y else part$ymin), step = NA, line = line, marker = NA, rows = full)
        }
      }
    },
    GeomBar = ,
    GeomCol = ,
    GeomRect = recipe_bars(recipe_screen(d, env), d, orient, emit, env),
    GeomTile = ,
    GeomBin2d = ,
    GeomRaster = recipe_tiles(recipe_screen(d, env), d, params, env, emit),
    GeomHex = {
      if (recipe_varies(d$width) || recipe_varies(d$height)) return(refuse(class, "大小不一的蜂窝格"))
      dx <- if (!is.null(d$width)) d$width[1] / 2 else ggplot2::resolution(as.numeric(d$x), FALSE)
      dy <- if (!is.null(d$height)) d$height[1] / sqrt(3) / 2 else ggplot2::resolution(as.numeric(d$y), FALSE) / sqrt(3) / 2 * 1.15
      ox <- c(dx, dx, 0, -dx, -dx, 0)
      oy <- c(dy, -dy, -2 * dy, -dy, dy, 2 * dy)
      face <- recipe_colour(d$fill, d$alpha)
      for (ids in recipe_split(face, d$colour)) {
        rings <- lapply(ids, function(j) {
          hx <- as.numeric(d$x[j]) + ox
          hy <- as.numeric(d$y[j]) + oy
          if (env$swap) unname(cbind(env$value(hy, "x"), env$value(hx, "y"))) else unname(cbind(env$value(hx, "x"), env$value(hy, "y")))
        })
        emit("polygons", rings = rings, face = face[ids[1]], line = recipe_line(hex(d$colour[ids[1]]), d$linewidth[ids[1]], d$linetype[ids[1]]), rows = ids)
      }
    },
    GeomPolygon = ,
    GeomContourFilled = ,
    GeomDensity2dFilled = {
      s <- recipe_screen(d, env)
      face <- recipe_colour(d$fill, recipe_col(d, "alpha"))
      sub <- recipe_col(d, "subgroup", 1)
      holed <- any(vapply(recipe_split(d$group), function(ids) length(unique(sub[ids])) > 1, TRUE))
      rule <- params$rule %||% "evenodd"
      if (holed && !rule %in% c("evenodd", "winding")) return(refuse(class, "参数 rule"))
      for (ids in recipe_split(d$group)) {
        rings <- lapply(recipe_split(sub[ids]), function(k) unname(cbind(s$x[ids[k]], s$y[ids[k]])))
        # 非零环绕：内圈是不是洞看它的走向，画法照来源的走向
        mark <- list("polygons", rings = rings, face = face[ids[1]], line = recipe_line(hex(d$colour[ids[1]]), d$linewidth[ids[1]], d$linetype[ids[1]]), rows = ids)
        if (holed && rule == "winding") mark$rule <- rule
        do.call(emit, mark)
      }
    },
    GeomErrorbar = ,
    GeomErrorbarh = ,
    GeomLinerange = {
      s <- recipe_screen(d, env)
      # 只有上下限的几何：从全局映射里继承来的 y 不是它的中点
      s[[if (horizontal) "x" else "y"]] <- NULL
      recipe_errorbars(s, d, class != "GeomLinerange", orient, env, emit)
    },
    GeomPointrange = {
      s <- recipe_screen(d, env)
      recipe_errorbars(s, d, FALSE, orient, env, emit)
      if (!is.null(s$x) && !is.null(s$y)) {
        recipe_points(s$x, s$y, d$shape, d$size * recipe_num(params$fatten, 4), recipe_col(d, "stroke", 1), d$colour, recipe_col(d, "fill"), recipe_col(d, "alpha"), emit, recipe_rows(d), env)
      }
    },
    GeomCrossbar = {
      if (!is.null(d$ynotchlower) && any(!is.na(d$ynotchlower))) return(refuse(class, "缺口"))
      s <- recipe_screen(d, env)
      box <- d
      for (name in names(params$box_gp)) if (!is.null(params$box_gp[[name]])) box[[name]] <- params$box_gp[[name]]
      recipe_bars(s, box, orient, emit, env, ring = TRUE)
      middle <- params$middle_gp
      mid <- if (horizontal) list(x0 = s$x, y0 = s$ymin, x1 = s$x, y1 = s$ymax) else list(x0 = s$xmin, y0 = s$y, x1 = s$xmax, y1 = s$y)
      own <- function(name, default) rep(middle[[name]] %||% default, length.out = nrow(d))
      recipe_segments(mid$x0, mid$y0, mid$x1, mid$y1, hex(own("colour", d$colour)), own("linewidth", d$linewidth * recipe_num(params$fatten, 2.5)), own("linetype", d$linetype), NA, emit)
    },
    GeomBoxplot = recipe_boxes(recipe_screen(d, env), d, params, env, orient, emit),
    GeomViolin = recipe_violins(d, env, params, orient, emit),
    GeomText = recipe_text(recipe_screen(d, env), d, params, env, emit),
    GeomLabel = recipe_text(recipe_screen(d, env), d, params, env, emit, box = TRUE),
    GeomSegment = ,
    GeomSpoke = {
      s <- recipe_screen(d, env)
      arrow <- NA
      if (!is.null(params$arrow)) {
        arrow <- recipe_arrow(params, d)
        if (is.null(arrow)) return(refuse(class, "逐条不同的箭头"))
      }
      recipe_segments(s$x, s$y, s$xend, s$yend, recipe_colour(d$colour, recipe_col(d, "alpha")), d$linewidth, d$linetype, arrow, emit)
    },
    GeomCurve = recipe_curves(geom, params, d, env, emit),
    GeomHline = ,
    GeomVline = {
      d <- recipe_unique(d, c("x", "y", "xend", "yend"))
      s <- recipe_screen(d, env)
      col <- recipe_colour(d$colour, recipe_col(d, "alpha"))
      upright <- xor(class == "GeomVline", env$swap)
      at <- if (upright) s$xintercept else s$yintercept
      for (ids in recipe_split(col, d$linewidth, d$linetype)) {
        ids <- ids[!is.na(at[ids])]
        line <- recipe_line(col[ids[1]], d$linewidth[ids[1]], d$linetype[ids[1]])
        if (length(ids) && !identical(line, NA)) emit("rules", orient = if (upright) "v" else "h", at = I(at[ids]), line = line, rows = ids)
      }
    },
    GeomLogticks = recipe_logticks(d, params, env, emit),
    GeomAbline = {
      if (env$polar) return(refuse(class, "极坐标上的斜线"))
      d <- recipe_unique(d, c("x", "y", "xend", "yend"))
      col <- recipe_colour(d$colour, recipe_col(d, "alpha"))
      # 画法的斜线止于面板边，来源画出界外再裁：很粗时面板边上看得出缺角
      # 很粗时线端看得出来：照来源的办法定两个端点（直角坐标且裁剪时范围向两边各扩一倍，端点在面板外）
      if (any(d$linewidth > 2.5, na.rm = TRUE)) {
        # 端点在图外的虚线，渲染器裁掉图外部分后相位会变
        if (any(!as.character(d$linetype) %in% c("1", "solid", "0", "blank"))) return(refuse(class, "很粗的虚线斜线"))
        coord <- env$plot$coordinates
        wide <- function(r) if (identical(coord$clip, "on") && coord$is_linear()) r + c(-1, 1) * diff(r) else r
        xr <- wide(env$ranges[[if (env$swap) "y" else "x"]])
        yr <- wide(env$ranges[[if (env$swap) "x" else "y"]])
        cross <- sweep(outer(yr, d$intercept, FUN = "-"), 2, d$slope, FUN = "/")
        from <- pmax(xr[1], pmin(cross[1, ], cross[2, ]))
        to <- pmin(xr[2], pmax(cross[1, ], cross[2, ]))
        # 面板左右边上各留一个顶点；四点共线，虚线不断相
        edges <- env$ranges[[if (env$swap) "y" else "x"]]
        for (k in seq_len(nrow(d))) {
          x <- sort(c(from[k], edges[edges > from[k] & edges < to[k]], to[k]))
          at <- recipe_screen(data.frame(x = x, y = d$intercept[k] + d$slope[k] * x), env)
          line <- recipe_line(col[k], d$linewidth[k], d$linetype[k])
          if (!identical(line, NA)) emit("line", x = I(at$x), y = I(at$y), step = NA, line = line, marker = NA, rows = k)
        }
        return(invisible())
      }
      slope <- if (env$swap) 1 / d$slope else d$slope
      intercept <- if (env$swap) -d$intercept / d$slope else d$intercept
      if (any(!is.finite(slope) | !is.finite(intercept))) return(refuse(class, "翻转坐标上的水平斜线"))
      phase <- recipe_abline_phase(slope, intercept, env)
      if (any(env$log | env$curved)) {
        # 对数轴等非线性轴上直的是变换后的坐标：给线上两点的原始数值，画法在轴的刻度空间里连直线
        x <- env$ranges$x
        through <- cbind(
          env$value(x[1], "x"), env$value(intercept + slope * x[1], "y"),
          env$value(x[2], "x"), env$value(intercept + slope * x[2], "y")
        )
        if (!all(is.finite(through)) || any(through[, c(2, 4)][rep(env$log[["y"]], length(slope) * 2)] <= 0)) {
          return(refuse(class, "斜率过大的对数斜线"))
        }
        at <- function(ids) list(through = I(through[ids, , drop = FALSE]))
      } else {
        at0 <- env$value(intercept + slope * env$forward$x(0), "y")
        slope <- env$value(intercept + slope * env$forward$x(1), "y") - at0
        at <- function(ids) list(slope = I(slope[ids]), intercept = I(at0[ids]))
      }
      for (ids in recipe_split(col, d$linewidth, d$linetype, signif(phase, 4))) {
        line <- recipe_line(col[ids[1]], d$linewidth[ids[1]], d$linetype[ids[1]])
        if (!identical(line, NA) && !is.null(line$dash)) {
          line$offset <- if (env$reversed[["x"]]) line$dash[[1]] - phase[ids[1]] else phase[ids[1]]
        }
        if (!identical(line, NA)) do.call(emit, c(list("rules", orient = "slope"), at(ids), list(line = line, rows = ids)))
      }
    },
    GeomRug = recipe_rug(d, params, env, emit),
    GeomDotplot = recipe_dots(d, params, env, emit),
    refuse(class)
  )
  invisible()
}

recipe_remap <- function(emit, index) {
  force(emit)
  force(index)
  function(kind, ..., rows = integer()) emit(kind, ..., rows = index[rows])
}

# 曲线：同一样式的各组拼成一条（null 断开）；组内变色 / 变宽的改成逐段线段
# ggplot 把斜线画到面板外一个面板宽处再裁掉，虚线从那里起算；返回起点到进入面板处的长度（pt）
recipe_abline_phase <- function(slope, intercept, env) {
  rx <- env$ranges$x
  ry <- env$ranges$y
  size <- env$size()
  vapply(seq_along(slope), function(k) {
    low <- function(ylim) if (slope[k] == 0) -Inf else min((ylim - intercept[k]) / slope[k])
    start <- max(rx[1] - diff(rx), low(ry + c(-1, 1) * diff(ry)))
    entry <- max(rx[1], low(ry))
    # 倒序的 x 轴上画法从屏幕右端起笔，量到离开面板处
    if (env$reversed[["x"]]) entry <- min(rx[2], if (slope[k] == 0) Inf else max((ry - intercept[k]) / slope[k]))
    max(0, entry - start) * sqrt((size[1] / diff(rx))^2 + (slope[k] * size[2] / diff(ry))^2)
  }, 0)
}

# 对数刻度线：位置照 ggplot2 的算法取，长度是离面板边的 pt（向外为负）
recipe_logticks <- function(d, params, env, emit) {
  if (env$polar) return(refuse("GeomLogticks", "极坐标"))
  if (any(env$curved)) return(refuse("GeomLogticks", "非对数的变换轴"))
  base <- params$base %||% 10
  points <- function(u) grid::convertUnit(u, "bigpts", valueOnly = TRUE)
  length_of <- list(short = points(params$short %||% grid::unit(0.1, "cm")), mid = points(params$mid %||% grid::unit(0.2, "cm")),
    long = points(params$long %||% grid::unit(0.3, "cm")))
  col <- recipe_colour(d$colour[1], recipe_col(d, "alpha")[1])
  line <- recipe_line(col, recipe_col(d, "linewidth", 0.5)[1], recipe_col(d, "linetype", 1)[1])
  if (identical(line, NA)) return(invisible())
  sides <- params$sides %||% "bl"
  for (edge in c("b", "t", "l", "r")) {
    if (!grepl(edge, sides, fixed = TRUE)) next
    axis <- if (edge %in% c("b", "t")) "x" else "y"
    range <- env$ranges[[axis]]
    if (!all(is.finite(range))) next
    ticks <- ggplot2:::calc_logticks(base = base, minpow = floor(range[1]), maxpow = ceiling(range[2]), start = 0,
      shortend = length_of$short, midend = length_of$mid, longend = length_of$long)
    at <- if (isFALSE(params$scaled)) ticks$value else log(ticks$value, base)
    inside <- at >= range[1] - 1e-9 & at <= range[2] + 1e-9
    if (!any(inside)) next
    deep <- ticks$end[inside] * if (isTRUE(params$outside)) -1 else 1
    emit("segments", edge = edge, at = I(env$value(at[inside], axis)), length = I(deep), arrow = NA, line = line)
  }
}

recipe_path <- function(s, col, step, emit, expand = NULL, arrow = NULL) {
  lw <- recipe_col(s, "linewidth", 0.5)
  lt <- as.character(recipe_col(s, "linetype", 1))
  uneven <- function(ids) length(unique(col[ids])) > 1 || length(unique(lw[ids])) > 1
  groups <- recipe_split(s$group)
  for (ids in Filter(uneven, groups)) {
    if (!is.null(arrow)) return(refuse("GeomPath", "组内变色又带箭头的曲线"))
    if (any(!lt[ids] %in% c("1", "solid"))) return(refuse("GeomPath", "组内变色的虚线"))
    # 居中阶梯的数据点落在水平段中间，逐段画之后没有这个顶点
    if (identical(step, "mid")) return(refuse("GeomStep", "居中阶梯的组内变色"))
    at <- if (is.na(step)) list(x = s$x[ids], y = s$y[ids], .at = ids) else expand(ids)
    k <- seq_len(length(at$x) - 1)
    a <- at$.at[k]
    recipe_segments(at$x[k], at$y[k], at$x[k + 1], at$y[k + 1], col[a], lw[a], lt[a], NA, recipe_remap(emit, a))
  }
  plain <- Filter(Negate(uneven), groups)
  if (!length(plain)) return(invisible())
  first <- vapply(plain, `[`, 1L, 1L)
  series <- recipe_split(col[first], lw[first], lt[first], as.character(s$.key)[first])
  # 来源按组号一组组画；一个系列里有好几组、又和别的系列穿插时，要跨系列按组号叠
  rank <- suppressWarnings(as.numeric(s$group[first]))
  mixed <- length(series) > 1 && !anyNA(rank) && is.unsorted(rank[unlist(series)])
  for (same in series) {
    x <- y <- order <- numeric()
    for (ids in plain[same]) {
      if (length(x)) {
        x <- c(x, NA)
        y <- c(y, NA)
        order <- c(order, NA)
      }
      order <- c(order, rep(suppressWarnings(as.numeric(s$group[ids[1]])), length(ids)))
      x <- c(x, s$x[ids])
      y <- c(y, s$y[ids])
    }
    j <- first[same[1]]
    line <- recipe_line(col[j], lw[j], lt[j])
    # 半透明的多条线来源是一条条叠画的，重叠处更深
    translucent <- length(same) > 1 && grepl("^#.{6}(?!FF)..$", col[j], perl = TRUE)
    mark <- list("line", x = I(x), y = I(y), step = step, line = line, marker = NA, rows = j)
    if (translucent || mixed) mark$separate <- TRUE
    if (mixed) mark$order <- I(order)
    # 逐段代画的线（系列穿插、半透明叠画）挂不上箭头
    if (!is.null(arrow) && (mixed || translucent)) return(refuse("GeomPath", "穿插叠画又带箭头的曲线"))
    mark$arrow <- arrow
    if (!identical(line, NA)) do.call(emit, mark)
  }
}

recipe_band <- function(s, face, low, high, orient, emit, rows) {
  along <- if (orient == "h") s$y else s$x
  lo <- if (orient == "h") s$xmin else s$ymin
  hi <- if (orient == "h") s$xmax else s$ymax
  edge <- if (identical(low, NA) && identical(high, NA)) NA else list(low = low, high = high)
  emit("band", orient = orient, x = I(along), low = I(lo), high = I(hi), face = face, edge = edge, rows = rows)
}

recipe_bars <- function(s, d, orient, emit, env, ring = FALSE) {
  face <- recipe_colour(d$fill, recipe_col(d, "alpha"), nrow(d))
  edge <- recipe_colour(d$colour, n = nrow(d))
  linewidth <- recipe_col(d, "linewidth", 0.5)
  lw <- linewidth * LINE
  lt <- as.character(recipe_col(d, "linetype", 1))
  edge[lt %in% c("0", "blank")] <- NA
  dashed <- !lt %in% c("1", "solid", "0", "blank") & !is.na(edge)
  keep <- !is.na(s$xmin) & !is.na(s$xmax) & !is.na(s$ymin) & !is.na(s$ymax)
  # 虚线段长随线型与线宽走：这两样不同的分开成系列
  series <- recipe_split(as.character(d$.key), ifelse(dashed, lt, ""), ifelse(dashed, linewidth, 0))
  stacked <- length(series) > 1 && recipe_overlapping(s, keep, series)
  for (ids in series) {
    ids <- ids[keep[ids]]
    if (!length(ids)) next
    h <- orient == "h"
    a <- if (h) s$ymin else s$xmin
    b <- if (h) s$ymax else s$xmax
    mark <- list("bars",
      orient = orient, pos = I(((a + b) / 2)[ids]), width = I((b - a)[ids]),
      base = I((if (h) s$xmin else s$ymin)[ids]), top = I((if (h) s$xmax else s$ymax)[ids]),
      face = recipe_st(face[ids]), edge = recipe_st(edge[ids]), edge_width = recipe_st(ifelse(is.na(edge), 0, lw)[ids]), rows = ids
    )
    if (dashed[ids[1]]) {
      mark$edge_dash <- recipe_dash(lt[ids[1]], linewidth[ids[1]] * PT)
      # 箱形的框是按数据顺序描的多边形，不是矩形图元：虚线的起点与走向不同
      if (ring) mark$edge_ring <- TRUE
    }
    if (stacked) mark$order <- I(ids)
    alpha <- recipe_col(d, "alpha")[ids]
    mapped <- if (length(unique(alpha)) == 1) recipe_mapped(env, "fill", d$fill[ids])
    do.call(emit, c(mark, mapped))
  }
}

# 有没有两个系列的矩形压在一起（只贴边不算）
recipe_overlapping <- function(s, keep, series) {
  owner <- integer(length(keep))
  for (k in seq_along(series)) owner[series[[k]]] <- k
  at <- which(keep)
  if (length(at) < 2) return(FALSE)
  x0 <- pmin(s$xmin, s$xmax)[at]
  x1 <- pmax(s$xmin, s$xmax)[at]
  y0 <- pmin(s$ymin, s$ymax)[at]
  y1 <- pmax(s$ymin, s$ymax)[at]
  ex <- diff(range(x0, x1)) * 1e-9
  ey <- diff(range(y0, y1)) * 1e-9
  by <- order(x0)
  x0 <- x0[by]; x1 <- x1[by]; y0 <- y0[by]; y1 <- y1[by]
  owner <- owner[at][by]
  # 按左边界排好：和第 i 个横向相交的只在紧跟其后的一段里
  last <- findInterval(x1 - ex, x0, left.open = TRUE)
  for (i in seq_along(x0)) {
    if (last[i] <= i) next
    j <- (i + 1):last[i]
    if (any(owner[j] != owner[i] & y0[j] < y1[i] - ey & y1[j] > y0[i] + ey)) return(TRUE)
  }
  FALSE
}

recipe_tiles <- function(s, d, params, env, emit) {
  if (env$polar) return(refuse("GeomTile", "极坐标上的色块"))
  keep <- which(!is.na(s$xmin) & !is.na(s$xmax) & !is.na(s$ymin) & !is.na(s$ymax))
  if (!length(keep)) return(invisible())
  snap <- function(v) signif(v, 10)
  edges <- function(a, b) {
    all <- sort(unique(snap(c(a, b))))
    all[c(TRUE, diff(all) > diff(range(all)) * 1e-7)]
  }
  xe <- edges(s$xmin[keep], s$xmax[keep])
  ye <- edges(s$ymin[keep], s$ymax[keep])
  at <- function(v, e) vapply(v, function(q) which.min(abs(e - q)), 1L)
  i <- at(s$xmin[keep], xe)
  j <- at(s$ymin[keep], ye)
  whole <- all(at(s$xmax[keep], xe) == i + 1) && all(at(s$ymax[keep], ye) == j + 1) && !any(duplicated(cbind(i, j)))
  # 拼不成一张格网（大小不一、重叠）就按一组矩形画
  # 有描边又有不填色的格子：网格里分不出「没有这一格」与「空心格」，一样按矩形画
  hollow <- anyNA(d$fill[keep]) && any(!is.na(d$colour[keep]))
  # 网格和来源一样逐格先填后描，粗细都能照画；斜角连接补不出起点那个角，虚线的起点与走向两边不同
  framed <- !is.na(d$colour[keep])
  dashed <- !as.character(d$linetype[keep][framed]) %in% c("1", "solid")
  styled <- any(framed) && (identical(params$linejoin, "bevel") || any(dashed))
  # 半透明的边框叠出的深浅看谁后画：网格逐行从下往上画，数据行序不同就得按矩形画
  sheer <- any(framed) && any(grepl("^#.{6}(?!FF)..$", recipe_colour(d$colour[keep][framed]), perl = TRUE))
  # 网格只有一种边框：逐格不同的按矩形画
  varied <- any(framed) && (length(unique(recipe_colour(d$colour, n = nrow(d))[keep])) > 1 || length(unique(d$linewidth)) > 1)
  if (!whole || hollow || styled || varied || (sheer && is.unsorted((j - 1) * length(xe) + i))) return(recipe_bars(s, d, "v", emit, env))
  cell <- function(v, empty) {
    m <- matrix(empty, length(ye) - 1, length(xe) - 1)
    m[cbind(j, i)] <- v
    m
  }
  face <- recipe_colour(d$fill, recipe_col(d, "alpha"), nrow(d))[keep]
  colour <- recipe_colour(d$colour, n = nrow(d))[keep]
  border <- NA
  if (any(!is.na(colour))) {
    border <- recipe_line(colour[1], d$linewidth[1], d$linetype[1])
  }
  mark <- list("grid", x_edges = I(xe), y_edges = I(ye), edge = border, interpolate = isTRUE(params$interpolate), rows = keep)
  mapped <- if (all(is.na(d$alpha))) recipe_mapped(env, "fill", d$fill[keep])
  if (is.null(mapped)) {
    mark$cells <- cell(face, NA_character_)
  } else {
    mapped$values <- cell(mapped$values, NA_real_)
    mark <- c(mark, mapped)
  }
  do.call(emit, mark)
}

# 连续色阶上的颜色能反推回数值时给 values + cmap + limits + scale，改色图、色条才接得上
recipe_mapped <- function(env, aesthetic, colour) {
  if (!aesthetic %in% env$mapped) return(NULL)
  scale <- env$plot$scales$get_scales(aesthetic)
  if (is.null(scale) || scale$is_discrete() || inherits(scale, "ScaleBinned") || anyNA(colour)) return(NULL)
  trans <- tryCatch(scale$get_transformation()$name, error = function(e) "")
  if (!identical(trans, "identity")) return(NULL)
  limits <- as.numeric(scale$get_limits())
  if (length(limits) != 2 || !all(is.finite(limits)) || diff(limits) <= 0) return(NULL)
  samples <- seq(limits[1], limits[2], length.out = 1021)
  palette <- scale$map(samples)
  rgb <- grDevices::col2rgb(palette)
  used <- unique(colour)
  target <- grDevices::col2rgb(used)
  nearest <- integer(length(used))
  for (k in seq_along(used)) {
    off <- colSums((rgb - target[, k])^2)
    nearest[k] <- which.min(off)
    # 对不上，或色表上隔得很远的两处同色（循环色表）：反推不唯一
    if (max(abs(rgb[, nearest[k]] - target[, k])) > 2 || diff(range(which(off <= off[nearest[k]] + 1))) > 100) return(NULL)
  }
  stops <- seq(1, 1021, by = 4)
  list(
    values = I(samples[nearest][match(colour, used)]), limits = I(limits), scale = aesthetic,
    cmap = lapply(stops, function(k) list((k - 1) / 1020, hex(palette[k])))
  )
}

recipe_errorbars <- function(s, d, caps, orient, env, emit) {
  h <- orient == "h"
  pos <- if (h) s$y else s$x
  center <- if (h) s$x else s$y
  low <- if (h) s$xmin else s$ymin
  high <- if (h) s$xmax else s$ymax
  col <- recipe_colour(d$colour, recipe_col(d, "alpha"), nrow(d))
  lw <- recipe_col(d, "linewidth", 0.5)
  lt <- as.character(recipe_col(d, "linetype", 1))
  cap <- rep(0, nrow(d))
  if (caps) {
    a <- if (h) s$ymin else s$xmin
    b <- if (h) s$ymax else s$xmax
    axis <- if (h) "y" else "x"
    if (env$polar) return(refuse("GeomErrorbar", "极坐标上的端帽"))
    if (!is.null(a)) {
      # 端帽宽按屏幕上量（对数轴在变换后的尺度里量）
      at <- function(v) env$forward[[axis]](v)
      cap <- abs(at(b) - at(a)) / abs(diff(env$ranges[[axis]])) * env$size()[if (h) 2 else 1] / 2
    }
  }
  keep <- !is.na(pos) & !is.na(low) & !is.na(high)
  series <- recipe_split(col, lw, lt, signif(cap, 6), as.character(d$.key))
  # 来源按数据行一根根画，几个系列穿插着叠
  stacked <- length(series) > 1 && is.unsorted(unlist(series))
  for (ids in series) {
    ids <- ids[keep[ids]]
    if (!length(ids)) next
    j <- ids[1]
    line <- recipe_line(col[j], lw[j], lt[j])
    if (identical(line, NA)) next
    mark <- list("errorbars",
      orient = orient, pos = I(pos[ids]), center = if (is.null(center)) NA else I(center[ids]),
      low = I(low[ids]), high = I(high[ids]), cap = cap[j], line = line, marker = NA, rows = ids
    )
    # 误差棒（带端帽的几何）的竖线从上端画起
    if (caps && !is.null(line$dash)) mark$from_high <- TRUE
    if (stacked) mark$order <- I(ids)
    do.call(emit, mark)
  }
}

# 弯线：让 Geom 照原样给出 grid 的曲线对象，在面板视口里取 grid 实际算出的点，不自己拟合。
# 一行一条；点换回数据单位后按折线画
recipe_curves <- function(geom, params, d, env, emit) {
  if (env$polar) return(refuse("GeomCurve", "极坐标"))
  col <- recipe_colour(d$colour, recipe_col(d, "alpha"), nrow(d))
  given <- params[intersect(names(params), c("curvature", "angle", "ncp", "arrow", "arrow.fill", "lineend"))]
  for (k in seq_len(nrow(d))) {
    row <- d[k, , drop = FALSE]
    if (anyNA(row[c("x", "y", "xend", "yend")])) next
    ends <- c("x", "y", "xend", "yend")
    # ±Inf 由 coord$transform 贴到面板边，与来源一致
    grob <- do.call(geom$draw_panel, c(list(data = row, panel_params = env$pp, coord = env$coord), given))
    if (inherits(grob, "zeroGrob")) next
    drawn <- env$inside(function() {
      forced <- grid::grid.force(grob, draw = FALSE)
      parts <- if (inherits(forced, "gTree")) forced$children else list(forced)
      wide <- grid::convertWidth(grid::unit(1, "npc"), "inches", TRUE)
      high <- grid::convertHeight(grid::unit(1, "npc"), "inches", TRUE)
      lapply(unname(parts), function(part) {
        at <- if (inherits(part, "xspline")) {
          p <- grid::xsplinePoints(part)
          if (!is.null(p$x)) list(p) else p
        } else if (inherits(part, "segments")) {
          list(list(x = grid::unit.c(part$x0, part$x1), y = grid::unit.c(part$y0, part$y1)))
        }
        if (is.null(at) || !is.null(part$vp)) return(NULL)
        list(arrow = part$arrow, lines = lapply(at, function(p) {
          list(x = grid::convertX(p$x, "inches", TRUE) / wide, y = grid::convertY(p$y, "inches", TRUE) / high)
        }))
      })
    })
    if (any(vapply(drawn, is.null, TRUE))) return(refuse("GeomCurve", "取不到画出来的点"))
    line <- recipe_line(col[k], d$linewidth[k], d$linetype[k])
    if (identical(line, NA)) next
    for (part in drawn) {
      arrow <- NULL
      if (!is.null(part$arrow)) {
        arrow <- recipe_arrow(list(arrow = part$arrow, arrow.fill = params$arrow.fill), row)
        if (is.null(arrow)) return(refuse("GeomCurve", "逐条不同的箭头"))
        if (!grid::unitType(part$arrow$length)[1] %in% c("cm", "mm", "inches", "points", "bigpts")) return(refuse("GeomCurve", "相对长度的箭头"))
      }
      for (one in part$lines) {
        x <- env$value(env$ranges$x[1] + one$x * diff(env$ranges$x), "x")
        y <- env$value(env$ranges$y[1] + one$y * diff(env$ranges$y), "y")
        mark <- list("line", x = I(x), y = I(y), step = NA, line = line, marker = NA, rows = k)
        if (!is.null(arrow)) mark$arrow <- arrow
        do.call(emit, mark)
      }
    }
  }
}

recipe_segments <- function(x0, y0, x1, y1, col, lw, lt, arrow, emit) {
  n <- length(x0)
  col <- rep(col, length.out = n)
  lw <- rep(lw, length.out = n)
  lt <- as.character(rep(lt, length.out = n))
  keep <- !is.na(x0) & !is.na(y0) & !is.na(x1) & !is.na(y1) & !is.na(col) & !is.na(lw) & lw > 0 & !lt %in% c("0", "blank")
  for (ids in recipe_split(lt)) {
    ids <- ids[keep[ids]]
    if (!length(ids)) next
    # 虚线段长随线宽走：同一批里线宽不同就分开
    for (part in if (lt[ids[1]] %in% c("1", "solid")) list(ids) else lapply(recipe_split(lw[ids]), function(k) ids[k])) {
      line <- recipe_line(col[part[1]], lw[part[1]], lt[part[1]])
      line$color <- recipe_st(col[part])
      line$width <- recipe_st(lw[part] * LINE)
      emit("segments", x0 = I(x0[part]), y0 = I(y0[part]), x1 = I(x1[part]), y1 = I(y1[part]), arrow = arrow, line = line, rows = part)
    }
  }
}

recipe_boxes <- function(s, d, params, env, orient, emit) {
  staple <- params$staplewidth %||% 0
  if (env$polar) return(refuse("GeomBoxplot", "极坐标"))
  # 配方按中心与宽给，非线性的分组轴上两端对不回原处
  if (env$curved[[if (orient == "h") "y" else "x"]]) return(refuse("GeomBoxplot", "分组轴是变换轴"))
  notched <- isTRUE(params$notch)
  if (notched && abs((params$notchwidth %||% 0.5) - 0.5) > 1e-9) return(refuse("GeomBoxplot", "非默认缺口宽"))
  h <- orient == "h"
  value <- function(v) env$value(v, if (h) "x" else "y")
  # 须线端点与箱宽两端都叫 min / max，哪一对是哪个看 flipped_aes，所以从原始列换算
  flipped <- isTRUE(d$flipped_aes[1])
  ends <- function(a, b) list(low = pmin(a, b), high = pmax(a, b))
  reach <- ends(value(if (flipped) d$xmin else d$ymin), value(if (flipped) d$xmax else d$ymax))
  width_lo <- env$value(if (flipped) d$ymin else d$xmin, if (h) "y" else "x")
  width_hi <- env$value(if (flipped) d$ymax else d$xmax, if (h) "y" else "x")
  centre <- env$value(if (flipped) d$y else d$x, if (h) "y" else "x")
  stat <- function(name) value(d[[if (flipped) paste0("x", name) else name]])
  quartile <- ends(stat("lower"), stat("upper"))
  med <- stat("middle")
  face <- recipe_colour(d$fill, d$alpha)
  col <- recipe_colour(d$colour)
  outliers <- d[[if (flipped && !is.null(d$xoutliers)) "xoutliers" else "outliers"]]
  opar <- params$outlier_gp
  dot <- paste(recipe_col(d, "alpha"), recipe_col(d, "size"), recipe_col(d, "shape"), recipe_col(d, "stroke"), recipe_col(d, "fill"))
  # 箱子压箱子（position = "identity"）时来源按组一个个画完整的箱子
  across <- list(low = pmin(width_lo, width_hi), high = pmax(width_lo, width_hi))
  along <- list(low = mapply(function(v, o) min(v, value(o)), reach$low, outliers %||% reach$low),
    high = mapply(function(v, o) max(v, value(o)), reach$high, outliers %||% reach$high))
  stacked <- recipe_piled(across, along)
  for (ids in recipe_split(col, d$linewidth, d$linetype, as.character(d$.key), dot)) {
    j <- ids[1]
    # 箱体、中线、须线、端帽各自可以单独设颜色线宽线型，没设的沿用这个箱子的
    part <- function(gp, width = d$linewidth[j]) {
      recipe_line(if (is.null(gp$colour)) col[j] else recipe_colour(gp$colour), gp$linewidth %||% width, gp$linetype %||% d$linetype[j])
    }
    line <- part(params$box_gp)
    median <- part(params$median_gp, d$linewidth[j] * recipe_num(params$fatten, 2))
    whisker <- part(params$whisker_gp)
    cap <- if (staple != 0) part(params$staple_gp)
    if (identical(line, NA) || identical(median, NA) || identical(whisker, NA) || identical(cap, NA)) return(refuse("GeomBoxplot", "无描边"))
    shape <- ggplot2:::translate_shape_string(opar$shape %||% d$shape[j] %||% 19)
    outlier <- NA
    if (!isFALSE(params$outliers) && !(length(shape) == 1 && is.na(shape))) {
      if (!is.numeric(shape) || shape < 0 || shape > 25) return(refuse("GeomBoxplot", "离群点形状"))
      stroke <- opar$stroke %||% d$stroke[j] %||% 0.5
      size <- opar$size %||% d$size[j] %||% 1.5
      alpha <- opar$alpha %||% d$alpha[j]
      ink <- recipe_colour(opar$colour %||% d$colour[j], alpha)
      # 没另给填充色的 21–25 号点用箱体的填充色（R 的画法如此）
      fill <- recipe_colour(opar$fill %||% d$fill[j], alpha)
      r <- 0.375 * (size * PT + stroke * 96 / 25.4 / 2)
      edge <- if (shape >= 15 && shape <= 18) NA else ink
      outlier <- list(
        marker = RECIPE_PCH$marker[shape + 1], size = RECIPE_PCH$d[shape + 1] * r,
        face = if (shape >= 21) fill else if (shape >= 15) ink else NA,
        edge = edge, edge_width = if (is.na(edge)) 0 else stroke * 96 / 25.4 / 2 * 0.75
      )
    }
    notch <- NA
    if (notched) notch <- lapply(ids, function(k) I(sort(value(c(d$notchlower[k], d$notchupper[k])))))
    out <- lapply(ids, function(k) I(if (is.null(outliers[[k]])) numeric() else value(outliers[[k]])))
    mark <- list("boxes",
      orient = orient, pos = I(centre[ids]), width = I(abs(width_hi - width_lo)[ids]),
      q1 = I(quartile$low[ids]), median = I(med[ids]), q3 = I(quartile$high[ids]), low = I(reach$low[ids]), high = I(reach$high[ids]),
      outliers = out, notch = notch, face = recipe_st(face[ids]), line = line, median_line = median,
      whisker_line = if (!identical(whisker, line)) whisker else NA,
      caps = if (staple != 0) list(width = I(abs(width_hi - width_lo)[ids] * staple), line = cap) else NA, outlier = outlier, rows = ids
    )
    if (stacked) mark$order <- I(d$group[ids])
    do.call(emit, mark)
  }
}

# 有没有任意两个图形压在一起（同一系列里的也算）
recipe_piled <- function(across, along) {
  s <- list(xmin = across$low, xmax = across$high, ymin = along$low, ymax = along$high)
  n <- length(across$low)
  recipe_overlapping(s, is.finite(across$low) & is.finite(along$low), as.list(seq_len(n)))
}

recipe_violins <- function(d, env, params, orient, emit) {
  if (env$polar) return(refuse("GeomViolin", "极坐标"))
  if (env$curved[[if (orient == "h") "y" else "x"]]) return(refuse("GeomViolin", "分组轴是变换轴"))
  flipped <- isTRUE(d$flipped_aes[1])
  # 翻转过的图层里 y 是分类位置、x 是数值
  at <- if (flipped) d$x else d$y
  centre <- as.numeric(if (flipped) d$y else d$x)
  low <- as.numeric(if (flipped) d$ymin else d$xmin)
  high <- as.numeric(if (flipped) d$ymax else d$xmax)
  h <- orient == "h"
  across <- function(v) env$value(v, if (h) "y" else "x")
  value <- function(v) env$value(v, if (h) "x" else "y")
  left <- across(centre - d$violinwidth * (centre - low))
  right <- across(centre + d$violinwidth * (high - centre))
  along <- value(at)
  face <- recipe_colour(d$fill, d$alpha)
  col <- recipe_colour(d$colour)
  groups <- lapply(recipe_split(d$group), function(ids) ids[order(as.numeric(at[ids]))])
  first <- vapply(groups, `[`, 1L, 1L)
  span <- function(v) list(low = vapply(groups, function(ids) min(v[ids]), 0), high = vapply(groups, function(ids) max(v[ids]), 0))
  stacked <- recipe_piled(list(low = vapply(groups, function(ids) min(left[ids], right[ids]), 0), high = vapply(groups, function(ids) max(left[ids], right[ids]), 0)), span(along))
  for (same in recipe_split(col[first], d$linewidth[first], d$linetype[first], as.character(d$.key)[first])) {
    g <- groups[same]
    j <- first[same]
    mark <- list("violins",
      orient = orient, pos = I(across(centre[j])),
      at = lapply(g, function(ids) I(along[ids])), left = lapply(g, function(ids) I(left[ids])), right = lapply(g, function(ids) I(right[ids])),
      face = recipe_st(face[j]), line = recipe_line(col[j[1]], d$linewidth[j[1]], d$linetype[j[1]]), rows = j
    )
    if (stacked) mark$order <- I(same)
    do.call(emit, mark)
  }
  quantile <- d$quantile
  gp <- params$quantile_gp
  if (!is.null(quantile) && !is.null(gp) && !all(gp$linetype %in% list(0, "blank"))) {
    q <- which(!is.na(quantile))
    # 分位线另成系列、画在所有琴体之上；琴体互相压住时来源是跟着各自的琴体走
    if (length(q) && stacked) return(refuse("GeomViolin", "重叠的小提琴带分位线"))
    if (length(q)) {
      x0 <- if (h) along[q] else left[q]
      x1 <- if (h) along[q] else right[q]
      y0 <- if (h) left[q] else along[q]
      y1 <- if (h) right[q] else along[q]
      recipe_segments(x0, y0, x1, y1, recipe_colour(gp$colour %||% d$colour[q]), gp$linewidth %||% d$linewidth[q], gp$linetype %||% d$linetype[q], NA, recipe_remap(emit, q))
    }
  }
}

# 公式标签里两边画得出差别的写法（逐项实测）。R 的运算符取自 Symbol 字体，字形、宽度、两侧间距都和
# 正文字体不同：二元加减攒出的宽度差超限；斜杠是 R 画的线；整条是普通文字（没有上下标、斜体）时，
# 运算符的字形差别就露在正文比对里。转换结果里有公式段的，间距差别在契约允许之内
recipe_formula_differs <- function(tree, math) {
  operators <- c(names(.pm_binary), names(.pm_relation))
  plain <- !grepl("$", gsub("\\$", "", math, fixed = TRUE), fixed = TRUE)
  differs <- function(e) {
    if (!is.call(e)) return(FALSE)
    f <- if (is.symbol(e[[1]])) as.character(e[[1]]) else ""
    if (f == "/" || (f %in% c("+", "-") && length(e) == 3) || (plain && f %in% operators)) return(TRUE)
    # 同一个底数上下标都有：来源的上标比 mathtext 高出一截
    if (f == "^" && is.call(e[[2]]) && identical(e[[2]][[1]], as.name("["))) return(TRUE)
    any(vapply(as.list(e), differs, TRUE))
  }
  differs(tree)
}

# 整条是普通文字、只有一个关系号、两边是数或单词（n == 12、P < 0.001）：关系号两侧的留白
# 在两边都是左右相等的，总宽匀到与来源一致后，三段的落点就一一对上，只剩字形本身差不到 0.2 pt。
# 二元加减（间距与关系号不同，匀进空格会挪位）、希腊字母与负号（操作数本身不等宽）不在此列。
# 只认装着的 Arial、字号不超过 26 pt：R 的运算符取自 Symbol 字体，与 Times、Helvetica 的同名字形
# 墨迹两端能差到 1 pt
recipe_relation_face <- function(family, size) {
  found <- systemfonts::match_fonts(family)
  family == "Arial" && size <= 26 && identical(systemfonts::font_info(path = found$path, index = found$index)$family, "Arial")
}

recipe_one_relation <- function(tree) {
  if (!is.call(tree) || length(tree) != 3 || !is.symbol(tree[[1]])) return(FALSE)
  if (!as.character(tree[[1]]) %in% c("==", "!=", "<", ">", "<=", ">=")) return(FALSE)
  all(vapply(as.list(tree)[-1], function(e) {
    if (is.numeric(e)) return(length(e) == 1 && is.finite(e) && e >= 0)
    word <- if (is.symbol(e)) as.character(e) else if (is.character(e) && length(e) == 1) e else return(FALSE)
    grepl("^[A-Za-z0-9.]+$", word) && !(is.symbol(e) && (word %in% names(.pm_greek) || word %in% .pm_reserved || word %in% names(.pm_reserved)))
  }, TRUE))
}

# 图层文字实际向 R 要的族名
recipe_text_family <- function(d, k) {
  one <- as.character(recipe_col(d, "family", ""))
  one <- one[if (length(one) == 1) 1 else k]
  if (is.na(one) || one %in% c("", "sans")) "Arial" else one
}

# 文字：锚点按 R 的字形度量换成「左 / 中 / 右 + 基线」
# check.overlap 省掉哪些由 grid 在画的那一刻决定，量字宽重算对不上。把这一层这个面板的
# 文字 grob 换成每条一个颜色，在同样大小的面板里再画一次，看哪些颜色落到了纸上。
# 返回与 d 等长的逻辑向量；对不上号返回 NULL
recipe_drawn_text <- function(env, d) {
  grobs <- tryCatch(env$layer$draw_geom(d, env$layout), error = function(e) NULL)
  # 返回的是逐面板一项（别的面板是空的）
  panel <- as.integer(d$PANEL[1])
  if (length(grobs) < panel || !inherits(grobs[[panel]], "text")) return(NULL)
  grob <- grobs[[panel]]
  sent <- which(!is.na(d$x) & !is.na(d$y) & !is.na(d$label) & !is.na(recipe_col(d, "angle", 0)))
  if (length(grob$label) != length(sent) || !isTRUE(grob$check.overlap)) return(NULL)
  if (is.character(grob$label) && !identical(grob$label, as.character(d$label[sent]))) return(NULL)
  # 黑色是 svglite 的缺省填充，不写出来，所以从 #010001 起
  marks <- sprintf("#%06X", 65536L + seq_along(sent))
  grob$gp$col <- marks
  # 设备开成面板那么大，整页就是面板
  size <- env$size() / 72
  before <- grDevices::dev.cur()
  svg <- svglite::svgstring(size[1], size[2], system_fonts = list(sans = "Arial"))
  device <- grDevices::dev.cur()
  on.exit({
    if (device %in% grDevices::dev.list()) grDevices::dev.off(device)
    grDevices::dev.set(before)
  })
  # 设备根视口的 native 是设备单位；推一层缺省视口，native 才是 0 到 1
  grid::pushViewport(grid::viewport())
  grid::grid.draw(grob)
  grDevices::dev.off(device)
  text <- as.character(svg())
  out <- logical(nrow(d))
  out[sent] <- vapply(marks, function(m) grepl(paste0("fill: ", m, ";"), text, fixed = TRUE), TRUE)
  # 第一条永远画得出来；一条都认不出说明读法失效了
  if (length(sent) && !out[sent[1]] && nzchar(as.character(d$label[sent[1]]))) return(NULL)
  out
}

recipe_text <- function(s, d, params, env, emit, box = FALSE) {
  if (is.list(d$label)) return(refuse("text", "列表标签"))
  n <- nrow(d)
  unit <- ggplot2:::resolve_text_unit(params$size.unit %||% "mm")
  # 公式标签：逐个解析成语言对象，量尺寸用它，配方里给 mathtext 写法
  formula <- isTRUE(params$parse) || is.expression(d$label)
  math <- rep(NA_character_, n)
  spoken <- list()
  # 要匀宽的公式在来源里的总宽（pt）
  fitted <- rep(NA_real_, n)
  related <- logical(n)
  drawn_math <- rep(NA_character_, n)
  if (formula) {
    spoken <- vector("list", n)
    for (k in seq_len(n)) {
      one <- d$label[k]
      if (is.na(one)) next
      tree <- if (is.expression(one)) one else tryCatch(parse(text = as.character(one), keep.source = FALSE), error = function(e) NULL)
      found <- if (length(tree) == 1) tryCatch(plotmath(tree), error = function(e) NULL)
      # 根号两边的画法差得看得出来（matplotlib 的根号大一圈），不算等价
      related[k] <- length(tree) == 1 && recipe_one_relation(tree[[1]]) && recipe_relation_face(recipe_text_family(d, k), d$size[k] * unit)
      if (is.null(found) || grepl("\\sqrt", found, fixed = TRUE) || (!related[k] && recipe_formula_differs(tree[[1]], found))) return(refuse("text", paste("公式标签", paste(as.character(one), collapse = ""))))
      spoken[[k]] <- tree
      math[k] <- found
      # 斜体补距与可编辑写法不同时，画的是补过距的那一份
      kerned <- tryCatch(plotmath(tree, kern = TRUE), error = function(e) NULL)
      if (is.null(kerned)) return(refuse("text", paste("公式标签", paste(as.character(one), collapse = ""))))
      if (!identical(kerned, found)) drawn_math[k] <- kerned
    }
    label <- vapply(seq_len(n), function(k) if (is.null(spoken[[k]])) NA_character_ else paste(deparse(spoken[[k]][[1]]), collapse = ""), "")
  } else {
    label <- as.character(d$label)
  }
  size <- d$size * unit
  face <- recipe_col(d, "fontface", 1)
  face <- if (is.numeric(face)) c("plain", "bold", "italic", "bold.italic")[face] else as.character(face)
  family <- as.character(recipe_col(d, "family", ""))
  family[is.na(family) | family %in% c("", "sans")] <- "Arial"  # 空串在 R 里是无衬线，不是主题字体
  lineheight <- recipe_col(d, "lineheight", 1.2)
  angle <- as.numeric(recipe_col(d, "angle", 0))
  frac <- function(v, axis) (env$forward[[axis]](v) - env$ranges[[axis]][1]) / diff(env$ranges[[axis]])
  hjust <- ggplot2:::compute_just(recipe_col(d, "hjust", 0.5), frac(s$x, "x"), frac(s$y, "y"), angle)
  vjust <- ggplot2:::compute_just(recipe_col(d, "vjust", 0.5), frac(s$y, "y"), frac(s$x, "x"), angle)
  ha <- character(n)
  dx <- dy <- numeric(n)
  spacing <- NA
  pad <- pad_y <- radius <- numeric(n)
  if (formula && box) return(refuse("text", "带框的公式标签"))
  if (formula) face <- rep("plain", n)
  for (k in which(!is.na(label))) {
    gp <- grid::gpar(fontsize = size[k], fontface = face[k], lineheight = lineheight[k], fontfamily = if (nzchar(family[k])) family[k] else "Arial")
    lines <- if (formula) label[k] else strsplit(label[k], "\n", fixed = TRUE)[[1]]
    if (!length(lines)) lines <- ""
    shown <- if (formula) spoken[[k]] else label[k]
    measure <- function(text, fn, convert) convert(fn(grid::textGrob(text, gp = gp)), "bigpts", TRUE)
    width <- if (formula) measure(shown, grid::grobWidth, grid::convertWidth) else max(vapply(lines, measure, 0, grid::grobWidth, grid::convertWidth))
    # R 摆文字用的是固定的行高（大写字高），与这段字实际有多高无关："a" 和 "b" 的基线在同一处
    cap <- measure("x", grid::grobHeight, grid::convertHeight)
    advance <- 0
    if (length(lines) > 1) {
      advance <- measure("x\nx", grid::grobHeight, grid::convertHeight) - cap
      spacing <- advance / size[k]
    }
    lx <- 0
    if (related[k] || !is.na(drawn_math[k])) fitted[k] <- formula_width(shown[[1]], size[k], gp$fontfamily)
    # 公式两边的运算符间距不同、总宽不等：按中心对齐，差的一点点分在两端
    if (formula) {
      ha[k] <- "center"
      lx <- (0.5 - hjust[k]) * width
    } else if (abs(hjust[k]) < 1e-9) ha[k] <- "left" else if (abs(hjust[k] - 0.5) < 1e-9) ha[k] <- "center" else if (abs(hjust[k] - 1) < 1e-9) ha[k] <- "right" else {
      ha[k] <- "left"
      lx <- -hjust[k] * width
    }
    # 公式按墨迹框对齐（括号、上下标伸出大写字高），照标题的量法取基线
    ly <- if (formula && !box) text_baseline(shown, vjust[k], gp) else -vjust[k] * (cap + advance * (length(lines) - 1))
    if (box) {
      # 框的尺寸照 R 实际画的那个圆角矩形量，连同文字按 just 摆在锚点上
      grob <- ggplot2:::labelGrob(shown, x = grid::unit(0, "bigpts"), y = grid::unit(0, "bigpts"), just = c(0.5, 0.5),
        padding = rep(params$label.padding %||% grid::unit(0.25, "lines"), length.out = 4),
        r = params$label.r %||% grid::unit(0.15, "lines"), text.gp = gp, rect.gp = grid::gpar())
      frame <- grob$children[["box"]]
      grid::pushViewport(grid::viewport(gp = grid::gpar(fontsize = size[k], fontface = face[k], fontfamily = gp$fontfamily)))
      box_width <- grid::convertWidth(frame$width, "bigpts", TRUE)
      box_height <- grid::convertHeight(frame$height, "bigpts", TRUE)
      radius[k] <- grid::convertUnit(frame$r, "bigpts", valueOnly = TRUE)[1]
      grid::popViewport()
      pad[k] <- (box_width - width) / 2
      pad_y[k] <- (box_height - cap - advance * (length(lines) - 1)) / 2
      lx <- lx + (1 - 2 * hjust[k]) * pad[k]
      ly <- -vjust[k] * box_height + pad_y[k]
    }
    a <- angle[k] * pi / 180
    dx[k] <- lx * cos(a) - ly * sin(a)
    dy[k] <- lx * sin(a) + ly * cos(a)
  }
  col <- if (box) recipe_colour(params$text.colour %||% d$colour) else recipe_colour(d$colour, recipe_col(d, "alpha"))
  col <- rep(col, length.out = n)
  weight <- ifelse(face %in% c("bold", "bold.italic"), "bold", "normal")
  style <- ifelse(face %in% c("italic", "bold.italic"), "italic", "normal")
  keep <- !is.na(s$x) & !is.na(s$y) & !is.na(label)
  if (isTRUE(params$check_overlap)) {
    drawn <- recipe_drawn_text(env, d)
    if (is.null(drawn)) return(refuse("text", "读不出 R 因重叠省掉了哪些标签"))
    keep <- keep & drawn
  }
  boxes <- NULL
  edge <- rep(NA_character_, n)
  if (box) {
    edge <- rep(recipe_colour(params$border.colour %||% d$colour), length.out = n)
    boxes <- list(face = recipe_colour(d$fill, recipe_col(d, "alpha"), n), lw = recipe_col(d, "linewidth", 0.25))
    edge[boxes$lw == 0] <- NA
  }
  series <- recipe_split(as.character(d$.key), edge, if (box) boxes$lw else 0)
  # 来源按数据行一个个画，几个系列穿插时后一个系列不能整个盖住前一个
  stacked <- length(series) > 1 && is.unsorted(unlist(series))
  for (ids in series) {
    ids <- ids[keep[ids]]
    if (!length(ids)) next
    mark <- list("text",
      x = I(s$x[ids]), y = I(s$y[ids]), text = I(label[ids]), dx = I(dx[ids]), dy = I(dy[ids]),
      size = recipe_st(size[ids]), color = recipe_st(col[ids]), weight = recipe_st(weight[ids]), style = recipe_st(style[ids]),
      rotation = recipe_st(angle[ids]), ha = recipe_st(ha[ids]), va = "baseline", box = NA, rows = ids
    )
    mark$family <- recipe_st(family[ids])
    if (stacked) mark$order <- I(ids)
    if (formula) mark$math <- I(math[ids])
    if (any(!is.na(fitted[ids]))) mark$width <- I(fitted[ids])
    if (any(!is.na(drawn_math[ids]))) mark$math_drawn <- I(drawn_math[ids])
    if (!is.na(spacing)) mark$leading <- spacing
    if (box) {
      j <- ids[1]
      mark$box <- list(face = recipe_st(boxes$face[ids]), edge = recipe_line(edge[j], boxes$lw[j], recipe_col(d, "linetype", 1)[j]), pad = recipe_st(pad[ids]), pad_y = recipe_st(pad_y[ids]), radius = recipe_st(radius[ids]))
    }
    do.call(emit, mark)
  }
}

# rug 与参考线：来源画之前把一模一样的行并成一笔（半透明时重复的会叠深）
# drop = 来源画之前自己改写掉的列，不参与比较
recipe_unique <- function(d, drop = NULL) {
  d[!duplicated(d[setdiff(names(d), c(drop, grep("^\\.", names(d), value = TRUE)))]), , drop = FALSE]
}

recipe_rug <- function(d, params, env, emit) {
  if (env$polar) return(refuse("GeomRug", "极坐标"))
  # 画到面板外时来源的坐标轴盖在短线上面，matplotlib 里数据图元盖在坐标轴上面
  if (isTRUE(params$outside)) return(refuse("GeomRug", "参数 outside"))
  d <- recipe_unique(d)
  sides <- params$sides %||% "bl"
  if (env$swap) sides <- chartr("tblr", "rlbt", sides)
  s <- recipe_screen(d, env)
  length <- params$length %||% grid::unit(0.03, "npc")
  unit <- grid::unitType(length)
  if (!unit %in% c("npc", "cm", "mm", "inches", "points", "bigpts")) return(refuse("GeomRug", "非比例长度"))
  # 绝对长度按面板现在的尺寸换成比例：上下边的短线比面板高，左右边的比面板宽
  len <- if (unit == "npc") {
    c(x = as.numeric(length), y = as.numeric(length))
  } else {
    size <- env$size()
    c(x = grid::convertWidth(length, "bigpts", TRUE) / size[1], y = grid::convertHeight(length, "bigpts", TRUE) / size[2])
  }
  col <- recipe_colour(d$colour, recipe_col(d, "alpha"))
  edge <- function(side, axis) {
    r <- env$ranges[[axis]]
    from <- if (side %in% c("b", "l")) r[1] else r[2]
    to <- from + diff(r) * len[[axis]] * if (side %in% c("b", "l")) 1 else -1
    # 贴边的两端按变换后的范围算，再还原
    c(env$value(from, axis), env$value(to, axis))
  }
  for (side in strsplit(sides, "")[[1]]) {
    along <- if (side %in% c("b", "t")) s$x else s$y
    if (is.null(along)) next
    e <- edge(side, if (side %in% c("b", "t")) "y" else "x")
    n <- base::length(along)
    if (side %in% c("b", "t")) {
      recipe_segments(along, rep(e[1], n), along, rep(e[2], n), col, d$linewidth, d$linetype, NA, emit)
    } else {
      recipe_segments(rep(e[1], n), along, rep(e[2], n), along, col, d$linewidth, d$linetype, NA, emit)
    }
  }
}

# 点阵图：圆的直径与叠放偏移是按面板实际尺寸算的
recipe_dots <- function(d, params, env, emit) {
  if (env$polar || any(env$log | env$curved)) return(refuse("GeomDotplot", "极坐标或非线性轴"))
  binaxis <- params$binaxis %||% "x"
  if (env$swap) binaxis <- if (binaxis == "x") "y" else "x"
  s <- recipe_screen(d, env)
  size <- env$size()
  along <- if (binaxis == "x") "x" else "y"
  across <- if (binaxis == "x") "y" else "x"
  k <- if (along == "x") 1 else 2
  if (recipe_varies(d$binwidth)) return(refuse("GeomDotplot", "宽度不一的分箱"))
  dia <- (params$dotsize %||% 1) * d$binwidth[1] / abs(diff(env$ranges[[along]])) * size[k]
  ratio <- params$stackratio %||% 1
  offset <- switch(params$stackdir %||% "up", up = (1 - ratio) / 2, down = -(1 - ratio) / 2, 0)
  shift <- dia * (d$stackpos * ratio + offset) / size[3 - k] * diff(env$ranges[[across]])
  pos <- list(x = s$x, y = s$y)
  pos[[across]] <- env$value(env$forward[[across]](pos[[across]]) + shift, across)
  face <- recipe_colour(d$fill, recipe_col(d, "alpha"))
  col <- recipe_colour(d$colour, recipe_col(d, "alpha"))
  width <- recipe_col(d, "stroke", 1) * 0.75
  for (ids in recipe_split(as.character(d$.key))) {
    emit("points",
      x = I(pos$x[ids]), y = I(pos$y[ids]), marker = "o", size = dia,
      face = recipe_st(face[ids]), edge = recipe_st(col[ids]), edge_width = recipe_st(width[ids]), rows = ids
    )
  }
}
