# 打开和独立运行副本走同一段代码。按真正的绘制编号，赋值和不可见的返回值不算。
run_script <- function(code, edit = NULL, capture = NULL, size = c(5, 4), destination = NULL) {
  # 与打开脚本的 R 进程一样，独立运行副本时也能执行未写 library() 的表达式。
  suppressPackageStartupMessages(library(ggplot2))
  previous <- utils::getS3method("print", "ggplot2::ggplot", envir = asNamespace("base"))
  # 再编辑副本时只有最外层接管绘图，内层按从旧到新的顺序叠加修改。
  outer <- attr(previous, "tavotto_evaluate")
  if (!is.null(outer)) return(outer(code, edit))

  # serialize 只保留全局环境的引用。选图时另存脚本通过 <<- 写入、回调实际引用的值。
  frozen <- new.env(parent = globalenv())
  proxies <- new.env(parent = frozen)
  user <- new.env(parent = proxies)
  objects <- sizes <- list()
  split <- FALSE
  state <- function(x) if (is.environment(x)) as.list.environment(x, all.names = TRUE) else x
  # 取活动绑定的函数和延迟参数的表达式，不额外执行它们。
  binding <- function(name, env) {
    while (!identical(env, proxies) && !identical(env, globalenv()) &&
           !identical(env, emptyenv()) && !isNamespace(env)) {
      if (exists(name, envir = env, inherits = FALSE)) {
        if (bindingIsActive(name, env)) return(activeBindingFunction(name, env))
        return(eval(call("substitute", as.name(name), env), baseenv()))
      }
      env <- parent.env(env)
    }
    if (identical(env, proxies) && !exists(name, env, inherits = FALSE) &&
        exists(name, globalenv(), inherits = FALSE) && !bindingIsActive(name, globalenv()) &&
        !rlang::env_binding_are_lazy(globalenv(), name)) {
      value <- globalenv()[[name]]
      if (!is.null(capture)) frozen[[name]] <- value
      return(value)
    }
    NULL
  }
  # 外部名字不包括 $ 后的成员名和已经在当前函数中赋值的名字。
  # 赋值前先看右侧，保证 label <- paste(label, x) 仍记下外部的 label。
  assigns <- function(x) is.call(x) && is.symbol(x[[1L]]) &&
    as.character(x[[1L]]) %in% c("<-", "=") && is.symbol(x[[2L]])
  symbols <- function(x, bound = character()) {
    if (missing(x)) return(character())
    if (is.symbol(x)) return(setdiff(as.character(x), c(bound, "", "...")))
    if (!is.call(x)) return(character())
    op <- if (is.symbol(x[[1L]])) as.character(x[[1L]]) else ""
    if (op %in% c("::", ":::", "quote", "expression")) return(character())
    if (length(x) == 2L && is.character(x[[2L]]) &&
        (op %in% c("get", "get0") || identical(x[[1L]], quote(base::get)) ||
          identical(x[[1L]], quote(base::get0)))) return(setdiff(x[[2L]], c(bound, "")))
    if (op %in% c("$", "@")) {
      if (identical(x[[2L]], quote(.env))) return(c(".env", as.character(x[[3L]])))
      return(symbols(x[[2L]], bound))
    }
    if (assigns(x)) return(symbols(x[[3L]], bound))
    if (op == "{") {
      out <- character()
      for (part in as.list(x)[-1L]) {
        out <- c(out, symbols(part, bound))
        if (assigns(part)) bound <- c(bound, as.character(part[[2L]]))
      }
      return(unique(out))
    }
    if (op == "function") {
      bound <- c(bound, names(x[[2L]]))
      x <- c(as.list(x[[2L]]), list(x[[3L]]))
    }
    unique(unlist(lapply(as.list(x), symbols, bound), use.names = FALSE))
  }
  values <- function(vars, env) lapply(unique(vars), binding, env = env)
  # 自定义函数也可能调用其他函数。保留各自的外部输入，互相调用时只走一次。
  dependency <- function(x, seen = list()) {
    if (is.environment(x)) {
      keys <- ls(x, all.names = TRUE)
      return(stats::setNames(values(keys, x), keys))
    }
    if (!is.function(x) || is.primitive(x)) return(x)
    env <- environment(x)
    while (!identical(env, user)) {
      if (isNamespace(env) || identical(env, globalenv()) || identical(env, emptyenv())) return(x)
      env <- parent.env(env)
    }
    if (any(vapply(seen, identical, TRUE, y = x))) return(x)
    free <- symbols(call("function", formals(x), body(x)))
    list(x, lapply(values(free, environment(x)), dependency, seen = c(seen, list(x))))
  }
  dependencies <- function(mapping, data) lapply(mapping, function(q) {
    if (!inherits(q, "quosure")) return(NULL)
    vars <- symbols(rlang::quo_get_expr(q))
    if (!".env" %in% vars) vars <- setdiff(vars, names(data))
    lapply(values(vars, environment(q)), dependency)
  })
  scale_inputs <- function(scale) {
    # 离散比例尺可能把 labels、breaks、limits 等留在父级。取原函数，避开 ggproto 方法包装。
    fields <- as.list(scale, inherit = TRUE)
    callbacks <- vapply(fields, is.function, TRUE)
    fields[callbacks] <- lapply(fields[callbacks], dependency)
    fields
  }
  identify <- function(x, requested) {
    # ggproto 按引用更新，保留当时的输入，避开绘制时写入的 computed_* 缓存。
    inputs <- lapply(x$layers, function(l) {
      source <- as.list(l)$data
      data <- if (is.data.frame(source)) source else x$data
      list(l$geom$default_aes, dependency(source), l$mapping, l$aes_params, l$geom_params, l$stat_params,
           state(l$position), dependencies(l$mapping, data))
    })
    key <- list(x, ggplot2::theme_get(), inputs, dependencies(x$mapping, x$data),
                lapply(x$scales$scales, scale_inputs), state(x$coordinates))
    same <- which(vapply(objects, identical, TRUE, y = key))
    for (i in same) {
      if (is.null(requested)) return(i)
      if (is.null(sizes[[i]])) sizes[[i]] <<- requested
      if (all(abs(sizes[[i]] - requested) < 1e-10)) return(i)
    }
    if (length(same)) split <<- TRUE
    i <- length(objects) + 1L
    objects[[i]] <<- key
    sizes[i] <<- list(requested)
    i
  }
  draw <- function(aliases, frame) {
    edits <- list()
    evaluate <- function(expressions, change) {
      if (!is.null(change)) {
        edits <<- c(list(change), edits)
        from <- setwd(change$home)
        on.exit({
          setwd(from)
          edits <<- edits[-1L]
        })
      }
      for (statement in expressions) {
        aliases(statement)
        seen <- withVisible(eval(statement, user))
        if (seen$visible && inherits(seen$value, "ggplot")) base::print(seen$value)
      }
      invisible(NULL)
    }
    show <- function(x, ...) {
      # 修改只作用于本次绘制，不污染用户变量和下一个 ggsave() 的默认对象。
      value <- x
      on.exit(ggplot2::set_last_plot(x))
      page <- frame()
      i <- identify(x, page$requested)
      # 原设备尺寸决定选图与文件输出。只有文档重画沿用保存的画布。
      # 与场景的六位小数一致时保留原始精度（例如毫米换算的英寸）。
      canvas <- if (is.null(sizes[[i]])) page$display else sizes[[i]]
      for (change in edits) if (change$index == i) {
        value <- change$apply(value)
        if (!is.null(change$canvas_pt) && any(round(canvas * 72, 6) != change$canvas_pt))
          canvas <- change$canvas_pt / 72
      }
      if (!is.null(capture)) {
        capture(i, value, canvas)
        if (length(frozen)) rm(list = ls(frozen, all.names = TRUE), envir = frozen)
      }
      # 未选中的图不必能转成图表模型，但脚本里的每张图都要能被 R 本身画出来。
      previous(value, ...)
      invisible(x)
    }
    attr(show, "tavotto_evaluate") <- evaluate
    registerS3method("print", "ggplot2::ggplot", show, envir = asNamespace("base"))
    on.exit(registerS3method("print", "ggplot2::ggplot", previous, envir = asNamespace("base")))
    evaluate(code, edit)
    split
  }
  with_chart_devices(user, size, !is.null(capture), destination, draw)
}
