# 面板与坐标轴 → 配方 panels（契约见 docs/figure-recipe-contract.md）。
# 版面一律从画好的设备上量：刻度文字、轴标题、分面条的位置不照抄任何版面常数。

.or <- function(a, b) if (is.null(a)) b else a

# ---- 设备上的落点 ------------------------------------------------------------

.loc <- function(x, y) {
  d <- grid::deviceLoc(x, y)
  cbind(grid::convertX(d$x, "inches", TRUE), grid::convertY(d$y, "inches", TRUE)) * 72
}

# gtable 单元格名 → 它的 viewport 名
.cell_vp <- function(row) sprintf("%s.%d-%d-%d-%d", row$name, row$t, row$r, row$b, row$l)

.seek <- function(path) {
  grid::upViewport(0)
  for (vp in path) if (inherits(try(grid::downViewport(vp, strict = TRUE), silent = TRUE), "try-error")) return(FALSE)
  TRUE
}

# 画面上所有 text / rect：所在单元格、设备坐标（pt）与样式
.drawn <- function() {
  ls <- grid::grid.ls(viewports = TRUE, fullNames = TRUE, print = FALSE)
  un <- function(v) sub("^[a-zA-Z._]+\\[(.*)\\]$", "\\1", strsplit(v, "::")[[1]])
  out <- list()
  for (i in which(ls$type == "grobListing")) {
    kind <- sub("\\[.*$", "", ls$name[i])
    if (!kind %in% c("text", "rect")) next
    path <- un(ls$vpPath[i])[-1]
    gp <- c(if (nzchar(ls$gPath[i])) un(ls$gPath[i]), un(ls$name[i]))
    g <- tryCatch(grid::grid.get(do.call(grid::gPath, as.list(gp)), strict = TRUE), error = function(e) NULL)
    if (is.null(g) || !.seek(path)) next
    # label_parsed 给的是单个调用而不是表达式向量：照原样数它会数成几段公式部件
    if (kind == "text" && is.language(g$label) && !is.expression(g$label)) g$label <- as.expression(g$label)
    item <- list(kind = kind, cell = path[2], gp = g$gp)
    if (kind == "text") {
      at <- .loc(g$x, g$y)
      n <- nrow(at)
      item <- c(item, list(
        x = at[, 1], y = at[, 2], label = rep_len(as.list(g$label), n),
        hjust = rep_len(.or(g$hjust, grid::valid.just(.or(g$just, "centre"))[1]), n),
        vjust = rep_len(.or(g$vjust, grid::valid.just(.or(g$just, "centre"))[2]), n),
        rot = .or(g$rot, 0), count = length(g$label)
      ))
    } else {
      w <- grid::convertWidth(g$width, "inches", TRUE) * 72
      h <- grid::convertHeight(g$height, "inches", TRUE) * 72
      at <- .loc(g$x, g$y)
      item$rect <- c(
        at[1, 1] - grid::resolveHJust(g$just, g$hjust) * w,
        at[1, 2] - grid::resolveVJust(g$just, g$vjust) * h, w, h
      )
    }
    out[[length(out) + 1]] <- item
  }
  grid::upViewport(0)
  out
}

.of_cell <- function(items, cell, kind) Filter(function(it) it$cell == cell && it$kind == kind, items)

# ---- 主题 --------------------------------------------------------------------

.blank <- function(e) is.null(e) || inherits(e, "element_blank") || inherits(e, "ggplot2::element_blank")

.lty <- function(lty, width) {
  if (is.null(lty) || is.na(lty)) return(NULL)
  named <- c(dashed = "44", dotted = "13", dotdash = "1343", longdash = "73", twodash = "2262")
  lty <- as.character(lty)
  if (lty %in% c("0", "1", "solid", "blank")) return(NULL)
  if (lty %in% as.character(2:6)) lty <- unname(named[as.integer(lty) - 1])
  if (lty %in% names(named)) lty <- unname(named[lty])
  digits <- strtoi(strsplit(lty, "")[[1]], 16L)
  # R 的段长单位是 max(lwd, 1)：细于 1 lwd（0.75 pt）的线按 1 算
  I(digits * max(width, 0.75))
}

.line <- function(theme, name) {
  e <- ggplot2::calc_element(name, theme)
  if (.blank(e) || is.null(e$colour) || is.na(e$colour)) return(NA)
  if (inherits(e$arrow, "arrow")) refuse("arrow on a theme line")
  width <- e$linewidth * LINE
  line <- list(color = hex(e$colour), width = width, dash = .or(.lty(e$linetype, width), NA))
  cap <- as.character(.or(e$lineend, "butt"))[1]
  if (!is.na(cap) && cap != "butt") line$cap <- cap
  line
}

.text_style <- function(theme, name, gp = NULL) {
  e <- ggplot2::calc_element(name, theme)
  if (.blank(e)) return(NULL)
  face <- .or(e$face, "plain")[1]
  out <- list(
    size = as.numeric(.or(gp$fontsize, e$size))[1],
    color = hex(.or(gp$col, e$colour))[1],
    weight = if (face %in% c("bold", "bold.italic")) "bold" else "normal",
    style = if (face %in% c("italic", "bold.italic")) "italic" else "normal"
  )
  if (!is.null(e$family) && nzchar(e$family)) out$family <- e$family
  # R 的多行行距 = 行高 × 1.2 × 字号；只有真出现多行字时才写进配方（`.line_gap`）
  attr(out, "gap") <- as.numeric(.or(gp$lineheight, .or(e$lineheight, 0.9)))[1] * 1.2 * out$size
  out
}
.line_gap <- function(style, labels) {
  many <- any(vapply(labels, function(v) !is.language(v) && any(grepl("\n", as.character(v), fixed = TRUE)), TRUE))
  if (many) list(line_gap = attr(style, "gap"))
}

.label <- function(v) {
  if (is.language(v)) {
    math <- tryCatch(plotmath(v), error = function(e) NULL)
    if (is.null(math)) refuse("plotmath", paste(deparse(v), collapse = ""))
    return(list(text = paste(deparse(v), collapse = ""), math = math))
  }
  v <- as.character(v)
  list(text = if (length(v) == 0 || is.na(v)) "" else v)
}

# 只认纯文字的刻度（次坐标轴、极坐标）：公式放进来会照 R 源码的字面画出来
.plain_label <- function(v) {
  l <- .label(v)
  if (!is.null(l$math)) refuse("plotmath", paste("刻度上的公式", l$text))
  l$text
}

.ha <- function(h) if (h < 0.25) "left" else if (h > 0.75) "right" else "center"
.va <- function(v) if (v < 0.25) "baseline" else if (v > 0.75) "top" else "center"

# 量到的一个字条目 → 配方「文字」
.placed <- function(it, style) {
  label <- it$label[[1]]
  at <- c(it$x[1], it$y[1])
  va <- .va(it$vjust[1])
  if (is.language(label)) {
    a <- it$rot * pi / 180
    at <- at + text_baseline(label, it$vjust[1], it$gp) * c(-sin(a), cos(a))
    va <- "baseline"
  }
  c(.label(label), style, list(rotation = it$rot, x = at[1], y = at[2], ha = .ha(it$hjust[1]), va = va), .line_gap(style, list(label)),
    if (is.language(label)) formula_fields(label, plotmath(label), style$size, style$family))
}

# ---- 坐标换算 ----------------------------------------------------------------

.transform_name <- function(view) {
  t <- tryCatch(.or(view$scale$transformation, view$scale$trans), error = function(e) NULL)
  .or(t$name, "identity")
}

# 变换后的值 → 配方数据单位。轴上只许存真实数值：对数与倒序还原成原值，日期 / 时间换成天数，
# 其它变换一律拒绝（用户一改数值格式就会显示错的数）
.raw <- function(name, scale = NULL) {
  if (grepl("^log-", name)) {
    base <- if (name == "log-e") exp(1) else as.numeric(sub("^log-", "", name))
    return(list(scale = "log", base = base, f = function(v) base^v))
  }
  out <- list(scale = "linear", base = NULL, f = function(v) as.numeric(v))
  if (name == "reverse") {
    out$f <- function(v) -v
  } else if (name == "date") {
    out$unit <- "date"
  } else if (name == "time") {
    out$unit <- "date"
    shift <- time_shift(scale)
    out$f <- function(v) (as.numeric(v) + shift) / 86400
  } else if (!name %in% c("identity", "hms")) {
    refuse("transformed axis", name)
  }
  out
}

# coord_trans：刻度位置在变换空间里给出。坐标系的变换认对数、倒向与画得出的曲线变换，且标度本身不再另做变换
.coord_axis <- function(coord, d, view) {
  trans <- coord$trans[[d]]
  name <- .or(trans$name, "identity")
  inner <- .transform_name(view)
  if (name == "identity") return(.raw(inner, view$scale))
  if (inner != "identity") refuse("transformed axis", paste(name, inner))
  if (grepl("^log-", name) || name == "reverse") return(.raw(name))
  curve <- scale_curve(list(get_transformation = function() trans))
  if (is.null(curve)) {
    refuse("transformed axis", name)
    return(.raw("identity"))
  }
  .curved_axis(curve)
}

.curved_axis <- function(curve) {
  spec <- curve$spec
  list(scale = spec$scale, base = spec$base, params = spec[setdiff(names(spec), c("scale", "base"))], f = function(v) {
    raw <- curve$inverse(as.numeric(v))
    # 负幂轴（倒数等）的范围跨过 0 就是跨过无穷远，画图端没有这种轴
    if (any(is.nan(raw) | is.infinite(raw)) || (isTRUE(spec$p < 0) && (length(unique(sign(raw))) > 1 || any(raw == 0)))) refuse("transformed axis", "范围超出变换的定义域")
    raw
  })
}

# 一条直角坐标轴的刻度：limits / ticks / minor 都在配方数据单位
.axis_values <- function(build, pp, d) {
  coord <- build$layout$coord
  view <- pp[[d]]
  labels <- view$get_labels()
  breaks <- view$get_breaks()
  if (inherits(coord, c("CoordTrans", "CoordTransform"))) {
    how <- .coord_axis(coord, d, view)
    range <- pp[[paste0(d, ".range")]]
    pos <- pp[[paste0(d, ".major")]]
    minor <- pp[[paste0(d, ".minor")]]
    limits <- how$f(range)
  } else {
    curve <- scale_curve(view$scale)
    range <- view$continuous_range
    how <- if (is.null(curve)) .raw(.transform_name(view), view$scale) else .curved_axis(curve)
    pos <- view$break_positions()
    minor <- view$break_positions_minor()
    limits <- how$f(range)
  }
  at <- function(p) how$f(range[1] + as.numeric(p) * diff(range))
  # get_breaks 里范围外的刻度是 NA；coord_trans 的相对位置已经去掉了它们
  keep <- which(!is.na(breaks))
  if (length(pos) == length(breaks)) pos <- pos[keep]
  if (length(labels) == length(breaks)) labels <- labels[keep]
  ticks <- lapply(seq_along(pos), function(k) {
    if (is.na(pos[k])) return(NULL)
    v <- if (is.null(labels)) NA else labels[[k]]
    l <- .label(v)
    # 刻度逐个换字，没有另给画法的地方
    math <- if (is.language(v) && !is.null(l$math)) tick_math(v, l$text) else l$math
    c(list(at = at(pos[k]), label = l$text), if (!is.null(math)) list(math = math))
  })
  if (.uneven_ticks(labels[!is.na(pos)])) refuse("plotmath", "高矮不一的公式刻度")
  minor <- minor[is.finite(minor)]
  if (length(minor) && length(pos)) minor <- minor[vapply(minor, function(m) min(abs(m - pos), na.rm = TRUE) > 1e-8, TRUE)]
  c(
    list(
      scale = how$scale, base = how$base, limits = I(as.numeric(limits)),
      ticks = structure(Filter(Negate(is.null), ticks), pos = as.numeric(pos[!is.na(pos)])), minor = I(if (length(minor)) at(minor) else numeric())
    ),
    if (!is.null(how$unit)) list(unit = how$unit),
    how$params
  )
}

# 来源把每个公式刻度按它自己的墨迹框摆，引擎按同一条基线排：有公式且各标签高矮不一时两边对不上
.uneven_ticks <- function(labels) {
  labels <- as.list(labels)
  if (!any(vapply(labels, is.language, TRUE))) return(FALSE)
  up <- vapply(labels, function(v) {
    grob <- grid::textGrob(if (is.language(v)) as.expression(v) else as.character(v),
      gp = grid::gpar(fontfamily = "Arial", fontsize = 100))
    grid::convertHeight(grid::grobAscent(grob), "bigpts", TRUE)
  }, 0)
  diff(range(up)) > 5
}

# ---- 轴的装配 ----------------------------------------------------------------

.opposite <- c(bottom = "top", top = "bottom", left = "right", right = "left")

# 与面板相邻、真画出来的单元格（轴、分面条）：同列 / 同行、在指定一侧、中间不隔着别的面板
.neighbour <- function(layout, panels, p, prefix, side) {
  cand <- layout[grepl(paste0("^", prefix), layout$name), ]
  vertical <- side %in% c("top", "bottom")
  cand <- cand[if (vertical) cand$l <= p$l & cand$r >= p$r else cand$t <= p$t & cand$b >= p$b, ]
  dist <- switch(side, bottom = cand$t - p$b, top = p$t - cand$b, left = p$l - cand$r, right = cand$l - p$r)
  cand <- cand[dist > 0, , drop = FALSE]
  cand <- cand[order(dist[dist > 0]), , drop = FALSE]
  for (i in seq_len(nrow(cand))) {
    c1 <- cand[i, ]
    between <- switch(side,
      bottom = panels$l == p$l & panels$t > p$b & panels$t < c1$t,
      top = panels$l == p$l & panels$b < p$t & panels$b > c1$b,
      left = panels$t == p$t & panels$r < p$l & panels$r > c1$r,
      right = panels$t == p$t & panels$l > p$r & panels$l < c1$l
    )
    if (any(between)) return(NULL)
    return(c1)
  }
  NULL
}

.tick_spec <- function(theme, d, side, which = "ticks") {
  line <- .line(theme, sprintf("axis.%s.%s.%s", which, d, side))
  len <- grid::convertUnit(ggplot2::calc_element(sprintf("axis.%s.length.%s.%s", which, d, side), theme), "bigpts", valueOnly = TRUE)
  if (!is.list(line) || len == 0) return(list(tick = NA, out = 0))
  # 原生刻度线是记号，画不出虚线；段长盖得住整根刻度时和实线一样
  if (!anyNA(line$dash) && abs(len) > line$dash[1]) refuse("dashed axis ticks")
  list(
    tick = list(length = abs(len), width = line$width, color = line$color, direction = if (len < 0) "in" else "out", cap = .or(line$cap, "butt")),
    out = max(len, 0)
  )
}

# 一侧轴的样式部分。cell 为 NULL = 这个面板不画这侧的刻度文字与刻度线
.axis_side <- function(ctx, items, d, side, cell, edge, dodged = FALSE) {
  theme <- ctx$theme
  el <- sprintf("axis.text.%s.%s", d, side)
  text <- if (is.null(cell)) list() else .of_cell(items, .cell_vp(cell), "text")
  # 配方里一条轴只有一种刻度字样：逐个不同色 / 字号 / 字形的写法不能取第一个了事
  for (key in c("col", "fontsize", "cex", "font", "fontfamily")) {
    seen <- unlist(lapply(text, function(it) as.character(it$gp[[key]])))
    if (length(unique(seen)) > 1) refuse("axis text", paste("varying", key))
  }
  style <- .text_style(theme, el, if (length(text)) text[[1]]$gp)
  drawn <- !is.null(cell)
  ticks <- .tick_spec(theme, d, side)
  tick_text <- NA
  if (!is.null(style)) {
    pad <- 0
    ha <- if (d == "y") if (side == "left") "right" else "left" else "center"
    va <- if (d == "x") if (side == "bottom") "top" else "baseline" else "center"
    rot <- 0
    shift <- 0
    if (length(text)) {
      ha <- .ha(text[[1]]$hjust[1])
      va <- .va(text[[1]]$vjust[1])
      rot <- text[[1]]$rot
      across <- unlist(lapply(text, function(it) if (d == "x") it$y else it$x))
      # 公式刻度按基线对：锚点到基线的那一截，垂直于轴的分量并进 pad，沿轴的分量另记 shift
      if (any(vapply(text, function(it) any(vapply(it$label, is.language, TRUE)), TRUE))) {
        up <- unlist(lapply(text, function(it) {
          vapply(seq_along(it$x), function(k) text_baseline(it$label[[k]], it$vjust[k], it$gp), 0)
        }))
        turn <- c(-sin(rot * pi / 180), cos(rot * pi / 180))
        axis <- if (d == "x") 1 else 2
        across <- across + up * turn[3 - axis]
        shift <- stats::median(up) * turn[axis]
        va <- "baseline"
      }
      pad <- abs((if (dodged) across[which.min(abs(across - edge))] else stats::median(across)) - edge) - ticks$out
    }
    tick_text <- c(style, list(rotation = rot, ha = ha, va = va, pad = pad),
                   .line_gap(style, unlist(lapply(text, function(it) as.list(it$label)), recursive = FALSE)))
    if (abs(shift) > 0.01) tick_text$shift <- shift
  }
  list(
    side = side, show_labels = length(text) > 0, line = if (drawn) .line(theme, sprintf("axis.line.%s.%s", d, side)) else NA,
    tick = if (drawn) ticks$tick else NA, tick_text = tick_text
  )
}

.no_axis <- function(limits = c(0, 1)) {
  list(
    scale = "linear", limits = I(limits), ticks = list(), minor = I(numeric()), side = NA, show_labels = FALSE,
    line = NA, tick = NA, tick_text = NA, grid = NA, minor_grid = NA, title = NA
  )
}

.check_guides <- function(pp) {
  guides <- pp$guides
  for (k in seq_along(guides$guides)) {
    g <- guides$guides[[k]]
    cls <- class(g)[1]
    if (!cls %in% c("GuideAxis", "GuideNone", "GuideAxisTheta")) refuse(cls)
    p <- if (length(guides$params) >= k) guides$params[[k]] else NULL
    if (isTRUE(p$minor.ticks) && cls != "GuideAxis") refuse("guide_axis(minor.ticks)")
    if (isTRUE(p$n.dodge > 1) && cls != "GuideAxis") refuse("guide_axis(n.dodge)")
    if (isTRUE(p$check.overlap)) refuse("guide_axis(check.overlap)")
    if (!is.null(p$cap) && !identical(p$cap, "none")) refuse("guide_axis(cap)")
  }
}

# guide_axis(n.dodge) 错行：各行文字是分开的几段。按沿轴的屏幕先后对上刻度，记下每个刻度比第一行多离开多远
.dodge <- function(ticks, pp, text, d, side) {
  asked <- Filter(function(p) identical(p$position, side) && isTRUE(p$n.dodge > 1), pp$guides$params)
  if (!length(asked) || !length(text)) return(ticks)
  if (any(vapply(text, function(it) it$rot %% 360 != 0, TRUE))) refuse("guide_axis(n.dodge)", "转过角度的刻度文字")
  along <- unlist(lapply(text, function(it) if (d == "x") it$x else it$y))
  across <- unlist(lapply(text, function(it) rep_len(if (d == "x") it$y else it$x, length(if (d == "x") it$x else it$y))))
  pos <- attr(ticks, "pos")
  if (length(pos) != length(along) || length(ticks) != length(along)) refuse("guide_axis(n.dodge)", "刻度文字对不上刻度")
  across <- across[order(along)]
  near <- if (side %in% c("bottom", "left")) max(across) else min(across)
  extra <- abs(across - near)
  for (k in seq_along(order(pos))) {
    i <- order(pos)[k]
    if (extra[k] > 0.01) ticks[[i]]$dodge <- extra[k]
  }
  ticks
}

# guide_axis(minor.ticks = TRUE) 那一侧的次刻度线。位置用配方里的次网格位置，两者对不上就拒绝
.minor_tick <- function(theme, pp, view, d, side) {
  asked <- Filter(function(p) identical(p$position, side) && isTRUE(p$minor.ticks), pp$guides$params)
  if (!length(asked)) return(NULL)
  spec <- .tick_spec(theme, d, side, "minor.ticks")
  if (!is.list(spec$tick)) return(NULL)
  key <- asked[[1]]$key
  drawn <- sort(as.numeric(key[[d]][key$.type == "minor"]))
  major <- as.numeric(view$break_positions())
  held <- as.numeric(view$break_positions_minor())
  held <- held[is.finite(held)]
  held <- sort(held[vapply(held, function(m) !any(abs(m - major) <= 1e-8, na.rm = TRUE), TRUE)])
  inside <- function(v) v[is.finite(v) & v > -1e-6 & v < 1 + 1e-6]
  if (length(inside(drawn)) != length(inside(held)) || any(abs(inside(drawn) - inside(held)) > 1e-6)) refuse("guide_axis(minor.ticks)", "位置与次网格不一致")
  spec$tick
}

# 换算式认成 y = a * g(x) + b（线性、幂含倒数、对数、指数）：在主轴范围与其外侧逐点对得上才算。
# 认不出的一律拒绝——副轴存的必须是能重新算出来的真实数值
.sec_form <- function(f, lo, hi) {
  w <- hi - lo
  x <- seq(lo, hi, length.out = 501)
  wide <- seq(lo - w, hi + w, length.out = 1501)
  if (lo > 0) wide <- c(seq(lo / 4, lo, length.out = 201), x, seq(hi, hi * 4, length.out = 201))
  at <- function(v) tryCatch(suppressWarnings(as.numeric(f(v))), error = function(e) NULL)
  y <- at(x)
  if (is.null(y) || length(y) != length(x) || !all(is.finite(y)) || diff(range(y)) <= 0) return(NULL)
  forms <- list(list(kind = "linear", g = identity))
  if (lo > 0) {
    for (p in c(-1, -2, -3, -0.5, 0.5, 2, 3, -1 / 3, 1 / 3))
      forms <- c(forms, list(list(kind = "power", p = p, g = local({ q <- p; function(v) ifelse(v > 0, v^q, NaN) }))))
    forms <- c(forms, list(list(kind = "log", g = function(v) suppressWarnings(log(v)))))
  }
  step <- at(c(lo, lo + w / 2, hi))
  ratio <- (step[3] - step[2]) / (step[2] - step[1])
  if (is.finite(ratio) && ratio > 0 && abs(ratio - 1) > 1e-6) {
    k <- log(ratio) / (w / 2)
    forms <- c(forms, list(list(kind = "exp", p = k, g = local({ q <- k; function(v) exp(q * v) }))))
  }
  for (form in forms) {
    u <- form$g(x)
    if (!all(is.finite(u))) next
    fit <- stats::lm.fit(cbind(1, u), y)
    a <- fit$coefficients[[2]]
    b <- fit$coefficients[[1]]
    if (!is.finite(a) || a == 0 || max(abs(fit$residuals)) > 1e-8 * diff(range(y))) next
    if (abs(b) < 1e-9 * diff(range(y))) b <- 0
    far <- at(wide)
    ours <- a * form$g(wide) + b
    both <- is.finite(far) & is.finite(ours)
    if (any(abs(far[both] - ours[both]) > 1e-7 * pmax(abs(far[both]), diff(range(y))))) next
    return(c(form, list(a = a, b = b)))
  }
  NULL
}

# 副轴：刻度位置与主轴同一套变换空间，副轴存自己的真实数值
.secondary <- function(main, view, scale) {
  labels <- view$get_labels()
  breaks <- view$get_breaks()
  pos <- view$break_positions()
  keep <- which(!is.na(breaks))
  if (length(pos) == length(breaks)) pos <- pos[keep]
  if (length(labels) == length(breaks)) labels <- labels[keep]
  name <- .transform_name(view)
  how <- .raw(name, view$scale)
  range <- view$continuous_range
  keep <- which(!is.na(pos))
  labels <- vapply(keep, function(k) .plain_label(labels[[k]]), "")
  at <- how$f(range[1] + as.numeric(pos[keep]) * diff(range))
  trans <- tryCatch(scale$secondary.axis$trans, error = function(e) NULL)
  if (is.null(trans)) return(list(limits = I(as.numeric(main$limits)), at = signif(at, 12), labels = labels))
  f <- rlang::as_function(trans)
  unit <- if (name == "time") 86400 else 1
  shift <- if (name == "time") time_shift(view$scale) else 0
  data <- function(v) (as.numeric(f(v * unit - shift)) + shift) / unit
  ends <- as.numeric(main$limits)
  form <- .sec_form(data, min(ends), max(ends))
  if (is.null(form) || (form$kind != "linear" && name %in% c("date", "time"))) {
    refuse("sec_axis", "unsupported transform")
    return(list(limits = I(ends), at = signif(at, 12), labels = labels))
  }
  limits <- form$a * form$g(ends) + form$b
  rebuilt <- form$a * form$g(at) + form$b
  # R 画刻度前把位置取整过：数值直接取它分刻度时用的那一批，改了刻度间隔后才和原标签对得上
  if (!name %in% c("date", "time")) {
    exact <- as.numeric(scale$secondary.axis$break_info(view$continuous_range, scale)$sec.major_source_user)
    exact <- exact[!is.na(exact)]
    if (length(exact) == length(at) && all(abs(rebuilt - exact) <= 0.02 * diff(range(limits)))) rebuilt <- exact
    else if (form$kind != "linear") refuse("sec_axis", "tick positions")
  }
  list(limits = I(limits), at = signif(rebuilt, 12), labels = labels,
       transform = if (form$kind != "linear") c(list(kind = form$kind, a = form$a, b = form$b), if (!is.null(form$p)) list(p = form$p)))
}

# 标题单元格里的字 → 挂到沿轴方向离它最近的那个面板
.titles <- function(ctx, items, layout, panels, rects) {
  out <- list()
  for (spec in list(
    list(cell = "^xlab-b", el = "axis.title.x.bottom", d = "x", side = "bottom"),
    list(cell = "^xlab-t", el = "axis.title.x.top", d = "x", side = "top"),
    list(cell = "^ylab-l", el = "axis.title.y.left", d = "y", side = "left"),
    list(cell = "^ylab-r", el = "axis.title.y.right", d = "y", side = "right")
  )) {
    for (i in which(grepl(spec$cell, layout$name))) {
      text <- .of_cell(items, .cell_vp(layout[i, ]), "text")
      if (!length(text)) next
      if (length(text) > 1 || text[[1]]$count > 1) refuse("axis title", "several texts")
      it <- text[[1]]
      style <- .text_style(ctx$theme, spec$el, it$gp)
      title <- .placed(it, style)
      # 先取紧挨这一侧的面板，再取沿轴方向最近的
      edge <- vapply(rects, function(r) switch(spec$side, bottom = r[2], top = -(r[2] + r[4]), left = r[1], right = -(r[1] + r[3])), 0)
      mid <- vapply(rects, function(r) if (spec$d == "x") r[1] + r[3] / 2 else r[2] + r[4] / 2, 0)
      near <- which(edge <= min(edge) + 0.5)
      target <- near[which.min(abs(mid[near] - if (spec$d == "x") title$x else title$y))]
      out[[length(out) + 1]] <- list(panel = target, d = spec$d, side = spec$side, title = title)
    }
  }
  out
}

# R 的矩形描边默认圆头：虚线每段两端各长出半个线宽
.edge <- function(theme, name) {
  line <- .line(theme, name)
  if (is.list(line) && !anyNA(line$dash)) line$cap <- "round"
  line
}

# 分面条：每条单元格里「底框 + 文字」成对出现
.strips <- function(ctx, items, layout, panel_rows, i) {
  out <- list()
  for (side in c("top", "right", "bottom", "left")) {
    cell <- .neighbour(layout, panel_rows, panel_rows[i, ], paste0("strip-", substr(side, 1, 1)), side)
    if (is.null(cell)) next
    here <- Filter(function(it) it$cell == .cell_vp(cell), items)
    rect <- NULL
    el <- sprintf("strip.text.%s.%s", if (side %in% c("top", "bottom")) "x" else "y", side)
    bg <- ggplot2::calc_element(sprintf("strip.background.%s", if (side %in% c("top", "bottom")) "x" else "y"), ctx$theme)
    for (it in here) {
      if (it$kind == "rect") {
        rect <- it
        next
      }
      style <- .text_style(ctx$theme, el, it$gp)
      if (is.null(style)) next
      if (it$count > 1) refuse("strip", "several texts")
      text <- .placed(it, style)
      box <- if (!is.null(rect)) rect$rect else c(text$x - style$size, text$y - style$size, 2 * style$size, 2 * style$size)
      fill <- NA
      border <- NA
      clipped <- !identical(ggplot2::calc_element("strip.clip", ctx$theme), "off")
      clip <- FALSE
      if (!is.null(rect) && !.blank(bg)) {
        fill <- hex(.or(rect$gp$fill, bg$fill))[1]
        col <- .or(rect$gp$col, bg$colour)
        if (!is.null(col) && !is.na(col)[1]) {
          width <- .or(rect$gp$lwd, bg$linewidth * LINE / 0.75)[1] * 0.75
          dash <- .lty(.or(rect$gp$lty, bg$linetype)[1], width)
          border <- list(color = hex(col)[1], width = width, dash = .or(dash, NA))
          if (!is.null(dash)) border$cap <- "round"
        }
      }
      # 条的边框默认裁在条内，只露一半：实线的线宽减半、框往里收；虚线的圆头是按全宽长的，整条照给再裁
      if (is.list(border) && clipped && !anyNA(border$dash)) {
        clip <- TRUE
      } else if (is.list(border) && clipped) {
        inset <- border$width / 4
        box <- box + c(inset, inset, -2 * inset, -2 * inset)
        border$width <- border$width / 2
      }
      strip <- list(side = side, rect = I(box), facecolor = fill, border = border, text = text)
      if (clip) strip$clip <- TRUE
      out[[length(out) + 1]] <- strip
      rect <- NULL
    }
    # 没配上字的底框（空白条字、多画的一层）配方里没有位置放
    if (!is.null(rect) && !.blank(bg)) refuse("strip", "background without text")
  }
  out
}

# ---- 极坐标 ------------------------------------------------------------------

.polar_panel <- function(ctx, items, i, rect) {
  build <- ctx$build
  theme <- ctx$theme
  coord <- build$layout$coord
  pp <- build$layout$panel_params[[i]]
  th <- coord$theta
  r_name <- if (th == "x") "y" else "x"
  radial <- inherits(coord, "CoordRadial")
  # 半径刻度文字与角向网格线原生极坐标轴摆不到原处
  if (!is.null(.text_style(theme, sprintf("axis.text.%s", r_name)))) refuse("polar radius labels")
  for (el in c("major", "minor")) if (is.list(.line(theme, sprintf("panel.grid.%s.%s", el, th)))) refuse("polar angle grid")
  # 角向按原单位线性铺满一圈，变换过的尺度在两端对不上
  for (scale in c(build$layout$panel_scales_x[1], build$layout$panel_scales_y[1])) {
    t <- tryCatch(scale$get_transformation()$name, error = function(e) "identity")
    if (grepl("^log-|^reverse$", .or(t, "identity")) || !is.null(scale_curve(scale))) refuse("polar transformed scale", t)
  }
  if (radial) {
    arc <- pp$arc
    if (abs(abs(diff(arc)) - 2 * pi) > 1e-6) refuse("coord_radial(partial)")
    inner <- pp$inner_radius[1] / pp$inner_radius[2]
    outer <- pp$inner_radius[2]
    zero <- arc[1] %% (2 * pi)
    direction <- if (diff(arc) > 0) 1 else -1
    ticks_of <- function(view, map) {
      br <- view$get_breaks()
      lb <- view$get_labels()
      keep <- which(!is.na(br))
      if (length(lb) == length(br)) lb <- lb[keep]
      vals <- br[keep]
      if (!is.numeric(vals)) vals <- view$continuous_range[1] + view$break_positions()[keep] * diff(view$continuous_range)
      lapply(seq_along(vals), function(k) list(at = map(as.numeric(vals[k])), label = .plain_label(lb[[k]])))
    }
  } else {
    inner <- 0
    outer <- 0.4
    zero <- (coord$direction * coord$start) %% (2 * pi)
    direction <- coord$direction
  }
  t_range <- pp$theta.range
  r_range <- pp$r.range
  old_ticks <- function(major, labels, map) {
    keep <- which(is.finite(as.numeric(major)))
    if (length(labels) == length(major)) labels <- labels[keep]
    lapply(seq_along(keep), function(k) list(at = map(as.numeric(major[keep[k]])), label = .plain_label(labels[[k]])))
  }
  theta_ticks <- if (radial) ticks_of(pp$theta, as.numeric) else old_ticks(pp$theta.major, pp$theta.labels, as.numeric)
  r_ticks <- if (radial) ticks_of(pp$r, as.numeric) else old_ticks(pp$r.major, pp$r.labels, as.numeric)
  minor_of <- function(v, map) {
    v <- as.numeric(v)
    v <- v[is.finite(v)]
    I(if (length(v)) map(v) else numeric())
  }
  t_minor <- pp$theta.minor
  r_minor <- if (radial) pp$r.minor else numeric() # 旧式极坐标不画半径次网格
  axis <- function(ticks, minor, limits, name, side, pad, ha, va, tick = NA) {
    style <- .text_style(theme, sprintf("axis.text.%s", name))
    list(
      scale = "linear", limits = I(limits), ticks = ticks, minor = minor, side = side,
      show_labels = !is.null(style), line = NA, tick = tick,
      tick_text = if (is.null(style)) NA else c(style, list(rotation = 0, ha = ha, va = va, pad = pad),
                                                .line_gap(style, lapply(ticks, function(t) t$label))),
      grid = .line(theme, sprintf("panel.grid.major.%s", name)),
      minor_grid = .line(theme, sprintf("panel.grid.minor.%s", name)), title = NA
    )
  }
  cx <- rect[1] + rect[3] / 2
  cy <- rect[2] + rect[4] / 2
  side <- min(rect[3], rect[4])
  bg <- ggplot2::calc_element("panel.background", theme)
  border <- .edge(theme, "panel.border")
  # 角度刻度文字离圆周多远：coord_radial 量画出来的字；旧式极坐标固定画在 0.45 处
  pad <- 0.05 * side
  if (radial) {
    cell <- ctx$table$layout[grepl("^panel", ctx$table$layout$name), ][i, ]
    names <- vapply(theta_ticks, function(t) t$label, "")
    found <- Filter(function(it) as.character(it$label[[1]])[1] %in% names, .of_cell(items, .cell_vp(cell), "text"))
    # 量到的是锚点，要的是文字中心
    far <- unlist(lapply(found, function(it) {
      size <- .or(it$gp$fontsize, .text_style(theme, sprintf("axis.text.%s", th))$size)[1]
      text <- grid::textGrob(as.character(it$label[[1]]), gp = grid::gpar(fontsize = size))
      w <- grid::convertWidth(grid::grobWidth(text), "bigpts", TRUE)
      h <- grid::convertHeight(grid::grobHeight(text), "bigpts", TRUE)
      sqrt((it$x[1] + (0.5 - it$hjust[1]) * w - cx)^2 + (it$y[1] + (0.5 - it$vjust[1]) * h - cy)^2)
    }))
    if (length(far)) pad <- stats::median(far) - outer * side
  }
  list(
    rect = I(c(cx - outer * side, cy - outer * side, 2 * outer * side, 2 * outer * side)),
    frame = list(rect = I(rect), facecolor = if (.blank(bg)) NA else hex(bg$fill), border = border),
    facecolor = NA, border = NA, background_line = .edge(theme, "panel.background"),
    coord = list(kind = "polar", theta_zero = zero, direction = direction, inner = inner),
    x = axis(
      theta_ticks, minor_of(t_minor, as.numeric), as.numeric(t_range), th, "bottom", pad, "center", "center",
      # 旧式极坐标不画角度刻度线
      if (radial) .tick_spec(theme, th, "bottom")$tick else NA
    ),
    y = axis(r_ticks, minor_of(r_minor, as.numeric), as.numeric(r_range), r_name, "left", 1, "right", "center")
  )
}

# ---- 装配 --------------------------------------------------------------------

recipe_panels <- function(ctx) {
  build <- ctx$build
  table <- ctx$table
  theme <- ctx$theme
  coord <- build$layout$coord
  facet <- build$plot$facet
  if (!class(coord)[1] %in% c("CoordCartesian", "CoordFixed", "CoordFlip", "CoordTrans", "CoordTransform", "CoordPolar", "CoordRadial")) {
    refuse(class(coord)[1])
    return(list())
  }
  if (!class(facet)[1] %in% c("FacetNull", "FacetWrap", "FacetGrid")) refuse(class(facet)[1])
  if (!is.null(coord$reverse) && !identical(coord$reverse, "none") && !inherits(coord, "CoordRadial")) refuse("coord reverse")
  layout <- table$layout
  cells <- layout[grepl("^panel", layout$name), ]
  lay <- build$layout$layout
  rows <- sort(unique(cells$t))
  cols <- sort(unique(cells$l))
  panel_rows <- do.call(rbind, lapply(seq_len(nrow(lay)), function(i) cells[cells$t == rows[lay$ROW[i]] & cells$l == cols[lay$COL[i]], ][1, ]))
  rects <- lapply(seq_len(nrow(panel_rows)), function(i) {
    .seek(c("layout", .cell_vp(panel_rows[i, ])))
    a <- .loc(grid::unit(0:1, "npc"), grid::unit(0:1, "npc"))
    c(a[1, 1], a[1, 2], a[2, 1] - a[1, 1], a[2, 2] - a[1, 2])
  })
  grid::upViewport(0)
  items <- .drawn()
  # 轴与分面条的归属要看全部面板单元格（含没有数据的空位）
  polar <- inherits(coord, c("CoordPolar", "CoordRadial"))
  bg <- ggplot2::calc_element("panel.background", theme)
  panels <- lapply(seq_len(nrow(lay)), function(i) {
    pp <- build$layout$panel_params[[i]]
    rect <- rects[[i]]
    head <- list(id = paste0("p", i))
    if (polar) {
      body <- .polar_panel(ctx, items, i, rect)
    } else {
      .check_guides(pp)
      flip <- inherits(coord, "CoordFlip")
      axes <- list()
      for (d in c("x", "y")) {
        sides <- if (d == "x") c("bottom", "top") else c("left", "right")
        edge_of <- function(side) switch(side, bottom = rect[2], top = rect[2] + rect[4], left = rect[1], right = rect[1] + rect[3])
        found <- lapply(sides, function(side) {
          cell <- .neighbour(layout, panel_rows, panel_rows[i, ], paste0("axis-", substr(side, 1, 1)), side)
          if (is.null(cell)) return(NULL)
          g <- table$grobs[[which(layout$name == cell$name)[1]]]
          if (inherits(g, "zeroGrob")) NULL else cell
        })
        names(found) <- sides
        # 分面条夹在面板与轴之间时，轴整条挪到条的外侧：记下轴格靠面板那条边离面板多远
        out <- list()
        for (side in sides) {
          cell <- found[[side]]
          strip <- .neighbour(layout, panel_rows, panel_rows[i, ], paste0("strip-", substr(side, 1, 1)), side)
          if (is.null(cell) || is.null(strip)) next
          between <- switch(side, bottom = strip$t < cell$t, top = strip$t > cell$t, left = strip$l > cell$l, right = strip$l < cell$l)
          drawn <- is.list(.tick_spec(theme, d, side)$tick) || is.list(.line(theme, sprintf("axis.line.%s.%s", d, side)))
          if (!between || !drawn) next
          .seek(c("layout", .cell_vp(cell)))
          a <- .loc(grid::unit(0:1, "npc"), grid::unit(0:1, "npc"))
          grid::upViewport(0)
          near <- switch(side, bottom = a[2, 2], top = a[1, 2], left = a[2, 1], right = a[1, 1])
          out[[side]] <- abs(edge_of(side) - near)
        }
        # 主轴：位置尺度放在哪一侧就是哪一侧；另一侧有内容的是副轴
        scales <- if (d == "x") build$layout$panel_scales_x else build$layout$panel_scales_y
        if (flip) scales <- if (d == "x") build$layout$panel_scales_y else build$layout$panel_scales_x
        scale <- scales[[1]]
        main <- if (!is.null(scale$position) && scale$position %in% sides) scale$position else sides[1]
        if (flip && !main %in% sides) main <- sides[1]
        values <- .axis_values(build, pp, d)
        away <- function(side) edge_of(side) + (if (side %in% c("bottom", "left")) -1 else 1) * .or(out[[side]], 0)
        dodged <- function(side) length(Filter(function(p) identical(p$position, side) && isTRUE(p$n.dodge > 1), pp$guides$params)) > 0
        style <- .axis_side(ctx, items, d, main, found[[main]], away(main), dodged(main))
        if (!is.null(found[[main]])) values$ticks <- .dodge(values$ticks, pp, .of_cell(items, .cell_vp(found[[main]]), "text"), d, main)
        attr(values$ticks, "pos") <- NULL
        if (!is.null(out[[main]])) style$offset <- out[[main]]
        if (!is.null(found[[main]])) style$minor_tick <- .minor_tick(theme, pp, pp[[d]], d, main)
        axes[[d]] <- c(values, style, list(
          grid = .line(theme, sprintf("panel.grid.major.%s", d)),
          minor_grid = .line(theme, sprintf("panel.grid.minor.%s", d)), title = NA
        ))
        other <- unname(.opposite[main])
        view <- pp[[paste0(d, ".sec")]]
        second <- NA
        if (!is.null(out[[other]])) refuse("strip between panel and axis", "secondary axis")
        if (!is.null(found[[other]]) && !is.null(view)) {
          s <- .secondary(axes[[d]], view, scale)
          if (dodged(other)) refuse("guide_axis(n.dodge)", "secondary axis")
          style <- .axis_side(ctx, items, d, other, found[[other]], edge_of(other))
          if (length(Filter(function(p) identical(p$position, other) && isTRUE(p$minor.ticks), pp$guides$params))) refuse("guide_axis(minor.ticks)", "secondary axis")
          second <- c(
            list(
              scale = axes[[d]]$scale, base = axes[[d]]$base, unit = axes[[d]]$unit, limits = s$limits, minor = I(numeric()),
              ticks = lapply(seq_along(s$at), function(k) list(at = s$at[k], label = s$labels[k]))
            ),
            style, list(grid = NA, minor_grid = NA, title = NA),
            if (!is.null(s$transform)) list(transform = s$transform)
          )
        }
        axes[[paste0(d, "2")]] <- second
      }
      body <- c(list(
        rect = I(rect), facecolor = if (.blank(bg)) NA else hex(bg$fill),
        border = .edge(theme, "panel.border"), background_line = .edge(theme, "panel.background"),
        coord = list(kind = "cartesian")
      ), axes)
      if (is.list(body$border) && is.null(body$border$color)) body$border <- NA
      if (isTRUE(theme$panel.ontop)) {
        # 不透明的面板底色也会跟着压到系列之上，这种画不出来
        if (!.blank(bg) && !is.na(bg$fill)) refuse("theme", "panel.ontop 带面板底色")
        body$ontop <- TRUE
      }
    }
    c(head, body, list(strips = .strips(ctx, items, layout, panel_rows, i), clip = !identical(coord$clip, "off")))
  })
  for (t in .titles(ctx, items, layout, panel_rows, rects)) {
    p <- panels[[t$panel]]
    primary <- identical(p[[t$d]]$side, t$side) || polar
    key <- if (primary) t$d else paste0(t$d, "2")
    if (is.list(p[[key]])) panels[[t$panel]][[key]]$title <- t$title
  }
  panels
}
