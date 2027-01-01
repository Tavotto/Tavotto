# Replay the captured positions before training the final scales. Preserve
# both unadjusted columns for data checks when the copy is opened again.
tavotto_positions <- function(plot, layer, x, y, advance = TRUE) {
  force(x); force(y); force(advance)
  original <- plot$layers[[layer]]
  position <- ggplot2::ggproto(NULL, ggplot2::position_identity(),
    # A default jitter chooses one integer seed here. A fixed seed leaves
    # the script's stream unchanged. A NULL seed uses the stream directly.
    setup_params = function(data) {
      if (advance || inherits(original$position, "PositionJitterdodge"))
        original$position$setup_params(data) else list()
    },
    compute_layer = function(data, params, layout) {
      if (nrow(data) != length(x) || nrow(data) != length(y))
        stop(errorCondition("散点数据行数已改变，请重新打开原脚本。", class = "tavotto_jitter_rows"))
      # Reopening a copy puts an identity position around the original one.
      # Its setup still forwards the original slot width and jitter settings.
      dodged <- "dodge.width" %in% names(params)
      if (advance && is.null(params$seed)) {
        # Preserve the next plot's random numbers, without recomputing a
        # single position. Enabled axes consume one uniform draw per row.
        width <- if (dodged) params$jitter.width else params$width
        height <- if (dodged) params$jitter.height else params$height
        if (is.null(width) || width > 0) stats::runif(nrow(data))
        if (is.null(height) || height > 0) stats::runif(nrow(data))
      }
      data$.observed_x <- as.numeric(data$x)
      data$.observed_y <- as.numeric(data$y)
      if (dodged) {
        # The position trains the scales with the sides of each slot, not
        # only its centre. Rebuild the deterministic dodge, then translate
        # both sides by the measured displacement without jittering again.
        placement <- list(width = params$dodge.width, flipped_aes = params$flipped_aes,
                          reverse = params$reverse)
        data <- ggplot2::position_dodge()$compute_layer(data, placement, layout)
        for (axis in c("x", "y")) {
          delta <- (if (axis == "x") x else y) - data[[axis]]
          for (key in intersect(paste0(axis, c("min", "max")), names(data)))
            data[[key]] <- data[[key]] + delta
        }
      }
      data$x[] <- x
      data$y[] <- y
      data
    })
  plot$layers[[layer]] <- ggplot2::ggproto(NULL, original, position = position)
  plot
}
