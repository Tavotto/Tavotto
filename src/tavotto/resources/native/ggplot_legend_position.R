makeContext.tavottoLegendPosition <- function(x) {
  # Grid calls makeContext while still in the original gtable cell. Resolve
  # the absolute figure anchor against that cell on the actual output device.
  p <- x$tavotto_position
  frame <- grDevices::dev.size("in")
  origin <- grid::deviceLoc(grid::unit(0, "npc"), grid::unit(0, "npc"), valueOnly = TRUE)
  xy <- c(p[[1L]], 1 - p[[2L]]) * frame - c(origin$x, origin$y)
  if (any(!is.finite(xy))) stop("The native R legend position is outside the device range.")
  just <- x$vp$valid.just
  x$vp$x <- grid::unit(xy[[1L]], "in") + just[[1L]] * x$vp$width
  x$vp$y <- grid::unit(xy[[2L]], "in") + just[[2L]] * x$vp$height
  NextMethod()
}

registerS3method("makeContext", "tavottoLegendPosition", makeContext.tavottoLegendPosition,
                 envir = asNamespace("grid"))

ggplot_move_legend_box <- function(box, anchor) {
  box$tavotto_position <- anchor
  if (!inherits(box, "tavottoLegendPosition")) class(box) <- c("tavottoLegendPosition", class(box))
  box
}

ggplot_legend_box_titles <- function(box) {
  if (!inherits(box, "gtable") || !inherits(box$vp, "viewport") || box$vp$angle != 0) return(NULL)
  guides <- box$grobs[box$layout$name == "guides"]
  if (!length(guides) || !all(vapply(guides, inherits, logical(1L), "gtable"))) return(NULL)
  titles <- vapply(guides, function(guide) {
    slot <- which(guide$layout$name == "title")
    if (length(slot) != 1L) return(NA_character_)
    children <- guide$grobs[[slot]]$children
    if (length(children) != 1L || !inherits(children[[1L]], "text")) return(NA_character_)
    label <- children[[1L]]$label
    if (!is.character(label) || length(label) != 1L || is.na(label) || !nzchar(label)) {
      return(NA_character_)
    }
    label
  }, character(1L), USE.NAMES = FALSE)
  if (!anyNA(titles) && !anyDuplicated(titles)) titles
}

# Keep the original layout cell and move the box on the output device.
ggplot_with_legend_positions <- function(plot, recipes) {
  original <- plot$guides
  force(recipes)
  plot$guides <- ggplot_clone(original, build = function(self, ...) {
    trained <- ggplot2::ggproto_parent(original, self)$build(...)
    ggplot_clone(trained, assemble = function(self, ...) {
      boxes <- ggplot2::ggproto_parent(trained, self)$assemble(...)
      for (recipe in recipes) {
        box <- boxes[[recipe$side]]
        if (!identical(ggplot_legend_box_titles(box), recipe$titles)) {
          stop("Tavotto could not match the R legend box.")
        }
        boxes[[recipe$side]] <- ggplot_move_legend_box(box, recipe$anchor)
      }
      boxes
    })
  })
  plot
}

ggplot_legend_guide_index <- function(guides, title, labels) {
  if (!identical(names(guides$guides), names(guides$params))) return(NULL)
  candidates <- which(vapply(seq_along(guides$params), function(index) {
    params <- guides$params[[index]]
    identical(class(guides$guides[[index]])[[1L]], "GuideLegend") &&
      identical(params$title, title) && is.character(params$key$.label) &&
      length(params$key$.label) == length(labels) &&
      !anyDuplicated(params$key$.label) && setequal(params$key$.label, labels)
  }, logical(1L)))
  if (length(candidates) == 1L) candidates[[1L]]
}

ggplot_legend_columns <- function(params, ncol) {
  if (!is.numeric(ncol) || length(ncol) != 1L || !is.finite(ncol) ||
      ncol < 1 || ncol > .Machine$integer.max || ncol != floor(ncol)) {
    stop("The native R legend needs a positive integer column count.")
  }
  params$ncol <- as.integer(ncol)
  params$nrow <- NULL
  params
}

ggplot_with_legend_layout <- function(plot, recipes) {
  original <- plot$guides
  force(recipes)
  plot$guides <- ggplot_clone(original, build = function(self, ...) {
    trained <- ggplot2::ggproto_parent(original, self)$build(...)
    params <- trained$params
    guides <- trained$guides
    for (recipe in recipes) {
      index <- ggplot_legend_guide_index(trained, recipe$title, recipe$labels)
      if (is.null(index)) stop("Tavotto could not match the R legend layout.")
      params[[index]] <- ggplot_legend_layout_params(params[[index]], recipe$ncol)
      guides[[index]] <- ggplot_layout_legend_guide(
        guides[[index]], stats::setNames(recipe$cells, recipe$labels), recipe$spacing,
        entry_labels = ggplot_requested_legend_labels(recipe$labels, recipe$entry_order),
        entry_inks = recipe$entry_inks
      )
    }
    ggplot_clone(trained, params = params, guides = guides)
  })
  plot
}

ggplot_legend_orderable <- function(params) {
  key <- params$key
  is.data.frame(key) && nrow(key) > 1L && all(vapply(params$decor, function(decoration) {
    is.data.frame(decoration$data) && nrow(decoration$data) == nrow(key)
  }, logical(1L)))
}

ggplot_legend_order_rows <- function(count, order) {
  if (is.null(order)) return(seq_len(count))
  if (!all(vapply(order, function(value) {
    is.numeric(value) && length(value) == 1L && is.finite(value) && value == floor(value)
  }, logical(1L)))) stop("The native R legend order is invalid.")
  indices <- as.integer(unlist(order, use.names = FALSE))
  if (length(indices) != count || !setequal(indices, seq_len(count) - 1L)) {
    stop("The native R legend needs one position for every entry.")
  }
  indices + 1L
}

ggplot_requested_legend_labels <- function(labels, order) {
  if (!is.null(order)) labels[ggplot_legend_order_rows(length(labels), order)]
}

ggplot_reorder_drawn_legend <- function(params, labels) {
  # The outermost requested layout wins when a source already has an order.
  # Keep the original trained guide keys for the mapped data identities.
  if (is.null(labels) || isTRUE(params$tavotto_entry_order_applied)) return(params)
  key_labels <- params$key$.label
  if (!ggplot_legend_orderable(params) || anyDuplicated(key_labels) ||
      length(key_labels) != length(labels) || !setequal(key_labels, labels)) {
    stop("The native R legend order is unavailable.")
  }
  rows <- match(labels, key_labels)
  params$tavotto_entry_order_applied <- TRUE
  params$key <- params$key[rows, , drop = FALSE]
  params$decor <- lapply(params$decor, function(decoration) {
    decoration$data <- decoration$data[rows, , drop = FALSE]
    decoration
  })
  params
}

ggplot_legend_layout_params <- function(params, ncol) {
  if (is.null(ncol)) params else ggplot_legend_columns(params, ncol)
}

ggplot_legend_text_margin_pt <- function(elements) {
  margin <- elements$text$margin
  if (is.null(margin)) rep(0, 4L) else grid::convertUnit(margin, "bigpts", valueOnly = TRUE)
}

ggplot_legend_key_margin_side <- c(bottom = 1L, left = 2L, top = 3L, right = 4L)

ggplot_legend_spacing_values <- function(elements) {
  size <- elements$text$size
  if (!is_positive_ggplot_number(size)) return(list())
  em_cm <- size * 2.54 / 72
  side <- ggplot_legend_key_margin_side[[elements$text_position]]
  margin <- ggplot_legend_text_margin_pt(elements)
  padding <- elements$padding
  values <- list(
    handlelength = if (!isTRUE(elements$stretch_x)) elements$width_cm / em_cm,
    handletextpad = if (length(side) && length(margin) == 4L) margin[[side]] / size,
    labelspacing = if (length(elements$spacing_y)) elements$spacing_y / em_cm else 0,
    columnspacing = if (length(elements$spacing_x)) elements$spacing_x / em_cm else 0,
    borderpad = if (length(padding) == 4L && all(is.finite(padding)) &&
                    all(abs(padding - padding[[1L]]) < 1e-9)) padding[[1L]] / em_cm
  )
  Filter(function(value) is.numeric(value) && length(value) == 1L &&
    is.finite(value) && value >= 0, values)
}

ggplot_apply_legend_spacing <- function(elements, spacing) {
  if (!length(spacing)) return(elements)
  available <- ggplot_legend_spacing_values(elements)
  valid <- all(names(spacing) %in% names(available)) && all(vapply(spacing, function(value) {
    is.numeric(value) && length(value) == 1L && is.finite(value) && value >= 0
  }, logical(1L)))
  if (!valid) stop("The requested native R legend spacing is unavailable.")

  size <- elements$text$size
  cm <- lapply(spacing, function(value) value * size * 2.54 / 72)
  if (!is.null(cm$labelspacing)) elements$spacing_y <- cm$labelspacing
  if (!is.null(cm$columnspacing)) elements$spacing_x <- cm$columnspacing
  if (!is.null(cm$borderpad)) elements$padding <- rep(cm$borderpad, 4L)
  if (!is.null(cm$handlelength)) elements$width_cm <- cm$handlelength
  if (!is.null(spacing$handletextpad)) {
    pt <- ggplot_legend_text_margin_pt(elements)
    pt[[ggplot_legend_key_margin_side[[elements$text_position]]]] <- spacing$handletextpad * size
    elements$text$margin <- ggplot2::margin(pt[[1L]], pt[[2L]], pt[[3L]], pt[[4L]], unit = "bigpts")
  }
  elements
}

# Legend title / entry typography. Spacing is kept in the guide's own em units,
# so columns, gaps and key sizes scale with the text like a matplotlib legend.
ggplot_apply_legend_fonts <- function(elements, fonts, spacing) {
  base <- ggplot_legend_spacing_values(elements)
  for (part in c("text", "title")) {
    font <- fonts[[part]]
    if (is.null(font) || is.null(elements[[part]])) next
    elements[[part]] <- ggplot2::merge_element(do.call(ggplot2::element_text, font), elements[[part]])
  }
  ggplot_apply_legend_spacing(elements, utils::modifyList(base, as.list(spacing)))
}

ggplot_ink_legend_entries <- function(drawn, inks) {
  if (!length(inks)) return(drawn)
  # A guide can reorder keys or use several columns. Match the label actually drawn.
  slots <- which(grepl("^label-[0-9]+-[0-9]+$", drawn$layout$name))
  labels <- vapply(drawn$grobs[slots], function(grob) {
    if (length(grob$children) == 1L) {
      text <- grob$children[[1L]]
      if (inherits(text, "text") && is.character(text$label) && length(text$label) == 1L) {
        return(text$label)
      }
    }
    NA_character_
  }, character(1L))
  if (anyNA(labels) || anyDuplicated(labels) || !all(names(inks) %in% labels)) {
    stop("Tavotto could not match the drawn R legend entry.")
  }
  for (label in names(inks)) {
    slot <- slots[[match(label, labels)]]
    drawn$grobs[[slot]]$children[[1L]]$gp$col <- inks[[label]]
  }
  drawn
}

ggplot_layout_legend_guide <- function(guide, cells = NULL, spacing = NULL,
                                       measure = FALSE, entry_labels = NULL, fonts = NULL,
                                       entry_inks = NULL) {
  force(cells)
  force(fonts)
  force(spacing)
  force(entry_labels)
  force(entry_inks)
  measured <- NULL
  ggplot_clone(guide, override_elements = function(self, params, elements, theme) {
    elements <- ggplot2::ggproto_parent(guide, self)$override_elements(params, elements, theme)
    elements <- if (length(fonts)) {
      ggplot_apply_legend_fonts(elements, fonts, spacing)
    } else ggplot_apply_legend_spacing(elements, spacing)
    if (measure) measured <<- ggplot_legend_spacing_values(elements)
    elements
  }, draw = function(self, theme, position = NULL, direction = NULL, params = self$params) {
    params <- ggplot_reorder_drawn_legend(params, entry_labels)
    drawn <- ggplot2::ggproto_parent(guide, self)$draw(theme, position, direction, params)
    drawn <- ggplot_ink_legend_entries(drawn, entry_inks)
    if (length(cells)) attr(drawn, "tavotto_legend_entry_cells") <- cells
    if (measure) attr(drawn, "tavotto_legend_spacing") <- measured
    drawn
  })
}

ggplot_measure_legend_guides <- function(guides) {
  wrapped <- lapply(guides$guides, function(guide) {
    if (identical(class(guide)[[1L]], "GuideLegend")) {
      ggplot_layout_legend_guide(guide, measure = TRUE)
    } else guide
  })
  ggplot_clone(guides, guides = wrapped)
}
