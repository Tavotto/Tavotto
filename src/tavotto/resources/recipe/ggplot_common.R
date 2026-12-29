# 三部分共用：单位换算、颜色、线型、装配。build = ggplot_build 的结果，画面已画在当前设备上（grid.force 之后）。
unsupported <- new.env()
unsupported$items <- list()
refuse <- function(what, detail = "") unsupported$items[[length(unsupported$items) + 1]] <- list(what = what, detail = detail)

# 时间轴：1970 起的 UTC 秒数加上它，就是图上显示的当地时间。改刻度间隔后写出的钟点才与原图一致。
# 范围内跨了夏令时切换就不是一个常数，拒绝
time_shift <- function(scale) {
  tz <- scale$timezone
  if (is.null(tz) || !nzchar(tz[1])) tz <- Sys.timezone()
  range <- as.numeric(scale$get_limits())
  at <- as.POSIXct(seq(range[1], range[2], length.out = 400), origin = "1970-01-01", tz = tz[1])
  shift <- unique(as.POSIXlt(at)$gmtoff)
  if (length(shift) != 1 || is.na(shift)) {
    refuse("time axis", "daylight saving change")
    return(0)
  }
  shift
}

# 非线性坐标变换 → 画图端认得的刻度函数。认不出给 NULL。
# spec 进配方；forward / inverse 在「原始数值」与来源的变换空间之间换算。平方根类向 0 以下按奇函数延拓：
# 来源的坐标范围照 5% 外扩会伸到变换空间的负半边，那里没有原始数值，延拓出来的位置与来源一致
scale_curve <- function(scale) {
  trans <- tryCatch(scale$get_transformation(), error = function(e) NULL)
  name <- if (is.null(trans)) "" else trans$name
  held <- function(key) get(key, environment(trans$transform))
  signed <- function(v, p) sign(v) * abs(v)^p
  curve <- function(spec, forward, inverse, natural = c(0.04, 0.3, 0.5, 0.9, 2, 30)) {
    # 同名的自定义变换算的未必是同一件事：逐点核对过才认
    back <- tryCatch(suppressWarnings(forward(natural) - trans$transform(natural)), error = function(e) NA)
    if (anyNA(back) || any(abs(back) > 1e-9 * pmax(1, abs(forward(natural))))) return(NULL)
    list(spec = spec, forward = forward, inverse = function(t) suppressWarnings(inverse(t)))
  }
  unit <- c(0.04, 0.3, 0.5, 0.9)
  if (name == "sqrt") {
    curve(list(scale = "power", p = 0.5), function(x) signed(x, 0.5), function(t) signed(t, 2))
  } else if (name == "reciprocal") {
    curve(list(scale = "power", p = -1), function(x) 1 / x, function(t) ifelse(t == 0, NaN, 1 / t))
  } else if (grepl("^pow-", name)) { # boxcox：(x^p - 1) / p
    p <- suppressWarnings(as.numeric(sub("^pow-", "", name)))
    if (is.na(p) || p == 0) return(NULL)
    curve(
      list(scale = "power", p = p), function(x) (signed(x, p) - 1) / p,
      function(t) if (p > 0) signed(p * t + 1, 1 / p) else ifelse(p * t + 1 > 0, abs(p * t + 1)^(1 / p), NaN)
    )
  } else if (name == "log1p") {
    curve(list(scale = "log1p"), log1p, expm1)
  } else if (grepl("^power-", name)) { # exp_trans(base)：base^x
    base <- held("base")
    if (!is.numeric(base) || length(base) != 1 || !is.finite(base) || base <= 0 || base == 1) return(NULL)
    curve(list(scale = "exp", base = base), function(x) base^x, function(t) ifelse(t > 0, log(t) / log(base), NaN))
  } else if (name == "pseudo_log") {
    sigma <- held("sigma")
    base <- held("base")
    curve(
      list(scale = "asinh", width = 2 * sigma),
      function(x) asinh(x / (2 * sigma)) / log(base), function(t) 2 * sigma * sinh(t * log(base))
    )
  } else if (name == "prob-logis") {
    curve(list(scale = "logit"), stats::qlogis, stats::plogis, unit)
  } else if (name == "prob-norm") {
    curve(list(scale = "probit"), stats::qnorm, stats::pnorm, unit)
  } else if (name == "atanh") {
    curve(list(scale = "atanh"), atanh, tanh, unit)
  }
}

PT <- 72.27 / 25.4
LINE <- PT * 0.75 # ggplot 线宽（mm）→ pt：lwd 的单位是 1/96 in

hex <- function(v) {
  if (is.list(v)) { # grid::linearGradient / pattern：不是一种颜色
    refuse("gradient or pattern fill")
    return(NA)
  }
  v <- as.character(v)
  out <- rep(NA_character_, length(v))
  ok <- !is.na(v)
  m <- grDevices::col2rgb(v[ok], alpha = TRUE)
  out[ok] <- grDevices::rgb(m[1, ], m[2, ], m[3, ], m[4, ], maxColorValue = 255)
  out
}

# 文字锚点到首行基线沿字的「向上」方向的偏移（pt）。R 按公式整个墨迹框对齐（括号、上下标都算在内，
# 括号还换了更高的字体），换一套公式字体后只有基线对得上，所以公式文字一律改记基线
text_baseline <- function(label, vjust, gp = grid::gpar()) {
  math <- is.language(label)
  if (is.null(gp$fontfamily) || !nzchar(gp$fontfamily[1])) gp$fontfamily <- "Arial"
  grob <- grid::textGrob(if (math) as.expression(label) else "M", gp = gp)
  pt <- function(u) grid::convertHeight(u, "bigpts", TRUE)
  if (!math) return(-vjust * pt(grid::grobHeight(grob)))
  down <- pt(grid::grobDescent(grob))
  down - vjust * (pt(grid::grobAscent(grob)) + down)
}

# 公式在来源里排出来的总宽（pt）。R 的运算符间距、符号字体与 mathtext 不同，引擎据此把差额匀进空格
formula_width <- function(label, size, family) {
  gp <- grid::gpar(fontsize = size, fontfamily = if (is.null(family) || is.na(family) || !nzchar(family)) "Arial" else family)
  grid::convertWidth(grid::grobWidth(grid::textGrob(as.expression(label), gp = gp)), "bigpts", TRUE)
}

# 提取端读 ggplot2 的内部结构，只在 4.0.x 上逐张对过 R。别的版本可能不报错却画错（3.5.2 的图例键整个丢掉），
# 所以不提取、整张走原来的 R 会话
ggplot_version <- function() utils::packageVersion("ggplot2")

# 用 svglite 排版量字：字宽不随 dpi 取整（与导出的 PDF 一致），中文也按真正会用到的字体量，
# 而 png(type = "cairo") 只会把中文当成窄一截的方框。reference = TRUE 时另画一张 R 自己的图供比对。
# 配方里只写来源设备实际用的族名：sans / serif / mono 这类通用名与装不上的字体，在每台机器上是不同的东西。
# 问设备本身（svglite 写进 SVG 的就是它解析出来的那个名字），取不到或没有要的粗 / 斜体就拒绝
recipe_family <- function(name, bold, italic) {
  asked <- if (is.na(name) || name %in% c("", "sans")) "Arial" else name
  before <- grDevices::dev.cur()
  svg <- svglite::svgstring(1, 1, system_fonts = list(sans = "Arial"))
  device <- grDevices::dev.cur()
  grid::grid.text("x", gp = grid::gpar(fontfamily = asked))
  grDevices::dev.off(device)
  grDevices::dev.set(before)
  text <- as.character(svg())
  real <- sub('font-family: "', "", regmatches(text, regexpr('font-family: "[^"]+', text)))
  if (length(real) != 1) return(refuse("font", paste("取不到实际字体", asked)))
  found <- systemfonts::match_fonts(real, italic = italic, weight = if (bold) "bold" else "normal")
  info <- systemfonts::font_info(path = found$path, index = found$index)
  if (!identical(info$family, real)) return(refuse("font", paste("取不到实际字体", asked)))
  # font_info 的 bold 旗标有的字体不置位（Times.ttc），同时看字重
  heavy <- info$bold || as.character(info$weight) %in% c("semibold", "bold", "ultrabold", "heavy")
  if ((bold && !heavy) || (italic && !info$italic)) return(refuse("font", paste(real, "缺粗体或斜体")))
  real
}

recipe_fonts <- function(recipe) {
  seen <- new.env()
  one <- function(name, weight, style) {
    bold <- identical(weight, "bold")
    italic <- style %in% c("italic", "oblique")
    key <- paste(name, bold, italic)
    if (is.null(seen[[key]])) seen[[key]] <- list(recipe_family(name, bold, italic))
    seen[[key]][[1]]
  }
  walk <- function(node) {
    if (!is.list(node)) return(node)
    if (any(c("family", "weight", "style") %in% names(node))) {
      family <- if (is.character(node[["family"]])) node[["family"]] else "sans"
      weight <- if (is.character(node[["weight"]])) node[["weight"]] else "normal"
      style <- if (is.character(node[["style"]])) node[["style"]] else "normal"
      n <- max(length(family), length(weight), length(style))
      real <- unlist(Map(one, rep_len(family, n), rep_len(weight, n), rep_len(style, n)), use.names = FALSE)
      if (is.character(node[["family"]]) && length(real) == n) {
        real <- real[seq_along(family)]
        node[["family"]] <- if (inherits(node[["family"]], "AsIs")) I(real) else real
      }
    }
    node[] <- lapply(node, walk)
    node
  }
  walk(recipe)
}

# 同一张图每次画出同样的图例次序。ggplot2 按 order、再按 (标题, 标签, …) 的哈希排图例；
# `labs(fill = NULL)` 这类没有标题时，哈希里的 `title` 取到的是 graphics::title 这个函数，
# 它的哈希随进程变，几张图例的先后每跑一次换一次。让没有标题就按 NULL 算；有标题的次序不变。
# 只改内存里的 ggplot2，返回还原的函数：取完配方就改回去，用户自己会话里之后画的图照旧。
# ggplot2 的内部结构对不上时什么都不改
stable_guide_order <- function(ns = asNamespace("ggplot2")) {
  changed <- list()
  try(for (name in ls(ns, pattern = "^Guide")) {
    guide <- get(name, envir = ns)
    if (!is.environment(guide) || !exists("hashables", envir = guide, inherits = FALSE)) next
    old <- get("hashables", envir = guide)
    if (!is.list(old)) next
    hit <- vapply(old, identical, TRUE, quote(title))
    if (!any(hit)) next
    new <- old
    new[hit] <- list(quote(if (is.function(title)) NULL else title))
    assign("hashables", new, envir = guide)
    changed[[name]] <- list(guide = guide, old = old)
  }, silent = TRUE)
  function() for (item in changed) assign("hashables", item$old, envir = item$guide)
}

write_recipe <- function(plot, size, out, reference = FALSE) {
  library(ggplot2)
  dir.create(out, showWarnings = FALSE, recursive = TRUE)
  version <- ggplot_version()
  if (version < "4.0.0" || version >= "4.1.0") {
    refuse("ggplot2 version", as.character(version))
    refused <- list(schema = "tavotto.figure-recipe/1", source = list(kind = "ggplot2", version = as.character(version)), unsupported = unsupported$items)
    writeLines(jsonlite::toJSON(refused, auto_unbox = TRUE), file.path(out, "recipe.json"), useBytes = TRUE)
    return(invisible())
  }
  restore_guides <- stable_guide_order()
  family <- "Arial"
  scratch <- tempfile(fileext = ".svg")
  svglite::svglite(scratch, size[1] / 72, size[2] / 72, system_fonts = list(sans = family))
  device <- grDevices::dev.cur()
  on.exit({
    restore_guides()
    if (device %in% grDevices::dev.list()) grDevices::dev.off(device)
    unlink(scratch)
  })
  build <- ggplot_build(plot)
  table <- ggplot_gtable(build)
  grid::grid.newpage()
  grid::grid.draw(table)
  grid::grid.force()
  theme <- ggplot2:::plot_theme(build$plot)
  ctx <- list(build = build, table = table, theme = theme, size = size)
  bg <- calc_element("plot.background", theme)
  # 与底色同色的描边看不出来，还会在用户改底色后留下一圈旧颜色
  edge <- .edge(theme, "plot.background")
  if (is.list(edge) && !is.null(bg$fill) && !is.na(bg$fill) && identical(edge$color, hex(bg$fill)[1])) edge <- NA
  recipe <- list(
    schema = "tavotto.figure-recipe/1",
    source = list(kind = "ggplot2", version = as.character(utils::packageVersion("ggplot2"))),
    size = size, background = if (is.null(bg$fill)) NA else hex(bg$fill), background_line = edge, font = list(family = family),
    panels = recipe_panels(ctx), marks = recipe_marks(ctx), guides = recipe_guides(ctx), texts = recipe_texts(ctx)
  )
  recipe <- recipe_fonts(recipe)
  recipe$unsupported <- unsupported$items
  writeLines(jsonlite::toJSON(recipe, auto_unbox = TRUE, digits = NA, na = "null", null = "null"), file.path(out, "recipe.json"), useBytes = TRUE)
  if (reference) {
    grDevices::dev.off(device)
    # 同一套字宽的矢量图；有 rsvg-convert 才另转位图供比对
    svg <- file.path(out, "reference.svg")
    svglite::svglite(svg, size[1] / 72, size[2] / 72, system_fonts = list(sans = family))
    grid::grid.newpage()
    grid::grid.draw(table)
    grDevices::dev.off()
    # svglite 的虚线段长是 cairo_pdf 的 4/3 倍，不改回来参照里的虚线就不是 R 导出的样子
    s <- readLines(svg, encoding = "UTF-8", warn = FALSE)
    m <- gregexpr("(?<=stroke-dasharray: )[0-9.,]+", s, perl = TRUE)
    regmatches(s, m) <- lapply(regmatches(s, m), function(v) vapply(v, function(x) paste(as.numeric(strsplit(x, ",")[[1]]) * .75, collapse = ","), ""))
    writeLines(s, svg, useBytes = TRUE)
    if (nzchar(Sys.which("rsvg-convert"))) {
      system2("rsvg-convert", c("-d", "800", "-p", "800", shQuote(svg), "-o", shQuote(file.path(out, "reference.png"))))
    }
  }
}

# 标签 / 标题的同一性：表达式按语法树的写法比。画出来的图元里是 expression，键表里可能是 call，
# as.character 对两者给的不是同一串
recipe_text_of <- function(v) {
  if (is.expression(v)) v <- v[[1]]
  paste(if (is.language(v)) deparse(v) else as.character(v), collapse = "")
}

# 图例条目与系列对号用的键：就是显示文字；两个断点显示成一样的字时带上断点值，仍是两个系列
recipe_key_text <- function(labels, breaks) {
  text <- vapply(as.list(labels), function(v) if (!is.language(v) && anyNA(v)) NA_character_ else recipe_text_of(v), "")
  twice <- !is.na(text) & (duplicated(text) | duplicated(text, fromLast = TRUE))
  text[twice] <- paste0(text[twice], "\u001f", as.character(breaks)[twice])
  text
}
