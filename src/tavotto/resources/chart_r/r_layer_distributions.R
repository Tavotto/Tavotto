# Only update the trained rows of this distribution. A separately supplied
# outlier colour lives on the geom, so it stays independent of the outline.
tavotto_distribution <- function(plot, layer, groups, key, property, value, key_groups = groups) {
  force(groups); force(key); force(property); force(value); force(key_groups)
  if (property == "linewidth") value <- value / (ggplot2::.pt * 0.75)
  repaint <- function(old) {
    if (property != "fill" || !length(old)) return(value)
    # Preserve opacity embedded in a colour. An explicit alpha, if any, will
    # continue to override it at draw time, just as in the source plot.
    opacity <- grDevices::col2rgb(old, alpha = TRUE)[4L, ] / 255
    faded <- !is.na(old) & opacity < 1
    brush <- rep(value, length(old))
    if (any(faded)) brush[faded] <- scales::alpha(value, opacity[faded])
    brush
  }
  key_style <- list()
  key_visible <- TRUE
  if (!is.null(key)) draw_key <- plot$layers[[layer]]$geom$draw_key
  prepare <- function(item) {
    if (property == "visible") item <- tavotto_visibility(item)
    if (is.null(key)) return(item)
    previous <- item$geom$draw_key
    ggplot2::ggproto(NULL, item, geom = ggplot2::ggproto(NULL, item$geom,
      draw_key = function(data, params, size) {
        if (!isTRUE(data$.id == key)) return(previous(data, params, size))
        for (name in names(key_style)) data[[name]] <- key_style[[name]]
        # Keep an empty, identifiable rectangle when the last member is hidden.
        # The next cell may have the same fill and must never stand in for it.
        if (!key_visible) data$fill <- data$colour <- NA_character_
        draw_key(data, params, size)
      }))
  }
  tavotto_layer(plot, layer, function(data, original, built) {
    hit <- original$group %in% groups
    stopifnot(any(hit))
    if (property == "visible") {
      if (is.null(data$.tavotto_visible)) data$.tavotto_visible <- TRUE
      data$.tavotto_visible[hit] <- value
    } else {
      if (property == "linetype" && is.numeric(data$linetype))
        data$linetype <- c("blank", "solid", "44", "13", "1343", "73", "2262")[data$linetype + 1L]
      data[[property]][hit] <- repaint(data[[property]][hit])
    }
    if (!is.null(key)) {
      # The newest callback draws the key once, directly from the original
      # guide. A channel no longer shared by every member falls back to it.
      rows <- original$group %in% key_groups
      key_visible <<- is.null(data$.tavotto_visible) || any(data$.tavotto_visible[rows])
      agreed <- function(name) {
        x <- data[[name]][rows]
        length(unique(x)) == 1L && !identical(x, original[[name]][rows])
      }
      fields <- c("colour", "fill", "linewidth", "linetype")
      key_style <<- lapply(data[Filter(agreed, fields)], function(x) x[which(rows)[1L]])
    }
    data
  }, prepare)
}
