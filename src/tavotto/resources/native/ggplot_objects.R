is_positive_ggplot_number <- function(value) {
  is.numeric(value) && length(value) == 1L && is.finite(value) && value > 0
}

ggplot_line_types <- c("-" = "solid", "--" = "dashed", ":" = "dotted", "-." = "dotdash")

# One grid stroke conversion for native edits and generated R code.
ggplot_lwd_pt <- 72 / 96

ggplot_clone <- function(parent, ...) {
  force(parent)
  ggplot2::ggproto(NULL, parent, ...)
}

ggplot_facet_adjust <- function(plot, kind, recipes, install) {
  original <- plot$facet$tavotto_facet_base %||% plot$facet
  adjustments <- plot$facet$tavotto_facet_adjustments %||% list()
  previous <- adjustments[[kind]]$recipes
  if (kind == "tick_labels" && length(original$tavotto_tick_recipes)) {
    previous <- c(original$tavotto_tick_recipes, previous)
    original <- original$tavotto_tick_base
  }
  adjustments[[kind]] <- list(recipes = c(previous, recipes), install = install)
  facet <- original
  for (adjustment in adjustments) facet <- adjustment$install(facet, adjustment$recipes)
  plot$facet <- ggplot_clone(facet, tavotto_facet_base = original,
                             tavotto_facet_adjustments = adjustments)
  plot
}

ggplot_facet_cell <- function(cells, owner) {
  if (is.null(owner)) return(if (nrow(cells) == 1L) 1L)
  if (!length(owner) || !all(names(owner) %in% names(cells))) return(NULL)
  match <- which(vapply(seq_len(nrow(cells)), function(row) {
    identical(lapply(cells[row, names(owner), drop = FALSE], as.character), owner)
  }, logical(1L)))
  if (length(match) == 1L) match
}

ggplot_facet_group_id <- function(cells, axis, owner) {
  row <- ggplot_facet_cell(cells, owner)
  if (!is.null(row)) cells[[paste0("SCALE_", toupper(axis))]][[row]]
}

ggplot_facet_panel_slots <- function(table, cells) {
  match(paste("panel", cells$COL, cells$ROW, sep = "-"), table$layout$name)
}

ggplot_stock_panel_facet <- function(facet) {
  base <- facet$tavotto_facet_base %||% facet$tavotto_tick_base %||% facet
  kind <- class(base)[[1L]]
  if (!kind %in% c("FacetNull", "FacetWrap", "FacetGrid")) return(FALSE)
  identical(as.list(base)$draw_panels, as.list(getExportedValue("ggplot2", kind))$draw_panels)
}

ggplot_layer_part <- function(grob, path) {
  for (i in path) grob <- grob$children[[i]]
  grob
}

ggplot_replace_layer_part <- function(grob, path, part) {
  if (!length(path)) return(part)
  i <- path[[1L]]
  grob$children[[i]] <- ggplot_replace_layer_part(grob$children[[i]], path[-1L], part)
  grob
}

ggplot_part_order <- function(grob, path) {
  order <- 0
  scale <- 1
  for (i in path) {
    scale <- scale / (length(grob$children) + 1)
    order <- order + i * scale
    grob <- grob$children[[i]]
  }
  order
}


# The data group stays the same when its computed positions are reprojected.
ggplot_stat_geometry_kinds <- c("GeomBoxplot", "GeomViolin")

ggplot_stat_member_labels <- function(rows) {
  paste(as.character(rows$PANEL), rows$group, sep = "/")
}

ggplot_stat_member_keys <- function(rows, kind) {
  labels <- ggplot_stat_member_labels(rows)
  captured <- attr(rows, "tavotto_stat_member_keys", exact = TRUE)
  if (!is.null(captured)) return(unname(captured[labels]))
  axes <- c("group", "flipped_aes", "x", "y", "xmin", "xmax", "ymin", "ymax")
  if (kind == "GeomBoxplot") {
    fields <- c(axes, "lower", "middle", "upper", "xlower", "xmiddle", "xupper",
                "notchlower", "notchupper", "outliers")
    groups <- as.list(seq_len(nrow(rows)))
  } else {
    fields <- c(axes, "violinwidth", "density", "quantile")
    groups <- split(seq_len(nrow(rows)), list(rows$PANEL, rows$group), drop = TRUE)
  }
  fields <- intersect(fields, names(rows))
  result <- character(nrow(rows))
  for (group in groups) result[group] <- rlang::hash(lapply(rows[group, fields, drop = FALSE], unname))
  result
}
