# This child receives its paths from Tavotto. It runs in a disposable project
# with filesystem protection around the original project and its inputs.
args <- commandArgs(trailingOnly = TRUE)
request <- jsonlite::fromJSON(args[[1L]], simplifyVector = FALSE)
bridge <- new.env(parent = baseenv())
sys.source(request$bridge, envir = bridge)
adapter <- bridge$ggplot_adapter(request$adapter)
if (!is.null(request$loaded)) file.create(request$loaded)

if (identical(request$operation, "anchor")) {
  expressions <- parse(file = request$script, keep.source = TRUE, encoding = "UTF-8")
  binding <- as.name(request$object)
  definitions <- which(vapply(expressions, function(expression) {
    is.call(expression) && length(expression) == 3L &&
      (identical(expression[[1L]], as.name("<-")) || identical(expression[[1L]], as.name("="))) &&
      identical(expression[[2L]], binding)
  }, logical(1L)))
  # Tavotto's own adjustment blocks may sit between two assignments once the
  # user appends another step after them. Only a top-level `base::assign` to
  # this object between the block markers is skipped; anything else there was
  # written by hand and still counts.
  markers <- unlist(request$markers, use.names = FALSE)
  lines <- trimws(readLines(request$script, encoding = "UTF-8", warn = FALSE))
  # Only line numbers are taken from R's source references: its byte numbers
  # count the extra bytes of a multibyte character twice inside quotes and
  # backticks in a UTF-8 locale. Elements 7 and 8 are the physical lines;
  # 1 and 3 follow `#line` directives.
  lines_of <- function(index) as.integer(attr(expressions, "srcref")[[index]])[7:8]
  marked <- which(lines %in% markers)
  own <- vapply(seq_along(expressions), function(index) {
    expression <- expressions[[index]]
    if (!(is.call(expression) && length(expression) == 3L &&
          identical(expression[[1L]], quote(base::assign)) &&
          identical(expression[[2L]], request$object))) {
      return(FALSE)
    }
    position <- lines_of(index)
    before <- marked[marked < position[[1L]]]
    after <- marked[marked > position[[2L]]]
    length(before) && length(after) &&
      lines[[max(before)]] == markers[[1L]] && lines[[min(after)]] == markers[[2L]]
  }, logical(1L))
  between <- setdiff(
    if (length(definitions)) seq(min(definitions), max(definitions)), definitions
  )
  if (!length(definitions) || !all(own[between])) {
    stop("The selected plot needs a consecutive sequence of top-level assignments.")
  }
  # Place the edit after the last assignment without crossing unrelated
  # top-level expressions, such as a separate plot export.
  final <- definitions[[length(definitions)]]
  end <- lines_of(final)[[2L]]
  # Anything else that R runs on that line is a later top-level expression
  # starting there; a comment or a bare semicolon is not one.
  followed <- final < length(expressions) && lines_of(final + 1L)[[1L]] == end
  jsonlite::write_json(
    list(line = end, followed = followed, themes = as.list(adapter$ggplot_title_theme_names),
         tick_themes = as.list(adapter$ggplot_axis_tick_theme_names)),
    request$result, auto_unbox = TRUE
  )
} else if (identical(request$operation, "replay")) {
  if (length(request$fonts)) systemfonts::add_fonts(unlist(request$fonts, use.names = FALSE))
  frame <- unlist(request$frame_pt, use.names = FALSE)
  palettes <- jsonlite::fromJSON(request$palettes, simplifyVector = FALSE)
  plot <- bridge$ggplot_source_plot(request$script, request$object)
  captured <- adapter$capture_ggplot(plot, frame, palettes)
  edits <- list()
  for (patch in request$residual) edits[[patch$gid]][[patch$prop]] <- patch$value
  edits <- adapter$ggplot_font_edits(captured$state, edits)$edits
  measured <- NULL
  if (!is.null(request$png)) {
    measured <- adapter$preview_ggplot_png(captured$state, edits, request$png, request$width, TRUE)
  }
  if (!is.null(request$pdf)) adapter$export_ggplot_pdf(captured$state, edits, request$pdf)
  if (!is.null(request$svg)) {
    writeLines(adapter$render_ggplot(captured$state, edits), request$svg, useBytes = TRUE)
  }
  manifest <- adapter$ggplot_manifest(captured$state, request$stem, edits, measured)
  if (isTRUE(request$include_data_fingerprint)) {
    manifest$data_fingerprint <- adapter$ggplot_data_fingerprint(captured$state)
  }
  jsonlite::write_json(manifest, request$result, auto_unbox = TRUE, digits = NA, null = "null")
} else {
  stop("Invalid ggplot source replay.")
}
