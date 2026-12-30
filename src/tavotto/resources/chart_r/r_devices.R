# 在图形设备创建文件前改道。正常执行和拒绝时都还原原会话的函数、选项和设备。
with_chart_devices <- function(user, size, preview, destination, draw) {
  proxies <- parent.env(user)
  original <- grDevices::dev.list()
  active <- grDevices::dev.cur()
  prior_size <- if (length(original)) grDevices::dev.size("in")
  staging <- tempfile("plots-")
  stopifnot(dir.create(staging))
  off <- grDevices::dev.off
  choose <- grDevices::dev.set
  cover <- NULL
  close_devices <- function() {
    if (!is.null(cover) && cover$id %in% grDevices::dev.list()) {
      choose(cover$id)
      blank <- identical(grDevices::recordPlot(), cover$initial)
      off(cover$id)
      if (blank) unlink(cover$file, expand = FALSE)
      cover <<- NULL
    }
    for (i in setdiff(grDevices::dev.list(), original)) off(i)
    if (active %in% original && active != grDevices::dev.cur()) choose(active)
  }
  display <- display_size <- saving <- NULL
  pdf_size <- function() unlist(grDevices::pdf.options()[c("width", "height")], use.names = FALSE)
  default <- pdf_size()
  implicit <- function(...) {
    dims <- pdf_size()
    # 纯显示沿用文档的默认预览尺寸。设备本身保留 R 的实际大小，供后续 ggsave() 取用。
    display_size <<- if (identical(dims, default)) size else dims
    if (!preview)
      grDevices::pdf(route("Rplots.pdf"), width = dims[1L], height = dims[2L], ...)
    else
      svglite::svglite(route("Rplots.svg"), width = dims[1L], height = dims[2L], ...)
    display <<- grDevices::dev.cur()
  }
  old <- options(device = implicit)
  wd <- getwd()
  on.exit({
    options(old)
    setwd(wd)
    close_devices()
    unlink(staging, recursive = TRUE, expand = FALSE)
  })

  # 所有图形文件先写临时目录，包括隐式设备和绝对路径。只在独立运行成功后发布。
  paths <- character()
  route <- function(file) {
    if (is.null(file)) return(file)
    if (!is.character(file) || length(file) != 1L || is.na(file) || !nzchar(file)) blocked()
    if (dirname(file) %in% file.path(staging, seq_along(paths))) return(file)
    name <- basename(file)
    stopifnot(nzchar(name), !name %in% c(".", ".."))
    dir <- path.expand(dirname(file))
    if (!grepl("^(/|[A-Za-z]:|\\\\)", dir)) dir <- file.path(getwd(), dir)
    paths <<- c(paths, normalizePath(dir, winslash = "/", mustWork = FALSE))
    folder <- file.path(staging, length(paths))
    stopifnot(dir.create(folder))
    file.path(folder, name)
  }
  blocked <- function(...) {
    stop(errorCondition("r_graphics_device_unsupported", class = "tavotto_unsupported_device"))
  }
  managed <- integer()
  # grid.rect() 等可以直接改当前页。先用同尺寸的私有设备接住，未画过则不发布。
  protect <- function() {
    if (!is.null(cover)) return(choose(cover$id))
    path <- route("Rplots.pdf")
    grDevices::pdf(path, width = prior_size[1L], height = prior_size[2L])
    grDevices::dev.control(displaylist = "enable")
    display <<- grDevices::dev.cur()
    display_size <<- prior_size
    cover <<- list(id = display, file = path, initial = grDevices::recordPlot())
    display
  }
  select <- function(which = grDevices::dev.next()) {
    if (which %in% original) blocked()
    result <- choose(which)
    if (result %in% original) {
      choose(cover$id)
      blocked()
    }
    result
  }
  close <- function(which = grDevices::dev.cur()) {
    if (which %in% original) blocked()
    if (which %in% cover$id) {
      if (which != grDevices::dev.cur() || identical(grDevices::recordPlot(), cover$initial)) blocked()
      cover <<- NULL
    }
    result <- off(which)
    managed <<- setdiff(managed, which)
    if (identical(display, which)) display <<- NULL
    if (result %in% original) protect() else result
  }
  device_proxy <- function(fn, name) {
    key <- intersect(c("filename", "file"), names(formals(fn)))[1L]
    if (is.na(key)) return(blocked)
    force(name)
    open <- function(...) {
      call <- match.call()
      # pdf / postscript 在函数内部补 onefile 的默认值，而文件名依赖它。
      if (!key %in% names(call)) {
        if ("onefile" %in% names(call) && "onefile" %in% names(formals(fn))) {
          # 文件名默认值和设备调用只求一次实参，避免重复执行用户的代码。
          call$onefile <- onefile
        } else {
          if (name == "pdf") onefile <- grDevices::pdf.options()$onefile
          if (name == "postscript") onefile <- grDevices::ps.options()$onefile
        }
      }
      # svglite 同时接受 filename、旧参数 file。后者在设备内部优先，必须先取出。
      if (name == "svglite" && "file" %in% names(call) && key == "filename") {
        path <- file
        call$file <- NULL
      } else path <- get(key, inherits = FALSE)
      if (name == "Cairo" && (is.null(path) || identical(path, ""))) {
        # Cairo() 按设备类型给出默认名，如 plot.png 或 plot.jpeg。
        types <- get0(".supported.types", environment(fn), inherits = FALSE)
        kind <- types[tolower(type)]
        if (length(kind) != 1L || !kind %in% c("png", "jpeg", "tiff", "pdf", "svg", "ps")) blocked()
        call$type <- type
        path <- paste0("plot.", kind)
      }
      if (is.null(path) && name != "pdf") blocked()
      call[[1L]] <- fn
      call[key] <- list(route(path))
      before <- grDevices::dev.list()
      result <- eval(call, parent.frame())
      current <- grDevices::dev.cur()
      if (!current %in% before && current > 1L) managed <<- union(managed, current)
      if (identical(display, current)) display <<- NULL
      invisible(result)
    }
    formals(open) <- formals(fn)
    open
  }
  # 接受已接管的设备或它们之前的别名。未知函数可能还没返回设备号就清空文件。
  routed_device <- function(fn) {
    if (!is.function(fn) || identical(fn, implicit)) return(fn)
    for (entry in handles)
      if (entry$opens && (identical(fn, entry$wrapper) || identical(fn, entry$original)))
        return(entry$wrapper)
    blocked()
  }
  check_default <- function(envir) {
    value <- getOption("device")
    if (is.character(value)) value <- get0(value, mode = "function", envir = envir)
    if (!is.function(value) || !identical(value, routed_device(value))) blocked()
    value
  }
  # 用户运行副本时可能已有设备。ggplot、基础绘图和 grid 都不能往上面添一页。
  ensure_device <- function() {
    current <- grDevices::dev.cur()
    if (!current %in% managed) {
      if (current != 1L && !current %in% original) blocked()
      open <- check_default(user)
      open()
      if (!grDevices::dev.cur() %in% managed) blocked()
    }
  }
  draw_on_device <- function(fn) {
    force(fn)
    function(...) {
      ensure_device()
      fn(...)
    }
  }
  dispatch <- function(fn, name) {
    force(name)
    open <- function(...) {
      call <- match.call()
      if (name == "dev.new") {
        check_default(parent.frame())
      } else if ("device" %in% names(call)) {
        call$device <- routed_device(device)
      }
      call[[1L]] <- fn
      eval(call, parent.frame())
    }
    formals(open) <- formals(fn)
    open
  }
  # 保留参数匹配、默认 plot、单位、scale 和 dpi 的实际 ggplot2 语义。
  # 在设备把长度取整成像素前记尺寸，避免同一尺寸的 PNG 和 PDF 被分成两张。
  ggsave <- ggplot2::ggsave
  save <- function(...) {
    call <- match.call()
    file <- route(if (is.null(path)) filename else file.path(path, filename))
    dev <- ggplot2:::validate_device(routed_device(device), file, dpi = ggplot2:::parse_dpi(dpi))
    call[[1L]] <- ggsave
    call$filename <- file
    if ("path" %in% names(call)) call$path <- NULL
    call$dpi <- dpi
    call$device <- function(filename, width, height, ...) {
      dev(filename = filename, width = width, height = height, ...)
      saving <<- c(width, height)
    }
    before <- saving
    on.exit(saving <<- before)
    eval(call, parent.frame())
  }
  formals(save) <- formals(ggsave)
  # 在设备创建文件之前改道，包括 pkg:::fn、getFromNamespace 和脚本稍后载入的包。
  # 只临时替换本次 R 会话的绑定。退出时还原原值、锁和装载钩子。
  packages <- c("grDevices", "graphics", "grid", "ggplot2", "svglite", "ragg", "Cairo")
  handles <- list()
  pending <- character()
  swap <- function(env, name, from, to) {
    if (!exists(name, envir = env, inherits = FALSE) || !identical(env[[name]], from)) return()
    if (bindingIsLocked(name, env)) {
      unlockBinding(name, env)
      on.exit(lockBinding(name, env))
    }
    assign(name, to, envir = env)
  }
  replace <- function(pkg, name, from, to) {
    swap(asNamespace(pkg), name, from, to)
    attached <- paste0("package:", pkg)
    if (attached %in% search()) swap(as.environment(attached), name, from, to)
  }
  install <- function(pkg, ...) {
    exported <- getNamespaceExports(pkg)
    devices <- switch(pkg,
      graphics = "plot.new", grid = "grid.newpage",
      ggplot2 = "ggsave", svglite = "svglite",
      ragg = grep("^agg_", exported, value = TRUE),
      Cairo = grep("^Cairo[A-Z]*$", exported, value = TRUE),
      grDevices = c("pdf", "png", "svg", "jpeg", "tiff", "bmp", "postscript", "cairo_pdf",
                    "cairo_ps", "xfig", "pictex", "bitmap", "dev2bitmap", "win.metafile",
                    "quartz", "quartz.save", "savePlot", "dev.off", "dev.set", "dev.new", "dev.print", "dev.copy")
    )
    for (name in intersect(devices, exported)) {
      fn <- getExportedValue(pkg, name)
      wrapped <- switch(name, ggsave = save, dev.off = close, dev.set = select,
                        # 这两种设备经外部 Ghostscript 管道写入，无法直接改道。
                        bitmap = , dev2bitmap = blocked,
                        plot.new = , grid.newpage = draw_on_device(fn),
                        dev.new = , dev.print = , dev.copy = dispatch(fn, name))
      opens <- is.null(wrapped)
      if (opens) wrapped <- device_proxy(fn, name)
      handles[[length(handles) + 1L]] <<- list(pkg = pkg, name = name, wrapper = wrapped,
                                              original = fn, opens = opens)
      replace(pkg, name, fn, wrapped)
    }
  }
  on.exit({
    for (event in pending)
      setHook(event, Filter(function(f) !identical(f, install), getHook(event)), action = "replace")
    for (entry in rev(handles)) if (isNamespaceLoaded(entry$pkg))
      replace(entry$pkg, entry$name, entry$wrapper, entry$original)
  }, add = TRUE)
  for (pkg in packages) {
    if (isNamespaceLoaded(pkg)) install(pkg)
    event <- packageEvent(pkg, "onLoad")
    pending <- c(pending, event)
    setHook(event, install)
  }
  proxies$source <- function(file, local = FALSE, ...) {
    if (isTRUE(local)) local <- parent.frame()
    if (isFALSE(local) || identical(local, globalenv())) local <- user
    base::source(file, local = local, ...)
  }
  # 脚本也可能拿到改道前保存的原函数。按函数本身认设备，不靠用户给的别名。
  loaders <- c("library", "require", "attach", "attachNamespace")
  guarded <- function(fn) {
    if (!is.function(fn)) return(fn)
    for (name in c("options", loaders)) if (identical(fn, baseenv()[[name]])) return(proxies[[name]])
    for (entry in handles) if (identical(fn, entry$original)) return(entry$wrapper)
    if (!is.primitive(fn) && isNamespace(environment(fn))) {
      args <- names(formals(fn))
      if (all(c("width", "height") %in% args) && any(c("file", "filename") %in% args))
        return(blocked)
    }
    fn
  }
  # library() 与设备调用可以在同一函数、代码块或 source() 内。
  # 等脚本真正取用导出值时再查，避免为识别设备而加载包中的数据。
  attached <- paste0("package:", c(packages, "base", "stats", "datasets", "methods", "utils"))
  watch_package <- function() {
    added <- setdiff(grep("^package:", search(), value = TRUE), attached)
    for (pkg in added) {
      keys <- setdiff(ls(as.environment(pkg), all.names = TRUE), ls(proxies, all.names = TRUE))
      for (key in keys) local({
        name <- key
        makeActiveBinding(name, function() guarded(get(name, envir = globalenv())), proxies)
      })
    }
    attached <<- c(attached, added)
  }
  watch_load <- function(fn) {
    force(fn)
    function(...) {
      call <- match.call()
      call[[1L]] <- fn
      on.exit(watch_package())
      eval(call, parent.frame())
    }
  }
  for (name in loaders) proxies[[name]] <- watch_load(baseenv()[[name]])
  # 已有函数可能从全局环境取得运行前存下的设备别名。只替换现成的函数，退出时还原。
  saved <- list()
  redirect <- function(env, keys) {
    if (!length(keys)) return()
    skip <- rlang::env_binding_are_active(env, keys) | rlang::env_binding_are_lazy(env, keys)
    for (key in keys[!skip]) {
      value <- env[[key]]
      if (!is.function(value)) next
      fn <- guarded(value)
      if (identical(value, fn)) next
      if (identical(env, globalenv())) saved[[key]] <<- list(original = value, wrapper = fn)
      swap(env, key, value, fn)
    }
  }
  aliases <- function(statement) {
    vars <- all.names(statement, unique = TRUE)
    redirect(user, vars[vapply(vars, exists, TRUE, envir = user, inherits = FALSE)])
  }
  # plot() 和 grid 可能直接执行默认设备，不经过 dev.new()。
  proxies$options <- function(...) {
    before <- getOption("device")
    result <- withVisible(base::options(...))
    if (!identical(before, getOption("device"))) {
      on.exit(base::options(device = before))
      check_default(parent.frame())
      on.exit(NULL)
    }
    if (result$visible) result$value else invisible(result$value)
  }
  proxies$readRDS <- function(...) {
    value <- base::readRDS(...)
    if (is.list(value) && !is.object(value)) {
      funcs <- vapply(value, is.function, TRUE)
      if (any(funcs)) value[funcs] <- lapply(value[funcs], guarded)
    }
    guarded(value)
  }
  proxies$get <- function(...) {
    call <- match.call()
    call[[1L]] <- base::get
    guarded(eval(call, parent.frame()))
  }
  proxies$getFromNamespace <- function(...) guarded(utils::getFromNamespace(...))
  proxies$getExportedValue <- function(...) guarded(base::getExportedValue(...))
  proxies$do.call <- function(what, args, quote = FALSE, envir = parent.frame()) {
    if (is.character(what)) what <- get(what, envir = envir, mode = "function")
    base::do.call(guarded(what), args, quote, envir)
  }
  lookup <- function(package, name, exported) {
    if ((package == "base" && name %in% c("source", "readRDS", "get", "getExportedValue", "do.call")) ||
        (package == "utils" && name == "getFromNamespace")) return(proxies[[name]])
    guarded(if (exported) getExportedValue(package, name) else get(name, asNamespace(package), inherits = FALSE))
  }
  proxies$"::" <- function(pkg, nm) lookup(as.character(substitute(pkg)), as.character(substitute(nm)), TRUE)
  proxies$":::" <- function(pkg, nm) lookup(as.character(substitute(pkg)), as.character(substitute(nm)), FALSE)

  frame <- function() {
    ensure_device()
    requested <- saving
    if (is.null(requested) && !identical(display, grDevices::dev.cur()))
      requested <- grDevices::dev.size("in")
    list(requested = requested, display = display_size)
  }
  if (!is.null(destination)) setwd(destination$home)
  if (length(original)) protect()
  on.exit(for (key in names(saved))
    swap(globalenv(), key, saved[[key]]$wrapper, saved[[key]]$original), add = TRUE)
  redirect(globalenv(), ls(globalenv(), all.names = TRUE))
  watch_package()
  result <- draw(aliases, frame)
  close_devices()
  if (!is.null(destination)) destination$publish(staging, paths)
  invisible(result)
}
