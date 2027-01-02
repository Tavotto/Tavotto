# GeomSmooth deliberately clears alpha on the fitted path. The pen therefore
# carries its own alpha byte, while the ribbon uses the alpha aesthetic.
tavotto_band <- function(plot, layer, groups, key, pen, property, value, row = NULL) {
  force(groups); force(key); force(pen); force(property); force(value)
  force(row)
  key_style <- list()
  if (!is.null(key)) {
    draw_key <- plot$layers[[layer]]$geom$draw_key
    fitted <- inherits(plot$layers[[layer]]$geom, "GeomSmooth")
  }
  prepare <- function(item) {
    if (is.null(key)) return(item)
    previous <- item$geom$draw_key
    ggplot2::ggproto(NULL, item, geom = ggplot2::ggproto(NULL, item$geom,
      draw_key = function(data, params, size) {
        if (!isTRUE(data$.id == key)) return(previous(data, params, size))
        for (name in names(key_style)) data[[name]] <- key_style[[name]]
        glyph <- draw_key(data, params, size)
        if (fitted && !is.null(key_style$colour)) {
          # draw_key_smooth resets alpha to one on its path. The fitted
          # line itself keeps the RGBA pen, independent of the ribbon.
          at <- length(glyph$children)
          if (at && inherits(glyph$children[[at]], "segments"))
            glyph$children[[at]]$gp$col <- key_style$colour
        }
        glyph
      }))
  }
  paint <- function(data, original, built) {
    hit <- if (is.null(row)) original$group %in% groups else seq_len(nrow(original)) == row
    stopifnot(any(hit))
    state <- attr(data, "tavotto_band")
    if (is.null(state)) {
      visible <- rep(TRUE, nrow(data))
      state <- list(alpha = data$alpha, colour = data$colour, brush = visible, pen = visible)
    }
    if (property == "visible") {
      part <- if (pen) "pen" else "brush"
      state[[part]][hit] <- value
    } else if (property == "alpha") {
      if (pen) state$colour[hit] <- scales::alpha(state$colour[hit], value)
      else state$alpha[hit] <- value
    } else if (property %in% c("color", "facecolor")) {
      old <- if (pen) state$colour[hit] else data$fill[hit]
      opacity <- grDevices::col2rgb(old, alpha = TRUE)[4L, ] / 255
      faded <- !is.na(old) & opacity < 1
      ink <- rep(value, length(old))
      if (any(faded)) ink[faded] <- scales::alpha(value, opacity[faded])
      if (pen) state$colour[hit] <- ink else data$fill[hit] <- ink
    } else if (property == "linewidth") {
      data$linewidth[hit] <- value / (ggplot2::.pt * 0.75)
    } else if (property == "linestyle") {
      if (is.numeric(data$linetype))
        data$linetype <- c("blank", "solid", "44", "13", "1343", "73", "2262")[data$linetype + 1L]
      data$linetype[hit] <- value
    }
    # Hide without losing the pen or brush needed to show it again in a copy.
    attr(data, "tavotto_band") <- state
    data$alpha <- state$alpha
    data$colour <- state$colour
    data$alpha[!state$brush] <- 0
    if (any(!state$pen)) data$colour[!state$pen] <- scales::alpha(data$colour[!state$pen], 0)
    if (!is.null(key)) {
      fields <- intersect(names(data), c("colour", "fill", "alpha", "linewidth", "linetype"))
      first <- which(hit)[1L]
      # A merged guide can supply a fill of its own for a hollow layer.
      if ("fill" %in% fields && is.na(original$fill[first]) && is.na(data$fill[first]))
        fields <- setdiff(fields, "fill")
      key_style <<- lapply(data[fields], function(x) x[first])
    }
    data
  }
  tavotto_layer(plot, layer, paint, prepare)
}
