# Both an owned Rscript launch and a caller's current R console share the
# same captured figure and authenticated command loop.
# A failure the desktop can explain in the user's language: a stable code plus
# params, with the English message kept as the fallback for older front ends.
ggplot_user_error <- function(code, message, params = list()) {
  structure(class = c("tavotto_r_error", "error", "condition"),
            list(message = message, call = NULL, code = code, params = params))
}

# Report every missing runtime package at once, so a new machine needs one
# install round instead of one per package.
ggplot_missing_packages <- function(packages = c("ggplot2", "svglite", "jsonlite")) {
  packages[!vapply(packages, requireNamespace, logical(1L), quietly = TRUE)]
}

ggplot_adapter <- function(path) {
  missing <- ggplot_missing_packages()
  if (length(missing)) {
    stop(ggplot_user_error("r_packages_missing",
                           paste("The selected R needs these packages:", paste(missing, collapse = ", ")),
                           list(packages = paste(missing, collapse = ", "))))
  }
  adapter <- new.env(parent = baseenv())
  sys.source(path, envir = adapter)
  native <- dirname(path)
  for (resource in c("ggplot_objects.R", "ggplot_pigment.R", "ggplot_aesthetic_observation.R", "ggplot_colour_mapping.R",
                     "ggplot_colourbar_layout.R", "ggplot_colour_scale.R",
                     "ggplot_guide_order.R", "ggplot_layer_order.R", "ggplot_point_style.R", "ggplot_points.R",
                     "ggplot_bar_geometry.R", "ggplot_bar_hatching.R", "ggplot_interval_geometry.R", "ggplot_curve_style.R", "ggplot_bars.R",
                     "ggplot_ribbon_geometry.R", "ggplot_ribbons.R", "ggplot_polygon_paint.R", "ggplot_boxplot.R",
                     "ggplot_violin.R", "ggplot_raster_geometry.R", "ggplot_transforms.R",
                     "ggplot_axis_projection.R", "ggplot_axes.R", "ggplot_frame_geometry.R", "ggplot_frame.R", "ggplot_panel_theme_geometry.R",
                     "ggplot_title_text.R", "ggplot_data_label_source.R", "ggplot_data_labels.R", "ggplot_legend_position.R", "ggplot_tick_source.R", "ggplot_tick_labels.R", "ggplot_tick_locators.R", "ggplot_minor_ticks.R")) {
    sys.source(file.path(native, resource), envir = adapter)
  }
  adapter$ggplot_bar_hatch_catalog <- jsonlite::fromJSON(
    file.path(native, "hatch_tiles.json"), simplifyVector = FALSE
  )
  adapter
}

ggplot_source_plot <- function(path, object_name, before_run = function() NULL) {
  user <- new.env(parent = globalenv())
  program <- parse(file = path, keep.source = TRUE, encoding = "UTF-8")
  before_run()
  eval(program, envir = user)
  if (identical(object_name, "last_plot()")) {
    # No variable holds the plot: the script only printed or saved it.
    plot <- ggplot2::last_plot()
    if (is.null(plot)) {
      stop(ggplot_user_error("r_no_plot_drawn", "The script did not draw a ggplot."))
    }
    return(plot)
  }
  if (!exists(object_name, envir = user, inherits = FALSE)) {
    stop(ggplot_user_error("r_object_absent", "The named ggplot object is absent.",
                           list(object = object_name)))
  }
  get(object_name, envir = user, inherits = FALSE)
}

# Watch the page size of every plot the script saves itself. grid calls this
# hook with the device already open, so ggsave(), pdf() and png(), literal or
# computed sizes all look the same. A plot that is only printed goes to
# Rplots.pdf (or no device yet) at the pdf.options() size, which nobody chose
# for this figure: not recorded. An Rplots.pdf of any other size was.
ggplot_watch_saved_sizes <- function() {
  saved <- list()
  previous <- getHook("before.grid.newpage")
  default_size <- function() {
    options <- grDevices::pdf.options()
    c(options$width, options$height)
  }
  # The script may change pdf.options() after the device is already open.
  initial <- default_size()
  unchosen <- function(device) {
    if (!identical(basename(as.character(attr(device, "filepath"))), "Rplots.pdf")) return(FALSE)
    size <- grDevices::dev.size("in")
    any(vapply(list(initial, default_size()),
               function(one) isTRUE(all(abs(size - one) < 0.01)), logical(1L)))
  }
  watch <- function(...) {
    tryCatch({
      device <- .Device
      if (identical(as.character(device), "null device") || unchosen(device)) return()
      plot <- NULL
      for (frame in rev(sys.frames())) {
        for (name in c("x", "plot")) {
          if (!exists(name, envir = frame, inherits = FALSE)) next
          value <- tryCatch(get(name, envir = frame, inherits = FALSE), error = function(error) NULL)
          if (inherits(value, "ggplot")) plot <- value
          if (!is.null(plot)) break
        }
        if (!is.null(plot)) break
      }
      if (!is.null(plot)) {
        saved[[length(saved) + 1L]] <<- list(plot = plot, frame_pt = grDevices::dev.size("in") * 72)
      }
    }, error = function(error) NULL)
  }
  setHook("before.grid.newpage", watch, "append")
  list(
    stop = function() setHook("before.grid.newpage", previous, "replace"),
    # The last save of this very plot; else the one size every save shares.
    # Several sizes and no match: NULL, the caller keeps its default.
    frame_for = function(plot) {
      usable <- Filter(function(one) {
        length(one$frame_pt) == 2L && all(is.finite(one$frame_pt)) &&
          all(one$frame_pt >= 14) && all(one$frame_pt <= 3600)
      }, saved)
      if (!length(usable)) return(NULL)
      own <- Filter(function(one) identical(one$plot, plot), usable)
      if (length(own)) return(own[[length(own)]]$frame_pt)
      sizes <- unique(lapply(usable, function(one) round(one$frame_pt, 1)))
      if (length(sizes) == 1L) usable[[1L]]$frame_pt
    }
  )
}

ggplot_serve <- function(spec, token, plot_for) {
  if (!is.character(token) || length(token) != 1L || !grepl("^[A-Za-z0-9_-]+$", token) ||
      !identical(spec$host, "127.0.0.1")) stop("Invalid native R connection.")
  control <- socketConnection(spec$host, as.integer(spec$port),
                              blocking = TRUE, open = "r+", timeout = 3600)
  on.exit(close(control))
  send_raw <- function(text) {
    writeLines(text, control, useBytes = TRUE)
    flush(control)
  }
  language_version <- paste(R.version$major, R.version$minor, sep = ".")
  if (spec$console) {
    rscript <- file.path(R.home("bin"), if (.Platform$OS.type == "windows") "Rscript.exe" else "Rscript")
    hello <- list(bridge_hello = 1L, protocol_version = 1L, token = token, pid = Sys.getpid(),
                  language_version = language_version,
                  interpreter = normalizePath(rscript, winslash = "/", mustWork = TRUE))
    replay <- c(hello, list(cwd = getwd(), libraries = as.list(.libPaths())))
    message <- jsonlite::toJSON(replay, auto_unbox = TRUE)
    if (nchar(message, type = "bytes") >= (spec$hello_limit %||% 0L)) {
      message <- jsonlite::toJSON(hello, auto_unbox = TRUE)
    }
    send_raw(message)
    rm(hello, replay, message)
  } else {
    send_raw(sprintf('{"bridge_hello":1,"protocol_version":1,"token":"%s","pid":%d,"language_version":"%s"}',
                     token, Sys.getpid(), language_version))
  }
  rm(token)
  fail_before_json <- function(message, code, packages = NULL) {
    # Only fixed messages and CRAN package names call this path, before
    # jsonlite is available, so none of them needs JSON escaping.
    ack <- readLines(control, n = 1L, warn = FALSE)
    if (length(ack)) {
      params <- if (is.null(packages)) "{}" else sprintf('{"packages":"%s"}', packages)
      send_raw(sprintf(paste0('{"bridge_event":"exit","code":1,"figures":0,',
                              '"script_error":{"message":"%s","code":"%s","params":%s}}'),
                       message, code, params))
    }
    1L
  }
  # Apply the user-selected package library to this child before loading any
  # namespace, including jsonlite. Keep the existing interpreter defaults as
  # fallback and leave the caller's library and startup files untouched.
  if (!is.null(spec$library)) {
    lib <- tryCatch(normalizePath(spec$library, winslash = "/", mustWork = TRUE),
                    error = function(error) NULL)
    if (!is.null(lib)) .libPaths(c(lib, .libPaths()))
    if (!identical(.libPaths()[[1L]], lib)) {
      return(fail_before_json("The selected R package library is unavailable.", "r_library_unavailable"))
    }
  }
  if (!requireNamespace("jsonlite", quietly = TRUE)) {
    missing <- paste(ggplot_missing_packages(), collapse = ", ")
    return(fail_before_json(paste("The selected R needs these packages:", missing),
                            "r_packages_missing", missing))
  }
  send <- function(frame) {
    send_raw(jsonlite::toJSON(frame, auto_unbox = TRUE, null = "null", digits = NA))
  }
  receive <- function() {
    line <- readLines(control, n = 1L, warn = FALSE, encoding = "UTF-8")
    if (length(line) == 0L) return(NULL)
    jsonlite::fromJSON(line, simplifyVector = FALSE)
  }
  ack <- receive()
  if (!isTRUE(ack$ok) || !identical(ack$bridge_hello, 1L)) {
    stop("Tavotto could not authenticate this R session.")
  }

  script_warning <- NULL
  captured <- tryCatch({
    adapter <- ggplot_adapter(spec$adapter)
    native <- dirname(spec$adapter)
    palettes <- jsonlite::fromJSON(file.path(dirname(native), "color_palettes.json"), simplifyVector = FALSE)
    probe <- file.path(spec$out_dir, "cairo-device-check.pdf")
    previous <- grDevices::dev.cur()
    # An R that cannot open Cairo PDF (on macOS usually XQuartz is missing) is an R setup
    # problem, not the script's: give it a stable code so AI repair is offered.
    device <- tryCatch(adapter$open_ggplot_pdf(spec$frame_pt, probe), error = function(error) {
      stop(ggplot_user_error("r_cairo_unavailable", conditionMessage(error)))
    })
    adapter$close_ggplot_device(device, previous)
    unlink(probe)
    start_execution <- function() {
      send(list(bridge_event = "execution_started", execution_id = spec$execution,
                script = spec$relative_script))
    }
    # Record without muffling: R still prints the script's warnings as usual.
    watch <- if (isTRUE(spec$frame_auto)) ggplot_watch_saved_sizes()
    plot <- tryCatch(
      withCallingHandlers(plot_for(start_execution),
                          warning = function(warning) script_warning <<- warning),
      finally = if (!is.null(watch)) watch$stop()
    )
    saved_frame <- if (!is.null(watch)) watch$frame_for(plot)
    if (!is.null(saved_frame)) spec$frame_pt <- saved_frame
    adapter$capture_ggplot(plot, spec$frame_pt, palettes)
  }, error = function(error) {
    message <- conditionMessage(error)
    # R leaves the file name to a warning from the same call. Match R's own
    # translated text: other errors can share a call with an unrelated warning.
    if (identical(message, gettext("cannot open the connection", domain = "R")) &&
        !is.null(script_warning) &&
        identical(conditionCall(script_warning), conditionCall(error))) {
      message <- paste0(message, ": ", conditionMessage(script_warning))
    }
    script_error <- list(message = substr(message, 1L, 2000L))
    if (inherits(error, "tavotto_r_error")) {
      script_error$code <- error$code
      script_error$params <- error$params
    } else if (inherits(error, "packageNotFoundError") && is.character(error$package)) {
      # library(missing) in the user's script: name the package to install.
      script_error$code <- "r_package_missing"
      script_error$params <- list(package = error$package[[1L]])
    }
    send(list(bridge_event = "exit", code = 1L, figures = 0L, script_error = script_error,
              # The parent works out from this which file is missing (ADR 0259).
              failure = list(report = substr(message, 1L, 8000L), cwd = getwd(),
                             writing = any(grepl("\"[wa][bt+]*\"", deparse(conditionCall(error)))))))
    NULL
  })
  if (is.null(captured)) return(1L)
  send(list(bridge_event = "barrier", reason = "script_end", stems = list(spec$stem),
            frame_pt = as.list(spec$frame_pt)))

  font_notes <- character()
  edits_from <- function(request) {
    if (!identical(request$stem, spec$stem)) stop("Unknown ggplot object.")
    patches <- request$payload$patches
    if (!is.list(patches)) stop("Expected a full list of plot patches.")
    edits <- list()
    for (patch in patches) {
      if (!is.list(patch) ||
          !identical(sort(setdiff(names(patch), "identity")), c("gid", "prop", "value")) ||
          !is.character(patch$gid) || length(patch$gid) != 1L ||
          is.na(patch$gid) || !nzchar(patch$gid) ||
          !is.character(patch$prop) || length(patch$prop) != 1L ||
          is.na(patch$prop) || !nzchar(patch$prop) ||
          (!is.character(patch$value) && !is.numeric(patch$value) &&
           !(patch$prop %in% c("loc_frac", "position", "xlim", "ylim", "major_values", "entry_order") && is.list(patch$value)) &&
           !(patch$prop %in% c("invert_x", "invert_y", "grid_x", "grid_y", "minor_visible", "visible", "outline_visible",
                               adapter$ggplot_frame_visibility, adapter$ggplot_tick_side_keys) &&
             is.logical(patch$value)))) {
        stop("Invalid native R edit.")
      }
      edits[[patch$gid]][[patch$prop]] <- patch$value
    }
    sanitized <- adapter$ggplot_font_edits(captured$state, edits)
    font_notes <<- sanitized$unavailable
    sanitized$edits
  }

  font_warnings <- function() as.list(sprintf("native_font_unavailable: %s", font_notes))

  repeat {
    request <- receive()
    if (is.null(request)) return(0L)
    if (!identical(request$protocol_version, 1L) || !is.character(request$request_id)) {
      stop("Invalid native worker envelope.")
    }
    if (request$cmd %in% c("terminate", "shutdown")) return(0L)
    envelope <- request[c("protocol_version", "request_id", "worker_generation",
                          "render_revision")]
    if (request$cmd %in% c("preview_png_existing", "render_existing", "export_existing")) {
      if (!identical(request$payload$expected_execution_id, spec$execution)) {
        answer <- list(ok = FALSE, error = list(code = "svg_source_unavailable",
                       message = "The R capture belongs to a different execution."))
        send(c(envelope, list(execution_id = spec$execution), answer))
        next
      }
      request$cmd <- sub("_existing$", "", request$cmd)
    }
    answer <- tryCatch(
      switch(request$cmd,
        build = list(ok = TRUE, stems = stats::setNames(list(list()), spec$stem),
                     svg = captured$svg, source = "ggplot2",
                     manifest = adapter$ggplot_manifest(captured$state, spec$stem),
                     ggplot2 = as.character(utils::packageVersion("ggplot2"))),
        render = {
          edits <- edits_from(request)
          result <- list(ok = TRUE, svg = adapter$render_ggplot(captured$state, edits),
                         manifest = adapter$ggplot_manifest(captured$state, spec$stem, edits))
          if (length(font_notes)) result$warnings <- font_warnings()
          if (isTRUE(request$payload$include_fonts)) {
            result$fonts <- as.list(unique(systemfonts::system_fonts()$path))
          }
          result
        },
        preview_png = {
          edits <- edits_from(request)
          payload <- request$payload
          paired <- isTRUE(payload$with_manifest)
          if (paired) {
            path <- tempfile(pattern = "preview-", tmpdir = spec$out_dir, fileext = ".png")
          } else {
            tag <- payload$tag
            if (!is.character(tag) || length(tag) != 1L || is.na(tag) ||
                !grepl("^[A-Za-z0-9_-]+$", tag)) stop("Invalid native R preview tag.")
            path <- file.path(spec$out_dir, paste0(spec$stem, "__", tag, ".png"))
          }
          tryCatch({
            measured <- adapter$preview_ggplot_png(captured$state, edits, path, payload$width, paired)
            if (paired) {
              list(ok = TRUE, png = jsonlite::base64_enc(readBin(path, "raw", file.info(path)$size)),
                   manifest = adapter$ggplot_manifest(captured$state, spec$stem, edits, measured))
            } else {
              list(ok = TRUE, path = path)
            }
          }, finally = if (paired) unlink(path))
        },
        export = {
          edits <- edits_from(request)
          payload <- request$payload
          if (!identical(payload$format, "pdf") || !is.character(payload$path)) {
            stop("The ggplot adapter exports a PDF with an optional SVG companion.")
          }
          adapter$export_ggplot_pdf(captured$state, edits, payload$path)
          companion <- NULL
          if (!is.null(payload$svg_path)) {
            companion <- adapter$render_ggplot(captured$state, edits)
          }
          result <- list(ok = TRUE, path = payload$path, svg_companion = companion)
          # The PDF is drawn without the unavailable face: say so, as render does.
          if (length(font_notes)) result$warnings <- font_warnings()
          result
        },
        capture_data_fingerprint = {
          if (!isTRUE(spec$console) || !identical(request$stem, spec$stem)) {
            stop("The current R object cannot supply capture data.")
          }
          list(ok = TRUE, data_fingerprint = adapter$ggplot_data_fingerprint(captured$state))
        },
        continue = list(ok = TRUE, released = TRUE),
        list(ok = FALSE, error = list(code = "unknown_cmd", message = "Unsupported R operation."))
      ),
      error = function(error) {
        list(ok = FALSE, error = list(code = "bad_request", message = conditionMessage(error)))
      }
    )
    send(c(envelope, list(execution_id = spec$execution), answer))
    if (identical(request$cmd, "continue")) break
  }
  send(list(bridge_event = "exit", code = 0L, figures = 1L))
  0L
}

tavotto_attach <- function(plot, offer_path) {
  # The console stays in the current process, with its libraries,
  # working directory and graphics devices. All plotting is scoped.
  if (!file.exists(offer_path)) stop("This Tavotto connection command was used or has expired.")
  offer <- jsonlite::fromJSON(offer_path)
  if (!isTRUE(offer$spec$console)) stop("Invalid Tavotto console invitation.")
  offer$spec$library <- NULL
  status <- ggplot_serve(offer$spec, offer$token, function(start_execution) {
    start_execution()
    plot
  })
  if (status != 0L) stop("Tavotto could not capture the current ggplot object.")
  invisible(TRUE)
}

main <- function() {
  args <- commandArgs(trailingOnly = TRUE)
  token <- Sys.getenv("TAVOTTO_BRIDGE_TOKEN")
  Sys.unsetenv("TAVOTTO_BRIDGE_TOKEN")
  if (!length(args) %in% 12:13) stop("Invalid owned R launch.")
  spec <- list(console = FALSE, frame_pt = as.numeric(args[3:4]), host = args[[5L]],
               port = args[[6L]], adapter = args[[7L]], stem = args[[8L]],
               execution = args[[9L]], relative_script = args[[10L]], out_dir = args[[11L]],
               frame_auto = identical(args[[12L]], "auto"),
               library = if (length(args) == 13L) args[[13L]])
  status <- ggplot_serve(spec, token, function(start_execution) {
    ggplot_source_plot(args[[1L]], args[[2L]], start_execution)
  })
  if (status != 0L) quit(status = status)
}

if (sys.nframe() == 0L) main()
