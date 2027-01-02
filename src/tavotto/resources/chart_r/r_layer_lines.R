# Change this series and only its own contribution to a shared legend key.
# Keep the grouping, trained scales, and data of all the other layers intact.
tavotto_trace <- function(plot, layer, groups, key, property, value, solid_fill, rows = NULL, guide = NULL) {
  force(groups); force(key); force(property); force(value); force(solid_fill); force(rows); force(guide)
  apply_style <- function(data, hit) {
    if (property == "visible") {
      if (is.null(data$.tavotto_visible)) data$.tavotto_visible <- TRUE
      data$.tavotto_visible[hit] <- value
      return(data)
    }
    # alpha(NA, .5) is still missing, but alpha("#FFFFFF00", .5) is visible.
    # With no outline, keep the face's effective alpha until it is edited.
    if (property %in% c("fill", "alpha") && !is.null(data$shape)) {
      empty <- which(is.na(data$fill[hit]) & data$stroke[hit] == 0 &
                     ggplot2:::translate_shape_string(data$shape[hit]) %in% 21:25)
      if (length(empty)) {
        data$fill[hit][empty] <- "transparent"
        data$alpha[hit][empty] <- 0
      }
    }
    if (property %in% c("colour", "fill")) {
      old <- data[[property]][hit]
      opacity <- grDevices::col2rgb(old, alpha = TRUE)[4L, ] / 255
      if (property == "fill" && any(opacity == 0)) {
        empty <- opacity == 0 & data$stroke[hit] > 0
        opacity[empty] <- grDevices::col2rgb(data$colour[hit][empty], alpha = TRUE)[4L, ] / 255
      }
      # Preserve the requested RGB spelling for opaque colours. alpha() can
      # append FF to a scalar even when it omits that suffix on a vector.
      ink <- rep(value, length(opacity))
      faded <- opacity < 1
      if (any(faded)) ink[faded] <- scales::alpha(value, opacity[faded])
      data[[property]][hit] <- ink
    } else if (property == "size") {
      pen <- data$stroke[hit] * ggplot2::.stroke / 2
      data$size[hit] <- (value / 0.75 - pen) / ggplot2::.pt
    } else if (property == "linewidth") {
      data$linewidth[hit] <- value / (0.75 * ggplot2::.pt)
    } else if (property == "alpha" && !is.null(data$shape)) {
      # A global alpha replaces even a zero alpha byte. Keep an empty face
      # empty and apply opacity to the fill alone when the edge has no ink.
      symbols <- ggplot2:::translate_shape_string(data$shape[hit])
      i <- which(hit)[symbols %in% 21:25 & data$stroke[hit] > 0]
      before <- data$alpha[i]
      data$alpha[hit] <- value
      if (length(i)) {
        before[before == 0] <- NA_real_
        painted <- function(ink) grDevices::col2rgb(ink, alpha = TRUE)[4L, ] > 0
        if (value == 0) {
          for (name in c("colour", "fill")) {
            ink <- data[[name]][i]
            keep <- !is.na(before) & !painted(ink)
            if (any(keep)) data[[name]][i[keep]] <- scales::alpha(ink[keep], before[keep])
          }
        } else {
          outlined <- painted(scales::alpha(data$colour[i], before))
          face <- scales::alpha(data$fill[i], before)
          data$fill[i[outlined & !painted(face)]] <- NA_character_
          if (any(!outlined)) {
            face[is.na(face)] <- "transparent"
            data$fill[i[!outlined]] <- scales::alpha(face[!outlined], value)
            data$alpha[i[!outlined]] <- NA_real_
          }
        }
      }
    } else {
      if (property == "shape") data$shape <- ggplot2:::translate_shape_string(data$shape)
      if (property == "linetype" && is.numeric(data$linetype))
        data$linetype <- c("blank", "solid", "44", "13", "1343", "73", "2262")[data$linetype + 1L]
      data[[property]][hit] <- value
    }
    if (solid_fill) data$fill[hit] <- data$colour[hit]
    data
  }
  key_style <- list()
  key_visible <- TRUE
  if (!is.null(key)) draw_key <- plot$layers[[layer]]$geom$draw_key
  prepare <- function(item) {
    if (property == "visible") item <- tavotto_visibility(item)
    if (is.null(key) || !is.null(guide)) return(item)
    previous <- item$geom$draw_key
    ggplot2::ggproto(NULL, item, geom = ggplot2::ggproto(NULL, item$geom,
      draw_key = function(data, params, size) {
        if (!isTRUE(data$.id == key)) return(previous(data, params, size))
        if (!key_visible) return(grid::nullGrob())
        for (name in names(key_style)) data[[name]] <- key_style[[name]]
        draw_key(data, params, size)
      }))
  }
  paint <- function(data, original, built) {
    hit <- original$group %in% groups
    if (!is.null(rows)) hit <- hit & seq_len(nrow(original)) %in% rows
    stopifnot(any(hit))
    data <- apply_style(data, hit)
    if (!is.null(guide)) {
      # Separate guides reuse .id: write to the trained colour or symbol
      # table only. Their other channels deliberately keep the proxy style.
      guides <- built$plot$guides
      decor <- guides$params[[guide]]$decor
      stopifnot(length(decor) == 1L, sum(decor[[1L]]$data$.id == key) == 1L)
      sample <- decor[[1L]]$data
      guides$params[[guide]]$decor[[1L]]$data <- apply_style(sample, sample$.id == key)
    } else if (!is.null(key)) {
      # Data edits run oldest first, nested key callbacks newest first. Use the
      # cumulative edits for this key and keep the guide's other aesthetics.
      fields <- intersect(names(data), c("colour", "fill", "alpha", "size", "shape", "linewidth", "linetype"))
      changed <- fields[!vapply(fields, function(n) identical(data[[n]][hit], original[[n]][hit]), TRUE)]
      first <- which(hit)[1L]
      key_visible <<- !isFALSE(data$.tavotto_visible[first])
      key_style <<- lapply(data[changed], function(x) x[first])
    }
    data
  }
  tavotto_layer(plot, layer, paint, prepare)
}
