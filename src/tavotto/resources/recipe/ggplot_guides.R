# 图例、色条与图级文字 → 配方。位置一律从画好的 grid 树上量（pt，原点左下），样式取主题与键图元本身。

# ---- plotmath → mathtext ---------------------------------------------------
# 这些字符串用户要在编辑框里改。能表达的一律写成普通文字加编辑框认得的规范段
# （`web/src/lib/mathtextCodec.ts`：$\mathit{B}$ $\mathbf{B}$ $\mathbfit{B}$ $^{X}$ $_{X}$），
# 段间空格就是普通空格；只有分式、根号、求和这类真公式才写公式。
# 符号名（含 R 的几个异体写法）。R 用符号字体画它们，italic() / bold() 不作用于它们
.pm_greek <- c(
  alpha = "α", beta = "β", gamma = "γ", delta = "δ", epsilon = "ε", zeta = "ζ", eta = "η", theta = "θ",
  iota = "ι", kappa = "κ", lambda = "λ", mu = "μ", nu = "ν", xi = "ξ", omicron = "ο", pi = "π", rho = "ρ",
  sigma = "σ", tau = "τ", upsilon = "υ", phi = "φ", chi = "χ", psi = "ψ", omega = "ω",
  Alpha = "Α", Beta = "Β", Gamma = "Γ", Delta = "Δ", Epsilon = "Ε", Zeta = "Ζ", Eta = "Η", Theta = "Θ",
  Iota = "Ι", Kappa = "Κ", Lambda = "Λ", Mu = "Μ", Nu = "Ν", Xi = "Ξ", Omicron = "Ο", Pi = "Π", Rho = "Ρ",
  Sigma = "Σ", Tau = "Τ", Upsilon = "Υ", Phi = "Φ", Chi = "Χ", Psi = "Ψ", Omega = "Ω",
  vartheta = "ϑ", theta1 = "ϑ", varphi = "ϕ", phi1 = "ϕ", sigma1 = "ς", omega1 = "\\varpi", Upsilon1 = "ϒ",
  aleph = "\\aleph", infinity = "∞", degree = "°", partialdiff = "∂", nabla = "\\nabla",
  minute = "′", second = "″", cdots = "···", ldots = "…", "..." = "…"
)
# 二元运算与关系号。正文字体里没有的字形写成 mathtext 命令（反斜杠开头）
.pm_binary <- c("+" = "+", "-" = "−", "%+-%" = "±", "%*%" = "×", "%/%" = "÷", "%.%" = "\\cdot")
.pm_relation <- c(
  "==" = "=", "!=" = "≠", "<" = "<", ">" = ">", "<=" = "≤", ">=" = "≥", "%~~%" = "≈", "%=~%" = "\\cong",
  "%==%" = "≡", "%prop%" = "\\propto", "%~%" = "\\sim", "%->%" = "→", "%<-%" = "←", "%<->%" = "↔",
  "%=>%" = "\\Rightarrow", "%<=%" = "\\Leftarrow", "%<=>%" = "\\Leftrightarrow", "%up%" = "↑",
  "%down%" = "↓", "%dblup%" = "\\Uparrow", "%dbldown%" = "\\Downarrow", "%in%" = "\\in",
  "%notin%" = "\\notin", "%subset%" = "\\subset", "%subseteq%" = "\\subseteq", "%supset%" = "\\supset",
  "%supseteq%" = "\\supseteq"
)
.pm_accents <- c(hat = "hat", widehat = "widehat", bar = "overline", tilde = "tilde", widetilde = "widetilde",
                 dot = "dot", ring = "mathring")
.pm_styles <- c(bold = "mathbf", italic = "mathit", bolditalic = "mathbfit", plain = "mathrm")
# 积分号在 R 里高出正文一大截，mathtext 放不大：不在表里，落到下面的拒绝
.pm_big <- c(sum = "\\sum", prod = "\\prod", union = "\\bigcup", intersect = "\\bigcap")
.pm_limits <- c(lim = "\\lim", min = "\\min", max = "\\max", inf = "\\inf", sup = "\\sup")
# 认不出的函数 R 照「名字(参数)」画。只有普通函数名走那支：plotmath 里有特殊含义的名字
# （没排出来的、或参数个数不对的）与控制结构一律拒绝，绝不照字面写
.pm_reserved <- c(
  "plain", "bold", "italic", "bolditalic", "symbol", "list", "paste", "hat", "widehat", "bar", "tilde",
  "widetilde", "dot", "ring", "phantom", "vphantom", "underline", "under", "over", "frac", "atop", "sqrt",
  "root", "abs", "sum", "prod", "integral", "union", "intersect", "lim", "min", "max", "inf", "sup", "group", "bgroup",
  "displaystyle", "textstyle", "scriptstyle", "scriptscriptstyle",
  "if", "for", "while", "repeat", "function", "break", "next"
)
# R 从 Symbol 字体取的字（plotmath.c：TranslatedSymbol 认的符号名、BinTable / RelTable 的运算符、逗号）。
# 同名的字写在引号里、数值常量里的负号都用正文字体。命令写法对到它实际画的那个字
.pm_command <- c("\\varpi" = "ϖ", "\\aleph" = "ℵ", "\\nabla" = "∇", "\\cdot" = "⋅", "\\cong" = "≅", "\\sim" = "∼",
  "\\propto" = "∝", "\\Rightarrow" = "⇒", "\\Leftarrow" = "⇐", "\\Leftrightarrow" = "⇔", "\\Uparrow" = "⇑",
  "\\Downarrow" = "⇓", "\\in" = "∈", "\\notin" = "∉", "\\subset" = "⊂", "\\subseteq" = "⊆", "\\supset" = "⊃",
  "\\supseteq" = "⊇")
.pm_from_symbol <- function() unique(c(setdiff(.pm_greek, "···"), .pm_binary, .pm_relation, .pm_command, "!", ":", ","))
# plotmath 的三档间距（按 M 字宽）：窄 / 中 / 宽
.pm_space <- c(thin = "0.1667", med = "0.2222", thick = "0.2778", slash = "0.145", tilde = "0.3")

# 规范段的正文：只收编辑框能逐字还原的字符（与 mathtextCodec.ts 的 LITERAL_CHAR 一致），写不出返回 NULL
.pm_literal <- "^[A-Za-z0-9!()*+,./:;<=>?@\\[\\]|\u00a1-\u00ac\u00ae-\u024f\u0391-\u03a1\u03a3-\u03c9\u2013\u2014\u2212-]$"
.pm_body <- function(s) {
  chars <- strsplit(enc2utf8(s), "")[[1]]
  escaped <- chars %in% c("{", "}", "$", "%", "_", " ")
  if (!all(escaped | grepl(.pm_literal, chars, perl = TRUE))) return(NULL)
  chars[escaped] <- paste0("\\", chars[escaped])
  .pm_hyphens(paste(chars, collapse = ""))
}
# mathtext 在公式里把「-」画成减号；字符串里的连字符（-/-、2-）R 画的是原字符，包进 \text 才照画。
# 减号运算另写成 U+2212，走不到这里
.pm_hyphens <- function(body) gsub("(-+)", "\\\\text{\\1}", body)
# 公式里的字符串正文；规范段写不出的（撇号等）照 mathtext 的写法转义，连公式也画不出的返回 NULL
.pm_inside <- function(s) {
  body <- .pm_body(s)
  if (!is.null(body)) return(body)
  if (grepl("[\\\\^~\"]", s)) return(NULL)
  .pm_hyphens(gsub(" ", "\\\\ ", gsub("([$%#&_{}])", "\\\\\\1", s)))
}
.pm_island <- function(m, inmath) if (inmath) m else paste0("$", m, "$")
.pm_join <- function(parts) {
  if (any(vapply(parts, is.null, TRUE))) return(NULL)
  paste0(unlist(parts), collapse = "")
}
# R 画粗斜的变量名是逐字画的：每个斜体字后面按字高补一段（plotmath.c 的 ItalicFactor = 0.15），
# 数字则一直一斜地交替（连着的数字里，单数位回到常规体，且不加粗）。mathtext 两样都不做
.pm_kern <- new.env()
.pm_upright <- function(chars) {
  plain <- FALSE
  vapply(chars, function(ch) plain <<- grepl("[0-9]", ch) && !plain, TRUE, USE.NAMES = FALSE)
}
# 补的那一段，按 mathtext 的 \\hspace 单位（M 字宽）
.pm_gap <- function(ch, how) {
  face <- if (how == "mathbfit") "bold.italic" else "italic"
  one <- function(s, f) grid::textGrob(s, gp = grid::gpar(fontfamily = "Arial", fontface = f, fontsize = 100))
  up <- grid::convertHeight(grid::grobAscent(one(ch, face)), "bigpts", TRUE)
  em <- grid::convertWidth(grid::grobWidth(one("m", "plain")), "bigpts", TRUE)
  sprintf("\\hspace{%.4f}", 0.15 * up / em)
}
# R 的 `~` 是设备 symbol 字体的一个空格。自带 Symbol 的机器上它就是 .pm_space 的 0.3；没有的机器
# （常见于 Linux）设备换了别的字体，空格更宽，画图用的那一份按量到的宽度给
.pm_tilde <- function() {
  wide <- function(s, gp) grid::convertWidth(grid::grobWidth(grid::textGrob(s, gp = gp)), "bigpts", TRUE)
  ratio <- wide(" ", grid::gpar(fontface = 5, fontsize = 100)) /
    wide("m", grid::gpar(fontfamily = "Arial", fontsize = 100))
  usual <- as.numeric(.pm_space[["tilde"]])
  if (!is.finite(ratio) || ratio <= 0 || abs(ratio - usual) < 0.002) return(.pm_space[["tilde"]])
  sprintf("%.4f", ratio)
}
# 画这一段时，末尾那个斜体字后面紧跟着别的东西（上下标、拼接的下一项）就要补上
.pm_follow <- function(s, inmath) {
  gap <- attr(s, "tail")
  if (is.null(s) || is.null(gap)) s else paste0(s, .pm_island(gap, inmath))
}
.pm_symbol <- function(e) {
  n <- as.character(e)
  if (n %in% names(.pm_greek)) .pm_greek[[n]] else n
}
# 上下标的内容拆成「字 + 样式」的片段；里面还有上下标、分式等排不成一行字的返回 NULL
.pm_runs <- function(e, style = "mathrm") {
  run <- function(text, how = style) list(list(text = text, style = how))
  mark <- function(text, how) {
    if (!isTRUE(.pm_kern$symbol) || !text %in% .pm_from_symbol()) return(run(text, how))
    # 居中的省略号是抬高画的，换不出来
    if (text != "···") run(text, "mathcal")
  }
  if (is.character(e)) return(run(paste(format(e), collapse = "")))
  if (is.numeric(e)) return(run(paste(format(e), collapse = ""), "mathrm"))
  if (is.symbol(e)) {
    text <- .pm_symbol(e)
    # 希腊字母等符号不随粗斜
    if (startsWith(text, "\\")) return(NULL)
    if (as.character(e) %in% names(.pm_greek)) return(mark(text, "mathrm"))
    if (style == "mathrm") return(run(text, style))
    chars <- strsplit(text, "")[[1]]
    return(unlist(Map(function(ch, up) run(ch, if (up) "mathrm" else style), chars, .pm_upright(chars)),
                  recursive = FALSE, use.names = FALSE))
  }
  if (!is.call(e) || !is.symbol(e[[1]])) return(NULL)
  f <- as.character(e[[1]])
  a <- as.list(e)[-1]
  each <- function(parts) if (!any(vapply(parts, is.null, TRUE))) unlist(parts, recursive = FALSE)
  go <- function(x) .pm_runs(x, style)
  if (f %in% names(.pm_styles) && length(a) == 1) return(.pm_runs(a[[1]], .pm_styles[[f]]))
  if (f == "paste" || (f == "*" && length(a) == 2)) return(each(lapply(a, go)))
  # 花括号只分组、不画出来；空的是给上下标垫底的
  if (f == "{" && length(a) <= 1) return(if (length(a)) go(a[[1]]) else list())
  if (f == "(" && length(a) == 1) return(if (!isTRUE(.pm_kern$on)) each(list(run("("), go(a[[1]]), run(")"))))
  if (f == "~" && length(a) == 2) return(each(list(go(a[[1]]), run(" "), go(a[[2]]))))
  if (f == "list") {
    parts <- list()
    for (i in seq_along(a)) parts <- c(parts, if (i > 1) list(mark(",", "mathrm"), run(" ")), list(go(a[[i]])))
    return(each(parts))
  }
  op <- if (f %in% names(.pm_binary)) .pm_binary[[f]] else if (f %in% names(.pm_relation)) .pm_relation[[f]] else
    if (f %in% c("/", ":", "!")) f
  if (is.null(op) || startsWith(op, "\\") || (f == "/" && isTRUE(.pm_kern$on))) return(NULL)
  if (length(a) == 1) return(each(list(mark(op, "mathrm"), go(a[[1]]))))
  each(list(go(a[[1]]), mark(op, "mathrm"), go(a[[2]])))
}
# 片段 → 花括号里的正文，同样式的并成一段；直立且不含字母的裸写。写不出返回 NULL
.pm_bodies <- function(runs) {
  if (is.null(runs)) return(NULL)
  merged <- list()
  for (r in runs) {
    n <- length(merged)
    if (n && merged[[n]]$style == r$style && r$style != "mathcal") merged[[n]]$text <- paste0(merged[[n]]$text, r$text)
    else merged[[n + 1]] <- r
  }
  out <- lapply(merged, function(r) {
    body <- .pm_body(r$text)
    if (is.null(body) || (r$style %in% c("mathbf", "mathbfit") && grepl("-", r$text, fixed = TRUE))) return(NULL)
    if (r$style == "mathcal") return(paste0("\\mathcal{", r$text, "}"))
    if (r$style != "mathrm" || grepl("\\p{L}", r$text, perl = TRUE)) body <- paste0("\\", r$style, "{", body, "}")
    body
  })
  if (!any(vapply(out, is.null, TRUE))) unlist(out)
}
# 本身就是真公式的结构：给它挂上下标得整段写公式，否则角标落在空底上
.pm_formula <- c("frac", "over", "atop", "sqrt", "root", "bgroup", names(.pm_accents), names(.pm_big))

# compact：上下标那一级，plotmath 不加运算间距。inmath = FALSE 写普通文字与规范段
.pm <- function(e, inmath, style = NULL, compact = FALSE) {
  styled_here <- !is.null(style) && style != "mathrm"
  wrap <- function(s, styled = TRUE) {
    # 公式段里没有中文字形（画出来是占位方块）：上下标 / 分式里的中文、带局部粗斜的中文都画不出，拒绝。
    # 公式段外的中文由 worker 分段排，照常放行
    if (grepl(.pm_cjk, s) && (inmath || (styled && styled_here))) return(NULL)
    how <- if (styled && styled_here) style else "mathrm"
    if (!inmath && how == "mathrm") return(gsub("$", "\\$", s, fixed = TRUE))
    if (!nzchar(s)) return("")
    # \\text 只有常规字重（Arial 没有别的可见连字符字形），粗体公式里的连字符画不出
    if (how %in% c("mathbf", "mathbfit") && grepl("-", s, fixed = TRUE)) return(NULL)
    body <- .pm_inside(s)
    if (!is.null(body)) .pm_island(paste0("\\", how, "{", body, "}"), inmath)
  }
  # 符号：都不随粗斜。可编辑写法走正文字体（命令直接进公式）；画图用的那一份换成 Symbol 字形
  # （\\mathcal 在配方图里指到 Symbol，见 figbuild.use_defaults）
  sym <- function(s) {
    if (isTRUE(.pm_kern$symbol)) {
      glyph <- if (s %in% names(.pm_command)) .pm_command[[s]] else s
      # 居中的省略号是抬高画的，换不出来
      if (glyph == "···") return(NULL)
      if (glyph %in% .pm_from_symbol()) return(.pm_island(paste0("\\mathcal{", glyph, "}"), inmath))
    }
    if (startsWith(s, "\\")) .pm_island(paste0(s, "{}"), inmath) else wrap(s, FALSE)
  }
  # 公式里按 plotmath 的间距给 \hspace；公式外就是一个普通空格
  gap <- function(kind) {
    if (compact && kind != "tilde") return("")
    size <- if (kind == "tilde" && isTRUE(.pm_kern$symbol)) .pm_tilde() else .pm_space[[kind]]
    if (inmath) return(paste0("\\hspace{", size, "}"))
    if (isTRUE(.pm_kern$symbol)) return(paste0("$\\hspace{", size, "}$"))
    if (kind %in% c("med", "thick", "tilde")) " " else ""
  }
  # R 的圆括号与 group() 的定界符取自 Symbol 字体、放大 1.25 倍（plotmath.c RenderDelimiter）。可编辑写法
  # 仍是普通括号；画图用的那一份在普通文字里打 \002 记号交给引擎换画，公式段内换不了字，返回 NULL
  delim <- function(s) {
    if (!nzchar(s)) return("")
    if (!isTRUE(.pm_kern$on)) return(wrap(s, FALSE))
    if (!inmath) paste0("\002", s)
  }
  slanted <- styled_here && style %in% c("mathit", "mathbfit")
  trailing <- function(out, ch) {
    if (!is.null(out) && slanted && isTRUE(.pm_kern$on)) attr(out, "tail") <- .pm_gap(ch, style)
    out
  }
  if (is.character(e)) {
    s <- paste(e, collapse = "")
    return(if (nzchar(s)) trailing(wrap(s), substring(s, nchar(s))) else "")
  }
  # 数值常量 R 一律用常规体画，不随粗斜
  if (is.numeric(e)) return(wrap(paste(format(e), collapse = ""), FALSE))
  if (is.symbol(e)) {
    n <- as.character(e)
    if (n %in% names(.pm_greek)) return(sym(.pm_greek[[n]]))
    if (!styled_here) return(wrap(n))
    chars <- strsplit(n, "")[[1]]
    up <- .pm_upright(chars)
    apart <- slanted && isTRUE(.pm_kern$on)
    # 排版要逐字补距时一字一段；否则同样式的并成一段
    group <- if (apart) seq_along(chars) else cumsum(c(TRUE, diff(up) != 0))
    parts <- lapply(split(seq_along(chars), group), function(i) {
      text <- paste(chars[i], collapse = "")
      out <- wrap(text, !up[i[1]])
      if (apart && !up[i[1]] && !is.null(out) && i[1] < length(chars))
        out <- paste0(out, .pm_island(.pm_gap(text, style), inmath))
      out
    })
    out <- .pm_join(parts)
    return(if (up[length(up)]) out else trailing(out, chars[length(chars)]))
  }
  if (!is.call(e)) return(NULL)
  a <- as.list(e)[-1]
  go <- function(x) .pm(x, inmath, style, compact)
  script <- function(x) .pm(x, TRUE, style, TRUE)
  whole <- function(x) .pm(x, TRUE, style, compact)
  arguments <- function(sep = ", ") {
    parts <- list()
    for (i in seq_along(a)) parts <- c(parts, if (i > 1) list(
      if (isTRUE(.pm_kern$symbol)) paste0(sym(","), if (inmath) "\\ " else " ") else wrap(sep, FALSE)), list(go(a[[i]])))
    parts
  }
  # 「(」紧贴函数名：R 画出来就是贴着的（它的括号更宽，量宽度会像多了一个间距，别照着补）。
  # 函数位置不一定是名字（log[10](P) 这类带下标的函数名）
  # 闭括号与运算符前面，R 给斜体字补一段距离（plotmath.c RenderItalicCorr）
  corrected <- function(x) .pm_follow(go(x), inmath)
  called <- function(head) {
    inner <- arguments()
    if (length(inner)) inner[length(inner)] <- list(.pm_follow(inner[[length(inner)]], inmath))
    .pm_join(c(list(head, delim("(")), inner, list(delim(")"))))
  }
  if (!is.symbol(e[[1]])) return(called(go(e[[1]])))
  f <- as.character(e[[1]])
  if (f %in% c("[", "^") && length(a) == 2) {
    op <- if (f == "[") "_" else "^"
    base <- a[[1]]
    heavy <- is.call(base) && is.symbol(base[[1]]) && as.character(base[[1]]) %in% .pm_formula
    how <- if (is.null(style)) "mathrm" else style
    # 同一个底上既有下标又有上标（x[i]^2）：R 叠成一列，规范段只能一前一后，写成一个小公式块
    stacked <- op == "^" && is.call(base) && identical(base[[1]], as.name("[")) && length(base) == 3
    if (!inmath && stacked) {
      under <- .pm_bodies(.pm_runs(base[[3]], how))
      over <- .pm_bodies(.pm_runs(a[[2]], how))
      if (!is.null(under) && !is.null(over))
        return(.pm_join(list(.pm_follow(go(base[[2]]), inmath), paste0("$_{", paste(under, collapse = ""), "}^{",
                                                  paste(over, collapse = ""), "}$"))))
    } else if (!inmath && !heavy) {
      below <- .pm_bodies(.pm_runs(a[[2]], how))
      if (!is.null(below)) return(.pm_join(list(.pm_follow(go(base), inmath), paste0("$", op, "{", below, "}$", collapse = ""))))
    }
    b <- .pm_follow(whole(base), inmath); s <- script(a[[2]])
    if (is.null(b) || is.null(s)) return(NULL)
    # 连着两个同类上下标：mathtext 要隔一个空组
    twice <- is.call(base) && identical(base[[1]], e[[1]])
    return(.pm_island(paste0(b, if (twice) "{}", op, "{", s, "}"), inmath))
  }
  joined <- function(parts) {
    n <- length(parts)
    if (n > 1) parts[-n] <- lapply(parts[-n], .pm_follow, inmath)
    out <- .pm_join(parts)
    # R 合并两段时斜体补距取后一段的：以斜体字结尾的乘积、拼接，后面接除号时照样要补
    if (!is.null(out) && n) attr(out, "tail") <- attr(parts[[n]], "tail")
    out
  }
  if (f == "*" && length(a) == 2) return(joined(lapply(a, go)))
  # plotmath 的「~」在上下标里也照留
  if (f == "~") return(.pm_join(c(if (length(a) == 2) list(go(a[[1]])), list(gap("tilde"), go(a[[length(a)]])))))
  if (f == "paste") return(joined(lapply(a, go)))
  if (f == "(" && length(a) == 1) return(.pm_join(list(delim("("), corrected(a[[1]]), delim(")"))))
  if (f == "{" && length(a) <= 1) return(if (length(a)) go(a[[1]]) else "")
  if (f == "list") return(.pm_join(arguments()))
  # scriptstyle 那两档 R 会缩小字号，这里缩不了，拒绝
  if (f %in% c("displaystyle", "textstyle") && length(a) == 1) return(go(a[[1]]))
  if (f == "phantom" && !length(a)) return("")
  if (f %in% names(.pm_styles) && length(a) == 1) return(.pm(a[[1]], inmath, .pm_styles[[f]], compact))
  if (f %in% names(.pm_accents) && length(a) == 1) {
    x <- whole(a[[1]])
    return(if (!is.null(x)) .pm_island(paste0("\\", .pm_accents[[f]], "{", x, "}"), inmath))
  }
  if (f %in% c("frac", "over", "atop") && length(a) == 2) {
    n <- whole(a[[1]]); d <- whole(a[[2]])
    # plotmath 的分子分母不缩小；上下标里才缩
    head <- if (f == "atop") paste0("\\genfrac{}{}{0}{", if (!compact) "0", "}") else if (compact) "\\frac" else "\\dfrac"
    return(if (!is.null(n) && !is.null(d)) .pm_island(paste0(head, "{", n, "}{", d, "}"), inmath))
  }
  if (f %in% c("sqrt", "root") && length(a) %in% 1:2) {
    x <- whole(a[[1]]); n <- if (length(a) == 2) script(a[[2]])
    if (is.null(x) || (length(a) == 2 && is.null(n))) return(NULL)
    return(.pm_island(paste0("\\sqrt", if (!is.null(n)) paste0("[", n, "]"), "{", x, "}"), inmath))
  }
  if (f %in% names(.pm_big) && length(a) %in% 1:3) {
    body <- whole(a[[1]])
    limits <- lapply(a[-1], script)
    if (is.null(body) || any(vapply(limits, is.null, TRUE))) return(NULL)
    lo <- if (length(limits)) paste0("_{", limits[[1]], "}")
    hi <- if (length(limits) > 1) paste0("^{", limits[[2]], "}")
    return(.pm_island(paste0(.pm_big[[f]], lo, hi, " ", body), inmath))
  }
  # 一个参数时 plotmath 只在名字与参数间留一点空
  if (f %in% names(.pm_limits) && length(a) == 1) return(.pm_join(list(wrap(f, FALSE), gap("med"), go(a[[1]]))))
  if (f %in% names(.pm_limits) && length(a) == 2) {
    body <- whole(a[[1]]); under <- script(a[[2]])
    if (is.null(body) || is.null(under)) return(NULL)
    return(.pm_island(paste0(.pm_limits[[f]], "_{", under, "} ", body), inmath))
  }
  if (f %in% c("group", "bgroup") && length(a) == 3) {
    ends <- vapply(a[c(1, 3)], function(x) if (is.character(x)) x else NA_character_, "")
    if (any(!ends %in% c("(", ")", "[", "]", "{", "}", "|", "", "."))) return(NULL)
    ends[ends == "."] <- ""
    if (f == "group") return(.pm_join(list(delim(ends[1]), corrected(a[[2]]), delim(ends[2]))))
    # bgroup 的定界符是 Symbol 的分段字形拼出来的，画不出同样的
    if (isTRUE(.pm_kern$on)) return(NULL)
    body <- whole(a[[2]])
    if (is.null(body)) return(NULL)
    side <- function(d) if (!nzchar(d)) "." else if (d %in% c("{", "}")) paste0("\\", d) else d
    return(.pm_island(paste0("\\left", side(ends[1]), " ", body, " \\right", side(ends[2])), inmath))
  }
  # 写成命令的关系号，mathtext 自己带两侧间距（落在公式开头的二元号则不带）
  between <- function(op, kind) {
    space <- if (kind == "thick" && startsWith(op, "\\")) "" else gap(kind)
    list(corrected(a[[1]]), space, sym(op), space, go(a[[2]]))
  }
  if (length(a) == 2 && f %in% names(.pm_binary))
    return(.pm_join(between(.pm_binary[[f]], "med")))
  if (length(a) == 2 && f %in% names(.pm_relation))
    return(.pm_join(between(.pm_relation[[f]], "thick")))
  if (length(a) == 1 && f %in% c("-", "+", "%+-%", "!"))
    return(.pm_join(list(sym(if (f == "!") f else .pm_binary[[f]]), gap("thin"), go(a[[1]]))))
  # R 的除号是画出来的一条线（plotmath.c RenderSlash），宽度、斜度都与字体里的「/」不同
  # 画图用的那一份在普通文字里打 \003 记号交给引擎画线；公式段内插不了线，返回 NULL
  if (f == "/" && isTRUE(.pm_kern$on))
    return(if (isTRUE(.pm_kern$symbol) && !inmath && length(a) == 2)
      .pm_join(list(.pm_follow(go(a[[1]]), inmath), "\003", go(a[[2]]))))
  if (f == "/" && length(a) == 2)
    return(.pm_join(list(go(a[[1]]), gap("slash"), wrap(f, FALSE), gap("slash"), go(a[[2]]))))
  if (f == ":" && length(a) == 2) return(.pm_join(list(go(a[[1]]), gap("med"), sym(f), gap("med"), go(a[[2]]))))
  # 其余当作函数记号 f(x, y)
  if (f %in% .pm_reserved || !grepl("^[\\p{L}.][\\p{L}\\p{N}._]*$", f, perl = TRUE)) return(NULL)
  called(go(e[[1]]))
}

.pm_cjk <- "[\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef]"
# 语言对象（expression / call / name）→ matplotlib 能画的字符串（公式部分用 $…$）；转不了返回 NULL
# kern = TRUE 给出画图用的那一份（斜体逐字补距），与不补距的可编辑写法字面相同
plotmath <- function(expr, kern = FALSE, symbol = kern) {
  if (is.expression(expr)) {
    if (length(expr) != 1) return(NULL)
    expr <- expr[[1]]
  }
  .pm_kern$on <- kern
  .pm_kern$symbol <- symbol
  on.exit(.pm_kern$on <- .pm_kern$symbol <- FALSE)
  out <- .pm(expr, FALSE)
  if (!is.null(out)) attr(out, "tail") <- NULL
  out
}
# 坐标轴与色条的刻度没有另给画法的地方，刻度字符串本身就得画得对。角标里的负号（label_log 的 10^-2）
# 在 R 里取自 Symbol 字体，直接写进刻度；其余换了字形、间距或大小的一律拒绝
tick_math <- function(label, what) {
  shown <- plotmath(label)
  spaced <- tryCatch(plotmath(label, kern = TRUE, symbol = FALSE), error = function(e) NULL)
  drawn <- tryCatch(plotmath(label, kern = TRUE), error = function(e) NULL)
  if (identical(spaced, shown) && identical(drawn, shown)) return(shown)
  # 换字体的那个负号单独成了一段上标：和后面的指数并回一段
  if (!is.null(drawn)) drawn <- gsub("\\mathcal{−}}$$^{", "\\mathcal{−}", drawn, fixed = TRUE)
  if (!identical(spaced, shown) || is.null(drawn) ||
      !identical(gsub("\\mathcal{−}", "−", drawn, fixed = TRUE), shown))
    refuse("plotmath", paste("刻度上的公式画不出 R 的样子", what))
  drawn
}
# 来源的总宽与画法（与可编辑写法不同时才另给一份）
formula_fields <- function(label, math, size, family) {
  drawn <- tryCatch(plotmath(label, kern = TRUE), error = function(e) NULL)
  if (is.null(drawn)) refuse("plotmath", "这种写法里的括号、除号或符号画不出 R 的样子")
  c(list(math_width = formula_width(label, size, family)),
    if (!is.null(drawn) && !identical(drawn, math)) list(math_drawn = drawn))
}

# ---- 量画好的图 -------------------------------------------------------------
# 面板以外的叶子图元：所在单元格的路径、图元本体，以及单元格与图元的落点
.g_items <- function() {
  ls <- grid::grid.ls(viewports = TRUE, fullNames = TRUE, print = FALSE)
  un <- function(v) sub("^[a-zA-Z._]+\\[(.*)\\]$", "\\1", strsplit(v, "::")[[1]])
  out <- list()
  for (i in which(ls$type == "grobListing")) {
    path <- un(ls$vpPath[i])
    if (length(path) < 3 || !grepl("^(guide-box|title\\.|subtitle\\.|caption\\.|tag\\.)", path[3])) next
    gpath <- c(if (nzchar(ls$gPath[i])) un(ls$gPath[i]), un(ls$name[i]))
    g <- tryCatch(grid::grid.get(do.call(grid::gPath, as.list(gpath)), strict = TRUE), error = function(e) NULL)
    if (is.null(g)) next
    # geom_label 的键框是圆角框，画过一遍后成了多边形；它铺满自己那层 viewport
    if (inherits(g$.ORIGINAL, "roundrect")) {
      rounded <- grid::rectGrob(gp = g$gp)
      rounded$radius <- g$.ORIGINAL$r
      g <- rounded
    }
    # draw_key 常把颜色线宽设在外层 gTree 上：单取叶子图元会丢，逐层补回来
    for (depth in rev(seq_len(length(gpath) - 1))) {
      up <- tryCatch(grid::grid.get(do.call(grid::gPath, as.list(gpath[seq_len(depth)])), strict = TRUE),
                     error = function(e) NULL)
      for (k in setdiff(names(up$gp), names(g$gp))) g$gp[[k]] <- up$gp[[k]]
    }
    grid::upViewport(0)
    down <- try(grid::downViewport(do.call(grid::vpPath, as.list(path[-1])), strict = TRUE), silent = TRUE)
    if (inherits(down, "try-error")) next
    # 图元与外层 gTree 都没设的量跟所在 viewport 走：出了这里就问不到了
    for (k in c("col", "fill", "lwd", "lty", "lineend", "linejoin"))
      if (is.null(g$gp[[k]])) g$gp[[k]] <- grid::get.gpar(k)[[1]]
    leaf <- .g_leaf(g)
    leaf$turn <- grid::current.rotation()
    leaf$around <- unlist(grid::get.gpar(c("alpha", "lex")))
    out[[length(out) + 1]] <- list(
      path = path, grob = g, rect = .g_rect(grid::unit(c(0, 1), "npc"), grid::unit(c(0, 1), "npc")), leaf = leaf)
  }
  grid::upViewport(0)
  out
}

.g_dev <- function(x, y) {
  d <- grid::deviceLoc(x, y)
  cbind(grid::convertX(d$x, "inches", TRUE), grid::convertY(d$y, "inches", TRUE)) * 72
}
.g_rect <- function(x, y) {
  p <- .g_dev(x, y)
  c(p[1, 1], p[1, 2], p[2, 1] - p[1, 1], p[2, 2] - p[1, 2])
}
.g_gp <- function(g, key) if (is.null(g$gp[[key]])) grid::get.gpar(key)[[1]] else g$gp[[key]]
.g_lwd <- function(g) .g_gp(g, "lwd")[1] * 0.75
.g_colour <- function(v) if (is.null(v)) NA else hex(v[1])
.g_dash <- function(lty, lwd) {
  lty <- as.character(lty[1])
  named <- c("1" = "", "2" = "44", "3" = "13", "4" = "1343", "5" = "73", "6" = "2262", "0" = "", solid = "",
             blank = "", dashed = "44", dotted = "13", dotdash = "1343", longdash = "73", twodash = "2262")
  if (is.na(lty)) return(NA)
  pat <- if (lty %in% names(named)) named[[lty]] else lty
  if (!nzchar(pat)) return(NA)
  I(strtoi(strsplit(pat, "")[[1]], 16L) * max(lwd / 0.75, 1) * 0.75)
}
.g_line <- function(colour, width, lty = "solid") {
  if (is.na(colour) || width <= 0 || as.character(lty[1]) %in% c("0", "blank")) return(NA)
  list(color = colour, width = width, dash = .g_dash(lty, width))
}

# 图元里与位置有关的量要在它所在的 viewport 里换算，所以趁在里面时一次取全
.g_leaf <- function(g) {
  # 圆角框换成的矩形（见 `.g_items`）：另记圆角半径
  if (!is.null(g$radius)) {
    radius <- grid::convertHeight(g$radius, "inches", TRUE)[1] * 72
    g$radius <- NULL
    return(c(.g_leaf(g), list(radius = radius)))
  }
  if (inherits(g, "text")) {
    if (is.language(g$label) && !is.expression(g$label)) g$label <- as.expression(g$label)
    p <- .g_dev(g$x, g$y)
    just <- grid::valid.just(if (is.null(g$just)) "centre" else g$just)
    hj <- if (is.null(g$hjust)) just[1] else g$hjust[1]
    vj <- if (is.null(g$vjust)) just[2] else g$vjust[1]
    items <- lapply(seq_along(g$label), function(i) {
      probe <- grid::textGrob(g$label[i], gp = g$gp)
      # 多行时 grid 量的高是首行字顶到末行基线
      list(label = g$label[i], x = p[(i - 1) %% nrow(p) + 1, 1], y = p[(i - 1) %% nrow(p) + 1, 2],
           height = grid::convertHeight(grid::grobHeight(probe), "inches", TRUE) * 72,
           width = grid::convertWidth(grid::grobWidth(probe), "inches", TRUE) * 72)
    })
    return(list(k = "text", items = items, hjust = hj, vjust = vj, rot = sum(g$rot, grid::current.rotation()),
                size = .g_gp(g, "fontsize")[1] * .g_gp(g, "cex")[1], lineheight = .g_gp(g, "lineheight")[1]))
  }
  if (inherits(g, "points")) {
    # 符号大小由图元的 `size` 给：默认是一个字高（跟图元自己的字号走），点图键用的是键格的比例
    size <- if (grid::unitType(g$size)[1] == "char") as.numeric(g$size) * .g_gp(g, "fontsize") * .g_gp(g, "cex")
      else grid::convertWidth(g$size, "inches", TRUE) * 72
    return(list(k = "points", pch = g$pch, size = size, at = .g_dev(g$x, g$y)))
  }
  if (inherits(g, "segments")) {
    a <- .g_dev(g$x0, g$y0); b <- .g_dev(g$x1, g$y1)
    n <- max(nrow(a), nrow(b))
    i <- function(m) m[(seq_len(n) - 1) %% nrow(m) + 1, , drop = FALSE]
    return(list(k = "segments", strokes = cbind(i(a), i(b))))
  }
  if (inherits(g, "lines")) {
    p <- .g_dev(g$x, g$y)
    n <- nrow(p)
    return(list(k = "lines", strokes = cbind(p[-n, , drop = FALSE], p[-1, , drop = FALSE])))
  }
  if (inherits(g, "polyline")) {
    id <- if (!is.null(g$id)) g$id else rep(seq_along(g$id.lengths), g$id.lengths)
    return(list(k = "polyline", at = .g_dev(g$x, g$y), id = id))
  }
  if (inherits(g, "rect")) {
    just <- grid::valid.just(if (is.null(g$just)) "centre" else g$just)
    if (!is.null(g$hjust)) just[1] <- g$hjust[1]
    if (!is.null(g$vjust)) just[2] <- g$vjust[1]
    w <- grid::convertWidth(g$width, "inches", TRUE)[1] * 72
    h <- grid::convertHeight(g$height, "inches", TRUE)[1] * 72
    at <- .g_dev(g$x, g$y)
    return(list(k = "rect", box = c(at[1, 1] - just[1] * w, at[1, 2] - just[2] * h, w, h)))
  }
  if (inherits(g, "polygon")) {
    p <- .g_dev(g$x, g$y)
    return(list(k = "polygon", at = p, box = c(min(p[, 1]), min(p[, 2]), diff(range(p[, 1])), diff(range(p[, 2])))))
  }
  for (k in c("zeroGrob", "null")) if (inherits(g, k)) return(list(k = k))
  list(k = class(g)[1])
}

# 文字图元 → 配方文字。y 取末行基线（matplotlib 的 va="baseline" 同此）
.g_text <- function(leaf, element, label, index = 1) {
  it <- leaf$items[[index]]
  hj <- leaf$hjust
  rot <- leaf$rot %% 360
  rad <- rot * pi / 180
  # 公式按墨迹框对齐（R 的括号更高），照字高推会错开，单量基线
  up <- if (is.language(label))
    text_baseline(label, leaf$vjust, grid::gpar(fontsize = leaf$size, fontfamily = element$family))
  else -leaf$vjust * it$height
  face <- if (is.null(element$face) || is.na(element$face)) "plain" else element$face
  family <- if (is.null(element$family) || !nzchar(element$family)) "Arial" else element$family
  out <- list(text = "", size = leaf$size, color = .g_colour(element$colour),
              weight = if (grepl("bold", face)) "bold" else "normal",
              style = if (grepl("italic", face)) "italic" else "normal", family = family, rotation = rot,
              x = it$x - up * sin(rad), y = it$y + up * cos(rad),
              ha = if (hj < 0.25) "left" else if (hj > 0.75) "right" else "center", va = "baseline",
              line_gap = leaf$lineheight * 1.2 * leaf$size)
  .g_label(out, label)
}
# 整段只有一层粗 / 斜、里面是普通字：改用文字自己的字重与字形，字体仍是正文字体（公式字体做不到按图设）
.g_styled <- function(out, label) {
  e <- if (is.expression(label)) label[[1]] else label
  if (is.null(out$weight) || !is.call(e) || length(e) != 2 || !is.symbol(e[[1]])) return(NULL)
  f <- as.character(e[[1]])
  if (!f %in% c("bold", "italic", "bolditalic") || any(all.names(e[[2]]) %in% names(.pm_greek))) return(NULL)
  # 数字 R 一直一斜地画，整段换字形画不出来：交给公式那条路
  if (is.symbol(e[[2]]) && grepl("[0-9]", as.character(e[[2]]))) return(NULL)
  inner <- plotmath(e[[2]])
  if (is.null(inner)) return(NULL)
  # 里面有放大的括号时整段换字形画不出来，同样交给公式那条路
  shown <- tryCatch(plotmath(e[[2]], kern = TRUE), error = function(e) NULL)
  if (is.null(shown) || grepl("\002", shown, fixed = TRUE) || grepl("\003", shown, fixed = TRUE) || grepl("\\mathcal", shown, fixed = TRUE)) return(NULL)
  plain <- gsub("\\$", "$", inner, fixed = TRUE)
  if (grepl("$", gsub("\\$", "", inner, fixed = TRUE), fixed = TRUE)) return(NULL)
  out$text <- plain
  if (f != "italic") out$weight <- "bold"
  if (f != "bold") out$style <- "italic"
  # 斜体词 R 逐字补距：文字仍是可编辑的原词，另给画图用的那一份。别的字体公式画不了，照原样排
  apart <- f != "bold" && is.symbol(e[[2]]) && nchar(as.character(e[[2]])) > 1
  if (apart && !is.null(out$size) && (is.null(out$family) || identical(out$family, "Arial"))) {
    fields <- formula_fields(label, plain, out$size, out$family)
    out[names(fields)] <- fields
  }
  out
}
.g_label <- function(out, label) {
  if (is.language(label)) {
    # 公式不吃主题的粗斜，只听 bold() / italic()
    if (!is.null(out$weight)) out$weight <- out$style <- "normal"
    styled <- .g_styled(out, label)
    if (!is.null(styled)) return(styled)
    m <- plotmath(label)
    shown <- paste(deparse(if (is.expression(label)) label[[1]] else label), collapse = "")
    if (is.null(m)) refuse("plotmath", shown) else out$math <- m
    if (!is.null(out$size) && !is.null(m)) {
      fields <- formula_fields(label, m, out$size, out$family)
      out[names(fields)] <- fields
    }
    out$text <- shown
  } else out$text <- paste(as.character(label), collapse = "\n")
  out
}
.g_element <- function(name, theme) {
  el <- ggplot2::calc_element(name, theme)
  if (is.null(el) || inherits(el, "element_blank")) return(NULL)
  if (any(grepl("element_markdown|element_textbox", class(el)))) refuse("markdown", name)
  el
}
.g_texts_in <- function(items) Filter(function(i) i$leaf$k == "text", items)
.g_drawn <- function(item) !item$leaf$k %in% c("zeroGrob", "null")
.g_box <- function(name, theme) {
  el <- ggplot2::calc_element(name, theme)
  if (is.null(el) || inherits(el, "element_blank")) return(list(fill = NA, line = NA))
  width <- if (is.null(el$linewidth)) 0 else el$linewidth * LINE
  list(fill = .g_colour(el$fill),
       line = .g_line(.g_colour(el$colour), width, if (is.null(el$linetype)) "solid" else el$linetype))
}
.g_union <- function(rects) {
  r <- do.call(rbind, rects)
  x <- min(r[, 1]); y <- min(r[, 2])
  c(x, y, max(r[, 1] + r[, 3]) - x, max(r[, 2] + r[, 4]) - y)
}
# 一处只认一种字样：图元之间、图元内部的颜色字号不一就整张拒绝
.g_uniform <- function(items, what) {
  for (key in c("col", "fontsize", "cex", "font", "fontfamily")) {
    # 只算画得出效果的那几个值：单个标签的图元拿到一整串颜色时 R 也只用第一个
    seen <- unlist(lapply(items, function(i) utils::head(as.character(i$grob$gp[[key]]), max(1, length(i$grob$label)))))
    if (length(unique(seen)) > 1) refuse(what, paste("varying", key))
  }
}
# 图例格子之外还画了东西（自定义 guide 子类等），配方里没有位置放
.g_known <- function(cells, pattern, what) {
  extra <- cells[!grepl(pattern, names(cells))]
  if (any(vapply(unlist(unname(extra), recursive = FALSE), .g_drawn, TRUE))) refuse(what, "extra element")
}
.g_title <- function(cells, params, theme) {
  head <- .g_texts_in(cells[["title"]])
  if (length(head) > 1) refuse("legend-title", "several texts")
  if (!length(head) || inherits(params$title, "waiver")) return(NA)
  .g_text(head[[1]]$leaf, .g_element("legend.title", theme), params$title)
}

# ---- 图例 -------------------------------------------------------------------
# 键长什么样直接取键格里画出来的图元，与它用哪个 draw_key 无关
# 线端与转角是示意线自己的属性，系列那边改不到，照图元记
.g_ended <- function(line, g) {
  if (identical(line, NA)) return(line)
  join <- .g_gp(g, "linejoin")[1]
  c(line, list(cap = .g_gp(g, "lineend")[1], join = if (identical(join, "mitre")) "miter" else join))
}

# 键格里的图元只认这几种原样画法：经 makeContent / drawDetails 的子类画成什么样无从核对
.g_plain <- c("rect", "segments", "lines", "polyline", "polygon", "points", "zeroGrob", "null", "text")

# 轴对齐矩形：恰好四个角（可多一个闭合点），相邻两角只有一个坐标不同
.g_is_box <- function(p) {
  n <- nrow(p)
  if (n == 5 && all(abs(p[5, ] - p[1, ]) < 0.01)) p <- p[-5, , drop = FALSE]
  if (nrow(p) != 4 || any(!is.finite(p))) return(FALSE)
  side <- function(v) abs(v - min(v)) < 0.01 | abs(v - max(v)) < 0.01
  step <- abs(p - p[c(2, 3, 4, 1), ]) > 0.01
  all(side(p[, 1]), side(p[, 2]), xor(step[, 1], step[, 2]), !duplicated(round(p, 2)))
}

# 这个图元能不能原样画出来；不能就给出原因
.g_unfaithful <- function(item, box) {
  g <- item$grob; leaf <- item$leaf; k <- leaf$k
  if (!class(g)[1] %in% .g_plain) return(class(g)[1])
  # 键里的箭头只认一条直线段上的（线段、路径图层的缺省键）
  if (!is.null(g$arrow) && (k != "segments" || nrow(leaf$strokes) != 1)) return("arrow")
  for (name in c("col", "fill", "lwd", "lty", "alpha", "lex", "cex", "fontsize", "lineend", "linejoin")) {
    v <- g$gp[[name]]
    if (is.null(v)) next
    if (!is.atomic(v)) return(paste(name, "pattern"))
    if (length(unique(as.character(v))) > 1) return(paste("varying", name))
  }
  if (any(c(g$gp$alpha, g$gp$lex, leaf$around) != 1)) return("alpha or lex")
  if (k == "rect") {
    if (max(length(g$x), length(g$y), length(g$width), length(g$height)) != 1 || leaf$turn != 0) return("rect")
    if (any(!is.finite(leaf$box)) || any(leaf$box[3:4] < 0)) return("rect")
  }
  if (k == "polygon") {
    several <- length(unique(g$id)) > 1 || length(g$id.lengths) > 1 || !is.null(g$pathId) || !is.null(g$pathId.lengths)
    if (several || !.g_is_box(leaf$at)) return("polygon that is not a rectangle")
  }
  if (k == "lines" && (nrow(leaf$strokes) != 1 || any(!is.finite(leaf$strokes)))) return("line with corners")
  if (k == "polyline" && (any(table(leaf$id) != 2) || any(!is.finite(leaf$at)))) return("line with corners")
  if (k == "segments" && any(!is.finite(leaf$strokes))) return("segments")
  if (k == "points") {
    if (nrow(leaf$at) != 1 || length(unique(leaf$pch)) != 1 || length(unique(leaf$size)) != 1) return("several points")
    if (any(abs(leaf$at[1, ] - (box[1:2] + box[3:4] / 2)) > 0.25)) return("point off centre")
  }
  NULL
}
# 键里的一个字 → 配方；画不准的返回原因
.g_key_text <- function(g, leaf, box) {
  if (length(leaf$items) != 1 || leaf$hjust != 0.5 || leaf$vjust != 0.5 || leaf$rot %% 360 != 0) return("text placement")
  label <- leaf$items[[1]]$label
  if (!is.character(label) || grepl("\n", label)) return("text")
  family <- .g_gp(g, "fontfamily")[1]
  if (!family %in% c("", "sans", "Arial")) return("text font")
  font <- as.integer(.g_gp(g, "font"))[1]
  # grid 按它量到的字高居中（小写字母量出来也是大写高）：记基线，别记墨迹中心
  item <- leaf$items[[1]]
  anchor <- c(item$x, item$y - item$height / 2)
  list(text = label, size = leaf$size, color = .g_colour(.g_gp(g, "col")),
       weight = if (font %in% c(2L, 4L)) "bold" else "normal", style = if (font %in% c(3L, 4L)) "italic" else "normal",
       at = I(unname((anchor - box[1:2]) / box[3:4])))
}
# 箭头的几何按 grid：从端点往回 length，与线段方向夹 angle 度的两条边；实心的连成三角形
.g_arrow <- function(g) {
  a <- g$arrow
  closed <- a$type[1] == 2
  fill <- if (closed) .g_colour(.g_gp(g, "fill")) else NA
  list(length = grid::convertUnit(a$length, "bigpts", valueOnly = TRUE)[1], angle = a$angle[1],
       ends = c("first", "last", "both")[a$ends[1]], closed = closed, fill = fill)
}
.g_swatch <- function(cell) {
  swatch <- list(line = NA, marker = NA, patch = NA)
  box <- cell[[1]]$rect
  # 线按样子分组：折线上叠误差棒时，一格里有两种线宽线型
  lines <- list()
  markers <- list()
  # 各成分从下到上的次序（"patch" / "line:i" / "marker:i"，i 从 0 数）：就是图层画键的次序
  stack <- character()
  boxes <- list()
  texts <- list()
  # 第一个图元是整格的键底；不是的话，跳过它就等于丢掉一笔
  under <- cell[[1]]$leaf
  if (.g_drawn(cell[[1]]) && !(under$k == "rect" && all(abs(under$box - box) < 0.5))) refuse("legend-key", "background")
  for (item in cell[-1]) {
    g <- item$grob; leaf <- item$leaf
    if (!.g_drawn(item)) next
    why <- .g_unfaithful(item, box)
    if (!is.null(why)) { refuse("legend-key", why); next }
    if (leaf$k == "polyline") {
      # 每组两点的折线就是几条线段
      leaf$strokes <- do.call(rbind, lapply(split(seq_len(nrow(leaf$at)), leaf$id), function(i) c(leaf$at[i[1], ], leaf$at[i[2], ])))
    }
    if (leaf$k == "text") {
      # 文字键（geom_text / geom_label 的「a」）：R 把它摆在键格正中
      key <- .g_key_text(g, leaf, box)
      if (is.character(key)) { refuse("legend-key", key); next }
      stack <- c(stack, paste0("text:", length(texts)))
      texts[[length(texts) + 1]] <- key
    } else if (leaf$k == "points") {
      pch <- as.character(leaf$pch[1])
      code <- suppressWarnings(as.integer(pch))
      # 字符形状没有对应的标记名
      if (is.na(code) || code < 0 || code > 25) { refuse("legend-shape", pch); next }
      col <- .g_colour(.g_gp(g, "col"))
      face <- if (code >= 15 && code <= 20) col else if (code >= 21) .g_colour(.g_gp(g, "fill")) else NA
      # 外接直径与描边的取法和系列一致（ggplot_marks.R 的 RECIPE_PCH），键和点才一样大
      edge <- if (code >= 15 && code <= 18) NA else col
      stack <- c(stack, paste0("marker:", length(markers)))
      markers[[length(markers) + 1]] <- list(marker = RECIPE_PCH$marker[code + 1], size = RECIPE_PCH$d[code + 1] * 0.375 * leaf$size[1], face = face, edge = edge,
                            edge_width = if (is.na(edge)) 0 else .g_lwd(g))
    } else if (leaf$k %in% c("segments", "polyline", "lines")) {
      if (!is.null(g$arrow)) swatch$arrow <- .g_arrow(g)
      line <- .g_ended(.g_line(.g_colour(.g_gp(g, "col")), .g_lwd(g), .g_gp(g, "lty")), g)
      if (!identical(line, NA)) {
        # 线段端点记成相对键格的 0–1 坐标：箱线图的须、点线段的竖线都靠它
        ends <- lapply(seq_len(NROW(leaf$strokes)), function(i) {
          q <- leaf$strokes[i, ]
          I(unname((q - box[c(1, 2, 1, 2)]) / box[c(3, 4, 3, 4)]))
        })
        n <- length(lines)
        # 只并紧挨着的同样子线段：中间隔了点，就是另一层
        if (n && identical(lines[[n]]$line, line) && identical(stack[length(stack)], paste0("line:", n - 1))) {
          lines[[n]]$strokes <- c(lines[[n]]$strokes, ends)
        } else {
          stack <- c(stack, paste0("line:", n))
          lines[[n + 1]] <- list(line = line, strokes = ends)
        }
      }
    } else if (leaf$k %in% c("rect", "polygon")) {
      # 第二个起的色块记作 "patch:i"（小提琴叠箱线图）
      stack <- c(stack, if (length(boxes)) paste0("patch:", length(boxes)) else "patch")
      boxes[[length(boxes) + 1]] <- list(face = .g_colour(.g_gp(g, "fill")),
                           edge = .g_ended(.g_line(.g_colour(.g_gp(g, "col")), .g_lwd(g), .g_gp(g, "lty")), g),
                           box = I(unname((leaf$box - c(box[1:2], 0, 0)) / box[c(3, 4, 3, 4)])))
      if (!is.null(leaf$radius)) boxes[[length(boxes)]]$radius <- leaf$radius
    } else refuse("legend-key", leaf$k)
  }
  if (length(boxes)) swatch$patch <- boxes[[1]]
  if (length(boxes) > 1) swatch$more_boxes <- boxes[-1]
  if (length(markers)) swatch$marker <- markers[[1]]
  if (length(markers) > 1) swatch$more_markers <- markers[-1]
  swatch$stack <- I(stack)
  if (length(texts)) swatch$texts <- texts
  if (length(lines)) {
    swatch$line <- lines[[1]]$line
    if (length(lines[[1]]$strokes)) swatch$strokes <- lines[[1]]$strokes
    if (length(lines) > 1) swatch$more <- lines[-1]
  }
  swatch
}

.g_canon_all <- function(labels) vapply(as.list(labels), recipe_text_of, "")
# 图例第 i 项在某个美学的标度里是哪个断点，返回与系列那边同源的键。先认键表自己的值；
# 合并图例的另一套标度值对不上时认唯一的同一标签；两样都认不出返回 NULL
.g_break <- function(scale, value, label) {
  breaks <- scale$get_breaks()
  breaks <- breaks[!is.na(breaks)]
  labels <- scale$get_labels(breaks)
  names <- .g_canon_all(labels)
  own <- which(as.character(breaks) == as.character(value) & names == label)
  if (length(own) != 1) own <- which(names == label)
  if (length(own) == 1) recipe_key_text(labels, breaks)[own]
}
# 一个条目实际画出来的字样：以图元自己的绘图参数为准（单独改过的条目只改在图元上）
.g_entry_look <- function(item, t) {
  g <- item$grob
  look <- t[c("size", "color", "weight", "style", "family")]
  col <- .g_gp(g, "col")[1]
  if (length(col) && !is.na(col)) look$color <- .g_colour(col)
  font <- .g_gp(g, "font")[1]
  if (length(font) && !is.na(font)) {
    look$weight <- if (font %in% c(2, 4)) "bold" else "normal"
    look$style <- if (font %in% c(3, 4)) "italic" else "normal"
  }
  family <- .g_gp(g, "fontfamily")[1]
  if (length(family) && !is.na(family) && nzchar(family)) look$family <- family
  look
}
.g_legend <- function(cells, params, theme, scales) {
  keys <- cells[grepl("^key-[0-9]+-[0-9]+-bg", names(cells))]
  labels <- cells[grepl("^label-[0-9]+-[0-9]+", names(cells))]
  .g_known(cells, "^(key-[0-9]+-[0-9]+-bg|label-[0-9]+-[0-9]+|title|background|legend\\.box\\.background)$", "legend")
  key <- params$key
  if (length(keys) != nrow(key) || length(labels) != nrow(key)) { refuse("legend-layout"); return(NULL) }
  entry_el <- .g_element("legend.text", theme)
  side <- ggplot2::calc_element("legend.text.position", theme)
  if (!is.null(side) && side != "right") refuse("legend-text-position", side)
  keybg <- .g_box("legend.key", theme)
  # R 的矩形描边默认圆头、圆角：虚线每段两端各长出半个线宽
  if (is.list(keybg$line)) {
    keybg$line$join <- as.character(.g_gp(keys[[1]][[1]]$grob, "linejoin"))[1]
    if (!is.null(keybg$line$dash) && !anyNA(keybg$line$dash)) keybg$line$cap <- as.character(.g_gp(keys[[1]][[1]]$grob, "lineend"))[1]
  }
  text_style <- NULL
  # 只有离散的分组美学有对应系列（与系列那边的 keys 同源）
  grouped <- Filter(function(a) {
    scale <- scales$get_scales(a)
    !is.null(scale) && scale$is_discrete()
  }, intersect(c("colour", "fill", "shape", "linetype"), names(key)))
  entries <- list()
  looks <- list()
  for (i in seq_len(nrow(key))) {
    text <- .g_texts_in(labels[[i]])
    if (!length(text)) { refuse("legend-layout"); return(NULL) }
    leaf <- text[[1]]$leaf
    if (length(text) > 1 || length(leaf$items) > 1) refuse("legend-text", "several texts")
    if (leaf$rot %% 360 != 0) refuse("legend-text", "rotated")
    value <- if (is.expression(key$.label)) key$.label[i] else key$.label[[i]]
    t <- .g_text(leaf, entry_el, value)
    looks[[i]] <- .g_entry_look(text[[1]], t)
    # italic() / bold() 整段换字形的条目：图元参数里没有这层粗斜
    if (is.language(value) && is.null(t$math)) looks[[i]][c("weight", "style")] <- t[c("weight", "style")]
    text_style <- t[c("size", "color", "weight", "style", "family")]
    r <- keys[[i]][[1]]$rect
    # 建图端按左基线摆标签
    left <- leaf$items[[1]]$x - leaf$hjust * leaf$items[[1]]$width
    bound <- lapply(stats::setNames(grouped, grouped), function(a)
      .g_break(scales$get_scales(a), key$.value[i], recipe_text_of(value)))
    if (any(vapply(bound, is.null, TRUE))) { refuse("legend-layout", "mapping"); return(NULL) }
    entry <- list(label = t$text, keys = bound, swatch = .g_swatch(keys[[i]]),
                  key_at = I(c(r[1] + r[3] / 2, r[2] + r[4] / 2)), label_at = I(c(left, t$y)))
    if (!is.null(t$math)) entry$math <- t$math
    if (!is.null(t$math_width)) entry$math_width <- t$math_width
    entry$math_drawn <- t$math_drawn
    entries[[i]] <- entry
  }
  # 条目字样各不相同（单独改过某一项）：最多见的那套作整体的，其余记在条目上；相同时什么都不写
  if (length(unique(looks)) > 1) {
    kinds <- unique(looks)
    common <- kinds[[which.max(tabulate(match(looks, kinds)))]]
    text_style <- common
    for (i in which(!vapply(looks, identical, TRUE, common))) entries[[i]]$entry_text <- looks[[i]]
  }
  r <- keys[[1]][[1]]$rect
  # 映射线宽、大小时键格逐项撑大：不一样大的图例逐项带上自己的键格尺寸
  sizes <- vapply(keys, function(k) k[[1]]$rect[3:4], numeric(2))
  # 多行条目会把自己那一行的键格撑高：逐项记下，公共尺寸取没撑高的那个
  tall <- vapply(entries, function(e) grepl("\n", e$label, fixed = TRUE), TRUE)
  uneven <- any(abs(sizes - sizes[, 1]) > 0.5)
  if (any(tall)) {
    text_style$line_gap <- t$line_gap
    r[4] <- min(sizes[2, ])
    for (i in which(sizes[2, ] > r[4] + 0.01)) entries[[i]]$key_height <- sizes[2, i]
    relative <- any(vapply(entries, function(e) is.list(e$swatch$patch) || length(e$swatch$strokes) > 0, TRUE))
    if (relative && uneven) refuse("legend-key", "uneven key size")
  } else if (uneven) {
    # 按线宽、大小映射的键各有各的格子
    for (i in seq_along(entries)) entries[[i]]$size <- I(unname(sizes[, i]))
  }
  bg <- .g_box("legend.background", theme)
  drawn <- cells[["background"]]
  margin <- ggplot2::calc_element("legend.margin", theme)
  m <- if (is.null(margin)) rep(0, 4) else grid::convertUnit(margin, "bigpts", valueOnly = TRUE)
  inner <- .g_union(lapply(unlist(cells, recursive = FALSE), `[[`, "rect"))
  # 有底板图元就用它的矩形；没有（底板留空）按内容加图例外边距
  outer <- if (!is.null(drawn)) drawn[[1]]$rect
    else c(inner[1] - m[4], inner[2] - m[3], inner[3] + m[2] + m[4], inner[4] + m[1] + m[3])
  list(kind = "legend", rect = I(outer),
       title = .g_title(cells, params, theme), entries = entries,
       columns = length(unique(round(vapply(entries, function(e) e$label_at[1], 0), 1))),
       key_size = I(r[3:4]), spacing = NA, background = bg$fill, border = bg$line, key_background = keybg$fill, key_border = keybg$line,
       entry_text = text_style)
}

# ---- 色条 -------------------------------------------------------------------
.g_colorbar <- function(build, cells, params, theme, steps) {
  .g_known(cells, "^(bar|frame|ticks|label|title|background|legend\\.box\\.background)", "colorbar")
  rect <- cells[[grep("^bar", names(cells))[1]]][[1]]$rect
  if (sum(grepl("^bar", names(cells))) > 1) refuse("colorbar", "several bars")
  orient <- if (rect[3] > rect[4]) "horizontal" else "vertical"
  sc <- build$plot$scales$get_scales(params$aesthetic[1])
  lim <- sc$get_limits()
  trans <- if (!is.null(sc$get_transformation)) sc$get_transformation() else sc$trans
  name <- if (is.null(trans)) "identity" else trans$name
  base <- NULL
  if (name == "identity") {
    scale_type <- "linear"
    inv <- identity
  } else if (grepl("^log(-[0-9.]+)?$", name)) {
    base <- if (name == "log") exp(1) else as.numeric(sub("^log-", "", name))
    scale_type <- "log"
    inv <- function(v) base^v
  } else { refuse("colorbar-transform", name); return(NULL) }
  reverse <- isTRUE(params$reverse)
  decor <- params$decor
  # 倒放时色阶条（steps）的分段与刻度位置给的是画面上的位置，换回数值方向
  mirror <- if (steps && reverse) function(v) 1 - v else identity
  if (steps) decor$min <- mirror(decor$min)
  if (steps) decor$max <- mirror(decor$max)
  # 配方的色标与分界一律从小到大
  decor <- decor[order(if (steps) decor$min else decor$value), , drop = FALSE]
  boundaries <- NULL
  if (steps) {
    boundaries <- inv(lim[1] + c(decor$min, decor$max[nrow(decor)]) * diff(lim))
    cols <- hex(decor$colour)
    stops <- unlist(lapply(seq_len(nrow(decor)), function(i) {
      list(list(decor$min[i], cols[i]), list(decor$max[i], cols[i]))
    }), recursive = FALSE)
    at <- lim[1] + mirror(params$key$.value) * diff(lim)
    labs <- params$key$.label
    up <- order(at)
    at <- at[up]
    labs <- labs[up]
    scale_type <- "boundary"
  } else {
    pos <- pmin(pmax((decor$value - lim[1]) / diff(lim), 0), 1)
    cols <- hex(decor$colour)
    stops <- lapply(seq_along(pos), function(i) list(pos[i], cols[i]))
    at <- sc$get_breaks()
    # 不放容差：ggplot 自己也不画落在范围外哪怕一点点的刻度
    at <- at[is.finite(at) & at >= lim[1] & at <= lim[2]]
    labs <- sc$get_labels(at)
  }
  ticks <- lapply(seq_along(at), function(i) {
    label <- if (is.expression(labs)) labs[i] else labs[[i]]
    t <- .g_label(list(at = inv(at[i])), label)
    # 刻度文字没有另给画法的地方，照可编辑写法画会把字母挤在一起
    math <- if (is.language(label) && !is.null(t$math)) tick_math(label, t$text) else t$math
    if (identical(t$text, "NA")) t$text <- ""
    out <- list(at = t$at, label = t$text)
    if (!is.null(math)) out$math <- math
    out
  })
  labels <- .g_texts_in(unlist(unname(cells[grepl("^label", names(cells))]), recursive = FALSE))
  tick_text <- NA
  .g_uniform(labels, "colorbar-text")
  if (length(labels)) {
    if (sum(vapply(labels, function(i) length(i$leaf$items), 1L)) != length(ticks)) refuse("colorbar-text", "label count")
    if (any(vapply(labels, function(i) i$leaf$rot %% 360 != 0, TRUE))) refuse("colorbar-text", "rotated")
    t <- .g_text(labels[[1]]$leaf, .g_element("legend.text", theme), "")
    tick_text <- t[c("size", "color", "weight", "style", "family")]
    if (!is.expression(labs) && any(grepl("\n", as.character(labs), fixed = TRUE))) tick_text$line_gap <- t$line_gap
    # 标签离色带那一维的锚点：竖条是左端 x，横条是基线 y
    tick_text$anchor <- if (orient == "vertical")
      t$x - labels[[1]]$leaf$hjust * labels[[1]]$leaf$items[[1]]$width else t$y
  }
  tick <- NA
  lines <- Filter(function(i) i$leaf$k == "polyline",
                  unlist(unname(cells[grepl("^ticks", names(cells))]), recursive = FALSE))
  if (length(lines)) {
    # 重建时每个刻度值两侧各画一根：画出来的须恰好如此（draw.llim / ulim 关掉一端就不是）
    along <- if (orient == "vertical") 2 else 1
    want <- (at - lim[1]) / diff(lim)
    want <- sort(if (reverse) 1 - want else want)
    ends <- lapply(lines, function(i) {
      p <- i$leaf$at
      pair <- split(seq_len(nrow(p)), i$leaf$id)
      got <- sort(vapply(pair, function(k) (p[k[1], along] - rect[along]) / rect[along + 2], 0))
      span <- vapply(pair, function(k) sort(p[k, 3 - along] - rect[3 - along]), numeric(2))
      if (length(got) != length(want) || any(abs(got - want) > 0.01) || any(abs(span - span[, 1]) > 0.1))
        refuse("colorbar-ticks", "positions")
      span[, 1]
    })
    low <- vapply(ends, function(e) abs(e[1]) < 0.1, TRUE)
    high <- vapply(ends, function(e) abs(e[2] - rect[5 - along]) < 0.1, TRUE)
    if (length(ends) != 2 || sum(low) != 1 || sum(high) != 1 || abs(diff(ends[[1]]) - diff(ends[[2]])) > 0.1)
      refuse("colorbar-ticks", "shape")
    .g_uniform(lines, "colorbar-ticks")
    if (length(unique(unlist(lapply(lines, function(i) as.character(i$grob$gp$lwd))))) > 1) refuse("colorbar-ticks", "varying lwd")
    g <- lines[[1]]$grob; leaf <- lines[[1]]$leaf
    p <- leaf$at[leaf$id == leaf$id[1], , drop = FALSE]
    long <- abs(diff(p[, if (orient == "vertical") 1 else 2]))[1]
    line <- .g_line(.g_colour(.g_gp(g, "col")), .g_lwd(g))
    if (!identical(line, NA) && long > 0)
      tick <- list(length = long, width = line$width, color = line$color, direction = "in", both = length(lines) > 1)
  }
  frame <- Filter(.g_drawn, unlist(unname(cells[grepl("^frame", names(cells))]), recursive = FALSE))
  border <- NA
  if (length(frame) > 1) refuse("colorbar", "several frames")
  if (length(frame)) {
    g <- frame[[1]]$grob
    border <- .g_line(.g_colour(.g_gp(g, "col")), .g_lwd(g))
  }
  out <- list(kind = "colorbar", rect = I(rect), orient = orient, cmap = stops, limits = I(inv(lim)), scale_type = scale_type,
              scale = params$aesthetic[1],
              ticks = ticks, tick_text = tick_text, tick = tick, title = .g_title(cells, params, theme),
              border = border)
  if (reverse) out$reverse <- TRUE
  if (!is.null(base)) out$base <- base
  if (!is.null(boundaries)) out$boundaries <- I(boundaries)
  out
}

recipe_guides <- function(ctx) {
  guides <- ctx$build$plot$guides
  boxed <- Filter(function(i) grepl("^guide-box", i$path[3]), .g_items())
  if (!length(boxed)) return(list())
  # 一个图例 = 图例盒里的一个 guides.* 子表；单元格名是它 layout 下面那一段
  group <- vapply(boxed, function(i) {
    at <- which(grepl("^guides\\.", i$path))[1]
    if (is.na(at)) "" else paste(i$path[3], i$path[at])
  }, "")
  if (any(!nzchar(group) & vapply(boxed, .g_drawn, TRUE))) refuse("legend-box-background")
  out <- list()
  used <- rep(FALSE, length(guides$params))
  for (g in unique(group[nzchar(group)])) {
    mine <- boxed[group == g]
    cell <- vapply(mine, function(i) {
      at <- max(which(i$path == "layout"))
      sub("\\.[0-9]+-[0-9]+-[0-9]+-[0-9]+$", "", i$path[at + 1])
    }, "")
    cells <- split(mine, factor(cell, levels = unique(cell)))
    # 键格里的字（geom_text 的 "a"）是示意不是标签，不拿来认图例；它由键那一步明确拒绝
    drawn <- function(which) unlist(lapply(.g_texts_in(mine[which]), function(i) {
      vapply(i$leaf$items, function(t) recipe_text_of(t$label), "")
    }))
    seen <- drawn(!grepl("^key-", cell))
    entries <- drawn(grepl("^label-", cell))
    bar <- any(grepl("^bar", names(cells)))
    # 色条：画出来的文字全在它的键表与标题里。图例：逐项标签与键表一一同序
    found <- integer()
    for (j in seq_along(guides$params)) {
      p <- guides$params[[j]]
      if (used[j] || is.null(p$key)) next
      if (bar != inherits(guides$guides[[j]], c("GuideColourbar", "GuideColoursteps"))) next
      expect <- .g_canon_all(p$key$.label)
      title <- if (inherits(p$title, "waiver")) character(0) else recipe_text_of(p$title)
      if (!all(seen %in% c(expect, title))) next
      if (!bar && !identical(unname(entries), unname(expect))) next
      found <- c(found, j)
    }
    # 两个图例标题与各项都一样而内容不同：认不准是哪一个
    same <- function(j) list(guides$params[[j]]$key, guides$params[[j]]$aesthetic)
    if (!length(found) || (!bar && !all(vapply(found, function(j) identical(same(j), same(found[1])), TRUE)))) {
      refuse("guide", g); next
    }
    hit <- found[1]
    used[hit] <- TRUE
    guide <- guides$guides[[hit]]
    params <- guides$params[[hit]]
    theme <- if (is.null(params$theme)) ctx$theme else ctx$theme + params$theme
    spec <- if (inherits(guide, "GuideColoursteps")) .g_colorbar(ctx$build, cells, params, theme, TRUE)
      else if (inherits(guide, "GuideColourbar")) .g_colorbar(ctx$build, cells, params, theme, FALSE)
      else if (inherits(guide, "GuideLegend")) .g_legend(cells, params, theme, ctx$build$plot$scales)
      else { refuse("guide", class(guide)[1]); NULL }
    if (!is.null(spec)) out[[length(out) + 1]] <- spec
  }
  out
}

recipe_texts <- function(ctx) {
  items <- .g_items()
  labels <- ctx$build$plot$labels
  out <- list()
  for (role in c("title", "subtitle", "caption", "tag")) {
    mine <- .g_texts_in(Filter(function(i) grepl(paste0("^", role, "\\."), i$path[3]), items))
    if (!length(mine)) next
    if (length(mine) > 1 || length(mine[[1]]$leaf$items) > 1) refuse(role, "several texts")
    el <- .g_element(paste0("plot.", role), ctx$theme)
    value <- if (is.null(labels[[role]])) mine[[1]]$leaf$items[[1]]$label else labels[[role]]
    out[[length(out) + 1]] <- c(list(role = role), .g_text(mine[[1]]$leaf, el, value))
  }
  out
}
